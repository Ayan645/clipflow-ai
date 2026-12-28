"""Vox-Inspired Editorial Motion Graphics Engine (Research Section 6).

Generates paper-cutout editorial callouts, animated highlighters, and
verbatim numeric/entity statistic cards derived strictly from the clip's own
verified spoken transcript — zero fabricated facts or external copyrighted assets.

Design vocabulary informed by r/EditLikeVoxLovers & Kapwing explainer studies:
- Off-white paper collage surface (#F4EFE6) with subtle paper grain texture
- Deep charcoal ink (#18181B), vermilion (#DC2626), and highlight amber (#F59E0B)
- Multi-layer drop shadows separating cutouts from live video
- Controlled stepped / stop-motion entrance cadence (~18 fps quantized motion)
- Placed cleanly in the upper negative space band so faces and captions stay unobstructed
"""

from __future__ import annotations

from dataclasses import dataclass
import math
import zlib
import re
from typing import Any

import numpy as np
from PIL import Image, ImageDraw

from clipflow.core.graphics_timeline import EditorialEvent
from clipflow.core.typography import (
    EMPHASIS_WORDS,
    draw_tracked_text,
    is_emphasis_token,
    load_editorial_font,
    measure_tracked_text,
)


@dataclass(frozen=True)
class _PercentRail:
    fraction: float
    unit_start_sec: float


@dataclass(frozen=True)
class VoxCalloutEvent:
    kind: str  # "stat_card" | "entity_cutout" | "quote_callout"
    headline: str
    sublabel: str
    start_sec: float
    end_sec: float
    sharing_sec: float | None = None
    percent_rail: _PercentRail | None = None
    # Static consumers see the number alone. Only the timed painter reveals its spoken unit.
    spoken_percent_start_sec: float | None = None
    # Optional verbatim, clocked folder-level statement from automatic planning.
    sharing_text: str | None = None


_STOPWORDS = {
    "while", "about", "there", "these", "those", "their", "would", "could",
    "should", "actually", "really", "mostly", "still", "because", "though",
    "thank", "every", "thing", "when", "they", "what", "make", "that",
}


# If the literal looks like a fragment or a bound, keep the existing text card
# rather than drawing a precise share. Unknown scale is not zero percent.
_PERCENT_PREFIX_AMBIGUOUS = {
    "-", "−", "–", "—", "+", "±", "<", ">", "≤", "≥", "~", "≈", "/", ".", ",",
    "$", "£", "€", "minus", "negative", "plus", "positive", "point", "between",
    "from", "to", "and", "or", "about", "around", "almost", "roughly",
    "approximately", "under", "over", "least", "most", "than",
    "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety",
    "hundred", "thousand", "million", "billion", "per",
}
_PERCENT_SUFFIX_AMBIGUOUS = {"to", "or", "point", "points", "-", "−", "–", "—", "±"}


def _literal_percent_value(words: list[dict[str, Any]], idx: int) -> float | None:
    """Match precisely two tokens, not a unit inferred by normalizing a fragment."""
    if idx + 1 >= len(words):
        return None
    token = str(words[idx].get("word", "")).strip()
    unit = str(words[idx + 1].get("word", "")).strip().lower().rstrip(".,;:!?")
    # A comma, sign, number word or currency prefix is not this two-token case.
    if unit != "percent" or not re.fullmatch(r"(?:0|[1-9][0-9]{0,2})(?:\.[0-9]{1,6})?", token):
        return None
    return float(token)


def _unqualified_percent(words: list[dict[str, Any]], idx: int) -> bool:
    previous = str(words[idx - 1].get("word", "")).strip().casefold() if idx else ""
    following = (
        str(words[idx + 2].get("word", "")).strip().casefold() if idx + 2 < len(words) else ""
    )
    return not (
        previous in _PERCENT_PREFIX_AMBIGUOUS
        or previous[-1:].isdigit()
        or previous.endswith(("-", "−", "–", "—", "±", "<", ">", "≤", "≥", "~", "≈", "/"))
        or following.rstrip(".,;:!?") in _PERCENT_SUFFIX_AMBIGUOUS
    )


def _spoken_percent_time(number: dict[str, Any], unit: dict[str, Any], end_sec: float) -> float | None:
    ns, ne = _numeric_word_time(number.get("start")), _numeric_word_time(number.get("end"))
    us, ue = _numeric_word_time(unit.get("start")), _numeric_word_time(unit.get("end"))
    if ns is None or ne is None or us is None or ue is None:
        return None
    # Keep at least half a second of readable type before the existing 0.20 s exit.
    if not (ns < ne <= us < ue <= end_sec and us - ne <= 0.5 and end_sec - us >= 0.70):
        return None
    return us  # exact output-clock onset, never round a reveal into an earlier frame


# Full-frame structural inserts require an explicit local relationship, not
# just co-occurring nouns. Keep the small grammar conservative: unsupported
# phrasing retains the actual interview rather than asserting a diagram.
_FOLDER_NEGATION_OR_DOUBT = {
    "not", "no", "never", "cannot", "without", "unless", "whether",
    "maybe", "perhaps", "might", "could", "wrong", "false", "impossible",
    "uncertain", "unsure", "instead", "avoid", "guess", "suppose", "assume",
    "assumed", "think", "thought", "believe", "believed", "heard", "told",
    "claim", "claimed", "said",
    "fail", "failed", "failing", "forget", "forgot", "forgotten", "unable",
    "try", "tried", "trying", "attempt", "attempted", "attempting",
}
_FOLDER_ACTION = (
    r"(?:put|puts|putting|move|moves|moved|moving|drag|drags|dragged|dragging|"
    r"drop|drops|dropped|dropping|place|places|placed|placing|add|adds|added|adding|"
    r"copy|copies|copied|copying|insert|inserts|inserted|inserting|"
    r"store|stores|stored|storing|file|files|filed|filing)"
)
_FOLDER_ENTRY_MOD = r"(?:a|an|the|this|that|my|your|our|their|one|another|same|new|single)"
_FOLDER_DEST_MOD = r"(?:a|the|this|that|my|your|our|their|one|another|new|shared|specific)"
_FOLDER_RELATION = re.compile(
    rf"(?:^| )(?:{_FOLDER_ACTION}(?: {_FOLDER_ENTRY_MOD}){{0,2}} entr(?:y|ies)"
    r"|entr(?:y|ies)(?: can| will| should)? (?:go|goes|move|moves))"
    rf"(?: directly| straight)? into(?: {_FOLDER_DEST_MOD}){{0,2}} folders?$"
)


