# caustics: Li brocade as light

Tools that turn a cloth woven by `librocade` into a freeform acrylic (PMMA)
lens whose refracted light projects the pattern onto a screen, rendered into
physically based still images and kinetic turntable animations with **Mitsuba 3**
on **Apple Silicon (Metal GPU)** and **NVIDIA (CUDA/OptiX GPU)** — with no
Blender or BlendLuxCore required. The full description (motivation, optics,
simulation, fabrication and commands) is Appendix C of the manual
(`librocade-doc.tex`, `librocade-doc-zh.tex`).

| File | Role |
| --- | --- |
| `refractor_solver.py` | Exact continuous Meyron–Mérigot–Thibert (2018) Cartesian-oval near-field refractor solver (tangent-lifted Qhull KMT Newton, zero Poisson integration), conformal watertight Laguerre-cell OBJ/STL exporter with exact analytical split normals, PMMA Cauchy dispersion model, Gaussian beam profile support, and Slow Tool Servo (STS) diamond-turning manufacturability diagnostics |
| `caustic_forge.py` | `librocade` `.tex`/`.json` (or `.pdf`) -> `<stem>_lens.obj` (exact split normals), `<stem>_lens.stl`, `<stem>_surface.npz`, honest `<stem>_colormask.png`, `<stem>_scene.json` (plus `--rgb-lasers` 3-lens chromatic-free RGB laser system) |
| `trace_check.py` | Exact vectorized 3D Möller–Trumbore ray tracer with golden-angle aperture sampling, automated 3-gate pass/fail optical verifier (`--check`), chromatic dispersion analyser (`--chromatic-check`), STS tool-fillet check, and 3-lens RGB laser verifier |
| `render_mitsuba.py` | GPU-accelerated **Mitsuba 3** (`ptracer` light tracer) caustic renderer & turntable animator exploiting **Apple Silicon Metal (`metal_ad_rgb`)** and **NVIDIA CUDA/OptiX (`cuda_ad_rgb`)** with automatic CPU fallback (`llvm_ad_rgb` / `scalar_rgb`). Imports exact-normal OBJ directly, supports realistic `0.8 mm` pinhole LED & `0.5 mm` rotating-diffuser sources, exact Gaussian laser beam textures, honest OTM colour filters, 3-lens RGB lasers, physical PMMA Cauchy dispersion, separate `--artistic` mode (tri-LED + bloom + AgX), and in-place GPU `--kinetic` / `--spin-360` MP4 animations |
| `Makefile` | `lens`, `verify`, `trace`, `chromatic-check`, `rgb-lasers`, `rgb-trace`, `rgb-render`, `rgb-video`, `render`, `artistic-still`, `dispersion-still`, `relight`, `frames`, `encode`, `video`, `preview`, `mono-360-preview`, `mono-360-hd`, `hq-still`, `uhd-still`, `hq-video` |
| `patterns/` | `li_diamond.tex` (plain TikZ), `li_heritage_caustic.tex`, `li_coconut_caustic.tex`, `li_lozenges_caustic.tex`, `hainan_deer_caustic.tex` |

## GPU Rendering Backends (Mitsuba 3)

`render_mitsuba.py` automatically probes and selects the fastest working GPU
backend (`--backend auto`, default):

1. **NVIDIA CUDA / OptiX GPU**: `cuda_ad_rgb` / `cuda_rgb` (Linux & Windows with NVIDIA GPU)
2. **Apple Silicon Metal GPU**: `metal_ad_rgb` / `metal_rgb` (macOS M1/M2/M3/M4+ with `mitsuba>=3.9.0`)
3. **LLVM Multi-Core CPU**: `llvm_ad_rgb` / `llvm_rgb` (automatic fallback when no GPU is present)
4. **Scalar CPU**: `scalar_rgb`

Override explicitly at any time with `BACKEND=cuda`, `BACKEND=metal`, or `BACKEND=llvm`.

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
# Install dependencies (Mitsuba 3.9+ includes native Apple Silicon Metal & NVIDIA CUDA GPU wheels)
python3 -m pip install --upgrade numpy scipy pymupdf pillow mitsuba imageio-ffmpeg

# Forge & run automated 3-gate pass/fail verification
make verify PATTERN=patterns/hainan_deer_caustic.tex

# Realistic single-LED 0.8 mm pinhole GPU render (Apple Silicon Metal / NVIDIA CUDA)
make render PATTERN=patterns/hainan_deer_caustic.tex FORGE_FLAGS="--target-res 280"

# Separate artistic mode (tri-LED + optical HDR bloom + AgX contrast look)
make artistic-still PATTERN=patterns/hainan_deer_caustic.tex

# Physical cast-PMMA spectral dispersion render
make dispersion-still PATTERN=patterns/hainan_deer_caustic.tex

# Quantify single-lens RGB chromatic fringing vs 3-lens RGB laser system
make chromatic-check PATTERN=patterns/hainan_deer_caustic.tex
make rgb-trace PATTERN=patterns/hainan_deer_caustic.tex BEAM_WAIST_MM=45.0
make rgb-render PATTERN=patterns/hainan_deer_caustic.tex BEAM_WAIST_MM=45.0

# GPU-accelerated kinetic turntable animation -> MP4 video
make preview PATTERN=patterns/hainan_deer_caustic.tex
make mono-360-hd PATTERN=patterns/hainan_deer_caustic.tex
make rgb-video PATTERN=patterns/hainan_deer_caustic.tex BEAM_WAIST_MM=45.0
```
