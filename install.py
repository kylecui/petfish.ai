#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.10"
# ///
#
# PEtFiSh Unified Python Installer
# Replaces install.sh, install.ps1, remote-install.sh, remote-install.ps1
#
# Usage:
#   uv run install.py --pack course --target .
#   uv run install.py --pack all --detect
#   uv run install.py --list
#   uv run install.py --pack init --global --force
#

import argparse
import hashlib
import io
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

# ---------------------------------------------------------------------------
# UTF-8 setup
# ---------------------------------------------------------------------------
if isinstance(sys.stdout, io.TextIOWrapper):
    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except Exception:
        pass
if isinstance(sys.stderr, io.TextIOWrapper):
    try:
        sys.stderr.reconfigure(encoding="utf-8")
    except Exception:
        pass
os.environ.setdefault("PYTHONIOENCODING", "utf-8")

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
SCRIPT_ROOT = Path(__file__).resolve().parent

ALIASES: dict[str, str] = {
    "course": "opencode-course-skills-pack",
    "testdocs": "opencode-skill-pack-testcases-usage-docs",
    "deploy": "repo-deploy-ops-skill-pack",
    "petfish": "petfish-style-skill",
    "companion": "petfish-companion-skill",
    "ppt": "opencode-ppt-skills",
    "init": "project-initializer-skill",
    "trust": "trustskills-governance-pack",
    "fish-guard": "trustskills-governance-pack",
    "calibrate": "judgment-calibration-pack",
    "context": "fish-trail",
    "research": "research-skill-pack",
    "reflect": "fish-reflection-pack",
    "fish-init": "project-initializer-skill",
    "fish-core": "petfish-companion-skill",
    "fish-course": "opencode-course-skills-pack",
    "fish-testdocs": "opencode-skill-pack-testcases-usage-docs",
    "fish-deploy": "repo-deploy-ops-skill-pack",
    "fish-style": "petfish-style-skill",
    "fish-slides": "opencode-ppt-skills",
    "fish-calibrate": "judgment-calibration-pack",
    "council-thinking": "judgment-calibration-pack",
    "fish-trail": "fish-trail",
    "fish-research": "research-skill-pack",
    "fish-reflect": "fish-reflection-pack",
    "fish-brain": "petfish-companion-skill",
    "toolchain": "petfish-toolchain-skill",
    "series-style": "series-style-governor-pack",
    "doc-reader": "doc-reader-skill",
    "drawio": "drawio-radar-chart",
    "typst": "typst-pdf-builder",
    "done": "completion-engineering-pack",
    "resilience": "opencode-resilience-pack",
    "annotate": "code-review-annotate-skill",
}

CORE_PACKS = {
    "project-initializer-skill",
    "petfish-companion-skill",
    "petfish-toolchain-skill",
    "fish-trail",
}

CORE_ALIASES = {"init", "companion", "toolchain", "fish-trail"}

# ---------------------------------------------------------------------------
# Phase 3: Distribution constants
# ---------------------------------------------------------------------------
MARKET_INDEX_URL = (
    "https://raw.githubusercontent.com/kylecui/petfish-market/main/index.json"
)
MIRROR_PREFIXES = [
    "",
    "https://ghfast.top/https://",
    "https://mirror.ghproxy.com/https://",
]
REPO_TARBALL_URL = "https://github.com/{owner}/{repo}/tarball/{ref}"
REPO_ARCHIVE_URL = (
    "https://github.com/{owner}/{repo}/archive/refs/heads/{ref}.tar.gz"
)

# Core monorepo remote source (plan: "Remote source"). The ref defaults to the
# latest GitHub release tag and falls back to ``master``.
DEFAULT_CORE_OWNER = "kylecui"
DEFAULT_CORE_REPO = "petfish.ai"
DEFAULT_CORE_REF = "master"
GITHUB_RELEASES_LATEST_URL = (
    "https://api.github.com/repos/{owner}/{repo}/releases/latest"
)

# Module-level staging state for market/community downloads
_market_meta: dict[str, dict] = {}  # pack_name → market metadata dict
_market_pack_dirs: dict[str, Path] = {}  # pack_name → extracted staging Path
_community_staging_dir: tempfile.TemporaryDirectory | None = None
_market_staging_dir: tempfile.TemporaryDirectory | None = None
_core_repo_staging_dir: tempfile.TemporaryDirectory | None = None
_core_repo_extracted: Path | None = None  # cached extraction root
# Core source overrides from --repo/--branch and the per-process ref cache.
_core_source_override: tuple[str, str] | None = None  # (owner, repo) from --repo
_core_ref_override: str | None = None  # ref from --branch
_core_source_cache: tuple[str, str, str, str] | None = None  # (owner, repo, ref, reason)


def _get_community_staging() -> Path:
    """Return (creating if needed) the community staging directory."""
    global _community_staging_dir
    if _community_staging_dir is None:
        _community_staging_dir = tempfile.TemporaryDirectory(prefix="petfish-community-")
    return Path(_community_staging_dir.name)


def _get_market_staging() -> Path:
    """Return (creating if needed) the market staging directory."""
    global _market_staging_dir
    if _market_staging_dir is None:
        _market_staging_dir = tempfile.TemporaryDirectory(prefix="petfish-market-")
    return Path(_market_staging_dir.name)


def _cleanup_staging():
    """Clean up all staging temp directories."""
    global _community_staging_dir, _market_staging_dir, _core_repo_staging_dir
    if _community_staging_dir is not None:
        try:
            _community_staging_dir.cleanup()
        except Exception:
            pass
        _community_staging_dir = None
    if _market_staging_dir is not None:
        try:
            _market_staging_dir.cleanup()
        except Exception:
            pass
        _market_staging_dir = None
    if _core_repo_staging_dir is not None:
        try:
            _core_repo_staging_dir.cleanup()
        except Exception:
            pass
        _core_repo_staging_dir = None


def configure_source(repo: str | None = None, branch: str | None = None) -> None:
    """Record the ``--repo`` / ``--branch`` overrides for the core monorepo.

    ``repo`` is ``owner/name`` (already validated by argparse). Resets the ref
    cache so the next remote fetch resolves with the new overrides."""
    global _core_source_override, _core_ref_override, _core_source_cache
    if repo:
        owner, _, name = repo.partition("/")
        if not owner or not name:
            raise ValueError(f"invalid repo '{repo}': expected 'owner/name'")
        _core_source_override = (owner, name)
    else:
        _core_source_override = None
    _core_ref_override = branch or None
    _core_source_cache = None


def _repo_spec(value: str) -> str:
    """argparse ``type`` validator for ``--repo``: accepts only ``owner/name``."""
    parts = value.split("/")
    if len(parts) != 2 or not parts[0] or not parts[1]:
        raise argparse.ArgumentTypeError(
            f"invalid --repo '{value}': expected 'owner/name'"
        )
    return value


def _release_fallback(reason: str) -> tuple[str, str]:
    """Emit exactly one warning line and return the ``master`` fallback."""
    log_warn(
        f"[source] Could not resolve latest release ({reason}); "
        f"falling back to {DEFAULT_CORE_REF}"
    )
    return DEFAULT_CORE_REF, f"fallback: {reason}"


def _latest_release_ref(owner: str, repo: str) -> tuple[str, str]:
    """Query ``releases/latest`` for ``owner/repo`` and return ``(ref, reason)``.

    Any failure (network exception, non-200 status, invalid JSON, missing or
    non-string ``tag_name``) returns ``(DEFAULT_CORE_REF, "fallback: <category>")``
    after emitting exactly one warning line."""
    url = GITHUB_RELEASES_LATEST_URL.format(owner=owner, repo=repo)
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "petfish-install",
    }
    try:
        req = Request(url, headers=headers)
        with urlopen(req, timeout=10) as resp:
            status = getattr(resp, "status", 200)
            body = resp.read()
    except HTTPError as exc:
        return _release_fallback(f"HTTP {exc.code}")
    except (URLError, OSError) as exc:
        return _release_fallback(f"network error ({type(exc).__name__})")

    if status != 200:
        return _release_fallback(f"HTTP {status}")

    try:
        data = json.loads(body)
    except (json.JSONDecodeError, ValueError):
        return _release_fallback("invalid JSON")

    tag = data.get("tag_name") if isinstance(data, dict) else None
    if not isinstance(tag, str) or not tag:
        return _release_fallback("missing tag_name")

    return tag, "latest release"


def resolve_core_source() -> tuple[str, str, str, str]:
    """Resolve ``(owner, repo, ref, reason)`` for the core monorepo fetch.

    Cached for the process (at most one API call). ``--branch`` wins with no
    network call; otherwise the latest GitHub release tag is used, falling back
    to ``master`` on any failure. Emits exactly one INFO line."""
    global _core_source_cache
    if _core_source_cache is not None:
        return _core_source_cache

    owner, repo = _core_source_override or (DEFAULT_CORE_OWNER, DEFAULT_CORE_REPO)
    if _core_ref_override:
        ref, reason = _core_ref_override, "--branch"
    else:
        ref, reason = _latest_release_ref(owner, repo)

    log(f"source: {owner}/{repo}@{ref} ({reason})")
    _core_source_cache = (owner, repo, ref, reason)
    return _core_source_cache


def _ensure_core_repo_extracted(github_token: str | None = None) -> Path | None:
    """Download and extract the core monorepo once.
    Returns the root of the extracted repo (containing packs/core/ etc.),
    or None on failure. Cached for the lifetime of the process."""
    global _core_repo_staging_dir, _core_repo_extracted
    if _core_repo_extracted is not None and _core_repo_extracted.is_dir():
        return _core_repo_extracted

    owner, repo, ref, _reason = resolve_core_source()

    _core_repo_staging_dir = tempfile.TemporaryDirectory(prefix="petfish-core-")
    staging = Path(_core_repo_staging_dir.name)
    tarball_url = REPO_TARBALL_URL.format(owner=owner, repo=repo, ref=ref)
    log(f"[core] Downloading {owner}/{repo}@{ref} for core packs...")

    dl_ok = False
    if download_tarball(tarball_url, staging, github_token=github_token):
        # Find the extracted directory (GitHub tarballs extract to owner-repo-ref/)
        for child in staging.iterdir():
            if child.is_dir() and child.name != "archive.tar.gz":
                _core_repo_extracted = child
                dl_ok = True
                break

    if not dl_ok:
        # Fall back to git clone
        log("[core] Tarball download failed, falling back to git clone...")
        clone_dest = staging / "petfish-ai-clone"
        clone_url = f"https://github.com/{owner}/{repo}.git"
        if download_git_clone(clone_url, clone_dest, ref=ref, github_token=github_token):
            _core_repo_extracted = clone_dest
            dl_ok = True

    if not dl_ok:
        log_warn(f"[core] Failed to download {owner}/{repo} repo for core packs")
        _core_repo_staging_dir.cleanup()
        _core_repo_staging_dir = None
        return None

    return _core_repo_extracted


def find_core_pack_remote(
    pack_name: str, github_token: str | None = None
) -> Path | None:
    """Find a core pack by downloading the petfish.ai repo.
    Returns the pack directory path or None."""
    repo_root = _ensure_core_repo_extracted(github_token=github_token)
    if repo_root is None:
        return None
    for subdir in ("core", "optional"):
        candidate = repo_root / "packs" / subdir / pack_name
        if candidate.is_dir():
            return candidate
    return None
HARDCODED_PLATFORMS: dict = {
    "platforms": {
        "opencode": {
            "display_name": "OpenCode",
            "project": {
                "skills_dir": ".opencode/skills",
                "commands_dir": ".opencode/commands",
                "agents_dir": ".opencode/agents",
                "config_file": "opencode.json",
                "instructions_file": "AGENTS.md",
                "rules_dir": None,
            },
            "global": {
                "skills_dir": "~/.config/opencode/skills",
                "commands_dir": "~/.config/opencode/commands",
                "agents_dir": "~/.config/opencode/agents",
                "config_file": None,
                "instructions_file": None,
            },
            "skill_format": "SKILL.md",
            "detect_markers": [".opencode", "opencode.json"],
            "instructions_merge_strategy": "marker_based",
            "notes": "Primary development platform for PEtFiSh.",
        },
        "claude": {
            "display_name": "Claude Code",
            "project": {
                "skills_dir": ".claude/skills",
                "commands_dir": ".claude/commands",
                "agents_dir": ".claude/agents",
                "config_file": ".claude/settings.json",
                "instructions_file": "CLAUDE.md",
                "rules_dir": ".claude/rules",
            },
            "global": {
                "skills_dir": "~/.claude/skills",
                "commands_dir": "~/.claude/commands",
                "agents_dir": "~/.claude/agents",
                "config_file": "~/.claude/settings.json",
                "instructions_file": "~/.claude/CLAUDE.md",
            },
            "skill_format": "SKILL.md",
            "detect_markers": [".claude", "CLAUDE.md"],
            "instructions_merge_strategy": "marker_based",
            "instructions_translation": {
                "source": "AGENTS.md",
                "target": "CLAUDE.md",
                "method": "rename_with_header",
            },
            "notes": "SKILL.md format is fully compatible with OpenCode. Instructions file differs (CLAUDE.md vs AGENTS.md).",
        },
        "codex": {
            "display_name": "Codex",
            "project": {
                "skills_dir": ".agents/skills",
                "commands_dir": None,
                "agents_dir": ".codex/agents",
                "config_file": ".codex/config.toml",
                "instructions_file": "AGENTS.md",
                "rules_dir": None,
            },
            "global": {
                "skills_dir": "~/.agents/skills",
                "commands_dir": None,
                "agents_dir": "~/.codex/agents",
                "config_file": "~/.codex/config.toml",
                "instructions_file": "~/.codex/AGENTS.md",
            },
            "skill_format": "SKILL.md",
            "detect_markers": [".codex"],
            "instructions_merge_strategy": "marker_based",
            "notes": "Uses AGENTS.md natively. Skills go to .agents/skills/ (shared universal path). No commands dir — uses skills with user-invocable frontmatter.",
        },
        "cursor": {
            "display_name": "Cursor",
            "project": {
                "skills_dir": ".cursor/skills",
                "commands_dir": None,
                "agents_dir": None,
                "config_file": None,
                "instructions_file": None,
                "rules_dir": ".cursor/rules",
            },
            "global": {
                "skills_dir": None,
                "commands_dir": None,
                "agents_dir": None,
                "config_file": None,
                "instructions_file": None,
            },
            "skill_format": "SKILL.md",
            "detect_markers": [".cursor", ".cursorrules"],
            "instructions_merge_strategy": "mdc_rules",
            "instructions_translation": {
                "source": "AGENTS.md",
                "target": ".cursor/rules/petfish-agents.mdc",
                "method": "wrap_as_mdc",
            },
            "condense": {"max_tokens": 8000},
            "notes": "Supports SKILL.md natively. Instructions translated to .mdc format in rules/ dir. No global skill path — project-level only.",
        },
        "copilot": {
            "display_name": "GitHub Copilot",
            "project": {
                "skills_dir": ".github/skills",
                "commands_dir": None,
                "agents_dir": None,
                "config_file": None,
                "instructions_file": ".github/copilot-instructions.md",
                "rules_dir": ".github/instructions",
            },
            "global": {
                "skills_dir": None,
                "commands_dir": None,
                "agents_dir": None,
                "config_file": None,
                "instructions_file": None,
            },
            "skill_format": "SKILL.md",
            "detect_markers": [".github/copilot-instructions.md", ".github/skills"],
            "instructions_merge_strategy": "marker_based",
            "instructions_translation": {
                "source": "AGENTS.md",
                "target": ".github/copilot-instructions.md",
                "method": "rename_with_header",
            },
            "notes": "Supports SKILL.md under .github/skills/. Instructions go to .github/copilot-instructions.md. No global skill support — project and org level only.",
        },
        "windsurf": {
            "display_name": "Windsurf",
            "project": {
                "skills_dir": ".windsurf/skills",
                "commands_dir": None,
                "agents_dir": None,
                "config_file": None,
                "instructions_file": ".windsurfrules",
                "rules_dir": ".windsurf/rules",
            },
            "global": {
                "skills_dir": None,
                "commands_dir": None,
                "agents_dir": None,
                "config_file": "~/.codeium/windsurf/config.json",
                "instructions_file": "~/.codeium/windsurf/memories/global_rules.md",
            },
            "skill_format": "SKILL.md",
            "detect_markers": [".windsurf", ".windsurfrules"],
            "instructions_merge_strategy": "marker_based",
            "instructions_translation": {
                "source": "AGENTS.md",
                "target": ".windsurfrules",
                "method": "rename_with_header",
            },
            "condense": {"max_tokens": 6000},
            "notes": "Supports SKILL.md under .windsurf/skills/. Instructions file is .windsurfrules at project root.",
        },
        "antigravity": {
            "display_name": "Antigravity",
            "project": {
                "skills_dir": ".agents/skills",
                "commands_dir": ".agents/workflows",
                "agents_dir": ".agents/rules",
                "config_file": None,
                "instructions_file": "AGENTS.md",
                "rules_dir": None,
            },
            "global": {
                "skills_dir": "~/.gemini/antigravity/skills",
                "commands_dir": "~/.gemini/antigravity/workflows",
                "agents_dir": None,
                "config_file": None,
                "instructions_file": None,
            },
            "skill_format": "SKILL.md",
            "detect_markers": [".agents", "GEMINI.md"],
            "instructions_merge_strategy": "marker_based",
            "notes": "Google Gemini-based platform. Uses .agents/ universal path.",
        },
        "universal": {
            "display_name": "Universal (cross-platform)",
            "project": {
                "skills_dir": ".agents/skills",
                "commands_dir": None,
                "agents_dir": None,
                "config_file": None,
                "instructions_file": "AGENTS.md",
                "rules_dir": None,
            },
            "global": {
                "skills_dir": "~/.agents/skills",
                "commands_dir": None,
                "agents_dir": None,
                "config_file": None,
                "instructions_file": None,
            },
            "skill_format": "SKILL.md",
            "detect_markers": [],
            "instructions_merge_strategy": "marker_based",
            "notes": "Fallback cross-platform path (.agents/skills/ + AGENTS.md). Recognized by Codex, Antigravity, and several other tools.",
        },
    },
    "platform_groups": {
        "all": ["opencode", "claude", "codex", "cursor", "copilot", "windsurf", "antigravity"],
        "primary": ["opencode", "claude", "codex"],
        "ide": ["cursor", "copilot", "windsurf"],
        "cli": ["opencode", "claude", "codex", "antigravity"],
    },
}


# ---------------------------------------------------------------------------
# Color output helpers
# ---------------------------------------------------------------------------
def _is_tty():
    """Check if stdout is a TTY."""
    try:
        return hasattr(sys.stdout, "isatty") and sys.stdout.isatty()
    except Exception:
        return False


_TTY = _is_tty()


def _c(code: str, text: str) -> str:
    if _TTY:
        return f"\033[{code}m{text}\033[0m"
    return text


def green(text: str) -> str:
    return _c("32", text)


def yellow(text: str) -> str:
    return _c("33", text)


def red(text: str) -> str:
    return _c("31", text)


def bold(text: str) -> str:
    return _c("1", text)


def log(msg: str):
    """Print to stderr (action log)."""
    print(f"  {msg}", file=sys.stderr)


def log_success(msg: str):
    log(green(f"+ {msg}"))


def log_warn(msg: str):
    log(yellow(f"! {msg}"))


def log_error(msg: str):
    print(f"  {red(f'ERROR: {msg}')}", file=sys.stderr)


def banner(msg: str):
    print(f"[胖鱼 PEtFiSh] {msg}", file=sys.stderr)


# ---------------------------------------------------------------------------
# Platforms data loading
# ---------------------------------------------------------------------------
def _home_dir() -> Path:
    """The user's home directory. Patchable in tests (Unit 2a)."""
    return Path.home()


# D56: explicit marker for "default_agent was absent before install".
_DEFAULT_AGENT_ABSENT = "<absent>"
_DEFAULT_AGENT_BUILTINS = {"build", "plan", "general", "explore"}


def _uv_executable() -> Path | None:
    """D55: resolve uv for global MCP commands (patchable in tests)."""
    exe = "uv.exe" if os.name == "nt" else "uv"
    candidate = _home_dir() / ".local" / "bin" / exe
    if candidate.is_file():
        return candidate
    found = shutil.which("uv")
    return Path(found) if found else None


def _expand_user_path(value) -> Path:
    """Expand a ``~/``-prefixed path via :func:`_home_dir` (patchable)."""
    text = str(value)
    if text == "~":
        return _home_dir()
    if text.startswith("~/") or text.startswith("~\\"):
        return _home_dir() / text[2:]
    return Path(text)


def load_platforms() -> dict:
    """Load platforms.json, with hardcoded fallback."""
    p = SCRIPT_ROOT / "platforms.json"
    if p.is_file():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as exc:
            log_warn(f"Failed to parse platforms.json: {exc}; using hardcoded fallback")
    return HARDCODED_PLATFORMS


# ---------------------------------------------------------------------------
# Platform detection
# ---------------------------------------------------------------------------
def detect_platform(target: Path, platforms_data: dict) -> str:
    """Detect platform from target directory markers. Returns platform name."""
    plats = platforms_data.get("platforms", {})
    for plat_name, plat_info in plats.items():
        markers = plat_info.get("detect_markers", [])
        for marker in markers:
            if (target / marker).exists():
                return plat_name
    return "universal"


def resolve_platform_name(name: str, platforms_data: dict) -> list[str]:
    """Resolve a platform name or group to a list of platform names."""
    groups = platforms_data.get("platform_groups", {})
    if name in groups:
        return groups[name]
    plats = platforms_data.get("platforms", {})
    if name in plats:
        return [name]
    log_error(f"Unknown platform: {name}")
    sys.exit(1)


def get_platform_dirs(
    plat_name: str, platforms_data: dict, use_global: bool, target: Path
) -> dict:
    """Get platform-specific directory mappings (absolute paths)."""
    plats = platforms_data.get("platforms", {})
    plat = plats.get(plat_name)
    if plat is None:
        return {}
    mode = "global" if use_global else "project"
    dirs = plat.get(mode, {})
    resolved = {}
    for key, rel in dirs.items():
        if rel is None:
            resolved[key] = None
        elif rel.startswith("~/"):
            expanded = _expand_user_path(rel)
            resolved[key] = expanded
        else:
            resolved[key] = target / rel
    return resolved


# ---------------------------------------------------------------------------
# Pack resolution
# ---------------------------------------------------------------------------
def is_core_pack(pack_name: str) -> bool:
    """Check if a pack is a core pack."""
    return pack_name in CORE_PACKS


def find_pack_dir(pack_name: str) -> Path | None:
    """Find a pack directory under packs/core/ or packs/optional/.

    Tries the exact directory, the ``<name>-pack`` convention, then a manifest
    ``name`` match (directory names often differ from manifest names).
    """
    for subdir in ("core", "optional"):
        base = SCRIPT_ROOT / "packs" / subdir
        for candidate_name in (pack_name, pack_name + "-pack"):
            candidate = base / candidate_name
            if candidate.is_dir():
                return candidate
    for subdir in ("core", "optional"):
        base = SCRIPT_ROOT / "packs" / subdir
        if not base.is_dir():
            continue
        for child in sorted(base.iterdir()):
            manifest_file = child / "pack-manifest.json"
            if not manifest_file.is_file():
                continue
            try:
                data = json.loads(manifest_file.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                continue
            if data.get("name") == pack_name:
                return child
    return None


def find_all_packs() -> list[str]:
    """Find all available packs in packs/core/ and packs/optional/."""
    packs = []
    for subdir in ("core", "optional"):
        base = SCRIPT_ROOT / "packs" / subdir
        if base.is_dir():
            for child in sorted(base.iterdir()):
                if child.is_dir() and (child / "pack-manifest.json").is_file():
                    packs.append(child.name)
    return packs


# ---------------------------------------------------------------------------
# Phase 3: Network helpers
# ---------------------------------------------------------------------------
def fetch_url_with_mirrors(
    url: str, timeout: int = 30, github_token: str | None = None
) -> bytes | None:
    """Try URL directly, then via mirrors. Return response body bytes."""
    headers: dict[str, str] = {}
    if github_token:
        headers["Authorization"] = f"token {github_token}"

    for prefix in MIRROR_PREFIXES:
        full_url = f"{prefix}{url}"
        try:
            req = Request(full_url, headers=headers)
            with urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except (URLError, HTTPError, OSError):
            continue
    return None


# ---------------------------------------------------------------------------
# Phase 3: Market index query
# ---------------------------------------------------------------------------
def query_market_index(
    pack_alias: str, github_token: str | None = None
) -> dict | None:
    """Query petfish-market index.json for optional pack metadata.
    Returns matching pack dict or None."""
    raw = fetch_url_with_mirrors(MARKET_INDEX_URL, timeout=10, github_token=github_token)
    if raw is None:
        return None
    try:
        data = json.loads(raw)
    except (json.JSONDecodeError, ValueError):
        return None

    for pack in data.get("packs", []):
        aliases = pack.get("alias", []) or pack.get("aliases", []) or []
        if isinstance(aliases, str):
            aliases = [aliases]
        if pack_alias in aliases or pack.get("name") == pack_alias:
            return pack
    return None


# ---------------------------------------------------------------------------
# Phase 3: Tarball download with retry
# ---------------------------------------------------------------------------
def download_tarball(
    url: str,
    dest_dir: Path,
    github_token: str | None = None,
    max_retries: int = 3,
) -> bool:
    """Download and extract a GitHub tarball. Returns True on success."""
    import io

    headers: dict[str, str] = {}
    if github_token:
        headers["Authorization"] = f"token {github_token}"

    dest_dir.mkdir(parents=True, exist_ok=True)
    archive_path = dest_dir / "archive.tar.gz"

    for attempt in range(1, max_retries + 1):
        try:
            req = Request(url, headers=headers)
            with urlopen(req, timeout=30) as resp:
                if resp.status == 200:
                    archive_path.write_bytes(resp.read())
                    break
                else:
                    log_warn(f"HTTP {resp.status} downloading tarball")
                    if resp.status in (429, 403) and attempt < max_retries:
                        wait = 2 ** attempt
                        log(f"Rate limited, retrying in {wait}s... (attempt {attempt}/{max_retries})")
                        time.sleep(wait)
                        archive_path.unlink(missing_ok=True)
                        continue
                    return False
        except HTTPError as e:
            if e.code in (429, 403) and attempt < max_retries:
                wait = 2 ** attempt
                log(f"Rate limited (HTTP {e.code}), retrying in {wait}s... (attempt {attempt}/{max_retries})")
                time.sleep(wait)
                archive_path.unlink(missing_ok=True)
                continue
            log_warn(f"HTTP error downloading tarball: {e}")
            return False
        except (URLError, OSError) as e:
            log_warn(f"Network error downloading tarball: {e}")
            return False
    else:
        return False

    # Extract tarball
    if not archive_path.is_file():
        return False
    try:
        with tarfile.open(archive_path, "r:gz") as tf:
            tf.extractall(dest_dir)
        archive_path.unlink(missing_ok=True)
        return True
    except (tarfile.TarError, OSError) as e:
        log_warn(f"Failed to extract tarball: {e}")
        archive_path.unlink(missing_ok=True)
        return False


# ---------------------------------------------------------------------------
# Phase 3: Git clone fallback
# ---------------------------------------------------------------------------
def download_git_clone(
    repo_url: str,
    dest_dir: Path,
    ref: str | None = None,
    github_token: str | None = None,
    max_retries: int = 3,
) -> bool:
    """Fall back to git clone when tarball fails. Returns True on success."""
    # Embed token in URL if provided
    clone_url = repo_url
    if github_token and "github.com" in repo_url:
        clone_url = repo_url.replace("https://", f"https://{github_token}@")

    cmd = ["git", "clone", "--depth", "1"]
    if ref:
        cmd += ["--branch", ref]
    cmd += [clone_url, str(dest_dir)]

    for attempt in range(1, max_retries + 1):
        try:
            result = subprocess.run(
                cmd, capture_output=True, text=True, timeout=120
            )
            if result.returncode == 0:
                return True
            if attempt < max_retries:
                wait = 2 ** attempt
                log(f"git clone failed, retrying in {wait}s... (attempt {attempt}/{max_retries})")
                time.sleep(wait)
                if dest_dir.is_dir():
                    shutil.rmtree(dest_dir, ignore_errors=True)
        except (subprocess.TimeoutExpired, OSError) as e:
            if attempt < max_retries:
                wait = 2 ** attempt
                log(f"git clone error: {e}, retrying in {wait}s... (attempt {attempt}/{max_retries})")
                time.sleep(wait)
                if dest_dir.is_dir():
                    shutil.rmtree(dest_dir, ignore_errors=True)
            else:
                log_warn(f"git clone failed after {max_retries} attempts: {e}")
                return False
    return False


# ---------------------------------------------------------------------------
# Phase 3: Community pack download
# ---------------------------------------------------------------------------
def _parse_community_spec(spec: str) -> tuple[str, str, str | None]:
    """Parse 'community/owner/repo[/ref]' → (owner, repo, ref|None)."""
    parts = spec.split("/")
    if len(parts) < 3 or parts[0] != "community":
        return ("", "", None)
    owner = parts[1]
    repo = parts[2]
    ref = parts[3] if len(parts) >= 4 else None
    return (owner, repo, ref)


def download_community_pack(
    spec: str, github_token: str | None = None
) -> tuple[str, Path] | None:
    """Download a community skill from GitHub.
    Returns (pack_dir_name, staging_path) or None on failure."""
    owner, repo, ref = _parse_community_spec(spec)
    if not owner or not repo:
        log_error(f"Invalid community pack spec '{spec}'. Expected: community/<owner>/<repo>[/<ref>]")
        return None

    pack_dir_name = f"community--{owner}--{repo}"
    staging = _get_community_staging()
    staged_pack = staging / pack_dir_name

    if staged_pack.is_dir():
        # Already downloaded in this run
        return (pack_dir_name, staged_pack)

    github_ref = ref or "main"
    tarball_url = REPO_ARCHIVE_URL.format(owner=owner, repo=repo, ref=github_ref)
    log(f"[community] Downloading {owner}/{repo} (ref: {github_ref})...")

    dl_tmp = Path(tempfile.mkdtemp(prefix="petfish-dl-"))
    dl_ok = False

    # Try tarball download first
    if download_tarball(tarball_url, dl_tmp, github_token=github_token):
        # Find extracted directory
        extracted = None
        for child in dl_tmp.iterdir():
            if child.is_dir() and child.name != "archive.tar.gz":
                extracted = child
                break
        if extracted:
            shutil.move(str(extracted), str(staged_pack))
            dl_ok = True
        else:
            log_warn("Failed to extract community pack tarball")

    if not dl_ok:
        # Fall back to git clone
        log("[community] Tarball download failed, falling back to git clone...")
        clone_url = f"https://github.com/{owner}/{repo}.git"
        if download_git_clone(clone_url, staged_pack, ref=ref, github_token=github_token):
            dl_ok = True
        else:
            log_error(f"Failed to download community pack {owner}/{repo}")
            shutil.rmtree(dl_tmp, ignore_errors=True)
            return None

    shutil.rmtree(dl_tmp, ignore_errors=True)

    # Validate: must have .opencode/ directory
    if not (staged_pack / ".opencode").is_dir():
        log_error(f"Community pack {owner}/{repo} has no .opencode/ directory. Not a valid skill pack.")
        shutil.rmtree(staged_pack, ignore_errors=True)
        return None

    # Check for at least one of skills/, commands/, agents/
    has_content = (
        (staged_pack / ".opencode" / "skills").is_dir()
        or (staged_pack / ".opencode" / "commands").is_dir()
        or (staged_pack / ".opencode" / "agents").is_dir()
    )
    if not has_content:
        log_error(f"Community pack {owner}/{repo} .opencode/ has no skills/, commands/, or agents/. Not a valid skill pack.")
        shutil.rmtree(staged_pack, ignore_errors=True)
        return None

    # Generate a minimal pack-manifest.json if missing
    manifest_file = staged_pack / "pack-manifest.json"
    if not manifest_file.is_file():
        skills = []
        commands = []
        agents = []
        skills_path = staged_pack / ".opencode" / "skills"
        if skills_path.is_dir():
            skills = sorted(d.name for d in skills_path.iterdir() if d.is_dir())
        commands_path = staged_pack / ".opencode" / "commands"
        if commands_path.is_dir():
            commands = sorted(f.name for f in commands_path.iterdir() if f.is_file())
        agents_path = staged_pack / ".opencode" / "agents"
        if agents_path.is_dir():
            agents = sorted(d.name for d in agents_path.iterdir() if d.is_dir())
        plugins_path = staged_pack / ".opencode" / "plugin"
        if plugins_path.is_dir():
            plugins = sorted(
                f".opencode/plugin/{f.name}"
                for f in plugins_path.iterdir()
                if f.is_file() and f.suffix == ".ts"
            )
        else:
            plugins = []
        auto_manifest = {
            "name": pack_dir_name,
            "version": "0.0.0",
            "description": f"Community pack from {owner}/{repo}",
            "skills": skills,
            "commands": commands,
            "agents": agents,
            "plugins": plugins,
            "skill_count": len(skills),
            "command_count": len(commands),
            "agent_count": len(agents),
            "plugin_count": len(plugins),
        }
        manifest_file.write_text(
            json.dumps(auto_manifest, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )

    return (pack_dir_name, staged_pack)


# ---------------------------------------------------------------------------
# Phase 3: Market pack download
# ---------------------------------------------------------------------------
def download_market_pack(
    pack_name: str, github_token: str | None = None
) -> Path | None:
    """Download an optional pack from a market-sourced external repo.
    Returns the extracted root dir or None."""
    meta = _market_meta.get(pack_name)
    if not meta:
        return None

    repo = meta.get("repo", "")
    ref = meta.get("ref", "main")
    if not repo:
        return None

    # Dedup: check if same repo+ref already downloaded
    for existing_name, existing_dir in _market_pack_dirs.items():
        existing_meta = _market_meta.get(existing_name, {})
        if existing_meta.get("repo") == repo and existing_meta.get("ref", "main") == ref:
            _market_pack_dirs[pack_name] = existing_dir
            return existing_dir

    log(f"[market] Downloading {pack_name} from {repo}@{ref}...")
    staging = _get_market_staging()
    tarball_url = REPO_TARBALL_URL.format(
        owner=repo.split("/")[0], repo=repo.split("/")[-1], ref=ref
    )
    dl_tmp = Path(tempfile.mkdtemp(prefix="petfish-market-dl-"))

    dl_ok = False
    extracted_dir = None

    if download_tarball(tarball_url, dl_tmp, github_token=github_token):
        # Find extracted directory
        for child in dl_tmp.iterdir():
            if child.is_dir() and child.name != "archive.tar.gz":
                extracted_dir = child
                break
        if extracted_dir:
            dl_ok = True

    if not dl_ok:
        # Fall back to git clone
        log("[market] Tarball download failed, falling back to git clone...")
        clone_url = f"https://github.com/{repo}.git"
        clone_dest = dl_tmp / "clone"
        if download_git_clone(clone_url, clone_dest, ref=ref, github_token=github_token):
            extracted_dir = clone_dest
            dl_ok = True

    if not dl_ok or extracted_dir is None:
        log_warn(f"Failed to download {pack_name} from {repo}@{ref}")
        shutil.rmtree(dl_tmp, ignore_errors=True)
        return None

    # Move to staging
    staging_dest = staging / extracted_dir.name
    if extracted_dir != staging_dest:
        if staging_dest.is_dir():
            shutil.rmtree(staging_dest, ignore_errors=True)
        shutil.move(str(extracted_dir), str(staging_dest))

    _market_pack_dirs[pack_name] = staging_dest
    return staging_dest


# ---------------------------------------------------------------------------
# Phase 3: Enhanced pack directory resolution
# ---------------------------------------------------------------------------
def find_pack_dir_enhanced(
    pack_name: str,
    offline: bool = False,
    github_token: str | None = None,
) -> Path | None:
    """Find pack directory with market fallback for optional packs.
    1. Check community staging
    2. Check local packs/core/ and packs/optional/
    3. If not offline and not core, query market and download
    """
    # Community packs are in community staging
    if pack_name.startswith("community--"):
        staging = _get_community_staging()
        candidate = staging / pack_name
        if candidate.is_dir():
            return candidate
        return None

    # Local packs
    for subdir in ("core", "optional"):
        candidate = SCRIPT_ROOT / "packs" / subdir / pack_name
        if candidate.is_dir():
            return candidate

    # D43: the offline guard must run before any network-backed extraction.
    if offline:
        return None

    # Check extracted core repo (remote mode: SCRIPT_ROOT is temp dir,
    # but _ensure_core_repo_extracted downloads the monorepo)
    core_root = _ensure_core_repo_extracted(github_token=github_token)
    if core_root:
        for subdir in ("core", "optional"):
            # Try exact name and name + "-pack" suffix (directory may differ from manifest name)
            for candidate_name in (pack_name, pack_name + "-pack"):
                candidate = core_root / "packs" / subdir / candidate_name
                if candidate.is_dir() and (candidate / "pack-manifest.json").is_file():
                    return candidate

    # Core packs: try downloading the petfish.ai repo if no local packs/ dir
    if is_core_pack(pack_name):
        log(f"[core] Pack '{pack_name}' not found locally, downloading from petfish.ai repo...")
        return find_core_pack_remote(pack_name, github_token=github_token)

    # Try market for optional packs
    meta = query_market_index(pack_name, github_token=github_token)
    if meta:
        _market_meta[pack_name] = meta
        staging = download_market_pack(pack_name, github_token=github_token)
        if staging:
            # Resolve the actual pack dir within the extracted archive
            meta_path = meta.get("path", "")
            if meta_path:
                pack_path = staging / meta_path
                if pack_path.is_dir():
                    if pack_path.name == ".opencode":
                        return pack_path.parent
                    return pack_path
            # Walk the extracted tree for the pack dir name
            for child in staging.rglob(pack_name):
                if child.is_dir() and (child / ".opencode").is_dir():
                    return child
                if child.is_dir() and (child / "pack-manifest.json").is_file():
                    return child
            # Return staging root itself if it has .opencode
            if (staging / ".opencode").is_dir():
                return staging
            # (#265) Downloaded but no identifiable pack dir — say exactly why
            # instead of returning a manifest-less dir that fails later with a
            # confusing "No pack-manifest.json" error.
            log_warn(
                f"[market] {pack_name}: downloaded from "
                f"{meta.get('repo', '?')}@{meta.get('ref', 'main')} but no pack "
                "directory found (missing pack-manifest.json / .opencode). "
                "Market entry may point at a stale path."
            )
            return None

    return None


def resolve_pack_names(raw: str) -> list[str]:
    """Resolve comma-separated pack specifiers to canonical names."""
    tokens = [t.strip() for t in raw.split(",") if t.strip()]
    if not tokens:
        return []
    if len(tokens) == 1 and tokens[0] == "all":
        local_packs = find_all_packs()
        if local_packs:
            # Also query market index for packs not available locally
            # (e.g. typst-pdf-builder lives in a separate repo)
            try:
                payload = fetch_url_with_mirrors(MARKET_INDEX_URL, timeout=10)
                if payload:
                    data = json.loads(payload)
                    for pack in data.get("packs", []):
                        name = pack.get("name")
                        if name and name not in local_packs:
                            local_packs.append(name)
            except Exception:
                pass  # Offline or market unavailable — use local packs only
            return local_packs
        # Remote mode: no local packs/ dir (SCRIPT_ROOT is temp dir with only the
        # downloaded script). Download core repo + query market index to discover
        # all available packs.
        result: list[str] = []
        core_root = _ensure_core_repo_extracted()
        if core_root:
            for subdir in ("core", "optional"):
                base = core_root / "packs" / subdir
                if base.is_dir():
                    for child in sorted(base.iterdir()):
                        if child.is_dir() and (child / "pack-manifest.json").is_file():
                            # Use manifest name to avoid dir-name vs market-name mismatch
                            # (e.g. dir "drawio-radar-chart-pack" → manifest name "drawio-radar-chart")
                            mf = load_manifest(child)
                            pname = mf.get("name", child.name) if mf else child.name
                            result.append(pname)
        # Also query market index for optional packs (may include packs not in
        # the core repo snapshot, or community packs)
        payload = fetch_url_with_mirrors(MARKET_INDEX_URL, timeout=10)
        if payload:
            try:
                data = json.loads(payload)
                for pack in data.get("packs", []):
                    name = pack.get("name")
                    if name and name not in result:
                        result.append(name)
            except (json.JSONDecodeError, ValueError):
                pass
        return result
    result = []
    for token in tokens:
        if token.startswith("community/"):
            # Community packs are handled by download_community_pack
            # We keep the original spec as the identifier
            result.append(token)
            continue
        canonical = _canonical_pack_key(token)
        result.append(canonical)
    return result


# ---------------------------------------------------------------------------
# Pack manifest
# ---------------------------------------------------------------------------
def load_manifest(pack_dir: Path) -> dict | None:
    """Load pack-manifest.json from a pack directory."""
    mf = pack_dir / "pack-manifest.json"
    if not mf.is_file():
        return None
    try:
        return json.loads(mf.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None


# ---------------------------------------------------------------------------
# Version comparison
# ---------------------------------------------------------------------------
def parse_semver(version_str: str) -> tuple[int, int, int]:
    """Parse a semver string like '1.2.3'."""
    m = re.match(r"(\d+)\.(\d+)\.(\d+)", version_str or "0.0.0")
    if m:
        return (int(m.group(1)), int(m.group(2)), int(m.group(3)))
    return (0, 0, 0)


def compare_versions(
    installed_ver: str | None,
    source_ver: str,
    legacy_names: list[str] | None,
    registry: dict,
) -> str:
    """Compare installed vs source version.
    Returns: 'same', 'newer', 'not-installed', 'unknown'.
    """
    # Check all possible names (current + legacy)
    names_to_check = []
    if legacy_names:
        names_to_check = list(legacy_names)
    # The canonical name is checked separately

    # Check if canonical name is in registry
    if installed_ver is not None:
        inst = parse_semver(installed_ver)
        src = parse_semver(source_ver)
        if inst == src:
            return "same"
        if src > inst:
            return "newer"
        return "same"  # installed is newer

    # Check legacy names in registry
    if legacy_names:
        for ln in legacy_names:
            entry = registry.get("packs", {}).get(ln)
            if isinstance(entry, dict):
                iv = entry.get("version")
                if iv:
                    inst = parse_semver(iv)
                    src = parse_semver(source_ver)
                    if inst == src:
                        return "same"
                    if src > inst:
                        return "newer"
                    return "same"

    return "not-installed"


# ---------------------------------------------------------------------------
# Registry (installed-packs.json)
# ---------------------------------------------------------------------------

# Known pack renames: old_name → new_name (#207)
# Stale registry keys from old names are cleaned up on load.
# Single source of pack-key renames (old_name → canonical_name). B7: the two
# historical definitions are merged here; nothing else may redefine it.
PACK_RENAMES = {
    "series-style-governor": "series-style-governor-pack",
    "context-router-skill": "fish-trail",
    "companion": "petfish-companion-skill",
    "toolchain": "petfish-toolchain-skill",
    "project-initializer": "project-initializer-skill",
    "anti-sycophancy-calibration": "anti-sycophancy-calibration-pack",
    "anti-sycophancy-calibration-pack": "judgment-calibration-pack",
    "petfish-style-rewriter": "petfish-style-skill",
    "de-ai-detector": "petfish-style-skill",
    "style-extractor": "petfish-style-skill",
    "skill-trust-governance": "trustskills-governance-pack",
}

# B7: report alias keys whose rename target disagrees with ALIASES.
_ALIAS_RENAME_CONFLICTS = sorted(
    key for key in ALIASES if key in PACK_RENAMES and ALIASES[key] != PACK_RENAMES[key]
)

# Known skill directory renames (#241): old_skill → new_skill
# Legacy global dirs cause stale Codex thread entries after upgrade.
LEGACY_SKILL_DIRS = {
    "petfish-companion": "fish-brain",
    "marketplace-connector": "fish-market",
    "context-router-skill": "fish-trail",
}


def detect_legacy_global_skills(plat_dirs: dict) -> list[tuple[str, str, str]]:
    """Check global skill dirs for legacy skill names (#241).

    Returns list of (legacy_name, new_name, found_path) tuples.
    """
    found = []
    # Check common global skill roots
    global_roots = []
    home = _home_dir()
    for pattern in [".agents/skills", ".codex/skills", ".opencode/skills", ".config/opencode/skills"]:
        global_roots.append(home / pattern)
    # Also check platform-specific global dir if provided
    skills_dir = plat_dirs.get("skills_dir", "")
    if skills_dir:
        p = Path(skills_dir)
        # Only check parent if it looks like a global path (not project-local)
        if ".opencode" not in str(p) and "agents" not in str(p).split(p.anchor):
            pass  # skip project-local

    for root in global_roots:
        if not root.is_dir():
            continue
        for legacy_name, new_name in LEGACY_SKILL_DIRS.items():
            legacy_path = root / legacy_name
            if legacy_path.is_dir():
                found.append((legacy_name, new_name, str(legacy_path)))
    return found


class RegistryError(Exception):
    """Raised when an existing registry cannot be parsed or normalized (D42)."""


_REGISTRY_PATH_LIST_FIELDS = (
    "skills",
    "commands",
    "agents",
    "plugins",
    "plugin_assets",
    "agent_paths",
    "files",
    "mcp_servers_added",
    "mcp_servers_overwritten",
    "config_containers_created",
    "hooks_containers_created",
    "preexisting_identical",
)


def _canonical_pack_key(name: str) -> str:
    """Canonicalize a registry key / pack spec (D41)."""
    if not isinstance(name, str):
        return name
    if name.startswith("community/"):
        owner, repo, _ref = _parse_community_spec(name)
        if owner and repo:
            return f"community--{owner}--{repo}"
    if name in ALIASES:
        name = ALIASES[name]
    seen: set[str] = set()
    while name in PACK_RENAMES and name not in seen:
        seen.add(name)
        name = PACK_RENAMES[name]
    return name


def _union_struct_lists(a, b) -> list:
    out: list = []
    seen: set[str] = set()
    for item in (a or []) + (b or []):
        key = json.dumps(item, sort_keys=True, default=str)
        if key in seen:
            continue
        seen.add(key)
        out.append(item)
    return out


def _merge_registry_entries(a: dict, b: dict) -> dict:
    """Merge two entries for the same canonical pack (D41/B6).

    Field presence is preserved: an optional field is emitted only when at least
    one source entry has it (so two legacy entries never acquire ``files: []``,
    which would disable legacy adoption). Ownership lists are the union; boolean
    provenance is OR'd; ``version`` is the highest by the installer's comparison;
    ``installed_at`` and other scalars follow the newest entry.
    """
    newer = a if str(a.get("installed_at", "")) >= str(b.get("installed_at", "")) else b
    older = b if newer is a else a
    merged = dict(newer)

    def has(field: str) -> bool:
        return field in a or field in b

    for field in _REGISTRY_PATH_LIST_FIELDS:
        if has(field):
            merged[field] = sorted(
                {
                    _norm_rel(item)
                    for item in (a.get(field) or []) + (b.get(field) or [])
                }
            )
        else:
            merged.pop(field, None)

    for field in ("plugins_added", "hooks_added", "legacy_nested_moved"):
        if has(field):
            merged[field] = _union_struct_lists(a.get(field), b.get(field))
        else:
            merged.pop(field, None)

    if has("config_keys_added"):
        journal: dict[str, dict] = {}
        for source in (older, newer):  # newer wins for a shared pointer
            for item in source.get("config_keys_added") or []:
                if isinstance(item, str):
                    item = {"ptr": item, "sha256": ""}
                if isinstance(item, dict) and isinstance(item.get("ptr"), str):
                    journal[item["ptr"]] = {
                        "ptr": item["ptr"],
                        "sha256": str(item.get("sha256") or ""),
                    }
        merged["config_keys_added"] = [journal[p] for p in sorted(journal)]
    else:
        merged.pop("config_keys_added", None)

    for flag in (
        "config_file_created",
        "hooks_file_created",
        "hooks_object_created",
    ):
        if has(flag):
            merged[flag] = bool(a.get(flag) or b.get(flag))
        else:
            merged.pop(flag, None)

    # X2: default_agent provenance across alias/canonical entries.
    claimants = [
        entry
        for entry in (a, b)
        if isinstance(entry.get("default_agent_set"), str)
        and entry.get("default_agent_set")
    ]
    if claimants:
        oldest = min(claimants, key=lambda entry: str(entry.get("installed_at", "")))
        newest = max(claimants, key=lambda entry: str(entry.get("installed_at", "")))
        merged["default_agent_set"] = newest["default_agent_set"]
        merged["default_agent_previous"] = oldest.get(
            "default_agent_previous",
            merged.get("default_agent_previous", _DEFAULT_AGENT_ABSENT),
        )
    else:
        # A non-string (legacy boolean) claim is never replayable.
        merged.pop("default_agent_set", None)
        merged.pop("default_agent_previous", None)

    if has("incomplete"):
        merged["incomplete"] = bool(a.get("incomplete") or b.get("incomplete"))
    else:
        merged.pop("incomplete", None)

    if has("version"):
        ver_a = parse_semver(str(a.get("version") or "0.0.0"))
        ver_b = parse_semver(str(b.get("version") or "0.0.0"))
        merged["version"] = str(
            (a.get("version") if ver_a >= ver_b else b.get("version")) or "0.0.0"
        )
    if has("installed_at"):
        merged["installed_at"] = newer.get("installed_at")
    return merged


def _canonicalize_registry(registry: dict) -> bool:
    """Rewrite alias-keyed entries to canonical keys, merging duplicates (D41)."""
    packs = registry.get("packs") if isinstance(registry, dict) else None
    if not isinstance(packs, dict):
        return False
    new_packs: dict = {}
    changed = False
    for name, entry in packs.items():
        if not isinstance(entry, dict):
            new_packs[name] = entry
            continue
        canonical = _canonical_pack_key(name)
        if canonical != name:
            changed = True
        if canonical in new_packs and isinstance(new_packs[canonical], dict):
            new_packs[canonical] = _merge_registry_entries(new_packs[canonical], entry)
            changed = True
        else:
            new_packs[canonical] = entry
    registry["packs"] = new_packs
    return changed


def _normalize_config_keys(registry: dict) -> None:
    """Coerce legacy string journal entries to the {ptr, sha256} shape (D50)."""
    packs = registry.get("packs") if isinstance(registry, dict) else None
    if not isinstance(packs, dict):
        return
    for entry in packs.values():
        if not isinstance(entry, dict):
            continue
        config_keys = entry.get("config_keys_added")
        if isinstance(config_keys, list):
            entry["config_keys_added"] = [
                {"ptr": item, "sha256": ""} if isinstance(item, str) else item
                for item in config_keys
            ]


def _validate_registry(registry: dict, reg_path: Path) -> None:
    """Validate registry shape; raise RegistryError on any malformation (D42)."""

    def bad(reason: str) -> RegistryError:
        return RegistryError(
            f"registry {reg_path} is unreadable: {reason}; fix or remove it manually"
        )

    if not isinstance(registry, dict):
        raise bad("top-level value is not an object")
    packs = registry.get("packs")
    if not isinstance(packs, dict):
        raise bad("'packs' is not an object")
    runtime = registry.get("opencode_runtime")
    if runtime is not None and runtime not in VALID_OPENCODE_RUNTIMES:
        raise bad("'opencode_runtime' must be 'v1' or 'v2'")
    for name, entry in packs.items():
        if not isinstance(name, str) or not isinstance(entry, dict):
            raise bad(f"pack entry {name!r} is not an object")
        for field in _REGISTRY_PATH_LIST_FIELDS:
            value = entry.get(field)
            if value is None:
                continue
            if not isinstance(value, list) or not all(isinstance(x, str) for x in value):
                raise bad(f"{field!r} of {name!r} is not a list of strings")
        for field in ("plugins_added", "hooks_added"):
            value = entry.get(field)
            if value is not None and not isinstance(value, list):
                raise bad(f"{field!r} of {name!r} is not a list")
        # D50/B3: every journaled config leaf is {"ptr": <JSON Pointer>,
        # "sha256": <hex>} so uninstall can verify the value is untouched.
        config_keys = entry.get("config_keys_added")
        if config_keys is not None:
            if not isinstance(config_keys, list):
                raise bad(f"'config_keys_added' of {name!r} is not a list")
            for item in config_keys:
                if (
                    not isinstance(item, dict)
                    or not isinstance(item.get("ptr"), str)
                    or not isinstance(item.get("sha256"), str)
                ):
                    raise bad(
                        f"'config_keys_added' of {name!r} must be a list of "
                        "{'ptr': str, 'sha256': str} objects"
                    )
        for field in (
            "config_file_created",
            "hooks_file_created",
            "hooks_object_created",
        ):
            value = entry.get(field)
            if value is not None and not isinstance(value, bool):
                raise bad(f"{field!r} of {name!r} is not a boolean")


# ---------------------------------------------------------------------------
# OpenCode runtime selection (v1 flat plugins vs v2 directory plugins)
# ---------------------------------------------------------------------------
ENV_OPENCODE_RUNTIME = "PETFiSH_OPENCODE_RUNTIME"
VALID_OPENCODE_RUNTIMES = ("v1", "v2")
RUNTIME_MIGRATION_FILENAME = ".petfish-runtime-migration.json"
V2_PLUGIN_DIR = "petfish-plugins"
# Default options for the legacy L1 channel's v2 plugins (v1 tuples are the
# single source of truth for manifest plugins; these have no manifest entry).
V2_L1_PLUGIN_OPTIONS: dict[str, dict] = {"system-prompt-rules": {"mode": "all"}}

_UNDETECTED = object()
_detected_runtime_cache: "object | str | None" = _UNDETECTED


def _reset_opencode_runtime_cache() -> None:
    """Test helper: forget the memoized ``opencode --version`` result."""
    global _detected_runtime_cache
    _detected_runtime_cache = _UNDETECTED


def detect_opencode_runtime() -> "str | None":
    """Return ``"v2"``/``"v1"`` from ``opencode --version`` or ``None``.

    A missing binary is silent; any other failure (non-zero exit, timeout,
    unparseable output, unsupported major version) prints exactly one warning
    line and returns ``None`` so the caller falls back to ``"v1"``.
    """
    global _detected_runtime_cache
    if _detected_runtime_cache is not _UNDETECTED:
        return _detected_runtime_cache  # type: ignore[return-value]
    result = _detect_opencode_runtime_uncached()
    _detected_runtime_cache = result
    return result


def _detect_opencode_runtime_uncached() -> "str | None":
    try:
        proc = subprocess.run(
            ["opencode", "--version"],
            capture_output=True,
            text=True,
            timeout=5,
        )
    except FileNotFoundError:
        return None
    except subprocess.TimeoutExpired:
        log_warn("'opencode --version' timed out; assuming OpenCode v1")
        return None
    except OSError as exc:
        log_warn(f"'opencode --version' failed ({exc}); assuming OpenCode v1")
        return None
    if proc.returncode != 0:
        log_warn(
            f"'opencode --version' exited {proc.returncode}; assuming OpenCode v1"
        )
        return None
    text = f"{proc.stdout or ''} {proc.stderr or ''}".strip()
    match = re.search(r"(\d+)\.(\d+)", text) or re.search(r"(\d+)", text)
    if not match:
        log_warn(
            f"cannot parse 'opencode --version' output ({text!r}); "
            "assuming OpenCode v1"
        )
        return None
    major = int(match.group(1))
    if major == 1:
        return "v1"
    if major == 2:
        return "v2"
    log_warn(
        f"unsupported OpenCode major version {major}; assuming OpenCode v1"
    )
    return None


def _explicit_opencode_runtime(flag_value) -> "str | None":
    """CLI flag (v1/v2) wins over ``PETFiSH_OPENCODE_RUNTIME`` (v1/v2)."""
    if isinstance(flag_value, str) and flag_value in VALID_OPENCODE_RUNTIMES:
        return flag_value
    env = os.environ.get(ENV_OPENCODE_RUNTIME, "").strip().lower()
    if env in VALID_OPENCODE_RUNTIMES:
        return env
    return None


def recorded_opencode_runtime(registry: dict) -> str:
    """The runtime recorded for an existing scope (a missing field means v1)."""
    value = (registry or {}).get("opencode_runtime")
    return value if value in VALID_OPENCODE_RUNTIMES else "v1"


def _suggest_migration_command(requested: str, use_global: bool = False) -> str:
    parts = ["install.py", "--upgrade"]
    if use_global:
        parts.append("--global")
    parts.extend(["--opencode-runtime", requested])
    return " ".join(parts)


def select_scope_runtime(
    flag_value,
    registry: dict,
    *,
    existing_scope: bool,
    detected=_UNDETECTED,
    hint_command: "str | None" = None,
) -> str:
    """Resolve the effective runtime for a scope (rules in plan §3.3)."""
    if detected is _UNDETECTED:
        detected = detect_opencode_runtime()
    explicit = _explicit_opencode_runtime(flag_value)
    if existing_scope:
        recorded = recorded_opencode_runtime(registry)
        if explicit and explicit != recorded:
            # The caller gates switching; return the requested runtime here.
            return explicit
        if flag_value in (None, "auto") and detected and detected != recorded:
            command = hint_command or _suggest_migration_command(detected)
            log_warn(
                f"this scope is installed for OpenCode {recorded}, but "
                f"{detected} was detected; to migrate run: {command}"
            )
        return recorded
    if explicit:
        if detected and explicit != detected:
            log_warn(
                f"--opencode-runtime {explicit} overrides detected "
                f"OpenCode {detected}"
            )
        return explicit
    return detected or "v1"


def _entry_runtime_plugin_paths(entry: dict) -> "list[str]":
    """Scope-relative ``plugin/...`` / ``petfish-plugins/...`` paths an entry owns."""
    out: list[str] = []
    for field in ("files", "plugins", "plugin_assets"):
        for rel in (entry or {}).get(field) or []:
            text = _plugin_target_of(rel) if field == "plugins" else rel
            if isinstance(text, str) and text:
                out.append(_opencode_global_rel(text))
    return out


def _entry_owns_runtime_plugin_paths(entry: dict) -> bool:
    for text in _entry_runtime_plugin_paths(entry):
        if text.startswith("plugin/") or text.startswith(V2_PLUGIN_DIR + "/"):
            return True
    return False


def _runtime_plugin_owning_packs(registry: dict) -> "list[str]":
    """Installed packs that own any path under ``plugin/``/``petfish-plugins/``."""
    names: list[str] = []
    for name, entry in ((registry or {}).get("packs") or {}).items():
        if isinstance(entry, dict) and _entry_owns_runtime_plugin_paths(entry):
            names.append(name)
    return sorted(names)


def _runtime_switch_findings(
    registry: dict,
    requested: str,
    pack_names: "list[str]",
    *,
    is_upgrade: bool,
    offline: bool,
    skill_filter,
    use_global: bool = False,
) -> "list[str]":
    """Blocking findings for a requested runtime switch (empty = allowed)."""
    recorded = recorded_opencode_runtime(registry)
    owning = _runtime_plugin_owning_packs(registry)
    command = _suggest_migration_command(requested, use_global)
    covered = {_canonical_pack_key(name) for name in pack_names}
    omitted = [name for name in owning if _canonical_pack_key(name) not in covered]
    switching_ok = is_upgrade and not offline and not skill_filter and not omitted
    if switching_ok:
        return []
    display = omitted
    if not is_upgrade and not display:
        display = list(owning)
    omitted_text = ", ".join(display)
    packs_note = f" (plugin-owning packs: {omitted_text})" if omitted_text else ""
    base = (
        f"refusing to switch OpenCode runtime {recorded} -> {requested}: "
        "a runtime switch is a scope-wide migration that must cover every "
        f"plugin-owning pack{packs_note}"
    )
    reasons: list[str] = []
    if not is_upgrade:
        reasons.append("run --upgrade to migrate")
    if offline:
        reasons.append("--offline cannot fetch the requested runtime files")
    if skill_filter:
        reasons.append("a --skill filtered run cannot migrate the scope")
    if omitted:
        reasons.append(f"the pack set omits plugin-owning pack(s): {omitted_text}")
    detail = f" ({'; '.join(reasons)})" if reasons else ""
    return [f"{base}{detail}. Run '{command}' to migrate all packs together"]


def _runtime_journal_path(scope_root: Path) -> Path:
    return Path(scope_root) / RUNTIME_MIGRATION_FILENAME


def read_runtime_migration_journal(scope_root: Path) -> "dict | None":
    """Read the durable migration journal, or ``None`` when absent."""
    path = _runtime_journal_path(scope_root)
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {"phase": "unreadable"}
    return data if isinstance(data, dict) else {"phase": "unreadable"}


def _write_runtime_journal(scope_root: Path, journal: dict) -> None:
    _atomic_write_json(_runtime_journal_path(scope_root), journal)


def _clear_runtime_journal(scope_root: Path, global_dirs: "list[Path] | None") -> None:
    path = _runtime_journal_path(scope_root)
    if path.is_file():
        _remove_path(path, scope_root=Path(scope_root), global_dirs=global_dirs or [])


def _runtime_config_findings(config_path: Path) -> "list[str]":
    """Require ``opencode.json`` to be strict JSON with plugin keys as lists."""
    config_path = Path(config_path)
    finding = _strict_json_object_finding(config_path, config_path.name)
    if finding:
        return finding
    if not config_path.is_file():
        return []
    try:
        data = json.loads(config_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return []
    findings: list[str] = []
    if isinstance(data, dict):
        for key in ("plugin", "plugins"):
            if key in data and not isinstance(data.get(key), list):
                findings.append(
                    f"{config_path.name}: {key!r} must be a JSON list, found "
                    f"{type(data.get(key)).__name__}"
                )
    return findings


def find_registry_path(target: Path, plat_dirs: dict) -> Path:
    """Determine the installed-packs.json path."""
    skills_dir = plat_dirs.get("skills_dir")
    if skills_dir:
        reg_dir = Path(skills_dir).parent if skills_dir else target / ".opencode"
        return reg_dir / "installed-packs.json"
    return target / ".opencode" / "installed-packs.json"


def _load_registry_data(reg_path: Path) -> dict:
    """Read + canonicalize + validate the registry (D42). Never writes."""
    if not reg_path.is_file():
        return {"packs": {}, "version": "2.0"}
    try:
        data = json.loads(reg_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        raise RegistryError(
            f"registry {reg_path} is unreadable: {exc}; fix or remove it manually"
        ) from exc
    if not isinstance(data, dict):
        raise RegistryError(
            f"registry {reg_path} is unreadable: top-level value is not an object; "
            "fix or remove it manually"
        )

    packs = data.get("packs")
    if packs is None:
        data["packs"] = {}
    elif isinstance(packs, list):
        # Normalize old array format to dict
        normalized = {}
        for p in packs:
            if isinstance(p, str):
                normalized[p] = {}
            elif isinstance(p, dict):
                name = p.get("name", "")
                if name:
                    normalized[name] = p
        data["packs"] = normalized
    elif not isinstance(packs, dict):
        raise RegistryError(
            f"registry {reg_path} is unreadable: 'packs' is not an object; "
            "fix or remove it manually"
        )

    data.setdefault("version", "2.0")
    _canonicalize_registry(data)
    _normalize_config_keys(data)
    _validate_registry(data, reg_path)
    return data


def _registry_json(data) -> str:
    """The exact on-disk serialization used by the atomic writer."""
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


class RegistryTxn:
    """D51: the one object that owns installed-packs.json state and writes.

    Every registry read goes through :meth:`load` (which never writes); every
    mutation (entry update, incomplete recovery) is staged on :attr:`data` and
    persisted by :meth:`commit`, which is atomic and skips the write when the
    serialized content is unchanged (B14).
    """

    def __init__(self, reg_path: Path | None, data: dict):
        self.reg_path = Path(reg_path) if reg_path is not None else None
        self.data = data

    @classmethod
    def load(cls, reg_path: Path) -> "RegistryTxn":
        return cls(Path(reg_path), _load_registry_data(Path(reg_path)))

    @property
    def packs(self) -> dict:
        packs = self.data.get("packs")
        if not isinstance(packs, dict):
            packs = {}
            self.data["packs"] = packs
        return packs

    def entry(self, pack_name: str) -> dict | None:
        """Previous-entry seed for ``pack_name`` (canonical lookup)."""
        entry = self.packs.get(_canonical_pack_key(pack_name))
        return entry if isinstance(entry, dict) else None

    def set_entry(self, pack_name: str, entry: dict) -> None:
        self.packs[_canonical_pack_key(pack_name)] = entry

    def remove_entry(self, pack_name: str):
        return self.packs.pop(_canonical_pack_key(pack_name), None)

    def update(
        self,
        pack_name: str,
        manifest: dict,
        installed_skills: list[str],
        installed_commands: list[str],
        installed_agents: list[str],
        **fields,
    ) -> dict:
        entry = _build_registry_entry(
            manifest,
            installed_skills,
            installed_commands,
            installed_agents,
            **fields,
        )
        entry = _preserve_installed_at(self.entry(pack_name), entry)
        self.set_entry(pack_name, entry)
        return entry

    def mark_incomplete(self, pack_name: str, ctx, manifest: dict) -> dict:
        """B4: merge the current writes into the previous entry (superset-safe)."""
        canonical = _canonical_pack_key(pack_name)
        prev = self.packs.get(canonical)
        if isinstance(prev, dict):
            entry = dict(prev)
        else:
            entry = {
                "version": manifest.get("version", "0.0.0"),
                "skills": [],
                "commands": [],
                "agents": [],
                "plugins": [],
                "description": manifest.get("description", ""),
            }

        def union(field: str, values) -> None:
            entry[field] = sorted(
                set((entry.get(field) or []) + [_norm_rel(v) for v in values if v])
            )

        union("files", ctx.files)
        union("mcp_servers_added", ctx.mcp_servers_added)
        union("mcp_servers_overwritten", ctx.mcp_servers_overwritten)
        union("config_containers_created", ctx.config_containers_created)
        union("hooks_containers_created", ctx.hooks_containers_created)
        union("preexisting_identical", ctx.preexisting_identical)
        entry["plugins_added"] = _union_struct_lists(
            entry.get("plugins_added"), ctx.plugins_added
        )
        entry["hooks_added"] = _union_struct_lists(
            entry.get("hooks_added"), ctx.hooks_added
        )
        journal: dict[str, dict] = {}
        for item in entry.get("config_keys_added") or []:
            if isinstance(item, str):
                item = {"ptr": item, "sha256": ""}
            if isinstance(item, dict) and isinstance(item.get("ptr"), str):
                journal[item["ptr"]] = {
                    "ptr": item["ptr"],
                    "sha256": str(item.get("sha256") or ""),
                }
        for ptr, digest in ctx.config_keys_added.items():
            journal[ptr] = {"ptr": ptr, "sha256": digest}
        entry["config_keys_added"] = [journal[p] for p in sorted(journal)]
        entry["config_file_created"] = bool(
            entry.get("config_file_created")
        ) or bool(ctx.config_file_created)
        entry["hooks_file_created"] = bool(
            entry.get("hooks_file_created")
        ) or bool(ctx.hooks_file_created)
        entry["hooks_object_created"] = bool(
            entry.get("hooks_object_created")
        ) or bool(ctx.hooks_object_created)
        if (
            ctx.default_agent_previous is not None
            and "default_agent_previous" not in entry
        ):
            entry["default_agent_previous"] = ctx.default_agent_previous
        if ctx.default_agent_set:
            entry["default_agent_set"] = ctx.default_agent_set
        if ctx.legacy_nested_moved:
            entry["legacy_nested_moved"] = _union_struct_lists(
                entry.get("legacy_nested_moved"), ctx.legacy_nested_moved
            )
        entry["incomplete"] = True
        self.packs[canonical] = entry
        return entry

    def commit(self) -> bool:
        """Canonicalize, validate and atomically write only when changed."""
        if self.reg_path is None:
            return False
        self.reg_path.parent.mkdir(parents=True, exist_ok=True)
        _canonicalize_registry(self.data)
        _normalize_config_keys(self.data)
        _validate_registry(self.data, self.reg_path)
        text = _registry_json(self.data)
        if self.reg_path.is_file():
            try:
                if self.reg_path.read_text(encoding="utf-8") == text:
                    return False
            except OSError:
                pass
        _atomic_write_json(self.reg_path, self.data)
        return True


def load_registry(reg_path: Path) -> dict:
    """Load, canonicalize and validate the registry file (D42 fail-closed)."""
    return _load_registry_data(Path(reg_path))


def save_registry(reg_path: Path, registry: dict) -> bool:
    """Validate, canonicalize and atomically save the registry (D41/D42/B14)."""
    return RegistryTxn(reg_path, registry).commit()


def _config_keys_registry(value) -> "list[dict[str, str]]":
    """Serialize the config-leaf journal to the registry shape (D50/B3)."""
    if isinstance(value, dict):
        return [
            {"ptr": ptr, "sha256": digest} for ptr, digest in sorted(value.items())
        ]
    out: list[dict[str, str]] = []
    for item in value or []:
        if isinstance(item, dict) and isinstance(item.get("ptr"), str):
            out.append(
                {"ptr": item["ptr"], "sha256": str(item.get("sha256") or "")}
            )
        elif isinstance(item, str):
            out.append({"ptr": item, "sha256": ""})
    return sorted(out, key=lambda d: d["ptr"])


_FISH_TRAIL_HOOKS = {
    "UserPromptSubmit": "bash .claude/hooks/fish-trail-gateway.sh",
    "PreCompact": "bash .claude/hooks/fish-trail-precompact.sh",
    "PostCompact": "bash .claude/hooks/fish-trail-postcompact.sh",
}


def _plugin_target_of(item) -> str:
    """The target path of a plugin registration entry (string, tuple or dict)."""
    if isinstance(item, list) and item:
        return str(item[0])
    if isinstance(item, dict):
        for key in ("package", "path", "source"):
            value = item.get(key)
            if isinstance(value, str) and value:
                return value
        return ""
    return str(item)


def _plugin_claim_key(target) -> str:
    """W3: canonical comparison key for a plugin target across scopes."""
    text = _norm_rel(str(target))
    if text.startswith(".opencode/"):
        text = text[len(".opencode/"):]
    return text


def _hook_identity(record) -> str:
    if isinstance(record, dict):
        event = record.get("event")
        command = record.get("command")
        if event and command:
            return f"{event}|{command}"
    if isinstance(record, str) and "|" in record:
        return record
    return ""


def _scope_added_server_names(registry: dict, exclude) -> set[str]:
    excluded = {_canonical_pack_key(name) for name in (exclude or set())}
    names: set[str] = set()
    for name, other in (registry.get("packs") or {}).items():
        if _canonical_pack_key(name) in excluded or not isinstance(other, dict):
            continue
        names.update(other.get("mcp_servers_added") or [])
    return names


def _scope_added_plugin_keys(registry: dict, exclude) -> set[str]:
    excluded = {_canonical_pack_key(name) for name in (exclude or set())}
    keys: set[str] = set()
    for name, other in (registry.get("packs") or {}).items():
        if _canonical_pack_key(name) in excluded or not isinstance(other, dict):
            continue
        for item in other.get("plugins_added") or []:
            target = _plugin_target_of(item)
            if target:
                keys.add(_plugin_claim_key(target))
    return keys


def _scope_added_hook_ids(registry: dict, exclude) -> set[str]:
    excluded = {_canonical_pack_key(name) for name in (exclude or set())}
    ids: set[str] = set()
    for name, other in (registry.get("packs") or {}).items():
        if _canonical_pack_key(name) in excluded or not isinstance(other, dict):
            continue
        for rec in other.get("hooks_added") or []:
            ident = _hook_identity(rec)
            if ident:
                ids.add(ident)
    return ids


def _remove_mcp_servers_from_config(config_file, servers, ctx) -> int:
    """W3: remove named servers from the config through the config layer."""
    config_file = Path(config_file)
    if not servers or not config_file.is_file():
        return 0
    try:
        data = json.loads(config_file.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return 0
    mcp = data.get("mcp") if isinstance(data, dict) else None
    if not isinstance(mcp, dict):
        return 0
    removed = 0
    for server in servers:
        if server in mcp:
            del mcp[server]
            removed += 1
    if removed:
        _write_config(config_file, data, ctx)
    return removed


def _config_claims_for_pack(pack_dir, manifest, hooks_added=None) -> dict:
    """W3: what config registrations a pack SHIPS or USES (not just added)."""
    servers: set = set()
    plugins: set = set()
    hooks: set = set()
    if pack_dir is not None:
        pd = Path(pack_dir)
        example = pd / "opencode.example.json"
        if example.is_file():
            try:
                ex = json.loads(example.read_text(encoding="utf-8"))
                mcp = ex.get("mcp") if isinstance(ex, dict) else None
                if isinstance(mcp, dict):
                    servers.update(str(k) for k in mcp)
            except (json.JSONDecodeError, OSError, ValueError):
                pass
        src_mcp = pd / ".opencode" / "mcp"
        if src_mcp.is_dir():
            for child in src_mcp.iterdir():
                if child.is_dir() and not _should_skip_copy(child):
                    servers.add(child.name)
        if (pd / ".claude" / "hooks").is_dir():
            hooks.update(f"{ev}|{cmd}" for ev, cmd in _FISH_TRAIL_HOOKS.items())
    for entry in (manifest or {}).get("plugins") or []:
        try:
            _src, target, _opts = _normalize_plugin_entry(entry)
            plugins.add(_norm_rel(target))
        except ValueError:
            continue
    for rec in hooks_added or []:
        if isinstance(rec, dict) and rec.get("event") and rec.get("command"):
            hooks.add(f"{rec['event']}|{rec['command']}")
    return {
        "mcp_servers": sorted(servers),
        "plugins": sorted(plugins),
        "hooks": sorted(hooks),
    }


def _scope_config_claims(registry: dict, pack_name: str, exclude) -> "tuple[dict, bool]":
    """W3: union of the remaining packs' config claims (derived if legacy).

    Returns (claims, unknown). ``unknown`` is True when some remaining pack has no
    recorded claims and its source is unavailable; callers then keep registrations
    with a notice rather than risk removing one still in use.
    """
    claims = {"mcp_servers": set(), "plugins": set(), "hooks": set()}
    unknown = False
    pack_key = _canonical_pack_key(pack_name)
    for name, other in (registry.get("packs") or {}).items():
        if (
            name == pack_name
            or _canonical_pack_key(name) == pack_key
            or name in (exclude or set())
            or not isinstance(other, dict)
        ):
            continue
        cc = other.get("config_claims")
        have_source = False
        if isinstance(cc, dict):
            for key in claims:
                claims[key].update(cc.get(key) or [])
            have_source = True
        else:
            pack_dir = manifest = None
            try:
                pack_dir = find_pack_dir_enhanced(name, offline=True)
            except Exception:
                pack_dir = None
            if pack_dir is not None:
                try:
                    manifest = load_manifest(pack_dir)
                except Exception:
                    manifest = None
            if pack_dir is not None and manifest is not None:
                derived = _config_claims_for_pack(pack_dir, manifest)
                for key in claims:
                    claims[key].update(derived[key])
                have_source = True
        # "Added"/"overwritten" are always claims, regardless of config_claims.
        claims["mcp_servers"].update(other.get("mcp_servers_added") or [])
        claims["mcp_servers"].update(other.get("mcp_servers_overwritten") or [])
        for item in other.get("plugins_added") or []:
            target = _plugin_target_of(item)
            if target:
                claims["plugins"].add(target)
        for rec in other.get("hooks_added") or []:
            ident = _hook_identity(rec)
            if ident:
                claims["hooks"].add(ident)
        if not have_source:
            unknown = True
    return claims, unknown


def _build_registry_entry(
    manifest: dict,
    installed_skills: list[str],
    installed_commands: list[str],
    installed_agents: list[str],
    installed_plugins: "list[str] | None" = None,
    installed_plugin_assets: "list[str] | None" = None,
    installed_agent_paths: "list[str] | None" = None,
    installed_files: "list[str] | None" = None,
    mcp_servers_added: "list[str] | None" = None,
    plugins_added: "list | None" = None,
    hooks_added: "list | None" = None,
    config_claims: "dict | None" = None,
    mcp_servers_overwritten: "list[str] | None" = None,
    config_keys_added: "dict[str, str] | list | None" = None,
    config_containers_created: "list[str] | None" = None,
    config_file_created: bool = False,
    hooks_file_created: bool = False,
    hooks_object_created: bool = False,
    hooks_containers_created: "list[str] | None" = None,
    preexisting_identical: "list[str] | None" = None,
    incomplete: bool = False,
    default_agent_previous: "str | None" = None,
    default_agent_set: "str | None" = None,
    legacy_nested_moved: "list | None" = None,
) -> dict:
    """Build a fresh registry entry (D8/D31/D50). Shared by update + recovery."""
    now = datetime.now(timezone.utc).isoformat()
    plugins = installed_plugins or []
    entry = {
        "installed_at": now,
        "version": manifest.get("version", "0.0.0"),
        "skills": installed_skills,
        "commands": installed_commands,
        "agents": installed_agents,
        "plugins": plugins,
        "plugin_assets": list(installed_plugin_assets or []),
        "agent_paths": list(installed_agent_paths or []),
        "files": sorted({_norm_rel(f) for f in (installed_files or []) if f}),
        "mcp_servers_added": sorted(set(mcp_servers_added or [])),
        "mcp_servers_overwritten": sorted(set(mcp_servers_overwritten or [])),
        "plugins_added": list(plugins_added or []),
        "hooks_added": list(hooks_added or []),
        "config_claims": {
            "mcp_servers": sorted(set((config_claims or {}).get("mcp_servers") or [])),
            "plugins": sorted(set((config_claims or {}).get("plugins") or [])),
            "hooks": sorted(set((config_claims or {}).get("hooks") or [])),
        },
        "config_keys_added": _config_keys_registry(config_keys_added),
        "config_containers_created": sorted(set(config_containers_created or [])),
        "config_file_created": bool(config_file_created),
        "hooks_file_created": bool(hooks_file_created),
        "hooks_object_created": bool(hooks_object_created),
        "hooks_containers_created": sorted(set(hooks_containers_created or [])),
        "preexisting_identical": sorted(
            {_norm_rel(f) for f in (preexisting_identical or []) if f}
        ),
        "skill_count": manifest.get("skill_count", len(installed_skills)),
        "command_count": manifest.get("command_count", len(installed_commands)),
        "agent_count": manifest.get("agent_count", len(installed_agents)),
        "plugin_count": manifest.get("plugin_count", len(plugins)),
        "description": manifest.get("description", ""),
    }
    if incomplete:
        entry["incomplete"] = True
    if default_agent_previous is not None:
        entry["default_agent_previous"] = default_agent_previous
    if default_agent_set:
        entry["default_agent_set"] = default_agent_set
    if legacy_nested_moved:
        entry["legacy_nested_moved"] = list(legacy_nested_moved)
    return entry


def _preserve_installed_at(old, new: dict) -> dict:
    """B14: keep ``installed_at`` when the entry content is otherwise identical."""
    if not isinstance(old, dict) or "installed_at" not in old:
        return new
    old_without = {k: v for k, v in old.items() if k != "installed_at"}
    new_without = {k: v for k, v in new.items() if k != "installed_at"}
    if old_without == new_without:
        new = dict(new)
        new["installed_at"] = old["installed_at"]
    return new


def update_registry(
    registry: dict,
    pack_name: str,
    manifest: dict,
    installed_skills: list[str],
    installed_commands: list[str],
    installed_agents: list[str],
    installed_plugins: "list[str] | None" = None,
    installed_plugin_assets: "list[str] | None" = None,
    installed_agent_paths: "list[str] | None" = None,
    installed_files: "list[str] | None" = None,
    mcp_servers_added: "list[str] | None" = None,
    plugins_added: "list | None" = None,
    hooks_added: "list | None" = None,
    mcp_servers_overwritten: "list[str] | None" = None,
    config_keys_added: "dict[str, str] | list | None" = None,
    config_containers_created: "list[str] | None" = None,
    config_file_created: bool = False,
    hooks_file_created: bool = False,
    hooks_object_created: bool = False,
    hooks_containers_created: "list[str] | None" = None,
    preexisting_identical: "list[str] | None" = None,
    incomplete: bool = False,
    default_agent_previous: "str | None" = None,
    default_agent_set: "str | None" = None,
    legacy_nested_moved: "list | None" = None,
):
    """Update registry entry for a pack (D8/D51; installed_at preserved if unchanged).

    Delegates to the single registry transaction object. ``files`` is the sorted,
    de-duplicated list of every path the installer wrote or adopted for the pack;
    ``mcp_servers_added``/``plugins_added`` record config edits so uninstall can
    revert only what was added.
    """
    RegistryTxn(None, registry).update(
        pack_name,
        manifest,
        installed_skills,
        installed_commands,
        installed_agents,
        installed_plugins=installed_plugins,
        installed_plugin_assets=installed_plugin_assets,
        installed_agent_paths=installed_agent_paths,
        installed_files=installed_files,
        mcp_servers_added=mcp_servers_added,
        plugins_added=plugins_added,
        hooks_added=hooks_added,
        mcp_servers_overwritten=mcp_servers_overwritten,
        config_keys_added=config_keys_added,
        config_containers_created=config_containers_created,
        config_file_created=config_file_created,
        hooks_file_created=hooks_file_created,
        hooks_object_created=hooks_object_created,
        hooks_containers_created=hooks_containers_created,
        preexisting_identical=preexisting_identical,
        incomplete=incomplete,
        default_agent_previous=default_agent_previous,
        default_agent_set=default_agent_set,
        legacy_nested_moved=legacy_nested_moved,
    )


def _http_get_json(url: str, timeout: float = 10.0):
    """Best-effort JSON GET; returns None on any failure."""
    try:
        req = Request(url, headers={"User-Agent": "petfish-installer/1.0"})
        with urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception:
        return None


def _generate_skill_index(
    skills_dir: Path,
    target: Path,
    registry: dict | None = None,
    index_root: Path | None = None,
):
    """Generate the skill-index.json from installed SKILL.md files.

    Used by companion-gateway.ts for programmatic Skill Sense. Emits:
    - skills[] (name/description/path + pack attribution from registry)
    - domains map (from catalog_query TRIGGERS — single source; catalog_query
      ships with the fish-brain skill in installed projects, best-effort)

    Unit 2a: in global scope pass ``index_root`` (the OpenCode global config
    root); the index and its relative skill paths then live there instead of
    inside the current working directory.
    - available_packs (best-effort market fetch, silent offline)
    """
    import importlib.util

    if index_root is not None:
        rel_base = Path(index_root)
        index_path = rel_base / "skill-index.json"
    else:
        rel_base = Path(target)
        index_path = rel_base / ".opencode" / "skill-index.json"

    index = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "skill_count": 0,
        "skills": [],
    }

    # pack attribution: skill name -> pack name from the in-memory registry
    attribution: dict[str, str] = {}
    for pack_name, entry in ((registry or {}).get("packs") or {}).items():
        if isinstance(entry, dict):
            for s in entry.get("skills") or []:
                if isinstance(s, str) and s:
                    attribution[s] = pack_name

    for skill_dir in sorted(skills_dir.iterdir()):
        if not skill_dir.is_dir():
            continue
        skill_md = skill_dir / "SKILL.md"
        if not skill_md.is_file():
            continue
        content = skill_md.read_text(encoding="utf-8")
        # Parse simple frontmatter
        fm: dict = {}
        fm_match = re.match(r"^---\s*\n(.*?)\n---", content, re.DOTALL)
        if fm_match:
            for line in fm_match.group(1).split("\n"):
                if ":" in line:
                    k, _, v = line.partition(":")
                    fm[k.strip()] = v.strip().strip("\"'")
        name = fm.get("name", skill_dir.name)
        desc = fm.get("description", "")
        if not name:
            continue
        entry_out = {
            "name": name,
            "description": desc,
            "path": (
                skill_dir.relative_to(rel_base).as_posix()
                if rel_base in skill_dir.parents or skill_dir == rel_base
                else str(skill_dir)
            ),
        }
        if name in attribution:
            entry_out["pack"] = attribution[name]
        index["skills"].append(entry_out)
    index["skill_count"] = len(index["skills"])

    # domains map from catalog_query (shipped in fish-brain skill)
    domains: dict = {}
    catalog_path = skills_dir / "fish-brain" / "scripts" / "catalog_query.py"
    try:
        if catalog_path.is_file():
            spec = importlib.util.spec_from_file_location("petfish_catalog_query", catalog_path)
            if spec and spec.loader:
                mod = importlib.util.module_from_spec(spec)
                # Importing a module that lives under the install target must not
                # leave a __pycache__/*.pyc artifact behind in the user workspace.
                prev_write_bytecode = sys.dont_write_bytecode
                sys.dont_write_bytecode = True
                try:
                    spec.loader.exec_module(mod)
                finally:
                    sys.dont_write_bytecode = prev_write_bytecode
                alias_map = getattr(mod, "ALIAS_MAP", {}) or {}
                for alias, keywords in (getattr(mod, "TRIGGERS", {}) or {}).items():
                    domains[alias] = {
                        "keywords": list(keywords),
                        "pack": alias_map.get(alias, alias),
                    }
    except Exception:
        pass
    if domains:
        index["domains"] = domains

    # available_packs: best-effort market fetch (silent offline)
    market_packs: list = []
    try:
        market_index = _http_get_json(
            "https://raw.githubusercontent.com/kylecui/petfish-market/main/index.json", timeout=5
        )
        if isinstance(market_index, dict):
            for p in market_index.get("packs", []) or []:
                if isinstance(p, dict):
                    market_packs.append(
                        {
                            "name": p.get("name", ""),
                            "alias": (p.get("alias") or [None])[0],
                            "description": p.get("description", ""),
                            "version": p.get("version", ""),
                            "skill_count": p.get("skill_count", 0),
                            "source": "market",
                        }
                    )
    except Exception:
        pass
    if market_packs:
        index["available_packs"] = {"market": market_packs, "community": []}

    # B14: never rewrite (or bump the mtime of) a generated file whose content
    # would be identical. ``generated_at`` is ignored in the comparison.
    new_body = {k: v for k, v in index.items() if k != "generated_at"}
    if index_path.is_file():
        try:
            existing = json.loads(index_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            existing = None
        if isinstance(existing, dict):
            old_body = {k: v for k, v in existing.items() if k != "generated_at"}
            if old_body == new_body:
                log(
                    f"    = skill-index.json unchanged "
                    f"({index['skill_count']} skills, {len(domains)} domains)"
                )
                return
    _atomic_write_json(index_path, index)
    log_success(f"skill-index.json ({index['skill_count']} skills, {len(domains)} domains)")


# ---------------------------------------------------------------------------
# File copy operations
# ---------------------------------------------------------------------------
# Directory names that must never be copied from a pack payload into a user
# workspace: developer build artifacts and tool caches that leak from a cloned
# development tree but have nothing to do with a shipped pack.
COPY_IGNORE_DIRS = frozenset(
    {"__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache"}
)
# Compiled bytecode suffixes that must never be copied.
COPY_IGNORE_SUFFIXES = (".pyc", ".pyo")


def _should_skip_copy(path: Path) -> bool:
    """Return True for development junk that must not reach a user workspace.

    Skips the cache directories in ``COPY_IGNORE_DIRS``, any ``.pyc``/``.pyo``
    file, and the ``.petfish/cache`` directory wherever it occurs (all other
    ``.petfish`` content is still copied). ``path`` may be absolute or relative;
    only its components are inspected, so detection works even when ``.petfish``
    is itself the root of the tree being copied.
    """
    parts = Path(path).parts
    if any(part in COPY_IGNORE_DIRS for part in parts):
        return True
    if Path(path).suffix.lower() in COPY_IGNORE_SUFFIXES:
        return True
    for idx in range(len(parts) - 1):
        if parts[idx] == ".petfish" and parts[idx + 1] == "cache":
            return True
    return False


def _copy_ignore(directory, names):
    """``shutil.copytree`` ignore callback: drop developer junk from a copy."""
    directory = Path(directory)
    return {name for name in names if _should_skip_copy(directory / name)}


def copy_skill(src_dir: Path, dest_dir: Path, force: bool) -> bool:
    """Copy a single skill directory. Returns True if copied."""
    if dest_dir.exists() and not force:
        return False
    if not src_dir.is_dir():
        return False
    return _install_tree(
        src_dir,
        dest_dir,
        Path(dest_dir).name,
        required=False,
        ctx=_legacy_ctx(Path(dest_dir).parent, force=force),
    )


def copy_file_no_clobber(src_file: Path, dest_file: Path, force: bool) -> bool:
    """Copy a single file to an explicit destination. Returns True if copied.

    No-clobber semantics: when the destination exists and ``force`` is False the
    copy is skipped. Routes through the D47 write primitive.
    """
    src_file = Path(src_file)
    dest_file = Path(dest_file)
    if not src_file.is_file():
        return False
    if dest_file.exists() and not force:
        return False
    decision = _install_file(
        src_file,
        dest_file,
        dest_file.name,
        required=False,
        ctx=_legacy_ctx(dest_file.parent, force=force),
    )
    return decision in {"write", "overwrite", "force", "identical"}


def copy_command(src_file: Path, dest_dir: Path, force: bool) -> bool:
    """Copy a single command file. Returns True if copied.

    Thin wrapper over ``copy_file_no_clobber``; kept for existing callers/tests.
    """
    return copy_file_no_clobber(src_file, Path(dest_dir) / Path(src_file).name, force)


def _path_rel_to_target(path: Path, target: Path) -> str:
    """Return *path* relative to *target* with forward slashes.

    Falls back to an absolute POSIX path when the path lives outside target
    (e.g. a global install); project installs always stay inside target.
    """
    path = Path(path)
    try:
        return path.relative_to(target).as_posix()
    except ValueError:
        return path.as_posix()


# ---------------------------------------------------------------------------
# Unit 1b: ownership + one uniform collision policy
# ---------------------------------------------------------------------------
def _norm_rel(rel: str) -> str:
    """Normalize a scope-relative path to POSIX form with no leading ``./``."""
    rel = str(rel).replace("\\", "/")
    while rel.startswith("./"):
        rel = rel[2:]
    return rel.strip("/")


def _is_unsafe_rel(rel: str) -> bool:
    """True for ``..``, absolute, drive-qualified or UNC paths (D38)."""
    text = str(rel).replace("\\", "/")
    if text.startswith("/") or text.startswith("//"):
        return True
    if re.match(r"^[A-Za-z]:", text):
        return True
    return any(part == ".." for part in text.split("/"))


def _is_absolute_path_text(rel: str) -> bool:
    """True when *rel* is an absolute path (POSIX root, drive, or UNC)."""
    text = str(rel).replace("\\", "/")
    if text.startswith("//") or text.startswith("/"):
        return True
    return re.match(r"^[A-Za-z]:", text) is not None


def _resolve_registry_path(rel: str, scope_root: Path) -> Path:
    """Resolve a registry entry to a filesystem path, keeping absolute paths.

    Global scope may record absolute destinations (e.g. ``/home/u/.config/...``
    on POSIX). Those must be used as-is; only genuinely relative entries are
    joined to the scope root. ``_norm_rel`` must never be used for path
    construction here: it strips the leading separator, which on POSIX produced
    ``<scope>/home/u/...``.
    """
    text = str(rel)
    if _is_absolute_path_text(text):
        return Path(text)
    return Path(scope_root) / _norm_rel(text)


class ClaimSet:
    """Z2/W1: the single cross-pack claim predicate (ancestor-prefix semantics).

    A path is claimed by another pack when that pack's recorded ownership
    (``files``, ``agent_paths``, ``plugins``, ``plugin_assets``) contains the path
    itself or one of its ancestors. Absolute entries are matched as absolute
    strings (so a platform global root outside the registry scope root still
    protects its descendants) and, when under the scope root, as scope-relative
    paths. Comparison is case-insensitive on Windows and exact on POSIX.
    """

    _FIELDS = ("files", "agent_paths", "plugins", "plugin_assets")

    def __init__(
        self,
        rels=None,
        scope_root: Path | None = None,
        case_insensitive: bool | None = None,
    ):
        self._ci = (os.name == "nt") if case_insensitive is None else bool(case_insensitive)
        self._rels: set[str] = set()
        self._abs: set[str] = set()
        pf_scope = Path(scope_root) if scope_root is not None else None
        for rel in rels or ():
            if not isinstance(rel, str) or not rel:
                continue
            if _is_absolute_path_text(rel):
                path = Path(rel)
                self._abs.add(_claim_key(path.as_posix(), self._ci))
                if pf_scope is not None:
                    try:
                        self._rels.add(
                            _claim_key(
                                path.relative_to(pf_scope).as_posix(), self._ci
                            )
                        )
                    except ValueError:
                        pass
            else:
                self._rels.add(_claim_key(_norm_rel(rel), self._ci))

    @staticmethod
    def _prefix_match(norm_key: str, bucket: set[str]) -> bool:
        parts = norm_key.split("/")
        for idx in range(1, len(parts) + 1):
            if "/".join(parts[:idx]) in bucket:
                return True
        return False

    def claims_rel(self, rel: str) -> bool:
        text = str(rel)
        if _is_absolute_path_text(text):
            if self._prefix_match(_claim_key(text, self._ci), self._abs):
                return True
        return self._prefix_match(
            _claim_key(_norm_rel(text), self._ci), self._rels
        )

    def claims_path(self, path: Path, scope_root: Path) -> bool:
        p = Path(path)
        try:
            rel = p.relative_to(Path(scope_root)).as_posix()
        except ValueError:
            rel = None
        if rel is not None and self._prefix_match(
            _claim_key(_norm_rel(rel), self._ci), self._rels
        ):
            return True
        return self._prefix_match(_claim_key(p.as_posix(), self._ci), self._abs)


def _claim_key(text: str, case_insensitive: bool) -> str:
    """W1: a path comparison key (slash-normalized; folded on Windows)."""
    normalized = str(text).replace("\\", "/")
    return normalized.casefold() if case_insensitive else normalized


def _empty_or_schema_only(obj) -> bool:
    """S-a: an object holding only ``$schema`` counts as empty for deletion."""
    if not isinstance(obj, dict):
        return not obj
    return not obj or set(obj.keys()) <= {"$schema"}


def _configured_global_dirs(platforms_data: dict | None) -> list[Path]:
    """All configured global platform directories (D38 containment roots)."""
    dirs: list[Path] = []
    seen: set[str] = set()
    for plat in (platforms_data or {}).get("platforms", {}).values():
        global_cfg = plat.get("global") or {}
        for key in ("skills_dir", "commands_dir", "agents_dir"):
            value = global_cfg.get(key)
            if value:
                candidate = _expand_user_path(value)
                if str(candidate) not in seen:
                    seen.add(str(candidate))
                    dirs.append(candidate)
        for key in ("config_file", "instructions_file"):
            value = global_cfg.get(key)
            if value:
                candidate = _expand_user_path(value).parent
                if str(candidate) not in seen:
                    seen.add(str(candidate))
                    dirs.append(candidate)
    return dirs


def _classify_path(
    dest: Path,
    raw_rel: str | None,
    scope_root: Path,
    global_dirs: list[Path] | None,
) -> str:
    """X1: one lexical walk that classifies a destination.

    Returns ``"ok"``, ``"symlink_parent"`` (a non-final component is a symlink),
    ``"symlink_final"`` (the final component is a symlink) or ``"escape"``.
    ``os.path.islink`` is tested on the accumulated path BEFORE anything is
    resolved; the first missing component stops the walk (nothing below can be a
    link). Only when no component is a link is the resolved path compared with the
    allowed roots.
    """
    dest = Path(dest)
    if raw_rel is not None:
        text = str(raw_rel).replace("\\", "/")
        # A `..` component is always an escape. An absolute raw_rel is only a
        # label: global destinations legitimately produce absolute rels, so
        # containment is decided from `dest` below.
        if any(part == ".." for part in text.split("/")):
            return "escape"
    bases = [Path(scope_root)] + [Path(g) for g in (global_dirs or [])]
    base: Path | None = None
    rel: Path | None = None
    for candidate in bases:
        try:
            rel = dest.relative_to(candidate)
            base = candidate
            break
        except ValueError:
            continue
    if base is None:
        if raw_rel is None or _is_unsafe_rel(raw_rel):
            return "escape"
        base = Path(scope_root)
        rel = Path(_norm_rel(raw_rel))
    parts = [part for part in rel.parts if part not in ("", ".")]
    acc = base
    for index, part in enumerate(parts):
        acc = acc / part
        try:
            linked = os.path.islink(acc)
        except OSError:
            linked = False
        if linked:
            return "symlink_final" if index == len(parts) - 1 else "symlink_parent"
        try:
            if not os.path.lexists(acc):
                break
        except OSError:
            break
    try:
        resolved = dest.resolve()
    except OSError:
        resolved = dest.absolute()
    roots = [Path(scope_root).resolve()] + [
        Path(root).resolve() for root in (global_dirs or [])
    ]
    for root in roots:
        if resolved == root or root in resolved.parents:
            return "ok"
    return "escape"


def _validate_destination(
    dest: Path,
    raw_rel: str | None,
    scope_root: Path,
    global_dirs: list[Path],
) -> str | None:
    """Return an error when *dest* escapes, or a parent directory is a symlink.

    A final-component symlink is deliberately NOT an error here: removal callers
    unlink the link itself (D48), and install callers apply the --force/REQUIRED
    policy through :func:`_symlink_finding`. A symlinked parent is always refused.
    """
    outcome = _classify_path(dest, raw_rel, scope_root, global_dirs)
    label = _norm_rel(str(raw_rel)) if raw_rel is not None else Path(dest).name
    if outcome == "escape":
        return f"{label}: destination escapes the install scope"
    if outcome == "symlink_parent":
        return f"{label}: parent directory is a symlink; not followed"
    return None


def _symlink_finding(
    dest: Path,
    raw_rel: str | None,
    scope_root: Path,
    global_dirs: list[Path],
    required: bool,
    force: bool,
) -> str | None:
    """X1 pre-flight policy for the four :func:`_classify_path` outcomes.

    ``escape`` always blocks; ``symlink_parent`` blocks only when REQUIRED and is
    never followed even with --force; ``symlink_final`` blocks only when REQUIRED
    without --force (with --force the link is unlinked and the file written).
    """
    outcome = _classify_path(Path(dest), raw_rel, scope_root, global_dirs)
    label = _norm_rel(str(raw_rel)) if raw_rel is not None else Path(dest).name
    if outcome == "escape":
        return f"{label}: destination escapes the install scope"
    if outcome == "symlink_parent":
        return f"{label}: parent directory is a symlink; not followed" if required else None
    if outcome == "symlink_final":
        if required and not force:
            return f"{label}: symlink destination (use --force)"
        return None
    return None


def _containment_error(
    rel: str, scope_root: Path, global_dirs: list[Path] | None = None
) -> str | None:
    """Validate a registry-recorded path against the scope roots (D38).

    Absolute entries are honored as absolute (never stripped and re-joined). A
    final-component symlink is allowed here so the caller can unlink the link;
    an escaping path or a symlinked parent is refused.
    """
    scope_root = Path(scope_root)
    text = str(rel)
    dest = _resolve_registry_path(text, scope_root)
    raw = None if _is_absolute_path_text(text) else text
    outcome = _classify_path(dest, raw, scope_root, global_dirs or [])
    label = _norm_rel(text)
    if outcome == "escape":
        return f"{label}: destination escapes the install scope"
    if outcome == "symlink_parent":
        return f"{label}: parent directory is a symlink; not followed"
    return None


class OwnershipIndex:
    """Scope-wide ownership built from the union of recorded paths (D36).

    A path recorded for *any* pack entry in the same registry file counts as
    owned. Legacy entries recorded ``agent_paths`` / ``plugins`` /
    ``plugin_assets`` instead of ``files``; those count too so a legacy install
    is refreshed rather than skipped (finding 9).
    """

    _PATH_FIELDS = ("files", "agent_paths", "plugins", "plugin_assets")

    def __init__(self, registry: dict, pack_name: str):
        self.pack_name = pack_name
        self._owned: dict[str, set[str]] = {}
        for name, entry in ((registry or {}).get("packs") or {}).items():
            if not isinstance(entry, dict):
                continue
            for field in self._PATH_FIELDS:
                for rel in entry.get(field) or []:
                    if isinstance(rel, str) and rel:
                        self._owned.setdefault(_norm_rel(rel), set()).add(name)

    def add(self, rel: str) -> None:
        self._owned.setdefault(_norm_rel(rel), set()).add(self.pack_name)

    def is_owned(self, rel: str) -> bool:
        norm = _norm_rel(rel)
        if norm in self._owned:
            return True
        # A recorded directory path (e.g. a legacy dir-form agent recorded in
        # agent_paths) owns the files below it.
        parts = norm.split("/")
        for i in range(1, len(parts)):
            if "/".join(parts[:i]) in self._owned:
                return True
        return False

    def owned_under(self, rel_prefix: str) -> bool:
        prefix = _norm_rel(rel_prefix)
        if prefix in self._owned:
            return True
        pfx = prefix.rstrip("/") + "/"
        return any(path.startswith(pfx) for path in self._owned)


class CollisionContext:
    """Per-pack state for the collision policy and ownership recording."""
    def __init__(
        self,
        scope_root: Path,
        registry: dict,
        pack_name: str,
        force: bool = False,
        upgrade: bool = False,
        global_dirs: list[Path] | None = None,
    ):
        self.scope_root = Path(scope_root)
        self.registry = registry
        self.global_dirs = [Path(p) for p in (global_dirs or [])]
        self.pack_name = pack_name
        self.force = force
        self.upgrade = upgrade
        self.index = OwnershipIndex(registry, pack_name)
        self.files: set[str] = set()
        self.mcp_servers_added: set[str] = set()
        self.mcp_servers_overwritten: set[str] = set()
        self.plugins_added: list = []
        self.hooks_added: list = []
        self.shipped_plugin_targets: set[str] = set()
        # v2 migration: user-carried options keyed by plugin base name, overriding
        # the manifest default ("options carry-forward", plan §3.4).
        self.runtime_plugin_options: dict[str, dict] = {}
        # D31/D50 exact config journal: JSON Pointer -> SHA-256 of the written
        # leaf value (lists are leaves; a changed value is never removed).
        self.config_keys_added: dict[str, str] = {}
        self.config_containers_created: set[str] = set()
        self.config_file_created = False
        # B13: `.claude/settings.json` creation provenance, tracked separately
        # from the opencode.json journal so a pre-existing file survives.
        self.hooks_file_created = False
        self.hooks_object_created = False
        self.hooks_containers_created: set[str] = set()
        # B8: servers owned for refresh, scope-wide (added + overwritten).
        self.mcp_servers_owned_scope: set[str] = set()
        # D37 provenance: owned-but-preexisting-identical files (never deleted).
        self.preexisting_identical: set[str] = set()
        # F5: findings detected while building the plan (malformed entries).
        self.plan_findings: list[str] = []
        # D56/D54: previous default_agent (or the absent marker) and moved legacy
        # nested plugin copies.
        self.default_agent_previous: str | None = None
        # N1: the agent name this pack wrote (None = this pack does not claim it).
        self.default_agent_set: str | None = None
        self.legacy_nested_moved: list = []
        self.refreshed = 0
        self.installed = 0
        self.skipped = 0
        self.errors = 0
        self._config_backups_done: set[str] = set()

    def rel(self, path: Path) -> str:
        return _norm_rel(_path_rel_to_target(Path(path), self.scope_root))

    def record(self, path: Path) -> None:
        self.files.add(self.rel(path))


def _files_equal(a: Path, b: Path) -> bool:
    """True when two files exist and have identical bytes."""
    try:
        return Path(a).read_bytes() == Path(b).read_bytes()
    except OSError:
        return False


def _iter_tree_files(src_dir: Path):
    """Yield source files of a tree, excluding development junk."""
    src_dir = Path(src_dir)
    if not src_dir.is_dir():
        return
    for src in sorted(src_dir.rglob("*")):
        if src.is_file() and not _should_skip_copy(src):
            yield src


def _iter_plugin_asset_files(src_lib: Path, exclude_v2: bool = False):
    """Yield plugin ``lib/`` files, excluding junk, tests and optional v2."""
    src_lib = Path(src_lib)
    if not src_lib.is_dir():
        return
    for src in sorted(src_lib.rglob("*")):
        if not src.is_file():
            continue
        rel = src.relative_to(src_lib)
        if _should_skip_copy(src):
            continue
        if exclude_v2 and "v2" in rel.parts:
            continue
        if _is_plugin_test_file(src.name):
            continue
        yield src


def _decide_single(
    src_file: Path,
    dest_file: Path,
    rel: str,
    required: bool,
    ctx: CollisionContext,
    owned: bool | None = None,
) -> str:
    """Return the D5 decision for one file.

    One of ``write``, ``identical``, ``overwrite``, ``force``, ``skip_warn``,
    ``error``.
    """
    dest_file = Path(dest_file)
    if dest_file.is_symlink():
        # D38: never follow a symlink destination.
        return "force" if ctx.force else "skip_warn"
    if not dest_file.exists():
        return "write"
    is_owned = ctx.index.is_owned(rel) if owned is None else owned
    if _files_equal(Path(src_file), dest_file):
        return "identical"
    if is_owned:
        return "overwrite"
    if ctx.force:
        return "force"
    if required:
        return "error"
    return "skip_warn"


def _legacy_ctx(scope_root: Path, force: bool = False) -> CollisionContext:
    """Minimal context for legacy (no-ctx) copy helpers."""
    return CollisionContext(
        Path(scope_root), {"packs": {}, "version": "2.0"}, "_legacy", force=force
    )


def _install_file(
    src_file: Path,
    dest_file: Path,
    rel: str,
    required: bool,
    ctx: CollisionContext,
    *,
    other_in_owned_tree: bool = False,
) -> str:
    """D47: the only function that copies source content into a target.

    Returns the applied decision: ``write``/``overwrite``/``force``/
    ``identical``/``skip_warn``/``error``/``containment_error``/
    ``parent_symlink``.
    """
    dest_file = Path(dest_file)
    rel = _norm_rel(rel)
    # F3(a): the final component is checked lexically BEFORE any parent/target is
    # resolved. Under --force the link itself is unlinked; its target is untouched.
    outcome = _classify_path(dest_file, rel, ctx.scope_root, ctx.global_dirs)
    if outcome == "symlink_final":
        if not ctx.force:
            ctx.skipped += 1
            log_warn(f"{rel}: destination is a symlink; not followed (use --force)")
            return "skip_warn"
        if not _remove_path(
            dest_file, scope_root=ctx.scope_root, global_dirs=ctx.global_dirs
        ):
            ctx.errors += 1
            return "containment_error"
        outcome = _classify_path(dest_file, rel, ctx.scope_root, ctx.global_dirs)
    if outcome == "symlink_parent":
        ctx.skipped += 1
        log_warn(f"{rel}: parent directory is a symlink; not followed")
        return "parent_symlink"
    if outcome == "escape":
        log_error(f"{_norm_rel(rel)}: destination escapes the install scope")
        return "containment_error"
    required_flag = required and not other_in_owned_tree
    decision = _decide_single(src_file, dest_file, rel, required_flag, ctx)
    if decision in ("write", "overwrite", "force"):
        if dest_file.is_symlink():
            _remove_path(dest_file, scope_root=ctx.scope_root, global_dirs=ctx.global_dirs)
        dest_file.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_file, dest_file)
        ctx.record(dest_file)
        ctx.preexisting_identical.discard(rel)
        if decision == "write":
            ctx.installed += 1
        else:
            ctx.refreshed += 1
        if decision == "force":
            log_warn(f"{rel}: replaced unowned file (--force)")
        else:
            log_success(rel)
        return decision
    if decision == "identical":
        if not ctx.index.is_owned(rel) and _norm_rel(rel) not in ctx.files:
            ctx.preexisting_identical.add(rel)
        ctx.record(dest_file)
        return "identical"
    if decision == "error":
        ctx.errors += 1
        log_error(
            f"{rel}: unowned file differs from shipped REQUIRED asset (use --force)"
        )
        return "error"
    ctx.skipped += 1
    log_warn(f"{rel} already exists and differs; left untouched (use --force)")
    return "skip_warn"


def _install_single(
    src_file: Path,
    dest_file: Path,
    rel: str,
    required: bool,
    ctx: CollisionContext,
    *,
    other_in_owned_tree: bool = False,
) -> bool:
    """Boolean wrapper over :func:`_install_file` (present = True)."""
    decision = _install_file(
        src_file,
        dest_file,
        rel,
        required,
        ctx,
        other_in_owned_tree=other_in_owned_tree,
    )
    return decision in {"write", "overwrite", "force", "identical"}


def _decide_bytes(
    data: bytes,
    dest_file: Path,
    rel: str,
    required: bool,
    ctx: CollisionContext,
) -> str:
    """Return the D5 decision for content that is not copied from a source file."""
    dest_file = Path(dest_file)
    if dest_file.is_symlink():
        # D38: never follow a symlink destination.
        return "force" if ctx.force else "skip_warn"
    if not dest_file.exists():
        return "write"
    try:
        current = dest_file.read_bytes()
    except OSError:
        current = None
    if current == data:
        return "identical"
    if ctx.index.is_owned(rel):
        return "overwrite"
    if ctx.force:
        return "force"
    if required:
        return "error"
    return "skip_warn"


def _install_text(
    content: str,
    dest_file: Path,
    rel: str,
    ctx: CollisionContext,
    required: bool = False,
    *,
    merge_managed: bool = False,
    record: bool = True,
) -> str:
    """D47: the only function that writes generated content.

    ``merge_managed`` writes content whose collision decision was already made
    by the caller (AGENTS.md section merge); ``record`` controls ownership
    recording (shared instruction files are not owned).
    """
    data = content.encode("utf-8")
    dest_file = Path(dest_file)
    rel = _norm_rel(rel)
    # F3(a): the final component is checked lexically BEFORE any parent/target is
    # resolved. Under --force the link itself is unlinked; its target is untouched.
    outcome = _classify_path(dest_file, rel, ctx.scope_root, ctx.global_dirs)
    if outcome == "symlink_final":
        if not ctx.force:
            ctx.skipped += 1
            log_warn(f"{rel}: destination is a symlink; not followed (use --force)")
            return "skip_warn"
        if not _remove_path(
            dest_file, scope_root=ctx.scope_root, global_dirs=ctx.global_dirs
        ):
            ctx.errors += 1
            return "containment_error"
        outcome = _classify_path(dest_file, rel, ctx.scope_root, ctx.global_dirs)
    if outcome == "symlink_parent":
        ctx.skipped += 1
        log_warn(f"{rel}: parent directory is a symlink; not followed")
        return "parent_symlink"
    if outcome == "escape":
        log_error(f"{_norm_rel(rel)}: destination escapes the install scope")
        return "containment_error"
    decision = "write" if merge_managed else _decide_bytes(data, dest_file, rel, required, ctx)
    if decision in ("write", "overwrite", "force"):
        if dest_file.is_symlink():
            _remove_path(dest_file, scope_root=ctx.scope_root, global_dirs=ctx.global_dirs)
        dest_file.parent.mkdir(parents=True, exist_ok=True)
        dest_file.write_bytes(data)
        if record:
            ctx.record(dest_file)
        ctx.preexisting_identical.discard(rel)
        if not merge_managed:
            if decision == "write":
                ctx.installed += 1
            else:
                ctx.refreshed += 1
            if decision == "force":
                log_warn(f"{rel}: replaced unowned file (--force)")
            else:
                log_success(rel)
        return decision
    if decision == "identical":
        if not ctx.index.is_owned(rel) and _norm_rel(rel) not in ctx.files:
            ctx.preexisting_identical.add(rel)
        if record:
            ctx.record(dest_file)
        return "identical"
    if decision == "error":
        ctx.errors += 1
        log_error(
            f"{rel}: unowned file differs from shipped REQUIRED asset (use --force)"
        )
        return "error"
    ctx.skipped += 1
    log_warn(f"{rel} already exists and differs; left untouched (use --force)")
    return "skip_warn"


def _remove_path(
    path: Path,
    *,
    scope_root: Path,
    global_dirs: list[Path] | None = None,
    protected: set[Path] | None = None,
    claimed: ClaimSet | None = None,
    quiet: bool = False,
) -> bool:
    """D48: the only function that deletes a path.

    Containment is enforced; symlinks are unlinked as links; files are unlinked
    unless protected or claimed by another pack (ancestor-prefix, Z2); directories
    have their eligible files removed one by one and are removed only when empty.
    """
    path = Path(path)
    protected = {Path(p) for p in (protected or set())}
    # X1: classify before touching anything. A symlinked parent or an escaping
    # path is refused; a final-component symlink is unlinked as a link (D48),
    # never followed.
    outcome = _classify_path(path, None, Path(scope_root), global_dirs or [])
    if outcome in ("escape", "symlink_parent"):
        log_error(
            f"refusing to remove {path}: parent is a symlink or outside the allowed roots"
        )
        return False
    if path.is_symlink():
        path.unlink(missing_ok=True)
        if not quiet:
            log(f"    - {path}")
        return True
    if path.is_file():
        if path in protected or (
            claimed is not None and claimed.claims_path(path, scope_root)
        ):
            return False
        path.unlink(missing_ok=True)
        if not quiet:
            log(f"    - {path}")
        return True
    if path.is_dir():
        removed_any = False
        kept_any = False
        for child in sorted(path.rglob("*"), key=lambda p: len(p.parts), reverse=True):
            if child.is_dir() and not child.is_symlink():
                continue
            if child in protected or (
                claimed is not None and claimed.claims_path(child, scope_root)
            ):
                kept_any = True
                continue
            if _remove_path(
                child,
                scope_root=scope_root,
                global_dirs=global_dirs,
                protected=protected,
                claimed=claimed,
                quiet=quiet,
            ):
                removed_any = True
            else:
                kept_any = True
        try:
            path.rmdir()
            if not quiet:
                log(f"    - {path}")
            return True
        except OSError:
            if not quiet:
                log(f"    = {path} not empty; left in place")
            return removed_any and not kept_any
    return False


def _rename_path(
    src: Path,
    dest: Path,
    *,
    scope_root: Path,
    global_dirs: list[Path] | None = None,
) -> bool:
    """F9(b): the only rename primitive — contained, never overwrites a target."""
    src = Path(src)
    dest = Path(dest)
    for path in (src, dest):
        err = _validate_destination(path, None, Path(scope_root), global_dirs or [])
        if err:
            log_error(err)
            return False
        if path.is_symlink():
            log_warn(f"refusing to rename a symlink: {path}")
            return False
    if dest.exists() or dest.is_symlink():
        log_warn(f"refusing to overwrite existing target during rename: {dest}")
        return False
    dest.parent.mkdir(parents=True, exist_ok=True)
    src.rename(dest)
    return True


def _install_tree(
    src_dir: Path,
    dest_dir: Path,
    rel_prefix: str,
    required: bool,
    ctx: CollisionContext,
) -> bool:
    """Apply the tree collision policy (D6). Return True if the tree is present."""
    src_dir = Path(src_dir)
    dest_dir = Path(dest_dir)
    files = list(_iter_tree_files(src_dir))
    if not files:
        return False
    rel_prefix = _norm_rel(rel_prefix)

    outcome = _classify_path(dest_dir, rel_prefix, ctx.scope_root, ctx.global_dirs)
    if outcome == "symlink_final":
        # X1: a final-component symlink. Without --force it is skipped; under
        # --force the link itself is unlinked (never its target) and the tree is
        # written into a real directory.
        if not ctx.force:
            ctx.skipped += len(files)
            log_warn(f"{rel_prefix}/: destination is a symlink; not followed (use --force)")
            return False
        if not _remove_path(
            dest_dir, scope_root=ctx.scope_root, global_dirs=ctx.global_dirs
        ):
            ctx.errors += 1
            return False
        outcome = _classify_path(dest_dir, rel_prefix, ctx.scope_root, ctx.global_dirs)
    if outcome == "symlink_parent":
        # X1: a symlinked ancestor is never followed, even under --force.
        ctx.skipped += len(files)
        log_warn(f"{rel_prefix}/: parent directory is a symlink; not followed")
        return False
    if outcome == "escape":
        log_error(f"{rel_prefix}/: destination escapes the install scope")
        return False

    tree_owned = dest_dir.exists() and ctx.index.owned_under(rel_prefix)
    unowned_identical = False
    if dest_dir.exists() and not tree_owned:
        unowned_identical = all(
            (dest_dir / src.relative_to(src_dir)).is_file()
            and _files_equal(src, dest_dir / src.relative_to(src_dir))
            for src in files
        )
        if not unowned_identical and not ctx.force:
            if required:
                ctx.errors += 1
                log_error(
                    f"{rel_prefix}/: unowned tree differs from shipped REQUIRED asset (use --force)"
                )
                return False
            ctx.skipped += len(files)
            log_warn(
                f"{rel_prefix}/ already exists and differs; left untouched (use --force)"
            )
            return False

    any_present = False
    any_failure = False
    for src in files:
        rel = src.relative_to(src_dir)
        dst = dest_dir / rel
        file_rel = f"{rel_prefix}/{rel.as_posix()}"
        file_owned = ctx.index.is_owned(file_rel)
        other_in_owned_tree = (not file_owned) and (not required) and tree_owned
        decision = _install_file(
            src,
            dst,
            file_rel,
            required,
            ctx,
            other_in_owned_tree=other_in_owned_tree,
        )
        if decision in {"write", "overwrite", "force", "identical"}:
            any_present = True
        else:
            any_failure = True

    if unowned_identical:
        log(f"    = {rel_prefix}/ already present (identical)")
    elif not dest_dir.exists() and any_present:
        log_success(f"{rel_prefix}/")
    # F3(b): a REQUIRED tree fails if ANY of its files is a non-success decision.
    if required and any_failure:
        return False
    return any_present


def _preflight_single(src_file: Path, dest_file: Path, rel: str, required: bool, ctx: CollisionContext) -> list[str]:
    """Return blocking findings for one REQUIRED single-file destination."""
    dest_file = Path(dest_file)
    outcome = _classify_path(dest_file, rel, ctx.scope_root, ctx.global_dirs)
    if outcome == "symlink_final":
        if ctx.force:
            return []
        if required:
            return [f"{_norm_rel(rel)}: symlink destination (use --force)"]
        return []
    if outcome == "symlink_parent":
        # X1: a symlinked parent is never followed, even under --force.
        if required:
            return [f"{_norm_rel(rel)}: parent directory is a symlink; not followed"]
        return []
    if outcome == "escape":
        return [f"{_norm_rel(rel)}: destination escapes the install scope"]
    if not dest_file.exists():
        return []
    if _files_equal(Path(src_file), dest_file):
        return []
    if ctx.index.is_owned(rel):
        return []
    if ctx.force:
        return []
    if required:
        return [f"{_norm_rel(rel)}: unowned file differs from shipped REQUIRED asset (use --force)"]
    return []


def _preflight_tree(files: list[Path], src_dir: Path, dest_dir: Path, rel_prefix: str, required: bool, ctx: CollisionContext) -> list[str]:
    """Return blocking findings for one REQUIRED tree destination."""
    src_dir = Path(src_dir)
    dest_dir = Path(dest_dir)
    rel_prefix = _norm_rel(rel_prefix)
    outcome = _classify_path(dest_dir, rel_prefix, ctx.scope_root, ctx.global_dirs)
    if outcome == "escape":
        return [f"{rel_prefix}/: destination escapes the install scope"]
    if outcome == "symlink_parent":
        # A symlinked ancestor is skipped; REQUIRED fails (even with --force).
        if required:
            return [f"{rel_prefix}/: parent directory is a symlink; not followed"]
        return []
    if outcome == "symlink_final":
        # A final symlink is skipped without --force; REQUIRED fails only then.
        if required and not ctx.force:
            return [f"{rel_prefix}/: symlink destination (use --force)"]
        return []
    if not dest_dir.exists():
        return []
    if not ctx.index.owned_under(rel_prefix):
        identical = all(
            (dest_dir / src.relative_to(src_dir)).is_file()
            and _files_equal(src, dest_dir / src.relative_to(src_dir))
            for src in files
        )
        if identical or ctx.force:
            return []
        if required:
            return [f"{rel_prefix}/: unowned tree differs from shipped REQUIRED asset (use --force)"]
        return []
    findings: list[str] = []
    for src in files:
        rel = src.relative_to(src_dir)
        file_rel = f"{rel_prefix}/{rel.as_posix()}"
        findings.extend(
            _preflight_single(
                src,
                dest_dir / rel,
                file_rel,
                required,
                ctx,
            )
        )
    return findings


def _utc_stamp() -> str:
    # Microsecond precision keeps rapid successive backups distinct.
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")


def _atomic_write_json(path: Path, data) -> None:
    """Write strict JSON atomically (D44).

    The temp file is created exclusively in the same directory, inherits the
    original file's mode when it exists, and is removed on any failure.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".tmp-", dir=str(path.parent))
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
        if path.is_file():
            try:
                shutil.copymode(path, tmp)
            except OSError:
                pass
        os.replace(tmp, path)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise


def _ptr_escape(token) -> str:
    return str(token).replace("~", "~0").replace("/", "~1")


def _ptr_unescape(token: str) -> str:
    return token.replace("~1", "/").replace("~0", "~")


def _json_ptr_parts(ptr: str) -> list[str]:
    if not ptr or ptr == "/":
        return []
    if not ptr.startswith("/"):
        return []
    return [_ptr_unescape(p) for p in ptr[1:].split("/")]


def _json_ptr_join(parts) -> str:
    return "".join("/" + _ptr_escape(p) for p in parts)


_MISSING = object()


def _json_ptr_get(data, ptr: str):
    cur = data
    for part in _json_ptr_parts(ptr):
        if isinstance(cur, dict):
            if part not in cur:
                return _MISSING
            cur = cur[part]
        elif isinstance(cur, list):
            if not part.isdigit() or int(part) >= len(cur):
                return _MISSING
            cur = cur[int(part)]
        else:
            return _MISSING
    return cur


def _json_ptr_exists(data, ptr: str) -> bool:
    return _json_ptr_get(data, ptr) is not _MISSING


def _json_ptr_is_container(data, ptr: str) -> bool:
    return isinstance(_json_ptr_get(data, ptr), (dict, list))


def _json_ptr_container_empty(data, ptr: str) -> bool:
    value = _json_ptr_get(data, ptr)
    return isinstance(value, (dict, list)) and len(value) == 0


def _json_ptr_delete(data, ptr: str) -> bool:
    parts = _json_ptr_parts(ptr)
    if not parts:
        return False
    parent = _json_ptr_get(data, _json_ptr_join(parts[:-1]))
    last = parts[-1]
    if isinstance(parent, dict):
        if last in parent:
            del parent[last]
            return True
    elif isinstance(parent, list):
        if last.isdigit() and int(last) < len(parent):
            del parent[int(last)]
            return True
    return False


def _json_ptr_sort_key(ptr: str):
    key = []
    for part in _json_ptr_parts(ptr):
        key.append((1, int(part)) if part.isdigit() else (0, part))
    return (len(key), key)


def _value_sha256(value) -> str:
    """SHA-256 of a JSON value's canonical serialization (D50/B3)."""
    payload = json.dumps(value, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _json_added_leaves(old, new) -> "tuple[set[str], dict[str, str]]":
    """Return (created containers, added leaves) for the change ``old -> new``.

    A leaf is a genuinely new value: a scalar, or an entire new list/dict (lists
    are atomic, so an existing list is never extended; a dict added as a whole is
    one leaf). Each added leaf carries the SHA-256 of the value written, so
    uninstall can verify the value is still exactly what the installer wrote.

    Only a *type/value change* to an existing path is not "added" (it is never
    removed on uninstall). Top-level ``mcp`` and ``plugin`` are handled by their
    dedicated ownership lists (``mcp_servers_*`` / ``plugins_added``); their
    contents are not journaled as leaves, but a top-level container the installer
    created is recorded so an emptied container can be pruned.
    """
    containers: set[str] = set()
    leaves: dict[str, str] = {}
    skip_top = {"mcp", "plugin"}

    if isinstance(new, dict):
        for key in skip_top:
            if key in new and not (isinstance(old, dict) and key in old):
                containers.add("/" + key)

    def walk(o, n, parts):
        if isinstance(n, dict):
            if isinstance(o, dict):
                for k, v in n.items():
                    if not parts and k in skip_top:
                        continue
                    walk(o.get(k, _MISSING), v, parts + [str(k)])
                return
            # A dict value at a path that did not hold a dict. At the root this
            # is a brand-new file: descend so each top-level key is journaled.
            if parts:
                leaves[_json_ptr_join(parts)] = _value_sha256(n)
                return
            for k, v in n.items():
                if k in skip_top:
                    continue
                walk(_MISSING, v, parts + [str(k)])
            return
        if isinstance(n, list):
            # Lists are atomic: only a wholly-new list is journaled. An existing
            # list is never extended and an existing differing list is a
            # user-owned value that must survive.
            if o is _MISSING and parts:
                leaves[_json_ptr_join(parts)] = _value_sha256(n)
            return
        if o is _MISSING and parts:
            leaves[_json_ptr_join(parts)] = _value_sha256(n)

    walk(old, new, [])
    return containers, leaves


def _prune_old_backups(path: Path, keep: int = 3) -> None:
    """Keep only the newest *keep* ``<name>.<ts>.bak`` files for *path* (D18)."""
    path = Path(path)
    candidates = sorted(path.parent.glob(path.name + ".*.bak"), key=lambda p: p.name)
    for old in candidates[:-keep]:
        _remove_path(old, scope_root=path.parent, global_dirs=[], quiet=True)


def _write_config(
    path: Path,
    data,
    ctx: CollisionContext | None = None,
    journal: bool = True,
) -> None:
    """Back up (once per config file per pack) then atomically write (D11/D18).

    Backups are safety artifacts: they are never recorded in ``files`` and are
    never removed by uninstall. Older backups of the same file are pruned to the
    newest three.

    With ``journal`` (D31) the exact added leaves/containers are recorded in the
    collision context so uninstall can revert precisely what was added. Hooks
    settings pass ``journal=False`` (they use ``hooks_added``).
    """
    path = Path(path)
    existed = path.is_file()
    old = _MISSING
    if ctx is not None and journal and existed:
        try:
            old = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            old = _MISSING  # never infer from an unparseable file

    # Idempotency: an unchanged config is not rewritten (no mtime change, no new
    # backup). This makes a second --upgrade a filesystem no-op.
    if existed:
        serialized = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
        try:
            if path.read_text(encoding="utf-8") == serialized:
                return
        except OSError:
            pass

    if ctx is not None:
        key = str(path.resolve())
        if key not in ctx._config_backups_done:
            if existed:
                backup = path.with_name(f"{path.name}.{_utc_stamp()}.bak")
                shutil.copy2(path, backup)
                _prune_old_backups(path, 3)
            # A file the installer creates itself has no prior state to back up.
            ctx._config_backups_done.add(key)
    _atomic_write_json(path, data)

    if ctx is not None and journal:
        if not existed:
            ctx.config_file_created = True
        if not existed:
            old_for_diff = None
        elif old is not _MISSING:
            old_for_diff = old if isinstance(old, (dict, list)) else None
        else:
            old_for_diff = _MISSING
        if old_for_diff is not _MISSING:
            containers, leaves = _json_added_leaves(old_for_diff, data)
            ctx.config_containers_created.update(containers)
            for ptr, digest in leaves.items():
                ctx.config_keys_added[ptr] = digest


def _resolve_src_plugin_dir(source_root: Path) -> Path | None:
    """Locate the repo-root ``lib/plugin`` tree (with remote fallback)."""
    src = Path(source_root) / "lib" / "plugin"
    if src.is_dir():
        return src
    if _core_repo_extracted is not None and (_core_repo_extracted / "lib" / "plugin").is_dir():
        return _core_repo_extracted / "lib" / "plugin"
    return None


def _foreign_manifest_plugin_basenames(
    src_plugin_dir: Path, pack_name: str
) -> "set[str] | None":
    """Plugin basenames other packs own through the manifest ``plugins`` channel.

    Derived from the pack manifests in the same source tree as *src_plugin_dir*
    (``<tree>/lib/plugin`` -> ``<tree>/packs/{core,optional}/*/pack-manifest.json``).
    Returns ``None`` when no manifests can be read; the caller then treats every
    non-topic plugin as foreign.
    """
    src_plugin_dir = Path(src_plugin_dir)
    tree_root = src_plugin_dir.parent.parent
    names: "set[str]" = set()
    found = False
    for subdir in ("core", "optional"):
        base = tree_root / "packs" / subdir
        if not base.is_dir():
            continue
        for child in sorted(base.iterdir()):
            manifest_file = child / "pack-manifest.json"
            if not manifest_file.is_file():
                continue
            try:
                data = json.loads(manifest_file.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                continue
            if not isinstance(data, dict):
                continue
            found = True
            if data.get("name") == pack_name or child.name == pack_name:
                continue
            names |= manifest_plugin_basenames(data)
    return names if found else None


def _legacy_entrypoints(src_plugin_dir: Path, pack_name: str, manifest: dict | None) -> list[Path]:
    """The ``lib/plugin/*.ts`` entrypoints the legacy channel would copy.

    A pack without a manifest ``plugins`` channel must not claim a plugin that
    another pack owns through its manifest, so those foreign basenames are
    excluded. Packs that declare plugins keep today's behaviour. With no
    readable manifests, every non-topic plugin is treated as foreign (the
    canonical ``system-prompt-rules.ts`` entrypoint still ships).
    """
    src_plugin_dir = Path(src_plugin_dir)
    manifest_owned = manifest_plugin_basenames(manifest)
    foreign_owned: "set[str] | None" = (
        set()
        if manifest_owned
        else _foreign_manifest_plugin_basenames(src_plugin_dir, pack_name)
    )
    out: list[Path] = []
    for src in sorted(src_plugin_dir.glob("*.ts")):
        if not src.is_file():
            continue
        if src.name == "topic-detector.ts":
            continue
        is_topic = src.name in TOPIC_PLUGIN_FILES
        if is_topic and pack_name != "fish-trail":
            continue
        if src.name in manifest_owned:
            continue
        if foreign_owned is None:
            if not is_topic and src.name != "system-prompt-rules.ts":
                continue
        elif src.name in foreign_owned:
            continue
        out.append(src)
    return out


def _legacy_adoption_paths(
    entry: dict | None,
    pack_dir: Path | None,
    pack_name: str,
    manifest: dict | None,
    scope_root: Path,
) -> set[str]:
    """Destinations the old installer always overwrote, adopted as owned (D2).

    Only applies when the registry entry exists and has no ``files`` field.
    Agents, manifest plugins and lib assets are never adopted.
    """
    if not isinstance(entry, dict) or "files" in entry:
        return set()
    scope_root = Path(scope_root)
    paths: set[str] = set()
    src_plugin_dir = _resolve_src_plugin_dir(SCRIPT_ROOT)
    if src_plugin_dir is not None and pack_name in L1_PACK_MAP:
        for src in _legacy_entrypoints(src_plugin_dir, pack_name, manifest):
            paths.add(_norm_rel(f".opencode/plugin/{src.name}"))
    if pack_dir is not None:
        src_mcp = Path(pack_dir) / ".opencode" / "mcp"
        if src_mcp.is_dir():
            for mcp_dir in src_mcp.iterdir():
                if not mcp_dir.is_dir() or _should_skip_copy(mcp_dir):
                    continue
                dest_dir = scope_root / ".opencode" / "mcp" / mcp_dir.name
                if dest_dir.is_dir():
                    for f in dest_dir.rglob("*"):
                        if f.is_file():
                            paths.add(_norm_rel(_path_rel_to_target(f, scope_root)))
    return paths


def resolve_skill_parent_packs(skill_names: list[str]) -> list[str]:
    """Map skill names to parent pack(s) via local pack manifests (F2).

    Market fallback is not possible today: the market index records
    skill_count per pack but not per-skill names. When no local packs/
    exists, callers should instruct the user to pass --pack explicitly.
    """
    packs_root = SCRIPT_ROOT / "packs"
    found: dict[str, None] = {}
    wanted = set(skill_names)
    for group in ("core", "optional"):
        root = packs_root / group
        if not root.is_dir():
            continue
        for pack_dir in root.iterdir():
            mf = pack_dir / "pack-manifest.json"
            if not mf.is_file():
                continue
            try:
                data = json.loads(mf.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                continue
            for se in data.get("skills", []):
                nm = se.get("name", "") if isinstance(se, dict) else se
                if nm in wanted:
                    found.setdefault(pack_dir.name, None)
    return list(found)


# ---------------------------------------------------------------------------
# Phase 2: AGENTS.md marker merge
# ---------------------------------------------------------------------------
L1_PACK_MAP: dict[str, str] = {
    "opencode-course-skills-pack": "course-skills.md",
    "repo-deploy-ops-skill-pack": "deploy-ops.md",
    "petfish-style-skill": "petfish-style.md",
    "petfish-companion-skill": "petfish-companion.md",
    "petfish-toolchain-skill": "petfish-toolchain.md",
    "judgment-calibration-pack": "anti-sycophancy.md",
    "fish-trail": "fish-trail.md",
    "research-skill-pack": "research.md",
    "fish-reflection-pack": "fish-reflection.md",
    "series-style-governor-pack": "series-style-governor.md",
    "completion-engineering-pack": "completion.md",
    "opencode-resilience-pack": "opencode-resilience.md",
}


def merge_agents_md(
    src_file: Path,
    dst_file: Path,
    pack_name: str,
    force: bool,
    manifest: dict | None = None,
    ctx: "CollisionContext | None" = None,
) -> str:
    """Merge pack AGENTS.md into target AGENTS.md using marker sections.

    F9(c): managed instruction sections are deliberately SECTION-owned, not
    file-owned. Only the bytes between ``<!-- BEGIN pack: X -->`` and
    ``<!-- END pack: X -->`` belong to the pack; everything outside the markers
    is preserved verbatim on install, update and uninstall. The whole file is
    therefore never recorded as an owned path.

    Returns: 'created', 'exists', 'updated', or 'merged'.
    """
    dst_file = Path(dst_file)
    write_ctx = ctx or _legacy_ctx(dst_file.parent, force=force)
    begin_marker = f"<!-- BEGIN pack: {pack_name} -->"
    end_marker = f"<!-- END pack: {pack_name} -->"

    src_content = src_file.read_text(encoding="utf-8")
    # Strip existing markers from source if present (safety net)
    src_content = src_content.replace(begin_marker + "\n", "").replace(begin_marker, "")
    src_content = src_content.replace(end_marker + "\n", "").replace(end_marker, "")
    src_content = src_content.strip()

    wrapped = f"{begin_marker}\n{src_content}\n{end_marker}"

    # If dst doesn't exist: create
    if not dst_file.is_file():
        _install_text(wrapped + "\n", dst_file, dst_file.name, write_ctx, merge_managed=True, record=False)
        return "created"

    dst_text = dst_file.read_text(encoding="utf-8")

    # Collect legacy names from manifest
    legacy_names: list[str] = []
    if manifest and isinstance(manifest.get("legacy_names"), list):
        legacy_names = manifest["legacy_names"]

    # Check if current marker OR any legacy marker exists in dst
    found_current = begin_marker in dst_text
    found_legacy = False
    for ln in legacy_names:
        if f"<!-- BEGIN pack: {ln} -->" in dst_text:
            found_legacy = True
            break

    if found_current or found_legacy:
        if not force:
            return "exists"

        # Replace current name and all legacy name sections
        all_names = [pack_name] + legacy_names
        first_pos = len(dst_text)
        found_any = False

        for name in all_names:
            bm = re.escape(f"<!-- BEGIN pack: {name} -->")
            em = re.escape(f"<!-- END pack: {name} -->")
            pattern = bm + r".*?" + em
            matches = list(re.finditer(pattern, dst_text, flags=re.DOTALL))
            if matches:
                if matches[0].start() < first_pos:
                    first_pos = matches[0].start()
                found_any = True
                dst_text = re.sub(pattern, "", dst_text, flags=re.DOTALL)

        if found_any:
            dst_text = dst_text.strip()
            first_pos = min(first_pos, len(dst_text))
            dst_text = (
                dst_text[:first_pos].rstrip()
                + "\n\n"
                + wrapped
                + "\n\n"
                + dst_text[first_pos:].lstrip()
            )

        # Clean up 3+ blank lines → 2 blank lines
        dst_text = re.sub(r"\n{3,}", "\n\n", dst_text).strip() + "\n"
        _install_text(dst_text, dst_file, dst_file.name, write_ctx, merge_managed=True, record=False)
        return "updated"

    # Not found: append
    _install_text(dst_text.rstrip() + f"\n\n{wrapped}\n", dst_file, dst_file.name, write_ctx, merge_managed=True, record=False)
    return "merged"


# ---------------------------------------------------------------------------
# Phase 2: Write L1 rules file
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Phase 2: Deploy extra agents-rules from pack's .opencode/agents-rules/
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Phase 2: Plugin deployment
# ---------------------------------------------------------------------------
# Plugins that implement the fish-trail (context) capability. They are default-off
# and belong to the fish-trail pack only — they must NOT be deployed to projects
# that merely install another L1 pack (v3.1 context-scope fix).
# NOTE: fish-trail-compaction is shelved — it ships as
# `fish-trail-compaction.ts.disabled`, which the `*.ts` glob below never matches,
# so it is intentionally absent from this set (and never deployed).
TOPIC_PLUGIN_FILES = {
    "system-prompt-context-inject.ts",
    "topic-context-filter.ts",
}

# v2 equivalents (directory names) for the fish-trail-only context plugins.
V2_TOPIC_PLUGIN_NAMES = {
    "system-prompt-context-inject",
    "topic-context-filter",
}


_PLUGIN_TEST_SUFFIXES = (".test.ts", ".test.mjs", ".test.js", ".spec.ts")

# Conservative check for a module specifier that points into the sibling lib/.
# Covers: `from "./lib/x"`, `from './lib/x'`, `import "./lib/x"`,
# `import './lib/x'`, dynamic `import("./lib/x")`, and `export ... from`.
_LIB_IMPORT_RE = re.compile(
    r"""(?:from\s*["']\./lib/|import\s*(?:\(\s*)?["']\./lib/)"""
)


def _entrypoint_imports_lib(src_file: Path) -> bool:
    """True when *src_file* contains a relative ``./lib/`` module specifier."""
    try:
        text = Path(src_file).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    return _LIB_IMPORT_RE.search(text) is not None


# v2 adapters live in ``<dir>/index.ts`` and import shared logic from
# ``../../lib/<module>`` (plan §3.1), i.e. one level deeper than v1.
_LIB_IMPORT_V2_RE = re.compile(
    r"""(?:from\s*["']\.\./\.\./lib/|import\s*(?:\(\s*)?["']\.\./\.\./lib/)"""
)


def _entrypoint_imports_lib_v2(src_file: Path) -> bool:
    """True when *src_file* contains a relative ``../../lib/`` module specifier."""
    try:
        text = Path(src_file).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    return _LIB_IMPORT_V2_RE.search(text) is not None


def _v2_plugin_root(scope_root: Path, use_global: bool) -> Path:
    """The v2 plugin install root for a scope (never the v1 ``plugin/`` dir)."""
    scope_root = Path(scope_root)
    if use_global:
        return scope_root / V2_PLUGIN_DIR
    return scope_root / ".opencode" / V2_PLUGIN_DIR


def _v2_package_for(plugin_root: Path, name: str, use_global: bool) -> str:
    """The ``"plugins"`` entry package value for one v2 plugin directory.

    Probe C0 (WSL v2.5.1) verified that a project-scope relative package
    ``./.opencode/petfish-plugins/v2/<name>`` resolves; the global form is an
    absolute POSIX-style directory path.
    """
    if use_global:
        return (Path(plugin_root) / "v2" / name).resolve().as_posix()
    return f"./.opencode/{V2_PLUGIN_DIR}/v2/{name}"


def _manifest_plugin_names(manifest: dict | None) -> "list[str]":
    """Unique, order-preserving ``plugins_v2`` names."""
    names: list[str] = []
    for name in (manifest or {}).get("plugins_v2") or []:
        if isinstance(name, str) and name and name not in names:
            names.append(name)
    return names


def _manifest_v1_plugin_options(manifest: dict | None) -> "dict[str, dict]":
    """Map v1 plugin base name -> its default ``options`` (single source)."""
    options: dict[str, dict] = {}
    for entry in (manifest or {}).get("plugins") or []:
        try:
            source_rel, target_rel, entry_options = _normalize_plugin_entry(entry)
        except ValueError:
            continue
        if entry_options is None:
            continue
        for base in (Path(source_rel).stem, Path(target_rel).stem):
            options.setdefault(base, dict(entry_options))
    return options


def _foreign_manifest_plugins_v2(
    src_plugin_dir: Path, pack_name: str
) -> "set[str] | None":
    """``plugins_v2`` names owned by other packs in the same source tree."""
    src_plugin_dir = Path(src_plugin_dir)
    tree_root = src_plugin_dir.parent.parent
    names: "set[str]" = set()
    found = False
    for subdir in ("core", "optional"):
        base = tree_root / "packs" / subdir
        if not base.is_dir():
            continue
        for child in sorted(base.iterdir()):
            manifest_file = child / "pack-manifest.json"
            if not manifest_file.is_file():
                continue
            try:
                data = json.loads(manifest_file.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                continue
            if not isinstance(data, dict):
                continue
            found = True
            if data.get("name") == pack_name or child.name == pack_name:
                continue
            names.update(_manifest_plugin_names(data))
    return names if found else None


def _legacy_entrypoints_v2(
    src_plugin_dir: Path, pack_name: str, manifest: dict | None
) -> "list[Path]":
    """The ``lib/plugin/v2/*/index.ts`` entrypoints the legacy v2 channel ships.

    Mirrors :func:`_legacy_entrypoints`: a pack's own ``plugins_v2`` names are
    excluded (they ship through the manifest channel), as are names another pack
    declares. When no manifests can be read, only the canonical
    ``system-prompt-rules`` adapter ships.
    """
    src_plugin_dir = Path(src_plugin_dir)
    v2_root = src_plugin_dir / "v2"
    if not v2_root.is_dir():
        return []
    manifest_owned = set(_manifest_plugin_names(manifest))
    foreign_owned: "set[str] | None" = (
        set()
        if manifest_owned
        else _foreign_manifest_plugins_v2(src_plugin_dir, pack_name)
    )
    out: list[Path] = []
    for child in sorted(v2_root.iterdir()):
        if not child.is_dir():
            continue
        index = child / "index.ts"
        if not index.is_file():
            continue
        name = child.name
        if name in manifest_owned:
            continue
        # Context plugins belong to fish-trail only (mirrors the v1 channel).
        if name in V2_TOPIC_PLUGIN_NAMES and pack_name != "fish-trail":
            continue
        if foreign_owned is None or not foreign_owned:
            if name != "system-prompt-rules":
                continue
        elif name in foreign_owned:
            continue
        out.append(index)
    return out


def _pack_v2_plugin_specs(
    pack_dir: Path,
    manifest: dict | None,
    src_plugin_dir: "Path | None",
    pack_name: str,
    runtime_options: "dict[str, dict] | None" = None,
) -> "list[tuple[str, dict]]":
    """``(name, options)`` for every v2 plugin a pack installs (manifest + L1)."""
    runtime_options = runtime_options or {}
    v1_defaults = _manifest_v1_plugin_options(manifest)
    specs: list[tuple[str, dict]] = []

    def add(name: str, fallback: dict) -> None:
        if any(existing == name for existing, _ in specs):
            return
        chosen = runtime_options.get(name)
        specs.append((name, dict(chosen if chosen is not None else fallback)))

    for name in _manifest_plugin_names(manifest):
        add(name, v1_defaults.get(name, {}))
    if src_plugin_dir is not None and pack_name in L1_PACK_MAP:
        for src in _legacy_entrypoints_v2(Path(src_plugin_dir), pack_name, manifest):
            add(src.parent.name, V2_L1_PLUGIN_OPTIONS.get(src.parent.name, {}))
    return specs


def _v2_registration_entries(
    specs: "list[tuple[str, dict]]", plugin_root: Path, use_global: bool
) -> "list[dict]":
    """Build ``{"package", "options"}`` entries for opencode.json ``"plugins"``."""
    entries: list[dict] = []
    for name, options in specs:
        entries.append(
            {
                "package": _v2_package_for(plugin_root, name, use_global),
                "options": dict(options or {}),
            }
        )
    return entries


def _is_plugin_test_file(name: str) -> bool:
    """True for runtime-asset test files that must never ship."""
    lower = name.lower()
    return any(lower.endswith(suffix) for suffix in _PLUGIN_TEST_SUFFIXES)


def copy_plugin_assets(
    src_lib: Path,
    dst_lib: Path,
    target: Path,
    force: bool,
    owned: "list[str] | None" = None,
    exclude_v2: bool = False,
    ctx: "CollisionContext | None" = None,
    required: bool = False,
) -> None:
    """Recursively copy a plugin runtime ``lib/`` tree, preserving relative paths.

    Non-TS assets (e.g. ``taxonomy.json``) are copied byte-for-byte. Test files
    are always excluded. With ``force`` False an existing destination file is
    left untouched and is not recorded as owned. When ``owned`` is provided, the
    install-target-relative POSIX paths of files this call actually wrote are
    appended to it.

    When ``ctx`` is provided the one uniform collision policy is used instead
    of the legacy no-clobber copy; ``required`` marks these files as REQUIRED
    runtime assets (plugin ``lib/`` files).
    """
    if not src_lib.is_dir():
        return
    for src in _iter_plugin_asset_files(src_lib, exclude_v2):
        rel = src.relative_to(src_lib)
        dst = dst_lib / rel
        if ctx is not None:
            present = _install_single(src, dst, ctx.rel(dst), required=required, ctx=ctx)
            if present and owned is not None:
                # Keep the legacy ``plugin_assets`` field populated for entries
                # that already expose it; ``files`` is the authoritative list.
                owned.append(_path_rel_to_target(dst, target))
            continue
        if dst.exists() and not force:
            log_warn(f"{_path_rel_to_target(dst, target)} already exists (use --force)")
            continue
        decision = _install_file(
            src,
            dst,
            _path_rel_to_target(dst, target),
            required=required,
            ctx=_legacy_ctx(target, force=force),
        )
        if owned is not None and decision in {"write", "overwrite", "force", "identical"}:
            owned.append(_path_rel_to_target(dst, target))


def manifest_plugin_basenames(manifest: dict | None) -> "set[str]":
    """Return the basenames of plugin entrypoints declared by a pack manifest.

    Both the source and target basenames are included: the legacy channel globs
    source files by name, while ownership is expressed on the target path.
    """
    names: "set[str]" = set()
    for entry in (manifest or {}).get("plugins") or []:
        try:
            source_rel, target_rel, _options = _normalize_plugin_entry(entry)
        except ValueError:
            continue
        names.add(Path(source_rel).name)
        names.add(Path(target_rel).name)
    return names


def register_plugin_in_config(config_file: Path, pack_name: str = "", ctx: "CollisionContext | None" = None, target_root: Path | None = None):
    """(Legacy L1 channel) register hardcoded plugin tuples.

    Delegates to register_plugins_in_config; kept for packs installed via the
    lib/plugin pipeline that have no manifest `plugins` declaration.

    Topic (fish-trail) plugins are registered only for the fish-trail pack, and
    registered with "enabled": False -- context management is opt-in (v3.1).
    With ``target_root`` a tuple is registered only when its entrypoint file
    actually exists at the destination after the copy step (D19).
    """
    entries = [
        [".opencode/plugin/system-prompt-rules.ts", {"mode": "all"}],
        [".opencode/plugin/companion-gateway.ts", {"enabled": True}],
    ]
    if pack_name == "fish-trail":
        entries.extend([
            [".opencode/plugin/system-prompt-context-inject.ts", {"enabled": False, "maxTopics": 5, "maxSummaryLen": 200}],
            [".opencode/plugin/topic-context-filter.ts", {"enabled": False, "safetyWindow": 5, "minMessages": 15}],
        ])
    return register_plugins_in_config(
        config_file, entries, ctx=ctx, target_root=target_root
    )


def _normalize_plugin_entry(entry) -> "tuple[str, str, dict | None]":
    """Normalize a pack-manifest plugins entry to (source, target, options).

    String form uses the mirrored-payload convention (source == target, both
    relative to the install root). Dict form is {"source", "target"?,
    "options"?}; "path"/"src" are accepted as aliases for "source" (same
    convention as `contents` entries).
    """
    if isinstance(entry, str):
        return entry, entry, None
    if isinstance(entry, dict):
        source = entry.get("source") or entry.get("path") or entry.get("src")
        target = entry.get("target") or source
        if not source or not target:
            raise ValueError(f"invalid plugin entry (need source/target): {entry!r}")
        options = entry.get("options")
        return source, target, options if isinstance(options, dict) else None
    raise ValueError(f"invalid plugin entry (must be str or dict): {entry!r}")


def copy_plugin(src_file: Path, dest_file: Path, force: bool) -> bool:
    """Copy a single plugin file. Returns True when a copy happened."""
    if dest_file.exists() and not force:
        return False
    decision = _install_file(
        src_file,
        dest_file,
        dest_file.name,
        required=False,
        ctx=_legacy_ctx(dest_file.parent, force=force),
    )
    return decision in {"write", "overwrite", "force", "identical"}


def register_plugins_in_config(
    config_file: Path,
    plugin_entries: list,
    ctx: "CollisionContext | None" = None,
    target_root: Path | None = None,
) -> list:
    """Append plugin entries to opencode.json `plugin` array (idempotent).

    Creates a minimal config if the project has no opencode.json yet, so
    plugin registration is never silently skipped (L1 delivery chain fix).
    Dedup rule: an entry is skipped when the config already references the
    same target path -- as a plain string or as a [path, options] tuple.
    A pre-existing tuple always wins over a manifest plain-string so that
    legacy options are preserved.

    With ``target_root`` an entry is registered only when its plugin file
    actually exists under that root (D19); this stops registering tuples for
    entrypoints that did not ship.

    Returns the entries actually appended. When ``ctx`` is provided they are
    also recorded in ``ctx.plugins_added`` so uninstall can revert them (D1).
    """
    if not config_file.is_file():
        config_file.parent.mkdir(parents=True, exist_ok=True)
        _write_config(config_file, {"plugin": []}, ctx)

    with open(config_file, "r", encoding="utf-8") as f:
        data = json.load(f)

    if not isinstance(data, dict):
        log_error(f"{config_file.name}: not a JSON object; plugins not registered")
        return []

    if "plugin" not in data:
        data["plugin"] = []
    elif not isinstance(data["plugin"], list):
        # G1: never coerce a user value; pre-flight blocks this case.
        log_error(
            f"{config_file.name}: 'plugin' must be a JSON list; left untouched"
        )
        return []

    appended: list = []
    for entry in plugin_entries:
        target_path = entry[0] if isinstance(entry, list) and entry else entry
        if target_root is not None and not (Path(target_root) / str(target_path)).is_file():
            log_warn(f"{target_path}: plugin file missing; not registered")
            continue
        already_exists = any(
            e == target_path
            or (isinstance(e, list) and len(e) >= 1 and e[0] == target_path)
            for e in data["plugin"]
        )
        if not already_exists:
            data["plugin"].append(entry)
            appended.append(entry)

    if appended:
        _write_config(config_file, data, ctx)
        log_success("opencode.json (plugins registered)")
        if ctx is not None:
            ctx.plugins_added.extend(appended)

    return appended


def register_plugins_v2_in_config(
    config_file: Path,
    plugin_entries: "list[dict]",
    ctx: "CollisionContext | None" = None,
    target_root: Path | None = None,
) -> list:
    """Append v2 ``{"package", "options"}`` entries to opencode.json ``plugins``.

    Every v2 plugin is registered, including option-less ones (``"options": {}``),
    because ``petfish-plugins/`` is not an auto-discovery root. Dedup is by the
    package value so a reinstall never duplicates a registration. Returns the
    entries actually appended and records them in ``ctx.plugins_added``.
    """
    if not config_file.is_file():
        config_file.parent.mkdir(parents=True, exist_ok=True)
        _write_config(config_file, {"plugins": []}, ctx)

    with open(config_file, "r", encoding="utf-8") as f:
        data = json.load(f)

    if not isinstance(data, dict):
        log_error(f"{config_file.name}: not a JSON object; plugins not registered")
        return []

    if "plugins" not in data:
        data["plugins"] = []
    elif not isinstance(data["plugins"], list):
        # G1: never coerce a user value; pre-flight blocks this case.
        log_error(
            f"{config_file.name}: 'plugins' must be a JSON list; left untouched"
        )
        return []

    existing_keys = {
        _plugin_claim_key(_plugin_target_of(item))
        for item in data["plugins"]
        if _plugin_target_of(item)
    }
    appended: list = []
    for entry in plugin_entries:
        if not isinstance(entry, dict):
            continue
        package = entry.get("package")
        if not isinstance(package, str) or not package:
            continue
        if target_root is not None:
            probe = Path(package)
            if not probe.is_absolute():
                probe = Path(target_root) / _norm_rel(package)
            if not probe.is_dir():
                log_warn(f"{package}: v2 plugin directory missing; not registered")
                continue
        key = _plugin_claim_key(package)
        if key in existing_keys:
            continue
        item = {"package": package, "options": entry.get("options") or {}}
        data["plugins"].append(item)
        existing_keys.add(key)
        appended.append(item)

    if appended:
        _write_config(config_file, data, ctx)
        log_success("opencode.json (v2 plugins registered)")
        if ctx is not None:
            ctx.plugins_added.extend(appended)

    return appended


def remove_plugins_from_config(
    config_file: Path, plugin_targets: "list[str]", claimed_targets=None
):
    """Remove plugin entries matching the given target paths (uninstall).

    Matches both plain-string entries and [path, options] tuples; leaves all
    other entries untouched. Targets claimed by another remaining pack are kept.
    """
    if not config_file.is_file() or not plugin_targets:
        return
    claimed_keys = {_plugin_claim_key(t) for t in (claimed_targets or set())}
    target_keys = {_plugin_claim_key(t) for t in plugin_targets} - claimed_keys
    if not target_keys:
        return
    try:
        data = json.loads(config_file.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return
    if not isinstance(data, dict):
        return
    plugins = data.get("plugin")
    changed = False
    if isinstance(plugins, list):
        def _entry_key(item) -> str:
            return _plugin_claim_key(_plugin_target_of(item)) if _plugin_target_of(item) else ""

        kept = [e for e in plugins if _entry_key(e) not in target_keys]
        if len(kept) != len(plugins):
            data["plugin"] = kept
            changed = True
    # v2: `plugins` holds {"package", "options"} dicts.
    plugins_v2 = data.get("plugins")
    if isinstance(plugins_v2, list):
        kept_v2 = [
            e for e in plugins_v2
            if _plugin_claim_key(_plugin_target_of(e)) not in target_keys
        ]
        if len(kept_v2) != len(plugins_v2):
            data["plugins"] = kept_v2
            changed = True
    if changed:
        _write_config(config_file, data, _legacy_ctx(config_file.parent))
        log_success("opencode.json (plugins de-registered)")


def _remove_plugin_targets_from_config(
    config_file: Path, targets: "set[str] | list[str]", ctx: "CollisionContext | None" = None
) -> int:
    """Remove plugin entries whose target path is in *targets* (D27).

    Uses the same strict-JSON atomic write (and backup) mechanics as the rest of
    the config writers. Returns the number of entries removed.
    """
    config_file = Path(config_file)
    targets = {str(t) for t in (targets or [])}
    if not targets or not config_file.is_file():
        return 0
    try:
        data = json.loads(config_file.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        log_warn(f"{config_file.name}: not strict JSON ({type(exc).__name__}); left untouched")
        return 0
    if not isinstance(data, dict):
        log_warn(f"{config_file.name}: not a JSON object; left untouched")
        return 0
    plugins = data.get("plugin")
    kept = [
        e
        for e in (plugins if isinstance(plugins, list) else [])
        if not (
            (isinstance(e, str) and e in targets)
            or (isinstance(e, list) and e and e[0] in targets)
        )
    ]
    removed = 0
    if isinstance(plugins, list) and len(kept) != len(plugins):
        data["plugin"] = kept
        removed += len(plugins) - len(kept)
    # v2: `plugins` holds {"package", "options"} dicts; match on the package.
    plugins_v2 = data.get("plugins")
    if isinstance(plugins_v2, list):
        target_keys = {_plugin_claim_key(t) for t in targets}
        kept_v2 = [
            e
            for e in plugins_v2
            if _plugin_claim_key(_plugin_target_of(e)) not in target_keys
        ]
        if len(kept_v2) != len(plugins_v2):
            data["plugins"] = kept_v2
            removed += len(plugins_v2) - len(kept_v2)
    if not removed:
        return 0
    _write_config(config_file, data, ctx)
    log_success(f"{config_file.name} (removed stale plugin registrations)")
    return removed


def _matched_plugin_entries(config_file: Path, targets) -> list:
    """G4: the exact plugin entries that match *targets* (before removal)."""
    config_file = Path(config_file)
    target_set = {str(t) for t in (targets or [])}
    if not target_set or not config_file.is_file():
        return []
    try:
        data = json.loads(config_file.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return []
    plugins = data.get("plugin") if isinstance(data, dict) else None
    matched: list = []
    if isinstance(plugins, list):
        matched.extend(
            entry
            for entry in plugins
            if (
                (isinstance(entry, str) and entry in target_set)
                or (isinstance(entry, list) and entry and entry[0] in target_set)
            )
        )
    plugins_v2 = data.get("plugins") if isinstance(data, dict) else None
    if isinstance(plugins_v2, list):
        keys = {_plugin_claim_key(t) for t in target_set}
        matched.extend(
            entry
            for entry in plugins_v2
            if _plugin_claim_key(_plugin_target_of(entry)) in keys
        )
    return matched


def _reconcile_config_journal(
    ctx: "CollisionContext", config_file_rel, target: Path, use_global: bool
) -> None:
    """Drop journaled config pointers/servers that no longer exist (D35)."""
    if use_global or not config_file_rel:
        return
    cfg_rel = str(config_file_rel)
    path = Path(cfg_rel) if Path(cfg_rel).is_absolute() else Path(target) / cfg_rel
    if not path.is_file():
        return
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return
    ctx.config_keys_added = {
        ptr: digest
        for ptr, digest in ctx.config_keys_added.items()
        if _json_ptr_exists(data, ptr)
    }
    ctx.config_containers_created = {
        p for p in ctx.config_containers_created if _json_ptr_is_container(data, p)
    }
    mcp = data.get("mcp")
    mcp = mcp if isinstance(mcp, dict) else {}
    ctx.mcp_servers_added = {s for s in ctx.mcp_servers_added if s in mcp}
    ctx.mcp_servers_overwritten = {
        s for s in ctx.mcp_servers_overwritten if s in mcp
    }


# ---------------------------------------------------------------------------
# Phase 2: opencode.json deep merge
# ---------------------------------------------------------------------------
def merge_opencode_json(
    src_file: Path,
    dst_file: Path,
    force: bool,
    skills_dir: str = ".opencode/skills",
    ctx: "CollisionContext | None" = None,
    owned_servers: "set[str] | None" = None,
    register_example_plugins: bool = True,
) -> "tuple[str, list[str]]":
    """Merge opencode.example.json into opencode.json (D1/D10).

    ``mcp`` is merged per server: shipped servers are added or updated, and no
    other server is ever removed or rewritten, in every mode. A shipped server
    that already exists but is not owned (not in ``owned_servers``) is left
    untouched with a warning unless ``--force`` overwrites and takes it. The
    ``plugin`` list is never replaced wholesale; plugin registration is owned
    solely by ``register_plugins_in_config``. In v2 scopes
    ``register_example_plugins`` is False: example v1 tuples are never written
    into either ``plugin`` or ``plugins`` (all v2 registrations come from
    ``plugins_v2`` plus the v2 L1 channel).

    Returns ``(result, added_mcp_servers)`` where ``result`` is ``created`` or
    ``merged`` and ``added_mcp_servers`` lists the server names this write
    added (new) or took ownership of (via ``--force``).
    """
    owned_servers = set(owned_servers or set())
    with open(src_file, "r", encoding="utf-8") as f:
        src = json.load(f)

    if not isinstance(src, dict):
        log_error(f"{Path(src_file).name}: not a JSON object; config merge skipped")
        return "error", []

    # Replace .opencode/skills/ with actual skills_dir path
    normalized = skills_dir.rstrip("/\\") or ".opencode/skills"
    # Normalize to forward slashes for JSON
    normalized_fwd = normalized.replace("\\", "/")
    src_str = json.dumps(src, ensure_ascii=False)
    src_str = src_str.replace(".opencode/skills/", normalized_fwd + "/")
    src = json.loads(src_str)

    src_mcp = src.get("mcp")
    src_mcp = src_mcp if isinstance(src_mcp, dict) else {}
    src_plugin = src.get("plugin")
    src_rest = {k: v for k, v in src.items() if k not in ("mcp", "plugin")}

    def _register_example_plugins(config_file: Path) -> list:
        # D45: example-only plugin entries go through the idempotent registrar
        # (never a wholesale replacement), preserving [path, options] tuples.
        if not register_example_plugins:
            return []
        if not isinstance(src_plugin, list) or not src_plugin:
            return []
        entries: list = []
        for item in src_plugin:
            if isinstance(item, str):
                entries.append(item)
            elif isinstance(item, list) and item and isinstance(item[0], str):
                entries.append([item[0], item[1]] if len(item) >= 2 else item[0])
            elif isinstance(item, dict):
                path = item.get("path") or item.get("source")
                if isinstance(path, str):
                    options = item.get("options")
                    entries.append([path, options] if isinstance(options, dict) else path)
        if not entries:
            return []
        return register_plugins_in_config(
            config_file, entries, ctx=ctx, target_root=config_file.parent
        )

    if not dst_file.is_file():
        out = dict(src_rest)
        if src_mcp:
            out["mcp"] = dict(src_mcp)
        _write_config(dst_file, out, ctx)
        _register_example_plugins(dst_file)
        return "created", sorted(src_mcp.keys())

    with open(dst_file, "r", encoding="utf-8") as f:
        dst = json.load(f)

    if not isinstance(dst, dict):
        log_error(f"{Path(dst_file).name}: not a JSON object; config merge skipped")
        return "error", []

    added: list[str] = []
    if src_mcp:
        if "mcp" in dst and not isinstance(dst.get("mcp"), dict):
            # G1: never coerce a user value; pre-flight blocks this case.
            log_error(f"{Path(dst_file).name}: 'mcp' must be a JSON object; config merge skipped")
            return "error", []
        dst_mcp = dst.get("mcp")
        if not isinstance(dst_mcp, dict):
            dst_mcp = {}
            dst["mcp"] = dst_mcp
        for name, cfg in src_mcp.items():
            if name not in dst_mcp:
                dst_mcp[name] = cfg
                added.append(name)
            elif name in owned_servers:
                dst_mcp[name] = cfg
            elif force:
                dst_mcp[name] = cfg
                if ctx is not None:
                    ctx.mcp_servers_overwritten.add(name)
                log_warn(f"mcp.{name}: replaced unowned server (--force)")
            else:
                log_warn(
                    f"mcp.{name}: unowned server exists; left untouched (use --force)"
                )

    def deep_merge(s, d):
        for k, v in s.items():
            if k in ("mcp", "plugin"):
                continue
            if k not in d:
                d[k] = v
            elif isinstance(v, dict) and isinstance(d[k], dict):
                deep_merge(v, d[k])
            elif isinstance(v, list) and isinstance(d[k], list):
                # B3/D50: lists are atomic. An existing list is never extended
                # or replaced without --force; say so instead of staying silent.
                if not force and d[k] != v:
                    log(f"    = {k}: existing list left unchanged (lists are atomic)")
                elif force:
                    d[k] = v
            elif force:
                d[k] = v

    deep_merge(src_rest, dst)
    _write_config(dst_file, dst, ctx)
    _register_example_plugins(dst_file)
    return "merged", sorted(added)


def _legacy_plugin_entries(pack_name: str) -> list:
    """D53: the hardcoded legacy L1 plugin tuples, restored into the plan."""
    entries = [
        [".opencode/plugin/system-prompt-rules.ts", {"mode": "all"}],
        [".opencode/plugin/companion-gateway.ts", {"enabled": True}],
    ]
    if pack_name == "fish-trail":
        entries.extend(
            [
                [
                    ".opencode/plugin/system-prompt-context-inject.ts",
                    {"enabled": False, "maxTopics": 5, "maxSummaryLen": 200},
                ],
                [
                    ".opencode/plugin/topic-context-filter.ts",
                    {"enabled": False, "safetyWindow": 5, "minMessages": 15},
                ],
            ]
        )
    return entries


def _merge_plugin_entries(candidates: list) -> list:
    """De-duplicate registration candidates; an entry carrying options wins."""
    order: list[str] = []
    chosen: dict[str, "dict | None"] = {}
    for entry in candidates:
        target = entry[0] if isinstance(entry, list) and entry else entry
        if not isinstance(target, str) or not target:
            continue
        target = _norm_rel(target)
        options = (
            entry[1]
            if isinstance(entry, list) and len(entry) >= 2 and isinstance(entry[1], dict)
            else None
        )
        if target not in chosen:
            order.append(target)
            chosen[target] = options
        elif chosen[target] is None and options is not None:
            chosen[target] = options
    return [
        ([target, chosen[target]] if chosen[target] is not None else target)
        for target in order
    ]


def _collect_plugin_entries(example_plugins: list, manifest: dict, pack_name: str) -> list:
    """D53/F4: manifest + example + legacy L1 entries, de-duplicated."""
    candidates: list = []
    for entry in manifest.get("plugins") or []:
        try:
            _source, target_rel, options = _normalize_plugin_entry(entry)
        except ValueError:
            continue
        candidates.append([target_rel, options] if options else target_rel)
    for item in example_plugins:
        if isinstance(item, str):
            candidates.append(item)
        elif isinstance(item, list) and item and isinstance(item[0], str):
            candidates.append([item[0], item[1]] if len(item) >= 2 else item[0])
    if pack_name in L1_PACK_MAP:
        candidates.extend(_legacy_plugin_entries(pack_name))
    return _merge_plugin_entries(candidates)


_PATH_SUFFIXES = {
    ".py", ".ts", ".js", ".mjs", ".cjs", ".json", ".sh", ".md",
    ".yaml", ".yml", ".toml", ".txt",
}


def _looks_like_path(text: str) -> bool:
    if not text or text.startswith("-"):
        return False
    if "/" in text or "\\" in text:
        return True
    return Path(text).suffix.lower() in _PATH_SUFFIXES


def _globalize_path_value(text, scope_root: Path, server_dir: Path | None):
    """G3: resolve one relative path against the scope, or return it unchanged."""
    if not isinstance(text, str) or not text:
        return text
    if text.startswith("-"):
        return text  # a flag, never a path
    norm = text.replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    if norm.startswith(".opencode/"):
        return (Path(scope_root) / norm[len(".opencode/"):]).as_posix()
    if Path(norm).is_absolute() or _is_unsafe_rel(norm):
        return text
    bases = [Path(scope_root)]
    if server_dir is not None:
        bases.append(Path(server_dir))
    for base in bases:
        candidate = base / norm
        try:
            if candidate.is_file() or candidate.is_dir():
                return candidate.resolve().as_posix()
        except OSError:
            continue
    if _looks_like_path(norm):
        log_warn(
            f"{text}: relative path not found under the global scope; left unchanged"
        )
    return text


def _global_mcp_definitions(example_mcp: dict, scope_root: Path, uv: Path) -> dict:
    """D55/G3: absolute uv plus rewritten paths in command/args/cwd/env only."""
    definitions: dict = {}
    for name, definition in example_mcp.items():
        if not isinstance(definition, dict):
            continue
        server_dir = Path(scope_root) / "mcp" / name
        out = dict(definition)
        command = definition.get("command")
        if isinstance(command, list):
            new_command = [
                _globalize_path_value(item, scope_root, server_dir)
                for item in command
            ]
            if new_command:
                first = str(new_command[0])
                if first in {"uv", "uv.exe"} or Path(first).name in {"uv", "uv.exe"}:
                    new_command[0] = str(uv)
            out["command"] = new_command
        args = definition.get("args")
        if isinstance(args, list):
            out["args"] = [
                _globalize_path_value(item, scope_root, server_dir) for item in args
            ]
        if isinstance(definition.get("cwd"), str):
            out["cwd"] = _globalize_path_value(
                definition["cwd"], scope_root, server_dir
            )
        env = definition.get("env")
        if isinstance(env, dict):
            out["env"] = {
                key: _globalize_path_value(val, scope_root, server_dir)
                for key, val in env.items()
            }
        definitions[name] = out
    return definitions


def merge_global_config(
    dst_file: Path,
    mcp_defs: dict,
    force: bool,
    ctx: "CollisionContext",
) -> "tuple[str, list[str]]":
    """D55/D10: per-server merge of global MCP servers through the config layer."""
    dst_file = Path(dst_file)
    if dst_file.is_file():
        try:
            data = json.loads(dst_file.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            log_error(f"{dst_file.name}: not strict JSON; config merge skipped")
            return "error", []
        if not isinstance(data, dict):
            log_error(f"{dst_file.name}: not a JSON object; config merge skipped")
            return "error", []
    else:
        data = {}

    added: list[str] = []
    if mcp_defs:
        if "mcp" in data and not isinstance(data["mcp"], dict):
            # G1: never coerce a user value; pre-flight blocks this case.
            log_error(f"{dst_file.name}: 'mcp' must be a JSON object; config merge skipped")
            return "error", []
        mcp = data.get("mcp")
        if not isinstance(mcp, dict):
            mcp = {}
            data["mcp"] = mcp
        owned = set(ctx.mcp_servers_owned_scope)
        for name, definition in mcp_defs.items():
            if name not in mcp:
                mcp[name] = definition
                added.append(name)
            elif name in owned:
                mcp[name] = definition
            elif force:
                mcp[name] = definition
                ctx.mcp_servers_overwritten.add(name)
                log_warn(f"mcp.{name}: replaced unowned server (--force)")
            else:
                log_warn(
                    f"mcp.{name}: unowned server exists; left untouched (use --force)"
                )
    _write_config(dst_file, data, ctx)
    if added:
        ctx.mcp_servers_added.update(added)
    return "merged", added


def set_default_agent_in_config(config_file: Path, name: str, ctx: "CollisionContext") -> bool:
    """D56: write ``default_agent`` and remember the previous value (or absence)."""
    config_file = Path(config_file)
    if config_file.is_file():
        try:
            data = json.loads(config_file.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            log_error(f"{config_file.name}: not strict JSON; default_agent not set")
            return False
        if not isinstance(data, dict):
            log_error(f"{config_file.name}: not a JSON object; default_agent not set")
            return False
    else:
        data = {}
    if not ctx.default_agent_set:
        current = data.get("default_agent", _DEFAULT_AGENT_ABSENT)
        inherited = None
        # N1: if another remaining entry in the scope claims default_agent, its
        # recorded previous value is the scope's original.
        for other_name, other in (ctx.registry.get("packs") or {}).items():
            if other_name == ctx.pack_name or not isinstance(other, dict):
                continue
            if (
                isinstance(other.get("default_agent_set"), str)
                and other.get("default_agent_set")
            ):
                inherited = other.get("default_agent_previous", _DEFAULT_AGENT_ABSENT)
                break
        ctx.default_agent_previous = (
            inherited if inherited is not None else current
        )
    elif ctx.default_agent_previous is None:
        ctx.default_agent_previous = data.get("default_agent", _DEFAULT_AGENT_ABSENT)
    data["default_agent"] = name
    ctx.default_agent_set = name
    _write_config(config_file, data, ctx)
    log_success(f"{config_file.name} (default_agent = {name})")
    return True


def _handle_legacy_nested_plugins(
    ctx: "CollisionContext", config_file: Path
) -> int:
    """D54: warn about (or, under --force, move) legacy nested plugin copies."""
    scope_root = Path(ctx.scope_root)
    nested_dir = scope_root / ".opencode" / "plugin"
    if not nested_dir.is_dir():
        return 0
    backup_root: Path | None = None
    moved = 0
    seen: set[str] = set()
    for rel in sorted(ctx.files):
        if not rel.startswith("plugin/") or rel.startswith("plugin/lib/"):
            continue
        name = Path(rel).name
        if name in seen:
            continue
        seen.add(name)
        nested = nested_dir / name
        if not nested.is_file():
            continue
        deployed = scope_root / rel
        log_warn(
            f"legacy plugin copy {nested} and deployed {deployed} both load "
            "(the legacy copy loads in addition)"
        )
        if not ctx.force:
            continue
        if backup_root is None:
            stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            backup_root = scope_root / f"petfish-legacy-backup-{stamp}"
        target = backup_root / name
        nested_targets = [f"./.opencode/plugin/{name}", f".opencode/plugin/{name}"]
        matched = _matched_plugin_entries(config_file, nested_targets)
        if _rename_path(nested, target, scope_root=scope_root, global_dirs=ctx.global_dirs):
            record = {
                "from": _norm_rel(_path_rel_to_target(nested, scope_root)),
                "to": _norm_rel(_path_rel_to_target(target, scope_root)),
                "tuple": matched[0] if matched else None,
            }
            if record not in ctx.legacy_nested_moved:
                ctx.legacy_nested_moved.append(record)
            _remove_plugin_targets_from_config(config_file, nested_targets, ctx)
            moved += 1
    if backup_root is not None and backup_root.is_dir():
        log(f"    ↻ Legacy plugin copies moved to {backup_root}")
    return moved


# ---------------------------------------------------------------------------
# Phase 2: MCP server deployment
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Phase 2: Instruction translation for secondary platforms
# ---------------------------------------------------------------------------
PLATFORM_HEADERS: dict[str, str] = {
    "claude": "# CLAUDE.md — PEtFiSh Agent Instructions\n\n> Auto-generated from AGENTS.md by PEtFiSh installer.\n\n",
    "codex": "# AGENTS.md — PEtFiSh Agent Instructions\n\n> Auto-generated from AGENTS.md by PEtFiSh installer.\n\n",
    "copilot": "# GitHub Copilot Instructions — PEtFiSh Agent Instructions\n\n> Auto-generated from AGENTS.md by PEtFiSh installer.\n\n",
    "windsurf": "# Windsurf Rules — PEtFiSh Agent Instructions\n\n> Auto-generated from AGENTS.md by PEtFiSh installer.\n\n",
}


def translate_rename_with_header(src_content: str, platform_name: str) -> str:
    """Prepend platform-specific header and copy content."""
    header = PLATFORM_HEADERS.get(platform_name, "")
    return header + src_content


def translate_wrap_as_mdc(src_content: str) -> str:
    """Wrap content in Cursor .mdc format."""
    return f"---\ndescription: PEtFiSh Agent Instructions\nalwaysApply: true\n---\n\n{src_content}\n"


def condense_content(content: str, max_tokens: int) -> str:
    """Approximate token counting (1 token ≈ 4 chars) and trim if needed."""
    max_chars = max_tokens * 4
    if len(content) <= max_chars:
        return content
    return content[:max_chars] + "\n\n... (content truncated to fit token limit)"


def translate_instructions(
    src_agents: Path,
    target: Path,
    platform_name: str,
    platforms_data: dict,
    force: bool,
    ctx: "CollisionContext | None" = None,
):
    """Translate AGENTS.md instructions for secondary platforms.

    With ``ctx`` the generated file goes through the single-file collision
    policy and is recorded for ownership-driven uninstall (D16); the generated
    (translated/merged) content is unchanged.
    """
    plat_info = platforms_data.get("platforms", {}).get(platform_name, {})
    translation = plat_info.get("instructions_translation")
    if not translation:
        return

    if not src_agents.is_file():
        return

    src_content = src_agents.read_text(encoding="utf-8")
    method = translation.get("method", "")
    target_rel = translation.get("target", "")

    if not target_rel or not method:
        return

    dst_file = target / target_rel

    if method == "rename_with_header":
        translated = translate_rename_with_header(src_content, platform_name)
    elif method == "wrap_as_mdc":
        translated = translate_wrap_as_mdc(src_content)
    else:
        return

    # Apply condensation if platform has token limit
    condense_cfg = plat_info.get("condense")
    if condense_cfg:
        max_tokens = condense_cfg.get("max_tokens", 0)
        if max_tokens > 0:
            translated = condense_content(translated, max_tokens)

    if ctx is not None:
        _install_text(translated, dst_file, ctx.rel(dst_file), ctx)
        return

    _install_text(
        translated,
        dst_file,
        _path_rel_to_target(dst_file, target),
        _legacy_ctx(target, force=force),
    )


# ---------------------------------------------------------------------------
# List packs
# ---------------------------------------------------------------------------
def list_packs(offline: bool = False, github_token: str | None = None):
    """List all available packs."""
    packs = find_all_packs()

    # Remote mode: no local packs/ dir. Try downloading core repo to discover
    # core packs before falling through to market index query.
    if not packs and not offline:
        core_root = _ensure_core_repo_extracted(github_token=github_token)
        if core_root:
            for subdir in ("core", "optional"):
                base = core_root / "packs" / subdir
                if base.is_dir():
                    for child in sorted(base.iterdir()):
                        if child.is_dir() and (child / "pack-manifest.json").is_file():
                            if child.name not in packs:
                                packs.append(child.name)

    # When online, also query market for packs not present locally
    market_packs: list[dict] = []
    if not offline:
        raw = fetch_url_with_mirrors(MARKET_INDEX_URL, timeout=10, github_token=github_token)
        if raw:
            try:
                data = json.loads(raw)
                for pack in data.get("packs", []):
                    if pack.get("name") not in packs:
                        market_packs.append(pack)
            except (json.JSONDecodeError, ValueError):
                pass

    if not packs and not market_packs:
        banner("No packs found. Are you running from a cloned repo?")
        return

    total = len(packs) + len(market_packs)
    banner(f"Available packs ({total}):")
    for pack_name in packs:
        pack_dir = find_pack_dir(pack_name)
        manifest = load_manifest(pack_dir) if pack_dir else None
        version = manifest.get("version", "?") if manifest else "?"
        desc = manifest.get("description", "") if manifest else ""
        # Find alias
        alias = ""
        for a, n in ALIASES.items():
            if n == pack_name and not a.startswith("fish-"):
                alias = f" (alias: {a})"
                break
        core_tag = " [core]" if is_core_pack(pack_name) else ""
        print(f"  {bold(pack_name)}{core_tag} v{version}{alias}")
        if desc:
            print(f"    {desc[:80]}")

    for pack in market_packs:
        name = pack.get("name", "?")
        version = pack.get("version", "?")
        aliases = pack.get("alias", []) or pack.get("aliases", []) or []
        if isinstance(aliases, str):
            aliases = [aliases]
        alias_str = f" (alias: {', '.join(aliases)})" if aliases else ""
        print(f"  {bold(name)} [remote] v{version}{alias_str}")
        desc = pack.get("description", "")
        if desc:
            print(f"    {desc[:80]}")


# ---------------------------------------------------------------------------
# Platform detection display
# ---------------------------------------------------------------------------
def show_detection(target: Path, platforms_data: dict):
    """Detect and display platform for target."""
    detected = detect_platform(target, platforms_data)
    display = platforms_data.get("platforms", {}).get(detected, {}).get(
        "display_name", detected
    )
    banner(f"Detected platform: {display} ({detected})")
    plat_dirs = get_platform_dirs(detected, platforms_data, False, target)
    print(f"  Skills:    {plat_dirs.get('skills_dir', 'N/A')}")
    print(f"  Commands:  {plat_dirs.get('commands_dir', 'N/A')}")
    print(f"  Agents:    {plat_dirs.get('agents_dir', 'N/A')}")
    print(f"  Config:    {plat_dirs.get('config_file', 'N/A')}")
    print(f"  Rules:     {plat_dirs.get('rules_dir', 'N/A')}")


# ---------------------------------------------------------------------------
# Core install pipeline
# ---------------------------------------------------------------------------
def _plan_dest(value, target: Path) -> Path | None:
    if value is None or value == "":
        return None
    path = Path(value)
    return path if path.is_absolute() else Path(target) / path


def _rules_file_content(agents_src: Path) -> str:
    content = Path(agents_src).read_text(encoding="utf-8")
    content = re.sub(r"^<!-- BEGIN pack: .+? -->$\n?", "", content, flags=re.MULTILINE)
    content = re.sub(r"^<!-- END pack: .+? -->$\n?", "", content, flags=re.MULTILINE)
    return content.strip() + "\n"


def _translation_target(pack_dir: Path, plat_name: str, platforms_data: dict | None):
    info = (platforms_data or {}).get("platforms", {}).get(plat_name, {})
    translation = info.get("instructions_translation")
    if not translation:
        return None
    method = translation.get("method", "")
    target_rel = translation.get("target", "")
    if method not in ("rename_with_header", "wrap_as_mdc") or not target_rel:
        return None
    agents_src = Path(pack_dir) / "AGENTS.md"
    if not agents_src.is_file():
        return None
    return agents_src, target_rel


def _opencode_global_rel(target_rel: str) -> str:
    """Map a workspace ``.opencode/...`` path to the global config-root path."""
    rel = _norm_rel(target_rel)
    if rel.startswith(".opencode/"):
        return rel[len(".opencode/"):]
    return rel


def _plan_pack_ops(
    *,
    pack_dir: Path,
    target: Path,
    plat_dirs: dict,
    manifest: dict,
    pack_name: str,
    plat_name: str,
    platforms_data: dict | None,
    use_global: bool,
    skill_filter: list[str] | None,
    force: bool,
    ctx: "CollisionContext",
    source_root: Path | None = None,
    default_agent: str | None = None,
    runtime: str = "v1",
) -> list[dict]:
    """D49: the only place that decides what a pack does.

    Returns ordered ops: ``{kind, phase, source, dest, rel, required, content,
    payload, name}``. Kinds: ``tree``, ``file``, ``config``,
    ``register_plugins``, ``hooks_settings``, ``instructions_section``.

    ``runtime`` selects the plugin layout: ``"v1"`` (default, byte-identical to
    the historical behaviour) or ``"v2"`` (``petfish-plugins/v2/<name>/index.ts``
    plus a ``"plugins"`` config array; nothing under ``plugin/``).
    """
    source_root = Path(source_root or SCRIPT_ROOT)
    target = Path(target)
    pack_dir = Path(pack_dir)
    pack_oc = pack_dir / ".opencode"
    runtime = runtime if runtime in VALID_OPENCODE_RUNTIMES else "v1"
    src_plugin = (
        _resolve_src_plugin_dir(source_root) if plat_name == "opencode" else None
    )
    ops: list[dict] = []

    def add(kind, phase, *, source=None, dest=None, rel=None, required=False,
            content=None, payload=None, name=None):
        ops.append({
            "kind": kind,
            "phase": phase,
            "source": Path(source) if source is not None else None,
            "dest": Path(dest) if dest is not None else None,
            "rel": rel,
            "required": bool(required),
            "content": content,
            "payload": payload or {},
            "name": name,
        })

    def note(message: str) -> None:
        """F5: record a malformed manifest entry for pre-flight instead of skipping."""
        if message not in ctx.plan_findings:
            ctx.plan_findings.append(message)

    selected = set(skill_filter) if skill_filter else None
    skills_dir = plat_dirs.get("skills_dir")
    commands_dir = plat_dirs.get("commands_dir")
    agents_dir = plat_dirs.get("agents_dir")

    # Phase 1: skills / commands / agents
    for entry in manifest.get("skills") or []:
        name = entry.get("name") if isinstance(entry, dict) else entry
        if not isinstance(name, str) or not name:
            note(f"invalid skill entry: {entry!r}")
            continue
        if selected is not None and name not in selected:
            continue
        dest = Path(skills_dir) / name if skills_dir else None
        if dest is None:
            continue
        add("tree", 1, source=pack_oc / "skills" / name, dest=dest,
            rel=ctx.rel(dest), name=name)
    for entry in manifest.get("commands") or []:
        name = entry.get("name") if isinstance(entry, dict) else entry
        if not isinstance(name, str) or not name:
            note(f"invalid command entry: {entry!r}")
            continue
        src = pack_oc / "commands" / f"{name}.md"
        if not src.is_file():
            src = pack_oc / "commands" / name
        dest = Path(commands_dir) / src.name if commands_dir else None
        if dest is None:
            continue
        add("file", 1, source=src, dest=dest, rel=ctx.rel(dest), name=name)
    for entry in manifest.get("agents") or []:
        name = entry.get("name") if isinstance(entry, dict) else entry
        if not isinstance(name, str) or not name:
            note(f"invalid agent entry: {entry!r}")
            continue
        if agents_dir is None:
            continue
        dir_form = pack_oc / "agents" / name
        flat_form = pack_oc / "agents" / f"{name}.md"
        if dir_form.is_dir() and flat_form.is_file():
            note(f"agent {name}: both directory and flat file exist")
        if dir_form.is_dir():
            dest = Path(agents_dir) / name
            add("tree", 1, source=dir_form, dest=dest, rel=ctx.rel(dest), name=name)
        elif flat_form.is_file():
            dest = Path(agents_dir) / f"{name}.md"
            add("file", 1, source=flat_form, dest=dest, rel=ctx.rel(dest), name=name)
        else:
            note(f"agent {name}: source missing")

    # Phase 2: L1 rules (workspace) plus legacy entrypoints and their lib tree.
    # Unit 2a: in global scope the same legacy entrypoints and lib assets deploy
    # under the OpenCode global config root; the workspace-only L1 rules files
    # are skipped.
    if plat_name == "opencode" and pack_name in L1_PACK_MAP:
        if not use_global:
            agents_src = pack_dir / "AGENTS.md"
            if agents_src.is_file():
                l1_name = L1_PACK_MAP[pack_name]
                content = _rules_file_content(agents_src)
                dest = target / ".opencode" / "agents-rules" / l1_name
                add("file", 2, dest=dest, rel=ctx.rel(dest), content=content)
            extra_rules = pack_oc / "agents-rules"
            if extra_rules.is_dir():
                for rule in sorted(extra_rules.glob("*.md")):
                    if rule.is_file():
                        dest = target / ".opencode" / "agents-rules" / rule.name
                        add("file", 2, source=rule, dest=dest, rel=ctx.rel(dest))
        src_plugin = _resolve_src_plugin_dir(source_root)
        if src_plugin is not None:
            if runtime == "v2":
                v2_root = _v2_plugin_root(Path(ctx.scope_root), use_global)
                entrypoints = _legacy_entrypoints_v2(src_plugin, pack_name, manifest)
                for src in entrypoints:
                    name = src.parent.name
                    dest = v2_root / "v2" / name / "index.ts"
                    add("file", 2, source=src, dest=dest, rel=ctx.rel(dest))
                if any(_entrypoint_imports_lib_v2(src) for src in entrypoints):
                    src_lib = src_plugin / "lib"
                    for src in _iter_plugin_asset_files(src_lib, exclude_v2=True):
                        rel_in = src.relative_to(src_lib)
                        dest = v2_root / "lib" / rel_in
                        add("file", 2, source=src, dest=dest, rel=ctx.rel(dest),
                            required=True)
            else:
                plugin_root = (
                    Path(ctx.scope_root) / "plugin"
                    if use_global
                    else target / ".opencode" / "plugin"
                )
                entrypoints = _legacy_entrypoints(src_plugin, pack_name, manifest)
                for src in entrypoints:
                    dest = plugin_root / src.name
                    add("file", 2, source=src, dest=dest, rel=ctx.rel(dest))
                if any(_entrypoint_imports_lib(src) for src in entrypoints):
                    src_lib = src_plugin / "lib"
                    for src in _iter_plugin_asset_files(src_lib, exclude_v2=True):
                        rel_in = src.relative_to(src_lib)
                        dest = plugin_root / "lib" / rel_in
                        add("file", 2, source=src, dest=dest, rel=ctx.rel(dest),
                            required=True)

    # Phase 3: MCP server directories plus manifest plugins and their sibling lib
    # trees. Global scope deploys manifest plugins + lib here and its MCP dirs +
    # config in Phase 5 (D55). In v2 mode the manifest ``plugins_v2`` channel is
    # used instead of the v1 ``plugins`` channel (nothing under ``plugin/``).
    if plat_name == "opencode":
        if not use_global:
            src_mcp = pack_oc / "mcp"
            if src_mcp.is_dir():
                for mcp_dir in sorted(src_mcp.iterdir()):
                    if not mcp_dir.is_dir() or _should_skip_copy(mcp_dir):
                        continue
                    dest = target / ".opencode" / "mcp" / mcp_dir.name
                    add("tree", 3, source=mcp_dir, dest=dest, rel=ctx.rel(dest),
                        required=True)
        if runtime == "v2":
            v2_root = _v2_plugin_root(Path(ctx.scope_root), use_global)
            v2_names = _manifest_plugin_names(manifest)
            for name in v2_names:
                src = pack_oc / "plugin" / "v2" / name / "index.ts"
                dest = v2_root / "v2" / name / "index.ts"
                add("file", 3, source=src, dest=dest, rel=ctx.rel(dest))
            src_lib = pack_oc / "plugin" / "lib"
            if v2_names and src_lib.is_dir():
                for asset in _iter_plugin_asset_files(src_lib):
                    rel_in = asset.relative_to(src_lib)
                    dest = v2_root / "lib" / rel_in
                    add("file", 3, source=asset, dest=dest,
                        rel=ctx.rel(dest), required=True)
        else:
            # Manifest plugins + their sibling lib trees
            seen_libs: set[tuple[str, str]] = set()
            for entry in manifest.get("plugins") or []:
                try:
                    source_rel, target_rel, _options = _normalize_plugin_entry(entry)
                except ValueError:
                    note(f"invalid plugin entry: {entry!r}")
                    continue
                src = pack_dir / source_rel
                if use_global:
                    # Same relative plugin/lib layout as the workspace: the shipped
                    # plugins import "./lib/<name>", so lib sits beside the plugin.
                    dest = Path(ctx.scope_root) / _opencode_global_rel(target_rel)
                else:
                    dest = target / target_rel
                add("file", 3, source=src, dest=dest, rel=ctx.rel(dest))
                src_lib = src.parent / "lib"
                if src_lib.is_dir():
                    dst_lib = dest.parent / "lib"
                    key = (str(src_lib.resolve()), str(dst_lib.resolve()))
                    if key not in seen_libs:
                        seen_libs.add(key)
                        for asset in _iter_plugin_asset_files(src_lib):
                            rel_in = asset.relative_to(src_lib)
                            asset_dest = dst_lib / rel_in
                            add("file", 3, source=asset, dest=asset_dest,
                                rel=ctx.rel(asset_dest), required=True)

    # Phase 3.5: Claude hook files + settings
    if plat_name == "claude" and not use_global:
        src_hooks = pack_dir / ".claude" / "hooks"
        if src_hooks.is_dir():
            for hook in sorted(src_hooks.iterdir()):
                if hook.is_file() and not _should_skip_copy(hook):
                    dest = target / ".claude" / "hooks" / hook.name
                    add("file", 3.5, source=hook, dest=dest, rel=ctx.rel(dest))
        settings = target / ".claude" / "settings.json"
        add("hooks_settings", 3.5, dest=settings, rel=ctx.rel(settings),
            required=False)

    # Phase 4: AGENTS.md instructions section
    agents_src = pack_dir / "AGENTS.md"
    instructions_file = plat_dirs.get("instructions_file")
    if agents_src.is_file() and instructions_file and not use_global:
        inst_path = _plan_dest(instructions_file, target)
        if plat_name == "opencode" and pack_name in L1_PACK_MAP:
            add("instructions_section", 4, dest=inst_path,
                rel=ctx.rel(inst_path) if inst_path else None,
                payload={"mode": "remove", "pack_name": pack_name,
                         "legacy_names": manifest.get("legacy_names") or []})
        else:
            add("instructions_section", 4, source=agents_src, dest=inst_path,
                rel=ctx.rel(inst_path) if inst_path else None,
                payload={"mode": "merge", "pack_name": pack_name,
                         "manifest": manifest})

    # Phase 5: config write + plugin registration (workspace and global)
    config_file_rel = plat_dirs.get("config_file")
    example = pack_dir / "opencode.example.json"
    example_data: dict = {}
    example_plugins: list = []
    if example.is_file():
        try:
            parsed_example = json.loads(example.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            parsed_example = {}
        if not isinstance(parsed_example, dict):
            note("opencode.example.json: not a JSON object")
            parsed_example = {}
        example_data = parsed_example
        example_plugins = example_data.get("plugin") or []

    v2_specs = (
        _pack_v2_plugin_specs(
            pack_dir, manifest, src_plugin, pack_name,
            getattr(ctx, "runtime_plugin_options", {}) or {},
        )
        if (plat_name == "opencode" and runtime == "v2")
        else []
    )

    if plat_name == "opencode" and use_global:
        scope_root = Path(ctx.scope_root)
        global_config = scope_root / "opencode.json"
        # D55: global MCP server directories (REQUIRED trees).
        src_mcp = pack_oc / "mcp"
        if src_mcp.is_dir():
            for mcp_dir in sorted(src_mcp.iterdir()):
                if not mcp_dir.is_dir() or _should_skip_copy(mcp_dir):
                    continue
                mcp_dest = scope_root / "mcp" / mcp_dir.name
                add("tree", 3, source=mcp_dir, dest=mcp_dest,
                    rel=ctx.rel(mcp_dest), required=True)
        mcp_defs: dict = {}
        example_mcp = example_data.get("mcp")
        if isinstance(example_mcp, dict) and example_mcp:
            uv = _uv_executable()
            if uv is None:
                note("uv not found; install uv or run the bootstrap script")
            else:
                mcp_defs = _global_mcp_definitions(example_mcp, scope_root, uv)
        if mcp_defs:
            add("config", 5, dest=global_config, rel=ctx.rel(global_config),
                payload={"global": True, "global_mcp": mcp_defs,
                         "owned_servers": set(ctx.mcp_servers_owned_scope),
                         "skip_example_plugins": runtime == "v2"})
        if runtime == "v2":
            v2_root = _v2_plugin_root(scope_root, use_global)
            v2_entries = _v2_registration_entries(v2_specs, v2_root, use_global)
            for item in v2_entries:
                ctx.shipped_plugin_targets.add(item["package"])
            if v2_entries:
                add("register_plugins", 5, dest=global_config,
                    rel=ctx.rel(global_config),
                    payload={"key": "plugins", "entries": v2_entries,
                             "target_root": scope_root, "runtime": "v2"})
        else:
            # D53: register only plugins that need options, always with a leading "./".
            tuples: list = []
            for entry in _collect_plugin_entries(example_plugins, manifest, pack_name):
                plugin_target = entry[0] if isinstance(entry, list) else entry
                shipped = "./" + _opencode_global_rel(plugin_target)
                ctx.shipped_plugin_targets.add(shipped)
                if isinstance(entry, list) and len(entry) >= 2 and isinstance(entry[1], dict):
                    tuples.append([shipped, entry[1]])
            if tuples:
                add("register_plugins", 5, dest=global_config,
                    rel=ctx.rel(global_config),
                    payload={"entries": tuples, "target_root": scope_root})
        if default_agent is not None:
            add("set_default_agent", 5, dest=global_config,
                rel=ctx.rel(global_config),
                payload={"name": default_agent})
    elif plat_name == "opencode" and config_file_rel:
        dst_config = _plan_dest(config_file_rel, target)
        if example.is_file():
            prior_owned: set[str] = set(ctx.mcp_servers_owned_scope)
            skills_dir_str = str(skills_dir) if skills_dir else ".opencode/skills"
            if skills_dir and str(skills_dir).startswith(str(target)):
                skills_dir_str = str(Path(skills_dir).relative_to(target))
            add("config", 5, source=example, dest=dst_config,
                rel=ctx.rel(dst_config) if dst_config else None,
                payload={"skills_dir": skills_dir_str,
                         "owned_servers": prior_owned,
                         "skip_example_plugins": runtime == "v2"})
        if runtime == "v2":
            v2_root = _v2_plugin_root(Path(ctx.scope_root), use_global)
            v2_entries = _v2_registration_entries(v2_specs, v2_root, use_global)
            for item in v2_entries:
                ctx.shipped_plugin_targets.add(item["package"])
            if v2_entries and dst_config is not None:
                add("register_plugins", 5, dest=dst_config,
                    rel=ctx.rel(dst_config),
                    payload={"key": "plugins", "entries": v2_entries,
                             "target_root": target, "runtime": "v2"})
        else:
            entries = _collect_plugin_entries(example_plugins, manifest, pack_name)
            for entry in entries:
                plugin_target = entry[0] if isinstance(entry, list) else entry
                ctx.shipped_plugin_targets.add(_norm_rel(plugin_target))
            if entries and dst_config is not None:
                add("register_plugins", 5, dest=dst_config,
                    rel=ctx.rel(dst_config),
                    payload={"entries": entries, "target_root": target})
        if default_agent is not None and dst_config is not None:
            add("set_default_agent", 5, dest=dst_config,
                rel=ctx.rel(dst_config), payload={"name": default_agent})

    # Phase 6: translated instructions for secondary platforms
    if plat_name != "opencode" and not use_global and platforms_data and instructions_file:
        translation = _translation_target(pack_dir, plat_name, platforms_data)
        if translation is not None:
            _agents_src, target_rel = translation
            dest = _plan_dest(target_rel, target)
            inst_path = _plan_dest(instructions_file, target)
            add("file", 6, source=_agents_src, dest=dest,
                rel=ctx.rel(dest) if dest else None,
                payload={"translate": True, "plat_name": plat_name,
                         "platforms_data": platforms_data,
                         "installed_instructions": inst_path})

    return ops


def _raw_rel_for_check(rel: str):
    """Return *rel* for escape checks, or None for absolute platform paths.

    Destinations built from the platform's configured (absolute) directories
    are legitimate; the resolved containment check still applies. Manifest
    targets that are relative (including ``..``) are returned so they are
    rejected explicitly.
    """
    if not rel:
        return None
    text = str(rel).replace("\\", "/")
    if text.startswith("/") or text.startswith("//") or re.match(r"^[A-Za-z]:", text):
        return None
    return rel


def _config_key_shape_finding(path, key: str, expected: type) -> list[str]:
    """G1: an existing key the pack will write must already have the right type."""
    path = Path(path)
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return []
    if not isinstance(data, dict) or key not in data:
        return []
    value = data.get(key)
    if isinstance(value, expected):
        return []
    found = "null" if value is None else type(value).__name__
    want = "list" if expected is list else "object"
    return [f"{path.name}: {key!r} must be a JSON {want}, found {found}"]


def _strict_json_object_finding(path, label: str) -> list[str]:
    """F11: require an object-shaped strict-JSON file (report, never crash)."""
    path = Path(path)
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        return [f"{label}: cannot be parsed as strict JSON ({type(exc).__name__})"]
    if not isinstance(data, dict):
        return [f"{label}: must be a JSON object (got {type(data).__name__})"]
    return []


def _preflight_pack_plan(
    plan: list[dict],
    ctx: "CollisionContext",
    *,
    target: Path,
    scope_root: Path,
    global_dirs: list[Path],
    plat_dirs: dict,
) -> list[str]:
    """D49: validate exactly what the plan will do; return blocking findings."""
    findings: list[str] = list(dict.fromkeys(ctx.plan_findings))
    for op in plan:
        kind = op["kind"]
        src = op.get("source")
        dest = op.get("dest")
        rel = op.get("rel") or (ctx.rel(dest) if dest else "")
        payload = op.get("payload") or {}
        if kind in ("tree", "file"):
            if src is not None and not Path(src).exists():
                findings.append(f"{rel or src}: source missing")
            if dest is not None:
                pf_find = _symlink_finding(
                    Path(dest), _raw_rel_for_check(rel), scope_root, global_dirs,
                    op.get("required", False), ctx.force,
                )
                if pf_find:
                    findings.append(pf_find)
            if kind == "tree" and src is not None and dest is not None and Path(src).is_dir():
                files = list(_iter_tree_files(src))
                if files:
                    findings.extend(
                        _preflight_tree(files, Path(src), Path(dest), rel,
                                        op["required"], ctx)
                    )
            elif kind == "file" and dest is not None and src is not None:
                if op.get("content") is None and not payload.get("translate"):
                    findings.extend(
                        _preflight_single(Path(src), Path(dest), rel,
                                          op["required"], ctx)
                    )
        elif kind == "config":
            if src is not None:
                findings.extend(
                    _strict_json_object_finding(src, "opencode.example.json")
                )
            if dest is not None:
                findings.extend(
                    _strict_json_object_finding(dest, Path(dest).name)
                )
                # G1: if this op writes `mcp`, the existing value must be an object.
                writes_mcp = bool(payload.get("global_mcp")) if payload.get("global") else False
                if not payload.get("global") and src is not None and Path(src).is_file():
                    try:
                        example_obj = json.loads(Path(src).read_text(encoding="utf-8"))
                    except (json.JSONDecodeError, OSError):
                        example_obj = None
                    if isinstance(example_obj, dict):
                        writes_mcp = isinstance(example_obj.get("mcp"), dict) and bool(
                            example_obj.get("mcp")
                        )
                if writes_mcp:
                    findings.extend(_config_key_shape_finding(dest, "mcp", dict))
                pf_find = _symlink_finding(
                    Path(dest), _raw_rel_for_check(rel), scope_root, global_dirs,
                    op.get("required", False), ctx.force,
                )
                if pf_find:
                    findings.append(pf_find)
        elif kind == "register_plugins":
            # F5(c): the registration destination is a config file; validate it
            # strictly in pre-flight (a register-only pack must not crash).
            if dest is not None:
                findings.extend(
                    _strict_json_object_finding(dest, Path(dest).name)
                )
                # G1: never coerce an existing plugin key to a list. Both the v1
                # `plugin` and v2 `plugins` keys must be absent-or-list.
                findings.extend(_config_key_shape_finding(dest, "plugin", list))
                findings.extend(_config_key_shape_finding(dest, "plugins", list))
                pf_find = _symlink_finding(
                    Path(dest), _raw_rel_for_check(rel), scope_root, global_dirs,
                    op.get("required", False), ctx.force,
                )
                if pf_find:
                    findings.append(pf_find)
        elif kind == "set_default_agent":
            if dest is not None:
                findings.extend(
                    _strict_json_object_finding(dest, Path(dest).name)
                )
                pf_find = _symlink_finding(
                    Path(dest), _raw_rel_for_check(rel), scope_root, global_dirs,
                    op.get("required", False), ctx.force,
                )
                if pf_find:
                    findings.append(pf_find)
        elif kind == "hooks_settings":
            if dest is not None:
                findings.extend(
                    _strict_json_object_finding(dest, Path(dest).name)
                )
                pf_find = _symlink_finding(
                    Path(dest), _raw_rel_for_check(rel), scope_root, global_dirs,
                    op.get("required", False), ctx.force,
                )
                if pf_find:
                    findings.append(pf_find)
        elif kind == "instructions_section":
            if src is not None and not Path(src).exists():
                findings.append(f"{rel or src}: source missing")
            if dest is not None:
                pf_find = _symlink_finding(
                    Path(dest), _raw_rel_for_check(rel), scope_root, global_dirs,
                    op.get("required", False), ctx.force,
                )
                if pf_find:
                    findings.append(pf_find)
    return list(dict.fromkeys(findings))


def _as_path(value) -> Path | None:
    """Narrow a plan field (``Path``/``str``/``None``) to a ``Path`` (B15)."""
    if isinstance(value, Path):
        return value
    if isinstance(value, str) and value:
        return Path(value)
    return None


def _execute_pack_plan(
    plan: list[dict],
    ctx: "CollisionContext",
    *,
    target: Path,
    scope_root: Path,
    global_dirs: list[Path],
    plat_dirs: dict,
    skill_filter: list[str] | None,
    force: bool,
    executed: list | None = None,
    kinds: "set[str] | None" = None,
) -> bool:
    """D49: execute the plan in phase order; append (kind, dest) when executed.

    ``kinds`` (optional) limits execution to a subset of op kinds; the migration
    transaction uses it to perform the file-writing phase and the config-writing
    phase separately.
    """
    if executed is None:
        executed = []
    for op in sorted(plan, key=lambda item: item["phase"]):
        kind = op["kind"]
        if kinds is not None and kind not in kinds:
            continue
        op_src = _as_path(op.get("source"))
        op_dest = _as_path(op.get("dest"))
        rel = op.get("rel") or ""
        payload = op.get("payload") or {}
        if kind == "tree":
            if op_src is None or op_dest is None:
                continue
            ok = _install_tree(op_src, op_dest, rel, op["required"], ctx)
            if not ok and op["required"]:
                return False
        elif kind == "file":
            if op_dest is None:
                continue
            if op.get("content") is not None:
                decision = _install_text(op["content"], op_dest, rel, ctx)
                if op["required"] and decision not in {
                    "write", "overwrite", "force", "identical",
                }:
                    return False
            elif payload.get("translate"):
                installed = _as_path(payload.get("installed_instructions"))
                src_agents = (
                    installed
                    if installed is not None and installed.is_file()
                    else op_src
                )
                if src_agents is None:
                    continue
                translate_instructions(
                    src_agents, Path(target), payload["plat_name"],
                    payload["platforms_data"], force, ctx=ctx,
                )
            else:
                if op_src is None:
                    continue
                decision = _install_file(op_src, op_dest, rel,
                                         op["required"], ctx)
                if op["required"] and decision not in {
                    "write", "overwrite", "force", "identical",
                }:
                    return False
        elif kind == "config":
            if op_dest is None:
                continue
            if payload.get("global"):
                _result, added = merge_global_config(
                    op_dest, payload.get("global_mcp") or {}, force, ctx,
                )
                ctx.mcp_servers_added.update(added)
            elif op_src is not None:
                result, added = merge_opencode_json(
                    op_src, op_dest, force,
                    payload.get("skills_dir", ".opencode/skills"),
                    ctx=ctx, owned_servers=payload.get("owned_servers") or set(),
                    register_example_plugins=not payload.get("skip_example_plugins"),
                )
                ctx.mcp_servers_added.update(added)
            else:
                continue
        elif kind == "register_plugins":
            if op_dest is None:
                continue
            if payload.get("key") == "plugins":
                register_plugins_v2_in_config(
                    op_dest, payload.get("entries") or [], ctx=ctx,
                    target_root=payload.get("target_root"),
                )
            else:
                register_plugins_in_config(
                    op_dest, payload.get("entries") or [], ctx=ctx,
                    target_root=payload.get("target_root"),
                )
        elif kind == "set_default_agent":
            if op_dest is None:
                continue
            set_default_agent_in_config(op_dest, payload.get("name", ""), ctx)
        elif kind == "hooks_settings":
            if op_dest is None:
                continue
            merge_claude_hooks(op_dest, ctx)
        elif kind == "instructions_section":
            if payload.get("mode") == "remove":
                if op_dest is not None and op_dest.is_file():
                    _remove_inline_section(
                        op_dest, payload.get("pack_name", ctx.pack_name),
                        payload.get("legacy_names") or [],
                    )
            else:
                if op_src is None or op_dest is None:
                    continue
                merge_agents_md(
                    op_src, op_dest, payload.get("pack_name", ctx.pack_name),
                    force, payload.get("manifest"), ctx=ctx,
                )
        executed.append((kind, op_dest))
    return True


def install_single_pack(
    pack_name: str,
    target: Path,
    plat_dirs: dict,
    force: bool,
    reg_path: Path,
    registry: dict,
    plat_name: str = "opencode",
    platforms_data: dict | None = None,
    use_global: bool = False,
    offline: bool = False,
    github_token: str | None = None,
    skill_filter: list[str] | None = None,
    upgrade: bool = False,
    explicit_upgrade: bool = False,
    default_agent: str | None = None,
    runtime: str | None = None,
) -> bool:
    """Install a single pack. Returns True on success.

    ``runtime`` is the effective OpenCode runtime for this scope; when omitted it
    follows the runtime recorded in the registry (default ``"v1"``).
    """
    if runtime not in VALID_OPENCODE_RUNTIMES:
        runtime = recorded_opencode_runtime(registry)
    # Find pack directory (with market fallback)
    pack_dir = find_pack_dir_enhanced(pack_name, offline=offline, github_token=github_token)
    if pack_dir is None:
        # Check if it's a remote-only pack
        packs_root = SCRIPT_ROOT / "packs"
        if not packs_root.is_dir():
            log_warn(f"Pack '{pack_name}' not resolvable (no local packs/ dir and remote lookup failed). Skipping.")
            return False
        log_warn(f"Pack '{pack_name}' not found locally. Skipping.")
        return False

    # Load manifest
    manifest = load_manifest(pack_dir)
    if manifest is None:
        log_error(f"No pack-manifest.json in {pack_dir}")
        return False

    source_ver = manifest.get("version", "0.0.0")
    legacy_names = manifest.get("legacy_names", [])

    # D51: one registry transaction owns the previous entry (seed) and the commit.
    txn = RegistryTxn(reg_path, registry)

    # Check installed version (previous-entry seed via the transaction)
    existing = txn.entry(pack_name)
    installed_ver = existing.get("version") if isinstance(existing, dict) else None
    ver_status = compare_versions(installed_ver, source_ver, legacy_names, registry)

    if explicit_upgrade:
        # D25: explicit --upgrade bypasses the version gate (same version still
        # proceeds). D28: an older source is a warning, not a stop.
        if installed_ver:
            try:
                if parse_semver(source_ver) < parse_semver(installed_ver):
                    log_warn(
                        f"WARNING: {pack_name}: source {source_ver} is older than "
                        f"installed {installed_ver}"
                    )
            except (ValueError, TypeError):
                pass
        upgrade = True
    else:
        # F2: with --skill, adding skills to an already-installed pack is valid —
        # do not early-return on "same" version
        if ver_status == "same" and not force and not skill_filter:
            if isinstance(existing, dict) and existing.get("incomplete"):
                # B4: a retry must finish and clear the incomplete flag, even at
                # the same version.
                log_warn(f"{pack_name}: resuming an incomplete install")
                upgrade = True
            else:
                log_warn(f"{pack_name} v{source_ver} already installed (use --force to reinstall)")
                return True  # Not an error

        if ver_status == "newer":
            log_warn(f"{pack_name}: upgrading {installed_ver} -> {source_ver}")
            # Upgrade semantics, never implicit --force: owned files are refreshed,
            # unowned files are never clobbered (D3).
            upgrade = True

    # Perform installation
    banner(f"Installing {pack_name} v{source_ver} ...")

    # Unit 1b: ownership context + legacy adoption + pre-flight (D2/D4/D7).
    scope_root = Path(reg_path).parent if use_global else Path(target)
    global_dirs = _configured_global_dirs(platforms_data)
    ctx = CollisionContext(scope_root, registry, pack_name, force=force, upgrade=upgrade)
    # D35: seed all registration/journal fields from the previous entry in every
    # mode, so an implicit upgrade or --force reinstall never erases ownership.
    if isinstance(existing, dict):
        ctx.mcp_servers_added.update(existing.get("mcp_servers_added") or [])
        ctx.mcp_servers_overwritten.update(existing.get("mcp_servers_overwritten") or [])
        ctx.plugins_added.extend(existing.get("plugins_added") or [])
        ctx.hooks_added.extend(existing.get("hooks_added") or [])
        for item in existing.get("config_keys_added") or []:
            if isinstance(item, dict) and isinstance(item.get("ptr"), str):
                ctx.config_keys_added[item["ptr"]] = str(item.get("sha256") or "")
            elif isinstance(item, str):
                ctx.config_keys_added[item] = ""
        ctx.config_containers_created.update(
            existing.get("config_containers_created") or []
        )
        ctx.config_file_created = bool(existing.get("config_file_created"))
        ctx.hooks_file_created = bool(existing.get("hooks_file_created"))
        ctx.hooks_object_created = bool(existing.get("hooks_object_created"))
        ctx.hooks_containers_created.update(
            existing.get("hooks_containers_created") or []
        )
        ctx.preexisting_identical.update(existing.get("preexisting_identical") or [])
        if "default_agent_previous" in existing:
            ctx.default_agent_previous = existing.get("default_agent_previous")
        existing_target = existing.get("default_agent_set")
        ctx.default_agent_set = existing_target if isinstance(existing_target, str) else None
        ctx.legacy_nested_moved.extend(existing.get("legacy_nested_moved") or [])
    # B8: ownership for server refresh is scope-wide (added + overwritten).
    scope_owned_servers: set[str] = set(ctx.mcp_servers_added) | set(
        ctx.mcp_servers_overwritten
    )
    for _other_entry in (registry.get("packs") or {}).values():
        if isinstance(_other_entry, dict):
            scope_owned_servers.update(_other_entry.get("mcp_servers_added") or [])
            scope_owned_servers.update(
                _other_entry.get("mcp_servers_overwritten") or []
            )
    ctx.mcp_servers_owned_scope = scope_owned_servers
    adopted: set[str] = set()
    if not use_global:
        adopted = _legacy_adoption_paths(
            existing if isinstance(existing, dict) else None,
            pack_dir,
            pack_name,
            manifest,
            scope_root,
        )
        for rel in adopted:
            ctx.index.add(rel)
            ctx.files.add(_norm_rel(rel))

    # D49: build, pre-flight and execute the single operation plan.
    plan = _plan_pack_ops(
        pack_dir=pack_dir,
        target=target,
        plat_dirs=plat_dirs,
        manifest=manifest,
        pack_name=pack_name,
        plat_name=plat_name,
        platforms_data=platforms_data,
        use_global=use_global,
        skill_filter=skill_filter,
        force=force,
        ctx=ctx,
        default_agent=default_agent,
        runtime=runtime,
    )
    if skill_filter:
        pack_skill_names = {
            (se.get("name", "") if isinstance(se, dict) else se)
            for se in manifest.get("skills") or []
        }
        for name in skill_filter:
            if name not in pack_skill_names:
                available = ", ".join(sorted(n for n in pack_skill_names if n)) or "none"
                log_error(
                    f"Skill '{name}' not found in this pack (available: {available})"
                )
    findings = _preflight_pack_plan(
        plan,
        ctx,
        target=target,
        scope_root=scope_root,
        global_dirs=global_dirs,
        plat_dirs=plat_dirs,
    )
    if findings:
        for finding in findings:
            log_error(finding)
        return False

    executed: list = []
    try:
        exec_ok = _execute_pack_plan(
            plan,
            ctx,
            target=target,
            scope_root=scope_root,
            global_dirs=global_dirs,
            plat_dirs=plat_dirs,
            skill_filter=skill_filter,
            force=force,
            executed=executed,
        )
    except Exception:
        # B4/D51: a write already happened; persist a superset-safe incomplete
        # entry through the transaction, then let the caller report the failure.
        _persist_incomplete_state(txn, ctx, pack_name, manifest)
        txn.commit()
        raise
    if not exec_ok:
        _persist_incomplete_state(txn, ctx, pack_name, manifest)
        txn.commit()
        return False

    if use_global and plat_name == "opencode":
        # D54: report (or, under --force, move) same-named legacy nested copies.
        _handle_legacy_nested_plugins(ctx, Path(scope_root) / "opencode.json")

    agents_dir_value = plat_dirs.get("agents_dir")
    commands_dir_value = plat_dirs.get("commands_dir")
    skills_dir_value = plat_dirs.get("skills_dir")
    agents_dir_path = Path(agents_dir_value) if agents_dir_value else None
    commands_dir_path = Path(commands_dir_value) if commands_dir_value else None
    skills_dir_path = Path(skills_dir_value) if skills_dir_value else None

    # F1: every installed/owned list is derived from successful write decisions
    # (``ctx.files``), never from the plan alone. A skipped path is recorded
    # nowhere, so it is never counted as owned and never overwritten later.
    def _present(rel_prefix) -> bool:
        prefix = _norm_rel(rel_prefix or "")
        return bool(prefix) and any(
            f == prefix or f.startswith(prefix + "/") for f in ctx.files
        )

    installed_skills = [
        op["name"]
        for op in plan
        if op["kind"] == "tree"
        and op["phase"] == 1
        and isinstance(op.get("name"), str)
        and skills_dir_path is not None
        and op.get("dest") is not None
        and Path(op["dest"]).parent == skills_dir_path
        and _present(op.get("rel"))
    ]
    installed_commands = [
        op["name"]
        for op in plan
        if op["kind"] == "file"
        and op["phase"] == 1
        and commands_dir_path is not None
        and op.get("dest") is not None
        and Path(op["dest"]).parent == commands_dir_path
        and _norm_rel(op.get("rel") or "") in ctx.files
    ]
    installed_agents: list = []
    owned_agent_paths: list = []
    for op in plan:
        if op["phase"] != 1 or agents_dir_path is None or op.get("dest") is None:
            continue
        if Path(op["dest"]).parent != agents_dir_path:
            continue
        rel = op.get("rel")
        present = _present(rel) if op["kind"] == "tree" else (
            _norm_rel(rel or "") in ctx.files
        )
        if present:
            installed_agents.append(op["name"])
            owned_agent_paths.append(rel)
    installed_plugins: list = []
    if runtime == "v2":
        # v2 registry records the installed ``petfish-plugins/v2/<name>/index.ts``
        # entrypoints (target-relative), never the v1 ``plugin/*.ts`` files.
        for rel in sorted(ctx.files):
            norm = _norm_rel(rel)
            marker = f"/{V2_PLUGIN_DIR}/v2/"
            if marker in f"/{norm}" and norm.endswith("/index.ts"):
                installed_plugins.append(rel)
    else:
        for entry in manifest.get("plugins") or []:
            try:
                _source_rel, target_rel, _options = _normalize_plugin_entry(entry)
            except ValueError:
                continue
            # G7: in global scope ctx.files holds plugin/<file> (not .opencode/plugin).
            recorded_rel = _opencode_global_rel(target_rel) if use_global else _norm_rel(target_rel)
            if recorded_rel in ctx.files:
                installed_plugins.append(target_rel)
    owned_plugin_assets = [
        op["rel"]
        for op in plan
        if op["kind"] == "file"
        and op["required"]
        and op.get("rel")
        and _norm_rel(op["rel"]) in ctx.files
    ]

    config_file_rel = plat_dirs.get("config_file") if plat_dirs else None
    stale_removed = 0

    # D36: legacy-recorded paths are NOT bulk re-added to this run's ownership.
    # Only current-run write decisions (touched, adopted, or confirmed identical)
    # record ownership via ctx.files; otherwise a dropped legacy path would look
    # current forever and never go stale.

    def _plugin_target(item) -> str:
        return _plugin_target_of(item)

    if explicit_upgrade and isinstance(existing, dict):
        other_claims, other_unknown = _scope_config_claims(
            registry, pack_name, set(legacy_names)
        )
        other_plugin_keys = {
            _plugin_claim_key(t) for t in other_claims["plugins"]
        }
        if use_global:
            cfg_path = Path(scope_root) / "opencode.json"
        elif config_file_rel:
            cfg_path = (
                Path(config_file_rel)
                if Path(config_file_rel).is_absolute()
                else target / config_file_rel
            )
        else:
            cfg_path = None
        # D27/W3: drop plugin tuples no longer shipped and not claimed elsewhere.
        stale_targets = [
            tgt
            for tgt in (_plugin_target_of(i) for i in (existing.get("plugins_added") or []))
            if tgt not in ctx.shipped_plugin_targets
            and _plugin_claim_key(tgt) not in other_plugin_keys
        ]
        if stale_targets and cfg_path is not None:
            _remove_plugin_targets_from_config(cfg_path, stale_targets, ctx)
        stale_set = set(stale_targets)
        ctx.plugins_added = [
            item for item in ctx.plugins_added if _plugin_target_of(item) not in stale_set
        ]
        # W3: a server this pack alone added and no longer ships is stale.
        new_claims = _config_claims_for_pack(pack_dir, manifest, ctx.hooks_added)
        stale_servers = [
            server
            for server in (existing.get("mcp_servers_added") or [])
            if server not in (new_claims["mcp_servers"] or [])
            and server not in other_claims["mcp_servers"]
        ]
        if stale_servers and other_unknown:
            log_warn(
                "MCP stale removal skipped: remaining packs' claims are unknown"
            )
        elif stale_servers and cfg_path is not None:
            _remove_mcp_servers_from_config(cfg_path, stale_servers, ctx)
            ctx.mcp_servers_added -= set(stale_servers)

    # D35: reconcile plugin ownership — keep still-valid targets, add new ones.
    reconciled_plugins: list = []
    seen_plugins: set[str] = set()
    for item in ctx.plugins_added:
        tgt = _plugin_target(item)
        if tgt in seen_plugins:
            continue
        seen_plugins.add(tgt)
        dest = Path(tgt) if Path(tgt).is_absolute() else target / tgt
        if dest.is_file() or dest.is_dir() or tgt in ctx.shipped_plugin_targets:
            reconciled_plugins.append(item)
    ctx.plugins_added = reconciled_plugins

    # D35: reconcile the config journal against the final config state.
    _reconcile_config_journal(ctx, config_file_rel, target, use_global)

    prior_by_norm: dict[str, str] = {}
    if isinstance(existing, dict):
        for field in ("files", "agent_paths", "plugins", "plugin_assets"):
            for rel in existing.get(field) or []:
                if isinstance(rel, str) and rel:
                    prior_by_norm.setdefault(_norm_rel(rel), rel)

    if explicit_upgrade and isinstance(existing, dict):
        if skill_filter:
            # Z1: a filtered run only owns the selected skills. Treating the
            # unselected skills' files as stale would delete still-shipped files.
            log_warn("stale removal skipped because a skill filter is active")
        else:
            # D26: prior ownership is the UNION of every recorded field (D36); the
            # stale set is that union minus what this run touched/adopted/identical.
            stale_norm = set(prior_by_norm) - set(ctx.files)
            claimed = _claimed_files(registry, pack_name, set(legacy_names), scope_root)
            for norm in sorted(stale_norm, key=lambda r: (r.count("/"), r), reverse=True):
                rel = prior_by_norm.get(norm, norm)
                path = _resolve_registry_path(rel, scope_root)
                if claimed.claims_path(path, scope_root) or norm.endswith(".bak"):
                    continue
                if norm in ctx.preexisting_identical:
                    continue  # D37: never delete a preexisting-identical file
                err = _containment_error(rel, scope_root, global_dirs)
                if err:
                    log_error(err)
                    continue
                if path.is_file() or path.is_symlink():
                    if _remove_path(
                        path, scope_root=scope_root, global_dirs=global_dirs
                    ):
                        stale_removed += 1
                    _prune_empty_dirs(path.parent, scope_root)

    # Step 7: Update registry (F2: merge skill lists on partial --skill installs)
    reg_skills = installed_skills
    if skill_filter and isinstance(existing, dict):
        reg_skills = list(dict.fromkeys((existing.get("skills") or []) + installed_skills))

    # Z1: with a skill filter, carry prior ownership of unselected skills (and any
    # legacy fields) into the registry so a later unfiltered upgrade can stale what
    # is genuinely gone without losing still-shipped files now.
    if skill_filter and isinstance(existing, dict):
        pf_files: dict[str, str] = {}
        for cur in ctx.files:
            pf_files.setdefault(_norm_rel(cur), cur)
        for norm, orig in prior_by_norm.items():
            pf_files.setdefault(norm, orig)
        reg_files = sorted(pf_files.values())
        reg_agent_paths = list(
            dict.fromkeys((existing.get("agent_paths") or []) + list(owned_agent_paths))
        )
        reg_plugins = list(
            dict.fromkeys((existing.get("plugins") or []) + list(installed_plugins))
        )
        reg_plugin_assets = list(
            dict.fromkeys(
                (existing.get("plugin_assets") or []) + list(owned_plugin_assets)
            )
        )
        reg_preexisting = sorted(
            set(ctx.preexisting_identical)
            | set(existing.get("preexisting_identical") or [])
        )
    else:
        reg_files = sorted(ctx.files)
        reg_agent_paths = owned_agent_paths
        reg_plugins = installed_plugins
        reg_plugin_assets = owned_plugin_assets
        reg_preexisting = sorted(ctx.preexisting_identical)

    config_claims = _config_claims_for_pack(pack_dir, manifest, ctx.hooks_added)
    if runtime == "v2":
        # In v2 the plugin claim is the registered package value, not a v1 file.
        config_claims["plugins"] = sorted(
            {
                _plugin_target_of(item)
                for item in ctx.plugins_added
                if _plugin_target_of(item)
            }
        )
    # W3: a pack that ships/uses a registration the installer already owns in this
    # scope becomes a co-owner, so the last claimant's uninstall removes it.
    scope_added_servers = _scope_added_server_names(
        registry, {_canonical_pack_key(pack_name), *legacy_names}
    )
    for server in config_claims["mcp_servers"]:
        if server in ctx.mcp_servers_added or server in ctx.mcp_servers_overwritten:
            continue
        if server in scope_added_servers:
            ctx.mcp_servers_added.add(server)
        elif server in ctx.mcp_servers_owned_scope:
            # The installer owns it via an earlier --force overwrite.
            ctx.mcp_servers_overwritten.add(server)
    scope_plugin_keys = _scope_added_plugin_keys(
        registry, {_canonical_pack_key(pack_name), *legacy_names}
    )
    existing_plugin_keys = {
        _plugin_claim_key(_plugin_target_of(i)) for i in ctx.plugins_added if _plugin_target_of(i)
    }
    for target in config_claims["plugins"]:
        key = _plugin_claim_key(target)
        if key in scope_plugin_keys and key not in existing_plugin_keys:
            ctx.plugins_added.append(target)
            existing_plugin_keys.add(key)
    existing_hook_ids = {
        _hook_identity(rec) for rec in ctx.hooks_added if _hook_identity(rec)
    }
    scope_hook_ids = _scope_added_hook_ids(
        registry, {_canonical_pack_key(pack_name), *legacy_names}
    )
    for ident in config_claims["hooks"]:
        if ident in scope_hook_ids and ident not in existing_hook_ids and "|" in ident:
            event, command = ident.split("|", 1)
            ctx.hooks_added.append({"event": event, "command": command})
            existing_hook_ids.add(ident)
    try:
        txn.update(
            pack_name,
            manifest,
            reg_skills,
            installed_commands,
            installed_agents,
            installed_plugins=reg_plugins,
            installed_plugin_assets=reg_plugin_assets,
            installed_agent_paths=reg_agent_paths,
            installed_files=reg_files,
            mcp_servers_added=sorted(ctx.mcp_servers_added),
            plugins_added=ctx.plugins_added,
            hooks_added=ctx.hooks_added,
            config_claims=config_claims,
            mcp_servers_overwritten=sorted(ctx.mcp_servers_overwritten),
            config_keys_added=ctx.config_keys_added,
            config_containers_created=sorted(ctx.config_containers_created),
            config_file_created=ctx.config_file_created,
            hooks_file_created=ctx.hooks_file_created,
            hooks_object_created=ctx.hooks_object_created,
            hooks_containers_created=sorted(ctx.hooks_containers_created),
            preexisting_identical=reg_preexisting,
            default_agent_previous=ctx.default_agent_previous,
            default_agent_set=ctx.default_agent_set,
            legacy_nested_moved=ctx.legacy_nested_moved,
        )
        registry["opencode_runtime"] = runtime
        txn.commit()
    except Exception:
        _persist_incomplete_state(txn, ctx, pack_name, manifest)
        txn.commit()
        raise

    # Summary
    counts = []
    if installed_skills:
        counts.append(f"{len(installed_skills)} skill(s)")
    if installed_commands:
        counts.append(f"{len(installed_commands)} command(s)")
    if installed_agents:
        counts.append(f"{len(installed_agents)} agent(s)")

    summary = ", ".join(counts) if counts else "no new files"
    log_success(f"{pack_name} v{source_ver}: {summary}")

    if explicit_upgrade:
        log(
            f"upgrade {pack_name}: {installed_ver or '?'} -> {source_ver}, "
            f"{ctx.refreshed} refreshed, {ctx.installed} installed, "
            f"{stale_removed} stale removed, {ctx.skipped} skipped (unowned)"
        )

    return True


# ---------------------------------------------------------------------------
# Scope-wide runtime migration transaction (plan §3.4)
# ---------------------------------------------------------------------------
FILE_OP_KINDS = {"tree", "file", "instructions_section"}
CONFIG_OP_KINDS = {"config", "register_plugins", "set_default_agent", "hooks_settings"}


def _seed_ctx_from_entry(ctx: "CollisionContext", entry: "dict | None") -> None:
    """Seed a migration context's ownership/journal fields from an old entry."""
    if not isinstance(entry, dict):
        return
    ctx.mcp_servers_added.update(entry.get("mcp_servers_added") or [])
    ctx.mcp_servers_overwritten.update(entry.get("mcp_servers_overwritten") or [])
    ctx.plugins_added.extend(entry.get("plugins_added") or [])
    ctx.hooks_added.extend(entry.get("hooks_added") or [])
    for item in entry.get("config_keys_added") or []:
        if isinstance(item, dict) and isinstance(item.get("ptr"), str):
            ctx.config_keys_added[item["ptr"]] = str(item.get("sha256") or "")
        elif isinstance(item, str):
            ctx.config_keys_added[item] = ""
    ctx.config_containers_created.update(entry.get("config_containers_created") or [])
    ctx.config_file_created = bool(entry.get("config_file_created"))
    ctx.hooks_file_created = bool(entry.get("hooks_file_created"))
    ctx.hooks_object_created = bool(entry.get("hooks_object_created"))
    ctx.hooks_containers_created.update(entry.get("hooks_containers_created") or [])
    ctx.preexisting_identical.update(entry.get("preexisting_identical") or [])
    if "default_agent_previous" in entry:
        ctx.default_agent_previous = entry.get("default_agent_previous")
    existing_target = entry.get("default_agent_set")
    ctx.default_agent_set = existing_target if isinstance(existing_target, str) else None
    ctx.legacy_nested_moved.extend(entry.get("legacy_nested_moved") or [])


def _old_plugin_options(entry: "dict | None") -> "dict[str, dict]":
    """Carry user-edited plugin options forward from an existing registry entry."""
    options: dict[str, dict] = {}
    for item in (entry or {}).get("plugins_added") or []:
        target = _plugin_target_of(item)
        if not target:
            continue
        item_options = None
        if isinstance(item, list) and len(item) >= 2 and isinstance(item[1], dict):
            item_options = item[1]
        elif isinstance(item, dict) and isinstance(item.get("options"), dict):
            item_options = item["options"]
        if item_options is None:
            continue
        name = Path(_opencode_global_rel(target)).stem
        options.setdefault(name, dict(item_options))
    return options


def _config_plugin_options(config_path: Path) -> "dict[str, dict]":
    """Plugin options currently present in the live opencode.json.

    The registry's ``plugins_added`` only records the options the installer
    wrote at install time; a user may edit a ``[".../<name>.ts", {...}]``
    tuple in the config afterwards. Migration carries the config's current
    options forward (keyed by plugin base name, like ``_old_plugin_options``).
    """
    options: dict[str, dict] = {}
    config_path = Path(config_path)
    if not config_path.is_file():
        return options
    try:
        data = json.loads(config_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return options
    if not isinstance(data, dict):
        return options
    for key in ("plugin", "plugins"):
        items = data.get(key)
        if not isinstance(items, list):
            continue
        for item in items:
            target = _plugin_target_of(item)
            if not target:
                continue
            item_options = None
            if isinstance(item, list) and len(item) >= 2 and isinstance(item[1], dict):
                item_options = item[1]
            elif isinstance(item, dict) and isinstance(item.get("options"), dict):
                item_options = item["options"]
            if item_options is None:
                continue
            name = Path(_opencode_global_rel(target)).stem
            if name:
                options[name] = dict(item_options)
    return options


def _rel_files_under(root: Path) -> "set[str]":
    root = Path(root)
    if not root.is_dir():
        return set()
    return {
        _norm_rel(p.relative_to(root))
        for p in root.rglob("*")
        if p.is_file()
    }


def _v2_index_rels(scope_root: Path, files) -> "list[str]":
    rels: list[str] = []
    for rel in sorted(files):
        norm = _norm_rel(rel)
        if f"/{V2_PLUGIN_DIR}/v2/" in f"/{norm}" and norm.endswith("/index.ts"):
            rels.append(norm)
    return rels


def _v2_lib_rels(files) -> "list[str]":
    return [
        _norm_rel(rel)
        for rel in sorted(files)
        if f"/{V2_PLUGIN_DIR}/lib/" in f"/{_norm_rel(rel)}"
    ]


def _build_migrated_entry(
    *,
    old_entry: "dict | None",
    manifest: dict,
    ctx: "CollisionContext",
    runtime: str,
) -> dict:
    """Registry entry for a pack after a scope runtime migration."""
    old = dict(old_entry) if isinstance(old_entry, dict) else {}
    entry = dict(old)
    entry.setdefault("skills", [])
    entry.setdefault("commands", [])
    entry.setdefault("agents", [])
    entry["version"] = manifest.get("version", old.get("version", "0.0.0"))
    entry["files"] = sorted({_norm_rel(f) for f in ctx.files if f})
    entry["plugins"] = _v2_index_rels(ctx.scope_root, ctx.files)
    entry["plugin_assets"] = _v2_lib_rels(ctx.files)
    entry["agent_paths"] = list(old.get("agent_paths") or [])
    entry["mcp_servers_added"] = sorted(set(ctx.mcp_servers_added))
    entry["mcp_servers_overwritten"] = sorted(set(ctx.mcp_servers_overwritten))
    entry["plugins_added"] = list(ctx.plugins_added)
    entry["hooks_added"] = list(ctx.hooks_added)
    entry["config_claims"] = {
        "mcp_servers": sorted(set(old.get("config_claims", {}).get("mcp_servers") or [])),
        "plugins": sorted(
            {_plugin_target_of(item) for item in ctx.plugins_added if _plugin_target_of(item)}
        ),
        "hooks": sorted(set(old.get("config_claims", {}).get("hooks") or [])),
    }
    entry["config_keys_added"] = _config_keys_registry(ctx.config_keys_added)
    entry["config_containers_created"] = sorted(set(ctx.config_containers_created))
    entry["config_file_created"] = bool(ctx.config_file_created)
    entry["hooks_file_created"] = bool(ctx.hooks_file_created)
    entry["hooks_object_created"] = bool(ctx.hooks_object_created)
    entry["hooks_containers_created"] = sorted(set(ctx.hooks_containers_created))
    entry["preexisting_identical"] = sorted(set(ctx.preexisting_identical))
    entry["skill_count"] = old.get("skill_count", len(entry.get("skills") or []))
    entry["command_count"] = old.get("command_count", len(entry.get("commands") or []))
    entry["agent_count"] = old.get("agent_count", len(entry.get("agents") or []))
    entry["plugin_count"] = manifest.get("plugin_count", len(entry["plugins"]))
    entry["description"] = manifest.get("description", old.get("description", ""))
    entry.pop("incomplete", None)
    if old.get("installed_at"):
        entry["installed_at"] = old["installed_at"]
    if ctx.default_agent_previous is not None:
        entry["default_agent_previous"] = ctx.default_agent_previous
    if ctx.default_agent_set:
        entry["default_agent_set"] = ctx.default_agent_set
    if ctx.legacy_nested_moved:
        entry["legacy_nested_moved"] = list(ctx.legacy_nested_moved)
    else:
        entry.pop("legacy_nested_moved", None)
    return entry


def _collect_old_runtime_files(builds, use_global: bool) -> "list[str]":
    """Old-runtime files (registry-owned) that step 4 may remove."""
    out: list[str] = []
    seen: set[str] = set()
    for _canonical, _pack_dir, _manifest, old_entry, _ctx, _plan in builds:
        if not isinstance(old_entry, dict):
            continue
        protected = {
            _norm_rel(_opencode_global_rel(p))
            for p in (old_entry.get("preexisting_identical") or [])
            if isinstance(p, str)
        }
        for field in ("files", "plugins", "plugin_assets"):
            for rel in old_entry.get(field) or []:
                text = _plugin_target_of(rel) if field == "plugins" else rel
                if not isinstance(text, str) or not text:
                    continue
                norm = _norm_rel(_opencode_global_rel(text))
                if not (
                    norm.startswith("plugin/")
                    or norm.startswith(V2_PLUGIN_DIR + "/")
                ):
                    continue
                if norm in protected or norm.endswith(".bak"):
                    continue
                if norm in seen:
                    continue
                seen.add(norm)
                out.append(_opencode_global_rel(text) if use_global else text)
    return out


def _collect_old_plugin_config_targets(builds) -> "list[str]":
    """Plugin config target strings recorded in the old runtime entries."""
    out: list[str] = []
    seen: set[str] = set()
    for _canonical, _pack_dir, _manifest, old_entry, _ctx, _plan in builds:
        if not isinstance(old_entry, dict):
            continue
        for item in old_entry.get("plugins_added") or []:
            target = _plugin_target_of(item)
            if not isinstance(target, str) or not target:
                continue
            norm = _norm_rel(_opencode_global_rel(target))
            if not (
                norm.startswith("plugin/")
                or norm.startswith(V2_PLUGIN_DIR + "/")
            ):
                continue
            if norm in seen:
                continue
            seen.add(norm)
            out.append(target)
    return out


def _remove_old_runtime_files(
    old_files: "list[str]", scope_root: Path, global_dirs: "list[Path] | None"
) -> int:
    removed = 0
    for rel in sorted(old_files, key=lambda r: (r.count("/"), r), reverse=True):
        path = _resolve_registry_path(rel, scope_root)
        if path.is_file() or path.is_symlink():
            if _remove_path(path, scope_root=scope_root, global_dirs=global_dirs or []):
                removed += 1
            _prune_empty_dirs(path.parent, scope_root)
    return removed


def _warn_unowned_plugin_ts(
    scope_root: Path, registry: dict, use_global: bool
) -> None:
    """One warning per unowned ``plugin/*.ts`` file left for v2 to load."""
    plugin_root = (
        Path(scope_root) / "plugin"
        if use_global
        else Path(scope_root) / ".opencode" / "plugin"
    )
    if not plugin_root.is_dir():
        return
    owned: set[str] = set()
    for entry in (registry.get("packs") or {}).values():
        if not isinstance(entry, dict):
            continue
        for text in (
            _entry_runtime_plugin_paths(entry)
        ):
            if text.startswith("plugin/"):
                owned.add(_norm_rel(text))
    for ts in sorted(plugin_root.glob("*.ts")):
        if not ts.is_file():
            continue
        rel = _norm_rel(_path_rel_to_target(ts, scope_root))
        if rel in owned:
            continue
        log_warn(
            f"{rel}: unowned v1 plugin left in place; OpenCode v2 will try to "
            "load it — move or remove it before starting v2"
        )


def _newest_config_backup(config_path: Path) -> "str | None":
    config_path = Path(config_path)
    backups = sorted(config_path.parent.glob(config_path.name + ".*.bak"))
    return str(backups[-1]) if backups else None


def _ensure_config_backup(config_path: Path) -> "str | None":
    """Write a fresh ``<name>.<stamp>.bak`` before mutating the config.

    Used by the migration transaction so a journal left at ``files_written``
    (e.g. a hard kill mid-step 3) can restore the pre-migration config on the
    next run.
    """
    config_path = Path(config_path)
    if not config_path.is_file():
        return None
    try:
        data = json.loads(config_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None
    backup = config_path.with_name(f"{config_path.name}.{_utc_stamp()}.bak")
    _atomic_write_json(backup, data)
    _prune_old_backups(config_path, 3)
    return str(backup)


def _rollback_files_written(
    journal: dict, scope_root: Path, global_dirs: "list[Path] | None"
) -> None:
    for rel in journal.get("written_files") or []:
        path = _resolve_registry_path(rel, scope_root)
        if path.is_file() or path.is_symlink():
            _remove_path(path, scope_root=scope_root, global_dirs=global_dirs or [])
            _prune_empty_dirs(path.parent, scope_root)


def _restore_config_from_backup(config_path: Path, backup: "str | None") -> None:
    if not backup:
        return
    backup_path = Path(backup)
    if not backup_path.is_file():
        return
    try:
        data = json.loads(backup_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return
    _atomic_write_json(Path(config_path), data)


def migrate_scope_runtime(
    *,
    to_runtime: str,
    pack_names: "list[str]",
    target: Path,
    plat_dirs: dict,
    reg_path: Path,
    registry: dict,
    platforms_data: dict | None,
    use_global: bool,
    force: bool = False,
    offline: bool = False,
    github_token: "str | None" = None,
    default_agent: "str | None" = None,
    failpoint: "str | None" = None,
) -> int:
    """Migrate a whole scope from its recorded runtime to *to_runtime*.

    Steps (plan §3.4): (2) write new-runtime files + journal ``files_written``;
    (3) update config + journal ``config_updated``; (4) remove old owned files;
    (5) commit the registry and clear the journal. Failures before
    ``config_updated`` roll back; failures after keep the journal for the next
    invocation to finish. Returns a process exit code.
    """
    if to_runtime not in VALID_OPENCODE_RUNTIMES:
        log_error(f"invalid target OpenCode runtime: {to_runtime}")
        return 1
    from_runtime = recorded_opencode_runtime(registry)
    if from_runtime == to_runtime:
        return 0
    scope_root = Path(reg_path).parent if use_global else Path(target)
    global_dirs = _configured_global_dirs(platforms_data)
    if use_global:
        config_path = scope_root / "opencode.json"
    else:
        config_rel = (plat_dirs or {}).get("config_file") or "opencode.json"
        config_path = (
            Path(config_rel) if Path(config_rel).is_absolute() else Path(target) / config_rel
        )

    # ---- Step 1: preflight (zero writes) ----
    findings: list[str] = _runtime_config_findings(config_path)
    config_plugin_options = _config_plugin_options(config_path)
    builds: list = []
    seen: set[str] = set()
    for raw_name in pack_names:
        canonical = _canonical_pack_key(raw_name)
        if canonical in seen:
            continue
        seen.add(canonical)
        try:
            pack_dir = find_pack_dir_enhanced(
                canonical, offline=offline, github_token=github_token
            )
        except Exception:
            pack_dir = None
        if pack_dir is None:
            findings.append(f"{raw_name}: source not available for migration")
            continue
        manifest = load_manifest(pack_dir)
        if manifest is None:
            findings.append(f"{raw_name}: missing pack-manifest.json")
            continue
        old_entry = (registry.get("packs") or {}).get(canonical)
        ctx = CollisionContext(
            scope_root, registry, canonical, force=force, upgrade=True,
            global_dirs=global_dirs,
        )
        _seed_ctx_from_entry(ctx, old_entry)
        carried_options = _old_plugin_options(old_entry)
        carried_options.update(config_plugin_options)
        ctx.runtime_plugin_options.update(carried_options)
        plan = _plan_pack_ops(
            pack_dir=pack_dir,
            target=target,
            plat_dirs=plat_dirs,
            manifest=manifest,
            pack_name=canonical,
            plat_name="opencode",
            platforms_data=platforms_data,
            use_global=use_global,
            skill_filter=None,
            force=force,
            ctx=ctx,
            default_agent=None,
            runtime=to_runtime,
        )
        findings.extend(
            _preflight_pack_plan(
                plan, ctx, target=target, scope_root=scope_root,
                global_dirs=global_dirs, plat_dirs=plat_dirs,
            )
        )
        builds.append((canonical, pack_dir, manifest, old_entry, ctx, plan))
    if findings:
        for finding in dict.fromkeys(findings):
            log_error(finding)
        return 1

    v2_root = _v2_plugin_root(scope_root, use_global)
    before = _rel_files_under(v2_root)
    config_preexisted = config_path.is_file()
    config_snapshot = None
    if config_preexisted:
        try:
            config_snapshot = json.loads(config_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            config_snapshot = None
    written_files: "list[str]" = []
    config_backup: "str | None" = None
    journal: dict = {
        "from_runtime": from_runtime,
        "to_runtime": to_runtime,
        "phase": "started",
        "written_files": [],
        "old_owned_files": [],
        "config_backup": None,
        "packs": [b[0] for b in builds],
    }

    # ---- Steps 2-3: write new files, then config (rollback on failure) ----
    try:
        for canonical, _pack_dir, _manifest, _old, ctx, plan in builds:
            ok = _execute_pack_plan(
                plan, ctx, target=target, scope_root=scope_root,
                global_dirs=global_dirs, plat_dirs=plat_dirs,
                skill_filter=None, force=force, kinds=FILE_OP_KINDS,
            )
            if not ok:
                raise RuntimeError(f"{canonical}: failed to write v2 runtime files")
        after = _rel_files_under(v2_root)
        written_files = sorted(
            _path_rel_to_target(v2_root / rel, scope_root)
            for rel in (after - before)
        )
        # A later pack in the same migration sees files an earlier pack just
        # wrote as byte-identical and would record them as preexisting_identical
        # (the old v1 registry owns no petfish-plugins paths). They did not
        # pre-exist this transaction, so strip them from every pack's provenance.
        newly_written = {_norm_rel(rel) for rel in written_files}
        for _canonical, _pack_dir, _manifest, _old, ctx, _plan in builds:
            ctx.preexisting_identical = {
                rel
                for rel in ctx.preexisting_identical
                if _norm_rel(rel) not in newly_written
            }
        journal.update(phase="files_written", written_files=written_files)
        _write_runtime_journal(scope_root, journal)
        if failpoint == "files_written":
            raise RuntimeError("simulated crash after files_written")

        # Durable pre-config backup: a hard kill mid-step-3 is recoverable.
        pre_config_backup = _ensure_config_backup(config_path)
        if pre_config_backup:
            journal["config_backup"] = pre_config_backup
            _write_runtime_journal(scope_root, journal)

        for canonical, _pack_dir, _manifest, _old, ctx, plan in builds:
            ok = _execute_pack_plan(
                plan, ctx, target=target, scope_root=scope_root,
                global_dirs=global_dirs, plat_dirs=plat_dirs,
                skill_filter=None, force=force, kinds=CONFIG_OP_KINDS,
            )
            if not ok:
                raise RuntimeError(f"{canonical}: failed to update config")
        # Remove old-runtime plugin config entries whose target is an
        # installer-owned old-runtime file; keep every other entry in both keys.
        old_config_targets = _collect_old_plugin_config_targets(builds)
        if old_config_targets:
            _remove_plugin_targets_from_config(config_path, old_config_targets, None)
        if failpoint == "config_write":
            raise RuntimeError("simulated crash before config_updated")

        config_backup = _newest_config_backup(config_path)
        old_owned = _collect_old_runtime_files(builds, use_global)
        new_entries = {
            canonical: _build_migrated_entry(
                old_entry=old_entry, manifest=manifest, ctx=ctx,
                runtime=to_runtime,
            )
            for canonical, _pack_dir, manifest, old_entry, ctx, _plan in builds
        }
        journal.update(
            phase="config_updated",
            config_backup=config_backup,
            old_owned_files=old_owned,
            new_entries=new_entries,
        )
        _write_runtime_journal(scope_root, journal)
    except BaseException as exc:
        # Roll back only what this transaction wrote; leave old files/registry.
        if config_snapshot is not None:
            _atomic_write_json(config_path, config_snapshot)
        elif not config_preexisted and config_path.is_file():
            _remove_path(config_path, scope_root=scope_root, global_dirs=global_dirs)
        _rollback_files_written(
            {"written_files": written_files}, scope_root, global_dirs
        )
        _clear_runtime_journal(scope_root, global_dirs)
        log_error(f"runtime migration rolled back: {exc}")
        return 1

    # ---- Steps 4-5: remove old files, commit registry, clear journal ----
    try:
        if failpoint == "step4":
            raise RuntimeError("simulated crash in step 4")
        _remove_old_runtime_files(old_owned, scope_root, global_dirs)
        _warn_unowned_plugin_ts(scope_root, registry, use_global)
        if failpoint == "step5":
            raise RuntimeError("simulated crash in step 5")
        for canonical, entry in new_entries.items():
            registry.setdefault("packs", {})[canonical] = entry
        registry["opencode_runtime"] = to_runtime
        save_registry(reg_path, registry)
        _clear_runtime_journal(scope_root, global_dirs)
    except BaseException as exc:
        # The journal stays on disk (phase config_updated); the next run finishes.
        log_error(f"runtime migration interrupted; journal kept for recovery: {exc}")
        return 1
    return 0


def _resume_config_updated_migration(
    journal: dict, scope_root: Path, reg_path: Path, registry: dict,
    global_dirs: "list[Path] | None",
) -> int:
    """Finish steps 4-5 for a ``config_updated`` journal (idempotent)."""
    to_runtime = journal.get("to_runtime")
    if to_runtime not in VALID_OPENCODE_RUNTIMES:
        log_warn("runtime migration journal has an invalid target runtime; ignored")
        return 1
    _remove_old_runtime_files(
        journal.get("old_owned_files") or [], scope_root, global_dirs
    )
    new_entries = journal.get("new_entries")
    if isinstance(new_entries, dict):
        for canonical, entry in new_entries.items():
            if isinstance(entry, dict):
                registry.setdefault("packs", {})[canonical] = entry
    registry["opencode_runtime"] = to_runtime
    save_registry(reg_path, registry)
    _clear_runtime_journal(scope_root, global_dirs)
    return 0


def resume_runtime_migration(
    scope_root: Path,
    reg_path: Path,
    registry: dict,
    *,
    use_global: bool,
    platforms_data: "dict | None",
) -> "tuple[bool, int]":
    """Handle a journal left by an interrupted migration.

    Returns ``(handled, exit_code)``. ``handled`` True means the caller must
    reload the registry and continue; a non-zero ``exit_code`` aborts the run.
    """
    journal = read_runtime_migration_journal(scope_root)
    if not journal:
        return False, 0
    phase = journal.get("phase")
    global_dirs = _configured_global_dirs(platforms_data)
    if phase == "files_written":
        _rollback_files_written(journal, scope_root, global_dirs)
        _restore_config_from_backup(
            (Path(reg_path).parent / "opencode.json") if use_global
            else (Path(reg_path).parent.parent / "opencode.json"),
            journal.get("config_backup"),
        )
        _clear_runtime_journal(scope_root, global_dirs)
        log_warn(
            "rolled back an interrupted runtime migration (old OpenCode "
            f"{journal.get('from_runtime')} layout kept)"
        )
        return True, 0
    if phase == "config_updated":
        code = _resume_config_updated_migration(
            journal, scope_root, reg_path, dict(registry), global_dirs
        )
        log_warn(
            "completed an interrupted runtime migration to OpenCode "
            f"{journal.get('to_runtime')}"
        )
        return True, code
    if phase in ("started", "unreadable"):
        _clear_runtime_journal(scope_root, global_dirs)
        log_warn("discarded an incomplete runtime migration journal")
        return True, 0
    return False, 0


def _remove_inline_section(agents_file: Path, pack_name: str, legacy_names: list[str]):
    """Remove old inline pack section from AGENTS.md (v0.10.x → v0.11.x migration)."""
    if not agents_file.is_file():
        return

    text = agents_file.read_text(encoding="utf-8")
    all_names = [pack_name] + legacy_names
    changed = False

    for name in all_names:
        bm = re.escape(f"<!-- BEGIN pack: {name} -->")
        em = re.escape(f"<!-- END pack: {name} -->")
        pattern = bm + r".*?" + em
        new_text = re.sub(pattern, "", text, flags=re.DOTALL)
        if new_text != text:
            text = new_text
            changed = True

    if changed:
        stripped = re.sub(r"\n{3,}", "\n\n", text).strip()
        if not stripped:
            _remove_path(agents_file, scope_root=agents_file.parent, global_dirs=[])
            return
        _install_text(
            stripped + "\n",
            agents_file,
            agents_file.name,
            _legacy_ctx(agents_file.parent),
            merge_managed=True,
            record=False,
        )


# ---------------------------------------------------------------------------
# Phase 4: Remove AGENTS.md rules-file reference row
# ---------------------------------------------------------------------------
def _remove_rules_file_reference(agents_file: Path, l1_name: str):
    """Remove the table row referencing l1_name from AGENTS.md."""
    if not agents_file.is_file():
        return
    text = agents_file.read_text(encoding="utf-8")
    pattern = re.compile(
        rf"^\|[^\n]*{re.escape(l1_name)}[^\n]*\|\s*\n?", re.MULTILINE
    )
    new_text = pattern.sub("", text)
    if new_text != text:
        new_text = re.sub(r"\n{3,}", "\n\n", new_text).rstrip() + "\n"
        _install_text(
            new_text,
            agents_file,
            agents_file.name,
            _legacy_ctx(agents_file.parent),
            merge_managed=True,
            record=False,
        )
        log_success(f"AGENTS.md (removed rules-file reference for {l1_name})")


# ---------------------------------------------------------------------------
# Phase 4: Remove unique opencode.json config entries
# ---------------------------------------------------------------------------
def remove_unique_config_entries(
    pack_name: str,
    config_file: Path,
    registry: dict,
    pack_dir: Path | None,
    manifest: dict | None,
    ctx: "CollisionContext",
):
    """Legacy uninstall: remove only entries provably owned by this pack (F6b).

    It never infers from ``opencode.example.json``. It removes only MCP servers
    that ship as directories under the pack's own ``.opencode/mcp/`` and plugin
    tuples that point at the pack's plugin files or legacy entrypoints. Every
    other key (e.g. a user's ``permission`` map) is left in place, and one notice
    line names what was left.
    """
    config_file = Path(config_file)
    if not config_file.is_file() or pack_dir is None:
        return
    try:
        data = json.loads(config_file.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return
    if not isinstance(data, dict):
        log_warn(f"{config_file.name}: not a JSON object; left untouched")
        return

    servers: set[str] = set()
    src_mcp = Path(pack_dir) / ".opencode" / "mcp"
    if src_mcp.is_dir():
        for child in src_mcp.iterdir():
            if child.is_dir() and not _should_skip_copy(child):
                servers.add(child.name)

    plugin_targets: set[str] = set()
    for entry in (manifest or {}).get("plugins") or []:
        try:
            _source_rel, target_rel, _options = _normalize_plugin_entry(entry)
        except ValueError:
            continue
        plugin_targets.add(_norm_rel(target_rel))
    src_plugin = _resolve_src_plugin_dir(SCRIPT_ROOT)
    if src_plugin is not None:
        for src in _legacy_entrypoints(src_plugin, pack_name, manifest or {}):
            plugin_targets.add(_norm_rel(f".opencode/plugin/{src.name}"))

    # W3: never remove a registration another remaining pack still claims.
    other_claims, claims_unknown = _scope_config_claims(registry, pack_name, set())
    if claims_unknown:
        servers = set()
        plugin_targets = set()
        log_warn(
            f"{config_file.name}: a remaining pack's config claims are unknown; "
            "keeping registrations"
        )
    else:
        servers -= set(other_claims["mcp_servers"])
        other_plugin_keys = {
            _plugin_claim_key(t) for t in other_claims["plugins"]
        }
        plugin_keys = {
            _plugin_claim_key(t) for t in plugin_targets
        } - other_plugin_keys
    if claims_unknown:
        plugin_keys = set()
    elif not plugin_targets:
        plugin_keys = set()

    changed = False
    mcp = data.get("mcp")
    if isinstance(mcp, dict):
        for server in servers:
            if server in mcp:
                del mcp[server]
                changed = True
    plugins = data.get("plugin")
    if isinstance(plugins, list) and plugin_keys:
        def _legacy_key(item) -> str:
            target = item[0] if isinstance(item, list) and item else item
            return _plugin_claim_key(target) if target else ""

        kept = [e for e in plugins if _legacy_key(e) not in plugin_keys]
        if len(kept) != len(plugins):
            data["plugin"] = kept
            changed = True

    plugins_v2 = data.get("plugins")
    if isinstance(plugins_v2, list) and plugin_keys:
        kept_v2 = [
            e for e in plugins_v2
            if _plugin_claim_key(_plugin_target_of(e)) not in plugin_keys
        ]
        if len(kept_v2) != len(plugins_v2):
            data["plugins"] = kept_v2
            changed = True

    if changed:
        _write_config(config_file, data, ctx)
        log_success(f"{config_file.name} (removed pack-owned legacy entries)")
    left = sorted(key for key in data.keys() if data.get(key))
    if left:
        log(
            f"    = {config_file.name}: left other config in place "
            f"({', '.join(left)})"
        )


# ---------------------------------------------------------------------------
# Phase 4: Uninstall pack
# ---------------------------------------------------------------------------
def _prune_empty_dirs(start: Path, stop: Path) -> None:
    """Remove empty directories from *start* upwards, never removing *stop*."""
    current = Path(start)
    stop = Path(stop)
    while current != stop and stop in current.parents:
        try:
            if current.is_dir() and not any(current.iterdir()):
                current.rmdir()
            else:
                break
        except OSError:
            break
        current = current.parent


def remove_agent_entries(
    entry: dict,
    manifest_agents: list,
    target: Path,
    agents_dir: Path | str | None,
    global_dirs: list[Path] | None = None,
    registry: dict | None = None,
    pack_name: str = "",
    exclude: set[str] | None = None,
    protected: set[Path] | None = None,
) -> int:
    """Remove agent artifacts owned by one pack. Returns number removed.

    New registry entries record ``agent_paths`` (exact files/directories this
    install created). When present, only those paths are removed. Old entries
    have no ``agent_paths`` and fall back to directory-only removal using the
    entry's ``agents`` list; an explicitly present empty list stays empty (it is
    never resurrected from the manifest). A path another pack still owns (an
    ancestor-prefix claim, Z2) is kept.
    """
    removed = 0
    target = Path(target)
    claimed = (
        _claimed_files(registry, pack_name, exclude or set(), target)
        if registry is not None
        else ClaimSet()
    )
    protected_paths = {Path(p) for p in (protected or set())}

    if "agent_paths" in entry and entry.get("agent_paths") is not None:
        for rel in entry.get("agent_paths") or []:
            path = _resolve_registry_path(rel, target)
            if path in protected_paths or claimed.claims_path(path, target):
                continue
            if path.is_file() or path.is_dir() or path.is_symlink():
                if _remove_path(
                    path,
                    scope_root=target,
                    global_dirs=global_dirs,
                    protected=protected_paths,
                ):
                    removed += 1
                _prune_empty_dirs(path.parent, target)
        return removed

    # Legacy entry: directory-only removal. Do not fall back to the manifest
    # when the registry carries an explicit (possibly empty) agents list.
    if "agents" in entry:
        agents_list = entry.get("agents") or []
    else:
        agents_list = manifest_agents or []
    if agents_dir:
        for agent_name in agents_list:
            if not agent_name:
                continue
            agent_dir = Path(agents_dir) / agent_name
            if agent_dir in protected_paths or claimed.claims_path(agent_dir, target):
                continue
            if agent_dir.is_dir():
                if _remove_path(
                    agent_dir,
                    scope_root=target,
                    global_dirs=global_dirs,
                    protected=protected_paths,
                ):
                    removed += 1
    return removed


def remove_plugin_assets(
    target: Path,
    pack_name: str,
    entry: dict,
    registry: dict,
    global_dirs: list[Path] | None = None,
    protected: set[Path] | None = None,
) -> int:
    """Remove plugin runtime assets owned by one pack. Returns number removed.

    A path is kept when another installed pack's registry entry also lists it
    (shared lib). Files not recorded in this entry are never touched.
    """
    assets = entry.get("plugin_assets") or []
    if not assets:
        return 0
    target = Path(target)
    claimed = _claimed_files(registry, pack_name, set(), target)
    protected_paths = {Path(p) for p in (protected or set())}

    removed = 0
    for rel in assets:
        path = _resolve_registry_path(rel, target)
        if path in protected_paths or claimed.claims_path(path, target):
            continue
        if path.is_file():
            if _remove_path(
                path,
                scope_root=target,
                global_dirs=global_dirs,
                protected=protected_paths,
            ):
                removed += 1
            _prune_empty_dirs(path.parent, target)
    return removed


def _claimed_files(
    registry: dict,
    pack_name: str,
    exclude: set[str],
    scope_root: Path | None = None,
) -> ClaimSet:
    """Z2: another pack's recorded ownership as one ancestor-prefix ClaimSet.

    Covers ``files``, ``agent_paths``, ``plugins`` and ``plugin_assets`` (D12/D36);
    a directory-form record therefore protects every descendant it contains.
    """
    rels: list[str] = []
    for name, other in (registry.get("packs") or {}).items():
        if name == pack_name or name in (exclude or set()) or not isinstance(other, dict):
            continue
        for field in ClaimSet._FIELDS:
            for rel in other.get(field) or []:
                if isinstance(rel, str) and rel:
                    rels.append(rel)
    return ClaimSet(rels, scope_root)


def _remove_owned_files(
    scope_root: Path,
    pack_name: str,
    entry: dict,
    registry: dict,
    exclude: set[str] | None = None,
    global_dirs: list[Path] | None = None,
) -> int:
    """Remove this pack's owned files that no remaining pack still claims."""
    scope_root = Path(scope_root)
    claimed = _claimed_files(registry, pack_name, exclude or set(), scope_root)
    protected = {
        _norm_rel(p) for p in (entry.get("preexisting_identical") or [])
    }
    norm_to_orig = {_norm_rel(f): f for f in (entry.get("files") or []) if f}
    removed = 0
    for norm in sorted(norm_to_orig, key=lambda r: (r.count("/"), r), reverse=True):
        rel = norm_to_orig[norm]
        path = _resolve_registry_path(rel, scope_root)
        if claimed.claims_path(path, scope_root):
            continue
        # D18: timestamped backups are safety artifacts, never deleted here.
        if norm.endswith(".bak"):
            continue
        # D37: a file that pre-existed byte-identical is never deleted.
        if norm in protected:
            continue
        # D38: refuse registry paths that escape the scope.
        err = _containment_error(rel, scope_root, global_dirs)
        if err:
            log_error(err)
            continue
        if path.is_file() or path.is_symlink():
            if _remove_path(path, scope_root=scope_root, global_dirs=global_dirs):
                removed += 1
            _prune_empty_dirs(path.parent, scope_root)
        elif path.is_dir():
            protected_paths = {
                _resolve_registry_path(p, scope_root)
                for p in (entry.get("preexisting_identical") or []) if p
            }
            if _remove_path(
                path,
                scope_root=scope_root,
                global_dirs=global_dirs,
                protected=protected_paths,
                claimed=claimed,
            ):
                removed += 1
            else:
                log(f"    = {rel}/ not empty; left in place")
            _prune_empty_dirs(path.parent, scope_root)
    return removed


def _remove_legacy_adopted_paths(
    scope_root: Path,
    pack_dir: Path | None,
    pack_name: str,
    manifest: dict | None,
    entry: dict,
    registry: dict,
    exclude: set[str] | None = None,
    global_dirs: list[Path] | None = None,
    protected: set[Path] | None = None,
) -> int:
    """Remove destinations adopted from a legacy entry (D2/D12)."""
    scope_root = Path(scope_root)
    adopted = _legacy_adoption_paths(entry, pack_dir, pack_name, manifest, scope_root)
    if not adopted:
        return 0
    claimed = _claimed_files(registry, pack_name, exclude or set(), scope_root)
    protected_paths = {Path(p) for p in (protected or set())}
    removed = 0
    for rel in sorted(adopted, key=lambda r: (r.count("/"), r), reverse=True):
        path = _resolve_registry_path(rel, scope_root)
        if path in protected_paths or claimed.claims_path(path, scope_root):
            continue
        err = _containment_error(rel, scope_root, global_dirs)
        if err:
            log_error(err)
            continue
        if path.is_file() or path.is_symlink():
            if _remove_path(
                path,
                scope_root=scope_root,
                global_dirs=global_dirs,
                protected=protected_paths,
            ):
                removed += 1
            _prune_empty_dirs(path.parent, scope_root)
    return removed


def _remove_owned_config(
    pack_name: str,
    entry: dict,
    config_file: Path,
    registry: dict,
    exclude: set[str] | None = None,
) -> int:
    """Revert exactly the config edits this pack journaled (D31/D50).

    Removes recorded leaves only while their current value still hashes to the
    value the installer wrote, recorded servers (added and ``--force``-
    overwritten) and recorded plugin tuples; removes a container only when it was
    recorded as created and is empty afterwards. The file is deleted only when the
    installer created it and the remaining object is empty OR holds only
    ``$schema`` (OpenCode adds that on first run; S-a). Ownership is never
    inferred from the pack's example file, and pre-existing files are never
    deleted.
    """
    exclude = exclude or set()
    config_file = Path(config_file)
    if not config_file.is_file():
        return 0
    try:
        data = json.loads(config_file.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        log_warn(f"{config_file.name}: not strict JSON; left untouched")
        return 0
    if not isinstance(data, dict):
        log_warn(f"{config_file.name}: not a JSON object; left untouched")
        return 0

    changed = False
    removed = 0
    other_claims, claims_unknown = _scope_config_claims(registry, pack_name, exclude)
    others_servers: set[str] = set(other_claims["mcp_servers"])
    other_plugins: set = set(other_claims["plugins"])
    # N1: remaining default_agent claimants in the scope: (installed_at, target).
    remaining_claims: list[tuple[str, str]] = []
    for name, other in (registry.get("packs") or {}).items():
        if name == pack_name or name in exclude or not isinstance(other, dict):
            continue
        others_servers.update(other.get("mcp_servers_added") or [])
        others_servers.update(other.get("mcp_servers_overwritten") or [])
        target = other.get("default_agent_set")
        if isinstance(target, str) and target:
            remaining_claims.append(
                (str(other.get("installed_at", "")), target)
            )
    current_default = data.get("default_agent", _DEFAULT_AGENT_ABSENT)

    kept_unknown = False
    mcp = data.get("mcp")
    if isinstance(mcp, dict):
        # W3: only registrations P ADDED are removal candidates; any claim
        # elsewhere (including added/overwritten) protects the entry.
        for server in sorted(set(entry.get("mcp_servers_added") or [])):
            if server in others_servers:
                continue
            if claims_unknown:
                kept_unknown = True
                continue
            if server in mcp:
                del mcp[server]
                changed = True
                removed += 1
        for server in sorted(set(entry.get("mcp_servers_overwritten") or [])):
            if server in others_servers:
                continue
            if claims_unknown:
                kept_unknown = True
                continue
            if server in mcp:
                del mcp[server]
                changed = True
                removed += 1
                log(f"    - mcp.{server} (previous definition is in the backup)")

    added_plugin_keys = {
        _plugin_claim_key(_plugin_target_of(item))
        for item in (entry.get("plugins_added") or [])
        if _plugin_target_of(item)
    }
    other_plugin_keys = {
        _plugin_claim_key(_plugin_target_of(t))
        for t in other_claims["plugins"]
        if _plugin_target_of(t)
    }
    plugins = data.get("plugin")
    if isinstance(plugins, list) and added_plugin_keys:
        if claims_unknown:
            kept_unknown = True
        else:
            def _entry_key(entry_item) -> str:
                target = (
                    entry_item[0]
                    if isinstance(entry_item, list) and entry_item
                    else entry_item
                )
                return _plugin_claim_key(target) if target else ""

            kept = [
                entry_item
                for entry_item in plugins
                if not (
                    _entry_key(entry_item) in added_plugin_keys
                    and _entry_key(entry_item) not in other_plugin_keys
                )
            ]
            if len(kept) != len(plugins):
                data["plugin"] = kept
                changed = True
                removed += len(plugins) - len(kept)
    # v2: `plugins` holds {"package", "options"} entries recorded in
    # plugins_added; remove only this pack's packages not claimed elsewhere.
    plugins_v2 = data.get("plugins")
    if isinstance(plugins_v2, list) and added_plugin_keys:
        if claims_unknown:
            kept_unknown = True
        else:
            kept_v2 = [
                entry_item
                for entry_item in plugins_v2
                if not (
                    _plugin_claim_key(_plugin_target_of(entry_item)) in added_plugin_keys
                    and _plugin_claim_key(_plugin_target_of(entry_item)) not in other_plugin_keys
                )
            ]
            if len(kept_v2) != len(plugins_v2):
                data["plugins"] = kept_v2
                changed = True
                removed += len(plugins_v2) - len(kept_v2)
    if kept_unknown:
        log_warn(
            f"{config_file.name}: remaining packs' claims are unknown; "
            "kept installer-added registrations"
        )

    # Journaled leaves (scalars, dicts and lists): remove only while the current
    # value still hashes to the value the installer wrote (B3/D50). A leaf the
    # user edited, reordered, deleted or replaced is left in place with a WARNING
    # naming the JSON Pointer.
    leaves = entry.get("config_keys_added") or []
    for item in sorted(
        leaves,
        key=lambda it: _json_ptr_sort_key(
            it.get("ptr", "") if isinstance(it, dict) else str(it)
        ),
        reverse=True,
    ):
        if isinstance(item, str):
            ptr, expected = item, ""
        elif isinstance(item, dict) and isinstance(item.get("ptr"), str):
            ptr, expected = item["ptr"], str(item.get("sha256") or "")
        else:
            continue
        if not ptr:
            continue
        if (
            ptr == "/default_agent"
            and isinstance(entry.get("default_agent_set"), str)
            and entry.get("default_agent_set")
        ):
            # N1: default_agent has explicit cross-pack ownership logic below.
            continue
        current = _json_ptr_get(data, ptr)
        if current is _MISSING:
            log_warn(
                f"{config_file.name}: {ptr} no longer present; nothing to remove"
            )
            continue
        if not expected:
            log_warn(
                f"{config_file.name}: {ptr} has no recorded hash; left in place"
            )
            continue
        if _value_sha256(current) != expected:
            log_warn(
                f"{config_file.name}: {ptr} changed since install; left in place"
            )
            continue
        if _json_ptr_delete(data, ptr):
            changed = True
            removed += 1

    # Recorded containers, only when they were created and are empty now.
    for ptr in sorted(
        entry.get("config_containers_created") or [],
        key=_json_ptr_sort_key,
        reverse=True,
    ):
        if _json_ptr_container_empty(data, ptr) and _json_ptr_delete(data, ptr):
            changed = True
            removed += 1

    # N1/D56: default_agent ownership across packs. `current_default` is the value
    # observed before any removal in this call.
    p_target = entry.get("default_agent_set")
    if isinstance(p_target, str) and p_target:
        original = entry.get("default_agent_previous", _DEFAULT_AGENT_ABSENT)
        if remaining_claims:
            remaining_targets = {target for _, target in remaining_claims}
            if current_default == p_target:
                newest_target = max(remaining_claims, key=lambda item: item[0])[1]
                if data.get("default_agent") != newest_target:
                    data["default_agent"] = newest_target
                    changed = True
            # A value the user set later (neither this pack's target nor a
            # remaining claimant's target) is never overridden.
        elif current_default == p_target or current_default == original:
            if original == _DEFAULT_AGENT_ABSENT:
                if "default_agent" in data:
                    del data["default_agent"]
                    changed = True
                    removed += 1
            elif data.get("default_agent") != original:
                data["default_agent"] = original
                changed = True

    if _empty_or_schema_only(data):
        if entry.get("config_file_created"):
            _remove_path(config_file, scope_root=config_file.parent, global_dirs=[])
            log(f"    - {config_file.name} (empty, created by installer; removed)")
            return removed + 1
        # Pre-existing file that is now empty: keep the file, persist removals.
    if changed:
        # F6(a): the uninstall-side writer also backs up before mutating.
        _write_config(
            config_file,
            data,
            CollisionContext(config_file.parent, registry, pack_name),
        )
        log_success(f"{config_file.name} (removed journaled entries)")
        return removed + 1
    return removed


def _finalize_registry_removal(
    reg_path: Path, registry: dict, packs: dict, scope_root: Path, project: bool
) -> int:
    """Save the registry, or remove it (and generated state) when empty."""
    if packs:
        registry["packs"] = packs
        save_registry(reg_path, registry)
        log_success("installed-packs.json (registry updated)")
        return 1
    _remove_path(reg_path, scope_root=Path(scope_root), global_dirs=[])
    if project:
        index = Path(scope_root) / ".opencode" / "skill-index.json"
        if index.is_file():
            _remove_path(index, scope_root=Path(scope_root), global_dirs=[])
        dot = Path(scope_root) / ".opencode"
        if dot.is_dir():
            for sub in (V2_PLUGIN_DIR,):
                subdir = dot / sub
                if subdir.is_dir():
                    _prune_empty_dirs(subdir, Path(scope_root))
            _prune_empty_dirs(dot, Path(scope_root))
    else:
        # Unit 2a: the global skill index lives under the global config root.
        index = Path(scope_root) / "skill-index.json"
        if index.is_file():
            _remove_path(index, scope_root=Path(scope_root), global_dirs=[])
        for sub in ("skills", "commands", "agents", "plugin", V2_PLUGIN_DIR):
            subdir = Path(scope_root) / sub
            if subdir.is_dir():
                _prune_empty_dirs(subdir, Path(scope_root))
    log_success("installed-packs.json (removed empty registry)")
    return 1


def _report_kept_backups(scope_root: Path) -> None:
    """Print one line naming the ``*.bak`` safety artifacts kept (D18/D21)."""
    scope_root = Path(scope_root)
    backups = sorted(scope_root.glob("opencode.json.*.bak"))
    claude = scope_root / ".claude"
    if claude.is_dir():
        backups += sorted(claude.glob("settings.json.*.bak"))
    if backups:
        log("kept backups: " + ", ".join(str(p) for p in backups))
    else:
        log("kept backups: none")


def install_result_exit_code(success_count: int, total_count: int) -> int:
    """Exit code for an install run: 0 only when every requested pack succeeded."""
    return 0 if (0 < success_count == total_count) else 1


def _remove_legacy_skill(
    skill_dir: Path,
    skill_name: str,
    pack_dir: Path | None,
    target: Path,
    registry: dict,
    pack_name: str,
    exclude: set[str],
    global_dirs: list[Path] | None,
    protected: set[Path] | None = None,
    claimed: ClaimSet | None = None,
) -> int:
    """Remove a legacy (no-``files``) skill directory file by file (D48/F2).

    Files that another pack lists in ``skills`` are kept; user files (not in the
    pack source) are kept; ``protected``/``claimed`` paths are kept; the
    directory is removed only through ``_remove_path`` (never a bare rmdir) and
    only when empty.
    """
    for other_name, other in (registry.get("packs") or {}).items():
        if other_name == pack_name or other_name in exclude or not isinstance(other, dict):
            continue
        if skill_name in (other.get("skills") or []):
            log(f"    = skills/{skill_name}/ shared by {other_name}; left in place")
            return 0
    skill_dir = Path(skill_dir)
    target = Path(target)
    # F2: validate containment before touching anything (a skill name may be
    # ``../outside-empty-dir``).
    err = _validate_destination(skill_dir, None, target, global_dirs or [])
    if err:
        log_error(f"refusing to remove {skill_dir}: outside the allowed roots")
        return 0
    if skill_dir.is_symlink():
        return 1 if _remove_path(skill_dir, scope_root=target, global_dirs=global_dirs) else 0
    if not skill_dir.is_dir():
        return 0
    protected_paths = {Path(p) for p in (protected or set())}
    source_dir = None
    if pack_dir is not None:
        candidate = Path(pack_dir) / ".opencode" / "skills" / skill_name
        if candidate.is_dir():
            source_dir = candidate
    removed = 0
    for child in sorted(skill_dir.rglob("*"), key=lambda p: len(p.parts), reverse=True):
        if child.is_dir() and not child.is_symlink():
            continue
        if child in protected_paths or (
            claimed is not None and claimed.claims_path(child, target)
        ):
            protected_paths.add(child)
            continue
        if source_dir is not None:
            rel_in = child.relative_to(skill_dir)
            if not (source_dir / rel_in).is_file():
                protected_paths.add(child)
                continue  # user file: keep
        if _remove_path(
            child,
            scope_root=target,
            global_dirs=global_dirs,
            protected=protected_paths,
            claimed=claimed,
        ):
            removed += 1
    # F2: remove the directory only through the primitive; kept files survive.
    _remove_path(
        skill_dir,
        scope_root=target,
        global_dirs=global_dirs,
        protected=protected_paths,
        claimed=claimed,
    )
    _prune_empty_dirs(skill_dir.parent, target)
    return removed


def uninstall_pack(
    pack_alias: str,
    target: Path,
    plat_dirs: dict,
    platforms_data: dict,
    script_root: Path,
    offline: bool,
    github_token: str | None = None,
    skill_filter: list[str] | None = None,
) -> int:
    """Uninstall a pack. Returns number of items removed.

    With skill_filter, only those skills are removed (F2 granular uninstall);
    the registry entry is kept while other skills remain.
    """
    global_dirs = _configured_global_dirs(platforms_data)
    # Resolve pack name from alias (B7: canonical key for every selection path)
    is_community = pack_alias.startswith("community/")
    if is_community:
        owner, repo, _ = _parse_community_spec(pack_alias)
        if not owner or not repo:
            log_error(f"Invalid community pack spec: {pack_alias}")
            return 0
        pack_name = f"community--{owner}--{repo}"
        pack_dir = None
        manifest = None
        legacy_names: list[str] = []
    else:
        pack_name = _canonical_pack_key(pack_alias)
        pack_dir = None
        manifest = None
        legacy_names = []

    # D51/B7: resolve the installed registry entry BEFORE requiring a local
    # source directory. The load canonicalizes keys, so a legacy-keyed entry is
    # found by its canonical name; entries with `files` need no local source.
    reg_path = find_registry_path(target, plat_dirs)
    if not reg_path.is_file():
        log_error(f"No installed-packs.json found at {reg_path}. Nothing to uninstall.")
        return 0
    txn = RegistryTxn.load(reg_path)
    registry = txn.data
    packs = txn.packs

    stored_key = pack_name if pack_name in packs else None
    entry = packs.get(stored_key) if stored_key is not None else None
    if entry is None and not is_community:
        pack_dir = find_pack_dir(pack_name)
        manifest = load_manifest(pack_dir) if pack_dir is not None else None
        legacy_names = manifest.get("legacy_names", []) if manifest else []
        for ln in legacy_names:
            if ln in packs:
                stored_key = ln
                entry = packs[ln]
                break
    if entry is None:
        log_error(f"Pack '{pack_alias}' ({pack_name}) is not installed. Nothing to uninstall.")
        return 0

    print(f"\n  Uninstalling pack: {pack_name} (alias: {pack_alias})", file=sys.stderr)
    removed = 0

    # Read skills/commands/agents list — registry is authoritative for what
    # was actually installed (partial --skill installs), fallback to manifest
    has_files = isinstance(entry, dict) and "files" in entry
    if not has_files and not is_community:
        # Legacy field-based removal needs the local source; entries with
        # `files` never do.
        if manifest is None:
            pack_dir = find_pack_dir(pack_name)
            manifest = load_manifest(pack_dir) if pack_dir is not None else None
        if manifest is None:
            log_error(f"Pack not found: {pack_name}")
            return 0
        legacy_names = manifest.get("legacy_names", []) or legacy_names
    exclude_names = set(legacy_names)
    skills_list = entry.get("skills") or (manifest or {}).get("skills", [])
    commands_list = entry.get("commands") or (manifest or {}).get("commands", [])
    plugins_list = entry.get("plugins") or []
    if not plugins_list and manifest:
        plugins_list = [
            target_rel
            for _source, target_rel, _options in (
                _normalize_plugin_entry(e) for e in (manifest.get("plugins") or [])
            )
        ]

    # F2: granular skill removal — only owned, unshared files of the named
    # skills are removed; the registry entry is kept while other skills remain.
    if skill_filter:
        entry_skills = entry.get("skills") if isinstance(entry, dict) else None
        if not isinstance(entry_skills, list) or any(
            name not in entry_skills for name in skill_filter
        ):
            unknown = [n for n in skill_filter if n not in (entry_skills or [])]
            log_error(
                f"{pack_name}: skill(s) not installed in this scope: "
                f"{', '.join(unknown) or ', '.join(skill_filter)}. Nothing removed."
            )
            return -1

        skills_dir_partial = plat_dirs.get("skills_dir")
        if skills_dir_partial:
            for skill_name in skill_filter:
                skill_dir = Path(skills_dir_partial) / skill_name
                prefix = _norm_rel(_path_rel_to_target(skill_dir, target))
                if has_files:
                    claimed = _claimed_files(registry, pack_name, exclude_names, target)
                    kept_files: list[str] = []
                    for rel in entry.get("files") or []:
                        norm = _norm_rel(rel)
                        under_skill = norm == prefix or norm.startswith(prefix + "/")
                        path = _resolve_registry_path(rel, target)
                        if (
                            not under_skill
                            or claimed.claims_path(path, target)
                            or norm.endswith(".bak")
                        ):
                            kept_files.append(rel)
                            continue
                        if norm in (entry.get("preexisting_identical") or []):
                            kept_files.append(rel)
                            continue
                        err = _containment_error(rel, target, global_dirs)
                        if err:
                            log_error(err)
                            kept_files.append(rel)
                            continue
                        if path.is_file() or path.is_symlink():
                            if _remove_path(path, scope_root=target, global_dirs=global_dirs):
                                removed += 1
                            _prune_empty_dirs(path.parent, target)
                    entry["files"] = kept_files
                    if skill_dir.is_dir():
                        _prune_empty_dirs(skill_dir, target)
                else:
                    # Legacy entry: remove the skill's files one by one (D48).
                    removed += _remove_legacy_skill(
                        skill_dir,
                        skill_name,
                        pack_dir,
                        target,
                        registry,
                        pack_name,
                        exclude_names,
                        global_dirs,
                        protected={
                            target / _norm_rel(p)
                            for p in (entry.get("preexisting_identical") or [])
                        },
                        claimed=_claimed_files(
                            registry, pack_name, exclude_names, target
                        ),
                    )

        remaining = [name for name in entry_skills if name not in skill_filter]
        entry["skills"] = remaining
        if remaining:
            txn.commit()
            log_success("installed-packs.json (registry updated)")
            _report_kept_backups(target)
            print(f"\n  Uninstall complete: {removed} items removed.", file=sys.stderr)
            return removed
        # No skill of this pack remains: fall through to the full uninstall.

    if has_files:
        # Unit 1b: ownership-driven removal — never touch unowned files.
        removed += _remove_owned_files(
            target, pack_name, entry, registry, exclude_names, global_dirs
        )
        config_file_rel = plat_dirs.get("config_file")
        if config_file_rel and not is_community:
            config_path = (
                Path(config_file_rel)
                if Path(config_file_rel).is_absolute()
                else target / config_file_rel
            )
            removed += _remove_owned_config(
                pack_name,
                entry,
                config_path,
                registry,
                exclude_names,
            )
        # D17: revert only the recorded Claude hook entries.
        hook_claims, hook_unknown = _scope_config_claims(
            registry, pack_name, exclude_names
        )
        removed += _remove_owned_hooks(
            target / ".claude" / "settings.json", entry,
            other_hooks=hook_claims["hooks"], unknown=hook_unknown,
        )
        if (target / ".claude").is_dir():
            _prune_empty_dirs(target / ".claude", target)
    else:
        # Legacy entry (old installer): field-based removal + legacy adoption.
        # Remove skill directories (legacy: files one by one, D48)
        pf_claimed = _claimed_files(registry, pack_name, exclude_names, target)
        pf_protected = {
            _resolve_registry_path(p, target)
            for p in (entry.get("preexisting_identical") or []) if p
        }
        skills_dir = plat_dirs.get("skills_dir")
        if skills_dir:
            for skill_name in skills_list:
                removed += _remove_legacy_skill(
                    Path(skills_dir) / skill_name,
                    skill_name,
                    pack_dir,
                    target,
                    registry,
                    pack_name,
                    exclude_names,
                    global_dirs,
                    protected=pf_protected,
                    claimed=pf_claimed,
                )

        # Remove command files/directories (shared-claim + provenance aware)
        commands_dir = plat_dirs.get("commands_dir")
        if commands_dir:
            for cmd in commands_list:
                cmd_dir = Path(commands_dir) / cmd
                cmd_file = Path(commands_dir) / f"{cmd}.md"
                for cand in (cmd_dir, cmd_file):
                    if not (cand.is_dir() or cand.is_file()):
                        continue
                    if cand in pf_protected or pf_claimed.claims_path(cand, target):
                        continue
                    if _remove_path(
                        cand,
                        scope_root=target,
                        global_dirs=global_dirs,
                        protected=pf_protected,
                        claimed=pf_claimed,
                    ):
                        removed += 1

        # Remove agent artifacts (owned paths when recorded, else dir-only legacy)
        agents_dir = plat_dirs.get("agents_dir")
        removed += remove_agent_entries(
            entry,
            (manifest or {}).get("agents", []),
            target,
            agents_dir,
            global_dirs,
            registry=registry,
            pack_name=pack_name,
            exclude=exclude_names,
            protected=pf_protected,
        )

        # Remove pack-declared plugin files + their registrations (#289)
        if plugins_list:
            for rel in plugins_list:
                plugin_file = _resolve_registry_path(rel, target)
                if plugin_file in pf_protected or pf_claimed.claims_path(plugin_file, target):
                    continue
                if plugin_file.is_file():
                    if _remove_path(
                        plugin_file,
                        scope_root=target,
                        global_dirs=global_dirs,
                        protected=pf_protected,
                    ):
                        removed += 1
            plugin_config_rel = plat_dirs.get("config_file")
            if plugin_config_rel and not is_community:
                plugin_cfg_path = (
                    Path(plugin_config_rel)
                    if Path(plugin_config_rel).is_absolute()
                    else target / plugin_config_rel
                )
                other_claims, other_unknown = _scope_config_claims(
                    registry, pack_name, exclude_names
                )
                if other_unknown:
                    log_warn(
                        f"{plugin_cfg_path.name}: a remaining pack's plugin claims "
                        "are unknown; keeping legacy registrations"
                    )
                else:
                    remove_plugins_from_config(
                        plugin_cfg_path, plugins_list,
                        claimed_targets=other_claims["plugins"],
                    )

        # Remove plugin runtime assets this pack owns (shared lib is preserved)
        removed += remove_plugin_assets(
            target, pack_name, entry, registry, global_dirs, protected=pf_protected
        )

        # Adopt and remove paths the old installer always overwrote (D2/D12).
        if not is_community:
            removed += _remove_legacy_adopted_paths(
                target,
                pack_dir,
                pack_name,
                manifest,
                entry,
                registry,
                exclude_names,
                global_dirs,
                protected=pf_protected,
            )

    # Remove AGENTS.md inline section
    instructions_file = plat_dirs.get("instructions_file")
    if instructions_file:
        inst_path = Path(instructions_file) if Path(instructions_file).is_absolute() else target / instructions_file
        _remove_inline_section(inst_path, pack_name, legacy_names)

    # Remove L1 rules file and its AGENTS.md reference row.
    # D32: an entry with `files` removes the rules file only through ownership
    # (the install step may have deliberately preserved an unowned differing
    # file). The by-name removal is kept only for legacy entries.
    l1_name = L1_PACK_MAP.get(pack_name)
    if l1_name:
        if not has_files:
            rules_file = target / ".opencode" / "agents-rules" / l1_name
            if (
                rules_file.is_file()
                and rules_file not in pf_protected
                and not pf_claimed.claims_path(rules_file, target)
            ):
                if _remove_path(
                    rules_file,
                    scope_root=target,
                    global_dirs=global_dirs,
                    protected=pf_protected,
                ):
                    removed += 1

        if instructions_file:
            inst_path = Path(instructions_file) if Path(instructions_file).is_absolute() else target / instructions_file
            _remove_rules_file_reference(inst_path, l1_name)

    # Remove pack-owned legacy config entries (legacy entries only; new entries
    # were already reverted precisely from mcp_servers_added/plugins_added).
    config_file_rel = plat_dirs.get("config_file")
    if not has_files and config_file_rel and not is_community:
        config_path = Path(config_file_rel) if Path(config_file_rel).is_absolute() else target / config_file_rel
        if pack_dir is not None:
            remove_unique_config_entries(
                pack_name,
                config_path,
                registry,
                pack_dir,
                manifest,
                CollisionContext(config_path.parent, registry, pack_name),
            )

    # Remove registry entry (canonical key, the key the entry was stored under,
    # and any manifest legacy names).
    changed = False
    for key in {pack_name, stored_key, *legacy_names}:
        if key is not None and key in packs:
            del packs[key]
            changed = True
    if changed:
        removed += _finalize_registry_removal(reg_path, registry, packs, target, project=True)

    _report_kept_backups(target)
    print(f"\n  Uninstall complete: {removed} items removed.", file=sys.stderr)
    return removed


# ---------------------------------------------------------------------------
# Phase 4: Global uninstall
# ---------------------------------------------------------------------------
def uninstall_global_pack(
    pack_alias: str,
    plat_dirs: dict,
    platforms_data: dict,
    script_root: Path,
    offline: bool,
    github_token: str | None = None,
) -> int:
    """Uninstall a pack from global directory. Returns number of items removed."""
    global_dirs = _configured_global_dirs(platforms_data)
    is_community = pack_alias.startswith("community/")
    if is_community:
        owner, repo, _ = _parse_community_spec(pack_alias)
        if not owner or not repo:
            log_error(f"Invalid community pack spec: {pack_alias}")
            return 0
        pack_name = f"community--{owner}--{repo}"
        pack_dir = None
        manifest = None
        legacy_names: list[str] = []
    else:
        pack_name = _canonical_pack_key(pack_alias)
        pack_dir = None
        manifest = None
        legacy_names = []

    # Get global skills dir
    skills_dir = plat_dirs.get("skills_dir")
    if not skills_dir:
        log_warn("This platform does not support global skill installation. Nothing to uninstall.")
        return 0

    # Find global registry (D51/B7: resolve the entry before any local source)
    skills_dir_path = Path(skills_dir)
    reg_path = skills_dir_path.parent / "installed-packs.json"
    if not reg_path.is_file():
        log_error(f"No installed-packs.json found at {reg_path}. Nothing to uninstall.")
        return 0
    txn = RegistryTxn.load(reg_path)
    registry = txn.data
    packs = txn.packs

    stored_key = pack_name if pack_name in packs else None
    entry = packs.get(stored_key) if stored_key is not None else None
    if entry is None and not is_community:
        pack_dir = find_pack_dir(pack_name)
        manifest = load_manifest(pack_dir) if pack_dir is not None else None
        legacy_names = manifest.get("legacy_names", []) if manifest else []
        for ln in legacy_names:
            if ln in packs:
                stored_key = ln
                entry = packs[ln]
                break
    if entry is None:
        log_error(f"Pack '{pack_alias}' ({pack_name}) is not installed globally. Nothing to uninstall.")
        return 0

    print(f"\n  Uninstalling pack (global): {pack_name} (alias: {pack_alias})", file=sys.stderr)
    removed = 0

    # Read entry and skills/commands list
    has_files = isinstance(entry, dict) and "files" in entry
    if not has_files and not is_community:
        if manifest is None:
            pack_dir = find_pack_dir(pack_name)
            manifest = load_manifest(pack_dir) if pack_dir is not None else None
        if manifest is None:
            log_error(f"Pack not found: {pack_name}")
            return 0
        legacy_names = manifest.get("legacy_names", []) or legacy_names
    exclude_names = set(legacy_names)
    if is_community:
        skills_list = entry.get("skills", [])
        commands_list = entry.get("commands", [])
    else:
        skills_list = entry.get("skills") or (manifest or {}).get("skills", [])
        commands_list = entry.get("commands") or (manifest or {}).get("commands", [])

    # Unit 1b: ownership-driven removal (D9)
    if has_files:
        removed += _remove_owned_files(
            reg_path.parent, pack_name, entry, registry, exclude_names, global_dirs
        )
    else:
        # Remove skills from global dir (legacy: files one by one, D48)
        legacy_protected = {
            _resolve_registry_path(p, reg_path.parent)
            for p in (entry.get("preexisting_identical") or []) if p
        }
        legacy_claimed = _claimed_files(
            registry, pack_name, exclude_names, reg_path.parent
        )
        for skill_name in skills_list:
            removed += _remove_legacy_skill(
                skills_dir_path / skill_name,
                skill_name,
                pack_dir,
                reg_path.parent,
                registry,
                pack_name,
                exclude_names,
                global_dirs,
                protected=legacy_protected,
                claimed=legacy_claimed,
            )

        # Remove commands from global dir
        commands_dir = plat_dirs.get("commands_dir")
        if commands_dir:
            commands_dir_path = Path(commands_dir)
            for cmd in commands_list:
                cmd_dir = commands_dir_path / cmd
                cmd_file = commands_dir_path / f"{cmd}.md"
                for cand in (cmd_dir, cmd_file):
                    if not (cand.is_dir() or cand.is_file()):
                        continue
                    if cand in legacy_protected or legacy_claimed.claims_path(
                        cand, reg_path.parent
                    ):
                        continue
                    if _remove_path(
                        cand,
                        scope_root=reg_path.parent,
                        global_dirs=global_dirs,
                        protected=legacy_protected,
                        claimed=legacy_claimed,
                    ):
                        removed += 1

        # D9: remove recorded global agent artifacts left by older installs
        for rel in entry.get("agent_paths") or []:
            path = _resolve_registry_path(rel, reg_path.parent)
            if path in legacy_protected or legacy_claimed.claims_path(
                path, reg_path.parent
            ):
                continue
            if path.is_file() or path.is_dir() or path.is_symlink():
                if _remove_path(
                    path,
                    scope_root=reg_path.parent,
                    global_dirs=global_dirs,
                    protected=legacy_protected,
                ):
                    removed += 1
                _prune_empty_dirs(path.parent, reg_path.parent)

    # D53/D55/D56: revert installer config edits (global opencode config).
    config_path: Path | None = None
    if plat_dirs.get("config_file"):
        config_path = Path(plat_dirs["config_file"])
    elif reg_path.name == "installed-packs.json":
        config_path = reg_path.parent / "opencode.json"
    if (
        config_path is not None
        and config_path.is_file()
        and not is_community
    ):
        removed += _remove_owned_config(
            pack_name, entry, config_path, registry, exclude_names
        )

    # Remove registry entry
    changed = False
    for key in {pack_name, stored_key, *legacy_names}:
        if key is not None and key in packs:
            del packs[key]
            changed = True
    if changed:
        removed += _finalize_registry_removal(
            reg_path, registry, packs, reg_path.parent, project=False
        )

    _report_kept_backups(reg_path.parent)
    print(f"\n  Uninstall complete: {removed} items removed.", file=sys.stderr)
    return removed


# ---------------------------------------------------------------------------
# Phase 4: Claude Code hooks installation
# ---------------------------------------------------------------------------


def merge_claude_hooks(settings_file: Path, ctx: "CollisionContext | None" = None):
    """Merge fish-trail hooks into .claude/settings.json (D17).

    Written with the same mechanics as ``opencode.json`` (strict JSON, atomic
    write, backup). Only the hook entries actually appended are recorded in
    ``ctx.hooks_added`` so uninstall can revert exactly those.
    """
    hooks_config = {
        "hooks": {
            "UserPromptSubmit": [
                {"hooks": [{"type": "command", "command": "bash .claude/hooks/fish-trail-gateway.sh", "timeout": 5}]}
            ],
            "PreCompact": [
                {"hooks": [{"type": "command", "command": "bash .claude/hooks/fish-trail-precompact.sh", "timeout": 5}]}
            ],
            "PostCompact": [
                {"hooks": [{"type": "command", "command": "bash .claude/hooks/fish-trail-postcompact.sh", "timeout": 5}]}
            ],
        }
    }

    settings: dict = {}
    existed = settings_file.is_file()
    if existed:
        try:
            settings = json.loads(settings_file.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, ValueError) as exc:
            log_error(f"{settings_file.name}: not strict JSON ({type(exc).__name__}); left untouched")
            return
        if not isinstance(settings, dict):
            log_error(f"{settings_file.name}: not a JSON object; left untouched")
            return

    original_hooks = settings.get("hooks")
    hooks_object_existed = isinstance(original_hooks, dict)
    original_events = set(original_hooks.keys()) if hooks_object_existed else set()
    hooks = settings.get("hooks")
    if not isinstance(hooks, dict):
        hooks = {}
        settings["hooks"] = hooks

    added: list = []
    for event_name, event_groups in hooks_config["hooks"].items():
        existing = hooks.get(event_name)
        if not isinstance(existing, list):
            existing = []
            hooks[event_name] = existing
        existing_commands = {
            hook.get("command")
            for group in existing
            if isinstance(group, dict)
            for hook in group.get("hooks", [])
            if isinstance(hook, dict) and hook.get("command")
        }
        for group in event_groups:
            new_command = next(
                (
                    hook.get("command")
                    for hook in group.get("hooks", [])
                    if hook.get("command") and hook.get("command") not in existing_commands
                ),
                None,
            )
            if new_command is not None:
                existing.append(group)
                added.append({"event": event_name, "command": new_command})
                existing_commands.add(new_command)

    if added:
        if ctx is not None:
            # B13: record exactly what the installer created so uninstall never
            # prunes a pre-existing `hooks` object or a pre-existing event list.
            if not existed:
                ctx.hooks_file_created = True
            if not hooks_object_existed:
                ctx.hooks_object_created = True
            for event_name in hooks_config["hooks"]:
                if event_name not in original_events:
                    ctx.hooks_containers_created.add(event_name)
        _write_config(settings_file, settings, ctx, journal=False)
        log_success(".claude/settings.json (hooks merged)")
        if ctx is not None:
            ctx.hooks_added.extend(added)

    if ctx is not None:
        # D35: keep only hook records still present in the settings file.
        hooks_map = settings.get("hooks")
        hooks_map = hooks_map if isinstance(hooks_map, dict) else {}
        present = {
            hook.get("command")
            for groups in hooks_map.values()
            if isinstance(groups, list)
            for group in groups
            if isinstance(group, dict)
            for hook in group.get("hooks", [])
            if isinstance(hook, dict) and hook.get("command")
        }
        ctx.hooks_added = [
            rec
            for rec in ctx.hooks_added
            if isinstance(rec, dict)
            and rec.get("event") in hooks_map
            and rec.get("command") in present
        ]


def _remove_owned_hooks(
    settings_file: Path, entry: dict, other_hooks=None, unknown: bool = False
) -> int:
    """Remove only hook entries/containers the installer created (D17/B13/W3).

    Removal candidates are the pack's own ``hooks_added`` records; any remaining
    pack's claim (``other_hooks``) protects them. When the remaining packs' claims
    are unknown, every record is kept with one notice. A pre-existing ``hooks``
    object or event list is never pruned, and a pre-existing ``settings.json`` is
    never deleted even when it becomes empty.
    """
    settings_file = Path(settings_file)
    records = list(entry.get("hooks_added") or [])
    other_hooks = set(other_hooks or set())
    if not records or not settings_file.is_file():
        return 0
    if unknown:
        log_warn(
            f"{settings_file.name}: remaining packs' hook claims are unknown; "
            "kept installer-added hooks"
        )
        return 0
    try:
        settings = json.loads(settings_file.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        log_warn(f"{settings_file.name}: not strict JSON ({type(exc).__name__}); left untouched")
        return 0
    if not isinstance(settings, dict):
        log_warn(f"{settings_file.name}: not a JSON object; left untouched")
        return 0
    # F6(a): back up before this uninstall-side config mutation.
    backup_ctx = CollisionContext(
        settings_file.parent, {"packs": {}, "version": "2.0"}, "_uninstall"
    )
    hooks = settings.get("hooks")
    if not isinstance(hooks, dict):
        return 0

    changed = False
    touched_events: set = set()
    for rec in records:
        if not isinstance(rec, dict):
            continue
        event = rec.get("event")
        command = rec.get("command")
        if not event or not command:
            continue
        if f"{event}|{command}" in other_hooks:
            continue
        groups = hooks.get(event)
        if not isinstance(groups, list):
            continue
        kept = [
            group
            for group in groups
            if not (
                isinstance(group, dict)
                and any(
                    isinstance(hook, dict) and hook.get("command") == command
                    for hook in group.get("hooks", [])
                )
            )
        ]
        if len(kept) != len(groups):
            hooks[event] = kept
            touched_events.add(event)
            changed = True

    created_events = set(entry.get("hooks_containers_created") or [])
    object_created = bool(entry.get("hooks_object_created"))
    file_created = bool(entry.get("hooks_file_created"))

    # B13/W3: prune an event list that the installer created OR that we just
    # emptied by removing the last installer hook from it.
    for event in list(hooks.keys()):
        if (
            (event in created_events or event in touched_events)
            and isinstance(hooks[event], list)
            and not hooks[event]
        ):
            del hooks[event]
            changed = True
    # B13: drop the `hooks` object only when the installer created it.
    if object_created and not hooks:
        settings.pop("hooks", None)
        changed = True

    if _empty_or_schema_only(settings):
        if file_created:
            _remove_path(settings_file, scope_root=settings_file.parent, global_dirs=[])
            log(f"    - {settings_file.name} (empty, created by installer; removed)")
            return 1
        # A pre-existing file that became empty is kept, only its removals saved.
        if changed:
            _write_config(settings_file, settings, backup_ctx)
            return 1
        return 0
    if changed:
        _write_config(settings_file, settings, backup_ctx)
        log_success(f"{settings_file.name} (removed hook entries)")
        return 1
    return 0


# ---------------------------------------------------------------------------
# Phase 4: v0.9.x → v1.4.x Migration
# ---------------------------------------------------------------------------
# PACK_RENAMES is defined once, near the top of the file (B7).

SKILL_RENAMES = {
    "context-router": "fish-trail",
    "petfish-companion": "fish-brain",
    "marketplace-connector": "fish-market",
    "project-initializer": "fish-init",
    "anti-sycophancy-calibration": "fish-calibrate",
    "petfish-style-rewriter": "fish-style",
    "skill-trust-governance": "fish-guard",
}

RULES_RENAMES = {
    "context-router.md": "fish-trail.md",
}


# Exact patterns the historical v0.9 migration performed
# (``git show HEAD:install.py``, migrate_legacy_v0_9):
#   1. text-level replacements, in order:
#        "context-router/mcp" -> "fish-trail/mcp"
#        "context-router/"    -> "fish-trail/"
#   2. JSON-level, inside ``mcp["context-state"]`` only: the bare token
#      "context-router" -> "fish-trail" in command/args (str or list items),
#      cwd, PETFISH_STATE_DIR and each string value of env.
# The bare token is never replaced in prose or ordinary keys, so documentation
# and user values that merely mention "context-router" are left intact.
_MCP_PATH_PATTERNS = (
    ("context-router/mcp", "fish-trail/mcp"),
    ("context-router/", "fish-trail/"),
)


def _replace_mcp_path_patterns(text: str) -> str:
    for old, new in _MCP_PATH_PATTERNS:
        text = text.replace(old, new)
    return text


def _migrate_mcp_paths(config: dict) -> bool:
    """Apply only the replacements the legacy v0.9 migration performed."""
    changed = False

    def walk(obj) -> None:
        nonlocal changed
        if isinstance(obj, dict):
            for key in list(obj.keys()):
                value = obj[key]
                new_key = (
                    _replace_mcp_path_patterns(key) if isinstance(key, str) else key
                )
                if new_key != key:
                    if new_key in obj:
                        log_warn(
                            f"    ! migration: cannot rename key {key!r} to "
                            f"{new_key!r} (target exists); left unchanged"
                        )
                    else:
                        del obj[key]
                        obj[new_key] = value
                        key = new_key
                        changed = True
                if isinstance(value, str):
                    new_value = _replace_mcp_path_patterns(value)
                    if new_value != value:
                        obj[key] = new_value
                        changed = True
                else:
                    walk(value)
        elif isinstance(obj, list):
            for index, value in enumerate(obj):
                if isinstance(value, str):
                    new_value = _replace_mcp_path_patterns(value)
                    if new_value != value:
                        obj[index] = new_value
                        changed = True
                else:
                    walk(value)

    walk(config)

    mcp = config.get("mcp")
    server = mcp.get("context-state") if isinstance(mcp, dict) else None
    if isinstance(server, dict):
        for field in ("command", "args"):
            value = server.get(field)
            if isinstance(value, str):
                if "context-router" in value:
                    server[field] = value.replace("context-router", "fish-trail")
                    changed = True
            elif isinstance(value, list):
                new_list = [
                    item.replace("context-router", "fish-trail")
                    if isinstance(item, str) and "context-router" in item
                    else item
                    for item in value
                ]
                if new_list != value:
                    server[field] = new_list
                    changed = True
        for field in ("cwd", "PETFISH_STATE_DIR"):
            value = server.get(field)
            if isinstance(value, str) and "context-router" in value:
                server[field] = value.replace("context-router", "fish-trail")
                changed = True
        env = server.get("env")
        if isinstance(env, dict):
            for env_key, env_value in env.items():
                if isinstance(env_value, str) and "context-router" in env_value:
                    env[env_key] = env_value.replace("context-router", "fish-trail")
                    changed = True
    return changed


def migrate_legacy_v0_9(target: Path, skills_dir_rel: str, config_file_rel: str, rules_dir_rel: str | None):
    """Migrate v0.9.x → v1.4.x artifacts (renamed packs, skills, MCP paths).

    The config rewrite goes through :func:`_write_config` with a context, so a
    timestamped backup is created before the first modification (B10). Only the
    replacements the old migration performed are reproduced; a pack-key rename
    whose target already exists is skipped with a WARNING, never overwritten.
    """
    if not target.is_dir():
        return

    migrated = False

    def find_registry_file(base: Path) -> Path | None:
        for candidate in [
            base / ".opencode" / "installed-packs.json",
            base / ".claude" / "installed-packs.json",
            base / ".agents" / "installed-packs.json",
        ]:
            if candidate.is_file():
                return candidate
        return None

    # Check target dir and home dir for registries
    home = _home_dir()
    for base_dir in [target, home]:
        reg_file = find_registry_file(base_dir)
        if not reg_file or not reg_file.is_file():
            continue
        try:
            reg = json.loads(reg_file.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            continue
        if not isinstance(reg, dict):
            log_warn(
                f"    ! migration: {reg_file.name} is not a JSON object; left untouched"
            )
            continue

        packs = reg.get("packs")
        if isinstance(packs, list):
            dropped = [p for p in packs if not isinstance(p, str)]
            if dropped:
                log_warn(
                    f"    ! migration: {reg_file.name}: ignoring "
                    f"{len(dropped)} non-string registry entr(y/ies)"
                )
            packs = {p: {} for p in packs if isinstance(p, str)}
            reg["packs"] = packs
        elif not isinstance(packs, dict):
            log_warn(
                f"    ! migration: {reg_file.name}: 'packs' is neither an object "
                "nor a list; left untouched"
            )
            continue

        changed = False
        for old_key, new_key in PACK_RENAMES.items():
            if old_key not in packs:
                continue
            if new_key in packs:
                # B10: never overwrite an existing canonical key.
                log_warn(
                    f"    ! migration: {old_key} -> {new_key} skipped; "
                    f"{new_key} already exists"
                )
                continue
            packs[new_key] = packs.pop(old_key)
            log(f"    ↻ Registry: {old_key} -> {new_key}")
            changed = True
            migrated = True

        if changed:
            save_registry(reg_file, reg)

    # Rename skill directories on disk
    abs_skills = target / skills_dir_rel if not Path(skills_dir_rel).is_absolute() else Path(skills_dir_rel)
    if abs_skills.is_dir():
        for old_dir, new_dir in SKILL_RENAMES.items():
            old_path = abs_skills / old_dir
            new_path = abs_skills / new_dir
            if old_path.is_dir():
                if new_path.is_dir():
                    _remove_path(old_path, scope_root=target, global_dirs=[])
                    log(f"    ↻ Removed stale skill dir: {old_dir}/")
                elif _rename_path(
                    old_path, new_path, scope_root=target, global_dirs=[]
                ):
                    log(f"    ↻ Renamed skill dir: {old_dir}/ -> {new_dir}/")
                else:
                    continue
                migrated = True

    # Rename rules files on disk
    if rules_dir_rel:
        abs_rules = target / rules_dir_rel if not Path(rules_dir_rel).is_absolute() else Path(rules_dir_rel)
        if abs_rules.is_dir():
            for old_file, new_file in RULES_RENAMES.items():
                old_path = abs_rules / old_file
                new_path = abs_rules / new_file
                if old_path.is_file():
                    if new_path.is_file():
                        _remove_path(old_path, scope_root=target, global_dirs=[])
                        log(f"    ↻ Removed stale rules file: {old_file}")
                    elif _rename_path(
                        old_path, new_path, scope_root=target, global_dirs=[]
                    ):
                        log(f"    ↻ Renamed rules file: {old_file} -> {new_file}")
                    else:
                        continue
                    migrated = True

    # Update MCP paths in config files (D39: strict JSON, atomic, backup).
    if config_file_rel:
        abs_config = target / config_file_rel if not Path(config_file_rel).is_absolute() else Path(config_file_rel)
        if abs_config.is_file():
            config = None
            try:
                config = json.loads(abs_config.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError) as exc:
                log_warn(
                    f"{abs_config.name}: not strict JSON ({type(exc).__name__}); "
                    "migration left it untouched"
                )
            if config is not None and not isinstance(config, dict):
                log_warn(
                    f"    ! migration: {abs_config.name} is not a JSON object; "
                    "left untouched"
                )
            elif isinstance(config, dict):
                if _migrate_mcp_paths(config):
                    migration_ctx = CollisionContext(
                        target, {"packs": {}, "version": "2.0"}, "_migration"
                    )
                    _write_config(abs_config, config, migration_ctx, journal=False)
                    log(f"    ↻ Updated MCP paths in {config_file_rel}")
                    migrated = True

    if migrated:
        banner("Legacy v0.9.x artifacts migrated to v1.4.x")


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    """Build CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="install.py",
        description="PEtFiSh Skill Pack Installer",
        epilog="Examples:\n"
        "  uv run install.py --pack init --target .\n"
        "  uv run install.py --pack course,deploy --detect\n"
        "  uv run install.py --list\n"
        "  uv run install.py --pack all --platform claude --force\n",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "pack_positional",
        nargs="?",
        default=None,
        help="Pack alias or name (positional, can also use --pack)",
    )
    parser.add_argument(
        "--pack", "-p",
        default=None,
        help="Comma-separated pack aliases or names (e.g. 'init,companion')",
    )
    parser.add_argument(
        "--skill",
        dest="skill_filter",
        action="append",
        default=None,
        metavar="NAME",
        help="Install only the given skill(s) from the pack (repeatable). "
        "Without --pack, the parent pack is resolved from local manifests.",
    )
    parser.add_argument(
        "--target", "-t",
        default=".",
        help="Target directory (default: current directory)",
    )
    parser.add_argument(
        "--platform",
        default="opencode",
        help="Platform name or group: opencode|claude|codex|cursor|copilot|windsurf|antigravity|universal|all|primary|ide|cli",
    )
    parser.add_argument(
        "--detect",
        action="store_true",
        help="Auto-detect platform from target markers",
    )
    parser.add_argument(
        "--force", "-f",
        action="store_true",
        help="Force reinstall/upgrade",
    )
    parser.add_argument(
        "--global",
        dest="global_install",
        action="store_true",
        help="Install to user-level directory",
    )
    parser.add_argument(
        "--list", "-l",
        action="store_true",
        help="List available packs",
    )
    parser.add_argument(
        "--uninstall",
        action="store_true",
        help="Remove a pack",
    )
    parser.add_argument(
        "--upgrade",
        action="store_true",
        help="Refresh already-installed packs without clobbering unowned files",
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        help="Skip network queries",
    )
    parser.add_argument(
        "--branch",
        default=None,
        help="Override git branch/ref (for remote core repo fetch)",
    )
    parser.add_argument(
        "--repo",
        default=None,
        type=_repo_spec,
        metavar="OWNER/NAME",
        help="Override source repo as owner/name (for remote core repo fetch)",
    )
    parser.add_argument(
        "--trust-scan",
        action="store_true",
        help="Run trust scan on community packs",
    )
    parser.add_argument(
        "--github-token",
        default=None,
        help="GitHub auth token",
    )
    parser.add_argument(
        "--default-agent",
        default=None,
        metavar="NAME",
        help="Set OpenCode default_agent (a shipped agent or a built-in)",
    )
    parser.add_argument(
        "--opencode-runtime",
        choices=["auto", "v1", "v2"],
        default="auto",
        help="OpenCode plugin runtime: auto (default) | v1 | v2",
    )
    return parser


def _ctx_has_writes(ctx) -> bool:
    return bool(
        ctx.files
        or ctx.config_keys_added
        or ctx.config_containers_created
        or ctx.mcp_servers_added
        or ctx.mcp_servers_overwritten
        or ctx.plugins_added
        or ctx.hooks_added
    )


def _persist_incomplete_state(txn, ctx, pack_name: str, manifest: dict) -> bool:
    """B4/D51: merge a superset-safe ``incomplete`` entry into the previous one.

    The previous entry is the base, so old skills/commands/agents/plugins/files
    are preserved; current writes are unioned in. The transaction commits.
    """
    if not _ctx_has_writes(ctx):
        return False
    try:
        txn.mark_incomplete(pack_name, ctx, manifest)
        txn.commit()
    except Exception:
        return False
    print(
        f"install incomplete for {pack_name}: "
        "run --upgrade to finish or --uninstall to remove",
        file=sys.stderr,
    )
    return True


def _acquire_community_for_install(pack_name: str, args) -> "str | None":
    """B11: acquire a community pack for install/upgrade, honoring --offline.

    Under ``--offline`` nothing is downloaded: an already staged/local source is
    used, else a clear error is printed and ``None`` is returned.
    """
    canonical = _canonical_pack_key(pack_name)
    if args.offline:
        if find_pack_dir_enhanced(canonical, offline=True) is None:
            log_error(
                f"community pack {pack_name} is not available offline; "
                "cannot install/upgrade without network"
            )
            return None
        return canonical
    result = download_community_pack(pack_name, github_token=args.github_token)
    if result is None:
        log_error(f"Failed to download community pack: {pack_name}")
        return None
    return result[0]


def _preflight_selected_packs(
    pack_names: list[str],
    args,
    target: Path,
    plat_name: str,
    plat_dirs: dict,
    registry: dict,
    platforms_data: dict,
    skill_filter: list[str] | None,
    default_agent: str | None = None,
    runtime: str | None = None,
) -> "dict[str, list[str]]":
    """F7: build + pre-flight every selected plan without writing anything."""
    results: dict[str, list[str]] = {}
    use_global = args.global_install
    scope_root = Path(find_registry_path(target, plat_dirs)).parent if use_global else Path(target)
    global_dirs = _configured_global_dirs(platforms_data)
    if runtime not in VALID_OPENCODE_RUNTIMES:
        runtime = recorded_opencode_runtime(registry)
    for raw_name in pack_names:
        canonical = (
            raw_name if raw_name.startswith("community/")
            else _canonical_pack_key(raw_name)
        )
        lookup = (
            _canonical_pack_key(canonical)
            if canonical.startswith("community/") else canonical
        )
        pack_dir = find_pack_dir_enhanced(
            lookup, offline=args.offline, github_token=args.github_token
        )
        if pack_dir is None:
            results[raw_name] = [f"{raw_name}: source not available"]
            continue
        manifest = load_manifest(pack_dir)
        if manifest is None:
            results[raw_name] = [f"{raw_name}: missing pack-manifest.json"]
            continue
        existing = registry.get("packs", {}).get(lookup)
        installed_ver = existing.get("version") if isinstance(existing, dict) else None
        if (
            not args.force
            and not skill_filter
            and not args.upgrade
            and isinstance(existing, dict)
            and not existing.get("incomplete")
            and compare_versions(
                installed_ver,
                manifest.get("version", "0.0.0"),
                manifest.get("legacy_names", []),
                registry,
            ) == "same"
        ):
            results[raw_name] = []  # no-op, nothing would be written
            continue
        ctx = CollisionContext(
            scope_root, registry, lookup,
            force=args.force,
            upgrade=bool(args.upgrade) or installed_ver is not None,
            global_dirs=global_dirs,
        )
        if not use_global:
            for rel in _legacy_adoption_paths(
                existing if isinstance(existing, dict) else None,
                pack_dir, lookup, manifest, scope_root,
            ):
                ctx.index.add(rel)
                ctx.files.add(_norm_rel(rel))
        plan = _plan_pack_ops(
            pack_dir=pack_dir,
            target=target,
            plat_dirs=plat_dirs,
            manifest=manifest,
            pack_name=lookup,
            plat_name=plat_name,
            platforms_data=platforms_data,
            use_global=use_global,
            skill_filter=skill_filter,
            force=args.force,
            ctx=ctx,
            default_agent=default_agent,
            runtime=runtime,
        )
        results[raw_name] = _preflight_pack_plan(
            plan, ctx, target=target, scope_root=scope_root,
            global_dirs=global_dirs, plat_dirs=plat_dirs,
        )
    return results


def _resolve_runtime_invocation(
    args,
    target: Path,
    reg_path: Path,
    registry: dict,
    pack_names: "list[str]",
    *,
    is_upgrade: bool,
    plat_dirs: dict,
    platforms_data: "dict | None",
) -> "tuple[int, str | None]":
    """Resume any journal, resolve the runtime, gate/perfom a requested switch.

    Returns ``(exit_code, runtime)``; when ``runtime`` is None the run must stop
    with ``exit_code``.
    """
    use_global = bool(getattr(args, "global_install", False))
    scope_root = Path(reg_path).parent if use_global else Path(target)
    handled, code = resume_runtime_migration(
        scope_root, reg_path, registry,
        use_global=use_global, platforms_data=platforms_data,
    )
    if handled:
        if code != 0:
            return code, None
        fresh = load_registry(reg_path)
        registry.clear()
        registry.update(fresh)

    flag = getattr(args, "opencode_runtime", "auto")
    detected = detect_opencode_runtime()
    existing = bool(registry.get("packs")) and Path(reg_path).is_file()
    hint = _suggest_migration_command(detected, use_global) if detected else None
    runtime = select_scope_runtime(
        flag, registry, existing_scope=existing, detected=detected,
        hint_command=hint,
    )
    requested = _explicit_opencode_runtime(flag)
    if (
        existing
        and requested
        and requested != recorded_opencode_runtime(registry)
    ):
        findings = _runtime_switch_findings(
            registry, requested, pack_names,
            is_upgrade=is_upgrade,
            offline=bool(getattr(args, "offline", False)),
            skill_filter=getattr(args, "skill_filter", None),
            use_global=use_global,
        )
        if findings:
            for finding in findings:
                log_error(finding)
            return 1, None
        rc = migrate_scope_runtime(
            to_runtime=requested,
            pack_names=pack_names,
            target=target,
            plat_dirs=plat_dirs,
            reg_path=reg_path,
            registry=registry,
            platforms_data=platforms_data,
            use_global=use_global,
            force=bool(getattr(args, "force", False)),
            offline=bool(getattr(args, "offline", False)),
            github_token=getattr(args, "github_token", None),
            default_agent=getattr(args, "default_agent", None),
        )
        if rc != 0:
            return rc, None
        fresh = load_registry(reg_path)
        registry.clear()
        registry.update(fresh)
        runtime = requested
    return 0, runtime


def _run_upgrade(args, target: Path, plat_name: str, plat_dirs: dict, reg_path: Path, registry: dict, platforms_data: dict) -> int:
    """Explicit ``--upgrade`` driver (D22-D30/D51). Returns the process exit code."""
    txn = RegistryTxn(reg_path, registry)
    packs = txn.packs
    pack_spec = args.pack or args.pack_positional
    # Z1: the upgrade driver must forward --skill like the install path does.
    skill_filter = list(dict.fromkeys(args.skill_filter)) if args.skill_filter else None

    if pack_spec:
        named: list[str] = []
        for token in resolve_pack_names(pack_spec):
            canonical = _canonical_pack_key(token)
            if canonical not in named:
                named.append(canonical)
        if not named:
            log_error("No valid packs specified.")
            return 1
        missing = [pack for pack in named if pack not in packs]
        if missing:
            for pack in missing:
                print(
                    f"{pack} is not installed in this scope; "
                    "run install without --upgrade",
                    file=sys.stderr,
                )
            return 1
        pack_names = named
    else:
        pack_names = list(packs.keys())
        if not pack_names:
            print("Nothing to upgrade", file=sys.stderr)
            return 0

    success_count = 0
    failed: list[str] = []
    for pack_name in pack_names:
        install_name = pack_name
        try:
            if pack_name.startswith("community--"):
                spec = "community/" + pack_name[len("community--"):].replace("--", "/", 1)
                if args.offline:
                    # B11: never acquire under --offline. Use an available local
                    # or staged source, else fail before any downloader runs.
                    if find_pack_dir_enhanced(pack_name, offline=True) is None:
                        log_error(
                            f"community pack {pack_name} is not available offline; "
                            "cannot upgrade without network"
                        )
                        failed.append(pack_name)
                        continue
                    install_name = pack_name
                else:
                    acquired = download_community_pack(
                        spec, github_token=args.github_token
                    )
                    if acquired is None:
                        log_error(f"Failed to download community pack: {spec}")
                        failed.append(pack_name)
                        continue
                    install_name = acquired[0]
            ok = install_single_pack(
                install_name,
                target,
                plat_dirs,
                args.force,
                reg_path,
                registry,
                plat_name=plat_name,
                platforms_data=platforms_data,
                use_global=args.global_install,
                offline=args.offline,
                github_token=args.github_token,
                skill_filter=skill_filter,
                upgrade=True,
                explicit_upgrade=True,
                default_agent=args.default_agent,
                runtime=getattr(args, "_resolved_runtime", None),
            )
        except Exception as exc:
            # install_single_pack already persisted an incomplete entry (D51).
            log_error(f"{pack_name}: {exc}")
            ok = False
        if ok:
            success_count += 1
        else:
            failed.append(pack_name)

    if success_count > 0:
        txn.commit()
        log_success(f"Registry updated: {reg_path}")
        skills_dir_path = plat_dirs.get("skills_dir")
        if skills_dir_path and Path(skills_dir_path).is_dir():
            try:
                _generate_skill_index(
                    Path(skills_dir_path), target, registry,
                    index_root=(Path(reg_path).parent if args.global_install else None),
                )
            except Exception:
                pass

    _cleanup_staging()
    if failed:
        log_warn(
            f"{len(failed)} pack(s) failed to upgrade: {', '.join(failed)}"
        )
    banner(f"Upgraded {success_count}/{len(pack_names)} pack(s)")
    return install_result_exit_code(success_count, len(pack_names))


def _validate_default_agent(parser, name, pack_names, plat_name, args) -> None:
    """D56: the name must be a shipped agent or a known OpenCode built-in."""
    if not name:
        return
    if plat_name != "opencode":
        parser.error("--default-agent is only supported for the opencode platform")
    agents = set(_DEFAULT_AGENT_BUILTINS)
    for raw in pack_names:
        token = raw if raw.startswith("community/") else _canonical_pack_key(raw)
        pack_dir = find_pack_dir_enhanced(
            token, offline=args.offline, github_token=args.github_token
        )
        if pack_dir is None:
            continue
        manifest = load_manifest(pack_dir) or {}
        for entry in manifest.get("agents") or []:
            agent = entry.get("name") if isinstance(entry, dict) else entry
            if isinstance(agent, str) and agent:
                agents.add(agent)
    if name not in agents:
        parser.error(f"--default-agent: unknown agent {name!r}")


def _main_impl():
    parser = build_parser()
    args = parser.parse_args()

    # F2: skill-granular filter (dedup, order-preserving)
    skill_filter = list(dict.fromkeys(args.skill_filter)) if args.skill_filter else None

    # Remote core source overrides (--branch / --repo). Resolution stays lazy:
    # no API call happens until a remote fetch is actually attempted.
    configure_source(repo=args.repo, branch=args.branch)

    # Load platforms data
    platforms_data = load_platforms()

    # Handle --list
    if args.list:
        list_packs(offline=args.offline, github_token=args.github_token)
        return 0

    # Handle --uninstall
    if args.uninstall:
        pack_spec = args.pack or args.pack_positional
        if not pack_spec:
            log_error("No pack specified for uninstall. Use --pack <alias> --uninstall.")
            return 1

        pack_names = resolve_pack_names(pack_spec)
        if not pack_names:
            log_error("No valid packs specified.")
            return 1

        target = Path(args.target).resolve()
        if not target.is_dir():
            log_error(f"Target directory does not exist: {target}")
            return 1

        if args.detect:
            plat_name = detect_platform(target, platforms_data)
        else:
            plat_names = resolve_platform_name(args.platform, platforms_data)
            plat_name = plat_names[0] if len(plat_names) == 1 else "opencode"

        plat_dirs = get_platform_dirs(plat_name, platforms_data, args.global_install, target)
        total_removed = 0
        failed = False
        for pack_alias in pack_names:
            if args.global_install:
                result = uninstall_global_pack(
                    pack_alias, plat_dirs, platforms_data, SCRIPT_ROOT,
                    offline=args.offline, github_token=args.github_token,
                )
            else:
                result = uninstall_pack(
                    pack_alias, target, plat_dirs, platforms_data, SCRIPT_ROOT,
                    offline=args.offline, github_token=args.github_token,
                    skill_filter=skill_filter,
                )
            if result < 0:
                # Validation failure (e.g. D33 unknown --skill): nothing removed.
                failed = True
            else:
                total_removed += result

        banner(f"Uninstall done: {total_removed} total items removed")
        return 1 if failed else 0

    # Handle --upgrade (D22-D30). Scope/registry resolution matches a normal
    # install: --global uses the user-global registry, otherwise --target.
    if args.upgrade:
        target = Path(args.target).resolve()
        if not target.is_dir():
            log_error(f"Target directory does not exist: {target}")
            return 1
        if args.detect:
            plat_name = detect_platform(target, platforms_data)
        else:
            plat_names = resolve_platform_name(args.platform, platforms_data)
            plat_name = plat_names[0] if len(plat_names) == 1 else "opencode"
        plat_dirs = get_platform_dirs(plat_name, platforms_data, args.global_install, target)
        skills_dir = plat_dirs.get("skills_dir")
        if not skills_dir:
            log_error(
                f"No skills directory for platform '{plat_name}' in "
                f"{'global' if args.global_install else 'project'} mode"
            )
            return 1
        reg_path = find_registry_path(target, plat_dirs)
        registry = load_registry(reg_path)
        if args.default_agent:
            spec = args.pack or args.pack_positional
            up_names = (
                resolve_pack_names(spec) if spec
                else list(registry.get("packs") or {})
            )
            _validate_default_agent(parser, args.default_agent, up_names, plat_name, args)
        up_pack_names = (
            resolve_pack_names(args.pack or args.pack_positional)
            if (args.pack or args.pack_positional)
            else list(registry.get("packs") or {})
        )
        rt_code, runtime = _resolve_runtime_invocation(
            args, target, reg_path, registry, up_pack_names,
            is_upgrade=True, plat_dirs=plat_dirs, platforms_data=platforms_data,
        )
        if runtime is None:
            return rt_code
        args._resolved_runtime = runtime
        return _run_upgrade(
            args, target, plat_name, plat_dirs, reg_path, registry, platforms_data
        )

    # Handle --detect only (no pack specified)
    pack_spec = args.pack or args.pack_positional
    if args.detect and not pack_spec:
        target = Path(args.target).resolve()
        show_detection(target, platforms_data)
        return 0

    # Must have a pack to install
    if not pack_spec:
        parser.print_help()
        print("\nERROR: No pack specified. Use --pack <alias> or a positional argument.", file=sys.stderr)
        return 1

    # Resolve pack names (F2: --skill without --pack resolves parent packs
    # from local manifests)
    if pack_spec:
        pack_names = resolve_pack_names(pack_spec)
    elif skill_filter:
        pack_names = resolve_skill_parent_packs(skill_filter)
        if not pack_names:
            log_error(
                "Cannot resolve parent pack for skill(s): "
                + ", ".join(skill_filter)
                + ". Specify --pack explicitly."
            )
            return 1
        log(f"Resolved skill(s) to pack(s): {', '.join(pack_names)}")
    else:
        pack_names = []
    if not pack_names:
        log_error("No valid packs specified.")
        return 1

    # Resolve target
    target = Path(args.target).resolve()
    if not target.is_dir():
        log_error(f"Target directory does not exist: {target}")
        return 1

    # Resolve platform
    if args.detect:
        plat_name = detect_platform(target, platforms_data)
        display = platforms_data.get("platforms", {}).get(plat_name, {}).get(
            "display_name", plat_name
        )
        banner(f"Detected platform: {display} ({plat_name})")
    else:
        plat_names = resolve_platform_name(args.platform, platforms_data)
        plat_name = plat_names[0] if len(plat_names) == 1 else "opencode"
        # For platform groups, install to each
        if len(plat_names) > 1:
            banner(f"Platform group '{args.platform}' expands to: {', '.join(plat_names)}")
            # Install to first platform in group for now
            plat_name = plat_names[0]
            log_warn(f"Installing to first platform only: {plat_name}")

    # Get platform directories
    plat_dirs = get_platform_dirs(plat_name, platforms_data, args.global_install, target)

    # Validate
    skills_dir = plat_dirs.get("skills_dir")
    if not skills_dir:
        log_error(f"No skills directory for platform '{plat_name}' in {'global' if args.global_install else 'project'} mode")
        return 1

    # Find and validate the registry BEFORE any filesystem write (D42).
    reg_path = find_registry_path(target, plat_dirs)
    registry = load_registry(reg_path)

    # Runtime selection (and journal recovery) happens before any write.
    rt_code, runtime = _resolve_runtime_invocation(
        args, target, reg_path, registry, pack_names,
        is_upgrade=False, plat_dirs=plat_dirs, platforms_data=platforms_data,
    )
    if runtime is None:
        return rt_code

    # F7: build + pre-flight every selected plan BEFORE the legacy migration and
    # the split-init directory creation. If every selected pack is blocked, none
    # of those run. (When some proceed, the plans are rebuilt after migration
    # below, before execution.)
    _validate_default_agent(parser, args.default_agent, pack_names, plat_name, args)
    preflight = _preflight_selected_packs(
        pack_names, args, target, plat_name, plat_dirs, registry,
        platforms_data, skill_filter, default_agent=args.default_agent,
        runtime=runtime,
    )
    if preflight and all(findings for findings in preflight.values()):
        for findings in preflight.values():
            for finding in findings:
                log_error(finding)
        banner("Nothing installed: every selected pack is blocked")
        return 1

    # The skills directory is created lazily by the per-pack writes, so a
    # pre-flight failure (D38) leaves the workspace untouched.

    # Run v0.9.x → v1.4.x migration
    skills_dir_rel = plat_dirs.get("skills_dir", ".opencode/skills")
    if skills_dir_rel and Path(skills_dir_rel).is_absolute():
        try:
            skills_dir_rel = str(Path(skills_dir_rel).relative_to(target))
        except ValueError:
            skills_dir_rel = str(skills_dir_rel)
    config_file_rel = plat_dirs.get("config_file") or ""
    rules_dir_rel = ".opencode/agents-rules"
    migrate_legacy_v0_9(target, skills_dir_rel, config_file_rel, rules_dir_rel)

    # Reload registry after migration may have modified it on disk
    registry = load_registry(reg_path)

    # Check for remote mode (no local packs/ dir)
    has_local_packs = (SCRIPT_ROOT / "packs").is_dir()
    if not has_local_packs and args.offline:
        log_error("No packs/ directory found and --offline prevents network downloads.")
        log_error("Clone the repo first: git clone https://github.com/kylecui/petfish.ai.git")
        return 1

    # Install each pack
    # Fix #215: When init is mixed with other packs, split the install —
    # init goes global, rest stays local. Only when:
    #   - not explicitly --global
    #   - not explicitly --target (other than default ".")
    #   - target is "." (cwd, the default)
    target_explicit = args.target != "."
    INIT_PACK_NAME = "project-initializer-skill"
    should_split = (
        not args.global_install
        and not target_explicit
        and str(target) == str(Path(".").resolve())
        and any(p == INIT_PACK_NAME for p in pack_names)
    )

    success_count = 0
    failed_packs: list[str] = []
    split_other_packs: list[str] = []

    if should_split:
        init_packs = [p for p in pack_names if p == INIT_PACK_NAME]
        other_packs = [p for p in pack_names if p != INIT_PACK_NAME]
        split_other_packs = other_packs
        log("init pack defaults to global install. Use --target to install locally.")

        # Install init globally
        global_plat_dirs = get_platform_dirs(plat_name, platforms_data, True, target)
        global_skills_dir = global_plat_dirs.get("skills_dir")
        if global_skills_dir:
            Path(global_skills_dir).mkdir(parents=True, exist_ok=True)
            global_reg_path = find_registry_path(target, global_plat_dirs)
            global_registry = load_registry(global_reg_path)
            g_detected = detect_opencode_runtime()
            global_runtime = select_scope_runtime(
                getattr(args, "opencode_runtime", "auto"),
                global_registry,
                existing_scope=bool(global_registry.get("packs")) and global_reg_path.is_file(),
                detected=g_detected,
                hint_command=(
                    _suggest_migration_command(g_detected, True) if g_detected else None
                ),
            )
            g_explicit = _explicit_opencode_runtime(
                getattr(args, "opencode_runtime", "auto")
            )
            if (
                g_explicit
                and global_registry.get("packs")
                and g_explicit != recorded_opencode_runtime(global_registry)
            ):
                log_error(
                    "the global scope is installed for OpenCode "
                    f"{recorded_opencode_runtime(global_registry)}; run "
                    f"'{_suggest_migration_command(g_explicit, True)}' to switch it"
                )
                init_packs = []
            for pack_name in init_packs:
                try:
                    install_ok = install_single_pack(
                        pack_name, target, global_plat_dirs, args.force,
                        global_reg_path, global_registry,
                        plat_name=plat_name,
                        platforms_data=platforms_data,
                        use_global=True,
                        offline=args.offline,
                        github_token=args.github_token,
                        skill_filter=skill_filter,
                        default_agent=args.default_agent,
                        runtime=global_runtime,
                    )
                    if install_ok:
                        success_count += 1
                    else:
                        failed_packs.append(pack_name)
                except Exception as exc:
                    log_error(f"{pack_name}: {exc}")
            save_registry(global_reg_path, global_registry)
            # G7: generate the global skill index in the global scope right here.
            if init_packs:
                try:
                    _generate_skill_index(
                        Path(global_skills_dir), target, global_registry,
                        index_root=global_reg_path.parent,
                    )
                except Exception:
                    pass

        # Install rest locally
        for pack_name in other_packs:
            try:
                if pack_name.startswith("community/"):
                    staged_name = _acquire_community_for_install(pack_name, args)
                    if staged_name is None:
                        failed_packs.append(pack_name)
                        continue
                    install_ok = install_single_pack(
                        staged_name, target, plat_dirs, args.force, reg_path, registry,
                        plat_name=plat_name,
                        platforms_data=platforms_data,
                        use_global=False,
                        offline=args.offline,
                        github_token=args.github_token,
                        skill_filter=skill_filter,
                        default_agent=args.default_agent,
                        runtime=runtime,
                    )
                    if install_ok:
                        success_count += 1
                    else:
                        failed_packs.append(pack_name)
                    continue

                install_ok = install_single_pack(
                    pack_name, target, plat_dirs, args.force, reg_path, registry,
                    plat_name=plat_name,
                    platforms_data=platforms_data,
                    use_global=False,
                    offline=args.offline,
                    github_token=args.github_token,
                    skill_filter=skill_filter,
                    default_agent=args.default_agent,
                    runtime=runtime,
                )
                if install_ok:
                    success_count += 1
                else:
                    failed_packs.append(pack_name)
            except Exception as exc:
                log_error(f"{pack_name}: {exc}")
    else:
        # Normal install: all packs to the same target (global or local)
        for pack_name in pack_names:
            try:
                # Community packs: download first, then install as the staged name
                if pack_name.startswith("community/"):
                    staged_name = _acquire_community_for_install(pack_name, args)
                    if staged_name is None:
                        failed_packs.append(pack_name)
                        continue
                    install_ok = install_single_pack(
                        staged_name, target, plat_dirs, args.force, reg_path, registry,
                        plat_name=plat_name,
                        platforms_data=platforms_data,
                        use_global=args.global_install,
                        offline=args.offline,
                        github_token=args.github_token,
                        skill_filter=skill_filter,
                        default_agent=args.default_agent,
                        runtime=runtime,
                    )
                    if install_ok:
                        success_count += 1
                    else:
                        failed_packs.append(pack_name)
                    continue

                install_ok = install_single_pack(
                    pack_name, target, plat_dirs, args.force, reg_path, registry,
                    plat_name=plat_name,
                    platforms_data=platforms_data,
                    use_global=args.global_install,
                    offline=args.offline,
                    github_token=args.github_token,
                    skill_filter=skill_filter,
                    default_agent=args.default_agent,
                    runtime=runtime,
                )
                if install_ok:
                    success_count += 1
                else:
                    failed_packs.append(pack_name)
            except Exception as exc:
                log_error(f"{pack_name}: {exc}")

    # Cleanup staging directories
    _cleanup_staging()

    # Save registry
    # G7: in the split-init path the project scope has no packs when only init
    # was selected; do not create a project registry/index for nothing.
    if success_count > 0 and (not should_split or bool(split_other_packs)):
        save_registry(reg_path, registry)
        log_success(f"Registry updated: {reg_path}")

        # Generate skill-index.json for companion-gateway Skill Sense
        skills_dir_path = plat_dirs.get("skills_dir")
        if (
            skills_dir_path
            and Path(skills_dir_path).is_dir()
            and (not should_split or bool(split_other_packs))
        ):
            try:
                _generate_skill_index(
                    Path(skills_dir_path), target, registry,
                    index_root=(Path(reg_path).parent if args.global_install else None),
                )
            except Exception:
                pass  # best-effort, don't fail install

    # Final summary
    banner(f"Done: {success_count}/{len(pack_names)} pack(s) processed")
    exit_code = install_result_exit_code(success_count, len(pack_names))
    if failed_packs:
        # (#265) Never let a partial "all" run look like success: list what was
        # skipped and fail the run so automated agents get a real signal.
        log_warn(
            f"{len(failed_packs)} pack(s) NOT processed: {', '.join(failed_packs)}"
        )
        log_warn(
            "Re-run with --pack "
            + ",".join(failed_packs)
            + " (plus --force if needed) after reviewing the warnings above."
        )
    elif exit_code != 0:
        log_warn(
            f"Incomplete install: only {success_count}/{len(pack_names)} "
            "requested pack(s) succeeded."
        )

    return exit_code


def main():
    """Entry point: fail closed on a malformed registry (D42)."""
    try:
        return _main_impl()
    except RegistryError as exc:
        log_error(str(exc))
        return 1


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
if __name__ == "__main__":
    try:
        sys.exit(main() or 0)
    except KeyboardInterrupt:
        print("", file=sys.stderr)
        banner("Interrupted.")
        sys.exit(130)
    except Exception as exc:
        print(f"\n  {red('ERROR:')} {exc}", file=sys.stderr)
        print(
            f"  {yellow('Run with --help for usage information.')}",
            file=sys.stderr,
        )
        sys.exit(1)
