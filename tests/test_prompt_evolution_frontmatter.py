"""Frontmatter validation and agent lookup for scripts/prompt_evolution.py.

The agent files were made portable: their frontmatter no longer pins ``model``
(bindings live in the project ``opencode.json``), so a valid complete-replacement
frontmatter needs only ``description`` and ``mode``.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


pe = _load("prompt_evolution", REPO_ROOT / "scripts" / "prompt_evolution.py")


def _replacement(frontmatter: str) -> str:
    return f"---\n{frontmatter}\n---\n\n# Agent\n\nBody\n<pf-gov-compatible/>\n"


def test_frontmatter_ok_without_model() -> None:
    text = _replacement("description: Does a thing\nmode: primary\ntemperature: 0.3")
    assert pe.frontmatter_errors(text) == []


def test_frontmatter_ok_with_model_present() -> None:
    text = _replacement("description: Does a thing\nmode: primary\nmodel: x/y")
    assert pe.frontmatter_errors(text) == []


def test_frontmatter_missing_description() -> None:
    text = _replacement("mode: primary\ntemperature: 0.3")
    errors = pe.frontmatter_errors(text)
    assert any("description" in error for error in errors)


def test_frontmatter_missing_mode() -> None:
    text = _replacement("description: Does a thing\ntemperature: 0.3")
    errors = pe.frontmatter_errors(text)
    assert any("mode" in error for error in errors)


def test_frontmatter_missing_block() -> None:
    text = "# Agent\n\nNo frontmatter here\n"
    errors = pe.frontmatter_errors(text)
    assert errors and "frontmatter" in errors[0]


def test_find_agent_file_finds_plural_only(tmp_path: Path) -> None:
    target = tmp_path / ".opencode" / "agents" / "sisyphus.md"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(_replacement("description: x\nmode: primary"), encoding="utf-8")

    found = pe.find_agent_file(tmp_path, "sisyphus")
    assert found == target

    # helper-level lookup is root-parameterizable, so no heavy refactor was needed
    found_with_suffix = pe.find_agent_file(tmp_path, "sisyphus.md")
    assert found_with_suffix == target


def test_find_agent_file_prefers_singular(tmp_path: Path) -> None:
    plural = tmp_path / ".opencode" / "agents" / "sisyphus.md"
    singular = tmp_path / ".opencode" / "agent" / "sisyphus.md"
    plural.parent.mkdir(parents=True, exist_ok=True)
    singular.parent.mkdir(parents=True, exist_ok=True)
    plural.write_text("plural\n", encoding="utf-8")
    singular.write_text("singular\n", encoding="utf-8")

    assert pe.find_agent_file(tmp_path, "sisyphus") == singular
