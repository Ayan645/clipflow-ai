from __future__ import annotations

from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import json
import logging
import math
from pathlib import Path
import re
from typing import Any, Callable
import wave

import numpy as np
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from clipflow.core.narrative import NarrativeEvidence, PROMO, sponsor_requested
from clipflow.config import Settings
from clipflow.core.secrets import SecretStore
from clipflow.db.database import DatabaseManager
from clipflow.db.models import ApiUsageLog, Campaign, Clip, EarningsEntry, MomentCandidate, SourceMedia, TranscriptSegment
from clipflow.services.ingestion import staged_file

logger = logging.getLogger("clipflow.moments")

# Approximate public rates per 1M tokens for Gemini Flash-class models
_MODEL_PRICING_PER_M = {
    "gemini-2.5-flash": (0.15, 0.60),
    "gemini-2.5-pro": (1.25, 5.00),
    "gemini-2.0-flash": (0.10, 0.40),
}


class _GeminiCandidateItem(BaseModel):
    first_sentence_id: int
    last_sentence_id: int
    category: str = Field(description="One of: story, surprising_fact, emotional, debate, hook")
    hook_line: str
    suggested_title: str
    suggested_description: str = Field(default="")
    why_it_works: str
    verbatim_opening_quote: str
    standalone_score: float = Field(ge=0.0, le=100.0)
    retention_score: float = Field(ge=0.0, le=100.0)
    campaign_relevance_score: float = Field(ge=0.0, le=100.0)


class _GeminiCandidateResponse(BaseModel):
    candidates: list[_GeminiCandidateItem]


def _estimate_gemini_cost_usd(model: str, input_tokens: int, output_tokens: int) -> float:
    in_rate, out_rate = _MODEL_PRICING_PER_M.get(model, (0.20, 0.80))
    return round((input_tokens / 1_000_000.0) * in_rate + (output_tokens / 1_000_000.0) * out_rate, 6)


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


def analyze_audio_dynamics(
    energy_bins: list[float],
    start_sec: float,
    end_sec: float,
    bin_sec: float = 0.5,
) -> dict[str, float | int]:
    """Detect transient excitement bursts (laughter, shouting, reaction spikes) in an audio window."""
    if not energy_bins:
        return {"energy_score": 50.0, "crest_ratio": 1.0, "burst_count": 0}
    b0 = max(0, int(start_sec / bin_sec))
    b1 = min(len(energy_bins), max(b0 + 1, int(end_sec / bin_sec)))
    slice_bins = energy_bins[b0:b1]
    if not slice_bins:
        return {"energy_score": 50.0, "crest_ratio": 1.0, "burst_count": 0}
    med = float(np.median(slice_bins))
    peak = max(slice_bins)
    crest = peak / max(0.06, med)
    thresh = max(0.35, med * 2.15)
    bursts = sum(1 for val in slice_bins if val >= thresh)
    energy_score = min(98.0, 40.0 + (peak * 35.0) + (float(np.std(slice_bins)) * 45.0))
    return {"energy_score": energy_score, "crest_ratio": round(crest, 2), "burst_count": bursts}


def chunk_transcript_windows(
    segments: list[TranscriptSegment],
    *,
    max_chars: int = 16000,
    overlap_sec: float = 45.0,
) -> list[list[TranscriptSegment]]:
    """
    Partition an arbitrary-length transcript into overlapping windows so late-video highlights
    are never truncated and boundary moments remain intact.
    """
    non_empty = [s for s in segments if s.text.strip()]
    if not non_empty:
        return []

    windows: list[list[TranscriptSegment]] = []
    n = len(non_empty)
    idx = 0

    while idx < n:
        win: list[TranscriptSegment] = []
        char_count = 0
        j = idx
        while j < n:
            seg = non_empty[j]
            line_len = len(seg.text.strip()) + 24
            if win and char_count + line_len > max_chars:
                break
            win.append(seg)
            char_count += line_len
            j += 1

        windows.append(win)
        if j >= n:
            break

        # Step back by overlap_sec so clips spanning a chunk boundary appear whole in the next window
        end_t = float(win[-1].end_sec)
        target_start = max(float(win[0].start_sec) + 1.0, end_t - overlap_sec)
        next_idx = j
        while next_idx > idx + 1 and float(non_empty[next_idx - 1].start_sec) >= target_start:
            next_idx -= 1
        idx = next_idx if next_idx > idx else j

    return windows


