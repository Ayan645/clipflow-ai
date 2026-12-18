use std::path::Path;

use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::{PyBytes, PyDict, PyList};

use clipflow_core::{audio, compositor, dsp, fx, sfx, timeline_qc, tracking, NATIVE_VERSION};

#[pyfunction]
fn version() -> &'static str {
    NATIVE_VERSION
}

#[pyfunction]
fn supported_sfx() -> Vec<&'static str> {
    sfx::SUPPORTED_SFX.to_vec()
}

#[pyfunction]
#[allow(clippy::too_many_arguments)]
fn apply_cube_lut_3d_bgr<'py>(
    py: Python<'py>,
    frame_bytes: &[u8],
    width: usize,
    height: usize,
    table_bytes: &[u8],
    lut_size: usize,
    domain_min: [f32; 3],
    domain_max: [f32; 3],
    strength: f32,
) -> PyResult<Bound<'py, PyBytes>> {
    if table_bytes.len() % 4 != 0 {
        return Err(PyValueError::new_err("table_bytes must be float32 aligned"));
    }
    let table: Vec<f32> = table_bytes
        .chunks_exact(4)
        .map(|c| f32::from_le_bytes([c[0], c[1], c[2], c[3]]))
        .collect();
    let out = py
        .allow_threads(|| {
            fx::apply_cube_lut_3d_bgr(
                frame_bytes,
                width,
                height,
                &table,
                lut_size,
                domain_min,
                domain_max,
                strength,
            )
        })
        .map_err(PyValueError::new_err)?;
    Ok(PyBytes::new(py, &out))
}

#[pyfunction]
#[pyo3(signature = (frame_bytes, width, height, table_bytes, lut_size, domain_min, domain_max, strength, vignette_intensity, grain_sigma, grain_seed))]
#[allow(clippy::too_many_arguments)]
fn apply_fused_frame_fx_bgr<'py>(
    py: Python<'py>,
    frame_bytes: &[u8],
    width: usize,
    height: usize,
    table_bytes: Option<&[u8]>,
    lut_size: usize,
    domain_min: [f32; 3],
    domain_max: [f32; 3],
    strength: f32,
    vignette_intensity: f32,
    grain_sigma: f32,
    grain_seed: u64,
) -> PyResult<Bound<'py, PyBytes>> {
    let table_vec: Option<Vec<f32>> = match table_bytes {
        Some(tb) => {
            if tb.len() % 4 != 0 {
                return Err(PyValueError::new_err("table_bytes must be float32 aligned"));
            }
            Some(
                tb.chunks_exact(4)
                    .map(|c| f32::from_le_bytes([c[0], c[1], c[2], c[3]]))
                    .collect(),
            )
        }
        None => None,
    };
    let out = py
        .allow_threads(|| {
            let lut_arg = table_vec
                .as_deref()
                .map(|t| (t, lut_size, domain_min, domain_max, strength));
            fx::apply_fused_frame_fx_bgr(
                frame_bytes,
                width,
                height,
                lut_arg,
                vignette_intensity,
                grain_sigma,
                grain_seed,
            )
        })
        .map_err(PyValueError::new_err)?;
    Ok(PyBytes::new(py, &out))
}

#[pyfunction]
#[pyo3(signature = (
    frame_bytes, width, height, duration_sec, frame_idx, t_out,
    gate_weave_intensity=0.0, motion_blur_intensity=0.0, is_transition_burst=false,
    chromatic_aberration_intensity=0.0, halation_intensity=0.0, bloom_intensity=0.0,
    light_leak_intensity=0.0, film_burn_env=0.0, film_burn_phase=0.5,
    exposure_ramp_intensity=0.0, fade_transition_sec=0.0,
    vignette_intensity=0.0, film_grain_intensity=0.0
))]
#[allow(clippy::too_many_arguments)]
fn apply_optical_stack_bgr<'py>(
    py: Python<'py>,
    frame_bytes: &[u8],
    width: usize,
    height: usize,
    duration_sec: f32,
    frame_idx: u64,
    t_out: f32,
    gate_weave_intensity: f32,
    motion_blur_intensity: f32,
    is_transition_burst: bool,
    chromatic_aberration_intensity: f32,
    halation_intensity: f32,
    bloom_intensity: f32,
    light_leak_intensity: f32,
    film_burn_env: f32,
    film_burn_phase: f32,
    exposure_ramp_intensity: f32,
    fade_transition_sec: f32,
    vignette_intensity: f32,
    film_grain_intensity: f32,
) -> PyResult<Bound<'py, PyBytes>> {
    let cfg = compositor::OpticalStackConfig {
        width,
        height,
        duration_sec,
        frame_idx,
        t_out,
        gate_weave_intensity,
        motion_blur_intensity,
        is_transition_burst,
        chromatic_aberration_intensity,
        halation_intensity,
        bloom_intensity,
        light_leak_intensity,
        film_burn_env,
        film_burn_phase,
        exposure_ramp_intensity,
        fade_transition_sec,
        vignette_intensity,
        film_grain_intensity,
    };
    let out = py
        .allow_threads(|| compositor::apply_optical_stack_bgr(frame_bytes, &cfg))
        .map_err(PyValueError::new_err)?;
    Ok(PyBytes::new(py, &out))
}

