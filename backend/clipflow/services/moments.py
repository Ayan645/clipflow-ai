from __future__ import annotations

import hashlib
import json
import logging
from pathlib import Path
import re
from typing import Any, Callable
import wave

import numpy as np
from pydantic import BaseModel, Field
from sqlalchemy import select

from clipflow.config import Settings
from clipflow.services.ingestion import staged_file
from clipflow.core.secrets import SecretStore
from clipflow.db.database import DatabaseManager
from clipflow.db.models import Campaign, MomentCandidate, SourceMedia, TranscriptSegment

logger = logging.getLogger("clipflow.moments")


class _GeminiCandidateItem(BaseModel):
    start_sec: float
    end_sec: float
    category: str = Field(description="One of: story, surprising_fact, emotional, debate, hook")
    hook_line: str
    suggested_title: str
    why_it_works: str
    verbatim_opening_quote: str
    standalone_score: float = Field(ge=0.0, le=100.0)
    retention_score: float = Field(ge=0.0, le=100.0)
    campaign_relevance_score: float = Field(ge=0.0, le=100.0)


class _GeminiCandidateResponse(BaseModel):
    candidates: list[_GeminiCandidateItem]


def detect_scenes_cached(
    video_path: Path,
    cache_path: Path,
    threshold: float = 27.0,
) -> list[float]:
    """Detect visual shot boundaries using PySceneDetect and cache cut timestamps."""
    if cache_path.exists():
        try:
            data = json.loads(cache_path.read_text(encoding="utf-8"))
            if isinstance(data, list):
                return [float(x) for x in data]
        except Exception:
            pass

    from scenedetect import ContentDetector, SceneManager, open_video

    video = open_video(str(video_path))
    scene_manager = SceneManager()
    scene_manager.auto_downscale = True
    scene_manager.add_detector(ContentDetector(threshold=threshold))
    scene_manager.detect_scenes(video=video, show_progress=False)
    scene_list = scene_manager.get_scene_list()

    # Record cut boundary timestamps (skip t=0.0)
    cuts: list[float] = []
    for start_time, _end_time in scene_list:
        sec = round(float(start_time.seconds), 3)
        if sec > 0.2:
            cuts.append(sec)

    cache_path.parent.mkdir(parents=True, exist_ok=True)
    with staged_file(cache_path.parent, ".json") as stage:
        stage.write_text(json.dumps(cuts), encoding="utf-8")
        stage.replace(cache_path)
    return cuts


def compute_wav_energy_bins(wav_path: Path | None, bin_sec: float = 0.5) -> list[float]:
    """Compute normalized 0..1 RMS audio energy per time bin using lightweight streaming reads."""
    if wav_path is None or not wav_path.exists():
        return []
    bins: list[float] = []
    with wave.open(str(wav_path), "rb") as wf:
        rate = wf.getframerate()
        channels = wf.getnchannels()
        frames_per_bin = max(1, int(rate * bin_sec))
        while True:
            raw = wf.readframes(frames_per_bin)
            if not raw:
                break
            samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32)
            if channels > 1:
                samples = samples.reshape(-1, channels).mean(axis=1)
            if samples.size == 0:
                continue
            rms = float(np.sqrt(np.mean(np.square(samples))) / 32768.0)
            bins.append(rms)
    if not bins:
        return []
    peak = max(bins) or 1.0
    return [round(min(1.0, b / peak), 4) for b in bins]


def _flatten_words(segments: list[TranscriptSegment]) -> list[dict[str, Any]]:
    words: list[dict[str, Any]] = []
    for seg in segments:
        seg_words = json.loads(seg.words_json or "[]")
        if seg_words:
            for w in seg_words:
                words.append(
                    {
                        "word": str(w.get("word", "")).strip(),
                        "start": float(w.get("start", seg.start_sec)),
                        "end": float(w.get("end", seg.end_sec)),
                    }
                )
        elif seg.text.strip():
            tokens = seg.text.strip().split()
            span = max(0.1, seg.end_sec - seg.start_sec)
            step = span / max(1, len(tokens))
            for idx, tok in enumerate(tokens):
                words.append(
                    {
                        "word": tok,
                        "start": seg.start_sec + idx * step,
                        "end": seg.start_sec + (idx + 1) * step,
                    }
                )
    return words


