"""S4 — D51 one registry transaction, B4/B6/B7/B11/B14 (CLI where needed).

The registry-merge and canonical-key rules are unit-tested through
``load_registry``; the recovery and idempotency rules are driven through
``main()`` because that is where the defect was reachable.
"""

from __future__ import annotations

import ast
import hashlib
import json
import sys
from pathlib import Path

import pytest

import install as inst


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _write(path: Path, data: str = "x\n") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data, encoding="utf-8")


def _ws(tmp_path: Path) -> Path:
    target = tmp_path / "ws"
    target.mkdir()
    return target


def _build_pack(tmp_path: Path, name: str = "reg-pack", version: str = "1.0.0") -> tuple[Path, dict]:
    pack = tmp_path / "pack"
    oc = pack / ".opencode"
    _write(oc / "skills" / "alpha" / "SKILL.md", f"# alpha {version}\n")
    _write(oc / "commands" / "cmd1.md", f"# cmd {version}\n")
    _write(oc / "agents" / "atlas.md", f"# atlas {version}\n")
    _write(oc / "plugin" / "gw.ts", f"// gw {version}\n")
    _write(oc / "plugin" / "lib" / "charter.ts", f"export const C = '{version}'\n")
    _write(oc / "mcp" / "srv" / "server.py", f"# srv {version}\n")
    manifest = {
        "name": name,
        "version": version,
        "description": "registry test pack",
        "skills": ["alpha"],
        "commands": ["cmd1"],
        "agents": ["atlas"],
        "plugins": [".opencode/plugin/gw.ts"],
    }
    _write(
        pack / "opencode.example.json",
        json.dumps({"mcp": {"srv": {"type": "local", "command": ["x"]}}}) + "\n",
    )
    _write(pack / "pack-manifest.json", json.dumps(manifest) + "\n")
    return pack, manifest


def _bump(pack: Path, manifest: dict, version: str) -> dict:
    oc = pack / ".opencode"
    _write(oc / "skills" / "alpha" / "SKILL.md", f"# alpha {version}\n")
    _write(oc / "commands" / "cmd1.md", f"# cmd {version}\n")
    _write(oc / "agents" / "atlas.md", f"# atlas {version}\n")
    _write(oc / "plugin" / "gw.ts", f"// gw {version}\n")
    _write(oc / "plugin" / "lib" / "charter.ts", f"export const C = '{version}'\n")
    _write(oc / "mcp" / "srv" / "server.py", f"# srv {version}\n")
    manifest["version"] = version
    _write(pack / "pack-manifest.json", json.dumps(manifest) + "\n")
    return manifest


def _patch_pack(monkeypatch, pack: Path) -> None:
    monkeypatch.setattr(inst, "find_pack_dir_enhanced", lambda *a, **k: pack)
    monkeypatch.setattr(inst, "find_pack_dir", lambda *a, **k: pack)


def _run_cli(monkeypatch, tmp_path: Path, argv: list[str]) -> int:
    home = tmp_path / "pf-home"
    home.mkdir(exist_ok=True)
    monkeypatch.setattr(Path, "home", staticmethod(lambda: home))
    monkeypatch.setattr(inst, "_http_get_json", lambda *a, **k: None)
    monkeypatch.setattr(sys, "argv", ["install.py", *argv])
    return inst.main()


def _install(monkeypatch, tmp_path, pack, target, *extra) -> int:
    _patch_pack(monkeypatch, pack)
    return _run_cli(
        monkeypatch, tmp_path,
        ["--pack", "reg-pack", "--target", str(target), *extra, "--offline"],
    )


def _uninstall(monkeypatch, tmp_path, pack, target, *extra) -> int:
    _patch_pack(monkeypatch, pack)
    return _run_cli(
        monkeypatch, tmp_path,
        ["--pack", "reg-pack", "--target", str(target), "--uninstall", *extra, "--offline"],
    )


def _upgrade(monkeypatch, tmp_path, pack, target, *extra) -> int:
    _patch_pack(monkeypatch, pack)
    return _run_cli(
        monkeypatch, tmp_path,
        ["--upgrade", "--pack", "reg-pack", "--target", str(target), *extra, "--offline"],
    )


def _reg_path(target: Path) -> Path:
    return target / ".opencode" / "installed-packs.json"


def _read_reg(target: Path) -> dict:
    return json.loads(_reg_path(target).read_text(encoding="utf-8"))


