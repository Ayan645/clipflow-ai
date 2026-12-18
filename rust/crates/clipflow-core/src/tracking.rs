//! Smooth speaker-crop trajectory solver, motion easing curves, dual-speaker layout solver,
//! and zero-dependency pure-Rust PNG timeline contact-sheet encoder (with 5x7 bitmap labels).

use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Copy, Serialize, Deserialize)]
pub struct CropKeyframe {
    pub t_sec: f64,
    pub target_x: f64, // normalized [0..1]
    pub target_y: f64, // normalized [0..1]
    pub speaker_id: i32,
}

#[derive(Debug, Clone, Copy, Serialize, Deserialize)]
pub struct SolvedCrop {
    pub t_sec: f64,
    pub crop_x: f64,
    pub crop_y: f64,
    pub mode: &'static str,
}

#[derive(Debug, Clone, Copy, Serialize, Deserialize)]
pub struct SplitPanel {
    pub x: usize,
    pub y: usize,
    pub width: usize,
    pub height: usize,
    pub source_cx: f64,
    pub source_cy: f64,
}

/// Evaluate named motion easing curve for normalized `t` in `[0, 1]`.
pub fn ease(kind: &str, t: f64) -> f64 {
    let u = t.clamp(0.0, 1.0);
    match kind {
        "linear" => u,
        "ease_in_cubic" => u * u * u,
        "ease_out_cubic" => 1.0 - (1.0 - u).powi(3),
        "ease_in_out_cubic" => {
            if u < 0.5 {
                4.0 * u * u * u
            } else {
                1.0 - (-2.0 * u + 2.0).powi(3) * 0.5
            }
        }
        "ease_out_expo" => {
            if u >= 1.0 {
                1.0
            } else {
                1.0 - 2.0f64.powf(-10.0 * u)
            }
        }
        "spring_settle" => {
            // Critically damped mild overshoot curve suitable for editorial punch-ins.
            let decay = (-6.2 * u).exp();
            1.0 - decay * (4.6 * u).cos()
        }
        _ => u,
    }
}

/// CSS `cubic-bezier(x1, y1, x2, y2)` solver via bounded Newton-Raphson iterations.
pub fn cubic_bezier(x1: f64, y1: f64, x2: f64, y2: f64, x: f64) -> f64 {
    let target = x.clamp(0.0, 1.0);
    if target <= 0.0 {
        return 0.0;
    }
    if target >= 1.0 {
        return 1.0;
    }
    let sample = |a: f64, b: f64, t: f64| {
        let mt = 1.0 - t;
        3.0 * mt * mt * t * a + 3.0 * mt * t * t * b + t * t * t
    };
    let deriv = |a: f64, b: f64, t: f64| {
        let mt = 1.0 - t;
        3.0 * mt * mt * a + 6.0 * mt * t * (b - a) + 3.0 * t * t * (1.0 - b)
    };
    let mut t = target;
    for _ in 0..8 {
        let err = sample(x1, x2, t) - target;
        if err.abs() < 1e-6 {
            break;
        }
        let d = deriv(x1, x2, t);
        if d.abs() < 1e-6 {
            break;
        }
        t = (t - err / d).clamp(0.0, 1.0);
    }
    sample(y1, y2, t)
}

