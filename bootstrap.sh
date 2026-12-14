#!/bin/sh
# PEtFiSh one-command install-or-upgrade bootstrap (POSIX sh).
#
# Does exactly three things:
#   1. Ensure `uv` is available (user-level; no privilege escalation, never edits a profile).
#   2. Obtain `install.py` (local file when given, else downloaded with the
#      same ghfast.top / ghproxy.com mirror fallback the installer uses).
#   3. Delegate to `uv run --script <install.py> --global <args...>` and exit with the
#      installer's exit code.
#
# Usage:
#   sh bootstrap.sh [--pack companion] [--upgrade] [--branch REF] [--repo o/r] ...
#   sh bootstrap.sh --install-script /path/to/install.py --help
#
# The install.py source can also be supplied via PETFiSH_INSTALL_PY.
#
# By default install.py is fetched from the `master` branch (the project's
# documented entry point); install.py itself resolves packs to the latest
# release. `--branch REF` fetches install.py from REF and forwards
# `--branch REF` to the installer so pack contents come from the same ref.
# Mirrors are only a fallback when the ref URL is unreachable.

set -u

CANONICAL_INSTALL_PY="https://raw.githubusercontent.com/kylecui/petfish.ai/master/install.py"
UV_INSTALL_SH="https://astral.sh/uv/install.sh"

# Validate a --branch ref: must start with a letter/digit, then only
# [A-Za-z0-9._/-]; no '..', no edge slash. The class also rejects control
# characters (newline, carriage return), which are not in the allowed set.
validate_branch_ref() {
  _ref=$1
  [ -n "$_ref" ] || return 1
  case "$_ref" in
    [!A-Za-z0-9]*) return 1 ;;
    *[!A-Za-z0-9._/-]*) return 1 ;;
    *..*) return 1 ;;
    /*|*/) return 1 ;;
  esac
  return 0
}

# Create a unique temp file underneath the session temp dir ($TMPDIR or /tmp).
make_tmp_file() {
  _prefix=$1
  _base=${TMPDIR:-/tmp}
  _base=${_base%/}
  mktemp "$_base/petfish-$_prefix.XXXXXX"
}

# Create a unique temp DIRECTORY underneath the session temp dir ($TMPDIR or /tmp).
# Uses the same trailing-"/" stripping as make_tmp_file() and the portable
# `mktemp -d <template>` form accepted by both macOS BSD mktemp and GNU mktemp.
make_tmp_dir() {
  _prefix=$1
  _base=${TMPDIR:-/tmp}
  _base=${_base%/}
  mktemp -d "$_base/petfish-$_prefix.XXXXXX"
}

# Download URL -> DEST using curl (preferred) or wget. Non-zero on failure.
fetch_url() {
  _url=$1
  _dest=$2
  if command -v curl >/dev/null 2>&1; then
    curl -fsSL "$_url" -o "$_dest" 2>/dev/null
    return $?
  fi
  if command -v wget >/dev/null 2>&1; then
    wget -q -O "$_dest" "$_url" 2>/dev/null
    return $?
  fi
  return 127
}

# Require a non-empty file that starts with "# /// script" or defines main().
validate_install_py() {
  _candidate=$1
  [ -f "$_candidate" ] && [ -s "$_candidate" ] || return 1
  _first=$(head -n 1 "$_candidate" 2>/dev/null | tr -d '\r')
  case "$_first" in
    "# /// script"*) return 0 ;;
  esac
  grep -q "def main(" "$_candidate" 2>/dev/null && return 0
  return 1
}

# ---------------------------------------------------------------------------
# 0. Split our own flag (--install-script) from the installer passthrough args.
# ---------------------------------------------------------------------------
saw_pack=0
saw_help=0
saw_upgrade=0
saw_uninstall=0
saw_list=0
branch_ref=""
_pending_branch=0
install_script_arg="${PETFiSH_INSTALL_PY:-}"
_inline_install_seen=0
# Installer temp state, initialized before the exit trap so cleanup() is safe
# under `set -u` on every exit path (arg errors, download/validation failures,
# signal-driven exits) even before the real temp files exist.
passthrough_file=""
install_py_path=""
install_py_dir=""
install_py_is_temp=0

