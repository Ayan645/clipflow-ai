"""A forced transcript-sized boundary isn't evidence for the opposite spoken instruction."""
from dataclasses import replace
import json
from types import SimpleNamespace

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from clipflow.api import clips, moments, sources
from clipflow.db.models import SourceMedia, TranscriptSegment, MomentCandidate
from clipflow.services.moments import (
    MomentDetectionService, timed_sentences, resolve_sentence_ranges, chunk_transcript_windows,
)

PREFIX = "The foreman looked at the finished rotors and checked the bearings under the lamps beside the workshop after recording the readings every morning all week and explained that we should absolutely not"
CONTINUATION = "stop testing why the biggest mistakes happen when the rotor spins against the guide."
REVEAL = "The truth is the rotor guide can reveal mistakes which only appear when the rotor heats up."
TEXT = " ".join((PREFIX, CONTINUATION, REVEAL))


def _spread(text, start=0., step=.5):
    return [dict(word=w,start=start+i*step,end=start+(i+1)*step) for i,w in enumerate(text.split())]


def _fixture(*, negative='not', pause=0., tail=True):
    a=_spread(" ".join(PREFIX.split()[:-1]+[negative]))
    words=a+_spread(CONTINUATION,16.+pause)
    if tail:words+=_spread(REVEAL,23.+pause)
    return words


def _service():
    return MomentDetectionService(None, SimpleNamespace(local_sentence_model=None), None)


def _candidate_options(sentences, max_sec, min_sec=10, campaign=None):
    return _service()._analyze_local_heuristic(sentences,[],[],campaign,min_sec,max_sec,8)


@pytest.mark.parametrize('negation',['not','never','cannot',"don't","won’t","can't","DON’T","n't"])
def test_only_forced_internal_negation_edges_are_blocked(negation):
    s=timed_sentences(_fixture(negative=negation))
    # The historical grouping and persistent source-wide IDs do not change.
    assert [(x.segment_index,x.start_sec,x.end_sec) for x in s]==[(0,0.,16.),(1,16.,23.),(2,23.,31.5)]
    assert [x.text.split()[-1] for x in s]==[negation,'guide.','up.']
    assert [x.unsafe_cut_before for x in s]==[False,True,False]
    assert [x.unsafe_cut_after for x in s]==[True,False,False]
    c=_candidate_options(s,35)
    assert c and c[0]['start_sec']==0 and c[0]['end_sec']==31.5
    assert all(x['start_sec']!=16 and x['end_sec']!=16 for x in c)


@pytest.mark.parametrize(('word','pause'),[
    ('not.',0.),('never!',0.),('not',.65),('not',.8),('not',-.1),('always',0.),('नहीं',0.),('nahi',0.),
])
def test_ordinary_boundaries_and_uncertain_multilingual_or_overlap_abstain_from_guard(word,pause):
    s=timed_sentences(_fixture(negative=word,pause=pause))
    assert all(not (x.unsafe_cut_before or x.unsafe_cut_after) for x in s)
    # No score/rank changes when all flags are absent; both boundary options remain admissible.
    assert _candidate_options(s,35)==_candidate_options([replace(x,unsafe_cut_before=False,unsafe_cut_after=False) for x in s],35)
    assert len(_candidate_options(s,35))>0


def test_pause_just_below_natural_separator_remains_guarded():
    s=timed_sentences(_fixture(pause=.649))
    assert s[0].unsafe_cut_after and s[1].unsafe_cut_before


def test_short_sentences_and_end_of_source_do_not_claim_continuation():
    s=timed_sentences(_spread("Never. The note reads not. Continue with the rotor inspection."))
    assert len(s)==3 and all(not (x.unsafe_cut_before or x.unsafe_cut_after) for x in s)
    s=timed_sentences(_spread(PREFIX))
    assert len(s)==1 and not s[0].unsafe_cut_after


