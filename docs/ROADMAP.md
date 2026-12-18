# ClipFlow AI · Editing roadmap

[Project overview](../README.md) · [Open issues](https://github.com/Ayan645/clipflow-ai/issues) · [Pull requests](https://github.com/Ayan645/clipflow-ai/pulls) · [Contributor guide](../CONTRIBUTING.md)

## Next milestone · A short that stands on its own

A viewer should understand the setup, see the reaction and hear the payoff on a phone without needing the original recording. The editor should be able to trace each change back to a moment in the source.

The base workflow on `main` covers local ingestion, candidate selection, portrait renders, review and export. The following items are improvement targets. Each issue contains its acceptance criteria and review method.

| Work item | Decision to test | Evidence for review |
| --- | --- | --- |
| [#3 · Story boundaries](https://github.com/Ayan645/clipflow-ai/issues/3) | Which seconds are necessary for the payoff to make sense? | First and last frames, source timecodes and a viewer’s summary |
| [#4 · Framing and captions](https://github.com/Ayan645/clipflow-ai/issues/4) | Where can the viewer see the reaction and read the current word? | Phone-size playback through a speaker change and a silence |
| [#5 · Motion graphics](https://github.com/Ayan645/clipflow-ai/issues/5) | Does a visual explanation help at this exact beat? | Identical cuts with graphics on and off, plus a captions-off check |
| [#6 · Sound](https://github.com/Ayan645/clipflow-ai/issues/6) | Can the viewer hear the edit when it should be seamless? | Matched-volume comparison, loudness and true peak |

Start with the story. Once the cut is stable, framing, graphics and sound can be tested against the same timeline. Review the combined edit again because individually useful changes may compete for attention.

## Related development

- [#2 · Human-editor overhaul](https://github.com/Ayan645/clipflow-ai/pull/2) covers editing experiments. Reuse relevant work before building another implementation.
- [#1 · Campaign and revenue workflow](https://github.com/Ayan645/clipflow-ai/pull/1) covers the wider product. Review its scope separately from creative quality.

Use the linked pull requests for current merge status. A branch demo is evidence of an experiment. A feature belongs in the setup guide once it is available on the default branch.

## How work moves

| Status | Entry condition |
| --- | --- |
| Todo | The issue describes a viewer problem and a way to check the result. |
| In progress | Someone is working on a change or reviewing a linked pull request. Record the baseline revision and the scope. |
| Done | The fix has landed, automated checks pass and the playback review is recorded. If an item is dropped, close it with the reason. |

## Playback review

1. Choose authorized material and record the baseline commit, source time range and export settings privately. Save an unchanged reference cut.
2. Change one decision at a time. Use a 540 × 960 draft where supported. Compare the same interval unless the boundaries themselves are under test.
3. Watch the whole edit at normal speed, then inspect questionable frames. Review technical integrity, composition, story and audio separately.
4. Repeat on different footage held back during development. Record where a manual intervention was necessary.
5. Check the final 1080 × 1920 export for sync and readability. Confirm rights and human approval before distribution.

Report observations with timecodes. Claims about retention require audience data. Keep source footage, raw transcripts, private logs and renders out of public issues.
