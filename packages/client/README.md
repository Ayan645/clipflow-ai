# ClipFlow client

Read clips, candidate moments and job progress from a running [ClipFlow AI](https://github.com/Ayan645/clipflow-ai) workstation. The client uses GET requests only.

## Install

Requires Node.js 22 or newer. Both JavaScript modules and TypeScript declarations are included. Configure the GitHub Packages scope and [authenticate with read access](https://docs.github.com/en/packages/working-with-a-github-packages-registry/working-with-the-npm-registry#authenticating-to-github-packages).

```bash
npm config set @ayan645:registry https://npm.pkg.github.com --location=project
npm install @ayan645/clipflow-client@0.1.0
```

Start ClipFlow locally and save the example as `review.mjs`. Run `node review.mjs`.

```js
import { createClient } from '@ayan645/clipflow-client';

const api = createClient();
console.log(await api.health());
const clips = await api.clips();
console.table(clips.map(({ id, title, render_status, review_status }) =>
  ({ id, title, render_status, review_status })));
```

## API

| Method | Result |
| --- | --- |
| `health()` | Service name and health status |
| `clips()`, `clip(id)` | Clip summaries or one detailed clip |
| `moments({ sourceId, campaignId })` | Candidate moments filtered by either or both optional IDs |
| `jobs()`, `job(id)` | Recent background jobs or the status of a single job |

The default connection is `http://127.0.0.1:8742` with a ten-second timeout. Change ports with `createClient({ baseUrl: 'http://localhost:9000', timeoutMs: 5000 })`. The client accepts local origins only and refuses redirects.

IDs must be positive integers. HTTP failures throw `ClipFlowError` with a numeric `status`. Network failures and timeouts propagate from Fetch. Clip detail may include local paths and transcripts. Keep that output private.

[Project](https://github.com/Ayan645/clipflow-ai) · [Report an issue](https://github.com/Ayan645/clipflow-ai/issues)
