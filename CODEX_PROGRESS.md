# ClipFlow AI — Codex Handover & Production Integration Progress

Branches preserved safely on origin & locally:
- `main` (`4c36028`)
- `phase2/production-revenue-optimization` (`8a451c2`)
- `codex/editing-engine-upgrade` (`e5a63ab` — recovered & pushed)
- `antigravity/production-integration` — integrated production branch merging Phase 2, Codex's recovered worktree edits, procedural sound design, upgraded browser/editorial graphics, automated QC, Simple Mode UI, Style Gallery video previews, CapCut-style Timeline Workspace, and NL editing.

## 1. What Codex Implemented & What Was Recovered

- Recovered Codex's uncommitted worktree changes from `/Users/ayeshamasroorsheikh/.codex/worktrees/editing-engine-upgrade/clipflow-ai`, committed (`e5a63ab`), and pushed to `origin/codex/editing-engine-upgrade`.
- Recovered 1-hour dense-speech MLX Whisper benchmark results from `/tmp/clipflow-engine-hour.log` (Cold `551.182s`, `387.2 MiB` peak RSS, `31` blocks, `932` segments; cached resume `0.242s`).
- Preserved Codex's core modules:
  - Resumable block-level MLX Whisper checkpoints (`services/transcription.py`).
  - Sentence-ID grounded highlight detection (`moments.py`: `resolve_sentence_ranges`).
  - Non-destructive `GraphicsTimeline` model (`core/graphics_timeline.py`).
  - Sandboxed Playwright Chrome frame generator (`graphics/frames.cjs`, `core/browser_graphics.py`).
  - Face-aware band scoring (`core/graphics_qc.py`) and plate-vs-composite CLI inspector (`scripts/check_graphics.py`).
- Merged Codex's uncommitted fixes cleanly with `phase2` uncommitted transactional Autopilot retry, silence-seek `render_preview_frame`, and `AbortController` frontend fixes on `antigravity/production-integration`.

## 2. What Was Integrated & Improved

- **Sound Design & Multi-Bus Mixing (`core/sound_design.py`, `services/editor.py`, `services/director.py`, `services/review.py`)**:
  - Added deterministic procedural 48 kHz stereo WAV SFX synthesis (`whoosh`, `swoosh`, `film_burn`, `impact`, `pop`, `click`, `riser`, `ambient_warm`), beat-aligned SFX cue planning, dialogue EQ polish, optional denoise, sidechain music ducking, and `-14 LUFS` `loudnorm` mastering.
  - Enforced `music_policy="original_only"` and campaign audio rules in `EditingDirector.apply_sound_guardrails` and `ReviewService`.
- **Upgraded Dual Renderer Visual Parity (`graphics/frames.cjs`, `core/graphics_timeline.py`, `services/editor.py`)**:
  - Removed the uniform `#131821ed` dark caption pill in Chrome `frames.cjs` across editorial presets; added genuine style-specific CSS (`luxury_editorial` tapered gradient underline, mixed serif lead/centerpiece hierarchy, clean drop shadows, HUD box reserved strictly for `gaming`), macOS Devanagari font fallback (`Kohinoor Devanagari`), `strict_qc` orphan-line guard, and opt-in `caption_position` face-avoidance inside `_render`.
- **Automated Visual & Technical QC (`services/qc.py`, `POST /api/clips/{id}/qc`)**:
  - Checks real video/audio streams, aspect ratio geometry, A/V endpoint skew, audio RMS/clipping, abrupt mid-word trims, IG/YT/TikTok safe zones, OpenCV face-caption overlap, luminance contrast ratio, missing hooks, and excessive FX without fabricating numeric confidence scores.
- **CapCut-Style Timeline, Undo/Redo & Natural-Language Assistant (`services/nl_editor.py`, `services/review.py`, `ClipTimelineWorkspace.tsx`)**:
  - Added `GET /api/clips/{id}/waveform` returning normalized RMS waveform peaks + planned SFX cues + keep segments, `GET /api/sources/{id}/video` for Original vs Edited comparison, and persisted non-destructive `_history` snapshots backing `POST /api/clips/{id}/undo` and `POST /api/clips/{id}/redo`.
  - Built `$0` validated Natural-Language Editing (`POST /api/clips/{id}/nl-edit`) with preview, campaign guardrail checks, confirm/apply, undo support, and explicit refusal of unsupported requests.
