# Dialogue-led trailer editing

The local benchmark pairs an editor-authored Hollywood scenepack sequence with the user-supplied Elvis performance. The official trailer served as a reference for structure. The new picture, soundtrack and typography were assembled independently from the authorized local inputs.

## What the reference showed

| Official trailer time | Observed choice | Reusable operation |
| --- | --- | --- |
| 0:04–0:12 | Rick and Cliff enter through a conversation that establishes their relationship. | Lead with a complete line and leave room for the reply or reaction. |
| 0:38–0:45 | The date and location appear during the music-led move into Hollywood. | Attach a location card to the first usable establishing shot. |
| 0:56–1:13 | The director's challenge and Rick's frustration replace the introductory character beats. | Protect dialogue from music and allow an L-cut into the next image. |
| 1:30–1:55 | The picture alternates between the theater, the ranch and the main characters as the tone shifts. | Use blocks of related images and accelerate selectively as the score builds. |
| 2:20 onward | A staged title reveal resolves the montage and holds long enough to read. | Give the title its own motion and a held picture with room for the score's tail. |

These timestamps come from the local reference frame sequence and an offline transcription. They describe the finished edit. The reference's project files, exact mix settings and cut decisions were unavailable. [Sony Pictures official trailer](https://www.youtube.com/watch?v=ELeMaP8EPAA)

## Local edit

The original opening dialogue establishes Rick's fear that his career is over. The director's response enters over a second shot and continues over Rick in the dressing room. The clip alternates between Sharon seeing herself on screen and Cliff confronting a different side of Hollywood. The rhythm shifts from longer dialogue holds toward shorter movement cuts, then gives Sharon's reaction and the nighttime gate a longer hold.

The second cut brings in the supplied song near 2:11.77 and leaves the measured decay around 3:08.34. The title is rendered over moving source footage with warm serif typography, a short rise, and a controlled fade. The location type sits on a separate plane. Procedural sweeps and low impacts mark changes in setting and the title. Exposure accents are small and local to two transitions.

## Reusable workflow

Register the film and the soundtrack MP4 as separate verified local sources with `auto_transcribe: false`. Use `POST /api/sources/{film_id}/trailer-plan` to inspect a request and `POST /api/sources/{film_id}/trailer-render` with the same request to render the edit. The local OpenAPI schema describes `TrailerRequest`. A minimal plan uses two or more `shots`, a `concept`, `music_source_id`, and `music` with `at`, `start_sec`, `end_sec` and `reason`. Add `dialogue`, `titles`, `sound_effects`, `exposure` and `picture_fade_out_sec` as needed. Each cue uses the output clock for placement and the input clock for media offsets.

- The existing GraphicsTimeline accepts explicit sequences. Studio's trim API still takes source-ordered spans. Trailer picture uses the source aspect ratio, local staging and the existing encoder.
- Spectral onset detection proposes music accents. Only shots marked `snap_to_accent` move, by up to 160 ms. Dialogue and its surrounding margins are protected. Detected onsets are rhythmic candidates and can come from vocals or production percussion.
- The renderer compresses dialogue, ducks the song with attack/release envelopes, generates two bounded procedural sound primitives, and limits the combined audio.
- Editorial titles use the bundled fonts and the output clock. Transparent graphics are staged as still assets, cached in the filter graph and evaluated only during their active intervals. No browser or arbitrary template code is involved.
- Source choice, concept, dialogue windows, shot selection and intended title treatment are editor-authored. Beat detection, alignment, mixing, compositing and export are reusable. Fully automatic trailer story selection remains open.

The API accepts independently verified local sources. Campaign-scoped assets continue through the existing campaign workflow. All benchmark media and source filenames remain local.

## Output verification

| Output | Format and duration | Render time on M1 |
| --- | --- | --- |
| Draft | 960×540, 54.429 s | 59.52 s |
| Final | 1920×1080, 59.810 s | 62.60 s |

The draft entered the establishing shot too early, lingered on the director, and cut the music in its last passage. The final opens the establishing shot later, carries the second line over Rick's reverse, strengthens the dialogue mix and holds the title through the music decay. The two passes have different edit decisions and lengths, so their timings do not isolate renderer speed.

The final aligned eight approved picture cuts to detected transients. FFmpeg decoded all 1,434 frames and both streams to the end. The full mix measured −14.0 LUFS integrated and −1.8 dBTP. The only detected full-frame black interval is in the closing fade. Sampled frames verify the location title and main-title hold. Local transcription recovered the director's central line in the final mix, after failing to recover it in the draft. This is a dialogue check, not a substitute for listening to the mix or judging the edit.

## Happy Summer Films reference and recut

The 79.56-second [Babylon edit](https://www.youtube.com/watch?v=w0MQDHbjiBA) uses the same Elvis song. I viewed it in the player and checked these moments against the playback clock and available captions.

| Player time | Observed choice |
| --- | --- |
| 0:00 and 0:06 | A moving car opens the film. A held nighttime portrait follows as the dialogue establishes what Hollywood means to the speaker. |
| 0:19–0:29 | A line about making a movie plays over a camera. A line about being part of something bigger plays over a lens surrounded by crew. The spoken idea changes how those images read. |
| 0:43–0:55 | A close detail of a taut rope is followed later by a dark portrait and a wide shot of musicians. These changes in scale and light keep the montage from maintaining one pace. |
| 1:11–1:16 | A face in a crowd gives way to a wide sunset view of a set. The title arrives over the location and the people making the picture. |

The rejected Hollywood trailer used a career setup followed by a broad tour of the movie. Its middle shots rarely answered the dialogue or each other. The recut narrows the story to the image an audience sees. Sharon's introduction goes from a face to a framed photograph. The agent's line plays across Rick's TV image, his dressing-room reflection and the man himself. The theater audience returns as source sound at the payoff. The edit uses only film and music supplied for the local project.

The trailer API now also accepts `source_sound` cues. They place film ambience or practical effects independently of dialogue. Each can make room in the soundtrack through `music_duck_db`. Overlapping intelligibility envelopes use the stronger dip. The plan records these cues on the existing output clock. Film-specific shots and dialogue choices remain in the local edit plan.

The first review of the new cut caught a doorway shot that swapped the subject and a centered title that competed with Sharon's final expression. The revised cut follows the same person into the lobby, goes from the projected picture to a profile and then the audience reaction, and introduces the title later in the lower-left negative space. The title placement is available as `placement: "lower_left"` on any trailer title.

The revised export rendered in 46.69 seconds on the M1. Its 1,035 video frames and AAC track decoded through the end at 1920×1080 and 43.168 seconds. The mix measured −14.1 LUFS and −2.2 dBTP. The only detected full black interval falls inside the closing fade. The original two dialogue excerpts were recovered by local transcription in the first pass. The refined pass used the same audio edit, with picture and title placement changes.
