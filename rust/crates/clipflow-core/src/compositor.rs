//! Optical film effects compositor & RGBA alpha/light-wrap engine in pure Rust (`rayon`).
//! Mirrors ClipFlow's `EffectsProcessor` and `person_roto` compositing without intermediate
//! full-frame NumPy allocations.

use rayon::prelude::*;

#[derive(Debug, Clone, Copy)]
pub struct OpticalStackConfig {
    pub width: usize,
    pub height: usize,
    pub duration_sec: f32,
    pub frame_idx: u64,
    pub t_out: f32,
    pub gate_weave_intensity: f32,
    pub motion_blur_intensity: f32,
    pub is_transition_burst: bool,
    pub chromatic_aberration_intensity: f32,
    pub halation_intensity: f32,
    pub bloom_intensity: f32,
    pub light_leak_intensity: f32,
    pub film_burn_env: f32,
    pub film_burn_phase: f32,
    pub exposure_ramp_intensity: f32,
    pub fade_transition_sec: f32,
    pub vignette_intensity: f32,
    pub film_grain_intensity: f32,
}

impl Default for OpticalStackConfig {
    fn default() -> Self {
        Self {
            width: 0,
            height: 0,
            duration_sec: 1.0,
            frame_idx: 0,
            t_out: 0.0,
            gate_weave_intensity: 0.0,
            motion_blur_intensity: 0.0,
            is_transition_burst: false,
            chromatic_aberration_intensity: 0.0,
            halation_intensity: 0.0,
            bloom_intensity: 0.0,
            light_leak_intensity: 0.0,
            film_burn_env: 0.0,
            film_burn_phase: 0.5,
            exposure_ramp_intensity: 0.0,
            fade_transition_sec: 0.0,
            vignette_intensity: 0.0,
            film_grain_intensity: 0.0,
        }
    }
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
fn grain_sample(seed: u64, idx: u64) -> f32 {
    let h = splitmix64(seed ^ idx.wrapping_mul(0x517C_C1B7_2722_0A95));
    let u1 = (h >> 40) as f32 * (1.0 / ((1u32 << 24) as f32));
    let u2 = ((h >> 16) & 0xFF_FFFF) as f32 * (1.0 / ((1u32 << 24) as f32));
    (u1 + u2) - 1.0
}

#[inline]
fn reflect_101(idx: i32, limit: i32) -> usize {
    if limit <= 1 {
        return 0;
    }
    let mut v = idx;
    if v < 0 {
        v = -v;
    }
    let period = 2 * (limit - 1);
    v %= period;
    if v >= limit {
        v = period - v;
    }
    v as usize
}

/// Bilinear sub-pixel translation (used for subtle 16mm gate weave).
pub fn apply_gate_weave_bgr(src: &[u8], w: usize, h: usize, dx: f32, dy: f32) -> Vec<u8> {
    let mut out = vec![0u8; w * h * 3];
    let row_b = w * 3;
    let wi = w as i32;
    let hi = h as i32;
    out.par_chunks_mut(row_b).enumerate().for_each(|(y, dst_row)| {
        let sy = y as f32 - dy;
        let y0 = sy.floor() as i32;
        let fy = sy - y0 as f32;
        let ry0 = reflect_101(y0, hi);
        let ry1 = reflect_101(y0 + 1, hi);
        let r0 = &src[ry0 * row_b..(ry0 + 1) * row_b];
        let r1 = &src[ry1 * row_b..(ry1 + 1) * row_b];
        for x in 0..w {
            let sx = x as f32 - dx;
            let x0 = sx.floor() as i32;
            let fx = sx - x0 as f32;
            let rx0 = reflect_101(x0, wi) * 3;
            let rx1 = reflect_101(x0 + 1, wi) * 3;
            let off = x * 3;
            for c in 0..3 {
                let top = r0[rx0 + c] as f32 + (r0[rx1 + c] as f32 - r0[rx0 + c] as f32) * fx;
                let bot = r1[rx0 + c] as f32 + (r1[rx1 + c] as f32 - r1[rx0 + c] as f32) * fx;
                dst_row[off + c] = (top + (bot - top) * fy).clamp(0.0, 255.0).round() as u8;
            }
        }
    });
    out
}

/// Horizontal directional motion blur blended softly for whip/punch-in onset frames.
pub fn apply_horizontal_motion_blur_bgr(src: &[u8], w: usize, h: usize, intensity: f32) -> Vec<u8> {
    let mix = (0.45 * intensity).clamp(0.0, 0.9);
    if mix <= 1e-3 || w < 3 {
        return src.to_vec();
    }
    let radius = (1 + (intensity * 3.0).round() as usize).min(12);
    let mut out = vec![0u8; w * h * 3];
    let row_b = w * 3;
    let inv_k = 1.0 / (2 * radius + 1) as f32;

    out.par_chunks_mut(row_b)
        .zip(src.par_chunks(row_b))
        .for_each(|(dst_row, src_row)| {
            for x in 0..w {
                let mut sb = 0.0f32;
                let mut sg = 0.0f32;
                let mut sr = 0.0f32;
                for dx in -(radius as i32)..=(radius as i32) {
                    let sx = (x as i32 + dx).clamp(0, (w - 1) as i32) as usize * 3;
                    sb += src_row[sx] as f32;
                    sg += src_row[sx + 1] as f32;
                    sr += src_row[sx + 2] as f32;
                }
                let off = x * 3;
                let bb = sb * inv_k;
                let bg = sg * inv_k;
                let br = sr * inv_k;
                dst_row[off] = (bb * mix + src_row[off] as f32 * (1.0 - mix)).clamp(0.0, 255.0) as u8;
                dst_row[off + 1] =
                    (bg * mix + src_row[off + 1] as f32 * (1.0 - mix)).clamp(0.0, 255.0) as u8;
                dst_row[off + 2] =
                    (br * mix + src_row[off + 2] as f32 * (1.0 - mix)).clamp(0.0, 255.0) as u8;
            }
        });
    out
}

/// Horizontal R/B chromatic aberration micro-shift near edges.
pub fn apply_chromatic_aberration_bgr(src: &[u8], w: usize, h: usize, intensity: f32) -> Vec<u8> {
    if intensity <= 1e-4 || w < 4 {
        return src.to_vec();
    }
    let shift = (1.0 + intensity * 2.0).round().max(1.0) as usize;
    let blend = (0.35 + 0.55 * intensity).clamp(0.0, 1.0);
    let inv = 1.0 - blend;
    let mut out = vec![0u8; w * h * 3];
    let row_b = w * 3;

    out.par_chunks_mut(row_b)
        .zip(src.par_chunks(row_b))
        .for_each(|(dst_row, src_row)| {
            for x in 0..w {
                let off = x * 3;
                let xb = (x + shift).min(w - 1) * 3;
                let xr = x.saturating_sub(shift) * 3;
                dst_row[off] = (src_row[xb] as f32 * blend + src_row[off] as f32 * inv) as u8;
                dst_row[off + 1] = src_row[off + 1];
                dst_row[off + 2] =
                    (src_row[xr + 2] as f32 * blend + src_row[off + 2] as f32 * inv) as u8;
            }
        });
    out
}

/// Separable box-blur approximation to Gaussian blur (3 passes on planar f32 buffers).
pub fn gaussian_blur_planar_f32(buf: &[f32], w: usize, h: usize, sigma: f32) -> Vec<f32> {
    let radius = (sigma * 1.15).round().max(1.0).min(24.0) as usize;
    let mut cur = buf.to_vec();
    let mut tmp = vec![0.0f32; w * h];
    let norm = 1.0 / (2 * radius + 1) as f32;

    for _ in 0..3 {
        // Horizontal pass
        tmp.par_chunks_mut(w)
            .zip(cur.par_chunks(w))
            .for_each(|(dst, src)| {
                let mut acc = 0.0f32;
                for dx in -(radius as i32)..=(radius as i32) {
                    acc += src[dx.clamp(0, (w - 1) as i32) as usize];
                }
                for x in 0..w {
                    dst[x] = acc * norm;
                    let sub_x = (x as i32 - radius as i32).clamp(0, (w - 1) as i32) as usize;
                    let add_x = (x as i32 + radius as i32 + 1).clamp(0, (w - 1) as i32) as usize;
                    acc += src[add_x] - src[sub_x];
                }
            });

        // Vertical pass
        for x in 0..w {
            let mut acc = 0.0f32;
            for dy in -(radius as i32)..=(radius as i32) {
                let sy = dy.clamp(0, (h - 1) as i32) as usize;
                acc += tmp[sy * w + x];
            }
            for y in 0..h {
                cur[y * w + x] = acc * norm;
                let sub_y = (y as i32 - radius as i32).clamp(0, (h - 1) as i32) as usize;
                let add_y = (y as i32 + radius as i32 + 1).clamp(0, (h - 1) as i32) as usize;
                acc += tmp[add_y * w + x] - tmp[sub_y * w + x];
            }
        }
    }
    cur
}

/// Downsample BGR uint8 image to quarter resolution normalized float32 BGR (`qw * qh * 3`).
fn downsample_quarter_bgr_f32(src: &[u8], w: usize, h: usize, qw: usize, qh: usize) -> Vec<f32> {
    let mut small = vec![0.0f32; qw * qh * 3];
    let sx = w as f32 / qw as f32;
    let sy = h as f32 / qh as f32;
    for qy in 0..qh {
        let y0 = (qy as f32 * sy) as usize;
        let y1 = (((qy + 1) as f32 * sy).ceil() as usize).clamp(y0 + 1, h);
        for qx in 0..qw {
            let x0 = (qx as f32 * sx) as usize;
            let x1 = (((qx + 1) as f32 * sx).ceil() as usize).clamp(x0 + 1, w);
            let mut sb = 0.0f32;
            let mut sg = 0.0f32;
            let mut sr = 0.0f32;
            let mut cnt = 0.0f32;
            for y in y0..y1 {
                for x in x0..x1 {
                    let o = (y * w + x) * 3;
                    sb += src[o] as f32;
                    sg += src[o + 1] as f32;
                    sr += src[o + 2] as f32;
                    cnt += 1.0;
                }
            }
            let inv = 1.0 / (cnt * 255.0);
            let qo = (qy * qw + qx) * 3;
            small[qo] = sb * inv;
            small[qo + 1] = sg * inv;
            small[qo + 2] = sr * inv;
        }
    }
    small
}

/// Build quarter-res additive analog prism light-leak plate (BGR f32 in [0, 1]).
pub fn build_light_leak_plate(qw: usize, qh: usize, t_out: f32, intensity: f32) -> Vec<f32> {
    let phase = 0.5 + 0.5 * (t_out * 1.15).sin();
    let k = 0.48 * intensity.clamp(0.0, 1.0);
    let mut b_ch = vec![0.0f32; qw * qh];
    let mut g_ch = vec![0.0f32; qw * qh];
    let mut r_ch = vec![0.0f32; qw * qh];

    for qy in 0..qh {
        let y = if qh > 1 { qy as f32 / (qh - 1) as f32 } else { 0.5 };
        let sy = 0.72 + 0.28 * (y * std::f32::consts::PI).sin();
        for qx in 0..qw {
            let x = if qw > 1 { qx as f32 / (qw - 1) as f32 } else { 0.5 };
            let orange = (-((x - 0.16) / 0.12).powi(2)).exp() * sy;
            let cyan = (-((x - 0.72) / 0.10).powi(2)).exp() * 0.42;
            let white = (-((x - 0.94) / 0.08).powi(2)).exp() * 0.65;
            let ab = cyan * 0.88 + white * 0.95;
            let ag = orange * 0.36 + cyan * 0.68 + white * 0.92;
            let ar = orange + white * 0.98;

            let diag = 0.6 * x + 0.4 * (1.0 - y);
            let warm = (-((diag - 0.86) / 0.16).powi(2)).exp();
            let red = (-((x - 0.04) / 0.09).powi(2)).exp() * 0.7;
            let bb = warm * 0.14 + red * 0.05;
            let bg = warm * 0.48 + red * 0.16;
            let br = warm + red * 0.92;

            let i = qy * qw + qx;
            b_ch[i] = (ab * phase + bb * (1.0 - phase)) * k;
            g_ch[i] = (ag * phase + bg * (1.0 - phase)) * k;
            r_ch[i] = (ar * phase + br * (1.0 - phase)) * k;
        }
    }
    let sigma = (qw as f32 * 0.05).max(3.0);
    let bb = gaussian_blur_planar_f32(&b_ch, qw, qh, sigma);
    let bg = gaussian_blur_planar_f32(&g_ch, qw, qh, sigma);
    let br = gaussian_blur_planar_f32(&r_ch, qw, qh, sigma);
    let mut out = vec![0.0f32; qw * qh * 3];
    for i in 0..qw * qh {
        out[i * 3] = bb[i];
        out[i * 3 + 1] = bg[i];
        out[i * 3 + 2] = br[i];
    }
    out
}

/// Build quarter-res celluloid film burn plate (edge ember + sweeping halide core).
pub fn build_film_burn_plate(qw: usize, qh: usize, env: f32, phase: f32, flip_x: bool) -> Vec<f32> {
    let pulse = (phase.clamp(0.0, 1.0) * std::f32::consts::PI).sin();
    let wa = (1.0 - 0.75 * pulse) * 0.92 * env;
    let wb = (0.85 * pulse) * 0.92 * env;
    let mut b_ch = vec![0.0f32; qw * qh];
    let mut g_ch = vec![0.0f32; qw * qh];
    let mut r_ch = vec![0.0f32; qw * qh];

    for qy in 0..qh {
        let y = if qh > 1 { qy as f32 * 2.0 / (qh - 1) as f32 - 1.0 } else { 0.0 };
        let sprocket = 0.85 + 0.15 * (y * 14.0 + 0.6).sin();
        for qx in 0..qw {
            let x_raw = if qw > 1 { qx as f32 * 2.0 / (qw - 1) as f32 - 1.0 } else { 0.0 };
            let x = if flip_x { -x_raw } else { x_raw };
            let fiber = 0.88 + 0.24 * grain_sample(919, (qy * qw + qx) as u64).abs();

            let r_lobe = (-(((x - 0.92) / 0.44).powi(2) + ((y + 0.18) / 0.68).powi(2))).exp();
            let l_lobe = (-(((x + 0.95) / 0.34).powi(2) + ((y - 0.22) / 0.58).powi(2))).exp() * 0.78;
            let ea = (r_lobe + l_lobe) * fiber * sprocket;

            let core = (-(((x - 0.35) / 0.48).powi(2) + ((y - 0.10) / 0.52).powi(2))).exp();
            let edge = (-(((x + 0.78) / 0.28).powi(2) + ((y + 0.35) / 0.75).powi(2))).exp() * 0.90;

            let i = qy * qw + qx;
            b_ch[i] = (ea * 0.05).clamp(0.0, 1.0) * wa + (core * 0.58 + edge * 0.08).clamp(0.0, 1.0) * wb;
            g_ch[i] = (ea * 0.28).clamp(0.0, 1.0) * wa + (core * 0.86 + edge * 0.42).clamp(0.0, 1.0) * wb;
            r_ch[i] = (ea * 1.10).clamp(0.0, 1.0) * wa + (core + edge * 1.15).clamp(0.0, 1.0) * wb;
        }
    }
    let sigma = (qw as f32 * 0.06).max(3.5);
    let bb = gaussian_blur_planar_f32(&b_ch, qw, qh, sigma);
    let bg = gaussian_blur_planar_f32(&g_ch, qw, qh, sigma);
    let br = gaussian_blur_planar_f32(&r_ch, qw, qh, sigma);
    let mut out = vec![0.0f32; qw * qh * 3];
    for i in 0..qw * qh {
        out[i * 3] = bb[i];
        out[i * 3 + 1] = bg[i];
        out[i * 3 + 2] = br[i];
    }
    out
}

/// Bilinearly sample a quarter-res BGR float32 plate and screen-blend it onto full-res BGR uint8.
fn screen_blend_quarter_plate_bgr(frame: &mut [u8], w: usize, h: usize, plate: &[f32], qw: usize, qh: usize) {
    let row_b = w * 3;
    let sx = if w > 1 { (qw - 1) as f32 / (w - 1) as f32 } else { 0.0 };
    let sy = if h > 1 { (qh - 1) as f32 / (h - 1) as f32 } else { 0.0 };
    frame.par_chunks_mut(row_b).enumerate().for_each(|(y, row)| {
        let fy_all = y as f32 * sy;
        let qy0 = fy_all.floor() as usize;
        let qy1 = (qy0 + 1).min(qh - 1);
        let fy = fy_all - qy0 as f32;
        for x in 0..w {
            let fx_all = x as f32 * sx;
            let qx0 = fx_all.floor() as usize;
            let qx1 = (qx0 + 1).min(qw - 1);
            let fx = fx_all - qx0 as f32;
            let o00 = (qy0 * qw + qx0) * 3;
            let o10 = (qy0 * qw + qx1) * 3;
            let o01 = (qy1 * qw + qx0) * 3;
            let o11 = (qy1 * qw + qx1) * 3;
            let off = x * 3;
            for c in 0..3 {
                let top = plate[o00 + c] + (plate[o10 + c] - plate[o00 + c]) * fx;
                let bot = plate[o01 + c] + (plate[o11 + c] - plate[o01 + c]) * fx;
                let ov = (top + (bot - top) * fy).clamp(0.0, 0.95);
                let base = row[off + c] as f32 * (1.0 / 255.0);
                let out = 1.0 - (1.0 - base) * (1.0 - ov);
                row[off + c] = (out * 255.0).clamp(0.0, 255.0).round() as u8;
            }
        }
    });
}

/// Apply the complete optical film stack (weave, motion blur, CA, halation, bloom, leaks, burns,
/// exposure ramp, fades, vignette, grain) cleanly in Rust.
pub fn apply_optical_stack_bgr(src: &[u8], cfg: &OpticalStackConfig) -> Result<Vec<u8>, &'static str> {
    let expected = cfg
        .width
        .checked_mul(cfg.height)
        .and_then(|px| px.checked_mul(3))
        .ok_or("frame dimensions overflow")?;
    if src.len() != expected || cfg.width < 16 || cfg.height < 16 {
        return Err("invalid frame size or buffer length");
    }

