# librocade

Procedural Li brocade for LaTeX. `librocade` weaves panels, bands and
figures in the idiom of Li brocade, the textile of the Li people of
Hainan: every motif is counted stitch by stitch and woven by a small
model of the loom in LuaLaTeX. Version 3.6.0. Chinese: [README-zh.md](README-zh.md).

![Three cloths woven by librocade: a Ha skirt panel, a nanophotonics cloth and a cloth for children](doc/images/readme-cloths.jpg)

![One Ha skirt panel shown three ways with `\liviews`: whole with a scale bar, a close-up four times enlarged, and hanging in folds](doc/images/readme-views.jpg)

## Foreword

I grew up in Multan, Pakistan, a city known at home for its blue pottery,
although Central Asia has its own claim to the origins of that craft. The
patterns were everywhere: on mosques, on postcards, in shops. I simply lived
among them, and they trained my eye. I have looked for the design in carpets
and textiles ever since.

In the autumn of 2023 I came to Lingshui, Hainan, to teach for Glasgow
College UESTC, and found another place that wears its patterns in public.
The geometry of Li brocade (黎锦) looked out from road signs and local cafés,
and it caught my eye at once. I soon learned that the traditional Li
techniques of spinning, dyeing, weaving and embroidering are inscribed by
UNESCO as Intangible Cultural Heritage. My Chinese was limited and I had no
background in textiles. What I did have was LaTeX, TikZ and a set of
lectures on communication systems and programming. So I began to draw the
motifs in code and put them on my slides, in the hope of drawing my students
in.

By 2026 the experiment had outgrown the slides. Drawing the patterns was no
longer enough; I wanted to understand the craft. So, without an
introduction, I began to contact Li artisans around Lingshui. To them I was
a foreigner and a stranger from the internet. They could easily have ignored
me. Instead they opened their doors, and first meetings held through
translation apps became conversations that lasted for hours.

Their input has driven the evolution of this work. They have suggested
fixes, shown me how they draw and read their charts, and told me when a
design would not weave well. Above all, they have made sure that the essence
of the technique comes through, and not only the look of the cloth. Much of
what `LiBrocade` gets right, it gets right because of them, and I am deeply
grateful.

I also draw inspiration from my friend Guo, who documents Chinese traditions
that are little known and seldom seen in the mainstream media, and who
answers my many questions with great generosity.

I want to be open about the tools as well. This project would not have been
possible without the groundbreaking advances in generative AI, which are
changing not only education but also how we see computers and work with
them.

`LiBrocade` is a grateful homage to the hospitality of Hainan's people,
built to share their craft and to help preserve it methodically. I would
like to keep developing it, in the hope that it serves the artisans as a
companion tool for designing and, at the same time, helps to popularise the
technique.

Hasan T Abbas  
December 2026

*This foreword is a personal note from Hasan T Abbas and does not speak for the other authors.*

## TL;DR

```latex
\documentclass[border=4mm]{standalone}
\usepackage{librocade}
\begin{document}
\librocade[seed=21, palette=gilt, dialect=ha, heritage composition, mirror,
  figure-sequence={sapling, peacock, hill, peacock, sapling}, figures=5,
  fringe=both, fringe-style=dense]
\end{document}
```

Compile with `lualatex`. Change `seed` for another cloth; the manual
lists every key.

## Install

Copy `librocade.sty`, `librocade.lua` and the `librocadelibrary*.code.tex`
files next to your document, or into `texmf/tex/latex/librocade/`.
Needs LaTeX 2020-10-01 or later, TikZ and `pgfopts`. LuaLaTeX weaves the
cloth; pdfLaTeX and XeLaTeX draw flat vector shapes.

## What it does

- **Weaving model:** plain-weave ground, pattern floats bound by the
  warp, selvedges, fringes and relief lit by a small path tracer.
- **Yarn physics (3.3):** bundled pattern picks (`grid-threads`), spun
  fibres (`fibres`) and a fringe that hangs as a heavy elastica
  (`fringe-style=dense`).
- **The woven look, calibrated (3.5):** rounded grains woven into a fine
  warp-faced ground, with the variation of a hand-woven cloth measured on
  photographs (`hand`, `material`); the stitches, charts, booklets and
  weaving files stay exactly the same whatever the material. Views at
  several scales: a scale bar on every panel, a drape, a window of the
  cloth at the size it is woven (`\liactualsize`) and three views under
  the same light (`\liviews`).
- **Work with the artisans (3.5):** a request for reference photographs
  (`\lireferencerequest`), a review sheet that puts the render at actual
  size beside a woven swatch with questions to tick (`\lireviewsheet`),
  reviews kept beside the recipe and turned into settings (`\lireview`,
  `\lireviewsuggest`), and accepted settings frozen as presets
  (`\lireviewaccept`, `preset=`).
- **Heritage:** figures, bands and dialects after documented Li cloths,
  with sources in the manual; symmetric composition after artisan
  guidance.
- **Interlocking motifs (next version):** `centre=interlock` fills the pane
  as many Li cloths do: the motifs repeat half a step beside each other,
  share their outlines and change colour from row to row, each drawn as
  large as its cell allows without touching the outline. The `heritage`
  library has figures for it: the Great Strength God and a person with
  hooked hands and feet, and a frog, birds, a crab and a turtle reduced to
  lozenges.
- **Libraries:** `heritage`, `kids`, `nano`, `comms`, `computing`,
  `shaders` (motifs written as formulas) and `courses`.
- **For the loom:** WIF drafts, SVG, PNG, counted charts and JSON
  (`\liexportall`), the weaver's draft (`\lidraft`) and a weavability
  screening.
