# ClipFlow AI

Turn a long recording into a short vertical video you can review before publishing. ClipFlow finds candidate moments, reframes the picture, adds timed captions and packages approved edits with their posting metadata.

**Beta** · Python 3.11–3.13 · FastAPI · React + TypeScript · SQLite · FFmpeg

[Install](#installation) · [Run locally](#running-locally) · [Developer packages](packages/README.md) · [Editing roadmap](docs/ROADMAP.md) · [Architecture](ARCHITECTURE.md) · [Contributing](CONTRIBUTING.md)

## First edit

1. Start the app and import a recording you have permission to edit. Record the rights holder and any campaign restrictions.
2. Transcribe the recording and run moment detection. Check the suggested opening and ending against the source.
3. Create a draft, review the portrait crop and captions, then render again after changes.
4. Watch the rendered file with sound. Validate the campaign requirements, approve the reviewed cut and export the bundle.

You can try the local workflow without publishing credentials. The first transcription may download model weights. Cloud analysis and publishing use external services when configured.

The editing roadmap tracks improvements under development. It separates the behavior available on `main` from experiments that still need playback review.

---

## Core Architecture & Modules

1. **Campaign Intelligence & Daily Opportunities (`/api/campaigns`, `/api/campaigns/opportunities`)**
   - Separates **creator domicile** (`creator_country="IN"` default) from **audience geography** (`audience_country="GLOBAL"`), preventing false blocks on international viewer bounties.
   - Multi-factor ranking by **risk-adjusted net revenue per human hour** (net CPM, fixed pay per clip, minimum qualifying views, approval probability, budget runway, and production difficulty).
   - Supports manual entry, public URL import, **Assisted Brief Import** (`POST /api/campaigns/import-assisted`, parsing Whop Content Rewards, Musubi, Vyro, Clipster, ClipGrow, and INR/USD rates), permitted public open-index sync (**ClippingAlpha CC BY 4.0**), and optional authenticated JSON feeds.
   - Flags unverified terms (`unverified_fields`), `expired`, `depleted`, `paused`, and `geo_restricted` campaigns. **Never** bypasses logins, paywalls, or CAPTCHAs.

2. **Source Ingestion (`/api/sources`)**
   - Accepts authorized local video files (zero-copy path reference or upload) and direct campaign-provided downloadable assets.
   - Enforces a source ownership and usage-permission ledger (`owned_creator`, `campaign_asset`, `licensed_partner`, `creative_commons`) and per-campaign scope (`allowed_campaign_ids`).
   - Prevents duplicate ingestion and redundant transcription using streaming `SHA-256` hashing, and records source color metadata (including PQ/HLG HDR detection).
   - Extracts and caches 16 kHz mono WAV audio and **multilingual** local Whisper word-timestamped transcripts (`mlx-community/whisper-small-mlx` supporting Hindi, Hinglish, and English out of the box; NVIDIA `faster-whisper` or CPU fallback).

3. **AI Moment Detection (`/api/moments`, `/api/sources/{id}/detect-moments`)**
   - Combines **PySceneDetect** shot-cut detection, cached WAV RMS audio energy, speaking pace, hook strength, payoff cues, and optional **Gemini 2.5 Flash** semantic analysis (with deterministic local heuristic fallback) across **overlapping full-video transcript windows** (no 48k-char truncation).
   - Enforces configurable **daily API spend caps** (`daily_api_spend_limit_usd`) and per-source Gemini call budgets (`max_gemini_calls_per_source`) with SQLite `ApiUsageLog` accounting.
   - Scores 20–60 second candidates as explicit estimates (`score_is_estimate = true`) and reconstructs verbatim grounded transcripts without fabricating quotes.

4. **Automated Video Editor, Style Studio & Optical Effects (`/api/clips`, `/api/templates`)**
   - Specializes in long-form podcasts, streamer VODs, interviews, gaming livestreams, long-form YouTube, and storytelling with dedicated **Daily Opportunities** category filters.
   - Replaces generic boxes with **10 premiere editorial typography presets** (`Modern Podcast`, `Cinematic Editorial`, `Documentary`, `Minimalist`, `Luxury Editorial`, `Vintage Film`, `Streamer Reaction`, `Gaming VOD Split`, `Kinetic Typography`, `Emotional Storytelling`) powered by SIL OFL fonts (`Inter`, `Manrope`, `Montserrat`, `DM Sans`, `Playfair Display`, `Cormorant Garamond`, `Bebas Neue` + macOS Devanagari fallback).
   - **Procedural Film Effects Engine (`effects.py`)**: configurable `16mm`/`35mm` grain, optical red-orange halation, highlight bloom, analog light leaks, meaningful-beat film burns, gate weave, chromatic aberration, exposure ramps, directional motion blur, smooth fades, built-in color grades, and `.cube` 1D/3D LUT support — every effect has intensity `0.0–1.0` controls and an off switch.
   - **Content-Aware Editing Director & Opening Hook Engine**: generates grounded opening headlines and uses Source Preservation Mode when campaign metadata identifies pre-edited promotional material. Campaign restrictions continue to govern B-roll, filters, and overlays.
   - **Local montage editing**: build an editable GraphicsTimeline from selected source windows, inspect estimated cuts, and export a source-aspect-ratio MP4 without transcription. See [creative editing workflow](UNIVERSAL_EDITING_AUDIT.md#run-a-local-montage).
   - Converts horizontal/mixed source footage into **1080×1920** (9:16) vertical H.264 MP4 clips (plus fast `<120 ms` **Style Studio single-frame preview** `POST /api/clips/{id}/preview-frame` and batch preset application), dual-speaker split screen, and **gaming corner-facecam + gameplay** stacked layouts.
   - **HDR-to-SDR tone-mapping** (`tonemap=hable`, explicit `bt709` color tagging), 12 ms `afade` silence transitions, and hardware-verified H.264 encoding (`h264_videotoolbox` / `h264_nvenc` / `libx264` fallback).

5. **Autopilot Production Pipeline & Human Review (`/api/autopilot/produce`, `/api/clips`)**
   - 14-step background **Autopilot** workflow ingests verified sources, transcribes, scores the full video, produces draft previews, checks rules, and routes clips to the **Review Inbox** (`J/K/Space/V/R/A/X` shortcuts + batch actions).
   - Enforces compliance validation and **explicit human approval** (blocking `draft` previews, invalid geo/permissions, missing attestations, or expired campaigns) before distribution, URL submission, or batch submission preparation.
   - Exports `.srt`, `.vtt`, `metadata.json`, `post_copy.txt`, and ready-to-post `.zip` publish packages.

6. **Distribution (`/api/distribution`)**
   - Official social API publishing (**YouTube Data API v3**, **TikTok Content Posting API v2**, **Instagram Graph API**) when real credentials are configured, plus scheduling and deterministic **manual export fallback**.
   - Refuses simulated uploads and tracks real published URLs alongside a **Manual Campaign Submission Queue** and portal checklists.

7. **Earnings Intelligence (`/api/analytics`)**
   - Tracks **raw views**, **eligible views**, watch duration, retention %, rejection reasons, per-social-account ROI, fixed clip pay + CPM + caps + fees, and API costs (`net_after_api_usd`).
   - Closes the loop with `POST /api/analytics/apply-feedback` to calibrate campaign rankings and moment category prioritization using observed payouts and approval outcomes.

8. **Reliability, Cache Quota & Security (`/api/jobs`, `/api/system`)**
   - SQLite WAL database + persistent `JobQueue` with exponential backoff, startup recovery of interrupted `rendering` / `publishing` / `running` jobs, and orphan staging cleanup.
   - Bounded 8 GB M1 concurrency (`max_concurrent_jobs=1`), explicit `gc.collect()` memory release, and `cache_max_gb` LRU quota eviction of draft previews/WAV/scene caches (preserving final renders and cached transcripts).
   - Encrypted secret vault (`OS Keyring` + `Fernet` vault file).

## Documentation & Audit Reports

- [CODEX_PROGRESS.md](CODEX_PROGRESS.md) — Codex handover recovery, production integration summary, test & benchmark status
- [PHASE2_PROGRESS.md](PHASE2_PROGRESS.md) — Phase 2A–2G checklist
- [PHASE2_AUDIT.md](PHASE2_AUDIT.md) — Baseline review & 10 confirmed technical fixes
- [AUDIT_REPORT.md](AUDIT_REPORT.md) — Pre-Phase-2 and follow-up engineering audit
- [PRODUCT_AUDIT.md](PRODUCT_AUDIT.md) — Implemented vs tested vs mocked vs credential-gated summary & QA findings
- [BENCHMARK_REPORT.md](BENCHMARK_REPORT.md) — Measured M1 timing, RAM RSS, HDR/SDR & sample render benchmarks
- [CAMPAIGN_INTEGRATIONS.md](CAMPAIGN_INTEGRATIONS.md) — Marketplace integration matrix & compliance boundaries
- [third_party/editing-references/README.md](third_party/editing-references/README.md) — Open-source reference implementation notes & MIT/Apache-2.0 attributions

---

## Requirements

- **macOS (Apple Silicon M1/M2/M3 recommended)** or **Windows / Linux** (optional NVIDIA GPU)
- **Python 3.11 – 3.13**
- **FFmpeg & FFprobe** (on macOS: `brew install ffmpeg`, which includes `h264_videotoolbox`)
- **Node.js 20+** and **npm** (for building or developing the React UI)

---

## Installation

Clone the repository first. Run one of the platform setups below from the directory containing the clone.

```bash
git clone https://github.com/Ayan645/clipflow-ai.git
```

### macOS (Apple Silicon M1)

```bash
cd clipflow-ai
python3.11 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -e ".[apple,dev]"

# Build the React frontend once (or run Vite dev server separately)
cd frontend
npm ci
npm run build
cd ..
```

### Windows (PowerShell)

```powershell
cd clipflow-ai
python -m venv .venv
.\.venv\Scripts\activate
pip install --upgrade pip
pip install -e ".[nvidia,dev]"

cd frontend
npm ci
npm run build
cd ..
```

### Linux (Bash)

Use the `nvidia` extra to install `faster-whisper` for CUDA or CPU transcription.

```bash
cd clipflow-ai
python3.11 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e ".[nvidia,dev]"
npm ci --prefix frontend
npm run build --prefix frontend
```

Ensure `ffmpeg` and `ffprobe` are on your system `PATH` (for Windows NVIDIA builds, ensure FFmpeg includes `h264_nvenc`).

---

## Running Locally

### Serve the built UI and API together

From the repository root on macOS or Linux, run the startup script. This is the lighter option for an 8 GB Mac.

```bash
./scripts/start.sh
```

On Windows, use the activated environment and the built frontend.

```powershell
python -m uvicorn clipflow.main:app --host 127.0.0.1 --port 8742
```

Then open **http://127.0.0.1:8742** in your browser. FastAPI serves both the REST API and the compiled React SPA.

### Run the API and Vite with hot reload on macOS or Linux

```bash
./scripts/dev.sh
```

- FastAPI API: **http://127.0.0.1:8742** (OpenAPI docs at `/docs`)
- Vite React UI: **http://127.0.0.1:5173**

---

## Configuring API Keys & Credentials

Never put API keys in plaintext `.env` files. Open **System & Vault** in the ClipFlow UI (or call `PUT /api/system/secrets/{key}`) to store:
- `gemini_api_key` — Google Gemini API key for semantic highlight detection
- `youtube_oauth_access_token` / `youtube_oauth_refresh_token` / `youtube_client_id` / `youtube_client_secret`
- `tiktok_access_token`
- `instagram_access_token` & `instagram_user_id`
- `campaign_feed_api_key`

---

## Running Tests

```bash
python -m pytest backend/tests -q
```

Run from the repository root with the virtual environment active. See [Contributing](CONTRIBUTING.md) for isolated test data, targeted checks and playback review.

---

## Compliance & Ethics Policy

ClipFlow AI strictly refuses to implement or automate:
- Authentication bypass, CAPTCHA solving, or scraping protected portals
- View bots, engagement inflation, account farms, or location spoofing
- Fabricated transcript quotes or simulated uploads/earnings

## Local verification on the M1

From the repository root, install the Apple and development extras as described above, then run:

```sh
(cd frontend && npm ci && npm run build)
.venv/bin/python -m pytest -q
./scripts/start.sh
```

Open http://127.0.0.1:8742. Use one server per data directory. To exercise the local workflow without touching your library, supply a downloaded MLX Whisper model directory and a new output directory:

```sh
.venv/bin/python scripts/verify_local.py --model /path/to/mlx-whisper-model --output /tmp/clipflow-verification
```

The verifier uses macOS speech synthesis, generated videos, local highlight selection, SQLite and manual ZIP export. Pass `--face-model /path/to/face_landmarker.task` to reuse downloaded MediaPipe weights. The JSON results, rendered clips and export bundles are retained under the output directory.

## Optional editing engine

The normal development and application startup commands above also run the new transcription and highlight paths. Long audio uses resumable blocks automatically. The existing editorial renderer is the default.

For browser typography, install Node 20 or later and Google Chrome locally, then run `npm ci --prefix graphics` in the checkout. Set `graphics_renderer` to `browser` in a clip's existing `style_overrides` through the create or update clip API. Preserve the other style overrides when updating. The usual draft and final render endpoints apply it. Responses report the actual `graphics_renderer` and any `graphics_warning`. Style Studio can use the same setting without changing accounts or provider configuration.

With the ClipFlow Python environment activated, reproduce the sample from the repository root:

```sh
export PYTHONPATH=backend
python scripts/render_graphics.py samples/editing-engine/plate.mp4 samples/editing-engine/timeline.json /tmp/clipflow-browser.mp4 --engine browser
python scripts/check_graphics.py samples/editing-engine/plate.mp4 /tmp/clipflow-browser.mp4 samples/editing-engine/timeline.json
python scripts/edit_timeline.py samples/editing-engine/timeline.json /tmp/clipflow-edit.json --edit 'Keep 0.5 to 2.5 seconds'
python scripts/render_graphics.py samples/editing-engine/plate.mp4 /tmp/clipflow-edit.json /tmp/clipflow-edit.mp4
python scripts/edit_timeline.py /tmp/clipflow-edit.json /tmp/clipflow-restored.json --undo
```

Use a clean CFR MP4/MOV with the original cut and no burned-in captions as the standalone plate. Add `--frame 12` and a PNG output to inspect just the transparent layer. Add `--avoid-faces` for one stable caption position selected across speech samples. The local CLI accepts a plate up to 1080p, 60 fps and three minutes. Long-form transcription operates on the original source.

`GET /api/clips/{id}/graphics-timeline` exports the source ranges and output-clock words used to prepare a clip. Save the response as the input to the edit tool. Each edit writes a new file and retains its parents for undo. Commands include `Set opening hook to …`, `Remove opening hook`, `Move captions to 57%`, and `Keep 1 to 4 seconds` on the current output clock. Use `--studio-patch current-style.json` to generate a body for the clip PATCH endpoint. The second input is the clip's current style overrides as a JSON object. After a source trim, the existing editor regenerates caption timings from the saved transcript. Re-export the timeline before fine-tuning individual words. Use the normal review and render endpoints for the revised clip.

[Implementation status, evidence and remaining work](CODEX_PROGRESS.md) · [Licence and implementation notes](third_party/editing-references/README.md)
