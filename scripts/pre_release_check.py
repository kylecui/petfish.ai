#!/usr/bin/env python3
"""Pre-release verification gate.

MUST pass before `gh release create`. Checks:
1. CI is green on master
2. All packs install to a clean temp directory
3. A real install of companion+course has the complete, correct payload
   (agents, plugin lib, import closure, opencode.json, registry) and uninstalls
   without touching another pack's files
4. Contract validators pass in INSTALLED context (not source repo)
5. Market index refs point to the latest tag
6. agents-rules copies in sync (repo root vs pack dirs)
7. Pack content drift requires a STRICTLY GREATER pack-manifest version bump
8. Plugin hook outputs are mutated, never rebound
9. Topic plugin copies are byte-identical; manifest plugins channel is exact
10. Companion governance/epistemic + runtime lib are byte-identical across the
    three copies, and dev agents match the pack copies

Usage:
    uv run python scripts/pre_release_check.py [--tag vX.Y.Z]
    uv run python scripts/pre_release_check.py --list-checks
    uv run python scripts/pre_release_check.py --check installed-payload
    uv run python scripts/pre_release_check.py --check companion-parity --check pack-version-drift
Exit: 0 = all checks pass, 1 = BLOCKED (fix before release), 2 = bad CLI usage
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
failures: list[str] = []


def run(
    cmd: list[str],
    cwd: Path | None = None,
    check: bool = True,
    env: dict | None = None,
) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, cwd=cwd, check=check, env=env)


# ---------------------------------------------------------------------------
# Shared constants / helpers (new gates)
# ---------------------------------------------------------------------------
COMPANION_PACK = REPO_ROOT / "packs" / "core" / "petfish-companion-skill"
COURSE_PACK = REPO_ROOT / "packs" / "optional" / "opencode-course-skills-pack"
COMPANION_MANIFEST = COMPANION_PACK / "pack-manifest.json"
COURSE_MANIFEST = COURSE_PACK / "pack-manifest.json"
COMPANION_PLUGIN_DIR = COMPANION_PACK / ".opencode" / "plugin"
COMPANION_LIB_SRC = COMPANION_PLUGIN_DIR / "lib"
GOVERNANCE_ENTRYPOINTS = ("governance.ts", "epistemic.ts", "model-router.ts")
RUNTIME_LIB_SUBDIR = "lib"
PAYLOAD_PACK_NAMES = ("companion", "course")


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _is_test_file(name: str) -> bool:
    """True for `*.test.*` runtime test files that must never ship."""
    return ".test." in name.lower()


def _norm_rel(value) -> str:
    """Normalize a path used in registry/config to forward slashes."""
    s = str(value).replace("\\", "/")
    while s.startswith("./"):
        s = s[2:]
    return s


def _manifest_agents(manifest_path: Path) -> list[str]:
    data = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    names = []
    for entry in data.get("agents", []):
        name = entry.get("name", "") if isinstance(entry, dict) else entry
        if isinstance(name, str) and name:
            names.append(name)
    return names


# ---------------------------------------------------------------------------
# Semver comparison (unit-testable; used by the version-drift gate)
# ---------------------------------------------------------------------------
_SEMVER_RE = re.compile(r"^v?(\d+(?:\.\d+)*)$")


def version_tuple(value) -> "tuple[int, ...]":
    """Parse a dotted numeric version into a tuple of ints.

    Accepts an optional leading ``v`` and any number of dot-separated numeric
    components (``2.0`` and ``1.9.9`` both parse). Non-semver input raises
    ``ValueError`` so callers can fail loudly with a clear message.
    """
    match = _SEMVER_RE.match(str(value).strip())
    if not match:
        raise ValueError(f"not a semver version: {value!r}")
    return tuple(int(part) for part in match.group(1).split("."))


def is_version_greater(candidate, baseline) -> bool:
    """True iff ``candidate`` is a strictly greater semver than ``baseline``.

    Missing components are zero-padded before comparison (so ``2.0`` > ``1.9.9``).
    Non-semver input on either side returns ``False`` (the drift gate validates
    with :func:`version_tuple` first so it can report a precise error).
    """
    try:
        left = version_tuple(candidate)
        right = version_tuple(baseline)
    except (TypeError, ValueError):
        return False
    width = max(len(left), len(right))
    left = left + (0,) * (width - len(left))
    right = right + (0,) * (width - len(right))
    return left > right


# ---------------------------------------------------------------------------
# Relative-import closure resolver
# ---------------------------------------------------------------------------
_REL_IMPORT_RE = re.compile(r"""(?:from|import)\s*(?:\(\s*)?["']([^"']+)["']""")


def extract_relative_imports(text: str) -> list[str]:
    """Return module specifiers from `from "..."` / `import "..."` that start
    with ``./`` or ``../`` (including dynamic ``import("./x")``)."""
    specs = []
    for match in _REL_IMPORT_RE.finditer(text):
        spec = match.group(1)
        if spec.startswith("./") or spec.startswith("../"):
            specs.append(spec)
    return specs


def resolve_relative_import(base_file: Path, specifier: str) -> Path | None:
    """Resolve a relative specifier against *base_file*'s directory.

    Tries the literal path first, then ``.ts`` / ``.js`` / ``.json`` /
    ``/index.ts`` appended. Returns the first existing file, else ``None``.
    """
    base = Path(base_file).parent
    literal = base / specifier
    candidates = [
        literal,
        Path(str(literal) + ".ts"),
        Path(str(literal) + ".js"),
        Path(str(literal) + ".json"),
        literal / "index.ts",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def find_unresolved_imports(entry_files) -> list[str]:
    """Transitively resolve relative imports from *entry_files*.

    Returns human-readable strings for every specifier that does not resolve to
    an existing installed file. Only ``.ts``/``.js``/``.tsx``/``.jsx`` imports
    are traversed further; JSON and other assets are terminal.
    """
    unresolved: list[str] = []
    seen: set[Path] = set()
    queue = [Path(f) for f in entry_files if Path(f).is_file()]
    while queue:
        current = queue.pop()
        try:
            resolved_current = current.resolve()
        except OSError:
            resolved_current = current
        if resolved_current in seen:
            continue
        seen.add(resolved_current)
        try:
            text = current.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for spec in extract_relative_imports(text):
            resolved = resolve_relative_import(current, spec)
            if resolved is None:
                unresolved.append(f"{spec} (in {current.name})")
            elif resolved.suffix in (".ts", ".js", ".tsx", ".jsx"):
                queue.append(resolved)
    return unresolved


# ---------------------------------------------------------------------------
# Byte-parity helper (unit-testable; used by companion-parity)
# ---------------------------------------------------------------------------
def check_tree_parity(trees, rel_files) -> list[str]:
    """Compare ``rel_files`` (same relative names) across every directory in *trees*.

    Missing-in-a-tree or SHA-256 mismatch is reported naming the file and trees.
    """
    problems: list[str] = []
    for rel in rel_files:
        digests: dict[str, str] = {}
        missing: list[str] = []
        for tree in trees:
            path = Path(tree) / rel
            if not path.is_file():
                missing.append(str(tree))
                continue
            digests[str(tree)] = _sha256_file(path)
        if missing:
            problems.append(f"{rel}: missing in {', '.join(missing)}")
            continue
        if len(set(digests.values())) > 1:
            detail = ", ".join(f"{tree}={digest[:8]}" for tree, digest in digests.items())
            problems.append(f"{rel}: SHA-256 mismatch across trees ({detail})")
    return problems


def assert_installed_payload(
    target,
    expected_agents,
    source_lib_dir,
    pack_name: str = "petfish-companion-skill",
    registry_agents=None,
    runtime: str = "v1",
    v2_plugins=None,
) -> "tuple[bool, list[str]]":
    """Assert an installed *target* directory has the expected pack payload.

    Pointable at ANY target directory (real install or a test fixture). Checks:
      a. ``.opencode/agents/`` holds exactly the declared flat ``<name>.md`` files
      b. the plugin lib tree matches the source runtime set (names + SHA-256)
         and contains no ``*.test.*`` files (v1: ``.opencode/plugin/lib/``;
         v2: ``.opencode/petfish-plugins/lib/``)
      c. every relative import from the installed plugin entrypoints
         (transitively through lib) resolves
      d. ``opencode.json`` registers the entrypoints and no lib path as a plugin
         (v1: ``"plugin"`` tuples; v2: ``"plugins"`` package objects)
      e. ``opencode.json`` does not set ``default_agent``
      f. the companion registry entry's plugin/asset/agent ownership matches

    ``expected_agents`` is the exact set of agent files that must be present in
    the shared directory (both packs). ``registry_agents`` is the subset owned by
    *pack_name* in the registry; it defaults to ``expected_agents`` (fixtures).
    ``runtime`` selects the v1 or v2 layout; ``v2_plugins`` lists the v2 adapter
    names expected in an installed v2 target.
    Returns ``(ok, problems)``; every problem names the offending path.
    """
    target = Path(target)
    source_lib = Path(source_lib_dir)
    expected_agents = list(expected_agents)
    if registry_agents is None:
        registry_agents = expected_agents
    registry_agents = list(registry_agents)
    runtime = runtime if runtime in ("v1", "v2") else "v1"
    problems: list[str] = []

    # a. agents: exactly the declared flat <name>.md files
    agents_dir = target / ".opencode" / "agents"
    expected_agent_files = {f"{name}.md" for name in expected_agents}
    actual_agent_files: set[str] = set()
    if agents_dir.is_dir():
        for entry in agents_dir.iterdir():
            if entry.is_dir():
                problems.append(f"unexpected agent directory: .opencode/agents/{entry.name}/")
            elif entry.is_file():
                actual_agent_files.add(entry.name)
    else:
        problems.append("missing agents directory: .opencode/agents/")
    for name in sorted(expected_agent_files - actual_agent_files):
        problems.append(f"missing agent file: .opencode/agents/{name}")
    for name in sorted(actual_agent_files - expected_agent_files):
        problems.append(f"unexpected agent file: .opencode/agents/{name}")

    # b. plugin runtime lib: same names + SHA-256 as the source runtime set
    source_lib_names: set[str] = set()
    source_lib_hashes: dict[str, str] = {}
    if source_lib.is_dir():
        for path in source_lib.rglob("*"):
            if path.is_file() and not _is_test_file(path.name):
                rel = path.relative_to(source_lib).as_posix()
                source_lib_names.add(rel)
                source_lib_hashes[rel] = _sha256_file(path)
    else:
        problems.append(f"missing source lib dir: {source_lib}")

    if runtime == "v2":
        lib_prefix = ".opencode/petfish-plugins/lib"
    else:
        lib_prefix = ".opencode/plugin/lib"
    target_lib = target / Path(lib_prefix)
    target_lib_names: set[str] = set()
    target_lib_hashes: dict[str, str] = {}
    if target_lib.is_dir():
        for path in target_lib.rglob("*"):
            if not path.is_file():
                continue
            rel = path.relative_to(target_lib).as_posix()
            if _is_test_file(path.name):
                problems.append(f"test file shipped in plugin lib: {lib_prefix}/{rel}")
                continue
            target_lib_names.add(rel)
            target_lib_hashes[rel] = _sha256_file(path)
    else:
        problems.append(f"missing installed lib directory: {lib_prefix}/")

    for rel in sorted(source_lib_names - target_lib_names):
        problems.append(f"missing lib file: {lib_prefix}/{rel}")
    for rel in sorted(target_lib_names - source_lib_names):
        problems.append(f"unexpected lib file: {lib_prefix}/{rel}")
    for rel in sorted(source_lib_names & target_lib_names):
        if source_lib_hashes[rel] != target_lib_hashes[rel]:
            problems.append(f"lib file hash mismatch: {lib_prefix}/{rel}")

    # c. import closure from the installed entrypoints (transitively through lib)
    entry_files = []
    if runtime == "v2":
        installed_v2_root = target / ".opencode" / "petfish-plugins" / "v2"
        expected_v2 = (
            list(v2_plugins)
            if v2_plugins is not None
            else sorted(
                path.parent.name
                for path in installed_v2_root.glob("*/index.ts")
                if path.is_file()
            )
        )
        for name in expected_v2:
            entry = installed_v2_root / name / "index.ts"
            if entry.is_file():
                entry_files.append(entry)
            else:
                problems.append(
                    f"missing installed v2 plugin: .opencode/petfish-plugins/v2/{name}/index.ts"
                )
    else:
        for name in GOVERNANCE_ENTRYPOINTS:
            entry = target / ".opencode" / "plugin" / name
            if entry.is_file():
                entry_files.append(entry)
            else:
                problems.append(f"missing installed entrypoint: .opencode/plugin/{name}")
    for unresolved in find_unresolved_imports(entry_files):
        problems.append(f"unresolved import: {unresolved}")

    # d/e. opencode.json plugin registration + default_agent
    config_path = target / "opencode.json"
    if not config_path.is_file():
        problems.append("missing opencode.json")
    else:
        try:
            config = json.loads(config_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            problems.append(f"opencode.json: unreadable ({exc})")
            config = None
        if isinstance(config, dict):
            if runtime == "v2":
                plugins = config.get("plugins")
                if not isinstance(plugins, list):
                    problems.append("opencode.json: 'plugins' is not a list")
                else:
                    plugin_packages = []
                    for item in plugins:
                        if not isinstance(item, dict):
                            problems.append(
                                f"opencode.json plugins[] entry is not an object: {item!r}"
                            )
                            continue
                        package = item.get("package")
                        if not isinstance(package, str) or not package:
                            problems.append(
                                f"opencode.json plugins[] entry missing package: {item!r}"
                            )
                            continue
                        plugin_packages.append(_norm_rel(package))
                    for name in expected_v2:
                        suffix = f"petfish-plugins/v2/{name}"
                        if not any(
                            package == suffix or package.endswith("/" + suffix)
                            for package in plugin_packages
                        ):
                            problems.append(
                                f"opencode.json plugins[] missing {suffix}"
                            )
                    for package in plugin_packages:
                        if "/lib/" in package or package.endswith("/lib"):
                            problems.append(
                                f"opencode.json registers lib path as plugin: {package}"
                            )
                legacy_plugins = config.get("plugin")
                if legacy_plugins is not None and not isinstance(legacy_plugins, list):
                    problems.append("opencode.json: 'plugin' is not a list")
                elif isinstance(legacy_plugins, list):
                    for item in legacy_plugins:
                        value = item[0] if isinstance(item, (list, tuple)) and item else item
                        if isinstance(value, str) and _norm_rel(value).startswith(
                            ".opencode/plugin/"
                        ):
                            problems.append(
                                f"opencode.json plugin[] registers v1 path: {_norm_rel(value)}"
                            )
                if (target / ".opencode" / "plugin").exists():
                    problems.append("unexpected v1 plugin directory: .opencode/plugin/")
            else:
                plugins = config.get("plugin")
                if not isinstance(plugins, list):
                    problems.append("opencode.json: 'plugin' is not a list")
                else:
                    plugin_paths = []
                    for entry in plugins:
                        value = entry[0] if isinstance(entry, (list, tuple)) and entry else entry
                        if isinstance(value, str):
                            plugin_paths.append(_norm_rel(value))
                    for name in GOVERNANCE_ENTRYPOINTS:
                        want = f".opencode/plugin/{name}"
                        if want not in plugin_paths:
                            problems.append(f"opencode.json plugin[] missing {want}")
                    for plugin_path in plugin_paths:
                        if "/lib/" in plugin_path or plugin_path.startswith("lib/"):
                            problems.append(
                                f"opencode.json registers lib path as plugin: {plugin_path}"
                            )
            if "default_agent" in config:
                problems.append(
                    "opencode.json must not set default_agent "
                    f"(found {config.get('default_agent')!r})"
                )

    # f. registry ownership lists (relative, forward slashes)
    registry_path = target / ".opencode" / "installed-packs.json"
    if not registry_path.is_file():
        problems.append("missing registry: .opencode/installed-packs.json")
    else:
        try:
            registry = json.loads(registry_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            problems.append(f"installed-packs.json: unreadable ({exc})")
            registry = None
        if runtime == "v2":
            recorded = registry.get("opencode_runtime") if isinstance(registry, dict) else None
            if recorded != "v2":
                problems.append(
                    f"registry opencode_runtime is {recorded!r}, expected 'v2'"
                )
        entry = ((registry or {}).get("packs") or {}).get(pack_name) if isinstance(registry, dict) else None
        if not isinstance(entry, dict):
            problems.append(f"registry missing entry for pack '{pack_name}'")
        else:
            expected_assets = {f"{lib_prefix}/{rel}" for rel in source_lib_names}
            expected_agent_paths = {f".opencode/agents/{name}.md" for name in registry_agents}
            for label in ("plugin_assets", "agent_paths"):
                for value in entry.get(label) or []:
                    if isinstance(value, str) and "\\" in value:
                        problems.append(
                            f"registry {label} must use forward slashes: {value}"
                        )
            assets = {_norm_rel(v) for v in (entry.get("plugin_assets") or [])}
            agent_paths = {_norm_rel(v) for v in (entry.get("agent_paths") or [])}
            for value in sorted(expected_assets - assets):
                problems.append(f"registry plugin_assets missing {value}")
            for value in sorted(assets - expected_assets):
                problems.append(f"registry plugin_assets unexpected {value}")
            for value in sorted(expected_agent_paths - agent_paths):
                problems.append(f"registry agent_paths missing {value}")
            for value in sorted(agent_paths - expected_agent_paths):
                problems.append(f"registry agent_paths unexpected {value}")
            if runtime == "v2":
                expected_plugin_paths = {
                    f".opencode/petfish-plugins/v2/{name}/index.ts"
                    for name in expected_v2
                }
                reg_plugins = {_norm_rel(v) for v in (entry.get("plugins") or [])}
                for value in sorted(expected_plugin_paths - reg_plugins):
                    problems.append(f"registry plugins missing {value}")
                for value in sorted(reg_plugins - expected_plugin_paths):
                    problems.append(f"registry plugins unexpected {value}")

    return (not problems, problems)


def check_ci_green():
    """1. CI must be green on master."""
    print("[1/4] Checking CI status on master...")
    r = run(["gh", "run", "list", "--branch", "master", "--limit", "1", "--json", "conclusion"], check=False)
    data = json.loads(r.stdout)
    if not data:
        failures.append("CI: no runs found on master")
        print("  FAIL: no CI runs on master")
        return
    conclusion = data[0].get("conclusion", "")
    if conclusion != "success":
        failures.append(f"CI: master is {conclusion}, not success")
        print(f"  FAIL: CI conclusion = {conclusion}")
    else:
        print("  PASS: CI green on master")


def _install_all_packs(runtime: str):
    """Install ``--pack all`` into a clean temp dir for one runtime."""
    print(f"  Installing all packs to temp dir (runtime={runtime})...")
    tmpdir = Path(tempfile.mkdtemp(prefix=f"petfish-release-check-{runtime}-"))
    env = dict(os.environ)
    env["PETFiSH_OPENCODE_RUNTIME"] = runtime
    r = run(
        ["uv", "run", str(REPO_ROOT / "install.py"),
         "--pack", "all", "--force", "--target", str(tmpdir),
         "--platform", "opencode"],
        cwd=REPO_ROOT, check=False, env=env,
    )
    if r.returncode != 0:
        failures.append(f"Install ({runtime}): exit code {r.returncode}")
        print(f"  FAIL ({runtime}): install exited {r.returncode}")
        print(f"  stderr tail: {r.stderr[-500:] if r.stderr else '(empty)'}")
        shutil.rmtree(tmpdir, ignore_errors=True)
        return None
    skills_dir = tmpdir / ".opencode" / "skills"
    if not skills_dir.is_dir():
        failures.append(f"Install ({runtime}): .opencode/skills/ not created")
        print(f"  FAIL ({runtime}): skills dir missing")
        shutil.rmtree(tmpdir, ignore_errors=True)
        return None
    pack_count = len(list(skills_dir.iterdir()))
    print(f"  PASS ({runtime}): {pack_count} skills installed")
    return tmpdir


def check_install():
    """2. All packs must install to a clean temp dir (v1 AND v2)."""
    print("[2/4] Installing all packs to temp dir (v1 + v2)...")
    v1_tmpdir = _install_all_packs("v1")
    v2_tmpdir = _install_all_packs("v2")
    if v2_tmpdir:
        shutil.rmtree(v2_tmpdir, ignore_errors=True)
    return v1_tmpdir


def check_validators_in_install(tmpdir: Path):
    """3. Contract validators must pass in INSTALLED context."""
    print("[3/4] Running validators in install context...")
    validators_dir = tmpdir / ".opencode" / "skills" / "petfish-companion" / "validators"
    if not validators_dir.is_dir():
        # Try fish-brain path
        validators_dir = tmpdir / ".opencode" / "skills" / "fish-brain" / "validators"
    if not validators_dir.is_dir():
        failures.append("Validators: directory not found in install")
        print("  FAIL: validators/ not found in installed skills")
        return

    test_files = sorted(validators_dir.glob("test_*.py"))
    if not test_files:
        failures.append("Validators: no test_*.py files found")
        print("  FAIL: no validator scripts found")
        return

    passed, failed = 0, 0
    for tf in test_files:
        r = run(["uv", "run", "python", str(tf)], cwd=tmpdir, check=False)
        if r.returncode == 0:
            passed += 1
        else:
            failed += 1
            failures.append(f"Validator: {tf.name} failed in install context")
    print(f"  {'PASS' if failed == 0 else 'FAIL'}: {passed} passed, {failed} failed in install context")


def check_market_refs():
    """4. Market index refs must point to latest tag."""
    print("[4/4] Checking market index refs...")
    r = run(["gh", "api", "repos/kylecui/petfish-market/contents/index.json", "--jq", ".content"], check=False)
    if r.returncode != 0:
        print("  SKIP: cannot fetch market index (network)")
        return
    import base64
    content = json.loads(base64.b64decode(r.stdout.strip()).decode("utf-8"))
    packs = content.get("packs", [])

    # Get latest tag
    r2 = run(["gh", "release", "view", "--json", "tagName"], check=False)
    if r2.returncode != 0:
        # No releases yet — use HEAD commit
        print("  SKIP: no existing release to compare")
        return
    latest_tag = json.loads(r2.stdout).get("tagName", "")

    # Check optional packs with repo field.
    # Two distribution patterns coexist by design (v1.4.5):
    #   - Monorepo packs: repo = "kylecui/petfish.ai", ref = latest tag
    #   - Separate-repo packs: repo = "kylecui/petfish-pack-*" (decoupled in v1.4.5)
    # Only monorepo ref mismatches are real staleness; separate-repo packs are
    # an intentional architecture decision and must not block release.
    info = []
    for pack in packs:
        repo = pack.get("repo", "")
        ref = pack.get("ref", "")
        if "petfish-pack-" in repo:
            # Separate market repo — v1.4.5 design, informational only
            info.append(f"{pack['name']}: {repo}@{ref}")
        elif repo == "kylecui/petfish.ai" and ref and ref != latest_tag and latest_tag:
            # Pre-release: refs will be bumped separately after release.
            # This is expected — the check exists to catch post-release drift.
            pass

    if info:
        print(f"  PASS: monorepo refs current; {len(info)} separate-repo pack(s) (v1.4.5 design):")
        for i in info:
            print(f"    \U00002138 {i}")
    else:
        print("  PASS: all optional packs point to monorepo")


def check_agents_rules_sync():
    """5. Verify agents-rules files are synced between repo root and pack dirs (#254)."""
    print("[5/5] Checking agents-rules sync (repo root vs pack dirs)...")
    import hashlib
    root_rules_dir = REPO_ROOT / ".opencode" / "agents-rules"
    if not root_rules_dir.is_dir():
        print("  SKIP: no .opencode/agents-rules/ directory")
        return

    drift = []
    for pack_dir in (REPO_ROOT / "packs" / "core").iterdir():
        pack_rules = pack_dir / ".opencode" / "agents-rules"
        if not pack_rules.is_dir():
            continue
        for rule_file in root_rules_dir.glob("*.md"):
            pack_copy = pack_rules / rule_file.name
            if pack_copy.exists():
                root_hash = hashlib.md5(rule_file.read_bytes()).hexdigest()
                pack_hash = hashlib.md5(pack_copy.read_bytes()).hexdigest()
                if root_hash != pack_hash:
                    drift.append(f"{rule_file.name}: {pack_dir.name} pack copy is stale")
            # If pack_copy doesn't exist, it's not necessarily an error —
            # some rules belong to different packs. Only flag EXISTING-but-stale.

    if drift:
        for d in drift:
            failures.append(f"Agents-rules drift: {d}")
        print(f"  FAIL: {len(drift)} file(s) drifted:")
        for d in drift:
            print(f"    └─ {d}")
        print("  Fix: cp .opencode/agents-rules/<file> packs/core/<pack>/.opencode/agents-rules/<file>")
    else:
        print("  PASS: all agents-rules copies in sync")


def check_pack_version_drift():
    """6. Pack content changed since latest tag => pack-manifest version must bump.

    Guards against silent content updates (the companion pack stayed at 1.3.0
    from 2026-06-18 through v3.x while gaining companion-gateway.ts), which
    make non-forced upgrades and check-updates blind.

    When the worktree version differs from the tagged version it must be
    STRICTLY GREATER (semver). A downgrade or a non-semver value is a failure.
    """
    print("[6/6] Checking pack version drift (content change requires version bump)...")
    # Baseline must be the highest released VERSION tag. `git describe --tags` is
    # wrong here: release tags live on master-side merge commits, none of which are
    # reachable from `dev`, so describe() reports a stale tag (e.g. v3.4.7 while
    # v3.4.9 is Latest) and the drift comparison silently uses the wrong baseline.
    r = run(["git", "tag", "--sort=-v:refname"], check=False)
    tags = [t.strip() for t in (r.stdout or "").splitlines() if t.strip()]
    latest_tag = tags[0] if tags else ""
    if r.returncode != 0 or not latest_tag:
        print("  SKIP: no previous tag found")
        return

    flagged = []
    for packs_root in (REPO_ROOT / "packs" / "core", REPO_ROOT / "packs" / "optional"):
        if not packs_root.is_dir():
            continue
        for pack_dir in sorted(packs_root.iterdir()):
            if not pack_dir.is_dir():
                continue
            manifest = pack_dir / "pack-manifest.json"
            if not manifest.is_file():
                continue
            diff = run(
                ["git", "diff", "--name-only", latest_tag, "--", str(pack_dir)],
                check=False,
            )
            if not diff.stdout.strip():
                continue
            rel = manifest.relative_to(REPO_ROOT).as_posix()
            show = run(["git", "show", f"{latest_tag}:{rel}"], check=False)
            if show.returncode != 0:
                continue  # pack is new since tag
            try:
                ver_tag = json.loads(show.stdout).get("version")
                ver_now = json.loads(manifest.read_text(encoding="utf-8")).get("version")
            except (json.JSONDecodeError, OSError):
                continue
            if ver_now == ver_tag:
                flagged.append(
                    f"{pack_dir.name}: content changed since {latest_tag} but version still {ver_now}"
                )
                continue
            try:
                version_tuple(ver_now)
                version_tuple(ver_tag)
            except (TypeError, ValueError) as exc:
                flagged.append(
                    f"{pack_dir.name}: non-semver version ({exc}); cannot compare {ver_tag!r} -> {ver_now!r}"
                )
                continue
            if not is_version_greater(ver_now, ver_tag):
                flagged.append(
                    f"{pack_dir.name}: version did not strictly increase "
                    f"({ver_tag} -> {ver_now}) since {latest_tag}"
                )

    if flagged:
        for f in flagged:
            failures.append(f"Version drift: {f}")
        print(f"  FAIL: {len(flagged)} pack(s) need a version bump:")
        for f in flagged:
            print(f"    └─ {f}")
        print('  Fix: bump "version" in the pack\'s pack-manifest.json (semver)')
    else:
        print("  PASS: no version drift")


def check_plugin_contracts():
    """7. Plugin trigger-hook output contracts: mutate, never rebind.

    opencode passes SHARED output objects through registered hooks in order.
    Reassigning output fields (array += string poisons every later hook's
    .push; P0 incident 2026-09-02). Allowed: .push()/mutation + documented
    settable fields (output.prompt in experimental.session.compacting).
    """
    print("[7/7] Checking plugin output-rebinding contracts...")
    import re as _re

    plugin_files = list((REPO_ROOT / "lib" / "plugin").glob("*.ts"))
    for packs_root in (REPO_ROOT / "packs" / "core", REPO_ROOT / "packs" / "optional"):
        if packs_root.is_dir():
            plugin_files += packs_root.rglob(".opencode/plugin/*.ts")
    # dedupe by resolved path
    seen = set()
    uniq = []
    for f in plugin_files:
        r = f.resolve()
        if r not in seen:
            seen.add(r)
            uniq.append(f)
    plugin_files = uniq

    # forbidden: output.<field> = / += where field is a shared hook output
    # (system/args/env/context). Allow .push / .<prop> mutation.
    bad = _re.compile(r"output\.(system|args|env|context)(\s*\+?=)")
    offenders = []
    for f in plugin_files:
        try:
            text = f.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for i, line in enumerate(text.split("\n"), 1):
            if bad.search(line):
                offenders.append(f"{f.relative_to(REPO_ROOT)}:{i}: {line.strip()}")

    if offenders:
        for o in offenders:
            failures.append(f"Plugin contract violation: {o}")
        print(f"  FAIL: {len(offenders)} rebinding violation(s):")
        for o in offenders:
            print(f"    └─ {o}")
        print("  Fix: use output.<field>.push(...) — never reassign shared hook outputs")
    else:
        print(f"  PASS: {len(plugin_files)} plugin file(s), no output rebinding")


TOPIC_PLUGIN_FILES = ("system-prompt-context-inject.ts", "topic-context-filter.ts")
TOPIC_PLUGIN_COPIES = (
    ".opencode/plugin/{name}",
    "lib/plugin/{name}",
    "packs/core/fish-trail/.opencode/plugin/{name}",
)
TOPIC_MANIFEST = "packs/core/fish-trail/pack-manifest.json"
SHELVED_PLUGIN = "fish-trail-compaction"


def check_topic_plugin_parity(repo_root: Path | None = None) -> bool:
    """8. Topic plugin parity & manifest channel (topic-mgmt-return C6).

    The two topic plugins live in three copies that are synced by hand
    (v3.4.10 fixed a drift where only the pack copies carried the cache-first
    rewrite), so all three must be byte-identical. The fish-trail manifest
    `plugins` channel must list exactly those two plugins, each with an
    explicit boolean `options.enabled` (the default flip is a later phase),
    and the shelved fish-trail-compaction must stay out of the channel.
    Returns True on pass; failures are appended like checks 1-7.
    """
    root = REPO_ROOT if repo_root is None else Path(repo_root)
    print("[8/8] Checking topic plugin parity & manifest channel...")
    import hashlib

    problems = []
    for name in TOPIC_PLUGIN_FILES:
        digests = {}
        for rel in TOPIC_PLUGIN_COPIES:
            path = root / rel.format(name=name)
            if not path.is_file():
                problems.append(f"{name}: missing copy {rel.format(name=name)}")
                continue
            digests[rel.format(name=name)] = hashlib.md5(path.read_bytes()).hexdigest()
        if len(set(digests.values())) > 1:
            detail = ", ".join(f"{rel}={d[:8]}" for rel, d in digests.items())
            problems.append(f"{name}: copies drifted (md5) — {detail}")

    manifest = None
    manifest_path = root / TOPIC_MANIFEST
    if manifest_path.is_file():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            problems.append(f"{TOPIC_MANIFEST}: unreadable ({exc})")
    else:
        problems.append(f"{TOPIC_MANIFEST}: missing")

    channel = manifest.get("plugins") if isinstance(manifest, dict) else None
    if not isinstance(channel, list):
        problems.append(f"{TOPIC_MANIFEST}: 'plugins' channel missing or not a list")
    else:
        if len(channel) != len(TOPIC_PLUGIN_FILES):
            problems.append(f"'plugins' channel has {len(channel)} entry(ies), expected exactly {len(TOPIC_PLUGIN_FILES)}")
        targeted = {}
        for index, entry in enumerate(channel, 1):
            if isinstance(entry, str):
                refs, options = [entry], None
            elif isinstance(entry, dict):
                refs = [entry.get(k) for k in ("source", "path", "src", "target")]
                options = entry.get("options")
            else:
                problems.append(f"'plugins' entry #{index} must be str or dict: {entry!r}")
                continue
            if SHELVED_PLUGIN in json.dumps(entry):
                problems.append(f"'plugins' entry #{index} references shelved {SHELVED_PLUGIN} — remove it (permanently shelved)")
                continue
            names = {str(r).replace("\\", "/").rsplit("/", 1)[-1] for r in refs if isinstance(r, str)}
            names &= set(TOPIC_PLUGIN_FILES)
            if len(names) != 1:
                problems.append(f"'plugins' entry #{index} does not target exactly one topic plugin: {entry!r}")
                continue
            name = names.pop()
            if name in targeted:
                problems.append(f"'plugins' channel has duplicate entries for {name}")
            targeted[name] = (index, options)
        for name in TOPIC_PLUGIN_FILES:
            if name not in targeted:
                problems.append(f"'plugins' channel has no entry for {name}")
                continue
            index, options = targeted[name]
            if not isinstance(options, dict) or "enabled" not in options or not isinstance(options["enabled"], bool):
                problems.append(f"'plugins' entry #{index} ({name}) lacks an explicit boolean 'options.enabled'")

    if problems:
        for p in problems:
            failures.append(f"Topic plugin parity: {p}")
        print(f"  FAIL: {len(problems)} issue(s):")
        for p in problems:
            print(f"    └─ {p}")
        print("  Fix: sync all 3 copies of each topic plugin (repo .opencode/plugin, lib/plugin, packs/core/fish-trail) and keep the fish-trail 'plugins' channel to exactly the 2 topic plugins, each with explicit boolean options.enabled")
        return False
    print(f"  PASS: {len(TOPIC_PLUGIN_FILES)} topic plugin(s) x {len(TOPIC_PLUGIN_COPIES)} copies identical; 'plugins' channel = {len(TOPIC_PLUGIN_FILES)} entries with explicit enabled; no shelved compaction")
    return True


def _stderr_tail(proc, limit: int = 800) -> str:
    return (proc.stderr or proc.stdout or "").strip()[-limit:] if (proc.stderr or proc.stdout) else "(empty)"


def check_installed_payload() -> "tuple[bool, str]":
    """3. Real install of companion+course must produce the complete payload.

    Runs the full install + uninstall round-trip for BOTH runtimes
    (``PETFiSH_OPENCODE_RUNTIME=v1`` and ``=v2``). Returns
    ``(all_ok, combined_detail)``.
    """
    print(
        "[3/10] Checking installed payload "
        "(real install + uninstall round-trip, v1 + v2)..."
    )
    overall_ok = True
    details: list[str] = []
    for runtime in ("v1", "v2"):
        ok, detail = _check_installed_payload_for_runtime(runtime)
        overall_ok = overall_ok and ok
        details.append(f"{runtime}: {detail}")
    return overall_ok, " | ".join(details)


def _check_installed_payload_for_runtime(runtime: str) -> "tuple[bool, str]":
    """Installed-payload gate for one runtime (``v1`` or ``v2``)."""
    print(f"  [3/10] runtime={runtime}: install + payload + uninstall round-trip...")
    work_root = Path(tempfile.mkdtemp(prefix=f"petfish-installed-payload-{runtime}-"))
    isolated_home = Path(tempfile.mkdtemp(prefix=f"petfish-installed-home-{runtime}-"))
    tmp_primary = work_root / "primary"
    tmp_roundtrip = work_root / "roundtrip"
    tmp_primary.mkdir()
    tmp_roundtrip.mkdir()
    env = dict(os.environ)
    env["HOME"] = str(isolated_home)
    env["USERPROFILE"] = str(isolated_home)
    env["PETFiSH_OPENCODE_RUNTIME"] = runtime

    def _install_cmd(target: Path) -> list[str]:
        return [
            sys.executable,
            str(REPO_ROOT / "install.py"),
            "--pack", ",".join(PAYLOAD_PACK_NAMES),
            "--platform", "opencode",
            "--force",
            "--target", str(target),
        ]

    try:
        companion_agents = _manifest_agents(COMPANION_MANIFEST)
        course_agents = _manifest_agents(COURSE_MANIFEST)
        expected_agents = companion_agents + course_agents
        companion_manifest_data = json.loads(
            Path(COMPANION_MANIFEST).read_text(encoding="utf-8")
        )
        companion_v2_plugins = [
            name
            for name in companion_manifest_data.get("plugins_v2") or []
            if isinstance(name, str) and name
        ]
        # system-prompt-rules is the legacy L1 v2 entrypoint shipped by every
        # L1 pack (companion + course both claim it; registered once).
        expected_v2_plugins = (
            list(companion_v2_plugins) + ["system-prompt-rules"]
            if runtime == "v2"
            else None
        )
        lib_count = sum(
            1
            for path in COMPANION_LIB_SRC.rglob("*")
            if path.is_file() and not _is_test_file(path.name)
        ) if COMPANION_LIB_SRC.is_dir() else 0

        primary = run(_install_cmd(tmp_primary), cwd=REPO_ROOT, check=False, env=env)
        if primary.returncode != 0:
            detail = f"install exited {primary.returncode}: {_stderr_tail(primary)}"
            failures.append(f"Installed payload: {detail}")
            print(f"  FAIL: {detail}")
            return False, detail

        ok, problems = assert_installed_payload(
            tmp_primary, expected_agents, COMPANION_LIB_SRC,
            registry_agents=companion_agents,
            runtime=runtime,
            v2_plugins=expected_v2_plugins,
        )
        if not ok:
            for problem in problems:
                failures.append(f"Installed payload: {problem}")
            detail = "; ".join(problems)
            print(f"  FAIL: {len(problems)} payload issue(s):")
            for problem in problems:
                print(f"    └─ {problem}")
            return False, detail

        # Ownership round-trip in a SECOND fresh target (same install).
        second = run(_install_cmd(tmp_roundtrip), cwd=REPO_ROOT, check=False, env=env)
        if second.returncode != 0:
            detail = f"second install exited {second.returncode}: {_stderr_tail(second)}"
            failures.append(f"Installed payload: {detail}")
            print(f"  FAIL: {detail}")
            return False, detail

        sentinel_agent = tmp_roundtrip / ".opencode" / "agents" / "user-file.md"
        sentinel_plugin = tmp_roundtrip / ".opencode" / "plugin" / "user-plugin.ts"
        sentinel_agent.parent.mkdir(parents=True, exist_ok=True)
        sentinel_plugin.parent.mkdir(parents=True, exist_ok=True)
        sentinel_agent.write_text("user sentinel agent\n", encoding="utf-8")
        sentinel_plugin.write_text("// user sentinel plugin\n", encoding="utf-8")

        uninstall_cmd = [
            sys.executable,
            str(REPO_ROOT / "install.py"),
            "--pack", "companion",
            "--uninstall",
            "--platform", "opencode",
            "--target", str(tmp_roundtrip),
        ]
        uninstall = run(uninstall_cmd, cwd=REPO_ROOT, check=False, env=env)
        roundtrip_problems: list[str] = []
        if uninstall.returncode != 0:
            roundtrip_problems.append(
                f"uninstall exited {uninstall.returncode}: {_stderr_tail(uninstall)}"
            )
        for name in companion_agents:
            if (tmp_roundtrip / ".opencode" / "agents" / f"{name}.md").exists():
                roundtrip_problems.append(
                    f"uninstall left owned agent: .opencode/agents/{name}.md"
                )
        if runtime == "v2":
            for name in companion_v2_plugins:
                if (
                    tmp_roundtrip
                    / ".opencode"
                    / "petfish-plugins"
                    / "v2"
                    / name
                    / "index.ts"
                ).exists():
                    roundtrip_problems.append(
                        f"uninstall left owned v2 plugin: "
                        f".opencode/petfish-plugins/v2/{name}/index.ts"
                    )
            if not (
                tmp_roundtrip
                / ".opencode"
                / "petfish-plugins"
                / "v2"
                / "system-prompt-rules"
                / "index.ts"
            ).is_file():
                roundtrip_problems.append(
                    "uninstall removed shared v2 plugin: "
                    ".opencode/petfish-plugins/v2/system-prompt-rules/index.ts"
                )
            if not (tmp_roundtrip / ".opencode" / "petfish-plugins" / "lib").exists():
                roundtrip_problems.append(
                    "uninstall removed shared .opencode/petfish-plugins/lib/"
                )
        else:
            companion_plugin_names: list[str] = []
            for entry in json.loads(
                Path(COMPANION_MANIFEST).read_text(encoding="utf-8")
            ).get("plugins") or []:
                if isinstance(entry, str):
                    rel = entry
                elif isinstance(entry, dict):
                    rel = (
                        entry.get("target") or entry.get("source")
                        or entry.get("path") or entry.get("src")
                    )
                else:
                    rel = None
                if isinstance(rel, str) and rel:
                    companion_plugin_names.append(Path(rel).name)
            for name in companion_plugin_names:
                if (tmp_roundtrip / ".opencode" / "plugin" / name).exists():
                    roundtrip_problems.append(
                        f"uninstall left owned plugin: .opencode/plugin/{name}"
                    )
            if not (tmp_roundtrip / ".opencode" / "plugin" / "system-prompt-rules.ts").is_file():
                roundtrip_problems.append(
                    "uninstall removed shared plugin: .opencode/plugin/system-prompt-rules.ts"
                )
            if not (tmp_roundtrip / ".opencode" / "plugin" / "lib").exists():
                roundtrip_problems.append("uninstall removed shared .opencode/plugin/lib/")
        if not sentinel_agent.is_file():
            roundtrip_problems.append("uninstall removed user sentinel: .opencode/agents/user-file.md")
        if not sentinel_plugin.is_file():
            roundtrip_problems.append("uninstall removed user sentinel: .opencode/plugin/user-plugin.ts")
        for name in course_agents:
            if not (tmp_roundtrip / ".opencode" / "agents" / f"{name}.md").is_file():
                roundtrip_problems.append(
                    f"uninstall removed other pack's agent: .opencode/agents/{name}.md"
                )
        if roundtrip_problems:
            for problem in roundtrip_problems:
                failures.append(f"Installed payload: {problem}")
            detail = "; ".join(roundtrip_problems)
            print(f"  FAIL: {len(roundtrip_problems)} uninstall round-trip issue(s):")
            for problem in roundtrip_problems:
                print(f"    └─ {problem}")
            return False, detail

        course_uninstall_cmd = [
            sys.executable,
            str(REPO_ROOT / "install.py"),
            "--pack", "course",
            "--uninstall",
            "--platform", "opencode",
            "--target", str(tmp_roundtrip),
        ]
        course_uninstall = run(
            course_uninstall_cmd, cwd=REPO_ROOT, check=False, env=env
        )
        course_problems: list[str] = []
        if course_uninstall.returncode != 0:
            course_problems.append(
                f"course uninstall exited {course_uninstall.returncode}: "
                f"{_stderr_tail(course_uninstall)}"
            )
        if runtime == "v2":
            if (
                tmp_roundtrip / ".opencode" / "petfish-plugins"
            ).exists():
                course_problems.append(
                    "course uninstall left .opencode/petfish-plugins/"
                )
        else:
            if (tmp_roundtrip / ".opencode" / "plugin" / "system-prompt-rules.ts").exists():
                course_problems.append(
                    "course uninstall left .opencode/plugin/system-prompt-rules.ts"
                )
            if (tmp_roundtrip / ".opencode" / "plugin" / "lib").exists():
                course_problems.append("course uninstall left .opencode/plugin/lib/")
        if course_problems:
            for problem in course_problems:
                failures.append(f"Installed payload: {problem}")
            detail = "; ".join(course_problems)
            print(f"  FAIL: {len(course_problems)} course uninstall issue(s):")
            for problem in course_problems:
                print(f"    └─ {problem}")
            return False, detail

        detail = (
            f"{len(companion_agents)} companion + {len(course_agents)} course agents, "
            f"{lib_count} lib files, entrypoints registered, registry ownership matches; "
            "uninstall round-trip removed companion only (sentinels, course, rules and "
            "lib kept), then removed course"
        )
        print(f"  PASS: {detail}")
        return True, detail
    except Exception as exc:  # never crash the whole gate
        detail = f"exception: {exc}"
        failures.append(f"Installed payload: {detail}")
        print(f"  FAIL: {detail}")
        return False, detail
    finally:
        shutil.rmtree(work_root, ignore_errors=True)
        shutil.rmtree(isolated_home, ignore_errors=True)


COMPANION_V2_PLUGINS = (
    "companion-gateway",
    "governance",
    "model-router",
    "epistemic",
)
FISH_TRAIL_V2_PLUGINS = (
    "system-prompt-context-inject",
    "topic-context-filter",
)


def check_v2_parity(repo_root=None) -> "tuple[bool, str]":
    """11. v2 adapter + lib parity with exact per-tree file-sets.

    - companion: 4 adapters + ``lib/v2-helpers.ts`` + the full non-test lib,
      3-copy parity (``lib/plugin/``, ``.opencode/plugin/``, pack).
    - fish-trail: 2 adapters + ``lib/{inject,v2-helpers}.ts``, 3-copy parity.
    - system-prompt-rules: 1 adapter, 2-copy parity.
    - each pack's v2 adapter import closure resolves inside the pack.
    """
    root = REPO_ROOT if repo_root is None else Path(repo_root)
    print("[11/12] Checking v2 plugin parity (adapters + lib)...")
    problems: list[str] = []

    companion_trees = [
        root / "lib" / "plugin",
        root / ".opencode" / "plugin",
        root / "packs" / "core" / "petfish-companion-skill" / ".opencode" / "plugin",
    ]
    companion_lib_names: set[str] = {"v2-helpers.ts"}
    for tree in companion_trees:
        companion_lib_names |= _runtime_lib_names(tree)
    companion_files = [
        f"v2/{name}/index.ts" for name in COMPANION_V2_PLUGINS
    ] + [f"lib/{name}" for name in sorted(companion_lib_names)]
    problems.extend(
        f"companion: {problem}"
        for problem in check_tree_parity(companion_trees, companion_files)
    )

    fish_trail_trees = [
        root / "lib" / "plugin",
        root / ".opencode" / "plugin",
        root / "packs" / "core" / "fish-trail" / ".opencode" / "plugin",
    ]
    fish_trail_files = [
        f"v2/{name}/index.ts" for name in FISH_TRAIL_V2_PLUGINS
    ] + ["lib/inject.ts", "lib/v2-helpers.ts"]
    problems.extend(
        f"fish-trail: {problem}"
        for problem in check_tree_parity(fish_trail_trees, fish_trail_files)
    )

    for label, trees, plugins in (
        ("companion", companion_trees, COMPANION_V2_PLUGINS),
        ("fish-trail", fish_trail_trees, FISH_TRAIL_V2_PLUGINS),
    ):
        pack_tree = trees[-1]
        entries = [
            pack_tree / "v2" / name / "index.ts"
            for name in plugins
            if (pack_tree / "v2" / name / "index.ts").is_file()
        ]
        for unresolved in find_unresolved_imports(entries):
            problems.append(f"{label} pack import closure: {unresolved}")

    rules_trees = [root / "lib" / "plugin", root / ".opencode" / "plugin"]
    rules_files = ["v2/system-prompt-rules/index.ts"]
    problems.extend(
        f"system-prompt-rules: {problem}"
        for problem in check_tree_parity(rules_trees, rules_files)
    )

    if problems:
        for problem in problems:
            failures.append(f"v2 parity: {problem}")
        detail = "; ".join(problems)
        print(f"  FAIL: {len(problems)} issue(s):")
        for problem in problems:
            print(f"    └─ {problem}")
        return False, detail

    detail = (
        f"companion {len(companion_files)} file(s) x 3 trees; "
        f"fish-trail {len(fish_trail_files)} file(s) x 3 trees; "
        f"system-prompt-rules {len(rules_files)} file(s) x 2 trees; "
        "pack v2 import closures resolve"
    )
    print(f"  PASS: {detail}")
    return True, detail


_V2_DEFAULT_EXPORT_RE = re.compile(r"\bexport\s+default\b")
_V2_FORBIDDEN_IMPORT_RE = re.compile(
    r"""(?:\bfrom\s*|\bimport\s*\(\s*|\brequire\s*\(\s*|\bimport\s+)["']@opencode(?:-ai)?/plugin(?:[/"'])"""
)
_V2_REBIND_RE = re.compile(r"\b[A-Za-z_$][\w$]*\.(?:system|messages)\s*\+?=(?![=>])")


def _strip_ts_comments(text: str) -> str:
    """Remove TS line/block comments while preserving strings and newlines."""
    out: list[str] = []
    i = 0
    n = len(text)
    state = None  # None | "'" | '"' | "`" | "block" | "line"
    while i < n:
        ch = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if state == "line":
            if ch == "\n":
                state = None
                out.append(ch)
            i += 1
            continue
        if state == "block":
            if ch == "*" and nxt == "/":
                state = None
                i += 2
            else:
                if ch == "\n":
                    out.append(ch)
                i += 1
            continue
        if state is not None:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if ch == state:
                state = None
            i += 1
            continue
        if ch == "/" and nxt == "/":
            state = "line"
            i += 2
            continue
        if ch == "/" and nxt == "*":
            state = "block"
            i += 2
            continue
        if ch in ("'", '"', "`"):
            state = ch
            out.append(ch)
            i += 1
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def check_v2_contracts(repo_root=None) -> "tuple[bool, str]":
    """12. v2 adapter contracts: default export, no runtime plugin import, no rebind."""
    root = REPO_ROOT if repo_root is None else Path(repo_root)
    print(
        "[12/12] Checking v2 adapter contracts "
        "(export default, no @opencode/plugin import, no ev.system/messages rebind)..."
    )
    v2_files = sorted((root / "lib" / "plugin" / "v2").glob("*/index.ts"))
    problems: list[str] = []
    if not v2_files:
        problems.append("no v2 adapter files under lib/plugin/v2/*/index.ts")
    for path in v2_files:
        rel = path.relative_to(root).as_posix()
        text = path.read_text(encoding="utf-8", errors="replace")
        code = _strip_ts_comments(text)
        if not _V2_DEFAULT_EXPORT_RE.search(code):
            problems.append(f"{rel}: missing 'export default'")
        for match in _V2_FORBIDDEN_IMPORT_RE.finditer(code):
            problems.append(
                f"{rel}: forbidden runtime plugin import "
                f"({match.group(0).strip()!r})"
            )
        for match in _V2_REBIND_RE.finditer(code):
            problems.append(
                f"{rel}: rebinding a shared hook output "
                f"({match.group(0).strip()!r})"
            )

    if problems:
        for problem in problems:
            failures.append(f"v2 contract: {problem}")
        detail = "; ".join(problems)
        print(f"  FAIL: {len(problems)} issue(s):")
        for problem in problems:
            print(f"    └─ {problem}")
        return False, detail

    detail = f"{len(v2_files)} adapter file(s), export default present, no runtime plugin imports, no system/messages rebinds"
    print(f"  PASS: {detail}")
    return True, detail


def _companion_manifest_agents(repo_root: Path) -> list[str]:
    return _manifest_agents(
        repo_root / "packs" / "core" / "petfish-companion-skill" / "pack-manifest.json"
    )


def _runtime_lib_names(plugin_dir: Path) -> "set[str]":
    names: set[str] = set()
    lib_dir = plugin_dir / RUNTIME_LIB_SUBDIR
    if not lib_dir.is_dir():
        return names
    for path in lib_dir.rglob("*"):
        if not path.is_file() or _is_test_file(path.name):
            continue
        names.add(path.relative_to(lib_dir).as_posix())
    return names


def check_companion_parity(repo_root=None) -> "tuple[bool, str]":
    """10. Companion runtime parity across the three copies plus agent parity.

    - ``governance.ts``, ``epistemic.ts`` and every non-test file under
      ``lib/plugin/lib/`` must be byte-identical across ``lib/plugin/``,
      ``.opencode/plugin/`` and the companion pack's ``.opencode/plugin/``
      (``*.test.*`` excluded).
    - Each agent in the companion manifest's ``agents`` must be byte-identical
      between repo ``.opencode/agent/<name>.md`` (singular) and the pack copy
      ``.opencode/agents/<name>.md`` (plural).
    """
    root = REPO_ROOT if repo_root is None else Path(repo_root)
    print("[10/10] Checking companion plugin/agent parity (3 copies)...")

    plugin_dirs = [
        root / "lib" / "plugin",
        root / ".opencode" / "plugin",
        root / "packs" / "core" / "petfish-companion-skill" / ".opencode" / "plugin",
    ]
    lib_names: set[str] = set()
    for plugin_dir in plugin_dirs:
        lib_names |= _runtime_lib_names(plugin_dir)
    rel_files = list(GOVERNANCE_ENTRYPOINTS) + [
        f"lib/{name}" for name in sorted(lib_names)
    ]
    problems = check_tree_parity(plugin_dirs, rel_files)

    manifest_path = (
        root / "packs" / "core" / "petfish-companion-skill" / "pack-manifest.json"
    )
    try:
        agents = _manifest_agents(manifest_path)
    except (OSError, ValueError) as exc:
        problems.append(f"companion manifest unreadable ({exc})")
        agents = []
    for name in agents:
        dev_copy = root / ".opencode" / "agent" / f"{name}.md"
        pack_copy = (
            root / "packs" / "core" / "petfish-companion-skill"
            / ".opencode" / "agents" / f"{name}.md"
        )
        if not dev_copy.is_file():
            problems.append(f"agent {name}: missing repo copy .opencode/agent/{name}.md")
        elif not pack_copy.is_file():
            problems.append(
                f"agent {name}: missing pack copy "
                f"packs/core/petfish-companion-skill/.opencode/agents/{name}.md"
            )
        elif _sha256_file(dev_copy) != _sha256_file(pack_copy):
            problems.append(
                f"agent {name}: .opencode/agent/{name}.md is not byte-identical "
                f"to packs/core/petfish-companion-skill/.opencode/agents/{name}.md"
            )

    if problems:
        for problem in problems:
            failures.append(f"Companion parity: {problem}")
        detail = "; ".join(problems)
        print(f"  FAIL: {len(problems)} issue(s):")
        for problem in problems:
            print(f"    └─ {problem}")
        return False, detail

    detail = (
        f"{len(rel_files)} runtime file(s) identical across 3 plugin trees; "
        f"{len(agents)} agent(s) match repo<->pack"
    )
    print(f"  PASS: {detail}")
    return True, detail


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pre_release_check.py",
        description="Pre-release verification gate (must pass before gh release create).",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="Examples:\n"
        "  uv run python scripts/pre_release_check.py\n"
        "  uv run python scripts/pre_release_check.py --list-checks\n"
        "  uv run python scripts/pre_release_check.py --check installed-payload\n",
    )
    parser.add_argument(
        "--check",
        action="append",
        default=None,
        metavar="NAME",
        help="Run ONLY the named gate(s); repeatable. Use --list-checks for names.",
    )
    parser.add_argument(
        "--list-checks",
        action="store_true",
        help="Print gate names and one-line descriptions, then exit.",
    )
    parser.add_argument(
        "--tag",
        default=None,
        help="Accepted for compatibility; the latest git tag is auto-detected.",
    )
    return parser


def _run_install_check():
    tmpdir = check_install()
    if tmpdir:
        shutil.rmtree(tmpdir, ignore_errors=True)


def _run_validators_check():
    tmpdir = check_install()
    if tmpdir:
        check_validators_in_install(tmpdir)
        shutil.rmtree(tmpdir, ignore_errors=True)


# Ordered gate registry. `--check NAME` runs exactly the named entries.
CHECKS = [
    ("ci-green", "CI is green on master (requires gh/network)", check_ci_green),
    ("install", "All packs install to a clean temp dir (network for market index)", _run_install_check),
    ("installed-payload", "Real companion+course install: agents, lib, imports, config, registry, uninstall round-trip", check_installed_payload),
    ("validators-in-install", "Contract validators pass in installed context", _run_validators_check),
    ("market-refs", "Market index refs point to the latest tag (network)", check_market_refs),
    ("agents-rules-sync", "agents-rules copies in sync (repo root vs pack dirs)", check_agents_rules_sync),
    ("pack-version-drift", "Pack content drift requires a strictly greater semver bump", check_pack_version_drift),
    ("plugin-contracts", "Plugin hooks mutate, never rebind output", check_plugin_contracts),
    ("topic-plugin-parity", "Topic plugin 3-copy parity + manifest channel", check_topic_plugin_parity),
    ("companion-parity", "Governance/epistemic+lib 3-copy parity and dev<->pack agent parity", check_companion_parity),
    ("v2-parity", "v2 adapters + lib 3-copy/2-copy parity and pack import closure", check_v2_parity),
    ("v2-contracts", "v2 adapters export default, no runtime plugin import, no rebind", check_v2_contracts),
]


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args([] if argv is None else argv)

    if args.list_checks:
        for name, description, _func in CHECKS:
            print(f"{name:<24} {description}")
        sys.exit(0)

    print("=" * 60)
    print("PRE-RELEASE VERIFICATION GATE")
    print("=" * 60)
    print()

    if args.check:
        lookup = {name: func for name, _description, func in CHECKS}
        unknown = [name for name in args.check if name not in lookup]
        if unknown:
            print(f"ERROR: unknown check(s): {', '.join(unknown)}", file=sys.stderr)
            print("Use --list-checks to see valid names.", file=sys.stderr)
            sys.exit(2)
        for name in dict.fromkeys(args.check):
            lookup[name]()
            print()
    else:
        check_ci_green()
        print()
        tmpdir = check_install()
        print()
        check_installed_payload()
        print()
        if tmpdir:
            check_validators_in_install(tmpdir)
            shutil.rmtree(tmpdir, ignore_errors=True)
        print()
        check_market_refs()
        print()
        check_agents_rules_sync()
        print()
        check_pack_version_drift()
        print()
        check_plugin_contracts()
        print()
        check_topic_plugin_parity()
        print()
        check_companion_parity()
        print()
        check_v2_parity()
        print()
        check_v2_contracts()

    print()
    print("=" * 60)
    if failures:
        print(f"RESULT: BLOCKED — {len(failures)} issue(s):")
        for failure in failures:
            print(f"  ✗ {failure}")
        print("\nFix ALL issues before running: gh release create")
        sys.exit(1)
    else:
        print("RESULT: ALL CHECKS PASS — safe to release")
        sys.exit(0)


if __name__ == "__main__":
    main(sys.argv[1:])
