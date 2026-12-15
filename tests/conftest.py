"""Suite-wide runtime pin.

Wave 1.1 (plan §3.3/§5): the existing installer suite was written against the
v1 plugin layout. Pin ``PETFiSH_OPENCODE_RUNTIME=v1`` for the whole session so
both in-process calls (``os.environ`` is read at call time) and child subprocess
invocations inherit a deterministic v1 selection even on a machine that has
OpenCode v2 on ``PATH``.

``tests/test_install_v2.py`` overrides this per test with ``monkeypatch`` and
restores it automatically.
"""

from __future__ import annotations

import os

import pytest


@pytest.fixture(scope="session", autouse=True)
def _pin_opencode_runtime_v1():
    previous = os.environ.get("PETFiSH_OPENCODE_RUNTIME")
    os.environ["PETFiSH_OPENCODE_RUNTIME"] = "v1"
    try:
        yield
    finally:
        if previous is None:
            os.environ.pop("PETFiSH_OPENCODE_RUNTIME", None)
        else:
            os.environ["PETFiSH_OPENCODE_RUNTIME"] = previous


@pytest.fixture(autouse=True)
def _reset_runtime_detection_cache():
    """Keep the memoized ``opencode --version`` probe from leaking across tests."""
    try:
        import install as inst
    except Exception:  # pragma: no cover - install is importable in this suite
        yield
        return
    reset = getattr(inst, "_reset_opencode_runtime_cache", None)
    if reset is not None:
        reset()
    yield
    if reset is not None:
        reset()
