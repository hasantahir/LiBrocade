-- clo-render.lua: thread-level raster simulation of woven wool cloth.
--
-- Part of clo (Scottish tweed and tartan simulation for LuaLaTeX).
-- Licensed under AGPL-3.0-or-later OR LicenseRef-Commercial.
--
-- Each end and pick is a yarn with its own diameter (irregular along its
-- length, with slubs), twist direction and angle, fibre colours, stray
-- fibres (hairiness) and flecks.  At every pixel the yarn on top is found
-- from the heights of warp and weft, interpolated between the crossings of
-- the draft; it is then shaded as a lit cylinder whose surface fibres
-- follow the twist helix.  Light is mixed in linear sRGB; pixels are
-- written as 8-bit sRGB in a PNG.  Finishing (waulking or milling) shrinks
-- the sett, flattens the relief, spreads the yarns and mixes their fibres
-- at the surface.

local C = require("clo-colour")
local D = require("clo-draft")
local core = require("weavecore")

local M = {}
local floor, ceil, sqrt, max, min, abs, sin, cos, asin, pi, log =
  math.floor, math.ceil, math.sqrt, math.max, math.min, math.abs, math.sin,
  math.cos, math.asin, math.pi, math.log

---------------------------------------------------------------------------
-- hashing and noise (deterministic, seedable)
---------------------------------------------------------------------------
local function hash3(a, b, c)
  local h = (a * 73856093 ~ b * 19349663 ~ c * 83492791) & 0xffffffff
  h = h ~ (h >> 15)
  h = (h * 0x2c1b3c6d) & 0xffffffff
  h = h ~ (h >> 12)
  h = (h * 0x297a2d39) & 0xffffffff
  h = h ~ (h >> 15)
  return h / 4294967296.0
end
M.hash3 = hash3

local function gauss(a, b, c)
  local u1 = max(hash3(a, b, c), 1e-12)
  local u2 = hash3(a + 7919, b + 104729, c + 1299709)
  return sqrt(-2 * log(u1)) * cos(2 * pi * u2)
end

local function smooth(t) return t * t * (3 - 2 * t) end

-- smooth value noise in [0, 1] on a lattice of the given cell size
local function vnoise(sd, x, y, cell)
  local fx, fy = x / cell, y / cell
  local ix, iy = floor(fx), floor(fy)
  local tx, ty = smooth(fx - ix), smooth(fy - iy)
  local a = hash3(sd, ix, iy)
  local b = hash3(sd, ix + 1, iy)
  local c = hash3(sd, ix, iy + 1)
  local d = hash3(sd, ix + 1, iy + 1)
  return (a + (b - a) * tx) * (1 - ty) + (c + (d - c) * tx) * ty
end
M.vnoise = vnoise

---------------------------------------------------------------------------
-- PNG writer (8-bit RGB; the encoder is in weavecore.lua)
---------------------------------------------------------------------------
function M.write_png(path, w, h, rows)
  local ok, msg = core.png_write(path, w, h, rows, 9)
  if not ok then error("clo: " .. msg, 0) end
end

---------------------------------------------------------------------------
-- one thread along its length: diameter, slubs, flecks, stray fibres
---------------------------------------------------------------------------
local KNOT1, KNOT2 = 10.0, 2.5     -- mm, two scales of irregularity
local HAIRCELL = 0.22              -- mm between possible stray fibres

local function thread_profile(y, id, length_mm, seed)
  local p = { yarn = y, id = id, seed = seed }
  p.k1, p.k2 = {}, {}
  for k = -1, ceil(length_mm / KNOT1) + 3 do p.k1[k] = gauss(seed, id, k) * y.diam_cv end
  for k = -1, ceil(length_mm / KNOT2) + 3 do p.k2[k] = gauss(seed + 5, id, k) * y.diam_cv * 0.5 end
  p.slubs = {}
  local rate = (y.slubs_per_m or 0) / 1000
  if rate > 0 then
    local cell = 1 / rate
    for k = -1, ceil(length_mm / cell) + 1 do
      if hash3(seed + 11, id, k) < 0.65 then
        p.slubs[#p.slubs + 1] = { c = (k + hash3(seed + 12, id, k)) * cell,
                                  hl = 3 + 6 * hash3(seed + 13, id, k),
                                  a = 0.35 + 0.55 * hash3(seed + 14, id, k) }
      end
    end
  end
  p.flecks = {}
  for fi, fl in ipairs(y.flecks or {}) do
    local cell = 1000 / max(fl.per_m, 1e-6)
    for k = -1, ceil(length_mm / cell) + 1 do
      if hash3(seed + 20 + fi, id, k) < 0.7 then
        p.flecks[#p.flecks + 1] = { c = (k + hash3(seed + 30 + fi, id, k)) * cell,
                                    u = (hash3(seed + 40 + fi, id, k) - 0.5) * 1.2,
                                    r = (0.25 + 0.35 * hash3(seed + 50 + fi, id, k)) * y.d,
                                    lin = fl.lin }
      end
    end
  end
  return p
end

local function radius_scale(p, a)
  local t = a / KNOT1
  local k = floor(t)
  local f = smooth(t - k)
  local v = (p.k1[k] or 0) * (1 - f) + (p.k1[k + 1] or 0) * f
  t = a / KNOT2
  k = floor(t)
  f = smooth(t - k)
  v = v + (p.k2[k] or 0) * (1 - f) + (p.k2[k + 1] or 0) * f
  for _, s in ipairs(p.slubs) do
    local dd = (a - s.c) / s.hl
    if dd > -1 and dd < 1 then v = v + s.a * (1 - dd * dd) end
  end
  return max(0.4, 1 + v)
end

