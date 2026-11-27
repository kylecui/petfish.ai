"""Bridge: run the TypeScript plugin test suite (tests/plugin/*.test.ts) under pytest.

The OpenCode plugins are TypeScript, exercised by standalone scripts run as
`npx tsx <script>`; each exits 1 on its first failed assertion. Node cannot
execute .ts directly and the suite uses `import.meta.dirname`, so running it
needs Node >= 20.11 plus a one-time fetch of tsx.

The bridge skips — never fails — when that toolchain is unavailable, so an
environment without Node keeps a green suite. The skip reason names the missing
piece; a script that does run and fails is a real failure.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
TS_TESTS = sorted((REPO_ROOT / "tests" / "plugin").glob("*.test.ts"))
MIN_NODE = (20, 11)  # import.meta.dirname

pytestmark = pytest.mark.skipif(not TS_TESTS, reason="no TypeScript plugin tests under tests/plugin/")


def _node_version(node: str) -> tuple[int, int] | None:
    proc = subprocess.run([node, "--version"], capture_output=True, text=True, timeout=60)
    digits = proc.stdout.strip().lstrip("v").split(".")
    try:
        return int(digits[0]), int(digits[1])
    except (IndexError, ValueError):
        return None


@pytest.fixture(scope="session")
def npx_tsx() -> list[str]:
    """Resolve `npx --yes tsx` once per session, or skip when the toolchain is unavailable."""
    # shutil.which applies PATHEXT, so this is npx.cmd on Windows — a bare
    # "npx" is not found by CreateProcess there.
    node, npx = shutil.which("node"), shutil.which("npx")
    if node is None or npx is None:
        missing = [name for name, found in (("node", node), ("npx", npx)) if found is None]
        pytest.skip(f"{', '.join(missing)} not on PATH — TypeScript plugin tests not run")
    try:
        version = _node_version(node)
        if version is None or version < MIN_NODE:
            pytest.skip(f"node {version} < {MIN_NODE} — TypeScript plugin tests not run")
        probe = subprocess.run(
            [npx, "--yes", "tsx", "--version"], capture_output=True, text=True, timeout=300
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        pytest.skip(f"npx tsx could not be started ({exc}) — TypeScript plugin tests not run")
    if probe.returncode != 0:
        detail = (probe.stderr or probe.stdout).strip()[-300:]
        pytest.skip(f"npx tsx unavailable ({detail}) — TypeScript plugin tests not run")
    return [npx, "--yes", "tsx"]


@pytest.mark.parametrize("script", TS_TESTS, ids=[path.name for path in TS_TESTS])
def test_typescript_plugin_suite(npx_tsx: list[str], script: Path):
    proc = subprocess.run(
        npx_tsx + [str(script)], cwd=REPO_ROOT, capture_output=True, text=True, timeout=300
    )
    if proc.returncode != 0:
        pytest.fail(
            f"{script.name} exited {proc.returncode}\n"
            f"--- stdout ---\n{proc.stdout[-2000:]}\n--- stderr ---\n{proc.stderr[-2000:]}"
        )
