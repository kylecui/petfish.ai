"""Unit 1b — uniform collision policy, file-level ownership, uninstall.

Contract: ``.sisyphus/plans/installer-global-upgrade.md`` sections "Collision
policy", "Ownership and uninstall", "Config writes", plus decisions D1-D14 in the
unit brief.

The tests exercise the installer through ``install_single_pack`` (which drives
pre-flight, the write sites, and the registry) and through the uninstall
functions, so they pin behaviour rather than private helper names.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import install as inst


# ---------------------------------------------------------------------------
# Fixtures / helpers
# ---------------------------------------------------------------------------


def _write(path: Path, data: str = "x\n") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data, encoding="utf-8")


def _workspace(tmp_path: Path):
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
    name: str = "ownership-test-pack",
    version: str = "1.0.0",
    *,
    skills: bool = True,
    command: bool = True,
    agents: bool = True,
    plugin: bool = True,
    lib: bool = True,
    mcp: tuple[str, ...] = ("srv",),
    example: bool = True,
) -> tuple[Path, dict]:
    pack = tmp_path / "pack"
    oc = pack / ".opencode"
    manifest: dict = {
        "name": name,
        "version": version,
        "description": "ownership test pack",
        "skills": [],
        "commands": [],
        "agents": [],
        "plugins": [],
    }
    if skills:
        _write(oc / "skills" / "alpha" / "SKILL.md", "# alpha\n")
        manifest["skills"] = ["alpha"]
    if command:
        _write(oc / "commands" / "cmd1.md", "# cmd\n")
        manifest["commands"] = ["cmd1"]
    if agents:
        _write(oc / "agents" / "agent1.md", "# agent\n")
        manifest["agents"] = ["agent1"]
    if plugin:
        _write(oc / "plugin" / "gw.ts", "// gw v%s\n" % version)
        manifest["plugins"] = [".opencode/plugin/gw.ts"]
        if lib:
            _write(oc / "plugin" / "lib" / "charter.ts", "export const C = 1\n")
    for srv in mcp:
        _write(oc / "mcp" / srv / "server.py", "# %s v%s\n" % (srv, version))
    if example:
        example_cfg = {
            "mcp": {
                srv: {
                    "type": "local",
                    "command": ["uv", "run", "python", srv + "/server.py"],
                }
                for srv in mcp
            }
        }
        _write(pack / "opencode.example.json", json.dumps(example_cfg) + "\n")
    _write(pack / "pack-manifest.json", json.dumps(manifest) + "\n")
    return pack, manifest


def _patch_find_pack(monkeypatch, pack: Path) -> None:
    monkeypatch.setattr(inst, "find_pack_dir_enhanced", lambda *a, **k: pack)
    monkeypatch.setattr(inst, "find_pack_dir", lambda *a, **k: pack)


def _install(
    monkeypatch,
    pack: Path,
    target: Path,
    plat: dict,
    registry: dict | None = None,
    *,
    force: bool = False,
    name: str | None = None,
    use_global: bool = False,
) -> tuple[bool, dict]:
    _patch_find_pack(monkeypatch, pack)
    if registry is None:
        registry = {"packs": {}, "version": "2.0"}
    if name is None:
        name = json.loads((pack / "pack-manifest.json").read_text(encoding="utf-8"))["name"]
    assert name is not None
    reg_path = target / ".opencode" / "installed-packs.json"
    ok = inst.install_single_pack(
        name,
        target,
        plat,
        force,
        reg_path,
        registry,
        plat_name="opencode",
        platforms_data=None,
        use_global=use_global,
    )
    return ok, registry


# ---------------------------------------------------------------------------
# D8 — registry records file ownership
# ---------------------------------------------------------------------------


class TestRegistryOwnership:
    def test_files_recorded_sorted_dedup_posix(self, tmp_path, monkeypatch):
        pack, _ = _build_pack(tmp_path)
        target, plat = _workspace(tmp_path)

        ok, registry = _install(monkeypatch, pack, target, plat)

        assert ok is True
        entry = registry["packs"]["ownership-test-pack"]
        files = entry["files"]
        assert files == sorted(set(files))
        assert all("\\" not in f for f in files)
        for expected in (
            ".opencode/skills/alpha/SKILL.md",
            ".opencode/commands/cmd1.md",
            ".opencode/agents/agent1.md",
            ".opencode/plugin/gw.ts",
            ".opencode/plugin/lib/charter.ts",
            ".opencode/mcp/srv/server.py",
        ):
            assert expected in files, expected

    def test_mcp_servers_added_and_plugins_added_recorded(self, tmp_path, monkeypatch):
        pack, _ = _build_pack(tmp_path)
        target, plat = _workspace(tmp_path)

        ok, registry = _install(monkeypatch, pack, target, plat)
        assert ok is True

        entry = registry["packs"]["ownership-test-pack"]
        assert entry["mcp_servers_added"] == ["srv"]
        assert ".opencode/plugin/gw.ts" in json.dumps(entry["plugins_added"])

    def test_files_survive_partial_skill_merge(self, tmp_path, monkeypatch):
        """A --skill reinstall keeps the previous file ownership list."""
        pack, _ = _build_pack(tmp_path, skills=False)
        target, plat = _workspace(tmp_path)
        registry = {
            "packs": {
                "ownership-test-pack": {
                    "version": "1.0.0",
                    "files": [".opencode/commands/cmd1.md"],
                }
            },
            "version": "2.0",
        }
        ok, registry = _install(
            monkeypatch, pack, target, plat, registry, force=True
        )
        assert ok is True
        # Nothing disappeared from the ownership record.
        assert ".opencode/commands/cmd1.md" in registry["packs"]["ownership-test-pack"]["files"]


# ---------------------------------------------------------------------------
# D4 / D5 — pre-flight and the collision table
# ---------------------------------------------------------------------------


class TestCollisionPolicy:
    def test_required_unowned_differing_blocks_before_any_write(
        self, tmp_path, monkeypatch, capsys
    ):
        pack, _ = _build_pack(tmp_path)
        target, plat = _workspace(tmp_path)
        _write(target / ".opencode" / "mcp" / "srv" / "server.py", "# USER\n")

        ok, registry = _install(monkeypatch, pack, target, plat)

        assert ok is False
        # The MCP file is untouched and nothing else was written.
        assert (
            target / ".opencode" / "mcp" / "srv" / "server.py"
        ).read_text(encoding="utf-8") == "# USER\n"
        assert not (target / ".opencode" / "skills" / "alpha").exists()
        assert not (target / ".opencode" / "commands" / "cmd1.md").exists()
        assert "ownership-test-pack" not in registry["packs"]
        err = capsys.readouterr().err
        assert "ERROR:" in err

    def test_required_force_overwrites_and_takes_ownership(self, tmp_path, monkeypatch):
        pack, _ = _build_pack(tmp_path)
        target, plat = _workspace(tmp_path)
        dest = target / ".opencode" / "mcp" / "srv" / "server.py"
        _write(dest, "# USER\n")

        ok, registry = _install(monkeypatch, pack, target, plat, force=True)

        assert ok is True
        assert dest.read_text(encoding="utf-8") == "# srv v1.0.0\n"
        assert ".opencode/mcp/srv/server.py" in registry["packs"]["ownership-test-pack"]["files"]

    def test_required_lib_collision_blocks(self, tmp_path, monkeypatch):
        pack, _ = _build_pack(tmp_path)
        target, plat = _workspace(tmp_path)
        lib = target / ".opencode" / "plugin" / "lib" / "charter.ts"
        _write(lib, "// USER LIB\n")

        ok, _ = _install(monkeypatch, pack, target, plat)

        assert ok is False
        assert lib.read_text(encoding="utf-8") == "// USER LIB\n"
        assert not (target / ".opencode" / "skills" / "alpha").exists()

    def test_nonrequired_unowned_differing_is_skipped_with_warning(
        self, tmp_path, monkeypatch, capsys
    ):
        pack, _ = _build_pack(tmp_path, mcp=(), plugin=False, lib=False)
        target, plat = _workspace(tmp_path)
        dest = target / ".opencode" / "agents" / "agent1.md"
        _write(dest, "# USER AGENT\n")

        ok, registry = _install(monkeypatch, pack, target, plat)

        assert ok is True
        assert dest.read_text(encoding="utf-8") == "# USER AGENT\n"
        assert ".opencode/agents/agent1.md" not in registry["packs"]["ownership-test-pack"]["files"]
        assert "!" in capsys.readouterr().err

    def test_identical_file_is_adopted_without_rewrite(self, tmp_path, monkeypatch):
        pack, _ = _build_pack(tmp_path, mcp=(), plugin=False, lib=False)
        target, plat = _workspace(tmp_path)
        dest = target / ".opencode" / "commands" / "cmd1.md"
        _write(dest, "# cmd\n")  # byte-identical to the pack payload

        ok, registry = _install(monkeypatch, pack, target, plat)

        assert ok is True
        assert ".opencode/commands/cmd1.md" in registry["packs"]["ownership-test-pack"]["files"]

    def test_unowned_skill_tree_differs_is_skipped_not_deleted(self, tmp_path, monkeypatch):
        pack, _ = _build_pack(tmp_path, mcp=(), plugin=False, lib=False)
        target, plat = _workspace(tmp_path)
        user_skill = target / ".opencode" / "skills" / "alpha" / "SKILL.md"
        _write(user_skill, "# USER SKILL\n")

        ok, registry = _install(monkeypatch, pack, target, plat)

        assert ok is True
        assert user_skill.read_text(encoding="utf-8") == "# USER SKILL\n"
        assert not any(
            f.startswith(".opencode/skills/alpha")
            for f in registry["packs"]["ownership-test-pack"]["files"]
        )


# ---------------------------------------------------------------------------
# D3 — implicit version upgrade uses upgrade semantics, not force
# ---------------------------------------------------------------------------


class TestImplicitUpgrade:
    def test_owned_files_refreshed_unowned_preserved(self, tmp_path, monkeypatch):
        pack, _ = _build_pack(tmp_path, version="2.0.0", mcp=(), lib=False)
        target, plat = _workspace(tmp_path)
        owned = target / ".opencode" / "plugin" / "gw.ts"
        _write(owned, "// OLD OWNED\n")
        unowned = target / ".opencode" / "plugin" / "user-extra.ts"
        _write(unowned, "// USER\n")
        registry = {
            "packs": {
                "ownership-test-pack": {
                    "version": "1.0.0",
                    "files": [".opencode/plugin/gw.ts"],
                }
            },
            "version": "2.0",
        }

        ok, registry = _install(monkeypatch, pack, target, plat, registry)

        assert ok is True
        # Owned plugin refreshed, unowned plugin preserved (no implicit --force).
        assert owned.read_text(encoding="utf-8") == "// gw v2.0.0\n"
        assert unowned.read_text(encoding="utf-8") == "// USER\n"
        assert registry["packs"]["ownership-test-pack"]["version"] == "2.0.0"


# ---------------------------------------------------------------------------
# D1 / D10 / D11 — per-server mcp merge, atomic write, backup
# ---------------------------------------------------------------------------


class TestConfigWrites:
    def test_merge_mcp_per_server_keeps_other_servers_and_plugins(self, tmp_path):
        src = tmp_path / "example.json"
        dst = tmp_path / "opencode.json"
        _write(
            src,
            json.dumps(
                {"mcp": {"shipped": {"type": "local", "command": ["x"]}}}
            )
            + "\n",
        )
        _write(
            dst,
            json.dumps(
                {
                    "mcp": {"keepme": {"type": "local", "command": ["y"]}},
                    "plugin": ["user.ts"],
                }
            )
            + "\n",
        )

        result, added = inst.merge_opencode_json(
            src, dst, True, ".opencode/skills"
        )

        assert result == "merged"
        assert added == ["shipped"]
        data = json.loads(dst.read_text(encoding="utf-8"))
        assert "keepme" in data["mcp"]
        assert "shipped" in data["mcp"]
        assert data["plugin"] == ["user.ts"]

    def test_merge_updates_owned_server_without_listing_it_as_new(self, tmp_path):
        src = tmp_path / "example.json"
        dst = tmp_path / "opencode.json"
        _write(src, json.dumps({"mcp": {"shipped": {"type": "local"}}}) + "\n")
        _write(dst, json.dumps({"mcp": {"shipped": {"type": "old"}}}) + "\n")

        result, added = inst.merge_opencode_json(
            src, dst, False, ".opencode/skills", owned_servers={"shipped"}
        )

        assert result == "merged"
        assert added == []
        assert json.loads(dst.read_text(encoding="utf-8"))["mcp"]["shipped"] == {
            "type": "local"
        }

    def test_merge_leaves_unowned_existing_server_untouched_without_force(
        self, tmp_path, capsys
    ):
        src = tmp_path / "example.json"
        dst = tmp_path / "opencode.json"
        _write(src, json.dumps({"mcp": {"shipped": {"type": "local"}}}) + "\n")
        _write(dst, json.dumps({"mcp": {"shipped": {"type": "USER"}}}) + "\n")

        result, added = inst.merge_opencode_json(src, dst, False, ".opencode/skills")

        assert result == "merged"
        assert added == []
        assert json.loads(dst.read_text(encoding="utf-8"))["mcp"]["shipped"] == {
            "type": "USER"
        }
        assert "unowned server exists" in capsys.readouterr().err

    def test_merge_force_takes_ownership_of_unowned_server(self, tmp_path):
        src = tmp_path / "example.json"
        dst = tmp_path / "opencode.json"
        _write(src, json.dumps({"mcp": {"shipped": {"type": "local"}}}) + "\n")
        _write(dst, json.dumps({"mcp": {"shipped": {"type": "USER"}}}) + "\n")
        ctx = inst.CollisionContext(tmp_path, {"packs": {}, "version": "2.0"}, "p")

        result, added = inst.merge_opencode_json(
            src, dst, True, ".opencode/skills", ctx=ctx
        )

        assert result == "merged"
        # D31/D35: a --force overwrite is recorded as overwritten, not added.
        assert added == []
        assert ctx.mcp_servers_overwritten == {"shipped"}
        assert json.loads(dst.read_text(encoding="utf-8"))["mcp"]["shipped"] == {
            "type": "local"
        }

    def test_install_creates_timestamped_backup_and_trailing_newline(
        self, tmp_path, monkeypatch
    ):
        pack, _ = _build_pack(tmp_path, skills=False, command=False, agents=False, lib=False)
        target, plat = _workspace(tmp_path)
        cfg = target / "opencode.json"
        original = '{\n  "mcp": {}\n}\n'
        _write(cfg, original)

        ok, registry = _install(monkeypatch, pack, target, plat)
        assert ok is True

        text = cfg.read_text(encoding="utf-8")
        assert text.endswith("\n")
        backups = list(target.glob("opencode.json.*.bak"))
        assert len(backups) == 1
        assert backups[0].read_text(encoding="utf-8") == original
        # D18: a backup is a safety artifact, never recorded as an owned file.
        assert backups[0].name not in [
            f.split("/")[-1]
            for f in registry["packs"]["ownership-test-pack"]["files"]
        ]

    def test_strict_parse_failure_blocks_before_write(self, tmp_path, monkeypatch):
        pack, _ = _build_pack(tmp_path)
        target, plat = _workspace(tmp_path)
        cfg = target / "opencode.json"
        _write(cfg, '{\n  // jsonc comment\n  "mcp": {}\n}\n')

        ok, registry = _install(monkeypatch, pack, target, plat)

        assert ok is False
        assert cfg.read_text(encoding="utf-8") == '{\n  // jsonc comment\n  "mcp": {}\n}\n'
        assert not (target / ".opencode" / "skills" / "alpha").exists()
        assert "ownership-test-pack" not in registry["packs"]


# ---------------------------------------------------------------------------
# D2 — legacy adoption (install side and uninstall side)
# ---------------------------------------------------------------------------


def _repo_root_with_legacy_entrypoint(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    _write(root / "lib" / "plugin" / "system-prompt-rules.ts", "// NEW RULES\n")
    return root


class TestLegacyAdoption:
    def test_install_adopts_entrypoint_and_mcp_dir(self, tmp_path, monkeypatch):
        monkeypatch.setattr(inst, "SCRIPT_ROOT", _repo_root_with_legacy_entrypoint(tmp_path))
        pack, _ = _build_pack(
            tmp_path,
            name="petfish-companion-skill",
            version="2.0.0",
            skills=False,
            command=False,
            agents=False,
            plugin=False,
            lib=False,
            mcp=("srv",),
            example=False,
        )
        target, plat = _workspace(tmp_path)
        old_entry = target / ".opencode" / "plugin" / "system-prompt-rules.ts"
        _write(old_entry, "// OLD RULES\n")
        old_mcp = target / ".opencode" / "mcp" / "srv" / "server.py"
        _write(old_mcp, "# OLD MCP\n")
        registry = {
            "packs": {"petfish-companion-skill": {"version": "1.0.0"}},
            "version": "2.0",
        }

        ok, registry = _install(
            monkeypatch, pack, target, plat, registry, name="petfish-companion-skill"
        )

        assert ok is True
        assert old_entry.read_text(encoding="utf-8") == "// NEW RULES\n"
        assert old_mcp.read_text(encoding="utf-8") == "# srv v2.0.0\n"
        files = registry["packs"]["petfish-companion-skill"]["files"]
        assert ".opencode/plugin/system-prompt-rules.ts" in files
        assert ".opencode/mcp/srv/server.py" in files

    def test_uninstall_legacy_entry_removes_adopted_paths(self, tmp_path, monkeypatch):
        repo = _repo_root_with_legacy_entrypoint(tmp_path)
        monkeypatch.setattr(inst, "SCRIPT_ROOT", repo)
        pack, _ = _build_pack(
            tmp_path,
            name="petfish-companion-skill",
            version="1.0.0",
            skills=True,
            command=False,
            agents=False,
            plugin=False,
            lib=False,
            mcp=("srv",),
            example=False,
        )
        target, plat = _workspace(tmp_path)
        reg_dir = target / ".opencode"
        reg_dir.mkdir(parents=True, exist_ok=True)
        (reg_dir / "installed-packs.json").write_text(
            json.dumps(
                {
                    "packs": {
                        "petfish-companion-skill": {
                            "version": "1.0.0",
                            "skills": ["alpha"],
                        }
                    },
                    "version": "2.0",
                }
            )
            + "\n",
            encoding="utf-8",
        )
        entrypoint = target / ".opencode" / "plugin" / "system-prompt-rules.ts"
        _write(entrypoint, "// installed\n")
        mcp_file = target / ".opencode" / "mcp" / "srv" / "server.py"
        _write(mcp_file, "# installed\n")
        _write(target / ".opencode" / "skills" / "alpha" / "SKILL.md", "# alpha\n")
        monkeypatch.setattr(inst, "find_pack_dir", lambda _n: pack)

        removed = inst.uninstall_pack(
            "petfish-companion-skill",
            target,
            plat,
            {},
            repo,
            offline=True,
        )

        assert removed > 0
        assert not entrypoint.exists()
        assert not mcp_file.exists()
        assert not (target / ".opencode" / "skills" / "alpha").exists()


# ---------------------------------------------------------------------------
# D12 — ownership-driven uninstall (zero residue)
# ---------------------------------------------------------------------------


class TestUninstallOwnership:
    def test_uninstall_removes_owned_and_leaves_no_residue(self, tmp_path, monkeypatch):
        pack, _ = _build_pack(tmp_path)
        target, plat = _workspace(tmp_path)
        ok, _ = _install(monkeypatch, pack, target, plat)
        assert ok is True

        # Persist the registry the way main() does before uninstall reads it.
        _persist_registry(target, _)
        monkeypatch.setattr(inst, "find_pack_dir", lambda _n: pack)

        inst.uninstall_pack(
            "ownership-test-pack", target, plat, {}, inst.SCRIPT_ROOT, offline=True
        )

        remaining = sorted(
            p.relative_to(target).as_posix()
            for p in target.rglob("*")
        )
        assert remaining == [], remaining

    def test_uninstall_preserves_unowned_preexisting_file(self, tmp_path, monkeypatch):
        pack, _ = _build_pack(tmp_path, mcp=(), plugin=False, lib=False)
        target, plat = _workspace(tmp_path)
        ok, registry = _install(monkeypatch, pack, target, plat)
        assert ok is True
        user_file = target / ".opencode" / "commands" / "user.md"
        _write(user_file, "# user\n")
        _persist_registry(target, registry)
        monkeypatch.setattr(inst, "find_pack_dir", lambda _n: pack)

        inst.uninstall_pack(
            "ownership-test-pack", target, plat, {}, inst.SCRIPT_ROOT, offline=True
        )

        assert user_file.is_file()
        assert user_file.read_text(encoding="utf-8") == "# user\n"

    def test_uninstall_removes_only_added_mcp_servers(self, tmp_path, monkeypatch):
        pack, _ = _build_pack(tmp_path, mcp=("shipped",), skills=False, command=False, agents=False, plugin=False, lib=False)
        target, plat = _workspace(tmp_path)
        cfg = target / "opencode.json"
        _write(
            cfg,
            json.dumps(
                {"mcp": {"keepme": {"type": "local", "command": ["y"]}}}
            )
            + "\n",
        )
        ok, registry = _install(monkeypatch, pack, target, plat)
        assert ok is True
        assert "keepme" in json.loads(cfg.read_text(encoding="utf-8"))["mcp"]
        _persist_registry(target, registry)
        monkeypatch.setattr(inst, "find_pack_dir", lambda _n: pack)

        inst.uninstall_pack(
            "ownership-test-pack", target, plat, {}, inst.SCRIPT_ROOT, offline=True
        )

        data = json.loads(cfg.read_text(encoding="utf-8"))
        assert "keepme" in data["mcp"]
        assert "shipped" not in data["mcp"]


class TestUninstallGlobal:
    def test_global_install_and_uninstall_own_paths(self, tmp_path, monkeypatch):
        pack, _ = _build_pack(
            tmp_path, mcp=(), plugin=False, lib=False
        )
        gdir = tmp_path / "global"
        gdir.mkdir()
        plat = {
            "skills_dir": gdir / "skills",
            "commands_dir": gdir / "commands",
            "agents_dir": None,
            "config_file": None,
        }
        target = tmp_path / "ws"
        target.mkdir()
        reg_path = gdir / "installed-packs.json"
        registry = {"packs": {}, "version": "2.0"}
        _patch_find_pack(monkeypatch, pack)

        ok = inst.install_single_pack(
            "ownership-test-pack",
            target,
            plat,
            False,
            reg_path,
            registry,
            plat_name="opencode",
            platforms_data=None,
            use_global=True,
        )
        assert ok is True
        entry = registry["packs"]["ownership-test-pack"]
        assert entry["files"], "global install must record owned files"
        inst.save_registry(reg_path, registry)

        removed = inst.uninstall_global_pack(
            "ownership-test-pack", plat, {}, inst.SCRIPT_ROOT, offline=True
        )
        assert removed > 0
        assert not (gdir / "skills" / "alpha").exists()
        assert not (gdir / "commands" / "cmd1.md").exists()


def _persist_registry(target: Path, registry: dict) -> None:
    reg_path = target / ".opencode" / "installed-packs.json"
    inst.save_registry(reg_path, registry)


# ---------------------------------------------------------------------------
# Batch R1 — owned REQUIRED tree collision (D34)
# ---------------------------------------------------------------------------


class TestR1OwnedRequiredTree:
    def test_owned_mcp_tree_new_unowned_file_fails_cli(self, tmp_path, monkeypatch):
        pack, _manifest = _build_pack(tmp_path, version="1.0.0")
        target, plat = _workspace(tmp_path)
        ok, registry = _install(monkeypatch, pack, target, plat)
        assert ok is True
        _persist_registry(target, registry)

        # New version ships an extra file into the already-owned MCP tree.
        _write(pack / ".opencode" / "mcp" / "srv" / "extra.py", "# extra\n")
        _write(target / ".opencode" / "mcp" / "srv" / "extra.py", "# USER EXTRA\n")
        # And a new skill, to prove zero writes happen before the pre-flight blocks.
        _write(pack / ".opencode" / "skills" / "beta" / "SKILL.md", "# beta\n")
        manifest = json.loads((pack / "pack-manifest.json").read_text(encoding="utf-8"))
        manifest["skills"] = ["alpha", "beta"]
        manifest["version"] = "2.0.0"
        _write(pack / "pack-manifest.json", json.dumps(manifest) + "\n")
        _patch_find_pack(monkeypatch, pack)

        monkeypatch.setattr(
            sys,
            "argv",
            ["install.py", "--pack", "ownership-test-pack", "--target", str(target), "--offline"],
        )
        code = inst.main()

        assert code == 1
        assert not (target / ".opencode" / "skills" / "beta").exists(), "no writes before failure"
        assert (
            target / ".opencode" / "mcp" / "srv" / "extra.py"
        ).read_text(encoding="utf-8") == "# USER EXTRA\n"