_FOLDER_SHARING = re.compile(
    r"sharing (?:is (?:handled|managed|controlled|done|set|configured)|happens|occurs|works)"
    rf" (?:by|through|at|on)(?: {_FOLDER_DEST_MOD}){{0,2}} folders?(?: level)?"
)


def _folder_timed_span(words: list[dict[str, Any]], first: int, last: int) -> bool:
    """Prove contiguous, nonoverlapping output-clock evidence."""
    previous = None
    for w in words[first:last + 1]:
        start, end = _numeric_word_time(w.get("start")), _numeric_word_time(w.get("end"))
        if (start is None or end is None or not start < end
                or w.get("timing_source") == "interpolated"):
            return False
        if previous is not None and not previous <= start <= previous + 0.65:
            return False
        previous = end
    return True


def _folder_local_clause(words: list[dict[str, Any]], idx: int) -> tuple[int, int]:
    """A bounded local clause. Do not search back across a sentence or pause."""
    first = last = idx
    def broken(i: int, j: int) -> bool:
        if str(words[i].get("word", "")).strip().endswith((".", "!", "?", ";", ":", ",")):
            return True
        a, b = _numeric_word_time(words[i].get("end")), _numeric_word_time(words[j].get("start"))
        return a is None or b is None or not a <= b <= a + 0.65
    while first > 0 and idx - first < 22 and not broken(first - 1, first):
        first -= 1
    while last + 1 < len(words) and last - idx < 8 and not broken(last, last + 1):
        last += 1
    return first, last


def _folder_positive_clause(words: list[dict[str, Any]], terms: list[str], first: int, last: int) -> bool:
    if not _folder_timed_span(words, first, last):
        return False
    def uncertain(t: str) -> bool:
        return t in _FOLDER_NEGATION_OR_DOUBT or bool(re.search(r"n['’]t$", t))
    if any(uncertain(t) for t in terms[first:last + 1]):
        return False
    # A short, unclosed fragment before a pause or comma can still qualify
    # the next phrase ("do not ... put the entry into a folder").
    onset = _numeric_word_time(words[first].get("start"))
    for i in range(first - 1, max(-1, first - 4), -1):
        if str(words[i].get("word", "")).rstrip().endswith((".", "!", "?", ";")):
            break
        end = _numeric_word_time(words[i].get("end"))
        if onset is None or end is None or onset - end > 2.0:
            break
        if uncertain(terms[i]):
            return False
    return not any("?" in str(w.get("word", "")) for w in words[first:last + 1])


def _plan_folder_diagram(words: list[dict[str, Any]], duration: float) -> VoxCalloutEvent | None:
    terms = [str(w.get("word", "")).strip(" ,.!?:;").casefold() for w in words]
    for idx, term in enumerate(terms):
        if term not in {"folder", "folders"}:
            continue
        first, last = _folder_local_clause(words, idx)
        if not _folder_positive_clause(words, terms, first, last):
            continue
        if not _FOLDER_RELATION.search(" ".join(terms[first:idx + 1])):
            continue
        start = _numeric_word_time(words[idx].get("end"))
        if start is None or duration - start < 1.5:
            continue
        # Show a compact verbatim statement, not an inferred claim from
        # co-occurrence with the word "sharing".
        sharing, sharing_text = None, None
        last_relevant = last
        for k in range(idx + 1, len(terms)):
            if terms[k] != "sharing":
                continue
            for e in range(k + 3, min(len(terms), k + 10)):
                phrase = " ".join(terms[k:e + 1])
                if not _FOLDER_SHARING.fullmatch(phrase):
                    continue
                a, b = _folder_local_clause(words, e)
                if not a <= k or e != b or not _folder_positive_clause(words, terms, a, b):
                    continue
                onset = _numeric_word_time(words[k].get("start"))
                ready = _numeric_word_time(words[e].get("end"))
                if (onset is None or ready is None or onset - start > 1.5
                        or not start <= onset < ready <= min(duration - 0.7, start + 6.3)):
                    continue
                text = " ".join(str(w.get("word", "")).strip() for w in words[k:e + 1]).strip(" ,.!?:;")
                if not 0 < len(text) <= 44:
                    continue
                sharing, sharing_text = ready, text
                last_relevant = b
                break
            if sharing is not None:
                break
        # This is a full-picture insert; limit it to the explanation and
        # clear on a locally separated, unambiguous spoken reaction.
        end = min(duration, start + 7.0, sharing + 1.5 if sharing is not None else start + 2.4)
        if last_relevant + 1 < len(words):
            reaction = words[last_relevant + 1]
            raw = str(reaction.get("word", "")).strip()
            if (terms[last_relevant + 1] in {"wait", "really", "wow", "whoa", "huh", "no", "oh", "what"}
                    and raw.endswith(("?", "!"))):
                reaction_t = _numeric_word_time(reaction.get("start"))
                if reaction_t is None:
                    continue
                end = min(end, reaction_t)
        if end - start < 1.5:
            continue
        if sharing is not None and end - sharing < .7:
            sharing, sharing_text = None, None
            end = min(end, start + 2.4)
        return VoxCalloutEvent("folder_diagram", "Folder", "Entry", start, end,
                               sharing_sec=sharing, sharing_text=sharing_text)
    return None


