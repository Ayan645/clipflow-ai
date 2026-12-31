from __future__ import annotations

import ast
import json
from pathlib import Path
import shutil
import subprocess

import cv2
import numpy as np
from PIL import Image
from pydantic import ValidationError
import pytest

from clipflow.core.dialogue_direction import plan_editorial_events
from clipflow.core.graphics_timeline import (
    EditorialEvent,
    GraphicsTimeline,
    MotionKeyframe,
    MotionTrack,
)
from clipflow.core.motion_layers import (
    apply_mask_wipe,
    render_analytical_ledger,
    render_editorial_stage_header,
    render_numeric_counter_strip,
)
from clipflow.core.podcast_canvas import (
    apply_behind_subject_title,
    caption_lanes,
    compose_podcast,
    shade_behind_glyphs,
)
from clipflow.core.podcast_director import PodcastShot
from clipflow.core.sound_design import SoundDesignConfig, plan_sfx_events
from clipflow.core.typography import (
    group_semantic_phrases,
    render_editorial_subtitle_strip,
    repair_word_timings,
)
from clipflow.core.vox_graphics import (
    plan_analytical_pillars,
    plan_numeric_anchors,
    plan_offer_terms,
)
from clipflow.db.models import Campaign, MomentCandidate, TranscriptSegment
from clipflow.services.director import EditingDirector
from clipflow.services.editor import KeepSegment

REPO_ROOT = Path(__file__).resolve().parents[2]


def _make_synthetic_video(path: Path, width: int = 640, height: int = 360, n_frames: int = 24) -> None:
    writer = cv2.VideoWriter(
        str(path),
        cv2.VideoWriter_fourcc(*"mp4v"),
        24.0,
        (width, height),
    )
    assert writer.isOpened(), f"Failed to open VideoWriter for {path}"
    try:
        frame = np.full((height, width, 3), 24, dtype=np.uint8)
        # Left and right bright subject patches
        frame[60:240, 100:220] = (90, 110, 130)
        frame[60:240, 420:540] = (120, 100, 80)
        for _ in range(n_frames):
            writer.write(frame)
    finally:
        writer.release()


def test_repair_word_timings_monotonic_cluster_and_group_compat():
    # 4 clustered 0ms tokens at identical timestamp plus an overlapping short token
    raw_words = [
        {"word": "Opening", "start": 0.10, "end": 0.45},
        {"word": "to", "start": 0.50, "end": 0.50},
        {"word": "the", "start": 0.50, "end": 0.50},
        {"word": "next", "start": 0.50, "end": 0.50},
        {"word": "level", "start": 0.50, "end": 0.50},
        {"word": "now.", "start": 1.25, "end": 1.65},
    ]
    repaired = repair_word_timings(raw_words, min_duration_sec=0.12, max_end_sec=2.0)
    assert len(repaired) == len(raw_words)
    for idx, w in enumerate(repaired):
        assert w["end"] > w["start"]
        if idx > 0:
            assert w["start"] >= repaired[idx - 1]["end"]
    # Clustered tokens should all receive meaningful positive duration and never exceed max_end_sec
    assert repaired[-1]["end"] <= 2.0

    # GraphicsTimeline must accept repaired words with zero ValidationError
    tl = GraphicsTimeline(
        source_ranges=[(10.0, 12.0)],
        plate_duration_sec=2.0,
        captions_override=[
            {"word": w["word"], "start": w["start"], "end": w["end"]} for w in repaired
        ],
    )
    assert len(tl.captions_override) == len(raw_words)

    # Backward compatibility: group_semantic_phrases preserves positive intervals (0.06, 0.09)
    fast_words = [
        {"word": "I", "start": 0.01, "end": 0.12},
        {"word": "do", "start": 0.06, "end": 0.09},
        {"word": "agree.", "start": 0.34, "end": 0.62},
    ]
    cues = group_semantic_phrases(fast_words, style="studio_podcast")
    assert [(c["start"], c["end"]) for c in cues] == [(0.01, 0.06), (0.06, 0.09), (0.34, 0.62)]

    # group_semantic_phrases automatically repairs 0ms tokens in single-word mode
    zero_cues = group_semantic_phrases(raw_words, style="modern_podcast", caption_mode="single_word")
    assert len(zero_cues) == len(raw_words)
    assert all(c["end"] > c["start"] for c in zero_cues)


@pytest.mark.parametrize(
    "prop, valid_vals, invalid_vals",
    [
        ("opacity", [0.0, 1.0], [-0.05, 1.05]),
        ("reveal", [0.0, 0.5, 1.0], [-0.1, 1.2]),
        ("wipe", [0.0, 1.0], [-0.01, 1.5]),
        ("x", [-0.5, 0.5, 1.5], [-0.6, 1.6]),
        ("y", [0.0, 1.2], [-0.8, 1.8]),
        ("scale", [0.5, 1.45, 2.5], [0.4, 2.6]),
        ("blur_px", [0.0, 6.5, 32.0], [-1.0, 35.0]),
    ],
)
def test_motion_track_property_scoped_bounds(prop: str, valid_vals: list[float], invalid_vals: list[float]):
    keys = [
        MotionKeyframe(time=float(i), value=v, easing="in_out_cubic")
        for i, v in enumerate(valid_vals)
    ]
    track = MotionTrack(property=prop, keys=keys)
    assert track.at(-1.0) == pytest.approx(valid_vals[0])
    assert track.at(99.0) == pytest.approx(valid_vals[-1])

    for bad_v in invalid_vals:
        with pytest.raises(ValidationError):
            MotionTrack(property=prop, keys=[MotionKeyframe(time=0.0, value=bad_v)])

    with pytest.raises(ValidationError):
        MotionTrack(
            property=prop,
            keys=[
                MotionKeyframe(time=1.0, value=valid_vals[0]),
                MotionKeyframe(time=1.0, value=valid_vals[-1]),
            ],
        )


def test_motion_layers_motion_offset_seekability():
    # Create events on a 10s timeline, then trim with Keep 2 to 8 seconds (shifts start by -2, adds motion_offset)
    header_ev = EditorialEvent(
        kind="title",
        start=1.0,
        end=6.0,
        decision="MARKET SHIFT",
        reason="Context header",
        motion=[
            MotionTrack(
                property="reveal",
                keys=[MotionKeyframe(time=0.0, value=0.2), MotionKeyframe(time=2.0, value=1.0, easing="out_cubic")],
            ),
            MotionTrack(
                property="opacity",
                keys=[MotionKeyframe(time=0.0, value=1.0), MotionKeyframe(time=5.0, value=1.0)],
            ),
        ],
        payload={"eyebrow": "CONTEXT", "headline": "MARKET SHIFT", "sublabel": "2025", "term_offset_sec": 0.4},
    )
    ledger_ev = EditorialEvent(
        kind="ledger",
        start=1.0,
        end=6.0,
        decision="Design · Scale",
        reason="Parallel clauses",
        motion=[
            MotionTrack(
                property="opacity",
                keys=[MotionKeyframe(time=0.0, value=1.0), MotionKeyframe(time=5.0, value=1.0)],
            )
        ],
        payload={
            "nodes": [
                {"label": "Design", "offset": 0.2},
                {"label": "Scale", "offset": 1.4},
            ]
        },
    )
    counter_ev = EditorialEvent(
        kind="diagram",
        start=1.0,
        end=6.0,
        decision="$150M",
        reason="Numeric counter",
        motion=[
            MotionTrack(
                property="reveal",
                keys=[MotionKeyframe(time=0.0, value=0.1), MotionKeyframe(time=2.0, value=1.0, easing="out_cubic")],
            ),
            MotionTrack(
                property="opacity",
                keys=[MotionKeyframe(time=0.0, value=1.0), MotionKeyframe(time=5.0, value=1.0)],
            ),
        ],
        payload={
            "variant": "counter",
            "eyebrow": "KEY FIGURE",
            "headline": "$150M",
            "numeric_value": 150.0,
            "prefix": "$",
            "suffix": "M",
        },
    )
    wipe_ev = EditorialEvent(
        kind="transition",
        start=1.5,
        end=3.5,
        decision="mask_wipe",
        reason="Act transition",
        motion=[
            MotionTrack(
                property="wipe",
                keys=[MotionKeyframe(time=0.0, value=0.0), MotionKeyframe(time=2.0, value=1.0, easing="out_cubic")],
            )
        ],
        payload={"wipe_direction": "vertical"},
    )

    tl = GraphicsTimeline(
        source_ranges=[(0.0, 10.0)],
        plate_duration_sec=10.0,
        captions_override=[{"word": "ok", "start": 0.5, "end": 1.0}],
        editorial_events=[header_ev, ledger_ev, counter_ev, wipe_ev],
    )
    trimmed = tl.edit("Keep 2 to 8 seconds")
    t_orig = 2.6
    t_trim = t_orig - 2.0

    # Verify each motion_layers compositor yields identical pixels at t_orig vs t_trim after trim
    orig_evs = {ev.kind: ev for ev in tl.editorial_events}
    trim_evs = {ev.kind: ev for ev in trimmed.editorial_events}
    assert trim_evs["title"].motion_offset == pytest.approx(1.0)
    assert trim_evs["transition"].motion_offset == pytest.approx(0.5)

    h1 = render_editorial_stage_header(orig_evs["title"], t_orig, 540, 960)
    h2 = render_editorial_stage_header(trim_evs["title"], t_trim, 540, 960)
    assert h1 is not None and h2 is not None
    assert np.array_equal(np.array(h1), np.array(h2))

    l1 = render_analytical_ledger(orig_evs["ledger"], t_orig, 540, 960)
    l2 = render_analytical_ledger(trim_evs["ledger"], t_trim, 540, 960)
    assert l1 is not None and l2 is not None
    assert np.array_equal(np.array(l1), np.array(l2))

    c1 = render_numeric_counter_strip(orig_evs["diagram"], t_orig, 540, 960, variant="counter")
    c2 = render_numeric_counter_strip(trim_evs["diagram"], t_trim, 540, 960, variant="counter")
    assert c1 is not None and c2 is not None
    assert np.array_equal(np.array(c1), np.array(c2))

    prev_f = np.full((320, 180, 3), 20, dtype=np.uint8)
    next_f = np.full((320, 180, 3), 220, dtype=np.uint8)
    w1 = apply_mask_wipe(prev_f, next_f, orig_evs["transition"], t_out=t_orig)
    w2 = apply_mask_wipe(prev_f, next_f, trim_evs["transition"], t_out=t_trim)
    assert np.array_equal(w1, w2)


