"""Pack plugin channel (#289) — install, register, dedup, uninstall reversal.

Covers the pack-manifest `plugins` array end to end at the unit level:
payload copy, opencode.json registration (idempotent, legacy-tuple-aware),
registry recording, and removal.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import install as inst


@pytest.fixture
def fake_pack(tmp_path: Path) -> "tuple[Path, dict]":
    """A minimal pack payload with two plugin files."""
    pack = tmp_path / "pack"
    plugin_dir = pack / ".opencode" / "plugin"
    plugin_dir.mkdir(parents=True)
    (plugin_dir / "alpha.ts").write_text("// alpha\n", encoding="utf-8")
    (plugin_dir / "beta.ts").write_text("// beta\n", encoding="utf-8")
    manifest = {
        "name": "fake-pack",
        "version": "1.0.0",
        "description": "test pack",
        "plugins": [
            ".opencode/plugin/alpha.ts",
            {
                "source": ".opencode/plugin/beta.ts",
                "target": ".opencode/plugin/beta.ts",
                "options": {"enabled": True},
            },
        ],
        "plugin_count": 2,
    }
    return pack, manifest


@pytest.fixture
def workspace(tmp_path: Path) -> "tuple[Path, Path, dict]":
    """A fake install workspace: target dir + opencode.json + plat_dirs."""
    target = tmp_path / "ws"
    target.mkdir()
    config_file = target / "opencode.json"
    config_file.write_text('{\n  "plugin": []\n}\n', encoding="utf-8")
    plat_dirs = {"config_file": str(config_file)}
    return target, config_file, plat_dirs


def _plan_plugins(pack, manifest, target, plat_dirs, force=False, ctx=None):
    """Drive the D49 plan (the production plugin channel) for a plugin pack."""
    ctx = ctx or inst.CollisionContext(
        target,
        {"packs": {}, "version": "2.0"},
        manifest.get("name", "fake-pack"),
        force=force,
    )
    plan = inst._plan_pack_ops(
        pack_dir=pack,
        target=target,
        plat_dirs=plat_dirs,
        manifest=manifest,
        pack_name=manifest.get("name", "fake-pack"),
        plat_name="opencode",
        platforms_data=None,
        use_global=False,
        skill_filter=None,
        force=force,
        ctx=ctx,
    )
    inst._execute_pack_plan(
        plan,
        ctx,
        target=target,
        scope_root=target,
        global_dirs=[],
        plat_dirs=plat_dirs,
        skill_filter=None,
        force=force,
    )
    return ctx


def _registered(ctx) -> "list[str]":
    return [e[0] if isinstance(e, list) else e for e in ctx.plugins_added]


def _owned_assets(ctx) -> "list[str]":
    return [p for p in ctx.files if "/plugin/lib/" in p]


class TestInstallPackPlugins:
    def test_copies_files_and_registers(self, fake_pack, workspace):
        pack, manifest = fake_pack
        target, config_file, plat_dirs = workspace

        ctx = _plan_plugins(pack, manifest, target, plat_dirs, force=True)
        installed = _registered(ctx)

        assert installed == [
            ".opencode/plugin/alpha.ts",
            ".opencode/plugin/beta.ts",
        ]
        assert (target / ".opencode" / "plugin" / "alpha.ts").is_file()
        assert (target / ".opencode" / "plugin" / "beta.ts").is_file()

        data = json.loads(config_file.read_text(encoding="utf-8"))
        assert ".opencode/plugin/alpha.ts" in data["plugin"]
        beta_tuple = next(
            e for e in data["plugin"] if isinstance(e, list) and e[0] == ".opencode/plugin/beta.ts"
        )
        assert beta_tuple[1] == {"enabled": True}

    def test_empty_manifest_plugins_is_noop(self, fake_pack, workspace):
        pack, manifest = fake_pack
        manifest["plugins"] = []
        target, config_file, plat_dirs = workspace

        ctx = _plan_plugins(pack, manifest, target, plat_dirs, force=True)
        assert _registered(ctx) == []
        data = json.loads(config_file.read_text(encoding="utf-8"))
        assert data["plugin"] == []

    def test_missing_source_is_rejected_by_preflight(self, fake_pack, workspace):
        pack, manifest = fake_pack
        manifest["plugins"] = [
            ".opencode/plugin/ghost.ts",
            ".opencode/plugin/alpha.ts",
        ]
        target, _config_file, plat_dirs = workspace
        ctx = inst.CollisionContext(
            target, {"packs": {}, "version": "2.0"}, "fake-pack"
        )
        plan = inst._plan_pack_ops(
            pack_dir=pack, target=target, plat_dirs=plat_dirs, manifest=manifest,
            pack_name="fake-pack", plat_name="opencode", platforms_data=None,
            use_global=False, skill_filter=None, force=False, ctx=ctx,
        )
        findings = inst._preflight_pack_plan(
            plan, ctx, target=target, scope_root=target,
            global_dirs=[], plat_dirs=plat_dirs,
        )
        assert any("ghost.ts" in f for f in findings)

    def test_reinstall_does_not_duplicate_registration(self, fake_pack, workspace):
        pack, manifest = fake_pack
        target, config_file, plat_dirs = workspace

        _plan_plugins(pack, manifest, target, plat_dirs, force=True)
        _plan_plugins(pack, manifest, target, plat_dirs, force=True)

        data = json.loads(config_file.read_text(encoding="utf-8"))
        paths = [
            e[0] if isinstance(e, list) else e for e in data["plugin"]
        ]
        assert len(paths) == len(set(paths))

    def test_legacy_tuple_wins_over_plain_string(self, fake_pack, workspace):
        pack, manifest = fake_pack
        target, config_file, plat_dirs = workspace
        # Pre-seed a legacy [path, options] registration for alpha
        config_file.write_text(
            json.dumps(
                {
                    "plugin": [
                        [".opencode/plugin/alpha.ts", {"mode": "all"}],
                    ]
                }
            ),
            encoding="utf-8",
        )

        _plan_plugins(pack, manifest, target, plat_dirs, force=True)

        data = json.loads(config_file.read_text(encoding="utf-8"))
        alpha_entries = [
            e for e in data["plugin"]
            if e == ".opencode/plugin/alpha.ts"
            or (isinstance(e, list) and e[0] == ".opencode/plugin/alpha.ts")
        ]
        assert alpha_entries == [[".opencode/plugin/alpha.ts", {"mode": "all"}]]


class TestRemovePluginsFromConfig:
    def test_removes_matching_keeps_others(self, fake_pack, workspace):
        pack, manifest = fake_pack
        target, config_file, plat_dirs = workspace
        _plan_plugins(pack, manifest, target, plat_dirs, force=True)
        # An unrelated registration that must survive removal
        inst.register_plugins_in_config(
            config_file, [".opencode/plugin/unrelated.ts"]
        )

        inst.remove_plugins_from_config(
            config_file,
            [".opencode/plugin/alpha.ts", ".opencode/plugin/beta.ts"],
        )

        data = json.loads(config_file.read_text(encoding="utf-8"))
        assert data["plugin"] == [".opencode/plugin/unrelated.ts"]

    def test_noop_when_config_missing(self, tmp_path):
        inst.remove_plugins_from_config(tmp_path / "absent.json", ["x.ts"])


class TestRegistryRecordsPlugins:
    def test_update_registry_writes_plugins_and_count(self, fake_pack):
        _pack, manifest = fake_pack
        registry = {"packs": {}, "version": "2.0"}

        inst.update_registry(
            registry,
            "fake-pack",
            manifest,
            ["some-skill"],
            [],
            [],
            installed_plugins=[".opencode/plugin/alpha.ts", ".opencode/plugin/beta.ts"],
        )

        entry = registry["packs"]["fake-pack"]
        assert entry["plugins"] == [
            ".opencode/plugin/alpha.ts",
            ".opencode/plugin/beta.ts",
        ]
        assert entry["plugin_count"] == 2

    def test_update_registry_defaults_to_empty(self, fake_pack):
        _pack, manifest = fake_pack
        manifest = {k: v for k, v in manifest.items() if k != "plugin_count"}
        registry = {"packs": {}, "version": "2.0"}

        inst.update_registry(registry, "fake-pack", manifest, [], [], [])

        entry = registry["packs"]["fake-pack"]
        assert entry["plugins"] == []
        assert entry["plugin_count"] == 0

    def test_update_registry_manifest_count_wins(self, fake_pack):
        """plugin_count follows the skill_count convention: manifest value wins."""
        _pack, manifest = fake_pack
        registry = {"packs": {}, "version": "2.0"}

        inst.update_registry(registry, "fake-pack", manifest, [], [], [])

        assert registry["packs"]["fake-pack"]["plugin_count"] == manifest["plugin_count"]


# ---------------------------------------------------------------------------
# R1 — plugin runtime assets (lib/) and ownership
# ---------------------------------------------------------------------------


def _write(path: Path, data: str = "x\n") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data, encoding="utf-8")


def _plugin_manifest(entries) -> dict:
    return {
        "name": "asset-pack",
        "version": "1.0.0",
        "description": "asset test pack",
        "plugins": entries,
    }


def _registered_paths(config_file: Path) -> "list[str]":
    data = json.loads(config_file.read_text(encoding="utf-8"))
    out = []
    for e in data.get("plugin", []):
        out.append(e[0] if isinstance(e, list) else e)
    return out


class TestPluginAssets:
    def _pack_with_lib(self, tmp_path: Path):
        pack = tmp_path / "pack"
        plug = pack / ".opencode" / "plugin"
        _write(plug / "governance.ts", "// gov\nimport './lib/charter'\n")
        _write(plug / "epistemic.ts", "// epi\n")
        _write(plug / "lib" / "charter.ts", "export const CHARTER = 1\n")
        _write(plug / "lib" / "nested" / "deep.ts", "export const D = 2\n")
        _write(plug / "lib" / "taxonomy.json", '{"a": 1}\n')
        _write(plug / "lib" / "policy.test.ts", "// test\n")
        _write(plug / "lib" / "x.spec.ts", "// spec\n")
        _write(plug / "lib" / "y.test.mjs", "// test\n")
        _write(plug / "lib" / "z.test.js", "// test\n")
        manifest = _plugin_manifest(
            [
                {
                    "source": ".opencode/plugin/governance.ts",
                    "target": ".opencode/plugin/governance.ts",
                    "options": {"enabled": True},
                },
                {
                    "source": ".opencode/plugin/epistemic.ts",
                    "target": ".opencode/plugin/epistemic.ts",
                },
            ]
        )
        target = tmp_path / "ws"
        target.mkdir()
        cfg = target / "opencode.json"
        cfg.write_text('{"plugin": []}\n', encoding="utf-8")
        plat = {"config_file": str(cfg)}
        return pack, manifest, target, cfg, plat

    def test_copies_nested_lib_and_non_ts_assets_byte_for_byte(self, tmp_path):
        pack, manifest, target, cfg, plat = self._pack_with_lib(tmp_path)

        ctx = _plan_plugins(pack, manifest, target, plat, force=True)
        registered = _registered(ctx)

        assert registered == [
            ".opencode/plugin/governance.ts",
            ".opencode/plugin/epistemic.ts",
        ]
        lib = target / ".opencode" / "plugin" / "lib"
        assert (lib / "charter.ts").read_bytes() == (
            pack / ".opencode" / "plugin" / "lib" / "charter.ts"
        ).read_bytes()
        assert (lib / "nested" / "deep.ts").read_bytes() == (
            pack / ".opencode" / "plugin" / "lib" / "nested" / "deep.ts"
        ).read_bytes()
        assert (lib / "taxonomy.json").read_bytes() == (
            pack / ".opencode" / "plugin" / "lib" / "taxonomy.json"
        ).read_bytes()

    def test_excludes_test_files_and_v2_free(self, tmp_path):
        pack, manifest, target, _cfg, plat = self._pack_with_lib(tmp_path)

        _plan_plugins(pack, manifest, target, plat, force=True)

        lib = target / ".opencode" / "plugin" / "lib"
        for name in ("policy.test.ts", "x.spec.ts", "y.test.mjs", "z.test.js"):
            assert not (lib / name).exists(), f"{name} must be excluded"

    def test_assets_never_registered_as_plugins(self, tmp_path):
        pack, manifest, target, cfg, plat = self._pack_with_lib(tmp_path)

        ctx = _plan_plugins(pack, manifest, target, plat, force=True)
        registered = _registered(ctx)

        assert all("/lib/" not in p.replace("\\", "/") for p in registered)
        assert _registered_paths(cfg) == registered
        assert all(
            "/lib/" not in p.replace("\\", "/") for p in _registered_paths(cfg)
        )

    def test_shared_lib_copied_once_and_owned_once(self, tmp_path):
        pack, manifest, target, _cfg, plat = self._pack_with_lib(tmp_path)

        ctx = _plan_plugins(pack, manifest, target, plat, force=True)
        owned = _owned_assets(ctx)

        assert len(owned) == len(set(owned)), f"duplicate asset ownership: {owned}"
        assert set(owned) == {
            ".opencode/plugin/lib/charter.ts",
            ".opencode/plugin/lib/nested/deep.ts",
            ".opencode/plugin/lib/taxonomy.json",
        }

    def test_unowned_required_asset_blocks_the_pack(self, tmp_path):
        pack, manifest, target, _cfg, plat = self._pack_with_lib(tmp_path)
        sentinel = target / ".opencode" / "plugin" / "lib" / "charter.ts"
        _write(sentinel, "// USER SENTINEL\n")
        ctx = inst.CollisionContext(
            target, {"packs": {}, "version": "2.0"}, "asset-pack", force=False
        )
        plan = inst._plan_pack_ops(
            pack_dir=pack, target=target, plat_dirs=plat, manifest=manifest,
            pack_name="asset-pack", plat_name="opencode", platforms_data=None,
            use_global=False, skill_filter=None, force=False, ctx=ctx,
        )
        findings = inst._preflight_pack_plan(
            plan, ctx, target=target, scope_root=target,
            global_dirs=[], plat_dirs=plat,
        )

        assert any("charter.ts" in finding for finding in findings)
        assert sentinel.read_text(encoding="utf-8") == "// USER SENTINEL\n"
        assert not (target / ".opencode" / "plugin" / "governance.ts").exists()

    def test_force_replaces_existing_asset_and_owns_it(self, tmp_path):
        pack, manifest, target, _cfg, plat = self._pack_with_lib(tmp_path)
        sentinel = target / ".opencode" / "plugin" / "lib" / "charter.ts"
        _write(sentinel, "// USER SENTINEL\n")

        ctx = _plan_plugins(pack, manifest, target, plat, force=True)
        owned = _owned_assets(ctx)

        assert sentinel.read_bytes() == (
            pack / ".opencode" / "plugin" / "lib" / "charter.ts"
        ).read_bytes()
        assert ".opencode/plugin/lib/charter.ts" in owned

    def test_registry_records_plugin_assets(self, tmp_path):
        pack, manifest, target, _cfg, plat = self._pack_with_lib(tmp_path)
        ctx = _plan_plugins(pack, manifest, target, plat, force=True)
        registered = _registered(ctx)
        owned = _owned_assets(ctx)
        registry = {"packs": {}, "version": "2.0"}

        inst.update_registry(
            registry,
            "asset-pack",
            manifest,
            [],
            [],
            [],
            installed_plugins=registered,
            installed_plugin_assets=owned,
        )

        entry = registry["packs"]["asset-pack"]
        assert set(entry["plugin_assets"]) == {
            ".opencode/plugin/lib/charter.ts",
            ".opencode/plugin/lib/nested/deep.ts",
            ".opencode/plugin/lib/taxonomy.json",
        }
        assert all("/lib/" not in p.replace("\\", "/") for p in entry["plugins"])


# ---------------------------------------------------------------------------
# R2 follow-up — legacy lib copy is conditional on what legacy actually ships
# ---------------------------------------------------------------------------


def _companion_like(tmp_path: Path):
    """A synthetic companion-like pack plus a repo lib/plugin tree.

    The repo ships ``system-prompt-rules.ts`` (no ``./lib/`` import) and the
    manifest owns ``companion-gateway.ts`` + ``custom.ts``; only ``custom.ts``
    imports ``./lib/``. Legacy must therefore copy the rules entrypoint but no
    lib, leaving the manifest channel to copy and own the lib tree.
    """
    repo = tmp_path / "repo"
    lp = repo / "lib" / "plugin"
    _write(lp / "system-prompt-rules.ts", "// rules\nexport const R = 1\n")
    _write(lp / "companion-gateway.ts", "// gateway\nexport const G = 1\n")
    _write(lp / "custom.ts", 'import { C } from "./lib/charter"\nexport const X = C\n')
    _write(lp / "lib" / "charter.ts", "// repo charter\n")
    _write(lp / "lib" / "taxonomy.json", '{"repo": 1}\n')
    _write(lp / "lib" / "policy.test.ts", "// test\n")

    pack = tmp_path / "pack"
    pp = pack / ".opencode" / "plugin"
    _write(pp / "companion-gateway.ts", "// pack gateway\n")
    _write(pp / "custom.ts", 'import { C } from "./lib/charter"\nexport const X = C\n')
    _write(pp / "lib" / "charter.ts", "// pack charter\n")
    _write(pp / "lib" / "taxonomy.json", '{"pack": 1}\n')
    manifest = {
        "name": "petfish-companion-skill",
        "version": "9.9.9",
        "description": "synthetic companion-like pack",
        "plugins": [
            ".opencode/plugin/companion-gateway.ts",
            ".opencode/plugin/custom.ts",
        ],
        "skills": [],
        "agents": [],
    }
    (pack / "pack-manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    target = tmp_path / "ws"
    target.mkdir()
    cfg = target / "opencode.json"
    cfg.write_text('{"plugin": []}\n', encoding="utf-8")
    plat = {
        "skills_dir": target / ".opencode" / "skills",
        "commands_dir": target / ".opencode" / "commands",
        "agents_dir": target / ".opencode" / "agents",
        "config_file": str(cfg),
        "instructions_file": None,
    }
    reg_path = target / ".opencode" / "installed-packs.json"
    registry = {"packs": {}, "version": "2.0"}
    return repo, pack, target, plat, reg_path, registry


def _install_companion_like(monkeypatch, repo, pack, target, plat, reg_path, registry):
    monkeypatch.setattr(inst, "SCRIPT_ROOT", repo)
    monkeypatch.setattr(inst, "find_pack_dir_enhanced", lambda *a, **k: pack)
    return inst.install_single_pack(
        "petfish-companion-skill", target, plat, False, reg_path, registry
    )


class TestLegacyLibDecision:
    def test_fresh_non_force_companion_like_install_owns_lib(self, tmp_path, monkeypatch):
        repo, pack, target, plat, reg_path, registry = _companion_like(tmp_path)

        ok = _install_companion_like(
            monkeypatch, repo, pack, target, plat, reg_path, registry
        )

        assert ok is True
        entry = registry["packs"]["petfish-companion-skill"]
        expected = {
            ".opencode/plugin/lib/charter.ts",
            ".opencode/plugin/lib/taxonomy.json",
        }
        assert set(entry["plugin_assets"]) == expected
        assert (target / ".opencode" / "plugin" / "lib" / "charter.ts").is_file()

        removed = inst.remove_plugin_assets(
            target, "petfish-companion-skill", entry, registry
        )
        assert removed == len(expected)
        assert not (target / ".opencode" / "plugin" / "lib").exists()

    def test_non_force_reinstall_preserves_ownership_and_uninstall_cleans_lib(
        self, tmp_path, monkeypatch
    ):
        repo, pack, target, plat, reg_path, registry = _companion_like(tmp_path)
        assert _install_companion_like(
            monkeypatch, repo, pack, target, plat, reg_path, registry
        )

        entry = registry["packs"]["petfish-companion-skill"]
        owned = list(entry["plugin_assets"])
        assert owned

        lib_file = target / ".opencode" / "plugin" / "lib" / "charter.ts"
        lib_file.write_text(
            lib_file.read_text(encoding="utf-8") + "// SENTINEL\n", encoding="utf-8"
        )

        assert _install_companion_like(
            monkeypatch, repo, pack, target, plat, reg_path, registry
        )
        entry_after = registry["packs"]["petfish-companion-skill"]
        assert entry_after["plugin_assets"] == owned
        assert "SENTINEL" in lib_file.read_text(encoding="utf-8")

        user_sentinel = target / ".opencode" / "plugin" / "user-plugin.ts"
        _write(user_sentinel, "// user file\n")

        removed = inst.remove_plugin_assets(
            target, "petfish-companion-skill", entry_after, registry
        )
        assert removed == len(set(owned))
        assert not (target / ".opencode" / "plugin" / "lib").exists()
        assert user_sentinel.is_file()


# ---------------------------------------------------------------------------
# R4 — uninstall ownership of plugin assets
# ---------------------------------------------------------------------------


class TestUninstallPluginAssets:
    def test_removes_owned_preserves_unrelated_and_shared(self, tmp_path):
        target = tmp_path / "ws"
        _write(target / ".opencode" / "plugin" / "lib" / "a.ts", "a\n")
        _write(target / ".opencode" / "plugin" / "lib" / "shared.ts", "s\n")
        _write(target / ".opencode" / "plugin" / "lib" / "unrelated.ts", "u\n")
        registry = {
            "packs": {
                "pack-a": {
                    "plugin_assets": [
                        ".opencode/plugin/lib/a.ts",
                        ".opencode/plugin/lib/shared.ts",
                    ]
                },
                "pack-b": {"plugin_assets": [".opencode/plugin/lib/shared.ts"]},
            }
        }

        removed = inst.remove_plugin_assets(
            target, "pack-a", registry["packs"]["pack-a"], registry
        )

        assert removed == 1
        assert not (target / ".opencode" / "plugin" / "lib" / "a.ts").exists()
        assert (target / ".opencode" / "plugin" / "lib" / "shared.ts").is_file()
        assert (target / ".opencode" / "plugin" / "lib" / "unrelated.ts").is_file()

    def test_never_removes_unrecorded_files(self, tmp_path):
        target = tmp_path / "ws"
        _write(target / ".opencode" / "plugin" / "lib" / "keep.ts", "k\n")
        registry = {"packs": {"pack-a": {"plugin_assets": []}}}

        removed = inst.remove_plugin_assets(
            target, "pack-a", registry["packs"]["pack-a"], registry
        )

        assert removed == 0
        assert (target / ".opencode" / "plugin" / "lib" / "keep.ts").is_file()


# ---------------------------------------------------------------------------
# R5 — a pack whose manifest has no `plugins` channel must not install or claim
# a plugin another pack owns through its manifest `plugins` channel.
# ---------------------------------------------------------------------------
_COMPANION_MANIFEST_PLUGINS = (
    "companion-gateway.ts",
    "governance.ts",
    "epistemic.ts",
    "model-router.ts",
)


def _plugin_dir(target: Path) -> Path:
    return target / ".opencode" / "plugin"


def _cross_pack_source_repo(tmp_path: Path) -> Path:
    """A source tree with ``lib/plugin`` and ``packs/{core,optional}`` manifests.

    ``petfish-companion-skill`` owns four plugins through its manifest; ``course``
    and ``init`` declare no ``plugins`` field at all.
    """
    repo = tmp_path / "src_repo"
    for name in _COMPANION_MANIFEST_PLUGINS:
        _write(repo / "lib" / "plugin" / name, f"// {name}\n")
    _write(
        repo / "lib" / "plugin" / "system-prompt-rules.ts",
        'import { inject } from "./lib/inject"\nexport const R = inject\n',
    )
    _write(repo / "lib" / "plugin" / "lib" / "inject.ts", "export const inject = 1\n")

    comp = repo / "packs" / "core" / "petfish-companion-skill"
    _write(
        comp / "pack-manifest.json",
        json.dumps(
            {
                "name": "petfish-companion-skill",
                "version": "1.0.0",
                "description": "synthetic companion",
                "plugins": [f".opencode/plugin/{n}" for n in _COMPANION_MANIFEST_PLUGINS],
                "skills": ["comp-skill"],
                "agents": ["comp-agent"],
            }
        ),
    )
    _write(comp / ".opencode" / "skills" / "comp-skill" / "SKILL.md", "# comp\n")
    _write(comp / ".opencode" / "agents" / "comp-agent.md", "comp agent\n")
    for name in _COMPANION_MANIFEST_PLUGINS:
        _write(comp / ".opencode" / "plugin" / name, f"// {name}\n")
    _write(
        comp / ".opencode" / "plugin" / "lib" / "inject.ts",
        "export const inject = 1\n",
    )

    course = repo / "packs" / "optional" / "opencode-course-skills-pack"
    _write(
        course / "pack-manifest.json",
        json.dumps(
            {
                "name": "opencode-course-skills-pack",
                "version": "1.0.0",
                "description": "synthetic course",
                "skills": ["course-skill"],
                "commands": ["course-cmd"],
                "agents": ["course-agent"],
            }
        ),
    )
    _write(course / ".opencode" / "skills" / "course-skill" / "SKILL.md", "# course\n")
    _write(course / ".opencode" / "commands" / "course-cmd.md", "# course cmd\n")
    _write(course / ".opencode" / "agents" / "course-agent.md", "course agent\n")

    init = repo / "packs" / "core" / "project-initializer-skill"
    _write(
        init / "pack-manifest.json",
        json.dumps(
            {
                "name": "project-initializer-skill",
                "version": "1.0.0",
                "description": "synthetic init",
                "skills": ["init-skill"],
                "commands": ["init-cmd"],
            }
        ),
    )
    _write(init / ".opencode" / "skills" / "init-skill" / "SKILL.md", "# init\n")
    _write(init / ".opencode" / "commands" / "init-cmd.md", "# init cmd\n")
    return repo


def _cross_pack_patch(monkeypatch, repo: Path) -> None:
    packs: dict[str, Path] = {}
    for sub in ("core", "optional"):
        for child in (repo / "packs" / sub).iterdir():
            manifest = child / "pack-manifest.json"
            if manifest.is_file():
                name = json.loads(manifest.read_text(encoding="utf-8"))["name"]
                packs[name] = child
    monkeypatch.setattr(inst, "SCRIPT_ROOT", repo)
    monkeypatch.setattr(inst, "find_pack_dir_enhanced", lambda n, *a, **k: packs.get(n))
    monkeypatch.setattr(inst, "find_pack_dir", lambda n, *a, **k: packs.get(n))


def _cross_pack_workspace(tmp_path: Path):
    target = tmp_path / "ws"
    target.mkdir()
    cfg = target / "opencode.json"
    cfg.write_text('{"plugin": []}\n', encoding="utf-8")
    plat = {
        "skills_dir": target / ".opencode" / "skills",
        "commands_dir": target / ".opencode" / "commands",
        "agents_dir": target / ".opencode" / "agents",
        "config_file": str(cfg),
        "instructions_file": None,
    }
    reg_path = target / ".opencode" / "installed-packs.json"
    registry = {"packs": {}, "version": "2.0"}
    return target, plat, reg_path, registry


def _cross_pack_install(monkeypatch, target, plat, reg_path, registry, name) -> None:
    ok = inst.install_single_pack(
        name, target, plat, True, reg_path, registry,
        plat_name="opencode", platforms_data=None,
    )
    assert ok is True


def _cross_pack_uninstall(monkeypatch, target, plat, name) -> int:
    return inst.uninstall_pack(name, target, plat, {}, inst.SCRIPT_ROOT, offline=True)


class TestCrossPackPluginOwnership:
    def _two(self, tmp_path, monkeypatch, second: str):
        repo = _cross_pack_source_repo(tmp_path)
        _cross_pack_patch(monkeypatch, repo)
        target, plat, reg_path, registry = _cross_pack_workspace(tmp_path)
        _cross_pack_install(
            monkeypatch, target, plat, reg_path, registry, "petfish-companion-skill"
        )
        _cross_pack_install(monkeypatch, target, plat, reg_path, registry, second)
        return target, plat, reg_path, registry

    # --- second pack: course ------------------------------------------------

    def test_course_registry_excludes_companion_manifest_plugins(
        self, tmp_path, monkeypatch
    ):
        _target, _plat, _reg_path, registry = self._two(
            tmp_path, monkeypatch, "opencode-course-skills-pack"
        )
        entry = registry["packs"]["opencode-course-skills-pack"]
        for plugin in _COMPANION_MANIFEST_PLUGINS:
            rel = f".opencode/plugin/{plugin}"
            assert rel not in entry.get("files", []), plugin
            assert rel not in (entry.get("plugins") or []), plugin
            assert rel not in (entry.get("plugin_assets") or []), plugin

    def test_course_uninstall_companion_keeps_rules_and_lib(self, tmp_path, monkeypatch):
        target, plat, reg_path, _registry = self._two(
            tmp_path, monkeypatch, "opencode-course-skills-pack"
        )
        _cross_pack_uninstall(monkeypatch, target, plat, "petfish-companion-skill")

        for plugin in _COMPANION_MANIFEST_PLUGINS:
            assert not (_plugin_dir(target) / plugin).exists(), plugin
        assert (_plugin_dir(target) / "system-prompt-rules.ts").is_file()
        assert (_plugin_dir(target) / "lib" / "inject.ts").is_file()
        course = inst.load_registry(reg_path)["packs"]["opencode-course-skills-pack"]
        assert "course-skill" in (course.get("skills") or [])
        assert (target / ".opencode" / "skills" / "course-skill" / "SKILL.md").is_file()

    def test_course_uninstall_second_pack_removes_rules_and_lib(
        self, tmp_path, monkeypatch
    ):
        target, plat, _reg_path, _registry = self._two(
            tmp_path, monkeypatch, "opencode-course-skills-pack"
        )
        _cross_pack_uninstall(monkeypatch, target, plat, "petfish-companion-skill")
        _cross_pack_uninstall(monkeypatch, target, plat, "opencode-course-skills-pack")

        assert not (_plugin_dir(target) / "system-prompt-rules.ts").exists()
        assert not (_plugin_dir(target) / "lib").exists()

    def test_course_alone_has_no_companion_plugins(self, tmp_path, monkeypatch):
        repo = _cross_pack_source_repo(tmp_path)
        _cross_pack_patch(monkeypatch, repo)
        target, plat, reg_path, registry = _cross_pack_workspace(tmp_path)
        _cross_pack_install(
            monkeypatch, target, plat, reg_path, registry, "opencode-course-skills-pack"
        )

        for plugin in _COMPANION_MANIFEST_PLUGINS:
            assert not (_plugin_dir(target) / plugin).exists(), plugin
        assert (_plugin_dir(target) / "system-prompt-rules.ts").is_file()

    # --- second pack: init (not an L1 pack; ships no plugins) ---------------

    def test_init_registry_has_no_plugin_files(self, tmp_path, monkeypatch):
        _target, _plat, _reg_path, registry = self._two(
            tmp_path, monkeypatch, "project-initializer-skill"
        )
        entry = registry["packs"]["project-initializer-skill"]
        assert [
            p for p in entry.get("files", []) if p.startswith(".opencode/plugin/")
        ] == []
        assert (entry.get("plugins") or []) == []
        assert (entry.get("plugin_assets") or []) == []

    def test_init_alone_creates_no_plugin_dir(self, tmp_path, monkeypatch):
        repo = _cross_pack_source_repo(tmp_path)
        _cross_pack_patch(monkeypatch, repo)
        target, plat, reg_path, registry = _cross_pack_workspace(tmp_path)
        _cross_pack_install(
            monkeypatch, target, plat, reg_path, registry, "project-initializer-skill"
        )

        assert not _plugin_dir(target).exists()

    def test_init_survives_companion_uninstall_without_plugins(
        self, tmp_path, monkeypatch
    ):
        target, plat, _reg_path, _registry = self._two(
            tmp_path, monkeypatch, "project-initializer-skill"
        )
        _cross_pack_uninstall(monkeypatch, target, plat, "petfish-companion-skill")

        assert not _plugin_dir(target).exists()
        assert (target / ".opencode" / "skills" / "init-skill" / "SKILL.md").is_file()
        assert (target / ".opencode" / "commands" / "init-cmd.md").is_file()

    def test_init_uninstall_removes_its_own_files(self, tmp_path, monkeypatch):
        target, plat, _reg_path, _registry = self._two(
            tmp_path, monkeypatch, "project-initializer-skill"
        )
        _cross_pack_uninstall(monkeypatch, target, plat, "petfish-companion-skill")
        _cross_pack_uninstall(monkeypatch, target, plat, "project-initializer-skill")

        assert not (target / ".opencode" / "skills" / "init-skill").exists()
        assert not (target / ".opencode" / "commands" / "init-cmd.md").exists()