def plan_vox_callouts(
    words_remapped: list[dict[str, Any]],
    out_duration: float,
    *,
    hook_duration_sec: float = 2.4,
    max_callouts: int = 3,
) -> list[VoxCalloutEvent]:
    """Extract verbatim numeric statistics, product names, or punch beats for Vox callout cards."""
    if not words_remapped or out_duration < 4.0:
        return []

    events: list[VoxCalloutEvent] = []
    min_start = max(1.8, hook_duration_sec + 0.4)
    min_gap = 6.0

    # Priority 1: Real spoken statistics, currencies, multi-token figures, percentages, or timelines
    for idx, w in enumerate(words_remapped):
        t = _numeric_word_time(w.get("start"))
        if t is None or t < min_start or t > out_duration - 2.4:
            continue
        raw = str(w.get("word", "")).strip()
        clean_raw = raw.strip(",.;!?")
        num_words = {"two": "2", "three": "3", "four": "4", "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9", "ten": "10"}
        norm_num = num_words.get(clean_raw.lower(), clean_raw)
        next_word = str(words_remapped[idx + 1].get("word", "")).strip(" ,.;!?").lower() if idx + 1 < len(words_remapped) else ""
        is_money_or_pct = bool(re.search(r"(\d+(?:\.\d+)?%|[\$\£\€]\d+)", raw))
        is_scaled_stat = bool(
            re.fullmatch(r"[\$\£\€]?\d+(?:[.,]\d+)?", norm_num)
            and next_word in {"million", "billion", "thousand", "percent", "goals", "trophies"}
        )
        is_timeline = bool(
            re.fullmatch(r"\d+(?:\.\d+)?", norm_num)
            and next_word in {"years", "year", "months", "season", "seasons"}
            and float(norm_num) >= 2.0
        )
        if not (is_money_or_pct or is_scaled_stat or is_timeline):
            continue
        if not all(abs(t - ev.start_sec) >= min_gap for ev in events):
            continue
        headline = f"{norm_num} {next_word.upper()}" if (is_scaled_stat or is_timeline) else clean_raw
        # This label is shown for the whole cue, not updated word by word.
        sub = _numeric_context_before(words_remapped[max(0, idx - 2):idx], min(t, round(t, 2)))
        kind = "timeline_node" if is_timeline else ("stat_bar" if is_scaled_stat else "stat_card")
        end = round(min(out_duration - 0.3, t + 3.4), 2)
        unit_start = None
        rail = None
        if is_scaled_stat and next_word == "percent":
            value = _literal_percent_value(words_remapped, idx)
            if value is not None:
                onset = _spoken_percent_time(w, words_remapped[idx + 1], end)
                if onset is None or _unqualified_percent(words_remapped, idx):
                    # No clock means no unit, even on an otherwise text-only card.
                    # Valid qualified/range phrases retain their existing text treatment.
                    headline = norm_num
                    unit_start = onset
                    if onset is not None and value <= 100:
                        rail = _PercentRail(value / 100.0, onset)
        events.append(
            VoxCalloutEvent(
                kind=kind,
                headline=headline[:24],
                sublabel=sub[:40],
                start_sec=round(t, 2),
                end_sec=end,
                percent_rail=rail,
                spoken_percent_start_sec=unit_start,
            )
        )

    folder = _plan_folder_diagram(words_remapped, out_duration)
    if folder is not None:
        events.insert(0, folder)

    return sorted(events[:max_callouts], key=lambda ev: ev.start_sec)



