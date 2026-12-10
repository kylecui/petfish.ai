"""D49 operation-plan tests: one plan drives pre-flight and execution."""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path

import install as inst


def _write(path: Path, data: str = "x\n") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data, encoding="utf-8")


def _ws(tmp_path: Path):
    target = tmp_path / "ws"
    target.mkdir()
    plat = {
        "skills_dir": target / ".opencode" / "skills",
        "commands_dir": target / ".opencode" / "commands",
        "agents_dir": target / ".opencode" / "agents",
        "config_file": str(target / "opencode.json"),
        "instructions_file": "AGENTS.md",
    }
    return target, plat


def _ctx(target: Path):
    return inst.CollisionContext(
        target, {"packs": {}, "version": "2.0"}, "plan-pack", force=False
    )


def _plan(pack_dir, target, plat, manifest, ctx, *, plat_name="opencode",
          use_global=False, skill_filter=None, platforms_data=None):
    return inst._plan_pack_ops(
        pack_dir=pack_dir,
        target=target,
        plat_dirs=plat,
        manifest=manifest,
        pack_name=manifest.get("name", "plan-pack"),
        plat_name=plat_name,
        platforms_data=platforms_data or {},
        use_global=use_global,
        skill_filter=skill_filter,
        force=False,
        ctx=ctx,
    )


def _preflight(plan, ctx, target, plat):
    return inst._preflight_pack_plan(
        plan,
        ctx,
        target=target,
        scope_root=ctx.scope_root,
        global_dirs=ctx.global_dirs,
        plat_dirs=plat,
    )


def _build_pack(tmp_path: Path, name="plan-pack", skills=("alpha",), example_plugins=None):
    pack = tmp_path / "pack"
    oc = pack / ".opencode"
    for s in skills:
        _write(oc / "skills" / s / "SKILL.md", f"# {s}\n")
    _write(oc / "commands" / "cmd1.md", "# cmd\n")
    _write(oc / "agents" / "atlas.md", "# atlas\n")
    _write(oc / "plugin" / "gw.ts", "// gw\n")
    _write(oc / "mcp" / "srv" / "server.py", "# srv\n")
    manifest = {
        "name": name,
        "version": "1.0.0",
        "description": "plan test pack",
        "skills": list(skills),
        "commands": ["cmd1"],
        "agents": ["atlas"],
        "plugins": [".opencode/plugin/gw.ts"],
    }
    example = {"mcp": {"srv": {"type": "local", "command": ["x"]}}}
    if example_plugins is not None:
        example["plugin"] = example_plugins
    _write(pack / "pack-manifest.json", json.dumps(manifest) + "\n")
    _write(pack / "opencode.example.json", json.dumps(example) + "\n")
    return pack, manifest


# ---------------------------------------------------------------------------
# 1. Real-pack matrix: no hypothetical-destination blockers
# ---------------------------------------------------------------------------


def test_real_pack_matrix_has_no_blockers():
    platforms_data = inst.load_platforms()
    packs_root = inst.SCRIPT_ROOT / "packs"
    pack_dirs = []
    for sub in ("core", "optional"):
        base = packs_root / sub
        if base.is_dir():
            for child in sorted(base.iterdir()):
                if (child / "pack-manifest.json").is_file():
                    pack_dirs.append(child)
    assert pack_dirs, "no packs found"

    failures = []
    tmp = Path(__import__("tempfile").mkdtemp(prefix="plan-matrix-"))
    try:
        for plat_name in ("opencode", "claude", "codex"):
            for use_global in (False, True):
                target = tmp / f"{plat_name}-{use_global}"
                target.mkdir(parents=True, exist_ok=True)
                plat_dirs = inst.get_platform_dirs(
                    plat_name, platforms_data, use_global, target
                )
                for pack_dir in pack_dirs:
                    manifest = inst.load_manifest(pack_dir)
                    if manifest is None:
                        continue
                    ctx = inst.CollisionContext(
                        target, {"packs": {}, "version": "2.0"},
                        manifest.get("name", pack_dir.name),
                        global_dirs=inst._configured_global_dirs(platforms_data),
                    )
                    plan = _plan(
                        pack_dir, target, plat_dirs, manifest, ctx,
                        plat_name=plat_name, use_global=use_global,
                        platforms_data=platforms_data,
                    )
                    findings = _preflight(plan, ctx, target, plat_dirs)
                    if findings:
                        failures.append(
                            (plat_name, use_global, pack_dir.name, findings)
                        )
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    assert failures == [], failures


# ---------------------------------------------------------------------------
# 2. Plan equals execution
# ---------------------------------------------------------------------------


