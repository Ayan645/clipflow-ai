//! Platform safe-zone validation (Instagram Reels / YouTube Shorts / TikTok)
//! and `video-use`-style cut-boundary / pacing quality checks.

use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Copy, Serialize, Deserialize)]
pub struct NormBox {
    pub x1: f64,
    pub y1: f64,
    pub x2: f64,
    pub y2: f64,
}

impl NormBox {
    pub fn intersection_area(&self, other: &NormBox) -> f64 {
        let ix1 = self.x1.max(other.x1);
        let iy1 = self.y1.max(other.y1);
        let ix2 = self.x2.min(other.x2);
        let iy2 = self.y2.min(other.y2);
        if ix2 <= ix1 || iy2 <= iy1 {
            0.0
        } else {
            (ix2 - ix1) * (iy2 - iy1)
        }
    }

    pub fn area(&self) -> f64 {
        ((self.x2 - self.x1).max(0.0)) * ((self.y2 - self.y1).max(0.0))
    }

    pub fn overlap_ratio_of_self(&self, other: &NormBox) -> f64 {
        let a = self.area();
        if a <= 1e-9 {
            0.0
        } else {
            self.intersection_area(other) / a
        }
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SafeZoneIssue {
    pub severity: String,
    pub code: String,
    pub message: String,
    pub overlap_ratio: f64,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SafeZoneReport {
    pub platform: String,
    pub passed: bool,
    pub issues: Vec<SafeZoneIssue>,
}

/// Platform UI occlusion margins in normalized 9:16 coordinates.
pub fn platform_margins(platform: &str) -> (f64, f64, f64, f64) {
    // (top, bottom, left, right)
    match platform.to_ascii_lowercase().as_str() {
        "youtube_shorts" | "shorts" => (0.10, 0.21, 0.04, 0.14),
        "tiktok" => (0.11, 0.22, 0.05, 0.15),
        _ => (0.12, 0.20, 0.05, 0.13), // instagram_reels default
    }
}

/// Validate caption box placement against platform UI occlusion zones, faces, and HUD/text exclusions.
pub fn validate_caption_safe_zone(
    platform: &str,
    caption: NormBox,
    faces: &[NormBox],
    exclusions: &[NormBox],
) -> SafeZoneReport {
    let (top, bottom, left, right) = platform_margins(platform);
    let mut issues = Vec::new();

    if caption.y1 < top {
        issues.push(SafeZoneIssue {
            severity: "warning".to_string(),
            code: "TOP_UI_MARGIN".to_string(),
            message: format!("Caption top ({:.2}) intrudes into top UI margin ({:.2})", caption.y1, top),
            overlap_ratio: ((top - caption.y1) / (caption.y2 - caption.y1).max(1e-6)).clamp(0.0, 1.0),
        });
    }
    if caption.y2 > 1.0 - bottom {
        issues.push(SafeZoneIssue {
            severity: "error".to_string(),
            code: "BOTTOM_UI_MARGIN".to_string(),
            message: format!(
                "Caption bottom ({:.2}) intrudes into bottom UI margin ({:.2})",
                caption.y2,
                1.0 - bottom
            ),
            overlap_ratio: ((caption.y2 - (1.0 - bottom)) / (caption.y2 - caption.y1).max(1e-6))
                .clamp(0.0, 1.0),
        });
    }
    if caption.x1 < left || caption.x2 > 1.0 - right {
        issues.push(SafeZoneIssue {
            severity: "warning".to_string(),
            code: "SIDE_UI_MARGIN".to_string(),
            message: format!(
                "Caption horizontal span ({:.2}..{:.2}) enters side safe margin ({:.2}..{:.2})",
                caption.x1,
                caption.x2,
                left,
                1.0 - right
            ),
            overlap_ratio: 0.15,
        });
    }

    for (idx, face) in faces.iter().enumerate() {
        let ov = caption.overlap_ratio_of_self(face);
        if ov >= 0.08 {
            issues.push(SafeZoneIssue {
                severity: "error".to_string(),
                code: "FACE_COLLISION".to_string(),
                message: format!("Caption overlaps face #{idx} ({:.0}%)", ov * 100.0),
                overlap_ratio: (ov * 1000.0).round() / 1000.0,
            });
        }
    }

    for (idx, ex) in exclusions.iter().enumerate() {
        let ov = caption.overlap_ratio_of_self(ex);
        if ov >= 0.10 {
            issues.push(SafeZoneIssue {
                severity: "warning".to_string(),
                code: "EXCLUSION_COLLISION".to_string(),
                message: format!("Caption overlaps HUD/text region #{idx} ({:.0}%)", ov * 100.0),
                overlap_ratio: (ov * 1000.0).round() / 1000.0,
            });
        }
    }

    let passed = !issues.iter().any(|i| i.severity == "error");
    SafeZoneReport {
        platform: platform.to_string(),
        passed,
        issues,
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct TimelineQcIssue {
    pub t_sec: f64,
    pub code: String,
    pub severity: String,
    pub detail: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct TimelineQcReport {
    pub shot_count: usize,
    pub total_duration_sec: f64,
    pub avg_shot_sec: f64,
    pub issues: Vec<TimelineQcIssue>,
    pub ready_for_review: bool,
}

/// Evaluate shot pacing, micro-cuts, black segments, and excessive rapid-cut fatigue.
pub fn evaluate_timeline_structure(
    shot_boundaries_sec: &[f64],
    shot_mean_lumas: &[f64],
    is_trailer_or_montage: bool,
) -> TimelineQcReport {
    let mut issues = Vec::new();
    if shot_boundaries_sec.len() < 2 {
        return TimelineQcReport {
            shot_count: 0,
            total_duration_sec: 0.0,
            avg_shot_sec: 0.0,
            issues: vec![TimelineQcIssue {
                t_sec: 0.0,
                code: "EMPTY_TIMELINE".to_string(),
                severity: "error".to_string(),
                detail: "Fewer than two shot boundaries supplied".to_string(),
            }],
            ready_for_review: false,
        };
    }

    let min_ok = if is_trailer_or_montage { 0.22 } else { 0.45 };
    let mut durations = Vec::with_capacity(shot_boundaries_sec.len() - 1);
    let mut rapid_streak = 0usize;

    for (idx, pair) in shot_boundaries_sec.windows(2).enumerate() {
        let d = (pair[1] - pair[0]).max(0.0);
        durations.push(d);
        if d < min_ok {
            issues.push(TimelineQcIssue {
                t_sec: (pair[0] * 1000.0).round() / 1000.0,
                code: "MICRO_SHOT".to_string(),
                severity: "warning".to_string(),
                detail: format!("Shot {} is only {:.2}s (< {:.2}s minimum)", idx + 1, d, min_ok),
            });
            rapid_streak += 1;
        } else {
            rapid_streak = 0;
        }
        if rapid_streak >= 4 && !is_trailer_or_montage {
            issues.push(TimelineQcIssue {
                t_sec: (pair[0] * 1000.0).round() / 1000.0,
                code: "PACING_FATIGUE".to_string(),
                severity: "warning".to_string(),
                detail: "4+ consecutive micro-shots detected outside montage mode".to_string(),
            });
        }
        if let Some(&luma) = shot_mean_lumas.get(idx) {
            if luma < 4.5 && d >= 0.4 {
                issues.push(TimelineQcIssue {
                    t_sec: (pair[0] * 1000.0).round() / 1000.0,
                    code: "NEAR_BLACK_SHOT".to_string(),
                    severity: "warning".to_string(),
                    detail: format!("Shot {} average luma {:.1}/255 may look like dead black", idx + 1, luma),
                });
            }
        }
    }

    let total = shot_boundaries_sec.last().copied().unwrap_or(0.0) - shot_boundaries_sec[0];
    let avg = if durations.is_empty() {
        0.0
    } else {
        durations.iter().sum::<f64>() / durations.len() as f64
    };
    let ready = !issues.iter().any(|i| i.severity == "error");
    TimelineQcReport {
        shot_count: durations.len(),
        total_duration_sec: (total * 1000.0).round() / 1000.0,
        avg_shot_sec: (avg * 1000.0).round() / 1000.0,
        issues,
        ready_for_review: ready,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn safe_zone_catches_face_and_bottom_ui_collisions() {
        let bad = NormBox { x1: 0.2, y1: 0.72, x2: 0.8, y2: 0.88 };
        let face = NormBox { x1: 0.3, y1: 0.2, x2: 0.7, y2: 0.78 };
        let rep = validate_caption_safe_zone("instagram_reels", bad, &[face], &[]);
        assert!(!rep.passed);
        assert!(rep.issues.iter().any(|i| i.code == "BOTTOM_UI_MARGIN"));
        assert!(rep.issues.iter().any(|i| i.code == "FACE_COLLISION"));

        let good = NormBox { x1: 0.15, y1: 0.62, x2: 0.82, y2: 0.70 };
        let face_hi = NormBox { x1: 0.3, y1: 0.15, x2: 0.7, y2: 0.50 };
        assert!(validate_caption_safe_zone("youtube_shorts", good, &[face_hi], &[]).passed);
    }

    #[test]
    fn timeline_qc_flags_micro_shots_outside_montage() {
        let rep = evaluate_timeline_structure(&[0.0, 0.2, 0.4, 0.6, 0.8, 3.0], &[30.0, 30.0, 30.0, 30.0, 2.0], false);
        assert!(rep.issues.iter().any(|i| i.code == "MICRO_SHOT"));
        assert!(rep.issues.iter().any(|i| i.code == "PACING_FATIGUE"));
        assert!(rep.issues.iter().any(|i| i.code == "NEAR_BLACK_SHOT"));
    }
}
