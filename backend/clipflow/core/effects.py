"""Procedural cinematic effects, .cube 3D LUT parser, and color grading engine.

Designed for 8 GB Apple Silicon M1 performance: precomputes quarter-resolution
optical masks, tileable monochrome luminance grain banks, and quantized 3D LUTs
so frame rendering stays low-memory and near real-time while remaining
completely configurable (every effect supports 0.0-1.0 intensity or off).
"""

from __future__ import annotations

from dataclasses import dataclass, field, asdict
import math
from pathlib import Path
from typing import Any

import cv2
import numpy as np


VALID_GRAIN_STYLES = {"none", "16mm", "35mm"}
VALID_COLOR_GRADES = {
    "none",
    "kodak_warm",
    "teal_orange",
    "moody_doc",
    "clean_commercial",
    "bw_noir",
    "vintage_70s",
}


def _clamp01(value: Any, default: float = 0.0) -> float:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return default
    if math.isnan(v) or math.isinf(v):
        return default
    return max(0.0, min(1.0, v))


@dataclass
class EffectsConfig:
    """Normalized cinematic effect and color grading parameters."""

    film_grain_style: str = "none"
    film_grain_intensity: float = 0.0
    halation_intensity: float = 0.0
    bloom_intensity: float = 0.0
    light_leak_intensity: float = 0.0
    film_burn_intensity: float = 0.0
    vignette_intensity: float = 0.0
    gate_weave_intensity: float = 0.0
    chromatic_aberration_intensity: float = 0.0
    exposure_ramp_intensity: float = 0.0
    motion_blur_intensity: float = 0.0
    fade_transition_sec: float = 0.0
    color_grade_preset: str = "none"
    color_lut_path: str | None = None
    preserve_original_edit: bool = False

    @classmethod
    def from_dict(cls, data: dict[str, Any] | None) -> "EffectsConfig":
        if not isinstance(data, dict):
            return cls()
        grain_style = str(data.get("film_grain_style") or "none").lower().strip()
        if grain_style not in VALID_GRAIN_STYLES:
            grain_style = "none"
        grade = str(data.get("color_grade_preset") or "none").lower().strip()
        if grade not in VALID_COLOR_GRADES:
            grade = "none"
        lut_path = data.get("color_lut_path")
        lut_str = str(lut_path).strip() if lut_path else None
        fade_sec = max(0.0, min(2.0, float(data.get("fade_transition_sec") or 0.0)))
        cfg = cls(
            film_grain_style=grain_style,
            film_grain_intensity=_clamp01(data.get("film_grain_intensity"), 0.0),
            halation_intensity=_clamp01(data.get("halation_intensity"), 0.0),
            bloom_intensity=_clamp01(data.get("bloom_intensity"), 0.0),
            light_leak_intensity=_clamp01(data.get("light_leak_intensity"), 0.0),
            film_burn_intensity=_clamp01(data.get("film_burn_intensity"), 0.0),
            vignette_intensity=_clamp01(data.get("vignette_intensity"), 0.0),
            gate_weave_intensity=_clamp01(data.get("gate_weave_intensity"), 0.0),
            chromatic_aberration_intensity=_clamp01(data.get("chromatic_aberration_intensity"), 0.0),
            exposure_ramp_intensity=_clamp01(data.get("exposure_ramp_intensity"), 0.0),
            motion_blur_intensity=_clamp01(data.get("motion_blur_intensity"), 0.0),
            fade_transition_sec=fade_sec,
            color_grade_preset=grade,
            color_lut_path=lut_str,
            preserve_original_edit=bool(data.get("preserve_original_edit", False)),
        )
        if cfg.preserve_original_edit:
            return cfg.zeroed(preserve=True)
        return cfg

    def zeroed(self, *, preserve: bool = False) -> "EffectsConfig":
        """Return a neutral configuration with all visual effects disabled."""
        return EffectsConfig(preserve_original_edit=preserve)

    def merged_with(self, override: dict[str, Any] | None) -> "EffectsConfig":
        """Overlay clip-level overrides onto template defaults."""
        if not isinstance(override, dict) or not override:
            return self
        base = asdict(self)
        for key, val in override.items():
            if key in base and val is not None:
                base[key] = val
        return EffectsConfig.from_dict(base)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def has_any_effect(self) -> bool:
        if self.preserve_original_edit:
            return False
        return any(
            [
                self.film_grain_style != "none" and self.film_grain_intensity > 0.0,
                self.halation_intensity > 0.0,
                self.bloom_intensity > 0.0,
                self.light_leak_intensity > 0.0,
                self.film_burn_intensity > 0.0,
                self.vignette_intensity > 0.0,
                self.gate_weave_intensity > 0.0,
                self.chromatic_aberration_intensity > 0.0,
                self.exposure_ramp_intensity > 0.0,
                self.motion_blur_intensity > 0.0,
                self.fade_transition_sec > 0.0,
                self.color_grade_preset != "none",
                bool(self.color_lut_path),
            ]
        )


