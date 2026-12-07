#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later OR LicenseRef-Commercial
# Copyright (C) 2026 the clo authors.
"""
clo_measure.py: measurements of a woven sample from a photograph, for the
calibration commands of clo (\\clomeasured, \\closhrinkage).

colour   The colour of the cloth, from a photograph that also shows an
         X-Rite (Calibrite) ColorChecker Classic under the same light.
         The camera is corrected with the 24 patches: a tone curve per
         channel from the six neutral patches, then a 3 x 3 matrix in
         linear light, fitted by least squares. The cloth is averaged in
         linear light and reported as CIELAB (D65, 2 degree observer).

sett     Ends and picks per centimetre, from the periodicity of the weave
         in a photograph of known scale (pixels per millimetre).

Examples
    python3 clo_measure.py colour photo.jpg --chart 412,388 1630,402 1622,1205 405,1190 \\
        --swatch 1900,300,2600,1000 --id tweed-face --cloth twotone
    python3 clo_measure.py sett macro.tif --swatch 0,0,2000,2000 --px-per-mm 42.5 --linear
    python3 clo_measure.py --self-test

The four --chart points are the centres of the corner patches, in this
order: dark skin (1), bluish green (6), black (24), white (19). The default
reference colours are the manufacturer's nominal sRGB values; the values
measured for your own chart (--reference, a CSV of 24 lines "L,a,b") are
better. A raw file converted to a linear 16-bit TIFF (--linear) is better
than a JPEG, whose tone curve is only approximated here.
"""

from __future__ import annotations

import argparse
import csv
import math
import sys
from pathlib import Path

import numpy as np

# Manufacturer's nominal sRGB values of the ColorChecker Classic, patches 1-24
CHECKER_SRGB = [
    "735244", "c29682", "627a9d", "576c43", "8580b1", "67bdaa",
    "d67e2c", "505ba6", "c15a63", "5e3c6c", "9dbc40", "e0a32e",
    "383d96", "469449", "af363c", "e7c71f", "bb5695", "0885a1",
    "f3f3f3", "c8c8c8", "a0a0a0", "7a7a7a", "555555", "343434"]
NEUTRALS = list(range(18, 24))

# ---------------------------------------------------------------------------
# colour science (the same definitions as clo-colour.lua)
# ---------------------------------------------------------------------------
M_RGB2XYZ = np.array([[0.4124564, 0.3575761, 0.1804375],
                      [0.2126729, 0.7151522, 0.0721750],
                      [0.0193339, 0.1191920, 0.9503041]])
WHITE = np.array([0.95047, 1.0, 1.08883])


def srgb_decode(v):
    v = np.asarray(v, dtype=np.float64)
    return np.where(v <= 0.04045, v / 12.92, ((v + 0.055) / 1.055) ** 2.4)


def srgb_encode(v):
    v = np.clip(np.asarray(v, dtype=np.float64), 0, 1)
    return np.where(v <= 0.0031308, 12.92 * v, 1.055 * v ** (1 / 2.4) - 0.055)


def lin_to_lab(rgb):
    xyz = np.asarray(rgb, dtype=np.float64) @ M_RGB2XYZ.T / WHITE
    f = np.where(xyz > 216 / 24389, np.cbrt(xyz), (24389 / 27 * xyz + 16) / 116)
    return np.stack([116 * f[..., 1] - 16, 500 * (f[..., 0] - f[..., 1]),
                     200 * (f[..., 1] - f[..., 2])], axis=-1)


def lab_to_lin(lab):
    lab = np.asarray(lab, dtype=np.float64)
    fy = (lab[..., 0] + 16) / 116
    fx, fz = fy + lab[..., 1] / 500, fy - lab[..., 2] / 200
    f = np.stack([fx, fy, fz], axis=-1)
    xyz = np.where(f > 6 / 29, f ** 3, 3 * (6 / 29) ** 2 * (f - 4 / 29)) * WHITE
    return xyz @ np.linalg.inv(M_RGB2XYZ).T


