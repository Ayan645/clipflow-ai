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

---

## Day 3 — Hinglish Educational Lecture & PiP Screen-Recording Verification (`Content store (5).mp4`)

- **Branch / Workflow:** `antigravity/human-editor-overhaul` (draft PR #2 updated)
- **Non-Ronaldo Source Tested:** `Content store (5).mp4` (`1075.32s`, `1280×720` @ `20fps`, Hinglish/Hindi probability lecture with top-right webcam PiP inset over a dark chalkboard/slide presentation)
- **Pipeline Checks Observed (before -> after on `clip_1_draft.mp4` / `clip_3_draft.mp4` & `block0_test.wav`):**
  - `TranscriptionService` (`mlx-community/whisper-small-mlx`, detected `hi`) & `MomentDetectionService` (`local_heuristic`, `3` scene cuts) + `EditingDirector` (`modern_podcast`, `single_word`) + `EditorService` + `ClipsQCService` + `ffprobe` + `ffmpeg ebur128` + contact-sheet inspection.
  - **Before:**
    - `TranscriptionService._run_mlx_whisper` ran with default `condition_on_previous_text=True`, `hallucination_silence_threshold=None`, and 6 temperature fallbacks, stalling **`31m 34s` (`1894s`)** on block 0 (`116s`) and emitting repetition hallucinations (`"लिए लिए लिए..."`, `"आब आब आब..."`, `"यह गँँँँँ..."`) that poisoned 3 of 4 `MomentDetectionService` candidates (`M2`–`M4`).
    - `EditorService` fell into `single_speaker` vertical crop at `cx=0.83` (the top-right webcam corner), slicing off ~68% of the chalkboard/slides (`"together"` clipped to `"her"`, `"20C1 / 30C1"` clipped in half), clipping the speaker's name tag, and rendering the opening hook at `top: 12.5%` directly across the speaker's eyes (`min_caption_region_contrast=3.34x`).
  - **After (`clip_3_draft.mp4` / `clip_3_after_sheet.jpg`):**
    - `block0_test.wav` (`116s`) ran in **`216.47s` (~8.8× faster)** and `_normalize_segments` excised repetition-loop hallucinations (`7` raw -> `3` clean Devanagari speech segments on `block0_fixed.json`).
    - `540×960` @ `20fps`, `bt709`, `duration_sec=33.03s`, `layout_used="gaming_facecam_split"` (`pip_screen_mode="fit_screen"`), `av_endpoint_skew_sec=0.03`, `audio_rms=0.0711`, `audio_peak=0.5078`, `zero_duration_word_count=0`, `min_caption_region_contrast=20.7x`, `mean_frame_motion=10.01`, `ebur128 I=-20.0 LUFS` (`LRA=5.4 LU`, `Peak=-5.6 dBFS`), `ClipQCService status="pass"` (`0` errors, `0` warnings).
    - Visual inspection of `clip_3_after_sheet.jpg`, `clip_3_f01.jpg`, and `clip_3_f12.jpg` confirmed the top `31.5%` webcam pane stays strictly inside the PiP boundary (unclipped name badge), the opening hook sits in the clean `31.8%–39.0%` gap above the slide, the full `16:9` chalkboard/Venn diagram/equations render edge-to-edge (`100%` width), and Devanagari single-word captions sit in the bottom dark matte (`74.5%`) clearing both slide and safe zone.
  - **Root Causes Diagnosed & Fixed:**
    1. **`backend/clipflow/services/transcription.py` (`_strip_repetition_hallucinations`, `_normalize_segments`, `_run_mlx_whisper`, `_run_faster_whisper`, `_transcribe_source`):** Passed `condition_on_previous_text=False`, `hallucination_silence_threshold=1.5`, and bounded `temperature=(0.0, 0.2, 0.4)` (signature-checked), bumped transcript cache key to `_v4_`, and added `_strip_repetition_hallucinations` to truncate/excise consecutive repeated-word loops (`>=4`), repeated character/syllable runs (`>=6`), and severe compression-ratio collapses while preserving valid speech prefixes.
    2. **`backend/clipflow/core/portrait_reframe.py` (`detect_corner_pip_and_screen_mode`) & `backend/clipflow/services/editor.py` (`analyze_framing_timeline`, `_compose_gaming_split_frame`, `_render`, `render_preview_frame`):** Confirmed corner webcam PiP boundaries via straight axis-aligned edge detection (avoiding false positives on studio wide shots), classified static/low-motion screens as `fit_screen` to preserve 100% slide/whiteboard width inside a dark matte, and constrained the top webcam crop strictly inside the detected `pip_rect`.
    3. **`backend/clipflow/core/graphics_timeline.py` (`GraphicsTimeline.hook_position_y_pct`), `graphics/frames.cjs`, & `backend/clipflow/services/editor.py`:** Added configurable `hook_position_y_pct` across both editorial and browser render paths so opening hooks in PiP-split (`0.328` / `0.355`) and dual-stack (`0.48`) layouts sit cleanly between panes rather than over speakers' eyes.
- **Verification Added & Suite Results:**
  - Added `test_transcription_strips_repetition_hallucinations_and_sets_anti_loop_options`, `test_detect_corner_pip_and_screen_mode_classifies_slide_vs_studio`, `test_compose_gaming_split_fit_screen_preserves_full_width_and_pip_bounds`, and `test_graphics_timeline_hook_position_y_pct_and_pip_render_hook_placement` in `backend/tests/test_overhaul_generalization.py`.
  - `./.venv/bin/pytest backend/tests -q`: **`125 passed in 245.09s`** (`0` failed, `0` skipped).
  - `cd frontend && npm run build`: **Passed** (`2.67s`, `296.72 kB` JS bundle); `node --check graphics/frames.cjs` **Passed**.
- **Next Suggested Targets (Avoid Repeating):**
  - Test Hindi cinema trailer (`~/Downloads/amitabh/Final Trailer – Chapter Three – The Revenge Laal Kaptaan  Saif Ali Khan  Manav Vij  Aanand L Rai - Eros Universe (1080p, h264, youtube).mp4`) or solo 60fps video essay (`~/Downloads/NeoDLP/The_CLINICAL_Cinematography_of_AMERICAN_PSYCHO_in_4K._1920x1080[01M1RJ9SW02A5EQT1BK1P5S31H].mp4`).
  - Run a human audio-listening pass on `clip_3_draft.mp4` and audit mixed-script/Latin-transliterated Hinglish subtitles vs Devanagari output.

---

## Day 4 — Hindi Cinema Trailer Verification (`Final Trailer – Chapter Three – The Revenge Laal Kaptaan ...mp4`)

- **Branch / Workflow:** Clean isolated improvement branch `antigravity/daily-day4-hindi-trailer` from `origin/lab/motion-overhaul` (preserving concurrent dirty local primary work on `antigravity/human-editor-overhaul`, as PR #2 is closed and `origin/antigravity/human-editor-overhaul` is deleted)
- **Non-Ronaldo Source Tested:** `Final Trailer – Chapter Three – The Revenge Laal Kaptaan  Saif Ali Khan  Manav Vij  Aanand L Rai - Eros Universe (1080p, h264, youtube).mp4` (`152.43s`, `1920×1080` @ `24fps`, 2.39:1 letterboxed Hindi cinema trailer, `86` detected scene cuts, source `ebur128 I=-10.9 LUFS`, `LRA=12.4 LU`, `Peak=+0.9 dBFS`)
- **Note on Video Essay Candidate:** Checked `The_CLINICAL_Cinematography_of_AMERICAN_PSYCHO_in_4K._1920x1080[01M1RJ9SW02A5EQT1BK1P5S31H].mp4` with `ffprobe` first; skipped because it contains only 1 video stream (`nb_streams=1`, no audio stream).
- **Pipeline Checks Observed (before -> after in `data/daily_day4/` -> `data/daily_day4_after/`):**
  - **Before (`clip_1_draft.mp4` / `clip_2_draft.mp4`):**
    - `TranscriptionService` (`mlx-community/whisper-small-mlx`, `99.22s`) dropped `[0.00–28.54s]` and missed `[54.6–83.4s]` mid-trailer lines because Whisper's default `compression_ratio_threshold=2.4` and `hallucination_silence_threshold=1.5` misclassified slower-paced Devanagari UTF-8 speech (`cr=2.4–3.18`) across dramatic pauses.
    - `MomentDetectionService` (`local_heuristic`) bridged `M2` (`87.58–131.06s`, `43.48s`) across a `20.645s` speech-free montage gap (`98.24s -> 118.885s`).
    - `EditorService` sliced full-width 2.39:1 title cards vertically into 9:16 center strips (`"THE MAKERS OF RAANJHANAA AND TUMBBAD"` -> `"HE MAKERS OF JHANA AND IBBAD"`, `"THIS OCTOBER"` -> `"THIS CTOBE"`, `"LAAL KAPTAAN"` -> `"LAA PTAA"`, `"DIRECTED BY NAVDEEP SINGH"` -> `"RECTED BY EEP SIN"`).
    - `EditorService` disabled `loudnorm` on `draft` renders (`loudnorm_enabled = ... and (eff_quality == "final")`), leaving `clip_2_draft.mp4` at `I=-10.6 LUFS`, `Peak=-0.3 dBFS` (`3.0 LU` hotter than `clip_1_draft.mp4` at `-13.6 LUFS`).
  - **After (`data/daily_day4_after/renders/clip_1_draft.mp4` & `clip_2_draft.mp4`):**
    - `TranscriptionService` ran in **`51.04s`** (`~1.9×` faster, `_v5_` cache), recovering mid-trailer Hindi dialogue (`[54.62–64.08]` & `[73.44–78.36]`) while still stripping repetition loops (`raw=19, norm=19` on `block0_raw.wav` with `0–28.8s` opening dialogue preserved).
    - `MomentDetectionService` stopped bridging `>10s` zero-speech montage gaps (`M1: [30.00–83.44]`).
    - `EditorService` (`540×960` @ `24fps`, `bt709`, `h264_videotoolbox`, `minimalist`, `single_word`) fitted full-width title cards cleanly (`FROM THE MAKERS OF RAANJHANAA AND TUMBBAD`, `A COLOUR YELLOW PRODUCTION`, `THIS OCTOBER`, `LAAL KAPTAAN`, `DIRECTED BY NAVDEEP SINGH` 100% readable edge-to-edge in `clip_1_after_sheet.jpg` & `clip_2_slate_sheet.jpg`, with Devanagari single-word captions clear below).
    - `loudnorm=True` on drafts brought Clip 1 to `I=-13.0 LUFS` (`LRA=6.8 LU`, `Peak=-1.3 dBFS`, `ClipQCService status="pass"`, `av_endpoint_skew=0.0233s`, `min_caption_region_contrast=6.05x`, `zero_duration_word_count=0`) and Clip 2 to `I=-13.9 LUFS` (`LRA=8.6 LU`, `Peak=-1.6 dBFS`).
- **Root Causes Diagnosed & Fixed:**
  1. **`backend/clipflow/core/portrait_reframe.py` (`is_wide_graphic_slate`, `compose_wide_fit_frame`) & `backend/clipflow/services/editor.py` (`analyze_framing_timeline`, `_frame_has_face_guard`, `_render`, `render_preview_frame`):** Added face-guarded wide graphic/title-slate detection (matching uniform dark or light outer margins with crisp edge structure extending outside the 9:16 center crop) and fitted full-width active slates cleanly into 9:16 over a subdued (`0.12` gain) studio backdrop in both render and preview paths.
  2. **`backend/clipflow/services/editor.py` (`_render`):** Enabled template `loudnorm_enabled` on `draft` renders as well as `final` renders so draft previews match `-14 LUFS / -1.5 dBFS TP` instead of clipping or fluctuating wildly across clips.
  3. **`backend/clipflow/services/moments.py` (`_analyze_local_heuristic`):** Prevented candidate windows from bridging adjacent transcript segments across `>10.0s` speech-free gaps.
  4. **`backend/clipflow/services/transcription.py` (`_run_mlx_whisper`, `_run_faster_whisper`, `_transcribe_source`):** Raised `compression_ratio_threshold=2.8` (signature-checked), `hallucination_silence_threshold=2.0`, and `temperature=(0.0, 0.2)`, bumping the transcript cache tag to `_v5_` so non-Latin/Devanagari speech across dramatic pauses is preserved without dropping entire segments.
- **Verification Added & Suite Results:**
  - Added `test_wide_graphic_slate_detection_and_fit_composition`, `test_draft_render_honors_loudnorm_over_hot_audio`, `test_moment_detection_does_not_bridge_large_silence_gaps`, and updated `test_transcription_strips_repetition_hallucinations_and_sets_anti_loop_options` in `backend/tests/test_overhaul_generalization.py`.
  - Primary checkout (`antigravity/human-editor-overhaul`): `./.venv/bin/pytest backend/tests -q`: **`482 passed, 54 subtests passed in 1007.94s`** (`0` failed, `0` skipped); `cd frontend && npm run build`: **Passed** (`1.37s`, `301.35 kB` JS bundle); `node --check graphics/frames.cjs`: **Passed**.
  - Human audio listening pass on `data/daily_day4_after/renders/clip_1_draft.mp4` & `clip_2_draft.mp4` remains pending; automated `ebur128` and `ClipQCService` passed.
- **Next Suggested Targets (Avoid Repeating):**
  - Test multi-speaker Hindi/English sit-down interview (`~/Downloads/amitabh/An Interview With The King ｜ Shahrukh Khan ｜ Anupama Chopra ｜ Film Companion - Film Companion Studios (1080p, h264).mp4`) or 4-speaker comedy podcast (`AIB Podcast ： feat. Shah Rukh Khan (Part 01)` — unseen segments outside the wedding-joke reference) to audit two-shot/over-the-shoulder speaker switching and mixed English+Hinglish captions.

---

## Day 5 — Multi-Speaker Sit-Down Interview & Archival Insert Verification (`An Interview With The King ｜ Shahrukh Khan ｜ Anupama Chopra ｜ Film Companion`)

- **Branch / Workflow:** Clean isolated improvement branch `antigravity/daily-day5-interview-framing` stacked on `origin/antigravity/daily-day4-hindi-trailer` (`a67f6ce`) + `origin/lab/motion-overhaul` (preserving dirty local primary `antigravity/human-editor-overhaul` because PR #2 is closed and `origin/antigravity/human-editor-overhaul` is deleted).
- **Non-Ronaldo Source Tested:** `An Interview With The King ｜ Shahrukh Khan ｜ Anupama Chopra ｜ Film Companion - Film Companion Studios (1080p, h264).mp4` (`1645.92s`, `1920×1080` @ `25fps`, multi-camera sit-down interview with subtle `7.4%` letterbox bars, wide side-profile two-shots, and archival blurred-pillarbox movie poster inserts).
- **Pipeline Checks Observed (before -> after in `data/daily_day5/` -> `data/daily_day5_after/`):**
  - `TranscriptionService` (`mlx-community/whisper-small-mlx`, `en`, `499` segments, `218.18s`), `MomentDetectionService` (`local_heuristic`, `238` scene cuts, `5` candidates, `102.16s`), `EditingDirector`, `EditorService` (`540×960` @ `24fps`, `bt709`, `h264_videotoolbox`, `modern_podcast`, `single_word`), `ClipsQCService`, `ffprobe`, `ffmpeg ebur128`, and contact-sheet inspection.
  - **Before (`data/daily_day5/renders/clip_1_draft.mp4` & `clip_2_draft.mp4`):**
    - On `clip_1` (`68.56–105.14s`) tile 8 (`102.12–105.14s`, wide side-profile two-shot), `MediaPipe` found `0` faces, `haar_profile` was gated to `auto_podcast_director` only, and frontal Haar latched onto a tiny background wall poster (`cx=0.332..0.398`), cropping the empty wall and coffee mug between both speakers while slicing both people out of frame.
    - On `clip_2` (`304.86–328.42s`), `EditingDirector` (`detect_already_edited_promo`) sampled 1 frame with `7.4%` subtle framing bars and `2.12 cuts/10s` and falsely triggered `"Cinema letterbox + multi-cut editorial grading detected"` (`preserve_original_edit=True`, switching to `minimalist`).
    - On `clip_2` tile 5 (`13.250s`), a 1-frame `24fps`/`25fps` cut-timestamp rounding offset (`cut_t=13.265s`) held the previous medium shot's `cx=0.771` on the first frame of the centered close-up, showing only the back of the speaker's head/ear on the left edge.
    - On `clip_2` tile 6 (`16.20s`), the blurred-pillarbox 4:3 archival movie poster insert (`"BAAZIGAR"`, `"SHAHRUKH KHAN"`) was sliced vertically (`"BAAZ"`, `"SHAHR"`).
  - **After (`data/daily_day5_after/renders/clip_1_draft.mp4` & `clip_2_draft.mp4`):**
    - `clip_1` (`36.58s`, `540×960` @ `24fps`, `bt709`, `av_endpoint_skew_sec=0.0383`, `zero_duration_word_count=0`, `min_caption_region_contrast=4.8`, `ebur128 I=-13.8 LUFS`, `LRA=2.2 LU`, `Peak=-1.4 dBFS`, `ClipQCService status="pass"`): tile 8 tracks the side-profile speaker cleanly instead of the empty wall/mug.
    - `clip_2` (`23.56s`, `540×960` @ `24fps`, `bt709`, `av_endpoint_skew_sec=0.0183`, `zero_duration_word_count=0`, `min_caption_region_contrast=5.79`, `ebur128 I=-14.1 LUFS`, `LRA=1.5 LU`, `Peak=-1.5 dBFS`, `ClipQCService status="pass"`): `EditingDirector` preserves `modern_podcast` (`preserve_original_edit=False`), tile 5 snaps immediately onto the centered speaker at frame 1 of the cut, and tile 6 fits the entire archival poster (`"Eros"`, `"SHAHRUKH KHAN"`, `"KAJOL-MANIA.NET"`, `"BAAZIGAR"`) uncropped inside `9:16`.
- **Root Causes Diagnosed & Fixed:**
  1. **`backend/clipflow/core/portrait_reframe.py` (`detect_pillarboxed_insert_bounds`, `compose_pillarbox_fit_frame`) & `backend/clipflow/services/editor.py` (`_render`, `render_preview_frame`):** Added blurred-wing symmetric pillarbox insert detection (with outer-seam Canny contrast check so live shallow-DOF shots are untouched) and fitted archival cards proportionally inside `9:16` over a dark blurred matte across both render and preview paths.
  2. **`backend/clipflow/services/editor.py` (`analyze_framing_timeline`, `_render`):** Enabled `haar_profile` multi-scale detection across widescreen automatic modes (`auto_podcast_director`, `auto_active_speaker`, `auto_layout`, `single_speaker`), filtered micro background/poster Haar detections (`fh_n < 0.085` or `area < 0.006`), and added near-cut decoded frame-jump snapping (`cut_jump >= 16.0` within `0.065s` before `cut_t`) in `_render` to eliminate 1-frame stale crops at `24/25fps` rounding seams.
  3. **`backend/clipflow/services/director.py` (`detect_already_edited_promo`):** Replaced the single-frame `top_mean < 8.5` check with multi-frame `detect_letterbox_bounds(..., min_bar_frac=0.085)` (`total_bar_frac >= 0.18`) and `cuts_per_10s >= 2.6` so subtle `7%`-matted sit-down interviews are not misclassified as cinema trailers.
- **Verification Added & Suite Results:**
  - Added `test_pillarboxed_insert_detection_and_fit_composition`, `test_detect_already_edited_promo_ignores_subtle_widescreen_interview`, `test_analyze_framing_timeline_detects_profile_pair_and_ignores_micro_wall_poster`, and `test_cut_boundary_frame_jump_snaps_crop_before_rounded_cut_timestamp` in `backend/tests/test_overhaul_generalization.py`.
  - Primary checkout (`antigravity/human-editor-overhaul`): `./.venv/bin/pytest backend/tests -q`: **`486 passed, 54 subtests passed in 527.53s`** (`0` failed, `0` skipped); `cd frontend && npm run build`: **Passed** (`1.35s`, `301.35 kB` JS bundle); `node --check graphics/frames.cjs`: **Passed**.
  - Human audio listening pass on `data/daily_day5_after/renders/clip_1_draft.mp4` & `clip_2_draft.mp4` remains pending; automated `ebur128` and `ClipQCService` passed. Remaining visual observation: in tight close-ups where the chin reaches `y≈0.83`, `universal_vertical`'s bottom safe zone (`bottom_px=420`) caps single-word captions at `y≈0.744` near the chin/lower lip (`ClipQCService` passes with `contrast=4.8x`).
- **Next Suggested Targets (Avoid Repeating):**
  - Test 60fps comedy podcast (`~/Downloads/amitabh/Theo Von Funniest Moments On JRE 2 - Destined For Greatness (1080p, h264).mp4`) or 4-speaker Hindi/English podcast (`AIB Podcast ： feat. Shah Rukh Khan (Part 01)` — unseen segments outside the wedding-joke reference) to audit 60fps pacing, laughter/pause preservation, and 3–4 speaker switching.

---

## Day 6 — 60fps Multi-Camera Comedy Podcast Verification (`Theo Von Funniest Moments On JRE 2 - Destined For Greatness (1080p, h264).mp4`)

- **Branch / Workflow:** Clean isolated improvement branch `antigravity/daily-day6-60fps-podcast` stacked on `origin/antigravity/daily-day5-interview-framing` (`834684c`, PR #15) — preserving dirty local primary `antigravity/human-editor-overhaul` because PR #2 is closed and `origin/antigravity/human-editor-overhaul` is deleted.
- **Non-Ronaldo Source Tested:** `Theo Von Funniest Moments On JRE 2 - Destined For Greatness (1080p, h264).mp4` (`660.86s`, `1920×1080` @ `60fps`, two-camera comedy podcast with rapid reaction cutaways, laughter holds, and conversational pauses).
- **Pipeline Checks Observed (before -> after in `data/daily_day6/` -> `data/daily_day6_after/`):**
  - `TranscriptionService` (`mlx-community/whisper-small-mlx`, `en`, `199` segments, `2,076` words, `93.81s`), `MomentDetectionService` (`local_heuristic`, `165` scene cuts, `5` candidates, `86.37s`), `EditingDirector`, `EditorService` (`540×960` @ `24fps`, `bt709`, `h264_videotoolbox`, `modern_podcast`, `single_word`), `ClipsQCService`, `ffprobe`, `ffmpeg ebur128`, and extracted contact-sheet / frame inspection.
  - **Before (`data/daily_day6/renders/clip_1_draft.mp4` & `clip_2_draft.mp4`):**
    - On `M2` (`317.25–337.77s`), Whisper stretched `"my"` (`1.20–3.34s`, `2.14s`) across a `1.4s` silent/breath pause (PCM RMS down to `-55.7 dBFS`), leaving `"my"` frozen on screen through silent frames (`c2_probe_tile.jpg` tiles 2–4). Six other long words (`"we"` `1.94s`, `"next"` `1.20s`, `"Foreigners"` `1.04s`, `"jewelry"` `0.98s`, `"because"` `0.76s`, `"Anyway,"` `0.72s`) showed similar silence-tail inflation.
    - On `M2` at `t=11.75s` (`src=329.00s`, inside the `0.417s` reaction cut `[11.545–11.962s]`), primary MediaPipe (`0.45`) and Haar missed the co-host's thrown-back laughing face, so `analyze_framing_timeline` carried the previous speaker's `cx=0.5674` across the scene cut and sliced the laughing co-host completely out of frame (`out_11_75.jpg`).
    - On `M2`, `moments.py` + `director.py` sliced a 31-word filler-led run-on sentence at word 6 into a broken opening hook banner (`"So then dude, my friends Adam"`).
    - On `M4` (`104.64–127.23s`, `4.87 cuts/10s`) and `M5` (`341.75–378.50s`, `4.63 cuts/10s`), `detect_already_edited_promo` falsely triggered `"High commercial cut cadence"` (`preserve_original_edit=True`, switching to `minimalist` and disabling silence removal/hooks), despite `4.78s–6.90s` conversational shot holds and zero letterbox bars.
  - **After (`data/daily_day6_after/renders/clip_1_draft.mp4` [M2] & `clip_2_draft.mp4` [M4]):**
    - `M2` (`20.50s`, `540×960` @ `24fps`, `bt709`, `av_endpoint_skew_sec=0.02`, `zero_duration_word_count=0`, `min_caption_region_contrast=4.71`, `ebur128 I=-14.0 LUFS`, `LRA=5.6 LU`, `Peak=-1.5 dBFS`, `ClipQCService status="pass"`): `"my"` trims to `1.20–2.81s` (`-0.53s`), clearing cleanly before `t=2.80s` (`c2_after_probe_tile.jpg` tile 4); `t=11.75s` (`c2_after_probe_tile.jpg` tile 5) centers the laughing co-host cleanly in frame; broken filler hook `"So then dude, my friends Adam"` is omitted (`hook_style="none"`).
    - `M4` (`20.333s`, `540×960` @ `24fps`, `bt709`, `av_endpoint_skew_sec=0.0027`, `zero_duration_word_count=0`, `min_caption_region_contrast=7.99`, `ebur128 I=-14.8 LUFS`, `LRA=3.5 LU`, `Peak=-1.5 dBFS`, `ClipQCService status="pass"`): `EditingDirector` preserves `modern_podcast` (`preserve_original_edit=False`) with `"How many days?"` opening hook and `2.26s` dead-air trimming.
- **Root Causes Diagnosed & Fixed:**
  1. **`backend/clipflow/services/transcription.py` (`_trim_word_silence_tails`, `_transcribe_wav`, `_transcribe_source`):** Trimmed Whisper word-end inflation (`>=0.65s` voiced words with `>=0.25s` silent gaps `<= -30.5..-34.5 dBFS` and at most `0.32s` boundary bleed) against the real PCM WAV and bumped the transcript cache tag to `_v6_`, while preserving continuous voiced holds/laughs.
  2. **`backend/clipflow/services/editor.py` (`analyze_framing_timeline`, `interpolate_crop_center`, `_render`):** Added lazy low-confidence (`0.20`) face-size-guarded (`face_h>=0.085`) recovery on scene-cut shots where primary detection missed tilted/laughing faces, lookahead snapping across cuts, and midpoint sampling (`short_shot_centers`) for brief `< dt` cutaway shots.
  3. **`backend/clipflow/core/opening_text.py` (`is_truncated_filler_hook`), `backend/clipflow/services/moments.py`, & `backend/clipflow/services/director.py` (`build_concise_hook_suggestion`):** Prevented slicing filler-led or `>=16`-word run-on sentences into broken 6-word fragment hooks while keeping clean declarative hooks intact.
  4. **`backend/clipflow/services/director.py` (`detect_already_edited_promo`):** Required either `>= 6.5 cuts/10s` or uniform tight shots (`max_shot_dur <= 3.2s`) on unletterboxed footage before triggering commercial cadence preservation, preventing multi-cam podcast banter from being treated as a trailer/ad.
- **Verification Added & Suite Results:**
  - Added `test_trim_word_silence_tails_removes_whisper_pause_inflation_and_keeps_voiced_holds`, `test_analyze_framing_timeline_recovers_missed_cut_shot_and_short_shot`, `test_detect_already_edited_promo_does_not_flag_podcast_banter_with_long_holds`, and `test_moments_and_director_do_not_truncate_long_runon_sentence_into_filler_hook` in `backend/tests/test_overhaul_generalization.py`.
  - Primary checkout (`antigravity/human-editor-overhaul`): `./.venv/bin/pytest backend/tests -q`: **`490 passed, 54 subtests passed in 232.55s`** (`0` failed, `0` skipped); `cd frontend && npm run build`: **Passed** (`1.06s`, `301.35 kB` JS bundle); `node --check graphics/frames.cjs`: **Passed**.
  - Human audio listening pass on `data/daily_day6_after/renders/clip_1_draft.mp4` & `clip_2_draft.mp4` remains pending; automated `ebur128` and `ClipQCService` passed.
- **Next Suggested Targets (Avoid Repeating):**
  - Test 4-speaker Hindi/English podcast (`~/Downloads/amitabh/AIB Podcast ： feat. Shah Rukh Khan (Part 01) - All India Bakchod (1080p, h264).mp4`, unseen segments outside the wedding-joke reference) or standalone studio vlog/essays (`~/Downloads/m3/Content store (8).mp4`) to audit 3–4 speaker switching and Hinglish mixed-script captioning.
