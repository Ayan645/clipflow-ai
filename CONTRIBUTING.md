# Contributing to ClipFlow AI

Start with the [installation guide](README.md#installation) and [editing roadmap](docs/ROADMAP.md). Pick an issue with a clear playback or software failure, then check the [open pull requests](https://github.com/Ayan645/clipflow-ai/pulls) for overlapping work.

## Set up an isolated run

Use a separate branch or worktree for each change. Check the current checkout before editing. Leave other contributors’ changes intact.

```bash
git status --short --branch
git worktree list
```

From the repository root with dependencies installed, start the app against disposable data. On macOS or Linux, the environment override below applies to this run only.

```bash
CLIPFLOW_DATA_DIR="$(mktemp -d)" ./scripts/start.sh
```

On Windows, activate the virtual environment and build the frontend first. Run these commands in a new PowerShell session.

```powershell
$env:CLIPFLOW_DATA_DIR = Join-Path ([System.IO.Path]::GetTempPath()) ([guid]::NewGuid().ToString())
python -m uvicorn clipflow.main:app --host 127.0.0.1 --port 8742
```

Open [the app](http://127.0.0.1:8742) and check [the health endpoint](http://127.0.0.1:8742/api/system/health). Expect `{"status":"ok","service":"clipflow-ai"}`. Use [the local API explorer](http://127.0.0.1:8742/docs) for request schemas. The health check only confirms that the API responds.

Keep tests local. Leave paid services and publishing credentials unconfigured. Use synthetic media or material you have permission to edit. A temporary data directory still contains private files after the server exits.

## Find the right code

| Change | Start here | Focused test |
| --- | --- | --- |
| Import and source permissions | [Ingestion](backend/clipflow/services/ingestion.py) | [Ingestion and reliability](backend/tests/test_ingestion_and_reliability.py) |
| Candidate selection | [Moments](backend/clipflow/services/moments.py) | [Moment detection](backend/tests/test_moments.py) |
| Framing, timing and rendering | [Editor](backend/clipflow/services/editor.py) | [Editor and video](backend/tests/test_editor_and_video.py) |
| Approval and export | [Review](backend/clipflow/services/review.py) | [Review compliance](backend/tests/test_review_compliance.py) |
| User interface | [React app](frontend/src/App.tsx) | Build the UI and exercise the affected workflow locally |

## Verify a change

Start with the affected test file. For example, an editor change should exercise the video path.

```bash
python -m pytest backend/tests/test_editor_and_video.py -q
```

Before submitting, run the wider checks from the repository root with the virtual environment active.

```bash
python -m pytest backend/tests -q
npm run build --prefix frontend
git diff --check
git diff --cached --check
git status --short
```

For media changes, compare renders using the [playback review](docs/ROADMAP.md#playback-review). These commands expose stream details and audio levels for a local file.

```bash
ffprobe -v error -show_streams -show_format -of json "candidate.mp4"
ffmpeg -hide_banner -i "candidate.mp4" -vn -af ebur128=peak=true -f null -
```

Replace `candidate.mp4` with the local render path. Use the audio check only when an audio stream exists. Inspect the result in motion and listen to the cut.

## Submit a pull request

- Link the issue and explain the previous behavior, the change and the trade-off.
- Include the commands run, results and anything left unverified. For a visual change, give output timecodes and describe the before and after. Distinguish automatic output from a hand-edited example.
- Keep names, dialogue, source timestamps and fixed crop coordinates for individual examples out of production logic.
- Check the staged diff for source media, exports, databases, local paths, vault files, logs and tokens. Share a minimal synthetic reproduction when possible.
- Preserve source permissions, validation and human approval. Never publish to a real account as part of a test.
