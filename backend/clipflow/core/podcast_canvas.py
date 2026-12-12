"""Portrait compositions using only pixels from the current camera."""
import cv2
import numpy as np


def subject_panel(frame, face, width, height, banner_top, face_fraction):
    h,w = frame.shape[:2]
    cx,cy,fh = face
    usable = max(1, round(h*banner_top))
    ch = min(usable,w*height/width,max(1,fh*h/face_fraction))
    cw = max(1,round(ch*width/height))
    ch = max(1,round(ch))
    x = max(0,min(w-cw,round(cx*w-cw*.5)))
    y = max(0,min(usable-ch,round(cy*h-ch*.38)))
    return cv2.resize(frame[y:y+ch,x:x+cw],(width,height),interpolation=cv2.INTER_LINEAR)


def compose_podcast(frame, plan, shot, width, height):
    h,w = frame.shape[:2]
    banner = plan["banner"]
    top = max(.5, banner["banner_top_pct"]-.015) if banner["detected"] else 1.
    footer = frame[int(h*top):]
    footer_h = round(len(footer)*width/w)
    main_h = height-footer_h
    faces = plan["face_centers"]
    canvas = np.zeros((height,width,3),np.uint8)
    if shot.shot_type=="wide_twoshot" and len(faces)==2:
        split = main_h//2
        canvas[:split] = subject_panel(frame,faces[0],width,split,top,.38)
        canvas[split:main_h] = subject_panel(frame,faces[1],width,main_h-split,top,.38)
    elif shot.shot_type!="wide_twoshot" and faces:
        face = min(faces,key=lambda f:abs(f[0]-shot.cx))
        canvas[:main_h] = subject_panel(frame,face,width,main_h,top,.28)
    else:
        picture = frame[:int(h*top)]
        ph = min(main_h,max(1,round(len(picture)*width/w)))
        y=(main_h-ph)//2
        canvas[y:y+ph] = cv2.resize(picture,(width,ph))
    if footer_h:
        canvas[main_h:] = cv2.resize(footer,(width,footer_h),interpolation=cv2.INTER_AREA)
    return canvas


def shade_behind_glyphs(canvas, overlay, y_offset):
    x,y,_,inverse = overlay
    y += y_offset
    mask = (255-inverse[:,:,0]).astype(np.uint8)
    h,w=mask.shape
    roi=canvas[y:y+h,x:x+w]
    ink=mask>180
    if not np.any(ink):
        return
    bright=float(np.percentile(cv2.cvtColor(roi,cv2.COLOR_BGR2GRAY)[ink],75))/255
    radius=max(3,h//7)
    x0,y0=max(0,x-2*radius),max(0,y-2*radius)
    x1,y1=min(canvas.shape[1],x+w+2*radius),min(canvas.shape[0],y+h+2*radius)
    field=np.zeros((y1-y0,x1-x0),np.uint8)
    field[y-y0:y-y0+h,x-x0:x-x0+w]=mask
    halo=cv2.GaussianBlur(cv2.dilate(field,np.ones((radius,radius),np.uint8)),(0,0),radius*.55)
    region=canvas[y0:y1,x0:x1]
    region[:] = region * (1-(.30+.48*bright)*halo[:,:,None].astype(np.float32)/255)


def caption_lanes(path, plan, segments):
    """Choose a stable band per composition from sampled luminance and edge density."""
    cap = cv2.VideoCapture(str(path))
    lanes = {}
    try:
        for shot in plan["shots"]:
            split = shot.shot_type == "wide_twoshot" and len(plan["face_centers"]) == 2
            candidates = (.445, .46, .475) if split else (.555, .58, .605, .63)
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
                portrait = compose_podcast(frame, plan, shot, 180, 320)
                gray = cv2.cvtColor(portrait, cv2.COLOR_BGR2GRAY)
                edges = cv2.Canny(gray, 60, 150)
                for index, y in enumerate(candidates):
                    band = np.s_[round(y*320)-8:round(y*320)+9, 42:138]
                    costs[index] += edges[band].mean() + 50 * (gray[band] > 165).mean()
            lanes[shot] = candidates[int(costs.argmin())]
    finally:
        cap.release()
    return lanes
