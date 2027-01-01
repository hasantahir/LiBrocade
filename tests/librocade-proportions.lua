-- The checks of tests/librocade-proportions.tex
pc = {n = 0, bad = {}, ref = {}}
function pc.check(what, ok, got)
  pc.n = pc.n + 1
  if not ok then pc.bad[#pc.bad + 1] = what .. " (" .. tostring(got) .. ")" end
end
-- within a part of the size on the standard grid at medium density
function pc.near(what, v, r, tol)
  pc.check(what, math.abs(v / r - 1) <= tol, string.format("%.1f against %.1f mm", v, r))
end
-- the sizes of the last cloth in mm: its bands (2h+1 rows), pane, motifs
function pc.sizes(bandh)
  local m = librocade.last.designcheck.metrics
  local mm = m.stitchmm
  return {band = (2 * bandh + 1) * mm, pane = m.pane.H * mm, motif = m.height * m.pane.H * mm}
end
function pc.cloth(lat, k, bandh)
  local s = pc.sizes(bandh)
  local m = librocade.last.designcheck.metrics
  pc.ref[lat] = pc.ref[lat] or s
  local r = pc.ref[lat]
  texio.write_nl("term and log", string.format("SIZES %s: band %.1f pane %.1f motif %.1f mm",
    k, s.band, s.pane, s.motif))
  pc.near(k .. ": band", s.band, r.band, 0.08)
  pc.near(k .. ": pane", s.pane, r.pane, 0.08)
  pc.near(k .. ": motif", s.motif, r.motif, 0.10)
  pc.check(k .. ": no motif touches", (m.touch or 0) == 0, m.touch)
  pc.check(k .. ": not empty", not m.gap or m.gap < 1.45, m.gap)
end
-- how many bricks of pattern a row of the last cloth has, between columns
local function inrow(r)
  local L, n = librocade.last, 0
  for c = 6, L.nc - 7 do
    local k = L.grid[c * L.nr + r]
    if k and not L.isground[k] then n = n + 1 end
  end
  return n
end
-- the teeth along both edges of the pane: teeth rows tall from the line,
-- alike at the top and the bottom
function pc.teeth(what, teeth)
  local p = librocade.last.designcheck.metrics.pane
  for k = 1, teeth + 2 do
    local lo, hi = inrow(p.r0 + k), inrow(p.r0 + p.H - 1 - k)
    pc.check(what .. ": teeth, row " .. k, (lo > 0) == (k <= teeth + 1) and math.abs(lo - hi) <= 2, lo .. " and " .. hi)
  end
end
-- the chains of a belt stand at its ends
function pc.belt(what, row)
  local L = librocade.last
  for _, r in ipairs({row, L.nr - 1 - row}) do
    pc.check(what .. ": chain in row " .. r, inrow(r) > L.nc / 4, inrow(r))
  end
end
-- is there pattern at column c, row r of the last cloth?
local function pattern(c, r)
  local L = librocade.last
  local v = L.grid[c * L.nr + r]
  return v ~= nil and not L.isground[v]
end
-- the stitches of the last cloth between the selvedges that have no mirror
-- image: on bricks the odd rows lie half a brick to the right, so they have
-- a brick less, and the selvedges cut them half a brick apart
function pc.mirror(k)
  local L = librocade.last
  local n, first = 0, nil
  for r = 0, L.nr - 1 do
    local last = L.nc - 1 - ((L.lattice == "pinzi") and r % 2 or 0)
    local edge = (L.lattice == "pinzi") and 3 or 5
    for c = edge, last - edge do
      if pattern(c, r) ~= pattern(last - c, r) then n = n + 1; first = first or r end
    end
  end
  pc.check(k, n == 0, n .. " stitches, from row " .. tostring(first))
end
-- the first and last rows of pattern of a belt lie at its ends, alike
function pc.ends(k)
  local L = librocade.last
  local lo, hi
  for r = 0, L.nr - 1 do
    for c = 0, L.nc - 1 do
      if pattern(c, r) then lo = lo or r; hi = r; break end
    end
  end
  pc.check(k, lo and lo <= 4 and L.nr - 1 - hi == lo, tostring(lo) .. " and " .. tostring(hi and L.nr - 1 - hi))
end
function pc.finish()
  if #pc.bad == 0 then
    texio.write_nl("term and log", "all " .. pc.n .. " proportion checks passed")
  else
    for _, b in ipairs(pc.bad) do texio.write_nl("term and log", "FAILED: " .. b) end
    tex.error(#pc.bad .. " of " .. pc.n .. " proportion checks failed")
  end
end
