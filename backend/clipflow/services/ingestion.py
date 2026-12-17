from __future__ import annotations

from contextlib import contextmanager
from datetime import timezone
from dataclasses import dataclass
from tempfile import NamedTemporaryFile
import math
import hashlib
import json
import logging
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from typing import Any
from urllib.parse import urlparse

import httpx
from sqlalchemy import select

from clipflow.core.browser_graphics import render_environment
from clipflow.config import Settings
from clipflow.db.database import DatabaseManager
from clipflow.db.models import SourceMedia, TranscriptSegment

logger = logging.getLogger("clipflow.ingestion")

ALLOWED_VIDEO_EXTENSIONS = {".mp4", ".mov", ".mkv", ".webm", ".m4v", ".avi"}


@dataclass(frozen=True)
class MediaProbeInfo:
    duration_sec: float
    width: int
    height: int
    fps: float
    video_codec: str
    audio_codec: str
    has_audio: bool
    color_space: str = ""
    color_transfer: str = ""
    color_primaries: str = ""
    pix_fmt: str = ""
    is_hdr: bool = False
    audio_language: str | None = None
    audio_stream_index: int | None = None
    audio_channels: int = 0
    video_stream_index: int | None = None


@contextmanager
def staged_file(directory: Path, suffix: str):
    """A unique sibling file suitable for atomic replacement on this filesystem."""
    with NamedTemporaryFile(dir=directory, prefix=".clipflow-", suffix=suffix, delete=False) as fh:
        path = Path(fh.name)
    try:
        yield path
    finally:
        path.unlink(missing_ok=True)


def compute_file_sha256(path: Path, chunk_size: int = 1024 * 1024) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(chunk_size)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def verify_source_file(source: SourceMedia) -> Path:
    path = Path(source.managed_path)
    if not path.is_file():
        raise ValueError("Source file is missing. Restore it to its original path or ingest it again.")
    stat = path.stat()
    ingested = source.created_at.replace(tzinfo=timezone.utc).timestamp()
    if stat.st_size != source.file_size_bytes or (
        stat.st_mtime > ingested and compute_file_sha256(path) != source.file_sha256
    ):
        raise ValueError("Source changed after ingestion. Ingest the changed file and verify its permissions.")
    return path


def _parse_fps(raw_fps: str | None) -> float:
    if not raw_fps:
        return 30.0
    if "/" in raw_fps:
        num, den = raw_fps.split("/", 1)
        try:
            d = float(den)
            return round(float(num) / d, 3) if d > 0 else 30.0
        except ValueError:
            return 30.0
    try:
        val = float(raw_fps)
        return val if val > 0 else 30.0
    except ValueError:
        return 30.0


