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

---

## Day 2 — Cinema Trailer Verification (`ONCE UPON A TIME IN HOLLYWOOD - Official Trailer (HD).mp4`)

- **Branch / Workflow:** `antigravity/human-editor-overhaul` (draft PR #2 updated)
- **Non-Ronaldo Source Tested:** `ONCE UPON A TIME IN HOLLYWOOD - Official Trailer (HD).mp4` (`154.55s`, `1920×1080` 2.39:1 letterboxed cinema trailer with 89 detected scene cuts and an embedded `png` cover-art video stream)
- **Pipeline Checks Observed (before -> after on `clip_1_draft.mp4` / `clip_2_draft.mp4`):**
  - `TranscriptionService` (`mlx-community/whisper-small-mlx`, `en`, `34` segments) & `MomentDetectionService` (`89` scene cuts, `3` local-heuristic candidates) ran cleanly.
  - **Before:** Direct/Director renders at `540×960` preserved ~12.6% black letterbox bars at top and bottom of every frame, `remove_silence=True` trimmed `2.20s` out of the `38.74s` (`49.58–88.32s`) trailer edit even with `preserve_original_edit=True`, and `ClipQCService` flagged 1 `flat_frame` warning (`31.06s`).
  - **After (Director-guided `clip_2_draft.mp4`):** `540×960` @ `23.98fps`, `duration_sec=38.705s` (`trim_span=38.74s`, `preserve_original_edit=True`, `minimalist`), `av_endpoint_skew_sec=0.0346`, `audio_rms=0.0709`, `audio_peak=0.5675`, `mean_frame_motion=49.169`, `zero_duration_word_count=0`, `ebur128 I=-19.4 LUFS` (`LRA=5.8 LU`), `ClipQCService status="pass"` (`0` errors, `0` warnings), and extracted contact-sheet frames fill `9:16` edge-to-edge with zero black letterbox bars.
  - **Root Causes Diagnosed & Fixed:**
    1. **`backend/clipflow/core/portrait_reframe.py` (`detect_letterbox_bounds`, `frame_matches_letterbox`, `resolve_active_vertical_bounds`), `backend/clipflow/services/editor.py` (`analyze_framing_timeline`, `_crop_vertical_frame`, `_compose_dual_split_frame`, `_compose_wide_twoshot_frame`, `render_preview_frame`), & `backend/clipflow/core/podcast_canvas.py` (`compose_podcast`):** Added multi-frame confirmed cinema letterbox detection (with per-frame dark-band confirmation so full-bleed shots and single dark night scenes are never falsely cropped) and vertical active-content cropping with face-Y remapping across vertical crop, dual-split, wide-twoshot, and `editorial_stage` layouts.
    2. **`backend/clipflow/services/editor.py` (`_render`, `graphics_timeline`, `render_preview_frame`, `get_clip_waveform`):** Disabled silence removal whenever `effects.preserve_original_edit` is `True` so preserved trailers and commercial cuts retain their exact source pacing and music timing.
    3. **`backend/clipflow/services/ingestion.py` (`probe_media`):** Skipped `disposition.attached_pic` streams when selecting the primary video stream so embedded cover-art PNGs cannot shadow the real video track.
- **Verification Added & Suite Results:**
  - Added `test_letterbox_detection_and_vertical_crop_strips_black_bars`, `test_compose_podcast_trims_letterbox_bars_in_editorial_stage`, `test_preserve_original_edit_disables_silence_removal_in_timeline`, and `test_probe_media_skips_attached_pic_cover_art` in `backend/tests/test_overhaul_generalization.py`.
  - `./.venv/bin/pytest backend/tests -q`: **`121 passed in 227.95s`** (`0` failed, `0` skipped).
  - `cd frontend && npm run build`: **Passed** (`1.28s`, `296.72 kB` JS bundle); `node --check graphics/frames.cjs` **Passed**.
- **Next Suggested Targets (Avoid Repeating):**
  - Test Hinglish/Hindi educational speech (`~/Downloads/m3/Content store (5).mp4`) and Hindi cinema trailer (`~/Downloads/amitabh/Final Trailer – Chapter Three – The Revenge Laal Kaptaan ...mp4`) to audit Devanagari/Hinglish Whisper transcription & PiP screen-recording framing.
