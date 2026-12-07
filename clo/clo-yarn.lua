-- clo-yarn.lua: fibres and yarns (count, diameter, twist, irregularity,
-- hairiness, slubs, flecks, colour of fibre blends).
--
-- Part of clo (Scottish tweed and tartan simulation for LuaLaTeX).
-- Licensed under AGPL-3.0-or-later OR LicenseRef-Commercial.
--
-- Physics used
--   Linear density in tex (g per km); Nm (metric count, km per kg) is
--   converted with tex = 1000 / Nm.
--   Yarn diameter from mass per length, fibre density and packing
--   fraction: d = sqrt(4 tex / (pi rho phi)), with wool rho = 1.31 g/cm3.
--   Surface twist angle of a singles yarn: tan(psi) = pi d T, with T in
--   turns per unit length.
--   Mass irregularity CV_m becomes diameter irregularity CV_d = CV_m / 2
--   (d is proportional to the square root of mass per length).
--
-- The spinning profiles below hold ILLUSTRATIVE defaults (packing,
-- irregularity, hairiness, slub rate).  They give the hand-spun, woollen
-- and worsted characters their usual order but are not measurements;
-- replace them with measured values (for example from an evenness tester)
-- for real yarns.

local C = require("clo-colour")

local M = {}
local sqrt, atan, pi, max, min = math.sqrt, math.atan, math.pi, math.max, math.min

local function err(msg) error("clo: " .. msg, 0) end

M.WOOL_DENSITY = 1.31   -- g/cm3

M.spinning = {
  hand = {
    label = "hand-spun (spinning wheel or spindle)",
    packing = 0.45, mass_cv = 0.28, twist_cv = 0.15, hairiness = 0.65,
    slubs_per_m = 8, hair_length = 0.9, flatten = 1.45, disorder = 0.9,
  },
  woollen = {
    label = "mill woollen-spun (carded, mule or ring)",
    packing = 0.50, mass_cv = 0.16, twist_cv = 0.07, hairiness = 0.50,
    slubs_per_m = 2, hair_length = 0.7, flatten = 1.35, disorder = 0.7,
  },
  worsted = {
    label = "mill worsted-spun (combed)",
    packing = 0.60, mass_cv = 0.08, twist_cv = 0.04, hairiness = 0.15,
    slubs_per_m = 0, hair_length = 0.4, flatten = 1.12, disorder = 0.2,
  },
}

-- "200", "200 tex", "tex 200", "Nm 6", "6 Nm", "6Nm"
function M.parse_count(s)
  if type(s) == "number" then return s end
  s = tostring(s or ""):gsub("^%s+", ""):gsub("%s+$", "")
  local n = s:match("^[Nn]m%s*([%d%.]+)$") or s:match("^([%d%.]+)%s*[Nn]m$")
  if n then return 1000 / tonumber(n) end
  local t = s:match("^tex%s*([%d%.]+)$") or s:match("^([%d%.]+)%s*tex$") or s:match("^([%d%.]+)$")
  if t then return tonumber(t) end
  err("cannot read the yarn count '" .. s .. "' (use e.g. '200 tex' or 'Nm 5')")
end

function M.diameter_mm(tex, packing, density)
  density = density or M.WOOL_DENSITY
  -- tex g/km = 1e-6 g/mm; density g/cm3 = 1e-3 g/mm3
  return sqrt(4 * tex * 1e-6 / (pi * density * 1e-3 * packing))
end

function M.twist_angle_deg(d_mm, tpm)
  return atan(pi * (d_mm / 1000) * tpm) * 180 / pi
end

