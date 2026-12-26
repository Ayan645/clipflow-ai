"""Local layered graphics for validated EditorialEvents.

Coordinates are normalized against a 540 × 960 design plate. All times are seconds.
The renderer accepts arrays registered by its caller. Timeline data cannot open files.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import logging
from math import cos, exp, radians, sin
from pathlib import Path
from typing import Annotated, Any, Literal

import cv2
import numpy as np
from PIL import Image, ImageDraw
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from clipflow.core.graphics_timeline import EditorialEvent
from clipflow.core.person_roto import extract_person_mattes
from clipflow.core.sound_design import SUPPORTED_SFX
from clipflow.core.typography import contains_devanagari, load_editorial_font

logger = logging.getLogger(__name__)
DESIGN_W, DESIGN_H = 540, 960
Unit = Annotated[float, Field(ge=0, le=1)]
Coord = Annotated[float, Field(ge=-2, le=2)]
Color = tuple[Annotated[int, Field(ge=0, le=255)], Annotated[int, Field(ge=0, le=255)], Annotated[int, Field(ge=0, le=255)]]
Bounds = tuple[Unit, Unit, Unit, Unit]


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, frozen=True)


class Key(Model):
    t: float = Field(ge=0, le=3600)
    value: float = Field(ge=-720, le=720)
    ease: Literal["linear", "hold", "in_out", "bezier", "overshoot", "spring"] = "linear"
    bezier: tuple[Unit, Coord, Unit, Coord] = (.22, .82, .25, 1)


def _cubic(u: float, a: float, b: float) -> float:
    return 3 * (1-u)**2 * u * a + 3 * (1-u) * u**2 * b + u**3


def _ease(u: float, key: Key) -> float:
    if u <= 0 or u >= 1:
        return u
    if key.ease == "hold":
        return 0
    if key.ease == "in_out":
        return u*u*(3-2*u)
    if key.ease == "overshoot":
        p = u-1
        return 1 + 2.5*p**3 + 1.5*p**2
    if key.ease == "spring":
        return 1 - exp(-7*u)*cos(10*u)*(1-u)
    if key.ease == "bezier":
        x1, y1, x2, y2 = key.bezier
        lo, hi = 0., 1.
        for _ in range(15):
            mid = (lo+hi)/2
            if _cubic(mid, x1, x2) < u:
                lo = mid
            else:
                hi = mid
        return _cubic((lo+hi)/2, y1, y2)
    return u


def sample(keys: list[Key], time: float, default: float) -> float:
    if not keys:
        return default
    if time <= keys[0].t:
        return keys[0].value
    for left, right in zip(keys, keys[1:]):
        if time < right.t:
            u = _ease((time-left.t)/(right.t-left.t), right)
            return left.value + (right.value-left.value)*u
    return keys[-1].value


Property = Literal["x", "y", "scale", "scale_x", "scale_y", "rotation", "opacity", "reveal", "depth", "sample_x", "sample_y"]


class Layer(Model):
    id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,48}$")
    kind: Literal["group", "rect", "ellipse", "path", "text", "asset", "sample", "roto_fg"]
    parent: str | None = None
    start: float = Field(default=0, ge=0)
    end: float | None = Field(default=None, gt=0)
    x: Coord = 0
    y: Coord = 0
    size: tuple[Annotated[float, Field(gt=0, le=1.8)], Annotated[float, Field(gt=0, le=1.8)]] = (.3, .1)
    anchor: tuple[Unit, Unit] = (.5, .5)
    depth: float = Field(default=0, ge=-.75, le=2)
    opacity: Unit = 1
    color: Color = (244, 237, 225)
    stroke: float = Field(default=0, ge=0, le=24)
    points: list[tuple[Unit, Unit]] = Field(default_factory=list, max_length=72)
    dash: float = Field(default=0, ge=0, le=72)
    text: str = Field(default="", max_length=100)
    font: Literal["Inter", "Montserrat", "Playfair Display", "Cormorant Garamond", "Bebas Neue"] = "Inter"
    font_px: int = Field(default=44, ge=9, le=180)
    tracking: float = Field(default=0, ge=-3, le=24)
    stagger: float = Field(default=0, ge=0, le=.4)
    asset: str | None = Field(default=None, pattern=r"^[a-zA-Z0-9_-]{1,48}$")
    matte: str | None = Field(default=None, pattern=r"^[a-zA-Z0-9_-]{1,48}$")
    source_rect: Bounds | None = None
    quad: tuple[tuple[Coord, Coord], tuple[Coord, Coord], tuple[Coord, Coord], tuple[Coord, Coord]] | None = None
    clip: Literal["none", "ellipse", "rect"] = "none"
    feather: float = Field(default=0, ge=0, le=16)
    blur: float = Field(default=0, ge=0, le=16)
    shadow: float = Field(default=0, ge=0, le=16)
    light_wrap: float = Field(default=0.0, ge=0.0, le=1.0)
    contour_px: int = Field(default=0, ge=0, le=12)
    contour_color: Color = (240, 240, 245)
    blend: Literal["normal", "screen", "multiply", "add"] = "normal"
    tracks: dict[Property, Annotated[list[Key], Field(min_length=1, max_length=96)]] = Field(default_factory=dict)

    @model_validator(mode="after")
    def valid_layer(self):
        if self.end is not None and self.end <= self.start:
            raise ValueError("Layer duration must be positive")
        if any(a.t >= b.t for keys in self.tracks.values() for a, b in zip(keys, keys[1:])):
            raise ValueError("Animation keys must increase in time")
        if self.kind == "sample" and (self.source_rect is None or not _valid_rect(self.source_rect)):
            raise ValueError("Sample layer requires a nonempty source rectangle")
        if self.kind == "asset" and not self.asset:
            raise ValueError("Asset layer needs a registered asset key")
        if self.kind == "path" and len(self.points) < 2:
            raise ValueError("Paths require at least two points")
        if self.quad and not cv2.isContourConvex(np.array(self.quad, np.float32)):
            raise ValueError("Perspective quad must be convex and ordered")
        return self


def _valid_rect(box):
    return box[0] < box[2] and box[1] < box[3]


class Composition(Model):
    version: Literal[1] = 1
    event_id: str | None = Field(default=None, pattern=r"^[a-zA-Z0-9_-]{1,64}$")
    graphic_type: str = Field(default="layered_graphic", max_length=60)
    clock: Literal["output", "source"] = "output"
    layers: list[Layer] = Field(min_length=1, max_length=24)
    camera_x: list[Key] = Field(default_factory=list, max_length=96)
    camera_y: list[Key] = Field(default_factory=list, max_length=96)
    camera_zoom: list[Key] = Field(default_factory=list, max_length=96)
    protected: list[Bounds] = Field(default_factory=list, max_length=24)
    quality: Literal["draft", "final"] = "draft"
    fallback: Literal["omit_composition"] = "omit_composition"
    anchor_refs: list[Annotated[str, Field(max_length=100)]] = Field(default_factory=list, max_length=16)
    sound_ref: str | None = Field(default=None, max_length=100)
    # Reviewed contact on the original composition clock, before keep-range edits.
    sound_contact_sec: float | None = Field(default=None, ge=0, le=3600)

    @model_validator(mode="after")
    def valid_hierarchy(self):
        seen = set()
        groups = set()
        for layer in self.layers:
            if layer.id in seen or (layer.parent is not None and layer.parent not in groups):
                raise ValueError("Layer IDs must be unique and parent groups must precede children")
            seen.add(layer.id)
            if layer.kind == "group":
                groups.add(layer.id)
        if any(not _valid_rect(box) for box in self.protected):
            raise ValueError("Protected rectangles must be nonempty")
        if any(a.t >= b.t for keys in (self.camera_x, self.camera_y, self.camera_zoom) for a, b in zip(keys, keys[1:])):
            raise ValueError("Camera keys must increase in time")
        return self


def _translate(x, y):
    return np.array([[1,0,x],[0,1,y],[0,0,1]], dtype=np.float64)


def _size(layer):
    return max(2, round(layer.size[0]*DESIGN_W)), max(2, round(layer.size[1]*DESIGN_H))


def _draw_path(draw, layer, w, h, reveal):
    pts = [(x*(w-1), y*(h-1)) for x,y in layer.points]
    lengths = [float(np.hypot(b[0]-a[0],b[1]-a[1])) for a,b in zip(pts,pts[1:])]
    remaining = sum(lengths)*reveal
    thick = max(1, round(layer.stroke))
    for (ax,ay),(bx,by),length in zip(pts,pts[1:],lengths):
        if remaining <= 0:
            break
        if length <= 1e-5:
            continue
        distance = min(remaining,length)
        offset = 0.
        step = layer.dash*1.8 if layer.dash else distance
        while offset < distance:
            tip = min(distance, offset+layer.dash) if layer.dash else distance
            draw.line((ax+(bx-ax)*offset/length, ay+(by-ay)*offset/length,
                       ax+(bx-ax)*tip/length, ay+(by-ay)*tip/length),
                      fill=(*layer.color,255),width=thick)
            offset += step
        remaining -= length


@lru_cache(maxsize=96)
def _raster(key: str, bucket: int, stagger_frame: int = -1) -> np.ndarray:
    layer = Layer.model_validate_json(key)
    w,h = _size(layer)
    image = Image.new("RGBA", (w,h))
    d = ImageDraw.Draw(image)
    color = (*layer.color,255)
    reveal = bucket/32
    if layer.kind == "rect":
        d.rounded_rectangle((0,0,w-1,h-1), radius=min(9,w//10,h//10), fill=None if layer.stroke else color,
                            outline=color if layer.stroke else None,width=max(1,round(layer.stroke)))
    elif layer.kind == "ellipse":
        d.ellipse((0,0,w-1,h-1), fill=None if layer.stroke else color,
                  outline=color if layer.stroke else None,width=max(1,round(layer.stroke)))
    elif layer.kind == "path":
        _draw_path(d,layer,w,h,reveal)
    elif layer.kind == "text":
        dev = contains_devanagari(layer.text)
        size = layer.font_px
        f = load_editorial_font(layer.font,size,weight=700,devanagari=dev)
        tracking = layer.tracking if layer.text.isascii() else 0
        while size > 8 and (f.getlength(layer.text)+max(0,len(layer.text)-1)*abs(tracking)>w-6 or f.getbbox(layer.text)[3]>h-4):
            size -= 2
            f = load_editorial_font(layer.font,size,weight=700,devanagari=dev)
        if layer.text.isascii() and (tracking or stagger_frame >= 0):
            x = (w-f.getlength(layer.text)-tracking*(len(layer.text)-1))/2
            for i,ch in enumerate(layer.text):
                p = min(1,max(0,(stagger_frame/48-i*layer.stagger)/.21)) if stagger_frame >= 0 else 1
                d.text((x,h/2+(1-p)*10),ch,anchor="lm",font=f,fill=(*layer.color,round(p*255)))
                x += f.getlength(layer.text[:i+1])-f.getlength(layer.text[:i])+tracking
        else:
            d.text((w/2,h/2),layer.text,anchor="mm",font=f,fill=color)
    if layer.kind not in {"path"} and bucket < 32:
        d.rectangle((round(w*reveal),0,w,h), fill=(0,0,0,0))
    return np.asarray(image)[:,:,[2,1,0,3]]


@dataclass
class Cue:
    event: EditorialEvent
    composition: Composition
    layers: tuple[tuple[Layer, str], ...]


class Compositor:
    """Paint validated events onto the existing BGR picture, before captions/branding."""

    def __init__(self, events, assets=None, *, roto_cache_dir: Path | None = None):
        self.assets = assets or {}
        self.roto_cache_dir = Path(roto_cache_dir) if roto_cache_dir is not None else None
        self.cues = []
        for event in events:
            spec = event.payload.get("composition")
            if spec is None:
                continue
            try:
                composition = Composition.model_validate(spec)
                for layer in composition.layers:
                    for name in (layer.asset, layer.matte):
                        if name is None:
                            continue
                        image = self.assets.get(name)
                        if not isinstance(image,np.ndarray) or image.dtype != np.uint8 or image.ndim != 3 or image.shape[2] != 4:
                            raise ValueError("Composition needs a registered BGRA asset or matte")
                        if not image.size or image.shape[0]*image.shape[1] > 4_200_000:
                            raise ValueError("Asset exceeds local raster limit")
                        if layer.kind == "roto_fg" and name == layer.matte and not image[:, :, 3].any():
                            raise ValueError("Foreground matte has no subject coverage")
                self.cues.append(Cue(event,composition,tuple((layer,layer.model_dump_json()) for layer in composition.layers)))
            except (ValueError, ValidationError) as exc:
                logger.warning("Skipping composition %s: %s",event.decision,str(exc).splitlines()[0])

    def _get_live_roto(self, pristine: np.ndarray, quality: str) -> np.ndarray | None:
        if self.roto_cache_dir is None:
            return None
        return extract_person_mattes(
            [pristine],
            self.roto_cache_dir,
            quality="accurate" if quality == "final" else "balanced",
        )[0]

    def apply(self, canvas: np.ndarray, time: float) -> np.ndarray:
        active = [cue for cue in self.cues if cue.event.start <= time < cue.event.end]
        if not active:
            return canvas
        h,w = canvas.shape[:2]
        px = np.diag([w/DESIGN_W,h/DESIGN_H,1])
        needs_pristine = any(layer.kind in {"sample", "roto_fg"} for cue in active for layer, _ in cue.layers)
        pristine = canvas.copy() if needs_pristine else canvas
        # Share segmentation within this picture only. A different frame or
        # preview seek can have different pixels at the same nominal time.
        live_masks: dict[str, np.ndarray | None] = {}
        for cue in active:
            t = time-cue.event.start+cue.event.motion_offset
            spec = cue.composition
            if any(layer.kind == "roto_fg" and not layer.matte for layer, _ in cue.layers):
                if spec.quality not in live_masks:
                    live_masks[spec.quality] = self._get_live_roto(pristine, spec.quality)
                if live_masks[spec.quality] is None:
                    continue
            transforms = {}
            cam_x = sample(spec.camera_x,t,0)*DESIGN_W
            cam_y = sample(spec.camera_y,t,0)*DESIGN_H
            cam_z = min(1.6,max(.6,sample(spec.camera_zoom,t,1)))
            for layer,key in cue.layers:
                tp = t-layer.start
                if tp < 0 or (layer.end is not None and t >= layer.end):
                    continue
                if layer.parent and layer.parent not in transforms:
                    continue
                get = lambda prop, default: sample(layer.tracks.get(prop,[]),tp,default)
                opacity = np.clip(get("opacity",layer.opacity),0,1)
                angle = radians(get("rotation",0))
                scale = np.clip(get("scale",1),.02,8)
                sx = scale*np.clip(get("scale_x",1),.02,8)
                sy = scale*np.clip(get("scale_y",1),.02,8)
                matrix = _translate(get("x",layer.x)*DESIGN_W,get("y",layer.y)*DESIGN_H) @ np.array(
                    [[cos(angle)*sx,-sin(angle)*sy,0],[sin(angle)*sx,cos(angle)*sy,0],[0,0,1]])
                depth = np.clip(get("depth",layer.depth),-.75,2)
                if layer.parent:
                    parent, parent_alpha, parent_depth = transforms[layer.parent]
                    matrix = parent @ matrix
                    opacity *= parent_alpha
                    depth = np.clip(depth+parent_depth,-.75,2)
                if layer.kind == "group":
                    transforms[layer.id] = (matrix,opacity,depth)
                    continue
                if opacity <= .002:
                    continue
                gain = 1/(1+depth)
                zoom = np.clip(1+(cam_z-1)*gain,.25,2.4)
                camera = _translate(DESIGN_W/2,DESIGN_H/2) @ np.diag([zoom,zoom,1]) @ _translate(
                    -DESIGN_W/2-cam_x*gain,-DESIGN_H/2-cam_y*gain)
                if layer.kind == "roto_fg":
                    lw, lh = DESIGN_W, DESIGN_H
                    matte = self.assets[layer.matte][:, :, 3] if layer.matte else live_masks[spec.quality]
                    if matte.shape != (h, w):
                        matte = cv2.resize(matte, (w, h), interpolation=cv2.INTER_LINEAR)
                    image = np.dstack((pristine, matte))
                else:
                    lw, lh = _size(layer)
                    image = self._image(layer,key,tp,get("reveal",1),pristine,
                                        get("sample_x",0),get("sample_y",0))
                    if image is None:
                        continue
                    matte = self.assets[layer.matte][:,:,3] if layer.matte else None
                anchor_x = lw * (0.5 if layer.kind == "roto_fg" else layer.anchor[0])
                anchor_y = lh * (0.5 if layer.kind == "roto_fg" else layer.anchor[1])
                transform = px @ camera @ matrix @ _translate(-anchor_x, -anchor_y)
                if layer.quad is not None:
                    original = np.float32([[0,0],[lw,0],[lw,lh],[0,lh]])
                    quad = np.array(layer.quad,np.float32)*np.float32([lw,lh])
                    transform = transform @ cv2.getPerspectiveTransform(original,quad)
                self._blend(canvas,image,transform,(lw,lh),opacity,layer,spec.protected,matte,spec.quality)
        return canvas

    def _image(self, layer, key, tp, reveal, pristine, dx, dy):
        lw,lh = _size(layer)
        if layer.kind == "asset":
            return self.assets[layer.asset]
        if layer.kind == "sample":
            h,w = pristine.shape[:2]
            x0,y0,x1,y1 = layer.source_rect
            dx = min(1-x1,max(-x0,dx))
            dy = min(1-y1,max(-y0,dy))
            x0,y0,x1,y1 = x0+dx,y0+dy,x1+dx,y1+dy
            roi = pristine[round(y0*h):round(y1*h),round(x0*w):round(x1*w)]
            return cv2.cvtColor(roi,cv2.COLOR_BGR2BGRA) if roi.size else None
        raster = _raster if lw*lh <= 250_000 else _raster.__wrapped__
        return raster(key,min(32,max(0,round(reveal*32))),round(tp*48) if layer.stagger and tp < layer.stagger*len(layer.text)+.22 else -1)

    @staticmethod
    def _blend(canvas,image,matrix,logical_size,opacity,layer,protected,matte,quality):
        h,w = canvas.shape[:2]
        ih,iw = image.shape[:2]
        lw,lh = logical_size
        matrix = matrix @ np.diag([lw/iw,lh/ih,1])
        corners = cv2.perspectiveTransform(np.float32([[[0,0],[iw,0],[iw,ih],[0,ih]]]),matrix)[0]
        if not np.isfinite(corners).all():
            return
        pad = round((max(layer.blur,layer.shadow,layer.contour_px)*3+2)*w/DESIGN_W)
        x0,y0 = np.maximum(0,np.floor(corners.min(axis=0)).astype(int)-pad)
        x1,y1 = np.minimum([w,h],np.ceil(corners.max(axis=0)).astype(int)+pad)
        if x1<=x0 or y1<=y0:
            return
        alpha = image[:,:,3].astype(np.float32)/255
        if matte is not None and layer.kind != "roto_fg":
            alpha *= cv2.resize(matte,(iw,ih),interpolation=cv2.INTER_LINEAR).astype(np.float32)/255
        if layer.clip != "none":
            mask = _clip_alpha(iw,ih,layer.clip,round(layer.feather * iw / max(1,lw),2))
            alpha *= mask
        alpha *= opacity
        inp = np.dstack((image[:,:,:3]*alpha[:,:,None],alpha))
        interpolation = cv2.INTER_CUBIC if quality == "final" else cv2.INTER_LINEAR
        patch = cv2.warpPerspective(inp,_translate(-x0,-y0)@matrix,(x1-x0,y1-y0),flags=interpolation)
        if layer.blur:
            patch = cv2.GaussianBlur(patch,(0,0),max(.25,layer.blur*w/DESIGN_W))
        bg = canvas[y0:y1,x0:x1].astype(np.float32)
        a = patch[:,:,3:4]
        fg = patch[:,:,:3]
        if quality == "final":
            np.clip(a,0,1,out=a)
            np.clip(fg,0,a*255,out=fg)
        if layer.shadow:
            shadow = cv2.GaussianBlur(a[:,:,0],(0,0),max(.25,layer.shadow*w/DESIGN_W))*.36
            bg *= 1-shadow[:,:,None]
        if layer.contour_px > 0 and layer.blend == "normal":
            c_px = max(1, round(layer.contour_px * w / DESIGN_W))
            ker = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (c_px * 2 + 1, c_px * 2 + 1))
            a2 = a[:, :, 0]
            dil = cv2.GaussianBlur(cv2.dilate((a2 > 0.45).astype(np.uint8), ker).astype(np.float32), (3, 3), 0.7)
            ring = np.clip(dil - a2, 0.0, 1.0)[:, :, None]
            # Layer colors are schema RGB; OpenCV canvas is BGR.
            contour_bgr = np.array((layer.contour_color[2], layer.contour_color[1], layer.contour_color[0]), np.float32)[None, None, :]
            bg = bg * (1.0 - ring) + contour_bgr * ring
        if layer.light_wrap > 0.01 and layer.blend == "normal":
            a2 = a[:, :, 0]
            ek = max(5, round(9 * w / DESIGN_W) | 1)
            bk = max(9, round(25 * w / DESIGN_W) | 1)
            inner_edge = np.clip(a2 - cv2.erode(a2, np.ones((ek, ek), np.uint8)), 0.0, 1.0)[:, :, None]
            blurred_bg = cv2.GaussianBlur(bg, (bk, bk), max(1.0, 8.0 * w / DESIGN_W))
            fg = np.clip(fg * (1.0 - inner_edge * layer.light_wrap) + blurred_bg * (inner_edge * layer.light_wrap) * a, 0.0, 255.0)
        if layer.blend == "screen":
            mixed = bg + fg*(1-bg/255)
        elif layer.blend == "multiply":
            mixed = bg*(1-a+fg/255)
        elif layer.blend == "add":
            mixed = bg+fg
        else:
            mixed = bg*(1-a)+fg
        # Apply protection last. Cutting holes in alpha earlier creates an
        # artificial edge that the contour, shadow and light wrap can repaint.
        for left, top, right, bottom in protected:
            ax, ay = max(x0, round(left * w)), max(y0, round(top * h))
            bx, by = min(x1, round(right * w)), min(y1, round(bottom * h))
            if bx > ax and by > ay:
                mixed[ay-y0:by-y0, ax-x0:bx-x0] = canvas[ay:by, ax:bx]
        canvas[y0:y1,x0:x1] = np.clip(np.rint(mixed),0,255).astype(np.uint8)


@lru_cache(maxsize=24)
def _clip_alpha(w,h,kind,feather):
    mask = np.zeros((h,w),np.uint8)
    if kind == "ellipse":
        cv2.ellipse(mask,(w//2,h//2),(max(1,w//2-2),max(1,h//2-2)),0,0,360,255,-1,cv2.LINE_AA)
    else:
        mask[1:-1,1:-1] = 255
    if feather:
        mask = cv2.GaussianBlur(mask,(0,0),max(.25,feather),borderType=cv2.BORDER_CONSTANT)
    return mask.astype(np.float32)/255


def composition_events(raw, keeps, *, allowed=True) -> list[EditorialEvent]:
    """Resolve authored source-clock clips through existing keep segments into output events."""
    if not allowed or not isinstance(raw,list):
        return []
    out = []
    for item in raw[:12]:
        try:
            event = EditorialEvent.model_validate(item)
            spec = Composition.model_validate(event.payload.get("composition"))
            if event.end <= event.start:
                continue
            for keep in keeps:
                source = spec.clock == "source"
                lo,hi = (keep.src_start,keep.src_end) if source else (keep.out_start,keep.out_end)
                start,end = max(lo,event.start),min(hi,event.end)
                if start >= end:
                    continue
                # Output-relative events stay intact across source discontinuities.
                if not source:
                    out_end = keeps[-1].out_end
                    out.append(event.model_copy(update={"end":min(event.end,out_end)}))
                    break
                out.append(event.model_copy(update={
                    "start":keep.out_start+start-lo,
                    "end":keep.out_start+end-lo,
                    "motion_offset":event.motion_offset+start-event.start,
                }))
        except (ValueError, ValidationError):
            continue
    return out


_SOUND_REF_MAP: dict[str, tuple[str, float]] = {
    "detail-contact": ("ui_blip", -20.0),
    "clock-tick": ("ui_blip", -22.0),
    "data-card": ("ui_blip", -21.0),
    "ui_blip": ("ui_blip", -20.0),
    "reveal-hit": ("sub_hit", -17.0),
    "roto-hit": ("sub_hit", -18.0),
    "sub_hit": ("sub_hit", -17.0),
    "freeze-drop": ("tape_stop", -19.0),
    "tape_stop": ("tape_stop", -19.0),
    "lead-in": ("reverse_whoosh", -20.0),
    "reverse_whoosh": ("reverse_whoosh", -20.0),
    "cutaway-snap": ("shutter", -19.0),
    "shutter": ("shutter", -19.0),
}


def composition_sfx_events(events: list[EditorialEvent], duration_sec: float | None = None) -> list[dict[str, Any]]:
    """Map validated Composition.sound_ref hooks onto structural SFX triggers for sound_design mixing."""
    out: list[dict[str, Any]] = []
    seen_times: list[float] = []
    for ev in events:
        spec = ev.payload.get("composition") if isinstance(ev.payload, dict) else None
        if not isinstance(spec, dict):
            continue
        raw_ref = str(spec.get("sound_ref") or "").strip().lower()
        if not raw_ref:
            continue
        if raw_ref in _SOUND_REF_MAP:
            sfx_name, gain_db = _SOUND_REF_MAP[raw_ref]
        elif raw_ref in SUPPORTED_SFX:
            sfx_name, gain_db = raw_ref, -20.0
        else:
            continue
        try:
            contact = Composition.model_validate(spec).sound_contact_sec
        except ValidationError:
            continue
        # Continued fragments inherit animation phase. Only the fragment
        # containing the contact owns its attack, including the legacy start.
        local = (contact or 0.0) - ev.motion_offset
        if local < -1e-9 or local >= ev.end - ev.start - 1e-9:
            continue
        t_ev = ev.start + max(0.0, local)
        if duration_sec is not None and t_ev > max(0.0, duration_sec - 0.06):
            continue
        if any(abs(t_ev - st) < 0.85 for st in seen_times):
            continue
        seen_times.append(t_ev)
        cue = {"t": t_ev, "name": sfx_name, "gain_db": gain_db}
        if contact is not None:
            cue["verified_contact"] = True
        out.append(cue)
    return out
