"""Procedural sound effects synthesis and multi-bus FFmpeg audio mixing.

DSP sound synthesis techniques draw inspiration from MIT-licensed AskEditor
(`sounds/make_sounds.py`) and LumReels (`engine/audio/sfx.mjs`, `edit/audio.mjs`):
all WAV effects are generated locally from deterministic NumPy DSP curves at
48 kHz 16-bit stereo with zero third-party copyrighted audio samples.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import math
from pathlib import Path
from typing import Any
import wave

import numpy as np


SAMPLE_RATE = 48000
# The transition lands at the envelope crest, not at the WAV's first sample.
_CUT_SWOOSH_CREST_SEC = 0.29
SUPPORTED_SFX = (
    "whoosh",
    "swoosh",
    "film_burn",
    "impact",
    "editorial_hit",
    "pop",
    "click",
    "riser",
    "ambient_warm",
    "reverse_whoosh",
    "sub_hit",
    "tape_stop",
    "ui_blip",
    "shutter",
)


def _clamp(val: Any, lo: float, hi: float, default: float) -> float:
    try:
        v = float(val)
    except (TypeError, ValueError):
        return default
    if math.isnan(v) or math.isinf(v):
        return default
    return max(lo, min(hi, v))


@dataclass
class SoundDesignConfig:
    """Configurable sound design, dialogue polish, and music ducking options."""

    sound_design_enabled: bool = False
    sfx_intensity: float = 0.45
    whoosh_on_cuts: bool = True
    film_burn_sfx: bool = True
    impact_on_hooks: bool = True
    dialogue_enhance: bool = True
    denoise_enabled: bool = False
    background_music_path: str | None = None
    music_gain_db: float = -18.0
    music_duck_db: float = 12.0
    ambient_bed_intensity: float = 0.0
    ambient_bed_windows: list[tuple[float, float]] = field(default_factory=list)
    structural_sfx_only: bool = False
    structural_sfx_events: list[dict[str, Any]] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "SoundDesignConfig":
        if not isinstance(data, dict):
            return cls()
        music_raw = data.get("background_music_path")
        music_str = str(music_raw).strip() if music_raw else None

        windows: list[tuple[float, float]] = []
        raw_windows = data.get("ambient_bed_windows")
        if isinstance(raw_windows, (list, tuple)):
            for item in raw_windows:
                if isinstance(item, (list, tuple)) and len(item) == 2:
                    try:
                        s_val = float(item[0])
                        e_val = float(item[1])
                    except (TypeError, ValueError):
                        continue
                    if math.isfinite(s_val) and math.isfinite(e_val) and 0.0 <= s_val < e_val:
                        windows.append((round(s_val, 4), round(e_val, 4)))

        struct_events: list[dict[str, Any]] = []
        raw_events = data.get("structural_sfx_events")
        if isinstance(raw_events, (list, tuple)):
            for ev in raw_events:
                if not isinstance(ev, dict):
                    continue
                name = str(ev.get("name", "")).lower().strip()
                if name not in SUPPORTED_SFX:
                    continue
                try:
                    t_val = float(ev.get("t", -1.0))
                except (TypeError, ValueError):
                    continue
                if not math.isfinite(t_val) or t_val < 0.0:
                    continue
                gain_val = _clamp(ev.get("gain_db"), -42.0, -6.0, -26.0)
                event = {"t": round(t_val, 4), "name": name, "gain_db": round(gain_val, 1)}
                if ev.get("verified_contact") is True:
                    event.update(t=t_val, verified_contact=True)
                struct_events.append(event)

        return cls(
            sound_design_enabled=bool(data.get("sound_design_enabled", False)),
            sfx_intensity=_clamp(data.get("sfx_intensity"), 0.0, 1.0, 0.45),
            whoosh_on_cuts=bool(data.get("whoosh_on_cuts", True)),
            film_burn_sfx=bool(data.get("film_burn_sfx", True)),
            impact_on_hooks=bool(data.get("impact_on_hooks", True)),
            dialogue_enhance=bool(data.get("dialogue_enhance", True)),
            denoise_enabled=bool(data.get("denoise_enabled", False)),
            background_music_path=music_str,
            music_gain_db=_clamp(data.get("music_gain_db"), -36.0, 0.0, -18.0),
            music_duck_db=_clamp(data.get("music_duck_db"), 0.0, 24.0, 12.0),
            ambient_bed_intensity=_clamp(data.get("ambient_bed_intensity"), 0.0, 1.0, 0.0),
            ambient_bed_windows=windows,
            structural_sfx_only=bool(data.get("structural_sfx_only", False)),
            structural_sfx_events=struct_events,
        )

    def zeroed(self) -> "SoundDesignConfig":
        return SoundDesignConfig(
            sound_design_enabled=False,
            sfx_intensity=0.0,
            whoosh_on_cuts=False,
            film_burn_sfx=False,
            impact_on_hooks=False,
            dialogue_enhance=False,
            denoise_enabled=False,
            background_music_path=None,
            ambient_bed_intensity=0.0,
            ambient_bed_windows=[],
            structural_sfx_only=False,
            structural_sfx_events=[],
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _pan_stereo(mono: np.ndarray, pos: np.ndarray | float) -> np.ndarray:
    theta = (np.clip(pos, -1.0, 1.0) + 1.0) * math.pi / 4.0
    left = mono * np.cos(theta)
    right = mono * np.sin(theta)
    return np.stack([left, right], axis=1)


def foley_attack_sample(pcm: np.ndarray, rate: int) -> int | None:
    """Locate the leading rise of an isolated tactile cue before placing it."""
    if rate <= 0 or not len(pcm):
        return None
    envelope = np.abs(np.asarray(pcm, dtype=np.float32))
    if envelope.ndim == 2:
        envelope = envelope.max(axis=1)
    peak = float(np.max(envelope))
    if not np.isfinite(peak) or peak < 1e-5:
        return None
    # Use the leading event within a short discrete cue, before its tail.
    crosses = np.flatnonzero(envelope >= .12 * peak)
    return int(crosses[0])


def foley_delay_samples(pcm: np.ndarray, rate: int, contact_sec: float) -> int:
    """Delay a known cue so its audible attack lands at the reviewed output time."""
    attack = foley_attack_sample(pcm, rate)
    if attack is None or not math.isfinite(contact_sec) or contact_sec < 0:
        raise ValueError("A real isolated Foley attack and a valid contact time are required")
    delay = round(contact_sec * rate) - attack
    if delay < 0:
        raise ValueError("Cannot align this cue without cutting into its lead-in")
    return delay


def sfx_delay_value(path: Path, event: dict[str, Any]) -> str:
    """Return FFmpeg's sample-delay syntax for reviewed output-time contacts."""
    seconds = float(event["t"])
    if event.get("verified_contact") is True:
        try:
            with wave.open(str(path), "rb") as audio:
                if audio.getsampwidth() == 2 and audio.getframerate() == SAMPLE_RATE:
                    pcm = np.frombuffer(audio.readframes(audio.getnframes()), dtype="<i2")
                    delay = foley_delay_samples(pcm.reshape(-1, audio.getnchannels()), SAMPLE_RATE, seconds)
                    return f"{delay}S"
        except (OSError, EOFError, wave.Error, ValueError):
            pass
    return str(max(0, round(seconds * 1000)))


