"""Portrait compositions using only pixels from the current camera."""
from bisect import bisect_left, bisect_right
import cv2
import numpy as np

from clipflow.core.portrait_reframe import resolve_active_vertical_bounds


def subject_panel(
    frame,
    face,
    width,
    height,
    banner_top,
    face_fraction,
    zoom: float = 1.0,
    *,
    cy_anchor: float = 0.395,
):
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
    y = max(0, min(usable - ch, round(cy * h - ch * cy_anchor)))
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
        if plan.get("professional_dialogue"):
            compositions.append(_stable_participants(shot_samples))
            continue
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


def _stable_participants(samples):
    """Keep groups and uncertain coverage wide instead of chasing a transient detection."""
    observed = [_distinct_participants(faces) for faces in samples]
    populated = [faces for faces in observed if faces]
    if not populated or len(populated) < 0.65 * len(samples):
        return []
    groups = [faces for faces in populated if len(faces) >= 2]
    if groups and len(groups) >= max(2, len(populated) * 0.24):
        # The group only needs to pass the coverage test. The wide layout keeps all edges.
        return max(groups, key=len)
    solo = [faces[0] for faces in populated if len(faces) == 1]
    if len(solo) < 0.65 * len(populated):
        return []
    centers = [face[0] for face in solo]
    if np.percentile(centers, 90) - np.percentile(centers, 10) > 0.16:
        return []
    return [np.median(solo, axis=0).tolist()]


def _distinct_participants(faces):
    if not faces:
        return []
    dominant = max(faces, key=lambda face: face[2])
    return sorted(
        face for face in faces if face[2] >= 0.09 and (
            face[2] >= dominant[2] * 0.52
            or (face[2] >= dominant[2] * 0.42 and abs(face[1] - dominant[1]) <= 0.16)
        )
    )


def _portrait_crop(frame, faces, width, height, *, zoom=1.0):
    """Take a full-height crop when a stable solo face and its surroundings fit."""
    if len(faces) != 1:
        return None
    h, w = frame.shape[:2]
    cx, cy, fh = faces[0][:3]
    crop_w = min(w, round(h * width / height))
    if not 0.11 <= fh <= 0.65 or fh * h * 0.88 > crop_w:
        return None
    zoom = min(1.06, max(1.0, zoom))
    # A tight existing close-up has already supplied the emphasis.
    if fh > .42:
        zoom = 1.0
    crop_h = max(1, round(h / zoom))
    crop_w = min(w, max(1, round(crop_h * width / height)))
    # Leave a little looking room while retaining the source headroom and shoulder line.
    anchor = min(0.56, max(0.44, 0.5 + (cx - 0.5) * 0.16))
    x = max(0, min(w - crop_w, round(cx * w - crop_w * anchor)))
    y = min(h - crop_h, max(0, round(cy * (h - crop_h))))
    return frame[y:y + crop_h, x:x + crop_w]


def professional_caption_lane(plan, t_out):
    """Return a stable caption band below the face or outside the fitted image."""
    faces = _live_faces_at(plan, t_out)
    if faces and len(faces) == 1:
        _, center, size = faces[0][:3]
        top, bottom = plan.get("letterbox_bounds") or (0, 1)
        if (center + 0.58 * size - top) / (bottom - top) > 0.72:
            return 0.21
        return 0.77
    return 0.70


def _eval_camera_rack(plan, shot, t_out: float | None, default_zoom: float) -> tuple[float, float, float]:
    """Evaluate active camera MotionTracks (x, scale, blur_px) at t_out - event.start + event.motion_offset."""
    cx = float(getattr(shot, "cx", 0.5))
    scale = default_zoom
    blur_px = 0.0
    if t_out is None:
        return cx, scale, blur_px
    for ev in plan.get("camera_events") or ():
        if getattr(ev, "kind", None) == "camera" and ev.start <= t_out < ev.end:
            local_t = t_out - ev.start + getattr(ev, "motion_offset", 0.0)
            for track in getattr(ev, "motion", ()):
                if track.property == "x":
                    cx = float(track.at(local_t))
                elif track.property == "scale":
                    scale = float(track.at(local_t))
                elif track.property == "blur_px":
                    blur_px = float(track.at(local_t))
            break
    return cx, scale, blur_px


