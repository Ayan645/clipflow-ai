---
name: clipflow-diverse-qa
description: >-
  Run isolated benchmarking and four-dimension verification across diverse ClipFlow AI
  footage types (gaming, streamers, podcasts, documentaries, video essays, ads, cinema),
  reusing local caches on 8 GB M1 and preserving worktree and before/after evidence safety.
---

# ClipFlow Diverse Benchmarking & QA Workflow

Use this skill when benchmarking, testing, or verifying ClipFlow AI renders and pipelines.

## 1. Pre-Flight & Worktree Inspection
1. Inspect active checkouts (`git worktree list`, `git status -s` in main repo and `~/.codex/worktrees/*`) before touching files; never disturb files another agent is actively editing.
2. Reuse existing `.venv`, `graphics/node_modules`, downloaded models, and cached Whisper transcripts / PySceneDetect cut lists without re-downloading or overwriting production `data/clipflow.db`.
3. Copy the DB or initialize `Settings(data_dir=<isolated_lab_or_tmp>, allow_paid_gemini=False)` so all benchmark runs stay isolated inside gitignored `data/` folders.

## 2. Diverse Benchmarking Matrix
- Cover diverse footage categories over time: **gaming**, **streamers**, **podcasts**, **documentaries**, **video essays**, **advertisements**, and **cinematic footage**, testing English-first plus multilingual/Hinglish cases.
- Reuse the same benchmark passage when needed for **controlled before/after comparisons**, and always test **unfamiliar held-out footage** to verify generalization.
- Explicitly label whether a test run is a **manually authored edit plan** or a **genuinely automated (`Autopilot` / `Director`) decision**.

## 3. Iteration Speed vs Release Gate Discipline
- **During iteration:** Render short `540p` drafts (`quality="draft"`) and run focused unit tests (`./.venv/bin/pytest backend/tests/<targeted>.py -q`).
- **At integration / release checkpoints:** Render `1080x1920` finals (`quality="final"`), then run full `./.venv/bin/pytest backend/tests -q`, `cd frontend && npm run build`, and `node --check graphics/frames.cjs`.

## 4. Four-Dimension Verification & Evidence Preservation
Evaluate and report these four dimensions separately (never claim artistic quality solely from metrics or passing tests):
1. **Technical:** Run `ffprobe` (geometry, codec, `bt709`, duration) and `ClipQCService.inspect_clip` (A/V endpoint skew, zero-duration words, flat/duplicate frames).
2. **Visual:** Extract contact sheets / key frames and inspect them visually for one-word-at-a-time disappearance in pauses, face/shirt-lettering/HUD/text avoidance, cinema letterbox stripping, and graphic alignment.
3. **Editorial:** Verify narrative hook/payoff, intentional pauses, motivated camera switches, and whether graphics/transitions genuinely clarify story or emotion.
4. **Audio:** Measure `ffmpeg -af ebur128=peak=true` loudness (`LUFS` / `LRA` / true peak), clean dialogue transitions/music ducking, and flag human listening playback when audio listening was not performed.

Preserve paired before/after MP4s, contact sheets, and JSON metrics inside gitignored lab directories (`data/*`) before summarizing or committing code changes.
