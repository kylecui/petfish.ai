"""S3 — D50 one config-mutation layer, B3/B8/B9/B10/B13 at the CLI boundary.

All installation/uninstallation goes through ``main()`` so the tests pin the
behaviour a user actually sees. The legacy migration is exercised as a unit
because it has no dedicated CLI flag (it runs implicitly before every install).
"""

from __future__ import annotations

import json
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
    *,
    name: str = "cfg-pack",
    version: str = "1.0.0",
    example: dict | None = None,
    hooks: bool = False,
) -> tuple[Path, dict]:
    pack = tmp_path / "pack"
    oc = pack / ".opencode"
    _write(oc / "skills" / "alpha" / "SKILL.md", f"# alpha {version}\n")
    manifest = {
        "name": name,
        "version": version,
        "description": "config-layer test pack",
        "skills": ["alpha"],
        "commands": [],
        "agents": [],
        "plugins": [],
    }
    if example is not None:
        _write(pack / "opencode.example.json", json.dumps(example) + "\n")
    if hooks:
        _write(pack / ".claude" / "hooks" / "gw.sh", "#!/bin/sh\necho gw\n")
    _write(pack / "pack-manifest.json", json.dumps(manifest) + "\n")
    return pack, manifest


def _patch_pack(monkeypatch, pack: Path) -> None:
    monkeypatch.setattr(inst, "find_pack_dir_enhanced", lambda *a, **k: pack)
    monkeypatch.setattr(inst, "find_pack_dir", lambda *a, **k: pack)


def _run_cli(monkeypatch, tmp_path: Path, argv: list[str]) -> int:
    """Run ``main()`` with HOME and the market fetch isolated from the machine."""
    home = tmp_path / "pf-home"
    home.mkdir(exist_ok=True)
    monkeypatch.setattr(Path, "home", staticmethod(lambda: home))
    monkeypatch.setattr(inst, "_http_get_json", lambda *a, **k: None)
    monkeypatch.setattr(sys, "argv", ["install.py", *argv])
    return inst.main()


def _install_argv(name: str, target: Path, *extra: str) -> list[str]:
    return ["--pack", name, "--target", str(target), *extra, "--offline"]


def _uninstall_argv(name: str, target: Path, *extra: str) -> list[str]:
    return [
        "--pack", name, "--target", str(target), *extra, "--uninstall", "--offline",
    ]


def _install(monkeypatch, tmp_path, pack, target, *extra) -> int:
    _patch_pack(monkeypatch, pack)
    return _run_cli(monkeypatch, tmp_path, _install_argv("cfg-pack", target, *extra))


def _uninstall(monkeypatch, tmp_path, pack, target, *extra) -> int:
    _patch_pack(monkeypatch, pack)
    return _run_cli(
        monkeypatch, tmp_path, _uninstall_argv("cfg-pack", target, *extra)
    )


