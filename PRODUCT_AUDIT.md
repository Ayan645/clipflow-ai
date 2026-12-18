# ClipFlow AI — Phase 2 Final Product & QA Audit

**Repository Branch:** `phase2/production-revenue-optimization`  
**Target Workstation:** Apple MacBook Air M1 (`arm64`, macOS, `8.0 GB` unified RAM, `h264_videotoolbox`, `mlx_whisper`)  
**Default Creator Configuration:** India (`creator_country="IN"`), `audience_country="GLOBAL"`, `max_concurrent_jobs=1`, `cache_max_gb=6.0`, `daily_api_spend_limit_usd=2.0`

---

## 1. Capability Classification Matrix

| Capability / Module | Implementation Status | Verified Scope | Evidence & Conditions |
|---|---|---|---|
| **Geography Separation (`IN` / `GLOBAL`)** | **Implemented** | **Tested** | `config.py`, `campaigns.py`, `test_phase2a_fixes.py`, `test_phase2g_compliance_and_recovery.py`; verified blocking `US` runtime against `IN`-only campaigns while keeping India creators eligible for `GLOBAL`/`US` viewer campaigns. |
| **Daily Opportunities & Marketplace Autopilot** | **Implemented** | **Tested (Parsing + Open Index); Unverified (Private/Auth APIs)** | `campaigns.py` (`evaluate_campaign_metrics`, `parse_assisted_brief`, `sync_open_index`) + `DailyOpportunitiesPage.tsx`. Assisted brief parser verified via unit tests and live UI (`$82.48/hr risk-adj` Musubi brief). External authenticated partner feeds and live ClippingAlpha remote fetches are network/credential dependent (`httpx` mocked in CI). |
| **Local Ingestion, SHA-256 Dedup & Rights Ledger** | **Implemented** | **Tested** | `ingestion.py`, `autopilot.py`; verified duplicate suppression (`0.0014 s`), allowed-campaign scope enforcement, and refusal of unverified rights. |
| **Multilingual Local Transcription (`mlx_whisper`)** | **Implemented** | **Tested (English TTS); Partial (`hi`/`hi-en` unit tested)** | `transcription.py` defaults to multilingual `mlx-community/whisper-small-mlx`, caches JSON (`_v3_`), preserves silent source clocks, and avoids Devanagari tofu glyphs on macOS (`Kohinoor.ttc`). Real Hindi/Hinglish noisy creator audio remains to be benchmarked by the user. |
| **Full-Transcript Moment Detection & Cost Guard** | **Implemented** | **Tested (Heuristic live; Gemini mocked)** | `moments.py` processes transcripts across overlapping windows (overcoming the legacy `48,000`-char slice), logs `ApiUsageLog` costs, and enforces `daily_api_spend_limit_usd` + `max_gemini_calls_per_source`. Live paid Gemini API latency/cost on multi-hour podcasts requires a real `gemini_api_key`. |
| **Video Editor, Presets, Split-Screen, B-Roll & HDR->SDR** | **Implemented** | **Tested on Synthetic & Rendered M1 Samples** | `editor.py`, `samples/*.mp4`: `1080x1920` `bt709` VideoToolbox H.264, `hable` PQ HDR-to-SDR tone-mapping, smooth cosine crop easing, 8 presets (podcast split-screen, business clean, tech B-roll, interview, entertainment), IG/YT safe zones, 12 ms `afade` audio transitions, and `540x960` draft previews. Synthetic portraits/TTS test pipeline correctness—not real human editorial taste or multi-person room audio overlap. |
| **14-Step Autopilot, Batch Actions & Review Inbox** | **Implemented** | **Tested** | `autopilot.py`, `IngestionMomentsPage.tsx`, `EditorReviewPage.tsx`: ingest -> transcribe -> detect moments -> draft render -> metadata -> Review Inbox (`J/K/Space/V/R/A/X`, multi-select batch final render/validate/approve/prepare submissions). Never auto-approves clips. |
| **Compliance & Explicit Approval Gates** | **Implemented** | **Tested** | `review.py`, `distribution.py`, `autopilot.py`: strictly blocks unapproved, `draft`, wrong-aspect, missing-file, wrong-geo, or expired/unattested clips across approval, distribution jobs, manual submissions (`POST/PATCH /api/distribution/submissions`), `record-url`, and batch `prepare_submissions`. |
| **Distribution & Manual Campaign Submission Queue** | **Implemented** | **Tested (Manual Export + Auth Failure); Unverified (Live Social APIs)** | `distribution.py`, `DistributionPage.tsx`: builds ZIP export bundles (`clip + SRT + VTT + post_copy.txt + metadata.json`) and tracks submission portal checklists cleanly. Refuses fake uploads when OAuth keys are missing. Live YouTube/TikTok/Instagram uploads remain unverified without platform OAuth tokens. |
| **Earnings Intelligence & Observed Feedback Loop** | **Implemented** | **Tested (Synthetic Fixtures)** | `analytics.py`, `AnalyticsPage.tsx`: separates raw vs eligible views, incorporates fixed clip pay + CPM + caps + platform fees + API costs (`net_after_api_usd`), tracks watch duration, retention %, rejection reasons, per-social-account ROI, and recalibrates campaign rankings (`apply_observed_learning`). Actual USD/INR payout realization depends on live campaign activity. |
| **8 GB M1 Optimization, Quota Eviction & Crash Recovery** | **Implemented** | **Tested** | `hardware.py`, `maintenance.py`, `queue.py`, `container.py`: live 2-frame encoder probing (`h264_videotoolbox`), `recommended_max_concurrent_jobs=1`, `gc.collect()` post-render, LRU eviction of drafts/WAV/scenes under `cache_max_gb` (never final MP4s or transcripts), `.clipflow-*` cleanup, and startup recovery of interrupted `rendering`, `publishing`, and `running` SQLite records across restarts. |

