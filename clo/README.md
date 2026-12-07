# clo

Scottish tweed and tartan simulation for LuaLaTeX.

`clo` (Gaelic *clò*, cloth) describes a woven cloth as a weaver would: dyed
fibres, the blend and spinning of each yarn, the draft, the colour orders,
the sett, the loom and the finishing. From that description it computes the
over and under pattern and its floats, the colour of each fibre blend from
reflectance spectra, the geometry of every yarn, the shrinkage of the cloth
in finishing, and a thread-level picture of the finished cloth. It writes
weaving drafts (WIF 1.1) and weave patterns for the Irawan–Marschner
woven-cloth model in Mitsuba 0.6 for physically based rendering.

`clo` is a sister package of `librocade` (Hainan Li brocade) in the same
repository. The two traditions share much, but the cloths are woven
differently: Li brocade is single-face supplementary-weft work, whereas tweed
and tartan are mostly twills on treadle looms, where the pattern comes from
the colour order crossed with the weave. `clo` therefore has its own engine.

Version 0.1.0 is a first development release. The interface may change.

## The layers

Each layer is a separate Lua module with its own tests.

| Layer | Module | What it does |
|---|---|---|
| 1. Structure | `clo-draft.lua` | Threading, tie-up and treadling or lift plan; generators for plain weave, twills, herringbones, hopsack and broken twill; Scottish Register threadcounts; the longest warp and weft floats on face and back; checks against the hand loom, the Hattersley Domestic Loom, the double-width loom and the power loom. |
| 2. Colour | `clo-colour.lua` | 31-band reflectance spectra (400 to 700 nm), spectral upsampling of sRGB fibre colours (Jakob–Hanika), CIE D65 and the CIE 1931 observer; fibre-blend prediction with the Stearns–Noechel, single-constant Kubelka–Munk and Friele models; all light mixed in linear sRGB. |
| 3. Yarn | `clo-yarn.lua` | Yarn count (Nm or tex), diameter from mass and packing, twist angle, mass irregularity, slubs, hairiness and flecks, with hand-spun, woollen and worsted spinning profiles. |
| 4. Processes | `clo-process.lua` | Pick-spacing regularity by loom; finishing (washing, waulking, milling) as shrinkage in width and length, felting and uniformity; yarn quantities for a length of cloth. |
| 5. Pictures and export | `clo-render.lua`, `clo-export.lua` | Thread-level swatches and yarn pictures (PNG, cached); WIF 1.1 read and write; Irawan–Marschner `.wv` weave patterns and a Mitsuba 0.6 scene. |
| 6. Drape | | Not yet implemented (see the roadmap). |

## Requirements

LuaLaTeX from TeX Live 2023 or later (tested with LuaHBTeX 1.17.0). The
package loads `iftex`, `graphicx`, `xcolor`, `tikz` and `tabularx`. No
external programs are needed; PNG files are written with the zlib library
built into LuaTeX.

## Installation

Put the folder `clo/` where TeX finds it, for example in
`texmf/tex/latex/clo` or on `TEXINPUTS`, and compile with `lualatex`.
`clo.sty` finds the Lua modules next to itself.

## A first cloth

```latex
\documentclass{article}
\usepackage{clo}
\clofibre{peat}{srgb=2E2621}
\clofibre{fleece}{srgb=E8E1CF}
\cloyarn{dark}{fibre=peat, count=Nm 5, twist=Z 320}
\cloyarn{light}{fibre=fleece, count=Nm 5, twist=Z 320}
\clocloth{houndstooth}{weave=twill 2/2 Z, warp={4 dark, 4 light},
  weft=same, epc=9, loom=hattersley, finishing=milling}
\begin{document}
\closwatch[width=40mm]{houndstooth}  \clodraft{houndstooth}
\end{document}
```

A heather mixture is a blend of dyed fibres:

```latex
\cloyarn{lovat}{blend={moss:35, bracken:25, heather:20, peat:20},
  count=Nm 5, twist=Z 320, spinning=woollen, flecks={crotal:30, fleece:15}}
```

A tartan is given by its threadcount, with the yarn `code` keys naming the
colours:

