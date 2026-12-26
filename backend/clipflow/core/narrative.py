"""Sentence-grounded editorial evidence. Scores are ranking features, never viewer metrics."""
from functools import lru_cache
import logging
import re

import numpy as np

log = logging.getLogger(__name__)
PROMO = re.compile(r"\b(sponsored by|our sponsor|use (?:my|our|the) code|discount code|link in (?:the )?description|shop now|limited.time offer)\b", re.I)
DEPENDENT = re.compile(
    r"^(?:and|but|so (?:yeah|he|she|they|it)|he|she|his|her|it|this|that|they|them|which|because|then|after that|yeah|like|obviously|anyway|while i'm at it|aur phir|toh usne|uske baad)\b",
    re.I,
)
FILL = re.compile(r"^(?:yeah|yep|okay|right|sure|totally|obviously|uh|um|i mean|exactly|fine|ugh)[.!?, ]*$", re.I)
INTERRUPT = re.compile(r"\b(check the mic|can you hear me|hang on a minute|welcome back|we'll be right back|technical difficulties)\b", re.I)
TRAILING_INCOMPLETE = re.compile(r"(?:[,:;\-—]|\.\.\.|…)\s*$")
REACTION_TAIL = re.compile(
    r"^(?:oh(?: my god| wow| no| man)?|wow|no way|haha(?:ha)?|really|wait what|what|that'?s crazy|insane|unbelievable|bro|literally|exact(?:ly)?|same|true|damn|whoa)[.!?, ]*$",
    re.I,
)


def sponsor_requested(campaign):
    if campaign is None:
        return False
    brief = ' '.join(str(getattr(campaign, k, '') or '') for k in ('editing_rules','eligibility_requirements','footage_rules'))
    return bool(re.search(r'\b(?:include|feature|retain|keep|required)\s+(?:the |a |our )?(?:sponsor(?:ed)? (?:read|segment|message)|advertisement)\b|\bsponsor read (?:is )?required\b',brief,re.I)) and not bool(re.search(r"\b(?:do not|never|don't) (?:include|feature|keep) (?:the |a )?sponsor",brief,re.I))


@lru_cache(maxsize=1)
def local_encoder(model):
    from transformers import AutoModel, AutoTokenizer
    return (AutoTokenizer.from_pretrained(model,local_files_only=True,trust_remote_code=False),
            AutoModel.from_pretrained(model,local_files_only=True,trust_remote_code=False).eval())


def sentence_vectors(texts, model):
    if not model:
        return None
    try:
        import torch
        tokenizer, encoder = local_encoder(model)
        vectors = []
        with torch.inference_mode():
            for offset in range(0,len(texts),24):
                tokens = tokenizer(texts[offset:offset+24],padding=True,truncation=True,max_length=128,return_tensors="pt")
                mask = tokens["attention_mask"].unsqueeze(-1)
                hidden = encoder(**tokens).last_hidden_state
                avg = (hidden*mask).sum(1)/mask.sum(1).clamp(min=1)
                vectors.extend(torch.nn.functional.normalize(avg).cpu().numpy())
        return np.asarray(vectors)
    except (ImportError,OSError,ValueError,RuntimeError) as exc:
        log.warning("Local sentence encoder unavailable, using transcript features (%s)",type(exc).__name__)
        return None


class NarrativeEvidence:
    def __init__(self, sentences, model):
        self.lines = [s.text.strip() for s in sentences]
        self.tokens = [set(re.findall(r"\b\w{4,}\b",s.lower())) - {
            "with","that","this","what","have","just","like","they","then","there","really","about","would",
            "could","think","some","because","them","going","when","from","been","only","your","were",
        } for s in self.lines]
        self.vectors = sentence_vectors(self.lines,model)

    def suggest_end(self, i, j):
        """Return extended ending index when the immediately following beat is a brief genuine reaction."""
        if j + 1 < len(self.lines):
            nxt = self.lines[j + 1].strip()
            if nxt and len(nxt.split()) <= 5 and REACTION_TAIL.match(nxt):
                return j + 1
        return j

    def verdict(self, adjustment, opening, ending, lines):
        """Classify standalone story readiness honestly as keep, extend_for_reaction, or skip."""
        unresolved = bool(DEPENDENT.match(opening))
        incomplete = bool(TRAILING_INCOMPLETE.search(ending)) or ending.endswith("?")
        if adjustment <= -26.0 or (unresolved and incomplete) or (len(lines) == 1 and incomplete):
            return "skip"
        return "keep"

    def assess(self, i, j):
        opening, ending = self.lines[i], self.lines[j]
        lines = self.lines[i:j + 1]
        linked = sum(bool(self.tokens[k] & self.tokens[k + 1]) for k in range(i, j)) / max(1, j - i)
        if self.vectors is not None and j > i:
            vectors = self.vectors[i:j + 1]
            linked = float(np.mean(np.max(vectors[1:] @ vectors[:1].T, axis=1)))
        closure = 0.0
        if self.vectors is not None and j > i:
            # Does the ending return to this subject? Does the next sentence continue it more strongly?
            closure = float(self.vectors[i] @ self.vectors[j])
            if j + 1 < len(self.lines):
                closure -= float(self.vectors[j] @ self.vectors[j + 1]) * 0.5
        explicit = bool(
            re.search(r"\b(?:[A-Z][a-z]+[A-Z]\w*|[A-Z]{2,}|[A-Z][a-z]+|\d+)\b", opening.partition(" ")[2])
        )
        trailing_incomplete = bool(TRAILING_INCOMPLETE.search(ending))
        developed = j > i and len(ending.split()) >= 5 and ending.rstrip('”"').endswith((".", "!", "।")) and not trailing_incomplete
        answered = "?" in opening and developed
        filler = sum(bool(FILL.match(s)) for s in lines) / len(lines)
        distinct = len(set(s.lower() for s in lines)) / len(lines)
        reaction_cutoff = self.suggest_end(i, j) > j
        # Reward an introduced topic revisited by later sentences. Penalize interruptions,
        # dangling punctuation, cut-off reactions, and incomplete boundaries.
        adjustment = (
            24 * linked + 18 * closure + 8 * explicit + 8 * developed + 5 * answered - 15 * filler
            - 12 * (1 - distinct) - 18 * bool(DEPENDENT.match(opening))
            - 15 * bool(INTERRUPT.search(" ".join(lines))) - 14 * (not developed)
            - 10 * (ending.endswith("?") or bool(FILL.match(ending)))
            - 12 * trailing_incomplete
            - 8 * reaction_cutoff
        )
        if re.search(r"\b(?:hang on|let me see|gonna see|we'll see|hold on|in a minute)\b", ending, re.I):
            adjustment -= 22
        if i and not self.lines[i - 1].rstrip('”"').endswith((".", "!", "?", "।")):
            adjustment -= 10
        story_verdict = "extend_for_reaction" if (reaction_cutoff and adjustment > -26.0) else self.verdict(adjustment, opening, ending, lines)
        detail = (
            f"opening names subject={explicit}, developed ending={developed}, answer follows question={answered}, "
            f"topic continuity={linked:.2f}, filler={filler:.2f}, reaction_cutoff={reaction_cutoff}, verdict={story_verdict}"
        )
        return adjustment, detail