def ciede2000(lab1, lab2):
    """CIEDE2000 (Sharma, Wu and Dalal 2005), vectorised."""
    L1, a1, b1 = np.moveaxis(np.asarray(lab1, float), -1, 0)
    L2, a2, b2 = np.moveaxis(np.asarray(lab2, float), -1, 0)
    C1, C2 = np.hypot(a1, b1), np.hypot(a2, b2)
    Cb = (C1 + C2) / 2
    G = 0.5 * (1 - np.sqrt(Cb ** 7 / (Cb ** 7 + 25.0 ** 7)))
    a1p, a2p = (1 + G) * a1, (1 + G) * a2
    C1p, C2p = np.hypot(a1p, b1), np.hypot(a2p, b2)
    h1p = np.degrees(np.arctan2(b1, a1p)) % 360
    h2p = np.degrees(np.arctan2(b2, a2p)) % 360
    h1p = np.where((b1 == 0) & (a1p == 0), 0, h1p)
    h2p = np.where((b2 == 0) & (a2p == 0), 0, h2p)
    dLp, dCp = L2 - L1, C2p - C1p
    dh = h2p - h1p
    dhp = np.where(C1p * C2p == 0, 0,
                   np.where(np.abs(dh) <= 180, dh, np.where(dh > 180, dh - 360, dh + 360)))
    dHp = 2 * np.sqrt(C1p * C2p) * np.sin(np.radians(dhp / 2))
    Lbp, Cbp = (L1 + L2) / 2, (C1p + C2p) / 2
    hs = h1p + h2p
    hbp = np.where(C1p * C2p == 0, hs,
                   np.where(np.abs(h1p - h2p) <= 180, hs / 2,
                            np.where(hs < 360, (hs + 360) / 2, (hs - 360) / 2)))
    T = (1 - 0.17 * np.cos(np.radians(hbp - 30)) + 0.24 * np.cos(np.radians(2 * hbp))
         + 0.32 * np.cos(np.radians(3 * hbp + 6)) - 0.20 * np.cos(np.radians(4 * hbp - 63)))
    dth = 30 * np.exp(-((hbp - 275) / 25) ** 2)
    RC = 2 * np.sqrt(Cbp ** 7 / (Cbp ** 7 + 25.0 ** 7))
    SL = 1 + 0.015 * (Lbp - 50) ** 2 / np.sqrt(20 + (Lbp - 50) ** 2)
    SC = 1 + 0.045 * Cbp
    SH = 1 + 0.015 * Cbp * T
    RT = -np.sin(np.radians(2 * dth)) * RC
    tL, tC, tH = dLp / SL, dCp / SC, dHp / SH
    return np.sqrt(tL ** 2 + tC ** 2 + tH ** 2 + RT * tC * tH)


# ---------------------------------------------------------------------------
# images
# ---------------------------------------------------------------------------
def load_image(path, linear=False):
    from PIL import Image
    im = Image.open(path)
    arr = np.asarray(im)
    if arr.dtype == np.uint16:
        v = arr.astype(np.float64) / 65535.0
    elif arr.dtype == np.uint8:
        v = arr.astype(np.float64) / 255.0
    else:
        v = arr.astype(np.float64)
        if v.max() > 1.5:
            v = v / v.max()
    if v.ndim == 2:
        v = np.repeat(v[..., None], 3, axis=2)
    v = v[..., :3]
    return v if linear else srgb_decode(v)


def homography(src, dst):
    A = []
    for (x, y), (u, v) in zip(src, dst):
        A.append([x, y, 1, 0, 0, 0, -u * x, -u * y, -u])
        A.append([0, 0, 0, x, y, 1, -v * x, -v * y, -v])
    _, _, vt = np.linalg.svd(np.asarray(A, float))
    return vt[-1].reshape(3, 3) / vt[-1, -1]