    let (w, h) = (cfg.width, cfg.height);
    let mut cur = if cfg.gate_weave_intensity > 0.0 {
        let amp = 1.65 * cfg.gate_weave_intensity;
        let dx = amp * (cfg.t_out * 5.7 + 0.4).sin() + 0.4 * amp * (cfg.t_out * 13.1).sin();
        let dy = amp * (cfg.t_out * 4.3 + 1.1).cos();
        apply_gate_weave_bgr(src, w, h, dx, dy)
    } else {
        src.to_vec()
    };

    if cfg.motion_blur_intensity > 0.0 && (cfg.is_transition_burst || cfg.t_out < 0.24) {
        cur = apply_horizontal_motion_blur_bgr(&cur, w, h, cfg.motion_blur_intensity);
    }
    if cfg.chromatic_aberration_intensity > 0.0 {
        cur = apply_chromatic_aberration_bgr(&cur, w, h, cfg.chromatic_aberration_intensity);
    }

    // Shared quarter-res overlay buffer for halation, bloom, light leaks, and film burns.
    let qw = (w / 4).max(16);
    let qh = (h / 4).max(16);
    let need_glow = cfg.halation_intensity > 0.0 || cfg.bloom_intensity > 0.0;
    let need_leak = cfg.light_leak_intensity > 0.0;
    let need_burn = cfg.film_burn_env > 0.02;

