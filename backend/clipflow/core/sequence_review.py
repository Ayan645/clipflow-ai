"""Opt-in, output-clock evidence for editorial playback review."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass
import math

import cv2
import numpy as np

from clipflow.core.sound_design import foley_attack_sample

REVIEW_SAMPLE_RATE = 16_000


@dataclass(frozen=True)
class ProtectedHold:
    start_sec: float
    end_sec: float
    reason: str


@dataclass(frozen=True)
class FoleyReference:
    """A reviewed picture contact timestamp and its isolated PCM cue at 16 kHz."""

    contact_sec: float
    cue_pcm: np.ndarray


def inspect_motion(cap, fps: float, protected: tuple[ProtectedHold, ...]) -> dict:
    """Stream a small proxy over the whole render. Timing uses the CFR output clock."""
    stride = max(1, round(fps / 10))
    third = deque(maxlen=3)
    windows = []
    index = 0
    width = height = 0
    cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
    while cap.grab():
        if index % stride == 0:
            ok, image = cap.retrieve()
            if not ok or image is None:
                break
            if not width:
                scale = 144 / max(image.shape[:2])
                width, height = [max(4, round(side * scale)) for side in image.shape[1::-1]]
            small = cv2.resize(image, (width, height), interpolation=cv2.INTER_AREA)
            third.append(cv2.cvtColor(small, cv2.COLOR_BGR2GRAY))
            if len(third) == 3:
                delta = cv2.absdiff(third[0], third[-1])
                changed = delta >= 11
                cy, cx = height // 4, width // 4
                center = changed[cy:height - cy, cx:width - cx]
                outside = (np.count_nonzero(changed) - np.count_nonzero(center)) / (changed.size - center.size)
                left = changed[:, :width // 2]
                right = changed[:, width // 2:]
                windows.append({
                    "time_sec": round(index / fps, 4),
                    "area": round(float(changed.mean()), 4),
                    "center": round(float(center.mean()), 4),
                    "outside": round(float(outside), 4),
                    "left": round(float(left.mean()), 4),
                    "right": round(float(right.mean()), 4),
                    "mean_delta": round(float(delta.mean()), 3),
                })
        index += 1

    # Do not call a protected beat unnecessary even when the render is nearly static.
    # A low-motion interval alone cannot tell whether an editor should shorten it.
    duration = index / fps
    protected = tuple(sorted(protected, key=lambda item: item.start_sec))
    runs = []
    start = None
    for t, quiet in [(row["time_sec"], max(row["area"], row["center"], row["outside"]) < .015
                      and row["mean_delta"] < .85) for row in windows] + [(duration, False)]:
        if quiet and start is None:
            start = t
        if not quiet and start is not None:
            if t - start >= 1.4:
                runs.append((start, t))
            start = None

    suggestions = []
    for lo, hi in runs:
        lo = max(.35, lo)
        hi = min(duration - .5, hi)
        for hold in protected:
            if hold.end_sec <= lo or hold.start_sec >= hi:
                continue
            if hold.start_sec - lo >= 1.4:
                suggestions.append([round(lo, 3), round(hold.start_sec, 3)])
            lo = max(lo, hold.end_sec)
        if hi - lo >= 1.4:
            suggestions.append([round(lo, 3), round(hi, 3)])
    return {
        "frames_traversed": index,
        "coverage_sec": round(duration, 4),
        "sample_interval_sec": round(stride / fps, 4),
        "motion_windows": windows,
        "protected_holds": [
            {"start_sec": h.start_sec, "end_sec": h.end_sec, "reason": h.reason}
            for h in protected
        ],
        "low_motion_for_review": suggestions,
    }


def inspect_mono(stereo: np.ndarray, sample_rate: int = REVIEW_SAMPLE_RATE) -> dict:
    """Report audible energy lost in a 300–6500 Hz equal-weight mono fold-down."""
    if not len(stereo):
        return {"status": "unavailable", "risky_windows": []}
    size = sample_rate // 8
    count = len(stereo) // size
    if not count:
        return {"status": "too_short", "risky_windows": []}
    frames = stereo[:count * size].reshape(count, size, 2)
    taper = np.hanning(size)
    frequencies = np.fft.rfftfreq(size, 1 / sample_rate)
    band = (frequencies >= 300) & (frequencies <= 6500)
    spectrum = np.fft.rfft(frames * taper[None, :, None], axis=1)[:, band]
    channel_power = np.sum(np.abs(spectrum) ** 2, axis=1) * 2 / (size * np.sum(taper ** 2))
    stereo_power = channel_power.mean(axis=1)
    mono_power = np.sum(np.abs(spectrum.mean(axis=2)) ** 2, axis=1) * 2 / (size * np.sum(taper ** 2))
    loss = 10 * np.log10(np.maximum(mono_power, 1e-12) / np.maximum(stereo_power, 1e-12))
    audible = stereo_power >= 10 ** (-48 / 10)
    risky = []
    for index in np.flatnonzero(audible & (loss <= -9)):
        start, end = index * size / sample_rate, (index + 1) * size / sample_rate
        if risky and risky[-1]["end_sec"] == start:
            risky[-1]["end_sec"] = end
            risky[-1]["worst_loss_db"] = min(risky[-1]["worst_loss_db"], round(float(loss[index]), 1))
        else:
            risky.append({"start_sec": start, "end_sec": end, "worst_loss_db": round(float(loss[index]), 1)})
    return {"status": "sampled" if np.any(audible) else "quiet", "risky_windows": risky}


def inspect_foley(stereo: np.ndarray, reference: FoleyReference, fps: float) -> dict:
    """Find occurrences of one known cue near the verified picture contact."""
    rate = REVIEW_SAMPLE_RATE
    cue = np.asarray(reference.cue_pcm, dtype=np.float32)
    if cue.ndim == 1:
        cue = cue[:, None]
    if cue.ndim != 2 or cue.shape[1] not in (1, 2) or not len(cue) or not np.isfinite(cue).all():
        raise ValueError("Use finite mono or stereo PCM for the isolated Foley reference")
    contact = reference.contact_sec
    if not math.isfinite(contact) or contact < 0 or not math.isfinite(fps) or fps <= 0:
        raise ValueError("Contact time and output frame rate must be valid")
    strongest = int(np.argmax(np.sum(cue ** 2, axis=0)))
    attack = foley_attack_sample(cue, rate)
    result = {"contact_sec": contact, "frame_tolerance_sec": 1 / fps, "attacks": [],
              "within_frame": False, "duplicate": False}
    if attack is None or not len(stereo):
        return {**result, "status": "unavailable"}
    # Include several dozen milliseconds of the same cue. A designed double latch
    # inside one recording should match as one event.
    template = cue[attack:attack + rate // 12, strongest].copy()
    if len(template) < rate // 50:
        return {**result, "status": "unavailable"}
    template -= np.mean(template)
    wanted = round(contact * rate)
    lo, hi = max(0, wanted - round(.35 * rate)), wanted + round(.40 * rate)
    mono = stereo[lo:hi + len(template), strongest].astype(np.float64)
    if len(mono) < len(template) or np.linalg.norm(template) < 1e-5:
        return {**result, "status": "unavailable"}
    length = len(template)
    prefix = np.r_[0.0, np.cumsum(mono)]
    square = np.r_[0.0, np.cumsum(mono ** 2)]
    energy = square[length:] - square[:-length] - (prefix[length:] - prefix[:-length]) ** 2 / length
    dot = np.correlate(mono, template, mode="valid")
    match = dot / (np.linalg.norm(template) * np.sqrt(np.maximum(energy, 1e-12)))
    # A high match requirement avoids calling similarly pitched room sounds
    # duplicate Foley. A masked cue remains unconfirmed.
    candidates = np.flatnonzero((match >= .85) & (dot >= .07 * float(template @ template)))
    found: list[int] = []
    for candidate in sorted(candidates, key=lambda i: match[i], reverse=True):
        if all(abs(candidate - other) >= rate * .045 for other in found):
            found.append(int(candidate))
    for sample in sorted(found):
        t = (lo + sample) / rate
        result["attacks"].append({"time_sec": round(t, 6), "offset_ms": round(1000 * (t - contact), 2),
                                  "correlation": round(float(match[sample]), 3)})
    result["within_frame"] = any(abs(lo + s - contact * rate) <= rate / fps for s in found)
    result["duplicate"] = len(found) > 1
    return {**result, "status": "matched" if found else "not_confirmed"}
