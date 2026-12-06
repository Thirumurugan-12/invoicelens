"""Scan damage and occlusion. Deterministic given the passed `random.Random`.

apply_damage(img, boxes, level, rng) -> (img, boxes)
    level in clean | light | medium | heavy. Geometric operations (rotation,
    rescale) transform every box: box corners are rotated with the same matrix
    Pillow uses (expand=True) and the axis-aligned bounding box is taken.

occlude(img, boxes, field, rng) -> img
    Paints an opaque ink blot / sticker / correction-tape patch over
    `boxes[field]` (padded by `occlusion_rect`). Apply it *before* damage and
    put the rect in boxes under OCCLUSION_KEY so it is transformed too.
"""
from __future__ import annotations

import io
import math
import random

import numpy as np
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter

DAMAGE_LEVELS = ("clean", "light", "medium", "heavy")
OCCLUSION_KEY = "__occlusion__"

_PARAMS = {
    "light":  dict(rot=0.6, blur=0.35, jpeg=82, noise=3.0, stain=0.0, fold=0.0, contrast=0.96, scale=1.0),
    "medium": dict(rot=1.4, blur=0.7, jpeg=55, noise=6.0, stain=0.6, fold=0.5, contrast=0.88, scale=1.0),
    "heavy":  dict(rot=2.6, blur=1.05, jpeg=35, noise=10.0, stain=1.0, fold=1.0, contrast=0.78, scale=0.82),
}


def _rotate_point(x, y, w, h, nw, nh, angle_deg):
    a = math.radians(angle_deg)
    ca, sa = math.cos(a), math.sin(a)
    dx, dy = x - w / 2.0, y - h / 2.0
    # Pillow rotates counter-clockwise on screen (y axis points down)
    return nw / 2.0 + dx * ca + dy * sa, nh / 2.0 - dx * sa + dy * ca


def rotate_with_boxes(img, boxes, angle, fill=(232, 232, 228)):
    w, h = img.size
    out = img.rotate(angle, resample=Image.BICUBIC, expand=True, fillcolor=fill)
    nw, nh = out.size
    nb = {}
    for k, (x0, y0, x1, y1) in boxes.items():
        pts = [_rotate_point(x, y, w, h, nw, nh, angle) for x, y in ((x0, y0), (x1, y0), (x1, y1), (x0, y1))]
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        nb[k] = (int(math.floor(min(xs))), int(math.floor(min(ys))),
                 int(math.ceil(max(xs))), int(math.ceil(max(ys))))
    return out, nb


def _scale(img, boxes, s):
    w, h = img.size
    nw, nh = max(1, round(w * s)), max(1, round(h * s))
    out = img.resize((nw, nh), Image.LANCZOS)
    fx, fy = nw / w, nh / h
    nb = {k: (int(math.floor(x0 * fx)), int(math.floor(y0 * fy)), int(math.ceil(x1 * fx)), int(math.ceil(y1 * fy)))
          for k, (x0, y0, x1, y1) in boxes.items()}
    return out, nb


def _stain(img, rng):
    w, h = img.size
    over = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(over)
    r = rng.uniform(0.07, 0.13) * w
    cx, cy = rng.uniform(0.15, 0.85) * w, rng.uniform(0.15, 0.85) * h
    col = (140, 92, 40)
    # translucent disc + darker ring (coffee cup), slightly irregular
    for i in range(14):
        rr = r * (1 + 0.04 * math.sin(i * 1.7 + rng.random()))
        d.ellipse((cx - rr, cy - rr * 0.94, cx + rr, cy + rr * 0.94), outline=col + (16,), width=3)
    d.ellipse((cx - r * 0.97, cy - r * 0.91, cx + r * 0.97, cy + r * 0.91), fill=col + (22,))
    over = over.filter(ImageFilter.GaussianBlur(3))
    return Image.alpha_composite(img.convert("RGBA"), over).convert("RGB")


