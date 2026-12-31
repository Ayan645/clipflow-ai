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
from clipflow.services.ingestion import extract_audio_wav, staged_file, verify_source_file

logger = logging.getLogger("clipflow.transcription")

HINGLISH_PROMPT = (
    "Natural Indian creator / podcast conversation mixing Hindi and English (Hinglish), "
    "for example: matlab, yaar, basically, dekho, growth, revenue."
)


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
    hint = (language_hint or settings.transcription_language or "auto").strip().lower()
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

    if hint in ("", "auto"):
        return model, None, None
    if hint in ("hinglish", "hi-en", "hi_en"):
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
        # 1. Stop before any single token collapsing into repeated characters/syllables (e.g. 'गँँँँँ...')
        for idx, w in enumerate(clean_words):
            tok = str(w.get("word", ""))
            if _CHAR_RUN_RE.search(tok) or _SYLLABLE_RUN_RE.search(tok):
                clean_words = clean_words[:idx]
                break

        # 2. Stop before >=4 consecutive identical normalized tokens (e.g. 'लिए लिए लिए लिए...')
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
        # Short lead-in before a repetition/char-run collapse is part of the hallucination.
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


_TRIM_MIN_WORD_DUR = 0.65
_TRIM_MIN_VOICED_DB = -28.0
_TRIM_MIN_SILENT_RUN_BINS = 5  # 5 * 50ms = 0.25s contiguous quiet pause


def _trim_word_silence_tails(
    segments: list[dict[str, Any]],
    wav_path: Path | None,
) -> list[dict[str, Any]]:
    """Trim Whisper DTW word-end inflation across real audio pauses/silence."""
    if wav_path is None or not wav_path.exists():
        return segments
    try:
        with wave.open(str(wav_path), "rb") as wf:
            rate = wf.getframerate()
            channels = wf.getnchannels()
            sampwidth = wf.getsampwidth()
            total_frames = wf.getnframes()
            if rate <= 0 or sampwidth != 2 or total_frames <= 0:
                return segments
            raw = wf.readframes(total_frames)
    except Exception:
        return segments

    pcm = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    if channels > 1:
        pcm = pcm.reshape(-1, channels).mean(axis=1)
    if pcm.size == 0:
        return segments

    bin_sec = 0.05
    bin_samples = max(1, int(round(rate * bin_sec)))
    for seg in segments:
        words = seg.get("words") or []
        if not words:
            continue
        seg_trimmed_end = False
        for idx, w in enumerate(words):
            if w.get("timing_source") == "interpolated":
                continue
            ws = float(w.get("start", 0.0))
            we = float(w.get("end", ws))
            dur = we - ws
            if dur < _TRIM_MIN_WORD_DUR:
                continue
            s_idx = max(0, int(round(ws * rate)))
            e_idx = min(pcm.size, int(round(we * rate)))
            if e_idx - s_idx < int(round(_TRIM_MIN_WORD_DUR * rate)):
                continue
            word_pcm = pcm[s_idx:e_idx]
            n_bins = word_pcm.size // bin_samples
            if n_bins < 10:
                continue
            blocks = word_pcm[: n_bins * bin_samples].reshape(n_bins, bin_samples)
            rms = np.sqrt(np.mean(blocks * blocks, axis=1))
            db_bins = 20.0 * np.log10(np.maximum(1e-6, rms))

            head_bins = max(1, min(n_bins, int(round(0.35 / bin_sec))))
            head_db = float(np.max(db_bins[:head_bins]))
            if head_db <= _TRIM_MIN_VOICED_DB:
                continue
            quiet_thresh = max(-34.5, min(-30.5, head_db - 12.0))

            scan_start = max(1, int(round(0.18 / bin_sec)))
            quiet_run_start: int | None = None
            quiet_run_end: int | None = None
            run_s: int | None = None
            for b in range(scan_start, n_bins):
                if db_bins[b] <= quiet_thresh:
                    if run_s is None:
                        run_s = b
                else:
                    if run_s is not None and (b - run_s) >= _TRIM_MIN_SILENT_RUN_BINS:
                        quiet_run_start, quiet_run_end = run_s, b
                        break
                    run_s = None
            if quiet_run_start is None and run_s is not None and (n_bins - run_s) >= _TRIM_MIN_SILENT_RUN_BINS:
                quiet_run_start, quiet_run_end = run_s, n_bins

            if quiet_run_start is None or quiet_run_end is None:
                continue

            pre_voiced_bins = int(np.sum(db_bins[:quiet_run_start] > -26.0))
            post_tail_sec = (n_bins - quiet_run_end) * bin_sec
            if pre_voiced_bins < 3 or post_tail_sec > 0.32:
                continue

            new_end = round(max(ws + 0.18, min(we, ws + quiet_run_start * bin_sec + 0.06)), 3)
            if new_end < we - 0.05:
                w["end"] = new_end
                if idx == len(words) - 1:
                    seg_trimmed_end = True
        if seg_trimmed_end and words:
            seg["end_sec"] = round(max(float(seg["start_sec"]), float(words[-1]["end"])), 3)
    return segments


