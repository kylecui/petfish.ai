"""Unit 1b part 2 — remaining write sites, backups, hooks, cleanup.

Contract: decisions D15-D21 in the unit brief.

Covers: agents-rules files (D15), translated instruction files (D16), Claude
hooks + `.claude/settings.json` (D17), backup handling (D18), plugin tuple
registration gated on the file existing (D19), skill_filter last-pack cleanup
(D20), and the zero-residue definition except kept ``*.bak`` backups (D21).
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


def _ctx(target: Path, registry: dict | None = None, force: bool = False):
    return inst.CollisionContext(
        target, registry or {"packs": {}, "version": "2.0"}, "test-pack", force=force
    )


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


def _build_skills_pack(tmp_path: Path, name="extra-test-pack", version="1.0.0"):
    pack = tmp_path / "pack"
    _write(pack / ".opencode" / "skills" / "alpha" / "SKILL.md", "# alpha\n")
    _write(pack / "opencode.example.json", json.dumps({"mcp": {}}) + "\n")
    manifest = {
        "name": name,
        "version": version,
        "description": "extra test pack",
        "skills": ["alpha"],
    }
    _write(pack / "pack-manifest.json", json.dumps(manifest) + "\n")
    return pack, manifest


def _patch_pack(monkeypatch, pack: Path) -> None:
    monkeypatch.setattr(inst, "find_pack_dir_enhanced", lambda *a, **k: pack)
    monkeypatch.setattr(inst, "find_pack_dir", lambda *a, **k: pack)


def _install(monkeypatch, pack, target, plat, registry=None, force=False):
    _patch_pack(monkeypatch, pack)
    registry = registry or {"packs": {}, "version": "2.0"}
    ok = inst.install_single_pack(
        "extra-test-pack",
        target,
        plat,
        force,
        target / ".opencode" / "installed-packs.json",
        registry,
        plat_name="opencode",
        platforms_data=None,
    )
    return ok, registry


def _persist(target: Path, registry: dict) -> None:
    inst.save_registry(target / ".opencode" / "installed-packs.json", registry)


def _claude_plat(target: Path) -> dict:
    return {
        "skills_dir": target / ".claude" / "skills",
        "commands_dir": target / ".claude" / "commands",
        "agents_dir": target / ".claude" / "agents",
        "config_file": str(target / ".claude" / "settings.json"),
        "instructions_file": "CLAUDE.md",
    }


def _plan_pack(pack, target, plat, manifest, pack_name, *, force=False, plat_name="opencode"):
    ctx = inst.CollisionContext(
        target, {"packs": {}, "version": "2.0"}, pack_name, force=force
    )
    plan = inst._plan_pack_ops(
        pack_dir=pack,
        target=target,
        plat_dirs=plat,
        manifest=manifest,
        pack_name=pack_name,
        plat_name=plat_name,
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
    return ctx


# ---------------------------------------------------------------------------
# D15 — agents-rules files
# ---------------------------------------------------------------------------


class TestRulesFiles:
    def test_rules_file_uses_policy_and_writes_no_bak(self, tmp_path):
        target, plat = _ws(tmp_path)
        pack, manifest = _build_skills_pack(
            tmp_path, name="petfish-companion-skill"
        )
        _write(
            pack / "AGENTS.md",
            "<!-- BEGIN pack: petfish-companion-skill -->\n# rules\n"
            "<!-- END pack: petfish-companion-skill -->\n",
        )

        ctx = _plan_pack(
            pack, target, plat, manifest, "petfish-companion-skill"
        )

        dest = target / ".opencode" / "agents-rules" / "petfish-companion.md"
        assert dest.read_text(encoding="utf-8") == "# rules\n"
        assert ".opencode/agents-rules/petfish-companion.md" in ctx.files
        assert list(dest.parent.glob("*.bak")) == []

    def test_unowned_differing_rules_file_skipped_then_force(self, tmp_path, capsys):
        target, plat = _ws(tmp_path)
        pack, manifest = _build_skills_pack(
            tmp_path, name="petfish-companion-skill"
        )
        _write(
            pack / "AGENTS.md",
            "<!-- BEGIN pack: petfish-companion-skill -->\n# rules\n"
            "<!-- END pack: petfish-companion-skill -->\n",
        )
        dest = target / ".opencode" / "agents-rules" / "petfish-companion.md"
        _write(dest, "# USER\n")

        ctx = _plan_pack(
            pack, target, plat, manifest, "petfish-companion-skill", force=False
        )

        assert dest.read_text(encoding="utf-8") == "# USER\n"
        assert ".opencode/agents-rules/petfish-companion.md" not in ctx.files
        assert "already exists" in capsys.readouterr().err

        ctx_force = _plan_pack(
            pack, target, plat, manifest, "petfish-companion-skill", force=True
        )
        assert dest.read_text(encoding="utf-8") == "# rules\n"
        assert ".opencode/agents-rules/petfish-companion.md" in ctx_force.files

    def test_extra_agents_rules_use_policy(self, tmp_path):
        pack = tmp_path / "pack"
        _write(pack / ".opencode" / "agents-rules" / "extra.md", "# extra\n")
        manifest = {
            "name": "petfish-companion-skill",
            "version": "1.0.0",
            "skills": [],
            "commands": [],
            "agents": [],
            "plugins": [],
        }
        target, plat = _ws(tmp_path)

        ctx = _plan_pack(
            pack, target, plat, manifest, "petfish-companion-skill"
        )

        dest = target / ".opencode" / "agents-rules" / "extra.md"
        assert dest.read_text(encoding="utf-8") == "# extra\n"
        assert ".opencode/agents-rules/extra.md" in ctx.files


# ---------------------------------------------------------------------------
# D16 — translated instruction files
# ---------------------------------------------------------------------------

_PLATFORMS = {
    "platforms": {
        "claude": {
            "instructions_translation": {"method": "rename_with_header", "target": "CLAUDE.md"}
        }
    }
}


class TestTranslateInstructions:
    def test_translate_writes_and_records(self, tmp_path):
        target, _plat = _ws(tmp_path)
        src = tmp_path / "AGENTS.md"
        _write(src, "# base\n")
        ctx = _ctx(target)

        inst.translate_instructions(src, target, "claude", _PLATFORMS, False, ctx=ctx)

        dest = target / "CLAUDE.md"
        assert dest.is_file()
        assert "PEtFiSh Agent Instructions" in dest.read_text(encoding="utf-8")
        assert "CLAUDE.md" in ctx.files

    def test_unowned_differing_translation_skipped_then_force(self, tmp_path):
        target, _plat = _ws(tmp_path)
        src = tmp_path / "AGENTS.md"
        _write(src, "# base\n")
        dest = target / "CLAUDE.md"
        _write(dest, "USER FILE\n")

        ctx = _ctx(target)
        inst.translate_instructions(src, target, "claude", _PLATFORMS, False, ctx=ctx)
        assert dest.read_text(encoding="utf-8") == "USER FILE\n"
        assert "CLAUDE.md" not in ctx.files

        ctx_force = _ctx(target, force=True)
        inst.translate_instructions(src, target, "claude", _PLATFORMS, True, ctx=ctx_force)
        assert "PEtFiSh Agent Instructions" in dest.read_text(encoding="utf-8")
        assert "CLAUDE.md" in ctx_force.files


# ---------------------------------------------------------------------------
# D17 — Claude hooks
# ---------------------------------------------------------------------------


def _hook_pack(tmp_path: Path) -> Path:
    pack = tmp_path / "pack"
    _write(pack / ".claude" / "hooks" / "gw.sh", "#!/bin/sh\necho gw\n")
    return pack


class TestClaudeHooks:
    def _manifest(self):
        return {
            "name": "hook-pack",
            "version": "1.0.0",
            "skills": [],
            "commands": [],
            "agents": [],
            "plugins": [],
        }

    def test_hooks_policy_records_files_and_settings_entries(self, tmp_path):
        pack = _hook_pack(tmp_path)
        target, _plat = _ws(tmp_path)
        settings = target / ".claude" / "settings.json"
        _write(settings, '{"hooks": {}}\n')

        ctx = _plan_pack(
            pack, target, _claude_plat(target), self._manifest(),
            "hook-pack", plat_name="claude",
        )

        hook = target / ".claude" / "hooks" / "gw.sh"
        assert hook.is_file()
        assert ".claude/hooks/gw.sh" in ctx.files
        assert ctx.hooks_added
        data = json.loads(settings.read_text(encoding="utf-8"))
        assert "UserPromptSubmit" in data["hooks"]
        # Backup is a safety artifact: created, but never recorded in files.
        assert len(list((target / ".claude").glob("settings.json.*.bak"))) == 1
        assert not any("settings.json." in f for f in ctx.files)

    def test_hook_merge_is_idempotent(self, tmp_path):
        pack = _hook_pack(tmp_path)
        target, _plat = _ws(tmp_path)
        _plan_pack(
            pack, target, _claude_plat(target), self._manifest(),
            "hook-pack", plat_name="claude",
        )

        ctx2 = _ctx(target)
        inst.merge_claude_hooks(target / ".claude" / "settings.json", ctx=ctx2)

        assert ctx2.hooks_added == []

    def test_unowned_differing_hook_skipped_without_force(self, tmp_path, capsys):
        pack = _hook_pack(tmp_path)
        target, _plat = _ws(tmp_path)
        hook = target / ".claude" / "hooks" / "gw.sh"
        _write(hook, "USER HOOK\n")

        ctx = _plan_pack(
            pack, target, _claude_plat(target), self._manifest(),
            "hook-pack", plat_name="claude", force=False,
        )

        assert hook.read_text(encoding="utf-8") == "USER HOOK\n"
        assert ".claude/hooks/gw.sh" not in ctx.files
        assert "already exists" in capsys.readouterr().err

    def test_uninstall_removes_only_recorded_hook_entries(self, tmp_path, monkeypatch):
        pack, _ = _build_skills_pack(tmp_path)
        target, plat = _ws(tmp_path)
        settings = target / ".claude" / "settings.json"
        _write(
            settings,
            json.dumps(
                {
                    "hooks": {
                        "UserPromptSubmit": [
                            {"hooks": [{"type": "command", "command": "bash ours.sh"}]},
                            {"hooks": [{"type": "command", "command": "bash user.sh"}]},
                        ]
                    }
                }
            )
            + "\n",
        )
        hook_file = target / ".claude" / "hooks" / "gw.sh"
        _write(hook_file, "#!/bin/sh\n")
        registry = {
            "packs": {
                "extra-test-pack": {
                    "version": "1.0.0",
                    "files": [".claude/hooks/gw.sh"],
                    "hooks_added": [
                        {"event": "UserPromptSubmit", "command": "bash ours.sh"}
                    ],
                }
            },
            "version": "2.0",
        }
        _persist(target, registry)
        _patch_pack(monkeypatch, pack)

        inst.uninstall_pack(
            "extra-test-pack", target, plat, {}, inst.SCRIPT_ROOT, offline=True
        )

        assert not hook_file.exists()
        data = json.loads(settings.read_text(encoding="utf-8"))
        commands = [
            h.get("command")
            for g in data.get("hooks", {}).get("UserPromptSubmit", [])
            for h in g.get("hooks", [])
        ]
        assert "bash ours.sh" not in commands
        assert "bash user.sh" in commands


# ---------------------------------------------------------------------------
# D18 — backups
# ---------------------------------------------------------------------------


class TestBackups:
    def test_backup_not_recorded_and_pruned_to_three(self, tmp_path):
        target, _plat = _ws(tmp_path)
        cfg = target / "opencode.json"
        _write(cfg, '{"a": 1}\n')

        for i in range(5):
            ctx = _ctx(target)
            inst._write_config(cfg, {"a": i + 2}, ctx)
            assert not any("opencode.json." in f for f in ctx.files)

        backups = sorted(target.glob("opencode.json.*.bak"))
        assert len(backups) == 3


# ---------------------------------------------------------------------------
# D19 — plugin tuple registration requires the file to exist
# ---------------------------------------------------------------------------


class TestPluginRegistration:
    def test_missing_plugin_file_is_not_registered(self, tmp_path):
        target, _plat = _ws(tmp_path)
        cfg = target / "opencode.json"
        _write(cfg, '{"plugin": []}\n')
        _write(target / ".opencode" / "plugin" / "present.ts", "//\n")

        added = inst.register_plugins_in_config(
            cfg,
            [".opencode/plugin/present.ts", ".opencode/plugin/missing.ts"],
            target_root=target,
        )

        assert added == [".opencode/plugin/present.ts"]
        data = json.loads(cfg.read_text(encoding="utf-8"))
        assert data["plugin"] == [".opencode/plugin/present.ts"]

    def test_legacy_hardcoded_tuples_filtered_by_existence(self, tmp_path):
        target, _plat = _ws(tmp_path)
        cfg = target / "opencode.json"
        _write(cfg, '{"plugin": []}\n')
        _write(target / ".opencode" / "plugin" / "system-prompt-rules.ts", "//\n")

        added = inst.register_plugin_in_config(
            cfg, "petfish-companion-skill", target_root=target
        )

        targets = [a[0] if isinstance(a, list) else a for a in added]
        assert targets == [".opencode/plugin/system-prompt-rules.ts"]


# ---------------------------------------------------------------------------
# D20 — skill_filter last-pack cleanup
# ---------------------------------------------------------------------------


class TestSkillFilterCleanup:
    def test_last_skill_removal_cleans_config_registry_and_index(
        self, tmp_path, monkeypatch
    ):
        pack, _manifest = _build_skills_pack(tmp_path)
        target, plat = _ws(tmp_path)
        ok, registry = _install(monkeypatch, pack, target, plat)
        assert ok is True
        _persist(target, registry)

        inst.uninstall_pack(
            "extra-test-pack",
            target,
            plat,
            {},
            inst.SCRIPT_ROOT,
            offline=True,
            skill_filter=["alpha"],
        )

        assert not (target / ".opencode" / "installed-packs.json").exists()
        assert not (target / ".opencode" / "skill-index.json").exists()
        assert not (target / "opencode.json").exists()
        assert list(target.rglob("*")) == []


# ---------------------------------------------------------------------------
# D21 — zero residue, only kept backups remain
# ---------------------------------------------------------------------------


class TestZeroResidue:
    def test_uninstall_leaves_only_backup_and_reports_it(
        self, tmp_path, monkeypatch, capsys
    ):
        pack, _manifest = _build_skills_pack(tmp_path)
        target, plat = _ws(tmp_path)
        cfg = target / "opencode.json"
        _write(cfg, '{"mcp": {}}\n')  # pre-existing -> forces a backup

        ok, registry = _install(monkeypatch, pack, target, plat)
        assert ok is True
        _persist(target, registry)

        inst.uninstall_pack(
            "extra-test-pack", target, plat, {}, inst.SCRIPT_ROOT, offline=True
        )

        remaining = sorted(p.relative_to(target).as_posix() for p in target.rglob("*"))
        # D31: a pre-existing config is never deleted (only its installer-added
        # entries are reverted); the timestamped backup is kept and reported.
        assert "opencode.json" in remaining
        assert any(r.endswith(".bak") for r in remaining), remaining
        assert all(r == "opencode.json" or r.endswith(".bak") for r in remaining), remaining
        assert json.loads(cfg.read_text(encoding="utf-8")) == {"mcp": {}}
        err = capsys.readouterr().err
        kept_lines = [ln for ln in err.splitlines() if "kept backup" in ln]
        assert len(kept_lines) == 1
        assert ".bak" in kept_lines[0]


# ---------------------------------------------------------------------------
# Batch R1 — data-loss regressions (D31/D32/D33)
# ---------------------------------------------------------------------------


def _run_main(monkeypatch, argv: list[str]) -> int:
    monkeypatch.setattr(sys, "argv", ["install.py", *argv])
    return inst.main()


def _build_config_pack(tmp_path: Path, example: dict):
    pack, manifest = _build_skills_pack(tmp_path)
    _write(pack / "opencode.example.json", json.dumps(example) + "\n")
    return pack, manifest


class TestR1RulesFile:
    def test_unowned_differing_l1_rules_survives_install_then_uninstall(
        self, tmp_path, monkeypatch
    ):
        monkeypatch.setitem(inst.L1_PACK_MAP, "r1-l1-pack", "r1-rules.md")
        pack, _manifest = _build_skills_pack(tmp_path, name="r1-l1-pack")
        _write(
            pack / "AGENTS.md",
            "<!-- BEGIN pack: r1-l1-pack -->\n# rules v1\n"
            "<!-- END pack: r1-l1-pack -->\n",
        )
        target, _plat = _ws(tmp_path)
        rules = target / ".opencode" / "agents-rules" / "r1-rules.md"
        _write(rules, "USER RULES\n")
        import hashlib

        user_hash = hashlib.sha256(rules.read_bytes()).hexdigest()
        _patch_pack(monkeypatch, pack)

        code = _run_main(
            monkeypatch,
            ["--pack", "r1-l1-pack", "--target", str(target), "--offline"],
        )
        assert code == 0

        code = _run_main(
            monkeypatch,
            ["--pack", "r1-l1-pack", "--target", str(target), "--uninstall", "--offline"],
        )
        assert code == 0
        assert rules.is_file(), "unowned differing rules file must survive uninstall"
        assert hashlib.sha256(rules.read_bytes()).hexdigest() == user_hash


class TestR1ConfigJournal:
    def test_preexisting_empty_config_survives_uninstall(
        self, tmp_path, monkeypatch
    ):
        pack, _manifest = _build_skills_pack(tmp_path)
        target, _plat = _ws(tmp_path)
        cfg = target / "opencode.json"
        _write(cfg, "{}\n")
        _patch_pack(monkeypatch, pack)

        assert _run_main(
            monkeypatch, ["--pack", "extra-test-pack", "--target", str(target), "--offline"]
        ) == 0
        assert _run_main(
            monkeypatch,
            ["--pack", "extra-test-pack", "--target", str(target), "--uninstall", "--offline"],
        ) == 0

        assert cfg.is_file(), "a pre-existing config file must never be deleted"
        assert json.loads(cfg.read_text(encoding="utf-8")) == {}

    def test_preexisting_permission_allow_survives_uninstall(
        self, tmp_path, monkeypatch
    ):
        example = {
            "mcp": {},
            "permission": {
                "skill": {"allow": ["petfish-added"], "deny": ["petfish-deny"]}
            },
        }
        pack, _manifest = _build_config_pack(tmp_path, example)
        target, _plat = _ws(tmp_path)
        cfg = target / "opencode.json"
        _write(
            cfg,
            json.dumps(
                {"permission": {"skill": {"allow": ["user-own-tool"]}}}
            )
            + "\n",
        )
        _patch_pack(monkeypatch, pack)

        assert _run_main(
            monkeypatch, ["--pack", "extra-test-pack", "--target", str(target), "--offline"]
        ) == 0
        data = json.loads(cfg.read_text(encoding="utf-8"))
        # The pre-existing list is topped up? The installer only adds `deny`.
        assert data["permission"]["skill"]["allow"] == ["user-own-tool"]
        assert data["permission"]["skill"].get("deny") == ["petfish-deny"]

        assert _run_main(
            monkeypatch,
            ["--pack", "extra-test-pack", "--target", str(target), "--uninstall", "--offline"],
        ) == 0
        data = json.loads(cfg.read_text(encoding="utf-8"))
        assert data == {
            "permission": {"skill": {"allow": ["user-own-tool"]}}
        }


class TestR1SkillFilter:
    def test_unknown_skill_exits_1_and_removes_nothing(self, tmp_path, monkeypatch):
        pack, _manifest = _build_skills_pack(tmp_path, name="extra-test-pack")
        # Two skills: alpha + beta.
        _write(pack / ".opencode" / "skills" / "beta" / "SKILL.md", "# beta\n")
        manifest = json.loads((pack / "pack-manifest.json").read_text(encoding="utf-8"))
        manifest["skills"] = ["alpha", "beta"]
        _write(pack / "pack-manifest.json", json.dumps(manifest) + "\n")
        target, _plat = _ws(tmp_path)
        _patch_pack(monkeypatch, pack)

        assert _run_main(
            monkeypatch, ["--pack", "extra-test-pack", "--target", str(target), "--offline"]
        ) == 0

        code = _run_main(
            monkeypatch,
            [
                "--pack", "extra-test-pack", "--target", str(target),
                "--uninstall", "--skill", "ghost", "--offline",
            ],
        )

        assert code == 1
        assert (target / ".opencode" / "skills" / "alpha" / "SKILL.md").is_file()
        assert (target / ".opencode" / "skills" / "beta" / "SKILL.md").is_file()
        assert (target / ".opencode" / "installed-packs.json").is_file()

    def test_removing_all_listed_skills_runs_full_uninstall(
        self, tmp_path, monkeypatch
    ):
        pack, _manifest = _build_skills_pack(tmp_path, name="extra-test-pack")
        _write(pack / ".opencode" / "skills" / "beta" / "SKILL.md", "# beta\n")
        manifest = json.loads((pack / "pack-manifest.json").read_text(encoding="utf-8"))
        manifest["skills"] = ["alpha", "beta"]
        _write(pack / "pack-manifest.json", json.dumps(manifest) + "\n")
        target, _plat = _ws(tmp_path)
        _patch_pack(monkeypatch, pack)

        assert _run_main(
            monkeypatch, ["--pack", "extra-test-pack", "--target", str(target), "--offline"]
        ) == 0

        code = _run_main(
            monkeypatch,
            [
                "--pack", "extra-test-pack", "--target", str(target),
                "--uninstall", "--skill", "alpha", "--skill", "beta", "--offline",
            ],
        )

        assert code == 0
        assert list(target.rglob("*")) == []
