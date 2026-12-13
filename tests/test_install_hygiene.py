"""Installer copy hygiene (C1) — never ship developer junk into user workspaces.

A local install copies pack payload trees. A cloned development tree can carry
build artifacts (``__pycache__``, ``*.pyc``), tool caches (``.pytest_cache`` …)
and the stale developer cache ``.petfish/cache``; none of that may reach the
install target. Legitimate ``.petfish`` content must still be copied.
"""

from __future__ import annotations

import sys
from pathlib import Path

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


class TestSkillTreeHygiene:
    def _install_skill(self, target, pack, name="alpha"):
        inst._install_tree(
            pack / ".opencode" / "skills" / name,
            target / ".opencode" / "skills" / name,
            f".opencode/skills/{name}",
            False,
            inst._legacy_ctx(target),
        )

    def test_junk_is_skipped_but_real_files_copied(self, tmp_path):
        target, plat = _workspace(tmp_path)
        pack = tmp_path / "pack"
        skill = pack / ".opencode" / "skills" / "alpha"
        _write(skill / "SKILL.md", "# alpha\n")
        _write(skill / "__pycache__" / "x.cpython-311.pyc", "\0")
        _write(skill / "y.cpython-312.pyc", "\0")
        _write(skill / "nested" / "__pycache__" / "z.pyc", "\0")
        _write(skill / ".pytest_cache" / "CACHEDIR.TAG", "tag\n")
        _write(skill / ".petfish" / "cache" / "junk.json", "{}\n")

        self._install_skill(target, pack)

        dest = target / ".opencode" / "skills" / "alpha"
        assert (dest / "SKILL.md").read_text(encoding="utf-8") == "# alpha\n"
        assert not (dest / "__pycache__").exists()
        assert not (dest / "y.cpython-312.pyc").exists()
        assert not (dest / "nested" / "__pycache__").exists()
        assert not (dest / ".pytest_cache").exists()
        assert not (dest / ".petfish" / "cache").exists()

    def test_legitimate_petfish_content_is_still_copied(self, tmp_path):
        target, plat = _workspace(tmp_path)
        pack = tmp_path / "pack"
        skill = pack / ".opencode" / "skills" / "alpha"
        _write(skill / "SKILL.md", "# alpha\n")
        _write(skill / ".petfish" / "notes" / "sample.jsonl", '{"n":1}\n')

        self._install_skill(target, pack)

        dest = target / ".opencode" / "skills" / "alpha"
        notes = dest / ".petfish" / "notes" / "sample.jsonl"
        assert notes.is_file()
        assert notes.read_text(encoding="utf-8") == '{"n":1}\n'

    def test_clean_tree_copies_every_file(self, tmp_path):
        target, plat = _workspace(tmp_path)
        pack = tmp_path / "pack"
        skill = pack / ".opencode" / "skills" / "alpha"
        _write(skill / "SKILL.md", "# alpha\n")
        _write(skill / "scripts" / "run.py", "print(1)\n")
        _write(skill / "references" / "ref.md", "# ref\n")

        self._install_skill(target, pack)

        src_count = sum(1 for p in skill.rglob("*") if p.is_file())
        dst = target / ".opencode" / "skills" / "alpha"
        dst_count = sum(1 for p in dst.rglob("*") if p.is_file())
        assert dst_count == src_count


class TestMcpTreeHygiene:
    def test_junk_is_skipped(self, tmp_path):
        target, _plat = _workspace(tmp_path)
        pack = tmp_path / "pack"
        mcp = pack / ".opencode" / "mcp" / "srv"
        _write(mcp / "server.py", "print(1)\n")
        _write(mcp / "stray.pyc", "\0")
        _write(mcp / "__pycache__" / "server.cpython-312.pyc", "\0")
        _write(mcp / ".petfish" / "cache" / "x.json", "{}\n")
        _write(mcp / ".petfish" / "keep.md", "# keep\n")

        inst._install_tree(
            mcp, target / ".opencode" / "mcp" / "srv", ".opencode/mcp/srv",
            True, inst._legacy_ctx(target),
        )

        dest = target / ".opencode" / "mcp" / "srv"
        assert (dest / "server.py").is_file()
        assert (dest / ".petfish" / "keep.md").is_file()
        assert not (dest / "stray.pyc").exists()
        assert not (dest / "__pycache__").exists()
        assert not (dest / ".petfish" / "cache").exists()

    def test_top_level_junk_dir_not_created(self, tmp_path):
        target, _plat = _workspace(tmp_path)
        pack = tmp_path / "pack"
        mcp = pack / ".opencode" / "mcp"
        _write(mcp / "__pycache__" / "x.cpython-311.pyc", "\0")
        _write(mcp / "srv" / "server.py", "print(1)\n")

        inst._install_tree(
            mcp / "srv", target / ".opencode" / "mcp" / "srv",
            ".opencode/mcp/srv", True, inst._legacy_ctx(target),
        )

        assert (target / ".opencode" / "mcp" / "srv" / "server.py").is_file()
        assert not (target / ".opencode" / "mcp" / "__pycache__").exists()