    if need_glow || need_leak || need_burn {
        let mut plate = vec![0.0f32; qw * qh * 3];
        if need_glow {
            let small = downsample_quarter_bgr_f32(&cur, w, h, qw, qh);
            if cfg.halation_intensity > 0.0 {
                let hi: Vec<f32> = (0..qw * qh)
                    .map(|i| {
                        let o = i * 3;
                        let luma = 0.114 * small[o] + 0.587 * small[o + 1] + 0.299 * small[o + 2];
                        ((luma - 0.68) / 0.32).clamp(0.0, 1.0)
                    })
                    .collect();
                let halo = gaussian_blur_planar_f32(&hi, qw, qh, (qw as f32 * 0.048).max(3.0));
                let hs = 0.72 * cfg.halation_intensity;
                for i in 0..qw * qh {
                    plate[i * 3] += halo[i] * 0.06 * hs;
                    plate[i * 3 + 1] += halo[i] * 0.28 * hs;
                    plate[i * 3 + 2] += halo[i] * 1.00 * hs;
                }
            }
            if cfg.bloom_intensity > 0.0 {
                let bs = 0.58 * cfg.bloom_intensity;
                let sigma = (qw as f32 * 0.055).max(3.5);
                for c in 0..3 {
                    let ch: Vec<f32> = (0..qw * qh)
                        .map(|i| ((small[i * 3 + c] - 0.62) / 0.38).clamp(0.0, 1.0))
                        .collect();
                    let blurred = gaussian_blur_planar_f32(&ch, qw, qh, sigma);
                    for i in 0..qw * qh {
                        plate[i * 3 + c] += blurred[i] * bs;
                    }
                }
            }
        }
        if need_leak {
            let leak = build_light_leak_plate(qw, qh, cfg.t_out, cfg.light_leak_intensity);
            for (p, l) in plate.iter_mut().zip(leak.iter()) {
                *p += *l;
            }
        }
        if need_burn {
            let flip = ((cfg.t_out / 3.0).round() as i32) % 2 == 1;
            let burn = build_film_burn_plate(qw, qh, cfg.film_burn_env, cfg.film_burn_phase, flip);
            for (p, b) in plate.iter_mut().zip(burn.iter()) {
                *p += *b;
            }
        }
        screen_blend_quarter_plate_bgr(&mut cur, w, h, &plate, qw, qh);
    }

