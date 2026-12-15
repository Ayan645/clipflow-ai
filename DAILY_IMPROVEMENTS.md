# ClipFlow AI — Daily Automated Test & Improvement Log

Tracks daily non-Ronaldo verification cycles across diverse podcasts, interviews, video essays, and production streams. Every entry reflects real executed renders/checks and clean verified fixes.

---

## Day 1 — Initial Scheduled Automation Verification (`LMG Is Planning to Dump Microsoft 365.mp4`)

- **Branch / Workflow:** `antigravity/human-editor-overhaul` (PR opened / updated via `gh`)
- **Non-Ronaldo Source Tested:** `LMG Is Planning to Dump Microsoft 365.mp4` (`691.2s`, dual-guest tech podcast in `data/sources/`)
- **Pipeline Checks Observed (`daily_day1_lmg_540p.mp4` / `daily_day1_lmg_sheet.jpg`):**
  - Rendered cleanly at `540×960` (`39.805s`, `studio_podcast`, `auto_podcast_director`, `av_endpoint_skew=0.0133s`, `audio_rms=0.1453`, `min_caption_region_contrast=6.85x`, `zero_duration_word_count=0`).
  - **Root Causes Diagnosed & Fixed:**
    1. **`backend/clipflow/core/podcast_canvas.py` (`compose_podcast`):** Filtered tiny `< 0.11` background/reflection face boxes out of `live_faces` (`eff_live`) before choosing multi-cam vs single-speaker framing, preventing spurious background boxes from blocking single-speaker zoom or polluting wide-stage bounding spans.
    2. **`backend/clipflow/services/qc.py` (`ClipQCService.inspect_clip`):** When inspecting `dual_stack` / `auto_podcast_director` frames containing vertically stacked speakers (top half + bottom half), evaluated face-caption overlap against the actual `0.48` horizontal split seam instead of falsely checking the `0.74` fallback band over the lower guest's face.
- **Verification Added & Suite Results:**
  - Added `test_compose_podcast_filters_tiny_false_faces_from_dual_stack` & `test_qc_evaluates_split_seam_for_stacked_podcast_frames` in `backend/tests/test_overhaul_generalization.py`.
  - `./.venv/bin/pytest backend/tests -q`: **`117 passed in 364.64s`** (`0` failed, `0` skipped).
  - `cd frontend && npm run build`: **Passed** (`2.01s`, `296.72 kB` JS bundle); `node --check graphics/frames.cjs` **Passed**.
- **Next Suggested Targets (Avoid Repeating):**
  - Test standalone solo video-essay / film footage (`Downloads/NeoDLP/The_CLINICAL_Cinematography_of_AMERICAN_PSYCHO_in_4K._1920x1080[01M1RJ9SW02A5EQT1BK1P5S31H].mp4`) or any newly added local podcasts in `~/Downloads/`.
  - Evaluate Codex's `codex/universal-creative-editor` changes (`trailer.py` / `creative.py` / `language.py`) cleanly alongside existing Studio workflows.
