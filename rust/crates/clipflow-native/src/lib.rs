use std::path::Path;

use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::{PyBytes, PyDict};

use clipflow_core::{audio, fx, sfx, NATIVE_VERSION};

#[pyfunction]
fn version() -> &'static str {
    NATIVE_VERSION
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

#[pymodule]
fn clipflow_native(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(version, m)?)?;
    m.add_function(wrap_pyfunction!(apply_cube_lut_3d_bgr, m)?)?;
    m.add_function(wrap_pyfunction!(apply_fused_frame_fx_bgr, m)?)?;
    m.add_function(wrap_pyfunction!(frame_color_stats_bgr, m)?)?;
    m.add_function(wrap_pyfunction!(frame_absdiff_mean, m)?)?;
    m.add_function(wrap_pyfunction!(audio_dynamics_pcm16, m)?)?;
    m.add_function(wrap_pyfunction!(synth_sfx_pcm16, m)?)?;
    m.add_function(wrap_pyfunction!(write_sfx_wav, m)?)?;
    Ok(())
}