def chart_patches(img, corners, frac=0.35):
    """Median linear colour of each of the 24 patches. corners: centres of
    patches 1, 6, 24, 19 in pixels."""
    H = homography([(0, 0), (5, 0), (5, 3), (0, 3)], corners)
    pitch = np.hypot(*(np.subtract(corners[1], corners[0]))) / 5
    half = max(2, int(frac * pitch / 2))
    out = []
    for k in range(24):
        r, c = divmod(k, 6)
        p = H @ np.array([c, r, 1.0])
        x, y = p[0] / p[2], p[1] / p[2]
        xi, yi = int(round(x)), int(round(y))
        patch = img[max(0, yi - half):yi + half + 1, max(0, xi - half):xi + half + 1]
        if patch.size == 0:
            raise ValueError(f"patch {k + 1} lies outside the image")
        out.append(np.median(patch.reshape(-1, 3), axis=0))
    return np.asarray(out)


def fit_correction(cam, ref_lin, tone=True):
    """Tone curve per channel (from the neutrals), then a 3 x 3 matrix."""
    gamma = np.ones(3)
    gain = np.ones(3)
    if tone:
        y = ref_lin[NEUTRALS].mean(axis=1)
        for ch in range(3):
            x = np.clip(cam[NEUTRALS, ch], 1e-5, None)
            A = np.stack([np.log(x), np.ones_like(x)], axis=1)
            sol, *_ = np.linalg.lstsq(A, np.log(np.clip(y, 1e-5, None)), rcond=None)
            gamma[ch], gain[ch] = sol[0], math.exp(sol[1])

    def tone_map(v):
        return gain * np.clip(v, 0, None) ** gamma

    t = tone_map(cam)
    Mx, *_ = np.linalg.lstsq(t, ref_lin, rcond=None)

    def correct(v):
        return tone_map(v) @ Mx

    de = ciede2000(lin_to_lab(correct(cam)), lin_to_lab(ref_lin))
    return correct, de, gamma


def reference_colours(path=None):
    if path is None:
        rgb = np.array([[int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)] for h in CHECKER_SRGB])
        return srgb_decode(rgb)
    rows = [r for r in csv.reader(open(path)) if r and not r[0].startswith("#")]
    labs = np.array([[float(v) for v in r[-3:]] for r in rows[-24:]])
    return lab_to_lin(labs)


def parse_rect(s):
    x0, y0, x1, y1 = (int(float(v)) for v in s.split(","))
    return min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)


def measure_colour(img, corners, rect, reference=None, tone=True):
    cam = chart_patches(img, corners)
    ref = reference_colours(reference)
    correct, de, gamma = fit_correction(cam, ref, tone)
    x0, y0, x1, y1 = rect
    region = img[y0:y1, x0:x1].reshape(-1, 3)
    lin = correct(region).mean(axis=0)   # the average in linear light
    return lin, lin_to_lab(lin), de, gamma


# ---------------------------------------------------------------------------
# sett from the periodicity of the weave
# ---------------------------------------------------------------------------
def dominant_period(profile, px_per_mm, lo_per_cm=2.0, hi_per_cm=60.0, expect=None):
    p = np.asarray(profile, float)
    p = p - np.polyval(np.polyfit(np.arange(len(p)), p, 2), np.arange(len(p)))
    p = p * np.hanning(len(p))
    n = 1
    while n < 8 * len(p):
        n *= 2
    spec = np.abs(np.fft.rfft(p, n))
    freq = np.fft.rfftfreq(n, d=1.0)            # cycles per pixel
    per_cm = freq * px_per_mm * 10.0
    lo, hi = lo_per_cm, hi_per_cm
    if expect:
        lo, hi = 0.6 * expect, 1.6 * expect
    sel = np.where((per_cm >= lo) & (per_cm <= hi))[0]
    if len(sel) < 3:
        raise ValueError("the region is too small for this sett")
    k = sel[np.argmax(spec[sel])]
    if 0 < k < len(spec) - 1:   # parabolic interpolation of the peak
        a, b, c = np.log(spec[k - 1:k + 2] + 1e-12)
        k = k + 0.5 * (a - c) / (a - 2 * b + c)
    return k / n * px_per_mm * 10.0