def _repair_zero_dur_asr_words(words: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Recover zero-duration ASR words collapsed onto an adjacent word boundary.

    Whisper DTW alignment can emit `start == end == next.start` on short spoken
    tokens (e.g. `"my"` between `"can't"` and `"dream"`). Giving the collapsed
    token a brief non-overlapping slice prevents downstream strict single-word
    display from dropping spoken words.
    """
    if len(words) < 2:
        return words
    for idx, w in enumerate(words):
        if w.get("timing_source") == "interpolated":
            continue
        tok = str(w.get("word") or "").strip()
        if not tok or not any(ch.isalnum() for ch in tok):
            continue
        ws = float(w.get("start", 0.0))
        we = float(w.get("end", ws))
        if we > ws + 1e-4:
            continue
        if idx > 0:
            prev = words[idx - 1]
            ps = float(prev.get("start", 0.0))
            pe = float(prev.get("end", ps))
            pdur = pe - ps
            if abs(pe - ws) <= 0.015 and pdur >= 0.28:
                slice_dur = round(min(0.14, max(0.06, pdur * 0.22)), 3)
                new_pe = round(pe - slice_dur, 3)
                if new_pe > ps + 0.10 and ws > new_pe:
                    prev["end"] = new_pe
                    w["start"] = new_pe
                    w["end"] = round(ws, 3)
                    continue
        if idx + 1 < len(words):
            nxt = words[idx + 1]
            ns = float(nxt.get("start", 0.0))
            ne = float(nxt.get("end", ns))
            ndur = ne - ns
            if abs(ns - ws) <= 0.015 and ndur >= 0.28:
                slice_dur = round(min(0.14, max(0.06, ndur * 0.22)), 3)
                new_ns = round(ws + slice_dur, 3)
                if ne - new_ns >= 0.10:
                    w["start"] = round(ws, 3)
                    w["end"] = new_ns
                    nxt["start"] = new_ns
    return words


def _normalize_segments(raw_result: dict[str, Any]) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    for seg in raw_result.get("segments") or []:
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
        clean_text, clean_words = _strip_repetition_hallucinations(
            text,
            words,
            compression_ratio=seg.get("compression_ratio"),
        )
        if not clean_text:
            continue
        clean_words = _repair_zero_dur_asr_words(clean_words)
        if clean_words:
            end = max(start, min(end, float(clean_words[-1]["end"])))
        normalized.append(
            {
                "segment_index": len(normalized),
                "start_sec": round(start, 3),
                "end_sec": round(end, 3),
                "text": clean_text,
                "words": clean_words,
            }
        )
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
            "verbose": False,
        }
        try:
            sig_params = inspect.signature(mlx_whisper.transcribe).parameters
        except (TypeError, ValueError):
            sig_params = {}
        if "condition_on_previous_text" in sig_params:
            kwargs["condition_on_previous_text"] = False
        if "hallucination_silence_threshold" in sig_params:
            kwargs["hallucination_silence_threshold"] = 2.0
        if "compression_ratio_threshold" in sig_params:
            kwargs["compression_ratio_threshold"] = 2.8
        if "temperature" in sig_params:
            kwargs["temperature"] = (0.0, 0.2)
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
            kwargs: dict[str, Any] = {"word_timestamps": True}
            try:
                sig_params = inspect.signature(model.transcribe).parameters
            except (TypeError, ValueError):
                sig_params = {}
            if "condition_on_previous_text" in sig_params:
                kwargs["condition_on_previous_text"] = False
            if "hallucination_silence_threshold" in sig_params:
                kwargs["hallucination_silence_threshold"] = 2.0
            if "compression_ratio_threshold" in sig_params:
                kwargs["compression_ratio_threshold"] = 2.8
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
                single = self._call_infer(path, model, backend, language=language, initial_prompt=initial_prompt)
                _trim_word_silence_tails(single.get("segments") or [], path)
                return single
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
        _trim_word_silence_tails(segments, path)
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
            effective_hint = language_hint or src.language_hint or self.settings.transcription_language

        if not has_audio:
            with self.db.session() as session:
                src = session.get(SourceMedia, source_id)
                if src:
                    src.transcription_status = "completed"
                    src.language = "none"
            return {"source_id": source_id, "segments": 0, "cached": False, "has_audio": False}

        if progress_cb:
            progress_cb(10.0, "extracting_audio_wav")

        wav_path = existing_wav or (self.settings.audio_cache_dir / f"{sha256}.wav")

        caps = detect_hardware(self.settings.hardware_profile)
        model_used, lang_arg, initial_prompt = select_whisper_model(
            self.settings,
            caps.whisper_backend,
            language_hint=effective_hint,
        )
        lang_tag = _safe_model_tag(effective_hint or "auto")
        cache_path = (
            self.settings.transcript_cache_dir / f"{sha256}_v7_{_safe_model_tag(model_used)}_{lang_tag}.json"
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
        if cached_payload is None:
            if progress_cb:
                progress_cb(30.0, f"transcribing_{caps.whisper_backend}")

            cached_payload = self._transcribe_wav(
                wav_path,
                model_used,
                caps.whisper_backend,
                language=lang_arg,
                initial_prompt=initial_prompt,
                checkpoint_dir=cache_path.with_suffix(".blocks"),
                force=force,
            )

            cache_path.parent.mkdir(parents=True, exist_ok=True)
            with staged_file(cache_path.parent, ".json") as stage:
                stage.write_text(json.dumps(cached_payload, ensure_ascii=False), encoding="utf-8")
                stage.replace(cache_path)

        if progress_cb:
            progress_cb(85.0, "saving_transcript_segments")

        segments = cached_payload.get("segments", [])
        language = str(cached_payload.get("language") or lang_arg or "auto")

        with self.db.session() as session:
            src = session.get(SourceMedia, source_id)
            if not src:
                raise KeyError(f"Source {source_id} not found.")
            src.audio_wav_path = str(wav_path)
            src.transcript_cache_path = str(cache_path)
            src.whisper_model_used = model_used
            src.language = language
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
            "whisper_model_used": model_used,
            "cache_path": str(cache_path),
            "cached": cache_hit,
        }