@dataclass
class ParsedCubeLut:
    """Parsed 3D or 1D `.cube` Lookup Table ready for fast evaluation."""

    size: int
    is_3d: bool
    table: np.ndarray  # shape (N, N, N, 3) float32 in RGB order [0, 1] or (N, 3) for 1D
    domain_min: tuple[float, float, float] = (0.0, 0.0, 0.0)
    domain_max: tuple[float, float, float] = (1.0, 1.0, 1.0)
    title: str = ""


def load_cube_lut(lut_path: str | Path) -> ParsedCubeLut:
    """Parse an Adobe/DaVinci `.cube` LUT file safely.

    Supports both `LUT_3D_SIZE` (RGB outer loops: R fastest or standard cube ordering
    per Adobe .cube spec where R changes fastest, G next, B slowest) and `LUT_1D_SIZE`.
    """
    path = Path(lut_path).expanduser().resolve()
    if not path.exists() or not path.is_file():
        raise FileNotFoundError(f"LUT file not found: {path}")

    size_3d: int | None = None
    size_1d: int | None = None
    domain_min = (0.0, 0.0, 0.0)
    domain_max = (1.0, 1.0, 1.0)
    title = path.stem
    rows: list[tuple[float, float, float]] = []

    with path.open("r", encoding="utf-8", errors="ignore") as handle:
        for raw_line in handle:
            line = raw_line.split("#", 1)[0].strip()
            if not line:
                continue
            parts = line.split()
            head = parts[0].upper()
            if head == "TITLE" and len(parts) > 1:
                title = line[5:].strip().strip('"')
                continue
            if head == "LUT_3D_SIZE" and len(parts) == 2:
                size_3d = int(parts[1])
                continue
            if head == "LUT_1D_SIZE" and len(parts) == 2:
                size_1d = int(parts[1])
                continue
            if head == "DOMAIN_MIN" and len(parts) == 4:
                domain_min = (float(parts[1]), float(parts[2]), float(parts[3]))
                continue
            if head == "DOMAIN_MAX" and len(parts) == 4:
                domain_max = (float(parts[1]), float(parts[2]), float(parts[3]))
                continue
            if len(parts) == 3:
                try:
                    rows.append((float(parts[0]), float(parts[1]), float(parts[2])))
                except ValueError:
                    continue

    if size_3d is not None:
        expected = size_3d ** 3
        if len(rows) != expected:
            raise ValueError(f"Expected {expected} entries for {size_3d}^3 .cube LUT, found {len(rows)}")
        # Standard .cube spec: R increments fastest, then G, then B -> reshape (B, G, R, 3) then transpose to (R, G, B, 3)
        arr = np.asarray(rows, dtype=np.float32).reshape((size_3d, size_3d, size_3d, 3))
        arr = np.transpose(arr, (2, 1, 0, 3)).copy()
        return ParsedCubeLut(
            size=size_3d,
            is_3d=True,
            table=np.clip(arr, 0.0, 1.0),
            domain_min=domain_min,
            domain_max=domain_max,
            title=title,
        )

    if size_1d is not None:
        if len(rows) != size_1d:
            raise ValueError(f"Expected {size_1d} entries for 1D .cube LUT, found {len(rows)}")
        arr = np.clip(np.asarray(rows, dtype=np.float32), 0.0, 1.0)
        return ParsedCubeLut(
            size=size_1d,
            is_3d=False,
            table=arr,
            domain_min=domain_min,
            domain_max=domain_max,
            title=title,
        )

    raise ValueError(f"Unsupported .cube LUT without LUT_3D_SIZE or LUT_1D_SIZE: {path}")


