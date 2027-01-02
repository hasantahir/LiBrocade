# Changelog — `librocade` (LaTeX / LuaTeX Package)

All notable changes to the `librocade` LaTeX package are documented in this file.
Licensed under `AGPL-3.0-or-later OR LicenseRef-Commercial`.

---

## [Unreleased]: Cloths mirrored to the stitch

Small corrections after 4.0.0, found by weaving the same designs with the package and with the WeChat mini program. Proportions, bands and motifs are those of 4.0.0; single stitches, separators and rows of motifs move by a stitch or a row. `compatibility=3.6` is not affected (90 cloths compared, all the same).

### Fixed
- **Borders and separating rows on bricks:** the right half of an odd row started a brick too early, so that it was not the mirror image of the left half.
- **Separators** halfway between two stitches went either way by rounding; now both halves of the cloth decide alike. With `symmetry=left-right`, a separator that the figure fit has moved takes its mirror image with it.
- **Motifs on bricks** stand on an even row of the cloth, where a brick lies on the axis; on an odd one the motif in the middle stood half a brick beside it. The same goes for the motifs and separators of a belt, whose zigzag now starts from the axis.
- **Seeds** (`pane seeds`, `density=rich`) keep clear of warp stripes, are centred in the height of the pane, and have their mirror image in a mirrored cloth.
- **Long and fine cloths:** TeX's rounding grows along a cloth. The chain at the far end of a 24 cm belt lost a row at a stitch of 0.04 cm, and the band `mountain` came out uneven on `lattice=square`.
- **WIF of a pinzi cloth:** where bricks of one yarn touch, the brick on the axis of a motif had both of its two warp ends raised, so its colour did not show in the woven cloth (`\liwif`, both the standard file and the one for AdaCAD). A brick now gives up one end at most. The drawing, the chart and the JSON were not affected. New check in `tests/librocade-wif.tex`: every brick of the face shows.

### Tests
- `tests/librocade-proportions.tex` also checks that mirrored cloths and belts are their own mirror image at five stitch sizes on both lattices.

---

## [4.0.0] - 2027-01-01: Proportions, the brick lattice, motifs drawn for bricks

Cloths differ from 3.6.0; `compatibility=3.6` draws them as before.

### Changed
- **The grid and the density no longer change the proportions of a cloth.** Side bands, borders, chains, pane and motifs keep nearly the same size at `grid=coarse`, `standard` and `fine`; the grid sets only how finely they are drawn. The five bands of the package are charted for each grid (11, 15 and 21 rows), with lines one stitch wide. The density changes only chains, teeth and seeds: the rows of a chain that is left out stay plain ground. In 3.6 a band always took 15 rows, so that the motifs were 0.9 to 3.5 times as tall as the bands depending on the options; they are now about 2.6 times as tall throughout.
- **`lattice=pinzi`, the brick lattice, is the initial lattice.** `loom-model` and `structure=backstrap brocade` no longer choose the square one; `lattice=square` still does.
- **Bands on bricks** are charted brick by brick and have the same size as on squares; before, they were copied stitch for stitch and came out twice as wide. Chains, teeth, separators and selvedges likewise. In `\DeclareLiBand` a unit is a row of the standard grid both ways.
- A cloth has an odd number of rows, so that its upper half mirrors the lower one on bricks too.
- **The 21 documented Li motifs, and `pine`, `spiralfrog`, `twindiamond`, `sun`, `moon`, `roads`, `person` and `coconut`, are redrawn brick by brick:** `human`, `frog`, `fish`, `turtle`, `crab`, `deer`, `bird`, `ox`, `banyan`, `ancestors`, `lizard` and `butterfly`, and in the `heritage` library `goat`, `elk`, `kingfisher`, `peacock`, `duck`, `hill`, `star`, `saltire` and `sapling`. Each is drawn for the grid of its cloth instead of being scaled: lines are one, two or three bricks wide at the coarse, standard and fine grid, frontal motifs are mirror images of themselves to the brick, and no brick stands alone. They are new drawings of the package; no chart or cloth is copied. `compatibility=3.6`, and engines other than LuaLaTeX, keep the earlier drawings.
- **The initial `figure-pool` holds only the twelve documented Li motifs.** `pine`, `spiralfrog`, `twindiamond`, `sun`, `moon` and `roads`, drawings of the package, are woven when they are named; `coconut` has left `heritage figures` likewise. The same seed therefore chooses other motifs than in 3.6. `compatibility=3.6` keeps the former pools.
- **The five bands of the `heritage` library** (`diamondchain`, `crosses`, `zigzag`, `flowers`, `chevrons`) are charted for each grid, as those of the package are, with diagonals of half a brick a row.
- **The 63 motifs of the libraries `comms`, `computing`, `nano` and `kids`, and the three figures drawn by formula, are redrawn brick by brick** in the same way, at the height of the Li motifs. Circles have eight sides with slopes of half a brick a row.
- **The fifteen bands of these libraries** (`am`, `fm`, `memory`, `clock`, `fibre`, `crystal`, `metasurface`, `etch`, `dinoprints`, `pawprints`, `paperdolls`, `hui`, `nested`, `ikat`, `pebbles`) are charted for each grid and lattice. The shader bands are no longer twice as wide on bricks; the same goes for band shaders of one's own.
- The styles `comms course`, `c course` and `nanophotonics` make a cloth 14 cm wide, with room for the arrows, and the first two weave the messages `3018` and `1005`, which fit the borders on bricks.
- Where a separator between two motifs finds no room, all separators of the row are left out, not only that one.
- `seed-spacing` is initially `auto`: 16 stitches at the standard grid, and as far apart on the others.

### Added
- **`proportions=free`** with `band-height`, `motif-height` and `pane-height` (lengths), for sizes of one's own. The design check then only reports, also when it is `strict`.
- **`length`**, the length of the cloth along the warp (the same as `height`). A longer cloth repeats its rows of motifs.
- **`loom-width`**, without an initial value: nothing limits the width of a cloth. If it is given, the design check notes a wider cloth and the number of strips to weave it in, and the booklet says so too.
- **`compatibility=3.6`**: the layout, the bands and the initial lattice of 3.6.
- `tests/librocade-proportions.tex`, `tests/librocade-brickmotifs.tex` and `tests/librocade-subjects.tex`.

