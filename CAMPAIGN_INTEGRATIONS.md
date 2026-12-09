# ClipFlow AI — Clipping Marketplace & Campaign Integration Architecture

ClipFlow AI strictly adheres to official developer APIs, permitted public open datasets, and explicit user-assisted imports. It **never** automates logins, circumvents Cloudflare/Turnstile/CAPTCHA checks, or scrapes gated dashboards.

## Marketplace Integration Matrix

| Marketplace | Official Public API / Open Data | Compliance & Access Boundary | ClipFlow AI Support Status |
|---|---|---|---|
| **Whop Content Rewards** (`https://whop.com/content-rewards/`) | Official REST API (`https://api.whop.com/api/v1`), webhooks, `Api-Version-Date` header | API keys (`WHOP_API_KEY`) serve storefront/creator app webhooks & developer endpoints; clipper bounty discovery/submissions remain web-portal workflows unless partner-enabled | **Supported (Permitted API / Assisted Import)**: `POST /api/campaigns/import-assisted`, `POST /api/campaigns/import-url` (refuses auth/CAPTCHA), optional authenticated JSON feed sync (`campaign_feed_api_key`) |
| **Clipster** (`https://www.clipster.com`, formerly `clipster.gg`) | Private campaign platform dashboard; public listings mirrored in ClippingAlpha (`board=Clipster`) | Applications, submissions, and payout approvals remain web-portal workflows with no public open bounty API | **Supported (Assisted Import / ClippingAlpha Mirror)**: Paste brief / public metadata + unverified field flagging |
| **Vyro** (`https://vyro.com`) | Web platform dashboard; public listings partially indexed by ClippingAlpha (`board=Vyro`) | Campaign applications, clip URL submissions, and payout approvals are gated inside the Vyro dashboard to prevent automation fraud | **Supported (Assisted Brief Import + Manual Queue)**: Extract pasted terms safely, flag unverified requirements, route exports to Manual Submission Queue |
| **Musubi** (`https://musubiclip.com`) | None (creator onboarding and Indian UPI payouts inside mobile/web portal) | Creators apply inside portal and withdraw via UPI; no public API exists | **Supported (India-Ready Assisted Import)**: Supports India creator domicile (`IN`), INR/USD assisted brief extraction, unverified term flagging |
| **ClipGrow** (`https://clipgrow.in`) | None (managed creator agency & distribution network) | Brand retainers and asset folders shared directly with approved clippers; no open self-serve API | **Supported (Local Asset + Assisted Brief Import)**: Track approved source folder permissions and campaign brief terms locally |
| **ClippingAlpha** (`https://clippingalpha.com`, `https://github.com/ClippingAlpha/clipping-market-data`) | Open **CC BY 4.0** monthly CSVs (`data/csv/campaigns-YYYY-MM.csv`), daily JSON (`clippingalpha.com/data/market/daily.json`), and public `.html`/`.md` campaign pages | Open, explicitly licensed (`CC BY 4.0`, requires attribution: `Data: ClippingAlpha (clippingalpha.com)`) market dataset; CSV excludes rates/budgets which are hydrated from each campaign's public page | **Supported (Direct Permitted Sync)**: `POST /api/campaigns/sync-open-index` imports live active clipping campaigns with official page verification, audience geo extraction, CC BY 4.0 attribution, and unverified rule flagging |

## Design Principles Enforced in Code

1. **Creator vs Audience Geography Separation**: Indian creators (`creator_country="IN"`) can evaluate campaigns targeting `US`, `GB`, or `GLOBAL` viewers separately from creator domicile blocks.
2. **Risk-Adjusted Revenue Ranking**: Campaigns are ranked by `risk_adjusted_rev_per_hour_usd`, combining net CPM after platform fees, fixed pay, minimum view thresholds, approval probability, remaining budget health, and estimated active work hours by production difficulty.
3. **Zero Silent Assumptions**: Any field not verified in an official payload or explicit user edit stays listed in `unverified_fields` and blocks one-click approval until verified.
4. **Submission Queue Honesty**: Where marketplaces require manual web-portal submission (Vyro, Musubi, Content Rewards, ClipGrow), ClipFlow prepares compliant MP4s + captions + ZIP metadata bundles and tracks submission checklists rather than faking API uploads.
