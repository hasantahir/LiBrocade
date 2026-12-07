-- clo unit tests.  Run from the clo folder with:  texlua tests/run-tests.lua
-- Each layer is tested on its own, as set out in the manual.

package.path = "./?.lua;../?.lua;" .. package.path   -- clo and the shared weavecore.lua
local C = require("clo-colour")
local D = require("clo-draft")
local Y = require("clo-yarn")
local P = require("clo-process")
local R = require("clo-render")
local X = require("clo-export")
local K = require("clo-calibrate")
local DC = require("clo-district")
local DR = require("clo-drape")
local RC = require("clo-recipe")

local pass, fail = 0, 0
local function check(name, cond, detail)
  if cond then pass = pass + 1; print("ok    " .. name)
  else fail = fail + 1; print("FAIL  " .. name .. (detail and ("  (" .. detail .. ")") or "")) end
end
local function near(a, b, tol) return math.abs(a - b) <= tol end

---------------------------------------------------------------- colour
do
  local x, y = C.white_xy()
  check("D65 white point from the observer and the D65 table (CIE 0.3127, 0.3290)",
    near(x, 0.3127, 0.001) and near(y, 0.3290, 0.001), string.format("%.4f %.4f", x, y))
  local worst = 0
  for _, h in ipairs({ "FF0000", "00FF00", "0000FF", "7B5E7B", "2B2520", "E6DDC8", "24523A", "C84831", "808080" }) do
    local r, g, b = C.hex_to_srgb(h)
    local lin = { C.to_linear(r), C.to_linear(g), C.to_linear(b) }
    local Rs = C.upsample(lin[1], lin[2], lin[3])
    local back = { C.spectrum_to_linear(Rs) }
    worst = math.max(worst, C.delta_e76(lin, back))
    local okrange = true
    for i = 1, #Rs do if Rs[i] < 0 or Rs[i] > 1 then okrange = false end end
    check("spectrum of " .. h .. " is a valid reflectance (0 to 1)", okrange)
  end
  check("sRGB -> spectrum -> sRGB round trip, worst Delta E < 0.5", worst < 0.5, string.format("%.3f", worst))
  local function spec(h)
    local r, g, b = C.hex_to_srgb(h)
    return (C.upsample(C.to_linear(r), C.to_linear(g), C.to_linear(b)))
  end
  local K, W = spec("1A1A1A"), spec("F2EFE6")
  local L = { C.spectrum_to_linear(C.blend({ { K, 1 }, { W, 1 } }, "linear")) }
  local KM = { C.spectrum_to_linear(C.blend({ { K, 1 }, { W, 1 } }, "km")) }
  local SN = { C.spectrum_to_linear(C.blend({ { K, 1 }, { W, 1 } }, "sn")) }
  check("black/white blend: Kubelka-Munk darker than Stearns-Noechel darker than linear",
    KM[2] < SN[2] and SN[2] < L[2], string.format("%.3f %.3f %.3f", KM[2], SN[2], L[2]))
  local same = { C.spectrum_to_linear(C.blend({ { W, 2 }, { W, 1 } }, "sn")) }
  local w1 = { C.spectrum_to_linear(W) }
  check("a blend of one fibre is that fibre", C.delta_e76(same, w1) < 1e-6)
  local sn = C.stearns_noechel(0.15)
  check("Stearns-Noechel transform inverts", near(sn.inv(sn.f(0.37)), 0.37, 1e-9))
  check("Kubelka-Munk transform inverts", near(C.models.km.inv(C.models.km.f(0.37)), 0.37, 1e-9))
end

