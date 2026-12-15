# Independent editing-engine audit

Baseline `4335774` on `antigravity/human-editor-overhaul`. Production and the earlier Codex branch are separate.

| Priority | Finding | Verified in code |
| --- | --- | --- |
| 1 | Non-dialogue footage lacks a normal, shot-based editing path | Moment selection requires a transcript. Cut cadence and letterboxing can signal promo, and audio crest can signal streamer. Those signals also occur in narrative film. The revisions in GraphicsTimeline can represent gaps, while the Style Studio patch reduces them to outer trim bounds. |
| 2 | Language intent does not reach the whole pipeline | Whisper model routing recognizes one spelling of English, input audio selection is implicit, and automatic metadata can borrow words in the transcript's language. Preserve original speech and set editorial metadata language independently. |
| 3 | More graphics did not fix editorial selection | DialogueDirection and the podcast renderer have renderable timing and framing logic, but portions of typography, narrative, Vox graphics and sound derive from style tables, phrases and thresholds. Browser keyframes render deterministically. The presence of a keyframe or graphics event gives no evidence it belongs in a shot. |

The portrait render path already pairs word-level timing with placement and contrast checks, and the existing rights and campaign gates are worth retaining. Reference measurements, pause metrics, visual cadence and audio dynamics are proxies. They cannot establish character identity, sarcasm, music phrases, meaningful reactions or whether an edit reads emotionally. QC can check output properties and must leave editorial assessment to playback.

The first changes target shot-based assembly, evidence-aware routing and language handling. The final cinematic test uses shot rhythm in service of an editor-authored concept. The priority of emotion, story and rhythm follows [Walter Murch's discussion of editing decisions](https://www.youtube.com/watch?v=s49Al2CMfTI).

## Real footage

The local 4K HEVC scenepack runs 84 minutes and 26 seconds. A sparse overview established possible sequences. A denser pass around 48–50 minutes found a self-contained theater sequence. I chose the concept and approved the source ranges. ClipFlow measured likely cuts, retained source composition, assembled five disjoint ranges and produced both exports through the creative service. Shot-change detection found a cut around source 2899.688 s and missed several transitions in the dark material. Subject identity, narrative significance and music phrasing remain undecided by software.

| Final output time | Beat and review |
| --- | --- |
| 0:00–0:03.6 | Woman beside the poster. The picture establishes her relationship to the film before she enters the theater. |
| 0:03.6–0:08.7 | Move from the warm lobby into the dark auditorium. The final starts this beat earlier in the lobby so the walk reads before the cut. |
| 0:08.7–0:14.75 | She raises her glasses. The final trims the draft's still lead-in and retains the source change to the projector-lit frontal angle. |
| 0:14.75–0:17.65 | Brief screen insert answers her eyeline. The shot stays in the authored color and composition. |
| 0:17.65–0:24.02 | Return to her face and end on the smile. The draft continued into a lap insert that weakened the ending. |

Both film exports use original source audio as a continuous bed. The final starts its audio at source 2944.850 s and uses short edge fades. No replacement score, graphics, zooms or transitions were warranted for this cut. Visual review used time-ordered frames across both full durations, plus full-stream decoding and duration checks. Audible review was unavailable in this session. The sound's narrative fit and lip synchronization on the screen insert still require playback review.

LMG used the existing English transcript at source 217.210–249.375 s. The normal Studio Podcast renderer produced a portrait draft with 90 single-word cues. At phone size, sampled frames show clean white captions around the boundary between the speakers. Shirt lettering is visually close to the caption lane in several frames. Although the director reported close-up intervals, the sampled outputs remained stacked. Speaker identity, actual cut implementation and audio sync should be checked against the source before changing that composition.

The held-out product excerpt uses 44.000–54.500 s of the local product reference. The planner reported one estimated cut around 47.464 s. The export kept the existing vertical composition, device demo and presenter reveal. The reference has been used for prior Style DNA analysis. This is a held-out excerpt for this montage path and does not establish performance on a new source. Gaming and documentary currently have proposed treatments only.

## Run a local montage

Start ClipFlow using the normal local setup. Register a source through `POST /api/sources/ingest-local` with `auto_transcribe: false`, its file path, and the correct verified permission details. Local creative export accepts verified independent sources. Campaign assets and campaign-scoped permissions continue through the existing compliant workflows.

Send a plan request to `POST /api/sources/{id}/creative-plan`. Use the editor's category when known. Without one, the planner reports whether a unique title marker was available. Without a clear marker it reports unknown.

```json
{
  "category": "film",
  "concept": "A small realization shown through gesture and reaction",
  "shots": [
    {"start_sec": 10, "end_sec": 18, "reason": "Establish the space and action"},
    {"start_sec": 24, "end_sec": 33, "reason": "Hold on the response", "keep_entire_window": true}
  ]
}
```

Review the returned `observations` and `timeline`. In a film window with multiple likely shots, ClipFlow proposes the longest uninterrupted span unless `keep_entire_window` is enabled. Use the returned `timeline` in `POST /api/sources/{id}/creative-render` alongside `quality: "draft"` or `"final"` and `audio: "shot_audio"` or `"silence"`. For a continuous source-audio bed, use `audio: "continuous_source"` and supply `audio_start_sec`. Save the response body as an MP4. The existing portrait and caption workflows remain in Studio.

The experimental route is API-only. It accepts SDR footage, source-order ranges and up to 60 seconds of assembled video. Plan revisions can be stored as JSON with the existing timeline version. Arbitrary shot reordering, semantic subject recognition, Style Studio montage integration and independently editable audio tracks are open.
