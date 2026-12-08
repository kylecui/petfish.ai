"""Pre-release check 8 — topic plugin parity & manifest channel (topic-mgmt-return C6).

Three copies of each topic plugin must be byte-identical, and the fish-trail
manifest `plugins` channel must list exactly the two topic plugins with an
explicit boolean `options.enabled`. The shelved fish-trail-compaction must
stay out of the channel.
"""

from __future__ import annotations

import hashlib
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

INJECT = "system-prompt-context-inject.ts"
FILTER = "topic-context-filter.ts"
PLUGIN_TEXT = 'export const PLUGIN_VERSION = "1.0.0"\n'

GOOD_MANIFEST = {
    "name": "fish-trail",
    "version": "1.4.0",
    "plugins": [
        {
            "source": f".opencode/plugin/{INJECT}",
            "target": f".opencode/plugin/{INJECT}",
            "options": {"enabled": False, "maxTopics": 5},
        },
        {
            "source": f".opencode/plugin/{FILTER}",
            "target": f".opencode/plugin/{FILTER}",
            "options": {"enabled": True, "mode": "shadow"},
        },
    ],
}

ALL_CHECKS = (
    "check_ci_green",
    "check_install",
    "check_installed_payload",
    "check_market_refs",
    "check_agents_rules_sync",
    "check_pack_version_drift",
    "check_plugin_contracts",
    "check_topic_plugin_parity",
    "check_companion_parity",
)


def _md5(text: str) -> str:
    return hashlib.md5(text.encode("utf-8")).hexdigest()


def _copy_text(name: str) -> str:
    return f"// {name}\n{PLUGIN_TEXT}"


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(text.encode("utf-8"))


def _repo(root: Path, manifest: dict | None = None) -> Path:
    """Minimal repo fixture: 2 topic plugins x 3 identical copies + manifest."""
    for name in pre.TOPIC_PLUGIN_FILES:
        for rel in pre.TOPIC_PLUGIN_COPIES:
            _write(root / rel.format(name=name), _copy_text(name))
    _write(root / pre.TOPIC_MANIFEST, json.dumps(GOOD_MANIFEST if manifest is None else manifest))
    return root


def _run(repo_root: Path | None = None) -> "tuple[bool, list[str]]":
    """Call check 8 in isolation; return (passed, failures it appended)."""
    before = len(pre.failures)
    try:
        passed = pre.check_topic_plugin_parity(repo_root)
        return passed, list(pre.failures[before:])
    finally:
        del pre.failures[before:]


def _drift_message(name: str, hashes: "dict[str, str]") -> str:
    return (
        f"Topic plugin parity: {name}: copies drifted (md5) — "
        + ", ".join(f"{rel.format(name=name)}={h[:8]}" for rel, h in hashes.items())
    )


def _manifest_with_filter_entry(entry) -> dict:
    manifest = json.loads(json.dumps(GOOD_MANIFEST))
    manifest["plugins"][1] = entry
    return manifest


def _stub_all_checks(monkeypatch, on_check8=None) -> "list[str]":
    """Replace every main() check with a recorder; return the call log."""
    calls: "list[str]" = []

    def _make(name):
        def _inner(*_args, **_kwargs):
            calls.append(name)
            if name == "check_topic_plugin_parity" and on_check8:
                on_check8()

        return _inner

    for name in ALL_CHECKS:
        monkeypatch.setattr(pre, name, _make(name))
    del pre.failures[:]
    return calls


class TestRealRepo:
    def test_parity_passes_on_real_repo_root(self):
        passed, new = _run(REPO_ROOT)
        assert passed is True
        assert new == []

    def test_default_repo_root_is_module_repo_root(self, tmp_path, monkeypatch):
        _repo(tmp_path)
        _write(tmp_path / "lib" / "plugin" / INJECT, "// drifted\n")
        monkeypatch.setattr(pre, "REPO_ROOT", tmp_path)

        passed, new = _run()

        assert passed is False
        assert new == [
            _drift_message(
                INJECT,
                {
                    ".opencode/plugin/{name}": _md5(_copy_text(INJECT)),
                    "lib/plugin/{name}": _md5("// drifted\n"),
                    "packs/core/fish-trail/.opencode/plugin/{name}": _md5(_copy_text(INJECT)),
                },
            )
        ]