def test_wide_framing_modes_and_caption_lanes_gating(tmp_path: Path):
    vid = tmp_path / "two_face.mp4"
    _make_synthetic_video(vid, width=640, height=360, n_frames=24)

    frame = np.zeros((360, 640, 3), dtype=np.uint8)
    frame[:, :320] = (180, 60, 40)   # left subject blue-ish
    frame[:, 320:] = (40, 160, 190)  # right subject amber-ish
    frame[306:, :] = (12, 12, 12)    # lower banner strip (top_pct=0.85)

    # 1. dual_stack vs 1-face demotion guard
    shot_wide = PodcastShot(0.0, 1.0, "wide_twoshot", 0.5, 1.0, 1.0, 1.0, "wide")
    plan_two = {
        "banner": {"detected": False, "banner_top_pct": 1.0},
        "speaker_samples": [(0.5, True, [(0.22, 0.42, 0.25, 0.05), (0.78, 0.42, 0.25, 0.04)])],
        "face_centers": [(0.22, 0.42, 0.25), (0.78, 0.42, 0.25)],
        "shots": [shot_wide],
    }
    dual_canvas = compose_podcast(frame, plan_two, shot_wide, 360, 640, t_out=0.5, wide_framing_mode="dual_stack")
    assert dual_canvas[160, 180, 0] > 120  # top panel from left speaker
    assert dual_canvas[480, 180, 2] > 120  # bottom panel from right speaker

    # 1-face demotion guard: wide_twoshot with only 1 live face must NOT split 50/50
    plan_one = {
        "banner": {"detected": False, "banner_top_pct": 1.0},
        "speaker_samples": [(0.5, True, [(0.22, 0.42, 0.25, 0.05)])],
        "shots": [shot_wide],
    }
    demoted_canvas = compose_podcast(frame, plan_one, shot_wide, 360, 640, t_out=0.5, wide_framing_mode="dual_stack")
    # Single full panel from left half => bottom half also has left-speaker color, not dark divider
    assert demoted_canvas[320, 180, 0] > 120
    assert demoted_canvas[480, 180, 0] > 120

    # 2. editorial_stage: charcoal margins + dual-face span protection + protected_bottom awareness
    plan_banner = {
        **plan_two,
        "banner": {"detected": True, "banner_top_pct": 0.85},
    }
    stage_canvas = compose_podcast(frame, plan_banner, shot_wide, 360, 640, t_out=0.5, wide_framing_mode="editorial_stage")
    # Top 19% margin is charcoal (#111214 = BGR 20, 18, 17)
    assert np.all(stage_canvas[25, 180] == (20, 18, 17))
    # Both left and right colors remain visible inside centered stage viewport
    stage_mid = stage_canvas[260]
    assert np.any(stage_mid[:, 0] > 140) and np.any(stage_mid[:, 2] > 140)
    # Protected bottom banner area preserved
    assert np.mean(stage_canvas[560:630]) < 25

    # 3. kinetic_rack: pan + directional horizontal blur via MotionTrack
    sharp_frame = np.zeros((360, 640, 3), dtype=np.uint8)
    sharp_frame[:, 300:304] = (255, 255, 255)
    cam_ev = EditorialEvent(
        kind="camera",
        start=0.0,
        end=1.0,
        decision="kinetic_rack:wide_twoshot",
        reason="Pan test",
        motion=[
            MotionTrack(property="x", keys=[MotionKeyframe(time=0.0, value=0.47), MotionKeyframe(time=1.0, value=0.47)]),
            MotionTrack(property="scale", keys=[MotionKeyframe(time=0.0, value=1.0)]),
            MotionTrack(property="blur_px", keys=[MotionKeyframe(time=0.0, value=0.0), MotionKeyframe(time=0.5, value=12.0)]),
        ],
    )
    plan_rack = {
        "banner": {"detected": False, "banner_top_pct": 1.0},
        "speaker_samples": [(0.5, True, [(0.22, 0.42, 0.25, 0.05), (0.78, 0.42, 0.25, 0.04)])],
        "shots": [shot_wide],
        "camera_events": [cam_ev],
    }
    rack_sharp = compose_podcast(sharp_frame, plan_rack, shot_wide, 360, 640, t_out=0.0, wide_framing_mode="kinetic_rack")
    rack_blurred = compose_podcast(sharp_frame, plan_rack, shot_wide, 360, 640, t_out=0.5, wide_framing_mode="kinetic_rack")
    assert rack_sharp.max() > 240
    assert rack_blurred.max() < rack_sharp.max() - 30  # horizontal blur spreads peak energy

    # 4. caption_lanes gating across dual_stack, editorial_stage, kinetic_rack, and portrait closeups
    segs = [KeepSegment(0.0, 1.0, 0.0, 1.0)]
    shot_left = PodcastShot(0.0, 1.0, "left_closeup", 0.22, 1.0, 1.0, 1.0, "left")

    lanes_dual = caption_lanes(vid, plan_two, segs, wide_framing_mode="dual_stack")
    assert lanes_dual[shot_wide] in {0.46, 0.48, 0.50}

    lanes_stage = caption_lanes(vid, plan_two, segs, wide_framing_mode="editorial_stage")
    assert lanes_stage[shot_wide] == pytest.approx(0.740)

    lanes_rack = caption_lanes(vid, plan_rack, segs, wide_framing_mode="kinetic_rack")
    assert 0.68 <= lanes_rack[shot_wide] <= 0.748

    plan_closeup = {
        "banner": {"detected": False, "banner_top_pct": 1.0},
        "speaker_samples": [(0.5, True, [(0.22, 0.42, 0.28, 0.05)])],
        "face_centers": [(0.22, 0.42, 0.28)],
        "shots": [shot_left],
    }
    lanes_close = caption_lanes(vid, plan_closeup, segs, wide_framing_mode="dual_stack")
    assert 0.68 <= lanes_close[shot_left] <= 0.748


def test_shade_behind_glyphs_bounded_contrast_and_behind_subject_occlusion_guard():
    # Pure white canvas -> darkening must stay <= 40% (remaining luminance >= 60% of 255 = 153)
    canvas = np.full((640, 360, 3), 255, dtype=np.uint8)
    inverse = np.full((80, 180, 3), 255, dtype=np.uint8)
    inverse[20:60, 40:140] = 0  # glyph ink region
    overlay = (90, 420, np.zeros((80, 180, 3), np.uint8), inverse)
    shade_behind_glyphs(canvas, overlay, 0)
    min_val = int(canvas.min())
    assert min_val >= int(255 * 0.59)  # <= 40% darkening
    assert min_val < 220  # still provides contrast scrim over white patch

    # apply_behind_subject_title occlusion guard: face_w_ratio > 0.40 skips cleanly
    base = np.full((320, 180, 3), 80, dtype=np.uint8)
    title_rgba = np.zeros((320, 180, 4), dtype=np.uint8)
    title_rgba[40:120, 30:150] = (255, 255, 255, 255)  # text_w = 120px
    # face_w_ratio = (0.38 * 0.78 * 180) / 120 = 0.4446 > 0.40 -> must skip unchanged
    out_skipped = apply_behind_subject_title(base.copy(), title_rgba, face_box=(0.5, 0.4, 0.38))
    assert np.array_equal(out_skipped, base)


def test_generalized_offer_and_analytical_extractors_and_zero_hardcoded_literals():
    # Generalized "offer of 350 million pounds" + alternative "offered for 120 million dollars"
    words_of = [
        {"word": text, "start": i * 0.4, "end": i * 0.4 + 0.25}
        for i, text in enumerate(
            "They turned down an offer of 350 million pounds for two years yesterday.".split()
        )
    ]
    offer = plan_offer_terms(words_of, duration=10.0)
    assert offer is not None
    assert offer.headline == "£350m"
    assert offer.sublabel == "2 years"
    assert offer.start_sec == pytest.approx(6 * 0.4)  # starts on "350"
    assert offer.sharing_sec == pytest.approx(10 * 0.4)  # reveals on "two"

    anchors = plan_numeric_anchors(words_of, duration=10.0)
    assert any(ev.kind == "diagram" and "350M" in ev.payload.get("headline", "") for ev in anchors)

    words_for = [
        {"word": text, "start": i * 0.4, "end": i * 0.4 + 0.25}
        for i, text in enumerate(
            "The studio offered for 120 million dollars across three seasons.".split()
        )
    ]
    offer2 = plan_offer_terms(words_for, duration=10.0)
    assert offer2 is not None and offer2.headline == "$120m" and offer2.sublabel == "3 seasons"

    # Generic parallel clause analytical pillars (completely unrelated to sports)
    parallel_words = [
        {"word": text, "start": i * 0.35, "end": i * 0.35 + 0.28}
        for i, text in enumerate(
            "I want to build resilient compilers, I want to ship open tools, and keep latency predictable.".split()
        )
    ]
    pillars_a = plan_analytical_pillars(parallel_words, duration=12.0)
    assert len(pillars_a) == 1
    assert pillars_a[0].kind == "ledger"
    assert len(pillars_a[0].payload.get("nodes", [])) >= 2

    # Generic temporal duration milestones
    milestone_words = [
        {"word": text, "start": i * 0.45, "end": i * 0.45 + 0.3}
        for i, text in enumerate(
            "After Northstar Labs 4 years I joined Meridian Bio 3 years later.".split()
        )
    ]
    pillars_b = plan_analytical_pillars(milestone_words, duration=12.0)
    assert len(pillars_b) == 1
    assert pillars_b[0].payload.get("pattern") == "temporal_milestones"
    labels = [n["label"] for n in pillars_b[0].payload["nodes"]]
    assert "Northstar Labs" in labels and "Meridian Bio" in labels

    # Zero hardcoded Ronaldo / held-out literal strings in backend/clipflow/{core,services}/*.py
    banned = ("ronaldo", "cristiano", "piers", "al nassr", "nassr", "sporting", "manchester", "350 million")
    for folder in ("core", "services"):
        for py_file in (REPO_ROOT / "backend" / "clipflow" / folder).glob("*.py"):
            tree = ast.parse(py_file.read_text(encoding="utf-8"))
            literals = [
                node.value.lower()
                for node in ast.walk(tree)
                if isinstance(node, ast.Constant) and isinstance(node.value, str)
            ]
            for lit in literals:
                for term in banned:
                    assert term not in lit, f"Banned literal {term!r} found in {py_file}"


def test_sound_design_round_trip_and_director_anti_cliche():
    raw = {
        "sound_design_enabled": True,
        "ambient_bed_windows": [[1.5, 4.25], [6.0, 9.5], [5.0, 3.0], ["bad", 2.0]],
        "structural_sfx_only": True,
        "structural_sfx_events": [
            {"t": 2.0, "name": "click", "gain_db": -28.0},
            {"t": 4.0, "name": "invalid_sfx", "gain_db": -20.0},
        ],
    }
    cfg = SoundDesignConfig.from_dict(raw)
    assert cfg.ambient_bed_windows == [(1.5, 4.25), (6.0, 9.5)]
    assert cfg.structural_sfx_only is True
    assert cfg.structural_sfx_events == [{"t": 2.0, "name": "click", "gain_db": -28.0}]

    rt = SoundDesignConfig.from_dict(cfg.to_dict())
    assert rt.ambient_bed_windows == cfg.ambient_bed_windows
    assert rt.structural_sfx_only is True
    assert rt.structural_sfx_events == cfg.structural_sfx_events

    # structural_sfx_only suppresses generic riser/film_burn/swoosh
    planned = plan_sfx_events(
        duration_sec=10.0,
        cut_times=[3.0, 7.0],
        beat_times=[2.0, 5.0],
        has_hook=True,
        cfg=rt,
    )
    assert planned == [{"t": 2.0, "name": "click", "gain_db": -28.0}]

    # EditingDirector suppresses film burns & unmotivated SFX on podcast/interview story/emotional moments
    director = EditingDirector()
    for cat in ("podcast", "interview"):
        for m_cat in ("story", "emotional"):
            camp = Campaign(title=f"Daily {cat}", content_category=cat)
            mom = MomentCandidate(
                source_id=1,
                start_sec=0.0,
                end_sec=20.0,
                duration_sec=20.0,
                category=m_cat,
                verbatim_transcript="I remember making that hard decision.",
            )
            dec = director.direct_clip(campaign=camp, moment=mom)
            assert dec.effects.film_burn_intensity == 0.0
            assert dec.effects.light_leak_intensity == 0.0
            assert dec.effects.fade_transition_sec == 0.0
            assert dec.sound.sound_design_enabled is False


