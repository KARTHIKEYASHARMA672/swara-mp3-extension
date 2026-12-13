"""edge-tts synthesis, retry logic, FFmpeg concatenation/loudnorm, and FFprobe validation."""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import tempfile
import weakref
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import edge_tts

from .text_chunker import chunk_text, clean_transcript, detect_script
from .voices import get_voice, resolve_voice_id

MIN_SPEED = 0.75
MAX_SPEED = 1.40
MAX_CONCURRENT_CHUNKS = 3
DEFAULT_MAX_RETRIES = 3

_PREVIEW_LOCKS: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, dict[str, asyncio.Lock]] = (
    weakref.WeakKeyDictionary()
)


@dataclass(slots=True)
class SynthesisResult:
    """Metadata returned after synthesizing and validating an output MP3."""

    output_path: Path
    duration_seconds: float
    size_bytes: int
    total_chunks: int
    detected_script: str
    voice_id: str


def ffmpeg_available() -> bool:
    """Return True if both ``ffmpeg`` and ``ffprobe`` are on PATH."""
    return bool(shutil.which("ffmpeg") and shutil.which("ffprobe"))


def format_rate(speed: float) -> str:
    """Convert playback speed float (0.75..1.40) into an edge-tts rate string."""
    if speed < MIN_SPEED or speed > MAX_SPEED:
        raise ValueError(f"speed must be between {MIN_SPEED} and {MAX_SPEED}, got {speed}")
    pct = round((speed - 1.0) * 100)
    return f"{pct:+d}%"


def _run_subprocess(cmd: list[str]) -> subprocess.CompletedProcess[str]:
    """Run an external CLI command safely without stdin or console popups."""
    kwargs: dict[str, Any] = {
        "stdin": subprocess.DEVNULL,
        "capture_output": True,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "check": False,
    }
    create_no_window = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    if create_no_window:
        kwargs["creationflags"] = create_no_window
    return subprocess.run(cmd, **kwargs)


def probe_audio(file_path: Path) -> dict[str, Any]:
    """Validate an MP3 file using ffprobe and return duration_seconds and size_bytes."""
    ffprobe_bin = shutil.which("ffprobe")
    if not ffprobe_bin:
        raise RuntimeError("ffprobe executable not found on PATH")
    if not file_path.exists() or file_path.stat().st_size == 0:
        raise RuntimeError(f"Audio file missing or empty: {file_path}")

    cmd = [
        ffprobe_bin,
        "-v",
        "error",
        "-show_entries",
        "format=duration,size",
        "-of",
        "json",
        str(file_path),
    ]
    proc = _run_subprocess(cmd)
    if proc.returncode != 0:
        stderr = (proc.stderr or "").strip()
        raise RuntimeError(f"ffprobe failed for {file_path}: {stderr}")

    try:
        payload = json.loads(proc.stdout)
        fmt = payload["format"]
        duration = float(fmt["duration"])
        size = int(fmt["size"])
    except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Unexpected ffprobe output for {file_path}: {proc.stdout}") from exc

    if duration <= 0 or size <= 0:
        raise RuntimeError(f"Invalid audio metrics from ffprobe: duration={duration}, size={size}")

    return {"duration_seconds": round(duration, 3), "size_bytes": size}


def _escape_concat_path(path: Path) -> str:
    """Format a path safely for FFmpeg's concat demuxer input file."""
    posix = path.resolve().as_posix()
    return posix.replace("'", r"'\''")


def _finalize_audio_sync(
    chunk_paths: list[Path],
    output_path: Path,
    temp_dir: Path,
    normalize_audio: bool,
) -> dict[str, Any]:
    """Concatenate and/or normalize chunk MP3s into ``output_path`` using FFmpeg."""
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        raise RuntimeError("ffmpeg executable not found on PATH")
    if not chunk_paths:
        raise ValueError("No synthesized audio chunks to finalize")

    output_path.parent.mkdir(parents=True, exist_ok=True)
    cmd: list[str] = [ffmpeg_bin, "-nostdin", "-hide_banner", "-y"]

    if len(chunk_paths) == 1:
        cmd.extend(["-i", str(chunk_paths[0])])
    else:
        concat_file = temp_dir / "concat.txt"
        lines = [f"file '{_escape_concat_path(p)}'" for p in chunk_paths]
        concat_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
        cmd.extend(["-f", "concat", "-safe", "0", "-i", str(concat_file)])

    if normalize_audio:
        cmd.extend(["-af", "loudnorm=I=-16:TP=-1.5:LRA=11"])

    cmd.extend(["-ar", "48000", "-ac", "1", "-c:a", "libmp3lame", "-b:a", "192k", str(output_path)])

    proc = _run_subprocess(cmd)
    if proc.returncode != 0:
        stderr = (proc.stderr or "").strip()
        raise RuntimeError(f"ffmpeg failed (exit {proc.returncode}): {stderr}")

    return probe_audio(output_path)