/// Solve smooth frame-level crop trajectory using critically-damped spring follow,
/// dead-zone hysteresis against micro-jitter, and clean cut-snapping on speaker switches.
pub fn solve_crop_trajectory(
    keyframes: &[CropKeyframe],
    fps: f64,
    duration_sec: f64,
    stiffness: f64,
    dead_zone: f64,
    speaker_snap_dist: f64,
) -> Vec<(f64, f64, f64, String)> {
    let dt = 1.0 / fps.max(1.0);
    let n_frames = (duration_sec.max(dt) * fps.max(1.0)).ceil() as usize;
    if keyframes.is_empty() {
        return (0..n_frames)
            .map(|i| (i as f64 * dt, 0.5, 0.45, "center".to_string()))
            .collect();
    }

    let mut cur_x = keyframes[0].target_x.clamp(0.0, 1.0);
    let mut cur_y = keyframes[0].target_y.clamp(0.0, 1.0);
    let mut vx = 0.0f64;
    let mut vy = 0.0f64;
    let mut cur_spk = keyframes[0].speaker_id;
    let omega = stiffness.clamp(2.0, 30.0);
    let dz = dead_zone.clamp(0.0, 0.12);
    let mut kf_idx = 0usize;
    let mut out = Vec::with_capacity(n_frames);

    for i in 0..n_frames {
        let t = i as f64 * dt;
        while kf_idx + 1 < keyframes.len() && keyframes[kf_idx + 1].t_sec <= t {
            kf_idx += 1;
        }
        let target = keyframes[kf_idx];
        let tx = target.target_x.clamp(0.0, 1.0);
        let ty = target.target_y.clamp(0.0, 1.0);
        let dist = ((tx - cur_x).powi(2) + (ty - cur_y).powi(2)).sqrt();

        let mode = if target.speaker_id != cur_spk && dist >= speaker_snap_dist {
            cur_x = tx;
            cur_y = ty;
            vx = 0.0;
            vy = 0.0;
            cur_spk = target.speaker_id;
            "cut_snap"
        } else if dist <= dz {
            cur_spk = target.speaker_id;
            vx *= 0.5;
            vy *= 0.5;
            "hold"
        } else {
            // Critically-damped spring integration (semi-implicit Euler).
            let ax = omega * omega * (tx - cur_x) - 2.0 * omega * vx;
            let ay = omega * omega * (ty - cur_y) - 2.0 * omega * vy;
            vx += ax * dt;
            vy += ay * dt;
            cur_x = (cur_x + vx * dt).clamp(0.0, 1.0);
            cur_y = (cur_y + vy * dt).clamp(0.0, 1.0);
            cur_spk = target.speaker_id;
            "smooth_pan"
        };
        out.push((
            (t * 1000.0).round() / 1000.0,
            (cur_x * 10000.0).round() / 10000.0,
            (cur_y * 10000.0).round() / 10000.0,
            mode.to_string(),
        ));
    }
    out
}

/// Compute balanced vertical dual-speaker split layout (`seam_gap` px divider between panels).
pub fn dual_speaker_split_layout(
    out_w: usize,
    out_h: usize,
    seam_gap: usize,
    left_face_cx: f64,
    left_face_cy: f64,
    right_face_cx: f64,
    right_face_cy: f64,
) -> (SplitPanel, SplitPanel) {
    let gap = seam_gap.min(out_h / 10);
    let top_h = (out_h - gap) / 2;
    let bot_h = out_h - gap - top_h;
    (
        SplitPanel {
            x: 0,
            y: 0,
            width: out_w,
            height: top_h,
            source_cx: left_face_cx.clamp(0.1, 0.9),
            source_cy: left_face_cy.clamp(0.15, 0.85),
        },
        SplitPanel {
            x: 0,
            y: top_h + gap,
            width: out_w,
            height: bot_h,
            source_cx: right_face_cx.clamp(0.1, 0.9),
            source_cy: right_face_cy.clamp(0.15, 0.85),
        },
    )
}

// --- Zero-dependency pure-Rust PNG encoder (CRC32 + Adler32 + stored DEFLATE) ---

fn crc32(data: &[u8]) -> u32 {
    let mut crc = 0xFFFF_FFFFu32;
    for &b in data {
        crc ^= b as u32;
        for _ in 0..8 {
            crc = if crc & 1 != 0 {
                (crc >> 1) ^ 0xEDB8_8320
            } else {
                crc >> 1
            };
        }
    }
    !crc
}

fn adler32(data: &[u8]) -> u32 {
    let (mut a, mut b) = (1u32, 0u32);
    for &byte in data {
        a = (a + byte as u32) % 65521;
        b = (b + a) % 65521;
    }
    (b << 16) | a
}

fn write_png_chunk(out: &mut Vec<u8>, tag: &[u8; 4], data: &[u8]) {
    out.extend_from_slice(&(data.len() as u32).to_be_bytes());
    let mut body = Vec::with_capacity(4 + data.len());
    body.extend_from_slice(tag);
    body.extend_from_slice(data);
    let c = crc32(&body);
    out.extend_from_slice(&body);
    out.extend_from_slice(&c.to_be_bytes());
}

