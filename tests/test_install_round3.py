"""Round-3 review fixes (F1, F2, F3, F5, F6, F7, F9, F11).

CLI-level where the defect is only reachable through ``main()``; the structural
allowlist lives in ``tests/test_install_structure.py``.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

import install as inst


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _write(path: Path, data: str = "x\n") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data, encoding="utf-8")


def _ws(tmp_path: Path) -> Path:
    target = tmp_path / "ws"
    target.mkdir()
    return target


def _build_pack(
    tmp_path: Path,
    name: str = "r3-pack",
    version: str = "1.0.0",
    *,
    agent: str | None = "sisyphus",
    plugin: bool = True,
    mcp: bool = False,
    skill: bool = True,
    example: dict | None = None,
) -> tuple[Path, dict]:
    pack = tmp_path / "pack"
    oc = pack / ".opencode"
    manifest: dict = {
        "name": name,
        "version": version,
        "description": "round3 test pack",
        "skills": [],
        "commands": [],
        "agents": [],
        "plugins": [],
    }
    if skill:
        _write(oc / "skills" / "alpha" / "SKILL.md", f"# alpha {version}\n")
        manifest["skills"] = ["alpha"]
    if agent:
        _write(oc / "agents" / f"{agent}.md", f"# agent {version}\n")
        manifest["agents"] = [agent]
    if plugin:
        _write(oc / "plugin" / "gw.ts", f"// gw {version}\n")
        manifest["plugins"] = [".opencode/plugin/gw.ts"]
    if mcp:
        _write(oc / "mcp" / "srv" / "server.py", f"# srv {version}\n")
        _write(oc / "mcp" / "srv" / "nested" / "deep.py", f"# deep {version}\n")
    if example is not None:
        _write(pack / "opencode.example.json", json.dumps(example) + "\n")
    _write(pack / "pack-manifest.json", json.dumps(manifest) + "\n")
    return pack, manifest


def _patch_pack(monkeypatch, pack: Path) -> None:
    monkeypatch.setattr(inst, "find_pack_dir_enhanced", lambda *a, **k: pack)
    monkeypatch.setattr(inst, "find_pack_dir", lambda *a, **k: pack)


def _run_cli(monkeypatch, tmp_path: Path, argv: list[str]) -> int:
    home = tmp_path / "pf-home"
    home.mkdir(exist_ok=True)
    monkeypatch.setattr(Path, "home", staticmethod(lambda: home))
    monkeypatch.setattr(inst, "_http_get_json", lambda *a, **k: None)
    monkeypatch.setattr(sys, "argv", ["install.py", *argv])
    return inst.main()


def _install(monkeypatch, tmp_path, pack, target, *extra, name="r3-pack") -> int:
    _patch_pack(monkeypatch, pack)
    return _run_cli(
        monkeypatch, tmp_path,
        ["--pack", name, "--target", str(target), *extra, "--offline"],
    )


def _upgrade(monkeypatch, tmp_path, pack, target, *extra, name="r3-pack") -> int:
    _patch_pack(monkeypatch, pack)
    return _run_cli(
        monkeypatch, tmp_path,
        ["--upgrade", "--pack", name, "--target", str(target), *extra, "--offline"],
    )


def _uninstall(monkeypatch, tmp_path, pack, target, *extra, name="r3-pack") -> int:
    _patch_pack(monkeypatch, pack)
    return _run_cli(
        monkeypatch, tmp_path,
        ["--pack", name, "--target", str(target), "--uninstall", *extra, "--offline"],
    )


def _read_reg(target: Path) -> dict:
    return json.loads(
        (target / ".opencode" / "installed-packs.json").read_text(encoding="utf-8")
    )


def _can_symlink(tmp_path: Path) -> bool:
    try:
        src = tmp_path / "_sym_probe_target"
        _write(src, "probe\n")
        link = tmp_path / "_sym_probe_link"
        os.symlink(src, link)
        link.unlink()
        return True
    except (OSError, NotImplementedError):
        return False


# ---------------------------------------------------------------------------
# F1 — ownership from decisions, not the plan
# ---------------------------------------------------------------------------


def test_skipped_unowned_agent_and_plugin_not_owned_then_force(tmp_path, monkeypatch):
    pack, _ = _build_pack(tmp_path, agent="sisyphus", plugin=True)
    target = _ws(tmp_path)
    agent_rel = ".opencode/agents/sisyphus.md"
    plugin_rel = ".opencode/plugin/gw.ts"
    agent = target / agent_rel
    plugin = target / plugin_rel
    _write(agent, "user version\n")
    _write(plugin, "// user plugin\n")

    assert _install(monkeypatch, tmp_path, pack, target) == 0
    entry = _read_reg(target)["packs"]["r3-pack"]
    assert agent_rel not in entry["files"]
    assert agent_rel not in entry["agent_paths"]
    assert plugin_rel not in entry["files"]
    assert plugin_rel not in entry["plugins"]
    assert entry["skills"] == ["alpha"]

    assert _upgrade(monkeypatch, tmp_path, pack, target) == 0
    assert _upgrade(monkeypatch, tmp_path, pack, target) == 0
    assert agent.read_text(encoding="utf-8") == "user version\n"
    assert plugin.read_text(encoding="utf-8") == "// user plugin\n"

    # --force takes ownership; a later upgrade refreshes both.
    assert _install(monkeypatch, tmp_path, pack, target, "--force") == 0
    entry = _read_reg(target)["packs"]["r3-pack"]
    assert agent_rel in entry["agent_paths"]
    assert plugin_rel in entry["plugins"]

    _write(pack / ".opencode" / "agents" / "sisyphus.md", "# refreshed agent\n")
    _write(pack / ".opencode" / "plugin" / "gw.ts", "// refreshed plugin\n")
    manifest = json.loads((pack / "pack-manifest.json").read_text(encoding="utf-8"))
    manifest["version"] = "2.0.0"
    _write(pack / "pack-manifest.json", json.dumps(manifest) + "\n")
    assert _upgrade(monkeypatch, tmp_path, pack, target) == 0
    assert agent.read_text(encoding="utf-8") == "# refreshed agent\n"
    assert plugin.read_text(encoding="utf-8") == "// refreshed plugin\n"


# ---------------------------------------------------------------------------
# F2 — legacy skill cleanup: containment + protected/claimed
# ---------------------------------------------------------------------------


def test_legacy_skill_dir_escape_refused(tmp_path, monkeypatch):
    pack, _ = _build_pack(tmp_path, name="legacy-pack", agent=None, plugin=False)
    target = _ws(tmp_path)
    outside = tmp_path / "outside-empty-dir"
    outside.mkdir()
    (outside / "keep.txt").write_text("KEEP\n", encoding="utf-8")
    _write(
        target / ".opencode" / "installed-packs.json",
        json.dumps(
            {
                "packs": {
                    "legacy-pack": {"version": "1.0.0", "skills": ["../outside-empty-dir"]}
                },
                "version": "2.0",
            }
        )
        + "\n",
    )
    _patch_pack(monkeypatch, pack)
    monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path / "pf-home"))
    (tmp_path / "pf-home").mkdir()
    monkeypatch.setattr(sys, "argv", [
        "install.py", "--pack", "legacy-pack", "--target", str(target),
        "--uninstall", "--offline",
    ])

    inst.main()
    assert (outside / "keep.txt").read_text(encoding="utf-8") == "KEEP\n"


def test_legacy_preexisting_identical_survives_skill_filter(tmp_path, monkeypatch):
    pack, _ = _build_pack(tmp_path, agent=None, plugin=False)
    target = _ws(tmp_path)
    skill_md = target / ".opencode" / "skills" / "alpha" / "SKILL.md"
    _write(skill_md, (pack / ".opencode" / "skills" / "alpha" / "SKILL.md").read_text(encoding="utf-8"))
    _write(
        target / ".opencode" / "installed-packs.json",
        json.dumps(
            {
                "packs": {
                    "r3-pack": {
                        "version": "1.0.0",
                        "skills": ["alpha"],
                        "preexisting_identical": [".opencode/skills/alpha/SKILL.md"],
                    }
                },
                "version": "2.0",
            }
        )
        + "\n",
    )
    _patch_pack(monkeypatch, pack)
    monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path / "pf-home2"))
    (tmp_path / "pf-home2").mkdir()
    monkeypatch.setattr(sys, "argv", [
        "install.py", "--pack", "r3-pack", "--target", str(target),
        "--uninstall", "--skill", "alpha", "--offline",
    ])

    inst.main()
    assert skill_md.is_file()


# ---------------------------------------------------------------------------
# F3 — final-component symlinks and REQUIRED failure semantics
# ---------------------------------------------------------------------------


def test_external_symlink_replaced_under_force(tmp_path, monkeypatch):
    if not _can_symlink(tmp_path):
        pytest.skip("symlinks not available")
    pack, _ = _build_pack(tmp_path, agent="sisyphus")
    target = _ws(tmp_path)
    outside = tmp_path / "outside.md"
    _write(outside, "OUTSIDE TARGET\n")
    dest = target / ".opencode" / "agents" / "sisyphus.md"
    dest.parent.mkdir(parents=True, exist_ok=True)
    os.symlink(outside, dest)

    assert _install(monkeypatch, tmp_path, pack, target, "--force") == 0
    assert dest.is_symlink() is False
    assert dest.read_text(encoding="utf-8") == "# agent 1.0.0\n"
    assert outside.read_text(encoding="utf-8") == "OUTSIDE TARGET\n"


def test_required_tree_symlinked_parent_fails_zero_writes(tmp_path, monkeypatch):
    if not _can_symlink(tmp_path):
        pytest.skip("symlinks not available")
    pack, _ = _build_pack(tmp_path, mcp=True)
    target = _ws(tmp_path)
    outside = tmp_path / "outside_tree"
    outside.mkdir()
    srv = target / ".opencode" / "mcp" / "srv"
    srv.mkdir(parents=True, exist_ok=True)
    os.symlink(outside, srv / "nested")

    code = _install(monkeypatch, tmp_path, pack, target)

    assert code != 0
    assert not (outside / "deep.py").exists()
    assert not (srv / "server.py").exists(), "zero writes before the pre-flight block"


def test_owned_file_replaced_by_symlink_removed_on_uninstall(tmp_path, monkeypatch):
    """An owned file replaced by a symlink is removed as a link, target untouched."""
    if not _can_symlink(tmp_path):
        pytest.skip("symlinks not available")
    pack, _ = _build_pack(tmp_path, agent="sisyphus", plugin=True, skill=False)
    target = _ws(tmp_path)
    assert _install(monkeypatch, tmp_path, pack, target) == 0
    reg = _read_reg(target)
    files = list(reg["packs"]["r3-pack"]["files"])
    rel = next(f for f in files if f.endswith("sisyphus.md"))
    link = target / rel
    assert link.is_file() and not link.is_symlink()
    outside = tmp_path / "outside_uninstall.md"
    _write(outside, "KEEP_UNINSTALL\n")
    link.unlink()
    os.symlink(outside, link)

    assert _uninstall(monkeypatch, tmp_path, pack, target) == 0
    assert outside.read_text(encoding="utf-8") == "KEEP_UNINSTALL\n"
    assert not link.exists() and not link.is_symlink(), "owned link must be removed"
    for f in files:
        p = target / f
        assert not p.exists() and not p.is_symlink(), f"residue: {f}"


def test_stale_file_replaced_by_symlink_removed_on_upgrade(tmp_path, monkeypatch):
    """A stale owned file replaced by a symlink is removed as a link on --upgrade."""
    if not _can_symlink(tmp_path):
        pytest.skip("symlinks not available")
    # A command is recorded only in `files` (not in the D36 legacy-adoption
    # fields), so dropping it makes it genuinely stale on the next --upgrade.
    pack, manifest = _build_pack(tmp_path, agent=None, plugin=False, skill=False)
    _write(pack / ".opencode" / "commands" / "cmd1.md", "# cmd 1.0.0\n")
    manifest = dict(manifest)
    manifest["commands"] = ["cmd1"]
    _write(pack / "pack-manifest.json", json.dumps(manifest) + "\n")
    target = _ws(tmp_path)
    assert _install(monkeypatch, tmp_path, pack, target) == 0
    link = target / ".opencode" / "commands" / "cmd1.md"
    assert link.is_file() and not link.is_symlink()
    # Drop the command from the pack so its installed copy becomes stale.
    (pack / ".opencode" / "commands" / "cmd1.md").unlink()
    manifest["commands"] = []
    manifest["version"] = "1.0.1"
    _write(pack / "pack-manifest.json", json.dumps(manifest) + "\n")
    outside = tmp_path / "outside_stale.md"
    _write(outside, "KEEP_STALE\n")
    link.unlink()
    os.symlink(outside, link)

    assert _upgrade(monkeypatch, tmp_path, pack, target) == 0
    assert outside.read_text(encoding="utf-8") == "KEEP_STALE\n"
    assert not link.exists() and not link.is_symlink(), "stale link must be removed"


def test_tree_root_symlink_replaced_under_force(tmp_path, monkeypatch):
    """A tree root that is a final symlink is unlinked under --force; target intact."""
    if not _can_symlink(tmp_path):
        pytest.skip("symlinks not available")
    pack, _ = _build_pack(tmp_path, agent=None, plugin=False, skill=True)
    target = _ws(tmp_path)
    outside = tmp_path / "outside_skill_root"
    outside.mkdir()
    marker = outside / "KEEP.txt"
    _write(marker, "KEEP\n")
    (target / ".opencode" / "skills").mkdir(parents=True, exist_ok=True)
    os.symlink(outside, target / ".opencode" / "skills" / "alpha")

    assert _install(monkeypatch, tmp_path, pack, target, "--force") == 0
    dest = target / ".opencode" / "skills" / "alpha"
    assert not dest.is_symlink() and dest.is_dir()
    assert (dest / "SKILL.md").is_file()
    assert marker.read_text(encoding="utf-8") == "KEEP\n"
    assert sorted(p.name for p in outside.iterdir()) == ["KEEP.txt"]


# ---------------------------------------------------------------------------
# F5 / F11 — plan validation drift and object-shaped JSON
# ---------------------------------------------------------------------------


def test_invalid_config_blocks_plugin_only_pack_zero_writes(tmp_path, monkeypatch):
    # No example file, so the plan has only a register_plugins op; the invalid
    # destination config must still be rejected in pre-flight.
    pack, _ = _build_pack(tmp_path, plugin=True, skill=True)
    target = _ws(tmp_path)
    _write(target / "opencode.json", "{ not json")

    code = _install(monkeypatch, tmp_path, pack, target)

    assert code != 0
    assert (target / "opencode.json").read_text(encoding="utf-8") == "{ not json"
    assert not (target / ".opencode" / "skills").exists()


def test_non_object_example_is_reported_not_crashing(tmp_path, monkeypatch):
    pack, _ = _build_pack(tmp_path, plugin=False, example=None)
    _write(pack / "opencode.example.json", "[1, 2, 3]\n")
    target = _ws(tmp_path)

    code = _install(monkeypatch, tmp_path, pack, target)

    assert code != 0
    assert not (target / ".opencode" / "skills").exists()


# ---------------------------------------------------------------------------
# F6 — legacy config cleanup is not inferred; uninstall backs up
# ---------------------------------------------------------------------------


def test_legacy_uninstall_keeps_unrelated_config_and_backs_up(tmp_path, monkeypatch):
    pack, _ = _build_pack(tmp_path, name="legacy-pack", agent=None, skill=True, plugin=True)
    _write(pack / ".opencode" / "mcp" / "srv" / "server.py", "# srv\n")
    example = {
        "mcp": {"srv": {"type": "local", "command": ["x"]}},
        "permission": {"skill": {"allow": ["from-pack"]}},
        "plugin": [".opencode/plugin/gw.ts"],
    }
    _write(pack / "opencode.example.json", json.dumps(example) + "\n")
    target = _ws(tmp_path)
    cfg = target / "opencode.json"
    _write(
        cfg,
        json.dumps(
            {
                "mcp": {"srv": {"type": "local"}, "keepme": {"type": "local"}},
                "permission": {"skill": {"allow": ["user-own"]}},
                "plugin": [".opencode/plugin/gw.ts", ".opencode/plugin/user.ts"],
            }
        )
        + "\n",
    )
    _write(
        target / ".opencode" / "installed-packs.json",
        json.dumps(
            {"packs": {"legacy-pack": {"version": "1.0.0", "skills": ["alpha"]}}, "version": "2.0"}
        )
        + "\n",
    )
    _patch_pack(monkeypatch, pack)
    monkeypatch.setattr(Path, "home", staticmethod(lambda: tmp_path / "pf-home3"))
    (tmp_path / "pf-home3").mkdir()
    monkeypatch.setattr(sys, "argv", [
        "install.py", "--pack", "legacy-pack", "--target", str(target),
        "--uninstall", "--offline",
    ])

    assert inst.main() == 0
    data = json.loads(cfg.read_text(encoding="utf-8"))
    assert data["permission"]["skill"] == {"allow": ["user-own"]}
    assert "srv" not in data["mcp"]
    assert "keepme" in data["mcp"]
    plugin_targets = [e[0] if isinstance(e, list) else e for e in data["plugin"]]
    assert ".opencode/plugin/gw.ts" not in plugin_targets
    assert ".opencode/plugin/user.ts" in plugin_targets
    assert list(target.glob("opencode.json.*.bak")), "uninstall must back up the config"


# ---------------------------------------------------------------------------
# F7 — run-level order: all plans blocked => no migration / no dirs
# ---------------------------------------------------------------------------


def test_all_blocked_skips_migration(tmp_path, monkeypatch):
    pack, _ = _build_pack(tmp_path, mcp=True, skill=True, plugin=False)
    target = _ws(tmp_path)
    # A differing unowned REQUIRED MCP file blocks the pack.
    _write(target / ".opencode" / "mcp" / "srv" / "server.py", "# USER SERVER\n")
    cfg = target / "opencode.json"
    original = json.dumps(
        {"mcp": {"context-state": {"command": ["python", "context-router/server.py"]}}}
    ) + "\n"
    _write(cfg, original)

    code = _install(monkeypatch, tmp_path, pack, target)

    assert code != 0
    assert cfg.read_text(encoding="utf-8") == original, "migration must not run"
    assert not (target / ".opencode" / "skills").exists()


# ---------------------------------------------------------------------------
# F9 — managed instruction sections are section-owned
# ---------------------------------------------------------------------------


def test_managed_section_preserves_outside_content(tmp_path, monkeypatch):
    # A non-L1 pack merges its AGENTS.md as a managed section.
    pack, _ = _build_pack(tmp_path, name="section-pack", agent=None, plugin=False)
    _write(pack / "AGENTS.md", "# PACK SECTION\n")
    target = _ws(tmp_path)
    agents_md = target / "AGENTS.md"
    original = "PREAMBLE LINE\n\nTRAILER LINE\n"
    _write(agents_md, original)

    assert _install(monkeypatch, tmp_path, pack, target, name="section-pack") == 0
    after_install = agents_md.read_text(encoding="utf-8")
    assert "PREAMBLE LINE" in after_install
    assert "TRAILER LINE" in after_install
    assert "# PACK SECTION" in after_install

    assert _uninstall(monkeypatch, tmp_path, pack, target, name="section-pack") == 0
    after_uninstall = agents_md.read_text(encoding="utf-8")
    assert after_uninstall == original


# ---------------------------------------------------------------------------
# F11 — dead helper removed
# ---------------------------------------------------------------------------


def test_resolve_pack_alias_removed():
    assert not hasattr(inst, "resolve_pack_alias")