### Known
- Bands made with `\DeclareLiBand` or as a stitch shader follow the grid by scaling.

### Documentation
- **The English manual describes version 4.** Every picture has a number and a caption, and labels under pictures stay on one line. Every cloth passes the strict design check; the few that break a rule on purpose say so, and the build fails if another one does.
- The pictures show the documented Li motifs. The drawings of the package's authors have a section of their own in the chapter on the libraries.
- New: how the weaver sits and what that means for the width of a cloth, with a drawing; the keys of version 4; brocades inside TikZ pictures as an appendix. Remarks on earlier versions are in the version history only.
- **The Chinese manual is the translation of the new English one**, with the same chapters, pictures and captions, and the same strict check of its cloths. Its words agree with those of the package: 挑花杆 for a pattern rod, 手艺人 for the artisans.
- **The READMEs are rewritten** for version 4, with new pictures.
- The examples `librocade-heritage` and `librocade-loom` keep the rules of the design check again.

### Fixed
- The design check reported a fault twice when the pane has two rows of motifs.
- The teeth along the pane were still the wide ones of 3.6: two macro names were mixed up, so the new ones were never drawn.
- On a belt the chain at each end was drawn 3.5 cm inside, across a motif, instead of at the end.
- On the square lattice, rounding made some triangles of the bands and teeth one row too tall.

### Interlocking motifs, hooked and lozenge figures

After a comparison of the package's motifs with published motif charts and photographs of Li cloths (26 Dec 2026). The new layout and figures are compositions of the package from geometric ideas; no chart or cloth is copied. Existing cloths do not change: the 65 cloths of the examples and their WIF, JSON and CSV files are the same as in 3.6.0.

#### Added
- **Interlocking motifs (`centre=interlock`, LuaLaTeX):** the pane is a half-step lattice of lozenge cells that share their outlines, with nested outlines inside them, hooks that grow from the innermost one where the motif leaves the cloth empty, and the motifs of `figure-sequence` (one per row of cells, from the middle outwards; `blank` for outlines only) or two motifs of the pool chosen by the seed. The colours change from row to row. Each motif is measured on the loom and drawn at the largest whole unit that keeps clear of the outlines; motifs always stand upright and are never cut by the edge of the pane. The pattern covers some 35 to 55 % of the pane, against about 20 % with separate figures at the initial settings. Works on square and pinzi lattices.
- **`interlock-cell=auto|<rows>`** (half the height of a cell, at least 12) and **`interlock-edge=hooks|teeth|lines`**.
- **Figures in the `heritage` library:** `strengthgod` (the Great Strength God, with people inside the body), `person`, `lozengefrog`, `lozengebirds`, `lozengecrab` and `lozengeturtle`; the styles `hooked figures` and `lozenge figures` make them the figure pool. The pools `heritage figures` and the initial `figure-pool` are as before.
- **`\LiHook[<options>]{<x>}{<y>}{<direction>}`**: a hand or foot of short fingers at the end of a limb, for figures of one's own.
- **Design check:** `\lidesigncheckvalue{cover}`, the share of the pane's stitches that carry pattern; the contact rule also covers an interlocking pane.
- The provenance source `charts` (motif charts and photographs of Li cloths, as a general idea), and a source card in the appendix of both manuals.
- `examples/librocade-interlock.tex`.

#### Documentation
- The badges at the heads of sections are gone, and option pictures that showed no visible difference were removed or replaced by enlarged swatches.

#### Fixed
- The manuals described the figure `human` as the Great Strength God; it is a standing figure with raised arms. `strengthgod` is the god.
- A comment on the figure `bird` tied it to a legend for which no source was found.

#### Tests
- `tests/librocade-interlock.tex` (132 checks): ten figures and several cell sizes on both lattices, no motif touching its outlines, the cover, the symmetry of the outlines, the same shapes for every seed, the eight directions of `\LiHook` and the records of the new figures.

---

## [3.6.0] - 2026-12-22: Balance, bolder motifs, plied yarn, the design check

The designs differ from 3.5.0 (bands centred, figure lines bolder, seeds further apart), and so does the woven look of the grains (plies, twist slant). Panels are measured by the design check, which only warns unless `design-check=strict`.

### Added
- **Foreword** by Hasan T Abbas, a personal note, in both manuals and both READMEs.
- **The design check (`design-check=strict|warn|off`, initially `warn` until the artisans have agreed the limits):** after the artisans' review of a satellite design (17 Dec 2026: motifs too small, the cloth empty, stars too dense to weave and more than an accent, motifs better set apart on a grid, the chart to be drawn on brick paper), every panel is measured before it is woven: the largest empty square of the pane over the height of the median motif (at most 1.45), the motif's height over the pane (at least 25 %) and its box over its cell (at least 12 %); the seeds' share of the pane's pattern (at most 35 %) and their pitch (at least 8 mm); motifs touching a separator, an edge, a band or another motif (none); what the fit changed (a note); motifs outside their cells (at most 5 %); left-right balance (at most 35 %) and size ratio (at most 1.8; a note, since the fit may draw a wide motif smaller); the longest float (at most 10 mm); the stitch (at least 0.5 mm); and, as a note, a square lattice to be transferred to brick paper. In strict mode a panel that breaks a rule is drawn as a flat chart under a report (English or Chinese) giving each issue, its measure and a fix (the figure scale to use, the number of cells, the seed spacing, the grid), and `\liexportall`, `\liwif`, `\lichart`, `\lijson`, `\lisvg`, `\lipng` and `\libooklet` write nothing from it. `\lidesigncheck` gives the report as text, `\lidesigncheckvalue{<key>}` a value; the limits are starting values in `librocade.designrules`. The loom records what wove each stitch (figure, seed or other) for the check. Calibrated on the satellite design and on the package's own panels and examples.
- **`band-alignment=centre|edge`** (initially `centre`): the repeats of the five core bands, the chain rows, the dashed stitch rows, the teeth of the pane edge, the strands of the fringe and the seeds start from the middle of the cloth, and the shader bands (`hui`, `nested`, `ikat`, user shader bands) take their origin at the middle stitch with the right half mirroring the left (`foldx`), so that everything outside the pane is the same on the left and on the right (the bands of the comms, computing and nano libraries, which draw signals along a time axis, are not folded); the cloth is made an odd number of stitches wide; the dye tones of the repeats are chosen in mirror pairs. `edge` keeps the layout of 3.5. With `symmetry=both`, a rich cloth and the five bands are exact mirror images (0 cells differ; 3280 differed in 3.5).
- **Motifs fitted to their cells (`figure-fit=true|false`, initially `true`):** on the loom every motif of the pane is first drawn where it stands, with the unit and line weight it would have, into a scratch region that weaves nothing, and so are the separators and the edge rows of the pane; the loom weaves each on its own and looks for contacts stitch by stitch, as the design check counts them. A motif that touches nothing is drawn exactly as before (so a cloth that was clear does not change). One that touches is helped a step at a time and measured again after each: first what costs nothing (a motif drawn low or high in its box moves to the middle of the pane, one against the side of the pane moves in, a separator moves into the middle of the free space), then a stitch less of line weight, then a separator left out where the two motifs keep clear without it, and last a unit less (the larger of two motifs that touch). When nothing touches, weight and size are given back one step at a time wherever that touches nothing new. The edge rows of the pane (`pane-edge`) are always kept. Mirrored motifs keep one size; a motif that touches even at a unit of one stitch stays at that size and the design check reports it, and what the fit changed is reported as a note (`fit`). `figure-fit=false` draws the motifs as before 3.6. Fixes the motifs that overlapped dividers, edge teeth and side bands with `line-weight=auto` (17 Dec 2026), on pinzi and on small cloths alike.
- **`line-weight=auto`** (the new initial value): figure lines about six tenths of the grid unit, two stitches at the usual three stitches a unit. Figures with lines an even number of stitches wide are woven about a stitch boundary (the loom snaps their fills and odd lines to half stitches about it, `\LiStitchFill` places its stitches half a stitch off the axis), so that the symmetric figures stay exact mirror images.
- **`twist-style=ply|hatch`**, **`twist-angle`** (32), **`plies`** (2): the plies of the yarn as slanted segments between crevices that follow the projected helix, one crevice per ply and turn, a turn being π d_h / tan θ long; each segment in the tone of its ply, shaded on the side away from the light, with a crest towards it.