def _fold(img, rng):
    w, h = img.size
    arr = np.asarray(img).astype(np.float32)
    vertical = rng.random() < 0.4
    n = w if vertical else h
    pos = rng.uniform(0.3, 0.7) * n
    idx = np.arange(n, dtype=np.float32)
    shade = 1.0 - 0.16 * np.exp(-((idx - pos) ** 2) / (2 * (n * 0.012) ** 2))
    shade -= 0.05 * np.exp(-((idx - pos - n * 0.03) ** 2) / (2 * (n * 0.03) ** 2))
    if vertical:
        arr *= shade[None, :, None]
    else:
        arr *= shade[:, None, None]
    return Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))


def apply_damage(img, boxes, level, rng: random.Random):
    """Simulate a phone photo / scan. Returns (new_img, new_boxes)."""
    boxes = dict(boxes)
    img = img.convert("RGB")
    if level == "clean" or level not in _PARAMS:
        return img, boxes
    p = _PARAMS[level]
    # draw all random numbers up front in a fixed order (determinism)
    angle = rng.uniform(-p["rot"], p["rot"])
    do_stain = rng.random() < p["stain"]
    do_fold = rng.random() < p["fold"]
    bright = rng.uniform(0.95, 1.04)
    tint = rng.uniform(0.0, 1.0)
    noise_seed = rng.randrange(2**32)
    stain_rng = random.Random(rng.randrange(2**32))
    fold_rng = random.Random(rng.randrange(2**32))

    # paper tone
    if tint > 0.3:
        arr = np.asarray(img).astype(np.float32)
        arr *= np.array([1.0, 0.985, 0.95], dtype=np.float32)
        img = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))
    if do_stain:
        img = _stain(img, stain_rng)
    if do_fold:
        img = _fold(img, fold_rng)
    if p["scale"] != 1.0:
        img, boxes = _scale(img, boxes, p["scale"])
    img, boxes = rotate_with_boxes(img, boxes, angle)
    img = ImageEnhance.Contrast(img).enhance(p["contrast"])
    img = ImageEnhance.Brightness(img).enhance(bright)
    img = img.filter(ImageFilter.GaussianBlur(p["blur"]))
    arr = np.asarray(img).astype(np.float32)
    arr += np.random.default_rng(noise_seed).normal(0, p["noise"], arr.shape).astype(np.float32)
    img = Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=p["jpeg"])
    buf.seek(0)
    img = Image.open(buf).convert("RGB")
    return img, boxes


def occlusion_rect(box, size, pad=8):
    x0, y0, x1, y1 = box
    w, h = size
    return (max(0, x0 - pad - 4), max(0, y0 - pad), min(w, x1 + pad + 4), min(h, y1 + pad))


def occlude(img, boxes, field, rng: random.Random):
    """Hide `boxes[field]` with an opaque patch. Returns the new image."""
    img = img.convert("RGB").copy()
    rx0, ry0, rx1, ry1 = occlusion_rect(boxes[field], img.size)
    kind = rng.choice(["ink", "sticker", "tape"])
    d = ImageDraw.Draw(img)
    if kind == "ink":
        col = (rng.randint(15, 40), rng.randint(20, 45), rng.randint(70, 110))
        d.rectangle((rx0, ry0, rx1, ry1), fill=col)
        # irregular blobby edge outside the rectangle (never inside -> fully opaque core)
        for _ in range(10):
            ex = rng.uniform(rx0, rx1)
            ey = rng.choice([ry0, ry1])
            r = rng.uniform(4, 11)
            d.ellipse((ex - r, ey - r, ex + r, ey + r), fill=col)
        for _ in range(3):
            ex = rng.choice([rx0, rx1])
            ey = rng.uniform(ry0, ry1)
            r = rng.uniform(4, 9)
            d.ellipse((ex - r, ey - r, ex + r, ey + r), fill=col)
    elif kind == "sticker":
        d.rectangle((rx0 + 3, ry0 + 3, rx1 + 3, ry1 + 3), fill=(190, 190, 185))  # shadow
        d.rectangle((rx0, ry0, rx1, ry1), fill=(250, 226, 92), outline=(220, 190, 60))
        for k in range(rx0 + 6, rx1 - 4, 7):
            d.line([(k, ry0 + 4), (k, ry1 - 4)], fill=(236, 210, 80), width=1)
    else:  # correction tape
        d.rectangle((rx0, ry0, rx1, ry1), fill=(246, 246, 244), outline=(225, 225, 222))
    return img
