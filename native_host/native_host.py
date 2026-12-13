"""Chrome Native Messaging host and lifecycle controller for SwaraMP3 bridge."""

from __future__ import annotations

import json
import os
import shutil
import signal
import struct
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, BinaryIO

BRIDGE_HOST = "127.0.0.1"
BRIDGE_PORT = 18765
BRIDGE_URL = f"http://{BRIDGE_HOST}:{BRIDGE_PORT}"
HEALTH_URL = f"{BRIDGE_URL}/health"

HEALTH_TIMEOUT_SEC = 1.0
START_POLL_TIMEOUT_SEC = 10.0
START_POLL_INTERVAL_SEC = 0.25
MAX_INCOMING_BYTES = 1024 * 1024  # 1 MiB guard for native messaging payloads

PROJECT_ROOT = Path(__file__).resolve().parent.parent
PID_FILE = PROJECT_ROOT / "server" / ".bridge.pid"

DETACHED_PROCESS = getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
CREATE_NEW_PROCESS_GROUP = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)


def encode_message(payload: dict[str, Any]) -> bytes:
    """Serialize a dict as a Chrome Native Messaging 4-byte LE framed packet."""
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    return struct.pack("<I", len(body)) + body


def decode_message(packet: bytes) -> dict[str, Any]:
    """Decode a single complete 4-byte LE framed packet into a JSON object."""
    if len(packet) < 4:
        raise ValueError("Truncated native message header: expected 4 bytes.")
    (length,) = struct.unpack("<I", packet[:4])
    if length == 0:
        raise ValueError("Empty native message body.")
    if length > MAX_INCOMING_BYTES:
        raise ValueError(f"Native message exceeds limit ({length} > {MAX_INCOMING_BYTES} bytes).")
    body = packet[4:]
    if len(body) != length:
        raise ValueError(f"Truncated native message body: expected {length} bytes, got {len(body)}.")
    try:
        data = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Invalid UTF-8 JSON payload: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError("Native message JSON payload must be an object.")
    return data


def _read_exact(stream: BinaryIO, size: int) -> bytes:
    """Read up to `size` bytes from a binary stream until satisfied or EOF."""
    chunks: list[bytes] = []
    remaining = size
    while remaining > 0:
        chunk = stream.read(remaining)
        if not chunk:
            break
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def read_message(stream: BinaryIO) -> dict[str, Any] | None:
    """Read one framed message from `stream`; return None on clean EOF."""
    header = _read_exact(stream, 4)
    if not header:
        return None
    if len(header) < 4:
        raise ValueError("Truncated native message header: expected 4 bytes.")
    (length,) = struct.unpack("<I", header)
    if length == 0:
        raise ValueError("Empty native message body.")
    if length > MAX_INCOMING_BYTES:
        raise ValueError(f"Native message exceeds limit ({length} > {MAX_INCOMING_BYTES} bytes).")
    body = _read_exact(stream, length)
    if len(body) != length:
        raise ValueError(f"Truncated native message body: expected {length} bytes, got {len(body)}.")
    try:
        data = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Invalid UTF-8 JSON payload: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError("Native message JSON payload must be an object.")
    return data


def write_message(stream: BinaryIO, payload: dict[str, Any]) -> None:
    """Write one framed JSON response to `stream` and flush immediately."""
    stream.write(encode_message(payload))
    stream.flush()


def check_health(timeout: float = HEALTH_TIMEOUT_SEC) -> bool:
    """Return True if GET http://127.0.0.1:18765/health returns SwaraMP3 2xx JSON."""
    req = urllib.request.Request(HEALTH_URL, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if not (200 <= getattr(resp, "status", 200) < 300):
                return False
            data = json.loads(resp.read().decode("utf-8"))
            return isinstance(data, dict) and data.get("service") == "swaramp3-bridge" and data.get("status") == "ok"
    except (urllib.error.URLError, TimeoutError, OSError, ValueError, UnicodeDecodeError):
        return False


def resolve_python_executable() -> str:
    """Locate pythonw.exe (preferring project .venv), falling back to sys.executable."""
    candidates = [
        PROJECT_ROOT / ".venv" / "Scripts" / "pythonw.exe",
        Path(sys.executable).with_name("pythonw.exe"),
    ]
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    which_pythonw = shutil.which("pythonw")
    if which_pythonw:
        return which_pythonw
    return sys.executable


def read_pid_file(pid_file: Path | None = None) -> int | None:
    """Read integer PID from `pid_file` (or default PID_FILE), or return None if absent/invalid."""
    target = PID_FILE if pid_file is None else pid_file
    try:
        raw = target.read_text(encoding="utf-8").strip()
        if not raw:
            return None
        pid = int(raw)
        return pid if pid > 0 else None
    except (OSError, ValueError):
        return None


def write_pid_file(pid: int, pid_file: Path | None = None) -> None:
    """Persist server PID to `pid_file` (or default PID_FILE)."""
    target = PID_FILE if pid_file is None else pid_file
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(f"{pid}\n", encoding="utf-8")


def remove_pid_file(pid_file: Path | None = None) -> None:
    """Remove `pid_file` (or default PID_FILE) if it exists."""
    target = PID_FILE if pid_file is None else pid_file
    try:
        target.unlink()
    except FileNotFoundError:
        pass


def _is_pid_running(pid: int) -> bool:
    """Check whether a process with `pid` currently exists."""
    if pid <= 0:
        return False
    if os.name == "nt":
        result = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}", "/NH"],
            capture_output=True,
            text=True,
            creationflags=CREATE_NO_WINDOW,
            check=False,
        )
        return str(pid) in result.stdout
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _terminate_pid(pid: int) -> bool:
    """Attempt to stop process `pid` cleanly, returning True if terminated."""
    if os.name == "nt":
        subprocess.run(
            ["taskkill", "/PID", str(pid), "/T", "/F"],
            capture_output=True,
            text=True,
            creationflags=CREATE_NO_WINDOW,
            check=False,
        )
        return not _is_pid_running(pid)
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        return not _is_pid_running(pid)
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline:
        if not _is_pid_running(pid):
            return True
        time.sleep(0.1)
    try:
        os.kill(pid, signal.SIGKILL)
    except OSError:
        pass
    return not _is_pid_running(pid)


