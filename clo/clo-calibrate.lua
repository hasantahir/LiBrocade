-- clo-calibrate.lua: comparison with measured samples, and fitting of the
-- parameters that the defaults only illustrate.
--
-- Copyright (C) 2026 the clo authors.
-- Licensed under AGPL-3.0-or-later OR LicenseRef-Commercial.

local C = require("clo-colour")
local D = require("clo-draft")

local M = {}
local sqrt, log, exp, abs = math.sqrt, math.log, math.exp, math.abs

local function err(msg) error("clo: " .. msg, 0) end

---------------------------------------------------------------------------
-- The colour of a cloth seen from a distance: the area average, in linear
-- light, of the yarns on top over one repeat of the weave and the colour
-- orders. This is what a spectrophotometer with an aperture much larger
-- than a thread, or a camera out of focus, records.
---------------------------------------------------------------------------
function M.cloth_colour(cloth, view)
  local d = cloth.draft
  local Wt = D.lcm(#d.threading, #cloth.warp)
  local Ht = D.lcm(#d.lifts, #cloth.weft)
  -- each yarn's share of the surface follows its diameter: an end covers
  -- 1/epc of the width and a pick 1/ppc of the length, so at a crossing the
  -- yarn on top is seen over the whole cell (the simple cover model)
  local acc, n = { 0, 0, 0 }, 0
  for e = 1, Wt do
    for p = 1, Ht do
      local up = D.up(d, e, p)
      if view == "back" then up = not up end
      local yn = up and cloth.warp[(e - 1) % #cloth.warp + 1] or cloth.weft[(p - 1) % #cloth.weft + 1]
      local c = cloth.yarns[yn].lin
      acc[1], acc[2], acc[3] = acc[1] + c[1], acc[2] + c[2], acc[3] + c[3]
      n = n + 1
    end
  end
  return { acc[1] / n, acc[2] / n, acc[3] / n }
end

---------------------------------------------------------------------------
-- Measurements
---------------------------------------------------------------------------
-- A measured colour, from CIELAB (D65, 2 degree observer), from an sRGB
-- colour, or from a 31-band reflectance spectrum (400 to 700 nm).
function M.measured_colour(o)
  if o.lab then
    local L, a, b = o.lab:match("^%s*([-%d.eE+]+)[%s,]+([-%d.eE+]+)[%s,]+([-%d.eE+]+)%s*$")
    if not L then err("lab needs three numbers, L* a* b*") end
    L, a, b = tonumber(L), tonumber(a), tonumber(b)
    local r, g, bl = C.lab_to_linear(L, a, b)
    return { r, g, bl }, { L, a, b }
  elseif o.srgb then
    local r, g, b = C.hex_to_srgb(o.srgb)
    local lin = { C.to_linear(r), C.to_linear(g), C.to_linear(b) }
    return lin, { C.lab(lin[1], lin[2], lin[3]) }
  elseif o.spectrum then
    local R = {}
    for v in o.spectrum:gmatch("[-%d.eE+]+") do R[#R + 1] = tonumber(v) end
    if #R ~= #C.lambda then err("a spectrum needs " .. #C.lambda .. " values (400 to 700 nm in 10 nm steps)") end
    local mx = 0
    for _, v in ipairs(R) do mx = math.max(mx, v) end
    if mx > 1.5 then for i = 1, #R do R[i] = R[i] / 100 end end -- percent
    local r, g, b = C.spectrum_to_linear(R)
    return { r, g, b }, { C.lab(r, g, b) }, R
  end
  err("a measurement needs lab, srgb or spectrum")
end

---------------------------------------------------------------------------
-- Fitting the constant of the Stearns-Noechel model to a measured blend
---------------------------------------------------------------------------
-- parts: { {spectrum, fraction}, ... }; target: measured CIELAB, or a
-- measured spectrum (then the spectral RMS difference is minimised).
-- Golden-section search over log b in [0.005, 2].
function M.fit_sn_b(parts, target_lab, target_R)
  local function cost(b)
    local R = C.blend(parts, C.stearns_noechel(b))
    if target_R then
      local s = 0
      for i = 1, #R do s = s + (R[i] - target_R[i]) ^ 2 end
      return sqrt(s / #R)
    end
    local r, g, bl = C.spectrum_to_linear(R)
    return C.ciede2000({ C.lab(r, g, bl) }, target_lab)
  end
  local lo, hi = log(0.005), log(2.0)
  local phi = (sqrt(5) - 1) / 2
  local x1, x2 = hi - phi * (hi - lo), lo + phi * (hi - lo)
  local f1, f2 = cost(exp(x1)), cost(exp(x2))
  for _ = 1, 80 do
    if f1 < f2 then
      hi, x2, f2 = x2, x1, f1
      x1 = hi - phi * (hi - lo)
      f1 = cost(exp(x1))
    else
      lo, x1, f1 = x1, x2, f2
      x2 = lo + phi * (hi - lo)
      f2 = cost(exp(x2))
    end
  end
  local b = exp(0.5 * (lo + hi))
  return b, cost(b)
end

-- the colour difference, CIEDE2000, of a blend under the model with constant b
function M.sn_delta(parts, b, target_lab)
  local R = C.blend(parts, C.stearns_noechel(b))
  local r, g, bl = C.spectrum_to_linear(R)
  return C.ciede2000({ C.lab(r, g, bl) }, target_lab)
end

---------------------------------------------------------------------------
-- Finishing: shrinkage from thread counts before and after
---------------------------------------------------------------------------
-- A cloth that shrinks by s in width has its ends closer together: the
-- finished sett is epc_loom / (1 - s). Hence s = 1 - epc_loom / epc_finished.
function M.shrinkage(epc_loom, ppc_loom, epc_fin, ppc_fin)
  if not (epc_loom and ppc_loom and epc_fin and ppc_fin) then
    err("shrinkage needs epc-loom, ppc-loom, epc-finished and ppc-finished")
  end
  return 1 - epc_loom / epc_fin, 1 - ppc_loom / ppc_fin
end

---------------------------------------------------------------------------
-- Statistics of repeated measurements (pick spacings, yarn diameters)
---------------------------------------------------------------------------
function M.mean_cv(values)
  local n = #values
  if n < 2 then err("at least two values are needed") end
  local s = 0
  for _, v in ipairs(values) do s = s + v end
  local mean = s / n
  local q = 0
  for _, v in ipairs(values) do q = q + (v - mean) ^ 2 end
  local sd = sqrt(q / (n - 1))
  return mean, sd / mean, sd
end

function M.parse_list(s)
  local t = {}
  for v in tostring(s or ""):gmatch("[-%d.eE+]+") do t[#t + 1] = tonumber(v) end
  return t
end

-- a verdict for a CIEDE2000 difference; the thresholds are conventions,
-- not a pass mark for any particular trade
function M.verdict(de)
  if de <= 1 then return "hard to see" end
  if de <= 2 then return "close" end
  if de <= 5 then return "visible" end
  return "large"
end

M.abs = abs
return M
