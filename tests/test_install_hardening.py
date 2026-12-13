"""Batch R2 hardening (D38-D46) — CLI-level regression tests."""

from __future__ import annotations

import hashlib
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


def _build_pack(
    tmp_path: Path,
    name: str = "hardening-pack",
    version: str = "1.0.0",
    *,
    plugin_entries: list | None = None,
    example_plugins: list | None = None,
    mcp: bool = True,
):
    pack = tmp_path / "pack"
    oc = pack / ".opencode"
    _write(oc / "skills" / "alpha" / "SKILL.md", f"# alpha {version}\n")
    _write(oc / "commands" / "cmd1.md", f"# cmd {version}\n")
    _write(oc / "agents" / "atlas.md", f"# atlas {version}\n")
    _write(oc / "plugin" / "gw.ts", f"// gw {version}\n")
    if mcp:
        _write(oc / "mcp" / "srv" / "server.py", f"# srv {version}\n")
    manifest = {
        "name": name,
        "version": version,
        "description": "hardening test pack",
        "skills": ["alpha"],
        "commands": ["cmd1"],
        "agents": ["atlas"],
        "plugins": list(plugin_entries or []),
    }
    _write(pack / "pack-manifest.json", json.dumps(manifest) + "\n")
    example: dict[str, object] = {
        "mcp": {"srv": {"type": "local", "command": ["x"]}} if mcp else {}
    }
    if example_plugins is not None:
        example["plugin"] = example_plugins
    _write(pack / "opencode.example.json", json.dumps(example) + "\n")
    return pack, manifest


def _patch_pack(monkeypatch, pack: Path, name: str | None = None) -> None:
    monkeypatch.setattr(inst, "find_pack_dir_enhanced", lambda *a, **k: pack)
    monkeypatch.setattr(inst, "find_pack_dir", lambda *a, **k: pack)


def _run_main(monkeypatch, argv: list[str]) -> int:
    monkeypatch.setattr(sys, "argv", ["install.py", *argv])
    return inst.main()


def _install_argv(name, target, *extra):
    return ["--pack", name, "--target", str(target), *extra, "--offline"]


# ---------------------------------------------------------------------------
# D38 containment
# ---------------------------------------------------------------------------


class TestContainment:
    def _run_bad_target(self, tmp_path, monkeypatch, bad_target):
        pack, _ = _build_pack(
            tmp_path,
            plugin_entries=[
                {"source": ".opencode/plugin/gw.ts", "target": bad_target}
            ],
        )
        target, _plat = _ws(tmp_path)
        _patch_pack(monkeypatch, pack)

        code = _run_main(monkeypatch, _install_argv("hardening-pack", target))

        assert code == 1
        # Nothing was written: the pre-flight rejected the destination.
        assert not (target / ".opencode").exists()

    def test_dotdot_plugin_target_rejected(self, tmp_path, monkeypatch):
        self._run_bad_target(tmp_path, monkeypatch, "../evil.ts")

    def test_absolute_plugin_target_rejected(self, tmp_path, monkeypatch):
        self._run_bad_target(tmp_path, monkeypatch, str(tmp_path / "abs.ts"))

    def test_registry_dotdot_path_skipped_on_uninstall(self, tmp_path, monkeypatch):
        pack, _ = _build_pack(tmp_path)
        target, plat = _ws(tmp_path)
        _patch_pack(monkeypatch, pack)
        assert _run_main(monkeypatch, _install_argv("hardening-pack", target)) == 0

        outside = tmp_path / "outside.txt"
        _write(outside, "KEEP\n")
        reg_path = target / ".opencode" / "installed-packs.json"
        registry = json.loads(reg_path.read_text(encoding="utf-8"))
        registry["packs"]["hardening-pack"]["files"].append("../outside.txt")
        reg_path.write_text(json.dumps(registry) + "\n", encoding="utf-8")

        code = _run_main(
            monkeypatch,
            ["--pack", "hardening-pack", "--target", str(target), "--uninstall", "--offline"],
        )

        assert code == 0
        assert outside.read_text(encoding="utf-8") == "KEEP\n"

    def test_symlink_destination_not_followed(self, tmp_path, monkeypatch):
        pack, _ = _build_pack(tmp_path)
        target, _plat = _ws(tmp_path)
        outside = tmp_path / "outside_cmd.md"
        _write(outside, "USER CONTENT\n")
        link = target / ".opencode" / "commands" / "cmd1.md"
        link.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.symlink(outside, link)
        except (OSError, NotImplementedError):
            pytest.skip("symlinks not available in this environment")
        _patch_pack(monkeypatch, pack)

        code = _run_main(monkeypatch, _install_argv("hardening-pack", target))

        assert code == 0
        assert link.is_symlink(), "the symlink itself must not be replaced without --force"
        assert outside.read_text(encoding="utf-8") == "USER CONTENT\n"


