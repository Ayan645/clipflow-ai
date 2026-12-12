"""Portrait compositions using only pixels from the current camera."""
from bisect import bisect_left, bisect_right
import cv2
import numpy as np


def subject_panel(frame, face, width, height, banner_top, face_fraction, zoom: float = 1.0):
    h, w = frame.shape[:2]
    cx, cy, fh = face[:3]
    usable = max(1, round(h * banner_top))
    zoom_eff = max(1.0, min(1.18, float(zoom)))
    ch = min(usable, w * height / width, max(1, fh * h / (face_fraction * zoom_eff)))
    cw = max(1, round(ch * width / height))
    ch = max(1, round(ch))
    # Preserve looking room when an existing camera places the subject to one side.
    anchor_x = max(.44, min(.56, .5 + (cx-.5)*.22))
    x = max(0, min(w - cw, round(cx * w - cw * anchor_x)))
    y = max(0, min(usable - ch, round(cy * h - ch * 0.385)))
    return cv2.resize(frame[y : y + ch, x : x + cw], (width, height), interpolation=cv2.INTER_LINEAR)


def _live_faces_at(plan, t_out: float | None):
    samples = plan.get("speaker_samples") or []
    if t_out is None or not samples:
        return None
    if "camera_starts" in plan:
        camera_index = bisect_right(plan["camera_starts"], t_out)-1
        locked = plan["camera_faces"][max(0,camera_index)]
        if locked is not None:
            return locked
    index = bisect_left(samples, t_out, key=lambda item: item[0])
    cut_times = plan.get("source_cuts", ())
    candidates = sorted(samples[max(0,index-2):index+2], key=lambda item: abs(item[0]-t_out))
    for sampled_time, _, faces in candidates:
        if abs(sampled_time-t_out) > .65:
            break
        lo, hi = sorted((sampled_time, t_out))
        cut_index = bisect_left(cut_times, lo + 1e-6)
        if cut_index < len(cut_times) and cut_times[cut_index] <= hi:
            continue
        if faces:
            return faces
    return []



def lock_camera_composition(plan, cuts, duration):
    """Reduce crop jitter using a median composition for each source-camera shot."""
    starts = sorted({0., *(t for t in cuts if 0 < t < duration)})
    compositions = []
    samples = plan.get("speaker_samples", ())
    for start,end in zip(starts, starts[1:]+[duration]):
        shot_samples = [row[2] for row in samples if start <= row[0] < end]
        observed = [faces for faces in shot_samples if faces]
        if not observed or len(observed) < .60 * len(shot_samples):
            compositions.append([])
            continue
        counts = [len(faces) for faces in observed]
        count = max(set(counts), key=lambda n: (counts.count(n),n))
        matching = [faces for faces in observed if len(faces)==count]
        compositions.append(np.median(matching, axis=0).tolist())
    plan["camera_starts"] = starts
    plan["camera_faces"] = compositions


