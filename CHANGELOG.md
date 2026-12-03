# Changelog — `librocade` (LaTeX / LuaTeX Package)

All notable changes to the `librocade` LaTeX package are documented in this file.
Licensed under `AGPL-3.0-or-later OR LicenseRef-Commercial`.

---

## [Unreleased] - branch `caustics`: Optical Caustics from Li Brocade

### Added
- **Library `caustic` (`librocadelibrarycaustic.code.tex`, optional):** the palette `caustic` (black ground with crimson, gold, ivory and blue), the style `caustic` (black ground and pane, no fringe, selvedge, border or relief, no dye variation or thread contrast) and `\licausticexport`, which writes the stitch grid of the last cloth as JSON (`\lijson`) for the caustic tools.
- **Caustic tools (`caustics/`):** `caustic_forge.py` (a librocade `.tex` or `.json` file, or any PDF, to a freeform PMMA lens by circular-aperture optimal transport and a non-paraxial Snell heightfield; writes `<stem>_lens.stl`, `<stem>_colormask.png` and `<stem>_scene.json`), `setup_blender_scene.py` (Blender and BlendLuxCore scene: stills, tricolour LEDs, OTM colour filter, kinetic turntable), `trace_check.py` (forward ray trace of a lens in Python, a preview without Blender), a `Makefile`, and five patterns in `caustics/patterns/`.
- **Appendix C of both manuals, Optical Caustics from Li Brocade:** motivation, the files of the repository, optical principle and geometry, light sources and LuxCore settings, porting figures, bands and fields, the preflight checks, tricolour and colour-filter projection, the kinetic animation, a numerical check of the patterns with ray-traced previews, software and hardware requirements, and a command reference. References to Schwartzburg et al. (2014) and Yue et al. (2014).

### Changed (second commit of the branch)
- **Style `caustic`:** also sets `lattice=pinzi` and `warp-aspect=0.78`, so every caustic cloth is counted on the pinzi lattice in the proportions of a warp-faced cloth.
- **`caustic_forge.py`:** two more preflight checks: a lattice other than `pinzi` is reported (rejected with `--strict`), and `--target-res` must reach about 1.5 times the longer side of the cloth in rows divided by the warp aspect, so the half-stitch offsets are resolved (139 for a 92 x 71 panel).
- **`Makefile`:** `hq-still` uses a 256 x 720 polar mesh and `HQ_FLAGS` (`--tri-led --split-angle 0.6`); new `uhd-still` (7680 px); `relight`, `trace` and the `GAIN`/`EXPOSURE` of `render` are kept.
- **New pattern** `caustics/patterns/hainan_deer_caustic.tex`.
- **Appendix C:** the style sets the lattice and warp aspect; six preflight checks, with explicit rows for the target resolution and the `pinzi` lattice; measured values and ray traces of the five patterns (the pinzi panels at `--target-res 140`); `--target-res 140` in the `--strict` example.

### Changed (relative to the files supplied for the branch)
- The option lists of the caustic patterns and of the appendix examples begin right after the bracket (a line break before the first key is read as part of its name).
- `Makefile`: new targets `relight` (render from an existing lens without a new solve) and `trace` (ray-trace preview); `render` now passes `GAIN` and `EXPOSURE`.
- Appendix C states the measured sag, slope and crease angles of the patterns, the path of `coconut-pinzi.json`, and that `caustic_forge.py` writes the STL but no point clouds.

### Changed (third commit of the branch)
- **`setup_blender_scene.py`:** `--res-x` and `--res-y` for frames of any aspect ratio (they override `--res`); `--spin-360` with `--frames` (default 240) for a seamless linear 360-degree turntable loop, which takes precedence over `--kinetic`; the camera frames itself on the screen (the focused brocade fills 65% of the frame height, the matte screen is 25% larger than the visible area, at least 20 mm clearance from the spinning disc). The screen and camera of the previous version are no longer created as well, so the scene holds one of each.
- **`Makefile`:** `RES_X`, `RES_Y`, `FRAMES` and `FFMPEG_VF`; `frames` renders frames 1 to `FRAMES`; new targets `mono-360-preview` (720p, 60 frames) and `mono-360-hd` (1080p, 240 frames), both greyscale; `relight` takes `RES_X` and `RES_Y`. `blend` keeps `--kinetic`, `render` keeps `GAIN` and `EXPOSURE`, and the `trace` target is kept.
- **Appendix C:** the 360-degree loop, the frame size and framing, the two new targets and a command example.
- **`.gitignore`:** Python virtual environments and caches, LaTeX auxiliary files, the outputs of building the manuals at the repository root, `build/` folders, Blender scenes and backups, STL and MP4 files, archives, and operating-system and editor files.

