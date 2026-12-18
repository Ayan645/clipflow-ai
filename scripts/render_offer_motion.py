"""Render an original, motion-only cut against the authorized offer dialogue."""

import argparse
from functools import lru_cache
import json
import math
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory

import cv2
import numpy as np
from PIL import Image, ImageDraw

from clipflow.core.typography import load_editorial_font


W, H = 720, 1280
INK = "#0A1A1A"
PAPER = "#EAE7D8"
MINT = "#DAF378"
FADED = "#92AEAA"
FPS = 30
DURATION = 16.52


def ease(t, start, end):
    x = min(1., max(0., (t-start)/(end-start)))
    return 1-(1-x)**3


@lru_cache(maxsize=80)
def face(size, family="Inter", weight=690):
    return load_editorial_font(family, size, weight=weight)


def fit(draw, point, text, size, color, width=600, family="Inter", anchor="ls", weight=730):
    font = face(size, family, weight)
    measured = font.getlength(text)
    if measured > width:
        font = face(int(size*width/measured), family, weight)
    draw.text(point, text, font=font, fill=color, anchor=anchor)


def line(draw, a, b, color, width=1):
    draw.line((a,b), fill=color, width=width)


def label(draw, point, text, color=FADED):
    fit(draw, point, text, 19, color, weight=650)


@lru_cache(maxsize=16)
def stock(index, light=False):
    rng = np.random.default_rng(95+index)
    y, x = np.ogrid[:H,:W]
    glow = np.exp(-((x-410)**2/240000+(y-425)**2/350000))[:,:,None]
    grain = rng.normal(0,1.05,(H,W,1))
    base = np.array([224,222,207] if light else [9,19,21])
    tint = np.array([12,13,10] if light else [12,30,24])
    return Image.fromarray(np.clip(base+glow*tint+grain,0,255).astype(np.uint8))


def masthead(draw, chapter, light=False):
    foreground = "#405952" if light else FADED
    label(draw, (54,131), "CRISTIANO RONALDO", foreground)
    fit(draw, (666,131), "INTERVIEW EXCERPT", 17, foreground, anchor="rs")
    line(draw,(54,154),(666,154),foreground)
    label(draw,(54,211),chapter,"#344943" if light else MINT)


def footer(draw, t, word, light=False):
    foreground = INK if light else PAPER
    rule = "#8A9B8D" if light else "#516D65"
    y = 1008
    line(draw,(54,y),(666,y),rule)
    line(draw,(54,y),(54+int(612*t/DURATION),y),"#56714C" if light else MINT,3)
    if word and word.casefold().strip(".?!") != "hard":
        fit(draw,(360,960),word,54,foreground,width=570,anchor="ms",weight=790)
    label(draw,(54,1051),"PIERS MORGAN UNCENSORED",rule)


def contour(draw, t):
    for i in range(10):
        radius = 120+i*21
        cx = 524+math.sin(t*.82)*22
        cy = 451+math.cos(t*.66)*23
        draw.ellipse((cx-radius,cy-radius,cx+radius,cy+radius),outline="#2F5950",width=1)
    line(draw,(477,451),(571,451),"#749981")
    line(draw,(524,404),(524,498),"#749981")
    draw.ellipse((514,441,534,461),fill=MINT)


def intro(image, t):
    draw=ImageDraw.Draw(image)
    masthead(draw,"THE QUESTION")
    contour(draw,t)
    reveal = ease(t,0,.45)
    fit(draw,(54,492+int(32*(1-reveal))),"THE",150,PAPER,family="Bebas Neue")
    fit(draw,(54,673+int(40*(1-ease(t,.12,.52)))),"OFFER",224,MINT,family="Bebas Neue")
    line(draw,(55,722),(180,722),MINT,4)
    fit(draw,(54,786),"How easy is it to say no?",31,PAPER,width=548)


@lru_cache(maxsize=1)
def contract():
    card=Image.new("RGB",(540,460),"#ECDCC0")
    d=ImageDraw.Draw(card)
    d.rectangle((0,0,540,17),fill="#446050")
    label(d,(28,74),"OFFER DISCUSSED","#446050")
    line(d,(28,95),(512,95),"#8D9480")
    for i in range(12):
        x=29+i*9
        line(d,(x,387),(x,425),"#527361",1+i%3)
    fit(d,(511,420),"GBP",24,"#3D5A4F",anchor="rs")
    return card


