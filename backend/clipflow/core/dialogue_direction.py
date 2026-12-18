"""Ground a small vocabulary of motion treatments in timed speech."""

from dataclasses import asdict
import re
from typing import Any

from clipflow.core.graphics_timeline import (
    EditorialEvent,
    GraphicsTimeline,
    MotionKeyframe,
    MotionTrack,
)
from clipflow.core.typography import exclusive_word_timings
from clipflow.core.vox_graphics import (
    extract_behind_subject_anchor,
    plan_analytical_pillars,
    plan_numeric_anchors,
    plan_offer_terms,
)


_REVERSAL = {
    "didn't", "wasn't", "weren't", "couldn't", "wouldn't", "isn't", "aren't", "haven't",
}
_WEAK_PIVOT = {"get", "go", "have", "just", "know", "like", "really", "say", "think", "want", "even"}


def plan_dialogue_accent(words: list[dict[str, Any]], duration: float) -> EditorialEvent | None:
    """Accent a specific reversal in a question-and-answer exchange, at most once per clip."""
    cues = exclusive_word_timings(words, duration)
    question_end = None
    last_stop = 0
    for i, cue in enumerate(cues):
        token = cue["word"].casefold().strip(".,!?\"“”").replace("’", "'")
        if cue["word"].endswith("?"):
            question_end = cue["end"]
        if (
            token in _REVERSAL and question_end is not None
            and 0.35 <= cue["start"] - question_end <= 5.0
            and 1 <= i < len(cues) - 2
            and cues[i-1]["word"].casefold() in {"i", "we", "he", "she", "it", "they"}
        ):
            word = cues[i+1]
            target = word["word"].strip(".,!?").casefold()
            length = word["end"] - word["start"]
            if len(target) >= 3 and target.isalpha() and target not in _WEAK_PIVOT and length >= .14:
                # A useful reveal needs an actual statement, not the start of a second question.
                last = next((j for j in range(i+2, min(len(cues), i+9))
                             if cues[j]["word"].endswith((".", "!", "?"))), None)
                if last is not None and not cues[last]["word"].endswith("?"):
                    start, end = round(word["start"], 4), round(word["end"], 4)
                    return EditorialEvent(
                        kind="narrative", start=start, end=end, decision="dialogue_reversal",
                        reason="A question establishes uncertainty; a later negative statement resolves it.",
                        payload={"word": word["word"], "question_end": question_end, "answer_end": cues[last]["end"],
                                 "clause": " ".join(w["word"] for w in cues[max(last_stop, i-1):last+1])},
                        motion=[
                            MotionTrack(property="reveal", keys=[
                                MotionKeyframe(time=0, value=0),
                                MotionKeyframe(time=min(0.16, length * 0.59), value=1, easing="out_cubic"),
                            ]),
                            MotionTrack(property="scale", keys=[
                                MotionKeyframe(time=0, value=1.0),
                                MotionKeyframe(time=length * 0.42, value=1.055, easing="out_cubic"),
                                MotionKeyframe(time=length, value=1.0, easing="in_out_cubic"),
                            ]),
                        ],
                    )
        if cue["word"].endswith((".", "!", "?")):
            last_stop = i + 1
    return None


def dialogue_accent_sfx(event: EditorialEvent) -> dict[str, Any]:
    # The swell begins just before the caption arrives and the contact transient lands on it.
    return {"t": max(0.0, event.start - 0.045), "name": "editorial_hit", "gain_db": -20.0}


def plan_reveal_context(event: EditorialEvent | None, cut_times: list[float]) -> EditorialEvent | None:
    """Preserve the original camera around the reveal when both edges are real source cuts."""
    if event is None:
        return None
    question_end = event.payload["question_end"]
    answer_end = event.payload["answer_end"]
    start = max((cut for cut in cut_times if 0 <= question_end - cut <= 1.4), default=None)
    end = min((cut for cut in cut_times if 0.1 <= cut - answer_end <= 1.45), default=None)
    if start is None or end is None or not 1.5 <= end - start <= 7.5:
        return None
    return EditorialEvent(
        kind="camera", start=start, end=end, decision="preserve_reveal_context",
        reason="Keep the setup and reversal in source framing between adjacent camera cuts.",
    )


