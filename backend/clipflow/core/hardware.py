from __future__ import annotations

from dataclasses import dataclass, asdict
from functools import lru_cache
import os
import platform
import shutil
import subprocess
from typing import Literal

from clipflow.core.browser_graphics import render_environment


HardwareProfileName = Literal["apple_silicon", "nvidia", "cpu"]


@dataclass(frozen=True)
class HardwareCapabilities:
    os_name: str
    arch: str
    cpu_count: int
    total_ram_gb: float
    ffmpeg_path: str | None
    ffprobe_path: str | None
    has_videotoolbox: bool
    has_nvenc: bool
    has_libx264: bool
    has_libass: bool
    has_drawtext: bool
    has_mlx_whisper: bool
    has_faster_whisper: bool
    has_mediapipe: bool
    has_scenedetect: bool
    nvidia_gpu_name: str | None
    active_profile: HardwareProfileName
    video_encoder: str
    verified_encoders: list[str]
    encoder_probe_errors: dict[str, str]
    whisper_backend: str
    recommended_max_concurrent_jobs: int
    cv_analysis_width: int
    cv_sample_fps: float

    def to_dict(self) -> dict:
        return asdict(self)


def _detect_total_ram_gb() -> float:
    sys_name = platform.system()
    try:
        if sys_name == "Darwin":
            out = subprocess.check_output(["sysctl", "-n", "hw.memsize"], text=True, timeout=2).strip()
            return round(int(out) / (1024 ** 3), 2)
        if sys_name == "Linux" and os.path.exists("/proc/meminfo"):
            with open("/proc/meminfo", "r", encoding="utf-8") as fh:
                for line in fh:
                    if line.startswith("MemTotal:"):
                        kb = int(line.split()[1])
                        return round(kb / (1024 ** 2), 2)
        if sys_name == "Windows":
            import ctypes
            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("sullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]
            stat = MEMORYSTATUSEX()
            stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat))
            return round(stat.ullTotalPhys / (1024 ** 3), 2)
    except Exception:
        pass
    return 8.0


def build_ffmpeg_encoder_args(encoder: str, *, quality_preset: str = "final") -> list[str]:
    """Return tuned H.264 hardware/software encoding flags with explicit SDR BT.709 color tags."""
    color_tags = [
        "-colorspace", "bt709",
        "-color_trc", "bt709",
        "-color_primaries", "bt709",
        "-color_range", "tv",
        "-pix_fmt", "yuv420p",
    ]
    is_draft = quality_preset == "draft"
    if encoder == "h264_videotoolbox":
        return [
            "-c:v", "h264_videotoolbox",
            "-b:v", "2200k" if is_draft else "5500k",
            "-maxrate", "3200k" if is_draft else "8000k",
            "-bufsize", "5000k" if is_draft else "11000k",
            "-profile:v", "high",
            "-allow_sw", "1",
            *color_tags,
        ]
    if encoder == "h264_nvenc":
        return [
            "-c:v", "h264_nvenc",
            "-preset", "p1" if is_draft else "p4",
            "-rc", "vbr",
            "-cq", "26" if is_draft else "21",
            "-b:v", "2200k" if is_draft else "5500k",
            "-maxrate", "3200k" if is_draft else "8000k",
            "-profile:v", "high",
            *color_tags,
        ]
    return [
        "-c:v", "libx264",
        "-preset", "ultrafast" if is_draft else "medium",
        "-crf", "26" if is_draft else "21",
        "-profile:v", "high",
        *color_tags,
    ]


