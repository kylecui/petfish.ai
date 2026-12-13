"""Unit 2a part 1: ``--global`` deploys OpenCode runtime files (agents, plugins,
lib assets, legacy entrypoints) through the plan, but writes no ``opencode.json``.

The home directory is redirected to the pytest temp dir by patching the single
function ``install.py`` uses to resolve it (``install._home_dir``); the current
working directory is redirected to a scratch dir so "nothing under cwd" is real.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import install as inst


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _home_cwd(tmp_path: Path) -> tuple[Path, Path]:
    home = tmp_path / "home"
    cwd = tmp_path / "cwd"
    home.mkdir()
    cwd.mkdir()
    return home, cwd


def _run_cli(monkeypatch, tmp_path, argv: list[str], home: Path, cwd: Path) -> int:
    monkeypatch.setattr(inst, "_home_dir", lambda: home)
    monkeypatch.setattr(Path, "home", staticmethod(lambda: home))
    monkeypatch.setattr(inst, "_http_get_json", lambda *a, **k: None)
    monkeypatch.chdir(cwd)
    monkeypatch.setattr(sys, "argv", ["install.py", *argv])
    return inst.main()


def _install(monkeypatch, tmp_path, home, cwd, *extra) -> int:
    return _run_cli(
        monkeypatch, tmp_path,
        ["--pack", "companion", "--global", *extra, "--offline"], home, cwd,
    )


def _upgrade(monkeypatch, tmp_path, home, cwd, *extra) -> int:
    return _run_cli(
        monkeypatch, tmp_path,
        ["--upgrade", "--pack", "companion", "--global", *extra, "--offline"],
        home, cwd,
    )


def _uninstall(monkeypatch, tmp_path, home, cwd, *extra) -> int:
    return _run_cli(
        monkeypatch, tmp_path,
        ["--pack", "companion", "--global", "--uninstall", *extra, "--offline"],
        home, cwd,
    )


def _global_root(home: Path) -> Path:
    return home / ".config" / "opencode"


def _read_reg(home: Path) -> dict:
    return json.loads((_global_root(home) / "installed-packs.json").read_text(encoding="utf-8"))


def _files(root: Path) -> set[str]:
    return {
        p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()
    }


def _snapshot(root: Path) -> dict[str, tuple[int, str, int]]:
    snap: dict[str, tuple[int, str, int]] = {}
    for path in sorted(root.rglob("*")):
        if path.is_file():
            data = path.read_bytes()
            snap[path.relative_to(root).as_posix()] = (
                len(data), hashlib.sha256(data).hexdigest(), path.stat().st_mtime_ns,
            )
    return snap


def _companion_manifest() -> dict:
    pack = inst.find_pack_dir("petfish-companion-skill")
    assert pack is not None
    return inst.load_manifest(pack) or {}


# ---------------------------------------------------------------------------
# 1. Install deploys runtime files globally; nothing under cwd; no config
# ---------------------------------------------------------------------------


def test_global_install_deploys_runtime_and_no_config(tmp_path, monkeypatch):
    home, cwd = _home_cwd(tmp_path)
    assert _install(monkeypatch, tmp_path, home, cwd) == 0

    root = _global_root(home)
    manifest = _companion_manifest()
    for agent in manifest.get("agents") or []:
        assert (root / "agents" / f"{agent}.md").is_file(), agent
    for plugin in ("companion-gateway.ts", "governance.ts", "epistemic.ts",
                   "system-prompt-rules.ts"):
        assert (root / "plugin" / plugin).is_file(), plugin
    assert (root / "plugin" / "lib" / "charter.ts").is_file()
    assert (root / "skills" / "fish-brain" / "SKILL.md").is_file()
    assert (root / "commands" / "petfish.md").is_file()
    assert not (cwd / "opencode.json").exists()

    entry = _read_reg(home)["packs"]["petfish-companion-skill"]
    for rel in (
        "agents/atlas.md", "plugin/companion-gateway.ts",
        "plugin/system-prompt-rules.ts", "plugin/lib/charter.ts",
        "skills/fish-brain/SKILL.md", "commands/petfish.md",
    ):
        assert rel in entry["files"], rel
    owned = set(entry["files"])
    actual = _files(root)
    assert actual - owned <= {"installed-packs.json", "skill-index.json", "opencode.json"}

    assert list(cwd.rglob("*")) == [], "global install wrote under the cwd"


# ---------------------------------------------------------------------------
# 2. Global uninstall removes exactly those files and leaves the scope root
# ---------------------------------------------------------------------------


def test_global_uninstall_removes_files_and_leaves_root(tmp_path, monkeypatch):
    home, cwd = _home_cwd(tmp_path)
    assert _install(monkeypatch, tmp_path, home, cwd) == 0
    root = _global_root(home)
    created = _files(root) - {"installed-packs.json", "skill-index.json"}
    assert created

    assert _uninstall(monkeypatch, tmp_path, home, cwd) == 0
    for rel in created:
        assert not (root / rel).exists(), rel
    assert root.is_dir(), "the global scope root must be left in place"

    assert _uninstall(monkeypatch, tmp_path, home, cwd) == 0  # second run is clean


# ---------------------------------------------------------------------------
# 3. Upgrade: refresh owned, skip unowned agent, fail on unowned REQUIRED lib
# ---------------------------------------------------------------------------


def test_global_upgrade_refreshes_owned_agent(tmp_path, monkeypatch):
    home, cwd = _home_cwd(tmp_path)
    assert _install(monkeypatch, tmp_path, home, cwd) == 0
    root = _global_root(home)
    dest = root / "agents" / "atlas.md"
    dest.write_text("LOCAL EDIT\n", encoding="utf-8")

    assert _upgrade(monkeypatch, tmp_path, home, cwd) == 0
    src = inst.find_pack_dir("petfish-companion-skill") / ".opencode" / "agents" / "atlas.md"
    assert dest.read_bytes() == src.read_bytes()


def test_global_upgrade_skips_unowned_agent(tmp_path, monkeypatch, capsys):
    home, cwd = _home_cwd(tmp_path)
    root = _global_root(home)
    user = root / "agents" / "oracle.md"
    user.parent.mkdir(parents=True, exist_ok=True)
    user.write_text("USER AGENT\n", encoding="utf-8")

    assert _install(monkeypatch, tmp_path, home, cwd) == 0
    entry = _read_reg(home)["packs"]["petfish-companion-skill"]
    assert "agents/oracle.md" not in entry["files"]

    capsys.readouterr()
    assert _upgrade(monkeypatch, tmp_path, home, cwd) == 0
    assert user.read_text(encoding="utf-8") == "USER AGENT\n"
    entry = _read_reg(home)["packs"]["petfish-companion-skill"]
    assert "agents/oracle.md" not in entry["files"]
    assert "use --force" in capsys.readouterr().err


def test_global_unowned_required_lib_blocks_zero_writes(tmp_path, monkeypatch):
    home, cwd = _home_cwd(tmp_path)
    root = _global_root(home)
    lib = root / "plugin" / "lib" / "charter.ts"
    lib.parent.mkdir(parents=True, exist_ok=True)
    lib.write_text("USER LIB\n", encoding="utf-8")

    code = _install(monkeypatch, tmp_path, home, cwd)

    assert code != 0
    assert lib.read_text(encoding="utf-8") == "USER LIB\n"
    assert not (root / "agents" / "atlas.md").exists(), "zero writes before the block"


# ---------------------------------------------------------------------------
# 4. Second global upgrade is a filesystem no-op
# ---------------------------------------------------------------------------


def test_second_global_upgrade_changes_no_file(tmp_path, monkeypatch):
    home, cwd = _home_cwd(tmp_path)
    assert _install(monkeypatch, tmp_path, home, cwd) == 0
    root = _global_root(home)

    assert _upgrade(monkeypatch, tmp_path, home, cwd) == 0
    first = _snapshot(root)
    assert _upgrade(monkeypatch, tmp_path, home, cwd) == 0
    second = _snapshot(root)

    assert first == second, {
        "changed": sorted(set(first) ^ set(second))
        or [p for p in first if first[p] != second.get(p)]
    }


# ---------------------------------------------------------------------------
# 5. Pre-existing unowned agent survives install, upgrades and uninstall
# ---------------------------------------------------------------------------


def test_preexisting_agent_survives_everything(tmp_path, monkeypatch):
    home, cwd = _home_cwd(tmp_path)
    root = _global_root(home)
    user = root / "agents" / "sisyphus.md"
    user.parent.mkdir(parents=True, exist_ok=True)
    user.write_text("user version", encoding="utf-8")

    assert _install(monkeypatch, tmp_path, home, cwd) == 0
    assert _upgrade(monkeypatch, tmp_path, home, cwd) == 0
    assert _upgrade(monkeypatch, tmp_path, home, cwd) == 0
    assert user.read_text(encoding="utf-8") == "user version"
    entry = _read_reg(home)["packs"]["petfish-companion-skill"]
    assert "agents/sisyphus.md" not in entry["files"]

    assert _uninstall(monkeypatch, tmp_path, home, cwd) == 0
    assert user.read_text(encoding="utf-8") == "user version"


# ---------------------------------------------------------------------------
# 6. The global skill index lives under the global root, never in cwd
# ---------------------------------------------------------------------------


def test_global_skill_index_under_global_root(tmp_path, monkeypatch):
    home, cwd = _home_cwd(tmp_path)
    assert _install(monkeypatch, tmp_path, home, cwd) == 0
    root = _global_root(home)

    assert (root / "skill-index.json").is_file()
    assert not (cwd / ".opencode" / "skill-index.json").exists()
    assert list(cwd.rglob("*")) == []


# ---------------------------------------------------------------------------
# 7. --pack all --global: the plan pre-flight has no blocker
# ---------------------------------------------------------------------------


def test_all_packs_global_preflight_has_no_blocker(tmp_path, monkeypatch):
    home, cwd = _home_cwd(tmp_path)
    monkeypatch.setattr(inst, "_home_dir", lambda: home)
    monkeypatch.setattr(inst, "fetch_url_with_mirrors", lambda *a, **k: None)
    platforms_data = inst.load_platforms()
    plat_dirs = inst.get_platform_dirs("opencode", platforms_data, True, cwd)
    reg_path = inst.find_registry_path(cwd, plat_dirs)
    registry = {"packs": {}, "version": "2.0"}
    args = SimpleNamespace(
        global_install=True, offline=True, force=False, upgrade=False,
        github_token=None,
    )
    pack_names = inst.resolve_pack_names("all")
    assert pack_names

    findings = inst._preflight_selected_packs(
        pack_names, args, cwd, "opencode", plat_dirs, registry,
        platforms_data, None,
    )
    blocked = {name: found for name, found in findings.items() if found}
    assert blocked == {}, blocked


# ===========================================================================
# Unit 2a part 2 / Unit 2b — config registration, legacy nested copies,
# global MCP, --default-agent
# ===========================================================================


def _write(path: Path, data: str = "x\n") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data, encoding="utf-8")


def _fake_uv(home: Path) -> Path:
    bindir = home / ".local" / "bin"
    bindir.mkdir(parents=True, exist_ok=True)
    (bindir / "uv.exe").write_text("fake uv\n", encoding="utf-8")
    (bindir / "uv").write_text("fake uv\n", encoding="utf-8")
    return bindir / ("uv.exe" if os.name == "nt" else "uv")


def _global_cfg(home: Path) -> Path:
    return _global_root(home) / "opencode.json"


def _build_pack(
    tmp_path: Path,
    name: str = "synth-pack",
    *,
    plugins: list | None = None,
    agents: list | None = None,
    mcp: list | None = None,
    example: dict | None = None,
    skill: bool = False,
) -> tuple[Path, dict]:
    pack = tmp_path / "packs" / name
    oc = pack / ".opencode"
    manifest = {
        "name": name, "version": "1.0.0", "description": "synth",
        "skills": [], "commands": [], "agents": [], "plugins": [],
    }
    if skill:
        _write(oc / "skills" / "alpha" / "SKILL.md", "# alpha\n")
        manifest["skills"] = ["alpha"]
    for agent in agents or []:
        _write(oc / "agents" / f"{agent}.md", f"# {agent}\n")
        manifest["agents"].append(agent)
    for entry in plugins or []:
        source = entry if isinstance(entry, str) else (
            entry.get("source") or entry.get("target")
        )
        _write(pack / source, f"// {Path(source).name}\n")
        manifest["plugins"].append(entry)
    for server in mcp or []:
        _write(oc / "mcp" / server / "server.py", f"# {server}\n")
    if example is not None:
        _write(pack / "opencode.example.json", json.dumps(example) + "\n")
    _write(pack / "pack-manifest.json", json.dumps(manifest) + "\n")
    return pack, manifest


def _patch_pack(monkeypatch, pack: Path) -> None:
    monkeypatch.setattr(inst, "find_pack_dir_enhanced", lambda *a, **k: pack)
    monkeypatch.setattr(inst, "find_pack_dir", lambda *a, **k: pack)


def _argv_install(name, home, *extra, target=None, cwd) -> list[str]:
    args = ["--pack", name]
    if target is None:
        args += ["--global"]
    else:
        args += ["--target", str(target)]
    return args + list(extra) + ["--offline"]


def _cfg_data(home: Path) -> dict:
    return json.loads(_global_cfg(home).read_text(encoding="utf-8"))


def _plugin_target(item) -> str:
    return item[0] if isinstance(item, list) and item else item


# --- A1: workspace registers legacy entries with options -------------------


def test_workspace_registers_legacy_plugin_entries(tmp_path, monkeypatch):
    home, cwd = _home_cwd(tmp_path)
    ws = tmp_path / "ws"
    ws.mkdir()
    assert _run_cli(
        monkeypatch, tmp_path,
        ["--pack", "companion", "--target", str(ws), "--offline"], home, cwd,
    ) == 0
    cfg = ws / "opencode.json"
    data = json.loads(cfg.read_text(encoding="utf-8"))
    plugins = data["plugin"]

    def entry(target):
        hits = [e for e in plugins if _plugin_target(e) == target]
        assert len(hits) == 1, (target, hits)
        return hits[0]

    assert entry(".opencode/plugin/system-prompt-rules.ts")[1] == {"mode": "all"}
    assert entry(".opencode/plugin/companion-gateway.ts")[1] == {"enabled": True}
    assert entry(".opencode/plugin/governance.ts")[1] == {"enabled": True}
    assert entry(".opencode/plugin/epistemic.ts")[1] == {
        "enabled": False, "enforce": False,
    }

    assert _run_cli(
        monkeypatch, tmp_path,
        ["--upgrade", "--pack", "companion", "--target", str(ws), "--offline"],
        home, cwd,
    ) == 0
    after = json.loads(cfg.read_text(encoding="utf-8"))["plugin"]
    for target in (
        ".opencode/plugin/system-prompt-rules.ts",
        ".opencode/plugin/companion-gateway.ts",
        ".opencode/plugin/governance.ts",
        ".opencode/plugin/epistemic.ts",
    ):
        assert len([e for e in after if _plugin_target(e) == target]) == 1

    assert _run_cli(
        monkeypatch, tmp_path,
        ["--pack", "companion", "--target", str(ws), "--uninstall", "--offline"],
        home, cwd,
    ) == 0
    if cfg.exists():
        remaining = json.loads(cfg.read_text(encoding="utf-8")).get("plugin", [])
        assert not any(
            _plugin_target(e).startswith(".opencode/plugin/") for e in remaining
        )


# --- A2: global registration form -----------------------------------------


def test_global_no_option_plugin_writes_no_plugin_key(tmp_path, monkeypatch):
    home, cwd = _home_cwd(tmp_path)
    _fake_uv(home)
    pack, _ = _build_pack(
        tmp_path, "plain-pack", plugins=[".opencode/plugin/plain.ts"]
    )
    _patch_pack(monkeypatch, pack)
    assert _run_cli(
        monkeypatch, tmp_path, _argv_install("plain-pack", home, cwd=cwd), home, cwd,
    ) == 0
    cfg = _global_cfg(home)
    assert not cfg.exists() or "plugin" not in json.loads(cfg.read_text(encoding="utf-8"))


def test_global_option_plugin_tuple_and_idempotent_uninstall(tmp_path, monkeypatch):
    home, cwd = _home_cwd(tmp_path)
    _fake_uv(home)
    entry = {
        "source": ".opencode/plugin/opt.ts",
        "target": ".opencode/plugin/opt.ts",
        "options": {"x": 1},
    }
    pack, _ = _build_pack(tmp_path, "opt-pack", plugins=[entry])
    _patch_pack(monkeypatch, pack)
    assert _run_cli(
        monkeypatch, tmp_path, _argv_install("opt-pack", home, cwd=cwd), home, cwd,
    ) == 0
    cfg = _global_cfg(home)
    assert _cfg_data(home)["plugin"] == [["./plugin/opt.ts", {"x": 1}]]

    assert _run_cli(
        monkeypatch, tmp_path,
        ["--upgrade", "--pack", "opt-pack", "--global", "--offline"], home, cwd,
    ) == 0
    snap_a = _snapshot(_global_root(home))
    assert _run_cli(
        monkeypatch, tmp_path,
        ["--upgrade", "--pack", "opt-pack", "--global", "--offline"], home, cwd,
    ) == 0
    assert _snapshot(_global_root(home)) == snap_a

    assert _run_cli(
        monkeypatch, tmp_path,
        ["--pack", "opt-pack", "--global", "--uninstall", "--offline"], home, cwd,
    ) == 0
    assert not cfg.exists()


# --- A3: pre-existing config; invalid JSON blocks -------------------------


def test_global_appends_to_user_plugins_with_backup(tmp_path, monkeypatch):
    home, cwd = _home_cwd(tmp_path)
    _fake_uv(home)
    user = [["npm-plugin", {"a": 1}], ["./user.ts", {"b": 2}]]
    _write(_global_cfg(home), json.dumps({"plugin": user}) + "\n")
    assert _run_cli(
        monkeypatch, tmp_path, _argv_install("companion", home, cwd=cwd), home, cwd,
    ) == 0
    plugins = _cfg_data(home)["plugin"]
    assert plugins[: len(user)] == user
    assert any(_plugin_target(e) == "./plugin/companion-gateway.ts" for e in plugins)
    assert list(_global_root(home).glob("opencode.json.*.bak"))


def test_global_invalid_config_blocks_zero_writes(tmp_path, monkeypatch):
    home, cwd = _home_cwd(tmp_path)
    _fake_uv(home)
    cfg = _global_cfg(home)
    _write(cfg, "{ not valid json")
    code = _run_cli(
        monkeypatch, tmp_path, _argv_install("companion", home, cwd=cwd), home, cwd,
    )
    assert code != 0
    assert cfg.read_text(encoding="utf-8") == "{ not valid json"
    assert not (_global_root(home) / "agents" / "atlas.md").exists()


# --- B1: legacy nested copies ---------------------------------------------


def test_legacy_nested_copy_warns_then_force_moves(tmp_path, monkeypatch, capsys):
    home, cwd = _home_cwd(tmp_path)
    _fake_uv(home)
    root = _global_root(home)
    nested = root / ".opencode" / "plugin" / "system-prompt-rules.ts"
    _write(nested, "NESTED COPY\n")
    _write(
        _global_cfg(home),
        json.dumps(
            {"plugin": [["./.opencode/plugin/system-prompt-rules.ts", {"mode": "all"}]]}
        ) + "\n",
    )

    capsys.readouterr()
    assert _run_cli(
        monkeypatch, tmp_path, _argv_install("companion", home, cwd=cwd), home, cwd,
    ) == 0
    err = capsys.readouterr().err
    assert "system-prompt-rules.ts" in err
    assert "load" in err.lower()
    assert nested.read_text(encoding="utf-8") == "NESTED COPY\n"

    assert _run_cli(
        monkeypatch, tmp_path,
        ["--upgrade", "--pack", "companion", "--global", "--force", "--offline"],
        home, cwd,
    ) == 0
    backups = list(root.glob("petfish-legacy-backup-*"))
    assert backups, "the nested copy must be moved to a backup dir"
    moved = backups[0] / "system-prompt-rules.ts"
    assert moved.read_text(encoding="utf-8") == "NESTED COPY\n"
    assert not nested.exists()
    targets = [_plugin_target(e) for e in _cfg_data(home)["plugin"]]
    assert "./.opencode/plugin/system-prompt-rules.ts" not in targets
    entry = _read_reg(home)["packs"]["petfish-companion-skill"]
    moved_records = entry.get("legacy_nested_moved")
    assert moved_records
    record = moved_records[-1]
    assert record["from"] == ".opencode/plugin/system-prompt-rules.ts"
    assert "petfish-legacy-backup-" in record["to"]
    assert record["tuple"] == ["./.opencode/plugin/system-prompt-rules.ts", {"mode": "all"}]


# --- C1: global MCP absolute paths; uv required ---------------------------


def test_global_mcp_uses_absolute_uv_and_script(tmp_path, monkeypatch):
    home, cwd = _home_cwd(tmp_path)
    uv = _fake_uv(home)
    assert _run_cli(
        monkeypatch, tmp_path, _argv_install("companion", home, cwd=cwd), home, cwd,
    ) == 0
    root = _global_root(home)
    data = _cfg_data(home)
    for server in ("skill-registry", "usage-cost", "skill-vault"):
        script = root / "mcp" / server / "server.py"
        assert script.is_file(), server
        command = data["mcp"][server]["command"]
        assert command[0] == str(uv), command
        assert command[3] == script.as_posix(), command


def test_global_mcp_without_uv_blocks(tmp_path, monkeypatch, capsys):
    home, cwd = _home_cwd(tmp_path)
    monkeypatch.setattr(inst.shutil, "which", lambda *a, **k: None)
    code = _run_cli(
        monkeypatch, tmp_path, _argv_install("companion", home, cwd=cwd), home, cwd,
    )
    assert code != 0
    err = capsys.readouterr().err
    assert "uv not found; install uv or run the bootstrap script" in err
    assert not (_global_root(home) / "agents" / "atlas.md").exists()


# --- C2: user server survives; owned updated / removed --------------------


def test_global_user_server_survives_install_upgrade_uninstall(tmp_path, monkeypatch):
    home, cwd = _home_cwd(tmp_path)
    uv = _fake_uv(home)
    user_server = {"type": "local", "command": ["echo"]}
    _write(_global_cfg(home), json.dumps({"mcp": {"user": user_server}}) + "\n")
    assert _run_cli(
        monkeypatch, tmp_path, _argv_install("companion", home, cwd=cwd), home, cwd,
    ) == 0
    data = _cfg_data(home)
    assert data["mcp"]["user"] == user_server
    owned = set(data["mcp"]) - {"user"}
    assert owned == {"skill-registry", "usage-cost", "skill-vault"}

    data["mcp"]["skill-registry"] = {"type": "local", "command": ["MODIFIED"]}
    _write(_global_cfg(home), json.dumps(data) + "\n")
    assert _run_cli(
        monkeypatch, tmp_path,
        ["--upgrade", "--pack", "companion", "--global", "--offline"], home, cwd,
    ) == 0
    data = _cfg_data(home)
    assert data["mcp"]["skill-registry"]["command"][0] == str(uv)

    assert _run_cli(
        monkeypatch, tmp_path,
        ["--pack", "companion", "--global", "--uninstall", "--offline"], home, cwd,
    ) == 0
    data = _cfg_data(home)
    assert data.get("mcp", {}).get("user") == user_server
    assert not (_global_root(home) / "mcp" / "skill-registry").exists()


# --- D1: --default-agent ---------------------------------------------------


def test_default_agent_global_absent_removed(tmp_path, monkeypatch):
    home, cwd = _home_cwd(tmp_path)
    _fake_uv(home)
    assert _run_cli(
        monkeypatch, tmp_path,
        _argv_install("companion", home, "--default-agent", "sisyphus", cwd=cwd),
        home, cwd,
    ) == 0
    assert _cfg_data(home)["default_agent"] == "sisyphus"
    assert _run_cli(
        monkeypatch, tmp_path,
        ["--pack", "companion", "--global", "--uninstall", "--offline"], home, cwd,
    ) == 0
    cfg = _global_cfg(home)
    assert not cfg.exists() or "default_agent" not in json.loads(cfg.read_text(encoding="utf-8"))


def test_default_agent_restores_previous_value(tmp_path, monkeypatch):
    home, cwd = _home_cwd(tmp_path)
    _fake_uv(home)
    _write(_global_cfg(home), json.dumps({"default_agent": "build"}) + "\n")
    assert _run_cli(
        monkeypatch, tmp_path,
        _argv_install("companion", home, "--default-agent", "sisyphus", cwd=cwd),
        home, cwd,
    ) == 0
    assert _cfg_data(home)["default_agent"] == "sisyphus"
    assert _run_cli(
        monkeypatch, tmp_path,
        ["--pack", "companion", "--global", "--uninstall", "--offline"], home, cwd,
    ) == 0
    assert _cfg_data(home)["default_agent"] == "build"


def test_default_agent_unknown_is_argparse_error(tmp_path, monkeypatch):
    home, cwd = _home_cwd(tmp_path)
    _fake_uv(home)
    monkeypatch.setattr(inst, "_home_dir", lambda: home)
    monkeypatch.setattr(Path, "home", staticmethod(lambda: home))
    monkeypatch.setattr(inst, "_http_get_json", lambda *a, **k: None)
    monkeypatch.chdir(cwd)
    monkeypatch.setattr(sys, "argv", [
        "install.py", "--pack", "companion", "--global",
        "--default-agent", "no-such-agent", "--offline",
    ])
    with pytest.raises(SystemExit) as excinfo:
        inst.main()
    assert excinfo.value.code == 2


def test_default_agent_workspace(tmp_path, monkeypatch):
    home, cwd = _home_cwd(tmp_path)
    ws = tmp_path / "ws"
    ws.mkdir()
    assert _run_cli(
        monkeypatch, tmp_path,
        ["--pack", "companion", "--target", str(ws),
         "--default-agent", "sisyphus", "--offline"],
        home, cwd,
    ) == 0
    cfg = ws / "opencode.json"
    assert json.loads(cfg.read_text(encoding="utf-8"))["default_agent"] == "sisyphus"
    assert _run_cli(
        monkeypatch, tmp_path,
        ["--pack", "companion", "--target", str(ws), "--uninstall", "--offline"],
        home, cwd,
    ) == 0
    assert not cfg.exists() or "default_agent" not in json.loads(cfg.read_text(encoding="utf-8"))


# --- E1: end to end --------------------------------------------------------


def test_end_to_end_global(tmp_path, monkeypatch):
    home, cwd = _home_cwd(tmp_path)
    _fake_uv(home)
    root = _global_root(home)
    assert _run_cli(
        monkeypatch, tmp_path,
        _argv_install("companion", home, "--default-agent", "sisyphus", cwd=cwd),
        home, cwd,
    ) == 0
    assert _run_cli(
        monkeypatch, tmp_path,
        ["--upgrade", "--pack", "companion", "--global", "--offline"], home, cwd,
    ) == 0
    snap_a = _snapshot(root)
    assert _run_cli(
        monkeypatch, tmp_path,
        ["--upgrade", "--pack", "companion", "--global", "--offline"], home, cwd,
    ) == 0
    assert _snapshot(root) == snap_a

    assert _run_cli(
        monkeypatch, tmp_path,
        ["--pack", "companion", "--global", "--uninstall", "--offline"], home, cwd,
    ) == 0
    assert root.is_dir()
    assert not _global_cfg(home).exists()
    for sub in ("agents", "plugin", "mcp", "skills", "commands"):
        leftover = [p for p in (root / sub).rglob("*") if p.is_file()] if (root / sub).is_dir() else []
        assert leftover == [], (sub, leftover)
    assert list(cwd.rglob("*")) == []


# ===========================================================================
# Round 4 — G1..G8, S-a
# ===========================================================================


BAD_PLUGIN_VALUES = ["text", 5, {"k": 1}, None]
BAD_MCP_VALUES = ["text", 5, [1], None]


@pytest.mark.parametrize("bad", BAD_PLUGIN_VALUES)
def test_g1_global_plugin_value_not_coerced(tmp_path, monkeypatch, bad):
    home, cwd = _home_cwd(tmp_path)
    _fake_uv(home)
    entry = {
        "source": ".opencode/plugin/opt.ts",
        "target": ".opencode/plugin/opt.ts",
        "options": {"x": 1},
    }
    pack, _ = _build_pack(tmp_path, "opt-pack", plugins=[entry])
    _patch_pack(monkeypatch, pack)
    cfg = _global_cfg(home)
    original = json.dumps({"plugin": bad}) + "\n"
    _write(cfg, original)

    assert _run_cli(
        monkeypatch, tmp_path, _argv_install("opt-pack", home, cwd=cwd), home, cwd,
    ) != 0
    assert cfg.read_text(encoding="utf-8") == original
    assert not (_global_root(home) / "plugin" / "opt.ts").exists()
    assert "plugin" in json.loads(cfg.read_text(encoding="utf-8"))


@pytest.mark.parametrize("bad", BAD_PLUGIN_VALUES)
def test_g1_workspace_plugin_value_not_coerced(tmp_path, monkeypatch, bad):
    home, cwd = _home_cwd(tmp_path)
    entry = {
        "source": ".opencode/plugin/opt.ts",
        "target": ".opencode/plugin/opt.ts",
        "options": {"x": 1},
    }
    pack, _ = _build_pack(tmp_path, "opt-pack", plugins=[entry])
    _patch_pack(monkeypatch, pack)
    ws = tmp_path / "ws"
    ws.mkdir()
    cfg = ws / "opencode.json"
    original = json.dumps({"plugin": bad}) + "\n"
    _write(cfg, original)

    assert _run_cli(
        monkeypatch, tmp_path, _argv_install("opt-pack", home, target=ws, cwd=cwd),
        home, cwd,
    ) != 0
    assert cfg.read_text(encoding="utf-8") == original
    assert not (ws / ".opencode" / "plugin" / "opt.ts").exists()


@pytest.mark.parametrize("bad", BAD_MCP_VALUES)
def test_g1_global_mcp_value_not_coerced(tmp_path, monkeypatch, bad):
    home, cwd = _home_cwd(tmp_path)
    _fake_uv(home)
    cfg = _global_cfg(home)
    original = json.dumps({"mcp": bad}) + "\n"
    _write(cfg, original)

    assert _run_cli(
        monkeypatch, tmp_path, _argv_install("companion", home, cwd=cwd), home, cwd,
    ) != 0
    assert cfg.read_text(encoding="utf-8") == original
    assert not (_global_root(home) / "agents" / "atlas.md").exists()


@pytest.mark.parametrize("bad", BAD_MCP_VALUES)
def test_g1_workspace_mcp_value_not_coerced(tmp_path, monkeypatch, bad):
    home, cwd = _home_cwd(tmp_path)
    ws = tmp_path / "ws"
    ws.mkdir()
    cfg = ws / "opencode.json"
    original = json.dumps({"mcp": bad}) + "\n"
    _write(cfg, original)

    assert _run_cli(
        monkeypatch, tmp_path, _argv_install("companion", home, target=ws, cwd=cwd),
        home, cwd,
    ) != 0
    assert cfg.read_text(encoding="utf-8") == original
    assert not (ws / ".opencode" / "agents").exists()


# --- G2: stale tuple removal on global upgrade ----------------------------


def test_g2_global_upgrade_removes_stale_tuple(tmp_path, monkeypatch):
    home, cwd = _home_cwd(tmp_path)
    _fake_uv(home)
    entry = {
        "source": ".opencode/plugin/opt.ts",
        "target": ".opencode/plugin/opt.ts",
        "options": {"x": 1},
    }
    pack, manifest = _build_pack(tmp_path, "opt-pack", plugins=[entry])
    _patch_pack(monkeypatch, pack)
    assert _run_cli(
        monkeypatch, tmp_path, _argv_install("opt-pack", home, cwd=cwd), home, cwd,
    ) == 0
    assert any(_plugin_target(e) == "./plugin/opt.ts" for e in _cfg_data(home)["plugin"])

    manifest["plugins"] = []
    manifest["version"] = "2.0.0"
    _write(pack / "pack-manifest.json", json.dumps(manifest) + "\n")
    (pack / ".opencode" / "plugin" / "opt.ts").unlink()

    assert _run_cli(
        monkeypatch, tmp_path,
        ["--upgrade", "--pack", "opt-pack", "--global", "--offline"], home, cwd,
    ) == 0
    plugins = _cfg_data(home).get("plugin", [])
    assert not any(_plugin_target(e) == "./plugin/opt.ts" for e in plugins)
    entry_data = _read_reg(home)["packs"]["opt-pack"]
    assert entry_data.get("plugins_added") == []
    assert "plugin/opt.ts" not in entry_data.get("files", [])


# --- G3: path rewriting ----------------------------------------------------


def test_g3_global_mcp_path_classification(tmp_path, monkeypatch, capsys):
    scope_root = tmp_path / "config"
    _write(scope_root / "mcp" / "srv" / "server.py", "# srv\n")
    _write(scope_root / "mcp" / "server.py", "# top\n")
    uv = tmp_path / "uv.exe"
    _write(uv, "fake\n")
    definition = {
        "command": ["uv", "run", "python", "server.py", "--with", "pytest", "-m", "foo", "missing.py"],
        "args": ["./server.py", "mcp/server.py", ".\\mcp\\server.py", "--flag", "foo"],
        "cwd": ".opencode/mcp/srv",
        "env": {"SCRIPT": ".opencode/mcp/srv/server.py", "PLAIN": "run"},
    }
    out = inst._global_mcp_definitions({"srv": definition}, scope_root, uv)["srv"]
    command = out["command"]
    assert command[0] == str(uv)
    assert command[3] == (scope_root / "mcp" / "srv" / "server.py").as_posix()
    assert command[4:7] == ["--with", "pytest", "-m"]
    assert command[7] == "foo"
    assert command[8] == "missing.py"
    args = out["args"]
    assert args[0] == (scope_root / "mcp" / "srv" / "server.py").as_posix()
    assert args[1] == (scope_root / "mcp" / "server.py").as_posix()
    assert args[2] == (scope_root / "mcp" / "server.py").as_posix()
    assert args[3:] == ["--flag", "foo"]
    assert out["cwd"] == (scope_root / "mcp" / "srv").as_posix()
    assert out["env"]["SCRIPT"] == (scope_root / "mcp" / "srv" / "server.py").as_posix()
    assert out["env"]["PLAIN"] == "run"
    assert "missing.py" in capsys.readouterr().err


# --- G7: split-init index + global registry plugins -----------------------


def test_g7_split_init_index_goes_global_only(tmp_path, monkeypatch):
    home, cwd = _home_cwd(tmp_path)
    _fake_uv(home)
    pack, _ = _build_pack(
        tmp_path, "project-initializer-skill", skill=True, plugins=[]
    )
    _patch_pack(monkeypatch, pack)
    monkeypatch.setattr(inst, "_home_dir", lambda: home)
    monkeypatch.setattr(Path, "home", staticmethod(lambda: home))
    monkeypatch.setattr(inst, "_http_get_json", lambda *a, **k: None)
    monkeypatch.chdir(cwd)
    monkeypatch.setattr(sys, "argv", [
        "install.py", "--pack", "project-initializer-skill", "--offline",
    ])

    assert inst.main() == 0
    assert (_global_root(home) / "skill-index.json").is_file()
    assert not (cwd / ".opencode").exists()
    assert list(cwd.rglob("*")) == []


def test_g7_global_registry_lists_plugins(tmp_path, monkeypatch):
    home, cwd = _home_cwd(tmp_path)
    _fake_uv(home)
    assert _run_cli(
        monkeypatch, tmp_path, _argv_install("companion", home, cwd=cwd), home, cwd,
    ) == 0
    entry = _read_reg(home)["packs"]["petfish-companion-skill"]
    assert entry.get("plugins")
    assert ".opencode/plugin/companion-gateway.ts" in entry["plugins"]


# --- G8: default_agent ownership across packs -----------------------------


@pytest.mark.parametrize("initial, expected", [(None, None), ("general", "general")])
def test_g8_default_agent_shared_across_packs(tmp_path, monkeypatch, initial, expected):
    home, cwd = _home_cwd(tmp_path)
    pack_a, _ = _build_pack(tmp_path, "pack-a", skill=True)
    pack_b, _ = _build_pack(tmp_path, "pack-b", skill=True)
    cfg = _global_cfg(home)
    if initial is not None:
        _write(cfg, json.dumps({"default_agent": initial}) + "\n")

    _patch_pack(monkeypatch, pack_a)
    assert _run_cli(
        monkeypatch, tmp_path,
        _argv_install("pack-a", home, "--default-agent", "plan", cwd=cwd), home, cwd,
    ) == 0
    _patch_pack(monkeypatch, pack_b)
    assert _run_cli(
        monkeypatch, tmp_path,
        _argv_install("pack-b", home, "--default-agent", "plan", cwd=cwd), home, cwd,
    ) == 0
    entries = _read_reg(home)["packs"]
    assert entries["pack-a"]["default_agent_set"] == "plan"
    assert entries["pack-b"]["default_agent_previous"] == entries["pack-a"]["default_agent_previous"]

    _patch_pack(monkeypatch, pack_a)
    assert _run_cli(
        monkeypatch, tmp_path,
        ["--pack", "pack-a", "--global", "--uninstall", "--offline"], home, cwd,
    ) == 0
    assert _cfg_data(home).get("default_agent") == "plan"

    _patch_pack(monkeypatch, pack_b)
    assert _run_cli(
        monkeypatch, tmp_path,
        ["--pack", "pack-b", "--global", "--uninstall", "--offline"], home, cwd,
    ) == 0
    if expected is None:
        assert not cfg.exists() or "default_agent" not in _cfg_data(home)
    else:
        assert _cfg_data(home)["default_agent"] == expected


# --- S-a: $schema-only config counts as empty -----------------------------


def test_sa_schema_only_config_removed_after_uninstall(tmp_path, monkeypatch):
    home, cwd = _home_cwd(tmp_path)
    _fake_uv(home)
    entry = {
        "source": ".opencode/plugin/opt.ts",
        "target": ".opencode/plugin/opt.ts",
        "options": {"x": 1},
    }
    pack, _ = _build_pack(tmp_path, "opt-pack", plugins=[entry])
    _patch_pack(monkeypatch, pack)
    assert _run_cli(
        monkeypatch, tmp_path, _argv_install("opt-pack", home, cwd=cwd), home, cwd,
    ) == 0
    cfg = _global_cfg(home)
    data = json.loads(cfg.read_text(encoding="utf-8"))
    data["$schema"] = "https://opencode.ai/config.json"
    _write(cfg, json.dumps(data) + "\n")

    assert _run_cli(
        monkeypatch, tmp_path,
        ["--pack", "opt-pack", "--global", "--uninstall", "--offline"], home, cwd,
    ) == 0
    assert not cfg.exists()


# --- N1: default_agent provenance across packs (round 5) ------------------


def _scope_target(tmp_path: Path, scope: str):
    if scope == "global":
        return None
    ws = tmp_path / "ws"
    ws.mkdir()
    return ws


def _scope_cfg(home: Path, scope_dir):
    return _global_cfg(home) if scope_dir is None else scope_dir / "opencode.json"


def _scope_install(
    monkeypatch, tmp_path, home, cwd, name, pack, scope_dir, agent, *extra
):
    _patch_pack(monkeypatch, pack)
    if scope_dir is None:
        argv = _argv_install(name, home, "--default-agent", agent, *extra, cwd=cwd)
    else:
        argv = _argv_install(
            name, home, "--default-agent", agent, *extra, target=scope_dir, cwd=cwd
        )
    return _run_cli(monkeypatch, tmp_path, argv, home, cwd)


def _scope_uninstall(monkeypatch, tmp_path, home, cwd, name, pack, scope_dir):
    _patch_pack(monkeypatch, pack)
    if scope_dir is None:
        argv = ["--pack", name, "--global", "--uninstall", "--offline"]
    else:
        argv = ["--pack", name, "--target", str(scope_dir), "--uninstall", "--offline"]
    return _run_cli(monkeypatch, tmp_path, argv, home, cwd)


def _read_cfg(cfg: Path) -> dict:
    return json.loads(cfg.read_text(encoding="utf-8")) if cfg.exists() else {}


@pytest.mark.parametrize("scope", ["global", "workspace"])
@pytest.mark.parametrize("order", ["ab", "ba"])
@pytest.mark.parametrize("initial", [None, "general"])
def test_n1_different_agents_both_orders(tmp_path, monkeypatch, scope, order, initial):
    home, cwd = _home_cwd(tmp_path)
    _fake_uv(home)
    scope_dir = _scope_target(tmp_path, scope)
    cfg = _scope_cfg(home, scope_dir)
    if initial is not None:
        _write(cfg, json.dumps({"default_agent": initial}) + "\n")
    pack_a, _ = _build_pack(tmp_path, "pack-a", skill=True)
    pack_b, _ = _build_pack(tmp_path, "pack-b", skill=True)

    assert _scope_install(
        monkeypatch, tmp_path, home, cwd, "pack-a", pack_a, scope_dir, "plan"
    ) == 0
    assert _scope_install(
        monkeypatch, tmp_path, home, cwd, "pack-b", pack_b, scope_dir, "general"
    ) == 0
    assert _read_cfg(cfg).get("default_agent") == "general"

    first = ("pack-a", pack_a) if order == "ab" else ("pack-b", pack_b)
    second = ("pack-b", pack_b) if order == "ab" else ("pack-a", pack_a)
    assert _scope_uninstall(
        monkeypatch, tmp_path, home, cwd, first[0], first[1], scope_dir
    ) == 0
    expected_mid = "general" if order == "ab" else "plan"
    assert _read_cfg(cfg).get("default_agent") == expected_mid

    assert _scope_uninstall(
        monkeypatch, tmp_path, home, cwd, second[0], second[1], scope_dir
    ) == 0
    data = _read_cfg(cfg)
    if initial is None:
        assert "default_agent" not in data
    else:
        assert data.get("default_agent") == initial


@pytest.mark.parametrize("scope", ["global", "workspace"])
def test_n1_user_edit_between_installs_is_never_overridden(tmp_path, monkeypatch, scope):
    home, cwd = _home_cwd(tmp_path)
    _fake_uv(home)
    scope_dir = _scope_target(tmp_path, scope)
    cfg = _scope_cfg(home, scope_dir)
    pack_a, _ = _build_pack(tmp_path, "pack-a", skill=True)
    pack_b, _ = _build_pack(tmp_path, "pack-b", skill=True)
    assert _scope_install(
        monkeypatch, tmp_path, home, cwd, "pack-a", pack_a, scope_dir, "plan"
    ) == 0
    assert _scope_install(
        monkeypatch, tmp_path, home, cwd, "pack-b", pack_b, scope_dir, "general"
    ) == 0
    data = _read_cfg(cfg)
    data["default_agent"] = "custom"
    _write(cfg, json.dumps(data) + "\n")

    assert _scope_uninstall(
        monkeypatch, tmp_path, home, cwd, "pack-a", pack_a, scope_dir
    ) == 0
    assert _read_cfg(cfg).get("default_agent") == "custom"
    assert _scope_uninstall(
        monkeypatch, tmp_path, home, cwd, "pack-b", pack_b, scope_dir
    ) == 0
    assert _read_cfg(cfg).get("default_agent") == "custom"


@pytest.mark.parametrize("scope", ["global", "workspace"])
def test_n1_force_reinstall_keeps_original(tmp_path, monkeypatch, scope):
    home, cwd = _home_cwd(tmp_path)
    _fake_uv(home)
    scope_dir = _scope_target(tmp_path, scope)
    cfg = _scope_cfg(home, scope_dir)
    pack_a, _ = _build_pack(tmp_path, "pack-a", skill=True)
    assert _scope_install(
        monkeypatch, tmp_path, home, cwd, "pack-a", pack_a, scope_dir, "plan"
    ) == 0
    assert _scope_install(
        monkeypatch, tmp_path, home, cwd, "pack-a", pack_a, scope_dir, "plan", "--force"
    ) == 0
    assert _scope_uninstall(
        monkeypatch, tmp_path, home, cwd, "pack-a", pack_a, scope_dir
    ) == 0
    assert "default_agent" not in _read_cfg(cfg)

# --- X2: merges and non-string claims (round 6) ---------------------------


def _registry_path(home: Path, scope_dir) -> Path:
    if scope_dir is None:
        return _global_root(home) / "installed-packs.json"
    return scope_dir / ".opencode" / "installed-packs.json"


@pytest.mark.parametrize("scope", ["global", "workspace"])
def test_x2_alias_merge_then_uninstall_restores_absence(tmp_path, monkeypatch, scope):
    home, cwd = _home_cwd(tmp_path)
    _fake_uv(home)
    scope_dir = _scope_target(tmp_path, scope)
    cfg = _scope_cfg(home, scope_dir)
    if scope_dir is None:
        argv = _argv_install("companion", home, "--default-agent", "general", cwd=cwd)
    else:
        argv = _argv_install(
            "companion", home, "--default-agent", "general",
            target=scope_dir, cwd=cwd,
        )
    assert _run_cli(monkeypatch, tmp_path, argv, home, cwd) == 0
    assert _read_cfg(cfg).get("default_agent") == "general"

    reg_path = _registry_path(home, scope_dir)
    registry = json.loads(reg_path.read_text(encoding="utf-8"))
    canonical = registry["packs"]["petfish-companion-skill"]
    registry["packs"]["companion"] = {
        "installed_at": "2000-01-01T00:00:00+00:00",
        "default_agent_set": "plan",
        "default_agent_previous": inst._DEFAULT_AGENT_ABSENT,
    }
    canonical["installed_at"] = "2020-01-01T00:00:00+00:00"
    canonical["default_agent_set"] = "general"
    canonical["default_agent_previous"] = "plan"
    _write(reg_path, json.dumps(registry) + "\n")

    if scope_dir is None:
        argv = ["--pack", "companion", "--global", "--uninstall", "--offline"]
    else:
        argv = [
            "--pack", "companion", "--target", str(scope_dir),
            "--uninstall", "--offline",
        ]
    assert _run_cli(monkeypatch, tmp_path, argv, home, cwd) == 0
    data = _read_cfg(cfg)
    assert "default_agent" not in data


@pytest.mark.parametrize("scope", ["global", "workspace"])
def test_x2_boolean_claim_never_writes_true(tmp_path, monkeypatch, scope):
    home, cwd = _home_cwd(tmp_path)
    _fake_uv(home)
    scope_dir = _scope_target(tmp_path, scope)
    cfg = _scope_cfg(home, scope_dir)
    pack_a, _ = _build_pack(tmp_path, "pack-a", skill=True)
    pack_b, _ = _build_pack(tmp_path, "pack-b", skill=True)
    assert _scope_install(
        monkeypatch, tmp_path, home, cwd, "pack-a", pack_a, scope_dir, "plan"
    ) == 0
    assert _scope_install(
        monkeypatch, tmp_path, home, cwd, "pack-b", pack_b, scope_dir, "general"
    ) == 0

    reg_path = _registry_path(home, scope_dir)
    registry = json.loads(reg_path.read_text(encoding="utf-8"))
    registry["packs"]["pack-a"]["default_agent_set"] = True
    _write(reg_path, json.dumps(registry) + "\n")

    # B is uninstalled while the legacy boolean claimant remains: no replay of
    # "True" is allowed.
    assert _scope_uninstall(
        monkeypatch, tmp_path, home, cwd, "pack-b", pack_b, scope_dir
    ) == 0
    data = _read_cfg(cfg)
    assert data.get("default_agent") != "True"
    assert "True" not in json.dumps(data)

    assert _scope_uninstall(
        monkeypatch, tmp_path, home, cwd, "pack-a", pack_a, scope_dir
    ) == 0
    data = _read_cfg(cfg)
    assert data.get("default_agent") != "True"
    assert "True" not in json.dumps(data)


# ===========================================================================
# Regression — the hardcoded platform fallback must equal platforms.json and
# must still deploy agents when install.py runs without platforms.json beside
# it (one-command install / ``uv run https://.../install.py``).
# ===========================================================================


def test_hardcoded_platforms_equal_platforms_json():
    repo_root = Path(__file__).resolve().parents[1]
    file_data = json.loads((repo_root / "platforms.json").read_text(encoding="utf-8"))
    assert inst.HARDCODED_PLATFORMS["platforms"] == file_data["platforms"]


def test_global_install_without_platforms_json_deploys_agents(tmp_path, monkeypatch):
    home, cwd = _home_cwd(tmp_path)
    _fake_uv(home)

    pack = inst.find_pack_dir("petfish-companion-skill")
    assert pack is not None

    # One-command install: install.py alone in a temp dir with no platforms.json
    # beside it, so load_platforms() returns HARDCODED_PLATFORMS. A real temp
    # SCRIPT_ROOT would also hide packs/ from --offline, so emulate just the
    # no-platforms.json branch the code takes in that temporary directory.
    fake_root = tmp_path / "script_root"
    fake_root.mkdir()
    assert not (fake_root / "platforms.json").exists()
    monkeypatch.setattr(inst, "load_platforms", lambda: inst.HARDCODED_PLATFORMS)
    _patch_pack(monkeypatch, pack)

    assert _install(monkeypatch, tmp_path, home, cwd) == 0

    root = _global_root(home)
    manifest = inst.load_manifest(pack) or {}
    agents = [
        a.get("name") if isinstance(a, dict) else a
        for a in manifest.get("agents") or []
    ]
    assert agents, "companion pack must declare agents"
    for agent in agents:
        assert (root / "agents" / f"{agent}.md").is_file(), agent

