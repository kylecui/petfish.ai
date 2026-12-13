"""D47/D48 primitive behavioral tests (symlink cases skip if unsupported)."""

from __future__ import annotations

import json
import os
import sys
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


def _build_pack(tmp_path: Path, name: str = "prim-pack", version: str = "1.0.0"):
    pack = tmp_path / "pack"
    oc = pack / ".opencode"
    _write(oc / "skills" / "alpha" / "SKILL.md", f"# alpha {version}\n")
    _write(oc / "commands" / "cmd1.md", f"# cmd {version}\n")
    _write(oc / "agents" / "atlas.md", f"# atlas {version}\n")
    _write(oc / "plugin" / "gw.ts", f"// gw {version}\n")
    _write(oc / "mcp" / "srv" / "server.py", f"# srv {version}\n")
    manifest = {
        "name": name,
        "version": version,
        "description": "primitive test pack",
        "skills": ["alpha"],
        "commands": ["cmd1"],
        "agents": ["atlas"],
        "plugins": [".opencode/plugin/gw.ts"],
    }
    _write(pack / "pack-manifest.json", json.dumps(manifest) + "\n")
    _write(
        pack / "opencode.example.json",
        json.dumps({"mcp": {"srv": {"type": "local", "command": ["x"]}}}) + "\n",
    )
    return pack, manifest


def _patch_pack(monkeypatch, pack: Path) -> None:
    monkeypatch.setattr(inst, "find_pack_dir_enhanced", lambda *a, **k: pack)
    monkeypatch.setattr(inst, "find_pack_dir", lambda *a, **k: pack)


def _run_main(monkeypatch, argv: list[str]) -> int:
    monkeypatch.setattr(sys, "argv", ["install.py", *argv])
    return inst.main()


def _argv(name, target, *extra):
    return ["--pack", name, "--target", str(target), *extra, "--offline"]


def _install(monkeypatch, pack, target, plat, force=False):
    _patch_pack(monkeypatch, pack)
    registry = {"packs": {}, "version": "2.0"}
    ok = inst.install_single_pack(
        "prim-pack", target, plat, force,
        target / ".opencode" / "installed-packs.json", registry,
        plat_name="opencode", platforms_data=None,
    )
    if ok:
        inst.save_registry(target / ".opencode" / "installed-packs.json", registry)
    return ok, registry


def _can_symlink(tmp_path: Path) -> bool:
    try:
        src = tmp_path / "_symlink_probe_target"
        _write(src, "probe\n")
        link = tmp_path / "_symlink_probe_link"
        os.symlink(src, link)
        link.unlink()
        return True
    except (OSError, NotImplementedError):
        return False


class TestWritePrimitiveSymlinks:
    def test_forced_mcp_file_symlink_replaced_not_followed(self, tmp_path, monkeypatch):
        if not _can_symlink(tmp_path):
            pytest.skip("symlinks not available")
        pack, _ = _build_pack(tmp_path)
        target, plat = _ws(tmp_path)
        outside = tmp_path / "outside_server.py"
        _write(outside, "OUTSIDE\n")
        dest = target / ".opencode" / "mcp" / "srv" / "server.py"
        dest.parent.mkdir(parents=True, exist_ok=True)
        os.symlink(outside, dest)
        _patch_pack(monkeypatch, pack)

        code = _run_main(monkeypatch, _argv("prim-pack", target, "--force"))

        assert code == 0
        assert outside.read_text(encoding="utf-8") == "OUTSIDE\n"
        assert dest.is_symlink() is False
        assert dest.read_text(encoding="utf-8") == "# srv 1.0.0\n"

    def test_symlinked_parent_directory_is_skipped_even_with_force(
        self, tmp_path, monkeypatch
    ):
        if not _can_symlink(tmp_path):
            pytest.skip("symlinks not available")
        pack, _ = _build_pack(tmp_path)
        target, _plat = _ws(tmp_path)
        outside_dir = tmp_path / "outside_commands"
        outside_dir.mkdir()
        (target / ".opencode").mkdir(parents=True, exist_ok=True)
        os.symlink(outside_dir, target / ".opencode" / "commands")
        _patch_pack(monkeypatch, pack)

        code = _run_main(monkeypatch, _argv("prim-pack", target, "--force"))

        assert code == 0
        assert not (outside_dir / "cmd1.md").exists()