---

## 2. Independent Verification & Defect Resolution Log

1. **Pre-2G Codex/Follow-Up Audit Fixes Verified & Integrated** ([AUDIT_REPORT.md](AUDIT_REPORT.md)):
   - Verified pre-check of source `allowed_campaign_ids` before Autopilot transcription/analysis.
   - Verified moment selection scopes strictly to `created_moment_ids` from the active run rather than falling back to unrelated prior candidates.
   - Verified `compute_payout_breakdown` counts per-clip `fixed_pay_usd` once before caps and fees even when view CPM thresholds are unmet.
2. **Phase 2G Read-Only Code Audit & Hardening Fixes**:
   - **High — Submission Gate Bypass (`distribution.py`)**: `create_or_update_submission` did not validate `review_status == "approved"`, `render_status == "rendered"`, `render_quality != "draft"`, file presence, or active compliance. Patched via shared `_assert_clip_publish_ready` (while preserving post-submission `rejected`/`withdrawn` audit logging).
   - **Medium — Manual URL & Batch Preparation Bypass (`distribution.py`, `autopilot.py`)**: `record_manual_published_url` allowed `"blocked"`/`"failed"` jobs or invalidated clips to be marked published, and `prepare_submissions` skipped compliance re-validation and file existence checks. Both now enforce `_assert_clip_publish_ready`.
   - **Low — HTTP Header Spread Order (`frontend/src/api/client.ts`)**: Reordered `...init` before merged `headers` so custom headers preserve default `Content-Type: application/json`.
