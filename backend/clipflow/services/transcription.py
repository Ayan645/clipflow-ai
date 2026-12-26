from __future__ import annotations

import gc
import hashlib
import inspect
import json
import logging
from pathlib import Path
import re
from typing import Any, Callable
import wave
import zlib

import numpy as np
from sqlalchemy import delete

from clipflow.config import Settings
from clipflow.core.hardware import detect_hardware
from clipflow.db.database import DatabaseManager
from clipflow.db.models import SourceMedia, TranscriptSegment
from clipflow.core.language import detect_script_profile, normalize_language
from clipflow.services.ingestion import extract_audio_wav, probe_media, staged_file, verify_source_file

logger = logging.getLogger("clipflow.transcription")

HINGLISH_PROMPT = (
    "Natural Indian creator / podcast conversation mixing Hindi and English (Hinglish), "
    "for example: matlab, yaar, basically, dekho, growth, revenue."
)

_NON_SPEECH_ARTIFACT_RE = re.compile(
    r"^\s*(?:[\[(](?:music|applause|laughter|silence|cheering|noise|sfx|sound|audio|sighs|groans).*[\])]|[♪♫.…!?,~\s-]+)\s*$",
    re.I,
)
_PHANTOM_OUTRO_RE = re.compile(
    r"\b(?:thank you(?: so much)? for watching|thanks for watching|please subscribe|like and subscribe|"
    r"subtitles by|amara\.org|translated by|captions by|copyright|all rights reserved)\b",
    re.I,
)
_REPEAT_LOOP_RE = re.compile(r"(.{2,16}?)\1{4,}")


def _segment_mean_word_prob(seg: dict[str, Any]) -> float | None:
    probs = [float(w["probability"]) for w in (seg.get("words") or []) if w.get("probability") is not None]
    if not probs:
        return None
    return sum(probs) / len(probs)


def filter_hallucinated_segments(raw_segments: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], int]:
    """Filter Whisper music/silence/loop hallucinations while keeping trusted minimal segments intact."""
    kept: list[dict[str, Any]] = []
    dropped = 0
    for seg in raw_segments:
        text = str(seg.get("text") or "").strip()
        if not text:
            continue
        nsp = seg.get("no_speech_prob")
        logp = seg.get("avg_logprob")
        cr = seg.get("compression_ratio")
        word_p = _segment_mean_word_prob(seg)
        has_telemetry = any(v is not None for v in (nsp, logp, cr))

        if _NON_SPEECH_ARTIFACT_RE.match(text):
            dropped += 1
            continue
        if _REPEAT_LOOP_RE.search(text.replace(" ", "")) and (cr is None or float(cr) >= 2.4):
            dropped += 1
            continue
        if has_telemetry:
            nsp_val = float(nsp) if nsp is not None else 0.0
            logp_val = float(logp) if logp is not None else 0.0
            cr_val = float(cr) if cr is not None else 1.0
            if nsp_val >= 0.85:
                dropped += 1
                continue
            if nsp_val >= 0.72 and (logp_val <= -0.65 or (word_p is not None and word_p < 0.40)):
                dropped += 1
                continue
            if cr_val >= 3.0 or (cr_val >= 2.40 and logp_val <= -0.75):
                dropped += 1
                continue
            if logp is not None and logp_val <= -1.35 and (word_p is None or word_p < 0.30):
                dropped += 1
                continue
            if _PHANTOM_OUTRO_RE.search(text) and (nsp_val >= 0.45 or logp_val <= -0.75):
                dropped += 1
                continue

        clone = dict(seg)
        clone["segment_index"] = len(kept)
        kept.append(clone)
    return kept, dropped