def measure_sett(img, rect, px_per_mm, expect_epc=None, expect_ppc=None):
    x0, y0, x1, y1 = rect
    Y = img[y0:y1, x0:x1] @ np.array([0.2126729, 0.7151522, 0.0721750])
    epc = dominant_period(Y.mean(axis=0), px_per_mm, expect=expect_epc)   # across: ends
    ppc = dominant_period(Y.mean(axis=1), px_per_mm, expect=expect_ppc)   # along: picks
    return epc, ppc


# ---------------------------------------------------------------------------
# self-test with a synthetic photograph
# ---------------------------------------------------------------------------
def self_test():
    rng = np.random.default_rng(5)
    fails = 0

    def check(ok, label):
        nonlocal fails
        print(("ok    " if ok else "FAIL  ") + label)
        fails += 0 if ok else 1

    # 1. CIEDE2000 against Sharma, Wu and Dalal (2005)
    pairs = [([50, 2.6772, -79.7751], [50, 0, -82.7485], 2.0425),
             ([50, 0, 0], [50, -1, 2], 2.3669),
             ([50, 2.5, 0], [73, 25, -18], 27.1492),
             ([60.2574, -34.0099, 36.2677], [60.4626, -34.1751, 39.4387], 1.2644)]
    got = ciede2000([p[0] for p in pairs], [p[1] for p in pairs])
    check(np.allclose(got, [p[2] for p in pairs], atol=1e-4), "CIEDE2000 matches the published test pairs")

    # 2. a synthetic photograph: chart and a woven sample under a warm light,
    #    seen by a camera with its own primaries and a tone curve (a
    #    Reinhard shoulder and a gamma) that the correction does not model
    #    exactly, as with a camera JPEG
    ref = reference_colours()
    cast = np.diag([1.25, 1.0, 0.72])
    mix = np.array([[0.86, 0.12, 0.02], [0.08, 0.84, 0.08], [0.02, 0.15, 0.83]])
    camera = mix @ cast

    def shoot(lin):
        t = np.clip(0.9 * lin @ camera.T, 0, None)
        t = t * (1 + t / 1.2 ** 2) / (1 + t)
        return np.clip(t, 0, 1) ** (1 / 2.2)

    W, Hh = 1400, 900
    img = np.full((Hh, W, 3), 0.2)
    pitch = 90
    corners = []
    for k in range(24):
        r, c = divmod(k, 6)
        cx, cy = 80 + c * pitch, 120 + r * pitch
        img[cy - 35:cy + 35, cx - 35:cx + 35] = shoot(ref[k])
        if k in (0, 5, 23, 18):
            corners.append((cx, cy))
    corners = [corners[0], corners[1], corners[3], corners[2]]   # 1, 6, 24, 19
    # the cloth: a 2/2 twill check of two yarns at 8.0 ends and 7.0 picks per cm,
    # photographed at 12 px/mm
    px_mm, epc, ppc = 12.0, 8.0, 7.0
    yarn_a = np.array([0.20, 0.12, 0.06])
    yarn_b = np.array([0.05, 0.07, 0.11])
    x0, y0, x1, y1 = 700, 100, 1300, 700
    yy, xx = np.mgrid[y0:y1, x0:x1]
    end = np.floor((xx - x0) / (10 * px_mm / epc)).astype(int)
    pick = np.floor((yy - y0) / (10 * px_mm / ppc)).astype(int)
    up = ((end - pick) % 4) < 2
    shade = 0.75 + 0.25 * np.cos(2 * np.pi * ((xx - x0) * epc / (10 * px_mm)))
    shade = np.where(up, shade, 0.75 + 0.25 * np.cos(2 * np.pi * ((yy - y0) * ppc / (10 * px_mm))))
    true_cloth = np.where(up[..., None], yarn_a, yarn_b) * shade[..., None]
    img[y0:y1, x0:x1] = shoot(true_cloth)
    img = np.clip(img + rng.normal(0, 0.004, img.shape), 0, 1)
    lin, lab, de, gamma = measure_colour(srgb_decode(img), corners, (x0, y0, x1, y1), tone=True)
    truth = true_cloth.reshape(-1, 3).mean(axis=0)
    d = float(ciede2000(lab, lin_to_lab(truth)))
    check(float(np.mean(de)) < 3.0, f"chart fitted (mean CIEDE2000 {np.mean(de):.2f}, largest {np.max(de):.2f})")
    check(d < 2.0, f"colour of the cloth recovered (CIEDE2000 {d:.2f} from the truth)")
    e, p = measure_sett(srgb_decode(img), (x0, y0, x1, y1), px_mm, expect_epc=8, expect_ppc=7)
    check(abs(e - epc) / epc < 0.02 and abs(p - ppc) / ppc < 0.02,
          f"sett recovered ({e:.2f} ends and {p:.2f} picks per cm; true 8 and 7)")
    return fails


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--self-test", action="store_true")
    sub = ap.add_subparsers(dest="cmd")
    pc = sub.add_parser("colour", help="colour of the cloth from a photograph with a ColorChecker")
    pc.add_argument("image")
    pc.add_argument("--chart", nargs=4, required=True, metavar="X,Y",
                    help="centres of patches 1, 6, 24 and 19")
    pc.add_argument("--swatch", required=True, metavar="X0,Y0,X1,Y1")
    pc.add_argument("--reference", help="CSV with the L*a*b* of your chart's 24 patches")
    pc.add_argument("--linear", action="store_true", help="the image is linear (e.g. a TIFF from raw)")
    pc.add_argument("--id", default="sample")
    pc.add_argument("--cloth", help="clo cloth name, for the \\clomeasured line")
    pc.add_argument("--yarn", help="clo yarn name, for the \\clomeasured line")
    ps = sub.add_parser("sett", help="ends and picks per cm from a photograph of known scale")
    ps.add_argument("image")
    ps.add_argument("--swatch", required=True, metavar="X0,Y0,X1,Y1")
    ps.add_argument("--px-per-mm", type=float, required=True)
    ps.add_argument("--linear", action="store_true")
    ps.add_argument("--expect-epc", type=float)
    ps.add_argument("--expect-ppc", type=float)
    args = ap.parse_args(argv)
    if args.self_test:
        bad = self_test()
        print("all checks passed" if bad == 0 else f"{bad} checks failed")
        return 1 if bad else 0
    if args.cmd == "colour":
        img = load_image(args.image, args.linear)
        corners = [tuple(float(v) for v in c.split(",")) for c in args.chart]
        lin, lab, de, gamma = measure_colour(img, corners, parse_rect(args.swatch), args.reference,
                                             tone=not args.linear)
        print(f"chart fit: mean CIEDE2000 {np.mean(de):.2f}, largest {np.max(de):.2f} "
              f"(patch {int(np.argmax(de)) + 1})")
        print(f"cloth: L* {lab[0]:.2f}  a* {lab[1]:.2f}  b* {lab[2]:.2f}  (D65, 2 degrees)")
        target = f"cloth={args.cloth}" if args.cloth else (f"yarn={args.yarn}" if args.yarn else "cloth=<name>")
        print(f"\\clomeasured{{{args.id}}}{{{target}, lab={lab[0]:.2f} {lab[1]:.2f} {lab[2]:.2f}, "
              f"note=photograph {Path(args.image).name}}}")
        return 0
    if args.cmd == "sett":
        img = load_image(args.image, args.linear)
        e, p = measure_sett(img, parse_rect(args.swatch), args.px_per_mm, args.expect_epc, args.expect_ppc)
        print(f"{e:.2f} ends per cm, {p:.2f} picks per cm")
        return 0
    ap.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
