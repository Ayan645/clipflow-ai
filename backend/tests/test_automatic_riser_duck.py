"""Automatic risers must leave room for the original dialogue, not alter it."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import wave

import numpy as np
import pytest

from clipflow.db.models import Clip, SourceMedia
from clipflow.services import editor


class _AudioReady(Exception):
    """Stop at the real mixed PCM, before any video render."""


@pytest.fixture()
def mix(container, tmp_path, monkeypatch):
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        pytest.skip("FFmpeg is required for the native audio mix")
    rate = 48000
    n = 6 * rate
    t = np.arange(n) / rate
    # Original deterministic formant-like signal, not ASR or real speech.
    # A quiet sustained vowel-like section intersects an automatic riser,
    # followed by a clean gap and a separate line.
    voiced = (t >= 2.25) & (t < 3.63)
    after = (t >= 4.3) & (t < 5.2)
    formants = (np.sin(2 * np.pi * 180*t) + .45*np.sin(2*np.pi*720*t)
                + .20*np.sin(2*np.pi*1440*t))
    signal = (.045 * voiced * (1 + .2*np.sin(2*np.pi*6*t)) + .10*after) * formants
    sources = {}
    scene_file = tmp_path/"scenes.json"
    scene_file.write_text("[3.75]")
    for name, pcm in (("voice", signal), ("quiet", signal*after)):
        audio = tmp_path/f"{name}.wav"
        with wave.open(str(audio), "wb") as f:
            f.setparams((2, 2, rate, 0, "NONE", "not compressed"))
            f.writeframes(np.repeat(np.rint(pcm*32767).astype("<i2"),2).tobytes())
        with container.db.session() as session:
            row = SourceMedia(title=name, managed_path=str(audio),
                              file_sha256=hashlib.sha256(audio.read_bytes()).hexdigest(),
                              file_size_bytes=audio.stat().st_size, scene_cache_path=str(scene_file),
                              duration_sec=6.0, width=180, height=120, fps=24.0, has_audio=True)
            session.add(row);session.flush();sources[name]=row.id

    # This test isolates audio processing. No model/face analysis or picture
    # output is necessary, but the real editor's FFmpeg graph is executed.
    monkeypatch.setattr(editor, "analyze_active_speaker_centers", lambda *_a, **_kw: ([.5],1.0))
    actual_run = subprocess.run
    def render(name, *, enabled=True, structural=False, short=False):
        cfg = dict(sound_design_enabled=enabled, sfx_intensity=.3 if short else .65,
                   whoosh_on_cuts=short, film_burn_sfx=False, impact_on_hooks=False,
                   dialogue_enhance=False, ambient_bed_intensity=0)
        if structural:
            cfg.update(structural_sfx_only=True, structural_sfx_events=[
                dict(t=2.55,name="riser",gain_db=-20.3)])
        with container.db.session() as session:
            clip=Clip(source_id=sources[name], title="Original mix", trim_start_sec=0.,
                      trim_end_sec=6., crop_mode="center", hook_text="", hook_style="none",
                      remove_silence=False, style_overrides_json=json.dumps({
                          "sound_design":cfg,"film_burn_intensity":0}))
            session.add(clip);session.flush();cid=clip.id
        result={}
        def capture(cmd,*args,**kwargs):
            # Permit only the real audio construction; never encode a video.
            assert isinstance(cmd,list) and "[aout]" in cmd and Path(cmd[-1]).suffix==".wav"
            proc=actual_run(cmd,*args,**kwargs)
            assert proc.returncode==0, proc.stderr
            with wave.open(cmd[-1],"rb") as f:
                assert (f.getnframes(),f.getframerate(),f.getnchannels(),f.getsampwidth())==(n,rate,2,2)
                result["pcm"]=np.frombuffer(f.readframes(n),"<i2").reshape(-1,2).astype(np.int32)
            result["graph"]=cmd[cmd.index("-filter_complex")+1]
            raise _AudioReady
        with monkeypatch.context() as m:
            m.setattr(editor, "detect_hardware", lambda *_a: type("Caps",(),dict(
                ffmpeg_path=ffmpeg,cv_sample_fps=4,cv_analysis_width=320))())
            m.setattr(editor, "subprocess", type("Runner",(),{"run":staticmethod(capture)})())
            with pytest.raises(_AudioReady):
                container.editor.render_clip(cid,quality="draft")
        return result["pcm"],result["graph"]
    return render


def test_source_level_ducks_automatic_riser_but_not_authored_riser(mix):
    dry,_=mix("voice",enabled=False)
    automatic,graph=mix("voice")
    authored,authored_graph=mix("voice",structural=True)
    quiet,_=mix("quiet")
    quiet_dry,_=mix("quiet",enabled=False)
    quiet_authored,_=mix("quiet",structural=True)
    # Authored and automatic plans use the very same cue/clock/gain. The
    # actual source waveform is summed dry; only the generated cue is ducked.
    sl=slice(round(3.15*48000),round(3.60*48000))
    ref=np.linalg.norm((authored-dry)[sl])
    got=np.linalg.norm((automatic-dry)[sl])
    assert 0.27*ref < got < 0.65*ref
    assert np.array_equal(automatic[:round(2.55*48000)],authored[:round(2.55*48000)])
    assert np.array_equal(automatic[round(3.80*48000):],dry[round(3.80*48000):])
    assert np.array_equal(quiet,quiet_authored)
    assert np.any(quiet != quiet_dry)
    assert graph.count("[riser_key]")==2 and "[dlg_dry]" in graph
    assert "[riser_key]" not in authored_graph


def test_short_cut_accent_keeps_existing_graph(mix):
    auto,graph=mix("voice",short=True)
    dry,_=mix("voice",enabled=False,short=True)
    assert "[riser_key]" not in graph and "adelay=3460:" in graph
    assert np.any(auto != dry)
