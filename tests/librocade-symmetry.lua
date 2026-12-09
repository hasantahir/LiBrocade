-- librocade-symmetry.lua: checks of the binding points of librocade 3.4.
-- Run from the root of the repository with
--   texlua tests/librocade-symmetry.lua
-- It exits with status 1 if a check fails.
--
-- Copyright (C) 2026 Hasan T Abbas, 符桂英 (Guiying (Sarah) Fu), 王芳 (Wang Fang) and 杨美娇 (Yang Meijiao)
-- SPDX-License-Identifier: AGPL-3.0-or-later OR LicenseRef-Commercial

kpse = nil
local here = (arg and arg[0] or ""):match("^(.*)[/\\]tests[/\\]") or "."
local M = dofile(here .. "/librocade.lua") or librocade
local T = M.testing

local failed = 0
local function check(name, ok, detail)
  print(string.format("%-4s %s%s", ok and "ok" or "FAIL", name, detail and ("  (" .. detail .. ")") or ""))
  if not ok then failed = failed + 1 end
end

-- a pseudo-random sequence, the same on every run
local rng = 20261209
local function rand(n)
  rng = (rng * 48271) % 2147483647
  return rng % n
end

-- an axis map in which the stitches of columns lo..hi belong to a motif
-- with axis m (nil elsewhere: the axis of the cloth)
local function axismap(nc, nr, parts)
  local map = {}
  for _, p in ipairs(parts) do
    for c = p.lo, p.hi do
      for r = 0, nr - 1 do map[c * nr + r] = p.m end
    end
  end
  return map
end

local function set(t) local s = {} for _, v in ipairs(t) do s[v] = true end return s end
local function same(a, b)
  if #a ~= #b then return false end
  local sb = set(b)
  for _, v in ipairs(a) do if not sb[v] then return false end end
  return true
end
local function mirrored(ties, m)
  local out = {}
  for i, t in ipairs(ties) do out[i] = m - t end
  return out
end
-- every stretch at most L stitches, no binding point at an end of the run,
-- no two binding points side by side except the pair on either side of an
-- axis between two stitches (m odd)
local function valid(a, k, ties, L, m)
  local prev = a - 1
  for _, t in ipairs(ties) do
    if t <= a or t >= k then return false, "binding point at an end" end
    if t - prev - 1 > L then return false, "stretch longer than L" end
    if prev >= a and t - prev < 2 and not (m and 2 * prev + 1 == m) then
      return false, "adjacent binding points"
    end
    prev = t
  end
  if k - prev > L then return false, "last stretch longer than L" end
  return true
end

local patterns = {"twill", "satin", "tabby", "none"}

-- 1. A run and its mirror image about the axis of their motif are bound
--    at mirrored stitches; a run across the axis is bound symmetrically.
do
  local bad, badvalid, n = 0, 0, 0
  for _ = 1, 4000 do
    local nc, nr = 80, 12
    local m = 20 + rand(40)                -- even: a centre column; odd: a boundary
    local L = 2 + rand(6)
    local pat = patterns[1 + rand(4)]
    local r = rand(nr)
    T.settieaxis({map = axismap(nc, nr, {{lo = 0, hi = nc - 1, m = m}}),
                  nc = nc, nr = nr, cloth = nc - 1, pinzi = false})
    T.settiefold(nil)
    local a = rand(m + 1)
    local k = a + rand(25)
    if m - a <= nc - 1 and m - k >= 0 then
      local t1 = T.tiesof(a, k, r, "h", L, pat)
      local t2 = T.tiesof(m - k, m - a, r, "h", L, pat)
      n = n + 1
      if not same(t2, mirrored(t1, m)) then bad = bad + 1 end
      local ok = valid(a, k, t1, L, m)
      if not ok then badvalid = badvalid + 1 end
    end
  end
  check("runs and their mirror images are bound alike", bad == 0,
        string.format("%d of %d pairs differ", bad, n))
  check("no stretch longer than max float, none bound at its ends", badvalid == 0,
        string.format("%d of %d runs", badvalid, n))
end