- **Simple Mode Default, Style Gallery & Campaign/Earnings Clarity (`Layout.tsx`, `App.tsx`, `StyleStudioPanel.tsx`, `EditorReviewPage.tsx`, `OverviewPage.tsx`, `AnalyticsPage.tsx`, `DistributionPage.tsx`)**:
  - Set **Simple Mode** as default (`6-step` guided workflow bar + Daily Recommended Next Step from `GET /api/campaigns/daily-brief` + progressive disclosure of technical settings), keeping full **Advanced Mode** accessible with one toggle (including `editorial` vs `browser` renderer selector).
  - Upgraded **Style Studio** into a **Visual Style Gallery** with real pre-rendered Before/After MP4 comparisons (`/api/system/sample-preview/{key}`), Favorites, Recommended badges, and sound design sliders.
  - Separated **Potential / Submitted / Approved / Paid** earnings cleanly in `AnalyticsPage` (`GET /api/analytics/summary`) and surfaced honest credential readiness (`GET /api/distribution/account-status`).

## 3. Actual Verification & Test Results

- **Complete Backend Regression Suite**: `.venv/bin/pytest -v` -> **`81 passed in 205.22 s`** (`0` failures, `0` skips; covers Phase 1–2G, Codex Editing Engine, Aesthetic Upgrade, Sound & QC, NL Assistant & Undo/Redo, plus Reference Style DNA, Single-Word Captions, Smart Podcast Director, and Vox Editorial Graphics).
- **Reference-Driven Editing Upgrade & Benchmarks**: Documented in `REFERENCE_EDITING_RESEARCH.md`, including LMG Clip #9 Versions A/B/C and side-by-side renders under `samples/`.
- **Frontend Production Build**: `cd frontend && npx tsc --noEmit && npm run build` -> **Succeeded (`1.53 s`)**.
- **Isolated E2E & Dual-Renderer Verification (`127.0.0.1:8759`)**: Rendered `luxury_editorial` in both `editorial` and `browser` (`graphics_warning=null`, `h264_videotoolbox`), visually inspected extracted comparison frames and Playwright Chrome screenshots across Simple Mode, Timeline/NL/QC/Undo, Style Sample Video Gallery, Advanced Mode, honest Distribution status, and separated Analytics (`console_errors=[]`).

## 4. Known Limitations & Remaining Blockers

1. **Real Multi-Guest Long-Form Creator Footage**: Real podcast/gaming recordings with noisy room acoustics, overlapping crosstalk, or Hinglish code-switching on user campaigns still remain for creator acceptance testing — current E2E media checks used authorized synthetic speech/portrait/testsrc fixtures alongside existing `samples/*.mp4` renders.
2. **External Social & Marketplace Credentials**: Official YouTube/TikTok/Instagram upload endpoints and authenticated partner feeds refuse to simulate success without real OAuth tokens configured in the System Vault.
3. **Optional Browser Renderer Caveat**: `browser` (`graphics/frames.cjs`) renders cleanly without the dark box on standard Latin/Devanagari strings when local Chrome and fonts exist, and remains selectable under Advanced Mode while fast `editorial` remains the tested M1 default.

## 5. Third-Party Attributions

- Reference research notes and MIT notices are maintained in `third_party/editing-references/README.md` (`LumReels` `a400f55`, `AskEditor` `e20000b`, and `playwright-core` Apache-2.0 runtime notice).
- Embedded typography fonts under `assets/fonts/` carry their SIL OFL 1.1 licences.

## Intelligent director development

Base 646a58f. Initial LMG review confirmed that the comparison removes the rotating sponsor strip. The director schedules an opposite-speaker reaction at 42% of long holds, even without a listener reaction. Reference analysis assigns single-word captions from cut frequency and assumes audio effects from a preset. The editorial caption cursor can retain the preceding word for 120 ms beyond its end. Current priorities are source-grounded selection, reference evidence and preserving the source frame when attribution or speaker identity is uncertain.

### Studio Podcast and reference inspection

