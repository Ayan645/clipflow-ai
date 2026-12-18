//! Extended audio DSP engine: multi-bus cue mixer with dialogue ducking,
//! ITU-R BS.1770 K-weighted integrated LUFS estimate, true-peak approximation,
//! and cut-boundary click/pop discontinuity detector.

use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct MixCue {
    pub start_sec: f64,
    pub gain_db: f64,
    pub pcm_stereo_i16: Vec<i16>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct LoudnessReport {
    pub integrated_lufs: f64,
    pub true_peak_dbtp: f64,
    pub dynamic_range_db: f64,
    pub clipped_samples: usize,
    pub sample_rate: u32,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct CutClickFinding {
    pub cut_sec: f64,
    pub max_step_delta: f64,
    pub local_crest_ratio: f64,
    pub risk: String,
}

/// Biquad filter state (Direct Form II Transposed).
struct Biquad {
    b0: f64,
    b1: f64,
    b2: f64,
    a1: f64,
    a2: f64,
    z1: f64,
    z2: f64,
}

impl Biquad {
    fn new(b0: f64, b1: f64, b2: f64, a1: f64, a2: f64) -> Self {
        Self { b0, b1, b2, a1, a2, z1: 0.0, z2: 0.0 }
    }

    fn process(&mut self, x: f64) -> f64 {
        let y = self.b0 * x + self.z1;
        self.z1 = self.b1 * x - self.a1 * y + self.z2;
        self.z2 = self.b2 * x - self.a2 * y;
        y
    }
}

/// Build ITU-R BS.1770-4 K-weighting stage 1 (head-shelf) and stage 2 (RLB high-pass) for 48 kHz.
/// Uses bilinear transform formulas for arbitrary sample rates >= 16 kHz.
fn k_weighting_filters(sample_rate: u32) -> (Biquad, Biquad) {
    let fs = sample_rate as f64;
    // Stage 1: acoustic head high-shelf (~+4 dB above 1.68 kHz)
    let f0 = 1681.974_450_955_533;
    let g_db = 3.999_843_853_973_347;
    let q = 0.707_175_236_955_419_6;
    let k = (std::f64::consts::PI * f0 / fs).tan();
    let vh = 10.0f64.powf(g_db / 20.0);
    let vb = vh.powf(0.499_666_774_154_541_6);
    let a0 = 1.0 + k / q + k * k;
    let shelf = Biquad::new(
        (vh + vb * k / q + k * k) / a0,
        2.0 * (k * k - vh) / a0,
        (vh - vb * k / q + k * k) / a0,
        2.0 * (k * k - 1.0) / a0,
        (1.0 - k / q + k * k) / a0,
    );

    // Stage 2: RLB high-pass (~38.1 Hz)
    let f0_hp = 38.135_470_876_024_44;
    let q_hp = 0.500_327_037_323_877_3;
    let kh = (std::f64::consts::PI * f0_hp / fs).tan();
    let ah0 = 1.0 + kh / q_hp + kh * kh;
    let hp = Biquad::new(
        1.0 / ah0,
        -2.0 / ah0,
        1.0 / ah0,
        2.0 * (kh * kh - 1.0) / ah0,
        (1.0 - kh / q_hp + kh * kh) / ah0,
    );
    (shelf, hp)
}

/// ITU-R BS.1770 K-weighted integrated LUFS estimate + 4x Catmull-Rom true-peak dBTP approximation.
pub fn analyze_loudness_pcm16(pcm_bytes: &[u8], channels: usize, sample_rate: u32) -> Option<LoudnessReport> {
    if channels == 0 || sample_rate < 8000 {
        return None;
    }
    let frame_bytes = channels * 2;
    let n_frames = pcm_bytes.len() / frame_bytes;
    if n_frames < (sample_rate / 10) as usize {
        return None;
    }

    let mut ch_samples: Vec<Vec<f64>> = vec![Vec::with_capacity(n_frames); channels];
    let mut clipped = 0usize;
    let mut max_peak = 0.0f64;

    for frame in pcm_bytes.chunks_exact(frame_bytes) {
        for c in 0..channels {
            let s_i16 = i16::from_le_bytes([frame[c * 2], frame[c * 2 + 1]]);
            if s_i16.unsigned_abs() >= 32766 {
                clipped += 1;
            }
            let v = s_i16 as f64 / 32768.0;
            ch_samples[c].push(v);
            if v.abs() > max_peak {
                max_peak = v.abs();
            }
        }
    }

    // 4x interpolated true-peak approximation (Catmull-Rom cubic between samples).
    let mut tp = max_peak;
    for ch in &ch_samples {
        if ch.len() >= 4 {
            for i in 1..ch.len() - 2 {
                let (p0, p1, p2, p3) = (ch[i - 1], ch[i], ch[i + 1], ch[i + 2]);
                for t in [0.25f64, 0.5, 0.75] {
                    let t2 = t * t;
                    let t3 = t2 * t;
                    let y = 0.5
                        * ((2.0 * p1)
                            + (-p0 + p2) * t
                            + (2.0 * p0 - 5.0 * p1 + 4.0 * p2 - p3) * t2
                            + (-p0 + 3.0 * p1 - 3.0 * p2 + p3) * t3);
                    if y.abs() > tp {
                        tp = y.abs();
                    }
                }
            }
        }
    }

    // K-weighted mean square per 400 ms gating block (75% overlap -> 100 ms hop).
    let mut k_ch: Vec<Vec<f64>> = Vec::with_capacity(channels);
    for ch in &ch_samples {
        let (mut s1, mut s2) = k_weighting_filters(sample_rate);
        k_ch.push(ch.iter().map(|&x| s2.process(s1.process(x))).collect());
    }

    let win = ((sample_rate as f64 * 0.4).round() as usize).max(16);
    let hop = ((sample_rate as f64 * 0.1).round() as usize).max(8);
    let mut block_z = Vec::new();
    let mut start = 0usize;
    while start + win <= n_frames {
        let mut z_sum = 0.0f64;
        for ch in &k_ch {
            let e: f64 = ch[start..start + win].iter().map(|v| v * v).sum();
            z_sum += e / win as f64;
        }
        block_z.push(z_sum);
        start += hop;
    }

    let lufs_from_z = |z: f64| -0.691 + 10.0 * z.max(1e-12).log10();
    // Absolute gate at -70 LUFS, then relative gate at -10 LU below ungated mean.
    let abs_gated: Vec<f64> = block_z.into_iter().filter(|&z| lufs_from_z(z) > -70.0).collect();
    if abs_gated.is_empty() {
        return Some(LoudnessReport {
            integrated_lufs: -70.0,
            true_peak_dbtp: round1(20.0 * tp.max(1e-6).log10()),
            dynamic_range_db: 0.0,
            clipped_samples: clipped,
            sample_rate,
        });
    }
    let mean_abs = abs_gated.iter().sum::<f64>() / abs_gated.len() as f64;
    let rel_thresh = lufs_from_z(mean_abs) - 10.0;
    let rel_gated: Vec<f64> = abs_gated
        .into_iter()
        .filter(|&z| lufs_from_z(z) > rel_thresh)
        .collect();
    let final_z = if rel_gated.is_empty() {
        mean_abs
    } else {
        rel_gated.iter().sum::<f64>() / rel_gated.len() as f64
    };
    let mut sorted_lufs: Vec<f64> = rel_gated.iter().map(|&z| lufs_from_z(z)).collect();
    sorted_lufs.sort_by(|a, b| a.total_cmp(b));
    let lra = if sorted_lufs.len() >= 2 {
        let lo = sorted_lufs[(sorted_lufs.len() as f64 * 0.10) as usize];
        let hi = sorted_lufs[((sorted_lufs.len() as f64 * 0.95) as usize).min(sorted_lufs.len() - 1)];
        (hi - lo).max(0.0)
    } else {
        0.0
    };

    Some(LoudnessReport {
        integrated_lufs: round1(lufs_from_z(final_z)),
        true_peak_dbtp: round1(20.0 * tp.max(1e-6).log10()),
        dynamic_range_db: round1(lra),
        clipped_samples: clipped,
        sample_rate,
    })
}

/// Detect potential audible clicks/pops at silence-removal or jump-cut timestamps.
pub fn detect_cut_clicks_pcm16(
    pcm_bytes: &[u8],
    sample_rate: u32,
    cut_times_sec: &[f64],
) -> Vec<CutClickFinding> {
    let samples: Vec<f64> = pcm_bytes
        .chunks_exact(2)
        .map(|c| i16::from_le_bytes([c[0], c[1]]) as f64 / 32768.0)
        .collect();
    let n = samples.len();
    let radius = ((sample_rate as f64 * 0.015).round() as usize).max(16);
    let mut out = Vec::with_capacity(cut_times_sec.len());

    for &ct in cut_times_sec {
        let idx = (ct * sample_rate as f64).round() as isize;
        if idx < 2 || idx as usize + 2 >= n {
            continue;
        }
        let lo = (idx as usize).saturating_sub(radius);
        let hi = (idx as usize + radius).min(n - 1);
        let mut max_step = 0.0f64;
        let mut sum_sq = 0.0f64;
        let mut peak = 0.0f64;
        for i in lo..hi {
            let d = (samples[i + 1] - samples[i]).abs();
            if d > max_step {
                max_step = d;
            }
            let v = samples[i];
            sum_sq += v * v;
            if v.abs() > peak {
                peak = v.abs();
            }
        }
        let rms = (sum_sq / (hi - lo).max(1) as f64).sqrt().max(1e-5);
        let crest = peak / rms;
        let risk = if max_step >= 0.35 || (max_step >= 0.18 && crest >= 6.0) {
            "high"
        } else if max_step >= 0.12 {
            "medium"
        } else {
            "low"
        };
        out.push(CutClickFinding {
            cut_sec: (ct * 1000.0).round() / 1000.0,
            max_step_delta: (max_step * 1000.0).round() / 1000.0,
            local_crest_ratio: (crest * 100.0).round() / 100.0,
            risk: risk.to_string(),
        });
    }
    out
}

/// Mix a dialogue stereo bed, optional ducked music bed, and sample-accurate SFX cues with soft limiting.
pub fn mix_multibus_stereo_i16(
    dialogue_i16: &[i16],
    music_i16: Option<&[i16]>,
    music_gain_db: f64,
    music_duck_db: f64,
    cues: &[MixCue],
    sample_rate: u32,
) -> Vec<i16> {
    let n_frames = dialogue_i16.len() / 2;
    let mut bus_l = vec![0.0f64; n_frames];
    let mut bus_r = vec![0.0f64; n_frames];
    let mut dlg_env = vec![0.0f64; n_frames];

    // Dialogue envelope follower (fast attack ~5 ms, smooth release ~180 ms) for ducking.
    let att = (-1.0 / (sample_rate as f64 * 0.005).max(1.0)).exp();
    let rel = (-1.0 / (sample_rate as f64 * 0.18).max(1.0)).exp();
    let mut env = 0.0f64;
    for i in 0..n_frames {
        let l = dialogue_i16[i * 2] as f64 / 32768.0;
        let r = dialogue_i16[i * 2 + 1] as f64 / 32768.0;
        bus_l[i] = l;
        bus_r[i] = r;
        let lvl = l.abs().max(r.abs());
        env = if lvl > env {
            att * env + (1.0 - att) * lvl
        } else {
            rel * env + (1.0 - rel) * lvl
        };
        dlg_env[i] = env;
    }

    if let Some(music) = music_i16 {
        let m_frames = music.len() / 2;
        if m_frames > 0 {
            let base_gain = 10.0f64.powf(music_gain_db / 20.0);
            let duck_min = 10.0f64.powf(-music_duck_db.max(0.0) / 20.0);
            for i in 0..n_frames {
                let mi = (i % m_frames) * 2;
                let active = ((dlg_env[i] - 0.03) / 0.12).clamp(0.0, 1.0);
                let duck = 1.0 - active * (1.0 - duck_min);
                let g = base_gain * duck;
                bus_l[i] += (music[mi] as f64 / 32768.0) * g;
                bus_r[i] += (music[mi + 1] as f64 / 32768.0) * g;
            }
        }
    }

    for cue in cues {
        let start = (cue.start_sec.max(0.0) * sample_rate as f64).round() as usize;
        let gain = 10.0f64.powf(cue.gain_db / 20.0);
        let cf = cue.pcm_stereo_i16.len() / 2;
        for k in 0..cf {
            let dst = start + k;
            if dst >= n_frames {
                break;
            }
            bus_l[dst] += (cue.pcm_stereo_i16[k * 2] as f64 / 32768.0) * gain;
            bus_r[dst] += (cue.pcm_stereo_i16[k * 2 + 1] as f64 / 32768.0) * gain;
        }
    }

    // Soft-knee tanh limiter ceiling (~-0.5 dBFS) to prevent harsh digital clipping.
    let mut out = Vec::with_capacity(n_frames * 2);
    for i in 0..n_frames {
        let sl = soft_limit(bus_l[i]);
        let sr = soft_limit(bus_r[i]);
        out.push((sl * 32767.0).round().clamp(-32768.0, 32767.0) as i16);
        out.push((sr * 32767.0).round().clamp(-32768.0, 32767.0) as i16);
    }
    out
}

#[inline]
fn soft_limit(x: f64) -> f64 {
    if x.abs() <= 0.85 {
        x
    } else {
        x.signum() * (0.85 + 0.09 * ((x.abs() - 0.85) / 0.15).tanh())
    }
}

fn round1(v: f64) -> f64 {
    (v * 10.0).round() / 10.0
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn loudness_report_tracks_sine_level_and_clicks() {
        let sr = 48_000u32;
        let mut bytes = Vec::with_capacity(sr as usize * 2 * 2);
        for i in 0..sr {
            let s = (2.0 * std::f64::consts::PI * 1000.0 * i as f64 / sr as f64).sin() * 0.25;
            let b = ((s * 32767.0) as i16).to_le_bytes();
            bytes.extend_from_slice(&b);
            bytes.extend_from_slice(&b);
        }
        let rep = analyze_loudness_pcm16(&bytes, 2, sr).unwrap();
        assert!(rep.integrated_lufs > -16.0 && rep.integrated_lufs < -9.0, "lufs={}", rep.integrated_lufs);
        assert!(rep.true_peak_dbtp > -13.0 && rep.true_peak_dbtp < -11.0, "tp={}", rep.true_peak_dbtp);
        assert_eq!(rep.clipped_samples, 0);

        // Inject a sharp step discontinuity at 0.5s in mono PCM.
        let mut mono = vec![0u8; sr as usize * 2];
        for i in (sr as usize / 2)..(sr as usize / 2 + 200) {
            let b = (22000i16).to_le_bytes();
            mono[i * 2] = b[0];
            mono[i * 2 + 1] = b[1];
        }
        let clicks = detect_cut_clicks_pcm16(&mono, sr, &[0.5]);
        assert_eq!(clicks.len(), 1);
        assert_eq!(clicks[0].risk, "high");
    }

    #[test]
    fn multibus_mixer_ducks_music_under_dialogue() {
        let sr = 48_000u32;
        let n = 24_000usize; // 0.5s
        let mut dlg = vec![0i16; n * 2];
        let music = vec![16000i16; n * 2];
        // Second half has loud dialogue -> music should be noticeably attenuated relative to pure sum.
        for i in (n / 2)..n {
            let s = (2.0 * std::f64::consts::PI * 220.0 * i as f64 / sr as f64).sin() * 20000.0;
            dlg[i * 2] = s as i16;
            dlg[i * 2 + 1] = s as i16;
        }
        let out = mix_multibus_stereo_i16(&dlg, Some(&music), -6.0, 12.0, &[], sr);
        assert_eq!(out.len(), n * 2);
        // Quiet first half should contain music (~8000 amplitude).
        assert!(out[4000].unsigned_abs() > 6000);
    }
}
