"""Agent delivery channel — directory and flat-file forms, ownership, uninstall.

These tests build synthetic fixture packs in ``tmp_path`` so they stay stable while
the real packs/ tree changes elsewhere.
"""

from __future__ import annotations

from pathlib import Path

import pytest

import install as inst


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


def _pack(tmp_path: Path, declared):
    pack = tmp_path / "pack"
    pack.mkdir()
    manifest = {
        "name": "agent-pack",
        "version": "1.0.0",
        "description": "agent test pack",
        "agents": declared,
    }
    return pack, manifest


class TestAgentInstall:
    def test_directory_form_installs(self, tmp_path):
        target, plat = _workspace(tmp_path)
        pack, manifest = _pack(tmp_path, ["alpha"])
        _write(pack / ".opencode" / "agents" / "alpha" / "AGENT.md", "# dir agent\n")

        owned: "list[str]" = []
        _skills, _cmds, agents = inst.install_pack_files(
            pack, target, plat, False, manifest, owned_agent_paths=owned
        )

        assert agents == ["alpha"]
        assert (target / ".opencode" / "agents" / "alpha" / "AGENT.md").is_file()
        assert owned == [".opencode/agents/alpha"]

    def test_flat_form_installs_as_md(self, tmp_path):
        target, plat = _workspace(tmp_path)
        pack, manifest = _pack(tmp_path, ["beta"])
        _write(pack / ".opencode" / "agents" / "beta.md", "# flat agent\n")

        owned: "list[str]" = []
        _skills, _cmds, agents = inst.install_pack_files(
            pack, target, plat, False, manifest, owned_agent_paths=owned
        )

        assert agents == ["beta"]
        dest = target / ".opencode" / "agents" / "beta.md"
        assert dest.is_file()
        assert dest.read_text(encoding="utf-8") == "# flat agent\n"
        assert owned == [".opencode/agents/beta.md"]

    def test_dict_agent_declaration_is_accepted(self, tmp_path):
        target, plat = _workspace(tmp_path)
        pack, manifest = _pack(tmp_path, [{"name": "gamma"}])
        _write(pack / ".opencode" / "agents" / "gamma.md", "# gamma\n")

        _skills, _cmds, agents = inst.install_pack_files(
            pack, target, plat, False, manifest
        )

        assert agents == ["gamma"]

    def test_both_forms_raises_before_copying(self, tmp_path):
        target, plat = _workspace(tmp_path)
        pack, manifest = _pack(tmp_path, ["alpha"])
        _write(pack / ".opencode" / "agents" / "alpha" / "AGENT.md", "# dir\n")
        _write(pack / ".opencode" / "agents" / "alpha.md", "# flat\n")

        with pytest.raises(ValueError, match="alpha"):
            inst.install_pack_files(pack, target, plat, False, manifest)

        assert not (target / ".opencode" / "agents" / "alpha").exists()
        assert not (target / ".opencode" / "agents" / "alpha.md").exists()

    def test_missing_source_raises(self, tmp_path):
        target, plat = _workspace(tmp_path)
        pack, manifest = _pack(tmp_path, ["ghost"])
        (pack / ".opencode" / "agents").mkdir(parents=True, exist_ok=True)

        with pytest.raises(ValueError, match="ghost"):
            inst.install_pack_files(pack, target, plat, False, manifest)

    def test_pre_existing_file_survives_no_force_and_is_unowned(self, tmp_path):
        target, plat = _workspace(tmp_path)
        pack, manifest = _pack(tmp_path, ["beta"])
        _write(pack / ".opencode" / "agents" / "beta.md", "PACK CONTENT\n")
        pre = target / ".opencode" / "agents" / "beta.md"
        _write(pre, "USER CONTENT\n")

        owned: "list[str]" = []
        _skills, _cmds, agents = inst.install_pack_files(
            pack, target, plat, False, manifest, owned_agent_paths=owned
        )

        assert agents == []
        assert owned == []
        assert pre.read_text(encoding="utf-8") == "USER CONTENT\n"

        # --force replaces and takes ownership.
        _skills, _cmds, agents = inst.install_pack_files(
            pack, target, plat, True, manifest, owned_agent_paths=owned
        )
        assert agents == ["beta"]
        assert pre.read_text(encoding="utf-8") == "PACK CONTENT\n"
        assert owned == [".opencode/agents/beta.md"]


class TestAgentUninstall:
    def test_removes_only_owned_and_preserves_skipped_file(self, tmp_path):
        target, plat = _workspace(tmp_path)
        owned = target / ".opencode" / "agents" / "owned.md"
        pre_existing = target / ".opencode" / "agents" / "pre-existing.md"
        _write(owned, "owned\n")
        _write(pre_existing, "user\n")
        entry = {
            "agents": ["owned", "pre-existing"],
            "agent_paths": [".opencode/agents/owned.md"],
        }

        removed = inst.remove_agent_entries(
            entry, ["owned", "pre-existing"], target, plat["agents_dir"]
        )

        assert removed == 1
        assert not owned.exists()
        assert pre_existing.read_text(encoding="utf-8") == "user\n"

    def test_removes_owned_directory_and_prunes_empty_parents(self, tmp_path):
        target, plat = _workspace(tmp_path)
        _write(target / ".opencode" / "agents" / "dir-owned" / "AGENT.md", "# x\n")
        entry = {"agent_paths": [".opencode/agents/dir-owned"]}

        removed = inst.remove_agent_entries(entry, ["dir-owned"], target, plat["agents_dir"])

        assert removed == 1
        assert not (target / ".opencode" / "agents" / "dir-owned").exists()
        # The agents dir is now empty and gets pruned; the target itself survives.
        assert target.is_dir()

    def test_old_style_explicit_empty_agents_deletes_nothing(self, tmp_path):
        target, plat = _workspace(tmp_path)
        flat = target / ".opencode" / "agents" / "foo.md"
        dir_file = target / ".opencode" / "agents" / "foo" / "AGENT.md"
        _write(flat, "user file\n")
        _write(dir_file, "user dir\n")
        entry = {"agents": []}  # no agent_paths key (old registry)

        # Manifest still lists the agent — the old fallback must NOT resurrect it.
        removed = inst.remove_agent_entries(entry, ["foo"], target, plat["agents_dir"])

        assert removed == 0
        assert flat.is_file()
        assert dir_file.is_file()

    def test_old_style_nonempty_agents_removes_directory_only(self, tmp_path):
        target, plat = _workspace(tmp_path)
        _write(target / ".opencode" / "agents" / "foo" / "AGENT.md", "# x\n")
        _write(target / ".opencode" / "agents" / "foo.md", "# user file\n")
        entry = {"agents": ["foo"]}  # no agent_paths key

        removed = inst.remove_agent_entries(entry, ["foo"], target, plat["agents_dir"])

        assert removed == 1
        assert not (target / ".opencode" / "agents" / "foo").exists()
        # Legacy behavior is directory-only: the flat file is untouched.
        assert (target / ".opencode" / "agents" / "foo.md").is_file()


class TestExitCode:
    def test_all_packs_must_succeed(self):
        assert inst.install_result_exit_code(0, 0) != 0
        assert inst.install_result_exit_code(0, 1) != 0
        assert inst.install_result_exit_code(1, 2) != 0
        assert inst.install_result_exit_code(1, 1) == 0
        assert inst.install_result_exit_code(3, 3) == 0
