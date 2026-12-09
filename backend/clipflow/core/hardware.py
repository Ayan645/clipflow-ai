from __future__ import annotations

from dataclasses import dataclass, asdict
from functools import lru_cache
import os
import platform
import shutil
import subprocess
from typing import Literal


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


def _probe_ffmpeg(ffmpeg_path: str | None) -> tuple[bool, bool, bool, bool, bool]:
    if not ffmpeg_path:
        return False, False, False, False, False
    has_vt = has_nvenc = has_x264 = has_ass = has_drawtext = False
    try:
        enc_out = subprocess.check_output([ffmpeg_path, "-hide_banner", "-encoders"], text=True, stderr=subprocess.STDOUT, timeout=5)
        has_vt = "h264_videotoolbox" in enc_out
        has_nvenc = "h264_nvenc" in enc_out
        has_x264 = "libx264" in enc_out
    except Exception:
        pass
    try:
        flt_out = subprocess.check_output([ffmpeg_path, "-hide_banner", "-filters"], text=True, stderr=subprocess.STDOUT, timeout=5)
        has_ass = (" subtitles " in flt_out) or (" ass " in flt_out)
        has_drawtext = " drawtext " in flt_out
    except Exception:
        pass
    return has_vt, has_nvenc, has_x264, has_ass, has_drawtext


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
    has_vt, has_nvenc, has_x264, has_ass, has_drawtext = _probe_ffmpeg(ffmpeg_path)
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
    elif has_vt:
        video_encoder = "h264_videotoolbox"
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

    # Protect 8GB unified memory machines (like MacBook Air M1) from concurrent ML/FFmpeg OOMs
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
        whisper_backend=whisper_backend,
        recommended_max_concurrent_jobs=recommended_max_jobs,
        cv_analysis_width=cv_analysis_width,
        cv_sample_fps=cv_sample_fps,
    )


def build_ffmpeg_encoder_args(encoder: str) -> list[str]:
    """Return tuned H.264 hardware/software encoding flags for Apple Silicon, NVIDIA, or CPU."""
    if encoder == "h264_videotoolbox":
        return [
            "-c:v", "h264_videotoolbox",
            "-b:v", "5500k",
            "-maxrate", "8000k",
            "-bufsize", "11000k",
            "-profile:v", "high",
            "-allow_sw", "1",
            "-pix_fmt", "yuv420p",
        ]
    if encoder == "h264_nvenc":
        return [
            "-c:v", "h264_nvenc",
            "-preset", "p4",
            "-rc", "vbr",
            "-cq", "21",
            "-b:v", "5500k",
            "-maxrate", "8000k",
            "-profile:v", "high",
            "-pix_fmt", "yuv420p",
        ]
    return [
        "-c:v", "libx264",
        "-preset", "medium",
        "-crf", "21",
        "-profile:v", "high",
        "-pix_fmt", "yuv420p",
    ]
