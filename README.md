# librocade

Procedural Li brocade patterns for LaTeX.

`librocade` draws panels in the idiom of Li brocade, the woven textile of
the Li people of Hainan, with TikZ. Every motif is counted stitch by
stitch, as on the loom: by default on an aligned whole-cell counting grid
(`lattice=square`, eliminating half-cell gaps and keeping diamonds strictly
symmetric) with ground-weave ribs running parallel to the brocade pattern
floats (`ground-direction=parallel`, modelling single-face relief brocade,
*danmianzhi* / `单面织`), or on a half-staggered brick lattice with
`lattice=pinzi`, in a simplified, visually plausible model of the weave. The manual marks its material as heritage reference (after
documented Li textiles), weave study (the model of the loom) or
experimental (motifs of the authors' own invention). One key-value interface, modelled on that of `siunitx`,
controls seven aspects of a design: sparsity, shapes, colour schemes,
motifs, threads, granularity (the size of the grid) and the random seed.

Version 1.1 adds stitch shaders: motifs written as formulas and evaluated
at every stitch, as a fragment shader is evaluated at every pixel. The
manual has a section on the mathematics of the motifs (metrics and level
sets, the square spiral of the running key, the seven frieze groups,
wallpaper groups, warp ikat, Voronoi stones, the Fresnel zone plate,
phyllotaxis, array factors, interference and moire) and the woven
surface is lit by a small path tracer.

Version 1.2 models the loom: every warp end runs from fringe to fringe and
keeps its colour, dye tone and ikat slip, so warp stripes, selvedges and
the fringe are woven from it; pattern floats are merged along the weft
and bound down by ground ends in a twill, satin or tabby (`max-float`,
`tie-pattern`); floats are lit as arched yarns; a pane of another ground
is sewn in as a separate strip; warp-faced proportions are available
(`warp-aspect`); and a weavability screening (now `\liweavability`)
estimates what a cloth asks of a hand weaver (colours and bobbin passes
per pick, distinct sheds, floats and binding points). `loom-model=free` restores the free colouring of 1.1.

Version 2.0 draws the yarns themselves (warp beads, rounded plied floats
with their twist and cast shadows, binding ends, weft loops at the
selvedges, twisted and frayed fringe; `yarn-detail`, `twist`,
`weft-colour`) and the weaver's draft with its pattern rods (`\lidraft`).
It is organised as TikZ is: a core and the libraries `comms`, `computing`,
`nano`, `shaders`, `courses`, `heritage` and `kids` (`\uselibrocadelibrary`, package option
`libraries`); a `brocade` environment and the pics `li panel`, `li figure`,
`li band` and `li swatch`, usable in any TikZ picture and under any
transformation; a node with named anchors (`brocade.pane center`,
`brocade.cell 1`, ...); `stitch cs`; the hooks `every panel`, `every
figure`, `every band`, `every swatch`; and fitting by scaling inside the
picture rather than resizing it.

Version 2.1 chooses the yarn detail from the printed size of a stitch
(`yarn-detail=auto`) and draws floats as round-capped strokes, which
reduces the manual from 24.7 MB to under 10 MB. Warp ikat shaders
(`\DeclareLiShader[warp]`) are dyed into the warp beads, binding ends fall
on raised warp ends, `stitch cs` takes `name=<node>`, and the `brocade`
environment may be nested inside a `tikzpicture`. The catalogue fringes are
restored and the `computing` library loads on its own.

Version 2.2 comes with a new manual, written after the manual of
`pgfplots`: step-by-step tutorials; a reference in which every command,
environment, pic, coordinate system and key has its own definition with
live examples; galleries of every value and every motif; chapters on the
libraries, the mathematics of the motifs, the weave and the loom, speed and
file size, slides and export, and the Lua interface; and an index. Small
cloths (stitches under 0.45 mm on the page) are now drawn with lean
threads, about three times lighter in the PDF file, and TikZ options given
among the options of a cloth (`baseline`, `remember picture`) reach its
picture again.

Version 2.3 adds colours and motifs after photographs of Li cloths woven
today: twelve palettes (`olive`, `cotton`, `cobalt`, `jade`, `gilt`,
`peacock`, `ember`, `orchid`, `neon`, `porcelain`, `vermilion`,
`terracotta`), the twined heading cord `border=braid`, and the library
`heritage`: the figures `goat`, `elk`, `peacock`, `duck`, `kingfisher`,
`hill`, `star`, `saltire` and `sapling`, the bands `diamondchain`,
`crosses`, `zigzag`, `flowers` and `chevrons`, and the fields `diamonds`,
`crosses` and `stripes` (`centre=field, field=diamonds`).

Version 2.4 connects the package to real looms and to `pgfplots`.
`\liwif{<file>}` writes the last woven cloth as a Weaving Information File
(WIF 1.1), with compact or straight threading and a lift plan or treadles,
for weaving software such as Fiberworks, WeaveIt or AdaCAD and for dobby
and Jacquard looms; `\lidrawdown{<file>}` draws the drawdown of any WIF.
`side=back` shows the back of a cloth: the pattern yarns carried behind the
ground up to `back-carry` stitches and tied down, the turns of the
discontinuous weft at the edges of motifs, and the cut ends.
`technique=embroidery` sews the pattern as double-face embroidery. The
library `heritage` gains structural presets (`structure=backstrap brocade`,
`warp ikat`, `double-face embroidery`; `dialect=ha`, `qi`, `sai`, `meifu`,
`run`). For `pgfplots`: `colormap=viridis` (or `active`) and
`cycle-list=<name>` take the colours of a cloth from a colormap or a cycle
list, `\lipalettetopgfplots{<palette>}` gives a palette to `pgfplots` as a
colormap and a cycle list, and the `brocade` environment shares a
`tikzpicture` with an `axis`, so that notes on a plot can point at
`(brocade.cell 1)` or `(stitch cs:col=10, row=4)`.

Version 2.5 corrects the loom model and frames it more carefully.
`tie-pattern=none` now binds floats where needed to stay within
`max-float`; pattern sheds (and the rods of `\lidraft`) include binding
points and back tie-downs; `loom-strict=enforce` also limits bobbin passes
by carrying yarns further behind the ground. The report of what a cloth
would ask of a weaver is now a weavability screening, `\liweavability`
and `\liweavabilityvalue`: an estimate for design review, not a
certification. The manual gains a Start Here chapter, badges that separate
heritage references, weave studies and experimental motifs, a statement of
the limits of the model, a provenance appendix for the heritage material,
and a photographed cloth (reproduced with permission) beside its
interpretation.

Version 2.6 makes symmetry a composition principle, after artisan
guidance: `symmetry=none|left-right|top-bottom|both` and
`top-bottom=structural|literal`. With top-bottom symmetry the upper half of
a panel is made from the random choices of the lower half and reflected:
the same band, borders, chains, dividers, selvedges and fringe; with
`structural` the figures stay upright, with `literal` every stitch is
reflected. On the loom, mirrored rows are bound alike, so their sheds can
share a pattern rod read in reverse. The style `heritage composition`
(`symmetry=both, top-bottom=structural`) is offered for the artisans'
review and is intended to become the default of the heritage presets. The
initial `symmetry=none` keeps existing designs unchanged.

Version 2.7 makes the package and its manual bilingual. The key
`language=english|chinese` chooses the language of the texts that the
package typesets itself (the catalogue, the weavability screening and the
draft), and the manual is also available in Simplified Chinese
(`librocade-doc-zh.pdf`, with its sources in `librocade-doc-zh.tex` and
`doc-zh/`; see also `README-zh.md`). No design changes.

Version 2.8 adds the library `kids`, loaded by default: figures for
children counted on the same stitch grid (the dinosaurs `trex`,
`triceratops`, `stegosaurus`, `brachiosaurus`, `pteranodon`,
`ankylosaurus`, `raptor` and `dinoegg`; the pets `cat`, `kitten`, `dog`,
`puppy`, `rabbit`, `goldfish`, `hamster` and `budgie`; and the child
figurines `child`, `girl`, `friends`, `kite` and `balloon`), the bands
`dinoprints`, `pawprints` and `paperdolls`, the palettes `crayon` and
`candy`, and the styles `dino-figures`, `pet-figures`, `child-figures`,
`kids-figures`, `kids-bands` and `kids-panel`. These are the authors' own
designs and carry no traditional meaning. No existing design changes.

The model is visually plausible, not a mechanical or ethnographic
simulator: it does not represent yarn diameter, tension, take-up, sett,
fibre, spinning, dye chemistry, backstrap-loom mechanics, regional
construction or the full distinctions among the Li techniques.

```latex
\begin{brocade}[seed=5, fit-width=\linewidth]
  \node[white] at (brocade.pane center) {Title};
\end{brocade}

\begin{tikzpicture}
  \pic[li={seed=4}, rotate=30] (f) at (0,0) {li figure=frog};
  \draw[->] (f-brocade.east) -- ++(1,0);
\end{tikzpicture}

\liband{lattice}\lidraft      % the band and its pattern rods
\liwif{lattice}               % ... and its WIF draft (lattice.wif)
\librocade[seed=5, side=back] % the back of a cloth
```

## Files

| File | Purpose |
| --- | --- |
| `librocade.sty` | the package |
| `librocade.lua` | the weaving engine (LuaLaTeX) |
| `weavecore.lua` | the weaving core shared with `clo`: PNG encoding and WIF reading (LuaLaTeX) |
| `librocadelibrary*.code.tex` | the libraries comms, computing, nano, shaders, courses, heritage and kids |
| `librocade-doc.tex`, `doc/` | the source of the manual (compile with LuaLaTeX to obtain `librocade-doc.pdf`) |
| `librocade-doc-zh.tex`, `doc-zh/` | the source of the manual in Simplified Chinese (LuaLaTeX with `ctex`; the Chinese fonts are detected automatically) |
| `README-zh.md` | this description in Chinese |
| `CHANGELOG.md` | the changes of each version |
| `LICENSE`, `COMMERCIAL-LICENSE.md` | the AGPL-3.0 licence and the terms of the commercial licence |
| `examples/librocade-cover.tex` | beamer cover and section slides |
| `examples/librocade-loom.tex` | face and back, a WIF draft and its drawdown, a pgfplots plot in the colours of a cloth; writes `librocade-loom-lattice.wif` |
| `examples/librocade-pinzi.tex` | the coconut palm on the square grid and on the pinzi lattice with their drafts, and the face and back of a backstrap brocade panel; writes `librocade-pinzi-lattice.wif` |
| `examples/librocade-export.tex` | the seven export formats from one compile; writes `coconut-pinzi.wif`, `.svg`, `-chart.svg`, `.png`, `.txt`, `.csv` and `.json` |
| `examples/librocade-v31-matte.tex` | the matte and glossy yarn finishes, side fringes, the twined cord, the Hainan selvedge and palettes; writes the `hainan-matte-v31.*` files |
| `examples/librocade-weaver-180.tex` | 180-column weaver's drafting chart (`draft-180`, `\lidraft`, `\lichartsvg`), parallel-ground single-face relief cloth and symmetric black-ground medallions; writes `weaver-180.*` including `weaver-180-chart.svg` |
| `examples/librocade-yarn.tex` | the yarn options of version 3.3: the twist on vertical and horizontal floats, bundled picks (`grid-threads`), spun fibres with tucked float ends, and the heavy-elastica fringe at three bending lengths; writes the `yarn-bundles.*` files |
| `examples/*.pdf` | the compiled examples |
| `tests/librocade-physics.lua` | checks of the fringe solver and of `grid-threads`; run `texlua tests/librocade-physics.lua` |
| `clo/` | `clo`, a sister package for Scottish tweed and tartan (LuaLaTeX, version 0.2.0, in development); see `clo/README.md` |

## Installation

Place `librocade.sty`, `librocade.lua`, `weavecore.lua` and the seven
`librocadelibrary*.code.tex` files in the folder of your document,
or in a local TeX tree such as `texmf/tex/latex/librocade/`. The package
needs LaTeX 2020-10-01 or later, TikZ, `pgfopts` and `graphicx`; the
`colormap` and `cycle-list` keys and `\lipalettetopgfplots` also need
`pgfplots`.

Woven rendering needs LuaLaTeX. With pdfLaTeX or XeLaTeX the same designs
are drawn as smooth vector shapes.

With `language=chinese` the document must be able to typeset Chinese, for
example with LuaLaTeX and `ctex`. The Chinese manual needs `ctex` and
`luatexja` (TeX Live: `collection-langchinese` and
`collection-langjapanese`); it uses the first Chinese fonts it finds
among Songti SC and PingFang SC (macOS), Noto CJK SC, Source Han and
Fandol (Linux), and SimSun and SimHei (Windows).

## Usage

```latex
\usepackage[palette=navy]{librocade}
\lisetup{density=sparse}

\librocade[seed=7]                        % a whole panel
\librocade[seed=3018, comms-course]       % a named style
\librocade[seed=3, kids-panel]            % a panel for children
\lifigure{trex}                           % a dinosaur
\lifigure[fit-height=2cm]{turtle}         % one figure on a tile
\liband[width=12cm]{mountain}             % one side band
\lipalette{indigo}                        % palette swatches
\lishader{field:frets}                    % a swatch woven by a shader
\licatalogue                              % every component, labelled

\librocade[centre=field, field=moire]     % the pane woven by a formula
\librocade[warp-aspect=0.78, tie-pattern=satin] \liweavability
\librocade[nano-figures, separator=stripes,
  figure-sequence={patchgrid, sunflower, srrgrid, zoneplate}]
```

A stitch shader returns the colour of the stitch at `(x, y)`:

```latex
\DeclareLiShader{fig:rose}{
  local r, th = l2(x, y), atan2(y, x)
  if r > 7 * P.u * abs(cos(3 * th)) then return 0 end
  return (r < 2.5 * P.u) and 2 or 1
}
\DeclareLiFigure{rose}{\LiShade{fig:rose}}
```

New material is declared once and used like the built-in components:

```latex
\DeclareLiPalette{glasgow}{1B2A41}{F2C14E,F78154,4D9078,B4436C,E8E1D5}
\DeclareLiFigure{key}{\draw[li thread] (0,3) circle (2.5); ...}
\DeclareLiBand[a row of hourglasses]{hourglass}{...}
\DeclareLiStyle{my cover}{palette=glasgow, lower-band=hourglass}
\DeclareLiCosinePalette{lagoon}{0F1D24}{0.5,0.5,0.5}{0.5,0.5,0.5}{1,1,0.5}{0.8,0.9,0.3}{5}
```

Option names may be written with hyphens or spaces (`figure-scale` or
`figure scale`). Documents written for the earlier single file
`li-brocade.tex` work unchanged: `\LiBrocade`, `\LiCatalogue`,
`\LiDefinePalette` and `\LiDefineFigure` remain as synonyms.

## Authors

Hasan T Abbas and Guiying (Sarah) Fu (符桂英).

## Licence

Copyright (C) 2026 Hasan T Abbas and Guiying (Sarah) Fu (符桂英).

`librocade` is dual-licensed (SPDX: `AGPL-3.0-or-later OR
LicenseRef-Commercial`). It may be used, modified and distributed under the
GNU Affero General Public License, version 3 or later (`LICENSE`).
Personal use, teaching and research, open-source projects, and artisans who
design, weave and sell handmade cloths with it need nothing more.
Integration into closed-source or proprietary products requires the
commercial licence described in `COMMERCIAL-LICENSE.md`.

### Version 2.9 (2026-11-30) — Pinzi (`品字斜格`) Backstrap Lattice

- Added `lattice=pinzi|square` (**`pinzi` by default** under `loom-model=physical` and `structure=backstrap brocade`; `loom-model=free` and `structure=double-face embroidery` use `lattice=square`).
- Under `lattice=pinzi`, odd stitch rows stagger by half a stitch (`0.5` column) so pattern floats, binding warp ends, relief shadows, shaders, `stitch cs:`, back-of-cloth turns, and WIF 1.1 exports follow the running-bond brick skeleton of the Hainan backstrap loom (*juyaoji*), with centered vertical strokes alternating `1–2–1` bricks (`品`) so motifs never lean.
- Updated `\lidraft` to draw staggered brick drafting paper with macro counting guide lines (`draft-guides=10`) when `lattice=pinzi` is active.
- Added the `coconut` (椰树) figure to `librocadelibraryheritage.code.tex` and a verification example in `examples/librocade-pinzi.tex` (with compiled PDF and WIF export).

### Version 3.0 (2026-11-30) — Native Export Suite & Streamlined Manual

- Added six native zero-dependency Lua exporters: `\liwif` (WIF 1.1 with Pinzi shift), `\lisvg` (standalone vector SVG), `\lipng` (native compressed PNG via LuaTeX `zlib`), `\lichart` (counted `.txt`/`.csv` charts), `\lijson` (structured JSON), and `\liexportall`.
- `lattice=pinzi` (`品字斜格`) is now the default under `loom-model=physical`.
- Streamlined the manual (`librocade-doc.tex` / `librocade-doc-zh.tex`) to remove duplicated tutorials, redundant catalogue dumps, and third-party `pgfplots` axis examples.

### New in v3.1 (Matte Spun-Cotton & Loom Details)

- **Matte spun-cotton yarn shader** (`yarn-finish=matte` default, `yarn-finish=glossy` for v3.0 style) across PDF, SVG, and PNG outputs, with `max-float=3` physical twill tie-downs.
- **Thread-size & direction-compliant fringes:** `fringe=none|bottom|both|sides|left|right`, `fringe-direction=auto|vertical|horizontal`, plus `fringe west`/`fringe east` anchors.
- **Loom edge architecture:** `border=twined`, `twined-cord=true` (`双色辫子边`), `selvedge=hainan` (multi-stripe warp selvedges), and four Hainan dye palettes (`hainan-indigo`, `hainan-ochre`, `hainan-forest`, `hainan-festival`).
- See `CHANGELOG.md` and `examples/librocade-v31-matte.tex`.

### Version 3.1.3 (2026-12-03)

- Documentation and release consistency: the keys of version 3.1
  (`yarn-finish`, `fringe=sides|left|right`, `fringe-direction`,
  `border=twined`, `twined-cord`, `selvedge=hainan` and the four Hainan
  palettes) and the new initial `max-float=3` are documented in both
  manuals; the engine reports its version as 3.1.3 in exported files; the
  examples and their exported files are regenerated; the licence section
  of this file now states the AGPL and commercial dual licence. No design
  changes.

### Version 3.2.0 (2026-12-07) — Weaver-Aligned Grid, Parallel Ground Weave & 180+ Drafting Charts

- **Parallel ground weave (`ground-direction=parallel`, default):** Ground-weave ribs now run parallel to the horizontal brocade floats across PDF, SVG, and PNG outputs (matching real Hainan single-face relief brocade, `单面织 / 反面织凸纹织法`), while warp stripes remain vertical. Use `ground-direction=perpendicular` for legacy v3.1 vertical ground ribs.
- **Aligned counting grid & symmetric diamonds (`lattice=square`, default):** Removes the forced half-cell (`半格`) stagger from the default physical loom model so motifs align cleanly to whole grid cells and closed diamonds/medallions stay strictly symmetric (`lattice=pinzi` remains available as an explicit opt-in).
- **180+ grid-cell weaver drafting charts:** `\lidraft` now draws the full cloth width by default (`draft-columns=0`), with 10-cell bold blue / 5-cell medium counting guides, numbered axes (`draft-numbers=true`), and `draft-width=<dimen>` auto-scaling.
- **Standalone downloadable SVG drafting chart (`\lichartsvg` / `\lisvg[mode=chart]`):** Exports a print-ready vector weaving chart with counting guides, pick/rod numbers, tie-down marks, and a colour-swatch legend (`\liexportall` now includes `<prefix>-chart.svg`).
- **Craft terminology & preset:** Added `technique=single-face|relief`, `structure=single-face relief`, the `draft-180` preset, and `examples/librocade-weaver-180.tex`.

### Version 3.3.0 (2026-12-08): Yarn Physics

- **Bundled pattern picks (`grid-threads=1|2|3|1-3`, initial `1`):** two or three pattern threads laid together in the shed of a pick row, one count per row; `1-3` (synonyms `mixed`, `auto`) chooses the count of each row from the seed. The count is carried into the WIF (`[WEFT THICKNESS]`), the text, CSV and JSON charts, the drafting chart SVG, `\lisvg` and `\lipng`.
- **Spun fibre texture (`fibres=true`, synonym `fibers`; `fibre-density`; `yarn-detail=fibre`):** ply grooves, lit crests and filaments in the yarns of the PDF picture, with float ends that tuck square under the binding warp. Meant for close views: it enlarges the PDF file by about a factor of ten.
- **Heavy-elastica fringe (`fringe-style=dense`, `fringe-bending-length`, initial `0.25cm`):** each loose end is an inextensible elastic rod, clamped in the hem and curled towards its tip, whose shape is the minimum of its bending and gravitational energy. The bottom fringe hangs, side fringes droop, and the shape depends on the length of the ends relative to their bending length.
- **Twist on horizontal floats:** the ply grooves now slant as those of a real yarn turned through a right angle; earlier versions showed the opposite twist on horizontal floats.
- With the new keys at their initial values, pictures and exported files are those of 3.2.0 apart from the twist slant on horizontal floats. See `CHANGELOG.md` and `examples/librocade-yarn.tex`.
