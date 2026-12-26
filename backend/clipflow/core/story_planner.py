"""Renderer-independent story-first planning inspired by MIT-licensed xfated/pocketmagpie.

Separates creative planning from rendering:
1. Build a timestamp-grounded FootageEvidencePackage (shots, luma, motion, transcript words).
2. Generate TWO distinct narrative edit concepts (`hook_led_momentum` vs `setup_payoff_arc`).
3. Translate the selected concept into ClipFlow's validated EDL/timeline dictionary while
   preserving MLX Whisper word clocks, campaign rights, and single-word caption mode.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from scenedetect import ContentDetector, detect


@dataclass
class ShotEvidence:
    shot_id: int
    start_sec: float
    end_sec: float
    duration_sec: float
    mean_luma: float
    mean_motion: float
    sharpness: float
    spoken_text: str = ""


@dataclass
class FootageEvidencePackage:
    source_path: str
    duration_sec: float
    width: int
    height: int
    fps: float
    has_audio: bool
    rights_cleared: bool
    shots: list[ShotEvidence] = field(default_factory=list)
    transcript_words: list[dict[str, Any]] = field(default_factory=list)


@dataclass
class NarrativeConcept:
    concept_id: str
    title: str
    strategy: str
    rationale: str
    target_duration_sec: float
    segments: list[dict[str, Any]]
    caption_mode: str = "single_word"


def build_evidence_package(
    video_path: Path,
    *,
    max_duration_sec: float = 45.0,
    transcript_words: list[dict[str, Any]] | None = None,
    rights_cleared: bool = True,
) -> FootageEvidencePackage:
    """Build a timestamp-grounded evidence package with zero renderer coupling."""
    cap = cv2.VideoCapture(str(video_path))
    if not cap.isOpened():
        raise FileNotFoundError(f"Cannot open video: {video_path}")
    try:
        fps = float(cap.get(cv2.CAP_PROP_FPS) or 24.0)
        w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
        h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
        n_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        dur = min(max_duration_sec, n_frames / max(1.0, fps)) if n_frames > 0 else max_duration_sec

        try:
            scenes = detect(str(video_path), ContentDetector(threshold=27.0), end_time=dur)
            cuts = [round(float(s[1].seconds), 3) for s in scenes[:-1] if 0.25 < float(s[1].seconds) < dur - 0.25]
        except Exception:
            cuts = []
        bounds = [0.0, *cuts, round(dur, 3)]

        shots: list[ShotEvidence] = []
        words = transcript_words or []
        for idx, (s0, s1) in enumerate(zip(bounds, bounds[1:]), start=1):
            t_a = s0 + min(0.12, (s1 - s0) * 0.2)
            t_b = s1 - min(0.12, (s1 - s0) * 0.2)
            cap.set(cv2.CAP_PROP_POS_MSEC, t_a * 1000.0)
            ok_a, fa = cap.read()
            cap.set(cv2.CAP_PROP_POS_MSEC, t_b * 1000.0)
            ok_b, fb = cap.read()
            luma = motion = sharp = 0.0
            if ok_a and fa is not None:
                ga = cv2.cvtColor(cv2.resize(fa, (240, 135)), cv2.COLOR_BGR2GRAY)
                luma = float(np.mean(ga))
                sharp = float(cv2.Laplacian(ga, cv2.CV_64F).var())
                if ok_b and fb is not None:
                    gb = cv2.cvtColor(cv2.resize(fb, (240, 135)), cv2.COLOR_BGR2GRAY)
                    motion = float(np.mean(cv2.absdiff(ga, gb)))
            spoken = " ".join(
                str(wd.get("word", "")).strip()
                for wd in words
                if s0 <= float(wd.get("start", -1.0)) < s1
            )
            shots.append(
                ShotEvidence(
                    shot_id=idx,
                    start_sec=round(s0, 3),
                    end_sec=round(s1, 3),
                    duration_sec=round(s1 - s0, 3),
                    mean_luma=round(luma, 1),
                    mean_motion=round(motion, 2),
                    sharpness=round(sharp, 1),
                    spoken_text=spoken,
                )
            )
    finally:
        cap.release()

    return FootageEvidencePackage(
        source_path=str(video_path),
        duration_sec=round(dur, 3),
        width=w,
        height=h,
        fps=round(fps, 3),
        has_audio=True,
        rights_cleared=rights_cleared,
        shots=shots,
        transcript_words=list(words),
    )


def generate_narrative_concepts(pkg: FootageEvidencePackage) -> list[NarrativeConcept]:
    """Generate TWO genuinely distinct narrative edit concepts from grounded footage evidence."""
    if not pkg.shots:
        return []
    usable = [s for s in pkg.shots if s.duration_sec >= 0.45] or list(pkg.shots)

    # Concept A: Hook-Led Momentum (opens on highest-motion sharp shot, tight rhythm, peak ending).
    ranked_action = sorted(usable, key=lambda s: -(s.mean_motion * 1.5 + min(s.sharpness / 400.0, 2.0) * 5.0))
    pick_a = ranked_action[: min(4, len(ranked_action))]
    seg_a: list[dict[str, Any]] = []
    out_cursor = 0.0
    for idx, sh in enumerate(pick_a):
        use_dur = min(sh.duration_sec, 2.6 if idx == 0 else (3.4 if idx == len(pick_a) - 1 else 2.2))
        s_in = sh.start_sec
        s_out = round(s_in + use_dur, 3)
        seg_a.append(
            {
                "order": idx + 1,
                "shot_id": sh.shot_id,
                "role": "hook" if idx == 0 else ("payoff" if idx == len(pick_a) - 1 else "build"),
                "src_start": round(s_in, 3),
                "src_end": s_out,
                "out_start": round(out_cursor, 3),
                "out_end": round(out_cursor + use_dur, 3),
                "reason": f"motion={sh.mean_motion:.1f}, sharp={sh.sharpness:.0f}",
            }
        )
        out_cursor += use_dur

    # Concept B: Setup-Payoff Arc (preserves chronological context, lets opening & ending breathe longer).
    n = len(usable)
    pick_b_idx = sorted({0, n // 3, (2 * n) // 3, n - 1}) if n >= 4 else list(range(n))
    seg_b: list[dict[str, Any]] = []
    out_cursor_b = 0.0
    for idx, si in enumerate(pick_b_idx):
        sh = usable[si]
        use_dur = min(sh.duration_sec, 3.8 if idx in (0, len(pick_b_idx) - 1) else 2.8)
        s_in = sh.start_sec
        s_out = round(s_in + use_dur, 3)
        seg_b.append(
            {
                "order": idx + 1,
                "shot_id": sh.shot_id,
                "role": "setup" if idx == 0 else ("resolution" if idx == len(pick_b_idx) - 1 else "turn"),
                "src_start": round(s_in, 3),
                "src_end": s_out,
                "out_start": round(out_cursor_b, 3),
                "out_end": round(out_cursor_b + use_dur, 3),
                "reason": f"chronological arc luma={sh.mean_luma:.0f}",
            }
        )
        out_cursor_b += use_dur

    return [
        NarrativeConcept(
            concept_id="concept_a_hook_momentum",
            title="Hook-Led Momentum",
            strategy="motion_first_non_linear",
            rationale="Leads with the sharpest high-motion moment for immediate curiosity, then builds tightly into payoff.",
            target_duration_sec=round(out_cursor, 3),
            segments=seg_a,
        ),
        NarrativeConcept(
            concept_id="concept_b_setup_payoff",
            title="Setup-Payoff Arc",
            strategy="chronological_breathing_room",
            rationale="Preserves source context in order with longer setup and landing holds so the viewer follows the story naturally.",
            target_duration_sec=round(out_cursor_b, 3),
            segments=seg_b,
        ),
    ]


def concept_to_validated_edl(pkg: FootageEvidencePackage, concept: NarrativeConcept) -> dict[str, Any]:
    """Translate a narrative concept into ClipFlow's renderer-agnostic EDL dictionary."""
    if not pkg.rights_cleared:
        raise PermissionError("Cannot build EDL from a restricted or rights-uncleared source.")
    pieces: list[dict[str, Any]] = []
    for seg in concept.segments:
        s0 = max(0.0, float(seg["src_start"]))
        s1 = min(pkg.duration_sec, float(seg["src_end"]))
        if s1 <= s0 + 0.05:
            continue
        pieces.append(
            {
                "source_path": pkg.source_path,
                "src_in_sec": round(s0, 3),
                "src_out_sec": round(s1, 3),
                "out_start_sec": round(float(seg["out_start"]), 3),
                "out_end_sec": round(float(seg["out_end"]), 3),
                "role": seg["role"],
                "shot_id": seg["shot_id"],
            }
        )
    return {
        "concept_id": concept.concept_id,
        "title": concept.title,
        "fps": pkg.fps,
        "width": pkg.width,
        "height": pkg.height,
        "caption_mode": concept.caption_mode,
        "rights_cleared": pkg.rights_cleared,
        "pieces": pieces,
        "duration_sec": round(max((p["out_end_sec"] for p in pieces), default=0.0), 3),
        "evidence_summary": asdict(pkg) | {"transcript_words": f"<{len(pkg.transcript_words)} words>"},
    }