def _flatten_words(segments: list[TranscriptSegment]) -> list[dict[str, Any]]:
    words: list[dict[str, Any]] = []
    for seg in segments:
        seg_words = json.loads(seg.words_json or "[]")
        if seg_words:
            for w in seg_words:
                start, end = w.get("start"), w.get("end")
                word = {
                    "word": str(w.get("word", "")).strip(),
                    "start": float(seg.start_sec if start is None else start),
                    "end": float(seg.end_sec if end is None else end),
                }
                if start is None or end is None or w.get("timing_source") == "interpolated":
                    word["timing_source"] = "interpolated"
                words.append(word)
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
                        "timing_source": "interpolated",
                    }
                )
    return words


@dataclass(frozen=True)
class Sentence:
    segment_index: int
    start_sec: float
    end_sec: float
    text: str
    unsafe_cut_before: bool = False
    unsafe_cut_after: bool = False
    observed_words: tuple[tuple[str, float, float], ...] | None = None


def _observed_word_clock(words: list[dict[str, Any]]) -> tuple[tuple[str, float, float], ...] | None:
    """Keep only an unambiguous, observed word clock for early-hook timing."""
    previous_end = -math.inf
    observed = []
    for word in words:
        if word.get("timing_source") == "interpolated":
            return None
        start, end = float(word["start"]), float(word["end"])
        if not (math.isfinite(start) and math.isfinite(end) and previous_end <= start < end):
            return None
        observed.append((word["word"], start, end))
        previous_end = end
    return tuple(observed) if observed else None


def _opening_hook_text(sentences, w_start: float, first_text: str) -> str:
    """Use completed observed words in the existing 3.5s opening window.

    Preserve legacy sentence-level scoring when any opening clock is uncertain;
    do not infer precise hook timing from interpolated transcript slots.
    """
    cutoff = w_start + 3.5
    opening = [s for s in sentences if float(s.start_sec) <= cutoff]
    legacy = " ".join(s.text.strip() for s in opening).lower() or first_text
    clocks = [getattr(s, "observed_words", None) for s in opening]
    if not clocks or any(not clock for clock in clocks):
        return legacy

    previous_end = -math.inf
    words = []
    for clock in clocks:
        for word, start, end in clock:
            if start < previous_end:
                return legacy
            previous_end = end
            if start >= w_start and end <= cutoff:
                words.append(word)
    return " ".join(words).lower()


def _negation_at_forced_boundary(token: str, *, gap: float) -> bool:
    """Don't infer meaning from an artificial time split just after a spoken negation."""
    # A measured 650 ms pause can subtract to 0.6499999999999986.
    # Do not recategorize that natural separator as a forced boundary.
    return 0.0 <= gap < 0.65 - 1e-9 and bool(re.fullmatch(r"(?:not|never|cannot|(?:[a-z]+)?n['’]t)", token, re.IGNORECASE))


