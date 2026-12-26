"""Regression tests for Rust-wired QC metrics, story completeness verdicts, and Whisper loop stripping."""

from pathlib import Path
import shutil
import subprocess
from types import SimpleNamespace

import pytest

from clipflow.config import Settings
from clipflow.core.narrative import NarrativeEvidence
from clipflow.core.native import get_native
from clipflow.db.database import DatabaseManager
from clipflow.services.qc import ClipsQCService
from clipflow.services.transcription import _strip_repetition_hallucinations


def _segs(*lines: str):
    return [SimpleNamespace(text=line) for line in lines]


def test_narrative_skips_unresolved_fragment_and_flags_reaction_cutoff():
    ev = NarrativeEvidence(
        _segs(
            "He told them about it right after,",
            "Elon Musk bet $20 million on a single rocket launch in 2008.",
            "Everyone thought SpaceX was finished, yet that launch saved the whole company.",
            "No way!",
        ),
        model=None,
    )
    # 1. Single unresolved + trailing-comma fragment should be skipped.
    adj_bad, detail_bad = ev.assess(0, 0)
    assert "verdict=skip" in detail_bad
    assert adj_bad < 0.0

    # 2. Complete setup+payoff right before a genuine short reaction flags reaction_cutoff.
    _, detail_cut = ev.assess(1, 2)
    assert ev.suggest_end(1, 2) == 3
    assert "reaction_cutoff=True" in detail_cut
    assert "verdict=extend_for_reaction" in detail_cut

    # 3. Including the reaction resolves cleanly to keep.
    _, detail_ok = ev.assess(1, 3)
    assert "reaction_cutoff=False" in detail_ok


def test_strip_repetition_hallucinations_excises_hindi_and_english_loops():
    # Valid English/Hinglish prefix before a 5x token loop is preserved.
    words = [
        {"word": "We", "start": 0.0, "end": 0.2},
        {"word": "built", "start": 0.2, "end": 0.5},
        {"word": "this", "start": 0.5, "end": 0.8},
        {"word": "for", "start": 0.8, "end": 1.0},
        {"word": "creators", "start": 1.0, "end": 1.4},
        {"word": "लिए", "start": 1.5, "end": 1.7},
        {"word": "लिए", "start": 1.7, "end": 1.9},
        {"word": "लिए", "start": 1.9, "end": 2.1},
        {"word": "लिए", "start": 2.1, "end": 2.3},
    ]
    cleaned, clean_words = _strip_repetition_hallucinations(" ".join(w["word"] for w in words), words)
    assert cleaned.startswith("We built this for creators")
    assert cleaned.count("लिए") <= 1
    assert len(clean_words) <= 6

    # Pure Devanagari character-run collapse is dropped completely.
    bad_text, bad_words = _strip_repetition_hallucinations(
        "गँँँँँँँँँ", [{"word": "गँँँँँँँँँ", "start": 0.0, "end": 1.0}]
    )
    assert bad_text == ""
    assert bad_words == []


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="Requires local FFmpeg")
def test_qc_sequence_populates_rust_click_and_timeline_metrics(tmp_path: Path):
    native = get_native()
    if native is None:
        pytest.skip("Rust clipflow_native library not built")
    mp4 = tmp_path / "cut_sample.mp4"
    subprocess.run(
        [
            "ffmpeg", "-nostdin", "-v", "error",
            "-f", "lavfi", "-i", "testsrc2=size=360x640:rate=25:duration=2.0",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=2.0",
            "-c:v", "mpeg4", "-c:a", "aac", "-shortest", str(mp4),
        ],
        check=True,
    )
    settings = Settings(data_dir=tmp_path / "data")
    db = DatabaseManager(settings.db_path)
    qc = ClipsQCService(db, settings)
    rep = qc.inspect_rendered_sequence(mp4, cut_times=[1.0])
    assert "rust_timeline_qc" in rep["metrics"]
    assert rep["metrics"]["rust_timeline_qc"]["shot_count"] == 2
    assert "rust_cut_clicks" in rep["metrics"]
    assert len(rep["metrics"]["rust_cut_clicks"]) == 1
