"""Bounded, local measurements of recurring text and picture movement in a reference."""
import csv
import io
import shutil
import subprocess

import cv2
import numpy as np


def text_lines(frame,ocr):
    h,w=frame.shape[:2]
    data=cv2.imencode(".png",frame)[1].tobytes()
    try:
        run=subprocess.run([ocr,"stdin","stdout","--psm","11","tsv"],input=data,capture_output=True,timeout=6)
    except subprocess.TimeoutExpired:
        return None
    if run.returncode:
        return None
    lines={}
    for row in csv.DictReader(io.StringIO(run.stdout.decode(errors="replace")),delimiter="\t"):
        if not row["text"].strip() or float(row["conf"])<65:
            continue
        key=(row["block_num"],row["par_num"],row["line_num"])
        lines.setdefault(key,[]).append(row)
    observations=[]
    for rows in lines.values():
        left=min(int(r["left"]) for r in rows); top=min(int(r["top"]) for r in rows)
        right=max(int(r["left"])+int(r["width"]) for r in rows); bottom=max(int(r["top"])+int(r["height"]) for r in rows)
        cx=(left+right)/(2*w);cy=(top+bottom)/(2*h)
        if not .20<cx<.80 or not .25<cy<.87 or (bottom-top)/h<.017:
            continue
        pixels=frame[top:bottom,left:right]
        gray=cv2.cvtColor(pixels,cv2.COLOR_BGR2GRAY)
        fg=pixels[gray>=np.percentile(gray,90)]
        observations.append(dict(text=" ".join(r["text"] for r in rows),words=len(rows),
            box=[round(left/w,3),round(top/h,3),round(right/w,3),round(bottom/h,3)],
            y=round(cy,3),height=round((bottom-top)/h,3),
            bright_rgb=np.median(fg,axis=0)[::-1].astype(int).tolist()))
    return observations


def inspect_bursts(path,duration,*,include_timeline_inputs=False):
    ocr=shutil.which("tesseract")
    cap=cv2.VideoCapture(str(path))
    samples=[]; motion=[]; changes=[]; attempted=0
    try:
        for fraction in (.12,.47,.82):
            previous=None
            previous_t=None
            prev_lines=[]
            for n in range(6):
                t=min(max(0,duration-.05),max(0,duration-1.4)*fraction+n*.22)
                cap.set(cv2.CAP_PROP_POS_MSEC,t*1000)
                ok,image=cap.read()
                if not ok: continue
                h,w=image.shape[:2]
                image=cv2.resize(image,(round(w*960/max(w,h)),round(h*960/max(w,h))),interpolation=cv2.INTER_AREA)
                gray=cv2.cvtColor(image,cv2.COLOR_BGR2GRAY)
                lines=text_lines(image,ocr) if ocr else None
                ocr_succeeded=lines is not None
                if ocr_succeeded: attempted+=1
                lines=lines or []
                for line in lines:
                    for old in prev_lines:
                        if (line["text"].casefold()!=old["text"].casefold() and abs(line["y"]-old["y"])<.028
                                and abs(line["height"]-old["height"])<.02
                                and abs(sum(line["box"][::2])-sum(old["box"][::2]))<.13):
                            changes.append(dict(t=round(t,3),**line))
                            break
                samples.append(dict(t=round(t,3),lines=lines))
                if include_timeline_inputs:
                    samples[-1]["ocr_succeeded"] = ocr_succeeded
                if previous is not None:
                    pts=cv2.goodFeaturesToTrack(previous,90,.02,6)
                    if pts is not None and len(pts)>=8:
                        nxt,status,_=cv2.calcOpticalFlowPyrLK(previous,gray,pts,None)
                        a,b=pts[status.ravel()==1],nxt[status.ravel()==1]
                        if len(a)>=8:
                            m,inliers=cv2.estimateAffinePartial2D(a,b)
                            if m is not None and np.mean(inliers)>.60:
                                motion.append(dict(t=round(t,3),scale_ratio=round(float(np.hypot(*m[0,:2])),4),
                                    median_flow_px=round(float(np.median(np.linalg.norm(a-b,axis=2))),2)))
                                if include_timeline_inputs:
                                    height,width=gray.shape
                                    center=np.array([width/2,height/2,1])
                                    dx,dy=m @ center - center[:2]
                                    motion[-1].update(from_sec=round(previous_t,3),
                                                      center_displacement_xy=[round(dx/width,4),round(dy/height,4)])
                previous=gray
                previous_t=t
                if lines:
                    prev_lines=lines
    finally: cap.release()
    # Require multiple distinct replacements in a consistent lane. Fixed logos and isolated
    # product titles alone do not establish caption style.
    lane=max(([e for e in changes if abs(e["y"]-c["y"])<.035] for c in changes),key=len,default=[])
    supported=len(set(e["text"].casefold() for e in lane))>=3 and len({int(e["t"]*10) for e in lane})>=3
    # Scattered OCR misses on motion-blurred words can break an otherwise stable caption lane.
    # Look for replacements in multiple bursts at the same anchor, size and vertical position.
    if not supported:
        reading = [dict(line, t=sample["t"], burst=index//6)
                   for index,sample in enumerate(samples) for line in sample["lines"]
                   if any(sum(ch.isalpha() for ch in token)>=2 for token in line["text"].split())]
        for anchor in reading:
            near = [line for line in reading if abs(line["y"]-anchor["y"])<.012
                    and abs(line["height"]-anchor["height"])<.016
                    and abs(sum(line["box"][::2])-sum(anchor["box"][::2]))<.14]
            if len({line["burst"] for line in near})>=2 and len({line["text"].casefold() for line in near})>=4:
                lane, supported = near, True
                break
    return dict(samples=samples,ocr_frames=attempted,sample_interval_sec=.22,motion=motion,
                caption_evidence="recurring changing text" if supported else ("no recurring caption evidence" if attempted else "OCR unavailable"),
                approximate_words=float(np.median([e["words"] for e in lane])) if supported else None,
                caption_center_y=float(np.median([e["y"] for e in lane])) if supported else None,
                caption_height=float(np.median([e["height"] for e in lane])) if supported else None)
