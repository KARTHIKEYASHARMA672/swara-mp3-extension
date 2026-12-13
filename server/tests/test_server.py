"""Unit and live integration tests for the SwaraMP3 local TTS server."""

from __future__ import annotations

import re
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

EXTENSION_ROOT = Path(__file__).resolve().parents[2]
if str(EXTENSION_ROOT) not in sys.path:
    sys.path.insert(0, str(EXTENSION_ROOT))

from server.app import app  # noqa: E402
from server.text_chunker import chunk_text, clean_transcript, detect_script  # noqa: E402
from server.tts_engine import format_rate, probe_audio  # noqa: E402
from server.voices import VOICES  # noqa: E402


def _poll_job_until_done(client: TestClient, job_id: str, timeout_s: float = 60.0) -> dict:
    """Poll GET /jobs/{job_id} until completed or failed."""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        resp = client.get(f"/jobs/{job_id}")
        assert resp.status_code == 200
        data = resp.json()
        if data["status"] in ("completed", "failed"):
            return data
        time.sleep(0.25)
    raise TimeoutError(f"Job {job_id} did not finish within {timeout_s}s")


def test_clean_transcript_srt_and_spoken_numbers() -> None:
    srt = (
        "\ufeff1\r\n"
        "00:00:01,000 --> 00:00:04,200\r\n"
        "<i>Welcome</i> to <b>42</b> lessons on AI.\r\n\r\n"
        "2\r\n"
        "00:00:04,500 --> 00:00:08,000\r\n"
        "నమస్కారం! తెలుగు సైన్స్‌ని\u200b సులభంగా నేర్చుకుందాం.\r\n"
    )
    cleaned = clean_transcript(srt, strip_subtitles=True)
    assert "-->" not in cleaned
    assert "<i>" not in cleaned
    assert "<b>" not in cleaned
    assert "\ufeff" not in cleaned
    assert "\u200b" not in cleaned
    # Preserves ZWNJ inside Telugu word while stripping stray zero-width space
    assert "సైన్స్‌ని" in cleaned
    assert "42 lessons on AI." in cleaned
    assert "నమస్కారం!" in cleaned
    # Cue indices before timestamps are removed, not spoken numbers
    assert not re.search(r"(?m)^1$", cleaned)
    assert not re.search(r"(?m)^2$", cleaned)


def test_clean_transcript_vtt_and_telugu_joiners() -> None:
    vtt = (
        "WEBVTT\r\n"
        "Kind: captions\r\n"
        "Language: te\r\n\r\n"
        "NOTE This comment should be ignored\r\n\r\n"
        "00:00:00.500 --> 00:00:03.200 align:start position:0%\r\n"
        "<c>తెలుగు</c> <00:00:01.200><c>భాష</c> చాలా\u200dఅందమైనది.\r\n\r\n"
        "00:00:03.500 --> 00:00:06.000\r\n"
        "Hello &amp; welcome\u200c outside Telugu.\r\n"
    )
    cleaned = clean_transcript(vtt, strip_subtitles=True)
    assert "WEBVTT" not in cleaned
    assert "Kind:" not in cleaned
    assert "ignored" not in cleaned
    assert "<c>" not in cleaned
    assert "<00:00:01.200>" not in cleaned
    assert "తెలుగు భాష చాలా\u200dఅందమైనది." in cleaned
    assert "Hello & welcome outside Telugu." in cleaned

    raw_preserved = clean_transcript(vtt, strip_subtitles=False)
    assert "WEBVTT" in raw_preserved
    assert "00:00:00.500 --> 00:00:03.200" in raw_preserved


def test_detect_script() -> None:
    assert detect_script("తెలుగు భాషలో చదువుదాం మరియు విందాం.") == "telugu"
    assert detect_script("Clear and natural English transcript narration.") == "english"
    assert detect_script("నమస్కారం, welcome to SwaraMP3 audio studio!") == "mixed"


