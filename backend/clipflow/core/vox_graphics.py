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
class VoxCalloutEvent:
    kind: str  # "stat_card" | "entity_cutout" | "quote_callout"
    headline: str
    sublabel: str
    start_sec: float
    end_sec: float
    sharing_sec: float | None = None


_STOPWORDS = {
    "while", "about", "there", "these", "those", "their", "would", "could",
    "should", "actually", "really", "mostly", "still", "because", "though",
    "thank", "every", "thing", "when", "they", "what", "make", "that",
}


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
        t = float(w.get("start", 0.0))
        if t < min_start or t > out_duration - 2.4:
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
        ctx_words = [
            str(words_remapped[k].get("word", "")).strip()
            for k in range(max(0, idx - 2), min(len(words_remapped), idx + 4))
        ]
        sub = " ".join(ctx_words).strip(" ,.;:!?")
        kind = "timeline_node" if is_timeline else ("stat_bar" if is_scaled_stat else "stat_card")
        events.append(
            VoxCalloutEvent(
                kind=kind,
                headline=headline[:24],
                sublabel=sub[:40],
                start_sec=round(t, 2),
                end_sec=round(min(out_duration - 0.3, t + 3.4), 2),
            )
        )

    # Illustrate containment only when the speaker links an entry to a folder.
    terms = [str(w["word"]).strip(" ,.!?:;").casefold() for w in words_remapped]
    for idx, term in enumerate(terms):
        if term not in {"folder","folders"}:
            continue
        t = float(words_remapped[idx]["start"])
        preceding = [terms[k] for k in range(max(0,idx-22),idx) if t-words_remapped[k]["start"]<8]
        if not {"entry","into"}.issubset(preceding):
            continue
        sharing = next((words_remapped[k]["start"] for k in range(idx+1,len(terms))
                        if terms[k]=="sharing" and words_remapped[k]["start"]-t < 8),None)
        end = min(out_duration,t+7,sharing+2.2 if sharing else t+4)
        events.insert(0,VoxCalloutEvent("folder_diagram","Folder","Entry",t,end,sharing))
        break

    return sorted(events[:max_callouts], key=lambda ev: ev.start_sec)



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
        if currency_idx >= len(words):
            continue
        for position in range(currency_idx + 1, min(i + 25, len(tokens) - 1)):
            count = _NUMBER_WORDS.get(tokens[position], tokens[position])
            if not count.isdecimal() or tokens[position + 1] not in {"years", "year", "months", "month", "seasons", "season"}:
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
            (str(x["word"]).strip(" ,.!?:;"), float(x["start"]))
            for x in cl["words"]
            if re.sub(r"[^a-z0-9]", "", str(x["word"]).lower()) not in aux_stop
        ]
        if len(concrete_words) >= 2:
            chosen = concrete_words[-3:] if len(concrete_words) <= 3 else concrete_words[:3]
            label_words = [cw[0] for cw in chosen]
            node_t = chosen[0][1]
        else:
            fallback_words = [
                (str(x["word"]).strip(" ,.!?:;"), float(x["start"]))
                for x in cl["words"]
                if re.sub(r"[^a-z0-9]", "", str(x["word"]).lower()) not in {"i", "we", "you", "they", "it", "the", "a", "an", "and", "but", "so", "that", "to", "for", "of", "in", "at", "do", "also"}
            ]
            chosen = fallback_words[:3] or [(str(x["word"]).strip(" ,.!?:;"), float(x["start"])) for x in cl["words"][:3]]
            label_words = [cw[0] for cw in chosen]
            node_t = chosen[0][1]
        label = " ".join(label_words).strip()
        if len(label) >= 4:
            parallel_nodes.append({"label": label[:26], "start": round(node_t, 3), "end": round(cl["end"], 3)})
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
                            {"label": n["label"], "start": n["start"], "offset": round(n["start"] - ev_start, 3)}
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
        # Look back up to 4 tokens for a generic capitalized proper/entity span (purely casing-based)
        cap_span: list[str] = []
        for back in range(max(0, idx - 4), idx):
            cand = tokens_clean[back]
            if cand and cand[0].isupper() and cand.casefold() not in {"i", "the", "a", "an", "for", "at", "in", "of", "and", "but", "after", "before"}:
                cap_span.append(cand)
            elif cap_span:
                break
        entity = " ".join(cap_span[-3:]) if cap_span else ""
        dur_label = f"{norm_c} {unit_tok.upper()}"
        node_start = float(words[idx]["start"])
        node_end = float(words[idx + 1]["end"])
        if milestones and node_start - milestones[-1]["start"] < 1.2:
            continue
        milestones.append(
            {
                "label": entity[:24] if entity else dur_label,
                "sublabel": dur_label if entity else "",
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
            draw.text(pt(54,493),"Sharing is handled by folders",font=font(24),fill=accent)
        canvas.putalpha(canvas.getchannel("A").point(lambda a:round(a*ease)))
        return canvas

    sub_font = load_editorial_font("DM Sans", max(12, int(round(20 * scale_factor))), weight=700)
    head_font = load_editorial_font(
        "Playfair Display" if event.kind == "entity_cutout" else "DM Sans",
        max(22, int(round((46 if event.kind == "stat_card" else 42) * scale_factor))),
        weight=700,
        italic=(event.kind == "entity_cutout"),
    )

    sw, sh = measure_tracked_text(draw, event.sublabel, sub_font, letter_spacing=2.2 * scale_factor)
    hw, hh = measure_tracked_text(draw, event.headline, head_font, letter_spacing=0.8 * scale_factor)

    pad_x = max(18, int(round(32 * scale_factor)))
    pad_y = max(12, int(round(22 * scale_factor)))
    extra_bar_h = int(round(26 * scale_factor)) if event.kind in {"stat_bar", "timeline_node"} else 0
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
    hl_w = int(round((hw + int(16 * scale_factor)) * min(1.0, in_p * 1.15)))
    hl_x0 = x0 + (card_w - hw) // 2 - int(round(8 * scale_factor))
    draw.rectangle([(hl_x0, hl_y0), (hl_x0 + hl_w, hl_y1)], fill=(250, 204, 21, int(round(180 * ease))))

    # Subtle paper fiber speckles deterministically seeded
    rng = np.random.default_rng(zlib.crc32(event.headline.encode()))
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
        event.headline,
        head_font,
        (24, 24, 27, alpha),
        letter_spacing=0.8 * scale_factor,
    )
    if event.kind == "stat_bar":
        bx0 = x0 + pad_x
        bx1 = x1 - pad_x
        by = hl_y1 + int(round(12 * scale_factor))
        bh = max(4, int(round(7 * scale_factor)))
        draw.rectangle([(bx0, by), (bx1, by + bh)], fill=(214, 206, 192, alpha))
        fill_w = int(round((bx1 - bx0) * min(1.0, in_p * 1.1) * 0.84))
        draw.rectangle([(bx0, by), (bx0 + fill_w, by + bh)], fill=(220, 38, 38, alpha))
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
