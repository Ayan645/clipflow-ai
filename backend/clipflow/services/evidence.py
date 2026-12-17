"""Bounded local source analysis and atomic evidence persistence."""

from collections import deque
from contextlib import closing
import hashlib
import json
import logging
import math
from pathlib import Path
import re
import shutil
import subprocess
from tempfile import TemporaryDirectory
from threading import Timer

import cv2
from filelock import FileLock
import numpy as np
from pydantic import BaseModel, ConfigDict, Field
from scenedetect import ContentDetector, FrameTimecode, __version__ as scene_version

from clipflow.core.browser_graphics import render_environment
from clipflow.core.evidence import (
    EVIDENCE_SCHEMA_VERSION, EvidenceEvent, EvidenceLayer, EvidenceRegion, EvidenceTimeline,
)
from clipflow.core.portrait_reframe import detect_letterbox_bounds
from clipflow.services.ingestion import MediaProbeInfo, probe_media, staged_file

logger = logging.getLogger(__name__)
ANALYZER_VERSION = "visual-v1.0"
_VISUAL_LAYERS = {
    "scenes": "PySceneDetect ContentDetector",
    "motion": "OpenCV sampled grayscale frame difference",
    "black_frames": "Proxy luma threshold",
    "letterbox": "ClipFlow multi-frame letterbox detector",
    "faces": "OpenCV frontal Haar cascade",
}
_PTS = re.compile(rb"\bn:\s*(\d+)\s+pts:\s*(-?\d+)\s")
_DURATION = re.compile(rb"\bduration:\s*(\d+)\s")
_FRAME_API = tuple(int(part) for part in scene_version.split(".")[:2]) >= (0, 7)