class TestCopies:
    def test_identical_copies_pass(self, tmp_path):
        passed, new = _run(_repo(tmp_path))
        assert passed is True
        assert new == []

    @pytest.mark.parametrize("rel", list(pre.TOPIC_PLUGIN_COPIES))
    def test_one_drifted_copy_fails(self, tmp_path, rel):
        _repo(tmp_path)
        _write(tmp_path / rel.format(name=INJECT), "// drifted\n")

        passed, new = _run(tmp_path)

        assert passed is False
        hashes = {r: _md5("// drifted\n" if r == rel else _copy_text(INJECT)) for r in pre.TOPIC_PLUGIN_COPIES}
        assert new == [_drift_message(INJECT, hashes)]

    def test_one_missing_copy_fails(self, tmp_path):
        _repo(tmp_path)
        (tmp_path / ".opencode" / "plugin" / FILTER).unlink()

        passed, new = _run(tmp_path)

        assert passed is False
        assert new == [f"Topic plugin parity: {FILTER}: missing copy .opencode/plugin/{FILTER}"]

    def test_crlf_vs_lf_is_drift(self, tmp_path):
        _repo(tmp_path)
        path = tmp_path / "lib" / "plugin" / FILTER
        crlf_text = _copy_text(FILTER).replace("\n", "\r\n")
        path.write_bytes(crlf_text.encode("utf-8"))

        passed, new = _run(tmp_path)

        assert passed is False
        hashes = {r: _md5(crlf_text if r == "lib/plugin/{name}" else _copy_text(FILTER)) for r in pre.TOPIC_PLUGIN_COPIES}
        assert new == [_drift_message(FILTER, hashes)]


