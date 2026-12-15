"""verify_install.py — silent-OFF WARN for topic injection + topic plugin status table.

topic-mgmt-return C1b/C3. The script runs in-process against a temp "installed
project" (Path.cwd() is the fixture) with the release lookup stubbed offline.

Three-state semantics (shared with the plugin): explicit enabled:false is OFF
and warn-worthy once the context pack is installed; explicit true is ON; a
missing key or plain-string registration is ON (legacy) and must not warn.
"""

from __future__ import annotations

import json
import re
import runpy
import shutil
import urllib.request
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = (
    REPO_ROOT
    / "packs"
    / "core"
    / "petfish-companion-skill"
    / ".opencode"
    / "skills"
    / "fish-brain"
    / "scripts"
    / "verify_install.py"
)

INJECT = "system-prompt-context-inject.ts"
FILTER = "topic-context-filter.ts"
TOPIC_PLUGINS = (INJECT, FILTER)
SHIPPED_DIR = Path("packs") / "core" / "fish-trail" / ".opencode" / "plugin"
STATE_FILE = Path(".petfish") / "fish-trail" / "injected-block-state.json"
ROW = "话题注入"
TABLE_HEADER = "  topic 插件状态:"
BASE_ENTRIES = [
    [".opencode/plugin/system-prompt-rules.ts", {"mode": "all"}],
    [".opencode/plugin/companion-gateway.ts", {"enabled": True}],
]
TS = r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}"
WARN_ROW, PASS_ROW, SKIP_ROW = "  [\u26a0WARN]", "  [\u2713PASS]", "  [\u2013SKIP]"


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _offline(*_args, **_kwargs):
    raise OSError("offline")


def _project(
    root: Path,
    *,
    plugin_entries: "list | None" = None,
    topic_plugins: bool = True,
    installed: "str | None" = None,
    shipped: "str | None" = None,
    fish_trail: bool = True,
    state: "str | None" = None,
) -> Path:
    """A healthy install: every pre-existing check PASSes, so the exit code reflects only the topic checks."""
    plugins = root / ".opencode" / "plugin"
    _write(plugins / "system-prompt-rules.ts", "// rules\n")
    _write(
        plugins / "companion-gateway.ts",
        'const a = "skill-index.json"; const b = "domains"; const c = "Skill Vault";'
        ' const d = "marketplace_search";\n',
    )
    if topic_plugins:
        for name in TOPIC_PLUGINS:
            version = f'export const PLUGIN_VERSION = "{installed}"\n' if installed else ""
            _write(plugins / name, f"// {name}\n{version}")
    if shipped:
        for name in TOPIC_PLUGINS:
            _write(root / SHIPPED_DIR / name, f'export const PLUGIN_VERSION = "{shipped}"\n')
    if plugin_entries is None:
        plugin_entries = list(BASE_ENTRIES)
        if topic_plugins:
            plugin_entries += [
                [f".opencode/plugin/{INJECT}", {"enabled": True}],
                [f".opencode/plugin/{FILTER}", {"enabled": False}],
            ]
    _write(
        root / "opencode.json",
        json.dumps({"plugin": plugin_entries, "mcp": {"skill-vault": {"command": "uv"}}}),
    )
    _write(root / ".opencode" / "mcp" / "skill-vault" / "server.py", 'print("all pass")\n')
    _write(root / ".opencode" / "agents-rules" / "petfish-companion.md", "# Gateway Trace\n")
    _write(root / ".opencode" / "agents-rules" / "petfish-toolchain.md", "# toolchain\n")
    _write(
        root / ".opencode" / "skill-index.json",
        json.dumps(
            {
                "skills": [{"name": "s", "pack": "p"}],
                "domains": {"d": ["x"]},
                "available_packs": {"market": ["m"]},
            }
        ),
    )
    packs = {"petfish-companion-skill": {"version": "1.9.3"}}
    if fish_trail:
        packs["fish-trail"] = {"version": "1.4.0"}
    _write(root / ".opencode" / "installed-packs.json", json.dumps({"packs": packs}))
    _write(root / ".opencode" / "commands" / "petfish.md", "/petfish load\n")
    if state is not None:
        _write(root / STATE_FILE, state)
    return root