class AnalysisProfile(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", allow_inf_nan=False)
    scene_threshold: float = Field(default=27.0, gt=0, le=255)
    proxy_edge: int = Field(default=256, ge=128, le=512)
    detect_faces: bool = True


class DecodeError(RuntimeError):
    pass


def _proxy_frames(path: Path, info: MediaProbeInfo, profile: AnalysisProfile):
    """Pair raw BGR frames with showinfo's integer microsecond presentation timestamps."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        raise DecodeError("ffmpeg is unavailable")
    factor = min(1.0, profile.proxy_edge / max(info.width, info.height))
    width, height = max(2, round(info.width * factor)), max(2, round(info.height * factor))
    frame_bytes = width * height * 3
    command = [
        ffmpeg, "-nostdin", "-nostats", "-hide_banner", "-loglevel", "info",
        "-xerror", "-filter_threads", "1", "-threads", "2",
        "-protocol_whitelist", "file,pipe", "-format_whitelist", "mov,matroska,webm,avi",
        "-copyts", "-start_at_zero", "-i", str(path),
        "-map", f"0:{info.video_stream_index}", "-an", "-sn", "-dn",
        "-vf", f"scale={width}:{height}:flags=area,format=bgr24,settb=AVTB,showinfo=checksum=0",
        "-fps_mode", "passthrough", "-threads:v", "1", "-c:v", "rawvideo", "-f", "rawvideo", "pipe:1",
    ]
    with TemporaryDirectory() as scratch, subprocess.Popen(
        command, env=render_environment(scratch), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    ) as process:
        timeout = Timer(max(30, min(7200, info.duration_sec * 3 + 30)), process.kill)
        timeout.daemon = True
        timeout.start()
        count = 0
        last = None
        try:
            # Single-threaded raw encoding emits one frame immediately after its log record.
            # Both pipes are drained in frame order without buffering the source or log.
            for log_line in process.stderr:
                if b"Parsed_showinfo_" not in log_line:
                    continue
                match = _PTS.search(log_line)
                if not match:
                    continue
                index, pts = map(int, match.groups())
                frame = process.stdout.read(frame_bytes)
                if index != count or (last is not None and pts < last) or len(frame) != frame_bytes:
                    raise DecodeError("Incomplete proxy frame or irregular presentation timestamps")
                count += 1
                last = pts
                duration = _DURATION.search(log_line)
                yield index, pts / 1_000_000, int(duration[1]) / 1_000_000 if duration else None, (
                    np.frombuffer(frame, dtype=np.uint8).reshape(height, width, 3)
                )
            if process.wait() or not count or process.stdout.read(1):
                raise DecodeError("FFmpeg did not finish a complete frame and timestamp stream")
        finally:
            timeout.cancel()
            if process.poll() is None:
                process.kill()


def _gap_layers(has_audio: bool | None) -> dict[str, EvidenceLayer]:
    reasons = {
        "audio_activity": "Audio activity analysis is not part of V1" if has_audio is not False else "No audio stream",
        "speech_activity": "Speech analysis is not part of V1" if has_audio is not False else "No audio stream",
        "protected_regions": "OCR, HUD and other protected-region analyzers are not part of V1",
        "tracks": "Face, facecam and speaker tracking are not part of V1",
        "saliency": "Saliency analysis is not part of V1",
        "semantics": "Semantic analysis is not part of V1",
    }
    return {name: EvidenceLayer(analyzer="none", status="unavailable", reason=reason, sample_count=0)
            for name, reason in reasons.items()}


def _analyze(path: Path, profile: AnalysisProfile, key: str) -> EvidenceTimeline:
    try:
        info = probe_media(path)
        if info.video_stream_index is None:
            raise DecodeError("No playable video stream")
    except (RuntimeError, OSError, ValueError) as exc:
        logger.info("Evidence source unavailable: %s", exc)
        layers = _gap_layers(None)
        layers.update({
            name: EvidenceLayer(analyzer=method, status="unavailable", reason="Video probe failed", sample_count=0)
            for name, method in _VISUAL_LAYERS.items()
        })
        return EvidenceTimeline(analyzer_version=ANALYZER_VERSION, cache_key=key, layers=layers)

    observations = {name: [] for name in _VISUAL_LAYERS}
    counts = dict.fromkeys(_VISUAL_LAYERS, 0)
    detector = ContentDetector(threshold=profile.scene_threshold)
    recent_pts = deque(maxlen=32)  # Default flash filter can emit a cut 15 frames late.
    cascade = None
    if profile.detect_faces:
        model_path = Path(cv2.data.haarcascades) / "haarcascade_frontalface_default.xml"
        if model_path.is_file():
            cascade = cv2.CascadeClassifier(str(model_path))
    face_available = cascade is not None and not cascade.empty()
    face_error = False
    first = last = last_end = None
    black_start = previous_gray = None
    box_frames = []
    box_window = None
    next_motion = next_face = next_box = -math.inf
    interruption = None

    def flush_letterbox(end_sec: float):
        if box_frames and box_window is not None and end_sec > box_window:
            bounds = detect_letterbox_bounds(box_frames)
            if bounds:
                top, bottom = bounds
                observations["letterbox"].append(EvidenceEvent(
                    kind="active_band", start_sec=box_window, end_sec=end_sec,
                    region=EvidenceRegion(x=0, y=top, width=1, height=bottom - top),
                ))
        box_frames.clear()

    try:
        with closing(_proxy_frames(path, info, profile)) as frames:
            for index, pts, duration, frame in frames:
                if pts < 0:
                    continue
                first = pts if first is None else first
                last = pts
                last_end = pts + (duration or 0)
                recent_pts.append((index, pts))
                cut_indices = detector.process_frame(FrameTimecode(index, info.fps) if _FRAME_API else index, frame)
                cuts = [tc.frame_num if _FRAME_API else tc for tc in cut_indices]
                for cut in cuts:
                    cut_pts = dict(recent_pts)[cut]
                    if cut_pts > 0:
                        observations["scenes"].append(EvidenceEvent(kind="shot_boundary", start_sec=cut_pts))
                gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
                luma = gray[::4, ::4]
                is_black = float(luma.mean()) <= 16 and float(np.mean(luma <= 24)) >= 0.985
                if is_black and black_start is None:
                    black_start = pts
                elif not is_black and black_start is not None:
                    if pts > black_start:
                        observations["black_frames"].append(EvidenceEvent(
                            kind="black_interval", start_sec=black_start, end_sec=pts,
                        ))
                    black_start = None
                counts["scenes"] += 1
                counts["black_frames"] += 1

                if cuts or pts >= next_motion:
                    difference = 0.0
                    if previous_gray is not None and not cuts:
                        difference = cv2.mean(cv2.absdiff(previous_gray, gray))[0] / 255
                        observations["motion"].append(EvidenceEvent(
                            kind="frame_difference", start_sec=pts, score=round(difference, 5),
                        ))
                    previous_gray = gray
                    counts["motion"] += 1
                    next_motion = pts + (0.15 if cuts or difference >= 0.06 else 0.5)
                if box_window is None or pts >= box_window + 5:
                    flush_letterbox(pts)
                    box_window = pts
                    next_box = pts
                if pts >= next_box and not is_black and len(box_frames) < 5:
                    box_frames.append(frame)
                    counts["letterbox"] += 1
                    next_box = pts + 0.9
                if face_available and not face_error and not is_black and pts >= next_face:
                    try:
                        boxes = cascade.detectMultiScale(gray, 1.12, 4, minSize=(18, 18))
                    except cv2.error:
                        face_error = True
                        continue
                    height, width = gray.shape
                    for x, y, bw, bh in sorted(map(tuple, boxes)):
                        observations["faces"].append(EvidenceEvent(
                            kind="face_detection", start_sec=pts,
                            region=EvidenceRegion(x=x / width, y=y / height, width=bw / width, height=bh / height),
                        ))
                    counts["faces"] += 1
                    next_face = pts + 1.0
    except (DecodeError, OSError, cv2.error, KeyError) as exc:
        logger.info("Evidence analysis interrupted: %s", exc)
        interruption = "Video analysis stopped before the end of the stream"

    if last is None:
        interruption = "No timestamped frames decoded"
    else:
        observed_end = last if interruption else last_end
        flush_letterbox(observed_end)
        if black_start is not None:
            observations["black_frames"].append(EvidenceEvent(
                kind="black_interval" if observed_end > black_start else "black_frame",
                start_sec=black_start, end_sec=observed_end if observed_end > black_start else None,
            ))

    layers = _gap_layers(info.has_audio)
    for name, method in _VISUAL_LAYERS.items():
        reason = interruption
        if name == "faces" and not face_available:
            reason = "Face analysis disabled or frontal cascade unavailable"
        elif name == "faces" and face_error:
            reason = "Frontal face detection failed"
        elif counts[name] == 0:
            reason = reason or "No eligible frames"
        layers[name] = EvidenceLayer(
            analyzer=method, sample_count=counts[name], events=observations[name], reason=reason,
            status=("partial" if counts[name] or (name == "faces" and face_error) else "unavailable")
            if reason else "complete",
        )
    return EvidenceTimeline(
        analyzer_version=ANALYZER_VERSION, cache_key=key, layers=layers,
        duration_sec=info.duration_sec, has_audio=info.has_audio, video_stream_index=info.video_stream_index,
        display_size=(info.width, info.height), first_frame_sec=first, last_frame_sec=last,
    )


def _cacheable(timeline: EvidenceTimeline) -> bool:
    return (
        _VISUAL_LAYERS.keys() <= timeline.layers.keys()
        and timeline.first_frame_sec is not None
        and timeline.last_frame_sec is not None
        and timeline.first_frame_sec <= timeline.last_frame_sec
        and timeline.layers["scenes"].status == timeline.layers["motion"].status == "complete"
        and timeline.layers["black_frames"].status == "complete"
        and all(timeline.layers[name].status != "partial" for name in _VISUAL_LAYERS)
    )


class EvidenceService:
    """Read source evidence by path, or analyze it once under a per-profile file lock."""

    def __init__(self, cache_dir: Path):
        self.cache_dir = cache_dir

    def _key(self, source: Path, profile: AnalysisProfile) -> str:
        stat = source.stat()
        identity = [stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns]
        identity += [EVIDENCE_SCHEMA_VERSION, ANALYZER_VERSION, scene_version, cv2.__version__, profile.model_dump()]
        return hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()

    def cache_path(self, source: Path, profile: AnalysisProfile = AnalysisProfile()) -> Path:
        return self.cache_dir / f"{self._key(source, profile)}.json"

    def _read(self, path: Path) -> EvidenceTimeline | None:
        try:
            envelope = json.loads(path.read_bytes())
            payload = envelope["timeline"].encode()
            if hashlib.sha256(payload).hexdigest() != envelope["sha256"]:
                return None
            timeline = EvidenceTimeline.model_validate_json(payload)
            if timeline.cache_key == path.stem and timeline.analyzer_version == ANALYZER_VERSION and _cacheable(timeline):
                return timeline
        except (ValueError, KeyError, AttributeError, TypeError, OSError):
            pass
        return None

    def get(self, source: Path, profile: AnalysisProfile = AnalysisProfile()) -> EvidenceTimeline | None:
        """Read valid cached evidence without starting a decoder."""
        try:
            return self._read(self.cache_path(source, profile))
        except OSError:
            return None

    def ensure(self, source: Path, profile: AnalysisProfile = AnalysisProfile()) -> EvidenceTimeline:
        source = source.resolve()
        path = self.cache_path(source, profile)
        if (cached := self._read(path)) is not None:
            return cached
        path.parent.mkdir(parents=True, exist_ok=True)
        with FileLock(str(path.with_suffix(".lock")), timeout=30):
            # Source may have changed while waiting for another reader.
            if self.cache_path(source, profile) != path:
                raise OSError("Source changed before evidence analysis")
            if (cached := self._read(path)) is not None:
                return cached
            timeline = _analyze(source, profile, path.stem)
            if self.cache_path(source, profile) != path:
                raise OSError("Source changed during evidence analysis")
            if _cacheable(timeline):
                payload = timeline.model_dump_json()
                with staged_file(path.parent, ".json") as stage:
                    stage.write_text(json.dumps({
                        "sha256": hashlib.sha256(payload.encode()).hexdigest(), "timeline": payload,
                    }), encoding="utf-8")
                    stage.replace(path)
            return timeline
