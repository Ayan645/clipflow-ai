# ClipFlow AI — Continuous Real-World Editing Lab (`RONALDO_EDITING_LAB.md`)

**Branch:** `antigravity/ronaldo-editing-lab` (branched from `antigravity/production-integration` @ `4b92c78`)  
**Benchmark Source:** 91-minute long-form sit-down interview (`1280x720`, `25fps`, `av1 / yuv420p / bt709`, `opus 48kHz 2ch`, `5467.994s`, `228 MB`)  
**Hardware:** Apple MacBook Air M1 (8 GB Unified Memory)  
**Isolated Lab Workspace:** `data/ronaldo-lab/` (`803 MB` total, `.gitignore`'d — no source footage or rendered video pushed to GitHub)  
**Paid AI APIs:** Disabled (`allow_paid_gemini=False`)  

---

## 1. Full 91-Minute Source Ingestion & Resumable Transcription Benchmark

1. **Bug Caught & Fixed in Resumable Transcription (`backend/clipflow/services/transcription.py`):**
   - Earlier `detected_language` locked permanently from the very first block; an intro music/noise block could lock a spurious non-English language code (`"id"` observed live).
   - Fixed to lock `detected_language` only when a block produces genuine word-timed speech (`word_count >= 12` when word timestamps exist, or non-empty segment text when word-level timestamps are absent).
2. **Measured M1 Transcription & Scene Cache Results:**
   - **Audio + Transcript:** `5468.0s` (`91.1 min`) transcribed in `540.9s` (`~9.0 min`, ~10.1x faster than realtime) using `mlx-community/whisper-small-mlx` (`1453` segments, `13791` word tokens, `lang=en`).
   - **PySceneDetect Cache:** `502` scene cuts cached (`data/ronaldo-lab/cache/scenes/`).

---

## 2. Highlight Selection Comparison (Heuristic vs Semantic Baseline vs Improved Semantic)

Re-running full-interview candidate selection (`min_duration_sec=22`, `max_duration_sec=58`, `max_candidates=25`) with offline `all-MiniLM-L6-v2` and tightened whole-word interview categorization (`moments.py`) eliminated every false `gaming` and `streamer_reaction` classification:

| Pass | Category Distribution (25 Candidates) | Notes |
| --- | --- | --- |
| Deterministic Fallback Baseline | `streamer_reaction: 12`, `gaming: 8`, `emotional: 2`, `debate: 2`, `hook: 1` | Substring `"win"`, `"match"`, `"boss"`, `"level"` misclassified sports interview dialogue as `gaming`; `"what"` misclassified grief as `streamer_reaction` |
| Initial Semantic (`4b92c78`) | `streamer_reaction: 11`, `gaming: 9`, `debate: 3`, `emotional: 2` | `22` unique moments vs fallback (`3` span overlaps) |
| **Improved Semantic (This Lab)** | **`debate: 12`, `emotional: 7`, `story: 3`, `hook: 3`** (`gaming: 0`, `streamer_reaction: 0`) | Whole-word `\b...\b` cues + story/emotional interview terms (`experienced`, `childhood`, `worst thing`, `cried`, `family`, `children`) |

### Top Selected Candidates & Held-Out Split

- **Selected Development Top-5 (Rounds 2–3):**
  1. `360.7s -> 388.8s` (`28.1s`, `story`) — Manchester United conflict
  2. `1332.7s -> 1385.9s` (`53.2s`, `emotional`, score `83.1`) — Experience of difficult times & grief
  3. `2239.0s -> 2273.1s` (`34.1s`, `debate`, score `81.2`) — "Why am I number one?" mentality
  4. `2677.8s -> 2720.8s` (`43.0s`, `emotional`, score `83.3`) — What motivates Cristiano Ronaldo
  5. `4363.8s -> 4391.6s` (`27.8s`, `hook`, score `85.2`) — `£350M` / two-year Saudi Arabia offer
- **Held-Out Generalization Set (Never used during Rounds 1–4 engine tuning):**
  - `H1`: `914.1s -> 939.1s` (`25.0s`, `debate`) — Younger players & club mentality
  - `H2`: `4159.2s -> 4192.3s` (`33.1s`, `hook`) — Truth about transfer offers
  - `H3`: `5101.5s -> 5148.2s` (`46.7s`, `debate`) — Premier League / Arsenal title race

---

## 3. Iterative Editing Loop (Rounds 1 -> 5) & Visual Findings

### Round 1: Baseline (`4b92c78`, 10 × 540p drafts)
- **Visual failures diagnosed from `r1_01_sheet.jpg .. r1_10_sheet.jpg`:**
  1. `gaming_facecam_split` triggered erroneously on sports interview moments (`r1_02`, `r1_09`); `streamer_reaction` orange karaoke boxes hijacked emotional clips (`r1_01`, `r1_03`, `r1_08`, `r1_10`).
  2. `editor.py` `default_cx = 0.5` drifted onto the empty table/sneakers in wide shots (`r1_08`, `r1_10`).
  3. White centered text vanished over Ronaldo's bright white crew-neck T-shirt (`r1_01`, `r1_03`, `r1_06`, `r1_09`).
  4. `fade_transition_sec` left frame `t=0` nearly black (`gain=0.05`) on `r1_05` and `r1_07`.

### Engine Fixes Built & Verified
- **`moments.py` + `director.py`:** Removed generic sports words from `gaming_cues`; prevented `gaming_facecam_top` / neon `streamer_reaction` routing inside `podcast`/`interview` campaigns; preserved `auto_podcast_director` on emotional interview clips with `fade_transition_sec=0.0`.
- **`podcast_canvas.py` + `podcast_director.py` + `reference_dna.py`:**
  - Live per-frame `compose_podcast(..., t_out=t_out)` checks live faces rather than slicing 1-person cameras 50/50 or falling back to closeup coordinates on empty wide shots (clean blurred letterboxed wide shot fallback instead of zooming coffee-table furniture).
  - Tightened `detect_persistent_lower_banner` (`>= 75%` frame coverage + `ptp(hit_rows) <= 5`) after Round 2 initial pass caught shifting carpet/chair edges slicing room floor pixels onto the bottom of `r2_05`.
  - Moved single-speaker `caption_lanes` into safe chest/collar bands `(0.68, 0.71, 0.74)` after Round 2 initial pass showed `0.445–0.555` colliding with chin/mouth on `r2_02` and `r2_03`.
  - Converted `shade_behind_glyphs` from a full-width horizontal band to a smooth localized 2D elliptical shadow halo and extended it across all unboxed single-word styles (`studio_podcast`, `cinematic_editorial`, `emotional_storytelling`, `luxury_editorial`, `documentary`, `kinetic_typography`, `minimalist`).
  - Added `apply_behind_subject_title` (quarter-resolution GrabCut foreground matting for Style F depth typography).
- **`effects.py` + `sound_design.py` + `vox_graphics.py` + `typography.py` + `editor.py` + `frames.cjs`:**
  - Warm opening fade lift (`0.68 -> 1.0`) when fade is enabled; dual asymmetric sweeping film burn plates; boosted single-word editorial scaling (`>= 70px`); `vox_graphics.py` quantitative `stat_bar` (`350 MILLION`) and `timeline_node` (`2 YEARS`) paper collage cards extracted verbatim from transcript; mirrored clean single-word styles into `graphics/frames.cjs` for Chromium parity.

### Round 2: Re-rendered Top-5 (`data/ronaldo-lab/round2/`)
- Re-rendered all 5 top moments twice (before and after catching banner-strip, mouth-height lane, and wide-shot table-fallback bugs visually). Final `r2_01..r2_05_sheet.jpg` verified clean portrait crops, wide two-shot fallbacks, zero dark opening frames, and crisp serif/sans legibility on white shirts.

### Round 3: Creative Styles A–F Experiments (`data/ronaldo-lab/round3/`)
- **Style A (`styleA_emotional_cinematic`, `1332.7s`):** Italic `Cormorant Garamond`, warm cinema grade, `35mm` grain, halation, organic film burn at cut (`styleA_emotional_cinematic_burn_at_cut.jpg`), warm ambient pad + burn SFX.
- **Style B (`styleB_motivational_kinetic`, `2239.0s`):** Bold condensed `Bebas Neue` uppercase kinetic pop, punch-in zoom, directional motion blur, bold `52 * scale` opening headline (`WHY NUMBER ONE`), riser + impact + cut whooshes.
- **Style C (`styleC_documentary`, `1332.7s`):** Neutral `DM Sans`, subtle `16mm` grain, clean serif title card (`THE HARDEST CHAPTER`) with champagne underline.
- **Style D (`styleD_vox_editorial`, `4363.8s`):** Paper-cutout captions + grounded verbatim Vox timeline card (`2 YEARS` red node track) & stat context at top room space (`r3_04_styleD_vox_editorial_sheet.jpg`).
- **Style E (`styleE_luxury_minimal`, `2239.0s`):** `Playfair Display` ivory editorial captions, gentle bloom/vignette, minimal distraction.
- **Style F (`styleF_experimental_ae`, `2239.0s`):** Quarter-res GrabCut behind-subject `NUMBER / ONE` stacked depth typography (`r3_06_styleF_experimental_ae_sheet.jpg`) cleanly separated behind hair contour + sweeping analog light-leak/halation transition (`styleF_experimental_ae_burn_at_cut.jpg`).

### Round 4: Flagship 1080×1920 Hero & Side-by-Side Comparison (`data/ronaldo-lab/round4/`, `comparisons/`)
- **Chosen Edit:** Emotional Cinematic Storytelling on Moment `1332.7s -> 1385.9s` (`clip_id=23`, `hero_final_1080x1920.mp4`).
- **Measured Output & Encode Metrics:**
  - Resolution / Codec: **`1080x1920`**, `25 fps`, `h264_videotoolbox` (`bt709`), AAC `48 kHz stereo` (`192 kbps`), rendered duration **`49.04s`**, M1 encode/processing time **`174.398s`**.
  - Audio Loudness (`ffmpeg ebur128`): **`I: -12.6 LUFS`**, **`LRA: 1.8 LU`**.
  - Deliverables rendered & inspected: `hero_final_1080x1920.mp4`, `mobile_preview_360x640.mp4`, `compare_round1_vs_round4.mp4` (`r1_03` vs `hero_final_1080x1920`), plus full contact sheets.

### Round 5: Held-Out Generalization & Browser Parity (`data/ronaldo-lab/round5/`)
- Zero-override autopilot renders across held-out moments `H1 (914.1s)`, `H2 (4159.2s)`, `H3 (5101.5s)` all routed cleanly to `studio_podcast` + `auto_podcast_director` without false gaming/reaction overrides, broken crops, or white-shirt legibility failures (`2`, `6`, and `10` speaker/wide shots respectively).
- **Playwright Browser Renderer Parity (`r5_04_H1_browser_parity.mp4`):** Rendered held-out `H1` via Chromium `graphics/frames.cjs` and visually verified alignment, typography contrast, and multi-cam layout parity against `r5_01_H1_mentality_914s.mp4`.

---

## 4. Verification Results

- **Backend Test Suite (`.venv/bin/pytest backend/tests -q`):** **`91 passed` in `286.66s` (`0 failed`, `0 skipped`)**, including 3 new Ronaldo Editing Lab regression tests in `backend/tests/test_reference_director_vox.py` (`test_ronaldo_lab_tightened_categories_and_director_routing`, `test_ronaldo_lab_compose_podcast_wide_fallback_and_banner_safety`, `test_ronaldo_lab_vox_quantitative_and_effects_fade_lift`).
- **Frontend Build (`cd frontend && npx tsc --noEmit && npm run build`):** Passed cleanly in `1.87s` (`dist/assets/index-B59_aNKB.js`, `296.72 kB`).

---

## 5. Honest Remaining Limitations & Next Human Review Steps

1. **GrabCut Depth Layering (`Style F`):** Quarter-resolution OpenCV GrabCut works reliably on static seated portraits against darker rooms (`~7 ms/frame` extra on M1), but fine stray hairs against busy textured backgrounds or fast hand waves can soften edges, and single short words narrower than head width get mostly occluded by the face center. Future upgrade: CoreML/MediaPipe Selfie Segmentation alpha matte.
2. **Real Audio/Playback Inspection:** While `ebur128`, frame sheets, and multi-beat cut frames (`styleA` / `styleF` burns) were inspected, human playback of `data/ronaldo-lab/round4/hero_final_1080x1920.mp4`, `data/ronaldo-lab/round4/mobile_preview_360x640.mp4`, and `data/ronaldo-lab/comparisons/compare_round1_vs_round4.mp4` is required before declaring final artistic sign-off.
3. **Copyright & Operational Guardrail:** All source footage and Ronaldo edits remain strictly inside `.gitignore`'d local `data/ronaldo-lab/` and are excluded from version control and publishing.