- **Paper for the loom:** blank brick or squared design paper with
  counting lines (`\lipaper`), a weaving booklet with counted
  instructions and a box to tick for every pass, the chart turned so that
  each column is one pass as the artisans read it, with the threads to
  prepare, the size on the loom, the picks and what to check, and a page
  on how to read it (`\libooklet`, in colour or black and white) and a
  symmetry report for a chart or a cloth
  (`\lisymmetry`).
- **Belts:** `layout=belt` weaves a narrow band lengthwise with its
  figures stacked along it; drafts and charts can be turned
  (`draft-rotate`, `rotate`) to suit the weaver.
- **Recipes:** `\lirecipe` writes the choices behind a panel as a small
  JSON file; `\librocade[recipe=design.json]` weaves it again, so other
  programs can write designs that LaTeX weaves.
- **Designs from the mini program:** a motif drawn on the phone in
  织锦小工坊 and exported as JSON (its geometry, colour scheme and size)
  is woven with `recipe=` or declared for use by name with `\liimport`
  (see `examples/librocade-design.json`).
- **Ideas, not copies:** no design is copied from a source; motifs are
  generated from geometric ideas (`\LiGeometry`) or drawn anew, and only
  colour schemes are sampled from photographs (see the provenance
  appendix of the manual). The provenance of each motif travels with it
  into the catalogue, the booklet, the JSON file and the recipe.
- **Design check:** before weaving, every panel is measured against
  rules from the artisans' reviews (motifs large enough for the cloth,
  seeds only an accent, motifs standing apart in their cells, balance,
  floats and stitches a hand weaver can manage); the issues and their
  fixes go to the log (`design-check=warn`, the initial value), and with
  `design-check=strict` a panel that breaks a rule is drawn as a chart
  under a report and nothing is exported from it.
- **AdaCAD:** `\liexportall` also writes the draft as AdaCAD reads it
  (`<name>-adacad.wif`, or `\liwif[for=adacad]`).
- **Bilingual:** `language=english|chinese`; the manual exists in both.

The model is visually plausible, not a mechanical or ethnographic
simulator.

## Examples

The sources are in [`examples/`](examples); run `make` there to build
them (`make png` for PNGs to share; needs Poppler). Each standalone
example has three yarn settings: `yarn light` opens anywhere,
`yarn showcase` is for PNGs.

| Example | Shows |
| --- | --- |
| `librocade-heritage` | a Ha skirt panel: facing peacocks, heritage bands and edges |
| `librocade-interlock` | interlocking motifs: the Great Strength God, lozenge birds and frogs in cells that share their outlines |
| `librocade-kids` | T. rexes and a dinosaur egg in the crayon palette (or `palette=candy`) |
| `librocade-kids-belt` | a 32 cm belt of dinosaurs |
| `librocade-nano` | antennas, a sunflower and a zone plate in a cosine palette |
| `librocade-yarn` | the yarn options of 3.3 |
| `librocade-pinzi`, `-loom`, `-weaver-180` | lattices, drafts and the 180-column weaver's chart |
| `librocade-export`, `-v31-matte`, `-cover` | the export formats, yarn finishes, beamer covers |
| `librocade-belt` | belts woven lengthwise, a turned draft |
| `librocade-design` | a design from the mini program (JSON), woven three ways |
| `librocade-loom-paper`, `-loom-paper-zh` | paper for the loom in English and in Chinese: symmetry, booklets, brick paper |
| `librocade-booklet-guide`, `-booklet-guide-zh` | the leaflet on reading a weaving booklet, in English and in Chinese |
| `librocade-review`, `-review-zh` | a scale bar, the cloth at actual size and enlarged, and the review sheet for the artisans, in English and in Chinese |

## Documentation

- Manual: compile `librocade-doc.tex` (English) or `librocade-doc-zh.tex`
  (Chinese) with LuaLaTeX, three times.
- Changes: [CHANGELOG.md](CHANGELOG.md) from version 2.9; the manual's
  appendix has the history of every version.
- Checks (from the root of the repository): `texlua tests/librocade-physics.lua`,
  `texlua tests/librocade-symmetry.lua`, `texlua tests/librocade-recipe.lua`,
  `texlua tests/librocade-topology.lua`, `texlua tests/librocade-loomside.lua`,
  `lualatex tests/librocade-geometry.tex`,
  `lualatex tests/librocade-options.tex`, `lualatex tests/librocade-interlock.tex`,
  `lualatex tests/librocade-topology.tex`, `lualatex tests/librocade-designcheck.tex`,
  `python3 tests/librocade-joints.py` and
  `python3 tests/librocade-grains.py`.

## Authors

Hasan T Abbas, 符桂英 (Guiying (Sarah) Fu), 王芳 (Wang Fang),
杨美娇 (Yang Meijiao) and 唐劭岩 (Tang Shaoyan).

## Licence

Copyright (C) 2026 Hasan T Abbas.

Licensing inquiries: Hasan T Abbas, [Hasan.Abbas@glasgow.ac.uk](mailto:Hasan.Abbas@glasgow.ac.uk).

Dual-licensed (SPDX: `AGPL-3.0-or-later OR LicenseRef-Commercial`): the
GNU Affero General Public License, version 3 or later ([LICENSE](LICENSE)),
which covers personal use, teaching, research, open-source projects and
artisans who weave and sell cloths made with it; or the commercial
licence ([COMMERCIAL-LICENSE.md](COMMERCIAL-LICENSE.md)) for closed-source
and proprietary products.
