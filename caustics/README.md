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
| `refractor_solver.py` | Exact continuous Meyron–Mérigot–Thibert (2018) Cartesian-oval near-field refractor solver (full-disk and 120° circular-sector Qhull KMT Newton, zero Poisson integration), conformal watertight Laguerre-cell & unified 3-sector OBJ/STL exporter with exact analytical split normals, PMMA Cauchy dispersion model, Gaussian beam profile support, and Slow Tool Servo (STS) diamond-turning manufacturability diagnostics |
| `caustic_forge.py` | `librocade` `.tex`/`.json` (or `.pdf`) -> `<stem>_lens.obj` (exact split normals), `<stem>_lens.stl`, `<stem>_surface.npz`, honest `<stem>_colormask.png`, `<stem>_scene.json`, plus `--rgb-lasers` (Model A: 3 dichroic-combined lenses) and `--rgb-sectors` (Model B: ONE unified single PMMA disk partitioned into three baffled 120° RGB sectors) |
| `trace_check.py` | Exact vectorized 3D Möller–Trumbore ray tracer with golden-angle aperture sampling, automated 3-gate pass/fail optical verifier (`--check`), chromatic dispersion analyser (`--chromatic-check`), STS tool-fillet check, 3-lens RGB laser verifier, and unified 3-sector single-disk RGB verifier |
| `render_mitsuba.py` | GPU-accelerated **Mitsuba 3** (`ptracer` light tracer) caustic renderer & turntable animator exploiting **Apple Silicon Metal (`metal_ad_rgb`)** and **NVIDIA CUDA/OptiX (`cuda_ad_rgb`)** with automatic CPU fallback (`llvm_ad_rgb` / `scalar_rgb`). Explicitly separates **Track 1 (White LED + colorless PMMA)** with phosphor-white SPD (`InGaN 450 nm + YAG:Ce 565 nm`), linear CIE 1931 XYZ dispersion, circular/square LED dies, GGX surface finish (`diamond-turned`, `vapor-polished`, `etched`), gallery ambient floor, and baffle control from **Track 2 (RGB Hardware Models A, B, C, D)** including alignment-tolerance simulation (`--rgb-misalign-mm`, `--rgb-tilt-deg`) and unmasked single-disk cross-talk (`--rgb-crosstalk`) |
| `Makefile` | Separated targets for **White LED** (`white-render`, `white-hq-still`, `white-video`), **OTM Colour Filter** (`color-render`, `color-video`), **Model A 3-Lens RGB Lasers** (`rgb-lasers`, `rgb-trace`, `rgb-render`, `rgb-video`), **Model B Single-Disk 3-Sector RGB** (`rgb-sectors`, `rgb-sectors-trace`, `rgb-sectors-render`, `rgb-sectors-video`), **Model C Unmasked 3-LED Cross-Talk** (`rgb-crosstalk`), plus `verify`, `trace`, `chromatic-check`, `relight`, `hq-still`, `uhd-still`, `hq-video` |
| `patterns/` | `li_diamond.tex` (plain TikZ), `li_heritage_caustic.tex`, `li_coconut_caustic.tex`, `li_lozenges_caustic.tex`, `hainan_deer_caustic.tex` |

## Optical Excitation Modes (White LED vs. RGB Hardware Models)

A colorless freeform PMMA surface has only **one local surface normal** $\nabla h(x, y)$ at each point, so White LED illumination and multi-wavelength RGB colour projection obey fundamentally different optical constraints. The pipeline keeps them explicitly separated:

