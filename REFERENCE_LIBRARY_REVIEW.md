# Reference-led Ronaldo cut

## Observed references

Times below are player-clock samples. A sampled frame establishes what was visible at that time. It cannot establish the exact onset of an effect between samples.

| Reference | Player time | What was visible | ClipFlow decision |
| --- | --- | --- | --- |
| Creative Dibakar, original Short | Opening | Two separately framed before-and-after windows beneath their labels. The processed shot is closer, with deeper shadows. A separate tilted timeline occupies the lower area. | Give supporting material its own space and keep the footage readable inside its own window. |
| Same Short | 15.73 s | The same speaker is framed tighter on the right. “JO” is visible on the shirt below the hand and chin. The visible glyphs occupy roughly 4% of the after-panel height. | Use a steady caption lane below the face. Keep scale and styling consistent across spoken words. |
| Same Short | 20.68 s | The tighter portrait holds while the caption expands to several words. Earlier playback also showed a supporting image behind the speaker in the processed view. | Let a graphic carry context for a brief beat, then give the speaker the full frame again. ClipFlow retains the requested single-word caption timing. |
| Trending Podcast Edits in After Effects | Opening to 0:01 | Large condensed text occupies nearly half the picture height. The presenter visibly occludes part of it. | Treat the title and the live picture as independently composited layers. |
| Same tutorial | 6.80 s | A compact blue photo-and-type panel occupies the empty area to the presenter’s left. | Use layout to protect the face and prioritize the part of the image carrying information. |
| Same tutorial | 20.78 s | The panel has cleared and the presenter is holding the frame. | End supporting graphics promptly after their job is done. |
| Minimal Text Animation Podcast Reel | 4.28 s | The opening examples show three treatments. The middle uses a mixed serif and sans composition over a portrait. The right uses a colored field and a circular image mask with left-aligned text. | Reserve display serif for the key fact, keep spoken text sans serif, and treat the supporting picture as a defined viewport. |

Video samples did not establish exact transition durations, fonts, audio choices, cut counts or curves for these references. Preroll was excluded. No reference footage, photos, colors or motion assets were reused. [Original Short](https://youtube.com/shorts/HGyitdOwwws) · [After Effects tutorial](https://www.youtube.com/watch?v=hdydDnAFNWg) · [Minimal text tutorial](https://www.youtube.com/watch?v=eqFnxLFqDh0)

## Sources applied

- Adobe separates text shape, animator properties and the selector shaping their range. The native caption now moves its glyph alpha behind a fixed baseline matte during the attack. Adjacent cues retain exclusive timing. [After Effects text animation](https://helpx.adobe.com/after-effects/desktop/animating-text/text-animation/animating-text.html)
- HyperFrames' motion guide treats a graphic as a short unit of meaning with a clean hold. The reviewed checkout at `23fecec` implements time-seeking and layer isolation in `packages/shader-transitions/src/engineModePageComposite.ts`. The local insert uses cached paper, original moving footage and two separate ink layers. Entry and exit use a time-driven matte. [HyperFrames motion graphics](https://github.com/heygen-com/hyperframes/blob/main/docs/guides/motion-graphics.mdx) · [HyperFrames compositor](https://github.com/heygen-com/hyperframes/blob/main/packages/shader-transitions/src/engineModePageComposite.ts)
- The podcast workflow guides separate cuts and story pacing from caption and color finishing. The new version ends after Ronaldo gives a reason, ahead of the next interviewer question. The graphic exits on a source cut close to its original end time. [Cutback interview workflow](https://cutback.video/blog/the-complete-guide-to-podcast-interview-editing-in-2025-(manual-premiere-pro-ai-workflows)) · [Podcast video workflow](https://www.video-editor.com/blog/how-to-edit-a-podcast-video)
- The Vox explainer resources put typography and layered imagery in service of one idea. The amount and term are shown as parts of one quoted offer. The graphic keeps the source picture and any visible branding inside its live window. [Kapwing explainer walkthrough](https://www.kapwing.com/resources/how-to-make-informational-videos-like-vox/) · [Vox editing discussion](https://www.reddit.com/r/EditLikeVoxLovers/comments/rejrko/how_to_edit_like_vox/)
- Remotion and GSAP support clamped time evaluation, consistent with ClipFlow’s native output-clock renderer. MediaPipe confidence masks and AskEditor’s subject-placement pass are relevant to future person holdouts. This iteration masks typography and scene layers. Skin and hair segmentation require a separate review. [Remotion interpolation](https://www.remotion.dev/docs/interpolate) · [GSAP Timeline](https://gsap.com/docs/v3/GSAP/Timeline/) · [MediaPipe segmentation](https://developers.google.com/edge/mediapipe/solutions/vision/image_segmenter) · [AskEditor](https://github.com/AskEditor/ai-video-editing-skills)
- Texturelabs describes burn effects as several interacting processes, including heat distortion and embers. The dialogue passage uses the simpler editorial wipe. Adobe’s ducking documentation informed the decision to leave the dialogue unscored in this version. [Texturelabs burn tutorial](https://texturelabs.org/tutorials/burn-transition-after-effects-tutorial/) · [Premiere audio ducking](https://helpx.adobe.com/premiere/desktop/add-audio-effects/adjust-volume-and-levels/automatically-duck-audio.html)

The requested HyperFrames transitions overview was unavailable at its supplied path. The corresponding implementation was available in the checkout. The LumReels gallery and linked Premiere multicamera page did not resolve through the research tool. LumReels source was available and had previously been reviewed for source-clock edit decisions. The additional creator channels and longer editing essays did not receive a frame-by-frame pass in this iteration. [LumReels source](https://github.com/lumtekvn/lumreels)

## Editorial map

The 15.616-second selection uses source time 4363.650–4379.266 and ends after Ronaldo’s response, just before the following wide shot.

| Output time | Editorial operation |
| --- | --- |
| 0:00–0:03.325 | Open directly on the interviewer asking about the offer. |
| 0:03.325 | Start the paper insert once the currency is spoken. The live picture continues in its own window and the amount is revealed through a separate ink mask. |
| 0:05.405 | Reveal the term upon completion of the spoken duration. |
| 0:07.590 | Leave the insert at the source camera cut. Let the reaction and answer determine the rhythm. |
| 0:15.616 | End on the last complete statement before the next question. |

The comparison uses the same overlapping source interval from Antigravity’s Round 3 Vox cut and this version. Audio is from the new edit. Both deliverable files and the production source remain local.

```bash
PYTHONPATH=backend .venv/bin/python scripts/render_ronaldo_overhaul.py \
  /absolute/path/to/data/ronaldo-lab data/reference-cut reference-offer --quality final
```

The first draft dissolved the portrait over the inset and briefly doubled the face. The next review moved to a spatial wipe and tied the ink color to the wipe’s coverage. Cue visibility is sampled at the center of each frame, using the original cached timings. This exposes a 20 ms country-name cue that the earlier frame-edge sampling skipped. The local phone export is 360×640. The full export uses VideoToolbox at 1080×1920 and retains source dialogue with no added soundtrack.