def probe_media(path: Path, ffprobe_path: str | None = None) -> MediaProbeInfo:
    ffprobe = ffprobe_path or shutil.which("ffprobe")
    if not ffprobe:
        raise RuntimeError("ffprobe binary not found in PATH.")
    cmd = [
        ffprobe,
        "-v", "quiet",
        "-print_format", "json",
        "-protocol_whitelist", "file,pipe",
        "-format_whitelist", "mov,matroska,webm,avi",
        "-show_format",
        "-show_streams",
        str(path),
    ]
    try:
        with tempfile.TemporaryDirectory() as scratch:
            out = subprocess.check_output(cmd, text=True, timeout=20, env=render_environment(scratch))
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
        raise ValueError("Unable to read this video. Check its container and file integrity.") from exc
    data = json.loads(out)
    streams = data.get("streams", [])
    fmt = data.get("format", {})

    video_streams = [s for s in streams if s.get("codec_type") == "video"]
    v_stream = next(
        (s for s in video_streams if not (s.get("disposition") or {}).get("attached_pic")),
        video_streams[0] if video_streams else None,
    )
    # Match FFmpeg automatic audio selection, which prefers the most channels
    # and breaks ties by stream order. This also matches existing WAV caches.
    a_stream = max(
        (s for s in streams if s.get("codec_type") == "audio"),
        key=lambda stream: int(stream.get("channels") or 0), default=None,
    )

    duration = float(fmt.get("duration") or (v_stream or {}).get("duration") or (a_stream or {}).get("duration") or 0.0)
    width = int((v_stream or {}).get("width") or 0)
    height = int((v_stream or {}).get("height") or 0)
    if not v_stream or width <= 0 or height <= 0 or not math.isfinite(duration) or duration <= 0:
        raise ValueError("Source must contain a video stream with a positive duration and dimensions.")
    rotation = next((side["rotation"] for side in v_stream.get("side_data_list", [])
                     if "rotation" in side), v_stream.get("tags", {}).get("rotate", 0))
    if round(float(rotation) / 90) % 2:
        width, height = height, width
    fps = _parse_fps((v_stream or {}).get("avg_frame_rate") or (v_stream or {}).get("r_frame_rate"))
    v_codec = str((v_stream or {}).get("codec_name") or "")
    a_codec = str((a_stream or {}).get("codec_name") or "")
    color_space = str((v_stream or {}).get("color_space") or "").lower()
    color_transfer = str((v_stream or {}).get("color_transfer") or "").lower()
    color_primaries = str((v_stream or {}).get("color_primaries") or "").lower()
    pix_fmt = str((v_stream or {}).get("pix_fmt") or "").lower()
    is_hdr = color_transfer in {"smpte2084", "arib-std-b67"}
    if color_transfer in {"", "unknown", "unspecified"}:
        is_hdr = color_primaries == "bt2020"
    return MediaProbeInfo(
        duration_sec=duration,
        width=width,
        height=height,
        fps=fps,
        video_codec=v_codec,
        audio_codec=a_codec,
        has_audio=a_stream is not None,
        color_space=color_space,
        color_transfer=color_transfer,
        color_primaries=color_primaries,
        pix_fmt=pix_fmt,
        is_hdr=is_hdr,
        audio_language=(a_stream or {}).get("tags", {}).get("language"),
        audio_stream_index=(int(a_stream["index"]) if a_stream and "index" in a_stream else None),
        audio_channels=int((a_stream or {}).get("channels") or 0),
        video_stream_index=(int(v_stream["index"]) if not (v_stream.get("disposition") or {}).get("attached_pic")
                            and "index" in v_stream else None),
    )


def extract_audio_wav(source_path: Path, dest_wav_path: Path, ffmpeg_path: str | None = None) -> Path:
    """Extract and cache 16kHz mono PCM WAV for Whisper + energy analysis."""
    if dest_wav_path.exists() and dest_wav_path.stat().st_size > 44:
        return dest_wav_path

    ffmpeg = ffmpeg_path or shutil.which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError("ffmpeg binary not found in PATH.")

    dest_wav_path.parent.mkdir(parents=True, exist_ok=True)
    with staged_file(dest_wav_path.parent, ".wav") as tmp_wav:
        cmd = [
            ffmpeg,
            "-y",
            "-protocol_whitelist", "file,pipe",
            "-format_whitelist", "mov,matroska,webm,avi",
            "-i", str(source_path),
            "-vn", "-af", "aresample=async=1:first_pts=0",
            "-ac", "1",
            "-ar", "16000",
            "-c:a", "pcm_s16le",
            str(tmp_wav),
        ]
        with tempfile.TemporaryDirectory() as scratch:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=600, env=render_environment(scratch))
        if proc.returncode != 0:
            if tmp_wav.exists():
                tmp_wav.unlink(missing_ok=True)
            raise RuntimeError(f"FFmpeg audio extraction failed: {proc.stderr[-600:]}")
        tmp_wav.replace(dest_wav_path)
    return dest_wav_path


def _sanitize_filename(name: str) -> str:
    clean = re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("._")
    return clean[:100] or "source.mp4"


