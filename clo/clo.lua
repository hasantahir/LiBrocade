-- clo.lua: main module of clo, Scottish tweed and tartan simulation for
-- LuaLaTeX (Gaelic clo, cloth).
--
-- Copyright (C) 2026 the clo authors.
-- Licensed under AGPL-3.0-or-later OR LicenseRef-Commercial.
--
-- Layers, each testable on its own:
--   1 structure  (clo-draft)   drafts, interlacement, floats, looms
--   2 colour     (clo-colour)  dyed fibres, fibre blends, linear light
--   3 yarn       (clo-yarn)    count, diameter, twist, irregularity, hair
--   4 processes  (clo-process) hand and machine weaving and finishing
--   5 rendering  (clo-render)  thread-level cloth images; (clo-export)
--                              WIF and the Irawan-Marschner model

local C = require("clo-colour")
local D = require("clo-draft")
local Y = require("clo-yarn")
local P = require("clo-process")
local R = require("clo-render")
local X = require("clo-export")

local clo = { version = "0.1.0", date = "2026/12/07" }
clo.colour, clo.draft, clo.yarn, clo.process, clo.render, clo.export = C, D, Y, P, R, X
clo.fibres, clo.yarns, clo.cloths = {}, {}, {}
clo.raw = { fibre = {}, yarn = {}, cloth = {} }

local floor, max, min = math.floor, math.max, math.min

local function err(msg) error("clo: " .. msg, 0) end

---------------------------------------------------------------------------
-- key = value lists (as typed in the document)
---------------------------------------------------------------------------
local function trim(s) return (s:gsub("^%s+", ""):gsub("%s+$", "")) end
local function unbrace(s)
  s = trim(s)
  while s:sub(1, 1) == "{" and s:sub(-1) == "}" do
    -- only strip if the braces match each other
    local depth, ok = 0, true
    for i = 1, #s do
      local c = s:sub(i, i)
      if c == "{" then depth = depth + 1 elseif c == "}" then depth = depth - 1 end
      if depth == 0 and i < #s then ok = false break end
    end
    if not ok then break end
    s = trim(s:sub(2, -2))
  end
  return s
end

