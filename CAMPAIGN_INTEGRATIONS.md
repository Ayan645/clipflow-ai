# ClipFlow AI — Clipping Marketplace & Campaign Integration Architecture

ClipFlow AI strictly adheres to official developer APIs, permitted public open datasets, and explicit user-assisted imports. It **never** automates logins, circumvents Cloudflare/Turnstile/CAPTCHA checks, or scrapes gated dashboards.

## Marketplace Integration Matrix

| Marketplace | Official Public API / Open Data | Compliance & Access Boundary | ClipFlow AI Support Status |
|---|---|---|---|
| **Whop Content Rewards** | Official REST API (`https://api.whop.com/api/v1`), webhooks, `Api-Version-Date` header | API keys (`WHOP_API_KEY`) serve storefront/creator app webhooks & developer endpoints; clipper bounty discovery/submissions remain web-portal workflows unless partner-enabled | **Supported (Permitted API / Assisted Import)**: `POST /api/campaigns/import-assisted`, `POST /api/campaigns/import-url` (refuses auth/CAPTCHA), optional authenticated JSON feed sync (`campaign_feed_api_key`) |
| **Clipster** (`clipster.cloud`) | Developer API keys (`rs_*`), webhooks, MCP (`https://clipster.cloud/api/mcp`) | Developer API/MCP manages clip rendering projects & webhooks rather than open third-party campaign submissions | **Supported (Assisted Import)**: Paste brief / URL metadata + unverified field flagging |
| **Vyro** (`vyro.co`) | None for clipping marketplace (`POST /v1/graphql` is unrelated automotive API) | Campaign applications, clip URL submissions, and payout approvals are gated inside the Vyro web dashboard to prevent automation fraud | **Supported (Assisted Brief Import + Manual Queue)**: Extract pasted terms safely, flag unverified requirements, route exports to Manual Submission Queue |
| **Musubi** (India UPI Clipping) | None (creator onboarding/payouts inside mobile/web portal) | Creators apply inside portal without follower minimums and withdraw via UPI; no public API exists | **Supported (India-Ready Assisted Import)**: Supports India creator domicile (`IN`), assisted brief extraction, unverified term flagging |
| **ClipGrow** (`clipgrow.in`) | None (managed creator agency & distribution network) | Brand retainers and asset folders shared directly with approved clippers; no open self-serve API | **Supported (Local Asset + Assisted Brief Import)**: Track approved source folder permissions and campaign brief terms locally |
| **ClippingAlpha** (`ClippingAlpha/clipping-market-data`) | Open CC BY 4.0 daily JSON index on GitHub + `clippingalpha-mcp` | Open, explicitly licensed (`CC BY 4.0`) market intelligence data tracking active campaigns, ClipCPM index, and remaining budgets | **Supported (Direct Permitted Sync)**: `POST /api/campaigns/sync-open-index` imports structured CC BY 4.0 campaign items with explicit verification timestamps & unverified compliance rule flags |

## Design Principles Enforced in Code

1. **Creator vs Audience Geography Separation**: Indian creators (`creator_country="IN"`) can evaluate campaigns targeting `US`, `GB`, or `GLOBAL` viewers separately from creator domicile blocks.
2. **Risk-Adjusted Revenue Ranking**: Campaigns are ranked by `risk_adjusted_rev_per_hour_usd`, combining net CPM after platform fees, fixed pay, minimum view thresholds, approval probability, remaining budget health, and estimated active work hours by production difficulty.
3. **Zero Silent Assumptions**: Any field not verified in an official payload or explicit user edit stays listed in `unverified_fields` and blocks one-click approval until verified.
4. **Submission Queue Honesty**: Where marketplaces require manual web-portal submission (Vyro, Musubi, Content Rewards, ClipGrow), ClipFlow prepares compliant MP4s + captions + ZIP metadata bundles and tracks submission checklists rather than faking API uploads.