/// Encode raw RGB24 bytes (`w * h * 3`) into a valid standard PNG byte vector (zero dependencies).
pub fn encode_rgb_png(rgb: &[u8], w: usize, h: usize) -> Result<Vec<u8>, &'static str> {
    if rgb.len() != w * h * 3 || w == 0 || h == 0 {
        return Err("invalid RGB buffer dimensions");
    }
    let row_len = w * 3;
    let mut raw = Vec::with_capacity((row_len + 1) * h);
    for y in 0..h {
        raw.push(0); // filter type 0 (None)
        raw.extend_from_slice(&rgb[y * row_len..(y + 1) * row_len]);
    }

    // Wrap raw scanlines in valid zlib header + uncompressed DEFLATE blocks + Adler32 checksum.
    let mut zlib = Vec::with_capacity(raw.len() + 64);
    zlib.extend_from_slice(&[0x78, 0x01]);
    let max_block = 65535usize;
    let mut pos = 0usize;
    while pos < raw.len() {
        let end = (pos + max_block).min(raw.len());
        let is_final = end == raw.len();
        let block = &raw[pos..end];
        let len = block.len() as u16;
        zlib.push(if is_final { 0x01 } else { 0x00 });
        zlib.extend_from_slice(&len.to_le_bytes());
        zlib.extend_from_slice(&(!len).to_le_bytes());
        zlib.extend_from_slice(block);
        pos = end;
    }
    zlib.extend_from_slice(&adler32(&raw).to_be_bytes());

    let mut png = Vec::with_capacity(zlib.len() + 96);
    png.extend_from_slice(&[137, 80, 78, 71, 13, 10, 26, 10]);
    let mut ihdr = Vec::with_capacity(13);
    ihdr.extend_from_slice(&(w as u32).to_be_bytes());
    ihdr.extend_from_slice(&(h as u32).to_be_bytes());
    ihdr.extend_from_slice(&[8, 2, 0, 0, 0]); // 8-bit RGB
    write_png_chunk(&mut png, b"IHDR", &ihdr);
    write_png_chunk(&mut png, b"IDAT", &zlib);
    write_png_chunk(&mut png, b"IEND", &[]);
    Ok(png)
}

/// Minimal 5x7 bitmap glyphs for timestamp labels (`0-9`, `.`, `:`, `-`, `s`).
fn glyph_5x7(ch: char) -> [u8; 7] {
    match ch {
        '0' => [0b01110, 0b10001, 0b10011, 0b10101, 0b11001, 0b10001, 0b01110],
        '1' => [0b00100, 0b01100, 0b00100, 0b00100, 0b00100, 0b00100, 0b01110],
        '2' => [0b01110, 0b10001, 0b00001, 0b00110, 0b01000, 0b10000, 0b11111],
        '3' => [0b11110, 0b00001, 0b00001, 0b01110, 0b00001, 0b00001, 0b11110],
        '4' => [0b00010, 0b00110, 0b01010, 0b10010, 0b11111, 0b00010, 0b00010],
        '5' => [0b11111, 0b10000, 0b11110, 0b00001, 0b00001, 0b10001, 0b01110],
        '6' => [0b00110, 0b01000, 0b10000, 0b11110, 0b10001, 0b10001, 0b01110],
        '7' => [0b11111, 0b00001, 0b00010, 0b00100, 0b01000, 0b01000, 0b01000],
        '8' => [0b01110, 0b10001, 0b10001, 0b01110, 0b10001, 0b10001, 0b01110],
        '9' => [0b01110, 0b10001, 0b10001, 0b01111, 0b00001, 0b00010, 0b01100],
        '.' => [0b00000, 0b00000, 0b00000, 0b00000, 0b00000, 0b01100, 0b01100],
        ':' => [0b00000, 0b01100, 0b01100, 0b00000, 0b01100, 0b01100, 0b00000],
        '-' => [0b00000, 0b00000, 0b00000, 0b11111, 0b00000, 0b00000, 0b00000],
        's' => [0b00000, 0b00000, 0b01111, 0b10000, 0b01110, 0b00001, 0b11110],
        _ => [0; 7],
    }
}

fn draw_label_rgb(canvas: &mut [u8], cw: usize, ch: usize, ox: usize, oy: usize, label: &str) {
    let bw = (label.len() * 6 + 6).min(cw.saturating_sub(ox));
    let bh = 11usize.min(ch.saturating_sub(oy));
    for y in oy..oy + bh {
        for x in ox..ox + bw {
            let o = (y * cw + x) * 3;
            canvas[o] = (canvas[o] as u16 / 4) as u8;
            canvas[o + 1] = (canvas[o + 1] as u16 / 4) as u8;
            canvas[o + 2] = (canvas[o + 2] as u16 / 4) as u8;
        }
    }
    for (ci, chr) in label.chars().enumerate() {
        let g = glyph_5x7(chr);
        for (ry, &bits) in g.iter().enumerate() {
            let py = oy + 2 + ry;
            if py >= ch {
                continue;
            }
            for rx in 0..5 {
                if (bits >> (4 - rx)) & 1 == 1 {
                    let px = ox + 3 + ci * 6 + rx;
                    if px < cw {
                        let o = (py * cw + px) * 3;
                        canvas[o] = 248;
                        canvas[o + 1] = 246;
                        canvas[o + 2] = 240;
                    }
                }
            }
        }
    }
}