def _snapshot(root: Path) -> dict[str, tuple[int, str, int]]:
    snap: dict[str, tuple[int, str, int]] = {}
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        data = path.read_bytes()
        snap[path.relative_to(root).as_posix()] = (
            len(data),
            hashlib.sha256(data).hexdigest(),
            path.stat().st_mtime_ns,
        )
    return snap


# ---------------------------------------------------------------------------
# 1. B4 — incomplete from a normal install is a superset; retry clears it
# ---------------------------------------------------------------------------


def test_incomplete_superset_then_retry_clears(tmp_path, monkeypatch):
    pack, manifest = _build_pack(tmp_path)
    target = _ws(tmp_path)
    assert _install(monkeypatch, tmp_path, pack, target) == 0
    before = dict(_read_reg(target)["packs"]["reg-pack"])
    assert before["skills"] == ["alpha"]

    _bump(pack, manifest, "2.0.0")
    real = inst.register_plugins_in_config

    def _boom(*a, **k):
        raise RuntimeError("injected mid-pack failure")

    monkeypatch.setattr(inst, "register_plugins_in_config", _boom)
    assert _install(monkeypatch, tmp_path, pack, target) != 0

    entry = _read_reg(target)["packs"]["reg-pack"]
    assert entry.get("incomplete") is True
    assert set(before["files"]) <= set(entry["files"])
    assert entry["skills"] == ["alpha"]
    assert entry["commands"] == ["cmd1"]
    assert entry["agents"] == ["atlas"]
    assert ".opencode/plugin/gw.ts" in json.dumps(entry["plugins_added"])

    monkeypatch.setattr(inst, "register_plugins_in_config", real)
    assert _install(monkeypatch, tmp_path, pack, target) == 0
    entry = _read_reg(target)["packs"]["reg-pack"]
    assert "incomplete" not in entry


def test_incomplete_entry_uninstalls_cleanly(tmp_path, monkeypatch):
    pack, manifest = _build_pack(tmp_path)
    target = _ws(tmp_path)
    assert _install(monkeypatch, tmp_path, pack, target) == 0

    _bump(pack, manifest, "2.0.0")

    def _boom(*a, **k):
        raise RuntimeError("injected mid-pack failure")

    monkeypatch.setattr(inst, "register_plugins_in_config", _boom)
    assert _install(monkeypatch, tmp_path, pack, target) != 0
    monkeypatch.undo()

    monkeypatch.setattr(inst, "find_pack_dir", lambda *a, **k: None)
    monkeypatch.setattr(sys, "argv", [
        "install.py", "--pack", "reg-pack", "--target", str(target),
        "--uninstall", "--offline",
    ])
    assert inst.main() == 0
    assert not (target / ".opencode" / "skills" / "alpha").exists()
    assert not (target / ".opencode" / "mcp").exists()
    assert not (target / ".opencode" / "plugin").exists()


# ---------------------------------------------------------------------------
# 2. B4 — incomplete from --upgrade and from a post-write False
# ---------------------------------------------------------------------------


def test_upgrade_exception_persists_incomplete(tmp_path, monkeypatch):
    pack, manifest = _build_pack(tmp_path)
    target = _ws(tmp_path)
    assert _install(monkeypatch, tmp_path, pack, target) == 0
    before = dict(_read_reg(target)["packs"]["reg-pack"])

    _bump(pack, manifest, "2.0.0")
    real = inst.register_plugins_in_config

    def _boom(*a, **k):
        raise RuntimeError("injected upgrade failure")

    monkeypatch.setattr(inst, "register_plugins_in_config", _boom)
    assert _upgrade(monkeypatch, tmp_path, pack, target) != 0

    entry = _read_reg(target)["packs"]["reg-pack"]
    assert entry.get("incomplete") is True
    assert set(before["files"]) <= set(entry["files"])

    monkeypatch.setattr(inst, "register_plugins_in_config", real)
    assert _upgrade(monkeypatch, tmp_path, pack, target) == 0
    assert "incomplete" not in _read_reg(target)["packs"]["reg-pack"]


def test_post_write_false_persists_incomplete(tmp_path, monkeypatch):
    pack, manifest = _build_pack(tmp_path)
    target = _ws(tmp_path)
    assert _install(monkeypatch, tmp_path, pack, target) == 0
    before = dict(_read_reg(target)["packs"]["reg-pack"])

    _bump(pack, manifest, "2.0.0")
    real_exec = inst._execute_pack_plan

    def _half(plan, ctx, **kwargs):
        real_exec([op for op in plan if op["phase"] <= 1], ctx, **kwargs)
        return False

    monkeypatch.setattr(inst, "_execute_pack_plan", _half)
    assert _upgrade(monkeypatch, tmp_path, pack, target) != 0

    entry = _read_reg(target)["packs"]["reg-pack"]
    assert entry.get("incomplete") is True
    assert set(before["files"]) <= set(entry["files"])

    monkeypatch.setattr(inst, "_execute_pack_plan", real_exec)
    assert _upgrade(monkeypatch, tmp_path, pack, target) == 0
    assert "incomplete" not in _read_reg(target)["packs"]["reg-pack"]


