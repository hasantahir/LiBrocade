# Changelog — `librocade` (LaTeX / LuaTeX Package)

All notable changes to the `librocade` LaTeX package are documented in this file.
Licensed under `AGPL-3.0-or-later OR LicenseRef-Commercial`.

---

## [Unreleased] (branch `clo`): shared weaving core

### Changed
- `librocade.lua` now loads `weavecore.lua`, the weaving core shared with the sister package `clo`
  (PNG encoding for `\lipng`, WIF reading for `\lidrawdown`). Install `weavecore.lua` next to
  `librocade.lua`. The outputs are unchanged: the PNG, WIF, SVG, CSV, JSON, text and PDF files of
  `examples/librocade-export.tex`, `examples/librocade-loom.tex` and `examples/librocade-pinzi.tex`
  are byte-identical before and after (built with a fixed `SOURCE_DATE_EPOCH`).

## [3.2.0] - 2026-12-07: Weaver-Aligned Grid, Parallel Ground Ribs & 180+ Drafting Charts

Directly incorporates practitioner feedback from Hainan Li brocade weavers on realistic ground-thread orientation, grid alignment, motif symmetry, single-face relief terminology, and large downloadable drafting charts (`图纸`).

### Changed
- **Ground Weave Parallel to Brocade Floats (`ground-direction=parallel`, default):**
  - Replaced the vertical ground-thread ridges (previously perpendicular to horizontal pattern floats) with realistic horizontal ground ribs running parallel to horizontal brocade floats across PDF, SVG (`\lisvg`), PNG (`\lipng`), and smooth fallback rendering, while preserving vertical warp stripes on explicit stripe selvedges.
  - Added `ground-direction=parallel|perpendicular|horizontal|vertical` (default `parallel`; use `perpendicular` or `vertical` for legacy v3.1 vertical warp-bead rendering).
- **Realistic Aligned Weaving Grid (`lattice=square`, default):**
  - Removed the forced `+0.5` half-grid (`半格`) shift on odd rows from `loom-model=physical` and `structure=backstrap brocade`, so every pattern stitch aligns cleanly to whole grid cells (`对齐格子`) with zero half-cell gaps while retaining realistic twill tie-downs (`max-float=3`, `tie-pattern=twill`).
  - `lattice=pinzi` remains available as an explicit opt-in option for half-staggered studies (`examples/librocade-pinzi.tex`).
- **Strictly Symmetric Diamonds & Motifs:**
  - Fixed vertex snapping on closed stroked shapes (`\LiLozenge[draw=...]`) to snap symmetrically around their own bounding-box centre instead of independently snapping corner vertices.
  - Anchored concentric medallion diamonds (`centre=medallions`) to a shared snapped centre (`\li@loom@centre`), eliminating left-right diamond asymmetry (`菱形不对称`).
- **Full-Width Weaver's Drafting Charts (`\lidraft`):**
  - Changed `draft-columns` initial value from `60` to `0` (full cloth width — cleanly supports 180+ grid-cell designs without truncation).
  - Added 10-cell bold blue major guides, 5-cell medium sub-guides, and numbered column/row counting axes (`draft-numbers=true`) to both `square` and `pinzi` drafts, plus `draft-width=<dimen>` for automatic page-width fitting.

### Added
- **Standalone Downloadable Drafting Chart SVG (`\lichartsvg` & `\lisvg[mode=chart]`):**
  - New command `\lichartsvg[options]{<file>}` (and `\lisvg[mode=chart]{<file>}`) writes a print-ready standalone vector SVG drafting chart with crisp grid lines, 5/10-cell blue counting guides, top/bottom column numbers, left pick numbers, right pattern-rod indices, tie-down markers, and a yarn-swatch legend with stitch counts.
  - `\liexportall` now writes 7 files, adding `<prefix>-chart.svg` alongside `.wif`, `.svg`, `.png`, `.txt`, `.csv`, and `.json`.
- **180-Column Weaver Preset & Showcase:**
  - Added `draft-180` style preset (`180 × 110` aligned grid, `lattice=square`, `ground-direction=parallel`) and `examples/librocade-weaver-180.tex` (with compiled PDF and `weaver-180.*` export bundle including `weaver-180-chart.svg`).
- **Accurate Single-Face Relief Craft Terminology:**
  - Added `technique=single-face` and `technique=relief` (aliases of `brocade`) plus `structure=single-face relief` in `heritage`, accurately documenting Hainan single-sided reverse-woven relief brocade (`单面织 / 反面织凸纹织法`) as distinct from double-face embroidery (`双面绣`).
  - JSON exports (`\lijson`) now record `"ground_direction"` and `"weave_style": "single-face-relief"`.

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
