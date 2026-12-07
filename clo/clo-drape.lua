-- clo-drape.lua: drape of a woven cloth (layer 6), as in the Cusick drape
-- test: a circular specimen held between two discs and left to hang.
--
-- Copyright (C) 2026 the clo authors.
-- Licensed under AGPL-3.0-or-later OR LicenseRef-Commercial.
--
-- The cloth is a sheet that is
--   * inextensible along the warp and the weft (the grid lines keep their
--     length: constraints projected at every step),
--   * compliant in shear (springs on the diagonals with the shear rigidity
--     `shear`, N/m per radian),
--   * resistant to bending with the flexural rigidities B_warp and B_weft
--     (N m), given by Peirce's bending lengths: B = w g c^3, with w the mass
--     per unit area and c the bending length measured in a cantilever test.
-- The bending energy is (1/2) [B_warp (x_vv)^2 + B_weft (x_uu)^2] per unit
-- area, with u across the warp (along the weft) and v along the warp; for a
-- nearly inextensible sheet |x_vv| and |x_uu| are the curvatures along the
-- warp and the weft. Twisting rigidity is neglected.
-- The equilibrium under gravity is found by dynamic relaxation with
-- kinetic damping (Barnes): fictitious masses scaled to the stiffness of
-- each node, unit time step, velocities reset at each peak of the kinetic
-- energy; the inextensible grid lines are projected after every step.

local M = {}
local sqrt, abs, max, min, floor, pi = math.sqrt, math.abs, math.max, math.min, math.floor, math.pi
local G0 = 9.81

local function err(msg) error("clo: " .. msg, 0) end

-- mass per unit area of the finished cloth, g/m^2: ends per cm times the
-- linear density (tex, g/km), with take-up
function M.mass_per_area(cloth, take_up)
  take_up = take_up or 0.08
  local function mean_tex(list)
    local s = 0
    for _, yn in ipairs(list) do s = s + cloth.yarns[yn].tex end
    return s / #list
  end
  local fin = cloth.finishing
  local epc = cloth.epc / (1 - fin.shrink_width)
  local ppc = cloth.ppc / (1 - fin.shrink_length)
  -- ends per metre x g per metre of yarn = g per square metre
  return (epc * 100) * mean_tex(cloth.warp) * (1 + take_up) / 1000
       + (ppc * 100) * mean_tex(cloth.weft) * (1 + take_up) / 1000
end

-- flexural rigidity (N m) from a bending length (m) and a mass per area (g/m^2)
function M.rigidity(c_m, w_gsm)
  return (w_gsm / 1000) * G0 * c_m ^ 3
end

