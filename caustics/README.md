# caustics: Li brocade as light

Tools that turn a cloth woven by `librocade` into a freeform acrylic (PMMA)
lens whose refracted light projects the pattern onto a screen. The full
description (motivation, optics, simulation, fabrication and commands) is
Appendix C of the manual (`librocade-doc.tex`, `librocade-doc-zh.tex`).

| File | Role |
| --- | --- |
| `caustic_forge.py` | librocade `.tex` or `.json` (or any PDF) to `<stem>_lens.stl`, `<stem>_colormask.png` and `<stem>_scene.json` (intra-stroke OT regularization, thick-slab exit expansion, bicubic polar spline mesh) |
| `setup_blender_scene.py` | Blender + BlendLuxCore scene from the manifest: collimated finite LED pinhole (`--pinhole-mm`), concave-only $C^0$ V-valley crease shading (smooth convex swells and cylindrical glass barrel), stills, tricolour LEDs, colour filter, kinetic sweep (`--kinetic`) or seamless 360-degree loop (`--spin-360`), any frame size (`--res-x`, `--res-y`) |
| `trace_check.py` | forward ray trace of a lens in Python (preview without Blender) |
| `Makefile` | `stl`, `trace`, `render`, `relight`, `blend`, `frames`, `encode`, `video`, `preview`, `mono-360-preview`, `mono-360-hd`, `hq-still`, `uhd-still`, `hq-video`, `clean-frames`, `clean` |
| `patterns/` | `li_diamond.tex` (plain TikZ), `li_heritage_caustic.tex`, `li_coconut_caustic.tex`, `li_lozenges_caustic.tex`, `hainan_deer_caustic.tex`, `li_pinzi_star_caustic.tex` (v3.4 charted 品字格 star), `li_turtle.tex`, `li_kids_caustic.tex`, `li_kids_motif.tex`, `li_star.tex` |

Requirements: LuaLaTeX with `librocade` (the library `caustic` sits in the
folder above), Python 3.10+ with `numpy`, `scipy`, `pymupdf` and `pillow`;
for the renders, Blender 4.2 or later with BlendLuxCore, GNU Make and
`ffmpeg`. Set `BLENDER` when Blender is not at its macOS location.

```sh
python3 -m pip install numpy scipy pymupdf pillow
make trace PATTERN=patterns/li_coconut_caustic.tex FORGE_FLAGS="--trim"   # no Blender
make render PATTERN=patterns/li_heritage_caustic.tex GAIN=1.8 \
    FORGE_FLAGS="--strict --target-res 140" \
    EXTRA_FLAGS="--tri-led --bloom"                                       # LuxCore still
make preview PATTERN=patterns/li_heritage_caustic.tex                     # kinetic preview
make mono-360-preview PATTERN=patterns/hainan_deer_caustic.tex           # 360-degree loop, 720p
```

The style `caustic` counts every cloth on the v3.4+ 品字格 (pinzi) brick lattice
(`lattice=pinzi`, `brick-aspect=2`, `warp-aspect=1`, `tie-symmetry=mirror`),
so every brick is 2:1 and half-brick diagonals run at exact 45 degrees (use
`caustic-square` / `caustic-tianzi` for orthogonal square grids). `caustic_forge.py`
reads `lattice`, `brick_aspect`, and `warp_aspect` directly from the `librocade`
JSON export (with optional `LATTICE=pinzi|square|tianzi` and `BRICK_ASPECT=...`
overrides via `Makefile` / `--lattice` / `--brick-aspect`), and `--target-res 0`
(default) automatically selects a resolution that resolves every brick row and
half-brick offset cleanly; `--strict` stops on any warning.

Outputs go to `build/`. Use `make clean-frames` before changing the
resolution, the colour mode or the pattern of an animation.
