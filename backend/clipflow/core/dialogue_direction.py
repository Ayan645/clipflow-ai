"""Ground a small vocabulary of motion treatments in timed speech."""

from dataclasses import asdict
import re

from clipflow.core.graphics_timeline import GraphicsTimeline
from clipflow.core.vox_graphics import plan_offer_terms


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
