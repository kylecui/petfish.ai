"""Layout-agnostic agent-directory behavior for scripts/env_switch.py.

Covers both OpenCode agent layouts (``.opencode/agent`` singular and
``.opencode/agents`` plural), the pack-parity check, and the portability check
that rejects model pinning in frontmatter.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


es = _load("env_switch", REPO_ROOT / "scripts" / "env_switch.py")

AGENT_NAMES = [name[:-3] for name in es.NATIVE_AGENT_FILES]  # strip ".md"
PACK_REL = Path("packs") / "core" / "petfish-companion-skill" / ".opencode" / "agents"


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _body(name: str, frontmatter_extra: str = "") -> str:
    return (
        "---\n"
        f"description: Fixture agent {name}\n"
        "mode: primary\n"
        "temperature: 0.2\n"
        f"{frontmatter_extra}"
        "---\n\n"
        f"# {name}\n\n"
        "Fixture body without machine-specific paths.\n"
        "<pf-gov-compatible/>\n"
    )


def _make_layout(root: Path, subdir: str, names, body=lambda name: _body(name)) -> None:
    for name in names:
        _write(root / ".opencode" / subdir / f"{name}.md", body(name))


def test_plural_only_layout(tmp_path: Path) -> None:
    root = tmp_path
    _make_layout(root, "agents", AGENT_NAMES)

    names = es.list_agent_files(root)
    assert len(names) == len(es.NATIVE_AGENT_FILES)

    found = es.find_agent_file(root, "sisyphus")
    assert found is not None
    assert found.parent.name == "agents"
    assert found.parent.parent.name == ".opencode"

    status = es.stack_status(root, root / "missing-global.json")
    assert set(es.NATIVE_AGENT_FILES).issubset(set(status["agent_files"]))
    assert status["agent_dirs"] == [".opencode/agents"]


def test_singular_only_layout(tmp_path: Path) -> None:
    root = tmp_path
    _make_layout(root, "agent", AGENT_NAMES)

    names = es.list_agent_files(root)
    assert len(names) == len(es.NATIVE_AGENT_FILES)

    found = es.find_agent_file(root, "sisyphus")
    assert found is not None
    assert found.parent.name == "agent"

    status = es.stack_status(root, root / "missing-global.json")
    assert set(es.NATIVE_AGENT_FILES).issubset(set(status["agent_files"]))
    assert status["agent_dirs"] == [".opencode/agent"]


def test_both_dirs_singular_wins_and_deduplicates(tmp_path: Path) -> None:
    root = tmp_path
    _make_layout(root, "agents", AGENT_NAMES)
    _write(
        root / ".opencode" / "agent" / "sisyphus.md",
        _body("sisyphus", "temperature: 0.9\n"),
    )

    found = es.find_agent_file(root, "sisyphus")
    assert found is not None
    assert found.parent.name == "agent"

    names = es.list_agent_files(root)
    assert names.count("sisyphus.md") == 1
    assert len(names) == len(es.NATIVE_AGENT_FILES)

    status = es.stack_status(root, root / "missing-global.json")
    assert status["agent_dirs"] == [".opencode/agent", ".opencode/agents"]


def test_no_agent_dir_reports_all_missing(tmp_path: Path) -> None:
    root = tmp_path

    assert es.list_agent_files(root) == []
    assert es.find_agent_file(root, "sisyphus") is None
    missing = es.missing_native_agents(root)
    assert len(missing) == len(es.NATIVE_AGENT_FILES)
    assert set(missing) == set(es.NATIVE_AGENT_FILES)


def _make_pack_parity_root(root: Path, mutate_pack=None) -> None:
    for name in AGENT_NAMES:
        text = _body(name)
        _write(root / ".opencode" / "agents" / f"{name}.md", text)
        pack_text = text if mutate_pack is None or mutate_pack != name else text + "diff\n"
        _write(root / PACK_REL / f"{name}.md", pack_text)


def test_agents_pack_parity_identical(tmp_path: Path) -> None:
    _make_pack_parity_root(tmp_path)
    ok, detail = es.check_agents_pack_parity(tmp_path)
    assert ok is True
    assert detail == "agents=11 identical=11"


def test_agents_pack_parity_mismatch_names_agent(tmp_path: Path) -> None:
    _make_pack_parity_root(tmp_path, mutate_pack="oracle")
    ok, detail = es.check_agents_pack_parity(tmp_path)
    assert ok is False
    assert "oracle.md" in detail
    assert "differs" in detail


def test_agents_pack_parity_missing_pack_file(tmp_path: Path) -> None:
    _make_pack_parity_root(tmp_path)
    (tmp_path / PACK_REL / "metis.md").unlink()
    ok, detail = es.check_agents_pack_parity(tmp_path)
    assert ok is False
    assert "metis.md" in detail
    assert "missing pack copy" in detail


def test_agents_portable_ok_without_model(tmp_path: Path) -> None:
    _make_layout(tmp_path, "agents", AGENT_NAMES)
    ok, detail = es.check_agents_portable(tmp_path)
    assert ok is True, detail
    assert "markers=11" in detail


def test_agents_portable_rejects_model_pin(tmp_path: Path) -> None:
    _make_layout(tmp_path, "agents", AGENT_NAMES)

    def pinned(name: str) -> str:
        if name == "atlas":
            return _body(name, "model: some-provider/some-model\n")
        return _body(name)

    _make_layout(tmp_path, "agents", ["atlas"], body=pinned)
    ok, detail = es.check_agents_portable(tmp_path)
    assert ok is False
    assert "atlas.md" in detail
    assert "model" in detail


# --- Project provider/agent wiring (epistemic-harness gateway trial) ---------

HARNESS_MODELS = {
    "zhipu-glm-5.4",
    "zhipu-glm-5.3-flash",
    "kimi-k3.1-pro",
    "kimi-for-coding",
    "opencode-deepseek-v4.1-flash",
    "workbuddy-hy4",
    "workbuddy-glm-5.4",
    "copilot-claude-fable-5.2",
    "copilot-claude-sonnet-5.5",
    "google-ai-gemini-4-neon",
    "google-ai-gemini-4-hydrogen",
}


def _project_config() -> dict:
    return json.loads((REPO_ROOT / "opencode.json").read_text(encoding="utf-8"))


def test_project_provider_declares_harness_gateway() -> None:
    harness = _project_config()["provider"]["harness"]
    assert harness["npm"] == "@ai-sdk/openai-compatible"
    assert harness["name"] == "Epistemic Harness Gateway"
    assert harness["options"]["baseURL"] == "http://127.0.0.1:8787/v1"
    assert harness["options"]["apiKey"] == "local-harness-proxy"
    assert set(harness["models"]) == HARNESS_MODELS
    for model_id, entry in harness["models"].items():
        assert entry["name"].startswith("Harness: "), model_id
        assert entry["limit"]["context"] > 0, model_id
        assert entry["limit"]["output"] > 0, model_id


def test_only_readonly_agents_route_through_harness() -> None:
    agents = _project_config()["agent"]
    assert agents["explore"]["model"] == "harness/zhipu-glm-5.3-flash"
    assert agents["librarian"]["model"] == "harness/zhipu-glm-5.3-flash"

    untouched = {
        "sisyphus": "zhipuai-coding-plan/glm-5.3-flash",
        "atlas": "zhipuai-coding-plan/glm-5.4",
        "sisyphus-junior": "opencode-go/deepseek-v4.1-flash",
        "hephaestus": "opencode-go/deepseek-v4.1-flash",
        "oracle": "kimi-code-plan-cn/k3.1-pro",
        "metis": "zhipuai-coding-plan/glm-5.4",
        "momus": "zhipuai-coding-plan/glm-5.4",
        "prometheus": "zhipuai-coding-plan/glm-5.4",
        "multimodal-looker": "zhipuai-coding-plan/glm-5.3-flash",
    }
    for name, model in untouched.items():
        assert agents[name]["model"] == model, name

    harness_agents = {
        name
        for name, body in agents.items()
        if isinstance(body.get("model"), str)
        and body["model"].startswith("harness/")
    }
    assert harness_agents == {"explore", "librarian"}