# ---------------------------------------------------------------------------
# 3. B6 — entry merge rules (field presence, unions, OR, version, installed_at)
# ---------------------------------------------------------------------------


def test_merge_rules_preserve_presence_and_union(tmp_path):
    reg_path = _ws(tmp_path) / ".opencode" / "installed-packs.json"
    reg_path.parent.mkdir(parents=True)
    reg_path.write_text(
        json.dumps(
            {
                "packs": {
                    "companion": {
                        "version": "1.0.0",
                        "installed_at": "2024-01-01T00:00:00+00:00",
                        "skills": ["a"],
                        "config_file_created": False,
                    },
                    "petfish-companion-skill": {
                        "version": "2.0.0",
                        "installed_at": "2024-02-01T00:00:00+00:00",
                        "skills": ["b"],
                        "files": [".opencode/x"],
                        "config_file_created": True,
                    },
                },
                "version": "2.0",
            }
        )
        + "\n",
        encoding="utf-8",
    )

    data = inst.load_registry(reg_path)
    packs = data["packs"]
    assert set(packs) == {"petfish-companion-skill"}
    merged = packs["petfish-companion-skill"]
    assert merged["skills"] == ["a", "b"]
    assert merged["version"] == "2.0.0"
    assert merged["installed_at"] == "2024-02-01T00:00:00+00:00"
    assert merged["config_file_created"] is True
    assert merged["files"] == [".opencode/x"]


def test_merge_of_two_legacy_entries_has_no_files_field(tmp_path):
    reg_path = _ws(tmp_path) / ".opencode" / "installed-packs.json"
    reg_path.parent.mkdir(parents=True)
    reg_path.write_text(
        json.dumps(
            {
                "packs": {
                    "companion": {"skills": ["a"]},
                    "petfish-companion-skill": {"skills": ["b"]},
                },
                "version": "2.0",
            }
        )
        + "\n",
        encoding="utf-8",
    )

    merged = inst.load_registry(reg_path)["packs"]["petfish-companion-skill"]
    assert merged["skills"] == ["a", "b"]
    assert "files" not in merged, "a legacy merge must not synthesize files: []"


# ---------------------------------------------------------------------------
# 4. B7 — one alias table, canonical uninstall without a local source
# ---------------------------------------------------------------------------


def test_pack_renames_defined_once_and_series_style_resolves():
    source = (Path(__file__).resolve().parent.parent / "install.py").read_text(
        encoding="utf-8"
    )
    tree = ast.parse(source)
    assignments = [
        node
        for node in tree.body
        if isinstance(node, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id == "PACK_RENAMES" for t in node.targets)
    ]
    assert len(assignments) == 1, "PACK_RENAMES must be defined exactly once"
    assert inst._canonical_pack_key("series-style-governor") == "series-style-governor-pack"


def test_uninstall_by_canonical_name_without_local_source(tmp_path, monkeypatch):
    target = _ws(tmp_path)
    skill = target / ".opencode" / "skills" / "alpha" / "SKILL.md"
    _write(skill, "# alpha\n")
    _write(
        _reg_path(target),
        json.dumps(
            {
                "packs": {
                    "series-style-governor": {
                        "version": "1.0.0",
                        "skills": ["alpha"],
                        "files": [".opencode/skills/alpha/SKILL.md"],
                    }
                },
                "version": "2.0",
            }
        )
        + "\n",
    )
    home = tmp_path / "pf-home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", staticmethod(lambda: home))
    monkeypatch.setattr(inst, "find_pack_dir", lambda *a, **k: None)
    monkeypatch.setattr(inst, "find_pack_dir_enhanced", lambda *a, **k: None)
    monkeypatch.setattr(sys, "argv", [
        "install.py", "--pack", "series-style-governor-pack",
        "--target", str(target), "--uninstall", "--offline",
    ])

    assert inst.main() == 0
    assert not skill.exists()
    assert not _reg_path(target).exists()


# ---------------------------------------------------------------------------
# 5. B11 — community packs under --offline never acquire
# ---------------------------------------------------------------------------