def test_chunk_text_preserves_words_and_telugu_clusters() -> None:
    telugu_para = (
        "తెలుగు సాహిత్యం ఎంతో ప్రాచీనమైనది మరియు విస్తృతమైనది. "
        "కవిత్వం, కథలు, నవలలు, విజ్ఞాన వ్యాసాలు ఎన్నో తరాలకు మార్గదర్శకంగా నిలిచాయి. "
        "ప్రతి వాక్యం స్పష్టంగా, మధురంగా వినిపించాలి మరియు ఏ పదం కూడా కోల్పోకూడదు. "
    ) * 5
    english_para = (
        "Audio learning helps students review dense lecture transcripts while commuting. "
        "Clean chunking splits long passages at sentence boundaries, commas, or spaces; "
        "it never drops a single word or splits inside a word! "
    ) * 5
    full_text = f"{telugu_para.strip()}\n\n{english_para.strip()}"

    chunks = chunk_text(full_text, max_chars=240)
    assert len(chunks) > 4
    for chunk in chunks:
        assert 0 < len(chunk) <= 240
        # Never begin a chunk with a Telugu dependent vowel sign / virama / joiner
        assert not ("\u0C3E" <= chunk[0] <= "\u0C4D")
        assert chunk[0] not in ("\u200c", "\u200d")

    expected_words = full_text.split()
    actual_words = " ".join(chunks).split()
    assert actual_words == expected_words


def test_chunk_text_oversized_telugu_token_grapheme_safe() -> None:
    token = "నమస్కారం" * 30  # 240 chars without spaces
    chunks = chunk_text(token, max_chars=45)
    assert len(chunks) >= 5
    assert "".join(chunks) == token
    for chunk in chunks:
        assert len(chunk) <= 45
        assert not ("\u0C3E" <= chunk[0] <= "\u0C4D")


def test_format_rate() -> None:
    assert format_rate(0.75) == "-25%"
    assert format_rate(1.0) == "+0%"
    assert format_rate(1.1) == "+10%"
    assert format_rate(1.4) == "+40%"
    with pytest.raises(ValueError):
        format_rate(1.5)


def test_api_health_and_voices() -> None:
    with TestClient(app) as client:
        health_resp = client.get("/health")
        assert health_resp.status_code == 200
        health_data = health_resp.json()
        assert health_data == {
            "service": "swaramp3-bridge",
            "status": "ok",
            "engine": "edge-tts",
            "ffmpeg": True,
            "voices_count": 6,
        }

        voices_resp = client.get("/voices")
        assert voices_resp.status_code == 200
        voices = voices_resp.json()["voices"]
        assert len(voices) == 6
        assert [v["id"] for v in voices] == [v["id"] for v in VOICES]


def test_live_job_telugu_mohan_and_ffprobe(tmp_path: Path) -> None:
    telugu_text = (
        "నమస్కారం! ఈ రోజు మనం కృత్రిమ మేధస్సు గురించి ముఖ్యమైన విషయాలు తెలుసుకుందాం. "
        "తెలుగు భాషలో స్పష్టమైన ఆడియో తయారీ చాలా ఉపయోగకరంగా ఉంటుంది."
    )
    with TestClient(app) as client:
        create_resp = client.post(
            "/jobs",
            json={
                "text": telugu_text,
                "voice_id": "te-IN-MohanNeural",
                "speed": 1.0,
                "normalize_audio": True,
                "filename": "telugu-sample",
            },
        )
        assert create_resp.status_code == 200
        created = create_resp.json()
        assert created["detected_script"] == "telugu"
        assert created["total_chunks"] >= 1
        job_id = created["job_id"]

        final_state = _poll_job_until_done(client, job_id, timeout_s=60.0)
        assert final_state["status"] == "completed", final_state.get("error")
        assert final_state["progress"] == 1.0
        assert final_state["duration_seconds"] > 0.5
        assert final_state["size_bytes"] > 1000
        assert final_state["filename"] == "telugu-sample.mp3"

        dl_resp = client.get(f"/jobs/{job_id}/download")
        assert dl_resp.status_code == 200
        assert dl_resp.headers["content-type"].startswith("audio/mpeg")
        mp3_file = tmp_path / "telugu_mohan.mp3"
        mp3_file.write_bytes(dl_resp.content)

        probed = probe_audio(mp3_file)
        assert probed["duration_seconds"] > 0.5
        assert probed["size_bytes"] == len(dl_resp.content)