3. **Phase 2G Live Browser QA (`dde5c16f`, `inherit`) & Headless Chrome Playwright Verification**:
   - Exercised all 8 UI pages end-to-end on isolated live FastAPI + SPA (`http://127.0.0.1:8742`, `IN` creator domicile) with zero browser console errors and zero unintended `4xx/5xx` responses across live tests.
   - **QA Defect Caught & Fixed — Assisted Brief Parser (`campaigns.py`)**: Labeled single-line pipe briefs (`Title: ... | Marketplace: Musubi | CPM: $2.50 | Fixed: $15 | Creator Country: IN | ...`) initially misparsed as `$0.00 CPM` (`cpm_usd` unverified) and defaulted to `content_rewards`/`GLOBAL`. Fixed label-prefixed USD/INR CPM, Fixed Pay, Title, Marketplace, Creator/Audience country code extraction, and verified via both pytest (`test_assisted_brief_parser_extracts_labeled_pipe_and_inr_fields`) and live Playwright UI re-test (`Net $2.50 CPM + $15.00 fixed`, `$82.48/hr risk-adj`).
   - **Minor UX Polish (`DistributionPage.tsx`)**: Updated `Save URL` action notice so stale job-creation banners clear immediately.
   - **Live Clip & Persistence Inspection**: Extracted frames from rendered `clip_2.mp4` (`1080x1920`, `30 fps`, `bt709`, `13.90s`, `-16.3 dB` mean / `-3.1 dB` max audio), verified visible gold-highlighted safe-zone subtitles, verified `<video>` `readyState === 4` in Playwright after full server restart, and verified SQLite state persistence alongside simulated crash recovery of interrupted `Clip #1` (`rendering` -> `failed` / `pending_review`).

---

## 3. Known Limitations & Unresolved Priorities

1. **Style Studio preview fidelity.** The JPEG follows silence removal, subtitle timing, the hook window and campaign overlay permissions. It still uses approximate crop positions for automatic tracking. Review the rendered MP4 for final framing, B-roll and motion.
2. **Real-World Creator Footage Validation**: Static geometric portraits, synthetic B-roll cutaways, and macOS TTS verify sync, color tags, typography, and memory bounds, but do not prove visual speaker-switching accuracy on multi-guest noisy podcasts or Hindi/Hinglish code-mixed conversational Whisper word alignment.
3. **Live External Integrations**: Real YouTube/TikTok/Instagram uploads, authenticated partner feeds, live Gemini 2.5 Flash extraction on long videos, and live marketplace submission portals (`Whop`, `Vyro`, `Musubi`, `ClipGrow`, `Clipster`) remain unverified until creator credentials and approved accounts are connected.
4. **Editorial Judgment Still Requires Human Review**: Virality/hook scores (`moments.py`) remain heuristics/estimates (`score_is_estimate = true`), so human review of hooks, context, disclosure placement, and campaign terms remains mandatory before uploading.

---

## 4. Aesthetic & Editing Quality Upgrade Audit Summary

