---
description: Development workflow, worktree safety, adaptive editorial intelligence, single-word captions, M1 resource efficiency, and Git/media hygiene guardrails for ClipFlow AI.
---

# ClipFlow AI Project Guardrails

## 1. Development Workflow & Worktree Safety
- Always continue from existing local project files; inspect local state and changes (`git status`, `git worktree list`) before starting work.
- Preserve existing Python/Node environments, SQLite databases, cached ML models, source footage, and previous renders; never clone, reset, or recreate the project.
- Never independently modify files another agent or active worktree (such as `~/.codex/worktrees/*`) is actively developing without first inspecting and coordinating.
- Keep `data/`, `.db` files, third-party footage, logs, renders, and credentials strictly local and untracked; never push private media or secrets to GitHub.
- Develop and verify locally first, then push approved changes to GitHub cleanly.
- Never hardcode speaker identities, interview timestamps, dialogue quotes, or camera coordinates inside `backend/clipflow/`.

## 2. Editorial Intelligence
- Adapt editing decisions to the footage rather than applying one-size-fits-all templates.
- Understand context, emotion, dialogue, reactions, visual rhythm, and narrative payoff where possible.
- Film burns, transitions, motion graphics, punch-ins, and sound effects are welcome when editorially motivated; never permanently restrict creative possibilities through overly rigid aesthetic rules.
- Preserve intentional cinematic composition, wide framing when needed, and conversational pauses.

## 3. Captions
- Display exactly one spoken word at a time by default, disappearing cleanly during silence with no lingering, overlapping, or accumulating words.
- Use crisp professional typography on a stable optical baseline.
- Keep captions clear of faces, chest/shirt lettering, gaming HUDs, and existing on-screen graphics or text.
- Run English-first verification while preserving multilingual and Hinglish/Devanagari capabilities.

## 4. Resource Efficiency (8 GB M1) & Verification
- Optimize for the 8 GB Apple Silicon MacBook Air M1: reuse cached transcripts/scenes/models and existing dependencies.
- Prefer short `540p` draft renders and focused tests during iteration; reserve full regression suites for integration and release checkpoints.
- Keep paid Gemini API calls disabled (`allow_paid_gemini=False`) unless explicitly authorized by the user.
- Separate technical, visual, editorial, and audio checks, and never claim professional quality from automated metrics alone.