    // Combined gain (exposure ramp + fade in/out) + vignette + film grain in one final pass.
    let mut gain = 1.0f32;
    if cfg.exposure_ramp_intensity > 0.0 && cfg.t_out < 0.55 {
        gain *= 1.0 + 0.22 * cfg.exposure_ramp_intensity * (1.0 - cfg.t_out / 0.55);
    }
    if cfg.fade_transition_sec > 0.0 {
        let fsec = cfg.fade_transition_sec;
        let in_sec = fsec.min(0.16);
        if cfg.t_out < in_sec {
            gain *= 0.68 + 0.32 * (cfg.t_out / in_sec.max(0.01));
        } else if cfg.duration_sec - cfg.t_out < fsec {
            gain *= ((cfg.duration_sec - cfg.t_out) / fsec).max(0.08);
        }
    }

    let use_vig = cfg.vignette_intensity > 1e-4;
    let use_grain = cfg.film_grain_intensity > 1e-4;
    if use_vig || use_grain || (gain - 1.0).abs() > 1e-3 {
        let vig_k = cfg.vignette_intensity.clamp(0.0, 1.0) * 0.46;
        let sigma_g = cfg.film_grain_intensity * 7.5;
        let inv_w = if w > 1 { 2.0 / (w - 1) as f32 } else { 0.0 };
        let inv_h = if h > 1 { 2.0 / (h - 1) as f32 } else { 0.0 };
        cur.par_chunks_mut(w * 3).enumerate().for_each(|(y, row)| {
            let ny = y as f32 * inv_h - 1.0;
            let ny2 = ny * ny * 1.05;
            let row_off = (y * w) as u64;
            for x in 0..w {
                let mult = if use_vig {
                    let nx = x as f32 * inv_w - 1.0;
                    gain * (1.0 - vig_k * (nx * nx * 0.85 + ny2).powf(1.15)).clamp(0.35, 1.0)
                } else {
                    gain
                };
                let g = if use_grain {
                    grain_sample(cfg.frame_idx, row_off + x as u64) * sigma_g
                } else {
                    0.0
                };
                let o = x * 3;
                row[o] = (row[o] as f32 * mult + g).clamp(0.0, 255.0).round() as u8;
                row[o + 1] = (row[o + 1] as f32 * mult + g).clamp(0.0, 255.0).round() as u8;
                row[o + 2] = (row[o + 2] as f32 * mult + g).clamp(0.0, 255.0).round() as u8;
            }
        });
    }

