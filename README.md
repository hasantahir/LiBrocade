# librocade

`librocade` draws Li brocade in LaTeX. Li brocade (黎锦) is the patterned
cloth of the Li people of Hainan, an island in the south of China. Its
people, frogs, deer and birds are built by counting threads, so every design
sits on a grid. The package works in the same way: it places a motif on the
grid stitch by stitch and draws the cloth thread by thread. No knowledge of
weaving is needed to use it.

The current version is 4.0.0 (1 January 2027); the
manuals in English and Chinese are on the
[releases page](https://github.com/hasantahir/LiBrocade/releases). 中文说明：[README-zh.md](README-zh.md).

![Three cloths drawn by librocade: facing peacocks beside a hill, four figures from optics and antennas, and two dinosaurs with an egg](doc/images/readme-cloths.jpg)

![One panel shown three ways with `\liviews`: whole with a scale bar, a close-up four times enlarged, and hanging in folds](doc/images/readme-views.jpg)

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

## Quick start

```latex
\documentclass[border=4mm]{standalone}
\usepackage{librocade}
\begin{document}
\librocade[seed=21, palette=gilt, symmetry=both, fringe=both,
  figure-sequence={peacock, hill, peacock}, figures=3]
\end{document}
```

Compile the document with `lualatex`. Another `seed` gives another cloth, and
the same seed always gives the same one. Leave out `figure-sequence` and the
seed chooses the motifs as well.

These commands cover everyday use:

| Command | Draws |
| --- | --- |
| `\librocade[...]` | a whole cloth |
| `\lifigure[...]{frog}` | one motif |
| `\liband[...]{wave}` | a patterned strip |
| `\lipalette{jade}` | a colour scheme |
| `\lisetup{...}` | nothing; it sets options for what follows |

## Installation

Put `librocade.sty`, `librocade.lua` and the `librocadelibrary*.code.tex`
files next to your document, or in `texmf/tex/latex/librocade/`. The package
needs LaTeX from October 2020 or later, TikZ and `pgfopts`.

LuaLaTeX draws the threads. With pdfLaTeX or XeLaTeX the same document
compiles, but the motifs are smooth shapes and nothing can be exported.

## What is new in version 4

- **Motifs are drawn for bricks.** Li weavers chart their designs on paper
  whose cells are staggered like bricks (品字格). This is now the initial
  lattice, and every motif and band is drawn for it, brick by brick.
- **Sizes stay in balance.** A motif is about two and a half times as tall as
  a side band, whatever the `grid` and the `density`. With
  `proportions=free` you set the heights yourself.
- **Only documented Li motifs appear unless you ask for others.** Our own
  motifs are used when they are named.
- **Cloths can be as long as you like.** `length` repeats the rows of motifs.
  If you give the width of your loom with `loom-width`, a wider cloth is
  reported with the number of strips to weave it in.
- **Motifs can interlock.** With `centre=interlock` they share their outlines
  and fill the pane, as on many Li cloths.
- **The manuals are rewritten**, and explain what the traditional motifs mean,
  with sources.

Cloths therefore look different from those of 3.6. To keep an older document
as it was, use `\usepackage[compatibility=3.6]{librocade}`.

## Motifs

The initial motifs are twelve documented Li types, among them the frog, the
human figure, the deer and the banyan. The `heritage` library adds nine more,
after cloths woven in recent years. They are our own drawings. No weaver's
chart or cloth is copied, and the appendix of the manual records what each
motif is based on.

Other libraries use the same technique for other subjects: `comms`,
`computing` and `nano` for engineering, `kids` for children, `shaders` for
patterns written as formulas, and `courses` for lecture slides. You can add a
motif with a few lines of TikZ (`\DeclareLiFigure`) or from a chart
(`\DeclareLiChartFigure`).

## From the page to the loom

- **Design check.** Every panel is measured against rules that come from the
  artisans' reviews, for example that motifs must be large enough and must
  not touch. Faults go to the log with a way to correct them. With
  `design-check=strict` a panel with a fault is drawn as a flat chart and
  cannot be exported.
- **Charts and booklets.** `\lidraft` draws the weaver's chart. `\libooklet`
  makes a booklet with counted instructions for every pass, the threads to
  prepare and a box to tick, in colour or in black and white. `\lipaper`
  prints blank brick or squared paper.
- **Files.** `\liexportall` writes the design as WIF for weaving software,
  with a second WIF for AdaCAD, and as SVG, PNG, text, CSV and JSON.
- **Recipes and phone designs.** `\lirecipe` saves the choices behind a cloth,
  and `\librocade[recipe=...]` weaves it again. `\liimport` reads a motif drawn
  in our WeChat mini program 织锦小工坊.
- **Review with weavers.** `\liactualsize` prints part of a cloth at its real
  size, and `\lireviewsheet` puts it beside a woven swatch with questions to
  tick.

The loom in the package is a model for pictures. Its estimates of floats and
pattern rods help in reviewing a design, and a weaver should still judge
whether the cloth can be woven.

## Examples

The sources are in [`examples/`](examples). Run `make` there to build them, or
`make png` for PNG files (this needs Poppler).

| Example | Shows |
| --- | --- |
| `librocade-heritage` | a Ha skirt panel with facing peacocks |
| `librocade-interlock` | interlocking motifs |
| `librocade-kids`, `-kids-belt` | dinosaurs on a panel and on a 32 cm belt |
| `librocade-nano` | antennas, a sunflower and a zone plate |
| `librocade-cover` | slide covers with beamer |
| `librocade-belt` | belts woven lengthwise, with a turned draft |
| `librocade-pinzi`, `-loom`, `-weaver-180` | lattices, drafts and a chart 180 columns wide |
| `librocade-yarn`, `-v31-matte` | the drawing of the yarn |
| `librocade-export` | all the export formats |
| `librocade-design` | a design from the mini program, woven three ways |
| `librocade-loom-paper`, `-loom-paper-zh` | symmetry reports, booklets and brick paper |
| `librocade-booklet-guide`, `-booklet-guide-zh` | a leaflet on reading a weaving booklet |
| `librocade-review`, `-review-zh` | the cloth at actual size, and the review sheet |

Names ending in `-zh` are the Chinese versions.

## Documentation

- The manual is `librocade-doc.tex` in English and `librocade-doc-zh.tex` in
  Chinese. Compile it three times with LuaLaTeX.
- [CHANGELOG.md](CHANGELOG.md) lists the changes of every version since 2.9.
- The checks of the package are in [`tests/`](tests). Run them from the root
  of the repository; the head of each file gives its command.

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