def test_community_upgrade_offline_never_downloads(tmp_path, monkeypatch, capsys):
    target = _ws(tmp_path)
    _write(
        _reg_path(target),
        json.dumps(
            {
                "packs": {"community--owner--repo": {"version": "1.0.0", "files": []}},
                "version": "2.0",
            }
        )
        + "\n",
    )
    calls: list = []
    monkeypatch.setattr(
        inst, "download_community_pack",
        lambda *a, **k: calls.append(a) or None,
    )
    monkeypatch.setattr(inst, "find_pack_dir_enhanced", lambda *a, **k: None)
    home = tmp_path / "pf-home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", staticmethod(lambda: home))
    monkeypatch.setattr(sys, "argv", [
        "install.py", "--upgrade", "--pack", "community/owner/repo",
        "--target", str(target), "--offline",
    ])

    assert inst.main() == 1
    assert calls == [], "offline upgrade must not call the downloader"
    err = capsys.readouterr().err.lower()
    assert "offline" in err or "not available" in err


# ---------------------------------------------------------------------------
# 6. B14 — second --upgrade is a filesystem no-op at CLI level
# ---------------------------------------------------------------------------


def test_second_upgrade_changes_no_file(tmp_path, monkeypatch):
    pack, _manifest = _build_pack(tmp_path)
    target = _ws(tmp_path)
    assert _install(monkeypatch, tmp_path, pack, target) == 0

    assert _upgrade(monkeypatch, tmp_path, pack, target) == 0
    first = _snapshot(target)
    registry_after_first = _read_reg(target)["packs"]["reg-pack"]
    assert "installed_at" in registry_after_first

    assert _upgrade(monkeypatch, tmp_path, pack, target) == 0
    second = _snapshot(target)
    registry_after_second = _read_reg(target)["packs"]["reg-pack"]

    assert first == second, {
        "changed": sorted(set(first) ^ set(second))
        or [p for p in first if first[p] != second.get(p)]
    }
    assert registry_after_first == registry_after_second


# ---------------------------------------------------------------------------
# 7. preexisting_identical survives every removal path
# ---------------------------------------------------------------------------


def _install_with_preexisting(target, pack, monkeypatch, tmp_path, rel: str):
    _write(target / rel, (pack / rel).read_text(encoding="utf-8"))
    assert _install(monkeypatch, tmp_path, pack, target) == 0
    entry = _read_reg(target)["packs"]["reg-pack"]
    assert rel in entry.get("preexisting_identical", [])
    return entry


def test_preexisting_identical_survives_stale_removal(tmp_path, monkeypatch):
    pack, manifest = _build_pack(tmp_path)
    target = _ws(tmp_path)
    rel = ".opencode/commands/cmd1.md"
    _install_with_preexisting(target, pack, monkeypatch, tmp_path, rel)

    manifest["commands"] = []
    _write(pack / ".opencode" / "commands" / "cmd1.md", "# changed\n")
    manifest["version"] = "2.0.0"
    _write(pack / "pack-manifest.json", json.dumps(manifest) + "\n")
    assert _upgrade(monkeypatch, tmp_path, pack, target) == 0
    assert (target / rel).is_file()


def test_preexisting_identical_survives_full_uninstall(tmp_path, monkeypatch):
    pack, _manifest = _build_pack(tmp_path)
    target = _ws(tmp_path)
    rel = ".opencode/commands/cmd1.md"
    _install_with_preexisting(target, pack, monkeypatch, tmp_path, rel)

    assert _uninstall(monkeypatch, tmp_path, pack, target) == 0
    assert (target / rel).is_file()


def test_preexisting_identical_survives_skill_filter(tmp_path, monkeypatch):
    pack, manifest = _build_pack(tmp_path)
    _write(pack / ".opencode" / "skills" / "beta" / "SKILL.md", "# beta\n")
    manifest["skills"] = ["alpha", "beta"]
    _write(pack / "pack-manifest.json", json.dumps(manifest) + "\n")
    target = _ws(tmp_path)
    rel = ".opencode/skills/alpha/SKILL.md"
    _install_with_preexisting(target, pack, monkeypatch, tmp_path, rel)

    assert _uninstall(monkeypatch, tmp_path, pack, target, "--skill", "alpha") == 0
    assert (target / rel).is_file()


def test_preexisting_identical_survives_last_pack_cleanup(tmp_path, monkeypatch):
    pack, _manifest = _build_pack(tmp_path)
    target = _ws(tmp_path)
    rel = ".opencode/skills/alpha/SKILL.md"
    _install_with_preexisting(target, pack, monkeypatch, tmp_path, rel)

    assert _uninstall(monkeypatch, tmp_path, pack, target, "--skill", "alpha") == 0
    assert (target / rel).is_file()