#[pyfunction]
#[pyo3(signature = (bg_bgr, fg_rgba, width, height, opacity=1.0, light_wrap=0.0))]
fn composite_rgba_over_bgr<'py>(
    py: Python<'py>,
    bg_bgr: &[u8],
    fg_rgba: &[u8],
    width: usize,
    height: usize,
    opacity: f32,
    light_wrap: f32,
) -> PyResult<Bound<'py, PyBytes>> {
    let out = py
        .allow_threads(|| compositor::composite_rgba_over_bgr(bg_bgr, fg_rgba, width, height, opacity, light_wrap))
        .map_err(PyValueError::new_err)?;
    Ok(PyBytes::new(py, &out))
}

#[pyfunction]
#[pyo3(signature = (width, height, radius, feather=1.5))]
fn rounded_rect_mask<'py>(
    py: Python<'py>,
    width: usize,
    height: usize,
    radius: f32,
    feather: f32,
) -> PyResult<Bound<'py, PyBytes>> {
    let out = py.allow_threads(|| compositor::rounded_rect_mask(width, height, radius, feather));
    Ok(PyBytes::new(py, &out))
}

#[pyfunction]
fn frame_color_stats_bgr<'py>(
    py: Python<'py>,
    frame_bytes: &[u8],
    width: usize,
    height: usize,
) -> PyResult<Bound<'py, PyDict>> {
    let st = py
        .allow_threads(|| fx::frame_color_stats_bgr(frame_bytes, width, height))
        .map_err(PyValueError::new_err)?;
    let d = PyDict::new(py);
    d.set_item("mean_luma_255", st.mean_luma_255)?;
    d.set_item("mean_saturation_255", st.mean_saturation_255)?;
    d.set_item("mean_warmth_r_minus_b", st.mean_warmth_r_minus_b)?;
    d.set_item("mean_tonal_contrast", st.mean_tonal_contrast)?;
    Ok(d)
}

#[pyfunction]
fn frame_absdiff_mean(py: Python<'_>, a: &[u8], b: &[u8]) -> PyResult<f64> {
    py.allow_threads(|| fx::frame_absdiff_mean(a, b))
        .map_err(PyValueError::new_err)
}

#[pyfunction]
fn audio_dynamics_pcm16<'py>(
    py: Python<'py>,
    pcm_bytes: &[u8],
    sample_rate: u32,
) -> PyResult<Option<Bound<'py, PyDict>>> {
    let res = py.allow_threads(|| audio::audio_dynamics_pcm16(pcm_bytes, sample_rate));
    match res {
        None => Ok(None),
        Some(dyn_) => {
            let d = PyDict::new(py);
            d.set_item("rms_dbfs", dyn_.rms_dbfs)?;
            d.set_item("crest_db", dyn_.crest_db)?;
            d.set_item("pause_ratio", dyn_.pause_ratio)?;
            d.set_item(
                "block_dbfs_p10_p50_p90",
                dyn_.block_dbfs_p10_p50_p90.map(|a| a.to_vec()),
            )?;
            Ok(Some(d))
        }
    }
}

