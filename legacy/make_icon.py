"""Draws Nova's icon (the gold core from the UI) as nova.ico and nova.png.
Run again after changing colors: python make_icon.py"""
import os

import numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
GOLD_HI, GOLD, DEEP, PLUM = (255, 216, 138), (242, 184, 75), (176, 109, 28), (63, 35, 80)
NIGHT, CYAN = (23, 20, 37), (99, 211, 232)


def lerp(a, b, t):
    return a + (b - a) * t


def core(size):
    s = size * 4  # draw big, shrink = smooth edges
    y, x = np.mgrid[0:s, 0:s].astype(np.float32) + 0.5
    c = s / 2
    r = np.hypot(x - c, y - c) / c  # 0 centre .. 1 edge
    img = np.zeros((s, s, 4), np.float32)
    # night disc with a thin orbit ring (only on bigger icons, invisible at 16 px anyway)
    disc = r <= 1.0
    img[disc, :3] = NIGHT
    img[disc, 3] = 255
    if size >= 32:
        ring = (r > 0.86) & (r < 0.90)
        img[ring, :3] = [lerp(NIGHT[i], GOLD[i], .55) for i in range(3)]
    # the sphere, lit from the top left
    sr = 0.70 if size >= 32 else 0.92
    sphere = r <= sr
    hl = np.hypot(x - c * 0.72, y - c * 0.64) / (c * sr * 2)  # distance from the highlight
    stops = [(0.0, (255, 251, 233)), (0.12, GOLD_HI), (0.38, GOLD), (0.72, DEEP), (1.0, PLUM)]
    col = np.zeros((s, s, 3), np.float32)
    t = np.clip(hl, 0, 1)
    for (t0, c0), (t1, c1) in zip(stops, stops[1:]):
        m = (t >= t0) & (t <= t1)
        k = ((t - t0) / (t1 - t0))[m][:, None]
        col[m] = np.array(c0) * (1 - k) + np.array(c1) * k
    img[sphere, :3] = col[sphere]
    img[sphere, 3] = 255
    # soft gold glow just outside the sphere
    glow = (r > sr) & (r <= 1.0)
    g = np.clip(1 - (r - sr) / 0.16, 0, 1)[glow][:, None] * 0.35
    img[glow, :3] = img[glow, :3] * (1 - g) + np.array(GOLD) * g
    out = Image.fromarray(img.clip(0, 255).astype(np.uint8), "RGBA")
    return out.resize((size, size), Image.LANCZOS)


def main():
    sizes = [16, 20, 24, 32, 40, 48, 64, 96, 128, 256]
    imgs = [core(n) for n in sizes]
    imgs[-1].save(os.path.join(HERE, "nova.ico"), sizes=[(n, n) for n in sizes],
                  append_images=imgs[:-1])
    core(512).save(os.path.join(HERE, "nova.png"))
    print("wrote nova.ico and nova.png")


if __name__ == "__main__":
    main()