def _run(monkeypatch, capsys, root: Path) -> "tuple[int, str]":
    """Run verify_install.py with cwd=root; return (exit code, stdout)."""
    monkeypatch.chdir(root)
    monkeypatch.setattr(urllib.request, "urlopen", _offline)
    with pytest.raises(SystemExit) as exc:
        runpy.run_path(str(SCRIPT), run_name="__main__")
    assert isinstance(exc.value.code, int)
    return exc.value.code, capsys.readouterr().out


def _row(out: str) -> str:
    rows = [line for line in out.splitlines() if f"] {ROW} " in line]
    assert len(rows) == 1, out
    return rows[0]


def _warn_rows(out: str) -> "list[str]":
    return [line for line in out.splitlines() if line.startswith(WARN_ROW)]


def _table(out: str) -> "dict[str, list[str]]":
    lines = out.splitlines()
    start = lines.index(TABLE_HEADER)
    table = {}
    for line in lines[start + 2 :]:
        if not line.startswith("    "):
            break
        cells = re.split(r"\s{2,}", line.strip())
        table[cells[0]] = cells[1:]
    assert set(table) == set(TOPIC_PLUGINS), out
    return table


class TestSilentOffWarn:
    def test_explicit_enabled_false_warns_with_fix(self, tmp_path, capsys, monkeypatch):
        root = _project(
            tmp_path,
            plugin_entries=BASE_ENTRIES
            + [
                [f".opencode/plugin/{INJECT}", {"enabled": False, "maxTopics": 5}],
                [f".opencode/plugin/{FILTER}", {"enabled": False}],
            ],
        )

        code, out = _run(monkeypatch, capsys, root)

        row = _row(out)
        assert row.startswith("  [\u26a0WARN]")
        assert INJECT in row and '"enabled"' in row and "true" in row
        assert " / 1 WARN / 0 FAIL /" in out
        assert code == 0

    @pytest.mark.parametrize(
        "path_form",
        ["relative", "file-url", "absolute"],
    )
    def test_registration_is_matched_in_every_path_form(self, tmp_path, capsys, monkeypatch, path_form):
        rel = f".opencode/plugin/{INJECT}"
        path = {"relative": rel, "file-url": f"file://{rel}", "absolute": (tmp_path / rel).as_posix()}[path_form]

        code, out = _run(monkeypatch, capsys, _project(tmp_path, plugin_entries=BASE_ENTRIES + [[path, {"enabled": False}]]))

        assert _row(out).startswith("  [\u26a0WARN]")
        assert code == 0

    def test_plain_string_registration_does_not_warn(self, tmp_path, capsys, monkeypatch):
        root = _project(tmp_path, plugin_entries=BASE_ENTRIES + [f".opencode/plugin/{INJECT}"])

        code, out = _run(monkeypatch, capsys, root)

        row = _row(out)
        assert row.startswith("  [\u2713PASS]")
        assert "legacy" in row
        assert _warn_rows(out) == []
        assert code == 0
        assert _table(out)[INJECT][2] == "absent(=ON)"

    def test_tuple_without_enabled_key_does_not_warn(self, tmp_path, capsys, monkeypatch):
        root = _project(
            tmp_path,
            plugin_entries=BASE_ENTRIES + [[f".opencode/plugin/{INJECT}", {"maxTopics": 5, "detectionMode": "disk"}]],
        )

        code, out = _run(monkeypatch, capsys, root)

        assert _row(out).startswith("  [\u2713PASS]")
        assert _warn_rows(out) == []
        assert code == 0

    def test_explicit_true_passes(self, tmp_path, capsys, monkeypatch):
        code, out = _run(monkeypatch, capsys, _project(tmp_path))

        assert "enabled=true" in _row(out)
        assert " / 0 WARN / 0 FAIL /" in out
        assert code == 0

    def test_unregistered_plugin_warns(self, tmp_path, capsys, monkeypatch):
        root = _project(tmp_path, plugin_entries=BASE_ENTRIES + [[f".opencode/plugin/{FILTER}", {"enabled": False}]])

        code, out = _run(monkeypatch, capsys, root)

        row = _row(out)
        assert row.startswith("  [\u26a0WARN]")
        assert "注册" in row and f'[".opencode/plugin/{INJECT}", {{"enabled": true}}]' in row
        assert code == 0

    def test_registered_pack_without_plugin_files_warns(self, tmp_path, capsys, monkeypatch):
        code, out = _run(monkeypatch, capsys, _project(tmp_path, topic_plugins=False))

        row = _row(out)
        assert row.startswith("  [\u26a0WARN]")
        assert f"缺 {INJECT}" in row and "--force" in row
        assert code == 0

    def test_no_context_pack_skips_silently(self, tmp_path, capsys, monkeypatch):
        code, out = _run(
            monkeypatch, capsys, _project(tmp_path, topic_plugins=False, fish_trail=False, plugin_entries=BASE_ENTRIES)
        )

        assert _row(out).startswith("  [\u2013SKIP]")
        assert TABLE_HEADER not in out
        assert " / 0 WARN / 0 FAIL /" in out
        assert code == 0


