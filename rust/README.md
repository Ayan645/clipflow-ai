# ClipFlow AI — Hybrid Rust Acceleration Layer

Rust is combined **alongside** Python (not a rewrite) to eliminate memory churn and speed up hot CPU paths on an 8 GB Apple Silicon MacBook Air M1. Every hook degrades gracefully to the existing Python implementation when the Rust binaries are absent or `CLIPFLOW_DISABLE_RUST=1` is set.

## Crates
- `clipflow-core`: Pure Rust library (`rayon`, `serde`, `serde_json`, `sha2`) implementing:
  - Single-pass parallel 3D `.cube` LUT + fused vignette/film grain (`fx.rs`)
  - Parallel BGR color stats and `frame_absdiff_mean` (`fx.rs`)
  - PCM16 RMS dBFS, crest dB, pause ratio, 200 ms `p10/p50/p90`, and energy-flux onset detection (`audio.rs`)
  - Pure-Rust radix-2 FFT procedural 48 kHz stereo SFX synthesis for the 8 core SFX (`sfx.rs`)
  - SHA-256 disk cache and `VIDEO.md` progressive-disclosure renderer (`videomd.rs`)
- `clipflow-native`: Optional PyO3 (`abi3-py310`) extension (`496 KB` stripped ARM64 `.so`) auto-loaded by `backend/clipflow/core/native.py`.
- `clipflow-scan`: Standalone native CLI (`683 KB` stripped ARM64 binary). Streams FFmpeg rawvideo/PCM pipes with an in-memory grayscale ring buffer for zero-subprocess exposure-flash separation and emits `VIDEO.md`, `json`, or `card`.

## Build & Test
```bash
# Build release binaries (requires rustup minimal toolchain)
cargo build --release --manifest-path rust/Cargo.toml --workspace
cp rust/target/release/libclipflow_native.dylib rust/target/release/clipflow_native.so

# Run Rust unit tests
cargo test --release --manifest-path rust/Cargo.toml -p clipflow-core

# Disable Rust hooks at runtime to force Python fallbacks
CLIPFLOW_DISABLE_RUST=1 pytest backend/tests/test_rust_native.py
```

## Standalone Scanner Usage
```bash
rust/target/release/clipflow-scan input.mp4 \
  --seconds 30 \
  --cache-dir data/cache \
  --format videomd \
  --min-gap 0.25
```

## Verified Apple M1 Benchmarks
- **`1080×1920` 33³ `.cube` 3D LUT:** Python/NumPy `887.28 ms/frame` (`1.1 FPS`) → Rust `18.69 ms/frame` (`53.5 FPS`, **`47.48×` faster**, max diff `1/255`).
- **Fused 3D LUT + vignette + grain:** Rust `27.92 ms/frame` (`35.8 FPS`, **`31.78×` faster** than Python LUT alone).
- **`clipflow-scan` vs Python `v2` (`reference_intelligence.py`):**
  - `film` (12s): `8.815s` / `457.22 MiB` → **`0.98s` / `42.23 MiB`** (`TP=4, FP=0, FN=0`, `1.877s` flash separated). Warm cache: `0.02s` / `1.70 MiB`.
  - `podcast` (12s): `11.137s` / `481.06 MiB` → **`0.43s` / `41.52 MiB`**.
  - `product` (10.5s): `8.204s` / `490.92 MiB` → **`0.28s` / `31.66 MiB`**.
  - `gaming` (4s synth): `7.650s` / `569.73 MiB` → **`0.22s` / `88.28 MiB`**.
  - `score_trailer` (33.6s): `18.536s` / `540.20 MiB` → **`2.26s` / `92.66 MiB`** (`24` cuts, `18` aligned offsets, all 5 fast drum cuts detected).
- **SFX synthesis (all 8 core 48 kHz stereo WAVs):** Python in-memory `107.16 ms` vs Rust incl. 8 WAV disk writes `160.94 ms` (`0.67×`). Newer Python-only AE SFX (`editorial_hit`, `reverse_whoosh`, `sub_hit`, `tape_stop`, `ui_blip`, `shutter`) fall back to Python automatically.

## Intentionally Left in Python
- `MLX Whisper` (already uses Apple Silicon Metal)
- `FastAPI` / SQLite CRUD (`campaigns.py`, `review.py`, `analytics.py`, `distribution.py`)
- Editorial intelligence (`director.py`, `moments.py`, `editor.py` orchestration)
- OCR / Haar face detection