| Track / Model | Hardware Architecture | `Makefile` Targets / Flags | Optical Physics & Trade-Offs |
| --- | --- | --- | --- |
| **Track 1: White LED** | Single colorless cast-PMMA disk + phosphor-white LED (`0.8 mm` circular pinhole or square CSP/SMD die) | `white-render`, `white-hq-still`, `white-video` (`--spd phosphor-white`, `--dispersion 0.0044`, `--finish diamond-turned`, `--ambient 0.002`) | Exact linear CIE 1931 XYZ accumulation across cast-PMMA Cauchy dispersion (`nd=1.492659, vd=57.98`) + InGaN 450 nm / YAG:Ce 565 nm LED spectrum + GGX surface finish (`ideal=0`, `diamond-turned=0.003`, `vapor-polished=0.010`, `etched=0.045`). Subtle warm/cool edge dispersion fringes appear naturally. |
| **Model A: 3-Lens RGB Lasers** | Three separate wavelength-matched PMMA lenses (`638 / 520 / 450 nm`) combined via dichroics + `0.5 mm` rotating diffuser | `rgb-lasers`, `rgb-trace`, `rgb-render`, `rgb-video` (`--rgb-misalign-mm`, `--rgb-tilt-deg`) | Full `64 mm` aperture per channel, lowest slope (`~10°`), tightest diffraction limit, zero cross-talk when aligned. Use `--rgb-misalign-mm` / `--rgb-tilt-deg` to inspect dichroic alignment sensitivity. |
| **Model B: Single-Disk 3-Sector RGB** | **ONE unified watertight PMMA disk** partitioned into three baffled 120° sectors (`R: 0–120°`, `G: 120–240°`, `B: 240–360°`) + physical 3-blade radial opaque baffle | `rgb-sectors`, `rgb-sectors-trace`, `rgb-sectors-render`, `rgb-sectors-video` (`--spoke-margin-mm 0.5`, `--rgb-misalign-mm`, `--no-baffle`) | Spins as one single physical piece on a turntable with zero cross-talk when aligned and baffled. Honestly reflects `1/3`-aperture diffraction blur (`~0.49 mm`), steeper off-axis slope (`~21°` at `350 mm` throw; `<15°` at `500 mm`), and physical baffle-leak cross-talk if misaligned (`--rgb-misalign-mm`) or unbaffled (`--no-baffle`). |
| **Model C: Unmasked 3-LED Cross-Talk** | **ONE shared unmasked PMMA disk** illuminated by 3 offset narrowband RGB LEDs (`638 / 520 / 450 nm`) | `rgb-crosstalk` (`--rgb-crosstalk`, `--led-offset-mm 1.5`) | Honestly exposes single-surface cross-talk, wavelength-dependent dispersion shifts, and overlapping RGB ghost lobes when three offset LEDs share one unbaffled refractive surface. |
| **Model D: OTM Colour Filter** | Single PMMA disk + entrance-plane patterned architectural colour filter (`thindielectric`) + White LED | `color-render`, `color-video` (`--color`) | Zero-refraction patterned dye/dichroic filter aligned 1-to-1 to the exact Laguerre diagram; keeps passive transmittance `<= 1.0` so dark threads retain authentic tone. |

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
- **Pinzi (品字格) brick geometry (librocade v3.4+)**: reads `lattice`
  (`pinzi` / `square` / `tianzi`), `brick_aspect` (default `2.0` on `pinzi` so
  every brick is 2:1 and half-brick diagonals run at exact 45°), and
  `warp_aspect` directly from the `librocade` JSON. Pass `LATTICE=pinzi|square`
  or `BRICK_ASPECT=2` via `Makefile` (or `--lattice` / `--brick-aspect` on
  `caustic_forge.py`) to override defaults, and `--target-res 0` to auto-select
  a resolution that resolves every brick row and half-brick offset cleanly
  (or `--target-res 280`/`370` for smooth, zero-stipple 0.8 mm pinhole renders).
- **STS diamond turning, dynamic cycle-time & negative NiP master mold pack**:
  every solve reports sag, max slope vs. relief-angle margin, 1 mm high-pass
  fine-relief stroke (STS vs. FTS), `R = 0.5 mm` tool nose-radius fillet
  deviation for **both direct PMMA cutting and negative NiP master molding**
  (where concave V-valleys invert to sharp convex ridges with near-zero fillet
  error), STS Z-slide dynamic `RPM(r)` & lathe cycle-time estimates (`3g`), and
  cast-PMMA refractive index sensitivity (`+/- 0.006`). Run `make mfg-pack`
  (positive PMMA lens) or `make mold-pack` (shrinkage-compensated,
  handedness-flipped negative NiP master mold insert) to generate a
  ready-to-email supplier ZIP containing a 2-sheet A3 ISO-10110 drawing PDF,
  mm-unit AP214 STEP and IGES 5.3 NURBS CAD files, exact Cartesian and STS
  polar heightfield CSV tables, binary STL, and supplier cover sheet.

## Quick Start