passthrough_file=$(make_tmp_file args) || { echo "ERROR: cannot create temp file" >&2; exit 1; }
: > "$passthrough_file"
# Idempotent cleanup of every temp artifact on ANY exit (normal, error, signal).
# rm -f unlinks files; rmdir removes the installer's 0700 dir only when empty.
# NEVER remove the directory recursively.
cleanup() {
  if [ -n "${passthrough_file:-}" ]; then
    rm -f "${passthrough_file:-}"
  fi
  if [ -n "${uv_installer_file:-}" ]; then
    rm -f "${uv_installer_file:-}"
  fi
  if [ "${install_py_is_temp:-0}" -eq 1 ] && [ -n "${install_py_path:-}" ]; then
    rm -f "${install_py_path:-}"
  fi
  if [ -n "${install_py_dir:-}" ]; then
    rmdir "${install_py_dir:-}" 2>/dev/null || true
  fi
}
trap cleanup 0
_pending_install=0
for _a in "$@"; do
  if [ "$_pending_install" = 1 ]; then
    case "$_a" in
      -*) echo "ERROR: --install-script requires a value (got option '$_a')" >&2; exit 2 ;;
    esac
    install_script_arg="$_a"
    _inline_install_seen=1
    _pending_install=0
    continue
  fi
  if [ "$_pending_branch" = 1 ]; then
    case "$_a" in
      -*) echo "ERROR: --branch requires a value (got option '$_a')" >&2; exit 2 ;;
    esac
    branch_ref="$_a"
    _pending_branch=0
    if ! validate_branch_ref "$branch_ref"; then
      echo "ERROR: invalid --branch ref '$branch_ref'" >&2
      exit 2
    fi
    printf '%s\n' "$_a" >> "$passthrough_file"
    continue
  fi
  case "$_a" in
    --install-script) _pending_install=1; continue ;;
    --install-script=*) install_script_arg=${_a#--install-script=}; _inline_install_seen=1; continue ;;
    --branch) _pending_branch=1 ;;
    --branch=*)
      branch_ref=${_a#--branch=}
      if ! validate_branch_ref "$branch_ref"; then
        echo "ERROR: invalid --branch ref '$branch_ref'" >&2
        exit 2
      fi
      ;;
    --pack|--pack=*|-p|-p=*) saw_pack=1 ;;
    --upgrade) saw_upgrade=1 ;;
    --uninstall) saw_uninstall=1 ;;
    --list|-l) saw_list=1 ;;
    --help|-h) saw_help=1 ;;
  esac
  printf '%s\n' "$_a" >> "$passthrough_file"
done
if [ "$_pending_install" = 1 ]; then
  echo "ERROR: --install-script requires a value" >&2
  exit 2
fi
if [ "$_pending_branch" = 1 ]; then
  echo "ERROR: --branch requires a value" >&2
  exit 2
fi
if [ "$_inline_install_seen" = 1 ] && [ -z "$install_script_arg" ]; then
  echo "ERROR: --install-script requires a non-empty value" >&2
  exit 2
fi
set --
while IFS= read -r _line; do
  set -- "$@" "$_line"
done < "$passthrough_file"

# The installer source follows --branch when given, else stays on master.
install_py_url="$CANONICAL_INSTALL_PY"
if [ -n "$branch_ref" ]; then
  install_py_url="https://raw.githubusercontent.com/kylecui/petfish.ai/$branch_ref/install.py"
fi

# ---------------------------------------------------------------------------
# 1. Ensure uv (PATH -> ~/.local/bin -> official installer, no profile edits).
# ---------------------------------------------------------------------------
uv_path=$(command -v uv 2>/dev/null || true)
uv_origin=""
if [ -n "$uv_path" ]; then
  uv_origin="$uv_path"
