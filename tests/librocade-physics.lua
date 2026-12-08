-- librocade-physics.lua: checks of the yarn physics of librocade 3.3.
-- Run from the root of the repository with
--   texlua tests/librocade-physics.lua
-- It exits with status 1 if a check fails.
--
-- Copyright (C) 2026 Hasan T Abbas and Guiying (Sarah) Fu
-- SPDX-License-Identifier: AGPL-3.0-or-later OR LicenseRef-Commercial

kpse = nil
local here = (arg and arg[0] or ""):match("^(.*)[/\\]tests[/\\]") or "."
-- Where librocade.lua loads the weaving core shared with clo, it finds
-- weavecore.lua through kpse; outside TeX it is loaded here.
local wf = io.open(here .. "/weavecore.lua", "r")
if wf then
  wf:close()
  librocade = librocade or {}
  librocade.core = librocade.core or dofile(here .. "/weavecore.lua")
end
local M = dofile(here .. "/librocade.lua") or librocade
local pi, abs, sin, cos, atan = math.pi, math.abs, math.sin, math.cos, math.atan

local failed = 0
local function check(name, ok, detail)
  print(string.format("%-4s %s%s", ok and "ok" or "FAIL", name, detail and ("  (" .. detail .. ")") or ""))
  if not ok then failed = failed + 1 end
end

-- the shape of an end: segment angles, tip position (in units of L), gradient
local function shape(G, phi0, kappa, n)
  local ph, gmax = M.hang(G, phi0, kappa, n)
  local x, y = 0, 0
  for k = 1, n do x = x + cos(ph[k]) / n; y = y + sin(ph[k]) / n end
  return ph, x, y, gmax
end
local straight = function() return 0 end

-- 1. Without load an end takes its natural shape.
do
  local n = 40
  local ph = shape(0, -pi / 2, function() return 0.8 end, n)
  local turn, expect = ph[n] - ph[1], 0.8 * (1 - 1 / n)
  check("no load: natural curvature", abs(turn - expect) < 1e-9,
    string.format("turn %.6f, expected %.6f", turn, expect))
end

-- 2. A small load on a horizontal cantilever: tip deflection w L^4 / (8 B),
--    that is G / 8 in units of L.
for _, G in ipairs({ 0.05, 0.2 }) do
  local _, _, y = shape(G, 0, straight, 160)
  local ratio = -y / (G / 8)
  check(string.format("small deflection, G = %.2f", G), abs(ratio - 1) < 0.01,
    string.format("deflection / (G/8) = %.4f", ratio))
end

-- 3. Peirce's cantilever test: an end of twice its bending length, G = 8,
--    hangs with its chord about 41.5 degrees below the horizontal.
do
  local _, x, y = shape(8, 0, straight, 160)
  local chord = math.deg(atan(-y / x))
  check("Peirce cantilever, L = 2c", abs(chord - 41.5) < 0.5,
    string.format("chord %.2f deg", chord))
end

-- 4. Heavy loads converge (gradient small relative to the load) to the
--    stable shape, which hangs towards the vertical.
for _, G in ipairs({ 100, 2000, 1e5 }) do
  local ph, _, _, gmax = shape(G, 0, straight, 20)
  local tip = math.deg(ph[20])
  check(string.format("heavy load, G = %g", G),
    gmax < 1e-10 * G and tip < -70 and tip > -90.01,
    string.format("tip %.1f deg, gradient %.1e", tip, gmax))
end

-- 5. A hanging end with a curl: the weight straightens the root more than
--    the tip, where the load is small.
do
  local n = 40
  local curl = function(s) return 0.35 + 1.3 * s end
  local p0 = shape(0, -pi / 2, curl, n)
  local p1 = shape(20, -pi / 2, curl, n)
  local root0, root1 = p0[8] - p0[1], p1[8] - p1[1]
  local tip0, tip1 = p0[n] - p0[n - 7], p1[n] - p1[n - 7]
  check("hanging curl: root straightened, tip kept",
    abs(root1) < 0.5 * abs(root0) and abs(tip1) > 0.5 * abs(tip0),
    string.format("root turn %.3f -> %.3f, tip turn %.3f -> %.3f", root0, root1, tip0, tip1))
end

-- 6. grid-threads: one count per row, and with 1-3 rows mixed about
--    22 : 42 : 36 and independent of their neighbours.
do
  local ok = true
  for _, m in ipairs({ "1", "2", "3" }) do
    for r = 0, 99 do ok = ok and M.threads_of_row(m, r, 5) == tonumber(m) end
  end
  check("grid-threads: fixed counts", ok)
  local count, N, same = { 0, 0, 0 }, 20000, 0
  local prev
  for r = 0, N - 1 do
    local m = M.threads_of_row("1-3", r, 5)
    count[m] = count[m] + 1
    if prev == m then same = same + 1 end
    prev = m
  end
  local f1, f2, f3 = count[1] / N, count[2] / N, count[3] / N
  check("grid-threads=1-3: proportions",
    abs(f1 - 0.22) < 0.02 and abs(f2 - 0.42) < 0.02 and abs(f3 - 0.36) < 0.02,
    string.format("%.3f : %.3f : %.3f", f1, f2, f3))
  local expect = f1 * f1 + f2 * f2 + f3 * f3
  check("grid-threads=1-3: neighbouring rows independent",
    abs(same / (N - 1) - expect) < 0.02,
    string.format("repeats %.3f, independent %.3f", same / (N - 1), expect))
end

print(failed == 0 and "all checks passed" or (failed .. " check(s) failed"))
os.exit(failed == 0 and 0 or 1)