```sh
# Install dependencies (Mitsuba 3.9+ includes native Apple Silicon Metal & NVIDIA CUDA GPU wheels)
python3 -m pip install --upgrade numpy scipy pymupdf pillow matplotlib mitsuba imageio-ffmpeg

# Forge & run automated 3-gate pass/fail verification (v3.4 品字格 brick-aspect=2)
make verify PATTERN=patterns/hainan_deer_caustic.tex
make verify PATTERN=patterns/li_pinzi_star_caustic.tex

# Export complete supplier manufacturing package (2D ISO drawing PDF + STEP + IGES + STS CSV + STL -> ZIP)
make mfg-pack PATTERN=patterns/hainan_deer_caustic.tex
make rgb-mfg-pack PATTERN=patterns/hainan_deer_caustic.tex BEAM_WAIST_MM=45.0

# Export zero-fillet Negative NiP Master Mold Insert pack (handedness-flipped + shrinkage-compensated)
make mold-pack PATTERN=patterns/hainan_deer_caustic.tex SHRINKAGE_PCT=0.6
make rgb-mold-pack PATTERN=patterns/hainan_deer_caustic.tex BEAM_WAIST_MM=45.0 SHRINKAGE_PCT=0.6

# Track 1: Realistic single White LED + colorless PMMA (phosphor-white SPD, PMMA dispersion, diamond-turned finish)
make white-render PATTERN=patterns/hainan_deer_caustic.tex FORGE_FLAGS="--target-res 280"
make white-hq-still PATTERN=patterns/hainan_deer_caustic.tex
make white-video PATTERN=patterns/hainan_deer_caustic.tex

# Track 2 — Model D: White LED + honest entrance-plane OTM Colour Filter
make color-render PATTERN=patterns/hainan_deer_caustic.tex FORGE_FLAGS="--target-res 280"
make color-video PATTERN=patterns/hainan_deer_caustic.tex

# Track 2 — Model A: 3-Lens dichroic-combined RGB lasers (638 / 520 / 450 nm)
make rgb-trace PATTERN=patterns/hainan_deer_caustic.tex BEAM_WAIST_MM=45.0
make rgb-render PATTERN=patterns/hainan_deer_caustic.tex BEAM_WAIST_MM=45.0
make rgb-video PATTERN=patterns/hainan_deer_caustic.tex BEAM_WAIST_MM=45.0

# Track 2 — Model B: Unified single-disk 3-sector partitioned RGB (one disk + 3-blade baffle)
make rgb-sectors-trace PATTERN=patterns/hainan_deer_caustic.tex BEAM_WAIST_MM=45.0
make rgb-sectors-render PATTERN=patterns/hainan_deer_caustic.tex BEAM_WAIST_MM=45.0
make rgb-sectors-video PATTERN=patterns/hainan_deer_caustic.tex BEAM_WAIST_MM=45.0
# Alignment-tolerance / baffle-leak inspection:
make rgb-sectors-render PATTERN=patterns/hainan_deer_caustic.tex BEAM_WAIST_MM=45.0 RGB_MISALIGN=1.5

# Track 2 — Model C: Honest single-disk unmasked 3-LED cross-talk & ghost-lobe simulation
make rgb-crosstalk PATTERN=patterns/hainan_deer_caustic.tex LED_OFFSET=2.5

# Separate artistic mode (tri-LED + optical HDR bloom + AgX contrast look)
make artistic-still PATTERN=patterns/hainan_deer_caustic.tex
```

## Quality Tuning Guide (Stills & Video)

Render quality is controlled by three layers: **(1) lens/optics fidelity**, **(2) Mitsuba 3 GPU ray tracing**, and **(3) H.264 video encoding**.

### 1. Lens & Optical Resolution (Biggest Visual Impact)

These parameters are passed to `caustic_forge.py` (via `Makefile` variables or `FORGE_FLAGS`):

| Variable / Flag | Default | High Quality | Ultra / Archival | Visual Effect |
| --- | --- | --- | --- | --- |
| `LATTICE` (`--lattice`) | `auto` | `pinzi` / `square` | `auto` | Respects the `.tex`/JSON lattice configuration by default (`auto`); set `pinzi` (品字格) or `square`/`tianzi` (田字格) to configure cloths without an explicit lattice key. |
| `BRICK_ASPECT` (`--brick-aspect`) | `0` (auto) | `2.0` | `2.0` | Brick width:height ratio on `pinzi` (`0` respects `.tex`/JSON; `2.0` gives exact 45° half-brick diagonals). |
| `TARGET_RES` (`--target-res`) | `0` (auto ~`143`) | `280` | `370` | Controls optical target cells per side. `0` auto-resolves every pinzi brick row and half-brick offset (`max(1.5·s/a_w, s·b_a)`); `280` merges bricks into smooth woven strokes under a `0.8 mm` pinhole; `370` maximizes pinzi (品字格) detail for close-ups and print. |
| `MESH_RES` (`--mesh-res`) | `640` | `640` | `960` | Controls conformal Laguerre triangle subdivision (`h_sub` = `0.22 mm` at `640`, `0.15 mm` at `960`). `640` already passes all 3 gates with `0.00%` stray light; `960` refines curved domes for extreme oblique turntable angles or raw flat-STL inspection. |
| `--stitch-relief` (via `FORGE_FLAGS`) | `0.0` | `0.15`–`0.20` | `0.20` | Adds subtle woven-thread micro-shading across each stitch while preserving honest thread colours. |

