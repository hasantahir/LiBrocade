-- clo-colour.lua: spectral colour for dyed fibres, fibre blends and cloth.
--
-- Part of clo (Scottish tweed and tartan simulation for LuaLaTeX).
-- Licensed under AGPL-3.0-or-later OR LicenseRef-Commercial.
--
-- Reflectance spectra are sampled from 400 to 700 nm in 10 nm steps.
-- Colours are computed as a viewer would see them under CIE standard
-- illuminant D65 with the CIE 1931 2-degree observer, and converted to
-- linear sRGB.  All mixing of light on the cloth happens in linear sRGB;
-- only the final pixels are encoded with the sRGB transfer curve.
--
-- Sources
--   D65: CIE standard illuminant D65, relative spectral power, 10 nm.
--   Observer: C. Wyman, P.-P. Sloan, P. Shirley, "Simple analytic
--     approximations to the CIE XYZ colour matching functions",
--     JCGT 2(2), 2013 (multi-lobe fit of the CIE 1931 2-degree observer).
--   Spectral upsampling of sRGB colours: W. Jakob, J. Hanika, "A
--     low-dimensional function space for efficient spectral upsampling",
--     Computer Graphics Forum 38(2), 2019 (sigmoid of a quadratic).
--   Fibre blends: Stearns-Noechel (1944), f(R) = (1-R)/(b(R-0.01)+0.01),
--     b = 0.15 for fine wool (as quoted by Hemingray and Westland,
--     Coloration Technology, 2016); single-constant Kubelka-Munk,
--     f(R) = (1-R)^2/(2R), with Duncan's additivity in the fibre
--     fractions; Friele, f(R) = exp(-s(1-R)^2/(2R)).

local M = {}

local exp, sqrt, abs, floor, min, max = math.exp, math.sqrt, math.abs,
  math.floor, math.min, math.max

M.lambda = {}
for i = 0, 30 do M.lambda[i + 1] = 400 + 10 * i end
local NL = #M.lambda

-- CIE standard illuminant D65, 400 to 700 nm, 10 nm.
M.d65 = {
  82.7549, 91.4860, 93.4318, 86.6823, 104.865, 117.008, 117.812, 114.861,
  115.923, 108.811, 109.354, 107.802, 104.790, 107.689, 104.405, 104.046,
  100.000, 96.3342, 95.7880, 88.6856, 90.0062, 89.5991, 87.6987, 83.2886,
  83.6992, 80.0268, 80.2146, 82.2778, 78.2842, 69.7213, 71.6091,
}

local function g(x, mu, s1, s2)
  local s = (x < mu) and s1 or s2
  local t = (x - mu) / s
  return exp(-0.5 * t * t)
end

-- CIE 1931 2-degree colour matching functions (Wyman, Sloan and Shirley).
local function cmf(l)
  local x = 1.056 * g(l, 599.8, 37.9, 31.0) + 0.362 * g(l, 442.0, 16.0, 26.7)
          - 0.065 * g(l, 501.1, 20.4, 26.2)
  local y = 0.821 * g(l, 568.8, 46.9, 40.5) + 0.286 * g(l, 530.9, 16.3, 31.1)
  local z = 1.217 * g(l, 437.0, 11.8, 36.0) + 0.681 * g(l, 459.0, 26.0, 13.8)
  return x, y, z
end

-- weights W[i] = D65(l) * cmf(l), normalised so a perfect white has Y = 1
local WX, WY, WZ = {}, {}, {}
do
  local ny = 0
  for i = 1, NL do
    local x, y, z = cmf(M.lambda[i])
    WX[i], WY[i], WZ[i] = M.d65[i] * x, M.d65[i] * y, M.d65[i] * z
    ny = ny + WY[i]
  end
  for i = 1, NL do WX[i], WY[i], WZ[i] = WX[i] / ny, WY[i] / ny, WZ[i] / ny end
end

function M.xyz(R)
  local X, Y, Z = 0, 0, 0
  for i = 1, NL do
    local r = R[i]
    X, Y, Z = X + r * WX[i], Y + r * WY[i], Z + r * WZ[i]
  end
  return X, Y, Z
end

-- XYZ (D65) to linear sRGB
local function xyz2lin(X, Y, Z)
  return  3.2404542 * X - 1.5371385 * Y - 0.4985314 * Z,
         -0.9692660 * X + 1.8760108 * Y + 0.0415560 * Z,
          0.0556434 * X - 0.2040259 * Y + 1.0572252 * Z