    Ok(cur)
}

/// Straight RGBA overlay composited over BGR background with optional global opacity & light-wrap.
pub fn composite_rgba_over_bgr(
    bg_bgr: &[u8],
    fg_rgba: &[u8],
    w: usize,
    h: usize,
    opacity: f32,
    light_wrap: f32,
) -> Result<Vec<u8>, &'static str> {
    if bg_bgr.len() != w * h * 3 || fg_rgba.len() != w * h * 4 {
        return Err("buffer size mismatch");
    }
    let op = opacity.clamp(0.0, 1.0);
    let lw = light_wrap.clamp(0.0, 1.0);

    // Optional edge light-wrap from blurred background bleeding gently into foreground rim.
    let bg_blur = if lw > 0.01 {
        let mut planes = Vec::with_capacity(3);
        for c in 0..3 {
            let p: Vec<f32> = (0..w * h).map(|i| bg_bgr[i * 3 + c] as f32).collect();
            planes.push(gaussian_blur_planar_f32(&p, w, h, 4.0));
        }
        Some(planes)
    } else {
        None
    };

    let mut out = bg_bgr.to_vec();
    out.par_chunks_mut(w * 3).enumerate().for_each(|(y, dst)| {
        for x in 0..w {
            let pi = y * w + x;
            let fgo = pi * 4;
            let a = (fg_rgba[fgo + 3] as f32 / 255.0) * op;
            if a <= 1e-4 {
                continue;
            }
            let o = x * 3;
            let mut fr = fg_rgba[fgo] as f32;
            let mut fg = fg_rgba[fgo + 1] as f32;
            let mut fb = fg_rgba[fgo + 2] as f32;
            if let Some(ref planes) = bg_blur {
                let edge_w = lw * (1.0 - (a - 0.5).abs() * 2.0).max(0.0);
                fb += (planes[0][pi] - fb) * edge_w;
                fg += (planes[1][pi] - fg) * edge_w;
                fr += (planes[2][pi] - fr) * edge_w;
            }
            dst[o] = (fb * a + dst[o] as f32 * (1.0 - a)).clamp(0.0, 255.0) as u8;
            dst[o + 1] = (fg * a + dst[o + 1] as f32 * (1.0 - a)).clamp(0.0, 255.0) as u8;
            dst[o + 2] = (fr * a + dst[o + 2] as f32 * (1.0 - a)).clamp(0.0, 255.0) as u8;
        }
    });
    Ok(out)
}