#[pyfunction]
fn analyze_loudness_pcm16<'py>(
    py: Python<'py>,
    pcm_bytes: &[u8],
    channels: usize,
    sample_rate: u32,
) -> PyResult<Option<Bound<'py, PyDict>>> {
    let res = py.allow_threads(|| dsp::analyze_loudness_pcm16(pcm_bytes, channels, sample_rate));
    match res {
        None => Ok(None),
        Some(rep) => {
            let d = PyDict::new(py);
            d.set_item("integrated_lufs", rep.integrated_lufs)?;
            d.set_item("true_peak_dbtp", rep.true_peak_dbtp)?;
            d.set_item("dynamic_range_db", rep.dynamic_range_db)?;
            d.set_item("clipped_samples", rep.clipped_samples)?;
            d.set_item("sample_rate", rep.sample_rate)?;
            Ok(Some(d))
        }
    }
}

#[pyfunction]
fn detect_cut_clicks_pcm16<'py>(
    py: Python<'py>,
    pcm_bytes: &[u8],
    sample_rate: u32,
    cut_times_sec: Vec<f64>,
) -> PyResult<Bound<'py, PyList>> {
    let items = py.allow_threads(|| dsp::detect_cut_clicks_pcm16(pcm_bytes, sample_rate, &cut_times_sec));
    let list = PyList::empty(py);
    for it in items {
        let d = PyDict::new(py);
        d.set_item("cut_sec", it.cut_sec)?;
        d.set_item("max_step_delta", it.max_step_delta)?;
        d.set_item("local_crest_ratio", it.local_crest_ratio)?;
        d.set_item("risk", it.risk)?;
        list.append(d)?;
    }
    Ok(list)
}

#[pyfunction]
fn synth_sfx_pcm16<'py>(py: Python<'py>, name: &str) -> PyResult<Bound<'py, PyBytes>> {
    let pcm = py
        .allow_threads(|| sfx::synth_sfx_pcm16(name))
        .map_err(PyValueError::new_err)?;
    let mut bytes = Vec::with_capacity(pcm.len() * 2);
    for s in pcm {
        bytes.extend_from_slice(&s.to_le_bytes());
    }
    Ok(PyBytes::new(py, &bytes))
}

#[pyfunction]
fn write_sfx_wav(py: Python<'_>, name: &str, path: &str) -> PyResult<()> {
    py.allow_threads(|| sfx::write_sfx_wav(name, Path::new(path)))
        .map_err(|e| PyValueError::new_err(e.to_string()))
}

#[pyfunction]
fn ease(kind: &str, t: f64) -> f64 {
    tracking::ease(kind, t)
}

#[pyfunction]
fn cubic_bezier(x1: f64, y1: f64, x2: f64, y2: f64, x: f64) -> f64 {
    tracking::cubic_bezier(x1, y1, x2, y2, x)
}

#[pyfunction]
#[pyo3(signature = (keyframes, fps, duration_sec, stiffness=10.0, dead_zone=0.015, speaker_snap_dist=0.25))]
fn solve_crop_trajectory(
    keyframes: Vec<(f64, f64, f64, i32)>,
    fps: f64,
    duration_sec: f64,
    stiffness: f64,
    dead_zone: f64,
    speaker_snap_dist: f64,
) -> Vec<(f64, f64, f64, String)> {
    let kfs: Vec<tracking::CropKeyframe> = keyframes
        .into_iter()
        .map(|(t_sec, target_x, target_y, speaker_id)| tracking::CropKeyframe {
            t_sec,
            target_x,
            target_y,
            speaker_id,
        })
        .collect();
    tracking::solve_crop_trajectory(&kfs, fps, duration_sec, stiffness, dead_zone, speaker_snap_dist)
}

#[pyfunction]
#[pyo3(signature = (tiles_bgr, labels, tile_w, tile_h, cols, pad=4))]
fn build_contact_sheet_png<'py>(
    py: Python<'py>,
    tiles_bgr: Vec<Vec<u8>>,
    labels: Vec<String>,
    tile_w: usize,
    tile_h: usize,
    cols: usize,
    pad: usize,
) -> PyResult<Bound<'py, PyBytes>> {
    let tile_refs: Vec<&[u8]> = tiles_bgr.iter().map(|v| v.as_slice()).collect();
    let label_refs: Vec<&str> = labels.iter().map(|s| s.as_str()).collect();
    let png = py
        .allow_threads(|| tracking::build_contact_sheet_png(&tile_refs, &label_refs, tile_w, tile_h, cols, pad))
        .map_err(PyValueError::new_err)?;
    Ok(PyBytes::new(py, &png))
}