-- fibre: { name, srgb hex or linear rgb, or a 31-sample reflectance }
function M.make_fibre(name, o)
  local f = { name = name, label = o.label or name }
  if o.spectrum then
    local R = {}
    for v in tostring(o.spectrum):gmatch("[%d%.]+") do R[#R + 1] = tonumber(v) end
    if #R ~= 31 then err("fibre '" .. name .. "': a spectrum needs 31 reflectances (400 to 700 nm, 10 nm)") end
    f.R, f.source = R, "measured spectrum"
  else
    local hex = o.srgb or o.colour or o.color
    if not hex then err("fibre '" .. name .. "' needs srgb=RRGGBB or spectrum={...}") end
    local r, g, b = C.hex_to_srgb(hex)
    local R, de = C.upsample(C.to_linear(r), C.to_linear(g), C.to_linear(b))
    f.R, f.source, f.fit_error = R, "sRGB " .. hex:gsub("#", "") .. ", spectrally upsampled", de
  end
  f.lin = { C.spectrum_to_linear(f.R) }
  return f
end

-- "moss:38, peat:30, heather:20, sky:12" -> { {name, parts}, ... }
function M.parse_blend(s)
  local out = {}
  for item in tostring(s):gmatch("[^,;]+") do
    local name, parts = item:match("^%s*([%w_%-]+)%s*:%s*([%d%.]+)%s*$")
    if not name then
      name = item:match("^%s*([%w_%-]+)%s*$")
      parts = 1
    end
    if not name then err("cannot read the blend entry '" .. item .. "'") end
    out[#out + 1] = { name, tonumber(parts) }
  end
  return out
end

-- yarn options: blend or fibre, model, count, twist, direction, ply,
-- spinning, packing, irregularity (mass CV), hairiness, slubs (per m),
-- flecks ("fibre:per_m"), code (tartan colour code), sn-b, friele-s
function M.make_yarn(name, o, fibres)
  local y = { name = name, label = o.label or name }
  local spec = M.spinning[o.spinning or "woollen"]
  if not spec then err("yarn '" .. name .. "': unknown spinning '" .. tostring(o.spinning) .. "' (hand, woollen, worsted)") end
  y.spinning, y.spinning_label = o.spinning or "woollen", spec.label
  y.tex = M.parse_count(o.count or "250 tex")
  y.packing = tonumber(o.packing) or spec.packing
  y.d = M.diameter_mm(y.tex, y.packing)
  y.ply = tonumber(o.ply) or 1
  local tw = o.twist or "300"
  local tdir, tval = tostring(tw):match("^%s*([SZsz])%s*([%d%.]+)")
  if tdir then y.direction, y.tpm = tdir:upper(), tonumber(tval)
  else y.direction, y.tpm = (o.direction or "Z"):upper(), tonumber(tw) end
  if y.direction ~= "S" and y.direction ~= "Z" then err("yarn '" .. name .. "': twist direction must be S or Z") end
  y.psi = M.twist_angle_deg(y.d / sqrt(y.ply), y.tpm)
  y.mass_cv = tonumber(o.irregularity) or spec.mass_cv
  y.diam_cv = y.mass_cv / 2
  y.twist_cv = tonumber(o["twist-cv"]) or spec.twist_cv
  y.hairiness = tonumber(o.hairiness) or spec.hairiness
  y.hair_length = tonumber(o["hair-length"]) or spec.hair_length
  y.slubs_per_m = tonumber(o.slubs) or spec.slubs_per_m
  -- width of the yarn lying in the cloth relative to its free diameter
  y.flatten = tonumber(o.flatten) or spec.flatten
  -- how far fibres stray from the ideal helix (0 worsted-like, 1 hand-spun)
  y.disorder = tonumber(o.disorder) or spec.disorder
  y.code = o.code

  -- colour: blend of fibres
  local parts = {}
  local blend = o.blend and M.parse_blend(o.blend) or { { o.fibre or err("yarn '" .. name .. "' needs fibre= or blend="), 1 } }
  local total = 0
  for _, b in ipairs(blend) do
    local f = fibres[b[1]] or err("yarn '" .. name .. "': unknown fibre '" .. b[1] .. "'")
    parts[#parts + 1] = { f.R, b[2] }
    total = total + b[2]
  end
  y.components = {}
  local mean_lin = { 0, 0, 0 }
  for i, b in ipairs(blend) do
    local f = fibres[b[1]]
    local frac = b[2] / total
    y.components[i] = { fibre = b[1], fraction = frac, lin = { f.lin[1], f.lin[2], f.lin[3] } }
    for k = 1, 3 do mean_lin[k] = mean_lin[k] + frac * f.lin[k] end
  end
  local model = o.model or "sn"
  local mdl = model
  -- the model constants: sn-b (Stearns-Noechel) and friele-s (Friele);
  -- the spellings sn_b and friele_s are also accepted
  local snb = tonumber(o["sn-b"] or o.sn_b)
  local frs = tonumber(o["friele-s"] or o.friele_s)
  if model == "sn" and snb then mdl = C.stearns_noechel(snb) end
  if model == "friele" and frs then mdl = C.friele(frs) end
  y.model = model
  y.sn_b = snb or 0.15
  y.friele_s = frs or 0.23
  y.R = C.blend(parts, mdl)
  y.lin = { C.spectrum_to_linear(y.R) }
  y.mean_area_lin = mean_lin
  -- fibre colours as rendered: scaled per channel so that their area
  -- average equals the colour the blend model predicts (the microscopic
  -- contrast of the fibres is kept, the macroscopic colour is the model's)
  for _, c in ipairs(y.components) do
    c.render = {}
    for k = 1, 3 do
      local s = (mean_lin[k] > 1e-6) and (y.lin[k] / mean_lin[k]) or 1
      c.render[k] = max(0, c.lin[k] * s)
    end
  end
  -- cumulative fractions for sampling a fibre colour
  local acc = 0
  for _, c in ipairs(y.components) do acc = acc + c.fraction; c.cum = acc end

  -- flecks: "fibre:per_m" (neps of a contrasting fibre)
  y.flecks = {}
  if o.flecks then
    for item in tostring(o.flecks):gmatch("[^,;]+") do
      local fname, rate = item:match("^%s*([%w_%-]+)%s*:%s*([%d%.]+)%s*$")
      if not fname then err("yarn '" .. name .. "': cannot read the fleck entry '" .. item .. "'") end
      local f = fibres[fname] or err("yarn '" .. name .. "': unknown fleck fibre '" .. fname .. "'")
      y.flecks[#y.flecks + 1] = { fibre = fname, per_m = tonumber(rate), lin = f.lin }
    end
  end
  y.hex = C.linear_to_hex(y.lin[1], y.lin[2], y.lin[3])
  return y
end

-- metres per kilogram and grams per metre
function M.grams_per_m(y) return y.tex / 1000 end

return M
