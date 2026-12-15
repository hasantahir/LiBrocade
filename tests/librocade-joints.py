#!/usr/bin/env python3
"""Floats drawn as cells have no gaps (version 3.4, grain-shape=brick):
inside a solid block of one colour on a dark ground, the only dark marks
are the specks of the tie-down warp ends, and none at all with tie
speck=0.

    python3 tests/librocade-joints.py        (from the root of the repository)

Needs lualatex, pdftoppm, Python with numpy and Pillow."""
import os, subprocess, sys, tempfile
import numpy as np
from PIL import Image

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GOLD, GROUND = np.array([242, 194, 48.0]), np.array([38, 38, 38.0])

# name, lattice, figure, options, largest share of dark pixels (t < 0.4)
# (the drawing of floats as cells, grain-shape=brick; rounded grains, which
# let the ground show between them, are checked by tests/librocade-grains.py)
CASES = [
    ("square-matte", "square", "blocks", "yarn-finish=matte, grain-shape=brick", 0.05),
    ("square-fibres", "square", "blocks", "yarn-detail=fibre, fibres=true, grain-shape=brick", 0.05),
    ("square-glossy", "square", "blocks", "yarn-finish=glossy", 0.05),
    ("square-plain", "square", "blocks", "yarn-detail=low, grain-shape=brick", 0.05),
    ("pinzi-matte", "pinzi", "blockp", "yarn-finish=matte, grain-shape=brick", 0.10),
    ("pinzi-fibres", "pinzi", "blockp", "yarn-detail=fibre, fibres=true, grain-shape=brick", 0.10),
    ("pinzi-glossy", "pinzi", "blockp", "yarn-finish=glossy", 0.10),
    ("pinzi-nospeck", "pinzi", "blockp", "tie-speck=0, grain-shape=brick", 0.01),
    ("square-nospeck", "square", "blocks", "tie-speck=0, grain-shape=brick", 0.01),
]

def dark_share(png):
    a = np.asarray(Image.open(png).convert("RGB")).astype(float)
    R, B = a[..., 0], a[..., 2]
    ys, xs = np.where((R - B > 90) & (R > 120))
    y0, y1 = np.percentile(ys, [1, 99]).astype(int)
    x0, x1 = np.percentile(xs, [1, 99]).astype(int)
    my, mx = int(0.15 * (y1 - y0)), int(0.10 * (x1 - x0))
    sub = a[y0 + my:y1 - my, x0 + mx:x1 - mx]
    d = GOLD - GROUND
    t = ((sub - GROUND) @ d) / (d @ d)
    return float((t < 0.4).mean())

def main():
    env = dict(os.environ, TEXINPUTS=os.pathsep.join([".", ROOT, os.path.join(ROOT, "tests"), ""]),
               LUAINPUTS=os.pathsep.join([".", ROOT, ""]))
    failed = 0
    with tempfile.TemporaryDirectory() as tmp:
        for name, lat, fig, extra, limit in CASES:
            cmd = ["lualatex", "-interaction=nonstopmode", "-jobname=" + name,
                   r"\def\LAT{%s}\def\FIG{%s}\def\EXTRA{%s}\input{librocade-joints.tex}" % (lat, fig, extra)]
            subprocess.run(cmd, cwd=tmp, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            pdf = os.path.join(tmp, name + ".pdf")
            if not os.path.exists(pdf):
                print("FAIL %-16s no PDF" % name); failed += 1; continue
            subprocess.run(["pdftoppm", "-png", "-r", "600", "-singlefile", pdf, os.path.join(tmp, name)], check=True)
            share = dark_share(os.path.join(tmp, name + ".png"))
            ok = share <= limit
            failed += not ok
            print("%s %-16s dark share %5.1f%% (at most %.0f%%)" % ("ok  " if ok else "FAIL", name, 100 * share, 100 * limit))
    if failed:
        print("%d checks failed" % failed); sys.exit(1)
    print("all checks passed")

if __name__ == "__main__":
    main()
