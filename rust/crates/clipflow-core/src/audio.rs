use serde::{Deserialize, Serialize};

#[derive(Debug, Clone, Serialize, Deserialize, PartialEq)]
pub struct AudioDynamics {
    pub rms_dbfs: f64,
    pub crest_db: f64,
    pub pause_ratio: f64,
    pub block_dbfs_p10_p50_p90: Option<[f64; 3]>,
}

fn round1(v: f64) -> f64 {
    (v * 10.0).round() / 10.0
}

fn round2(v: f64) -> f64 {
    (v * 100.0).round() / 100.0
}

fn percentile_linear(sorted: &[f64], pct: f64) -> f64 {
    if sorted.is_empty() {
        return 0.0;
    }
    if sorted.len() == 1 {
        return sorted[0];
    }
    let pos = (pct / 100.0) * (sorted.len() - 1) as f64;
    let lo = pos.floor() as usize;
    let hi = (lo + 1).min(sorted.len() - 1);
    let frac = pos - lo as f64;
    sorted[lo] + (sorted[hi] - sorted[lo]) * frac
}

/// Compute RMS dBFS, crest dB, pause ratio, and 200 ms block dBFS [p10, p50, p90] from s16le mono PCM.
/// Mirrors `reference_dna.py` exact math with zero heap-temp float frame copies.
pub fn audio_dynamics_pcm16(pcm_bytes: &[u8], sample_rate: u32) -> Option<AudioDynamics> {
    let n_samples = pcm_bytes.len() / 2;
    let min_samples = (sample_rate / 10).max(80) as usize;
    if n_samples < min_samples {
        return None;
    }

    let mut sum_sq = 0.0f64;
    let mut peak = 0.0f64;
    let win_n = (sample_rate / 5).max(1) as usize; // 200 ms
    let mut block_rms = Vec::with_capacity(n_samples / win_n + 1);
    let mut cur_sq = 0.0f64;
    let mut cur_cnt = 0usize;

    for chunk in pcm_bytes.chunks_exact(2) {
        let s = i16::from_le_bytes([chunk[0], chunk[1]]) as f64 / 32768.0;
        let sq = s * s;
        sum_sq += sq;
        let a = s.abs();
        if a > peak {
            peak = a;
        }
        cur_sq += sq;
        cur_cnt += 1;
        if cur_cnt == win_n {
            block_rms.push((cur_sq / win_n as f64).sqrt());
            cur_sq = 0.0;
            cur_cnt = 0;
        }
    }

    let rms = (sum_sq / n_samples as f64).sqrt();
    let rms_dbfs = round1(20.0 * (rms + 1e-6).log10());
    let crest_db = round1(20.0 * ((peak + 1e-6) / (rms + 1e-6)).log10());

    let (pause_ratio, percentiles) = if !block_rms.is_empty() {
        let threshold = rms * 0.22;
        let silent = block_rms.iter().filter(|&&b| b < threshold).count();
        let pause = round2(silent as f64 / block_rms.len() as f64);
        let mut levels: Vec<f64> = block_rms
            .iter()
            .map(|&b| 20.0 * b.max(1e-6).log10())
            .collect();
        levels.sort_by(|a, b| a.total_cmp(b));
        (
            pause,
            Some([
                round1(percentile_linear(&levels, 10.0)),
                round1(percentile_linear(&levels, 50.0)),
                round1(percentile_linear(&levels, 90.0)),
            ]),
        )
    } else {
        (0.0, None)
    };

    Some(AudioDynamics {
        rms_dbfs,
        crest_db,
        pause_ratio,
        block_dbfs_p10_p50_p90: percentiles,
    })
}

/// Lightweight positive energy-flux onset detector on mono s16le PCM (returns timestamps in seconds).
pub fn onset_candidates_pcm16(pcm_bytes: &[u8], sample_rate: u32) -> Vec<f64> {
    let n_samples = pcm_bytes.len() / 2;
    let hop = ((sample_rate / 100).max(1)) as usize; // 10 ms hop
    if n_samples < hop * 4 {
        return Vec::new();
    }

    let mut energies = Vec::with_capacity(n_samples / hop);
    for frame in pcm_bytes.chunks_exact(hop * 2) {
        let mut sum_sq = 0.0f64;
        for s in frame.chunks_exact(2) {
            let v = i16::from_le_bytes([s[0], s[1]]) as f64 / 32768.0;
            sum_sq += v * v;
        }
        energies.push((sum_sq / hop as f64).sqrt());
    }

    let mut flux = Vec::with_capacity(energies.len());
    flux.push(0.0);
    for i in 1..energies.len() {
        flux.push((energies[i] - energies[i - 1]).max(0.0));
    }

    let mean = flux.iter().sum::<f64>() / flux.len() as f64;
    let var = flux.iter().map(|v| (v - mean).powi(2)).sum::<f64>() / flux.len() as f64;
    let thresh = mean + var.sqrt() * 1.45;
    let min_gap_hops = 18usize; // 180 ms refractory window

    let mut onsets = Vec::new();
    let mut last_idx = 0usize;
    for i in 1..flux.len().saturating_sub(1) {
        if flux[i] > thresh
            && flux[i] >= flux[i - 1]
            && flux[i] >= flux[i + 1]
            && (onsets.is_empty() || i - last_idx >= min_gap_hops)
        {
            let t = (i * hop) as f64 / sample_rate as f64;
            onsets.push((t * 1000.0).round() / 1000.0);
            last_idx = i;
        }
    }
    onsets
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn sine_wave_rms_and_crest_match_theory() {
        let sr = 8000u32;
        let mut bytes = Vec::with_capacity(sr as usize * 2);
        for i in 0..sr {
            let s = (2.0 * std::f64::consts::PI * 440.0 * i as f64 / sr as f64).sin() * 0.5;
            bytes.extend_from_slice(&((s * 32767.0) as i16).to_le_bytes());
        }
        let d = audio_dynamics_pcm16(&bytes, sr).unwrap();
        // 0.5 peak sine -> rms=0.3536 (-9.0 dBFS), crest=+3.0 dB
        assert!((d.rms_dbfs - (-9.0)).abs() < 0.2, "rms={}", d.rms_dbfs);
        assert!((d.crest_db - 3.0).abs() < 0.2, "crest={}", d.crest_db);
        assert_eq!(d.pause_ratio, 0.0);
    }

    #[test]
    fn onset_detector_finds_impulses() {
        let sr = 8000u32;
        let mut bytes = vec![0u8; sr as usize * 2 * 2]; // 2 seconds
        for hit_sec in [0.5f64, 1.2f64] {
            let start = (hit_sec * sr as f64) as usize;
            for k in 0..400 {
                let s = (-(k as f64) / 80.0).exp() * 0.9;
                let off = (start + k) * 2;
                let val = ((s * 32767.0) as i16).to_le_bytes();
                bytes[off] = val[0];
                bytes[off + 1] = val[1];
            }
        }
        let onsets = onset_candidates_pcm16(&bytes, sr);
        assert_eq!(onsets.len(), 2, "onsets={onsets:?}");
        assert!((onsets[0] - 0.5).abs() < 0.03);
        assert!((onsets[1] - 1.2).abs() < 0.03);
    }
}
