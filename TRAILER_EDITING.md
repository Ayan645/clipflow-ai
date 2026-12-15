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

## Cutting a score around a performance

The follow-up edit, *Don't You Forget It*, uses a question on a porch and a whispered judgment on a set. The pause in the recording around 2:50 became a place to stop for the conversation. The band returns over the actor's reaction. The return needs its own attack so the first transient stays intact. The editing choices and source timings were authored for this particular cut.

The trailer routes accept the following optional controls.

| Control | How to use it |
| --- | --- |
| `music_returns` | Add up to three later passages from the same registered recording. Set `at` on the output clock, then choose the source range. Ranges on the output clock must be chronological and disjoint. A gap leaves dialogue and effects audible on their own. |
| `fade_in_sec`, `fade_out_sec`, `dialogue_duck_db` | Set these on the first music cue or any return. Use a short attack for a clear downbeat. Ducking and onset times use the output clock across all phrases. |
| `side_panels` | Cut a moving portrait into the left or right third. Set `side`, `at`, `start_sec`, `duration`, `center_x` and `reason`. The horizontal center ranges from 0 to 1. Both panels take picture only from the verified source. Keep the center subject within the middle third. Review all three crops and avoid covering required marks. |
| `midtone_gamma` | A value above 1 lifts the picture before titles. The default 1 leaves it alone. Limited-range black and white remain fixed. |
| Title style `marquee` | Supply one display line or two lines separated by a newline. The shorter introductory row arrives first. The renderer fits each line independently with the bundled Montserrat font. |

The film, song, local request and renders stay outside Git. The director exposes these controls through the trailer API. It does not infer the dramatic callback or select the actors for a split screen automatically.

### Review of the 61-second local cut

| Output time | Picture and sound check |
| --- | --- |
| 00:02.54 | The reverse angle on the child covers the shortened pause in the two-shot. |
| 00:09.93 | The friend's line carries across the original monochrome credit. The local recognizer misheard the surname in the audio. The spoken track is unchanged and there is no generated subtitle. |
| 00:15.64–00:17.52 | The second pass starts on an unobstructed step and changes from white boots to the double's stride. |
| 00:33.24–00:46.21 | Hold on the actor. The music drops away for the whispered appraisal and his reply. It returns at 00:43.58 while the camera stays still. |
| 00:48.30 | The first pass briefly included an unrelated credit. The corrected pass starts directly on moving traffic. |
| 00:52.05–00:54.60 | Two portraits join the driver. All three wear shades. The left panel is visibly darker than the other two. |
| 00:56.60 | The two-line title enters over one continuous road shot. |

The corrected 1920×1080 render took 123.13 seconds on this M1. The prior full-resolution pass took 74.72 seconds. These are individual elapsed times with different source seeks and changing machine load. No speed improvement was established. FFmpeg decoded 1,465 frames and the AAC track through 61.103 seconds. Integrated loudness measured −14.7 LUFS and true peak measured −1.1 dBTP. Visual checks used frame sequences plus full-stream frame differences. Audio checks used decoded samples, loudness analysis and local transcription. Listening and artistic approval remain open.

## After Hours sound and picture pass

The follow-up preserves all 26 primary picture ranges, original dialogue, music entrances and widescreen composition. The new mix uses the supplied production audio and locally synthesized sounds. No audio, imagery or branding was lifted from the reference.

The old television credit introduces a brief mechanical pull and projector. A real foot plant determines the first step. The car impact leads into the white stage. A double exposure links the projector-lit audience to the imagined role. The return to television uses the same sound as the opening credit. A final pass across moving cars leads to the three portraits.

- The trailer API accepts optional `optical_effects`. Each uses `at` for onset, `duration`, `strength`, `kind` and an editorial `reason`. Center `gate`, `double_exposure`, `glint`, `bloom` and `light_leak` on a visual change. Start `recoil` on contact. Keep the windows disjoint. The renderer builds only the affected frames and protects the cut against nearby beat snapping.
- Stereo `sound_effects` can overlap. Use `pan` from −1 to 1. The new sounds include `shutter`, `footfall`, `projector`, `pass_by`, `swell` and `downbeat`. The shared sound library supplies `whoosh`, `swoosh` and `film_burn`. The renderer mixes one floating-point stereo track before the master limiter. Each side portrait can now have its own `midtone_gamma` adjustment.
- The 1080p pass rendered in 78.51 s on the local M1. This was a single run under different conditions from the preceding export. The full decode produced 1,465 frames and 61.103 s of audio and video. The mix measured −15.1 LUFS integrated and −1.7 dBTP. From 35.70 to 42.97 s both decoded versions measured −21.05 dBFS RMS. Over the 0.70 s starting at 43.57 s the new mix measured −19.69 versus −24.33 dBFS RMS. These measurements describe level, not perceived quality. Direct listening remains unverified.
