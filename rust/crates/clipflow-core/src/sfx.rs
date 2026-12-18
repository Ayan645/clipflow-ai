//! Deterministic 48 kHz stereo procedural SFX synthesizer in pure Rust.
//! Zero external DSP crates or third-party copyrighted audio samples.

use std::f64::consts::PI;
use std::fs::File;
use std::io::{self, Write};
use std::path::Path;

pub const SAMPLE_RATE: usize = 48_000;
pub const SUPPORTED_SFX: &[&str] = &[
    "whoosh",
    "swoosh",
    "film_burn",
    "impact",
    "editorial_hit",
    "pop",
    "click",
    "riser",
    "ambient_warm",
    "reverse_whoosh",
    "sub_hit",
    "tape_stop",
    "ui_blip",
    "shutter",
];

#[derive(Clone, Copy)]
struct Rng(u64);

impl Rng {
    fn new(seed: u64) -> Self {
        Self(seed)
    }

    fn next_u64(&mut self) -> u64 {
        self.0 = self.0.wrapping_add(0x9E37_79B9_7F4A_7C15);
        let mut z = self.0;
        z = (z ^ (z >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
        z = (z ^ (z >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
        z ^ (z >> 31)
    }

    fn next_f64(&mut self) -> f64 {
        ((self.next_u64() >> 11) as f64) * (1.0 / ((1u64 << 53) as f64))
    }

    fn next_normal(&mut self) -> f64 {
        let u1 = self.next_f64().max(1e-12);
        let u2 = self.next_f64();
        (-2.0 * u1.ln()).sqrt() * (2.0 * PI * u2).cos()
    }
}

/// In-place radix-2 Cooley-Tukey FFT (`buf.len()` must be a power of 2).
fn fft_radix2(buf: &mut [(f64, f64)], inverse: bool) {
    let n = buf.len();
    let mut j = 0usize;
    for i in 1..n {
        let mut bit = n >> 1;
        while j & bit != 0 {
            j ^= bit;
            bit >>= 1;
        }
        j ^= bit;
        if i < j {
            buf.swap(i, j);
        }
    }

    let sign = if inverse { 1.0 } else { -1.0 };
    let mut len = 2;
    while len <= n {
        let ang = sign * 2.0 * PI / len as f64;
        let wlen = (ang.cos(), ang.sin());
        let half = len / 2;
        for start in (0..n).step_by(len) {
            let (mut wr, mut wi) = (1.0, 0.0);
            for k in 0..half {
                let u = buf[start + k];
                let t = buf[start + k + half];
                let vr = t.0 * wr - t.1 * wi;
                let vi = t.0 * wi + t.1 * wr;
                buf[start + k] = (u.0 + vr, u.1 + vi);
                buf[start + k + half] = (u.0 - vr, u.1 - vi);
                let next_wr = wr * wlen.0 - wi * wlen.1;
                wi = wr * wlen.1 + wi * wlen.0;
                wr = next_wr;
            }
        }
        len <<= 1;
    }

    if inverse {
        let inv = 1.0 / n as f64;
        for v in buf.iter_mut() {
            v.0 *= inv;
            v.1 *= inv;
        }
    }
}

fn shaped_band_noise(n: usize, centre_hz: &[f64], width_oct: &[f64], seed: u64) -> Vec<f64> {
    const N_FFT: usize = 1024;
    const HOP: usize = 256;
    let mut rng = Rng::new(seed);
    let total = n + 2 * N_FFT;
    let x: Vec<f64> = (0..total).map(|_| rng.next_normal()).collect();

    let win: Vec<f64> = (0..N_FFT)
        .map(|i| 0.5 * (1.0 - (2.0 * PI * i as f64 / (N_FFT - 1) as f64).cos()))
        .collect();
    let log_f: Vec<f64> = (0..=N_FFT / 2)
        .map(|k| ((k as f64 * SAMPLE_RATE as f64 / N_FFT as f64).max(1.0)).log2())
        .collect();

    let mut out = vec![0.0f64; total];
    let mut weight = vec![0.0f64; total];
    let mut spec = vec![(0.0f64, 0.0f64); N_FFT];

    let mut start = 0usize;
    while start < n + N_FFT {
        let idx = (start + N_FFT / 2).saturating_sub(N_FFT).min(n - 1);
        let sigma = width_oct[idx].max(0.08) / 2.355;
        let log_c = centre_hz[idx].max(20.0).log2();

        for i in 0..N_FFT {
            spec[i] = (x[start + i] * win[i], 0.0);
        }
        fft_radix2(&mut spec, false);

        for k in 0..=N_FFT / 2 {
            let d = (log_f[k] - log_c) / sigma;
            let mask = (-0.5 * d * d).exp();
            spec[k].0 *= mask;
            spec[k].1 *= mask;
            if k > 0 && k < N_FFT / 2 {
                let m = N_FFT - k;
                spec[m].0 *= mask;
                spec[m].1 *= mask;
            }
        }
        fft_radix2(&mut spec, true);

        for i in 0..N_FFT {
            let w = win[i];
            out[start + i] += spec[i].0 * w;
            weight[start + i] += w * w;
        }
        start += HOP;
    }

    let mut y: Vec<f64> = (0..n)
        .map(|i| out[N_FFT + i] / weight[N_FFT + i].max(1e-4))
        .collect();
    let max_abs = y.iter().map(|v| v.abs()).fold(0.0f64, f64::max) + 1e-9;
    for v in y.iter_mut() {
        *v /= max_abs;
    }
    y
}

fn glide_phase(freq_hz: &[f64]) -> Vec<f64> {
    let mut cum = 0.0f64;
    freq_hz
        .iter()
        .map(|&f| {
            cum += f;
            (2.0 * PI * cum / SAMPLE_RATE as f64).sin()
        })
        .collect()
}

fn pan_stereo(mono: &[f64], pan: &[f64]) -> Vec<(f64, f64)> {
    mono.iter()
        .zip(pan.iter())
        .map(|(&m, &p)| {
            let theta = (p.clamp(-1.0, 1.0) + 1.0) * PI / 4.0;
            (m * theta.cos(), m * theta.sin())
        })
        .collect()
}

/// Synthesize interleaved 48 kHz 16-bit stereo PCM (`L, R, L, R, ...`) for a built-in SFX.
pub fn synth_sfx_pcm16(name: &str) -> Result<Vec<i16>, &'static str> {
    let key = name.trim().to_ascii_lowercase();
    let stereo: Vec<(f64, f64)> = match key.as_str() {
        "whoosh" => {
            let dur = 0.56;
            let n = (dur * SAMPLE_RATE as f64) as usize;
            let t: Vec<f64> = (0..n).map(|i| i as f64 / SAMPLE_RATE as f64).collect();
            let peak = 0.28;
            let env: Vec<f64> = t
                .iter()
                .map(|&x| {
                    let s = if x < peak { 0.13 } else { 0.09 };
                    (-((x - peak) / s).powi(2)).exp()
                })
                .collect();
            let centre: Vec<f64> = env
                .iter()
                .map(|&e| 320.0 * (2800.0f64 / 320.0).powf(e.powf(0.7)))
                .collect();
            let air = shaped_band_noise(n, &centre, &vec![1.35; n], 101);
            let body_c: Vec<f64> = centre.iter().map(|&c| c * 0.42).collect();
            let body = shaped_band_noise(n, &body_c, &vec![1.7; n], 102);
            let mono: Vec<f64> = (0..n)
                .map(|i| (air[i] + 0.45 * body[i]) * env[i])
                .collect();
            let pan: Vec<f64> = t.iter().map(|&x| -0.65 + 1.3 * (x / dur)).collect();
            pan_stereo(&mono, &pan)
        }
        "swoosh" => {
            let dur = 0.36;
            let n = (dur * SAMPLE_RATE as f64) as usize;
            let t: Vec<f64> = (0..n).map(|i| i as f64 / SAMPLE_RATE as f64).collect();
            let peak = 0.29;
            let env: Vec<f64> = t
                .iter()
                .map(|&x| {
                    if x < peak {
                        (x / peak).powf(2.2)
                    } else {
                        (-(x - peak) / 0.024).exp()
                    }
                })
                .collect();
            let centre: Vec<f64> = t
                .iter()
                .map(|&x| 420.0 * (4200.0f64 / 420.0).powf((x / peak).clamp(0.0, 1.0).powf(1.35)))
                .collect();
            let air = shaped_band_noise(n, &centre, &vec![1.05; n], 201);
            let mono: Vec<f64> = (0..n)
                .map(|i| air[i] * env[i] * (t[i] / 0.01).clamp(0.0, 1.0))
                .collect();
            let pan: Vec<f64> = t
                .iter()
                .map(|&x| 0.5 * (1.0 - (x / peak).clamp(0.0, 1.0)))
                .collect();
            pan_stereo(&mono, &pan)
        }
        "film_burn" => {
            let dur = 0.65;
            let n = (dur * SAMPLE_RATE as f64) as usize;
            let t: Vec<f64> = (0..n).map(|i| i as f64 / SAMPLE_RATE as f64).collect();
            let env: Vec<f64> = t
                .iter()
                .map(|&x| (PI * (x / dur).clamp(0.0, 1.0)).sin().powf(1.4))
                .collect();
            let warm_c: Vec<f64> = env.iter().map(|&e| 220.0 + 480.0 * e).collect();
            let warm_pad = shaped_band_noise(n, &warm_c, &vec![1.6; n], 301);
            let crackle = shaped_band_noise(n, &vec![2800.0; n], &vec![0.9; n], 302);
            let mut rng = Rng::new(303);
            let mono: Vec<f64> = (0..n)
                .map(|i| {
                    let flutter = if rng.next_f64() > 0.996 { 0.45 } else { 0.0 };
                    let sub = (2.0 * PI * 68.0 * t[i]).sin() * 0.25;
                    (warm_pad[i] * 0.72 + crackle[i] * 0.16 + flutter + sub) * env[i]
                })
                .collect();
            let pan: Vec<f64> = t.iter().map(|&x| 0.25 * (x * 7.0).sin()).collect();
            pan_stereo(&mono, &pan)
        }
        "impact" => {
            let dur = 0.72;
            let n = (dur * SAMPLE_RATE as f64) as usize;
            let t: Vec<f64> = (0..n).map(|i| i as f64 / SAMPLE_RATE as f64).collect();
            let f: Vec<f64> = t.iter().map(|&x| 46.0 + 78.0 * (-x / 0.055).exp()).collect();
            let glide = glide_phase(&f);
            let punch = shaped_band_noise(n, &vec![820.0; n], &vec![1.8; n], 401);
            let mono: Vec<f64> = (0..n)
                .map(|i| {
                    let sub = (2.1 * glide[i] * (-t[i] / 0.17).exp()).tanh();
                    let p = punch[i] * (-t[i] / 0.04).exp();
                    (0.75 * sub + 0.45 * p)
                        * (t[i] / 0.002).clamp(0.0, 1.0)
                        * ((dur - t[i]) / 0.06).clamp(0.0, 1.0)
                })
                .collect();
            pan_stereo(&mono, &vec![0.0; n])
        }
        "pop" => {
            let dur = 0.14;
            let n = (dur * SAMPLE_RATE as f64) as usize;
            let t: Vec<f64> = (0..n).map(|i| i as f64 / SAMPLE_RATE as f64).collect();
            let f: Vec<f64> = t
                .iter()
                .map(|&x| 920.0 - (920.0 - 280.0) * (-x / 0.012).exp())
                .collect();
            let glide = glide_phase(&f);
            let mono: Vec<f64> = (0..n)
                .map(|i| {
                    let tone = glide[i] * (-t[i] / 0.028).exp();
                    let thump = (2.0 * PI * 160.0 * t[i]).sin() * (-t[i] / 0.016).exp();
                    (tone + 0.5 * thump) * (t[i] / 0.001).clamp(0.0, 1.0)
                })
                .collect();
            pan_stereo(&mono, &vec![0.0; n])
        }
        "click" => {
            let dur = 0.05;
            let n = (dur * SAMPLE_RATE as f64) as usize;
            let mono: Vec<f64> = (0..n)
                .map(|i| {
                    let x = i as f64 / SAMPLE_RATE as f64;
                    ((2.0 * PI * 2400.0 * x).sin() * (-x / 0.003).exp()
                        + 0.5 * (2.0 * PI * 920.0 * x).sin() * (-x / 0.007).exp())
                        * (x / 0.0004).clamp(0.0, 1.0)
                })
                .collect();
            pan_stereo(&mono, &vec![0.0; n])
        }
        "riser" => {
            let dur = 1.25;
            let n = (dur * SAMPLE_RATE as f64) as usize;
            let t: Vec<f64> = (0..n).map(|i| i as f64 / SAMPLE_RATE as f64).collect();
            let ramp: Vec<f64> = t.iter().map(|&x| (x / dur).powf(2.2)).collect();
            let centre: Vec<f64> = ramp.iter().map(|&r| 350.0 + 4800.0 * r).collect();
            let air = shaped_band_noise(n, &centre, &vec![1.2; n], 501);
            let f: Vec<f64> = ramp.iter().map(|&r| 180.0 + 960.0 * r).collect();
            let shimmer = glide_phase(&f);
            let mono: Vec<f64> = (0..n)
                .map(|i| (air[i] + shimmer[i] * 0.25) * ramp[i] * ((dur - t[i]) / 0.03).clamp(0.0, 1.0))
                .collect();
            pan_stereo(&mono, &vec![0.0; n])
        }
        "editorial_hit" => {
            let (dur, contact) = (0.34, 0.045);
            let n = (dur * SAMPLE_RATE as f64) as usize;
            let t: Vec<f64> = (0..n).map(|i| i as f64 / SAMPLE_RATE as f64).collect();
            let after: Vec<f64> = t.iter().map(|&x| (x - contact).max(0.0)).collect();
            let sweep: Vec<f64> = t.iter().map(|&x| (x / contact).clamp(0.0, 1.0)).collect();
            let air_c: Vec<f64> = sweep.iter().map(|&s| 540.0 + 1670.0 * s).collect();
            let air = shaped_band_noise(n, &air_c, &vec![1.22; n], 801);
            let prelap: Vec<f64> = (0..n)
                .map(|i| 0.18 * air[i] * sweep[i].powi(2) * (-after[i] / 0.022).exp())
                .collect();
            let f: Vec<f64> = after.iter().map(|&a| 58.0 + 44.0 * (-a / 0.021).exp()).collect();
            let glide = glide_phase(&f);
            let grain = shaped_band_noise(n, &vec![1260.0; n], &vec![1.55; n], 802);
            let pan_pre: Vec<f64> = sweep.iter().map(|&s| -0.42 + 0.42 * s).collect();
            let s_pre = pan_stereo(&prelap, &pan_pre);
            let tap: Vec<f64> = (0..n)
                .map(|i| {
                    let body = glide[i] * (-after[i] / 0.073).exp();
                    let attack = (after[i] / 0.002).min(1.0);
                    (0.8 * body + 0.66 * grain[i] * (-after[i] / 0.028).exp()) * attack
                })
                .collect();
            let s_tap = pan_stereo(&tap, &vec![0.0; n]);
            (0..n)
                .map(|i| {
                    let fade = ((dur - t[i]) / 0.04).clamp(0.0, 1.0);
                    ((s_pre[i].0 + s_tap[i].0) * fade, (s_pre[i].1 + s_tap[i].1) * fade)
                })
                .collect()
        }
        "reverse_whoosh" => {
            let dur = 0.55;
            let n = (dur * SAMPLE_RATE as f64) as usize;
            let t: Vec<f64> = (0..n).map(|i| i as f64 / SAMPLE_RATE as f64).collect();
            let u: Vec<f64> = t.iter().map(|&x| x / dur).collect();
            let air_c: Vec<f64> = u.iter().map(|&v| 220.0 + 2400.0 * v * v).collect();
            let air = shaped_band_noise(n, &air_c, &vec![1.25; n], 901);
            let f: Vec<f64> = u.iter().map(|&v| 140.0 + 1750.0 * v.powf(2.2)).collect();
            let sweep = glide_phase(&f);
            let mono: Vec<f64> = (0..n)
                .map(|i| {
                    let env = u[i].powf(3.1) * ((1.0 - u[i]) / 0.04).clamp(0.0, 1.0);
                    (air[i] * 0.65 + sweep[i] * 0.38) * env
                })
                .collect();
            let pan: Vec<f64> = u.iter().map(|&v| -0.35 + 0.35 * v).collect();
            pan_stereo(&mono, &pan)
        }
        "sub_hit" => {
            let dur = 0.80;
            let n = (dur * SAMPLE_RATE as f64) as usize;
            let t: Vec<f64> = (0..n).map(|i| i as f64 / SAMPLE_RATE as f64).collect();
            let f: Vec<f64> = t.iter().map(|&x| 32.0 + 64.0 * (-x / 0.07).exp()).collect();
            let glide = glide_phase(&f);
            let punch = shaped_band_noise(n, &vec![950.0; n], &vec![1.5; n], 902);
            let mono: Vec<f64> = (0..n)
                .map(|i| {
                    let sub = glide[i] * (-t[i] / 0.23).exp();
                    let p = punch[i] * (-t[i] / 0.015).exp() * 0.42;
                    ((sub * 0.92 + p) * 1.35).tanh()
                        * (t[i] / 0.002).clamp(0.0, 1.0)
                        * ((dur - t[i]) / 0.06).clamp(0.0, 1.0)
                })
                .collect();
            pan_stereo(&mono, &vec![0.0; n])
        }
        "tape_stop" => {
            let dur = 0.48;
            let n = (dur * SAMPLE_RATE as f64) as usize;
            let t: Vec<f64> = (0..n).map(|i| i as f64 / SAMPLE_RATE as f64).collect();
            let u: Vec<f64> = t.iter().map(|&x| x / dur).collect();
            let f: Vec<f64> = u
                .iter()
                .map(|&v| 440.0 * (1.0 - v.powf(0.72)).max(0.0).powi(2) + 28.0)
                .collect();
            let glide = glide_phase(&f);
            let mono: Vec<f64> = (0..n)
                .map(|i| {
                    glide[i]
                        * (-u[i] * 2.8).exp()
                        * (t[i] / 0.003).clamp(0.0, 1.0)
                        * ((dur - t[i]) / 0.03).clamp(0.0, 1.0)
                })
                .collect();
            pan_stereo(&mono, &vec![0.0; n])
        }
        "ui_blip" => {
            let dur = 0.16;
            let n = (dur * SAMPLE_RATE as f64) as usize;
            let mono: Vec<f64> = (0..n)
                .map(|i| {
                    let x = i as f64 / SAMPLE_RATE as f64;
                    let p1 = (2.0 * PI * 980.0 * x).sin() * (-x / 0.031).exp();
                    let p2 = if x >= 0.04 {
                        let t2 = x - 0.04;
                        0.65 * (2.0 * PI * 1470.0 * t2).sin() * (-t2 / 0.026).exp()
                    } else {
                        0.0
                    };
                    (p1 + p2) * (x / 0.001).clamp(0.0, 1.0)
                })
                .collect();
            pan_stereo(&mono, &vec![0.12; n])
        }
        "shutter" => {
            let dur = 0.12;
            let n = (dur * SAMPLE_RATE as f64) as usize;
            let t: Vec<f64> = (0..n).map(|i| i as f64 / SAMPLE_RATE as f64).collect();
            let sn1 = shaped_band_noise(n, &vec![2200.0; n], &vec![1.6; n], 903);
            let sn2 = shaped_band_noise(n, &vec![1450.0; n], &vec![1.4; n], 904);
            let mono: Vec<f64> = (0..n)
                .map(|i| {
                    let env = (-t[i] / 0.009).exp() + 0.62 * (-(t[i] - 0.035).abs() / 0.007).exp();
                    (sn1[i] * 0.6 + sn2[i] * 0.4) * env * (t[i] / 0.0005).clamp(0.0, 1.0)
                })
                .collect();
            pan_stereo(&mono, &vec![0.0; n])
        }
        "ambient_warm" => {
            let dur = 3.0;
            let n = (dur * SAMPLE_RATE as f64) as usize;
            let warm_l = shaped_band_noise(n, &vec![240.0; n], &vec![2.2; n], 601);
            let warm_r = shaped_band_noise(n, &vec![260.0; n], &vec![2.2; n], 602);
            (0..n)
                .map(|i| {
                    let x = i as f64 / SAMPLE_RATE as f64;
                    let fade = (x / 0.15).clamp(0.0, 1.0) * ((dur - x) / 0.15).clamp(0.0, 1.0);
                    (warm_l[i] * 0.35 * fade, warm_r[i] * 0.35 * fade)
                })
                .collect()
        }
        _ => return Err("unsupported SFX name"),
    };

    let peak = stereo
        .iter()
        .map(|&(l, r)| l.abs().max(r.abs()))
        .fold(0.0f64, f64::max);
    let scale = if peak > 0.0 { 0.89 / peak } else { 1.0 };
    let mut pcm = Vec::with_capacity(stereo.len() * 2);
    for (l, r) in stereo {
        let ls = (l * scale).clamp(-0.95, 0.95);
        let rs = (r * scale).clamp(-0.95, 0.95);
        pcm.push((ls * 32767.0).round().clamp(-32768.0, 32767.0) as i16);
        pcm.push((rs * 32767.0).round().clamp(-32768.0, 32767.0) as i16);
    }
    Ok(pcm)
}

pub fn write_sfx_wav(name: &str, path: &Path) -> io::Result<()> {
    let pcm = synth_sfx_pcm16(name)
        .map_err(|e| io::Error::new(io::ErrorKind::InvalidInput, e))?;
    if let Some(parent) = path.parent() {
        std::fs::create_dir_all(parent)?;
    }
    let data_bytes = (pcm.len() * 2) as u32;
    let file_bytes = 36 + data_bytes;
    let byte_rate = (SAMPLE_RATE * 2 * 2) as u32;

    let mut tmp = path.to_path_buf();
    tmp.set_extension("wav.tmp");
    {
        let mut f = File::create(&tmp)?;
        f.write_all(b"RIFF")?;
        f.write_all(&file_bytes.to_le_bytes())?;
        f.write_all(b"WAVEfmt ")?;
        f.write_all(&16u32.to_le_bytes())?;
        f.write_all(&1u16.to_le_bytes())?; // PCM
        f.write_all(&2u16.to_le_bytes())?; // stereo
        f.write_all(&(SAMPLE_RATE as u32).to_le_bytes())?;
        f.write_all(&byte_rate.to_le_bytes())?;
        f.write_all(&4u16.to_le_bytes())?; // block align
        f.write_all(&16u16.to_le_bytes())?; // bits per sample
        f.write_all(b"data")?;
        f.write_all(&data_bytes.to_le_bytes())?;
        let mut raw = Vec::with_capacity(data_bytes as usize);
        for s in pcm {
            raw.extend_from_slice(&s.to_le_bytes());
        }
        f.write_all(&raw)?;
    }
    std::fs::rename(&tmp, path)?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn all_supported_sfx_synthesize_cleanly_at_peak_limit() {
        for name in SUPPORTED_SFX {
            let pcm = synth_sfx_pcm16(name).unwrap();
            assert!(pcm.len() > 2000, "{name} too short");
            assert_eq!(pcm.len() % 2, 0);
            let peak = pcm.iter().map(|s| s.unsigned_abs()).max().unwrap();
            // Target ~0.89 * 32767 = 29162
            assert!(peak > 28000 && peak <= 30000, "{name} peak={peak}");
        }
    }
}
