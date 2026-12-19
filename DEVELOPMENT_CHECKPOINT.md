# ClipFlow development checkpoint

## Advanced compositing lane

- Isolated branch `advanced-compositing-engine`; verified renderer revision `2cc8ccb5f9cdddbfed23db9b876b9093c2df400a` on `459f0a8`. The primary worktree and its in-progress edits were left as found. Primary handoff documents were read at `84f579c`. One implementation lane operated in this session.
- The compositor consumes validated `EditorialEvent` payloads through the existing clip timeline. It adds nested transforms, custom keyframe easing, protected regions, picture sampling, vector shapes, alpha mattes and layered depth. The caption renderer remains separate. [Request contract](COMPOSITING.md)
- Verified playable output `data/advanced-compositing-lab/07_Showreel/COMPOSITING_SHOWREEL.mp4` is 13.0 s at 540×960 and 24 fps. Its 312 decoded frame timestamps progressed monotonically. The three matched comparison files are in `05_Before_After/`. The normal ClipFlow monitor render is `02_Screen_Reveal/clipflow_pipeline_caption_off.mp4`. The graphics were visually checked in decoded frames; audio was checked by probe and loudness measurements.
- 49 focused and applicable regression tests passed. The three existing graphics workers passed Node syntax checks. The reaction command peaked at 194.2 MiB of Python RSS. Preview/encode alignment for one loupe sample stayed within 3.23 px per axis. The per-render data and reproduction scripts are in the ignored lab.
- Timing and screen points were manually authored. The reaction uses an existing Apple Vision freeze matte. A production style request can draw procedural layers and picture samples. Asset-backed foregrounds need a trusted registry, and a live matte was not verified. The monitor detail is visible at a modest source resolution; no UI status is inferred. The interview dial can briefly overlap a hand gesture. No 1080p final was encoded.

## Handoff

- **Motion intelligence (Agent 4):** supply evidence references, shot-bounded tracks, and protected geometry through the composition payload. Prove one unfamiliar tracked cue and a quiet negative control through normal automatic selection.
- **Compositing:** connect the trusted mask registry to normal rendering when its approved asset contract is ready. Check temporal alignment on a moving foreground and expand frame-level caption and gesture exclusion.
- **Sound:** bind the supplied cue reference through the existing mixer. Validate contact timing against the delivered graphic, then review the mix by ear.
- **Review:** inspect the three caption-off renders and select any 1080p final after review. Keep all media, source timing fixtures, databases, and cached assets local.

## Cinetic playback review

- Isolated `codex/cinetic-qc` from `3b19480`. Rechecked the primary app tree and staged state. Preserved the primary edits, ongoing branch history and all private media. One active implementation lane used the creative, motion and sound handoffs.
- Opt-in complete-sequence motion evidence, protected-hold advisory QC, verified-contact placement through the current mixer, known-cue duplicate detection and phone-band mono checks. Default cut/QC and campaign behavior remain on their existing paths.
- Ready to play under ignored `data/cinetic-qc/`: `AIB - A - Delayed and Doubled Foley.mp4`, `AIB - B - One Frame-Aligned Foley.mp4`, and `AIB - B - Phone Mono.mp4`. Reviewed native frames at 7.250 s, mobile contact sheets, QC traces and matched loudness. The comparison reuses the earlier hand-directed picture and authorized original Foley.
- B matched one attack at 7.250 s. A matched at +154.63 and +279.63 ms. The Theo freeze control was flagged for review. The unmodified Theo and quiet Anupama controls produced no new flags. Thirteen distinct focused tests passed across the initial regression run and corrected rerun.
- Next owner is the playback reviewer. Listen to A/B in stereo and B in phone mono before considering wider adoption. Keep cue verification explicit and do not treat this cycle as approval to publish. [Implementation notes](CINETIC_QC.md)

## Picture and sound fixes for playback review

- On `codex/cinetic-qc`, `319b1ed` protects pixels after the full blend, `c634d77` follows the current picture and matte resolution, `3792d19` maps reviewed contact times through trims, and `7349336` reconciles duplicate mixer requests. Mobile mono QC now checks partial end windows and processes up to four seconds of FFT data at once.
- 36 focused tests passed across compositing, sound, QC, campaign and review checks. The high-frame-rate test used controlled masks. The previous monitor composition was remixed locally at 540×960. The same picture and dialogue are in `data/cinetic-qc/monitor-before.mp4` and `data/cinetic-qc/monitor-contact.mp4`. The paired waveform check located the cue at 0.860 s and 1.2498 s respectively. Frame 30 at 24 fps was chosen manually for the completed outline.
- Playback owner can compare the two versions for timing. This verifies the existing composition planner and cue delay on an authored event. Automatic visual contact selection remains unverified.
