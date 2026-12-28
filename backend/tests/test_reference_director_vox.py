from __future__ import annotations

import json
from pathlib import Path
import subprocess

from fastapi.testclient import TestClient

from clipflow.config import Settings
from clipflow.core.podcast_director import plan_podcast_camera_shots
from clipflow.core.reference_dna import analyze_reference_video
from clipflow.core.typography import group_semantic_phrases, render_editorial_subtitle_strip
from clipflow.core.vox_graphics import plan_vox_callouts, render_vox_callout_overlay
from clipflow.db.models import TranscriptSegment
from clipflow.main import create_app
from clipflow.services.editor import KeepSegment


def _make_dual_podcast_fixture(path: Path, duration_sec: float = 6.0) -> None:
    # Left blue panel (speaker A) + Right amber panel (speaker B) + bottom dark banner strip
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"testsrc=size=1280x720:rate=24:duration={duration_sec}",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=340:sample_rate=44100:duration={duration_sec}",
            "-vf",
            "drawbox=x=0:y=590:w=1280:h=130:color=black@0.95:t=fill",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-shortest",
            str(path),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def test_single_word_caption_mode_and_vox_graphics(tmp_path: Path):
    words = [
        {"word": "How", "start": 0.0, "end": 0.3},
        {"word": "did", "start": 0.32, "end": 0.55},
        {"word": "it", "start": 0.6, "end": 0.78},
        {"word": "take", "start": 0.8, "end": 1.1},
        {"word": "21%", "start": 2.4, "end": 2.9},
        {"word": "LONGER?", "start": 3.0, "end": 3.6},
    ]
    cues = group_semantic_phrases(words, style="modern_podcast", caption_mode="single_word")
    assert len(cues) == 6
    assert all(len(c["words"]) == 1 for c in cues)

    img, _ = render_editorial_subtitle_strip(
        1080, 320, cues[5]["words"], 0, "modern_podcast", 68, "#FFFFFF", "#D4F44B",
        safe_left=64, safe_right=920,
    )
    assert img.size == (1080, 320)

    vox_events = plan_vox_callouts(words, out_duration=8.0, hook_duration_sec=1.5)
    assert any("21%" in ev.headline for ev in vox_events)
    if vox_events:
        card = render_vox_callout_overlay(1080, 1920, vox_events[0], t_out=vox_events[0].start_sec + 0.3)
        assert card is not None and card.size == (1080, 1920)


def test_reference_dna_banner_detection_and_api(tmp_path: Path):
    ref_mp4 = tmp_path / "ref_banner.mp4"
    _make_dual_podcast_fixture(ref_mp4, duration_sec=4.0)
    dna = analyze_reference_video(ref_mp4)
    assert dna["measured"]["persistent_lower_banner"]["detected"] is True
    assert dna["measured"]["persistent_lower_banner"]["banner_top_pct"] < 0.90
    assert len(dna["unknown_or_unrecoverable"]) >= 2

    app = create_app(
        settings=Settings(data_dir=tmp_path / "data", base_dir=Path(__file__).resolve().parents[2]),
        start_worker=False,
        use_keyring=False,
    )
    client = TestClient(app, base_url="http://127.0.0.1")
    resp = client.post(
        "/api/templates/analyze-reference",
        json={"file_path": str(ref_mp4), "save_as_template_name": "Ref DNA Test Preset"},
    )
    assert resp.status_code == 200, resp.text
    payload = resp.json()
    assert payload["saved_template"]["name"] == "Ref DNA Test Preset"
    assert payload["analysis"]["style_dna"]["caption_timing_mode"] == "unknown"

    # Verify smart podcast camera planner skips banner and yields structured shots
    keeps = [KeepSegment(src_start=0.0, src_end=4.0, out_start=0.0, out_end=4.0)]
    words = [
        {"word": "Hello", "start": 0.2, "end": 0.7},
        {"word": "world!", "start": 0.8, "end": 1.5},
        {"word": "Folder", "start": 2.1, "end": 2.7},
        {"word": "structure.", "start": 2.8, "end": 3.5},
    ]
    framing = {"cx_samples": [0.25]*12, "left_samples": [0.25]*12, "right_samples": [0.75]*12, "dual_speaker_ratio": 0.9, "dt": 0.33}
    plan = plan_podcast_camera_shots(ref_mp4, keeps, words, framing, crop_mode="auto_podcast_director", out_duration=4.0)
    assert plan["banner"]["detected"] is True
    assert plan["crop_bottom_limit"] == 1.0
    assert plan["shots"][0].shot_type == "wide_twoshot"
    assert len(plan["shots"]) >= 1