def _numeric_word_time(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        value = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return value if math.isfinite(value) and value >= 0.0 else None


def _numeric_context_before(words: list[dict[str, Any]], onset: float) -> str:
    """Take only complete adjacent words heard by the first possible card frame."""
    context: list[str] = []
    for item in reversed(words):
        start = _numeric_word_time(item.get("start"))
        end = _numeric_word_time(item.get("end"))
        token = item.get("word")
        if start is None or end is None or not (start < end <= onset):
            break  # No guessing across a gap, overlapping speech, or an out-of-order edit.
        if not isinstance(token, str) or not token.strip():
            break
        token = token.strip()
        if len(" ".join([token, *context])) > 40:
            break  # Do not turn a partially printed word into a different claim.
        context.insert(0, token)
        onset = start
    return " ".join(context).strip(" ,.;:!?")


_NUMBER_WORDS = {
    "one": "1",
    "two": "2",
    "three": "3",
    "four": "4",
    "five": "5",
    "six": "6",
    "seven": "7",
    "eight": "8",
    "nine": "9",
    "ten": "10",
    "twelve": "12",
}


def _offer_sentence_end(word: dict[str, Any]) -> bool:
    # Preserve sentence boundaries erased by the normalized token matching.
    return str(word.get("word", "")).rstrip().rstrip('”’"）)]').endswith(
        (".", "!", "?", ";", "。", "！", "？", "।")
    )


def _complete_adjacent_offer_fragment(words: list[dict[str, Any]], first: int, last: int) -> bool:
    """Check locality of an explicit complete phrase, not unobserved intent."""
    prior_end: float | None = None
    for item in words[first:last + 1]:
        if item.get("timing_source") == "interpolated":
            return False
        start, end = _numeric_word_time(item.get("start")), _numeric_word_time(item.get("end"))
        if start is None or end is None or not start < end:
            return False
        if prior_end is not None and not (0 <= start - prior_end <= .65 + 1e-9):
            return False
        prior_end = end
    return True


def _linked_offer_duration(
    words: list[dict[str, Any]], tokens: list[str], currency_idx: int, position: int,
) -> bool:
    """A nearby duration is not evidence that it is an offer's term."""
    if _offer_sentence_end(words[position]):
        return False
    if position + 2 < len(tokens) and tokens[position + 2] in {"ago", "earlier", "previously"}:
        return False

    # A compact spoken list can state both terms without a linking
    # preposition ("X dollars, four years."). Require the immediately
    # adjacent complete duration, not a fronted temporal clause.
    if (position == currency_idx + 1
            and str(words[currency_idx].get("word", "")).rstrip().endswith(",")
            and (_offer_sentence_end(words[position + 1]) or position + 2 == len(words))):
        return _complete_adjacent_offer_fragment(words, currency_idx, position + 1)

    connector = position - 1
    if tokens[position - 3:position] == ["a", "total", "of"]:
        connector -= 3
    elif tokens[connector] == "next" and connector > currency_idx + 1 and tokens[connector - 1] == "the":
        connector -= 2
    elif tokens[connector] in {"only", "another"}:
        connector -= 1
    if (connector > currency_idx + 1 and tokens[connector] == "of"
            and tokens[connector - 1] in {"term", "duration"}):
        connector -= 1
    if connector <= currency_idx or tokens[connector] not in {"for", "over", "across", "lasting", "spanning", "term", "duration"}:
        return False

    boundaries = [k for k in range(currency_idx, position) if _offer_sentence_end(words[k])]
    if boundaries:
        # "An offer of X dollars. For two years." can be a direct elaboration.
        # Do not use a duration from an independent sentence or a following
        # fronted phrase ("For two years, the turbine ...") as its term.
        if (boundaries != [currency_idx] or connector != currency_idx + 1
                or tokens[connector] not in {"for", "over", "across"}
                or not (_offer_sentence_end(words[position + 1]) or position + 2 == len(words))):
            return False
        return _complete_adjacent_offer_fragment(words, currency_idx, position + 1)

    # A second amount between the matched offer and the duration makes the
    # association ambiguous. The outer planner may still find a separately
    # stated offer with its own linked term.
    middle = tokens[currency_idx + 1:connector]
    if (any(t in {"offer", "offered", "pounds", "dollars", "euros"}
            or re.search(r"[£$€]\s*\d", t) for t in middle)
            or ("or" in middle and any(t in {"million", "billion", "thousand"} for t in middle))):
        return False

    # A conjunction introducing a new subject can change the topic without a
    # sentence stop. Keep explicit offer/term continuations and simple action
    # phrases ("to design and build ... for two years").
    subjects = {"i", "we", "you", "he", "she", "they", "it", "the", "a", "an",
                "this", "that", "these", "those", "my", "our", "their"}
    offer_subjects = {"offer", "deal", "contract", "agreement", "term"}
    for k in range(currency_idx + 1, connector):
        if tokens[k] in {"however", "meanwhile", "separately", "whereas"}:
            return False
        punctuation = str(words[k - 1].get("word", "")).rstrip().endswith(",")
        conjunction = tokens[k - 1] in {"and", "but", "while"}
        if (punctuation or conjunction) and tokens[k] in subjects:
            if not (tokens[k] in {"the", "this", "that", "our", "their"}
                    and k + 1 < connector and tokens[k + 1] in offer_subjects):
                return False
    return True


def plan_offer_terms(words: list[dict[str, Any]], duration: float) -> VoxCalloutEvent | None:
    """Connect a proposed amount and duration in the same spoken offer."""
    tokens = [word["word"].strip(" ,.!?:;").casefold() for word in words]
    for i, token in enumerate(tokens):
        if token not in {"offer", "offered"}:
            continue
        context = " ".join(tokens[i : i + 26])
        match = re.match(
            r"offer(?:ed)?\s+(?:of\s+|for\s+)?(\d+(?:\.\d+)?)\s+(million|billion)\s+(pounds|dollars|euros)\b",
            context,
        )
        if not match:
            continue
        prefix_words = len(match.group(0).split())
        currency_idx = i + prefix_words - 1
        num_idx = max(i, currency_idx - 2)
        if currency_idx >= len(words) or any(_offer_sentence_end(w) for w in words[i:currency_idx]):
            continue
        for position in range(currency_idx + 1, min(i + 25, len(tokens) - 1)):
            count = _NUMBER_WORDS.get(tokens[position], tokens[position])
            if not count.isdecimal() or tokens[position + 1] not in {"years", "year", "months", "month", "seasons", "season"}:
                continue
            if not _linked_offer_duration(words, tokens, currency_idx, position):
                continue
            start = float(words[num_idx]["start"])
            reveal = float(words[position]["start"])
            if not start < reveal < min(start + 10.0, duration - 0.8):
                continue
            amount, magnitude, currency = match.groups()
            symbol = {"pounds": "£", "dollars": "$", "euros": "€"}[currency]
            unit = "m" if magnitude == "million" else "bn"
            return VoxCalloutEvent(
                "offer_terms",
                f"{symbol}{amount}{unit}",
                f"{count} {tokens[position + 1]}",
                start,
                min(duration, reveal + 1.9),
                reveal,
            )
    return None


def plan_numeric_anchors(
    words: list[dict[str, Any]],
    duration: float,
) -> list[EditorialEvent]:
    """Extract generalized currency, magnitude, percentage, and duration EditorialEvents."""
    if not words or duration < 2.5:
        return []
    events: list[EditorialEvent] = []
    offer = plan_offer_terms(words, duration)
    if offer is not None:
        m = re.match(r"([£$€]?)(\d+(?:\.\d+)?)(m|bn)", offer.headline)
        num_val = float(m.group(2)) if m else None
        prefix = m.group(1) if m else ""
        suffix = m.group(3).upper() if m else ""
        events.append(
            EditorialEvent(
                kind="diagram",
                start=round(offer.start_sec, 3),
                end=round(min(duration, offer.end_sec), 3),
                decision=f"{offer.headline} · {offer.sublabel}",
                reason="Spoken quantitative offer and term anchor",
                payload={
                    "eyebrow": "OFFER DISCUSSED",
                    "headline": offer.headline.upper() if offer.headline.endswith("m") else offer.headline,
                    "sublabel": offer.sublabel.upper(),
                    "sharing_sec": offer.sharing_sec,
                    "term_offset_sec": round((offer.sharing_sec or offer.start_sec) - offer.start_sec, 3),
                    "numeric_value": num_val,
                    "prefix": prefix,
                    "suffix": suffix,
                    "decimals": 1 if (m and "." in m.group(2)) else 0,
                },
            )
        )

    tokens = [str(w.get("word", "")).strip() for w in words]
    for idx, raw in enumerate(tokens):
        t = float(words[idx].get("start", 0.0))
        if t < 0.8 or t > duration - 1.2:
            continue
        if any(ev.start - 1.5 <= t <= ev.end + 3.0 for ev in events):
            continue
        clean = raw.strip(" ,.!?:;")
        norm_num = _NUMBER_WORDS.get(clean.casefold(), clean)
        next_tok = tokens[idx + 1].strip(" ,.!?:;").casefold() if idx + 1 < len(tokens) else ""
        pct_match = re.fullmatch(r"(\d+(?:\.\d+)?)%", clean)
        curr_match = re.fullmatch(r"([£$€])(\d+(?:\.\d+)?)", norm_num)
        is_scaled = bool(
            re.fullmatch(r"[£$€]?\d+(?:\.\d+)?", norm_num)
            and next_tok in {"million", "billion", "thousand", "percent"}
        )
        if pct_match:
            val = float(pct_match.group(1))
            head = f"{pct_match.group(1)}%"
            prefix, suffix = "", "%"
        elif curr_match and next_tok in {"million", "billion"}:
            val = float(curr_match.group(2))
            prefix = curr_match.group(1)
            suffix = "M" if next_tok == "million" else "BN"
            head = f"{prefix}{curr_match.group(2)}{suffix}"
        elif is_scaled:
            val_str = norm_num.lstrip("£$€")
            val = float(val_str)
            prefix = norm_num[0] if norm_num and norm_num[0] in "£$€" else ""
            suffix = "M" if next_tok == "million" else ("BN" if next_tok == "billion" else ("%" if next_tok == "percent" else "K"))
            head = f"{prefix}{val_str}{suffix}"
        else:
            continue
        ev_end = round(min(duration, t + 3.6), 3)
        if ev_end <= t + 0.4:
            continue
        events.append(
            EditorialEvent(
                kind="diagram",
                start=round(t, 3),
                end=ev_end,
                decision=head,
                reason="Spoken numeric magnitude extracted from transcript",
                payload={
                    "eyebrow": "KEY FIGURE",
                    "headline": head,
                    "sublabel": "",
                    "numeric_value": val,
                    "prefix": prefix,
                    "suffix": suffix,
                    "decimals": 1 if "." in str(val) and not str(val).endswith(".0") else 0,
                },
            )
        )
    return sorted(events, key=lambda ev: ev.start)


def _spoken_ledger_text(words: list[dict[str, Any]], limit: int) -> tuple[str, float | None]:
    """Return the displayed prefix and when all its contributing words have finished."""
    parts = [str(w["word"]).strip(" ,.!?:;") for w in words]
    full = " ".join(parts)
    label = full.strip()[:limit]
    stop = len(full) - len(full.lstrip()) + len(label)
    cursor = 0
    ready = None
    for word, part in zip(words, parts):
        if cursor >= stop:
            break
        cursor += len(part) + 1
        if not part.strip():
            continue
        try:
            start, end = float(word["start"]), float(word["end"])
        except (KeyError, TypeError, ValueError):
            return label, None
        if not (math.isfinite(start) and math.isfinite(end) and 0 <= start < end):
            return label, None
        ready = end if ready is None else max(ready, end)
    return label, ready


def _adjacent_milestone_heading(
    words: list[dict[str, Any]], tokens: list[str], count_idx: int,
) -> list[dict[str, Any]]:
    """Only associate a local contiguous written heading, never a distant capital."""
    stop = {
        "i", "we", "you", "they", "he", "she", "it", "our", "my", "your", "their",
        "the", "a", "an", "this", "that", "these", "those", "for", "at", "in",
        "of", "to", "and", "but", "or", "after", "before", "then", "now",
        "later", "last", "next", "first", "finally", "previously", "recently",
        "over", "under", "about", "around", "almost", "another", "per",
        "from", "within", "during", "between", "not", "plus", "minus", "only",
        "year", "years", "month", "months", "season", "seasons",
    }

    def capital(i: int) -> bool:
        if i < 0:
            return False
        item = tokens[i]
        return bool(item and item[0].isupper() and any(c.isalpha() for c in item)
                    and item.casefold() not in stop and item.casefold() not in _NUMBER_WORDS)

    def boundary(i: int) -> bool:
        return str(words[i].get("word", "")).rstrip().endswith((".", "!", "?", ";", ",", ":"))

    left = count_idx
    while left > 0 and count_idx - left < 3 and capital(left - 1) and not boundary(left - 1):
        left -= 1
    if left == count_idx:
        return []
    previous = left - 1
    # Do not crop a longer name or arbitrarily attribute a shared/listed duration
    # to just its last capitalized item.
    if previous >= 0 and capital(previous):
        raw = str(words[previous].get("word", "")).rstrip()
        if not boundary(previous) or raw.endswith(","):
            return []
    if previous > 0 and tokens[previous].casefold() in {"and", "or", "plus", "&", "/"} and capital(previous - 1):
        if not str(words[previous - 1].get("word", "")).rstrip().endswith((".", "!", "?", ";")):
            return []
    span = words[left:count_idx]
    if len(" ".join(tokens[left:count_idx])) > 24:
        return []  # avoid a partially printed name that suggests a different entity
    # Local adjacency on the spoken clock is required, too. A long pause,
    # overlap, missing or malformed word timing is not proof of association.
    for i in range(left, count_idx):
        start = _numeric_word_time(words[i].get("start"))
        end = _numeric_word_time(words[i].get("end"))
        following = _numeric_word_time(words[i + 1].get("start"))
        if start is None or end is None or following is None or not (start < end <= following <= end + 1.0):
            return []
    return span


def plan_analytical_pillars(
    words: list[dict[str, Any]],
    duration: float,
    *,
    max_pillars: int = 3,
) -> list[EditorialEvent]:
    """Extract parallel analytical clauses and generic duration milestones without hardcoded entities."""
    if not words or duration < 3.5:
        return []

    events: list[EditorialEvent] = []
    # Pattern A: Parallel analytical predicates / short clause progression
    clause_starts = {"want", "continue", "keep", "need", "have", "still", "can", "will", "never", "always"}
    clauses: list[dict[str, Any]] = []
    cur: list[dict[str, Any]] = []
    for idx_w, w in enumerate(words):
        tok = str(w.get("word", "")).strip()
        if not tok:
            continue
        low_tok = re.sub(r"[^a-z]", "", tok.lower())
        next_low = (
            re.sub(r"[^a-z]", "", str(words[idx_w + 1].get("word", "")).lower())
            if idx_w + 1 < len(words)
            else ""
        )
        if cur and len(cur) >= 3 and low_tok in {"and", "but"} and next_low in clause_starts:
            clauses.append(
                {
                    "words": list(cur),
                    "text": " ".join(str(x["word"]).strip(" ,.!?:;") for x in cur),
                    "start": float(cur[0]["start"]),
                    "end": float(cur[-1]["end"]),
                }
            )
            cur = []
        cur.append(w)
        if tok.endswith((".", "!", "?", ",", ";", ":")) or len(cur) >= 12:
            if len(cur) >= 2:
                clauses.append(
                    {
                        "words": list(cur),
                        "text": " ".join(str(x["word"]).strip(" ,.!?:;") for x in cur),
                        "start": float(cur[0]["start"]),
                        "end": float(cur[-1]["end"]),
                    }
                )
            cur = []
    if len(cur) >= 2:
        clauses.append(
            {
                "words": list(cur),
                "text": " ".join(str(x["word"]).strip(" ,.!?:;") for x in cur),
                "start": float(cur[0]["start"]),
                "end": float(cur[-1]["end"]),
            }
        )

    # Detect 2-3 consecutive clauses with parallel predicate starters, keeping the longest run
    aux_stop = {
        "i", "we", "you", "they", "it", "the", "a", "an", "and", "but", "so", "that",
        "to", "for", "of", "in", "at", "do", "also", "want", "continue", "keep",
        "play", "playing", "need", "have", "still", "can", "will", "never", "always",
    }
    best_parallel: list[dict[str, Any]] = []
    parallel_nodes: list[dict[str, Any]] = []
    for cl in clauses:
        cl_tokens = [re.sub(r"[^a-z]", "", str(x["word"]).lower()) for x in cl["words"]]
        has_parallel = any(t in clause_starts for t in cl_tokens[:6])
        if not has_parallel:
            if len(parallel_nodes) > len(best_parallel):
                best_parallel = list(parallel_nodes)
            parallel_nodes = []
            continue
        if parallel_nodes and cl["start"] - parallel_nodes[-1]["start"] > 10.0:
            if len(parallel_nodes) > len(best_parallel):
                best_parallel = list(parallel_nodes)
            parallel_nodes = []
        concrete_words = [
            x for x in cl["words"]
            if re.sub(r"[^a-z0-9]", "", str(x["word"]).lower()) not in aux_stop
        ]
        if len(concrete_words) >= 2:
            chosen = concrete_words[:3]
        else:
            fallback_words = [
                x for x in cl["words"]
                if re.sub(r"[^a-z0-9]", "", str(x["word"]).lower()) not in {"i", "we", "you", "they", "it", "the", "a", "an", "and", "but", "so", "that", "to", "for", "of", "in", "at", "do", "also"}
            ]
            chosen = fallback_words[:3] or cl["words"][:3]
        label, ready = _spoken_ledger_text(chosen, 26)
        if len(label) >= 4 and ready is not None:
            parallel_nodes.append({
                "label": label, "start": round(float(chosen[0]["start"]), 3),
                "end": round(cl["end"], 3), "label_ready": ready,
            })
        if len(parallel_nodes) >= max_pillars:
            if len(parallel_nodes) > len(best_parallel):
                best_parallel = list(parallel_nodes)
            parallel_nodes = []
    if len(parallel_nodes) > len(best_parallel):
        best_parallel = list(parallel_nodes)
    parallel_nodes = best_parallel

    if len(parallel_nodes) >= 2 and (parallel_nodes[-1]["start"] - parallel_nodes[0]["start"]) >= 1.5:
        ev_start = round(max(0.0, parallel_nodes[0]["start"]), 3)
        ev_end = round(min(duration, parallel_nodes[-1]["end"] + 1.4), 3)
        if ev_end > ev_start + 1.2:
            events.append(
                EditorialEvent(
                    kind="ledger",
                    start=ev_start,
                    end=ev_end,
                    decision=" · ".join(n["label"] for n in parallel_nodes),
                    reason="Parallel analytical clauses extracted from transcript",
                    payload={
                        "pattern": "parallel_clauses",
                        "nodes": [
                            {
                                "label": n["label"], "start": n["start"],
                                "offset": round(n["start"] - ev_start, 3),
                                "label_ready_offset": max(0.0, n["label_ready"] - ev_start),
                            }
                            for n in parallel_nodes
                        ],
                    },
                )
            )

    # Pattern B: Generic temporal duration milestones ([Capitalized Span <=3]? + [Count] + [years|months|seasons])
    dur_units = {"years", "year", "months", "month", "seasons", "season"}
    milestones: list[dict[str, Any]] = []
    tokens_clean = [str(w.get("word", "")).strip(" ,.!?:;") for w in words]
    for idx, tok in enumerate(tokens_clean):
        norm_c = _NUMBER_WORDS.get(tok.casefold(), tok)
        if not re.fullmatch(r"\d+(?:\.\d+)?", norm_c):
            continue
        if idx + 1 >= len(tokens_clean):
            continue
        unit_tok = tokens_clean[idx + 1].casefold()
        if unit_tok not in dur_units:
            continue
        # A written label must be local to this count, with no intervening phrase.
        # When the association is uncertain, show the spoken duration only.
        cap_span = _adjacent_milestone_heading(words, tokens_clean, idx)
        entity, entity_ready = _spoken_ledger_text(cap_span, 24)
        # Count alone cannot license the duration unit. Use the exact source
        # word ends; leave the original rail and node activation on their clocks.
        _, duration_ready = _spoken_ledger_text(words[idx:idx + 2], len(tok) + len(unit_tok) + 1)
        if duration_ready is None or (entity and entity_ready is None):
            continue
        dur_label = f"{norm_c} {unit_tok.upper()}"
        node_start = float(words[idx]["start"])
        node_end = float(words[idx + 1]["end"])
        if milestones and node_start - milestones[-1]["start"] < 1.2:
            continue
        milestones.append(
            {
                "label": entity or dur_label,
                "sublabel": dur_label if entity else "",
                "label_ready": max(node_start, entity_ready) if entity_ready is not None else duration_ready,
                "duration_ready": duration_ready,
                "start": round(node_start, 3),
                "end": round(node_end, 3),
            }
        )
        if len(milestones) >= max_pillars:
            break

    if len(milestones) >= 2 and not events:
        ev_start = round(max(0.0, milestones[0]["start"]), 3)
        ev_end = round(min(duration, milestones[-1]["end"] + 1.8), 3)
        if ev_end > ev_start + 1.2:
            events.append(
                EditorialEvent(
                    kind="ledger",
                    start=ev_start,
                    end=ev_end,
                    decision=" · ".join(m["label"] for m in milestones),
                    reason="Generic temporal duration milestones extracted from transcript",
                    payload={
                        "pattern": "temporal_milestones",
                        "nodes": [
                            {
                                "label": m["label"],
                                "sublabel": m["sublabel"],
                                "start": m["start"],
                                "offset": round(m["start"] - ev_start, 3),
                                "label_ready_offset": max(0.0, m["label_ready"] - ev_start),
                                **({"sublabel_ready_offset": max(0.0, m["duration_ready"] - ev_start)}
                                   if m["sublabel"] else {}),
                            }
                            for m in milestones
                        ],
                    },
                )
            )
    return events


def extract_behind_subject_anchor(
    words: list[dict[str, Any]],
    duration: float,
    face_obs: list[Any] | None = None,
    *,
    skip_ranges: list[tuple[float, float]] | None = None,
) -> EditorialEvent | None:
    """Pick at most 1 concise high-salience spoken anchor when face geometry allows behind-subject depth."""
    if not words or duration < 3.0:
        return None
    if face_obs:
        # Check face_width_ratio <= 0.40 on clear/wide shots assuming display headline spans ~0.85 of frame width
        widths = [float(f[2]) * 0.78 for f in face_obs if len(f) >= 3]
        if widths and (float(np.percentile(widths, 25)) / 0.85) > 0.40:
            return None

    for w in words:
        t = float(w.get("start", 0.0))
        if t < 0.8 or t > duration - 1.6:
            continue
        if skip_ranges and any(s0 - 0.3 <= t <= s1 + 0.3 for s0, s1 in skip_ranges):
            continue
        raw_orig = str(w.get("word", "")).strip()
        raw = raw_orig.strip(" ,.!?:;\"'")
        clean = re.sub(r"[^A-Za-z0-9£$€%]+", "", raw)
        if not (4 <= len(clean) <= 12):
            continue
        if clean.casefold() in _STOPWORDS or clean.casefold() in {"million", "billion", "thousand", "percent"}:
            continue
        if is_emphasis_token(raw_orig) or clean.casefold() in EMPHASIS_WORDS:
            ev_s = round(max(0.15, t - 0.10), 3)
            ev_e = round(min(duration, t + 2.4), 3)
            if ev_e > ev_s + 0.8:
                disp = clean.upper()
                return EditorialEvent(
                    kind="depth_title",
                    start=ev_s,
                    end=ev_e,
                    decision=disp,
                    reason="High-salience spoken anchor in clear background margin",
                    payload={"text": disp},
                )
    return None


def render_offer_terms(width, height, event, time, scale):
    """Place verified terms in a lower editorial panel, outside the spoken-word lane."""
    layer = Image.new("RGBA", (width,height))
    draw = ImageDraw.Draw(layer)
    left = round(width*.055)
    top = round(height*.699)
    right = round(width*.83)
    bottom = round(height*.777)
    accent = (226,187,132)
    ink = (250,242,228)
    entering = min(1.,(time-event.start_sec)/.19)
    leaving = min(1.,(event.end_sec-time)/.24)
    alpha = round(245*min(entering,leaving))
    draw.rectangle((left,top,right,bottom),fill=(24,22,20,alpha))
    draw.rectangle((left,top,left+round((right-left)*entering),top+max(1,round(3*scale))),fill=(*accent,alpha))
    label = load_editorial_font("Inter",max(12,round(23*scale)),weight=700)
    value = load_editorial_font("Playfair Display",max(19,round(66*scale)),weight=700)
    for index,(caption,text) in enumerate((("OFFER DISCUSSED",event.headline),("TERM",event.sublabel))):
        if index and time < event.sharing_sec:
            break
        x = left+round(24*scale)+(right-left)*index//2
        draw.text((x,top+round(14*scale)),caption,font=label,fill=(*accent,alpha))
        draw.text((x,top+round(38*scale)),text,font=value,fill=(*ink,alpha))
    return layer


def render_vox_callout_overlay(
    width: int,
    height: int,
    event: VoxCalloutEvent,
    t_out: float,
    *,
    safe_top: int = 130,
    protected_bottom: int = 0,
    scale_factor: float = 1.0,
) -> Image.Image | None:
    """Render an authentic paper-cutout editorial card with controlled 18fps stop-motion snap."""
    if t_out < event.start_sec or t_out > event.end_sec:
        return None

    if event.kind == "offer_terms":
        return render_offer_terms(width, height, event, t_out, scale_factor)

    # Quantize animation progress to ~18 fps steps for signature Vox stop-motion feel
    rel = t_out - event.start_sec
    dur = max(0.4, event.end_sec - event.start_sec)
    q_rel = round(rel * 18.0) / 18.0
    in_p = min(1.0, max(0.0, q_rel / 0.24))
    out_p = min(1.0, max(0.0, (event.end_sec - t_out) / 0.20))
    ease = (1.0 - (1.0 - in_p) ** 3) * out_p
    if ease <= 0.02:
        return None

    canvas = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(canvas)

    if event.kind == "folder_diagram":
        # A full graphic insert above the caption band. Keep the source attribution strip visible.
        # Draw at a design width of 540 for resolution-independent coordinates.
        factor = width/540
        def pt(x,y):
            return (round(x*factor),round(y*factor))
        def font(px,weight=600):
            return load_editorial_font("Inter",round(px*factor),weight=weight)
        ink=(246,243,232,255)
        accent=(249,172,109,255)
        bottom=height-protected_bottom-1
        draw.rectangle((0,0,width,bottom),fill=(22,30,41,255))
        draw.text(pt(42,145),"Folder structure",font=font(44,760),fill=ink)
        # Draw the folder tab and body, then reveal the link to its contained record.
        draw.line([pt(54,293),pt(54,266),pt(101,266),pt(113,279),pt(179,279),pt(179,302)],
                  fill=accent,width=max(2,round(3*factor)))
        draw.rounded_rectangle((*pt(54,293),*pt(181,372)),radius=round(8*factor),
                               outline=accent,width=max(2,round(3*factor)))
        draw.text(pt(206,308),event.headline,font=font(34,700),fill=ink)
        reveal=min(1.,max(0.,(rel-.25)/.65))
        draw.line([pt(116,373),pt(116,373+78*reveal)],fill=accent,width=max(2,round(3*factor)))
        if reveal>.75:
            draw.line([pt(116,451),pt(181,451)],fill=accent,width=max(2,round(3*factor)))
            draw.rounded_rectangle((*pt(184,422),*pt(229,480)),radius=round(4*factor),
                                   outline=ink,width=max(2,round(3*factor)))
            draw.text(pt(249,426),event.sublabel,font=font(34,700),fill=ink)
        if event.sharing_sec is not None and t_out>=event.sharing_sec:
            text = event.sharing_text or "Sharing is handled by folders"
            size = 24
            room = width - pt(108, 0)[0]
            while size > 16 and draw.textlength(text, font=font(size)) > room:
                size -= 1
            if draw.textlength(text, font=font(size)) <= room:
                draw.text(pt(54,493),text,font=font(size),fill=accent)
        canvas.putalpha(canvas.getchannel("A").point(lambda a:round(a*ease)))
        return canvas

    sub_font = load_editorial_font("DM Sans", max(12, int(round(20 * scale_factor))), weight=700)
    head_font = load_editorial_font(
        "Playfair Display" if event.kind == "entity_cutout" else "DM Sans",
        max(22, int(round((46 if event.kind == "stat_card" else 42) * scale_factor))),
        weight=700,
        italic=(event.kind == "entity_cutout"),
    )

    pad_x = max(18, int(round(32 * scale_factor)))
    pad_y = max(12, int(round(22 * scale_factor)))
    rail = event.percent_rail if event.kind == "stat_bar" else None
    # Unhydrated dictionaries, legacy/manual events, and bad timing must
    # degrade to text. Never infer a scale by reparsing the printed label.
    if not (
        isinstance(rail, _PercentRail)
        and type(rail.fraction) in (int, float)
        and type(rail.unit_start_sec) in (int, float)
        and 0 <= rail.fraction <= 1
        and event.start_sec - 0.005 <= rail.unit_start_sec < event.end_sec
    ):
        rail = None
    unit = event.spoken_percent_start_sec
    clocked_unit = (
        event.kind == "stat_bar" and type(unit) in (int, float)
        and event.start_sec - 0.005 <= unit < event.end_sec
        and (event.percent_rail is None or (rail is not None and rail.unit_start_sec == unit))
    )
    # Reserve the final geometry once. On the number beat there is no unit ink or
    # yellow highlight under the not-yet-spoken word; the number never jumps.
    layout_headline = event.headline + " PERCENT" if clocked_unit else event.headline
    visible_headline = layout_headline if not clocked_unit or t_out >= unit else event.headline
    spacing = 0.8 * scale_factor
    sw, sh = measure_tracked_text(draw, event.sublabel, sub_font, letter_spacing=2.2 * scale_factor)
    hw, hh = measure_tracked_text(draw, layout_headline, head_font, letter_spacing=spacing)
    visible_w = (hw if visible_headline == layout_headline else
                 measure_tracked_text(draw, visible_headline, head_font, letter_spacing=spacing)[0])
    extra_bar_h = int(round(26 * scale_factor)) if rail is not None or event.kind == "timeline_node" else 0
    card_w = min(int(width * 0.78), max(sw, hw, int(round(280 * scale_factor))) + pad_x * 2)
    card_h = sh + hh + pad_y * 2 + int(round(16 * scale_factor)) + extra_bar_h

    # Position cleanly in upper clear space above speaker's forehead / top HUD safe zone
    slide_px = int(round((1.0 - in_p) * 18.0 * scale_factor))
    x0 = (width - card_w) // 2
    y0 = max(safe_top + int(round(18 * scale_factor)), int(round(height * 0.145))) + slide_px
    x1 = x0 + card_w
    y1 = y0 + card_h

    alpha = int(round(244 * ease))
    shadow_alpha = int(round(135 * ease))
    off = max(5, int(round(9 * scale_factor)))

    # Cutout layered shadow
    draw.rectangle([(x0 + off, y0 + off), (x1 + off, y1 + off)], fill=(12, 14, 18, shadow_alpha))
    # Paper collage warm off-white sheet with subtle halftone border
    draw.rectangle(
        [(x0, y0), (x1, y1)],
        fill=(244, 239, 230, alpha),
        outline=(206, 198, 182, alpha),
        width=max(1, int(round(2 * scale_factor))),
    )

    # Top vermilion editorial accent strip + highlighter band
    strip_h = max(4, int(round(6 * scale_factor)))
    draw.rectangle([(x0, y0), (x0 + int(card_w * in_p), y0 + strip_h)], fill=(220, 38, 38, alpha))

    # Amber editorial highlighter swipe behind headline
    hl_y0 = y0 + pad_y + sh + int(round(10 * scale_factor))
    hl_y1 = hl_y0 + hh + int(round(8 * scale_factor))
    hl_w = int(round((visible_w + int(16 * scale_factor)) * min(1.0, in_p * 1.15)))
    hl_x0 = x0 + (card_w - hw) // 2 - int(round(8 * scale_factor))
    draw.rectangle([(hl_x0, hl_y0), (hl_x0 + hl_w, hl_y1)], fill=(250, 204, 21, int(round(180 * ease))))

    # Subtle paper fiber speckles deterministically seeded
    rng = np.random.default_rng(zlib.crc32(layout_headline.encode()))
    n_dots = 28
    xs = rng.integers(x0 + 4, max(x0 + 5, x1 - 4), size=n_dots)
    ys = rng.integers(y0 + strip_h + 2, max(y0 + strip_h + 3, y1 - 4), size=n_dots)
    for dx, dy in zip(xs, ys):
        draw.point((int(dx), int(dy)), fill=(160, 148, 130, int(round(90 * ease))))

    # Typography
    draw_tracked_text(
        draw,
        (x0 + (card_w - sw) // 2, y0 + pad_y),
        event.sublabel,
        sub_font,
        (185, 28, 28, alpha),
        letter_spacing=2.2 * scale_factor,
    )
    draw_tracked_text(
        draw,
        (x0 + (card_w - hw) // 2, hl_y0 + int(round(2 * scale_factor))),
        visible_headline,
        head_font,
        (24, 24, 27, alpha),
        letter_spacing=spacing,
    )
    if rail is not None and t_out >= rail.unit_start_sec:
        bx0, bx1 = x0 + pad_x, x1 - pad_x
        by = hl_y1 + int(round(12 * scale_factor))
        bh = max(4, int(round(7 * scale_factor)))
        # The full scale and measured fill appear together after the unit.
        # Changing their contrast, not their lengths, preserves the ratio on every frame.
        strength = min(1.0, max(0.0, (t_out - rail.unit_start_sec) / 0.16))
        if strength > 0 and bx1 >= bx0:
            def ink(color: tuple[int, int, int]) -> tuple[int, int, int, int]:
                return (*tuple(round(a + (b - a) * strength)
                               for a, b in zip((244, 239, 230), color)), alpha)
            draw.rectangle([(bx0, by), (bx1, by + bh)], fill=ink((214, 206, 192)))
            # PIL rectangle endpoints are inclusive; zero must paint no fill pixels.
            fill_w = round((bx1 - bx0 + 1) * rail.fraction)
            if fill_w:
                draw.rectangle([(bx0, by), (bx0 + fill_w - 1, by + bh)], fill=ink((220, 38, 38)))
    elif event.kind == "timeline_node":
        tx0 = x0 + pad_x
        tx1 = x1 - pad_x
        ty = hl_y1 + int(round(15 * scale_factor))
        r = max(4, int(round(6 * scale_factor)))
        draw.line([(tx0, ty), (tx1, ty)], fill=(120, 113, 102, alpha), width=max(1, int(round(2 * scale_factor))))
        for frac, active_dot in ((0.0, False), (0.5, False), (min(1.0, in_p), True)):
            nx = tx0 + int(round((tx1 - tx0) * frac))
            col = (220, 38, 38, alpha) if active_dot else (68, 64, 60, alpha)
            draw.ellipse([(nx - r, ty - r), (nx + r, ty + r)], fill=col)
    return canvas
