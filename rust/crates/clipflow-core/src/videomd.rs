use std::fs::{self, File};
use std::io::{self, Read};
use std::path::Path;

use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};

use crate::audio::AudioDynamics;

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct FlashEvent {
    pub t_sec: f64,
    pub kind: String,
    pub delta_luma: f64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CutOffset {
    pub cut_sec: f64,
    pub accent_sec: f64,
    pub cut_minus_accent_ms: i64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ShotSummary {
    pub id: usize,
    pub start_sec: f64,
    pub end_sec: f64,
    pub duration_sec: f64,
    pub mean_luma_255: Option<f64>,
    pub mean_warmth_r_minus_b: Option<f64>,
    pub mean_motion_diff: Option<f64>,
    pub beat_offset_ms: Option<i64>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ReferenceCard {
    pub seconds_analyzed: f64,
    pub shot_count: usize,
    pub median_shot_sec: f64,
    pub frame_size: [u32; 2],
    pub mean_luma_255: f64,
    pub mean_saturation_255: f64,
    pub mean_warmth_r_minus_b: f64,
    pub mean_tonal_contrast: f64,
    pub audio_dynamics: Option<AudioDynamics>,
    pub music_alignment_status: String,
    pub flash_candidate_count: usize,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ReferenceReport {
    pub engine: String,
    pub version: u32,
    pub source_sha256: String,
    pub card: ReferenceCard,
    pub shots: Vec<ShotSummary>,
    pub flash_candidates: Vec<FlashEvent>,
    pub cut_offsets: Vec<CutOffset>,
    pub unknown: Vec<String>,
}

pub fn sha256_file(path: &Path) -> io::Result<String> {
    let mut f = File::open(path)?;
    let mut hasher = Sha256::new();
    let mut buf = [0u8; 64 * 1024];
    loop {
        let n = f.read(&mut buf)?;
        if n == 0 {
            break;
        }
        hasher.update(&buf[..n]);
    }
    Ok(format!("{:x}", hasher.finalize()))
}

pub fn sha256_bytes(bytes: &[u8]) -> String {
    format!("{:x}", Sha256::digest(bytes))
}

pub fn read_cache(cache_dir: &Path, key: &str) -> Option<ReferenceReport> {
    let p = cache_dir.join(format!("scan-{key}.json"));
    let data = fs::read_to_string(p).ok()?;
    serde_json::from_str(&data).ok()
}

pub fn write_cache(cache_dir: &Path, key: &str, report: &ReferenceReport) -> io::Result<()> {
    fs::create_dir_all(cache_dir)?;
    let p = cache_dir.join(format!("scan-{key}.json"));
    let tmp = cache_dir.join(format!(".scan-{key}.json.tmp"));
    let body = serde_json::to_vec(report).map_err(io::Error::other)?;
    fs::write(&tmp, body)?;
    fs::rename(tmp, p)?;
    Ok(())
}

pub fn render_videomd(report: &ReferenceReport) -> String {
    let c = &report.card;
    let mut tl = Vec::with_capacity(report.shots.len());
    for s in &report.shots {
        let mut parts = vec![format!(
            "s{:02} {:.3}-{:.3} ({:.2}s)",
            s.id, s.start_sec, s.end_sec, s.duration_sec
        )];
        if let (Some(l), Some(w)) = (s.mean_luma_255, s.mean_warmth_r_minus_b) {
            parts.push(format!("luma={l:.0} warmth={w:+.0}"));
        }
        if let Some(m) = s.mean_motion_diff {
            parts.push(format!("diff~={m:.1}"));
        }
        if let Some(off) = s.beat_offset_ms {
            parts.push(format!("beat_off={off:+}ms"));
        }
        tl.push(parts.join(" | "));
    }

    let audio_line = match &c.audio_dynamics {
        Some(a) => match a.block_dbfs_p10_p50_p90 {
            Some(p) => format!(
                "- Audio: {:.1} dBFS RMS, crest {:.1} dB, pause {:.0}%, p10/p50/p90=[{:.1}, {:.1}, {:.1}]",
                a.rms_dbfs, a.crest_db, a.pause_ratio * 100.0, p[0], p[1], p[2]
            ),
            None => format!(
                "- Audio: {:.1} dBFS RMS, crest {:.1} dB, pause {:.0}%",
                a.rms_dbfs, a.crest_db, a.pause_ratio * 100.0
            ),
        },
        None => "- Audio: unavailable".to_string(),
    };

    let music_line = if c.music_alignment_status == "sampled" {
        format!(
            "- Music sync: sampled ({} aligned cut offsets)",
            report.cut_offsets.len()
        )
    } else {
        format!("- Music sync: {}", c.music_alignment_status)
    };

    let body = format!(
        "# Reference Video Profile (ClipFlow Rust VIDEO.md)\n\n\
         Measured keys omit `~`; estimated detector keys end with `~`.\n\n\
         ## Overview\n\
         - Window: {:.2}s · {} shot(s) · median {:.3}s · {}×{}\n\
         - Color means: luma {:.1}, sat {:.1}, warmth {:.1}, contrast {:.1}\n\
         {}\n\
         {}\n\
         - Flash candidates separated from cuts: {}\n\n\
         ```videomd-timeline\n\
         {}\n\
         ```\n\n\
         ## Unknown / Deferred\n\
         {}\n",
        c.seconds_analyzed,
        c.shot_count,
        c.median_shot_sec,
        c.frame_size[0],
        c.frame_size[1],
        c.mean_luma_255,
        c.mean_saturation_255,
        c.mean_warmth_r_minus_b,
        c.mean_tonal_contrast,
        audio_line,
        music_line,
        report.flash_candidates.len(),
        tl.join("\n"),
        report
            .unknown
            .iter()
            .map(|u| format!("- {u}"))
            .collect::<Vec<_>>()
            .join("\n")
    );

    format!(
        "---\n\
         format: videomd\n\
         version: 1\n\
         engine: {}\n\
         source_sha256: {}\n\
         shot_count: {}\n\
         median_shot_sec: {:.3}\n\
         music_alignment_status: {}\n\
         ai_interpretations: 0\n\
         chars: {}\n\
         ---\n\n\
         {}",
        report.engine,
        report.source_sha256,
        c.shot_count,
        c.median_shot_sec,
        c.music_alignment_status,
        body.len(),
        body
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    fn sample_report() -> ReferenceReport {
        ReferenceReport {
            engine: "clipflow-scan-rs/1".to_string(),
            version: 1,
            source_sha256: "abc123".to_string(),
            card: ReferenceCard {
                seconds_analyzed: 4.0,
                shot_count: 2,
                median_shot_sec: 2.0,
                frame_size: [960, 540],
                mean_luma_255: 42.5,
                mean_saturation_255: 90.0,
                mean_warmth_r_minus_b: 12.0,
                mean_tonal_contrast: 80.0,
                audio_dynamics: None,
                music_alignment_status: "sampled".to_string(),
                flash_candidate_count: 1,
            },
            shots: vec![
                ShotSummary {
                    id: 1,
                    start_sec: 0.0,
                    end_sec: 2.0,
                    duration_sec: 2.0,
                    mean_luma_255: Some(40.0),
                    mean_warmth_r_minus_b: Some(10.0),
                    mean_motion_diff: Some(2.3),
                    beat_offset_ms: None,
                },
                ShotSummary {
                    id: 2,
                    start_sec: 2.0,
                    end_sec: 4.0,
                    duration_sec: 2.0,
                    mean_luma_255: Some(45.0),
                    mean_warmth_r_minus_b: Some(14.0),
                    mean_motion_diff: Some(1.1),
                    beat_offset_ms: Some(15),
                },
            ],
            flash_candidates: vec![FlashEvent {
                t_sec: 1.0,
                kind: "exposure_flash".to_string(),
                delta_luma: 22.0,
            }],
            cut_offsets: vec![CutOffset {
                cut_sec: 2.0,
                accent_sec: 1.985,
                cut_minus_accent_ms: 15,
            }],
            unknown: vec!["cut motivation".to_string()],
        }
    }

    #[test]
    fn videomd_renders_tilde_markers_and_flash_count() {
        let md = render_videomd(&sample_report());
        assert!(md.starts_with("---\nformat: videomd\nversion: 1\n"));
        assert!(md.contains("diff~=2.3"));
        assert!(md.contains("beat_off=+15ms"));
        assert!(md.contains("Flash candidates separated from cuts: 1"));
        assert!(md.contains("ai_interpretations: 0"));
        assert!(md.contains("chars:"));
    }

    #[test]
    fn cache_roundtrips_report_cleanly() {
        let dir = std::env::temp_dir().join(format!("clipflow_videomd_test_{}", std::process::id()));
        let key = sha256_bytes(b"unit-test-key");
        let rep = sample_report();
        write_cache(&dir, &key, &rep).unwrap();
        let loaded = read_cache(&dir, &key).unwrap();
        assert_eq!(loaded.source_sha256, "abc123");
        assert_eq!(loaded.shots.len(), 2);
        let _ = fs::remove_dir_all(&dir);
    }
}
