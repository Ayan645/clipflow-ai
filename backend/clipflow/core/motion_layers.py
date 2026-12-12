"""Bounded, local motion graphics driven by output clock seconds."""

from functools import lru_cache

from clipflow.core.graphics_timeline import EditorialEvent, MotionTrack, MotionKeyframe

from PIL import Image, ImageDraw, ImageFilter

from clipflow.core.typography import load_editorial_font


@lru_cache(maxsize=6)
def headline_plate(text, width, height, left, right, bottom):
    """Lay out an editorial headline once at the target resolution."""
    scale = width / 1080
    font_size = round(90 * scale)
    font = load_editorial_font("Playfair Display", font_size, weight=700)
    while font_size > 14 and font.getlength(text) > right-left-16*scale:
        font_size -= max(1, round(4*scale))
        font = load_editorial_font("Playfair Display", font_size, weight=700)
    title = Image.new("RGBA", (width, height))
    bounds = font.getbbox(text, anchor="ls")
    baseline = min(round(height*.831), bottom-max(0,bounds[3])-round(8*scale))
    y = baseline + bounds[1]
    shadow = Image.new("L", title.size)
    ImageDraw.Draw(shadow).text((left,baseline+2), text, font=font, anchor="ls", fill=220, stroke_width=max(2,round(5*scale)))
    title.putalpha(shadow.filter(ImageFilter.GaussianBlur(max(1.5,6*scale))))
    draw = ImageDraw.Draw(title)
    draw.text((left,baseline), text, font=font, anchor="ls", fill=(252,246,230))
    rule_y = y - round(29*scale)
    draw.rectangle((left,rule_y,left+round(100*scale),rule_y+max(1,round(3*scale))),fill=(211,167,112))
    return title.crop((0, 0, width, bottom))


@lru_cache(maxsize=12)
def headline_event(text: str, duration: float) -> EditorialEvent:
    exit_time = min(.22, duration*.30)
    return EditorialEvent(
        kind="title", start=0, end=duration, decision=text, reason="Editorial opening label",
        motion=[
            MotionTrack(property="reveal", keys=[MotionKeyframe(time=0,value=.42),
                        MotionKeyframe(time=min(.24,duration*.5),value=1,easing="out_cubic")]),
            MotionTrack(property="opacity", keys=[MotionKeyframe(time=duration-exit_time,value=1),
                        MotionKeyframe(time=duration,value=0)]),
        ],
    )


def editorial_headline(text, time, duration, width, height, left, right, bottom):
    if not text or not 0 <= time < duration:
        return None
    plate = headline_plate(text,width,height,left,right,bottom)
    reveal, opacity = [track.at(time) for track in headline_event(text,duration).motion]
    visible = plate.crop((0, 0, round(left + (right - left) * reveal), plate.height))
    if opacity < 1:
        visible.putalpha(visible.getchannel("A").point(lambda alpha: round(alpha*opacity)))
    layer = Image.new("RGBA", (width, height))
    layer.paste(visible)
    return layer