end

-- The white of the discrete observer differs slightly from the sRGB white
-- point; a von Kries style scale makes a perfect white map to (1, 1, 1).
local WR, WG, WB
do
  local one = {}
  for i = 1, NL do one[i] = 1 end
  WR, WG, WB = xyz2lin(M.xyz(one))
end

function M.spectrum_to_linear(R)
  local r, g_, b = xyz2lin(M.xyz(R))
  return r / WR, g_ / WG, b / WB
end

function M.white_xy()
  local one = {}
  for i = 1, NL do one[i] = 1 end
  local X, Y, Z = M.xyz(one)
  return X / (X + Y + Z), Y / (X + Y + Z)
end

-- sRGB transfer curve
function M.to_linear(c)
  if c <= 0.04045 then return c / 12.92 end
  return ((c + 0.055) / 1.055) ^ 2.4
end
function M.to_srgb(c)
  if c <= 0 then return 0 end
  if c >= 1 then return 1 end
  if c <= 0.0031308 then return 12.92 * c end
  return 1.055 * c ^ (1 / 2.4) - 0.055
end

function M.hex_to_srgb(h)
  h = h:gsub("^#", "")
  if not h:match("^%x%x%x%x%x%x$") then
    error("clo: colour '" .. h .. "' is not of the form RRGGBB")
  end
  return tonumber(h:sub(1, 2), 16) / 255, tonumber(h:sub(3, 4), 16) / 255,
         tonumber(h:sub(5, 6), 16) / 255
end

function M.linear_to_hex(r, g_, b)
  local function q(v) return floor(M.to_srgb(v) * 255 + 0.5) end
  return string.format("%02X%02X%02X", q(r), q(g_), q(b))
end

-- CIELAB (D65 white) from linear sRGB, for colour differences
local function lin2xyz(r, g_, b)
  return 0.4124564 * r + 0.3575761 * g_ + 0.1804375 * b,
         0.2126729 * r + 0.7151522 * g_ + 0.0721750 * b,
         0.0193339 * r + 0.1191920 * g_ + 0.9503041 * b
end
function M.lab(r, g_, b)
  local X, Y, Z = lin2xyz(r, g_, b)
  local xn, yn, zn = 0.95047, 1.0, 1.08883
  local function f(t)
    if t > 216 / 24389 then return t ^ (1 / 3) end
    return (24389 / 27 * t + 16) / 116
  end
  local fx, fy, fz = f(X / xn), f(Y / yn), f(Z / zn)
  return 116 * fy - 16, 500 * (fx - fy), 200 * (fy - fz)
end
-- CIELAB (D65, 2 degree observer) back to linear sRGB
function M.lab_to_linear(L, a, b)
  local xn, yn, zn = 0.95047, 1.0, 1.08883
  local fy = (L + 16) / 116
  local fx, fz = fy + a / 500, fy - b / 200
  local function finv(t)
    if t > 6 / 29 then return t ^ 3 end
    return 3 * (6 / 29) ^ 2 * (t - 4 / 29)
  end
  local X, Y, Z = xn * finv(fx), yn * finv(fy), zn * finv(fz)
  return 3.2404542 * X - 1.5371385 * Y - 0.4985314 * Z,
        -0.9692660 * X + 1.8760108 * Y + 0.0415560 * Z,
         0.0556434 * X - 0.2040259 * Y + 1.0572252 * Z
end

