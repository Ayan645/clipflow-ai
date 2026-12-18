use rayon::prelude::*;
use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Copy, Serialize, Deserialize, PartialEq)]
pub struct FrameColorStats {
    pub mean_luma_255: f64,
    pub mean_saturation_255: f64,
    pub mean_warmth_r_minus_b: f64,
    pub mean_tonal_contrast: f64,
}

#[inline]
fn splitmix64(mut x: u64) -> u64 {
    x = x.wrapping_add(0x9E37_79B9_7F4A_7C15);
    let mut z = x;
    z = (z ^ (z >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
    z = (z ^ (z >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
    z ^ (z >> 31)
}

#[inline]
fn hash_grain_signed(seed: u64, idx: u64) -> f32 {
    // Fast sum-of-two-uniforms triangular noise in [-1, 1], zero allocation per pixel.
    let h1 = splitmix64(seed ^ idx.wrapping_mul(0x517C_C1B7_2722_0A95));
    let u1 = (h1 >> 40) as f32 * (1.0 / ((1u32 << 24) as f32));
    let u2 = ((h1 >> 16) & 0xFF_FFFF) as f32 * (1.0 / ((1u32 << 24) as f32));
    (u1 + u2) - 1.0
}

#[inline]
fn sample_lut_3d(table: &[f32], n: usize, r: usize, g: usize, b: usize) -> [f32; 3] {
    let idx = ((r * n + g) * n + b) * 3;
    [table[idx], table[idx + 1], table[idx + 2]]
}

#[inline]
fn trilinear_rgb(
    table: &[f32],
    n: usize,
    r_in: f32,
    g_in: f32,
    b_in: f32,
    dmin: [f32; 3],
    inv_span: [f32; 3],
) -> [f32; 3] {
    let scale = (n - 1) as f32;
    let r = ((r_in - dmin[0]) * inv_span[0]).clamp(0.0, 1.0) * scale;
    let g = ((g_in - dmin[1]) * inv_span[1]).clamp(0.0, 1.0) * scale;
    let b = ((b_in - dmin[2]) * inv_span[2]).clamp(0.0, 1.0) * scale;

    let r0 = r.floor() as usize;
    let g0 = g.floor() as usize;
    let b0 = b.floor() as usize;
    let r1 = (r0 + 1).min(n - 1);
    let g1 = (g0 + 1).min(n - 1);
    let b1 = (b0 + 1).min(n - 1);

    let fr = r - r0 as f32;
    let fg = g - g0 as f32;
    let fb = b - b0 as f32;

    let c000 = sample_lut_3d(table, n, r0, g0, b0);
    let c100 = sample_lut_3d(table, n, r1, g0, b0);
    let c010 = sample_lut_3d(table, n, r0, g1, b0);
    let c110 = sample_lut_3d(table, n, r1, g1, b0);
    let c001 = sample_lut_3d(table, n, r0, g0, b1);
    let c101 = sample_lut_3d(table, n, r1, g0, b1);
    let c011 = sample_lut_3d(table, n, r0, g1, b1);
    let c111 = sample_lut_3d(table, n, r1, g1, b1);

    let mut out = [0.0f32; 3];
    for ch in 0..3 {
        let c00 = c000[ch] + (c100[ch] - c000[ch]) * fr;
        let c10 = c010[ch] + (c110[ch] - c010[ch]) * fr;
        let c01 = c001[ch] + (c101[ch] - c001[ch]) * fr;
        let c11 = c011[ch] + (c111[ch] - c011[ch]) * fr;
        let c0 = c00 + (c10 - c00) * fg;
        let c1 = c01 + (c11 - c01) * fg;
        out[ch] = c0 + (c1 - c0) * fb;
    }
    out
}

/// Apply a 3D `.cube` LUT (`(N, N, N, 3)` float32 RGB) to a BGR uint8 frame in one parallel pass.
#[allow(clippy::too_many_arguments)]
pub fn apply_cube_lut_3d_bgr(
    frame: &[u8],
    width: usize,
    height: usize,
    table: &[f32],
    lut_size: usize,
    domain_min: [f32; 3],
    domain_max: [f32; 3],
    strength: f32,
) -> Result<Vec<u8>, &'static str> {
    apply_fused_frame_fx_bgr(
        frame,
        width,
        height,
        Some((table, lut_size, domain_min, domain_max, strength)),
        0.0,
        0.0,
        0,
    )
}

/// Fused single-pass BGR uint8 frame processor: optional 3D LUT + vignette + film grain.
/// Eliminates intermediate full-frame float32 allocations on memory-constrained hardware (8 GB M1).
#[allow(clippy::too_many_arguments)]
pub fn apply_fused_frame_fx_bgr(
    frame: &[u8],
    width: usize,
    height: usize,
    lut: Option<(&[f32], usize, [f32; 3], [f32; 3], f32)>,
    vignette_intensity: f32,
    grain_sigma: f32,
    grain_seed: u64,
) -> Result<Vec<u8>, &'static str> {
    let expected = width
        .checked_mul(height)
        .and_then(|px| px.checked_mul(3))
        .ok_or("frame dimensions overflow")?;
    if frame.len() != expected {
        return Err("frame byte length does not match width*height*3");
    }
    if let Some((table, n, _, _, _)) = lut {
        if n < 2 || table.len() != n * n * n * 3 {
            return Err("invalid 3D LUT size or table length");
        }
    }

    let mut out = vec![0u8; expected];
    let row_bytes = width * 3;
    let inv_w = if width > 1 { 2.0 / (width - 1) as f32 } else { 0.0 };
    let inv_h = if height > 1 { 2.0 / (height - 1) as f32 } else { 0.0 };
    let use_vig = vignette_intensity > 1e-4;
    let use_grain = grain_sigma > 1e-3;
    let vig_k = vignette_intensity.clamp(0.0, 1.0) * 0.46;

    let lut_params = lut.map(|(table, n, dmin, dmax, strength)| {
        let inv_span = [
            1.0 / (dmax[0] - dmin[0]).max(1e-5),
            1.0 / (dmax[1] - dmin[1]).max(1e-5),
            1.0 / (dmax[2] - dmin[2]).max(1e-5),
        ];
        (table, n, dmin, inv_span, strength.clamp(0.0, 1.0))
    });

    out.par_chunks_mut(row_bytes)
        .zip(frame.par_chunks(row_bytes))
        .enumerate()
        .for_each(|(y, (dst_row, src_row))| {
            let ny = y as f32 * inv_h - 1.0;
            let ny2 = ny * ny * 1.05;
            let row_offset = (y * width) as u64;

            for x in 0..width {
                let off = x * 3;
                let sb = src_row[off] as f32;
                let sg = src_row[off + 1] as f32;
                let sr = src_row[off + 2] as f32;

                let (mut ob, mut og, mut or_) = (sb, sg, sr);

                if let Some((table, n, dmin, inv_span, strength)) = lut_params {
                    if strength > 0.0 {
                        let mapped = trilinear_rgb(
                            table,
                            n,
                            sr * (1.0 / 255.0),
                            sg * (1.0 / 255.0),
                            sb * (1.0 / 255.0),
                            dmin,
                            inv_span,
                        );
                        let mr = (mapped[0] * 255.0).clamp(0.0, 255.0);
                        let mg = (mapped[1] * 255.0).clamp(0.0, 255.0);
                        let mb = (mapped[2] * 255.0).clamp(0.0, 255.0);
                        if strength < 0.999 {
                            or_ = mr * strength + sr * (1.0 - strength);
                            og = mg * strength + sg * (1.0 - strength);
                            ob = mb * strength + sb * (1.0 - strength);
                        } else {
                            or_ = mr;
                            og = mg;
                            ob = mb;
                        }
                    }
                }

                if use_vig {
                    let nx = x as f32 * inv_w - 1.0;
                    let dist2 = nx * nx * 0.85 + ny2;
                    let falloff = (1.0 - vig_k * dist2.powf(1.15)).clamp(0.35, 1.0);
                    ob *= falloff;
                    og *= falloff;
                    or_ *= falloff;
                }

                if use_grain {
                    let g = hash_grain_signed(grain_seed, row_offset + x as u64) * grain_sigma;
                    ob += g;
                    og += g;
                    or_ += g;
                }

                dst_row[off] = ob.clamp(0.0, 255.0).round() as u8;
                dst_row[off + 1] = og.clamp(0.0, 255.0).round() as u8;
                dst_row[off + 2] = or_.clamp(0.0, 255.0).round() as u8;
            }
        });

    Ok(out)
}

/// Parallel frame color statistics (luma, HSV saturation, R-B warmth, p95-p5 tonal contrast).
pub fn frame_color_stats_bgr(
    frame: &[u8],
    width: usize,
    height: usize,
) -> Result<FrameColorStats, &'static str> {
    let expected = width
        .checked_mul(height)
        .and_then(|px| px.checked_mul(3))
        .ok_or("frame dimensions overflow")?;
    if frame.len() != expected || expected == 0 {
        return Err("invalid frame buffer length");
    }

    let n_px = (width * height) as f64;
    let (sum_luma, sum_sat, sum_warm, hist) = frame
        .par_chunks(width * 3)
        .fold(
            || (0.0f64, 0.0f64, 0.0f64, [0u64; 256]),
            |(mut sl, mut ss, mut sw, mut h), row| {
                for px in row.chunks_exact(3) {
                    let b = px[0] as f64;
                    let g = px[1] as f64;
                    let r = px[2] as f64;
                    let luma = 0.114 * b + 0.587 * g + 0.299 * r;
                    let max_c = b.max(g).max(r);
                    let min_c = b.min(g).min(r);
                    let sat = if max_c > 0.0 {
                        (max_c - min_c) * 255.0 / max_c
                    } else {
                        0.0
                    };
                    sl += luma;
                    ss += sat;
                    sw += r - b;
                    let bin = luma.round().clamp(0.0, 255.0) as usize;
                    h[bin] += 1;
                }
                (sl, ss, sw, h)
            },
        )
        .reduce(
            || (0.0, 0.0, 0.0, [0u64; 256]),
            |a, b| {
                let mut h = a.3;
                for i in 0..256 {
                    h[i] += b.3[i];
                }
                (a.0 + b.0, a.1 + b.1, a.2 + b.2, h)
            },
        );

    let p5_target = (n_px * 0.05) as u64;
    let p95_target = (n_px * 0.95) as u64;
    let mut cum = 0u64;
    let mut p5 = 0.0;
    let mut p95 = 255.0;
    let mut got_p5 = false;
    for (bin, &cnt) in hist.iter().enumerate() {
        cum += cnt;
        if !got_p5 && cum >= p5_target {
            p5 = bin as f64;
            got_p5 = true;
        }
        if cum >= p95_target {
            p95 = bin as f64;
            break;
        }
    }

    Ok(FrameColorStats {
        mean_luma_255: (sum_luma / n_px * 10.0).round() / 10.0,
        mean_saturation_255: (sum_sat / n_px * 10.0).round() / 10.0,
        mean_warmth_r_minus_b: (sum_warm / n_px * 10.0).round() / 10.0,
        mean_tonal_contrast: ((p95 - p5) * 10.0).round() / 10.0,
    })
}

/// Parallel mean absolute difference between two equal-sized u8 frame buffers.
pub fn frame_absdiff_mean(a: &[u8], b: &[u8]) -> Result<f64, &'static str> {
    if a.len() != b.len() {
        return Err("buffer lengths differ");
    }
    if a.is_empty() {
        return Ok(0.0);
    }
    let chunk = (a.len() / 8).max(4096);
    let total: u64 = a
        .par_chunks(chunk)
        .zip(b.par_chunks(chunk))
        .map(|(ac, bc)| {
            ac.iter()
                .zip(bc.iter())
                .map(|(&x, &y)| x.abs_diff(y) as u64)
                .sum::<u64>()
        })
        .sum();
    Ok(total as f64 / a.len() as f64)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn identity_lut_roundtrips_exactly() {
        let n = 4usize;
        let mut table = Vec::with_capacity(n * n * n * 3);
        for r in 0..n {
            for g in 0..n {
                for b in 0..n {
                    table.push(r as f32 / (n - 1) as f32);
                    table.push(g as f32 / (n - 1) as f32);
                    table.push(b as f32 / (n - 1) as f32);
                }
            }
        }
        let frame = vec![0u8, 127, 255, 42, 180, 12, 200, 100, 50, 255, 255, 255];
        let out = apply_cube_lut_3d_bgr(
            &frame,
            2,
            2,
            &table,
            n,
            [0.0, 0.0, 0.0],
            [1.0, 1.0, 1.0],
            1.0,
        )
        .unwrap();
        assert_eq!(out, frame);
    }

    #[test]
    fn fused_fx_applies_vignette_and_grain() {
        let frame = vec![128u8; 64 * 64 * 3];
        let out = apply_fused_frame_fx_bgr(&frame, 64, 64, None, 0.8, 6.0, 42).unwrap();
        assert_eq!(out.len(), frame.len());
        // Corner should be noticeably darker than center with vignette active.
        let corner = out[0] as i32;
        let center = out[(32 * 64 + 32) * 3] as i32;
        assert!(corner < center - 20, "corner={corner}, center={center}");
    }

    #[test]
    fn color_stats_and_absdiff_work() {
        // Pure red in BGR = [0, 0, 255]
        let mut frame = vec![0u8; 4 * 4 * 3];
        for px in frame.chunks_exact_mut(3) {
            px[2] = 255;
        }
        let stats = frame_color_stats_bgr(&frame, 4, 4).unwrap();
        assert!((stats.mean_warmth_r_minus_b - 255.0).abs() < 0.2);
        assert!((stats.mean_saturation_255 - 255.0).abs() < 0.2);
        assert!((stats.mean_luma_255 - 76.2).abs() < 0.3);
        let zeros = vec![0u8; frame.len()];
        assert!((frame_absdiff_mean(&frame, &zeros).unwrap() - 85.0).abs() < 0.1);
    }
}
