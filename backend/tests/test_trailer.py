import subprocess

import numpy as np
import pytest

from clipflow.core.graphics_timeline import GraphicsTimeline
from clipflow.services.ingestion import probe_media
from clipflow.services.trailer import music_accents


def test_music_accents_detect_synthetic_pulses():
    rate = 16000
    samples = np.zeros(3 * rate)
    pulse = np.sin(2 * np.pi * np.arange(640) / 80) * np.hanning(640)
    for second in (0.6, 1.5, 2.6):
        samples[round(second * rate):round(second * rate) + len(pulse)] = pulse
    accents = music_accents(samples, rate)
    assert len(accents) == 3
    assert accents == pytest.approx([0.6, 1.5, 2.6], abs=0.05)
    assert music_accents(np.zeros_like(samples), rate) == []


def test_sequence_trim_preserves_playback_order():
    timeline = GraphicsTimeline(
        assembly_mode="sequence", source_ranges=[(8, 10), (1, 3)], plate_duration_sec=4,
        captions_override=[],
    )
    assert timeline.edit("Keep 1 to 3 seconds").source_ranges == [(9, 10), (1, 2)]
    with pytest.raises(ValueError):
        timeline.studio_patch()


def test_trailer_route_mixes_and_renders_out_of_order(client, sample_video_path, tmp_path):
    response = client.post("/api/sources/ingest-local", json={
        "file_path": str(sample_video_path), "permission_verified": True, "auto_transcribe": False,
    })
    assert response.status_code == 201, response.text
    source_id = response.json()["source"]["id"]
    route = f"/api/sources/{source_id}"
    request = {
        "concept": "Red first, then blue",
        "shots": [{"start_sec": 4, "end_sec": 6, "reason": "Red"},
                  {"start_sec": 0.5, "end_sec": 2.5, "reason": "Blue"}],
        "music_source_id": source_id,
        "music": {"at": 0, "start_sec": 1, "end_sec": 5, "gain_db": -7, "reason": "Bed"},
        "dialogue": [{"at": 0.2, "start_sec": 4.2, "end_sec": 5.25, "reason": "Dialogue"}],
        "source_sound": [{"at": 3.2, "start_sec": 4.5, "end_sec": 5.15, "gain_db": 0,
                          "music_duck_db": 10, "reason": "Let the room briefly come forward"}],
        "titles": [{"at": 2.3, "duration": 1.35, "text": "A new chapter",
                    "placement": "lower_left", "reason": "Leave the subject's space clear"}],
        "sound_effects": [{"at": 2, "kind": "impact", "reason": "Cut accent"}],
        "exposure": [{"at": 2, "reason": "Cut accent"}],
    }
    plan = client.post(f"{route}/trailer-plan", json=request)
    assert plan.status_code == 200, plan.text
    timeline = plan.json()["timeline"]
    assert timeline["source_ranges"] == [[4, 6], [0.5, 2.5]]
    assert any(event["decision"] == "Source ambience or practical effect" and event["start"] == 3.2
               for event in timeline["editorial_events"])
    response = client.post(f"{route}/trailer-render", json=request)
    assert response.status_code == 200, response.text[:900]
    output = tmp_path / "trailer.mp4"
    output.write_bytes(response.content)
    probe = probe_media(output)
    assert (probe.width, probe.height, probe.has_audio) == (960, 540, True)
    assert probe.duration_sec == pytest.approx(4, abs=0.06)
    for second, red_frame in [(1.2, True), (2.15, False)]:
        r, _, b = subprocess.check_output([
            "ffmpeg", "-v", "error", "-ss", str(second), "-i", str(output),
            "-frames:v", "1", "-vf", "scale=1:1,format=rgb24", "-f", "rawvideo", "-",
        ])
        assert (r > b) == red_frame
    # At the title's hold, warm ivory glyphs must exist on the otherwise dark blue plate.
    pixels = subprocess.check_output([
        "ffmpeg", "-v", "error", "-ss", "3.1", "-i", str(output),
        "-frames:v", "1", "-pix_fmt", "rgb24", "-f", "rawvideo", "-",
    ])
    rgb = np.frombuffer(pixels, dtype=np.uint8).reshape(540, 960, 3)
    ivory = (rgb[:, :, 0] > 190) & (rgb[:, :, 1] > 160) & (rgb[:, :, 2] > 130)
    assert np.count_nonzero(ivory[:, :480]) > 500
    assert np.count_nonzero(ivory[:, 480:]) == 0

    # The fixture's 554 Hz dialogue must remain above its 440 Hz music bed.
    raw = subprocess.check_output([
        "ffmpeg", "-v", "error", "-ss", "0.32", "-i", str(output),
        "-t", "0.20", "-ac", "1", "-ar", "16000", "-f", "f32le", "-",
    ])
    samples = np.frombuffer(raw, dtype="<f4")
    frequencies = abs(np.fft.rfft(samples * np.hanning(len(samples))))
    assert frequencies[108:114].max() > 3 * frequencies[86:91].max() > 0.01

    # After the dialogue ends, the independently timed source sound brings in
    # the higher tone again over the held music bed.
    raw = subprocess.check_output([
        "ffmpeg", "-v", "error", "-ss", "3.42", "-i", str(output),
        "-t", "0.20", "-ac", "1", "-ar", "16000", "-f", "f32le", "-",
    ])
    samples = np.frombuffer(raw, dtype="<f4")
    frequencies = abs(np.fft.rfft(samples * np.hanning(len(samples))))
    assert frequencies[108:114].max() > 0.2


