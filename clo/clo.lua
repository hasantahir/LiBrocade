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
local K = require("clo-calibrate")
local DC = require("clo-district")
local DR = require("clo-drape")
local RC = require("clo-recipe")

local clo = { version = "0.2.0", date = "2026/12/08" }
clo.colour, clo.draft, clo.yarn, clo.process, clo.render, clo.export, clo.recipe_solver = C, D, Y, P, R, X, RC
clo.fibres, clo.yarns, clo.cloths = {}, {}, {}
clo.recipes = {}         -- inverse Stearns-Noechel recipes keyed by yarn name
clo.measurements = {}   -- in the order given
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
    if o.district and not o.weave and not o.threading then o.weave = "twill 2/2 Z" end
    c.draft = D.make_draft(o)
  end
  -- colour orders
  local codes = yarn_codes()
  if o.district then
    local map = {}
    for _, r in ipairs({ "dark", "light", "over", "second" }) do map[r] = o[r] end
    local opts = {}
    for _, k in ipairs({ "block", "blocks", "large", "small" }) do
      opts[k] = num(o[k], k) and floor(num(o[k], k))
      if opts[k] and opts[k] < 1 then err(k .. " must be at least 1") end
    end
    local order, chk = DC.colour_order(o.district, map, opts)
    c.warp, c.district = order, { key = o.district, check = chk }
    if o.weft == nil then o.weft = "same" end
  elseif o.threadcount then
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
  local edge = (o.edge or "clean"):lower()
  if edge ~= "clean" and edge ~= "pinked" and edge ~= "fringed" then
    err("edge must be clean, pinked or fringed")
  end
  local paper
  if o.paper then
    local pr, pg, pb = C.hex_to_srgb(o.paper)
    paper = { C.to_linear(pr), C.to_linear(pg), C.to_linear(pb) }
  end
  local opts = { width_mm = w, height_mm = h, ppmm = num(o.resolution, "resolution, pixels per mm") or 14,
                 view = o.view or "face", seed = num(o.seed, "seed") or 1,
                 relief = num(o.relief, "relief"), light_az = num(o.azimuth, "azimuth"),
                 light_el = num(o.elevation, "elevation"), edge = edge, paper = paper }
  local key = signature(c, string.format("%s|%s|%s|%s|%s|%s|%s|%s|%s|%s", w, h, opts.ppmm, opts.view, opts.seed,
    tostring(opts.relief), tostring(opts.light_az), tostring(opts.light_el), edge, tostring(o.paper)))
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
  local so = { size_cm = num(o.size, "size, cm") or 5, view = o.view or "oblique" }
  if so.view ~= "oblique" and so.view ~= "top" then err("view must be oblique or top") end
  local wv = base:match("[^/]+$") .. ".wv"
  X.write_mitsuba06_scene(base .. ".xml", wv, c, so)
  X.write_mitsuba3_scene(base .. "-mi3.xml", wv, c, so)
  texio.write_nl("log", string.format("clo: wrote %s.wv (%d x %d tile, %d segments), %s.xml (Mitsuba 0.6) "
    .. "and %s-mi3.xml (Mitsuba 3)", base, info.tile_w, info.tile_h, info.segments, base, base))
end

---------------------------------------------------------------------------
-- calibration against measured samples
---------------------------------------------------------------------------
local function lab_str(lab) return string.format("%.1f, %.1f, %.1f", lab[1], lab[2], lab[3]) end