def test_companion_plan_equals_execution(tmp_path):
    companion = inst.SCRIPT_ROOT / "packs" / "core" / "petfish-companion-skill"
    manifest = inst.load_manifest(companion)
    target, plat = _ws(tmp_path)
    ctx = _ctx(target)

    plan = _plan(companion, target, plat, manifest, ctx)
    executed: list = []
    ok = inst._execute_pack_plan(
        plan,
        ctx,
        target=target,
        scope_root=ctx.scope_root,
        global_dirs=ctx.global_dirs,
        plat_dirs=plat,
        skill_filter=None,
        force=False,
        executed=executed,
    )
    assert ok is True
    planned = {(op["kind"], str(op["dest"])) for op in plan if op.get("dest") is not None}
    got = {(kind, str(dest)) for kind, dest in executed}
    assert got == planned


# ---------------------------------------------------------------------------
# 3. Global opencode: no workspace plugin/rules/MCP/config ops
# ---------------------------------------------------------------------------


def test_global_opencode_companion_has_no_workspace_paths(tmp_path):
    companion = inst.SCRIPT_ROOT / "packs" / "core" / "petfish-companion-skill"
    manifest = inst.load_manifest(companion)
    target = tmp_path / "home"
    target.mkdir()
    platforms_data = inst.load_platforms()
    plat = inst.get_platform_dirs("opencode", platforms_data, True, target)
    ctx = inst.CollisionContext(
        target, {"packs": {}, "version": "2.0"},
        manifest.get("name"), global_dirs=inst._configured_global_dirs(platforms_data),
    )

    plan = _plan(
        companion, target, plat, manifest, ctx,
        plat_name="opencode", use_global=True, platforms_data=platforms_data,
    )

    # Unit 2b adds global config/register ops; no op may target a workspace path.
    for op in plan:
        if op.get("dest") is None:
            continue
        text = str(op["dest"]).replace("\\", "/")
        assert ".opencode/plugin" not in text
        assert ".opencode/mcp" not in text
        assert ".opencode/agents-rules" not in text


# ---------------------------------------------------------------------------
# 4. skill_filter plans only selected skills; broken unselected does not block
# ---------------------------------------------------------------------------


def test_skill_filter_plans_only_selected_and_ignores_broken_unselected(tmp_path):
    pack, manifest = _build_pack(tmp_path, skills=("alpha", "beta"))
    # Break the unselected skill source.
    shutil.rmtree(pack / ".opencode" / "skills" / "beta")
    target, plat = _ws(tmp_path)
    ctx = _ctx(target)

    plan = _plan(pack, target, plat, manifest, ctx, skill_filter=["alpha"])
    findings = _preflight(plan, ctx, target, plat)

    assert findings == []
    tree_dests = [str(op["dest"]) for op in plan if op["kind"] == "tree" and op.get("dest")]
    assert any(d.endswith("alpha") for d in tree_dests)
    assert not any(d.endswith("beta") for d in tree_dests)


# ---------------------------------------------------------------------------
# 5. A pre-flight blocker means zero executed ops and no write
# ---------------------------------------------------------------------------


def test_blocker_means_zero_ops_and_no_write(tmp_path, monkeypatch):
    pack, manifest = _build_pack(tmp_path)
    target, plat = _ws(tmp_path)
    dest = target / ".opencode" / "mcp" / "srv" / "server.py"
    _write(dest, "# USER\n")
    ctx = _ctx(target)

    plan = _plan(pack, target, plat, manifest, ctx)
    findings = _preflight(plan, ctx, target, plat)
    assert findings, "expected a REQUIRED collision blocker"

    executed: list = []
    before = {p for p in target.rglob("*")}
    ok = inst._execute_pack_plan(
        plan, ctx, target=target, scope_root=ctx.scope_root,
        global_dirs=ctx.global_dirs, plat_dirs=plat, skill_filter=None,
        force=False, executed=executed,
    ) if not findings else False
    assert ok is False
    assert executed == []
    assert {p for p in target.rglob("*")} == before


# ---------------------------------------------------------------------------
# 6. Example-declared plugins count as shipped
# ---------------------------------------------------------------------------


def test_example_declared_plugins_are_shipped(tmp_path):
    pack, manifest = _build_pack(
        tmp_path, example_plugins=[[".opencode/plugin/extra.ts", {"enabled": True}]]
    )
    _write(pack / ".opencode" / "plugin" / "extra.ts", "// extra\n")
    target, plat = _ws(tmp_path)
    ctx = _ctx(target)

    _plan(pack, target, plat, manifest, ctx)

    assert ".opencode/plugin/extra.ts" in ctx.shipped_plugin_targets
