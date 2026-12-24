#!/usr/bin/env python3
"""Bake dish photos for the kitchen display.

  python3 grade_photos.py oats.jpg breakfast --focus 0.55 0.40

Writes img/<name>-hero.webp (632x352), -side.webp (292x556) and -thumb.webp (176x176).
Photo black is lifted to the canvas colour, so a dark photo has no visible edge on
screen and the Hub never has to blend or blur anything. Needs: pip install pillow numpy
"""
import argparse, os
import numpy as np
from PIL import Image

CANVAS = np.array([0x15, 0x13, 0x10]) / 255.0          # --canvas
SIZES = {"hero": (632, 352), "side": (292, 556), "thumb": (176, 176)}

def grade(a, gain=1.12):
    lum = a @ np.array([.2126, .7152, .0722])
    shadow = np.clip(1 - lum / .22, 0, 1)[..., None]
    a = a * (1 - shadow * .85) + lum[..., None] * np.array([1.06, 1.0, .90]) * shadow * .85   # neutral-warm shadows
    a = np.clip(a * gain, 0, 1)
    a = np.where(a > .5, 1 - (1 - a) ** 1.12 * .5 ** -.12, a)                                  # soft shoulder
    black = .018
    a = np.clip((a - black) / (1 - black), 0, 1)
    return CANVAS + (1 - CANVAS) * a                                                           # black becomes canvas

def crop(im, w, h, fx, fy, zoom=1.0):
    s = max(w / im.width, h / im.height) * zoom
    cw, ch = w / s, h / s
    x = min(max(im.width * fx - cw / 2, 0), im.width - cw)
    y = min(max(im.height * fy - ch / 2, 0), im.height - ch)
    return im.resize((w, h), Image.LANCZOS, box=(x, y, x + cw, y + ch))

def bake(im, name, focus, out, gain=1.12):
    os.makedirs(out, exist_ok=True)
    for kind, (w, h) in SIZES.items():
        fx, fy = focus.get(kind, focus["all"])[:2]
        zoom = (focus.get(kind) or (0, 0, 1))[2] if len(focus.get(kind, ())) > 2 else 1.0
        a = grade(np.asarray(crop(im, w, h, fx, fy, zoom)).astype(float) / 255, gain)
        Image.fromarray((np.clip(a, 0, 1) * 255).round().astype("uint8")).save(f"{out}/{name}-{kind}.webp", quality=86, method=6)

if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("photo"); p.add_argument("name")
    p.add_argument("--focus", nargs=2, type=float, default=[.5, .5], help="what to keep in frame, 0 to 1 from top left")
    p.add_argument("--gain", type=float, default=1.12); p.add_argument("--out", default="img")
    a = p.parse_args()
    bake(Image.open(a.photo).convert("RGB"), a.name, {"all": tuple(a.focus)}, a.out, a.gain)
