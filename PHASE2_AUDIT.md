# ClipFlow AI — Phase 2 Baseline Audit Verification

Reviewed on `phase2/production-revenue-optimization` (branched from `4c36028`) against `AUDIT_REPORT.md` and independent code inspection.

## Verification of Prior Audit Findings (`AUDIT_REPORT.md`)

| Prior Finding | Current Status | Verification Notes |
|---|---|---|
| Duplicate external distribution actions | **Resolved** | `distribution.py` claims `scheduled -> publishing` inside `BEGIN IMMEDIATE` and blocks automatic replay on non-`scheduled` jobs. |
| Stale media & approval invalidation | **Resolved** | `review.py` invalidates `render_status`, `output_video_path`, `captions_override_json`, and `review_status` on structural/metadata edits; scheduled jobs re-run `validate_compliance`. |
| Source scope check on unassigned clips | **Resolved** | `review.py` rejects clips when `allowed_campaign_ids` is non-empty and `campaign_id` is absent or unmatched. |
| Feed bearer token leak & browser origin | **Resolved** | `campaigns.py` requires `CLIPFLOW_AUTHENTICATED_FEED_URL` HTTPS exact match; `main.py` enforces `TrustedHostMiddleware` + `Origin` check on mutating methods. |
| Dev dependency vulnerabilities | **Resolved** | `frontend/package.json` and `package-lock.json` updated (`vite` 6.4.6); `npm run build` passes cleanly. |
| Render pipe deadlocks & orphan temp files | **Resolved** | `editor.py` redirects FFmpeg stderr to `TemporaryFile`, closes streams in `ExitStack`, uses `staged_file`, and `container.py` cleans `.clipflow-*` on startup. |
| Subtitle strip memory retention | **Resolved** | `editor.py` retains only the active `(chunk, word)` strip in `sub_cache`. |
| Multi-platform views & cash realization | **Resolved** | `analytics.py` sums latest snapshots per platform and calculates `realized_usd` from `paid_usd` rather than unpaid approvals. |
| Long-audio WAV chunking | **Resolved** | `transcription.py` chunks audio into 120s windows on quiet boundaries and skips all-zero blocks. |
| Single-worker file lock & DB locking | **Resolved** | `container.py` acquires `.worker.lock` (`filelock`); `database.py` supports `BEGIN IMMEDIATE` and schema column backfill. |

## Confirmed Remaining Issues Addressed in Phase 2A

1. **Creator vs Audience Geography (`config.py`, `campaigns.py`, `models.py`)**: `user_country` defaults to `"US"` and conflates creator eligibility with audience geography.
2. **Transcript Truncation (`moments.py`)**: `_analyze_with_gemini` slices `joined_transcript[:48000]`, skipping speech beyond 48k characters and lacking overlapping windows or spend limits.
3. **Encoder Probing (`hardware.py`)**: `_probe_ffmpeg` only inspects `ffmpeg -encoders` text output rather than verifying actual runtime encoding capability with fallback.
4. **Stepped Crop Positioning (`editor.py`)**: `_render` indexes nearest `cx_samples[round(t_out / cx_dt)]` rather than smoothly interpolating frame-by-frame, and speaker tracking relies on coarse horizontal buckets without audio-activity weighting.
5. **English-Only Whisper Default (`config.py`, `transcription.py`)**: Defaults to `whisper-small.en` instead of multilingual models supporting Hindi (`hi`) and Hinglish (`hi-en`).
6. **HDR-to-SDR & Color Metadata (`ingestion.py`, `editor.py`, `hardware.py`)**: `probe_media` omits color transfer/primaries/matrix; renders do not tone-map PQ/HLG HDR inputs or explicitly tag BT.709 SDR output.
7. **Platform Safe Zones (`editor.py`)**: Top disclosure sits at `y=44px` (overlapping IG Reels/YT Shorts top UI) and caption wrapping does not guard the right-side social action bar (`x > 920px`) or bottom UI chrome.
8. **Silence Boundary Clicks (`editor.py`)**: `atrim` + `concat` joins cut segments without micro-fades (`afade`), risking waveform discontinuities/clicks at cuts.
9. **Unknown Compliance Rules (`review.py`, `campaigns.py`)**: Unverified campaign terms, `music_policy`, `watermark_allowed`, and free-text rules are not surfaced as explicit unverified/manual-check requirements and allow silent auto-pass.
10. **Missing `BENCHMARK_REPORT.md`**: Referenced in `AUDIT_REPORT.md` but absent from the repository.