# ---------------------------------------------------------------------------
# 8. Load never writes; commit is atomic
# ---------------------------------------------------------------------------


def test_load_only_upgrade_does_not_write_registry(tmp_path, monkeypatch):
    target = _ws(tmp_path)
    reg = _reg_path(target)
    _write(reg, json.dumps({"packs": {}, "version": "2.0"}) + "\n")
    before = (reg.stat().st_mtime_ns, reg.read_bytes())
    home = tmp_path / "pf-home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", staticmethod(lambda: home))
    monkeypatch.setattr(sys, "argv", ["install.py", "--upgrade", "--target", str(target), "--offline"])

    assert inst.main() == 0
    assert (reg.stat().st_mtime_ns, reg.read_bytes()) == before


def test_registry_commit_is_atomic(tmp_path, monkeypatch):
    reg = _ws(tmp_path) / "installed-packs.json"
    _write(reg, json.dumps({"packs": {}, "version": "2.0"}) + "\n")
    original = reg.read_bytes()

    def _boom(src, dst):
        raise OSError("injected replace failure")

    monkeypatch.setattr(inst.os, "replace", _boom)
    with pytest.raises(OSError):
        inst.save_registry(reg, {"packs": {"p": {"version": "1.0.0"}}, "version": "2.0"})

    assert reg.read_bytes() == original
    assert list(reg.parent.glob("*.tmp-*")) == []

# --- X2: default_agent provenance across alias/canonical merges ------------


def test_x2_merge_previous_from_oldest_claimant(tmp_path):
    target = _ws(tmp_path)
    reg = _reg_path(target)
    _write(
        reg,
        json.dumps(
            {
                "packs": {
                    "companion": {
                        "installed_at": "2024-01-01T00:00:00+00:00",
                        "default_agent_set": "plan",
                        "default_agent_previous": inst._DEFAULT_AGENT_ABSENT,
                        "skills": ["a"],
                    },
                    "petfish-companion-skill": {
                        "installed_at": "2024-02-01T00:00:00+00:00",
                        "default_agent_set": "general",
                        "default_agent_previous": "plan",
                        "skills": ["b"],
                    },
                },
                "version": "2.0",
            }
        )
        + "\n",
    )

    entry = inst.load_registry(reg)["packs"]["petfish-companion-skill"]
    assert entry["default_agent_set"] == "general"
    assert entry["default_agent_previous"] == inst._DEFAULT_AGENT_ABSENT


def test_x2_boolean_claim_is_dropped_in_merge(tmp_path):
    target = _ws(tmp_path)
    reg = _reg_path(target)
    _write(
        reg,
        json.dumps(
            {
                "packs": {
                    "companion": {
                        "installed_at": "2024-01-01T00:00:00+00:00",
                        "default_agent_set": True,
                        "default_agent_previous": inst._DEFAULT_AGENT_ABSENT,
                    },
                    "petfish-companion-skill": {
                        "installed_at": "2024-02-01T00:00:00+00:00",
                        "default_agent_set": True,
                        "default_agent_previous": "plan",
                    },
                },
                "version": "2.0",
            }
        )
        + "\n",
    )

    entry = inst.load_registry(reg)["packs"]["petfish-companion-skill"]
    assert "default_agent_set" not in entry
    assert "default_agent_previous" not in entry


def test_absolute_registry_path_kept_absolute_and_contained(tmp_path):
    """Absolute registry entries stay absolute; only relative ones join the scope."""
    scope = tmp_path / "scope"
    scope.mkdir()
    allowed = tmp_path / "global"
    (allowed / "agents").mkdir(parents=True)
    inside = allowed / "agents" / "a.md"
    # A host-absolute path inside an allowed root is honored as that absolute path.
    assert inst._resolve_registry_path(str(inside), scope) == inside
    assert inst._containment_error(str(inside), scope, [allowed]) is None
    # A host-absolute path outside every allowed root is refused.
    outside = tmp_path / "outside" / "a.md"
    err = inst._containment_error(str(outside), scope, [allowed])
    assert err is not None and "escape" in err
    # A POSIX absolute form is not stripped and re-joined to the scope root
    # (works on any host: we only inspect the constructed path string).
    posix = "/home/u/.config/opencode/agents/a.md"
    resolved = inst._resolve_registry_path(posix, scope)
    rejoined = scope / "home" / "u" / ".config" / "opencode" / "agents" / "a.md"
    assert str(resolved) != str(rejoined)
    assert not str(resolved).startswith(str(scope))