def test_saved_source_ids_keep_boundary_guard_across_chunk_window_edges():
    full=timed_sentences(_fixture())
    assert not _candidate_options(full[:1],20)
    assert not _candidate_options(full[1:],20)
    for window in chunk_transcript_windows(full,max_chars=100,overlap_sec=20):
        assert all(c['start_sec']!=16 and c['end_sec']!=16 for c in _candidate_options(window,35))


def test_forbidden_prefix_is_not_reintroduced_or_bypassed_by_an_unsafe_fragment():
    s=timed_sentences(_fixture())
    campaign=SimpleNamespace(title='Rotors',brand_name='',eligibility_requirements='',footage_rules='',
                             content_category='general',forbidden_words_json='["foreman"]')
    assert not _candidate_options(s,35,campaign=campaign)


def test_resolve_verbatim_candidate_ids_never_admit_the_detached_negation():
    s=timed_sentences(_fixture())
    def item(a,b):
        return SimpleNamespace(first_sentence_id=a,last_sentence_id=b,verbatim_opening_quote=s[a].text,
                               model_dump=lambda:{'first_sentence_id':a,'last_sentence_id':b})
    result=resolve_sentence_ranges([item(1,2),item(0,0),item(0,2)],s,10,35)
    assert len(result)==1
    (r,)=result
    assert (r['start_sec'],r['end_sec'])==(0.,31.5) and r['verbatim_passage']==TEXT
    assert resolve_sentence_ranges([item(0,2)],s,10,20)==[]


@pytest.mark.parametrize(('max_sec','separate_moment','expected'),[
    (35,False,(0.,31.5)),(24,False,(0.,23.)),(20,False,None),(20,True,(60.,72.)),
])
def test_actual_detect_then_create_never_turns_negative_instruction_into_positive(container,tmp_path,monkeypatch,max_sec,separate_moment,expected):
    words=_fixture()
    if separate_moment:
        # Independent complete 12-second scene, outside the first window's maximum.
        words += _spread("The potter moved the bowl onto the rotating table and placed the cloth beside the clay. The bowl was finally straight after the potter adjusted the wheel.",60.,.4)
        # Ensure exact authored endpoint, maintaining the observed surrounding gap.
        words[-1]['end']=72.
    monkeypatch.setattr(container.settings,'local_sentence_model',None)
    # Cache contains an explicit empty scene list; real source is not decoded.
    with container.db.session() as ss:
        source=SourceMedia(title='Original synthetic rotor workshop',managed_path=str(tmp_path/'unused.mp4'),
            file_sha256='a'*64,duration_sec=max(w['end'] for w in words),permission_verified=True,transcription_status='completed')
        ss.add(source);ss.flush(); sid=source.id
        ss.add(TranscriptSegment(source_id=sid,segment_index=0,start_sec=0.,end_sec=words[-1]['end'],
            text=' '.join(w['word'] for w in words),words_json=json.dumps(words)))
    (container.settings.scene_cache_dir/('a'*64+'.scenes.json')).write_text('[]')
    app=FastAPI();app.state.ctx=container
    for router in (sources.router,moments.router,clips.router):app.include_router(router)
    with TestClient(app) as c:
        response=c.post(f'/api/sources/{sid}/detect-moments',json=dict(min_duration_sec=10,max_duration_sec=max_sec,max_candidates=1,use_gemini=False,async_job=False))
        assert response.status_code==200,response.text
        result=response.json()
        assert result['analysis_method']=='local_heuristic'
        queried=c.get('/api/moments',params={'source_id':sid})
        assert queried.status_code==200,queried.text
        if expected is None:
            assert result['created_moment_ids']==[] and queried.json()==[]
            return
        [mid]=result['created_moment_ids'];[selected]=queried.json()
        assert selected['id']==mid
        assert (selected['start_sec'],selected['end_sec'])==expected
        passage=selected['verbatim_transcript']
        if expected[0]==0:
            assert 'absolutely not stop testing' in passage
            assert passage.startswith(PREFIX) and not selected['hook_line'].lower().startswith('stop testing')
            assert ('The truth is' in passage)==(max_sec>=35)
        else:assert passage.startswith('The potter moved')
        create=c.post('/api/clips',json=dict(source_id=sid,moment_id=mid,render_quality='draft',auto_render=False))
        assert create.status_code==201,create.text
        assert (create.json()['trim_start_sec'],create.json()['trim_end_sec'])==expected