def compose_podcast(frame, plan, shot, width, height, *, t_out: float | None = None):
    h, w = frame.shape[:2]
    banner = plan["banner"]
    top = max(0.5, banner["banner_top_pct"] - 0.015) if banner["detected"] else 1.0
    footer = frame[int(h * top):]
    footer_h = round(len(footer) * width / w) if banner["detected"] else 0
    main_h = height - footer_h
    clip_faces = plan.get("face_centers") or []
    live_faces = _live_faces_at(plan, t_out)
    canvas = np.zeros((height, width, 3), np.uint8)

    sh_dur = max(0.2, float(getattr(shot, "out_end", 1.0)) - float(getattr(shot, "out_start", 0.0)))
    sh_prog = 0.0 if t_out is None else max(0.0, min(1.0, (t_out - float(shot.out_start)) / sh_dur))
    sh_zoom = float(getattr(shot, "zoom_start", 1.0)) + (float(getattr(shot, "zoom_end", 1.0)) - float(getattr(shot, "zoom_start", 1.0))) * sh_prog

    # Multi-cam awareness: never slice a 1-person shot 50/50 or fallback to closeup coords on an empty wide frame
    if live_faces is not None and len(live_faces) == 1 and live_faces[0][2] >= 0.14:
        canvas[:main_h] = subject_panel(frame, live_faces[0], width, main_h, top, 0.29, zoom=sh_zoom)
    elif shot.shot_type == "wide_twoshot" and live_faces is not None and len(live_faces) >= 2 and min(face[2] for face in live_faces) >= .12 and (live_faces[-1][0] - live_faces[0][0]) >= 0.20:
        split = main_h // 2
        canvas[:split] = subject_panel(frame, live_faces[0], width, split, top, 0.36)
        canvas[split:main_h] = subject_panel(frame, live_faces[-1], width, main_h - split, top, 0.36)
    elif shot.shot_type == "wide_twoshot" and live_faces is None and len(clip_faces) == 2:
        split = main_h // 2
        canvas[:split] = subject_panel(frame, clip_faces[0], width, split, top, 0.38)
        canvas[split:main_h] = subject_panel(frame, clip_faces[1], width, main_h - split, top, 0.38)
    elif live_faces is None and shot.shot_type != "wide_twoshot" and clip_faces:
        face = min(clip_faces, key=lambda f: abs(f[0] - shot.cx))
        canvas[:main_h] = subject_panel(frame, face, width, main_h, top, 0.28, zoom=sh_zoom)
    else:
        # Place the original wide camera deliberately inside a matte, including any edge branding.
        picture = frame[:int(h * top)]
        ph = min(main_h, max(1, round(len(picture) * width / w)))
        y = max(0, round(main_h * .43 - ph / 2))
        canvas[:main_h] = (22, 20, 19)
        canvas[y:y+ph] = cv2.resize(picture, (width, ph), interpolation=cv2.INTER_AREA)
        line_height = max(1, round(height / 960))
        canvas[max(0,y-line_height):y] = (53, 64, 70)
        canvas[y+ph:y+ph+line_height] = (53, 64, 70)

    if footer_h:
        canvas[main_h:] = cv2.resize(footer, (width, footer_h), interpolation=cv2.INTER_AREA)
    return canvas


