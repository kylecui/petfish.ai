"""D52 structural test: one write primitive, one removal primitive.

Parses ``install.py`` with ``ast`` and asserts that the low-level copy/remove/
write primitives are called only inside an explicit allowlist. Any bypass is
reported with the enclosing function name and line, so it cannot be
reintroduced silently.
"""

from __future__ import annotations

import ast
from pathlib import Path

INSTALL_PY = Path(__file__).resolve().parent.parent / "install.py"

# Functions allowed to call the raw primitives, with the reason.
ALLOWLIST: dict[str, str] = {
    # D47 copy primitive (the only function that copies source content).
    "_install_file": "D47 copy primitive",
    # D47 generated-content primitive (the only function that writes text).
    "_install_text": "D47 generated-content primitive",
    # D48 removal primitive (the only function that deletes).
    "_remove_path": "D48 removal primitive",
    # Empty-directory pruning removes an empty directory only.
    "_prune_empty_dirs": "empty-directory pruning",
    # F9(b): the contained rename primitive (same root, never overwrite).
    "_rename_path": "contained rename primitive",
    # Config writer owns backup copy + atomic temp handling.
    "_write_config": "config writer with journal/backup",
    # Atomic JSON writer owns tempfile + os.replace.
    "_atomic_write_json": "atomic JSON write",
    # Repository cache helpers write to the cache, never to an install target.
    "_ensure_core_repo_extracted": "repository cache extraction",
    "download_community_pack": "repository cache download/staging",
    "download_tarball": "repository cache tarball extraction",
    "download_git_clone": "repository cache git cloning",
    "download_market_pack": "repository cache market staging",
}

# Calls that must stay inside the allowlist.
_SHUTIL = {"copy2", "copyfile", "copytree", "move", "rmtree"}


def _call_name(node: ast.Call):
    func = node.func
    if isinstance(func, ast.Attribute):
        owner = func.value
        if isinstance(owner, ast.Name):
            return (owner.id, func.attr)
        return (None, func.attr)
    if isinstance(func, ast.Name):
        return (None, func.id)
    return (None, None)


def _is_flagged(node: ast.Call) -> bool:
    owner, attr = _call_name(node)
    if owner == "shutil" and attr in _SHUTIL:
        return True
    if owner == "os" and attr in {
        "unlink", "remove", "replace", "rename", "rmdir", "open",
    }:
        return True
    if owner == "io" and attr == "open":
        return True
    if owner == "tempfile" and attr == "mkstemp":
        return True
    # Path.unlink / write_text / write_bytes / rename / rmdir on any receiver.
    if attr in {"unlink", "write_text", "write_bytes", "rename", "rmdir"}:
        return True
    if _is_write_open(node):
        return True
    return False


def _is_write_open(node: ast.Call) -> bool:
    """True for ``open(...)`` with a write mode or a non-literal mode."""
    if _call_name(node) != (None, "open"):
        return False
    mode = None
    has_mode = False
    if len(node.args) >= 2:
        has_mode = True
        if isinstance(node.args[1], ast.Constant):
            if isinstance(node.args[1].value, str):
                mode = node.args[1].value
        else:
            return True  # non-literal mode
    for keyword in node.keywords:
        if keyword.arg == "mode":
            has_mode = True
            if isinstance(keyword.value, ast.Constant):
                if isinstance(keyword.value.value, str):
                    mode = keyword.value.value
            else:
                return True  # non-literal mode
    if not has_mode or mode is None:
        return False
    return any(flag in mode for flag in "wax+")


def find_violations(source: str, allowlist: dict[str, str] | None = None) -> list[tuple[str, int, str]]:
    allow = set((allowlist if allowlist is not None else ALLOWLIST).keys())
    tree = ast.parse(source)
    violations: list[tuple[str, int, str]] = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        if node.name in allow:
            continue
        for child in ast.walk(node):
            if isinstance(child, ast.Call) and _is_flagged(child):
                owner, attr = _call_name(child)
                label = f"{owner}.{attr}" if owner else str(attr)
                violations.append((node.name, child.lineno, label))
    return violations


def test_no_write_or_remove_bypass():
    violations = find_violations(INSTALL_PY.read_text(encoding="utf-8"))
    assert not violations, "raw write/remove calls outside the allowlist:\n" + "\n".join(
        f"  {func} (line {line}): {label}" for func, line, label in violations
    )


def test_structural_test_detects_synthetic_bypass():
    synthetic = (
        "import shutil\n"
        "def helper():\n"
        "    shutil.rmtree('x')\n"
    )
    violations = find_violations(synthetic)
    assert violations == [("helper", 3, "shutil.rmtree")]


def test_structural_test_detects_rename_and_rmdir():
    synthetic = (
        "from pathlib import Path\n"
        "import os\n"
        "def helper(p):\n"
        "    p.rename('x')\n"
        "    p.rmdir()\n"
        "    os.rename('a', 'b')\n"
        "    os.rmdir('c')\n"
    )
    labels = [label for _func, _line, label in find_violations(synthetic)]
    assert any(label.endswith("rename") for label in labels)
    assert any(label.endswith("rmdir") for label in labels)
    assert "os.rename" in labels
    assert "os.rmdir" in labels


def test_structural_test_detects_open_variants():
    synthetic = (
        "import os\n"
        "import io\n"
        "def helper(p, mode):\n"
        "    open(p, mode)\n"
        "    os.open(p, 0)\n"
        "    io.open(p, 'r')\n"
    )
    labels = [label for _func, _line, label in find_violations(synthetic)]
    assert "open" in labels
    assert "os.open" in labels
    assert "io.open" in labels