-- 2. Two motifs placed symmetrically about the axis of the cloth, each
--    with its own axis: their runs are bound as mirror images about the
--    axis of the cloth.
do
  local bad, n = 0, 0
  for _ = 1, 2000 do
    local nc, nr = 101 + rand(2), 10        -- odd or even width
    local M0 = nc - 1
    local mA = 2 * (8 + rand(20)) + rand(2)
    local wA = 6 + rand(6)
    local loA, hiA = math.max(0, (mA - wA) // 2), (mA + wA) // 2
    local mB = 2 * M0 - mA
    local loB, hiB = M0 - hiA, M0 - loA
    if hiA < loB then
      local map = axismap(nc, nr, {{lo = loA, hi = hiA, m = mA}, {lo = loB, hi = hiB, m = mB}})
      T.settieaxis({map = map, nc = nc, nr = nr, cloth = M0, pinzi = false})
      local L = 2 + rand(5)
      local pat = patterns[1 + rand(3)]
      local a = loA + rand(hiA - loA + 1)
      local k = a + rand(hiA - a + 1)
      local r = rand(nr)
      local t1 = T.tiesof(a, k, r, "h", L, pat)
      local t2 = T.tiesof(M0 - k, M0 - a, r, "h", L, pat)
      n = n + 1
      if not same(t2, mirrored(t1, M0)) then bad = bad + 1 end
    end
  end
  check("motifs mirrored about the cloth are bound as mirror images", bad == 0,
        string.format("%d of %d pairs differ", bad, n))
end

-- 3. Top-bottom symmetry: rows that mirror each other are bound alike, and
--    so are floats along a warp end and their reflections.
do
  local bad, badv, n = 0, 0, 0
  for _ = 1, 2000 do
    local nc, nr = 60, 2 * (10 + rand(10)) + rand(2)
    local m = 20 + rand(20)
    T.settieaxis({map = axismap(nc, nr, {{lo = 0, hi = nc - 1, m = m}}),
                  nc = nc, nr = nr, cloth = nc - 1, pinzi = false})
    T.settiefold(nr)
    local L = 2 + rand(5)
    local pat = patterns[1 + rand(3)]
    local r = rand(nr)
    local a = rand(30)
    local k = a + rand(20)
    n = n + 1
    if not same(T.tiesof(a, k, r, "h", L, pat), T.tiesof(a, k, nr - 1 - r, "h", L, pat)) then
      bad = bad + 1
    end
    local c = rand(nc)
    local ra = rand(nr)
    local rb = math.min(nr - 1, ra + rand(15))
    local v1 = T.tiesof(ra, rb, c, "v", L, pat)
    local v2 = T.tiesof(nr - 1 - rb, nr - 1 - ra, c, "v", L, pat)
    if not same(v2, mirrored(v1, nr - 1)) then badv = badv + 1 end
  end
  T.settiefold(nil)
  check("rows mirrored top to bottom are bound alike", bad == 0,
        string.format("%d of %d", bad, n))
  check("floats along the warp are bound symmetrically top to bottom", badv == 0,
        string.format("%d of %d", badv, n))
end

-- 4. With tie-symmetry = none the binding points are those of 3.3: the
--    rule of 3.3, written out again here, scanning from left to right.
do
  local function is_tie(c, r, L, pattern)
    local period = L + 1
    if pattern == "tabby" then return (c + r) % 2 == 0
    elseif pattern == "satin" then
      local step = (period % 2 == 1) and 2 or 3
      return (c + r * step) % period == 0
    elseif pattern == "none" then return false end
    return (c + r) % period == 0
  end
  local function old(a, k, r, L, pattern)
    local ties = {}
    if L > 0 and k - a + 1 > L then
      local seg = a
      for t = a + 1, k - 1 do
        local natural = (t - seg >= 2) and (k - t >= 2) and is_tie(t, r, L, pattern)
        local force = ((t - seg >= L) and (k - t >= 1)) or (t == k - 1 and k - seg + 1 > L)
        if natural or force then ties[#ties + 1] = t; seg = t + 1 end
      end
    end
    return ties
  end
  T.settieaxis(nil)
  local bad, n = 0, 0
  for _ = 1, 3000 do
    local L = 2 + rand(6)
    local pat = patterns[1 + rand(4)]
    local r = rand(20)
    local a = rand(40)
    local k = a + rand(30)
    n = n + 1
    if not same(T.tiesof(a, k, r, "h", L, pat), old(a, k, r, L, pat)) then bad = bad + 1 end
  end
  check("tie-symmetry=none keeps the binding points of 3.3", bad == 0,
        string.format("%d of %d runs differ", bad, n))
end

if failed > 0 then
  print(string.format("%d check(s) failed", failed))
  os.exit(1)
end
print("all checks passed")
