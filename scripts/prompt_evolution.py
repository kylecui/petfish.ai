#!/usr/bin/env python3
"""Evidence-driven Prompt CI for .opencode/agent/*.md prompts.

A background analyst agent uses this harness as a gated, auditable workflow:

1. Run ``collect`` to build a timestamped evidence pack from dispatch traces,
   gateway thrashing observations, and the epistemic loop ledger. Missing or
   malformed evidence is reported, never hidden or allowed to abort collection.
2. Run ``propose --agent NAME --evidence FILE``. The command packages the
   evidence summary and current prompt into a proposal scaffold. The analyst,
   not this script, supplies the intelligence: diagnose recurring failures,
   design the smallest complete replacement prompt, predict its effect, and
   assign low/medium/high risk in the empty proposal sections.
3. Run ``validate --proposal FILE``. The harness checks the complete
   replacement frontmatter and governance marker, then runs locally available
   trigger evaluations and the epistemic *mock* golden suite. Each check is
   recorded in the proposal. FAIL is advisory to the analyst but strict for
   apply: a failed proposal cannot be applied.
4. Inspect ``apply --proposal FILE`` without ``--yes`` for a dry run. Repeat
   with ``--yes`` only after review. Low/medium-risk PASS proposals atomically
   replace the agent prompt and append a ledger record; this script never runs
   git add or commit. High-risk PASS proposals always detour to pending-review
   instead of changing the prompt, even with ``--yes``.
5. Use ``rollback --agent NAME`` to restore HEAD's prompt through git, and
   ``status`` to inspect proposal and evolution history. No command performs
   network access, and validate only invokes the explicitly offline mock
   golden suite rather than real-model evaluations.

Run from the project root. Except for the explicit apply and git-backed
rollback operations, writes stay under .petfish/prompt-evolution/.

Set ``PETFISH_EPISTEMIC_DIR`` to point ``collect`` at a specific epistemic-harness
checkout root; otherwise the sibling checkout next to this repo is used for traces.
"""
# /// script
# requires-python = ">=3.10"
# dependencies = []
# ///

from __future__ import annotations

import argparse
from collections import Counter, deque
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from typing import Iterator


AGENT_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]*$")
SENSITIVE_NAME_RE = re.compile(
    r"(?:^\.env(?:\.|$)|secret|credential|password|token|id_rsa|id_ed25519|"
    r"service-account\.json|\.pem$|\.key$)",
    re.IGNORECASE,
)
PASS_VERDICTS = {"green", "pass", "passed", "success", "ok"}
FAILURE_STATES = {"error", "failed", "failure", "fail", "exception"}
ERROR_KEYS = ("error", "last_error", "exception", "failure", "failure_reason")


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


def iso_now() -> str:
    return utc_now().isoformat().replace("+00:00", "Z")


def timestamp_for_filename() -> str:
    return utc_now().strftime("%Y%m%dT%H%M%S%fZ")


def print_json(payload: object) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2))


