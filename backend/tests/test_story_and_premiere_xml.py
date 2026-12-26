"""Tests for story-first planning (`pocketmagpie`-inspired) and Premiere XML v5 export (`rushes`-inspired)."""

import json
from pathlib import Path
import xml.etree.ElementTree as ET

from fastapi.testclient import TestClient
import pytest

from clipflow.config import Settings
from clipflow.core.premiere_xml import edl_dict_to_xmeml, fps_rational, parse_xmeml_roundtrip
from clipflow.db.models import Clip, SourceMedia, TranscriptSegment
from clipflow.main import create_app
from clipflow.core.story_planner import (
    FootageEvidencePackage,
    ShotEvidence,
    concept_to_validated_edl,
    generate_narrative_concepts,
)


def _sample_pkg(rights_cleared: bool = True) -> FootageEvidencePackage:
    return FootageEvidencePackage(
        source_path="/media/sample_film.mp4",
        duration_sec=20.0,
        width=1920,
        height=1080,
        fps=29.97,
        has_audio=True,
        rights_cleared=rights_cleared,
        shots=[
            ShotEvidence(1, 0.0, 5.0, 5.0, 42.0, 2.0, 120.0, "Quiet intro"),
            ShotEvidence(2, 5.0, 9.0, 4.0, 55.0, 14.5, 420.0, "Big action beat"),
            ShotEvidence(3, 9.0, 14.0, 5.0, 48.0, 6.2, 260.0, "Reaction pause"),
            ShotEvidence(4, 14.0, 20.0, 6.0, 38.0, 9.1, 310.0, "Closing payoff"),
        ],
    )


def test_story_planner_builds_two_distinct_concepts_and_blocks_restricted_source():
    pkg = _sample_pkg()
    concepts = generate_narrative_concepts(pkg)
    assert len(concepts) == 2
    assert concepts[0].concept_id != concepts[1].concept_id
    # Hook-led opens on highest motion shot (#2); setup-payoff opens chronologically (#1).
    assert concepts[0].segments[0]["shot_id"] == 2
    assert concepts[1].segments[0]["shot_id"] == 1
    assert all(c.caption_mode == "single_word" for c in concepts)

    edl = concept_to_validated_edl(pkg, concepts[0])
    assert edl["rights_cleared"] is True and len(edl["pieces"]) == 4

    with pytest.raises(PermissionError):
        concept_to_validated_edl(_sample_pkg(rights_cleared=False), concepts[0])


@pytest.mark.parametrize(
    "fps,expected_tb,expected_ntsc",
    [(25.0, "25", "FALSE"), (30.0, "30", "FALSE"), (29.97, "30", "TRUE")],
)
def test_premiere_xmeml_rates_tracks_keyframes_relink_and_srt(fps, expected_tb, expected_ntsc):
    pkg = _sample_pkg()
    pkg.fps = fps
    concept = generate_narrative_concepts(pkg)[0]
    edl = concept_to_validated_edl(pkg, concept)
    xml_str, srt_str = edl_dict_to_xmeml(
        edl,
        music_path="/media/score.wav",
        sfx_cues=[{"name": "impact", "path": "/media/impact.wav", "t": 0.05, "dur_sec": 0.5, "gain_db": -12.0}],
        captions=[{"word": "WAIT", "start": 0.1, "end": 0.4}, {"word": "FOR", "start": 0.45, "end": 0.7}],
        relative_urls={"/media/sample_film.mp4": "media/sample_film.mp4"},
    )
    root = ET.fromstring(xml_str.split("<!DOCTYPE xmeml>\n")[-1])
    assert root.tag == "xmeml" and root.attrib["version"] == "5"
    rate = root.find("./sequence/rate")
    assert rate.findtext("timebase") == expected_tb
    assert rate.findtext("ntsc") == expected_ntsc

    v_tracks = root.findall("./sequence/media/video/track")
    a_tracks = root.findall("./sequence/media/audio/track")
    assert len(v_tracks) == 1 and v_tracks[0].findtext("name") == "V1 cut"
    assert [t.findtext("name") for t in a_tracks] == ["A1 voice", "A2 music", "A3 SFX"]

    # Relative relink path preserved for offline media!
    pathurl = root.find(".//file/pathurl").text
    assert pathurl == "media/sample_film.mp4"
    # Keyframed Basic Motion & Audio Levels present
    assert "<effectid>basic</effectid>" in xml_str
    assert "<effectid>audiolevels</effectid>" in xml_str
    # SRT sidecar valid
    assert "00:00:00,100 --> 00:00:00,400\nWAIT" in srt_str

    # Restricted source must be refused
    edl_restricted = dict(edl, rights_cleared=False, restricted_reason="campaign embargo")
    with pytest.raises(PermissionError):
        edl_dict_to_xmeml(edl_restricted)

    # Roundtrip parser verifies exact timing, frame rate, tracks, keyframes, and relative URLs.
    rt = parse_xmeml_roundtrip(xml_str)
    assert rt["timebase"] == int(expected_tb)
    assert rt["ntsc"] == (expected_ntsc == "TRUE")
    assert [t["name"] for t in rt["tracks"]] == ["V1 cut", "A1 voice", "A2 music", "A3 SFX"]
    hook_clip = rt["tracks"][0]["clips"][0]
    assert hook_clip["pathurl"] == "media/sample_film.mp4"
    assert hook_clip["effects"][0]["effectid"] == "basic"
    assert hook_clip["effects"][0]["keyframes"] == 4
    assert rt["tracks"][2]["clips"][0]["effects"][0]["effectid"] == "audiolevels"