def _shaped_band_noise(n: int, centre_hz: np.ndarray, width_oct: np.ndarray, seed: int) -> np.ndarray:
    rng = np.random.default_rng(seed)
    n_fft = 1024
    hop = 256
    x = rng.standard_normal(n + 2 * n_fft)
    win = np.hanning(n_fft)
    freqs = np.fft.rfftfreq(n_fft, 1.0 / SAMPLE_RATE)
    log_f = np.log2(np.maximum(freqs, 1.0))
    out = np.zeros(n + 2 * n_fft, dtype=np.float64)
    weight = np.zeros(n + 2 * n_fft, dtype=np.float64)

    for start in range(0, n + n_fft, hop):
        idx = min(n - 1, max(0, start + n_fft // 2 - n_fft))
        sigma = max(0.08, float(width_oct[idx])) / 2.355
        mask = np.exp(-0.5 * ((log_f - math.log2(max(20.0, float(centre_hz[idx])))) / sigma) ** 2)
        seg = np.fft.irfft(np.fft.rfft(x[start : start + n_fft] * win) * mask, n_fft) * win
        out[start : start + n_fft] += seg
        weight[start : start + n_fft] += win * win

    y = (out / np.maximum(weight, 1e-4))[n_fft : n_fft + n]
    return y / (float(np.abs(y).max()) + 1e-9)


def _glide_phase(freq_hz: np.ndarray) -> np.ndarray:
    return np.sin(2.0 * math.pi * np.cumsum(freq_hz) / SAMPLE_RATE)


def _synth_sfx_samples(name: str) -> np.ndarray:
    """Synthesize normalized [-0.89, 0.89] stereo float64 samples for a built-in SFX."""
    key = name.lower().strip()
    if key == "whoosh":
        dur = 0.56
        t = np.arange(int(dur * SAMPLE_RATE)) / SAMPLE_RATE
        peak = 0.28
        env = np.where(t < peak, np.exp(-((t - peak) / 0.13) ** 2), np.exp(-((t - peak) / 0.09) ** 2))
        centre = 320.0 * (2800.0 / 320.0) ** (env ** 0.7)
        air = _shaped_band_noise(len(t), centre, np.full(len(t), 1.35), seed=101)
        body = _shaped_band_noise(len(t), centre * 0.42, np.full(len(t), 1.7), seed=102)
        stereo = _pan_stereo((air + 0.45 * body) * env, -0.65 + 1.3 * (t / dur))
    elif key == "swoosh":
        dur = 0.36
        t = np.arange(int(dur * SAMPLE_RATE)) / SAMPLE_RATE
        peak = _CUT_SWOOSH_CREST_SEC
        env = np.where(t < peak, (t / peak) ** 2.2, np.exp(-(t - peak) / 0.024))
        centre = 420.0 * (4200.0 / 420.0) ** np.clip(t / peak, 0.0, 1.0) ** 1.35
        air = _shaped_band_noise(len(t), centre, np.full(len(t), 1.05), seed=201)
        stereo = _pan_stereo(air * env * np.clip(t / 0.01, 0.0, 1.0), 0.5 * (1.0 - np.clip(t / peak, 0.0, 1.0)))
    elif key == "film_burn":
        dur = 0.65
        t = np.arange(int(dur * SAMPLE_RATE)) / SAMPLE_RATE
        env = np.sin(math.pi * np.clip(t / dur, 0.0, 1.0)) ** 1.4
        warm_pad = _shaped_band_noise(len(t), 220.0 + 480.0 * env, np.full(len(t), 1.6), seed=301)
        crackle = _shaped_band_noise(len(t), np.full(len(t), 2800.0), np.full(len(t), 0.9), seed=302)
        rng = np.random.default_rng(303)
        flutter = (rng.uniform(0.0, 1.0, len(t)) > 0.996).astype(np.float64) * 0.45
        sub = np.sin(2.0 * math.pi * 68.0 * t) * 0.25
        mono = (warm_pad * 0.72 + crackle * 0.16 + flutter + sub) * env
        stereo = _pan_stereo(mono, 0.25 * np.sin(t * 7.0))
    elif key == "impact":
        dur = 0.72
        t = np.arange(int(dur * SAMPLE_RATE)) / SAMPLE_RATE
        sub = np.tanh(2.1 * _glide_phase(46.0 + 78.0 * np.exp(-t / 0.055)) * np.exp(-t / 0.17))
        punch = _shaped_band_noise(len(t), np.full(len(t), 820.0), np.full(len(t), 1.8), seed=401) * np.exp(-t / 0.04)
        mono = (0.75 * sub + 0.45 * punch) * np.clip(t / 0.002, 0.0, 1.0)
        mono *= np.clip((dur - t) / 0.06, 0.0, 1.0)
        stereo = _pan_stereo(mono, 0.0)
    elif key == "editorial_hit":
        dur, contact = 0.34, 0.045
        t = np.arange(int(dur * SAMPLE_RATE)) / SAMPLE_RATE
        after = np.maximum(0.0, t - contact)
        attack = np.minimum(1.0, after / 0.002)
        sweep = np.clip(t / contact, 0.0, 1.0)
        air = _shaped_band_noise(len(t), 540.0 + 1670.0 * sweep, np.full(len(t), 1.22), seed=801)
        prelap = 0.18 * air * sweep**2 * np.exp(-after / 0.022)
        body = _glide_phase(58 + 44 * np.exp(-after / .021)) * np.exp(-after / .073)
        grain = _shaped_band_noise(len(t), np.full(len(t), 1260.0), np.full(len(t), 1.55), seed=802)
        tap = (0.8 * body + 0.66 * grain * np.exp(-after / .028)) * attack
        stereo = (_pan_stereo(prelap, -.42 + .42 * sweep) + _pan_stereo(tap, 0.0))
        stereo *= np.clip((dur - t) / .04, 0.0, 1.0)[:, None]
    elif key == "pop":
        dur = 0.14
        t = np.arange(int(dur * SAMPLE_RATE)) / SAMPLE_RATE
        f = 920.0 - (920.0 - 280.0) * np.exp(-t / 0.012)
        tone = _glide_phase(f) * np.exp(-t / 0.028)
        thump = np.sin(2.0 * math.pi * 160.0 * t) * np.exp(-t / 0.016)
        mono = (tone + 0.5 * thump) * np.clip(t / 0.001, 0.0, 1.0)
        stereo = _pan_stereo(mono, 0.0)
    elif key == "click":
        dur = 0.05
        t = np.arange(int(dur * SAMPLE_RATE)) / SAMPLE_RATE
        mono = (np.sin(2.0 * math.pi * 2400.0 * t) * np.exp(-t / 0.003) + 0.5 * np.sin(2.0 * math.pi * 920.0 * t) * np.exp(-t / 0.007))
        stereo = _pan_stereo(mono * np.clip(t / 0.0004, 0.0, 1.0), 0.0)
    elif key == "riser":
        dur = 1.25
        t = np.arange(int(dur * SAMPLE_RATE)) / SAMPLE_RATE
        ramp = (t / dur) ** 2.2
        air = _shaped_band_noise(len(t), 350.0 + 4800.0 * ramp, np.full(len(t), 1.2), seed=501)
        shimmer = _glide_phase(180.0 + 960.0 * ramp) * 0.25
        mono = (air + shimmer) * ramp * np.clip((dur - t) / 0.03, 0.0, 1.0)
        stereo = _pan_stereo(mono, 0.0)
    elif key == "reverse_whoosh":
        dur = 0.55
        t = np.arange(int(dur * SAMPLE_RATE)) / SAMPLE_RATE
        u = t / dur
        env = (u ** 3.1) * np.clip((1.0 - u) / 0.04, 0.0, 1.0)
        air = _shaped_band_noise(len(t), 220.0 + 2400.0 * (u ** 2.0), np.full(len(t), 1.25), seed=901)
        sweep = _glide_phase(140.0 + 1750.0 * (u ** 2.2)) * 0.38
        stereo = _pan_stereo((air * 0.65 + sweep) * env, -0.35 + 0.35 * u)
    elif key == "sub_hit":
        dur = 0.80
        t = np.arange(int(dur * SAMPLE_RATE)) / SAMPLE_RATE
        freq = 32.0 + 64.0 * np.exp(-t / 0.07)
        sub = _glide_phase(freq) * np.exp(-t / 0.23)
        punch = _shaped_band_noise(len(t), np.full(len(t), 950.0), np.full(len(t), 1.5), seed=902) * np.exp(-t / 0.015) * 0.42
        mono = np.tanh((sub * 0.92 + punch) * 1.35) * np.clip(t / 0.002, 0.0, 1.0) * np.clip((dur - t) / 0.06, 0.0, 1.0)
        stereo = _pan_stereo(mono, 0.0)
    elif key == "tape_stop":
        dur = 0.48
        t = np.arange(int(dur * SAMPLE_RATE)) / SAMPLE_RATE
        u = t / dur
        freq = 440.0 * np.maximum(0.0, 1.0 - u ** 0.72) ** 2 + 28.0
        mono = _glide_phase(freq) * np.exp(-u * 2.8) * np.clip(t / 0.003, 0.0, 1.0) * np.clip((dur - t) / 0.03, 0.0, 1.0)
        stereo = _pan_stereo(mono, 0.0)
    elif key == "ui_blip":
        dur = 0.16
        t = np.arange(int(dur * SAMPLE_RATE)) / SAMPLE_RATE
        p1 = np.sin(2.0 * math.pi * 980.0 * t) * np.exp(-t / 0.031)
        t2 = np.maximum(0.0, t - 0.04)
        p2 = np.where(t >= 0.04, 0.65 * np.sin(2.0 * math.pi * 1470.0 * t2) * np.exp(-t2 / 0.026), 0.0)
        stereo = _pan_stereo((p1 + p2) * np.clip(t / 0.001, 0.0, 1.0), 0.12)
    elif key == "shutter":
        dur = 0.12
        t = np.arange(int(dur * SAMPLE_RATE)) / SAMPLE_RATE
        sn1 = _shaped_band_noise(len(t), np.full(len(t), 2200.0), np.full(len(t), 1.6), seed=903)
        sn2 = _shaped_band_noise(len(t), np.full(len(t), 1450.0), np.full(len(t), 1.4), seed=904)
        env = np.exp(-t / 0.009) + 0.62 * np.exp(-np.abs(t - 0.035) / 0.007)
        stereo = _pan_stereo((sn1 * 0.6 + sn2 * 0.4) * env * np.clip(t / 0.0005, 0.0, 1.0), 0.0)
    else:
        # ambient_warm: soft low-level studio air bed
        dur = 3.0
        t = np.arange(int(dur * SAMPLE_RATE)) / SAMPLE_RATE
        warm_l = _shaped_band_noise(len(t), np.full(len(t), 240.0), np.full(len(t), 2.2), seed=601) * 0.35
        warm_r = _shaped_band_noise(len(t), np.full(len(t), 260.0), np.full(len(t), 2.2), seed=602) * 0.35
        fade = np.clip(t / 0.15, 0.0, 1.0) * np.clip((dur - t) / 0.15, 0.0, 1.0)
        stereo = np.stack([warm_l * fade, warm_r * fade], axis=1)

    peak = float(np.abs(stereo).max()) or 1.0
    # Peak limit -1.0 dBFS cleanly
    return np.clip(stereo / peak * 0.89, -0.95, 0.95)


def ensure_sfx_wav(name: str, sfx_cache_dir: Path) -> Path:
    """Return cached 48 kHz 16-bit stereo WAV path for `name`, synthesizing cleanly if absent."""
    clean = name.lower().strip()
    if clean not in SUPPORTED_SFX:
        raise ValueError(f"Unsupported procedural SFX '{name}'. Valid options: {SUPPORTED_SFX}")
    sfx_cache_dir.mkdir(parents=True, exist_ok=True)
    target = sfx_cache_dir / f"{clean}_48k_v1.wav"
    if target.exists() and target.stat().st_size > 1024:
        return target

    from clipflow.core.native import get_native

    native = get_native()
    if native is not None:
        try:
            native.write_sfx_wav(clean, str(target))
            return target
        except ValueError:
            pass  # Fall back cleanly for newer Python-only SFX names.

    stereo = _synth_sfx_samples(clean)
    pcm16 = np.round(stereo * 32767.0).clip(-32768, 32767).astype("<i2")
    tmp = sfx_cache_dir / f".tmp_{clean}.wav"
    with wave.open(str(tmp), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(SAMPLE_RATE)
        wf.writeframes(pcm16.tobytes())
    tmp.replace(target)
    return target


def plan_sfx_events(
    *,
    duration_sec: float,
    cut_times: list[float],
    beat_times: list[float],
    has_hook: bool,
    cfg: SoundDesignConfig,
) -> list[dict[str, Any]]:
    """Plan well-spaced sound cues aligned to real opening hooks, cuts, and film burns."""
    if not cfg.sound_design_enabled or duration_sec < 0.4:
        return []

    valid_struct = [
        {
            "t": float(ev["t"]) if ev.get("verified_contact") is True else round(float(ev["t"]), 4),
            "name": str(ev["name"]).lower().strip(),
            "gain_db": round(_clamp(ev.get("gain_db"), -42.0, -6.0, -26.0), 1),
            **({"verified_contact": True} if ev.get("verified_contact") is True else {}),
        }
        for ev in (cfg.structural_sfx_events or [])
        if isinstance(ev, dict)
        and str(ev.get("name", "")).lower().strip() in SUPPORTED_SFX
        and 0.0 <= float(ev.get("t", -1.0)) <= max(0.0, duration_sec - 0.05)
    ]
    # A saved timeline and its composition can both request the same hit.
    # Resolve collisions on the mixer's millisecond clock, preserving distinct
    # layered sounds and the editor's first gain unless timing was verified.
    unique: dict[tuple[str, int], dict[str, Any]] = {}
    for cue in valid_struct:
        key = (cue["name"], round(cue["t"] * 1000))
        previous = unique.get(key)
        if previous is None or (cue.get("verified_contact") and not previous.get("verified_contact")):
            unique[key] = cue
    valid_struct = list(unique.values())
    if cfg.structural_sfx_only or cfg.sfx_intensity <= 0.01:
        return sorted(valid_struct, key=lambda ev: ev["t"])

    gain_offset = (cfg.sfx_intensity - 0.5) * 8.0
    events: list[dict[str, Any]] = list(valid_struct)
    min_gap = 1.6

    def _can_place(t: float) -> bool:
        return 0.0 <= t <= max(0.0, duration_sec - 0.2) and all(abs(t - ev["t"]) >= min_gap for ev in events)

    if cfg.impact_on_hooks and has_hook and _can_place(0.04):
        events.append({"t": 0.04, "name": "impact", "gain_db": round(-16.5 + gain_offset, 1)})

    if cfg.film_burn_sfx:
        for bt in sorted(beat_times):
            t_ev = max(0.0, round(bt - 0.14, 3))
            if _can_place(t_ev):
                events.append({"t": t_ev, "name": "film_burn", "gain_db": round(-14.5 + gain_offset, 1)})

    # Add a subtle pre-payoff riser leading into a major transition / closing beat (never overlapping speech climax)
    late_beats = [bt for bt in sorted(set(cut_times) | set(beat_times)) if duration_sec * 0.45 <= bt <= duration_sec - 1.5]
    if late_beats and cfg.sfx_intensity >= 0.35:
        riser_t = max(0.2, round(late_beats[0] - 1.20, 3))
        if _can_place(riser_t):
            events.append({"t": riser_t, "name": "riser", "gain_db": round(-21.5 + gain_offset, 1)})

    if cfg.whoosh_on_cuts:
        for ct in sorted(cut_times):
            # Clamping at zero makes an early cut sound late. If the full
            # rise cannot fit, leave the cut dry instead of faking the hit.
            if not _CUT_SWOOSH_CREST_SEC <= ct < duration_sec:
                continue
            t_ev = round(ct - _CUT_SWOOSH_CREST_SEC, 3)
            if _can_place(t_ev):
                events.append({"t": t_ev, "name": "swoosh", "gain_db": round(-18.0 + gain_offset, 1)})

    return sorted(events[:8], key=lambda ev: ev["t"])


def build_default_sound_for_style(style_key: str) -> SoundDesignConfig:
    """Return tasteful sound design presets aligned to editorial tone."""
    key = style_key.lower().strip()
    if key in {"minimalist", "documentary"}:
        return SoundDesignConfig(sound_design_enabled=False, dialogue_enhance=True)
    if key in {"cinematic_editorial", "vintage_film", "emotional_storytelling", "luxury_editorial"}:
        return SoundDesignConfig(
            sound_design_enabled=True,
            sfx_intensity=0.38,
            whoosh_on_cuts=False,
            film_burn_sfx=True,
            impact_on_hooks=True,
            dialogue_enhance=True,
        )
    if key in {"streamer_reaction", "gaming", "kinetic_typography"}:
        return SoundDesignConfig(
            sound_design_enabled=True,
            sfx_intensity=0.52,
            whoosh_on_cuts=True,
            film_burn_sfx=True,
            impact_on_hooks=True,
            dialogue_enhance=True,
        )
    return SoundDesignConfig(
        sound_design_enabled=False,
        sfx_intensity=0.30,
        whoosh_on_cuts=True,
        film_burn_sfx=False,
        impact_on_hooks=True,
        dialogue_enhance=True,
    )