def amount_scene(image,t):
    d=ImageDraw.Draw(image)
    masthead(d,"01 / THE AMOUNT")
    center=368+15*math.sin(t*1.6)
    angle=math.sin(t*2.15)*12
    bottom=798+math.sin(t*1.3)*14
    dst=np.float32([[center-279,327+angle],[center+259,293-angle],
                    [center+279,bottom+angle],[center-252,bottom+34-angle]])
    card=contract().copy()
    pen=ImageDraw.Draw(card)
    values=[(1.565,"350"),(2.265,"350 million"),(3.065,"£350m")]
    value=next(text for time,text in reversed(values) if t>=time)
    fit(pen,(25,284),value,174,"#172821",width=490,family="Playfair Display",weight=740)
    line(pen,(28,340),(max(28,28+int(484*ease(t,1.565,3.325))),340),"#54725D",3)
    src=np.float32([[0,0],[539,0],[539,459],[0,459]])
    warp=cv2.getPerspectiveTransform(src,dst)
    rgb=cv2.warpPerspective(np.asarray(card),warp,(W,H))
    alpha=cv2.warpPerspective(np.full((460,540),255,np.uint8),warp,(W,H))
    shadow=cv2.GaussianBlur(np.roll(alpha,15,axis=0),(0,0),16)
    image.paste("#061210",(0,0,W,H),Image.fromarray(shadow))
    image.paste(Image.fromarray(rgb),(0,0),Image.fromarray(alpha))


@lru_cache(maxsize=1)
def field():
    art=Image.new("RGBA",(650,468))
    d=ImageDraw.Draw(art)
    for index in range(8):
        d.rectangle((25+75*index,23,100+75*index,445),fill=("#1C5648" if index%2 else "#225F4F"))
    d.rectangle((25,23,625,445),outline="#A9C8AB",width=3)
    d.line((325,23,325,445),fill="#A9C8AB",width=2)
    d.ellipse((256,165,394,303),outline="#A9C8AB",width=2)
    for left,right in ((25,128),(522,625)):
        d.rectangle((left,113,right,355),outline="#A9C8AB",width=2)
    return art


def project_field(image, t, progress, rotation=0.):
    f = field().copy()
    d = ImageDraw.Draw(f)
    trail = [(110+415*u, 352-234*u+36*math.sin(u*math.pi)) for u in np.linspace(0,progress,48)]
    d.line(trail,fill=MINT,width=5)
    x,y = trail[-1]
    d.ellipse((x-9,y-9,x+9,y+9),fill=PAPER)
    elevation = math.sin(t*.55)*18
    dst = np.float32([[73,414+rotation],[641,365-elevation],
                     [694,819+rotation],[19,801+elevation]])
    warp = cv2.getPerspectiveTransform(np.float32([[0,0],[649,0],[649,467],[0,467]]),dst)
    layer=Image.fromarray(cv2.warpPerspective(np.asarray(f),warp,(W,H)))
    image.paste(layer.convert("RGB"),(0,0),layer.getchannel("A"))


def pitch(image,t):
    d=ImageDraw.Draw(image)
    masthead(d,"02 / THE TERM")
    project_field(image,t,ease(t,3.72,6.35))
    if t>=5.405:
        fit(d,(55,401),"2 YEARS",146,PAPER,family="Bebas Neue")
    elif t>=4.38:
        fit(d,(54,401),"FOOTBALL",131,PAPER,family="Bebas Neue")
    else:
        fit(d,(54,401),"THE TERMS",123,PAPER,family="Bebas Neue")
    if t>=6.025:
        label(d,(55,877),"SAUDI ARABIA",MINT)


@lru_cache(maxsize=1)
def crowd_points():
    # Diagrammatic stands, with no quantitative meaning.
    points = []
    for row in range(8):
        for spot in range(40):
            angle = math.pi * (spot+.35*row)/40
            points.append((row,spot,angle))
    return points