def test_clip_export_xml_endpoint_enforces_rights_and_returns_srt(tmp_path: Path):
    settings = Settings(data_dir=tmp_path / "data", gemini_api_key=None)
    app = create_app(settings, start_worker=False, use_keyring=False)
    with TestClient(app, base_url="http://127.0.0.1") as client:
        ctx = app.state.ctx
        with ctx.db.session() as session:
            src_ok = SourceMedia(
                title="Cleared clip",
                managed_path=str(tmp_path / "cleared.mp4"),
                file_sha256="a" * 64,
                duration_sec=20.0,
                fps=29.97,
                permission_verified=True,
            )
            src_blocked = SourceMedia(
                title="Restricted clip",
                managed_path=str(tmp_path / "blocked.mp4"),
                file_sha256="b" * 64,
                duration_sec=20.0,
                fps=30.0,
                permission_verified=False,
            )
            session.add_all([src_ok, src_blocked])
            session.flush()
            session.add(
                TranscriptSegment(
                    source_id=src_ok.id,
                    segment_index=0,
                    start_sec=0.0,
                    end_sec=4.0,
                    text="WAIT FOR IT",
                    words_json=json.dumps([{"word": "WAIT", "start": 0.2, "end": 0.5}, {"word": "NOW", "start": 0.6, "end": 0.9}]),
                )
            )
            clip_ok = Clip(source_id=src_ok.id, title="Hook Cut", trim_start_sec=0.0, trim_end_sec=5.0)
            clip_blocked = Clip(source_id=src_blocked.id, title="Blocked Cut", trim_start_sec=0.0, trim_end_sec=5.0)
            session.add_all([clip_ok, clip_blocked])
            session.commit()
            ok_id, blocked_id = clip_ok.id, clip_blocked.id

        r_xml = client.get(f"/api/clips/{ok_id}/export-xml?relative_media=true")
        assert r_xml.status_code == 200
        assert "application/xml" in r_xml.headers["content-type"]
        rt = parse_xmeml_roundtrip(r_xml.text)
        assert rt["timebase"] == 30 and rt["ntsc"] is True
        assert rt["tracks"][0]["clips"][0]["pathurl"] == "media/cleared.mp4"

        r_srt = client.get(f"/api/clips/{ok_id}/export-xml?format=srt")
        assert r_srt.status_code == 200
        assert "00:00:00,200 --> 00:00:00,500\nWAIT" in r_srt.text

        r_403 = client.get(f"/api/clips/{blocked_id}/export-xml")
        assert r_403.status_code == 403

        r_400 = client.get(f"/api/clips/{ok_id}/export-xml?format=edl")
        assert r_400.status_code == 400
