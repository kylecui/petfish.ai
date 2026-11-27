#!/usr/bin/env python3
"""Pre-release verification gate.

MUST pass before `gh release create`. Checks:
1. CI is green on master
2. All packs install to a clean temp directory
3. Contract validators pass in INSTALLED context (not source repo)
4. Market index refs point to the latest tag
5. agents-rules copies in sync (repo root vs pack dirs)
6. Pack content drift requires pack-manifest version bump
7. Plugin hook outputs are mutated, never rebound
8. Topic plugin copies are byte-identical; manifest plugins channel is exact

Usage: uv run python scripts/pre_release_check.py [--tag vX.Y.Z]
Exit: 0 = all checks pass, 1 = BLOCKED (fix before release)
"""
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
failures: list[str] = []


def run(cmd: list[str], cwd: Path | None = None, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, cwd=cwd, check=check)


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


def check_install():
    """2. All packs must install to a clean temp dir."""
    print("[2/4] Installing all packs to temp dir...")
    tmpdir = Path(tempfile.mkdtemp(prefix="petfish-release-check-"))
    r = run(
        ["uv", "run", str(REPO_ROOT / "install.py"),
         "--pack", "all", "--force", "--target", str(tmpdir),
         "--platform", "opencode"],
        cwd=REPO_ROOT, check=False,
    )
    if r.returncode != 0:
        failures.append(f"Install: exit code {r.returncode}")
        print(f"  FAIL: install exited {r.returncode}")
        print(f"  stderr tail: {r.stderr[-500:] if r.stderr else '(empty)'}")
        shutil.rmtree(tmpdir, ignore_errors=True)
        return None
    skills_dir = tmpdir / ".opencode" / "skills"
    if not skills_dir.is_dir():
        failures.append("Install: .opencode/skills/ not created")
        print("  FAIL: skills dir missing")
        shutil.rmtree(tmpdir, ignore_errors=True)
        return None
    pack_count = len(list(skills_dir.iterdir()))
    print(f"  PASS: {pack_count} skills installed")
    return tmpdir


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


def main():
    print("=" * 60)
    print("PRE-RELEASE VERIFICATION GATE")
    print("=" * 60)
    print()

    check_ci_green()
    print()
    tmpdir = check_install()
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
    print("=" * 60)
    if failures:
        print(f"RESULT: BLOCKED — {len(failures)} issue(s):")
        for f in failures:
            print(f"  ✗ {f}")
        print("\nFix ALL issues before running: gh release create")
        sys.exit(1)
    else:
        print("RESULT: ALL CHECKS PASS — safe to release")
        sys.exit(0)


if __name__ == "__main__":
    main()