> **Tip**: Once a high-resolution lens (`TARGET_RES=280`) is forged, use `make relight` to iterate on resolution, exposure, pinhole size, or SPP **without re-solving the lens**.

### 2. Still Image Quality (`render_mitsuba.py`)

| Variable / Flag | Default | High Quality | Ultra / Print | Visual Effect |
| --- | --- | --- | --- | --- |
| `RES` (`--res`, `--res-x`, `--res-y`) | `1024` | `1440`–`2048` | `4096`–`7680` | Output pixel resolution (`uhd-still` renders `7680×7680` safely via auto-capped wavefront passes). |
| `SPP` (`--spp`) | `256` | `512` | `1024`–`2048` | Particle-tracing samples/pixel. Higher `SPP` removes Monte Carlo noise and smooths faint 4% double-bounce internal Fresnel reflections in the dark background. |
| `--pinhole-samples` (in `RENDER_FLAGS`) | `16` | `32` | `64` | Vogel-spiral points across the circular emitter disk (`PINHOLE_MM > 0`). Increase at `>= 1440 px` or large pinholes (`>= 1.0 mm`) for completely band-free penumbras. |
| `PINHOLE_MM` (`--pinhole-mm`) | `0.8` (LED) / `0.5` (RGB) | `0.8` or `0.5` | `0.0` (ideal point) | Physical emitter diameter. `0.8 mm` gives realistic `0.4 mm` screen blur; `0.5 mm` matches a rotating laser diffuser; `0.0` produces razor-sharp point-source caustics. |
| `--spectral-samples` (in `RENDER_FLAGS`) | `9` | `15` | `21` | Wavelength bands when `DISPERSION=0.0044` (eliminates discrete rainbow stepping on high-res dispersion renders). |
| `--exr` (in `RENDER_FLAGS`) | off | on | on | Writes a 32-bit float linear OpenEXR alongside the PNG for lossless HDR colour grading. |
| `GAIN` / `EXPOSURE` | `1.2` / `0.0` | `1.0`–`1.2` / `0.0` | tune via `relight` | Avoid highlight clipping on bright white borders (`EXPOSURE=-0.2` adds highlight headroom). |

#### Copy-Paste Still Recipes

```sh
# 1. Built-in high-quality 1440px colour still (TARGET_RES=280, 512 spp)
make hq-still PATTERN=patterns/hainan_deer_caustic.tex

# 2. Archival 4K (4096x4096) colour still + 32-bit linear EXR (370px target, 1024 spp, 32 pinhole pts)
make render PATTERN=patterns/hainan_deer_caustic.tex \
    TARGET_RES=370 MESH_RES=960 RES=4096 SPP=1024 \
    RENDER_FLAGS="--pinhole-samples 32 --exr"

# 3. Publication-grade 3-lens chromatic-free RGB laser still (2048px, 512 spp, 45 mm Gaussian beam)
make rgb-render PATTERN=patterns/hainan_deer_caustic.tex \
    TARGET_RES=280 RES=2048 SPP=512 BEAM_WAIST_MM=45.0 \
    RENDER_FLAGS="--pinhole-samples 32 --exr"

# 4. Smooth physical PMMA spectral dispersion still (2048px, 15 Cauchy wavelengths)
make dispersion-still PATTERN=patterns/hainan_deer_caustic.tex \
    TARGET_RES=280 RES=2048 SPP=512 \
    RENDER_FLAGS="--pinhole-samples 16 --spectral-samples 15"

# 5. Fast exposure / resolution tweak on an already-forged lens (skips solver)
make relight PATTERN=patterns/hainan_deer_caustic.tex \
    RES=2048 SPP=512 EXPOSURE=-0.2 RENDER_FLAGS="--pinhole-samples 32"
```

### 3. Video & Animation Quality (`--kinetic` & `--spin-360`)