---------------------------------------------------------------------------
-- the relaxation
---------------------------------------------------------------------------
-- sheet: { n, x, y, z (arrays), fixed (bool array), mass (kg per node),
--          springs = { {i, j, k, rest} }, bend = { {i, j, k, B} } (stencils
--          j - i, i, i + j: the second difference centred on i),
--          h (grid step, m) }
local function relax(sh, o)
  local n = sh.n
  local x, y, z = sh.x, sh.y, sh.z
  local h = sh.h
  local fixed = sh.fixed
  -- stiffness per node (Gershgorin bound) of the soft terms, and the
  -- fictitious masses; the inextensible grid lines are constraints
  local S = {}
  for i = 1, n do S[i] = 0 end
  for _, s in ipairs(sh.springs) do
    S[s[1]] = S[s[1]] + 2 * s[3]
    S[s[2]] = S[s[2]] + 2 * s[3]
  end
  for _, b in ipairs(sh.bend) do
    local k = b[4] / (h * h)          -- B h^2 / h^4
    S[b[1]] = S[b[1]] + 4 * k
    S[b[2]] = S[b[2]] + 8 * k
    S[b[3]] = S[b[3]] + 4 * k
  end
  local smax = 0
  for i = 1, n do smax = max(smax, S[i]) end
  local Mf = {}
  for i = 1, n do Mf[i] = max(S[i], 1e-3 * smax, 1e-15) * (o.mass_factor or 1.0) end
  local vx, vy, vz, fx, fy, fz = {}, {}, {}, {}, {}, {}
  local ox, oy, oz = {}, {}, {}
  for i = 1, n do vx[i], vy[i], vz[i] = 0, 0, 0 end
  local weight = sh.mass * G0
  local ke_prev = 0
  local iters = o.iterations or 4000
  local proj = o.projections or 6
  local tol = (o.tolerance or 1e-7) * h
  local rigid = sh.rigid
  local it, moved, quiet = 0, math.huge, 0
  for step = 1, iters do
    it = step
    for i = 1, n do fx[i], fy[i], fz[i] = 0, 0, -weight end
    for _, s in ipairs(sh.springs) do
      local i, j, k, L0 = s[1], s[2], s[3], s[4]
      local dx, dy, dz = x[j] - x[i], y[j] - y[i], z[j] - z[i]
      local L = sqrt(dx * dx + dy * dy + dz * dz)
      if L > 0 then
        local f = k * (L - L0) / L
        fx[i], fy[i], fz[i] = fx[i] + f * dx, fy[i] + f * dy, fz[i] + f * dz
        fx[j], fy[j], fz[j] = fx[j] - f * dx, fy[j] - f * dy, fz[j] - f * dz
      end
    end
    for _, b in ipairs(sh.bend) do
      local a, c, d = b[1], b[2], b[3]
      local k = b[4] / (h * h)
      -- E = (k/2) |x_a - 2 x_c + x_d|^2
      local qx = k * (x[a] - 2 * x[c] + x[d])
      local qy = k * (y[a] - 2 * y[c] + y[d])
      local qz = k * (z[a] - 2 * z[c] + z[d])
      fx[a], fy[a], fz[a] = fx[a] - qx, fy[a] - qy, fz[a] - qz
      fx[d], fy[d], fz[d] = fx[d] - qx, fy[d] - qy, fz[d] - qz
      fx[c], fy[c], fz[c] = fx[c] + 2 * qx, fy[c] + 2 * qy, fz[c] + 2 * qz
    end
    for i = 1, n do
      ox[i], oy[i], oz[i] = x[i], y[i], z[i]
      if not fixed[i] then
        local m = Mf[i]
        vx[i], vy[i], vz[i] = vx[i] + fx[i] / m, vy[i] + fy[i] / m, vz[i] + fz[i] / m
        x[i], y[i], z[i] = x[i] + vx[i], y[i] + vy[i], z[i] + vz[i]
      end
    end
    -- inextensible warp and weft: project the grid lines to their length
    for _ = 1, proj do
      for _, r in ipairs(rigid) do
        local i, j, L0 = r[1], r[2], r[3]
        local wi, wj = fixed[i] and 0 or 1, fixed[j] and 0 or 1
        if wi + wj > 0 then
          local dx, dy, dz = x[j] - x[i], y[j] - y[i], z[j] - z[i]
          local L = sqrt(dx * dx + dy * dy + dz * dz)
          if L > 0 then
            local c = (L - L0) / (L * (wi + wj))
            x[i], y[i], z[i] = x[i] + wi * c * dx, y[i] + wi * c * dy, z[i] + wi * c * dz
            x[j], y[j], z[j] = x[j] - wj * c * dx, y[j] - wj * c * dy, z[j] - wj * c * dz
          end
        end
      end
    end
    local ke, dmax = 0, 0
    for i = 1, n do
      if not fixed[i] then
        vx[i], vy[i], vz[i] = x[i] - ox[i], y[i] - oy[i], z[i] - oz[i]
        local v2 = vx[i] * vx[i] + vy[i] * vy[i] + vz[i] * vz[i]
        ke = ke + Mf[i] * v2
        dmax = max(dmax, v2)
      end
    end
    moved = sqrt(dmax)
    if ke < ke_prev then
      -- kinetic damping: stop the motion at each peak of kinetic energy
      for i = 1, n do vx[i], vy[i], vz[i] = 0, 0, 0 end
      ke = 0
    end
    ke_prev = ke
    if moved < tol then quiet = quiet + 1 else quiet = 0 end
    if step > 100 and quiet > 20 then break end
  end
  return it, moved / h
