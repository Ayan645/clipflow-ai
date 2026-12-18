//! Standalone ultra-low-RAM Rust reference video scanner emitting VIDEO.md / JSON.
//! Zero Python, zero OpenCV, zero transformers. Pipes scaled rawvideo & s16le PCM from FFmpeg.

use std::env;
use std::io::Read;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};

use clipflow_core::audio::{audio_dynamics_pcm16, onset_candidates_pcm16};
use clipflow_core::fx::{frame_absdiff_mean, frame_color_stats_bgr};
use clipflow_core::videomd::{
    read_cache, render_videomd, sha256_bytes, sha256_file, write_cache, CutOffset, FlashEvent,
    ReferenceCard, ReferenceReport, ShotSummary,
};

const W: usize = 160;
const H: usize = 90;
const FRAME_BYTES: usize = W * H * 3;
const VERSION: u32 = 1;

struct Args {
    video: PathBuf,
    seconds: f64,
    cache_dir: Option<PathBuf>,
    score: Option<PathBuf>,
    score_at: f64,
    format: String,
    threshold: f64,
    min_gap_sec: f64,
}

fn parse_args() -> Result<Args, String> {
    let mut it = env::args().skip(1);
    let mut video: Option<PathBuf> = None;
    let mut seconds = 30.0f64;
    let mut cache_dir: Option<PathBuf> = None;
    let mut score: Option<PathBuf> = None;
    let mut score_at = 0.0f64;
    let mut format = "videomd".to_string();
    let mut threshold = 27.0f64;
    let mut min_gap_sec = 0.25f64;

    while let Some(arg) = it.next() {
        match arg.as_str() {
            "--seconds" => {
                seconds = it
                    .next()
                    .ok_or("--seconds needs a value")?
                    .parse()
                    .map_err(|_| "invalid --seconds")?
            }
            "--cache-dir" => {
                cache_dir = Some(PathBuf::from(it.next().ok_or("--cache-dir needs a value")?))
            }
            "--score" => score = Some(PathBuf::from(it.next().ok_or("--score needs a value")?)),
            "--score-at" => {
                score_at = it
                    .next()
                    .ok_or("--score-at needs a value")?
                    .parse()
                    .map_err(|_| "invalid --score-at")?
            }
            "--format" => {
                let f = it.next().ok_or("--format needs a value")?;
                if !matches!(f.as_str(), "videomd" | "json" | "card") {
                    return Err(format!("invalid --format {f}"));
                }
                format = f;
            }
            "--threshold" => {
                threshold = it
                    .next()
                    .ok_or("--threshold needs a value")?
                    .parse()
                    .map_err(|_| "invalid --threshold")?
            }
            "--min-gap" => {
                min_gap_sec = it
                    .next()
                    .ok_or("--min-gap needs a value")?
                    .parse()
                    .map_err(|_| "invalid --min-gap")?
            }
            "-h" | "--help" => {
                return Err(
                    "usage: clipflow-scan <video> [--seconds 30] [--cache-dir DIR] [--score WAV --score-at SEC] [--format videomd|json|card] [--threshold 27.0] [--min-gap 0.25]".to_string(),
                )
            }
            s if s.starts_with('-') => return Err(format!("unknown flag: {s}")),
            p => {
                if video.is_some() {
                    return Err("only one video path allowed".to_string());
                }
                video = Some(PathBuf::from(p));
            }
        }
    }
    Ok(Args {
        video: video.ok_or("missing video path")?,
        seconds,
        cache_dir,
        score,
        score_at,
        format,
        threshold,
        min_gap_sec: min_gap_sec.clamp(0.08, 5.0),
    })
}