# ---------------------------------------------------------------------------
# D42 registry integrity
# ---------------------------------------------------------------------------


class TestRegistryIntegrity:
    def test_corrupt_registry_fails_closed(self, tmp_path, monkeypatch, capsys):
        pack, _ = _build_pack(tmp_path)
        target, _plat = _ws(tmp_path)
        reg = target / ".opencode" / "installed-packs.json"
        reg.parent.mkdir(parents=True, exist_ok=True)
        reg.write_text("{ not valid json", encoding="utf-8")
        sentinel = target / "sentinel.txt"
        _write(sentinel, "keep\n")
        _patch_pack(monkeypatch, pack)

        install_code = _run_main(monkeypatch, _install_argv("hardening-pack", target))
        upgrade_code = _run_main(
            monkeypatch, ["--upgrade", "--pack", "hardening-pack", "--target", str(target), "--offline"]
        )
        uninstall_code = _run_main(
            monkeypatch,
            ["--pack", "hardening-pack", "--target", str(target), "--uninstall", "--offline"],
        )

        assert install_code != 0
        assert upgrade_code != 0
        assert uninstall_code != 0
        err = capsys.readouterr().err
        assert "is unreadable" in err
        assert sentinel.read_text(encoding="utf-8") == "keep\n"
        assert not (target / ".opencode" / "skills").exists()

    def test_atomic_write_cleans_temp_on_failure(self, tmp_path, monkeypatch):
        dest = tmp_path / "reg.json"
        _write(dest, '{"packs": {}}\n')
        original = dest.read_text(encoding="utf-8")

        def _boom(src, dst):
            raise OSError("injected replace failure")

        monkeypatch.setattr(inst.os, "replace", _boom)
        with pytest.raises(OSError):
            inst._atomic_write_json(dest, {"packs": {"x": {}}})

        assert dest.read_text(encoding="utf-8") == original
        leftovers = list(tmp_path.glob("*.tmp-*")) + list(tmp_path.glob(".*.tmp-*"))
        assert leftovers == []


# ---------------------------------------------------------------------------
# D43 offline
# ---------------------------------------------------------------------------


class TestOffline:
    def test_offline_missing_pack_never_calls_network(self, tmp_path, monkeypatch):
        target, _plat = _ws(tmp_path)
        called = []

        def _fake_extract(**kwargs):
            called.append("extract")
            return None

        def _fake_urlopen(*args, **kwargs):
            called.append("urlopen")
            raise AssertionError("network call attempted while offline")

        monkeypatch.setattr(inst, "_ensure_core_repo_extracted", _fake_extract)
        monkeypatch.setattr(inst, "urlopen", _fake_urlopen)

        code = _run_main(
            monkeypatch,
            ["--pack", "definitely-missing-pack", "--target", str(target), "--offline"],
        )

        assert code != 0
        assert called == []


# ---------------------------------------------------------------------------
# D41 registry keys / community
# ---------------------------------------------------------------------------


