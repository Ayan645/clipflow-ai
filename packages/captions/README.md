# ClipFlow captions

Convert timed words into single-word SRT or WebVTT cues. The conversion runs entirely in memory and preserves silence between words.

## Install

Requires Node.js 22 or newer. Both JavaScript modules and TypeScript declarations are included. Configure the GitHub Packages scope and [authenticate with read access](https://docs.github.com/en/packages/working-with-a-github-packages-registry/working-with-the-npm-registry#authenticating-to-github-packages).

```bash
npm config set @ayan645:registry https://npm.pkg.github.com --location=project
npm install @ayan645/clipflow-captions@0.1.0
```

## Example

```js
import { toSrt, toWebVtt, wordCues } from '@ayan645/clipflow-captions';

const words = [
  { word: 'Wait', start: 0.02, end: 0.30 },
  { word: 'now', start: 0.70, end: 1.36 }
];

console.log(toSrt(words));
console.log(toWebVtt(words));
console.log(wordCues(words)); // [{ text: 'Wait', startMs: 20, endMs: 300 }, ...]
```

## Timing contract

- Supply one word per token with start and end times in seconds on the **output** timeline. For a rendered ClipFlow clip, use `captions_override`. The `source_words` timestamps refer to the original recording.
- Times round to the nearest millisecond. An overlapping cue ends when the next word starts. Gaps stay empty. Inputs are left unchanged.
- Blank tokens are skipped. Multi-word tokens, invalid ranges, zero-duration words and duplicate or decreasing start times throw an error. Correct the timing upstream before exporting.
- `toSrt` and `toWebVtt` return UTF-8-compatible strings. `wordCues` returns plain objects for custom renderers.

[Project](https://github.com/Ayan645/clipflow-ai) · [Report an issue](https://github.com/Ayan645/clipflow-ai/issues)
