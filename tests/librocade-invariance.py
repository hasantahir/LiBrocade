#!/usr/bin/env python3
"""The design stays exact while the material varies (version 3.5).

Every appearance setting changes the drawing only: the stitch grid, the
chart, the weaving draft (WIF), the structured JSON and the weaving
booklet must be the same, byte for byte, whatever the material, the
hand-woven variation, the fringe style, the drape, the scale bar, the
yarn finish or the shape of the grains. For each cloth below, the test
compiles the plain setting and every variant, exports the chart (CSV),
the WIF and the JSON, and the text of the booklet, and compares their
hashes.

    python3 tests/librocade-invariance.py      (from the root of the repository)

Needs lualatex and pdftotext."""
import hashlib, os, shutil, subprocess, sys, tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

CLOTHS = {
    "pinzi": "seed=3, lattice=pinzi, width=5cm, height=4cm, palette=hainan-neon",
    "heritage": ("seed=21, palette=gilt, width=6cm, height=5cm, grid=coarse, heritage composition, "
                 "mirror, heritage-figures, figure-sequence={sapling, hill, sapling}, figures=3, "
                 "fringe=bottom"),
    "warp": "seed=6, technique=warp patterning, width=5cm, height=4cm",
}
BASE = "material=plain"
VARIANTS = [
    "hand=0", "hand=1", "material=cotton", "warp-layers=false",
    "fringe-style=knotted", "drape=5", "scale-bar=false", "yarn-finish=glossy, fibres=true",
    "grain-shape=brick", "grain-roundness=0.2",
    "twist-style=hatch", "twist-angle=45, plies=3",
]

DOC = r"""\documentclass{article}
\usepackage[a4paper,margin=10mm]{geometry}
\usepackage{librocade}
\uselibrocadelibrary{heritage}
\pagestyle{empty}
\begin{document}
\noindent\librocade[%(opts)s]
\lichart[format=csv]{out-chart}
\liwif{out}
\lijson{out}
\clearpage
\libooklet[booklet-guide=false]
\end{document}
"""

def digest(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()[:16]

def run(tmp, opts):
    with open(os.path.join(tmp, "t.tex"), "w") as f:
        f.write(DOC % {"opts": opts})
    env = dict(os.environ, TEXINPUTS=ROOT + "//:" + os.environ.get("TEXINPUTS", ""),
               SOURCE_DATE_EPOCH="1700000000", FORCE_SOURCE_DATE="1")
    p = subprocess.run(["lualatex", "-interaction=nonstopmode", "-halt-on-error", "t.tex"],
                       cwd=tmp, env=env, capture_output=True, text=True, errors="replace")
    if p.returncode != 0:
        log = open(os.path.join(tmp, "t.log"), errors="replace").read()
        raise RuntimeError("lualatex failed for [%s]\n%s" % (opts, log[-2500:]))
    log = open(os.path.join(tmp, "t.log"), errors="replace").read()
    warn = log.count("bad page direction")
    # the booklet: every page after the first
    txt = subprocess.run(["pdftotext", "-f", "2", "t.pdf", "-"], cwd=tmp,
                         capture_output=True, text=True).stdout
    return {"chart": digest(os.path.join(tmp, "out-chart.csv")),
            "wif": digest(os.path.join(tmp, "out.wif")),
            "json": digest(os.path.join(tmp, "out.json")),
            "booklet": hashlib.sha256(txt.encode()).hexdigest()[:16]}, warn

def main():
    fails = 0
    tmp = tempfile.mkdtemp(prefix="li-inv-")
    try:
        # a control: a change of design must be seen
        a, _ = run(tmp, CLOTHS["pinzi"] + ", " + BASE)
        b, _ = run(tmp, CLOTHS["pinzi"].replace("seed=3", "seed=4") + ", " + BASE)
        seen = [k for k in a if a[k] != b[k]]
        if len(seen) < 4:
            print("FAIL control: another seed changes only %s" % (", ".join(seen) or "nothing")); fails += 1
        else:
            print("ok   control: another seed changes %s" % ", ".join(seen))
        for name, cloth in CLOTHS.items():
            ref, w = run(tmp, cloth + ", " + BASE)
            if w:
                print("FAIL %-9s plain: %d 'bad page direction' warnings" % (name, w)); fails += 1
            for v in VARIANTS:
                got, w = run(tmp, cloth + ", " + BASE + ", " + v)
                diff = [k for k in ref if ref[k] != got[k]]
                if w:
                    diff.append("%d direction warnings" % w)
                status = "ok  " if not diff else "FAIL"
                if diff:
                    fails += 1
                print("%s %-9s %-34s %s" % (status, name, v, ", ".join(diff) or "same design"))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("%d failures" % fails)
    sys.exit(1 if fails else 0)

if __name__ == "__main__":
    main()