class TestRegistryKeys:
    def test_alias_keyed_upgrade_succeeds_and_canonicalizes(
        self, tmp_path, monkeypatch
    ):
        monkeypatch.setitem(inst.ALIASES, "syn", "syn-pack")
        pack, _ = _build_pack(tmp_path, name="syn-pack")
        target, _plat = _ws(tmp_path)
        reg = target / ".opencode" / "installed-packs.json"
        reg.parent.mkdir(parents=True, exist_ok=True)
        reg.write_text(
            json.dumps({"packs": {"syn": {"version": "1.0.0"}}, "version": "2.0"})
            + "\n",
            encoding="utf-8",
        )
        _patch_pack(monkeypatch, pack)

        code = _run_main(
            monkeypatch, ["--upgrade", "--pack", "syn", "--target", str(target), "--offline"]
        )

        assert code == 0
        data = json.loads(reg.read_text(encoding="utf-8"))
        assert "syn-pack" in data["packs"]
        assert "syn" not in data["packs"]

    def test_community_keyed_upgrade_offline_uses_local_no_download(
        self, tmp_path, monkeypatch
    ):
        pack, _ = _build_pack(tmp_path, name="community--owner--repo")
        target, _plat = _ws(tmp_path)
        reg = target / ".opencode" / "installed-packs.json"
        reg.parent.mkdir(parents=True, exist_ok=True)
        reg.write_text(
            json.dumps(
                {"packs": {"community--owner--repo": {"version": "1.0.0"}}, "version": "2.0"}
            )
            + "\n",
            encoding="utf-8",
        )
        # An already-available local source: no acquisition is needed.
        _patch_pack(monkeypatch, pack)
        calls = []

        def _fake_download(spec, github_token=None):
            calls.append(spec)
            return ("community--owner--repo", pack)

        monkeypatch.setattr(inst, "download_community_pack", _fake_download)

        code = _run_main(
            monkeypatch,
            ["--upgrade", "--pack", "community/owner/repo", "--target", str(target), "--offline"],
        )

        assert code == 0
        assert calls == [], "offline upgrade must not acquire a community pack"


# ---------------------------------------------------------------------------
# D45 example-only plugins
# ---------------------------------------------------------------------------


class TestExamplePlugins:
    def test_example_only_plugins_registered_with_options(self, tmp_path, monkeypatch):
        pack, _ = _build_pack(
            tmp_path,
            plugin_entries=[],
            example_plugins=[
                [".opencode/plugin/gw.ts", {"enabled": True}],
            ],
        )
        target, _plat = _ws(tmp_path)
        # The example-only plugin file is already shipped (declared only in the
        # example); registration must preserve its options.
        _write(target / ".opencode" / "plugin" / "gw.ts", "// shipped elsewhere\n")
        _patch_pack(monkeypatch, pack)

        assert _run_main(monkeypatch, _install_argv("hardening-pack", target)) == 0

        data = json.loads((target / "opencode.json").read_text(encoding="utf-8"))
        assert [".opencode/plugin/gw.ts", {"enabled": True}] in data["plugin"]
        registry = json.loads(
            (target / ".opencode" / "installed-packs.json").read_text(encoding="utf-8")
        )
        assert registry["packs"]["hardening-pack"]["plugins_added"] == [
            [".opencode/plugin/gw.ts", {"enabled": True}]
        ]


# ---------------------------------------------------------------------------
# D40 partial-failure recovery
# ---------------------------------------------------------------------------


class TestPartialFailure:
    def test_exception_after_config_mutation_then_uninstall_and_retry(
        self, tmp_path, monkeypatch
    ):
        pack, _ = _build_pack(
            tmp_path, plugin_entries=[".opencode/plugin/gw.ts"]
        )
        target, _plat = _ws(tmp_path)
        _patch_pack(monkeypatch, pack)

        original = inst.register_plugins_in_config
        calls = {"n": 0}

        def _boom(*args, **kwargs):
            calls["n"] += 1
            raise RuntimeError("injected mid-pack failure")

        monkeypatch.setattr(inst, "register_plugins_in_config", _boom)

        first = _run_main(monkeypatch, _install_argv("hardening-pack", target))
        assert first != 0
        reg = target / ".opencode" / "installed-packs.json"
        data = json.loads(reg.read_text(encoding="utf-8"))
        assert data["packs"]["hardening-pack"].get("incomplete") is True

        # Uninstall cleans up what was written.
        monkeypatch.setattr(inst, "register_plugins_in_config", original)
        assert _run_main(
            monkeypatch,
            ["--pack", "hardening-pack", "--target", str(target), "--uninstall", "--offline"],
        ) == 0
        assert not (target / ".opencode" / "skills").exists()

        # Retry finishes and clears the incomplete flag.
        assert _run_main(monkeypatch, _install_argv("hardening-pack", target)) == 0
        data = json.loads(reg.read_text(encoding="utf-8"))
        assert "incomplete" not in data["packs"]["hardening-pack"]


