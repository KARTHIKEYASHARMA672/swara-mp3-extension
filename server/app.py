"""FastAPI local TTS server for SwaraMP3 (127.0.0.1:18765)."""

from __future__ import annotations

import asyncio
import json
import re
import shutil
import tempfile
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field

from .text_chunker import chunk_text, clean_transcript, detect_script
from .tts_engine import (
    MAX_SPEED,
    MIN_SPEED,
    ffmpeg_available,
    preview_voice,
    synthesize_chunks_to_mp3,
    synthesize_text_to_mp3,
)
from .voices import VOICES, VOICES_BY_ID, resolve_voice_id

SERVER_DIR = Path(__file__).resolve().parent
JOBS_DIR = SERVER_DIR / "_jobs"
PREVIEW_CACHE_DIR = SERVER_DIR / "_previews"
MAX_RETAINED_JOBS = 25

JobStatusLiteral = Literal["queued", "processing", "completed", "failed"]


class VoiceItem(BaseModel):
    """Voice catalog entry exposed by GET /voices."""

    id: str
    language: str
    gender: str
    label: str
    region: str
    sample_text: str


class VoicesResponse(BaseModel):
    """Response model for GET /voices."""

    voices: list[VoiceItem]


class HealthResponse(BaseModel):
    """Response model for GET /health."""

    service: Literal["swaramp3-bridge"] = "swaramp3-bridge"
    status: Literal["ok"]
    engine: Literal["edge-tts"]
    ffmpeg: bool
    voices_count: int


class SynthesizeRequest(BaseModel):
    """Request payload for POST /jobs and POST /synthesize."""

    text: str = Field(..., min_length=1, description="Raw transcript or subtitle text")
    voice_id: str | None = Field(default=None, description="Optional curated voice ID")
    speed: float = Field(default=1.0, ge=MIN_SPEED, le=MAX_SPEED)
    strip_subtitles: bool = Field(default=True)
    normalize_audio: bool = Field(default=True)
    filename: str | None = Field(default=None)
    max_chars: int = Field(default=1600, ge=200, le=3000)


class JobCreateResponse(BaseModel):
    """Response model returned immediately by POST /jobs."""

    job_id: str
    status: JobStatusLiteral
    total_chunks: int
    detected_script: str


class JobStatusResponse(BaseModel):
    """Response model for GET /jobs/{job_id}."""

    job_id: str
    status: JobStatusLiteral
    progress: float = Field(ge=0.0, le=1.0)
    completed_chunks: int
    total_chunks: int
    detected_script: str
    duration_seconds: float | None = None
    size_bytes: int | None = None
    filename: str
    error: str | None = None


_JOBS: dict[str, dict[str, object]] = {}
_ACTIVE_TASKS: set[asyncio.Task[None]] = set()


def _sanitize_filename(raw_name: str | None, fallback_stem: str) -> str:
    """Sanitize a user-provided filename into a safe .mp3 basename."""
    if not raw_name or not raw_name.strip():
        stem = fallback_stem
    else:
        base = Path(raw_name.strip()).name
        if base.lower().endswith(".mp3"):
            base = base[:-4]
        stem = re.sub(r"[^A-Za-z0-9._-]+", "-", base).strip(".-_")
        if not stem:
            stem = fallback_stem
    return f"{stem[:80]}.mp3"


def _meta_path(job_id: str) -> Path:
    return JOBS_DIR / job_id / "meta.json"


def _output_path(job_id: str) -> Path:
    return JOBS_DIR / job_id / "output.mp3"


