-- The checks of tests/librocade-brickmotifs.tex
bm = {n = 0, bad = {}}
function bm.check(what, ok, got)
  bm.n = bm.n + 1
  if not ok then bm.bad[#bm.bad + 1] = what .. " (" .. tostring(got) .. ")" end
end
local frontal = {ancestors = 1, person = 1, bird = 1, ox = 1, crab = 1, pine = 1, coconut = 1,
  human = 1, frog = 1, turtle = 1, banyan = 1, butterfly = 1, hill = 1, star = 1,
  saltire = 1, sapling = 1, sun = 1,
  spectrum = 1, bessel = 1, aircraft = 1, mast = 1, qpsk = 1, qam16 = 1, eye = 1, yagi = 1,
  dish = 1, satellite = 1, sync = 1, chip = 1, led = 1, loom = 1, patch = 1, patcharray = 1,
  bowtie = 1, lens = 1, metalens = 1, microscope = 1, ringres = 1, phc = 1, srr = 1, wafer = 1,
  litho = 1, ebeam = 1, patchgrid = 1, srrgrid = 1, zoneplate = 1, beam = 1, girl = 1}
-- the drawings themselves, at every size from two to eight rows a unit
function bm.drawings()
  local names = {}
  for k in pairs(librocade.brickmotifs) do names[#names + 1] = k end
  table.sort(names)
  bm.check("motifs", #names >= 92, #names)
  for _, k in ipairs(names) do
    for _, lat in ipairs({"pinzi", "square"}) do
      for u = 2, 8 do
        local w = lat == "pinzi" and ({1, 2, 3, 3, 4, 5, 5})[u - 1] or math.max(1, math.floor(0.6 * u + 0.5))
        local what = k .. " " .. lat .. " " .. u
        local cells, map = librocade.brickraster(k, u, w, lat == "pinzi"), {}
        local x0, x1, y0, y1 = 99, -99, 99, -99
        for _, q in ipairs(cells) do
          map[q[1] .. "," .. q[2]] = q[3]
          x0, x1 = math.min(x0, q[1]), math.max(x1, q[1])
          y0, y1 = math.min(y0, q[2]), math.max(y1, q[2])
        end
        local near = lat == "pinzi" and {{-2, 0}, {2, 0}, {-1, 1}, {1, 1}, {-1, -1}, {1, -1}}
          or {{-1, 0}, {1, 0}, {0, 1}, {0, -1}, {1, 1}, {1, -1}, {-1, 1}, {-1, -1}}
        local lone, skew, off = 0, 0, 0
        for _, q in ipairs(cells) do
          local n = 0
          for _, d in ipairs(near) do
            if map[(q[1] + d[1]) .. "," .. (q[2] + d[2])] then n = n + 1 end
          end
          if n == 0 then lone = lone + 1 end
          if frontal[k] and map[-q[1] .. "," .. q[2]] ~= q[3] then skew = skew + 1 end
          if lat == "pinzi" and (q[1] + q[2]) % 2 ~= 0 then off = off + 1 end
        end
        bm.check(what .. ": no lone bricks", lone == 0, lone)
        bm.check(what .. ": symmetric", skew == 0, skew)
        bm.check(what .. ": on the bricks", off == 0, off)
        bm.check(what .. ": full height", k == "hill" or k == "moon" or y1 - y0 >= 12 * u - 1, (y1 - y0) / u)
        bm.check(what .. ": size", math.max(-x0, x1, -y0, y1) <= 8.3 * u,
          x0 .. ".." .. x1 .. " " .. y0 .. ".." .. y1)
      end
    end
  end
end
-- a woven cloth: no errors of the design check
function bm.cloth(what)
  local m = librocade.last.designcheck.metrics
  bm.check(what .. ": no motif touches", (m.touch or 0) == 0, m.touch)
end
function bm.finish()
  if #bm.bad == 0 then
    texio.write_nl("term and log", "all " .. bm.n .. " brick motif checks passed")
  else
    for _, b in ipairs(bm.bad) do texio.write_nl("term and log", "FAILED: " .. b) end
    tex.error(#bm.bad .. " of " .. bm.n .. " brick motif checks failed")
  end
end