/// Stitch equal-sized BGR tiles into a labelled RGB PNG contact sheet with timestamp pills.
pub fn build_contact_sheet_png(
    tiles_bgr: &[&[u8]],
    labels: &[&str],
    tile_w: usize,
    tile_h: usize,
    cols: usize,
    pad: usize,
) -> Result<Vec<u8>, &'static str> {
    if tiles_bgr.is_empty() || cols == 0 || tile_w == 0 || tile_h == 0 {
        return Err("empty contact sheet tiles");
    }
    let rows = (tiles_bgr.len() + cols - 1) / cols;
    let cw = cols * tile_w + (cols + 1) * pad;
    let ch = rows * tile_h + (rows + 1) * pad;
    let mut rgb = vec![16u8; cw * ch * 3];

    for (idx, tile) in tiles_bgr.iter().enumerate() {
        if tile.len() != tile_w * tile_h * 3 {
            return Err("tile buffer mismatch");
        }
        let r = idx / cols;
        let c = idx % cols;
        let ox = pad + c * (tile_w + pad);
        let oy = pad + r * (tile_h + pad);
        for y in 0..tile_h {
            for x in 0..tile_w {
                let so = (y * tile_w + x) * 3;
                let doff = ((oy + y) * cw + (ox + x)) * 3;
                rgb[doff] = tile[so + 2];
                rgb[doff + 1] = tile[so + 1];
                rgb[doff + 2] = tile[so];
            }
        }
        if let Some(&lbl) = labels.get(idx) {
            draw_label_rgb(&mut rgb, cw, ch, ox + 4, oy + 4, lbl);
        }
    }
    encode_rgb_png(&rgb, cw, ch)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn crop_trajectory_snaps_on_speaker_switch_and_smooths_motion() {
        let kfs = vec![
            CropKeyframe { t_sec: 0.0, target_x: 0.25, target_y: 0.4, speaker_id: 1 },
            CropKeyframe { t_sec: 0.5, target_x: 0.32, target_y: 0.4, speaker_id: 1 },
            CropKeyframe { t_sec: 1.0, target_x: 0.80, target_y: 0.42, speaker_id: 2 },
        ];
        let traj = solve_crop_trajectory(&kfs, 30.0, 1.5, 10.0, 0.015, 0.25);
        assert_eq!(traj.len(), 45);
        assert!(traj.iter().any(|p| p.3 == "smooth_pan"));
        assert!(traj.iter().any(|p| p.3 == "cut_snap"));
        assert!((traj.last().unwrap().1 - 0.80).abs() < 0.02);
    }

    #[test]
    fn easing_and_cubic_bezier_endpoints_hold() {
        assert!((ease("spring_settle", 0.0)).abs() < 1e-6);
        assert!((ease("ease_in_out_cubic", 0.5) - 0.5).abs() < 1e-6);
        assert!((cubic_bezier(0.22, 1.0, 0.36, 1.0, 0.0)).abs() < 1e-6);
        assert!((cubic_bezier(0.22, 1.0, 0.36, 1.0, 1.0) - 1.0).abs() < 1e-6);
        assert!(cubic_bezier(0.22, 1.0, 0.36, 1.0, 0.5) > 0.75);
    }

    #[test]
    fn contact_sheet_png_has_valid_signature_and_ihdr() {
        let t1 = vec![80u8; 40 * 30 * 3];
        let t2 = vec![180u8; 40 * 30 * 3];
        let png = build_contact_sheet_png(&[&t1, &t2], &["0.0s", "1.5s"], 40, 30, 2, 4).unwrap();
        assert_eq!(&png[0..8], &[137, 80, 78, 71, 13, 10, 26, 10]);
        assert_eq!(&png[12..16], b"IHDR");
        assert!(png.windows(4).any(|w| w == b"IEND"));
    }
}