-- CIEDE2000 colour difference of two CIELAB colours (Sharma, Wu and Dalal 2005)
function M.ciede2000(lab1, lab2, kL, kC, kH)
  kL, kC, kH = kL or 1, kC or 1, kH or 1
  local L1, a1, b1 = lab1[1], lab1[2], lab1[3]
  local L2, a2, b2 = lab2[1], lab2[2], lab2[3]
  local rad, deg = math.pi / 180, 180 / math.pi
  local C1, C2 = sqrt(a1 * a1 + b1 * b1), sqrt(a2 * a2 + b2 * b2)
  local Cb = (C1 + C2) / 2
  local G = 0.5 * (1 - sqrt(Cb ^ 7 / (Cb ^ 7 + 25 ^ 7)))
  local a1p, a2p = (1 + G) * a1, (1 + G) * a2
  local C1p, C2p = sqrt(a1p * a1p + b1 * b1), sqrt(a2p * a2p + b2 * b2)
  local function hue(b, ap)
    if b == 0 and ap == 0 then return 0 end
    local h = math.atan(b, ap) * deg
    if h < 0 then h = h + 360 end
    return h
  end
  local h1p, h2p = hue(b1, a1p), hue(b2, a2p)
  local dLp, dCp = L2 - L1, C2p - C1p
  local dhp
  if C1p * C2p == 0 then dhp = 0
  elseif math.abs(h2p - h1p) <= 180 then dhp = h2p - h1p
  elseif h2p - h1p > 180 then dhp = h2p - h1p - 360
  else dhp = h2p - h1p + 360 end
  local dHp = 2 * sqrt(C1p * C2p) * math.sin(dhp / 2 * rad)
  local Lbp, Cbp = (L1 + L2) / 2, (C1p + C2p) / 2
  local hbp
  if C1p * C2p == 0 then hbp = h1p + h2p
  elseif math.abs(h1p - h2p) <= 180 then hbp = (h1p + h2p) / 2
  elseif h1p + h2p < 360 then hbp = (h1p + h2p + 360) / 2
  else hbp = (h1p + h2p - 360) / 2 end
  local T = 1 - 0.17 * math.cos((hbp - 30) * rad) + 0.24 * math.cos(2 * hbp * rad)
          + 0.32 * math.cos((3 * hbp + 6) * rad) - 0.20 * math.cos((4 * hbp - 63) * rad)
  local dth = 30 * exp(-((hbp - 275) / 25) ^ 2)
  local RC = 2 * sqrt(Cbp ^ 7 / (Cbp ^ 7 + 25 ^ 7))
  local SL = 1 + 0.015 * (Lbp - 50) ^ 2 / sqrt(20 + (Lbp - 50) ^ 2)
  local SC = 1 + 0.045 * Cbp
  local SH = 1 + 0.015 * Cbp * T
  local RT = -math.sin(2 * dth * rad) * RC
  local tL, tC, tH = dLp / (kL * SL), dCp / (kC * SC), dHp / (kH * SH)
  return sqrt(tL * tL + tC * tC + tH * tH + RT * tC * tH)
end

-- CIEDE2000 between two linear sRGB colours
function M.delta_e00(c1, c2)
  return M.ciede2000({ M.lab(c1[1], c1[2], c1[3]) }, { M.lab(c2[1], c2[2], c2[3]) })
end

function M.delta_e76(c1, c2)
  local L1, a1, b1 = M.lab(c1[1], c1[2], c1[3])
  local L2, a2, b2 = M.lab(c2[1], c2[2], c2[3])
  return sqrt((L1 - L2) ^ 2 + (a1 - a2) ^ 2 + (b1 - b2) ^ 2)
end

---------------------------------------------------------------------------
-- Spectral upsampling: R(l) = S(c0 t^2 + c1 t + c2), t = (l - 400)/300,
-- S(x) = 1/2 + x / (2 sqrt(1 + x^2)), fitted so that the spectrum's colour
-- under D65 matches the requested sRGB colour.
---------------------------------------------------------------------------
local function sig(x) return 0.5 + x / (2 * sqrt(1 + x * x)) end

local function sig_spectrum(c)
  local R = {}
  for i = 1, NL do
    local t = (M.lambda[i] - 400) / 300
    R[i] = sig(c[1] * t * t + c[2] * t + c[3])
  end
  return R
end

local function lab_of_coeffs(c)
  return M.lab(M.spectrum_to_linear(sig_spectrum(c)))
end