def _read(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# 1. A pre-existing user list is never extended and survives uninstall
# ---------------------------------------------------------------------------


def test_user_list_is_not_extended_and_survives_uninstall(tmp_path, monkeypatch):
    example = {
        "mcp": {"srv": {"type": "local", "command": ["x"]}},
        "permission": {"edit": {"allow": ["petfish-tool"]}},
    }
    pack, _ = _build_pack(tmp_path, example=example)
    target = _ws(tmp_path)
    cfg = target / "opencode.json"
    _write(
        cfg,
        json.dumps({"permission": {"edit": {"allow": ["user-tool"]}}}) + "\n",
    )

    assert _install(monkeypatch, tmp_path, pack, target) == 0
    assert _read(cfg)["permission"]["edit"]["allow"] == ["user-tool"]

    assert _uninstall(monkeypatch, tmp_path, pack, target) == 0
    assert _read(cfg)["permission"]["edit"]["allow"] == ["user-tool"]


# ---------------------------------------------------------------------------
# 2. An installer-added list leaf is only removed while unchanged
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("mutation", ["prepend", "reorder", "delete", "replace"])
def test_added_list_leaf_kept_and_warned_when_user_edits(
    tmp_path, monkeypatch, capsys, mutation
):
    example = {
        "mcp": {"srv": {"type": "local", "command": ["x"]}},
        "permission": {"skill": {"deny": ["petfish-a", "petfish-b"]}},
    }
    pack, _ = _build_pack(tmp_path, example=example)
    target = _ws(tmp_path)
    cfg = target / "opencode.json"
    _write(cfg, json.dumps({"permission": {"skill": {"allow": ["user-own"]}}}) + "\n")

    assert _install(monkeypatch, tmp_path, pack, target) == 0
    data = _read(cfg)
    assert data["permission"]["skill"]["deny"] == ["petfish-a", "petfish-b"]

    deny = data["permission"]["skill"]["deny"]
    if mutation == "prepend":
        data["permission"]["skill"]["deny"] = ["user-new"] + deny
    elif mutation == "reorder":
        data["permission"]["skill"]["deny"] = list(reversed(deny))
    elif mutation == "delete":
        del data["permission"]["skill"]["deny"]
    elif mutation == "replace":
        data["permission"]["skill"]["deny"] = ["changed"]
    _write(cfg, json.dumps(data) + "\n")
    expected = json.loads(json.dumps(data))

    capsys.readouterr()
    assert _uninstall(monkeypatch, tmp_path, pack, target) == 0
    err = capsys.readouterr().err

    assert "/permission/skill/deny" in err, err
    after = _read(cfg)
    if mutation == "delete":
        assert "deny" not in after["permission"]["skill"]
    else:
        assert (
            after["permission"]["skill"]["deny"]
            == expected["permission"]["skill"]["deny"]
        )


# ---------------------------------------------------------------------------
# 3. Installer-added scalar and dict leaves: removed unchanged, kept changed
# ---------------------------------------------------------------------------


def test_added_scalar_and_dict_leaves_removed_when_unchanged(tmp_path, monkeypatch):
    example = {
        "mcp": {"srv": {"type": "local", "command": ["x"]}},
        "theme": "petfish-dark",
        "telemetry": {"enabled": True, "level": "info"},
    }
    pack, _ = _build_pack(tmp_path, example=example)
    target = _ws(tmp_path)
    cfg = target / "opencode.json"
    _write(cfg, "{}\n")

    assert _install(monkeypatch, tmp_path, pack, target) == 0
    data = _read(cfg)
    assert data["theme"] == "petfish-dark"
    assert data["telemetry"] == {"enabled": True, "level": "info"}

    assert _uninstall(monkeypatch, tmp_path, pack, target) == 0
    assert _read(cfg) == {}


def test_added_scalar_and_dict_leaves_kept_when_changed(tmp_path, monkeypatch, capsys):
    example = {
        "mcp": {"srv": {"type": "local", "command": ["x"]}},
        "theme": "petfish-dark",
        "telemetry": {"enabled": True, "level": "info"},
    }
    pack, _ = _build_pack(tmp_path, example=example)
    target = _ws(tmp_path)
    cfg = target / "opencode.json"
    _write(cfg, "{}\n")

    assert _install(monkeypatch, tmp_path, pack, target) == 0
    data = _read(cfg)
    data["theme"] = "user-theme"
    data["telemetry"]["enabled"] = False
    _write(cfg, json.dumps(data) + "\n")

    capsys.readouterr()
    assert _uninstall(monkeypatch, tmp_path, pack, target) == 0
    err = capsys.readouterr().err

    after = _read(cfg)
    assert after["theme"] == "user-theme"
    assert after["telemetry"] == {"enabled": False, "level": "info"}
    assert "/theme" in err
    assert "/telemetry" in err


# ---------------------------------------------------------------------------
# 4. Claude hook provenance (B13)
# ---------------------------------------------------------------------------


def test_preexisting_empty_hooks_object_survives_uninstall(tmp_path, monkeypatch):
    pack, _ = _build_pack(tmp_path, hooks=True)
    target = _ws(tmp_path)
    settings = target / ".claude" / "settings.json"
    _write(settings, '{"hooks": {}}\n')

    assert _install(monkeypatch, tmp_path, pack, target, "--platform", "claude") == 0
    data = _read(settings)
    assert data["hooks"], "hooks should have been merged"

    assert _uninstall(monkeypatch, tmp_path, pack, target, "--platform", "claude") == 0
    assert settings.is_file(), "a pre-existing settings file must never be deleted"
    assert _read(settings) == {"hooks": {}}


def test_user_modified_settings_file_survives_uninstall(tmp_path, monkeypatch):
    pack, _ = _build_pack(tmp_path, hooks=True)
    target = _ws(tmp_path)
    settings = target / ".claude" / "settings.json"
    user_group = {"hooks": [{"type": "command", "command": "bash user.sh"}]}
    _write(
        settings,
        json.dumps(
            {
                "model": "keep-me",
                "hooks": {"UserPromptSubmit": [user_group]},
            }
        )
        + "\n",
    )

    assert _install(monkeypatch, tmp_path, pack, target, "--platform", "claude") == 0

    assert _uninstall(monkeypatch, tmp_path, pack, target, "--platform", "claude") == 0
    assert settings.is_file()
    data = _read(settings)
    assert data["model"] == "keep-me"
    commands = [
        hook.get("command")
        for group in data.get("hooks", {}).get("UserPromptSubmit", [])
        for hook in group.get("hooks", [])
        if isinstance(hook, dict)
    ]
    assert "bash user.sh" in commands
    assert "bash .claude/hooks/fish-trail-gateway.sh" not in commands


# ---------------------------------------------------------------------------
# 5. --force takeover is owned for the next ordinary --upgrade (B8)
# ---------------------------------------------------------------------------


def test_force_takeover_refreshed_on_upgrade_then_removed_on_uninstall(
    tmp_path, monkeypatch, capsys
):
    example = {"mcp": {"srv": {"type": "local", "command": ["OLD"]}}}
    pack, manifest = _build_pack(tmp_path, example=example)
    target = _ws(tmp_path)
    cfg = target / "opencode.json"
    _write(cfg, json.dumps({"mcp": {"srv": {"type": "local", "command": ["USER"]}}}) + "\n")

    assert _install(monkeypatch, tmp_path, pack, target, "--force") == 0
    reg = _read(target / ".opencode" / "installed-packs.json")
    assert "srv" in reg["packs"]["cfg-pack"]["mcp_servers_overwritten"]

    # New source ships a different server definition; an ordinary upgrade must
    # refresh the server it took over under --force.
    _write(
        pack / "opencode.example.json",
        json.dumps({"mcp": {"srv": {"type": "local", "command": ["NEW"]}}}) + "\n",
    )
    manifest["version"] = "2.0.0"
    _write(pack / "pack-manifest.json", json.dumps(manifest) + "\n")
    _patch_pack(monkeypatch, pack)
    code = _run_cli(
        monkeypatch, tmp_path,
        ["--upgrade", "--pack", "cfg-pack", "--target", str(target), "--offline"],
    )
    assert code == 0
    assert _read(cfg)["mcp"]["srv"]["command"] == ["NEW"]

    capsys.readouterr()
    assert _uninstall(monkeypatch, tmp_path, pack, target) == 0
    assert "previous definition is in the backup" in capsys.readouterr().err
    assert "srv" not in _read(cfg).get("mcp", {})


# ---------------------------------------------------------------------------
# 6. Example-only plugin registration survives an explicit --upgrade (B9)
# ---------------------------------------------------------------------------


def test_example_only_plugin_survives_explicit_upgrade(tmp_path, monkeypatch):
    plugin = ".opencode/plugin/extra.ts"
    example = {"plugin": [[plugin, {"enabled": True}]]}
    pack, manifest = _build_pack(tmp_path, example=example)
    target = _ws(tmp_path)
    _write(target / ".opencode" / "plugin" / "extra.ts", "// extra\n")

    assert _install(monkeypatch, tmp_path, pack, target) == 0
    cfg = target / "opencode.json"
    reg_path = target / ".opencode" / "installed-packs.json"
    assert any(
        isinstance(e, list) and e and e[0] == plugin
        for e in _read(cfg)["plugin"]
    )
    assert plugin in json.dumps(_read(reg_path)["packs"]["cfg-pack"]["plugins_added"])

    manifest["version"] = "2.0.0"
    _write(pack / "pack-manifest.json", json.dumps(manifest) + "\n")
    _patch_pack(monkeypatch, pack)
    code = _run_cli(
        monkeypatch, tmp_path,
        ["--upgrade", "--pack", "cfg-pack", "--target", str(target), "--offline"],
    )
    assert code == 0
    assert any(
        isinstance(e, list) and e and e[0] == plugin
        for e in _read(cfg)["plugin"]
    ), "example-only plugin registration was dropped by --upgrade"


# ---------------------------------------------------------------------------
# 7. Legacy v0.9 migration (B10)
# ---------------------------------------------------------------------------


def _migration_layout(tmp_path: Path) -> tuple[Path, Path]:
    target = tmp_path / "ws"
    oc = target / ".opencode"
    for sub in ("skills", "agents-rules"):
        (oc / sub).mkdir(parents=True)
    (oc / "opencode.json").write_text(
        json.dumps(
            {
                "mcp": {
                    "context-state": {
                        "command": ["python", "context-router/server.py"],
                    }
                },
                "note": "context-router is mentioned in prose and must stay",
            }
        )
        + "\n",
        encoding="utf-8",
    )
    (oc / "installed-packs.json").write_text(
        json.dumps(
            {
                "packs": {
                    "context-router-skill": {"skills": ["old-skill"]},
                    "fish-trail": {"skills": ["new-skill"]},
                    "companion": {},
                }
            }
        )
        + "\n",
        encoding="utf-8",
    )
    return target, oc


def test_migration_preserves_prose_replaces_pattern_and_backs_up(
    tmp_path, monkeypatch, capsys
):
    home = tmp_path / "pf-home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", staticmethod(lambda: home))
    target, oc = _migration_layout(tmp_path)

    inst.migrate_legacy_v0_9(
        target, ".opencode/skills", ".opencode/opencode.json", ".opencode/agents-rules"
    )

    data = json.loads((oc / "opencode.json").read_text(encoding="utf-8"))
    assert data["note"] == "context-router is mentioned in prose and must stay"
    assert data["mcp"]["context-state"]["command"] == ["python", "fish-trail/server.py"]
    backups = list(oc.glob("opencode.json.*.bak"))
    assert len(backups) == 1, "migration must back up the config before rewriting it"

    reg = json.loads((oc / "installed-packs.json").read_text(encoding="utf-8"))
    packs = reg["packs"]
    assert "petfish-companion-skill" in packs
    assert set(packs["fish-trail"]["skills"]) == {"new-skill", "old-skill"}
    err = capsys.readouterr().err
    assert "context-router-skill" in err, "the skipped key rename must be warned about"