fn probe_video(video: &Path) -> Result<(u32, u32, f64, f64), String> {
    let out = Command::new("ffprobe")
        .args([
            "-v",
            "error",
            "-select_streams",
            "v:0",
            "-show_entries",
            "stream=width,height,r_frame_rate:format=duration",
            "-of",
            "json",
        ])
        .arg(video)
        .output()
        .map_err(|e| format!("ffprobe failed: {e}"))?;
    if !out.status.success() {
        return Err("ffprobe exited non-zero".to_string());
    }
    let v: serde_json::Value =
        serde_json::from_slice(&out.stdout).map_err(|e| format!("ffprobe json: {e}"))?;
    let stream = v["streams"].get(0).ok_or("no video stream")?;
    let w = stream["width"].as_u64().unwrap_or(0) as u32;
    let h = stream["height"].as_u64().unwrap_or(0) as u32;
    let fps_str = stream["r_frame_rate"].as_str().unwrap_or("24/1");
    let fps = if let Some((num, den)) = fps_str.split_once('/') {
        let n: f64 = num.parse().unwrap_or(24.0);
        let d: f64 = den.parse().unwrap_or(1.0);
        if d > 0.0 { n / d } else { 24.0 }
    } else {
        fps_str.parse().unwrap_or(24.0)
    };
    let dur: f64 = v["format"]["duration"]
        .as_str()
        .and_then(|s| s.parse().ok())
        .unwrap_or(0.0);
    Ok((w, h, fps, dur))
}

#[inline]
fn rgb_to_hsv_luma_u8(b: u8, g: u8, r: u8) -> (f32, f32, f32) {
    let bf = b as f32;
    let gf = g as f32;
    let rf = r as f32;
    let max_c = bf.max(gf).max(rf);
    let min_c = bf.min(gf).min(rf);
    let diff = max_c - min_c;
    let sat = if max_c > 0.0 { diff * 255.0 / max_c } else { 0.0 };
    let hue = if diff < 1e-4 {
        0.0
    } else if max_c == rf {
        60.0 * (((gf - bf) / diff).rem_euclid(6.0))
    } else if max_c == gf {
        60.0 * ((bf - rf) / diff + 2.0)
    } else {
        60.0 * ((rf - gf) / diff + 4.0)
    };
    let luma = 0.114 * bf + 0.587 * gf + 0.299 * rf;
    (hue * (180.0 / 360.0), sat, luma) // H in [0..180] matching OpenCV ContentDetector
}

fn content_delta(prev: &[u8], cur: &[u8]) -> f64 {
    // Mirrors PySceneDetect ContentDetector weighted HSV + luma delta (weights 1,1,1,0).
    let n = prev.len() / 3;
    let mut sum_h = 0.0f64;
    let mut sum_s = 0.0f64;
    let mut sum_v = 0.0f64;
    for i in 0..n {
        let o = i * 3;
        let (h1, s1, v1) = rgb_to_hsv_luma_u8(prev[o], prev[o + 1], prev[o + 2]);
        let (h2, s2, v2) = rgb_to_hsv_luma_u8(cur[o], cur[o + 1], cur[o + 2]);
        let dh = (h1 - h2).abs();
        sum_h += dh.min(180.0 - dh) as f64;
        sum_s += (s1 - s2).abs() as f64;
        sum_v += (v1 - v2).abs() as f64;
    }
    (sum_h + sum_s + sum_v) / (3.0 * n as f64)
}

fn mean_luma_bgr(frame: &[u8]) -> f64 {
    let n = frame.len() / 3;
    let mut s = 0.0f64;
    for px in frame.chunks_exact(3) {
        s += 0.114 * px[0] as f64 + 0.587 * px[1] as f64 + 0.299 * px[2] as f64;
    }
    s / n as f64
}

fn decode_pcm16(path: &Path, start: f64, dur: f64, sr: u32) -> Option<Vec<u8>> {
    let out = Command::new("ffmpeg")
        .args(["-nostdin", "-v", "error"])
        .args(["-ss", &format!("{:.3}", start.max(0.0))])
        .arg("-i")
        .arg(path)
        .args(["-t", &format!("{:.3}", dur.max(0.1))])
        .args([
            "-vn",
            "-map",
            "0:a:0",
            "-ac",
            "1",
            "-ar",
            &sr.to_string(),
            "-f",
            "s16le",
            "pipe:1",
        ])
        .output()
        .ok()?;
    if out.status.success() && !out.stdout.is_empty() {
        Some(out.stdout)
    } else {
        None
    }
}