-- colour of the surface fibre at a point of a yarn.  arc: distance across
-- the yarn surface from its axis (mm), along: position along the yarn
local function fibre_colour(prof, arc, along, u, hw, ppmm, texture, felt)
  local y = prof.yarn
  local dir = (y.direction == "S") and -1 or 1
  local bw = max(0.06, 1.15 / ppmm)
  local psi = y.psi * pi / 180
  local sp, cp = sin(psi), cos(psi)
  local q = arc * cp - dir * along * sp
  local a = dir * arc * sp + along * cp
  -- fibres are wavy and stray from the ideal helix (more so in woollen
  -- and hand-spun yarn): a smooth displacement across the fibre direction
  q = q + y.disorder * 2.2 * bw * (vnoise(prof.id + 61, a, q, 1.3) - 0.5)
  local qn = q / bw
  local k = floor(qn)
  local fpos = qn - k
  -- visible fibre segments are short and irregular in woollen yarn
  local sl = 1.0 + 1.6 * hash3(prof.id + 9, k, 0) * (1 - 0.5 * y.disorder)
  local j = floor((a + (k % 11) * 0.29 * sl) / sl)
  local r1 = hash3(prof.id, k, j)
  local comps = y.components
  local col = comps[#comps].render
  for ci = 1, #comps do
    if r1 <= comps[ci].cum then col = comps[ci].render break end
  end
  local jit = 1 + (hash3(prof.id + 3, k, j) - 0.5) * 0.20 * texture
  -- subtle cylindrical micro-shading across each individual fibre lock
  local lock_sh = 1 - 0.14 * texture * (2 * fpos - 1) ^ 2
  local cr, cg, cb = col[1] * jit * lock_sh, col[2] * jit * lock_sh, col[3] * jit * lock_sh
  local m = 0.28 * felt
  cr = cr + (y.lin[1] - cr) * m
  cg = cg + (y.lin[2] - cg) * m
  cb = cb + (y.lin[3] - cb) * m
  for _, f in ipairs(prof.flecks) do
    local da = along - f.c
    if da > -f.r and da < f.r then
      local du = (u - f.u) * hw
      if da * da + du * du < f.r * f.r then
        cr, cg, cb = f.lin[1], f.lin[2], f.lin[3]
        break
      end
    end
  end
  local pitch = max(0.12, 0.35 * y.d / sqrt(y.ply))
  local rid = 1 - 0.11 * texture * (0.5 + 0.5 * cos(2 * pi * q / pitch))
  return cr * rid, cg * rid, cb * rid, sp, cp, dir
end

-- stray fibres: does a hair of this thread cover a point at 'along', at
-- distance 'out' beyond the yarn edge on side 'side' (+1 or -1)?
-- returns coverage in [0, 1] and the hair colour
local function hair_at(prof, along, out, side, ppmm)
  local y = prof.yarn
  local hl = y.hair_length
  if out <= 0 or out > hl or y.hairiness <= 0 then return 0 end
  local c0, c1 = floor((along - hl) / HAIRCELL), floor((along + hl) / HAIRCELL)
  local best = 0
  local col
  local sid = (side > 0) and 1 or 2
  local lw = max(0.6 / ppmm, 0.02)
  for c = c0, c1 do
    if hash3(prof.id + 101, c, sid) < y.hairiness * 0.4 then
      local a0 = (c + hash3(prof.id + 102, c, sid)) * HAIRCELL
      local ang = (0.25 + 0.95 * hash3(prof.id + 103, c, sid))
      if hash3(prof.id + 104, c, sid) < 0.5 then ang = pi - ang end
      local len = hl * (0.35 + 0.65 * hash3(prof.id + 105, c, sid))
      local ca, sa = cos(ang), sin(ang)
      local da = along - a0
      local t = da * ca + out * sa
      if t > 0 and t < len then
        -- the hair curls: offset of its centre line grows with t^2
        local kappa = (hash3(prof.id + 107, c, sid) - 0.5) * 1.6 / hl
        local dist = abs(-da * sa + out * ca - kappa * t * t)
        local cov = (1 - dist / lw) * (1 - 0.7 * t / len)
        if cov > best then
          best = cov
          local r = hash3(prof.id + 106, c, sid)
          col = y.components[#y.components].render
          for _, cc in ipairs(y.components) do if r <= cc.cum then col = cc.render break end end
        end
      end
    end
  end
  if best <= 0 then return 0 end
  return min(best, 1) * 0.6, col
end

---------------------------------------------------------------------------
-- cloth renderer
---------------------------------------------------------------------------
-- cloth: { draft, warp = {yarn names}, weft = {yarn names}, yarns, epc, ppc,
--          finishing, loom (table with pick_cv) }
-- o: width_mm, height_mm, ppmm, view ("face" | "back"), seed, backing (linear
--    rgb), light_az, light_el (degrees), relief (0..1),
--    edge ("clean" | "pinked" | "fringed"), paper (linear rgb for mill card)

-- Signed distance (< 0 inside) to a tailor's pinked-edge rectangle [0,W] x [0,H]
local function pinked_sdf(x, y, Wmm, Hmm, tooth, depth)
  local function saw(t)
    local u = (t / tooth) % 1
    return (u < 0.5) and (2 * u) or (2 * (1 - u))
  end
  local dl = -(x - depth * saw(y))
  local dr = (x - Wmm) + depth * saw(y)
  local db = -(y - depth * saw(x))
  local dt = (y - Hmm) + depth * saw(x)
  return max(max(dl, dr), max(db, dt))
end

function M.render(cloth, o, path)
  local fin = cloth.finishing
  local felt = fin.felt or 0
  local ppmm = o.ppmm or 16
  local Wmm, Hmm = o.width_mm or 40, o.height_mm or 40
  local edge = (o.edge or "clean"):lower()
  local pad = (edge == "pinked") and 3.0 or ((edge == "fringed") and 4.2 or 0)
  local paper = o.paper or { 0.925, 0.895, 0.835 }   -- warm archival mill-book card (linear)
  local W = max(8, floor((Wmm + 2 * pad) * ppmm + 0.5))
  local H = max(8, floor((Hmm + 2 * pad) * ppmm + 0.5))
  local seed = o.seed or 1
  local back = (o.view == "back")
  local sx = 10 / cloth.epc * (1 - fin.shrink_width)
  local sy = 10 / cloth.ppc * (1 - fin.shrink_length)
  local spread = 1 + 0.35 * felt
  local relief = (o.relief or 1) * (1 - 0.6 * felt)
  local texture = 1 - 0.55 * felt
  local backing = o.backing or { 0.018, 0.017, 0.016 }

  local E = ceil(Wmm / sx) + 3
  local P = ceil(Hmm / sy) + 3
  local yarns = cloth.yarns
  local d = cloth.draft

  local xe, eprof = {}, {}
  for e = 0, E + 1 do
    local ee = back and (E - e + 1) or e
    xe[e] = (e - 1.5) * sx + 0.03 * sx * gauss(seed, 1, e)
    local yn = cloth.warp[(max(ee, 1) - 1) % #cloth.warp + 1]
    eprof[e] = thread_profile(yarns[yn], 100000 + e, Hmm + 20, seed)
  end
  local yp, pprof = {}, {}
  local cv = (cloth.loom and cloth.loom.pick_cv or 0.02) * (1 + (1 - (fin.uniformity or 1)) * 2)
  local ar, pos = 0, -1.5 * sy
  for p = 0, P + 1 do
    ar = 0.7 * ar + sqrt(1 - 0.49) * gauss(seed, 2, p)
    yp[p] = pos
    pos = pos + sy * max(0.5, 1 + cv * ar)
    local yn = cloth.weft[(max(p, 1) - 1) % #cloth.weft + 1]
    pprof[p] = thread_profile(yarns[yn], 200000 + p, Wmm + 20, seed)
  end
  local UP = {}
  for e = 0, E + 1 do
    UP[e] = {}
    local ee = back and (E - e + 1) or e
    for p = 0, P + 1 do
      local u = D.up(d, max(ee, 1), max(p, 1))
      if back then u = not u end
      UP[e][p] = u
    end
  end

  local az, el = (o.light_az or 135) * pi / 180, (o.light_el or 50) * pi / 180
  local Lx, Ly, Lz = cos(el) * cos(az), cos(el) * sin(az), sin(el)
  local Hx, Hy, Hz = Lx, Ly, Lz + 1
  local hn = sqrt(Hx * Hx + Hy * Hy + Hz * Hz)
  Hx, Hy, Hz = Hx / hn, Hy / hn, Hz / hn
  local amb, kd = 0.30, 0.78

  local function shade(prof, along, acr, hw, h, dh, vertical)
    local u = acr / hw
    if u > 0.999 then u = 0.999 elseif u < -0.999 then u = -0.999 end
    local zc = sqrt(1 - u * u)
    local na, nl, nz = u, -dh * relief * 0.6, zc
    local nn = sqrt(na * na + nl * nl + nz * nz)
    na, nl, nz = na / nn, nl / nn, nz / nn
    local nx, ny
    if vertical then nx, ny = na, nl else nx, ny = nl, -na end
    -- wrapped diffuse term: wool scatters light below its surface
    local diff = max(0, (nx * Lx + ny * Ly + nz * Lz + 0.45) / 1.45) / ((Lz + 0.45) / 1.45)
    local cr, cg, cb, sp, cp, dir = fibre_colour(prof, hw * asin(u), along, u, hw, ppmm, texture, felt)
    local ao = 0.58 + 0.42 * (0.5 + 0.5 * h * relief + 0.5 * (1 - relief))
    local light = (amb + kd * diff) * ao
    local tx, ty
    if vertical then tx, ty = dir * sp, cp else tx, ty = cp, -dir * sp end
    local th = tx * Hx + ty * Hy
    local spec = 0.02 * (max(0, 1 - th * th)) ^ 12 * ao
    return cr * light + spec, cg * light + spec, cb * light + spec
  end

  local rows, bytes = {}, {}
  local to_srgb = C.to_srgb
  local pa = 0
  for py = 0, H - 1 do
    local Y = (Hmm + pad) - (py + 0.5) / ppmm
    local Yc = min(max(Y, 0), Hmm)
    while pa < P and yp[pa + 1] <= Yc do pa = pa + 1 end
    while pa > 0 and yp[pa] > Yc do pa = pa - 1 end
    local pb = pa + 1
    local ty_ = (Yc - yp[pa]) / (yp[pb] - yp[pa])
    local st = smooth(min(max(ty_, 0), 1))
    local pn = (ty_ < 0.5) and pa or pb
    local n = 0
    local e0 = 0
    for px = 0, W - 1 do
      local X = (px + 0.5) / ppmm - pad
      local Xc = min(max(X, 0), Wmm)
      while e0 < E and xe[e0 + 1] <= Xc do e0 = e0 + 1 end
      while e0 > 0 and xe[e0] > Xc do e0 = e0 - 1 end
      local e1 = e0 + 1
      local sxx = (Xc - xe[e0]) / (xe[e1] - xe[e0])
      local en = (sxx < 0.5) and e0 or e1
      local ssx = smooth(min(max(sxx, 0), 1))

      local r, g, b = backing[1], backing[2], backing[3]

      -- Optional mill-book edges (pinked or fringed)
      local mask = 1.0
      local pr, pg, pb_col = paper[1], paper[2], paper[3]
      local is_fringe_zone = false
      if edge == "pinked" then
        local sd = pinked_sdf(X, Y, Wmm, Hmm, 3.0, 1.15)
        local sds = pinked_sdf(X - 0.65, Y + 0.75, Wmm, Hmm, 3.0, 1.15)
        local sh = (sds < 1.3) and (0.28 * (1 - max(sds, 0) / 1.3) ^ 1.6) or 0
        -- subtle linen paper grain
        local grain = 1 - 0.025 * (vnoise(seed + 91, X, Y, 0.35) - 0.5)
        pr, pg, pb_col = pr * grain * (1 - sh), pg * grain * (1 - sh), pb_col * grain * (1 - sh)
        if sd >= 0.6 / ppmm then
          mask = 0
        elseif sd > -0.6 / ppmm then
          mask = 0.5 - sd * ppmm / 1.2
        end
      elseif edge == "fringed" then
        local grain = 1 - 0.025 * (vnoise(seed + 91, X, Y, 0.35) - 0.5)
        local in_x = (X >= 0 and X <= Wmm)
        local in_y = (Y >= 0 and Y <= Hmm)
        local dx_s = max(max(-(X - 0.55), (X - 0.55) - Wmm), 0)
        local dy_s = max(max(-(Y + 0.65), (Y + 0.65) - Hmm), 0)
        local dsh = sqrt(dx_s * dx_s + dy_s * dy_s)
        local sh = (dsh < 1.4) and (0.24 * (1 - dsh / 1.4) ^ 1.6) or 0
        pr, pg, pb_col = pr * grain * (1 - sh), pg * grain * (1 - sh), pb_col * grain * (1 - sh)
        if not (in_x and in_y) then
          is_fringe_zone = true
          mask = 0
        end
      end

      if is_fringe_zone then
        r, g, b = pr, pg, pb_col
        -- Render frayed warp ends (top/bottom) or weft ends (left/right)
        local in_x = (X >= 0 and X <= Wmm)
        local in_y = (Y >= 0 and Y <= Hmm)
        if in_x and not in_y then
          local dist_out = (Y < 0) and -Y or (Y - Hmm)
          local wp = eprof[en]
          local wy = wp.yarn
          local flen = 2.3 + 1.4 * hash3(seed + 41, en, (Y < 0) and 1 or 2)
          if dist_out < flen then
            local wiggle = 0.24 * (dist_out / flen) * sin(dist_out * 1.9 + hash3(seed + 42, en, 3) * 6.28)
            local whw = 0.45 * wy.d * wy.flatten * (1 - 0.28 * (dist_out / flen))
            local wacr = (X - xe[en]) + wiggle
            local soft = 0.14 * whw + 0.5 / ppmm
            local cov = min(max((whw - abs(wacr)) / soft + 0.5, 0), 1)
            -- subtle shadow cast by each fringe strand
            local sh_acr = (X - 0.30 - xe[en]) + wiggle
            local sh_cov = min(max((whw - abs(sh_acr)) / (soft * 1.8) + 0.5, 0), 1) * 0.22
            r, g, b = r * (1 - sh_cov), g * (1 - sh_cov), b * (1 - sh_cov)
            if cov > 0 then
              local cr, cg, cb = shade(wp, Y, wacr, whw, 0.5, 0, true)
              r = r + (cr - r) * cov
              g = g + (cg - g) * cov
              b = b + (cb - b) * cov
            end
          end
        elseif in_y and not in_x then
          local dist_out = (X < 0) and -X or (X - Wmm)
          local fp = pprof[pn]
          local fy = fp.yarn
          local flen = 2.3 + 1.4 * hash3(seed + 43, pn, (X < 0) and 1 or 2)
          if dist_out < flen then
            local wiggle = 0.24 * (dist_out / flen) * sin(dist_out * 1.9 + hash3(seed + 44, pn, 3) * 6.28)
            local fhw = 0.45 * fy.d * fy.flatten * (1 - 0.28 * (dist_out / flen))
            local facr = (Y - yp[pn]) + wiggle
            local soft = 0.14 * fhw + 0.5 / ppmm
            local cov = min(max((fhw - abs(facr)) / soft + 0.5, 0), 1)
            local sh_acr = (Y + 0.30 - yp[pn]) + wiggle
            local sh_cov = min(max((fhw - abs(sh_acr)) / (soft * 1.8) + 0.5, 0), 1) * 0.22
            r, g, b = r * (1 - sh_cov), g * (1 - sh_cov), b * (1 - sh_cov)
            if cov > 0 then
              local cr, cg, cb = shade(fp, X, -facr, fhw, 0.5, 0, false)
              r = r + (cr - r) * cov
              g = g + (cg - g) * cov
              b = b + (cb - b) * cov
            end
          end
        end
      elseif mask == 0 then
        r, g, b = pr, pg, pb_col
      else
        local wp = eprof[en]
        local wy = wp.yarn
        local whw = 0.5 * wy.d * wy.flatten * spread * radius_scale(wp, Y)
        local wacr = X - xe[en]
        local in_w = abs(wacr) < whw + 0.5 / ppmm
        local hA = UP[en][pa] and 1 or -1
        local hB = UP[en][pb] and 1 or -1
        local hw_ = hA + (hB - hA) * st
        local dhw = (hB - hA) * 6 * st * (1 - st) / (yp[pb] - yp[pa]) * whw

        local fp = pprof[pn]
        local fy = fp.yarn
        local fhw = 0.5 * fy.d * fy.flatten * spread * radius_scale(fp, X)
        local facr = Y - yp[pn]
        local in_f = abs(facr) < fhw + 0.5 / ppmm
        local gA = UP[e0][pn] and -1 or 1
        local gB = UP[e1][pn] and -1 or 1
        local hf_ = gA + (gB - gA) * ssx
        local dhf = (gB - gA) * 6 * ssx * (1 - ssx) / (xe[e1] - xe[e0]) * fhw

        local top_w = false
        if in_w or in_f then
          top_w = in_w and (not in_f or hw_ >= hf_)
          local cr, cg, cb, cov
          if top_w then
            cr, cg, cb = shade(wp, Y, wacr, whw, hw_, dhw, true)
            local soft = 0.10 * whw * wy.hairiness + 0.5 / ppmm
            cov = min(max((whw - abs(wacr)) / soft + 0.5, 0), 1)
          else
            cr, cg, cb = shade(fp, X, -facr, fhw, hf_, dhf, false)
            local soft = 0.10 * fhw * fy.hairiness + 0.5 / ppmm
            cov = min(max((fhw - abs(facr)) / soft + 0.5, 0), 1)
          end
          local br, bg, bb = r, g, b
          if cov < 1 then
            if top_w and in_f and abs(facr) < fhw then
              br, bg, bb = shade(fp, X, -facr, fhw, hf_, dhf, false)
            elseif (not top_w) and in_w and abs(wacr) < whw then
              br, bg, bb = shade(wp, Y, wacr, whw, hw_, dhw, true)
            end
          end
          r = br + (cr - br) * cov
          g = bg + (cg - bg) * cov
          b = bb + (cb - bb) * cov
        end
        -- stray fibres of the nearest end and pick lie over whatever is below
        -- them, except over the yarn they belong to
        local hl = wy.hair_length
        local dw = abs(wacr) - whw
        if dw > 0 and dw < hl then
          local cov, col = hair_at(wp, Y, dw, wacr, ppmm)
          if cov > 0 then
            local s = 0.55 + 0.45 * (0.5 + 0.5 * hw_)
            r = r + (col[1] * s - r) * cov
            g = g + (col[2] * s - g) * cov
            b = b + (col[3] * s - b) * cov
          end
        end
        hl = fy.hair_length
        local df = abs(facr) - fhw
        if df > 0 and df < hl then
          local cov, col = hair_at(fp, X, df, facr, ppmm)
          if cov > 0 then
            local s = 0.55 + 0.45 * (0.5 + 0.5 * hf_)
            r = r + (col[1] * s - r) * cov
            g = g + (col[2] * s - g) * cov
            b = b + (col[3] * s - b) * cov
          end
        end
        -- short fibres fringing the yarn edges (a soft halo)
        do
          local fw = 0.28 * whw
          if dw > 0 and dw < fw then
            local a = wy.hairiness * (1 - dw / fw) * vnoise(wp.id, Y * 1.0, dw, 0.07) * 0.8
            r, g, b = r + (wy.lin[1] * 0.8 - r) * a, g + (wy.lin[2] * 0.8 - g) * a, b + (wy.lin[3] * 0.8 - b) * a
          end
          local ff = 0.28 * fhw
          if df > 0 and df < ff then
            local a = fy.hairiness * (1 - df / ff) * vnoise(fp.id, X * 1.0, df, 0.07) * 0.8
            r, g, b = r + (fy.lin[1] * 0.8 - r) * a, g + (fy.lin[2] * 0.8 - g) * a, b + (fy.lin[3] * 0.8 - b) * a
          end
        end
        if felt > 0 then
          local fz = vnoise(seed + 77, X, Y, 0.16)
          local fz2 = vnoise(seed + 78, X, Y, 0.9)
          local m = felt * 0.45 * fz * (0.5 + 0.5 * fz2)
          local mr = 0.5 * (wy.lin[1] + fy.lin[1]) * 0.85
          local mg = 0.5 * (wy.lin[2] + fy.lin[2]) * 0.85
          local mb = 0.5 * (wy.lin[3] + fy.lin[3]) * 0.85
          r, g, b = r + (mr - r) * m, g + (mg - g) * m, b + (mb - b) * m
        end
        if mask < 1 then
          r = pr + (r - pr) * mask
          g = pg + (g - pg) * mask
          b = pb_col + (b - pb_col) * mask
        end
      end
      n = n + 1
      bytes[n] = string.char(floor(to_srgb(r) * 255 + 0.5), floor(to_srgb(g) * 255 + 0.5),
                             floor(to_srgb(b) * 255 + 0.5))
    end
    rows[py + 1] = table.concat(bytes, "", 1, n)
  end
  M.write_png(path, W, H, rows)
  return { width_px = W, height_px = H, ends = E, picks = P, sx = sx, sy = sy }
end

---------------------------------------------------------------------------
-- a single yarn lying horizontally over the backing, for close-ups
---------------------------------------------------------------------------
function M.render_yarn(y, o, path)
  local ppmm = o.ppmm or 40
  local Wmm = o.length_mm or 20
  local Hmm = o.height_mm or (1.6 * y.d + 2 * y.hair_length)
  local W, H = floor(Wmm * ppmm + 0.5), floor(Hmm * ppmm + 0.5)
  local prof = thread_profile(y, 7, Wmm + 20, o.seed or 1)
  local rows, bytes = {}, {}
  local to_srgb = C.to_srgb
  local backing = o.backing or { 0.018, 0.017, 0.016 }
  local el = 50 * pi / 180
  local az = 135 * pi / 180
  local Lx, Ly, Lz = cos(el) * cos(az), cos(el) * sin(az), sin(el)
  for py = 0, H - 1 do
    local Y = Hmm / 2 - (py + 0.5) / ppmm
    local n = 0
    for px = 0, W - 1 do
      local X = (px + 0.5) / ppmm
      local hw = 0.5 * y.d * radius_scale(prof, X)
      local r, g, b = backing[1], backing[2], backing[3]
      local dy = abs(Y)
      if dy < hw + 0.5 / ppmm then
        local u = min(max(-Y / hw, -0.999), 0.999)
        local zc = sqrt(1 - u * u)
        local diff = max(0, -u * Ly + zc * Lz) / Lz
        local cr, cg, cb = fibre_colour(prof, hw * asin(u), X, u, hw, ppmm, 1, 0)
        local light = 0.30 + 0.78 * diff
        cr, cg, cb = cr * light, cg * light, cb * light
        local cov = min(max((hw - dy) * ppmm + 0.5, 0), 1)
        r, g, b = r + (cr - r) * cov, g + (cg - g) * cov, b + (cb - b) * cov
      end
      local out = dy - hw
      if out > 0 then
        local cov, col = hair_at(prof, X, out, -Y, ppmm)
        if cov > 0 then
          r, g, b = r + (col[1] * 0.85 - r) * cov, g + (col[2] * 0.85 - g) * cov, b + (col[3] * 0.85 - b) * cov
        end
      end
      n = n + 1
      bytes[n] = string.char(floor(to_srgb(r) * 255 + 0.5), floor(to_srgb(g) * 255 + 0.5),
                             floor(to_srgb(b) * 255 + 0.5))
    end
    rows[py + 1] = table.concat(bytes, "", 1, n)
  end
  M.write_png(path, W, H, rows)
  return { width_px = W, height_px = H }
end

---------------------------------------------------------------------------
-- Four-scale progression strip:
--   [1] Carded fibre locks   ->  [2] Macro spun yarn (helix and stray hairs)
--   ->  [3] Thread-level weave ->  [4] Distance view (optical fusion)
---------------------------------------------------------------------------
function M.render_scale_strip(cloth, yarn, o, path)
  o = o or {}
  local W = floor(o.width_px or 1200)
  local H = floor(o.height_px or 260)
  local seed = o.seed or 7
  local gap = floor(o.gap_px or 8)
  local PW = floor((W - 3 * gap) / 4)
  W = 4 * PW + 3 * gap
  local paper = o.paper or { 0.925, 0.895, 0.835 }
  local dark_bed = { 0.024, 0.021, 0.019 }
  local to_srgb = C.to_srgb

  -- Linear framebuffer [py][px] as flat arrays Rbuf, Gbuf, Bbuf (1-indexed)
  local Npix = W * H
  local Rb, Gb, Bb = {}, {}, {}
  for i = 1, Npix do Rb[i], Gb[i], Bb[i] = paper[1], paper[2], paper[3] end

  local function set_px(px, py, r, g, b)
    if px >= 0 and px < W and py >= 0 and py < H then
      local idx = py * W + px + 1
      Rb[idx], Gb[idx], Bb[idx] = r, g, b
    end
  end
  local function blend_px(px, py, r, g, b, a)
    if px >= 0 and px < W and py >= 0 and py < H and a > 0 then
      local idx = py * W + px + 1
      Rb[idx] = Rb[idx] + (r - Rb[idx]) * a
      Gb[idx] = Gb[idx] + (g - Gb[idx]) * a
      Bb[idx] = Bb[idx] + (b - Bb[idx]) * a
    end
  end

  -- Sample component fibre colour from yarn (true vivid fleece colour)
  local comps = yarn.components
  local function sample_comp(u)
    for ci = 1, #comps do
      if u <= comps[ci].cum then return comps[ci].lin end
    end
    return comps[#comps].lin
  end

  -- ---- PANEL 1: Raw Carded Wool Fleece Locks (x in [0, PW-1]) ----
  for py = 0, H - 1 do
    for px = 0, PW - 1 do
      local g = 1 + 0.12 * (vnoise(seed + 1, px, py, 14) - 0.5)
      set_px(px, py, dark_bed[1] * g, dark_bed[2] * g, dark_bed[3] * g)
    end
  end
  -- Lay down 420 overlapping wavy wool fibres in exact recipe proportions
  local nfib = 420
  for k = 1, nfib do
    local col = sample_comp((k - 0.5) / nfib)
    local x0 = (hash3(seed + 10, k, 1) - 0.15) * PW * 1.3
    local y0 = (hash3(seed + 11, k, 2) - 0.15) * H * 1.3
    local ang = (hash3(seed + 12, k, 3) - 0.5) * 1.15 - 0.25
    local len = PW * (0.45 + 0.55 * hash3(seed + 13, k, 4))
    local amp = 4.0 + 11.0 * hash3(seed + 14, k, 5)
    local freq = (0.045 + 0.065 * hash3(seed + 15, k, 6))
    local phase = hash3(seed + 16, k, 7) * 6.283
    local rad = 1.6 + 1.5 * hash3(seed + 17, k, 8)
    local depth_shade = 0.45 + 0.65 * (k / nfib)
    local ca, sa = cos(ang), sin(ang)
    local steps = ceil(len * 1.2)
    for s = 0, steps do
      local t = (s / steps) * len
      local wv = amp * sin(t * freq + phase)
      local cx = x0 + t * ca - wv * sa
      local cy = y0 + t * sa + wv * ca
      local ix0, ix1 = floor(cx - rad - 1), ceil(cx + rad + 1)
      local iy0, iy1 = floor(cy - rad - 1), ceil(cy + rad + 1)
      if ix1 >= 0 and ix0 < PW and iy1 >= 0 and iy0 < H then
        for py = max(0, iy0), min(H - 1, iy1) do
          local dy = py - cy
          for px = max(0, ix0), min(PW - 1, ix1) do
            local dx = px - cx
            local d2 = dx * dx + dy * dy
            if d2 < (rad + 0.7) * (rad + 0.7) then
              local d = sqrt(d2)
              local cov = min(max(rad + 0.5 - d, 0), 1)
              -- cylindrical wool highlight along strand cross-section
              local rim = max(0, 1 - (d / (rad + 0.1)) ^ 2)
              local lit = depth_shade * (0.55 + 0.55 * sqrt(rim))
              blend_px(px, py, col[1] * lit, col[2] * lit, col[3] * lit, cov * 0.92)
            end
          end
        end
      end
    end
  end

  -- ---- PANEL 2: Macro Spun Yarns (x in [x2, x2 + PW - 1]) ----
  local x2 = PW + gap
  -- Show up to 2 yarns (warp + weft if distinct) laid diagonally/horizontally at macro zoom
  local weft_y = cloth.yarns[cloth.weft[1]]
  local ylist = (weft_y and weft_y.name ~= yarn.name) and { yarn, weft_y } or { yarn, yarn }
  local macro_ppmm = H / (3.1 * yarn.d + 2.4 * yarn.hair_length)
  local Wmm2 = PW / macro_ppmm
  local Hmm2 = H / macro_ppmm
  local profs2 = {
    thread_profile(ylist[1], 701, Wmm2 + 20, seed + 1),
    thread_profile(ylist[2], 702, Wmm2 + 20, seed + 2),
  }
  local yc2 = { Hmm2 * 0.69, Hmm2 * 0.31 }
  local el2, az2 = 48 * pi / 180, 132 * pi / 180
  local Ly2, Lz2 = cos(el2) * sin(az2), sin(el2)
  for py = 0, H - 1 do
    local Y = Hmm2 - (py + 0.5) / macro_ppmm
    for px = 0, PW - 1 do
      local X = (px + 0.5) / macro_ppmm
      local r, g, b = dark_bed[1], dark_bed[2], dark_bed[3]
      for yi = 1, 2 do
        local yobj = ylist[yi]
        local prof = profs2[yi]
        local dy = Y - yc2[yi]
        local hw = 0.5 * yobj.d * radius_scale(prof, X)
        if abs(dy) < hw + 0.5 / macro_ppmm then
          local u = min(max(-dy / hw, -0.999), 0.999)
          local zc = sqrt(1 - u * u)
          local diff = max(0, (-u * Ly2 + zc * Lz2 + 0.4) / 1.4) / ((Lz2 + 0.4) / 1.4)
          local cr, cg, cb = fibre_colour(prof, hw * asin(u), X, u, hw, macro_ppmm, 1.0, 0)
          local light = 0.28 + 0.82 * diff
          local cov = min(max((hw - abs(dy)) * macro_ppmm + 0.5, 0), 1)
          r = r + (cr * light - r) * cov
          g = g + (cg * light - g) * cov
          b = b + (cb * light - b) * cov
        end
        local out = abs(dy) - hw
        if out > 0 and out < yobj.hair_length then
          local cov, col = hair_at(prof, X, out, -dy, macro_ppmm)
          if cov > 0 then
            r = r + (col[1] * 0.9 - r) * cov
            g = g + (col[2] * 0.9 - g) * cov
            b = b + (col[3] * 0.9 - b) * cov
          end
        end
      end
      set_px(x2 + px, py, r, g, b)
    end
  end

  -- Helper to render a cloth sub-panel directly into a temporary linear buffer
  local function render_cloth_block(Wmm, Hmm, pw, ph, sd, with_hairs)
    local fin = cloth.finishing
    local felt = fin.felt or 0
    local ppmm = pw / Wmm
    local sx = 10 / cloth.epc * (1 - fin.shrink_width)
    local sy = 10 / cloth.ppc * (1 - fin.shrink_length)
    local spread = 1 + 0.35 * felt
    local relief = 1 - 0.5 * felt
    local texture = 1 - 0.35 * felt
    local E = ceil(Wmm / sx) + 3
    local P = ceil(Hmm / sy) + 3
    local yarns, d = cloth.yarns, cloth.draft
    local xe, eprof, yp, pprof = {}, {}, {}, {}
    for e = 0, E + 1 do
      xe[e] = (e - 1.5) * sx + 0.03 * sx * gauss(sd, 1, e)
      eprof[e] = thread_profile(yarns[cloth.warp[(max(e, 1) - 1) % #cloth.warp + 1]], 100000 + e, Hmm + 20, sd)
    end
    local cv = (cloth.loom and cloth.loom.pick_cv or 0.02) * (1 + (1 - (fin.uniformity or 1)) * 2)
    local ar, pos = 0, -1.5 * sy
    for p = 0, P + 1 do
      ar = 0.7 * ar + sqrt(1 - 0.49) * gauss(sd, 2, p)
      yp[p] = pos
      pos = pos + sy * max(0.5, 1 + cv * ar)
      pprof[p] = thread_profile(yarns[cloth.weft[(max(p, 1) - 1) % #cloth.weft + 1]], 200000 + p, Wmm + 20, sd)
    end
    local UP = {}
    for e = 0, E + 1 do
      UP[e] = {}
      for p = 0, P + 1 do UP[e][p] = D.up(d, max(e, 1), max(p, 1)) end
    end
    local az, el = 135 * pi / 180, 48 * pi / 180
    local Lx, Ly, Lz = cos(el) * cos(az), cos(el) * sin(az), sin(el)
    local function sh(prof, along, acr, hw, h, dh, vertical)
      local u = min(max(acr / hw, -0.999), 0.999)
      local zc = sqrt(1 - u * u)
      local na, nl, nz = u, -dh * relief * 0.6, zc
      local nn = sqrt(na * na + nl * nl + nz * nz)
      na, nl, nz = na / nn, nl / nn, nz / nn
      local nx, ny = vertical and na or nl, vertical and nl or -na
      local diff = max(0, (nx * Lx + ny * Ly + nz * Lz + 0.45) / 1.45) / ((Lz + 0.45) / 1.45)
      local cr, cg, cb = fibre_colour(prof, hw * asin(u), along, u, hw, ppmm, texture, felt)
      local ao = 0.58 + 0.42 * (0.5 + 0.5 * h * relief + 0.5 * (1 - relief))
      local light = (0.30 + 0.78 * diff) * ao
      return cr * light, cg * light, cb * light
    end
    local br, bg, bb = {}, {}, {}
    local pa = 0
    for py = 0, ph - 1 do
      local Y = Hmm - (py + 0.5) / ppmm
      while pa < P and yp[pa + 1] <= Y do pa = pa + 1 end
      while pa > 0 and yp[pa] > Y do pa = pa - 1 end
      local pb = pa + 1
      local ty_ = (Y - yp[pa]) / (yp[pb] - yp[pa])
      local st = smooth(min(max(ty_, 0), 1))
      local pn = (ty_ < 0.5) and pa or pb
      local e0 = 0
      for px = 0, pw - 1 do
        local X = (px + 0.5) / ppmm
        while e0 < E and xe[e0 + 1] <= X do e0 = e0 + 1 end
        local e1 = e0 + 1
        local sxx = (X - xe[e0]) / (xe[e1] - xe[e0])
        local en = (sxx < 0.5) and e0 or e1
        local ssx = smooth(min(max(sxx, 0), 1))
        local wp, fp = eprof[en], pprof[pn]
        local wy, fy = wp.yarn, fp.yarn
        local whw = 0.5 * wy.d * wy.flatten * spread * radius_scale(wp, Y)
        local fhw = 0.5 * fy.d * fy.flatten * spread * radius_scale(fp, X)
        local wacr, facr = X - xe[en], Y - yp[pn]
        local in_w, in_f = abs(wacr) < whw + 0.5 / ppmm, abs(facr) < fhw + 0.5 / ppmm
        local hA, hB = UP[en][pa] and 1 or -1, UP[en][pb] and 1 or -1
        local hw_ = hA + (hB - hA) * st
        local dhw = (hB - hA) * 6 * st * (1 - st) / (yp[pb] - yp[pa]) * whw
        local gA, gB = UP[e0][pn] and -1 or 1, UP[e1][pn] and -1 or 1
        local hf_ = gA + (gB - gA) * ssx
        local dhf = (gB - gA) * 6 * ssx * (1 - ssx) / (xe[e1] - xe[e0]) * fhw
        local r, g, b = 0.018, 0.017, 0.016
        if in_w or in_f then
          local top_w = in_w and (not in_f or hw_ >= hf_)
          if top_w then r, g, b = sh(wp, Y, wacr, whw, hw_, dhw, true)
          else r, g, b = sh(fp, X, -facr, fhw, hf_, dhf, false) end
        end
        if with_hairs then
          local wout = abs(wacr) - whw
          if wout > 0 and wout < wy.hair_length then
            local cov, col = hair_at(wp, Y, wout, wacr, ppmm)
            if cov > 0 then
              r = r + (col[1] * 0.90 - r) * cov
              g = g + (col[2] * 0.90 - g) * cov
              b = b + (col[3] * 0.90 - b) * cov
            end
          end
          local fout = abs(facr) - fhw
          if fout > 0 and fout < fy.hair_length then
            local cov, col = hair_at(fp, X, fout, -facr, ppmm)
            if cov > 0 then
              r = r + (col[1] * 0.90 - r) * cov
              g = g + (col[2] * 0.90 - g) * cov
              b = b + (col[3] * 0.90 - b) * cov
            end
          end
        end
        if felt > 0 then
          local m = felt * 0.25 * vnoise(sd + 77, X, Y, 0.16)
          r = r + (0.5 * (wy.lin[1] + fy.lin[1]) * 0.85 - r) * m
          g = g + (0.5 * (wy.lin[2] + fy.lin[2]) * 0.85 - g) * m
          b = b + (0.5 * (wy.lin[3] + fy.lin[3]) * 0.85 - b) * m
        end
        local idx = py * pw + px + 1
        br[idx], bg[idx], bb[idx] = r, g, b
      end
    end
    return br, bg, bb
  end

  -- ---- PANEL 3: Macro Thread-Level Twill (12 mm wide, fibre locks + stray hairs) ----
  local x3 = 2 * (PW + gap)
  local Wmm3 = o.macro_mm or 12
  local Hmm3 = Wmm3 * (H / PW)
  local r3, g3, b3 = render_cloth_block(Wmm3, Hmm3, PW, H, seed + 3, true)
  for py = 0, H - 1 do
    for px = 0, PW - 1 do
      local idx = py * PW + px + 1
      set_px(x3 + px, py, r3[idx], g3[idx], b3[idx])
    end
  end

  -- ---- PANEL 4: Distance View (~2 m Optical Fusion, 76 mm wide + PSF) ----
  local x4 = 3 * (PW + gap)
  local Wmm4 = o.distance_mm or 76
  local Hmm4 = Wmm4 * (H / PW)
  local r4, g4, b4 = render_cloth_block(Wmm4, Hmm4, PW, H, seed + 4, false)
  -- Separable 5-tap Gaussian optical PSF (simulates human retina fusion at ~2 m)
  local ker = { 0.0625, 0.25, 0.375, 0.25, 0.0625 }
  local tr, tg, tb = {}, {}, {}
  for py = 0, H - 1 do
    for px = 0, PW - 1 do
      local sr, sg, sb = 0, 0, 0
      for k = -2, 2 do
        local qx = min(max(px + k, 0), PW - 1)
        local w = ker[k + 3]
        local idx = py * PW + qx + 1
        sr, sg, sb = sr + w * r4[idx], sg + w * g4[idx], sb + w * b4[idx]
      end
      local idx = py * PW + px + 1
      tr[idx], tg[idx], tb[idx] = sr, sg, sb
    end
  end
  for py = 0, H - 1 do
    for px = 0, PW - 1 do
      local sr, sg, sb = 0, 0, 0
      for k = -2, 2 do
        local qy = min(max(py + k, 0), H - 1)
        local w = ker[k + 3]
        local idx = qy * PW + px + 1
        sr, sg, sb = sr + w * tr[idx], sg + w * tg[idx], sb + w * tb[idx]
      end
      set_px(x4 + px, py, sr, sg, sb)
    end
  end

  -- Write PNG
  local rows, bytes = {}, {}
  for py = 0, H - 1 do
    local n = 0
    for px = 0, W - 1 do
      local idx = py * W + px + 1
      n = n + 1
      bytes[n] = string.char(floor(to_srgb(Rb[idx]) * 255 + 0.5),
                             floor(to_srgb(Gb[idx]) * 255 + 0.5),
                             floor(to_srgb(Bb[idx]) * 255 + 0.5))
    end
    rows[py + 1] = table.concat(bytes, "", 1, n)
  end
  M.write_png(path, W, H, rows)
  return { width_px = W, height_px = H }
end

return M