def direct_dialogue(timeline: GraphicsTimeline) -> dict:
    words = [word.model_dump() for word in timeline.captions_override]
    duration = timeline.plate_duration_sec
    if duration is None:
        raise ValueError("The dialogue sequence needs a known duration.")

    def token(word):
        return re.sub(r"[^a-z]", "", word["word"].lower())

    terms = plan_offer_terms(words, duration)
    tokens = [token(word) for word in words]
    reaction = []
    if terms:
        current = []
        for word, text in zip(words, tokens):
            terse = text == "hard" and word["word"].strip().endswith((".", "!", "?"))
            if not terse:
                current = []
                continue
            if current and word["start"] - current[-1] > 1.7:
                current = []
            current.append(word["start"])
            if len(current) > len(reaction):
                reaction = current.copy()
        if len(reaction) < 2:
            reaction = []
    sport = next((word["start"] for word, text in zip(words, tokens)
                  if text in {"football", "soccer", "pitch"}), None)
    turn_after = reaction[-1] if reaction else (terms.end_sec if terms else 0)
    answer = next((word["start"] for word, text in zip(words, tokens)
                   if word["start"] > turn_after and text in {"but", "because", "however"}), None)
    motive = next((word["start"] for index, word in enumerate(words[:-1])
                   if answer is not None and word["start"] >= answer
                   and tokens[index:index+2] == ["happy","here"]), None)
    payoff = next((word["start"] for index, word in enumerate(words[:-1])
                   if answer is not None and word["start"] >= answer
                   and tokens[index:index+2] == ["attract", "people"]), None)
    focus = []
    if not terms:
        # Use exact spoken anchors only. Wait for context before placing a display word.
        for word, normalized in zip(words, tokens):
            if (word["start"] > .75 and normalized in {
                "family", "children", "understand", "difficult", "changed", "experience",
                "business", "remember", "decision", "choice", "people", "important",
            } and (not focus or word["start"] - focus[-1]["time"] > 4)):
                focus.append({"time": word["start"], "word": word["word"].strip(".,!?")})
                if len(focus) == 4:
                    break
    return {
        "focus": focus, "duration": duration, "words": words, "deal": asdict(terms) if terms else None,
        "sport": sport, "reaction": reaction, "answer": answer, "motive": motive, "payoff": payoff,
    }


def _clear_before_isolated_reply(ev: EditorialEvent, words: list[dict[str, Any]]) -> EditorialEvent:
    sharing_sec = float((ev.payload or {}).get("sharing_sec") or ev.start)
    for prev_w, w in zip(words, words[1:]):
        clean_tok = str(w.get("word", "")).strip()
        start = float(w["start"])
        if (
            sharing_sec + 0.55 <= start < ev.end
            and start - float(prev_w["end"]) >= 0.22
            and 1 < len(clean_tok) <= 10
            and clean_tok.endswith((".", "!", "?"))
        ):
            if start > ev.start + 0.25:
                return ev.model_copy(update={"end": round(start, 3)})
    return ev


def _pick_corner_away_from_faces(
    face_boxes: list[tuple[float, float, float, float]] | None,
) -> tuple[float, float]:
    """Place upper infographic card cleanly opposite upper face density."""
    if not face_boxes:
        return 0.22, 0.12
    left_occ = any(fx0 < 0.45 and fy0 < 0.42 for fx0, fy0, _, _ in face_boxes)
    right_occ = any(fx1 > 0.55 and fy0 < 0.42 for _, fy0, fx1, _ in face_boxes)
    if left_occ and not right_occ:
        return 0.78, 0.12
    return 0.22, 0.12


