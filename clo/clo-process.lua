-- clo-process.lua: the processes between fleece and finished cloth, by
-- hand and by machine: weaving and finishing (waulking or mill fulling),
-- and the yarn quantities they need.
--
-- Part of clo (Scottish tweed and tartan simulation for LuaLaTeX).
-- Licensed under AGPL-3.0-or-later OR LicenseRef-Commercial.
--
-- Waulking (Gaelic luadh) is the hand finishing of tweed: the wet cloth
-- is thumped rhythmically on a board by a team of women singing waulking
-- songs (orain luaidh), which shrinks, thickens and softens it.  Mills
-- full (mill) the cloth by machine.  Both shrink the cloth and felt its
-- surface.
--
-- ALL NUMERICAL DEFAULTS HERE ARE ILLUSTRATIVE.  Shrinkage, felting and
-- take-up depend on the wool, the yarn, the sett and the finishing time;
-- measure them on a woven sample (mark 10 cm squares before finishing).

local M = {}
local max = math.max

local function err(msg) error("clo: " .. msg, 0) end

M.finishing = {
  none = { label = "loom state (unfinished)", shrink_width = 0, shrink_length = 0,
           felt = 0, uniformity = 1 },
  washed = { label = "washed (scoured, not fulled)", shrink_width = 0.04,
             shrink_length = 0.03, felt = 0.1, uniformity = 1 },
  waulking = { label = "waulked by hand (luadh)", shrink_width = 0.12,
               shrink_length = 0.06, felt = 0.45, uniformity = 0.85 },
  milling = { label = "milled (machine fulling)", shrink_width = 0.10,
              shrink_length = 0.08, felt = 0.40, uniformity = 0.97 },
}

-- o: process (none, washed, waulking, milling), shrink-width, shrink-length,
-- felt (0..1); explicit values override the process defaults
function M.make_finishing(o)
  local name = o.finishing or "none"
  local f = M.finishing[name] or err("unknown finishing '" .. name .. "' (none, washed, waulking, milling)")
  local r = { process = name, label = f.label,
              shrink_width = tonumber(o["shrink-width"]) or f.shrink_width,
              shrink_length = tonumber(o["shrink-length"]) or f.shrink_length,
              felt = tonumber(o.felt) or f.felt,
              uniformity = tonumber(o.uniformity) or f.uniformity }
  if r.shrink_width < 0 or r.shrink_width >= 0.6 or r.shrink_length < 0 or r.shrink_length >= 0.6 then
    err("shrinkage must lie between 0 and 0.6 (a fraction, e.g. 0.12 for 12 percent)")
  end
  if r.felt < 0 or r.felt > 1 then err("felt must lie between 0 and 1") end
  return r
end

-- Yarn needed for a woven length of finished cloth.
-- cloth: { ends, ppc (as woven), width_cm (in the reed), warp (list of
-- yarn names, one per end of the repeat), weft (list per pick), yarns,
-- finishing }
-- o: length_m (finished), take_up_warp, take_up_weft (crimp, fractions),
-- loom_waste_m (warp length lost at the loom)
function M.quantities(cloth, o)
  o = o or {}
  local Lf = o.length_m or 1
  local tw, tf = o.take_up_warp or 0.08, o.take_up_weft or 0.08
  local waste = o.loom_waste_m or 0.7
  local fin = cloth.finishing
  local woven_len = Lf / (1 - fin.shrink_length)            -- m of cloth off the loom
  local warp_len = woven_len * (1 + tw) + waste             -- m of each warp end
  local picks = woven_len * 100 * cloth.ppc
  local weft_len_per_pick = cloth.width_cm / 100 * (1 + tf) -- m
  local grams, metres = {}, {}
  local function add(y, m)
    metres[y] = (metres[y] or 0) + m
  end
  for e = 1, cloth.ends do add(cloth.warp[(e - 1) % #cloth.warp + 1], warp_len) end
  -- weft colour order repeats along the picks
  local nrep = #cloth.weft
  local per = {}
  for _, y in ipairs(cloth.weft) do per[y] = (per[y] or 0) + 1 end
  for y, n in pairs(per) do add(y, picks * n / nrep * weft_len_per_pick) end
  local total = 0
  for y, m in pairs(metres) do
    local yy = cloth.yarns[y]
    grams[y] = m * yy.tex / 1000
    total = total + grams[y]
  end
  return { metres = metres, grams = grams, total_g = total, woven_len = woven_len,
           warp_len = warp_len, picks = picks,
           finished_width_cm = cloth.width_cm * (1 - fin.shrink_width),
           assumptions = { take_up_warp = tw, take_up_weft = tf, loom_waste_m = waste } }
end

return M
