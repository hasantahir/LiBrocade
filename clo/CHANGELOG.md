# Changelog: `clo` (LuaLaTeX package)

All notable changes to the `clo` package are documented in this file.
Licensed under `AGPL-3.0-or-later OR LicenseRef-Commercial`.

## [0.1.0] - 2026-12-07: First development release

### Added
- **Structure (`clo-draft.lua`).** Threading, tie-up and treadling or lift
  plan, with a rising shed, ends counted from the left and picks from the
  bottom. Weave generators for plain weave, `a/b` twills (Z and S),
  herringbones (broken or mirrored point), hopsack and broken twill. Colour
  orders such as `4 dark, 4 light` and `(...)x6`. Scottish Register
  threadcounts, symmetrical (with pivots) and asymmetrical. Cyclic float
  analysis on face and back. Loom checks for the hand loom, the Hattersley
  Domestic Loom (8 shafts, 6 shuttles, 40 in reed), the double-width loom
  and the power loom.
- **Colour (`clo-colour.lua`).** 31-band reflectance spectra from 400 to
  700 nm; CIE D65 and the CIE 1931 observer (analytic fit of Wyman, Sloan
  and Shirley); Jakob–Hanika spectral upsampling of sRGB fibre colours,
  fitted in CIELAB; blend prediction with the Stearns–Noechel
  (`b = 0.15`), single-constant Kubelka–Munk, Friele (`σ = 0.23`) and
  linear models; CIELAB and ΔE*ab; all mixing in linear sRGB.
- **Yarn (`clo-yarn.lua`).** Counts in Nm or tex; diameter from linear
  density, fibre density and packing; twist angle; mass and diameter
  irregularity; slubs, hairiness and flecks; hand-spun, woollen and worsted
  spinning profiles (illustrative defaults).
- **Processes (`clo-process.lua`).** Pick-spacing regularity by loom;
  finishing by washing, waulking or milling as shrinkage in width and
  length, felting and uniformity (illustrative defaults); yarn quantities
  with take-up and loom waste.
- **Pictures (`clo-render.lua`).** Thread-level swatches of the finished
  cloth, face or back: yarn heights between crossings, shaded yarn
  cylinders with fibres along the twist helix, stray fibres, flecks, slubs,
  irregular pick spacing and felting. Pictures of single yarns. PNG output
  through LuaTeX's zlib, cached by an MD5 key.
- **Export (`clo-export.lua`).** WIF 1.1 read and write. Weave patterns
  (`.wv`) and a scene for the `irawan` BSDF of Mitsuba 0.6.
- **LaTeX interface (`clo.sty`, `clo.lua`).** `\clofibre`, `\cloyarn`,
  `\clocloth`, `\closwatch`, `\cloyarnswatch`, `\clodraft`, `\clofloats`,
  `\cloyarninfo`, `\cloblends`, `\clospec`, `\clowif`, `\cloirawan`,
  `\cloversion`.
- **Tests.** 41 unit tests across the layers (`make test`).
- **Manual and examples.** `clo-doc.tex` (9 pages); houndstooth and
  gun-club style check, tartans from threadcounts, and a heather-mixture
  herringbone made by hand and by machine.

### Not yet included
- Drape.
- A Mitsuba 3 port of the Irawan–Marschner model.
- Calibration of the illustrative defaults against measured samples.
