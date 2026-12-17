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
