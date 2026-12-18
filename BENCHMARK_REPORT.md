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

## 5. Phase 2B Preset & Quality Comparison Benchmarks

Rendered on Apple M1 8 GB (`h264_videotoolbox`, `bt709/bt709/bt709`, stored in `samples/`):

| Sample File | Preset | Quality | Resolution | Render Time | Output Size | Notes |
|---|---|---|---:|---:|---:|---|
| `samples/before_static_promo.mp4` | Campaign Branded Promo | `final` | `1080x1920` | `1.949 s` | `260.0 KB` | Baseline `single_speaker` promo |
| `samples/after_dual_split_podcast.mp4` | Dual-Speaker Podcast Split | `final` | `1080x1920` | `3.514 s` | `213.8 KB` | Dual stacked `split_screen` compositor |
| `samples/after_business_executive.mp4` | Business & Founder Executive | `final` | `1080x1920` | `2.712 s` | `207.8 KB` | Editorial `clean_caption`, 0 punch zoom |
| `samples/after_tech_broll_final.mp4` | Tech & B-Roll Deep Dive | `final` | `1080x1920` | `4.283 s` | `230.3 KB` | Licensed B-roll cutaway (`1.5–3.0 s`) |
| `samples/after_tech_broll_draft.mp4` | Tech & B-Roll Deep Dive | `draft` | `540x960` | `2.851 s` | `158.1 KB` | `540p` fast preview (`-33%` render time, `-31%` size) |

## 6. Phase 2F Local M1 Optimization Benchmarks

Measured end-to-end across deduplication, cached transcript reuse, draft/final encoding, automated pipeline execution, cache quota maintenance, and memory footprint (`bench_phase2f.py` on Apple M1 `8.0 GB`, `recommended_max_concurrent_jobs = 1`):

| Metric | Measured Result | Optimization Note |
|---|---:|---|
| Media ingestion (`ingest_local_file` 1080p synthetic MP4) | `0.0571 s` | Fast metadata probe + SHA-256 hash |
| Duplicate SHA-256 re-ingestion guard | `0.0014 s` | Zero redundant audio extraction/DB copy |
| Warm MLX Whisper (`whisper-small-mlx`) | `5.0859 s` | Apple Silicon Unified Memory acceleration |
| Cached transcript reuse (`cached_flag = true`) | `0.0022 s` | `>2,300x` faster than re-transcribing |
| `540x960` draft render (cold MediaPipe init) | `3.913 s` | Intermediate CV/audio artifacts cached |
| `1080x1920` final VideoToolbox render (warm reuse) | `3.098 s` | Reuses cached scenes & `gc.collect()` cleanup |
| Autopilot `run_production_pipeline` end-to-end | `4.516 s` | Ingest -> scenes/moments -> 540p draft -> compliance check |
| Peak process RSS (`RUSAGE_SELF`) | `713.95 MB` | `<9%` of 8 GB M1 memory; bounded via `gc.collect()` |
| Full regression suite (`.venv/bin/pytest -v`, Phases 1–2F) | `51 passed in 53.58 s` | Zero skips; includes `test_phase2f_optimization.py` |
| Frontend production bundle (`npm run build`) | `1.31 s` | `245.24 kB` (`dist/assets/index-BNP6YJnA.js`) |

## Independent M1 measurements

The following paired measurements precede the Phase 2 feature commits. They apply to a 330-frame, two-voice fixture with captions and 1080×1920 VideoToolbox output. Three consecutive renders used the same source, stored transcript, trim and cached face model in each condition. Wall times were 7.443, 5.922 and 6.418 seconds initially and 4.659, 4.443 and 4.290 seconds after the renderer fixes. Median time fell from **6.418 to 4.443 seconds**. Peak Python process RSS across the three trials fell from 402.8 to 325.4 MiB. RSS excludes FFmpeg child processes. The later split-screen and B-roll paths have different costs.

On 600 seconds of continuously repeated generated speech, the local small English MLX model took 136.196 seconds. Rendering a minute near the end took 16.985 seconds. The process peaked at 586.4 MiB RSS. macOS reported no recorded thermal warnings. There was no temperature trace or hour-long thermal soak.

