#!/usr/bin/env python3
"""Switch, inspect, verify, and roll back the petfish governance environment.

The script is stdlib-only and operates on the current working directory. It never
prints provider credentials or OmO configuration contents. Gateway probes are
limited to 127.0.0.1:8787.

Profile examples (run from the project root):
  uv run scripts/env_switch.py switch --profile daily
      Direct providers, strict guard, epistemic disabled.
  uv run scripts/env_switch.py switch --profile research
      Gateway providers, strict guard, balanced depth, epistemic shadow mode.
  uv run scripts/env_switch.py switch --profile paper
      Gateway providers, strict guard, thorough+rigor, epistemic enforce mode.
  uv run scripts/env_switch.py switch --profile solo
      Guard and epistemic disabled; provider form is unchanged.

Other examples:
  uv run scripts/env_switch.py status --json
  uv run scripts/env_switch.py switch --profile native
  uv run scripts/env_switch.py switch --stack omo
  uv run scripts/env_switch.py switch --form gateway --runtime auto --dry-run
  uv run scripts/env_switch.py switch --guard warn --depth balanced --rigor off
  uv run scripts/env_switch.py verify --allow-legacy --json
  uv run scripts/env_switch.py rollback --target all

OpenCode provider baseURLs are switched to the harness contract learned from its
documentation: OpenAI-compatible /v1 and Anthropic-compatible /anthropic on
127.0.0.1:8787. Incoming client Authorization and x-api-key headers are accepted
by the gateway; configured upstream credentials can override them there.
"""
# /// script
# requires-python = ">=3.10"
# dependencies = []
# ///

from __future__ import annotations

import argparse
import copy
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import urllib.request


GATEWAY_ORIGIN = "http://127.0.0.1:8787"
GATEWAY_OPENAI_URL = GATEWAY_ORIGIN + "/v1"
GATEWAY_ANTHROPIC_URL = GATEWAY_ORIGIN + "/anthropic"
HEARTBEAT_FRESH_MINUTES = 1440
NATIVE_AGENT_FILES = (
    "sisyphus.md",
    "atlas.md",
    "oracle.md",
    "metis.md",
    "momus.md",
    "prometheus.md",
    "explore.md",
    "librarian.md",
    "sisyphus-junior.md",
    "multimodal-looker.md",
    "hephaestus.md",
)

V2_SWITCH_UNSUPPORTED = "v2 adapter switching is not supported by env_switch yet"
ADAPTERS = {
    "v1": {
        "governance": ".opencode/plugin/governance.ts",
        "epistemic": ".opencode/plugin/epistemic.ts",
    },
}
ALL_ADAPTER_PATHS = {
    path for variants in ADAPTERS.values() for path in variants.values()
}
ADAPTER_VARIANT = {
    path: (runtime, kind)
    for runtime, variants in ADAPTERS.items()
    for kind, path in variants.items()
}

DEFAULT_MODE_YAML = """# petfish project mode (managed scalar fields; comments are preserved on edits)
depth: balanced
rigor: false
orchestrator_guard: strict
max_orchestrator_reads: 4
orchestrator_agents:
  - sisyphus
  - atlas
thrashing:
  theta_f: 2
  theta_d: 3
  theta_r: 0.35
  warmup_turns: 2
  max_resets: 3
epistemic:
  enabled: false
  enforce_reset: false
  mcp_url: http://127.0.0.1:8787/mcp/epistemic
  mcp_timeout_ms: 1500
"""

MODE_DEFAULTS = {
    "depth": "balanced",
    "rigor": False,
    "orchestrator_guard": "strict",
    "max_orchestrator_reads": 4,
    "orchestrator_agents": ["sisyphus", "atlas"],
    "thrashing": {
        "theta_f": 2,
        "theta_d": 3,
        "theta_r": 0.35,
        "warmup_turns": 2,
        "max_resets": 3,
    },
    "epistemic": {
        "enabled": False,
        "enforce_reset": False,
        "mcp_url": "http://127.0.0.1:8787/mcp/epistemic",
        "mcp_timeout_ms": 1500,
    },
}


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso_now() -> str:
    return utc_now().isoformat().replace("+00:00", "Z")


def timestamp_for_filename() -> str:
    return utc_now().strftime("%Y%m%dT%H%M%S%fZ")


def mtime_iso(path: Path) -> str | None:
    try:
        return datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat()
    except OSError:
        return None


def print_json(payload: object) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2))


def read_json(path: Path) -> dict:
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError(f"expected a JSON object: {path.name}")
    return value


