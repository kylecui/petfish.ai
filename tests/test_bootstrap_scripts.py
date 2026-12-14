"""Tests for the PEtFiSh one-command bootstraps (bootstrap.sh / bootstrap.ps1).

These scripts ensure ``uv`` is available, obtain ``install.py`` (local or
downloaded with mirror fallback), and delegate to
``uv run <install.py> --global ...``.  The installer itself is stubbed out in
every test; no test performs a real network download.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
BOOTSTRAP_SH = REPO_ROOT / "bootstrap.sh"
BOOTSTRAP_PS1 = REPO_ROOT / "bootstrap.ps1"

VALID_INSTALL_STUB = "# /// script\n# test stub installer\ndef main():\n    return 0\n"

BRANCH_REF = "dev-branch"
MASTER_INSTALL_PY_URL = "https://raw.githubusercontent.com/kylecui/petfish.ai/master/install.py"
BRANCH_INSTALL_PY_URL = (
    f"https://raw.githubusercontent.com/kylecui/petfish.ai/{BRANCH_REF}/install.py"
)
INVALID_BRANCH_REFS = ["..", "/leading", "trailing/", "bad ref", "a..b"]


# ---------------------------------------------------------------------------
# Runtime discovery / skip markers
# ---------------------------------------------------------------------------

# POSIX sh case gating: on Linux/macOS the discovered sh/bash runs normally.
# On Windows the cases are opt-in via PETFISh_TEST_POSIX_SH=1 because Git for
# Windows' sh.exe prepends /mingw64/bin:/usr/bin to PATH; if that mingw64/bin
# holds a real curl.exe, it shadows the stubbed curl and can reach the network.
# Such a shell is skipped even when the opt-in is set.
PETFISH_POSIX_SH_ENV = "PETFISh_TEST_POSIX_SH"
WINDOWS_POSIX_SH_SKIP = (
    "POSIX sh cases run on Linux and macOS; on Windows they need "
    "PETFISh_TEST_POSIX_SH=1 and a POSIX sh whose wrapper does not shadow "
    "the stubbed tools"
)
GIT_MINGW_SHADOW_SKIP = (
    "POSIX sh cases skipped: this Git for Windows sh.exe prepends "
    "mingw64\\bin to PATH, where a real curl.exe shadows the stubbed curl"
)
NO_POSIX_SH_SKIP = (
    "No usable POSIX sh on PATH (WSL bash excluded); sh cases run on Linux/macOS"
)


def _find_posix_sh() -> str | None:
    """Return a usable POSIX shell, or None.

    The WSL launcher (``C:\\Windows\\System32\\bash.exe``) is rejected because
    WSL's filesystem and HOME are out of scope for these tests; only a real
    MSYS/Git or native sh/bash is accepted.
    """
    for name in ("sh", "bash"):
        path = shutil.which(name)
        if not path:
            continue
        low = path.lower()
        if "system32" in low and low.endswith("bash.exe"):
            continue
        return path
    return None


def _git_mingw_shadow_curl(sh_path: str) -> Path | None:
    """Return ``mingw64/bin/curl.exe`` when a Git for Windows shell shadows it."""
    resolved = Path(sh_path).resolve()
    for parent in resolved.parents:
        cand = parent / "mingw64" / "bin" / "curl.exe"
        if cand.is_file():
            return cand
    return None


IS_WINDOWS = os.name == "nt"
POSIX_SH = _find_posix_sh()
if IS_WINDOWS:
    if os.environ.get(PETFISH_POSIX_SH_ENV) != "1":
        POSIX_SH_SKIP_REASON = WINDOWS_POSIX_SH_SKIP
    elif POSIX_SH is None:
        POSIX_SH_SKIP_REASON = NO_POSIX_SH_SKIP
    elif _git_mingw_shadow_curl(POSIX_SH) is not None:
        POSIX_SH_SKIP_REASON = GIT_MINGW_SHADOW_SKIP
    else:
        POSIX_SH_SKIP_REASON = None
else:
    POSIX_SH_SKIP_REASON = None if POSIX_SH is not None else NO_POSIX_SH_SKIP
# The PowerShell cases create a .cmd shim and use Windows paths; on WSL,
# shutil.which("powershell.exe") resolves through interop but cannot run them.
PWSH = shutil.which("pwsh") if IS_WINDOWS else None
POWERSHELL5 = (
    (shutil.which("powershell") or shutil.which("powershell.exe"))
    if IS_WINDOWS
    else None
)

requires_sh = pytest.mark.skipif(
    POSIX_SH_SKIP_REASON is not None,
    reason=POSIX_SH_SKIP_REASON or "",
)
requires_pwsh = pytest.mark.skipif(PWSH is None, reason="pwsh (PowerShell 7) not available")
requires_powershell5 = pytest.mark.skipif(
    POWERSHELL5 is None, reason="powershell.exe (5.1) not available"
)


# ---------------------------------------------------------------------------
# Fake POSIX shells / installers
# ---------------------------------------------------------------------------

FAKE_CURL = r'''#!/bin/sh
out=""
url=""
prev=""
for a in "$@"; do
  if [ "$prev" = "-o" ]; then out="$a"; prev=""; continue; fi
  case "$a" in
    -o) prev="-o" ;;
    -*) ;;
    *) url="$a" ;;
  esac
done
printf '%s\n' "$url" >> "$FAKE_CURL_LOG"

serve_py() {
  cat > "$out" <<'PYEOF'
# /// script
# test stub installer
def main():
    return 0
PYEOF
}

serve_html() {
  cat > "$out" <<'HTMLEOF'
<!DOCTYPE html>
<html><body>404 Not Found</body></html>
HTMLEOF
}

serve_uv() {
  cat > "$out" <<'UVEOF'
#!/bin/sh
# astral-sh/uv installer (fake) — marker required by validation
printf '%s' "${UV_NO_MODIFY_PATH:-unset}" > "$FAKE_UVLOG"
mkdir -p "$HOME/.local/bin"
cat > "$HOME/.local/bin/uv" <<'STUB'
#!/bin/sh
for a in "$@"; do printf '%s\n' "$a" >> "$FAKE_UV_LOG"; done
exit "${FAKE_UV_EXIT:-0}"
STUB
chmod +x "$HOME/.local/bin/uv"
if [ "${UV_NO_MODIFY_PATH:-}" != "1" ]; then
  printf '%s\n' "# modified-by-fake-installer" >> "$HOME/.bashrc"
fi
UVEOF
}

case "$url" in
  *astral.sh/uv/install.sh)
    if [ "${FAKE_UV_OK:-0}" = "1" ]; then serve_uv; exit 0; fi
    exit 22
    ;;
esac

if [ "${FAKE_HTML:-0}" = "1" ]; then serve_html; exit 0; fi

case "$url" in
  *ghfast.top*)
    if [ "${FAKE_GHFAST_OK:-0}" = "1" ]; then serve_py; exit 0; fi
    exit 22 ;;
  *mirror.ghproxy.com*)
    if [ "${FAKE_GHPROXY_OK:-0}" = "1" ]; then serve_py; exit 0; fi
    exit 22 ;;
  *petfish.ai*/install.py*)
    if [ "${FAKE_PRIMARY_OK:-0}" = "1" ]; then serve_py; exit 0; fi
    exit 22 ;;
  *)
    exit 22 ;;
esac
'''

FAKE_WGET = r'''#!/bin/sh
dest=""
url=""
prev=""
for a in "$@"; do
  if [ "$prev" = "-O" ]; then dest="$a"; prev=""; continue; fi
  case "$a" in
    -O) prev="-O" ;;
    -*) ;;
    *) url="$a" ;;
  esac
done
exec "$FAKE_CURL" -fsSL "$url" -o "$dest"
'''

FAKE_UV = r'''#!/bin/sh
for a in "$@"; do printf '%s\n' "$a" >> "$FAKE_UV_LOG"; done
exit "${FAKE_UV_EXIT:-0}"
'''

FAKE_UV_PS1 = (
    "$pfAll = @($args)\n"
    "foreach ($pfA in $pfAll) { Add-Content -LiteralPath $env:FAKE_UV_LOG -Value $pfA }\n"
    "exit ([int]$env:FAKE_UV_EXIT)\n"
)

# Fake curl as a batch shim so the PowerShell bootstrap's Application-typed
# curl lookup resolves to it (no real network). Invoked as: -fsSL URL -o DEST.
FAKE_CURL_CMD = "\r\n".join(
    [
        "@echo off",
        "setlocal EnableExtensions EnableDelayedExpansion",
        'set "pfUrl=%~2"',
        'set "pfOut=%~4"',
        '>>"%FAKE_CURL_LOG%" echo !pfUrl!',
        'if "%FAKE_HTML%"=="1" (',
        '  >"!pfOut!" echo ^<!DOCTYPE html^>',
        "  exit /b 0",
        ")",
        'set "pfTmp=!pfUrl:ghfast.top=!"',
        'if not "!pfTmp!"=="!pfUrl!" (',
        '  if "%FAKE_GHFAST_OK%"=="1" (',
        '    >"!pfOut!" echo # /// script',
        '    >>"!pfOut!" echo # test stub installer',
        "    exit /b 0",
        "  )",
        "  goto :pfFail",
        ")",
        'set "pfTmp=!pfUrl:mirror.ghproxy.com=!"',
        'if not "!pfTmp!"=="!pfUrl!" (',
        '  if "%FAKE_GHPROXY_OK%"=="1" (',
        '    >"!pfOut!" echo # /// script',
        '    >>"!pfOut!" echo # test stub installer',
        "    exit /b 0",
        "  )",
        "  goto :pfFail",
        ")",
        'if "%FAKE_PRIMARY_OK%"=="1" (',
        '  >"!pfOut!" echo # /// script',
        '  >>"!pfOut!" echo # test stub installer',
        "  exit /b 0",
        ")",
        "goto :pfFail",
        "",
        ":pfFail",
        'if not "!pfOut!"=="" >"!pfOut!" echo.',
        "exit /b 22",
        "",
    ]
)

# (passthrough args after any -InstallScript/--install-script) -> expected
# delegated tail after "--global".
MATRIX_CASES = [
    (["--pack=x"], ["--pack=x"]),
    (["-p", "x"], ["-p", "x"]),
    (["--pack", "x", "--default-agent", "sisyphus"], ["--pack", "x", "--default-agent", "sisyphus"]),
    (["--upgrade"], ["--upgrade"]),
    (["--uninstall"], ["--uninstall"]),
    (["--upgrade", "--pack", "x"], ["--upgrade", "--pack", "x"]),
    (["--list"], ["--list"]),
    (["--help"], ["--help"]),
    ([], ["--pack", "companion"]),
    (["--target", "some dir"], ["--target", "some dir", "--pack", "companion"]),
]


def _make_sh_sandbox(tmp_path: Path) -> dict:
    box = tmp_path / "shbox"
    binp = box / "bin"
    home = box / "home"
    tmpd = box / "tmp"
    logs = box / "logs"
    for d in (binp, home, tmpd, logs):
        d.mkdir(parents=True, exist_ok=True)
    for name, body in (("curl", FAKE_CURL), ("wget", FAKE_WGET)):
        p = binp / name
        p.write_text(body, encoding="utf-8")
        p.chmod(0o755)
    return {
        "bin": binp,
        "home": home,
        "tmp": tmpd,
        "curl_log": logs / "curl.log",
        "uv_log": logs / "uv.log",
        "uvinstaller_log": logs / "uvinstaller.log",
    }


def _add_uv_to_path(box: dict) -> None:
    p = box["bin"] / "uv"
    p.write_text(FAKE_UV, encoding="utf-8")
    p.chmod(0o755)


def _sh_env(box: dict, **over) -> dict:
    env = {
        "PATH": f"{box['bin']}:/usr/bin:/bin",
        "HOME": str(box["home"]),
        "TMPDIR": str(box["tmp"]),
        "FAKE_CURL_LOG": str(box["curl_log"]),
        "FAKE_UV_LOG": str(box["uv_log"]),
        "FAKE_UVLOG": str(box["uvinstaller_log"]),
        "FAKE_UV_EXIT": "0",
        "FAKE_PRIMARY_OK": "0",
        "FAKE_GHFAST_OK": "0",
        "FAKE_GHPROXY_OK": "0",
        "FAKE_UV_OK": "0",
        "FAKE_HTML": "0",
        "LANG": "C",
        "LC_ALL": "C",
    }
    for k, v in over.items():
        env[k] = str(v)
    return env


def _run_sh(args, env: dict) -> subprocess.CompletedProcess:
    assert BOOTSTRAP_SH.exists(), "bootstrap.sh is missing"
    return subprocess.run(
        [POSIX_SH, str(BOOTSTRAP_SH), *[str(a) for a in args]],
        env=env,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
    )


# ---------------------------------------------------------------------------
# Fake PowerShell uv (a .cmd that records its arguments)
# ---------------------------------------------------------------------------


def _make_ps_sandbox(tmp_path: Path, with_uv: bool = True) -> dict:
    box = tmp_path / "psbox"
    binp = box / "bin"
    home = box / "home"
    tmpd = box / "tmp"
    logs = box / "logs"
    for d in (binp, home, tmpd, logs):
        d.mkdir(parents=True, exist_ok=True)
    # uv is a .cmd wrapper that forwards "%*" verbatim to a PowerShell fake,
    # so "--pack=x" is not mangled by cmd's argument tokenizer and exit codes
    # still propagate. The wrapper needs an absolute PowerShell path because
    # the test PATH is deliberately restricted to bin + System32.
    if with_uv:
        server_ps = PWSH or POWERSHELL5
        uv_cmd = (
            "@echo off\r\n"
            'setlocal\r\n'
            f'"{server_ps}" -NoProfile -ExecutionPolicy Bypass -File "%~dp0uvfake.ps1" %*\r\n'
            "exit /b %ERRORLEVEL%\r\n"
        )
        (binp / "uv.cmd").write_text(uv_cmd, encoding="utf-8", newline="")
        (binp / "uvfake.ps1").write_text(FAKE_UV_PS1, encoding="utf-8")
    (binp / "curl.cmd").write_text(FAKE_CURL_CMD, encoding="utf-8", newline="")
    return {
        "bin": binp,
        "home": home,
        "tmp": tmpd,
        "uv_log": logs / "uv.log",
        "curl_log": logs / "curl.log",
    }


def _ps_env(box: dict, **over) -> dict:
    env = dict(os.environ)
    for key in ("PETFiSH_INSTALL_PY", "UV_INSTALL_DIR", "UV_UNMANAGED_INSTALL"):
        env.pop(key, None)
    sysroot = env.get("SystemRoot", r"C:\Windows")
    sys32 = os.path.join(sysroot, "System32")
    env["PATH"] = os.pathsep.join([str(box["bin"]), sys32, sysroot])
    env["USERPROFILE"] = str(box["home"])
    env["TEMP"] = str(box["tmp"])
    env["TMP"] = str(box["tmp"])
    env["FAKE_UV_LOG"] = str(box["uv_log"])
    env["FAKE_UV_EXIT"] = "0"
    env["FAKE_CURL_LOG"] = str(box["curl_log"])
    env["FAKE_PRIMARY_OK"] = "0"
    env["FAKE_GHFAST_OK"] = "0"
    env["FAKE_GHPROXY_OK"] = "0"
    env["FAKE_UV_OK"] = "0"
    env["FAKE_HTML"] = "0"
    for k, v in over.items():
        env[k] = str(v)
    return env


def _run_ps(exe: str, args, env: dict) -> subprocess.CompletedProcess:
    assert BOOTSTRAP_PS1.exists(), "bootstrap.ps1 is missing"
    return subprocess.run(
        [exe, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(BOOTSTRAP_PS1),
         *[str(a) for a in args]],
        env=env,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
    )


PS_EXES = [p for p in (PWSH, POWERSHELL5) if p]
PS_EXE_IDS = [Path(p).name for p in PS_EXES]
requires_ps_hosts = pytest.mark.skipif(
    not PS_EXES, reason="No PowerShell host available"
)


def _run_ps_cmd(exe: str, cmd: str, env: dict) -> subprocess.CompletedProcess:
    """Run a raw -Command string in a child PowerShell (as a user would)."""
    assert BOOTSTRAP_PS1.exists(), "bootstrap.ps1 is missing"
    return subprocess.run(
        [exe, "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", cmd],
        env=env,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
    )


def _scriptblock_cmd(args_literal: str) -> str:
    """The documented one-liner form, reading the local script into a scriptblock."""
    return (
        "$pfSrc = Get-Content -Raw -LiteralPath '" + str(BOOTSTRAP_PS1) + "';"
        "$pfSb = [scriptblock]::Create($pfSrc);"
        "& $pfSb " + args_literal
    )


def _direct_cmd(args_literal: str) -> str:
    """The direct call form: & <script> <args>."""
    return "& '" + str(BOOTSTRAP_PS1) + "' " + args_literal


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _read_lines(path: Path) -> list[str]:
    if not path.exists():
        return []
    return path.read_text(encoding="utf-8", errors="replace").splitlines()


def _text(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


# ===========================================================================
# sh bootstrap cases
# ===========================================================================


@requires_sh
def test_sh_uv_on_path_is_used(tmp_path):
    box = _make_sh_sandbox(tmp_path)
    _add_uv_to_path(box)
    install_py = tmp_path / "local-install.py"
    install_py.write_text(VALID_INSTALL_STUB, encoding="utf-8")
    env = _sh_env(box)

    r = _run_sh(["--install-script", str(install_py), "--platform", "opencode"], env)

    assert r.returncode == 0, (r.stdout, r.stderr)
    assert _read_lines(box["curl_log"]) == [], "no download should happen when uv + script are local"
    args = _read_lines(box["uv_log"])
    assert args[:4] == ["run", "--script", str(install_py), "--global"]
    assert args[-2:] == ["--pack", "companion"], "default --pack companion must be appended"


@requires_sh
def test_sh_uv_missing_downloads_validates_and_sets_no_modify_path(tmp_path):
    box = _make_sh_sandbox(tmp_path)  # no uv on PATH
    visible_uv = shutil.which("uv", path=f"{box['bin']}:/usr/bin:/bin")
    if visible_uv:
        pytest.skip(f"system uv visible on controlled PATH ({visible_uv}); cannot simulate 'uv missing'")
    bashrc = box["home"] / ".bashrc"
    profile = box["home"] / ".profile"
    bashrc.write_bytes(b"SENTINEL-BASHRC\n")
    profile.write_bytes(b"SENTINEL-PROFILE\n")
    install_py = tmp_path / "local-install.py"
    install_py.write_text(VALID_INSTALL_STUB, encoding="utf-8")
    env = _sh_env(box, FAKE_UV_OK="1")

    r = _run_sh(["--install-script", str(install_py), "--pack", "companion"], env)

    assert r.returncode == 0, (r.stdout, r.stderr)
    curl_calls = _read_lines(box["curl_log"])
    assert len(curl_calls) == 1 and "astral.sh/uv/install.sh" in curl_calls[0]
    assert box["uvinstaller_log"].read_text(encoding="utf-8") == "1", (
        "uv installer must be invoked with UV_NO_MODIFY_PATH=1"
    )
    assert bashrc.read_bytes() == b"SENTINEL-BASHRC\n"
    assert profile.read_bytes() == b"SENTINEL-PROFILE\n"
    args = _read_lines(box["uv_log"])
    assert args[:4] == ["run", "--script", str(install_py), "--global"]


@requires_sh
def test_sh_primary_fail_falls_back_to_mirror(tmp_path):
    box = _make_sh_sandbox(tmp_path)
    _add_uv_to_path(box)
    env = _sh_env(box, FAKE_PRIMARY_OK="0", FAKE_GHFAST_OK="1")

    r = _run_sh(["--pack", "companion", "--platform", "opencode"], env)

    assert r.returncode == 0, (r.stdout, r.stderr)
    curl_calls = _read_lines(box["curl_log"])
    primary_idx = next(i for i, u in enumerate(curl_calls) if "raw.githubusercontent.com" in u and "ghfast" not in u)
    mirror_idx = next(i for i, u in enumerate(curl_calls) if "ghfast.top" in u)
    assert primary_idx < mirror_idx, curl_calls
    assert "ghfast.top" in r.stdout.lower()
    args = _read_lines(box["uv_log"])
    assert args[0] == "run"
    assert args[2] not in ("", None)
    assert "http" not in args[2], "uv must run the saved temp file, not a URL"


@requires_sh
def test_sh_html_page_is_rejected(tmp_path):
    box = _make_sh_sandbox(tmp_path)
    _add_uv_to_path(box)
    env = _sh_env(box, FAKE_HTML="1")

    r = _run_sh(["--pack", "companion"], env)

    assert r.returncode != 0
    assert _read_lines(box["uv_log"]) == [], "installer must not run on a failed validation"
    assert "validation failed" in (r.stdout + r.stderr).lower()


@requires_sh
def test_sh_arguments_passed_through_in_order_and_default_pack(tmp_path):
    box = _make_sh_sandbox(tmp_path)
    _add_uv_to_path(box)
    install_py = tmp_path / "local-install.py"
    install_py.write_text(VALID_INSTALL_STUB, encoding="utf-8")
    env = _sh_env(box)

    # With --pack provided: no default is added.
    r = _run_sh(
        [
            "--install-script", str(install_py),
            "--pack", "init,companion",
            "--platform", "opencode",
            "--force",
            "--upgrade",
            "--default-agent", "sisyphus",
            "--branch", "x",
            "--repo", "o/r",
        ],
        env,
    )
    assert r.returncode == 0, (r.stdout, r.stderr)
    args = _read_lines(box["uv_log"])
    expected = [
        "run", "--script", str(install_py), "--global",
        "--pack", "init,companion",
        "--platform", "opencode",
        "--force",
        "--upgrade",
        "--default-agent", "sisyphus",
        "--branch", "x",
        "--repo", "o/r",
    ]
    assert args == expected, args

    # Without --pack: default companion appended once.
    box["uv_log"].write_text("", encoding="utf-8")
    r = _run_sh(["--install-script", str(install_py), "--platform", "opencode"], env)
    assert r.returncode == 0, (r.stdout, r.stderr)
    args = _read_lines(box["uv_log"])
    assert args == [
        "run", "--script", str(install_py), "--global",
        "--platform", "opencode",
        "--pack", "companion",
    ], args


@requires_sh
def test_sh_exit_code_is_propagated(tmp_path):
    box = _make_sh_sandbox(tmp_path)
    _add_uv_to_path(box)
    install_py = tmp_path / "local-install.py"
    install_py.write_text(VALID_INSTALL_STUB, encoding="utf-8")
    env = _sh_env(box, FAKE_UV_EXIT="7")

    r = _run_sh(["--install-script", str(install_py), "--pack", "companion"], env)

    assert r.returncode == 7


@requires_sh
def test_sh_install_script_skips_downloads(tmp_path):
    box = _make_sh_sandbox(tmp_path)
    _add_uv_to_path(box)
    install_py = tmp_path / "local-install.py"
    install_py.write_text(VALID_INSTALL_STUB, encoding="utf-8")
    env = _sh_env(box)  # every download flag is 0: any download attempt would fail

    r = _run_sh(["--install-script", str(install_py), "--pack", "companion"], env)

    assert r.returncode == 0, (r.stdout, r.stderr)
    assert _read_lines(box["curl_log"]) == []
    args = _read_lines(box["uv_log"])
    assert args[2] == str(install_py)


@requires_sh
@pytest.mark.parametrize("uv_exit", ["0", "5"])
def test_sh_download_uses_temp_dir_and_cleans_up(tmp_path, uv_exit):
    """A downloaded install.py lives in a mktemp -d directory invoked via
    ``uv run --script``; both the file and its petfish-install.* directory are
    removed after exit, for a zero and a non-zero uv exit code."""
    box = _make_sh_sandbox(tmp_path)
    _add_uv_to_path(box)
    env = _sh_env(box, FAKE_PRIMARY_OK="1", FAKE_UV_EXIT=uv_exit)

    r = _run_sh([], env)  # no --install-script: the download branch runs

    assert r.returncode == int(uv_exit), (r.stdout, r.stderr)
    args = _read_lines(box["uv_log"])
    assert args[:2] == ["run", "--script"], args
    script_path = args[2]
    assert args[3] == "--global", args
    assert script_path.endswith("/install.py"), script_path
    assert script_path.startswith(str(box["tmp"])), (script_path, str(box["tmp"]))
    parent = Path(script_path).parent
    assert parent.name.startswith("petfish-install."), parent.name
    # Both the file and its temp directory must be gone after the process exits.
    assert not Path(script_path).exists(), script_path
    assert not parent.exists(), parent
    assert list(box["tmp"].glob("petfish-install.*")) == []


@requires_sh
def test_sh_install_script_extensionless_uses_run_script(tmp_path):
    """An extensionless --install-script path still gets ``uv run --script <path>``."""
    box = _make_sh_sandbox(tmp_path)
    _add_uv_to_path(box)
    install_py = tmp_path / "install-script-noext"
    install_py.write_text(VALID_INSTALL_STUB, encoding="utf-8")
    env = _sh_env(box)

    r = _run_sh(["--install-script", str(install_py), "--pack", "companion"], env)

    assert r.returncode == 0, (r.stdout, r.stderr)
    assert _read_lines(box["curl_log"]) == [], "a local installer must not download"
    args = _read_lines(box["uv_log"])
    assert args[:4] == ["run", "--script", str(install_py), "--global"], args


@requires_sh
def test_sh_posix_syntax(tmp_path):
    assert BOOTSTRAP_SH.exists(), "bootstrap.sh is missing"
    r = subprocess.run(
        [POSIX_SH, "-n", str(BOOTSTRAP_SH)],
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=60,
    )
    assert r.returncode == 0, (r.stdout, r.stderr)


@requires_sh
def test_sh_shellcheck_when_available(tmp_path):
    sc = shutil.which("shellcheck")
    if sc is None:
        pytest.skip("shellcheck not available")
    assert BOOTSTRAP_SH.exists(), "bootstrap.sh is missing"
    r = subprocess.run(
        [sc, str(BOOTSTRAP_SH)],
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
    )
    assert r.returncode == 0, (r.stdout, r.stderr)


# ===========================================================================
# PowerShell bootstrap cases
# ===========================================================================


@requires_pwsh
def test_ps_uv_on_path_delegates_and_keeps_profiles(tmp_path):
    box = _make_ps_sandbox(tmp_path)
    bashrc = box["home"] / ".bashrc"
    profile = box["home"] / ".profile"
    bashrc.write_bytes(b"SENTINEL-BASHRC\n")
    profile.write_bytes(b"SENTINEL-PROFILE\n")
    install_py = tmp_path / "local-install.py"
    install_py.write_text(VALID_INSTALL_STUB, encoding="utf-8")
    env = _ps_env(box)

    r = _run_ps(
        PWSH,
        ["-InstallScript", str(install_py), "--pack", "companion", "--platform", "opencode"],
        env,
    )

    assert r.returncode == 0, (r.stdout, r.stderr)
    args = _read_lines(box["uv_log"])
    assert args == [
        "run", "--script", str(install_py), "--global",
        "--pack", "companion", "--platform", "opencode",
    ], args
    assert bashrc.read_bytes() == b"SENTINEL-BASHRC\n"
    assert profile.read_bytes() == b"SENTINEL-PROFILE\n"


@requires_pwsh
def test_ps_default_pack_only_when_missing(tmp_path):
    box = _make_ps_sandbox(tmp_path)
    install_py = tmp_path / "local-install.py"
    install_py.write_text(VALID_INSTALL_STUB, encoding="utf-8")
    env = _ps_env(box)

    r = _run_ps(PWSH, ["-InstallScript", str(install_py), "--platform", "opencode"], env)
    assert r.returncode == 0, (r.stdout, r.stderr)
    args = _read_lines(box["uv_log"])
    assert args == [
        "run", "--script", str(install_py), "--global",
        "--platform", "opencode",
        "--pack", "companion",
    ], args


@requires_pwsh
def test_ps_exit_code_propagated(tmp_path):
    box = _make_ps_sandbox(tmp_path)
    install_py = tmp_path / "local-install.py"
    install_py.write_text(VALID_INSTALL_STUB, encoding="utf-8")
    env = _ps_env(box, FAKE_UV_EXIT="9")

    r = _run_ps(PWSH, ["-InstallScript", str(install_py), "--pack", "companion"], env)
    assert r.returncode == 9


@requires_pwsh
def test_ps_install_script_uses_local_file(tmp_path):
    box = _make_ps_sandbox(tmp_path)
    install_py = tmp_path / "local-install.py"
    install_py.write_text(VALID_INSTALL_STUB, encoding="utf-8")
    env = _ps_env(box)

    r = _run_ps(PWSH, ["-InstallScript", str(install_py), "--pack", "companion"], env)
    assert r.returncode == 0, (r.stdout, r.stderr)
    assert _read_lines(box["uv_log"])[2] == str(install_py)


@requires_pwsh
def test_ps1_parses_with_pwsh():
    assert BOOTSTRAP_PS1.exists(), "bootstrap.ps1 is missing"
    cmd = (
        "$t=$null;$e=$null;"
        "[void][System.Management.Automation.Language.Parser]::ParseFile("
        f"'{BOOTSTRAP_PS1}',[ref]$t,[ref]$e);"
        "if($e.Count -gt 0){ $e | Out-String | Write-Output; exit 1 } else { exit 0 }"
    )
    r = subprocess.run(
        [PWSH, "-NoProfile", "-Command", cmd],
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
    )
    assert r.returncode == 0, (r.stdout, r.stderr)


@requires_powershell5
def test_ps1_powershell51_smoke(tmp_path):
    box = _make_ps_sandbox(tmp_path)
    install_py = tmp_path / "local-install.py"
    install_py.write_text(VALID_INSTALL_STUB, encoding="utf-8")
    env = _ps_env(box)

    r = _run_ps(
        POWERSHELL5,
        ["-InstallScript", str(install_py), "--pack", "companion", "--help"],
        env,
    )
    assert r.returncode == 0, (r.stdout, r.stderr)
    args = _read_lines(box["uv_log"])
    assert args[:4] == ["run", "--script", str(install_py), "--global"]
    assert "--help" in args


# ===========================================================================
# Unit A: --branch REF
# ===========================================================================


@requires_sh
def test_sh_branch_selects_install_py_url(tmp_path):
    box = _make_sh_sandbox(tmp_path)
    _add_uv_to_path(box)
    env = _sh_env(box, FAKE_PRIMARY_OK="1")

    r = _run_sh(["--branch", BRANCH_REF], env)

    assert r.returncode == 0, (r.stdout, r.stderr)
    assert _read_lines(box["curl_log"]) == [BRANCH_INSTALL_PY_URL]
    args = _read_lines(box["uv_log"])
    assert args[:4] == ["run", "--script", args[2], "--global"]
    assert args[4:6] == ["--branch", BRANCH_REF]
    assert args[-2:] == ["--pack", "companion"]


@requires_sh
def test_sh_branch_equals_form_selects_install_py_url(tmp_path):
    box = _make_sh_sandbox(tmp_path)
    _add_uv_to_path(box)
    env = _sh_env(box, FAKE_PRIMARY_OK="1")

    r = _run_sh([f"--branch={BRANCH_REF}"], env)

    assert r.returncode == 0, (r.stdout, r.stderr)
    assert _read_lines(box["curl_log"]) == [BRANCH_INSTALL_PY_URL]
    assert _read_lines(box["uv_log"])[4] == f"--branch={BRANCH_REF}"


@requires_sh
def test_sh_branch_passthrough_with_install_script(tmp_path):
    box = _make_sh_sandbox(tmp_path)
    _add_uv_to_path(box)
    install_py = tmp_path / "local-install.py"
    install_py.write_text(VALID_INSTALL_STUB, encoding="utf-8")
    env = _sh_env(box)

    r = _run_sh(["--install-script", str(install_py), "--branch", BRANCH_REF], env)

    assert r.returncode == 0, (r.stdout, r.stderr)
    assert _read_lines(box["curl_log"]) == [], "a local installer must not download"
    assert _read_lines(box["uv_log"]) == [
        "run", "--script", str(install_py), "--global",
        "--branch", BRANCH_REF,
        "--pack", "companion",
    ]


@requires_sh
def test_sh_default_branch_is_master(tmp_path):
    box = _make_sh_sandbox(tmp_path)
    _add_uv_to_path(box)
    env = _sh_env(box, FAKE_PRIMARY_OK="1")

    r = _run_sh([], env)

    assert r.returncode == 0, (r.stdout, r.stderr)
    assert _read_lines(box["curl_log"]) == [MASTER_INSTALL_PY_URL]


@requires_sh
@pytest.mark.parametrize("ref", INVALID_BRANCH_REFS)
def test_sh_invalid_branch_ref_exits_2_without_download(tmp_path, ref):
    box = _make_sh_sandbox(tmp_path)
    _add_uv_to_path(box)
    env = _sh_env(box, FAKE_PRIMARY_OK="1")

    r = _run_sh(["--branch", ref], env)

    assert r.returncode == 2, (ref, r.returncode, r.stdout, r.stderr)
    assert "invalid --branch" in (r.stdout + r.stderr).lower()
    assert _read_lines(box["curl_log"]) == []
    assert _read_lines(box["uv_log"]) == []


@requires_sh
def test_sh_branch_ref_starting_with_dash_rejected(tmp_path):
    box = _make_sh_sandbox(tmp_path)
    _add_uv_to_path(box)
    env = _sh_env(box, FAKE_PRIMARY_OK="1")

    r = _run_sh(["--branch=-foo"], env)

    assert r.returncode == 2, (r.stdout, r.stderr)
    assert "invalid --branch" in (r.stdout + r.stderr).lower()
    assert _read_lines(box["curl_log"]) == []
    assert _read_lines(box["uv_log"]) == []


@requires_sh
def test_sh_branch_ref_trailing_newline_rejected(tmp_path):
    box = _make_sh_sandbox(tmp_path)
    _add_uv_to_path(box)
    env = _sh_env(box, FAKE_PRIMARY_OK="1")

    r = _run_sh(["--branch", "good\n"], env)

    assert r.returncode == 2, (r.stdout, r.stderr)
    assert "invalid --branch" in (r.stdout + r.stderr).lower()
    assert _read_lines(box["curl_log"]) == []
    assert _read_lines(box["uv_log"]) == []


@requires_sh
def test_sh_exit_2_removes_passthrough_file(tmp_path):
    box = _make_sh_sandbox(tmp_path)
    _add_uv_to_path(box)
    env = _sh_env(box, FAKE_PRIMARY_OK="1")

    r = _run_sh(["--branch", ".."], env)

    assert r.returncode == 2, (r.stdout, r.stderr)
    assert list(box["tmp"].glob("petfish-args.*")) == []


@requires_pwsh
def test_ps_branch_selects_install_py_url(tmp_path):
    box = _make_ps_sandbox(tmp_path)
    env = _ps_env(box, FAKE_PRIMARY_OK="1")

    r = _run_ps(PWSH, ["--branch", BRANCH_REF], env)

    assert r.returncode == 0, (r.stdout, r.stderr)
    assert _read_lines(box["curl_log"]) == [BRANCH_INSTALL_PY_URL]
    args = _read_lines(box["uv_log"])
    assert args[:4] == ["run", "--script", args[2], "--global"]
    assert args[4:6] == ["--branch", BRANCH_REF]
    assert args[-2:] == ["--pack", "companion"]


@requires_pwsh
def test_ps_branch_equals_form_selects_install_py_url(tmp_path):
    box = _make_ps_sandbox(tmp_path)
    env = _ps_env(box, FAKE_PRIMARY_OK="1")

    r = _run_ps(PWSH, [f"--branch={BRANCH_REF}"], env)

    assert r.returncode == 0, (r.stdout, r.stderr)
    assert _read_lines(box["curl_log"]) == [BRANCH_INSTALL_PY_URL]
    assert _read_lines(box["uv_log"])[4] == f"--branch={BRANCH_REF}"


@requires_pwsh
def test_ps_branch_passthrough_with_install_script(tmp_path):
    box = _make_ps_sandbox(tmp_path)
    install_py = tmp_path / "local-install.py"
    install_py.write_text(VALID_INSTALL_STUB, encoding="utf-8")
    env = _ps_env(box)

    r = _run_ps(PWSH, ["-InstallScript", str(install_py), "--branch", BRANCH_REF], env)

    assert r.returncode == 0, (r.stdout, r.stderr)
    assert _read_lines(box["curl_log"]) == [], "a local installer must not download"
    assert _read_lines(box["uv_log"]) == [
        "run", "--script", str(install_py), "--global",
        "--branch", BRANCH_REF,
        "--pack", "companion",
    ]


@requires_pwsh
def test_ps_default_branch_is_master(tmp_path):
    box = _make_ps_sandbox(tmp_path)
    env = _ps_env(box, FAKE_PRIMARY_OK="1")

    r = _run_ps(PWSH, [], env)

    assert r.returncode == 0, (r.stdout, r.stderr)
    assert _read_lines(box["curl_log"]) == [MASTER_INSTALL_PY_URL]


@requires_pwsh
@pytest.mark.parametrize("ref", INVALID_BRANCH_REFS)
def test_ps_invalid_branch_ref_exits_2_without_download(tmp_path, ref):
    box = _make_ps_sandbox(tmp_path)
    env = _ps_env(box, FAKE_PRIMARY_OK="1")

    r = _run_ps(PWSH, ["--branch", ref], env)

    assert r.returncode == 2, (ref, r.returncode, r.stdout, r.stderr)
    assert "invalid --branch" in (r.stdout + r.stderr).lower()
    assert _read_lines(box["curl_log"]) == []
    assert _read_lines(box["uv_log"]) == []


@requires_pwsh
def test_ps_branch_ref_starting_with_dash_rejected(tmp_path):
    box = _make_ps_sandbox(tmp_path)
    env = _ps_env(box, FAKE_PRIMARY_OK="1")

    r = _run_ps(PWSH, ["--branch=-foo"], env)

    assert r.returncode == 2, (r.stdout, r.stderr)
    assert "invalid --branch" in (r.stdout + r.stderr).lower()
    assert _read_lines(box["curl_log"]) == []
    assert _read_lines(box["uv_log"]) == []


@requires_pwsh
def test_ps_branch_validates_every_occurrence(tmp_path):
    box = _make_ps_sandbox(tmp_path)
    env = _ps_env(box, FAKE_PRIMARY_OK="1")

    r = _run_ps(PWSH, ["--branch", "../evil", "--branch", "good"], env)

    assert r.returncode == 2, (r.stdout, r.stderr)
    assert "invalid --branch" in (r.stdout + r.stderr).lower()
    assert _read_lines(box["curl_log"]) == []
    assert _read_lines(box["uv_log"]) == []


@requires_pwsh
def test_ps_branch_ref_trailing_newline_rejected(tmp_path):
    box = _make_ps_sandbox(tmp_path)
    install_py = tmp_path / "local-install.py"
    install_py.write_text(VALID_INSTALL_STUB, encoding="utf-8")
    env = _ps_env(box)
    # The script reads $args; -InstallScript is accepted by name only, so a
    # newline-bearing --branch value can follow it without positional binding.
    cmd = (
        "$pfSrc = Get-Content -LiteralPath '" + str(BOOTSTRAP_PS1) + "' -Raw;"
        "$pfSb = [scriptblock]::Create($pfSrc);"
        "$pfVal = 'good' + [char]10;"
        "& $pfSb -InstallScript '" + str(install_py) + "' --branch $pfVal"
    )

    r = subprocess.run(
        [PWSH, "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", cmd],
        env=env,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
    )

    assert r.returncode == 2, (r.stdout, r.stderr)
    assert "invalid --branch" in (r.stdout + r.stderr).lower()
    assert _read_lines(box["curl_log"]) == []
    assert _read_lines(box["uv_log"]) == []


# ===========================================================================
# Round 3: documented invocation forms (real child PowerShell)
# ===========================================================================


@requires_ps_hosts
@pytest.mark.parametrize("ps_exe", PS_EXES, ids=PS_EXE_IDS)
def test_ps_documented_scriptblock_pack_comma(tmp_path, ps_exe):
    box = _make_ps_sandbox(tmp_path)
    env = _ps_env(box, FAKE_PRIMARY_OK="1")

    r = _run_ps_cmd(ps_exe, _scriptblock_cmd("--pack init,companion"), env)

    assert r.returncode == 0, (ps_exe, r.stdout, r.stderr)
    args = _read_lines(box["uv_log"])
    assert args[0] == "run"
    assert "http" not in args[2]
    assert args[3] == "--global"
    assert args[4:] == ["--pack", "init,companion"], args


@requires_ps_hosts
@pytest.mark.parametrize("ps_exe", PS_EXES, ids=PS_EXE_IDS)
def test_ps_documented_scriptblock_upgrade(tmp_path, ps_exe):
    box = _make_ps_sandbox(tmp_path)
    env = _ps_env(box, FAKE_PRIMARY_OK="1")

    r = _run_ps_cmd(ps_exe, _scriptblock_cmd("--upgrade"), env)

    assert r.returncode == 0, (ps_exe, r.stdout, r.stderr)
    args = _read_lines(box["uv_log"])
    assert args[0] == "run"
    assert args[3] == "--global"
    assert args[4:] == ["--upgrade"], args
    assert "--pack" not in args


@requires_ps_hosts
@pytest.mark.parametrize("ps_exe", PS_EXES, ids=PS_EXE_IDS)
def test_ps_documented_scriptblock_branch_and_pack(tmp_path, ps_exe):
    box = _make_ps_sandbox(tmp_path)
    env = _ps_env(box, FAKE_PRIMARY_OK="1")

    r = _run_ps_cmd(
        ps_exe,
        _scriptblock_cmd("--branch feat/demo --pack init,companion"),
        env,
    )

    assert r.returncode == 0, (ps_exe, r.stdout, r.stderr)
    calls = _read_lines(box["curl_log"])
    assert any("/feat/demo/install.py" in u for u in calls), calls
    args = _read_lines(box["uv_log"])
    assert args[4:] == ["--branch", "feat/demo", "--pack", "init,companion"], args


@requires_ps_hosts
@pytest.mark.parametrize("ps_exe", PS_EXES, ids=PS_EXE_IDS)
def test_ps_documented_direct_pack_comma(tmp_path, ps_exe):
    box = _make_ps_sandbox(tmp_path)
    env = _ps_env(box, FAKE_PRIMARY_OK="1")

    r = _run_ps_cmd(ps_exe, _direct_cmd("--pack init,companion"), env)

    assert r.returncode == 0, (ps_exe, r.stdout, r.stderr)
    args = _read_lines(box["uv_log"])
    assert args[4:] == ["--pack", "init,companion"], args


@requires_ps_hosts
@pytest.mark.parametrize("ps_exe", PS_EXES, ids=PS_EXE_IDS)
def test_ps_documented_named_install_script(tmp_path, ps_exe):
    box = _make_ps_sandbox(tmp_path)
    install_py = tmp_path / "local-install.py"
    install_py.write_text(VALID_INSTALL_STUB, encoding="utf-8")
    env = _ps_env(box)

    r = _run_ps_cmd(
        ps_exe,
        _direct_cmd("-InstallScript '" + str(install_py) + "' --pack init,companion"),
        env,
    )

    assert r.returncode == 0, (ps_exe, r.stdout, r.stderr)
    assert _read_lines(box["curl_log"]) == []
    args = _read_lines(box["uv_log"])
    assert args == ["run", "--script", str(install_py), "--global", "--pack", "init,companion"], args


@requires_ps_hosts
@pytest.mark.parametrize("ps_exe", PS_EXES, ids=PS_EXE_IDS)
def test_ps_documented_install_script_space_form(tmp_path, ps_exe):
    box = _make_ps_sandbox(tmp_path)
    install_py = tmp_path / "local-install.py"
    install_py.write_text(VALID_INSTALL_STUB, encoding="utf-8")
    env = _ps_env(box)

    r = _run_ps_cmd(
        ps_exe,
        _scriptblock_cmd("--install-script '" + str(install_py) + "' --pack init,companion"),
        env,
    )

    assert r.returncode == 0, (ps_exe, r.stdout, r.stderr)
    assert _read_lines(box["curl_log"]) == []
    args = _read_lines(box["uv_log"])
    assert args == ["run", "--script", str(install_py), "--global", "--pack", "init,companion"], args


@requires_ps_hosts
@pytest.mark.parametrize("ps_exe", PS_EXES, ids=PS_EXE_IDS)
def test_ps_documented_install_script_equals_form(tmp_path, ps_exe):
    box = _make_ps_sandbox(tmp_path)
    install_py = tmp_path / "local-install.py"
    install_py.write_text(VALID_INSTALL_STUB, encoding="utf-8")
    env = _ps_env(box)

    r = _run_ps_cmd(
        ps_exe,
        _scriptblock_cmd("--install-script='" + str(install_py) + "' --pack init,companion"),
        env,
    )

    assert r.returncode == 0, (ps_exe, r.stdout, r.stderr)
    assert _read_lines(box["curl_log"]) == []
    args = _read_lines(box["uv_log"])
    assert args == ["run", "--script", str(install_py), "--global", "--pack", "init,companion"], args


# ===========================================================================
# Round 3: temporary-file cleanup on failure (W3)
# ===========================================================================


@requires_pwsh
def test_ps_failed_install_py_download_removes_temp_file(tmp_path):
    box = _make_ps_sandbox(tmp_path)  # uv present; every FAKE_* download flag is 0
    env = _ps_env(box)

    r = _run_ps(PWSH, [], env)

    assert r.returncode != 0, (r.stdout, r.stderr)
    assert list(box["tmp"].glob("petfish-install-*.py")) == []


@requires_pwsh
def test_ps_failed_uv_installer_download_removes_temp_file(tmp_path):
    box = _make_ps_sandbox(tmp_path, with_uv=False)
    env = _ps_env(box)

    r = _run_ps(PWSH, [], env)

    assert r.returncode != 0, (r.stdout, r.stderr)
    assert list(box["tmp"].glob("petfish-uv-install-*.ps1")) == []


@requires_ps_hosts
@pytest.mark.parametrize("ps_exe", PS_EXES, ids=PS_EXE_IDS)
def test_ps_documented_failed_download_removes_temp_file(tmp_path, ps_exe):
    box = _make_ps_sandbox(tmp_path)  # uv present; every FAKE_* download flag is 0
    env = _ps_env(box)

    r = _run_ps_cmd(ps_exe, _scriptblock_cmd(""), env)

    assert r.returncode != 0, (ps_exe, r.stdout, r.stderr)
    assert list(box["tmp"].glob("petfish-install-*.py")) == []


# ===========================================================================
# K8: download source trust / mirror warning
# ===========================================================================

MIRROR_WARNING = (
    "WARNING: install.py was fetched through the mirror {host}; "
    "its content was not verified against a signature"
)


@requires_sh
def test_sh_mirror_prints_warning(tmp_path):
    box = _make_sh_sandbox(tmp_path)
    _add_uv_to_path(box)
    env = _sh_env(box, FAKE_PRIMARY_OK="0", FAKE_GHFAST_OK="1")

    r = _run_sh([], env)

    assert r.returncode == 0, (r.stdout, r.stderr)
    assert MIRROR_WARNING.format(host="ghfast.top") in r.stdout, r.stdout
    args = _read_lines(box["uv_log"])
    assert args[0] == "run"
    assert "http" not in args[2]


@requires_sh
def test_sh_canonical_no_warning(tmp_path):
    box = _make_sh_sandbox(tmp_path)
    _add_uv_to_path(box)
    env = _sh_env(box, FAKE_PRIMARY_OK="1")

    r = _run_sh([], env)

    assert r.returncode == 0, (r.stdout, r.stderr)
    assert "WARNING" not in r.stdout
    assert _read_lines(box["uv_log"])[0] == "run"


@requires_pwsh
def test_ps_mirror_prints_warning(tmp_path):
    box = _make_ps_sandbox(tmp_path)
    env = _ps_env(box, FAKE_PRIMARY_OK="0", FAKE_GHFAST_OK="1")

    r = _run_ps(PWSH, [], env)

    assert r.returncode == 0, (r.stdout, r.stderr)
    assert MIRROR_WARNING.format(host="ghfast.top") in r.stdout, r.stdout
    args = _read_lines(box["uv_log"])
    assert args[0] == "run"
    assert "http" not in args[2]


@requires_pwsh
def test_ps_canonical_no_warning(tmp_path):
    box = _make_ps_sandbox(tmp_path)
    env = _ps_env(box, FAKE_PRIMARY_OK="1")

    r = _run_ps(PWSH, [], env)

    assert r.returncode == 0, (r.stdout, r.stderr)
    assert "WARNING" not in r.stdout
    assert _read_lines(box["uv_log"])[0] == "run"


# ===========================================================================
# K10: argument edge cases
# ===========================================================================


@requires_sh
def test_sh_install_script_without_value_is_error(tmp_path):
    box = _make_sh_sandbox(tmp_path)
    _add_uv_to_path(box)
    env = _sh_env(box)

    r = _run_sh(["--install-script"], env)

    assert r.returncode != 0
    assert _read_lines(box["curl_log"]) == [], "must not fall through to download"
    assert _read_lines(box["uv_log"]) == []


@requires_sh
@pytest.mark.parametrize("extra,expected", MATRIX_CASES)
def test_sh_argument_matrix(tmp_path, extra, expected):
    box = _make_sh_sandbox(tmp_path)
    _add_uv_to_path(box)
    install_py = tmp_path / "local-install.py"
    install_py.write_text(VALID_INSTALL_STUB, encoding="utf-8")
    env = _sh_env(box)

    r = _run_sh(["--install-script", str(install_py), *extra], env)

    assert r.returncode == 0, (r.stdout, r.stderr)
    assert _read_lines(box["uv_log"]) == ["run", "--script", str(install_py), "--global", *expected]


@requires_pwsh
def test_ps_install_script_without_value_is_error(tmp_path):
    box = _make_ps_sandbox(tmp_path)
    env = _ps_env(box)

    r = _run_ps(PWSH, ["-InstallScript"], env)

    assert r.returncode != 0
    assert _read_lines(box["curl_log"]) == [], "must not fall through to download"
    assert _read_lines(box["uv_log"]) == []


@requires_pwsh
def test_ps_install_script_flag_value_is_error(tmp_path):
    box = _make_ps_sandbox(tmp_path)
    env = _ps_env(box)

    r = _run_ps(PWSH, ["-InstallScript", "--pack", "companion"], env)

    assert r.returncode != 0
    assert "requires a value" in (r.stdout + r.stderr).lower(), (r.stdout, r.stderr)
    assert _read_lines(box["curl_log"]) == [], "must not fall through to download"


def _assert_ps_argument_matrix(exe: str, tmp_path: Path) -> None:
    for idx, (extra, expected) in enumerate(MATRIX_CASES):
        box = _make_ps_sandbox(tmp_path / f"case{idx}")
        install_py = tmp_path / f"local{idx}.py"
        install_py.write_text(VALID_INSTALL_STUB, encoding="utf-8")
        env = _ps_env(box)
        r = _run_ps(exe, ["-InstallScript", str(install_py), *extra], env)
        assert r.returncode == 0, (idx, extra, r.stdout, r.stderr)
        args = _read_lines(box["uv_log"])
        assert args == ["run", "--script", str(install_py), "--global", *expected], (idx, extra, args)


@requires_pwsh
def test_ps_argument_matrix_pwsh(tmp_path):
    _assert_ps_argument_matrix(PWSH, tmp_path)


@requires_powershell5
def test_ps_argument_matrix_powershell51(tmp_path):
    _assert_ps_argument_matrix(POWERSHELL5, tmp_path)


@requires_pwsh
def test_ps_scriptblock_one_liner_binds_args(tmp_path):
    box = _make_ps_sandbox(tmp_path)
    install_py = tmp_path / "local-install.py"
    install_py.write_text(VALID_INSTALL_STUB, encoding="utf-8")
    env = _ps_env(box)
    cmd = (
        "$pfSrc = Get-Content -LiteralPath '" + str(BOOTSTRAP_PS1) + "' -Raw;"
        "$pfSb = [scriptblock]::Create($pfSrc);"
        "& $pfSb -InstallScript '" + str(install_py) + "' --pack companion --upgrade"
    )

    r = subprocess.run(
        [PWSH, "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", cmd],
        env=env,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        timeout=180,
    )

    assert r.returncode == 0, (r.stdout, r.stderr)
    args = _read_lines(box["uv_log"])
    assert args == ["run", "--script", str(install_py), "--global", "--pack", "companion", "--upgrade"], args


def test_ps1_documents_recommended_one_liner():
    text = _text(BOOTSTRAP_PS1)
    assert "[scriptblock]::Create" in text
    assert "irm" in text
    assert "iex" in text


def test_scripts_document_master_install_py_source():
    for path in (BOOTSTRAP_SH, BOOTSTRAP_PS1):
        low = _text(path).lower()
        assert "master" in low and "release" in low, (
            f"{path.name} should document that install.py comes from master"
        )


# ===========================================================================
# Static safety checks (platform independent)
# ===========================================================================

RECURSIVE_DELETION_PATTERNS = [
    "rm -rf",
    "rm -r ",
    "rm -fr",
    "rmdir /s",
    "del /s",
    "git clean",
    "git stash",
    "git reset --hard",
    "Remove-Item -Recurse",
    "-Recurse",
]

HOME_PWD_ASSIGN = re.compile(r"(?im)^[ \t]*(?:export[ \t]+)?\$?(HOME|home|PWD)[ \t]*=")


def test_scripts_exist():
    assert BOOTSTRAP_SH.exists(), "bootstrap.sh is missing"
    assert BOOTSTRAP_PS1.exists(), "bootstrap.ps1 is missing"


SUDO_COMMAND = re.compile(r"(?m)^[ \t]*sudo\b")


def test_no_recursive_deletion_and_no_sudo():
    for path in (BOOTSTRAP_SH, BOOTSTRAP_PS1):
        assert path.exists(), f"{path.name} is missing"
        text = _text(path)
        for pat in RECURSIVE_DELETION_PATTERNS:
            assert pat not in text, f"{path.name} contains forbidden pattern: {pat!r}"
        assert SUDO_COMMAND.search(text) is None, f"{path.name} must never run sudo"


def test_no_home_pwd_assignment():
    for path in (BOOTSTRAP_SH, BOOTSTRAP_PS1):
        assert path.exists(), f"{path.name} is missing"
        for lineno, line in enumerate(_text(path).splitlines(), 1):
            assert not HOME_PWD_ASSIGN.match(line), (
                f"{path.name}:{lineno} assigns HOME/PWD: {line!r}"
            )