---------------------------------------------------------------- structure
do
  local tw = D.make_draft({ weave = "twill 2/2 Z" })
  check("2/2 Z twill rises to the right (pick 2 raises the ends of pick 1 moved one end right)",
    D.up(tw, 1, 1) and D.up(tw, 2, 1) and D.up(tw, 2, 2) and D.up(tw, 3, 2) and not D.up(tw, 1, 2))
  local ts = D.make_draft({ weave = "twill 2/2 S" })
  check("2/2 S twill rises to the left (ends 3-4 on pick 2, ends 2-3 on pick 3)", D.up(ts, 3, 2) and D.up(ts, 4, 2) and D.up(ts, 2, 3) and D.up(ts, 3, 3) and not D.up(ts, 4, 3))
  local f = D.floats(tw)
  check("2/2 twill floats are 2 on both faces", f.warp_face.len == 2 and f.weft_face.len == 2
    and f.warp_back.len == 2 and f.weft_back.len == 2)
  local f31 = D.floats(D.make_draft({ weave = "twill 3/1 Z" }))
  check("3/1 twill: warp floats 3 on the face, weft floats 3 on the back",
    f31.warp_face.len == 3 and f31.weft_face.len == 1 and f31.weft_back.len == 3)
  check("plain weave floats are 1", D.floats(D.make_draft({ weave = "plain" })).warp_face.len == 1)
  local hb = D.make_draft({ weave = "herringbone 2/2 8 broken" })
  check("broken herringbone keeps floats of 2", D.floats(hb).warp_face.len == 2 and D.floats(hb).weft_face.len == 2)
  check("broken herringbone threading 1-4 1-4 2 1 4 3 2 1 4 3",
    table.concat(hb.threading, " ") == "1 2 3 4 1 2 3 4 2 1 4 3 2 1 4 3")
  local seq, sym = D.parse_threadcount("K/4 R8 Y/2")
  check("symmetrical threadcount K/4 R8 Y/2 has 22 threads", #seq == 22 and sym)
  check("symmetrical threadcount reverses without repeating the pivots",
    table.concat(seq) == "KKKKRRRRRRRRYYRRRRRRRR")
  local seq2, sym2 = D.parse_threadcount("K4 R8 Y2")
  check("asymmetrical threadcount K4 R8 Y2 has 14 threads", #seq2 == 14 and not sym2)
  check("colour order with groups", table.concat(D.parse_order("(2 a 1 b)x2 3 c"), "") == "aabaabccc")
  -- houndstooth: 4 and 4 in 2/2 twill gives equal dark and light areas
  local order = D.parse_order("4 K 4 W")
  local dark = 0
  for e = 1, 8 do for p = 1, 8 do
    local vis = D.up(tw, e, p) and order[e] or order[p]
    if vis == "K" then dark = dark + 1 end
  end end
  check("houndstooth tile is half dark, half light", dark == 32, tostring(dark))
  local issues = D.check_loom("hattersley", D.make_draft({ threading = "1-10", tieup = "1:1", treadling = "1" }),
    { "a", "b", "c", "d", "e", "f", "g" }, 600, 110)
  check("Hattersley check flags 10 shafts, 7 shuttles and 110 cm", #issues == 3)
  local lp = D.make_draft({ threading = "1 2 3 4", liftplan = "1+2 2+3 3+4 4+1" })
  check("a lift plan gives the same cloth as the tie-up and treadling", (function()
    for e = 1, 8 do for p = 1, 8 do if D.up(lp, e, p) ~= D.up(tw, e, p) then return false end end end
    return true end)())
end

---------------------------------------------------------------- yarn
do
  check("diameter of 200 tex wool at packing 0.5 is 0.62 mm", near(Y.diameter_mm(200, 0.5), 0.624, 0.002))
  check("Nm 5 is 200 tex", near(Y.parse_count("Nm 5"), 200, 1e-9) and near(Y.parse_count("5 Nm"), 200, 1e-9))
  check("twist angle tan(psi) = pi d T", near(math.tan(Y.twist_angle_deg(0.624, 300) * math.pi / 180),
    math.pi * 0.000624 * 300, 1e-9))
  local fib = { a = Y.make_fibre("a", { srgb = "203040" }), b = Y.make_fibre("b", { srgb = "E0D0B0" }) }
  local y = Y.make_yarn("m", { blend = "a:1, b:3", count = "250 tex", twist = "S 280" }, fib)
  check("yarn twist direction and count are read", y.direction == "S" and y.tpm == 280 and y.tex == 250)
  local avg = { 0, 0, 0 }
  for _, c in ipairs(y.components) do for k = 1, 3 do avg[k] = avg[k] + c.fraction * c.render[k] end end
  check("rendered fibre colours average to the blend-model colour",
    near(avg[1], y.lin[1], 1e-9) and near(avg[2], y.lin[2], 1e-9) and near(avg[3], y.lin[3], 1e-9))
end

---------------------------------------------------------------- processes
do
  local fin = P.make_finishing({ finishing = "waulking", ["shrink-width"] = "0.1" })
  check("explicit shrinkage overrides the process default", fin.shrink_width == 0.1 and fin.felt > 0)
  local fib = { a = Y.make_fibre("a", { srgb = "555555" }) }
  local yarns = { a = Y.make_yarn("a", { fibre = "a", count = "200 tex" }, fib) }
  local q = P.quantities({ ends = 100, ppc = 10, width_cm = 10, warp = { "a" }, weft = { "a" }, yarns = yarns,
    finishing = P.make_finishing({}) }, { length_m = 1, take_up_warp = 0, take_up_weft = 0, loom_waste_m = 0 })
  -- warp 100 x 1 m, weft 1000 picks x 0.1 m = 200 m at 0.2 g/m = 40 g
  check("yarn quantities: 200 m of 200 tex yarn weigh 40 g", near(q.total_g, 40, 1e-6), tostring(q.total_g))
end

---------------------------------------------------------------- shared weaving core
do
  local core = require("weavecore")
  check("core: CRC-32 of the standard check string", core.crc32("123456789") == 0xCBF43926,
    string.format("%08X", core.crc32("123456789")))
  local S = core.wif_parse("[WIF]\r\nVersion=1.1\r\n; a comment\r\n[weaving]\r\nRising Shed = false\r\n"
    .. "[THREADING]\r\n1=1\r\n2=2,3\r\n[COLOR PALETTE]\r\nRange=0,999\r\n[COLOR TABLE]\r\n1=999,0,499.5\r\n")
  local th = core.wif_numbered(S, "THREADING")
  local c = core.wif_colours(S)[1]
  check("core: WIF sections, keys, CRLF, comments and lists", S.WIF.VERSION == "1.1"
    and not core.wif_rising(S) and #core.wif_list(th[2]) == 2)
  check("core: WIF colours scaled by the palette range", near(c[1], 1, 1e-9) and near(c[3], 0.5, 1e-9))
  check("core: an end is up if any of its shafts is lifted", core.up({ 2, 3 }, { [3] = true })
    and not core.up(1, { [2] = true }))
end

---------------------------------------------------------------- district checks
do
  local map = { dark = "D", light = "L", over = "O", second = "S" }
  local g = DC.colour_order("glen-urquhart", map)
  local s = table.concat(g)
  check("glen check: 4 and 4 three times, then 2 and 2 six times (48 threads)",
    #g == 48 and s == ("DDDDLLLL"):rep(3) .. ("DDLL"):rep(6), s)
  local pw = table.concat((DC.colour_order("prince-of-wales", map)))
  local n = select(2, pw:gsub("O", ""))
  check("Prince of Wales check: the glen check with a two-thread overcheck", n == 2 and #pw == 48)
  local co = table.concat((DC.colour_order("coigach", map, { block = 4 })))
  check("Coigach: light, dark, light, second dark", co == "LLLLDDDDLLLLSSSS", co)
  local ok = pcall(DC.colour_order, "glen-feshie", { dark = "D", light = "L" })
  check("a missing colour role is an error", not ok)
  local all_sourced = true
  for _, k in ipairs(DC.order) do
    for _, src in ipairs(DC.checks[k].sources) do all_sourced = all_sourced and DC.sources[src] ~= nil end
  end
  check("every district check cites known sources", all_sourced)
end

---------------------------------------------------------------- calibration
do
  -- CIEDE2000 test pairs of Sharma, Wu and Dalal (2005)
  local sharma = {
    { { 50, 2.6772, -79.7751 }, { 50, 0, -82.7485 }, 2.0425 },
    { { 50, 3.1571, -77.2803 }, { 50, 0, -82.7485 }, 2.8615 },
    { { 50, 0, 0 }, { 50, -1, 2 }, 2.3669 },
    { { 50, 2.5, 0 }, { 73, 25, -18 }, 27.1492 },
    { { 60.2574, -34.0099, 36.2677 }, { 60.4626, -34.1751, 39.4387 }, 1.2644 },
  }
  local ok = true
  for _, t in ipairs(sharma) do ok = ok and near(C.ciede2000(t[1], t[2]), t[3], 1e-4) end
  check("CIEDE2000 matches the published test pairs", ok)
  local L, a, b = C.lab(0.21, 0.13, 0.07)
  local r, g, bl = C.lab_to_linear(L, a, b)
  check("CIELAB to linear sRGB inverts the forward transform", near(r, 0.21, 1e-6) and near(g, 0.13, 1e-6) and near(bl, 0.07, 1e-6))
  -- a Stearns-Noechel constant is recovered from the colour it predicts
  local fa, fb = C.upsample(0.02, 0.05, 0.20), C.upsample(0.60, 0.45, 0.10)
  local parts = { { fa, 0.4 }, { fb, 0.6 } }
  local Rt = C.blend(parts, C.stearns_noechel(0.32))
  local lab = { C.lab(C.spectrum_to_linear(Rt)) }
  local bfit, res = K.fit_sn_b(parts, lab)
  check("fitting recovers the Stearns-Noechel constant from a colour", near(bfit, 0.32, 0.01) and res < 0.05,
    string.format("b = %.4f, residual %.3f", bfit, res))
  local bspec = K.fit_sn_b(parts, lab, Rt)
  check("fitting recovers the Stearns-Noechel constant from a spectrum", near(bspec, 0.32, 0.002),
    string.format("b = %.4f", bspec))
  -- shrinkage from thread counts, and the colour of a cloth seen from afar
  local sw, sl = K.shrinkage(8.5, 8.5, 9.66, 9.04)
  check("shrinkage from the sett before and after finishing", near(sw, 0.12, 0.001) and near(sl, 0.06, 0.001),
    string.format("%.4f %.4f", sw, sl))
  local fib = { k = Y.make_fibre("k", { srgb = "202020" }), w = Y.make_fibre("w", { srgb = "E0E0E0" }) }
  local yarns = { K = Y.make_yarn("K", { fibre = "k" }, fib), W = Y.make_yarn("W", { fibre = "w" }, fib) }
  local ht = { draft = D.make_draft({ weave = "twill 2/2 Z" }), warp = D.parse_order("4 K 4 W"),
               weft = D.parse_order("4 K 4 W"), yarns = yarns }
  local col = K.cloth_colour(ht, "face")
  local mid = 0.5 * (yarns.K.lin[1] + yarns.W.lin[1])
  check("houndstooth seen from afar is the mean of its yarns in linear light", near(col[1], mid, 1e-9))
  local mean, cv = K.mean_cv({ 1.0, 1.1, 0.9, 1.0 })
  check("mean and coefficient of variation of pick spacings", near(mean, 1.0, 1e-12) and near(cv, 0.0816, 1e-3))
end

---------------------------------------------------------------- drape
do
  -- Peirce (1930): a strip of overhang l and bending length c bends so that
  -- the chord to its tip falls at the angle theta with
  -- l / c = (8 tan(theta) / cos(theta / 2))^(1/3)
  local ok, worst = true, 0
  for _, ov in ipairs({ 1.0, 2.0 }) do
    local ang = DR.cantilever(0.025, 300, { overhang = ov, segments = 40 })
    local th = math.rad(ang)
    local lc = (8 * math.tan(th) / math.cos(th / 2)) ^ (1 / 3)
    worst = math.max(worst, math.abs(lc / ov - 1))
  end
  check("drape model reproduces Peirce's cantilever relation within 3 %", worst < 0.03,
    string.format("largest deviation %.1f %%", 100 * worst))
  local fib = { a = Y.make_fibre("a", { srgb = "555555" }) }
  local yarns = { A = Y.make_yarn("A", { fibre = "a", count = "100 tex" }, fib) }
  local cl = { warp = { "A" }, weft = { "A" }, yarns = yarns, epc = 10, ppc = 10,
               finishing = P.make_finishing({}) }
  check("mass per unit area from the sett and the yarns (200 g/m2)",
    near(DR.mass_per_area(cl, 0), 200, 1e-9), DR.mass_per_area(cl, 0))
  check("flexural rigidity B = w g c^3", near(DR.rigidity(0.02, 400), 0.4 * 9.81 * 8e-6, 1e-12))
  local soft = DR.cusick({ c_warp = 0.015, c_weft = 0.015, w = 400, h = 0.3 / 16 })
  local stiff = DR.cusick({ c_warp = 0.035, c_weft = 0.035, w = 400, h = 0.3 / 16 })
  check("a stiffer cloth has a larger drape coefficient", soft.drape_coefficient < stiff.drape_coefficient
    and soft.drape_coefficient > 0 and stiff.drape_coefficient < 1,
    string.format("%.2f < %.2f", soft.drape_coefficient, stiff.drape_coefficient))
end

---------------------------------------------------------------- export and rendering
do
  local fib = { k = Y.make_fibre("k", { srgb = "222222" }), w = Y.make_fibre("w", { srgb = "EEEEEE" }) }
  local yarns = { K = Y.make_yarn("K", { fibre = "k" }, fib), W = Y.make_yarn("W", { fibre = "w" }, fib) }
  local cloth = { name = "t", draft = D.make_draft({ weave = "herringbone 2/2 8 broken" }), warp = D.parse_order("4 K 4 W"),
    weft = D.parse_order("2 K 2 W"), yarns = yarns, epc = 8, ppc = 7, finishing = P.make_finishing({}) }
  local tmp = os.tmpname()
  X.write_wif(tmp, cloth, { version = "test" })
  local o = X.read_wif(tmp)
  local d2 = D.make_draft(o)
  local same = true
  for e = 1, 32 do for p = 1, 32 do if D.up(cloth.draft, e, p) ~= D.up(d2, e, p) then same = false end end end
  check("WIF write and read give the same interlacement", same)
  check("WIF keeps the sett", near(o.epc, 8, 1e-3) and near(o.ppc, 7, 1e-3))
  check("WIF keeps the colour order", o.warp_colours[1] ~= o.warp_colours[5] and o.weft_colours[1] ~= o.weft_colours[3])
  local info = X.write_irawan(tmp, cloth, {})
  -- floats in the tile: every cell belongs to one segment
  check("Irawan tile covers the weave and colour repeats", info.tile_w == 16 and info.tile_h == 4)
  os.remove(tmp)
  local png = tmp .. ".png"
  R.render(cloth, { width_mm = 6, height_mm = 4, ppmm = 10, seed = 2 }, png)
  local f = io.open(png, "rb"); local s = f:read("a"); f:close(); os.remove(png)
  local w = (s:byte(17) << 24) | (s:byte(18) << 16) | (s:byte(19) << 8) | s:byte(20)
  local h = (s:byte(21) << 24) | (s:byte(22) << 16) | (s:byte(23) << 8) | s:byte(24)
  check("renderer writes a PNG of the requested size", s:sub(1, 8) == "\137PNG\r\n\26\n" and w == 60 and h == 40,
    w .. "x" .. h)
  -- pinked & fringed mill swatch edges
  local png_p = tmp .. "-pinked.png"
  local inf_p = R.render(cloth, { width_mm = 6, height_mm = 4, ppmm = 8, edge = "pinked", seed = 2 }, png_p)
  os.remove(png_p)
  check("pinked edge pads canvas around cloth", inf_p.width_px > 48 and inf_p.height_px > 32)
  local png_f = tmp .. "-fringed.png"
  local inf_f = R.render(cloth, { width_mm = 6, height_mm = 4, ppmm = 8, edge = "fringed", seed = 2 }, png_f)
  os.remove(png_f)
  check("fringed edge pads canvas around cloth", inf_f.width_px > inf_p.width_px and inf_f.height_px > inf_p.height_px)
  local png_s = tmp .. "-strip.png"
  local inf_s = R.render_scale_strip(cloth, yarns.K, { width_px = 160, height_px = 40, seed = 2 }, png_s)
  os.remove(png_s)
  check("four-scale strip renders PNG of expected height", inf_s.width_px >= 140 and inf_s.height_px == 40)
end

---------------------------------------------------------------- inverse blend recipes
do
  local p = RC.get_palette("hebridean")
  check("hebridean illustrative palette loads 16 fleeces with 31-band spectra",
    #p.items == 16 and #p.items[1].R == 31 and p.illustrative == true)
  local res = RC.invert_blend("384754", "hebridean", { dispersion = 0.75, tolerance = 1.5 })
  local sum_pct = 0
  for _, r in ipairs(res.recipe) do sum_pct = sum_pct + r.pct end
  check("inverse Stearns-Noechel recipes sum to 100%", sum_pct == 100, tostring(sum_pct))
  check("inverse Stearns-Noechel matches moorland slate within Delta E00 < 2.0",
    res.delta_e00 < 2.0 and res.illustrative == true, string.format("dE00=%.2f", res.delta_e00))
  check("positive dispersion yields multi-fibre blend with dispersion > 20 dE",
    res.dispersion_de > 20 and #res.recipe >= 3, string.format("disp=%.1f n=%d", res.dispersion_de, #res.recipe))
  local st = RC.invert_blend("315056", "studio", { dispersion = 0.72, tolerance = 1.5 })
  check("studio illustrative palette matches target within tolerance <= 1.5",
    st.delta_e00 < 1.5 and st.within_tolerance == true, string.format("dE00=%.2f", st.delta_e00))
  local wv = RC.compose_weave("tartan", { warp = "w", weft = "f", accent1 = "a", accent2 = "b" })
  check("compose_weave generates symmetrical tartan threadcount", wv.threadcount ~= nil and wv.threadcount:find("/") ~= nil)
end

print(string.format("\n%d passed, %d failed", pass, fail))
os.exit(fail == 0 and 0 or 1)