On the sparse-speech fixture, the original tiny English model emitted 87 nonempty segments starting inside a known silent interval. The bounded-chunk implementation returned just the three spoken segments in 2.387 seconds, versus 18.496 seconds for the original pass. Two static portrait positions tested automatic reframing at four timestamps. After per-frame fallback the horizontal face centers in the output were 0.500, 0.500, 0.496 and 0.499 of frame width. Four audio waveform comparisons found zero measurable lag at 8 kHz. These measurements do not establish accuracy on simultaneous talking faces.

## Verification after Phase 2F

The local HTTP verifier exercised all five fixture classes on the Phase 2F checkout. It generated single-voice, alternating-voice, 160×90, silent-audio and 30-minute no-audio inputs, queued the workflow and downloaded each export. The 30-minute case rendered a five-second interval near the end. MLX tiny English returned 21, 40 and 21 words on the speech cases and zero on both silent cases. Each ZIP contained the same MP4 bytes served by preview. Reopened SQLite passed integrity and foreign-key checks. The five synthetic performance entries totaled $18 estimated and $0 paid. Concurrent test activity makes this run unsuitable for timing comparisons. [Per-fixture media probes, hashes and timings](samples/verification-results.json)

A separate real Autopilot run using the two-voice source produced one 13.76-second draft with the local heuristic. It remained pending review and failed the final-output compliance gate. Headless Chrome opened the studio, sought to a word at 2.2 seconds in a 1080×1920 preview, approved the fixture and downloaded its bundle without a page exception. No publication, paid model call or external submission was performed.

## 7. Phase 2G Live Production Workflow & Recovery Benchmarks

Executed end-to-end against a clean isolated live server (`http://127.0.0.1:8742`, `CLIPFLOW_CREATOR_COUNTRY=IN`, `CLIPFLOW_AUDIENCE_COUNTRY=GLOBAL`, `8.0 GB` M1) driven through Chromium UI workflows + Playwright verification across server restart:

