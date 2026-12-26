-- librocade-interlock.lua: the helpers of tests/librocade-interlock.tex
-- (loaded by it; not run on its own).
--
-- Copyright (C) 2026 Hasan T Abbas, 符桂英 (Guiying (Sarah) Fu), 王芳 (Wang Fang) and 杨美娇 (Yang Meijiao)
-- SPDX-License-Identifier: AGPL-3.0-or-later OR LicenseRef-Commercial
il = {n = 0, failed = {}}
function il.check(name, ok, detail)
  il.n = il.n + 1
  if not ok then il.failed[#il.failed + 1] = name .. (detail and (" (" .. detail .. ")") or "") end
end
-- a cloth with motifs: none touches the outlines, and the pattern covers
-- a third to two thirds of the pane
function il.cloth(name)
  local m = librocade.last.designcheck.metrics
  il.check(name .. ": an interlocking pane", m.pane.kind == "interlock", m.pane.kind)
  il.check(name .. ": motifs woven", m.figures > 0)
  il.check(name .. ": clear of the outlines", m.touch == 0, tostring(m.touch))
  il.check(name .. ": cover", m.cover > 0.33 and m.cover < 0.67, string.format("%.3f", m.cover))
end
-- the pattern of the pane: whether a stitch of it carries pattern (its
-- colour varies from pick to pick, as dyed yarn does). The box of the
-- design check may take in one more row or column than the outlines fill:
-- the outlines reach every edge of the pane, so those empty are left out.
local function pane()
  local L = librocade.last
  local P = L.designcheck.metrics.pane
  local function p(c, r)
    local v = L.grid[(P.c0 + c) * L.nr + P.r0 + r]
    return (v and not L.isground[v]) and true or false
  end
  local W, H = P.W, P.H
  local function empty(c, r)
    for i = 0, (c and H or W) - 1 do
      if p(c or i, r or i) then return false end
    end
    return true
  end
  if empty(W - 1, nil) then W = W - 1 end
  if empty(nil, H - 1) then H = H - 1 end
  return p, W, H
end
function il.symmetric(name, across)
  local p, W, H = pane()
  local tb, lr = 0, 0
  for c = 0, W - 1 do
    for r = 0, H - 1 do
      if p(c, r) ~= p(c, H - 1 - r) then tb = tb + 1 end
      if p(c, r) ~= p(W - 1 - c, r) then lr = lr + 1 end
    end
  end
  -- (across is false on a pinzi lattice: there the two halves of an even
  -- number of rows lie half a brick apart, and cannot be the same)
  if across or H % 2 == 1 then
    il.check(name .. ": top and bottom", tb == 0, tostring(tb))
  end
  if across then il.check(name .. ": left and right", lr == 0, tostring(lr)) end
end
local kept
local function shape()
  local L = librocade.last
  local t = {}
  local p, W, H = pane()
  for r = 0, H - 1 do
    for c = 0, W - 1 do t[#t + 1] = p(c, r) and "1" or "0" end
  end
  return table.concat(t)
end
function il.keep() kept = shape() end
function il.same(name) il.check(name .. ": the same shapes", shape() == kept) end
local n
local function stitches()
  local L = librocade.last
  local k = 0
  for _, v in pairs(L.grid) do if not L.isground[v] then k = k + 1 end end
  return k
end
function il.count() n = stitches() end
function il.counted(name)
  local k = stitches()
  il.check(name, k == n and k > 0, n .. " and " .. k)
end
function il.finish()
  if #il.failed == 0 then
    texio.write_nl("term and log", "all " .. il.n .. " interlock checks passed")
  else
    for _, f in ipairs(il.failed) do texio.write_nl("term and log", "FAILED: " .. f) end
    tex.error("librocade: " .. #il.failed .. " of " .. il.n .. " interlock checks failed")
  end
end
