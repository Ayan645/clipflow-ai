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

1. **Campaign Intelligence (`/api/campaigns`)**
   - Manual campaign creation, public URL metadata import (`OpenGraph` / public text parsing), and official JSON feed sync.
   - Tracks CPM, remaining budget, payout caps, min views, platform fees, geographical allow/restrict lists, and footage/editing rules.
   - Ranks eligible campaigns by **estimated net revenue per hour**, automatically flagging `expired`, `depleted`, `paused`, and `geo_restricted` campaigns.
   - **Never** bypasses authentication, paywalls, or anti-bot/CAPTCHA checks.

2. **Source Ingestion (`/api/sources`)**
   - Accepts authorized local video files (zero-copy path reference or upload) and direct campaign-provided downloadable assets.
   - Enforces a source ownership and usage-permission ledger (`owned_creator`, `campaign_asset`, `licensed_partner`, `creative_commons`).
   - Prevents duplicate ingestion and redundant transcription using streaming `SHA-256` hashing.
   - Extracts and caches 16 kHz mono WAV audio and local Whisper word-timestamped transcripts (`mlx-whisper` on Apple Silicon, `faster-whisper` on NVIDIA/CPU).

3. **AI Moment Detection (`/api/moments`, `/api/sources/{id}/detect-moments`)**
   - Combines **PySceneDetect** shot-cut detection, cached WAV RMS audio energy analysis, and **Gemini API** semantic highlight analysis (with a deterministic local heuristic fallback when offline or unconfigured).
   - Scores 20–60 second candidates for standalone context, retention potential, and campaign relevance.
   - **Anti-fabrication guarantee**: clip transcripts are reconstructed strictly verbatim from local Whisper timestamps and verified against the source transcript.

4. **Automated Video Editor (`/api/clips`, `/api/templates`)**
   - Converts horizontal/mixed source footage into **1080×1920** (9:16) vertical H.264 MP4 clips.
   - Uses **MediaPipe** (`FaceLandmarker` lip-aperture / blendshapes, with OpenCV Haar fallback) for active-speaker tracking and EMA-smoothed crop transitions that reset cleanly at PySceneDetect shot boundaries.
   - Conservative inter-word silence removal with breath padding and deterministic A/V/caption timeline remapping.
   - Word-level animated captions (`karaoke_pill`, `bold_pop`, `minimal_bar`) + campaign disclosure & branding overlays composited cleanly without requiring `libass`/`drawtext` in FFmpeg.
   - Hardware-accelerated H.264 export (`h264_videotoolbox` on Apple Silicon, `h264_nvenc` on NVIDIA, `libx264` fallback) with optional `-14 LUFS` loudness normalization.

5. **Human Review (`/api/clips/{id}/validate`, `/approve`, `/export`)**
   - HTML5 video preview with clickable word-timestamp scrubbing.
   - Edit trim start/end, crop mode / X-bias, word captions, disclosure text, and metadata, then re-render.
   - Automated Campaign Rule Validator checks duration, 1080×1920 resolution, source permissions, disclosure, required hashtags/mentions, and forbidden words.
   - Explicit human approval gate required before distribution. Exports `.srt`, `.vtt`, `metadata.json`, `post_copy.txt`, and a ready-to-post `.zip` bundle.

6. **Distribution (`/api/distribution`)**
   - Supports official API publishing (**YouTube Data API v3** resumable upload, **TikTok Content Posting API v2**, **Instagram Graph API** Reels) when real credentials are configured.
   - Supports future scheduling and deterministic **manual export fallback**.
   - Tracks real published post URLs (never simulated) and maintains a **Manual Campaign Submission Queue** with checklists and portal tracking.

7. **Financial Analytics (`/api/analytics`)**
   - Tracks **raw views** and **eligible views** separately.
   - Distinguishes **estimated**, **approved**, and **paid** earnings, deducting platform fees, per-clip caps, and minimum-view thresholds.
   - Calculates **net revenue per clip**, **net revenue per hour**, **expected vs actual payout delta**, and profitability by campaign, editing template, and moment category.

8. **Reliability & Security (`/api/jobs`, `/api/system`)**
   - SQLite WAL database + persistent background `JobQueue` with exponential-backoff retries, dead-letter handling, and startup recovery of interrupted jobs.
   - RAM-conscious sequential pipeline (`max_concurrent_jobs=1` on <= 9.5 GB RAM hosts) with explicit ML cache clearing after transcription/CV stages.
   - Encrypted secret vault (`OS Keyring` + `Fernet` AES/HMAC vault file) — secrets are never returned unmasked over HTTP.
   - Rotating log files (`data/logs/clipflow.log`), in-memory diagnostic tail, and cache cleanup tools.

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