def plan_auto_compositions(
    words: list[dict[str, Any]],
    duration: float,
    *,
    cut_times: list[float] | None = None,
    face_boxes: list[tuple[float, float, float, float]] | None = None,
    allow_roto: bool = True,
    max_events: int = 2,
    quality: str = "draft",
) -> list[dict[str, Any]]:
    """Automatically author grounded Compositor payloads from speech signals and negative controls."""
    if duration < 6.0 or not words or max_events <= 0:
        return []
    cuts = [float(c) for c in (cut_times or []) if 0.0 < float(c) < duration]
    # Negative control: preserve fast-cut montages untouched.
    if len(cuts) / max(1.0, duration) > 0.75:
        return []

    def _has_cut_near(t0: float, t1: float) -> bool:
        return any(t0 + 0.08 < c < t1 - 0.08 for c in cuts)

    protected = [
        [round(max(0.0, x0), 4), round(max(0.0, y0), 4), round(min(1.0, x1), 4), round(min(1.0, y1), 4)]
        for (x0, y0, x1, y1) in (face_boxes or [])[:8]
        if x1 > x0 and y1 > y0
    ]

    results: list[dict[str, Any]] = []
    occupied: list[tuple[float, float]] = []
    cx, cy = _pick_corner_away_from_faces(face_boxes)

    # 1. Grounded quantitative / timeframe anchor card
    anchors: list[tuple[float, float, str, str]] = []
    for nev in plan_numeric_anchors(words, duration):
        payload = nev.payload or {}
        anchors.append(
            (
                float(nev.start),
                float(nev.end),
                str(payload.get("headline") or nev.decision or "").strip()[:28],
                str(payload.get("sublabel") or "").strip()[:34],
            )
        )
    if not anchors:
        for idx in range(len(words) - 1):
            t_w = float(words[idx].get("start", 0.0))
            if t_w < 1.0 or t_w > duration - 2.2:
                continue
            num_tok = str(words[idx].get("word", "")).strip(" ,.!?:;")
            unit_tok = str(words[idx + 1].get("word", "")).strip(" ,.!?:;").casefold()
            if re.fullmatch(r"\d+(?:\.\d+)?", num_tok) and unit_tok in {
                "hours", "hour", "hrs", "years", "year", "months", "days", "minutes",
            }:
                ctx_words: list[str] = []
                for k in range(idx - 1, max(-1, idx - 5), -1):
                    raw_prev = str(words[k].get("word", "")).strip()
                    if raw_prev.endswith((".", "!", "?")):
                        break
                    tok_prev = raw_prev.strip(" ,.!?:;")
                    if tok_prev:
                        ctx_words.insert(0, tok_prev)
                if len(ctx_words) > 1 and ctx_words[-1].casefold() in {"for", "in", "of", "at", "about", "around"}:
                    ctx_words.pop()
                sub = " ".join(ctx_words).upper()[:30] if ctx_words else "DURATION LOGGED"
                anchors.append((t_w, min(duration - 0.5, t_w + 3.2), f"{num_tok} {unit_tok.upper()}", sub))
                break

    for idx, (raw_s, raw_e, headline, sublabel) in enumerate(anchors):
        if len(results) >= max_events:
            break
        ev_start = max(1.0, round(raw_s, 3))
        ev_end = min(round(duration - 0.5, 3), round(max(ev_start + 1.8, raw_e), 3))
        ev_dur = round(ev_end - ev_start, 3)
        if ev_dur < 1.5 or _has_cut_near(ev_start, min(ev_end, ev_start + 1.2)):
            continue
        if not headline:
            continue
        occupied.append((ev_start, ev_end))
        comp_id = f"auto-metric-{idx + 1}"
        layers: list[dict[str, Any]] = [
            {
                "id": "card_bg",
                "kind": "rect",
                "x": cx,
                "y": cy,
                "size": [0.39, 0.105],
                "color": [14, 16, 22],
                "opacity": 0.90,
                "shadow": 8.0,
                "tracks": {
                    "scale": [
                        {"t": 0.0, "value": 0.78},
                        {"t": 0.34, "value": 1.0, "ease": "overshoot"},
                    ],
                    "opacity": [
                        {"t": 0.0, "value": 0.0},
                        {"t": 0.14, "value": 0.90, "ease": "bezier", "bezier": [0.16, 1.0, 0.30, 1.0]},
                        {"t": max(0.2, ev_dur - 0.22), "value": 0.90},
                        {"t": ev_dur, "value": 0.0},
                    ],
                },
            },
            {
                "id": "card_rule",
                "kind": "path",
                "x": cx,
                "y": round(cy + 0.036, 4),
                "size": [0.36, 0.02],
                "points": [[0.04, 0.5], [0.96, 0.5]],
                "color": [244, 63, 94],
                "stroke": 3.0,
                "tracks": {
                    "reveal": [
                        {"t": 0.06, "value": 0.0},
                        {"t": 0.48, "value": 1.0, "ease": "bezier", "bezier": [0.16, 1.0, 0.30, 1.0]},
                    ],
                    "opacity": [
                        {"t": 0.0, "value": 0.0},
                        {"t": 0.14, "value": 1.0},
                        {"t": max(0.2, ev_dur - 0.22), "value": 1.0},
                        {"t": ev_dur, "value": 0.0},
                    ],
                },
            },
            {
                "id": "card_num",
                "kind": "text",
                "x": cx,
                "y": round(cy - 0.012, 4),
                "size": [0.39, 0.055],
                "text": headline.upper(),
                "font": "Bebas Neue",
                "font_px": 34,
                "color": [248, 250, 252],
                "tracks": {
                    "opacity": [
                        {"t": 0.08, "value": 0.0},
                        {"t": 0.24, "value": 1.0, "ease": "bezier", "bezier": [0.16, 1.0, 0.30, 1.0]},
                        {"t": max(0.2, ev_dur - 0.20), "value": 1.0},
                        {"t": ev_dur, "value": 0.0},
                    ]
                },
            },
        ]
        if sublabel:
            layers.append(
                {
                    "id": "card_sub",
                    "kind": "text",
                    "x": cx,
                    "y": round(cy + 0.022, 4),
                    "size": [0.38, 0.028],
                    "text": sublabel,
                    "font": "Inter",
                    "font_px": 13,
                    "color": [210, 216, 228],
                    "tracks": {
                        "opacity": [
                            {"t": 0.12, "value": 0.0},
                            {"t": 0.30, "value": 0.95},
                            {"t": max(0.2, ev_dur - 0.20), "value": 0.95},
                            {"t": ev_dur, "value": 0.0},
                        ]
                    },
                }
            )
        results.append(
            EditorialEvent(
                kind="diagram",
                start=ev_start,
                end=ev_end,
                decision=f"auto_metric:{headline}",
                reason="Grounded spoken quantitative claim.",
                payload={
                    "composition": {
                        "version": 1,
                        "event_id": comp_id,
                        "graphic_type": "metric_card",
                        "clock": "output",
                        "anchor_refs": [headline],
                        "sound_ref": "ui_blip",
                        "quality": "final" if quality == "final" else "draft",
                        "fallback": "omit_composition",
                        "protected": protected,
                        "layers": layers,
                    }
                },
            ).model_dump()
        )

    # 2. Grounded Q&A reversal depth headline behind Vision-segmented speaker cutout
    if allow_roto and len(results) < max_events:
        accent = plan_dialogue_accent(words, duration)
        if accent is not None:
            r_start = max(0.5, round(float(accent.start) - 0.06, 3))
            r_end = min(round(duration - 0.4, 3), round(float(accent.start) + 1.25, 3))
            r_dur = round(r_end - r_start, 3)
            overlaps = any(not (r_end <= s - 1.2 or r_start >= e + 1.2) for s, e in occupied)
            if r_dur >= 0.75 and not overlaps and not _has_cut_near(r_start, r_end):
                word_text = str((accent.payload or {}).get("word") or accent.decision).strip(".,!?\"'").upper()[:18]
                if word_text:
                    results.append(
                        EditorialEvent(
                            kind="depth_title",
                            start=r_start,
                            end=r_end,
                            decision=f"auto_roto_depth:{word_text}",
                            reason="Grounded Q&A reversal with live subject depth separation.",
                            payload={
                                "composition": {
                                    "version": 1,
                                    "event_id": "auto-roto-depth-1",
                                    "graphic_type": "roto_depth_headline",
                                    "clock": "output",
                                    "anchor_refs": [word_text],
                                    "sound_ref": "sub_hit",
                                    "quality": "final" if quality == "final" else "draft",
                                    "fallback": "omit_composition",
                                    "layers": [
                                        {
                                            "id": "depth_headline",
                                            "kind": "text",
                                            "x": 0.5,
                                            "y": 0.19,
                                            "size": [0.92, 0.22],
                                            "text": word_text,
                                            "font": "Bebas Neue",
                                            "font_px": 116,
                                            "color": [244, 237, 225],
                                            "shadow": 6.0,
                                            "tracks": {
                                                "y": [
                                                    {"t": 0.0, "value": 0.23},
                                                    {"t": 0.28, "value": 0.19, "ease": "bezier", "bezier": [0.16, 1.0, 0.30, 1.0]},
                                                ],
                                                "opacity": [
                                                    {"t": 0.0, "value": 0.0},
                                                    {"t": 0.14, "value": 0.96},
                                                    {"t": max(0.18, r_dur - 0.18), "value": 0.96},
                                                    {"t": r_dur, "value": 0.0},
                                                ],
                                            },
                                        },
                                        {
                                            "id": "live_speaker_fg",
                                            "kind": "roto_fg",
                                            "x": 0.5,
                                            "y": 0.5,
                                            "size": [1.0, 1.0],
                                            "light_wrap": 0.24,
                                            "contour_px": 2,
                                            "contour_color": [244, 237, 225],
                                            "tracks": {
                                                "scale": [
                                                    {"t": 0.0, "value": 1.0},
                                                    {"t": min(0.32, r_dur * 0.45), "value": 1.03, "ease": "overshoot"},
                                                    {"t": r_dur, "value": 1.0, "ease": "in_out"},
                                                ]
                                            },
                                        },
                                    ],
                                }
                            },
                        ).model_dump()
                    )
    return results