V2_PACK_PLUGIN_DIR = Path("packs") / "core" / "fish-trail" / ".opencode" / "plugin" / "v2"


def _v2_entry(base: str, options: "dict | None" = None) -> dict:
    name = base[:-3] if base.endswith(".ts") else base
    return {
        "package": f"./.opencode/petfish-plugins/v2/{name}",
        "options": dict(options or {}),
    }


def _project_v2(
    root: Path,
    *,
    plugin_entries: "list | None" = None,
    topic_plugins: bool = True,
    installed: "str | None" = None,
    shipped: "str | None" = None,
    fish_trail: bool = True,
    state: "str | None" = None,
) -> Path:
    """A healthy v2 install: .opencode/petfish-plugins/v2/<name>/index.ts + plugins[]."""
    plugins = root / ".opencode" / "petfish-plugins" / "v2"
    _write(plugins / "system-prompt-rules" / "index.ts", "// rules\n")
    _write(
        plugins / "companion-gateway" / "index.ts",
        'const a = "skill-index.json"; const b = "domains"; const c = "Skill Vault";'
        ' const d = "marketplace_search";\n',
    )
    if topic_plugins:
        for name in TOPIC_PLUGINS:
            base = name[:-3]
            version = f'export const PLUGIN_VERSION = "{installed}"\n' if installed else ""
            _write(plugins / base / "index.ts", f"// {name}\n{version}")
    if shipped:
        for name in TOPIC_PLUGINS:
            _write(
                root / V2_PACK_PLUGIN_DIR / name[:-3] / "index.ts",
                f'export const PLUGIN_VERSION = "{shipped}"\n',
            )
    if plugin_entries is None:
        plugin_entries = [
            _v2_entry("system-prompt-rules", {"mode": "all"}),
            _v2_entry("companion-gateway", {"enabled": True}),
        ]
        if topic_plugins:
            plugin_entries += [
                _v2_entry(INJECT, {"enabled": True}),
                _v2_entry(FILTER, {"enabled": False}),
            ]
    _write(
        root / "opencode.json",
        json.dumps({"plugins": plugin_entries, "mcp": {"skill-vault": {"command": "uv"}}}),
    )
    _write(root / ".opencode" / "mcp" / "skill-vault" / "server.py", 'print("all pass")\n')
    _write(root / ".opencode" / "agents-rules" / "petfish-companion.md", "# Gateway Trace\n")
    _write(root / ".opencode" / "agents-rules" / "petfish-toolchain.md", "# toolchain\n")
    _write(
        root / ".opencode" / "skill-index.json",
        json.dumps(
            {
                "skills": [{"name": "s", "pack": "p"}],
                "domains": {"d": ["x"]},
                "available_packs": {"market": ["m"]},
            }
        ),
    )
    packs = {"petfish-companion-skill": {"version": "1.14.0"}}
    if fish_trail:
        packs["fish-trail"] = {"version": "1.6.0"}
    _write(
        root / ".opencode" / "installed-packs.json",
        json.dumps({"opencode_runtime": "v2", "packs": packs}),
    )
    _write(root / ".opencode" / "commands" / "petfish.md", "/petfish load\n")
    if state is not None:
        _write(root / STATE_FILE, state)
    return root