function clo.measured(id, kv)
  local o = clo.parse_kv(kv)
  local m = { id = id, note = o.note }
  if o.yarn then get("yarn", o.yarn); m.kind, m.target = "yarn", o.yarn
  elseif o.cloth then get("cloth", o.cloth); m.kind, m.target = "cloth", o.cloth
  else err("a measurement needs yarn=<name> or cloth=<name>") end
  m.view = o.view or "face"
  if m.view ~= "face" and m.view ~= "back" then err("view must be face or back") end
  m.lin, m.lab, m.R = K.measured_colour(o)
  if not clo.measurements[id] then clo.measurements[#clo.measurements + 1] = id end
  clo.measurements[id] = m
end

local function simulated(m)
  if m.kind == "yarn" then return clo.yarns[m.target].lin end
  return K.cloth_colour(clo.cloths[m.target], m.view)
end

function clo.calibration()
  if #clo.measurements == 0 then err("no measurements have been given (\\clomeasured)") end
  local out = { "\\begin{tabular}{@{}llllr@{\\quad}l@{}}",
    "Sample & Simulated & Measured & Measured $L^*a^*b^*$ & $\\Delta E_{00}$ & \\\\" }
  local sum, worst = 0, 0
  for _, id in ipairs(clo.measurements) do
    local m = clo.measurements[id]
    local sim = simulated(m)
    local de = C.delta_e00(sim, m.lin)
    sum, worst = sum + de, math.max(worst, de)
    local label = texesc(id) .. " (" .. texesc(m.target) .. (m.kind == "cloth" and (", " .. m.view) or "") .. ")"
    out[#out + 1] = string.format("%s & %s & %s & %s & %.2f & %s\\\\", label,
      swatchbox(C.linear_to_hex(sim[1], sim[2], sim[3])),
      swatchbox(C.linear_to_hex(math.max(0, m.lin[1]), math.max(0, m.lin[2]), math.max(0, m.lin[3]))),
      lab_str(m.lab), de, K.verdict(de))
  end
  out[#out + 1] = string.format("\\multicolumn{4}{@{}l}{Mean and largest of %d} & %.2f & largest %.2f\\\\",
    #clo.measurements, sum / #clo.measurements, worst)
  out[#out + 1] = "\\end{tabular}"
  tex.sprint(table.concat(out, " "))
end

function clo.fitblend(yname, id)
  local y = get("yarn", yname)
  local m = clo.measurements[id]
  if not m then err("no measurement called '" .. tostring(id) .. "'") end
  if #y.components < 2 then err("yarn '" .. yname .. "' is not a blend of fibres") end
  local parts = {}
  for _, cp in ipairs(y.components) do parts[#parts + 1] = { clo.fibres[cp.fibre].R, cp.fraction } end
  local b, res = K.fit_sn_b(parts, m.lab, m.R)
  local before = K.sn_delta(parts, y.sn_b, m.lab)
  local after = K.sn_delta(parts, b, m.lab)
  clo.fits = clo.fits or {}
  clo.fits[yname] = b
  tex.sprint(string.format("Stearns--Noechel constant fitted to %s for yarn %s: $b=%.3f$ "
    .. "($\\Delta E_{00}$ %.2f with $b=%.2f$; %.2f with the fitted value%s). "
    .. "To use it: \\texttt{sn-b=%.3f}.", texesc(id), texesc(yname), b, before, y.sn_b, after,
    m.R and string.format("; fitted to the spectrum, RMS %.4f", res) or "", b))
end

function clo.shrinkage(name, kv)
  local c = get("cloth", name)
  local o = clo.parse_kv(kv)
  local el = num(o["epc-loom"], "epc-loom") or c.epc
  local pl = num(o["ppc-loom"], "ppc-loom") or c.ppc
  local ef, pf = num(o["epc-finished"], "epc-finished"), num(o["ppc-finished"], "ppc-finished")
  local sw, sl = K.shrinkage(el, pl, ef, pf)
  local fin = c.finishing
  local out = { "\\begin{tabular}{@{}lrrrr@{}}",
    "& On the loom & Finished & Shrinkage & Model\\\\",
    string.format("Ends per cm & %.2f & %.2f & %.1f\\,\\%% & %.1f\\,\\%%\\\\", el, ef, 100 * sw, 100 * fin.shrink_width),
    string.format("Picks per cm & %.2f & %.2f & %.1f\\,\\%% & %.1f\\,\\%%\\\\", pl, pf, 100 * sl, 100 * fin.shrink_length),
    "\\end{tabular}\\par\\smallskip",
    string.format("To use the measurement: \\texttt{finishing=%s, shrink-width=%.3f, shrink-length=%.3f}.",
      texesc(fin.process or "none"), sw, sl) }
  tex.sprint(table.concat(out, " "))
end

function clo.pickspacing(name, values)
  local c = get("cloth", name)
  local v = K.parse_list(values)
  local mean, cv = K.mean_cv(v)
  local model = c.loom and c.loom.pick_cv or 0
  tex.sprint(string.format("%d pick spacings: mean %.3f\\,mm (%.2f picks per cm), coefficient of "
    .. "variation %.1f\\,\\%%; the model for %s uses %.1f\\,\\%%.", #v, mean, 10 / mean, 100 * cv,
    texesc(c.loom.label or "this loom"), 100 * model))
end

---------------------------------------------------------------------------
-- district checks: provenance
---------------------------------------------------------------------------
local function cite_list(keys)
  local t = {}
  for _, k in ipairs(keys) do t[#t + 1] = texesc(DC.sources[k]) end
  return table.concat(t, "; ")
end

function clo.district(name)
  local c = get("cloth", name)
  if not c.district then err("cloth '" .. name .. "' is not a district check (district=...)") end
  local chk = c.district.check
  tex.sprint(string.format("\\textbf{%s.} Documented: %s Reconstructed by clo: %s "
    .. "The thread counts and colours are illustrative; they are not the sett of an estate, "
    .. "a maker or the Scottish Register of Tartans. Sources: %s.",
    texesc(chk.label), texesc(chk.documented), texesc(chk.reconstruction), cite_list(chk.sources)))
end

function clo.districts()
  local out = { "\\begin{tabularx}{\\linewidth}{@{}>{\\raggedright\\arraybackslash}p{0.2\\linewidth}"
    .. "@{\\quad}>{\\raggedright\\arraybackslash}X@{\\quad}>{\\raggedright\\arraybackslash}p{0.13\\linewidth}@{}}",
    "\\texttt{district=} & Documented structure & Colour roles\\\\" }
  for _, k in ipairs(DC.order) do
    local chk = DC.checks[k]
    out[#out + 1] = string.format("\\texttt{%s} & %s & %s\\\\[2pt]", k, texesc(chk.documented),
      table.concat(chk.roles, ", "))
  end
  out[#out + 1] = "\\end{tabularx}"
  tex.sprint(table.concat(out, " "))
end

---------------------------------------------------------------------------
-- drape (layer 6): the Cusick drape test
---------------------------------------------------------------------------
local function drape_params(c, o)
  local fin = c.finishing
  local cdef = (DR.default_bending_cm[fin.process] or 2.5) * 10
  local cb = mm(o["bending-length"], "bending-length")
  local cw = mm(o["bending-length-warp"], "bending-length-warp") or cb
  local cf = mm(o["bending-length-weft"], "bending-length-weft") or cb
  local p = { measured_c = (cw ~= nil) or (cf ~= nil), cw = cw or cdef, cf = cf or cdef,
              measured_w = o.mass ~= nil, w = num(o.mass, "mass, g/m2") or DR.mass_per_area(c),
              spec = mm(o.specimen, "specimen") or 300, sup = mm(o.support, "support") or 180,
              res = floor(num(o.resolution, "resolution") or 24), shear = num(o.shear, "shear") or 50,
              seed = num(o.seed, "seed") or 1 }
  if p.cw <= 0 or p.cf <= 0 then err("bending lengths must be positive") end
  if p.res < 8 or p.res > 80 then err("resolution must lie between 8 and 80 cells across") end
  return p
end

local function drape_result(c, p)
  local key = md5.sumhexa(table.concat({ clo.version, string.format("%.6g|%.6g|%.6g|%.6g|%.6g|%d|%.6g|%.6g",
    p.cw, p.cf, p.w, p.spec, p.sup, p.res, p.shear, p.seed) }, "|"))
  clo.drapes = clo.drapes or {}
  if clo.drapes[key] then return clo.drapes[key] end
  local file = outdir() .. "/drape-" .. key:sub(1, 12) .. ".lua"
  local r = lfs.isfile(file) and DR.load(file)
  if not r then
    local t0 = os.clock()
    r = DR.cusick({ c_warp = p.cw / 1000, c_weft = p.cf / 1000, w = p.w, specimen = p.spec / 1000,
                    support = p.sup / 1000, h = p.spec / 1000 / p.res, shear = p.shear, seed = p.seed })
    DR.save(file, r)
    texio.write_nl("log", string.format("clo: drape of %s simulated (%d nodes, %d iterations, %.1f s)",
      c.name, r.sheet.n, r.iterations, os.clock() - t0))
  end
  clo.drapes[key] = r
  return r
end

local function rgb255(lin)
  local function e(v) return floor(C.to_srgb(math.min(1, math.max(0, v))) * 255 + 0.5) end
  return string.format("{rgb,255:red,%d;green,%d;blue,%d}", e(lin[1]), e(lin[2]), e(lin[3]))
end

function clo.drape(name, kv)
  local c = get("cloth", name)
  local o = clo.parse_kv(kv)
  local p = drape_params(c, o)
  local r = drape_result(c, p)
  local sh, R = r.sheet, r.R
  local view = o.view or "oblique"
  if view ~= "oblique" and view ~= "top" then err("view must be oblique or top") end
  local el = math.rad(view == "top" and 90 or (num(o.elevation, "elevation") or 22))
  local az = math.rad(num(o.azimuth, "azimuth") or -25)
  local size = mm(o.size, "size") or 60
  local unit = size / (2.25 * R * 1000)        -- mm per mm of cloth
  local ca, sa, ce, se = math.cos(az), math.sin(az), math.cos(el), math.sin(el)
  local function proj(i)
    local x, y, z = sh.x[i], sh.y[i], sh.z[i]
    local xr, yr = x * ca - y * sa, x * sa + y * ca
    return xr * 1000, (yr * se + z * ce) * 1000, -yr * ce + z * se
  end
  local face, back = K.cloth_colour(c, "face"), K.cloth_colour(c, "back")
  local L = { -0.35, -0.45, 0.82 }
  -- toward the viewer, in the world frame (the rotated frame looks along +y)
  local cam = { -sa * ce, -ca * ce, se }
  local cells = {}
  local at, N = sh.at, r.N
  local function poly(ids)
    local nx, ny, nz
    if #ids == 4 then
      local a, b, cc, d = ids[1], ids[2], ids[3], ids[4]
      local ux, uy, uz = sh.x[cc] - sh.x[a], sh.y[cc] - sh.y[a], sh.z[cc] - sh.z[a]
      local vx, vy, vz = sh.x[d] - sh.x[b], sh.y[d] - sh.y[b], sh.z[d] - sh.z[b]
      nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
    else
      local a, b, cc = ids[1], ids[2], ids[3]
      local ux, uy, uz = sh.x[b] - sh.x[a], sh.y[b] - sh.y[a], sh.z[b] - sh.z[a]
      local vx, vy, vz = sh.x[cc] - sh.x[a], sh.y[cc] - sh.y[a], sh.z[cc] - sh.z[a]
      nx, ny, nz = uy * vz - uz * vy, uz * vx - ux * vz, ux * vy - uy * vx
    end
    local nl = math.sqrt(nx * nx + ny * ny + nz * nz)
    if nl == 0 then return end
    nx, ny, nz = nx / nl, ny / nl, nz / nl
    local front = nx * cam[1] + ny * cam[2] + nz * cam[3] >= 0
    local sgn = front and 1 or -1
    local diff = math.max(0, sgn * (nx * L[1] + ny * L[2] + nz * L[3]) / math.sqrt(L[1] ^ 2 + L[2] ^ 2 + L[3] ^ 2))
    local base = front and face or back
    local k = 0.30 + 0.75 * diff
    local col = rgb255({ base[1] * k, base[2] * k, base[3] * k })
    local pts, depth = {}, 0
    for _, id in ipairs(ids) do
      local X, Y, d = proj(id)
      pts[#pts + 1] = string.format("(%.2f,%.2f)", X, Y)
      depth = depth + d
    end
    cells[#cells + 1] = { d = depth / #ids, s = string.format("\\fill[fill=%s,draw=%s,line width=0.3pt] %s -- cycle;",
      col, col, table.concat(pts, " -- ")) }
  end
  for j = -N, N - 1 do
    for i = -N, N - 1 do
      local a, b, cc, d = at(i, j), at(i + 1, j), at(i + 1, j + 1), at(i, j + 1)
      if a and b and cc and d then poly({ a, b, cc, d })
      elseif a and b and cc then poly({ a, b, cc })
      elseif a and cc and d then poly({ a, cc, d })
      elseif a and b and d then poly({ a, b, d })
      elseif b and cc and d then poly({ b, cc, d }) end
    end
  end
  table.sort(cells, function(p1, p2) return p1.d < p2.d end)
  local out = { string.format("\\begin{tikzpicture}[x=%.5fmm,y=%.5fmm,line join=round]", unit, unit) }
  if view == "oblique" then
    -- the stand under the support disc
    local rs = 0.018 * 1000
    local depth_m = (R - r.Rd + 0.06) * 1000
    out[#out + 1] = string.format("\\fill[black!55] (%.2f,0) rectangle (%.2f,%.2f);", -rs, rs, -depth_m * ce)
    out[#out + 1] = string.format("\\fill[black!40] (0,%.2f) ellipse [x radius=%.2f, y radius=%.2f];",
      -depth_m * ce, 3.2 * rs, 3.2 * rs * se)
  end
  for _, cell in ipairs(cells) do out[#out + 1] = cell.s end
  if view == "top" then
    out[#out + 1] = string.format("\\draw[black!60,densely dashed,line width=0.3pt] (0,0) circle [radius=%.2f];", R * 1000)
    out[#out + 1] = string.format("\\draw[black!60,line width=0.3pt] (0,0) circle [radius=%.2f];", r.Rd * 1000)
  end
  out[#out + 1] = "\\end{tikzpicture}"
  local pic = table.concat(out, " ")
  -- display: any TeX width (e.g. 0.3\linewidth), applied by scaling
  if o.display then pic = "\\resizebox{" .. o.display .. "}{!}{" .. pic .. "}" end
  tex.sprint(pic)
end

function clo.drapereport(name, kv)
  local c = get("cloth", name)
  local o = clo.parse_kv(kv)
  local p = drape_params(c, o)
  local r = drape_result(c, p)
  local function src(m) return m and "given" or "\\emph{illustrative}" end
  local rows = {
    { "Test", string.format("Cusick: %.0f\\,cm specimen on a %.0f\\,cm disc", p.spec / 10, p.sup / 10) },
    { "Mass per unit area", string.format("%.0f\\,g/m$^2$ (%s)", p.w, p.measured_w and "given" or "from the sett and the yarns") },
    { "Bending length, warp and weft", string.format("%.1f and %.1f\\,cm (%s)", p.cw / 10, p.cf / 10, src(p.measured_c)) },
    { "Flexural rigidity, warp and weft", string.format("%.1f and %.1f\\,$\\mu$N\\,m", r.B_warp * 1e6, r.B_weft * 1e6) },
    { "Drape coefficient", string.format("%.2f", r.drape_coefficient) },
    { "Folds", string.format("%d", r.folds) },
    { "Model", string.format("%d nodes, %d iterations of dynamic relaxation", r.sheet.n, r.iterations) },
  }
  local out = { "\\begin{tabularx}{\\linewidth}{@{}l@{\\quad}>{\\raggedright\\arraybackslash}X@{}}" }
  for _, row in ipairs(rows) do out[#out + 1] = row[1] .. " & " .. row[2] .. "\\\\" end
  out[#out + 1] = "\\end{tabularx}"
  tex.sprint(table.concat(out, " "))
end

function clo.drapeexport(name, path, kv)
  local c = get("cloth", name)
  local o = clo.parse_kv(kv)
  local p = drape_params(c, o)
  local r = drape_result(c, p)
  DR.save(path, r)
end

---------------------------------------------------------------------------
-- Inverse Stearns-Noechel blend recipes and pattern-book figures
---------------------------------------------------------------------------
function clo.fibrepalette(kv)
  local o = clo.parse_kv(kv)
  local pname = o.palette or o[1] or "hebridean"
  local prefix = o.prefix or ""
  local p = RC.get_palette(pname, num(o["sn-b"] or o.sn_b, "sn-b") or 0.15)
  for _, it in ipairs(p.items) do
    local fid = prefix .. it.id
    clo.fibres[fid] = Y.make_fibre(fid, { srgb = it.srgb, label = it.label })
    clo.raw.fibre[fid] = "srgb=" .. it.srgb
  end
end

function clo.invertblend(yname, target_hex, kv)
  local o = clo.parse_kv(kv)
  local pname = o.palette or "hebridean"
  local prefix = o.prefix or ""
  local res = RC.invert_blend(target_hex, pname, {
    dispersion = num(o.dispersion, "dispersion"),
    max_fibres = num(o["max-fibres"] or o.max_fibres, "max-fibres"),
    min_fraction = num(o["min-fraction"] or o.min_fraction, "min-fraction"),
    tolerance = num(o.tolerance, "tolerance"),
    sn_b = num(o["sn-b"] or o.sn_b, "sn-b"),
  })
  local bparts = {}
  for _, r in ipairs(res.recipe) do
    local fid = prefix .. r.fibre
    if not clo.fibres[fid] then
      clo.fibres[fid] = Y.make_fibre(fid, { srgb = r.hex, label = r.label })
      clo.raw.fibre[fid] = "srgb=" .. r.hex
    end
    bparts[#bparts + 1] = string.format("%s:%d", fid, r.pct)
  end
  local blend_str = table.concat(bparts, ", ")
  local yopts = {
    blend = blend_str,
    model = "sn",
    count = o.count or "Nm 5",
    twist = o.twist or "Z 310",
    spinning = o.spinning or "woollen",
    flecks = o.flecks,
    code = o.code,
    ["sn-b"] = o["sn-b"] or o.sn_b,
    hairiness = o.hairiness,
    slubs = o.slubs,
    irregularity = o.irregularity,
    label = o.label or yname,
  }
  clo.yarns[yname] = Y.make_yarn(yname, yopts, clo.fibres)
  clo.raw.yarn[yname] = string.format("blend={%s}, count=%s, spinning=%s, flecks=%s",
    blend_str, yopts.count, yopts.spinning, tostring(yopts.flecks or ""))
  clo.recipes[yname] = res
end

function clo.scalestrip(cloth_name, yarn_name, kv)
  local c = get("cloth", cloth_name)
  local y = get("yarn", yarn_name)
  local o = clo.parse_kv(kv)
  local disp = o.display or "\\linewidth"
  local wpx = floor(num(o["width-px"], "width-px") or 1200)
  local hpx = floor(num(o["height-px"], "height-px") or 260)
  local seed = num(o.seed, "seed") or 7
  local paper
  if o.paper then
    local pr, pg, pb = C.hex_to_srgb(o.paper)
    paper = { C.to_linear(pr), C.to_linear(pg), C.to_linear(pb) }
  end
  local key = signature(c, string.format("scalestrip|%s|%d|%d|%s|%s|%s",
    yarn_name, wpx, hpx, tostring(seed), tostring(o.paper), tostring(o["macro-mm"])))
  local file = outdir() .. "/scale-strip-" .. cloth_name:gsub("[^%w%-]", "_") .. "-" .. key:sub(1, 12) .. ".png"
  if not lfs.isfile(file) then
    local t0 = os.clock()
    R.render_scale_strip(c, y, {
      width_px = wpx, height_px = hpx, seed = seed, paper = paper,
      macro_mm = num(o["macro-mm"], "macro-mm"),
      distance_mm = num(o["distance-mm"], "distance-mm"),
    }, file)
    texio.write_nl("log", string.format("clo: rendered scale strip %s (%.1f s)", file, os.clock() - t0))
  end
  tex.sprint(string.format("\\includegraphics[width=%s]{%s}", disp, file))
end

-- 31-band visible reflectance curve plot (TikZ) for a blended yarn
function clo.spectrumplot(yname, kv)
  local y = get("yarn", yname)
  local o = clo.parse_kv(kv)
  local W = mm(o.width, "width") or 72
  local H = mm(o.height, "height") or 34
  local rec = clo.recipes[yname]
  local out = {}
  local function add(s) out[#out + 1] = s end
  local function hexrgb(h)
    return string.format("{rgb,255:red,%d;green,%d;blue,%d}",
      tonumber(h:sub(1, 2), 16), tonumber(h:sub(3, 4), 16), tonumber(h:sub(5, 6), 16))
  end
  local ymax = 0.65
  for _, cp in ipairs(y.components) do
    local R = clo.fibres[cp.fibre].R
    for i = 1, #R do if R[i] > ymax then ymax = R[i] end end
  end
  ymax = math.min(1.0, math.ceil(ymax * 10) / 10 + 0.05)

  add(string.format("\\begin{tikzpicture}[x=%.4fmm,y=%.4fmm]", W / 300, H / ymax))
  add(string.format("\\fill[fill={rgb,255:red,252;green,250;blue,245}] (0,0) rectangle (300,%.3f);", ymax))
  for _, gy in ipairs({ 0.2, 0.4, 0.6, 0.8, 1.0 }) do
    if gy <= ymax then
      add(string.format("\\draw[black!12,line width=0.25pt] (0,%.2f) -- (300,%.2f);", gy, gy))
      add(string.format("\\node[anchor=east,font=\\fontsize{5.5}{6}\\selectfont,black!60,inner sep=1.5pt] at (0,%.2f) {%.1f};", gy, gy))
    end
  end
  for wl = 400, 700, 100 do
    local x = wl - 400
    add(string.format("\\draw[black!10,line width=0.25pt] (%d,0) -- (%d,%.3f);", x, x, ymax))
    add(string.format("\\node[anchor=north,font=\\fontsize{5.5}{6}\\selectfont,black!65,inner sep=2pt] at (%d,-%.3f) {%d};",
      x, ymax * 0.06, wl))
  end
  local spec_bar = {
    { 0,   "4B1E78" }, { 40,  "2B48A8" }, { 80,  "1C82B5" }, { 120, "249A5E" },
    { 160, "88AE28" }, { 195, "E0B420" }, { 230, "DC641E" }, { 270, "B82424" }, { 300, "7A1822" },
  }
  for i = 1, #spec_bar - 1 do
    local x0, x1 = spec_bar[i][1], spec_bar[i + 1][1]
    add(string.format("\\fill[fill=%s,opacity=0.85] (%d,-%.4f) rectangle (%d,0);",
      hexrgb(spec_bar[i][2]), x0, ymax * 0.045, x1))
  end

  local function path_of(R)
    local pts = {}
    for i = 1, #C.lambda do
      pts[i] = string.format("(%d,%.4f)", C.lambda[i] - 400, math.min(ymax, R[i]))
    end
    return table.concat(pts, " -- ")
  end

  -- Component fleece reflectance curves (illustrative when upsampled from sRGB)
  for _, cp in ipairs(y.components) do
    local f = clo.fibres[cp.fibre]
    local fh = C.linear_to_hex(f.lin[1], f.lin[2], f.lin[3])
    local lw = 0.55 + 0.75 * cp.fraction
    add(string.format("\\draw[color=%s,line width=%.2fpt,opacity=0.85] %s;", hexrgb(fh), lw, path_of(f.R)))
  end

  -- Stearns-Noechel blended reflectance curve (solid dark line)
  add(string.format("\\draw[color={rgb,255:red,28;green,24;blue,21},line width=1.35pt] %s;", path_of(y.R)))

  -- Target reflectance curve (dashed) if produced by invertblend
  if rec and rec.target_R then
    add(string.format("\\draw[color={rgb,255:red,184;green,56;blue,32},line width=0.85pt,densely dashed] %s;",
      path_of(rec.target_R)))
  end

  add(string.format("\\draw[black!45,line width=0.35pt] (0,0) rectangle (300,%.3f);", ymax))
  add(string.format("\\node[anchor=north,font=\\fontsize{5.5}{6}\\selectfont,black!60] at (150,-%.3f) {Wavelength $\\lambda$ (nm)};",
    ymax * 0.17))
  if rec then
    local src_note = rec.illustrative and ", \\emph{illustrative}" or ""
    add(string.format("\\node[anchor=north west,font=\\fontsize{5.5}{6.5}\\selectfont,fill=white,fill opacity=0.84,text opacity=1,inner sep=2pt,rounded corners=1pt] at (6,%.3f) {\\textbf{Stearns--Noechel} (solid) vs.\\ target (dashed) $\\cdot$ $\\Delta E_{00}=%.2f$%s};",
      ymax * 0.96, rec.delta_e00, src_note))
  end
  add("\\end{tikzpicture}")
  tex.sprint(table.concat(out, " "))
end

-- Carding recipe summary (stacked fleece bar, percentages, target comparison)
function clo.recipe(yname, kv)
  local y = get("yarn", yname)
  local o = clo.parse_kv(kv)
  local rec = clo.recipes[yname]
  local bar_w = mm(o.width, "width") or 72
  local function hexrgb(h)
    return string.format("{rgb,255:red,%d;green,%d;blue,%d}",
      tonumber(h:sub(1, 2), 16), tonumber(h:sub(3, 4), 16), tonumber(h:sub(5, 6), 16))
  end
  local out = {}
  local function add(s) out[#out + 1] = s end

  add(string.format("\\begin{tikzpicture}[x=%.4fmm,y=1mm]", bar_w / 100))
  local x = 0
  for _, cp in ipairs(y.components) do
    local f = clo.fibres[cp.fibre]
    local fh = C.linear_to_hex(f.lin[1], f.lin[2], f.lin[3])
    local pct = cp.fraction * 100
    add(string.format("\\fill[fill=%s] (%.2f,0) rectangle (%.2f,5.2);", hexrgb(fh), x, x + pct))
    if pct >= 11 then
      local lum = 0.2126 * f.lin[1] + 0.7152 * f.lin[2] + 0.0722 * f.lin[3]
      local tc = (lum > 0.22) and "black!85" or "white"
      add(string.format("\\node[font=\\fontsize{5.5}{6}\\selectfont\\sffamily\\bfseries,text=%s] at (%.2f,2.6) {%.0f\\%%};",
        tc, x + pct / 2, pct))
    end
    x = x + pct
  end
  add("\\draw[black!45,line width=0.35pt] (0,0) rectangle (100,5.2);")
  add("\\end{tikzpicture}\\par\\vspace{2.5pt}")

  local items = {}
  for _, cp in ipairs(y.components) do
    local f = clo.fibres[cp.fibre]
    local fh = C.linear_to_hex(f.lin[1], f.lin[2], f.lin[3])
    local lbl = texesc(f.label or cp.fibre):gsub(" ", "~")
    items[#items + 1] = string.format("\\mbox{\\textcolor[HTML]{%s}{\\rule{0.75em}{0.75em}}\\,%s\\,\\textbf{%.0f\\%%}}",
      fh, lbl, cp.fraction * 100)
  end
  add("{\\raggedright\\fontsize{7.5}{9.8}\\selectfont " .. table.concat(items, " \\hspace{0.7em} ") .. "\\par}")

  if rec then
    local tol_note
    if rec.within_tolerance then
      tol_note = string.format("($\\le %.1f$)", rec.tolerance)
    else
      tol_note = string.format("\\textcolor[HTML]{9E331A}{(\\emph{exceeds %.1f target})}", rec.tolerance)
    end
    local illus_note = rec.illustrative and " \\quad \\emph{illustrative spectra}" or ""
    add(string.format("\\vspace{2pt}{\\raggedright\\fontsize{6.8}{8.5}\\selectfont\\color{black!72}"
      .. "Target %s \\texttt{\\#%s} $\\rightarrow$ Blend %s \\texttt{\\#%s} "
      .. "\\quad $\\Delta E_{00}=%.2f$ %s \\quad \\mbox{Dispersion~$%.1f\\,\\Delta E$}%s\\par}",
      swatchbox(rec.target_hex), rec.target_hex, swatchbox(y.hex), y.hex,
      rec.delta_e00, tol_note, rec.dispersion_de, illus_note))
  end
  tex.sprint(table.concat(out, " "))
end

-- protected entry points for the LaTeX commands
clo.tex = {}
for _, n in ipairs({ "define_fibre", "define_yarn", "define_cloth", "swatch", "yarnswatch", "draftdiagram",
                     "floatreport", "yarninfo", "blendtable", "specsheet", "wif", "irawan",
                     "measured", "calibration", "fitblend", "shrinkage", "pickspacing",
                     "district", "districts", "drape", "drapereport", "drapeexport",
                     "fibrepalette", "invertblend", "scalestrip", "spectrumplot", "recipe" }) do
  clo.tex[n] = function(...) protect(clo[n], ...) end
end

return clo