### Fixed (physical accuracy of Blender/LuxCore caustics)
- **`caustic_forge.py`:** vectorized separable 2D Power diagrams; crease-preserving intra-stroke transport regularization (removes discrete Power-cell stippling inside motifs while keeping sharp $C^0$ jumps across dark voids); non-paraxial thick-slab exit-aperture expansion (`exit_clear_ap_mm`) so perimeter rays never graze the rim blend ramp; `order=3` cubic spline polar resampling with explicit rings at the entrance and exit clear apertures (`384` solver grid and `220 x 540` polar mesh by default).
- **`setup_blender_scene.py`:** signed-dihedral `bmesh` shading (`apply_optical_crease_shading`, `--split-angle 1.8` default) that sharpens only true mechanical $90^\circ$ perimeter corners and concave $C^0$ V-valleys on the sculpted optical surface while keeping all convex optical swells and the cylindrical PMMA glass barrel 100% smooth (eliminating dotted prism arrays without blacking out oblique/$90^\circ$ refractions or washing out dark voids); native collimated `AREA` LED pinhole emitter (`--pinhole-mm 0.8` default, `0` for an ideal point `SPOT`) with exact radiometric flux matching; balanced `65%` CPU / `100%` OpenCL forward light-tracing partition; and explicit `LINEAR` fcurves for `--spin-360`.
- **`trace_check.py`, `Makefile` and Appendix C:** `trace_check.py` reconstructs over `exit_clear_ap_mm` with cubic interpolation and optional `--pinhole-mm`; `Makefile` exposes `PINHOLE_MM ?= 0.8`, updates mesh defaults (`384`, `220 x 540`) and drops low `--split-angle` overrides; Appendix C (both languages) and `caustics/README.md` updated to match.

---

## [3.1.3] - 2026-12-03: Documentation and Release Consistency

### Fixed
- **Version reported by the engine (`librocade.lua`):** `M.version` is now `3.1.3` (it still read `3.0`), so WIF, SVG, JSON and chart files record the version that wrote them. `\ProvidesPackage` is v3.1.3.
- **Undocumented keys of version 3.1 (`doc/`, `doc-zh/`):** reference entries for `yarn-finish`, `fringe=sides|left|right`, `fringe-direction`, `border=twined`, `twined-cord`, `selvedge=hainan` and the palettes `hainan-indigo`, `hainan-ochre`, `hainan-forest` and `hainan-festival`; `loom-model` and `max-float` now state the initial `max-float=3` (5 before 3.1).
- **Version history of the manuals:** entries for 2.9, 3.1, 3.1.1, 3.1.2 and 3.1.3.
- **Overfull lines in the English Start chapter:** `\keyv{structure}{backstrap brocade}` and a break point in the library file name.
- **README.md:** the licence section states the AGPL and commercial dual licence (it still named the LPPL); the file table lists `CHANGELOG.md`, the licence files and every example with the files it writes, and no longer lists manual PDFs that are not distributed; the opening describes the pinzi lattice. README-zh.md updated to match.
- **Release date of 2.9** in this file aligned with README.md (2026-11-30, after 2.8 of 2026-11-29).
- **Examples:** recompiled, so that the committed PDFs and exported files (`*.wif`, `*.svg`, `*.png`, `*.txt`, `*.csv`, `*.json`) come from this version.

No design changes.

---

## [3.1.2] — 2026-12-03 — Chinese Manual Font Auto-Detection & Cross-Reference Fixes

### Fixed
- **Chinese manual font crash on macOS/Windows (`librocade-doc-zh.tex`):** Replaced hardcoded `Noto Serif CJK SC` / `Noto Sans CJK SC` calls with a cross-platform `\IfFontExistsTF` font cascade (`Songti SC` / `PingFang SC` / `Heiti SC` / `STFangsong` on macOS, `Noto CJK SC` / `Fandol` on Linux, `SimSun` / `SimHei` on Windows).
- **`microtype` + `luatexja` compatibility (`doc/librocade-doc-preamble.tex`):** Disabled `microtype` font expansion when `ctexrep` is active and skipped redundant `\cjkfont` scanning under `ctexrep`; added `extendedchars=false` to the `lidoc` `listings` style.
- **CJK inside `listings` (`doc-zh/librocade-doc-export.tex`):** Changed the `\liexportall` title inside `codeonly` to ASCII so `listings` never mangles multi-byte UTF-8 glyphs.
- **Missing cross-reference labels (`doc-zh/` & `doc/`):** Added `\section{幻灯片、行内符号与性能}\label{sec:beamer}` and `\section{常见问题与排查}\label{sec:troubleshooting}` to `doc-zh/librocade-doc-export.tex` and `\section{Troubleshooting}\label{sec:troubleshooting}` to `doc/librocade-doc-export.tex`; replaced `&&` in `\LiStitchFill` examples with `and(...,...)`.
- Removed stray `librocade-doc.log` from the distribution archive.