def test_score_break_preserves_quiet_and_returns_on_output_clock(client, sample_video_path, tmp_path):
    response = client.post("/api/sources/ingest-local", json={
        "file_path": str(sample_video_path), "permission_verified": True, "auto_transcribe": False,
    })
    source_id = response.json()["source"]["id"]
    route = f"/api/sources/{source_id}"
    request = {
        "concept": "Pause before the response",
        "shots": [{"start_sec": 0, "end_sec": 1.5, "reason": "Question"},
                  {"start_sec": 4, "end_sec": 6, "reason": "Answer"}],
        "side_panels": [
            {"at": 0.2, "start_sec": 4, "duration": 1, "center_x": 0.25,
             "side": "left", "reason": "First response"},
            {"at": 0.6, "start_sec": 5, "duration": 0.6,
             "side": "right", "reason": "Second response"},
        ],
        "music_source_id": source_id,
        "music": {"at": 0, "start_sec": 0.1, "end_sec": 1.1, "reason": "Lead"},
        "music_returns": [{"at": 2, "start_sec": 4, "end_sec": 5.5, "fade_in_sec": 0.01,
                           "reason": "Downbeat after pause"}],
        "titles": [{"at": 1.75, "duration": 1.7, "style": "marquee", "text": "A FILM BY\nTHE PLAYERS",
                    "reason": "Return with the credit"}],
        "midtone_gamma": 1.12,
    }
    plan = client.post(f"{route}/trailer-plan", json=request)
    assert plan.status_code == 200, plan.text
    events = plan.json()["timeline"]["editorial_events"]
    assert [(e["start"], e["end"]) for e in events if e["kind"] == "sound"] == [(0, 1), (2, 3.5)]
    assert any(e["kind"] == "color" and e["payload"]["gamma"] == 1.12 for e in events)
    assert [e["payload"]["side"] for e in events if "side" in e["payload"]] == ["left", "right"]
    response = client.post(f"{route}/trailer-render", json=request)
    assert response.status_code == 200, response.text[:500]
    output = tmp_path / "pause.mp4"
    output.write_bytes(response.content)
    # Both red portraits must cut in independently over the blue plate and clear together.
    pixels = np.frombuffer(subprocess.check_output([
        "ffmpeg", "-v", "error", "-i", str(output), "-frames:v", "42",
        "-vf", "scale=30:18,format=rgb24", "-f", "rawvideo", "-",
    ]), dtype=np.uint8).reshape(42, 18, 30, 3)
    red = pixels[:, 9, :, 0] > pixels[:, 9, :, 2]
    assert np.array_equal(np.flatnonzero(red[:, 4]), np.arange(6, 36))
    assert not red[:, 15].any()
    assert np.array_equal(np.flatnonzero(red[:, 25]), np.arange(18, 36))
    for invalid in ({"start_sec": 6.8}, {"at": 3.3}, {"side": "left"}):
        left, right = request["side_panels"]
        bad = {**request, "side_panels": [left, {**right, **invalid}]}
        assert client.post(f"{route}/trailer-plan", json=bad).status_code in (400, 422)
    # The two rows must arrive separately. Neither can touch the edges of the frame.
    for second, lower_visible in [(2.0, False), (2.6, True)]:
        frame = np.frombuffer(subprocess.check_output([
            "ffmpeg", "-v", "error", "-ss", str(second), "-i", str(output), "-frames:v", "1",
            "-pix_fmt", "rgb24", "-f", "rawvideo", "-",
        ]), dtype=np.uint8).reshape(540, 960, 3)
        lettering = (frame[:, :, 0] > 200) & (frame[:, :, 1] > 150)
        assert lettering[180:236].sum() > 300
        assert bool(lettering[247:360].sum() > 3000) == lower_visible
        assert not lettering[:, :80].any() and not lettering[:, -80:].any()
    pcm = np.frombuffer(subprocess.check_output([
        "ffmpeg", "-v", "error", "-i", str(output), "-ac", "1", "-ar", "16000", "-f", "f32le", "-",
    ]), dtype="<f4")
    assert abs(pcm[18000:30000]).max() < 0.001
    assert abs(pcm[32320:33000]).max() > 0.05
    for start, hz in [(0.25, 440), (2.25, 554)]:
        window = pcm[int(start * 16000):int(start * 16000) + 8000]
        assert np.argmax(abs(np.fft.rfft(window))) * 2 == hz
    for invalid in ({"at": 0.5}, {"start_sec": 6.5, "end_sec": 8}, {"at": 3}):
        bad = {**request, "music_returns": [{**request["music_returns"][0], **invalid}]}
        assert client.post(f"{route}/trailer-plan", json=bad).status_code in (400, 422)