def assess_transcript_reliability(
    segments: list[dict[str, Any]],
    *,
    detected_language: str,
    explicit_hint: str,
    container_language: str | None,
    language_probe: dict[str, Any] | None = None,
    filtered_count: int = 0,
    duration_sec: float = 0.0,
) -> dict[str, Any]:
    """Evaluate acoustic & decoder evidence to block unreliable automatic copy/captions."""
    reasons: list[str] = []
    full_text = " ".join(str(s.get("text") or "").strip() for s in segments).strip()
    total_words = sum(len(str(s.get("text") or "").split()) for s in segments)
    logps = [float(s["avg_logprob"]) for s in segments if s.get("avg_logprob") is not None]
    nsps = [float(s["no_speech_prob"]) for s in segments if s.get("no_speech_prob") is not None]
    crs = [float(s["compression_ratio"]) for s in segments if s.get("compression_ratio") is not None]
    word_probs = [p for s in segments if (p := _segment_mean_word_prob(s)) is not None]

    mean_logp = round(sum(logps) / len(logps), 4) if logps else None
    mean_nsp = round(sum(nsps) / len(nsps), 4) if nsps else None
    mean_cr = round(sum(crs) / len(crs), 4) if crs else None
    mean_wp = round(sum(word_probs) / len(word_probs), 4) if word_probs else None

    if not segments or total_words == 0:
        if filtered_count > 0:
            reasons.append("all_segments_filtered_as_hallucination")
        else:
            reasons.append("no_speech_segments")
        status = "no_speech"
        return {
            "status": status,
            "generated_copy_allowed": False,
            "reasons": reasons,
            "metrics": {
                "segments_kept": 0,
                "segments_filtered": filtered_count,
                "total_words": 0,
                "mean_avg_logprob": mean_logp,
                "mean_no_speech_prob": mean_nsp,
                "mean_compression_ratio": mean_cr,
                "mean_word_probability": mean_wp,
                "script_profile": detect_script_profile(""),
            },
        }

    total_raw = len(segments) + filtered_count
    filtered_ratio = filtered_count / total_raw if total_raw else 0.0
    if filtered_ratio > 0.60 and total_words < 15:
        reasons.append("mostly_filtered_as_hallucination")
    if mean_logp is not None and mean_logp < -0.95:
        reasons.append("low_mean_logprob")
    if mean_nsp is not None and mean_nsp > 0.58:
        reasons.append("high_no_speech_ratio")
    if mean_wp is not None and mean_wp < 0.42:
        reasons.append("low_word_confidence")
    if mean_cr is not None and mean_cr > 2.25:
        reasons.append("high_repetition_compression_ratio")

    probe_reliable = True if language_probe is None else bool(language_probe.get("reliable", True))
    if not probe_reliable and explicit_hint in {"auto", ""}:
        if language_probe and language_probe.get("reason"):
            reasons.append(str(language_probe["reason"]))
        else:
            reasons.append("unstable_language_detection")

    # Separate informational metadata mismatch from real reliability failures.
    container_norm = normalize_language(container_language) if container_language else "auto"
    spoken_norm = normalize_language(detected_language)
    container_conflict = bool(
        container_norm not in {"auto", "none", ""}
        and spoken_norm not in {"auto", "none", "", "hinglish"}
        and container_norm != spoken_norm
    )

    # Strong failure only when decoder/acoustic signals show speech isn't trustworthy.
    blocking_reasons = {
        "mostly_filtered_as_hallucination",
        "low_mean_logprob",
        "high_no_speech_ratio",
        "low_word_confidence",
        "high_repetition_compression_ratio",
        "silent_audio_track",
    }
    unreliable = any(r in blocking_reasons for r in reasons)
    if "unstable_language_detection" in reasons and (
        (mean_logp is not None and mean_logp < -0.72) or (mean_wp is not None and mean_wp < 0.55) or total_words < 8
    ):
        unreliable = True
    if explicit_hint in {"en", "hi"} and detected_language != explicit_hint and mean_logp is not None and mean_logp < -0.85:
        reasons.append("explicit_language_mismatch_low_confidence")
        unreliable = True

    status = "unreliable" if unreliable else "reliable"
    if duration_sec >= 20.0 and total_words <= 3 and mean_nsp is not None and mean_nsp > 0.45:
        reasons.append("sparse_low_confidence_speech")
        status = "unreliable"

    return {
        "status": status,
        "generated_copy_allowed": status == "reliable",
        "container_language_conflict": container_conflict,
        "reasons": reasons,
        "metrics": {
            "segments_kept": len(segments),
            "segments_filtered": filtered_count,
            "total_words": total_words,
            "mean_avg_logprob": mean_logp,
            "mean_no_speech_prob": mean_nsp,
            "mean_compression_ratio": mean_cr,
            "mean_word_probability": mean_wp,
            "script_profile": detect_script_profile(full_text),
        },
    }


def _safe_model_tag(model_name: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "_", model_name)


def select_whisper_model(
    settings: Settings,
    whisper_backend: str,
    language_hint: str | None = None,
) -> tuple[str, str | None, str | None]:
    """
    Resolve (model_name, whisper_language_arg, initial_prompt) cleanly.
    Never forces an English-only (.en) model when multilingual, Hindi, or Hinglish is requested.
    """
    hint = normalize_language(language_hint or settings.transcription_language)
    is_mlx = whisper_backend == "mlx_whisper"

    if hint == "en":
        model = settings.english_whisper_model if is_mlx else settings.fallback_english_whisper_model
        return model, "en", None

    if is_mlx:
        model = settings.whisper_model
        if model.endswith(".en-mlx") or model.endswith(".en"):
            model = "mlx-community/whisper-small-mlx"
    else:
        model = settings.fallback_whisper_model
        if model.endswith(".en"):
            model = model[:-3] or "small"

    if hint == "auto":
        return model, None, None
    if hint == "hinglish":
        return model, None, HINGLISH_PROMPT
    if hint == "hi":
        return model, "hi", None
    return model, hint, None


