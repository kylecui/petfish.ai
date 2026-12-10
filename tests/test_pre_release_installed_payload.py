"""Tests for the strengthened pre-release gates.

Covers the pure helpers added to ``scripts/pre_release_check.py``:
  * semver comparison (``version_tuple`` / ``is_version_greater``)
  * relative-import closure resolver
  * three-tree byte-parity helper
  * ``assert_installed_payload`` — pointable at any installed/fixture target

These tests are platform-neutral (Windows, Linux CI, Linux container) and never
run the real installer (the installed-payload GATE does that once via the CLI).
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


pre = _load("pre_release_check", REPO_ROOT / "scripts" / "pre_release_check.py")


# ---------------------------------------------------------------------------
# Semver comparison
# ---------------------------------------------------------------------------
class TestVersionGreater:
    @pytest.mark.parametrize(
        "candidate, baseline, expected",
        [
            ("1.13.0", "1.12.0", True),
            ("1.12.0", "1.12.0", False),
            ("1.10.0", "1.12.0", False),
            ("1.2.10", "1.2.9", True),
            ("2.0", "1.9.9", True),
        ],
    )
    def test_is_version_greater(self, candidate, baseline, expected):
        assert pre.is_version_greater(candidate, baseline) is expected

    def test_version_tuple_parses(self):
        assert pre.version_tuple("1.13.0") == (1, 13, 0)
        assert pre.version_tuple("2.0") == (2, 0)
        assert pre.version_tuple("v3.8.0") == (3, 8, 0)

    def test_non_semver_raises_and_is_not_greater(self):
        # Design: version_tuple raises ValueError; is_version_greater returns False.
        with pytest.raises(ValueError):
            pre.version_tuple("not-a-version")
        assert pre.is_version_greater("not-a-version", "1.0.0") is False
        assert pre.is_version_greater("1.0.0", "also-bad") is False


# ---------------------------------------------------------------------------
# Relative-import closure resolver
# ---------------------------------------------------------------------------
def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


class TestImportResolver:
    def test_resolves_ts_json_and_parent_specifiers(self, tmp_path):
        entry = _write(
            tmp_path / "pkg" / "a.ts",
            'import { b } from "./b"\n'
            'import data from "./data.json"\n'
            'import { up } from "../up"\n',
        )
        _write(tmp_path / "pkg" / "b.ts", "export const b = 1\n")
        _write(tmp_path / "pkg" / "data.json", "{}\n")
        _write(tmp_path / "up.ts", "export const up = 1\n")

        assert pre.find_unresolved_imports([entry]) == []

    def test_reports_unresolved_specifier_by_name(self, tmp_path):
        entry = _write(tmp_path / "pkg" / "a.ts", 'import { m } from "./missing"\n')

        problems = pre.find_unresolved_imports([entry])

        assert len(problems) == 1
        assert "./missing" in problems[0]

    def test_transitive_unresolved_is_reported(self, tmp_path):
        entry = _write(tmp_path / "pkg" / "a.ts", 'import { b } from "./b"\n')
        _write(tmp_path / "pkg" / "b.ts", 'import { c } from "./c"\n')

        problems = pre.find_unresolved_imports([entry])

        assert any("./c" in p for p in problems)


# ---------------------------------------------------------------------------
# Three-tree byte parity
# ---------------------------------------------------------------------------
class TestTreeParity:
    def _trees(self, tmp_path):
        trees = [tmp_path / name for name in ("one", "two", "three")]
        for tree in trees:
            tree.mkdir()
        return trees

    def test_identical_trees_pass(self, tmp_path):
        trees = self._trees(tmp_path)
        for tree in trees:
            _write(tree / "lib" / "x.ts", "export const x = 1\n")

        assert pre.check_tree_parity(trees, ["lib/x.ts"]) == []

    def test_one_byte_difference_fails_naming_file(self, tmp_path):
        trees = self._trees(tmp_path)
        for tree in trees:
            _write(tree / "lib" / "x.ts", "export const x = 1\n")
        _write(trees[1] / "lib" / "x.ts", "export const x = 2\n")

        problems = pre.check_tree_parity(trees, ["lib/x.ts"])

        assert len(problems) == 1
        assert "lib/x.ts" in problems[0]
        assert "mismatch" in problems[0].lower()

    def test_missing_in_one_tree_fails(self, tmp_path):
        trees = self._trees(tmp_path)
        _write(trees[0] / "lib" / "x.ts", "export const x = 1\n")
        _write(trees[1] / "lib" / "x.ts", "export const x = 1\n")
        # trees[2] lacks the file deliberately

        problems = pre.check_tree_parity(trees, ["lib/x.ts"])

        assert len(problems) == 1
        assert "lib/x.ts" in problems[0]
        assert "missing in" in problems[0]


# ---------------------------------------------------------------------------
# assert_installed_payload — pointable fixture target
# ---------------------------------------------------------------------------
PACK = "petfish-companion-skill"
GOVERNANCE = "import { x } from './lib/x'\n"
EPISTEMIC = "import { x } from './lib/x'\n"
MODEL_ROUTER = "import { x } from './lib/x'\n"
LIB_X = "export const x = 1\n"


def _base_registry(agent_paths=None):
    return {
        "packs": {
            PACK: {
                "plugin_assets": [".opencode/plugin/lib/x.ts"],
                "agent_paths": agent_paths
                if agent_paths is not None
                else [".opencode/agents/a.md", ".opencode/agents/b.md"],
            }
        }
    }


def _base_config(plugin=None):
    return {
        "plugin": plugin
        if plugin is not None
        else [
            ".opencode/plugin/governance.ts",
            [".opencode/plugin/epistemic.ts", {"enabled": False}],
            [".opencode/plugin/model-router.ts", {"enabled": True}],
        ]
    }


def _build_target(tmp_path, *, config=None, registry=None):
    """A correct installed-target fixture; callers break one aspect at a time."""
    target = tmp_path / "target"
    src_lib = tmp_path / "src_lib"
    _write(src_lib / "x.ts", LIB_X)
    _write(target / ".opencode" / "plugin" / "governance.ts", GOVERNANCE)
    _write(target / ".opencode" / "plugin" / "epistemic.ts", EPISTEMIC)
    _write(target / ".opencode" / "plugin" / "model-router.ts", MODEL_ROUTER)
    _write(target / ".opencode" / "plugin" / "lib" / "x.ts", LIB_X)
    _write(target / ".opencode" / "agents" / "a.md", "agent a\n")
    _write(target / ".opencode" / "agents" / "b.md", "agent b\n")
    cfg = _base_config() if config is None else config
    _write(target / "opencode.json", json.dumps(cfg))
    reg = _base_registry() if registry is None else registry
    _write(target / ".opencode" / "installed-packs.json", json.dumps(reg))
    return target, src_lib


def _problems(target, src_lib, agents=("a", "b")):
    ok, problems = pre.assert_installed_payload(target, list(agents), src_lib)
    return ok, problems


class TestAssertInstalledPayload:
    def test_correct_fixture_passes(self, tmp_path):
        target, src_lib = _build_target(tmp_path)

        ok, problems = _problems(target, src_lib)

        assert ok is True, problems
        assert problems == []

    def test_missing_lib_file_fails_naming_path(self, tmp_path):
        target, src_lib = _build_target(tmp_path)
        (target / ".opencode" / "plugin" / "lib" / "x.ts").unlink()

        ok, problems = _problems(target, src_lib)

        assert ok is False
        assert any(".opencode/plugin/lib/x.ts" in p for p in problems), problems

    def test_lib_registered_as_plugin_fails(self, tmp_path):
        cfg = _base_config(
            [
                ".opencode/plugin/governance.ts",
                ".opencode/plugin/epistemic.ts",
                ".opencode/plugin/lib/x.ts",
            ]
        )
        target, src_lib = _build_target(tmp_path, config=cfg)

        ok, problems = _problems(target, src_lib)

        assert ok is False
        assert any("registers lib path as plugin" in p and "lib/x.ts" in p for p in problems), problems

    def test_default_agent_present_fails(self, tmp_path):
        cfg = _base_config()
        cfg["default_agent"] = "sisyphus"
        target, src_lib = _build_target(tmp_path, config=cfg)

        ok, problems = _problems(target, src_lib)

        assert ok is False
        assert any("default_agent" in p for p in problems), problems

    def test_declared_agent_missing_fails_naming_path(self, tmp_path):
        target, src_lib = _build_target(tmp_path)
        (target / ".opencode" / "agents" / "a.md").unlink()

        ok, problems = _problems(target, src_lib)

        assert ok is False
        assert any(".opencode/agents/a.md" in p for p in problems), problems

    def test_registry_agent_paths_mismatch_fails(self, tmp_path):
        registry = _base_registry(agent_paths=[".opencode/agents/a.md"])
        target, src_lib = _build_target(tmp_path, registry=registry)

        ok, problems = _problems(target, src_lib)

        assert ok is False
        assert any(
            "agent_paths" in p and ".opencode/agents/b.md" in p for p in problems
        ), problems
