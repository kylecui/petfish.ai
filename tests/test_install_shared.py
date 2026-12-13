"""Round-10 W1/W2/W3 cross-pack sharing tests."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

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
    }
    return target, plat


def _build_pack(root: Path, name: str = "upgrade-test-pack", version: str = "1.0.0") -> Path:
    pack = root / "pack"
    oc = pack / ".opencode"
    _write(oc / "skills" / "alpha" / "SKILL.md", f"# alpha {version}\n")
    _write(oc / "commands" / "cmd1.md", f"# cmd {version}\n")
    _write(oc / "agents" / "atlas.md", f"# atlas {version}\n")
    _write(oc / "plugin" / "gw.ts", f"// gw {version}\n")
    _write(oc / "mcp" / "srv" / "server.py", f"# srv {version}\n")
    _write(
        pack / "opencode.example.json",
        json.dumps({"mcp": {"srv": {"type": "local", "command": ["x"]}}}) + "\n",
    )
    _write(
        pack / "pack-manifest.json",
        json.dumps(
            {
                "name": name,
                "version": version,
                "description": "shared test pack",
                "skills": ["alpha"],
                "commands": ["cmd1"],
                "agents": ["atlas"],
                "plugins": [
                    {
                        "source": ".opencode/plugin/gw.ts",
                        "target": ".opencode/plugin/gw.ts",
                        "options": {"enabled": True},
                    }
                ],
            }
        )
        + "\n",
    )
    return pack


def _patch(monkeypatch, pack: Path) -> None:
    monkeypatch.setattr(inst, "find_pack_dir_enhanced", lambda *a, **k: pack)
    monkeypatch.setattr(inst, "find_pack_dir", lambda *a, **k: pack)


def _install(monkeypatch, pack, name, target, plat):
    _patch(monkeypatch, pack)
    reg_path = target / ".opencode" / "installed-packs.json"
    registry = inst.load_registry(reg_path)
    ok = inst.install_single_pack(
        name, target, plat, False, reg_path, registry,
        plat_name="opencode", platforms_data=None,
    )
    assert ok is True
    inst.save_registry(reg_path, registry)
    return registry


def _uninstall(monkeypatch, pack, name, target, plat):
    _patch(monkeypatch, pack)
    return inst.uninstall_pack(name, target, plat, {}, inst.SCRIPT_ROOT, offline=True)


def _reg(target):
    return inst.load_registry(target / ".opencode" / "installed-packs.json")


def _save(target, registry):
    inst.save_registry(target / ".opencode" / "installed-packs.json", registry)


# --- W1 --------------------------------------------------------------------
def test_claimset_case_rules(tmp_path):
    scope = Path("C:/scope")
    ci = inst.ClaimSet(["C:/Global/Agents"], scope_root=scope, case_insensitive=True)
    assert ci.claims_path(Path("c:/global/agents/x.md"), scope)
    exact = inst.ClaimSet(["C:/Global/Agents"], scope_root=scope, case_insensitive=False)
    assert exact.claims_path(Path("C:/Global/Agents/x.md"), scope)
    assert not exact.claims_path(Path("c:/global/agents/x.md"), scope)


def test_absolute_claim_protects_descendant_on_uninstall(tmp_path, monkeypatch):
    pack = _build_pack(tmp_path)
    target, plat = _ws(tmp_path)
    registry = _install(monkeypatch, pack, "upgrade-test-pack", target, plat)
    outside = tmp_path / "globalroot" / "agents" / "shared"
    abs_file = outside / "AGENT.md"
    _write(abs_file, "S\n")
    registry["packs"]["upgrade-test-pack"]["files"].append(str(abs_file))
    registry["packs"]["other-pack"] = {"agent_paths": [str(outside)]}
    _save(target, registry)

    _uninstall(monkeypatch, pack, "upgrade-test-pack", target, plat)
    assert abs_file.is_file(), "absolute directory claim must protect its descendant"


def test_absolute_claim_protects_descendant_on_stale(tmp_path, monkeypatch):
    pack = _build_pack(tmp_path)
    target, plat = _ws(tmp_path)
    registry = _install(monkeypatch, pack, "upgrade-test-pack", target, plat)
    outside = tmp_path / "globalroot" / "agents" / "shared"
    abs_file = outside / "AGENT.md"
    _write(abs_file, "S\n")
    registry["packs"]["upgrade-test-pack"]["files"].append(str(abs_file))
    registry["packs"]["other-pack"] = {"agent_paths": [str(outside)]}
    _patch(monkeypatch, pack)
    reg_path = target / ".opencode" / "installed-packs.json"
    ok = inst.install_single_pack(
        "upgrade-test-pack", target, plat, False, reg_path, registry,
        plat_name="opencode", platforms_data=None, upgrade=True, explicit_upgrade=True,
    )
    assert ok is True
    assert abs_file.is_file()


# --- W2 --------------------------------------------------------------------
def test_legacy_shared_command_and_plugin_kept(tmp_path, monkeypatch):
    pack = _build_pack(tmp_path)
    target, plat = _ws(tmp_path)
    registry = _install(monkeypatch, pack, "upgrade-test-pack", target, plat)
    entry = registry["packs"]["upgrade-test-pack"]
    entry.pop("files", None)
    entry["commands"] = ["cmd1"]
    entry["plugins"] = [".opencode/plugin/gw.ts"]
    registry["packs"]["other-pack"] = {
        "files": [".opencode/commands/cmd1.md", ".opencode/plugin/gw.ts"]
    }
    _save(target, registry)

    _uninstall(monkeypatch, pack, "upgrade-test-pack", target, plat)
    assert (target / ".opencode" / "commands" / "cmd1.md").is_file()
    assert (target / ".opencode" / "plugin" / "gw.ts").is_file()


def test_legacy_preexisting_identical_agent_and_asset_kept(tmp_path, monkeypatch):
    pack = _build_pack(tmp_path)
    target, plat = _ws(tmp_path)
    registry = _install(monkeypatch, pack, "upgrade-test-pack", target, plat)
    entry = registry["packs"]["upgrade-test-pack"]
    entry.pop("files", None)
    entry["agent_paths"] = [".opencode/agents/atlas.md"]
    entry["plugin_assets"] = [".opencode/plugin/gw.ts"]
    entry["preexisting_identical"] = [
        ".opencode/agents/atlas.md",
        ".opencode/plugin/gw.ts",
    ]
    _save(target, registry)

    _uninstall(monkeypatch, pack, "upgrade-test-pack", target, plat)
    assert (target / ".opencode" / "agents" / "atlas.md").is_file()
    assert (target / ".opencode" / "plugin" / "gw.ts").is_file()


# --- W3 --------------------------------------------------------------------
def test_shared_mcp_and_plugin_registration_refcounted(tmp_path, monkeypatch):
    pack_a = _build_pack(tmp_path / "a")
    pack_b = _build_pack(tmp_path / "b", name="pack-b")
    target, plat = _ws(tmp_path)
    _install(monkeypatch, pack_a, "upgrade-test-pack", target, plat)
    _install(monkeypatch, pack_b, "pack-b", target, plat)

    cfg = json.loads((target / "opencode.json").read_text(encoding="utf-8"))
    assert "srv" in cfg["mcp"]
    assert any(
        (e == ".opencode/plugin/gw.ts") or (isinstance(e, list) and e and e[0] == ".opencode/plugin/gw.ts")
        for e in cfg["plugin"]
    )

    _uninstall(monkeypatch, pack_a, "upgrade-test-pack", target, plat)
    cfg = json.loads((target / "opencode.json").read_text(encoding="utf-8"))
    assert "srv" in cfg["mcp"], "MCP server still shipped by B must stay"
    assert any(
        (e == ".opencode/plugin/gw.ts") or (isinstance(e, list) and e and e[0] == ".opencode/plugin/gw.ts")
        for e in cfg["plugin"]
    ), "plugin tuple still shipped by B must stay"

    _uninstall(monkeypatch, pack_b, "pack-b", target, plat)
    cfg = json.loads((target / "opencode.json").read_text(encoding="utf-8"))
    assert "srv" not in cfg.get("mcp", {})
    assert not any(
        (e == ".opencode/plugin/gw.ts") or (isinstance(e, list) and e and e[0] == ".opencode/plugin/gw.ts")
        for e in cfg.get("plugin", [])
    )


def test_hooks_registration_refcounted(tmp_path):
    settings = tmp_path / "settings.json"
    _write(
        settings,
        json.dumps(
            {"hooks": {"UserPromptSubmit": [{"hooks": [{"type": "command", "command": "bash x.sh"}]}]}}
        ),
    )
    entry = {"hooks_added": [{"event": "UserPromptSubmit", "command": "bash x.sh"}]}
    assert inst._remove_owned_hooks(
        settings, entry, other_hooks={"UserPromptSubmit|bash x.sh"}
    ) == 0
    assert json.loads(settings.read_text(encoding="utf-8"))["hooks"]["UserPromptSubmit"]
    inst._remove_owned_hooks(settings, entry)
    assert "UserPromptSubmit" not in json.loads(settings.read_text(encoding="utf-8")).get("hooks", {})

# ===========================================================================
# W3 — CLI-level cross-pack reference counting (round 10)
# ===========================================================================

import sys  # noqa: E402


def _run(monkeypatch, tmp_path, home, argv):
    monkeypatch.setattr(inst, "_home_dir", lambda: home)
    monkeypatch.setattr(Path, "home", staticmethod(lambda: home))
    monkeypatch.setattr(inst, "_http_get_json", lambda *a, **k: None)
    monkeypatch.setattr(inst, "_uv_executable", lambda: tmp_path / "uv-fake")
    cwd = tmp_path / "cwd"
    cwd.mkdir(exist_ok=True)
    monkeypatch.chdir(cwd)
    monkeypatch.setattr(sys, "argv", ["install.py", *argv])
    return inst.main()


def _cfg_path(home, ws):
    if ws is not None:
        return ws / "opencode.json"
    return home / ".config" / "opencode" / "opencode.json"


def _cfg(home, ws):
    p = _cfg_path(home, ws)
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def _scope_args(scope, name, home, ws):
    if scope == "workspace":
        return ["--pack", name, "--target", str(ws), "--offline"]
    return ["--pack", name, "--global", "--offline"]


def _un_args(scope, name, ws):
    if scope == "workspace":
        return ["--pack", name, "--target", str(ws), "--uninstall", "--offline"]
    return ["--pack", name, "--global", "--uninstall", "--offline"]


def _do_install(monkeypatch, tmp_path, home, ws, pack, name, scope):
    _patch(monkeypatch, pack)
    return _run(monkeypatch, tmp_path, home, _scope_args(scope, name, home, ws))


def _do_uninstall(monkeypatch, tmp_path, home, ws, pack, name, scope, source=True):
    if source:
        _patch(monkeypatch, pack)
    else:
        monkeypatch.setattr(inst, "find_pack_dir_enhanced", lambda *a, **k: None)
        monkeypatch.setattr(inst, "find_pack_dir", lambda *a, **k: None)
    return _run(monkeypatch, tmp_path, home, _un_args(scope, name, ws))


def _has_server(cfg, name="srv"):
    return isinstance(cfg, dict) and name in (cfg.get("mcp") or {})


def _has_plugin(cfg):
    for e in (cfg or {}).get("plugin", []) or []:
        t = e[0] if isinstance(e, list) and e else e
        if str(t).lstrip("./").endswith("plugin/gw.ts"):
            return True
    return False


def _scope_setup(tmp_path, scope):
    home = tmp_path / "home"
    home.mkdir()
    ws = None
    if scope == "workspace":
        ws = tmp_path / "ws"
        ws.mkdir()
    return home, ws


@pytest.mark.parametrize("scope", ["workspace", "global"])
@pytest.mark.parametrize("order", ["ab", "ba"])
def test_w3_shared_mcp_and_plugin_refcounted(tmp_path, monkeypatch, scope, order):
    home, ws = _scope_setup(tmp_path, scope)
    pack_a = _build_pack(tmp_path / "a", name="pack-a")
    pack_b = _build_pack(tmp_path / "b", name="pack-b")
    assert _do_install(monkeypatch, tmp_path, home, ws, pack_a, "pack-a", scope) == 0
    assert _do_install(monkeypatch, tmp_path, home, ws, pack_b, "pack-b", scope) == 0
    cfg = _cfg(home, ws)
    assert _has_server(cfg) and _has_plugin(cfg)

    first = ("pack-a", pack_a) if order == "ab" else ("pack-b", pack_b)
    second = ("pack-b", pack_b) if order == "ab" else ("pack-a", pack_a)
    assert _do_uninstall(monkeypatch, tmp_path, home, ws, first[1], first[0], scope) == 0
    cfg = _cfg(home, ws)
    assert _has_server(cfg), "server still shipped by the remaining pack must stay"
    assert _has_plugin(cfg), "tuple still shipped by the remaining pack must stay"

    assert _do_uninstall(monkeypatch, tmp_path, home, ws, second[1], second[0], scope) == 0
    cfg = _cfg(home, ws)
    assert not _has_server(cfg or {})
    assert not _has_plugin(cfg or {})


@pytest.mark.parametrize("scope", ["workspace", "global"])
@pytest.mark.parametrize("order", ["ab", "ba"])
def test_w3_legacy_remaining_pack_claims_keep(tmp_path, monkeypatch, scope, order):
    home, ws = _scope_setup(tmp_path, scope)
    pack_a = _build_pack(tmp_path / "a", name="pack-a")
    pack_b = _build_pack(tmp_path / "b", name="pack-b")
    assert _do_install(monkeypatch, tmp_path, home, ws, pack_a, "pack-a", scope) == 0
    assert _do_install(monkeypatch, tmp_path, home, ws, pack_b, "pack-b", scope) == 0
    reg_path = (
        ws / ".opencode" / "installed-packs.json" if ws is not None
        else home / ".config" / "opencode" / "installed-packs.json"
    )
    reg = inst.load_registry(reg_path)
    entry_a = reg["packs"]["pack-a"]
    entry_a.pop("files", None)
    entry_a.pop("config_claims", None)
    inst.save_registry(reg_path, reg)

    first = ("pack-a", pack_a) if order == "ab" else ("pack-b", pack_b)
    second = ("pack-b", pack_b) if order == "ab" else ("pack-a", pack_a)
    assert _do_uninstall(monkeypatch, tmp_path, home, ws, first[1], first[0], scope) == 0
    cfg = _cfg(home, ws)
    assert _has_server(cfg) and _has_plugin(cfg), "remaining pack's claims must protect"
    assert _do_uninstall(monkeypatch, tmp_path, home, ws, second[1], second[0], scope) == 0
    cfg = _cfg(home, ws)
    assert not _has_server(cfg or {})
    assert not _has_plugin(cfg or {})


@pytest.mark.parametrize("scope", ["workspace", "global"])
def test_w3_user_same_name_server_never_removed(tmp_path, monkeypatch, scope):
    home, ws = _scope_setup(tmp_path, scope)
    cfg_path = _cfg_path(home, ws)
    _write(cfg_path, json.dumps({"mcp": {"srv": {"type": "local", "command": ["user"]}}}) + "\n")
    pack_a = _build_pack(tmp_path / "a", name="pack-a")
    assert _do_install(monkeypatch, tmp_path, home, ws, pack_a, "pack-a", scope) == 0
    assert _do_uninstall(monkeypatch, tmp_path, home, ws, pack_a, "pack-a", scope) == 0
    cfg = _cfg(home, ws)
    assert cfg is not None and "srv" in cfg.get("mcp", {})
    assert cfg["mcp"]["srv"]["command"] == ["user"]


def test_w3_unknown_claims_kept_with_notice(tmp_path, monkeypatch, capsys):
    home, ws = _scope_setup(tmp_path, "workspace")
    pack_a = _build_pack(tmp_path / "a", name="pack-a")
    pack_b = _build_pack(tmp_path / "b", name="pack-b")
    assert _do_install(monkeypatch, tmp_path, home, ws, pack_a, "pack-a", "workspace") == 0
    assert _do_install(monkeypatch, tmp_path, home, ws, pack_b, "pack-b", "workspace") == 0
    reg_path = ws / ".opencode" / "installed-packs.json"
    reg = inst.load_registry(reg_path)
    reg["packs"]["pack-b"] = {}
    inst.save_registry(reg_path, reg)
    capsys.readouterr()
    assert _do_uninstall(
        monkeypatch, tmp_path, home, ws, pack_b, "pack-a", "workspace", source=False
    ) == 0
    cfg = _cfg(home, ws)
    assert _has_server(cfg) and _has_plugin(cfg)
    assert "claim" in capsys.readouterr().err.lower()

import shutil  # noqa: E402


def _drop_example_mcp(pack: Path, version: str = "2.0.0") -> None:
    _write(pack / "opencode.example.json", json.dumps({"mcp": {}}) + "\n")
    shutil.rmtree(pack / ".opencode" / "mcp" / "srv", ignore_errors=True)
    manifest = json.loads((pack / "pack-manifest.json").read_text(encoding="utf-8"))
    manifest["version"] = version
    _write(pack / "pack-manifest.json", json.dumps(manifest) + "\n")


@pytest.mark.parametrize("scope", ["workspace", "global"])
def test_w3_upgrade_removes_stale_server(tmp_path, monkeypatch, scope):
    home, ws = _scope_setup(tmp_path, scope)
    pack_a = _build_pack(tmp_path / "a", name="pack-a")
    assert _do_install(monkeypatch, tmp_path, home, ws, pack_a, "pack-a", scope) == 0
    assert _has_server(_cfg(home, ws))

    _drop_example_mcp(pack_a)
    _patch(monkeypatch, pack_a)
    if scope == "workspace":
        argv = ["--upgrade", "--pack", "pack-a", "--target", str(ws), "--offline"]
    else:
        argv = ["--upgrade", "--pack", "pack-a", "--global", "--offline"]
    assert _run(monkeypatch, tmp_path, home, argv) == 0
    assert not _has_server(_cfg(home, ws) or {})


@pytest.mark.parametrize("scope", ["workspace", "global"])
def test_w3_upgrade_keeps_server_with_second_claimant(tmp_path, monkeypatch, scope):
    home, ws = _scope_setup(tmp_path, scope)
    pack_a = _build_pack(tmp_path / "a", name="pack-a")
    pack_b = _build_pack(tmp_path / "b", name="pack-b")
    assert _do_install(monkeypatch, tmp_path, home, ws, pack_a, "pack-a", scope) == 0
    assert _do_install(monkeypatch, tmp_path, home, ws, pack_b, "pack-b", scope) == 0

    _drop_example_mcp(pack_a)
    _patch(monkeypatch, pack_a)
    if scope == "workspace":
        argv = ["--upgrade", "--pack", "pack-a", "--target", str(ws), "--offline"]
    else:
        argv = ["--upgrade", "--pack", "pack-a", "--global", "--offline"]
    assert _run(monkeypatch, tmp_path, home, argv) == 0
    assert _has_server(_cfg(home, ws) or {}), "B still claims the server"


def test_w3_hook_claim_without_added_is_not_a_removal_candidate(tmp_path):
    settings = tmp_path / "settings.json"
    _write(
        settings,
        json.dumps(
            {"hooks": {"UserPromptSubmit": [{"hooks": [{"type": "command", "command": "bash user.sh"}]}]}}
        ),
    )
    entry = {"config_claims": {"hooks": ["UserPromptSubmit|bash user.sh"]}}
    assert inst._remove_owned_hooks(settings, entry) == 0
    assert json.loads(settings.read_text(encoding="utf-8"))["hooks"]["UserPromptSubmit"]