- **WIF for AdaCAD (`\liwif[for=adacad]`; `\liexportall` writes it as `<name>-adacad.wif`):** AdaCAD 5 reads only the first number after "=" on a line of a lift plan or treadling (and one digit of each later shaft of a tie-up line) and draws a lift plan through a tie-up it leaves empty when the file has none, so a standard WIF opened there as weft stripes only. The AdaCAD file gives a direct tie-up and each raised shaft of a pick on a line of its own, counts the ends from the right and the picks from the top (so that AdaCAD shows the cloth as drawn), and gives the spacing in ends and picks per centimetre. `\lidrawdown` reads it (and any pick given on several lines) as the standard file. The standard WIF is unchanged.
- **Manual: "Maxing out a cloth"** (EN and ZH, Quick Start chapter): the keys at full strength by group (composition, edges, yarn, light), the room the motifs need ($15u+14$ rows with toothed edge rows), an order that passes the design check, and the cost of each level (chart 3 s and 64 kB to fibres and relief 8 s and 3.5 MB for a 9 by 10 cm panel).

### Changed
- The demonstration examples (heritage-maxed1, loom, loom-paper EN/ZH, review EN/ZH, v31-matte, weaver-180, yarn) were reworked to pass the design check and are compiled with `design-check=strict`: taller (heritage-maxed1, 10 cm), larger motifs (`figure-scale` 1.2 to 1.4), fewer or more cells, no edge rows or bands on the small fringe panels.
- `seed-spacing` is 16 stitches (9.1 mm at the standard grid; 10 before), so that the seeds stay an accent.

- **The fringe is always the ends of the warp.** `fringe-bending-length` is `2cm` initially (0.25 cm before, chosen by eye), the bending length of a cotton fibre, the least a cotton yarn can have: c = (r T / g)^(1/3) with the published r = 0.53 mN mm^2/tex^2 and T = 0.145 to 0.177 tex (Li et al., Indian J. Fibre Text. Res. 40, 2015, 288-292). Side fringes stand out from the cloth instead of drooping like wet silk. A value below 0.8 cm gives a warning. The examples use the initial value.
- `maxed`, `librocade-heritage-maxed` and the panel of "Maxing out a cloth" have their fringes at the two ends of the warp (`fringe=both`) instead of at the selvedges (`fringe=sides`), where the weft turns back and leaves no loose ends. `fringe=sides` stays for a cloth shown turned.
- `message` with `border=twined` gives a warning: the cord is laid on the cloth, so the message is not woven (`dotted`, `dashed` and `braid` carry it).

### Removed
- **`fringe-mode=knotted|random`** (tassels in palette colours, drawn without knots) and **`fringe-coding=pam4`** (strand lengths carrying a message): no cloth has such fringes. The keys are still accepted, so older documents compile; a value that was removed gives a warning and the warp ends are drawn. For knotted ends use `fringe-style=knotted`. `loom-model=free` and the course styles (`comms-course`, `c-course`, `nanophotonics`) no longer set them; the messages of the course styles stay in the borders.
- **Duplicate examples:** `librocade-kids-candy` and `librocade-kids-belt-candy` (the stitches of `librocade-kids` and `librocade-kids-belt` in the palette `candy`; add `palette=candy` to those), `librocade-kids-standalone` (`librocade-kids-candy` without its top-bottom symmetry, 1.2 % of the stitches; its exports overwrote those of `librocade-kids`) and `librocade-nano-standalone` (the cloth of `librocade-nano` stitch for stitch, with the same export name).

### Fixed
- **Option lists may begin with a line break or a space** (`\librocade[` with the first key on the next line gave "Unknown option"), in every drawing command. The comments in nine examples that warned of it are gone.
- **A cloth may stand in a cell of a `tabular`,** also with a figure whose test holds `&&`: the `&` was read as the end of the cell.
- `librocade.lua` carried a second, older header naming the LPPL; the file is under `AGPL-3.0-or-later OR LicenseRef-Commercial`, as the whole package.
- `examples/librocade-satellite-standalone.tex` compiles again (its last line was incomplete).
- Knotted tassels hang up to 1.57 strand lengths from the hem, but the picture kept room for one: they ran into the scale bar and past the edge of the picture. The bounding box, the anchors and `fit-width`/`fit-height` now count their true length.
- `examples/librocade-heritage-maxed.tex` set an A4 page inside `standalone`, which cut off the left and top edges of the cloth; the page is now cropped to the cloth.
- The ply strokes of the grains (3.5) slanted as the other twist: an S twist now rises to the right on a horizontal float, as in the manual and on the brick grains.