class TestRemovalPrimitiveContainment:
    def test_legacy_agent_path_escape_refused(self, tmp_path, monkeypatch, capsys):
        pack, _ = _build_pack(tmp_path)
        target, plat = _ws(tmp_path)
        ok, registry = _install(monkeypatch, pack, target, plat)
        assert ok is True
        outside = tmp_path / "outside.md"
        _write(outside, "KEEP\n")
        entry = registry["packs"]["prim-pack"]
        entry.pop("files", None)
        entry["agent_paths"] = ["../outside.md"]
        inst.save_registry(target / ".opencode" / "installed-packs.json", registry)
        _patch_pack(monkeypatch, pack)

        code = _run_main(monkeypatch, _argv("prim-pack", target, "--uninstall"))

        assert code == 0
        assert outside.read_text(encoding="utf-8") == "KEEP\n"
        assert "refusing to remove" in capsys.readouterr().err

    def test_legacy_plugin_asset_escape_refused(self, tmp_path, monkeypatch, capsys):
        pack, _ = _build_pack(tmp_path)
        target, plat = _ws(tmp_path)
        ok, registry = _install(monkeypatch, pack, target, plat)
        assert ok is True
        outside = tmp_path / "outside.ts"
        _write(outside, "KEEP\n")
        entry = registry["packs"]["prim-pack"]
        entry.pop("files", None)
        entry["plugin_assets"] = ["../outside.ts"]
        inst.save_registry(target / ".opencode" / "installed-packs.json", registry)
        _patch_pack(monkeypatch, pack)

        code = _run_main(monkeypatch, _argv("prim-pack", target, "--uninstall"))

        assert code == 0
        assert outside.read_text(encoding="utf-8") == "KEEP\n"

    def test_global_legacy_agent_path_escape_refused(self, tmp_path, monkeypatch):
        gdir = tmp_path / "global"
        gdir.mkdir()
        (gdir / "skills").mkdir()
        outside = tmp_path / "outside_global.md"
        _write(outside, "KEEP\n")
        registry = {
            "packs": {"prim-pack": {"agent_paths": ["../../outside_global.md"]}},
            "version": "2.0",
        }
        (gdir / "installed-packs.json").write_text(json.dumps(registry) + "\n")
        pack = tmp_path / "pack"
        pack.mkdir()
        _write(pack / "pack-manifest.json", json.dumps({"name": "prim-pack", "version": "1.0.0"}) + "\n")
        _patch_pack(monkeypatch, pack)
        plat = {"skills_dir": gdir / "skills", "commands_dir": None}

        code = _run_main(
            monkeypatch,
            ["--pack", "prim-pack", "--uninstall", "--global", "--offline"],
        )

        assert code == 0
        assert outside.read_text(encoding="utf-8") == "KEEP\n"