def quiet_cut(samples: np.ndarray, rate: int) -> int:
    """Prefer the middle of a sustained near-silent run in the final five seconds."""
    block = max(1, rate // 20)
    count = min(len(samples) // block, 5 * rate // block)
    if count < 2:
        return len(samples)
    tail = samples[-count*block:].reshape(count, block).astype(np.float32)
    power = np.mean(tail * tail, axis=1)
    # A 3 dB tolerance around the local minimum, with a -55 dBFS noise floor.
    quiet = power <= max(3400.0, 2 * float(power.min()))
    edges = np.flatnonzero(np.diff(np.r_[False, quiet, False]))
    runs = edges.reshape(-1, 2)
    start, end = max(runs, key=lambda pair: (pair[1] - pair[0], pair[1]))
    return len(samples) - count * block + int(start + end) * block // 2


_CHAR_RUN_RE = re.compile(r"(.)\1{5,}")
_SYLLABLE_RUN_RE = re.compile(r"(.{2,4})\1{4,}")
_TOKEN_PUNCT_RE = re.compile(r"[\s.,!?;:\"'।\-]+")


def _strip_repetition_hallucinations(
    text: str,
    words: list[dict[str, Any]],
    *,
    compression_ratio: float | None = None,
) -> tuple[str, list[dict[str, Any]]]:
    """Excise Whisper autoregressive repetition loops while keeping valid speech prefixes."""
    clean_words = list(words)
    if clean_words:
        for idx, w in enumerate(clean_words):
            tok = str(w.get("word", ""))
            if _CHAR_RUN_RE.search(tok) or _SYLLABLE_RUN_RE.search(tok):
                clean_words = clean_words[:idx]
                break
        run_norm = ""
        run_start = 0
        run_len = 0
        for idx, w in enumerate(clean_words):
            norm = _TOKEN_PUNCT_RE.sub("", str(w.get("word", ""))).lower()
            if norm and norm == run_norm:
                run_len += 1
                if run_len >= 4:
                    clean_words = clean_words[: (0 if run_start == 0 else run_start + 1)]
                    break
            else:
                run_norm = norm
                run_start = idx
                run_len = 1 if norm else 0

    joined = " ".join(str(w.get("word", "")).strip() for w in clean_words if str(w.get("word", "")).strip())
    if not words:
        joined = text.strip()
    elif len(clean_words) < len(words) and (
        len(clean_words) <= 2
        or (
            compression_ratio is not None
            and float(compression_ratio) > 3.2
            and len(clean_words) <= max(5, int(len(words) * 0.4))
        )
    ):
        return "", []

    if not joined or _CHAR_RUN_RE.search(joined) or _SYLLABLE_RUN_RE.search(joined):
        return "", []

    norm_tokens = [_TOKEN_PUNCT_RE.sub("", w).lower() for w in joined.split()]
    norm_tokens = [t for t in norm_tokens if t]
    if len(norm_tokens) >= 8 and (len(set(norm_tokens)) / len(norm_tokens)) < 0.25:
        return "", []

    utf8 = joined.encode("utf-8")
    if len(utf8) >= 24:
        zlib_cr = len(utf8) / max(1, len(zlib.compress(utf8)))
        if (compression_ratio is not None and float(compression_ratio) > 2.8 and zlib_cr > 2.6) or (
            len(utf8) >= 32 and zlib_cr > 2.9
        ):
            return "", []
    return joined, clean_words


def _normalize_segments(raw_result: dict[str, Any]) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    for idx, seg in enumerate(raw_result.get("segments") or []):
        start = float(seg.get("start", 0.0))
        end = float(seg.get("end", start))
        text = str(seg.get("text", "")).strip()
        words_raw = seg.get("words") or []
        words: list[dict[str, Any]] = []
        for w in words_raw:
            w_text = str(w.get("word", "")).strip()
            if not w_text:
                continue
            words.append(
                {
                    "word": w_text,
                    "start": round(float(w.get("start", start)), 3),
                    "end": round(float(w.get("end", end)), 3),
                    "probability": round(float(w.get("probability", 1.0)), 3),
                }
            )
        # Synthesize evenly spaced word timestamps only if model returned segment-only output
        if not words and text:
            tokens = text.split()
            span = max(0.1, end - start)
            step = span / max(1, len(tokens))
            for i, tok in enumerate(tokens):
                words.append(
                    {
                        "word": tok,
                        "start": round(start + i * step, 3),
                        "end": round(start + (i + 1) * step, 3),
                        "probability": None,
                        "timing_source": "interpolated",
                    }
                )
        text, words = _strip_repetition_hallucinations(
            text,
            words,
            compression_ratio=seg.get("compression_ratio"),
        )
        if not text:
            continue
        seg_entry: dict[str, Any] = {
            "segment_index": len(normalized),
            "start_sec": round(start, 3),
            "end_sec": round(end, 3),
            "text": text,
            "words": words,
        }
        if seg.get("avg_logprob") is not None:
            seg_entry["avg_logprob"] = round(float(seg["avg_logprob"]), 4)
        if seg.get("no_speech_prob") is not None:
            seg_entry["no_speech_prob"] = round(float(seg["no_speech_prob"]), 4)
        if seg.get("compression_ratio") is not None:
            seg_entry["compression_ratio"] = round(float(seg["compression_ratio"]), 4)
        normalized.append(seg_entry)
    return normalized


class TranscriptionService:
    """Local multilingual transcription via MLX Whisper (Apple Silicon) or faster-whisper (NVIDIA/CPU)."""

    def __init__(self, db: DatabaseManager, settings: Settings) -> None:
        self.db = db
        self.settings = settings

    def _run_mlx_whisper(
        self,
        wav_path: Path,
        model_name: str,
        *,
        language: str | None = None,
        initial_prompt: str | None = None,
    ) -> dict[str, Any]:
        import mlx_whisper

        logger.info("Transcribing %s using mlx-whisper (%s, lang=%s)", wav_path.name, model_name, language or "auto")
        kwargs: dict[str, Any] = {
            "path_or_hf_repo": model_name,
            "word_timestamps": True,
            "task": "transcribe",
            "verbose": False,
            "condition_on_previous_text": False,
            "compression_ratio_threshold": 2.2,
            "logprob_threshold": -0.9,
            "no_speech_threshold": 0.55,
            "hallucination_silence_threshold": 1.5,
        }
        if language:
            kwargs["language"] = language
        if initial_prompt:
            kwargs["initial_prompt"] = initial_prompt
        try:
            result = mlx_whisper.transcribe(str(wav_path), **kwargs)
            return {
                "language": result.get("language", language or "en"),
                "segments": _normalize_segments(result),
            }
        finally:
            gc.collect()
            try:
                import mlx.core as mx
                if hasattr(mx, "clear_cache"):
                    mx.clear_cache()
            except Exception:
                pass

    def _probe_spoken_language_mlx(self, wav_path: Path, model_name: str) -> dict[str, Any]:
        """Sample speech-active 30s windows on local audio instead of trusting container tags."""
        sr = 16000
        with wave.open(str(wav_path), "rb") as audio:
            sr = audio.getframerate()
            raw = audio.readframes(audio.getnframes())
        samples = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
        if not len(samples):
            return {
                "detected_language": "none",
                "resolved_hint": "none",
                "language_confidence": 1.0,
                "reliable": False,
                "reason": "silent_audio_track",
                "code_switched": False,
                "windows": [],
            }

        block_len = max(1, sr * 5)
        n_blocks = max(1, len(samples) // block_len)
        block_rms = [
            float(np.sqrt(np.mean(samples[i * block_len : (i + 1) * block_len] ** 2)))
            for i in range(n_blocks)
        ]
        max_rms = max(block_rms) if block_rms else float(np.sqrt(np.mean(samples ** 2)))
        if max_rms < 0.0025:
            return {
                "detected_language": "none",
                "resolved_hint": "none",
                "language_confidence": 1.0,
                "reliable": False,
                "reason": "silent_audio_track",
                "code_switched": False,
                "windows": [],
            }

        win_samples = 30 * sr
        active_indices = [i for i, r in enumerate(block_rms) if r >= max(0.004, max_rms * 0.12)]
        selected_starts: list[int] = []
        if len(samples) <= win_samples:
            selected_starts.append(0)
        else:
            first_idx = active_indices[0] if active_indices else 0
            selected_starts.append(min(len(samples) - win_samples, first_idx * block_len))
            # Pick additional separated windows prioritizing balanced speech energy over climax peaks
            active_rms = sorted(block_rms[i] for i in active_indices) if active_indices else [max_rms]
            target_rms = active_rms[min(len(active_rms) - 1, int(len(active_rms) * 0.6))]
            cands = sorted(
                ((abs(block_rms[i] - target_rms), i * block_len) for i in active_indices),
                key=lambda x: x[0],
            )
            for _, pos in cands:
                clamped = min(len(samples) - win_samples, pos)
                if all(abs(clamped - existing) >= 25 * sr for existing in selected_starts):
                    selected_starts.append(clamped)
                if len(selected_starts) >= 3:
                    break

        import mlx.core as mx
        import mlx_whisper.audio as mxa
        import mlx_whisper.decoding as dec
        import mlx_whisper.load_models as lm

        model = lm.load_model(model_name)
        windows: list[dict[str, Any]] = []
        try:
            for pos in selected_starts:
                chunk = samples[pos : pos + win_samples]
                rms = float(np.sqrt(np.mean(chunk * chunk))) if len(chunk) else 0.0
                seg = mxa.pad_or_trim(mx.array(chunk))
                mel = mxa.log_mel_spectrogram(seg, model.dims.n_mels)
                _, probs = dec.detect_language(model, mel)
                top = sorted(probs.items(), key=lambda x: x[1], reverse=True)[:5]
                windows.append(
                    {
                        "start_sec": round(pos / sr, 2),
                        "end_sec": round((pos + len(chunk)) / sr, 2),
                        "rms": round(rms, 4),
                        "top_language": top[0][0] if top else "auto",
                        "top_prob": round(float(top[0][1]), 4) if top else 0.0,
                        "hi_prob": round(float(probs.get("hi", 0.0) + probs.get("ur", 0.0) * 0.7), 4),
                        "en_prob": round(float(probs.get("en", 0.0)), 4),
                        "top5": [(k, round(float(v), 4)) for k, v in top],
                    }
                )
        finally:
            del model
            gc.collect()
            if hasattr(mx, "clear_cache"):
                mx.clear_cache()

        confident = [w for w in windows if w["top_prob"] >= 0.55]
        if not confident:
            best_w = max(windows, key=lambda w: w["top_prob"], default=None)
            return {
                "detected_language": best_w["top_language"] if best_w else "auto",
                "resolved_hint": "auto",
                "language_confidence": best_w["top_prob"] if best_w else 0.0,
                "reliable": False,
                "reason": "unstable_language_detection",
                "code_switched": False,
                "windows": windows,
            }

        lang_weights: dict[str, float] = {}
        for w in confident:
            lang = "hi" if w["top_language"] in {"hi", "ur"} and w["hi_prob"] >= w["top_prob"] else w["top_language"]
            lang_weights[lang] = lang_weights.get(lang, 0.0) + w["top_prob"]
        total_w = sum(lang_weights.values()) or 1.0
        sorted_langs = sorted(lang_weights.items(), key=lambda x: x[1], reverse=True)
        top_lang, top_score = sorted_langs[0]
        consensus_share = top_score / total_w
        mean_conf = round(sum(w["top_prob"] for w in confident) / len(confident), 4)

        has_en_mix = any(w["en_prob"] >= 0.20 for w in confident) or (
            any(w["top_language"] == "en" for w in confident) and any(w["top_language"] in {"hi", "ur"} for w in confident)
        )
        has_hi_mix = any(w["hi_prob"] >= 0.20 for w in confident) or any(w["top_language"] in {"hi", "ur"} for w in confident)
        if has_en_mix and has_hi_mix and consensus_share < 0.88:
            return {
                "detected_language": "hinglish",
                "resolved_hint": "hinglish",
                "language_confidence": mean_conf,
                "reliable": True,
                "reason": None,
                "code_switched": True,
                "windows": windows,
            }

        if consensus_share < 0.62:
            return {
                "detected_language": top_lang,
                "resolved_hint": "auto",
                "language_confidence": round(consensus_share * mean_conf, 4),
                "reliable": False,
                "reason": "unstable_language_detection",
                "code_switched": False,
                "windows": windows,
            }

        return {
            "detected_language": top_lang,
            "resolved_hint": top_lang,
            "language_confidence": mean_conf,
            "reliable": True,
            "reason": None,
            "code_switched": False,
            "windows": windows,
        }

    def _run_faster_whisper(
        self,
        wav_path: Path,
        model_name: str,
        device: str,
        *,
        language: str | None = None,
        initial_prompt: str | None = None,
    ) -> dict[str, Any]:
        from faster_whisper import WhisperModel

        compute_type = "float16" if device == "cuda" else "int8"
        logger.info(
            "Transcribing %s using faster-whisper (%s on %s, lang=%s)",
            wav_path.name,
            model_name,
            device,
            language or "auto",
        )
        model = WhisperModel(model_name, device=device, compute_type=compute_type)
        try:
            kwargs: dict[str, Any] = {
                "word_timestamps": True,
                "task": "transcribe",
                "condition_on_previous_text": False,
                "no_speech_threshold": 0.55,
                "log_prob_threshold": -0.9,
                "compression_ratio_threshold": 2.2,
            }
            if language:
                kwargs["language"] = language
            if initial_prompt:
                kwargs["initial_prompt"] = initial_prompt
            segments_iter, info = model.transcribe(str(wav_path), **kwargs)
            raw_segments = []
            for seg in segments_iter:
                raw_segments.append(
                    {
                        "start": seg.start,
                        "end": seg.end,
                        "text": seg.text,
                        "avg_logprob": getattr(seg, "avg_logprob", None),
                        "no_speech_prob": getattr(seg, "no_speech_prob", None),
                        "compression_ratio": getattr(seg, "compression_ratio", None),
                        "words": [
                            {
                                "word": w.word,
                                "start": w.start,
                                "end": w.end,
                                "probability": w.probability,
                            }
                            for w in (seg.words or [])
                        ],
                    }
                )
            return {
                "language": getattr(info, "language", language or "en"),
                "segments": _normalize_segments({"segments": raw_segments}),
            }
        finally:
            del model
            gc.collect()

    def _infer(
        self,
        path: Path,
        model: str,
        backend: str,
        *,
        language: str | None = None,
        initial_prompt: str | None = None,
    ) -> dict[str, Any]:
        if backend == "mlx_whisper":
            return self._run_mlx_whisper(path, model, language=language, initial_prompt=initial_prompt)
        if backend in {"faster_whisper_cuda", "faster_whisper_cpu"}:
            return self._run_faster_whisper(
                path,
                model,
                "cuda" if backend.endswith("cuda") else "cpu",
                language=language,
                initial_prompt=initial_prompt,
            )
        raise RuntimeError(
            "Install mlx-whisper on Apple Silicon or faster-whisper on CPU/NVIDIA, then retry transcription."
        )

    def _call_infer(
        self,
        path: Path,
        model: str,
        backend: str,
        *,
        language: str | None = None,
        initial_prompt: str | None = None,
    ) -> dict[str, Any]:
        params = inspect.signature(self._infer).parameters
        kwargs: dict[str, Any] = {}
        if "language" in params:
            kwargs["language"] = language
        if "initial_prompt" in params:
            kwargs["initial_prompt"] = initial_prompt
        return self._infer(path, model, backend, **kwargs)

    def _infer_block(self, samples, rate, path, model, backend, language, prompt, checkpoint, force):
        # Store local block timestamps. Offset exactly once when assembling the transcript.
        if checkpoint and not force:
            try:
                result = json.loads(checkpoint.read_bytes())
                if isinstance(result["segments"], list) and "language" in result:
                    return result
            except (OSError, ValueError, KeyError, TypeError):
                pass

        with staged_file(path.parent, ".wav") as chunk:
            with wave.open(str(chunk), "wb") as part:
                part.setparams((1, 2, rate, 0, "NONE", "not compressed"))
                part.writeframes(samples.tobytes())
            result = self._call_infer(chunk, model, backend, language=language, initial_prompt=prompt)
        if checkpoint:
            checkpoint.parent.mkdir(parents=True, exist_ok=True)
            with staged_file(checkpoint.parent, ".json") as stage:
                stage.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
                stage.replace(checkpoint)
        return result

    def _transcribe_wav(
        self,
        path: Path,
        model: str,
        backend: str,
        *,
        language: str | None = None,
        initial_prompt: str | None = None,
        checkpoint_dir: Path | None = None,
        force: bool = False,
    ) -> dict[str, Any]:
        segments = []
        detected_language = None
        with wave.open(str(path), "rb") as audio:
            rate = audio.getframerate()
            if audio.getnchannels() != 1 or audio.getsampwidth() != 2:
                raise ValueError("Audio cache must be mono 16-bit PCM. Regenerate it before retrying.")
            total = audio.getnframes()
            limit = rate * 120
            if total <= limit:
                return self._call_infer(path, model, backend, language=language, initial_prompt=initial_prompt)
            start = 0
            while start < total:
                audio.setpos(start)
                samples = np.frombuffer(audio.readframes(min(limit, total - start)), dtype="<i2")
                if not len(samples):
                    raise ValueError("Audio cache is truncated. Clear the audio cache and retry.")
                if start + len(samples) < total:
                    samples = samples[:quiet_cut(samples, rate)]
                active = samples != 0
                if active.any():
                    first = max(0, int(active.argmax()) - rate // 4)
                    last = min(len(samples), len(samples) - int(active[::-1].argmax()) + rate // 4)
                    offset = (start + first) / rate
                    duration = (last - first) / rate
                    chunk_lang = language or detected_language
                    checkpoint = None
                    if checkpoint_dir:
                        identity = json.dumps([rate, model, backend, chunk_lang, initial_prompt]).encode()
                        digest = hashlib.sha256(identity)
                        digest.update(memoryview(samples[first:last]).cast("B"))
                        checkpoint = checkpoint_dir / f"{start}-{digest.hexdigest()}.json"
                    result = self._infer_block(
                        samples[first:last], rate, path, model, backend, chunk_lang,
                        initial_prompt, checkpoint, force,
                    )
                    for segment in result["segments"]:
                        for item, start_key, end_key in [
                            (segment, "start_sec", "end_sec"),
                            *((w, "start", "end") for w in segment["words"]),
                        ]:
                            lo = min(duration, max(0.0, item[start_key]))
                            hi = min(duration, max(lo, item[end_key]))
                            item[start_key], item[end_key] = round(offset + lo, 3), round(offset + hi, 3)
                        segment["segment_index"] = len(segments)
                        segments.append(segment)
                    word_count = sum(len(seg.get("words") or []) for seg in result["segments"])
                    has_word_ts = any(bool(seg.get("words")) for seg in result["segments"])
                    if result.get("language") and (
                        (has_word_ts and word_count >= 12)
                        or (not has_word_ts and any(str(seg.get("text") or "").strip() for seg in result["segments"]))
                    ):
                        detected_language = detected_language or result.get("language")
                start += len(samples)
        return {"language": detected_language or language or "none", "segments": segments}

    def transcribe_source(
        self,
        source_id: int,
        *,
        force: bool = False,
        language_hint: str | None = None,
        progress_cb: Callable[[float, str], None] | None = None,
    ) -> dict[str, Any]:
        try:
            return self._transcribe_source(source_id, force, language_hint, progress_cb)
        except Exception:
            with self.db.session() as session:
                src = session.get(SourceMedia, source_id)
                if src:
                    src.transcription_status = "failed"
            raise

    def _transcribe_source(self, source_id: int, force: bool, language_hint: str | None, progress_cb) -> dict[str, Any]:
        with self.db.session() as session:
            src = session.get(SourceMedia, source_id)
            if not src:
                raise KeyError(f"Source {source_id} not found.")
            sha256 = src.file_sha256
            managed_path = verify_source_file(src)
            has_audio = src.has_audio
            existing_wav = Path(src.audio_wav_path) if src.audio_wav_path else None
            duration_sec = float(src.duration_sec or 0.0)
            explicit_hint = normalize_language(language_hint or src.language_hint or self.settings.transcription_language)
            saved_container_hint = getattr(src, "container_language_hint", None)

        if not has_audio:
            no_audio_diag = {
                "audio_track": {"has_audio": False, "container_language_hint": None},
                "explicit_language_hint": explicit_hint,
                "transcription_language": "none",
                "translation_applied": False,
                "generated_copy_allowed": False,
                "reliability": {
                    "status": "no_speech",
                    "generated_copy_allowed": False,
                    "reasons": ["no_audio_stream"],
                    "metrics": {"segments_kept": 0, "segments_filtered": 0, "total_words": 0},
                },
            }
            with self.db.session() as session:
                src = session.get(SourceMedia, source_id)
                if src:
                    src.transcription_status = "completed"
                    src.language = "none"
                    src.transcription_reliability = "no_speech"
                    src.transcription_diagnostics_json = json.dumps(no_audio_diag)
            return {
                "source_id": source_id,
                "segments": 0,
                "language": "none",
                "reliability": no_audio_diag["reliability"],
                "diagnostics": no_audio_diag,
                "cached": False,
                "has_audio": False,
            }

        if progress_cb:
            progress_cb(10.0, "extracting_audio_wav")

        # Separate audio-track container metadata from transcription language selection.
        audio_track_info: dict[str, Any] = {
            "has_audio": True,
            "container_language_raw": saved_container_hint,
            "container_language_hint": normalize_language(saved_container_hint) if saved_container_hint else "auto",
            "stream_index": None,
            "channels": None,
        }
        try:
            probe = probe_media(managed_path)
            audio_track_info = {
                "has_audio": probe.has_audio,
                "container_language_raw": probe.audio_language,
                "container_language_hint": normalize_language(probe.audio_language) if probe.audio_language else "auto",
                "stream_index": probe.audio_stream_index,
                "channels": probe.audio_channels,
            }
        except ValueError:
            pass

        wav_path = existing_wav or (self.settings.audio_cache_dir / f"{sha256}.wav")

        caps = detect_hardware(self.settings.hardware_profile)
        model_used, lang_arg, initial_prompt = select_whisper_model(
            self.settings,
            caps.whisper_backend,
            language_hint=explicit_hint,
        )
        lang_tag = _safe_model_tag(explicit_hint or "auto")
        cache_path = (
            self.settings.transcript_cache_dir / f"{sha256}_v4_{_safe_model_tag(model_used)}_{lang_tag}.json"
        )

        cached_payload: dict[str, Any] | None = None
        if not force and cache_path.exists():
            try:
                cached_payload = json.loads(cache_path.read_text(encoding="utf-8"))
                logger.info("Loaded cached transcript for source #%d from %s", source_id, cache_path.name)
            except Exception:
                cached_payload = None

        extract_audio_wav(managed_path, wav_path)
        cache_hit = cached_payload is not None
        lang_probe: dict[str, Any] | None = cached_payload.get("language_probe") if cached_payload else None

        if cached_payload is None:
            effective_lang_arg = lang_arg
            effective_prompt = initial_prompt
            is_unmocked_infer = getattr(self._infer, "__func__", None) is TranscriptionService._infer
            if explicit_hint == "auto" and caps.whisper_backend == "mlx_whisper" and is_unmocked_infer:
                if progress_cb:
                    progress_cb(22.0, "probing_spoken_language")
                lang_probe = self._probe_spoken_language_mlx(wav_path, model_used)
                resolved_probe = lang_probe.get("resolved_hint", "auto")
                if resolved_probe == "none":
                    raw_payload = {"language": "none", "segments": []}
                elif resolved_probe == "hinglish":
                    effective_lang_arg = None
                    effective_prompt = HINGLISH_PROMPT
                    raw_payload = None
                elif lang_probe.get("reliable") and resolved_probe not in {"auto", ""}:
                    effective_lang_arg = resolved_probe
                    raw_payload = None
                else:
                    effective_lang_arg = None
                    raw_payload = None
            else:
                raw_payload = None

            if raw_payload is None:
                if progress_cb:
                    progress_cb(35.0, f"transcribing_{caps.whisper_backend}")
                raw_payload = self._transcribe_wav(
                    wav_path,
                    model_used,
                    caps.whisper_backend,
                    language=effective_lang_arg,
                    initial_prompt=effective_prompt,
                    checkpoint_dir=cache_path.with_suffix(".blocks"),
                    force=force,
                )

            filtered_segments, filtered_count = filter_hallucinated_segments(raw_payload.get("segments") or [])
            detected_lang = str(raw_payload.get("language") or effective_lang_arg or "auto")
            if explicit_hint == "hinglish" or (lang_probe and lang_probe.get("code_switched")):
                detected_lang = "hinglish"
            else:
                script_prof = detect_script_profile(
                    " ".join(str(s.get("text") or "") for s in filtered_segments)
                )
                if explicit_hint == "auto" and script_prof["mixed_hindi_english_script"]:
                    detected_lang = "hinglish"

            reliability = assess_transcript_reliability(
                filtered_segments,
                detected_language=detected_lang,
                explicit_hint=explicit_hint,
                container_language=audio_track_info.get("container_language_raw"),
                language_probe=lang_probe,
                filtered_count=filtered_count,
                duration_sec=duration_sec,
            )
            cached_payload = {
                "language": "none" if reliability["status"] == "no_speech" and not filtered_segments else detected_lang,
                "segments": filtered_segments,
                "filtered_segments_count": filtered_count,
                "language_probe": lang_probe,
                "reliability": reliability,
                "translation_applied": False,
            }

            cache_path.parent.mkdir(parents=True, exist_ok=True)
            with staged_file(cache_path.parent, ".json") as stage:
                stage.write_text(json.dumps(cached_payload, ensure_ascii=False), encoding="utf-8")
                stage.replace(cache_path)

        if progress_cb:
            progress_cb(85.0, "saving_transcript_segments")

        segments = cached_payload.get("segments", [])
        language = str(cached_payload.get("language") or lang_arg or "auto")
        reliability = cached_payload.get("reliability") or assess_transcript_reliability(
            segments,
            detected_language=language,
            explicit_hint=explicit_hint,
            container_language=audio_track_info.get("container_language_raw"),
            language_probe=lang_probe,
            filtered_count=int(cached_payload.get("filtered_segments_count") or 0),
            duration_sec=duration_sec,
        )
        diagnostics = {
            "audio_track": audio_track_info,
            "explicit_language_hint": explicit_hint,
            "transcription_language": language,
            "translation_applied": False,
            "generated_copy_allowed": bool(reliability.get("generated_copy_allowed", True)),
            "whisper_model_used": model_used,
            "language_probe": lang_probe,
            "reliability": reliability,
        }

        with self.db.session() as session:
            src = session.get(SourceMedia, source_id)
            if not src:
                raise KeyError(f"Source {source_id} not found.")
            src.audio_wav_path = str(wav_path)
            src.transcript_cache_path = str(cache_path)
            src.whisper_model_used = model_used
            src.language = language
            src.container_language_hint = audio_track_info.get("container_language_raw")
            src.transcription_reliability = str(reliability["status"])
            src.transcription_diagnostics_json = json.dumps(diagnostics, ensure_ascii=False)
            if language_hint:
                src.language_hint = language_hint
            src.transcription_status = "completed"

            session.execute(delete(TranscriptSegment).where(TranscriptSegment.source_id == source_id))
            for seg in segments:
                session.add(
                    TranscriptSegment(
                        source_id=source_id,
                        segment_index=int(seg["segment_index"]),
                        start_sec=float(seg["start_sec"]),
                        end_sec=float(seg["end_sec"]),
                        text=str(seg["text"]),
                        words_json=json.dumps(seg.get("words") or [], ensure_ascii=False),
                    )
                )

        if progress_cb:
            progress_cb(100.0, "transcript_ready")

        return {
            "source_id": source_id,
            "segments": len(segments),
            "language": language,
            "container_language_hint": audio_track_info.get("container_language_raw"),
            "transcription_reliability": str(reliability["status"]),
            "reliability": reliability,
            "diagnostics": diagnostics,
            "whisper_model_used": model_used,
            "cache_path": str(cache_path),
            "cached": cache_hit,
        }