### Tests
- `tests/librocade-options.tex` (14 checks): option lists after a line break or a space, and cloths in the cells of a table.
- `tests/librocade-invariance.py` also varies `twist-style` and `twist-angle, plies` (the design stays the same).
- `tests/librocade-wif.tex` (20 checks): for a panel on both lattices, a band and a belt, the standard WIF keeps its lift plan, and the file for AdaCAD, read as AdaCAD 5 reads it, gives the cloth's drawdown the right way up.
- `tests/librocade-designcheck.tex` (56 checks; run in strict mode; the initial value is warn): the package's panels pass and no motif touches anything (also on pinzi and on an 8 by 6 cm cloth, with stripes too); a cloth whose motifs are clear is drawn exactly as with `figure-fit=false`; a panel made like the satellite design is stopped (scale, accent, stitch), drawn as a chart, and its exports refused; warn and off modes; each rule on its own; with `figure-fit=false` a crowded pane reports the contact. `tests/librocade-topology.tex` sets `design-check=warn` (its small panels test the weave).

---

## [3.5.0] - 2026-12-15: The woven look, calibrated; the design kept exact

The render work planned after a review of the render engine of 87d5afa, in full: bug fixes, grains woven in, hand-woven variation, finishing, views at several scales, a complete weaving plan, provenance shown with every design, calibration on the photographs already shared, and a review loop with the artisans. Every appearance setting changes the drawing only: the stitch grid, the chart, the booklet, the WIF and the JSON are the same, byte for byte, whatever the material (new `tests/librocade-invariance.py`: three cloths under ten appearance variants, and a control). The woven pictures differ from 3.4.1.

