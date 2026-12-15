"""Pack integrity validation — manifest schema, contents, alias uniqueness."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
PACKS_DIR = REPO_ROOT / "packs"


def _discover_manifests() -> "list[Path]":
    # Packs live at packs/<tier>/<name>/pack-manifest.json (core/optional/plans);
    # the legacy packs/<name>/ layout is still accepted for back-compat.
    return sorted(
        list(PACKS_DIR.glob("*/pack-manifest.json"))
        + list(PACKS_DIR.glob("*/*/pack-manifest.json"))
    )


MANIFESTS = _discover_manifests()


@pytest.fixture(params=MANIFESTS, ids=[m.parent.name for m in MANIFESTS])
def manifest_path(request) -> Path:
    return request.param


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# JSON validity
# ---------------------------------------------------------------------------


class TestManifestJson:
    def test_valid_json(self, manifest_path):
        data = _load(manifest_path)
        assert isinstance(data, dict)


# ---------------------------------------------------------------------------
# Required fields
# ---------------------------------------------------------------------------


class TestManifestSchema:
    def test_has_name(self, manifest_path):
        data = _load(manifest_path)
        assert "name" in data, f"{manifest_path.parent.name}: missing 'name'"

    def test_has_version(self, manifest_path):
        data = _load(manifest_path)
        assert "version" in data, f"{manifest_path.parent.name}: missing 'version'"

    def test_version_format(self, manifest_path):
        data = _load(manifest_path)
        version = data.get("version", "")
        assert re.match(r"^\d+\.\d+\.\d+$", version), (
            f"{manifest_path.parent.name}: version '{version}' not semver"
        )

    def test_has_description(self, manifest_path):
        data = _load(manifest_path)
        assert "description" in data and data["description"], (
            f"{manifest_path.parent.name}: missing or empty 'description'"
        )

    def test_has_contents_or_skills(self, manifest_path):
        """Pack should have either 'contents' or 'skills' listing."""
        data = _load(manifest_path)
        has_contents = "contents" in data
        has_skills = "skills" in data
        assert has_contents or has_skills, (
            f"{manifest_path.parent.name}: missing both 'contents' and 'skills'"
        )


# ---------------------------------------------------------------------------
# Contents file existence
# ---------------------------------------------------------------------------


class TestContentsExist:
    def test_all_contents_files_exist(self, manifest_path):
        data = _load(manifest_path)
        pack_dir = manifest_path.parent
        contents = data.get("contents", [])
        missing = []
        for item in contents:
            # contents can be strings (file paths) or dicts with "path" key
            path_str = (
                item if isinstance(item, str) else item.get("path", item.get("src", ""))
            )
            if not path_str:
                continue
            full = pack_dir / path_str
            if not full.exists():
                missing.append(path_str)
        assert not missing, (
            f"{manifest_path.parent.name}: missing content files: {missing}"
        )


# ---------------------------------------------------------------------------
# Plugins field (#289)
# ---------------------------------------------------------------------------


class TestPluginsField:
    def test_plugin_entries_wellformed(self, manifest_path):
        data = _load(manifest_path)
        for entry in data.get("plugins", []):
            if isinstance(entry, str):
                source, target = entry, entry
                options = None
            elif isinstance(entry, dict):
                source = entry.get("source") or entry.get("path") or entry.get("src")
                target = entry.get("target", source)
                options = entry.get("options")
                assert source, (
                    f"{manifest_path.parent.name}: plugin dict entry missing 'source': {entry!r}"
                )
                assert options is None or isinstance(options, dict), (
                    f"{manifest_path.parent.name}: plugin 'options' must be an object: {entry!r}"
                )
            else:
                pytest.fail(
                    f"{manifest_path.parent.name}: plugin entry must be str or dict: {entry!r}"
                )
            target_path = Path(target)
            assert not target_path.is_absolute(), (
                f"{manifest_path.parent.name}: plugin target must be relative: {target}"
            )
            assert ".." not in target_path.parts, (
                f"{manifest_path.parent.name}: plugin target must not escape install root: {target}"
            )

    def test_plugin_sources_exist(self, manifest_path):
        data = _load(manifest_path)
        pack_dir = manifest_path.parent
        missing = []
        for entry in data.get("plugins", []):
            source = (
                entry
                if isinstance(entry, str)
                else (entry.get("source") or entry.get("path") or entry.get("src"))
            )
            if source and not (pack_dir / source).exists():
                missing.append(source)
        assert not missing, (
            f"{manifest_path.parent.name}: missing plugin payload files: {missing}"
        )

    def test_plugin_count_matches(self, manifest_path):
        data = _load(manifest_path)
        if "plugins" in data and "plugin_count" in data:
            assert data["plugin_count"] == len(data["plugins"]), (
                f"{manifest_path.parent.name}: plugin_count {data['plugin_count']} "
                f"!= len(plugins) {len(data['plugins'])}"
            )

    def test_plugins_v2_entries_have_matching_v1_plugin(self, manifest_path):
        data = _load(manifest_path)
        if "plugins_v2" not in data:
            return
        names = data["plugins_v2"]
        assert isinstance(names, list), (
            f"{manifest_path.parent.name}: 'plugins_v2' must be a list"
        )
        v1_bases = set()
        for entry in data.get("plugins", []):
            if isinstance(entry, str):
                source = entry
            elif isinstance(entry, dict):
                source = (
                    entry.get("source")
                    or entry.get("path")
                    or entry.get("src")
                    or entry.get("target")
                )
            else:
                continue
            if isinstance(source, str) and source:
                v1_bases.add(Path(source).stem)
        missing = [
            name
            for name in names
            if not isinstance(name, str) or name not in v1_bases
        ]
        assert not missing, (
            f"{manifest_path.parent.name}: plugins_v2 entries without a matching "
            f"v1 plugins entry: {missing}"
        )

    def test_plugins_v2_adapter_files_exist(self, manifest_path):
        data = _load(manifest_path)
        if "plugins_v2" not in data:
            return
        pack_dir = manifest_path.parent
        missing = []
        for name in data["plugins_v2"]:
            if not isinstance(name, str) or not name:
                missing.append(repr(name))
                continue
            adapter = (
                pack_dir / ".opencode" / "plugin" / "v2" / name / "index.ts"
            )
            if not adapter.is_file():
                missing.append(f".opencode/plugin/v2/{name}/index.ts")
        assert not missing, (
            f"{manifest_path.parent.name}: missing plugins_v2 adapter files: {missing}"
        )


# ---------------------------------------------------------------------------
# Cross-pack alias uniqueness
# ---------------------------------------------------------------------------


class TestAliasUniqueness:
    def test_no_duplicate_pack_directory_names(self):
        """Each pack directory should be unique (enforced by filesystem, but verify manifests)."""
        names = [m.parent.name for m in MANIFESTS]
        assert len(names) == len(set(names))

    def test_manifest_names_unique(self):
        """The 'name' field in each manifest should be unique."""
        names = []
        for m in MANIFESTS:
            data = _load(m)
            names.append(data.get("name", m.parent.name))
        dupes = [n for n in names if names.count(n) > 1]
        assert not dupes, f"Duplicate manifest names: {set(dupes)}"


# ---------------------------------------------------------------------------
# Agents (R3) — count parity, resolvable sources, no machine-specific paths
# ---------------------------------------------------------------------------

# Paths that betray a developer machine inside shipped agent payloads. Case-insensitive.
MACHINE_PATH_PATTERNS = [
    r"C:/Users/",
    r"C:\\Users\\",
    r"D:/MyWorkSpaces",
    r"D:\\MyWorkSpaces",
    r"\.config/opencode",
    r"\.local/share/opencode",
    r"\.config\\opencode",
]


def _agent_name(entry) -> str:
    return entry.get("name", "") if isinstance(entry, dict) else entry


def _agents_dir_for(manifest_path: Path) -> Path:
    return manifest_path.parent / ".opencode" / "agents"


class TestAgentManifest:
    def test_agent_count_matches(self, manifest_path):
        data = _load(manifest_path)
        if "agents" not in data or "agent_count" not in data:
            return
        assert data["agent_count"] == len(data["agents"]), (
            f"{manifest_path.parent.name}: agent_count {data['agent_count']} "
            f"!= len(agents) {len(data['agents'])}"
        )

    def test_every_declared_agent_resolves_to_exactly_one_form(self, manifest_path):
        data = _load(manifest_path)
        agents = data.get("agents") or []
        if not agents:
            return
        agents_dir = _agents_dir_for(manifest_path)
        problems = []
        for entry in agents:
            name = _agent_name(entry)
            if not name:
                problems.append(f"{manifest_path.parent.name}: empty agent declaration: {entry!r}")
                continue
            dir_form = agents_dir / name
            flat_form = agents_dir / f"{name}.md"
            has_dir = dir_form.is_dir()
            has_flat = flat_form.is_file()
            if has_dir and has_flat:
                problems.append(
                    f"{manifest_path.parent.name}: agent '{name}' exists as BOTH "
                    f"directory and flat file"
                )
            elif not has_dir and not has_flat:
                problems.append(
                    f"{manifest_path.parent.name}: agent '{name}' has NO source "
                    f"(neither {name}/ nor {name}.md under .opencode/agents)"
                )
        assert not problems, "\n".join(problems)

    def test_shipped_agent_files_have_no_machine_specific_paths(self, manifest_path):
        agents_dir = _agents_dir_for(manifest_path)
        if not agents_dir.is_dir():
            return
        flagged = []
        for md in sorted(agents_dir.rglob("*.md")):
            text = md.read_text(encoding="utf-8", errors="replace")
            for pattern in MACHINE_PATH_PATTERNS:
                if re.search(pattern, text, re.IGNORECASE):
                    flagged.append(
                        f"{manifest_path.parent.name}: "
                        f"{md.relative_to(manifest_path.parent).as_posix()} "
                        f"matches /{pattern}/"
                    )
        assert not flagged, "machine-specific absolute paths in shipped agents:\n" + "\n".join(
            flagged
        )