def test_single_word_parity_minimalist_and_modern_podcast(container, sample_video_path: Path):
    words = [{"word": "Clarity", "start": 0.2, "end": 0.8}]

    for style in ("minimalist", "modern_podcast"):
        cues = group_semantic_phrases(words, style=style, caption_mode="auto")
        assert len(cues) == 1 and cues[0]["single"] is True

        img, y_shift = render_editorial_subtitle_strip(
            1080,
            128,
            cues[0]["words"],
            0,
            style,
            56,
            "#F8FAFC",
            "#D4F44B",
            safe_left=72,
            safe_right=1008,
        )
        assert y_shift == 0
        arr = np.array(img)
        alpha_mask = arr[:, :, 3] > 180
        assert np.any(alpha_mask)
        # Clean warm ivory output (no neon lime #D4F44B fill on normal words)
        mean_rgb = arr[alpha_mask, :3].mean(axis=0)
        assert mean_rgb[0] > 210 and mean_rgb[1] > 210 and mean_rgb[2] > 200

    # Browser parity: frames.cjs syntax & single-word optical-baseline contract
    node_bin = shutil.which("node")
    frames_cjs = REPO_ROOT / "graphics" / "frames.cjs"
    assert frames_cjs.exists()
    if node_bin:
        proc = subprocess.run([node_bin, "--check", str(frames_cjs)], capture_output=True, text=True)
        assert proc.returncode == 0, proc.stderr
    frames_src = frames_cjs.read_text(encoding="utf-8")
    for style in ("minimalist", "modern_podcast"):
        assert f"'{style}'" in frames_src
    assert "align-items: baseline" in frames_src

    # EditorService.render_preview_frame parity for minimalist and modern_podcast
    ing = container.ingestion.ingest_local_file(sample_video_path, permission_verified=True)
    source_id = ing["source"]["id"]
    with container.db.session() as session:
        session.add(
            TranscriptSegment(
                source_id=source_id,
                segment_index=0,
                start_sec=0.1,
                end_sec=4.0,
                text="Clarity drives better decisions.",
                words_json=json.dumps(
                    [
                        {"word": "Clarity", "start": 0.2, "end": 0.8},
                        {"word": "drives", "start": 0.8, "end": 1.3},
                        {"word": "better", "start": 1.3, "end": 1.8},
                        {"word": "decisions.", "start": 3.3, "end": 3.9},
                    ]
                ),
            )
        )
    clip = container.editor.create_clip_from_moment(
        source_id=source_id,
        title="Preview Parity",
        trim_start_sec=0.0,
        trim_end_sec=4.5,
    )
    for style in ("minimalist", "modern_podcast"):
        jpeg_bytes = container.editor.render_preview_frame(
            clip["id"],
            time_offset_sec=0.4,
            subtitle_style=style,
            preview_text="Clarity",
            preview_width=360,
        )
        assert jpeg_bytes[:2] == b"\xff\xd8" and len(jpeg_bytes) > 4000


def test_editor_sub_strip_clamping_and_universal_editorial_plan(container, sample_video_path: Path):
    ing = container.ingestion.ingest_local_file(sample_video_path, permission_verified=True)
    source_id = ing["source"]["id"]
    container.ingestion.ensure_audio_cached(source_id)

    with container.db.session() as session:
        session.add(
            TranscriptSegment(
                source_id=source_id,
                segment_index=0,
                start_sec=0.1,
                end_sec=4.6,
                text="They received an offer of 350 million pounds for two years.",
                words_json=json.dumps(
                    [
                        {"word": "They", "start": 0.2, "end": 0.5},
                        {"word": "received", "start": 0.5, "end": 0.9},
                        {"word": "an", "start": 0.9, "end": 1.05},
                        {"word": "offer", "start": 1.05, "end": 1.3},
                        {"word": "of", "start": 1.3, "end": 1.4},
                        {"word": "350", "start": 3.2, "end": 3.5},
                        {"word": "million", "start": 3.5, "end": 3.8},
                        {"word": "pounds", "start": 3.8, "end": 4.1},
                        {"word": "for", "start": 4.1, "end": 4.25},
                        {"word": "two", "start": 4.25, "end": 4.4},
                        {"word": "years.", "start": 4.4, "end": 4.6},
                    ]
                ),
            )
        )

    camp = container.campaigns.create_campaign(
        {
            "title": "Universal Editorial Plan Check",
            "platform": "instagram_reels",
            "min_clip_duration_sec": 3,
            "max_clip_duration_sec": 60,
        }
    )
    clip = container.editor.create_clip_from_moment(
        source_id=source_id,
        campaign_id=camp["id"],
        title="Editorial Plan Parity",
        trim_start_sec=0.0,
        trim_end_sec=5.0,
    )
    # Use non-studio_podcast style (cinematic_editorial) + y=0.740 under instagram_reels
    container.review.update_clip(
        clip["id"],
        {
            "style_overrides": {
                "subtitle_style": "cinematic_editorial",
                "subtitle_position_y_pct": 0.740,
            }
        },
    )
    res = container.editor.render_clip(clip["id"], quality="draft")
    out_path = Path(res["output_video_path"])
    assert out_path.exists()

    # Universal editorial_plan emitted even for non-studio_podcast style
    ep = res.get("editorial_plan")
    assert ep is not None
    tl = GraphicsTimeline.model_validate(ep)
    assert tl.subtitle_style == "cinematic_editorial"
    # sub_strip_h=128 preserves y=0.740 without silent clamping to ~0.698
    assert tl.subtitle_position_y_pct == pytest.approx(0.740, abs=0.015)
    assert any(ev.kind == "diagram" for ev in tl.editorial_events)
    assert any(ev.kind == "color" for ev in tl.editorial_events)


def test_compose_podcast_filters_tiny_false_faces_from_dual_stack():
    frame = np.zeros((360, 640, 3), dtype=np.uint8)
    frame[:, 80:240] = (60, 140, 220)   # real foreground speaker on left
    frame[:, 480:600] = (20, 20, 20)    # dark room / tiny reflection noise on right

    plan = {
        "banner": {"detected": False, "banner_top_pct": 1.0},
        "face_centers": [(0.25, 0.40, 0.24), (0.85, 0.30, 0.06)],
        "speaker_samples": [(1.0, True, [(0.25, 0.40, 0.24), (0.85, 0.30, 0.06)])],
    }
    shot = PodcastShot(0.0, 4.0, "wide_twoshot", 0.25, 1.0, 1.0, 1.0, "test")
    out = compose_podcast(frame, plan, shot, 270, 480, t_out=1.0, wide_framing_mode="dual_stack")
    # Real foreground speaker fills portrait subject_panel cleanly (no empty bottom half or letterbox matte)
    assert int(out[:200].mean()) > 40
    assert int(out[280:].mean()) > 40


def test_qc_evaluates_split_seam_for_stacked_podcast_frames(container, tmp_path, monkeypatch):
    import cv2

    # Build a valid short 540x960 MP4 so ffprobe/OpenCV pass stream checks
    mp4 = tmp_path / "stacked.mp4"
    vw = cv2.VideoWriter(str(mp4), cv2.VideoWriter_fourcc(*"mp4v"), 10.0, (540, 960))
    for _ in range(15):
        img = np.full((960, 540, 3), 24, dtype=np.uint8)
        img[120:320, 170:370] = (140, 160, 180)
        img[620:820, 170:370] = (140, 160, 180)
        vw.write(img)
    vw.release()

    ing = container.ingestion.ingest_local_file(mp4, permission_verified=True)
    src_id = ing["source"]["id"]
    with container.db.session() as s:
        from clipflow.db.models import Clip
        clip = Clip(
            source_id=src_id,
            title="Split Test",
            trim_start_sec=0.0,
            trim_end_sec=1.5,
            crop_mode="auto_podcast_director",
            hook_style="none",
            render_status="completed",
            output_video_path=str(mp4),
            style_overrides_json=json.dumps({"subtitle_style": "studio_podcast", "wide_framing_mode": "auto"}),
        )
        s.add(clip)
        s.flush()
        cid = clip.id

    # Simulate Haar detecting upper + lower speaker faces right around y=0.23 and y=0.75
    class FakeCascade:
        def empty(self):
            return False

        def detectMultiScale(self, gray, *args, **kwargs):
            h = gray.shape[0]
            return np.array([
                [140, int(h * 0.14), 160, int(h * 0.20)],  # top speaker (0.14..0.34)
                [140, int(h * 0.65), 160, int(h * 0.20)],  # bottom speaker (0.65..0.85) — overlaps 0.74, NOT seam 0.48!
            ])

    monkeypatch.setattr(cv2, "CascadeClassifier", lambda *_a, **_kw: FakeCascade())
    res = container.qc.inspect_clip(cid)
    assert not any(i["code"] == "face_caption_overlap" for i in res["issues"])


def test_letterbox_detection_and_vertical_crop_strips_black_bars():
    from clipflow.core.portrait_reframe import detect_letterbox_bounds
    from clipflow.services.editor import EditorService

    # 2.39:1 letterboxed 640x360 frames (top 45px & bottom 45px pure black)
    lb_frames = []
    for i in range(6):
        f = np.zeros((360, 640, 3), dtype=np.uint8)
        f[45:315, :] = (70 + i * 10, 130, 185)
        lb_frames.append(f)

    bounds = detect_letterbox_bounds(lb_frames)
    assert bounds is not None
    assert bounds[0] == pytest.approx(45 / 360, abs=0.01)
    assert bounds[1] == pytest.approx(315 / 360, abs=0.01)

    # Full-bleed frames with a single dark night frame must NOT trigger false letterbox cropping
    full_frames = [np.full((360, 640, 3), 120, dtype=np.uint8) for _ in range(5)]
    night = np.full((360, 640, 3), 4, dtype=np.uint8)
    night[120:240, :] = 40
    full_frames.append(night)
    assert detect_letterbox_bounds(full_frames) is None

    # _crop_vertical_frame removes letterbox bars on matching frames, keeps full-bleed frames intact
    cropped = EditorService._crop_vertical_frame(
        lb_frames[0], 0.5, 270, 480, 640, 360, 202, 360, zoom=1.0, letterbox_bounds=bounds
    )
    assert cropped.shape == (480, 270, 3)
    assert float(cropped[:40].mean()) > 60.0
    assert float(cropped[-40:].mean()) > 60.0

    full_bleed = np.full((360, 640, 3), 140, dtype=np.uint8)
    full_kept = EditorService._crop_vertical_frame(
        full_bleed, 0.5, 270, 480, 640, 360, 202, 360, zoom=1.0, letterbox_bounds=bounds
    )
    assert float(full_kept.mean()) == pytest.approx(140.0, abs=1.0)


def test_compose_podcast_trims_letterbox_bars_in_editorial_stage():
    frame = np.zeros((360, 640, 3), dtype=np.uint8)
    frame[48:312, :] = (60, 145, 210)  # warm cinema content inside 2.39:1 bars
    shot = PodcastShot(0.0, 2.0, "wide_twoshot", 0.5, 1.0, 1.0, 1.0, "wide")
    plan = {
        "banner": {"detected": False, "banner_top_pct": 1.0},
        "letterbox_bounds": (48 / 360, 312 / 360),
        "face_centers": [(0.35, 0.50, 0.22), (0.65, 0.50, 0.22)],
        "speaker_samples": [(1.0, True, [(0.35, 0.50, 0.22, 0.04), (0.65, 0.50, 0.22, 0.04)])],
        "shots": [shot],
    }
    stage = compose_podcast(frame, plan, shot, 360, 640, t_out=1.0, wide_framing_mode="editorial_stage")
    # Stage middle viewport contains warm cinema pixels with no pure-black letterbox strip inside stage
    stage_band = stage[200:360]
    assert float(stage_band[:, :, 2].mean()) > 120.0
    assert int(stage_band.min(axis=(1, 2)).max()) > 50