---

## [3.1.1] — 2026-12-02 — Tabular Safety, PDF Bucket Optimization & Manual CJK Fix

### Fixed
- **Crash/hang inside `tabular` environments (`librocade.sty`):** Replaced `&&` inside `\li@fitscale` (and all other `pgfmath` expressions in `librocade.sty`) with pure TeX `\ifnum` / `and(...)`, preventing TeX from interpreting `&` as a column alignment tab when `\librocade`, `\lifigure`, or `\lishader` is placed inside a `tabular` cell (such as `\screencell` in Chapter 4 of `librocade-doc.tex`).
- **Compact PDF colour streams (`librocade.lua`):** Quantized matte spun-cotton `slub` variation to 3 discrete levels (`0.98`, `1.00`, `1.02`) so floats share compact PDF colour buckets instead of emitting per-float colour switches across large multi-cloth manuals.
- **Faster macOS manual startup & zero missing CJK glyphs (`doc/`):** Reordered `\lidoc@cjkfonts` in `doc/librocade-doc-preamble.tex` to check `Songti SC` / `STSong` before `Noto Serif CJK SC` (avoiding a full `luaotfload` font database reload on macOS) and wrapped inline Chinese terms (`品字斜格`, `踞腰织机`, `方格设计稿`, `织锦小工坊`) in `\licjk{...}`.

---

## [3.1] — 2026-12-02 — Matte Spun-Cotton & Directional Loom Finishes

### Changed
- **Authentic Matte Spun-Cotton Thread Physics (`yarn finish=matte`, default):**
  - Replaced glossy rounded-capsule pattern floats with tightly packed matte cotton floats (`0.94 * P` height, `0.04 * P` seam tuck, butt caps) featuring deterministic per-float cotton slub, subtle hand-beaten weft micro-waver, soft matte underside fold, diffuse upper cotton crown (no plastic white specular highlight), S/Z-twist ply grooves, and crisp ground-warp tie-downs (`0.86 * T`).
  - Softened plain-weave ground interstices (`0.18 * contrast` instead of `0.50`) and packed warp beads tightly (`0.94 * T` × `0.96 * T`) for authentic warp-faced backstrap cloth density.
  - Updated `loom model=physical` default `max float` from `5` to `3` to produce the woven twill grain inside filled motifs seen on hand-loomed Hainan pieces (still freely overridable with `max float=...`).
  - Added `yarn finish=glossy` (alias `classic`) to preserve full backwards compatibility with the v3.0 glossy capsule shader.
  - Synced matte spun-cotton shading to native `.svg` (`\lisvg`) and `.png` (`\lipng`) exporters.
- **Thread-Size & Direction-Compliant Fringes:**
  - Bundled fringe cords every 3 stitches so cord diameter, strand density, 2-ply cotton twist dash pitch (`1.15×` / `0.85×` strand width), and frayed tip length scale continuously with `stitch size`.

### Added
- **Horizontal / Side Fringes:** Added `fringe=sides|left|right` and `fringe direction=auto|vertical|horizontal`, sampling the exact row edge yarn colour exiting the left/right edges, with full bounding-box scaling (`\li@fitscale`, `\li@fitted`) and new `fringe west` / `fringe east` TikZ node anchors.
- **Two-Tone Twined Heading Cord (`双色辫子边`):** Added `border=twined` and `twined cord=true`, rendered natively in Lua (`librocade.twinedcord`) oriented horizontally along top/bottom warps or vertically along side fringes.
- **Authentic Hainan Multi-Stripe Selvedges:** Added `selvedge=hainan` (6-stitch multi-stripe woven warp selvedges).
- **4 Photo-Sampled Hainan Heritage Palettes:** Added `hainan-indigo`, `hainan-ochre`, `hainan-forest`, and `hainan-festival` (plus underscore aliases `hainan_*`).
- **Showcase Example:** Added `examples/librocade-v31-matte.tex` (and compiled PDF + 6-format export bundle `hainan-matte-v31.*`).

---

## [3.0] — 2026-11-30 — Native Export Suite & Dual License

### Added
- Native six-format zero-dependency export engine in Lua (`\liexportall`, `\liwif`, `\lisvg`, `\lipng`, `\lichart`, `\lijson`) plus WIF 1.1 drawdown reader (`\lidrawdown`).
- Dual-licensed under `AGPL-3.0-or-later OR LicenseRef-Commercial` with explicit free access for personal, academic, open-source, and independent artisan hand-weaving use (`LICENSE`, `COMMERCIAL-LICENSE.md`).

---

## [2.9] — 2026-11-30 — Pinzi Staggered Brick Lattice Default

### Changed
- Set `lattice=pinzi` (`品字斜格`) as the default physical backstrap loom geometry, preserving upright 1-2-1 symmetry for vertical stems and traditional Hainan motifs.