def apply_cube_lut_bgr(frame_bgr: np.ndarray, lut: ParsedCubeLut, strength: float = 1.0) -> np.ndarray:
    """Apply a parsed 1D or 3D .cube LUT to a BGR uint8 frame cleanly with trilinear interpolation."""
    if strength <= 0.0:
        return frame_bgr

    if not lut.is_3d:
        # 1D LUT applied via ultra-fast OpenCV channel LUT mapped to uint8
        n = lut.size - 1
        x = np.linspace(0, n, 256, dtype=np.float32)
        lut_r = np.interp(x, np.arange(lut.size), lut.table[:, 0] * 255.0)
        lut_g = np.interp(x, np.arange(lut.size), lut.table[:, 1] * 255.0)
        lut_b = np.interp(x, np.arange(lut.size), lut.table[:, 2] * 255.0)
        table_bgr = np.stack([lut_b, lut_g, lut_r], axis=-1).clip(0, 255).astype(np.uint8)
        mapped = np.empty_like(frame_bgr)
        for ch in range(3):
            mapped[:, :, ch] = cv2.LUT(frame_bgr[:, :, ch], table_bgr[:, ch])
        if strength < 0.999:
            return cv2.addWeighted(mapped, strength, frame_bgr, 1.0 - strength, 0.0)
        return mapped

    # Fast single-pass parallel Rust path (zero intermediate float32 full-frame allocations)
    from clipflow.core.native import get_native

    native = get_native()
    if native is not None and frame_bgr.ndim == 3 and frame_bgr.shape[2] == 3 and frame_bgr.dtype == np.uint8:
        h, w = frame_bgr.shape[:2]
        src = np.ascontiguousarray(frame_bgr)
        table = np.ascontiguousarray(lut.table, dtype=np.float32)
        dmin = [float(lut.domain_min[0]), float(lut.domain_min[1]), float(lut.domain_min[2])]
        dmax = [float(lut.domain_max[0]), float(lut.domain_max[1]), float(lut.domain_max[2])]
        out_bytes = native.apply_cube_lut_3d_bgr(
            src.tobytes(), w, h, table.tobytes(), int(lut.size), dmin, dmax, float(strength),
        )
        return np.frombuffer(out_bytes, dtype=np.uint8).reshape((h, w, 3)).copy()

    # 3D LUT trilinear interpolation in normalized float32
    scale_max = lut.size - 1
    b = frame_bgr[:, :, 0].astype(np.float32) / 255.0
    g = frame_bgr[:, :, 1].astype(np.float32) / 255.0
    r = frame_bgr[:, :, 2].astype(np.float32) / 255.0

    r = np.clip((r - lut.domain_min[0]) / max(1e-5, lut.domain_max[0] - lut.domain_min[0]), 0.0, 1.0) * scale_max
    g = np.clip((g - lut.domain_min[1]) / max(1e-5, lut.domain_max[1] - lut.domain_min[1]), 0.0, 1.0) * scale_max
    b = np.clip((b - lut.domain_min[2]) / max(1e-5, lut.domain_max[2] - lut.domain_min[2]), 0.0, 1.0) * scale_max

    r0 = np.floor(r).astype(np.int32)
    g0 = np.floor(g).astype(np.int32)
    b0 = np.floor(b).astype(np.int32)
    r1 = np.minimum(r0 + 1, scale_max)
    g1 = np.minimum(g0 + 1, scale_max)
    b1 = np.minimum(b0 + 1, scale_max)

    fr = (r - r0)[..., None]
    fg = (g - g0)[..., None]
    fb = (b - b0)[..., None]

    t = lut.table
    c000 = t[r0, g0, b0]
    c100 = t[r1, g0, b0]
    c010 = t[r0, g1, b0]
    c110 = t[r1, g1, b0]
    c001 = t[r0, g0, b1]
    c101 = t[r1, g0, b1]
    c011 = t[r0, g1, b1]
    c111 = t[r1, g1, b1]

    c00 = c000 * (1.0 - fr) + c100 * fr
    c10 = c010 * (1.0 - fr) + c110 * fr
    c01 = c001 * (1.0 - fr) + c101 * fr
    c11 = c011 * (1.0 - fr) + c111 * fr

    c0 = c00 * (1.0 - fg) + c10 * fg
    c1 = c01 * (1.0 - fg) + c11 * fg
    rgb_out = (c0 * (1.0 - fb) + c1 * fb) * 255.0

    bgr_out = np.clip(rgb_out[:, :, ::-1], 0.0, 255.0).astype(np.uint8)
    if strength < 0.999:
        return cv2.addWeighted(bgr_out, strength, frame_bgr, 1.0 - strength, 0.0)
    return bgr_out