-- Levenberg-Marquardt on the three coefficients, error measured in CIELAB.
function M.upsample(r, g_, b)
  local eps = 1e-4
  r, g_, b = min(max(r, eps), 1 - eps), min(max(g_, eps), 1 - eps),
             min(max(b, eps), 1 - eps)
  local tL, ta, tb = M.lab(r, g_, b)
  local c = { 0, 0, 0 }
  local lambda = 1e-3
  local function resid(cc)
    local L, a, bb = lab_of_coeffs(cc)
    return { L - tL, a - ta, bb - tb }
  end
  local res = resid(c)
  local function norm(v) return v[1] ^ 2 + v[2] ^ 2 + v[3] ^ 2 end
  for _ = 1, 200 do
    -- numerical Jacobian
    local J = {}
    for k = 1, 3 do
      local cc = { c[1], c[2], c[3] }
      local h = 1e-4 * (1 + abs(c[k]))
      cc[k] = cc[k] + h
      local rr = resid(cc)
      J[k] = { (rr[1] - res[1]) / h, (rr[2] - res[2]) / h, (rr[3] - res[3]) / h }
    end
    -- normal equations (J^T J + lambda diag) d = -J^T r
    local A, gvec = {}, {}
    for i = 1, 3 do
      A[i] = {}
      for j = 1, 3 do
        local s = 0
        for k = 1, 3 do s = s + J[i][k] * J[j][k] end
        A[i][j] = s
      end
      local s = 0
      for k = 1, 3 do s = s + J[i][k] * res[k] end
      gvec[i] = -s
    end
    local improved = false
    for _ = 1, 20 do
      local B = {}
      for i = 1, 3 do
        B[i] = { A[i][1], A[i][2], A[i][3], gvec[i] }
        B[i][i] = B[i][i] * (1 + lambda) + 1e-12
      end
      -- Gaussian elimination
      for i = 1, 3 do
        local p = i
        for k = i + 1, 3 do if abs(B[k][i]) > abs(B[p][i]) then p = k end end
        B[i], B[p] = B[p], B[i]
        for k = i + 1, 3 do
          local f = B[k][i] / B[i][i]
          for j = i, 4 do B[k][j] = B[k][j] - f * B[i][j] end
        end
      end
      local d = {}
      for i = 3, 1, -1 do
        local s = B[i][4]
        for j = i + 1, 3 do s = s - B[i][j] * d[j] end
        d[i] = s / B[i][i]
      end
      local cn = { c[1] + d[1], c[2] + d[2], c[3] + d[3] }
      local rn = resid(cn)
      if norm(rn) < norm(res) then
        c, res = cn, rn
        lambda = max(lambda / 10, 1e-9)
        improved = true
        break
      else
        lambda = lambda * 10
      end
    end
    if not improved or norm(res) < 1e-8 then break end
  end
  return sig_spectrum(c), sqrt(norm(res)), c
end

---------------------------------------------------------------------------
-- Fibre blends
---------------------------------------------------------------------------
M.models = {}

M.models.linear = {
  f = function(R) return R end,
  inv = function(F) return F end,
}

M.models.km = {
  f = function(R)
    R = max(R, 1e-4)
    return (1 - R) ^ 2 / (2 * R)
  end,
  inv = function(F) return 1 + F - sqrt(F * F + 2 * F) end,
}

function M.stearns_noechel(b)
  b = b or 0.15
  return {
    f = function(R) return (1 - R) / (b * (R - 0.01) + 0.01) end,
    -- f (b R - 0.01 b + 0.01) = 1 - R  =>  R = (1 + 0.01 f (b - 1)) / (1 + f b)
    inv = function(F) return (1 + 0.01 * F * (b - 1)) / (1 + F * b) end,
  }
end
M.models.sn = M.stearns_noechel(0.15)

function M.friele(s)
  s = s or 0.23
  return {
    f = function(R)
      R = max(R, 1e-4)
      return exp(-s * (1 - R) ^ 2 / (2 * R))
    end,
    inv = function(F)
      -- solve exp(-s (1-R)^2 / 2R) = F for R in (0, 1] by bisection
      if F >= 1 then return 1 end
      local lo, hi = 1e-6, 1
      for _ = 1, 60 do
        local mid = 0.5 * (lo + hi)
        local v = exp(-s * (1 - mid) ^ 2 / (2 * mid))
        if v < F then lo = mid else hi = mid end
      end
      return 0.5 * (lo + hi)
    end,
  }
end
M.models.friele = M.friele(0.23)

-- parts: list of { spectrum, fraction } (fractions are normalised here)
function M.blend(parts, model)
  local m = M.models[model or "km"] or model
  if type(m) ~= "table" then error("clo: unknown blend model " .. tostring(model)) end
  local tot = 0
  for _, p in ipairs(parts) do tot = tot + p[2] end
  if tot <= 0 then error("clo: a blend needs positive fractions") end
  local R = {}
  for i = 1, NL do
    local F = 0
    for _, p in ipairs(parts) do F = F + (p[2] / tot) * m.f(p[1][i]) end
    R[i] = min(max(m.inv(F), 0), 1)
  end
  return R
end

return M