@pytest.mark.parametrize(("clock", "ranges"), [
    ("segment_only", [(0., 16.), (16., 28.)]),
    ("normalized_interpolated", [(0., 16.), (16., 28.)]),
    ("measured_pause", [(0., 15.2), (16., 28.)]),
    ("measured_contiguous", []),
])
def test_detect_does_not_assume_an_unmeasured_pause(container, tmp_path, clock, ranges):
    # A complete negative answer and a new topic. A real pause may be missing
    # from the evenly spaced slots in a transcript with no word observations.
    from clipflow.services.transcription import _normalize_segments

    left = ("During the final inspection at the pottery class the instructors asked whether the third bowl "
            "needed to be glazed again and the apprentice replied that as far as he knew probably not").split()
    right = ("That evening the students finally discovered why the blue glaze looked different after firing "
             "and recorded the result in their shared notebook for tomorrow.").split()
    assert (len(left), len(right)) == (32, 24)
    text = " ".join(left + right)
    if clock == "segment_only":
        words = []
    elif clock == "normalized_interpolated":
        [normalized] = _normalize_segments({"segments": [{"start": 0., "end": 28., "text": text}]})
        words = normalized["words"]
        assert len(words) == 56 and all(w["timing_source"] == "interpolated" for w in words)
    else:
        end = 15.2 if clock == "measured_pause" else 16.
        words = [dict(word=w, start=i * end / 32, end=(i + 1) * end / 32) for i, w in enumerate(left)]
        words += _spread(" ".join(right), 16., .5)
    with container.db.session() as session:
        src = SourceMedia(title="Pottery workshop", managed_path=str(tmp_path / "unused.mp4"),
                          file_sha256="b" * 64, duration_sec=28., permission_verified=True,
                          transcription_status="completed")
        session.add(src)
        session.flush()
        sid = src.id
        session.add(TranscriptSegment(source_id=sid, segment_index=0, start_sec=0., end_sec=28.,
                                      text=text, words_json=json.dumps(words)))
    (container.settings.scene_cache_dir / ("b" * 64 + ".scenes.json")).write_text("[]")
    container.settings.local_sentence_model = None
    app = FastAPI()
    app.state.ctx = container
    for router in (sources.router, moments.router, clips.router):
        app.include_router(router)
    with TestClient(app) as client:
        result = client.post(f"/api/sources/{sid}/detect-moments",
                             json=dict(min_duration_sec=10, max_duration_sec=20, max_candidates=2,
                                       use_gemini=False, async_job=False))
        assert result.status_code == 200, result.text
        detected = result.json()
        assert detected["analysis_method"] == "local_heuristic"
        records = client.get("/api/moments", params={"source_id": sid}).json()
        assert set(detected["created_moment_ids"]) == {m["id"] for m in records}
        assert sorted((m["start_sec"], m["end_sec"]) for m in records) == ranges


@pytest.mark.parametrize(("which", "missing", "explicit_null", "guard"), [
    (0, "start", False, False), (31, "end", False, False), (32, "start", True, False),
    (9, "start", False, True),
])
def test_mixed_word_timing_does_not_invent_the_clock_at_a_forced_edge(which, missing, explicit_null, guard):
    from clipflow.services.moments import _flatten_words

    segments = []
    for i, original in enumerate(_fixture()):
        w = dict(original)
        if i == which:
            if explicit_null:
                w[missing] = None
            else:
                del w[missing]
        segments.append(SimpleNamespace(text=original["word"], start_sec=original["start"],
                                        end_sec=original["end"], words_json=json.dumps([w])))
    sentences = timed_sentences(_flatten_words(segments))
    assert sentences[0].end_sec == sentences[1].start_sec == 16.
    assert sentences[0].unsafe_cut_after is guard and sentences[1].unsafe_cut_before is guard