### Added
- **Render engine (Hasan T Abbas, 87d5afa):** soft relief and arch-tuck shading through PDF Multiply image XObjects; Kubelka-Munk shading of yarn in linear light with the actual light vector and Kajiya-Kay anisotropy; spun micro-fibres as sheared dashed striations in O(1) (PDFs 3 to 9 times smaller); a heavy-elastica fringe ten times faster; domed tie-down beads; grouped SVG paths and a faster PNG rasteriser.
- **Grains woven in:** a soft contact shade under the middle of each grain instead of a shadow all round; the ends run under the binding warp; ply-twist strokes in two tones; with `fibres=true` rounded grains with spun striations and a few loose hairs crossing the outline (fibres no longer switch the rounded grains off).
- **Hand-woven variation (`hand`):** grain ends a little longer or shorter (5.9 per cent at `hand=1`, as measured: 5 to 7.5 per cent on a photographed belt), grains a little plumper or thinner, rows wandering in the slow waves of the beat, grains packed closer between rows of pattern, batten bands (about 2 per cent over eight to fifteen picks), and selvedges swelling out by up to half a millimetre. A well-mixed hash (`mix01`) replaces, for this variation, the linear `hash01`, which gave neighbouring grains values in a ramp.
- **Measured presets only (`material=cotton|plain`):** `cotton` (initial) has `hand=1`, two ply tones (the ply's turns modulate a float's tone by about 5 per cent on the belt), dye lots (floats of one yarn differ by 3.6 per cent on the belt) and the ground's dye mottle (1.4 per cent); the glow of bright yarn on a dark ground is not measured and is off; `plain` is exact. Presets frozen from reviews are applied with `preset=<file>`.
- **Warp at its own density:** warp stripes, selvedges and separators are drawn end by end with the texture of the warp-faced ground, also on 品字格, without lines between the ends; a stripe of a colour and the ground shows as fine pinstripes. Warp patterning shows its two warp layers (`warp-layers`).
- **Finishing:** seams of sewn strips stop at the selvedges and are rows of twined stitches, one in every column; the twined cord is a heading of countered twining (two rows of short stitches of opposite twist meeting in small chevrons, the two yarns alternating), as on the photographed hems; the classic fringe is pairs of two-ply cords with the turns of their plies, splaying a little; `fringe-style=knotted` (synonym `tassel`) ties pairs of split ends in overhand knots hung low enough for a netted look, with tassels below.
- **Views at several scales:** `scale-bar` (initially true: a centimetre of the cloth under every panel and belt); `drape=<folds>`, `drape-depth`; `\liactualsize[<options>]` (the cloth at the size it is woven, rulers in millimetres, a 1 cm check square; `actual-size-window`, `close-up`, `actual-size-at=centre|pattern`, `actual-size-notes`); `\liviews[<options>]` (the whole panel, a close-up four times enlarged where the pattern is richest, and the panel in folds, under the same light). `\lisvg` and `\lipng` draw the same rounded grains.
- **The weaving plan ("Before you weave"):** the size on the loom (`take-up` 10 per cent, `draw-in` 8 per cent), the warp to wind (`loom-waste` 30 cm), the ground weft for its picks, the yarn to prepare (`yarn-allowance` 1.5), the picks of ground and of pattern, the most bobbin passes in a pick, the pattern rods and the longest float, warnings for floats over 10 mm, more than 30 rods or more than six passes (`librocade.bookletlimits`), and where the motifs come from; then a page with the cloth at actual size (`booklet-swatch`). Allowances and limits are stated starting values, to be agreed with the weaver.
- **Provenance with every design:** figure info keys `relation`, `source`, `guidance` and `li name` (the motif's name in the Li language, when the artisans give it); the figures of the package carry the provenance of the manual's appendix. The catalogue labels each figure documented, generated, new design or transcribed; the booklet says what each motif is, after what, by whom and whose guidance informed it ("not recorded" where empty); `\lijson` (`figures`) and `\lirecipe` (`provenance`) carry the fields with `kind` and `by`.
- **For the artisans:** `\lireferencerequest` (the request for reference photographs and a test swatch, with a table and a line for permission; English and Chinese); `\lireviewsheet` (the render at actual size beside a frame for the swatch, questions to tick, the settings); `\lireview{<file>}` (the review as JSON to fill in; with an empty name it is kept beside the last recipe as `<recipe>-review.json`); `\lireviewsuggest{<file>}` (the settings it asks for, as the style `review suggestions`); `\lireviewaccept{<review>}{<preset>}` (accepted settings frozen as a `librocade-preset` file with the version, date, reviewer and a checksum; a change of brick aspect is recorded, not applied, because it changes the chart).
- **Examples:** `librocade-review` and `librocade-review-zh` (scale bar, actual size and close-up, the review sheet).
- **Tests:** `tests/librocade-invariance.py`; `tests/librocade-review.lua` (review changes, frozen presets and their checksum, the close-up window); `tests/librocade-grains.py` measures the spread of grain lengths (0.035 to 0.095 at `hand=1`) and checks the shapes with `material=plain`; `tests/librocade-joints.py` checks brick floats with fibres.

### Changed
- **Whip stitches** became twined stitches (see Finishing). **Fringe cords** are thinner.
- **Documentation (English and Chinese):** reference entries for every new key and command; sections "Actual size and close-ups" and "The artisans' review of a render"; in the appendix "Calibration of the woven look" (what was measured on which photograph, the values and the settings they set, and what is not measured) and the provenance of the new components.

### Fixed
- Fibres drifting sideways up the cloth on glossy yarn.
- Bands in the ground at the period of the stitch (tone per warp end and a smooth mottle).
- LuaTeX "bad page direction" warnings from the relief shadow XObjects.
- The seam line and its stitches ran across the selvedge stripes.
- Dark lines between the ends of warp stripes (the ground showed between them).

### Decisions and limits
- `brick-aspect` stays 2, as on the artisans' brick paper; skirt cloths measure about 1.55 (`brick-aspect=1.55` for renders of them). It changes the chart, so no material preset sets it.
- The slant of floats (median 2.9 degrees on the belt) is measured but not drawn.
- Rows of single bricks are drawn as bricks (weft floats), as the belt photograph shows; only the warp (stripes, selvedges, separators) is drawn at the warp's density.

---

## [3.4.1] - 2026-12-14: Paper for the loom

Three loom-side tools, after the artisans' brick paper with counting lines every ten bricks and their wish for symmetric motifs to stay symmetric. Cloths and exported weaving files are unchanged from 3.4.0 apart from the version recorded in them.

### Added
- **Paper for the loom (`\lipaper`, `\libooklet`, `\lisymmetry`, `\lisymmetryvalue`):** `\lipaper` prints blank design paper, brick paper (品字格纸, rows offset as on the cloth) or squared paper (田字格纸), the size of the last cloth or `paper-columns` by `paper-rows`, with a blue counting line every `paper-counting` cells, numbers along the bottom and the left and rows counted from the weaver's end; cells shrink from `paper-cell` (6 mm) down to `paper-min-cell` (4 mm) to bring the paper onto one page, paper on pages of its own is turned to a landscape page when that needs fewer pages or allows larger cells (`paper-orientation=auto|portrait|landscape`; landscape pages with `pdflscape`, now loaded by the package), and paper that still does not fit is cut at counting lines (or halfway between two, where that saves much of a page) so the sheets join up. `\libooklet` prints the last cloth as a weaving booklet the way the artisans read a chart: turned a quarter turn, so that each column is one pass of the weft woven in one go, column 1 (the weaver's end) on the left, the next pass the next column to the right, cells counted from the top (the left edge of the cloth), and on brick paper every second column shifted half a brick down (`booklet-direction=columns`, initial; `rows` keeps the chart upright, read row by row from the bottom). It opens with a page on how to read it (`booklet-guide`, initially true; on its own as a one-page leaflet with `\libookletguide`, examples `examples/librocade-booklet-guide.tex` in English and `librocade-booklet-guide-zh.tex` in Chinese): a small diamond (two passes of ground, seven of pattern in two yarns, symmetric on its lattice) charted and counted exactly as the booklet does it, with the legend, the chart, the counted passes (a worked pass added up to its length), the notes and the steps of working pass by pass explained; it follows the direction, lattice, language, print mode, counting end and units of the booklet, and takes the cloth's colours. A page "Before you weave" (`booklet-threads`, initially true) lists what to prepare when starting from bare threads: the size of the cloth, the warp ends and their spacing, the colours of the warp in order, the ground weft, and for each pattern yarn the bricks it covers and a rough length on the face. Then a legend of yarns, the chart in colour or in black and white with a symbol per yarn (`booklet-print=colour|mono`), shrunk until a whole column fits on a page and cut into pages from the weaver's end, and for every pass a box to tick and the counted runs of ground and yarn from the top or bottom (`booklet-count-from=top|bottom`, also `left|right`), in cells or warp ends (`booklet-counts`), with passes of ground only given as a range, repeated passes referred back and notes for the half-brick shift, bundled threads and the pattern rod. `\lisymmetry{<chart>}` (or `{}` for the last cloth) reports mirror, top-bottom and half-turn symmetry on the lattice of the chart, with the closest axes, the number and list of differing cells, and the chart with those cells outlined; `symmetry-by=shape` compares outlines only; `\lisymmetryvalue{mirror|flip|point|differ|axis}`. On 品字格 a mirror maps rows onto rows of the same shift, so symmetry is that of the cloth, not of the text of the chart. `\liimport` warns when an imported chart is nearly mirror-symmetric (two cells, or at most one in twenty-five, differ) and lists the cells. All texts in English and Chinese (`language`). New `tests/librocade-loomside.lua` (40 checks: symmetry on both lattices, agreement with a search over every axis on random charts, the import warning, counted runs, pages, the size and orientation of design paper, the example of the guide, the turned booklet and the threads to prepare).
- **Examples:** `librocade-loom-paper` (English) and `librocade-loom-paper-zh` (Chinese): a chart's symmetry, a cloth, its booklet in colour and in black and white, and blank brick paper on a landscape page; `librocade-booklet-guide` (English) and `librocade-booklet-guide-zh` (Chinese): the reading guide as a two-page leaflet, in colour and in black and white.

### Changed
- **Documentation (English and Chinese):** a section "Paper for the loom" in the chapter on the weave and the loom (the workflow from drawing to booklet, and symmetry on 品字格 with a lattice-symmetric and a text-symmetric diamond side by side) and reference entries for the new commands and keys; `\liimport` documents the symmetry warning.
- **Dependency:** the package loads `pdflscape` (for landscape pages of design paper).