/// Generate a smooth anti-aliased rounded-rectangle alpha mask (0..=255) via signed distance field.
pub fn rounded_rect_mask(w: usize, h: usize, radius: f32, feather: f32) -> Vec<u8> {
    let hw = w as f32 * 0.5;
    let hh = h as f32 * 0.5;
    let r = radius.clamp(0.0, hw.min(hh));
    let fw = feather.max(0.75);
    let mut mask = vec![0u8; w * h];
    mask.par_chunks_mut(w).enumerate().for_each(|(y, row)| {
        let py = (y as f32 + 0.5 - hh).abs() - (hh - r);
        for x in 0..w {
            let px = (x as f32 + 0.5 - hw).abs() - (hw - r);
            let outside = (px.max(0.0).powi(2) + py.max(0.0).powi(2)).sqrt();
            let inside = px.max(py).min(0.0);
            let sdf = outside + inside - r;
            let cov = (0.5 - sdf / fw).clamp(0.0, 1.0);
            row[x] = (cov * 255.0).round() as u8;
        }
    });
    mask
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn optical_stack_runs_full_pipeline_cleanly() {
        let (w, h) = (160, 90);
        let src = vec![110u8; w * h * 3];
        let cfg = OpticalStackConfig {
            width: w,
            height: h,
            duration_sec: 4.0,
            frame_idx: 3,
            t_out: 0.1,
            gate_weave_intensity: 0.4,
            motion_blur_intensity: 0.4,
            is_transition_burst: true,
            chromatic_aberration_intensity: 0.5,
            halation_intensity: 0.5,
            bloom_intensity: 0.4,
            light_leak_intensity: 0.4,
            film_burn_env: 0.5,
            film_burn_phase: 0.5,
            exposure_ramp_intensity: 0.4,
            fade_transition_sec: 0.15,
            vignette_intensity: 0.6,
            film_grain_intensity: 0.4,
        };
        let out = apply_optical_stack_bgr(&src, &cfg).unwrap();
        assert_eq!(out.len(), src.len());
        // Corner vs warm leaked highlight edge should differ materially.
        assert_ne!(out, src);
    }

    #[test]
    fn rounded_mask_and_rgba_composite_work() {
        let mask = rounded_rect_mask(64, 64, 16.0, 1.5);
        assert_eq!(mask[0], 0);
        assert_eq!(mask[32 * 64 + 32], 255);

        let bg = vec![40u8; 32 * 32 * 3];
        let mut fg = vec![0u8; 32 * 32 * 4];
        for i in 0..32 * 32 {
            fg[i * 4] = 240; // R
            fg[i * 4 + 3] = 128; // ~50% alpha
        }
        let out_no_wrap = composite_rgba_over_bgr(&bg, &fg, 32, 32, 1.0, 0.0).unwrap();
        let out_wrapped = composite_rgba_over_bgr(&bg, &fg, 32, 32, 1.0, 0.25).unwrap();
        assert!(out_no_wrap[2] > 130 && out_no_wrap[0] < 30); // Pure ~50% red over 40 gray
        assert!(out_wrapped[2] > 105 && out_wrapped[2] < out_no_wrap[2]); // Light-wrap pulls edge toward bg
    }
}
