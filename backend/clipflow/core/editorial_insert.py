"""Source-preserving editorial inserts composited from independent layers."""

from functools import lru_cache

import cv2
import numpy as np
from PIL import Image, ImageDraw

from clipflow.core.typography import load_editorial_font


@lru_cache(maxsize=3)
def _offer_layout(width, height, amount, term, safe_left, safe_right, safe_top):
    scale = width / 1080
    left = max(safe_left, round(width * .069))
    right = min(safe_right, round(width * .90))
    top = max(safe_top, round(height * .118))

    # Cached paper, header and registration rules form the backing layer.
    vellum = Image.new("RGB", (width, height), (237, 226, 209))
    draw = ImageDraw.Draw(vellum)
    draw.rectangle((0, 0, width, round(height*.036)), fill=(99, 34, 39))
    draw.line((left, top, right, top), fill=(99, 34, 39), width=max(1, round(4*scale)))
    label_font = load_editorial_font("Inter", max(11, round(32*scale)), weight=750)
    caption_font = load_editorial_font("Inter", max(13, round(59*scale)), weight=700)
    draw.text((left, top+round(20*scale)), "THE OFFER", font=label_font, fill=(99, 34, 39))
    draw.line((left, round(height*.769), right, round(height*.769)),
              fill=(99, 34, 39), width=max(1, round(2*scale)))

    size = max(28, round(238*scale))
    amount_font = load_editorial_font("Playfair Display", size, weight=755)
    fit = amount_font.getlength(amount)
    if fit > right-left:
        amount_font = load_editorial_font("Playfair Display", round(size*(right-left)/fit), weight=755)
    title = Image.new("RGBA", (width, round(height*.40)))
    ImageDraw.Draw(title).text((left, round(height*.302)), amount, font=amount_font,
                               anchor="ls", fill=(37, 24, 27, 255))
    detail = Image.new("RGBA", (width, round(height*.40)))
    ImageDraw.Draw(detail).text((left, round(height*.346)), term.upper(), font=caption_font,
                                anchor="ls", fill=(99, 34, 39, 255))

    grain = np.random.default_rng(2461).normal(0., 1.45, (height,width,1))
    paper = np.clip(np.asarray(vellum) + grain, 0, 255).astype(np.uint8)[:,:,::-1].copy()
    return paper, _ink_region(title), _ink_region(detail)


def _ink_region(layer):
    x0,y0,x1,y1 = layer.getbbox()
    rgba = np.asarray(layer.crop((x0,y0,x1,y1)))
    return x0,y0,rgba[:,:,:3][:,:,::-1],rgba[:,:,3]


def _reveal_ink(canvas, region, progress):
    x,y,ink,alpha = region
    width = round(alpha.shape[1]*(1 - (1-progress)**3))
    if not width:
        return
    height = alpha.shape[0]
    opacity = alpha[:,:width,None].astype(np.float32) / 255
    target = canvas[y:y+height,x:x+width]
    target[:] = ink[:,:width]*opacity + target*(1-opacity)


def offer_coverage(event, time):
    """Measure horizontal coverage so captions can follow the plate under their anchor."""
    phase = max(0., min(1., (time-event.start_sec)/.19, (event.end_sec-time)/.16))
    return 1 - (1-phase)**3


def offer_insert(canvas, original, event, time, *, safe_left, safe_right, safe_top, protected_bottom=0):
    """Show the whole camera inside a print layout while the two terms are revealed."""
    height,width = canvas.shape[:2]
    coverage = offer_coverage(event, time)
    if coverage <= 0:
        return canvas
    paper, amount, term = _offer_layout(width,height,event.headline,event.sublabel,safe_left,safe_right,safe_top)
    composed = paper.copy()
    window_width = round(width*.90)
    window_height = min(round(height*.29), round(original.shape[0]*window_width/original.shape[1]))
    window_width = min(window_width, round(original.shape[1]*window_height/original.shape[0]))
    window_x = (width-window_width)//2
    window_y = round(height*.378)
    composed[window_y:window_y+window_height,window_x:window_x+window_width] = cv2.resize(
        original,(window_width,window_height),interpolation=cv2.INTER_AREA)
    _reveal_ink(composed, amount, min(1., (time-event.start_sec)/.29))
    if event.sharing_sec is not None and time >= event.sharing_sec:
        _reveal_ink(composed, term, min(1., (time-event.sharing_sec)/.32))
    if protected_bottom:
        composed[-protected_bottom:] = canvas[-protected_bottom:]
    if coverage < 1:
        # Reveal the spatial layers through a moving edge, so faces never cross-dissolve.
        boundary = round(width * coverage)
        composed[:,boundary:] = canvas[:,boundary:]
    return composed