The production camera planner used scheduled reactions. It now samples whole-frame and, for wide studio cameras, half-frame landmarks. Voiced mouth motion supports closeups and uncertain windows retain both guests. The flagship preserves the detected sponsor strip and samples the composed picture to choose caption lanes. An entry-to-folder diagram replaces the earlier decorative echo. The first phone-size review caught captions over shirt lettering and led to a second render. The local Samsung product reference has product titles and several camera changes. Its cut frequency provides no evidence for single-word speech captions.

### Handover Recovery & Production Wiring

- **Recovered & Completed Branch (`codex/intelligent-editing-director`)**: Committed Codex's uncommitted `EditorialEvent` / `editorial_plan` timeline remapping (`core/graphics_timeline.py`, `services/editor.py`) and regression tests (`backend/tests/test_reference_director_vox.py`), removed silent reliance on `/tmp/clipflow-director/model-runtime` by installing `transformers==5.27.1` directly in `.venv` (`pip check` clean, verified offline `all-MiniLM-L6-v2` embeddings + deterministic fallback), and updated `pyproject.toml`.
- **Full Application & Autopilot Wiring**:
  - Added flagship **Studio Podcast** (`studio_podcast`) card first in Style Studio (`StyleStudioPanel.tsx`), wired `"studio_podcast"` live sample preview (`samples/after_studio_podcast.mp4` in `api/system.py`), added Style DNA Reference Analyzer UI under Style Studio's Advanced drawer (`api/client.ts` -> `/api/templates/analyze-reference`), and synced crop tracking mode in `EditorReviewPage.tsx`.
  - Updated `EditingDirector.direct_clip` (`services/director.py`), `AutopilotService` (`services/autopilot.py`), `EditorService.create_clip_from_moment`, and `render_preview_frame` so normal Autopilot podcast runs and live UI previews use `studio_podcast`, `auto_podcast_director`, `compose_podcast`, and `shade_behind_glyphs`, while preserving browser parity in `graphics/frames.cjs`.
- **Verified Evaluation & Regression Status**:
  - `.venv/bin/pytest backend/tests -v` -> **`88 passed in 141.20 s`** (`0` failures, `0` skips).
  - Frontend TypeScript & Vite build (`tsc --noEmit && npm run build`) -> **succeeded in `934 ms`** (`dist/assets/index-B59_aNKB.js`).
  - Visual inspection confirmed frame-level parity between `hero-final.mp4` (`1080x1920`, `18.8 MB`), `phone-preview.mp4` (`360x640`, `3.5 MB`), and `hero-browser.mp4` (`540x960`, `8.0 MB`), plus preserved bottom `DELL`/`RAZER` brand strips and `Folder structure` explainer graphic. Side-by-side comparison and evaluation artifacts are stored locally under `data/director-evaluation/` (excluded from public Git).
  - **Known Limitations**: In `reference_observations.py`, Tesseract OCR detected dark-text craft-paper cards (`Version C`) inconsistently compared to clean white-on-dark single-word captions (`Version A`/`B`); multi-word/fast movement frames on patterned chest tees still show occasional upper print proximity even with glyph halation (`shade_behind_glyphs`).


## Professional editing overhaul

Forked the Ronaldo lab at `c02223f` into `codex/professional-editing-overhaul`. The worktree review uses a snapshot of the lab database and existing transcript and scene caches. Implemented per-camera portrait locking, a deliberate wide matte, bold single-word captions on an optical baseline, title reveal and opacity tracks, and a graphic for the amount and term of an offer. See [the visual review](PROFESSIONAL_EDITING_REVIEW.md) for timecoded comparisons and open items. Local video exports live in `data/pro-review`. The branch is for review before any production merge.

### Reference-led follow-up

The user rejected the first overhaul exports. Reviewed the original Short and the two priority tutorials in the browser, then implemented a short offer insert with separate paper, moving camera and text layers, a baseline caption matte and a wipe timed to the source cut. The short benchmark is available through the render script’s `reference-offer` passage. See [the timestamped reference notes](REFERENCE_LIBRARY_REVIEW.md). Review artifacts are local under `data/reference-cut`.

### Full-motion Ronaldo cut

The next revision is an original motion graphics sequence for the same authorized offer audio. The source interview’s picture is never mapped into the render. The sequence uses a type-led opening, a perspective-warped contract, a tactical pitch, timed reaction typography and a closing animation with a short hold after the last spoken word. The locally generated exports are under `data/reference-cut/offer-motion*.mp4`.

