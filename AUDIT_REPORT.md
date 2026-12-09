# ClipFlow AI audit

Reviewed December 9, 2026 on the 8 GB M1. This directory has no Git history. The initial findings below were recorded before application edits. Scope included the seven React pages, shared client, FastAPI routers and schemas, all service and worker modules, SQLite models and runtime data inventory, manifests, local environment, startup scripts, tests and both project guides. The supplied SQLite database contained four editing templates and no campaigns, sources, jobs, clips or earnings. No production revenue can be inferred from it.

## Ranked initial findings

| Priority | Area | Evidence and business consequence |
|---|---|---|
| Critical | Duplicate external actions | Distribution execution accepts any job status and commits “publishing” without a conditional claim. Repeated clicks, scheduler races or replay after interruption can issue the same upload twice. Diagnosed by inspection, without a live upload. |
| High | Approval and stale media | Structural edits reset review but leave the old MP4 marked rendered. Approval validates against that file. Title, description and campaign edits can retain approval. Scheduled execution trusts a past approval after rights or campaign terms change. Source scope check also accepts unassigned clips from restricted footage. |
| High | Credentials and local API boundary | A caller-selected feed URL receives the configured bearer token. CORS response headers alone do not enforce mutation origins. Local endpoints can write the vault, enqueue publication and delete artifacts. Source/config scan found test credentials and named secret slots, no recognizable live credential. No account keys were tested. |
| High | Dev server dependencies | Baseline npm audit reported a high Vite finding and moderate esbuild finding in build/dev dependencies. The production bundle is served by FastAPI. |
| High | Render reliability and memory | Both raw-video processes log to unread pipes during encoding. Errors can strand FFmpeg or leave a clip marked rendering. The decoder exit code is ignored. At 1080 pixels wide each retained subtitle strip costs about 2.14 MiB per word state. Timeline edits retain caption overrides from a different cut. Half-frame inclusion on both ends of every keep interval can accumulate A/V drift. |
| High | Financial correctness | Omitted remaining budget reaches float(None) in the HTTP create path. Future start dates and unknown statuses pass eligibility. Explicit zero payout caps are ignored. A feed can drop a zero CPM update. The latest platform overwrites other platforms’ performance for the same clip. Campaign breakdown selects one earnings stage for a whole group. |
| High | Source and job integrity | Invalid content can throw an unhandled FFprobe error or be accepted with zero video dimensions. Uploads and downloads with the same filename share temporary paths. SQLite read-then-insert dedup and process-local job claims race. JSON decoding outside the handler exception boundary can stop the worker. |
| High | External status accuracy | TikTok returns an asynchronous publish ID and the app immediately records a publication and creates a submission item. Instagram creation ignores public_video_url from the request, and publishes the container immediately. YouTube caches access tokens without expiry and loads the full video into memory. Provider success paths were not run. [TikTok status contract](https://developers.tiktok.com/docs/en/content-posting-api-reference-get-video-status) |
| Medium | Highlight selection | Prompt truncation at 48,000 characters excludes later speech. Repeated requests can pay twice and append duplicate candidates. Generated quotes can fail grounding and still be saved. Scores are heuristics or model judgments. No retention observations drive them. |
| Medium | Transcription and tracking | Segment-only output invents uniformly spaced word times with probability 1.0. Silence can elicit Whisper hallucinations. Landmark tracking uses horizontal buckets and mouth motion without speaker diarization. Detector fallback chooses the largest face. Reframing quality needs simultaneous speaking-face footage. |
| Medium | UI and operations | Dashboard refresh translates failures into empty arrays or zero-like states. Editor polls can replace unsaved fields. Settings changes live only in process, cache_max_gb is informational, disk usage rescans the tree, and each status request reprobes hardware and imports ML libraries. Queue summaries count only the last 200 jobs. |
| Medium | Campaign and earnings assumptions | URL imports infer remaining budget from total budget and required tags from page text. Submission checklists mark unverified steps complete. Campaign-wide caps, cash vs accrued income, creator time and eligibility evidence need an explicit accounting policy. A manual entry is operator data. |
| Medium | Storage and long-running work | Export ZIP writes directly to its final name. Cache cleanup can overlap workers. Local zero-copy sources can change after hashing. File downloads have no byte quota. There is no schema migration framework. Shutdown and recovery assume one server process. |
| Low | Maintainability | Repeated source segment counts materialize IDs, duplicate date/JSON helper logic, and two payout implementations can diverge. Generated bytecode and package metadata are present in the supplied directory. UI dependencies are in use. |

## Baseline evidence

All 13 original tests passed. They include real FFmpeg encodes but seed transcript rows and mock the campaign HTTP refusal. The original suite did not establish working ASR, a paid model call, a provider upload or receipt of money. A separate loopback run used generated speech, real MLX and manually entered fixture metrics. See BENCHMARK_REPORT.md for workload details and post-fix verification.

## Follow-up review of Phase 2A–2F

The original audit preceded Git initialization. The follow-up reviewed the six feature commits ending at ef58e14. They add draft rendering, B-roll, geographic and account eligibility, campaign imports, production automation, spend estimates and cache eviction. Those additions supersede the original findings about fixed-length prompt truncation and an informational cache quota.

Three defects in the new automation and financial paths were corrected.

- Autopilot checked that rights existed but could process footage for a campaign outside the source ledger. It now checks the specific campaign before transcription, highlight detection or rendering.
- A run that found no new highlights could silently produce clips from an old analysis, even for another campaign. Selection now uses only candidate IDs returned by this detection run, including reused matching candidates.
- Rankings included fixed pay, while recording performance omitted it. Estimates now apply the fixed amount once per clip, add qualifying CPM revenue, then apply caps and fees. The approved and paid fields still require separate entries.

### Remaining priorities

1. **High.** Autopilot can create an extra clip if a multi-clip job stops after one render and is retried. Persist a per-job manifest with completed candidate IDs before extending unattended batch use.
2. **High.** Provider credentials, publication confirmation and platform-specific approval requirements still require authorized live verification. TikTok processing can require manual reconciliation. Keep manual export available.
3. **Medium.** Campaign-wide payout allocation across multiple clips and verification of partner-reported budgets remain open. Financial records in fixture tests are synthetic. No actual earnings or revenue lift were measured.
4. **Medium.** Draft eviction, long voiced passages across chunk boundaries, overlapping speakers and multilingual word alignment need representative creator footage. Static moving portraits test crop placement only.

The follow-up suite passed all 54 tests, including three new regressions. The React production build also passed. The two Autopilot selection/permission regressions use controlled service inputs. The live five-file run and separate Autopilot draft used actual MLX, FFmpeg and SQLite. See the benchmark report for their outcomes.
