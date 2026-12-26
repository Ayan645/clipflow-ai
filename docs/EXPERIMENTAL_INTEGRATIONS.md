# Experimental Intelligence & Export Integrations

Summary of four verified integrations added on top of ClipFlow's local-first editing and QC stack. All prototypes reuse local dependencies (FFmpeg, OpenCV, Tesseract CLI, optional `onnxruntime`) with zero paid API calls and no unverified media/model binaries committed to Git.

## 1. Visual Highlight Detection (`backend/clipflow/core/visual_events.py`)

- **Adapted from:** [FerventOrange/cutpoint](https://github.com/FerventOrange/cutpoint) (`MIT`) — `score_readout.py`, `menu_rules.py`, `killfeed.py`, and `scoring.py`.
- **Capabilities:**
  - Slot-based `ScoreTracker` with confirmed runs, hold/gap gates, transient misread bounce coalescing, clock/ammo auto-disabling, and plausible vs. odd jump filtering.
  - `KillFeedDetector` with cooldown deduplication and `is_menu_frame` suppression.
  - `SCORE_ROI_PRESETS` (`top_center`, `top_left`, `bottom_left`) for gaming and broadcast sports scorebugs.
  - Two-pass OCR contrast fallback in `ocr_roi_tsv`: HSV yellow/gold banner mask + inverted Otsu grayscale when the clean primary pass misses stylized HUD text.
  - Idempotent `rescore_candidates_with_events` keeping non-event podcast rankings untouched.
- **Measured benchmarks (Apple M1, 8 GB):**
  - Annotated 40 s gameplay fixture (`top_center`, `1.0 fps`): `11.13 s` (down from `20.51 s`), `Precision = 1.0`, `Recall = 0.75` (`TP=3, FP=0, FN=1`), `MAE = 0.0 s`. Candidate `c2_kill_and_score` moved `#5 (54.0) -> #2 (66.62)`. The missed banner was outside the HSV yellow threshold in frame `25.0 s`.
  - Real sports `Toni Kroos` (60 s @ `0.5 fps`, `top_left`): `21.43 s`, `0` false positives (`scoreboard@330`: `5` reads / `1` value / `0` changes).
  - Real sports `James Rodriguez 2014` (60 s @ `0.5 fps`, `top_left`): `24.10 s`, `0` false positives (`scoreboard@35`: `1` read / `0` changes).
- **Tests:** `backend/tests/test_visual_events.py` (including ROI preset validation and synthetic yellow `"TRIPLE KILL"` OCR fallback).

## 2. Content-Aware Cinematic Transitions (`backend/clipflow/core/cinema_transitions.py`)

- **Adapted from:** [dhia-eddine-mahdaoui/eisencut](https://github.com/dhia-eddine-mahdaoui/eisencut) (`MIT`) — `suit.py`, `director.py`, `polish.py`, and `tools/transition_lab.py`.
- **Capabilities:**
  - Head/dark-disc match-cut geometry scoring (`measure_pair_match`, `uncovered_rim`).
  - Optical-flow alignment checks for whip transitions (`motion_vector_summary`).
  - Luminance-aware suitability gating (`assess_transition_suitability`) falling back to straight `cut` on short shots, blank frames, highlight clipping, or unmotivated edits.
  - Transition rationing (`ration_transitions`) and post-render audit (`audit_transition_frames`: blank-frame runs, contrast veil, edge pops).
- **Measured benchmarks:**
  - Rejected unsuitable fancy cuts on film and product 540p drafts; caught synthetic 3-frame blank run (`passed=false`).
  - Positive check on 1080p trailer (`19` detected cuts): `15` positive fits across `dissolve` and motivated `film_burn` (`cut_sec=9.84`, luma `80 -> 68`); all `3` audited transition windows passed (`blank_run=0`, `veil=0.999..1.0`, `pop=0.19..0.55`).
  - 1080p candidate render on `h264_videotoolbox`: `3.13 MB`, `1.06 s`, incremental RSS `188.8 MiB`.
- **Tests:** `backend/tests/test_cinema_transitions.py`.

## 3. Optional Neural Dialogue Enhancement (`backend/clipflow/core/dialogue_enhance.py`)

- **Adapted from:** [suyash-singh101/fast-dpdfnet](https://github.com/suyash-singh101/fast-dpdfnet) / `Ceva-IP/DPDFNet` (`Apache-2.0`).
- **Production default remains `"raw"`.** DPDFNet runs only when explicitly selected with `onnxruntime` and local `onnx/baseline.onnx` (`8.72 MB`, Hugging Face `Ceva-IP/DPDFNet`; note upstream `hub.py` references a stale `dpdfnet_baseline.onnx` filename).
- **Hardening fix:** Added `wet` (`[0.0, 1.0]`) dry/wet blending and a **4-hop (`40 ms` @ `16 kHz`) causal warmup lead-in**, eliminating a `+46.89 dBFS` (`312`-sample) frame-0 startup clipping spike discovered during testing.
- **Measured benchmarks (30 s 16 kHz PCM WAVs, `lead=4`, `0.0 ms` duration drift):**

| Sample | Backend | Wall (s) | Clipped Samples | Peak (dBFS) | Noise Floor p10 (dBFS) | Est. SNR (dB) |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| `noisy_interview` | `raw` | — | — | `-3.58` | `-28.03` | `10.46` |
| `noisy_interview` | `dpdfnet` (`wet=1.0`) | `2.91` | `0` | `-3.95` | `-56.08` | `37.53` |
| `noisy_interview` | `dpdfnet` (`wet=0.7`) | — | `0` | `-4.72` | `-36.37` | `15.93` |
| `overlapping_speakers` | `raw` | — | — | `0.00` | `-32.28` | `22.89` |
| `overlapping_speakers` | `dpdfnet` (`wet=1.0`) | `2.57` | `0` | `-0.28` | `-45.82` | `32.52` |
| `overlapping_speakers` | `dpdfnet` (`wet=0.7`) | — | `0` | `-1.59` | `-36.64` | `21.34` |
| `streamer_dialogue` | `raw` | — | — | `-6.57` | `-39.87` | `23.31` |
| `streamer_dialogue` | `dpdfnet` (`wet=1.0`) | `1.87` | `0` | `-6.93` | `-98.68` | `79.84` |
| `streamer_dialogue` | `dpdfnet` (`wet=0.7`) | — | `0` | `-8.25` | `-48.79` | `27.64` |

- **Offline MLX Whisper (`whisper-small-mlx`) spot check (honest tradeoffs):**
  - `noisy_interview`: `raw` -> English `90` words; `ffmpeg_afftdn` -> Urdu repetition loop (`79` tokens); `dpdfnet` -> English `91` words (`0.0..29.98 s`).
  - `overlapping_speakers` (Hinglish): `raw` -> `11` garbled words; `dpdfnet` -> `86` words (partial script corruption); `ffmpeg_afftdn` -> `178` coherent bilingual words (`0.0..29.76 s`).
  - `streamer_dialogue`: `raw` -> `28` words (`0.44..21.68 s`); `ffmpeg_afftdn` -> `26` words (`0.48..16.78 s`); `dpdfnet` -> `25` words (`1.12..21.48 s`, dropped opening `"Which which?"`).
  - Conclusion: keep `"raw"` as the production default and `dpdfnet` opt-in for noisy single-speaker interviews. Human headphone listening checks remain open.
- **Tests:** `backend/tests/test_dialogue_enhance.py`.

## 4. Story-First Planner & Premiere XML v5 Export (`backend/clipflow/core/story_planner.py`, `backend/clipflow/core/premiere_xml.py`, `backend/clipflow/api/clips.py`)

- **Adapted from:** [xfated/pocketmagpie](https://github.com/xfated/pocketmagpie) (`story_planner.py`) and [jordanallenlewis/rushes](https://github.com/jordanallenlewis/rushes) (`Apache-2.0`, `premiere_xml.py`).
- **Capabilities:**
  - `FootageEvidencePackage` separating grounded footage evidence from creative concepts (`hook_led` vs. `setup_payoff`), translating selected concepts to validated EDLs while preserving single-word captions and rights checks.
  - Final Cut Pro 7 XML (`xmeml` version 5) export with exact rational rates (`25`, `30`, `29.97` NTSC `30000/1001`, etc.), separated `V1 cut` / `A1 voice` / `A2 music` / `A3 SFX` tracks, `Basic Motion` and `Audio Levels` keyframes, SRT sidecar, and relative `pathurl` media relinking.
  - `parse_xmeml_roundtrip` verifier for programmatic roundtrip assertions.
  - Live API route `GET /api/clips/{clip_id}/export-xml?format=xmeml|srt&relative_media=false` enforcing `source.permission_verified` (`403` when restricted).
- **Tests:** `backend/tests/test_story_and_premiere_xml.py` (including FastAPI `TestClient` allowed XML/SRT and `403` restricted-source checks).

## Remaining Human-Review Items

- Live GUI import check in Adobe Premiere Pro 2024 (structural roundtrip verified; interactive relink dialog not yet automated).
- Headphone listening comparison on DPDFNet `wet=0.7` vs. `wet=1.0` vs. `raw` WAVs.
- Blinded human editorial playback review for open issues `#3`-`#6` (kept open pending review).