def relative_posix(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except (OSError, ValueError):
        return path.as_posix()


def atomic_write_text(path: Path, text: str) -> None:
    """Atomically replace one UTF-8/LF file without touching unrelated paths."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(
        f".{path.name}.{os.getpid()}.{timestamp_for_filename()}.tmp"
    )
    try:
        with temporary.open("w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass


def append_jsonl(path: Path, value: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(value, ensure_ascii=False, separators=(",", ":")) + "\n"
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(line)
        handle.flush()
        os.fsync(handle.fileno())


def ensure_safe_read_path(path: Path, suffixes: set[str]) -> None:
    if path.suffix.lower() not in suffixes:
        raise ValueError(f"refusing to read unexpected file type: {path}")
    for component in path.parts:
        if SENSITIVE_NAME_RE.search(component):
            raise ValueError(f"refusing to read a potentially sensitive path: {path}")


def read_text(path: Path, suffixes: set[str]) -> str:
    ensure_safe_read_path(path, suffixes)
    return path.read_text(encoding="utf-8-sig")


def resolve_within(path: Path, directory: Path, label: str) -> Path:
    resolved = path.expanduser().resolve()
    base = directory.resolve()
    if not resolved.is_relative_to(base):
        raise ValueError(f"{label} must stay inside {base}")
    return resolved


def validate_agent_name(name: str) -> str:
    if not AGENT_NAME_RE.fullmatch(name):
        raise ValueError("agent name must contain only letters, digits, '_' or '-'")
    return name


def evolution_dir(root: Path) -> Path:
    return root / ".petfish" / "prompt-evolution"


def ledger_path(root: Path) -> Path:
    return evolution_dir(root) / "ledger.jsonl"


def parse_timestamp(value: object) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def in_window(record: dict, cutoff: datetime) -> bool:
    # Undated ledger records are retained; dated records outside the window are not.
    stamp = parse_timestamp(record.get("ts") or record.get("timestamp"))
    return stamp is None or stamp >= cutoff


def iter_jsonl(path: Path, stats: dict) -> Iterator[dict]:
    """Stream JSONL, skipping malformed/non-object lines and recording counts."""
    stats.update(
        path=str(path), exists=False, valid_records=0, malformed_lines=0, error=None
    )
    try:
        ensure_safe_read_path(path, {".jsonl"})
        with path.open("r", encoding="utf-8-sig", errors="replace") as handle:
            stats["exists"] = True
            for line in handle:
                if not line.strip():
                    continue
                try:
                    value = json.loads(line)
                except json.JSONDecodeError:
                    stats["malformed_lines"] += 1
                    continue
                if not isinstance(value, dict):
                    stats["malformed_lines"] += 1
                    continue
                stats["valid_records"] += 1
                yield value
    except FileNotFoundError:
        # Missing evidence and an empty/missing ledger are valid empty inputs.
        stats["error"] = None
    except (OSError, ValueError) as exc:
        stats["error"] = str(exc)


def numeric(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if value < 0:
        return None
    return float(value)


def dispatch_agent(record: dict) -> str:
    for key in ("agent", "agent_name", "agent_id", "subagent_type", "profile"):
        value = record.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return "unknown"


def dispatch_failure(record: dict) -> bool:
    attempts = numeric(record.get("attempts"))
    if attempts is not None and attempts > 1:
        return True
    if record.get("success") is False:
        return True
    for key in ("status", "outcome", "critic_outcome"):
        value = record.get(key)
        if isinstance(value, str) and value.strip().lower() in FAILURE_STATES:
            return True
    return any(record.get(key) not in (None, "", [], {}) for key in ERROR_KEYS)


def hashed_fingerprint(value: object) -> str:
    if isinstance(value, str):
        serialized = value
    else:
        try:
            serialized = json.dumps(value, ensure_ascii=False, sort_keys=True)
        except (TypeError, ValueError):
            serialized = str(value)
    return hashlib.sha256(serialized.encode("utf-8", errors="replace")).hexdigest()[:16]


def short_fingerprint(value: object) -> str:
    if isinstance(value, str):
        normalized = " ".join(value.split())
        return normalized[:180]
    return hashed_fingerprint(value)


def dispatch_fingerprint(record: dict) -> str:
    for key in ("error_fingerprint", "fingerprint"):
        value = record.get(key)
        if value not in (None, ""):
            return short_fingerprint(value)
    for key in ERROR_KEYS:
        value = record.get(key)
        if value not in (None, "", [], {}):
            # Hash error text rather than copying potentially sensitive payloads.
            return "error:" + hashed_fingerprint(value)
    for key in ("status", "outcome", "critic_outcome"):
        value = record.get(key)
        if isinstance(value, str) and value.strip().lower() in FAILURE_STATES:
            return f"{key}:{value.strip().lower()}"
    if record.get("success") is False:
        return "success:false"
    return "attempts:>1"


def dispatch_tokens(record: dict) -> float | None:
    raw_usage = record.get("usage")
    usage: dict = raw_usage if isinstance(raw_usage, dict) else {}
    prompt = numeric(record.get("prompt_tokens"))
    completion = numeric(record.get("completion_tokens"))
    if prompt is None:
        prompt = numeric(usage.get("prompt_tokens") or usage.get("input_tokens"))
    if completion is None:
        completion = numeric(
            usage.get("completion_tokens") or usage.get("output_tokens")
        )
    if prompt is not None or completion is not None:
        return (prompt or 0.0) + (completion or 0.0)
    return numeric(record.get("total_tokens") or usage.get("total_tokens"))


def top_counts(counter: Counter, limit: int = 5) -> list[dict]:
    return [
        {"fingerprint": value, "count": count}
        for value, count in sorted(counter.items(), key=lambda item: (-item[1], item[0]))[
            :limit
        ]
    ]


def collect_dispatches(path: Path, cutoff: datetime, stats: dict) -> dict:
    agents: dict[str, dict] = {}
    for record in iter_jsonl(path, stats):
        if not in_window(record, cutoff):
            continue
        name = dispatch_agent(record)
        bucket = agents.setdefault(
            name,
            {
                "dispatches": 0,
                "failures": 0,
                "token_total": 0.0,
                "token_rows": 0,
                "recent_errors": deque(maxlen=50),
            },
        )
        bucket["dispatches"] += 1
        tokens = dispatch_tokens(record)
        if tokens is not None:
            bucket["token_total"] += tokens
            bucket["token_rows"] += 1
        if dispatch_failure(record):
            bucket["failures"] += 1
            bucket["recent_errors"].append(dispatch_fingerprint(record))

    result = {}
    for name in sorted(agents):
        bucket = agents[name]
        dispatches = bucket["dispatches"]
        result[name] = {
            "dispatches": dispatches,
            "failures": bucket["failures"],
            "failure_rate": round(bucket["failures"] / dispatches, 4),
            "avg_tokens": (
                round(bucket["token_total"] / bucket["token_rows"], 2)
                if bucket["token_rows"]
                else None
            ),
            "top_errors": top_counts(Counter(bucket["recent_errors"])),
        }
    return result


def escalation_reasons(record: dict) -> list[str]:
    reasons: list[str] = []
    for key in ("escalation_reasons", "reasons", "escalation_reason", "reason"):
        value = record.get(key)
        values = value if isinstance(value, list) else [value]
        for item in values:
            if isinstance(item, str) and item.strip():
                reasons.append(" ".join(item.split())[:180])
            elif isinstance(item, dict):
                label = item.get("reason") or item.get("code") or item.get("name")
                if isinstance(label, str) and label.strip():
                    reasons.append(" ".join(label.split())[:180])
    return reasons


def is_thrashing_event(record: dict, reasons: list[str]) -> bool:
    for key in ("thrashing", "thrashing_triggered", "escalate", "escalated"):
        if record.get(key) is True:
            return True
    for key in ("event", "kind", "type"):
        value = record.get(key)
        if isinstance(value, str) and value.lower() in {
            "thrashing",
            "thrashing_escalation",
            "escalation",
        }:
            return True
    return bool(reasons)


def collect_strata(path: Path, cutoff: datetime, stats: dict) -> dict:
    events = 0
    reasons_counter: Counter = Counter()
    for record in iter_jsonl(path, stats):
        if not in_window(record, cutoff):
            continue
        reasons = escalation_reasons(record)
        if is_thrashing_event(record, reasons):
            events += 1
            reasons_counter.update(reasons or ["unspecified"])
    return {
        "events": events,
        "top_reasons": [
            {"reason": reason, "count": count}
            for reason, count in sorted(
                reasons_counter.items(), key=lambda item: (-item[1], item[0])
            )[:5]
        ],
    }


def collect_gates(path: Path, cutoff: datetime, stats: dict) -> dict:
    verdicts: Counter = Counter()
    fingerprints: Counter = Counter()
    for record in iter_jsonl(path, stats):
        if not in_window(record, cutoff):
            continue
        if record.get("kind") not in (None, "gate"):
            continue
        verdict = record.get("verdict")
        if not isinstance(verdict, str) or not verdict.strip():
            continue
        normalized = verdict.strip().lower()
        verdicts[normalized] += 1
        fingerprint = record.get("fingerprint")
        if normalized not in PASS_VERDICTS and fingerprint not in (None, ""):
            fingerprints[short_fingerprint(fingerprint)] += 1
    total = sum(verdicts.values())
    passed = sum(count for verdict, count in verdicts.items() if verdict in PASS_VERDICTS)
    return {
        "pass_rate": round(passed / total, 4) if total else None,
        "verdicts": dict(sorted(verdicts.items())),
        "top_fingerprints": top_counts(fingerprints),
    }


def command_collect(args: argparse.Namespace, root: Path) -> tuple[dict, int]:
    traces_dir = Path(args.traces_dir).expanduser()
    gateway_dir = Path(args.gateway_dir).expanduser()
    if not traces_dir.is_absolute():
        traces_dir = root / traces_dir
    if not gateway_dir.is_absolute():
        gateway_dir = root / gateway_dir
    loop_path = Path(args.loop_ledger).expanduser()
    if not loop_path.is_absolute():
        loop_path = root / loop_path

    cutoff = utc_now() - timedelta(days=args.window_days)
    source_stats = {"dispatches": {}, "strata": {}, "loop_ledger": {}}
    per_agent = collect_dispatches(
        traces_dir / "dispatches.jsonl", cutoff, source_stats["dispatches"]
    )
    thrashing = collect_strata(
        gateway_dir / "strata.jsonl", cutoff, source_stats["strata"]
    )
    gates = collect_gates(loop_path, cutoff, source_stats["loop_ledger"])
    evidence = {
        "generated": iso_now(),
        "window_days": args.window_days,
        "per_agent": per_agent,
        "thrashing": thrashing,
        "gates": gates,
        "sources": source_stats,
    }
    output = evolution_dir(root) / f"evidence-{timestamp_for_filename()}.json"
    atomic_write_text(output, json.dumps(evidence, ensure_ascii=False, indent=2) + "\n")
    return {
        "command": "collect",
        "success": True,
        "evidence_file": relative_posix(output, root),
        "agents": len(per_agent),
        "dispatches": sum(item["dispatches"] for item in per_agent.values()),
        "thrashing_events": thrashing["events"],
        "gate_records": sum(gates["verdicts"].values()),
        "malformed_lines": sum(
            item.get("malformed_lines", 0) for item in source_stats.values()
        ),
        "evidence": evidence,
    }, 0


def markdown_sections(text: str) -> list[dict]:
    """Return H2 sections while ignoring headings inside fenced code blocks."""
    lines = text.splitlines(keepends=True)
    offsets: list[int] = []
    offset = 0
    for line in lines:
        offsets.append(offset)
        offset += len(line)
    headings: list[dict] = []
    fence_char = ""
    fence_length = 0
    for index, line in enumerate(lines):
        fence = re.match(r"^[ \t]*(`{3,}|~{3,})", line)
        if fence:
            marker = fence.group(1)
            if not fence_char:
                fence_char, fence_length = marker[0], len(marker)
            elif marker[0] == fence_char and len(marker) >= fence_length:
                fence_char, fence_length = "", 0
            continue
        if fence_char:
            continue
        heading = re.match(r"^##[ \t]+([^#\r\n]+?)[ \t]*\r?\n?$", line)
        if heading:
            headings.append(
                {
                    "name": heading.group(1).strip(),
                    "start": offsets[index],
                    "body_start": offsets[index] + len(line),
                }
            )
    for index, section in enumerate(headings):
        section["end"] = (
            headings[index + 1]["start"] if index + 1 < len(headings) else len(text)
        )
    return headings


def get_section(text: str, name: str) -> str | None:
    for section in markdown_sections(text):
        if section["name"].lower() == name.lower():
            return text[section["body_start"] : section["end"]].strip()
    return None


def without_section(text: str, name: str) -> str:
    for section in markdown_sections(text):
        if section["name"].lower() == name.lower():
            return (text[: section["start"]].rstrip() + "\n" + text[section["end"] :]).rstrip()
    return text.rstrip()


def extract_replacement(diff_section: str) -> str:
    lines = diff_section.splitlines(keepends=True)
    opener = None
    for index, line in enumerate(lines):
        match = re.match(r"^(`{3,}|~{3,})[ \t]*(?:markdown|md)[ \t]*\r?\n?$", line)
        if match:
            opener = (index, match.group(1))
            break
    if opener is None:
        raise ValueError("Proposed Diff needs one fenced markdown complete replacement")
    start, marker = opener
    closing = None
    for index in range(len(lines) - 1, start, -1):
        match = re.match(r"^(`{3,}|~{3,})[ \t]*\r?\n?$", lines[index])
        if match and match.group(1)[0] == marker[0] and len(match.group(1)) >= len(marker):
            closing = index
            break
    if closing is None:
        raise ValueError("Proposed Diff markdown fence is not closed")
    replacement = "".join(lines[start + 1 : closing]).strip("\r\n") + "\n"
    if not replacement.strip():
        raise ValueError("Proposed Diff replacement is empty")
    return replacement


def frontmatter_errors(replacement: str) -> list[str]:
    """Validate a complete-replacement frontmatter block.

    ``description`` and ``mode`` are required and must be non-empty. ``model``
    is OPTIONAL: shipped/dev agent files no longer pin models (bindings live in
    the project ``opencode.json`` under ``agent.<id>.model``), so a ``model``
    key is neither required nor forbidden here.
    """
    match = re.match(
        r"\A---[ \t]*\r?\n(.*?)\r?\n---[ \t]*\r?\n", replacement, re.DOTALL
    )
    if not match:
        return ["replacement must start with a complete --- frontmatter block"]
    frontmatter = match.group(1)
    errors = []
    for key in ("description", "mode"):
        if not re.search(rf"(?m)^{key}[ \t]*:[ \t]*\S", frontmatter):
            errors.append(f"frontmatter missing non-empty {key} key")
    return errors


def proposal_metadata(text: str, key: str) -> str | None:
    match = re.search(rf"(?m)^- {re.escape(key)}:[ \t]*`([^`]+)`[ \t]*$", text)
    return match.group(1).strip() if match else None


def clean_filled_section(value: str | None) -> str:
    if not value:
        return ""
    return re.sub(r"<!--.*?-->", "", value, flags=re.DOTALL).strip()


def contract_digest(agent: str, replacement: str, expected: str, risk: str) -> str:
    payload = "\0".join((agent, replacement, expected, risk))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


# Layout-agnostic agent-dir helpers. Duplicated from scripts/env_switch.py on
# purpose: this module is loaded by path from tests and run as a script, so an
# absolute ``import env_switch`` would depend on sys.path setup that is not
# guaranteed in both cases. The two helpers are small and self-contained.
AGENT_SUBDIRS = ("agent", "agents")


def agent_dirs(root: Path) -> list[Path]:
    """Existing agent dirs, singular (dev convention) first, then plural."""
    base = root / ".opencode"
    return [
        candidate
        for candidate in (base / name for name in AGENT_SUBDIRS)
        if candidate.is_dir()
    ]


def find_agent_file(root: Path, name: str) -> Path | None:
    """First existing ``<agent_dir>/<name>.md`` (singular wins ties), else None."""
    filename = name if name.endswith(".md") else f"{name}.md"
    for directory in agent_dirs(root):
        candidate = directory / filename
        if candidate.is_file():
            return candidate
    return None


def command_propose(args: argparse.Namespace, root: Path) -> tuple[dict, int]:
    agent = validate_agent_name(args.agent)
    workdir = evolution_dir(root)
    evidence_path = resolve_within(Path(args.evidence), workdir, "evidence file")
    evidence = json.loads(read_text(evidence_path, {".json"}))
    if not isinstance(evidence, dict) or not isinstance(evidence.get("per_agent"), dict):
        raise ValueError("evidence pack must be a prompt-evolution JSON object")
    prompt_path = find_agent_file(root, agent)
    if prompt_path is None:
        raise ValueError(
            f"agent file not found: {agent}.md under .opencode/agent or .opencode/agents"
        )
    current_prompt = read_text(prompt_path, {".md"})
    empty_agent = {
        "dispatches": 0,
        "failures": 0,
        "failure_rate": 0.0,
        "avg_tokens": None,
        "top_errors": [],
    }
    summary = {
        "generated": evidence.get("generated"),
        "window_days": evidence.get("window_days"),
        "agent": evidence["per_agent"].get(agent, empty_agent),
        "thrashing": evidence.get("thrashing", {"events": 0, "top_reasons": []}),
        "gates": evidence.get(
            "gates", {"pass_rate": None, "verdicts": {}, "top_fingerprints": []}
        ),
    }
    output = workdir / f"proposal-{agent}-{timestamp_for_filename()}.md"
    content = f"""# Prompt Evolution Proposal: {agent}

- Agent: `{agent}`
- Evidence: `{relative_posix(evidence_path, root)}`
- Generated: `{iso_now()}`

## Evidence Summary

```json
{json.dumps(summary, ensure_ascii=False, indent=2)}
```

## Current Prompt

````markdown
{current_prompt.rstrip()}
````

## Analyst Instructions

You are the analyst; this script deliberately contains no prompt-rewriting intelligence.

1. Diagnose failure patterns from the evidence. Separate observed facts from inference and do not invent evidence.
2. Propose the smallest prompt change that addresses the diagnosed mechanism. Preserve the agent's role and governance contract.
3. In **Proposed Diff**, provide ONE four-backtick `markdown` block containing the COMPLETE replacement `.opencode/agent/{agent}.md`, not a unified diff. It must start with frontmatter containing non-empty `description` and `mode` keys (`model` is optional; model bindings live in the project `opencode.json`), and retain `<pf-gov-compatible/>`.
4. In **Expected Effect**, state the measurable behavioral change and how the next evidence pack should demonstrate it.
5. In **Risk**, write exactly one word: `low`, `medium`, or `high`. Primary-agent or broad behavioral changes are high risk.
6. Run `validate` after filling every section. Validation FAIL blocks apply; high risk always requires human review even after PASS.

## Proposed Diff

<!-- Analyst: replace this comment with the complete replacement prompt fenced as ````markdown. -->

## Expected Effect

<!-- Analyst: fill in the expected, measurable effect. -->

## Risk

<!-- Analyst: replace this comment with low, medium, or high. -->
"""
    atomic_write_text(output, content)
    return {
        "command": "propose",
        "success": True,
        "agent": agent,
        "evidence_file": relative_posix(evidence_path, root),
        "proposal_file": relative_posix(output, root),
        "agent_evidence_present": agent in evidence["per_agent"],
    }, 0


def subprocess_result(
    command: list[str], cwd: Path, timeout: int
) -> dict:
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    try:
        completed = subprocess.run(
            command,
            cwd=str(cwd),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
            shell=False,
            env=env,
        )
        return {
            "returncode": completed.returncode,
            "stdout": completed.stdout or "",
            "stderr": completed.stderr or "",
            "error": None,
        }
    except subprocess.TimeoutExpired:
        return {"returncode": None, "stdout": "", "stderr": "", "error": "timeout"}
    except OSError as exc:
        return {"returncode": None, "stdout": "", "stderr": "", "error": str(exc)}


def json_from_output(output: str) -> dict:
    decoder = json.JSONDecoder()
    for index, char in enumerate(output):
        if char != "{":
            continue
        try:
            value, _ = decoder.raw_decode(output[index:])
        except json.JSONDecodeError:
            continue
        if isinstance(value, dict):
            return value
    raise ValueError("runner did not emit a JSON object")


def run_trigger_evals(root: Path, timeout: int) -> dict:
    script = root / "scripts" / "run_all_trigger_evals.py"
    eval_dir = root / "evals" / "trigger"
    packs_dir = root / "packs"
    if not script.is_file() or not eval_dir.is_dir() or not packs_dir.is_dir():
        return {
            "name": "trigger_evals",
            "status": "SKIP",
            "detail": "local trigger runner, eval suite, or packs tree unavailable",
        }
    result = subprocess_result(
        [sys.executable, str(script), "--json"], root, timeout
    )
    if result["error"]:
        return {"name": "trigger_evals", "status": "ERROR", "detail": result["error"]}
    try:
        payload = json_from_output(result["stdout"])
    except ValueError as exc:
        return {"name": "trigger_evals", "status": "ERROR", "detail": str(exc)}
    metrics = {
        "total": payload.get("total", 0),
        "passed": payload.get("passed", 0),
        "failed": payload.get("failed", 0),
        "errors": payload.get("errors", 0),
        "trigger_pass_rate": payload.get("avg_trigger_pass_rate"),
        "false_positive_rate": payload.get("avg_false_positive_rate"),
    }
    passed = (
        result["returncode"] == 0
        and not metrics["failed"]
        and not metrics["errors"]
        and metrics["total"] > 0
    )
    return {
        "name": "trigger_evals",
        "status": "PASS" if passed else "FAIL",
        "detail": f"exit={result['returncode']}",
        **metrics,
    }


def epistemic_repo(root: Path) -> Path | None:
    for candidate in (root.parent / "epistemic-harness", root / "epistemic-harness"):
        if (candidate / "evals" / "run_evals.py").is_file():
            return candidate
    return None


def run_golden_suite(root: Path, timeout: int) -> dict:
    repo = epistemic_repo(root)
    if repo is None:
        return {
            "name": "golden_suite",
            "status": "SKIP",
            "detail": "epistemic golden suite not found",
        }
    interpreters = [
        repo / ".venv" / "Scripts" / "python.exe",
        repo / ".venv" / "bin" / "python",
    ]
    interpreter = next((path for path in interpreters if path.is_file()), None)
    if interpreter is None:
        return {
            "name": "golden_suite",
            "status": "SKIP",
            "detail": "no existing epistemic virtualenv; refusing dependency installation",
        }
    script = repo / "evals" / "run_evals.py"
    result = subprocess_result(
        [str(interpreter), str(script), "--mock"], repo, timeout
    )
    if result["error"]:
        return {"name": "golden_suite", "status": "ERROR", "detail": result["error"]}
    match = re.search(r"Summary:\s*(\d+)/(\d+)\s+PASSED", result["stdout"])
    if not match:
        return {
            "name": "golden_suite",
            "status": "ERROR",
            "detail": f"exit={result['returncode']}; summary not found",
        }
    passed, total = int(match.group(1)), int(match.group(2))
    ok = result["returncode"] == 0 and total > 0 and passed == total
    return {
        "name": "golden_suite",
        "status": "PASS" if ok else "FAIL",
        "detail": f"offline mock suite, exit={result['returncode']}",
        "passed": passed,
        "total": total,
        "pass_rate": round(passed / total, 4) if total else None,
    }


def validation_hash(text: str) -> str | None:
    match = re.search(r"(?m)^- Contract SHA256:[ \t]*`?([0-9a-f]{64})`?[ \t]*$", text)
    return match.group(1) if match else None


def validation_verdict(text: str) -> str | None:
    match = re.search(r"(?m)^- Verdict:[ \t]*(PASS|FAIL)[ \t]*$", text)
    return match.group(1) if match else None


def proposal_contract(text: str) -> dict:
    agent = proposal_metadata(text, "Agent")
    if not agent:
        raise ValueError("proposal is missing Agent metadata")
    agent = validate_agent_name(agent)
    diff = get_section(text, "Proposed Diff")
    if diff is None:
        raise ValueError("proposal is missing Proposed Diff section")
    replacement = extract_replacement(diff)
    expected = clean_filled_section(get_section(text, "Expected Effect"))
    risk = clean_filled_section(get_section(text, "Risk")).lower()
    return {
        "agent": agent,
        "replacement": replacement,
        "expected": expected,
        "risk": risk,
        "evidence_file": proposal_metadata(text, "Evidence"),
        "contract_sha256": contract_digest(agent, replacement, expected, risk),
    }


def command_validate(args: argparse.Namespace, root: Path) -> tuple[dict, int]:
    workdir = evolution_dir(root)
    proposal_path = resolve_within(Path(args.proposal), workdir, "proposal")
    original = read_text(proposal_path, {".md"})
    checks: list[dict] = []
    contract = None
    try:
        contract = proposal_contract(original)
        parse_errors = frontmatter_errors(contract["replacement"])
        checks.append(
            {
                "name": "parse",
                "status": "PASS" if not parse_errors else "FAIL",
                "detail": "; ".join(parse_errors) or "complete replacement and frontmatter parsed",
            }
        )
    except (ValueError, OSError) as exc:
        parse_errors = [str(exc)]
        checks.append({"name": "parse", "status": "FAIL", "detail": str(exc)})

    replacement = contract["replacement"] if contract else ""
    marker_present = "<pf-gov-compatible/>" in replacement
    checks.append(
        {
            "name": "marker",
            "status": "PASS" if marker_present else "FAIL",
            "detail": "governance marker present" if marker_present else "governance marker missing",
        }
    )
    expected = contract["expected"] if contract else ""
    checks.append(
        {
            "name": "expected_effect",
            "status": "PASS" if expected else "FAIL",
            "detail": "expected effect filled" if expected else "Expected Effect is empty",
        }
    )
    risk = contract["risk"] if contract else ""
    checks.append(
        {
            "name": "risk",
            "status": "PASS" if risk in {"low", "medium", "high"} else "FAIL",
            "detail": f"risk={risk}" if risk in {"low", "medium", "high"} else "Risk must be low, medium, or high",
        }
    )
    checks.append(run_trigger_evals(root, args.timeout))
    checks.append(run_golden_suite(root, args.timeout))
    failed = any(check["status"] in {"FAIL", "ERROR"} for check in checks)
    verdict = "FAIL" if failed else "PASS"
    agent = contract["agent"] if contract else proposal_metadata(original, "Agent") or "unknown"
    digest = contract["contract_sha256"] if contract else None
    report = {
        "command": "validate",
        "success": True,
        "proposal_file": relative_posix(proposal_path, root),
        "agent": agent,
        "risk": risk or None,
        "verdict": verdict,
        "contract_sha256": digest,
        "checks": checks,
    }
    validation_section = f"""## Validation

- Generated: `{iso_now()}`
- Verdict: {verdict}
- Contract SHA256: `{digest or "unavailable"}`

```json
{json.dumps(report, ensure_ascii=False, indent=2)}
```
"""
    updated = without_section(original, "Validation") + "\n\n" + validation_section
    atomic_write_text(proposal_path, updated)
    return report, 0 if verdict == "PASS" else 1


def checked_apply_contract(text: str) -> tuple[dict, str | None]:
    if validation_verdict(text) != "PASS":
        raise ValueError("apply refused: proposal verdict is not PASS")
    contract = proposal_contract(text)
    errors = frontmatter_errors(contract["replacement"])
    if errors:
        raise ValueError("apply refused: " + "; ".join(errors))
    if "<pf-gov-compatible/>" not in contract["replacement"]:
        raise ValueError("apply refused: governance marker missing")
    if contract["risk"] not in {"low", "medium", "high"}:
        raise ValueError("apply refused: invalid risk")
    recorded_hash = validation_hash(text)
    if not recorded_hash or recorded_hash != contract["contract_sha256"]:
        raise ValueError("apply refused: proposal changed after validation; rerun validate")
    return contract, validation_verdict(text)


def command_apply(args: argparse.Namespace, root: Path) -> tuple[dict, int]:
    workdir = evolution_dir(root)
    proposal_path = resolve_within(Path(args.proposal), workdir, "proposal")
    text = read_text(proposal_path, {".md"})
    try:
        contract, verdict = checked_apply_contract(text)
    except ValueError as exc:
        return {
            "command": "apply",
            "success": False,
            "applied": False,
            "dry_run": not args.yes,
            "error": str(exc),
        }, 1
    agent = contract["agent"]
    risk = contract["risk"]
    target = find_agent_file(root, agent)
    target_for_display = (
        target
        if target is not None
        else root / ".opencode" / "agent" / f"{agent}.md"
    )
    base = {
        "command": "apply",
        "success": True,
        "agent": agent,
        "risk": risk,
        "verdict": verdict,
        "proposal_file": relative_posix(proposal_path, root),
        "evidence_file": contract["evidence_file"],
        "dry_run": not args.yes,
    }
    if not args.yes:
        return {
            **base,
            "applied": False,
            "action": "pending_review" if risk == "high" else "apply",
            "target": relative_posix(target_for_display, root),
            "detail": "dry run only; repeat with --yes after review",
        }, 0

    if target is None:
        raise ValueError(f"apply target does not exist: {agent}.md")

    if risk == "high":
        pending = workdir / "pending-review" / f"proposal-{agent}-{timestamp_for_filename()}.md"
        atomic_write_text(pending, text)
        entry = {
            "ts": iso_now(),
            "agent": agent,
            "evidence_file": contract["evidence_file"],
            "proposal_file": relative_posix(proposal_path, root),
            "risk": risk,
            "verdict": verdict,
            "applied": False,
            "pending_review": True,
            "pending_file": relative_posix(pending, root),
        }
        append_jsonl(ledger_path(root), entry)
        return {
            **base,
            "applied": False,
            "pending_review": True,
            "pending_file": relative_posix(pending, root),
            "detail": "high risk: prompt unchanged; human review required",
        }, 0

    if not target.is_file():
        raise ValueError(f"apply target does not exist: {target}")
    previous = read_text(target, {".md"})
    try:
        atomic_write_text(target, contract["replacement"])
        entry = {
            "ts": iso_now(),
            "agent": agent,
            "evidence_file": contract["evidence_file"],
            "proposal_file": relative_posix(proposal_path, root),
            "risk": risk,
            "verdict": verdict,
            "applied": True,
        }
        append_jsonl(ledger_path(root), entry)
    except Exception:
        # Best-effort transaction restoration if the ledger append fails.
        atomic_write_text(target, previous)
        raise
    return {
        **base,
        "applied": True,
        "target": relative_posix(target, root),
        "ledger": relative_posix(ledger_path(root), root),
        "detail": "prompt replaced atomically; no git add or commit performed",
    }, 0


def command_rollback(args: argparse.Namespace, root: Path) -> tuple[dict, int]:
    agent = validate_agent_name(args.agent)
    agent_file = find_agent_file(root, agent)
    if agent_file is None:
        return {
            "command": "rollback",
            "success": False,
            "agent": agent,
            "applied": False,
            "rolled_back": False,
            "error": (
                f"agent file not found: {agent}.md under "
                ".opencode/agent or .opencode/agents"
            ),
        }, 1
    relative_target = relative_posix(agent_file, root)
    result = subprocess_result(
        ["git", "checkout", "HEAD", "--", relative_target], root, 30
    )
    if result["error"] or result["returncode"] != 0:
        detail = result["error"] or result["stderr"].strip() or "git checkout failed"
        return {
            "command": "rollback",
            "success": False,
            "agent": agent,
            "applied": False,
            "rolled_back": False,
            "error": detail,
        }, 1
    entry = {
        "ts": iso_now(),
        "agent": agent,
        "evidence_file": None,
        "proposal_file": None,
        "risk": None,
        "verdict": None,
        "applied": False,
        "rolled_back": True,
    }
    append_jsonl(ledger_path(root), entry)
    return {
        "command": "rollback",
        "success": True,
        "agent": agent,
        "applied": False,
        "rolled_back": True,
        "target": relative_target,
        "ledger": relative_posix(ledger_path(root), root),
    }, 0


def command_status(root: Path) -> tuple[dict, int]:
    workdir = evolution_dir(root)
    path = ledger_path(root)
    stats: dict = {}
    records = list(iter_jsonl(path, stats))
    proposals = len(list(workdir.glob("proposal-*.md"))) if workdir.is_dir() else 0
    pending = (
        len(list((workdir / "pending-review").glob("proposal-*.md")))
        if (workdir / "pending-review").is_dir()
        else 0
    )
    per_agent: dict[str, dict] = {}
    for record in records:
        agent = record.get("agent")
        stamp = record.get("ts")
        if not isinstance(agent, str) or not isinstance(stamp, str):
            continue
        if not (record.get("applied") is True or record.get("rolled_back") is True):
            continue
        if agent not in per_agent or stamp >= per_agent[agent]["last_evolution"]:
            per_agent[agent] = {
                "last_evolution": stamp,
                "last_action": "applied" if record.get("applied") is True else "rolled_back",
            }
    return {
        "command": "status",
        "ledger": relative_posix(path, root),
        "proposals": proposals,
        "pending_review_proposals": pending,
        "ledger_records": len(records),
        "applied": sum(record.get("applied") is True for record in records),
        "rolled_back": sum(record.get("rolled_back") is True for record in records),
        "pending_review": sum(record.get("pending_review") is True for record in records),
        "malformed_lines": stats.get("malformed_lines", 0),
        "ledger_error": stats.get("error"),
        "per_agent": dict(sorted(per_agent.items())),
    }, 0


def print_human(report: dict) -> None:
    command = report.get("command", "unknown")
    if report.get("error") and not report.get("success", True):
        print(f"{command.upper()} FAILED: {report['error']}")
        return
    if command == "collect":
        print(f"Evidence: {report['evidence_file']}")
        print(
            f"Collected {report['dispatches']} dispatches across {report['agents']} agents; "
            f"thrashing={report['thrashing_events']}, gates={report['gate_records']}, "
            f"malformed={report['malformed_lines']}"
        )
    elif command == "propose":
        print(f"Proposal: {report['proposal_file']}")
        print("Analyst must fill Proposed Diff, Expected Effect, and Risk; then run validate.")
    elif command == "validate":
        for check in report["checks"]:
            print(f"{check['status']} {check['name']}: {check['detail']}")
        print(f"VALIDATION: {report['verdict']}")
    elif command == "apply":
        if report.get("applied"):
            print(f"APPLIED {report['agent']}: {report['target']}")
        elif report.get("pending_review"):
            print(f"PENDING REVIEW: {report['pending_file']}")
        else:
            print(f"DRY-RUN {report['agent']}: {report.get('detail')}")
    elif command == "rollback":
        print(f"ROLLED BACK {report['agent']}: {report['target']}")
    elif command == "status":
        print(
            f"Proposals={report['proposals']}, applied={report['applied']}, "
            f"rolled_back={report['rolled_back']}, pending={report['pending_review']}, "
            f"malformed={report['malformed_lines']}"
        )
        for agent, state in report["per_agent"].items():
            print(f"  {agent}: {state['last_evolution']} ({state['last_action']})")
    else:
        print_json(report)


def default_traces_dir() -> str:
    override = os.environ.get("PETFISH_EPISTEMIC_DIR")
    if override:
        epistemic_dir = Path(override).expanduser()
    else:
        # Sibling checkout next to this repository (repo root's parent / epistemic-harness).
        epistemic_dir = Path(__file__).resolve().parents[2] / "epistemic-harness"
    return str(epistemic_dir / "traces")


def positive_int(value: str) -> int:
    parsed = int(value)
    if parsed <= 0:
        raise argparse.ArgumentTypeError("must be a positive integer")
    return parsed


def add_json_flag(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--json", action="store_true", help="JSON output")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="evidence -> proposal -> validation -> gated prompt apply"
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    collect_parser = subparsers.add_parser("collect", help="assemble an evidence pack")
    collect_parser.add_argument(
        "--traces-dir",
        default=default_traces_dir(),
        help=(
            "epistemic traces directory (default: $PETFISH_EPISTEMIC_DIR/traces, or "
            "the sibling epistemic-harness checkout next to this repo)"
        ),
    )
    collect_parser.add_argument("--gateway-dir", default=".petfish/gateway")
    collect_parser.add_argument("--loop-ledger", default=".pi/loop_ledger.jsonl")
    collect_parser.add_argument("--window-days", type=positive_int, default=30)
    add_json_flag(collect_parser)

    propose_parser = subparsers.add_parser("propose", help="package evidence and prompt contract")
    propose_parser.add_argument("--agent", required=True)
    propose_parser.add_argument("--evidence", required=True)
    add_json_flag(propose_parser)

    validate_parser = subparsers.add_parser("validate", help="run the validation battery")
    validate_parser.add_argument("--proposal", required=True)
    validate_parser.add_argument("--timeout", type=positive_int, default=120)
    add_json_flag(validate_parser)

    apply_parser = subparsers.add_parser("apply", help="dry-run or gated-apply a proposal")
    apply_parser.add_argument("--proposal", required=True)
    apply_parser.add_argument("--yes", action="store_true", help="confirm the reviewed action")
    add_json_flag(apply_parser)

    rollback_parser = subparsers.add_parser("rollback", help="restore an agent prompt from HEAD")
    rollback_parser.add_argument("--agent", required=True)
    add_json_flag(rollback_parser)

    status_parser = subparsers.add_parser("status", help="summarize the evolution ledger")
    add_json_flag(status_parser)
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
    try:
        if args.command == "collect":
            report, code = command_collect(args, root)
        elif args.command == "propose":
            report, code = command_propose(args, root)
        elif args.command == "validate":
            report, code = command_validate(args, root)
        elif args.command == "apply":
            report, code = command_apply(args, root)
        elif args.command == "rollback":
            report, code = command_rollback(args, root)
        elif args.command == "status":
            report, code = command_status(root)
        else:
            return 2
    except Exception as exc:
        report = {
            "command": args.command,
            "success": False,
            "error": f"{type(exc).__name__}: {exc}",
        }
        code = 2
    if args.json:
        print_json(report)
    else:
        print_human(report)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
