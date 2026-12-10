"""Explicit ``--upgrade`` mode (Unit 1c).

Contract: ``.sisyphus/plans/installer-global-upgrade.md`` section "``--upgrade``"
plus decisions D22-D30.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import install as inst


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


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


def _build_pack(
    tmp_path: Path,
    version: str = "1.0.0",
    *,
    skills: tuple[str, ...] = ("alpha",),
    commands: tuple[str, ...] = ("cmd1",),
    plugins: tuple[str, ...] = ("gw.ts",),
    mcp: bool = True,
    lib: bool = True,
):
    pack = tmp_path / "pack"
    oc = pack / ".opencode"
    for skill in skills:
        _write(oc / "skills" / skill / "SKILL.md", f"# {skill} {version}\n")
    for command in commands:
        _write(oc / "commands" / f"{command}.md", f"# {command} {version}\n")
    _write(oc / "agents" / "atlas.md", f"# atlas {version}\n")
    manifest = {
        "name": "upgrade-test-pack",
        "version": version,
        "description": "upgrade test pack",
        "skills": list(skills),
        "commands": list(commands),
        "agents": ["atlas"],
        "plugins": [],
    }
    for plugin in plugins:
        _write(oc / "plugin" / plugin, f"// {plugin} {version}\n")
        manifest["plugins"].append(f".opencode/plugin/{plugin}")
    if lib:
        _write(oc / "plugin" / "lib" / "charter.ts", f"export const C = '{version}'\n")
    if mcp:
        _write(oc / "mcp" / "srv" / "server.py", f"# srv {version}\n")
    example = {"mcp": {"srv": {"type": "local", "command": ["x"]}}} if mcp else {"mcp": {}}
    _write(pack / "opencode.example.json", json.dumps(example) + "\n")
    _write(pack / "pack-manifest.json", json.dumps(manifest) + "\n")
    return pack, manifest


def _patch_pack(monkeypatch, pack: Path) -> None:
    monkeypatch.setattr(inst, "find_pack_dir_enhanced", lambda *a, **k: pack)
    monkeypatch.setattr(inst, "find_pack_dir", lambda *a, **k: pack)


def _normal_install(monkeypatch, pack, target, plat):
    _patch_pack(monkeypatch, pack)
    registry = {"packs": {}, "version": "2.0"}
    reg_path = target / ".opencode" / "installed-packs.json"
    ok = inst.install_single_pack(
        "upgrade-test-pack",
        target,
        plat,
        False,
        reg_path,
        registry,
        plat_name="opencode",
        platforms_data=None,
    )
    if ok:
        inst.save_registry(reg_path, registry)
    return ok, registry


def _upgrade(monkeypatch, pack, target, plat, registry, force=False):
    _patch_pack(monkeypatch, pack)
    reg_path = target / ".opencode" / "installed-packs.json"
    ok = inst.install_single_pack(
        "upgrade-test-pack",
        target,
        plat,
        force,
        reg_path,
        registry,
        plat_name="opencode",
        platforms_data=None,
        upgrade=True,
        explicit_upgrade=True,
    )
    if ok:
        inst.save_registry(reg_path, registry)
    return ok


def _upgrade_line(err: str) -> str:
    lines = [ln for ln in err.splitlines() if "upgrade upgrade-test-pack:" in ln]
    assert len(lines) == 1, err
    return lines[0]


def _run_main(monkeypatch, argv: list[str]) -> int:
    monkeypatch.setattr(sys, "argv", ["install.py", *argv])
    return inst.main()


# ---------------------------------------------------------------------------
# D22-D24 — CLI
# ---------------------------------------------------------------------------


class TestUpgradeCli:
    def test_flag_is_parsed(self):
        args = inst.build_parser().parse_args(["--upgrade"])
        assert args.upgrade is True

    def test_missing_named_pack_errors_before_touching(
        self, tmp_path, monkeypatch, capsys
    ):
        target, _plat = _ws(tmp_path)
        sentinel = target / "sentinel.txt"
        _write(sentinel, "keep\n")
        # No registry entry for the named pack.

        code = _run_main(
            monkeypatch,
            ["--upgrade", "--pack", "companion", "--target", str(target), "--offline"],
        )

        assert code == 1
        err = capsys.readouterr().err
        assert (
            "petfish-companion-skill is not installed in this scope; "
            "run install without --upgrade" in err
        )
        assert sentinel.read_text(encoding="utf-8") == "keep\n"
        assert not (target / ".opencode" / "skills").exists()

    def test_empty_registry_prints_nothing_to_upgrade(
        self, tmp_path, monkeypatch, capsys
    ):
        target, _plat = _ws(tmp_path)
        (target / ".opencode").mkdir()

        code = _run_main(
            monkeypatch, ["--upgrade", "--target", str(target), "--offline"]
        )

        assert code == 0
        assert "Nothing to upgrade" in capsys.readouterr().err

    def test_no_pack_uses_registry_order_and_upgrade_mode(
        self, tmp_path, monkeypatch, capsys
    ):
        target, _plat = _ws(tmp_path)
        reg_dir = target / ".opencode"
        reg_dir.mkdir()
        (reg_dir / "installed-packs.json").write_text(
            json.dumps(
                {
                    "packs": {
                        "pack-a": {"version": "1.0.0"},
                        "pack-b": {"version": "1.0.0"},
                    },
                    "version": "2.0",
                }
            )
            + "\n",
            encoding="utf-8",
        )
        calls: list[tuple[str, dict]] = []

        def _spy(pack_name, *args, **kwargs):
            calls.append((pack_name, kwargs))
            return True

        monkeypatch.setattr(inst, "install_single_pack", _spy)

        code = _run_main(
            monkeypatch, ["--upgrade", "--target", str(target), "--offline"]
        )

        assert code == 0
        assert [c[0] for c in calls] == ["pack-a", "pack-b"]
        assert all(c[1].get("upgrade") is True for c in calls)
        assert all(c[1].get("explicit_upgrade") is True for c in calls)
        assert "Upgraded 2/2 pack(s)" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# D25 / D30 — refresh owned, preserve unowned, idempotent
# ---------------------------------------------------------------------------


class TestUpgradeRefresh:
    def test_refreshes_owned_and_preserves_foreign_file(
        self, tmp_path, monkeypatch, capsys
    ):
        pack, _manifest = _build_pack(tmp_path, version="1.0.0")
        target, plat = _ws(tmp_path)
        ok, registry = _normal_install(monkeypatch, pack, target, plat)
        assert ok is True

        agent = target / ".opencode" / "agents" / "atlas.md"
        agent.write_text("# TAMPERED\n", encoding="utf-8")
        foreign = target / ".opencode" / "plugin" / "lib" / "zz-foreign.ts"
        _write(foreign, "// user file\n")
        capsys.readouterr()

        ok = _upgrade(monkeypatch, pack, target, plat, registry)

        assert ok is True
        assert agent.read_text(encoding="utf-8") == (
            pack / ".opencode" / "agents" / "atlas.md"
        ).read_text(encoding="utf-8")
        assert foreign.read_text(encoding="utf-8") == "// user file\n"
        line = _upgrade_line(capsys.readouterr().err)
        assert "1 refreshed" in line
        assert "0 installed" in line
        assert "0 stale removed" in line
        assert "0 skipped (unowned)" in line

    def test_second_upgrade_is_idempotent(self, tmp_path, monkeypatch, capsys):
        pack, _manifest = _build_pack(tmp_path, version="1.0.0")
        target, plat = _ws(tmp_path)
        _normal_install(monkeypatch, pack, target, plat)
        assert _upgrade(monkeypatch, pack, target, plat, _registry(target)) is True
        capsys.readouterr()

        assert _upgrade(monkeypatch, pack, target, plat, _registry(target)) is True
        line = _upgrade_line(capsys.readouterr().err)
        assert "0 refreshed, 0 installed, 0 stale removed, 0 skipped (unowned)" in line


def _registry(target: Path) -> dict:
    return inst.load_registry(target / ".opencode" / "installed-packs.json")


# ---------------------------------------------------------------------------
# D26 — stale owned files
# ---------------------------------------------------------------------------


class TestStaleRemoval:
    def test_stale_owned_file_is_removed(self, tmp_path, monkeypatch, capsys):
        pack, _manifest = _build_pack(tmp_path, version="1.0.0", skills=("alpha", "beta"))
        target, plat = _ws(tmp_path)
        _normal_install(monkeypatch, pack, target, plat)
        assert (target / ".opencode" / "skills" / "beta" / "SKILL.md").is_file()

        # New source no longer ships beta.
        import shutil

        shutil.rmtree(pack / ".opencode" / "skills" / "beta")
        manifest = json.loads((pack / "pack-manifest.json").read_text(encoding="utf-8"))
        manifest["skills"] = ["alpha"]
        manifest["version"] = "2.0.0"
        _write(pack / "pack-manifest.json", json.dumps(manifest) + "\n")
        capsys.readouterr()

        assert _upgrade(monkeypatch, pack, target, plat, _registry(target)) is True

        assert not (target / ".opencode" / "skills" / "beta").exists()
        assert (target / ".opencode" / "skills" / "alpha" / "SKILL.md").is_file()
        line = _upgrade_line(capsys.readouterr().err)
        assert "1 stale removed" in line

    def test_stale_file_claimed_by_another_pack_is_kept(
        self, tmp_path, monkeypatch, capsys
    ):
        pack, _manifest = _build_pack(tmp_path, version="1.0.0", skills=("alpha", "beta"))
        target, plat = _ws(tmp_path)
        _normal_install(monkeypatch, pack, target, plat)

        registry = _registry(target)
        registry["packs"]["other-pack"] = {
            "files": [".opencode/skills/beta/SKILL.md"]
        }

        import shutil

        shutil.rmtree(pack / ".opencode" / "skills" / "beta")
        manifest = json.loads((pack / "pack-manifest.json").read_text(encoding="utf-8"))
        manifest["skills"] = ["alpha"]
        _write(pack / "pack-manifest.json", json.dumps(manifest) + "\n")
        capsys.readouterr()

        assert _upgrade(monkeypatch, pack, target, plat, registry) is True

        assert (target / ".opencode" / "skills" / "beta" / "SKILL.md").is_file()
        assert "0 stale removed" in _upgrade_line(capsys.readouterr().err)


# ---------------------------------------------------------------------------
# D25 — required unowned asset fails the pack
# ---------------------------------------------------------------------------


class TestUpgradeCollision:
    def test_required_unowned_differing_fails_pack(self, tmp_path, monkeypatch):
        pack, _manifest = _build_pack(tmp_path, version="1.0.0")
        target, plat = _ws(tmp_path)
        _normal_install(monkeypatch, pack, target, plat)
        registry = _registry(target)
        entry = registry["packs"]["upgrade-test-pack"]
        entry["files"] = [f for f in entry["files"] if f != ".opencode/mcp/srv/server.py"]

        dest = target / ".opencode" / "mcp" / "srv" / "server.py"
        dest.write_text("# TAMPER\n", encoding="utf-8")

        assert _upgrade(monkeypatch, pack, target, plat, registry) is False
        assert dest.read_text(encoding="utf-8") == "# TAMPER\n"

    def test_force_overwrites_unowned_nonrequired(self, tmp_path, monkeypatch, capsys):
        pack, _manifest = _build_pack(tmp_path, version="1.0.0")
        target, plat = _ws(tmp_path)
        _normal_install(monkeypatch, pack, target, plat)
        registry = _registry(target)
        entry = registry["packs"]["upgrade-test-pack"]
        # Truly unowned: remove the path from every ownership field (D36 union).
        entry["files"] = [f for f in entry["files"] if f != ".opencode/agents/atlas.md"]
        entry["agent_paths"] = [
            p for p in entry.get("agent_paths", []) if p != ".opencode/agents/atlas.md"
        ]
        agent = target / ".opencode" / "agents" / "atlas.md"
        agent.write_text("# TAMPERED\n", encoding="utf-8")

        assert _upgrade(monkeypatch, pack, target, plat, registry) is True
        assert agent.read_text(encoding="utf-8") == "# TAMPERED\n"
        assert "1 skipped (unowned)" in _upgrade_line(capsys.readouterr().err)

        assert _upgrade(monkeypatch, pack, target, plat, registry, force=True) is True
        assert agent.read_text(encoding="utf-8") == (
            pack / ".opencode" / "agents" / "atlas.md"
        ).read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# D27 — config plugin tuples
# ---------------------------------------------------------------------------


class TestUpgradeConfig:
    def test_plugin_tuple_no_longer_shipped_is_removed(self, tmp_path, monkeypatch):
        pack, _manifest = _build_pack(
            tmp_path, version="1.0.0", plugins=("gw.ts", "old.ts")
        )
        target, plat = _ws(tmp_path)
        _normal_install(monkeypatch, pack, target, plat)

        cfg = target / "opencode.json"
        data = json.loads(cfg.read_text(encoding="utf-8"))
        data["plugin"].append([".opencode/plugin/user.ts", {"enabled": True}])
        _write(cfg, json.dumps(data) + "\n")

        # New source no longer ships old.ts.
        (pack / ".opencode" / "plugin" / "old.ts").unlink()
        manifest = json.loads((pack / "pack-manifest.json").read_text(encoding="utf-8"))
        manifest["plugins"] = [".opencode/plugin/gw.ts"]
        _write(pack / "pack-manifest.json", json.dumps(manifest) + "\n")

        registry = _registry(target)
        assert _upgrade(monkeypatch, pack, target, plat, registry) is True

        data = json.loads(cfg.read_text(encoding="utf-8"))
        targets = [e[0] if isinstance(e, list) else e for e in data["plugin"]]
        assert ".opencode/plugin/old.ts" not in targets
        assert ".opencode/plugin/gw.ts" in targets
        assert ".opencode/plugin/user.ts" in targets
        entry = registry["packs"]["upgrade-test-pack"]
        recorded = [e[0] if isinstance(e, list) else e for e in entry["plugins_added"]]
        assert recorded == [".opencode/plugin/gw.ts"]


# ---------------------------------------------------------------------------
# D28 — older source
# ---------------------------------------------------------------------------


class TestOlderSource:
    def test_older_source_warns_and_proceeds(self, tmp_path, monkeypatch, capsys):
        pack, _manifest = _build_pack(tmp_path, version="1.0.0")
        target, plat = _ws(tmp_path)
        _normal_install(monkeypatch, pack, target, plat)
        registry = _registry(target)
        registry["packs"]["upgrade-test-pack"]["version"] = "2.0.0"
        capsys.readouterr()

        assert _upgrade(monkeypatch, pack, target, plat, registry) is True

        err = capsys.readouterr().err
        assert "source 1.0.0 is older than installed 2.0.0" in err
        assert registry["packs"]["upgrade-test-pack"]["version"] == "1.0.0"


# ---------------------------------------------------------------------------
# D29 — legacy entry gains files
# ---------------------------------------------------------------------------


class TestLegacyEntry:
    def test_legacy_entry_gets_files_after_upgrade(self, tmp_path, monkeypatch):
        pack, _manifest = _build_pack(tmp_path, version="1.0.0")
        target, plat = _ws(tmp_path)
        _normal_install(monkeypatch, pack, target, plat)
        registry = _registry(target)
        entry = registry["packs"]["upgrade-test-pack"]
        entry.pop("files", None)

        assert _upgrade(monkeypatch, pack, target, plat, registry) is True

        entry = registry["packs"]["upgrade-test-pack"]
        assert "files" in entry
        assert ".opencode/skills/alpha/SKILL.md" in entry["files"]


# ---------------------------------------------------------------------------
# Batch R1 — preexisting identical provenance (D37) and legacy ownership (D36)
# ---------------------------------------------------------------------------


class TestR1PreexistingIdentical:
    def test_preexisting_identical_command_survives_uninstall_and_stale_upgrade(
        self, tmp_path, monkeypatch
    ):
        pack, _manifest = _build_pack(tmp_path, version="1.0.0")
        target, plat = _ws(tmp_path)
        # Pre-create the command byte-identical to the source before install.
        source_cmd = pack / ".opencode" / "commands" / "cmd1.md"
        installed_cmd = target / ".opencode" / "commands" / "cmd1.md"
        _write(installed_cmd, source_cmd.read_text(encoding="utf-8"))

        _normal_install(monkeypatch, pack, target, plat)
        registry = _registry(target)
        entry = registry["packs"]["upgrade-test-pack"]
        assert ".opencode/commands/cmd1.md" in entry.get("preexisting_identical", [])

        # Upgrade that stops shipping the command.
        source_cmd.unlink()
        manifest = json.loads((pack / "pack-manifest.json").read_text(encoding="utf-8"))
        manifest["commands"] = []
        _write(pack / "pack-manifest.json", json.dumps(manifest) + "\n")
        assert _upgrade(monkeypatch, pack, target, plat, registry) is True
        assert installed_cmd.is_file(), "preexisting identical file must not be stale-removed"

        # And a full uninstall must keep it.
        inst.uninstall_pack(
            "upgrade-test-pack", target, plat, {}, inst.SCRIPT_ROOT, offline=True
        )
        assert installed_cmd.is_file(), "preexisting identical file must survive uninstall"


class TestR1LegacyOwnership:
    def test_legacy_agent_and_plugin_asset_are_owned_and_migrated(
        self, tmp_path, monkeypatch
    ):
        pack, _manifest = _build_pack(tmp_path, version="1.0.0")
        target, plat = _ws(tmp_path)
        _normal_install(monkeypatch, pack, target, plat)
        registry = _registry(target)
        entry = registry["packs"]["upgrade-test-pack"]

        # Simulate an old-installer entry: no files, only agent_paths/plugin_assets.
        entry["agent_paths"] = [".opencode/agents/atlas.md"]
        entry["plugin_assets"] = [".opencode/plugin/lib/charter.ts"]
        entry.pop("files", None)

        agent = target / ".opencode" / "agents" / "atlas.md"
        agent.write_text("# TAMPERED\n", encoding="utf-8")
        lib_source = pack / ".opencode" / "plugin" / "lib" / "charter.ts"
        lib_installed = target / ".opencode" / "plugin" / "lib" / "charter.ts"
        lib_source.write_text("export const C = 'CHANGED'\n", encoding="utf-8")

        assert _upgrade(monkeypatch, pack, target, plat, registry) is True

        assert agent.read_text(encoding="utf-8") == (
            pack / ".opencode" / "agents" / "atlas.md"
        ).read_text(encoding="utf-8")
        assert lib_installed.read_text(encoding="utf-8") == lib_source.read_text(
            encoding="utf-8"
        )
        entry = registry["packs"]["upgrade-test-pack"]
        assert ".opencode/agents/atlas.md" in entry["files"]
        assert ".opencode/plugin/lib/charter.ts" in entry["files"]


# ---------------------------------------------------------------------------
# Round-8 — legacy-recorded paths must go stale on the FIRST upgrade (D26)
# ---------------------------------------------------------------------------


def _cli_upgrade(monkeypatch, pack, target):
    _patch_pack(monkeypatch, pack)
    return _run_main(
        monkeypatch,
        ["--upgrade", "--pack", "upgrade-test-pack", "--target", str(target), "--offline"],
    )


def _legacy_entry(target, **fields):
    """Rewrite the on-disk entry as an old-installer legacy entry (no ``files``)."""
    reg_path = target / ".opencode" / "installed-packs.json"
    registry = inst.load_registry(reg_path)
    entry = registry["packs"]["upgrade-test-pack"]
    for key in ("files", "agent_paths", "plugins", "plugin_assets"):
        entry.pop(key, None)
    entry.update(fields)
    inst.save_registry(reg_path, registry)
    return registry


def _entry(target):
    return inst.load_registry(
        target / ".opencode" / "installed-packs.json"
    )["packs"]["upgrade-test-pack"]


def _snapshot_dir(root: Path) -> dict:
    import hashlib

    snap: dict = {}
    for path in sorted(root.rglob("*")):
        if path.is_file():
            data = path.read_bytes()
            snap[path.relative_to(root).as_posix()] = (
                len(data),
                hashlib.sha256(data).hexdigest(),
                path.stat().st_mtime_ns,
            )
    return snap


class TestLegacyStaleOnFirstUpgrade:
    def test_legacy_agent_removed_from_manifest_is_stale_on_first_upgrade(
        self, tmp_path, monkeypatch, capsys
    ):
        pack, _manifest = _build_pack(tmp_path, version="1.0.0")
        target, plat = _ws(tmp_path)
        assert _normal_install(monkeypatch, pack, target, plat)[0] is True
        agent = target / ".opencode" / "agents" / "atlas.md"
        assert agent.is_file()
        _legacy_entry(target, agent_paths=[".opencode/agents/atlas.md"])
        # New source no longer ships the agent.
        (pack / ".opencode" / "agents" / "atlas.md").unlink()
        manifest = json.loads((pack / "pack-manifest.json").read_text(encoding="utf-8"))
        manifest["agents"] = []
        _write(pack / "pack-manifest.json", json.dumps(manifest) + "\n")
        capsys.readouterr()

        assert _cli_upgrade(monkeypatch, pack, target) == 0

        err = capsys.readouterr().err
        assert not agent.exists(), "legacy agent must be stale-removed on the FIRST upgrade"
        entry = _entry(target)
        assert ".opencode/agents/atlas.md" not in (entry.get("files") or [])
        assert ".opencode/agents/atlas.md" not in (entry.get("agent_paths") or [])
        assert "1 stale removed" in _upgrade_line(err)

    def test_still_shipped_legacy_agent_is_refreshed_and_recorded(
        self, tmp_path, monkeypatch, capsys
    ):
        pack, _manifest = _build_pack(tmp_path, version="1.0.0")
        target, plat = _ws(tmp_path)
        assert _normal_install(monkeypatch, pack, target, plat)[0] is True
        agent = target / ".opencode" / "agents" / "atlas.md"
        agent.write_text("# TAMPERED\n", encoding="utf-8")
        _legacy_entry(target, agent_paths=[".opencode/agents/atlas.md"])
        capsys.readouterr()

        assert _cli_upgrade(monkeypatch, pack, target) == 0

        err = capsys.readouterr().err
        assert agent.read_text(encoding="utf-8") == (
            pack / ".opencode" / "agents" / "atlas.md"
        ).read_text(encoding="utf-8")
        assert ".opencode/agents/atlas.md" in (_entry(target).get("files") or [])
        assert "0 stale removed" in _upgrade_line(err)

    def test_legacy_plugin_asset_removed_from_source_is_stale_on_first_upgrade(
        self, tmp_path, monkeypatch, capsys
    ):
        pack, _manifest = _build_pack(tmp_path, version="1.0.0")
        target, plat = _ws(tmp_path)
        assert _normal_install(monkeypatch, pack, target, plat)[0] is True
        lib = target / ".opencode" / "plugin" / "lib" / "charter.ts"
        assert lib.is_file()
        _legacy_entry(target, plugin_assets=[".opencode/plugin/lib/charter.ts"])
        (pack / ".opencode" / "plugin" / "lib" / "charter.ts").unlink()
        capsys.readouterr()

        assert _cli_upgrade(monkeypatch, pack, target) == 0

        err = capsys.readouterr().err
        assert not lib.exists()
        entry = _entry(target)
        assert ".opencode/plugin/lib/charter.ts" not in (entry.get("files") or [])
        assert ".opencode/plugin/lib/charter.ts" not in (entry.get("plugin_assets") or [])
        assert "1 stale removed" in _upgrade_line(err)

    def test_legacy_plugin_asset_still_shipped_is_refreshed(
        self, tmp_path, monkeypatch, capsys
    ):
        pack, _manifest = _build_pack(tmp_path, version="1.0.0")
        target, plat = _ws(tmp_path)
        assert _normal_install(monkeypatch, pack, target, plat)[0] is True
        lib = target / ".opencode" / "plugin" / "lib" / "charter.ts"
        src = pack / ".opencode" / "plugin" / "lib" / "charter.ts"
        src.write_text("export const C = 'CHANGED'\n", encoding="utf-8")
        _legacy_entry(target, plugin_assets=[".opencode/plugin/lib/charter.ts"])
        capsys.readouterr()

        assert _cli_upgrade(monkeypatch, pack, target) == 0

        err = capsys.readouterr().err
        assert lib.read_text(encoding="utf-8") == src.read_text(encoding="utf-8")
        assert ".opencode/plugin/lib/charter.ts" in (_entry(target).get("files") or [])
        assert "0 stale removed" in _upgrade_line(err)

    def test_legacy_plugin_entrypoint_removed_from_source_is_stale_on_first_upgrade(
        self, tmp_path, monkeypatch, capsys
    ):
        pack, _manifest = _build_pack(tmp_path, version="1.0.0")
        target, plat = _ws(tmp_path)
        assert _normal_install(monkeypatch, pack, target, plat)[0] is True
        gw = target / ".opencode" / "plugin" / "gw.ts"
        assert gw.is_file()
        _legacy_entry(target, plugins=[".opencode/plugin/gw.ts"])
        (pack / ".opencode" / "plugin" / "gw.ts").unlink()
        manifest = json.loads((pack / "pack-manifest.json").read_text(encoding="utf-8"))
        manifest["plugins"] = []
        _write(pack / "pack-manifest.json", json.dumps(manifest) + "\n")
        capsys.readouterr()

        assert _cli_upgrade(monkeypatch, pack, target) == 0

        err = capsys.readouterr().err
        assert not gw.exists()
        entry = _entry(target)
        assert ".opencode/plugin/gw.ts" not in (entry.get("files") or [])
        assert ".opencode/plugin/gw.ts" not in (entry.get("plugins") or [])
        assert "1 stale removed" in _upgrade_line(err)

    def test_legacy_plugin_entrypoint_still_shipped_is_refreshed(
        self, tmp_path, monkeypatch, capsys
    ):
        pack, _manifest = _build_pack(tmp_path, version="1.0.0")
        target, plat = _ws(tmp_path)
        assert _normal_install(monkeypatch, pack, target, plat)[0] is True
        gw = target / ".opencode" / "plugin" / "gw.ts"
        src = pack / ".opencode" / "plugin" / "gw.ts"
        src.write_text("// CHANGED\n", encoding="utf-8")
        _legacy_entry(target, plugins=[".opencode/plugin/gw.ts"])
        capsys.readouterr()

        assert _cli_upgrade(monkeypatch, pack, target) == 0

        err = capsys.readouterr().err
        assert gw.read_text(encoding="utf-8") == src.read_text(encoding="utf-8")
        assert ".opencode/plugin/gw.ts" in (_entry(target).get("files") or [])
        assert "0 stale removed" in _upgrade_line(err)

    def test_second_upgrade_after_legacy_migration_changes_nothing(
        self, tmp_path, monkeypatch, capsys
    ):
        pack, _manifest = _build_pack(tmp_path, version="1.0.0")
        target, plat = _ws(tmp_path)
        assert _normal_install(monkeypatch, pack, target, plat)[0] is True
        (target / ".opencode" / "agents" / "atlas.md").write_text(
            "# TAMPERED\n", encoding="utf-8"
        )
        _legacy_entry(target, agent_paths=[".opencode/agents/atlas.md"])

        assert _cli_upgrade(monkeypatch, pack, target) == 0
        snap1 = _snapshot_dir(target)
        capsys.readouterr()

        assert _cli_upgrade(monkeypatch, pack, target) == 0
        snap2 = _snapshot_dir(target)

        assert snap1 == snap2, "a second unchanged upgrade must not touch any file"
        assert (
            "0 refreshed, 0 installed, 0 stale removed, 0 skipped (unowned)"
            in _upgrade_line(capsys.readouterr().err)
        )

    def test_shared_legacy_path_claimed_by_another_pack_is_kept(
        self, tmp_path, monkeypatch, capsys
    ):
        pack, _manifest = _build_pack(tmp_path, version="1.0.0")
        target, plat = _ws(tmp_path)
        assert _normal_install(monkeypatch, pack, target, plat)[0] is True
        lib = target / ".opencode" / "plugin" / "lib" / "charter.ts"
        _legacy_entry(target, plugin_assets=[".opencode/plugin/lib/charter.ts"])
        reg_path = target / ".opencode" / "installed-packs.json"
        registry = inst.load_registry(reg_path)
        registry["packs"]["other-pack"] = {
            "plugin_assets": [".opencode/plugin/lib/charter.ts"]
        }
        inst.save_registry(reg_path, registry)
        (pack / ".opencode" / "plugin" / "lib" / "charter.ts").unlink()
        capsys.readouterr()

        assert _cli_upgrade(monkeypatch, pack, target) == 0

        err = capsys.readouterr().err
        assert lib.is_file(), "a path claimed by another pack must be kept"
        assert "0 stale removed" in _upgrade_line(err)


def _add_other_pack(registry, **fields):
    registry.setdefault("packs", {})["other-pack"] = dict(fields)


def _install_extra_owned(tmp_path, monkeypatch, rel):
    pack, _manifest = _build_pack(tmp_path, version="1.0.0")
    target, plat = _ws(tmp_path)
    ok, registry = _normal_install(monkeypatch, pack, target, plat)
    assert ok is True
    _write(target / rel, "SHARED\n")
    registry["packs"]["upgrade-test-pack"]["files"].append(rel)
    return pack, target, plat, registry, rel


def _legacy_no_files(registry, **fields):
    entry = registry["packs"]["upgrade-test-pack"]
    entry.pop("files", None)
    for key in ("agent_paths", "plugins", "plugin_assets"):
        entry.pop(key, None)
    entry.update(fields)
    return entry


class TestSharedClaimsAndFilteredUpgrade:
    def test_filtered_upgrade_keeps_unselected_skills(self, tmp_path, monkeypatch, capsys):
        pack, _manifest = _build_pack(tmp_path, version="1.0.0", skills=("alpha", "beta"))
        target, plat = _ws(tmp_path)
        ok, registry = _normal_install(monkeypatch, pack, target, plat)
        assert ok is True
        beta = target / ".opencode" / "skills" / "beta" / "SKILL.md"
        before = beta.read_bytes()
        capsys.readouterr()

        _patch_pack(monkeypatch, pack)
        code = _run_main(
            monkeypatch,
            ["--upgrade", "--pack", "upgrade-test-pack", "--target", str(target),
             "--skill", "alpha", "--offline"],
        )
        assert code == 0
        err = capsys.readouterr().err
        assert beta.read_bytes() == before, "an unselected skill must be untouched"
        assert ".opencode/skills/beta/SKILL.md" in (_entry(target).get("files") or [])
        assert "stale removal skipped because a skill filter is active" in err

        # A later UNFILTERED upgrade that genuinely drops beta must remove it.
        import shutil

        shutil.rmtree(pack / ".opencode" / "skills" / "beta")
        manifest = json.loads((pack / "pack-manifest.json").read_text(encoding="utf-8"))
        manifest["skills"] = ["alpha"]
        manifest["version"] = "1.0.1"
        _write(pack / "pack-manifest.json", json.dumps(manifest) + "\n")
        capsys.readouterr()
        code = _run_main(
            monkeypatch,
            ["--upgrade", "--pack", "upgrade-test-pack", "--target", str(target), "--offline"],
        )
        assert code == 0
        assert not beta.exists(), "a genuinely dropped file is removed by an unfiltered upgrade"

    def test_stale_dir_form_claim_keeps_file(self, tmp_path, monkeypatch):
        rel = ".opencode/agents/shared/AGENT.md"
        pack, target, plat, registry, rel = _install_extra_owned(tmp_path, monkeypatch, rel)
        _add_other_pack(registry, agent_paths=[".opencode/agents/shared"])
        assert _upgrade(monkeypatch, pack, target, plat, registry) is True
        assert (target / rel).is_file(), "a directory-form claim protects descendants"

    def test_stale_unrelated_sibling_removes_file(self, tmp_path, monkeypatch):
        rel = ".opencode/agents/shared/AGENT.md"
        pack, target, plat, registry, rel = _install_extra_owned(tmp_path, monkeypatch, rel)
        _add_other_pack(registry, files=[".opencode/agents/other/AGENT.md"])
        assert _upgrade(monkeypatch, pack, target, plat, registry) is True
        assert not (target / rel).exists(), "an unrelated sibling must not protect the file"

    def test_uninstall_dir_form_claim_keeps_file(self, tmp_path, monkeypatch):
        rel = ".opencode/agents/shared/AGENT.md"
        pack, target, plat, registry, rel = _install_extra_owned(tmp_path, monkeypatch, rel)
        _add_other_pack(registry, agent_paths=[".opencode/agents/shared"])
        inst.save_registry(target / ".opencode" / "installed-packs.json", registry)
        _patch_pack(monkeypatch, pack)
        inst.uninstall_pack(
            "upgrade-test-pack", target, plat, {}, inst.SCRIPT_ROOT, offline=True
        )
        assert (target / rel).is_file(), "uninstall must keep a descendant another pack owns"

    def test_uninstall_unrelated_sibling_removes_file(self, tmp_path, monkeypatch):
        rel = ".opencode/agents/shared/AGENT.md"
        pack, target, plat, registry, rel = _install_extra_owned(tmp_path, monkeypatch, rel)
        _add_other_pack(registry, agent_paths=[".opencode/agents/other"])
        inst.save_registry(target / ".opencode" / "installed-packs.json", registry)
        _patch_pack(monkeypatch, pack)
        inst.uninstall_pack(
            "upgrade-test-pack", target, plat, {}, inst.SCRIPT_ROOT, offline=True
        )
        assert not (target / rel).exists()

    def test_uninstall_plugin_asset_dir_form_claim_keeps_file(self, tmp_path, monkeypatch):
        pack, _manifest = _build_pack(tmp_path, version="1.0.0")
        target, plat = _ws(tmp_path)
        ok, registry = _normal_install(monkeypatch, pack, target, plat)
        assert ok is True
        rel = ".opencode/plugin/lib/charter.ts"
        assert (target / rel).is_file()
        _legacy_no_files(registry, plugin_assets=[rel])
        _add_other_pack(registry, plugin_assets=[".opencode/plugin/lib"])
        inst.save_registry(target / ".opencode" / "installed-packs.json", registry)
        _patch_pack(monkeypatch, pack)
        inst.uninstall_pack(
            "upgrade-test-pack", target, plat, {}, inst.SCRIPT_ROOT, offline=True
        )
        assert (target / rel).is_file(), "plugin asset under another pack's dir claim is kept"

    def test_uninstall_agent_dir_form_claim_keeps_file(self, tmp_path, monkeypatch):
        pack, _manifest = _build_pack(tmp_path, version="1.0.0")
        target, plat = _ws(tmp_path)
        ok, registry = _normal_install(monkeypatch, pack, target, plat)
        assert ok is True
        rel = ".opencode/agents/shared/AGENT.md"
        _write(target / rel, "SHARED\n")
        _legacy_no_files(registry, agent_paths=[rel])
        _add_other_pack(registry, agent_paths=[".opencode/agents/shared"])
        inst.save_registry(target / ".opencode" / "installed-packs.json", registry)
        _patch_pack(monkeypatch, pack)
        inst.uninstall_pack(
            "upgrade-test-pack", target, plat, {}, inst.SCRIPT_ROOT, offline=True
        )
        assert (target / rel).is_file(), "legacy agent_paths under another dir claim is kept"


class TestR1SeedRegistrations:
    def test_implicit_upgrade_and_force_keep_plugins_and_hooks(
        self, tmp_path, monkeypatch
    ):
        pack, _manifest = _build_pack(tmp_path, version="1.0.0")
        target, plat = _ws(tmp_path)
        _normal_install(monkeypatch, pack, target, plat)
        registry = _registry(target)
        entry = registry["packs"]["upgrade-test-pack"]
        plugin_entry = [".opencode/plugin/gw.ts", {"enabled": True}]
        hook_entry = {
            "event": "UserPromptSubmit",
            "command": "bash .claude/hooks/fish-trail-gateway.sh",
        }
        entry["plugins_added"] = [plugin_entry]
        entry["hooks_added"] = [hook_entry]
        inst.save_registry(
            target / ".opencode" / "installed-packs.json", registry
        )

        # Implicit upgrade: newer source version, normal install path (no --upgrade).
        manifest = json.loads((pack / "pack-manifest.json").read_text(encoding="utf-8"))
        manifest["version"] = "2.0.0"
        _write(pack / "pack-manifest.json", json.dumps(manifest) + "\n")
        _patch_pack(monkeypatch, pack)
        assert inst.install_single_pack(
            "upgrade-test-pack",
            target,
            plat,
            False,
            target / ".opencode" / "installed-packs.json",
            registry,
            plat_name="opencode",
            platforms_data=None,
        ) is True
        entry = registry["packs"]["upgrade-test-pack"]
        assert entry["plugins_added"] == [plugin_entry]
        assert entry["hooks_added"] == [hook_entry]

        # --force reinstall of the same version.
        assert inst.install_single_pack(
            "upgrade-test-pack",
            target,
            plat,
            True,
            target / ".opencode" / "installed-packs.json",
            registry,
            plat_name="opencode",
            platforms_data=None,
        ) is True
        entry = registry["packs"]["upgrade-test-pack"]
        assert entry["plugins_added"] == [plugin_entry]
        assert entry["hooks_added"] == [hook_entry]