def test_fast_words_and_pause_have_exclusive_intervals():
    words = [
        {"word": "I", "start": .01, "end": .12},
        {"word": "do", "start": .06, "end": .09},
        {"word": "agree.", "start": .34, "end": .62},
    ]
    cues = group_semantic_phrases(words, style="studio_podcast")
    assert [(c["start"], c["end"]) for c in cues] == [(.01, .06), (.06, .09), (.34, .62)]
    assert all(c["end"] == c["words"][0]["end"] for c in cues)


def test_explanatory_diagram_protects_brand_strip():
    def transcript(text):
        return [dict(word=w, start=i*.5, end=i*.5+.3) for i,w in enumerate(text.split())]

    assert not plan_vox_callouts(transcript("the folder structure looks nice"), 8)
    events = plan_vox_callouts(transcript("put the entry into a folder for sharing"), 8)
    diagram, = events
    # "For sharing" describes a purpose, not an affirmative statement that
    # sharing is handled by folders. Keep the containment illustration and
    # its protected brand strip, but do not assert an unsupported claim.
    assert diagram.kind == "folder_diagram" and diagram.sharing_sec is None
    assert diagram.sharing_text is None
    img = render_vox_callout_overlay(540, 960, diagram, 4, protected_bottom=58)
    assert img is not None
    assert img.getchannel("A").crop((0,902,540,960)).getbbox() is None

    affirmative = transcript("put the entry into a folder. Sharing happens at the folder level.")
    explicit, = plan_vox_callouts(affirmative, 9)
    assert explicit.kind == "folder_diagram" and explicit.sharing_sec == affirmative[-1]["end"]
    assert explicit.sharing_text == "Sharing happens at the folder level"
    img = render_vox_callout_overlay(540, 960, explicit, explicit.sharing_sec + .2, protected_bottom=58)
    assert img is not None
    assert img.getchannel("A").crop((0,902,540,960)).getbbox() is None


def test_overlapping_or_silent_mouth_evidence_holds_both_guests(tmp_path):
    faces = [(.25,.3,.2,.09), (.75,.3,.2,.08)]
    keep = [KeepSegment(0,4,0,4)]
    for voiced, pair, expected in ((True, faces, "wide_twoshot"), (False, faces, "wide_twoshot"),
                                   (True, [faces[0], (.75,.3,.2,.01)], "left_closeup")):
        samples = [(i/3, voiced, pair) for i in range(12)]
        plan = plan_podcast_camera_shots(tmp_path/"fixture", keep, [], {"speaker_samples":samples}, out_duration=4)
        assert [s.shot_type for s in plan["shots"]] == [expected]


def test_sponsor_brief_preserves_requested_reads():
    from types import SimpleNamespace
    from clipflow.core.narrative import sponsor_requested
    assert sponsor_requested(SimpleNamespace(editing_rules="Include the sponsor read."))
    assert not sponsor_requested(SimpleNamespace(editing_rules="Do not include the sponsor read."))


def test_non_destructive_trim_remaps_camera_and_graphics():
    from clipflow.core.graphics_timeline import GraphicsTimeline
    parent = GraphicsTimeline(source_ranges=[(80,90)], plate_duration_sec=10, captions_override=[],
        editorial_events=[dict(kind="camera", start=1, end=8, decision="wide_twoshot", reason="Both guests speak")])
    revision = parent.edit("Keep 3 to 6 seconds")
    assert revision.source_ranges == [(83,86)]
    assert [(e.start,e.end) for e in revision.editorial_events] == [(0,3)]
    assert parent.editorial_events[0].start == 1


def test_narrative_evidence_fallback_and_highlight_ranking():
    from types import SimpleNamespace
    from clipflow.core.narrative import NarrativeEvidence, PROMO

    sents = [
        SimpleNamespace(text="So yeah, hang on a minute while we check the mic."),
        SimpleNamespace(text="Why do engineering teams waste time migrating folders manually?"),
        SimpleNamespace(text="Keeper handles folder structures and team sharing cleanly."),
        SimpleNamespace(text="Use our code for 20% off, sponsored by AdBrand today."),
    ]
    ev = NarrativeEvidence(sents, model=None)
    strong_adj, _ = ev.assess(1, 2)
    frag_adj, _ = ev.assess(0, 0)
    assert strong_adj > frag_adj
    assert PROMO.search(sents[3].text) is not None