def serialize_source(source: SourceMedia, segments_count: int = 0) -> dict[str, Any]:
    try:
        allowed_campaigns = json.loads(source.allowed_campaign_ids_json or "[]")
    except Exception:
        allowed_campaigns = []
    try:
        diagnostics = json.loads(getattr(source, "transcription_diagnostics_json", "{}") or "{}")
    except Exception:
        diagnostics = {}
    return {
        "id": source.id,
        "title": source.title,
        "source_type": source.source_type,
        "original_path": source.original_path,
        "managed_path": source.managed_path,
        "source_url": source.source_url,
        "file_sha256": source.file_sha256,
        "file_size_bytes": source.file_size_bytes,
        "duration_sec": source.duration_sec,
        "width": source.width,
        "height": source.height,
        "fps": source.fps,
        "video_codec": source.video_codec,
        "audio_codec": source.audio_codec,
        "has_audio": source.has_audio,
        "color_space": source.color_space,
        "color_transfer": source.color_transfer,
        "color_primaries": source.color_primaries,
        "pix_fmt": source.pix_fmt,
        "is_hdr": source.is_hdr,
        "language_hint": source.language_hint,
        "container_language_hint": getattr(source, "container_language_hint", None),
        "ownership_type": source.ownership_type,
        "rights_holder": source.rights_holder,
        "license_reference": source.license_reference,
        "permission_verified": source.permission_verified,
        "allowed_campaign_ids": allowed_campaigns,
        "permission_notes": source.permission_notes,
        "audio_wav_path": source.audio_wav_path,
        "transcript_cache_path": source.transcript_cache_path,
        "scene_cache_path": source.scene_cache_path,
        "transcription_status": source.transcription_status,
        "whisper_model_used": source.whisper_model_used,
        "language": source.language,
        "transcription_reliability": getattr(source, "transcription_reliability", "unknown"),
        "transcription_diagnostics": diagnostics,
        "segments_count": segments_count,
        "created_at": source.created_at.isoformat(),
        "updated_at": source.updated_at.isoformat(),
    }