class TestV2Runtime:
    def test_healthy_v2_project_passes(self, tmp_path, capsys, monkeypatch):
        code, out = _run(monkeypatch, capsys, _project_v2(tmp_path))

        assert code == 0
        assert _row(out).startswith("  [\u2713PASS]")
        assert " / 0 WARN / 0 FAIL /" in out
        assert _table(out)[INJECT][2] == "true"
        assert _table(out)[FILTER][2] == "false"

    def test_v2_unregistered_plugin_warns_with_plugins_hint(self, tmp_path, capsys, monkeypatch):
        entries = [
            _v2_entry("system-prompt-rules", {"mode": "all"}),
            _v2_entry("companion-gateway", {"enabled": True}),
            _v2_entry(FILTER, {"enabled": False}),
        ]
        code, out = _run(monkeypatch, capsys, _project_v2(tmp_path, plugin_entries=entries))

        row = _row(out)
        assert row.startswith("  [\u26a0WARN]")
        assert "plugins" in row
        assert f'./.opencode/petfish-plugins/v2/{INJECT[:-3]}' in row
        assert code == 0

    def test_v2_enabled_false_warns(self, tmp_path, capsys, monkeypatch):
        entries = [
            _v2_entry("system-prompt-rules", {"mode": "all"}),
            _v2_entry("companion-gateway", {"enabled": True}),
            _v2_entry(INJECT, {"enabled": False}),
            _v2_entry(FILTER, {"enabled": False}),
        ]
        code, out = _run(monkeypatch, capsys, _project_v2(tmp_path, plugin_entries=entries))

        row = _row(out)
        assert row.startswith("  [\u26a0WARN]")
        assert INJECT[:-3] in row and "options.enabled" in row
        assert code == 0

    def test_v2_table_reports_shipped_and_installed_versions(self, tmp_path, capsys, monkeypatch):
        state = json.dumps({"layerBHash": "abc", "lastInjectedAt": "2026-11-20T10:30:00"})
        code, out = _run(
            monkeypatch,
            capsys,
            _project_v2(tmp_path, installed="1.0.9", shipped="1.1.0", state=state),
        )

        table = _table(out)
        assert table[INJECT] == ["1.1.0", "1.0.9", "true", "2026-11-20T10:30:00"]
        assert table[FILTER] == ["1.1.0", "1.0.9", "false", "-"]
        assert code == 0

    def test_v2_missing_required_plugin_fails(self, tmp_path, capsys, monkeypatch):
        root = _project_v2(tmp_path)
        shutil.rmtree(root / ".opencode" / "petfish-plugins" / "v2" / "companion-gateway")

        code, out = _run(monkeypatch, capsys, root)

        assert code == 1
        assert "缺 companion-gateway.ts" in out

    def test_v2_missing_plugin_dir_fails(self, tmp_path, capsys, monkeypatch):
        root = _project_v2(tmp_path)
        shutil.rmtree(root / ".opencode" / "petfish-plugins")

        code, out = _run(monkeypatch, capsys, root)

        assert code == 1
        assert ".opencode/petfish-plugins/v2/ 目录不存在" in out
        assert _row(out).startswith("  [\u26a0WARN]")