def _write_job_meta(job: dict[str, object]) -> None:
    """Persist job metadata atomically inside server/_jobs/<job_id>/meta.json."""
    job_id = str(job["job_id"])
    job_dir = JOBS_DIR / job_id
    job_dir.mkdir(parents=True, exist_ok=True)
    meta_file = _meta_path(job_id)
    tmp_file = job_dir / "meta.json.tmp"
    serializable = {k: v for k, v in job.items() if k != "created_at_monotonic"}
    tmp_file.write_text(json.dumps(serializable, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp_file.replace(meta_file)


def _load_job(job_id: str) -> dict[str, object] | None:
    """Fetch job state from memory or disk."""
    if job_id in _JOBS:
        return _JOBS[job_id]
    meta_file = _meta_path(job_id)
    if not meta_file.exists():
        return None
    try:
        data = json.loads(meta_file.read_text(encoding="utf-8"))
        if isinstance(data, dict) and data.get("job_id") == job_id:
            _JOBS[job_id] = data
            return data
    except (OSError, json.JSONDecodeError):
        return None
    return None


def _prune_old_jobs(keep: int = MAX_RETAINED_JOBS) -> None:
    """Retain only the newest ``keep`` completed/failed jobs in server/_jobs/."""
    JOBS_DIR.mkdir(parents=True, exist_ok=True)
    entries: list[tuple[float, str, Path]] = []

    for child in JOBS_DIR.iterdir():
        if not child.is_dir():
            continue
        job_id = child.name
        in_mem = _JOBS.get(job_id)
        if in_mem and in_mem.get("status") in ("queued", "processing"):
            continue
        created_ts = 0.0
        if in_mem and isinstance(in_mem.get("created_at"), (int, float)):
            created_ts = float(in_mem["created_at"])
        else:
            meta_file = child / "meta.json"
            if meta_file.exists():
                try:
                    meta = json.loads(meta_file.read_text(encoding="utf-8"))
                    created_ts = float(meta.get("created_at", child.stat().st_mtime))
                except (OSError, ValueError, json.JSONDecodeError):
                    created_ts = child.stat().st_mtime
            else:
                created_ts = child.stat().st_mtime
        entries.append((created_ts, job_id, child))

    if len(entries) <= keep:
        return

    entries.sort(key=lambda item: item[0], reverse=True)
    for _, old_id, old_dir in entries[keep:]:
        _JOBS.pop(old_id, None)
        shutil.rmtree(old_dir, ignore_errors=True)


async def _run_tts_job(
    job_id: str,
    chunks: list[str],
    voice_id: str,
    speed: float,
    normalize_audio: bool,
) -> None:
    """Execute background TTS synthesis for a queued job."""
    job = _JOBS[job_id]
    job["status"] = "processing"
    _write_job_meta(job)

    def _on_progress(completed: int, total: int) -> None:
        job["completed_chunks"] = completed
        job["progress"] = round(min(0.95, (completed / max(total, 1)) * 0.95), 4)

    try:
        metrics = await synthesize_chunks_to_mp3(
            chunks,
            voice_id,
            speed,
            _output_path(job_id),
            normalize_audio=normalize_audio,
            progress_callback=_on_progress,
        )
        job["status"] = "completed"
        job["completed_chunks"] = len(chunks)
        job["progress"] = 1.0
        job["duration_seconds"] = metrics["duration_seconds"]
        job["size_bytes"] = metrics["size_bytes"]
        job["error"] = None
    except Exception as exc:
        job["status"] = "failed"
        job["error"] = str(exc)
    finally:
        _write_job_meta(job)
        _prune_old_jobs(MAX_RETAINED_JOBS)


@asynccontextmanager
async def _lifespan(_: FastAPI):
    JOBS_DIR.mkdir(parents=True, exist_ok=True)
    PREVIEW_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    _prune_old_jobs(MAX_RETAINED_JOBS)
    yield
    for task in list(_ACTIVE_TASKS):
        task.cancel()
    if _ACTIVE_TASKS:
        await asyncio.gather(*_ACTIVE_TASKS, return_exceptions=True)


app = FastAPI(
    title="SwaraMP3 Local TTS Server",
    version="1.0.0",
    lifespan=_lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health", response_model=HealthResponse)
async def health() -> HealthResponse:
    """Report server health, TTS engine, FFmpeg availability, and curated voice count."""
    return HealthResponse(
        service="swaramp3-bridge",
        status="ok",
        engine="edge-tts",
        ffmpeg=ffmpeg_available(),
        voices_count=len(VOICES),
    )


@app.get("/voices", response_model=VoicesResponse)
async def list_voices() -> VoicesResponse:
    """Return the 6 curated Telugu and English voices."""
    return VoicesResponse(voices=[VoiceItem(**v) for v in VOICES])


@app.get("/preview/{voice_id}")
async def preview(voice_id: str) -> FileResponse:
    """Return a cached sample MP3 for ``voice_id``."""
    if voice_id not in VOICES_BY_ID:
        raise HTTPException(status_code=404, detail=f"Unknown voice_id: {voice_id}")
    if not ffmpeg_available():
        raise HTTPException(status_code=503, detail="ffmpeg/ffprobe unavailable on PATH")

    try:
        mp3_path = await preview_voice(voice_id, PREVIEW_CACHE_DIR)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Preview synthesis failed: {exc}") from exc

    return FileResponse(path=mp3_path, media_type="audio/mpeg", filename=f"{voice_id}.mp3")


def _prepare_job_inputs(payload: SynthesizeRequest) -> tuple[list[str], str, str, str]:
    """Validate request, clean/chunk text, and resolve voice and filename."""
    cleaned = clean_transcript(payload.text, strip_subtitles=payload.strip_subtitles)
    if not cleaned:
        raise HTTPException(status_code=400, detail="Transcript is empty after cleaning")

    detected_script = detect_script(cleaned)
    try:
        voice_id = resolve_voice_id(payload.voice_id, detected_script)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    chunks = chunk_text(cleaned, max_chars=payload.max_chars)
    if not chunks:
        raise HTTPException(status_code=400, detail="Transcript produced zero chunks")

    if not ffmpeg_available():
        raise HTTPException(status_code=503, detail="ffmpeg/ffprobe unavailable on PATH")

    filename = _sanitize_filename(payload.filename, f"swara-{detected_script}")
    return chunks, detected_script, voice_id, filename


@app.post("/jobs", response_model=JobCreateResponse)
async def create_job(payload: SynthesizeRequest) -> JobCreateResponse:
    """Create an async TTS synthesis job and return immediately."""
    chunks, detected_script, voice_id, filename = _prepare_job_inputs(payload)

    job_id = uuid.uuid4().hex
    job_record: dict[str, object] = {
        "job_id": job_id,
        "status": "queued",
        "progress": 0.0,
        "completed_chunks": 0,
        "total_chunks": len(chunks),
        "detected_script": detected_script,
        "voice_id": voice_id,
        "duration_seconds": None,
        "size_bytes": None,
        "filename": filename,
        "error": None,
        "created_at": time.time(),
    }
    _JOBS[job_id] = job_record
    _write_job_meta(job_record)
    _prune_old_jobs(MAX_RETAINED_JOBS)

    task = asyncio.create_task(
        _run_tts_job(
            job_id=job_id,
            chunks=chunks,
            voice_id=voice_id,
            speed=payload.speed,
            normalize_audio=payload.normalize_audio,
        )
    )
    _ACTIVE_TASKS.add(task)
    task.add_done_callback(_ACTIVE_TASKS.discard)

    return JobCreateResponse(
        job_id=job_id,
        status="queued",
        total_chunks=len(chunks),
        detected_script=detected_script,
    )


@app.get("/jobs/{job_id}", response_model=JobStatusResponse)
async def get_job_status(job_id: str) -> JobStatusResponse:
    """Return current status and progress for ``job_id``."""
    job = _load_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"Job not found: {job_id}")
    return JobStatusResponse(**job)


@app.get("/jobs/{job_id}/download")
async def download_job(job_id: str) -> FileResponse:
    """Download the finished MP3 for a completed job."""
    job = _load_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail=f"Job not found: {job_id}")

    status = job.get("status")
    if status in ("queued", "processing"):
        raise HTTPException(status_code=409, detail="Job is still processing")
    if status == "failed":
        raise HTTPException(status_code=422, detail=str(job.get("error") or "Job failed"))

    mp3_path = _output_path(job_id)
    if not mp3_path.exists() or mp3_path.stat().st_size == 0:
        raise HTTPException(status_code=404, detail="Synthesized MP3 file is missing")

    filename = str(job.get("filename") or f"swara-{job_id[:8]}.mp3")
    return FileResponse(path=mp3_path, media_type="audio/mpeg", filename=filename)


@app.post("/synthesize")
async def synthesize_sync(payload: SynthesizeRequest) -> Response:
    """Synchronously synthesize a transcript and return audio/mpeg bytes directly."""
    chunks, detected_script, voice_id, filename = _prepare_job_inputs(payload)

    try:
        with tempfile.TemporaryDirectory(prefix="swara_sync_") as tmp_name:
            out_path = Path(tmp_name) / filename
            await synthesize_text_to_mp3(
                payload.text,
                out_path,
                voice_id=voice_id,
                speed=payload.speed,
                strip_subtitles=payload.strip_subtitles,
                normalize_audio=payload.normalize_audio,
                max_chars=payload.max_chars,
            )
            audio_bytes = out_path.read_bytes()
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Synthesis failed: {exc}") from exc

    return Response(
        content=audio_bytes,
        media_type="audio/mpeg",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Detected-Script": detected_script,
            "X-Total-Chunks": str(len(chunks)),
        },
    )


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=18765, log_level="info")
