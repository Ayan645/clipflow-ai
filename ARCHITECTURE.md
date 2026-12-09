# ClipFlow AI Architecture & Apple Silicon Memory Design

## 8 GB Apple MacBook Air M1 Optimization Strategy

Because the M1 Air shares 8 GB unified memory across CPU, GPU (Metal/MLX), and VideoToolbox media engines, ClipFlow AI enforces strict memory hygiene:

1. **Sequential Single-Worker Heavy Queue (`max_concurrent_jobs=1`)**:
   - `core/hardware.py` inspects physical RAM (`sysctl -n hw.memsize`). Hosts with `<= 9.5 GB` RAM automatically restrict concurrent ML/FFmpeg render jobs to `1`, eliminating parallel Whisper + FFmpeg OOM pressure.
2. **Stage-by-Stage Model Unloading**:
   - **Transcription (`services/transcription.py`)**: Runs `mlx-whisper` (default `mlx-community/whisper-small.en-mlx`) on the extracted 16 kHz mono WAV, caches segments/words to disk & SQLite, then calls `gc.collect()` and `mlx.core.clear_cache()`.
   - **Vision Analysis (`services/editor.py`)**: Samples frames at `3 fps` downscaled to `480px` width before feeding MediaPipe `FaceLandmarker` (`IMAGE` mode), then explicitly closes the MediaPipe graph and releases `VideoCapture` before rendering starts.
3. **Zero-Copy / Constant-Memory Streaming Render**:
   - Rather than loading raw video frames into Python lists, `EditorService.render_clip()` streams `bgr24` frames directly from an FFmpeg decode subprocess (downscaled if source height > `1920`), applies a slice crop + `cv2.resize`, alpha-blends cached dirty-region RGBA Pillow subtitle/disclosure strips (`uint16` NEON integer arithmetic), and pipes straight into `ffmpeg -c:v h264_videotoolbox` (or `h264_nvenc` / `libx264`).
4. **Subtitle Rendering Without `libass` / `drawtext`**:
   - Many Homebrew FFmpeg builds omit `--enable-libass` and `--enable-libfreetype`. ClipFlow renders anti-aliased word-level karaoke subtitles and disclosure badges in Pillow and caches each unique `(chunk_index, active_word_index)` overlay strip, keeping per-frame Python overhead negligible and ensuring identical visual output across macOS, Windows, and Linux.
5. **Conservative Silence Removal with Deterministic Timeline Remapping**:
   - `compute_keep_segments()` inspects inter-word gaps alongside actual WAV RMS dBFS levels, keeping natural breath padding (`160 ms`), building an explicit `KeepSegment(src_start, src_end, out_start, out_end)` map so video frames, FFmpeg `atrim` audio, and word-level subtitle timings remain synchronized.

## Data Flow

```
Campaign Discovery ─▶ Ranked Campaign Board ($/hr)
                             │
Authorized Source ─▶ SHA-256 Dedup ─▶ 16kHz WAV Cache ─▶ MLX Whisper Cache
                                                                 │
PySceneDetect Cuts + WAV Energy + Gemini/Heuristic ◀─────────────┘
         │
         ▼
Moment Candidates (20-60s, verbatim-grounded)
         │
         ▼
Automated Vertical Editor (MediaPipe crop + RGBA captions + VideoToolbox MP4)
         │
         ▼
Human Review (Video preview, word-sync edit, rule validator, explicit approval)
         │
         ├──▶ Official API Publish (YouTube v3 / TikTok v2 / Instagram Graph)
         └──▶ Manual Export ZIP + Campaign Submission Queue
                     │
                     ▼
Financial Analytics (Raw vs Eligible Views, Fees/Caps, Net $/clip & $/hour)
```