async def synthesize_chunk_with_retry(
    text: str,
    voice_id: str,
    rate_str: str,
    out_path: Path,
    max_retries: int = DEFAULT_MAX_RETRIES,
) -> None:
    """Synthesize a single chunk via edge-tts with exponential backoff retries."""
    last_exc: Exception | None = None
    for attempt in range(max_retries + 1):
        try:
            if out_path.exists():
                out_path.unlink()
            communicate = edge_tts.Communicate(text, voice_id, rate=rate_str)
            await communicate.save(str(out_path))
            if not out_path.exists() or out_path.stat().st_size == 0:
                raise RuntimeError("edge-tts produced an empty audio file")
            return
        except Exception as exc:
            last_exc = exc
            if attempt >= max_retries:
                break
            backoff_seconds = float(2**attempt)
            await asyncio.sleep(backoff_seconds)

    raise RuntimeError(
        f"edge-tts failed after {max_retries + 1} attempts for voice {voice_id}: {last_exc}"
    ) from last_exc


async def synthesize_chunks_to_mp3(
    chunks: list[str],
    voice_id: str,
    speed: float,
    output_path: Path,
    *,
    normalize_audio: bool = True,
    progress_callback: Callable[[int, int], None] | None = None,
) -> dict[str, Any]:
    """Synthesize pre-chunked text into a single validated MP3 at ``output_path``."""
    if not chunks:
        raise ValueError("Cannot synthesize empty chunk list")

    get_voice(voice_id)
    rate_str = format_rate(speed)
    total = len(chunks)
    completed = 0
    semaphore = asyncio.Semaphore(MAX_CONCURRENT_CHUNKS)

    with tempfile.TemporaryDirectory(prefix="swara_tts_") as tmp_name:
        temp_dir = Path(tmp_name)
        chunk_paths = [temp_dir / f"chunk_{idx:04d}.mp3" for idx in range(total)]

        async def _worker(idx: int, chunk_text_item: str) -> None:
            nonlocal completed
            async with semaphore:
                await synthesize_chunk_with_retry(
                    chunk_text_item,
                    voice_id,
                    rate_str,
                    chunk_paths[idx],
                )
            completed += 1
            if progress_callback is not None:
                progress_callback(completed, total)

        await asyncio.gather(*(_worker(idx, chunk) for idx, chunk in enumerate(chunks)))
        metrics = await asyncio.to_thread(
            _finalize_audio_sync,
            chunk_paths,
            output_path,
            temp_dir,
            normalize_audio,
        )

    return metrics


async def synthesize_text_to_mp3(
    text: str,
    output_path: Path,
    *,
    voice_id: str | None = None,
    speed: float = 1.0,
    strip_subtitles: bool = True,
    normalize_audio: bool = True,
    max_chars: int = 1600,
    progress_callback: Callable[[int, int], None] | None = None,
) -> SynthesisResult:
    """Clean, detect script, chunk, synthesize, normalize, and probe an MP3 file."""
    cleaned = clean_transcript(text, strip_subtitles=strip_subtitles)
    if not cleaned:
        raise ValueError("Transcript is empty after cleaning")

    detected = detect_script(cleaned)
    resolved_voice = resolve_voice_id(voice_id, detected)
    chunks = chunk_text(cleaned, max_chars=max_chars)
    if not chunks:
        raise ValueError("Transcript produced zero chunks")

    metrics = await synthesize_chunks_to_mp3(
        chunks,
        resolved_voice,
        speed,
        output_path,
        normalize_audio=normalize_audio,
        progress_callback=progress_callback,
    )
    return SynthesisResult(
        output_path=output_path,
        duration_seconds=metrics["duration_seconds"],
        size_bytes=metrics["size_bytes"],
        total_chunks=len(chunks),
        detected_script=detected,
        voice_id=resolved_voice,
    )


async def preview_voice(voice_id: str, cache_dir: Path) -> Path:
    """Return path to cached sample MP3 for ``voice_id``, generating it if needed."""
    voice = get_voice(voice_id)
    cache_dir.mkdir(parents=True, exist_ok=True)
    cached_path = cache_dir / f"{voice_id}.mp3"

    loop = asyncio.get_running_loop()
    loop_locks = _PREVIEW_LOCKS.setdefault(loop, {})
    lock = loop_locks.setdefault(voice_id, asyncio.Lock())
    async with lock:
        if cached_path.exists() and cached_path.stat().st_size > 0:
            return cached_path

        with tempfile.TemporaryDirectory(prefix="swara_preview_", dir=str(cache_dir)) as tmp_name:
            tmp_out = Path(tmp_name) / f"{voice_id}.mp3"
            await synthesize_chunks_to_mp3(
                [voice["sample_text"]],
                voice_id,
                1.0,
                tmp_out,
                normalize_audio=True,
            )
            os.replace(tmp_out, cached_path)

    return cached_path