def test_live_job_english_prabhat_multichunk_and_ffprobe(tmp_path: Path) -> None:
    english_text = (
        "Welcome to SwaraMP3, your local Telugu and English transcript narrator. "
        "This first paragraph tests multi-chunk synthesis using edge-tts. "
        "Each sentence is cleanly separated so no words are ever lost.\n\n"
        "In the second paragraph, FFmpeg concatenates every synthesized segment "
        "and applies EBU R128 loudness normalization for crisp, consistent playback."
    )
    with TestClient(app) as client:
        create_resp = client.post(
            "/jobs",
            json={
                "text": english_text,
                "voice_id": "en-IN-PrabhatNeural",
                "speed": 1.1,
                "normalize_audio": True,
                "max_chars": 200,
                "filename": "english-prabhat.mp3",
            },
        )
        assert create_resp.status_code == 200
        created = create_resp.json()
        assert created["detected_script"] == "english"
        assert created["total_chunks"] >= 2
        job_id = created["job_id"]

        final_state = _poll_job_until_done(client, job_id, timeout_s=60.0)
        assert final_state["status"] == "completed", final_state.get("error")
        assert final_state["completed_chunks"] == created["total_chunks"]
        assert final_state["duration_seconds"] > 2.0
        assert final_state["size_bytes"] > 4000

        dl_resp = client.get(f"/jobs/{job_id}/download")
        assert dl_resp.status_code == 200
        assert dl_resp.headers["content-type"].startswith("audio/mpeg")
        mp3_file = tmp_path / "english_prabhat.mp3"
        mp3_file.write_bytes(dl_resp.content)

        probed = probe_audio(mp3_file)
        assert probed["duration_seconds"] > 2.0
        assert probed["size_bytes"] == len(dl_resp.content)


def test_preview_and_sync_synthesize_endpoints(tmp_path: Path) -> None:
    with TestClient(app) as client:
        missing_voice = client.get("/preview/unknown-voice")
        assert missing_voice.status_code == 404

        prev_resp = client.get("/preview/en-IN-NeerjaNeural")
        assert prev_resp.status_code == 200
        assert prev_resp.headers["content-type"].startswith("audio/mpeg")
        prev_file = tmp_path / "preview_neerja.mp3"
        prev_file.write_bytes(prev_resp.content)
        prev_probed = probe_audio(prev_file)
        assert prev_probed["duration_seconds"] > 1.0

        sync_resp = client.post(
            "/synthesize",
            json={
                "text": "నమస్కారం! ఇది శీఘ్ర ఆడియో పరీక్ష.",
                "voice_id": "te-IN-ShrutiNeural",
                "speed": 1.0,
                "normalize_audio": False,
                "filename": "shruti-sync",
            },
        )
        assert sync_resp.status_code == 200
        assert sync_resp.headers["content-type"].startswith("audio/mpeg")
        assert sync_resp.headers["x-detected-script"] == "telugu"
        sync_file = tmp_path / "sync_shruti.mp3"
        sync_file.write_bytes(sync_resp.content)
        sync_probed = probe_audio(sync_file)
        assert sync_probed["duration_seconds"] > 0.5

        bad_req = client.post("/jobs", json={"text": "   \r\n\ufeff  "})
        assert bad_req.status_code == 400