class TestStatusTable:
    def test_table_reports_shipped_installed_enabled_and_last_injection(self, tmp_path, capsys, monkeypatch):
        state = json.dumps({"layerBHash": "abc", "lastInjectedAt": "2026-11-20T10:30:00"})
        root = _project(tmp_path, installed="1.0.9", shipped="1.1.0", state=state)

        code, out = _run(monkeypatch, capsys, root)

        table = _table(out)
        assert table[INJECT] == ["1.1.0", "1.0.9", "true", "2026-11-20T10:30:00"]
        assert table[FILTER] == ["1.1.0", "1.0.9", "false", "-"]
        assert code == 0

    def test_state_file_mtime_is_used_when_no_time_field(self, tmp_path, capsys, monkeypatch):
        root = _project(tmp_path, state=json.dumps({"layerBHash": "abc"}))

        code, out = _run(monkeypatch, capsys, root)

        assert re.fullmatch(TS, _table(out)[INJECT][3])
        assert code == 0

    def test_epoch_milliseconds_time_field_is_rendered(self, tmp_path, capsys, monkeypatch):
        root = _project(tmp_path, state=json.dumps({"lastInjectedAt": 1763625000000}))

        code, out = _run(monkeypatch, capsys, root)

        assert re.fullmatch(TS, _table(out)[INJECT][3])
        assert code == 0

    def test_version_constant_with_type_annotation_is_parsed(self, tmp_path, capsys, monkeypatch):
        root = _project(tmp_path)
        _write(root / ".opencode" / "plugin" / FILTER, 'const PLUGIN_VERSION: string = "1.2.3"\n')

        code, out = _run(monkeypatch, capsys, root)

        assert _table(out)[FILTER][:2] == ["unknown", "1.2.3"]
        assert code == 0

    def test_missing_versions_and_state_file_print_unknown(self, tmp_path, capsys, monkeypatch):
        code0, out0 = _run(monkeypatch, capsys, _project(tmp_path))

        assert _table(out0)[INJECT] == ["unknown", "unknown", "true", "unknown"]
        assert _table(out0)[FILTER] == ["unknown", "unknown", "false", "-"]
        assert code0 == 0

        code1, out1 = _run(
            monkeypatch,
            capsys,
            _project(tmp_path / "full", installed="1.0.0", shipped="1.0.0", state="{}"),
        )

        shipped, installed, enabled, last = _table(out1)[INJECT]
        assert (shipped, installed, enabled) == ("1.0.0", "1.0.0", "true")
        assert re.fullmatch(TS, last)
        assert code1 == code0

    @pytest.mark.parametrize("state", ["{not json", "[1, 2]", "null"])
    def test_unparseable_state_prints_unknown(self, tmp_path, capsys, monkeypatch, state):
        code, out = _run(monkeypatch, capsys, _project(tmp_path, state=state))

        assert _table(out)[INJECT][3] == "unknown"
        assert code == 0

    def test_missing_plugin_dir_does_not_traceback(self, tmp_path, capsys, monkeypatch):
        root = _project(tmp_path)
        shutil.rmtree(root / ".opencode" / "plugin")

        code, out = _run(monkeypatch, capsys, root)

        assert code == 1
        assert _row(out).startswith("  [\u26a0WARN]")
        assert _table(out)[INJECT] == ["unknown", "unknown", "true", "unknown"]

    def test_missing_opencode_json_does_not_traceback(self, tmp_path, capsys, monkeypatch):
        root = _project(tmp_path)
        (root / "opencode.json").unlink()

        code, out = _run(monkeypatch, capsys, root)

        assert code == 1
        assert _row(out).startswith("  [\u26a0WARN]")
        assert _table(out)[INJECT][2] == "unregistered"

    def test_malformed_registry_does_not_traceback(self, tmp_path, capsys, monkeypatch):
        root = _project(tmp_path, topic_plugins=False, fish_trail=False, plugin_entries=BASE_ENTRIES)
        _write(root / ".opencode" / "installed-packs.json", json.dumps({"packs": ["fish-trail"]}))

        code, out = _run(monkeypatch, capsys, root)

        assert code == 1
        assert _row(out).startswith("  [\u2013SKIP]")
        assert TABLE_HEADER not in out
