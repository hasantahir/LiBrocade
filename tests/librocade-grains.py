#!/usr/bin/env python3
"""Rounded grains (version 3.4, grain-shape=pill): in a solid block of one
colour the grains are rounded, cover the share of their cell that was asked
for, and let the ground show between them, in the proportions measured on
photographs of single-face Li brocade (a blue skirt panel: grains about 1.5
times as long as tall, between a rectangle and an ellipse, covering about
four fifths of their cell).

    python3 tests/librocade-grains.py        (from the root of the repository)

Needs lualatex, pdftoppm, Python with numpy, scipy and Pillow."""
import os, subprocess, sys, tempfile
import numpy as np
from PIL import Image
from scipy import ndimage

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GOLD, GROUND = np.array([242, 194, 48.0]), np.array([38, 38, 38.0])

# name, lattice, figure, options, checks: name -> (low, high)
CASES = [
    # the shape of the grains, measured exactly (material=plain: no hand-woven variation)
    ("pinzi-photo", "pinzi", "blockp", "brick-aspect=1.55, material=plain",
     {"aspect": (1.35, 1.70), "fill": (0.82, 0.93), "cover along": (0.76, 0.92),
      "cover across": (0.76, 0.95), "ground": (0.15, 0.45), "length spread": (0, 0.02)}),
    ("pinzi-default", "pinzi", "blockp", "material=plain",
     {"aspect": (1.75, 2.20), "fill": (0.82, 0.93), "cover along": (0.76, 0.92),
      "cover across": (0.76, 0.95), "ground": (0.15, 0.45)}),
    ("pinzi-square-corners", "pinzi", "blockp", "grain-roundness=0, material=plain",
     {"fill": (0.95, 1.01)}),
    ("pinzi-cushions", "pinzi", "blockp", "grain-roundness=0.3, material=plain",
     {"fill": (0.92, 0.98)}),
    ("pinzi-dense", "pinzi", "blockp", "grain-cover={0.95,0.95}, material=plain",
     {"cover along": (0.88, 1.0), "ground": (0.0, 0.25)}),
    ("square", "square", "blocks", "material=plain",
     {"fill": (0.80, 1.0), "grains per row": (2, 99), "ground": (0.10, 0.40)}),
    ("pinzi-brick", "pinzi", "blockp", "grain-shape=brick",
     {"ground": (0.0, 0.10)}),
    # the hand-woven variation (version 3.5): hand=1 is calibrated on a
    # photograph of a belt, where floats of one design length vary in
    # length by 5 to 7.5 per cent; the drawing gives 5.9 per cent, read
    # here through the pixels of the grains
    ("pinzi-hand", "pinzi", "blockp", "hand=1",
     {"length spread": (0.035, 0.095), "aspect": (1.70, 2.25), "ground": (0.15, 0.45)}),
    ("pinzi-cotton", "pinzi", "blockp", "",
     {"length spread": (0.035, 0.095)}),
]

def measure(png):
    a = np.asarray(Image.open(png).convert("RGB")).astype(float)
    R, B = a[..., 0], a[..., 2]
    ys, xs = np.where((R - B > 90) & (R > 120))
    y0, y1 = np.percentile(ys, [1, 99]).astype(int)
    x0, x1 = np.percentile(xs, [1, 99]).astype(int)
    my, mx = int(0.15 * (y1 - y0)), int(0.10 * (x1 - x0))
    sub = a[y0 + my:y1 - my, x0 + mx:x1 - mx]
    d = GOLD - GROUND
    t = ((sub - GROUND) @ d) / (d @ d)
    yarn = t > 0.45
    out = {"ground": float((~yarn).mean())}
    lab, n = ndimage.label(yarn)
    boxes = ndimage.find_objects(lab)
    W, H, F, C = [], [], [], []
    for i, sl in enumerate(boxes):
        h, w = sl[0].stop - sl[0].start, sl[1].stop - sl[1].start
        # whole grains only: not cut by the window
        if sl[0].start == 0 or sl[1].start == 0 or sl[0].stop == yarn.shape[0] or sl[1].stop == yarn.shape[1]:
            continue
        if w < 4 or h < 4:
            continue
        W.append(w); H.append(h); F.append((lab[sl] == i + 1).sum() / (w * h))
        C.append(((sl[1].start + sl[1].stop) / 2, (sl[0].start + sl[0].stop) / 2))
    if not W:
        return out
    W, H, C = np.array(W), np.array(H), np.array(C)
    mw, mh = np.median(W), np.median(H)
    out["aspect"] = float(mw / mh)
    # the spread of the lengths of the grains (version 3.5)
    out["length spread"] = float(np.std(W) / np.mean(W))
    out["fill"] = float(np.median(F))
    # rows: centres of grains grouped by height
    ycs = np.sort(C[:, 1])
    rows = [[ycs[0]]]
    for y in ycs[1:]:
        if y - rows[-1][-1] < 0.5 * mh: rows[-1].append(y)
        else: rows.append([y])
    centres = np.array([np.mean(r) for r in rows])
    if len(centres) > 1:
        out["cover across"] = float(mh / np.median(np.diff(centres)))
    # along a row: the spacing of neighbouring grains
    dx, per = [], []
    for yc in centres:
        xs_row = np.sort(C[np.abs(C[:, 1] - yc) < 0.5 * mh, 0])
        per.append(len(xs_row))
        if len(xs_row) > 1: dx.extend(np.diff(xs_row))
    if dx:
        out["cover along"] = float(mw / np.median(dx))
    out["grains per row"] = float(np.median(per))
    return out

def main():
    env = dict(os.environ, TEXINPUTS=os.pathsep.join([".", ROOT, os.path.join(ROOT, "tests"), ""]),
               LUAINPUTS=os.pathsep.join([".", ROOT, ""]))
    failed = 0
    with tempfile.TemporaryDirectory() as tmp:
        for name, lat, fig, extra, checks in CASES:
            cmd = ["lualatex", "-interaction=nonstopmode", "-jobname=" + name,
                   r"\def\LAT{%s}\def\FIG{%s}\def\EXTRA{%s}\input{librocade-joints.tex}" % (lat, fig, extra)]
            subprocess.run(cmd, cwd=tmp, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            pdf = os.path.join(tmp, name + ".pdf")
            if not os.path.exists(pdf):
                print("FAIL %-22s no PDF" % name); failed += 1; continue
            subprocess.run(["pdftoppm", "-png", "-r", "600", "-singlefile", pdf, os.path.join(tmp, name)], check=True)
            m = measure(os.path.join(tmp, name + ".png"))
            for key, (lo, hi) in checks.items():
                v = m.get(key)
                ok = v is not None and lo <= v <= hi
                failed += not ok
                print("%s %-22s %-15s %s (between %g and %g)" % ("ok  " if ok else "FAIL", name, key,
                      "missing" if v is None else "%.2f" % v, lo, hi))
    if failed:
        print("%d checks failed" % failed); sys.exit(1)
    print("all checks passed")

if __name__ == "__main__":
    main()