fn round3(v: f64) -> f64 {
    (v * 1000.0).round() / 1000.0
}

fn median(mut xs: Vec<f64>) -> f64 {
    if xs.is_empty() {
        return 0.0;
    }
    xs.sort_by(|a, b| a.total_cmp(b));
    let m = xs.len() / 2;
    if xs.len() % 2 == 1 {
        xs[m]
    } else {
        0.5 * (xs[m - 1] + xs[m])
    }
}

fn run(args: Args) -> Result<(), String> {
    let sha = sha256_file(&args.video).map_err(|e| format!("sha256: {e}"))?;
    let score_sha = match &args.score {
        Some(p) => sha256_file(p).map_err(|e| format!("score sha256: {e}"))?,
        None => String::new(),
    };
    let cache_key = sha256_bytes(
        format!(
            "v{VERSION}:{sha}:{:.3}:{:.2}:{:.2}:{score_sha}:{:.3}",
            args.seconds, args.threshold, args.min_gap_sec, args.score_at
        )
        .as_bytes(),
    );

    let report = if let Some(cached) = args
        .cache_dir
        .as_deref()
        .and_then(|d| read_cache(d, &cache_key))
    {
        cached
    } else {
        let (orig_w, orig_h, fps, file_dur) = probe_video(&args.video)?;
        let window_dur = if file_dur > 0.0 {
            args.seconds.min(file_dur)
        } else {
            args.seconds
        };

        let mut child = Command::new("ffmpeg")
            .args(["-nostdin", "-v", "error", "-i"])
            .arg(&args.video)
            .args(["-t", &format!("{window_dur:.3}")])
            .args([
                "-vf",
                &format!("scale={W}:{H}:flags=area"),
                "-f",
                "rawvideo",
                "-pix_fmt",
                "bgr24",
                "pipe:1",
            ])
            .stdout(Stdio::piped())
            .stderr(Stdio::null())
            .spawn()
            .map_err(|e| format!("ffmpeg spawn: {e}"))?;

        let mut stdout = child.stdout.take().ok_or("no ffmpeg stdout")?;
        let mut buf = vec![0u8; FRAME_BYTES];
        let mut prev: Option<Vec<u8>> = None;
        let mut prev_luma = 0.0f64;
        let mut frames_idx = 0usize;
        let mut lumas = Vec::new();
        let mut sats = Vec::new();
        let mut warms = Vec::new();
        let mut contrasts = Vec::new();
        // Tiny rolling grayscale ring (14.4 KB/frame) for zero-subprocess, frame-exact flash checks.
        let flash_off = ((fps * 0.16).round() as usize).max(2);
        let ring_cap = flash_off * 2 + 2;
        let mut gray_ring: std::collections::VecDeque<(usize, f64, Vec<u8>)> =
            std::collections::VecDeque::with_capacity(ring_cap);
        let mut raw_hits: Vec<(usize, f64, Option<Vec<u8>>, f64, Option<Vec<u8>>, f64, Option<Vec<u8>>, f64)> =
            Vec::new(); // (fi, delta, pre, l_pre, hit, l_hit, post, l_post)
        let mut frame_stats: Vec<(f64, f64, f64, f64)> = Vec::new(); // (t, luma, warm, diff)
        let min_gap = ((fps * args.min_gap_sec).round() as usize).max(4); // tunable fast-cut vs podcast spacing
        let mut last_hit = 0usize;

        while stdout.read_exact(&mut buf).is_ok() {
            let t = frames_idx as f64 / fps;
            let luma = mean_luma_bgr(&buf);
            let mut diff_val = 0.0f64;

            if frames_idx % 8 == 0 {
                if let Ok(st) = frame_color_stats_bgr(&buf, W, H) {
                    lumas.push(st.mean_luma_255);
                    sats.push(st.mean_saturation_255);
                    warms.push(st.mean_warmth_r_minus_b);
                    contrasts.push(st.mean_tonal_contrast);
                }
            }

            let gray_cur: Vec<u8> = buf
                .chunks_exact(3)
                .map(|px| (0.114 * px[0] as f32 + 0.587 * px[1] as f32 + 0.299 * px[2] as f32).round() as u8)
                .collect();

            // Resolve pending hit waiting for its `post` frame at `hit_fi + flash_off`.
            for hit in raw_hits.iter_mut() {
                if hit.6.is_none() && frames_idx == hit.0 + flash_off {
                    hit.6 = Some(gray_cur.clone());
                    hit.7 = luma;
                }
            }

            let warm = if let Some(p) = &prev {
                let d = content_delta(p, &buf);
                diff_val = frame_absdiff_mean(p, &buf).unwrap_or(0.0);
                let luma_jump = (luma - prev_luma).abs();
                let is_cut = d >= args.threshold || (luma_jump >= 24.0 && diff_val >= 28.0);
                if is_cut && frames_idx > 3 && (raw_hits.is_empty() || frames_idx - last_hit >= min_gap) {
                    let pre_entry = gray_ring
                        .iter()
                        .find(|(fi, _, _)| *fi == frames_idx.saturating_sub(flash_off));
                    let (pre_g, pre_l) = match pre_entry {
                        Some((_, pl, pg)) => (Some(pg.clone()), *pl),
                        None => (None, luma),
                    };
                    raw_hits.push((frames_idx, d, pre_g, pre_l, Some(gray_cur.clone()), luma, None, luma));
                    last_hit = frames_idx;
                }
                let mut sw = 0.0f64;
                for px in buf.chunks_exact(3) {
                    sw += px[2] as f64 - px[0] as f64;
                }
                sw / (W * H) as f64
            } else {
                0.0
            };

            frame_stats.push((t, luma, warm, diff_val));
            if gray_ring.len() >= ring_cap {
                gray_ring.pop_front();
            }
            gray_ring.push_back((frames_idx, luma, gray_cur));
            prev = Some(buf.clone());
            prev_luma = luma;
            frames_idx += 1;
        }
        let _ = child.wait();

        // Separate transient exposure flashes (same framing ~0.16s before & after) with zero extra ffmpeg spawns.
        let mut real_cuts: Vec<f64> = Vec::new();
        let mut flashes: Vec<FlashEvent> = Vec::new();
        for (fi, _, pre_opt, l_pre, hit_opt, l_hit, post_opt, l_post) in raw_hits {
            let ct = fi as f64 / fps;
            if let (Some(pre), Some(_hit), Some(post)) = (pre_opt, hit_opt, post_opt) {
                let same_shot = frame_absdiff_mean(&pre, &post).unwrap_or(99.0) < 14.0;
                let delta = l_hit - l_pre.max(l_post);
                if same_shot && delta >= 10.0 {
                    flashes.push(FlashEvent {
                        t_sec: round3(ct),
                        kind: "exposure_flash".to_string(),
                        delta_luma: (delta * 10.0).round() / 10.0,
                    });
                    continue;
                }
            }
            if ct > 0.15 && ct < window_dur - 0.15 {
                real_cuts.push(round3(ct));
            }
        }

        let audio_dynamics = decode_pcm16(&args.video, 0.0, window_dur, 8000)
            .and_then(|pcm| audio_dynamics_pcm16(&pcm, 8000));

        // Optional aligned-score onset cut offsets.
        let (music_status, cut_offsets) = if let Some(score_path) = &args.score {
            let cov_start = args.score_at.max(0.0);
            let dur = window_dur - cov_start;
            if dur > 0.1 {
                if let Some(pcm) = decode_pcm16(score_path, (-args.score_at).max(0.0), dur, 16000) {
                    let accents: Vec<f64> = onset_candidates_pcm16(&pcm, 16000)
                        .into_iter()
                        .map(|t| round3(cov_start + t))
                        .collect();
                    let mut offs = Vec::new();
                    for &ct in &real_cuts {
                        if ct < cov_start || accents.is_empty() {
                            continue;
                        }
                        let nearest = accents
                            .iter()
                            .copied()
                            .min_by(|a, b| (a - ct).abs().total_cmp(&(b - ct).abs()))
                            .unwrap();
                        offs.push(CutOffset {
                            cut_sec: ct,
                            accent_sec: nearest,
                            cut_minus_accent_ms: ((ct - nearest) * 1000.0).round() as i64,
                        });
                    }
                    ("sampled".to_string(), offs)
                } else {
                    ("unavailable".to_string(), Vec::new())
                }
            } else {
                ("unavailable".to_string(), Vec::new())
            }
        } else {
            ("unavailable".to_string(), Vec::new())
        };

        let mut bounds = vec![0.0];
        bounds.extend(real_cuts.iter().copied());
        bounds.push(round3(window_dur));

        let mut shots = Vec::new();
        for (idx, pair) in bounds.windows(2).enumerate() {
            let (s0, s1) = (pair[0], pair[1]);
            let in_shot: Vec<_> = frame_stats
                .iter()
                .filter(|(t, _, _, _)| *t >= s0 && *t < s1)
                .collect();
            let (ml, mw, md) = if !in_shot.is_empty() {
                let n = in_shot.len() as f64;
                (
                    Some((in_shot.iter().map(|x| x.1).sum::<f64>() / n * 10.0).round() / 10.0),
                    Some((in_shot.iter().map(|x| x.2).sum::<f64>() / n * 10.0).round() / 10.0),
                    Some((in_shot.iter().map(|x| x.3).sum::<f64>() / n * 10.0).round() / 10.0),
                )
            } else {
                (None, None, None)
            };
            let beat_off = cut_offsets
                .iter()
                .find(|o| (o.cut_sec - s0).abs() < 0.002)
                .map(|o| o.cut_minus_accent_ms);
            shots.push(ShotSummary {
                id: idx + 1,
                start_sec: s0,
                end_sec: s1,
                duration_sec: round3(s1 - s0),
                mean_luma_255: ml,
                mean_warmth_r_minus_b: mw,
                mean_motion_diff: md,
                beat_offset_ms: beat_off,
            });
        }

        let avg = |xs: &[f64]| {
            if xs.is_empty() {
                0.0
            } else {
                (xs.iter().sum::<f64>() / xs.len() as f64 * 10.0).round() / 10.0
            }
        };
        let med_shot = round3(median(shots.iter().map(|s| s.duration_sec).collect()));
        let built = ReferenceReport {
            engine: format!("clipflow-scan-rs/{VERSION}"),
            version: VERSION,
            source_sha256: sha,
            card: ReferenceCard {
                seconds_analyzed: round3(window_dur),
                shot_count: shots.len(),
                median_shot_sec: med_shot,
                frame_size: [orig_w, orig_h],
                mean_luma_255: avg(&lumas),
                mean_saturation_255: avg(&sats),
                mean_warmth_r_minus_b: avg(&warms),
                mean_tonal_contrast: avg(&contrasts),
                audio_dynamics,
                music_alignment_status: music_status,
                flash_candidate_count: flashes.len(),
            },
            shots,
            flash_candidates: flashes,
            cut_offsets,
            unknown: vec![
                "cut motivation".to_string(),
                "exact font and glyph colors".to_string(),
                "camera rig".to_string(),
                "music meter".to_string(),
                "grading recipe".to_string(),
            ],
        };
        if let Some(dir) = &args.cache_dir {
            let _ = write_cache(dir, &cache_key, &built);
        }
        built
    };

    match args.format.as_str() {
        "videomd" => print!("{}", render_videomd(&report)),
        "card" => println!(
            "{}",
            serde_json::to_string_pretty(&report.card).map_err(|e| e.to_string())?
        ),
        _ => println!(
            "{}",
            serde_json::to_string_pretty(&report).map_err(|e| e.to_string())?
        ),
    }
    Ok(())
}

fn main() {
    match parse_args().and_then(run) {
        Ok(()) => {}
        Err(msg) => {
            eprintln!("{msg}");
            std::process::exit(2);
        }
    }
}
