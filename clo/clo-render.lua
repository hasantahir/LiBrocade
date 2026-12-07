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
-- PNG writer (8-bit RGB, zlib from LuaTeX)
---------------------------------------------------------------------------
local function u32(n)
  return string.char((n >> 24) & 255, (n >> 16) & 255, (n >> 8) & 255, n & 255)
end
local function chunk(t, data)
  return u32(#data) .. t .. data .. u32(zlib.crc32(zlib.crc32(0, t), data))
end
function M.write_png(path, w, h, rows)
  local f = assert(io.open(path, "wb"))
  f:write("\137PNG\r\n\26\n")
  f:write(chunk("IHDR", u32(w) .. u32(h) .. string.char(8, 2, 0, 0, 0)))
  local raw = {}
  for y = 1, h do raw[y] = "\0" .. rows[y] end
  f:write(chunk("IDAT", zlib.compress(table.concat(raw), 9)))
  f:write(chunk("IEND", ""))
  f:close()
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
  local bw = max(0.05, 0.9 / ppmm)
  local psi = y.psi * pi / 180
  local sp, cp = sin(psi), cos(psi)
  local q = arc * cp - dir * along * sp
  local a = dir * arc * sp + along * cp
  -- fibres are wavy and stray from the ideal helix (more so in woollen
  -- and hand-spun yarn): a smooth displacement across the fibre direction
  q = q + y.disorder * 2.2 * bw * (vnoise(prof.id + 61, a, q, 1.3) - 0.5)
  local k = floor(q / bw)
  -- visible fibre segments are short and irregular in woollen yarn
  local sl = 1.0 + 1.6 * hash3(prof.id + 9, k, 0) * (1 - 0.5 * y.disorder)
  local j = floor((a + (k % 11) * 0.29 * sl) / sl)
  local r1 = hash3(prof.id, k, j)
  local comps = y.components
  local col = comps[#comps].render
  for ci = 1, #comps do
    if r1 <= comps[ci].cum then col = comps[ci].render break end
  end
  local jit = 1 + (hash3(prof.id + 3, k, j) - 0.5) * 0.18 * texture
  local cr, cg, cb = col[1] * jit, col[2] * jit, col[3] * jit
  local m = 0.5 * felt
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
  local rid = 1 - 0.07 * texture * (0.5 + 0.5 * cos(2 * pi * q / pitch))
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
--    rgb), light_az, light_el (degrees), relief (0..1)
function M.render(cloth, o, path)
  local fin = cloth.finishing
  local felt = fin.felt or 0
  local ppmm = o.ppmm or 16
  local Wmm, Hmm = o.width_mm or 40, o.height_mm or 40
  local W, H = max(8, floor(Wmm * ppmm + 0.5)), max(8, floor(Hmm * ppmm + 0.5))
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
    local Y = Hmm - (py + 0.5) / ppmm
    while pa < P and yp[pa + 1] <= Y do pa = pa + 1 end
    while pa > 0 and yp[pa] > Y do pa = pa - 1 end
    local pb = pa + 1
    local ty_ = (Y - yp[pa]) / (yp[pb] - yp[pa])
    local st = smooth(min(max(ty_, 0), 1))
    local pn = (ty_ < 0.5) and pa or pb
    local n = 0
    local e0 = 0
    for px = 0, W - 1 do
      local X = (px + 0.5) / ppmm
      while e0 < E and xe[e0 + 1] <= X do e0 = e0 + 1 end
      local e1 = e0 + 1
      local sxx = (X - xe[e0]) / (xe[e1] - xe[e0])
      local en = (sxx < 0.5) and e0 or e1
      local ssx = smooth(min(max(sxx, 0), 1))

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

      local r, g, b = backing[1], backing[2], backing[3]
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

return M
