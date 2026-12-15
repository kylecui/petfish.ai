"""Wave 1.2: OpenCode dual-runtime installer predicates (M1-M10).

Covers the installer half of the v2 compatibility plan (rev 3, §3.2-§3.6 and
§5 Wave 1.1-1.2) using synthetic fixture packs only. No real pack manifest is
touched.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import install as inst


# ---------------------------------------------------------------------------
# Fixtures / builders
# ---------------------------------------------------------------------------


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _build_pack(
    root: Path,
    name: str,
    plugins: "tuple[str, ...]" = (),
    *,
    options: "dict[str, dict] | None" = None,
    optionless_plugins: "tuple[str, ...]" = (),
    skills: "tuple[str, ...]" = ("alpha",),
    l1_only: bool = False,
) -> "tuple[Path, dict]":
    """A synthetic pack with v1 sources plus matching v2 directory adapters."""
    pack = root / name
    oc = pack / ".opencode"
    v1_plugins: list = []
    v2_plugins: list[str] = []
    if not l1_only:
        for plugin in plugins:
            _write(oc / "plugin" / f"{plugin}.ts", f"// v1 {plugin}\n")
            _write(
                oc / "plugin" / "v2" / plugin / "index.ts",
                f"export default {{ id: 'petfish-{plugin}', async setup(ctx) {{}} }}\n",
            )
            v1_plugins.append(
                {
                    "source": f".opencode/plugin/{plugin}.ts",
                    "target": f".opencode/plugin/{plugin}.ts",
                    "options": (options or {}).get(plugin, {"enabled": True}),
                }
            )
            v2_plugins.append(plugin)
        # v2-only plugin declared with a plain string v1 manifest entry: no
        # options key at all (options-less registration path).
        for plugin in optionless_plugins:
            _write(oc / "plugin" / f"{plugin}.ts", f"// v1 {plugin}\n")
            _write(
                oc / "plugin" / "v2" / plugin / "index.ts",
                f"export default {{ id: 'petfish-{plugin}', async setup(ctx) {{}} }}\n",
            )
            v1_plugins.append(f".opencode/plugin/{plugin}.ts")
            v2_plugins.append(plugin)
        _write(oc / "plugin" / "lib" / "helper.ts", "export const shared = 1\n")
    for skill in skills:
        _write(oc / "skills" / skill / "SKILL.md", f"# {skill}\n")
    manifest = {
        "name": name,
        "version": "1.0.0",
        "description": "synthetic fixture",
        "skills": list(skills),
        "commands": [],
        "agents": [],
        "plugins": v1_plugins,
        "plugins_v2": v2_plugins,
        "plugin_count": len(v1_plugins),
    }
    _write(pack / "pack-manifest.json", json.dumps(manifest) + "\n")
    return pack, manifest


def _patch_packs(monkeypatch, mapping: "dict[str, Path]") -> None:
    def _find_enhanced(name, **kwargs):
        return mapping.get(inst._canonical_pack_key(name)) or mapping.get(name)

    def _find(name):
        return mapping.get(name)

    monkeypatch.setattr(inst, "find_pack_dir_enhanced", _find_enhanced)
    monkeypatch.setattr(inst, "find_pack_dir", _find)


def _plat_dirs(target: Path) -> dict:
    return {
        "skills_dir": target / ".opencode" / "skills",
        "commands_dir": target / ".opencode" / "commands",
        "agents_dir": target / ".opencode" / "agents",
        "config_file": str(target / "opencode.json"),
    }


def _install(ws: Path, registry: dict, name: str, runtime: str | None = None) -> bool:
    reg_path = ws / ".opencode" / "installed-packs.json"
    return inst.install_single_pack(
        name,
        ws,
        _plat_dirs(ws),
        True,
        reg_path,
        registry,
        plat_name="opencode",
        platforms_data=None,
        runtime=runtime,
    )


def _entry(
    *,
    files: "list[str]",
    plugins: "list[str] | None" = None,
    plugin_assets: "list[str] | None" = None,
    plugins_added: "list | None" = None,
    preexisting: "list[str] | None" = None,
) -> dict:
    plugins = list(plugins or [])
    plugin_assets = list(plugin_assets or [])
    return {
        "installed_at": "2026-01-01T00:00:00+00:00",
        "version": "1.0.0",
        "skills": [],
        "commands": [],
        "agents": [],
        "plugins": plugins,
        "plugin_assets": plugin_assets,
        "agent_paths": [],
        "files": list(files),
        "mcp_servers_added": [],
        "mcp_servers_overwritten": [],
        "plugins_added": list(plugins_added or []),
        "hooks_added": [],
        "config_claims": {"mcp_servers": [], "plugins": [], "hooks": []},
        "config_keys_added": [],
        "config_containers_created": [],
        "config_file_created": True,
        "hooks_file_created": False,
        "hooks_object_created": False,
        "hooks_containers_created": [],
        "preexisting_identical": list(preexisting or []),
        "skill_count": 0,
        "command_count": 0,
        "agent_count": 0,
        "plugin_count": len(plugins),
        "description": "synthetic fixture",
    }


def _config_bytes(data: dict) -> str:
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


def _seed_scope(
    ws: Path,
    entries: "dict[str, dict]",
    config: dict,
    files: "dict[str, str]",
    runtime: str = "v1",
) -> dict:
    ws.mkdir(parents=True, exist_ok=True)
    for rel, text in files.items():
        _write(ws / rel, text)
    _write(ws / "opencode.json", _config_bytes(config))
    registry = {
        "packs": entries,
        "version": "2.0",
        "opencode_runtime": runtime,
    }
    _write(
        ws / ".opencode" / "installed-packs.json",
        _config_bytes(registry),
    )
    return registry


def _snapshot(root: Path) -> "dict[str, bytes]":
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def _migrate(ws: Path, registry: dict, pack_names: "list[str]", failpoint=None) -> int:
    return inst.migrate_scope_runtime(
        to_runtime="v2",
        pack_names=pack_names,
        target=ws,
        plat_dirs=_plat_dirs(ws),
        reg_path=ws / ".opencode" / "installed-packs.json",
        registry=registry,
        platforms_data=None,
        use_global=False,
        failpoint=failpoint,
    )


def _run_main(monkeypatch, argv: "list[str]") -> int:
    monkeypatch.setattr(sys, "argv", ["install.py", *argv])
    return inst.main()


# ---------------------------------------------------------------------------
# M1 - fresh v2 install writes only petfish-plugins files and `plugins` entries
# ---------------------------------------------------------------------------


def test_m1_fresh_v2_project(tmp_path, monkeypatch):
    monkeypatch.setenv("PETFiSH_OPENCODE_RUNTIME", "v2")
    pack, _ = _build_pack(tmp_path / "src", "synth-alpha", ("gw",))
    _patch_packs(monkeypatch, {"synth-alpha": pack})

    ws = tmp_path / "ws"
    ws.mkdir()
    registry: dict = {"packs": {}, "version": "2.0"}
    assert _install(ws, registry, "synth-alpha", "v2") is True

    assert (ws / ".opencode" / "petfish-plugins" / "v2" / "gw" / "index.ts").is_file()
    assert (ws / ".opencode" / "petfish-plugins" / "lib" / "helper.ts").is_file()
    assert not (ws / ".opencode" / "plugin").exists()

    cfg = json.loads((ws / "opencode.json").read_text(encoding="utf-8"))
    assert cfg.get("plugin", []) == []
    assert cfg["plugins"] == [
        {
            "package": "./.opencode/petfish-plugins/v2/gw",
            "options": {"enabled": True},
        }
    ]

    reg = json.loads((ws / ".opencode" / "installed-packs.json").read_text(encoding="utf-8"))
    assert reg["opencode_runtime"] == "v2"
    entry = reg["packs"]["synth-alpha"]
    assert ".opencode/petfish-plugins/v2/gw/index.ts" in entry["plugins"]
    assert all("/plugin/" not in f"/{f}" for f in entry["files"])


def test_m1_fresh_v2_optionless_plugin_registered_and_uninstalled(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("PETFiSH_OPENCODE_RUNTIME", "v2")
    pack, _ = _build_pack(
        tmp_path / "src",
        "synth-alpha",
        (),
        optionless_plugins=("companion-gateway",),
    )
    _patch_packs(monkeypatch, {"synth-alpha": pack})

    ws = tmp_path / "ws"
    ws.mkdir()
    registry: dict = {"packs": {}, "version": "2.0"}
    assert _install(ws, registry, "synth-alpha", "v2") is True

    plugin_dir = ws / ".opencode" / "petfish-plugins" / "v2" / "companion-gateway"
    assert (plugin_dir / "index.ts").is_file()
    cfg = json.loads((ws / "opencode.json").read_text(encoding="utf-8"))
    assert cfg.get("plugin", []) == []
    assert cfg["plugins"] == [
        {
            "package": "./.opencode/petfish-plugins/v2/companion-gateway",
            "options": {},
        }
    ]

    inst.uninstall_pack(
        "synth-alpha", ws, _plat_dirs(ws), None, inst.SCRIPT_ROOT, offline=True
    )
    # Uninstall drops the registration; an installer-created config that ends
    # up empty is removed entirely.
    if (ws / "opencode.json").is_file():
        cfg = json.loads((ws / "opencode.json").read_text(encoding="utf-8"))
        assert cfg.get("plugins") == []
    assert not plugin_dir.exists()


def test_m1_fresh_v2_global(tmp_path, monkeypatch):
    monkeypatch.setenv("PETFiSH_OPENCODE_RUNTIME", "v2")
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(inst, "_home_dir", lambda: home)
    monkeypatch.setattr(Path, "home", staticmethod(lambda: home))
    monkeypatch.setattr(inst, "_http_get_json", lambda *a, **k: None)

    pack, _ = _build_pack(tmp_path / "src", "synth-alpha", ("gw",))
    _patch_packs(monkeypatch, {"synth-alpha": pack})

    target = tmp_path / "ws"
    target.mkdir()
    platforms = inst.load_platforms()
    plat = inst.get_platform_dirs("opencode", platforms, True, target)
    reg_path = inst.find_registry_path(target, plat)
    registry: dict = {"packs": {}, "version": "2.0"}
    assert inst.install_single_pack(
        "synth-alpha",
        target,
        plat,
        True,
        reg_path,
        registry,
        plat_name="opencode",
        platforms_data=platforms,
        use_global=True,
        runtime="v2",
    ) is True

    global_root = home / ".config" / "opencode"
    assert (global_root / "petfish-plugins" / "v2" / "gw" / "index.ts").is_file()
    assert not (global_root / "plugin").exists()

    cfg = json.loads((global_root / "opencode.json").read_text(encoding="utf-8"))
    package = cfg["plugins"][0]["package"]
    assert Path(package).is_absolute()
    assert package.replace("\\", "/").endswith("/petfish-plugins/v2/gw")

    reg = json.loads(reg_path.read_text(encoding="utf-8"))
    assert reg["opencode_runtime"] == "v2"


# ---------------------------------------------------------------------------
# M2 - detection, env/flag precedence, contradiction warning
# ---------------------------------------------------------------------------


def _fake_version(monkeypatch, stdout: str, returncode: int = 0):
    inst._reset_opencode_runtime_cache()
    monkeypatch.setattr(
        inst.subprocess,
        "run",
        lambda *a, **k: SimpleNamespace(returncode=returncode, stdout=stdout, stderr=""),
    )


@pytest.mark.parametrize(
    "output,expected",
    [
        ("2.5.1\n", "v2"),
        ("1.18.3\n", "v1"),
        ("9.0.0\n", None),
        ("3.0.0\n", None),
        ("0.1.0\n", None),
    ],
)
def test_m2_detect_parses_major(monkeypatch, capsys, output, expected):
    _fake_version(monkeypatch, output)
    assert inst.detect_opencode_runtime() == expected
    if expected is None:
        err = capsys.readouterr().err
        warnings = [line for line in err.splitlines() if line.strip()]
        assert len(warnings) == 1
        assert "unsupported OpenCode major version" in warnings[0]


def test_m2_unsupported_major_fresh_install_uses_v1_layout(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.delenv("PETFiSH_OPENCODE_RUNTIME", raising=False)
    _fake_version(monkeypatch, "3.0.0\n")
    pack, _ = _build_pack(tmp_path / "src", "synth-alpha", ("gw",))
    _patch_packs(monkeypatch, {"synth-alpha": pack})

    ws = tmp_path / "ws"
    ws.mkdir()
    rc = _run_main(
        monkeypatch,
        ["--pack", "synth-alpha", "--target", str(ws), "--offline"],
    )
    assert rc == 0
    assert (ws / ".opencode" / "plugin" / "gw.ts").is_file()
    assert not (ws / ".opencode" / "petfish-plugins").exists()
    reg = json.loads(
        (ws / ".opencode" / "installed-packs.json").read_text(encoding="utf-8")
    )
    assert reg["opencode_runtime"] == "v1"
    err = capsys.readouterr().err
    assert "unsupported OpenCode major version 3" in err


def test_m2_detect_nonzero_exit_is_none(monkeypatch):
    _fake_version(monkeypatch, "boom\n", returncode=2)
    assert inst.detect_opencode_runtime() is None


def test_m2_fresh_uses_detection(monkeypatch):
    monkeypatch.delenv("PETFiSH_OPENCODE_RUNTIME", raising=False)
    monkeypatch.setattr(inst, "detect_opencode_runtime", lambda: "v2")
    assert inst.select_scope_runtime("auto", {"packs": {}}, existing_scope=False) == "v2"


def test_m2_fresh_detection_none_falls_back_to_v1(monkeypatch):
    monkeypatch.delenv("PETFiSH_OPENCODE_RUNTIME", raising=False)
    monkeypatch.setattr(inst, "detect_opencode_runtime", lambda: None)
    assert inst.select_scope_runtime("auto", {"packs": {}}, existing_scope=False) == "v1"


def test_m2_flag_beats_env(monkeypatch):
    monkeypatch.setenv("PETFiSH_OPENCODE_RUNTIME", "v1")
    monkeypatch.setattr(inst, "detect_opencode_runtime", lambda: "v1")
    assert inst.select_scope_runtime("v2", {"packs": {}}, existing_scope=False) == "v2"


def test_m2_env_used_when_flag_auto(monkeypatch):
    monkeypatch.setenv("PETFiSH_OPENCODE_RUNTIME", "v2")
    monkeypatch.setattr(inst, "detect_opencode_runtime", lambda: "v1")
    assert inst.select_scope_runtime("auto", {"packs": {}}, existing_scope=False) == "v2"


def test_m2_contradiction_warns_and_honours_flag(monkeypatch, capsys):
    monkeypatch.delenv("PETFiSH_OPENCODE_RUNTIME", raising=False)
    monkeypatch.setattr(inst, "detect_opencode_runtime", lambda: "v2")
    runtime = inst.select_scope_runtime("v1", {"packs": {}}, existing_scope=False)
    assert runtime == "v1"
    assert "overrides detected" in capsys.readouterr().err


def test_m2_existing_scope_keeps_recorded_and_hints(monkeypatch, capsys):
    monkeypatch.delenv("PETFiSH_OPENCODE_RUNTIME", raising=False)
    monkeypatch.setattr(inst, "detect_opencode_runtime", lambda: "v2")
    registry = {"packs": {"p": {}}, "opencode_runtime": "v1"}
    runtime = inst.select_scope_runtime("auto", registry, existing_scope=True)
    assert runtime == "v1"
    err = capsys.readouterr().err
    assert "--upgrade --opencode-runtime v2" in err


def test_m2_existing_scope_missing_field_means_v1():
    assert inst.recorded_opencode_runtime({"packs": {"p": {}}}) == "v1"


# ---------------------------------------------------------------------------
# M3 - v1 -> v2 migration preserves a user-edited option
# ---------------------------------------------------------------------------


def _v1_gw_scope(tmp_path, monkeypatch, *, extra_files=None):
    pack, _ = _build_pack(
        tmp_path / "src", "synth-alpha", ("gw",), options={"gw": {"enabled": True}}
    )
    _patch_packs(monkeypatch, {"synth-alpha": pack})

    ws = tmp_path / "ws"
    entry = _entry(
        files=[".opencode/plugin/gw.ts", ".opencode/plugin/lib/helper.ts"],
        plugins=[".opencode/plugin/gw.ts"],
        plugin_assets=[".opencode/plugin/lib/helper.ts"],
        plugins_added=[
            ["./.opencode/plugin/gw.ts", {"enabled": True, "custom": "keep"}]
        ],
    )
    config = {
        "plugin": [
            ["./.opencode/plugin/gw.ts", {"enabled": True, "custom": "keep"}]
        ]
    }
    files = {
        ".opencode/plugin/gw.ts": "// old v1\n",
        ".opencode/plugin/lib/helper.ts": "old helper\n",
    }
    files.update(extra_files or {})
    registry = _seed_scope(ws, {"synth-alpha": entry}, config, files)
    return ws, registry, config


def test_m3_migration_preserves_custom_option(tmp_path, monkeypatch):
    ws, registry, _config = _v1_gw_scope(tmp_path, monkeypatch)
    assert _migrate(ws, registry, ["synth-alpha"]) == 0

    cfg = json.loads((ws / "opencode.json").read_text(encoding="utf-8"))
    assert cfg.get("plugin", []) == []
    assert cfg["plugins"][0]["options"] == {"enabled": True, "custom": "keep"}
    assert cfg["plugins"][0]["package"] == "./.opencode/petfish-plugins/v2/gw"

    assert not (ws / ".opencode" / "plugin" / "gw.ts").exists()
    assert (ws / ".opencode" / "petfish-plugins" / "v2" / "gw" / "index.ts").is_file()
    assert registry["opencode_runtime"] == "v2"
    disk = json.loads(
        (ws / ".opencode" / "installed-packs.json").read_text(encoding="utf-8")
    )
    assert disk["opencode_runtime"] == "v2"


def test_m4_unowned_and_preexisting_identical_survive(tmp_path, monkeypatch, capsys):
    ws, registry, _config = _v1_gw_scope(
        tmp_path,
        monkeypatch,
        extra_files={
            ".opencode/plugin/governance.ts": "// user's own file\n",
            ".opencode/plugin/keepme.ts": "// preexisting identical\n",
        },
    )
    entry = registry["packs"]["synth-alpha"]
    entry["files"].append(".opencode/plugin/keepme.ts")
    entry["preexisting_identical"] = [".opencode/plugin/keepme.ts"]

    assert _migrate(ws, registry, ["synth-alpha"]) == 0

    assert (ws / ".opencode" / "plugin" / "governance.ts").is_file()
    assert (ws / ".opencode" / "plugin" / "keepme.ts").is_file()
    err = capsys.readouterr().err
    assert "governance.ts" in err
    assert "unowned v1 plugin" in err


# ---------------------------------------------------------------------------
# M5 - runtime switching is only allowed for a full --upgrade
# ---------------------------------------------------------------------------


def _two_pack_v1_scope(tmp_path, monkeypatch):
    pack_a, _ = _build_pack(tmp_path / "src", "synth-alpha", ("gw",))
    pack_b, _ = _build_pack(tmp_path / "src", "synth-beta", ("beta",))
    _patch_packs(monkeypatch, {"synth-alpha": pack_a, "synth-beta": pack_b})

    ws = tmp_path / "ws"
    entries = {
        "synth-alpha": _entry(
            files=[".opencode/plugin/gw.ts", ".opencode/plugin/lib/helper.ts"],
            plugins=[".opencode/plugin/gw.ts"],
            plugins_added=[["./.opencode/plugin/gw.ts", {"enabled": True}]],
        ),
        "synth-beta": _entry(
            files=[".opencode/plugin/beta.ts", ".opencode/plugin/lib/helper.ts"],
            plugins=[".opencode/plugin/beta.ts"],
            plugins_added=[["./.opencode/plugin/beta.ts", {"enabled": True}]],
        ),
    }
    files = {
        ".opencode/plugin/gw.ts": "// a\n",
        ".opencode/plugin/beta.ts": "// b\n",
        ".opencode/plugin/lib/helper.ts": "shared\n",
    }
    config = {
        "plugin": [
            ["./.opencode/plugin/gw.ts", {"enabled": True}],
            ["./.opencode/plugin/beta.ts", {"enabled": True}],
        ]
    }
    registry = _seed_scope(ws, entries, config, files)
    return ws, registry


def test_m5_partial_upgrade_switch_aborts_with_zero_writes(tmp_path, monkeypatch, capsys):
    ws, registry = _two_pack_v1_scope(tmp_path, monkeypatch)
    before = _snapshot(ws)

    rc = _run_main(
        monkeypatch,
        [
            "--upgrade", "--pack", "synth-alpha", "--target", str(ws),
            "--opencode-runtime", "v2",
        ],
    )

    assert rc == 1
    assert _snapshot(ws) == before
    err = capsys.readouterr().err
    assert "synth-beta" in err
    assert "refusing to switch" in err


def test_m5_non_upgrade_install_into_v1_scope_stays_v1(tmp_path, monkeypatch):
    monkeypatch.setenv("PETFiSH_OPENCODE_RUNTIME", "v1")
    pack, _ = _build_pack(tmp_path / "src", "synth-alpha", ("gw",))
    _patch_packs(monkeypatch, {"synth-alpha": pack})

    ws = tmp_path / "ws"
    ws.mkdir()
    rc = _run_main(
        monkeypatch,
        ["--pack", "synth-alpha", "--target", str(ws), "--offline"],
    )
    assert rc == 0
    assert (ws / ".opencode" / "plugin" / "gw.ts").is_file()
    assert not (ws / ".opencode" / "petfish-plugins").exists()
    reg = json.loads(
        (ws / ".opencode" / "installed-packs.json").read_text(encoding="utf-8")
    )
    assert reg["opencode_runtime"] == "v1"


# ---------------------------------------------------------------------------
# M6 / M6b - multi-pack migration, including an L1-only pack
# ---------------------------------------------------------------------------


def _multi_pack_scope(tmp_path, monkeypatch):
    pack_c, _ = _build_pack(tmp_path / "src", "synth-companion", ("gw",))
    pack_t, _ = _build_pack(tmp_path / "src", "synth-context", ("topic",))
    pack_l, _ = _build_pack(
        tmp_path / "src", "synth-course", (), l1_only=True
    )
    _patch_packs(
        monkeypatch,
        {
            "synth-companion": pack_c,
            "synth-context": pack_t,
            "synth-course": pack_l,
        },
    )

    ws = tmp_path / "ws"
    entries = {
        "synth-companion": _entry(
            files=[".opencode/plugin/gw.ts", ".opencode/plugin/lib/helper.ts"],
            plugins=[".opencode/plugin/gw.ts"],
            plugins_added=[["./.opencode/plugin/gw.ts", {"enabled": True}]],
        ),
        "synth-context": _entry(
            files=[".opencode/plugin/topic.ts"],
            plugins=[".opencode/plugin/topic.ts"],
            plugins_added=[["./.opencode/plugin/topic.ts", {"enabled": False}]],
        ),
        "synth-course": _entry(
            files=[
                ".opencode/plugin/system-prompt-rules.ts",
                ".opencode/plugin/lib/inject.ts",
            ],
            plugins=[],
            plugin_assets=[".opencode/plugin/lib/inject.ts"],
        ),
    }
    files = {
        ".opencode/plugin/gw.ts": "// gw\n",
        ".opencode/plugin/topic.ts": "// topic\n",
        ".opencode/plugin/lib/helper.ts": "shared\n",
        ".opencode/plugin/system-prompt-rules.ts": "// rules\n",
        ".opencode/plugin/lib/inject.ts": "// inject\n",
    }
    config = {
        "plugin": [
            ["./.opencode/plugin/gw.ts", {"enabled": True}],
            ["./.opencode/plugin/topic.ts", {"enabled": False}],
        ]
    }
    registry = _seed_scope(ws, entries, config, files)
    return ws, registry


def test_m6_multi_pack_migrates_together(tmp_path, monkeypatch):
    ws, registry = _multi_pack_scope(tmp_path, monkeypatch)
    rc = _migrate(
        ws, registry, ["synth-companion", "synth-context", "synth-course"]
    )
    assert rc == 0

    assert (ws / ".opencode" / "petfish-plugins" / "v2" / "gw" / "index.ts").is_file()
    assert (ws / ".opencode" / "petfish-plugins" / "v2" / "topic" / "index.ts").is_file()
    assert not (ws / ".opencode" / "plugin" / "gw.ts").exists()
    assert not (ws / ".opencode" / "plugin" / "topic.ts").exists()
    assert not (ws / ".opencode" / "plugin" / "system-prompt-rules.ts").exists()

    cfg = json.loads((ws / "opencode.json").read_text(encoding="utf-8"))
    packages = {entry["package"] for entry in cfg["plugins"]}
    assert packages == {
        "./.opencode/petfish-plugins/v2/gw",
        "./.opencode/petfish-plugins/v2/topic",
    }

    on_disk = json.loads(
        (ws / ".opencode" / "installed-packs.json").read_text(encoding="utf-8")
    )
    assert on_disk["opencode_runtime"] == "v2"
    assert all(
        "/plugin/" not in f"/{rel}"
        for rel in on_disk["packs"]["synth-course"]["files"]
    )


def test_m6b_filtered_upgrade_omitting_l1_pack_aborts(tmp_path, monkeypatch, capsys):
    ws, registry = _multi_pack_scope(tmp_path, monkeypatch)
    before = _snapshot(ws)

    rc = _run_main(
        monkeypatch,
        [
            "--upgrade", "--pack", "synth-companion,synth-context",
            "--target", str(ws), "--opencode-runtime", "v2",
        ],
    )

    assert rc == 1
    assert _snapshot(ws) == before
    err = capsys.readouterr().err
    assert "synth-course" in err


# ---------------------------------------------------------------------------
# M7 - malformed opencode.json aborts with zero writes
# ---------------------------------------------------------------------------


def test_m7_malformed_plugins_key_aborts(tmp_path, monkeypatch):
    ws, registry, _config = _v1_gw_scope(tmp_path, monkeypatch)
    (ws / "opencode.json").write_text(
        _config_bytes({"plugin": [], "plugins": {}}), encoding="utf-8"
    )
    before = _snapshot(ws)

    assert _migrate(ws, registry, ["synth-alpha"]) == 1
    assert _snapshot(ws) == before
    assert not (ws / ".opencode" / "petfish-plugins").exists()


# ---------------------------------------------------------------------------
# M8a - failure before `config_updated` rolls everything back
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("failpoint", ["files_written", "config_write"])
def test_m8a_failure_before_config_updated_rolls_back(tmp_path, monkeypatch, failpoint):
    ws, registry, _config = _v1_gw_scope(tmp_path, monkeypatch)
    config_before = (ws / "opencode.json").read_bytes()

    assert _migrate(ws, registry, ["synth-alpha"], failpoint=failpoint) == 1

    assert (ws / "opencode.json").read_bytes() == config_before
    assert not (ws / ".opencode" / "petfish-plugins").exists()
    assert (ws / ".opencode" / "plugin" / "gw.ts").is_file()
    assert not inst._runtime_journal_path(ws).is_file()

    on_disk = json.loads(
        (ws / ".opencode" / "installed-packs.json").read_text(encoding="utf-8")
    )
    assert on_disk["opencode_runtime"] == "v1"
    assert ".opencode/plugin/gw.ts" in on_disk["packs"]["synth-alpha"]["files"]


# ---------------------------------------------------------------------------
# M8b - crash in step 4/5 is resumed forward (never falls back to v1)
# ---------------------------------------------------------------------------


def _m8b_resume(tmp_path, monkeypatch, failpoint):
    ws, registry, _config = _v1_gw_scope(
        tmp_path,
        monkeypatch,
        extra_files={".opencode/plugin/user.ts": "// unowned user file\n"},
    )
    assert _migrate(ws, registry, ["synth-alpha"], failpoint=failpoint) == 1

    journal = inst.read_runtime_migration_journal(ws)
    assert journal is not None and journal["phase"] == "config_updated"
    if failpoint == "step4":
        # The crash happens before old files are removed.
        assert (ws / ".opencode" / "plugin" / "gw.ts").is_file()
    else:
        # The crash happens after step 4 already removed the old runtime files.
        assert not (ws / ".opencode" / "plugin" / "gw.ts").exists()
    disk_before = json.loads(
        (ws / ".opencode" / "installed-packs.json").read_text(encoding="utf-8")
    )
    assert disk_before["opencode_runtime"] == "v1"

    reg_path = ws / ".opencode" / "installed-packs.json"
    loaded = inst.load_registry(reg_path)
    handled, code = inst.resume_runtime_migration(
        ws, reg_path, loaded, use_global=False, platforms_data=None
    )
    assert handled is True and code == 0
    assert not inst._runtime_journal_path(ws).is_file()

    on_disk = json.loads(reg_path.read_text(encoding="utf-8"))
    assert on_disk["opencode_runtime"] == "v2"
    assert not (ws / ".opencode" / "plugin" / "gw.ts").exists()
    assert (ws / ".opencode" / "petfish-plugins" / "v2" / "gw" / "index.ts").is_file()
    assert (ws / ".opencode" / "plugin" / "user.ts").is_file()

    # A second re-run is a clean no-op.
    handled2, _code2 = inst.resume_runtime_migration(
        ws, reg_path, inst.load_registry(reg_path),
        use_global=False, platforms_data=None,
    )
    assert handled2 is False
    return ws


@pytest.mark.parametrize("failpoint", ["step4", "step5"])
def test_m8b_resumes_forward_from_config_updated(tmp_path, monkeypatch, failpoint):
    _m8b_resume(tmp_path, monkeypatch, failpoint)


# ---------------------------------------------------------------------------
# M8c - crash after `files_written` is rolled back by the next invocation
# ---------------------------------------------------------------------------


def test_m8c_files_written_journal_resumes_by_rollback(
    tmp_path, monkeypatch, capsys
):
    monkeypatch.setenv("PETFiSH_OPENCODE_RUNTIME", "v1")
    monkeypatch.setattr(inst, "detect_opencode_runtime", lambda: None)
    pack, _ = _build_pack(tmp_path / "src", "synth-alpha", ("gw",))
    _patch_packs(monkeypatch, {"synth-alpha": pack})

    ws = tmp_path / "ws"
    ws.mkdir()
    registry: dict = {"packs": {}, "version": "2.0"}
    assert _install(ws, registry, "synth-alpha", "v1") is True
    v1_plugin = ws / ".opencode" / "plugin" / "gw.ts"
    assert v1_plugin.is_file()

    # Simulate a crash right after step 2 (`files_written`): the new v2 files
    # exist on disk and the journal lists them, but config and registry are
    # still v1.
    stray_gw = ws / ".opencode" / "petfish-plugins" / "v2" / "gw" / "index.ts"
    stray_helper = ws / ".opencode" / "petfish-plugins" / "lib" / "helper.ts"
    _write(stray_gw, "// new v2 gw\n")
    _write(stray_helper, "// new v2 helper\n")
    inst._write_runtime_journal(
        ws,
        {
            "from_runtime": "v1",
            "to_runtime": "v2",
            "phase": "files_written",
            "written_files": [
                ".opencode/petfish-plugins/v2/gw/index.ts",
                ".opencode/petfish-plugins/lib/helper.ts",
            ],
            "packs": ["synth-alpha"],
        },
    )

    removed: "list[Path]" = []
    original_remove_path = inst._remove_path

    def _spy_remove_path(path, **kwargs):
        removed.append(Path(path))
        return original_remove_path(path, **kwargs)

    monkeypatch.setattr(inst, "_remove_path", _spy_remove_path)

    rc = _run_main(
        monkeypatch,
        ["--upgrade", "--pack", "synth-alpha", "--target", str(ws), "--offline"],
    )

    assert rc == 0
    err = capsys.readouterr().err
    assert "rolled back an interrupted runtime migration" in err
    assert not inst._runtime_journal_path(ws).is_file()
    assert not stray_gw.exists()
    assert not stray_helper.exists()
    removed_resolved = {p.resolve() for p in removed}
    assert stray_gw.resolve() in removed_resolved
    assert stray_helper.resolve() in removed_resolved
    assert v1_plugin.is_file()
    on_disk = json.loads(
        (ws / ".opencode" / "installed-packs.json").read_text(encoding="utf-8")
    )
    assert on_disk["opencode_runtime"] == "v1"


# ---------------------------------------------------------------------------
# M9 - v2 uninstall (fresh v2 scope, migrated scope, ignored flag)
# ---------------------------------------------------------------------------


def _install_two_v2(tmp_path, monkeypatch):
    pack_a, _ = _build_pack(tmp_path / "src", "synth-alpha", ("gw",))
    pack_b, _ = _build_pack(tmp_path / "src", "synth-beta", ("beta",))
    _patch_packs(monkeypatch, {"synth-alpha": pack_a, "synth-beta": pack_b})

    ws = tmp_path / "ws"
    ws.mkdir()
    registry: dict = {"packs": {}, "version": "2.0"}
    assert _install(ws, registry, "synth-alpha", "v2") is True
    assert _install(ws, registry, "synth-beta", "v2") is True
    return ws, registry


def test_m9_fresh_v2_uninstall_keeps_shared_lib_and_last_pack_removes_registry(
    tmp_path, monkeypatch
):
    ws, registry = _install_two_v2(tmp_path, monkeypatch)
    reg_path = ws / ".opencode" / "installed-packs.json"
    shared = ws / ".opencode" / "petfish-plugins" / "lib" / "helper.ts"
    assert shared.is_file()

    inst.uninstall_pack(
        "synth-alpha", ws, _plat_dirs(ws), None, inst.SCRIPT_ROOT, offline=True
    )

    assert not (ws / ".opencode" / "petfish-plugins" / "v2" / "gw").exists()
    assert (ws / ".opencode" / "petfish-plugins" / "v2" / "beta" / "index.ts").is_file()
    assert shared.is_file()  # claimed by synth-beta

    cfg = json.loads((ws / "opencode.json").read_text(encoding="utf-8"))
    packages = {entry["package"] for entry in cfg["plugins"]}
    assert packages == {"./.opencode/petfish-plugins/v2/beta"}

    on_disk = json.loads(reg_path.read_text(encoding="utf-8"))
    assert on_disk["opencode_runtime"] == "v2"
    assert "synth-alpha" not in on_disk["packs"]

    inst.uninstall_pack(
        "synth-beta", ws, _plat_dirs(ws), None, inst.SCRIPT_ROOT, offline=True
    )
    assert not reg_path.is_file()
    assert not (ws / ".opencode" / "petfish-plugins").exists()


def test_m9_migrated_scope_uninstall_ignores_runtime_flag(tmp_path, monkeypatch):
    ws, registry = _multi_pack_scope(tmp_path, monkeypatch)
    assert _migrate(
        ws, registry, ["synth-companion", "synth-context", "synth-course"]
    ) == 0

    rc = _run_main(
        monkeypatch,
        [
            "--uninstall", "--pack", "synth-companion", "--target", str(ws),
            "--offline", "--opencode-runtime", "v1",
        ],
    )
    assert rc == 0

    reg_path = ws / ".opencode" / "installed-packs.json"
    on_disk = json.loads(reg_path.read_text(encoding="utf-8"))
    assert on_disk["opencode_runtime"] == "v2"
    assert "synth-companion" not in on_disk["packs"]
    assert not (
        ws / ".opencode" / "petfish-plugins" / "v2" / "gw" / "index.ts"
    ).exists()


def test_m9_stale_registry_pointer_is_tolerated(tmp_path, monkeypatch):
    ws, registry = _install_two_v2(tmp_path, monkeypatch)
    entry = registry["packs"]["synth-alpha"]
    entry["files"].append(".opencode/petfish-plugins/v2/ghost/index.ts")

    # Stale recorded pointer: uninstall must not crash and must still remove the
    # real owned files.
    inst.uninstall_pack(
        "synth-alpha", ws, _plat_dirs(ws), None, inst.SCRIPT_ROOT, offline=True
    )
    assert not (ws / ".opencode" / "petfish-plugins" / "v2" / "gw").exists()


# ---------------------------------------------------------------------------
# M10 - registry validation rejects an invalid opencode_runtime
# ---------------------------------------------------------------------------


def test_m10_validate_registry_rejects_bad_runtime():
    with pytest.raises(inst.RegistryError):
        inst._validate_registry(
            {"packs": {}, "opencode_runtime": "x"}, Path("installed-packs.json")
        )
    # Valid values pass.
    inst._validate_registry(
        {"packs": {}, "opencode_runtime": "v2"}, Path("installed-packs.json")
    )


# ---------------------------------------------------------------------------
# Regression: real-pack live migration and uninstall round-trip
# ---------------------------------------------------------------------------


_REAL_V1_PLUGIN_FILES = {
    "companion-gateway.ts",
    "governance.ts",
    "epistemic.ts",
    "model-router.ts",
    "system-prompt-rules.ts",
    "system-prompt-context-inject.ts",
    "topic-context-filter.ts",
}


def _real_pack_v1_scope(tmp_path, monkeypatch):
    """Install the real companion + fish-trail packs (v1) into a temp project."""
    monkeypatch.setenv("PETFiSH_OPENCODE_RUNTIME", "v1")
    monkeypatch.setattr(inst, "detect_opencode_runtime", lambda: None)
    ws = tmp_path / "realws"
    ws.mkdir()
    rc = _run_main(
        monkeypatch,
        [
            "--pack", "companion,context",
            "--platform", "opencode",
            "--target", str(ws),
            "--offline",
        ],
    )
    assert rc == 0
    return ws


def _real_pack_migrate(ws, monkeypatch):
    monkeypatch.setattr(inst, "detect_opencode_runtime", lambda: None)
    rc = _run_main(
        monkeypatch,
        [
            "--upgrade",
            "--platform", "opencode",
            "--target", str(ws),
            "--opencode-runtime", "v2",
        ],
    )
    assert rc == 0


def test_real_pack_migration_carries_config_edited_option(tmp_path, monkeypatch):
    ws = _real_pack_v1_scope(tmp_path, monkeypatch)
    config_path = ws / "opencode.json"
    cfg = json.loads(config_path.read_text(encoding="utf-8"))

    governance_options = None
    for item in cfg.get("plugin", []):
        if (
            isinstance(item, list)
            and len(item) >= 2
            and isinstance(item[0], str)
            and item[0].endswith("governance.ts")
        ):
            governance_options = item[1]
    assert isinstance(governance_options, dict)
    governance_options["customProbe"] = "keep-me"
    config_path.write_text(_config_bytes(cfg), encoding="utf-8")

    _real_pack_migrate(ws, monkeypatch)

    after = json.loads(config_path.read_text(encoding="utf-8"))
    governance = [
        entry
        for entry in after.get("plugins", [])
        if isinstance(entry, dict)
        and str(entry.get("package", "")).endswith("/petfish-plugins/v2/governance")
    ]
    assert len(governance) == 1
    assert governance[0]["options"].get("customProbe") == "keep-me"
    assert governance[0]["options"].get("enabled") is True

    leftovers = []
    for item in after.get("plugin", []) or []:
        target = item[0] if isinstance(item, list) and item else item
        if Path(str(target)).name in _REAL_V1_PLUGIN_FILES:
            leftovers.append(item)
    assert leftovers == []
    assert not inst._runtime_journal_path(ws).exists()


def test_real_pack_migration_last_uninstall_leaves_no_v2_files(tmp_path, monkeypatch):
    ws = _real_pack_v1_scope(tmp_path, monkeypatch)
    user_plugin = ws / ".opencode" / "plugin" / "my-user-plugin.ts"
    user_plugin.parent.mkdir(parents=True, exist_ok=True)
    user_plugin.write_text("// user plugin\n", encoding="utf-8")

    _real_pack_migrate(ws, monkeypatch)
    petfish_root = ws / ".opencode" / "petfish-plugins"
    assert petfish_root.is_dir()

    rc = _run_main(
        monkeypatch,
        [
            "--uninstall", "--pack", "companion,context",
            "--platform", "opencode",
            "--target", str(ws),
            "--offline",
        ],
    )
    assert rc == 0
    assert not petfish_root.exists()
    assert user_plugin.is_file()


def test_offline_switch_refusal_does_not_print_empty_pack_parenthetical():
    registry = {
        "opencode_runtime": "v1",
        "packs": {
            "synth-alpha": {"plugins": [".opencode/plugin/gw.ts"]},
        },
    }
    findings = inst._runtime_switch_findings(
        registry, "v2", ["synth-alpha"],
        is_upgrade=True, offline=True, skill_filter=None,
    )
    text = "\n".join(findings)
    assert "refusing to switch" in text
    assert "plugin-owning packs: (none)" not in text