def test_encoded_transition_windows_and_overlapping_stereo_effects(client, sample_video_path, tmp_path):
    result = client.post("/api/sources/ingest-local", json={
        "file_path": str(sample_video_path), "permission_verified": True, "auto_transcribe": False,
    })
    source_id = result.json()["source"]["id"]
    route = f"/api/sources/{source_id}/trailer"
    request = {
        "concept": "Two sides of a splice",
        "shots": [{"start_sec": .5, "end_sec": 2.5, "reason": "Blue"},
                  {"start_sec": 4, "end_sec": 6, "reason": "Red"}],
        "music_source_id": source_id,
        "music": {"at": 0, "start_sec": 1.8, "end_sec": 3.0, "reason": "Quiet bed"},
        "optical_effects": [
            {"at": .4, "duration": .6, "kind": "light_leak", "reason": "Exposure"},
            {"at": 1.7, "duration": .6, "kind": "gate", "reason": "Roll into the next frame"},
        ],
        "sound_effects": [
            {"at": 1.95, "kind": "projector", "pan": -1, "reason": "Motor"},
            {"at": 2.1, "kind": "shutter", "pan": 1, "reason": "Shutter"},
        ],
    }
    invalid = {**request, "optical_effects": request["optical_effects"] * 2}
    assert client.post(route + "-plan", json=invalid).status_code in (400, 422)
    response = client.post(route + "-render", json=request)
    assert response.status_code == 200, response.text[:500]
    movie = tmp_path / "optics.mp4"
    movie.write_bytes(response.content)
    rgb = np.frombuffer(subprocess.check_output([
        "ffmpeg", "-v", "error", "-i", str(movie), "-vf", "scale=48:28,format=rgb24",
        "-f", "rawvideo", "-",
    ]), dtype=np.uint8).reshape(-1, 28, 48, 3)
    assert len(rgb) == 120
    # An exposed image appears only inside the planned window, then blue returns.
    assert rgb[21, :, :, 0].mean() > rgb[5, :, :, 0].mean() + 30
    assert np.abs(rgb[5].astype(float) - rgb[38]).mean() < 4
    # Actual outgoing and incoming frames share the screen during the mechanical pull.
    assert rgb[59, 3, 20, 2] > rgb[59, 3, 20, 0]
    assert rgb[59, -3, 20, 0] > rgb[59, -3, 20, 2]
    assert rgb[80, :, :, 0].mean() > 100
    stereo = np.frombuffer(subprocess.check_output([
        "ffmpeg", "-v", "error", "-i", str(movie), "-ar", "48000", "-ac", "2", "-f", "f32le", "-",
    ]), dtype="<f4").reshape(-1, 2)
    assert abs(stereo[48000:90000]).max() < .001
    peak = abs(stereo[101000:110000]).max(axis=0)
    assert np.all(peak > .02)
    tail = abs(stereo[120000:140000]).max(axis=0)
    assert tail[0] > .03 and tail[1] < .005