def answer_scene(image,t):
    d=ImageDraw.Draw(image)
    masthead(d,"03 / HIS ANSWER")
    approach = ease(t,9.485,11.1)
    if t < 11.8:
        contour(d,t)
        fit(d,(55,527),"WHY",170,PAPER,family="Bebas Neue")
        fit(d,(54,742),"STAY?",245,MINT,family="Bebas Neue")
        line(d,(55,781),(55+int(525*approach),781),MINT,3)
        return
    progress=ease(t,11.8,15.25)
    project_field(image,t,progress,30*progress)
    # Light up the stands progressively as the answer turns to drawing people in.
    activation=ease(t,13.5,15.62)
    for row,spot,angle in crowd_points():
        if spot/40 > activation:
            continue
        x = 360+(306+row*5)*math.cos(angle)
        y = 570+(226+row*7)*math.sin(angle)
        size = 1+int((spot+row)%3==0)
        color = MINT if (spot+row)%5==0 else "#7BA594"
        d.ellipse((x-size,y-size,x+size,y+size),fill=color)
    if t < 15.00:
        fit(d,(54,397),"STILL PLAY" if t>=14.205 else "THE GAME",136,PAPER,family="Bebas Neue")
    else:
        fit(d,(54,399),"ATTRACT",143,PAPER,family="Bebas Neue")
        if t >= 15.345:
            shift=round(26*(1-ease(t,15.345,15.64)))
            fit(d,(54,548+shift),"PEOPLE",168,MINT,family="Bebas Neue")


def hesitation(image,t):
    d=ImageDraw.Draw(image)
    masthead(d,"THE REACTION",True)
    cue_times=(6.485,7.465,8.525)
    count=sum(t>=time for time in cue_times)
    for index in range(3):
        x=55+205*index
        line(d,(x,731),(x+182,731),"#486557",4 if index<count else 1)
        if index<count:
            line(d,(x,712),(x+23,712),"#486557",4)
    if count:
        step=ease(t,cue_times[count-1],cue_times[count-1]+.185)
        fit(d,(55,678+round(26*(1-step))),"HARD.",206,INK,family="Bebas Neue")
    else:
        line(d,(55,646),(642,646),"#8A9B8D")
    label(d,(55,795),"THE QUESTION LANDS","#405952")


def frame(t, word):
    light = 6.27 <= t < 9.485
    image=stock(int(t*10)%8,light).copy()
    if t<1.565:
        intro(image,t)
    elif t<3.73:
        amount_scene(image,t)
    elif t<6.27:
        pitch(image,t)
    elif light:
        hesitation(image,t)
    else:
        answer_scene(image,t)
    footer(ImageDraw.Draw(image),t,word,light)
    return image


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("audio",type=Path,help="Authorized render with the original interview audio")
    parser.add_argument("timeline",type=Path,help="Matching ClipFlow render JSON")
    parser.add_argument("output",type=Path)
    args=parser.parse_args()
    duration=DURATION
    words=json.loads(args.timeline.read_text())["editorial_plan"]["captions_override"]
    args.output.parent.mkdir(parents=True,exist_ok=True)
    with TemporaryDirectory(dir=args.output.parent) as tmp:
        path=Path(tmp)/"motion.mp4"
        cmd=["ffmpeg","-v","error","-y","-f","rawvideo","-pixel_format","rgb24","-video_size",
             f"{W}x{H}","-framerate",str(FPS),"-i","pipe:0","-i",str(args.audio),"-map","0:v:0",
             "-map","1:a:0","-vf","scale=1080:1920:flags=lanczos,format=yuv420p","-c:v","h264_videotoolbox",
             "-b:v","10M","-color_primaries","bt709","-color_trc","bt709","-colorspace","bt709",
             "-af","apad","-t",str(DURATION),"-c:a","aac","-b:a","192k","-shortest","-movflags","+faststart",str(path)]
        with subprocess.Popen(cmd,stdin=subprocess.PIPE) as process:
            try:
                for i in range(math.ceil(duration*FPS)):
                    t=(i+.5)/FPS
                    word=next((w["word"] for w in words if w["start"]<=t<w["end"]),"")
                    process.stdin.write(frame(t,word).tobytes())
            finally:
                process.stdin.close()
            if process.wait()!=0:
                raise RuntimeError("FFmpeg failed to encode the motion edit")
        path.replace(args.output)


if __name__=="__main__":
    main()
