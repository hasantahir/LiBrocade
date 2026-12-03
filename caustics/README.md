# caustics: Li brocade as light

Tools that turn a cloth woven by `librocade` into a freeform acrylic (PMMA)
lens whose refracted light projects the pattern onto a screen. The full
description (motivation, optics, simulation, fabrication and commands) is
Appendix C of the manual (`librocade-doc.tex`, `librocade-doc-zh.tex`).

| File | Role |
| --- | --- |
| `caustic_forge.py` | librocade `.tex` or `.json` (or any PDF) to `<stem>_lens.stl`, `<stem>_colormask.png` and `<stem>_scene.json` |
| `setup_blender_scene.py` | Blender + BlendLuxCore scene from the manifest: stills, tricolour LEDs, colour filter, kinetic turntable |
| `trace_check.py` | forward ray trace of a lens in Python (preview without Blender) |
| `Makefile` | `stl`, `trace`, `render`, `relight`, `blend`, `frames`, `encode`, `video`, `preview`, `hq-still`, `hq-video`, `clean-frames`, `clean` |
| `patterns/` | `li_diamond.tex` (plain TikZ), `li_heritage_caustic.tex`, `li_coconut_caustic.tex`, `li_lozenges_caustic.tex` |

Requirements: LuaLaTeX with `librocade` (the library `caustic` sits in the
folder above), Python 3.10+ with `numpy`, `scipy`, `pymupdf` and `pillow`;
for the renders, Blender 4.2 or later with BlendLuxCore, GNU Make and
`ffmpeg`. Set `BLENDER` when Blender is not at its macOS location.

```sh
python3 -m pip install numpy scipy pymupdf pillow
make trace PATTERN=patterns/li_coconut_caustic.tex FORGE_FLAGS="--trim"   # no Blender
make render PATTERN=patterns/li_heritage_caustic.tex GAIN=1.8 \
    EXTRA_FLAGS="--tri-led --bloom"                                       # LuxCore still
make preview PATTERN=patterns/li_heritage_caustic.tex                     # kinetic preview
```

Outputs go to `build/`. Use `make clean-frames` before changing the
resolution, the colour mode or the pattern of an animation.
