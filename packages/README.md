# ClipFlow developer packages

These Node.js modules work independently of the React interface. Each ships with TypeScript declarations and zero runtime dependencies.

| Package | Use |
| --- | --- |
| [@ayan645/clipflow-client](client/README.md) | Read local clip, moment and job data |
| [@ayan645/clipflow-captions](captions/README.md) | Convert output word timings into SRT or WebVTT |

## Export captions from a rendered clip

Install both packages using their setup instructions. Start ClipFlow and save this script as `export.mjs`. Run `node export.mjs 12` with the ID of a rendered clip.

```js
import { writeFile } from 'node:fs/promises';
import { createClient } from '@ayan645/clipflow-client';
import { toWebVtt } from '@ayan645/clipflow-captions';

const clip = await createClient().clip(Number(process.argv[2]));
if (clip.render_status !== 'rendered' || !clip.captions_override?.length) {
  throw new Error('Choose a rendered clip with timed captions.');
}
await writeFile(`clip-${clip.id}.vtt`, toWebVtt(clip.captions_override), { flag: 'wx' });
```

The file is created locally. Existing files are protected. Review caption timing against the video before distribution.

## Development

From the repository root with Node.js 22 or newer, run the tests and inspect the package contents.

```bash
node --test packages/client/test.js packages/captions/test.js
(cd packages/client && npm pack --dry-run)
(cd packages/captions && npm pack --dry-run)
```

Only the manifest, README, runtime module and declaration file belong in each archive. Keep registry credentials outside the repository.

## Releases

The [publishing workflow](../.github/workflows/publish-packages.yml) targets GitHub Packages only. Bump the affected package version and update its example install command. Run the workflow manually from `main`, or include `[publish packages]` in the commit message when updating a package manifest on `main`. Both archives must pass tests and file checks. The workflow checks each registry checksum against the packed file and leaves existing versions intact.