def atomic_write_text(path: Path, text: str) -> None:
    """Replace one file without deleting backups or any unrelated path."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(
        f".{path.name}.{os.getpid()}.{timestamp_for_filename()}.tmp"
    )
    temporary.write_text(text, encoding="utf-8", newline="\n")
    os.replace(temporary, path)


def write_json(path: Path, value: dict) -> None:
    atomic_write_text(path, json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def relative_posix(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except (OSError, ValueError):
        return path.as_posix()


def global_config_path(home: Path | None = None) -> Path:
    """Resolve the global OpenCode config without exposing its contents."""
    override = os.environ.get("OPENCODE_GLOBAL_CONFIG")
    if override:
        return Path(override).expanduser().resolve()
    base = home if home is not None else Path.home()
    return base / ".config" / "opencode" / "opencode.json"


AGENT_SUBDIRS = ("agent", "agents")


def agent_dirs(root: Path) -> list[Path]:
    """Return the existing agent definition directories, singular first.

    OpenCode loads agent files from both ``.opencode/agent`` (the dev-repo
    convention) and ``.opencode/agents`` (the installer's plural layout). The
    singular directory is returned first so it wins duplicate-name ties.
    """
    base = root / ".opencode"
    return [
        candidate
        for candidate in (base / name for name in AGENT_SUBDIRS)
        if candidate.is_dir()
    ]


def find_agent_file(root: Path, name: str) -> Path | None:
    """Return the first existing ``<agent_dir>/<name>.md`` across agent dirs."""
    filename = name if name.endswith(".md") else f"{name}.md"
    for directory in agent_dirs(root):
        candidate = directory / filename
        if candidate.is_file():
            return candidate
    return None


def list_agent_files(root: Path) -> list[str]:
    """Return agent filenames found across all agent dirs.

    Deduplicated by name: the first directory that contains a given name wins
    (singular ``agent`` before plural ``agents``).
    """
    seen: list[str] = []
    for directory in agent_dirs(root):
        try:
            entries = sorted(directory.glob("*.md"))
        except OSError:
            continue
        for entry in entries:
            if entry.is_file() and entry.name not in seen:
                seen.append(entry.name)
    return seen


def native_agent_files(root: Path) -> list[str]:
    """Return NATIVE_AGENT_FILES present across agent dirs (union, fixed order)."""
    present = set(list_agent_files(root))
    return [name for name in NATIVE_AGENT_FILES if name in present]


def missing_native_agents(root: Path) -> list[str]:
    """Return the NATIVE_AGENT_FILES absent from every agent dir."""
    present = set(native_agent_files(root))
    return [name for name in NATIVE_AGENT_FILES if name not in present]


def read_agent_mode(root: Path, name: str) -> tuple[bool, str | None]:
    """Return (file_exists, frontmatter_mode) for the first ``<name>.md`` agent.

    Looks across ``.opencode/agent`` and ``.opencode/agents`` (singular first).
    The mode is parsed from the YAML frontmatter with a small regex. A missing
    mode returns None, which OpenCode treats as ``primary`` for custom agents.
    """
    path = find_agent_file(root, name)
    if path is None:
        return False, None
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError:
        return True, None
    match = re.search(
        r"\A---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", text, re.DOTALL
    )
    if not match:
        return True, None
    for line in match.group(1).splitlines():
        field = re.match(r"^mode[ \t]*:[ \t]*(.*?)[ \t]*$", line)
        if field:
            raw = field.group(1).strip()
            if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in "\"'":
                raw = raw[1:-1]
            return True, raw or None
    return True, None


def strip_yaml_comment(value: str) -> str:
    single = False
    double = False
    escaped = False
    for index, char in enumerate(value):
        if escaped:
            escaped = False
            continue
        if char == "\\" and double:
            escaped = True
            continue
        if char == "'" and not double:
            single = not single
        elif char == '"' and not single:
            double = not double
        elif char == "#" and not single and not double:
            if index == 0 or value[index - 1].isspace():
                return value[:index]
    return value


def parse_yaml_scalar(raw: str):
    value = strip_yaml_comment(raw).strip()
    if not value:
        return ""
    if (value.startswith('"') and value.endswith('"')) or (
        value.startswith("'") and value.endswith("'")
    ):
        return value[1:-1]
    lowered = value.lower()
    if lowered == "true":
        return True
    if lowered == "false":
        return False
    if lowered in {"null", "~"}:
        return None
    if value.startswith("[") and value.endswith("]"):
        inner = value[1:-1].strip()
        if not inner:
            return []
        return [parse_yaml_scalar(part) for part in inner.split(",")]
    if re.fullmatch(r"[-+]?\d+", value):
        try:
            return int(value)
        except ValueError:
            pass
    if re.fullmatch(r"[-+]?(?:\d+\.\d*|\d*\.\d+)(?:[eE][-+]?\d+)?", value):
        try:
            return float(value)
        except ValueError:
            pass
    return value


def parse_mode_document(text: str) -> tuple[dict, list[str]]:
    """Parse the small, documented YAML subset used by project-mode.yaml.

    This is deliberately a schema parser, not a pretend general YAML parser. It
    accepts top-level scalars, two-space nested scalars, and two-space list items.
    """
    document: dict = {}
    errors: list[str] = []
    current_top: str | None = None
    for line_number, original in enumerate(text.splitlines(), 1):
        if not original.strip() or original.lstrip().startswith("#"):
            continue
        prefix = original[: len(original) - len(original.lstrip(" \t"))]
        if "\t" in prefix:
            errors.append(f"line {line_number}: tab indentation is not supported")
            continue
        indent = len(prefix)
        stripped = original.strip()
        if indent == 0:
            match = re.fullmatch(
                r"([A-Za-z_][A-Za-z0-9_-]*):(?:[ \t]*(.*))?", stripped
            )
            if not match:
                errors.append(f"line {line_number}: expected top-level key: value")
                current_top = None
                continue
            key, raw_value = match.group(1), match.group(2) or ""
            if key in document:
                errors.append(f"line {line_number}: duplicate top-level key {key}")
                continue
            value = parse_yaml_scalar(raw_value)
            document[key] = {} if value == "" else value
            current_top = key
            continue
        if indent != 2 or not current_top:
            errors.append(f"line {line_number}: expected zero or two-space indentation")
            continue
        if stripped.startswith("-"):
            if not isinstance(document[current_top], (dict, list)):
                errors.append(f"line {line_number}: list under a scalar key")
                continue
            if isinstance(document[current_top], dict) and document[current_top]:
                errors.append(f"line {line_number}: mixed mapping and list")
                continue
            if isinstance(document[current_top], dict):
                document[current_top] = []
            item = stripped[1:].strip()
            if not item:
                errors.append(f"line {line_number}: empty list item")
                continue
            document[current_top].append(parse_yaml_scalar(item))
            continue
        match = re.fullmatch(
            r"([A-Za-z_][A-Za-z0-9_-]*):(?:[ \t]*(.*))?", stripped
        )
        if not match:
            errors.append(f"line {line_number}: expected nested key: value or list item")
            continue
        if not isinstance(document[current_top], dict):
            errors.append(f"line {line_number}: nested mapping under a non-mapping key")
            continue
        key, raw_value = match.group(1), match.group(2) or ""
        if key in document[current_top]:
            errors.append(
                f"line {line_number}: duplicate key {current_top}.{key}"
            )
            continue
        value = parse_yaml_scalar(raw_value)
        if value == "":
            errors.append(f"line {line_number}: nested mappings deeper than one level")
            continue
        document[current_top][key] = value
    return document, errors


def validate_mode_document(document: dict) -> list[str]:
    errors: list[str] = []
    depth = document.get("depth", MODE_DEFAULTS["depth"])
    if depth not in {"urgent", "balanced", "thorough"}:
        errors.append("depth must be urgent, balanced, or thorough")
    rigor = document.get("rigor", MODE_DEFAULTS["rigor"])
    if not isinstance(rigor, bool):
        errors.append("rigor must be true or false")
    guard = document.get("orchestrator_guard", MODE_DEFAULTS["orchestrator_guard"])
    if guard not in {"strict", "warn", "off"}:
        errors.append("orchestrator_guard must be strict, warn, or off")
    reads = document.get(
        "max_orchestrator_reads", MODE_DEFAULTS["max_orchestrator_reads"]
    )
    if not isinstance(reads, int) or isinstance(reads, bool) or reads < 0:
        errors.append("max_orchestrator_reads must be a non-negative integer")
    agents = document.get("orchestrator_agents", MODE_DEFAULTS["orchestrator_agents"])
    if not isinstance(agents, list) or not all(
        isinstance(agent, str) and agent for agent in agents
    ):
        errors.append("orchestrator_agents must be a list of agent names")
    thrashing = document.get("thrashing", {})
    if not isinstance(thrashing, dict):
        errors.append("thrashing must be a mapping")
    else:
        for key in ("theta_f", "theta_d", "warmup_turns", "max_resets"):
            if key in thrashing and (
                not isinstance(thrashing[key], int)
                or isinstance(thrashing[key], bool)
                or thrashing[key] < 0
            ):
                errors.append(f"thrashing.{key} must be a non-negative integer")
        if "theta_r" in thrashing and (
            not isinstance(thrashing["theta_r"], (int, float))
            or isinstance(thrashing["theta_r"], bool)
        ):
            errors.append("thrashing.theta_r must be numeric")
    epistemic = document.get("epistemic", {})
    if not isinstance(epistemic, dict):
        errors.append("epistemic must be a mapping")
    else:
        for key in ("enabled", "enforce_reset"):
            if key in epistemic and not isinstance(epistemic[key], bool):
                errors.append(f"epistemic.{key} must be true or false")
        if "mcp_url" in epistemic and not isinstance(epistemic["mcp_url"], str):
            errors.append("epistemic.mcp_url must be a string")
        if "mcp_timeout_ms" in epistemic and (
            not isinstance(epistemic["mcp_timeout_ms"], int)
            or isinstance(epistemic["mcp_timeout_ms"], bool)
            or epistemic["mcp_timeout_ms"] <= 0
        ):
            errors.append("epistemic.mcp_timeout_ms must be a positive integer")
    return errors


def parse_mode_text(text: str) -> tuple[dict, list[str]]:
    document, errors = parse_mode_document(text)
    errors.extend(validate_mode_document(document))
    return document, errors


def load_mode(path: Path) -> tuple[dict, list[str], bool]:
    if not path.exists():
        return copy.deepcopy(MODE_DEFAULTS), [], False
    try:
        document, errors = parse_mode_text(path.read_text(encoding="utf-8"))
    except OSError as exc:
        return copy.deepcopy(MODE_DEFAULTS), [f"read failed: {exc}"], True
    merged = copy.deepcopy(MODE_DEFAULTS)
    for key, value in document.items():
        if key in {"thrashing", "epistemic"} and isinstance(value, dict):
            merged[key].update(value)
        else:
            merged[key] = value
    return merged, errors, True


def set_mode_scalar(text: str, key: str, value: str) -> tuple[str, bool]:
    pattern = re.compile(
        rf"^{re.escape(key)}[ \t]*:[ \t]*[^#\r\n]*(?P<comment>[ \t]+#.*)?$",
        re.MULTILINE,
    )
    matches = list(pattern.finditer(text))
    if len(matches) > 1:
        raise ValueError(f"duplicate mode key: {key}")

    def replacement(match: re.Match) -> str:
        return f"{key}: {value}{match.group('comment') or ''}"

    if matches:
        updated = pattern.sub(replacement, text, count=1)
    else:
        updated = text
        if updated and not updated.endswith("\n"):
            updated += "\n"
        updated += f"{key}: {value}\n"
    return updated, updated != text


def set_mode_section_scalar(
    text: str, section: str, key: str, value: str
) -> tuple[str, bool]:
    """Set a two-space-indented scalar inside a top-level mapping section."""
    section_pattern = re.compile(
        rf"^{re.escape(section)}:[ \t]*(?:[^\S\r\n]+#.*)?$", re.MULTILINE
    )
    match = section_pattern.search(text)
    original = text
    if not match:
        block = f"{section}:\n  {key}: {value}\n"
        updated = text if not text or text.endswith("\n") else text + "\n"
        updated += block
        return updated, True
    start = match.end()
    next_top = re.search(r"^[A-Za-z_][A-Za-z0-9_-]*:", text[start:], re.MULTILINE)
    end = start + next_top.start() if next_top else len(text)
    block = text[start:end]
    key_pattern = re.compile(
        rf"^([ \t]+){re.escape(key)}[ \t]*:[ \t]*[^#\r\n]*(?P<comment>[ \t]+#.*)?$",
        re.MULTILINE,
    )
    key_match = key_pattern.search(block)
    if key_match:
        new_block = key_pattern.sub(
            lambda m: f"{m.group(1)}{key}: {value}{m.group('comment') or ''}",
            block,
            count=1,
        )
    else:
        addition = f"  {key}: {value}\n"
        new_block = block if not block or block.endswith("\n") else block + "\n"
        new_block += addition
    updated = text[:start] + new_block + text[end:]
    return updated, updated != original


def detect_opencode_runtime() -> dict:
    result = {
        "runtime": "unknown",
        "version": None,
        "status": "unknown",
        "detail": None,
    }
    executable = shutil.which("opencode")
    if not executable:
        result.update(status="not found", detail="opencode executable not found")
        return result
    try:
        completed = subprocess.run(
            [executable, "--version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            check=False,
            shell=False,
        )
    except subprocess.TimeoutExpired:
        result.update(status="error", detail="opencode --version timed out")
        return result
    except OSError as exc:
        result.update(status="error", detail=f"version probe failed: {exc}")
        return result
    output = (completed.stdout or "").strip()
    if not output:
        output = (completed.stderr or "").strip()
    match = re.search(r"(?<!\d)v?(\d+)\.(\d+)(?:\.\d+)?", output)
    if completed.returncode != 0:
        result.update(
            status="error", detail=f"version command exited {completed.returncode}"
        )
        return result
    if not match:
        result.update(status="error", detail="unrecognized version output")
        return result
    major = int(match.group(1))
    result.update(
        runtime="v1" if major == 1 else "v2" if major == 2 else "unknown",
        version=match.group(0),
        status="ok",
        detail=None if major in {1, 2} else f"unsupported major version {major}",
    )
    return result


def provider_entries(config: dict) -> list[dict]:
    entries: list[dict] = []
    for root_key in ("provider", "providers"):
        providers = config.get(root_key)
        if not isinstance(providers, dict):
            continue
        for name, body in providers.items():
            if not isinstance(body, dict):
                continue
            options = body.get("options")
            if isinstance(options, dict) and isinstance(options.get("baseURL"), str):
                entries.append(
                    {
                        "root_key": root_key,
                        "name": str(name),
                        "body": body,
                        "path": (root_key, name, "options", "baseURL"),
                        "url": options["baseURL"],
                    }
                )
            if isinstance(body.get("baseURL"), str):
                entries.append(
                    {
                        "root_key": root_key,
                        "name": str(name),
                        "body": body,
                        "path": (root_key, name, "baseURL"),
                        "url": body["baseURL"],
                    }
                )
    return entries


def provider_record_key(entry: dict) -> str:
    if entry["root_key"] == "provider":
        return entry["name"]
    return f"{entry['root_key']}:{entry['name']}"


def is_gateway_url(url: str) -> bool:
    return bool(re.match(r"^https?://127\.0\.0\.1:8787(?:/|$)", url.strip()))


def gateway_url_for(entry: dict) -> str:
    body = entry["body"]
    hints = " ".join(
        str(value)
        for value in (
            entry["name"],
            body.get("api", ""),
            body.get("npm", ""),
            entry["url"],
        )
    ).lower()
    return GATEWAY_ANTHROPIC_URL if "anthropic" in hints else GATEWAY_OPENAI_URL


def set_provider_url(config: dict, path: tuple, value: str) -> None:
    target = config
    for component in path[:-1]:
        target = target[component]
    target[path[-1]] = value


def plugin_path(entry) -> str | None:
    if isinstance(entry, str):
        return entry
    if isinstance(entry, list) and entry and isinstance(entry[0], str):
        return entry[0]
    return None


def omo_plugin_entries(config: dict) -> list[tuple[int, object]]:
    """Return OmO registrations by index, without returning other config values."""
    plugins = config.get("plugin", [])
    if not isinstance(plugins, list):
        raise ValueError("global opencode.json plugin field must be an array")
    entries = []
    for index, entry in enumerate(plugins):
        path = plugin_path(entry)
        if path and "oh-my-openagent" in path.casefold():
            entries.append((index, entry))
    return entries


def stack_status(root: Path, config_path: Path) -> dict:
    dirs = agent_dirs(root)
    agent_files = sorted(list_agent_files(root))
    result = {
        "agent_dirs": [relative_posix(directory, root) for directory in dirs],
        "agents_dir_exists": bool(dirs),
        "agent_files": agent_files,
        "omo_in_global": False,
        "stack": "native",
    }
    try:
        global_config = read_json(config_path)
        result["omo_in_global"] = bool(omo_plugin_entries(global_config))
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        result["error"] = str(exc)
    result["stack"] = "omo" if result["omo_in_global"] else "native"

    default_agent_name = None
    try:
        project_config = read_json(root / "opencode.json")
        candidate = project_config.get("default_agent")
        if isinstance(candidate, str) and candidate:
            default_agent_name = candidate
    except (OSError, ValueError, json.JSONDecodeError):
        default_agent_name = None
    if default_agent_name is not None:
        file_exists, file_mode = read_agent_mode(root, default_agent_name)
    else:
        file_exists, file_mode = False, None
    result["default_agent"] = {
        "configured": default_agent_name,
        "file_exists": file_exists,
        "mode": file_mode,
    }
    return result


def plugin_paths(config: dict, tuples_only: bool = False) -> set[str]:
    plugins = config.get("plugin")
    if not isinstance(plugins, list):
        return set()
    paths = set()
    for entry in plugins:
        if tuples_only and not isinstance(entry, list):
            continue
        path = plugin_path(entry)
        if path:
            paths.add(path)
    return paths


def raw_plugin_registrations(project_text: str, global_text: str) -> dict:
    registrations = {}
    for runtime, variants in ADAPTERS.items():
        for kind, path in variants.items():
            registrations[f"{kind}_{runtime}"] = {
                "path": path,
                "project": path in project_text,
                "global": path in global_text,
            }
    return registrations


def infer_adapter_runtime(config: dict) -> str:
    paths = plugin_paths(config)
    if any("/petfish-plugins/" in path or "/plugin/v2/" in path for path in paths):
        raise ValueError(V2_SWITCH_UNSUPPORTED)
    return "v1"


def sync_adapter_plugins(
    config: dict,
    runtime: str,
    epistemic_enabled: bool | None,
    epistemic_enforce: bool | None,
) -> None:
    if runtime not in ADAPTERS:
        raise ValueError(V2_SWITCH_UNSUPPORTED)
    plugins = config.get("plugin", [])
    if not isinstance(plugins, list):
        raise ValueError("opencode.json plugin field must be an array")
    governance_options: dict = {"enabled": True}
    epistemic_options: dict = {"enabled": False, "enforce": False}
    for entry in plugins:
        path = plugin_path(entry)
        if path not in ALL_ADAPTER_PATHS:
            continue
        _, kind = ADAPTER_VARIANT[path]
        options = entry[1] if isinstance(entry, list) and len(entry) > 1 else None
        if isinstance(options, dict):
            if kind == "governance":
                governance_options = copy.deepcopy(options)
            else:
                epistemic_options = copy.deepcopy(options)
    governance_options["enabled"] = True
    if epistemic_enabled is not None:
        epistemic_options["enabled"] = epistemic_enabled
        if not epistemic_enabled:
            epistemic_options["enforce"] = False
    epistemic_options.setdefault("enabled", False)
    epistemic_options.setdefault("enforce", False)
    if epistemic_enforce is not None:
        epistemic_options["enforce"] = epistemic_enforce
    retained = [
        entry for entry in plugins if plugin_path(entry) not in ALL_ADAPTER_PATHS
    ]
    retained.extend(
        [
            [ADAPTERS[runtime]["governance"], governance_options],
            [ADAPTERS[runtime]["epistemic"], epistemic_options],
        ]
    )
    config["plugin"] = retained


def probe_gateway(path: str, timeout: float = 3.0) -> dict:
    url = GATEWAY_ORIGIN + path
    started = utc_now()
    try:
        request = urllib.request.Request(url, method="GET")
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(request, timeout=timeout) as response:
            status = response.status
        latency = round((utc_now() - started).total_seconds() * 1000, 2)
        return {
            "url": url,
            "reachable": status == 200,
            "http_status": status,
            "latency_ms": latency,
            "error": None if status == 200 else f"HTTP {status}",
        }
    except Exception as exc:  # A health probe must never make status fail.
        latency = round((utc_now() - started).total_seconds() * 1000, 2)
        return {
            "url": url,
            "reachable": False,
            "http_status": None,
            "latency_ms": latency,
            "error": f"{type(exc).__name__}: {exc}",
        }


def file_presence(path: Path) -> dict:
    exists = path.is_file()
    return {
        "path": str(path),
        "exists": exists,
        "mtime": mtime_iso(path) if exists else None,
    }


def omo_state(home: Path) -> dict:
    unified = file_presence(home / ".omo" / "omo.jsonc")
    legacy = [
        file_presence(home / ".config" / "opencode" / "oh-my-openagent.json"),
        file_presence(home / ".config" / "opencode" / "oh-my-openagent.jsonc"),
    ]
    has_legacy = any(item["exists"] for item in legacy)
    if unified["exists"]:
        state = "unified"
        warning = None
    elif has_legacy:
        state = "legacy-only"
        warning = "unified config MISSING — legacy-only; OmO @latest would ignore it"
    else:
        state = "missing"
        warning = "unified config MISSING; OmO @latest has no unified config"
    return {
        "unified": unified,
        "legacy": legacy,
        "state": state,
        "warning": warning,
    }


def heartbeat_state(path: Path) -> dict:
    exists = path.is_file()
    age_minutes = None
    if exists:
        try:
            age_minutes = round(
                max(0.0, (utc_now().timestamp() - path.stat().st_mtime) / 60), 2
            )
        except OSError:
            exists = False
    return {
        "path": str(path),
        "exists": exists,
        "age_minutes": age_minutes,
        "fresh": bool(
            exists and age_minutes is not None and age_minutes < HEARTBEAT_FRESH_MINUTES
        ),
        "fresh_threshold_minutes": HEARTBEAT_FRESH_MINUTES,
    }


def safe_text(path: Path) -> tuple[str, str | None]:
    try:
        return path.read_text(encoding="utf-8"), None
    except FileNotFoundError:
        return "", None
    except OSError as exc:
        return "", str(exc)


def collect_status(root: Path, home: Path) -> dict:
    project_config_path = root / "opencode.json"
    project_mode_path = root / ".opencode" / "project-mode.yaml"
    opencode_global_path = global_config_path(home)

    runtime = detect_opencode_runtime()
    config_error = None
    config: dict = {}
    try:
        config = read_json(project_config_path)
    except FileNotFoundError:
        config_error = "opencode.json not found"
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        config_error = str(exc)
    entries = provider_entries(config)
    gateway_providers = sorted(
        {entry["name"] for entry in entries if is_gateway_url(entry["url"])}
    )

    mode, mode_errors, mode_exists = load_mode(project_mode_path)
    project_text, project_read_error = safe_text(project_config_path)
    global_text, global_read_error = safe_text(opencode_global_path)
    gateway = {
        "/health": probe_gateway("/health"),
        "/mcp/health": probe_gateway("/mcp/health"),
    }
    plugin_ok, plugin_detail = check_plugin_parity(root)
    md_ok, md_detail = check_agents_md_parity(root)
    portable_ok, portable_detail = check_agents_portable(root)
    pack_parity_ok, pack_parity_detail = check_agents_pack_parity(root)
    checks = {
        "plugin-parity": {"ok": plugin_ok, "detail": plugin_detail},
        "agents-md-parity": {"ok": md_ok, "detail": md_detail},
        "agents-portable": {"ok": portable_ok, "detail": portable_detail},
        "agents-pack-parity": {"ok": pack_parity_ok, "detail": pack_parity_detail},
        # The subprocess-heavy effective-permissions check is intentionally not
        # run by status (status must stay fast and read-only); use verify.
        "agent-permissions-effective": {"ok": None, "detail": "run verify"},
    }
    plugin_fresh = _plugin_code_fresh_report(root)
    checks["plugin-code-fresh"] = {
        "ok": plugin_fresh["ok"],
        "detail": plugin_fresh["detail"],
    }
    return {
        "command": "status",
        "project_root": str(root),
        "platform": platform.platform(),
        "runtime": runtime,
        "form": {
            "form": "gateway" if gateway_providers else "direct",
            "gateway_providers": gateway_providers,
            "provider_base_url_count": len(entries),
            "config_error": config_error,
        },
        "mode": {
            "path": str(project_mode_path),
            "exists": mode_exists,
            "depth": mode["depth"],
            "rigor": mode["rigor"],
            "orchestrator_guard": mode["orchestrator_guard"],
            "max_orchestrator_reads": mode["max_orchestrator_reads"],
            "orchestrator_agents": mode["orchestrator_agents"],
            "thrashing": mode["thrashing"],
            "epistemic": mode["epistemic"],
            "parse_errors": mode_errors,
        },
        "plugins": raw_plugin_registrations(project_text, global_text),
        "plugin_read_errors": {
            "project": project_read_error,
            "global": global_read_error,
        },
        "global_config_path": str(opencode_global_path),
        "stack": stack_status(root, opencode_global_path),
        "heartbeat": heartbeat_state(root / ".petfish" / "gateway" / "heartbeat.json"),
        "gateway": gateway,
        "omo": omo_state(home),
        "session_pid": plugin_fresh["session_pid"],
        "checks": checks,
    }


def print_status_human(report: dict) -> None:
    runtime = report["runtime"]
    print(f"Project: {report['project_root']}")
    print(f"Platform: {report['platform']}")
    print(
        f"OpenCode: {runtime['runtime']} ({runtime['version'] or runtime['status']})"
        + (f" — {runtime['detail']}" if runtime["detail"] else "")
    )
    form = report["form"]
    providers = ", ".join(form["gateway_providers"]) or "none"
    print(f"Form: {form['form']} (gateway providers: {providers})")
    if form["config_error"]:
        print(f"  config: {form['config_error']}")
    mode = report["mode"]
    print(
        "Mode: "
        f"depth={mode['depth']}, rigor={str(mode['rigor']).lower()}, "
        f"guard={mode['orchestrator_guard']}, "
        f"epistemic={mode['epistemic']}"
        + (" (defaults; file missing)" if not mode["exists"] else "")
    )
    for error in mode["parse_errors"]:
        print(f"  mode parse: {error}")
    print("Plugins (project/global):")
    for name, registration in report["plugins"].items():
        print(
            f"  {name}: {str(registration['project']).lower()}/"
            f"{str(registration['global']).lower()} ({registration['path']})"
        )
    stack = report["stack"]
    print(
        f"Stack: {stack['stack']} (OmO in global: {str(stack['omo_in_global']).lower()}, "
        f"native agents: {len(stack['agent_files'])}/{len(NATIVE_AGENT_FILES)})"
    )
    if stack.get("error"):
        print(f"  global config: {stack['error']}")
    heartbeat = report["heartbeat"]
    print(
        "Heartbeat: "
        + (
            f"age={heartbeat['age_minutes']} min, fresh={str(heartbeat['fresh']).lower()}"
            if heartbeat["exists"]
            else "missing"
        )
    )
    print("Gateway:")
    for endpoint, probe in report["gateway"].items():
        state = "reachable" if probe["reachable"] else "unreachable"
        detail = f", {probe['error']}" if probe["error"] else ""
        print(f"  {endpoint}: {state}, latency={probe['latency_ms']} ms{detail}")
    omo = report["omo"]
    print("OmO configuration (metadata only):")
    for item in [omo["unified"], *omo["legacy"]]:
        print(
            f"  {item['path']}: exists={str(item['exists']).lower()}, mtime={item['mtime']}"
        )
    if omo["warning"]:
        print(f"  WARNING: {omo['warning']}")


def empty_manifest() -> dict:
    return {
        "version": 1,
        "created_at": iso_now(),
        "updated_at": iso_now(),
        "gateway_initialized": False,
        "providers": {},
        "global_plugin": [],
        "default_agent": None,
        "backups": [],
        "history": [],
    }


def load_manifest(path: Path) -> dict:
    if not path.exists():
        return empty_manifest()
    manifest = read_json(path)
    manifest.setdefault("version", 1)
    manifest.setdefault("created_at", iso_now())
    manifest.setdefault("providers", {})
    manifest.setdefault("global_plugin", [])
    manifest.setdefault("default_agent", None)
    manifest.setdefault("backups", [])
    manifest.setdefault("history", [])
    manifest.setdefault("gateway_initialized", bool(manifest["providers"]))
    if not isinstance(manifest["providers"], dict):
        raise ValueError("switch manifest providers must be an object")
    if not isinstance(manifest["global_plugin"], list):
        raise ValueError("switch manifest global_plugin must be an array")
    if not isinstance(manifest["backups"], list):
        raise ValueError("switch manifest backups must be an array")
    return manifest


def backup_file(path: Path, target_name: str, root: Path, stamp: str) -> dict | None:
    if not path.is_file():
        return None
    backup_dir = root / ".petfish" / "backups"
    backup_dir.mkdir(parents=True, exist_ok=True)
    backup_path = backup_dir / f"{target_name}.{stamp}.bak"
    shutil.copy2(path, backup_path)
    return {
        "timestamp": stamp,
        "target": target_name,
        "path": relative_posix(backup_path, root),
    }


def validate_config_file(path: Path) -> None:
    read_json(path)


def validate_mode_file(path: Path) -> None:
    _, errors = parse_mode_text(path.read_text(encoding="utf-8"))
    if errors:
        raise ValueError("; ".join(errors))


def command_switch(args: argparse.Namespace, root: Path) -> tuple[dict, int]:
    selected = {
        "form": args.form,
        "guard": args.guard,
        "depth": args.depth,
        "rigor": args.rigor,
        "epistemic": args.epistemic,
        "runtime": args.runtime,
        "stack": getattr(args, "stack", None),
        "enforce": None,
    }
    if args.profile == "native":
        selected.update(stack="native", form="direct", guard="strict", epistemic="off")
    elif args.profile == "daily":
        selected.update(form="direct", guard="strict", epistemic="off")
    elif args.profile == "research":
        selected.update(
            form="gateway",
            guard="strict",
            epistemic="on",
            depth="balanced",
            enforce=False,
        )
    elif args.profile == "paper":
        selected.update(
            form="gateway",
            guard="strict",
            epistemic="on",
            depth="thorough",
            rigor="on",
            enforce=True,
        )
    elif args.profile == "solo":
        selected.update(guard="off", epistemic="off")
    # Explicit flags take precedence over profile presets.
    for key in ("form", "guard", "depth", "rigor", "epistemic", "runtime", "stack"):
        value = getattr(args, key)
        if value is not None:
            selected[key] = value

    changes: list[dict] = []
    notes: list[str] = []
    backups: list[dict] = []
    project_config_path = root / "opencode.json"
    project_mode_path = root / ".opencode" / "project-mode.yaml"
    manifest_path = root / ".petfish" / "backups" / "switch-manifest.json"
    opencode_global_path = global_config_path()
    global_config: dict | None = None
    updated_global_config: dict | None = None

    try:
        if selected["runtime"] == "v2":
            raise ValueError(V2_SWITCH_UNSUPPORTED)
        if (
            selected["runtime"] == "auto"
            and detect_opencode_runtime()["runtime"] == "v2"
        ):
            raise ValueError(V2_SWITCH_UNSUPPORTED)
        config = read_json(project_config_path) if project_config_path.exists() else {}
        updated_config = copy.deepcopy(config)
        manifest = load_manifest(manifest_path)
        original_manifest = copy.deepcopy(manifest)
        mode_exists = project_mode_path.exists()
        original_mode_text = (
            project_mode_path.read_text(encoding="utf-8") if mode_exists else ""
        )
        updated_mode_text = (
            original_mode_text if mode_exists else DEFAULT_MODE_YAML
        )
        if mode_exists:
            _, mode_errors = parse_mode_text(original_mode_text)
            if mode_errors and any(selected[key] for key in ("guard", "depth", "rigor")):
                raise ValueError("invalid project-mode.yaml: " + "; ".join(mode_errors))

        if selected["stack"] == "native":
            missing_agents = missing_native_agents(root)
            if missing_agents:
                raise ValueError(
                    "native stack requires all 11 .opencode/agent files; missing: "
                    + ", ".join(missing_agents)
                )

        recorded_global_plugins = manifest["global_plugin"]
        if selected["stack"] == "omo" and not recorded_global_plugins:
            notes.append("OmO restore is a no-op: no global plugin entries are recorded.")
        elif selected["stack"] is not None:
            global_config = read_json(opencode_global_path)
            updated_global_config = copy.deepcopy(global_config)
            # Validate the plugin array before planning either stack operation.
            omo_plugin_entries(global_config)

            if selected["stack"] == "native":
                removed = omo_plugin_entries(global_config)
                if not removed:
                    notes.append(
                        "Native stack is already active: no OmO global plugin entry found."
                    )
                else:
                    removed_indexes = {index for index, _ in removed}
                    updated_global_config["plugin"] = [
                        copy.deepcopy(entry)
                        for index, entry in enumerate(global_config.get("plugin", []))
                        if index not in removed_indexes
                    ]
                    manifest["global_plugin"] = [
                        {"index": index, "entry": copy.deepcopy(entry)}
                        for index, entry in removed
                    ]
                    changes.extend(
                        [
                            {
                                "target": "global-opencode.json",
                                "field": "plugin",
                                "action": "remove-omo",
                            },
                            {
                                "target": ".opencode/agent or .opencode/agents",
                                "action": "verify-native-roster",
                            },
                        ]
                    )
                    notes.append(
                        f"Removed {len(removed)} OmO global plugin registration(s); "
                        "recorded them verbatim in the switch manifest."
                    )
            else:
                records = []
                for record in recorded_global_plugins:
                    if not isinstance(record, dict) or "entry" not in record:
                        raise ValueError(
                            "switch manifest global_plugin entries must contain index and entry"
                        )
                    index = record.get("index")
                    if (
                        not isinstance(index, int)
                        or isinstance(index, bool)
                        or index < 0
                    ):
                        index = None
                    records.append((index, copy.deepcopy(record["entry"])))
                records.sort(
                    key=lambda item: (item[0] is None, item[0] if item[0] is not None else 0)
                )
                updated_plugins = copy.deepcopy(global_config.get("plugin", []))
                restored_count = 0
                present_count = 0
                for index, entry in records:
                    if entry in updated_plugins:
                        present_count += 1
                        continue
                    if index is not None and index <= len(updated_plugins):
                        updated_plugins.insert(index, entry)
                    else:
                        updated_plugins.append(entry)
                    restored_count += 1
                if restored_count:
                    updated_global_config["plugin"] = updated_plugins
                    changes.append(
                        {
                            "target": "global-opencode.json",
                            "field": "plugin",
                            "action": "restore-omo",
                        }
                    )
                manifest["global_plugin"] = []
                notes.append(
                    f"Restored {restored_count} OmO global plugin registration(s); "
                    f"{present_count} recorded registration(s) were already present."
                )

        # Default primary agent: --default-agent wins; otherwise --stack decides.
        # native implies sisyphus; omo removes the key so OmO can manage the agent.
        default_agent_action: tuple[str, str | None] | None = None
        if args.default_agent is not None:
            default_agent_action = ("set", args.default_agent)
        elif selected["stack"] == "native":
            default_agent_action = ("set", "sisyphus")
        elif selected["stack"] == "omo":
            default_agent_action = ("remove", None)

        if default_agent_action is not None:
            action, agent_name = default_agent_action
            if action == "set":
                if not agent_name:
                    raise ValueError("default agent name must not be empty")
                exists, agent_mode = read_agent_mode(root, agent_name)
                if not exists:
                    raise ValueError(
                        "default agent file not found: "
                        f"{agent_name}.md under .opencode/agent or .opencode/agents"
                    )
                if agent_mode is not None and agent_mode not in ("primary", "all"):
                    raise ValueError(
                        f"agent {agent_name} has mode={agent_mode}; "
                        "expected primary or all"
                    )
                if updated_config.get("default_agent") != agent_name:
                    updated_config["default_agent"] = agent_name
                    changes.append(
                        {
                            "target": "opencode.json",
                            "field": "default_agent",
                            "action": "set",
                            "value": agent_name,
                        }
                    )
            elif "default_agent" in updated_config:
                previous_default_agent = updated_config.pop("default_agent")
                manifest["default_agent"] = previous_default_agent
                changes.append(
                    {
                        "target": "opencode.json",
                        "field": "default_agent",
                        "action": "remove",
                    }
                )
            else:
                notes.append("default_agent already absent; nothing to remove.")

        entries = provider_entries(updated_config)
        if selected["form"] == "gateway":
            first_gateway = not manifest.get("gateway_initialized", False)
            if first_gateway:
                records = {}
                for entry in entries:
                    key = provider_record_key(entry)
                    records[key] = {
                        "name": entry["name"],
                        "root_key": entry["root_key"],
                        "original_base_url": entry["url"],
                        "gateway_base_url": gateway_url_for(entry),
                    }
                manifest["providers"] = records
                manifest["gateway_initialized"] = True
                notes.append(
                    f"Recorded {len(records)} provider baseURL(s) on first gateway switch."
                )
            current_by_key = {provider_record_key(entry): entry for entry in entries}
            for key, record in manifest["providers"].items():
                entry = current_by_key.get(key)
                if not entry:
                    notes.append(f"Recorded provider is absent; skipped: {key}")
                    continue
                desired = record["gateway_base_url"]
                if entry["url"] != desired:
                    set_provider_url(updated_config, entry["path"], desired)
                    changes.append(
                        {
                            "target": "opencode.json",
                            "field": ".".join(map(str, entry["path"])),
                            "action": "set-gateway-baseURL",
                        }
                    )
        elif selected["form"] == "direct":
            if not manifest.get("gateway_initialized", False):
                notes.append("No first-gateway manifest; no provider baseURLs changed.")
            current_by_key = {provider_record_key(entry): entry for entry in entries}
            for key, record in manifest["providers"].items():
                entry = current_by_key.get(key)
                if not entry:
                    notes.append(f"Recorded provider is absent; skipped: {key}")
                    continue
                desired = record["original_base_url"]
                if entry["url"] != desired:
                    set_provider_url(updated_config, entry["path"], desired)
                    changes.append(
                        {
                            "target": "opencode.json",
                            "field": ".".join(map(str, entry["path"])),
                            "action": "restore-original-baseURL",
                        }
                    )

        plugin_update = selected["epistemic"] is not None or selected["runtime"] is not None
        if plugin_update:
            if selected["runtime"] == "auto":
                runtime = detect_opencode_runtime()["runtime"]
                if runtime == "v2":
                    raise ValueError(V2_SWITCH_UNSUPPORTED)
                if runtime not in ADAPTERS:
                    raise ValueError("cannot auto-select adapter: OpenCode runtime unknown")
            elif selected["runtime"] in ADAPTERS:
                runtime = selected["runtime"]
            else:
                runtime = infer_adapter_runtime(updated_config)
            before_plugins = copy.deepcopy(updated_config.get("plugin", []))
            sync_adapter_plugins(
                updated_config,
                runtime,
                epistemic_enabled=(
                    None
                    if selected["epistemic"] is None
                    else selected["epistemic"] == "on"
                ),
                epistemic_enforce=selected["enforce"],
            )
            if before_plugins != updated_config.get("plugin", []):
                epistemic_value = None
                for entry in updated_config["plugin"]:
                    if plugin_path(entry) == ADAPTERS[runtime]["epistemic"]:
                        epistemic_value = entry[1]
                changes.append(
                    {
                        "target": "opencode.json",
                        "field": "plugin",
                        "action": "sync-adapters",
                        "runtime": runtime,
                        "epistemic_options": epistemic_value,
                    }
                )

        for key, yaml_value in (
            ("orchestrator_guard", selected["guard"]),
            ("depth", selected["depth"]),
            ("rigor", {"on": "true", "off": "false"}.get(selected["rigor"])),
        ):
            if yaml_value is None:
                continue
            updated_mode_text, changed = set_mode_scalar(
                updated_mode_text, key, yaml_value
            )
            if changed:
                changes.append(
                    {
                        "target": "project-mode.yaml",
                        "field": key,
                        "action": "set",
                        "value": yaml_value,
                    }
                )

        # epistemic.enabled / enforce_reset live in project-mode.yaml — this is
        # the switch the epistemic plugin actually reads (tuple options are only
        # decorative), so --epistemic / profiles must write it here too.
        if selected["epistemic"] is not None:
            if mode_exists:
                mode_doc, _ = parse_mode_text(original_mode_text)
            else:
                mode_doc = copy.deepcopy(MODE_DEFAULTS)
            epistemic_raw = mode_doc.get("epistemic")
            epistemic_cfg = epistemic_raw if isinstance(epistemic_raw, dict) else {}
            enabled_value = "true" if selected["epistemic"] == "on" else "false"
            if selected["epistemic"] == "off":
                enforce_value = "false"
            elif selected["enforce"] is not None:
                enforce_value = "true" if selected["enforce"] else "false"
            else:
                enforce_value = (
                    "true"
                    if epistemic_cfg.get("enforce_reset", False) is True
                    else "false"
                )
            for nested_key, nested_value in (
                ("enabled", enabled_value),
                ("enforce_reset", enforce_value),
            ):
                updated_mode_text, nested_changed = set_mode_section_scalar(
                    updated_mode_text, "epistemic", nested_key, nested_value
                )
                if nested_changed:
                    changes.append(
                        {
                            "target": "project-mode.yaml",
                            "field": f"epistemic.{nested_key}",
                            "action": "set",
                            "value": nested_value,
                        }
                    )

        if not mode_exists and any(
            selected[key] is not None
            for key in ("guard", "depth", "rigor", "epistemic")
        ):
            changes.insert(
                0,
                {
                    "target": "project-mode.yaml",
                    "action": "create-with-extended-defaults",
                },
            )

        config_changed = updated_config != config
        global_changed = (
            global_config is not None and updated_global_config != global_config
        )
        mode_changed = updated_mode_text != original_mode_text and (
            mode_exists or any(
                selected[key] is not None
                for key in ("guard", "depth", "rigor", "epistemic")
            )
        )
        manifest_changed = manifest != original_manifest
        if (
            not config_changed
            and not global_changed
            and not mode_changed
            and not manifest_changed
        ):
            return {
                "command": "switch",
                "success": True,
                "dry_run": args.dry_run,
                "changes": [],
                "notes": notes + ["No changes needed."],
                "backups": [],
            }, 0

        if args.dry_run:
            return {
                "command": "switch",
                "success": True,
                "dry_run": True,
                "changes": changes,
                "notes": notes,
                "would_write": [
                    name
                    for name, needed in (
                        (
                            "opencode.json",
                            config_changed
                            or (manifest_changed and selected["stack"] is None),
                        ),
                        ("global-opencode.json", global_changed),
                        ("project-mode.yaml", mode_changed),
                        ("switch-manifest.json", True),
                    )
                    if needed
                ],
                "backups": [],
            }, 0

        stamp = timestamp_for_filename()
        previous_files: list[dict] = []
        try:
            if config_changed or (manifest_changed and selected["stack"] is None):
                backup = backup_file(
                    project_config_path, "opencode.json", root, stamp
                )
                if backup:
                    backups.append(backup)
                previous_files.append(
                    {
                        "path": project_config_path,
                        "kind": "json",
                        "previous": (
                            project_config_path.read_bytes()
                            if project_config_path.exists()
                            else None
                        ),
                        "backup": (
                            (root / backup["path"]) if backup else None
                        ),
                    }
                )
                if config_changed:
                    atomic_write_text(
                        project_config_path,
                        json.dumps(updated_config, ensure_ascii=False, indent=2) + "\n",
                    )
                    validate_config_file(project_config_path)
            if global_changed:
                backup = backup_file(
                    opencode_global_path, "global-opencode.json", root, stamp
                )
                if backup:
                    backups.append(backup)
                previous_files.append(
                    {
                        "path": opencode_global_path,
                        "kind": "json",
                        "previous": (
                            opencode_global_path.read_bytes()
                            if opencode_global_path.exists()
                            else None
                        ),
                        "backup": (
                            (root / backup["path"]) if backup else None
                        ),
                    }
                )
                atomic_write_text(
                    opencode_global_path,
                    json.dumps(updated_global_config, ensure_ascii=False, indent=2) + "\n",
                )
                validate_config_file(opencode_global_path)
            if mode_changed:
                backup = backup_file(
                    project_mode_path, "project-mode.yaml", root, stamp
                )
                if backup:
                    backups.append(backup)
                previous_files.append(
                    {
                        "path": project_mode_path,
                        "kind": "mode",
                        "previous": (
                            project_mode_path.read_bytes()
                            if project_mode_path.exists()
                            else None
                        ),
                        "backup": (
                            (root / backup["path"]) if backup else None
                        ),
                    }
                )
                atomic_write_text(project_mode_path, updated_mode_text)
                validate_mode_file(project_mode_path)

            manifest["updated_at"] = iso_now()
            manifest["backups"].extend(backups)
            manifest["history"].append(
                {
                    "timestamp": stamp,
                    "action": "switch",
                    "profile": args.profile,
                    "changes": changes,
                    "backups": backups,
                }
            )
            previous_files.append(
                {
                    "path": manifest_path,
                    "kind": "json",
                    "previous": (
                        manifest_path.read_bytes() if manifest_path.exists() else None
                    ),
                    "backup": None,
                }
            )
            write_json(manifest_path, manifest)
            validate_config_file(manifest_path)
        except Exception as exc:
            restore_errors = []
            for item in previous_files:
                try:
                    if item["previous"] is not None:
                        item["path"].write_bytes(item["previous"])
                    elif item["backup"]:
                        shutil.copy2(item["backup"], item["path"])
                    else:
                        try:
                            item["path"].unlink()
                        except FileNotFoundError:
                            pass
                except OSError as restore_exc:
                    restore_errors.append(str(restore_exc))
            raise RuntimeError(
                f"write/parse failed ({type(exc).__name__}: {exc}); backups restored"
                + ("; " + "; ".join(restore_errors) if restore_errors else "")
            )

        return {
            "command": "switch",
            "success": True,
            "dry_run": False,
            "changes": changes,
            "notes": notes,
            "backups": backups,
            "manifest": relative_posix(manifest_path, root),
        }, 0
    except Exception as exc:
        return {
            "command": "switch",
            "success": False,
            "dry_run": args.dry_run,
            "changes": changes,
            "notes": notes,
            "backups": backups,
            "error": str(exc),
        }, 1


def print_switch_human(report: dict) -> None:
    prefix = "DRY-RUN" if report.get("dry_run") else "SWITCH"
    print(f"{prefix}: {'OK' if report.get('success') else 'FAILED'}")
    for change in report.get("changes", []):
        target = change.get("target", "manifest")
        field = change.get("field", change.get("action", "change"))
        print(f"  {target}: {change.get('action')} {field}")
    for note in report.get("notes", []):
        print(f"  note: {note}")
    for backup in report.get("backups", []):
        print(f"  backup: {backup['path']}")
    if report.get("error"):
        print(f"  error: {report['error']}")


PACK_ROOT = Path("packs") / "core" / "petfish-companion-skill"
PLUGIN_ENTRY_FILES = ("governance.ts", "epistemic.ts")
TRACE_FORMAT_PREFIX = "\U0001F41F [trace] step0="
TRACE_MARKER = "<pf-gov-compatible/>"
PORTABLE_PATH_PATTERNS = (
    "C:/Users/",
    "C:\\Users\\",
    "D:/MyWorkSpaces",
    "D:\\MyWorkSpaces",
    ".config/opencode",
    ".local/share/opencode",
    "epistemic-harness",
    "tool-output",
)


def _plugin_trees(root: Path) -> list[tuple[str, Path]]:
    """Return the three governance-plugin trees as (label, path) pairs."""
    return [
        ("lib", root / "lib" / "plugin"),
        (".opencode", root / ".opencode" / "plugin"),
        ("pack", root / PACK_ROOT / ".opencode" / "plugin"),
    ]


def check_plugin_parity(root: Path) -> tuple[bool, str]:
    """Compare SHA-256 of the governance/epistemic runtime files across 3 trees.

    Compares the two entrypoints plus every non-test file in each tree's lib/
    directory. Test files (*.test.ts/*.test.mjs) are intentionally excluded.
    A missing file or differing hash is a failure.
    """
    trees = _plugin_trees(root)

    # Canonical runtime file set (relative to a plugin tree): entrypoints plus
    # the union of non-test files found directly inside each tree's lib/ dir.
    file_set: list[str] = list(PLUGIN_ENTRY_FILES)
    lib_names: list[str] = []
    for _, base in trees:
        lib_dir = base / "lib"
        if not lib_dir.is_dir():
            continue
        for entry in sorted(lib_dir.iterdir()):
            if not entry.is_file():
                continue
            name = entry.name
            if re.search(r"\.test\.(ts|mjs)$", name):
                continue
            if name not in lib_names:
                lib_names.append(name)
    file_set.extend(f"lib/{name}" for name in sorted(lib_names))

    missing: list[str] = []
    differing: list[str] = []
    compared = 0
    for rel in file_set:
        compared += 1
        hashes: dict[str, str] = {}
        absent: list[str] = []
        for label, base in trees:
            path = base / Path(rel)
            if not path.is_file():
                absent.append(label)
                continue
            try:
                digest = hashlib.sha256(path.read_bytes()).hexdigest()
            except OSError as exc:
                absent.append(f"{label}({exc})")
                continue
            hashes[label] = digest
        if absent:
            missing.append(f"{rel} missing in [{', '.join(absent)}]")
            continue
        if len(set(hashes.values())) > 1:
            summary = ", ".join(f"{label}={digest[:8]}" for label, digest in hashes.items())
            differing.append(f"{rel} ({summary})")

    problems = missing + differing
    if problems:
        return False, "; ".join(problems)
    return True, f"files={compared} identical across 3 trees"


def _extract_trace_line(text: str) -> list[str]:
    """Return the stripped trace FORMAT lines that begin with the prefix."""
    matches = []
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith(TRACE_FORMAT_PREFIX):
            matches.append(stripped)
    return matches


def check_agents_md_parity(root: Path) -> tuple[bool, str]:
    """Assert the repo-root AGENTS.md and the pack copy agree on the gateway-trace contract.

    (1) Each file has exactly one trace format line and the two are identical.
    (2) Every step key listed in verify_trace.py's EXPECTED_STEPS appears as a
        short field (key before the first '-') in that trace format line.
    (3) A missing AGENTS.md is a failure naming the path.
    """
    root_agents = root / "AGENTS.md"
    pack_agents = root / PACK_ROOT / "AGENTS.md"
    validator = root / PACK_ROOT / ".opencode" / "skills" / "fish-brain" / "validators" / "verify_trace.py"

    failures: list[str] = []
    if not root_agents.is_file():
        failures.append(f"missing AGENTS.md: {root_agents}")
    if not pack_agents.is_file():
        failures.append(f"missing AGENTS.md: {pack_agents}")

    root_line = None
    pack_line = None
    if root_agents.is_file():
        try:
            root_lines = _extract_trace_line(root_agents.read_text(encoding="utf-8-sig"))
        except OSError as exc:
            failures.append(f"cannot read {root_agents.name}: {exc}")
            root_lines = []
        if len(root_lines) == 1:
            root_line = root_lines[0]
        elif not root_lines:
            failures.append("root AGENTS.md: trace format line missing")
        else:
            failures.append(f"root AGENTS.md: expected 1 trace line, found {len(root_lines)}")
    if pack_agents.is_file():
        try:
            pack_lines = _extract_trace_line(pack_agents.read_text(encoding="utf-8-sig"))
        except OSError as exc:
            failures.append(f"cannot read pack {pack_agents.name}: {exc}")
            pack_lines = []
        if len(pack_lines) == 1:
            pack_line = pack_lines[0]
        elif not pack_lines:
            failures.append("pack AGENTS.md: trace format line missing")
        else:
            failures.append(f"pack AGENTS.md: expected 1 trace line, found {len(pack_lines)}")

    if root_line is not None and pack_line is not None and root_line != pack_line:
        failures.append("trace format lines differ between root and pack AGENTS.md")

    # (2) Cross-check the trace line against verify_trace.py EXPECTED_STEPS.
    format_line = root_line if root_line is not None else pack_line
    step_keys: list[str] = []
    if not validator.is_file():
        failures.append(f"missing validator: {validator}")
    else:
        try:
            validator_text = validator.read_text(encoding="utf-8")
        except OSError as exc:
            failures.append(f"cannot read validator: {exc}")
            validator_text = ""
        match = re.search(r"EXPECTED_STEPS\s*=\s*\[(.*?)\]", validator_text, re.DOTALL)
        if not match:
            failures.append("EXPECTED_STEPS list not found in verify_trace.py")
        else:
            step_keys = re.findall(r"[\"']([^\"']+)[\"']", match.group(1))
    if format_line is not None:
        for key in step_keys:
            short = key.split("-", 1)[0]
            if f"{short}=" not in format_line:
                failures.append(f"trace format missing field for step key {key}")

    if failures:
        return False, "; ".join(failures)
    return True, f"trace-format identical; steps={len(step_keys)}/{len(step_keys)} present"


def _frontmatter_has_edit_deny(text: str) -> bool:
    """True if the YAML frontmatter's permission block declares edit: deny."""
    match = re.search(r"\A---[ \t]*\r?\n(.*?)\r?\n---", text, re.DOTALL)
    if not match:
        return False
    in_permission = False
    for line in match.group(1).splitlines():
        if re.match(r"^permission\s*:\s*$", line):
            in_permission = True
            continue
        if in_permission:
            if line and not line[0].isspace():
                in_permission = False
                continue
            if re.match(r"^\s+edit\s*:\s*deny\b", line):
                return True
    return False


def _norm_permission_path(value) -> str:
    """Normalize a permission path: backslashes->/-slashes, strip trailing /*, casefold."""
    text = str(value).replace("\\", "/")
    if text.endswith("/*"):
        text = text[:-2]
    return text.casefold()


def _frontmatter_has_model_key(text: str) -> bool:
    """True if the YAML frontmatter declares a ``model:`` key.

    Shipped/dev agent files must not pin models; bindings live in the project
    ``opencode.json`` under ``agent.<id>.model``.
    """
    match = re.search(r"\A---[ \t]*\r?\n(.*?)\r?\n---", text, re.DOTALL)
    if not match:
        return False
    return bool(re.search(r"(?m)^model[ \t]*:", match.group(1)))


def check_agent_permissions_effective(root: Path) -> tuple[bool, str]:
    """Verify EFFECTIVE agent permissions via `opencode debug agent <name>`.

    Confirms each project-config external_directory path resolves to an
    effective allow rule, enforces read-only tools for edit:deny agents, and
    flags the inert plural `permissions:` key. Fails if opencode is absent.
    """
    executable = shutil.which("opencode")
    if not executable:
        return False, "opencode not on PATH"

    try:
        config = read_json(root / "opencode.json")
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        return False, f"cannot read opencode.json: {exc}"
    agents_cfg = config.get("agent")
    if not isinstance(agents_cfg, dict):
        agents_cfg = None

    failures: list[str] = []
    readonly_count = 0
    writer_count = 0
    ok_count = 0
    paths_checked = 0
    models_checked = 0
    agent_total = len(NATIVE_AGENT_FILES)

    for filename in NATIVE_AGENT_FILES:
        name = filename[:-3] if filename.endswith(".md") else filename
        issues: list[str] = []

        agent_path = find_agent_file(root, filename)
        if agent_path is None:
            frontmatter_text = ""
            issues.append(f"cannot find {filename} in agent dirs")
        else:
            try:
                frontmatter_text = agent_path.read_text(encoding="utf-8-sig")
            except OSError as exc:
                frontmatter_text = ""
                issues.append(f"cannot read {filename}: {exc}")
        readonly = _frontmatter_has_edit_deny(frontmatter_text)
        if readonly:
            readonly_count += 1
        else:
            writer_count += 1

        try:
            completed = subprocess.run(
                [executable, "debug", "agent", name],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
                check=False,
                shell=False,
                cwd=str(root),
            )
        except subprocess.TimeoutExpired:
            failures.append(f"{name}: opencode debug agent timed out")
            continue
        except OSError as exc:
            failures.append(f"{name}: opencode debug agent failed: {exc}")
            continue

        stdout = completed.stdout or ""
        stderr = completed.stderr or ""
        if completed.returncode != 0:
            failures.append(
                f"{name}: debug exit {completed.returncode}: {stderr.strip()[:200]}"
            )
            continue
        try:
            debug = json.loads(stdout) if stdout.strip() else None
        except json.JSONDecodeError:
            debug = None
        if not isinstance(debug, dict):
            failures.append(
                f"{name}: unparseable debug output: {stderr.strip()[:200]}"
            )
            continue

        eff = debug.get("permission")
        if not isinstance(eff, list):
            eff = []
        options = debug.get("options")
        if isinstance(options, dict) and options.get("permissions"):
            issues.append("inert plural permissions key in frontmatter")
        tools = debug.get("tools")
        if not isinstance(tools, dict):
            tools = {}
        edit_flag = tools.get("edit")
        write_flag = tools.get("write")

        has_edit_deny_rule = any(
            isinstance(rule, dict)
            and rule.get("permission") == "edit"
            and rule.get("action") == "deny"
            for rule in eff
        )
        if readonly:
            if edit_flag is not False:
                issues.append(f"readonly but tools.edit={edit_flag}")
            if write_flag is not False:
                issues.append(f"readonly but tools.write={write_flag}")
            if not has_edit_deny_rule:
                issues.append("no effective edit=deny rule")
        else:
            if edit_flag is not True:
                issues.append(f"writer but tools.edit={edit_flag}")

        if agents_cfg is None:
            issues.append("no project-config permission entry")
        else:
            agent_block = agents_cfg.get(name)
            configured_model = (
                agent_block.get("model") if isinstance(agent_block, dict) else None
            )
            if isinstance(configured_model, str) and configured_model:
                models_checked += 1
                resolved_model = None
                debug_model = debug.get("model")
                if isinstance(debug_model, dict):
                    provider_id = debug_model.get("providerID")
                    model_id = debug_model.get("modelID")
                    if isinstance(provider_id, str) and isinstance(model_id, str):
                        resolved_model = f"{provider_id}/{model_id}"
                if resolved_model != configured_model:
                    issues.append(
                        "model binding expected "
                        f"{configured_model} actual {resolved_model}"
                    )
            permission = (
                agent_block.get("permission") if isinstance(agent_block, dict) else None
            )
            if not isinstance(permission, dict):
                issues.append("no project-config permission entry")
            else:
                ext = permission.get("external_directory")
                if isinstance(ext, dict):
                    effective_patterns = {
                        _norm_permission_path(rule.get("pattern", ""))
                        for rule in eff
                        if isinstance(rule, dict)
                        and rule.get("permission") == "external_directory"
                        and rule.get("action") == "allow"
                    }
                    for path_key in ext.keys():
                        paths_checked += 1
                        if _norm_permission_path(path_key) not in effective_patterns:
                            issues.append(f"configured path not effective: {path_key}")

        if issues:
            failures.extend(f"{name}: {item}" for item in issues)
        else:
            ok_count += 1

    if failures:
        return False, "; ".join(failures)
    return (
        True,
        f"agents={agent_total} ok={ok_count} readonly={readonly_count} "
        f"writers={writer_count} paths={paths_checked} models={models_checked}",
    )


def check_agents_portable(root: Path) -> tuple[bool, str]:
    """Scan the agent payloads for machine-specific absolute paths and markers.

    Flags any machine-specific path (case-insensitive) and any file that does
    not end (ignoring trailing whitespace) with the <pf-gov-compatible/> marker.
    """
    failures: list[str] = []
    machine_paths = 0
    markers = 0
    total = 0
    lowered_patterns = [pattern.casefold() for pattern in PORTABLE_PATH_PATTERNS]

    for filename in NATIVE_AGENT_FILES:
        total += 1
        path = find_agent_file(root, filename)
        if path is None:
            failures.append(f"{filename}: file missing")
            continue
        try:
            text = path.read_text(encoding="utf-8-sig")
        except OSError as exc:
            failures.append(f"{filename}: cannot read ({exc})")
            continue
        for line_number, line in enumerate(text.splitlines(), 1):
            lowered = line.casefold()
            for pattern, lowered_pattern in zip(
                PORTABLE_PATH_PATTERNS, lowered_patterns
            ):
                if lowered_pattern in lowered:
                    machine_paths += 1
                    failures.append(
                        f"{filename}:{line_number}: machine path {pattern!r}"
                    )
        if text.rstrip().endswith(TRACE_MARKER):
            markers += 1
        else:
            failures.append(f"{filename}: missing trailing marker {TRACE_MARKER}")
        if _frontmatter_has_model_key(text):
            failures.append(
                f"{filename}: frontmatter pins a model "
                "(bindings belong in project opencode.json)"
            )

    if failures:
        return False, "; ".join(failures)
    return True, f"files={total} machine_paths={machine_paths} markers={markers}"


def _sha256_file(path: Path) -> str:
    hasher = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            hasher.update(chunk)
    return hasher.hexdigest()


def check_agents_pack_parity(root: Path) -> tuple[bool, str]:
    """Each repo agent file must be byte-identical (SHA-256) to its pack copy.

    Compares the file resolved via the layout-agnostic agent-dir lookup against
    ``packs/core/petfish-companion-skill/.opencode/agents/<name>.md``.
    """
    pack_dir = root / PACK_ROOT / ".opencode" / "agents"
    failures: list[str] = []
    identical = 0
    for filename in NATIVE_AGENT_FILES:
        repo_file = find_agent_file(root, filename)
        if repo_file is None:
            failures.append(f"{filename}: missing from agent dirs")
            continue
        pack_file = pack_dir / filename
        if not pack_file.is_file():
            failures.append(f"{filename}: missing pack copy")
            continue
        if _sha256_file(repo_file) != _sha256_file(pack_file):
            failures.append(f"{filename}: differs from pack copy")
            continue
        identical += 1
    if failures:
        return False, "; ".join(failures)
    return True, f"agents={len(NATIVE_AGENT_FILES)} identical={identical}"


PLUGIN_RUNTIME_FILES = (
    ".opencode/plugin/governance.ts",
    ".opencode/plugin/epistemic.ts",
)


def _runtime_plugin_files(root: Path) -> list[Path]:
    """Return the plugin files OpenCode actually loads (the v1 runtime tree)."""
    files = [root / relative for relative in PLUGIN_RUNTIME_FILES]
    lib_dir = root / ".opencode" / "plugin" / "lib"
    try:
        if lib_dir.is_dir():
            for candidate in sorted(lib_dir.rglob("*")):
                if candidate.is_file() and ".test." not in candidate.name:
                    files.append(candidate)
    except OSError:
        pass
    return files


def _newest_plugin_mtime(root: Path) -> tuple[float | None, Path | None]:
    newest_mtime: float | None = None
    newest_path: Path | None = None
    for path in _runtime_plugin_files(root):
        try:
            mtime = path.stat().st_mtime
        except OSError:
            continue
        if newest_mtime is None or mtime > newest_mtime:
            newest_mtime = mtime
            newest_path = path
    return newest_mtime, newest_path


def _parse_iso_datetime(text: str) -> datetime | None:
    """Parse an ISO-8601 timestamp; normalize aware values to local naive."""
    candidate = (text or "").strip()
    if not candidate:
        return None
    candidate = candidate.replace("Z", "+00:00")
    trimmed = re.match(r"^(.*\.\d{6})\d+(.*)$", candidate)
    if trimmed:
        candidate = trimmed.group(1) + trimmed.group(2)
    try:
        parsed = datetime.fromisoformat(candidate)
    except ValueError:
        return None
    if parsed.tzinfo is not None:
        parsed = parsed.astimezone().replace(tzinfo=None)
    return parsed


_WINDOWS_ANCESTOR_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
$start = 0
try { $start = [int]$env:PF_ANCESTOR_START_PID } catch { $start = 0 }
$map = @{}
try { Get-CimInstance Win32_Process | ForEach-Object { $map[[int]$_.ProcessId] = $_ } } catch { exit 0 }
$cur = $start
$guard = 0
while ($cur -gt 0 -and $guard -lt 64) {
  if (-not $map.ContainsKey([int]$cur)) { break }
  $p = $map[[int]$cur]
  $name = [string]$p.Name
  if ($name) {
    $low = $name.ToLowerInvariant()
    if ($low -like 'opencode*') {
      $cd = $p.CreationDate
      if ($cd -is [datetime]) {
        Write-Output ("{0}`t{1}" -f [int]$p.ProcessId, $cd.ToString('o'))
      } else {
        Write-Output ("{0}`t{1}" -f [int]$p.ProcessId, [string]$cd)
      }
      break
    }
  }
  $next = [int]$p.ParentProcessId
  if ($next -le 0 -or $next -eq [int]$cur) { break }
  $cur = $next
  $guard += 1
}
"""


def _find_session_opencode_process_windows() -> tuple[int | None, datetime | None, str]:
    env = os.environ.copy()
    env["PF_ANCESTOR_START_PID"] = str(os.getpid())
    try:
        completed = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                _WINDOWS_ANCESTOR_SCRIPT,
            ],
            capture_output=True,
            text=True,
            timeout=30,
            shell=False,
            check=False,
            env=env,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return None, None, f"windows-ps-failed: {exc}"
    output = (completed.stdout or "").strip()
    for line in output.splitlines():
        parts = line.split("\t")
        if len(parts) >= 2 and parts[0].strip().isdigit():
            pid = int(parts[0].strip())
            started = _parse_iso_datetime(parts[1])
            return pid, started, "windows-ps-ancestor-walk"
    if completed.returncode != 0:
        stderr_lines = (completed.stderr or "").strip().splitlines()
        reason = stderr_lines[0][:160] if stderr_lines else f"rc={completed.returncode}"
        return None, None, f"windows-ps-error: {reason}"
    return None, None, "no-opencode-ancestor"


def _posix_process_info(pid: int) -> tuple[int, str]:
    stat_path = Path(f"/proc/{pid}/stat")
    try:
        raw = stat_path.read_text(encoding="utf-8")
        open_paren = raw.find("(")
        close_paren = raw.rfind(")")
        if open_paren != -1 and close_paren > open_paren:
            comm = raw[open_paren + 1 : close_paren]
            fields = raw[close_paren + 1 :].split()
            if len(fields) >= 2:
                return int(fields[1]), comm
    except (OSError, ValueError, IndexError):
        pass
    # Force the C locale so ps output (field order/formatting) is deterministic
    # regardless of the caller's LANG/LC_* environment.
    ps_env = os.environ.copy()
    ps_env["LC_ALL"] = "C"
    ps_env["LANG"] = "C"
    ppid = 0
    try:
        result = subprocess.run(
            ["ps", "-o", "ppid=", "-p", str(pid)],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
            env=ps_env,
        )
        text = (result.stdout or "").strip()
        if text:
            ppid = int(text.splitlines()[0].strip())
    except (OSError, subprocess.SubprocessError, ValueError):
        ppid = 0
    comm = ""
    try:
        result = subprocess.run(
            ["ps", "-o", "comm=", "-p", str(pid)],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
            env=ps_env,
        )
        comm = (result.stdout or "").strip()
    except (OSError, subprocess.SubprocessError):
        comm = ""
    return ppid, comm


def _posix_start_time(pid: int) -> datetime | None:
    # Force the C locale so strptime("%a %b ...") sees English month/weekday names
    # even when the session runs under a non-English locale.
    ps_env = os.environ.copy()
    ps_env["LC_ALL"] = "C"
    ps_env["LANG"] = "C"
    try:
        result = subprocess.run(
            ["ps", "-o", "lstart=", "-p", str(pid)],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
            env=ps_env,
        )
        text = " ".join((result.stdout or "").split())
        if not text:
            return None
        return datetime.strptime(text, "%a %b %d %H:%M:%S %Y")
    except (OSError, subprocess.SubprocessError, ValueError):
        return None


def _find_session_opencode_process_posix() -> tuple[int | None, datetime | None, str]:
    pid = os.getpid()
    seen: set[int] = set()
    for _ in range(64):
        if pid <= 0 or pid in seen:
            break
        seen.add(pid)
        ppid, comm = _posix_process_info(pid)
        name = Path(comm).name if comm else ""
        if name.lower().startswith("opencode"):
            return pid, _posix_start_time(pid), "posix-proc-walk"
        if ppid <= 0 or ppid == pid:
            break
        pid = ppid
    return None, None, "no-opencode-ancestor"


def find_session_opencode_process() -> tuple[int | None, datetime | None, str]:
    """Find the OpenCode ancestor hosting this process.

    Walks parent pids from the current process. Returns
    (pid, process_creation_time, how_determined). Never raises.
    """
    try:
        if os.name == "nt":
            return _find_session_opencode_process_windows()
        return _find_session_opencode_process_posix()
    except Exception as exc:  # fail-safe: report instead of raising
        return None, None, f"ancestor-walk-error: {exc}"


def _heartbeat_pid_note(root: Path, session_pid: int) -> str:
    try:
        data = read_json(root / ".petfish" / "gateway" / "heartbeat.json")
    except (OSError, ValueError, json.JSONDecodeError):
        return ""
    heartbeat_pid = data.get("pid")
    if isinstance(heartbeat_pid, str) and heartbeat_pid.strip().isdigit():
        heartbeat_pid = int(heartbeat_pid.strip())
    if isinstance(heartbeat_pid, int) and not isinstance(heartbeat_pid, bool):
        if heartbeat_pid != session_pid:
            return f" heartbeat pid {heartbeat_pid} is a different (transient) process"
    return ""


def _plugin_code_fresh_report(root: Path) -> dict:
    """Compare newest runtime plugin mtime against the session process start time."""
    newest_mtime, newest_path = _newest_plugin_mtime(root)
    pid, started, how = find_session_opencode_process()
    report = {
        "ok": True,
        "detail": "",
        "session_pid": pid,
        "session_started": started.isoformat() if started is not None else None,
    }
    if pid is None:
        report["detail"] = (
            f"not-evaluable: {how}; run from inside the opencode session to check staleness"
        )
        return report
    if newest_mtime is None or newest_path is None:
        report["detail"] = (
            "not-evaluable: no runtime plugin files under .opencode/plugin; " + how
        )
        return report
    # Compare naive local-to-naive local: process creation time from PowerShell is
    # local naive and datetime.fromtimestamp(st_mtime) is local naive as well.
    newest_dt = datetime.fromtimestamp(newest_mtime)
    note = _heartbeat_pid_note(root, pid)
    if started is None:
        report["detail"] = (
            f"not-evaluable: session opencode pid {pid} found but start time "
            f"unavailable ({how}){note}"
        )
        return report
    relative = relative_posix(newest_path, root)
    if newest_dt > started:
        report["ok"] = False
        report["detail"] = (
            f"STALE: session opencode pid {pid} started {started.isoformat()} "
            f"but plugin files changed at {newest_dt.isoformat()} ({relative}); "
            f"restart opencode to load current code{note}"
        )
        return report
    report["detail"] = (
        f"fresh: session pid {pid} started {started.isoformat()} >= "
        f"newest plugin mtime {newest_dt.isoformat()} ({relative}){note}"
    )
    return report


def check_plugin_code_fresh(root: Path) -> tuple[bool, str]:
    """True if the session process loaded the current on-disk plugin code."""
    report = _plugin_code_fresh_report(root)
    return bool(report["ok"]), str(report["detail"])


def command_verify(args: argparse.Namespace, root: Path, home: Path) -> dict:
    checks: list[dict] = []

    def add(name: str, passed: bool, detail: str, skipped: bool = False) -> None:
        checks.append(
            {"name": name, "passed": passed, "detail": detail, "skipped": skipped}
        )

    runtime_info = detect_opencode_runtime()
    runtime = runtime_info["runtime"]
    config_path = root / "opencode.json"
    config: dict = {}
    config_error = None
    try:
        config = read_json(config_path)
    except Exception as exc:
        config_error = str(exc)
    paths = plugin_paths(config)
    if runtime not in ADAPTERS:
        detail = (
            V2_SWITCH_UNSUPPORTED
            if runtime == "v2"
            else "OpenCode runtime is unknown"
        )
        add("adapter-runtime-match", False, detail)
    else:
        expected = set(ADAPTERS[runtime].values())
        other_paths = {
            path
            for variant, variants in ADAPTERS.items()
            if variant != runtime
            for path in variants.values()
        }
        wrong = other_paths & paths
        missing = expected - paths
        add(
            "adapter-runtime-match",
            not wrong and not missing,
            f"runtime={runtime}, missing={sorted(missing)}, wrong_variant={sorted(wrong)}",
        )

    tuple_paths = plugin_paths(config, tuples_only=True)
    governance_present = any(
        ADAPTERS[variant]["governance"] in tuple_paths for variant in ADAPTERS
    )
    epistemic_present = any(
        ADAPTERS[variant]["epistemic"] in tuple_paths for variant in ADAPTERS
    )
    add(
        "governance-epistemic-tuples",
        governance_present and epistemic_present,
        f"governance={governance_present}, epistemic={epistemic_present}",
    )

    heartbeat = heartbeat_state(root / ".petfish" / "gateway" / "heartbeat.json")
    add(
        "heartbeat-fresh",
        heartbeat["fresh"],
        (
            f"age={heartbeat['age_minutes']} minutes"
            if heartbeat["exists"]
            else "heartbeat missing"
        ),
    )

    plugin_fresh_ok, plugin_fresh_detail = check_plugin_code_fresh(root)
    add(
        "plugin-code-fresh",
        plugin_fresh_ok,
        plugin_fresh_detail,
        skipped=plugin_fresh_detail.startswith("not-evaluable"),
    )

    entries = provider_entries(config)
    gateway_form = any(is_gateway_url(entry["url"]) for entry in entries)
    if gateway_form:
        health = probe_gateway("/health")
        mcp_health = probe_gateway("/mcp/health")
        add(
            "gateway-reachable",
            health["reachable"] and mcp_health["reachable"],
            f"/health={health['reachable']}, /mcp/health={mcp_health['reachable']}",
        )
    else:
        add(
            "gateway-reachable",
            True,
            "form=direct; gateway probe not required",
            skipped=True,
        )

    mode_path = root / ".opencode" / "project-mode.yaml"
    mode_errors: list[str] = []
    if not mode_path.exists():
        mode_errors = ["project-mode.yaml missing"]
    else:
        try:
            _, mode_errors = parse_mode_text(mode_path.read_text(encoding="utf-8"))
        except OSError as exc:
            mode_errors = [str(exc)]
    parse_clean = config_error is None and not mode_errors
    parse_details = []
    if config_error:
        parse_details.append(f"opencode.json: {config_error}")
    parse_details.extend(f"project-mode.yaml: {error}" for error in mode_errors)
    add(
        "config-parse-clean",
        parse_clean,
        "; ".join(parse_details) if parse_details else "both files parse clean",
    )

    opencode_global_path = global_config_path(home)
    stack = None
    try:
        global_config = read_json(opencode_global_path)
        global_omo_entries = omo_plugin_entries(global_config)
        stack = "omo" if global_omo_entries else "native"
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        add(
            "stack-consistency",
            False,
            f"branch=unknown; global config unreadable: {exc}",
        )
    else:
        missing_agents = missing_native_agents(root)
        if global_omo_entries:
            add(
                "stack-consistency",
                True,
                "branch=omo; omo stack; native agent files are optional; "
                f"registrations={len(global_omo_entries)}",
            )
        elif missing_agents:
            add(
                "stack-consistency",
                False,
                "branch=native; OmO absent but native agent files missing: "
                + ", ".join(missing_agents),
            )
        else:
            add(
                "stack-consistency",
                True,
                "branch=native; OmO absent and all 11 native agent files exist",
            )

    if stack == "native":
        configured_agent = config.get("default_agent")
        if not isinstance(configured_agent, str) or not configured_agent:
            add(
                "default-agent",
                False,
                "stack=native but project opencode.json has no default_agent",
            )
        else:
            file_exists, file_mode = read_agent_mode(root, configured_agent)
            mode_ok = file_mode is None or file_mode in ("primary", "all")
            if not file_exists:
                detail = f"default_agent={configured_agent}; agent file missing"
            elif not mode_ok:
                detail = (
                    f"default_agent={configured_agent}; mode={file_mode} "
                    "(expected primary or all)"
                )
            else:
                shown_mode = file_mode if file_mode is not None else "primary (default)"
                detail = f"default_agent={configured_agent}; file exists; mode={shown_mode}"
            add("default-agent", file_exists and mode_ok, detail)
    elif stack == "omo":
        add(
            "default-agent",
            True,
            "skipped (stack=omo; OmO manages primary agent)",
        )
    else:
        add(
            "default-agent",
            False,
            "stack unknown; cannot verify default_agent",
        )

    omo = omo_state(home)
    if stack == "native":
        add(
            "omo-config",
            True,
            "skipped (stack=native; OmO plugin not in use)",
        )
    elif omo["unified"]["exists"]:
        add("omo-config", True, "unified ~/.omo/omo.jsonc present")
    elif args.allow_legacy and omo["state"] == "legacy-only":
        add(
            "omo-config",
            True,
            "legacy OmO config explicitly acknowledged with --allow-legacy",
        )
    else:
        add(
            "omo-config",
            False,
            (omo["warning"] or "unified OmO config missing")
            + ("; use --allow-legacy to acknowledge" if omo["state"] == "legacy-only" else ""),
        )

    parity_ok, parity_detail = check_plugin_parity(root)
    add("plugin-parity", parity_ok, parity_detail)

    agents_md_ok, agents_md_detail = check_agents_md_parity(root)
    add("agents-md-parity", agents_md_ok, agents_md_detail)

    if getattr(args, "quick", False):
        add(
            "agent-permissions-effective",
            True,
            "skipped (--quick; subprocess check not run)",
            skipped=True,
        )
    else:
        perms_ok, perms_detail = check_agent_permissions_effective(root)
        add("agent-permissions-effective", perms_ok, perms_detail)

    portable_ok, portable_detail = check_agents_portable(root)
    add("agents-portable", portable_ok, portable_detail)

    pack_parity_ok, pack_parity_detail = check_agents_pack_parity(root)
    add("agents-pack-parity", pack_parity_ok, pack_parity_detail)

    return {
        "command": "verify",
        "passed": all(check["passed"] for check in checks),
        "checks": checks,
    }


def print_verify_human(report: dict) -> None:
    for check in report["checks"]:
        verdict = "PASS" if check["passed"] else "FAIL"
        note = " (skipped requirement)" if check["skipped"] else ""
        print(f"{verdict} {check['name']}{note}: {check['detail']}")
    print(f"VERIFY: {'PASS' if report['passed'] else 'FAIL'}")


def resolve_manifest_backup(root: Path, entry: dict) -> Path:
    backup_dir = (root / ".petfish" / "backups").resolve()
    candidate = Path(entry["path"])
    path = (root / candidate).resolve() if not candidate.is_absolute() else candidate.resolve()
    if not path.is_relative_to(backup_dir):
        raise ValueError(f"backup path escapes backup directory: {entry['path']}")
    return path


def command_rollback(args: argparse.Namespace, root: Path) -> tuple[dict, int]:
    manifest_path = root / ".petfish" / "backups" / "switch-manifest.json"
    results = []
    try:
        manifest = load_manifest(manifest_path)
    except Exception as exc:
        return {
            "command": "rollback",
            "success": False,
            "results": [],
            "error": f"cannot read switch manifest: {exc}",
        }, 1
    targets = (
        ["opencode.json", "project-mode.yaml"]
        if args.target == "all"
        else [args.target]
    )
    for target_name in targets:
        entry = next(
            (
                item
                for item in reversed(manifest["backups"])
                if item.get("target") == target_name
            ),
            None,
        )
        if not entry:
            results.append(
                {"target": target_name, "success": False, "detail": "no backup recorded"}
            )
            continue
        try:
            backup_path = resolve_manifest_backup(root, entry)
            if not backup_path.is_file():
                raise ValueError(f"backup missing: {entry['path']}")
            target_path = (
                root / "opencode.json"
                if target_name == "opencode.json"
                else root / ".opencode" / "project-mode.yaml"
            )
            backup_text = backup_path.read_text(encoding="utf-8-sig")
            if target_name == "opencode.json":
                parsed = json.loads(backup_text)
                if not isinstance(parsed, dict):
                    raise ValueError("backup is not a JSON object")
            else:
                _, errors = parse_mode_text(backup_text)
                if errors:
                    raise ValueError("invalid mode backup: " + "; ".join(errors))
            previous = target_path.read_bytes() if target_path.exists() else None
            try:
                shutil.copy2(backup_path, target_path)
                if target_name == "opencode.json":
                    validate_config_file(target_path)
                else:
                    validate_mode_file(target_path)
            except Exception:
                if previous is not None:
                    target_path.write_bytes(previous)
                raise
            results.append(
                {
                    "target": target_name,
                    "success": True,
                    "backup": entry["path"],
                    "detail": "restored and parsed clean",
                }
            )
        except Exception as exc:
            results.append(
                {"target": target_name, "success": False, "detail": str(exc)}
            )
    success = any(item["success"] for item in results) and all(
        item["success"] or item["detail"] == "no backup recorded" for item in results
    )
    if not any(item["success"] for item in results):
        success = False
    return {"command": "rollback", "success": success, "results": results}, (
        0 if success else 1
    )


def print_rollback_human(report: dict) -> None:
    for result in report.get("results", []):
        verdict = "RESTORED" if result["success"] else "FAILED"
        print(f"{verdict} {result['target']}: {result['detail']}")
        if result.get("backup"):
            print(f"  backup: {result['backup']}")
    if report.get("error"):
        print(f"ROLLBACK FAILED: {report['error']}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="petfish governance environment switcher/status/verifier"
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    status_parser = subparsers.add_parser("status", help="read-only environment report")
    status_parser.add_argument("--json", action="store_true", help="JSON output")

    switch_parser = subparsers.add_parser("switch", help="backup and apply environment changes")
    switch_parser.add_argument("--form", choices=("gateway", "direct"))
    switch_parser.add_argument("--guard", choices=("strict", "warn", "off"))
    switch_parser.add_argument("--depth", choices=("urgent", "balanced", "thorough"))
    switch_parser.add_argument("--rigor", choices=("on", "off"))
    switch_parser.add_argument("--epistemic", choices=("on", "off"))
    switch_parser.add_argument("--runtime", choices=("auto", "v1", "v2"))
    switch_parser.add_argument("--stack", choices=("native", "omo"))
    switch_parser.add_argument(
        "--default-agent",
        metavar="NAME",
        help="set project opencode.json default_agent to NAME (validated as a primary/all agent file)",
    )
    switch_parser.add_argument(
        "--profile", choices=("daily", "research", "paper", "solo", "native")
    )
    switch_parser.add_argument("--dry-run", action="store_true", help="show changes without writes")
    switch_parser.add_argument("--json", action="store_true", help="JSON output")

    verify_parser = subparsers.add_parser("verify", help="verify the active environment")
    verify_parser.add_argument(
        "--allow-legacy",
        action="store_true",
        help="explicitly accept an existing legacy OmO config",
    )
    verify_parser.add_argument(
        "--quick",
        action="store_true",
        help="skip the subprocess-heavy agent-permissions-effective check",
    )
    verify_parser.add_argument("--json", action="store_true", help="JSON output")

    rollback_parser = subparsers.add_parser("rollback", help="restore the latest recorded backups")
    rollback_parser.add_argument(
        "--target",
        choices=("all", "opencode.json", "project-mode.yaml"),
        default="all",
        help="restore both files or only one target",
    )
    rollback_parser.add_argument("--json", action="store_true", help="JSON output")
    return parser


def main(argv: list[str] | None = None) -> int:
    stdout_reconfigure = getattr(sys.stdout, "reconfigure", None)
    if callable(stdout_reconfigure):
        stdout_reconfigure(encoding="utf-8", errors="replace")
    stderr_reconfigure = getattr(sys.stderr, "reconfigure", None)
    if callable(stderr_reconfigure):
        stderr_reconfigure(encoding="utf-8", errors="replace")
    args = build_parser().parse_args(argv)
    root = Path.cwd().resolve()
    home = Path.home()

    if args.command == "status":
        try:
            report = collect_status(root, home)
        except Exception as exc:  # status is always a read-only, zero-exit report.
            report = {"command": "status", "error": str(exc)}
        if args.json:
            print_json(report)
        elif "error" in report:
            print(f"STATUS ERROR: {report['error']}")
        else:
            print_status_human(report)
        return 0
    if args.command == "switch":
        report, code = command_switch(args, root)
        print_json(report) if args.json else print_switch_human(report)
        return code
    if args.command == "verify":
        report = command_verify(args, root, home)
        print_json(report) if args.json else print_verify_human(report)
        return 0 if report["passed"] else 1
    if args.command == "rollback":
        report, code = command_rollback(args, root)
        print_json(report) if args.json else print_rollback_human(report)
        return code
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
