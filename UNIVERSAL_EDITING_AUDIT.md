# Independent editing-engine audit

Baseline `4335774` on `antigravity/human-editor-overhaul`. Production and the earlier Codex branch are separate.

| Priority | Finding | Verified in code |
| --- | --- | --- |
| 1 | Non-dialogue footage lacks a normal, shot-based editing path | Moment selection requires a transcript. Cut cadence and letterboxing can signal promo, and audio crest can signal streamer. Those signals also occur in narrative film. The revisions in GraphicsTimeline can represent gaps, while the Style Studio patch reduces them to outer trim bounds. |
| 2 | Language intent does not reach the whole pipeline | Whisper model routing recognizes one spelling of English, input audio selection is implicit, and automatic metadata can borrow words in the transcript's language. Preserve original speech and set editorial metadata language independently. |
| 3 | More graphics did not fix editorial selection | DialogueDirection and the podcast renderer have renderable timing and framing logic, but portions of typography, narrative, Vox graphics and sound derive from style tables, phrases and thresholds. Browser keyframes render deterministically. The presence of a keyframe or graphics event gives no evidence it belongs in a shot. |

The portrait render path already pairs word-level timing with placement and contrast checks, and the existing rights and campaign gates are worth retaining. Reference measurements, pause metrics, visual cadence and audio dynamics are proxies. They cannot establish character identity, sarcasm, music phrases, meaningful reactions or whether an edit reads emotionally. QC can check output properties and must leave editorial assessment to playback.

The first changes target shot-based assembly, evidence-aware routing and language handling. The final cinematic test uses shot rhythm in service of an editor-authored concept. The priority of emotion, story and rhythm follows [Walter Murch's discussion of editing decisions](https://www.youtube.com/watch?v=s49Al2CMfTI).