class TestLegacySkillRemoval:
    def test_shared_skill_survives_legacy_skill_filter(self, tmp_path, monkeypatch):
        pack, _ = _build_pack(tmp_path)
        target, plat = _ws(tmp_path)
        ok, registry = _install(monkeypatch, pack, target, plat)
        assert ok is True
        entry = registry["packs"]["prim-pack"]
        entry.pop("files", None)
        registry["packs"]["other-pack"] = {"skills": ["alpha"]}
        inst.save_registry(target / ".opencode" / "installed-packs.json", registry)
        _patch_pack(monkeypatch, pack)

        code = _run_main(
            monkeypatch,
            [
                "--pack", "prim-pack", "--target", str(target),
                "--uninstall", "--skill", "alpha", "--offline",
            ],
        )

        assert code == 0
        assert (target / ".opencode" / "skills" / "alpha" / "SKILL.md").is_file()

    def test_user_file_in_legacy_skill_survives_uninstall(self, tmp_path, monkeypatch):
        pack, _ = _build_pack(tmp_path)
        target, plat = _ws(tmp_path)
        ok, registry = _install(monkeypatch, pack, target, plat)
        assert ok is True
        entry = registry["packs"]["prim-pack"]
        entry.pop("files", None)
        inst.save_registry(target / ".opencode" / "installed-packs.json", registry)
        user_file = target / ".opencode" / "skills" / "alpha" / "USER.md"
        _write(user_file, "USER\n")
        _patch_pack(monkeypatch, pack)

        code = _run_main(monkeypatch, _argv("prim-pack", target, "--uninstall"))

        assert code == 0
        assert user_file.read_text(encoding="utf-8") == "USER\n"
        assert (target / ".opencode" / "skills" / "alpha").is_dir()

    def test_preexisting_identical_survives_skill_filter(self, tmp_path, monkeypatch):
        pack, _ = _build_pack(tmp_path)
        target, plat = _ws(tmp_path)
        ok, registry = _install(monkeypatch, pack, target, plat)
        assert ok is True
        entry = registry["packs"]["prim-pack"]
        entry["preexisting_identical"] = [".opencode/skills/alpha/SKILL.md"]
        inst.save_registry(target / ".opencode" / "installed-packs.json", registry)
        _patch_pack(monkeypatch, pack)

        code = _run_main(
            monkeypatch,
            [
                "--pack", "prim-pack", "--target", str(target),
                "--uninstall", "--skill", "alpha", "--offline",
            ],
        )

        assert code == 0
        assert (target / ".opencode" / "skills" / "alpha" / "SKILL.md").is_file()

def _lib_pack(tmp_path: Path):
    pack = tmp_path / "libpack-dir"
    oc = pack / ".opencode"
    _write(oc / "plugin" / "gw.ts", "// gw\n")
    _write(oc / "plugin" / "lib" / "charter.ts", "// lib\n")
    manifest = {
        "name": "libpack",
        "version": "1.0.0",
        "description": "lib pack",
        "skills": [],
        "commands": [],
        "agents": [],
        "plugins": [".opencode/plugin/gw.ts"],
    }
    _write(pack / "pack-manifest.json", json.dumps(manifest) + "\n")
    return pack


def _patch_islink(monkeypatch, link_path: Path) -> None:
    real = os.path.islink
    target_norm = os.path.normcase(os.path.abspath(str(link_path)))

    def fake(path):
        try:
            if os.path.normcase(os.path.abspath(str(path))) == target_norm:
                return True
        except OSError:
            pass
        return real(path)

    monkeypatch.setattr(os.path, "islink", fake)


class TestSymlinkParentClassification:
    """X1: the lexical component walk works without symlink privileges."""

    def _command_case(self, tmp_path, monkeypatch, capsys, *extra):
        pack, _ = _build_pack(tmp_path)
        target, _plat = _ws(tmp_path)
        link = target / ".opencode" / "commands"
        _patch_islink(monkeypatch, link)
        _patch_pack(monkeypatch, pack)
        code = _run_main(monkeypatch, _argv("prim-pack", target, *extra))
        err = capsys.readouterr().err.lower()
        assert code == 0
        assert "symlink" in err
        assert not (target / ".opencode" / "commands" / "cmd1.md").exists()
        assert not (target / ".opencode" / "commands").exists()

    def test_command_parent_link_skipped_no_force(self, tmp_path, monkeypatch, capsys):
        self._command_case(tmp_path, monkeypatch, capsys)

    def test_command_parent_link_skipped_with_force(self, tmp_path, monkeypatch, capsys):
        self._command_case(tmp_path, monkeypatch, capsys, "--force")

    def test_required_lib_under_link_blocks(self, tmp_path, monkeypatch):
        pack = _lib_pack(tmp_path)
        target, _plat = _ws(tmp_path)
        # The walk stops at the first missing component; create the real parents so
        # the faked "symlinked" lib component is reachable during pre-flight.
        (target / ".opencode" / "plugin").mkdir(parents=True, exist_ok=True)
        _patch_islink(monkeypatch, target / ".opencode" / "plugin" / "lib")
        _patch_pack(monkeypatch, pack)
        code = _run_main(monkeypatch, _argv("libpack", target))
        assert code != 0
        assert not (target / ".opencode" / "plugin" / "gw.ts").exists()

