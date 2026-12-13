"""Unit tests for SwaraMP3 Chrome Native Messaging host."""

from __future__ import annotations

import io
import json
import struct
import sys
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

NATIVE_HOST_DIR = Path(__file__).resolve().parent.parent
if str(NATIVE_HOST_DIR) not in sys.path:
    sys.path.insert(0, str(NATIVE_HOST_DIR))

import native_host  # noqa: E402


def test_encode_decode_round_trip_ascii_and_telugu() -> None:
    payload = {"action": "status", "text": "నమస్కారం SwaraMP3"}
    packet = native_host.encode_message(payload)

    (length,) = struct.unpack("<I", packet[:4])
    raw_body = packet[4:]
    assert length == len(raw_body)
    assert length > len(json.dumps(payload, ensure_ascii=True).encode("ascii")) or "నమస్కారం" in raw_body.decode("utf-8")

    decoded = native_host.decode_message(packet)
    assert decoded == payload


def test_decode_message_errors() -> None:
    with pytest.raises(ValueError, match="header"):
        native_host.decode_message(b"\x01\x00")

    with pytest.raises(ValueError, match="Empty"):
        native_host.decode_message(struct.pack("<I", 0))

    with pytest.raises(ValueError, match="Truncated native message body"):
        native_host.decode_message(struct.pack("<I", 10) + b"{}")

    bad_json = b"not-json"
    with pytest.raises(ValueError, match="Invalid UTF-8 JSON"):
        native_host.decode_message(struct.pack("<I", len(bad_json)) + bad_json)

    list_json = b"[1, 2, 3]"
    with pytest.raises(ValueError, match="must be an object"):
        native_host.decode_message(struct.pack("<I", len(list_json)) + list_json)


def test_read_write_message_stream_and_eof() -> None:
    buf = io.BytesIO()
    msg1 = {"action": "status"}
    msg2 = {"action": "unknown_test", "note": "తెలుగు"}

    native_host.write_message(buf, msg1)
    native_host.write_message(buf, msg2)

    buf.seek(0)
    assert native_host.read_message(buf) == msg1
    assert native_host.read_message(buf) == msg2
    assert native_host.read_message(buf) is None


def test_read_message_truncated_header_raises() -> None:
    buf = io.BytesIO(b"\x04\x00")
    with pytest.raises(ValueError, match="header"):
        native_host.read_message(buf)


def test_handle_message_unknown_and_invalid_actions() -> None:
    resp = native_host.handle_message({"action": "bogus_action"})
    assert resp["ok"] is False
    assert "Unknown action" in resp["error"]
    assert "bogus_action" in resp["error"]

    missing = native_host.handle_message({})
    assert missing["ok"] is False
    assert "action" in missing["error"]

    bad_type = native_host.handle_message("not-a-dict")  # type: ignore[arg-type]
    assert bad_type["ok"] is False


def test_run_stdio_loop_unknown_action_without_live_server() -> None:
    in_stream = io.BytesIO(
        native_host.encode_message({"action": "nonexistent"})
        + native_host.encode_message({"action": "also_bad"})
    )
    out_stream = io.BytesIO()

    exit_code = native_host.run_stdio_loop(in_stream=in_stream, out_stream=out_stream)
    assert exit_code == 0

    out_stream.seek(0)
    r1 = native_host.read_message(out_stream)
    r2 = native_host.read_message(out_stream)
    assert r1 == {"ok": False, "error": "Unknown action: nonexistent"}
    assert r2 == {"ok": False, "error": "Unknown action: also_bad"}
    assert native_host.read_message(out_stream) is None


def test_status_action_mocked() -> None:
    with patch.object(native_host, "check_health", return_value=False) as mock_health:
        resp = native_host.handle_message({"action": "status"})
    mock_health.assert_called_once_with(timeout=native_host.HEALTH_TIMEOUT_SEC)
    assert resp == {
        "ok": True,
        "running": False,
        "url": "http://127.0.0.1:18765",
    }


def test_ensure_server_launches_and_writes_pid_mocked(tmp_path: Path) -> None:
    pid_file = tmp_path / ".bridge.pid"
    fake_proc = MagicMock()
    fake_proc.pid = 43210
    fake_proc.poll.return_value = None

    with (
        patch.object(native_host, "PID_FILE", pid_file),
        patch.object(native_host, "check_health", side_effect=[False, True]),
        patch.object(native_host, "resolve_python_executable", return_value="C:\\Python313\\pythonw.exe"),
        patch.object(native_host.subprocess, "Popen", return_value=fake_proc) as mock_popen,
    ):
        resp = native_host.handle_message({"action": "ensure_server"})

    assert resp == {
        "ok": True,
        "running": True,
        "started": True,
        "pid": 43210,
        "url": "http://127.0.0.1:18765",
    }
    assert pid_file.read_text(encoding="utf-8").strip() == "43210"
    popen_args, popen_kwargs = mock_popen.call_args
    assert popen_args[0] == [
        "C:\\Python313\\pythonw.exe",
        "-m",
        "uvicorn",
        "server.app:app",
        "--host",
        "127.0.0.1",
        "--port",
        "18765",
        "--log-level",
        "warning",
    ]
    assert popen_kwargs["cwd"] == str(native_host.PROJECT_ROOT)


def test_stop_server_mocked(tmp_path: Path) -> None:
    pid_file = tmp_path / ".bridge.pid"
    pid_file.write_text("55555\n", encoding="utf-8")

    with (
        patch.object(native_host, "PID_FILE", pid_file),
        patch.object(native_host, "_is_pid_running", return_value=True),
        patch.object(native_host, "_terminate_pid", return_value=True) as mock_term,
        patch.object(native_host, "check_health", return_value=False),
    ):
        resp = native_host.handle_message({"action": "stop_server"})

    mock_term.assert_called_once_with(55555)
    assert not pid_file.exists()
    assert resp == {
        "ok": True,
        "running": False,
        "stopped": True,
        "pid": 55555,
        "url": "http://127.0.0.1:18765",
    }
