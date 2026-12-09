# ClipFlow AI — Hardware & Pipeline Benchmark Report

> **Note:** `BENCHMARK_REPORT.md` was referenced by `AUDIT_REPORT.md` but absent from the repository at `4c36028`. This report recreates it from live, reproducible measurements taken during Phase 2A on the target workstation (`phase2/production-revenue-optimization`), and establishes the Phase 2 baseline prior to Phase 2B–2F optimizations.

## 1. Host Environment

- **Machine**: Apple Silicon (`arm64`), macOS (`Darwin`), `8.0 GB` unified memory
- **Active Profile**: `apple_silicon`
- **FFmpeg Verified Encoders**: `["h264_videotoolbox", "libx264"]` (`video_encoder = h264_videotoolbox`)
- **Whisper Backend**: `mlx_whisper` (`mlx-community/whisper-small-mlx`)
- **Worker Concurrency Guard**: `recommended_max_concurrent_jobs = 1`, `cv_analysis_width = 480`, `cv_sample_fps = 3.0`

## 2. Measured Pipeline Benchmarks (Phase 2A)

Measured with live execution across `AppContainer`, `ffmpeg`, `ffprobe`, `mlx_whisper`, `scenedetect`, and `mediapipe` (`bench_phase2a.py`) using a 1920x1080 30fps SDR synthetic podcast clip with macOS TTS speech and a 1920x1080 30fps 10-bit PQ BT.2020 HDR synthetic sample:

| Operation | Cold / First Run | Warm Cached Weights Run | Output / Verification |
|---|---:|---:|---|
| Hardware capability probe (`detect_hardware`, live 2-frame FFmpeg probes) | 2.753 s | 2.681 s | Verified `h264_videotoolbox`, `libx264` |
| 1080p MP4 ingestion (`probe_media` + SHA-256 + DB insert) | 0.059 s | 0.055 s | 1080p SDR/HDR metadata detected cleanly |
| `mlx_whisper` (`mlx-community/whisper-small-mlx`, ~12s spoken audio, 3 segments) | 58.126 s *(includes 481 MB HuggingFace model download)* | 5.133 s | Detected `en`, JSON cache persisted (`_v3_`) |
| PySceneDetect + audio RMS energy + heuristic moments | 0.324 s | 0.359 s | Visual cuts cached + moments ranked |
| 6.0s 1080x1920 vertical SDR render (`h264_videotoolbox`, face tracking, subtitles, `loudnorm`) | 4.685 s | 4.294 s | `1080x1920`, `6.0s`, `bt709` / `bt709` / `bt709` (`yuv420p`) |
| 3.5s 1080x1920 HDR-to-SDR PQ render (`tonemap=hable` + `colorspace=bt709` + VideoToolbox) | 8.113 s | 8.443 s | `is_hdr=False`, `bt709` / `bt709` / `bt709` (`yuv420p`) |
| Process Peak RSS (`resource.getrusage(RUSAGE_SELF).ru_maxrss`) | 798.22 MB | 926.58 MB | Well within 8 GB unified RAM budget |

## 3. Build & Automated Verification Suite

- **Backend Regression Suite (`pytest -v`)**: `36 passed in 32.91s` (`27` baseline tests + `9` Phase 2A regression tests in `backend/tests/test_phase2a_fixes.py`).
- **Frontend Production Build (`npm run build`)**: `tsc -b && vite build` (`vite v6.4.6`) succeeded in `1.36s` (`dist/assets/index-Cgzuper2.js` `225.65 kB` / gzip `64.66 kB`).

## 4. Observations for Phase 2B–2F

1. **Thermal & Memory Headroom**: Even running `mlx_whisper` (Small multilingual model), `MediaPipe`, `PySceneDetect`, and Pillow overlay compositing sequentially in one Python process kept peak RSS under `1.0 GB` (`926.58 MB`), leaving >6.5 GB for macOS, VideoToolbox, and Chromium/UI.
2. **HDR Decode Cost**: 10-bit software PQ tone-mapping (`format=gbrpf32le,tonemap=hable`) takes ~2.4x real time (`8.44s` for `3.5s` clip), whereas standard SDR renders at ~0.72x real time (`4.29s` for `6.0s` clip). Phase 2B/2F should generate fast lower-resolution draft previews during iteration and reserve final 1080x1920 VideoToolbox renders for reviewed/approved clips.
3. **Prior Local Audit Artifacts**: Pre-Phase-2 audit run logs observed in host `/tmp/clipflow-audit.WISgVA` (`after.jsonl` / `asr-final.jsonl`) were evaluated separately from Phase 2 and are not mixed into Phase 2 measurements above.