def _probe_encoder_usable(ffmpeg_path: str, encoder: str) -> tuple[bool, str | None]:
    """Actually invoke FFmpeg to verify an encoder initializes and encodes frames."""
    cmd = [
        ffmpeg_path,
        "-v", "error",
        "-f", "lavfi",
        "-i", "color=c=black:s=256x256:d=0.1:r=24",
        "-frames:v", "2",
        *build_ffmpeg_encoder_args(encoder),
        "-f", "null",
        "-",
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=8, env=render_environment())
        if proc.returncode == 0:
            return True, None
        err = (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip().splitlines()[-1:]
        return False, (err[0] if err else f"exit {proc.returncode}")
    except Exception as exc:
        return False, str(exc)


def _probe_ffmpeg(ffmpeg_path: str | None) -> tuple[bool, bool, bool, bool, bool, list[str], dict[str, str]]:
    if not ffmpeg_path:
        return False, False, False, False, False, [], {}
    listed_vt = listed_nvenc = listed_x264 = has_ass = has_drawtext = False
    try:
        enc_out = subprocess.check_output(
            [ffmpeg_path, "-hide_banner", "-encoders"],
            text=True,
            stderr=subprocess.STDOUT,
            timeout=5, env=render_environment(),
        )
        listed_vt = "h264_videotoolbox" in enc_out
        listed_nvenc = "h264_nvenc" in enc_out
        listed_x264 = "libx264" in enc_out
    except Exception:
        pass
    try:
        flt_out = subprocess.check_output(
            [ffmpeg_path, "-hide_banner", "-filters"],
            text=True,
            stderr=subprocess.STDOUT,
            timeout=5, env=render_environment(),
        )
        has_ass = (" subtitles " in flt_out) or (" ass " in flt_out)
        has_drawtext = " drawtext " in flt_out
    except Exception:
        pass

    verified: list[str] = []
    errors: dict[str, str] = {}
    for enc, listed in (
        ("h264_videotoolbox", listed_vt),
        ("h264_nvenc", listed_nvenc),
        ("libx264", listed_x264),
    ):
        if not listed:
            continue
        ok, err = _probe_encoder_usable(ffmpeg_path, enc)
        if ok:
            verified.append(enc)
        elif err:
            errors[enc] = err

    has_vt = "h264_videotoolbox" in verified
    has_nvenc = "h264_nvenc" in verified
    has_x264 = "libx264" in verified
    return has_vt, has_nvenc, has_x264, has_ass, has_drawtext, verified, errors


def _probe_nvidia_gpu() -> str | None:
    nvidia_smi = shutil.which("nvidia-smi")
    if not nvidia_smi:
        return None
    try:
        out = subprocess.check_output(
            [nvidia_smi, "--query-gpu=name", "--format=csv,noheader"],
            text=True,
            timeout=3,
        ).strip()
        return out.splitlines()[0].strip() if out else None
    except Exception:
        return None


def _module_available(module_name: str) -> bool:
    try:
        __import__(module_name)
        return True
    except Exception:
        return False


@lru_cache(maxsize=4)
def detect_hardware(preferred_profile: str = "auto") -> HardwareCapabilities:
    os_name = platform.system()
    arch = platform.machine().lower()
    cpu_count = os.cpu_count() or 4
    total_ram_gb = _detect_total_ram_gb()

    ffmpeg_path = shutil.which("ffmpeg")
    ffprobe_path = shutil.which("ffprobe")
    has_vt, has_nvenc, has_x264, has_ass, has_drawtext, verified_encoders, probe_errors = _probe_ffmpeg(ffmpeg_path)
    nvidia_gpu = _probe_nvidia_gpu()

    has_mlx_whisper = _module_available("mlx_whisper") and os_name == "Darwin" and "arm" in arch
    has_faster_whisper = _module_available("faster_whisper")
    has_mediapipe = _module_available("mediapipe")
    has_scenedetect = _module_available("scenedetect")

    if preferred_profile in ("apple_silicon", "nvidia", "cpu"):
        active_profile: HardwareProfileName = preferred_profile  # type: ignore[assignment]
    elif os_name == "Darwin" and ("arm" in arch or "aarch64" in arch) and has_vt:
        active_profile = "apple_silicon"
    elif (nvidia_gpu is not None or has_nvenc) and os_name in ("Windows", "Linux"):
        active_profile = "nvidia"
    else:
        active_profile = "cpu"

    if active_profile == "apple_silicon" and has_vt:
        video_encoder = "h264_videotoolbox"
    elif active_profile == "nvidia" and has_nvenc:
        video_encoder = "h264_nvenc"
    elif has_x264:
        video_encoder = "libx264"
    elif verified_encoders:
        video_encoder = verified_encoders[0]
    else:
        video_encoder = "libx264"

    if active_profile == "apple_silicon" and has_mlx_whisper:
        whisper_backend = "mlx_whisper"
    elif active_profile == "nvidia" and has_faster_whisper:
        whisper_backend = "faster_whisper_cuda"
    elif has_faster_whisper:
        whisper_backend = "faster_whisper_cpu"
    elif has_mlx_whisper:
        whisper_backend = "mlx_whisper"
    else:
        whisper_backend = "unavailable"

    recommended_max_jobs = 1 if total_ram_gb <= 9.5 else 2
    cv_analysis_width = 480 if total_ram_gb <= 9.5 else 640
    cv_sample_fps = 3.0 if total_ram_gb <= 9.5 else 4.0

    return HardwareCapabilities(
        os_name=os_name,
        arch=arch,
        cpu_count=cpu_count,
        total_ram_gb=total_ram_gb,
        ffmpeg_path=ffmpeg_path,
        ffprobe_path=ffprobe_path,
        has_videotoolbox=has_vt,
        has_nvenc=has_nvenc,
        has_libx264=has_x264,
        has_libass=has_ass,
        has_drawtext=has_drawtext,
        has_mlx_whisper=has_mlx_whisper,
        has_faster_whisper=has_faster_whisper,
        has_mediapipe=has_mediapipe,
        has_scenedetect=has_scenedetect,
        nvidia_gpu_name=nvidia_gpu,
        active_profile=active_profile,
        video_encoder=video_encoder,
        verified_encoders=verified_encoders,
        encoder_probe_errors=probe_errors,
        whisper_backend=whisper_backend,
        recommended_max_concurrent_jobs=recommended_max_jobs,
        cv_analysis_width=cv_analysis_width,
        cv_sample_fps=cv_sample_fps,
    )
