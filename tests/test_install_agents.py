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
    """Agent delivery through the D49 operation plan (the CLI path)."""

    def _plan(self, pack, target, plat, manifest, force=False):
        ctx = inst.CollisionContext(
            target, {"packs": {}, "version": "2.0"}, manifest["name"], force=force
        )
        plan = inst._plan_pack_ops(
            pack_dir=pack,
            target=target,
            plat_dirs=plat,
            manifest=manifest,
            pack_name=manifest["name"],
            plat_name="opencode",
            platforms_data=None,
            use_global=False,
            skill_filter=None,
            force=force,
            ctx=ctx,
        )
        inst._execute_pack_plan(
            plan, ctx, target=target, scope_root=target, global_dirs=[],
            plat_dirs=plat, skill_filter=None, force=force,
        )
        agents_dir = Path(plat["agents_dir"])
        agents = [
            op["name"]
            for op in plan
            if op["phase"] == 1 and op["dest"] is not None
            and Path(op["dest"]).parent == agents_dir
        ]
        return agents, ctx

    def test_directory_form_installs(self, tmp_path):
        target, plat = _workspace(tmp_path)
        pack, manifest = _pack(tmp_path, ["alpha"])
        _write(pack / ".opencode" / "agents" / "alpha" / "AGENT.md", "# dir agent\n")

        agents, ctx = self._plan(pack, target, plat, manifest)

        assert agents == ["alpha"]
        assert (target / ".opencode" / "agents" / "alpha" / "AGENT.md").is_file()
        assert ".opencode/agents/alpha/AGENT.md" in ctx.files

    def test_flat_form_installs_as_md(self, tmp_path):
        target, plat = _workspace(tmp_path)
        pack, manifest = _pack(tmp_path, ["beta"])
        _write(pack / ".opencode" / "agents" / "beta.md", "# flat agent\n")

        agents, ctx = self._plan(pack, target, plat, manifest)

        assert agents == ["beta"]
        dest = target / ".opencode" / "agents" / "beta.md"
        assert dest.is_file()
        assert dest.read_text(encoding="utf-8") == "# flat agent\n"
        assert ".opencode/agents/beta.md" in ctx.files

    def test_dict_agent_declaration_is_accepted(self, tmp_path):
        target, plat = _workspace(tmp_path)
        pack, manifest = _pack(tmp_path, [{"name": "gamma"}])
        _write(pack / ".opencode" / "agents" / "gamma.md", "# gamma\n")

        agents, _ctx = self._plan(pack, target, plat, manifest)

        assert agents == ["gamma"]

    def test_pre_existing_file_survives_no_force_and_is_unowned(self, tmp_path):
        target, plat = _workspace(tmp_path)
        pack, manifest = _pack(tmp_path, ["beta"])
        _write(pack / ".opencode" / "agents" / "beta.md", "PACK CONTENT\n")
        pre = target / ".opencode" / "agents" / "beta.md"
        _write(pre, "USER CONTENT\n")

        agents, ctx = self._plan(pack, target, plat, manifest, force=False)

        assert agents == ["beta"]  # planned, but not written
        assert ".opencode/agents/beta.md" not in ctx.files
        assert pre.read_text(encoding="utf-8") == "USER CONTENT\n"

        # --force replaces and takes ownership.
        agents, ctx = self._plan(pack, target, plat, manifest, force=True)
        assert agents == ["beta"]
        assert pre.read_text(encoding="utf-8") == "PACK CONTENT\n"
        assert ".opencode/agents/beta.md" in ctx.files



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


class TestAgentRegistryOwnership:
    """F1: a skipped unowned agent is recorded nowhere in the registry."""

    def test_skipped_agent_not_in_agent_paths_until_forced(self, tmp_path, monkeypatch):
        target, plat = _workspace(tmp_path)
        pack, manifest = _pack(tmp_path, ["beta"])
        _write(pack / ".opencode" / "agents" / "beta.md", "PACK CONTENT\n")
        import json

        _write(pack / "pack-manifest.json", json.dumps(manifest) + "\n")
        monkeypatch.setattr(inst, "find_pack_dir_enhanced", lambda *a, **k: pack)
        monkeypatch.setattr(inst, "find_pack_dir", lambda *a, **k: pack)
        pre = target / ".opencode" / "agents" / "beta.md"
        _write(pre, "USER CONTENT\n")
        reg_path = target / ".opencode" / "installed-packs.json"
        registry: dict = {"packs": {}, "version": "2.0"}

        ok = inst.install_single_pack(
            "agent-pack", target, plat, False, reg_path, registry,
            plat_name="opencode", platforms_data=None,
        )
        assert ok is True
        entry = registry["packs"]["agent-pack"]
        assert ".opencode/agents/beta.md" not in entry["agent_paths"]
        assert ".opencode/agents/beta.md" not in entry["files"]
        assert entry["agents"] == []
        assert pre.read_text(encoding="utf-8") == "USER CONTENT\n"

        # --force takes ownership; the registry now records it.
        registry2: dict = {"packs": {}, "version": "2.0"}
        ok = inst.install_single_pack(
            "agent-pack", target, plat, True, reg_path, registry2,
            plat_name="opencode", platforms_data=None,
        )
        assert ok is True
        entry = registry2["packs"]["agent-pack"]
        assert ".opencode/agents/beta.md" in entry["agent_paths"]
        assert entry["agents"] == ["beta"]
        assert pre.read_text(encoding="utf-8") == "PACK CONTENT\n"
