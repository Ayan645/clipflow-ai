# People-first podcast editing and link-to-shorts workflows

## What informed the edit

Podcast editors describe syncing the audio, building the story in a rough cut, then deciding when the picture needs a new angle. Advice for remote interviews favors a full-frame speaker, a cut for a meaningful reaction, and a vertical stack when the exchange requires both faces. These are practitioner reports and workflow examples. [Editing a first multicamera podcast](https://www.reddit.com/r/davinciresolve/comments/1tgpqi7/edited_my_first_professional_podcast_video_the/) · [Short-form interviews discussion](https://www.reddit.com/r/podcasting/comments/1yb8zh6/how_do_you_make_engaging_shortform_clips_from/) · [Podcast editing workflow](https://www.video-editor.com/blog/how-to-edit-a-podcast-video)

The Ronaldo cut retains the question, the difficult reply and the reason for staying. At about 0:03.55 the source cuts wide. Two authored crops from that same synchronized frame keep the host and guest much larger on a phone. The host's original corner logo is in the upper crop. The amount and term animate below the people and fade before the isolated reply. The source’s next closeup and the guest’s answer play on their own. No alternate camera footage or outside B-roll is used.

The authored wide-camera interval is specific to this source. The lower graphic is reusable and separates the quoted amount and term using the existing word clock. The renderer and still preview consume the same reframe override. Overlay restrictions and preservation of the original edit remain governed by ClipFlow's campaign configuration.

## What commercial link tools advertise

| Product | Documented workflow | Relevant design choice |
| --- | --- | --- |
| OpusClip | Paste a YouTube link, find clips from a prompt, reframe, add captions and optionally add B-roll. ClipAnything advertises visual and audio signals beyond the transcript. | Use visual evidence when deciding what the crop needs to show. [OpusClip](https://www.opus.pro/) · [ClipAnything](https://www.opus.pro/clipanything) |
| Klap | Paste a URL, rank candidate moments, automatically choose a layout for speakers and other scene types, and correct the crop or transcript before export. | Make reframing an editable decision per shot. [Klap workflow](https://klap.app/how-it-works) |
| Vizard | Request clips from a YouTube link through connected tools. AI Edit uses transcript, speech, visual data and the chosen clip's framing. | Preserve the existing edit state when making a second pass. [Vizard link workflow](https://help.vizard.ai/en/articles/18710722-how-to-use-vizard-mcp) · [AI Edit](https://help.vizard.ai/en/articles/16658532-what-is-ai-edit) |
| Submagic | Magic Clips accepts a YouTube URL. Its finishing products advertise captions, zooms, graphics, B-roll and sound. Submagic also documents named caption templates, including MrBeast. | Treat typography as a separate choice from story beats and shot selection. [Magic Clips](https://care.submagic.co/en/article/how-to-use-magic-clips-step-by-step-guide-15mve5q/) · [Finishing features](https://www.submagic.co/ai-video-editor) · [Template names](https://care.submagic.co/en/article/how-to-use-submagics-api-jbyav2/) |

This is a documentation comparison. No footage was sent to those services and their output quality, speed and retention were not benchmarked. The current ClipFlow URL route consumes direct downloadable media and rejects HTML watch pages. A permitted YouTube-link ingest flow remains a separate product gap. Inside ClipFlow the person-led render uses the existing local-source, transcript and editor workflow.

Run from the branch with an existing authorized lab:

```bash
PYTHONPATH=backend .venv/bin/python scripts/render_ronaldo_overhaul.py \
  /absolute/path/to/data/ronaldo-lab data/person-led person-led-offer --quality final
```