def plan_editorial_events(
    timeline: GraphicsTimeline,
    *,
    wide_framing_mode: str = "auto",
    shots: list[Any] | None = None,
    face_obs: list[Any] | None = None,
    camera_events: list[EditorialEvent] | None = None,
) -> list[EditorialEvent]:
    """Build generalized, transcript- and shot-grounded EditorialEvents for GraphicsTimeline."""
    words = [w.model_dump() for w in timeline.captions_override]
    duration = float(
        timeline.plate_duration_sec
        if timeline.plate_duration_sec is not None
        else (words[-1]["end"] if words else 1.0)
    )
    duration = max(0.2, duration)
    events: list[EditorialEvent] = []

    if camera_events:
        for ce in camera_events:
            if 0.0 <= ce.start < min(duration, ce.end):
                events.append(ce.model_copy(update={"end": min(duration, ce.end)}))
    elif shots:
        for s in shots:
            s_start = max(0.0, float(getattr(s, "out_start", 0.0)))
            s_end = min(duration, float(getattr(s, "out_end", duration)))
            if s_end > s_start + 0.02:
                events.append(
                    EditorialEvent(
                        kind="camera",
                        start=round(s_start, 3),
                        end=round(s_end, 3),
                        decision=str(getattr(s, "shot_type", "single_closeup")),
                        reason=str(getattr(s, "reason", "Active speaker shot")),
                        payload={"wide_mode": wide_framing_mode},
                    )
                )

    if timeline.hook_text and timeline.hook_style != "none" and timeline.hook_duration_sec > 0.1:
        h_end = min(duration, float(timeline.hook_duration_sec))
        if h_end > 0.1:
            events.append(
                EditorialEvent(
                    kind="title",
                    start=0.0,
                    end=round(h_end, 3),
                    decision=timeline.hook_text,
                    reason="Opening editorial context label",
                    motion=[
                        MotionTrack(
                            property="reveal",
                            keys=[
                                MotionKeyframe(time=0.0, value=0.35),
                                MotionKeyframe(time=round(min(0.26, h_end * 0.45), 3), value=1.0, easing="out_cubic"),
                            ],
                        ),
                        MotionTrack(
                            property="opacity",
                            keys=[
                                MotionKeyframe(time=0.0, value=1.0),
                                MotionKeyframe(time=round(max(0.05, h_end - min(0.20, h_end * 0.25)), 3), value=1.0),
                                MotionKeyframe(time=round(h_end, 3), value=0.0),
                            ],
                        ),
                    ],
                    payload={"eyebrow": "CONTEXT", "headline": timeline.hook_text, "wide_mode": wide_framing_mode},
                )
            )

    numeric_events = [_clear_before_isolated_reply(ev, words) for ev in plan_numeric_anchors(words, duration)]
    for nev in numeric_events:
        if 0.0 <= nev.start < min(duration, nev.end):
            events.append(nev.model_copy(update={"end": round(min(duration, nev.end), 3)}))

    for lev in plan_analytical_pillars(words, duration):
        if any(not (lev.end <= nev.start or lev.start >= nev.end) for nev in numeric_events):
            continue
        if 0.0 <= lev.start < min(duration, lev.end):
            events.append(lev.model_copy(update={"end": round(min(duration, lev.end), 3)}))

    skip_ranges = [(nev.start, nev.end) for nev in numeric_events]
    depth_ev = extract_behind_subject_anchor(words, duration, face_obs, skip_ranges=skip_ranges)
    if depth_ev is not None and 0.0 <= depth_ev.start < min(duration, depth_ev.end):
        events.append(depth_ev.model_copy(update={"end": round(min(duration, depth_ev.end), 3)}))

    if timeline.transition_style == "mask_wipe" and shots and len(shots) >= 2:
        last_wipe = -2.0
        for prev_s, next_s in zip(shots, shots[1:]):
            t_cut = float(getattr(next_s, "out_start", 0.0))
            if t_cut - last_wipe < 4.0:
                continue
            if 1.0 <= t_cut <= duration - 0.5:
                w_end = round(min(duration, t_cut + 0.14), 3)
                if w_end > t_cut + 0.04:
                    events.append(
                        EditorialEvent(
                            kind="transition",
                            start=round(t_cut, 3),
                            end=w_end,
                            decision="mask_wipe",
                            reason="Motivated shot/act transition",
                            motion=[
                                MotionTrack(
                                    property="wipe",
                                    keys=[
                                        MotionKeyframe(time=0.0, value=0.0),
                                        MotionKeyframe(time=round(w_end - t_cut, 3), value=1.0, easing="out_cubic"),
                                    ],
                                )
                            ],
                            payload={"wipe_direction": "vertical"},
                        )
                    )
                    last_wipe = t_cut

    return events