def test_preserve_original_edit_disables_silence_removal_in_timeline(container, tmp_path):
    import shutil
    import subprocess
    import wave

    ffmpeg = shutil.which("ffmpeg")
    assert ffmpeg is not None
    vid = tmp_path / "trailer_pause.mp4"
    wav = tmp_path / "trailer_pause.wav"
    # 5s silent video with synthetic silent wav so remove_silence=True would normally trim to 1.5s
    subprocess.run(
        [
            ffmpeg, "-y", "-f", "lavfi", "-i", "color=c=0x223344:s=320x180:r=10:d=5",
            "-f", "lavfi", "-i", "anullsrc=r=16000:cl=mono", "-t", "5",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(vid),
        ],
        check=True,
        capture_output=True,
    )
    with wave.open(str(wav), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(b"\x00\x00" * (16000 * 5))

    ing = container.ingestion.ingest_local_file(vid, permission_verified=True)
    src_id = ing["source"]["id"]
    with container.db.session() as s:
        from clipflow.db.models import Clip, SourceMedia, TranscriptSegment
        src = s.get(SourceMedia, src_id)
        src.audio_wav_path = str(wav)
        s.add(
            TranscriptSegment(
                source_id=src_id,
                segment_index=0,
                start_sec=0.2,
                end_sec=4.6,
                text="Wait for it",
                words_json=json.dumps([
                    {"word": "Wait", "start": 0.2, "end": 0.6},
                    {"word": "for", "start": 3.8, "end": 4.2},
                    {"word": "it", "start": 4.2, "end": 4.6},
                ]),
            )
        )
        clip = Clip(
            source_id=src_id,
            title="Preserved Trailer",
            trim_start_sec=0.0,
            trim_end_sec=5.0,
            remove_silence=True,
            hook_style="none",
            style_overrides_json=json.dumps({"effects": {"preserve_original_edit": True}}),
        )
        s.add(clip)
        s.flush()
        cid = clip.id

    tl = container.editor.graphics_timeline(cid)
    assert tl.source_ranges == [(0.0, 5.0)]
    assert tl.plate_duration_sec == pytest.approx(5.0, abs=0.05)


def test_probe_media_skips_attached_pic_cover_art(tmp_path):
    import shutil
    import subprocess
    from PIL import Image
    from clipflow.services.ingestion import probe_media

    ffmpeg = shutil.which("ffmpeg")
    assert ffmpeg is not None
    cover = tmp_path / "cover.png"
    Image.new("RGB", (320, 180), (200, 40, 40)).save(cover)
    mp4 = tmp_path / "with_cover.mp4"
    subprocess.run(
        [
            ffmpeg, "-y",
            "-i", str(cover),
            "-f", "lavfi", "-i", "color=c=0x102030:s=640x360:r=24:d=1",
            "-map", "0:v:0", "-map", "1:v:0",
            "-c:v:0", "png", "-disposition:v:0", "attached_pic",
            "-c:v:1", "libx264", "-pix_fmt", "yuv420p",
            str(mp4),
        ],
        check=True,
        capture_output=True,
    )
    info = probe_media(mp4)
    assert info.width == 640
    assert info.height == 360
    assert info.video_codec == "h264"


def test_transcription_strips_repetition_hallucinations_and_sets_anti_loop_options(container, tmp_path, monkeypatch):
    import sys
    import types
    import wave
    from clipflow.services.transcription import _normalize_segments

    raw = {
        "segments": [
            {
                "start": 1.0,
                "end": 12.0,
                "text": "सेट करके अपको लिए लिए लिए लिए लिए लिए",
                "compression_ratio": 2.9,
                "words": [
                    {"word": "सेट", "start": 1.0, "end": 1.5, "probability": 0.9},
                    {"word": "करके", "start": 1.5, "end": 2.0, "probability": 0.9},
                    {"word": "अपको", "start": 2.0, "end": 2.5, "probability": 0.9},
                    {"word": "लिए", "start": 2.5, "end": 3.0, "probability": 0.8},
                    {"word": "लिए", "start": 3.0, "end": 4.0, "probability": 0.5},
                    {"word": "लिए", "start": 4.0, "end": 5.0, "probability": 0.5},
                    {"word": "लिए", "start": 5.0, "end": 6.0, "probability": 0.5},
                    {"word": "लिए", "start": 6.0, "end": 7.0, "probability": 0.5},
                ],
            },
            {
                "start": 13.0,
                "end": 20.0,
                "text": "यह गँँँँँँँँँँँँ",
                "words": [
                    {"word": "यह", "start": 13.0, "end": 13.5, "probability": 0.6},
                    {"word": "गँँँँँँँँँँँँ", "start": 13.5, "end": 20.0, "probability": 0.2},
                ],
            },
            {
                "start": 21.0,
                "end": 35.0,
                "text": "यी ये बाब या बाब बाब बाब बाब बाब बाब",
                "compression_ratio": 10.9,
                "words": [
                    {"word": w, "start": 21.0 + i, "end": 22.0 + i, "probability": 0.4}
                    for i, w in enumerate(["यी", "ये", "बाब", "या", "बाब", "बाब", "बाब", "बाब", "बाब", "बाब"])
                ],
            },
            {
                "start": 40.0,
                "end": 43.0,
                "text": "Probability of event A",
                "words": [
                    {"word": "Probability", "start": 40.0, "end": 40.8, "probability": 0.95},
                    {"word": "of", "start": 40.8, "end": 41.2, "probability": 0.95},
                    {"word": "event", "start": 41.2, "end": 42.0, "probability": 0.95},
                    {"word": "A", "start": 42.0, "end": 43.0, "probability": 0.95},
                ],
            },
        ]
    }
    cleaned = _normalize_segments(raw)
    assert len(cleaned) == 2
    assert cleaned[0]["text"] == "सेट करके अपको लिए"
    assert cleaned[0]["end_sec"] == pytest.approx(3.0, abs=0.01)
    assert cleaned[1]["text"] == "Probability of event A"
    assert [s["segment_index"] for s in cleaned] == [0, 1]

    captured: dict[str, object] = {}

    def fake_transcribe(
        audio,
        *,
        path_or_hf_repo="",
        word_timestamps=False,
        verbose=None,
        condition_on_previous_text=True,
        hallucination_silence_threshold=None,
        compression_ratio_threshold=2.4,
        temperature=(0.0, 0.2, 0.4, 0.6, 0.8, 1.0),
        language=None,
        initial_prompt=None,
    ):
        captured.update(
            condition_on_previous_text=condition_on_previous_text,
            hallucination_silence_threshold=hallucination_silence_threshold,
            compression_ratio_threshold=compression_ratio_threshold,
            temperature=temperature,
        )
        return {"language": "hi", "segments": []}

    fake_mod = types.ModuleType("mlx_whisper")
    fake_mod.transcribe = fake_transcribe
    monkeypatch.setitem(sys.modules, "mlx_whisper", fake_mod)

    wav = tmp_path / "dummy.wav"
    with wave.open(str(wav), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(16000)
        wf.writeframes(b"\x00\x00" * 1600)
    container.transcription._run_mlx_whisper(wav, "mlx-community/whisper-small-mlx")
    assert captured["condition_on_previous_text"] is False
    assert captured["hallucination_silence_threshold"] == 2.0
    assert captured["compression_ratio_threshold"] == 2.8
    assert captured["temperature"] == (0.0, 0.2)


def test_detect_corner_pip_and_screen_mode_classifies_slide_vs_studio():
    from clipflow.core.portrait_reframe import detect_corner_pip_and_screen_mode

    # Static dark chalkboard slide with bright top-right webcam PiP rectangle (x>=0.667, y<=0.333)
    pip_frames = []
    for _ in range(4):
        fr = np.full((180, 320, 3), 12, dtype=np.uint8)
        fr[20:40, 20:140] = (40, 200, 230)  # slide title on left
        fr[:60, 214:] = (225, 225, 225)     # bright webcam corner PiP
        fr[15:45, 250:285] = (60, 90, 140)  # speaker face patch
        pip_frames.append(fr)

    pip_res = detect_corner_pip_and_screen_mode(pip_frames, [(0.83, 0.17, 0.10, 0.17)] * 4)
    assert pip_res["is_pip"] is True
    assert pip_res["screen_mode"] == "fit_screen"
    px0, py0, px1, py1 = pip_res["pip_rect"]
    assert 0.63 <= px0 <= 0.70 and px1 == 1.0
    assert py0 == 0.0 and 0.30 <= py1 <= 0.37

    # Smooth wide studio background without axis-aligned PiP border must NOT trigger PiP
    studio_frames = [np.full((180, 320, 3), 75, dtype=np.uint8) for _ in range(4)]
    studio_res = detect_corner_pip_and_screen_mode(studio_frames, [(0.25, 0.30, 0.10, 0.17)] * 4)
    assert studio_res["is_pip"] is False


def test_compose_gaming_split_fit_screen_preserves_full_width_and_pip_bounds():
    from clipflow.services.editor import _compose_gaming_split_frame

    frame = np.full((360, 640, 3), 10, dtype=np.uint8)
    # Left slide marker (blue) and far-right slide marker below PiP (green)
    frame[140:260, 10:70] = (230, 80, 20)
    frame[140:260, 570:630] = (20, 220, 60)
    # Top-right webcam PiP rectangle [0.667..1.0, 0.0..0.333]
    frame[:120, 427:] = (180, 190, 200)

    canvas = _compose_gaming_split_frame(
        frame,
        (0.83, 0.17, 0.10, 0.17),
        0.5,
        540,
        960,
        pip_rect=(427 / 640, 0.0, 1.0, 120 / 360),
        screen_mode="fit_screen",
    )
    assert canvas.shape == (960, 540, 3)
    # Top pane stays strictly inside the webcam PiP (no dark chalkboard pixels from left of PiP)
    assert float(canvas[:290].mean()) > 150.0
    # Full-width 16:9 slide preserves both far-left blue and far-right green markers
    slide_band = canvas[374:678]
    assert float(slide_band[120:215, 10:45, 0].mean()) > 180.0
    assert float(slide_band[120:215, -45:-10, 1].mean()) > 180.0
    # Bottom caption matte below slide is clean dark charcoal
    assert float(canvas[710:820].max()) < 30.0


def test_graphics_timeline_hook_position_y_pct_and_pip_render_hook_placement():
    from clipflow.core.typography import render_hook_overlay

    tl = GraphicsTimeline(
        source_ranges=[(0.0, 4.0)],
        plate_duration_sec=4.0,
        captions_override=[{"word": "Hello", "start": 0.2, "end": 0.8}],
        hook_text="Full Screen Slide Context",
        hook_position_y_pct=0.328,
    )
    assert tl.hook_position_y_pct == pytest.approx(0.328)
    with pytest.raises(ValidationError):
        GraphicsTimeline(captions_override=[], hook_position_y_pct=0.95)

    hook_rgba = render_hook_overlay(
        540,
        960,
        "Full Screen Slide Context",
        "animated_headline",
        t_out=0.6,
        hook_duration_sec=2.5,
        scale_factor=0.5,
        y_anchor_pct=0.328,
    )
    assert hook_rgba is not None
    alpha = np.array(hook_rgba)[:, :, 3]
    # Top webcam pane (y < 300) must remain completely clear of hook pixels
    assert int(alpha[:300].max()) == 0
    assert int(alpha[305:400].max()) > 120


def test_wide_graphic_slate_detection_and_fit_composition(container, tmp_path):
    from clipflow.core.portrait_reframe import compose_wide_fit_frame, is_wide_graphic_slate

    # 16:9 letterboxed dark title card with saturated amber/crimson text spanning past 9:16 center crop
    slate = np.zeros((360, 640, 3), dtype=np.uint8)
    # Active 2.39:1 band [46:314] with crisp centered wide text (~x=118..521; 9:16 center crop is only x=245..395)
    (tw, _), _ = cv2.getTextSize("WIDE TITLE SLATE", cv2.FONT_HERSHEY_SIMPLEX, 1.6, 5)
    cv2.putText(slate, "WIDE TITLE SLATE", ((640 - tw) // 2, 198), cv2.FONT_HERSHEY_SIMPLEX, 1.6, (35, 120, 230), 5)
    assert is_wide_graphic_slate(slate, letterbox_bounds=(46 / 360, 314 / 360)) is True

    # Uniform blank dark frame must NOT trigger
    blank = np.zeros((360, 640, 3), dtype=np.uint8)
    assert is_wide_graphic_slate(blank) is False

    # Textured live-action border frame must NOT trigger
    textured = np.full((360, 640, 3), 24, dtype=np.uint8)
    rng = np.random.default_rng(7)
    textured[:, :] = rng.integers(15, 95, size=(360, 640, 3), dtype=np.uint8)
    assert is_wide_graphic_slate(textured) is False

    fitted = compose_wide_fit_frame(slate, 540, 960, letterbox_bounds=(46 / 360, 314 / 360))
    assert fitted.shape == (960, 540, 3)
    # Outer left and right title letters remain visible (bright orange/red channel > 120 outside center crop)
    mid_band = fitted[320:540]
    assert int(mid_band[:, 95:145, 2].max()) > 120
    assert int(mid_band[:, 395:445, 2].max()) > 120

    # Verify EditorService._render & render_preview_frame preserve the wide slate instead of slicing it
    vid = tmp_path / "title_slate.mp4"
    writer = cv2.VideoWriter(str(vid), cv2.VideoWriter_fourcc(*"mp4v"), 15.0, (640, 360))
    assert writer.isOpened()
    try:
        for _ in range(30):
            writer.write(slate)
    finally:
        writer.release()

    ing = container.ingestion.ingest_local_file(vid, permission_verified=True)
    clip = container.editor.create_clip_from_moment(
        source_id=ing["source"]["id"],
        title="Title Slate Preservation",
        trim_start_sec=0.0,
        trim_end_sec=2.0,
        crop_mode="single_speaker",
        hook_style="none",
        style_overrides={"subtitle_style": "minimalist", "wide_framing_mode": "auto"},
    )
    preview_bytes = container.editor.render_preview_frame(clip["id"], time_offset_sec=1.0, preview_width=540)
    prev_img = cv2.imdecode(np.frombuffer(preview_bytes, dtype=np.uint8), cv2.IMREAD_COLOR)
    assert prev_img is not None and prev_img.shape == (960, 540, 3)
    assert int(prev_img[320:540, 95:145, 2].max()) > 120
    assert int(prev_img[320:540, 395:445, 2].max()) > 120

    rendered = container.editor.render_clip(clip["id"], quality="draft")
    cap = cv2.VideoCapture(rendered["output_video_path"])
    try:
        cap.set(cv2.CAP_PROP_POS_MSEC, 1000.0)
        ok, out_f = cap.read()
        assert ok and out_f is not None
    finally:
        cap.release()
    assert int(out_f[320:540, 95:145, 2].max()) > 120
    assert int(out_f[320:540, 395:445, 2].max()) > 120


def test_draft_render_honors_loudnorm_over_hot_audio(container, tmp_path):
    import subprocess
    from clipflow.core.hardware import detect_hardware

    ffmpeg = detect_hardware().ffmpeg_path
    assert ffmpeg
    hot_vid = tmp_path / "hot_trailer.mp4"
    subprocess.run(
        [
            ffmpeg, "-y", "-v", "error",
            "-f", "lavfi", "-i", "color=c=0x182230:s=640x360:r=24:d=3.5",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=3.5",
            "-af", "volume=0.95",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
            str(hot_vid),
        ],
        check=True,
    )
    ing = container.ingestion.ingest_local_file(hot_vid, permission_verified=True)
    clip = container.editor.create_clip_from_moment(
        source_id=ing["source"]["id"],
        title="Hot Draft Loudnorm",
        trim_start_sec=0.0,
        trim_end_sec=3.2,
        crop_mode="single_speaker",
        hook_style="none",
    )
    rendered = container.editor.render_clip(clip["id"], quality="draft")
    stages = {s["name"]: s["detail"] for s in rendered["editing_stages"]}
    assert "loudnorm=True" in stages["sound_and_mix"]
    qc = container.qc.inspect_clip(clip["id"])
    assert qc["metrics"]["audio_peak"] < 0.90


def test_moment_detection_does_not_bridge_large_silence_gaps(container, tmp_path, monkeypatch):
    from clipflow.db.models import SourceMedia, TranscriptSegment

    monkeypatch.setattr("clipflow.services.moments.detect_scenes_cached", lambda *_: [])
    monkeypatch.setattr(container.settings, "local_sentence_model", None)
    with container.db.session() as session:
        src = SourceMedia(
            title="Two Beats With Montage Gap",
            managed_path=str(tmp_path / "unused.mp4"),
            file_sha256="fixture-silence-gap-moments",
            duration_sec=80.0,
            permission_verified=True,
            transcription_status="completed",
        )
        session.add(src)
        session.flush()
        source_id = src.id
        segs = [
            (0, 2.0, 10.0, "Why does everyone miss the opening setup in this story?"),
            (1, 10.5, 22.0, "Because the reveal only lands if you watch the clock closely."),
            # 22-second zero-speech montage gap before second beat
            (2, 44.0, 56.0, "And finally the truth comes out at the very end."),
        ]
        for idx, st, en, text in segs:
            words = [
                {"word": w, "start": round(st + k * 0.4, 3), "end": round(st + (k + 1) * 0.4, 3)}
                for k, w in enumerate(text.split())
            ]
            session.add(
                TranscriptSegment(
                    source_id=source_id,
                    segment_index=idx,
                    start_sec=st,
                    end_sec=en,
                    text=text,
                    words_json=json.dumps(words),
                )
            )
    res = container.moments.detect_moments(
        source_id, min_duration_sec=12, max_duration_sec=60, use_gemini=False
    )
    assert len(res["created_moment_ids"]) >= 1
    moments = container.moments.list_moments(source_id=source_id)
    for m in moments:
        # No single candidate should bridge [22.0 -> 44.0]
        assert not (m["start_sec"] <= 20.0 and m["end_sec"] >= 45.0), m


def test_pillarboxed_insert_detection_and_fit_composition(container, tmp_path):
    from clipflow.core.portrait_reframe import (
        compose_pillarbox_fit_frame,
        detect_pillarboxed_insert_bounds,
    )

    # Synthetic 16:9 frame with subtle 7% letterbox + crisp central 4:3 graphic flanked by blurred wings
    frame = np.full((360, 640, 3), (95, 130, 170), dtype=np.uint8)
    card_x0, card_x1 = 210, 430
    frame[28:332, card_x0:card_x1] = (40, 55, 75)
    cv2.rectangle(frame, (card_x0 + 8, 44), (card_x0 + 36, 316), (30, 180, 240), -1)
    cv2.rectangle(frame, (card_x1 - 36, 44), (card_x1 - 8, 316), (30, 180, 240), -1)
    cv2.putText(frame, "ARCHIVE", (card_x0 + 44, 190), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (245, 245, 245), 2)
    frame[:, :card_x0] = cv2.GaussianBlur(frame[:, :card_x0], (0, 0), sigmaX=18.0)
    frame[:, card_x1:] = cv2.GaussianBlur(frame[:, card_x1:], (0, 0), sigmaX=18.0)
    frame[:26, :] = 0
    frame[334:, :] = 0

    span = detect_pillarboxed_insert_bounds(frame, letterbox_bounds=(26 / 360, 334 / 360))
    assert span is not None
    assert abs(span[0] - card_x0) <= 10 and abs(span[1] - card_x1) <= 10

    fitted = compose_pillarbox_fit_frame(
        frame, span[0], span[1], 540, 960, letterbox_bounds=(26 / 360, 334 / 360)
    )
    assert fitted.shape == (960, 540, 3)
    mid_band = fitted[220:720]
    assert int(mid_band[:, 15:75, 2].max()) > 180
    assert int(mid_band[:, 465:525, 2].max()) > 180

    studio = np.full((360, 640, 3), 120, dtype=np.uint8)
    for x in range(20, 620, 32):
        cv2.rectangle(studio, (x, 60), (x + 14, 300), (60, 90, 140), 2)
    assert detect_pillarboxed_insert_bounds(studio) is None

    vid = tmp_path / "pillarbox_poster.mp4"
    writer = cv2.VideoWriter(str(vid), cv2.VideoWriter_fourcc(*"mp4v"), 15.0, (640, 360))
    assert writer.isOpened()
    try:
        for _ in range(30):
            writer.write(frame)
    finally:
        writer.release()

    ing = container.ingestion.ingest_local_file(vid, permission_verified=True)
    clip = container.editor.create_clip_from_moment(
        source_id=ing["source"]["id"],
        title="Pillarbox Poster Fit",
        trim_start_sec=0.0,
        trim_end_sec=2.0,
        crop_mode="single_speaker",
        hook_style="none",
    )
    prev_bytes = container.editor.render_preview_frame(clip["id"], time_offset_sec=1.0, preview_width=540)
    prev_img = cv2.imdecode(np.frombuffer(prev_bytes, dtype=np.uint8), cv2.IMREAD_COLOR)
    assert prev_img is not None and prev_img.shape == (960, 540, 3)
    assert int(prev_img[220:720, 15:75, 2].max()) > 180
    assert int(prev_img[220:720, 465:525, 2].max()) > 180

    rendered = container.editor.render_clip(clip["id"], quality="draft")
    cap = cv2.VideoCapture(rendered["output_video_path"])
    try:
        cap.set(cv2.CAP_PROP_POS_MSEC, 1000.0)
        ok, out_f = cap.read()
        assert ok and out_f is not None
    finally:
        cap.release()
    assert int(out_f[220:720, 15:75, 2].max()) > 180
    assert int(out_f[220:720, 465:525, 2].max()) > 180


def test_detect_already_edited_promo_ignores_subtle_widescreen_interview(tmp_path):
    from clipflow.services.director import detect_already_edited_promo

    interview_vid = tmp_path / "widescreen_interview.mp4"
    writer = cv2.VideoWriter(str(interview_vid), cv2.VideoWriter_fourcc(*"mp4v"), 10.0, (640, 360))
    assert writer.isOpened()
    try:
        for _ in range(180):
            f = np.full((360, 640, 3), (95, 110, 125), dtype=np.uint8)
            f[:26, :] = 0
            f[334:, :] = 0
            writer.write(f)
    finally:
        writer.release()

    is_promo, _ = detect_already_edited_promo(
        interview_vid, start_sec=0.0, end_sec=18.0, scene_cuts=[4.0, 8.0, 12.0, 16.0]
    )
    assert is_promo is False

    cinema_vid = tmp_path / "cinema_trailer.mp4"
    writer2 = cv2.VideoWriter(str(cinema_vid), cv2.VideoWriter_fourcc(*"mp4v"), 10.0, (640, 360))
    assert writer2.isOpened()
    try:
        for _ in range(150):
            f = np.full((360, 640, 3), (85, 105, 130), dtype=np.uint8)
            f[:46, :] = 0
            f[314:, :] = 0
            writer2.write(f)
    finally:
        writer2.release()

    is_cinema, reason = detect_already_edited_promo(
        cinema_vid, start_sec=0.0, end_sec=15.0, scene_cuts=[2.0, 5.0, 8.0, 11.0, 13.5]
    )
    assert is_cinema is True and "Cinema letterbox" in reason


def test_analyze_framing_timeline_detects_profile_pair_and_ignores_micro_wall_poster(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from mediapipe.tasks.python import vision
    from clipflow.services import editor

    vid = tmp_path / "wide_profile_twoshot.mp4"
    writer = cv2.VideoWriter(str(vid), cv2.VideoWriter_fourcc(*"mp4v"), 10.0, (640, 360))
    assert writer.isOpened()
    try:
        frame = np.full((360, 640, 3), (110, 115, 120), dtype=np.uint8)
        for _ in range(15):
            writer.write(frame)
    finally:
        writer.release()

    missed_mp = SimpleNamespace(detect=lambda _img: SimpleNamespace(face_landmarks=[]), close=lambda: None)
    monkeypatch.setattr(editor, "_ensure_mediapipe_model", lambda *a, **kw: tmp_path / "stub.task")
    monkeypatch.setattr(vision.FaceLandmarker, "create_from_options", lambda _opts: missed_mp)

    class MicroFrontalCascade:
        def empty(self):
            return False

        def detectMultiScale(self, gray, *_a, **_kw):
            h, w = gray.shape[:2]
            return np.array([[int(w * 0.43), int(h * 0.20), int(w * 0.04), int(h * 0.05)]])

    class ProfilePairCascade:
        def __init__(self):
            self.calls = 0

        def empty(self):
            return False

        def detectMultiScale(self, gray, *_a, **_kw):
            h, w = gray.shape[:2]
            self.calls += 1
            return np.array([[int(w * 0.13), int(h * 0.22), int(w * 0.10), int(h * 0.18)]])

    orig_cascade = editor.cv2.CascadeClassifier

    def fake_cascade(path):
        if "profileface" in str(path):
            return ProfilePairCascade()
        if "frontalface" in str(path):
            return MicroFrontalCascade()
        return orig_cascade(path)

    monkeypatch.setattr(editor.cv2, "CascadeClassifier", fake_cascade)
    res = editor.analyze_framing_timeline(
        vid,
        [editor.KeepSegment(0.0, 1.5, 0.0, 1.5)],
        [],
        tmp_path,
        crop_mode="single_speaker",
        sample_fps=3.0,
    )
    assert res["dual_speaker_ratio"] >= 0.8
    assert all(cx < 0.30 or cx > 0.70 for cx in res["cx_samples"])
    assert res["left_samples"][0] < 0.25 and res["right_samples"][0] > 0.75


def test_cut_boundary_frame_jump_snaps_crop_before_rounded_cut_timestamp(container, tmp_path, monkeypatch):
    from clipflow.db.models import SourceMedia
    from clipflow.services import editor

    vid = tmp_path / "cut_boundary_snap.mp4"
    writer = cv2.VideoWriter(str(vid), cv2.VideoWriter_fourcc(*"mp4v"), 24.0, (640, 360))
    assert writer.isOpened()
    try:
        s1 = np.zeros((360, 640, 3), dtype=np.uint8)
        s1[:, :220] = (220, 40, 20)
        for _ in range(24):
            writer.write(s1)
        s2 = np.zeros((360, 640, 3), dtype=np.uint8)
        s2[:, 420:] = (20, 140, 240)
        for _ in range(24):
            writer.write(s2)
    finally:
        writer.release()

    scene_file = tmp_path / "cut_boundary_scenes.json"
    scene_file.write_text(json.dumps([1.04]), encoding="utf-8")
    monkeypatch.setattr(
        editor,
        "analyze_active_speaker_centers",
        lambda *_a, **_kw: {
            "cx_samples": [0.20, 0.20, 0.20, 0.80, 0.80, 0.80],
            "left_samples": [0.20] * 6,
            "right_samples": [0.80] * 6,
            "dual_speaker_ratio": 0.0,
            "face_present_samples": [True] * 6,
            "speaker_samples": [(i * 0.35, True, [(0.20 if i < 3 else 0.80, 0.45, 0.30, 0.04)]) for i in range(6)],
            "letterbox_bounds": None,
            "dt": 0.35,
        },
    )

    ing = container.ingestion.ingest_local_file(vid, permission_verified=True)
    with container.db.session() as session:
        src_row = session.get(SourceMedia, ing["source"]["id"])
        assert src_row is not None
        src_row.scene_cache_path = str(scene_file)
    clip = container.editor.create_clip_from_moment(
        source_id=ing["source"]["id"],
        title="Cut Boundary Snap",
        trim_start_sec=0.0,
        trim_end_sec=2.0,
        crop_mode="single_speaker",
        hook_style="none",
        style_overrides={"punch_in_zoom": False},
    )
    rendered = container.editor.render_clip(clip["id"], quality="draft")
    cap = cv2.VideoCapture(rendered["output_video_path"])
    try:
        cap.set(cv2.CAP_PROP_POS_FRAMES, 24)
        ok, frame_at_cut = cap.read()
        assert ok and frame_at_cut is not None
    finally:
        cap.release()
    assert float(frame_at_cut[:, :, 2].mean()) > 120.0


def test_trim_word_silence_tails_removes_whisper_pause_inflation_and_keeps_voiced_holds(tmp_path):
    import wave
    from clipflow.services.transcription import _trim_word_silence_tails

    rate = 16000
    dur = 4.0
    pcm = np.zeros(int(rate * dur), dtype=np.float32)

    def _tone(start_s: float, end_s: float, amp: float = 0.25) -> None:
        a, b = int(start_s * rate), int(end_s * rate)
        t = np.arange(b - a) / rate
        pcm[a:b] = amp * np.sin(2.0 * np.pi * 240.0 * t)

    _tone(0.00, 0.45, amp=0.28)
    _tone(1.95, 2.10, amp=0.22)
    _tone(2.20, 2.35, amp=0.28)
    _tone(2.45, 3.50, amp=0.28)

    wav_path = tmp_path / "whisper_tail.wav"
    with wave.open(str(wav_path), "wb") as wf:
        wf.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        wf.writeframes(np.clip(pcm * 32767.0, -32768, 32767).astype("<i2").tobytes())

    segments = [
        {
            "segment_index": 0,
            "start_sec": 0.0,
            "end_sec": 3.50,
            "text": "my dying",
            "words": [
                {"word": "my", "start": 0.00, "end": 2.10, "probability": 0.9},
                {"word": "dying", "start": 2.20, "end": 3.50, "probability": 0.9},
            ],
        }
    ]
    trimmed = _trim_word_silence_tails(segments, wav_path)
    w_my, w_dying = trimmed[0]["words"]
    assert 0.40 <= w_my["end"] <= 0.65, f"Expected silence-inflated tail trimmed, got {w_my}"
    assert w_dying["end"] == pytest.approx(3.50, abs=0.01)


def test_analyze_framing_timeline_recovers_missed_cut_shot_and_short_shot(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from mediapipe.tasks.python import vision
    from clipflow.services import editor

    vid = tmp_path / "reaction_cut_recovery.mp4"
    writer = cv2.VideoWriter(str(vid), cv2.VideoWriter_fourcc(*"mp4v"), 20.0, (640, 360))
    assert writer.isOpened()
    try:
        for idx in range(60):
            t = idx / 20.0
            f = np.zeros((360, 640, 3), dtype=np.uint8)
            if 1.0 <= t < 1.5 or 2.2 <= t < 2.42:
                f[:, :40] = (0, 200, 0)
            else:
                f[:, :40] = (200, 0, 0)
            writer.write(f)
    finally:
        writer.release()

    def _lm(cx: float):
        return [SimpleNamespace(x=cx + dx, y=0.40 + dy) for dx in (-0.06, 0.06) for dy in (-0.08, 0.08)]

    class PrimaryLM:
        def detect(self, mp_img):
            bgr = mp_img.numpy_view()
            is_left = int(bgr[:, :40, 1].mean()) > 100
            return SimpleNamespace(face_landmarks=[] if is_left else [_lm(0.78)], face_blendshapes=[[]])

        def close(self):
            pass

    class LowConfLM:
        def detect(self, mp_img):
            bgr = mp_img.numpy_view()
            is_left = int(bgr[:, :40, 1].mean()) > 100
            return SimpleNamespace(face_landmarks=[_lm(0.18 if is_left else 0.78)], face_blendshapes=[[]])

        def close(self):
            pass

    def fake_create(opts):
        conf = getattr(opts, "min_face_detection_confidence", 0.45)
        return LowConfLM() if conf <= 0.25 else PrimaryLM()

    monkeypatch.setattr(editor, "_ensure_mediapipe_model", lambda *a, **kw: tmp_path / "stub.task")
    monkeypatch.setattr(vision.FaceLandmarker, "create_from_options", fake_create)
    monkeypatch.setattr(editor.cv2, "CascadeClassifier", lambda *_a: SimpleNamespace(empty=lambda: True, detectMultiScale=lambda *_x, **_k: ()))

    cuts = [1.0, 1.5, 2.2, 2.42]
    res = editor.analyze_framing_timeline(
        vid,
        [editor.KeepSegment(0.0, 3.0, 0.0, 3.0)],
        cuts,
        tmp_path,
        crop_mode="single_speaker",
        sample_fps=2.0,
    )
    assert res["cx_samples"][2] < 0.30
    assert res["face_present_samples"][2] is True
    assert res["short_shot_centers"], "Expected short_shot_centers to record [2.2, 2.42]"
    cx_short = editor.interpolate_crop_center(
        res["cx_samples"], res["dt"], 2.30, cuts, shot_centers=res["short_shot_centers"]
    )
    assert cx_short < 0.30


def test_detect_already_edited_promo_does_not_flag_podcast_banter_with_long_holds(tmp_path):
    from clipflow.services.director import detect_already_edited_promo

    podcast_cuts = [4.5, 5.6, 6.5, 9.0, 9.9, 11.3, 13.0, 14.5, 15.1, 19.8, 21.2]
    is_promo, _ = detect_already_edited_promo(
        None, start_sec=0.0, end_sec=22.5, scene_cuts=podcast_cuts
    )
    assert is_promo is False

    promo_cuts = [1.8, 3.6, 5.4, 7.2, 9.0, 10.8, 12.6, 14.4]
    is_promo_fast, _ = detect_already_edited_promo(
        None, start_sec=0.0, end_sec=15.0, scene_cuts=promo_cuts
    )
    assert is_promo_fast is True


def test_moments_and_director_do_not_truncate_long_runon_sentence_into_filler_hook(container, monkeypatch):
    from clipflow.db.models import MomentCandidate, SourceMedia, TranscriptSegment
    from clipflow.services.director import EditingDirector

    monkeypatch.setattr(container.settings, "local_sentence_model", None)
    monkeypatch.setattr(container.settings, "allow_paid_gemini", False)
    monkeypatch.setattr("clipflow.services.moments.detect_scenes_cached", lambda *_: [])

    with container.db.session() as session:
        src = SourceMedia(
            title="Runon Podcast Story",
            managed_path="no-media.mp4",
            file_sha256="runon-hook-test-sha",
            duration_sec=36.0,
            transcription_status="completed",
        )
        session.add(src)
        session.flush()
        lines = [
            "So then dude, my friends Adam would come back inside and his dad was completely stunned.",
            "Everyone in the room started laughing so hard that nobody could explain what happened outside.",
            "They kept telling that story for years afterwards whenever the old crew got back together.",
        ]
        for idx, text in enumerate(lines):
            s_t = idx * 10.0
            e_t = s_t + 10.0
            toks = text.split()
            step = 10.0 / len(toks)
            words = [{"word": w, "start": s_t + i * step, "end": s_t + (i + 1) * step} for i, w in enumerate(toks)]
            session.add(
                TranscriptSegment(
                    source_id=src.id,
                    segment_index=idx,
                    start_sec=s_t,
                    end_sec=e_t,
                    text=text,
                    words_json=json.dumps(words),
                )
            )
        source_id = src.id

    res = container.moments.detect_moments(source_id, min_duration_sec=25, max_duration_sec=32, max_candidates=1)
    assert len(res["created_moment_ids"]) == 1
    with container.db.session() as session:
        m = session.get(MomentCandidate, res["created_moment_ids"][0])
        assert m is not None
        assert m.hook_line == ""
        dec = EditingDirector().direct_clip(campaign=None, moment=m)
        assert dec.hook_text == ""
        assert dec.hook_style == "none"


def test_director_routes_visual_multispeaker_podcast_away_from_streamer_reaction(tmp_path, monkeypatch):
    import cv2
    import numpy as np
    from clipflow.db.models import MomentCandidate
    from clipflow.services.director import EditingDirector, detect_multispeaker_conversation

    assert detect_multispeaker_conversation(Path("")) is False

    vid = tmp_path / "session_clip_01.mp4"
    vw = cv2.VideoWriter(str(vid), cv2.VideoWriter_fourcc(*"mp4v"), 4.0, (640, 360))
    frame = np.full((360, 640, 3), 24, dtype=np.uint8)
    for _ in range(16):
        vw.write(frame)
    vw.release()

    class _FakeCascade:
        def __init__(self, path: str):
            self._is_frontal = "frontal" in path

        def empty(self) -> bool:
            return False

        def detectMultiScale(self, gray, **_kwargs):
            if not self._is_frontal:
                return []
            h, w = gray.shape[:2]
            return np.array([
                [int(w * 0.14), int(h * 0.30), int(w * 0.10), int(h * 0.14)],
                [int(w * 0.72), int(h * 0.30), int(w * 0.10), int(h * 0.14)],
            ])

    monkeypatch.setattr("clipflow.services.director.cv2.CascadeClassifier", _FakeCascade)
    assert detect_multispeaker_conversation(vid, start_sec=0.0, end_sec=4.0) is True

    m = MomentCandidate(
        source_id=1,
        start_sec=0.0,
        end_sec=4.0,
        duration_sec=4.0,
        category="streamer_reaction",
        verbatim_transcript="Wait did you really bring that to the table?",
    )
    bins = [0.10] * 4 + [0.85, 0.90] + [0.12] * 4
    dec = EditingDirector().direct_clip(
        campaign=None,
        moment=m,
        source_path=vid,
        energy_bins=bins,
        source_title="Session Clip 01",
    )
    assert dec.subtitle_style == "studio_podcast"
    assert dec.framing_mode == "auto_podcast_director"
    assert dec.effects.film_burn_intensity == 0.0
    assert dec.sound.sound_design_enabled is False


def test_compose_podcast_keeps_three_plus_speakers_uncropped():
    import numpy as np
    from clipflow.core.podcast_canvas import compose_podcast
    from clipflow.core.podcast_director import PodcastShot

    frame = np.zeros((360, 640, 3), dtype=np.uint8)
    frame[:, 30:110] = (20, 40, 230)    # Left guest (red)
    frame[:, 280:360] = (20, 230, 40)   # Middle guest (green)
    frame[:, 530:610] = (230, 40, 20)   # Right guest (blue)
    plan = {
        "banner": {"detected": False, "banner_top_pct": 1.0},
        "face_centers": [(0.11, 0.45, 0.16), (0.89, 0.45, 0.16)],
        "speaker_samples": [
            (0.5, True, [(0.11, 0.45, 0.16, 0.02), (0.50, 0.45, 0.16, 0.02), (0.89, 0.45, 0.16, 0.02)]),
        ],
    }
    shot = PodcastShot(0.0, 4.0, "wide_twoshot", 0.5, 1.0, 1.0, 1.0, "wide group")

    dual_out = compose_podcast(frame, plan, shot, 270, 480, t_out=0.5, wide_framing_mode="dual_stack")
    mid_band = dual_out[200:220]
    assert np.any(mid_band[:, :, 2] > 150)
    assert np.any(mid_band[:, :, 1] > 150)
    assert np.any(mid_band[:, :, 0] > 150)

    stage_out = compose_podcast(frame, plan, shot, 270, 480, t_out=0.5, wide_framing_mode="editorial_stage")
    stage_mid = stage_out[200:220]
    assert np.any(stage_mid[:, :, 2] > 150)
    assert np.any(stage_mid[:, :, 1] > 150)
    assert np.any(stage_mid[:, :, 0] > 150)


def test_analytical_pillars_reject_casual_chatter_and_depth_title_skips_opening_title():
    from clipflow.core.dialogue_direction import plan_editorial_events
    from clipflow.core.graphics_timeline import GraphicsTimeline
    from clipflow.core.vox_graphics import plan_analytical_pillars

    chatter_a = [
        {"word": w, "start": i * 0.35, "end": i * 0.35 + 0.25}
        for i, w in enumerate("Find someone who can try and get me one pair of shoes. Social bed will be available.".split())
    ]
    assert plan_analytical_pillars(chatter_a, duration=12.0) == []

    chatter_b = [
        {"word": w, "start": i * 0.35, "end": i * 0.35 + 0.25}
        for i, w in enumerate("I have a place, I have an auditorium bro. Like, why would I not have a...".split())
    ]
    assert plan_analytical_pillars(chatter_b, duration=12.0) == []

    words = [
        {"word": "WAIT", "start": 1.0, "end": 1.4},
        {"word": "today.", "start": 1.5, "end": 1.9},
        {"word": "NEVER", "start": 3.5, "end": 3.9},
        {"word": "forget", "start": 4.0, "end": 4.4},
    ]
    tl = GraphicsTimeline(
        plate_duration_sec=8.0,
        hook_text="Opening Context",
        hook_style="animated_headline",
        hook_duration_sec=2.5,
        captions_override=words,
    )
    events = plan_editorial_events(tl)
    depth_evs = [ev for ev in events if ev.kind == "depth_title"]
    assert len(depth_evs) == 1
    assert depth_evs[0].decision == "NEVER"
    assert depth_evs[0].start >= 2.5


def test_qc_recognizes_dual_stack_outer_seam_and_two_pass_loudnorm_hits_target(container, tmp_path, monkeypatch):
    import re
    import subprocess
    import cv2
    import numpy as np
    from clipflow.core.hardware import detect_hardware

    ffmpeg = detect_hardware().ffmpeg_path
    assert ffmpeg

    dyn_vid = tmp_path / "dynamic_loud.mp4"
    subprocess.run(
        [
            ffmpeg, "-y", "-v", "error",
            "-f", "lavfi", "-i", "color=c=0x182230:s=640x360:r=24:d=6.5",
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=6.5",
            "-af", "volume='if(lt(t,2.0),0.55,0.25)':eval=frame",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
            str(dyn_vid),
        ],
        check=True,
    )
    ing = container.ingestion.ingest_local_file(dyn_vid, permission_verified=True)
    clip = container.editor.create_clip_from_moment(
        source_id=ing["source"]["id"],
        title="Dynamic Loudness Target",
        trim_start_sec=0.0,
        trim_end_sec=6.2,
        crop_mode="single_speaker",
        hook_style="none",
    )
    rendered = container.editor.render_clip(clip["id"], quality="draft")
    ebur = subprocess.run(
        [ffmpeg, "-hide_banner", "-nostats", "-i", rendered["output_video_path"], "-af", "ebur128=peak=true", "-f", "null", "-"],
        capture_output=True, text=True, check=True,
    )
    matches = re.findall(r"I:\s*(-?\d+(?:\.\d+)?)\s*LUFS", ebur.stderr)
    assert matches
    assert -15.0 <= float(matches[-1]) <= -13.0

    stacked_mp4 = tmp_path / "stacked_seam.mp4"
    vw = cv2.VideoWriter(str(stacked_mp4), cv2.VideoWriter_fourcc(*"mp4v"), 12.0, (540, 960))
    frame = np.full((960, 540, 3), 210, dtype=np.uint8)
    frame[478:482, :] = (32, 29, 26)
    vw.write(frame)
    for _ in range(17):
        vw.write(frame)
    vw.release()
    muxed_mp4 = tmp_path / "stacked_seam_mux.mp4"
    subprocess.run(
        [
            ffmpeg, "-y", "-v", "error", "-i", str(stacked_mp4),
            "-f", "lavfi", "-i", "sine=frequency=320:sample_rate=48000:duration=1.5",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(muxed_mp4),
        ],
        check=True,
    )
    with container.db.session() as session:
        from clipflow.db.models import Clip
        c_row = session.get(Clip, clip["id"])
        c_row.output_video_path = str(muxed_mp4)
        c_row.crop_mode = "auto_podcast_director"
        c_row.style_overrides_json = json.dumps({"subtitle_style": "studio_podcast", "wide_framing_mode": "dual_stack"})

    class _LowerOnlyHaar:
        def empty(self): return False
        def detectMultiScale(self, gray, *_a, **_k):
            sh, sw = gray.shape[:2]
            return np.array([[int(sw * 0.35), int(sh * 0.64), int(sw * 0.30), int(sh * 0.16)]])

    monkeypatch.setattr("clipflow.services.qc.cv2.CascadeClassifier", lambda *_: _LowerOnlyHaar())
    qc_res = container.qc.inspect_clip(clip["id"])
    assert not any(i["code"] == "face_caption_overlap" for i in qc_res["issues"])


def test_analyze_framing_timeline_ignores_chest_haar_false_positives_and_recovers_wide_mp(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from mediapipe.tasks.python import vision
    from clipflow.services import editor

    vid = tmp_path / "irl_wide_chest_print.mp4"
    writer = cv2.VideoWriter(str(vid), cv2.VideoWriter_fourcc(*"mp4v"), 10.0, (960, 540))
    assert writer.isOpened()
    try:
        for idx in range(20):
            frame = np.full((540, 960, 3), (40 + (idx % 5), 50, 60), dtype=np.uint8)
            writer.write(frame)
    finally:
        writer.release()

    def _lm(cx: float):
        return [SimpleNamespace(x=cx + dx, y=0.30 + dy) for dx in (-0.04, 0.04) for dy in (-0.06, 0.06)]

    class WideRecoverLM:
        def detect(self, mp_img):
            w = mp_img.numpy_view().shape[1]
            if w <= 500:
                return SimpleNamespace(face_landmarks=[], face_blendshapes=[])
            return SimpleNamespace(face_landmarks=[_lm(0.20)], face_blendshapes=[[]])

        def close(self):
            pass

    class ChestArtifactCascade:
        def empty(self):
            return False

        def detectMultiScale(self, gray, *_a, **_kw):
            h, w = gray.shape[:2]
            return np.array([[int(w * 0.62), int(h * 0.62), int(w * 0.16), int(h * 0.24)]])

    monkeypatch.setattr(editor, "_ensure_mediapipe_model", lambda *a, **kw: tmp_path / "stub.task")
    monkeypatch.setattr(vision.FaceLandmarker, "create_from_options", lambda _opts: WideRecoverLM())
    monkeypatch.setattr(editor.cv2, "CascadeClassifier", lambda *_a: ChestArtifactCascade())

    res = editor.analyze_framing_timeline(
        vid,
        [editor.KeepSegment(0.0, 1.8, 0.0, 1.8)],
        [],
        tmp_path,
        crop_mode="single_speaker",
        sample_fps=3.0,
    )
    assert all(res["face_present_samples"])
    assert all(cx < 0.26 for cx in res["cx_samples"])


def test_qc_rejects_jersey_badge_haar_false_positives(container, tmp_path, monkeypatch):
    import subprocess
    from clipflow.db.models import Clip
    from clipflow.core.hardware import detect_hardware

    ffmpeg = detect_hardware("auto").ffmpeg_path
    vid = tmp_path / "jersey_badge.mp4"
    vw = cv2.VideoWriter(str(vid), cv2.VideoWriter_fourcc(*"mp4v"), 12.0, (540, 960))
    frame = np.full((960, 540, 3), (180, 120, 40), dtype=np.uint8)
    for _ in range(18):
        vw.write(frame)
    vw.release()
    muxed = tmp_path / "jersey_badge_mux.mp4"
    subprocess.run(
        [
            ffmpeg, "-y", "-v", "error", "-i", str(vid),
            "-f", "lavfi", "-i", "sine=frequency=320:sample_rate=48000:duration=1.5",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(muxed),
        ],
        check=True,
    )
    src_id = container.ingestion.ingest_local_file(muxed, permission_verified=True)["source"]["id"]
    with container.db.session() as session:
        clip = Clip(
            source_id=src_id,
            title="Jersey QC",
            trim_start_sec=0.0,
            trim_end_sec=1.5,
            crop_mode="single_speaker",
            hook_style="none",
            render_status="completed",
            output_video_path=str(muxed),
            style_overrides_json=json.dumps({"subtitle_style": "streamer_reaction"}),
        )
        session.add(clip)
        session.flush()
        cid = clip.id

    class TinyJerseyBadgeHaar:
        def empty(self):
            return False

        def detectMultiScale(self, gray, *_a, **_k):
            sh, sw = gray.shape[:2]
            return np.array([[int(sw * 0.05), int(sh * 0.69), int(sw * 0.17), int(sh * 0.098)]])

    monkeypatch.setattr("clipflow.services.qc.cv2.CascadeClassifier", lambda *_: TinyJerseyBadgeHaar())
    qc_res = container.qc.inspect_clip(cid)
    assert not any(i["code"] == "face_caption_overlap" for i in qc_res["issues"])


def test_extract_behind_subject_anchor_excludes_profanity_and_filler_exclamations():
    from clipflow.core.vox_graphics import extract_behind_subject_anchor

    bad_words = [
        {"word": "Alright", "start": 0.2, "end": 0.6},
        {"word": "shit!", "start": 1.2, "end": 1.7},
        {"word": "yeah!", "start": 2.1, "end": 2.5},
        {"word": "dude!", "start": 3.0, "end": 3.4},
    ]
    assert extract_behind_subject_anchor(bad_words, 6.0) is None

    good_words = [
        {"word": "Wait", "start": 0.2, "end": 0.5},
        {"word": "Ronaldo!", "start": 1.5, "end": 2.2},
    ]
    ev = extract_behind_subject_anchor(good_words, 6.0)
    assert ev is not None
    assert ev.decision == "RONALDO"


def test_streamer_reaction_single_word_adds_scrim_on_bright_background():
    from clipflow.core.typography import render_editorial_subtitle_strip

    word = [{"word": "ALWAYS", "start": 0.0, "end": 0.6}]
    dark_bg_img, _ = render_editorial_subtitle_strip(
        540, 140, word, 0, "streamer_reaction", 56, "#F8FAFC", "#D4F44B",
        safe_left=32, safe_right=460, scale_factor=0.5, bg_luminance=60.0, auto_contrast=True,
    )
    bright_bg_img, _ = render_editorial_subtitle_strip(
        540, 140, word, 0, "streamer_reaction", 56, "#F8FAFC", "#D4F44B",
        safe_left=32, safe_right=460, scale_factor=0.5, bg_luminance=200.0, auto_contrast=True,
    )
    dark_arr = np.asarray(dark_bg_img)
    bright_arr = np.asarray(bright_bg_img)
    scrim_mask = (dark_arr[:, :, 3] == 0) & (bright_arr[:, :, 3] >= 80)
    assert int(scrim_mask.sum()) >= 2500
    assert int(bright_arr[scrim_mask][:, 0].max()) <= 20


def test_single_word_captions_add_scrim_on_bright_background_and_sample_center_band():
    from clipflow.core.typography import render_editorial_subtitle_strip, sample_region_luminance
    from clipflow.services.editor import _subtitle_luma_bounds

    word = [{"word": "dream", "start": 0.0, "end": 0.6}]
    for style in ("modern_podcast", "studio_podcast", "minimalist"):
        dark_img, _ = render_editorial_subtitle_strip(
            540, 140, word, 0, style, 56, "#F8FAFC", "#D4F44B",
            safe_left=32, safe_right=460, scale_factor=0.5, bg_luminance=60.0, auto_contrast=True,
        )
        bright_img, _ = render_editorial_subtitle_strip(
            540, 140, word, 0, style, 56, "#F8FAFC", "#D4F44B",
            safe_left=32, safe_right=460, scale_factor=0.5, bg_luminance=200.0, auto_contrast=True,
        )
        dark_arr = np.asarray(dark_img)
        bright_arr = np.asarray(bright_img)
        scrim_mask = (dark_arr[:, :, 3] == 0) & (bright_arr[:, :, 3] >= 80)
        assert int(scrim_mask.sum()) >= 1200, f"Expected dark scrim pill for {style} on bright bg"
        assert int(bright_arr[scrim_mask][:, 0].max()) <= 20

    # Center white suit flanked by black stage wings must not be diluted below threshold
    canvas = np.zeros((960, 540, 3), dtype=np.uint8)
    canvas[650:790, 190:350] = (230, 230, 230)
    full_mean = sample_region_luminance(canvas, 650, 790, 32, 508)
    ly0, ly1, lx0, lx1 = _subtitle_luma_bounds(650, 790, 32, 508, is_single_word=True)
    center_mean = sample_region_luminance(canvas, ly0, ly1, lx0, lx1)
    assert full_mean < 120.0
    assert center_mean >= 158.0


def test_qc_does_not_falsely_treat_single_speaker_dark_stage_as_dual_stack(container, tmp_path, monkeypatch):
    import subprocess
    from clipflow.core.hardware import detect_hardware
    from clipflow.db.models import Clip

    ffmpeg = detect_hardware().ffmpeg_path
    assert ffmpeg

    raw_mp4 = tmp_path / "dark_stage_single.mp4"
    vw = cv2.VideoWriter(str(raw_mp4), cv2.VideoWriter_fourcc(*"mp4v"), 12.0, (540, 960))
    frame = np.full((960, 540, 3), 8, dtype=np.uint8)
    frame[330:920, 170:370] = (210, 210, 210)
    for _ in range(18):
        vw.write(frame)
    vw.release()

    muxed_mp4 = tmp_path / "dark_stage_single_mux.mp4"
    subprocess.run(
        [
            ffmpeg, "-y", "-v", "error", "-i", str(raw_mp4),
            "-f", "lavfi", "-i", "sine=frequency=320:sample_rate=48000:duration=1.5",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(muxed_mp4),
        ],
        check=True,
    )
    ing = container.ingestion.ingest_local_file(muxed_mp4, permission_verified=True)
    clip = container.editor.create_clip_from_moment(
        source_id=ing["source"]["id"],
        title="Dark Stage Single",
        trim_start_sec=0.0,
        trim_end_sec=1.5,
        crop_mode="single_speaker",
        hook_style="none",
        style_overrides={"subtitle_style": "modern_podcast", "wide_framing_mode": "dual_stack"},
    )
    with container.db.session() as session:
        c_row = session.get(Clip, clip["id"])
        c_row.output_video_path = str(muxed_mp4)
        c_row.render_status = "completed"

    class _CenteredSpeakerHaar:
        def empty(self): return False
        def detectMultiScale(self, gray, *_a, **_k):
            sh, sw = gray.shape[:2]
            return np.array([[int(sw * 0.35), int(sh * 0.35), int(sw * 0.30), int(sh * 0.18)]])

    monkeypatch.setattr("clipflow.services.qc.cv2.CascadeClassifier", lambda *_: _CenteredSpeakerHaar())
    qc_res = container.qc.inspect_clip(clip["id"])
    assert not any(i["code"] == "face_caption_overlap" for i in qc_res["issues"])


def test_transcription_recovers_zero_duration_asr_boundary_word():
    from clipflow.services.transcription import _normalize_segments
    from clipflow.services.editor import compute_keep_segments

    raw = {
        "segments": [
            {
                "start": 42.816,
                "end": 46.377,
                "text": "can't my dream come true",
                "words": [
                    {"word": "can't", "start": 42.816, "end": 43.996, "probability": 0.72},
                    {"word": "my", "start": 43.996, "end": 43.996, "probability": 0.99},
                    {"word": "dream", "start": 43.996, "end": 44.576, "probability": 0.97},
                    {"word": "come", "start": 44.576, "end": 45.456, "probability": 0.99},
                    {"word": "true", "start": 45.456, "end": 46.377, "probability": 0.99},
                ],
            }
        ]
    }
    cleaned = _normalize_segments(raw)
    assert len(cleaned) == 1
    words = cleaned[0]["words"]
    assert [w["word"] for w in words] == ["can't", "my", "dream", "come", "true"]
    assert all(w["end"] > w["start"] for w in words)
    assert all(words[i]["end"] <= words[i + 1]["start"] for i in range(len(words) - 1))

    import inspect
    kwargs = {"remove_silence": False}
    sig = inspect.signature(compute_keep_segments).parameters
    if "strict_word_clock" in sig:
        kwargs["strict_word_clock"] = True
    if "strict_caption_display" in sig:
        kwargs["strict_caption_display"] = True
    _, strict_out = compute_keep_segments(words, None, 42.8, 46.4, **kwargs)
    assert [w["word"] for w in strict_out] == ["can't", "my", "dream", "come", "true"]


def test_analyze_framing_timeline_enables_4_3_recovery_and_vox_skips_while_subordinate_clauses(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from mediapipe.tasks.python import vision
    from clipflow.core.vox_graphics import plan_analytical_pillars
    from clipflow.services import editor

    vid = tmp_path / "archival_4_3.mp4"
    writer = cv2.VideoWriter(str(vid), cv2.VideoWriter_fourcc(*"mp4v"), 10.0, (960, 720))
    assert writer.isOpened()
    try:
        for _ in range(15):
            writer.write(np.full((720, 960, 3), 24, dtype=np.uint8))
    finally:
        writer.release()

    def _lm(cx: float):
        return [SimpleNamespace(x=cx + dx, y=0.32 + dy) for dx in (-0.05, 0.05) for dy in (-0.06, 0.06)]

    class FourThreeRecoverLM:
        def detect(self, mp_img):
            w = mp_img.numpy_view().shape[1]
            if w <= 500:
                return SimpleNamespace(face_landmarks=[], face_blendshapes=[])
            return SimpleNamespace(face_landmarks=[_lm(0.24)], face_blendshapes=[[]])
        def close(self):
            return None

    fake_task = tmp_path / "face_landmarker.task"
    fake_task.write_bytes(b"1" * 20000)
    monkeypatch.setattr(editor, "_ensure_mediapipe_model", lambda *_a, **_k: fake_task)
    monkeypatch.setattr(vision.FaceLandmarker, "create_from_options", staticmethod(lambda *_a, **_k: FourThreeRecoverLM()))

    tl = editor.analyze_framing_timeline(
        vid, [editor.KeepSegment(0.0, 1.4, 0.0, 1.4)], [], tmp_path, crop_mode="single_speaker",
    )
    assert all(abs(cx - 0.24) < 0.03 for cx in tl["cx_samples"])

    lyrical_words = [
        {"word": text, "start": round(i * 0.4, 3), "end": round(i * 0.4 + 0.3, 3)}
        for i, text in enumerate(
            "And while I can think, while I can walk, while I can stand, while I can talk.".split()
        )
    ]
    assert plan_analytical_pillars(lyrical_words, duration=10.0) == []




