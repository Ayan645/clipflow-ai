"""Native Apple Silicon Vision neural person segmentation & physical light-wrap compositing.

Runs zero-dependency local `VNGeneratePersonSegmentationRequest` via a lazily compiled
Swift CLI cached under ClipFlow's cache directory on macOS, falling back cleanly (`None`)
on non-macOS hosts or low-coverage profile frames (`mean <= min_coverage`).
"""

from __future__ import annotations

import logging
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

import cv2
import numpy as np

logger = logging.getLogger(__name__)

_ROTO_SWIFT = r"""
import Foundation
import Vision
import CoreImage
import AppKit

let args = CommandLine.arguments
guard args.count >= 3 else {
    fputs("Usage: clipflow_roto <in_dir> <out_dir> [accurate|balanced]\n", stderr)
    exit(1)
}
let inDir = URL(fileURLWithPath: args[1])
let outDir = URL(fileURLWithPath: args[2])
let qMode = args.count >= 4 ? args[3] : "balanced"
try? FileManager.default.createDirectory(at: outDir, withIntermediateDirectories: true)

let req = VNGeneratePersonSegmentationRequest()
req.qualityLevel = (qMode == "accurate") ? .accurate : .balanced
req.outputPixelFormat = kCVPixelFormatType_OneComponent8

let files = try FileManager.default.contentsOfDirectory(at: inDir, includingPropertiesForKeys: nil)
    .filter { ["jpg", "jpeg", "png"].contains($0.pathExtension.lowercased()) }
    .sorted { $0.lastPathComponent < $1.lastPathComponent }

let ctx = CIContext()
for url in files {
    guard let ci = CIImage(contentsOf: url) else { continue }
    let handler = VNImageRequestHandler(ciImage: ci, options: [:])
    try handler.perform([req])
    guard let obs = req.results?.first as? VNPixelBufferObservation else { continue }
    let maskCI = CIImage(cvPixelBuffer: obs.pixelBuffer)
    let sx = ci.extent.width / maskCI.extent.width
    let sy = ci.extent.height / maskCI.extent.height
    let scaled = maskCI.transformed(by: CGAffineTransform(scaleX: sx, y: sy))
    let outName = url.deletingPathExtension().lastPathComponent + ".png"
    let outURL = outDir.appendingPathComponent(outName)
    if let cg = ctx.createCGImage(scaled, from: ci.extent),
       let dest = CGImageDestinationCreateWithURL(outURL as CFURL, "public.png" as CFString, 1, nil) {
        CGImageDestinationAddImage(dest, cg, nil)
        CGImageDestinationFinalize(dest)
    }
}
"""


def ensure_roto_binary(cache_dir: Path) -> Path | None:
    """Return path to cached Apple Silicon person-segmentation binary, or None if unavailable."""
    if sys.platform != "darwin":
        return None
    swiftc = shutil.which("swiftc")
    if not swiftc:
        return None
    bin_dir = cache_dir / "roto_bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    swift_src = bin_dir / "clipflow_roto.swift"
    bin_path = bin_dir / "clipflow_roto"
    if bin_path.exists() and bin_path.stat().st_size > 0:
        return bin_path
    swift_src.write_text(_ROTO_SWIFT, encoding="utf-8")
    try:
        subprocess.run(
            [
                swiftc,
                "-O",
                str(swift_src),
                "-o",
                str(bin_path),
                "-framework",
                "Vision",
                "-framework",
                "CoreImage",
                "-framework",
                "AppKit",
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            check=True,
            timeout=60,
        )
        return bin_path
    except Exception as exc:  # pragma: no cover - environment specific
        logger.warning("Failed to compile macOS Vision roto helper: %s", exc)
        return None


def extract_person_mattes(
    frames_bgr: list[np.ndarray],
    cache_dir: Path,
    *,
    quality: str = "balanced",
    min_coverage: float = 0.08,
) -> list[np.ndarray | None]:
    """Batch-extract uint8 grayscale [0..255] person mattes, returning None per failed/sparse frame."""
    if not frames_bgr:
        return []
    bin_path = ensure_roto_binary(cache_dir)
    if bin_path is None:
        return [None for _ in frames_bgr]

    with tempfile.TemporaryDirectory(prefix="clipflow_roto_") as tmp:
        tmp_path = Path(tmp)
        in_dir = tmp_path / "in"
        out_dir = tmp_path / "out"
        in_dir.mkdir()
        for idx, frm in enumerate(frames_bgr):
            cv2.imwrite(str(in_dir / f"f_{idx:05d}.png"), frm)
        try:
            subprocess.run(
                [str(bin_path), str(in_dir), str(out_dir), "accurate" if quality == "accurate" else "balanced"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                check=True,
                timeout=max(20, len(frames_bgr) * 2),
            )
        except Exception as exc:  # pragma: no cover - environment specific
            logger.warning("Vision segmentation batch failed: %s", exc)
            return [None for _ in frames_bgr]

        mattes: list[np.ndarray | None] = []
        for idx, frm in enumerate(frames_bgr):
            p = out_dir / f"f_{idx:05d}.png"
            m = cv2.imread(str(p), cv2.IMREAD_GRAYSCALE) if p.exists() else None
            if m is None or m.shape[:2] != frm.shape[:2]:
                mattes.append(None)
                continue
            if float(np.mean(m)) / 255.0 <= min_coverage:
                mattes.append(None)
                continue
            mattes.append(cv2.GaussianBlur(m, (5, 5), 1.0))
        return mattes


def apply_physical_light_wrap(
    bg_bgr: np.ndarray,
    fg_bgr: np.ndarray,
    alpha_01: np.ndarray,
    *,
    light_wrap: float = 0.25,
    contour_px: int = 0,
    contour_color_bgr: tuple[int, int, int] = (240, 240, 245),
) -> np.ndarray:
    """Composite `fg_bgr` onto `bg_bgr` with inner-edge background light wrap and optional BGR contour."""
    a = np.clip(alpha_01.astype(np.float32), 0.0, 1.0)
    comp = bg_bgr.astype(np.float32)

    if contour_px > 0:
        ksz = contour_px * 2 + 1
        k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (ksz, ksz))
        dil = cv2.dilate((a > 0.45).astype(np.uint8), k).astype(np.float32)
        dil = cv2.GaussianBlur(dil, (3, 3), 0.7)
        ring = np.clip(dil - a, 0.0, 1.0)[:, :, None]
        col_bgr = np.array(contour_color_bgr, dtype=np.float32)[None, None, :]
        comp = comp * (1.0 - ring) + col_bgr * ring

    fg_f = fg_bgr.astype(np.float32)
    if light_wrap > 0.01:
        blurred_bg = cv2.GaussianBlur(comp, (25, 25), 8.0)
        inner_edge = np.clip(a - cv2.erode(a, np.ones((9, 9), np.uint8)), 0.0, 1.0)[:, :, None]
        w = min(1.0, float(light_wrap))
        fg_f = np.clip(fg_f * (1.0 - inner_edge * w) + blurred_bg * (inner_edge * w), 0.0, 255.0)

    a3 = a[:, :, None]
    return np.clip(fg_f * a3 + comp * (1.0 - a3), 0.0, 255.0).astype(np.uint8)
