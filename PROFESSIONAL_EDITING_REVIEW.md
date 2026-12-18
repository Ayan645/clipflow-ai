# Ronaldo editing overhaul review

The review uses the authorized local 91-minute interview and the lab's cached word timings and source cuts. The video files, frame reviews and copied database live under the ignored `data/pro-review` directory. The original lab is still available for comparison.

## Where the lab lost the edit

| Lab output | Local time | What the frames show |
| --- | ---: | --- |
| Round 1, clip 3 | 7.17 s | Two stacked views show the same interviewee. The gaming composition treats the interview as a facecam. |
| Round 1, clip 9 | 11.57 s | A sentence continues while the frame centers on furniture. |
| Round 2, clip 13 | 7.36 s and 38.01 s | Tiny text competes with the speaker's neck. The closing camera shrinks to a short landscape band in blurred padding. |
| Round 3, motivational, luxury and experimental versions | 13.65 s and 26.45 s | These styles follow the same sequence of close and wide views. The small words at the wide cut weaken the distinction between treatments. |
| Round 3, Vox version | 7.65 s and 21.56 s | The decorative graphics draw attention away from the interview. The latter emphasizes a spoken word without explaining it. |
| Round 4, final and mobile | 13.49 s and 38.01 s | The italic word sits just under the mouth. A later wide shot spends most of the viewport on blurred room texture. |
| Round 5, held-out H2 / H3 | 9.09 s / 12.84 s | Both show the same undersized wide treatment. H1 at 16.02 s displays “SKA,” a cached transcript token that needs a human transcription check. |

The existing Round 1–4 comparison uses different source in-points. It also runs out of video frames before the container duration reported by FFprobe. The new comparisons replay the same source span with the old style on the left and Studio Podcast on the right. Full-stream decode and frame sampling are separate from watching a video with sound. The local audio extraction tool returned audio, but this review session lacked audio perception.

## What changed in the engine

- At 18 seconds in the new documentary cut, both guests and the source logo are visible. An earlier draft cropped onto the coffee table at the same timestamp. A limited number of landmarks near a camera cut had dominated an otherwise empty observation window.
- The portrait compositor bounds the subject lookup by actual source cuts. Studio Podcast uses a robust face layout for each cut, removing frame-to-frame resizing caused by sparse face detections. Small or missing faces retain the wide camera in a designed matte. This preserves the source edges on wide shots. Tests exercise a camera cut and the lower graphic strip.
- Single-word captions occupy disjoint intervals. Studio Podcast now uses a fixed optical baseline, metric-based word fitting, ivory display type and a glyph-local shadow sampled against the picture. A drop in the caption track leaves the frame clear. The browser remains a separate caption implementation with its fixed HTML and isolated environment.
- The existing GraphicsTimeline now supports bounded, deterministic reveal and opacity tracks for its opening title. Trim revisions carry the original animation phase. The native renderer uses the same authored title for live still preview and video render. Full camera and caption placement parity with still preview remains open.
- The documentary graphic links a quoted offer and term within the same utterance. Each value appears after the corresponding word is spoken. The values describe an offer discussed in the interview. The other flagship edits give the speakers room with no scheduled burns, fake reactions, archival footage, or added music.
- Scene-shift heuristics, optional GrabCut matting, audio effects and the heuristic/embedding-based moment ranker remain in the broader pipeline. Review and Autopilot still use the existing render path. Generated footage stays local.

## Architecture choice