else
  user_home_dir="${HOME:-}"
  if [ -n "$user_home_dir" ] && [ -x "$user_home_dir/.local/bin/uv" ]; then
    uv_path="$user_home_dir/.local/bin/uv"
    PATH="$user_home_dir/.local/bin:$PATH"
    export PATH
    uv_origin="$uv_path"
  else
    uv_installer_file=$(make_tmp_file uv-install) || { echo "ERROR: cannot create temp file" >&2; exit 1; }
    if ! fetch_url "$UV_INSTALL_SH" "$uv_installer_file"; then
      echo "ERROR: failed to download uv installer ($UV_INSTALL_SH)" >&2
      rm -f "$uv_installer_file"
      exit 1
    fi
    if [ ! -s "$uv_installer_file" ] || ! grep -q "astral-sh/uv" "$uv_installer_file"; then
      echo "ERROR: downloaded uv installer failed validation" >&2
      rm -f "$uv_installer_file"
      exit 1
    fi
    UV_NO_MODIFY_PATH=1 sh "$uv_installer_file"
    _uv_rc=$?
    rm -f "$uv_installer_file"
    if [ "$_uv_rc" -ne 0 ]; then
      echo "ERROR: uv installer exited with $_uv_rc" >&2
      exit 1
    fi
    uv_path=$(command -v uv 2>/dev/null || true)
    if [ -z "$uv_path" ]; then
      user_home_dir="${HOME:-}"
      if [ -n "$user_home_dir" ] && [ -x "$user_home_dir/.local/bin/uv" ]; then
        uv_path="$user_home_dir/.local/bin/uv"
      elif [ -n "${UV_INSTALL_DIR:-}" ] && [ -x "${UV_INSTALL_DIR}/uv" ]; then
        uv_path="${UV_INSTALL_DIR}/uv"
      elif [ -n "${UV_UNMANAGED_INSTALL:-}" ] && [ -x "${UV_UNMANAGED_INSTALL}/uv" ]; then
        uv_path="${UV_UNMANAGED_INSTALL}/uv"
      fi
    fi
    if [ -z "$uv_path" ]; then
      echo "ERROR: uv not found after install. Expected at ${HOME:-~}/.local/bin/uv" >&2
      exit 1
    fi
    uv_dir=$(dirname "$uv_path")
    PATH="$uv_dir:$PATH"
    export PATH
    uv_origin="$uv_path (installed)"
  fi
fi

# ---------------------------------------------------------------------------
# 2. Obtain install.py (local, else canonical URL + mirrors; then validate).
# ---------------------------------------------------------------------------
install_py_path=""
install_py_dir=""
install_py_is_temp=0
install_py_source=""
install_py_mirror_host=""
if [ -n "$install_script_arg" ]; then
  install_py_path="$install_script_arg"
  install_py_source="local:$install_py_path"
else
  install_py_dir=$(make_tmp_dir install) || { echo "ERROR: cannot create temp dir" >&2; exit 1; }
  install_py_path="$install_py_dir/install.py"
  install_py_is_temp=1
  _got=0
  for _u in "$install_py_url" \
            "https://ghfast.top/$install_py_url" \
            "https://mirror.ghproxy.com/$install_py_url"; do
    if fetch_url "$_u" "$install_py_path"; then
      install_py_source="$_u"
      if [ "$_u" != "$install_py_url" ]; then
        _rest_url=${_u#https://}
        install_py_mirror_host=${_rest_url%%/*}
      fi
      _got=1
      break
    fi
  done
  if [ "$_got" -ne 1 ]; then
    echo "ERROR: failed to download install.py from the canonical URL and mirrors" >&2
    cleanup
    exit 1
  fi
fi

if ! validate_install_py "$install_py_path"; then
  echo "ERROR: install.py validation failed (empty, or missing '# /// script' / 'def main(')" >&2
  cleanup
  exit 1
fi

# ---------------------------------------------------------------------------
# 3. Delegate: uv run <install.py> --global <args...> [--pack companion]
# ---------------------------------------------------------------------------
if [ -n "$install_py_mirror_host" ]; then
  echo "WARNING: install.py was fetched through the mirror $install_py_mirror_host; its content was not verified against a signature"
fi

set -- --global "$@"
if [ "$saw_pack" = 0 ] && [ "$saw_help" = 0 ] \
   && [ "$saw_upgrade" = 0 ] && [ "$saw_uninstall" = 0 ] && [ "$saw_list" = 0 ]; then
  set -- "$@" --pack companion
fi

"$uv_path" run --script "$install_py_path" "$@"
_rc=$?

echo "uv: $uv_origin"
echo "install.py: $install_py_source"
echo "exit code: $_rc"

cleanup

exit "$_rc"
