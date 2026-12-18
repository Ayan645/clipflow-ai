# ClipFlow development checkpoint

## Advanced compositing lane

- Isolated branch `codex/advanced-compositing-engine`; verified renderer revision `2cc8ccb5f9cdddbfed23db9b876b9093c2df400a` on `459f0a8`. The primary worktree and its in-progress edits were left as found. Primary handoff documents were read at `84f579c`. One implementation lane operated in this session.
- The compositor consumes validated `EditorialEvent` payloads through the existing clip timeline. It adds nested transforms, custom keyframe easing, protected regions, picture sampling, vector shapes, alpha mattes and layered depth. The caption renderer remains separate. [Request contract](COMPOSITING.md)
- Verified playable output `data/advanced-compositing-lab/07_Showreel/COMPOSITING_SHOWREEL.mp4` is 13.0 s at 540×960 and 24 fps. Its 312 decoded frame timestamps progressed monotonically. The three matched comparison files are in `05_Before_After/`. The normal ClipFlow monitor render is `02_Screen_Reveal/clipflow_pipeline_caption_off.mp4`. The graphics were visually checked in decoded frames; audio was checked by probe and loudness measurements.
- 49 focused and applicable regression tests passed. The three existing graphics workers passed Node syntax checks. The reaction command peaked at 194.2 MiB of Python RSS. Preview/encode alignment for one loupe sample stayed within 3.23 px per axis. The per-render data and reproduction scripts are in the ignored lab.
- Timing and screen points were manually authored. The reaction uses an existing Apple Vision freeze matte. A production style request can draw procedural layers and picture samples. Asset-backed foregrounds need a trusted registry, and a live matte was not verified. The monitor detail is visible at a modest source resolution; no UI status is inferred. The interview dial can briefly overlap a hand gesture. No 1080p final was encoded.

## Handoff

- **Motion intelligence (Agent 4):** supply evidence references, shot-bounded tracks, and protected geometry through the composition payload. Prove one unfamiliar tracked cue and a quiet negative control through normal automatic selection.
- **Compositing:** connect the trusted mask registry to normal rendering when its approved asset contract is ready. Check temporal alignment on a moving foreground and expand frame-level caption and gesture exclusion.
- **Sound:** bind the supplied cue reference through the existing mixer. Validate contact timing against the delivered graphic, then review the mix by ear.
- **Review:** inspect the three caption-off renders and select any 1080p final after review. Keep all media, source timing fixtures, databases, and cached assets local.