---

## [3.4.0] - 2026-12-09: Artisan Revisions: Symmetric Binding, 品字格 Bricks, Charts and Categories

Revisions from the artisans who advise the authors. With `tie-symmetry=none` and a square lattice, every weaving file (WIF, charts, JSON) is that of 3.3.0, apart from the list of figures added to the JSON export and the version recorded in exported files; the woven pictures differ, because the floats now touch (see Changed), and so does the size of fitted cloths with a fringe (see Fixed) and the grouping of `\licatalogue`.

### Added
- **Symmetric binding points (`tie-symmetry=mirror|none`, initial `mirror`):** each float along a pick is bound symmetrically about the vertical axis of its motif (recorded for every stitch when it is woven), or of the cloth when it belongs to none or several. The natural binding points are staggered by the distance from the axis (the twill becomes a chevron), and runs are scanned outwards from the axis, in pairs across it. A motif and its mirror image, and two motifs placed symmetrically about the cloth, are bound as mirror images; floats along the warp are scanned outwards from the middle row of a top-bottom symmetric cloth; back floats follow the same rule. `none` keeps the binding points of 3.3.
- **品字格 (`lattice=pinzi`) as the artisans describe it:** `brick-aspect` (initial `2`) makes every stitch a brick twice as long as it is tall, so that half-brick steps run at 45 degrees (it replaces `warp-aspect` on this lattice); every brick is a float of its own, bound at its two ends, on the face (drawn as yarn, with the fibres, bundled threads and relief of the yarn options) and in the WIF; figures are drawn narrower in stitches by the brick aspect, so they keep their shape and their 45-degree strokes step half a brick per row; figure tiles stay square. `lattice=tianzi` is a synonym of `square` (田字格).
- **Techniques:** `technique=single-face` (and `relief`) selects the pinzi lattice; `technique=warp patterning` (经线提花) the square lattice with floats along the warp; `structure=single-face relief` is `backstrap brocade` on the pinzi lattice.
- **Charts (`\LiChart[<lattice>]{<rows>}`, `\DeclareLiChartFigure`, `\LiIfPinzi`):** motifs given stitch by stitch (brick by brick on pinzi, rows offset as on brick paper), woven exactly as charted. `\DeclareLiChartFigure[colours={a=1, b=E8C547}]` fixes the colour of each symbol (a thread of the palette by its number, or a colour).
- **Geometric ideas, not copies (`\LiGeometry[size=, spacing=, rings=, symbols=]{diamond|square|star}`):** concentric outlines of a diamond, a square or an eight-pointed star generated by rule for the lattice of the cloth (on 品字格 a brick is taken where the outline touches it, so 45-degree lines step half a brick and vertical lines are 1-2-1). The figure `brickdiamond` (nested diamonds) and the star of `librocade-pinzi-star` are generated this way instead of being copied from the artisans' charts. The provenance appendix states the policy (no design is copied from a source; only geometric ideas and colour schemes are taken), adds the relation "geometric rule", a source card for the artisans' charts and photographs of December 2026, and rows for the components derived from them.
- **Designs from the mini program (`\liimport{<file>}`):** a design drawn in the mini program 织锦小工坊 and exported as JSON is a recipe: its geometry (the motif as a chart: lattice and rows), its colour scheme (palette and the colour of each symbol, `charts.<name>.colours`) and its size (`width`, `height`, `stitch-size`). `recipe=<file>` weaves it as exported; `\liimport` declares its palettes and motifs only, for use by name. A recipe without a `librocade` version gives no warning, and fields that librocade does not know are ignored. Example: `examples/librocade-design.json` and `librocade-design.tex`; both manuals gain the section "Designs from the mini program".
- **Flat chart look (`look=woven|chart`):** every stitch a flat, unlit cell with a dark line between neighbours (bricks on pinzi); flat fringe strands and twined cords. The weave, the screening and the exports are unchanged.
- **Recipes:** `\lirecipe[title=...]{file}` writes the choices behind the last panel (`\librocade` or the `brocade` environment) as JSON: its options in order, with those of `\lisetup` before them; the palettes, styles and charts that the document declared and the panel uses; the libraries it needs; the version that wrote it. The key `recipe=<file>` applies a recipe (also in `\lisetup`); later options override it. Another version gives a warning; a missing library is an error. A recipe can only set options: no `%`, no `#` except in `"#RRGGBB"` colours, balanced braces, and no commands but lengths. `\liexportall` also writes `<prefix>-recipe.json`.
- **Belts (`layout=belt`):** after a photograph of a belt on the backstrap loom and the artisans' remark that such narrow webbing is woven from the bottom up and its chart turned to suit the weaver. A narrow band woven lengthwise (4 cm by 24 cm on 品字格 unless given after the key), its figures stacked along it from the bottom up, each nearly as wide as the band between the selvedges, from `figure-sequence` (repeated) or the pool; `belt-separator=triple|dashes|zigzag|dots|none` (triple: dashes, zigzag, dashes, as on the loom); a chain row at each end. `figure-orientation=upright|left|right|down` turns the figures.
- **Turned charts:** `\lidraft[draft-rotate=0|90|180|270]`, `\lichartsvg[rotate=...]` and `\lichart[rotate=...]` turn a chart by quarter turns (90 to the left); the numbers, title and legend stay upright and picks are still counted from the weaver's end. A text chart turned a quarter turn has a line per column of the cloth and says where pick 1 is.
- **`tie-speck`** (initial `0.12` of a stitch; `0` hides them): the width of the narrow speck of warp that a tie-down shows in the woven look.
- **Rounded grains on a fine ground (`grain-shape=pill|brick`, `grain-roundness`, `grain-cover`, `ground-ends`):** in the matte woven look each float between two binding points is a rounded grain of plied yarn (corner radius 0.45 of its height), covering part of its cell (on bricks 0.84 along and 0.86 across, as measured on photographs of single-face cloth; 0.86/0.88 on the square lattice; 0.92 for floats along the warp), so that the binding end shows between grains and a line of ground between rows, in the ground's own colour. Grains are lit as yarn (darker edges and ends, a lit band, twist lines at full detail, a soft shadow on the ground, small differences of tone). The ground is a warp-faced plain weave whose ends lie as far apart on the page as the warp's (four under a brick of the initial size), each with its own tone. Measured on the photographs (tape measure in one of them): grain pitch 1.13 to 1.18 mm along a row (librocade's brick: 1.14 mm), grains about 1.5 times as long as tall on skirt cloths. `grain-shape=brick` keeps the earlier drawing (tie specks); glossy and classic finishes, `fibres=true` and embroidery keep it too; with two or three grid threads the grains lie side by side. Files are smaller than before (a default panel: 82 KB against 143 KB). New `tests/librocade-grains.py` (grain aspect, fill, cover and ground share against the measured ranges); `tests/librocade-joints.py` now checks `grain-shape=brick`. The SVG and PNG exports still draw floats as cells.
- **Topology of the cloth (`\litopology`, `\litopologyvalue{<key>}`):** reads the lift plan of the last woven cloth and decides whether it hangs together (no set of threads can be lifted off the rest: the digraph "passes over" is strongly connected, after Grünbaum and Shephard and Clapham), warning if not, and measures how its threads interlace (share of neighbouring crossings at which a thread changes sides; longest floats on the face). Engine: `M.hangs`, `M.interlacing`, `M.topology`; `M.wif` can return its lift plan. Both manuals gain the section "The cloth as a doubly periodic link" in the mathematics chapter (the weave as a link in the thickened torus, alternating diagrams, hanging together, Clapham's 4k bound, interlacing), with six references.
- **`tests/librocade-topology.lua`** (texlua: known weaves, cloths that fall apart, agreement with a search over every set of threads on 300 random small cloths, Clapham's bound for k = 1 on every 2 by 2 and 3 by 3 cloth) and **`tests/librocade-topology.tex`** (lualatex: seven woven cloths on both lattices, a belt, a band, a figure and warp patterning all hang together).
- **`tests/librocade-geometry.tex`** (with `tests/librocade-geometry-check.lua`; run with `lualatex` from the root of the repository): every chart of `\LiGeometry` is symmetric from left to right and from top to bottom on both lattices (331 cases), and nested diamonds lie exactly on closed outlines.
- **`tests/librocade-joints.py`:** inside a solid block on a dark ground, the dark share is at most 5% on the square lattice and 10% on 品字格 (the specks), and 0% with `tie-speck=0`.
- **Palette `hainan-neon` (also `hainan_neon`):** sampled from photographs of a warp-patterned cloth (经线提花) on the backstrap loom, woven in fluorescent yarns: neon green, neon pink, lemon yellow, sky blue, black, orange and violet on the red of its plain-woven ends.
- **Motif categories and creators:** `\DeclareLiFigure[category=<class>/<category>, creator={<name>}]`, `\LiSetFigureInfo` and `\lifigureinfo`. Traditional categories: animal, plant, figures, tools, auspicious, symbols; innovative: original. The core and heritage figures carry their categories; `\licatalogue` groups the figures by category and shows creators; `\lijson` exports the figures of a cloth with their categories and creators.
- **Manuals woven on bricks:** both manuals set `\lisetup{lattice=pinzi}` in their preamble, so their pictures are woven on 品字格 unless they show the square lattice or keys that act on it alone (`warp-aspect`, `max-float`, `tie-pattern`, `tie-symmetry`, `float-direction`, the loom models, embroidery) or carry a message in the border; the Start chapter says so, and the first cloth of the manual uses `structure=single-face relief`.
- **Manuals (English and Chinese):** a section on fringes (placement and direction, classic and dense, warp ends and knotted tassels, the heavy elastica, PAM-4, the twined cord, anchors, fitting, limits and file size); a rewritten section on the 品字格 lattice with the working assumptions; symmetric binding points; entries for every new key and command.
- **Checks:** `tests/librocade-symmetry.lua` (run with `texlua` from the root of the repository): mirror images, symmetric motifs about the cloth, top-bottom folding, the `max-float` limit, and equality with 3.3 under `tie-symmetry=none`.
- **Examples of 品字格 at full strength:** `librocade-pinzi-maxed` (the maxed-out cloth of frog, turtle, fish and human between wave bands, from library elements only, on bricks), `librocade-pinzi-star` (a single-face panel with an eight-pointed star generated by `\LiGeometry`, and frogs and people charted brick by brick with `\DeclareLiChartFigure` and categories) and `librocade-pinzi-heritage` (heritage figures and the brick diamond on bricks), each with the styles `yarn light`, `yarn close`, `yarn showcase` and `chart`; `librocade-pinzi` and `librocade-export` updated for 3.4.
- **Examples:** standalone examples `librocade-heritage` (a Ha skirt panel), `librocade-kids` and `librocade-kids-candy`, `librocade-kids-belt` and `librocade-kids-belt-candy` (a 32 cm belt), and `librocade-nano` (a nanophotonics cloth in a cosine palette), each with three yarn settings: `yarn light` (opens anywhere), `yarn close` and `yarn showcase` (for PNGs).
- **`examples/Makefile`:** `make` builds every example, `make png` makes PNGs for sharing (with Poppler), `make clean` and `make distclean` tidy up.
- **`doc/images/readme-cloths.jpg`:** the picture at the head of the READMEs.

### Fixed
- **`fit-width` and `fit-height` with a fringe:** the room kept for the fringe is the longest strand it can have (1.02 times the base length of the edge, 0.76 cm for a PAM-4 fringe) instead of a fixed 0.85 cm, so a cloth wider than about 11.6 cm with side fringes no longer exceeds `fit-width`, and a small cloth is no longer shrunk.
- **Dense fringe with PAM-4:** the dense style keeps the length of each coded strand, so the code can be read from the curtain.
- **`\licatalogue`:** names with underscores (the `hainan_*` palettes) no longer break the catalogue; the catalogue always shows the components on the square lattice.
- **Figure shaders and medallions on bricks:** on a pinzi lattice, figures drawn by a shader (`fig:zoneplate`, `fig:sunflower`, `fig:beam`, in a pane, a tile or a swatch) and the lozenge medallions of `centre=medallions` are drawn narrower in stitches by the brick aspect, as other figures are, so that they keep their shape; the sideways sway of the fringe is the same on the page as on the square lattice, and a swatch of bricks is never wider than `swatch-width`.
- **Spurious warning:** "The central pane has only -N stitch rows" is no longer given for bands, figure tiles, pics of bands and the catalogue, which have no pane; it is given only for a panel whose pane is too low.
- **WIF notes on pinzi:** they now say that every brick of the face is bound at its two ends, and that the twill order binds the back floats.

### Changed
- **Woven look without gaps:** weavers pointed out that cloth shows no gaps between yarns. The floats now touch, pick against pick and end against end, in every drawing (matte, glossy, plain threads, one float per stitch, `\lisvg` and `\lipng`); under each float lies its cell in the yarn's own shadow colour, and shadows are in the yarn's own colour, so no ground shows between threads. A tie-down shows as a narrow speck of the warp end in a shallow dent of the yarn (`tie-speck`), not as a warp end drawn full width with a dark shadow. On 品字格 every brick stays its own float bound at its two ends, as the belt photograph shows; the outlines of bricks belong to the chart (`look=chart`, `\lidraft`, `\lichartsvg`). Measured inside a solid block: 2% dark (square) and 7% (品字格, the specks), against 18% to 41% in the drawing of 3.4 before this change.
- **Authors:** the manuals (title pages and PDF metadata) and the READMEs name five authors: Hasan T Abbas, 符桂英 (Guiying (Sarah) Fu), 王芳 (Wang Fang), 杨美娇 (Yang Meijiao) and 唐劭岩 (Tang Shaoyan).
- **Copyright and licensing:** the headers of the package, engine, libraries and tests name all four authors; the READMEs and `COMMERCIAL-LICENSE.md` name Hasan T Abbas, who handles licensing inquiries (Hasan.Abbas@glasgow.ac.uk).
- **READMEs:** shortened to a summary in English and Chinese; the history of each version is in this file and in the appendix of the manual.
- **Repository:** rendered files (PDF, PNG, JPEG, SVG, WIF, TXT, CSV and JSON) are no longer tracked; the compiled examples and the files they export are rebuilt with `make` in `examples/`. Images that are sources live in `doc/images/`.

---

## [3.3.0] - 2026-12-08: Yarn Physics: Bundled Picks, Spun Fibres and a Heavy-Elastica Fringe

Releases the yarn options added on `main` after 3.2.0 (commits `bf22cc6` and `781ecd0`), with the corrections listed below. With the new keys at their initial values, every picture and exported file is that of 3.2.0, apart from the slant of the twist grooves on horizontal floats (see Fixed) and the version recorded in exported files.

### Added
- **Bundled pattern picks (`grid-threads=1|2|3|1-3`, initial `1`):** two or three pattern threads laid together in the shed of a pick row. The count is set per row, since all the floats of a row share one shed; `1-3` (synonyms `mixed`, `auto`) draws the count of each row from the seed, about one row in five with a single thread. The count is carried into every export:
  - WIF: a `[WEFT THICKNESS]` section gives each bundled pick its thickness, announced in `[CONTENTS]` and the notes;
  - text and CSV charts: rows marked `x2` or `x3`, with a legend line;
  - drafting chart SVG (`\lichartsvg`): `x2` and `x3` labels beside the rows;
  - JSON: `grid_threads` and `row_threads` (bottom to top);
  - `\lisvg` and `\lipng`: the separate threads of each float.
  - a row without pattern stitches has no pattern pick and is recorded with one thread; with `float-direction=vertical` the count belongs to each column of floats and is drawn but not recorded (`\liwif` says so).
- **Spun fibre texture (`fibres=true`, synonym `fibers`; `fibre-density`; `yarn-detail=fibre`):** ply grooves, lit crests and filaments in the pattern threads, the ground beads, warp stripes, binding ends and twined cords. PDF only; it enlarges the file by about a factor of ten.
- **Heavy-elastica fringe (`fringe-style=dense`) and `fringe-bending-length` (initial `0.25cm`):** each loose end is an inextensible elastic rod, clamped at right angles in the hem, with a natural curl shared by neighbouring ends in locks of about 4 mm. Its shape is the minimum of its bending and gravitational energy, found by damped Newton steps on a tridiagonal Hessian with the load raised in stages, so that an end settles into its stable shape and never into a looped one. The shape depends on the gravity number `(L/c)^3`, with `c` the bending length. The cloth hangs from its upper edge: the bottom fringe hangs with curled tips, side fringes droop, and a top fringe lies flat. The solver is `M.hang` in `librocade.lua`.
- **Physics checks (`tests/librocade-physics.lua`, run with `texlua` from the root of the repository):** the solver against the natural shape without load, small-deflection beam theory (within 0.1%) and Peirce's cantilever angle of 41.5 degrees at twice the bending length, its convergence up to a gravity number of 100000, and the row counts of `grid-threads`.
- **Manuals (English and Chinese):** entries for `grid-threads`, `fibres`, `fringe-style`, `fringe-bending-length` and the revised `twist`.
- **Example:** `examples/librocade-yarn.tex` (with its compiled PDF) shows the four options and writes the `yarn-bundles.*` export files.

### Changed
- **Float ends with `fibres=true`:** floats end square and tuck under the binding warp, with a narrow shaded band, instead of the rounded capsule ends of `781ecd0`.
- **`grid-threads` per row:** `781ecd0` chose the count float by float (from its colour and length), so that floats of one row, woven in the same shed, could carry different numbers of threads, and its hash was linear in the row number. The count is now chosen per row with the well-mixed hash of the shader library.
- **`grid-threads` in exports:** the earlier commits drew bundled threads in the PDF only, while the WIF, SVG, PNG, charts and JSON still described one thread per row.
- **`fringe-style=dense`:** the earlier version drew each end as a curve of prescribed curvature (sums of sinusoids across the edge, with the angle clipped at about 62 degrees) and no load, so that side fringes stayed horizontal and the shape did not depend on the length or stiffness of the ends. It is replaced by the energy minimum above.

### Fixed
- **Twist on horizontal floats:** the slant of the ply grooves now turns with the yarn. Earlier versions drew horizontal floats with the slant of a vertical thread, which showed the opposite twist (S looked like Z). The grooves are also inset so that they stay on the float; the first groove used to run past the end of a float. Vertical floats keep their slant, and the back view is unchanged.
- **Initial values:** `781ecd0` changed the matte rendering of ordinary floats even with `grid-threads=1` and `fibres=false` (the widths of the float bodies, the twist dash and the shadow). Those values are restored, so that 3.2.0 documents render as before.

---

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
