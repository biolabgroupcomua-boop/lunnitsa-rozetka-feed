# -*- coding: utf-8 -*-
"""Білі фото наборів після KIE: модель перемальовує дрібний текст етикеток (14.12.2026: «150 ml» → «100 mL», «Cambrian clay»
зіпсовано). Лишаємо від KIE тільки білий фон, білі поверхні й тіні, а все кольорове й темне (етикетки, текст, кришки,
коробку) повертаємо з фото сайту, вирівнявши зсув і баланс білого.
  python tools/restore_labels.py L343 L341 ... [--put]   (--put кладе результат у site/img; після make_set_photos.py; читає work_sets/<арт>/site_1.jpg і kie/*)"""
import os, sys, glob
import numpy as np
from PIL import Image, ImageFilter, ImageOps

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
IMG = os.path.join(ROOT, 'site', 'img'); WORK = os.path.join(ROOT, 'work_sets')


def shift(a, b, r=6):
    """Зсув b відносно a (пікселі) за контурами, перебір ±r."""
    ea, eb = [np.asarray(Image.fromarray(x).convert('L').filter(ImageFilter.FIND_EDGES), dtype=np.float32)[20:-20, 20:-20] for x in (a, b)]
    best = (0, 0, -1)
    for dy in range(-r, r + 1):
        for dx in range(-r, r + 1):
            s = float((ea[r:-r, r:-r] * np.roll(np.roll(eb, dy, 0), dx, 1)[r:-r, r:-r]).mean())
            if s > best[2]:
                best = (dy, dx, s)
    return best[:2]


def one(a):
    src = Image.open(os.path.join(WORK, a, 'site_1.jpg')).convert('RGB')
    kie = ImageOps.exif_transpose(Image.open(glob.glob(os.path.join(WORK, a, 'kie', '*.jp*g'))[0])).convert('RGB')
    S = 1600
    o = np.asarray(src.resize((S, S), Image.LANCZOS), dtype=np.float32)
    k = np.asarray(kie.resize((S, S), Image.LANCZOS), dtype=np.float32)
    dy, dx = shift(o.astype(np.uint8), k.astype(np.uint8))
    k = np.roll(np.roll(k, dy, 0), dx, 1)
    kmax, kmin = k.max(2), k.min(2)
    light = (kmin > 205) & ((kmax - kmin) < 14)            # у KIE: білий фон, білі поверхні, світлі тіні
    # баланс білого: там, де в KIE білий ПРЕДМЕТ (не фон), оригінал теплий — зводимо до нейтрального
    omax, omin = o.max(2), o.min(2)
    obj_white = light & (omin > 190) & ((omax - omin) < 30)
    gain = np.array([np.median(k[..., c][obj_white]) / np.median(o[..., c][obj_white]) for c in range(3)]) if obj_white.sum() > 2000 else np.ones(3)
    gain = np.clip(gain, 0.9, 1.15)
    oc = np.clip(o * gain, 0, 255)
    # окремі цятки (шум у тінях) прибираємо: зливаємо сусідні штрихи в плями й відкидаємо малі плями
    from scipy import ndimage
    raw = ~light
    lab, n = ndimage.label(ndimage.binary_dilation(raw, iterations=5))
    big = np.isin(lab, 1 + np.flatnonzero(ndimage.sum(np.ones_like(lab), lab, range(1, n + 1)) >= 1500))
    m = Image.fromarray(((raw & big) * 255).astype(np.uint8)).filter(ImageFilter.MaxFilter(5)).filter(ImageFilter.GaussianBlur(1.5))
    m = np.asarray(m, dtype=np.float32)[..., None] / 255
    # там, де оригінал — бежевий фон чи бежева поверхня (а KIE дав не світле: тінь), лишаємо KIE
    hue_beige = (o[..., 0] > o[..., 1]) & (o[..., 1] > o[..., 2]) & ((o[..., 0] - o[..., 2]) > 18) & (omin > 150)
    out = k * (1 - m) + oc * m
    return a, (dy, dx), gain.round(3), Image.fromarray(out.astype(np.uint8)), hue_beige.mean()


if __name__ == '__main__':
    for a in [x for x in sys.argv[1:] if not x.startswith('--')]:
        a, sh, gain, im, _ = one(a)
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        from make_set_photos import whiten
        im = whiten(im)
        im.save(os.path.join(WORK, a, 'white_labels.jpg'), quality=90)
        if '--put' in sys.argv:
            im.save(os.path.join(IMG, '%s_1.jpg' % a), quality=86, optimize=True)
        print(a, 'зсув', sh, 'баланс', gain)