def test_percussion_onset_preserves_rest_and_finds_bright_attack():
    from clipflow.services.trailer import _percussion_onset

    t = np.arange(16000) / 16000
    samples = .2 * np.sin(2*np.pi*240*t)
    assert _percussion_onset(samples, .5) is None
    samples[8320:8600] += np.random.default_rng(4).normal(0, .18, 280)
    assert _percussion_onset(samples, .5) == pytest.approx(.52, abs=.015)


def test_four_drums_match_four_picture_cuts(client, sample_video_path, tmp_path):
    media = client.post("/api/sources/ingest-local", json={
        "file_path": str(sample_video_path), "permission_verified": True, "auto_transcribe": False,
    }).json()["source"]["id"]
    route = f"/api/sources/{media}/trailer"
    shots = [{"start_sec": 0, "end_sec": 1, "reason": "Hold"}]
    for start in (4, 1, 4, 1):
        shots.append({"start_sec": start, "end_sec": start+.3, "beat_hit_db": -8, "reason": "Strike"})
    shots.append({"start_sec": 4, "end_sec": 5, "reason": "Resolve"})
    request = {"concept": "Four cuts after the hold", "shots": shots, "music_source_id": media,
               "music": {"at": 0, "start_sec": 1.8, "end_sec": 3.0, "reason": "Silent fixture"}}
    plan = client.post(route+"-plan", json=request)
    assert plan.status_code == 200, plan.text
    events = plan.json()["timeline"]["editorial_events"]
    times = [e["start"] for e in events if e["decision"] == "Cut-synchronized drum"]
    assert times == pytest.approx([1, 1.3, 1.6, 1.9])
    rendered = client.post(route+"-render", json=request)
    assert rendered.status_code == 200, rendered.text[:400]
    path = tmp_path/"hits.mp4"
    path.write_bytes(rendered.content)
    rgb = np.frombuffer(subprocess.check_output([
        "ffmpeg", "-v", "error", "-i", str(path), "-vf", "scale=2:2,format=rgb24",
        "-f", "rawvideo", "-",
    ]), dtype=np.uint8).reshape(-1, 2, 2, 3)
    red = rgb[:, 0, 0, 0] > rgb[:, 0, 0, 2]
    assert (np.flatnonzero(np.diff(red))+1).tolist() == [30, 39, 48, 57, 66]
    pcm = np.frombuffer(subprocess.check_output([
        "ffmpeg", "-v", "error", "-i", str(path), "-ac", "1", "-ar", "48000", "-f", "f32le", "-",
    ]), dtype="<f4")
    for t in times:
        sample = round(t*48000)
        assert abs(pcm[sample-1200:sample-200]).max() < .002
        assert abs(pcm[sample:sample+800]).max() > .1
    shots[1].pop("beat_hit_db")
    assert client.post(route+"-plan", json=request).status_code in (400, 422)