end

-- a rectangular or circular sheet on a regular grid, u along the weft (x)
-- and v along the warp (y)
local function grid_sheet(o)
  local h = o.h
  local idx, sh = {}, { x = {}, y = {}, z = {}, fixed = {}, springs = {}, rigid = {}, bend = {}, h = h, n = 0 }
  for j = o.j0, o.j1 do
    for i = o.i0, o.i1 do
      local px, py = i * h, j * h
      if o.inside(px, py) then
        sh.n = sh.n + 1
        local id = sh.n
        idx[j * 100000 + i] = id
        sh.x[id], sh.y[id] = px, py
        sh.gi = sh.gi or {}
        sh.gj = sh.gj or {}
        sh.gi[id], sh.gj[id] = i, j
        sh.z[id] = o.z0 and o.z0(px, py, id) or 0
        sh.fixed[id] = o.fixed(px, py)
      end
    end
  end
  local function at(i, j) return idx[j * 100000 + i] end
  local ks = o.shear
  for j = o.j0, o.j1 do
    for i = o.i0, o.i1 do
      local a = at(i, j)
      if a then
        local r, u = at(i + 1, j), at(i, j + 1)
        if r then sh.rigid[#sh.rigid + 1] = { a, r, h } end
        if u then sh.rigid[#sh.rigid + 1] = { a, u, h } end
        local d1, d2 = at(i + 1, j + 1), at(i - 1, j + 1)
        if d1 then sh.springs[#sh.springs + 1] = { a, d1, ks, h * sqrt(2) } end
        if d2 then sh.springs[#sh.springs + 1] = { a, d2, ks, h * sqrt(2) } end
        local l, rr = at(i - 1, j), at(i + 1, j)
        if l and rr then sh.bend[#sh.bend + 1] = { l, a, rr, o.B_weft } end   -- curvature along u (weft)
        local dn, up = at(i, j - 1), at(i, j + 1)
        if dn and up then sh.bend[#sh.bend + 1] = { dn, a, up, o.B_warp } end -- curvature along v (warp)
      end
    end
  end
  sh.at = at
  return sh
end

---------------------------------------------------------------------------
-- Peirce's cantilever: a strip of overhang l bends under its own weight;
-- with l = 2c the chord from the edge to the tip falls at about 41.5
-- degrees (Peirce 1930). Used to check the model.
---------------------------------------------------------------------------
function M.cantilever(c_m, w_gsm, o)
  o = o or {}
  local l = (o.overhang or 2) * c_m
  local nseg = o.segments or 40
  local h = l / nseg
  local B = M.rigidity(c_m, w_gsm)
  local sh = grid_sheet({
    h = h, i0 = -3, i1 = 2, j0 = 0, j1 = nseg,
    inside = function() return true end,
    -- clamped: the first rows (v <= 0) on the platform
    fixed = function(_, py) return py <= 1e-12 end,
    shear = o.shear or 5,
    B_warp = B, B_weft = B,
  })
  -- the clamp also fixes the slope: one row behind the edge
  for id = 1, sh.n do if sh.y[id] < 0 then sh.fixed[id] = true end end
  -- the strip lies along v (y), overhang beyond y = 0; add a row behind
  local back = grid_sheet({
    h = h, i0 = -3, i1 = 2, j0 = -1, j1 = -1, inside = function() return true end,
    fixed = function() return true end, shear = 0, B_warp = 0, B_weft = 0 })
  -- merge the back row so that the first stencil fixes the slope
  local off = sh.n
  for id = 1, back.n do
    sh.n = sh.n + 1
    sh.x[sh.n], sh.y[sh.n], sh.z[sh.n], sh.fixed[sh.n] = back.x[id], back.y[id], back.z[id], true
  end
  for i = -3, 2 do
    local b, a0, a1 = off + (i + 4), sh.at(i, 0), sh.at(i, 1)
    if a0 and a1 then sh.bend[#sh.bend + 1] = { b, a0, a1, B } end
  end
  sh.mass = (w_gsm / 1000) * h * h
  local it, res = relax(sh, { iterations = o.iterations or 20000 })
  -- chord angle at the centre line
  local tip = sh.at(0, nseg)
  local ang = math.deg(math.atan(-sh.z[tip], sh.y[tip]))
  return ang, it, res
end

---------------------------------------------------------------------------
-- the Cusick drape test
---------------------------------------------------------------------------
-- o: specimen (m, diameter, default 0.30), support (m, 0.18), h (grid step,
-- m, default specimen/24), c_warp, c_weft (bending lengths, m), w (g/m^2),
-- shear (N/m per radian), seed, iterations
function M.cusick(o)
  local R = (o.specimen or 0.30) / 2
  local Rd = (o.support or 0.18) / 2
  if Rd >= R then err("the support disc must be smaller than the specimen") end
  local h = o.h or (2 * R / 24)
  local N = math.ceil(R / h)
  local Bw, Bf = M.rigidity(o.c_warp, o.w), M.rigidity(o.c_weft, o.w)
  local seed = o.seed or 1
  local function noise(id)
    local v = math.sin(id * 12.9898 + seed * 78.233) * 43758.5453
    return (v - floor(v)) - 0.5
  end
  local sh = grid_sheet({
    h = h, i0 = -N, i1 = N, j0 = -N, j1 = N,
    inside = function(px, py) return px * px + py * py <= R * R + 1e-12 end,
    fixed = function(px, py) return px * px + py * py <= Rd * Rd end,
    -- a small initial sag outside the disc, with a little noise, so that
    -- the folds can choose where to form
    z0 = function(px, py, id)
      local r = sqrt(px * px + py * py)
      if r <= Rd then return 0 end
      return -(r - Rd) * (0.02 + 0.01 * noise(id))
    end,
    shear = o.shear or 50, B_warp = Bw, B_weft = Bf,
  })
  sh.mass = (o.w / 1000) * h * h
  local it, res = relax(sh, { iterations = o.iterations or 6000 })
  -- drape coefficient: the shadow on the plane, by rasterising the cells
  local G = o.raster or 300
  local cover = {}
  local function cell_of(px) return floor((px + R) / (2 * R) * G) end
  local at = sh.at
  local function tri(a, b, c)
    local x1, y1, x2, y2, x3, y3 = sh.x[a], sh.y[a], sh.x[b], sh.y[b], sh.x[c], sh.y[c]
    local cx0, cx1 = max(0, cell_of(min(x1, x2, x3))), min(G - 1, cell_of(max(x1, x2, x3)))
    local cy0, cy1 = max(0, cell_of(min(y1, y2, y3))), min(G - 1, cell_of(max(y1, y2, y3)))
    local den = (y2 - y3) * (x1 - x3) + (x3 - x2) * (y1 - y3)
    if abs(den) < 1e-18 then return end
    for cy = cy0, cy1 do
      local py = -R + (cy + 0.5) * 2 * R / G
      for cx = cx0, cx1 do
        local px = -R + (cx + 0.5) * 2 * R / G
        local l1 = ((y2 - y3) * (px - x3) + (x3 - x2) * (py - y3)) / den
        local l2 = ((y3 - y1) * (px - x3) + (x1 - x3) * (py - y3)) / den
        if l1 >= 0 and l2 >= 0 and l1 + l2 <= 1 then cover[cy * G + cx] = true end
      end
    end
  end
  for j = -N, N - 1 do
    for i = -N, N - 1 do
      local a, b, c, d = at(i, j), at(i + 1, j), at(i + 1, j + 1), at(i, j + 1)
      if a and b and c then tri(a, b, c) end
      if a and c and d then tri(a, c, d) end
      if a and b and d and not c then tri(a, b, d) end
      if b and c and d and not a then tri(b, c, d) end
    end
  end
  local count = 0
  for _ in pairs(cover) do count = count + 1 end
  local cell = (2 * R / G) ^ 2
  local shadow = count * cell
  local disc = pi * Rd * Rd
  local spec = pi * R * R
  local dc = (shadow - disc) / (spec - disc)
  local result = { sheet = sh, R = R, Rd = Rd, h = h, N = N, drape_coefficient = dc, iterations = it,
                   residual = res, B_warp = Bw, B_weft = Bf }
  result.folds = M.folds(result)
  return result
end

-- save and load the shape (positions and grid indices)
function M.save(path, r)
  local f = assert(io.open(path, "w"))
  local sh = r.sheet
  local function arr(t)
    local o = {}
    for i = 1, sh.n do o[i] = string.format("%.6g", t[i]) end
    return "{" .. table.concat(o, ",") .. "}"
  end
  f:write(string.format("return {R=%.9g,Rd=%.9g,h=%.9g,N=%d,dc=%.9g,folds=%d,it=%d,res=%.6g,Bw=%.9g,Bf=%.9g,n=%d,\n",
    r.R, r.Rd, r.h, r.N, r.drape_coefficient, r.folds, r.iterations, r.residual, r.B_warp, r.B_weft, sh.n))
  f:write("x=", arr(sh.x), ",\ny=", arr(sh.y), ",\nz=", arr(sh.z), ",\ngi=", arr(sh.gi), ",\ngj=", arr(sh.gj), "}\n")
  f:close()
end

function M.load(path)
  local chunk = loadfile(path, "t", {})
  if not chunk then return nil end
  local ok, t = pcall(chunk)
  if not ok or type(t) ~= "table" then return nil end
  local sh = { n = t.n, x = t.x, y = t.y, z = t.z, gi = t.gi, gj = t.gj, h = t.h }
  local idx = {}
  for id = 1, t.n do idx[t.gj[id] * 100000 + t.gi[id]] = id end
  sh.at = function(i, j) return idx[j * 100000 + i] end
  local r = { sheet = sh, R = t.R, Rd = t.Rd, h = t.h, N = t.N, drape_coefficient = t.dc,
              iterations = t.it, residual = t.res, B_warp = t.Bw, B_weft = t.Bf }
  r.folds = M.folds(r)
  return r
end

-- default bending lengths (cm) by finishing: ILLUSTRATIVE values for a
-- woollen tweed, to be replaced by cantilever measurements (ASTM D1388)
M.default_bending_cm = { none = 3.0, washed = 2.8, waulking = 2.3, milling = 2.5 }

-- the number of folds (the nodes of the Cusick test): the lobes of the
-- outline of the shadow, counted as the maxima of the outer radius in 5
-- degree sectors that stand out by more than 1 % of the specimen radius
function M.folds(result)
  local sh = result.sheet
  local nb = 72
  local rad = {}
  for k = 1, nb do rad[k] = 0 end
  for id = 1, sh.n do
    local x, y = sh.x[id], sh.y[id]
    local a = math.atan(y, x)
    local k = floor((a + pi) / (2 * pi) * nb) % nb + 1
    rad[k] = max(rad[k], sqrt(x * x + y * y))
  end
  -- light smoothing over three sectors
  local sm = {}
  for k = 1, nb do
    sm[k] = (rad[(k - 2) % nb + 1] + 2 * rad[k] + rad[k % nb + 1]) / 4
  end
  local thr = 0.01 * result.R
  local lobes = 0
  for k = 1, nb do
    local v = sm[k]
    local is_max = true
    for d = 1, 2 do
      if sm[(k - 1 - d) % nb + 1] > v or sm[(k - 1 + d) % nb + 1] >= v then is_max = false end
    end
    if is_max then
      -- prominence: the lowest point on each side before a higher one
      local function low(dir)
        local m = v
        for d = 1, nb - 1 do
          local w = sm[(k - 1 + dir * d) % nb + 1]
          if w > v then break end
          m = min(m, w)
        end
        return m
      end
      if v - max(low(1), low(-1)) > thr then lobes = lobes + 1 end
    end
  end
  return lobes
end

return M