def _build_builtin_grade_tables(preset: str) -> tuple[np.ndarray, np.ndarray | None, float] | None:
    """Build fast 256-entry channel curve LUT + optional shadow-split tint and saturation scale."""
    if preset in {"", "none"} or preset not in VALID_COLOR_GRADES:
        return None

    x = np.arange(256, dtype=np.float32) / 255.0
    # Soft cinema S-curve helper
    s_curve = 0.5 + 0.5 * np.tanh((x - 0.5) * 2.4) / math.tanh(1.2)

    if preset == "kodak_warm":
        # Rich filmic contrast, warm golden mids/highs, subtly cool deep shadows
        r = 0.015 + 0.97 * np.clip(s_curve * 1.035 + 0.012 * (1.0 - x), 0.0, 1.0)
        g = 0.012 + 0.97 * np.clip(s_curve * 1.005, 0.0, 1.0)
        b = 0.025 + 0.93 * np.clip(s_curve * 0.945 + 0.028 * (1.0 - x) ** 2, 0.0, 1.0)
        sat = 1.06
    elif preset == "teal_orange":
        # Cool cyan shadows, warm golden-peach highlights
        shadow_w = (1.0 - x) ** 1.7
        high_w = x ** 1.3
        r = s_curve - 0.045 * shadow_w + 0.045 * high_w
        g = s_curve + 0.01 * shadow_w + 0.01 * high_w
        b = s_curve + 0.06 * shadow_w - 0.045 * high_w
        sat = 1.10
    elif preset == "moody_doc":
        # Matte lifted blacks, controlled highlights, subdued cool-slate midtones
        base = 0.03 + 0.93 * s_curve
        r = base - 0.015 * (1.0 - x)
        g = base + 0.004
        b = base + 0.022 * (1.0 - x)
        sat = 0.84
    elif preset == "clean_commercial":
        # Crisp bright midtones, neutral highlights
        lift = 0.01 + 0.99 * (0.65 * x + 0.35 * s_curve)
        r = lift + 0.008 * x
        g = lift
        b = lift - 0.006 * x
        sat = 1.05
    elif preset == "bw_noir":
        # High-contrast silver halide monochrome with mild selenium shadow warmth
        r = np.clip(0.01 + 0.98 * s_curve + 0.012 * (1.0 - x), 0.0, 1.0)
        g = np.clip(0.008 + 0.98 * s_curve, 0.0, 1.0)
        b = np.clip(0.005 + 0.97 * s_curve - 0.01 * (1.0 - x), 0.0, 1.0)
        sat = 0.0
    elif preset == "vintage_70s":
        # Faded milk blacks, warm amber cast, muted magenta-green balance
        base = 0.055 + 0.88 * (0.55 * x + 0.45 * s_curve)
        r = base + 0.042 * (x ** 0.8)
        g = base + 0.020 * x
        b = base - 0.045 * (x ** 0.9) + 0.025 * (1.0 - x) ** 2
        sat = 0.86
    else:
        return None

    # cv2.LUT expects shape (256, 1, 3) in BGR order
    lut_bgr = np.stack(
        [
            np.clip(b * 255.0, 0, 255).astype(np.uint8),
            np.clip(g * 255.0, 0, 255).astype(np.uint8),
            np.clip(r * 255.0, 0, 255).astype(np.uint8),
        ],
        axis=-1,
    ).reshape((256, 1, 3))
    return lut_bgr, None, sat


