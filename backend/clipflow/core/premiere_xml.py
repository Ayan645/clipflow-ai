"""Final Cut Pro 7 XML (`xmeml` version 5) exporter for Adobe Premiere Pro & DaVinci Resolve.

Adapted from Apache-2.0 `jordanallenlewis/rushes` (`src/rushes/nle.py`).
Features:
- Exact rational frame rates for 25, 30, and 29.97 (`30000/1001`, `ntsc=TRUE`) + 23.976/24/50/60.
- Separate V1 cut / V2 graphics video tracks and A1 voice / A2 music / A3 SFX audio tracks.
- Basic Motion Scale/Center keyframes and Audio Levels / Opacity fade keyframes.
- Caption SRT sidecar (Premiere Pro imports SRT separately rather than xmeml text clips).
- Relative `pathurl` support for missing-media relinking & packaging.
- Strict rejection of restricted / uncleared campaign sources.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from fractions import Fraction
import json
from pathlib import Path
from typing import Any
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape


def fps_rational(fps: float) -> Fraction:
    """Snap common broadcast/cinema float frame rates to exact rational numbers."""
    common = [
        (23.976, Fraction(24000, 1001)),
        (24.0, Fraction(24, 1)),
        (25.0, Fraction(25, 1)),
        (29.97, Fraction(30000, 1001)),
        (30.0, Fraction(30, 1)),
        (50.0, Fraction(50, 1)),
        (59.94, Fraction(60000, 1001)),
        (60.0, Fraction(60, 1)),
    ]
    for target, frac in common:
        if abs(fps - target) < 0.02:
            return frac
    return Fraction(fps).limit_denominator(1001)


def _rate_xml(fps: float) -> str:
    r = fps_rational(fps)
    ntsc = r.denominator == 1001
    tb = round(float(r * Fraction(1001, 1000))) if ntsc else round(float(r))
    return f"<rate><timebase>{tb}</timebase><ntsc>{'TRUE' if ntsc else 'FALSE'}</ntsc></rate>"


@dataclass
class EdlClip:
    name: str
    media_path: str
    start_frame: int
    frames: int
    src_in_frame: int = 0
    gain_db: float = 0.0
    fade_in_frames: int = 0
    fade_out_frames: int = 0
    # (clip_frame, scale_ratio, cx_norm, cy_norm)
    motion_keyframes: list[tuple[int, float, float, float]] = field(default_factory=list)
    meta: dict[str, Any] = field(default_factory=dict)

    @property
    def end_frame(self) -> int:
        return self.start_frame + self.frames


@dataclass
class EdlTrack:
    name: str
    kind: str  # "video" | "audio"
    clips: list[EdlClip] = field(default_factory=list)


@dataclass
class EdlSequence:
    name: str
    fps: float
    width: int
    height: int
    tracks: list[EdlTrack]
    rights_cleared: bool = True
    restricted_reason: str | None = None
    captions: list[dict[str, Any]] = field(default_factory=list)

    @property
    def total_frames(self) -> int:
        return max((c.end_frame for t in self.tracks for c in t.clips), default=0)


def _param(pid: str, name: str, lo: float, hi: float, value: str, keys: list[tuple[int, str]]) -> str:
    k = "".join(f"<keyframe><when>{w}</when><value>{v}</value></keyframe>" for w, v in keys)
    return (
        f"<parameter><parameterid>{pid}</parameterid><name>{name}</name>"
        f"<valuemin>{lo:g}</valuemin><valuemax>{hi:g}</valuemax><value>{value}</value>{k}</parameter>"
    )


def _effect(name: str, eid: str, cat: str, etype: str, media: str, params: str) -> str:
    return (
        f"<filter><effect><name>{name}</name><effectid>{eid}</effectid>"
        f"<effectcategory>{cat}</effectcategory><effecttype>{etype}</effecttype>"
        f"<mediatype>{media}</mediatype>{params}</effect></filter>"
    )


def _point(x: float, y: float) -> str:
    return f"<horiz>{x:.5f}</horiz><vert>{y:.5f}</vert>"


def _motion_xml(c: EdlClip) -> str:
    if not c.motion_keyframes:
        return ""
    sk = [(f, f"{s * 100.0:.3f}") for f, s, _x, _y in c.motion_keyframes]
    ck = [(f, _point((0.5 - x) * s, (0.5 - y) * s)) for f, s, x, y in c.motion_keyframes]
    _, s0, x0, y0 = c.motion_keyframes[0]
    return _effect(
        "Basic Motion", "basic", "motion", "motion", "video",
        _param("scale", "Scale", 0, 1000, f"{s0 * 100.0:.3f}", sk)
        + _param("center", "Center", -100, 100, _point((0.5 - x0) * s0, (0.5 - y0) * s0), ck),
    )


def _fades_xml(c: EdlClip, audio: bool) -> str:
    if not (c.fade_in_frames or c.fade_out_frames or (audio and c.gain_db)):
        return ""
    full = 10.0 ** (c.gain_db / 20.0) if audio else 100.0
    keys: list[tuple[int, float]] = []
    if c.fade_in_frames:
        keys.extend([(0, 0.0), (c.fade_in_frames, full)])
    if c.fade_out_frames:
        keys.extend([(max(0, c.frames - c.fade_out_frames), full), (c.frames, 0.0)])
    fmt = (lambda v: f"{v:.5f}") if audio else (lambda v: f"{v:g}")
    kv = [(w, fmt(v)) for w, v in keys]
    if audio:
        return _effect(
            "Audio Levels", "audiolevels", "audiolevels", "audiolevels", "audio",
            _param("level", "Level", 0, 3.98109, fmt(full), kv),
        )
    return _effect(
        "Opacity", "opacity", "motion", "motion", "video",
        _param("opacity", "opacity", 0, 100, "100", kv),
    )


def export_xmeml(
    seq: EdlSequence,
    *,
    relative_urls: dict[str, str] | None = None,
) -> str:
    """Export an `EdlSequence` as Final Cut Pro 7 XML (`xmeml` version 5)."""
    if not seq.rights_cleared:
        raise PermissionError(
            f"Refusing Premiere XML export for restricted source: {seq.restricted_reason or 'rights not cleared'}"
        )
    urls = relative_urls or {}
    rate = _rate_xml(seq.fps)
    files: dict[str, str] = {}
    clip_counter = 0

    def _clip_xml(c: EdlClip, audio: bool) -> str:
        nonlocal clip_counter
        clip_counter += 1
        fid = files.get(c.media_path)
        if fid is None:
            fid = files[c.media_path] = f"file-{len(files) + 1}"
            if c.media_path in urls:
                pathurl = urls[c.media_path]
            else:
                p = Path(c.media_path)
                pathurl = p.resolve().as_uri().replace("file:///", "file://localhost/") if p.is_absolute() else f"media/{p.name}"
            file_def = (
                f'<file id="{fid}"><name>{escape(Path(c.media_path).name)}</name>'
                f"<pathurl>{escape(pathurl)}</pathurl>{rate}"
                f"<media>{'<audio/>' if audio else '<video/>'}</media></file>"
            )
        else:
            file_def = f'<file id="{fid}"/>'
        meta_s = escape(json.dumps(c.meta, sort_keys=True))
        return (
            f'<clipitem id="clipitem-{clip_counter}"><name>{escape(c.name)}</name>'
            f"<enabled>TRUE</enabled>{rate}"
            f"<start>{c.start_frame}</start><end>{c.end_frame}</end>"
            f"<in>{c.src_in_frame}</in><out>{c.src_in_frame + c.frames}</out>"
            f"{file_def}{'' if audio else _motion_xml(c)}{_fades_xml(c, audio)}"
            f"<comments><mastercomment1>{meta_s}</mastercomment1></comments></clipitem>"
        )

    def _track_xml(t: EdlTrack, audio: bool) -> str:
        return f"<track><name>{escape(t.name)}</name>" + "".join(_clip_xml(c, audio) for c in t.clips) + "</track>"

    video_xml = "".join(_track_xml(t, False) for t in seq.tracks if t.kind == "video")
    audio_xml = "".join(_track_xml(t, True) for t in seq.tracks if t.kind == "audio")
    fmt = (
        f"<format><samplecharacteristics>{rate}<width>{seq.width}</width><height>{seq.height}</height>"
        f"<pixelaspectratio>square</pixelaspectratio></samplecharacteristics></format>"
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE xmeml>\n<xmeml version="5">'
        f'<sequence id="sequence-1"><name>{escape(seq.name)}</name>'
        f"<duration>{seq.total_frames}</duration>{rate}"
        f"<media><video>{fmt}{video_xml}</video><audio>{audio_xml}</audio></media>"
        "</sequence></xmeml>\n"
    )


def _srt_tc(sec: float) -> str:
    ms_total = max(0, int(round(sec * 1000.0)))
    hh, rem = divmod(ms_total, 3_600_000)
    mm, rem = divmod(rem, 60_000)
    ss, ms = divmod(rem, 1000)
    return f"{hh:02d}:{mm:02d}:{ss:02d},{ms:03d}"


def export_captions_srt(captions: list[dict[str, Any]]) -> str:
    """Export synchronized single-word/phrase captions as a Premiere-compatible SRT sidecar."""
    blocks: list[str] = []
    for idx, cap in enumerate(captions, start=1):
        txt = str(cap.get("word") or cap.get("text") or "").strip()
        if not txt:
            continue
        t0 = float(cap.get("start", 0.0))
        t1 = max(t0 + 0.04, float(cap.get("end", t0 + 0.2)))
        blocks.append(f"{idx}\n{_srt_tc(t0)} --> {_srt_tc(t1)}\n{txt}\n")
    return "\n".join(blocks)


def edl_dict_to_xmeml(
    edl: dict[str, Any],
    *,
    music_path: str | None = None,
    sfx_cues: list[dict[str, Any]] | None = None,
    captions: list[dict[str, Any]] | None = None,
    relative_urls: dict[str, str] | None = None,
) -> tuple[str, str]:
    """Convert a ClipFlow story planner EDL dict into `(xmeml_str, srt_str)`."""
    fps = float(edl.get("fps", 30.0))
    rate = float(fps_rational(fps))
    v1_clips: list[EdlClip] = []
    a1_clips: list[EdlClip] = []
    for idx, p in enumerate(edl.get("pieces") or [], start=1):
        src = str(p["source_path"])
        s_in = round(float(p["src_in_sec"]) * rate)
        frames = max(1, round((float(p["src_out_sec"]) - float(p["src_in_sec"])) * rate))
        st = round(float(p["out_start_sec"]) * rate)
        kfs = [(0, 1.0, 0.5, 0.5), (frames, 1.05, 0.5, 0.48)] if p.get("role") == "hook" else []
        v1_clips.append(
            EdlClip(
                name=f"shot_{idx}_{p.get('role', 'cut')}",
                media_path=src,
                start_frame=st,
                frames=frames,
                src_in_frame=s_in,
                motion_keyframes=kfs,
                meta={"shot_id": p.get("shot_id"), "role": p.get("role")},
            )
        )
        a1_clips.append(
            EdlClip(
                name=f"voice_{idx}",
                media_path=src,
                start_frame=st,
                frames=frames,
                src_in_frame=s_in,
                fade_in_frames=1,
                fade_out_frames=1,
            )
        )
    tracks = [EdlTrack("V1 cut", "video", v1_clips), EdlTrack("A1 voice", "audio", a1_clips)]
    total_f = max((c.end_frame for c in v1_clips), default=0)
    if music_path and total_f > 0:
        tracks.append(
            EdlTrack(
                "A2 music",
                "audio",
                [EdlClip("music_bed", music_path, 0, total_f, 0, gain_db=-16.0, fade_in_frames=12, fade_out_frames=24)],
            )
        )
    if sfx_cues:
        a3_clips = [
            EdlClip(
                str(ev.get("name", "sfx")),
                str(ev["path"]),
                round(float(ev["t"]) * rate),
                max(1, round(float(ev.get("dur_sec", 0.4)) * rate)),
                0,
                gain_db=float(ev.get("gain_db", -12.0)),
            )
            for ev in sfx_cues
        ]
        tracks.append(EdlTrack("A3 SFX", "audio", a3_clips))

    seq = EdlSequence(
        name=str(edl.get("title") or "ClipFlow Edit"),
        fps=fps,
        width=int(edl.get("width", 1080)),
        height=int(edl.get("height", 1920)),
        tracks=tracks,
        rights_cleared=bool(edl.get("rights_cleared", False)),
        restricted_reason=edl.get("restricted_reason"),
        captions=list(captions or []),
    )
    return export_xmeml(seq, relative_urls=relative_urls), export_captions_srt(seq.captions)


def parse_xmeml_roundtrip(xml_str: str) -> dict[str, Any]:
    """Parse an exported `xmeml` v5 string back into structured counts, timing, and relink metadata."""
    cleaned = xml_str.split("<!DOCTYPE xmeml>\n")[-1] if "<!DOCTYPE xmeml>" in xml_str else xml_str
    root = ET.fromstring(cleaned)
    if root.tag != "xmeml" or root.attrib.get("version") != "5":
        raise ValueError(f"Expected xmeml version='5', got tag={root.tag!r} version={root.attrib.get('version')!r}")
    seq = root.find("./sequence")
    if seq is None:
        raise ValueError("Missing <sequence> element in xmeml")
    rate = seq.find("./rate")
    tracks: list[dict[str, Any]] = []
    file_urls: dict[str, str] = {}
    for fnode in root.findall(".//file[@id]"):
        url = fnode.findtext("pathurl")
        if url:
            file_urls[fnode.attrib["id"]] = url
    for kind in ("video", "audio"):
        for tnode in seq.findall(f"./media/{kind}/track"):
            clips: list[dict[str, Any]] = []
            for cnode in tnode.findall("./clipitem"):
                fref = cnode.find("./file")
                fid = fref.attrib.get("id") if fref is not None else None
                effects = [
                    {
                        "effectid": enode.findtext("effectid") or "",
                        "keyframes": len(enode.findall(".//keyframe")),
                    }
                    for enode in cnode.findall("./filter/effect")
                ]
                clips.append(
                    {
                        "name": cnode.findtext("name") or "",
                        "start": int(cnode.findtext("start") or 0),
                        "end": int(cnode.findtext("end") or 0),
                        "in": int(cnode.findtext("in") or 0),
                        "out": int(cnode.findtext("out") or 0),
                        "pathurl": file_urls.get(fid or "", ""),
                        "effects": effects,
                    }
                )
            tracks.append({"kind": kind, "name": tnode.findtext("name") or "", "clips": clips})
    return {
        "name": seq.findtext("name") or "",
        "duration_frames": int(seq.findtext("duration") or 0),
        "timebase": int(rate.findtext("timebase") or 0) if rate is not None else 0,
        "ntsc": (rate.findtext("ntsc") or "FALSE").upper() == "TRUE" if rate is not None else False,
        "tracks": tracks,
        "file_urls": file_urls,
    }
