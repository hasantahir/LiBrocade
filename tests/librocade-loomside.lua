-- librocade-loomside.lua: checks of the loom-side tools of librocade 3.4
-- (\lisymmetry, \libooklet, \lipaper): the symmetry of charts on the square
-- and the brick (pinzi) lattice, the warning for designs that are nearly
-- symmetric, the counted runs of a row and the cutting of a chart into pages.
-- Run from the root of the repository with
--   texlua tests/librocade-loomside.lua
-- It exits with status 1 if a check fails.
--
-- Copyright (C) 2026 Hasan T Abbas, 符桂英 (Guiying (Sarah) Fu), 王芳 (Wang Fang) and 杨美娇 (Yang Meijiao)
-- SPDX-License-Identifier: AGPL-3.0-or-later OR LicenseRef-Commercial

local warnings = {}
tex = {sprint = function() end, error = function(s) error(s) end}
texio = {write_nl = function(_, s) warnings[#warnings + 1] = s end}
token = {get_macro = function() return nil end, is_defined = function() return false end}
kpse = nil
local M = dofile("librocade.lua")
local T = M.testing

local failed, n = 0, 0
local function check(ok, what, detail)
  n = n + 1
  print(string.format("%s %s%s", ok and "ok  " or "FAIL", what, detail and ("  (" .. detail .. ")") or ""))
  if not ok then failed = failed + 1 end
end

local function sym(rows, pinzi)
  local get, W, H = M.chartgrid(rows)
  return M.symmetry(get, W, H, pinzi), W, H
end
local function holds(B) return B ~= nil and #B.bad == 0 end

-- 1. The square lattice
do
  local R = sym("a..a, .bb., .bb., a..a", false)
  check(holds(R.mirror) and holds(R.flip) and holds(R.point), "square: a symmetric chart has all three symmetries")
  check(R.mirror.a == 3, "square: its mirror axis lies between columns 2 and 3", "a = " .. tostring(R.mirror.a))
  R = sym("a.., .b., ..a", false)
  check(not holds(R.mirror) and not holds(R.flip) and holds(R.point),
    "square: a chart with only the half turn", string.format("%d, %d, %d", #R.mirror.bad, #R.flip.bad, #R.point.bad))
  R = sym("ab, ab", false)
  check(not holds(R.mirror) and holds(R.flip), "square: colours count (a and b do not mirror)")
end

-- 2. The brick lattice: every second row from the bottom is shifted half a
-- brick to the right, so a row that is shifted is symmetric about a point
-- half a brick to the left of the middle of the unshifted rows
local diamond = "....a...., ...aa...., ...aaa..., ..aaaa..., ...aaa..., ...aa...., ....a...."
do
  local R = sym(diamond, true)
  check(holds(R.mirror), "pinzi: a diamond drawn on the lattice is mirror-symmetric")
  check(R.mirror.a == 8, "pinzi: its axis runs through the middle of column 5", "a = " .. tostring(R.mirror.a))
  check(holds(R.flip) and holds(R.point), "pinzi: and symmetric top and bottom, and under the half turn")
  local text = "....a...., ...aaa..., ..aaaaa.., ...aaa..., ....a...."
  local Rt = sym(text, true)
  check(not holds(Rt.mirror), "pinzi: a diamond symmetric only as text is not symmetric on the lattice",
    #Rt.mirror.bad .. " cells differ")
  check(holds(sym(text, false).mirror), "pinzi: the same text is symmetric on the square lattice")
  -- top and bottom on the brick lattice: only about a row of the same shift
  local R3 = sym("a.a, .a., a.a", true)
  check(holds(R3.flip) and R3.flip.a % 2 == 0, "pinzi: a flip maps rows onto rows of the same shift")
end

-- 3. Agreement with a search over every axis, on random small charts
do
  local seed = 20261215
  local function rand(k) seed = (seed * 48271) % 2147483647; return seed % k end
  local agree, total = 0, 0
  for trial = 1, 400 do
    local pinzi = (trial % 2 == 0)
    local W, H = 2 + rand(5), 1 + rand(5)
    local half = (trial % 3 == 0)
    local rows = {}
    for r = 1, H do
      local t = {}
      for i = 1, W do t[i] = (rand(3) == 0) and "a" or "." end
      rows[r] = table.concat(t)
    end
    -- make some of them symmetric on the square lattice
    if half and not pinzi then
      for r = 1, H do
        local t = {}
        for i = 1, W do t[i] = rows[r]:sub(i, i) end
        for i = 1, W // 2 do t[W + 1 - i] = t[i] end
        rows[r] = table.concat(t)
      end
    end
    local str = table.concat(rows, ",")
    local get = M.chartgrid(str)
    local R = M.symmetry(get, W, H, pinzi)
    -- the search: positions u of the filled cells, and every axis
    local pos = {}
    local any = false
    for r = 0, H - 1 do
      for i = 0, W - 1 do
        local s = get(i, r)
        if s ~= 0 then
          any = true
          pos[(2 * i + ((pinzi and r % 2 == 1) and 1 or 0)) .. ":" .. r] = s
        end
      end
    end
    if any then
      local found = false
      for a = -2, 2 * W + 2 do
        local ok = true
        for key, s in pairs(pos) do
          local uu, r = key:match("^(%-?%d+):(%d+)$")
          if pos[(2 * a - tonumber(uu)) .. ":" .. r] ~= s then ok = false; break end
        end
        if ok then found = true; break end
      end
      total = total + 1
      if found == holds(R.mirror) then agree = agree + 1 end
    end
  end
  check(agree == total, "mirror symmetry agrees with a search over every axis", agree .. " of " .. total .. " charts")
end

-- 4. The warning on import: nearly symmetric designs only
do
  local nearly = diamond:gsub("%.%.aaaa%.%.%.", "..aaba...")
  local R = sym(nearly, true)
  check(#R.mirror.bad == 2, "one changed cell: it and its image differ", #R.mirror.bad .. " cells")
  warnings = {}
  M.checkdesignsymmetry("nearly", nearly, "pinzi")
  check(#warnings == 1 and warnings[1]:find("almost mirror%-symmetric") ~= nil
    and warnings[1]:find("row 4 column 4") ~= nil, "a nearly symmetric design is reported, with its cells")
  warnings = {}
  M.checkdesignsymmetry("diamond", diamond, "pinzi")
  check(#warnings == 0, "a symmetric design is not reported")
  warnings = {}
  M.checkdesignsymmetry("free", "a..b..a, .cc...., ....dd., b.....a", "square")
  check(#warnings == 0, "a design that is not meant to be symmetric is not reported")
end

-- 5. The counted runs of a row
do
  local vals = {0, 0, 1, 1, 1, 0, 2}
  local at = function(c) return vals[c + 1] end
  local runs, key = T.rowruns(#vals, at, false)
  local s = {}
  for _, r in ipairs(runs) do s[#s + 1] = r.y .. "x" .. r.n end
  check(table.concat(s, " ") == "0x2 1x3 0x1 2x1", "runs from the left edge", table.concat(s, " "))
  local runs2, key2 = T.rowruns(#vals, at, true)
  s = {}
  for _, r in ipairs(runs2) do s[#s + 1] = r.y .. "x" .. r.n end
  check(table.concat(s, " ") == "2x1 0x1 1x3 0x2", "runs from the right edge", table.concat(s, " "))
  local total = 0
  for _, r in ipairs(runs) do total = total + r.n end
  check(total == #vals and key ~= key2, "the runs add up to the width of the row")
end

-- 6. Cutting a chart into pages
do
  for _, case in ipairs({{70, 175, 11.3, 5.67, true}, {50, 70, 17, 17, false}, {9, 7, 17, 8.5, true},
                         {123, 301, 6, 3, true}, {60, 40, 17, 8.5, true}}) do
    local cols, rows, cw, ch, pinzi = table.unpack(case)
    local B = T.pageblocks(cols, rows, cw, ch, pinzi, 530, 760, 16, 10, 10)
    local seen, twice = {}, false
    local ordered = true
    for k, b in ipairs(B) do
      if k > 1 and b.r0 < B[k - 1].r0 then ordered = false end
      for r = b.r0, b.r0 + b.nr - 1 do
        for c = b.c0, b.c0 + b.nc - 1 do
          local key = c * rows + r
          if seen[key] then twice = true end
          seen[key] = true
        end
      end
    end
    local count = 0
    for _ in pairs(seen) do count = count + 1 end
    local aligned = true
    for _, b in ipairs(B) do
      if b.c0 % 5 ~= 0 and B[1].nc >= 10 then aligned = false end
      if b.r0 % 5 ~= 0 and B[1].nr >= 10 then aligned = false end
    end
    check(count == cols * rows and not twice and ordered and aligned,
      string.format("pages of a %d by %d chart: every cell once, rows from the weaver's end, cut at (half) counting lines", cols, rows),
      #B .. " pages, " .. B[1].nc .. " columns and " .. B[1].nr .. " rows on the first")
  end
end

-- 7. Design paper: one page where the cells can stay large enough, turned
-- to landscape when that suits the paper (A4 with 12 mm margins: a text
-- block of 527 by 774 bp)
do
  local mm = 72 / 25.4
  local function pp(cols, rows, pinzi, extra)
    local o = {cell = "6mm", mincell = "4mm", width = "527bp", height = "774bp",
               textwidth = "527bp", canturn = "true", orientation = "auto"}
    for k, v in pairs(extra or {}) do o[k] = v end
    return T.paperplan(o, cols, rows, pinzi, pinzi and 2 or 1, 10)
  end
  local P = pp(60, 40, true)
  check(P.landscape and #P.B == 1 and P.cw >= 4 * mm,
    "60 by 40 bricks: one landscape page", string.format("%d pages, cell %.1f mm", #P.B, P.cw / mm))
  local U = pp(60, 40, true, {canturn = "false"})
  check(not U.landscape and #U.B > 1, "inside a box the paper is never turned", #U.B .. " pages")
  local Q = pp(60, 40, true, {orientation = "portrait"})
  check(not Q.landscape, "paper orientation=portrait keeps it upright")
  local S = pp(50, 70, false)
  check(not S.landscape, "50 by 70 squared cells stay upright", #S.B .. " pages")
  local F = pp(25, 40, false)
  check(not F.landscape and #F.B == 1 and math.abs(F.cw - 6 * mm) < 0.01,
    "paper that fits at 6 mm keeps its cells", string.format("cell %.2f mm", F.cw / mm))
  local B1 = F.B[1]
  check(B1.nc == 25 and B1.nr == 40, "and all of it is on the page")
end

print("")
if failed > 0 then
  print(failed .. " of " .. n .. " loom-side checks failed")
  os.exit(1)
else
  print("all " .. n .. " loom-side checks passed")
end