def test_studio_podcast_autopilot_end_to_end_and_preview_frame(tmp_path: Path):
    src_mp4 = tmp_path / "podcast_autopilot_fixture.mp4"
    _make_dual_podcast_fixture(src_mp4, duration_sec=8.0)

    app = create_app(
        settings=Settings(
            data_dir=tmp_path / "data",
            base_dir=Path(__file__).resolve().parents[2],
            allow_paid_gemini=False,
        ),
        start_worker=False,
        use_keyring=False,
    )
    client = TestClient(app, base_url="http://127.0.0.1")

    tpls = client.get("/api/templates").json()
    assert any(t["name"] == "Studio Podcast" and t["subtitle_style"] == "studio_podcast" for t in tpls)

    camp = client.post(
        "/api/campaigns",
        json={
            "title": "Podcast Creator Clips India",
            "brand_name": "CreatorPod",
            "platform": "youtube_shorts",
            "content_category": "podcast",
            "cpm_usd": 4.0,
            "total_budget_usd": 2000.0,
            "creator_allowed_countries": ["IN", "GLOBAL"],
            "audience_allowed_countries": ["GLOBAL"],
            "min_clip_duration_sec": 4,
            "max_clip_duration_sec": 12,
        },
    ).json()

    ing = client.post(
        "/api/sources/ingest-local",
        json={"file_path": str(src_mp4), "permission_verified": True, "auto_transcribe": False},
    ).json()
    src_id = ing["source"]["id"]

    ctx = client.app.state.ctx
    ctx.ingestion.ensure_audio_cached(src_id)
    with ctx.db.session(immediate=True) as session:
        from clipflow.db.models import SourceMedia

        src = session.get(SourceMedia, src_id)
        src.transcription_status = "completed"
        src.language = "en"
        session.add_all([
            TranscriptSegment(
                source_id=src_id,
                segment_index=0,
                start_sec=0.3,
                end_sec=3.6,
                text="Why does Keeper handle shared team folders cleanly?",
                words_json=json.dumps([
                    {"word": "Why", "start": 0.3, "end": 0.8},
                    {"word": "does", "start": 0.8, "end": 1.2},
                    {"word": "Keeper", "start": 1.2, "end": 1.8},
                    {"word": "handle", "start": 1.8, "end": 2.4},
                    {"word": "folders?", "start": 2.4, "end": 3.6},
                ]),
            ),
            TranscriptSegment(
                source_id=src_id,
                segment_index=1,
                start_sec=3.8,
                end_sec=7.6,
                text="Putting an entry into a folder simplifies permissions for teams.",
                words_json=json.dumps([
                    {"word": "Putting", "start": 3.8, "end": 4.4},
                    {"word": "entry", "start": 4.4, "end": 5.0},
                    {"word": "into", "start": 5.0, "end": 5.5},
                    {"word": "a", "start": 5.5, "end": 5.8},
                    {"word": "folder", "start": 5.8, "end": 6.6},
                    {"word": "helps.", "start": 6.6, "end": 7.6},
                ]),
            ),
        ])

    prod = client.post(
        "/api/autopilot/produce",
        json={
            "campaign_id": camp["id"],
            "source_id": src_id,
            "top_n": 1,
            "preview_quality": "final",
            "use_gemini": False,
            "async_job": False,
        },
    )
    assert prod.status_code == 200, prod.text
    clip_id = prod.json()["clip_ids"][0]
    detail = client.get(f"/api/clips/{clip_id}").json()
    assert detail["crop_mode"] == "auto_podcast_director"
    assert detail["style_overrides"]["subtitle_style"] == "studio_podcast"
    assert Path(detail["output_video_path"]).exists()

    prev = client.post(
        f"/api/clips/{clip_id}/preview-frame",
        json={"time_sec": 1.4, "subtitle_style": "studio_podcast"},
    )
    assert prev.status_code == 200
    assert prev.content[:3] == b"\xff\xd8\xff"

    app_resp = client.post(
        f"/api/clips/{clip_id}/approve",
        json={"approved_by": "qa", "review_notes": "Verified Studio Podcast autopilot"},
    )
    assert app_resp.status_code == 200, app_resp.text
    exp = client.post(f"/api/clips/{clip_id}/export")
    assert exp.status_code == 200, exp.text
    assert Path(exp.json()["bundle_zip_path"]).exists()