| Workflow Stage | Measured Outcome | Verification Notes |
|---|---|---|
| Source video (`qa_clip_sample.mp4`) | `23.87 s`, `1920x1080`, 2 scenes | Synthetic spoken macOS TTS + AAC 44.1 kHz |
| `ingest_transcribe` (Job #1, `mlx-community/whisper-small-mlx`) | `6.99 s`, `6` verbatim segments | Cached locally; `$0.0000` API cost |
| `detect_moments` (Job #2, local heuristic) | `1.62 s`, `2` ranked candidates | Full transcript scored without truncation |
| `autopilot_produce` (Job #3, Top-2 drafts `540x960`) | `19.66 s` (`2` clips produced) | Both clips held at `pending_review` compliance gate |
| `render_clip` (Job #4, Clip #2 Final `1080x1920`) | `14.52 s`, `942.9 KB` (`542.7 kbps`) | `bt709/bt709/bt709`, audio mean `-16.3 dB` / max `-3.1 dB` |
| ZIP metadata publish bundle (`clip_2_bundle.zip`) | `944.6 KB` (`206`/download OK) | Verified edited `"Minimum"` SRT/VTT/JSON/MP4 parity |
| Server restart + crash recovery (Playwright Chrome) | `1080x1920` `readyState=4`, `0` errors | Persisted campaigns/clips/payouts; recovered crashed Clip #1 -> `failed` (`pending_review`) |
| Post-GC idle server RSS (`uvicorn`) | `41.0 MB` (`41,936 KB`) | Pipeline active peak `713.95 MB` (`bench_phase2f.py`) |
| Final Phase 2A–2G test suite (`pytest -v`) | `58 passed in 66.99 s` | Zero skips; includes `test_phase2g_compliance_and_recovery.py` |
| Final frontend production build (`npm run build`) | `1.33 s` | `245.33 kB` (`dist/assets/index-ClgoMxnf.js`) |

## 9. Codex Handover, Production Integration & E2E Benchmarks (`antigravity/production-integration`)

Measured on Apple M1 (`arm64`, `8.0 GB` unified RAM, `h264_videotoolbox`) across recovered Codex checkpoints, procedural sound mixing, Chrome browser motion graphics, QC inspection, and full E2E verification:

| Pipeline / Metric | Measured Outcome | Notes |
|---|---|---|
| 1-hour dense speech MLX Whisper benchmark (`/tmp/clipflow-engine-hour.log`) | Cold `551.182 s` (`387.2 MiB` RSS); Cached resume `0.242 s` (`387.2 MiB`) | `31` blocks, `932` segments (`0.0 -> 3599.976 s`); verified resumable block checkpoints |
| `editorial` vs `browser` 5.0 s vertical draft (`540x960`, `h264_videotoolbox`) | Both `5.0 s`, `120 frames`, `0` graphics warnings | Upgraded `graphics/frames.cjs` removes legacy dark box (`#131821ed`), renders 10 presets distinctly |
| Procedural SFX synthesis (`sound_design.py`, `48 kHz` stereo WAV) + multi-bus mix | Clean WAV caching + `-14 LUFS` `loudnorm` / sidechain ducking | Verified with `music_policy="original_only"` campaign guardrail blocking |
| Automated QC & NL/Timeline Stack (`test_sound_and_qc.py` + `test_nl_and_timeline.py`) | `4 passed` across waveform, QC (`pass`/`fail`), NL preview/apply, undo/redo | `$0` local NL interpreter; zero fake QC confidence scores |
| Full backend regression suite (`.venv/bin/pytest -v`, ALL phases + Codex + Integration) | `79 passed in 262.76 s (4m 22s)` | Zero skipped or failing tests across 14 test files |
| Frontend production bundle (`npx tsc --noEmit && npm run build`) | `1.53 s` | `dist/assets/index-C9PafQVr.js` (`293.02 kB` / gzip `81.65 kB`) |
| Isolated Playwright Chrome UI E2E (`127.0.0.1:8759`) | `ok: true`, `0` console/page errors | Verified Simple Mode default, Timeline waveform/hook/captions, NL Assistant preview->apply->undo, QC, Style Video Gallery, Advanced Mode, honest account readiness, separated earnings |

## 10. Reference-Driven Editing Benchmarks (`REFERENCE_EDITING_RESEARCH.md`)

Measured on Apple M1 (`8.0 GB`) across Style DNA extraction (`analyze_reference_video` on `Samsung Fold8 Ultra` & `LMG Podcast`), rotating sponsor-banner suppression, single-word typography, and real-world **LMG Clip #9** (`450.08s–476.815s`) re-renders (`h264_videotoolbox`, `-13.2 LUFS` / `4.5 LU`):

- **Latest Full Backend Regression Suite**: `.venv/bin/pytest backend/tests -v` -> **`81 passed in 205.22 s`** (`0` failures, `0` skips).
- **Real-World Re-Edited Exports**: `samples/lmg_clip9_baseline.mp4` (`17 MB`), `samples/lmg_clip9_A_minimal_singleword.mp4` (`15 MB`), `samples/lmg_clip9_B_cinematic_podcast.mp4` (`17 MB`), `samples/lmg_clip9_C_vox_editorial.mp4` (`17 MB`), plus side-by-side comparisons `samples/lmg_clip9_compare_base_vs_A.mp4` (`14 MB`) & `samples/lmg_clip9_compare_base_vs_C.mp4` (`14 MB`). See `REFERENCE_EDITING_RESEARCH.md` for timestamped breakdowns and honest aesthetic gaps.

## 8. Aesthetic & Style Studio Upgrade Benchmarks (M1 8 GB)

Measured on Apple M1 (`arm64`, `8.0 GB` unified RAM) across 10 `1080x1920` `4.0 s` before/after renders (`compare_aesthetic_upgrade.py`, `h264_videotoolbox`, `bt709`):

| Pipeline / Metric | Measured Outcome | Notes |
|---|---|---|
| Instant Style Studio preview (`POST /api/clips/{id}/preview-frame`, `540x960` JPEG) | `23.5 – 116.1 ms` per frame | Zero full MP4 encode needed while tweaking styles/hooks/grain |
| `Modern Podcast` (`Inter` + `#D4F44B` payoff + opening hook, `1080x1920`) | `~5.5 s` (`447.0 KB`) | Replaces yellow box captions as default |
| `Cinematic Editorial` (3-tier serif/sans + `35mm` grain + Kodak warm + title card) | `9.969 s` | Sustained `<581 MB` RSS |
| `Vintage Film` (`16mm` grain + halation + bloom + light leaks + beat burn) | `10.046 s` (`2738.3 KB`) | Sparse optical burns keyed at cut/hook beats only |
| `Luxury Editorial` (`Playfair` italic + crimson tapered brush underline) | `8.489 s` (`2577.8 KB`) | Descender-aware underline + feathered matte |
| `Gaming VOD Split` (`34%` corner facecam + `66%` gameplay split + seam hook) | `1.670 s` (`361.2 KB`) | Auto-detected corner facecam layout |
| Process Peak RSS (`RUSAGE_SELF` across full 10-render sequence) | `580.7 – 676.4 MB` | Bounded cleanly on 8 GB M1 |
| Full Regression Suite (`.venv/bin/pytest -v`, Phases 1–2G + Aesthetic Upgrade) | `65 passed in 132.75 s` | Zero skips; includes `test_aesthetic_upgrade.py` |
| Frontend Production Build (`tsc -b && vite build`) | `894 ms` | `269.64 kB` (`dist/assets/index-C3LTxYjs.js`), SIL OFL fonts served at `/api/system/fonts/*` |

## Ronaldo editing overhaul on M1

Native arm64 on an Apple M1 with 8 GiB of unified memory. Audio, transcript and scene analysis came from the existing local lab. Both runs below rendered the same 21.53 s source span to 540×960 with VideoToolbox. Timing includes process startup. These are individual runs, so the result shows an observed range across the two editing treatments.

| Run | Wall time | Python process peak RSS |
| --- | ---: | ---: |
| Original Round 3 motivational treatment | 22.61 s | 394.6 MiB |
| First Studio Podcast draft | 16.89 s | 392.0 MiB |

Different effects and typography execute in the two runs. This comparison measures the whole edit and does not isolate the savings of one operation. RSS excludes FFmpeg child processes and GPU allocations. See [the visual review](PROFESSIONAL_EDITING_REVIEW.md) for the final output checks.

## Universal creative editor benchmark

Measured locally on an Apple M1 with 8 GiB unified memory. Each edit ran sequentially. No paid inference or new transcription was used. FFmpeg used the detected VideoToolbox encoder on this host.

| Local output | Media | Planning | Rendering | Command peak RSS |
| --- | --- | ---: | ---: | ---: |
| Film draft | 960×540, 29.11 s | 9.26 s, cold | 10.77 s | 399 MiB |
| Film final | 1920×1080, 24.02 s | 8.43 s, cold | 11.15 s | 406 MiB |
| LMG podcast | 540×960, 32.17 s | Cached transcript and existing scene cache | 18.99 s | 435 MiB |
| Product excerpt | 302×536, 10.53 s | 3.074 s cold, below 1 ms at reported warm precision | 3.52 s | Unmeasured |

Model initialization, command-level setup and cached source registration are outside the individual stage timings. RSS comes from `/usr/bin/time -l` and is not the entire system's unified-memory use. The 540p and 1080p film exports use different cut lengths and are not a controlled resolution-speed comparison. The prior branch had no equivalent source-native montage path, so the reported cache cold/warm result is the controlled before/after measurement here.

The 1080p film decoded across all 576 frames. Its H.264 video stream is 24.024 s and its AAC stream is 24.000 s. FFmpeg found no full-frame black interval of at least 120 ms at the chosen threshold. LMG's 772 frame-center samples produced 660 single-cue samples, 112 with no cue and zero with multiple cues. All 90 cues appeared at least once on the timeline clock. Independent audio review and artistic approval are pending.