#[pyfunction]
fn validate_caption_safe_zone<'py>(
    py: Python<'py>,
    platform: &str,
    caption: [f64; 4],
    faces: Vec<[f64; 4]>,
    exclusions: Vec<[f64; 4]>,
) -> PyResult<Bound<'py, PyDict>> {
    let to_box = |b: [f64; 4]| timeline_qc::NormBox { x1: b[0], y1: b[1], x2: b[2], y2: b[3] };
    let face_b: Vec<_> = faces.into_iter().map(to_box).collect();
    let ex_b: Vec<_> = exclusions.into_iter().map(to_box).collect();
    let rep = timeline_qc::validate_caption_safe_zone(platform, to_box(caption), &face_b, &ex_b);
    let d = PyDict::new(py);
    d.set_item("platform", rep.platform)?;
    d.set_item("passed", rep.passed)?;
    let issues = PyList::empty(py);
    for it in rep.issues {
        let id = PyDict::new(py);
        id.set_item("severity", it.severity)?;
        id.set_item("code", it.code)?;
        id.set_item("message", it.message)?;
        id.set_item("overlap_ratio", it.overlap_ratio)?;
        issues.append(id)?;
    }
    d.set_item("issues", issues)?;
    Ok(d)
}

#[pyfunction]
#[pyo3(signature = (shot_boundaries_sec, shot_mean_lumas, is_trailer_or_montage=false))]
fn evaluate_timeline_structure<'py>(
    py: Python<'py>,
    shot_boundaries_sec: Vec<f64>,
    shot_mean_lumas: Vec<f64>,
    is_trailer_or_montage: bool,
) -> PyResult<Bound<'py, PyDict>> {
    let rep = timeline_qc::evaluate_timeline_structure(&shot_boundaries_sec, &shot_mean_lumas, is_trailer_or_montage);
    let d = PyDict::new(py);
    d.set_item("shot_count", rep.shot_count)?;
    d.set_item("total_duration_sec", rep.total_duration_sec)?;
    d.set_item("avg_shot_sec", rep.avg_shot_sec)?;
    d.set_item("ready_for_review", rep.ready_for_review)?;
    let issues = PyList::empty(py);
    for it in rep.issues {
        let id = PyDict::new(py);
        id.set_item("t_sec", it.t_sec)?;
        id.set_item("code", it.code)?;
        id.set_item("severity", it.severity)?;
        id.set_item("detail", it.detail)?;
        issues.append(id)?;
    }
    d.set_item("issues", issues)?;
    Ok(d)
}

#[pymodule]
fn clipflow_native(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(version, m)?)?;
    m.add_function(wrap_pyfunction!(supported_sfx, m)?)?;
    m.add_function(wrap_pyfunction!(apply_cube_lut_3d_bgr, m)?)?;
    m.add_function(wrap_pyfunction!(apply_fused_frame_fx_bgr, m)?)?;
    m.add_function(wrap_pyfunction!(apply_optical_stack_bgr, m)?)?;
    m.add_function(wrap_pyfunction!(composite_rgba_over_bgr, m)?)?;
    m.add_function(wrap_pyfunction!(rounded_rect_mask, m)?)?;
    m.add_function(wrap_pyfunction!(frame_color_stats_bgr, m)?)?;
    m.add_function(wrap_pyfunction!(frame_absdiff_mean, m)?)?;
    m.add_function(wrap_pyfunction!(audio_dynamics_pcm16, m)?)?;
    m.add_function(wrap_pyfunction!(analyze_loudness_pcm16, m)?)?;
    m.add_function(wrap_pyfunction!(detect_cut_clicks_pcm16, m)?)?;
    m.add_function(wrap_pyfunction!(synth_sfx_pcm16, m)?)?;
    m.add_function(wrap_pyfunction!(write_sfx_wav, m)?)?;
    m.add_function(wrap_pyfunction!(ease, m)?)?;
    m.add_function(wrap_pyfunction!(cubic_bezier, m)?)?;
    m.add_function(wrap_pyfunction!(solve_crop_trajectory, m)?)?;
    m.add_function(wrap_pyfunction!(build_contact_sheet_png, m)?)?;
    m.add_function(wrap_pyfunction!(validate_caption_safe_zone, m)?)?;
    m.add_function(wrap_pyfunction!(evaluate_timeline_structure, m)?)?;
    Ok(())
}