class TestPluginAssetHygiene:
    def test_junk_is_skipped(self, tmp_path):
        target = tmp_path / "ws"
        target.mkdir()
        src_lib = tmp_path / "src" / "lib"
        _write(src_lib / "charter.ts", "export const C = 1\n")
        _write(src_lib / "taxonomy.json", "{}\n")
        _write(src_lib / "__pycache__" / "junk.pyc", "\0")
        _write(src_lib / "keep.pyc", "\0")
        _write(src_lib / ".petfish" / "cache" / "x.json", "{}\n")
        dst_lib = target / ".opencode" / "plugin" / "lib"

        inst.copy_plugin_assets(src_lib, dst_lib, target, True, None)

        assert (dst_lib / "charter.ts").is_file()
        assert (dst_lib / "taxonomy.json").is_file()
        assert not (dst_lib / "__pycache__").exists()
        assert not (dst_lib / "keep.pyc").exists()
        assert not (dst_lib / ".petfish" / "cache").exists()


class TestClaudeHookHygiene:
    def test_junk_hook_file_skipped(self, tmp_path):
        target = tmp_path / "ws"
        target.mkdir()
        pack = tmp_path / "pack"
        hooks = pack / ".claude" / "hooks"
        _write(hooks / "gateway.sh", "#!/bin/sh\n")
        _write(hooks / "stray.pyc", "\0")
        plat = {
            "skills_dir": target / ".claude" / "skills",
            "commands_dir": target / ".claude" / "commands",
            "agents_dir": target / ".claude" / "agents",
            "config_file": str(target / ".claude" / "settings.json"),
            "instructions_file": "CLAUDE.md",
        }
        manifest = {"name": "hook-pack", "version": "1.0.0", "skills": []}
        ctx = inst.CollisionContext(
            target, {"packs": {}, "version": "2.0"}, "hook-pack"
        )
        plan = inst._plan_pack_ops(
            pack_dir=pack, target=target, plat_dirs=plat, manifest=manifest,
            pack_name="hook-pack", plat_name="claude", platforms_data=None,
            use_global=False, skill_filter=None, force=True, ctx=ctx,
        )
        inst._execute_pack_plan(
            plan, ctx, target=target, scope_root=target, global_dirs=[],
            plat_dirs=plat, skill_filter=None, force=True,
        )

        dest = target / ".claude" / "hooks"
        assert (dest / "gateway.sh").is_file()
        assert not (dest / "stray.pyc").exists()


class TestSkillIndexBytecode:
    def test_generate_skill_index_writes_no_bytecode(self, tmp_path, monkeypatch):
        target = tmp_path / "ws"
        skills_dir = target / ".opencode" / "skills"
        skill = skills_dir / "fish-brain"
        _write(skill / "SKILL.md", "---\nname: fish-brain\ndescription: hygiene test\n---\n")
        _write(skill / "scripts" / "catalog_query.py", "TRIGGERS = {}\nALIAS_MAP = {}\n")
        # Keep the best-effort market fetch off the network.
        monkeypatch.setattr(inst, "_http_get_json", lambda *args, **kwargs: None)

        # Force the pre-guard condition (bytecode writing enabled) so this test
        # fails if the ``sys.dont_write_bytecode`` guard in ``_generate_skill_index``
        # is removed: without it, exec_module writes
        # ``.../scripts/__pycache__/catalog_query.cpython-*.pyc`` into the target.
        previous = sys.dont_write_bytecode
        sys.dont_write_bytecode = False
        try:
            inst._generate_skill_index(skills_dir, target, {"packs": {}})
        finally:
            sys.dont_write_bytecode = previous

        assert list(target.rglob("__pycache__")) == []
        assert list(target.rglob("*.pyc")) == []
