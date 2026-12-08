#!/usr/bin/env python3
"""Linux verification harness for petfish.ai - prove the installer/test suite on Linux.

We develop on Windows. This script runs a command - by default the same pytest suite CI
runs - inside a Linux container (pinned Python 3.12, POSIX shell, LF fixtures) so a green
result means "passed on Linux", not just "passed on the developer's box". The repo is
bind-mounted into the container at /work; nothing from the tree is baked into the image.
If the bind mount cannot be used, the tree is streamed into the container as a tar.

Usage:
    python scripts/verify_container.py [--runner auto|docker|host] [--build|--no-build]
                                       [--stream] [--] <command...>

Intended invocations (run from the repo root; PowerShell on Windows or bash on Linux):
    uv run python scripts/verify_container.py                 # default: pytest tests/ -q in Docker
    uv run python scripts/verify_container.py --runner docker # same, no silent fallback (exit 3 if no docker)
    uv run python scripts/verify_container.py --runner host   # run the same command on this host
    uv run python scripts/verify_container.py -- true         # smoke-run an arbitrary command
    uv run python scripts/verify_container.py --build --runner docker -- true

Runner policy:
  * auto   - docker iff `docker version` AND `docker compose version` both succeed;
             otherwise fall back to the host runner AND print exactly one WARN line.
             There is never a silent downgrade.
  * docker - Linux container. If docker is unavailable, print the reason and exit 3.
  * host   - run the command locally in the repo root (degraded: whatever shell/Python
             the host provides).

Build policy: --build forces `docker compose build verify`; --no-build skips it; the
default builds only when the image is absent locally.

Exit code: the wrapped command's exit code. 3 if --runner docker is requested but docker
is unavailable.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import secrets
import shlex
import shutil
import subprocess
import sys
import tarfile

ROOT = Path(__file__).resolve().parent.parent
COMPOSE_FILE = ROOT / "docker" / "verify" / "docker-compose.yml"
IMAGE = "petfish-verify:local"
MOUNT = "/work"
DEFAULT_CMD = ["python", "-m", "pytest", "tests/", "-q"]

# Directories never streamed into the container when the bind mount is unusable: the git
# store, host-only virtualenvs, installed deps, runtime state and regenerated caches.
STREAM_EXCLUDE = frozenset(
    {".git", ".venv", "node_modules", ".petfish", ".pytest_cache", "__pycache__"}
)


def _one_line(text: str) -> str:
    """Collapse a possibly multi-line error into one printable line."""
    return " ".join((text or "").split())[:200]


def _docker_reason() -> tuple[bool, str]:
    """Return (available, reason).

    available is True only when `docker version` works AND `docker compose version` works
    - i.e. the CLI works, the daemon answers, and the compose plugin is present. On
    failure, reason is a single-line explanation for the WARN/RUNNER_UNAVAILABLE message.
    """
    if shutil.which("docker") is None:
        return False, "docker CLI not found on PATH"
    try:
        ver = subprocess.run(
            ["docker", "version"],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=60,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"docker version failed: {exc}"
    if ver.returncode != 0:
        detail = _one_line(ver.stdout)
        return False, (f"docker daemon unavailable: {detail}" if detail else "docker version failed")
    try:
        comp = subprocess.run(
            ["docker", "compose", "version"],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=60,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"docker compose version failed: {exc}"
    if comp.returncode != 0:
        return False, f"docker compose plugin unavailable (exit {comp.returncode})"
    return True, "ok"


def _image_present() -> bool:
    try:
        return subprocess.run(
            ["docker", "image", "inspect", IMAGE],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30,
        ).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _compose_base() -> list[str]:
    return ["docker", "compose", "-f", str(COMPOSE_FILE)]


def _build() -> int:
    cmd = _compose_base() + ["build", "verify"]
    print(f"[verify] building image {IMAGE}: {' '.join(cmd)}", flush=True)
    return subprocess.call(cmd, cwd=str(ROOT))


def _probe_bind_mount() -> tuple[bool, str]:
    """Write a random token from inside the container to a host-visible file, verify the
    host can read it back, then delete it. A failure means the bind mount is unusable."""
    token = secrets.token_hex(8)
    probe_name = f".verify-probe-{token}"
    probe_path = ROOT / probe_name
    inner = f"printf %s {shlex.quote(token)} > {shlex.quote(probe_name)}"
    cmd = [
        "docker", "run", "--rm", "--network", "none",
        "-v", f"{ROOT.as_posix()}:{MOUNT}", "-w", MOUNT,
        IMAGE, "sh", "-c", inner,
    ]
    try:
        rc = subprocess.call(cmd, cwd=str(ROOT))
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"probe container could not start: {exc}"
    if rc != 0:
        return False, f"probe container exited {rc}"
    try:
        ok = probe_path.is_file() and probe_path.read_text(encoding="utf-8") == token
    except OSError as exc:
        return False, f"probe file unreadable: {exc}"
    finally:
        try:
            probe_path.unlink()
        except OSError:
            pass
    if not ok:
        return False, "probe file missing or content mismatch"
    return True, "ok"


def _stream_entries() -> list[Path]:
    """Repo-relative files to stream in, excluding host-only / regenerated dirs."""
    entries: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = [d for d in dirnames if d not in STREAM_EXCLUDE]
        for name in filenames:
            path = Path(dirpath) / name
            if path.is_symlink() or not path.is_file():
                continue
            entries.append(path.relative_to(ROOT))
    return sorted(entries)


def _run_streamed(command: list[str]) -> int:
    """Same image, same command, no bind mount: the tree travels over the docker API."""
    inner = "mkdir -p {m} && tar -x -C {m} && cd {m} && {cmd}".format(
        m=MOUNT, cmd=" ".join(shlex.quote(part) for part in command)
    )
    cmd = ["docker", "run", "--rm", "-i", "--network", "none", IMAGE, "sh", "-c", inner]
    entries = _stream_entries()
    print(f"[verify] streaming {len(entries)} files into the container (no bind mount)", flush=True)
    proc = subprocess.Popen(cmd, cwd=str(ROOT), stdin=subprocess.PIPE)
    assert proc.stdin is not None
    try:
        with tarfile.open(fileobj=proc.stdin, mode="w|") as tar:
            for rel in entries:
                tar.add(str(ROOT / rel), arcname=rel.as_posix(), recursive=False)
        proc.stdin.close()
    except (BrokenPipeError, OSError) as exc:
        print(f"[verify] failed to stream the tree: {exc}", file=sys.stderr, flush=True)
        try:
            proc.wait(timeout=30)
        except subprocess.TimeoutExpired:
            proc.kill()
        return 3
    return proc.wait()


def _run_compose(command: list[str]) -> int:
    cmd = _compose_base() + ["run", "--rm", "-T", "verify", *command]
    print(f"[verify] {' '.join(cmd)}", flush=True)
    # subprocess.call inherits stdout/stderr: the child streams straight through, uncaptured.
    return subprocess.call(cmd, cwd=str(ROOT))


def _run_host(command: list[str]) -> int:
    print(f"[verify] runner=host cwd={ROOT}: {' '.join(command)}", flush=True)
    return subprocess.call(command, cwd=str(ROOT))


def _verdict(rc: int, runner: str, command: list[str]) -> None:
    status = "PASS" if rc == 0 else "FAIL"
    print(f"VERDICT: {status} runner={runner} image={IMAGE} cmd={' '.join(command)}", flush=True)


def _run_docker(command: list[str], build: bool | None, stream: bool) -> int:
    if build is None:
        build = not _image_present()
    if build:
        rc = _build()
        if rc != 0:
            print(f"ERROR: image build failed (exit {rc}); command not run",
                  file=sys.stderr, flush=True)
            return rc if rc != 0 else 1

    if not stream:
        ok, reason = _probe_bind_mount()
        if not ok:
            print(
                f"WARN: bind mount unusable ({_one_line(reason)}); streaming tree into container",
                file=sys.stderr, flush=True,
            )
            stream = True

    if stream:
        rc = _run_streamed(command)
        runner = "docker-stream"
    else:
        rc = _run_compose(command)
        runner = "docker"
    _verdict(rc, runner, command)
    return rc


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(
        description="Run a command on Linux (Docker) or directly on the host, with an explicit runner.",
    )
    ap.add_argument(
        "--runner", choices=["auto", "docker", "host"], default="auto",
        help="auto=docker iff usable else host (prints WARN); docker=exit 3 if unavailable; host=local",
    )
    ap.add_argument("--build", dest="build", action="store_true", default=None,
                    help="force `docker compose build` before running")
    ap.add_argument("--no-build", dest="build", action="store_false",
                    help="skip the build step")
    ap.add_argument("--stream", action="store_true",
                    help="force tar-stream mode (do not rely on a bind mount)")
    ap.add_argument("command", nargs=argparse.REMAINDER,
                    help="command to run; default: python -m pytest tests/ -q")
    ns = ap.parse_args(argv)

    command = list(ns.command)
    if command and command[0] == "--":
        command = command[1:]
    if not command:
        command = list(DEFAULT_CMD)

    if ns.runner == "host":
        rc = _run_host(command)
        _verdict(rc, "host", command)
        return rc

    available, reason = _docker_reason()
    if ns.runner == "docker":
        if not available:
            print(f"RUNNER_UNAVAILABLE: {reason}", file=sys.stderr, flush=True)
            return 3
        return _run_docker(command, ns.build, ns.stream)

    # auto
    if available:
        return _run_docker(command, ns.build, ns.stream)
    print(f"WARN: docker unavailable ({_one_line(reason)}); falling back to host runner",
          file=sys.stderr, flush=True)
    rc = _run_host(command)
    _verdict(rc, "host", command)
    return rc


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
