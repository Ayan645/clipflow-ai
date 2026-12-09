# ClipFlow AI — Before & After Rendered Samples

Generated on Apple M1 8 GB (`h264_videotoolbox`, explicit `bt709` SDR color tags).

## Aesthetic & Editing Quality Upgrade Samples (`compare_aesthetic_upgrade.py`)

Demonstrating legacy default vs. 10 editorial presets, optical film effects, beat film burns, opening hooks, and stacked gaming facecam + gameplay composition (`1080x1920`, `final`):

| File | Look / Feature Demonstrated | Quality | Resolution | Render Time | Preview Frame | Output Size | Layout / Encoder |
|---|---|---|---|---:|---:|---:|---|
| `before_legacy_karaoke.mp4` | BEFORE: Legacy generic yellow box captions | `final` | `1080x1920` | `2.753 s` | `30.5 ms` | `429.6 KB` | `single_speaker` / `h264_videotoolbox` |
| `after_modern_podcast.mp4` | AFTER: Modern Podcast (`Inter` hierarchy + `#D4F44B` emphasis + opening hook) | `final` | `1080x1920` | `~5.5 s` | `84.0 ms` | `447.0 KB` | `single_speaker` / `h264_videotoolbox` |
| `after_cinematic_editorial.mp4` | AFTER: Cinematic Editorial (3-tier serif/sans + `35mm` grain + Kodak warm + title card) | `final` | `1080x1920` | `9.969 s` | `72.9 ms` | `2740.5 KB` | `single_speaker` / `h264_videotoolbox` |
| `after_documentary.mp4` | AFTER: Documentary (`DM Sans` restraint + moody LUT + natural pacing) | `final` | `1080x1920` | `5.758 s` | `51.1 ms` | `2058.1 KB` | `single_speaker` / `h264_videotoolbox` |
| `after_luxury_editorial.mp4` | AFTER: Luxury Editorial (tracked eyebrow + italic `Playfair` + curved crimson brush underline) | `final` | `1080x1920` | `8.489 s` | `55.3 ms` | `2577.8 KB` | `single_speaker` / `h264_videotoolbox` |
| `after_vintage_film.mp4` | AFTER: Vintage Film (`16mm` grain + optical red-orange halation + edge light leaks + beat film burn) | `final` | `1080x1920` | `10.046 s` | `63.9 ms` | `2738.3 KB` | `single_speaker` / `h264_videotoolbox` |
| `after_streamer_reaction.mp4` | AFTER: Streamer Reaction (coral-orange stacked impact + onset motion blur + opening hook) | `final` | `1080x1920` | `4.844 s` | `42.6 ms` | `558.0 KB` | `single_speaker` / `h264_videotoolbox` |
| `after_kinetic_typography.mp4` | AFTER: Kinetic Typography (`Bebas Neue` + animated brush underline + film burn transition beat) | `final` | `1080x1920` | `4.590 s` | `38.3 ms` | `612.4 KB` | `single_speaker` / `h264_videotoolbox` |
| `after_emotional_storytelling.mp4` | AFTER: Emotional Storytelling (`Cormorant Garamond` italic + feathered title vignette + warm bloom) | `final` | `1080x1920` | `9.411 s` | `57.8 ms` | `2720.3 KB` | `single_speaker` / `h264_videotoolbox` |
| `after_gaming_facecam_split.mp4` | AFTER: Gaming VOD Split (34% corner facecam + 66% gameplay field + HUD-safe frosted captions + seam hook) | `final` | `1080x1920` | `1.670 s` | `23.5 ms` | `361.2 KB` | `gaming_facecam_split` / `h264_videotoolbox` |

---

## Phase 2B Preset & Quality Baseline Samples

| File | Template Preset | Quality | Resolution | Render Time | Size | Color / Layout |
|---|---|---|---:|---:|---:|---|
| `before_static_promo.mp4` | Campaign Branded Promo | `final` | `1080x1920` | `1.949 s` | `260.0 KB` | `bt709/bt709/bt709`, `single_speaker` |
| `after_dual_split_podcast.mp4` | Dual-Speaker Podcast Split | `final` | `1080x1920` | `3.514 s` | `213.8 KB` | `bt709/bt709/bt709`, `split_screen` |
| `after_business_executive.mp4` | Business & Founder Executive | `final` | `1080x1920` | `2.712 s` | `207.8 KB` | `bt709/bt709/bt709`, `single_speaker` (`clean_caption`, 0 zoom) |
| `after_tech_broll_final.mp4` | Tech & B-Roll Deep Dive | `final` | `1080x1920` | `4.283 s` | `230.3 KB` | `bt709/bt709/bt709`, `single_speaker` (B-roll 1.5–3.0s cutaway) |
| `after_tech_broll_draft.mp4` | Tech & B-Roll Deep Dive | `draft` | `540x960` | `2.851 s` | `158.1 KB` | `bt709/bt709/bt709`, `single_speaker` (540p fast preview) |
