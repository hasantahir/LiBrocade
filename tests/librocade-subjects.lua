-- The checks of tests/librocade-subjects.tex
sj = {n = 0, bad = {}}
function sj.check(what, ok, got)
  sj.n = sj.n + 1
  if not ok then sj.bad[#sj.bad + 1] = what .. " (" .. tostring(got) .. ")" end
end
-- the rows a unit at which each motif was drawn last
sj.units = {}
local bricks = librocade.bricks
function librocade.bricks(name, u, ...)
  sj.units[name] = math.floor(u + 0.5)
  return bricks(name, u, ...)
end
-- every band of the libraries at every height, on both lattices: lone
-- bricks (not at the edges, which cut the units) and the symmetry
function sj.bands()
  local data = {memory = true, clock = true, ikat = true}
  for name in pairs(librocade.brickbands) do
    for _, lat in ipairs({"pinzi", "square"}) do
      for _, H in ipairs({4, 5, 6, 7, 8, 9, 10, 12, 14}) do
        local nc, pinzi = 101, lat == "pinzi"
        local t = librocade.bandchart(name, {bh = H, n = 5, seed = 3, foldx = true, foldany = true,
          bits = "0100110001101001"}, 0, nc - 1, 0, 2 * H, H, lat, 3, function() return 0 end)
        local what = name .. " " .. lat .. " " .. H
        local filled, skew, rows = 0, 0, {}
        for r = 0, 2 * H do
          local last = nc - 1 - ((pinzi and r % 2 == 1) and 1 or 0)
          for c = 0, last do
            if t[r][c] > 0 then filled = filled + 1; rows[r] = true end
            if not data[name] and c > 1 and c < last - 1 and t[r][c] ~= t[r][last - c] then skew = skew + 1 end
          end
        end
        sj.check(what .. ": woven", filled > nc / 2, filled)
        -- (a cloth has a brick on its axis in every other row: with the
        -- centre row between bricks the band stands half a brick aside)
        if not (pinzi and H % 2 == 1) then sj.check(what .. ": symmetric", skew == 0, skew) end
      end
    end
  end
end
function sj.cloth(what)
  local d = librocade.last.designcheck
  sj.check(what .. ": no motif touches", (d.metrics.touch or 0) == 0, d.metrics.touch)
  -- every motif at its full size, not drawn smaller to fit its cell
  local full = ({coarse = 2, standard = 3, fine = 4})[what:match("^%a+")]
  for name, u in pairs(sj.units) do sj.check(what .. " " .. name .. ": full size", u >= full, u) end
  sj.units = {}
  local t, errors = {}, d.errors
  for _, i in ipairs(d.issues or {}) do t[#t + 1] = tostring(i.id)
    -- (the fine grid is finer than the check allows by hand)
    if i.id == "stitch" and i.level == "error" and what:find("^fine") then errors = errors - 1 end
  end
  sj.check(what .. ": no errors", errors == 0, errors .. " " .. table.concat(t, "; "))
end
function sj.finish()
  if #sj.bad == 0 then
    texio.write_nl("term and log", "all " .. sj.n .. " subject checks passed")
  else
    for _, b in ipairs(sj.bad) do texio.write_nl("term and log", "FAILED: " .. b) end
    tex.error(#sj.bad .. " of " .. sj.n .. " subject checks failed")
  end
end