function clo.parse_kv(s)
  s = tostring(s or ""):gsub("##", "#")
  if tex and tex.jobname then s = s:gsub("\\jobname%s*", tex.jobname) end
  local out, order = {}, {}
  local depth, cur = 0, {}
  local items = {}
  for i = 1, #s do
    local c = s:sub(i, i)
    if c == "{" then depth = depth + 1 elseif c == "}" then depth = depth - 1 end
    if c == "," and depth == 0 then
      items[#items + 1] = table.concat(cur); cur = {}
    else
      cur[#cur + 1] = c
    end
  end
  items[#items + 1] = table.concat(cur)
  for _, it in ipairs(items) do
    it = trim(it)
    if it ~= "" then
      local k, v = it:match("^([^=]-)%s*=%s*(.*)$")
      if k then
        k = trim(k):lower()
        out[k] = unbrace(v)
      else
        k = trim(it):lower()
        out[k] = "true"
      end
      order[#order + 1] = k
    end
  end
  return out, order
end

local function num(v, what)
  if v == nil then return nil end
  local n = tonumber((tostring(v):gsub("%s", "")))
  if not n then err("'" .. tostring(v) .. "' is not a number (" .. what .. ")") end
  return n
end

-- lengths: "40mm", "4cm", "4 cm", "1.5in", or a bare number in mm
local function mm(v, what)
  if v == nil then return nil end
  local n, u = tostring(v):match("^%s*([%d%.]+)%s*(%a*)%s*$")
  n = tonumber(n)
  if not n then err("'" .. tostring(v) .. "' is not a length (" .. what .. ")") end
  u = u:lower()
  if u == "" or u == "mm" then return n end
  if u == "cm" then return 10 * n end
  if u == "in" then return 25.4 * n end
  err("unknown unit '" .. u .. "' in " .. what .. " (use mm, cm or in)")
end

---------------------------------------------------------------------------
-- TeX helpers
---------------------------------------------------------------------------
local function warn(msg)
  texio.write_nl("term and log", "Package clo Warning: " .. msg)
  texio.write_nl("term and log", "")
end
clo.warn = warn

local function protect(f, ...)
  local ok, e = pcall(f, ...)
  if not ok then
    tex.error(tostring(e):gsub("^clo: ", "clo: "), { "See the clo manual for the options of this command." })
  end
end

local function texesc(s)
  return (tostring(s):gsub("([%%#&_%$])", "\\%1"))
end

local function outdir()
  local d = (tex and tex.jobname or "clo") .. "-clo"
  if lfs and not lfs.isdir(d) then lfs.mkdir(d) end
  return d
end

---------------------------------------------------------------------------
-- definitions
---------------------------------------------------------------------------
function clo.define_fibre(name, kv)
  local o = clo.parse_kv(kv)
  clo.fibres[name] = Y.make_fibre(name, o)
  clo.raw.fibre[name] = kv
  local f = clo.fibres[name]
  if f.fit_error and f.fit_error > 0.5 then
    warn(string.format("fibre '%s': the spectral fit misses the sRGB colour by Delta E %.2f", name, f.fit_error))
  end
end

function clo.define_yarn(name, kv)
  local o = clo.parse_kv(kv)
  clo.yarns[name] = Y.make_yarn(name, o, clo.fibres)
  clo.raw.yarn[name] = kv
end

local function yarn_codes()
  local codes = {}
  for n, y in pairs(clo.yarns) do
    if y.code then codes[y.code] = n end
  end
  return codes
end

function clo.define_cloth(name, kv)
  local o = clo.parse_kv(kv)
  local c = { name = name, label = o.label or name }
  local wifdata
  if o.wif then
    wifdata = X.read_wif(o.wif)
    local opts = { threading = wifdata.threading }
    if wifdata.liftplan then opts.liftplan = wifdata.liftplan
    else opts.tieup, opts.treadling = wifdata.tieup, wifdata.treadling end
    c.draft = D.make_draft(opts)
    c.draft.name = wifdata.title or o.wif
    -- one woollen yarn per colour of the WIF
    for i, hex in pairs(wifdata.colours) do
      local fn = name .. "-wif" .. i
      clo.fibres[fn] = Y.make_fibre(fn, { srgb = hex })
      clo.yarns[fn] = Y.make_yarn(fn, { fibre = fn, count = o["wif-count"] or "Nm 5",
                                        spinning = o["wif-spinning"] or "woollen" }, clo.fibres)
    end
  else
    c.draft = D.make_draft(o)
  end
  -- colour orders
  local codes = yarn_codes()
  if o.threadcount then
    c.warp, c.symmetric = D.parse_threadcount(o.threadcount, codes)
  elseif o.warp then
    c.warp = D.parse_order(o.warp)
  elseif wifdata then
    c.warp = {}
    for e, ci in ipairs(wifdata.warp_colours) do c.warp[e] = name .. "-wif" .. ci end
  else
    err("cloth '" .. name .. "' needs warp= (a colour order) or threadcount=")
  end
  local wf = o.weft
  if o["weft-threadcount"] then
    c.weft = D.parse_threadcount(o["weft-threadcount"], codes)
  elseif wf == nil and wifdata then
    c.weft = {}
    for p, ci in ipairs(wifdata.weft_colours) do c.weft[p] = name .. "-wif" .. ci end
  elseif wf == nil or wf == "same" or wf == "as warp" then
    c.weft = c.warp
  else
    c.weft = D.parse_order(wf)
  end
  for _, list in ipairs({ c.warp, c.weft }) do
    for _, yn in ipairs(list) do
      if not clo.yarns[yn] then err("cloth '" .. name .. "': unknown yarn '" .. yn .. "'") end
    end
  end
  c.yarns = clo.yarns
  -- sett
  c.epc = num(o.epc, "epc") or (o.epi and num(o.epi, "epi") / 2.54) or (wifdata and wifdata.epc) or 7
  c.ppc = num(o.ppc, "ppc") or (o.ppi and num(o.ppi, "ppi") / 2.54) or (wifdata and wifdata.ppc) or c.epc
  if c.epc <= 0 or c.ppc <= 0 then err("cloth '" .. name .. "': the sett must be positive") end
  c.width_cm = num(o.width, "width in the reed, cm") or 75
  c.ends = floor(c.width_cm * c.epc + 0.5)
  c.loomname = o.loom or "handloom"
  c.finishing = P.make_finishing(o)
  c.max_float = num(o["max-float"], "max-float") or 7
  local issues, L = D.check_loom(c.loomname, c.draft, c.weft, c.ends, c.width_cm)
  c.loom, c.loom_issues = L, issues
  for _, i in ipairs(issues) do warn("cloth '" .. name .. "': " .. i) end
  c.floats = D.floats(c.draft)
  local fl = c.floats
  local longest = max(fl.warp_face.len, fl.warp_back.len, fl.weft_face.len, fl.weft_back.len)
  if longest > c.max_float then
    warn(string.format("cloth '%s': a float spans %s threads (limit max-float=%d)", name,
      longest == math.huge and "all" or tostring(longest), c.max_float))
  end
  clo.cloths[name] = c
  clo.raw.cloth[name] = kv
end

local function get(kind, name)
  local t = (kind == "cloth") and clo.cloths or (kind == "yarn") and clo.yarns or clo.fibres
  local v = t[name]
  if not v then err("no " .. kind .. " called '" .. tostring(name) .. "' has been defined") end
  return v
end

-- everything a picture depends on, for the cache key
local function signature(cloth, extra)
  local parts = { clo.version, clo.raw.cloth[cloth.name] or "", extra or "" }
  local seen = {}
  local function addyarn(yn)
    if seen[yn] then return end
    seen[yn] = true
    parts[#parts + 1] = yn .. ":" .. (clo.raw.yarn[yn] or "wif")
    local y = clo.yarns[yn]
    for _, comp in ipairs(y.components) do parts[#parts + 1] = comp.fibre .. ":" .. (clo.raw.fibre[comp.fibre] or "") end
    for _, f in ipairs(y.flecks) do parts[#parts + 1] = f.fibre .. ":" .. (clo.raw.fibre[f.fibre] or "") end
  end
  for _, yn in ipairs(cloth.warp) do addyarn(yn) end
  for _, yn in ipairs(cloth.weft) do addyarn(yn) end
  return md5.sumhexa(table.concat(parts, "|"))
end

---------------------------------------------------------------------------
-- pictures
---------------------------------------------------------------------------
function clo.swatch(name, kv)
  local c = get("cloth", name)
  local o = clo.parse_kv(kv)
  local w = mm(o.width, "width") or 40
  local h = mm(o.height, "height") or w
  local opts = { width_mm = w, height_mm = h, ppmm = num(o.resolution, "resolution, pixels per mm") or 14,
                 view = o.view or "face", seed = num(o.seed, "seed") or 1,
                 relief = num(o.relief, "relief"), light_az = num(o.azimuth, "azimuth"),
                 light_el = num(o.elevation, "elevation") }
  local key = signature(c, string.format("%s|%s|%s|%s|%s|%s|%s|%s", w, h, opts.ppmm, opts.view, opts.seed,
    tostring(opts.relief), tostring(opts.light_az), tostring(opts.light_el)))
  local file = outdir() .. "/" .. name:gsub("[^%w%-]", "_") .. "-" .. key:sub(1, 12) .. ".png"
  if not lfs.isfile(file) then
    local t0 = os.clock()
    R.render(c, opts, file)
    texio.write_nl("log", string.format("clo: rendered %s (%.1f s)", file, os.clock() - t0))
  end
  local disp = o.display or (string.format("%.4fmm", w))
  tex.sprint(string.format("\\includegraphics[width=%s]{%s}", disp, file))
end

function clo.yarnswatch(name, kv)
  local y = get("yarn", name)
  local o = clo.parse_kv(kv)
  local L = mm(o.length, "length") or 20
  local ppmm = num(o.resolution, "resolution") or 40
  local key = md5.sumhexa(table.concat({ clo.version, name, clo.raw.yarn[name] or "", L, ppmm, o.seed or "1",
    (function() local t = {} for _, comp in ipairs(y.components) do t[#t + 1] = clo.raw.fibre[comp.fibre] or "" end
      return table.concat(t, ";") end)() }, "|"))
  local file = outdir() .. "/yarn-" .. name:gsub("[^%w%-]", "_") .. "-" .. key:sub(1, 12) .. ".png"
  if not lfs.isfile(file) then
    R.render_yarn(y, { length_mm = L, ppmm = ppmm, seed = num(o.seed, "seed") or 1 }, file)
  end
  local disp = o.display or (string.format("%.4fmm", L))
  tex.sprint(string.format("\\includegraphics[width=%s]{%s}", disp, file))
end

-- weave draft: drawdown with threading, tie-up and treadling (or lift plan)
-- and the colour orders.  Pick 1 is at the bottom, as in the swatches.
function clo.draftdiagram(name, kv)
  local c = get("cloth", name)
  local o = clo.parse_kv(kv)
  local d = c.draft
  local E = num(o.ends, "ends") or min(D.lcm(#d.threading, #c.warp), 32)
  local Pk = num(o.picks, "picks") or min(D.lcm(#d.lifts, #c.weft), 32)
  local cell = mm(o.cell, "cell") or 2.2
  local mode = o.mode or "colour"
  local S = d.shafts
  local T = d.liftplan and S or d.treadles
  local gap = 1
  local out = {}
  local function add(s) out[#out + 1] = s end
  local function rgb(yn)
    local hex = clo.yarns[yn].hex
    return string.format("{rgb,255:red,%d;green,%d;blue,%d}", tonumber(hex:sub(1, 2), 16),
      tonumber(hex:sub(3, 4), 16), tonumber(hex:sub(5, 6), 16))
  end
  add(string.format("\\begin{tikzpicture}[x=%.3fmm,y=%.3fmm,line width=0.15pt]", cell, cell))
  -- drawdown
  for e = 1, E do
    for p = 1, Pk do
      local upv = D.up(d, e, p)
      local fill
      if mode == "structure" then
        fill = upv and "black" or nil
      else
        fill = upv and rgb(c.warp[(e - 1) % #c.warp + 1]) or rgb(c.weft[(p - 1) % #c.weft + 1])
      end
      if fill then add(string.format("\\fill[fill=%s] (%d,%d) rectangle ++(1,1);", fill, e - 1, p - 1)) end
    end
  end
  add(string.format("\\draw[black!35] (0,0) grid (%d,%d);", E, Pk))
  -- threading below: shaft 1 on the lowest row
  local ty = -gap - S
  for e = 1, E do
    local s = d.threading[(e - 1) % #d.threading + 1]
    add(string.format("\\fill (%d,%d) rectangle ++(1,1);", e - 1, ty + s - 1))
  end
  add(string.format("\\draw[black!35] (0,%d) grid (%d,%d);", ty, E, ty + S))
  -- warp colour strip
  for e = 1, E do
    add(string.format("\\fill[fill=%s] (%d,%d) rectangle ++(1,1);", rgb(c.warp[(e - 1) % #c.warp + 1]), e - 1, ty - gap - 1))
  end
  add(string.format("\\draw[black!35] (0,%d) grid (%d,%d);", ty - gap - 1, E, ty - gap))
  -- tie-up (or nothing for a lift plan) and treadling / lift plan
  local tx = E + gap
  if not d.liftplan then
    for t = 1, T do
      for _, s in ipairs(d.tieup[t] or {}) do
        add(string.format("\\fill (%d,%d) rectangle ++(1,1);", tx + t - 1, ty + s - 1))
      end
    end
    add(string.format("\\draw[black!35] (%d,%d) grid (%d,%d);", tx, ty, tx + T, ty + S))
    for p = 1, Pk do
      for _, t in ipairs(d.treadling[(p - 1) % #d.treadling + 1]) do
        add(string.format("\\fill (%d,%d) rectangle ++(1,1);", tx + t - 1, p - 1))
      end
    end
  else
    for p = 1, Pk do
      for _, s in ipairs(d.lifts[(p - 1) % #d.lifts + 1]) do
        add(string.format("\\fill (%d,%d) rectangle ++(1,1);", tx + s - 1, p - 1))
      end
    end
  end
  add(string.format("\\draw[black!35] (%d,0) grid (%d,%d);", tx, tx + T, Pk))
  -- weft colour strip
  local wx = tx + T + gap
  for p = 1, Pk do
    add(string.format("\\fill[fill=%s] (%d,%d) rectangle ++(1,1);", rgb(c.weft[(p - 1) % #c.weft + 1]), wx, p - 1))
  end
  add(string.format("\\draw[black!35] (%d,0) grid (%d,%d);", wx, wx + 1, Pk))
  -- labels
  local fs = "\\fontsize{5}{6}\\selectfont"
  add(string.format("\\node[anchor=east,inner sep=1pt,font=%s] at (0,%g) {shafts};", fs, ty + S / 2))
  add(string.format("\\node[anchor=east,inner sep=1pt,font=%s] at (0,%g) {warp};", fs, ty - gap - 0.5))
  add(string.format("\\node[anchor=north,inner sep=1pt,font=%s] at (%g,%d) {%s};", fs, tx + T / 2, ty,
    d.liftplan and "" or "tie-up"))
  add(string.format("\\node[anchor=south,inner sep=1pt,font=%s] at (%g,%d) {%s};", fs, tx + T / 2, Pk,
    d.liftplan and "lift plan" or "treadling"))
  add(string.format("\\node[anchor=east,rotate=90,inner sep=1pt,font=%s] at (%g,-0.2) {weft};", fs, wx + 0.5))
  add(string.format("\\node[anchor=north east,inner sep=1pt,font=%s] at (0,0) {1};", fs))
  add(string.format("\\node[anchor=east,inner sep=1pt,font=%s] at (0,%g) {%d};", fs, Pk - 0.5, Pk))
  add("\\end{tikzpicture}")
  tex.sprint(table.concat(out, " "))
end

---------------------------------------------------------------------------
-- reports
---------------------------------------------------------------------------
local function flen(v) return (v == math.huge) and "never interlaces" or tostring(v) end

function clo.floatreport(name)
  local c = get("cloth", name)
  local f = c.floats
  local rows = {
    { "Weave", texesc(c.draft.name or "custom") },
    { "Weave repeat", string.format("%d ends $\\times$ %d picks", f.repeat_ends, f.repeat_picks) },
    { "Longest warp float, face", flen(f.warp_face.len) .. " picks" },
    { "Longest warp float, back", flen(f.warp_back.len) .. " picks" },
    { "Longest weft float, face", flen(f.weft_face.len) .. " ends" },
    { "Longest weft float, back", flen(f.weft_back.len) .. " ends" },
    { "Shafts, treadles", string.format("%d, %s", c.draft.shafts, c.draft.liftplan and "lift plan" or tostring(c.draft.treadles)) },
    { "Loom", texesc(c.loom.label) },
  }
  local out = { "\\begin{tabularx}{\\linewidth}{@{}l@{\\quad}>{\\raggedright\\arraybackslash}X@{}}" }
  for _, r in ipairs(rows) do out[#out + 1] = r[1] .. " & " .. r[2] .. "\\\\" end
  if #c.loom_issues == 0 then
    out[#out + 1] = "Loom check & the draft fits this loom\\\\"
  else
    for i, s in ipairs(c.loom_issues) do
      out[#out + 1] = (i == 1 and "Loom check" or "") .. " & " .. texesc(s) .. "\\\\"
    end
  end
  out[#out + 1] = "\\end{tabularx}"
  tex.sprint(table.concat(out, " "))
end

local function swatchbox(hex)
  return string.format("\\textcolor[HTML]{%s}{\\rule{1.1em}{0.9em}}", hex)
end

function clo.yarninfo(name)
  local y = get("yarn", name)
  local comps = {}
  for _, cp in ipairs(y.components) do
    comps[#comps + 1] = string.format("%s %s %.0f\\,\\%%", swatchbox(C.linear_to_hex(cp.lin[1], cp.lin[2], cp.lin[3])),
      texesc(cp.fibre), 100 * cp.fraction)
  end
  local model = ({ sn = "Stearns--Noechel", km = "Kubelka--Munk", linear = "linear", friele = "Friele" })[y.model] or y.model
  local rows = {
    { "Colour", swatchbox(y.hex) .. " \\texttt{" .. y.hex .. "} (" .. model .. ")" },
    { "Fibres", table.concat(comps, ", ") },
    { "Count", string.format("%.0f tex (Nm %.2f)", y.tex, 1000 / y.tex) },
    { "Diameter", string.format("%.2f mm (packing %.2f)", y.d, y.packing) },
    { "Twist", string.format("%s %.0f turns/m, surface angle %.1f$^\\circ$", y.direction, y.tpm, y.psi) },
    { "Spinning", texesc(y.spinning_label) },
    { "Irregularity", string.format("CV$_m$ %.0f\\,\\%%, slubs %.1f/m", 100 * y.mass_cv, y.slubs_per_m) },
    { "Hairiness", string.format("%.2f, stray fibres up to %.1f mm", y.hairiness, y.hair_length) },
  }
  if #y.flecks > 0 then
    local t = {}
    for _, f in ipairs(y.flecks) do t[#t + 1] = string.format("%s %s %.0f/m", swatchbox(C.linear_to_hex(f.lin[1], f.lin[2], f.lin[3])), texesc(f.fibre), f.per_m) end
    rows[#rows + 1] = { "Flecks", table.concat(t, ", ") }
  end
  local out = { "\\begin{tabularx}{\\linewidth}{@{}l@{\\quad}>{\\raggedright\\arraybackslash}X@{}}" }
  for _, r in ipairs(rows) do out[#out + 1] = r[1] .. " & " .. r[2] .. "\\\\" end
  out[#out + 1] = "\\end{tabularx}"
  tex.sprint(table.concat(out, " "))
end

-- the same fibre blend under each blend model
function clo.blendtable(name)
  local y = get("yarn", name)
  local parts = {}
  for _, cp in ipairs(y.components) do parts[#parts + 1] = { clo.fibres[cp.fibre].R, cp.fraction } end
  local ref
  local out = { "\\begin{tabular}{@{}l@{\\quad}l@{\\quad}r@{}}", "Blend model & Colour & $\\Delta E^*_{ab}$\\\\" }
  local res = {}
  for _, m in ipairs({ "sn", "km", "friele", "linear" }) do
    local Rm = C.blend(parts, m)
    res[m] = { C.spectrum_to_linear(Rm) }
  end
  ref = res.sn
  local names = { sn = "Stearns--Noechel, $b=0.15$", km = "Kubelka--Munk",
                  friele = "Friele, $\\sigma=0.23$", linear = "Linear average" }
  for _, m in ipairs({ "sn", "km", "friele", "linear" }) do
    local c = res[m]
    local hex = C.linear_to_hex(c[1], c[2], c[3])
    local de = (m == "sn") and "ref." or string.format("%.1f", C.delta_e76(c, ref))
    out[#out + 1] = string.format("%s & %s \\texttt{%s} & %s\\\\", names[m], swatchbox(hex), hex, de)
  end
  out[#out + 1] = "\\end{tabular}"
  tex.sprint(table.concat(out, " "))
end

function clo.specsheet(name, kv)
  local c = get("cloth", name)
  local o = clo.parse_kv(kv)
  local q = P.quantities({ ends = c.ends, ppc = c.ppc, width_cm = c.width_cm, warp = c.warp, weft = c.weft,
                           yarns = c.yarns, finishing = c.finishing },
    { length_m = num(o.length, "length in m") or 1, take_up_warp = num(o["take-up-warp"], "take-up-warp"),
      take_up_weft = num(o["take-up-weft"], "take-up-weft"), loom_waste_m = num(o["loom-waste"], "loom-waste") })
  local fin = c.finishing
  local rows = {
    { "Weave", texesc(c.draft.name or "custom") },
    { "Loom", texesc(c.loom.label) },
    { "Ends", string.format("%d at %.1f/cm (%.1f/in), %.1f cm in the reed", c.ends, c.epc, c.epc * 2.54, c.width_cm) },
    { "Picks", string.format("%.1f/cm (%.1f/in) as woven", c.ppc, c.ppc * 2.54) },
    { "Finishing", texesc(fin.label) .. string.format(": width $-$%.0f\\,\\%%, length $-$%.0f\\,\\%%, felt %.2f",
        100 * fin.shrink_width, 100 * fin.shrink_length, fin.felt) },
    { "Finished", string.format("%.1f cm wide, %.1f ends/cm, %.1f picks/cm", q.finished_width_cm,
        c.epc / (1 - fin.shrink_width), c.ppc / (1 - fin.shrink_length)) },
    { "For", string.format("%.2f m finished: %.2f m off the loom, warp %.2f m", num(o.length, "length") or 1,
        q.woven_len, q.warp_len) },
  }
  local out = { "\\begin{tabular}{@{}l@{\\quad}l@{}}" }
  for _, r in ipairs(rows) do out[#out + 1] = r[1] .. " & " .. r[2] .. "\\\\" end
  out[#out + 1] = "\\end{tabular}\\par\\smallskip"
  out[#out + 1] = "\\begin{tabular}{@{}l@{\\,}lrr@{}}"
  out[#out + 1] = "\\multicolumn{2}{@{}l}{Yarn} & Metres & Grams\\\\"
  local names = {}
  for yn in pairs(q.grams) do names[#names + 1] = yn end
  table.sort(names)
  for _, yn in ipairs(names) do
    out[#out + 1] = string.format("%s & %s & %.0f & %.0f\\\\", swatchbox(clo.yarns[yn].hex), texesc(yn),
      q.metres[yn], q.grams[yn])
  end
  out[#out + 1] = string.format("\\multicolumn{2}{@{}l}{Total} & & %.0f\\\\", q.total_g)
  out[#out + 1] = "\\end{tabular}"
  tex.sprint(table.concat(out, " "))
end

---------------------------------------------------------------------------
-- exports
---------------------------------------------------------------------------
function clo.wif(name, file)
  local c = get("cloth", name)
  local nw, nf = X.write_wif(file, c, { version = clo.version })
  texio.write_nl("log", string.format("clo: wrote %s (%d ends, %d picks)", file, nw, nf))
end

function clo.irawan(name, base, kv)
  local c = get("cloth", name)
  local o = clo.parse_kv(kv)
  local info = X.write_irawan(base .. ".wv", c, { umax = num(o.umax, "umax"), alpha = num(o.alpha, "alpha"),
    beta = num(o.beta, "beta"), hWidth = num(o.hwidth, "hwidth"), ks = num(o.ks, "ks") })
  X.write_mitsuba06_scene(base .. ".xml", base:match("[^/]+$") .. ".wv", c, { size_cm = num(o.size, "size, cm") or 5 })
  texio.write_nl("log", string.format("clo: wrote %s.wv (%d x %d tile, %d segments) and %s.xml",
    base, info.tile_w, info.tile_h, info.segments, base))
end

-- protected entry points for the LaTeX commands
clo.tex = {}
for _, n in ipairs({ "define_fibre", "define_yarn", "define_cloth", "swatch", "yarnswatch", "draftdiagram",
                     "floatreport", "yarninfo", "blendtable", "specsheet", "wif", "irawan" }) do
  clo.tex[n] = function(...) protect(clo[n], ...) end
end

return clo