def reconstruct_verbatim_transcript(
    words: list[dict[str, Any]],
    start_sec: float,
    end_sec: float,
) -> tuple[str, float, float]:
    """Return strictly verbatim Whisper words inside [start_sec, end_sec] and snapped boundaries."""
    selected = [
        w for w in words
        if w["end"] > start_sec + 0.05 and w["start"] < end_sec - 0.05 and w["word"]
    ]
    if not selected:
        return "", start_sec, end_sec
    snapped_start = max(0.0, float(selected[0]["start"]))
    snapped_end = max(snapped_start + 1.0, float(selected[-1]["end"]))
    text = " ".join(w["word"] for w in selected).strip()
    return text, round(snapped_start, 3), round(snapped_end, 3)


def verify_quote_grounding(quote: str, transcript_window: str) -> bool:
    """Confirm AI-cited quote genuinely appears in the local transcript (anti-fabrication check)."""
    def tokens(text):
        return " ".join(re.findall(r"\w+", text.casefold()))
    query = tokens(quote)
    return bool(query) and f" {query} " in f" {tokens(transcript_window)} "



class MomentDetectionService:
    """Module 3: Transcript + PySceneDetect + Gemini/Heuristic 20-60s moment extraction."""

    def __init__(self, db: DatabaseManager, settings: Settings, secrets: SecretStore) -> None:
        self.db = db
        self.settings = settings
        self.secrets = secrets

    def list_moments(
        self,
        source_id: int | None = None,
        campaign_id: int | None = None,
    ) -> list[dict[str, Any]]:
        with self.db.session() as session:
            stmt = select(MomentCandidate).order_by(MomentCandidate.composite_score.desc(), MomentCandidate.id.desc())
            if source_id is not None:
                stmt = stmt.where(MomentCandidate.source_id == source_id)
            if campaign_id is not None:
                stmt = stmt.where(MomentCandidate.campaign_id == campaign_id)
            rows = session.scalars(stmt).all()
            return [self.serialize_moment(r) for r in rows]

    @staticmethod
    def serialize_moment(m: MomentCandidate) -> dict[str, Any]:
        return {
            "id": m.id,
            "source_id": m.source_id,
            "campaign_id": m.campaign_id,
            "start_sec": m.start_sec,
            "end_sec": m.end_sec,
            "duration_sec": m.duration_sec,
            "category": m.category,
            "hook_line": m.hook_line,
            "suggested_title": m.suggested_title,
            "why_it_works": m.why_it_works,
            "verbatim_transcript": m.verbatim_transcript,
            "standalone_score": m.standalone_score,
            "retention_score": m.retention_score,
            "campaign_relevance_score": m.campaign_relevance_score,
            "composite_score": m.composite_score,
            "analysis_method": m.analysis_method,
            "grounding_verified": m.grounding_verified,
            "scene_boundaries": json.loads(m.scene_boundaries_json or "[]"),
            "status": m.status,
            "created_at": m.created_at.isoformat(),
        }

    def _analyze_with_gemini(
        self,
        api_key: str,
        segments: list[TranscriptSegment],
        scene_cuts: list[float],
        campaign: Campaign | None,
        min_dur: int,
        max_dur: int,
        max_candidates: int,
    ) -> list[dict[str, Any]]:
        from google import genai
        from google.genai import types

        transcript_lines = [
            f"[{seg.start_sec:.2f}s -> {seg.end_sec:.2f}s] {seg.text.strip()}"
            for seg in segments
            if seg.text.strip()
        ]
        # Chunk safely for very long videos (keeps token cost & RAM predictable)
        joined_transcript = "\n".join(transcript_lines)[:48000]

        campaign_context = "General high-retention short-form campaign."
        if campaign is not None:
            forbidden = json.loads(campaign.forbidden_words_json or "[]")
            campaign_context = (
                f"Campaign: {campaign.title} (Brand: {campaign.brand_name}, Platform: {campaign.platform})\n"
                f"Eligibility/Brief: {campaign.eligibility_requirements}\n"
                f"Footage rules: {campaign.footage_rules}\n"
                f"Editing rules: {campaign.editing_rules}\n"
                f"Forbidden topics/words: {', '.join(forbidden) or 'None'}"
            )

        prompt = f"""You are a senior short-form clipping producer for ClipFlow AI.
Analyze the timestamped transcript below and find up to {max_candidates} self-contained clip candidates between {min_dur} and {max_dur} seconds long.

Look specifically for:
- compelling stories with setup and payoff
- surprising facts or counter-intuitive claims
- emotional moments
- sharp debates or strong contrasting takes
- strong opening hooks (first 3 seconds grab attention immediately)

STRICT INTEGRITY RULES:
1. NEVER fabricate quotes, extrapolate claims not spoken, or alter wording.
2. `verbatim_opening_quote` MUST be copied verbatim from the transcript near `start_sec`.
3. `start_sec` and `end_sec` MUST align with natural spoken sentence boundaries and duration MUST be between {min_dur}s and {max_dur}s.
4. Score honestly from 0 to 100 on `standalone_score`, `retention_score`, and `campaign_relevance_score`.

CAMPAIGN CONTEXT:
{campaign_context}

DETECTED VISUAL SCENE CUTS (seconds):
{json.dumps(scene_cuts[:120])}

TIMESTAMPED TRANSCRIPT:
{joined_transcript}
"""
        digest = hashlib.sha256((self.settings.gemini_model + prompt).encode()).hexdigest()
        cache = self.settings.scene_cache_dir / f"highlight-v1-{digest}.json"
        if cache.exists():
            try:
                parsed = _GeminiCandidateResponse.model_validate_json(cache.read_bytes())
                return [item.model_dump() for item in parsed.candidates]
            except ValueError:
                pass
        with genai.Client(api_key=api_key) as client:
            response = client.models.generate_content(
                model=self.settings.gemini_model,
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=_GeminiCandidateResponse,
                    temperature=0.2,
                ),
            )
        parsed = _GeminiCandidateResponse.model_validate_json(response.text)
        with staged_file(cache.parent, ".json") as stage:
            stage.write_text(parsed.model_dump_json(), encoding="utf-8")
            stage.replace(cache)
        return [item.model_dump() for item in parsed.candidates]

    def _analyze_local_heuristic(
        self,
        segments: list[TranscriptSegment],
        energy_bins: list[float],
        campaign: Campaign | None,
        min_dur: int,
        max_dur: int,
        max_candidates: int,
    ) -> list[dict[str, Any]]:
        if not segments:
            return []

        hook_cues = (
            "why", "how", "secret", "mistake", "never", "always", "truth", "actually",
            "nobody", "stop", "biggest", "shocking", "million", "percent", "%", "?", "!",
        )
        debate_cues = ("disagree", "wrong", "problem", "versus", "argue", "myth", "debate", "but ")
        story_cues = ("remember", "happened", "story", "years ago", "when i", "started", "finally")
        emotion_cues = ("crazy", "insane", "heartbreaking", "proud", "terrified", "love", "hate", "honestly")

        campaign_keywords: set[str] = set()
        forbidden_words: set[str] = set()
        if campaign is not None:
            text_blob = f"{campaign.title} {campaign.brand_name} {campaign.eligibility_requirements} {campaign.footage_rules}".lower()
            campaign_keywords = {w for w in re.findall(r"[a-z0-9]{4,}", text_blob)}
            forbidden_words = {str(w).lower() for w in json.loads(campaign.forbidden_words_json or "[]")}

        windows: list[dict[str, Any]] = []
        n = len(segments)
        used_ranges: list[tuple[float, float]] = []

        for i in range(n):
            w_start = float(segments[i].start_sec)
            collected: list[TranscriptSegment] = []
            for j in range(i, n):
                collected.append(segments[j])
                dur = float(segments[j].end_sec) - w_start
                if dur < min_dur:
                    continue
                if dur > max_dur:
                    break

                w_end = float(segments[j].end_sec)
                full_text = " ".join(s.text.strip() for s in collected).strip()
                lower_text = full_text.lower()
                if any(fw in lower_text for fw in forbidden_words if fw):
                    continue

                first_text = collected[0].text.strip().lower()
                last_char = collected[-1].text.strip()[-1:] if collected[-1].text.strip() else ""

                hook_hits = sum(1 for cue in hook_cues if cue in first_text)
                num_hits = len(re.findall(r"\b\d+(?:\.\d+)?%?\b", full_text))
                debate_hits = sum(1 for cue in debate_cues if cue in lower_text)
                story_hits = sum(1 for cue in story_cues if cue in lower_text)
                emotion_hits = sum(1 for cue in emotion_cues if cue in lower_text)

                category = "hook"
                if debate_hits >= max(story_hits, emotion_hits, 1):
                    category = "debate"
                elif story_hits >= max(emotion_hits, 1):
                    category = "story"
                elif emotion_hits >= 1:
                    category = "emotional"
                elif num_hits >= 2:
                    category = "surprising_fact"

                # Energy boost from cached 0.5s WAV RMS
                energy_score = 50.0
                if energy_bins:
                    b0 = max(0, int(w_start / 0.5))
                    b1 = min(len(energy_bins), max(b0 + 1, int(w_end / 0.5)))
                    slice_bins = energy_bins[b0:b1]
                    if slice_bins:
                        energy_score = min(98.0, 40.0 + (max(slice_bins) * 35.0) + (float(np.std(slice_bins)) * 45.0))

                standalone = 62.0 + (15.0 if last_char in ".!?" else 0.0) + (8.0 if 25 <= dur <= 50 else 0.0)
                if first_text.startswith(("and ", "so ", "but ")):
                    standalone -= 12.0
                retention = min(96.0, 52.0 + hook_hits * 9.0 + num_hits * 4.0 + (energy_score - 50.0) * 0.4)

                relevance = 72.0
                if campaign_keywords:
                    tokens = set(re.findall(r"[a-z0-9]{4,}", lower_text))
                    overlap = len(tokens & campaign_keywords)
                    relevance = min(98.0, 55.0 + overlap * 7.5)

                composite = round(0.35 * standalone + 0.35 * retention + 0.30 * relevance, 2)
                opening_words = " ".join(collected[0].text.strip().split()[:10])
                windows.append(
                    {
                        "start_sec": w_start,
                        "end_sec": w_end,
                        "category": category,
                        "hook_line": opening_words,
                        "suggested_title": f"{category.replace('_', ' ').title()}: {opening_words[:55]}",
                        "why_it_works": f"Heuristic match ({category}, hook_cues={hook_hits}, energy={energy_score:.0f}/100, clean_ending={last_char in '.!?'}).",
                        "verbatim_opening_quote": opening_words,
                        "standalone_score": round(min(100.0, max(0.0, standalone)), 1),
                        "retention_score": round(min(100.0, max(0.0, retention)), 1),
                        "campaign_relevance_score": round(min(100.0, max(0.0, relevance)), 1),
                        "_score": composite,
                    }
                )

        # Deduplicate overlapping windows greedily by highest score
        windows.sort(key=lambda w: w["_score"], reverse=True)
        chosen: list[dict[str, Any]] = []
        for w in windows:
            overlaps = any(
                min(w["end_sec"], e) - max(w["start_sec"], s) > 8.0
                for s, e in used_ranges
            )
            if overlaps:
                continue
            used_ranges.append((w["start_sec"], w["end_sec"]))
            chosen.append(w)
            if len(chosen) >= max_candidates:
                break
        return chosen

    def detect_moments(
        self,
        source_id: int,
        *,
        campaign_id: int | None = None,
        min_duration_sec: int | None = None,
        max_duration_sec: int | None = None,
        max_candidates: int = 8,
        use_gemini: bool = True,
        progress_cb: Callable[[float, str], None] | None = None,
    ) -> dict[str, Any]:
        with self.db.session() as session:
            src = session.get(SourceMedia, source_id)
            if not src:
                raise KeyError(f"Source {source_id} not found.")
            segments = session.scalars(
                select(TranscriptSegment)
                .where(TranscriptSegment.source_id == source_id)
                .order_by(TranscriptSegment.segment_index.asc())
            ).all()
            campaign = session.get(Campaign, campaign_id) if campaign_id else None
            video_path = Path(src.managed_path)
            sha256 = src.file_sha256
            wav_path = Path(src.audio_wav_path) if src.audio_wav_path else None
            duration_sec = float(src.duration_sec or 0.0)

        if not segments and src.transcription_status == "completed":
            return {"source_id": source_id, "campaign_id": campaign_id, "analysis_method": "no_speech", "scene_cuts_count": 0, "created_moment_ids": []}
        if not segments:
            raise ValueError("Source has no transcript segments yet. Run transcription before detecting moments.")

        min_dur = min_duration_sec or (campaign.min_clip_duration_sec if campaign else 20)
        max_dur = max_duration_sec or (campaign.max_clip_duration_sec if campaign else 60)
        min_dur = max(5, min_dur)
        max_dur = max(min_dur + 2, min(180, max_dur))

        # If source itself is shorter than min_dur, adapt cleanly rather than returning empty
        if 0 < duration_sec < min_dur:
            min_dur = max(3, int(duration_sec * 0.6))

        if progress_cb:
            progress_cb(15.0, "detecting_scenes_pyscenedetect")

        scene_cache = self.settings.scene_cache_dir / f"{sha256}.scenes.json"
        scene_cuts = detect_scenes_cached(video_path, scene_cache)

        with self.db.session() as session:
            src = session.get(SourceMedia, source_id)
            if src:
                src.scene_cache_path = str(scene_cache)

        if progress_cb:
            progress_cb(40.0, "analyzing_audio_energy")
        energy_bins = compute_wav_energy_bins(wav_path, bin_sec=0.5)

        words = _flatten_words(segments)
        gemini_key = self.secrets.get_secret("gemini_api_key") if use_gemini else None

        analysis_method = "local_heuristic"
        raw_candidates: list[dict[str, Any]] = []

        if gemini_key:
            if progress_cb:
                progress_cb(60.0, "analyzing_highlights_gemini_api")
            try:
                raw_candidates = self._analyze_with_gemini(
                    gemini_key, segments, scene_cuts, campaign, min_dur, max_dur, max_candidates
                )
                analysis_method = "gemini_api"
            except Exception as exc:
                logger.warning("Gemini highlight analysis failed (%s); falling back to local heuristic.", exc)

        if not raw_candidates:
            if progress_cb:
                progress_cb(65.0, "analyzing_highlights_local_heuristic")
            raw_candidates = self._analyze_local_heuristic(
                segments, energy_bins, campaign, min_dur, max_dur, max_candidates
            )
            analysis_method = "local_heuristic"

        if progress_cb:
            progress_cb(85.0, "verifying_verbatim_grounding")

        saved_ids: list[int] = []
        with self.db.session(immediate=True) as session:
            for item in raw_candidates[:max_candidates]:
                req_start = max(0.0, float(item["start_sec"]))
                req_end = min(duration_sec or float(item["end_sec"]), float(item["end_sec"]))
                if req_end - req_start < min_dur:
                    req_end = min(duration_sec or (req_start + min_dur), req_start + min_dur)
                if req_end - req_start > max_dur:
                    req_end = req_start + max_dur

                verbatim_text, snapped_start, snapped_end = reconstruct_verbatim_transcript(words, req_start, req_end)
                if not verbatim_text:
                    continue

                # Ensure duration remains bounded after snapping
                if snapped_end - snapped_start > max_dur:
                    snapped_end = round(snapped_start + max_dur, 3)
                    verbatim_text, snapped_start, snapped_end = reconstruct_verbatim_transcript(
                        words, snapped_start, snapped_end
                    )

                dur = round(snapped_end - snapped_start, 3)
                if dur < max(3.0, min_dur * 0.8):
                    continue

                quote = str(item.get("verbatim_opening_quote") or "")
                window_context, _, _ = reconstruct_verbatim_transcript(
                    words, max(0.0, snapped_start - 2.0), snapped_end + 2.0
                )
                grounded = verify_quote_grounding(quote, window_context)
                if analysis_method == "gemini_api" and not grounded:
                    continue
                existing = session.scalar(select(MomentCandidate).where(
                    MomentCandidate.source_id == source_id, MomentCandidate.campaign_id == campaign_id,
                    MomentCandidate.start_sec == snapped_start, MomentCandidate.end_sec == snapped_end,
                    MomentCandidate.analysis_method == analysis_method,
                    MomentCandidate.verbatim_transcript == verbatim_text,
                ))
                if existing is not None:
                    saved_ids.append(existing.id)
                    continue

                standalone = float(item.get("standalone_score", 70.0))
                retention = float(item.get("retention_score", 70.0))
                relevance = float(item.get("campaign_relevance_score", 70.0))
                composite = round(0.35 * standalone + 0.35 * retention + 0.30 * relevance, 2)

                cuts_inside = [c for c in scene_cuts if snapped_start < c < snapped_end]
                candidate = MomentCandidate(
                    source_id=source_id,
                    campaign_id=campaign_id,
                    start_sec=snapped_start,
                    end_sec=snapped_end,
                    duration_sec=dur,
                    category=str(item.get("category") or "hook")[:64],
                    hook_line=str(item.get("hook_line") or verbatim_text[:120]),
                    suggested_title=str(item.get("suggested_title") or verbatim_text[:80])[:255],
                    why_it_works=str(item.get("why_it_works") or ""),
                    verbatim_transcript=verbatim_text,
                    standalone_score=standalone,
                    retention_score=retention,
                    campaign_relevance_score=relevance,
                    composite_score=composite,
                    analysis_method=analysis_method,
                    grounding_verified=grounded,
                    scene_boundaries_json=json.dumps(cuts_inside),
                    status="candidate",
                )
                session.add(candidate)
                session.flush()
                saved_ids.append(candidate.id)

        if progress_cb:
            progress_cb(100.0, "moments_ready")

        return {
            "source_id": source_id,
            "campaign_id": campaign_id,
            "analysis_method": analysis_method,
            "scene_cuts_count": len(scene_cuts),
            "created_moment_ids": saved_ids,
        }