```latex
\clocloth{sett}{weave=twill 2/2 Z, threadcount=K/2 B8 K2 G8 R/2, epc=10}
```

## Commands

| Command | Purpose |
|---|---|
| `\clofibre{name}{options}` | A dyed fibre: `srgb=RRGGBB` or `spectrum={31 values}`. |
| `\cloyarn{name}{options}` | A yarn: `fibre` or `blend`, `model`, `count`, `twist`, `ply`, `spinning`, `flecks`, `code`, and overrides of the spinning profile. |
| `\clocloth{name}{options}` | A cloth: `weave` or a full draft (`threading`, `tieup`, `treadling` or `liftplan`) or `wif`; `warp` and `weft` colour orders or `threadcount`; `epc` and `ppc` (or `epi` and `ppi`); `width`; `loom`; `finishing`; `max-float`. |
| `\closwatch[options]{cloth}` | A picture of the finished cloth, face or back. |
| `\cloyarnswatch[options]{yarn}` | A picture of a single yarn. |
| `\clodraft[options]{cloth}` | The weaving draft with colour orders (TikZ). |
| `\clofloats{cloth}` | Float lengths and the loom check. |
| `\cloyarninfo{yarn}` | Colour, count, diameter, twist, spinning and flecks of a yarn. |
| `\cloblends{yarn}` | The colour of a blend under each blend model. |
| `\clospec[options]{cloth}` | Sett before and after finishing, and the yarn needed. |
| `\clowif{cloth}{file}` | Write a WIF 1.1 draft. |
| `\cloirawan[options]{cloth}{base}` | Write `base.wv` and `base.xml` for the Mitsuba 0.6 `irawan` plugin. |

The manual, `clo-doc.pdf`, documents every option.

## Building and testing

```sh
make test       # unit tests of every layer (texlua)
make doc        # the manual, clo-doc.pdf
make examples   # the three examples in examples/
make clean      # remove build files and cached pictures
```

The examples are a houndstooth and a gun-club style check
(`clo-houndstooth.tex`), tartans from symmetrical and asymmetrical
threadcounts (`clo-tartan.tex`), and a heather-mixture herringbone made by
hand and by machine, with its specification and exports
(`clo-hebridean-tweed.tex`).

Pictures are cached in a folder named after the document
(`<jobname>-clo/`), keyed by an MD5 hash of everything that affects them, so
only changed cloths are rendered again. A 40 mm swatch takes about two
seconds.

## Physically based rendering

`\clowif` writes a WIF file that weaving software and ThunderLoom (the
Irawan–Marschner model for V-Ray and Mitsuba) can read. `\cloirawan` writes
a weave pattern for the `irawan` BSDF of Mitsuba 0.6, one yarn segment per
float, with the yarn twist angle and the blend colours, together with a
minimal scene. Mitsuba 3 has no Irawan BSDF; a port is on the roadmap.

## Honesty about the data

- Harris Tweed is defined by the Harris Tweed Act 1993: cloth handwoven by
  the islanders at their homes in the Outer Hebrides, finished there, and
  made from pure virgin wool dyed and spun there. It is certified by the Orb
  mark. A simulation is not Harris Tweed, and `clo` never labels its output
  so.
- Registered tartans belong to their owners and are published by the
  Scottish Register of Tartans. The tartans in the manual and examples are
  invented for illustration.
- Where a parameter depends on materials and practice (the packing of fibres
  in a yarn, hairiness, shrinkage in finishing, pick-spacing regularity), the
  default is marked *illustrative* in the manual and should be replaced by a
  measurement.
- The Gaelic terms in the manual are given as reported in the sources cited
  and are to be checked by a Gaelic speaker.

## Roadmap

- Calibration against woven and finished samples: photographs beside a
  colour chart under controlled light, compared by ΔE₀₀; thread spacing
  before and after finishing; yarn evenness from a tester.
- A Mitsuba 3 port of the Irawan–Marschner model.
- Estate and district checks documented with their sources.
- A shared weaving core with `librocade`.
- Drape (cloth simulation at the yarn level), optional.

## Licence

`AGPL-3.0-or-later OR LicenseRef-Commercial`, as for `librocade`. See
`../LICENSE` and `../COMMERCIAL-LICENSE.md`.