def test_ronaldo_lab_tightened_categories_and_director_routing(container):
    from types import SimpleNamespace
    from clipflow.services.director import EditingDirector

    svc = container.moments
    segs = [
        SimpleNamespace(
            segment_index=0,
            start_sec=0.0,
            end_sec=26.0,
            text=(
                "How do you win another match at this level when people doubt what happened? "
                "The boss knows my heart and my family experienced difficult times."
            ),
            words_json="[]",
        )
    ]
    cands = svc._analyze_local_heuristic(segs, [0.2] * 52, [], None, min_dur=15, max_dur=45, max_candidates=3)
    assert cands
    assert all(c["category"] != "gaming" for c in cands)
    assert all(c["category"] != "streamer_reaction" for c in cands)

    director = EditingDirector()
    camp = SimpleNamespace(
        title="Sports Interview Clips",
        brand_name="Media",
        footage_rules="",
        editing_rules="",
        content_category="interview",
        overlay_logo_allowed=True,
        allow_broll=False,
        music_policy="",
    )
    moment = SimpleNamespace(
        category=cands[0]["category"],
        verbatim_transcript=segs[0].text,
        duration_sec=26.0,
        start_sec=0.0,
        end_sec=26.0,
        scene_boundaries_json="[]",
        hook_line="Doubt never stopped me",
        suggested_title="Facing doubt",
    )
    dec = director.direct_clip(campaign=camp, moment=moment, energy_bins=[0.2] * 60)
    assert dec.framing_mode == "auto_podcast_director"
    assert dec.subtitle_style in {"emotional_storytelling", "cinematic_editorial", "studio_podcast"}
    assert dec.effects.fade_transition_sec == 0.0


def test_ronaldo_lab_compose_podcast_wide_fallback_and_banner_safety(tmp_path: Path):
    import cv2
    import numpy as np
    from clipflow.core.podcast_canvas import apply_behind_subject_title, compose_podcast, shade_behind_glyphs
    from clipflow.core.podcast_director import PodcastShot
    from clipflow.core.reference_dna import detect_persistent_lower_banner

    # Compose must NOT crop onto closeup face coords when live speaker_samples is empty on a wide shot
    frame = np.zeros((360, 640, 3), dtype=np.uint8)
    frame[:, 40:140] = (40, 120, 220)   # left speaker area
    frame[:, 500:600] = (220, 120, 40)  # right speaker area
    plan = {
        "banner": {"detected": False, "banner_top_pct": 1.0},
        "face_centers": [(0.5, 0.4, 0.35)],
        "speaker_samples": [(1.0, False, [])],
    }
    shot = PodcastShot(0.0, 4.0, "single_closeup", 0.5, 1.0, 1.0, 1.0, "test")
    canvas = compose_podcast(frame, plan, shot, 270, 480, t_out=1.0)
    # Clean wide letterbox keeps both edge colors visible rather than blank black center crop
    assert int(canvas.max()) > 100

    # Moving/inconsistent horizontal edge across wide frames should NOT trigger persistent lower banner
    p_banner = tmp_path / "var_edge.mp4"
    vw = cv2.VideoWriter(str(p_banner), cv2.VideoWriter_fourcc(*"mp4v"), 5.0, (320, 180))
    for i in range(6):
        img = np.zeros((180, 320, 3), dtype=np.uint8)
        row = 135 + i * 6
        img[row:, :] = 200
        vw.write(img)
    vw.release()
    res = detect_persistent_lower_banner(p_banner, [0.1, 0.3, 0.6, 0.9])
    assert res["detected"] is False

    # Behind-subject depth title composite preserves canvas shape safely
    title = np.zeros((480, 270, 4), dtype=np.uint8)
    title[40:90, 50:220] = (240, 230, 200, 230)
    comp = apply_behind_subject_title(canvas, title)
    assert comp.shape == (480, 270, 3)

    # Localized shade_behind_glyphs reduces bright patch without failing
    white_shirt = np.full((480, 270, 3), 235, dtype=np.uint8)
    inv = np.full((60, 120, 4), 255, dtype=np.uint8)
    inv[:, :, 0] = 0
    shade_behind_glyphs(white_shirt, (75, 10, 120, inv), 300)
    assert int(white_shirt[320:340, 110:150].mean()) < 235