| Capability | Status | Verified Scope | Evidence & Honest Caveats |
|---|---|---|---|
| **Typography & 10 Signature Subtitle Presets** (`core/typography.py`, `assets/fonts/*`) | **Implemented** | **Tested & Visually Inspected** | SIL OFL 1.1 variable/display fonts (`Inter`, `Manrope`, `Montserrat`, `DM Sans`, `Playfair Display`, `Cormorant Garamond`, `Bebas Neue` + Devanagari fallback). Rendered all 10 presets + visual PNG frame inspection caught and resolved underline descender offsets, line centering around canvas midpoint, and pale lime contrast. |
| **Procedural Optical Film Effects & `.cube` LUTs** (`core/effects.py`) | **Implemented** | **Tested & Visually Inspected** | `16mm`/`35mm` grain, quarter-res halation/bloom, analog light leaks, meaningful-beat film burns, gate weave, chromatic aberration, vignette, motion blur, fades, built-in color grades, and `1D`/`3D` `.cube` LUT parser. `preserve_original_edit=True` verified byte-identical pass-through. |
| **Opening Hook Engine** (`typography.py`, `editor.py`) | **Implemented** | **Tested & Visually Inspected** | Renders animated headlines, feathered top gradient title cards, and gaming seam hooks into `[0..hook_duration_sec]` directly on video. |
| **Content-Aware Editing Director & Campaign Guardrails** (`services/director.py`, `review.py`) | **Implemented** | **Unit Tested + Enforced at Render** | Auto-preserves rapid-cut letterboxed promotional videos; disables B-roll, filters, or overlays when campaign rules (`footage_rules`, `editing_rules`, `overlay_logo_allowed`) forbid them. |
| **Gaming VOD Layout & Streamer Reaction Scoring** (`editor.py`, `moments.py`) | **Implemented** | **Tested on Synthetic VOD Fixtures** | WAV crest/burst reaction scoring (`analyze_audio_dynamics`), corner webcam detection, `34%/66%` facecam+gameplay vertical stack. Synthetic HUD fixtures prove geometry & sync—real cluttered game streams remain to be validated on actual game recordings. |
| **Visual Style Studio & Long-Form Filters** (`StyleStudioPanel.tsx`, `DailyOpportunitiesPage.tsx`) | **Implemented** | **API Tested + Production Built (`vite build`)** | Live `23–116 ms` single-frame JPEG preview endpoint (`POST /api/clips/{id}/preview-frame`), expandable FX drawer, save custom preset, batch `apply_template`, and long-form opportunity filters (`podcast`, `streamer_vod`, `interview`, `gaming`, `youtube_longform`, `storytelling`). |


## December 10 follow-up

The Autopilot retry regression now interrupts the checkpoint write itself, checks that the clip insert rolled back, and retries a failure during the second render. The preview regressions decode real JPEGs to check silent frames and verify that trimming a silent gap shifts the visible scene cut. The frontend cancels superseded frame requests and releases preview object URLs when replaced or unmounted.

---

## 5. Codex Handover & Production Integration Audit (`antigravity/production-integration`)

| Capability / Module | Status | Verified Scope | Honest Caveats |
|---|---|---|---|
| **Codex Engine Recovery & MLX Block Resume** | **Integrated** | **79/79 Pytest Passed + Recovered Logs** | Merged `codex/editing-engine-upgrade` (`e5a63ab`) without discarding `phase2` (`8a451c2`). Recovered 1h dense speech MLX benchmark (`551.182s` cold / `0.242s` resume, `387.2 MiB` RSS). |
| **Procedural Sound Design & Audio Guardrails** | **Implemented** | **Unit + FFmpeg Render Tested** | 48 kHz NumPy DSP WAV SFX (`whoosh`, `swoosh`, `film_burn`, etc.), sidechain music ducking, `-14 LUFS` `loudnorm`, strict `original_only` campaign blocking. |
| **Browser Motion Graphics & Dual-Renderer Parity** | **Upgraded** | **Rendered + Visually Inspected Frame** | Removed forced dark `#131821ed` box in `graphics/frames.cjs` across editorial styles; Devanagari fallback added; fast `editorial` remains default while `browser` is selectable in Advanced Mode. |
| **Simple Mode UI, Style Gallery & CapCut Timeline** | **Implemented** | **Vite Built (`1.53s`) + Playwright Chrome E2E (`0` errors)** | Simple Mode default with 6-step bar & `Daily Recommended Next Step`; real sample Before/After video players; waveform/hook/caption tracks; inline word edit; Original vs Edited comparison. |
| **Natural-Language Editing & Undo/Redo Stack** | **Implemented** | **Pytest + Live Browser Verified** | `$0` deterministic NL command interpreter with preview/confirm, undo/redo snapshots persisted cleanly in SQLite, campaign guardrail enforcement, and unsupported request refusal. |
| **Automated QC & Honest Connection Readiness** | **Implemented** | **Pytest + Live UI Verified** | `POST /api/clips/{id}/qc` checks geometry, A/V skew, audio RMS/clipping, word-boundary trims, safe zones, face overlap, and WCAG contrast without fake confidence scores. `GET /api/distribution/account-status` reports exact vault status cleanly. |