class EffectsProcessor:
    """Fast procedural film effects + color LUT processor for 1080x1920 or 540x960 frames."""

    def __init__(
        self,
        width: int,
        height: int,
        fps: float,
        duration_sec: float,
        config: EffectsConfig,
        *,
        beat_times: list[float] | None = None,
        seed: int = 42,
    ) -> None:
        self.width = max(64, int(width))
        self.height = max(64, int(height))
        self.fps = max(1.0, float(fps))
        self.duration_sec = max(0.1, float(duration_sec))
        self.config = config
        self.rng = np.random.default_rng(seed)

        # Beat times control meaningful film burn transitions & subtle optical pulses.
        cleaned_beats = sorted({max(0.0, min(self.duration_sec, float(t))) for t in (beat_times or [])})
        # Ensure sparse beat placement (minimum 2.8s between film burns so they feel intentional)
        sparse_beats: list[float] = []
        for t in cleaned_beats:
            if not sparse_beats or (t - sparse_beats[-1]) >= 2.8:
                sparse_beats.append(t)
        self.beat_times = sparse_beats

        # Quarter-res size for fast halation, bloom, vignette, and light leak math
        self.qw = max(32, self.width // 4)
        self.qh = max(32, self.height // 4)

        self._cube_lut: ParsedCubeLut | None = None
        if config.color_lut_path and not config.preserve_original_edit:
            try:
                self._cube_lut = load_cube_lut(config.color_lut_path)
            except Exception:
                self._cube_lut = None

        self._grade_tables = (
            _build_builtin_grade_tables(config.color_grade_preset)
            if not config.preserve_original_edit
            else None
        )

        # Precompute reusable low-memory optical buffers only when enabled
        self._grain_bank: list[np.ndarray] = []
        if not config.preserve_original_edit and config.film_grain_style != "none" and config.film_grain_intensity > 0.0:
            self._init_grain_bank(config.film_grain_style)

        self._vignette_mask: np.ndarray | None = None
        if not config.preserve_original_edit and config.vignette_intensity > 0.0:
            self._vignette_mask = self._build_vignette_mask(config.vignette_intensity)

        self._light_leak_maps: tuple[np.ndarray, np.ndarray] | None = None
        if not config.preserve_original_edit and config.light_leak_intensity > 0.0:
            self._light_leak_maps = self._build_light_leak_maps()

        self._film_burn_maps: tuple[np.ndarray, np.ndarray] | None = None
        if not config.preserve_original_edit and config.film_burn_intensity > 0.0:
            self._film_burn_maps = self._build_film_burn_maps()

    def _init_grain_bank(self, style: str) -> None:
        """Build 6 tileable monochrome grain overlays (stored as int8/int16 at half res -> ~6 MB)."""
        gw = max(64, self.width // 2)
        gh = max(64, self.height // 2)
        sigma = 24.0 if style == "16mm" else 14.5
        blur_sigma = 0.85 if style == "16mm" else 0.45
        for _ in range(6):
            noise = self.rng.normal(0.0, sigma, size=(gh, gw)).astype(np.float32)
            if blur_sigma > 0.2:
                noise = cv2.GaussianBlur(noise, (0, 0), sigmaX=blur_sigma, sigmaY=blur_sigma)
            noise -= float(np.mean(noise))
            self._grain_bank.append(np.clip(noise, -64.0, 64.0).astype(np.int16))

    def _build_vignette_mask(self, intensity: float) -> np.ndarray:
        y = np.linspace(-1.0, 1.0, self.qh, dtype=np.float32)[:, None]
        x = np.linspace(-1.0, 1.0, self.qw, dtype=np.float32)[None, :]
        dist2 = (x * x) * 0.85 + (y * y) * 1.05
        falloff = np.clip(1.0 - intensity * 0.46 * np.power(dist2, 1.15), 0.35, 1.0)
        return cv2.resize(falloff, (self.width, self.height), interpolation=cv2.INTER_LINEAR)[..., None].astype(np.float32)

    def _build_light_leak_maps(self) -> tuple[np.ndarray, np.ndarray]:
        """Create two analog prism light-leak maps matching organic film edge streaks."""
        y = np.linspace(0.0, 1.0, self.qh, dtype=np.float32)[:, None]
        x = np.linspace(0.0, 1.0, self.qw, dtype=np.float32)[None, :]

        # Map A: warm vertical tangerine + soft amber + cyan ribbon
        band_orange = np.exp(-((x - 0.16) / 0.12) ** 2) * (0.72 + 0.28 * np.sin(y * math.pi))
        band_cyan = np.exp(-((x - 0.72) / 0.10) ** 2) * 0.42
        band_white = np.exp(-((x - 0.94) / 0.08) ** 2) * 0.65
        leak_a = np.zeros((self.qh, self.qw, 3), dtype=np.float32)
        # BGR channels
        leak_a[:, :, 0] = band_cyan * 0.88 + band_white * 0.95
        leak_a[:, :, 1] = band_orange * 0.36 + band_cyan * 0.68 + band_white * 0.92
        leak_a[:, :, 2] = band_orange * 1.0 + band_white * 0.98

        # Map B: diagonal top-right amber bleed + left crimson haze
        diag = 0.6 * x + 0.4 * (1.0 - y)
        streak_warm = np.exp(-((diag - 0.86) / 0.16) ** 2)
        streak_red = np.exp(-((x - 0.04) / 0.09) ** 2) * 0.7
        leak_b = np.zeros((self.qh, self.qw, 3), dtype=np.float32)
        leak_b[:, :, 0] = streak_warm * 0.14 + streak_red * 0.05
        leak_b[:, :, 1] = streak_warm * 0.48 + streak_red * 0.16
        leak_b[:, :, 2] = streak_warm * 1.0 + streak_red * 0.92

        leak_a = cv2.GaussianBlur(leak_a, (0, 0), sigmaX=max(4.0, self.qw * 0.05))
        leak_b = cv2.GaussianBlur(leak_b, (0, 0), sigmaX=max(4.0, self.qw * 0.06))
        return leak_a, leak_b

    def _build_film_burn_maps(self) -> tuple[np.ndarray, np.ndarray]:
        """Create two asymmetric celluloid burn plates (right edge ember + sweeping core flash)."""
        y = np.linspace(-1.0, 1.0, self.qh, dtype=np.float32)[:, None]
        x = np.linspace(-1.0, 1.0, self.qw, dtype=np.float32)[None, :]

        fibers = self.rng.uniform(0.75, 1.22, size=(self.qh, self.qw)).astype(np.float32)
        fibers = cv2.GaussianBlur(fibers, (0, 0), sigmaX=2.4)
        sprocket = 0.85 + 0.15 * np.sin(y * 14.0 + 0.6)

        # Phase A: Deep burgundy-crimson edge bleed + warm amber side corona
        r_lobe = np.exp(-(((x - 0.92) / 0.44) ** 2 + ((y + 0.18) / 0.68) ** 2))
        l_lobe = np.exp(-(((x + 0.95) / 0.34) ** 2 + ((y - 0.22) / 0.58) ** 2)) * 0.78
        burn_a = np.zeros((self.qh, self.qw, 3), dtype=np.float32)
        e_a = (r_lobe + l_lobe) * fibers * sprocket
        burn_a[:, :, 0] = np.clip(e_a * 0.05, 0.0, 1.0)
        burn_a[:, :, 1] = np.clip(e_a * 0.28, 0.0, 1.0)
        burn_a[:, :, 2] = np.clip(e_a * 1.10, 0.0, 1.0)

        # Phase B: Travelling white-hot / golden halide sweep across frame diagonal
        core = np.exp(-(((x - 0.35) / 0.48) ** 2 + ((y - 0.10) / 0.52) ** 2))
        edge_streak = np.exp(-(((x + 0.78) / 0.28) ** 2 + ((y + 0.35) / 0.75) ** 2)) * 0.90
        burn_b = np.zeros((self.qh, self.qw, 3), dtype=np.float32)
        burn_b[:, :, 0] = np.clip(core * 0.58 + edge_streak * 0.08, 0.0, 1.0)
        burn_b[:, :, 1] = np.clip(core * 0.86 + edge_streak * 0.42, 0.0, 1.0)
        burn_b[:, :, 2] = np.clip(core * 1.00 + edge_streak * 1.15, 0.0, 1.0)

        s_x = max(5.5, self.qw * 0.065)
        return (
            cv2.GaussianBlur(burn_a, (0, 0), sigmaX=s_x),
            cv2.GaussianBlur(burn_b, (0, 0), sigmaX=s_x),
        )

    def _burn_envelope_at(self, t_out: float, *, force_preview: bool = False) -> tuple[float, float]:
        if self.config.film_burn_intensity <= 0.0:
            return 0.0, 0.5
        if force_preview:
            return 0.85 * self.config.film_burn_intensity, 0.65
        peak = 0.0
        best_phase = 0.5
        for bt in self.beat_times:
            dist = abs(t_out - bt)
            if dist <= 0.42:
                env = (0.5 * (1.0 + math.cos(math.pi * dist / 0.42))) ** 1.3
                if env > peak:
                    peak = env
                    best_phase = max(0.0, min(1.0, (t_out - (bt - 0.42)) / 0.84))
        return peak * self.config.film_burn_intensity, best_phase

    def apply_to_frame(
        self,
        frame_bgr: np.ndarray,
        frame_idx: int,
        t_out: float,
        *,
        is_transition_burst: bool = False,
        force_burn_preview: bool = False,
    ) -> np.ndarray:
        """Apply enabled color grading and optical film effects to a single BGR frame."""
        cfg = self.config
        if not cfg.has_any_effect():
            return frame_bgr

        out = frame_bgr

        # 1. Subtle 16mm gate weave (before lens/grain effects)
        if cfg.gate_weave_intensity > 0.0:
            amp = 1.65 * cfg.gate_weave_intensity
            dx = amp * math.sin(t_out * 5.7 + 0.4) + 0.4 * amp * math.sin(t_out * 13.1)
            dy = amp * math.cos(t_out * 4.3 + 1.1)
            mat = np.array([[1.0, 0.0, dx], [0.0, 1.0, dy]], dtype=np.float32)
            out = cv2.warpAffine(
                out,
                mat,
                (self.width, self.height),
                flags=cv2.INTER_LINEAR,
                borderMode=cv2.BORDER_REFLECT_101,
            )

        # 2. Directional optical motion blur only during onset / punch-in bursts
        if cfg.motion_blur_intensity > 0.0 and (is_transition_burst or t_out < 0.24):
            ksize = 3 + 2 * int(round(cfg.motion_blur_intensity * 3.0))
            kernel = np.zeros((ksize, ksize), dtype=np.float32)
            kernel[ksize // 2, :] = 1.0 / ksize
            blurred = cv2.filter2D(out, -1, kernel, borderType=cv2.BORDER_REPLICATE)
            mix = 0.45 * cfg.motion_blur_intensity
            out = cv2.addWeighted(blurred, mix, out, 1.0 - mix, 0.0)

        # 3. Color grading preset + optional .cube LUT
        if self._grade_tables is not None:
            lut_bgr, _, sat = self._grade_tables
            if sat <= 0.001:
                gray = cv2.cvtColor(out, cv2.COLOR_BGR2GRAY)
                out = cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)
            elif abs(sat - 1.0) > 0.02:
                hsv = cv2.cvtColor(out, cv2.COLOR_BGR2HSV).astype(np.float32)
                hsv[:, :, 1] = np.clip(hsv[:, :, 1] * sat, 0.0, 255.0)
                out = cv2.cvtColor(hsv.astype(np.uint8), cv2.COLOR_HSV2BGR)
            out = cv2.LUT(out, lut_bgr)

        if self._cube_lut is not None:
            out = apply_cube_lut_bgr(out, self._cube_lut, strength=1.0)

        # 4. Subtle chromatic aberration (horizontal R/B channel micro-offset near edges)
        if cfg.chromatic_aberration_intensity > 0.0:
            shift = max(1, int(round(1.0 + cfg.chromatic_aberration_intensity * 2.0)))
            ca = out.copy()
            ca[:, shift:, 2] = out[:, :-shift, 2]
            ca[:, :-shift, 0] = out[:, shift:, 0]
            blend = 0.35 + 0.55 * cfg.chromatic_aberration_intensity
            out = cv2.addWeighted(ca, blend, out, 1.0 - blend, 0.0)

        # 5. Quarter-res halation & bloom combined cleanly on shared downsampled buffer
        if cfg.halation_intensity > 0.0 or cfg.bloom_intensity > 0.0:
            small = cv2.resize(out, (self.qw, self.qh), interpolation=cv2.INTER_AREA).astype(np.float32) / 255.0
            luma = small[:, :, 0] * 0.114 + small[:, :, 1] * 0.587 + small[:, :, 2] * 0.299
            glow_q = np.zeros_like(small)

            if cfg.halation_intensity > 0.0:
                hi_mask = np.clip((luma - 0.68) / 0.32, 0.0, 1.0)
                halo = cv2.GaussianBlur(hi_mask, (0, 0), sigmaX=max(4.5, self.qw * 0.048))
                # True red-orange optical halation backing bounce
                h_str = 0.72 * cfg.halation_intensity
                glow_q[:, :, 0] += halo * 0.06 * h_str
                glow_q[:, :, 1] += halo * 0.28 * h_str
                glow_q[:, :, 2] += halo * 1.00 * h_str

            if cfg.bloom_intensity > 0.0:
                hi_rgb = np.clip((small - 0.62) / 0.38, 0.0, 1.0)
                bloom = cv2.GaussianBlur(hi_rgb, (0, 0), sigmaX=max(5.0, self.qw * 0.055))
                glow_q += bloom * (0.58 * cfg.bloom_intensity)

            glow_full = cv2.resize(glow_q, (self.width, self.height), interpolation=cv2.INTER_LINEAR)
            base_f = out.astype(np.float32) / 255.0
            # Screen blend prevents harsh blowout on skin tones
            screened = 1.0 - (1.0 - base_f) * (1.0 - np.clip(glow_full, 0.0, 0.92))
            out = np.clip(screened * 255.0, 0.0, 255.0).astype(np.uint8)

        # 6. Analog light leaks & meaningful-beat film burns (screen blended)
        overlay_q: np.ndarray | None = None
        if self._light_leak_maps is not None and cfg.light_leak_intensity > 0.0:
            leak_a, leak_b = self._light_leak_maps
            phase = 0.5 + 0.5 * math.sin(t_out * 1.15)
            leak_mix = (leak_a * phase + leak_b * (1.0 - phase)) * (0.48 * cfg.light_leak_intensity)
            overlay_q = leak_mix

        burn_env, burn_phase = self._burn_envelope_at(t_out, force_preview=force_burn_preview)
        if self._film_burn_maps is not None and burn_env > 0.02:
            burn_a, burn_b = self._film_burn_maps
            pulse_mix = math.sin(burn_phase * math.pi)
            burn_dyn = (burn_a * (1.0 - 0.75 * pulse_mix) + burn_b * (0.85 * pulse_mix)) * (0.92 * burn_env)
            # Flip horizontally on alternating burns for organic celluloid variety
            if int(round(t_out / 3.0)) % 2 == 1:
                burn_dyn = burn_dyn[:, ::-1, :]
            overlay_q = burn_dyn if overlay_q is None else (overlay_q + burn_dyn)

        if overlay_q is not None:
            over_full = cv2.resize(np.clip(overlay_q, 0.0, 0.95), (self.width, self.height), interpolation=cv2.INTER_LINEAR)
            base_f = out.astype(np.float32) / 255.0
            blended = 1.0 - (1.0 - base_f) * (1.0 - over_full)
            out = np.clip(blended * 255.0, 0.0, 255.0).astype(np.uint8)

        # 7-8. Vignette + luminance film grain (fused single-pass Rust path when gain is neutral)
        gain = 1.0
        if cfg.exposure_ramp_intensity > 0.0:
            # Gentle opening optical exposure lift settling over first 0.5s
            if t_out < 0.55:
                gain *= 1.0 + 0.22 * cfg.exposure_ramp_intensity * (1.0 - t_out / 0.55)
        if cfg.fade_transition_sec > 0.0:
            fsec = cfg.fade_transition_sec
            in_sec = min(0.16, fsec)
            if t_out < in_sec:
                gain *= 0.68 + 0.32 * (t_out / max(0.01, in_sec))
            elif self.duration_sec - t_out < fsec:
                gain *= max(0.08, (self.duration_sec - t_out) / fsec)

        if (
            abs(gain - 1.0) <= 1e-3
            and (self._vignette_mask is not None or (self._grain_bank and cfg.film_grain_intensity > 0.0))
        ):
            from clipflow.core.native import get_native

            native = get_native()
            if native is not None and out.ndim == 3 and out.shape[2] == 3 and out.dtype == np.uint8:
                src = np.ascontiguousarray(out)
                vig = float(cfg.vignette_intensity) if self._vignette_mask is not None else 0.0
                grain_sigma = float(cfg.film_grain_intensity) * 7.5 if self._grain_bank else 0.0
                out_bytes = native.apply_fused_frame_fx_bgr(
                    src.tobytes(),
                    self.width,
                    self.height,
                    None,
                    0,
                    [0.0, 0.0, 0.0],
                    [1.0, 1.0, 1.0],
                    0.0,
                    vig,
                    grain_sigma,
                    int(frame_idx),
                )
                return np.frombuffer(out_bytes, dtype=np.uint8).reshape((self.height, self.width, 3)).copy()

        if self._vignette_mask is not None or abs(gain - 1.0) > 1e-3:
            out_f = out.astype(np.float32) * gain
            if self._vignette_mask is not None:
                out_f *= self._vignette_mask
            out = np.clip(out_f, 0.0, 255.0).astype(np.uint8)

        # Organic luminance film grain fallback (applied last across exposure & glows)
        if self._grain_bank and cfg.film_grain_intensity > 0.0:
            tile_q = self._grain_bank[frame_idx % len(self._grain_bank)]
            tile_f = cv2.resize(
                tile_q.astype(np.float32) * cfg.film_grain_intensity,
                (self.width, self.height),
                interpolation=cv2.INTER_LINEAR,
            )
            grain_i16 = np.round(tile_f).astype(np.int16)[..., None]
            out = np.clip(out.astype(np.int16) + grain_i16, 0, 255).astype(np.uint8)

        return out


def build_default_effects_for_style(style_key: str) -> EffectsConfig:
    """Return balanced, restrained default visual effects matching each signature look."""
    key = style_key.lower().strip()
    if key == "vintage_film":
        return EffectsConfig(
            film_grain_style="16mm",
            film_grain_intensity=0.38,
            halation_intensity=0.28,
            bloom_intensity=0.14,
            light_leak_intensity=0.16,
            film_burn_intensity=0.45,
            vignette_intensity=0.30,
            gate_weave_intensity=0.14,
            fade_transition_sec=0.25,
            color_grade_preset="vintage_70s",
        )
    if key == "cinematic_editorial":
        return EffectsConfig(
            film_grain_style="35mm",
            film_grain_intensity=0.20,
            halation_intensity=0.16,
            bloom_intensity=0.12,
            film_burn_intensity=0.35,
            vignette_intensity=0.22,
            fade_transition_sec=0.22,
            color_grade_preset="kodak_warm",
        )
    if key == "luxury_editorial":
        return EffectsConfig(
            film_grain_style="35mm",
            film_grain_intensity=0.14,
            bloom_intensity=0.10,
            vignette_intensity=0.18,
            fade_transition_sec=0.20,
            color_grade_preset="clean_commercial",
        )
    if key == "emotional_storytelling":
        return EffectsConfig(
            film_grain_style="35mm",
            film_grain_intensity=0.22,
            halation_intensity=0.18,
            bloom_intensity=0.16,
            film_burn_intensity=0.42,
            vignette_intensity=0.26,
            fade_transition_sec=0.30,
            color_grade_preset="kodak_warm",
        )
    if key == "documentary":
        return EffectsConfig(
            film_grain_style="35mm",
            film_grain_intensity=0.12,
            vignette_intensity=0.14,
            fade_transition_sec=0.18,
            color_grade_preset="moody_doc",
        )
    if key in {"streamer_reaction", "kinetic_typography"}:
        return EffectsConfig(
            vignette_intensity=0.10,
            motion_blur_intensity=0.35,
            exposure_ramp_intensity=0.20,
            color_grade_preset="clean_commercial",
        )
    if key == "gaming":
        return EffectsConfig(
            motion_blur_intensity=0.18,
            color_grade_preset="none",
        )
    # modern_podcast, minimalist, legacy aliases: clean & restraint-first
    return EffectsConfig(
        vignette_intensity=0.10 if key == "modern_podcast" else 0.0,
        color_grade_preset="clean_commercial" if key == "modern_podcast" else "none",
    )