- LumReels' `edit/edl.mjs` separates source timestamps from output frames and audio samples. Its capture pipeline and HyperFrames' time-driven HTML compositions illustrate how to render nested visual layers. Keep ClipFlow's validated timeline and native renderer for bounded overlays. Use the existing offline Chromium path when an HTML composition warrants it. [LumReels](https://github.com/lumtekvn/lumreels) · [HyperFrames](https://github.com/heygen-com/hyperframes)
- AskEditor's `words_behind.py` tests visible ink against a sampled output-space person matte. Its `speakers.py` correlates mouth activity with voiced level and onset, then snaps switches to pauses. These are stronger next steps for depth and uncertain studio angles than increasing the GrabCut iteration count. The reviewed LumReels and AskEditor checkouts use MIT licenses. This branch incorporates design ideas and uses ClipFlow's own implementation. [AskEditor](https://github.com/AskEditor/ai-video-editing-skills)
- Remotion derives animation state from a frame index. GSAP supports seeking a nested timeline and Skia supports layer and mask composition. The opening title only needs two tracks and an alpha mask, which ClipFlow can evaluate in process while FFmpeg encodes with VideoToolbox. Consider richer Skia or Core Image layers after measuring source-to-alpha memory and export cost. [Remotion frame clock](https://www.remotion.dev/docs/use-current-frame) · [GSAP timeline](https://gsap.com/docs/v3/GSAP/gsap.timeline%28%29/) · [Skia layered rendering](https://github.com/google/skia/blob/main/include/core/SkCanvas.h) · [FFmpeg compositing filters](https://ffmpeg.org/ffmpeg-filters.html)

## Editorial decisions

| Edit | Source span | Treatment |
| --- | --- | --- |
| Beyond the game | 2238.900–2260.430 s | Open on the question about being number one, let the existing camera sequence play and end on the connection with people. |
| Speaking about grief | 1312.320–1354.730 s | Keep the interviewer's question for context. Hold the existing close shots and natural pauses. Omit the title, additional score and transitions. |
| The Saudi offer | 4363.650–4395.470 s | Use the interviewer’s question, show the quoted amount and term in a compact graphic, and keep the exchange about playing at the highest level and financial motivation. |

## Reproducing on the M1

Select **Studio Podcast** in Style Studio, choose one word at a time and use the editorial graphics renderer for captions that adapt to the actual picture. Use an opening title only where it helps. For the three specific cuts, pass an existing local lab directory to the render script. It creates a SQLite backup in a separate output directory and calls the normal editor service.

```bash
PYTHONPATH=backend .venv/bin/python scripts/render_ronaldo_overhaul.py \
  /absolute/path/to/data/ronaldo-lab data/pro-review motivation --quality final
```

Use `emotional`, `editorial` or `holdout` for the other source spans. The source paths saved by the lab must still resolve locally. Start the app using `scripts/start.sh` after preparing its virtual environment and frontend dependencies as documented in the README.

## Still open

- Verify individual whispered or fast tokens against the sound by ear. Word-timed speech cannot appear when its window falls entirely between two video frames.
- The low-confidence wide layout still occupies a short landscape band. Angle recognition and stabilization need evaluation on sources with fast edits, moving cameras and absent or unreliable scene metadata.
- Match live preview to the full computed camera plan. Add temporal person mattes and validated contrast, face obstruction and jitter checks on decoded frames. Detailed reference timing and optical flow are estimates from sparse samples.
- A full general-purpose compositor, content-aware effects beyond the illustrated cases, native person segmentation and a professional auditory review remain open. Artistic approval belongs to the user.

## Verification

The initial full run completed with 92 passing tests and two failures. The new title regression caught a shadow beyond the bottom safe zone. The new worktree also lacked the installed Playwright dependency, so the browser integration fell back to native rendering. The title now clips its entire alpha layer to the safe area, and the locked Playwright dependency was made available locally. The final targeted rerun passed all 18 tests in the reference, camera, graphics, sound and QC modules, including both original failures. A second full-suite run was outside this review cycle.

The three 1080×1920 exports were encoded with VideoToolbox. On the motivational export, the re-encoded dialogue measured −14.1 LUFS and −1.5 dBTP. The preceding version reached 0.0 dBTP because FFmpeg’s limiter restored gain after normalization. The three voiced waveform windows in the final motivational export aligned to within 0.1 ms of the corresponding source audio. This verifies the audio cut clock separately from word recognition and visual lip sync.

| Local export | Frames fully decoded | Render wall time | Dialogue loudness | True peak |
| --- | ---: | ---: | ---: | ---: |
| Beyond the game | 538 | 41.02 s | −14.1 LUFS | −1.5 dBTP |
| Speaking about grief | 1060 | 76.30 s | −14.1 LUFS | −1.4 dBTP |
| The Saudi offer | 795 | 88.82 s | −14.5 LUFS | −1.5 dBTP |

Final wall times include startup and concurrent regression or render work. Across the three finals, the caption timeline allowed at most one spoken word per video frame. One of 99 offer-clip words fell between The Saudi offer's 25 fps frames. Matching voiced windows in all three exports measured within 0.1 ms of the source audio. Visual inspection used phone-sized samples from across each cut. Transcription accuracy and audio impressions require human review.

The local Samsung product reference produced 16 detected shots in its analysis window. Sparse OCR could not establish a recurring spoken-caption format. The relevant visible reference principle was timing graphics to explain the subject. Its fast product montage does not transfer directly to a quiet interview.

The held-out transfer-offer excerpt also rendered through the final branch. Its 33.33-second 540×960 draft passed full-stream FFmpeg decode and measured −17.1 LUFS and −1.0 dBTP. The measured film and motion coverage is limited to these interview excerpts and the sample product reference.