def test_migration_reports_non_object_config_and_leaves_it(tmp_path, monkeypatch, capsys):
    home = tmp_path / "pf-home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", staticmethod(lambda: home))
    target = tmp_path / "ws"
    oc = target / ".opencode"
    oc.mkdir(parents=True)
    (oc / "opencode.json").write_text("[1, 2, 3]\n", encoding="utf-8")

    inst.migrate_legacy_v0_9(
        target, ".opencode/skills", ".opencode/opencode.json", ".opencode/agents-rules"
    )

    assert (oc / "opencode.json").read_text(encoding="utf-8") == "[1, 2, 3]\n"
    assert "opencode.json" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# 8. No code path prints a config value (credentials)
# ---------------------------------------------------------------------------


def test_install_and_uninstall_never_print_config_values(tmp_path, monkeypatch, capsys):
    sentinel = "S3SENTINEL_SECRET_7f1c9a"
    example = {
        "mcp": {
            "srv": {
                "type": "local",
                "command": ["x"],
                "env": {"TOKEN": sentinel},
            }
        }
    }
    pack, _ = _build_pack(tmp_path, example=example)
    target = _ws(tmp_path)
    cfg = target / "opencode.json"
    _write(
        cfg,
        json.dumps(
            {
                "mcp": {
                    "existing": {
                        "type": "local",
                        "command": ["y"],
                        "env": {"K": sentinel},
                    }
                }
            }
        )
        + "\n",
    )

    assert _install(monkeypatch, tmp_path, pack, target) == 0
    captured = capsys.readouterr()
    assert sentinel not in captured.out
    assert sentinel not in captured.err

    assert _uninstall(monkeypatch, tmp_path, pack, target) == 0
    captured = capsys.readouterr()
    assert sentinel not in captured.out
    assert sentinel not in captured.err