Run it with `PYTHONPATH=backend python scripts/render_offer_motion.py <authorized-matching-mp4> <matching-clipflow-json> <output-mp4>`. The scene timings are authored for this excerpt. The script does not change Style Studio defaults.

### Dialogue-driven 3D follow-up

The second all-motion pass runs on a local Three.js stage. A perspective camera moves past the contract, pitch, reaction objects and audience rings. World objects occlude each other and the camera samples a short shutter interval during fast moves. Captions are composited separately and remain sharp. The director reads the existing ClipFlow word clock to place the amount, term, clustered reaction, motive and payoff. A first held-out test triggered the reaction treatment on a grief passage. The revised rule requires a grounded offer and adjacent, closely spaced reactions. Unknown topics receive only grounded text anchors and restrained visuals.

Run `npm ci --prefix graphics`, then use `PYTHONPATH=backend python scripts/render_dialogue_depth.py <authorized-dialogue-mp4> <matching-clipflow-json> <output-mp4> --attribution 'Source credit'`. The worker serves only trusted local files to sandboxed Chromium. Audio is muxed outside the browser. This is an optional render script and does not route production projects automatically. Three.js is distributed under its MIT license. [Three.js license](https://github.com/mrdoob/three.js/blob/dev/LICENSE)

The reference-led choices were the independent typography and picture layers observed in the two tutorials, and time-seekable scene playback from the HyperFrames implementation. See [the reference notes](REFERENCE_LIBRARY_REVIEW.md) for timestamped observations. The new 3D frames and comparisons remain under `data/reference-cut`. The held-out render test sampled real dialogue from the grief passage. Cross-domain scene selection and auditory review remain open.

### People-first follow-up

The user clarified that graphics should support live interview footage. A source-clock reframe keeps both people readable during the observed wide shot, and the offer graphic animates below them and clears before the reply. See [the podcast and link-to-shorts research](LINK_TO_SHORTS_RESEARCH.md). The `person-led-offer` passage renders through ClipFlow's normal editor. The resulting footage remains local under `data/person-led`.

## Universal Creative Editor

Worktree and branch `codex/universal-creative-editor` started from Antigravity's clean `4335774` checkout. Commit `f5c9c0c` introduced the source-native creative planner and export API, separated category evidence from visual cadence, and normalized English transcription hints. The original workspace, film, SQLite database and prior exports were preserved. The podcast run used a separate database snapshot and existing English transcript. No footage was uploaded or committed.

The checkpoints produced a 29.11 s film draft and a 24.02 s 1080p final, a 32.17 s LMG captioned podcast draft with a 360×640 preview, and a 10.53 s product holdout. Local artifacts are under `data/universal/` in the worktree. Start review with `film-final-1080p.mp4`. Matching plan JSON and time-ordered frame sheets are alongside the exports. The cinematic concept and source windows were editor-authored. The reusable service detects shot-change candidates and assembles the approved source ranges without transcription. See [the independent audit and API instructions](UNIVERSAL_EDITING_AUDIT.md) and [hardware measurements](BENCHMARK_REPORT.md).

Follow-up priorities are to validate audio and artistic pacing in playback, trace the discrepancy between planned LMG close-ups and the rendered stack, and add meaningful visual evidence to film shot selection. Explicit verification on gaming and documentary footage remains open. Keep the work separate from production until reviewed.

Stable regression checkpoint on the M1: `124 passed in 164.23 s` with outbound model/download access disabled. The new suite includes real FFmpeg assembly through the registered source API, pixel verification on both sides of a source gap, explicit English routing aliases, and campaign-source rejection. The cinematic and product benchmarks ran the same planner and renderer services on authorized local files.

### Dialogue-led Elvis trailer

The separate trailer operation is available at `POST /api/sources/{id}/trailer-plan` and `POST /api/sources/{id}/trailer-render`. It uses the existing GraphicsTimeline with explicit sequencing, approved music-relative snap points, source dialogue with timed ducking, procedural sound accents and an output-clock typography pass. The M1 finished the 59.810-second final trailer in 62.60 seconds. The draft and final, reference scouting frames, a local transcription of the final mix and both edit plans are under ignored `data/trailer/`. Start with `hollywood-trailer-1080p.mp4`. See [the trailer study, API workflow and evidence](TRAILER_EDITING.md).

Trailer regression checkpoint on the M1: `127 passed in 279.53 s`. The trailer integration test exercises the registered-source HTTP endpoints, time-reordered picture, motion-title pixels and a measured dialogue-to-music ratio on a real FFmpeg export.

### Babylon reference recut

The user rejected the earlier trailer and supplied the Happy Summer Films *Babylon* edit. The new 43.168-second *In the Picture* cut starts with Sharon's introduction and makes the agent's dialogue change the meaning of the TV and mirror shots. The engine now supports a separate output-clock source sound cue with optional music ducking, and lower-left title placement. The revised local export and plan live in `data/trailer/seeing/`. The [reference study](TRAILER_EDITING.md#happy-summer-films-reference-and-recut) records the playback observations and what changed in the cut.

Focused verification after the final revision passed all 12 trailer and creative montage tests. The rendered pixels confirm that lower-left type leaves the other half of the picture clear, and the audio test measures a separate source-sound cue after dialogue ends.

### Trailer follow-up · music breaks
The continuous bed kept music underneath lines that needed a full stop. Added up to three ordered returns from the same authorized recording. Each phrase has its own attack, release and dialogue attenuation. Planning offsets detected accents to the output clock and keeps cuts in a pause away from nearby transients. A real FFmpeg fixture checks the decoded silence, attack and frequency on both sides of a break. The trailer and universal creative suites passed 13 tests. The story cut is still under review.

### Trailer follow-up · portrait montage and title

The later part of the rejected *In the Picture* repeatedly returned to a dark auditorium while the music was building. In *Don't You Forget It*, Rick's self-doubt and the child's appraisal frame the same performance. The new cut keeps the camera on Rick as the recording drops away. Three pairs of sunglasses bring the performers into one frame during the return. The last shot carries a two-part title.

The normal trailer planner and renderer support a measured midtone adjustment, a staggered two-line credit and up to two side portraits. The portrait inserts are prepared serially, then composited on the output frame clock. The request supplies the editorial choices, including where to crop. All media stays local.

For review, the first 540p draft exposed a jump on the porch, stray source cuts and a repeated party passage. The first 1080p pass exposed an accidental source credit around 48.30 s. The corrected recipe moves the traffic shot to 111.00 s in the source. The local plan and previous passes remain under `data/trailer/callback/`. The trailer and universal creative suites passed 13 tests, including a frame-by-frame check of independently timed left and right panels in an actual encoded fixture.

### After Hours · optical transitions and stereo Foley

The preceding portrait version finished its full regression run with 128 passing tests. The next cut keeps its approved story structure and adds reusable transition windows, stereo layering and individual portrait brightness control through the trailer API. The new 1080p local review file is `data/trailer/encore/dont-you-forget-it-after-hours-1080p.mp4`. Its editable request lives alongside it in the plan JSON. The prior version stays in `data/trailer/callback/`. No media was added to Git.

For this revision 14 focused tests passed in 16.23 seconds, including a real rendered test of the film pull, light exposure, isolated channels and overlap. The earlier full-suite result predates these FX changes. Review covered complete-stream decoding, levels, selected frame sequences around each effect, and comparison against the earlier dialogue and music return. The cut design and timing are authored. Direct listening and user approval of this version remain open. See TRAILER_EDITING.md for measurements and usage.

### Four-hit recut

Replaced the transition after the sung phrase with four action inserts. The final picture changes on frames 722, 729, 737 and 744 at 23.976 fps. The full 61.103-second local cut and an 11.18-second preview are in `data/trailer/encore/` as `dont-you-forget-it-four-hits-1080p.mp4` and `come-true-preview.mp4`. The previous version is untouched. The rendered audio was checked against the earlier mix. The windowed bass levels rose on each cut. The full mix measured −15.1 LUFS and −1.7 dBTP. Listening and artistic acceptance remain open.

A trailer shot can now opt into `beat_hit_db` from −24 to −6 dB. The planner checks for a nearby high-frequency attack within the selected score phrase and records the drum on the resolved picture frame. Only these shots allow a minimum duration of 0.25 seconds. The source choices and intended rhythm are authored. The trailer and creative suites passed 16 focused tests, including an actual four-cut encode, frame and audio checks, plus a silence fallback. The earlier 128-test checkpoint predates the sound and optical changes.