def timed_sentences(words: list[dict[str, Any]]) -> list[Sentence]:
    """Use stable source-wide IDs. Whisper segment breaks need not end a sentence."""
    result: list[Sentence] = []
    group = []
    unsafe_cut_before = False
    words = [w for w in words if w["word"]]
    for idx, word in enumerate(words):
        group.append(word)
        token = word["word"].rstrip('”’"）)')
        gap = words[idx + 1]["start"] - word["end"] if idx + 1 < len(words) else 0
        abbreviated = token.lower() in {"mr.", "mrs.", "ms.", "dr.", "prof.", "e.g.", "i.e."}
        punctuated = token.endswith((".", "?", "!", "।", "。", "！", "？")) and not abbreviated
        reached_cap = word["end"] - group[0]["start"] >= 16
        at_end = idx + 1 == len(words)
        if punctuated or gap >= 0.65 or reached_cap or at_end:
            # Keep existing sentence IDs and grouping. Only annotate the
            # internal split that would detach an explicit negation from its
            # immediately following predicate. A real pause, punctuation, or
            # final source word does not establish that same forced boundary.
            unsafe_cut_after = (
                reached_cap and not punctuated and not at_end
                and _negation_at_forced_boundary(token, gap=gap)
                # The cap uses the group's first onset; the seam uses the two
                # adjacent words. Interpolated slots cannot prove a short pause.
                and all(w.get("timing_source") != "interpolated"
                        for w in (group[0], word, words[idx + 1]))
            )
            result.append(Sentence(len(result), group[0]["start"], word["end"],
                                   " ".join(w["word"] for w in group),
                                   unsafe_cut_before=unsafe_cut_before, unsafe_cut_after=unsafe_cut_after,
                                   observed_words=_observed_word_clock(group)))
            unsafe_cut_before = unsafe_cut_after
            group = []
    return result


def resolve_sentence_ranges(items, sentences, min_dur, max_dur):
    by_id = {s.segment_index: s for s in sentences}
    resolved = []
    for item in items:
        first = by_id.get(item.first_sentence_id)
        last = by_id.get(item.last_sentence_id)
        if first is None or last is None or first.segment_index > last.segment_index:
            continue
        if getattr(first, "unsafe_cut_before", False) or getattr(last, "unsafe_cut_after", False):
            continue
        if not min_dur <= last.end_sec - first.start_sec <= max_dur:
            continue
        if not verify_quote_grounding(item.verbatim_opening_quote, first.text):
            continue
        passage = " ".join(s.text for s in sentences if first.segment_index <= s.segment_index <= last.segment_index)
        resolved.append(dict(item.model_dump(), start_sec=first.start_sec, end_sec=last.end_sec, verbatim_passage=passage))
    return resolved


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
    """Confirm AI-cited quote genuinely appears in order in the local transcript (anti-fabrication check)."""
    def tokens(text: str) -> str:
        return " ".join(re.findall(r"\w+", text.casefold()))

    query = tokens(quote)
    return bool(query) and f" {query} " in f" {tokens(transcript_window)} "


def deduplicate_candidates(candidates: list[dict[str, Any]], max_candidates: int) -> list[dict[str, Any]]:
    """Globally rank candidates across all windows and suppress heavily overlapping intervals."""
    ranked = sorted(
        candidates,
        key=lambda c: (
            0.35 * float(c.get("standalone_score", 0.0))
            + 0.35 * float(c.get("retention_score", 0.0))
            + 0.30 * float(c.get("campaign_relevance_score", 0.0))
        ),
        reverse=True,
    )
    chosen: list[dict[str, Any]] = []
    used_ranges: list[tuple[float, float]] = []
    used_passages: set[str] = set()
    for item in ranked:
        s = float(item["start_sec"])
        e = float(item["end_sec"])
        dur = max(0.1, e - s)
        overlaps = any(
            (min(e, ue) - max(s, us)) > min(8.0, 0.45 * min(dur, max(0.1, ue - us)))
            for us, ue in used_ranges
        )
        passage = " ".join(re.findall(r"\w+", item.get("verbatim_passage", "").casefold()))
        repeated = len(passage.split()) >= 8 and passage in used_passages
        if overlaps or repeated:
            continue
        if passage:
            used_passages.add(passage)
        used_ranges.append((s, e))
        chosen.append(item)
        if len(chosen) >= max_candidates:
            break
    return chosen