| Variable / Flag | Preview | HD Production | 4K / Master | Visual Effect |
| --- | --- | --- | --- | --- |
| `TARGET_RES` | `0` | `220`–`280` | `280` | Higher `TARGET_RES` prevents stipple flicker as refractive ribbons sweep across the screen. |
| `RES_X` / `RES_Y` | `512×512` or `1280×720` | `1440×1440` or `1920×1080` | `2560×1440` or `3840×2160` | Frame dimensions (`16:9` widescreen or `1:1` square). |
| `FRAMES` / `FPS` / `STEP` | `120` / `10` / `4` | `240` / `30` / `1` | `360`–`480` / `60` / `1` | `STEP=1` renders every frame; `60 fps` makes fast kinetic light sweeps silky smooth. |
| `ANIM_SPP` | `64` | `128`–`192` | `256`–`384` | Reduces frame-to-frame grain on grazing-angle caustics and dark-background reflections. |
| `--pinhole-samples` (in `RENDER_FLAGS`) | `8` (anim default) | `16` | `16`–`32` | Eliminates penumbra stepping during slow rotation. |
| `CRF` | `18` | `15` | `12`–`14` | H.264 quality factor (lower = higher bitrate; `14` preserves fine dark-background caustic filaments without banding). |

> **Resuming long animations**: `frames` and `video` enable `--no-overwrite` by default, so if you stop a 4K/60 fps render midway, re-running the same `make video` command resumes cleanly from the last rendered PNG frame. Run `make clean-frames` only when starting fresh at a different resolution or lighting setting.

#### Copy-Paste Video Recipes

```sh
# 1. Built-in HD colour kinetic sweep (-50 -> 0 -> +50 deg, 1440x1440, 192 spp, 30 fps, CRF 15)
make hq-video PATTERN=patterns/hainan_deer_caustic.tex

# 2. Built-in 1080p monochrome 360-degree seamless loop (240 frames, 30 fps, CRF 15)
make mono-360-hd PATTERN=patterns/hainan_deer_caustic.tex

# 3. 1080p 60 fps colour 360-degree showcase loop (360 frames = 6s @ 60 fps, 256 spp, CRF 14)
make clean-frames PATTERN=patterns/hainan_deer_caustic.tex
make video PATTERN=patterns/hainan_deer_caustic.tex \
    TARGET_RES=280 RES_X=1920 RES_Y=1080 FRAMES=360 STEP=1 FPS=60 \
    ANIM_SPP=256 CRF=14 ANIM_MODE_FLAG="--spin-360" \
    RENDER_FLAGS="--pinhole-samples 16" \
    VIDEO_FILE="$(pwd)/build/hainan_deer_caustic_color360_1080p60.mp4"

# 4. 4K (3840x2160) 30 fps kinetic colour master (CRF 13)
make clean-frames PATTERN=patterns/hainan_deer_caustic.tex
make video PATTERN=patterns/hainan_deer_caustic.tex \
    TARGET_RES=280 RES_X=3840 RES_Y=2160 FRAMES=240 STEP=1 FPS=30 \
    ANIM_SPP=256 CRF=13 RENDER_FLAGS="--pinhole-samples 16" \
    VIDEO_FILE="$(pwd)/build/hainan_deer_caustic_4k_kinetic.mp4"

# 5. High-quality 3-lens RGB laser kinetic animation (1440x1440, 192 spp, 30 fps, CRF 14)
make rgb-video PATTERN=patterns/hainan_deer_caustic.tex \
    TARGET_RES=280 BEAM_WAIST_MM=45.0 RES_X=1440 RES_Y=1440 \
    FRAMES=180 FPS=30 ANIM_SPP=192 CRF=14 RENDER_FLAGS="--pinhole-samples 16"
```

### 4. GPU Tuning Notes (Apple Silicon Metal & NVIDIA CUDA)

- `BACKEND=auto` automatically selects `cuda_ad_rgb` (NVIDIA CUDA + OptiX) or `metal_ad_rgb` (Apple Silicon Metal).
- Wavefront launches are automatically capped to `<= 16M` active rays/pass so 4K/8K renders never run out of VRAM. On high-VRAM GPUs (24 GB+ CUDA or 32 GB+ Apple Silicon unified memory), you can keep `SPP` high (`512`–`1024`) with minimal wall-clock penalty.
- Re-encoding existing PNG frames at a lower `CRF` or different `FPS` takes only a couple of seconds without re-rendering:
  ```sh
  make encode PATTERN=patterns/hainan_deer_caustic.tex FPS=60 CRF=13 \
      VIDEO_FILE="$(pwd)/build/hainan_deer_caustic_reencoded.mp4"
  ```