def compose_podcast(
    frame,
    plan,
    shot,
    width,
    height,
    *,
    t_out: float | None = None,
    wide_framing_mode: str = "auto",
    editorial_zoom: float = 1.0,
    keep_reveal_context: bool = False,
):
    h, w = frame.shape[:2]
    banner = plan["banner"]
    top = max(0.5, banner["banner_top_pct"] - 0.015) if banner["detected"] else 1.0
    footer = frame[int(h * top):]
    footer_h = round(len(footer) * width / w) if banner["detected"] else 0
    main_h = height - footer_h
    clip_faces = plan.get("face_centers") or []
    live_faces = _live_faces_at(plan, t_out)
    # Filter sub-0.11 background/poster false-detections while keeping explicit None/empty semantics
    eff_live = [f for f in live_faces if float(f[2]) >= 0.11] if live_faces is not None else None

    # Trim confirmed horizontal cinema letterbox bars inside the active picture area
    y_top, y_bot = resolve_active_vertical_bounds(
        frame,
        plan.get("letterbox_bounds"),
        crop_bottom_limit=top,
    )
    if y_top > 0 or y_bot < int(round(h * top)):
        active_h = max(2, y_bot - y_top)

        def _remap_face(face):
            cy_new = max(0.0, min(1.0, (float(face[1]) * h - y_top) / active_h))
            fh_new = max(0.01, float(face[2]) * h / active_h)
            return (face[0], cy_new, fh_new, *face[3:])

        frame = frame[y_top:y_bot]
        h = frame.shape[0]
        top = 1.0
        clip_faces = [_remap_face(f) for f in clip_faces]
        if eff_live is not None:
            eff_live = [_remap_face(f) for f in eff_live]

    canvas = np.zeros((height, width, 3), np.uint8)
    eff_mode = wide_framing_mode if wide_framing_mode != "auto" else plan.get("wide_framing_mode", "auto")

    sh_dur = max(0.2, float(getattr(shot, "out_end", 1.0)) - float(getattr(shot, "out_start", 0.0)))
    sh_prog = 0.0 if t_out is None else max(0.0, min(1.0, (t_out - float(shot.out_start)) / sh_dur))
    sh_zoom = float(getattr(shot, "zoom_start", 1.0)) + (float(getattr(shot, "zoom_end", 1.0)) - float(getattr(shot, "zoom_start", 1.0))) * sh_prog

    has_two_live = (
        eff_live is not None
        and len(eff_live) >= 2
        and min(face[2] for face in eff_live) >= 0.12
        and (eff_live[-1][0] - eff_live[0][0]) >= 0.20
    )
    has_two_clip = eff_live is None and len(clip_faces) == 2

    # Multi-cam awareness: never slice a 1-person shot 50/50 or fallback to closeup coords on an empty wide frame
    if plan.get("professional_dialogue"):
        picture = frame[:int(h * top)]
        crop = None if keep_reveal_context else _portrait_crop(
            picture, _distinct_participants(eff_live), width, main_h,
            zoom=editorial_zoom if not banner["detected"] else 1.0,
        )
        if crop is not None:
            canvas[:main_h] = cv2.resize(crop, (width, main_h), interpolation=cv2.INTER_LINEAR)
        else:
            # Fit the whole camera into a clean matte. Never crop a second participant or HUD.
            ph = min(main_h, max(1, round(len(picture) * width / w)))
            y = max(0, round(main_h * 0.43 - ph / 2))
            canvas[:main_h] = (22, 20, 19)
            canvas[y:y + ph] = cv2.resize(picture, (width, ph), interpolation=cv2.INTER_AREA)
    elif eff_live is not None and len(eff_live) == 1 and eff_live[0][2] >= 0.14:
        canvas[:main_h] = subject_panel(frame, eff_live[0], width, main_h, top, 0.275, zoom=sh_zoom, cy_anchor=0.395)
    elif shot.shot_type == "wide_twoshot" and eff_mode == "editorial_stage":
        # Deep warm charcoal canvas (#111214 = BGR 20,18,17): 19% top / 51% stage / 30% bottom
        canvas[:main_h] = (20, 18, 17)
        stage_y0 = round(main_h * 0.19)
        stage_h = max(2, round(main_h * 0.51))
        stage_y1 = min(main_h, stage_y0 + stage_h)
        stage_h = max(2, stage_y1 - stage_y0)
        usable_src_h = max(1, round(h * top))
        faces_ref = eff_live if (eff_live and len(eff_live) >= 1) else clip_faces
        if len(faces_ref) >= 2:
            span_x0 = max(0.0, min(float(f[0]) for f in faces_ref) - 0.14)
            span_x1 = min(1.0, max(float(f[0]) for f in faces_ref) + 0.14)
            target_frac = max(0.82, min(0.98, span_x1 - span_x0))
            mid_cx = 0.5 * (span_x0 + span_x1)
        elif len(faces_ref) == 1:
            target_frac = 0.82
            mid_cx = max(0.41, min(0.59, float(faces_ref[0][0])))
        else:
            target_frac = 0.82
            mid_cx = 0.5
        crop_w = max(2, min(w, round(target_frac * w)))
        crop_h = max(2, round(crop_w * (stage_h / max(1, width))))
        if crop_h > usable_src_h:
            crop_h = usable_src_h
        disp_h = min(stage_h, max(2, round(width * (crop_h / max(1, crop_w)))))
        y_fit = stage_y0 + (stage_h - disp_h) // 2
        cx0 = max(0, min(w - crop_w, round(mid_cx * w - crop_w * 0.5)))
        cy0 = max(0, min(usable_src_h - crop_h, round(0.04 * h)))
        stage_crop = frame[cy0 : cy0 + crop_h, cx0 : cx0 + crop_w]
        canvas[y_fit : y_fit + disp_h] = cv2.resize(stage_crop, (width, disp_h), interpolation=cv2.INTER_AREA)
        # 2px hairline champagne rules (#C8B89A @ 35% alpha over #111214)
        line_h = max(1, round(2 * height / 1920))
        canvas[max(0, y_fit - line_h) : y_fit] = (67, 76, 81)
        canvas[y_fit + disp_h : min(main_h, y_fit + disp_h + line_h)] = (67, 76, 81)
    elif shot.shot_type == "wide_twoshot" and eff_mode == "kinetic_rack":
        rack_x, rack_scale, blur_px = _eval_camera_rack(plan, shot, t_out, sh_zoom)
        usable_src_h = max(1, round(h * top))
        scale_eff = max(0.5, min(2.5, rack_scale))
        crop_h = max(2, min(usable_src_h, round(usable_src_h / scale_eff)))
        crop_w = max(2, min(w, round(crop_h * width / max(1, main_h))))
        cx_px = round(max(0.0, min(1.0, rack_x)) * w)
        x0 = max(0, min(w - crop_w, cx_px - crop_w // 2))
        y0 = max(0, min(usable_src_h - crop_h, round((usable_src_h - crop_h) * 0.25)))
        crop_img = frame[y0 : y0 + crop_h, x0 : x0 + crop_w]
        if blur_px > 0.25:
            ksize = max(3, min(31, int(round(blur_px)) | 1))
            kernel = np.zeros((1, ksize), dtype=np.float32)
            kernel[0, :] = 1.0 / ksize
            crop_img = cv2.filter2D(crop_img, -1, kernel)
        canvas[:main_h] = cv2.resize(crop_img, (width, main_h), interpolation=cv2.INTER_LINEAR)
    elif shot.shot_type == "wide_twoshot" and eff_mode in {"auto", "dual_stack"} and (has_two_live or has_two_clip):
        pair = (eff_live[0], eff_live[-1]) if has_two_live else (clip_faces[0], clip_faces[1])
        div_h = max(2, round(4 * height / 1920))
        top_h = (main_h - div_h) // 2
        bot_h = main_h - div_h - top_h
        canvas[:top_h] = subject_panel(frame, pair[0], width, top_h, top, 0.30, cy_anchor=0.44)
        canvas[top_h : top_h + div_h] = (32, 29, 26)
        canvas[top_h + div_h : main_h] = subject_panel(frame, pair[1], width, bot_h, top, 0.31, cy_anchor=0.41)
    elif shot.shot_type == "wide_twoshot" and eff_mode in {"auto", "dual_stack"} and eff_live is not None and len(eff_live) == 1:
        canvas[:main_h] = subject_panel(frame, eff_live[0], width, main_h, top, 0.275, zoom=sh_zoom, cy_anchor=0.395)
    elif eff_live is None and shot.shot_type != "wide_twoshot" and clip_faces:
        face = min(clip_faces, key=lambda f: abs(f[0] - shot.cx))
        canvas[:main_h] = subject_panel(frame, face, width, main_h, top, 0.275, zoom=sh_zoom, cy_anchor=0.395)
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
    state: dict | None = None,
    cut_reset: bool = False,
) -> np.ndarray:
    """Place bold display typography cleanly BEHIND head/shoulders matte with EMA stability & R3 occlusion guard."""
    if title_rgba is None or canvas is None:
        return canvas
    ch, cw = canvas.shape[:2]
    t_alpha = title_rgba[:, :, 3].astype(np.float32) / 255.0
    glyph_cols = np.where(np.any(t_alpha > 0.08, axis=0))[0]
    if glyph_cols.size == 0:
        return canvas
    text_w = int(glyph_cols[-1] - glyph_cols[0] + 1)

    if face_box is not None:
        fcx, fcy, ffh = face_box[:3]
        face_w = ffh * 0.78
        face_w_ratio = (face_w * cw) / max(1, text_w)
        if face_w_ratio > 0.40:
            return canvas
    else:
        fcx, fcy, ffh = (0.5, 0.34, 0.28)

    # Work cleanly at quarter-res for fast M1 GrabCut matting (~6-9ms per frame)
    qw, qh = max(96, cw // 4), max(160, ch // 4)
    small = cv2.resize(canvas, (qw, qh), interpolation=cv2.INTER_AREA)
    mask = np.full((qh, qw), cv2.GC_PR_BGD, dtype=np.uint8)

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
    fg_bin = cv2.GaussianBlur(fg_bin, (5, 5), 1.6)
    q_raw_alpha = fg_bin.astype(np.float32) / 255.0

    if state is not None:
        if cut_reset:
            state.pop("prev_alpha", None)
        prev_alpha = state.get("prev_alpha")
        if prev_alpha is not None and prev_alpha.shape == q_raw_alpha.shape:
            cur_b = q_raw_alpha > 0.5
            prev_b = prev_alpha > 0.5
            union = int(np.count_nonzero(cur_b | prev_b))
            iou = (int(np.count_nonzero(cur_b & prev_b)) / union) if union > 0 else 1.0
            if iou < 0.85:
                state["prev_alpha"] = q_raw_alpha
                return canvas
            q_fg_alpha = 0.65 * q_raw_alpha + 0.35 * prev_alpha
        else:
            q_fg_alpha = q_raw_alpha
        state["prev_alpha"] = q_fg_alpha
    else:
        q_fg_alpha = q_raw_alpha

    fg_alpha = cv2.resize(q_fg_alpha, (cw, ch), interpolation=cv2.INTER_LINEAR)

    # R3 occlusion guard: ensure >= 58% of display glyph pixels remain unoccluded outside matte
    glyph_mask = t_alpha > 0.15
    if np.any(glyph_mask):
        unoccluded_frac = float(np.mean(fg_alpha[glyph_mask] < 0.45))
        if unoccluded_frac < 0.58:
            return canvas

    # Composite title onto background, then restore masked foreground subject on top
    title_rgb = title_rgba[:, :, :3][:, :, ::-1].astype(np.float32)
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

    # Wide elliptical soft Gaussian scrim centered on glyph ink centroid (<= 40% max darkening)
    ys_ink, xs_ink = np.where(ink)
    cx_local = int(round(float(np.mean(xs_ink))))
    cy_local = int(round(float(np.mean(ys_ink))))
    cx_c = x + cx_local
    cy_c = y + cy_local

    rx = max(18, int(round(w * 0.68)))
    ry = max(14, int(round(h * 0.95)))
    pad_x = max(rx * 2, int(round(rx * 2.2)))
    pad_y = max(ry * 2, int(round(ry * 2.2)))
    x0 = max(0, cx_c - pad_x)
    y0 = max(0, cy_c - pad_y)
    x1 = min(canvas.shape[1], cx_c + pad_x)
    y1 = min(canvas.shape[0], cy_c + pad_y)
    if x1 <= x0 or y1 <= y0:
        return

    reg_w = x1 - x0
    reg_h = y1 - y0
    # Compute soft elliptical Gaussian scrim at ~1/8 resolution (< 0.5ms per frame at 1080p)
    sw = min(reg_w, max(48, (reg_w + 7) // 8))
    sh = min(reg_h, max(48, (reg_h + 7) // 8))
    sx_scale = sw / reg_w
    sy_scale = sh / reg_h

    scx = int(round((cx_c - x0) * sx_scale))
    scy = int(round((cy_c - y0) * sy_scale))
    srx = max(2, int(round(rx * sx_scale)))
    sry = max(2, int(round(ry * sy_scale)))

    small_field = np.zeros((sh, sw), np.float32)
    cv2.ellipse(small_field, (scx, scy), (srx, sry), 0, 0, 360, 1.0, -1)
    small_halo = cv2.GaussianBlur(
        small_field,
        (0, 0),
        sigmaX=max(0.8, srx * 0.42),
        sigmaY=max(0.8, sry * 0.48),
    )
    halo = cv2.resize(small_halo, (reg_w, reg_h), interpolation=cv2.INTER_LINEAR)
    strength = min(0.40, 0.16 + 0.24 * bright)
    region = canvas[y0:y1, x0:x1]
    factor = (1.0 - strength * halo)[:, :, None]
    region[:] = np.clip(region.astype(np.float32) * factor, 0, 255).astype(np.uint8)


def caption_lanes(path, plan, segments, *, wide_framing_mode: str = "auto"):
    """Choose a stable, chin-safe band per composition and wide framing mode."""
    cap = cv2.VideoCapture(str(path))
    lanes = {}
    eff_mode = wide_framing_mode if wide_framing_mode != "auto" else plan.get("wide_framing_mode", "auto")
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
            if is_true_split and eff_mode in {"auto", "dual_stack"}:
                candidates = (0.46, 0.48, 0.50)
            elif shot.shot_type == "wide_twoshot" and eff_mode == "editorial_stage":
                lanes[shot] = 0.740
                continue
            else:
                shot_faces = live_mid if live_mid else (plan.get("face_centers") or [])
                if shot_faces:
                    face_bottom_y = max(f[1] + f[2] * 0.62 for f in shot_faces)
                    min_lane_y = min(0.748, max(0.68, face_bottom_y + 0.085))
                else:
                    min_lane_y = 0.68
                base_cands = (0.68, 0.70, 0.72, 0.74, 0.748)
                candidates = tuple(c for c in base_cands if c >= min_lane_y - 1e-6) or (round(min_lane_y, 3),)

            costs = np.zeros(len(candidates))
            for fraction in (0.25, 0.75):
                t = shot.out_start + fraction * (shot.out_end - shot.out_start)
                seg = next((s for s in segments if s.out_start <= t <= s.out_end), None)
                if seg is None:
                    continue
                cap.set(cv2.CAP_PROP_POS_MSEC, (seg.src_start + t - seg.out_start) * 1000)
                ok, frame = cap.read()
                if not ok:
                    continue
                portrait = compose_podcast(frame, plan, shot, 180, 320, t_out=t, wide_framing_mode=eff_mode)
                gray = cv2.cvtColor(portrait, cv2.COLOR_BGR2GRAY)
                edges = cv2.Canny(gray, 60, 150)
                for index, y in enumerate(candidates):
                    band = np.s_[round(y * 320) - 8 : round(y * 320) + 9, 42:138]
                    costs[index] += edges[band].mean() + 50 * (gray[band] > 165).mean()
            lanes[shot] = candidates[int(costs.argmin())]
    finally:
        cap.release()
    return lanes