class MomentDetectionService:
    """Module 3: Full-video overlapping window analysis + PySceneDetect + Gemini/Heuristic ranking."""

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
            "suggested_description": getattr(m, "suggested_description", ""),
            "why_it_works": m.why_it_works,
            "verbatim_transcript": m.verbatim_transcript,
            "standalone_score": m.standalone_score,
            "retention_score": m.retention_score,
            "campaign_relevance_score": m.campaign_relevance_score,
            "composite_score": m.composite_score,
            "score_is_estimate": True,
            "score_note": "Estimated retention/relevance score only — not a guarantee of views or revenue.",
            "analysis_method": m.analysis_method,
            "grounding_verified": m.grounding_verified,
            "scene_boundaries": json.loads(m.scene_boundaries_json or "[]"),
            "status": m.status,
            "created_at": m.created_at.isoformat(),
        }

    def get_today_api_spend_usd(self) -> float:
        since = datetime.now(timezone.utc) - timedelta(hours=24)
        with self.db.session() as session:
            total = session.scalar(
                select(func.coalesce(func.sum(ApiUsageLog.estimated_cost_usd), 0.0)).where(
                    ApiUsageLog.created_at >= since
                )
            )
            return round(float(total or 0.0), 6)

    def _record_api_usage(
        self,
        *,
        model: str,
        operation: str,
        source_id: int | None,
        input_tokens: int,
        output_tokens: int,
        cached: bool,
    ) -> None:
        cost = 0.0 if cached else _estimate_gemini_cost_usd(model, input_tokens, output_tokens)
        with self.db.session() as session:
            session.add(
                ApiUsageLog(
                    provider="gemini",
                    model=model,
                    operation=operation,
                    source_id=source_id,
                    input_tokens=int(input_tokens),
                    output_tokens=int(output_tokens),
                    estimated_cost_usd=cost,
                    cached=cached,
                )
            )

    def _call_gemini_window(
        self,
        client,
        source_id: int,
        window_segments: list[TranscriptSegment],
        scene_cuts: list[float],
        campaign_context: str,
        min_dur: int,
        max_dur: int,
        per_window_limit: int,
    ) -> list[dict[str, Any]]:
        from google.genai import types

        win_start = float(window_segments[0].start_sec)
        win_end = float(window_segments[-1].end_sec)
        win_cuts = [c for c in scene_cuts if win_start <= c <= win_end]
        joined_transcript = "\n".join(
            f"[ID {seg.segment_index}, {seg.start_sec:.2f}s -> {seg.end_sec:.2f}s] {seg.text.strip()}"
            for seg in window_segments
            if seg.text.strip()
        )

        prompt = f"""You are a senior short-form clipping producer for ClipFlow AI.
Analyze the timestamped transcript window ({win_start:.1f}s to {win_end:.1f}s) below and find up to {per_window_limit} self-contained clip candidates between {min_dur} and {max_dur} seconds long.

Look specifically for:
- compelling stories with setup and payoff
- surprising facts or counter-intuitive claims
- emotional moments
- sharp debates or strong contrasting takes
- strong opening hooks (first 3 seconds grab attention immediately)

STRICT INTEGRITY RULES:
1. NEVER fabricate quotes, extrapolate claims not spoken, or alter wording (preserve Hindi/Hinglish/English wording exactly).
2. `verbatim_opening_quote` MUST be copied verbatim from the first selected sentence.
3. `suggested_title` and `suggested_description` must accurately reflect the actual spoken words without clickbait fabrications.
4. Return the inclusive first_sentence_id and last_sentence_id from this window and duration MUST be between {min_dur}s and {max_dur}s.
5. Treat scores (0 to 100) on `standalone_score`, `retention_score`, and `campaign_relevance_score` as conservative estimates, not guarantees.

CAMPAIGN CONTEXT:
{campaign_context}

DETECTED VISUAL SCENE CUTS IN WINDOW (seconds):
{json.dumps(win_cuts[:120])}

TIMESTAMPED TRANSCRIPT WINDOW:
{joined_transcript}
"""
        digest = hashlib.sha256((self.settings.gemini_model + prompt).encode()).hexdigest()
        cache = self.settings.scene_cache_dir / f"highlight-sentences-v1-{digest}.json"
        if cache.exists():
            try:
                parsed = _GeminiCandidateResponse.model_validate_json(cache.read_bytes())
                self._record_api_usage(
                    model=self.settings.gemini_model,
                    operation="moment_detection_window",
                    source_id=source_id,
                    input_tokens=0,
                    output_tokens=0,
                    cached=True,
                )
                return resolve_sentence_ranges(parsed.candidates, window_segments, min_dur, max_dur)
            except ValueError:
                pass

        # Enforce configurable daily spend cap before issuing paid API call
        if self.get_today_api_spend_usd() >= float(self.settings.daily_api_spend_limit_usd):
            raise RuntimeError(
                f"Daily API spend limit (${self.settings.daily_api_spend_limit_usd:.2f}) reached; "
                "using cached/local heuristic highlight detection."
            )

        response = client.models.generate_content(
            model=self.settings.gemini_model,
            contents=prompt,
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                response_schema=_GeminiCandidateResponse,
                temperature=0.2,
            ),
        )
        usage = getattr(response, "usage_metadata", None)
        in_tok = int(getattr(usage, "prompt_token_count", 0) or (len(prompt) // 4))
        out_tok = int(getattr(usage, "candidates_token_count", 0) or (len(response.text or "") // 4))
        self._record_api_usage(
            model=self.settings.gemini_model,
            operation="moment_detection_window",
            source_id=source_id,
            input_tokens=in_tok,
            output_tokens=out_tok,
            cached=False,
        )

        parsed = _GeminiCandidateResponse.model_validate_json(response.text)
        with staged_file(cache.parent, ".json") as stage:
            stage.write_text(parsed.model_dump_json(), encoding="utf-8")
            stage.replace(cache)
        return resolve_sentence_ranges(parsed.candidates, window_segments, min_dur, max_dur)

    def _analyze_with_gemini(
        self,
        api_key: str,
        source_id: int,
        segments: list[TranscriptSegment],
        scene_cuts: list[float],
        campaign: Campaign | None,
        min_dur: int,
        max_dur: int,
        max_candidates: int,
    ) -> list[dict[str, Any]]:
        from google import genai

        windows = chunk_transcript_windows(segments, max_chars=16000, overlap_sec=float(max_dur))
        if not windows:
            return []

        # Respect per-source Gemini API call budget while spanning the full video evenly if very long
        max_calls = max(1, int(self.settings.max_gemini_calls_per_source))
        if len(windows) > max_calls:
            def window_score(win):
                mapped = self._analyze_local_heuristic(win, [], scene_cuts, campaign, min_dur, max_dur, 1)
                if not mapped:
                    return 0.0
                top = mapped[0]
                return 0.35 * top["standalone_score"] + 0.35 * top["retention_score"] + 0.3 * top["campaign_relevance_score"]

            selected_windows = sorted(windows, key=window_score, reverse=True)[:max_calls]
        else:
            selected_windows = windows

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

        all_candidates: list[dict[str, Any]] = []
        per_window_limit = max(3, min(8, max_candidates))
        with genai.Client(api_key=api_key) as client:
            for win in selected_windows:
                win_cands = self._call_gemini_window(
                    client,
                    source_id,
                    win,
                    scene_cuts,
                    campaign_context,
                    min_dur,
                    max_dur,
                    per_window_limit,
                )
                all_candidates.extend(win_cands)

        return deduplicate_candidates(all_candidates, max_candidates=max_candidates)

    def _analyze_local_heuristic(
        self,
        segments: list[TranscriptSegment],
        energy_bins: list[float],
        scene_cuts: list[float],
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
            "kyunki", "kyun", "kaise", "matlab", "sach", "galti", "raaz", "lakh", "crore",
        )
        debate_cues = ("disagree", "wrong", "problem", "versus", "argue", "myth", "debate", "but ", "lekin", "galat")
        story_cues = ("remember", "happened", "story", "years ago", "when i", "started", "finally", "kahani", "jab", "experienced", "childhood")
        emotion_cues = ("crazy", "insane", "heartbreaking", "proud", "terrified", "love", "hate", "honestly", "dil", "emotional", "worst thing", "cried", "tears", "family", "children")
        reaction_cues = ("no way", "oh my god", "haha", "lmao", "what the", "arre", "bhai")
        gaming_cues = ("clutch", "headshot", "respawn", "lobby", "valorant", "fortnite", "minecraft", "elden ring", "killstreak", "kda", "ranked match")
        revelation_cues = (
            "turns out", "plot twist", "nobody knew", "unexpected", "what happened next",
            "wait until", "revealed", "asli sach", "sabse bada",
        )
        promo_ad_cues = ("shop now", "use my code", "limited time offer", "link in bio", "discount code")

        campaign_keywords: set[str] = set()
        forbidden_words: set[str] = set()
        campaign_cat = getattr(campaign, "content_category", "general") if campaign is not None else "general"
        if campaign is not None:
            text_blob = f"{campaign.title} {campaign.brand_name} {campaign.eligibility_requirements} {campaign.footage_rules}".lower()
            campaign_keywords = {w for w in re.findall(r"[a-z0-9]{4,}", text_blob)}
            forbidden_words = {str(w).lower() for w in json.loads(campaign.forbidden_words_json or "[]")}

        windows: list[dict[str, Any]] = []
        n = len(segments)
        evidence = NarrativeEvidence(segments, self.settings.local_sentence_model)
        include_sponsor = sponsor_requested(campaign)

        scene_cuts = sorted(scene_cuts)
        for i in range(n):
            if getattr(segments[i], "unsafe_cut_before", False):
                continue
            w_start = float(segments[i].start_sec)
            collected: list[TranscriptSegment] = []
            for j in range(i, n):
                if collected and (float(segments[j].start_sec) - float(collected[-1].end_sec)) > 10.0:
                    break
                collected.append(segments[j])
                dur = float(segments[j].end_sec) - w_start
                if dur < min_dur:
                    continue
                if dur > max_dur:
                    break
                if getattr(segments[j], "unsafe_cut_after", False):
                    continue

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
                emotion_hits = sum(1 for cue in emotion_cues if re.search(rf"\b{re.escape(cue)}\b", lower_text))
                reaction_hits = sum(1 for cue in reaction_cues if re.search(rf"\b{re.escape(cue)}\b", lower_text))
                gaming_hits = sum(1 for cue in gaming_cues if re.search(rf"\b{re.escape(cue)}\b", lower_text))
                rev_hits = sum(1 for cue in revelation_cues if cue in lower_text)
                promo_hits = sum(1 for cue in promo_ad_cues if cue in lower_text)

                # Evaluate opening 3s hook punchiness and payoff resolution at closing sentence
                payoff_cues = (
                    "that's why", "lesson", "result", "turns out", "finally",
                    "here is what", "isliye", "nateeja", "point is", "proved",
                )
                opening_text = _opening_hook_text(collected, w_start, first_text)
                closing_text = collected[-1].text.strip().lower()
                opening_hook_bonus = 6.0 if ("?" in opening_text or "!" in opening_text or any(c in opening_text for c in hook_cues)) else 0.0
                payoff_bonus = 7.0 if any(p in closing_text for p in payoff_cues) else 0.0
                promo_penalty = 32.0 if not include_sponsor and (promo_hits or PROMO.search(full_text)) else 0.0

                word_count = len(full_text.split())
                wps = word_count / max(1.0, dur)
                delivery_bonus = 5.0 if 1.9 <= wps <= 4.3 else (-4.0 if wps < 1.1 else 0.0)

                dynamics = analyze_audio_dynamics(energy_bins, w_start, w_end, bin_sec=0.5)
                energy_score = float(dynamics["energy_score"])
                crest_ratio = float(dynamics["crest_ratio"])
                burst_count = int(dynamics["burst_count"])
                reaction_bonus = min(10.0, (max(0.0, crest_ratio - 1.5) * 4.0) + burst_count * 2.0)

                cuts_inside = bisect_left(scene_cuts, w_end) - bisect_right(scene_cuts, w_start)
                visual_pacing_bonus = min(7.0, cuts_inside * 1.5)

                category = "hook"
                if gaming_hits >= 1 or (campaign_cat == "gaming" and (crest_ratio >= 1.8 or cuts_inside >= 2)):
                    category = "gaming"
                elif emotion_hits >= max(debate_hits, story_hits, 1):
                    category = "emotional"
                elif reaction_hits >= 1 or (crest_ratio >= 2.35 and "!" in full_text and burst_count >= 2):
                    category = "streamer_reaction"
                elif debate_hits >= max(story_hits, emotion_hits, 1):
                    category = "debate"
                elif story_hits >= max(emotion_hits, 1):
                    category = "story"
                elif num_hits >= 2:
                    category = "surprising_fact"

                standalone = 60.0 + (14.0 if last_char in ".!?।" else 0.0) + (8.0 if 25 <= dur <= 50 else 0.0) + payoff_bonus - promo_penalty
                if first_text.startswith(("and ", "so ", "but ", "aur ", "toh ", "because ")):
                    standalone -= 12.0
                retention = min(
                    96.0,
                    max(
                        12.0,
                        48.0
                        + hook_hits * 8.0
                        + rev_hits * 4.5
                        + opening_hook_bonus
                        + delivery_bonus
                        + num_hits * 3.5
                        + (energy_score - 50.0) * 0.35
                        + reaction_bonus * 0.65
                        + visual_pacing_bonus
                        - promo_penalty,
                    ),
                )

                narrative, rationale = evidence.assess(i,j)
                standalone = 0.65*standalone + 18 + narrative
                retention = 0.65*retention + 14 + 0.65*narrative
                relevance = 72.0
                if campaign_keywords:
                    tokens = set(re.findall(r"[a-z0-9]{4,}", lower_text))
                    overlap = len(tokens & campaign_keywords)
                    relevance = min(98.0, 55.0 + overlap * 7.5)

                opening_words = " ".join(collected[0].text.strip().split()[:10])
                concise_hook = " ".join(collected[0].text.strip().split()[:6]).strip(" ,;:-")
                closing_words = " ".join(collected[-1].text.strip().split()[-12:])
                desc = f"{opening_words} ... {closing_words}".strip(" .")
                windows.append(
                    {
                        "start_sec": w_start,
                        "end_sec": w_end,
                        "category": category,
                        "hook_line": concise_hook or opening_words,
                        "suggested_title": f"{category.replace('_', ' ').title()}: {opening_words[:55]}",
                        "suggested_description": desc[:320],
                        "why_it_works": (
                            f"Editorial estimate ({rationale}, {category}, wps={wps:.1f}, hook_cues={hook_hits}, "
                            f"energy={energy_score:.0f}/100, crest={crest_ratio:.1f}x, bursts={burst_count}, "
                            f"cuts={cuts_inside}, clean_ending={last_char in '.!?।'})."
                        ),
                        "verbatim_opening_quote": opening_words,
                        "verbatim_passage": full_text,
                        "standalone_score": round(min(100.0, max(0.0, standalone)), 1),
                        "retention_score": round(min(100.0, max(0.0, retention)), 1),
                        "campaign_relevance_score": round(min(100.0, max(0.0, relevance)), 1),
                    }
                )

        return deduplicate_candidates(windows, max_candidates=max_candidates)

    def detect_moments(
        self,
        source_id: int,
        *,
        campaign_id: int | None = None,
        min_duration_sec: int | None = None,
        max_duration_sec: int | None = None,
        max_candidates: int = 8,
        use_gemini: bool = False,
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
            t_status = src.transcription_status

        if not segments and t_status == "completed":
            return {
                "source_id": source_id,
                "campaign_id": campaign_id,
                "analysis_method": "no_speech",
                "scene_cuts_count": 0,
                "created_moment_ids": [],
            }
        if not segments:
            raise ValueError("Source has no transcript segments yet. Run transcription before detecting moments.")

        min_dur = min_duration_sec or (campaign.min_clip_duration_sec if campaign else 20)
        max_dur = max_duration_sec or (campaign.max_clip_duration_sec if campaign else 60)
        min_dur = max(5, min_dur)
        max_dur = max(min_dur + 2, min(180, max_dur))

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
        sentences = timed_sentences(words)
        paid_gemini_blocked = bool(use_gemini and not self.settings.allow_paid_gemini)
        if paid_gemini_blocked:
            logger.info(
                "Paid Gemini API calls are disabled by default (allow_paid_gemini=False); "
                "using local heuristic moment detection unless explicitly opted in."
            )
        gemini_key = self.secrets.get_secret("gemini_api_key") if (use_gemini and self.settings.allow_paid_gemini) else None

        analysis_method = "local_heuristic"
        raw_candidates: list[dict[str, Any]] = []

        if gemini_key:
            if progress_cb:
                progress_cb(60.0, "analyzing_highlights_gemini_api")
            try:
                raw_candidates = self._analyze_with_gemini(
                    gemini_key, source_id, sentences, scene_cuts, campaign, min_dur, max_dur, max_candidates
                )
                analysis_method = "gemini_api"
            except Exception as exc:
                logger.warning("Gemini highlight analysis failed (%s); falling back to local heuristic.", exc)

        if not raw_candidates:
            if progress_cb:
                progress_cb(65.0, "analyzing_highlights_local_heuristic")
            mapped = []
            for window in chunk_transcript_windows(sentences, overlap_sec=float(max_dur)):
                mapped.extend(self._analyze_local_heuristic(
                    window, energy_bins, scene_cuts, campaign, min_dur, max_dur, max_candidates
                ))
            raw_candidates = deduplicate_candidates(mapped, max_candidates)
            analysis_method = "local_heuristic"

        if progress_cb:
            progress_cb(85.0, "verifying_verbatim_grounding")

        saved_ids: list[int] = []
        with self.db.session(immediate=True) as session:
            # Observed feedback loop: modestly boost categories with strong realized paid performance
            cat_paid: dict[str, list[float]] = {}
            paid_rows = session.execute(
                select(MomentCandidate.category, EarningsEntry.paid_usd)
                .join(Clip, Clip.moment_id == MomentCandidate.id)
                .join(EarningsEntry, EarningsEntry.clip_id == Clip.id)
                .where(EarningsEntry.paid_usd > 0)
            ).all()
            for cat, paid_val in paid_rows:
                cat_paid.setdefault(str(cat), []).append(float(paid_val))
            cat_bonuses: dict[str, float] = {}
            if paid_rows:
                overall_avg = sum(p for _, p in paid_rows) / len(paid_rows)
                for cat, vals in cat_paid.items():
                    avg_c = sum(vals) / len(vals)
                    if overall_avg > 0 and avg_c > overall_avg * 1.15:
                        cat_bonuses[cat] = min(5.0, round(((avg_c / overall_avg) - 1.0) * 6.0, 2))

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
                existing = session.scalar(
                    select(MomentCandidate).where(
                        MomentCandidate.source_id == source_id,
                        MomentCandidate.campaign_id == campaign_id,
                        MomentCandidate.start_sec == snapped_start,
                        MomentCandidate.end_sec == snapped_end,
                        MomentCandidate.analysis_method == analysis_method,
                        MomentCandidate.verbatim_transcript == verbatim_text,
                    )
                )
                if existing is not None:
                    saved_ids.append(existing.id)
                    continue

                cat_name = str(item.get("category") or "hook")[:64]
                standalone = float(item.get("standalone_score", 70.0))
                retention = float(item.get("retention_score", 70.0))
                relevance = min(100.0, float(item.get("campaign_relevance_score", 70.0)) + cat_bonuses.get(cat_name, 0.0))
                composite = round(0.35 * standalone + 0.35 * retention + 0.30 * relevance, 2)

                cuts_inside = [c for c in scene_cuts if snapped_start < c < snapped_end]
                candidate = MomentCandidate(
                    source_id=source_id,
                    campaign_id=campaign_id,
                    start_sec=snapped_start,
                    end_sec=snapped_end,
                    duration_sec=dur,
                    category=cat_name,
                    hook_line=str(item.get("hook_line") or verbatim_text[:120]),
                    suggested_title=str(item.get("suggested_title") or verbatim_text[:80])[:255],
                    suggested_description=str(item.get("suggested_description") or item.get("hook_line") or verbatim_text[:200])[:1000],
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
            "paid_gemini_blocked_opt_in_required": paid_gemini_blocked,
            "scene_cuts_count": len(scene_cuts),
            "created_moment_ids": saved_ids,
        }
