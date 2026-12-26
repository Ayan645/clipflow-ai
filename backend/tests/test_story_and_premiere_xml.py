"""Tests for story-first planning (`pocketmagpie`-inspired) and Premiere XML v5 export (`rushes`-inspired)."""

import xml.etree.ElementTree as ET

import pytest

from clipflow.core.premiere_xml import edl_dict_to_xmeml, fps_rational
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
