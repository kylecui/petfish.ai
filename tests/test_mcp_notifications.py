"""MCP stdio notification-safety tests (Wave 0.2).

Every Petfish MCP server used to be able to answer a JSON-RPC notification
(a message with no ``id``, or a ``notifications/*`` method) with a response.
OpenCode v2 reads stdout as a strict JSON-RPC stream, so any such write is a
transport error. The fix: before method dispatch, if the message has no ``id``
or the method starts with ``notifications/``, return ``None`` and write nothing.

This test drives each server over a *real stdio subprocess* through the MCP
handshake:

    initialize -> notifications/initialized -> tools/list
              -> notifications/cancelled -> ping

For both JSONL and Content-Length framing (every server auto-detects and
supports both), it asserts:

  * zero stdout bytes are emitted after each notification, and
  * every request gets exactly one response with the matching ``id``.

A stray notification response is caught twice: the byte-count assertion right
after the notification, and the ``ping`` response (which would otherwise be
preceded by a response carrying a ``None`` id).

Run: ``uv run --with pytest python -m pytest tests/test_mcp_notifications.py -v``
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

REPO = Path(__file__).resolve().parents[1]

SERVERS: List[Dict[str, str]] = [
    {
        "name": "skill-vault",
        "path": "packs/core/petfish-companion-skill/.opencode/mcp/skill-vault/server.py",
        "server_info": "skill-vault",
    },
    {
        "name": "skill-registry (pack)",
        "path": "packs/core/petfish-companion-skill/.opencode/mcp/skill-registry/server.py",
        "server_info": "skill-registry",
    },
    {
        "name": "skill-registry (root)",
        "path": ".opencode/mcp/skill-registry/server.py",
        "server_info": "skill-registry",
    },
    {
        "name": "usage-cost (pack)",
        "path": "packs/core/petfish-companion-skill/.opencode/mcp/usage-cost/server.py",
        "server_info": "usage-cost",
    },
    {
        "name": "usage-cost (root)",
        "path": ".opencode/mcp/usage-cost/server.py",
        "server_info": "usage-cost",
    },
    {
        "name": "context-state",
        "path": "packs/core/fish-trail/.opencode/skills/fish-trail/mcp/context-state/server.py",
        "server_info": "fish-trail",
    },
]

FRAMINGS = ("jsonl", "clength")

# How long to watch stdout for stray bytes after a notification before sending
# the next request. Local Python servers answer in well under a millisecond, so
# this is generous.
QUIET_WINDOW_S = 0.35
READ_TIMEOUT_S = 15.0


def _encode(message: Dict[str, Any], framing: str) -> bytes:
    body = json.dumps(message).encode("utf-8")
    if framing == "jsonl":
        return body + b"\n"
    return b"Content-Length: " + str(len(body)).encode("ascii") + b"\r\n\r\n" + body


class StdioHarness:
    """A subprocess plus a consumer thread that keeps parsing framed stdout."""

    def __init__(self, server_path: Path, framing: str, cwd: str) -> None:
        self.framing = framing
        self._buffer = bytearray()
        self._eof = False
        self._cond = threading.Condition()
        self._stderr = bytearray()

        env = os.environ.copy()
        env.setdefault("PYTHONIOENCODING", "utf-8")
        env.setdefault("PYTHONUNBUFFERED", "1")

        self.proc = subprocess.Popen(
            [sys.executable, str(server_path)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            cwd=cwd,
            env=env,
        )
        assert self.proc.stdin is not None
        assert self.proc.stdout is not None
        assert self.proc.stderr is not None

        self._reader = threading.Thread(target=self._read_stdout, daemon=True)
        self._reader.start()
        self._stderr_reader = threading.Thread(target=self._read_stderr, daemon=True)
        self._stderr_reader.start()

    # -- background readers ------------------------------------------------

    def _read_stdout(self) -> None:
        fd = self.proc.stdout.fileno()
        while True:
            try:
                chunk = os.read(fd, 65536)
            except OSError:
                break
            if not chunk:
                break
            with self._cond:
                self._buffer.extend(chunk)
                self._cond.notify_all()
        with self._cond:
            self._eof = True
            self._cond.notify_all()

    def _read_stderr(self) -> None:
        fd = self.proc.stderr.fileno()
        while True:
            try:
                chunk = os.read(fd, 65536)
            except OSError:
                break
            if not chunk:
                break
            self._stderr.extend(chunk)

    # -- framing-aware reads ----------------------------------------------

    def read_message(self, timeout: float = READ_TIMEOUT_S) -> Dict[str, Any]:
        deadline = time.monotonic() + timeout
        with self._cond:
            while True:
                message = self._try_parse()
                if message is not None:
                    return message
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise AssertionError(
                        "timed out waiting for an MCP response; "
                        f"stdout buffer={bytes(self._buffer)!r} "
                        f"stderr={bytes(self._stderr)!r}"
                    )
                self._cond.wait(min(remaining, 0.05))

    def _try_parse(self) -> Optional[Dict[str, Any]]:
        if self.framing == "jsonl":
            newline = self._buffer.find(b"\n")
            if newline == -1:
                return None
            line = bytes(self._buffer[:newline])
            del self._buffer[: newline + 1]
            return json.loads(line.decode("utf-8"))

        header_end = self._buffer.find(b"\r\n\r\n")
        if header_end == -1:
            return None
        header = bytes(self._buffer[:header_end]).decode("ascii", errors="replace")
        length = 0
        for raw in header.split("\r\n"):
            if ":" in raw:
                key, _, value = raw.partition(":")
                if key.strip().lower() == "content-length":
                    length = int(value.strip())
                    break
        body_start = header_end + 4
        if len(self._buffer) < body_start + length:
            return None
        body = bytes(self._buffer[body_start : body_start + length])
        del self._buffer[: body_start + length]
        return json.loads(body.decode("utf-8"))

    # -- assertions --------------------------------------------------------

    def buffered_stdout_len(self) -> int:
        with self._cond:
            return len(self._buffer)

    def assert_no_stdout(self, duration: float = QUIET_WINDOW_S) -> int:
        """Watch stdout for ``duration`` and assert no bytes arrived."""
        before = self.buffered_stdout_len()
        deadline = time.monotonic() + duration
        with self._cond:
            while time.monotonic() < deadline:
                if len(self._buffer) != before:
                    break
                self._cond.wait(0.02)
            after = len(self._buffer)
        assert after == before, (
            f"server wrote {after - before} unexpected stdout byte(s) after a "
            f"notification: {bytes(self._buffer[before:after])!r}"
        )
        return before

    # -- requests ----------------------------------------------------------

    def send(self, message: Dict[str, Any]) -> None:
        assert self.proc.stdin is not None
        self.proc.stdin.write(_encode(message, self.framing))
        self.proc.stdin.flush()

    def request(self, message: Dict[str, Any]) -> Dict[str, Any]:
        self.send(message)
        return self.read_message()

    def close(self) -> int:
        if self.proc.stdin is not None and not self.proc.stdin.closed:
            self.proc.stdin.close()
        try:
            return self.proc.wait(timeout=READ_TIMEOUT_S)
        finally:
            if self.proc.poll() is None:
                self.proc.kill()
                self.proc.wait(timeout=READ_TIMEOUT_S)

    def stderr_text(self) -> str:
        return bytes(self._stderr).decode("utf-8", errors="replace")


def _assert_response(response: Dict[str, Any], request_id: int, framing: str) -> None:
    assert response.get("jsonrpc") == "2.0", f"[{framing}] missing jsonrpc 2.0: {response!r}"
    assert response.get("id") == request_id, (
        f"[{framing}] response id {response.get('id')!r} != request id {request_id!r}: {response!r}"
    )
    assert "result" in response or "error" in response, (
        f"[{framing}] response has neither result nor error: {response!r}"
    )


def _drive_server(
    server_name: str,
    server_path: Path,
    expected_server_info: str,
    framing: str,
) -> None:
    cwd = tempfile.mkdtemp(prefix="mcp-notify-")
    harness = StdioHarness(server_path, framing, cwd)
    try:
        # 1. initialize (request, must answer with id=1)
        init = harness.request(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {},
                    "clientInfo": {"name": "notification-test", "version": "0"},
                },
            }
        )
        _assert_response(init, 1, framing)
        assert init["result"]["serverInfo"]["name"] == expected_server_info, (
            f"{server_name}: serverInfo.name {init['result']['serverInfo']['name']!r} "
            f"!= {expected_server_info!r}"
        )

        # 2. notifications/initialized (notification, must emit nothing)
        harness.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        harness.assert_no_stdout()

        # 3. tools/list (request, must answer with id=2)
        listed = harness.request({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        _assert_response(listed, 2, framing)
        tools = listed["result"].get("tools")
        assert isinstance(tools, list) and tools, f"{server_name}: tools/list returned no tools"

        # 4. notifications/cancelled (notification, must emit nothing)
        harness.send(
            {
                "jsonrpc": "2.0",
                "method": "notifications/cancelled",
                "params": {"requestId": 99, "reason": "test"},
            }
        )
        harness.assert_no_stdout()

        # 5. ping (request, must answer with id=3). If the server had written a
        #    response to a notification, that stray message would be parsed here
        #    first and this assertion would see a mismatched/None id.
        pong = harness.request({"jsonrpc": "2.0", "id": 3, "method": "ping", "params": {}})
        _assert_response(pong, 3, framing)

        # A notification never keeps the loop alive; EOF must shut down cleanly.
        exit_code = harness.close()
        assert exit_code == 0, (
            f"{server_name} [{framing}]: exit code {exit_code}; stderr={harness.stderr_text()!r}"
        )
    finally:
        harness.close()


def test_notifications_emit_nothing():
    """Drive all four servers (and the two root MCP copies) over both framings."""
    import pytest

    cases = [
        (server["name"], server["path"], server["server_info"], framing)
        for server in SERVERS
        for framing in FRAMINGS
    ]

    failures: List[str] = []
    for server_name, rel_path, server_info, framing in cases:
        server_path = REPO / rel_path
        if not server_path.is_file():
            failures.append(f"{server_name} [{framing}]: missing server at {server_path}")
            continue
        try:
            _drive_server(server_name, server_path, server_info, framing)
        except AssertionError as exc:
            failures.append(f"{server_name} [{framing}]: {exc}")

    if failures:
        pytest.fail("\n".join(failures), pytrace=False)


if __name__ == "__main__":
    raise SystemExit(__import__("pytest").main([__file__, "-v"]))