class IngestionService:
    """Module 2: Authorized source ingestion, SHA-256 deduplication, permission ledger, and audio extraction."""

    def __init__(self, db: DatabaseManager, settings: Settings) -> None:
        self.db = db
        self.settings = settings

    def list_sources(self) -> list[dict[str, Any]]:
        with self.db.session() as session:
            rows = session.scalars(select(SourceMedia).order_by(SourceMedia.id.desc())).all()
            result = []
            for row in rows:
                seg_count = len(
                    session.scalars(select(TranscriptSegment.id).where(TranscriptSegment.source_id == row.id)).all()
                )
                result.append(serialize_source(row, segments_count=seg_count))
            return result

    def get_source(self, source_id: int) -> dict[str, Any] | None:
        with self.db.session() as session:
            row = session.get(SourceMedia, source_id)
            if not row:
                return None
            seg_count = len(
                session.scalars(select(TranscriptSegment.id).where(TranscriptSegment.source_id == row.id)).all()
            )
            return serialize_source(row, segments_count=seg_count)

    def get_transcript(self, source_id: int) -> dict[str, Any]:
        with self.db.session() as session:
            src = session.get(SourceMedia, source_id)
            if not src:
                raise KeyError(f"Source {source_id} not found.")
            segs = session.scalars(
                select(TranscriptSegment)
                .where(TranscriptSegment.source_id == source_id)
                .order_by(TranscriptSegment.segment_index.asc())
            ).all()
            try:
                diagnostics = json.loads(getattr(src, "transcription_diagnostics_json", "{}") or "{}")
            except Exception:
                diagnostics = {}
            return {
                "source_id": source_id,
                "transcription_status": src.transcription_status,
                "language": src.language,
                "language_hint": src.language_hint,
                "container_language_hint": getattr(src, "container_language_hint", None),
                "transcription_reliability": getattr(src, "transcription_reliability", "unknown"),
                "transcription_diagnostics": diagnostics,
                "whisper_model_used": src.whisper_model_used,
                "segments": [
                    {
                        "id": s.id,
                        "segment_index": s.segment_index,
                        "start_sec": s.start_sec,
                        "end_sec": s.end_sec,
                        "text": s.text,
                        "words": json.loads(s.words_json or "[]"),
                    }
                    for s in segs
                ],
            }

    def update_permissions(self, source_id: int, updates: dict[str, Any]) -> dict[str, Any]:
        with self.db.session() as session:
            src = session.get(SourceMedia, source_id)
            if not src:
                raise KeyError(f"Source {source_id} not found.")
            if "ownership_type" in updates and updates["ownership_type"] is not None:
                src.ownership_type = updates["ownership_type"]
            if "rights_holder" in updates and updates["rights_holder"] is not None:
                src.rights_holder = updates["rights_holder"]
            if "license_reference" in updates and updates["license_reference"] is not None:
                src.license_reference = updates["license_reference"]
            if "permission_verified" in updates and updates["permission_verified"] is not None:
                src.permission_verified = bool(updates["permission_verified"])
            if "allowed_campaign_ids" in updates and updates["allowed_campaign_ids"] is not None:
                src.allowed_campaign_ids_json = json.dumps(updates["allowed_campaign_ids"])
            if "permission_notes" in updates and updates["permission_notes"] is not None:
                src.permission_notes = updates["permission_notes"]
            session.flush()
            seg_count = len(
                session.scalars(select(TranscriptSegment.id).where(TranscriptSegment.source_id == src.id)).all()
            )
            return serialize_source(src, segments_count=seg_count)

    def ingest_local_file(
        self,
        file_path: str | Path,
        *,
        title: str | None = None,
        ownership_type: str = "owned_creator",
        rights_holder: str = "",
        license_reference: str = "",
        permission_verified: bool = False,
        allowed_campaign_ids: list[int] | None = None,
        permission_notes: str = "",
        copy_to_managed: bool = False,
        source_type: str = "local_file",
        source_url: str | None = None,
        language_hint: str | None = None,
    ) -> dict[str, Any]:
        path = Path(file_path).expanduser().resolve()
        if not path.exists() or not path.is_file():
            raise FileNotFoundError(f"Video file not found: {path}")
        if path.suffix.lower() not in ALLOWED_VIDEO_EXTENSIONS:
            raise ValueError(f"Unsupported video extension '{path.suffix}'. Allowed: {sorted(ALLOWED_VIDEO_EXTENSIONS)}")

        sha256 = compute_file_sha256(path)
        with self.db.session() as session:
            existing = session.scalar(select(SourceMedia).where(SourceMedia.file_sha256 == sha256))
            if existing is not None:
                seg_count = len(
                    session.scalars(select(TranscriptSegment.id).where(TranscriptSegment.source_id == existing.id)).all()
                )
                return {
                    "deduplicated": True,
                    "source": serialize_source(existing, segments_count=seg_count),
                }

        probe = probe_media(path)
        managed_path = path
        if copy_to_managed:
            managed_path = self.settings.sources_dir / f"{sha256}_{_sanitize_filename(path.name)}"
            if not managed_path.exists():
                with staged_file(self.settings.sources_dir, path.suffix) as staging:
                    shutil.copyfile(path, staging)
                    if compute_file_sha256(staging) != sha256:
                        raise ValueError("Source changed during ingestion. Retry after the copy finishes.")
                    staging.replace(managed_path)
        size_bytes = managed_path.stat().st_size

        with self.db.session(immediate=True) as session:
            existing = session.scalar(select(SourceMedia).where(SourceMedia.file_sha256 == sha256))
            if existing is not None:
                return {"deduplicated": True, "source": serialize_source(existing)}
            src = SourceMedia(
                title=(title or path.stem)[:255],
                source_type=source_type,
                original_path=str(path),
                managed_path=str(managed_path),
                source_url=source_url,
                file_sha256=sha256,
                file_size_bytes=size_bytes,
                duration_sec=probe.duration_sec,
                width=probe.width,
                height=probe.height,
                fps=probe.fps,
                video_codec=probe.video_codec,
                audio_codec=probe.audio_codec,
                has_audio=probe.has_audio,
                color_space=probe.color_space,
                color_transfer=probe.color_transfer,
                color_primaries=probe.color_primaries,
                pix_fmt=probe.pix_fmt,
                is_hdr=probe.is_hdr,
                language_hint=language_hint,
                container_language_hint=probe.audio_language,
                ownership_type=ownership_type,
                rights_holder=rights_holder,
                license_reference=license_reference,
                permission_verified=permission_verified,
                allowed_campaign_ids_json=json.dumps(allowed_campaign_ids or []),
                permission_notes=permission_notes,
                transcription_status="completed" if not probe.has_audio else "pending",
                transcription_reliability="no_speech" if not probe.has_audio else "unknown",
            )
            session.add(src)
            session.flush()
            session.refresh(src)
            return {
                "deduplicated": False,
                "source": serialize_source(src, segments_count=0),
            }

    def ingest_campaign_download(
        self,
        url: str,
        *,
        title: str | None = None,
        ownership_type: str = "campaign_asset",
        rights_holder: str = "",
        license_reference: str = "",
        permission_verified: bool = False,
        allowed_campaign_ids: list[int] | None = None,
        permission_notes: str = "",
        language_hint: str | None = None,
    ) -> dict[str, Any]:
        parsed = urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError("Download URL must be http:// or https://.")

        self.settings.sources_dir.mkdir(parents=True, exist_ok=True)
        raw_name = Path(parsed.path).name or "campaign_asset.mp4"
        if Path(raw_name).suffix.lower() not in ALLOWED_VIDEO_EXTENSIONS:
            raw_name = f"{Path(raw_name).stem or 'campaign_asset'}.mp4"
        with staged_file(self.settings.sources_dir, Path(raw_name).suffix) as tmp_path:
            with httpx.Client(
                timeout=60.0,
                follow_redirects=True,
                headers={"User-Agent": "ClipFlowAI/0.1 (Authorized Asset Downloader)"},
            ) as client:
                with client.stream("GET", url) as resp:
                    if resp.status_code in (401, 403, 407):
                        raise PermissionError(
                            f"Download URL returned HTTP {resp.status_code}. Asset requires authentication; "
                            "download it manually via your browser and ingest as a local file."
                        )
                    resp.raise_for_status()
                    ctype = resp.headers.get("content-type", "").lower()
                    if "text/html" in ctype:
                        raise ValueError(
                            "URL returned an HTML webpage instead of a direct downloadable video asset."
                        )
                    with open(tmp_path, "wb") as fh:
                        for chunk in resp.iter_bytes(chunk_size=1024 * 512):
                            if chunk:
                                fh.write(chunk)
            return self.ingest_local_file(
                tmp_path, title=title or Path(raw_name).stem, ownership_type=ownership_type,
                rights_holder=rights_holder, license_reference=license_reference,
                permission_verified=permission_verified, allowed_campaign_ids=allowed_campaign_ids,
                permission_notes=permission_notes, copy_to_managed=True,
                source_type="campaign_download", source_url=url,
                language_hint=language_hint,
            )

    def ensure_audio_cached(self, source_id: int) -> Path | None:
        with self.db.session() as session:
            src = session.get(SourceMedia, source_id)
            if not src:
                raise KeyError(f"Source {source_id} not found.")
            if not src.has_audio:
                return None
            wav_path = Path(src.audio_wav_path) if src.audio_wav_path else (
                self.settings.audio_cache_dir / f"{src.file_sha256}.wav"
            )
            extracted = extract_audio_wav(Path(src.managed_path), wav_path)
            src.audio_wav_path = str(extracted)
            return extracted

    def delete_source(self, source_id: int, delete_managed_file: bool = False) -> None:
        with self.db.session() as session:
            src = session.get(SourceMedia, source_id)
            if not src:
                raise KeyError(f"Source {source_id} not found.")
            managed = Path(src.managed_path)
            is_inside_managed_dir = self.settings.sources_dir in managed.parents
            session.delete(src)
        if delete_managed_file and is_inside_managed_dir and managed.exists():
            managed.unlink(missing_ok=True)