def handle_status() -> dict[str, Any]:
    """Handle the 'status' action."""
    running = check_health(timeout=HEALTH_TIMEOUT_SEC)
    return {
        "ok": True,
        "running": running,
        "url": BRIDGE_URL,
    }


def handle_ensure_server() -> dict[str, Any]:
    """Ensure the local FastAPI/Uvicorn bridge server is running and healthy."""
    if check_health(timeout=HEALTH_TIMEOUT_SEC):
        return {
            "ok": True,
            "running": True,
            "started": False,
            "pid": read_pid_file(),
            "url": BRIDGE_URL,
        }

    python_exe = resolve_python_executable()
    cmd = [
        python_exe,
        "-m",
        "uvicorn",
        "server.app:app",
        "--host",
        BRIDGE_HOST,
        "--port",
        str(BRIDGE_PORT),
        "--log-level",
        "warning",
    ]

    popen_kwargs: dict[str, Any] = {
        "cwd": str(PROJECT_ROOT),
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
        "close_fds": True,
    }
    if os.name == "nt":
        popen_kwargs["creationflags"] = (
            DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW
        )
    else:
        popen_kwargs["start_new_session"] = True

    try:
        proc = subprocess.Popen(cmd, **popen_kwargs)
    except OSError as exc:
        return {
            "ok": False,
            "running": False,
            "started": False,
            "pid": None,
            "url": BRIDGE_URL,
            "error": f"Failed to launch bridge server: {exc}",
        }

    write_pid_file(proc.pid)

    deadline = time.monotonic() + START_POLL_TIMEOUT_SEC
    while time.monotonic() < deadline:
        if check_health(timeout=HEALTH_TIMEOUT_SEC):
            return {
                "ok": True,
                "running": True,
                "started": True,
                "pid": proc.pid,
                "url": BRIDGE_URL,
            }
        if proc.poll() is not None:
            remove_pid_file()
            return {
                "ok": False,
                "running": False,
                "started": False,
                "pid": proc.pid,
                "url": BRIDGE_URL,
                "error": f"Bridge server exited prematurely with code {proc.returncode}.",
            }
        time.sleep(START_POLL_INTERVAL_SEC)

    return {
        "ok": False,
        "running": False,
        "started": False,
        "pid": proc.pid,
        "url": BRIDGE_URL,
        "error": f"Bridge server did not pass /health within {START_POLL_TIMEOUT_SEC:.0f}s.",
    }


def handle_stop_server() -> dict[str, Any]:
    """Stop the bridge server process tracked in server/.bridge.pid."""
    pid = read_pid_file()
    stopped = False
    if pid is not None:
        if _is_pid_running(pid):
            stopped = _terminate_pid(pid)
        remove_pid_file()

    running = check_health(timeout=HEALTH_TIMEOUT_SEC)
    if running and not stopped:
        return {
            "ok": False,
            "running": True,
            "stopped": False,
            "pid": pid,
            "url": BRIDGE_URL,
            "error": "Bridge server is still reachable on /health without a stoppable tracked PID.",
        }

    return {
        "ok": True,
        "running": running,
        "stopped": stopped,
        "pid": pid,
        "url": BRIDGE_URL,
    }


def handle_message(message: dict[str, Any]) -> dict[str, Any]:
    """Dispatch a decoded native messaging request to its action handler."""
    if not isinstance(message, dict):
        return {"ok": False, "error": "Request payload must be a JSON object."}

    action = message.get("action")
    if not isinstance(action, str) or not action.strip():
        return {"ok": False, "error": "Missing or invalid 'action' field."}

    if action == "status":
        return handle_status()
    if action == "ensure_server":
        return handle_ensure_server()
    if action == "stop_server":
        return handle_stop_server()

    return {"ok": False, "error": f"Unknown action: {action}"}


def run_stdio_loop(
    in_stream: BinaryIO | None = None,
    out_stream: BinaryIO | None = None,
) -> int:
    """Process Native Messaging requests from stdin until EOF."""
    stdin_buf = in_stream if in_stream is not None else sys.stdin.buffer
    stdout_buf = out_stream if out_stream is not None else sys.stdout.buffer

    while True:
        try:
            message = read_message(stdin_buf)
        except ValueError as exc:
            write_message(stdout_buf, {"ok": False, "error": str(exc)})
            return 1

        if message is None:
            return 0

        try:
            response = handle_message(message)
        except Exception as exc:  # pragma: no cover - defensive guard for host stability
            response = {"ok": False, "error": f"Unhandled native host error: {exc}"}

        write_message(stdout_buf, response)


def main(argv: list[str] | None = None) -> int:
    """Entry point supporting Chrome stdio mode and `--cli <action>` helper mode."""
    args = sys.argv[1:] if argv is None else argv
    if len(args) >= 2 and args[0] == "--cli":
        result = handle_message({"action": args[1]})
        print(json.dumps(result, ensure_ascii=False))
        return 0 if result.get("ok") else 1
    return run_stdio_loop()


if __name__ == "__main__":
    raise SystemExit(main())
