# Editing engine upgrade

Base: Phase 2 aesthetic upgrade at 8a451c2. Work is isolated on codex/editing-engine-upgrade.

## In progress

Inspect the two reference implementations, checkpoint Whisper inference, ground highlight boundaries in word timing, and compare a transparent typography prototype with the existing renderer. Keep production rendering and external integrations opt-in as before.

## Implemented

- Local MLX inference now resumes complete audio blocks. Quiet cuts select the middle of a low-energy run. Sentence IDs map back to source word times for highlight selection. Both local and capped remote paths assess windows across the source.
- Both reference repositories were cloned independently and inspected at pinned commits. Reference licence copies are under third_party/editing-references.
- The opt-in browser renderer has produced a 72-frame VideoToolbox draft through the ClipFlow render endpoint. Editorial fallback, revisioned timelines and frame inspection are being verified on the final code.
