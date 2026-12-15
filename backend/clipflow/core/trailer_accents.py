"""Short, authored optical transitions and Foley for the registered-source trailer path."""
from __future__ import annotations

import math
from pathlib import Path
from typing import Literal

import cv2
import numpy as np
from pydantic import BaseModel, ConfigDict, Field

from clipflow.core.sound_design import (
    SAMPLE_RATE, _glide_phase, _pan_stereo, _shaped_band_noise, _synth_sfx_samples,
)


class OpticalAccent(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    kind: Literal["gate", "light_leak", "recoil", "double_exposure", "glint", "bloom"]
    at: float = Field(ge=0)
    duration: float = Field(ge=0.18, le=1.25)
    strength: float = Field(default=0.8, gt=0, le=1)
    reason: str = Field(min_length=1, max_length=200)


# Durations include release tails. These names cannot resolve to arbitrary file paths.
SFX_LENGTH = {
    "impact": .55, "sweep": .75, "whoosh": .56, "film_burn": .65, "swoosh": .36,
    "projector": 1.85, "shutter": .26, "pass_by": 1.42, "footfall": .24,
    "downbeat": 1.6, "swell": 1.15, "drum": .24,
}


def sound_samples(kind: str) -> np.ndarray:
    """48 kHz stereo. Reuse the shared library for air and optical textures."""
    if kind in ("whoosh", "swoosh", "film_burn"):
        return _synth_sfx_samples(kind)
    if kind not in SFX_LENGTH or kind in ("impact", "sweep"):
        raise ValueError("Unknown stereo accent.")
    rate = SAMPLE_RATE
    t = np.arange(round(rate*SFX_LENGTH[kind])) / rate
    p = t / SFX_LENGTH[kind]
    rng = np.random.default_rng(637)

    def noise(center, width):
        return _shaped_band_noise(len(t), np.broadcast_to(center, t.shape),
                                  np.full(len(t), width), int(rng.integers(100000)))

    pan = 0
    if kind in ("projector", "shutter"):
        # Two impulses per pull-down, with independent transport and metal resonances.
        dry = np.zeros_like(t)
        hits = np.arange(.01, 1.79, 1/24) if kind == "projector" else [.002, .042, .108]
        for i, at in enumerate(hits):
            j = round((at + rng.uniform(-.0007, .0007)) * rate)
            dry[j] = rng.uniform(.65, 1) * (1 if i % 2 == 0 else .76)
            dry[j+309] = -.44 * dry[j]
        kernel = t[:round(.036*rate)]
        click = (rng.normal(0, .36, len(kernel)) + np.sin(2*np.pi*1420*kernel)*.3 +
                 np.sin(2*np.pi*452*kernel)*.6) * np.exp(-kernel*205)
        mono = np.convolve(dry, click)[:len(t)]
        if kind == "projector":
            mono += .14*noise(360, 2.3) + .055*np.sin(2*np.pi*97*t)
            mono *= np.minimum(1, np.minimum(t/.055, (1-p)*6))
    elif kind == "pass_by":
        # Doppler pitch bend and pan follow the same pass, peaking halfway through.
        sweep = np.tanh((p-.5)*6)
        motor = _glide_phase(76-24*sweep) + .43*_glide_phase(151-48*sweep)
        mono = (.44*motor + noise(700-360*sweep, 2.4)) * np.sin(np.pi*p)**2.6
        pan = -.89*sweep
    elif kind == "footfall":
        mono = (_glide_phase(91+112*np.exp(-t*48))*.64 + noise(450, 2)) * np.exp(-t*25)
        mono += .44*noise(2600, 2)*np.exp(-abs(t-.038)*65)
    elif kind == "drum":
        # Short low tom with a beater and a midrange skin resonance for phone playback.
        body = _glide_phase(62 + 108*np.exp(-t*54))
        skin = _glide_phase(155 + 82*np.exp(-t*87))
        mono = np.tanh(1.85*(body + .45*skin)*np.exp(-t*14))
        mono += .64*noise(1080, 2.5)*np.exp(-t*42) + .55*noise(230, 1.8)*np.exp(-t*22)
    elif kind == "downbeat":
        mono = _glide_phase(43+67*np.exp(-t*27))*np.exp(-3.6*t)
        mono += .45*_glide_phase(86+35*np.exp(-t*12))*np.exp(-5.7*t)
        mono += .63*noise(170, 2)*np.exp(-2.6*t) + .22*noise(1450, 2)*np.exp(-22*t)
    else:
        mono = (noise(120+1460*p**3, 2.4) + .5*noise(88+80*p, 1.4)) * p**2.3
        pan = .55*np.sin(2*np.pi*p)
    mono *= np.minimum(1, np.minimum(t/.003, (1-p)*35))
    stereo = _pan_stereo(mono, pan)
    return stereo * (.9/max(1e-8, np.abs(stereo).max()))


def _aperture(frame: np.ndarray) -> tuple[int, int]:
    """Protect symmetric hard mattes. Do not infer bars from a single dark corner."""
    h = frame.shape[0]
    rows = (np.max(frame[:, ::6], axis=-1) > 10).mean(axis=1) > .06
    if not rows.any():
        return 0, h
    top, bottom = int(rows.argmax()), int(rows[::-1].argmax())
    if abs(top-bottom) > .02*h or min(top, bottom) < .025*h:
        return 0, h
    inset = min(max(top, bottom), h//4)
    return inset, h-inset


def _leak(img: np.ndarray, phase: float, strength: float, texture: np.ndarray) -> np.ndarray:
    """Moving, irregular exposure front, with a narrower hot core and a red fringe."""
    h, w = img.shape[:2]
    small = cv2.resize(img, (320, 160), interpolation=cv2.INTER_AREA)
    lum = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY).astype(np.float32)/255
    glow = cv2.GaussianBlur(np.maximum(lum-.47, 0), (0, 0), 6)
    x = np.linspace(0, 1, 320, dtype=np.float32)[None, :]
    y = np.linspace(-1, 1, 160, dtype=np.float32)[:, None]
    d = x - (phase*1.7-.35) + .13*y*y - .14*y + .52*texture - .16*glow
    intensity = strength*math.sin(math.pi*phase)**1.4
    energy = np.exp(-np.abs(d)*5.7)*1.65 + .53*glow + .26*np.exp(-abs(d)*1.6)
    light = np.stack([np.maximum(energy-.64, 0)*.54,
                      np.maximum(energy-.22, 0)*.71, energy], axis=-1)
    transmittance = np.exp(-light*intensity*1.6).astype(np.float32)
    keep = cv2.resize(transmittance, (w, h), interpolation=cv2.INTER_LINEAR)
    return 255 - cv2.multiply(255-img, keep, dtype=cv2.CV_8U)


def _lens(img, phase, amount, glint, origin):
    """Scatter the plate's own highlights. Anchor the horizontal flare to a highlight."""
    h, w = img.shape[:2]
    small = cv2.resize(img, (320, 160), interpolation=cv2.INTER_AREA).astype(np.float32)/255
    highlights = np.maximum(small - .36, 0)
    glow = cv2.GaussianBlur(highlights, (0, 0), 8)
    energy = glow * (1.6 if glint else 4.8) + cv2.GaussianBlur(highlights, (0, 0), 22)*1.7
    if glint:
        x = np.linspace(0, 1, 320, dtype=np.float32)[None, :]
        y = np.linspace(0, 1, 160, dtype=np.float32)[:, None]
        cx, cy = origin
        dx, dy = x - cx - (phase-.5)*.44, y - cy
        haze = np.exp(-((dx/.19)**2+(dy/.38)**2))
        streak = np.exp(-abs(dy)*82-abs(dx)*2)
        spot = np.exp(-((dx/.042)**2+(dy/.08)**2))
        energy += (haze*.67 + streak*1.12 + spot*1.8)[:, :, None] * np.array([.48,.79,1.], np.float32)
    keep = np.exp(-energy * amount * math.sin(math.pi*phase)**2)
    return 255-cv2.multiply(255-img, cv2.resize(keep, (w, h)), dtype=cv2.CV_8U)


def _optical(img, before, after, cue, phase, texture, origin):
    h, w = img.shape[:2]
    amount = cue.strength
    if cue.kind == "light_leak":
        return _leak(img, phase, amount, texture)
    if cue.kind in ("glint", "bloom"):
        return _lens(img, phase, amount, cue.kind == "glint", origin)
    if cue.kind == "gate":
        # Pull one physical frame past the next. Vertical blur follows shutter travel.
        u = np.clip((phase-.20)/.60, 0., 1.)
        distance = round(h*u*u*(3-2*u))
        speed = math.sin(math.pi*u)*amount
        if not 0 < distance < h:
            return img
        first, second = (img, after) if phase < .5 else (before, img)
        roll = np.vstack((first[distance:], second[:distance]))
        edge = h-distance
        roll[max(0, edge-h//90):edge] = (5, 8, 14)
        roll[edge:edge+max(1, h//220)] = (129, 190, 225)
        size = 2*round(h*.052*speed)+1
        smear = cv2.blur(roll, (1, size))
        return cv2.addWeighted(roll, 1-speed*.81, smear, speed*.81, 0)
    if cue.kind == "double_exposure":
        # Hold the outgoing image as the new performance emerges through its shadows.
        u = phase*phase*(3-2*phase)
        first, second = (img, after) if phase < .5 else (before, img)
        dissolve = cv2.addWeighted(first, 1-u, second, u, 0)
        overlap = 4*u*(1-u)*amount
        screen = 255-cv2.multiply(255-first, 255-second, scale=1/255)
        return cv2.addWeighted(dissolve, 1-.58*overlap, screen, .58*overlap, 0)
    # Short displacement with damped recovery and a directional shutter trail.
    amp = amount*math.exp(-phase*4.5)*(1-phase)
    scale = 1+.13*amp
    mat = cv2.getRotationMatrix2D((.5*w, .5*h), -.95*amp*math.cos(11*phase), scale)
    mat[:, 2] += [w*.036*amp*math.cos(13*phase), h*.023*amp*math.sin(16*phase)]
    struck = cv2.warpAffine(img, mat, (w, h), borderMode=cv2.BORDER_REFLECT_101)
    return cv2.addWeighted(struck, 1-.67*amp, cv2.blur(struck, (2*round(.016*w*amp)+1, 1)), .67*amp, 0)


def optical_windows(path: Path, cues: list[OpticalAccent], fps: float, scratch: Path):
    """Materialize only affected frames from the normalized, silent sequence plate."""
    if not cues:
        return
    capture = cv2.VideoCapture(str(path))
    try:
        if not capture.isOpened():
            raise RuntimeError("Could not open the trailer plate for optical effects.")

        def read(index=None):
            if index is not None:
                capture.set(cv2.CAP_PROP_POS_FRAMES, index)
            ok, frame = capture.read()
            if not ok:
                raise RuntimeError("A transition exceeds the available picture. Move it inside the cut.")
            return frame

        for i, cue in enumerate(cues):
            start, stop = round(cue.at*fps), round((cue.at+cue.duration)*fps)
            if stop-start < 2:
                raise ValueError("Allow at least two frames for an optical transition.")
            middle = round((cue.at+cue.duration/2)*fps)
            prior, following = read(middle-1), read()
            top, bottom = _aperture(prior)
            next_top, next_bottom = _aperture(following)
            if abs(next_top-top) <= .015*prior.shape[0]:
                top, bottom = max(top, next_top), min(bottom, next_bottom)
            else:
                top, bottom = 0, prior.shape[0]
            sample = cv2.resize(following[top:bottom], (160, 80), interpolation=cv2.INTER_AREA)
            lum = cv2.GaussianBlur(cv2.cvtColor(sample, cv2.COLOR_BGR2GRAY), (9, 9), 2)
            y, x = np.unravel_index(lum[6:74, 8:152].argmax(), (68, 144))
            origin = (float(x+8)/160, float(y+6)/80)
            rng = np.random.default_rng(718+start)
            texture = sum(cv2.resize(rng.normal(size=(n, n*2)).astype(np.float32),
                                     (320, 160), interpolation=cv2.INTER_CUBIC)*(.075/math.sqrt(n))
                          for n in (4, 15, 60, 160))
            target = scratch / f"optical-{i}.yuv"
            with target.open("wb") as stream:
                for idx in range(start, stop):
                    frame = read(start if idx == start else None)
                    phase = (idx-start)/(stop-start-1)
                    frame[top:bottom] = _optical(
                        frame[top:bottom], prior[top:bottom], following[top:bottom], cue, phase, texture, origin,
                    )
                    stream.write(cv2.cvtColor(frame, cv2.COLOR_BGR2YUV_I420))
            yield target, start, stop
    finally:
        capture.release()