# ---------------------------------------------------------------------------
# D46 strengthened existing behaviors
# ---------------------------------------------------------------------------


class TestFilesystemIdempotency:
    def test_second_upgrade_is_filesystem_idempotent(self, tmp_path, monkeypatch):
        pack, _ = _build_pack(tmp_path)
        target, plat = _ws(tmp_path)
        _patch_pack(monkeypatch, pack)
        assert inst.install_single_pack(
            "hardening-pack", target, plat, False,
            target / ".opencode" / "installed-packs.json",
            {"packs": {}, "version": "2.0"},
            plat_name="opencode", platforms_data=None,
        ) is True

        registry = inst.load_registry(target / ".opencode" / "installed-packs.json")
        cfg = target / "opencode.json"

        assert inst.install_single_pack(
            "hardening-pack", target, plat, False,
            target / ".opencode" / "installed-packs.json", registry,
            plat_name="opencode", platforms_data=None,
            upgrade=True, explicit_upgrade=True,
        ) is True
        cfg_bytes_first = cfg.read_bytes()
        cfg_mtime_first = cfg.stat().st_mtime_ns
        backups_first = sorted(p.name for p in target.glob("opencode.json.*.bak"))
        files_first = list(registry["packs"]["hardening-pack"]["files"])

        assert inst.install_single_pack(
            "hardening-pack", target, plat, False,
            target / ".opencode" / "installed-packs.json", registry,
            plat_name="opencode", platforms_data=None,
            upgrade=True, explicit_upgrade=True,
        ) is True

        assert cfg.read_bytes() == cfg_bytes_first
        assert cfg.stat().st_mtime_ns == cfg_mtime_first
        assert sorted(p.name for p in target.glob("opencode.json.*.bak")) == backups_first
        assert registry["packs"]["hardening-pack"]["files"] == files_first

    def test_backup_pruning_keeps_newest_three(self, tmp_path):
        target, _plat = _ws(tmp_path)
        cfg = target / "opencode.json"
        _write(cfg, json.dumps({"n": 0}) + "\n")
        for i in range(1, 6):
            ctx = inst.CollisionContext(
                target, {"packs": {}, "version": "2.0"}, "p", force=False
            )
            inst._write_config(cfg, {"n": i}, ctx)

        backups = sorted(target.glob("opencode.json.*.bak"), key=lambda p: p.name)
        assert len(backups) == 3
        contents = [json.loads(b.read_text(encoding="utf-8"))["n"] for b in backups]
        assert contents == [2, 3, 4]


class TestSkillFilterMultiAsset:
    def test_last_skill_removal_cleans_all_assets(self, tmp_path, monkeypatch):
        pack, _ = _build_pack(
            tmp_path, plugin_entries=[".opencode/plugin/gw.ts"]
        )
        target, _plat = _ws(tmp_path)
        _patch_pack(monkeypatch, pack)

        assert _run_main(monkeypatch, _install_argv("hardening-pack", target)) == 0
        assert (target / ".opencode" / "commands" / "cmd1.md").is_file()
        assert (target / ".opencode" / "agents" / "atlas.md").is_file()
        assert (target / ".opencode" / "mcp" / "srv" / "server.py").is_file()

        code = _run_main(
            monkeypatch,
            [
                "--pack", "hardening-pack", "--target", str(target),
                "--uninstall", "--skill", "alpha", "--offline",
            ],
        )

        assert code == 0
        assert list(target.rglob("*")) == []