def test_ronaldo_lab_vox_quantitative_and_effects_fade_lift():
    import numpy as np
    from clipflow.core.effects import EffectsConfig, EffectsProcessor
    from clipflow.core.vox_graphics import plan_vox_callouts, render_vox_callout_overlay

    words = [
        {"word": "He", "start": 0.2, "end": 0.4},
        {"word": "got", "start": 0.5, "end": 0.8},
        {"word": "offered", "start": 1.0, "end": 1.4},
        {"word": "350", "start": 2.2, "end": 2.6},
        {"word": "million", "start": 2.6, "end": 3.0},
        {"word": "for", "start": 8.6, "end": 8.9},
        {"word": "two", "start": 9.0, "end": 9.3},
        {"word": "years.", "start": 9.3, "end": 9.8},
    ]
    evs = plan_vox_callouts(words, out_duration=14.0, hook_duration_sec=0.0)
    kinds = {ev.kind for ev in evs}
    assert "stat_bar" in kinds
    assert "timeline_node" in kinds
    for ev in evs:
        rgba = render_vox_callout_overlay(540, 960, ev, ev.start_sec + 0.5, scale_factor=0.5)
        assert rgba is not None and rgba.size == (540, 960)

    cfg = EffectsConfig(fade_transition_sec=0.5, film_burn_intensity=0.35)
    proc = EffectsProcessor(270, 480, 24.0, 6.0, cfg, beat_times=[2.0])
    src = np.full((480, 270, 3), 180, dtype=np.uint8)
    f0 = proc.apply_to_frame(src.copy(), 0, 0.0)
    assert float(f0.mean()) >= 110.0  # warm 0.68 opening lift instead of pitch-black 5%



def test_headline_mask_is_seekable_and_trim_preserves_motion_time():
    from clipflow.core.graphics_timeline import GraphicsTimeline
    from clipflow.core.motion_layers import editorial_headline, headline_event

    event = headline_event("Beyond the game", 2.6)
    timeline = GraphicsTimeline(plate_duration_sec=3, captions_override=[], editorial_events=[event])
    revision = timeline.edit("Keep 0.5 to 2 seconds")
    assert revision.editorial_events[0].motion_offset == .5
    args = (360, 640, 20, 308, 500)
    early = editorial_headline(event.decision, 0, event.end, *args)
    settled = editorial_headline(event.decision, 1, event.end, *args)
    assert early.getbbox()[2] < settled.getbbox()[2]
    assert editorial_headline(event.decision, 1, event.end, *args).tobytes() == settled.tobytes()
    assert settled.getbbox()[3] <= 500


def test_source_cut_blocks_stale_subject_evidence():
    from clipflow.core.podcast_canvas import _live_faces_at, lock_camera_composition

    left = [(.31,.35,.28,.1)]
    right = [(.69,.37,.31,.1)]
    plan = {"source_cuts":[1.0], "speaker_samples":[(.72,True,left),(1.16,True,right)]}
    lock_camera_composition(plan,[1.0], 2.0)
    assert _live_faces_at(plan,.99)[0][0] == .31
    assert _live_faces_at(plan,1.01)[0][0] == .69
    plan["speaker_samples"] = [(0.1, True, left), (.2, True, []), (.5, True, []), (.8, True, [])]
    lock_camera_composition(plan, [], 1)
    assert _live_faces_at(plan,.2) == []


def test_offer_graph_shows_only_spoken_terms_and_waits_for_duration():
    from clipflow.core.vox_graphics import plan_offer_terms

    def timed(text):
        return [dict(word=w,start=i*.2,end=i*.2+.1) for i,w in enumerate(text.split())]

    text = "an offer 350 million pounds to play football for two years in Saudi Arabia"
    offer = plan_offer_terms(timed(text), 9)
    assert (offer.headline,offer.sublabel) == ("£350m", "2 years")
    assert offer.start_sec < offer.sharing_sec < offer.end_sec
    assert plan_offer_terms(timed("some discussion of 350 million pounds many years ago"),9) is None


def test_offer_graphic_reveals_the_term_without_replacing_the_people():
    import numpy as np
    from clipflow.core.editorial_insert import blend_offer_support
    from clipflow.core.vox_graphics import VoxCalloutEvent

    canvas = np.full((640,360,3),(30,50,70),dtype=np.uint8)
    event = VoxCalloutEvent("offer_terms","£350m","2 years",1.,5.,3.)
    args = dict(safe_left=20,safe_right=308,safe_bottom=140,protected_bottom=20)
    before = blend_offer_support(canvas.copy(),event,2.,**args)
    after = blend_offer_support(canvas.copy(),event,4.,**args)
    assert np.array_equal(after[:416],canvas[:416])
    assert np.array_equal(after[500:],canvas[500:])
    assert np.array_equal(before[:,:205],after[:,:205])
    assert np.any(before[416:500,220:] != after[416:500,220:])
    assert np.array_equal(blend_offer_support(canvas.copy(),event,5.,**args),canvas)
