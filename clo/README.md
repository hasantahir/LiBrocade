# clo

Scottish tweed and tartan simulation for LuaLaTeX.

`clo` (Gaelic *clò*, cloth) describes a woven cloth as a weaver would: dyed
fibres, the blend and spinning of each yarn, the draft, the colour orders,
the sett, the loom and the finishing. From that description it computes the
over and under pattern and its floats, the colour of each fibre blend from
reflectance spectra, the geometry of every yarn, the shrinkage of the cloth
in finishing, and a thread-level picture of the finished cloth. It writes
weaving drafts (WIF 1.1) and weave patterns for the Irawan–Marschner
woven-cloth model, for physically based rendering in Mitsuba 0.6 or, with
the port in `tools/`, Mitsuba 3. It simulates the drape of the cloth in the
Cusick test, reconstructs documented Scottish district checks, and compares
the simulation with measurements of real samples.

`clo` is a sister package of `librocade` (Hainan Li brocade) in the same
repository. The two traditions share much, but the cloths are woven
differently: Li brocade is single-face supplementary-weft work, whereas tweed
and tartan are mostly twills on treadle looms, where the pattern comes from
the colour order crossed with the weave. `clo` therefore has its own engine.

Version 0.2.0 is a development release. The interface may change.

## The layers

Each layer is a separate Lua module with its own tests.

| Layer | Module | What it does |
|---|---|---|
| 1. Structure | `clo-draft.lua` | Threading, tie-up and treadling or lift plan; generators for plain weave, twills, herringbones, hopsack and broken twill; Scottish Register threadcounts; the longest warp and weft floats on face and back; checks against the hand loom, the Hattersley Domestic Loom, the double-width loom and the power loom. |
| 2. Colour | `clo-colour.lua` | 31-band reflectance spectra (400 to 700 nm), spectral upsampling of sRGB fibre colours (Jakob–Hanika), CIE D65 and the CIE 1931 observer; fibre-blend prediction with the Stearns–Noechel, single-constant Kubelka–Munk and Friele models; all light mixed in linear sRGB. |
| 3. Yarn | `clo-yarn.lua` | Yarn count (Nm or tex), diameter from mass and packing, twist angle, mass irregularity, slubs, hairiness and flecks, with hand-spun, woollen and worsted spinning profiles. |
| 4. Processes | `clo-process.lua` | Pick-spacing regularity by loom; finishing (washing, waulking, milling) as shrinkage in width and length, felting and uniformity; yarn quantities for a length of cloth. |
| 5. Pictures and export | `clo-render.lua`, `clo-export.lua`, `tools/clo_irawan.py` | Thread-level swatches and yarn pictures (PNG, cached); WIF 1.1 read and write; Irawan–Marschner `.wv` weave patterns with scenes for Mitsuba 0.6 and Mitsuba 3, and a Mitsuba 3 port of the Irawan–Marschner BSDF. |
| 6. Drape | `clo-drape.lua` | The Cusick drape test: an inextensible, shear-compliant sheet with warp and weft bending rigidities from Peirce's bending length, solved by dynamic relaxation; drape coefficient, folds and a picture. Checked against Peirce's cantilever relation (within 3 %). |

Alongside the layers:

| Part | Module | What it does |
|---|---|---|
| District checks | `clo-district.lua` | Reconstructions of documented district checks (shepherd's check, Glen Urquhart, Prince of Wales, Glen Feshie, Coigach or gun club), each with its sources. |
| Calibration | `clo-calibrate.lua`, `tools/clo_measure.py` | Measured colours compared with the simulation by CIEDE2000; the Stearns–Noechel constant fitted to a measured blend; shrinkage from thread counts; pick-spacing regularity; colour and sett from a photograph with a ColorChecker chart. |
| Recipes & drape rendering | `clo-recipe.lua`, `tools/clo_palette.py`, `tools/clo_drape_render.py` | Inverse Stearns–Noechel blend solver over illustrative or measured fibre palettes, CIELAB image palette extraction, and Mitsuba 3 rendering of `clo`'s Cusick drape mesh (`clo_drape_render.py` is `GPL-3.0-only`). |
| Shared core | `../weavecore.lua` | PNG encoding and WIF reading, shared with `librocade`. |

## Requirements

LuaLaTeX from TeX Live 2023 or later (tested with LuaHBTeX 1.17.0). The
package loads `iftex`, `graphicx`, `xcolor`, `tikz` and `tabularx`. No
external programs are needed; PNG files are written with the zlib library
built into LuaTeX.

The tools are optional: `tools/clo_measure.py` and `tools/clo_palette.py`
need Python 3 with NumPy and Pillow; `tools/clo_irawan.py` and
`tools/clo_drape_render.py` need Mitsuba 3 (`pip install mitsuba`, tested
with 3.9.1) and run on its LLVM, CUDA or Metal variants.

## Installation

Put the folder `clo/` and the shared core `weavecore.lua` (at the root of
the repository) where TeX finds them, for example in `texmf/tex/latex/clo`
or on `TEXINPUTS`, and compile with `lualatex`. `clo.sty` finds its Lua
modules next to itself and `weavecore.lua` through kpathsea.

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
| `\closwatch[options]{cloth}` | A picture of the finished cloth, face or back (`edge=clean\|pinked\|fringed`). |
| `\cloyarnswatch[options]{yarn}` | A picture of a single yarn. |
| `\clodraft[options]{cloth}` | The weaving draft with colour orders (TikZ). |
| `\clofloats{cloth}` | Float lengths and the loom check. |
| `\cloyarninfo{yarn}` | Colour, count, diameter, twist, spinning and flecks of a yarn. |
| `\cloblends{yarn}` | The colour of a blend under each blend model. |
| `\clospec[options]{cloth}` | Sett before and after finishing, and the yarn needed. |
| `\clowif{cloth}{file}` | Write a WIF 1.1 draft. |
| `\cloirawan[options]{cloth}{base}` | Write `base.wv`, `base.xml` (Mitsuba 0.6) and `base-mi3.xml` (Mitsuba 3, with `tools/clo_irawan.py`). |
| `\clodrape[options]{cloth}` | The cloth in the Cusick drape test (TikZ picture). |
| `\clodrapereport[options]{cloth}` | Mass per area, bending lengths and rigidities, drape coefficient, folds. |
| `\clodrapeexport[options]{cloth}{file}` | Save the solved Cusick drape mesh (`file.lua`) for external rendering. |
| `\clodistrict{cloth}` and `\clodistricts` | Provenance of a district check, and the library. |
| `\clofibrepalette[palette=...]` | Load an illustrative fibre palette (`hebridean`, `natural`, `studio`; sRGB-upsampled spectra). |
| `\cloinvertblend[options]{yarn}{RRGGBB}` | Inverse Stearns–Noechel solver over a fibre palette with controllable `dispersion` and ΔE₀₀ `tolerance`. |
| `\clorecipe[options]{yarn}` | Carding recipe bar, percentages, target-vs-blend ΔE₀₀ (flagging misses above target), and dispersion. |
| `\clospectrumplot[options]{yarn}` | 31-band reflectance plot (400–700 nm) of component fibres, Stearns–Noechel blend, and target. |
| `\closcalestrip[options]{cloth}{yarn}` | Four-scale progression strip (carded fibre locks → macro spun yarn → thread-level weave → distance view). |
| `\clomeasured{id}{options}` | A measured colour of a yarn or a cloth (`lab=`, `srgb=` or `spectrum=`). |
| `\clocalibration` | Measured against simulated colours, CIEDE2000. |
| `\clofitblend{yarn}{id}` | The Stearns–Noechel constant fitted to a measured blend. |
| `\closhrinkage{cloth}{options}` | Shrinkage from thread counts on the loom and after finishing. |
| `\clopickspacing{cloth}{spacings}` | Mean and coefficient of variation of measured pick spacings. |

The manual, `clo-doc.pdf`, documents every option.

## Building and testing

```sh
make test        # 70 unit tests of every layer (texlua)
make test-tools  # self-tests of the Python tools (Mitsuba 3 where installed)
make doc         # the manual, clo-doc.pdf
make examples    # the five examples in examples/
make clean       # remove build files and cached pictures
```

The examples are a houndstooth and a gun-club style check
(`clo-houndstooth.tex`), tartans from symmetrical and asymmetrical
threadcounts (`clo-tartan.tex`), a heather-mixture herringbone made by
hand and by machine, with its drape, specification and exports
(`clo-hebridean-tweed.tex`), five district checks with their sources
(`clo-district-checks.tex`), and two pattern-book plates demonstrating the
open-source image-to-recipe-to-weave-to-loom pipeline
(`clo-patternbook.tex`: an autumn moorland windowpane tweed and a coastal
illustrative tartan, each with its Cusick drape simulation and WIF /
Irawan–Marschner exports).

Pictures are cached in a folder named after the document
(`<jobname>-clo/`), keyed by an MD5 hash of everything that affects them, so
only changed cloths are rendered again. A 40 mm swatch takes about two
seconds.

## Physically based rendering

`\clowif` writes a WIF file that weaving software and ThunderLoom (the
Irawan–Marschner model for V-Ray and Mitsuba) can read. `\cloirawan` writes
a weave pattern for the `irawan` BSDF of Mitsuba 0.6, one yarn segment per
float, with the yarn twist angle and the blend colours, together with
scenes for Mitsuba 0.6 and Mitsuba 3.

Mitsuba 3 has no Irawan BSDF. `tools/clo_irawan.py` is a port of the
Mitsuba 0.6 plugin to a Python BSDF for Mitsuba 3, vectorised with Dr.Jit,
reading the same weave pattern files:

```sh
python3 tools/clo_irawan.py examples/clo-hebridean-twotone-mi3.xml -o twotone.png --spp 64
python3 tools/clo_irawan.py --self-test
```

To render a cloth draped by `clo`'s own Cusick solver (`\clodrapeexport`)
with the Irawan–Marschner BSDF in Mitsuba 3, use `tools/clo_drape_render.py`
(licensed under `GPL-3.0-only`, as it imports `clo_irawan.py`):

```sh
python3 tools/clo_palette.py images/glencoe-moor.jpg --name glencoe --palette hebridean --weave windowpane
python3 tools/clo_drape_render.py examples/glencoe-tweed-drape.lua examples/glencoe-tweed.wv -o images/glencoe-drape.png --spp 96
# Optional macro fold-crest close-up with clo-render.lua fibre map and 3D linearcurve stray fibres:
python3 tools/clo_drape_render.py examples/glencoe-tweed-drape.lua examples/glencoe-tweed.wv -o images/glencoe-closeup.png --closeup --swatch-tex swatch.png --hairs 14000 --spp 128 --width 1280 --height 720
```

The self-test checks the vectorised port against a literal scalar
transcription of `irawan.cpp` (4,000 random queries, none differ), the
pseudo-random numbers against Mitsuba 0.6, reciprocity, and the specular
normalisation. The backend is chosen as in `caustics/render_mitsuba.py` on
the `mitsuba` branch.

## Honesty about the data

- Harris Tweed is defined by the Harris Tweed Act 1993: cloth handwoven by
  the islanders at their homes in the Outer Hebrides, finished there, and
  made from pure virgin wool dyed and spun there. It is certified by the Orb
  mark. A simulation is not Harris Tweed, and `clo` never labels its output
  so.
- Registered tartans belong to their owners and are published by the
  Scottish Register of Tartans. The tartans in the manual and examples are
  invented for illustration.
- The district checks are reconstructions from documented descriptions of
  their structure, with the sources cited; their thread counts and colours
  are illustrative and are not the sett of any estate, maker or register
  entry.
- The built-in fibre palettes in `clo-recipe.lua` (`hebridean`, `natural`,
  `studio`) are *illustrative*: their 31-band reflectance curves are smooth
  Jakob–Hanika upsamplings from chosen sRGB values, not spectrophotometric
  measurements of dyed wool. Predicting wool blend recipes from reflectance
  spectra is established colour science (Stearns and Noechel, 1944); what
  `clo` contributes is the open-source pipeline from image to recipe, weave
  draft, Cusick drape, and loom file.
- The Stearns–Noechel model (with default wool constant `b = 0.15`) is least
  reliable for blends of strongly contrasting colours — precisely where a
  positive `dispersion` weight pushes the inverse solver. No predicted
  high-contrast recipe has yet been verified physically; checking it requires
  dyeing four contrasting fleeces, carding and spinning a predicted blend,
  measuring constituents and blend spectrophotometrically, and refitting `b`
  with `\clofitblend`.
- The two source images in `images/` (`glencoe-moor.jpg`, `hainan-coast.jpg`)
  used by `examples/clo-patternbook.tex` are synthetic illustrative images
  generated for the example, not third-party photographs.
- The calibration example in the manual uses invented numbers to show the
  commands; no real sample has been measured yet.
- Where a parameter depends on materials and practice (the packing of fibres
  in a yarn, hairiness, shrinkage in finishing, pick-spacing regularity,
  bending length), the default is marked *illustrative* in the manual and
  should be replaced by a measurement.
- The Gaelic terms in the manual are given as reported in the sources cited
  and are to be checked by a Gaelic speaker.

## Roadmap

- Measurements of woven and finished samples (colour, thread counts before
  and after finishing, pick spacings, yarn evenness, bending lengths), to
  replace the illustrative defaults with the calibration commands — including
  a physical four-fleece high-contrast blend test of the Stearns–Noechel
  model.
- More district checks, checked against E. S. Harrison, *Our Scottish
  District Checks* (1968), and the Scottish Register of Tartans, with the
  permission of their owners.
- Drape at the level of the yarns.

## Licence

`AGPL-3.0-or-later OR LicenseRef-Commercial`, as for `librocade`. See
`../LICENSE` and `../COMMERCIAL-LICENSE.md`.

The exceptions are `tools/clo_irawan.py` and `tools/clo_drape_render.py`.
`tools/clo_irawan.py` is derived from the `irawan` plugin of Mitsuba 0.6
(Wenzel Jakob and others, based on code by Piti Irawan), which is licensed
under the GNU General Public License version 3, and `tools/clo_drape_render.py`
imports it. Both files are therefore licensed under `GPL-3.0-only` and are
not available under the commercial licence. They are separate programs; `clo`
only writes their input files.