def apply_behind_subject_title(
    canvas: np.ndarray,
    title_rgba: np.ndarray,
    *,
    face_box: tuple[float, float, float] | None = None,
) -> np.ndarray:
    """Style F experimental AE depth layer: place bold display typography cleanly BEHIND head/shoulders matte."""
    if title_rgba is None or canvas is None:
        return canvas
    ch, cw = canvas.shape[:2]
    # Work cleanly at quarter-res for fast M1 GrabCut matting (~6-9ms per frame)
    qw, qh = max(96, cw // 4), max(160, ch // 4)
    small = cv2.resize(canvas, (qw, qh), interpolation=cv2.INTER_AREA)
    mask = np.full((qh, qw), cv2.GC_PR_BGD, dtype=np.uint8)

    fcx, fcy, ffh = face_box if face_box is not None else (0.5, 0.34, 0.28)
    # Center-column face & shoulders prior
    fx0 = max(2, int(qw * max(0.18, fcx - ffh * 0.42)))
    fx1 = min(qw - 2, int(qw * min(0.82, fcx + ffh * 0.42)))
    fy0 = max(2, int(qh * max(0.06, fcy - ffh * 0.55)))
    fy1 = min(qh - 2, int(qh * min(0.95, fcy + ffh * 1.85)))
    # Outer wall/background edges are strong background prior
    mask[: max(2, int(qh * 0.08)), :] = cv2.GC_BGD
    mask[:, : max(2, int(qw * 0.06))] = cv2.GC_BGD
    mask[:, min(qw - 2, int(qw * 0.94)) :] = cv2.GC_BGD
    if fx1 > fx0 + 6 and fy1 > fy0 + 8:
        mask[fy0:fy1, fx0:fx1] = cv2.GC_PR_FGD
        ix0 = max(fx0 + 2, int(qw * (fcx - ffh * 0.22)))
        ix1 = min(fx1 - 2, int(qw * (fcx + ffh * 0.22)))
        iy0 = max(fy0 + 2, int(qh * max(0.10, fcy - ffh * 0.30)))
        iy1 = min(qh - 2, int(qh * min(0.95, fcy + ffh * 1.15)))
        if ix1 > ix0 + 3 and iy1 > iy0 + 3:
            mask[iy0:iy1, ix0:ix1] = cv2.GC_FGD

    bg_mod = np.zeros((1, 65), np.float64)
    fg_mod = np.zeros((1, 65), np.float64)
    try:
        cv2.grabCut(small, mask, None, bg_mod, fg_mod, 2, cv2.GC_INIT_WITH_MASK)
    except Exception:
        return canvas

    fg_bin = np.where((mask == cv2.GC_FGD) | (mask == cv2.GC_PR_FGD), 255, 0).astype(np.uint8)
    fg_bin = cv2.morphologyEx(fg_bin, cv2.MORPH_CLOSE, np.ones((5, 5), np.uint8))
    fg_bin = cv2.GaussianBlur(fg_bin, (5, 5), 1.4)
    fg_alpha = cv2.resize(fg_bin, (cw, ch), interpolation=cv2.INTER_LINEAR).astype(np.float32) / 255.0

    # Composite title onto background, then restore masked foreground subject on top
    title_rgb = title_rgba[:, :, :3][:, :, ::-1].astype(np.float32)
    t_alpha = title_rgba[:, :, 3].astype(np.float32) / 255.0
    vis_alpha = (t_alpha * (1.0 - fg_alpha * 0.96))[..., None]
    out = canvas.astype(np.float32) * (1.0 - vis_alpha) + title_rgb * vis_alpha
    return np.clip(out, 0, 255).astype(np.uint8)


def shade_behind_glyphs(canvas, overlay, y_offset):
    x, y, _, inverse = overlay
    y += y_offset
    mask = (255 - inverse[:, :, 0]).astype(np.uint8)
    h, w = mask.shape
    roi = canvas[y : y + h, x : x + w]
    if roi.size == 0:
        return
    ink = mask > 180
    if not np.any(ink):
        return
    bright = float(np.percentile(cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)[ink], 75)) / 255.0
    radius = max(4, h // 4)
    x0, y0 = max(0, x - 2 * radius), max(0, y - 2 * radius)
    x1, y1 = min(canvas.shape[1], x + w + 2 * radius), min(canvas.shape[0], y + h + 2 * radius)
    field = np.zeros((y1 - y0, x1 - x0), np.uint8)
    field[y - y0 : y - y0 + h, x - x0 : x - x0 + w] = mask
    halo = cv2.GaussianBlur(cv2.dilate(field, np.ones((radius, radius), np.uint8)), (0, 0), radius * 0.65)
    region = canvas[y0:y1, x0:x1]
    region[:] = region * (1.0 - (0.20 + 0.66 * bright) * halo[:, :, None].astype(np.float32) / 255.0)


def caption_lanes(path, plan, segments):
    """Choose a stable band per composition from sampled luminance and edge density."""
    cap = cv2.VideoCapture(str(path))
    lanes = {}
    try:
        for shot in plan["shots"]:
            mid_t = 0.5 * (shot.out_start + shot.out_end)
            live_mid = _live_faces_at(plan, mid_t)
            is_true_split = (
                shot.shot_type == "wide_twoshot"
                and live_mid is not None
                and len(live_mid) >= 2
                and (live_mid[-1][0] - live_mid[0][0]) >= 0.20
            )
            candidates = (.46, .48, .50) if is_true_split else (.645, .675, .705, .735)
            costs = np.zeros(len(candidates))
            for fraction in (.25, .75):
                t = shot.out_start + fraction * (shot.out_end - shot.out_start)
                seg = next((s for s in segments if s.out_start <= t <= s.out_end), None)
                if seg is None:
                    continue
                cap.set(cv2.CAP_PROP_POS_MSEC, (seg.src_start + t - seg.out_start) * 1000)
                ok, frame = cap.read()
                if not ok:
                    continue
                portrait = compose_podcast(frame, plan, shot, 180, 320, t_out=t)
                gray = cv2.cvtColor(portrait, cv2.COLOR_BGR2GRAY)
                edges = cv2.Canny(gray, 60, 150)
                for index, y in enumerate(candidates):
                    band = np.s_[round(y * 320) - 8 : round(y * 320) + 9, 42:138]
                    costs[index] += edges[band].mean() + 50 * (gray[band] > 165).mean()
            lanes[shot] = candidates[int(costs.argmin())]
    finally:
        cap.release()
    return lanes