class TestManifestChannel:
    @pytest.mark.parametrize("enabled", [True, False])
    def test_either_explicit_boolean_enabled_passes(self, tmp_path, enabled):
        manifest = json.loads(json.dumps(GOOD_MANIFEST))
        manifest["plugins"][0]["options"]["enabled"] = enabled
        manifest["plugins"][1]["options"]["enabled"] = enabled

        passed, new = _run(_repo(tmp_path, manifest))

        assert passed is True
        assert new == []

    @pytest.mark.parametrize(
        "entry",
        [
            {
                "source": f".opencode/plugin/{FILTER}",
                "target": f".opencode/plugin/{FILTER}",
                "options": {"mode": "shadow"},
            },
            {
                "source": f".opencode/plugin/{FILTER}",
                "target": f".opencode/plugin/{FILTER}",
            },
            {
                "source": f".opencode/plugin/{FILTER}",
                "target": f".opencode/plugin/{FILTER}",
                "options": {"enabled": "false"},
            },
            f".opencode/plugin/{FILTER}",
        ],
        ids=["no-key", "no-options", "non-bool", "plain-string"],
    )
    def test_entry_without_explicit_boolean_enabled_fails(self, tmp_path, entry):
        passed, new = _run(_repo(tmp_path, _manifest_with_filter_entry(entry)))

        assert passed is False
        assert new == [f"Topic plugin parity: 'plugins' entry #2 ({FILTER}) lacks an explicit boolean 'options.enabled'"]

    def test_third_entry_fails(self, tmp_path):
        manifest = json.loads(json.dumps(GOOD_MANIFEST))
        manifest["plugins"].append(
            {
                "source": ".opencode/plugin/other.ts",
                "target": ".opencode/plugin/other.ts",
                "options": {"enabled": True},
            }
        )

        passed, new = _run(_repo(tmp_path, manifest))

        assert passed is False
        assert "Topic plugin parity: 'plugins' channel has 3 entry(ies), expected exactly 2" in new
        assert any("entry #3 does not target exactly one topic plugin" in m for m in new)

    def test_duplicate_entry_for_same_plugin_fails(self, tmp_path):
        manifest = json.loads(json.dumps(GOOD_MANIFEST))
        manifest["plugins"].append(dict(manifest["plugins"][0]))

        passed, new = _run(_repo(tmp_path, manifest))

        assert passed is False
        assert any("has 3 entry(ies)" in m for m in new)
        assert any(f"duplicate entries for {INJECT}" in m for m in new)

    def test_shelved_compaction_in_channel_fails(self, tmp_path):
        manifest = json.loads(json.dumps(GOOD_MANIFEST))
        manifest["plugins"].append(
            {
                "source": ".opencode/plugin/fish-trail-compaction.ts",
                "target": ".opencode/plugin/fish-trail-compaction.ts",
                "options": {"enabled": True},
            }
        )

        passed, new = _run(_repo(tmp_path, manifest))

        assert passed is False
        assert any("references shelved fish-trail-compaction" in m for m in new)

    def test_compaction_replacing_a_topic_plugin_fails(self, tmp_path):
        manifest = _manifest_with_filter_entry(
            {
                "source": ".opencode/plugin/fish-trail-compaction.ts.disabled",
                "target": ".opencode/plugin/fish-trail-compaction.ts.disabled",
                "options": {"enabled": False},
            }
        )

        passed, new = _run(_repo(tmp_path, manifest))

        assert passed is False
        assert any("references shelved fish-trail-compaction" in m for m in new)
        assert any(f"has no entry for {FILTER}" in m for m in new)

    def test_single_entry_fails(self, tmp_path):
        manifest = json.loads(json.dumps(GOOD_MANIFEST))
        manifest["plugins"] = manifest["plugins"][:1]

        passed, new = _run(_repo(tmp_path, manifest))

        assert passed is False
        assert any("has 1 entry(ies)" in m for m in new)
        assert any(f"has no entry for {FILTER}" in m for m in new)

    @pytest.mark.parametrize("channel", [{INJECT: {"enabled": True}}, None, "plugins"])
    def test_channel_not_a_list_fails(self, tmp_path, channel):
        manifest = json.loads(json.dumps(GOOD_MANIFEST))
        manifest["plugins"] = channel

        passed, new = _run(_repo(tmp_path, manifest))

        assert passed is False
        assert any("'plugins' channel missing or not a list" in m for m in new)

    def test_channel_absent_fails(self, tmp_path):
        manifest = json.loads(json.dumps(GOOD_MANIFEST))
        del manifest["plugins"]

        passed, new = _run(_repo(tmp_path, manifest))

        assert passed is False
        assert any("'plugins' channel missing or not a list" in m for m in new)

    def test_manifest_unparseable_fails_without_raising(self, tmp_path):
        _repo(tmp_path)
        _write(tmp_path / pre.TOPIC_MANIFEST, "{not json")

        passed, new = _run(tmp_path)

        assert passed is False
        assert any("unreadable" in m for m in new)

    def test_manifest_missing_fails(self, tmp_path):
        _repo(tmp_path)
        (tmp_path / pre.TOPIC_MANIFEST).unlink()

        passed, new = _run(tmp_path)

        assert passed is False
        assert any(f"{pre.TOPIC_MANIFEST}: missing" in m for m in new)


class TestMainWiring:
    def test_main_runs_check8_last_and_exits_clean(self, monkeypatch):
        calls = _stub_all_checks(monkeypatch)

        with pytest.raises(SystemExit) as exc:
            pre.main()

        assert calls == list(ALL_CHECKS)
        assert exc.value.code == 0

    def test_main_exits_1_when_check8_appends_failure(self, monkeypatch):
        def _append_failure():
            pre.failures.append("Topic plugin parity: drifted")

        _stub_all_checks(monkeypatch, on_check8=_append_failure)

        with pytest.raises(SystemExit) as exc:
            pre.main()

        assert exc.value.code == 1
        assert pre.failures == ["Topic plugin parity: drifted"]
        del pre.failures[:]
