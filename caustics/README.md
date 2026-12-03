# caustics: Li brocade as light

Tools that turn a cloth woven by `librocade` into a freeform acrylic (PMMA)
lens whose refracted light projects the pattern onto a screen. The full
description (motivation, optics, simulation, fabrication and commands) is
Appendix C of the manual (`librocade-doc.tex`, `librocade-doc-zh.tex`).

| File | Role |
| --- | --- |
| `refractor_solver.py` | Exact Meyron–Mérigot–Thibert (2018) Cartesian-oval near-field refractor solver (continuous Qhull Power KMT Newton + non-paraxial defect correction, zero Poisson integration), watertight crease-split OBJ/STL exporter with exact analytical split normals, PMMA Cauchy dispersion model, Gaussian beam profile support, and Slow Tool Servo (STS) diamond-turning manufacturability diagnostics |
| `caustic_forge.py` | `librocade` `.tex`/`.json` (or `.pdf`) -> `<stem>_lens.obj` (exact split normals), `<stem>_lens.stl`, `<stem>_surface.npz`, honest `<stem>_colormask.png`, `<stem>_scene.json` (plus `--rgb-lasers` 3-lens chromatic-free RGB laser system) |
| `trace_check.py` | Exact vectorized 3D Möller–Trumbore ray tracer and automated 3-gate pass/fail optical verifier (`--check`), chromatic dispersion analyser (`--chromatic-check`), STS tool-fillet check, and 3-lens RGB laser verifier |
| `setup_blender_scene.py` | Blender + BlendLuxCore scene from manifest: imports exact-normal OBJ directly (no EdgeSplit heuristic needed), realistic single `0.8 mm` pinhole white LED & neutral Standard view transform by default, separate `--artistic` mode (tri-LED + bloom + AgX look), and 3-lens RGB laser rendering |
| `Makefile` | `lens`, `verify`, `trace`, `chromatic-check`, `rgb-lasers`, `rgb-trace`, `rgb-render`, `render`, `artistic-still`, `relight`, `blend`, `frames`, `encode`, `video`, `preview`, `mono-360-preview`, `mono-360-hd`, `hq-still`, `uhd-still`, `hq-video` |
| `patterns/` | `li_diamond.tex` (plain TikZ), `li_heritage_caustic.tex`, `li_coconut_caustic.tex`, `li_lozenges_caustic.tex`, `hainan_deer_caustic.tex` |

## Optical Pass/Fail Verification Gates

`trace_check.py --check` (and `caustic_forge.py` automatically) verifies every
exported OBJ mesh against three quantitative gates:

1. **Stray light on dark ground**: `< 2.0%` of transmitted flux.
2. **Ray landing accuracy**: `95th percentile <= 0.50 mm` from intended target.
3. **Lit-pixel brightness fidelity**: every lit target pixel within `+/- 10.0%`
   of its intended irradiance.

## Li Brocade Fidelity & STS Nanomachining

- **Front-view orientation**: patterns are automatically mirrored horizontally
  for front-projected matte screens viewed from the lens side (pass
  `--rear-projection` for transmissive rear-projection screens).
- **Honest thread tones**: dark threads (such as `#24523A` deep forest green)
  preserve their true relative brightness and linear colour transmittance rather
  than being boosted to full-brightness mint.
- **Pinzi (品字格) stagger**: `--target-res 0` auto-selects a pinzi-resolving
  grid; pass `--target-res 280` (or `370` for ~4 px/stitch) for smooth,
  zero-stipple 0.8 mm pinhole projection with crisp half-stitch stagger.
- **STS diamond turning**: every solve reports sag, max slope vs. relief-angle
  margin, 1 mm high-pass fine-relief stroke (STS vs. FTS), `R = 0.5 mm` diamond
  tool nose-radius fillet deviation, and cast-PMMA refractive index sensitivity
  (`+/- 0.006` — measure your actual PMMA sheet and pass `--ior`).

## Quick Start

```sh
python3 -m pip install numpy scipy pymupdf pillow

# Forge & run automated 3-gate pass/fail verification (no Blender required)
make verify PATTERN=patterns/hainan_deer_caustic.tex

# Realistic single-LED 0.8 mm pinhole LuxCore render (pinzi-resolved)
make render PATTERN=patterns/hainan_deer_caustic.tex FORGE_FLAGS="--target-res 280"

# Separate artistic mode (tri-LED + bloom + AgX contrast look)
make artistic-still PATTERN=patterns/hainan_deer_caustic.tex

# Quantify single-lens RGB chromatic fringing vs 3-lens RGB laser system
make chromatic-check PATTERN=patterns/hainan_deer_caustic.tex
make rgb-trace PATTERN=patterns/hainan_deer_caustic.tex BEAM_WAIST_MM=45.0
```
