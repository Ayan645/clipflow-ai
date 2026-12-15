"""Brief transcript-backed typography over the existing live portrait."""

from dataclasses import replace
from functools import lru_cache

import numpy as np
from PIL import Image, ImageDraw

from clipflow.core.typography import load_editorial_font
from clipflow.core.vox_graphics import plan_offer_terms

CAPTION_LANE = .628


def plan_offer_support(words, duration):
    event = plan_offer_terms(words, duration)
    if event is None or event.sharing_sec is None:
        return event
    # Clear the illustration at any short, isolated reply so the reaction gets the frame.
    for previous, word in zip(words, words[1:]):
        clean_tok = str(word.get("word", "")).strip()
        start = float(word["start"])
        if (
            event.sharing_sec + 0.6 <= start < event.end_sec
            and start - float(previous["end"]) >= 0.22
            and 1 < len(clean_tok) <= 10
            and clean_tok.endswith((".", "!", "?"))
        ):
            return replace(event, end_sec=start)
    return event


def _ease(time, start, duration):
    progress = max(0., min(1., (time-start)/duration))
    return progress * progress * (3 - 2 * progress)


@lru_cache(maxsize=8)
def _typeset(width, height, left, right, top, bottom, amount, term):
    scale = width / 1080
    column = left + round((right-left)*.68)
    label_font = load_editorial_font("Inter", max(10, round(23*scale)), weight=740)
    price_font = load_editorial_font("Playfair Display", max(21, round(150*scale)), weight=780)
    fit = price_font.getlength(amount)
    max_width = column - left - round(12*scale)
    if fit > max_width:
        price_font = load_editorial_font("Playfair Display",
                                        max(12, round(150*scale*max_width/fit)), weight=780)
    term_font = load_editorial_font("Inter", max(11, round(62*scale)), weight=750)
    term_text = term.upper()
    span = term_font.getlength(term_text)
    if span > right-column:
        term_font = load_editorial_font("Inter", max(10, round(62*scale*(right-column)/span)), weight=750)

    def layer(x, label, value, font, color):
        plate = Image.new("RGBA",(width,bottom-top))
        draw = ImageDraw.Draw(plate)
        draw.text((x,round(height*.029)),label,font=label_font,fill=(220,185,139,255),anchor="ls")
        draw.text((x,bottom-top-round(height*.012)),value,font=font,fill=color,anchor="ls")
        return np.asarray(plate)

    return (layer(left,"OFFER DISCUSSED",amount,price_font,(254,246,225,255)),
            layer(column,"TERM",term_text,term_font,(254,246,225,255)))


def blend_offer_support(canvas, event, time, *, safe_left, safe_right, safe_bottom, protected_bottom=0):
    """Use only the lower picture. Faces, the live composition and branding remain in place."""
    height,width=canvas.shape[:2]
    entered=_ease(time,event.start_sec,.26)
    leaving=1-_ease(time,event.end_sec-.21,.21)
    amount_opacity=entered*leaving
    if not amount_opacity:
        return canvas

    bottom=min(height-safe_bottom,height-protected_bottom)
    top=max(round(height*.65),bottom-round(height*.13))
    if bottom-top < height*.083 or safe_right-safe_left < width*.4:
        return canvas
    amount, term=_typeset(width,height,safe_left,safe_right,top,bottom,event.headline,event.sublabel)
    region=canvas[top:bottom]
    # Gradual backing in the number band, with no opaque card or mask over the speaker.
    falloff=np.sin(np.linspace(0,np.pi,len(region),dtype=np.float32))[:,None,None]
    region[:]=region*(1-falloff*amount_opacity*.49)
    for plate, progress in (
        (amount, entered),
        (term, _ease(time,event.sharing_sec,.32) if event.sharing_sec is not None else 0.),
    ):
        opacity=plate[:,:,3,None].astype(np.float32)*(progress*leaving/255.)
        region[:]=plate[:,:,:3][:,:,::-1]*opacity+region*(1-opacity)
    line_width=round((safe_right-safe_left)*entered)
    line_y=top+round(height*.007)
    line=canvas[line_y:line_y+max(1,height//1050),safe_left:safe_left+line_width]
    line[:]=line*(1-leaving*.88)+np.array((113,158,205))*leaving*.88
    return canvas
