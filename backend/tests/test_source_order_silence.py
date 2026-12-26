"""A saved cut owns its clock. Scrambled source rows must not replay the middle of a fresh edit."""
from itertools import permutations
import json
import wave

from fastapi import FastAPI
from fastapi.testclient import TestClient
import numpy as np
import pytest

from clipflow.api.clips import router
from clipflow.db.models import Clip, EditingTemplate, SourceMedia, TranscriptSegment
from clipflow.services.editor import compute_keep_segments


WORDS = [dict(word=label, start=lo, end=hi) for label,lo,hi in (
    ("Set", .15, .55), ("Press", 2., 2.40), ("Release", 5.8, 6.2), ("Done.", 8.1, 8.5))]
ROW_ORDER = (2, 3, 0, 1)


def _wav(path):
    rate = 16000
    pcm = np.zeros(9 * rate, dtype="<i2")
    for i, w in enumerate(WORDS):
        a, b = round(w["start"] * rate), round(w["end"] * rate)
        t = np.arange(b-a) / rate
        pcm[a:b] = np.rint(6600 * np.sin(2*np.pi*(315+105*i)*t))
    with wave.open(str(path), "wb") as out:
        out.setparams((1, 2, rate, 0, "NONE", "not compressed"))
        out.writeframes(pcm.tobytes())
    return path


def _spans(keeps):
    return [(k.src_start, k.src_end) for k in keeps]


def _occurrences(keeps):
    return [round(sum(max(0., min(w["end"],k.src_end)-max(w["start"],k.src_start))
                     for k in keeps)/(w["end"]-w["start"]), 6) for w in WORDS]


def test_all_orders_match_chronological_edit(tmp_path):
    wav = _wav(tmp_path/"press.wav")
    expected = compute_keep_segments(WORDS, wav, 0, 9)
    assert expected[0][-1].out_end == pytest.approx(3.24)
    for permutation in permutations(WORDS):
        words = list(permutation)
        keeps, captions = compute_keep_segments(words, wav, 0, 9, source_time_gaps=True)
        assert (keeps, captions) == expected
        assert _occurrences(keeps) == [1., 1., 1., 1.]
        assert words == list(permutation)   # Never rewrite the caller's transcript.


def test_measured_quiet_overlap_is_protected_until_furthest_end(tmp_path):
    wav = _wav(tmp_path/"quiet.wav")
    # One low-level word is still in progress after the shorter interjection.
    nested = [dict(word="Hold", start=.15, end=4.7), WORDS[1], WORDS[2], WORDS[3]]
    safe, _ = compute_keep_segments(nested, wav, 0, 9, source_time_gaps=True)
    assert any(k.src_start <= .15 and k.src_end >= 4.7 for k in safe)
    assert len(safe) >= 2   # A genuinely eligible pause later still tightens.
    legacy, _ = compute_keep_segments(nested, wav, 0, 9)
    assert not any(k.src_start <= .15 and k.src_end >= 4.7 for k in legacy)


@pytest.mark.parametrize(("remove", "has_wav"), [(False, True), (True, False), (False, False)])
def test_unedited_and_unverified_clocks_unchanged(tmp_path,remove,has_wav):
    wav = _wav(tmp_path/"press.wav") if has_wav else None
    words = [WORDS[i] for i in ROW_ORDER]
    args=(words, wav, 1., 8.4)
    old=compute_keep_segments(*args, remove_silence=remove)
    assert compute_keep_segments(*args, remove_silence=remove, source_time_gaps=True) == old
    assert _spans(old[0]) == [(1.,8.4)]


def test_live_routes_preserve_legacy_and_authored_clock(container, tmp_path):
    wav = _wav(tmp_path/"press.wav")
    old, _ = compute_keep_segments([WORDS[i] for i in ROW_ORDER], wav, 0, 9)
    correct, _ = compute_keep_segments(WORDS, wav, 0, 9)
    assert old[-1].out_end == pytest.approx(13.55)
    assert _occurrences(old) == [1., 2., 2., 1.]
    with container.db.session() as session:
        src=SourceMedia(title="Synthetic press", managed_path=str(tmp_path/"unused.mp4"),
                        duration_sec=9, file_sha256="9"*64, audio_wav_path=str(wav))
        tpl=EditingTemplate(name="Blank timeline", subtitle_style="clean_caption", remove_silence=True,
                            min_silence_ms=750, silence_pad_ms=160, silence_threshold_db=-38.)
        session.add_all([src,tpl]); session.flush()
        source,template=src.id,tpl.id
        for row, index in enumerate(ROW_ORDER):
            w=WORDS[index]
            session.add(TranscriptSegment(source_id=src.id, segment_index=row, start_sec=w["start"],
                        end_sec=w["end"], text=w["word"], words_json=json.dumps([w])))
        legacy=Clip(source_id=src.id,template_id=tpl.id,title="Existing saved edit",remove_silence=True,
                    trim_start_sec=0.,trim_end_sec=9.)
        session.add(legacy); session.flush(); old_id=legacy.id
    app=FastAPI(); app.state.ctx=container; app.include_router(router)
    def getj(client,url):
        r=client.get(url); assert r.status_code == 200,r.text; return r.json()
    with TestClient(app) as client:
        created=client.post("/api/clips",json={"source_id":source,"template_id":template,"trim_start_sec":0,
                                    "trim_end_sec":9,"render_quality":"draft","auto_render":False})
        assert created.status_code == 201,created.text
        edited=created.json()
        assert edited["style_overrides"] is None and not edited["can_undo"]
        for cid, ref in [(edited["id"],correct),(old_id,old)]:
            url=f"/api/clips/{cid}"
            def clocks():
                # The previous malformed ranges are not a legal portable timeline.
                # Do not silently replace an existing cut's clock to mask that error.
                portable = client.get(url+"/graphics-timeline")
                wave_plan=getj(client,url+"/waveform")["keeps"]
                spans=[(k["src_start"],k["src_end"]) for k in wave_plan]
                if cid != old_id:
                    assert portable.status_code == 200, portable.text
                    assert [tuple(pair) for pair in portable.json()["source_ranges"]] == spans
                else:
                    assert portable.status_code == 422
                return spans
            assert clocks() == _spans(ref)
            # The editor made a manual output-time cue on the current clock.
            at=round(ref[-1].out_end-.42, 3)
            cues=[{"word":"Final.", "start":at, "end":round(at+.27,3)}]
            edit=client.patch(url,json={"captions_override":cues})
            assert edit.status_code == 200,edit.text
            assert getj(client,url)["captions_override"] == cues
            # Replacing style, spoofing an internal field, undoing and redoing it
            # must neither change that clock nor shift the user's output cue.
            spoof={"source_gap_clock":"source_union_v1"} if cid == old_id else {}
            style=client.patch(url,json={"style_overrides":{"_history":spoof,"subtitle_style":"bold"}})
            assert style.status_code == 200,style.text
            for action in (None,"undo","redo"):
                if action:
                    r=client.post(url+"/"+action); assert r.status_code==200,r.text
                assert clocks() == _spans(ref)
                detail=getj(client,url)
                assert [x["word"] for x in detail["source_words"]] == [WORDS[i]["word"] for i in ROW_ORDER]
                assert detail["captions_override"] == cues
                if cid != old_id:
                    assert getj(client,url+"/graphics-timeline")["captions_override"] == cues
                assert "_history" not in (detail["style_overrides"] or {})
