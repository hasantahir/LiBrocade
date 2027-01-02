-- librocade.lua — Procedural Li brocade weaving engine for LuaTeX.
-- Copyright (C) 2026 Hasan T Abbas, 符桂英 (Guiying (Sarah) Fu), 王芳 (Wang Fang) and 杨美娇 (Yang Meijiao)
-- SPDX-License-Identifier: AGPL-3.0-or-later OR LicenseRef-Commercial
-- Dual-licensed under GNU AGPLv3+ or a Commercial License (see COMMERCIAL-LICENSE.md).

-- librocade.lua: woven rendering for the librocade LaTeX package.
--
-- Loaded by librocade.sty under LuaLaTeX.
-- While a loom region is open, every TikZ path is captured instead of
-- drawn, and stitch shaders write their stitches directly. When the
-- region closes, the paths are woven onto a grid of stitches in drawing
-- order. A stitch is <stitch> warp ends by <stitch> picks; vertices snap
-- to stitch centres, every line is a whole number of stitches wide, and
-- dash lengths are whole stitches.
--
-- The loom model (version 1.2):
--  * the warp: every warp end runs from the lower edge of its strip to
--    the upper edge and keeps its colour, dye tone and ikat slip; warp
--    stripes and selvedges are coloured warp ends, seen in warp-faced
--    plain weave where each end is up (every other pick), and the fringe
--    is made of the same ends;
--  * the pattern: contiguous stitches of one colour along the float
--    direction form one float of supplementary yarn, bound down by a
--    ground end at least every <max float> stitches, the binding points
--    staggered as in a twill, satin or tabby;
--  * the light: the floats are arched yarns, highest midway between their
--    binding points, and the ground is lit by a small path tracer;
--  * the weavability screening, an estimate: colours and bobbin passes
--    per pick, distinct pattern sheds with their binding points (the
--    pattern rods a weaver might set up), floats and binding points.
-- The warp may be packed closer than the picks (warp aspect < 1), as in
-- warp-faced cloth: the design is counted on the square grid of ends
-- and picks and drawn with columns <aspect> times as wide as rows.

librocade = librocade or {}
local M = librocade

local floor, ceil, abs, sqrt = math.floor, math.ceil, math.abs, math.sqrt
local min, max = math.min, math.max
local PT_PER_CM = 72.27 / 2.54
local BP_PER_CM = 72 / 2.54
local EPS = 1e-6
-- the open loom regions (innermost last) and the current one
local stack = {}
local state = nil
-- the shader being evaluated (for slip), see M.shade
local shctx = nil

------------------------------------------------------------------------
-- Capture
------------------------------------------------------------------------
local function macro(name) return token.get_macro(name) or "" end

local function cm(s)
  local v = tonumber((s:gsub("pt", "")))
  return (v or 0) / PT_PER_CM
end

local function parse_rgb(s)
  local t = {}
  for v in s:gmatch("[^,%s]+") do t[#t + 1] = tonumber(v) end
  return {t[1] or 0, t[2] or 0, t[3] or 0}
end

local function rgbkey(c)
  return string.format("%.4f %.4f %.4f", c[1], c[2], c[3])
end

local function bezier(pts, x1, y1, x2, y2, x3, y3)
  local x0, y0 = pts[#pts][1], pts[#pts][2]
  for i = 1, 16 do
    local t = i / 16
    local s = 1 - t
    pts[#pts + 1] = {
      s * s * s * x0 + 3 * s * s * t * x1 + 3 * s * t * t * x2 + t * t * t * x3,
      s * s * s * y0 + 3 * s * s * t * y1 + 3 * s * t * t * y2 + t * t * t * y3 }
  end
end

-- true for a closed subpath of four points whose sides are horizontal
-- or vertical (TikZ draws "rectangle" this way)
local function axis_rect(s)
  local p, n = s.pts, #s.pts
  if n == 5 and abs(p[1][1] - p[5][1]) < 1e-6 and abs(p[1][2] - p[5][2]) < 1e-6 then
    n = 4
  end
  if n ~= 4 or not s.closed then return false end
  for i = 1, 4 do
    local a, b = p[i], p[i % 4 + 1]
    if abs(a[1] - b[1]) > 1e-6 and abs(a[2] - b[2]) > 1e-6 then return false end
  end
  return true
end

-- pgf soft path (coordinates in pt) -> list of subpaths in cm. A moveto
-- that is not followed by any segment paints nothing and is dropped.
local function parse_path(text)
  local subs, cur, ca, cb, corner = {}, nil, nil, nil, nil
  for name, a, b in text:gmatch("pgfsyssoftpath@(%a+)token%s*{([^}]*)}%s*{([^}]*)}") do
    local x, y = cm(a), cm(b)
    if name == "moveto" then
      if cur and #cur.pts == 1 and subs[#subs] == cur then
        cur.pts[1] = {x, y}
      else
        cur = {pts = {{x, y}}, closed = false}
        subs[#subs + 1] = cur
      end
    elseif name == "lineto" and cur then
      cur.pts[#cur.pts + 1] = {x, y}
    elseif name == "curvetosupporta" then
      ca = {x, y}
    elseif name == "curvetosupportb" then
      cb = {x, y}
    elseif name == "curveto" and cur and ca and cb then
      bezier(cur.pts, ca[1], ca[2], cb[1], cb[2], x, y)
    elseif name == "closepath" and cur then
      cur.closed = true
    elseif name == "rectcorner" then
      corner = {x, y}
    elseif name == "rectsize" and corner then
      local x0, y0 = corner[1], corner[2]
      subs[#subs + 1] = {pts = {{x0, y0}, {x0 + x, y0}, {x0 + x, y0 + y}, {x0, y0 + y}},
                         closed = true, rect = true}
      cur = nil
    end
  end
  local out = {}
  for _, s in ipairs(subs) do
    if s.rect or #s.pts > 1 then
      if not s.rect and axis_rect(s) then s.rect = true end
      out[#out + 1] = s
    end
  end
  return out
end

-- Open a region (cm, in the coordinates of the design, before the warp
-- aspect). pitch = thread width (cm); stitch = threads per stitch;
-- grounds = list of rgb triples woven as plain ground (a cell whose
-- colour is within 0.002 of one of them), not as pattern stitches.
-- opts: aspect (warp spacing / pick spacing), warpseed, panes = {ya, yb}
-- (the central strip, when the cloth is sewn from three strips), seam
-- (rgb of the seam thread), shadow (smooth rendering: capture only).
-- Row offset in stitch units: 0 on a square grid, 0.5 on odd rows of a
-- pinzi (running-bond staggered brick) lattice.
local function roff(lat, r)
  return (lat == "pinzi") and (0.5 * (r % 2)) or 0
end

function M.begin(x0, y0, x1, y1, pitch, stitch, grounds, opts)
  opts = opts or {}
  stitch = max(1, floor((stitch or 1) + 0.5))
  local S = {x0 = x0, y0 = y0, x1 = x1, y1 = y1, p = pitch, b = stitch,
             P = pitch * stitch, grounds = grounds or {}, prims = {},
             aspect = opts.aspect or 1, warpseed = floor(opts.warpseed or 1), trim = opts.trim,
             panes = opts.panes, seam = opts.seam, shadow = opts.shadow,
             selvedge = tonumber(opts.selvedge) or 0,
             weft = opts.weft, twist = opts.twist or "S", detail = opts.detail or 0,
             twiststyle = opts.twiststyle or "ply",
             twistangle = tonumber(opts.twistangle) or 32,
             plies = max(2, min(4, floor(tonumber(opts.plies) or 2))),
             pagescale = opts.pagescale or 1,
             lattice = opts.lattice or "square",
             grounddir = opts.grounddir or "parallel",
             finish = opts.finish or "matte",
             fibres = opts.fibres or false,
             fibredensity = tonumber(opts.fibredensity) or 1,
             gridthreads = opts.gridthreads or "1",
             fringestyle = opts.fringestyle or "classic",
             fringebend = tonumber(opts.fringebend) or 2,
             stripes = {}, strands = {}, cords = {}}
  -- the transformation of the region (pgf's current transformation: the
  -- warp aspect and any scaling, rotation or shift of the picture, pic or
  -- scope): the captured paths are brought back to the coordinates of the
  -- design, and the woven cloth is drawn in them under the same matrix
  local m = opts.cm or {1, 0, 0, 1, 0, 0}
  S.cm = m
  local det = m[1] * m[4] - m[2] * m[3]
  if abs(det) < 1e-9 then det = 1 end
  S.inv = {m[4] / det, -m[2] / det, -m[3] / det, m[1] / det}
  S.cmx, S.cmy = m[5] / PT_PER_CM, m[6] / PT_PER_CM
  S.uscale = sqrt(abs(det) / S.aspect)
  stack[#stack + 1] = S
  state = S
end

local function pop()
  local S = table.remove(stack)
  state = stack[#stack]
  return S
end

-- Measuring (version 3.6). A motif, a separator or the edge rows of a
-- pane can be drawn into a scratch region that shares the transformation
-- and the stitches of the open loom but weaves nothing into the cloth: the
-- loom weaves it on its own (M.fitraster), to see which stitches it would
-- take. The figure pane fits its motifs to their cells with it (M.fitbegin).
function M.measurebegin()
  local S = state
  if not S then return end
  local T = {prims = {}, stripes = {}, strands = {}, cords = {}, inv = S.inv,
             cmx = S.cmx, cmy = S.cmy, uscale = S.uscale, aspect = S.aspect,
             x0 = S.x0, y0 = S.y0, x1 = S.x1, y1 = S.y1, P = S.P, p = S.p, b = S.b,
             lattice = S.lattice, grounds = S.grounds, cm = S.cm, trim = S.trim, measuring = true}
  stack[#stack + 1] = T
  state = T
end
-- the result of the last fit: the unit, line weight and shift of each
-- motif (by key), the separators moved or left out, and, for the design
-- check, the unit of the pane and the smallest unit given
local fitres, fitseps = {}, {}
local fitlast = nil
local fitaxis = 0      -- the axis of the pane (cm): a shift dx is towards it
-- u, w, dy, dx of the motif key in the cell whose axis is at x (cm): its
-- unit, line weight, shift up (rows) and shift right (stitches)
function M.fitfor(key, x)
  local r = fitres[key]
  if not r then return end
  local sg = (x and abs(x - fitaxis) > 1e-6) and ((x < fitaxis) and 1 or -1) or 0
  tex.sprint(r[1] .. "," .. r[2] .. "," .. r[3] .. "," .. (sg * r[4]))
end
-- the place of the separator after cell i (cm): moved by the fit, or x;
-- "none" where the fit left it out
function M.fitsep(i, x)
  local v = fitseps[floor(i + 0.5)]
  if v == false then tex.sprint("none") return end
  tex.sprint(string.format("%.5f", v or x))
end

-- A warp stripe: the warp ends of the stitch column at x (cm), from ya to
-- yb, take the colours of <pattern> in turn (a list of rgb triples or
-- false for the ground), so {A} is a solid stripe, {A, false} a dotted
-- one and {A, B} alternates A and B from pick to pick.
function M.warpstripe(x, ya, yb, pattern)
  local S = state
  if not S or S.shadow then return end
  S.stripes[#S.stripes + 1] = {
    c = floor((x - S.x0) / S.P + (S.trim and 0.02 or 1e-6)),
    r0 = max(0, floor((ya - S.y0) / S.P + 0.5)),
    r1 = floor((yb - S.y0) / S.P + 0.5) - 1,
    pat = pattern}
end

-- A strand of the fringe: the warp ends of the column at x (cm) leave the
-- cloth at height y and hang <len> cm up (dir = 1) or down (-1), swaying
-- by <sway> cm; width in cm. Drawn by M.finish in the colour of the warp.
function M.strand(x, y, dir, len, sway, width, axis)
  local S = state
  if not S or S.shadow then return end
  S.strands[#S.strands + 1] = {x = x, y = y, dir = dir, len = len,
                               sway = sway, width = width,
                               axis = axis or "v"}
end

-- A two-tone twined heading cord (双色辫子边) across the cloth edge.
-- orient = "h" (horizontal cord at y = pos from x = a to b) or
--          "v" (vertical cord at x = pos from y = a to b); colA, colB rgb triples.
function M.twinedcord(pos, a, b, orient, colA, colB)
  local S = state
  if not S or S.shadow then return end
  S.cords[#S.cords + 1] = {pos = pos, a = a, b = b, orient = orient or "h",
                           colA = colA, colB = colB}
end

-- A figure placed in the region: its name, class, category and creator
-- (for \lijson), and its provenance (version 3.5): its relation to its
-- source, the source and whose guidance informed it.
function M.figureinfo(name, class, category, creator, relation, source, guidance, liname)
  local S = state
  if not S or S.shadow then return end
  S.figures = S.figures or {}
  S.figures[#S.figures + 1] = {name = name, class = class, category = category,
                               creator = creator, relation = relation or "",
                               source = source or "", guidance = guidance or "",
                               liname = liname or ""}
end
-- the figures of the last cloth, each once, in the order of first use
-- the kind of provenance, in plain words, for the exported files
local PROVKIND = {transcription = "transcribed", abstraction = "documented",
  ["geometric rule"] = "generated", ["new composition"] = "new design"}
local function distinctfigures(Lc)
  local out, seen = {}, {}
  for _, fg in ipairs((Lc and Lc.figures) or {}) do
    if fg.name and not seen[fg.name] then seen[fg.name] = true; out[#out + 1] = fg end
  end
  return out
end
M.distinctfigures = distinctfigures

-- A motif given stitch by stitch (\LiChart in a figure): <rows> as written,
-- separated by commas or white space, from top to bottom; <lattice> the
-- lattice it was charted for ("" for any); <centre> the axis of the
-- figure in cm ({x, y}); <flip> -1 for a figure turned to face the other
-- way; <cols> the rgb triples of the colours a, b, c and d.
function M.chartmotif(rows, lattice, centre, flip, cols)
  if not state or not centre then return end
  local list = {}
  for row in rows:gmatch("[^,%s]+") do list[#list + 1] = row end
  state.prims[#state.prims + 1] = {kind = "chart", rows = list, lattice = lattice or "",
    centre = centre, flip = flip or 1, cols = cols or {}}
end

-- >>> brick motifs
------------------------------------------------------------------------
-- Motifs drawn for bricks (version 4)
------------------------------------------------------------------------
-- A motif is a list of shapes in units, about 15 units wide and tall, as
-- the other figures are; a unit is u rows (2, 3 and 4 on the three grids).
-- The loom takes the bricks (or stitches) whose centres lie in a shape,
-- counted from the axis of the motif, which stands on a brick. So the
-- steps of its slopes are regular, a frontal motif is the mirror image of
-- itself to the brick, and a line is as many bricks wide all along. The
-- shapes are weighed for each size, not scaled: a line is one, two or
-- three bricks wide at two, three and four rows a unit.
--   Colours: 1 to 4 are \fA to \fD, 0 is the ground. Later shapes lie on
-- top of the earlier ones.
local brickmotifs = {}
M.brickmotifs = brickmotifs

-- the shapes of a motif at u rows a unit: a list of {test, colour}, the
-- tests in rows from the axis. w: bricks a line (stitches on squares)
local function brickshapes(name, u, w, pinzi)
  local list, sym = {}, false
  local ox, oy, kx, ky = 0, 0, 1, 1
  local function size(v) return floor(v * u + 0.5) end
  local function cols(v) return floor((v + ox) * kx * u + 0.5) end
  local function rows(v) return floor((v + oy) * ky * u + 0.5) end
  local function add(f, c) list[#list + 1] = {f, c or 1, sym} end
  local D = {u = u}
  -- a frontal motif: the left half is the mirror image of the right one
  -- (on = false: no longer, for the shapes that follow; "both": also the
  -- lower half that of the upper one)
  function D.frontal(on) sym = (on == nil) or on end
  -- the shapes that follow are moved by (x, y) and stretched by sx and sy
  function D.at(x, y, sx, sy) ox, oy, kx, ky = x or 0, y or 0, sx or 1, sy or 1 end
  function D.loz(x, y, r, c, ry)
    local X, Y = cols(x), rows(y)
    local a, b = max(1, size(r)) + 0.01, max(1, size(ry or r)) + 0.01
    -- (the centre on a brick, so that the tips are single bricks)
    if pinzi and (X + Y) % 2 == 1 then
      if X % 2 == 0 then Y = Y + 1 else X = X + 1 end
    end
    add(function(px, py) return abs(px - X) / a + abs(py - Y) / b <= 1 end, c)
  end
  -- one brick, or a small diamond from four rows a unit
  function D.dot(x, y, c) D.loz(x, y, (u >= 4 and 2 or u >= 7 and 4 or 0.5) / u, c) end
  function D.rect(x0, y0, x1, y1, c)
    local a, b, e, f = cols(x0), rows(y0), cols(x1), rows(y1)
    add(function(px, py) return px >= a and px <= e and py >= b and py <= f end, c)
  end
  function D.poly(p, c)
    local q = {}
    for i = 1, #p, 2 do q[#q + 1] = {cols(p[i]), rows(p[i + 1])} end
    add(function(px, py)
      -- inside, or on the outline
      local inside = false
      for i = 1, #q do
        local A, B = q[i], q[i % #q + 1]
        local dx, dy = B[1] - A[1], B[2] - A[2]
        local len = sqrt(dx * dx + dy * dy)
        if len > 0 then
          local t = ((px - A[1]) * dx + (py - A[2]) * dy) / len
          if t > -0.1 and t < len + 0.1
             and abs((px - A[1]) * dy - (py - A[2]) * dx) / len < 0.1 then return true end
        end
        if (A[2] > py) ~= (B[2] > py)
           and px < A[1] + (py - A[2]) * dx / dy then inside = not inside end
      end
      return inside
    end, c)
  end
  -- a line along the corners p; less: so many bricks thinner
  function D.line(p, c, less)
    local n = max(1, w - (less or 0))
    local a = pinzi and n or n / 2
    local b = pinzi and ({0.51, 1.01, 2.01})[min(n, 3)] or n / 2
    if pinzi and n > 3 then b = n - 1 + 0.01 end
    for i = 1, #p - 3, 2 do
      local x0, y0, x1, y1 = cols(p[i]), rows(p[i + 1]), cols(p[i + 2]), rows(p[i + 3])
      if y0 > y1 then x0, y0, x1, y1 = x1, y1, x0, y0 end
      -- a line midway between bricks goes outwards, on both sides alike;
      -- one on the axis is as wide to the left as to the right
      local onaxis = p[i] == 0 and p[i + 2] == 0
      local s = onaxis and 0 or 0.2
      local half = onaxis and (pinzi and a + 0.01 or floor(a) + 0.51) or a
      if abs(y1 - y0) * 2 >= abs(x1 - x0) and y1 > y0 then
        local g = (x1 - x0) / (y1 - y0)
        add(function(px, py)
          local e = (n > 1) and floor(b) or 0
          if py < y0 - e or py > y1 + e then return false end
          local yy = max(y0, min(y1, py))
          return abs(px - s - (x0 + g * (yy - y0))) < half
        end, c)
      else
        if x0 > x1 then x0, y0, x1, y1 = x1, y1, x0, y0 end
        local g = (x1 > x0) and (y1 - y0) / (x1 - x0) or 0
        add(function(px, py)
          local e = a - 0.5
          if px < x0 - e or px > x1 + e then return false end
          local xx = max(x0, min(x1, px))
          return abs(py - (pinzi and 0 or 0.2) - (y0 + g * (xx - x0))) < b
        end, c)
      end
    end
  end
  -- an eight-sided ring, and the whole of it: its slanting sides have a
  -- slope of 1, the others are straight
  local function corners(x, y, r)
    local R, X, Y = size(r), cols(x), rows(y)
    if pinzi and (X + Y) % 2 == 1 then X = X + 1 end
    local e = floor(0.42 * R + 0.5)
    if (R + e) % 2 == 1 then e = e + 1 end
    return {X + R, Y + e, X + e, Y + R, X - e, Y + R, X - R, Y + e,
            X - R, Y - e, X - e, Y - R, X + e, Y - R, X + R, Y - e, X + R, Y + e}
  end
  local function inrows(f, p, ...)
    local o = {ox, oy, kx, ky}
    ox, oy, kx, ky = 0, 0, 1 / u, 1 / u
    f(p, ...)
    ox, oy, kx, ky = o[1], o[2], o[3], o[4]
  end
  function D.ring(x, y, r, c, less) inrows(D.line, corners(x, y, r), c, less) end
  function D.oct(x, y, r, c)
    local p = corners(x, y, r)
    p[#p] = nil; p[#p] = nil
    inrows(D.poly, p, c)
  end
  -- the nearest even number of rows: elements so far apart look alike
  function D.even(v) return 2 * floor(v * u / 2 + 0.5) / u end
  -- a round disc
  function D.disc(x, y, r, c)
    local X, Y, R = cols(x), rows(y), r * u
    add(function(px, py) return (px - X) ^ 2 + (py - Y) ^ 2 <= R * R + 0.01 end, c)
  end
  -- a shape by its formula: f of the offsets in rows gives the colour
  function D.formula(f) add(f, 0) end
  brickmotifs[name](D)
  return list
end

-- the stitches of a motif: cells[dx .. "," .. dy] would do, but the loom
-- asks in rows: a function of the offsets from the axis (half bricks or
-- stitches across, rows up), kept for each name, unit, width and lattice
local brickcache = {}
local function brickraster(name, u, w, pinzi)
  local key = name .. "|" .. u .. "|" .. w .. (pinzi and "|p" or "|s")
  if brickcache[key] then return brickcache[key] end
  local list = brickshapes(name, u, w, pinzi)
  local R = 9 * u
  local cells = {}
  local function at(x, y) local r = cells[y]; return r and r[x] end
  for y = -R, R do
    cells[y] = {}
    for x = -R, R do
      if not pinzi or (x + y) % 2 == 0 then
        for i = #list, 1, -1 do
          local sym = list[i][3]
          local hit = list[i][1](sym and abs(x) or x, sym == "both" and abs(y) or y)
          if hit then
            local c = (hit == true) and list[i][2] or hit
            if c > 0 then cells[y][x] = c end
            break
          end
        end
      end
    end
  end
  -- no brick stands alone: one without a neighbour is left out
  local near = pinzi and {{-2, 0}, {2, 0}, {-1, 1}, {1, 1}, {-1, -1}, {1, -1}}
    or {{-1, 0}, {1, 0}, {0, 1}, {0, -1}, {1, 1}, {1, -1}, {-1, 1}, {-1, -1}}
  local drop = {}
  for y = -R, R do
    for x in pairs(cells[y]) do
      local n = 0
      for _, d in ipairs(near) do if at(x + d[1], y + d[2]) then n = n + 1 end end
      if n == 0 then drop[#drop + 1] = {x, y} end
    end
  end
  for _, d in ipairs(drop) do cells[d[2]][d[1]] = nil end
  local out = {}
  for y = -R, R do
    for x, c in pairs(cells[y]) do out[#out + 1] = {x, y, c} end
  end
  table.sort(out, function(p, q) return p[2] < q[2] or (p[2] == q[2] and p[1] < q[1]) end)
  brickcache[key] = out
  return out
end
M.brickraster = brickraster

-- the width of a line in bricks at u rows a unit; thin: how many stitches
-- of line weight the fit took from it
local function brickweight(u, lw, auto, pinzi)
  if not pinzi then return max(1, lw) end
  if not auto then return max(1, lw) end
  local w = (u <= 2) and 1 or max(1, floor(0.7 * u + 0.25))
  return max(1, w - max(0, floor(0.6 * u + 0.5) - lw))
end

-- \LiBricks: a motif on the loom, or, without it, as rectangles in the
-- units of the figure. rot: a quarter turn (the figures of a belt).
function M.bricks(name, u, lw, auto, centre, flip, cols, rot, lattice, figx)
  if not brickmotifs[name] then
    tex.error("librocade: unknown brick motif `" .. name .. "'")
    return
  end
  local pinzi = lattice == "pinzi"
  u = max(1, floor(u + 0.5))
  local cells = brickraster(name, u, brickweight(u, lw, auto, pinzi), pinzi)
  rot = (floor((rot or 0) / 90 + 0.5) % 4)
  if state and not state.shadow then
    local S = state
    S.prims[#S.prims + 1] = {kind = "bricks", cells = cells, centre = centre, flip = flip or 1,
                             rot = rot, cols = cols}
    return
  end
  local out, bx = {}, pinzi and 2 or 1
  local names = {"\\fA", "\\fB", "\\fC", "\\fD"}
  for _, q in ipairs(cells) do
    local x, y = q[1] / u * figx / bx, q[2] / u
    out[#out + 1] = string.format("\\fill[%s] (%.4f,%.4f) rectangle (%.4f,%.4f);", names[q[3]],
      x - 0.5 / u * figx, y - 0.5 / u, x + 0.5 / u * figx, y + 0.5 / u)
  end
  tex.sprint(table.concat(out))
end

-- Ancestors: a row of people holding hands under one roof
brickmotifs.ancestors = function(D)
  D.frontal()
  -- the axes of the people an even number of rows apart: all stand alike
  local a = floor(2.5 * D.u) * 2 / D.u
  D.line({0, 7, 5.6, 7, 6.6, 6}, 2)
  for _, x in ipairs({0, a}) do
    D.loz(x, 4.4, 1.25)
    D.poly({x, 3.6, x + 1.7, -1, x - 1.7, -1})
    D.line({x + 1, -1, x + 1, -3.6})
    D.line({x - 1, -1, x - 1, -3.6})
    if x > 0 then D.line({x, 2.4, x - a / 2, 2.4 - a / 2}, 1, 1) end
  end
  D.line({0, 2.4, a / 2, 2.4 - a / 2}, 1, 1)
  D.line({a, 2.4, a + 1.8, 0.6}, 1, 1)
  for _, x in ipairs({0, a}) do D.loz(x, -5.5, 1, 2) end
end
-- Person: a standing figure with a belt, the arms held away from the body
brickmotifs.person = function(D)
  D.frontal()
  D.loz(0, 5.6, 1.5)
  D.line({0, 4.4, 0, 3})
  D.poly({0, 3.4, 2, 3.4, 1.1, 0.4, 2.4, -2, 0, -2})
  D.line({1.6, 2.8, 4.8, -0.4, 4.8, -1.4})
  D.line({1.4, -2, 1.4, -2.8, 3, -4.4, 3, -6})
  D.line({3, -6.2, 4.4, -6.2})
  D.rect(0, 0.2, 1.2, 1, 2)
  D.dot(0, 5.6, 2)
end
-- Bird: the Gangong bird from the front, its wings spread, feathers
-- hanging from them
brickmotifs.bird = function(D)
  D.frontal()
  D.line({0, 6, 0, 7.4}, 1, 1)
  D.line({0, 6, 1.4, 7.4}, 1, 1)
  D.loz(0, 5.2, 1.4)
  D.dot(0, 5.2, 2)
  D.loz(0, 1, 3)
  D.loz(0, 1, 1.4, 2)
  D.dot(0, 1, 1)
  D.line({1.6, 1.8, 4, 4.2, 6.4, 1.8})
  D.line({4, 3.6, 4, -0.8}, 2)
  D.line({6.2, 1.4, 6.2, -2}, 2)
  D.line({0, -2, 0, -6.8})
  D.line({0, -2.6, 3.4, -6})
  D.loz(3.4, -6.2, 0.8, 2)
end
-- the legs of an animal seen from the side
local function legs(D, xs, top, foot)
  for _, x in ipairs(xs) do D.line({x, top, x, foot}) end
end
-- Deer: a stag that has turned its head
brickmotifs.deer = function(D)
  D.poly({-5.4, 0.4, -4.4, 1.4, 2.4, 1.4, 4.2, 0.4, 3.4, -1.4, -4.6, -1.4})
  legs(D, {-4.2, -1.9, 0.9, 3.2}, -1.2, -6)
  D.line({-5, 0.6, -6.4, 2})
  D.poly({1.8, 1, 3.8, 1, 3.8, 5, 2.4, 5})
  D.poly({3.8, 3.6, 3.8, 5.2, 2.4, 5.6, 0.2, 4.4, 0.2, 3.6})
  D.line({3.4, 5.2, 3.4, 7.6}, 1, 1)
  D.line({3.4, 5.6, 5.6, 7.8}, 1, 1)
  D.line({3.2, 5.4, 1.2, 7.4}, 1, 1)
  D.dot(2.5, 4.7, 2)
  for _, x in ipairs({-3.2, -1.2, 0.8}) do D.loz(x, 0, 0.7, 2) end
end
-- Ox: the head of a water buffalo with its sweeping horns
brickmotifs.ox = function(D)
  D.frontal()
  D.poly({0, 2.2, 2.8, 2.2, 2.8, -0.6, 1.5, -3.2, 1.5, -5, 0, -5})
  D.line({0, 1.8, 4, 1.8, 6, 3.8, 6, 5.4, 4.6, 6.8})
  D.poly({2.6, 0.6, 5, -0.2, 2.6, -1})
  D.loz(0, 0.8, 1.1, 2)
  D.dot(1.7, -0.5, 2)
  D.rect(0, -4.4, 1, -3.6, 2)
end
-- Crab: a broad shell with its pincers raised
brickmotifs.crab = function(D)
  D.frontal()
  D.poly({0, 2.2, 2.6, 2.2, 4.6, 0.2, 2.8, -1.6, 0, -1.6})
  D.loz(0, 0.3, 2.4, 2, 1.3)
  D.dot(0, 0.3, 1)
  D.line({1.2, 2.2, 1.2, 3.8}, 1, 1)
  D.line({2.4, 1.6, 4.8, 4}, 1)
  D.poly({4.8, 3.4, 6.4, 5, 6.4, 6.8, 5.2, 5.6, 3.6, 7, 3.6, 4.6})
  D.line({3.6, -0.6, 6.2, -3.2, 6.2, -5}, 1, 1)
  D.line({2.4, -1.4, 4.2, -3.2, 4.2, -5.6}, 1, 1)
  D.line({1.2, -1.6, 2, -2.4, 2, -5.2}, 1, 1)
end
-- Pine: four tiers of boughs on a trunk, with cones
brickmotifs.pine = function(D)
  D.frontal()
  D.line({0, 7, 0, -7})
  for i, h in ipairs({2, 3, 4, 5}) do
    local y = 8.5 - 2.5 * i
    D.line({0, y, h, y - h})
    if i > 1 then D.loz(h, y - h, 1, 2) end
  end
  D.loz(0, 6.8, 0.9, 2)
  D.line({0, -7.2, 2.6, -7.2}, 2)
end
-- Goat: horns swept back, a beard and a short raised tail
brickmotifs.goat = function(D)
  D.poly({-5.2, 1.6, 2.6, 1.6, 3.4, 0.6, 2.8, -1.4, -5, -1.4})
  legs(D, {-4.5, -2.2, 0.2, 2.5}, -1.2, -6)
  D.line({-5, 1.4, -6.2, 2.6, -6.2, 3.6}, 1, 1)
  D.poly({1, 1.2, 3.4, 0.6, 4.8, 3, 4.8, 5, 3, 5})
  D.poly({3, 3.4, 3, 5.2, 4.8, 5.2, 6.6, 3.4, 6.6, 2.6, 5, 2.8})
  D.line({5.4, 2.8, 5.4, 1}, 1, 1)
  D.line({3.6, 5.2, 2.2, 6.6, -0.8, 6.6, -2.2, 5.2})
  D.dot(4.5, 4.2, 2)
  for _, x in ipairs({-3.4, -1.4, 0.6}) do D.loz(x, 0, 0.7, 2) end
end
-- Elk: a walking deer with branching antlers and a chequered body
brickmotifs.elk = function(D)
  D.rect(-5.4, -1.4, 2.8, 1.4)
  D.loz(-3.4, 0, 1, 2)
  D.loz(-1.4, 0, 0.5, 2)
  D.loz(0.6, 0, 1, 2)
  D.line({-4.4, -1.2, -5.4, -3.4, -5.4, -6})
  D.line({-3, -1.2, -2.4, -3.4, -2.4, -6})
  D.line({1, -1.2, 0.4, -3.4, 0.4, -6})
  D.line({2.2, -1.2, 3.4, -3.4, 3.4, -6})
  D.line({-5.2, 1.2, -6.4, 2.4}, 1, 1)
  D.poly({1, 1, 2.8, 1, 4, 3, 2.2, 4.2, 1, 3})
  D.poly({2, 4.4, 4.2, 4.4, 6.4, 3.2, 6.4, 2.4, 3.4, 2.4})
  D.line({3, 4.2, 5.8, 7}, 1, 1)
  D.line({3, 4.2, 0.2, 7}, 1, 1)
  D.line({1.6, 5.6, -0.6, 5.6}, 1, 1)
  D.line({4.4, 5.6, 6.6, 5.6}, 1, 1)
  D.line({2.9, 4.4, 2.9, 7}, 1, 1)
  D.dot(3.9, 3.6, 2)
end
-- Kingfisher: a large head and a long beak, on a branch
brickmotifs.kingfisher = function(D)
  D.poly({-4.6, 0, -1.4, 3.2, 2.2, 3.2, 3.6, 1, 1.6, -2.4, -2, -2.4})
  D.poly({-2.4, -1.6, 1.4, 2.2, 2.9, 1, 1.2, -1.8, -1.8, -1.8}, 2)
  D.line({-3.6, 0, -6, -2.4})
  D.line({-4.4, 1, -6.4, -1}, 1, 1)
  D.loz(2, 4, 2.2)
  D.dot(2.6, 4.4, 2)
  D.poly({3, 5, 6.6, 3.8, 6.6, 3.4, 3, 3})
  D.line({1, 5.8, -0.4, 7.2}, 1, 1)
  D.line({-0.8, -2.2, -0.8, -4}, 1, 1)
  D.line({1.6, -2.2, 1.6, -4}, 1, 1)
  D.line({-5.6, -4.8, 5.8, -4.8}, 2)
  D.line({3.4, -5, 4.8, -6.4}, 2, 1)
  D.line({-3.4, -5, -4.8, -6.4}, 2, 1)
end
-- Peacock: a raised tail of three feathers with their eyes, and a crest
brickmotifs.peacock = function(D)
  D.poly({-3, 0, -1, 2, 2, 2, 3.8, 0, 2, -2.2, -1, -2.2})
  D.line({-2, -1.5, -6, 2.5})
  D.line({-0.5, 1, -4.25, 4.75})
  D.line({1.5, 2, -2.25, 5.75})
  D.loz(-6, 2.5, 1, 2)
  D.loz(-4.25, 4.75, 1, 2)
  D.loz(-2, 6.25, 1, 2)
  D.poly({1.6, 1.4, 3.8, 0.2, 5, 3.6, 3.4, 4.4})
  D.loz(4.3, 4.4, 1.3)
  D.dot(4.4, 4.5, 2)
  D.line({5.4, 4.2, 6.6, 4.2}, 1, 1)
  D.line({4.3, 5.4, 4.3, 7.2}, 1, 1)
  D.line({4.3, 5.4, 5.9, 7}, 1, 1)
  D.loz(0.6, 0, 1.4, 2)
  D.line({-0.2, -2, -0.2, -5.8, 1, -5.8}, 1, 1)
  D.line({2, -2, 2, -5.8, 3.2, -5.8}, 1, 1)
end
-- Duck: swimming, with a raised tail, over two ripples
brickmotifs.duck = function(D)
  D.poly({-6.4, 2.6, -4.6, 0.8, 2.6, 0.8, 4.4, 0, 3, -2.6, -3.4, -2.6, -5.4, -0.6})
  D.poly({1.8, 0.4, 4.2, 0.4, 4.4, 4, 2.6, 4})
  D.loz(3.4, 4.6, 1.7)
  D.dot(3.7, 4.9, 2)
  D.poly({4.4, 5, 6.6, 4.4, 6.6, 3.6, 4.4, 3.6})
  D.line({2.6, 5.6, 1, 7.2}, 1, 1)
  D.poly({-3.6, -0.2, 1.6, -0.2, 0.2, -1.8, -2.2, -1.8}, 2)
  D.line({-6, -4.8, -5, -3.8, -3, -5.8, -1, -3.8, 1, -5.8, 3, -3.8, 5, -5.8, 6, -4.8}, 2, 1)
end
-- Coconut palm: arching fronds, two nuts and a ringed trunk
brickmotifs.coconut = function(D)
  D.frontal()
  D.line({0, 3, 0, -7})
  D.line({0, 3.2, 2.6, 5.8, 4.2, 5.8, 6, 4}, 2)
  D.line({0, 3, 4, 3, 6.2, 0.8}, 2)
  D.line({1.4, 2.4, 4.2, -0.4, 4.2, -1.8}, 2)
  D.line({0, 3, 0, 6.8}, 2)
  D.loz(1.9, -0.5, 1, 3)
  for _, y in ipairs({-1.6, -3.4, -5.2}) do D.rect(0, y, 0.7, y + 0.1, 2) end
  D.line({0, -7, 2.4, -7})
end
-- Human: a standing figure with raised arms and a lozenge for its body
brickmotifs.human = function(D)
  D.frontal()
  D.line({0, 4.6, 0, -2.4})
  D.loz(0, 5.6, 1.5)
  D.dot(0, 5.6, 2)
  D.line({0, 1.8, 3.6, 5.4, 3.6, 7})
  D.line({0, -2, 3.4, -5.4, 3.4, -7})
  D.line({3.4, -7, 4.6, -7})
  D.loz(0, 0.4, 2)
  D.loz(0, 0.4, 1, 2)
end
-- Frog: lozenge body and head, the limbs bent, with open toes
brickmotifs.frog = function(D)
  D.frontal()
  D.line({1.4, 1.4, 4, 4, 4, 5.8})
  D.line({4, 5.8, 2.8, 7}, 1, 1)
  D.line({4, 5.8, 5.2, 7}, 1, 1)
  D.line({1.4, -1.4, 4.6, -4.6, 3, -6.2})
  D.line({3, -6.2, 1.8, -7.4}, 1, 1)
  D.line({3, -6.2, 4.2, -7.4}, 1, 1)
  D.line({0, 3.6, 0, 2})
  D.loz(0, 4.2, 1.6)
  D.dot(0, 4.2, 2)
  D.loz(0, 0, 3)
  D.loz(0, 0, 2, 2)
  D.loz(0, 0, 1, 3)
end
-- Fish: a pair swimming in opposite directions
brickmotifs.fish = function(D)
  for _, s in ipairs({1, -1}) do
    D.loz(-1.6 * s, 4 * s, 3)
    D.poly({0.4 * s, 4 * s, 3.4 * s, 7 * s, 4.4 * s, 7 * s, 4.4 * s, 1 * s, 3.4 * s, 1 * s})
    D.line({-1.6 * s, 5.4 * s, -0.2 * s, 4 * s, -1.6 * s, 2.6 * s}, 2, 1)
    D.dot(-3 * s, 4.2 * s, 2)
  end
end
-- Turtle: a shell of nested lozenges, head, tail and four flippers
brickmotifs.turtle = function(D)
  D.frontal()
  D.line({1.8, 1.8, 4.6, 4.6, 6, 3.2})
  D.line({1.8, -1.8, 4.4, -4.4, 3.2, -5.6})
  D.line({0, -3.6, 0, -6.4})
  D.line({0, 4.8, 0, 3.6})
  D.loz(0, 5.8, 1.3)
  D.dot(0, 5.8, 2)
  D.loz(0, 0, 4)
  D.loz(0, 0, 3, 2)
  D.loz(0, 0, 2)
  D.loz(0, 0, 1, 3)
end
-- Banyan: a spreading crown, aerial roots hanging from its boughs
brickmotifs.banyan = function(D)
  D.frontal()
  D.line({0, -7, 0, -1.6})
  D.line({0, -5.2, 1.8, -7})
  D.line({1.7, -0.4, 1.7, -3.6}, 2, 1)
  D.line({3.4, 1, 3.4, -5}, 2, 1)
  D.line({0, -2, 3.4, 1.4, 3.4, 2.2})
  D.line({3.4, 2.2, 5, 3.8})
  D.line({3.4, 2.2, 1.8, 3.8})
  D.loz(1.8, 4.8, 1.1, 2)
  D.loz(5, 4.8, 1.1, 2)
end
-- Lizard: seen from above, its tail in a zigzag
brickmotifs.lizard = function(D)
  D.frontal()
  D.line({0, 4.8, 0, 3})
  D.loz(0, 5.8, 1.3)
  D.dot(0, 5.8, 2)
  D.line({1, 2.2, 3.4, 4.6, 3.4, 5.6})
  D.line({3.4, 5.6, 2.4, 6.6}, 1, 1)
  D.line({3.4, 5.6, 4.4, 6.6}, 1, 1)
  D.line({1, 1, 3.4, -1.4, 3.4, -2.4})
  D.line({3.4, -2.4, 2.4, -3.4}, 1, 1)
  D.line({3.4, -2.4, 4.4, -3.4}, 1, 1)
  D.loz(0, 1.6, 2)
  D.loz(0, 1.6, 1, 2)
  D.frontal(false)
  D.line({0, 0, 0, -1.8, 1.2, -3, -1.2, -5.4, 0.4, -7})
end
-- Butterfly: two pairs of lozenge wings with eye spots
brickmotifs.butterfly = function(D)
  D.frontal()
  D.loz(3.4, 1.8, 2.8)
  D.loz(3.4, 1.8, 1.5, 2)
  D.dot(3.4, 1.8, 1)
  D.loz(2.6, -3.2, 2.1)
  D.loz(2.6, -3.2, 1, 2)
  D.line({0, 4, 0, -5.4})
  D.loz(0, 4.2, 1)
  D.line({0.2, 4.8, 1.8, 6.4}, 1, 1)
  D.loz(2, 6.6, 0.8, 2)
end
-- Hill: nested stepped triangles over a row of teeth and a row of beads
brickmotifs.hill = function(D)
  D.frontal()
  for i, h in ipairs({6.2, 4.6, 3, 1.4}) do
    D.poly({0, h, h, 0, 0, 0}, ({1, 2, 3, 1})[i])
  end
  -- (an even number of rows apart, so that all are alike)
  local few = D.u <= 2
  local s = few and 4 or floor(1.25 * D.u + 0.5) * 2 / D.u
  for i = 0, few and 1 or 2 do
    D.poly({i * s - 1.2, -1.6, i * s + 1.2, -1.6, i * s, -2.8}, 2)
    D.loz(i * s, -5, few and 1 or 0.7)
  end
end
-- Star: the eight-pointed star, four petals on the axes, four between
brickmotifs.star = function(D)
  D.frontal("both")
  D.poly({0, 1, 1.6, 2.6, 1.6, 5, 0, 6.6})
  D.poly({1, 0, 2.6, 1.6, 5, 1.6, 6.6, 0})
  D.poly({2.5, 2.5, 4.1, 2.5, 5.6, 4, 5.6, 5.6, 4, 5.6, 2.5, 4.1}, 2)
  D.loz(0, 0, 1, 3)
end
-- Saltire: the stepped cross with a lozenge at the crossing and a bead
-- at each tip
brickmotifs.saltire = function(D)
  D.frontal("both")
  D.poly({0, 1.2, 4, 5.2, 5.2, 4, 1.2, 0})
  D.loz(0, 0, 2.2, 2)
  D.loz(0, 0, 1)
  D.loz(5.6, 5.6, 1, 2)
end
-- Sapling: a stem with three pairs of branches, each tipped with a bud
brickmotifs.sapling = function(D)
  D.frontal()
  D.line({0, -6.6, 0, 5})
  for _, y in ipairs({-4.4, -1.6, 1.2}) do
    D.line({0, y, 2.6, y + 2.6})
    D.loz(3, y + 3, 1, 2)
  end
  D.loz(0, 6, 1.2, 2)
  D.line({0, -6.8, 2, -6.8})
end
-- Spiral frog: a lozenge body with a spiral wound into it
brickmotifs.spiralfrog = function(D)
  D.frontal()
  D.line({1.6, 1.8, 4.2, 4.4, 4.2, 6})
  D.line({4.2, 6, 3, 7.2}, 1, 1)
  D.line({4.2, 6, 5.4, 7.2}, 1, 1)
  D.line({1.6, -1.8, 5, -5.2, 3.2, -7})
  D.line({3.2, -7, 2, -7})
  D.line({0, 4.6, 0, 3})
  D.loz(0, 5.4, 1.4)
  D.dot(0, 5.4, 2)
  D.loz(0, 0, 3.8)
  D.frontal(false)
  D.line({0, 0, 1, 1, 0, 2, -2, 0, 0, -2, 1.8, -0.2}, 2, 1)
end
-- Twin diamond: two linked lozenges, their tips curled into hooks
brickmotifs.twindiamond = function(D)
  D.frontal("both")
  D.line({2.4, 4, 2.4, 5.4, 3.6, 6.6, 5, 5.2})
  D.frontal(false)
  D.line({-6.4, 0, -2.4, 4, 1.6, 0, -2.4, -4, -6.4, 0})
  D.line({6.4, 0, 2.4, 4, -1.6, 0, 2.4, -4, 6.4, 0}, 2)
  D.loz(0, 0, 0.7, 2)
  D.loz(-4, 0, 0.7, 2)
  D.loz(4, 0, 0.7, 1)
end
-- Sun: a disc of eight sides with a ray to each and beads between them
brickmotifs.sun = function(D)
  D.frontal("both")
  D.poly({0, 3.6, 1.5, 3.6, 3.6, 1.5, 3.6, 0, 0, 0})
  D.poly({0, 2.5, 1, 2.5, 2.5, 1, 2.5, 0, 0, 0}, 2)
  D.loz(0, 0, 1.4)
  D.line({0, 4.6, 0, 6.6})
  D.line({4.6, 0, 6.6, 0})
  D.line({3.6, 3.6, 5, 5})
  D.loz(2.6, 5.5, 0.7, 2)
  D.loz(5.5, 2.6, 0.7, 2)
end
-- Moon: a crescent among four stars
brickmotifs.moon = function(D)
  D.poly({1, 5.2, -2.6, 5.2, -5.6, 2.2, -5.6, -2.2, -2.6, -5.2, 1, -5.2, -2, -2.2, -2, 2.2})
  D.line({-1.8, 3.9, -3.7, 2, -3.7, -2, -1.8, -3.9}, 2)
  D.loz(3.4, 4.6, 1.5, 2)
  D.dot(3.4, 4.6, 1)
  D.loz(5.8, 1, 1, 2)
  D.loz(2, 0, 1, 2)
  D.loz(4, -3.6, 1.5, 2)
  D.dot(4, -3.6, 1)
end
-- Roads: two roads that cross at the well, a house on stilts above and
-- below, a field to each side and footprints along one road
brickmotifs.roads = function(D)
  D.frontal("both")
  D.line({0, 2.2, 4.4, 6.6})
  D.line({2.2, 0, 6.6, 4.4})
  D.loz(5.6, 0, 1.6, 2)
  D.loz(5.6, 0, 0.7, 1)
  D.loz(0, 0, D.u <= 2 and 0.5 or 0.7, 2)
  D.frontal()
  for _, y in ipairs({5, -6}) do
    D.poly({0, y + 1.5, 1.5, y, 0, y}, 2)
    D.line({0.7, y - 0.4, 0.7, y - 0.8}, 1, 2)
  end
  D.frontal(false)
  if D.u > 2 then
    for _, t in ipairs({2.4, 3.8, 5.2}) do D.loz(t, -t, 0.6, 2) end
  end
end
------------------------------------------------------------------------
-- The motifs of the subject libraries
------------------------------------------------------------------------
-- Our own motifs for engineering, computing and children. They are drawn
-- as the others are: about 14 units tall, lines of one width, no brick
-- alone; a motif that can face the viewer is its own mirror image.

-- Communications ------------------------------------------------------
-- Spectrum: the lines of a square wave, odd harmonics k of height 1/k
brickmotifs.spectrum = function(D)
  D.frontal()
  D.rect(0, -7.2, 6.8, -6.4)
  for _, q in ipairs(D.u <= 2 and {{1.4, 12.2}, {3.9, 4.4}, {6, 2.6}}
      or {{1.4, 12.2}, {3.2, 4.4}, {5, 2.8}, {6.6, 1.8}}) do
    D.line({q[1], -6.4, q[1], q[2] - 6.4})
    D.loz(q[1], q[2] - 6, 0.8, 2)
  end
end
-- Bessel: the spectrum of FM at the first null of the carrier
brickmotifs.bessel = function(D)
  D.frontal()
  D.rect(0, -7.2, 7.4, -6.4)
  for _, q in ipairs({{2.2, 12}, {4.2, 10}, {6.2, 4.8}}) do
    D.line({q[1], -6.4, q[1], q[2] - 6.4})
    D.loz(q[1], q[2] - 6, 1, 2)
  end
  D.loz(0, -3.6, 1.4, 3)
  D.loz(0, -3.6, 0.6, 0)
end
-- Aircraft, seen from above
brickmotifs.aircraft = function(D)
  D.frontal()
  D.line({0, 6, 0, -6})
  D.poly({0, 3.4, 7, -2, 7, -3.6, 0, -1})
  D.poly({0, -4.4, 3.2, -6.6, 3.2, -7.4, 0, -6.4})
  D.loz(0, 6.2, 1.2, 2)
  D.loz(3.6, -1, 0.9, 2)
  D.rect(0, 0, 0.5, 2.4, 2)
end
-- Mast: a lattice tower that radiates to both sides
brickmotifs.mast = function(D)
  D.frontal()
  D.line({0, 1.6, 3, -7})
  D.line({1, -1.4, 0, -2.8, 1.8, -4.6, 0, -6.4}, 1, 1)
  D.line({0, 1.6, 0, 4})
  D.loz(0, 4.8, 1.2, 2)
  D.line({1.8, 6.8, 3.8, 4.8, 1.8, 2.8}, 2)
  D.line({4.6, 7.2, 7, 4.8, 4.6, 2.4}, 2)
end
-- QPSK: four symbols on a ring of constant envelope
brickmotifs.qpsk = function(D)
  D.frontal("both")
  D.line({0, 0, 0, 6}, 1, 1)
  D.line({0, 0, 6, 0}, 1, 1)
  D.line({0, 7, 7, 0}, 2)
  D.loz(3.5, 3.5, 2, 1)
  D.loz(3.5, 3.5, 1, 2)
end
-- 16-QAM: four by four symbols about the two axes
brickmotifs.qam16 = function(D)
  D.frontal("both")
  D.line({0, 0, 0, 7.2}, 1, 1)
  D.line({0, 0, 7.2, 0}, 1, 1)
  for _, x in ipairs({2.1, 5.6}) do for _, y in ipairs({2.1, 5.6}) do
    D.loz(D.even(x), D.even(y), 1.1, 2)
  end end
end
-- Eye diagram: two levels, their transitions, and the opening between
brickmotifs.eye = function(D)
  D.frontal("both")
  D.at(0, 0, 0.92, 1)
  D.line({0, 5, 7.2, 5})
  D.line({0.6, 5, 4.2, 0, 7.2, 4.4})
  D.line({0, 2.8, 2, 0}, 2, 1)
  D.loz(0, 0, 0.9, 2)
  D.line({0, 6.4, 0, 7.4}, 2)
end
-- Yagi: reflector, fed dipole and three directors, beaming upwards
brickmotifs.yagi = function(D)
  D.frontal()
  D.line({0, -7, 0, 2})
  for _, q in ipairs({{-6.8, 6.8}, {-4.6, 6}, {-2.4, 5}, {-0.2, 4.2}, {2, 3.4}}) do
    D.line({0, q[1], q[2], q[1]})
  end
  D.loz(0, -4.6, 1.3, 2)
  D.line({0, 4.8, 1.4, 3.4}, 2)
  D.line({0, 7.6, 3.8, 3.8}, 2)
end
-- Dish: a reflector facing the sky, its feed held at the focus
brickmotifs.dish = function(D)
  D.frontal()
  D.line({0, 5.8, 4.8, 1}, 2, 1)
  D.line({0, -2, 3.4, -1, 5.8, 1.6, 6.2, 3.6})
  D.line({0, -1.6, 0, -6.6})
  D.line({0, -3.6, 2.8, -6.6})
  D.rect(0, -7.3, 4, -6.6)
  D.loz(0, 5.8, 1.5, 2)
  D.dot(0, 5.8, 1)
end
-- Smith chart: circles of resistance 1 and 3, arcs of reactance, a load
brickmotifs.smith = function(D)
  local R = 6.6
  for _, s in ipairs({-1, 1}) do D.line({R, 0, 0, R * s}, 2, 1) end
  D.line({-R, 0, R, 0}, 1, 1)
  D.ring(R * 0.5 - 0.3, 0, R * 0.5 - 0.3, 2, 1)
  D.ring(0, 0, R)
  D.loz(0, 0, 0.8, 1)
  D.loz(R * 0.5, R * 0.5, 1.2, 3)
end
-- Phasor: a point turns on a circle and its swing is traced in time
brickmotifs.phasor = function(D)
  D.ring(0, 3.6, 3.4)
  D.line({0, 3.6, 2.4, 6}, 2)
  D.line({2.4, 6, 2.4, -0.8}, 2, 1)
  D.line({2.4, -0.8, 3.4, -1.8, -2, -7.2})
  D.loz(2.4, 6, 1, 3)
  D.loz(2.4, -0.8, 1, 3)
  D.dot(0, 3.6, 2)
end
-- Satellite: its bus, two solar panels, antenna and downlink
brickmotifs.satellite = function(D)
  D.frontal()
  D.line({2, 1, 3.4, 1})
  D.rect(3.2, -1.6, 7.4, 3.6)
  for _, y in ipairs({-0.9, 1.6}) do
    D.rect(4, y, 4.9, y + 1.3, 2)
    D.rect(5.8, y, 6.7, y + 1.3, 2)
  end
  D.loz(0, 1, 2.6)
  D.loz(0, 1, 1.2, 2)
  D.line({0, 3.4, 0, 5})
  D.line({0, 5, 2.2, 7.2})
  D.line({0, -3, 1.6, -4.6}, 2)
  D.line({0, -5, 2.4, -7.4}, 2)
end

-- Computing -----------------------------------------------------------
-- Pointer: an archer, the arrow, and the sun it points to; two suns have
-- fallen already
brickmotifs.pointer = function(D)
  D.loz(-5, 5.9, 1.4)
  D.line({-5, 4.6, -5, -1})
  D.poly({-6.2, 3.8, -3.8, 3.8, -4.4, -1, -5.6, -1})
  D.line({-5, -0.8, -6.4, -3.4, -6.4, -7})
  D.line({-5, -0.8, -3.6, -3.4, -3.6, -7})
  D.line({-5, 3, -2.8, 3})
  D.line({-2, 7, -0.2, 5, -0.2, 1, -2, -1})
  D.line({-2, 7, -3, 3, -2, -1}, 2, 1)
  D.line({-3, 3, 3.4, 3}, 2, 1)
  D.line({2, 4.4, 3.4, 3, 2, 1.6}, 2, 1)
  D.loz(5.6, 3, 1.7, 2)
  D.dot(5.6, 3, 1)
  D.line({5.6, 5.6, 5.6, 7.2}, 1, 1)
  D.line({5.6, 0.4, 5.6, -1.2}, 1, 1)
  D.loz(0.6, -5.6, 1.3, 2)
  D.loz(4.6, -5.6, 1.3, 2)
end
-- String: beads on a thread, from the needle to the knot and the tassel
brickmotifs.string = function(D)
  D.line({-6, 6, 3.4, -3.4})
  D.line({-7, 7, -5.8, 5.8}, 2)
  for i, t in ipairs({-3.8, -0.9, 2}) do
    D.loz(t, -t, 1.8, i == 2 and 2 or 1)
    D.loz(t, -t, 0.8, i == 2 and 1 or 2)
  end
  for _, x in ipairs({2.6, 4.2, 5.8}) do D.line({x, -5, x, -7.2}, 2) end
  D.loz(4.2, -4.2, 1.5, 1)
  D.rect(2.2, -5.4, 6.2, -5)
end
-- Linked list: each fish points to the tail of the next, the last one to
-- nothing (the sign of an earth)
brickmotifs.linkedlist = function(D)
  for i, q in ipairs({{-1.2, 5, 1}, {1.2, 0.2, -1}, {-1.2, -4.6, 1}}) do
    local x, y, s = q[1], q[2], q[3]
    D.poly({x - 1.2 * s, y, x - 4.4 * s, y + 2, x - 4.4 * s, y - 2})
    D.loz(x, y, 2.2)
    D.loz(x + 0.2 * s, y, 0.9, 2)
  end
  D.line({1.6, 5, 7, 5, 7, 0.2, 6, 0.2}, 2, 1)
  D.line({-1.6, 0.2, -7, 0.2, -7, -4.6, -6, -4.6}, 2, 1)
  D.line({1.6, -4.6, 4.4, -4.6, 4.4, -5.4}, 2, 1)
  D.line({2.6, -5.6, 6.2, -5.6}, 2, 1)
  D.line({3.6, -6.8, 5.2, -6.8}, 2, 1)
end
-- Recursion: a turtle on a turtle on a turtle, down from the base case
brickmotifs.recursion = function(D)
  for i, q in ipairs({{-5.6, 1.3, 1}, {-1.6, 1, 2}, {1.8, 0.75, 1}}) do
    local y, s, c = q[1], q[2], q[3]
    for _, x in ipairs({-2.6, 2.6}) do D.rect(x * s - 0.5, y - 1.4, x * s + 0.5, y, c) end
    D.poly({-4 * s, y, -2.4 * s, y + 2 * s, 2.4 * s, y + 2 * s, 4 * s, y}, c)
    D.line({3.6 * s, y + 0.4, 4.6 * s, y + 0.6 * s + 0.4}, c)
    D.loz(4.7 * s, y + 0.7 * s + 0.4, 0.9 * s, c)
    D.line({-4 * s, y + 0.2, -5 * s, y - 0.8}, c, 1)
    D.loz(0, y + 1 * s, 0.7 * s, 3 - c)
  end
  D.loz(0, 5.2, 1.7, 3)
  D.dot(0, 5.2, 1)
end
-- Sync: the bamboo-pole dance; the dancer steps while the poles are apart
brickmotifs.sync = function(D)
  D.frontal()
  D.loz(0, 6, 1.4)
  D.line({0, 4.8, 0, 2})
  D.line({0, 3.2, 3.6, 6.8})
  D.poly({0, 3.4, 1.2, 2, 2.2, -1, 0, -1})
  D.rect(0, 1, 1.4, 1.5, 2)
  D.line({1, -1, 2.6, -2.6, 2.6, -3.8})
  D.line({0, -5.2, 7, -5.2}, 2)
  D.line({0, -7, 7, -7}, 2)
  if D.u > 2 then
    D.loz(6.8, -5.2, 0.8, 1)
    D.loz(6.8, -7, 0.8, 1)
  end
end
-- Chip: the frog as a package with pins along its sides
brickmotifs.chip = function(D)
  D.frontal()
  D.rect(0, -3.4, 3.6, 3.4)
  D.rect(0, -2.5, 2.7, 2.5, 0)
  D.loz(0, 0, 2, 2)
  D.loz(0, 0, 0.8, 1)
  for _, y in ipairs({-2, 0, 2}) do D.rect(3.6, y - 0.2, 5.4, y + 0.2) end
  D.line({0, 3.4, 0, 4.2})
  D.loz(0, 5.4, 1.6)
  D.dot(0, 5.4, 2)
  D.line({3.4, 3.4, 5.2, 5.2, 5.2, 7})
  D.line({3.4, -3.4, 5.4, -5.4, 4, -6.8, 3, -6.8})
end
-- LED: a firefly with its light
brickmotifs.led = function(D)
  D.frontal()
  D.line({0.4, 5.8, 2, 7.4}, 1, 1)
  D.loz(0, 5, 1.3)
  D.loz(3.8, 3.8, 2.6, 2)
  D.loz(3.8, 3.8, 1, 1)
  D.loz(0, 2.8, 1.6)
  D.loz(0, -1.4, 3.2)
  D.loz(0, -1.4, 2, 2)
  D.loz(0, -1.4, 0.8, 3)
  D.line({0, -5.6, 0, -7.2}, 2)
  D.line({2.4, -4.6, 4.2, -6.4}, 2)
  D.line({4.4, -1.4, 6.6, -1.4}, 2)
end
-- Loom: warp threads side by side, the shuttle, and the cloth below
brickmotifs.loom = function(D)
  D.frontal()
  for _, x in ipairs({1, 3, 5}) do D.line({x, 6.4, x, -2.4}, 2, 1) end
  D.rect(0, 6.5, 7, 7.3)
  D.rect(0, 3.6, 7, 4.2)
  D.poly({0, 2.2, 4.4, 2.2, 6.6, 0.4, 4.4, -1.4, 0, -1.4}, 0)
  D.poly({0, 1.6, 4, 1.6, 5.4, 0.4, 4, -0.8, 0, -0.8})
  D.loz(0, 0.4, 0.9, 2)
  D.rect(0, -7.3, 6, -2.4)
  D.loz(0, -4.8, 1.6, 2)
  D.loz(3.8, -4.8, 1.6, 2)
end
-- House: the boat-shaped house, its rooms of three sizes; a pointer leads
-- out of the last
brickmotifs.house = function(D)
  D.at(0, 0, 0.92, 1)
  D.poly({-7.2, 2, -4.8, 6, -2.6, 7.2, 2.6, 7.2, 4.8, 6, 7.2, 2})
  for _, x in ipairs({-3.6, 0, 3.6}) do D.loz(x, 4.2, 1.1, 2) end
  for _, x in ipairs({-6, -1.4, 2.2, 6}) do D.line({x, 2, x, -4}) end
  D.rect(-6.8, -4.6, 6.8, -3.8)
  for _, x in ipairs({-5, 0, 5}) do D.line({x, -4.4, x, -7.2}) end
  D.loz(-3.7, -1, 1.5, 2)
  D.loz(0.4, 0.2, 0.7, 2)
  D.loz(0.4, -2.2, 0.7, 2)
  D.rect(5, -1.9, 7.2, -0.1, 0)
  D.line({3.6, -1, 7.2, -1}, 2, 1)
  D.line({6, 0.2, 7.2, -1, 6, -2.2}, 2, 1)
end
-- Ring buffer: eight cells, five items; the oldest and the next free
-- cell are marked
brickmotifs.ring = function(D)
  for i = 0, 7 do
    local a = i * math.pi / 4
    D.line({3.2 * math.cos(a), 3.2 * math.sin(a), 6.6 * math.cos(a), 6.6 * math.sin(a)}, 1, 1)
  end
  D.ring(0, 0, 6.8)
  D.ring(0, 0, 3)
  for i = 0, 5 do
    local a = (i + 0.5) * math.pi / 4
    D.loz(4.9 * math.cos(a), 4.9 * math.sin(a), 1, (i == 0 or i == 5) and 3 or 2)
    if i == 5 then D.dot(4.9 * math.cos(a), 4.9 * math.sin(a), 0) end
  end
  D.loz(0, 0, 1.3, 2)
end
-- Spiral: a road that winds inwards, one turn for each pass
brickmotifs.spiral = function(D)
  D.at(0.2, 0, 0.95, 1)
  D.line({-6.8, -6.6, 6.6, -6.6, 6.6, 6.6, -6.6, 6.6, -6.6, -3.8, 3.8, -3.8,
          3.8, 3.8, -3.8, 3.8, -3.8, -1, 0.6, -1})
  D.loz(0.6, 0.6, 1.2, 2)
  D.loz(-6.4, -6.6, 1.1, 2)
end

-- Antennas, optics and nanofabrication ---------------------------------
-- Patch: an inset-fed patch, its fringing fields and its beam
brickmotifs.patch = function(D)
  D.frontal()
  D.rect(0, -2, 4.6, 4.4)
  D.rect(0, -1, 3.7, 3.5, 2)
  D.rect(0, -2, 1.6, 0.8, 0)
  D.line({0, 1, 0, -6})
  D.loz(0, -6.2, 1.3, 2)
  D.line({5.2, 5, 6.8, 6.6}, 2)
  D.line({5.2, -2.6, 6.8, -4.2}, 2)
  D.line({0, 7.4, 1.8, 5.6}, 3, 1)
end
-- Patch array: four patches on a branching feed, and their wavefront
brickmotifs.patcharray = function(D)
  D.frontal()
  for _, x in ipairs({2, 5.8}) do
    D.rect(x - 1.3, 2.6, x + 1.3, 6)
    D.rect(x - 0.5, 3.5, x + 0.5, 5.1, 2)
    D.line({x, 2.6, x, 1})
  end
  D.line({2, 0.8, 5.8, 0.8})
  D.line({3.9, 0.8, 3.9, -1.8, 0, -1.8, 0, -6})
  D.loz(3.9, 0.8, 1, 3)
  D.loz(0, -1.8, 1, 3)
  D.loz(0, -6.1, 1.3, 2)
  D.line({0, 7.2, 7, 7.2}, 3, 1)
end
-- Bowtie: two triangles tip to tip and the hot spot between them
brickmotifs.bowtie = function(D)
  D.frontal("both")
  D.poly({1.2, 0, 7.2, 6, 7.2, 0})
  D.poly({3.6, 0, 6.3, 2.8, 6.3, 0}, 2)
  D.loz(0, 0, 0.9, 3)
  D.line({0, 7, 0, 3}, 2)
  D.line({0, 2.8, 1.6, 4.4}, 2, 1)
end
-- Lens: parallel rays from above, brought to the focus
brickmotifs.lens = function(D)
  D.frontal()
  D.poly({0, 3.8, 3.4, 3.4, 7, 2, 3.4, 0.6, 0, 0.2}, 2)
  for _, x in ipairs({0, 4.8}) do
    D.line({x, 7.3, x, 2, 0, -4.4}, 1, 1)
  end
  D.line({0, -4.4, 1.4, -7.2}, 1, 1)
  D.loz(0, -4.4, 1.3, 3)
end
-- Prism: a white ray enters and leaves as four colours
brickmotifs.prism = function(D)
  for i, y in ipairs({5.2, 2.6, 0, -2.6}) do
    D.poly({0.6, 0.6, 7.3, y, 7.3, y - 2.6}, i)
  end
  D.poly({-6.8, -6.6, -1, 7, 4.8, -6.6})
  D.poly({-5, -5.5, -1, 4.2, 3, -5.5}, 0)
  D.line({-7.2, -3, -3.8, 0.4})
  D.line({-3.6, 0.4, 1.4, 0.4}, 1, 1)
end
-- Metalens: pillars that narrow outwards bring the light to a focus
brickmotifs.metalens = function(D)
  D.frontal()
  D.line({6.4, 0.4, 0, 6}, 1, 1)
  D.line({3, 0.4, 0, 6}, 1, 1)
  D.loz(0, 6, 1.4, 3)
  for _, q in ipairs(D.u <= 2 and {{0, 1}, {3, 0.5}, {6, 0.5}}
      or {{0, 0.9}, {2.6, 0.7}, {4.8, 0.5}, {6.7, 0.34}}) do
    D.rect(q[1] - q[2], -2.6, q[1] + q[2], -0.2, 2)
  end
  D.rect(0, -3.6, 7.3, -2.7)
  for _, x in ipairs({0, 4.6}) do
    D.line({x, -7.3, x, -5}, 1, 1)
    D.line({x + 1.3, -6, x, -4.7}, 1, 1)
    if x > 0 then D.line({x - 1.3, -6, x, -4.7}, 1, 1) end
  end
end
-- Microscope: specimen, objective, crossing rays, eyepiece and eye
brickmotifs.microscope = function(D)
  D.frontal()
  D.rect(0, -7.3, 4.6, -6.7, 2)
  D.line({4.4, -3.6, 4.4, 4.4})
  D.line({0, -5.6, 2.2, -3.2, 0, 1.2, 1.4, 4}, 3, 1)
  D.poly({0, -2.6, 2.4, -2.6, 3.2, -3.3, 2.4, -4, 0, -4}, 2)
  D.poly({0, 4.6, 2.2, 4.6, 3, 4, 2.2, 3.4, 0, 3.4}, 2)
  D.loz(0, -5.6, 0.8, 3)
  D.poly({0, 7.4, 3, 6.5, 0, 5.6})
  D.dot(0, 6.5, 2)
end
-- Ring resonator: a ring beside a straight guide, and the dip it causes
brickmotifs.ringres = function(D)
  D.frontal()
  D.ring(0, 1.6, 5.4)
  D.ring(0, 1.6, 4, 2, 1)
  D.line({0, 0, 1.8, 1.8, 2.8, 1.8}, 3, 1)
  D.rect(0, -6, 7.3, -5.2)
  D.rect(0, -7.3, 7.3, -6.9, 2)
end
-- Photonic crystal: rows of holes, and light along the row left out
brickmotifs.phc = function(D)
  D.frontal()
  local d = D.u <= 2 and 4 or D.even(3.4)
  for _, s in ipairs({1, -1}) do
    for _, x in ipairs({0, d, 2 * d}) do if x < 6.5 then D.loz(x, 3.4 * s, 1, 2) end end
    for _, x in ipairs({d / 2, 1.5 * d}) do D.loz(x, 6 * s, 1, 3) end
  end
  D.line({0, 0.9, 1.8, -0.9, 3.6, 0.9, 5.4, -0.9, 6.6, 0.3})
end
-- Split-ring resonator: two rings, split on opposite sides
brickmotifs.srr = function(D)
  D.frontal()
  D.line({1.4, 5.4, 6.8, 0, 0, -6.8})
  D.line({0, 4, 4, 0, 1.3, -2.7}, 2)
  D.loz(0, 6.6, 0.9, 3)
  D.loz(0, 0, 1.3, 3)
end
-- Grating coupler: teeth lift the light out of the guide into a fibre
brickmotifs.grating = function(D)
  D.rect(-7.2, -7.3, 7.2, -6.2, 3)
  D.rect(-7.2, -5.4, 7.2, -4.2, 2)
  for _, x in ipairs({0, 2.6, 5.2}) do D.rect(x - 0.6, -4.2, x + 0.6, -2.6, 2) end
  D.line({-7, -2, -3.6, -2})
  D.line({-4.8, -0.6, -3.4, -2, -4.6, -3.2}, 1, 1)
  D.line({-1, 0, 6, 7})
  D.line({4, 0, 7, 3})
  D.line({-1, 0, 4, 0})
  D.line({1.8, 0.6, 6.8, 5.6}, 4, 1)
end
-- Wafer: dies in two colours on a disc with its flat
brickmotifs.wafer = function(D)
  D.frontal()
  D.ring(0, 0.2, 6.8)
  D.rect(0, -7.4, 7.2, -6, 0)
  D.rect(0, -6, 3.6, -5.3)
  local h = D.u <= 2 and 0.5 or 0.8
  for i, y in ipairs({4.4, 2, -0.4, -2.8}) do
    for j, x in ipairs({0, 2.4, 4.6}) do
      if x * x + (y - 0.2) * (y - 0.2) < 29 then
        D.rect(x - h, y - h, x + h, y + h, (i + j) % 2 == 0 and 2 or 3)
      end
    end
  end
end
-- Photolithography: light, a mask with openings, resist and substrate
brickmotifs.litho = function(D)
  D.frontal()
  D.at(0, 0, 0.92, 1)
  D.rect(0, 6.5, 7.2, 7.3)
  for _, x in ipairs({0, 4.4}) do
    D.line({x, 6.4, x, -2}, 3, 1)
    D.line({x + 1, -0.8, x, -1.9}, 3, 1)
    if x > 0 then D.line({x - 1, -0.8, x, -1.9}, 3, 1) end
  end
  for _, x in ipairs({2.2, 6.4}) do
    D.line({x, 6.4, x, 3.6}, 3, 1)
    D.rect(x - 1.2, 1.4, x + 1.2, 2.8)
    D.rect(x - 1.2, -4.4, x + 1.2, -3, 2)
  end
  D.rect(0, 2.8, 7.4, 3.2, 2)
  D.rect(0, -7.3, 7.4, -5)
end
-- Electron-beam lithography: gun, lens, deflector plates and the beam
brickmotifs.ebeam = function(D)
  D.frontal()
  D.line({4.4, -1.6, 4.4, 5, 2.4, 7, 0, 7})
  D.poly({0, 3.4, 2.4, 3.4, 3, 2.7, 2.4, 2, 0, 2}, 2)
  D.line({0, 5, 1.6, 2.7, 0, -4}, 3, 1)
  D.loz(0, 5, 1.1, 3)
  if D.u > 2 then D.rect(1.9, -1.4, 2.5, 1, 2) end
  D.rect(0, -5, 7.3, -4.2, 2)
  D.rect(2.4, -5, 3.4, -4.2)
  D.rect(5, -5, 6, -4.2)
  D.rect(0, -7.3, 7.3, -5.8)
end
-- Patch grid: four patches on one feed
brickmotifs.patchgrid = function(D)
  D.frontal()
  for _, y in ipairs({3.6, -2.8}) do
    D.rect(1.8, y, 6.8, y + 3.6, 2)
    D.rect(2.9, y + 1, 5.7, y + 2.6, 1)
  end
  D.line({0, 2.2, 4.3, 2.2})
  D.line({4.3, 3.6, 4.3, 0.8})
  D.line({0, 2.2, 0, -6})
  D.loz(0, 2.2, 1.2, 3)
  D.loz(0, -6.1, 1.3, 3)
end
-- Split-ring grid: four square split rings about their cores
brickmotifs.srrgrid = function(D)
  D.frontal("both")
  D.line({4.9, 6.8, 6.8, 6.8, 6.8, 1.2, 1.2, 1.2, 1.2, 6.8, 2.9, 6.8})
  D.loz(4, 4, 1.5, 2)
end
-- Zone plate: rings of equal area, two zones for each row of a unit
brickmotifs.zoneplate = function(D)
  D.frontal("both")
  local R, n = 7.1, max(4, 2 * min(D.u, 5))
  D.disc(0, 0, R, 1)
  for k = n - 1, 1, -1 do
    D.disc(0, 0, R * sqrt(k / n), k % 2 == 1 and 2 or 0)
  end
end
-- Sunflower: Vogel's seed head, its spirals in turn in two threads
brickmotifs.sunflower = function(D)
  local R = 7 * D.u
  local N = floor((R - 1) * (R - 1) / 6)
  local c = (R - 1) / sqrt(N)
  D.formula(function(x, y)
    local d = sqrt(x * x + y * y)
    if d > R + 0.5 then return false end
    if d > R - 1 then return 1 end
    local n0, w = floor((d / c) * (d / c)), 2 * floor(d / c) + 8
    local best, bn = 1e9, 1
    for n = max(1, n0 - w), min(N, n0 + w) do
      local a, r = n * 2.399963, c * sqrt(n)
      local q = (x - r * math.cos(a)) ^ 2 + (y - r * math.sin(a)) ^ 2
      if q < best then best, bn = q, n end
    end
    local k = (13 * bn % 21) % 3
    return (k == 0) and 0 or (k + 1)
  end)
end
-- Beam: the pattern of an array of eight elements along the vertical axis
brickmotifs.beam = function(D)
  D.frontal()
  D.ring(0, 0, 7, 3, 1)
  D.ring(0, 0, 3.6, 3, 1)
  local R = 7 * D.u
  D.formula(function(x, y)
    local rho = sqrt(x * x + y * y)
    local psi = math.pi * ((rho > 0 and y / rho or 0) - 0.5)
    local s = math.sin(psi / 2)
    local af = abs(s) < 1e-9 and 1 or abs(math.sin(4 * psi) / (8 * s))
    if rho > R * max(0, 1 + 20 * math.log(max(af, 1e-6), 10) / 30) then return false end
    return abs(psi - 2 * math.pi * floor(psi / (2 * math.pi) + 0.5)) < math.pi / 4 and 1 or 2
  end)
end


-- For children ----------------------------------------------------------
brickmotifs.trex = function(D)
  D.at(0, 0, 0.92, 1.03)
  D.poly({-2.6, 0.6, -0.4, 0.6, -0.8, -2.8, -1.4, -2.8, -1.6, -6, -0.2, -6, -0.2, -6.8, -2.8, -6.8, -2.8, -2.6}, 2)
  D.poly({-7.4, 2.6, -4.8, 3, -2.6, 3.6, -2.2, 0.2, -4.8, 1.4}, 1)
  D.poly({-2.8, 3.6, 0.6, 4.4, 2.6, 3.8, 2.8, 1, 1.2, -1, -1.6, -1, -2.8, 0.4}, 1)
  D.poly({1.4, 3.4, 2, 6.2, 3, 7, 6.4, 7, 7.4, 6, 7.4, 5, 4.4, 5, 3.6, 4.4, 3, 2.8}, 1)
  D.poly({3, 3.6, 6.8, 3.8, 6.6, 4.4, 3.6, 4.4}, 1)
  D.poly({4.35, 5, 4.8, 4.2, 5.25, 5}, 2)
  D.poly({5.35, 5, 5.8, 4.2, 6.25, 5}, 2)
  D.poly({6.35, 5, 6.8, 4.2, 7.25, 5}, 2)
  D.loz(4.6, 6, 0.5, 2)
  D.poly({2.4, 2.4, 3.8, 1.2, 4.4, 1.6, 3, 2.8}, 1)
  D.line({4.4, 1.6, 4.8, 2.2}, 1, 1)
  D.poly({-0.8, 0.8, 1.4, 0.8, 1.2, -2.6, 0.8, -2.6, 1, -6, 2.6, -6, 2.6, -6.8, -0.2, -6.8, -0.2, -2.4}, 1)
  D.loz(-3.4, 2.6, 0.45, 2)
  D.loz(-1.4, 3.4, 0.45, 2)
  D.loz(0.6, 3.6, 0.45, 2)
end
brickmotifs.triceratops = function(D)
  D.at(-0.1, 0, 0.9, 1.12)
  D.poly({-6, -1.6, -6, 0.6, -4.2, 2.8, -1, 3.6, 1.8, 2.8, 2.6, 0.8, 2.6, -1.6}, 1)
  D.poly({-6, 0.4, -7.4, -1, -6, -1.2}, 1)
  legs(D, {-5, -2.7, 0.3, 2.6}, -1.6, -5.8)
  D.poly({1.6, -0.4, 0.8, 2.4, 1.4, 4.8, 3.2, 6.4, 5, 5.8, 5.4, 3.6, 4.4, 1}, 2)
  D.loz(1, 2.4, 0.5, 3)
  D.loz(1.6, 4.6, 0.5, 3)
  D.loz(3.2, 5.9, 0.5, 3)
  D.loz(4.9, 5.3, 0.5, 3)
  D.poly({2.8, -1.4, 2.8, 1.6, 4.2, 2.8, 5.6, 2.4, 7.4, 0.2, 6.4, -0.8, 5.2, -1.6, 3.6, -1.8}, 1)
  D.line({5, 2.2, 7.4, 4.3}, 3)
  D.line({6.9, 0.8, 7.2, 2.2}, 3, 1)
  D.loz(4.4, 0.8, 0.5, 2)
end
brickmotifs.stegosaurus = function(D)
  D.at(0.1, 0.2, 0.92, 1.35)
  D.loz(-4, 2, 1, 2)
  D.loz(-4, 2, 1, 3)
  D.loz(-2.2, 3.2, 1.3, 2)
  D.loz(-2.2, 3.2, 1.3, 3)
  D.loz(-0.2, 3.6, 1.4, 2)
  D.loz(-0.2, 3.6, 1.4, 3)
  D.loz(1.8, 3, 1.2, 2)
  D.loz(1.8, 3, 1.2, 3)
  D.loz(3.4, 1.8, 0.9, 2)
  D.loz(3.4, 1.8, 0.9, 3)
  D.poly({-5, -1.6, -4.4, 1.2, -1.6, 2.8, 1.4, 2.6, 3.4, 1, 4, -1.6}, 1)
  D.poly({-5, -1.6, -4.4, 0.6, -7.2, 1.6, -7.4, 1}, 1)
  D.line({-6.8, 1.4, -7.4, 3}, 1, 1)
  D.line({-6, 1.2, -6.2, 2.8}, 1, 1)
  D.line({-6.8, 1.2, -7.4, -0.2}, 1, 1)
  D.poly({3.4, 0.6, 5, -0.2, 7.2, -0.6, 7.2, -1.8, 5, -1.8, 3.8, -1.4}, 1)
  D.loz(6, -0.9, 0.35, 2)
  legs(D, {-4, -1.9, 1, 3.1}, -1.6, -5.4)
end
brickmotifs.brachiosaurus = function(D)
  D.at(0, 0, 1, 1.02)
  D.poly({-4.8, 0.6, -7.4, -2.6, -6.6, -2.8, -4.6, -1.2}, 1)
  D.poly({-5, -1.4, -4.2, 1.4, -0.8, 2.4, 2, 2.4, 3, 0.6, 2.6, -1.4}, 1)
  D.poly({0.8, 1.6, 4.2, 6.2, 5.6, 6, 2.8, 0.6}, 1)
  D.poly({3.8, 5.8, 4.4, 7.2, 6.4, 7.2, 7.4, 6.4, 6.8, 5.6, 5, 5.4}, 1)
  D.loz(5.6, 6.5, 0.35, 2)
  legs(D, {-3.9, -1.6, 0.6, 2.7}, -1.4, -6.6)
  D.loz(-3, 0.4, 0.55, 2)
  D.loz(-1, 1.2, 0.55, 2)
  D.loz(1, 0, 0.55, 2)
  D.loz(-2, -0.8, 0.55, 2)
end
brickmotifs.pteranodon = function(D)
  D.at(0, -0.6, 1, 1.28)
  D.poly({-0.6, 1.6, -7.4, 3.6, -5, 0.4, -0.6, -1.2}, 1)
  D.poly({0.6, 1.6, 7.4, 3.6, 5, 0.4, 0.6, -1.2}, 1)
  D.line({-1, 1.2, -6.4, 2.8}, 2, 1)
  D.line({1, 1.2, 6.4, 2.8}, 2, 1)
  D.poly({-1, 2.2, 1, 2.2, 0.6, -3.4, -0.6, -3.4}, 1)
  D.poly({-0.8, 2, -0.6, 4.6, 0.6, 5, 5.2, 4, 0.8, 3, 0.8, 2}, 1)
  D.poly({-0.4, 4.4, -3.8, 6.2, -0.6, 3.6}, 1)
  D.loz(0.2, 4, 0.35, 2)
  D.line({-0.4, -3.4, -1.2, -5}, 1, 1)
  D.line({0.4, -3.4, 1.2, -5}, 1, 1)
end
brickmotifs.ankylosaurus = function(D)
  -- a low back under rows of studs, spikes along its edge, and a club for
  -- a tail
  legs(D, {-4, -1.8, 1.4, 3.6}, -2, -6.8)
  for _, x in ipairs({-3.4, -0.6, 2.2}) do D.loz(x, 5, 1.3, 2) end
  D.line({-4.4, -1.4, -6.4, 0.6})
  D.loz(-6.3, 1.4, 1.4, 2)
  D.poly({-5.2, -2.6, -5.2, 1, -2, 4.6, 1, 4.6, 4.6, 1, 4.6, -2.6})
  D.poly({3.6, 1.6, 6.2, 1.6, 7.4, 0.4, 7.4, -1.6, 3.8, -1.6})
  D.poly({5, 1.6, 6, 3, 6, 1.6}, 2)
  D.dot(6, 0.4, 2)
  for _, x in ipairs({-1.9, 1}) do D.loz(x, 2.6, D.u <= 2 and 0 or 0.8, 2) end
  for _, x in ipairs({-3.4, -0.5, 2.4}) do D.loz(x, -0.2, D.u <= 2 and 0 or 0.8, 2) end
end
brickmotifs.raptor = function(D)
  D.at(0, 0.4, 1, 1.17)
  D.poly({0, -2.4, 0.8, -2.4, 1.6, -3.6, 1, -6, 0.2, -6, 0.8, -3.6}, 2)
  D.rect(0.2, -6.6, 2.2, -6, 2)
  D.poly({-2.2, 1.4, -7.4, 3, -7.2, 2.2, -1.8, -0.2}, 1)
  D.poly({-2.4, 1.2, 1.6, 2.2, 2.8, 1.2, 1.6, -0.6, -1.6, -0.8}, 1)
  D.poly({1.4, 1.8, 2.4, 4.4, 3.4, 4.2, 2.8, 1.2}, 1)
  D.poly({2.2, 4, 2.8, 5.4, 5.4, 5.4, 7.2, 4.6, 7.2, 4, 3.6, 3.6}, 1)
  D.loz(4, 4.8, 0.4, 2)
  D.poly({2.2, 0.8, 3.8, -0.2, 4.4, 0.4, 2.8, 1.4}, 1)
  D.line({4.4, 0.4, 4.8, -0.4}, 1, 1)
  D.poly({-1.2, 0, 0.8, 0, 0.6, -2.6, -0.6, -2.6}, 1)
  D.poly({0, -2.4, 0.8, -2.4, 1.6, -3.6, 1, -6, 0.2, -6, 0.8, -3.6}, 1)
  D.rect(0.2, -6.6, 2.2, -6, 1)
  D.line({-1.8, 1, -1, 0}, 2, 1)
  D.line({-0.4, 1.4, 0.4, 0.2}, 2, 1)
  D.line({1, 1.8, 1.8, 0.6}, 2, 1)
end
brickmotifs.dinoegg = function(D)
  D.at(0, 0, 1.15, 1.06)
  D.loz(-1.8, 1.8, 0.55, 3)
  D.loz(-1.8, 3.2, 0.55, 3)
  D.loz(-1.2, 4.6, 0.55, 3)
  D.poly({-1.6, 0.6, -1.6, 3.8, -0.8, 5.2, 1.4, 5.4, 3.6, 4.6, 4.4, 3.6, 4.4, 2.6, 1.2, 2.4, 1.2, 0.6}, 2)
  D.loz(1, 4.2, 0.6, 1)
  D.line({2, 3, 3.8, 3}, 1, 1)
  D.poly({-1, 5, -0.6, 6.6, 0.2, 5.8, 1, 6.6, 1.6, 5.8, 2.2, 5.2}, 1)
  D.poly({-4, 0.6, -3, 1.6, -2, 0.6, -1, 1.6, 0, 0.6, 1, 1.6, 2, 0.6, 3, 1.6, 4, 0.6, 4.2, -1.8, 3, -4.8, 0, -6.4, -3, -4.8, -4.2, -1.8}, 1)
  D.loz(-2, -1.4, 0.55, 2)
  D.loz(1.6, -0.8, 0.55, 2)
  D.loz(0, -3.4, 0.55, 2)
  D.loz(-2.4, -3.6, 0.55, 2)
  D.loz(2.4, -3.4, 0.55, 2)
end
brickmotifs.cat = function(D)
  D.at(-1, 0, 1, 1.05)
  D.poly({2.8, -6.8, 6.2, -6.8, 7.2, -5.8, 7.2, -1.8, 6.2, -1.8, 6.2, -5.2, 5.6, -5.8, 2.8, -5.8}, 1)
  D.poly({-3.4, -6.8, 3.4, -6.8, 3, -2.6, 1.8, -0.2, -1.8, -0.2, -3, -2.6}, 1)
  D.line({-1.6, -2, 0, -3, 1.6, -2}, 2, 1)
  D.line({-2, -3.8, 0, -4.8, 2, -3.8}, 2, 1)
  D.poly({-3.4, 3.8, -3, 6.8, -0.8, 4.8}, 1)
  D.poly({3.4, 3.8, 3, 6.8, 0.8, 4.8}, 1)
  D.poly({-3.4, 1.2, -3.4, 3.8, -2, 4.8, 2, 4.8, 3.4, 3.8, 3.4, 1.2, 2, -0.2, -2, -0.2}, 1)
  D.loz(-1.4, 2.6, 0.55, 2)
  D.loz(1.4, 2.6, 0.55, 2)
  D.poly({-0.6, 1, 0.6, 1, 0, 1.6}, 2)
  D.line({-1.2, 0.8, -4.8, 1.6}, 2, 1)
  D.line({-1.2, 0.4, -4.8, -0.2}, 2, 1)
  D.line({1.2, 0.8, 4.8, 1.6}, 2, 1)
  D.line({1.2, 0.4, 4.8, -0.2}, 2, 1)
  D.line({-1, -6.8, -1, -5.6}, 2, 1)
  D.line({1, -6.8, 1, -5.6}, 2, 1)
end
brickmotifs.kitten = function(D)
  D.at(0, 0.2, 1, 1.08)
  D.poly({-4.4, 0, -6.4, 1.6, -6.4, 4.6, -5.4, 4.6, -5.4, 2.2, -4.2, 1.2}, 1)
  D.poly({-4.6, -2.6, -4.6, 0.4, -3.6, 1.2, 1, 1.2, 2, 0.2, 2, -2.6}, 1)
  D.rect(-4.2, -5.2, -3.3, -2.6, 1)
  D.rect(-2.8, -5.2, -1.9, -2.6, 1)
  D.rect(0, -5.2, 0.9, -2.6, 1)
  D.poly({1, -0.6, 2, -0.6, 3.8, -2.6, 3.2, -3.2}, 1)
  D.poly({1.4, 3.6, 1.6, 6.2, 2.8, 4.4}, 1)
  D.poly({3.4, 4.4, 4.6, 6.2, 4.8, 3.6}, 1)
  D.poly({1, 1, 1, 3.6, 2, 4.6, 4, 4.6, 5, 3.6, 5, 1.8, 4, 0.8}, 1)
  D.loz(3.6, 2.9, 0.45, 2)
  D.loz(5, 2, 0.35, 2)
  D.disc(5.2, -4.6, 2.0, 3)
  D.line({3.6, -3.4, 6.8, -5.8}, 2, 1)
  D.line({4, -5.8, 6.6, -3.2}, 2, 1)
  D.line({3.4, -6.2, 1, -6.6, -1, -6}, 2, 1)
end
brickmotifs.dog = function(D)
  D.at(-0.3, 1, 0.9, 1.22)
  D.poly({-4.6, 0.8, -6.8, 3.8, -6, 4.4, -3.8, 1.4}, 1)
  D.rect(-4.8, -1.8, 2, 1.4, 1)
  for _, x in ipairs({-4.4, -2.3, 0, 2}) do D.line({x, -1.8, x, -6.6}, 1, 1) end
  D.poly({1, 0.6, 1.6, 4.2, 4.6, 4.4, 7.2, 2.8, 7.2, 1.8, 4.6, 1.4, 3.4, 0.4}, 1)
  D.poly({1.8, 4.2, 3.2, 4.2, 2.8, 1.4, 1.6, 1.8}, 2)
  D.loz(4.4, 3.2, 0.45, 2)
  D.loz(7, 2.6, 0.55, 2)
  D.poly({1, 0.2, 1.4, 1.2, 3.4, 0.2, 3, -0.6}, 2)
  D.loz(2.6, -1.2, 0.5, 2)
  D.loz(-2.6, 0.2, 1, 2)
  D.loz(-0.4, 0.6, 0.6, 2)
end
brickmotifs.puppy = function(D)
  D.at(-0.3, 0.7, 0.92, 1.12)
  D.poly({-4.8, -5.2, -6.8, -3.2, -6.2, -2.6, -4.4, -4.2}, 1)
  D.poly({-4.8, -6.8, -5.2, -4.4, -4.2, -2, -1.8, 0.2, 0.8, 1.6, 2.6, 1, 2.6, -1.6, 1, -3, 0, -6.8}, 1)
  D.rect(0.8, -6.8, 1.8, -1.6, 1)
  D.rect(2, -6.8, 3, -1.6, 1)
  D.rect(-4.8, -6.8, -0.4, -6, 1)
  D.rect(0.8, -6.8, 3.6, -6, 1)
  D.loz(-2.6, -3.4, 1.2, 2)
  D.poly({1, 1, 0.8, 4, 2, 5.4, 4.4, 5.4, 5.6, 4.2, 7.2, 3.4, 7.2, 2.2, 5.2, 1.8, 4, 0.6}, 1)
  D.poly({1.6, 5, 3, 5, 2.6, 1.8, 1.2, 2.4}, 2)
  D.loz(4.2, 3.8, 0.5, 2)
  D.loz(7, 3, 0.5, 2)
  D.rect(5.4, 0.6, 6.4, 1.8, 3)
end
brickmotifs.rabbit = function(D)
  D.at(0, -0.3, 1.1, 1)
  D.poly({-4, -6, -4.8, -3.4, -3.6, -0.6, -0.6, 0.6, 1.8, -0.4, 2.6, -3.4, 2, -6}, 1)
  D.loz(-4.8, -3.4, 1.1, 3)
  D.rect(-3.8, -6.8, 0.4, -5.8, 1)
  D.rect(1.4, -6.8, 2.8, -5.6, 1)
  D.poly({1.4, 3, 0, 7, 1, 7.2, 2.6, 3.4}, 1)
  D.poly({2.6, 3.2, 2.6, 7.4, 3.6, 7.4, 3.6, 3.2}, 1)
  D.line({1.4, 4, 0.6, 6.4}, 2, 1)
  D.line({3.1, 4, 3.1, 6.6}, 2, 1)
  D.poly({1, 0, 1, 2.6, 2.2, 3.6, 4.2, 3.6, 5.4, 2.4, 5.4, 1, 4.2, -0.2, 2, -0.4}, 1)
  D.loz(3.6, 2.2, 0.45, 2)
  D.loz(5.4, 1.6, 0.35, 2)
end
brickmotifs.goldfish = function(D)
  D.at(0.1, -0.4, 0.9, 1.22)
  D.poly({-2, 0.4, -6, 4.8, -7.4, 3, -6.6, 0.6}, 2)
  D.poly({-2, -0.4, -6, -4.8, -7.4, -3, -6.6, -0.6}, 2)
  D.line({-2.4, 0.6, -6, 3.8}, 1, 1)
  D.line({-2.4, -0.6, -6, -3.8}, 1, 1)
  D.poly({0.4, 2.6, 1.4, 5.4, 3.4, 2.8}, 2)
  D.poly({1.4, -2.6, 0.4, -4.8, 2.8, -2.8}, 2)
  D.poly({-2.4, 0, -1.4, 2.2, 0.6, 3.2, 3, 3.2, 4.8, 2, 5.6, 0, 4.8, -2, 3, -3.2, 0.6, -3.2, -1.4, -2.2}, 1)
  D.loz(3.8, 0.8, 0.9, 2)
  D.loz(4, 0.8, 0.3, 1)
  D.loz(6.4, 3.4, 0.6, 2)
  D.loz(6.8, 5.6, 0.8, 2)
end
brickmotifs.hamster = function(D)
  D.at(-0.6, 0.3, 1.08, 1.28)
  D.loz(1, 4.4, 1, 1)
  D.loz(1, 4.4, 0.4, 2)
  D.poly({-5, -1.6, -4.4, 1.6, -2.4, 3.6, 0.6, 4.2, 3, 3.6, 4.8, 2, 5.6, 0, 5, -2.4, 3, -4.4, -2, -4.6, -4.2, -3.6}, 1)
  D.poly({-2.4, -4.4, 2.8, -4.4, 4.4, -2.8, 5, -1, 2.4, -1.6, -1.8, -2.4}, 2)
  D.loz(3.4, -0.2, 1.2, 2)
  D.loz(3, 1.8, 0.5, 2)
  D.loz(5.6, 0.4, 0.35, 2)
  D.line({5.4, 0, 7.4, 0.6}, 2, 1)
  D.line({5.4, -0.4, 7.4, -1}, 2, 1)
  D.rect(-2.6, -5.4, -1.2, -4.4, 1)
  D.rect(1, -5.4, 2.4, -4.4, 1)
  D.loz(5.8, -2.6, 0.8, 3)
  D.loz(4.8, -2.4, 0.45, 1)
  D.loz(6.6, -2.4, 0.45, 1)
end
brickmotifs.budgie = function(D)
  D.at(0, 0, 1.1, 1.02)
  D.poly({-1, -3.6, -3.6, -7.2, -2.4, -7.2, 0.4, -3.6}, 1)
  D.rect(-6.4, -4.8, 6.4, -4, 3)
  D.poly({-1.2, -3.8, -2.6, -1.6, -2.6, 1.6, -1.4, 3.4, -1.4, 5.6, -0.2, 6.8, 1.6, 6.8, 2.8, 5.6, 2.8, 3.6, 2.6, 1.6, 2.4, -1.4, 0.8, -3.8}, 1)
  D.poly({-2.6, 1.6, -0.4, 2, 0.6, -1.6, -1.4, -4.6, -2.6, -1.6}, 2)
  D.line({-2.2, 0.6, -0.4, 0.8}, 1, 1)
  D.line({-2.2, -1, -0.2, -0.8}, 1, 1)
  D.line({-1, 6, 0.4, 6.4, 1.8, 6}, 2, 1)
  D.line({-1, 5, 0.4, 5.4}, 2, 1)
  D.poly({2.6, 5.4, 3.8, 4.6, 2.6, 4}, 3)
  D.loz(1.4, 5, 0.4, 2)
  D.line({-0.6, -3.8, -0.6, -4.6}, 2, 1)
  D.line({0.6, -3.8, 0.6, -4.6}, 2, 1)
end
-- the children: a boy and a girl about the axis x, feet at y = foot, s:
-- their scale; the arms are drawn by the motif
local function boy(D, x, foot, s)
  local function Y(v) return foot + v * s end
  local function r(a, b, c, d, e) D.rect(x + a * s, Y(b), x + c * s, Y(d), e) end
  for _, k in ipairs({-1, 1}) do
    D.line({x + 1.1 * k * s, Y(3.6), x + 1.1 * k * s, Y(0.6)}, 1)
    D.line({x + 1.1 * k * s, Y(0.3), x + 2 * k * s, Y(0.3)}, 2)
  end
  r(-1.8, 3.4, 1.8, 7.4, 2)
  r(-1.8, 3.4, 1.8, 4.4, 1)
  D.loz(x, Y(10.4), 2.9 * s, 1)
  r(-1.9, 11.2, 1.9, 12, 2)
end
local function girl(D, x, foot, s)
  local function Y(v) return foot + v * s end
  for _, k in ipairs({-1, 1}) do
    D.line({x + 1 * k * s, Y(2), x + 1 * k * s, Y(0.3)}, 1)
    D.loz(x + 2.6 * k * s, Y(12.2), 1.1 * s, 2)
  end
  D.poly({x - 1 * s, Y(7.6), x + 1 * s, Y(7.6), x + 3.6 * s, Y(1.9), x - 3.6 * s, Y(1.9)}, 2)
  D.loz(x, Y(4), 1 * s, 1)
  D.loz(x, Y(10.4), 2.9 * s, 1)
end
brickmotifs.child = function(D)
  boy(D, 0, -7.2, 1.08)
  D.line({-1.8, 0, -4.2, -2.4})
  D.line({1.8, 0, 4.6, 2.8, 4.6, 5})
  D.loz(-4.4, -2.8, 0.8, 3)
  D.loz(4.6, 5.6, 0.8, 3)
end
brickmotifs.girl = function(D)
  D.frontal()
  girl(D, 0, -7.2, 1.08)
  D.line({1, 0.4, 4.6, 4})
  D.loz(4.9, 4.4, 0.8, 3)
end
brickmotifs.friends = function(D)
  D.at(0, 0, 0.92, 1)
  local s = 1
  boy(D, -4, -6.9, s)
  girl(D, 4, -6.9, s)
  D.line({-2.4, 0, -0.2, -2.2})
  D.line({3, 0, 0.2, -2.2})
  D.line({-5.6, 0, -7, -1.4})
  D.line({5, 0, 7, -2})
  D.loz(0, -2.6, 0.8, 3)
end
brickmotifs.kite = function(D)
  D.at(-0.2, 0, 0.92, 1)
  boy(D, -3.8, -7.2, 0.84)
  D.line({-2.4, -1.4, 0.2, 1.2})
  D.line({-5.2, -1.4, -7, -3.2})
  D.line({0.2, 1.2, 3, 4}, 1, 1)
  D.loz(4.6, 4.4, 2.8, 2)
  D.line({4.6, 1.8, 4.6, 7}, 1, 1)
  D.line({2, 4.4, 7.2, 4.4}, 1, 1)
  D.line({4.6, 1.6, 5.8, 0.4, 4.2, -1.2, 5.8, -2.8, 4.2, -4.4, 5.4, -5.6}, 2, 1)
  for i, q in ipairs({{5.8, 0.4}, {4.2, -1.2}, {5.8, -2.8}, {4.2, -4.4}}) do
    if D.u > 2 or i % 2 == 1 then D.loz(q[1], q[2], 0.9, 3) end
  end
end
brickmotifs.balloon = function(D)
  D.at(-0.1, 0, 0.92, 1)
  girl(D, -3.6, -7.2, 0.84)
  D.line({-2.6, -1.2, -0.2, 1.2})
  D.line({-4.6, -1.2, -7, -3.6})
  D.line({-0.2, 1.2, 1.4, 2.8, 1.4, 4}, 1, 1)
  D.line({-0.2, 1.2, 1, 0, 3.6, 0}, 1, 1)
  D.line({1.4, 2.8, 4.4, 5.8}, 1, 1)
  D.oct(1.2, 5.4, 1.8, 2)
  D.oct(5.2, 1, 1.9, 3)
  D.oct(5.4, 5.6, 1.7, 4)
end
-- <<< brick motifs

-- A lattice of seed motifs, placed later only where the cloth is still
-- plain ground (see weave). Box in cm; spacing and margin in stitches;
-- size 0 = one stitch, 1 = a cross of five stitches.
function M.seeds(x0, y0, x1, y1, spacing, margin, size, ground, colours, centre, mirror)
  if not state then return end
  state.prims[#state.prims + 1] = {kind = "seeds", box = {x0, y0, x1, y1},
    spacing = spacing, margin = margin, size = size, ground = ground, colours = colours,
    centred = centre, mirror = mirror}
end

-- The design check (version 3.6): the pane of the cloth, as the TeX side
-- composed it: its box (cm), its kind (figures, medallions, field or
-- interlock) and, for figures, the axes of the cells (cm) and their
-- width (cm).
function M.designpane(x0, y0, x1, y1, kind, cells, cellw, scale, unit)
  if not state then return end
  state.design = state.design or {}
  -- (a pane drawn in two halves, top-bottom symmetric, is one pane)
  for _, D in ipairs(state.design) do
    if abs(D.box[1] - x0) < 1e-4 and abs(D.box[2] - y0) < 1e-4
       and abs(D.box[3] - x1) < 1e-4 and abs(D.box[4] - y1) < 1e-4 then return end
  end
  state.design[#state.design + 1] = {box = {x0, y0, x1, y1}, kind = kind,
    cells = cells or {}, cellw = cellw or 0, scale = scale or 1, unit = unit or 0,
    fit = (kind == "figures") and fitlast or nil}
  fitlast = nil
end

function M.capture(kind)
  if not state then return end
  local subs = parse_path(macro("li@loom@path"))
  if #subs == 0 then return end
  -- the paths are captured in the coordinates of the page: back to those
  -- of the design, through the inverse of the region's transformation
  local S = state
  local iv = S.inv
  for _, sb in ipairs(subs) do
    for _, q in ipairs(sb.pts) do
      local x, y = q[1] - S.cmx, q[2] - S.cmy
      q[1], q[2] = iv[1] * x + iv[3] * y, iv[2] * x + iv[4] * y
    end
  end
  local prim = {kind = kind, rgb = parse_rgb(macro("li@loom@rgb")), subs = subs}
  if kind == "stroke" then
    local u = S.uscale
    prim.width = cm(macro("li@loom@lw")) / u
    local d = macro("li@loom@dash")
    if d ~= "" then
      prim.dash = {}
      for v in d:gmatch("[^,]+") do prim.dash[#prim.dash + 1] = cm(v) / u end
      prim.phase = cm(macro("li@loom@dashphase")) / u
    end
  end
  -- (version 4) drawn in half bricks: the loom takes the bricks on which
  -- the path runs, without moving its corners to whole bricks
  prim.exact = (macro("li@loom@exact") == "1")
  local c = macro("li@loom@centre")
  if c ~= "" then
    local cx, cy = c:match("([^,]+),([^,]+)")
    prim.centre = {tonumber(cx), tonumber(cy)}
    -- a third field 1: the lines of the figure are an even number of
    -- stitches wide, its axis is a stitch boundary (version 3.6)
    prim.axisb = (c:match("^[^,]+,[^,]+,%s*1") ~= nil)
  end
  state.prims[#state.prims + 1] = prim
end

------------------------------------------------------------------------
-- Weaving (rasterisation onto the stitch grid)
------------------------------------------------------------------------
-- Round half away from zero / half towards zero.
local function rnd_away(d) return d >= 0 and floor(d + 0.5 + 1e-7) or -floor(-d + 0.5 + 1e-7) end
local function rnd_toward(d) return d >= 0 and ceil(d - 0.5 - 1e-7) or -ceil(-d - 0.5 - 1e-7) end

local function weave(S, query)
  S.dye = {}
  local P = S.P
  local nc = floor((S.x1 - S.x0) / P + 0.5)
  local nr = floor((S.y1 - S.y0) / P + 0.5)
  local grid, gground, colours, index, isground = {}, {}, {}, {}, {}
  -- the vertical axis of the motif that wove each stitch, as m: the
  -- stitch in column c mirrors the one in column m - c (false: no motif
  -- axis, the axis of the cloth is used)
  local axismap, curm = {}, false
  S.axismap = axismap
  -- (version 3.6, for the design check) what wove each stitch: the axis
  -- of its figure in cm (a number), "seed" for the seed lattice, false
  -- for everything else (bands, borders, separators)
  local kindmap, curk = {}, false
  S.kindmap = kindmap

  local function colour_index(rgb)
    local k = rgbkey(rgb)
    local i = index[k]
    if not i then
      i = #colours + 1
      colours[i] = rgb
      index[k] = i
      isground[i] = false
      for _, g in ipairs(S.grounds) do
        if abs(g[1] - rgb[1]) < 0.002 and abs(g[2] - rgb[2]) < 0.002
           and abs(g[3] - rgb[3]) < 0.002 then
          isground[i] = true
        end
      end
    end
    return i
  end
  local function put(c, r, ci)
    if c >= 0 and c < nc and r >= 0 and r < nr then
      grid[c * nr + r] = ci
      axismap[c * nr + r] = curm
      kindmap[c * nr + r] = curk
      if isground[ci] then gground[c * nr + r] = ci end
    end
  end

  -- Snap a coordinate to grid units on a lattice offset by off (0.5 =
  -- stitch centres, 0 = stitch boundaries). With a reference point,
  -- offsets from it are rounded by rule, so symmetric shapes stay
  -- symmetric; without one, to the nearest lattice point.
  -- aoff (version 3.6): the lattice of the axis when it differs from
  -- that of the vertices: a figure whose lines are an even number of
  -- stitches wide has its axis on a stitch boundary (aoff = 0), and its
  -- fills and odd lines then snap to half stitches about it, so that the
  -- whole figure stays mirror symmetric
  -- (tie: an offset of half a stitch goes outwards, whatever the rounding
  -- of TeX. Up to version 3.6 the pitch itself was a little too small,
  -- with the same effect on motifs, but large cloths drifted off the grid)
  local tie = S.trim or 1
  local nudge = S.trim and 0.02 or 1e-7     -- an axis midway goes up
  local function snap(v, o, off, ref, rule, aoff)
    local u = (v - o) / P
    if ref then
      local ur = (ref - o) / P
      if aoff and aoff ~= off then
        local ua = floor(ur - aoff + 0.5 + nudge) + aoff
        return ua + rule(2 * (u - ur) * tie) / 2
      end
      local urs = floor(ur - off + 0.5 + nudge) + off
      return urs + rule((u - ur) * tie)
    end
    return floor(u - off + 0.5 + 1e-7) + off
  end

  -- true if every vertex already lies on a stitch centre
  local function on_centres(s)
    for _, q in ipairs(s.pts) do
      local ux, uy = (q[1] - S.x0) / P - 0.5, (q[2] - S.y0) / P - 0.5
      if abs(ux - floor(ux + 0.5)) > 1e-4 or abs(uy - floor(uy + 0.5)) > 1e-4 then
        return false
      end
    end
    return true
  end

  local function near_centres(s, k, o)
    for _, q in ipairs(s.pts) do
      local u = (q[k] - o) / P - 0.5
      -- (the rounding of TeX grows along a cloth)
      if abs(u - floor(u + 0.5)) > max(0.06, 2.5e-4 * abs(u)) then return false end
    end
    return true
  end

  -- Snapped subpaths. Strokes: about the figure axis if there is one;
  -- closed stroked shapes (such as open diamonds/medallions) snap about
  -- their own centre so every diamond remains strictly symmetric; open
  -- strokes without an axis snap to the nearest lattice point. Fills:
  -- onto stitch centres; about the figure axis if there is one; unchanged
  -- if already on centres; otherwise about the shape's own centre,
  -- rounding half towards it, so every diamond stays symmetric.
  local function snapped(prim, off, isfill)
    local out = {}
    for _, s in ipairs(prim.subs) do
      local rx, ry, rule
      if prim.centre then
        rx, ry = prim.centre[1], prim.centre[2]
        rule = isfill and rnd_toward or rnd_away
      elseif (isfill or s.closed) and not on_centres(s) then
        local lx, hx, ly, hy = math.huge, -math.huge, math.huge, -math.huge
        for _, q in ipairs(s.pts) do
          lx = min(lx, q[1]); hx = max(hx, q[1]); ly = min(ly, q[2]); hy = max(hy, q[2])
        end
        rx, ry = (lx + hx) / 2, (ly + hy) / 2
        rule = isfill and rnd_toward or rnd_away
      end
      -- (version 4) a band drawn in whole rows: a side whose vertices all
      -- lie on stitch centres but for the rounding of TeX keeps its
      -- centres; about the centre of an odd number of rows, a triangle
      -- came out a row too tall
      local nx, ny = false, false
      if prim.exact and S.lattice ~= "pinzi" and not prim.centre then
        nx, ny = near_centres(s, 1, S.x0), near_centres(s, 2, S.y0)
      end
      local pts = {}
      for _, q in ipairs(s.pts) do
        local x = snap(q[1], S.x0, off, not nx and rx or nil, rule, prim.centre and prim.axisb and 0 or nil)
        local y = snap(q[2], S.y0, off, not ny and ry or nil, rule)
        local last = pts[#pts]
        if not last or last[1] ~= x or last[2] ~= y then pts[#pts + 1] = {x, y} end
      end
      local n = #pts
      if s.closed and n > 2 and pts[1][1] == pts[n][1] and pts[1][2] == pts[n][2] then
        pts[n] = nil
      end
      out[#out + 1] = {pts = pts, closed = s.closed}
    end
    return out
  end

  -- Filled region, even-odd, vertices on stitch centres. A stitch is
  -- inside if its centre lies inside or on the outline; each column is
  -- sampled just left and right of its centre so both outline columns
  -- are kept.
  -- nearest stitch boundary, ties towards ref
  local function boundary(u, ref)
    local f = floor(u)
    if abs(u - f - 0.5) < 1e-6 then return (ref < u) and f or f + 1 end
    return floor(u + 0.5)
  end

  local pinzi = (S.lattice == "pinzi")

  -- a coordinate that is a whole number of half stitches but for the
  -- rounding of TeX, put back on it (the rounding grows along a cloth: about
  -- a tenth of a stitch after 600 rows)
  local function halves(u)
    local h = floor(2 * u + 0.5) / 2
    return (abs(u - h) < max(0.06, 2.5e-4 * abs(u))) and h or u
  end

  local function fill(prim, ci)
    -- a rectangle covers the whole stitches between its nearest stitch
    -- boundaries (at least one), so a square one stitch across is one
    -- stitch wherever it is drawn
    local rest = {}
    for _, s in ipairs(prim.subs) do
      if s.rect and not prim.centre then
        local lx, hx, ly, hy = math.huge, -math.huge, math.huge, -math.huge
        for _, q in ipairs(s.pts) do
          local ux, uy = (q[1] - S.x0) / P, (q[2] - S.y0) / P
          lx = min(lx, ux); hx = max(hx, ux); ly = min(ly, uy); hy = max(hy, uy)
        end
        local cx, cy = (lx + hx) / 2, (ly + hy) / 2
        local r0, r1 = boundary(ly, cy), boundary(hy, cy)
        if r1 <= r0 then r0 = floor(cy); r1 = r0 + 1 end
        if pinzi and not isground[ci] then
          for rr = max(0, r0), min(nr, r1) - 1 do
            local off = roff(S.lattice, rr)
            local a, b = boundary(lx - off, cx - off), boundary(hx - off, cx - off)
            if b <= a then a = floor(cx - off); b = a + 1 end
            for cc = max(0, a), min(nc, b) - 1 do put(cc, rr, ci) end
          end
        else
          local a, b = boundary(lx, cx), boundary(hx, cx)
          if b <= a then a = floor(cx); b = a + 1 end
          for cc = max(0, a), min(nc, b) - 1 do
            for rr = max(0, r0), min(nr, r1) - 1 do put(cc, rr, ci) end
          end
        end
      else
        rest[#rest + 1] = s
      end
    end
    if #rest == 0 then return end
    local subs
    if pinzi and prim.exact then
      subs = {}
      for _, s in ipairs(rest) do
        local pts = {}
        for _, q in ipairs(s.pts) do
          pts[#pts + 1] = {halves((q[1] - S.x0) / P), halves((q[2] - S.y0) / P)}
        end
        subs[#subs + 1] = {pts = pts, closed = s.closed}
      end
    else
      subs = snapped({subs = rest, centre = prim.centre, axisb = prim.axisb, exact = prim.exact}, 0.5, true)
    end
    local lo, hi, ylo, yhi = math.huge, -math.huge, math.huge, -math.huge
    local npts = 0
    for _, s in ipairs(subs) do
      for _, q in ipairs(s.pts) do
        lo = min(lo, q[1]); hi = max(hi, q[1])
        ylo = min(ylo, q[2]); yhi = max(yhi, q[2])
        npts = npts + 1
      end
    end
    if npts == 1 then                                  -- shrunk to a point: one stitch
      local q = subs[1].pts[1] or subs[#subs].pts[1]
      local rr = floor(q[2])
      put(floor(q[1] - roff(S.lattice, rr)), rr, ci)
      return
    end
    if pinzi then
      local eps = 1e-3
      -- Row-first scanline fill so each row samples staggered brick centres
      for r = max(0, floor(ylo)), min(nr - 1, ceil(yhi)) do
        local yc = r + 0.5
        local off = roff(S.lattice, r)
        local hit = {}
        for _, ys in ipairs({yc - eps, yc + eps}) do
          local xs = {}
          for _, s in ipairs(subs) do
            local pts, n = s.pts, #s.pts
            if n >= 2 then
              for i = 1, n do
                local a, b = pts[i], pts[i % n + 1]
                if (a[2] <= ys and b[2] > ys) or (b[2] <= ys and a[2] > ys) then
                  xs[#xs + 1] = a[1] + (ys - a[2]) * (b[1] - a[1]) / (b[2] - a[2])
                end
              end
            end
          end
          table.sort(xs)
          for k = 1, #xs - 1, 2 do
            local ca = max(0, ceil(xs[k] - 0.5 - off - 2 * eps))
            local cb = min(nc - 1, floor(xs[k + 1] - 0.5 - off + 2 * eps))
            for c = ca, cb do hit[c] = true end
          end
        end
        if ylo == yhi then
          for c = max(0, floor(lo - off)), min(nc - 1, floor(hi - off)) do hit[c] = true end
        end
        for c in pairs(hit) do put(c, r, ci) end
      end
      return
    end
    for c = max(0, floor(lo)), min(nc - 1, ceil(hi)) do
      local xc = c + 0.5
      local hit = {}
      for _, xs in ipairs({xc - 1e-3, xc + 1e-3}) do
        local ys = {}
        for _, s in ipairs(subs) do
          local pts, n = s.pts, #s.pts
          if n >= 2 then
            for i = 1, n do
              local a, b = pts[i], pts[i % n + 1]
              if (a[1] <= xs and b[1] > xs) or (b[1] <= xs and a[1] > xs) then
                ys[#ys + 1] = a[2] + (xs - a[1]) * (b[2] - a[2]) / (b[1] - a[1])
              end
            end
          end
        end
        table.sort(ys)
        for k = 1, #ys - 1, 2 do
          for r = max(0, ceil(ys[k] - 0.5 - 2e-3)), min(nr - 1, floor(ys[k + 1] - 0.5 + 2e-3)) do
            hit[r] = true
          end
        end
      end
      -- a fill that has collapsed to a vertical line keeps its column
      if lo == hi then
        for r = max(0, floor(ylo)), min(nr - 1, floor(yhi)) do hit[r] = true end
      end
      for r in pairs(hit) do put(c, r, ci) end
    end
  end

  -- One straight piece of a stroke, half-width h, butt ends.
  local function piece(Pt, Q, h, ci, open_end, incl)
    local dx, dy = Q[1] - Pt[1], Q[2] - Pt[2]
    local len = sqrt(dx * dx + dy * dy)
    if len < EPS then
      if h <= 0.5 then
        local rr = floor(Pt[2])
        local xx = Pt[1] - roff(S.lattice, rr)
        put(floor(xx), rr, ci)
        -- a dot on a stitch boundary of a symmetric figure: both stitches
        if incl and abs(xx - floor(xx + 0.5)) < 1e-6 then put(floor(xx + 0.5) - 1, rr, ci) end
      end
      return
    end
    local ux, uy = dx / len, dy / len
    local tmax = open_end and (len - 0.5) or (len + EPS)
    -- On pinzi, a vertical stroke along an even-row centre / odd-row seam
    -- keeps both paired odd-row bricks (a straight 1-2-1 pinzi trunk)
    local tol = (incl or (pinzi and h <= 0.5 + EPS and abs(uy) > 0.9)) and (h + 1e-4) or (h - EPS)
    local c0, c1 = max(0, floor(min(Pt[1], Q[1]) - h - 2)), min(nc - 1, ceil(max(Pt[1], Q[1]) + h + 1))
    local r0, r1 = max(0, floor(min(Pt[2], Q[2]) - h - 1)), min(nr - 1, ceil(max(Pt[2], Q[2]) + h + 1))
    for r = r0, r1 do
      local vy = r + 0.5 - Pt[2]
      local off = roff(S.lattice, r)
      for c = c0, c1 do
        local vx = c + 0.5 + off - Pt[1]
        local t = vx * ux + vy * uy
        if t >= -EPS and t <= tmax and abs(vx * uy - vy * ux) < tol then
          put(c, r, ci)
        end
      end
    end
  end

  -- Miter join at V between unit directions d1 and d2.
  local function join(V, d1, d2, h, ci)
    local s = abs(d1[1] * d2[2] - d1[2] * d2[1])
    if s < 0.05 then return end
    local R = min(2 * h / s + 1, 12 * h + 2)
    for r = max(0, floor(V[2] - R)), min(nr - 1, ceil(V[2] + R)) do
      local vy = r + 0.5 - V[2]
      local off = roff(S.lattice, r)
      for c = max(0, floor(V[1] - R - 1)), min(nc - 1, ceil(V[1] + R)) do
        local vx = c + 0.5 + off - V[1]
        if abs(vx * d1[2] - vy * d1[1]) < h - EPS and abs(vx * d2[2] - vy * d2[1]) < h - EPS then
          put(c, r, ci)
        end
      end
    end
  end

  -- A line one brick wide drawn in half bricks (version 4): in every row
  -- the brick nearest to the line, and all those along a flat piece. A
  -- line midway between two bricks takes the one nearer to the middle of
  -- its path, so that a symmetric path is woven symmetric, and both where
  -- it runs on the middle itself.
  local function exactstroke(prim, ci)
    for _, s in ipairs(prim.subs) do
      local pts, lx, hx = {}, math.huge, -math.huge
      for _, q in ipairs(s.pts) do
        local x, y = halves((q[1] - S.x0) / P), halves((q[2] - S.y0) / P) - 0.5
        pts[#pts + 1] = {x, y}
        lx, hx = min(lx, x), max(hx, x)
      end
      if s.closed and #pts > 2 then pts[#pts + 1] = pts[1] end
      local mid = (lx + hx) / 2
      for i = 1, max(1, #pts - 1) do
        local A, B = pts[i], pts[i + 1] or pts[i]
        if A[2] > B[2] then A, B = B, A end
        local dy = B[2] - A[2]
        local flat = dy < 0.05
        local ra, rb = ceil(A[2] - 0.05), floor(B[2] + 0.05)
        if flat or rb < ra then ra = floor((A[2] + B[2]) / 2 + 0.5); rb = ra end
        for r = ra, rb do
          local off = roff(S.lattice, r) + 0.5
          local x, a, b
          if flat then
            a, b = min(A[1], B[1]), max(A[1], B[1])
            x = (a + b) / 2
          else
            local g = (B[1] - A[1]) / dy
            x = A[1] + g * (max(A[2], min(B[2], r)) - A[2])
            a = A[1] + g * (max(A[2], r - 0.5) - A[2])
            b = A[1] + g * (min(B[2], r + 0.5) - A[2])
            if a > b then a, b = b, a end
            a, b = a + 0.05, b - 0.05
            if abs(g) <= 0.51 then a, b = x, x end   -- one brick a row
          end
          for c = ceil(a - off - 0.05), floor(b - off + 0.05) do put(c, r, ci) end
          if not flat or a == b then
            local u = x - off
            local c = floor(u + 0.5)
            if abs(u - floor(u) - 0.5) < 0.05 then
              if abs(x - mid) < 0.05 then
                put(floor(u), r, ci); put(floor(u) + 1, r, ci)
              else
                put((x < mid) and floor(u) + 1 or floor(u), r, ci)
              end
            else
              put(c, r, ci)
            end
          end
        end
      end
    end
  end

  local function stroke(prim, ci)
    local n = max(1, floor(prim.width / P + 0.5))   -- stitches across the line
    if pinzi and prim.exact and n == 1 and not prim.dash then
      return exactstroke(prim, ci)
    end
    local h = n / 2
    local odd = (n % 2 == 1)
    local subs = snapped(prim, odd and 0.5 or 0, false)
    -- a line an even number of stitches wide is symmetric about a
    -- boundary between stitches
    if prim.centre and not odd then
      curm = 2 * floor((prim.centre[1] - S.x0) / P + 0.5 + nudge) - 1
    end
    -- an odd line of a figure whose axis is a stitch boundary keeps the
    -- stitches its edges touch, on both sides alike
    local incl = odd and prim.centre and prim.axisb or false

    local dash
    if prim.dash and #prim.dash > 0 then
      dash = {}
      for i, v in ipairs(prim.dash) do dash[i] = max(1, floor(v / P + 0.5)) end
      if #dash % 2 == 1 then
        local m = #dash
        for i = 1, m do dash[m + i] = dash[i] end
      end
      dash.period = 0
      for _, v in ipairs(dash) do dash.period = dash.period + v end
      dash.phase = floor((prim.phase or 0) / P + 0.5)
    end

    local function on_at(s)
      local q = (s + dash.phase) % dash.period
      local acc = 0
      for i = 1, #dash, 2 do
        if q >= acc - EPS and q < acc + dash[i] - EPS then return true end
        acc = acc + dash[i] + dash[i + 1]
      end
      return false
    end

    for _, sub in ipairs(subs) do
      local pts, np = sub.pts, #sub.pts
      if np == 1 then
        piece(pts[1], pts[1], h, ci, false, incl)
      elseif np >= 2 then
        local segs = {}
        for i = 1, np - 1 do segs[#segs + 1] = {pts[i], pts[i + 1]} end
        if sub.closed and np >= 3 then segs[#segs + 1] = {pts[np], pts[1]} end
        local s0 = 0
        for _, sg in ipairs(segs) do
          local A, B = sg[1], sg[2]
          local dx, dy = B[1] - A[1], B[2] - A[2]
          local len = sqrt(dx * dx + dy * dy)
          sg.s0 = s0
          if len > EPS then
            sg.dir = {dx / len, dy / len}
            if dash then
              local ux, uy = dx / len, dy / len
              local k0 = floor((s0 + dash.phase) / dash.period) - 1
              local k1 = floor((s0 + len + dash.phase) / dash.period) + 1
              for k = k0, k1 do
                local acc = k * dash.period - dash.phase
                for i = 1, #dash, 2 do
                  local a, b = max(acc, s0), min(acc + dash[i], s0 + len)
                  if b > a + EPS then
                    piece({A[1] + ux * (a - s0), A[2] + uy * (a - s0)},
                          {A[1] + ux * (b - s0), A[2] + uy * (b - s0)}, h, ci, odd, incl)
                  end
                  acc = acc + dash[i] + dash[i + 1]
                end
              end
            else
              piece(A, B, h, ci, false, incl)
            end
          end
          s0 = s0 + len
        end
        local m = #segs
        for i = 1, m do
          local j = i + 1
          if j > m then
            if sub.closed then j = 1 else break end
          end
          local a, b = segs[i], segs[j]
          if a.dir and b.dir and (not dash or on_at(b.s0)) then
            join(a[2], a.dir, b.dir, h, ci)
          end
        end
      end
    end
  end

  -- Seeds on a quincunx lattice, one colour per lattice row, woven only
  -- where every stitch within <margin> of the seed is still the given
  -- ground, so they fill empty cloth without touching any motif. Version 4:
  -- the spacing is even and the rows are centred in the pane, on bricks on
  -- even rows, where a brick lies on the axis; seeds keep clear of the warp
  -- stripes, and in a mirrored cloth each has its mirror image.
  local function seed_points(prim)
    local pts = {}
    local g = colour_index(prim.ground)
    local ncol = #prim.colours
    if ncol == 0 then return pts end
    local sp, k = prim.spacing, prim.size
    local reach = k + prim.margin
    local half = max(1, floor(sp / 2))
    local step, striped = half, {}
    if S.trim then
      sp = 2 * half
      if pinzi then step = half + half % 2 end
      for _, st in ipairs(S.stripes) do striped[st.c] = true end
    end
    -- (the box ends between two stitches, but for TeX's rounding)
    local c0 = max(0, ceil((prim.box[1] - S.x0) / P - (S.trim and 0.1 or EPS)))
    local c1 = min(nc - 1, floor((prim.box[3] - S.x0) / P + (S.trim and 0.1 or EPS)) - 1)
    local r0 = max(0, ceil((prim.box[2] - S.y0) / P - (S.trim and 0.1 or EPS)))
    local r1 = min(nr - 1, floor((prim.box[4] - S.y0) / P + (S.trim and 0.1 or EPS)) - 1)
    local row = 0
    -- (version 3.6) centred: a seed column on the axis of the cloth, so that
    -- the lattice is its own mirror image (odd rows half a spacing aside)
    local axis = prim.centred and ((nc - 1) / 2) or nil
    local function room(c, r)
      for cc = c - reach, c + reach do
        if striped[cc] then return false end
        for rr = r - reach, r + reach do
          if grid[cc * nr + rr] ~= g then return false end
        end
      end
      return true
    end
    local first = r0 + reach
    if S.trim and r1 - reach > first then
      first = first + floor((r1 - reach - first) % step / 2)
      if pinzi and first % 2 == 1 then first = first + 1 end
    end
    for r = first, r1 - reach, step do
      local start = c0 + reach + ((row % 2 == 1) and half or 0)
      if axis and axis == floor(axis) then
        local a = axis + ((row % 2 == 1) and half or 0)
        start = c0 + reach + ((a - (c0 + reach)) % sp)
      end
      for c = start, c1 - reach, sp do
        if room(c, r) and not (S.trim and prim.mirror and not room(nc - 1 - c, r)) then
          pts[#pts + 1] = {c = c, r = r, k = row % ncol + 1}
        end
      end
      row = row + 1
    end
    return pts
  end

  local function seed_cells(c, r, k)
    if k == 0 then return {{c, r}} end
    if pinzi then
      local d = (r % 2 == 1) and 1 or -1
      return {{c, r}, {c - 1, r}, {c + 1, r}, {c, r - 1}, {c + d, r - 1},
              {c, r + 1}, {c + d, r + 1}}
    end
    return {{c, r}, {c - 1, r}, {c + 1, r}, {c, r - 1}, {c, r + 1}}
  end

  local function seeds(prim)
    local ci = {}
    for i, c in ipairs(prim.colours) do ci[i] = colour_index(c) end
    for _, pt in ipairs(seed_points(prim)) do
      for _, cell in ipairs(seed_cells(pt.c, pt.r, prim.size)) do
        put(cell[1], cell[2], ci[pt.k])
      end
    end
  end

  -- stitches written by a shader: runs {k, first column, last column, row}
  local function shaded(prim)
    local ci = {}
    for i, rgb in ipairs(prim.rgbs) do ci[i] = colour_index(rgb) end
    local gci, pci = colour_index(prim.groundrgb), colour_index(prim.panergb)
    local n = #ci
    for _, run in ipairs(prim.runs) do
      local k = run[1]
      local cc = (k == -1) and gci or ((k == -2) and pci or ci[(k - 1) % n + 1])
      if prim.dye then
        -- warp ikat: the colour is in the warp ends themselves, flush with
        -- the ground, not a float of pattern yarn
        for c = run[2], run[3] do
          if c >= 0 and c < nc and run[4] >= 0 and run[4] < nr then
            S.dye[c * nr + run[4]] = (k > 0) and cc or nil
          end
        end
      else
        for c = run[2], run[3] do put(c, run[4], cc) end
      end
    end
  end

  -- A motif given stitch by stitch (\LiChart): rows from top to bottom,
  -- one character to a stitch (a, b, c, d: the colours of the figure),
  -- centred on the axis of the figure. On a pinzi lattice the bottom row
  -- lies on an even row of the cloth, so that the rows above it are offset
  -- by half a brick in turn as on the chart; a chart turned to face the
  -- other way (flip) mirrors each row about the axis of the chart.
  local chartwarned = false
  local function chart(prim)
    local rows = prim.rows
    local H = #rows
    if H == 0 or not prim.centre then return end
    local W = 0
    for _, rw in ipairs(rows) do W = max(W, #rw) end
    local pz = (S.lattice == "pinzi")
    local want = prim.lattice
    if want == "tianzi" then want = "square" end
    if want ~= "" and want ~= (S.lattice or "square") and not chartwarned then
      chartwarned = true
      texio.write_nl("term and log", "Package librocade Warning: a chart drawn for the "
        .. want .. " lattice is woven on the " .. (S.lattice or "square") .. " lattice")
    end
    local cc = floor((prim.centre[1] - S.x0) / P + nudge)
    local rr = floor((prim.centre[2] - S.y0) / P + nudge)
    local r0 = rr - floor((H - 1) / 2)
    if pz and r0 % 2 == 1 then r0 = r0 - 1 end
    local c0 = cc - floor((W - 1) / 2)
    curm = 2 * c0 + W - 1
    local flip = (prim.flip or 1) < 0
    local slots = {a = 1, b = 2, c = 3, d = 4}
    local idx = {}
    for k, rw in ipairs(rows) do
      local r = r0 + H - k
      local q = (r - r0) % 2
      for i = 1, #rw do
        local slot = slots[rw:sub(i, i):lower()]
        if slot and prim.cols[slot] then
          local col = i - 1
          if flip then col = (pz and q == 1) and (W - 2 - col) or (W - 1 - col) end
          idx[slot] = idx[slot] or colour_index(prim.cols[slot])
          put(c0 + col, r, idx[slot])
        end
      end
    end
  end

  -- A brick motif (version 4): its axis is put on the nearest brick of its
  -- centre row (or stitch), the one nearer the middle of the cloth if it
  -- lies between two, so that mirrored motifs stand mirrored.
  local function bricks(prim)
    local ci = {}
    for i, rgb in ipairs(prim.cols) do ci[i] = colour_index(rgb) end
    local rc = floor((prim.centre[2] - S.y0) / P + nudge)
    local bx = pinzi and 2 or 1
    -- twice the distance to the middle of the cloth, in half bricks
    local e = (pinzi and (nc + 1 + rc) or (nc - 1)) % 2
    local d = 2 * (prim.centre[1] - S.x0) / P - nc           -- in half stitches
    local k = 2 * floor((abs(d) - e) / 2 + 0.5 - 0.02) + e
    if k < 0 then k = e end
    local axis = nc + (d < 0 and -k or k)
    for _, q in ipairs(prim.cells) do
      local x, y = q[1] * prim.flip, q[2]
      if prim.rot == 1 then x, y = -y, x
      elseif prim.rot == 2 then x, y = -x, -y
      elseif prim.rot == 3 then x, y = y, -x end
      local r = rc + y
      -- the column whose centre is at axis + x half bricks
      local u = pinzi and (axis + x - 1 - (r % 2)) / 2 or (axis - 1) / 2 + x
      put(floor(u + 0.01), r, ci[q[3]])
    end
  end

  for _, prim in ipairs(S.prims) do
    -- a motif with an axis is snapped symmetric about the stitch centre
    -- nearest to it (see snapped)
    curm = prim.centre and (prim.axisb
             and 2 * floor((prim.centre[1] - S.x0) / P + 0.5 + nudge) - 1
             or 2 * floor((prim.centre[1] - S.x0) / P + nudge)) or false
    curk = (prim.kind == "seeds") and "seed" or (prim.centre and prim.centre[1]) or prim.figx or false
    if prim.kind == "seeds" then
      seeds(prim)
    elseif prim.kind == "chart" then
      chart(prim)
    elseif prim.kind == "bricks" then
      bricks(prim)
    elseif prim.kind == "shader" then
      shaded(prim)
    else
      local ci = colour_index(prim.rgb)
      if prim.kind == "fill" then fill(prim, ci) else stroke(prim, ci) end
    end
  end
  if query then return seed_points(query) end
  return grid, gground, colours, isground, nc, nr
end

------------------------------------------------------------------------
-- Fitting the motifs of a figure pane to their cells (version 3.6)
------------------------------------------------------------------------
-- The pane draws every motif where it stands, with the unit and line
-- weight it would have, and every separator and the edge rows of the
-- pane, each into a scratch region of the loom (measurebegin); the loom
-- weaves each on its own (fitraster) and looks for contacts as the design
-- check counts them: a stitch of a motif next to (or under) a stitch of a
-- separator, of the edge rows or of another motif, or on the outer
-- columns or rows of the pane. A motif that touches nothing is drawn as
-- it would have been. One that touches is helped a step at a time, and
-- drawn and measured again after each step:
--   a separator it touches moves into the middle of the free space
--   between the two motifs, if there is room for it there;
--   else the motif loses a stitch of line weight (line-weight=auto);
--   else the separator is left out, if the two motifs keep clear of each
--   other without it (the edge rows of the pane are always kept);
--   else the motif (the larger of two that touch) is drawn a unit smaller.
-- A motif that reaches the edge of the pane first moves to the middle of
-- the pane (a motif drawn low or high in its box), then is thinned or
-- made smaller. The same motif in several cells (mirrored) keeps one
-- unit, weight and shift, and a separator moved left of the axis of the
-- pane rounds as its mirror image right of it does, so the cloth stays
-- symmetric. A motif that touches even at a unit of one stitch is left
-- at that size, and the design check reports it.
local F = nil
-- keys: the motif key of each cell ("" for a blank cell); xs: the axes of
-- the cells (cm); x0, x1, y0, y1: the pane (cm); yc: the axis of the
-- motifs (cm); u0: the unit the pane gives them (stitches); auto: line
-- weight chosen (0.6 of the unit), else wfix; tb: the loom folds the
-- cloth top to bottom about the axis (top-bottom=literal), so only the
-- lower half of a motif counts and no motif moves off the axis
function M.fitbegin(keys, xs, x0, x1, y0, y1, yc, u0, auto, wfix, tb, mirror)
  local S = state
  F = nil
  if not S then return end
  local P = S.P
  local function col(x) return floor((x - S.x0) / P + (S.trim and 0.1 or 1e-6)) end
  local function row(y) return floor((y - S.y0) / P + (S.trim and 0.1 or 1e-6)) end
  u0 = max(1, floor(u0 + 0.5))
  F = {P = P, x0 = S.x0, y0 = S.y0, nr = floor((S.y1 - S.y0) / P + 0.5),
       c0 = col(x0), c1 = col(x1 - (S.trim and 0.2 * P or 1e-6)), r0 = row(y0), r1 = row(y1 - (S.trim and 0.2 * P or 1e-6)),
       yc = yc, tb = tb, u0 = u0, auto = auto, cells = {}, keys = {}, seps = {},
       edge = {}, want = {}, round = 0, stuck = {}}
  F.axis = (F.c0 + F.c1) / 2
  F.even = S.trim and true or false
  F.bricks = F.even and S.lattice == "pinzi"
  F.mirror = F.even and mirror or false
  F.nc, F.xsum = floor((S.x1 - S.x0) / P + 0.5), S.x0 + S.x1
  F.xaxis = (x0 + x1) / 2
  -- the rows a motif may take (a row clear of the bands), and, for moving
  -- a motif to the middle, those clear of the edge rows
  F.lo, F.hi = F.r0 + 1, F.r1 - 1
  F.elo, F.ehi = F.lo, F.hi
  local mid = S.trim and 0.1 * P or 1e-6
  for i, k in ipairs(keys) do
    F.cells[i] = {key = k, x = xs[i],
                  sg = (abs(xs[i] - F.xaxis) > mid) and ((xs[i] < F.xaxis) and 1 or -1) or 0}
    if k ~= "" then
      if not F.keys[k] then
        F.keys[k] = {u = u0, w = auto and max(1, floor(0.6 * u0 + 0.5)) or max(1, wfix),
                     dy = 0, centred = false, dx = 0}
      end
      F.want[#F.want + 1] = i
    end
  end
  for j = 1, #keys - 1 do
    local on = not (keys[j] == "" and keys[j + 1] == "")
    F.seps[j] = {x = 0.5 * (xs[j] + xs[j + 1]), on = on, shift = 0}
    if on then F.want[#F.want + 1] = -j end
  end
end
-- what is to be drawn and measured next: cells (i), separators (-j);
-- empty when the fit is done
function M.fitwant()
  if not F then return end
  local out = {}
  for _, id in ipairs(F.want) do out[#out + 1] = tostring(id) end
  F.want = {}
  tex.sprint(table.concat(out, ","))
end
-- how to draw cell i (u, w, dy: unit and line weight in stitches, shift in
-- rows) or separator -j (its x in cm)
function M.fitparams(id)
  if not F then return end
  if id > 0 then
    local c = F.cells[id]
    local K = F.keys[c.key]
    tex.sprint(K.u .. "," .. K.w .. "," .. K.dy .. "," .. (c.sg * K.dx))
  elseif id < 0 then
    tex.sprint(string.format("%.6f", F.seps[-id].x))
  end
end
-- the end of a measurement: the stitches that what was drawn since
-- measurebegin takes (pattern yarn only, warp stripes included), kept for
-- cell i, separator -j or (0) the edge rows of the pane
function M.fitraster(id)
  local T = state
  if not (T and T.measuring) then return end
  pop()
  if not F then return end
  local grid, _, _, isground = weave(T)
  local set = {}
  for i, v in pairs(grid) do
    if not isground[v] then set[#set + 1] = i end
  end
  for _, st in ipairs(T.stripes) do
    for r = st.r0, st.r1 do set[#set + 1] = st.c * F.nr + r end
  end
  if id < 0 then F.seps[-id].striped = #T.stripes > 0 end
  if id > 0 then F.cells[id].ras = set
  elseif id < 0 then F.seps[-id].ras = set
  else
    F.edge = set
    local rc = floor((F.yc - F.y0) / F.P)
    for _, i in ipairs(set) do
      local r = i % F.nr
      if r < rc then F.elo = max(F.elo, r + 2) else F.ehi = min(F.ehi, r - 2) end
    end
  end
end
local function fitcolumns(set, nr)
  local a, b = math.huge, -math.huge
  for _, i in ipairs(set or {}) do
    local c = i // nr
    if c < a then a = c end
    if c > b then b = c end
  end
  return a, b
end
-- one step of the fit: the contacts of the motifs as measured, and what is
-- done about them; sets what is to be measured again
-- the contacts of the motifs as measured: for each cell that touches
-- something, what it touches (vert: the edge rows or the top or bottom of
-- the pane, side: its sides, seps[j], figs[cell]); sets the extent of each
-- motif, in stitches (columns, rows)
local function fitevaluate()
  local nr, P = F.nr, F.P
  local own = {}
  for j, s in ipairs(F.seps) do
    if s.on and s.ras then for _, i in ipairs(s.ras) do own[i] = -j end end
  end
  for _, i in ipairs(F.edge) do own[i] = 0 end
  local cellof = {}
  for ci, c in ipairs(F.cells) do
    if c.ras then for _, i in ipairs(c.ras) do cellof[i] = ci end end
  end
  local ylim = F.yc + 1e-6
  local bad = {}
  for ci, c in ipairs(F.cells) do
    if c.key ~= "" and c.ras then
      local b = nil
      local function mark(kind, v)
        b = b or {vert = false, side = false, seps = {}, figs = {}}
        if kind == "vert" then b.vert = true
        elseif kind == "side" then b.side = true
        elseif kind == "sep" then b.seps[v] = true
        else b.figs[v] = true end
      end
      local e = {math.huge, -math.huge, math.huge, -math.huge}
      for _, i in ipairs(c.ras) do
        local cc, r = i // nr, i % nr
        if not F.tb or F.y0 + (r + 0.5) * P <= ylim then
          if cc < e[1] then e[1] = cc end
          if cc > e[2] then e[2] = cc end
          if r < e[3] then e[3] = r end
          if r > e[4] then e[4] = r end
          if cc <= F.c0 or cc >= F.c1 then mark("side") end
          if r < F.lo or (not F.tb and r > F.hi) then mark("vert") end
          for dc = -1, 1 do
            for dr = -1, 1 do
              local j = (cc + dc) * nr + r + dr
              local o = own[j]
              if o then
                if o == 0 then mark("vert") else mark("sep", -o) end
              end
              local q = cellof[j]
              if q and q ~= ci then mark("fig", q) end
            end
          end
        end
      end
      c.ext = e
      bad[ci] = b
      -- (the widest motif as the pane would draw it, for the design check)
      if F.round == 1 and e[2] >= e[1] then F.w0 = max(F.w0 or 0, e[2] - e[1] + 1) end
    end
  end
  if F.round == 1 then
    for _, sp in ipairs(F.seps) do
      if sp.on and sp.ras and #sp.ras > 0 then
        local a, b2 = fitcolumns(sp.ras, nr)
        F.sepw = max(F.sepw or 0, b2 - a + 1)
      end
    end
  end
  return bad
end
local function wauto(u) return max(1, floor(0.6 * u + 0.5)) end
-- Giving back (after the motifs keep clear): a motif that lost line
-- weight or size, one motif at a time, gets a stitch of weight or a unit
-- back where that touches nothing new; a motif thinned beside a separator
-- that was left out after all gets its weight back so. trial: the motif
-- tried last, with what it had; bad: the contacts measured with it.
local function fitgrow(bad)
  local T = F.trial
  if T then
    local ok = true
    for ci in pairs(bad) do
      if not F.basebad[ci] or F.cells[ci].key == T.key then ok = false break end
    end
    if ok then
      F.queue[#F.queue + 1] = T.key
    else
      local K = F.keys[T.key]
      K.u, K.w = T.u, T.w
      for _, ci in ipairs(T.cells) do
        F.cells[ci].ras, F.cells[ci].ext = T.ras[ci], T.ext[ci]
      end
    end
    F.trial = nil
  end
  F.want = {}
  while #F.queue > 0 do
    local k = table.remove(F.queue, 1)
    local K = F.keys[k]
    local nu, nw
    if F.auto and K.w < wauto(K.u) then nu, nw = K.u, K.w + 1
    elseif K.u < F.u0 then nu, nw = K.u + 1, F.auto and 1 or K.w end
    if nu then
      T = {key = k, u = K.u, w = K.w, cells = {}, ras = {}, ext = {}}
      for ci, c in ipairs(F.cells) do
        if c.key == k then
          T.cells[#T.cells + 1] = ci
          T.ras[ci], T.ext[ci] = c.ras, c.ext
          F.want[#F.want + 1] = ci
        end
      end
      K.u, K.w = nu, nw
      F.trial = T
      return
    end
  end
end
function M.fitstep()
  if not F then return end
  F.round = F.round + 1
  if F.round > 80 then F.want = {} return end
  local nr, P = F.nr, F.P
  local bad = fitevaluate()
  if F.phase == "grow" then return fitgrow(bad) end
  -- what each motif needs: 2 a stitch less of line weight, 3 a unit less
  local need = {}
  local function ask(k, lvl) need[k] = max(need[k] or 0, lvl) end
  local function thinnable(k)
    local K = F.keys[k]
    return F.auto and K.w > 1
  end
  local changed, remeasure = false, {}
  local handled = {}
  for ci, b in pairs(bad) do
    local k = F.cells[ci].key
    local K = F.keys[k]
    if b.vert and remeasure[k] then
      -- (moved for another cell of the same motif this step)
    elseif b.vert then
      local e = F.cells[ci].ext
      local below, above = e[3] - F.elo, F.ehi - e[4]
      local dy = 0
      if not F.tb and not K.centred then
        local d = (above - below) / 2
        dy = (d >= 0) and floor(d) or -floor(-d)
        -- (version 4: a motif on the axis stays on a row of bricks on
        -- which one lies on the axis)
        if F.bricks and dy % 2 ~= 0 then
          for _, c in ipairs(F.cells) do
            if c.key == k and c.sg == 0 then
              local sgn = dy > 0 and 1 or -1
              dy = dy + ((below + dy + sgn >= 0 and above - dy - sgn >= 0) and sgn or -sgn)
              break
            end
          end
        end
      end
      if dy ~= 0 and below + dy >= 0 and above - dy >= 0 then
        if not K.centred then
          K.dy, K.centred = dy, true
          changed = true; remeasure[k] = true
        end
      elseif thinnable(k) then
        ask(k, 2)
      else
        ask(k, 3)
        F.vshrink = true
      end
    end
    if b.side and not remeasure[k] then
      -- a motif against the side of the pane moves in, towards the axis,
      -- where there is room for it before the next separator or motif
      local e, sg = F.cells[ci].ext, F.cells[ci].sg
      local d, room = 0, false
      if sg > 0 and e[1] <= F.c0 then d = F.c0 + 1 - e[1]
      elseif sg < 0 and e[2] >= F.c1 then d = e[2] - F.c1 + 1 end
      if d > 0 then
        if sg > 0 then
          local R = F.c1
          local sp, nx = F.seps[ci], F.cells[ci + 1]
          if sp and sp.on and sp.ras then R = min(R, (fitcolumns(sp.ras, nr))) end
          if nx and nx.key ~= "" and nx.ext then R = min(R, nx.ext[1]) end
          room = e[2] + d <= R - 2
        else
          local L = F.c0
          local sp, pv = F.seps[ci - 1], F.cells[ci - 1]
          if sp and sp.on and sp.ras then local _, b2 = fitcolumns(sp.ras, nr); L = max(L, b2) end
          if pv and pv.key ~= "" and pv.ext then L = max(L, pv.ext[2]) end
          room = e[1] - d >= L + 2
        end
      end
      if room then
        K.dx = K.dx + d
        changed = true; remeasure[k] = true
      else
        ask(k, thinnable(k) and 2 or 3)
      end
    end
    for j in pairs(b.seps) do
      if not handled[j] then
        handled[j] = true
        local s = F.seps[j]
        local Lc, Rc = F.cells[j], F.cells[j + 1]
        local L, R
        if Lc.key ~= "" and Lc.ext then L = Lc.ext[2]
        elseif F.seps[j - 1] and F.seps[j - 1].on then
          local _, b2 = fitcolumns(F.seps[j - 1].ras, nr); L = b2
        else L = F.c0 end
        if Rc.key ~= "" and Rc.ext then R = Rc.ext[1]
        elseif F.seps[j + 1] and F.seps[j + 1].on then
          local a2 = fitcolumns(F.seps[j + 1].ras, nr); R = a2
        else R = F.c1 end
        local sl, sr = fitcolumns(s.ras, nr)
        local ws = sr - sl + 1
        local free = R - L - 1
        local moved = false
        if ws + 2 <= free then
          local t = (R + L + 1 - ws) / 2
          if t ~= floor(t) then
            t = ((sl + sr) / 2 < F.axis) and ceil(t) or floor(t)
          end
          local d = t - sl
          if d ~= 0 and abs(s.shift + d) <= 64 then
            s.x = s.x + d * P
            s.shift = s.shift + d
            changed, moved = true, true
            remeasure[-j] = true
          end
        end
        if not moved then
          local kl, kr = Lc.key, Rc.key
          local touching = {}
          if kl ~= "" and bad[j] and bad[j].seps[j] then touching[#touching + 1] = kl end
          if kr ~= "" and bad[j + 1] and bad[j + 1].seps[j] then touching[#touching + 1] = kr end
          local thinned = false
          for _, k2 in ipairs(touching) do
            if thinnable(k2) then ask(k2, 2); thinned = true end
          end
          if not thinned then
            -- left out if the two motifs keep clear of each other without
            -- it (no stitch of one next to a stitch of the other)
            local clear = not ((bad[j] and bad[j].figs[j + 1]) or (bad[j + 1] and bad[j + 1].figs[j]))
            if clear then
              s.on = false
              -- (from version 4 on, the others too: an even row of motifs)
              if F.even then for _, t in ipairs(F.seps) do t.on = false end end
              changed = true
            else
              -- the larger of the two is made smaller (the motif contact
              -- itself is seen below, from either side)
            end
          end
        end
      end
    end
    for q in pairs(b.figs) do
      local k2 = F.cells[q].key
      if k2 == k then
        ask(k, thinnable(k) and 2 or 3)
      else
        local A, B = F.keys[k], F.keys[k2]
        local big = k
        if F.stuck[k] or (not F.stuck[k2] and (B.u > A.u or (B.u == A.u and B.w > A.w))) then
          big = k2
        end
        ask(big, thinnable(big) and 2 or 3)
      end
    end
  end
  -- what costs nothing first: where a motif or separator moved, or a
  -- separator was left out, this step, no motif loses
  -- weight or size until the pane is measured again
  if changed then need = {} end
  for k, lvl in pairs(need) do
    local K = F.keys[k]
    if remeasure[k] then
      -- moved this step: measured again before anything else is done
    elseif lvl == 2 and F.auto and K.w > 1 then
      K.w = K.w - 1
      changed = true; remeasure[k] = true
    elseif K.u > 1 then
      K.u = K.u - 1
      if F.auto then K.w = min(K.w, max(1, floor(0.6 * K.u + 0.5))) end
      K.dy, K.centred, K.dx = 0, false, 0
      changed = true; remeasure[k] = true
    elseif F.auto and K.w > 1 then
      K.w = 1
      changed = true; remeasure[k] = true
    else
      F.stuck[k] = true
    end
  end
  F.want = {}
  for ci, c in ipairs(F.cells) do
    if c.key ~= "" and remeasure[c.key] then F.want[#F.want + 1] = ci end
  end
  for j in ipairs(F.seps) do
    if remeasure[-j] and F.seps[j].on then F.want[#F.want + 1] = -j end
  end
  -- a separator left out needs no drawing, but the contacts change
  if changed and #F.want == 0 then return M.fitstep() end
  if not changed then
    -- nothing more to do: what was taken is given back where it can be
    F.phase, F.basebad, F.queue = "grow", {}, {}
    for ci in pairs(bad) do F.basebad[ci] = true end
    local seen = {}
    for _, c in ipairs(F.cells) do
      local K = c.key ~= "" and F.keys[c.key]
      if K and not seen[c.key] and (K.u < F.u0 or (F.auto and K.w < wauto(K.u))) then
        seen[c.key] = true
        F.queue[#F.queue + 1] = c.key
      end
    end
    return fitgrow(nil)
  end
end
-- (version 4) the separators of a mirrored cloth: where the fit moved one
-- but not its mirror image, one takes the place of the other, if it is
-- clear of the motifs there
local function fitmirror()
  local nr, bx = F.nr, F.bricks and 2 or 1
  local function odd(r) return F.bricks and r % 2 or 0 end
  local function half(i) return bx * (i // nr) + odd(i % nr) end
  local function mirrored(s)
    local t = {}
    for k, i in ipairs(s.ras) do
      local c, r = i // nr, i % nr
      t[k] = (F.nc - 1 - c - (s.striped and 0 or odd(r))) * nr + r
    end
    return t
  end
  local function clear(j, ras)
    local rows = {}
    for _, i in ipairs(ras) do
      local r = i % nr
      rows[r] = rows[r] or {}
      table.insert(rows[r], half(i))
    end
    for _, c in ipairs({F.cells[j], F.cells[j + 1]}) do
      for _, i in ipairs(c.ras or {}) do
        for r = i % nr - 1, i % nr + 1 do
          for _, x in ipairs(rows[r] or {}) do
            if abs(x - half(i)) <= 2 * bx - 1 then return false end
          end
        end
      end
    end
    return true
  end
  local function move(s, x, ras) s.x, s.ras, s.shift = x, ras, 1 end
  local n = #F.seps
  for j = 1, floor(n / 2) do
    local q = n + 1 - j
    local a, b = F.seps[j], F.seps[q]
    a.on = a.on and b.on
    b.on = a.on
    if a.on and a.ras and b.ras and abs(a.x + b.x - F.xsum) > 0.1 * F.P then
      local ra, rb = mirrored(b), mirrored(a)
      if clear(q, rb) or not clear(q, b.ras) then move(b, F.xsum - a.x, rb)
      elseif clear(j, ra) or not clear(j, a.ras) then move(a, F.xsum - b.x, ra) end
    end
  end
end
-- the end of the fit: its result for the drawing of the pane (fitfor,
-- fitsep) and for the design check
function M.fitend()
  fitres, fitseps = {}, {}
  if not F then return end
  if F.mirror then fitmirror() end
  local least = F.u0
  for k, K in pairs(F.keys) do
    fitres[k] = {K.u, K.w, K.dy, K.dx}
    least = min(least, K.u)
  end
  for j, s in ipairs(F.seps) do
    if not s.on then fitseps[j] = false
    elseif s.shift ~= 0 then fitseps[j] = s.x end
  end
  local ncell = 0
  for _, c in ipairs(F.cells) do if c.key ~= "" then ncell = ncell + 1 end end
  -- the number of cells in which the widest motif would keep clear at the
  -- unit of the pane: a stitch either side of it and of a separator
  local per = (F.w0 or 1) + 2 + ((F.sepw or 0) > 0 and F.sepw + 1 or 0)
  local cells = max(1, floor((F.c1 - F.c0 - 1 + ((F.sepw or 0) > 0 and F.sepw + 1 or 0)) / per))
  local sepsoff = 0
  for _, sp in ipairs(F.seps) do if not sp.on and sp.ras then sepsoff = sepsoff + 1 end end
  fitaxis = F.xaxis
  fitlast = {u0 = F.u0, least = least, cells = cells, ncell = ncell,
             sepsoff = sepsoff, vshrink = F.vshrink or false}
  F = nil
end

------------------------------------------------------------------------
-- Output: raw PDF operators (coordinates in bp)
------------------------------------------------------------------------
local function clamp(v) return v < 0 and 0 or (v > 1 and 1 or v) end
local function mix(c, t, a)
  a = clamp(a)
  return {c[1] + (t - c[1]) * a, c[2] + (t - c[2]) * a, c[3] + (t - c[3]) * a}
end
-- Physically motivated yarn shading in approximate linear light (v^2 / sqrt):
--   ydark: Kubelka-Munk chromatic self-bounce inside fibre crevices + subtle cool sky fill
--   ylight: warm-key diffuse lift + cotton grazing sheen without chalky sRGB whitewash
local function ydark(c, a)
  a = clamp(a)
  if a <= 0 then return {clamp(c[1]), clamp(c[2]), clamp(c[3])} end
  local k = 1 - a
  local k2 = k * k
  local r, g, b = clamp(c[1]), clamp(c[2]), clamp(c[3])
  local rl = r * r * (1 - 0.36 * a * (1 - r)) * k2 * (1 - 0.08 * a)
  local gl = g * g * (1 - 0.36 * a * (1 - g)) * k2 * (1 - 0.03 * a)
  local bl = b * b * (1 - 0.36 * a * (1 - b)) * k2
  return {sqrt(clamp(rl)), sqrt(clamp(gl)), sqrt(clamp(bl))}
end
local function ylight(c, a)
  a = clamp(a)
  if a <= 0 then return {clamp(c[1]), clamp(c[2]), clamp(c[3])} end
  local r, g, b = clamp(c[1]), clamp(c[2]), clamp(c[3])
  local a2 = a * a
  -- warm key tint (1.00, 0.975, 0.915); preserves hue saturation on vivid dyes
  -- while lifting dark indigo/black yarns via soft grazing cotton sheen
  local rl = r * r * (1 + 0.92 * a) + (0.48 * a2 + 0.075 * a * (1 - r)) * 1.00
  local gl = g * g * (1 + 0.89 * a) + (0.48 * a2 + 0.075 * a * (1 - g)) * 0.975
  local bl = b * b * (1 + 0.83 * a) + (0.48 * a2 + 0.075 * a * (1 - b)) * 0.915
  return {sqrt(clamp(rl)), sqrt(clamp(gl)), sqrt(clamp(bl))}
end
local function ckey(c)
  -- Quantize to 1/128 (~2/255, visually imperceptible on textured yarn)
  -- to collapse near-duplicate rowtone/slub/dye buckets into compact PDF streams
  local r = floor(clamp(c[1]) * 128 + 0.5) / 128
  local g = floor(clamp(c[2]) * 128 + 0.5) / 128
  local b = floor(clamp(c[3]) * 128 + 0.5) / 128
  return string.format("%.3f %.3f %.3f", r, g, b)
end
-- two decimals of a big point are a hundredth of the width of a thread;
-- integer-scaled formatting avoids >1M string.format + gsub allocations
local function f3(v)
  local n = floor(v * 100 + 0.5)
  if n == 0 then return "0" end
  local neg = ""
  if n < 0 then neg = "-"; n = -n end
  local i = n // 100
  local r = n % 100
  if r == 0 then return neg .. i end
  if r % 10 == 0 then return neg .. i .. "." .. (r // 10) end
  if r < 10 then return neg .. i .. ".0" .. r end
  return neg .. i .. "." .. r
end
local function rect(x, y, w, h)
  return f3(x) .. " " .. f3(y) .. " " .. f3(w) .. " " .. f3(h) .. " re"
end
local function seg(x1, y1, x2, y2)
  return f3(x1) .. " " .. f3(y1) .. " m " .. f3(x2) .. " " .. f3(y2) .. " l"
end
local function lum(c) return 0.299 * c[1] + 0.587 * c[2] + 0.114 * c[3] end

-- the woven grid of the last region, kept for inspection
M.last = nil

-- The slant of the twist on a horizontal yarn. A Z-twisted yarn held
-- vertically shows its fibres like the middle stroke of a Z ("/"); laid
-- horizontally, the same helix shows them the other way ("\"). Grooves on
-- vertical yarns use the shear k, those on horizontal yarns HSLANT * k.
local HSLANT = -1

-- a cheap deterministic hash in [0, 1) used for the small irregularities of
-- hand weaving (slub, waver, fringe lengths)
local function hash01(a, b2, s)
  local n = (a * 73856093 + b2 * 19349663 + s * 83492791) % 65536
  return n / 65536
end
-- a well-mixed hash in [0, 1) of three integers (version 3.5), for the
-- variations of a hand-woven cloth: hash01 above is linear in each of its
-- arguments, so that neighbouring grains, ends or blocks get values in a
-- slow ramp; it is kept for the drawings of earlier versions
local function mix01(a, b2, s)
  local h = (floor(a) * 0x9E3779B1 + floor(b2) * 0x85EBCA77 + floor(s) * 0xC2B2AE3D) & 0xFFFFFFFF
  h = h ~ (h >> 16); h = (h * 0x7FEB352D) & 0xFFFFFFFF
  h = h ~ (h >> 15); h = (h * 0x846CA68B) & 0xFFFFFFFF
  h = h ~ (h >> 16)
  return h / 4294967296
end
-- a number of mean 0 and standard deviation about 1 from three such hashes
local function gauss3(a, b2, s)
  return (mix01(a, b2, s) + mix01(a, b2, s + 1) + mix01(a, b2, s + 2) - 1.5) * 2
end

-- the number of pattern threads laid together in one shed on a pattern row
-- (grid-threads): one count per row, because all the floats of a row are
-- woven in the same shed; with 1-3 the rows mix 1, 2 and 3 threads
function M.threads_of_row(mode, row, seed)
  if mode == "2" then return 2 end
  if mode == "3" then return 3 end
  if mode == "1-3" or mode == "mixed" or mode == "auto" then
    local h = M.shaderlib.hash(row, 7, (seed or 1) + 109)   -- well mixed: rows independent
    return (h < 0.22) and 1 or ((h < 0.64) and 2 or 3)
  end
  return 1
end

-- The heavy elastica of a fringe end, in units of its length L. The end is
-- n straight segments of length h = 1/n at angles phi_1..phi_n (from +x),
-- so it cannot stretch. Its energy, in units of B / L, is
--   E = sum_j (1 / 2h) (phi_j+1 - phi_j - h kappa(jh))^2      (bending)
--     + (1 / h) (phi_1 - phi0 - (h/2) kappa(0))^2           (clamped at the hem)
--     + G h^2 sum_k (n - k + 1/2) sin phi_k                  (weight, gravity along -y)
-- with kappa the natural curvature times L and G = w L^3 / B the gravity
-- number. The equilibrium is the minimum of E, found by damped Newton steps
-- (the Hessian is tridiagonal) with the load raised in stages from the
-- unloaded shape, so the end settles into the stable shape and never into
-- a looped one. Returns the n segment angles and the largest gradient.
-- Preallocated scratch buffers for M.hang (avoids GC churn across ~2000 solves)
local _hc, _hkap, _hgr, _hdg, _hoff, _hcp, _hdp, _hd, _htrial = {}, {}, {}, {}, {}, {}, {}, {}, {}

function M.hang(G, phi0, kappa, n, init_phi)
  n = n or 20
  local sin, cos, abs = math.sin, math.cos, math.abs
  local h = 1 / n
  local invh = n
  local c, kap = _hc, _hkap
  local gr, dg, off, cp, dp, d, trial = _hgr, _hdg, _hoff, _hcp, _hdp, _hd, _htrial
  for k = 1, n do c[k] = n - k + 0.5 end
  for j = 0, n - 1 do kap[j] = kappa(j * h) end
  -- unloaded shape (used for cold-start or fallback)
  local phi = {}
  local function init_unloaded()
    phi[1] = phi0 + 0.5 * h * kap[0]
    for k = 2, n do phi[k] = phi[k - 1] + h * kap[k - 1] end
  end
  local function energy(p, g)
    local t0 = p[1] - phi0 - 0.5 * h * kap[0]
    local e = t0 * t0 * invh
    for j = 1, n - 1 do
      local q = p[j + 1] - p[j] - h * kap[j]
      e = e + q * q * (0.5 * invh)
    end
    local wsum = 0
    for k = 1, n do wsum = wsum + c[k] * sin(p[k]) end
    return e + g * h * h * wsum
  end
  local gmax = 0
  local function newton(g, maxit)
    local gh2 = g * h * h
    for _ = 1, (maxit or 60) do
      for k = 1, n do
        local gh2c = gh2 * c[k]
        gr[k] = gh2c * cos(phi[k])
        dg[k] = -gh2c * sin(phi[k])
      end
      local t = 2 * (phi[1] - phi0 - 0.5 * h * kap[0]) * invh
      gr[1] = gr[1] + t
      dg[1] = dg[1] + 2 * invh
      for j = 1, n - 1 do
        local q = (phi[j + 1] - phi[j] - h * kap[j]) * invh
        gr[j + 1] = gr[j + 1] + q
        gr[j] = gr[j] - q
        dg[j + 1] = dg[j + 1] + invh
        dg[j] = dg[j] + invh
        off[j] = -invh
      end
      gmax = 0
      for k = 1, n do
        local a = abs(gr[k])
        if a > gmax then gmax = a end
      end
      if gmax < 1e-11 then return true end
      local lambda, ok = 0, false
      for _ = 1, 40 do
        ok = true
        local b1 = dg[1] + lambda
        if b1 <= 0 then
          ok = false
        else
          cp[1] = (off[1] or 0) / b1
          dp[1] = -gr[1] / b1
          for k = 2, n do
            local bk = dg[k] + lambda - off[k - 1] * cp[k - 1]
            if bk <= 0 then ok = false break end
            cp[k] = (off[k] or 0) / bk
            dp[k] = (-gr[k] - off[k - 1] * dp[k - 1]) / bk
          end
        end
        if ok then
          d[n] = dp[n]
          for k = n - 1, 1, -1 do d[k] = dp[k] - cp[k] * d[k + 1] end
          break
        end
        lambda = (lambda == 0) and (2e-3 * invh) or (lambda * 4)
      end
      if not ok then return false end
      local e0, step = energy(phi, g), 1
      for _ = 1, 30 do
        for k = 1, n do trial[k] = phi[k] + step * d[k] end
        if energy(trial, g) <= e0 then break end
        step = step * 0.5
      end
      for k = 1, n do phi[k] = trial[k] end
    end
    return gmax < 1e-10 * (1 + g)
  end
  if G > 0 then
    -- Fast warm start from neighbouring strand when available (converges in 2-4 steps!)
    local warm_ok = false
    if init_phi and #init_phi == n then
      for k = 1, n do phi[k] = init_phi[k] end
      -- Guard against looped branch: ensure angles stay within pi of phi0
      warm_ok = newton(G, 18)
      if warm_ok then
        for k = 1, n do
          if abs(phi[k] - phi0) > math.pi then warm_ok = false break end
        end
      end
    end
    if not warm_ok then
      init_unloaded()
      local stages = {}
      local g = G
      while g > 2 do table.insert(stages, 1, g); g = g / 3 end
      table.insert(stages, 1, g)
      for _, gs in ipairs(stages) do newton(gs, 60) end
    end
  else
    init_unloaded()
  end
  return phi, gmax
end

-- for the exporters: the thread count of a row of the last cloth, and
-- whether any row has more than one thread
-- the threads of a line of floats as drawn: a row, or a column when the
-- floats run along the warp
local function last_row_threads(Lc, line)
  return M.threads_of_row(Lc.gridthreads or "1", line, Lc.warpseed)
end
-- whether the exports record bundled pattern picks: only when the floats
-- run along the weft, so that a row is one pattern pick
local function last_has_threads(Lc)
  return (Lc.gridthreads or "1") ~= "1" and (Lc.axis or "h") == "h"
end
-- the threads of the pattern pick of a row, as the exports record them: 1
-- on a row without pattern stitches, which has no pattern pick to bundle
local function last_pick_threads(Lc, row)
  local m = last_row_threads(Lc, row)
  if m == 1 then return 1 end
  local haspat = Lc.rowpattern
  if not haspat then
    haspat = {}
    local grid, isg, nr, nc = Lc.grid, Lc.isground or {}, Lc.nr, Lc.nc
    for r = 0, nr - 1 do
      local any = false
      for c = 0, nc - 1 do
        local ci = grid[c * nr + r]
        if ci and not isg[ci] then any = true break end
      end
      haspat[r] = any
    end
    Lc.rowpattern = haspat
  end
  return haspat[row] and m or 1
end

-- Relief: the light on the woven surface. The pattern floats stand above
-- the ground; their height is given by height(x, y) (in stitches, x and y
-- in stitch units), an arch along each float between its binding points
-- and a rounded crown across the yarn. Each ground stitch near a float is
-- lit by a sun (direct light, soft shadows) and a sky (ambient light,
-- occlusion), estimated as in a simple path tracer: relief.samples random
-- points in the stitch, each with one shadow ray towards a jittered point
-- of the sun and one cosine-weighted ray towards the sky, marched over the
-- height field. Distances are in rows; a column is <aspect> rows wide.
-- Returns, for each shaded cell, a brightness factor.
-- Relief: fast 2x sub-stitch height-field QMC path tracer.
-- Precomputes a flat 2*nc x 2*nr sub-stitch height map (on pinzi the odd-row
-- half-brick shift is an exact +1 sub-cell!), then evaluates direct sun soft
-- shadows and cosine-weighted sky ambient occlusion using Cranley-Patterson
-- rotated R2 / Fibonacci quasi-Monte Carlo rays with zero trig in the inner
-- loop. Returns:
--   light : per-stitch brightness map [idx -> b] (for SVG / PNG / M.last)
--   gmap  : 2*nc x 2*nr ground illumination map in [0, 1] (for PDF Multiply XObject)
--   pmap  : 2*nc x 2*nr pattern self-shadow / AO map in [0, 1] (for PDF Multiply XObject)
local function relieflight(grid, isground, nc, nr, R, rand, runs, merged, axis, aspect, pinzi)
  local sin, cos, tan, pi = math.sin, math.cos, math.tan, math.pi
  local h = R.height or 0.6
  local az = math.rad(R.azimuth or 135)
  local el = math.rad(R.elevation or 35)
  local spread = math.rad(R.spread or 12)
  -- R2/Fibonacci QMC converges as O(1/N) vs O(1/sqrt(N)) for white noise,
  -- so 16 QMC samples beat 64+ white-noise MC samples cleanly
  local ns = min(max(4, floor(R.samples or 8)), 16)
  local kd, ka = 0.65, 0.35
  local W, Hn = nc * 2, nr * 2
  local Nsub = W * Hn
  local Hgrid = {}
  local Rgrid = {}
  for i = 0, Nsub - 1 do Hgrid[i] = 0 end

  -- 1. Precompute 2x sub-stitch height grid (zero trig during ray marching)
  if merged and runs then
    for _, run in ipairs(runs) do
      if axis == "h" then
        local r = run.fixed
        local sh = pinzi and (r % 2) or 0
        local sxa = run.a * 2 + sh
        local sxb = min(W - 1, (run.b + 1) * 2 + sh - 1)
        local sy0, sy1 = r * 2, r * 2 + 1
        local ties = run.ties
        local nties = #ties
        for sx = sxa, sxb do
          if sx >= 0 then
            local along = (sx - sh + 0.5) * 0.5
            local p0, p1 = run.a, run.b + 1
            for ti = 1, nties do
              local pt = ties[ti] + 0.5
              if pt <= along then p0 = pt else p1 = pt; break end
            end
            local u = (along - p0) / (p1 - p0)
            local ha = h * (0.32 + 0.68 * (sin(pi * u) ^ 0.45)) * 0.88
            local i0, i1 = sy0 * W + sx, sy1 * W + sx
            if ha > Hgrid[i0] then Hgrid[i0] = ha end
            if ha > Hgrid[i1] then Hgrid[i1] = ha end
            Rgrid[i0] = true
            Rgrid[i1] = true
          end
        end
      else
        local c = run.fixed
        local sya = run.a * 2
        local syb = min(Hn - 1, (run.b + 1) * 2 - 1)
        local sx0, sx1 = c * 2, c * 2 + 1
        local ties = run.ties
        local nties = #ties
        for sy = sya, syb do
          if sy >= 0 then
            local along = (sy + 0.5) * 0.5
            local p0, p1 = run.a, run.b + 1
            for ti = 1, nties do
              local pt = ties[ti] + 0.5
              if pt <= along then p0 = pt else p1 = pt; break end
            end
            local u = (along - p0) / (p1 - p0)
            local ha = h * (0.32 + 0.68 * (sin(pi * u) ^ 0.45)) * 0.88
            local i0, i1 = sy * W + sx0, sy * W + sx1
            if ha > Hgrid[i0] then Hgrid[i0] = ha end
            if ha > Hgrid[i1] then Hgrid[i1] = ha end
            Rgrid[i0] = true
            Rgrid[i1] = true
          end
        end
      end
    end
  else
    for c = 0, nc - 1 do
      for r = 0, nr - 1 do
        local ci = grid[c * nr + r]
        if ci and not isground[ci] then
          local sh = pinzi and (r % 2) or 0
          local sx0 = c * 2 + sh
          local sy0 = r * 2
          for dy = 0, 1 do
            local rowbase = (sy0 + dy) * W
            for dx = 0, 1 do
              local sx = sx0 + dx
              if sx >= 0 and sx < W then
                Hgrid[rowbase + sx] = h
                Rgrid[rowbase + sx] = true
              end
            end
          end
        end
      end
    end
  end

  -- 2. Mark ground sub-cells within shadow reach of any raised sub-cell
  local near = {}
  local reach_y = min(ceil(h / tan(math.rad(10))) * 2 + 2, 10)
  local reach_x = ceil(reach_y / aspect)
  for sy = 0, Hn - 1 do
    local rowbase = sy * W
    for sx = 0, W - 1 do
      if Rgrid[rowbase + sx] then
        local y0 = max(0, sy - reach_y)
        local y1 = min(Hn - 1, sy + reach_y)
        local x0 = max(0, sx - reach_x)
        local x1 = min(W - 1, sx + reach_x)
        for yy = y0, y1 do
          local rb = yy * W
          for xx = x0, x1 do near[rb + xx] = true end
        end
      end
    end
  end

  -- 3. Precompute QMC ray step tables (zero trig in the per-pixel march loop!)
  local dt = 0.16
  local inv_a2 = 2 / aspect
  local sun_dx, sun_dy, sun_dz = {}, {}, {}
  local sky_dx, sky_dy, sky_dz = {}, {}, {}
  -- Golden-ratio Fibonacci / R2 quasi-random directions
  local phi_g = 0.6180339887498949
  local r2_a = 0.7548776662466927
  local r2_b = 0.5698402909980532
  -- 8 scrambled direction sets (Cranley-Patterson rotation per cell prevents banding)
  local NSET = 8
  for set = 0, NSET - 1 do
    local sdx, sdy, sdz = {}, {}, {}
    local kdx, kdy, kdz = {}, {}, {}
    local j1 = (set * r2_a) % 1
    local j2 = (set * r2_b) % 1
    local rot = set * (2 * pi / NSET)
    for s = 1, ns do
      -- Sun ray (R2 jittered within cone of width spread)
      local u1 = ((s * r2_a + j1) % 1) - 0.5
      local u2 = ((s * r2_b + j2) % 1) - 0.5
      local a = az + u1 * spread
      local e = max(0.06, el + u2 * spread)
      sdx[s] = cos(a) * inv_a2 * dt
      sdy[s] = sin(a) * 2 * dt
      sdz[s] = tan(e) * dt
      -- Sky ray (cosine-weighted Fibonacci hemisphere)
      local u = (s - 0.5) / ns
      local st = sqrt(u)
      local ct = sqrt(max(0, 1 - u))
      local ang = 2 * pi * ((s * phi_g) % 1) + rot
      kdx[s] = cos(ang) * inv_a2 * dt
      kdy[s] = sin(ang) * 2 * dt
      kdz[s] = (ct / max(st, 1e-3)) * dt
    end
    sun_dx[set], sun_dy[set], sun_dz[set] = sdx, sdy, sdz
    sky_dx[set], sky_dy[set], sky_dz[set] = kdx, kdy, kdz
  end

  local gmap = {}
  local pmap = {}
  for i = 0, Nsub - 1 do gmap[i] = 1; pmap[i] = 1 end

  local sin_el = sin(el)
  local total = kd * sin_el + ka
  local kd_w = kd * sin_el / (ns * total)
  local ka_w = ka / (ns * total)
  local maxsteps = floor(5.2 / dt)

  for idx in pairs(near) do
    local sy = idx // W
    local sx = idx - sy * W
    local set = ((sx * 7 + sy * 13) % NSET)
    local sdx, sdy, sdz = sun_dx[set], sun_dy[set], sun_dz[set]
    local kdx, kdy, kdz = sky_dx[set], sky_dy[set], sky_dz[set]
    local px0 = sx + 0.5
    local py0 = sy + 0.5

    if not Rgrid[idx] then
      local sun_v, sky_v = 0, 0
      for s = 1, ns do
        -- Sun ray march
        local fx, fy, fz = px0 + sdx[s] * 0.6, py0 + sdy[s] * 0.6, 0.02 + sdz[s] * 0.6
        local sx_step, sy_step, sz_step = sdx[s], sdy[s], sdz[s]
        local hit = false
        for _ = 1, maxsteps do
          if fz > h then break end
          local ix, iy = floor(fx), floor(fy)
          if ix < 0 or ix >= W or iy < 0 or iy >= Hn then break end
          if Hgrid[iy * W + ix] > fz then hit = true break end
          fx, fy, fz = fx + sx_step, fy + sy_step, fz + sz_step
        end
        if not hit then sun_v = sun_v + 1 end
        -- Sky ray march
        fx, fy, fz = px0 + kdx[s] * 0.6, py0 + kdy[s] * 0.6, 0.02 + kdz[s] * 0.6
        sx_step, sy_step, sz_step = kdx[s], kdy[s], kdz[s]
        hit = false
        for _ = 1, maxsteps do
          if fz > h then break end
          local ix, iy = floor(fx), floor(fy)
          if ix < 0 or ix >= W or iy < 0 or iy >= Hn then break end
          if Hgrid[iy * W + ix] > fz then hit = true break end
          fx, fy, fz = fx + sx_step, fy + sy_step, fz + sz_step
        end
        if not hit then sky_v = sky_v + 1 end
      end
      gmap[idx] = kd_w * sun_v + ka_w * sky_v
    else
      -- Raised pattern float self-shadowing & concave-corner ambient occlusion
      local z0 = Hgrid[idx] + 0.04
      if z0 < h then
        local ns_p = min(ns, 8)
        local sun_v, sky_v = 0, 0
        for s = 1, ns_p do
          local fx, fy, fz = px0 + sdx[s] * 1.1, py0 + sdy[s] * 1.1, z0 + sdz[s] * 1.1
          local sx_step, sy_step, sz_step = sdx[s], sdy[s], sdz[s]
          local hit = false
          for _ = 1, 14 do
            if fz > h then break end
            local ix, iy = floor(fx), floor(fy)
            if ix < 0 or ix >= W or iy < 0 or iy >= Hn then break end
            if Hgrid[iy * W + ix] > fz then hit = true break end
            fx, fy, fz = fx + sx_step, fy + sy_step, fz + sz_step
          end
          if not hit then sun_v = sun_v + 1 end
          fx, fy, fz = px0 + kdx[s] * 1.1, py0 + kdy[s] * 1.1, z0 + kdz[s] * 1.1
          sx_step, sy_step, sz_step = kdx[s], kdy[s], kdz[s]
          hit = false
          for _ = 1, 10 do
            if fz > h then break end
            local ix, iy = floor(fx), floor(fy)
            if ix < 0 or ix >= W or iy < 0 or iy >= Hn then break end
            if Hgrid[iy * W + ix] > fz then hit = true break end
            fx, fy, fz = fx + sx_step, fy + sy_step, fz + sz_step
          end
          if not hit then sky_v = sky_v + 1 end
        end
        local b_p = (kd * sin_el * (sun_v / ns_p) + ka * (sky_v / ns_p)) / total
        -- Keep pattern self-shadow gentle (max ~18% darkening) so vivid dyes never muddy
        pmap[idx] = 0.82 + 0.18 * b_p
      end
    end
  end

  -- 4. Gentle 3-tap separable smoothing on ground shadows (eliminates QMC variance)
  local gtmp = {}
  for sy = 0, Hn - 1 do
    local rb = sy * W
    for sx = 0, W - 1 do
      local c0 = gmap[rb + sx]
      local cl = (sx > 0) and gmap[rb + sx - 1] or c0
      local cr = (sx + 1 < W) and gmap[rb + sx + 1] or c0
      gtmp[rb + sx] = 0.16 * cl + 0.68 * c0 + 0.16 * cr
    end
  end
  for sy = 0, Hn - 1 do
    local rb = sy * W
    local rbu = (sy + 1 < Hn) and ((sy + 1) * W) or rb
    local rbd = (sy > 0) and ((sy - 1) * W) or rb
    for sx = 0, W - 1 do
      gmap[rb + sx] = 0.16 * gtmp[rbd + sx] + 0.68 * gtmp[rb + sx] + 0.16 * gtmp[rbu + sx]
    end
  end

  -- 5. Downsample per-stitch brightness map for SVG / PNG / M.last compatibility
  local light = {}
  for c = 0, nc - 1 do
    for r = 0, nr - 1 do
      local i00 = (r * 2) * W + (c * 2)
      local avg = 0.25 * (gmap[i00] + gmap[i00 + 1] + gmap[i00 + W] + gmap[i00 + W + 1])
      if avg < 0.999 then light[c * nr + r] = avg end
    end
  end
  return light, gmap, pmap
end

------------------------------------------------------------------------
-- The loom: floats, binding points and the weavability screening
------------------------------------------------------------------------
-- Is the stitch (c, r) a binding point of a long float? The points are
-- staggered from pick to pick: on the diagonals c + r = 0 (mod L + 1) as
-- in a twill, spread out as in a satin, or every other stitch (tabby).
local function is_tie(c, r, L, pattern)
  local period = L + 1
  if pattern == "tabby" then
    return (c + r) % 2 == 0
  elseif pattern == "satin" then
    local step = (period % 2 == 1) and 2 or 3
    return (c + r * step) % period == 0
  elseif pattern == "none" then
    return false
  end
  return (c + r) % period == 0
end

-- The binding points of a stretch a..k of yarn along the float axis
-- ("h": along a pick; "v": along a warp end) at <fixed>, so that no part
-- of it is longer than L stitches. A binding point is never the first or
-- last stitch of the stretch, and is natural where is_tie places one, or
-- forced where the stretch would otherwise grow longer than L.
-- With top-bottom symmetry the natural binding points of row r are those
-- of row tiefold - 1 - r in the upper half, so that rows that mirror each
-- other are bound alike (and their sheds can share a pattern rod).
-- With left-right symmetry of the binding points (tieaxis, tie-symmetry
-- = mirror) a stretch along a pick is bound symmetrically about the
-- vertical axis of its motif, or of the cloth: the natural points are
-- staggered by the distance from the axis instead of the column, and the
-- stretch is scanned outwards from the axis, so that a stretch and its
-- mirror image are bound at mirrored stitches and a stretch across the
-- axis is bound symmetrically about it. A float along a warp end is
-- scanned outwards from the middle row of a top-bottom symmetric cloth.
local tiefold = nil
local tieaxis = nil   -- {map, nc, nr, cloth, pinzi} with tie-symmetry = mirror

-- twice the distance of column c from the axis m / 2, halved and rounded
-- down: 0, 1, 2, ... outwards from the axis on both sides
local function axisdist(c, m)
  local d = abs(2 * c - m)
  return (d - d % 2) // 2
end

-- the axis (m) of a stretch along a pick (axis "h": columns a..k of row
-- fixed) or of the column of a stretch along a warp end ("v"): that of
-- its motif if all its stitches belong to one motif, otherwise that of
-- the cloth. A back float (back = true) takes the stitches of the face at
-- its two ends. On a pinzi lattice the odd rows are shifted by half a
-- stitch, and the mirror of column c is m - 1 - c there.
local function runaxis(a, k, fixed, axis, back)
  local T = tieaxis
  local map, nr = T.map, T.nr
  local function cell(t)
    if axis == "h" then return t * nr + fixed end
    return fixed * nr + t
  end
  local m, set = nil, false
  local function see(t)
    local v = map[cell(t)]
    if v == nil then return end
    if not set then m, set = v, true
    elseif v ~= m then m = false end
  end
  if back then
    if a - 1 >= 0 then see(a - 1) end
    see(k + 1)
  else
    for t = a, k do see(t) end
  end
  if not m then m = T.cloth end
  if axis == "h" and T.pinzi then m = m - (fixed % 2) end
  return m
end

-- one side of a stretch: from p towards its last stitch E in steps of s,
-- with <len> stitches already in the open part of the stretch
local function tiescan(ties, p, E, s, len, L, natural)
  while (E - p) * s >= 1 do
    local rem = (E - p) * s
    local nat = len >= 2 and rem >= 2 and natural(p)
    local force = len >= L or (rem == 1 and len + 2 > L)
    if nat or force then
      ties[#ties + 1] = p
      len = 0
    else
      len = len + 1
    end
    p = p + s
  end
end

-- a stretch a..k across the axis m / 2: pairs of binding points at equal
-- distances on both sides until one side ends, then each side alone
local function tiejoint(ties, a, k, m, L, natural)
  local lo, hi, len
  if m % 2 == 0 then lo, hi, len = m // 2 - 1, m // 2 + 1, 1   -- a centre stitch
  else lo, hi, len = (m - 1) // 2, (m + 1) // 2, 0 end
  while lo > a and hi < k do
    local remL, remR = lo - a, k - hi
    local nat = len >= 2 and remL >= 2 and remR >= 2 and natural(lo)
    local force = len + 2 + ((remL == 1) and 1 or 0) + ((remR == 1) and 1 or 0) > L
    if nat or force then
      ties[#ties + 1] = lo
      ties[#ties + 1] = hi
      tiescan(ties, lo - 1, a, -1, 0, L, natural)
      tiescan(ties, hi + 1, k, 1, 0, L, natural)
      return
    end
    len, lo, hi = len + 2, lo - 1, hi + 1
  end
  -- one side has ended: the rest of it belongs to the open stretch
  if lo <= a and hi >= k then
    -- three stitches about a centre stitch and L = 2: bind the centre
    if m % 2 == 0 and k - a + 1 > L and a < m // 2 and m // 2 < k then
      ties[#ties + 1] = m // 2
    end
  elseif hi < k then
    tiescan(ties, hi, k, 1, len + max(0, lo - a + 1), L, natural)
  elseif lo > a then
    tiescan(ties, lo, a, -1, len + max(0, k - hi + 1), L, natural)
  end
end

local function tiesof(a, k, fixed, axis, L, pattern, back)
  local ties = {}
  -- with pattern "none" there are no natural binding points, only those
  -- that keep each stretch within L stitches
  if L <= 0 or k - a + 1 <= L then return ties end
  local m, natural
  if axis == "h" then
    local r = fixed
    if tiefold then r = min(r, tiefold - 1 - r) end
    if tieaxis then
      m = runaxis(a, k, fixed, axis, back)
      natural = function(p) return is_tie(axisdist(p, m), r, L, pattern) end
    else
      natural = function(p) return is_tie(p, r, L, pattern) end
    end
  else
    local c = fixed
    if tieaxis then
      c = axisdist(c, runaxis(a, k, fixed, axis, back))
      if tiefold then m = tiefold - 1 end
    end
    natural = function(p)
      local r = p
      if tiefold then r = min(r, tiefold - 1 - r) end
      return is_tie(c, r, L, pattern)
    end
  end
  if not m then
    tiescan(ties, a + 1, k, 1, 1, L, natural)        -- from left to right
  elseif 2 * k < m then
    tiescan(ties, k - 1, a, -1, 1, L, natural)       -- left of the axis
  elseif 2 * a > m then
    tiescan(ties, a + 1, k, 1, 1, L, natural)        -- right of the axis
  else
    tiejoint(ties, a, k, m, L, natural)
  end
  table.sort(ties)
  return ties
end

-- for the checks in tests/librocade-symmetry.lua
M.testing = {
  tiesof = tiesof,
  settieaxis = function(t) tieaxis = t end,
  settiefold = function(f) tiefold = f end,
}

-- The floats: maximal runs of one pattern colour along the float axis
-- ("h": supplementary weft, along a pick; "v": along a warp end), each
-- with its binding points (ties) so that no stretch is longer than L
-- stitches. Returns the runs and a map from cell to run.
local function build_runs(grid, isground, nc, nr, axis, L, pattern)
  local runs, cellrun = {}, {}
  local outer = (axis == "h") and nr or nc
  local inner = (axis == "h") and nc or nr
  local function at(k, fixed)
    if axis == "h" then return k * nr + fixed end
    return fixed * nr + k
  end
  for fixed = 0, outer - 1 do
    local k = 0
    while k < inner do
      local ci = grid[at(k, fixed)]
      if ci and not isground[ci] then
        local a = k
        while k + 1 < inner and grid[at(k + 1, fixed)] == ci do k = k + 1 end
        local run = {fixed = fixed, a = a, b = k, ci = ci,
                     ties = tiesof(a, k, fixed, axis, L, pattern)}
        runs[#runs + 1] = run
        for t = a, k do cellrun[at(t, fixed)] = run end
      end
      k = k + 1
    end
  end
  return runs, cellrun
end

-- the pins of a run: its two ends and the middle of each binding point
local function pins(run)
  local p = {run.a}
  for _, t in ipairs(run.ties) do p[#p + 1] = t + 0.5 end
  p[#p + 1] = run.b + 1
  return p
end

-- loom-strict=enforce: each pick keeps its K most used pattern colours;
-- a stitch of any other colour takes the nearest kept colour
local function enforce(grid, isground, colours, nc, nr, K)
  for r = 0, nr - 1 do
    local count, list = {}, {}
    for c = 0, nc - 1 do
      local ci = grid[c * nr + r]
      if ci and not isground[ci] then
        if not count[ci] then count[ci] = 0; list[#list + 1] = ci end
        count[ci] = count[ci] + 1
      end
    end
    if #list > K then
      table.sort(list, function(u, v) return count[u] > count[v] end)
      local keep = {}
      for i = 1, K do keep[list[i]] = true end
      for c = 0, nc - 1 do
        local ci = grid[c * nr + r]
        if ci and not isground[ci] and not keep[ci] then
          local best, bd = list[1], math.huge
          for i = 1, K do
            local a, b = colours[ci], colours[list[i]]
            local d = (a[1] - b[1]) ^ 2 + (a[2] - b[2]) ^ 2 + (a[3] - b[3]) ^ 2
            if d < bd then best, bd = list[i], d end
          end
          grid[c * nr + r] = best
        end
      end
    end
  end
end

-- The yarns: pattern colours that differ only by dye tone (within 0.12
-- in rgb) are one yarn. Returns the yarn of each colour and the first
-- colour of each yarn.
local function yarnsof(colours, isground)
  local yarn, reps = {}, {}
  for ci, c in ipairs(colours) do
    if not isground[ci] then
      for _, rp in ipairs(reps) do
        local q = colours[rp]
        if (c[1] - q[1]) ^ 2 + (c[2] - q[2]) ^ 2 + (c[3] - q[3]) ^ 2 < 0.0144 then
          yarn[ci] = yarn[rp]
          break
        end
      end
      if not yarn[ci] then reps[#reps + 1] = ci; yarn[ci] = #reps end
    end
  end
  return yarn, reps
end

-- The back of the cloth. Along each pick (axis "h"; along each warp end
-- for "v") a pattern yarn is carried behind the ground from one of its
-- stitches on the face to the next while they are at most <carry>
-- stitches apart: one bobbin pass, and a back float over each gap. A
-- longer gap breaks the yarn (discontinuous weft): the pass ends, the
-- yarn turns into the next pick or is cut, and another bobbin takes
-- over. Long back floats are tied down like the floats of the face.
-- Returns the back floats (runs with ties), the passes (fixed, a, b, ci,
-- yarn) and, for each pass, its turn into a pass of the next pick
-- (pass.next) or none (a cut end).
local function backruns(grid, isground, nc, nr, axis, L, pattern, carry, yarn)
  -- carry: a number, or a table of the carry of each pick (loom-strict=enforce)
  local function carryof(fixed)
    if type(carry) == "table" then return carry[fixed] or carry.default end
    return carry
  end
  local outer = (axis == "h") and nr or nc
  local inner = (axis == "h") and nc or nr
  local function at(k, fixed)
    if axis == "h" then return k * nr + fixed end
    return fixed * nr + k
  end
  local floats, passes, byline = {}, {}, {}
  for fixed = 0, outer - 1 do
    local open, line = {}, {}
    local cy = carryof(fixed)
    for k = 0, inner - 1 do
      local ci = grid[at(k, fixed)]
      if ci and not isground[ci] then
        local y = yarn[ci]
        local p = open[y]
        if p and k - p.b <= cy then
          if k - p.b > 1 then
            local a, b = p.b + 1, k - 1
            floats[#floats + 1] = {fixed = fixed, a = a, b = b, ci = p.last,
                                   yarn = y, ties = tiesof(a, b, fixed, axis, L, pattern, true)}
          end
          p.b, p.last = k, ci
        else
          p = {fixed = fixed, a = k, b = k, ci = ci, last = ci, yarn = y}
          open[y] = p
          passes[#passes + 1] = p
          line[#line + 1] = p
        end
      end
    end
    byline[fixed] = line
  end
  -- a bobbin weaves its area to and fro: on even picks it ends at the
  -- high side and turns there into the next pick, on odd picks at the low
  -- side; it turns into a pass of the same yarn whose end on that side is
  -- within its reach (the yarn is carried behind the ground between them)
  for fixed = 0, outer - 2 do
    local hi = (fixed % 2 == 0)
    local cy = carryof(fixed)
    for _, p in ipairs(byline[fixed]) do
      for _, q in ipairs(byline[fixed + 1]) do
        local d = hi and abs(q.b - p.b) or abs(q.a - p.a)
        if not q.prev and q.yarn == p.yarn and d <= cy
           and q.a <= p.b + cy and q.b >= p.a - cy then
          p.next, q.prev, p.hi = q, p, hi
          break
        end
      end
    end
  end
  return floats, passes
end

-- loom-strict=enforce, for bobbin passes: the carry of each pick. A pick
-- that needs more than <limit> bobbin passes with the carry <carry>
-- carries its yarns over the shortest longer gaps as well, behind the
-- ground, until it needs no more than <limit> (or one pass per yarn).
-- Returns a table of carries by pick, with the field default.
local function pickcarry(grid, isground, nc, nr, yarn, carry, limit)
  local rc = {default = carry}
  for r = 0, nr - 1 do
    local last, gaps, passes = {}, {}, 0
    for c = 0, nc - 1 do
      local ci = grid[c * nr + r]
      if ci and not isground[ci] then
        local y = yarn[ci]
        if last[y] and c - last[y] > carry then gaps[#gaps + 1] = c - last[y] end
        if not last[y] or c - last[y] > carry then passes = passes + 1 end
        last[y] = c
      end
    end
    if passes > limit and #gaps > 0 then
      table.sort(gaps)
      local k = min(passes - limit, #gaps)
      rc[r] = gaps[k]
    end
  end
  return rc
end

-- The weavability screening: an estimate, from the stitch grid, of what
-- the cloth asks of a hand weaver. Per pick (stitch row): the number of
-- pattern colours and of bobbin passes (see below), and the pattern shed,
-- in which each stitch is plain ground (0), a float of pattern yarn (1), a
-- binding point of a float (2) or a tie-down of a back float (3); the
-- number of distinct sheds estimates the pattern rods needed to store
-- them. carry: a number or a table of carries by pick (see pickcarry);
-- faceties, backties: the binding points of the face and the tie-downs of
-- the back, by cell.
local function screen(grid, isground, nc, nr, b, runs, axis, carry, colours,
                      faceties, backties)
  local function carryof(r)
    if type(carry) == "table" then return carry[r] or carry.default end
    return carry or 12
  end
  -- colours that differ only by dye tone (within 0.12 in rgb) are one yarn
  local yarn = yarnsof(colours, isground)
  local A = {ends = nc * b, picks = nr * b, rows = nr, colours = 0,
             passes = 0, worst = 0, sheds = 0, floats = #runs, ties = 0,
             longest = 0, patternrows = 0, carried = 0}
  local masks, shedkey = {}, {}
  for r = 0, nr - 1 do
    local seen, ncol, m, any = {}, 0, {}, false
    for c = 0, nc - 1 do
      local i = c * nr + r
      local ci = grid[i]
      if ci and isground[ci] then ci = nil end
      if ci then
        any = true
        local y = yarn[ci]
        if not seen[y] then seen[y] = true; ncol = ncol + 1 end
        m[#m + 1] = faceties[i] and "2" or "1"
      else
        m[#m + 1] = backties[i] and "3" or "0"
      end
    end
    if any then
      A.patternrows = A.patternrows + 1
      local key = table.concat(m)
      if not masks[key] then masks[key] = true; A.sheds = A.sheds + 1 end
      shedkey[r] = key
    end
    -- bobbin passes: a colour is carried across the pick, behind the
    -- ground, while its gaps are at most the carry of the pick; a longer
    -- gap needs another bobbin (discontinuous supplementary weft)
    local last, npass, cy = {}, 0, carryof(r)
    for c = 0, nc - 1 do
      local ci = grid[c * nr + r]
      if ci and not isground[ci] then
        local y = yarn[ci]
        if not last[y] or c - last[y] > cy then
          npass = npass + 1
        elseif c - last[y] > 1 then
          A.carried = max(A.carried, c - last[y] - 1)
        end
        last[y] = c
      end
    end
    if ncol > A.colours then A.colours = ncol end
    if npass > A.passes then A.passes = npass; A.worst = r end
  end
  -- the longest stretch of a float between binding points, in stitches
  for _, run in ipairs(runs) do
    A.ties = A.ties + #run.ties
    local prev = run.a - 1
    for _, t in ipairs(run.ties) do
      A.longest = max(A.longest, t - prev - 1)
      prev = t
    end
    A.longest = max(A.longest, run.b - prev)
  end
  A.axis = axis
  return A, shedkey
end

-- threads: draw thread texture (false: flat cells, no gaps)
-- direction: "v" or "h", the direction of the floats
-- relief: nil, or a table {depth, height, azimuth, elevation, samples}
-- opts: maxfloat (0: every stitch a separate float, as in version 1.1),
--   tie (twill, satin, tabby, none), strict (off, warn, enforce),
--   pickcolours, pickpasses (the limits of loom-strict)
------------------------------------------------------------------------
-- The design check (version 3.6)
------------------------------------------------------------------------
-- Rules that keep a design balanced and weavable by hand, from the
-- artisans' review of a satellite design (17 Dec 2026): the motifs too
-- small for the cloth, which looked empty; the stars too dense to weave
-- and more than an accent; a design that only a jacquard loom could
-- weave; motifs that should stand apart, each in its place on a grid; and
-- a chart that must be drawn on brick paper (品字格) before weaving. The
-- values are starting values, to be agreed with the artisans, as those of
-- the weaving plan (M.bookletlimits); M.designrules holds them.
-- Calibration (17 Dec 2026): the satellite design that the artisans
-- found too empty has an empty stretch of the pane 1.54 times as wide as
-- its motifs are tall, a median motif 32 per cent of the pane's height
-- filling 19 per cent of its cell, seeds 78 per cent of the pane's
-- pattern every 4.2 mm, on stitches of 0.42 mm. The cloths of the package
-- with four figures (every density, heritage composition, pinzi,
-- mirrored; 40 cloths) have empty stretches of 0.55 to 1.03 times the
-- motifs' height, the heritage, pinzi and kids examples 1.00 to 1.26;
-- seeds at most 17 per cent, motifs within their cells (at most 2 per
-- cent outside), left-right difference at most 0.24, size ratio at most
-- 1.62. Accents on a photographed cloth with birds are about 15 mm apart;
-- the hand-woven grain measures 1.1 mm, a brick of two stitches of 0.57 mm.
local RULES = {
  gap = 1.45,         -- the largest empty square of the pane over the motifs' height, at most
  fill = 0.12,        -- the box of a motif over its cell of the pane, at least
  height = 0.25,      -- the height of a motif over the pane, at least
  accent = 0.35,      -- the seeds' share of the pattern of the pane, at most
  seedmm = 8,         -- the pitch of the seed lattice in mm, at least
  spill = 0.05,       -- the share of a motif outside its cell, at most
  balance = 0.35,     -- (left - right) / (left + right) of the motifs, at most
  sizes = 1.8,        -- the tallest motif over the smallest, at most
  floatmm = 10,       -- the longest float on the face, mm (as the weaving plan)
  stitchmm = 0.5,     -- the stitch, mm, at least (a brick of 1 mm)
}
M.designrules = RULES

local function designcheck(S, grid, isground, nc, nr, A, lang, loom)
  local R = M.designrules
  local P = S.P
  local km = S.kindmap or {}
  local zh = (lang == "zh")
  local issues, metrics = {}, {}
  local function issue(level, id, en, cn, fix_en, fix_zh)
    -- the same fault in both halves of a mirrored cloth is reported once
    for _, it in ipairs(issues) do
      if it.id == id and it.text == (zh and cn or en) then return end
    end
    issues[#issues + 1] = {level = level, id = id, text = zh and cn or en,
      fix = zh and fix_zh or fix_en}
  end
  local function col(x) return floor((x - S.x0) / P + (S.trim and 0.1 or 1e-6)) end
  local function row(y) return floor((y - S.y0) / P + (S.trim and 0.1 or 1e-6)) end
  local pinzi = (S.lattice == "pinzi")
  -- the grain: a stitch, or a brick of two stitches on a pinzi lattice
  local grainmm = P * 10 * (pinzi and 2 or 1)
  metrics.grainmm = grainmm
  for _, D in ipairs(S.design or {}) do
    local c0, c1 = max(0, col(D.box[1])), min(nc - 1, col(D.box[3] - (S.trim and 0.2 * P or 1e-6)))
    local r0, r1 = max(0, row(D.box[2])), min(nr - 1, row(D.box[4] - (S.trim and 0.2 * P or 1e-6)))
    local W, H = c1 - c0 + 1, r1 - r0 + 1
    metrics.pane = {W = W, H = H, c0 = c0, r0 = r0, kind = D.kind}
    -- the stitches of each motif and of the seeds
    local figs, nseed, nfig, npat = {}, 0, 0, 0
    local key = {}
    for k, cx in ipairs(D.cells) do key[k] = cx end
    local function whose(tag)
      for k, cx in ipairs(key) do if abs(tag - cx) < 1e-3 then return k end end
      return nil
    end
    local axis = (c0 + c1) / 2
    local left, right = 0, 0
    local sheds = {}
    for r = r0, r1 do
      local m = {}
      for c = c0, c1 do
        local i = c * nr + r
        local v = grid[i]
        local pat = v and not isground[v]
        m[#m + 1] = pat and "1" or "0"
        if pat then
          npat = npat + 1
          local t = km[i]
          if t == "seed" then
            nseed = nseed + 1
          elseif type(t) == "number" then
            nfig = nfig + 1
            if c < axis then left = left + 1 elseif c > axis then right = right + 1 end
            local k = whose(t)
            if k then
              local f = figs[k]
              if not f then f = {n = 0, out = 0, cs = {}, rs = {}}; figs[k] = f end
              f.n = f.n + 1
              f.cs[f.n], f.rs[f.n] = c, r
            end
          end
        end
      end
      sheds[table.concat(m)] = true
    end
    local nsheds = 0
    for _ in pairs(sheds) do nsheds = nsheds + 1 end
    metrics.sheds = nsheds
    -- the share of the pane that carries pattern
    metrics.cover = npat / (W * H)
    -- (version 3.6) motifs that touch what is not theirs: a stitch of a
    -- motif next to (or under) a stitch of a separator, a band, the edge
    -- of the pane or another motif, or on the first or last column of the
    -- pane, against the selvedge; such contacts read as one shape where
    -- the weaver needs two
    local touch, tfig, tside = 0, 0, 0
    -- the warp stripes (separators of stripes) are obstacles too
    local stripe = {}
    for _, st in ipairs(S.stripes or {}) do
      for r = max(r0, st.r0), min(r1, st.r1) do stripe[st.c * nr + r] = true end
    end
    for i, t in pairs(km) do
      -- (the motifs of a figure pane and of an interlocking pane, which
      -- keep clear of its outlines: medallions are meant to touch)
      if type(t) == "number" and (D.kind == "figures" or D.kind == "interlock") then
        local v = grid[i]
        if v and not isground[v] then
          local c, r = i // nr, i % nr
          local hit = false
          if c <= c0 or c >= c1 then tside = tside + 1; hit = true end
          if not hit then
            for dc = -1, 1 do
              if stripe[(c + dc) * nr + r] then hit = true end
            end
          end
          for dc = -1, 1 do
            for dr = -1, 1 do
              -- (in an interlocking pane on a pinzi lattice only the
              -- bricks that do adjoin count: of the three nearest above
              -- and below, two)
              local far = pinzi and D.kind == "interlock" and dr ~= 0
                and abs(dc + roff(S.lattice, r + dr) - roff(S.lattice, r)) > 0.75
              if (dc ~= 0 or dr ~= 0) and not hit and not far then
                local cc, rr = c + dc, r + dr
                if cc >= 0 and cc < nc and rr >= 0 and rr < nr then
                  local j = cc * nr + rr
                  local w = grid[j]
                  if w and not isground[w] then
                    local u = km[j]
                    if type(u) == "number" then
                      if abs(u - t) > 1e-3 then tfig = tfig + 1; hit = true end
                    elseif u ~= "seed" then
                      hit = true
                    end
                  end
                end
              end
            end
          end
          if hit then touch = touch + 1 end
        end
      end
    end
    metrics.touch, metrics.touchfig, metrics.touchside = touch, tfig, tside
    -- motifs outside their cells (also those whose axis is in no cell)
    for i, t in pairs(km) do
      if type(t) == "number" then
        local k = whose(t)
        local c, r = i // nr, i % nr
        local f = k and figs[k]
        if f then
          local half = 0.5 * D.cellw / P
          local cc = (key[k] - S.x0) / P
          -- (version 4: a pane of several rows of motifs has a box for each;
          -- the motifs of the other rows are theirs)
          local own = true
          for _, E in ipairs(S.design) do
            if E ~= D and E.kind == "figures" and r >= row(E.box[2]) and r <= row(E.box[4] - 0.2 * P) then
              own = false
            end
          end
          if own and (c < cc - half - 0.5 or c > cc + half - 0.5 or r < r0 or r > r1) then
            f.out = f.out + 1
          end
        end
      end
    end
    metrics.figures, metrics.seeds = nfig, nseed
    if D.kind == "interlock" and touch > 0 then
      issue("error", "touch",
        string.format("A motif touches the outlines of its cell or the edge of the pane (%d stitches): "
          .. "the weaver would read them as one shape.", touch),
        string.format("有图案碰到所在格子的轮廓线或图框边缘（%d 针）：织工会把它们看成一个形状。", touch),
        "use larger cells (interlock-cell), a simpler motif, or line-weight=1",
        "用更大的格子（interlock-cell）、更简单的图案，或 line-weight=1")
    end
    if D.kind == "figures" and #D.cells > 0 then
      local cellW = D.cellw / P
      local fills, heights, widths, minh, maxh, worstspill = {}, {}, {}, math.huge, 0, 0
      -- the box of a motif: from the 3rd to the 97th percentile of its
      -- stitches across and up, so that a thin line running out of the
      -- motif (a horizon, a tether) does not count as its size
      for k = 1, #D.cells do
        local f = figs[k]
        if f then
          table.sort(f.cs); table.sort(f.rs)
          local lo, hi = floor(0.03 * (f.n - 1)) + 1, ceil(0.97 * (f.n - 1)) + 1
          f.cl, f.cr, f.rl, f.rr = f.cs[lo], f.cs[hi], f.rs[lo], f.rs[hi]
        end
      end
      for k = 1, #D.cells do
        local f = figs[k]
        if f then
          local bw = min(f.cr, (key[k] - S.x0) / P + 0.5 * cellW) - max(f.cl, (key[k] - S.x0) / P - 0.5 * cellW) + 1
          local bh = min(f.rr, r1) - max(f.rl, r0) + 1
          fills[#fills + 1] = max(0, bw) * max(0, bh) / (cellW * H)
          heights[#heights + 1] = bh / H
          widths[#widths + 1] = max(1, bw) / cellW
          minh, maxh = min(minh, bh), max(maxh, bh)
          worstspill = max(worstspill, f.out / f.n)
        end
      end
      table.sort(fills); table.sort(heights); table.sort(widths)
      local function med(t) return (#t > 0) and t[(#t + 1) // 2] or 0 end
      metrics.fill, metrics.height = med(fills), med(heights)
      -- the largest square of the pane without a stitch of a motif (seeds
      -- and separators do not count: they are not what fills a cloth),
      -- on the page (a brick is two stitches wide), over the median
      -- height of the motifs: an empty stretch much larger than the
      -- motifs is what makes a cloth look empty
      local cw = pinzi and 2 or 1
      -- a cell without a motif is left blank on purpose (for a title):
      -- it is not an empty stretch, and the balance is not measured
      local reserved, blanks = {}, 0
      for k = 1, #D.cells do
        if not figs[k] then
          blanks = blanks + 1
          local cc = (key[k] - S.x0) / P
          for c = floor(cc - 0.5 * cellW), ceil(cc + 0.5 * cellW) do reserved[c] = true end
        end
      end
      local prev, cur = {}, {}
      local best = 0
      local NW = W * cw
      for x = 0, NW do prev[x] = 0 end
      for r = r0, r1 do
        cur[0] = 0
        for x = 1, NW do
          local c = c0 + (x - 1) // cw
          local t = km[c * nr + r]
          local v = grid[c * nr + r]
          local occupied = reserved[c] or ((type(t) == "number") and v and not isground[v])
          if occupied then
            cur[x] = 0
          else
            local m = min(prev[x], cur[x - 1], prev[x - 1]) + 1
            cur[x] = m
            if m > best then best = m end
          end
        end
        prev, cur = cur, prev
      end
      metrics.gapcm = best * P
      metrics.gap = (metrics.height > 0) and best / (metrics.height * H) or 0
      metrics.spill = worstspill
      metrics.sizes = (minh > 0 and minh < math.huge) and maxh / minh or 1
      metrics.balance = (left + right > 0) and abs(left - right) / (left + right) or 0
      if metrics.gap > R.gap or metrics.fill < R.fill or metrics.height < R.height then
        -- the fix: enlarge the motifs in place, by about the ratio of the
        -- empty stretch to its limit (and enough to reach the least height
        -- and fill); where they cannot grow that much within the pane,
        -- more cells, a grid on which each motif stands apart
        local grow = max(1, metrics.gap / R.gap, R.height / max(metrics.height, 1e-3),
                         math.sqrt(R.fill / max(metrics.fill, 1e-3)))
        local ncell = #D.cells
        -- how much the motifs can grow: in height within the pane, in
        -- width within their cells
        local wmed = (#widths > 0) and widths[(#widths + 1) // 2] or 1
        local roomh = 0.85 / max(metrics.height, 1e-3)
        local roomw = 0.95 / max(wmed, 1e-3)
        local fen, fzh = {}, {}
        -- motifs already drawn smaller to keep clear: enlarging cannot help
        if D.fit and D.fit.least < D.fit.u0 then roomw = 1; roomh = min(roomh, 1) end
        local g = min(grow, roomh, roomw)
        if g > 1.001 then
          -- the unit of a figure is a whole number of stitches, the
          -- figure scale times the usual unit, rounded: the scale that
          -- reaches the next whole unit at least
          local sc, u = D.scale or 1, D.unit or 0
          local fs
          if u > 0 then
            local nu = max(u + 1, ceil(u * g - 1e-6))
            fs = ceil(10 * sc * (nu - 0.4) / u) / 10
          else
            fs = ceil(10 * sc * g) / 10
          end
          fen[#fen + 1] = string.format("enlarge the motifs in place (figure-scale=%.1f, as the last option)", fs)
          fzh[#fzh + 1] = string.format("原地放大图案（figure-scale=%.1f，放在选项最后）", fs)
        end
        if grow > g + 1e-3 and D.fit and D.fit.least < D.fit.u0 then
          -- the cells are too narrow, or the pane too low, for the motifs
          -- at their size: fewer, wider cells or a larger cloth
          local fewer = max(1, min(ncell - 1, D.fit.cells or ncell - 1))
          fen[#fen + 1] = string.format("the motifs were drawn smaller to keep clear of the separators and "
            .. "edges: give them more room (figures=%d, a wider or taller cloth, or narrower bands)", fewer)
          fzh[#fzh + 1] = string.format("图案为避开分隔和边缘已被缩小：给它们更多空间（figures=%d、更宽或更高的织物，或更窄的边带）",
            fewer)
        elseif grow > g + 1e-3 then
          if roomh <= roomw then
            -- tall enough already: the emptiness is between the motifs
            local more = max(ncell + 1, ceil(ncell * grow / g))
            local wcm = (D.box[3] - D.box[1]) / more
            fen[#fen + 1] = string.format("set them on a grid of %d cells about %.1f cm wide (figures=%d, "
              .. "repeating or mirroring the motifs)", more, wcm, more)
            fzh[#fzh + 1] = string.format("把图案排在 %d 个约 %.1f 厘米宽的格子里（figures=%d，图案可重复或镜像）",
              more, wcm, more)
          else
            -- as wide as their cells: the emptiness is above and below
            fen[#fen + 1] = "make the pane lower (a smaller height, or wider bands)"
            fzh[#fzh + 1] = "把图框做矮一些（减小 height，或加宽边带）"
          end
        end
        D.scalefired = true
        issue("error", "scale",
          string.format("The motifs are small for the cloth: an empty stretch of %.1f cm, %.2f times the "
            .. "height of the median motif (at most %.2f); the median motif is %d%% of the height of the pane "
            .. "and fills %d%% of its cell. The cloth looks empty.",
            metrics.gapcm, metrics.gap, R.gap, floor(100 * metrics.height + 0.5),
            floor(100 * metrics.fill + 0.5)),
          string.format("图案相对于整块织物偏小：有一片 %.1f 厘米的空白，是中位图案高度的 %.2f 倍（至多 %.2f）；中位图案为图框高度的 %d%%，占其格子的 %d%%。织物显得空。",
            metrics.gapcm, metrics.gap, R.gap, floor(100 * metrics.height + 0.5),
            floor(100 * metrics.fill + 0.5)),
          table.concat(fen, ", and "), table.concat(fzh, "，并"))
      end
      if (metrics.touch or 0) > 0 then
        issue("error", "touch",
          string.format("A motif touches a separator, the edge of the pane or another motif (%d stitches): "
            .. "the weaver would read them as one shape.", metrics.touch),
          string.format("有图案碰到分隔、图框边缘或其他图案（%d 针）：织工会把它们看成一个形状。", metrics.touch),
          "use fewer, wider cells (figures), a lower figure-scale, or line-weight=1",
          "用更少、更宽的格子（figures）、更小的 figure-scale，或 line-weight=1")
      end
      -- (a note) what the fit changed so that the motifs keep clear: motifs
      -- drawn smaller than the pane would have them, separators left out;
      -- the cloth may look emptier than meant
      local Fi = D.fit
      if Fi and (Fi.least < Fi.u0 or (Fi.sepsoff or 0) > 0) and not D.scalefired then
        local pen, pzh = {}, {}
        if Fi.least < Fi.u0 then
          pen[#pen + 1] = string.format("motifs were drawn smaller (a unit of %d stitches where the pane gives %d)",
            Fi.least, Fi.u0)
          pzh[#pzh + 1] = string.format("图案被缩小（单位 %d 针，图框原为 %d 针）", Fi.least, Fi.u0)
        end
        if (Fi.sepsoff or 0) > 0 then
          pen[#pen + 1] = string.format("%d separator%s left out", Fi.sepsoff,
            Fi.sepsoff == 1 and " was" or "s were")
          pzh[#pzh + 1] = string.format("省去了 %d 个分隔", Fi.sepsoff)
        end
        local n = Fi.ncell or #D.cells
        local fewer = Fi.cells or n
        local fen, fzh
        if Fi.least < Fi.u0 and not Fi.vshrink and fewer < n then
          fen = string.format("fewer, wider cells keep the motifs at full size (figures=%d), as does a wider cloth", fewer)
          fzh = string.format("更少、更宽的格子可保持图案原大小（figures=%d），更宽的织物也可以", fewer)
        elseif Fi.least < Fi.u0 then
          fen = "a taller cloth, or narrower bands, keeps the motifs at full size (or pane-edge=none)"
          fzh = "更高的织物或更窄的边带可保持图案原大小（或 pane-edge=none）"
        else
          fen = "a larger cloth, or fewer cells, gives the motifs room for them"
          fzh = "更大的织物或更少的格子可为它们留出空间"
        end
        issue("note", "fit",
          "To keep the motifs clear of the separators, the edges of the pane and each other, "
            .. table.concat(pen, "; ") .. ".",
          "为使图案避开分隔、图框边缘和彼此，" .. table.concat(pzh, "；") .. "。",
          fen, fzh)
      end
      if metrics.spill > R.spill then
        issue("error", "spill",
          string.format("A motif runs out of its cell (%d%% of its stitches), across separators or "
            .. "other motifs: the motifs do not stand apart on a grid.", floor(100 * metrics.spill + 0.5)),
          string.format("有图案超出其格子（%d%% 的针），越过分隔或其他图案：图案没有在网格上各自分开。",
            floor(100 * metrics.spill + 0.5)),
          "keep each motif inside its cell, so that each can be woven on its own",
          "让每个图案留在自己的格子里，便于单独织造")
      end
      if blanks > 0 then metrics.balance = nil end
      if #D.cells > 1 and blanks == 0 and (metrics.balance > R.balance or metrics.sizes > R.sizes) then
        -- a note: motifs of mixed sizes are common on woven cloths, and a
        -- motif too wide for its cell is drawn smaller than the others
        issue("note", "balance",
          string.format("The motifs are unbalanced: %d%% more pattern on one side of the pane "
            .. "(at most %d%%), the tallest motif %.1f times the smallest (at most %.1f).",
            floor(100 * metrics.balance + 0.5), floor(100 * R.balance + 0.5), metrics.sizes, R.sizes),
          string.format("图案不均衡：图框一侧的花纹多出 %d%%（至多 %d%%），最高的图案是最矮的 %.1f 倍（至多 %.1f）。",
            floor(100 * metrics.balance + 0.5), floor(100 * R.balance + 0.5), metrics.sizes, R.sizes),
          "give the motifs similar sizes, or mirror them (symmetry=left-right)",
          "让图案大小相近，或左右镜像（symmetry=left-right）")
      end
    end
    -- the seeds: an accent, not the pattern, and not too dense to weave
    local seedpitch
    for _, prim in ipairs(S.prims) do
      if prim.kind == "seeds" then seedpitch = prim.spacing * P * 10 * (pinzi and 2 or 1) end
    end
    metrics.seedmm = seedpitch
    metrics.accent = (nseed + nfig > 0) and nseed / (nseed + nfig) or 0
    if nseed > 0 and (metrics.accent > R.accent or (seedpitch and seedpitch < R.seedmm)) then
      -- the spacing that the pitch asks for, and the one that brings the
      -- seeds' share down to its limit (their number goes with the
      -- inverse square of the spacing)
      local cur = 0
      for _, prim in ipairs(S.prims) do if prim.kind == "seeds" then cur = prim.spacing end end
      local seedneed = ceil(R.seedmm / (P * 10 * (pinzi and 2 or 1)) - 1e-6)
      if metrics.accent > R.accent and cur > 0 then
        local a, Aa = min(metrics.accent, 0.999), R.accent
        seedneed = max(seedneed, ceil(cur * math.sqrt((a / (1 - a)) / (Aa / (1 - Aa))) - 1e-6))
      end
      issue("error", "accent",
        string.format("The seed stars are %d%% of the pattern of the pane (at most %d%%), every %.1f mm "
          .. "(at least %d mm): too many and too dense to weave; they should stay an accent.",
          floor(100 * metrics.accent + 0.5), floor(100 * R.accent + 0.5), seedpitch or 0, R.seedmm),
        string.format("点状星纹占图框花纹的 %d%%（至多 %d%%），间距 %.1f 毫米（至少 %d 毫米）：太多太密，难以织造，应只作点缀。",
          floor(100 * metrics.accent + 0.5), floor(100 * R.accent + 0.5), seedpitch or 0, R.seedmm),
        string.format("space the seeds out (seed-spacing at least %d) or leave them out (pane-seeds=false)",
          seedneed),
        string.format("拉开点纹间距（seed-spacing 至少 %d）或去掉点纹（pane-seeds=false）", seedneed))
    end
  end
  -- the whole cloth: passes, floats, the grain, the lattice
  if A then
    metrics.passes, metrics.floatmm = A.passes, A.longest * P * 10
    if metrics.floatmm > R.floatmm then
      issue("error", "float",
        string.format("A float is %.0f mm long on the face (at most %d mm, as in the weaving plan): "
          .. "it would snag and slacken.", metrics.floatmm, R.floatmm),
        string.format("正面有一根浮线长 %.0f 毫米（至多 %d 毫米，与织造计划相同）：容易勾挂、松弛。", metrics.floatmm, R.floatmm),
        "bind long floats more often (max-float) or break long lines into shorter strokes",
        "增加浮线的结点（max-float），或把长线断成短笔画")
    end
  end
  metrics.stitchmm = P * 10
  if P * 10 < R.stitchmm - 1e-6 then
    issue("error", "stitch",
      string.format("The stitch is %.2f mm (at least %.1f mm; on brick paper two stitches make a brick, and the "
        .. "hand-woven grain measures about 1.1 mm): the detail is finer than a weaver can pick up.",
        P * 10, R.stitchmm),
      string.format("每针 %.2f 毫米（至少 %.1f 毫米；品字格上两针为一块，手织纱粒约 1.1 毫米）：细节比织工能挑起的更细。",
        P * 10, R.stitchmm),
      "use grid=standard or coarse, and draw the motifs with fewer, larger stitches",
      "用 grid=standard 或 coarse，并用更少、更大的针来画图案")
  end
  if not pinzi then
    issue("note", "lattice",
      "The chart is on a square lattice: it must be transferred onto brick paper (pinzi) before it is woven.",
      "图纸为方格：织造前须转绘到品字格上。",
      "render it with lattice=pinzi and check the brick chart (\\lipaper)",
      "用 lattice=pinzi 渲染并检查品字格图纸（\\lipaper）")
  end
  -- (version 4) the width of the loom, if one was given: a cloth wider than
  -- it is woven in strips and sewn. Nothing limits the width otherwise,
  -- which is for the weaver to choose, nor ever the length.
  if loom and loom.loomwidth then
    local across = (loom.warpacross and nr or nc * (S.aspect or 1)) * P
    local strips = max(1, ceil(across / loom.loomwidth - 0.005))
    metrics.across, metrics.strips = across, strips
    if strips > 1 then
      issue("note", "loom",
        string.format("The cloth is %.1f cm wide, wider than the loom (%.1f cm).", across, loom.loomwidth),
        string.format("织物宽 %.1f 厘米，超过织机的宽度（%.1f 厘米）。", across, loom.loomwidth),
        string.format("weave it in %d strips of %.1f cm and sew them together, or make it narrower",
          strips, across / strips),
        string.format("分成 %d 幅、每幅 %.1f 厘米织造后缝合，或减小宽度", strips, across / strips))
    end
  end
  -- with proportions of one's own the check only reports
  if loom and loom.free then
    for _, it in ipairs(issues) do it.level = "note" end
  end
  local blocking = 0
  for _, it in ipairs(issues) do if it.level == "error" then blocking = blocking + 1 end end
  return {issues = issues, metrics = metrics, errors = blocking}
end
M.testing = M.testing or {}
M.testing.designcheck = designcheck

-- text for TeX: special characters escaped
local function texesc(t)
  return (t:gsub("\\", "\\textbackslash{}"):gsub("([%%&#_%$])", "\\%1"))
end
local DCT = {
  en = {title = "Design check: not woven", none = "No issue found.",
        fix = "Fix: ", anyway = "design-check=warn weaves it anyway; design-check=off skips the check.",
        head = "Design check of the last cloth", note = "note"},
  zh = {title = "设计检查：未织造", none = "未发现问题。", fix = "修改：",
        anyway = "design-check=warn 仍会织造；design-check=off 不作检查。",
        head = "上一块织物的设计检查", note = "提示"},
}
-- the report over a cloth that was not woven (strict mode)
function M.designreporttex()
  local L = M.last
  if not (L and L.blocked and L.designcheck) then return end
  local T = DCT[(L.designcheck.lang == "zh") and "zh" or "en"]
  local w, h = L.nc * L.P, L.nr * L.P
  local cx, cy = L.x0 + 0.5 * w, L.y0 + 0.5 * h
  local items = {}
  for _, lvl in ipairs({"error", "note"}) do
    for _, it in ipairs(L.designcheck.issues) do
      if it.level == lvl then
        items[#items + 1] = "\\item " .. ((lvl == "note") and ("(" .. T.note .. ") ") or "")
          .. texesc(it.text) .. " \\emph{" .. T.fix .. texesc(it.fix) .. ".}"
      end
    end
  end
  tex.sprint(string.format("\\node[draw=red!70!black, line width=1.2pt, fill=white, fill opacity=0.94, "
    .. "text opacity=1, inner sep=6pt, text width=%.3fcm, font=\\sffamily\\scriptsize, align=left] "
    .. "at (%.4f,%.4f) {\\textbf{\\color{red!70!black}%s}\\par\\begin{itemize}\\setlength\\itemsep{1pt}%s"
    .. "\\end{itemize}\\par %s};", max(4, 0.82 * w), cx, cy, T.title, table.concat(items), T.anyway))
end
-- \lidesigncheck: the report of the last cloth, in the text
function M.designchecktext()
  local L = M.last
  local DC = L and L.designcheck
  local lang = DC and DC.lang or "en"
  local T = DCT[(lang == "zh") and "zh" or "en"]
  if not DC then
    tex.sprint(texesc((lang == "zh") and "（上一块织物未作设计检查。）" or "(The last cloth was not checked.)"))
    return
  end
  local m = DC.metrics
  local function pc(x) return x and (floor(100 * x + 0.5) .. "\\,\\%") or "--" end
  local function n1(x) return x and string.format("%.1f", x) or "--" end
  local rows
  if lang == "zh" then
    rows = {"图案填充（中位）", pc(m.fill), "图案高度（中位）", pc(m.height),
            "点纹占比", pc(m.accent), "点纹间距", n1(m.seedmm) .. " 毫米",
            "左右差", pc(m.balance), "高矮比", n1(m.sizes), "超出格子", pc(m.spill),
            "图框花纹开口", tostring(m.sheds or "--"), "每纬梭次", tostring(m.passes or "--"),
            "最长浮线", n1(m.floatmm) .. " 毫米", "纱粒", string.format("%.2f", m.grainmm) .. " 毫米"}
  else
    rows = {"motif fill (median)", pc(m.fill), "motif height (median)", pc(m.height),
            "seeds' share", pc(m.accent), "seed pitch", n1(m.seedmm) .. " mm",
            "left-right difference", pc(m.balance), "tallest over smallest", n1(m.sizes),
            "outside its cell", pc(m.spill), "sheds of the pane", tostring(m.sheds or "--"),
            "passes in a pick", tostring(m.passes or "--"), "longest float", n1(m.floatmm) .. " mm",
            "grain", string.format("%.2f", m.grainmm) .. " mm"}
  end
  local t = {"\\par\\noindent\\textbf{" .. T.head .. "}\\par\\noindent{\\small "}
  for i = 1, #rows, 2 do
    t[#t + 1] = rows[i] .. ": " .. rows[i + 1] .. ((i + 1 < #rows) and "; " or ".")
  end
  t[#t + 1] = "}\\par"
  if #DC.issues == 0 then
    t[#t + 1] = "\\noindent " .. T.none .. "\\par"
  else
    t[#t + 1] = "\\begin{itemize}"
    for _, it in ipairs(DC.issues) do
      t[#t + 1] = "\\item " .. ((it.level == "note") and ("(" .. T.note .. ") ") or "")
        .. texesc(it.text) .. " \\emph{" .. T.fix .. texesc(it.fix) .. ".}"
    end
    t[#t + 1] = "\\end{itemize}"
  end
  tex.sprint(table.concat(t, " "))
end
-- \lidesigncheckvalue{<key>}: errors, notes, or a measure (fill, height,
-- cover, accent, seedmm, balance, sizes, spill, sheds, passes, floatmm,
-- grainmm)
function M.designcheckvalue(key)
  local DC = M.last and M.last.designcheck
  if not DC then tex.sprint("") return end
  if key == "errors" then tex.sprint(tostring(DC.errors)) return end
  if key == "notes" then tex.sprint(tostring(#DC.issues - DC.errors)) return end
  if key == "issues" then
    local ids = {}
    for _, it in ipairs(DC.issues) do ids[#ids + 1] = it.id end
    tex.sprint(table.concat(ids, ","))
    return
  end
  local v = DC.metrics[key]
  if type(v) == "number" then
    tex.sprint((v == floor(v)) and tostring(floor(v)) or string.format("%.3f", v))
  else
    tex.sprint("")
  end
end
-- nothing is exported from a design that the strict check stopped
local function exportblocked(what, quiet)
  local L = M.last
  if L and L.blocked then
    if quiet then return true end
    tex.error("librocade: the design check stopped the last cloth; no " .. what
      .. " is written from it", {"Fix the issues of its report, or set design-check=warn."})
    return true
  end
  return false
end
M.exportblocked = exportblocked

function M.finish(contrast, threads, seed, direction, relief, opts)
  local S = pop()
  if not S then return end
  opts = opts or {}
  local grid, gground, colours, isground, nc, nr = weave(S)
  -- top-bottom symmetry: the rows of the region fold (y0, y1 in cm) are
  -- made the reflection of its lower half, stitch for stitch, ground and
  -- ikat dye included; binding points are chosen symmetrically
  if opts.fold then
    local ra = max(0, floor((opts.fold[1] - S.y0) / S.P + 0.5))
    local rb = min(nr - 1, floor((opts.fold[2] - S.y0) / S.P + 0.5) - 1)
    local dye = S.dye
    for c = 0, nc - 1 do
      for r = ra, rb do
        local m = ra + rb - r
        if r > m then
          local i, j = c * nr + r, c * nr + m
          grid[i], gground[i] = grid[j], gground[j]
          S.axismap[i] = S.axismap[j]
          if dye then dye[i] = dye[j] end
        end
      end
    end
  end
  tiefold = opts.tb and nr or nil
  -- binding points mirrored about the axes of the motifs (or of the
  -- cloth), unless tie-symmetry = none
  tieaxis = nil
  if (opts.tiesym or "mirror") ~= "none" then
    tieaxis = {map = S.axismap, nc = nc, nr = nr, cloth = nc - 1,
               pinzi = (S.lattice == "pinzi")}
  end
  local strict = opts.strict or "off"
  local K = floor(opts.pickcolours or 4)
  if strict == "enforce" then enforce(grid, isground, colours, nc, nr, K) end
  M.last = {grid = grid, colours = colours, nc = nc, nr = nr, P = S.P,
            x0 = S.x0, y0 = S.y0, isground = isground, kindmap = S.kindmap}

  local rng = floor(seed or 1) % 2147483647
  if rng <= 0 then rng = 1 end
  local function rand()
    rng = (rng * 48271) % 2147483647
    return rng / 2147483647
  end

  local axis = (direction == "h") and "h" or "v"
  local L = floor(opts.maxfloat or 0)
  if L > 0 and L < 2 then L = 2 end
  -- on a pinzi lattice every brick is a float of its own, bound at its
  -- two ends
  local merged = L > 0 and S.lattice ~= "pinzi"
  local runs, cellrun = build_runs(grid, isground, nc, nr, axis,
                                   merged and L or 0, opts.tie or "twill")
  if not merged then
    -- every stitch its own float
    runs, cellrun = {}, {}
    for c = 0, nc - 1 do
      for r = 0, nr - 1 do
        local ci = grid[c * nr + r]
        if ci and not isground[ci] then
          local run = {fixed = (axis == "h") and r or c, a = (axis == "h") and c or r,
                       ci = ci, ties = {}}
          run.b = run.a
          runs[#runs + 1] = run
          cellrun[c * nr + r] = run
        end
      end
    end
  end
  -- the bricks of a pinzi lattice are drawn as floats of yarn, each with
  -- its own two ends (with max-float = 0, as squares of version 1.1)
  if S.lattice == "pinzi" and L > 0 then merged = true end
  local carry = floor(opts.backfloat or 12)
  local technique = opts.technique or "brocade"
  local side = opts.side or "face"
  local tie = opts.tie or "twill"
  local Kp = floor(opts.pickpasses or 24)
  local yarn, reps = yarnsof(colours, isground)
  local function at(k, fixed)
    if axis == "h" then return k * nr + fixed end
    return fixed * nr + k
  end
  -- loom-strict=enforce also limits the bobbin passes of each pick, by
  -- carrying yarns over longer gaps behind the ground
  local pcarry = carry
  if strict == "enforce" then pcarry = pickcarry(grid, isground, nc, nr, yarn, carry, Kp) end
  local bcarry = (axis == "h") and pcarry or carry

  -- the back of the cloth: floats carried behind the ground, their ties,
  -- and the turns of a discontinuous weft
  local bfloats, bpasses = backruns(grid, isground, nc, nr, axis, L, tie, bcarry, yarn)
  -- the binding points of the face and the tie-downs of the back, by cell
  local faceties, backties = {}, {}
  if technique ~= "embroidery" then
    for _, run in ipairs(runs) do
      for _, t in ipairs(run.ties) do faceties[at(t, run.fixed)] = true end
    end
    for _, run in ipairs(bfloats) do
      for _, t in ipairs(run.ties) do backties[at(t, run.fixed)] = true end
    end
  end
  local A, shedkey = screen(grid, isground, nc, nr, S.b, runs, axis, pcarry, colours,
                           faceties, backties)
  M.screening = A
  M.last.shedkey, M.last.faceties, M.last.backties = shedkey, faceties, backties
  -- the design check (version 3.6): in strict mode a design that breaks a
  -- rule is not woven; it is drawn as a flat chart, under its report, and
  -- nothing is exported from it
  local dmode = opts.designcheck or "off"
  M.last.designmode = dmode
  M.last.blocked = false
  if dmode ~= "off" and S.design then
    local DC = designcheck(S, grid, isground, nc, nr, A, opts.lang, opts)
    DC.lang = opts.lang
    M.last.designcheck = DC
    do
      local m, t = DC.metrics, {}
      for _, k in ipairs({"fill", "height", "gap", "gapcm", "accent", "seedmm", "balance", "sizes",
                          "spill", "touch", "touchfig", "touchside", "floatmm", "stitchmm"}) do
        if type(m[k]) == "number" then t[#t + 1] = string.format("%s=%.2f", k, m[k]) end
      end
      texio.write_nl("log", "Package librocade Info: design check measures: " .. table.concat(t, " "))
    end
    for _, it in ipairs(DC.issues) do
      texio.write_nl("term and log", "Package librocade " ..
        ((it.level == "error") and "Warning" or "Info") .. ": design check (" .. it.id .. "): "
        .. it.text .. " Fix: " .. it.fix .. ".")
    end
    if dmode == "strict" and DC.errors > 0 then M.last.blocked = true end
  end
  M.last.pcarry = pcarry
  if (strict == "warn" or strict == "enforce") and (A.colours > K or A.passes > Kp) then
    texio.write_nl("term and log", string.format(
      "Package librocade Warning: pick %d needs %d pattern colours and %d bobbin "
      .. "passes (limits %d and %d)", A.worst, A.colours, A.passes, K, Kp))
  end
  A.backfloats, A.backlongest, A.turns, A.cutends = #bfloats, 0, 0, 0
  for _, run in ipairs(bfloats) do
    local prev = run.a - 1
    for _, t in ipairs(run.ties) do
      A.backlongest = max(A.backlongest, t - prev - 1)
      prev = t
    end
    A.backlongest = max(A.backlongest, run.b - prev)
  end
  for _, p in ipairs(bpasses) do
    if p.next then A.turns = A.turns + 1 else A.cutends = A.cutends + 1 end
    if not p.prev then A.cutends = A.cutends + 1 end
  end

  -- double-face embroidery: the pattern is sewn into the finished cloth in
  -- short stitches of at most <stitchlen> stitches, each its own float
  -- with no binding point, and looks the same from both sides
  if technique == "embroidery" then
    local E = max(1, floor(opts.stitchlen or 3))
    local whole = build_runs(grid, isground, nc, nr, axis, 0, "none")
    runs, cellrun = {}, {}
    for _, w in ipairs(whole) do
      -- a run of n stitches in ceil(n / E) embroidery stitches of nearly
      -- equal length
      local n = w.b - w.a + 1
      local m = ceil(n / E)
      local a = w.a
      for s = 1, m do
        local e = a + floor(n / m) + ((s <= n % m) and 1 or 0) - 1
        local run = {fixed = w.fixed, a = a, b = e, ci = w.ci, ties = {}}
        runs[#runs + 1] = run
        for t = a, e do cellrun[at(t, w.fixed)] = run end
        a = e + 1
      end
    end
    merged = true
    -- the screening describes the stitches, which have no binding points
    A.floats, A.ties, A.longest = #runs, 0, 0
    for _, run in ipairs(runs) do A.longest = max(A.longest, run.b - run.a + 1) end
  elseif side == "back" then
    runs, cellrun = bfloats, {}
    for _, run in ipairs(bfloats) do
      for t = run.a, run.b do cellrun[at(t, run.fixed)] = run end
    end
    merged = true
  end
  -- the stitches that stand above the ground on the side shown
  local rgrid = grid
  if side == "back" or technique == "embroidery" then
    rgrid = {}
    for i, run in pairs(cellrun) do rgrid[i] = run.ci end
  end
  -- seen from the back the cloth is mirrored from left to right: it is
  -- drawn as the face would be and reflected at the end, so the light
  -- and the twist of the yarn are reflected beforehand
  local back = (side == "back")
  local flip = back and 1 or 0
  if back and relief then
    local R = {}
    for k, v in pairs(relief) do R[k] = v end
    R.azimuth = 180 - (relief.azimuth or 135)
    relief = R
  end
  local twistZ = (S.twist == "Z")
  if back then twistZ = not twistZ end
  M.last.axis, M.last.L, M.last.tie, M.last.carry = axis, L, tie, carry
  M.last.technique, M.last.side, M.last.b, M.last.p = technique, side, S.b, S.p
  M.last.aspect, M.last.yarn, M.last.reps = S.aspect, yarn, reps
  M.last.panes = S.panes
  M.last.tiefold = tiefold
  M.last.tieaxis = tieaxis
  M.last.figures = S.figures

  -- The cloth is drawn in the coordinates of the design (bp), under the
  -- region's transformation, which carries the warp aspect: a stitch is
  -- square here and <aspect> times as wide on the page.
  local a = S.aspect
  local Py = S.P * BP_PER_CM            -- one stitch
  local Px = Py
  local Ty = S.p * BP_PER_CM            -- one warp end, one pick
  local Tx = Ty
  local P, T = Py, Ty
  local b = S.b
  local X0, Y0 = S.x0 * BP_PER_CM, S.y0 * BP_PER_CM
  -- the level of detail: 1 plain threads (as in version 1.2), 2 yarns
  -- (warp beads, rounded floats, cast shadows, binding ends), 3 yarns with
  -- their ply twist, weft loops at the selvedges and frayed fringe
  local detail = S.detail or 3
  local lean = false
  if detail == 0 then
    -- auto: from the size of a stitch on the page, so that small cloths
    -- are not loaded with detail that cannot be seen
    local mm = S.P * 10 * S.uscale * (S.pagescale or 1)
    detail = (mm >= 0.9) and 3 or ((mm >= 0.45) and 2 or 1)
    -- below 0.45 mm the threads are drawn lean: without the fibres, the
    -- highlights and the grooves of single threads, which are narrower
    -- than a tenth of a millimetre there, and with the light of the
    -- relief in steps of 1/6, so that the file stays small
    lean = (detail == 1)
  end
  M.lastlean = lean
  if not threads then detail = 0 end
  M.lastdetail = detail
  local yarns = detail >= 2
  local matte = (S.finish ~= "glossy" and S.finish ~= "classic")
  local gdir = S.grounddir or "parallel"
  local gaxis = (gdir == "horizontal") and "h"
    or ((gdir == "vertical") and "v"
    or ((gdir == "perpendicular") and ((axis == "h") and "v" or "h") or axis))
  M.last.gaxis = gaxis
  M.last.grounddir = gdir

  local names = {"dfr_s0", "dfr_s1", "dfr_s2", "dfr_s3", "dfr_s4", "dfr_s5",
                 "dfr_t0", "dfr_t1", "dfr_t2", "dfr_t3", "dfr_t4", "dfr_t5",
                 "strandsh", "strand", "strandhi", "twist", "fray", "loop", "loophi",
                 "plyA", "plyB", "plyH", "knotsh", "knot", "knothi",
                 "gfill", "edgew", "groove", "hgroove", "grib",
                 "hbeadsh0", "hbeadsh1", "hbead0", "hbead1",
                 "hbeadtw0_0", "hbeadtw0_1", "hbeadtw0_2", "hbeadtw0_3",
                 "hbeadtw1_0", "hbeadtw1_1", "hbeadtw1_2", "hbeadtw1_3",
                 "hbeadfl0_0", "hbeadfl0_1", "hbeadfl0_2", "hbeadfl0_3",
                 "hbeadfl1_0", "hbeadfl1_1", "hbeadfl1_2", "hbeadfl1_3",
                 "hbeadhi0", "hbeadhi1", "htabby0", "htabby1",
                 "warp0", "warp1", "beadcore", "beadsh0", "beadsh1", "bead0", "bead1",
                 "beadtw0_0", "beadtw0_1", "beadtw0_2", "beadtw0_3",
                 "beadtw1_0", "beadtw1_1", "beadtw1_2", "beadtw1_3",
                 "beadfl0_0", "beadfl0_1", "beadfl0_2", "beadfl0_3",
                 "beadfl1_0", "beadfl1_1", "beadfl1_2", "beadfl1_3",
                 "beadhi0", "beadhi1", "tabby0", "tabby1",
                 "seam", "seamsh", "seamhole", "seamhi", "turn", "turnhi",
                 "yshadow2", "yshadow", "ybody", "ylit", "ycrown", "yspec",
                 "ytwisth", "ytwistv", "ytwisthhi", "ytwistvhi",
                 "yshadow2_2", "yshadow_2", "ybody_2", "ylit_2", "ycrown_2",
                 "ytwisth_2", "ytwistv_2", "ytwisthhi_2", "ytwistvhi_2",
                 "yshadow2_3", "yshadow_3", "ybody_3", "ylit_3", "ycrown_3",
                 "ytwisth_3", "ytwistv_3", "ytwisthhi_3", "ytwistvhi_3",
                 "flockdk", "flocklt", "flockhi", "flyaway",
                 "flockdk_2", "flocklt_2", "flockhi_2", "flyaway_2",
                 "flockdk_3", "flocklt_3", "flockhi_3", "flyaway_3",
                 "ytuck_lo", "ytuck_hi", "pinch_mul",
                 "ybase", "pinch", "bindsh", "bind", "bindhi", "bindtw", "bindfl",
                 "tiespksh", "tiespk", "tiespkhi",
                 "cordsh", "cordA_dk", "cordA_lt", "cordA_tw", "cordA_hi",
                 "cordB_dk", "cordB_lt", "cordB_tw", "cordB_hi",
                 "sfill", "shade", "lit", "seamst", "fibre",
                 "gwb", "gw0", "gw1", "gwhi0", "gwhi1", "gsh", "gbd", "gm1", "gmd", "glt", "gtw",
                 "gsh_2", "gbd_2", "gm1_2", "gmd_2", "glt_2", "gtw_2",
                 "gsh_3", "gbd_3", "gm1_3", "gmd_3", "glt_3", "gtw_3",
                 "gpf", "gcw", "gcr", "gcs", "gpf_2", "gcw_2", "gcr_2", "gcs_2",
                 "gpf_3", "gcw_3", "gcr_3", "gcs_3"}
  -- the grains of version 3.5: glow on dark ground, the warp over the
  -- tips, spun fibres inside and hairs across the outline
  for m_i = 1, 3 do
    local sf = (m_i == 1) and "" or ("_" .. m_i)
    for _, pfx in ipairs({"gbl", "gtip", "gfib", "gfly"}) do names[#names + 1] = pfx .. sf end
  end
  -- Phase-bucketed sheared micro-striation layers for spun-cotton fibres (O(1) strokes/float!)
  for m_i = 1, 3 do
    local sf = (m_i == 1) and "" or ("_" .. m_i)
    for ph = 0, 3 do
      for _, pfx in ipairs({"fsh_dk", "fsh_lt", "fsh_hi", "fsv_dk", "fsv_lt", "fsv_hi"}) do
        names[#names + 1] = pfx .. ph .. sf
      end
    end
  end
  local layers, order = {}, {}
  for _, l in ipairs(names) do layers[l] = {}; order[l] = {} end
  local function add(layer, colour, s)
    local k = ckey(colour)
    local g = layers[layer][k]
    if not g then
      g = {}
      layers[layer][k] = g
      order[layer][#order[layer] + 1] = k
    end
    g[#g + 1] = s
  end
  local function groundat(i)
    local g = gground[i]
    if g then return g end
    local v = grid[i]
    if v and isground[v] then return v end
    return nil
  end
  local function raisedat(c, r)
    if c < 0 or c >= nc or r < 0 or r >= nr then return false end
    local v = rgrid[c * nr + r]
    return v ~= nil and not isground[v]
  end

  -- the warp stripes of each column, and the thread colours of a stripe
  local colstripes = {}
  for _, st in ipairs(S.stripes) do
    if st.c >= 0 and st.c < nc then
      st.th = {}
      local n = #st.pat
      for j = 0, b - 1 do
        local v = st.pat[j % n + 1]
        st.th[j] = v or nil
      end
      local l = colstripes[st.c] or {}
      l[#l + 1] = st
      colstripes[st.c] = l
    end
  end
  local function stripeat(c, r)
    local l = colstripes[c]
    if not l then return nil end
    for i = #l, 1, -1 do
      if r >= l[i].r0 and r <= l[i].r1 then return l[i] end
    end
    return nil
  end

  -- the dye tone of each warp end (column) and of each pick (row)
  local coltone, rowtone = {}, {}
  for c = 0, nc - 1 do
    coltone[c] = threads and (1 + (floor(M.shaderlib.hash(c, 1, S.warpseed) * 5) - 2) * 0.006) or 1
  end
  for r = 0, nr - 1 do
    rowtone[r] = threads and (1 + (floor(M.shaderlib.hash(r, 2, S.warpseed) * 5) - 2) * 0.006) or 1
  end
  -- a smooth dye mottle across the warp (version 3.5), at <xc> stitch
  -- columns from the left: value noise over blocks of seven stitches,
  -- within 1.5 per cent, for the fine warp of the grains; each end adds its
  -- own tone, so no stripe a stitch wide appears (a tone per stitch column
  -- did: all the ends under a stitch shared it)
  -- the dye mottle of the ground warp: blocks of seven stitches, a
  -- standard deviation of about 1.4 per cent as measured on a plain ground
  -- (scaled by the dye lots of the material, below)
  local mottleamp = 0.06
  local function mottle(xc)
    if not threads or mottleamp <= 0 then return 1 end
    local u = xc / 7
    local i = floor(u)
    local f = u - i
    local a0, a1 = mix01(i, 7, S.warpseed), mix01(i + 1, 7, S.warpseed)
    local t = f * f * (3 - 2 * f)
    return 1 + ((a0 + (a1 - a0) * t) - 0.5) * mottleamp
  end

  -- pinzi lattice helpers
  local pinzi = (S.lattice == "pinzi")
  local function rowoff(r) return pinzi and (0.5 * (r % 2)) or 0 end
  M.last.lattice = S.lattice

  -- brightness of the ground from the relief (2x sub-stitch QMC height tracer)
  local light, gmap, pmap = {}, nil, nil
  local chartlook = (opts.look == "chart") or M.last.blocked
  -- Grains (version 3.4): in the matte woven look each float of pattern
  -- yarn is drawn as a rounded grain that covers part of its cell, so that
  -- the ground shows between grains and between rows, as on single-face
  -- Li brocade; the ground is drawn as a fine warp-faced plain weave, its
  -- ends as far apart on the page as the threads of the warp. Measured on
  -- photographs: grains about 1.5 times as long as tall, covering about
  -- 80 to 85 per cent of their cell, with rounded ends. grain shape=brick
  -- keeps the drawing of the floats as cells (as before).
  -- (version 3.5: grains with fibres=true as well, the fibres drawn inside
  -- them, so that yarn showcase keeps the rounded grains)
  local grainmode = (tostring(opts.grainshape or "pill") ~= "brick") and matte and merged
    and threads and technique ~= "embroidery" and not chartlook
  local grainround = max(0, min(0.5, tonumber(opts.grainround) or 0.45))
  local gcov_al, gcov_ac
  do
    local s0 = tostring(opts.graincover or "auto")
    local u, v = s0:match("^%s*([%d%.]+)%s*[,/]%s*([%d%.]+)%s*$")
    if not u then u = s0:match("^%s*([%d%.]+)%s*$"); v = u end
    if u then
      gcov_al, gcov_ac = tonumber(u), tonumber(v)
    elseif axis == "v" then
      gcov_al, gcov_ac = 0.92, 0.92      -- warp patterning: dense
    elseif pinzi then
      gcov_al, gcov_ac = 0.84, 0.86      -- single-face on bricks
    else
      gcov_al, gcov_ac = 0.86, 0.88
    end
    gcov_al = max(0.4, min(1, gcov_al)); gcov_ac = max(0.4, min(1, gcov_ac))
  end
  -- the warp ends drawn across one cell of the ground: as many as fit at
  -- the spacing of the warp on the page (a cell is <aspect> stitches wide)
  local gends = tonumber(opts.groundends)
  if not gends then gends = max(1, floor(a * b + 0.5)) end
  gends = max(1, min(12, floor(gends)))
  M.last.grainmode, M.last.grainround = grainmode, grainround
  M.last.graincover = {gcov_al, gcov_ac}
  M.last.groundends = gends
  -- The material (version 3.5): how a hand-woven cloth departs from the
  -- chart in its drawing, never in its stitches. Only measured presets are
  -- offered (see the manual, "Calibration of the woven look"):
  --   hand     hand-beaten variation: grain length (5.9 per cent at 1, as
  --            measured on a belt), plumpness, row position, batten bands
  --            and the wander of the selvedges
  --   ply      the two plies of a yarn a little different in tone (the
  --            turns of the ply modulate the tone along a float by about
  --            5 per cent on the belt)
  --   dyelot   a yarn's tone drifting from one bobbin to the next (with the
  --            tone of each grain, floats of one yarn differ by 3.6 per
  --            cent on the belt), and the dye mottle of the ground
  --   bleed    bright yarn lighting the dark ground just around it: not
  --            measured, so off in the presets
  local MATERIAL = {
    cotton  = {hand = 1.0, ply = 1.0, dyelot = 1.0, bleed = 0},
    plain   = {hand = 0, ply = 0, dyelot = 0, bleed = 0},
  }
  local mat = MATERIAL[tostring(opts.material or "cotton")] or MATERIAL.cotton
  local hand = tonumber(opts.hand) or mat.hand
  mottleamp = 0.06 * mat.dyelot
  hand = max(0, min(1, hand))
  -- warp patterning (floats along the warp, 经线提花): two layers of warp,
  -- the upper one brought to the face in the figure; in the ground both
  -- show side by side as fine pinstripes, mixing to the eye (version 3.5,
  -- after the artisans' photograph of the loom). The upper colour of a
  -- column is the pattern colour it carries most.
  local upper = {}
  if axis == "v" and opts.warplayers ~= "false" then
    for c = 0, nc - 1 do
      local cnt, best, bn = {}, nil, 0
      for r = 0, nr - 1 do
        local ci = grid[c * nr + r]
        if ci and not isground[ci] then
          cnt[ci] = (cnt[ci] or 0) + 1
          if cnt[ci] > bn then best, bn = ci, cnt[ci] end
        end
      end
      upper[c] = best
    end
  end
  M.last.hand, M.last.material = hand, tostring(opts.material or "cotton")
  local depth = (relief and not chartlook) and (relief.depth or 0.5) or 0
  if depth > 0 then
    local rl
    rl, gmap, pmap = relieflight(rgrid, isground, nc, nr, relief, rand, runs, merged, axis, a, pinzi)
    local steps = lean and 6 or 12
    for idx, v in pairs(rl) do
      light[idx] = floor((1 - depth * (1 - v)) * steps + 0.5) / steps
    end
  end
  local lx = math.cos(math.rad(relief and relief.azimuth or 135))
  local ly = math.sin(math.rad(relief and relief.azimuth or 135))

  -- the colour of the warp end seen at a column (for fringe and binding)
  local function warpcolour(c, r)
    local st = stripeat(c, r)
    if st then
      for j = 0, b - 1 do if st.th[j] then return st.th[j] end end
    end
    local gi = groundat(c * nr + r)
    return gi and colours[gi] or (S.grounds[1] or {0, 0, 0})
  end
  -- for \liwif: the colour of warp end j of column c at row r (a warp
  -- stripe, the warp ikat dye or the ground), and the colour of the weft
  local dyes = S.dye or {}
  M.last.endcolour = function(c, j, r)
    local st = stripeat(c, r)
    if st and st.th[j] then return st.th[j] end
    local i = c * nr + r
    local gi = groundat(i)
    if gi and dyes[i] then return colours[dyes[i]] end
    return gi and colours[gi] or (S.grounds[1] or {0, 0, 0})
  end
  M.last.hasstripe = function(c, r) return stripeat(c, r) ~= nil end
  M.last.weft = S.weft or mix(colours[groundat(0) or 1] or S.grounds[1] or {0, 0, 0}, 0, 0.15)
  M.last.dyed = next(dyes) ~= nil
  M.last.runs = runs
  M.last.bpasses = bpasses
  M.last.coltone = coltone
  M.last.rowtone = rowtone
  M.last.light = light
  M.last.gground = gground
  M.last.dye = dyes
  M.last.twist = S.twist or "S"
  M.last.gridthreads = S.gridthreads or "1"
  M.last.warpseed = S.warpseed
  M.last.contrast = contrast or 1
  M.last.finish = S.finish or "matte" 
  M.last.look = chartlook and "chart" or "woven"

  -- look = chart: the cloth as a weaver's chart, flat and unlit. Every
  -- stitch is a cell in its colour (the pattern yarn, or the ground, warp
  -- stripe or dye of its first end), with a dark line between neighbouring
  -- cells, so that two stitches of one colour stay two cells; on a pinzi
  -- lattice the cells are bricks. The fringe is drawn as flat strands and
  -- a twined cord as cells of its two colours.
  if chartlook then
    local m = S.cm
    local out = {string.format("q %.6f %.6f %.6f %.6f %.4f %.4f cm 0 J 0 j",
      m[1], m[2], m[3], m[4], m[5] * 72 / 72.27, m[6] * 72 / 72.27)}
    if back then
      out[#out + 1] = "-1 0 0 1 " .. f3(2 * X0 + nc * Px) .. " 0 cm"
    end
    local cells, corder = {}, {}
    local function cell(col, s)
      local k = ckey(col)
      if not cells[k] then cells[k] = {}; corder[#corder + 1] = k end
      local t = cells[k]
      t[#t + 1] = s
    end
    local g0 = colours[groundat(0) or 1] or S.grounds[1] or {0, 0, 0}
    local line = mix(g0, 0, 0.62)
    local lw = max(0.06 * Py, 0.12)
    -- the strands of the fringe, flat, in the colour of their warp end
    for _, sd in ipairs(S.strands) do
      local col, x, y = nil, sd.x * BP_PER_CM, sd.y * BP_PER_CM
      local x2, y2
      if sd.axis == "h" then
        local r = max(0, min(nr - 1, floor((sd.y - S.y0) / S.P + 1e-6)))
        col = M.last.endcolour((sd.dir < 0) and 0 or (nc - 1), 0, r)
        x2, y2 = x + sd.dir * sd.len * BP_PER_CM, y
      else
        local c = max(0, min(nc - 1, floor((sd.x - S.x0) / S.P + 1e-6)))
        col = M.last.endcolour(c, 0, (sd.dir < 0) and 0 or (nr - 1))
        x2, y2 = x, y + sd.dir * sd.len * BP_PER_CM
      end
      out[#out + 1] = string.format("%s RG %s w %s S", ckey(col),
        f3(max(0.2, sd.width * BP_PER_CM * 0.8)), seg(x, y, x2, y2))
    end
    out[#out + 1] = ckey(line) .. " rg " .. rect(X0, Y0, nc * Px, nr * Py) .. " f"
    out[#out + 1] = "q " .. rect(X0, Y0, nc * Px, nr * Py) .. " W n"
    for r = 0, nr - 1 do
      local off = rowoff(r)
      for c = (off > 0) and -1 or 0, nc - 1 do
        local cc = max(0, c)
        local i = cc * nr + r
        local v = rgrid[i]
        local col
        if c >= 0 and v and not isground[v] then
          col = colours[v]
        else
          col = M.last.endcolour(cc, 0, r)
        end
        cell(col, rect(X0 + (c + off) * Px + 0.5 * lw, Y0 + r * Py + 0.5 * lw,
                       Px - lw, Py - lw))
      end
    end
    -- the twined cords: alternate cells of their two colours
    for _, cd in ipairs(S.cords) do
      local a, b2 = cd.a * BP_PER_CM, cd.b * BP_PER_CM
      local pos = cd.pos * BP_PER_CM
      local n = max(1, floor((b2 - a) / Px + 0.5))
      for k = 0, n - 1 do
        local col = (k % 2 == 0) and cd.colA or cd.colB
        if cd.orient == "h" then
          cell(col, rect(a + k * Px + 0.5 * lw, pos - 0.5 * Py + 0.5 * lw, Px - lw, Py - lw))
        else
          cell(col, rect(pos - 0.5 * Px + 0.5 * lw, a + k * Py + 0.5 * lw, Px - lw, Py - lw))
        end
      end
    end
    for _, k in ipairs(corder) do
      out[#out + 1] = k .. " rg " .. table.concat(cells[k], " ") .. " f"
    end
    out[#out + 1] = "Q Q"
    local n = node.new("whatsit", "pdf_literal")
    n.mode = 0
    n.data = table.concat(out, " ")
    node.write(n)
    return
  end

  -- Helper for horizontal fringes: sample the yarn colour exiting row r at column edge c
  local function rowedgecolour(r, cEdge)
    local cIn = (cEdge == 0) and min(nc - 1, 2) or max(0, nc - 3)
    local vA = grid[cIn * nr + r]
    if vA and not isground[vA] then return colours[vA] end
    local st = stripeat(cEdge, r)
    if st then
      for j = 0, b - 1 do if st.th[j] then return st.th[j] end end
    end
    local gi = groundat(cIn * nr + r) or groundat(cEdge * nr + r)
    return gi and colours[gi] or (S.grounds[1] or {0, 0, 0})
  end

  -- the fringe: either classic twisted cords or dense physics-based elastica warp fringe
  local dense_fringe = (S.fringestyle == "dense")
  if dense_fringe and #S.strands > 0 then
    -- The dense fringe: every loose warp end is an inextensible elastic rod
    -- (bending rigidity B, weight w per length, length L) clamped where it
    -- leaves the hem and free at its tip. It keeps a natural curvature
    -- kappa0(s), the set left by spinning and by lying in the loom, which
    -- neighbouring ends share in locks. The cloth hangs: gravity pulls along
    -- -y of the cloth, so a bottom fringe hangs and a side fringe droops; a
    -- fringe on the top edge is drawn lying flat (no load in the picture).
    -- Its shape is the minimum of its bending and gravitational energy (the
    -- heavy elastica: B (phi' - kappa0)' = w (L - s) cos phi, phi(0) = exit
    -- angle, no moment at the tip), computed by M.hang. In units of L the
    -- problem depends on the gravity number G = w L^3 / B = (L / c)^3, c
    -- being the bending length of the ends (fringe bending length). Fibres
    -- that slide freely add their stiffness as they add their weight, so a
    -- yarn is never limper than one of its fibres: c = (r T / g)^(1/3) with r
    -- the specific flexural rigidity and T the fineness of the fibre. For
    -- cotton r = 0.53 mN mm^2/tex^2 and T = 0.145 to 0.177 tex (Li et al.,
    -- Indian J. Fibre Text. Res. 40, 2015, 288-292, after Morton and Hearle)
    -- give c = 2.0 to 2.1 cm.
    local edges = {}
    for _, sd in ipairs(S.strands) do
      local ek = (sd.axis or "v") .. "|" .. tostring(sd.dir)
      if not edges[ek] then
        edges[ek] = { axis = sd.axis or "v", dir = sd.dir, len_sum = 0, n = 0,
                      edge_pos = (sd.axis == "h") and sd.x or sd.y }
      end
      edges[ek].len_sum = edges[ek].len_sum + sd.len
      edges[ek].n = edges[ek].n + 1
    end
    local sin, cos, pi = math.sin, math.cos, math.pi
    -- Kajiya-Kay shading of a fibre lying in the cloth plane, lit like the cloth
    local Lx_f, Ly_f, Lz_f = lx * 0.72, ly * 0.72, 0.69
    local Hx_f, Hy_f, Hz_f = Lx_f, Ly_f, Lz_f + 1.0
    local Hn_f = sqrt(Hx_f * Hx_f + Hy_f * Hy_f + Hz_f * Hz_f)
    Hx_f, Hy_f, Hz_f = Hx_f / Hn_f, Hy_f / Hn_f, Hz_f / Hn_f
    local hsh = M.shaderlib.hash
    local cbend = max(0.02, tonumber(S.fringebend) or 2)  -- cm, in the picture
    local NSEG = 20

    for _, ed in pairs(edges) do
      local mean_len = (ed.len_sum / max(1, ed.n)) * BP_PER_CM
      local span_len = (ed.axis == "h") and (nr * P) or (nc * P)
      local span_start = (ed.axis == "h") and Y0 or X0
      local edge_xy = ed.edge_pos * BP_PER_CM
      local d = ed.dir
      -- the exit angle (from +x) and whether the strands carry their weight
      local phi0, loaded
      if ed.axis == "h" then
        phi0, loaded = (d < 0) and pi or 0, true
      else
        phi0, loaded = (d < 0) and (-pi / 2) or (pi / 2), d < 0
      end
      -- the loose warp ends: each end of the edge drawn as three fibres
      -- (back, middle and front of the curtain)
      local n_ends = max(12, floor((span_len / P) * b + 0.5))
      local n_fil = max(40, min(500, floor(1.5 * n_ends)))
      local step = span_len / n_fil
      local layer_ao = { 0.36, 0.68, 1.00 }
      -- Tuck roots slightly inside the hem so no white gap appears below the cord
      local tuck = 1.25 * T
      local root_xy = edge_xy - d * tuck
      local k_scale = loaded and 1.0 or 0.50   -- relaxed unloaded top-edge curl
      local HALF = NSEG // 2
      for pass = 1, 3 do
        local ao_base = layer_ao[pass]
        local prev_phi = nil
        for i = 0, n_fil - 1 do
          local s0 = span_start + (i + hsh(i, pass * 17, S.warpseed + 41)) * step
          local s_rel = s0 - span_start
          local col
          if ed.axis == "h" then
            local r = max(0, min(nr - 1, floor((s0 - Y0) / P)))
            col = rowedgecolour(r, (d < 0) and 0 or (nc - 1))
          else
            local c = max(0, min(nc - 1, floor((s0 - X0) / P)))
            col = warpcolour(c, (d < 0) and 0 or (nr - 1))
          end
          -- the length, cut a little unevenly, and the gravity number
          local Lb = mean_len * (0.94 + 0.10 * hsh(i, pass * 13, S.warpseed + 101))
          local G = loaded and (Lb / BP_PER_CM / cbend) ^ 3 or 0
          local u = s_rel / (0.4 * BP_PER_CM)
          local lock = (M.shaderlib.noise(u, pass * 0.37, S.warpseed + 7) - 0.5) * 3.0
          local own = (hsh(i, pass * 31, S.warpseed + 89) - 0.5) * 0.72
          local k0 = (lock + own) * k_scale
          local function kfun(sg) return k0 * (0.35 + 1.3 * sg) end
          local phis = M.hang(G, phi0, kfun, NSEG, prev_phi)
          prev_phi = phis

          -- Integrate elastica endpoints & midpoint, then fit 2 smooth Hermite cubics
          -- (root half + finer tapered tip half): 5x fewer PDF ops, smoother curves, no banding
          local x0p = (ed.axis == "h") and root_xy or s0
          local y0p = (ed.axis == "h") and s0 or root_xy
          local ds = (Lb + tuck) / NSEG
          local xmp, ymp = x0p, y0p
          local tl1, th1 = 0, 0
          for k = 1, HALF do
            local ph = phis[k]
            local tx, ty = cos(ph), sin(ph)
            xmp, ymp = xmp + ds * tx, ymp + ds * ty
            tl1 = tl1 + sqrt(max(0, 1 - (tx * Lx_f + ty * Ly_f) ^ 2))
            th1 = th1 + sqrt(max(0, 1 - (tx * Hx_f + ty * Hy_f) ^ 2))
          end
          local x1p, y1p = xmp, ymp
          local tl2, th2 = 0, 0
          for k = HALF + 1, NSEG do
            local ph = phis[k]
            local tx, ty = cos(ph), sin(ph)
            x1p, y1p = x1p + ds * tx, y1p + ds * ty
            tl2 = tl2 + sqrt(max(0, 1 - (tx * Lx_f + ty * Ly_f) ^ 2))
            th2 = th2 + sqrt(max(0, 1 - (tx * Hx_f + ty * Hy_f) ^ 2))
          end
          local t0x, t0y = cos(phis[1]), sin(phis[1])
          local phm = 0.5 * (phis[HALF] + phis[HALF + 1])
          local tmx, tmy = cos(phm), sin(phm)
          local t1x, t1y = cos(phis[NSEG]), sin(phis[NSEG])
          local hlen = (Lb + tuck) * (0.5 / 3)

          local function fcolour(sin_tl, sin_th, root_ao)
            local spec = sin_th ^ 11
            local dstep = floor((0.34 + 0.66 * sin_tl) * root_ao * 4 + 0.5) / 4
            local diff = ao_base * dstep
            local s_amt = (pass == 3) and (0.24 * spec * contrast) or ((pass == 2) and (0.07 * spec * contrast) or 0)
            local lyr_idx
            if pass == 1 then lyr_idx = 0
            elseif pass == 2 then lyr_idx = (s_amt > 0.03) and 2 or 1
            else lyr_idx = (s_amt > 0.16) and 5 or ((s_amt > 0.08) and 4 or 3) end
            local sq = floor(s_amt * 12 + 0.5) / 12
            local sc = { clamp(col[1] * diff + sq * 1.00),
                         clamp(col[2] * diff + sq * 0.97),
                         clamp(col[3] * diff + sq * 0.91) }
            return lyr_idx, sc
          end
          local l1, c1 = fcolour(tl1 / HALF, th1 / HALF, 0.78)
          local l2, c2 = fcolour(tl2 / (NSEG - HALF), th2 / (NSEG - HALF), 1.00)
          add("dfr_s" .. l1, c1, f3(x0p) .. " " .. f3(y0p) .. " m "
            .. f3(x0p + hlen * t0x) .. " " .. f3(y0p + hlen * t0y) .. " "
            .. f3(xmp - hlen * tmx) .. " " .. f3(ymp - hlen * tmy) .. " "
            .. f3(xmp) .. " " .. f3(ymp) .. " c")
          add("dfr_t" .. l2, c2, f3(xmp) .. " " .. f3(ymp) .. " m "
            .. f3(xmp + hlen * tmx) .. " " .. f3(ymp + hlen * tmy) .. " "
            .. f3(x1p - hlen * t1x) .. " " .. f3(y1p - hlen * t1y) .. " "
            .. f3(x1p) .. " " .. f3(y1p) .. " c")
        end
      end
    end
  else
  -- The classic fringe (version 3.5): each loose end is a two-ply cord
  -- twisted on itself, drawn as a core with the plies crossing it slantwise
  -- in two tones, bending gently as it hangs; with fringe style=knotted the
  -- ends are gathered in threes into a knot a little below the hem and hang
  -- on from it as tassels (after the knotted hems of the photographed
  -- skirt panels).
  local items = {}
  for si, sd in ipairs(S.strands) do
    local col, tone
    local x, y = sd.x * BP_PER_CM, sd.y * BP_PER_CM
    local cx1, cy1, cx2, cy2, x2, y2
    local tuck = 1.0 * T
    if sd.axis == "h" then
      local r = floor((sd.y - S.y0) / S.P + 1e-6)
      r = max(0, min(nr - 1, r))
      local cEdge = (sd.dir < 0) and 0 or (nc - 1)
      col = rowedgecolour(r, cEdge)
      tone = rowtone[r] or 1
      x = x - sd.dir * tuck
      cx1 = (sd.x + 0.36 * sd.dir * sd.len) * BP_PER_CM
      cy1 = (sd.y + 0.32 * sd.sway) * BP_PER_CM
      cx2 = (sd.x + 0.72 * sd.dir * sd.len) * BP_PER_CM
      cy2 = (sd.y + 0.85 * sd.sway) * BP_PER_CM
      x2  = (sd.x + sd.dir * sd.len) * BP_PER_CM
      y2  = (sd.y + sd.sway) * BP_PER_CM
    else
      local c = floor((sd.x - S.x0) / S.P + 1e-6)
      c = max(0, min(nc - 1, c))
      local r = (sd.dir < 0) and 0 or (nr - 1)
      col = warpcolour(c, r)
      if c + 1 < nc then
        local st = stripeat(c + 1, r)
        if st and not stripeat(c, r) then col = warpcolour(c + 1, r) end
      end
      tone = coltone[c] or 1
      y = y - sd.dir * tuck
      cx1 = (sd.x + 0.32 * sd.sway) * BP_PER_CM
      cy1 = (sd.y + 0.36 * sd.dir * sd.len) * BP_PER_CM
      cx2 = (sd.x + 0.85 * sd.sway) * BP_PER_CM
      cy2 = (sd.y + 0.72 * sd.dir * sd.len) * BP_PER_CM
      x2  = (sd.x + sd.sway) * BP_PER_CM
      y2  = (sd.y + sd.dir * sd.len) * BP_PER_CM
    end
    -- a gentle bow, each cord its own, across its length (drawing only)
    local w = sd.width * BP_PER_CM
    local bow = (hash01(si, 3, S.warpseed + 307) - 0.5) * 0.7 * w
    if sd.axis == "h" then cy1, cy2 = cy1 + bow, cy2 + 0.6 * bow
    else cx1, cx2 = cx1 + bow, cx2 + 0.6 * bow end
    items[#items + 1] = {sd = sd, col = {col[1] * tone, col[2] * tone, col[3] * tone}, w = w,
      p = {x, y, cx1, cy1, cx2, cy2, x2, y2}}
  end
  local function bez(p, t)
    local u = 1 - t
    local b0, b1, b2, b3 = u * u * u, 3 * u * u * t, 3 * u * t * t, t * t * t
    return b0 * p[1] + b1 * p[3] + b2 * p[5] + b3 * p[7], b0 * p[2] + b1 * p[4] + b2 * p[6] + b3 * p[8]
  end
  local function bezd(p, t)
    local u = 1 - t
    local dx = 3 * u * u * (p[3] - p[1]) + 6 * u * t * (p[5] - p[3]) + 3 * t * t * (p[7] - p[5])
    local dy = 3 * u * u * (p[4] - p[2]) + 6 * u * t * (p[6] - p[4]) + 3 * t * t * (p[8] - p[6])
    local d = sqrt(dx * dx + dy * dy)
    if d == 0 then return 0, -1 end
    return dx / d, dy / d
  end
  local function pathof(p)
    return f3(p[1]) .. " " .. f3(p[2]) .. " m " .. f3(p[3]) .. " " .. f3(p[4]) .. " "
      .. f3(p[5]) .. " " .. f3(p[6]) .. " " .. f3(p[7]) .. " " .. f3(p[8]) .. " c"
  end
  -- one cord: shadowed core, body, and the two plies crossing it slantwise
  local tw = twistZ and 1 or -1
  local function cord(p, col, w, fray)
    local ox = 0.14 * w * (lx >= 0 and 1 or -1)
    local oy = 0.14 * w * (ly >= 0 and 1 or -1)
    add("strandsh", ydark(col, 0.42 * contrast), pathof(p))
    if matte then
      add("strand", ydark(col, 0.12 * contrast), pathof({p[1] + ox * 0.3, p[2] + oy * 0.3, p[3] + ox * 0.3,
        p[4] + oy * 0.3, p[5] + ox * 0.3, p[6] + oy * 0.3, p[7] + ox * 0.3, p[8] + oy * 0.3}))
    else
      add("strand", col, pathof(p))
      if yarns then add("strandhi", ylight(col, (0.12 + 0.2 * lum(col)) * contrast), pathof(p)) end
    end
    if threads then
      local L = 0
      local px, py = bez(p, 0)
      for i = 1, 8 do
        local qx, qy = bez(p, i / 8)
        L = L + sqrt((qx - px) ^ 2 + (qy - py) ^ 2)
        px, py = qx, qy
      end
      -- (version 3.5) the two plies as the turns of a rope: one turn
      -- every 0.62 of the cord's thickness, alternately the lit ply and the
      -- other, each a slanted lens across the cord with a dark crevice
      -- between turns, as on the photographed fringes
      local n = floor(L / (0.62 * w))
      local cA = ylight(col, (0.12 + 0.14 * (1 - lum(col))) * contrast)
      local cB = ydark(col, 0.08 * contrast)
      local cH = ylight(col, (0.20 + 0.16 * (1 - lum(col))) * contrast)
      for i = 0, n - 1 do
        local t = (i + 0.5) / max(1, n)
        local cx, cy = bez(p, t)
        local tx, ty = bezd(p, t)
        local nx, ny = -ty, tx
        local ax, ay = cx + nx * 0.20 * w - tx * tw * 0.17 * w, cy + ny * 0.20 * w - ty * tw * 0.17 * w
        local bx, by = cx - nx * 0.20 * w + tx * tw * 0.17 * w, cy - ny * 0.20 * w + ty * tw * 0.17 * w
        local lit = (i % 2 == 0)
        add(lit and "plyA" or "plyB", lit and cA or cB, seg(ax, ay, bx, by))
        if lit and yarns then
          local hx, hy = cx + (ax - cx) * 0.25 + 0.06 * w * (lx >= 0 and 1 or -1), cy + (ay - cy) * 0.25
          add("plyH", cH, seg(hx, hy, hx + (bx - ax) * 0.18, hy + (by - ay) * 0.18))
        end
      end
    end
    if fray and detail >= 3 then
      -- the plies open out at the tip into soft tapering fibres
      local dx, dy = bezd(p, 1)
      local fl = max(0.06 * BP_PER_CM, 1.35 * w)
      for _, ang in ipairs({-0.46, -0.16, 0.16, 0.46}) do
        local ca, sa = math.cos(ang), math.sin(ang)
        local ex, ey = dx * ca - dy * sa, dx * sa + dy * ca
        local fcol = (abs(ang) < 0.2) and col or ydark(col, 0.16)
        add("fray", fcol, seg(p[7], p[8], p[7] + ex * fl, p[8] + ey * fl))
      end
    end
  end
  if S.fringestyle == "knotted" then
    -- groups of three neighbouring ends on the same edge
    local groups, cur = {}, nil
    for _, it in ipairs(items) do
      local sd = it.sd
      local key = sd.axis .. ":" .. sd.dir .. ":" .. f3(sd.axis == "v" and sd.y or sd.x)
      if not cur or cur.key ~= key or #cur.items == 2 then
        cur = {key = key, items = {}}
        groups[#groups + 1] = cur
      end
      cur.items[#cur.items + 1] = it
    end
    for gi, g in ipairs(groups) do
      -- the knot hangs far enough below the hem that the ends run down to
      -- it at no more than 45 degrees from the hanging (as on the netted
      -- fringes of the photographs), and at most 0.65 of the way down
      local spread, len = 0, 0
      local rx, ry, wsum = 0, 0, 0
      for _, it in ipairs(g.items) do
        rx, ry, wsum = rx + it.p[1], ry + it.p[2], wsum + 1
        len = len + sqrt((it.p[7] - it.p[1]) ^ 2 + (it.p[8] - it.p[2]) ^ 2)
      end
      rx, ry, len = rx / wsum, ry / wsum, len / wsum
      for _, it in ipairs(g.items) do
        spread = max(spread, sqrt((it.p[1] - rx) ^ 2 + (it.p[2] - ry) ^ 2))
      end
      local tk = min(0.65, max(0.40, 1.15 * spread / max(len, 1e-6)))
      local kx, ky = 0, 0
      for _, it in ipairs(g.items) do
        local qx, qy = bez(it.p, tk)
        kx, ky = kx + qx, ky + qy
      end
      kx, ky = kx / wsum, ky / wsum
      local w = g.items[1].w
      -- each loose end is two thinner ends, side by side at the hem
      local ends = {}
      for _, it in ipairs(g.items) do
        for half = -1, 1, 2 do
          local p = it.p
          local o = half * 0.28 * w
          local q
          if it.sd.axis == "h" then
            q = {p[1], p[2] + o, p[3], p[4] + o, p[5], p[6] + o, p[7], p[8] + 1.6 * o}
          else
            q = {p[1] + o, p[2], p[3] + o, p[4], p[5] + o, p[6], p[7] + 1.6 * o, p[8]}
          end
          ends[#ends + 1] = {p = q, col = it.col, sd = it.sd}
        end
      end
      for _, it in ipairs(ends) do
        local p = it.p
        -- from the hem to the knot, and from the knot to the tip
        local up = {p[1], p[2], p[1] + 0.35 * (kx - p[1]), p[2] + 0.35 * (ky - p[2]),
          p[1] + 0.75 * (kx - p[1]), p[2] + 0.75 * (ky - p[2]), kx, ky}
        -- below the knot the ends hang together, opening only a little
        -- (the tassels hang a little longer than the loose ends would)
        local sd = it.sd
        local ex, ey
        if sd.axis == "h" then
          ex, ey = p[7] + (p[7] - kx) * 0.90, ky + (p[8] - ky) * 0.30
        else
          ex, ey = kx + (p[7] - kx) * 0.30, p[8] + (p[8] - ky) * 0.90
        end
        local dn
        if sd.axis == "h" then
          dn = {kx, ky, kx + 0.40 * (ex - kx), ky, kx + 0.75 * (ex - kx), ky + 0.5 * (ey - ky), ex, ey}
        else
          dn = {kx, ky, kx, ky + 0.40 * (ey - ky), kx + 0.5 * (ex - kx), ky + 0.75 * (ey - ky), ex, ey}
        end
        cord(up, it.col, 0.55 * w, false)
        cord(dn, it.col, 0.55 * w, true)
      end
      -- the knot: a small rounded lump, lit from the light
      local col = g.items[1].col
      local r = (0.45 + 0.09 * #g.items) * w
      local k = 0.5523 * r
      local function circ(cx, cy, rr)
        local kk = 0.5523 * rr
        return f3(cx + rr) .. " " .. f3(cy) .. " m "
          .. f3(cx + rr) .. " " .. f3(cy + kk) .. " " .. f3(cx + kk) .. " " .. f3(cy + rr) .. " " .. f3(cx) .. " " .. f3(cy + rr) .. " c "
          .. f3(cx - kk) .. " " .. f3(cy + rr) .. " " .. f3(cx - rr) .. " " .. f3(cy + kk) .. " " .. f3(cx - rr) .. " " .. f3(cy) .. " c "
          .. f3(cx - rr) .. " " .. f3(cy - kk) .. " " .. f3(cx - kk) .. " " .. f3(cy - rr) .. " " .. f3(cx) .. " " .. f3(cy - rr) .. " c "
          .. f3(cx + kk) .. " " .. f3(cy - rr) .. " " .. f3(cx + rr) .. " " .. f3(cy - kk) .. " " .. f3(cx + rr) .. " " .. f3(cy) .. " c h"
      end
      local _ = k
      add("knotsh", ydark(col, 0.40 * contrast), circ(kx + 0.12 * r * (lx >= 0 and -1 or 1), ky - 0.12 * r, r * 1.05))
      add("knot", ydark(col, 0.06 * contrast), circ(kx, ky, r))
      if yarns then
        add("knothi", ylight(col, 0.16 * contrast),
            circ(kx + 0.28 * r * (lx >= 0 and 1 or -1), ky + 0.28 * r * (ly >= 0 and 1 or -1), 0.38 * r))
      end
    end
  else
    -- (version 3.5) each loose end is a pair of two-ply cords, as the ends
    -- are twisted in pairs at the hem, splaying a little towards the tips
    for ii, it in ipairs(items) do
      local p, w = it.p, it.w
      for half = -1, 1, 2 do
        local o0 = half * 0.30 * w
        local o1 = half * (0.45 + 0.35 * hash01(ii, half + 2, S.warpseed + 311)) * w
        local q
        if it.sd.axis == "h" then
          q = {p[1], p[2] + o0, p[3], p[4] + o0 + 0.3 * (o1 - o0), p[5], p[6] + o0 + 0.7 * (o1 - o0), p[7], p[8] + o1}
        else
          q = {p[1] + o0, p[2], p[3] + o0 + 0.3 * (o1 - o0), p[4], p[5] + o0 + 0.7 * (o1 - o0), p[6], p[7] + o1, p[8]}
        end
        cord(q, it.col, 0.85 * w, true)
      end
    end
  end
  end
  local strandw = (#S.strands > 0) and S.strands[1].width * BP_PER_CM or 0
  -- the ends of a knotted fringe are split in two, thinner; the loose ends
  -- of the classic fringe are pairs of cords
  if S.fringestyle == "knotted" then strandw = 0.55 * strandw else strandw = 0.85 * strandw end

  -- the edges of a hand-woven cloth wander (version 3.5): the weft is
  -- pulled a little tighter or looser over runs of picks, so each selvedge
  -- swells out by up to about half a millimetre at hand=1, slowly, the two
  -- sides independently; the swelling is drawn in the colour of the
  -- outermost end, and the turns of the weft follow it
  local function edgewander(side, yq)
    if hand <= 0 then return 0 end
    local u = yq / (23 * T)
    local i0 = floor(u)
    local f = u - i0
    local t = f * f * (3 - 2 * f)
    local v0, v1 = mix01(i0, 43 + side, S.warpseed), mix01(i0 + 1, 43 + side, S.warpseed)
    -- (the cloth is drawn a times wider than its frame on a pinzi lattice)
    return hand * 0.05 * BP_PER_CM * (v0 + (v1 - v0) * t) / (a or 1)
  end
  -- the weft turns round the outermost warp end at each selvedge, every
  -- other pick on each side, with subtle hand-tensioned bulge jitter and highlight
  if detail >= 3 and nc > 0 then
    local wc = S.weft or ydark(colours[groundat(0) or 1] or S.grounds[1] or {0, 0, 0}, 0.15)
    local wchi = ylight(wc, 0.18 * contrast)
    for q = 0, nr * b - 2 do
      local y1, y2 = Y0 + (q + 0.5) * T, Y0 + (q + 1.5) * T
      local xl = X0 - edgewander(0, (q + 1) * T)
      local xr = X0 + nc * P + edgewander(1, (q + 1) * T)
      local bulge = (0.42 + 0.20 * hash01(q, 3, S.warpseed + 19)) * T
      if q % 2 == 0 then
        local p = f3(xl) .. " " .. f3(y1) .. " m " .. f3(xl - bulge) .. " "
          .. f3(y1) .. " " .. f3(xl - bulge) .. " " .. f3(y2) .. " " .. f3(xl) .. " " .. f3(y2) .. " c"
        add("loop", wc, p)
        if lx < 0.3 then add("loophi", wchi, p) end
      else
        local p = f3(xr) .. " " .. f3(y1) .. " m " .. f3(xr + bulge) .. " "
          .. f3(y1) .. " " .. f3(xr + bulge) .. " " .. f3(y2) .. " " .. f3(xr) .. " " .. f3(y2) .. " c"
        add("loop", wc, p)
        if lx > -0.3 then add("loophi", wchi, p) end
      end
    end
  end

  -- the light: its horizontal direction (lx, ly), and the strength of the
  -- highlight on a fibre along t (Kajiya and Kay: the highlight of a
  -- cylinder is strongest when the light is square to its axis)
  local el = math.rad(relief and relief.elevation or 35)
  local Lx, Ly, Lz = math.cos(el) * lx, math.cos(el) * ly, math.sin(el)
  local function kk(tx, ty)
    local tl = tx * Lx + ty * Ly
    return (1 - tl * tl) ^ 2
  end
  local kkh, kkv = kk(1, 0), kk(0, 1)

  local bleed = 0.03                     -- bp: no hairline between runs
  local show_fibres = S.fibres and threads
  local f_dens = max(0.25, min(2.5, tonumber(S.fibredensity) or 1))
  local gt_mode = S.gridthreads or "1"
  local k_ground = twistZ and 0.48 or -0.48

  -- Luminance-adaptive spun-ply shading in linear light + Kubelka-Munk darks:
  -- dark yarns (black/indigo) read via warm grazing ply crests over deep crevices;
  -- mid/bright yarns read via rich chromatic ply grooves + luminous crowns.
  local function ply_tones(col, cfac)
    local L = lum(col)
    local dk_amt, rim_amt, lt_amt, hi_amt
    if L < 0.16 then
      dk_amt  = 0.56 * cfac
      rim_amt = 0.40 * cfac
      lt_amt  = (0.14 + 0.08 * (L / 0.16)) * cfac
      hi_amt  = (0.24 + 0.06 * (L / 0.16)) * cfac
    elseif L < 0.68 then
      dk_amt  = 0.36 * cfac
      rim_amt = 0.26 * cfac
      lt_amt  = 0.13 * cfac
      hi_amt  = 0.26 * cfac
    else
      dk_amt  = 0.32 * cfac
      rim_amt = 0.22 * cfac
      lt_amt  = 0.08 * cfac
      hi_amt  = 0.18 * cfac
    end
    return ydark(col, clamp(dk_amt)),
           ydark(col, clamp(rim_amt)),
           ylight(col, clamp(lt_amt)),
           ylight(col, clamp(hi_amt))
  end

  local dye = S.dye or {}
  local function groundcolour(i)
    local gi = groundat(i)
    local dy = dye[i]
    if gi and dy then return dy end     -- warp ikat: the dye shows
    return gi
  end
  -- the swelling of the selvedges (edgewander, above)
  if hand > 0 and nc > 0 and not S.shadow then
    for side = 0, 1 do
      local c = (side == 0) and 0 or (nc - 1)
      local xe = (side == 0) and X0 or (X0 + nc * P)
      local sgn = (side == 0) and -1 or 1
      for r = 0, nr - 1 do
        local gi = groundcolour(c * nr + r)
        local col = M.last.endcolour and M.last.endcolour(c, (side == 0) and 0 or (b - 1), r)
          or (gi and colours[gi])
        if col then
          local ya, yb = Y0 + r * P, Y0 + (r + 1) * P
          local wa, wb = edgewander(side, ya - Y0), edgewander(side, yb - Y0)
          local p = f3(xe) .. " " .. f3(ya - 0.03) .. " m " .. f3(xe + sgn * wa) .. " " .. f3(ya - 0.03)
            .. " l " .. f3(xe + sgn * wb) .. " " .. f3(yb + 0.03) .. " l " .. f3(xe) .. " " .. f3(yb + 0.03) .. " l h"
          add("edgew", col, p)
        end
      end
    end
  end

  -- Ground lighting is composited via the smooth PDF Multiply XObject over
  -- 100% of ground fill + beads/ribs, so gfill merges cleanly without splitting by lf
  local use_mul_relief = (depth > 0) and (gmap ~= nil) and (pdf ~= nil)
  for c = 0, nc - 1 do
    local tone = grainmode and mottle(c + 0.5) or coltone[c]
    local x = X0 + c * Px
    local r = 0
    while r < nr do
      local gi = groundcolour(c * nr + r)
      local lf = (use_mul_relief or grainmode) and 1 or (light[c * nr + r] or 1)
      local r1 = r + 1
      while r1 < nr and groundcolour(c * nr + r1) == gi
            and (use_mul_relief or grainmode or (light[c * nr + r1] or 1) == lf) do
        r1 = r1 + 1
      end
      if gi then
        local g0 = colours[gi]
        local base = {g0[1] * tone * lf, g0[2] * tone * lf, g0[3] * tone * lf}
        local fill = base
        if grainmode then
          -- ground lies flat under fine warp ends; Multiply gmap_obj composites soft relief shadows over it
          base = {g0[1] * tone, g0[2] * tone, g0[3] * tone}
          -- between the ends: the weft, where it is given, half hidden
          fill = S.weft and {0.5 * (S.weft[1] + base[1]), 0.5 * (S.weft[2] + base[2]),
                             0.5 * (S.weft[3] + base[3])}
            or ydark(base, 0.20 * contrast)
        elseif yarns then
          local gapAmt = show_fibres and 0.44 or (matte and ((gaxis == "h") and 0.26 or 0.18) or 0.48)
          fill = S.weft and {S.weft[1] * lf, S.weft[2] * lf, S.weft[3] * lf}
                 or ydark(base, gapAmt * contrast)
        end
        local y, h = Y0 + r * P, (r1 - r) * P
        add("gfill", fill, rect(x - bleed, y - bleed, P + 2 * bleed, h + 2 * bleed))
      end
      r = r1
    end
    r = 0
    while r < nr do
      local gi = groundcolour(c * nr + r)
      local st = stripeat(c, r)
      local r1 = r + 1
      while r1 < nr and groundcolour(c * nr + r1) == gi and stripeat(c, r1) == st do
        r1 = r1 + 1
      end
      if gi and grainmode and (yarns or st) and (gdir ~= "horizontal" or st) then
        -- the fine warp: gends ends across the cell, each its own tone
        -- (plant-dyed, hand-spun), up over every other pick
        local g0 = colours[gi]
        local y, h = Y0 + r * P, (r1 - r) * P
        local tg = P / gends
        for jj = 0, gends - 1 do
          local xt = x + (jj + 0.5) * tg
          -- a warp stripe at the density of the warp (version 3.5): its
          -- colours follow one another end by end, as the stripe is warped,
          -- not stretched over the width of a stitch or a brick
          local tc
          if st then
            local n = #st.pat
            local v = st.pat[(c * gends + jj) % n + 1]
            tc = v or nil
          end
          if not tc and upper[c] and jj % 2 == 1 then
            local u = colours[upper[c]]
            -- the upper layer shows only between the picks that cover it
            tc = {0.28 * u[1] + 0.72 * g0[1], 0.28 * u[2] + 0.72 * g0[2], 0.28 * u[3] + 0.72 * g0[3]}
          end
          local e = c * gends + jj
          local et = (1 + (floor(mix01(e, 3, S.warpseed) * 5) - 2) * 0.022) * mottle(c + (jj + 0.5) / gends)
          local src = tc or g0
          local col = {clamp(src[1] * et), clamp(src[2] * et), clamp(src[3] * et)}
          local up = (r * b + e + flip) % 2 == 0
          add("gwb", ydark(col, 0.16 * contrast), seg(xt, y, xt, y + h))
          add(up and "gw0" or "gw1", col, seg(xt, y, xt, y + h))
          if yarns then
            local xh = xt + 0.18 * tg * lx
            add(up and "gwhi0" or "gwhi1", ylight(col, (0.05 + 0.04 * lum(col)) * contrast),
                seg(xh, y, xh, y + h))
          end
        end
      -- Vertical ground beads when gaxis == "v", or on explicit vertical warp-stripe columns
      elseif gi and not grainmode and (gaxis == "v" or st) then
        local g0 = colours[gi]
        local base = {g0[1] * tone, g0[2] * tone, g0[3] * tone}
        local y, h = Y0 + r * P, (r1 - r) * P
        if yarns then
          for j = 0, b - 1 do
            local xt = x + (j + 0.5) * T
            local up = (r * b + c * b + j + flip) % 2 == 0
            local tc = st and st.th[j]
            local col = tc and {tc[1] * tone, tc[2] * tone, tc[3] * tone} or base
            if show_fibres then
              local pdk, prim, plt, phi = ply_tones(col, contrast)
              local darkb = lum(col) < 0.14
              local bcol = darkb and ylight(col, 0.08 * contrast) or col
              local ccol = darkb and ylight(col, 0.03 * contrast) or ydark(col, 0.22 * contrast)
              local ph = floor(hash01(c * b + j, 5, S.warpseed + 13) * 4)
              add("beadcore", ccol, seg(xt, y, xt, y + h))
              add(up and "beadsh0" or "beadsh1", prim, seg(xt, y, xt, y + h))
              add(up and "bead0" or "bead1", bcol, seg(xt, y, xt, y + h))
              -- Phase-randomized 3-ply twisted cord grooves & soft ply crests (eliminates Moire grid)
              add((up and "beadtw0_" or "beadtw1_") .. ph, pdk,
                  seg(xt, y - k_ground * xt, xt, y + h - k_ground * xt))
              local xfl = xt + 0.08 * T * lx
              add((up and "beadfl0_" or "beadfl1_") .. ph, darkb and ylight(col, 0.15 * contrast) or plt,
                  seg(xfl, y - k_ground * xfl, xfl, y + h - k_ground * xfl))
            else
              add(up and "bead0" or "bead1", col, seg(xt, y, xt, y + h))
              if matte then
                local hl = ylight(col, (0.07 + 0.05 * lum(col)) * contrast)
                add(up and "beadhi0" or "beadhi1", hl,
                    seg(xt + 0.14 * T * lx, y, xt + 0.14 * T * lx, y + h))
              else
                local hl = ylight(col, (0.06 + 0.22 * kkv) * (0.6 + 0.4 * lum(col)) * contrast * 1.4)
                add(up and "beadhi0" or "beadhi1", hl,
                    seg(xt + 0.2 * T * lx, y, xt + 0.2 * T * lx, y + h))
              end
            end
          end
        else
          local hi = ylight(base, (0.05 + 0.09 * lum(base)) * contrast)
          local lo = ydark(base, 0.24 * contrast)
          for j = 0, b - 1 do
            local xt = x + j * T
            local parity = (r * b + c * b + j + flip) % 2
            local tc = st and st.th[j]
            if tc then
              local wc = {tc[1] * tone, tc[2] * tone, tc[3] * tone}
              add(parity == 0 and "warp0" or "warp1", wc,
                  seg(xt + 0.5 * T, y, xt + 0.5 * T, y + h))
              if threads then
                add(parity == 0 and "tabby0" or "tabby1",
                    ylight(wc, (0.05 + 0.09 * lum(wc)) * contrast),
                    seg(xt + 0.55 * T, y, xt + 0.55 * T, y + h))
              end
            elseif threads then
              add(parity == 0 and "tabby0" or "tabby1", hi,
                  seg(xt + 0.55 * T, y, xt + 0.55 * T, y + h))
            end
            if threads and not lean then add("groove", lo, rect(xt, y, 0.1 * T, h)) end
          end
        end
      end
      r = r1
    end
  end

  -- Horizontal ground ribs parallel to horizontal brocade floats (authentic Hainan waist-loom ground!)
  if gaxis == "h" and (not grainmode or gdir == "horizontal") then
    for r = 0, nr - 1 do
      local tone = rowtone[r]
      local y = Y0 + r * Py
      local c = 0
      while c < nc do
        local gi = groundcolour(c * nr + r)
        local st = stripeat(c, r)
        local c1 = c + 1
        while c1 < nc and groundcolour(c1 * nr + r) == gi and (stripeat(c1, r) ~= nil) == (st ~= nil) do
          c1 = c1 + 1
        end
        if gi and not st then
          local g0 = colours[gi]
          local base = {g0[1] * tone, g0[2] * tone, g0[3] * tone}
          local x, w = X0 + c * Px, (c1 - c) * Px
          if yarns then
            local dark = lum(base) < 0.12
            local ribAmt = dark and (matte and 0.07 or 0.09) or (matte and 0.03 or 0.05)
            local beadAmt = dark and (matte and 0.13 or 0.18) or (matte and 0.07 or 0.12)
            for i = 0, b - 1 do
              local yt = y + (i + 0.5) * T
              local up = (r * b + i + c * b + flip) % 2 == 0
              local ribc = ylight(base, ribAmt * contrast)
              local beadc = ylight(base, beadAmt * contrast)
              add("grib", ribc, seg(x, yt, x + w, yt))
              if show_fibres then
                local pdk, prim, plt, phi = ply_tones(beadc, contrast)
                local ph = floor(hash01(r * b + i, 11, S.warpseed + 29) * 4)
                add(up and "hbeadsh0" or "hbeadsh1", prim, seg(x, yt, x + w, yt))
                add(up and "hbead0" or "hbead1", beadc, seg(x, yt, x + w, yt))
                add((up and "hbeadtw0_" or "hbeadtw1_") .. ph, pdk,
                    seg(x - HSLANT * k_ground * yt, yt, x + w - HSLANT * k_ground * yt, yt))
                local yfl = yt + 0.08 * T * ly
                -- Softer randomized ply crests prevent carbon-fiber screen-door Moire
                add((up and "hbeadfl0_" or "hbeadfl1_") .. ph,
                    dark and ylight(base, 0.16 * contrast) or plt,
                    seg(x - HSLANT * k_ground * yfl, yfl, x + w - HSLANT * k_ground * yfl, yfl))
              else
                add(up and "hbead0" or "hbead1", beadc, seg(x, yt, x + w, yt))
                if matte then
                  local hl = ylight(base, ((dark and 0.15 or 0.09) + 0.06 * lum(base)) * contrast)
                  add(up and "hbeadhi0" or "hbeadhi1", hl,
                      seg(x, yt + 0.15 * T * ly, x + w, yt + 0.15 * T * ly))
                else
                  local hl = ylight(base, (0.06 + 0.22 * kkh) * (0.6 + 0.4 * lum(base)) * contrast * 1.4)
                  add(up and "hbeadhi0" or "hbeadhi1", hl,
                      seg(x, yt + 0.20 * T * ly, x + w, yt + 0.20 * T * ly))
                end
              end
            end
          else
            local hi = ylight(base, (0.05 + 0.09 * lum(base)) * contrast)
            local lo = ydark(base, 0.24 * contrast)
            for i = 0, b - 1 do
              local yt = y + i * T
              local parity = (r * b + i + c * b + flip) % 2
              if threads then
                add(parity == 0 and "htabby0" or "htabby1", hi,
                    seg(x, yt + 0.55 * T, x + w, yt + 0.55 * T))
                if not lean then add("hgroove", lo, rect(x, yt, w, 0.12 * T)) end
              end
            end
          end
        end
        c = c1
      end
    end
  end

  -- the pattern. The floats touch: the face of a cloth is covered by
  -- yarn, so no ground shows between two floats or between two picks
  -- (version 3.4). Where a float ends against another float in its line,
  -- the warp end that ties it down shows as a tiny domed warp bead
  -- nestled into a soft Multiply pinch (tie speck, a fraction of a stitch).
  local ga, ge = 0, 0
  local speck = max(0, min(0.5, tonumber(opts.tiespeck) or 0.12))
  M.last.tiespeck = speck
  local mul_tint = {0.42, 0.44, 0.50}      -- cool ambient Multiply tint for soft pinches/tucks
  local tiejoint = {}
  do
    local lines = (axis == "h") and nc or nr
    tiejoint.has = function(run, dir)
      local k = (dir > 0) and (run.b + 1) or (run.a - 1)
      if k < 0 or k >= lines then return false end
      local i = (axis == "h") and (k * nr + run.fixed) or (run.fixed * nr + k)
      local ci = grid[i]
      return ci ~= nil and not isground[ci]
    end
    local function add_domed_speck(ax, cx, cy, sw, across, wc, cbase)
      if sw <= 0 then return end
      local bcol = ydark(wc, 0.12 * contrast)
      local hcol = ylight(wc, 0.15 * contrast)
      local shcol = cbase and ydark(cbase, 0.24 * contrast) or ydark(wc, 0.30 * contrast)
      if ax == "h" then
        -- Rounded vertical warp bead nestled between floats (opaque micro-shadow avoids Poppler transparency group overhead)
        local span = max(0.02, 0.56 * across - sw)
        local ya, yb = cy - 0.5 * span, cy + 0.5 * span
        local shx = -0.45 * sw * (lx >= 0 and 1 or -1)
        add("tiespksh", shcol, seg(cx + shx, ya, cx + shx, yb))
        add("tiespk", bcol, seg(cx, ya, cx, yb))
        local hix = 0.20 * sw * (lx >= 0 and 1 or -1)
        add("tiespkhi", hcol, seg(cx + hix, ya + 0.08 * span, cx + hix, yb - 0.08 * span))
      else
        local span = max(0.02, 0.56 * across - sw)
        local xa, xb = cx - 0.5 * span, cx + 0.5 * span
        local shy = -0.45 * sw * (ly >= 0 and 1 or -1)
        add("tiespksh", shcol, seg(xa, cy + shy, xb, cy + shy))
        add("tiespk", bcol, seg(xa, cy, xb, cy))
        local hiy = 0.20 * sw * (ly >= 0 and 1 or -1)
        add("tiespkhi", hcol, seg(xa + 0.08 * span, cy + hiy, xb - 0.08 * span, cy + hiy))
      end
    end
    tiejoint.add = function(add, run, P0, Q0, cbase, other)
      if speck <= 0 then return end
      local sw = speck * P0
      local wc
      if axis == "h" then
        wc = warpcolour(min(nc - 1, run.b + 1), run.fixed)
        wc = {wc[1] * coltone[min(nc - 1, run.b + 1)], wc[2] * coltone[min(nc - 1, run.b + 1)],
              wc[3] * coltone[min(nc - 1, run.b + 1)]}
        local xj = X0 + (run.b + 1 + rowoff(run.fixed)) * P0
        local y0 = Y0 + run.fixed * Q0
        add_domed_speck("h", xj, y0 + 0.5 * Q0, sw, Q0, wc, other or cbase)
      else
        wc = M.last.weft or {0, 0, 0}
        local yj = Y0 + (run.b + 1) * P0
        local x0 = X0 + run.fixed * Q0
        add_domed_speck("v", x0 + 0.5 * Q0, yj, sw, Q0, wc, other or cbase)
      end
    end
    tiejoint.next = function(run)
      local k = run.b + 1
      local i = (axis == "h") and (k * nr + run.fixed) or (run.fixed * nr + k)
      local ci = grid[i]
      local c0 = ci and colours[ci]
      if not c0 then return nil end
      local tn = (axis == "h") and rowtone[run.fixed] or coltone[run.fixed]
      return {c0[1] * tn, c0[2] * tn, c0[3] * tn}
    end
    tiejoint.inner = function(add, cbase, bc, ax, pos, a0, across, P0)
      local sw = min(speck * P0, 0.9 * T)
      if ax == "h" then
        if sw > 0 then add_domed_speck("h", pos, a0 + 0.5 * across, sw, across, bc, cbase) end
      else
        if sw > 0 then add_domed_speck("v", a0 + 0.5 * across, pos, sw, across, bc, cbase) end
      end
    end
  end
  local depthf = (depth > 0) and depth or 0.25

  local fhash = hash01

  local function subthread_count(run)
    return M.threads_of_row(gt_mode, run.fixed, S.warpseed)
  end

  local function lyrsuf(m) return (m == 1) and "" or ("_" .. m) end

  -- Cubic Bezier helper for curling micro-fibres
  local function cbez(x0, y0, x1, y1, x2, y2, x3, y3)
    return f3(x0) .. " " .. f3(y0) .. " m " .. f3(x1) .. " " .. f3(y1) .. " "
      .. f3(x2) .. " " .. f3(y2) .. " " .. f3(x3) .. " " .. f3(y3) .. " c"
  end

  -- Re-engineered spun-cotton micro-fibre engine:
  -- Replaces ~156K degenerate straight cubic Beziers with O(1) sheared multi-phase
  -- dashed filament strokes per subthread (4 randomized phase buckets prevent grid lock),
  -- PLUS sparse genuinely curved organic cotton flyaway filaments at closeup densities!
  -- kshear: the shear with which the caller draws the fibre layers (0.52
  -- matte, 0.55 glossy); the strokes are pre-sheared by the same amount, so
  -- that they land on their float (version 3.5: a fixed 0.52 left glossy
  -- fibres drifting sideways up the cloth)
  local function emit_subthread_fibres(ax, x0, y0, w, h, base, s_seed, m, kshear)
    if not show_fibres then return end
    local thick = (ax == "h") and h or w
    local span = (ax == "h") and w or h
    if thick < 0.22 or span < 0.30 then return end
    local suf = lyrsuf(m)
    local k_flk = kshear or (twistZ and 0.52 or -0.52)
    local pdk, _, plt, phi = ply_tones(base, contrast)
    local function blend(a, b2, f)
      return {a[1] + (b2[1] - a[1]) * f, a[2] + (b2[2] - a[2]) * f, a[3] + (b2[3] - a[3]) * f}
    end
    local fdk = blend(base, pdk, 0.80)
    local flt = blend(base, plt, 0.82)
    local fhi = blend(base, phi, 0.88)
    local ph = floor(fhash(s_seed, 7, 19) * 2)
    local inset = min(0.18 * thick, 0.28 * span)
    local a0, a1 = inset, span - inset
    if a1 > a0 then
      if ax == "h" then
        local lsgn = (ly >= 0) and 1 or -1
        local yc = y0 + 0.5 * h
        local ydk = yc - 0.05 * h * lsgn
        local ylt = yc + 0.02 * h * lsgn
        local yhi = yc + 0.11 * h * lsgn
        local sh = HSLANT * k_flk
        add("fsh_dk" .. ph .. suf, fdk, seg(x0 + a0 - sh * ydk, ydk, x0 + a1 - sh * ydk, ydk))
        add("fsh_lt" .. ph .. suf, flt, seg(x0 + a0 - sh * ylt, ylt, x0 + a1 - sh * ylt, ylt))
        add("fsh_hi" .. ph .. suf, fhi, seg(x0 + a0 - sh * yhi, yhi, x0 + a1 - sh * yhi, yhi))
      else
        local lsgn = (lx >= 0) and 1 or -1
        local xc = x0 + 0.5 * w
        local xdk = xc - 0.05 * w * lsgn
        local xlt = xc + 0.02 * w * lsgn
        local xhi = xc + 0.11 * w * lsgn
        add("fsv_dk" .. ph .. suf, fdk, seg(xdk, y0 + a0 - k_flk * xdk, xdk, y0 + a1 - k_flk * xdk))
        add("fsv_lt" .. ph .. suf, flt, seg(xlt, y0 + a0 - k_flk * xlt, xlt, y0 + a1 - k_flk * xlt))
        add("fsv_hi" .. ph .. suf, fhi, seg(xhi, y0 + a0 - k_flk * xhi, xhi, y0 + a1 - k_flk * xhi))
      end
    end
    -- Sparse, genuinely curved organic cotton micro-fuzz / loose ply filaments
    if f_dens >= 0.4 and span > 0.7 * thick then
      local nfly = floor(span / max(1.6 * thick, 2.2) * min(1.5, f_dens) + fhash(s_seed, 41, 73))
      local dir = (twistZ and 1 or -1) * ((ax == "h") and HSLANT or 1)
      for fi = 1, min(nfly, 3) do
        local u1 = fhash(fi * 13, s_seed, 29)
        local u2 = fhash(fi * 19, s_seed, 53)
        local u3 = fhash(fi * 29, s_seed, 97)
        local pa = 0.18 * span + u1 * 0.64 * span
        local flen = (0.38 + 0.34 * u2) * thick
        local bow = (u3 - 0.5) * 0.36 * thick
        local col = (u2 > 0.5) and fhi or flt
        if ax == "h" then
          local yc = y0 + (0.28 + 0.44 * u3) * h
          local yA = max(y0 + 0.06 * h, min(y0 + 0.94 * h, yc - 0.28 * h))
          local yB = max(y0 + 0.06 * h, min(y0 + 0.94 * h, yc + 0.28 * h))
          local xa = max(x0 + 0.08 * thick, x0 + pa - 0.5 * dir * flen)
          local xb = min(x0 + span - 0.08 * thick, x0 + pa + 0.5 * dir * flen)
          local xm = 0.5 * (xa + xb)
          add("flyaway" .. suf, col,
              cbez(xa, yA, xm + bow, yA + 0.25 * (yB - yA), xm - bow, yB - 0.25 * (yB - yA), xb, yB))
        else
          local xc = x0 + (0.28 + 0.44 * u3) * w
          local xA = max(x0 + 0.06 * w, min(x0 + 0.94 * w, xc - 0.28 * w))
          local xB = max(x0 + 0.06 * w, min(x0 + 0.94 * w, xc + 0.28 * w))
          local ya = max(y0 + 0.08 * thick, y0 + pa - 0.5 * dir * flen)
          local yb = min(y0 + span - 0.08 * thick, y0 + pa + 0.5 * dir * flen)
          local ym = 0.5 * (ya + yb)
          add("flyaway" .. suf, col,
              cbez(xA, ya, xA + 0.25 * (xB - xA), ym + bow, xB - 0.25 * (xB - xA), ym - bow, xB, yb))
        end
      end
    end
  end

  if grainmode then
    -- Grains (version 3.4): every float between two binding points is a
    -- rounded grain of yarn (two or three side by side with grid threads).
    -- Lengths are kept in page proportion (x times the aspect), so that the
    -- rounding is round on the page; a grain is the rectangle inset by its
    -- corner radius, filled and stroked with round joins. Light: a soft
    -- contact shadow on the ground, chromatic Kubelka-Munk darker rim and
    -- ends, warm-key lit band, and at full detail the twist.
    local ac = (axis == "h") and a or 1        -- page factor along x
    local Hc = gcov_ac * P * ((axis == "h") and 1 or a)   -- across, on the page
    local gap = (1 - gcov_al) * P              -- along, in design units
    local sdx, sdy = -lx, -ly                  -- the shadow falls away from the light
    -- (version 3.6: the slant of 3.5 was that of the other twist; an S
    -- twist rises to the right on a horizontal float, as in the manual and
    -- the brick grains)
    local twk = twistZ and -0.55 or 0.55
    local function rr(x, y, w, h, r)
      local iw, ih = max(0, w - 2 * r), max(0, h - 2 * r)
      return rect(x + 0.5 * (w - iw), y + 0.5 * (h - ih), iw, ih)
    end
    -- one grain: along0..along1 in design units along the float, across0
    -- and hc its edge and size across, on the page; suf the layer suffix;
    -- tip0, tip1: whether a warp end passes over the start and the end
    -- (version 3.5: the yarn dives under the binding end there)
    local plyamt = mat.ply * contrast
    local function grain(along0, along1, across0, hc, base, wc, suf, gseed)
      local L = along1 - along0
      if L <= 0 then return end
      local X, Y, Wp, Hp
      if axis == "h" then
        X, Y, Wp, Hp = along0 * ac, across0, L * ac, hc
      else
        X, Y, Wp, Hp = across0, along0, hc, L
      end
      -- the yarn runs on under the binding warp at each end: the grain is
      -- drawn a little longer and its tips covered by the warp (below), so
      -- that the part in view keeps the cover that was asked for
      local tuck = 0.04 * hc
      if axis == "h" then X, Wp = X - tuck, Wp + 2 * tuck else Y, Hp = Y - tuck, Hp + 2 * tuck end
      local r0 = grainround * hc
      -- contact shading under the belly of the yarn only: no shadow at the
      -- tips, which are tucked under the warp (version 3.5; was a drop
      -- shadow all round, which made the grains look stuck on)
      local tipin = 0.24 * hc
      local sd = 0.05 * hc
      if axis == "h" then
        add("gsh" .. suf, ydark(wc, 0.32 * contrast),
            rr(X + tipin, Y + sdy * sd - 0.03 * hc, max(0, Wp - 2 * tipin), Hp + 0.06 * hc, r0))
      else
        add("gsh" .. suf, ydark(wc, 0.32 * contrast),
            rr(X + sdx * sd - 0.03 * hc, Y + tipin, Wp + 0.06 * hc, max(0, Hp - 2 * tipin), r0))
      end
      -- bright yarn on a dark ground lights the ground just around it
      if mat.bleed > 0 and lum(wc) < 0.22 and lum(base) > 0.30 then
        local f = 0.05 * mat.bleed * min(1, (lum(base) - 0.30) / 0.4)
        local glow = {wc[1] + (base[1] - wc[1]) * f, wc[2] + (base[2] - wc[2]) * f, wc[3] + (base[3] - wc[3]) * f}
        local e = 0.16 * hc
        add("gbl" .. suf, glow, rr(X - e, Y - e, Wp + 2 * e, Hp + 2 * e, r0 + e))
      end
      add("gbd" .. suf, ydark(base, 0.20 * contrast), rr(X, Y, Wp, Hp, r0))
      -- the body of the yarn in two steps, inset more at the ends, where
      -- the yarn dives under the warp, than at its sides
      for step = 1, 2 do
        local ea, ec = 0.07 * step * hc, 0.075 * step * hc
        local col = (step == 1) and ydark(base, 0.09 * contrast) or base
        local lay = ((step == 1) and "gm1" or "gmd") .. suf
        if axis == "h" then
          add(lay, col, rr(X + ea, Y + ec, Wp - 2 * ea, Hp - 2 * ec, grainround * (Hp - 2 * ec)))
        else
          add(lay, col, rr(X + ec, Y + ea, Wp - 2 * ec, Hp - 2 * ea, grainround * (Wp - 2 * ec)))
        end
      end
      if yarns then
        -- the lit band, towards the light (version 3.6: fainter where the
        -- crests of the plies are drawn)
        local plycrest = (detail >= 3 or show_fibres) and S.twiststyle == "ply"
        local lt = ylight(base, (0.08 + 0.10 * (1 - lum(base))) * contrast * (plycrest and 0.45 or 1))
        local bw = 0.30 * hc
        if axis == "h" then
          local yc = Y + 0.5 * Hp + 0.14 * hc * (ly >= 0 and 1 or -1)
          add("glt" .. suf, lt, rr(X + 0.22 * hc, yc - 0.5 * bw, Wp - 0.44 * hc, bw, 0.5 * bw))
        else
          local xc = X + 0.5 * Wp + 0.14 * hc * (lx >= 0 and 1 or -1)
          add("glt" .. suf, lt, rr(xc - 0.5 * bw, Y + 0.22 * hc, bw, Hp - 0.44 * hc, 0.5 * bw))
        end
        -- the twist of the plied yarn (version 3.6, twist style=ply): the
        -- plies cross the face of the yarn as slanted segments between
        -- crevices. A crevice follows the helix of the plies, which seen
        -- from the side is the curve along = u + (lay/2 pi) phi,
        -- across = (d/2) sin phi: slanted by the twist angle at the
        -- middle of the yarn and running along it at its edges. With
        -- <plies> plies and a twist angle theta, a lay (one turn) is
        -- pi dh / tan theta long (dh, the diameter of the helix of the ply
        -- centres: d/2 for two plies, 0.54 d for three, 0.59 d for four)
        -- and holds one crevice for each ply. Each segment is filled in the
        -- tone of its ply (the plies alternate a little warmer and a
        -- little cooler, as with material ply), and lit by a short crest
        -- towards the light. The ends of the grain, where it dives under
        -- the warp, are left plain.
        if (detail >= 3 or show_fibres) and S.twiststyle == "ply" then
          local np = S.plies
          local dh = (np == 2) and 0.5 or ((np == 3) and 0.54 or 0.59)
          local tth = math.tan(math.rad(max(10, min(60, S.twistangle))))
          local lay = math.pi * dh * hc / tth
          local pitch = lay / np
          -- S: rising to the right on a horizontal float, falling to the
          -- right across a vertical one (the middle stroke of an S)
          local sgn = twistZ and -1 or 1
          local len = (axis == "h") and Wp or Hp
          local tw = ydark(base, 0.075 * contrast)
          local plyA = {clamp(base[1] * (1 + 0.03 * plyamt)), base[2], clamp(base[3] * (1 - 0.03 * plyamt))}
          local plyB = {clamp(base[1] * (1 - 0.025 * plyamt) * 0.985), base[2] * 0.985, clamp(base[3] * (1 + 0.03 * plyamt))}
          -- (the crevices of the photographed floats are as marked as
          -- their tone changes from grain to grain; tuned by eye, to be
          -- reviewed with the artisans)
          local crev = ydark(base, (0.22 + 0.06 * (1 - lum(base))) * contrast)
          local crest = ylight(base, (0.07 + 0.08 * (1 - lum(base))) * contrast)
          local half = 0.46 * hc
          local amp = lay / (2 * math.pi)
          local NPH = 7
          -- a crevice through along position u (the middle of the yarn),
          -- as a list of points in page coordinates; phi from -lim to lim
          local function helix(u, lim, shift)
            local pts = {}
            for i = 0, NPH do
              local ph = -lim + 2 * lim * i / NPH
              local al = u + sgn * amp * ph
              local ac2 = 0.5 * hc + (shift or 0) + half * math.sin(ph)
              if axis == "h" then
                pts[#pts + 1] = {X + al, Y + ac2}
              else
                -- a vertical yarn: across is x, and the helix leans the other way
                pts[#pts + 1] = {X + ac2, Y + (2 * u - al)}
              end
            end
            return pts
          end
          local function path(pts, close)
            local t = {f3(pts[1][1]) .. " " .. f3(pts[1][2]) .. " m"}
            for i = 2, #pts do t[#t + 1] = f3(pts[i][1]) .. " " .. f3(pts[i][2]) .. " l" end
            if close then t[#t + 1] = "h" end
            return table.concat(t, " ")
          end
          local lim = 1.05                         -- 60 degrees each side of the middle
          -- the part of the grain in view (its tips dive under the warp)
          local lo, hi = 0.55 * r0 + 0.04 * hc, len - 0.55 * r0 - 0.04 * hc
          local function clip(pts)
            local out2 = {}
            for _, q in ipairs(pts) do
              local al = (axis == "h") and (q[1] - X) or (q[2] - Y)
              if al >= lo and al <= hi then out2[#out2 + 1] = q end
            end
            return out2
          end
          -- the light along the yarn: the side of each ply segment away from
          -- it is in shade, its crest leans towards it
          local la = (axis == "h") and lx or -ly
          local ls = (axis == "h") and ly or lx
          local lsg = (la >= 0) and 1 or -1
          local shade = ydark(base, (0.12 + 0.04 * (1 - lum(base))) * contrast)
          -- crevices at a random phase, continuing past the ends of the grain
          local ph0 = hash01(gseed, 3, 89) * pitch
          local kfirst = floor((lo - amp * lim - ph0) / pitch)
          local klast = ceil((hi + amp * lim - ph0) / pitch)
          local seg_i = 0
          for k2 = kfirst, klast do
            local u = ph0 + k2 * pitch
            local c1 = clip(helix(u, lim))
            local c2 = clip(helix(u + pitch, lim))
            if #c1 + #c2 >= 3 then
              local poly = {}
              for i = 1, #c1 do poly[#poly + 1] = c1[i] end
              for i = #c2, 1, -1 do poly[#poly + 1] = c2[i] end
              add("gpf" .. suf, (k2 % 2 == 0) and plyA or plyB, path(poly, true))
            end
            -- the shaded side of the segment, then its crest
            local sh = clip(helix(u + pitch * ((lsg > 0) and 0.80 or 0.20), lim * 0.9))
            if #sh >= 2 then add("gcw" .. suf, shade, path(sh)) end
            local cr = clip(helix(u + pitch * (0.5 - 0.12 * lsg), 0.75, 0.10 * hc * ((ls >= 0) and 1 or -1)))
            if #cr >= 2 then add("gcs" .. suf, crest, path(cr)) end
            if #c1 >= 2 then add("gcr" .. suf, crev, path(c1)) end
          end
                elseif detail >= 3 or show_fibres then
          local tw = ydark(base, 0.085 * contrast)
          local twa = {clamp(tw[1] * (1 + 0.025 * plyamt)), tw[2], clamp(tw[3] * (1 - 0.025 * plyamt))}
          local twb = {clamp(tw[1] * (1 - 0.02 * plyamt)), tw[2], clamp(tw[3] * (1 + 0.025 * plyamt))}
          local len = (axis == "h") and Wp or Hp
          local st0 = 0.24 * hc
          local n = floor((len - 2 * r0 - 0.2 * hc) / st0)
          for k2 = 0, n - 1 do
            local u = r0 + 0.1 * hc + (k2 + 0.5) * st0
            local col = (k2 % 2 == 0) and twa or twb
            if axis == "h" then
              local xk, yc = X + u, Y + 0.5 * Hp
              add("gtw" .. suf, col, seg(xk - twk * 0.30 * hc, yc - 0.32 * hc, xk + twk * 0.30 * hc, yc + 0.32 * hc))
            else
              local yk, xc = Y + u, X + 0.5 * Wp
              add("gtw" .. suf, col, seg(xc - 0.32 * hc, yk + twk * 0.30 * hc, xc + 0.32 * hc, yk - twk * 0.30 * hc))
            end
          end
        end
        -- spun cotton (fibres=true): fine striations inside the grain and
        -- a few short hairs that may cross its outline by up to 15 per cent
        -- of its thickness
        if show_fibres then
          local _, _, plt, phi = ply_tones(base, contrast)
          local len = (axis == "h") and Wp or Hp
          local nst = max(2, floor(3 + 2 * f_dens))
          for k2 = 1, nst do
            local u1 = hash01(gseed, k2, 61)
            local u2 = hash01(gseed, k2, 67)
            local off = (0.22 + 0.56 * u1) * hc
            local s0 = r0 * 0.6 + u2 * 0.3 * len
            local s1 = min(len - r0 * 0.6, s0 + (0.35 + 0.4 * hash01(gseed, k2, 71)) * len)
            if s1 > s0 then
              local col = (k2 % 2 == 0) and plt or phi
              if axis == "h" then
                add("gfib" .. suf, col, seg(X + s0, Y + off - 0.04 * hc, X + s1, Y + off + 0.04 * hc))
              else
                add("gfib" .. suf, col, seg(X + off - 0.04 * hc, Y + s0, X + off + 0.04 * hc, Y + s1))
              end
            end
          end
          local nh = floor(f_dens * 1.2 + hash01(gseed, 5, 79))
          for k2 = 1, min(nh, 3) do
            local u1, u2, u3 = hash01(gseed, k2, 83), hash01(gseed, k2, 89), hash01(gseed, k2, 97)
            local at = (0.2 + 0.6 * u1) * len
            local side = (u2 > 0.5) and 1 or -1
            local hl = (0.30 + 0.30 * u3) * hc
            if axis == "h" then
              local ye = (side > 0) and (Y + Hp) or Y
              local x1 = X + at
              add("gfly" .. suf, phi, cbez(x1, ye - side * 0.12 * hc, x1 + 0.3 * hl, ye + side * 0.02 * hc,
                                         x1 + 0.6 * hl, ye + side * 0.10 * hc, x1 + hl, ye + side * 0.15 * hc))
            else
              local xe = (side > 0) and (X + Wp) or X
              local y1 = Y + at
              add("gfly" .. suf, phi, cbez(xe - side * 0.12 * hc, y1, xe + side * 0.02 * hc, y1 + 0.3 * hl,
                                         xe + side * 0.10 * hc, y1 + 0.6 * hl, xe + side * 0.15 * hc, y1 + hl))
            end
          end
        end
      end
      -- the warp end that binds the yarn passes over its tips: a sliver of
      -- the ground's colour across each end of the grain, so that the yarn
      -- seems to dive under it (version 3.5)
      local cov = 0.06 * hc
      local wcl = ylight(wc, 0.04 * contrast)
      -- (over the middle of the end only, so that a short grain keeps the
      -- rounded corners of the yarn and reads as a bead, not a square)
      if axis == "h" then
        add("gtip" .. suf, wcl, rect(X - 0.02 * hc, Y + 0.2 * Hp, cov, 0.6 * Hp))
        add("gtip" .. suf, wcl, rect(X + Wp - cov + 0.02 * hc, Y + 0.2 * Hp, cov, 0.6 * Hp))
      else
        add("gtip" .. suf, wcl, rect(X + 0.2 * Wp, Y - 0.02 * hc, 0.6 * Wp, cov))
        add("gtip" .. suf, wcl, rect(X + 0.2 * Wp, Y + Hp - cov + 0.02 * hc, 0.6 * Wp, cov))
      end
    end
    -- a gaussian-like number from three hashes (mean 0, sd about 1)
    local function gnoise(i, j, k)
      return (mix01(i, j, k) + mix01(i, j, k + 1) + mix01(i, j, k + 2) - 1.5) * 2
    end
    -- the long waves of the beat across a row, shared by neighbouring rows
    -- batten bands (version 3.5): the beat is a little harder or softer
    -- over runs of eight to fifteen picks, so the rows of a band are a
    -- little plumper or thinner together (about 2 per cent at hand=1)
    local function batten(r)
      if hand <= 0 then return 1 end
      local u = r / 11.5
      local i0 = floor(u)
      local f = u - i0
      local t = f * f * (3 - 2 * f)
      local v0, v1 = mix01(i0, 31, S.warpseed), mix01(i0 + 1, 31, S.warpseed)
      return 1 + hand * 0.07 * ((v0 + (v1 - v0) * t) - 0.5)
    end
    local function rowwave(r, along)
      if hand <= 0 then return 0 end
      local ph = 6.2832 * (mix01(floor(r / 5), 11, S.warpseed) + (r % 5) / 5 * 0.15)
      return math.sin(along / (17 * P) * 6.2832 + ph)
    end
    -- whether the cell at column c, row r carries pattern (for the beat:
    -- grains with pattern above and below are packed closer)
    local function ispattern(c, r)
      if c < 0 or c >= nc or r < 0 or r >= nr then return false end
      local ci = grid[c * nr + r]
      return ci ~= nil and not isground[ci]
    end
    -- dye lot: a yarn's tone drifts slowly from one bobbin to the next
    local function dyelot(ci, r)
      if mat.dyelot <= 0 then return 1 end
      local u = r / 24
      local i0 = floor(u)
      local f = u - i0
      local t = f * f * (3 - 2 * f)
      local v0, v1 = mix01(ci, i0, S.warpseed + 101), mix01(ci, i0 + 1, S.warpseed + 101)
      return 1 + ((v0 + (v1 - v0) * t) - 0.5) * 0.06 * mat.dyelot
    end
    for _, run in ipairs(runs) do
      local c0 = colours[run.ci]
      local tone = ((axis == "h") and rowtone[run.fixed] or coltone[run.fixed]) * dyelot(run.ci, run.fixed)
      -- where the float is bound: its pins, in design units along the line
      local off = (axis == "h") and rowoff(run.fixed) or 0
      local origin = (axis == "h") and X0 or Y0
      local pinsat = {origin + (run.a + off) * P}
      for _, t in ipairs(run.ties) do
        local c, r = t, run.fixed
        if axis == "v" then c, r = run.fixed, t end
        local q = r * b + floor(b / 2)
        local shift = (pinzi and axis == "h") and ((r % 2) * floor(b / 2)) or 0
        local g0 = c * b + shift
        local j = (b == 1) and 0 or ((q + g0 + flip) % 2)
        if axis == "h" then
          pinsat[#pinsat + 1] = X0 + (min(nc * b - 1, g0 + j) + 0.5) * T
        else
          pinsat[#pinsat + 1] = Y0 + r * P + (j + 0.5) * T
        end
      end
      pinsat[#pinsat + 1] = origin + (run.b + 1 + off) * P
      -- across: the edge of the grains on the page
      local across0 = (axis == "h") and (Y0 + run.fixed * P + 0.5 * (P - Hc))
        or ((X0 + run.fixed * P) * a + 0.5 * (P * a - Hc))
      local fc, fr = run.a, run.fixed
      if axis == "v" then fc, fr = run.fixed, run.a end
      local wc0 = warpcolour(fc, fr)
      local wc = {wc0[1] * coltone[fc], wc0[2] * coltone[fc], wc0[3] * coltone[fc]}
      -- grid threads: two or three thinner threads side by side
      local m = (gt_mode == "1") and 1 or subthread_count(run)
      local suf = lyrsuf(m)
      local hm = Hc / m
      -- the size of a step across on the page (P for rows, P times the
      -- aspect for columns)
      local Pa = (axis == "h") and P or (P * a)
      local rowshift = hand * 0.022 * Pa * gnoise(run.fixed, 7, S.warpseed + 3)
      for g = 1, #pinsat - 1 do
        local g0 = pinsat[g] + 0.5 * gap
        local g1 = pinsat[g + 1] - 0.5 * gap
        if g1 - g0 < 0.25 * P then
          local mid = 0.5 * (pinsat[g] + pinsat[g + 1])
          g0, g1 = mid - 0.125 * P, mid + 0.125 * P
        end
        local gseed = run.a * 7 + g + run.fixed * 131 + run.ci * 17
        -- hand-beaten variation (material hand): each end of the grain a
        -- little longer or shorter, the grain a little plumper or thinner
        -- and a little off its row, along the slow waves of the beat
        if hand > 0 then
          local L = g1 - g0
          g0 = g0 + hand * 0.042 * L * gnoise(gseed, 1, 211)
          g1 = g1 + hand * 0.042 * L * gnoise(gseed, 2, 211)
          if g1 - g0 < 0.2 * P then
            local mid = 0.5 * (g0 + g1); g0, g1 = mid - 0.1 * P, mid + 0.1 * P
          end
        end
        local midalong = 0.5 * (g0 + g1)
        local shift = rowshift + hand * (0.05 * Pa * rowwave(run.fixed, midalong)
          + 0.018 * Pa * gnoise(gseed, 3, 223))
        -- the beat packs grains closer where there is pattern above and
        -- below: they spread towards those neighbours (not with grid
        -- threads, whose threads lie side by side)
        local grow0, grow1 = 0, 0
        if m == 1 and axis == "h" then
          local cm = floor((midalong - origin) / P - off)
          if ispattern(cm, run.fixed - 1) then grow0 = 0.025 * Pa end
          if ispattern(cm, run.fixed + 1) then grow1 = 0.025 * Pa end
        elseif m == 1 then
          local rm = floor((midalong - origin) / P)
          if ispattern(run.fixed - 1, rm) then grow0 = 0.025 * Pa end
          if ispattern(run.fixed + 1, rm) then grow1 = 0.025 * Pa end
        end
        local brow = (axis == "h") and run.fixed or floor((midalong - origin) / P)
        local plump = (1 + hand * 0.045 * gnoise(gseed, 4, 227)) * batten(brow)
        for si = 1, m do
          -- each grain its own small differences of tone, as hand-spun yarn
          local jt = 1 + (floor(hash01(run.a * 7 + g, run.fixed * 3 + si, S.warpseed + 29) * 5) - 2) * 0.02
          local base = {clamp(c0[1] * tone * jt), clamp(c0[2] * tone * jt), clamp(c0[3] * tone * jt)}
          local inset = (m > 1) and 0.04 * hm or 0
          local h0 = (hm - 2 * inset) * plump
          local e0 = across0 + (si - 1) * hm + inset + 0.5 * (hm - 2 * inset - h0) + shift
          if si == 1 then e0 = e0 - grow0; h0 = h0 + grow0 end
          if si == m then h0 = h0 + grow1 end
          grain(g0, g1, e0, h0, base, wc, suf, gseed * 3 + si)
        end
      end
    end
  elseif merged and yarns and matte then
    -- Matte spun-cotton backstrap brocade (v3.4+):
    -- directional (lx, ly) + Kajiya-Kay cylinder shading, quantized ptone buckets,
    -- translucent Multiply arch-tucks that preserve cylindrical profile & ply twist!
    local hh = P
    local k = twistZ and 0.52 or -0.52
    local function tseg_h(xa, xb, yc) return seg(xa - HSLANT * k * yc, yc, xb - HSLANT * k * yc, yc) end
    -- Directional cross-yarn light parameters
    local la_m = (axis == "h") and ly or lx
    local lt_m = (axis == "h") and lx or ly
    local lsgn = (la_m >= 0) and 1 or -1
    local lmag = max(0.30, abs(la_m))
    local kk_fac = 0.78 + 0.34 * ((axis == "h") and kkh or kkv)
    -- Directional arch-tuck widths along the float (sunward plunge gentler, leeward deeper)
    local sun_left = (lt_m < 0)
    for _, run in ipairs(runs) do
      local c0 = colours[run.ci]
      local tone = (axis == "h") and rowtone[run.fixed] or coltone[run.fixed]
      local len = run.b - run.a + 1
      local m = subthread_count(run)
      local suf = lyrsuf(m)
      local legacy = (m == 1) and not show_fibres
      local lwaver = legacy and (fhash(run.a + run.b, run.fixed, S.warpseed + 7) - 0.5) * 0.05 * P or 0
      local x0, y0, w, h
      if axis == "h" then
        x0 = X0 + (run.a + rowoff(run.fixed)) * P + ge / 2
        y0 = Y0 + run.fixed * P + ga / 2 + lwaver
        w, h = max(0.3 * P, len * P - ge), hh
      else
        x0 = X0 + run.fixed * P + ga / 2 + lwaver
        y0 = Y0 + run.a * P + ge / 2
        w, h = hh, max(0.3 * P, len * P - ge)
      end

      -- under the yarn, the whole cell of the float in the yarn's own
      -- chromatic shadow: between threads and at the ends it shows yarn, not ground
      local cb = {c0[1] * tone, c0[2] * tone, c0[3] * tone}
      if axis == "h" then
        add("ybase", ydark(cb, 0.28 * contrast),
            rect(X0 + (run.a + rowoff(run.fixed)) * P, Y0 + run.fixed * P, len * P, P))
      else
        add("ybase", ydark(cb, 0.28 * contrast), rect(X0 + run.fixed * P, Y0 + run.a * P, P, len * P))
      end

      local sub_h = hh / m
      local cap_in = 0
      if legacy then
        local sbin = floor(fhash(run.a, run.fixed, S.warpseed + 17) * 3)
        local slub = (sbin == 0) and 0.985 or ((sbin == 2) and 1.015 or 1.0)
        local base = {clamp(c0[1] * tone * slub), clamp(c0[2] * tone * slub), clamp(c0[3] * tone * slub)}
        local dk = ydark(base, (0.16 + 0.05 * lmag) * contrast)
        local crown = ylight(base, 0.095 * kk_fac * contrast)
        if axis == "h" then
          local yc = y0 + h / 2
          if depth > 0 then
            add("yshadow", ydark(base, 0.28 * contrast),
                seg(x0, yc - lsgn * (0.12 + 0.03 * lmag) * h, x0 + w, yc - lsgn * (0.12 + 0.03 * lmag) * h))
          end
          add("ybody", dk, seg(x0, yc - lsgn * 0.04 * h, x0 + w, yc - lsgn * 0.04 * h))
          add("ylit", base, seg(x0, yc + lsgn * 0.05 * h, x0 + w, yc + lsgn * 0.05 * h))
          add("ycrown", crown, seg(x0, yc + lsgn * (0.14 + 0.04 * lmag) * h, x0 + w, yc + lsgn * (0.14 + 0.04 * lmag) * h))
          if detail >= 3 and w > 0.5 * h then
            add("ytwisth", ydark(base, 0.16 * contrast), tseg_h(x0 + 0.15 * h, x0 + w - 0.15 * h, yc))
          end
        else
          local xc = x0 + w / 2
          if depth > 0 then
            add("yshadow", ydark(base, 0.28 * contrast),
                seg(xc - lsgn * (0.12 + 0.03 * lmag) * w, y0, xc - lsgn * (0.12 + 0.03 * lmag) * w, y0 + h))
          end
          add("ybody", dk, seg(xc - lsgn * 0.04 * w, y0, xc - lsgn * 0.04 * w, y0 + h))
          add("ylit", base, seg(xc + lsgn * 0.05 * w, y0, xc + lsgn * 0.05 * w, y0 + h))
          add("ycrown", crown, seg(xc + lsgn * (0.14 + 0.04 * lmag) * w, y0, xc + lsgn * (0.14 + 0.04 * lmag) * w, y0 + h))
          if detail >= 3 and h > 0.5 * w then
            add("ytwistv", ydark(base, 0.16 * contrast),
                seg(xc, y0 + 0.15 * w - k * xc, xc, y0 + h - 0.15 * w - k * xc))
          end
        end
      end
      for si = 1, (legacy and 0 or m) do
        local s_seed = run.fixed * 97 + run.a * 13 + si * 31 + S.warpseed
        -- Quantized 3-level combined slub + per-thread tone preserves compact PDF color buckets!
        local sbin = floor(fhash(run.a + si * 3, run.fixed + run.ci * 7, S.warpseed + 17) * 3)
        local slub = (sbin == 0) and 0.988 or ((sbin == 2) and 1.012 or 1.0)
        local base = {clamp(c0[1] * tone * slub),
                      clamp(c0[2] * tone * slub),
                      clamp(c0[3] * tone * slub)}
        local pdk, prim, plt, phi = ply_tones(base, contrast)
        local dk = show_fibres and prim or ydark(base, (0.15 + 0.04 * lmag) * contrast)
        local crown = show_fibres and plt or ylight(base, 0.085 * kk_fac * contrast)
        local waver = (fhash(run.a + run.b + si * 11, run.fixed, S.warpseed + 7) - 0.5) * 0.03 * sub_h
        if axis == "h" then
          local sy0 = y0 + (si - 1) * sub_h + waver
          local yc = sy0 + 0.5 * sub_h
          local xa, xb = x0 + cap_in, max(x0 + cap_in, x0 + w - cap_in)
          if depth > 0 or m > 1 or show_fibres then
            local shc = ydark(base, (show_fibres and 0.36 or 0.28) * contrast)
            add("yshadow" .. suf, shc, seg(xa, yc - lsgn * (0.13 + 0.03 * lmag) * sub_h, xb, yc - lsgn * (0.13 + 0.03 * lmag) * sub_h))
          end
          add("ybody" .. suf, dk, seg(xa, yc - lsgn * 0.04 * sub_h, xb, yc - lsgn * 0.04 * sub_h))
          add("ylit" .. suf, base, seg(xa, yc + lsgn * 0.05 * sub_h, xb, yc + lsgn * 0.05 * sub_h))
          add("ycrown" .. suf, crown, seg(xa, yc + lsgn * (0.14 + 0.04 * lmag) * sub_h, xb, yc + lsgn * (0.14 + 0.04 * lmag) * sub_h))
          if show_fibres then
            local tw_in = min(0.20 * sub_h, 0.24 * w)
            local twa = x0 + tw_in
            local twb = x0 + w - tw_in
            if twb > twa then
              add("ytwisth" .. suf, pdk, seg(twa - HSLANT * k * yc, yc, twb - HSLANT * k * yc, yc))
              local yhi = yc + 0.09 * sub_h * lsgn
              add("ytwisthhi" .. suf, phi, seg(twa - HSLANT * k * yhi, yhi, twb - HSLANT * k * yhi, yhi))
            end
          elseif detail >= 3 and w > 0.5 * sub_h then
            add("ytwisth" .. suf, ydark(base, 0.16 * contrast),
                seg(x0 + 0.15 * sub_h - HSLANT * k * yc, yc, x0 + w - 0.15 * sub_h - HSLANT * k * yc, yc))
          end
          emit_subthread_fibres("h", x0, sy0, w, sub_h, base, s_seed, m)
        else
          local sx0 = x0 + (si - 1) * sub_h + waver
          local xc = sx0 + 0.5 * sub_h
          local ya, yb = y0 + cap_in, max(y0 + cap_in, y0 + h - cap_in)
          if depth > 0 or m > 1 or show_fibres then
            local shc = ydark(base, (show_fibres and 0.36 or 0.28) * contrast)
            add("yshadow" .. suf, shc, seg(xc - lsgn * (0.13 + 0.03 * lmag) * sub_h, ya, xc - lsgn * (0.13 + 0.03 * lmag) * sub_h, yb))
          end
          add("ybody" .. suf, dk, seg(xc - lsgn * 0.04 * sub_h, ya, xc - lsgn * 0.04 * sub_h, yb))
          add("ylit" .. suf, base, seg(xc + lsgn * 0.05 * sub_h, ya, xc + lsgn * 0.05 * sub_h, yb))
          add("ycrown" .. suf, crown, seg(xc + lsgn * (0.14 + 0.04 * lmag) * sub_h, ya, xc + lsgn * (0.14 + 0.04 * lmag) * sub_h, yb))
          if show_fibres then
            local tw_in = min(0.20 * sub_h, 0.24 * h)
            local twa = y0 + tw_in
            local twb = y0 + h - tw_in
            if twb > twa then
              add("ytwistv" .. suf, pdk, seg(xc, twa - k * xc, xc, twb - k * xc))
              local xhi = xc + 0.09 * sub_h * lsgn
              add("ytwistvhi" .. suf, phi, seg(xhi, twa - k * xhi, xhi, twb - k * xhi))
            end
          elseif detail >= 3 and h > 0.5 * sub_h then
            add("ytwistv" .. suf, ydark(base, 0.16 * contrast),
                seg(xc, y0 + 0.15 * sub_h - k * xc, xc, y0 + h - 0.15 * sub_h - k * xc))
          end
          emit_subthread_fibres("v", sx0, y0, sub_h, h, base, s_seed, m)
        end
      end

      -- the tie-downs inside the float: a narrow speck of the binding end
      for _, t in ipairs(run.ties) do
        local c, r = t, run.fixed
        if axis == "v" then c, r = run.fixed, t end
        local wc = warpcolour(c, r)
        local bc = {wc[1] * coltone[c], wc[2] * coltone[c], wc[3] * coltone[c]}
        local q = r * b + floor(b / 2)
        local shift = (pinzi and axis == "h") and ((r % 2) * floor(b / 2)) or 0
        local g0 = c * b + shift
        local j = (b == 1) and 0 or ((q + g0 + flip) % 2)
        local g = min(nc * b - 1, g0 + j)
        if axis == "h" then
          tiejoint.inner(add, cb, bc, "h", X0 + (g + 0.5) * T, Y0 + run.fixed * P, P, P)
        else
          tiejoint.inner(add, cb, bc, "v", Y0 + r * P + (j + 0.5) * T, X0 + run.fixed * P, P, P)
        end
      end
      -- where another float follows in the line: the binding end between them
      if tiejoint.has(run, 1) then tiejoint.add(add, run, P, P, cb, tiejoint.next(run)) end
    end
  elseif merged and yarns then
    -- Classic glossy capsule yarn shader (yarn finish=glossy)
    local hh = P
    local soff = 0.13 * P * (0.6 + 1.2 * depth)
    local k = twistZ and 0.55 or -0.55
    for _, run in ipairs(runs) do
      local c0 = colours[run.ci]
      local tone = (axis == "h") and rowtone[run.fixed] or coltone[run.fixed]
      local base = {c0[1] * tone, c0[2] * tone, c0[3] * tone}
      local len = run.b - run.a + 1
      local m = subthread_count(run)
      local suf = lyrsuf(m)
      local x0, y0, w, h
      if axis == "h" then
        x0, y0 = X0 + (run.a + rowoff(run.fixed)) * P + ge / 2, Y0 + run.fixed * P + ga / 2
        w, h = len * P - ge, hh
      else
        x0, y0 = X0 + run.fixed * P + ga / 2, Y0 + run.a * P + ge / 2
        w, h = hh, len * P - ge
      end
      local sub_h = hh / m
      local gc, gr = run.a, run.fixed
      if axis == "v" then gc, gr = run.fixed, run.a end
      local gi = groundat(gc * nr + gr)
      local gcol = gi and colours[gi] or S.grounds[1] or {0, 0, 0}
      local spec = (axis == "h") and kkh or kkv
      local la = (axis == "h") and ly or lx
      local pdk, _, _, phi = ply_tones(base, contrast)
      if axis == "h" then
        add("ybase", mix(base, 0, 0.30 * contrast),
            rect(X0 + (run.a + rowoff(run.fixed)) * P, Y0 + run.fixed * P, len * P, P))
      else
        add("ybase", mix(base, 0, 0.30 * contrast), rect(X0 + run.fixed * P, Y0 + run.a * P, P, len * P))
      end
      for si = 1, m do
        local s_seed = run.fixed * 97 + run.a * 13 + si * 31 + S.warpseed
        local sx0, sy0, sx1, sy1, bx0, by0
        if axis == "h" then
          bx0, by0 = x0, y0 + (si - 1) * sub_h
          local yc = by0 + sub_h / 2
          sx0, sx1 = x0 + sub_h / 2, max(x0 + sub_h / 2, x0 + w - sub_h / 2)
          sy0, sy1 = yc, yc
        else
          bx0, by0 = x0 + (si - 1) * sub_h, y0
          local xc = bx0 + sub_h / 2
          sx0, sx1 = xc, xc
          sy0, sy1 = y0 + sub_h / 2, max(y0 + sub_h / 2, y0 + h - sub_h / 2)
        end
        if depth > 0 then
          local dx2, dy2 = -lx * soff * 1.6 / m, -ly * soff * 1.6 / m
          add("yshadow2" .. suf, mix(base, 0, 0.24 * contrast),
              seg(sx0 + dx2, sy0 + dy2, sx1 + dx2, sy1 + dy2))
          add("yshadow" .. suf, mix(base, 0, 0.40 * contrast),
              seg(sx0 - lx * soff / m, sy0 - ly * soff / m, sx1 - lx * soff / m, sy1 - ly * soff / m))
        end
        local dk = mix(base, 0, (0.18 + 0.2 * depth) * contrast)
        add("ybody" .. suf, dk, seg(sx0, sy0, sx1, sy1))
        if axis == "h" then
          local dy = (la >= 0) and 0.18 * sub_h or -0.18 * sub_h
          add("ylit" .. suf, base, seg(sx0, sy0 + dy, sx1, sy1 + dy))
          if w > 0.7 * sub_h then
            local yh = (la >= 0) and (by0 + 0.66 * sub_h) or (by0 + 0.2 * sub_h)
            add("yspec", mix(base, 1, (0.08 + 0.3 * spec) * contrast),
                rect(x0 + 0.3 * sub_h, yh, w - 0.6 * sub_h, 0.13 * sub_h))
          end
          if show_fibres then
            local yc = by0 + sub_h / 2
            local tw_in = min(0.32 * sub_h, 0.36 * w)
            local twa, twb = x0 + tw_in, x0 + w - tw_in
            if twb > twa then
              add("ytwisth" .. suf, pdk, seg(twa - HSLANT * k * yc, yc, twb - HSLANT * k * yc, yc))
              local yhi = yc + 0.09 * sub_h * (la >= 0 and 1 or -1)
              add("ytwisthhi" .. suf, phi, seg(twa - HSLANT * k * yhi, yhi, twb - HSLANT * k * yhi, yhi))
            end
          elseif detail >= 3 and w > 0.6 * sub_h then
            local yc = by0 + sub_h / 2
            add("ytwisth" .. suf, mix(base, 0, 0.22 * contrast),
                seg(x0 + 0.25 * sub_h - HSLANT * k * yc, yc, x0 + w - 0.25 * sub_h - HSLANT * k * yc, yc))
          end
          emit_subthread_fibres("h", bx0, by0, w, sub_h, base, s_seed, m, k)
        else
          local dx = (la >= 0) and 0.18 * sub_h or -0.18 * sub_h
          add("ylit" .. suf, base, seg(sx0 + dx, sy0, sx1 + dx, sy1))
          if h > 0.7 * sub_h then
            local xh = (la >= 0) and (bx0 + 0.66 * sub_h) or (bx0 + 0.2 * sub_h)
            add("yspec", mix(base, 1, (0.08 + 0.3 * spec) * contrast),
                rect(xh, y0 + 0.3 * sub_h, 0.13 * sub_h, h - 0.6 * sub_h))
          end
          if show_fibres then
            local xc = bx0 + sub_h / 2
            local tw_in = min(0.32 * sub_h, 0.36 * h)
            local twa, twb = y0 + tw_in, y0 + h - tw_in
            if twb > twa then
              add("ytwistv" .. suf, pdk, seg(xc, twa - k * xc, xc, twb - k * xc))
              local xhi = xc + 0.09 * sub_h * (la >= 0 and 1 or -1)
              add("ytwistvhi" .. suf, phi, seg(xhi, twa - k * xhi, xhi, twb - k * xhi))
            end
          elseif detail >= 3 and h > 0.6 * sub_h then
            local xc = bx0 + sub_h / 2
            add("ytwistv" .. suf, mix(base, 0, 0.22 * contrast),
                seg(xc, y0 + 0.25 * sub_h - k * xc, xc, y0 + h - 0.25 * sub_h - k * xc))
          end
          emit_subthread_fibres("v", bx0, by0, sub_h, h, base, s_seed, m, k)
        end
      end
      for _, t in ipairs(run.ties) do
        local c, r = t, run.fixed
        if axis == "v" then c, r = run.fixed, t end
        local wc = warpcolour(c, r)
        local bc = {wc[1] * coltone[c], wc[2] * coltone[c], wc[3] * coltone[c]}
        local q = r * b + floor(b / 2)
        local shift = (pinzi and axis == "h") and ((r % 2) * floor(b / 2)) or 0
        local g0 = c * b + shift
        local j = (b == 1) and 0 or ((q + g0 + flip) % 2)
        local g = min(nc * b - 1, g0 + j)
        if axis == "h" then
          tiejoint.inner(add, base, bc, "h", X0 + (g + 0.5) * T, Y0 + run.fixed * P, P, P)
        else
          tiejoint.inner(add, base, bc, "v", Y0 + r * P + (j + 0.5) * T, X0 + run.fixed * P, P, P)
        end
      end
      if tiejoint.has(run, 1) then tiejoint.add(add, run, P, P, base, tiejoint.next(run)) end
    end
  elseif merged then
    for _, run in ipairs(runs) do
      local c0 = colours[run.ci]
      local tone = (axis == "h") and rowtone[run.fixed] or coltone[run.fixed]
      local base = {c0[1] * tone, c0[2] * tone, c0[3] * tone}
      local len = run.b - run.a + 1
      local x0, y0, w, hh
      if axis == "h" then
        x0, y0 = X0 + (run.a + rowoff(run.fixed)) * Px + ge / 2, Y0 + run.fixed * Py + ga / 2
        w, hh = len * Px - ge, Py - ga
      else
        x0, y0 = X0 + run.fixed * Px + ga / 2, Y0 + run.a * Py + ge / 2
        w, hh = Px - ga, len * Py - ge
      end
      -- lean: one flat float, lightened a little to keep the mean colour
      -- of the fibres and highlights it leaves out
      add("sfill", lean and mix(base, 1, 0.1 * contrast) or base, rect(x0, y0, w, hh))
      if threads then
        -- across the yarn: a rounded crown, lit on the side facing the light
        local la = (axis == "h") and ly or lx      -- light across the yarn
        local sh = mix(base, 0, (0.16 + 0.30 * abs(la) * depthf * 2) * contrast)
        local hl = mix(base, 1, (0.05 + 0.20 * abs(la) * depthf * 2) * contrast)
        local pinch = mix(base, 0, 0.18 * contrast)
        if axis == "h" then
          local lo, up = rect(x0, y0, w, 0.2 * hh), rect(x0, y0 + 0.8 * hh, w, 0.2 * hh)
          if not lean then
            add("shade", sh, (la >= 0) and lo or up)
            add("lit", hl, (la >= 0) and rect(x0, y0 + 0.6 * hh, w, 0.13 * hh)
                                      or rect(x0, y0 + 0.27 * hh, w, 0.13 * hh))
            local cap = min(0.16 * Px, 0.25 * w)
            add("shade", pinch, rect(x0, y0, cap, hh))
            add("shade", pinch, rect(x0 + w - cap, y0, cap, hh))
          end
        else
          local le, ri = rect(x0, y0, 0.2 * w, hh), rect(x0 + 0.8 * w, y0, 0.2 * w, hh)
          if not lean then
            add("shade", sh, (la >= 0) and le or ri)
            add("lit", hl, (la >= 0) and rect(x0 + 0.6 * w, y0, 0.13 * w, hh)
                                      or rect(x0 + 0.27 * w, y0, 0.13 * w, hh))
            local cap = min(0.16 * Py, 0.25 * hh)
            add("shade", pinch, rect(x0, y0, w, cap))
            add("shade", pinch, rect(x0, y0 + hh - cap, w, cap))
          end
        end
        -- binding points: a ground end crosses over the float
        for _, t in ipairs(run.ties) do
          local c, r = t, run.fixed
          if axis == "v" then c, r = run.fixed, t end
          local wc = warpcolour(c, r)
          local lf = 1
          local bc = {wc[1] * coltone[c] * lf, wc[2] * coltone[c] * lf, wc[3] * coltone[c] * lf}
          if axis == "h" then
            tiejoint.inner(add, base, bc, "h", X0 + (t + 0.5 + rowoff(r)) * Px, y0, hh, Px)
          else
            tiejoint.inner(add, base, bc, "v", Y0 + (t + 0.5) * Py, x0, w, Py)
          end
        end
        if tiejoint.has(run, 1) then
          tiejoint.add(add, run, (axis == "h") and Px or Py, (axis == "h") and Py or Px, base, tiejoint.next(run))
        end
        -- one fibre highlight per thread, along each stretch between pins
        local fb = mix(base, 1, (0.08 + 0.16 * lum(base)) * contrast)
        local p = lean and {} or pins(run)
        for i = 1, #p - 1 do
          local s0, s1 = p[i] + ((i > 1) and 0.3 or 0.2), p[i + 1] - ((i < #p - 1) and 0.3 or 0.2)
          if s1 > s0 then
            for j = 0, b - 1 do
              local f = 0.5 + (j - (b - 1) / 2) * 0.6 / b
              if axis == "h" then
                local ty = y0 + f * hh
                local off = rowoff(run.fixed)
                add("fibre", fb, seg(X0 + (s0 + off) * Px, ty, X0 + (s1 + off) * Px, ty))
              else
                local tx = x0 + f * w
                add("fibre", fb, seg(tx, Y0 + s0 * Py, tx, Y0 + s1 * Py))
              end
            end
          end
        end
      end
    end
  else
    -- version 1.1: one square float per stitch
    local gap = 0
    local edges = {{1, 0}, {-1, 0}, {0, 1}, {0, -1}}
    for c = 0, nc - 1 do
      local tone = coltone[c]
      for r = 0, nr - 1 do
        local x = X0 + (c + rowoff(r)) * Px
        local ci = grid[c * nr + r]
        if ci and not isground[ci] then
          local c0 = colours[ci]
          local base = {c0[1] * tone, c0[2] * tone, c0[3] * tone}
          local y = Y0 + r * Py
          local sw, shh = Px - gap, Py - gap
          add("sfill", base, rect(x + gap / 2, y + gap / 2, sw, shh))
          -- every stitch a float: the binding end between two of them
          local one = {fixed = (axis == "h") and r or c, a = (axis == "h") and c or r, ci = ci}
          one.b = one.a
          if threads and tiejoint.has(one, 1) then
            tiejoint.add(add, one, (axis == "h") and Px or Py, (axis == "h") and Py or Px, base, tiejoint.next(one))
          end
          if threads then
            local sh = mix(base, 0, 0.28 * contrast)
            local fb = mix(base, 1, (0.08 + 0.16 * lum(base)) * contrast)
            if depth > 0 then
              local x0e, y0e = x + gap / 2, y + gap / 2
              for _, e in ipairs(edges) do
                if not raisedat(c + e[1], r + e[2]) then
                  local f = e[1] * lx + e[2] * ly
                  local ex, ey, ew, eh
                  if e[1] == 1 then ex, ey, ew, eh = x0e + sw - 0.16 * Px, y0e, 0.16 * Px, shh
                  elseif e[1] == -1 then ex, ey, ew, eh = x0e, y0e, 0.16 * Px, shh
                  elseif e[2] == 1 then ex, ey, ew, eh = x0e, y0e + shh - 0.16 * Py, sw, 0.16 * Py
                  else ex, ey, ew, eh = x0e, y0e, sw, 0.16 * Py end
                  if f > 0.25 then
                    add("lit", mix(base, 1, (0.10 + 0.22 * f) * depth * 2), rect(ex, ey, ew, eh))
                  elseif f < -0.25 then
                    add("shade", mix(base, 0, (0.18 + 0.40 * -f) * depth * 2), rect(ex, ey, ew, eh))
                  end
                end
              end
            elseif axis == "h" then
              add("shade", sh, rect(x + Px - gap / 2 - 0.13 * Px, y + gap / 2, 0.13 * Px, shh))
              for j = 0, b - 1 do
                local t = (0.5 + (j - (b - 1) / 2) * 0.6 / b) * Py
                add("fibre", fb, seg(x + 0.24 * Px, y + t, x + 0.76 * Px, y + t))
              end
            else
              add("shade", sh, rect(x + gap / 2, y + gap / 2, sw, 0.13 * Py))
              for j = 0, b - 1 do
                local t = (0.5 + (j - (b - 1) / 2) * 0.6 / b) * Px
                add("fibre", fb, seg(x + t, y + 0.24 * Py, x + t, y + 0.76 * Py))
              end
            end
          end
        end
      end
    end
  end

  -- the back of a brocade: where a pass of the pattern yarn ends, the
  -- yarn turns round into the next pick (a loop at the edge of the
  -- motif), or is cut and left as a short tail
  if back and technique ~= "embroidery" then
    local function pt(fixed, along)
      if axis == "h" then
        return min(X0 + nc * P, X0 + (along + rowoff(fixed)) * P), Y0 + (fixed + 0.5) * P
      end
      return X0 + (fixed + 0.5) * P, Y0 + along * P
    end
    local function endof(p, hi) return hi and (p.b + 1 - 0.2) or (p.a + 0.2) end
    local function bez(x0, y0, x1, y1, x2, y2, x3, y3)
      return f3(x0) .. " " .. f3(y0) .. " m " .. f3(x1) .. " " .. f3(y1) .. " "
        .. f3(x2) .. " " .. f3(y2) .. " " .. f3(x3) .. " " .. f3(y3) .. " c"
    end
    local bulge = 0.75 * P
    for _, p in ipairs(bpasses) do
      local c0 = colours[p.last]
      local body = mix(c0, 0, 0.15 * contrast)
      local hl = mix(c0, 1, 0.25 * contrast)
      local hi = (p.fixed % 2 == 0)
      if p.next then
        local q = p.next
        local x0, y0 = pt(p.fixed, endof(p, hi))
        local x3, y3 = pt(q.fixed, endof(q, hi))
        local d = hi and bulge or -bulge
        local path
        if axis == "h" then path = bez(x0, y0, x0 + d, y0, x3 + d, y3, x3, y3)
        else path = bez(x0, y0, x0, y0 + d, x3, y3 + d, x3, y3) end
        add("turn", body, path)
        if yarns then add("turnhi", hl, path) end
      else
        -- a cut end where the pass finishes
        local x0, y0 = pt(p.fixed, endof(p, hi))
        local d = hi and 0.55 * P or -0.55 * P
        if axis == "h" then add("turn", body, seg(x0, y0, x0 + d, y0 - 0.3 * P))
        else add("turn", body, seg(x0, y0, x0 - 0.3 * P, y0 + d)) end
      end
      if not p.prev then
        -- and where it starts
        local x0, y0 = pt(p.fixed, endof(p, not hi))
        local d = hi and -0.55 * P or 0.55 * P
        if axis == "h" then add("turn", body, seg(x0, y0, x0 + d, y0 + 0.3 * P))
        else add("turn", body, seg(x0, y0, x0 + 0.3 * P, y0 + d)) end
      end
    end
  end

  -- Two-tone twined heading cords (双色辫子边, border=twined or twined cord=true):
  -- interlocking S-curved alternating plies in true herringbone braid rhythm
  -- over a soft Multiply contact shadow on the hem (no detached floating pills)
  if #S.cords > 0 and not back then
    local pitch = max(1.5, 1.32 * P)
    for _, cd in ipairs(S.cords) do
      local colA = cd.colA or {0.78, 0.26, 0.20}
      local colB = cd.colB or {0.93, 0.88, 0.78}
      local dkA, dkB = ydark(colA, 0.24 * contrast), ydark(colB, 0.24 * contrast)
      local ltA, ltB = ylight(colA, 0.06 * contrast), ylight(colB, 0.06 * contrast)
      local pdkA, _, _, phiA = ply_tones(colA, contrast)
      local pdkB, _, _, phiB = ply_tones(colB, contrast)
      local shcol = ydark(colours[groundat(0) or 1] or S.grounds[1] or {0.06, 0.08, 0.11}, 0.58)
      if cd.orient == "v" then
        local xc = cd.pos * BP_PER_CM
        local yA, yB = cd.a * BP_PER_CM, cd.b * BP_PER_CM
        local shx = -0.18 * P * (lx >= 0 and 1 or -1)
        add("cordsh", shcol, seg(xc + shx, yA, xc + shx, yB))
        local n = ceil(abs(yB - yA) / pitch)
        for i = 0, n - 1 do
          local y1 = yA + i * pitch
          local y2 = min(yB, y1 + pitch * 1.12)
          local ym = 0.5 * (y1 + y2)
          local isA = (i % 2 == 0)
          local pfx = isA and "cordA_" or "cordB_"
          local dk, lt, pdk, phi = isA and dkA or dkB, isA and ltA or ltB, isA and pdkA or pdkB, isA and phiA or phiB
          -- Interlocking S-curve tucking behind the preceding ply and arching over the next
          local xL, xR = xc - 0.30 * P, xc + 0.30 * P
          local s_curve = cbez(xL, y1, xc - 0.36 * P, y1 + 0.42 * (y2 - y1),
                               xc + 0.36 * P, y2 - 0.42 * (y2 - y1), xR, y2)
          local l_curve = cbez(xL + 0.06 * P, y1 + 0.08 * pitch, xc - 0.26 * P, y1 + 0.44 * (y2 - y1),
                               xc + 0.28 * P, y2 - 0.40 * (y2 - y1), xR - 0.04 * P, y2 - 0.06 * pitch)
          add(pfx .. "dk", dk, s_curve)
          add(pfx .. "lt", lt, l_curve)
          if yarns then
            add(pfx .. "hi", phi, cbez(xL + 0.14 * P, y1 + 0.18 * pitch, xc - 0.12 * P, ym - 0.06 * pitch,
                                       xc + 0.14 * P, ym + 0.08 * pitch, xR - 0.10 * P, y2 - 0.16 * pitch))
          end
          if show_fibres then
            add(pfx .. "tw", pdk, seg(xc - 0.16 * P, ym - 0.10 * pitch, xc + 0.16 * P, ym + 0.10 * pitch))
          end
        end
      else
        -- (version 3.5) a heading of countered twining, as on the hems of
        -- the photographed cloths: two rows of short slanted stitches of
        -- opposite twist, meeting in a row of small chevrons, one for every
        -- pair of warp ends, the two yarns alternating on the face
        local yc = cd.pos * BP_PER_CM
        local xA, xB = cd.a * BP_PER_CM, cd.b * BP_PER_CM
        local shy = -0.14 * P * (ly >= 0 and 1 or -1)
        add("cordsh", shcol, seg(xA, yc + shy, xB, yc + shy))
        local tp = max(1.0, 0.66 * P)
        local hh = 0.30 * P
        local n = floor(abs(xB - xA) / tp)
        for i = 0, n - 1 do
          local x0 = xA + (i + 0.15) * tp
          local x1 = x0 + 0.62 * tp
          local isA = (i % 2 == 0)
          local pfx = isA and "cordA_" or "cordB_"
          local dk, lt, pdk, phi = isA and dkA or dkB, isA and ltA or ltB, isA and pdkA or pdkB, isA and phiA or phiB
          local jit = hand * 0.04 * tp * gauss3(i, floor(yc), 431)
          -- the upper and the lower stitch of the chevron, its point to the left
          add(pfx .. "dk", dk, seg(x0 + jit, yc + 0.06 * hh, x1 + jit, yc + hh))
          add(pfx .. "dk", dk, seg(x0 + jit, yc - 0.06 * hh, x1 + jit, yc - hh))
          add(pfx .. "lt", lt, seg(x0 + 0.08 * tp + jit, yc + 0.14 * hh, x1 - 0.04 * tp + jit, yc + 0.90 * hh))
          add(pfx .. "lt", lt, seg(x0 + 0.08 * tp + jit, yc - 0.14 * hh, x1 - 0.04 * tp + jit, yc - 0.90 * hh))
          if yarns then
            local up = (ly >= 0) and 1 or -1
            add(pfx .. "hi", phi, seg(x0 + 0.20 * tp + jit, yc + up * 0.30 * hh, x1 - 0.18 * tp + jit, yc + up * 0.72 * hh))
          end
          if show_fibres then
            add(pfx .. "tw", pdk, seg(x0 + 0.30 * tp + jit, yc + 0.35 * hh, x0 + 0.30 * tp + jit, yc + 0.55 * hh))
          end
        end
      end
    end
  end

  -- seams where the strips of a sewn cloth meet: a soft Multiply groove and
  -- gently arched whip stitches with under-shadows
  if S.panes and S.seam then
    -- (version 3.5) the seam joins the strips between the selvedges, which
    -- run on unbroken; the strips are joined by a row of twined stitches,
    -- one in every column, slanting the same way and nested one against the
    -- next like the turns of a cord, each lit along its crest and dipping
    -- into the cloth at its ends
    local sc = min(floor(nc / 2), floor((S.selvedge or 0) / S.P + 0.5))
    local c0, c1 = sc, nc - sc
    local shx = -0.10 * Px * (lx >= 0 and 1 or -1)
    local shy = -0.12 * Py * (ly >= 0 and 1 or -1)
    local gdark = S.grounds[1] or {0, 0, 0}
    for _, yb in ipairs(S.panes) do
      local rr = floor((yb - S.y0) / S.P + 0.5)
      if rr > 0 and rr < nr and c1 > c0 then
        local y = Y0 + rr * Py
        add("seam", ydark(gdark, 0.55), rect(X0 + c0 * Px, y - 0.06 * Py, (c1 - c0) * Px, 0.12 * Py))
        for c = c0, c1 - 1 do
          local jit = hand * 0.06 * Px * gauss3(c, rr, 401)
          local x = X0 + (c + 0.5) * Px + jit
          local xa, ya = x - 0.42 * Px, y - 0.34 * Py
          local xb, yb2 = x + 0.42 * Px, y + 0.34 * Py
          local cx1, cy1 = x - 0.14 * Px, y - 0.04 * Py
          local cx2, cy2 = x + 0.14 * Px, y + 0.12 * Py
          add("seamsh", ydark(gdark, 0.62), cbez(xa + shx, ya + shy, cx1 + shx, cy1 + shy, cx2 + shx, cy2 + shy, xb + shx, yb2 + shy))
          local hr = 0.17 * Py
          local hole = ydark(gdark, 0.70)
          add("seamhole", hole, rect(xa - hr, ya - hr, 2 * hr, 2 * hr))
          add("seamhole", hole, rect(xb - hr, yb2 - hr, 2 * hr, 2 * hr))
          local tone = 1 + 0.04 * gauss3(c, rr, 409)
          local sc0 = {clamp(S.seam[1] * tone), clamp(S.seam[2] * tone), clamp(S.seam[3] * tone)}
          add("seamst", ydark(sc0, 0.10 * contrast), cbez(xa, ya, cx1, cy1, cx2, cy2, xb, yb2))
          local function pt(t)
            local u = 1 - t
            return u * u * u * xa + 3 * u * u * t * cx1 + 3 * u * t * t * cx2 + t * t * t * xb,
                   u * u * u * ya + 3 * u * u * t * cy1 + 3 * u * t * t * cy2 + t * t * t * yb2
          end
          local hx0, hy0 = pt(0.28)
          local hx1, hy1 = pt(0.72)
          add("seamhi", ylight(sc0, 0.16 * contrast), seg(hx0, hy0, hx1, hy1))
        end
      end
    end
  end

  -- Build reusable PDF /ExtGState objects + smooth 2x sub-stitch Multiply shadow XObjects
  local use_xform = (pdf ~= nil and pdf.immediateobj ~= nil and tex ~= nil and tex.saveboxresource ~= nil)
  local gmap_obj, pmap_obj = nil, nil
  if use_xform then
    if not M._gscache then
      M._gscache = {
        mul   = pdf.immediateobj("<< /Type /ExtGState /BM /Multiply /ca 1 /CA 1 >>"),
        mulp  = pdf.immediateobj("<< /Type /ExtGState /BM /Multiply /ca 0.92 /CA 0.92 >>"),
        tuck1 = pdf.immediateobj("<< /Type /ExtGState /BM /Multiply /ca 0.24 /CA 0.24 >>"),
        tuck2 = pdf.immediateobj("<< /Type /ExtGState /BM /Multiply /ca 0.44 /CA 0.44 >>"),
      }
    end
    if use_mul_relief and gmap then
      local W_m, H_m = nc * 2, nr * 2
      local gbytes, pbytes = {}, {}
      local nfn = M.shaderlib.noise
      local ws = S.warpseed + 31
      local invW, invH = 1 / max(1, W_m - 1), 1 / max(1, H_m - 1)
      for sy = H_m - 1, 0, -1 do
        local rb = sy * W_m
        local ny = sy * invH - 0.5
        local row_g, row_p = {}, {}
        for sx = 0, W_m - 1 do
          local v = 1 - depth * (1 - gmap[rb + sx])
          if threads then
            -- Subtle hand-dyed indigo/cotton vat mottling (±2.8%) + gentle macro studio falloff (±2.2%)
            local mottle = (nfn(sx * 0.085, sy * 0.085, ws) - 0.5) * 0.056
            local nx = sx * invW - 0.5
            local macro = (nx * lx + ny * ly) * 0.044
            v = v * (1 + mottle + macro)
          end
          local gb = floor(max(0.18, min(1.0, v)) * 255 + 0.5)
          row_g[sx + 1] = string.char(gb)
          local pv = pmap and (1 - depth * (1 - pmap[rb + sx])) or 1
          local pb = floor(max(0.76, min(1.0, pv)) * 255 + 0.5)
          row_p[sx + 1] = string.char(pb)
        end
        gbytes[#gbytes + 1] = table.concat(row_g)
        pbytes[#pbytes + 1] = table.concat(row_p)
      end
      local attr_g = string.format(
        "/Type /XObject /Subtype /Image /Width %d /Height %d /ColorSpace /DeviceGray /BitsPerComponent 8 /Interpolate true",
        W_m, H_m)
      gmap_obj = pdf.immediateobj("stream", table.concat(gbytes), attr_g)

      -- Build 4x-along-float pattern Multiply XObject combining:
      --   (1) float-on-float self-shadowing / concave-corner AO (pmap), AND
      --   (2) smooth continuous directional arch-tuck & tie-down pinch shading
      --       (eliminates ~24,000 vector tuck rectangles & transparency groups!)
      -- Skipped in grainmode (rounded pills already have smooth vector rim/end shading and exposed ground gaps).
      if not grainmode and pmap and merged and yarns then
        local ax_h = (axis == "h")
        local Wp = ax_h and (nc * 4) or (nc * 2)
        local Hp = ax_h and (nr * 2) or (nr * 4)
        local arch_g = {}
        for i = 0, Wp * Hp - 1 do arch_g[i] = 1 end
        local sun_low = ax_h and (lx < 0) or (ly < 0)
        -- 4-tap continuous directional pillowed arch profile across each pin span:
        --   sunward tuck = 0.93, sunward crown = 1.00, leeward shoulder = 0.97, leeward plunge = 0.85
        local c_tuck_sun = 1 - 0.08 * clamp(contrast)
        local c_tuck_lee = 1 - 0.17 * clamp(contrast)
        local c_pin_dip  = 1 - 0.13 * clamp(contrast)
        for _, run in ipairs(runs) do
          local ps = pins(run)
          if ax_h then
            local r = run.fixed
            local sh4 = pinzi and (2 * (r % 2)) or 0
            local sy0, sy1 = r * 2, r * 2 + 1
            for pi = 1, #ps - 1 do
              local p0, p1 = ps[pi], ps[pi + 1]
              local span = p1 - p0
              local ia = max(0, floor(p0 * 4 + 0.001) + sh4)
              local ib = min(Wp - 1, floor(p1 * 4 - 0.001) + sh4)
              for ix = ia, ib do
                local along = (ix - sh4 + 0.5) * 0.25
                local u = clamp((along - p0) / span)
                -- Distance in stitches from left & right pins of this span
                local dl = along - p0
                local dr = p1 - along
                local fl = (dl < 0.28) and (c_tuck_sun + (1 - c_tuck_sun) * (dl / 0.28)) or 1
                local fr = (dr < 0.34) and (c_tuck_lee + (1 - c_tuck_lee) * (dr / 0.34)) or 1
                if not sun_low then
                  fl = (dl < 0.34) and (c_tuck_lee + (1 - c_tuck_lee) * (dl / 0.34)) or 1
                  fr = (dr < 0.28) and (c_tuck_sun + (1 - c_tuck_sun) * (dr / 0.28)) or 1
                end
                local v = fl * fr
                -- Gentle tie-pin dimple where internal tie meets span
                if pi > 1 and dl < 0.18 then v = v * (c_pin_dip + (1 - c_pin_dip) * (dl / 0.18)) end
                if pi < #ps - 1 and dr < 0.18 then v = v * (c_pin_dip + (1 - c_pin_dip) * (dr / 0.18)) end
                arch_g[sy0 * Wp + ix] = v
                arch_g[sy1 * Wp + ix] = v
              end
            end
          else
            local c = run.fixed
            local sx0, sx1 = c * 2, c * 2 + 1
            for pi = 1, #ps - 1 do
              local p0, p1 = ps[pi], ps[pi + 1]
              local span = p1 - p0
              local ia = max(0, floor(p0 * 4 + 0.001))
              local ib = min(Hp - 1, floor(p1 * 4 - 0.001))
              for iy = ia, ib do
                local along = (iy + 0.5) * 0.25
                local dl = along - p0
                local dr = p1 - along
                local fl = (dl < 0.28) and (c_tuck_sun + (1 - c_tuck_sun) * (dl / 0.28)) or 1
                local fr = (dr < 0.34) and (c_tuck_lee + (1 - c_tuck_lee) * (dr / 0.34)) or 1
                if not sun_low then
                  fl = (dl < 0.34) and (c_tuck_lee + (1 - c_tuck_lee) * (dl / 0.34)) or 1
                  fr = (dr < 0.28) and (c_tuck_sun + (1 - c_tuck_sun) * (dr / 0.28)) or 1
                end
                local v = fl * fr
                if pi > 1 and dl < 0.18 then v = v * (c_pin_dip + (1 - c_pin_dip) * (dl / 0.18)) end
                if pi < #ps - 1 and dr < 0.18 then v = v * (c_pin_dip + (1 - c_pin_dip) * (dr / 0.18)) end
                arch_g[iy * Wp + sx0] = v
                arch_g[iy * Wp + sx1] = v
              end
            end
          end
        end
        local p4bytes = {}
        local s_char = string.char
        for py = Hp - 1, 0, -1 do
          local sy2 = ax_h and py or (py // 2)
          local rb2 = sy2 * W_m
          local rbp = py * Wp
          local row_p = {}
          for px = 0, Wp - 1 do
            local sx2 = ax_h and (px // 2) or px
            local pv = (1 - depth * (1 - pmap[rb2 + sx2])) * arch_g[rbp + px]
            row_p[px + 1] = s_char(floor(max(0.72, min(1.0, pv)) * 255 + 0.5))
          end
          p4bytes[#p4bytes + 1] = table.concat(row_p)
        end
        local attr_p = string.format(
          "/Type /XObject /Subtype /Image /Width %d /Height %d /ColorSpace /DeviceGray /BitsPerComponent 8 /Interpolate true",
          Wp, Hp)
        pmap_obj = pdf.immediateobj("stream", table.concat(p4bytes), attr_p)
      elseif not grainmode and pmap then
        pmap_obj = pdf.immediateobj("stream", table.concat(pbytes), attr_g)
      end
    end
  end

  local m = S.cm
  local cm_head = string.format("q %.6f %.6f %.6f %.6f %.4f %.4f cm 0 J 0 j",
    m[1], m[2], m[3], m[4], m[5] * 72 / 72.27, m[6] * 72 / 72.27)
  if back then
    cm_head = cm_head .. " -1 0 0 1 " .. f3(2 * X0 + nc * Px) .. " 0 cm"
  end
  local clip_head = pinzi and (" q " .. rect(X0, Y0, nc * Px, nr * Py) .. " W n") or ""
  local clip_tail = pinzi and " Q" or ""

  -- Emit a pure opaque vector chunk (never enters a PDF transparency group!)
  local function emit_literal(tbl)
    local lit = node.new("whatsit", "pdf_literal")
    lit.mode = 0
    lit.data = table.concat(tbl, " ")
    node.write(lit)
  end
  -- Emit a standalone tiny Multiply Image XObject wrapped in its own Form XObject
  -- so ONLY the single raster shadow image uses transparency, leaving all vectors on the fast opaque path!
  local function emit_mul_xobj(im_obj, gs_obj, clipped)
    local lit = node.new("whatsit", "pdf_literal")
    lit.mode = 0
    lit.data = cm_head .. (clipped and clip_head or "")
      .. " /LiGs gs " .. f3(nc * Px) .. " 0 0 " .. f3(nr * Py) .. " "
      .. f3(X0) .. " " .. f3(Y0) .. " cm /LiIm Do" .. (clipped and clip_tail or "") .. " Q"
    local h = node.new("hlist")
    -- a box made in Lua has no direction until it is given one (version
    -- 3.5: without it LuaTeX warns "bad page direction, assuming TLT")
    local function setdir(n) if not pcall(function() n.dir = "TLT" end) then pcall(function() n.dir = 0 end) end end
    setdir(h)
    h.head = lit
    h.width = 65536; h.height = 65536; h.depth = 0
    local res = string.format("/ExtGState << /LiGs %d 0 R >> /XObject << /LiIm %d 0 R >>", gs_obj, im_obj)
    local idx = tex.saveboxresource(h, nil, res, true, 0, 65536 * 5000)
    local ref = tex.useboxresource(idx)
    local wrap = node.new("hlist")
    setdir(wrap)
    wrap.head = ref
    wrap.width = 0; wrap.height = 0; wrap.depth = 0
    node.write(wrap)
  end

  local out = {cm_head}
  local function fills(l)
    for _, k in ipairs(order[l]) do
      out[#out + 1] = k .. " rg " .. table.concat(layers[l][k], " ") .. " f"
    end
  end
  local function strokes(l)
    for _, k in ipairs(order[l]) do
      out[#out + 1] = k .. " RG " .. table.concat(layers[l][k], " ") .. " S"
    end
  end
  local function dashed(l, width, on, off, phase, cap)
    if #order[l] == 0 then return end
    out[#out + 1] = (cap or 1) .. " J " .. f3(width) .. " w [" .. f3(on) .. " " .. f3(off)
      .. "] " .. f3(phase % (on + off)) .. " d"
    strokes(l)
    out[#out + 1] = "[] 0 d 0 J"
  end
  local function dashed_arr(l, width, arr, phase, cap)
    if #order[l] == 0 then return end
    local sum, parts = 0, {}
    for i = 1, #arr do
      sum = sum + arr[i]
      parts[i] = f3(arr[i])
    end
    local ph = phase % sum
    if ph < 0 then ph = ph + sum end
    out[#out + 1] = (cap or 0) .. " J " .. f3(width) .. " w [" .. table.concat(parts, " ")
      .. "] " .. f3(ph) .. " d"
    strokes(l)
    out[#out + 1] = "[] 0 d 0 J"
  end
  if #order["dfr_s0"] + #order["dfr_s1"] + #order["dfr_s3"] > 0 then
    -- Smooth 2-cubic tapered heavy-elastica filaments (root half + finer tip half)
    local fw = max(0.32, min(0.68, 0.16 * P))
    out[#out + 1] = "1 J 1 j " .. f3(1.38 * fw) .. " w"
    strokes("dfr_s0")
    out[#out + 1] = f3(1.06 * fw) .. " w"
    strokes("dfr_t0")
    out[#out + 1] = f3(0.98 * fw) .. " w"
    strokes("dfr_s1")
    strokes("dfr_s2")
    out[#out + 1] = f3(0.76 * fw) .. " w"
    strokes("dfr_t1")
    strokes("dfr_t2")
    out[#out + 1] = f3(0.76 * fw) .. " w"
    strokes("dfr_s3")
    out[#out + 1] = f3(0.66 * fw) .. " w"
    strokes("dfr_s4")
    out[#out + 1] = f3(0.56 * fw) .. " w"
    strokes("dfr_s5")
    -- Finer tapered tip half of front curtain
    out[#out + 1] = f3(0.58 * fw) .. " w"
    strokes("dfr_t3")
    out[#out + 1] = f3(0.50 * fw) .. " w"
    strokes("dfr_t4")
    out[#out + 1] = f3(0.42 * fw) .. " w"
    strokes("dfr_t5")
    out[#out + 1] = "0 J 0 j"
  end
  if #order["strand"] > 0 then
    local twistOn = max(0.45, 1.05 * strandw)
    local twistOff = max(0.40, 0.90 * strandw)
    out[#out + 1] = "1 J"
    -- (version 3.5) thinner cords: a fringe of two-ply cords, not tubes
    if #order["strandsh"] > 0 then
      out[#out + 1] = f3(0.70 * strandw) .. " w"
      strokes("strandsh")
    end
    out[#out + 1] = f3(0.58 * strandw) .. " w"
    strokes("strand")
    if #order["twist"] > 0 then
      if matte then
        out[#out + 1] = f3(0.48 * strandw) .. " w [" .. f3(twistOn) .. " " .. f3(twistOff) .. "] 0 d"
      else
        out[#out + 1] = "[" .. f3(twistOn) .. " " .. f3(twistOff) .. "] 0 d"
      end
      strokes("twist")
      out[#out + 1] = "[] 0 d"
    end
    -- the two plies crossing the cord (version 3.5)
    if #order["plyA"] > 0 or #order["plyB"] > 0 then
      out[#out + 1] = f3(0.30 * strandw) .. " w"
      strokes("plyB")
      strokes("plyA")
      if #order["plyH"] > 0 then
        out[#out + 1] = f3(0.10 * strandw) .. " w"
        strokes("plyH")
      end
    end
    if yarns then
      if #order["strandhi"] > 0 then
        out[#out + 1] = f3(0.28 * strandw) .. " w"
        strokes("strandhi")
      end
      out[#out + 1] = f3(0.22 * strandw) .. " w"
      strokes("fray")
    end
    out[#out + 1] = "0 J"
  end
  if #order["knot"] > 0 then
    fills("knotsh")
    fills("knot")
    fills("knothi")
  end
  if #order["loop"] > 0 then
    out[#out + 1] = "1 J " .. f3(0.32 * T) .. " w"
    strokes("loop")
    if #order["loophi"] > 0 then
      out[#out + 1] = f3(0.11 * T) .. " w"
      strokes("loophi")
    end
    out[#out + 1] = "0 J"
  end
  fills("edgew")
  fills("gfill")
  if #order["gw0"] + #order["gw1"] > 0 then
    -- the fine warp of the grains' ground: beads every other pick
    local tg = P / gends
    local on = 0.9 * T
    if #order["gwb"] > 0 then
      -- the ends of a warp-faced cloth touch: no ground between them
      out[#out + 1] = "0 J " .. f3(1.02 * tg) .. " w"
      strokes("gwb")
    end
    dashed("gw0", 0.74 * tg, on, 2 * T - on, on / 2 - 0.5 * T + 4 * T, 1)
    dashed("gw1", 0.74 * tg, on, 2 * T - on, on / 2 - 1.5 * T + 4 * T, 1)
    local onh = 0.5 * T
    dashed("gwhi0", 0.22 * tg, onh, 2 * T - onh, onh / 2 - 0.5 * T + 4 * T, 1)
    dashed("gwhi1", 0.22 * tg, onh, 2 * T - onh, onh / 2 - 1.5 * T + 4 * T, 1)
  end
  if yarns then
    if #order["grib"] > 0 then
      out[#out + 1] = "0 J " .. f3((matte and 0.78 or 0.74) * T) .. " w"
      strokes("grib")
    end
    if show_fibres then
      if #order["beadcore"] > 0 then
        out[#out + 1] = "0 J " .. f3(0.64 * T) .. " w"
        strokes("beadcore")
      end
      local on_sh, on_bd = 0.40 * T, 0.34 * T
      dashed("beadsh0", 0.90 * T, on_sh, 2 * T - on_sh, on_sh / 2 - 0.5 * T + 4 * T, 1)
      dashed("beadsh1", 0.90 * T, on_sh, 2 * T - on_sh, on_sh / 2 - 1.5 * T + 4 * T, 1)
      dashed("bead0",   0.78 * T, on_bd, 2 * T - on_bd, on_bd / 2 - 0.5 * T + 4 * T, 1)
      dashed("bead1",   0.78 * T, on_bd, 2 * T - on_bd, on_bd / 2 - 1.5 * T + 4 * T, 1)
      dashed("hbeadsh0", 0.84 * T, on_sh, 2 * T - on_sh, on_sh / 2 - 0.5 * T + 4 * T, 1)
      dashed("hbeadsh1", 0.84 * T, on_sh, 2 * T - on_sh, on_sh / 2 - 1.5 * T + 4 * T, 1)
      dashed("hbead0",   0.72 * T, on_bd, 2 * T - on_bd, on_bd / 2 - 0.5 * T + 4 * T, 1)
      dashed("hbead1",   0.72 * T, on_bd, 2 * T - on_bd, on_bd / 2 - 1.5 * T + 4 * T, 1)
      -- Phase-randomized 3-ply twisted cord grooves & soft ply crests across 4 phase buckets
      local g_on, g_off = 0.11 * T, 0.19 * T
      local g_rem = 2 * T - (3 * g_on + 2 * g_off)
      local g_mid = 0.5 * (3 * g_on + 2 * g_off)
      local g_arr = {g_on, g_off, g_on, g_off, g_on, g_rem}
      local f_on, f_off = 0.09 * T, 0.21 * T
      local f_rem = 2 * T - (3 * f_on + 2 * f_off)
      local f_mid = 0.5 * (3 * f_on + 2 * f_off)
      local f_arr = {f_on, f_off, f_on, f_off, f_on, f_rem}
      local has_vtw, has_htw = false, false
      for ph = 0, 3 do
        if #order["beadtw0_" .. ph] + #order["beadtw1_" .. ph] > 0 then has_vtw = true end
        if #order["hbeadtw0_" .. ph] + #order["hbeadtw1_" .. ph] > 0 then has_htw = true end
      end
      if has_vtw then
        out[#out + 1] = "q 1 " .. f3(k_ground) .. " 0 1 0 0 cm"
        for ph = 0, 3 do
          local dph = (ph - 1.5) * 0.065 * T
          dashed_arr("beadtw0_" .. ph, 0.72 * T, g_arr, g_mid - 0.5 * T + dph + 4 * T, 0)
          dashed_arr("beadtw1_" .. ph, 0.72 * T, g_arr, g_mid - 1.5 * T + dph + 4 * T, 0)
          dashed_arr("beadfl0_" .. ph, 0.50 * T, f_arr, f_mid - 0.64 * T + dph + 4 * T, 0)
          dashed_arr("beadfl1_" .. ph, 0.50 * T, f_arr, f_mid - 1.64 * T + dph + 4 * T, 0)
        end
        out[#out + 1] = "Q"
      end
      if has_htw then
        out[#out + 1] = "q 1 0 " .. f3(HSLANT * k_ground) .. " 1 0 0 cm"
        for ph = 0, 3 do
          local dph = (ph - 1.5) * 0.065 * T
          dashed_arr("hbeadtw0_" .. ph, 0.68 * T, g_arr, g_mid - 0.5 * T + dph + 4 * T, 0)
          dashed_arr("hbeadtw1_" .. ph, 0.68 * T, g_arr, g_mid - 1.5 * T + dph + 4 * T, 0)
          dashed_arr("hbeadfl0_" .. ph, 0.48 * T, f_arr, f_mid - 0.64 * T + dph + 4 * T, 0)
          dashed_arr("hbeadfl1_" .. ph, 0.48 * T, f_arr, f_mid - 1.64 * T + dph + 4 * T, 0)
        end
        out[#out + 1] = "Q"
      end
    elseif matte then
      local wb, on = 0.94 * T, 0.96 * T
      dashed("bead0", wb, on, 2 * T - on, on / 2 - 0.5 * T + 4 * T, 0)
      dashed("bead1", wb, on, 2 * T - on, on / 2 - 1.5 * T + 4 * T, 0)
      dashed("hbead0", 0.80 * T, on, 2 * T - on, on / 2 - 0.5 * T + 4 * T, 0)
      dashed("hbead1", 0.80 * T, on, 2 * T - on, on / 2 - 1.5 * T + 4 * T, 0)
      local onh = 0.55 * T
      dashed("beadhi0", 0.24 * T, onh, 2 * T - onh, onh / 2 - 0.5 * T + 4 * T, 0)
      dashed("beadhi1", 0.24 * T, onh, 2 * T - onh, onh / 2 - 1.5 * T + 4 * T, 0)
      dashed("hbeadhi0", 0.22 * T, onh, 2 * T - onh, onh / 2 - 0.5 * T + 4 * T, 0)
      dashed("hbeadhi1", 0.22 * T, onh, 2 * T - onh, onh / 2 - 1.5 * T + 4 * T, 0)
    else
      local wb, on = 0.9 * T, 0.85 * T
      dashed("bead0", wb, on, 2 * T - on, on / 2 - 0.5 * T + 4 * T)
      dashed("bead1", wb, on, 2 * T - on, on / 2 - 1.5 * T + 4 * T)
      dashed("hbead0", 0.78 * T, on, 2 * T - on, on / 2 - 0.5 * T + 4 * T)
      dashed("hbead1", 0.78 * T, on, 2 * T - on, on / 2 - 1.5 * T + 4 * T)
      local onh, hy = 0.5 * T, 0.22 * T * ly
      dashed("beadhi0", 0.24 * T, onh, 2 * T - onh, onh / 2 - 0.5 * T - hy + 4 * T)
      dashed("beadhi1", 0.24 * T, onh, 2 * T - onh, onh / 2 - 1.5 * T - hy + 4 * T)
      local hx = 0.22 * T * lx
      dashed("hbeadhi0", 0.22 * T, onh, 2 * T - onh, onh / 2 - 0.5 * T - hx + 4 * T)
      dashed("hbeadhi1", 0.22 * T, onh, 2 * T - onh, onh / 2 - 1.5 * T - hx + 4 * T)
    end
  end
  if threads then
    fills("groove")
    fills("hgroove")
  end
  if #order["warp0"] + #order["warp1"] > 0 then
    out[#out + 1] = f3(1.9 * Tx) .. " w [" .. f3(Ty) .. " " .. f3(Ty) .. "] 0 d"
    strokes("warp0")
    out[#out + 1] = "[" .. f3(Ty) .. " " .. f3(Ty) .. "] " .. f3(Ty) .. " d"
    strokes("warp1")
    out[#out + 1] = "[] 0 d"
  end
  if threads then
    if #order["tabby0"] + #order["tabby1"] > 0 then
      out[#out + 1] = f3(0.45 * Tx) .. " w [" .. f3(Ty) .. " " .. f3(Ty) .. "] 0 d"
      strokes("tabby0")
      out[#out + 1] = "[" .. f3(Ty) .. " " .. f3(Ty) .. "] " .. f3(Ty) .. " d"
      strokes("tabby1")
      out[#out + 1] = "[] 0 d"
    end
    if #order["htabby0"] + #order["htabby1"] > 0 then
      out[#out + 1] = f3(0.45 * Ty) .. " w [" .. f3(Tx) .. " " .. f3(Tx) .. "] 0 d"
      strokes("htabby0")
      out[#out + 1] = "[" .. f3(Tx) .. " " .. f3(Tx) .. "] " .. f3(Tx) .. " d"
      strokes("htabby1")
      out[#out + 1] = "[] 0 d"
    end
  end

  -- Flush opaque ground stream, composite standalone Multiply ground shadow XObject,
  -- then start fresh opaque stream for pattern floats (keeps ALL vectors out of transparency groups!)
  if gmap_obj then
    out[#out + 1] = "Q"
    emit_literal(out)
    emit_mul_xobj(gmap_obj, M._gscache.mul, false)
    out = {cm_head}
  end

  fills("seam")
  if #order["turn"] > 0 then
    out[#out + 1] = "1 J " .. f3(0.5 * P) .. " w"
    strokes("turn")
    if yarns then
      out[#out + 1] = f3(0.16 * P) .. " w"
      strokes("turnhi")
    end
    out[#out + 1] = "0 J"
  end
  if pinzi then
    out[#out + 1] = "q " .. rect(X0, Y0, nc * Px, nr * Py) .. " W n"
  end
  fills("ybase")
  if grainmode then
    -- the grains, in page proportion: the aspect is taken out of x
    local ia = 1 / a
    local Hc = gcov_ac * P * ((axis == "h") and 1 or a)
    local function bfill(l, r)
      if #order[l] == 0 then return end
      out[#out + 1] = f3(2 * r) .. " w"
      for _, k in ipairs(order[l]) do
        out[#out + 1] = k .. " rg " .. k .. " RG " .. table.concat(layers[l][k], " ") .. " B"
      end
    end
    out[#out + 1] = "q " .. f3(ia) .. " 0 0 1 0 0 cm 1 j 0 J"
    -- the glow of bright yarn on dark ground, then the contact shading of
    -- all grains, so that none falls on a grain
    for m = 1, 3 do
      local suf = (m == 1) and "" or ("_" .. m)
      local hm = (m == 1) and Hc or (Hc / m * 0.92)
      bfill("gbl" .. suf, grainround * hm)
    end
    for m = 1, 3 do
      local suf = (m == 1) and "" or ("_" .. m)
      local hm = (m == 1) and Hc or (Hc / m * 0.92)
      bfill("gsh" .. suf, grainround * hm)
    end
    for m = 1, 3 do
      local suf = (m == 1) and "" or ("_" .. m)
      local hm = (m == 1) and Hc or (Hc / m * 0.92)
      bfill("gbd" .. suf, grainround * hm)
      bfill("gm1" .. suf, grainround * 0.85 * hm)
      bfill("gmd" .. suf, grainround * 0.70 * hm)
      bfill("glt" .. suf, 0.15 * hm)
      -- the plies (version 3.6): segments, crevices and crests
      fills("gpf" .. suf)
      if #order["gcw" .. suf] > 0 then
        out[#out + 1] = "1 J 1 j " .. f3(0.20 * hm) .. " w"
        strokes("gcw" .. suf)
      end
      if #order["gcs" .. suf] > 0 then
        out[#out + 1] = "1 J " .. f3(0.13 * hm) .. " w"
        strokes("gcs" .. suf)
      end
      if #order["gcr" .. suf] > 0 then
        out[#out + 1] = "1 J 1 j " .. f3(0.08 * hm) .. " w"
        strokes("gcr" .. suf)
      end
      if #order["gtw" .. suf] > 0 then
        out[#out + 1] = "1 J " .. f3(0.045 * hm) .. " w"
        strokes("gtw" .. suf)
      end
      if #order["gfib" .. suf] > 0 then
        out[#out + 1] = "1 J " .. f3(0.028 * hm) .. " w"
        strokes("gfib" .. suf)
      end
      fills("gtip" .. suf)
      if #order["gfly" .. suf] > 0 then
        out[#out + 1] = "1 J " .. f3(0.022 * hm) .. " w"
        strokes("gfly" .. suf)
      end
    end
    out[#out + 1] = "Q 0 j 0 J"
  end
  if yarns and matte then
    local hh0 = P
    local k = twistZ and 0.52 or -0.52
    local cap_str = "0 J "      -- float ends are tucked under the warp, never rounded
    -- Pass 1: emit ALL underside shadows across m=1..3 first (fixes cross-row m=1..3 bleed!)
    for m = 1, 3 do
      local suf = (m == 1) and "" or ("_" .. m)
      if #order["yshadow" .. suf] > 0 then
        local sh = hh0 / m
        out[#out + 1] = cap_str .. f3((m == 1 and 0.96 or 0.90) * sh) .. " w"
        strokes("yshadow" .. suf)
      end
    end
    -- Pass 2: yarn body, lit side, crown, ply twist, and O(1) sheared micro-striations
    for m = 1, 3 do
      local suf = (m == 1) and "" or ("_" .. m)
      if #order["ybody" .. suf] > 0 then
        local sh = hh0 / m
        local plain = (m == 1) and not show_fibres
        local body_frac = (m == 1) and 1.0 or ((m == 2) and 0.82 or 0.78)
        local lit_frac  = plain and 0.72 or ((m == 1) and 0.70 or ((m == 2) and 0.62 or 0.58))
        local crn_frac  = plain and 0.34 or ((m == 1) and 0.32 or 0.28)
        out[#out + 1] = cap_str .. f3(body_frac * sh) .. " w"
        strokes("ybody" .. suf)
        out[#out + 1] = f3(lit_frac * sh) .. " w"
        strokes("ylit" .. suf)
        out[#out + 1] = f3(crn_frac * sh) .. " w"
        strokes("ycrown" .. suf)
        if #order["ytwisth" .. suf] > 0 or show_fibres then
          local any_h = #order["ytwisth" .. suf] > 0
          for ph = 0, 3 do
            if #order["fsh_dk" .. ph .. suf] > 0 then any_h = true break end
          end
          if any_h then
            out[#out + 1] = "q 1 0 " .. f3(HSLANT * k) .. " 1 0 0 cm"
            if show_fibres then
              dashed("ytwisth" .. suf,   0.70 * sh, 0.12 * sh, 0.32 * sh, 0, 0)
              dashed("ytwisthhi" .. suf, 0.44 * sh, 0.12 * sh, 0.32 * sh, 0.22 * sh, 0)
              -- Fine spun-cotton multi-filament striations (O(1) strokes/float, 4 phases!)
              local fp = 0.44 * sh / max(0.65, min(1.5, f_dens))
              local fd_arr = {0.042 * sh, 0.088 * sh, 0.036 * sh, max(0.06 * sh, fp - 0.166 * sh)}
              local fl_arr = {0.046 * sh, 0.094 * sh, 0.040 * sh, max(0.06 * sh, fp - 0.180 * sh)}
              local fh_arr = {0.036 * sh, 0.100 * sh, 0.034 * sh, max(0.06 * sh, fp - 0.170 * sh)}
              for ph = 0, 3 do
                local dph = ph * 0.25 * fp
                dashed_arr("fsh_dk" .. ph .. suf, 0.66 * sh, fd_arr, dph, 0)
                dashed_arr("fsh_lt" .. ph .. suf, 0.56 * sh, fl_arr, dph + 0.14 * fp, 0)
                dashed_arr("fsh_hi" .. ph .. suf, 0.38 * sh, fh_arr, dph + 0.31 * fp, 0)
              end
            else
              dashed("ytwisth" .. suf, (plain and 0.62 or 0.58) * sh, 0.09 * sh, 0.42 * sh, 0, 0)
            end
            out[#out + 1] = "Q"
          end
        end
        if #order["ytwistv" .. suf] > 0 or show_fibres then
          local any_v = #order["ytwistv" .. suf] > 0
          for ph = 0, 3 do
            if #order["fsv_dk" .. ph .. suf] > 0 then any_v = true break end
          end
          if any_v then
            out[#out + 1] = "q 1 " .. f3(k) .. " 0 1 0 0 cm"
            if show_fibres then
              dashed("ytwistv" .. suf,   0.70 * sh, 0.12 * sh, 0.32 * sh, 0, 0)
              dashed("ytwistvhi" .. suf, 0.44 * sh, 0.12 * sh, 0.32 * sh, 0.22 * sh, 0)
              local fp = 0.44 * sh / max(0.65, min(1.5, f_dens))
              local fd_arr = {0.042 * sh, 0.088 * sh, 0.036 * sh, max(0.06 * sh, fp - 0.166 * sh)}
              local fl_arr = {0.046 * sh, 0.094 * sh, 0.040 * sh, max(0.06 * sh, fp - 0.180 * sh)}
              local fh_arr = {0.036 * sh, 0.100 * sh, 0.034 * sh, max(0.06 * sh, fp - 0.170 * sh)}
              for ph = 0, 3 do
                local dph = ph * 0.25 * fp
                dashed_arr("fsv_dk" .. ph .. suf, 0.66 * sh, fd_arr, dph, 0)
                dashed_arr("fsv_lt" .. ph .. suf, 0.56 * sh, fl_arr, dph + 0.14 * fp, 0)
                dashed_arr("fsv_hi" .. ph .. suf, 0.38 * sh, fh_arr, dph + 0.31 * fp, 0)
              end
            else
              dashed("ytwistv" .. suf, (plain and 0.62 or 0.58) * sh, 0.09 * sh, 0.42 * sh, 0, 0)
            end
            out[#out + 1] = "Q"
          end
        end
        if #order["flyaway" .. suf] > 0 then
          local fw = max(0.045, 0.042 * sh)
          out[#out + 1] = "1 J " .. f3(fw) .. " w"
          strokes("flyaway" .. suf)
          out[#out + 1] = "0 J"
        end
      end
    end
    -- Flush opaque pattern floats, composite standalone 4x Multiply arch-tuck + AO XObject,
    -- then resume opaque stream for binding ends, cords, specks, and seams!
    if pmap_obj then
      if pinzi then out[#out + 1] = "Q" end
      out[#out + 1] = "Q"
      emit_literal(out)
      emit_mul_xobj(pmap_obj, M._gscache.mulp, pinzi)
      out = {cm_head .. (pinzi and clip_head or "")}
    end
    if #order["bind"] > 0 then
      if show_fibres then
        out[#out + 1] = "1 J " .. f3(0.92 * T) .. " w"
        strokes("bindsh")
        out[#out + 1] = f3(0.80 * T) .. " w"
        strokes("bind")
        out[#out + 1] = f3(0.20 * T) .. " w"
        strokes("bindtw")
        out[#out + 1] = f3(0.18 * T) .. " w"
        strokes("bindfl")
        out[#out + 1] = "0 J"
      else
        out[#out + 1] = "0 J " .. f3(0.86 * T) .. " w"
        strokes("bind")
      end
    end
  elseif yarns then
    local hh0 = P
    local k = twistZ and 0.55 or -0.55
    for m = 1, 3 do
      local suf = (m == 1) and "" or ("_" .. m)
      if #order["ybody" .. suf] > 0 then
        local sh = hh0 / m
        out[#out + 1] = "1 J " .. f3(sh) .. " w"
        strokes("yshadow2" .. suf)
        strokes("yshadow" .. suf)
        strokes("ybody" .. suf)
        out[#out + 1] = f3(0.62 * sh) .. " w"
        strokes("ylit" .. suf)
        out[#out + 1] = "0 J"
      end
    end
    fills("yspec")
    for m = 1, 3 do
      local suf = (m == 1) and "" or ("_" .. m)
      if #order["ybody" .. suf] > 0 then
        local sh = hh0 / m
        if #order["ytwisth" .. suf] > 0 or show_fibres then
          local any_h = #order["ytwisth" .. suf] > 0
          for ph = 0, 3 do
            if #order["fsh_dk" .. ph .. suf] > 0 then any_h = true break end
          end
          if any_h then
            out[#out + 1] = "q 1 0 " .. f3(HSLANT * k) .. " 1 0 0 cm"
            if show_fibres then
              dashed("ytwisth" .. suf,   0.70 * sh, 0.12 * sh, 0.32 * sh, 0, 0)
              dashed("ytwisthhi" .. suf, 0.44 * sh, 0.12 * sh, 0.32 * sh, 0.22 * sh, 0)
              local fp = 0.44 * sh / max(0.65, min(1.5, f_dens))
              local fd_arr = {0.042 * sh, 0.088 * sh, 0.036 * sh, max(0.06 * sh, fp - 0.166 * sh)}
              local fh_arr = {0.036 * sh, 0.100 * sh, 0.034 * sh, max(0.06 * sh, fp - 0.170 * sh)}
              for ph = 0, 3 do
                local dph = ph * 0.25 * fp
                dashed_arr("fsh_dk" .. ph .. suf, 0.64 * sh, fd_arr, dph, 0)
                dashed_arr("fsh_hi" .. ph .. suf, 0.36 * sh, fh_arr, dph + 0.31 * fp, 0)
              end
            else
              dashed("ytwisth" .. suf, 0.62 * sh, 0.07 * sh, 0.48 * sh, 0, 0)
            end
            out[#out + 1] = "Q"
          end
        end
        if #order["ytwistv" .. suf] > 0 or show_fibres then
          local any_v = #order["ytwistv" .. suf] > 0
          for ph = 0, 3 do
            if #order["fsv_dk" .. ph .. suf] > 0 then any_v = true break end
          end
          if any_v then
            out[#out + 1] = "q 1 " .. f3(k) .. " 0 1 0 0 cm"
            if show_fibres then
              dashed("ytwistv" .. suf,   0.70 * sh, 0.12 * sh, 0.32 * sh, 0, 0)
              dashed("ytwistvhi" .. suf, 0.44 * sh, 0.12 * sh, 0.32 * sh, 0.22 * sh, 0)
              local fp = 0.44 * sh / max(0.65, min(1.5, f_dens))
              local fd_arr = {0.042 * sh, 0.088 * sh, 0.036 * sh, max(0.06 * sh, fp - 0.166 * sh)}
              local fh_arr = {0.036 * sh, 0.100 * sh, 0.034 * sh, max(0.06 * sh, fp - 0.170 * sh)}
              for ph = 0, 3 do
                local dph = ph * 0.25 * fp
                dashed_arr("fsv_dk" .. ph .. suf, 0.64 * sh, fd_arr, dph, 0)
                dashed_arr("fsv_hi" .. ph .. suf, 0.36 * sh, fh_arr, dph + 0.31 * fp, 0)
              end
            else
              dashed("ytwistv" .. suf, 0.62 * sh, 0.07 * sh, 0.48 * sh, 0, 0)
            end
            out[#out + 1] = "Q"
          end
        end
        if #order["flyaway" .. suf] > 0 then
          local fw = max(0.045, 0.042 * sh)
          out[#out + 1] = "1 J " .. f3(fw) .. " w"
          strokes("flyaway" .. suf)
          out[#out + 1] = "0 J"
        end
      end
    end
    if pmap_obj then
      if pinzi then out[#out + 1] = "Q" end
      out[#out + 1] = "Q"
      emit_literal(out)
      emit_mul_xobj(pmap_obj, M._gscache.mulp, pinzi)
      out = {cm_head .. (pinzi and clip_head or "")}
    end
    if #order["bind"] > 0 then
      out[#out + 1] = "1 J " .. f3(0.9 * T) .. " w"
      strokes("bind")
      out[#out + 1] = f3(0.26 * T) .. " w"
      strokes("bindhi")
      if #order["bindtw"] > 0 then
        out[#out + 1] = f3(0.18 * T) .. " w"
        strokes("bindtw")
      end
      out[#out + 1] = "0 J"
    end
  end
  if #order["cordA_dk"] + #order["cordB_dk"] > 0 then
    -- (version 3.5) the stitches of the twined heading are as thick as a
    -- yarn of the cloth
    local cw = max(0.5, 0.34 * P)
    if #order["cordsh"] > 0 then
      out[#out + 1] = "1 J " .. f3(1.26 * cw) .. " w"
      strokes("cordsh")
    end
    out[#out + 1] = "1 J"
    -- Alternating braid order: ply A under/over ply B cleanly
    for _, pfx in ipairs({"cordA_", "cordB_"}) do
      if #order[pfx .. "dk"] > 0 then
        out[#out + 1] = f3(cw) .. " w"
        strokes(pfx .. "dk")
        out[#out + 1] = f3(0.68 * cw) .. " w"
        strokes(pfx .. "lt")
        if #order[pfx .. "tw"] > 0 then
          out[#out + 1] = f3(0.15 * cw) .. " w"
          strokes(pfx .. "tw")
        end
        if #order[pfx .. "hi"] > 0 then
          out[#out + 1] = f3(0.22 * cw) .. " w"
          strokes(pfx .. "hi")
        end
      end
    end
    out[#out + 1] = "0 J"
  end
  fills("sfill")
  if threads and not yarns then
    fills("shade")
    fills("lit")
    fills("bind")
  end
  -- Domed warp tie-down specks (crisp opaque shadow + rounded bead + crown highlight)
  if #order["tiespk"] > 0 then
    local sw = max(0.12, speck * ((axis == "h") and Px or Py))
    if #order["tiespksh"] > 0 then
      out[#out + 1] = "1 J " .. f3(0.72 * sw) .. " w"
      strokes("tiespksh")
    end
    out[#out + 1] = "1 J " .. f3(sw) .. " w"
    strokes("tiespk")
    if yarns and #order["tiespkhi"] > 0 then
      out[#out + 1] = f3(0.34 * sw) .. " w"
      strokes("tiespkhi")
    end
    out[#out + 1] = "0 J"
  end
  if #order["seamst"] > 0 then
    -- (version 3.5) as thick as a yarn of the cloth, not a hairline
    local sw = max(0.22 * Px, 0.50 * Py)
    if #order["seamsh"] > 0 then
      out[#out + 1] = "1 J " .. f3(1.15 * sw) .. " w"
      strokes("seamsh")
    end
    fills("seamhole")
    out[#out + 1] = "1 J " .. f3(sw) .. " w"
    strokes("seamst")
    if #order["seamhi"] > 0 then
      out[#out + 1] = f3(0.36 * sw) .. " w"
      strokes("seamhi")
    end
    out[#out + 1] = "0 J"
  end
  if threads then
    out[#out + 1] = "1 J " .. f3(0.3 * min(Px, Py) / max(2, b)) .. " w"
    strokes("fibre")
  end
  if pinzi then out[#out + 1] = "Q" end
  out[#out + 1] = "Q"
  emit_literal(out)
end

-- texts that the loom typesets, in English and in Chinese (language=chinese)
local TEXT = {
  en = {nocloth = "(no woven cloth yet)",
        rows = {"Warp ends", "Ground picks", "Pattern picks", "Distinct pattern sheds (rods)",
                "Most yarn colours in a pick", "Most bobbin passes in a pick", "Floats",
                "Binding points", "Longest float (stitches)",
                "Longest gap carried behind (stitches)", "Back floats",
                "Longest back float (stitches)", "Yarn turns at motif edges", "Cut yarn ends"}},
  zh = {nocloth = "（尚无织成的织物）",
        rows = {"经纱根数", "地纬纬数", "花纬行数", "不同花型梭口数（挑花杆）",
                "单纬最多纱线颜色", "单纬最多梭子往返", "浮线数",
                "固结点数", "最长浮线（针）", "背面跨越的最大间距（针）", "背面浮线数",
                "最长背面浮线（针）", "纹样边缘的纱线回转", "剪断的纱头"}},
}
M.lang = "en"
local function text(lang) return TEXT[lang or M.lang] or TEXT.en end

-- \liweavability: the weavability screening of the last woven cloth as a
-- table, an estimate of what the cloth asks of a hand weaver
function M.screeningtable(lang)
  local A = M.screening
  local T = text(lang)
  if not A then
    tex.sprint(T.nocloth)
    return
  end
  local rows = {
    {"Warp ends", A.ends},
    {"Ground picks", A.picks},
    {"Pattern picks", A.patternrows},
    {"Distinct pattern sheds (rods)", A.sheds},
    {"Most yarn colours in a pick", A.colours},
    {"Most bobbin passes in a pick", A.passes},
    {"Floats", A.floats},
    {"Binding points", A.ties},
    {"Longest float (stitches)", A.longest},
    {"Longest gap carried behind (stitches)", A.carried or 0},
    {"Back floats", A.backfloats or 0},
    {"Longest back float (stitches)", A.backlongest or 0},
    {"Yarn turns at motif edges", A.turns or 0},
    {"Cut yarn ends", A.cutends or 0},
  }
  local out = {"\\begin{tabular}{@{}lr@{}}"}
  for k, row in ipairs(rows) do
    out[#out + 1] = (T.rows[k] or row[1]) .. " & " .. tostring(math.floor(row[2] + 0.5)) .. "\\\\"
  end
  out[#out + 1] = "\\end{tabular}"
  tex.sprint(table.concat(out, " "))
end
-- \lidraft: the weaver's draft of the last woven cloth, for the rows
-- r0..r1 and the first <ncols> columns: the pattern stitches on squared
-- paper in their yarn colours (or black), the binding points of the
-- floats (white dots) and the tie-downs of the back floats (black dots),
-- and beside each pick the number of the pattern rod that stores its
-- shed. The rods are numbered in the order in which their sheds first
-- appear, from the lowest pick; a shed is the pattern of floats, binding
-- points and tie-downs of a pick across the whole width of the cloth, as
-- in the weavability screening.
-- a turn of a chart in whole quarter turns: 0, 90 (to the left), 180, 270
local function quarterturn(x)
  local d = tonumber(x) or 0
  d = (math.floor(d / 90 + 0.5) * 90) % 360
  if d < 0 then d = d + 360 end
  return d
end
M.quarterturn = quarterturn

function M.draft(r0, r1, ncols, cell, colour, c0, lang, guides, widthdim, show_nums, rot)
  local Lc = M.last
  rot = quarterturn(rot)
  -- where the numbers sit when the draft is turned: below the columns,
  -- left of the picks and right of the rods at 0 degrees; the text stays
  -- upright
  local anc = ({[0] = {"north", "east", "west"}, [90] = {"west", "north", "south"},
                [180] = {"south", "west", "east"}, [270] = {"east", "south", "north"}})[rot]
  if not Lc or not Lc.shedkey then tex.sprint(text(lang).nocloth) return end
  local grid, colours, isground, nc, nr = Lc.grid, Lc.colours, Lc.isground, Lc.nc, Lc.nr
  local faceties, backties = Lc.faceties or {}, Lc.backties or {}
  local pinzi = (Lc.lattice == "pinzi")
  guides = floor(guides or 10)
  if show_nums == nil then show_nums = true end
  r0 = max(0, floor(r0 or 0)); r1 = min(nr - 1, floor((r1 and r1 >= 0) and r1 or nr - 1))
  c0 = max(0, floor(c0 or 0))
  ncols = min(nc - c0, floor((ncols and ncols > 0) and ncols or (nc - c0)))
  local nrows = r1 - r0 + 1
  if widthdim and widthdim ~= "" then
    local w_pt = tex.sp(widthdim) / 65536
    if w_pt > 0 and ncols > 0 then
      cell = string.format("%.4fpt", w_pt / ncols)
    end
  end
  local rod, nrods, rodof = {}, 0, {}
  for r = 0, nr - 1 do
    local key = Lc.shedkey[r]
    if key then
      if not rod[key] then nrods = nrods + 1; rod[key] = nrods end
      rodof[r] = rod[key]
    end
  end
  local out
  if pinzi then
    -- brick paper: each brick as long as the brick aspect of the cloth
    local ys = 1 / max(1, min(3, Lc.aspect or 2))
    out = {"\\begin{tikzpicture}[x=" .. cell .. ", y=" .. cell .. ", rotate=" .. rot .. ", yscale="
      .. string.format("%.4f", ys) .. "]"}
  else
    out = {"\\begin{tikzpicture}[x=" .. cell .. ", y=" .. cell .. ", rotate=" .. rot .. "]"}
  end
  local dots = {}
  if pinzi then
    out[#out + 1] = string.format("\\begin{scope}\\clip (0,0) rectangle (%d,%d);", ncols, nrows)
  end
  for r = r0, r1 do
    local y = r - r0
    local off = pinzi and (0.5 * (r % 2)) or 0
    local c = 0
    while c < ncols do
      local ci = grid[(c0 + c) * nr + r]
      if ci and not isground[ci] then
        local a = c
        while c + 1 < ncols and grid[(c0 + c + 1) * nr + r] == ci do c = c + 1 end
        local fill = "black"
        if colour then
          local k = colours[ci]
          fill = string.format("{rgb,1:red,%.3f;green,%.3f;blue,%.3f}", k[1], k[2], k[3])
        end
        out[#out + 1] = string.format("\\fill[fill=%s] (%.1f,%d) rectangle (%.1f,%d);",
                                      fill, a + off, y, c + 1 + off, y + 1)
      end
      c = c + 1
    end
    for c = 0, ncols - 1 do
      local i = (c0 + c) * nr + r
      if faceties[i] then
        if pinzi then
          dots[#dots + 1] = string.format("\\fill[white] (%.1f,%d.5) ellipse [x radius=0.18, y radius=0.27];", c + 0.5 + off, y)
        else
          dots[#dots + 1] = string.format("\\fill[white] (%d.5,%d.5) circle (0.22);", c, y)
        end
      elseif backties[i] then
        if pinzi then
          dots[#dots + 1] = string.format("\\fill[black] (%.1f,%d.5) ellipse [x radius=0.15, y radius=0.22];", c + 0.5 + off, y)
        else
          dots[#dots + 1] = string.format("\\fill[black] (%d.5,%d.5) circle (0.18);", c, y)
        end
      end
    end
  end
  if pinzi then
    local gl = {"\\draw[very thin, black!35]"}
    for y = 0, nrows do
      gl[#gl + 1] = string.format("(0,%d) -- (%d,%d)", y, ncols, y)
    end
    for r = r0, r1 do
      local y = r - r0
      local startc = (r % 2 == 1) and 0.5 or 1
      for x = startc, ncols - 0.1, 1 do
        gl[#gl + 1] = string.format("(%.1f,%d) -- (%.1f,%d)", x, y, x, y + 1)
      end
    end
    out[#out + 1] = table.concat(gl, " ") .. ";"
  else
    out[#out + 1] = string.format("\\draw[very thin, black!22, step=1] (0,0) grid (%d,%d);",
                                  ncols, nrows)
  end
  if guides > 0 then
    if guides >= 10 and guides % 2 == 0 then
      local halfg = floor(guides / 2)
      local sg = {"\\draw[black!42, line width=0.30pt]"}
      for x = halfg, ncols - 1, guides do
        sg[#sg + 1] = string.format("(%d,0) -- (%d,%d)", x, x, nrows)
      end
      for y = halfg, nrows - 1, guides do
        sg[#sg + 1] = string.format("(0,%d) -- (%d,%d)", y, ncols, y)
      end
      if #sg > 1 then out[#out + 1] = table.concat(sg, " ") .. ";" end
    end
    local mg = {"\\draw[blue!55!black, line width=0.55pt]"}
    for x = guides, ncols - 1, guides do
      mg[#mg + 1] = string.format("(%d,0) -- (%d,%d)", x, x, nrows)
    end
    for y = guides, nrows - 1, guides do
      mg[#mg + 1] = string.format("(0,%d) -- (%d,%d)", y, ncols, y)
    end
    if #mg > 1 then out[#out + 1] = table.concat(mg, " ") .. ";" end
  end
  out[#out + 1] = table.concat(dots, " ")
  if pinzi then
    out[#out + 1] = "\\end{scope}"
  end
  if show_nums and guides > 0 then
    local step_n = guides
    for x = 0, ncols, step_n do
      local lbl = (x == 0) and (c0 + 1) or (c0 + x)
      out[#out + 1] = string.format("\\node[anchor=%s, inner sep=1.5pt, font=\\tiny, black!70] at (%d,0) {%d};",
                                    anc[1], x, lbl)
    end
    for y = 0, nrows, step_n do
      local lbl = (y == 0) and (r0 + 1) or (r0 + y)
      out[#out + 1] = string.format("\\node[anchor=%s, inner sep=1.5pt, font=\\tiny, black!70] at (0,%d) {%d};",
                                    anc[2], y, lbl)
    end
  end
  -- (turned a quarter turn, the picks are side by side: every fifth rod)
  local rod_step = ((nrows > 80) or rot == 90 or rot == 270) and 5 or 1
  for r = r0, r1 do
    if rodof[r] and ((r - r0) % rod_step == 0 or r == r1) then
      out[#out + 1] = string.format("\\node[anchor=%s, inner sep=1pt, font=\\tiny] at (%d.3,%d.5) {%d};",
                                    anc[3], ncols, r - r0, rodof[r])
    end
  end
  out[#out + 1] = string.format("\\draw[thin] (0,0) rectangle (%d,%d);", ncols, nrows)
  out[#out + 1] = "\\end{tikzpicture}"
  tex.sprint(table.concat(out, " "))
  M.lastdraft = {rods = nrods, cols = ncols, rows = nrows, rotate = rot}
end

-- one number of the weavability screening, for use in text
function M.screeningvalue(key)
  local A = M.screening
  tex.sprint(A and tostring(math.floor((A[key] or 0) + 0.5)) or "0")
end

------------------------------------------------------------------------
-- WIF: the Weaving Information File (version 1.1), the exchange format
-- of weaving software (Fiberworks, WeaveIt, AdaCAD, pyweaving, ...)
------------------------------------------------------------------------
-- \liwif writes the last woven cloth as a draft for a dobby or Jacquard
-- loom. The warp: nc * b ends, end 1 at the left, each in the colour it
-- has most often along the cloth (a warp stripe, the ikat dye or the
-- ground). The weft, from the bottom: for each stitch row, b ground picks
-- of warp-faced plain weave (end g up at pick q when g + q is even) and,
-- after ground pick floor(b / 2), one pattern pick for each yarn of the
-- row (a supplementary weft), in the order in which the yarns first
-- appear from the left. In a pattern pick the ends under the face
-- stitches of its yarn stay down, save the binding end of each binding
-- point; every other end rises, so the yarn passes behind it, save one
-- end at each binding point of a long back float.
-- o: threading ("compact": ends that rise and fall together share a
-- shaft; "straight": a shaft per end), plan ("liftplan" for a dobby or
-- Jacquard loom; "treadles": a tie-up and a treadling, one treadle per
-- distinct shed), title, author, maxfloat (0: that of the cloth).
M.version = "4.0.0"
local function key255(c)
  return string.format("%d,%d,%d", floor(clamp(c[1]) * 255 + 0.5),
    floor(clamp(c[2]) * 255 + 0.5), floor(clamp(c[3]) * 255 + 0.5))
end

function M.wif(path, o)
  if exportblocked("weaving draft (WIF)") then return end
  o = o or {}
  -- o.liftsonly (version 3.4): return the lift plan instead of writing a
  -- file (o.quiet: without the warnings about the file)
  local function warn(msg)
    if o.quiet then return end
    texio.write_nl("term and log", "Package librocade Warning: " .. msg)
  end
  local Lc = M.last
  if not Lc or not Lc.endcolour then
    warn("\\liwif: there is no woven cloth yet (woven rendering needs "
      .. "LuaLaTeX and loom=true); nothing written")
    return
  end
  local grid, colours, isground = Lc.grid, Lc.colours, Lc.isground
  local nc, nr, b = Lc.nc, Lc.nr, Lc.b or 1
  local ends = nc * b
  local embroidery = (Lc.technique == "embroidery")
  local L = floor(o.maxfloat or 0)
  if L <= 0 then L = (Lc.L and Lc.L > 0) and Lc.L or 5 end
  if L < 2 then L = 2 end
  local tie = Lc.tie or "twill"
  local carry = Lc.pcarry or Lc.carry or 12
  local yarn, reps = Lc.yarn, Lc.reps
  if embroidery then
    warn("\\liwif: double-face embroidery is sewn into the finished cloth; "
      .. "the WIF holds the ground cloth only")
  end
  if Lc.axis == "v" and not embroidery then
    warn("\\liwif: the floats of this cloth run along the warp; the WIF "
      .. "weaves its pattern as a supplementary weft (float direction=horizontal)")
    if (Lc.gridthreads or "1") ~= "1" then
      warn("\\liwif: grid threads bundles the floats of each column of this "
        .. "cloth; the WIF records no weft thickness for them")
    end
  end

  -- the colour table
  local pal, palidx = {}, {}
  local function reg(k)
    if not palidx[k] then pal[#pal + 1] = k; palidx[k] = #pal end
    return palidx[k]
  end
  local warpc, used = {}, {}
  for c = 0, nc - 1 do
    for j = 0, b - 1 do
      local n, best, bn = {}, nil, -1
      for r = 0, nr - 1 do
        local k = key255(Lc.endcolour(c, j, r))
        n[k] = (n[k] or 0) + 1
        if n[k] > bn then best, bn = k, n[k] end
      end
      local i = reg(best)
      warpc[c * b + j + 1] = i
      used[i] = (used[i] or 0) + 1
    end
  end
  local warpdef, wn = 1, -1
  for i, n in pairs(used) do if n > wn or (n == wn and i < warpdef) then warpdef, wn = i, n end end
  local weftc = reg(key255(Lc.weft))
  local yarnc = {}
  for y, ci in ipairs(reps) do yarnc[y] = reg(key255(colours[ci])) end

  -- binding points of the floats of the face and of the back; on a pinzi
  -- lattice every brick is a float of its own: where two bricks of one
  -- yarn meet in a pick, the end beside the boundary on the side away
  -- from the axis of the motif is raised over the yarn and binds it (both
  -- ends of a boundary on the axis). So a brick gives up one end at most:
  -- with the ends towards the axis (up to version 4.0.0) the brick on the
  -- axis lost both of its two ends and did not show in the cloth
  local tieat, backtie, brickbind = {}, {}, {}
  local pinzilat = (Lc.lattice == "pinzi")
  if pinzilat and not embroidery and b < 2 then
    warn("\\liwif: a brick of one warp end cannot be bound at its ends; "
      .. "the floats are bound every few stitches instead (use stitch=2 or more)")
  end
  if not embroidery then
    -- the floats of each yarn (colours of one yarn side by side are one
    -- float in the loom)
    local ygrid = {}
    for i, ci in pairs(grid) do
      if not isground[ci] then ygrid[i] = yarn[ci] end
    end
    local savedfold, savedaxis = tiefold, tieaxis
    tiefold, tieaxis = Lc.tiefold, Lc.tieaxis
    if pinzilat and b >= 2 then
      for r = 0, nr - 1 do
        for c = 0, nc - 2 do
          local i, j = c * nr + r, (c + 1) * nr + r
          if ygrid[i] and ygrid[i] == ygrid[j] then
            local side = 1
            if tieaxis then
              local m = runaxis(c, c + 1, r, "h", false)
              local d = 2 * (c + 1) - (m + 1)
              side = (d > 0) and 1 or ((d < 0) and -1 or 0)
            end
            if side <= 0 then brickbind[i] = brickbind[i] or {}; brickbind[i][b - 1] = true end
            if side >= 0 then brickbind[j] = brickbind[j] or {}; brickbind[j][0] = true end
          end
        end
        -- a brick of two ends can still lose both, between two motifs with
        -- an axis each or cut in half by the right edge of a shifted row:
        -- its bind at the left passes to the brick before it
        for c = (b == 2) and nc - 1 or 0, 1, -1 do
          local h, i = (c - 1) * nr + r, c * nr + r
          local bi = brickbind[i]
          if bi and bi[0] and (bi[1] or (c == nc - 1 and r % 2 == 1)) then
            bi[0] = nil
            brickbind[h] = brickbind[h] or {}
            brickbind[h][1] = true
          end
        end
      end
    else
      for _, run in ipairs(build_runs(ygrid, {}, nc, nr, "h", L, tie)) do
        for _, t in ipairs(run.ties) do tieat[t * nr + run.fixed] = true end
      end
    end
    local bfl = backruns(grid, isground, nc, nr, "h", L, tie, carry, yarn)
    tiefold, tieaxis = savedfold, savedaxis
    for _, run in ipairs(bfl) do
      for _, t in ipairs(run.ties) do backtie[(t * nr + run.fixed) .. ":" .. run.yarn] = true end
    end
  end

  -- the picks: the ends raised in each (a string of 0 and 1) and its colour
  local pinzi = (Lc.lattice == "pinzi")
  local picks, npattern, hb = {}, 0, floor(b / 2)
  for r = 0, nr - 1 do
    for i = 0, b - 1 do
      local q = r * b + i
      local l = {}
      for g = 0, ends - 1 do l[g + 1] = ((g + q) % 2 == 0) and "1" or "0" end
      picks[#picks + 1] = {lift = table.concat(l), colour = weftc}
      if i == hb and not embroidery then
        local order, seen = {}, {}
        for c = 0, nc - 1 do
          local ci = grid[c * nr + r]
          if ci and not isground[ci] and not seen[yarn[ci]] then
            seen[yarn[ci]] = true
            order[#order + 1] = yarn[ci]
          end
        end
        local shift = (pinzi and (r % 2 == 1)) and hb or 0
        for _, y in ipairs(order) do
          local l = {}
          for g = 0, ends - 1 do
            local gs = g - shift
            local c = floor(gs / b)
            local j = gs - c * b
            local up = true
            if c >= 0 and c < nc then
              local ci = grid[c * nr + r]
              local onface = ci and not isground[ci] and yarn[ci] == y
              local g0 = c * b + shift
              local jb = (b == 1) and 0 or ((q + g0) % 2)    -- up at ground pick q
              local jd = (b == 1) and 0 or (1 - jb)
              local t = tieat[c * nr + r]
              local bb = brickbind[c * nr + r]
              local bt = backtie[(c * nr + r) .. ":" .. y]
              if onface then up = ((t and j == jb) or (bb and bb[j])) and true or false
              else up = not (bt and j == jd) end
            end
            l[g + 1] = up and "1" or "0"
          end
          picks[#picks + 1] = {lift = table.concat(l), colour = yarnc[y], row = r}
          npattern = npattern + 1
        end
      end
    end
  end
  local Q = #picks
  if o.liftsonly then
    local lift = {}
    for p = 1, Q do lift[p] = picks[p].lift end
    return lift, ends, npattern
  end

  -- the threading
  local shaftof, nsh = {}, 0
  if o.threading == "straight" then
    for g = 1, ends do shaftof[g] = g end
    nsh = ends
  else
    local bytes = {}
    for p = 1, Q do bytes[p] = {picks[p].lift:byte(1, -1)} end
    local sig = {}
    for g = 1, ends do
      local s = {}
      for p = 1, Q do s[p] = bytes[p][g] == 49 and "1" or "0" end
      local k = table.concat(s)
      if not sig[k] then nsh = nsh + 1; sig[k] = nsh end
      shaftof[g] = sig[k]
    end
  end
  -- the shafts raised in each pick
  local lifts = {}
  for p = 1, Q do
    local set, l = {}, {}
    local s = picks[p].lift
    for g = 1, ends do
      if s:byte(g) == 49 and not set[shaftof[g]] then
        set[shaftof[g]] = true
        l[#l + 1] = shaftof[g]
      end
    end
    table.sort(l)
    lifts[p] = table.concat(l, ",")
  end
  -- (version 3.6) o.target = "adacad": a file that AdaCAD reads as it
  -- is woven. AdaCAD 5 takes only the first number after "=" on a line of
  -- a lift plan or treadling (and one digit of each later shaft of a
  -- tie-up line), and draws a lift plan through the tie-up, which it
  -- leaves empty when the file has none: a standard lift plan opens there
  -- as weft stripes. So this file gives a direct tie-up, one treadle to a
  -- shaft, and each raised shaft of a pick on a line of its own (the
  -- pick repeated); its ends are counted from the right and its picks
  -- from the top, so that AdaCAD, which puts end 1 on the right and pick
  -- 1 at the top, shows the cloth as it is drawn; and the spacing is
  -- given as ends and picks per centimetre, as AdaCAD reads it. Other
  -- programs should be given the standard file.
  local adacad = (o.target == "adacad")
  local treadles = (o.plan == "treadles") and not adacad
  local tread, ntread, tieup = {}, 0, {}
  if treadles then
    local seen = {}
    for p = 1, Q do
      local k = lifts[p]
      if not seen[k] then ntread = ntread + 1; seen[k] = ntread; tieup[ntread] = k end
      tread[p] = seen[k]
    end
  end

  -- the file
  local lines = {}
  local function w(s) lines[#lines + 1] = s end
  local spacing = (Lc.p or 0.05) * (Lc.aspect or 1)
  w("[WIF]")
  w("Version=1.1")
  w("Date=April 20, 1997")
  w("Developers=wif@mhsoft.com")
  w("Source Program=librocade")
  w("Source Version=" .. M.version)
  w("")
  w("[CONTENTS]")
  w("COLOR PALETTE=true")
  w("TEXT=true")
  w("WEAVING=true")
  w("WARP=true")
  w("WEFT=true")
  w("NOTES=true")
  w("COLOR TABLE=true")
  w("THREADING=true")
  w("WARP COLORS=true")
  w("WEFT COLORS=true")
  if treadles then w("TIEUP=true") w("TREADLING=true")
  elseif adacad then w("TIEUP=true") w("LIFTPLAN=true")
  else w("LIFTPLAN=true") end
  local bundles = (not embroidery) and last_has_threads(Lc)
  if bundles then w("WEFT THICKNESS=true") end
  w("")
  w("[TEXT]")
  w("Title=" .. (o.title or "librocade cloth"))
  if o.author and o.author ~= "" then w("Author=" .. o.author) end
  w("")
  local notes = {
    "Written by librocade " .. M.version .. " from a woven cloth of "
      .. nc .. " by " .. nr .. " stitches of " .. b .. " ends by " .. b .. " picks.",
    adacad and ("Written for AdaCAD: warp end 1 is at the right of the cloth and pick 1 at the top; "
      .. "each raised shaft of a pick is on a line of its own; the spacing is in ends and picks per "
      .. "centimetre. Give other programs the standard file.")
      or "Warp end 1 is at the left of the cloth and pick 1 at the bottom.",
    "Ground: warp-faced plain weave, " .. b .. " picks per stitch row.",
  }
  if embroidery then
    notes[#notes + 1] = "The double-face embroidery is not woven: sew it into the cloth."
  else
    notes[#notes + 1] = "Pattern: a supplementary weft, one pick per yarn colour after ground pick "
      .. (hb + 1) .. " of each stitch row, " .. npattern .. " pattern picks in all."
    if pinzi then
      notes[#notes + 1] = "Every brick of the face is a float bound at its two ends; back floats "
        .. "of more than " .. L .. " stitches are bound in a " .. tie .. " order."
    else
      notes[#notes + 1] = "Floats of more than " .. L .. " stitches are bound in a " .. tie
        .. " order, on the face and on the back."
    end
    notes[#notes + 1] = "A yarn is carried behind the ground over gaps of up to "
      .. (Lc.carry or 12) .. " stitches; over a longer gap it is broken (discontinuous weft)."
    if type(carry) == "table" then
      local most = Lc.carry or 12
      for k, v in pairs(carry) do if k ~= "default" and v > most then most = v end end
      if most > (Lc.carry or 12) then
        notes[#notes + 1] = "loom-strict=enforce: picks with too many bobbin passes carry "
          .. "their yarns over longer gaps, up to " .. most .. " stitches, tied down."
      end
    end
  end
  if bundles then
    notes[#notes + 1] = "Grid threads: on some pattern rows 2 or 3 pattern threads are laid together "
      .. "in the one shed of the pattern pick; WEFT THICKNESS gives these picks 2 or 3 times "
      .. "the thickness of one thread."
  end
  if pinzi then
    notes[#notes + 1] = "Lattice: pinzi (running-bond staggered bricks, each a float of its own bound "
      .. "at its ends; odd pattern rows shifted by " .. hb .. " warp end; the length of a brick "
      .. "over its height is given by the warp spacing)."
  end
  if Lc.dyed then
    notes[#notes + 1] = "Warp ikat: the colour of an end changes along the warp. Each end is "
      .. "given the colour it has most often; tie and dye the warp as drawn."
  end
  if Lc.panes then
    notes[#notes + 1] = "The cloth is sewn from strips; the WIF holds it as one cloth."
  end
  w("[NOTES]")
  for i, s in ipairs(notes) do w(i .. "=" .. s) end
  w("")
  w("[WEAVING]")
  w("Shafts=" .. nsh)
  w("Treadles=" .. (treadles and ntread or nsh))
  w("Rising Shed=true")
  w("")
  -- AdaCAD numbers: end e of the file is end eg(e) of the cloth, pick q
  -- is pick pq(q)
  local function eg(e) return adacad and (ends - e + 1) or e end
  local function pq(q) return adacad and (Q - q + 1) or q end
  w("[WARP]")
  w("Threads=" .. ends)
  w("Color=" .. warpdef)
  w("Units=Centimeters")
  if adacad then
    w(string.format("Spacing=%.2f", 1 / spacing))
  else
    w(string.format("Spacing=%.4f", spacing))
    w(string.format("Thickness=%.4f", spacing))
  end
  w("")
  w("[WEFT]")
  w("Threads=" .. Q)
  w("Color=" .. weftc)
  w("Units=Centimeters")
  if adacad then
    w(string.format("Spacing=%.2f", 1 / (Lc.p or 0.05)))
  else
    w(string.format("Spacing=%.4f", Lc.p or 0.05))
    w(string.format("Thickness=%.4f", Lc.p or 0.05))
  end
  w("")
  w("[COLOR PALETTE]")
  w("Entries=" .. #pal)
  w("Range=0,255")
  w("")
  w("[COLOR TABLE]")
  for i, k in ipairs(pal) do w(i .. "=" .. k) end
  w("")
  w("[THREADING]")
  for e = 1, ends do w(e .. "=" .. shaftof[eg(e)]) end
  w("")
  w("[WARP COLORS]")
  for e = 1, ends do w(e .. "=" .. warpc[eg(e)]) end
  w("")
  if adacad then
    w("[TIEUP]")
    for t = 1, nsh do w(t .. "=" .. t) end
    w("")
    w("[LIFTPLAN]")
    for q = 1, Q do
      for sh in lifts[pq(q)]:gmatch("%d+") do w(q .. "=" .. sh) end
    end
  elseif treadles then
    w("[TIEUP]")
    for t = 1, ntread do w(t .. "=" .. tieup[t]) end
    w("")
    w("[TREADLING]")
    for p = 1, Q do w(p .. "=" .. tread[p]) end
  else
    w("[LIFTPLAN]")
    for p = 1, Q do if lifts[p] ~= "" then w(p .. "=" .. lifts[p]) end end
  end
  w("")
  w("[WEFT COLORS]")
  for q = 1, Q do w(q .. "=" .. picks[pq(q)].colour) end
  if bundles and not adacad then
    w("")
    w("[WEFT THICKNESS]")
    for p = 1, Q do
      local r = picks[p].row
      if r then
        local mth = last_pick_threads(Lc, r)
        if mth > 1 then w(string.format("%d=%.4f", p, mth * (Lc.p or 0.05))) end
      end
    end
  end
  if adacad then
    -- (for \lidrawdown, which draws end 1 at the left and pick 1 at the
    -- bottom)
    w("")
    w("[PRIVATE LIBROCADE ORIENTATION]")
    w("End 1=right")
    w("Pick 1=top")
  end
  local f = io.open(path, "wb")
  if not f then
    tex.error("librocade: cannot write the WIF file " .. path)
    return
  end
  f:write(table.concat(lines, "\r\n"), "\r\n")
  f:close()
  M.lastwif = {ends = ends, picks = Q, shafts = nsh, treadles = treadles and ntread or 0,
               colours = #pal, patternpicks = npattern}
  texio.write_nl("log", string.format("librocade: wrote %s: %d ends, %d picks "
    .. "(%d pattern picks), %d shafts%s, %d colours", path, ends, Q, npattern, nsh,
    treadles and (", " .. ntread .. " treadles") or "", #pal))
end

-- Topology of a woven cloth (version 3.4). Closed up on a torus, the
-- repeat of a weave is a link whose crossings are given by its lift plan:
-- lift[p] is a string with "1" where end g is raised over pick p (the warp
-- passes over the weft) and "0" where the weft passes over the warp.
--
-- M.hangs(lift): does the cloth hang together, that is, can no set of its
-- threads be lifted off the rest (Grünbaum and Shephard 1980)? A set can be
-- lifted when it passes over every other thread it crosses. Such a set
-- exists exactly when the digraph "passes over" on the threads is not
-- strongly connected (Clapham 1980): when the threads reached from end 1
-- along the arrows (F) are not all, the others lie on top of F; when the
-- threads from which end 1 is reached (B) are not all, B lies on top of
-- the others. Each search reads the lift plan once. Returns true, or false
-- and the smaller set on top: {ends = {...}, picks = {...}}.
local function liftbytes(lift)
  local bytes = {}
  for p = 1, #lift do bytes[p] = {lift[p]:byte(1, -1)} end
  return bytes
end
function M.hangs(lift)
  local Q = #lift
  if Q == 0 then return true end
  local E = #lift[1]
  local bytes = liftbytes(lift)
  local function reach(dir)
    -- dir 1: along the arrows; -1: against them
    local endover = (dir == 1) and 49 or 48   -- end g -> pick p
    local pickover = (dir == 1) and 48 or 49  -- pick p -> end g
    local seenE, seenP, n = {[1] = true}, {}, 1
    local stackE, stackP = {1}, {}
    while #stackE > 0 or #stackP > 0 do
      local g = table.remove(stackE)
      if g then
        for p = 1, Q do
          if not seenP[p] and bytes[p][g] == endover then
            seenP[p] = true; n = n + 1; stackP[#stackP + 1] = p
          end
        end
      else
        local row = bytes[table.remove(stackP)]
        for h = 1, E do
          if not seenE[h] and row[h] == pickover then
            seenE[h] = true; n = n + 1; stackE[#stackE + 1] = h
          end
        end
      end
    end
    return seenE, seenP, n
  end
  local total = E + Q
  local sets = {}
  local fE, fP, nf = reach(1)
  if nf < total then
    local top = {ends = {}, picks = {}}
    for g = 1, E do if not fE[g] then top.ends[#top.ends + 1] = g end end
    for p = 1, Q do if not fP[p] then top.picks[#top.picks + 1] = p end end
    sets[#sets + 1] = top
  end
  local bE, bP, nb = reach(-1)
  if nb < total then
    local top = {ends = {}, picks = {}}
    for g = 1, E do if bE[g] then top.ends[#top.ends + 1] = g end end
    for p = 1, Q do if bP[p] then top.picks[#top.picks + 1] = p end end
    sets[#sets + 1] = top
  end
  if #sets == 0 then return true end
  table.sort(sets, function(a, b) return #a.ends + #a.picks < #b.ends + #b.picks end)
  return false, sets[1]
end

-- M.interlacing(lift): the share of neighbouring crossings along a thread
-- at which it changes sides (1 for plain weave, the alternating weave;
-- 1/2 for a 2/2 twill), and the longest floats on the face, of the weft
-- (a run of "0" along a pick) and of the warp (a run of "1" along an
-- end), in crossings. Floats on the back are left out: there a broken
-- pattern weft is carried in the lift plan as if it were whole.
function M.interlacing(lift)
  local Q = #lift
  if Q == 0 then return 0, 0, 0 end
  local E = #lift[1]
  local bytes = liftbytes(lift)
  local changes, pairs_, weftfloat, warpfloat = 0, 0, 0, 0
  for p = 1, Q do
    local row, run = bytes[p], 0
    for g = 1, E do
      if g > 1 and row[g] ~= row[g - 1] then changes = changes + 1 end
      if row[g] == 48 then
        run = run + 1
        if run > weftfloat then weftfloat = run end
      else run = 0 end
    end
    pairs_ = pairs_ + E - 1
  end
  for g = 1, E do
    local run = 0
    for p = 1, Q do
      local c = bytes[p][g]
      if p > 1 and c ~= bytes[p - 1][g] then changes = changes + 1 end
      if c == 49 then
        run = run + 1
        if run > warpfloat then warpfloat = run end
      else run = 0 end
    end
    pairs_ = pairs_ + Q - 1
  end
  return pairs_ > 0 and changes / pairs_ or 0, weftfloat, warpfloat
end

-- M.topology(): both for the last woven cloth, from the lift plan of its
-- WIF; \litopologyvalue reports on it
function M.topology(o)
  o = o or {}
  local Lc = M.last
  if not Lc or not Lc.endcolour then
    texio.write_nl("term and log", "Package librocade Warning: \\litopology: there is no "
      .. "woven cloth yet (woven rendering needs LuaLaTeX and loom=true)")
    M.lasttopology = nil
    return
  end
  local lift, ends, npattern = M.wif(nil, {liftsonly = true, quiet = true,
    maxfloat = o.maxfloat})
  local ok, top = M.hangs(lift)
  local share, weftfloat, warpfloat = M.interlacing(lift)
  local T = {ends = ends, picks = #lift, patternpicks = npattern,
    crossings = ends * #lift, hangs = ok and "yes" or "no",
    lifted = ok and 0 or (#top.ends + #top.picks),
    interlacing = string.format("%.1f", 100 * share),
    weftfloat = weftfloat, warpfloat = warpfloat}
  M.lasttopology = T
  if not ok then
    texio.write_nl("term and log", string.format("Package librocade Warning: "
      .. "\\litopology: the cloth does not hang together: %d ends and %d picks "
      .. "lie over every other thread they cross (first end %s, first pick %s)",
      #top.ends, #top.picks, tostring(top.ends[1] or "-"), tostring(top.picks[1] or "-")))
  end
  texio.write_nl("log", string.format("librocade: topology: %d ends, %d picks, "
    .. "%d crossings; hangs together: %s; interlacing %s%%; longest face floats: weft %d, "
    .. "warp %d", T.ends, T.picks, T.crossings, T.hangs, T.interlacing, weftfloat, warpfloat))
end

function M.topologyvalue(key)
  local T = M.lasttopology
  tex.sprint(T and tostring(T[key] or 0) or "?")
end

function M.wifvalue(key)
  local W = M.lastwif
  tex.sprint(W and tostring(W[key] or 0) or "0")
end

------------------------------------------------------------------------
-- Rich Export Suite (version 3.0): SVG, PNG (native zlib), Chart (TXT/CSV), JSON
------------------------------------------------------------------------
local function rgbhex(c)
  local r = floor(clamp(c[1]) * 255 + 0.5)
  local g = floor(clamp(c[2]) * 255 + 0.5)
  local b = floor(clamp(c[3]) * 255 + 0.5)
  return string.format("#%02X%02X%02X", r, g, b)
end

local function xml_esc(s)
  return tostring(s or ""):gsub("&", "&amp;"):gsub("<", "&lt;"):gsub(">", "&gt;"):gsub('"', "&quot;")
end

local function compute_rods(Lc)
  local rod, nrods, rodof = {}, 0, {}
  if not Lc.shedkey then return rodof, 0 end
  for r = 0, Lc.nr - 1 do
    local key = Lc.shedkey[r]
    if key then
      if not rod[key] then nrods = nrods + 1; rod[key] = nrods end
      rodof[r] = rod[key]
    end
  end
  return rodof, nrods
end

-- 1. Standalone Vector SVG exporter (\lisvg)
function M.svg(path, o)
  if exportblocked("SVG") then return end
  o = o or {}
  if o.mode == "chart" or o.mode == "draft" then
    return M.chartsvg(path, o)
  end
  local Lc = M.last
  if not Lc or not Lc.endcolour then
    texio.write_nl("term and log", "Package librocade Warning: \\lisvg: no woven cloth yet; nothing written")
    return
  end
  local nc, nr = Lc.nc, Lc.nr
  local b = Lc.b or 2
  local aspect = Lc.aspect or 1
  local pinzi = (Lc.lattice == "pinzi")
  local back = (Lc.side == "back")
  local axis = Lc.axis or "h"
  local gaxis = Lc.gaxis or axis
  local hasstripe = Lc.hasstripe or function() return false end
  local scale = max(2, tonumber(o.scale) or 12)
  local pad = max(0, tonumber(o.padding) or 8)
  local show_threads = (o.threads ~= false)
  local contrast = Lc.contrast or 1

  local Py = scale
  local Px = scale * aspect
  local Tx, Ty = Px / b, Py / b
  local W = nc * Px
  local H = nr * Py
  local svgW = floor(W + 2 * pad + 0.5)
  local svgH = floor(H + 2 * pad + 0.5)

  local coltone = Lc.coltone or {}
  local rowtone = Lc.rowtone or {}
  local light = Lc.light or {}
  local colours = Lc.colours
  local gground = Lc.gground or {}
  local dyes = Lc.dye or {}
  local runs = Lc.runs or {}
  local out = {}
  local function w(s) out[#out + 1] = s end

  w('<?xml version="1.0" encoding="UTF-8"?>')
  w(string.format('<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" viewBox="0 0 %d %d">',
    svgW, svgH, svgW, svgH))
  if o.title and o.title ~= "" then
    w("  <title>" .. xml_esc(o.title) .. "</title>")
  end
  w(string.format('  <defs><clipPath id="cloth-clip"><rect x="0" y="0" width="%.2f" height="%.2f"/></clipPath></defs>', W, H))
  if back then
    w(string.format('  <g transform="translate(%.2f,%.2f) scale(-1,-1)">', pad + W, pad + H))
  else
    w(string.format('  <g transform="translate(%.2f,%.2f) scale(1,-1)">', pad, pad + H))
  end

  local g0 = colours[1] or {0.1, 0.1, 0.15}
  w(string.format('    <rect x="0" y="0" width="%.2f" height="%.2f" fill="%s"/>', W, H, rgbhex(g0)))

  local gfill_paths, bead_paths, hrib_paths, hbead_paths = {}, {}, {}, {}
  local function add_path_bucket(tbl, hex, d)
    local t = tbl[hex]
    if not t then t = {}; tbl[hex] = t; tbl[#tbl + 1] = hex end
    t[#t + 1] = d
  end
  local function svg_rect_d(x, y, rw, rh)
    return "M" .. f3(x) .. " " .. f3(y) .. "h" .. f3(rw) .. "v" .. f3(rh) .. "h" .. f3(-rw) .. "z"
  end
  local function svg_hline_d(x0, y, x1)
    return "M" .. f3(x0) .. " " .. f3(y) .. "H" .. f3(x1)
  end
  local function svg_vline_d(x, y0, y1)
    return "M" .. f3(x) .. " " .. f3(y0) .. "V" .. f3(y1)
  end
  local is_matte = (Lc.finish ~= "glossy" and Lc.finish ~= "classic")

  for c = 0, nc - 1 do
    local tone = coltone[c] or 1
    local x = c * Px
    local r = 0
    while r < nr do
      local idx = c * nr + r
      local gi = dyes[idx] or gground[idx] or 1
      local lf = light[idx] or 1
      local r1 = r + 1
      while r1 < nr do
        local i2 = c * nr + r1
        if (dyes[i2] or gground[i2] or 1) ~= gi or (light[i2] or 1) ~= lf then break end
        r1 = r1 + 1
      end
      local col = colours[gi] or g0
      local base = {col[1] * tone * lf, col[2] * tone * lf, col[3] * tone * lf}
      local y, h = r * Py, (r1 - r) * Py
      local gapAmt = is_matte and ((gaxis == "h") and 0.28 or 0.18) or 0.42
      local fillc = show_threads and ydark(base, gapAmt * contrast) or base
      add_path_bucket(gfill_paths, rgbhex(fillc), svg_rect_d(x - 0.05, y - 0.05, Px + 0.1, h + 0.1))
      if show_threads and (gaxis == "v" or hasstripe(c, r)) then
        for j = 0, b - 1 do
          local ec = Lc.endcolour(c, j, r)
          local ebase = {ec[1] * tone * lf, ec[2] * tone * lf, ec[3] * tone * lf}
          local hex = rgbhex(ebase)
          local xt = x + (j + 0.5) * Tx
          for rr = r, r1 - 1 do
            if gaxis == "v" or hasstripe(c, rr) then
              for i = 0, b - 1 do
                local q = rr * b + i
                if ((q + c * b + j + (back and 1 or 0)) % 2) == 0 then
                  local yc = (q + 0.5) * Ty
                  add_path_bucket(bead_paths, hex, svg_vline_d(xt, yc - 0.42 * Ty, yc + 0.42 * Ty))
                end
              end
            end
          end
        end
      end
      r = r1
    end
  end

  if show_threads and gaxis == "h" then
    for r = 0, nr - 1 do
      local tone = rowtone[r] or 1
      local c = 0
      while c < nc do
        local idx = c * nr + r
        local gi = dyes[idx] or gground[idx] or 1
        local lf = light[idx] or 1
        local st = hasstripe(c, r)
        local c1 = c + 1
        while c1 < nc do
          local i2 = c1 * nr + r
          if (dyes[i2] or gground[i2] or 1) ~= gi or (light[i2] or 1) ~= lf or hasstripe(c1, r) ~= st then break end
          c1 = c1 + 1
        end
        if not st then
          local col = colours[gi] or g0
          local base = {col[1] * tone * lf, col[2] * tone * lf, col[3] * tone * lf}
          local dark = lum(base) < 0.12
          local ribhex = rgbhex(ylight(base, (dark and (is_matte and 0.08 or 0.10) or (is_matte and 0.03 or 0.06)) * contrast))
          local beadhex = rgbhex(ylight(base, (dark and (is_matte and 0.15 or 0.20) or (is_matte and 0.09 or 0.15)) * contrast))
          local x0, x1 = c * Px, c1 * Px
          for i = 0, b - 1 do
            local yc = (r * b + i + 0.5) * Ty
            add_path_bucket(hrib_paths, ribhex, svg_hline_d(x0, yc, x1))
            local q = r * b + i
            for cc = c, c1 - 1 do
              for j = 0, b - 1 do
                if ((q + cc * b + j + (back and 1 or 0)) % 2) == 0 then
                  local xc = (cc * b + j + 0.5) * Tx
                  add_path_bucket(hbead_paths, beadhex, svg_hline_d(xc - 0.42 * Tx, yc, xc + 0.42 * Tx))
                end
              end
            end
          end
        end
        c = c1
      end
    end
  end

  for _, hex in ipairs(gfill_paths) do
    w(string.format('    <path fill="%s" d="%s"/>', hex, table.concat(gfill_paths[hex], "")))
  end
  if show_threads and #hrib_paths > 0 then
    w(string.format('    <g fill="none" stroke-width="%s" stroke-linecap="butt">', f3(0.78 * Ty)))
    for _, hex in ipairs(hrib_paths) do
      w(string.format('      <path stroke="%s" d="%s"/>', hex, table.concat(hrib_paths[hex], "")))
    end
    w('    </g>')
  end
  if show_threads and #hbead_paths > 0 then
    w(string.format('    <g fill="none" stroke-width="%s" stroke-linecap="butt">', f3(0.46 * Ty)))
    for _, hex in ipairs(hbead_paths) do
      w(string.format('      <path stroke="%s" d="%s"/>', hex, table.concat(hbead_paths[hex], "")))
    end
    w('    </g>')
  end
  if show_threads and #bead_paths > 0 then
    w(string.format('    <g fill="none" stroke-width="%s" stroke-linecap="round">', f3(0.86 * Tx)))
    for _, hex in ipairs(bead_paths) do
      w(string.format('      <path stroke="%s" d="%s"/>', hex, table.concat(bead_paths[hex], "")))
    end
    w('    </g>')
  end

  w('    <g clip-path="url(#cloth-clip)">')
  -- Batched path buckets for pattern floats (cuts DOM nodes ~200x and file size ~6-8x!)
  local hh = Py
  local ge = 0
  local rCap = hh * 0.5
  local speck = Lc.tiespeck or 0.12
  local ybase_p, flat_p, speck_p = {}, {}, {}
  -- the grains of the woven look (version 3.5): rounded, with a rim, a body
  -- and a lit band, the ground showing around them
  local grain_rim, grain_body, grain_lit = {}, {}, {}
  local function rrect_d(x, y, rw, rh, r)
    r = min(r, 0.5 * rw, 0.5 * rh)
    return string.format("M%.2f %.2fh%.2fa%.2f %.2f 0 0 1 %.2f %.2fv%.2fa%.2f %.2f 0 0 1 %.2f %.2fh%.2fa%.2f %.2f 0 0 1 %.2f %.2fv%.2fa%.2f %.2f 0 0 1 %.2f %.2fz",
      x + r, y, rw - 2 * r, r, r, r, r, rh - 2 * r, r, r, -r, r, -(rw - 2 * r), r, r, -r, -r, -(rh - 2 * r), r, r, r, -r)
  end
  local svggrains = Lc.grainmode and show_threads and is_matte and axis == "h"
  local gcov = Lc.graincover or {0.84, 0.86}
  -- stroke_groups[key] = {w = width, cap = cap, paths = bucket_table}; ordered by layer then width
  local sgroups, sorder = {}, {}
  local function add_fstroke(stage, sw, cap, hex, d)
    local gk = stage .. "|" .. f3(sw) .. "|" .. cap
    local g = sgroups[gk]
    if not g then
      g = {stage = stage, w = f3(sw), cap = cap, paths = {}}
      sgroups[gk] = g
      sorder[#sorder + 1] = gk
    end
    add_path_bucket(g.paths, hex, d)
  end
  local function nextpat(run)
    local k = run.b + 1
    if k >= ((axis == "h") and nc or nr) then return false end
    local i = (axis == "h") and (k * nr + run.fixed) or (run.fixed * nr + k)
    local ci = Lc.grid[i]
    return ci ~= nil and not Lc.isground[ci]
  end
  local function svgspeck(xa, ya, sw, sh, col)
    add_path_bucket(speck_p, rgbhex(ydark(col, 0.12 * contrast)), svg_rect_d(xa, ya, sw, sh))
  end
  for _, run in ipairs(runs) do
    local c0 = colours[run.ci] or {0.9, 0.8, 0.6}
    local tone = (axis == "h") and (rowtone[run.fixed] or 1) or (coltone[run.fixed] or 1)
    local base = {c0[1] * tone, c0[2] * tone, c0[3] * tone}
    local dk = ydark(base, (is_matte and 0.18 or 0.24) * contrast)
    local hi = ylight(base, (is_matte and 0.09 or 0.22) * contrast)
    local h_base, h_dk, h_hi = rgbhex(base), rgbhex(dk), rgbhex(hi)
    local len = run.b - run.a + 1
    local off = (pinzi and axis == "h") and (0.5 * (run.fixed % 2)) or 0
    local mth0 = (axis == "h") and last_row_threads(Lc, run.fixed) or 1
    if svggrains and mth0 == 1 then
      local pins = {(run.a + off) * Px}
      for _, t in ipairs(run.ties) do
        local shift = pinzi and ((run.fixed % 2) * floor(b / 2)) or 0
        local g0 = t * b + shift
        local q = run.fixed * b + floor(b / 2)
        local j = (b == 1) and 0 or ((q + g0) % 2)
        local g = min(nc * b - 1, g0 + j)
        pins[#pins + 1] = (g + 0.5) * (Px / b)
      end
      pins[#pins + 1] = (run.a + off + len) * Px
      local gap = (1 - gcov[1]) * Px
      local hc = gcov[2] * Py
      local yt = run.fixed * Py + 0.5 * (Py - hc)
      local rr0 = (Lc.grainround or 0.45) * hc
      for gi = 1, #pins - 1 do
        local ga, gb = pins[gi] + 0.5 * gap, pins[gi + 1] - 0.5 * gap
        if gb - ga < 0.25 * Px then
          local mid = 0.5 * (pins[gi] + pins[gi + 1]); ga, gb = mid - 0.125 * Px, mid + 0.125 * Px
        end
        add_path_bucket(grain_rim, h_dk, rrect_d(ga, yt, gb - ga, hc, rr0))
        add_path_bucket(grain_body, h_base, rrect_d(ga + 0.08 * hc, yt + 0.09 * hc, gb - ga - 0.16 * hc, hc - 0.18 * hc, rr0 * 0.8))
        add_path_bucket(grain_lit, h_hi, rrect_d(ga + 0.22 * hc, yt + 0.52 * hc, max(0.1, gb - ga - 0.44 * hc), 0.22 * hc, 0.11 * hc))
      end
      goto svgnext
    elseif show_threads then
      local h_yb = rgbhex(ydark(base, 0.28 * contrast))
      if axis == "h" then
        add_path_bucket(ybase_p, h_yb, svg_rect_d((run.a + off) * Px, run.fixed * Py, len * Px, Py))
      else
        add_path_bucket(ybase_p, h_yb, svg_rect_d(run.fixed * Px, run.a * Py, Px, len * Py))
      end
    end
    if axis == "h" then
      local x0 = (run.a + off) * Px + ge * 0.5
      local fw = len * Px - ge
      local yc = (run.fixed + 0.5) * Py
      local mth = last_row_threads(Lc, run.fixed)
      if show_threads and is_matte then
        local x1 = x0 + fw
        if mth == 1 then
          add_fstroke("1", hh, "butt", h_dk, svg_hline_d(x0, yc - 0.04 * hh, x1))
          add_fstroke("2", hh * 0.72, "butt", h_base, svg_hline_d(x0, yc + 0.05 * hh, x1))
          add_fstroke("3", hh * 0.34, "butt", h_hi, svg_hline_d(x0, yc + 0.17 * hh, x1))
        else
          local sh = hh / mth
          local fb = (mth == 2) and 0.80 or 0.76
          local fl = (mth == 2) and 0.62 or 0.58
          for si = 1, mth do
            local ys = yc - 0.5 * hh + (si - 0.5) * sh
            add_fstroke("1", sh * fb, "butt", h_dk, svg_hline_d(x0, ys - 0.04 * sh, x1))
            add_fstroke("2", sh * fl, "butt", h_base, svg_hline_d(x0, ys + 0.05 * sh, x1))
            add_fstroke("3", sh * 0.28, "butt", h_hi, svg_hline_d(x0, ys + 0.17 * sh, x1))
          end
        end
        for _, t in ipairs(run.ties) do
          local shift = pinzi and ((run.fixed % 2) * floor(b / 2)) or 0
          local g0 = t * b + shift
          local q = run.fixed * b + floor(b / 2)
          local j = (b == 1) and 0 or ((q + g0 + (back and 1 or 0)) % 2)
          local g = min(nc * b - 1, g0 + j)
          local xc = (g + 0.5) * Tx
          local bc = Lc.endcolour(t, j, run.fixed)
          local sw = min(speck * Px, 0.9 * Tx)
          if sw > 0 then svgspeck(xc - 0.5 * sw, yc - 0.31 * hh, sw, 0.62 * hh, bc) end
        end
      elseif show_threads then
        local sh = hh / mth
        local rc = sh * 0.46
        local xa = x0 + ((mth == 1) and rCap or rc)
        local xb = max(xa, x0 + fw - ((mth == 1) and rCap or rc))
        for si = 1, mth do
          local ys = yc - 0.5 * hh + (si - 0.5) * sh
          add_fstroke("1", sh, "round", h_dk, svg_hline_d(xa, ys, xb))
          add_fstroke("2", sh * 0.64, "round", h_base, svg_hline_d(xa, ys + 0.12 * sh, xb))
          if fw > 0.75 * sh then
            add_fstroke("3", sh * 0.14, "round", h_hi, svg_hline_d(xa, ys + 0.22 * sh, xb))
          end
        end
        for _, t in ipairs(run.ties) do
          local shift = pinzi and ((run.fixed % 2) * floor(b / 2)) or 0
          local g0 = t * b + shift
          local q = run.fixed * b + floor(b / 2)
          local j = (b == 1) and 0 or ((q + g0 + (back and 1 or 0)) % 2)
          local g = min(nc * b - 1, g0 + j)
          local xc = (g + 0.5) * Tx
          local bc = Lc.endcolour(t, j, run.fixed)
          local sw = min(speck * Px, 0.9 * Tx)
          if sw > 0 then svgspeck(xc - 0.5 * sw, yc - 0.31 * hh, sw, 0.62 * hh, bc) end
        end
      else
        add_path_bucket(flat_p, h_base, svg_rect_d(x0, yc - hh * 0.5, fw, hh))
      end
    else
      -- Vertical floats (warp patterning): full cylindrical shading + interior ties parity!
      local y0 = run.a * Py + ge * 0.5
      local fh = len * Py - ge
      local y1 = y0 + fh
      local mth = last_row_threads(Lc, run.fixed)
      local sw = Px / mth
      local cap = is_matte and "butt" or "round"
      local rc = is_matte and 0 or ((mth == 1) and (0.5 * Px) or (0.43 * sw))
      local ya, yb = y0 + rc, max(y0 + rc, y1 - rc)
      if show_threads then
        local fb = (mth == 1) and 1.0 or ((mth == 2) and 0.80 or 0.76)
        local fl = (mth == 1) and 0.72 or ((mth == 2) and 0.62 or 0.58)
        for si = 1, mth do
          local xc = run.fixed * Px + (si - 0.5) * sw
          add_fstroke("1", sw * fb, cap, h_dk, svg_vline_d(xc + 0.04 * sw, ya, yb))
          add_fstroke("2", sw * fl, cap, h_base, svg_vline_d(xc - 0.05 * sw, ya, yb))
          add_fstroke("3", sw * 0.30, cap, h_hi, svg_vline_d(xc - 0.16 * sw, ya, yb))
        end
        for _, t in ipairs(run.ties) do
          local q = t * b + floor(b / 2)
          local j = (b == 1) and 0 or ((q + run.fixed * b + (back and 1 or 0)) % 2)
          local yc_t = (t * b + j + 0.5) * Ty
          local tsw = min(speck * Py, 0.9 * Ty)
          if tsw > 0 then svgspeck((run.fixed + 0.19) * Px, yc_t - 0.5 * tsw, 0.62 * Px, tsw, Lc.weft or {0, 0, 0}) end
        end
      else
        add_path_bucket(flat_p, h_base, svg_rect_d(run.fixed * Px, y0, Px, fh))
      end
    end
    -- the binding end between this float and the next one in its line
    if show_threads and speck > 0 and nextpat(run) then
      local sw = speck * ((axis == "h") and Px or Py)
      if axis == "h" then
        local xj = (run.b + 1 + off) * Px
        local bc = Lc.endcolour(min(nc - 1, run.b + 1), 0, run.fixed)
        svgspeck(xj - 0.5 * sw, (run.fixed + 0.19) * Py, sw, 0.62 * Py, bc)
      else
        local yj = (run.b + 1) * Py
        svgspeck((run.fixed + 0.19) * Px, yj - 0.5 * sw, 0.62 * Px, sw, Lc.weft or {0, 0, 0})
      end
    end
    ::svgnext::
  end
  for _, hex in ipairs(ybase_p) do
    w(string.format('      <path fill="%s" d="%s"/>', hex, table.concat(ybase_p[hex], "")))
  end
  for _, hex in ipairs(flat_p) do
    w(string.format('      <path fill="%s" d="%s"/>', hex, table.concat(flat_p[hex], "")))
  end
  for _, B in ipairs({grain_rim, grain_body, grain_lit}) do
    for _, hex in ipairs(B) do
      w(string.format('      <path fill="%s" d="%s"/>', hex, table.concat(B[hex], "")))
    end
  end
  table.sort(sorder)
  for _, gk in ipairs(sorder) do
    local g = sgroups[gk]
    w(string.format('      <g fill="none" stroke-width="%s" stroke-linecap="%s">', g.w, g.cap))
    for _, hex in ipairs(g.paths) do
      w(string.format('        <path stroke="%s" d="%s"/>', hex, table.concat(g.paths[hex], "")))
    end
    w('      </g>')
  end
  for _, hex in ipairs(speck_p) do
    w(string.format('      <path fill="%s" d="%s"/>', hex, table.concat(speck_p[hex], "")))
  end
  w('    </g>')
  w('  </g>')
  w('</svg>')

  local f = io.open(path, "wb")
  if not f then
    tex.error("librocade: cannot write the SVG file " .. path)
    return
  end
  f:write(table.concat(out, "\n"), "\n")
  f:close()
  M.lastsvg = {width = svgW, height = svgH, file = path}
  texio.write_nl("log", string.format("librocade: wrote %s (%dx%d px vector SVG)", path, svgW, svgH))
end

-- 1b. Downloadable Print-Ready Weaver's Drafting Chart SVG (\lichartsvg)
-- Supports full cloth width (180+ grid cells), 10-cell bold & 5-cell medium counting guides,
-- numbered column/row axes, face/back tie-down dots, rod indices, and yarn stitch-count legend.
function M.chartsvg(path, o)
  if exportblocked("chart (SVG)") then return end
  o = o or {}
  local Lc = M.last
  if not Lc then
    texio.write_nl("term and log", "Package librocade Warning: \\lichartsvg: no woven cloth yet; nothing written")
    return
  end
  local grid, colours, isground = Lc.grid, Lc.colours, Lc.isground
  local yarn, reps = Lc.yarn or {}, Lc.reps or {}
  local nc, nr = Lc.nc, Lc.nr
  local faceties, backties = Lc.faceties or {}, Lc.backties or {}
  local pinzi = (Lc.lattice == "pinzi")
  local rodof, nrods = compute_rods(Lc)

  local cell = max(4, tonumber(o.scale) or 10)
  local cy_h = pinzi and (cell / max(1, min(3, Lc.aspect or 2))) or cell
  local guides = floor(tonumber(o.guides) or 10)
  local show_rods = (o.rods ~= false)
  local show_colour = (o.colour ~= false)
  local show_ties = (o.ties ~= false)

  local thr_col = last_has_threads(Lc)
  local padL, padR = 46, (show_rods and 54 or 28) + (thr_col and 26 or 0)
  local padT, padB = 54, 72
  local gridW, gridH = nc * cell, nr * cy_h
  local svgW = floor(padL + gridW + padR + 0.5)
  local svgH = floor(padT + gridH + padB + 0.5)
  -- a turned chart (rotate, version 3.4): the grid and its numbers are
  -- drawn as at 0 degrees in a group turned about the centre of the grid,
  -- the numbers turned back upright; the title and the legend stay level
  local rot = quarterturn(o.rotate)
  local marg = max(padL, padR)
  local dispW, dispH = gridW, gridH
  if rot == 90 or rot == 270 then dispW, dispH = gridH, gridW end
  local legY = padT + gridH + 34
  local titleX = padL
  if rot ~= 0 then
    svgW = floor(2 * marg + dispW + 0.5)
    svgH = floor(44 + 2 * marg + dispH + 72 + 0.5)
    legY = 44 + 2 * marg + dispH + 10
    titleX = marg
  end

  -- Count stitches per yarn for the weaver's legend
  local counts = {}
  for y = 1, #reps do counts[y] = 0 end
  for r = 0, nr - 1 do
    for c = 0, nc - 1 do
      local ci = grid[c * nr + r]
      if ci and not isground[ci] then
        local y = yarn[ci] or 1
        counts[y] = (counts[y] or 0) + 1
      end
    end
  end

  local title = o.title or "Li Brocade Weaver Drafting Chart"
  local weave_lbl = (Lc.technique == "embroidery") and "Double-face embroidery"
    or "Single-face reverse-woven relief (danmianzhi)"
  local lat_lbl = pinzi and "pinzi (0.5 staggered)" or "square (aligned grid)"

  local out = {}
  local function w(s) out[#out + 1] = s end
  w('<?xml version="1.0" encoding="UTF-8"?>')
  w(string.format('<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" viewBox="0 0 %d %d">',
    svgW, svgH, svgW, svgH))
  w("  <title>" .. xml_esc(title) .. "</title>")
  w(string.format('  <rect width="%d" height="%d" fill="#FFFFFF"/>', svgW, svgH))
  w(string.format('  <text x="%d" y="22" font-family="sans-serif" font-size="14" font-weight="bold" fill="#111111">%s</text>',
    titleX, xml_esc(title)))
  w(string.format('  <text x="%d" y="38" font-family="sans-serif" font-size="10" fill="#444444">%d cols x %d rows | lattice: %s | %s | rods: %d%s</text>',
    titleX, nc, nr, lat_lbl, weave_lbl, nrods, (rot ~= 0) and string.format(" | turned %d deg", rot) or ""))
  -- the text of the numbers around the grid: upright, and centred on its
  -- point when the chart is turned
  local function label(x, y, txt)
    if rot == 0 then
      return string.format('    <text x="%.2f" y="%.2f">%s</text>', x, y, txt)
    end
    return string.format('    <text x="%.2f" y="%.2f" text-anchor="middle" dominant-baseline="central" transform="rotate(%d %.2f %.2f)">%s</text>',
      x, y, rot, x, y, txt)
  end
  if rot ~= 0 then
    w(string.format('  <g transform="translate(%.2f %.2f) rotate(%d) translate(%.2f %.2f)">',
      marg + dispW / 2, 44 + marg + dispH / 2, -rot, -(padL + gridW / 2), -(padT + gridH / 2)))
  end

  -- Clip grid area and draw stitch cells (row 0 at bottom, matching weaver's bottom-up counting)
  w(string.format('  <defs><clipPath id="draft-clip"><rect x="%d" y="%d" width="%.2f" height="%.2f"/></clipPath></defs>',
    padL, padT, gridW, gridH))
  w('  <g clip-path="url(#draft-clip)">')
  local cell_buckets = {}
  local function add_cell(hex, s)
    local t = cell_buckets[hex]
    if not t then t = {}; cell_buckets[hex] = t; cell_buckets[#cell_buckets + 1] = hex end
    t[#t + 1] = s
  end
  local fties_svg, bties_svg = {}, {}
  for r = 0, nr - 1 do
    local yTop = padT + (nr - 1 - r) * cy_h
    local off = pinzi and (0.5 * (r % 2)) or 0
    local c = 0
    while c < nc do
      local ci = grid[c * nr + r]
      if ci and not isground[ci] then
        local a = c
        while c + 1 < nc and grid[(c + 1) * nr + r] == ci do c = c + 1 end
        local hex = show_colour and rgbhex(colours[ci] or {0, 0, 0}) or "#1A1A1A"
        add_cell(hex, string.format("M%.2f %.2fh%.2fv%.2fh%.2fZ",
          padL + (a + off) * cell, yTop, (c - a + 1) * cell, cy_h, -(c - a + 1) * cell))
      end
      c = c + 1
    end
    if show_ties then
      for cc = 0, nc - 1 do
        local idx = cc * nr + r
        if faceties[idx] then
          fties_svg[#fties_svg + 1] = string.format('<circle cx="%.2f" cy="%.2f" r="%.2f"/>',
            padL + (cc + 0.5 + off) * cell, yTop + 0.5 * cy_h, min(cell, cy_h) * 0.22)
        elseif backties[idx] then
          bties_svg[#bties_svg + 1] = string.format('<circle cx="%.2f" cy="%.2f" r="%.2f"/>',
            padL + (cc + 0.5 + off) * cell, yTop + 0.5 * cy_h, min(cell, cy_h) * 0.16)
        end
      end
    end
  end
  for _, hex in ipairs(cell_buckets) do
    w(string.format('    <path fill="%s" d="%s"/>', hex, table.concat(cell_buckets[hex], "")))
  end

  -- Fine gridlines
  local gl = {}
  for r = 0, nr do
    local y = padT + r * cy_h
    gl[#gl + 1] = string.format("M%d %.2fH%.2f", padL, y, padL + gridW)
  end
  if pinzi then
    for r = 0, nr - 1 do
      local y = padT + (nr - 1 - r) * cy_h
      local startc = (r % 2 == 1) and 0.5 or 1
      for x = startc, nc - 0.1, 1 do
        gl[#gl + 1] = string.format("M%.2f %.2fV%.2f", padL + x * cell, y, y + cy_h)
      end
    end
  else
    for c = 0, nc do
      local x = padL + c * cell
      gl[#gl + 1] = string.format("M%.2f %dV%.2f", x, padT, padT + gridH)
    end
  end
  w(string.format('    <path fill="none" stroke="#C8C8C8" stroke-width="0.5" d="%s"/>', table.concat(gl, "")))

  -- 5-cell medium & 10-cell bold counting guides
  if guides > 0 then
    if guides >= 10 and guides % 2 == 0 then
      local halfg = floor(guides / 2)
      local sg = {}
      for c = halfg, nc - 1, guides do
        sg[#sg + 1] = string.format("M%.2f %dV%.2f", padL + c * cell, padT, padT + gridH)
      end
      for r = halfg, nr - 1, guides do
        local y = padT + (nr - r) * cy_h
        sg[#sg + 1] = string.format("M%d %.2fH%.2f", padL, y, padL + gridW)
      end
      if #sg > 0 then
        w(string.format('    <path fill="none" stroke="#888888" stroke-width="0.85" d="%s"/>', table.concat(sg, "")))
      end
    end
    local mg = {}
    for c = guides, nc - 1, guides do
      mg[#mg + 1] = string.format("M%.2f %dV%.2f", padL + c * cell, padT, padT + gridH)
    end
    for r = guides, nr - 1, guides do
      local y = padT + (nr - r) * cy_h
      mg[#mg + 1] = string.format("M%d %.2fH%.2f", padL, y, padL + gridW)
    end
    if #mg > 0 then
      w(string.format('    <path fill="none" stroke="#1E4B8A" stroke-width="1.3" d="%s"/>', table.concat(mg, "")))
    end
  end

  if #fties_svg > 0 then
    w('    <g fill="#FFFFFF" stroke="#222222" stroke-width="0.4">' .. table.concat(fties_svg, "") .. '</g>')
  end
  if #bties_svg > 0 then
    w('    <g fill="#111111">' .. table.concat(bties_svg, "") .. '</g>')
  end
  w('  </g>')

  -- Outer border
  w(string.format('  <rect x="%d" y="%d" width="%.2f" height="%.2f" fill="none" stroke="#111111" stroke-width="1.2"/>',
    padL, padT, gridW, gridH))

  -- Axis counting numbers (bottom & top columns, left pick numbers, right rod numbers)
  if guides > 0 then
    w('  <g font-family="sans-serif" font-size="9" fill="#333333" text-anchor="middle">')
    for c = 0, nc, guides do
      local lbl = (c == 0) and 1 or c
      local x = padL + c * cell
      if rot == 0 then
        w(label(x, padT + gridH + 13, lbl))
        w(label(x, padT - 4, lbl))
      else
        w(label(x, padT + gridH + 11, lbl))
        w(label(x, padT - 11, lbl))
      end
    end
    w('  </g>')
    w('  <g font-family="sans-serif" font-size="9" fill="#333333" text-anchor="end">')
    for r = 0, nr, guides do
      local lbl = (r == 0) and 1 or r
      if rot == 0 then
        w(label(padL - 6, padT + (nr - r) * cy_h + 3, lbl))
      else
        w(label(padL - 14, padT + (nr - r) * cy_h, lbl))
      end
    end
    w('  </g>')
  end
  if show_rods then
    local rod_step = (nr > 100) and 5 or 1
    w('  <g font-family="sans-serif" font-size="8" fill="#555555" text-anchor="start">')
    for r = 0, nr - 1 do
      if rodof[r] and (r % rod_step == 0 or r == nr - 1) then
        if rot == 0 then
          w(label(padL + gridW + 6, padT + (nr - 1 - r + 0.72) * cy_h, "R" .. rodof[r]))
        else
          w(label(padL + gridW + 16, padT + (nr - 1 - r + 0.5) * cy_h, "R" .. rodof[r]))
        end
      end
    end
    w('  </g>')
  end
  if thr_col then
    -- the number of pattern threads laid together on each row (grid-threads)
    local xt = padL + gridW + (show_rods and 34 or 6)
    w('  <g font-family="sans-serif" font-size="8" fill="#8A2B0E" text-anchor="start">')
    for r = 0, nr - 1 do
      local mth = last_pick_threads(Lc, r)
      if mth > 1 then
        if rot == 0 then
          w(label(xt, padT + (nr - 1 - r + 0.72) * cy_h, "x" .. mth))
        else
          w(label(xt + 8, padT + (nr - 1 - r + 0.5) * cy_h, "x" .. mth))
        end
      end
    end
    w('  </g>')
  end
  if rot ~= 0 then w('  </g>') end
  if thr_col then
    w(string.format('  <text x="%d" y="%.2f" font-family="sans-serif" font-size="9" fill="#8A2B0E">x2, x3: lay 2 or 3 pattern threads together in the shed of that row</text>',
      titleX, legY + 26))
  end

  -- Yarn colour swatch legend at bottom
  local ly_leg = legY
  local lx_leg = titleX
  local ghex = rgbhex(colours[1] or {0, 0, 0})
  w(string.format('  <rect x="%d" y="%.2f" width="12" height="12" fill="%s" stroke="#333333" stroke-width="0.6"/>',
    lx_leg, ly_leg, ghex))
  w(string.format('  <text x="%d" y="%.2f" font-family="sans-serif" font-size="10" fill="#222222">Ground (%s)</text>',
    lx_leg + 16, ly_leg + 10, ghex))
  lx_leg = lx_leg + 115
  for y, ci in ipairs(reps) do
    local hx = rgbhex(colours[ci] or {1, 1, 1})
    w(string.format('  <rect x="%d" y="%.2f" width="12" height="12" fill="%s" stroke="#333333" stroke-width="0.6"/>',
      lx_leg, ly_leg, hx))
    w(string.format('  <text x="%d" y="%.2f" font-family="sans-serif" font-size="10" fill="#222222">Y%d %s (%d)</text>',
      lx_leg + 16, ly_leg + 10, y, hx, counts[y] or 0))
    lx_leg = lx_leg + 128
  end
  w('</svg>')

  local f = io.open(path, "wb")
  if not f then
    tex.error("librocade: cannot write the SVG chart file " .. path)
    return
  end
  f:write(table.concat(out, "\n"), "\n")
  f:close()
  M.lastchartsvg = {width = svgW, height = svgH, cols = nc, rows = nr, file = path, rotate = rot}
  texio.write_nl("log", string.format("librocade: wrote %s (%dx%d grid drafting chart SVG)", path, nc, nr))
end

-- 2. Native Compressed PNG exporter (\lipng) using LuaTeX's built-in zlib
local crc_table
local function crc32(s)
  if not crc_table then
    crc_table = {}
    for n = 0, 255 do
      local c = n
      for _ = 1, 8 do
        if (c & 1) ~= 0 then c = 0xedb88320 ~ (c >> 1) else c = c >> 1 end
      end
      crc_table[n] = c
    end
  end
  local c = 0xffffffff
  for i = 1, #s do
    c = crc_table[(c ~ s:byte(i)) & 0xff] ~ (c >> 8)
  end
  return (c ~ 0xffffffff) & 0xffffffff
end

local function u32be(n)
  return string.char((n >> 24) & 0xff, (n >> 16) & 0xff, (n >> 8) & 0xff, n & 0xff)
end

local function png_chunk(ctype, data)
  return u32be(#data) .. ctype .. data .. u32be(crc32(ctype .. data))
end

function M.png(path, o)
  if exportblocked("PNG") then return end
  o = o or {}
  local Lc = M.last
  if not Lc or not Lc.endcolour then
    texio.write_nl("term and log", "Package librocade Warning: \\lipng: no woven cloth yet; nothing written")
    return
  end
  if not zlib or not zlib.compress then
    tex.error("librocade: \\lipng needs zlib in LuaTeX")
    return
  end
  local nc, nr = Lc.nc, Lc.nr
  local b = Lc.b or 2
  local aspect = Lc.aspect or 1
  local pinzi = (Lc.lattice == "pinzi")
  local back = (Lc.side == "back")
  local axis = Lc.axis or "h"
  local gaxis = Lc.gaxis or axis
  local hasstripe = Lc.hasstripe or function() return false end
  local scale = max(2, floor((tonumber(o.scale) or 8) + 0.5))
  local show_threads = (o.threads ~= false)
  local contrast = Lc.contrast or 1

  local Py = scale
  local Px = max(2, floor(scale * aspect + 0.5))
  local W = nc * Px
  local H = nr * Py
  local g0 = Lc.colours[1] or {0.1, 0.1, 0.15}
  local s_char = string.char
  local function rgb3(c)
    return s_char(floor(clamp(c[1]) * 255 + 0.5),
                  floor(clamp(c[2]) * 255 + 0.5),
                  floor(clamp(c[3]) * 255 + 0.5))
  end
  -- Row-major array of 3-byte pixel strings (eliminates 5M-entry integer table & unpack!)
  local bg3 = rgb3(g0)
  local rows_px = {}
  for sy = 0, H - 1 do
    local row = {}
    for sx = 0, W - 1 do row[sx + 1] = bg3 end
    rows_px[sy] = row
  end

  local function fill_rect_px(x0, y0, x1, y1, rgb)
    local xa, xb = max(0, floor(x0)), min(W - 1, floor(x1))
    local ya, yb = max(0, floor(y0)), min(H - 1, floor(y1))
    if xa > xb or ya > yb then return end
    local px3 = rgb3(rgb)
    if back then
      local sxa, sxb = W - xb, W - xa
      for y = ya, yb do
        local row = rows_px[H - 1 - y]
        for sx = sxa, sxb do row[sx] = px3 end
      end
    else
      local sxa, sxb = xa + 1, xb + 1
      for y = ya, yb do
        local row = rows_px[H - 1 - y]
        for sx = sxa, sxb do row[sx] = px3 end
      end
    end
  end

  local coltone = Lc.coltone or {}
  local rowtone = Lc.rowtone or {}
  local light = Lc.light or {}
  local colours = Lc.colours
  local gground = Lc.gground or {}
  local dyes = Lc.dye or {}
  local runs = Lc.runs or {}
  local is_matte = (Lc.finish ~= "glossy" and Lc.finish ~= "classic")
  local twistS = ((Lc.twist or "S") == "Z") and 1 or -1
  local sin = math.sin
  local pi = math.pi

  for c = 0, nc - 1 do
    local ctone = coltone[c] or 1
    for r = 0, nr - 1 do
      local idx = c * nr + r
      local gi = dyes[idx] or gground[idx] or 1
      -- (with grains the ground around them is not darkened as under a float)
      local lf = Lc.grainmode and 1 or (light[idx] or 1)
      local col = colours[gi] or g0
      local is_stripe = hasstripe(c, r)
      local use_horiz = (gaxis == "h" and not is_stripe)
      local tone = use_horiz and (rowtone[r] or 1) or ctone
      local base = {col[1] * tone * lf, col[2] * tone * lf, col[3] * tone * lf}
      local gapAmt = is_matte and (use_horiz and 0.28 or 0.18) or 0.40
      local gapc = show_threads and ydark(base, gapAmt * contrast) or base
      local x0, y0 = c * Px, r * Py
      fill_rect_px(x0, y0, x0 + Px - 1, y0 + Py - 1, gapc)
      if show_threads then
        local tx = Px / b
        local ty = Py / b
        if use_horiz then
          local dark = lum(base) < 0.12
          local ribc = ylight(base, (dark and (is_matte and 0.08 or 0.10) or (is_matte and 0.03 or 0.05)) * contrast)
          local ehi = ylight(base, (dark and (is_matte and 0.15 or 0.20) or (is_matte and 0.09 or 0.15)) * contrast)
          for i = 0, b - 1 do
            local by0 = y0 + i * ty + 0.10 * ty
            local by1 = y0 + (i + 1) * ty - 0.14 * ty
            fill_rect_px(x0, by0, x0 + Px - 1, by1, ribc)
            local q = r * b + i
            for j = 0, b - 1 do
              if ((q + c * b + j + (back and 1 or 0)) % 2) == 0 then
                local bx0 = x0 + j * tx
                local bx1 = x0 + (j + 1) * tx - 0.1 * tx
                local yh = by0 + max(0, (by1 - by0) * 0.55)
                fill_rect_px(bx0, yh, bx1, by1, ehi)
              end
            end
          end
        else
          for j = 0, b - 1 do
            local ec = Lc.endcolour(c, j, r)
            local eb = {ec[1] * ctone * lf, ec[2] * ctone * lf, ec[3] * ctone * lf}
            local ehi = ylight(eb, 0.14 * contrast)
            for i = 0, b - 1 do
              local q = r * b + i
              if ((q + c * b + j + (back and 1 or 0)) % 2) == 0 then
                local bx0 = x0 + j * tx + 0.1 * tx
                local bx1 = x0 + (j + 1) * tx - 0.15 * tx
                local by0 = y0 + i * ty - 0.2 * ty
                local by1 = y0 + (i + 1) * ty + 0.2 * ty
                fill_rect_px(bx0, by0, bx1, by1, eb)
                fill_rect_px(bx0, by0 + 0.25 * ty, bx0 + max(0, (bx1 - bx0) * 0.35), by1 - 0.25 * ty, ehi)
              end
            end
          end
        end
      end
    end
  end

  -- Analytical shaded yarn rasterizer: smooth cosine-cylinder profile + subtle
  -- helical ply twist + directional end-tuck + interior & joint tie-down specks
  local function shade_yarn_px(base, u_across, u_along, span_px, thick_px, tw_sign)
    -- Cross-yarn cosine cylinder (lit from top-left): v in [-1, 1]
    local v = 2 * u_across - 1
    local cyl = sqrt(max(0.08, 1 - 0.82 * v * v))
    local dir_lit = 0.55 + 0.45 * (0.70 * cyl + 0.42 * v)
    -- Gentle longitudinal arch tuck near both ends (stronger at leeward right/bottom end)
    local edge_l = min(1, (u_along * span_px) / max(1.5, 0.28 * thick_px))
    local edge_r = min(1, ((1 - u_along) * span_px) / max(1.8, 0.36 * thick_px))
    local arch = (0.86 + 0.14 * edge_l) * (0.76 + 0.24 * edge_r)
    -- Subtle sinusoidal ply twist wave
    local phase = (u_along * span_px + tw_sign * 0.5 * u_across * thick_px) / max(1.5, 0.45 * thick_px)
    local tw = 1 + 0.055 * contrast * sin(2 * pi * phase)
    local f = dir_lit * arch * tw
    if f < 1 then
      return ydark(base, (1 - f) * 0.82 * contrast)
    else
      return ylight(base, (f - 1) * (is_matte and 0.65 or 1.25) * contrast)
    end
  end

  local speck = Lc.tiespeck or 0.12
  for _, run in ipairs(runs) do
    local c0 = colours[run.ci] or {0.9, 0.8, 0.6}
    local tone = (axis == "h") and (rowtone[run.fixed] or 1) or (coltone[run.fixed] or 1)
    local base = {c0[1] * tone, c0[2] * tone, c0[3] * tone}
    local len = run.b - run.a + 1
    local off = (pinzi and axis == "h") and (0.5 * (run.fixed % 2)) or 0
    local k1 = run.b + 1
    local nexti = (axis == "h") and (k1 * nr + run.fixed) or (run.fixed * nr + k1)
    local nci = (k1 < ((axis == "h") and nc or nr)) and Lc.grid[nexti] or nil
    local joint = nci ~= nil and not Lc.isground[nci] and speck > 0
    if axis == "h" then
      local x0 = floor((run.a + off) * Px)
      local x1 = floor((run.a + off + len) * Px) - 1
      local y0 = floor(run.fixed * Py)
      local y1 = floor((run.fixed + 1) * Py) - 1
      local xa, xb = max(0, x0), min(W - 1, x1)
      local ya, yb = max(0, y0), min(H - 1, y1)
      local span_px = max(1, x1 - x0 + 1)
      local hb = max(1, y1 - y0 + 1)
      local mth = last_row_threads(Lc, run.fixed)
      if mth > 1 and hb < 3 * mth then mth = 1 end
      if Lc.grainmode and show_threads and hb >= 4 and mth == 1 and xa <= xb and ya <= yb then
        -- the grains of the woven look (version 3.5), as in the PDF: a
        -- rounded grain between two binding points, the ground showing
        -- around it
        local cov = Lc.graincover or {0.84, 0.86}
        local gap = (1 - cov[1]) * Px
        local hc = cov[2] * hb
        local cy = y0 + 0.5 * hb
        local rr = (Lc.grainround or 0.45) * hc
        local pins = {(run.a + off) * Px}
        for _, t in ipairs(run.ties) do
          local shift = pinzi and ((run.fixed % 2) * floor(b / 2)) or 0
          local g0 = t * b + shift
          local q = run.fixed * b + floor(b / 2)
          local j = (b == 1) and 0 or ((q + g0 + (back and 1 or 0)) % 2)
          local g = min(nc * b - 1, g0 + j)
          pins[#pins + 1] = (g + 0.5) * (Px / b)
        end
        pins[#pins + 1] = (run.a + off + len) * Px
        for gi = 1, #pins - 1 do
          local ga, gb = pins[gi] + 0.5 * gap, pins[gi + 1] - 0.5 * gap
          if gb - ga < 0.25 * Px then
            local mid = 0.5 * (pins[gi] + pins[gi + 1]); ga, gb = mid - 0.125 * Px, mid + 0.125 * Px
          end
          local cx, hw = 0.5 * (ga + gb), 0.5 * (gb - ga)
          local r = min(rr, hw, 0.5 * hc)
          for y = max(ya, floor(cy - 0.5 * hc)), min(yb, floor(cy + 0.5 * hc)) do
            local row = rows_px[H - 1 - y]
            local dy = max(0, abs(y + 0.5 - cy) - (0.5 * hc - r))
            local u_acr = (y + 0.5 - (cy - 0.5 * hc)) / hc
            for x = max(xa, floor(ga)), min(xb, floor(gb)) do
              local dx = max(0, abs(x + 0.5 - cx) - (hw - r))
              if dx * dx + dy * dy <= r * r then
                local u_alg = (x + 0.5 - ga) / max(1, gb - ga)
                row[back and (W - x) or (x + 1)] = rgb3(shade_yarn_px(base, u_acr, u_alg, gb - ga, hc, -twistS))
              end
            end
          end
        end
      elseif show_threads and hb >= 3 and xa <= xb and ya <= yb then
        local sub_h = hb / mth
        for y = ya, yb do
          local row = rows_px[H - 1 - y]
          local ry = (y - y0 + 0.5) / sub_h
          local u_acr = ry - floor(ry)
          for x = xa, xb do
            local u_alg = (x - x0 + 0.5) / span_px
            local px3 = rgb3(shade_yarn_px(base, u_acr, u_alg, span_px, sub_h, -twistS))
            row[back and (W - x) or (x + 1)] = px3
          end
        end
        for _, t in ipairs(run.ties) do
          local shift = pinzi and ((run.fixed % 2) * floor(b / 2)) or 0
          local g0 = t * b + shift
          local q = run.fixed * b + floor(b / 2)
          local j = (b == 1) and 0 or ((q + g0 + (back and 1 or 0)) % 2)
          local g = min(nc * b - 1, g0 + j)
          local xc = (g + 0.5) * (Px / b)
          local bc = Lc.endcolour(t, j, run.fixed)
          local sw = min(speck * Px, 0.9 * Px / b)
          local ym = (y1 - y0) * 0.19
          if sw > 0 then fill_rect_px(xc - 0.5 * sw, y0 + ym, xc + 0.5 * sw - 1, y1 - ym, ydark(bc, 0.12 * contrast)) end
        end
        if joint then
          local xj = (run.a + off + len) * Px
          local bc = Lc.endcolour(min(nc - 1, k1), 0, run.fixed)
          local sw = max(1, speck * Px)
          local ym = (y1 - y0) * 0.19
          fill_rect_px(xj - 0.5 * sw, y0 + ym, xj + 0.5 * sw - 1, y1 - ym, ydark(bc, 0.12 * contrast))
        end
      else
        fill_rect_px(x0, y0, x1, y1, base)
      end
    else
      local x0 = floor(run.fixed * Px)
      local x1 = floor((run.fixed + 1) * Px) - 1
      local y0 = floor(run.a * Py)
      local y1 = floor((run.a + len) * Py) - 1
      local xa, xb = max(0, x0), min(W - 1, x1)
      local ya, yb = max(0, y0), min(H - 1, y1)
      local wb = max(1, x1 - x0 + 1)
      local span_px = max(1, y1 - y0 + 1)
      local mth = last_row_threads(Lc, run.fixed)
      if mth > 1 and wb < 3 * mth then mth = 1 end
      if show_threads and wb >= 3 and xa <= xb and ya <= yb then
        local sub_w = wb / mth
        for y = ya, yb do
          local row = rows_px[H - 1 - y]
          local u_alg = (y - y0 + 0.5) / span_px
          for x = xa, xb do
            local rx = (x - x0 + 0.5) / sub_w
            local u_acr = 1 - (rx - floor(rx))   -- sun from left (lx < 0)
            local px3 = rgb3(shade_yarn_px(base, u_acr, u_alg, span_px, sub_w, twistS))
            row[back and (W - x) or (x + 1)] = px3
          end
        end
        for _, t in ipairs(run.ties) do
          local q = t * b + floor(b / 2)
          local j = (b == 1) and 0 or ((q + run.fixed * b + (back and 1 or 0)) % 2)
          local yc_t = (t * b + j + 0.5) * (Py / b)
          local sw = min(speck * Py, 0.9 * Py / b)
          local xm = (x1 - x0) * 0.19
          if sw > 0 then fill_rect_px(x0 + xm, yc_t - 0.5 * sw, x1 - xm, yc_t + 0.5 * sw - 1, ydark(Lc.weft or {0, 0, 0}, 0.12 * contrast)) end
        end
        if joint then
          local yj = (run.a + len) * Py
          local sw = max(1, speck * Py)
          local xm = (x1 - x0) * 0.19
          fill_rect_px(x0 + xm, yj - 0.5 * sw, x1 - xm, yj + 0.5 * sw - 1, ydark(Lc.weft or {0, 0, 0}, 0.12 * contrast))
        end
      else
        fill_rect_px(x0, y0, x1, y1, base)
      end
    end
  end

  local raw = {}
  for sy = 0, H - 1 do
    raw[sy + 1] = "\0" .. table.concat(rows_px[sy])
  end
  local compressed = zlib.compress(table.concat(raw), 6)
  local ihdr = u32be(W) .. u32be(H) .. string.char(8, 2, 0, 0, 0)
  local png = "\137PNG\r\n\26\n"
    .. png_chunk("IHDR", ihdr)
    .. png_chunk("IDAT", compressed)
    .. png_chunk("IEND", "")

  local f = io.open(path, "wb")
  if not f then
    tex.error("librocade: cannot write the PNG file " .. path)
    return
  end
  f:write(png)
  f:close()
  M.lastpng = {width = W, height = H, file = path}
  texio.write_nl("log", string.format("librocade: wrote %s (%dx%d px native PNG, %d bytes)", path, W, H, #png))
end

------------------------------------------------------------------------
-- Loom-side tools (version 3.4.1): printable design paper, the weaving
-- booklet and the symmetry report. Their pictures are literals drawn at
-- the origin of a LaTeX picture whose unit is 1bp; TeX sets the labels.
------------------------------------------------------------------------
M._lits = {}
-- what these tools typeset is read with @ as a letter, so that the
-- package's own macros can be used
local function sprint(str)
  local ct = luatexbase and luatexbase.registernumber and luatexbase.registernumber("catcodetable@atletter")
  if ct then tex.sprint(ct, str) else tex.sprint(str) end
end
local function hexlabel(c, hex) return "\\#" .. (hex or rgbhex(c)):gsub("^#", "") end
local function bp(s)
  -- a length as TeX gives it ("12.0pt") in big points
  local v, u = tostring(s):match("^%s*([%-%d%.]+)%s*(%a*)")
  v = tonumber(v) or 0
  if u == "pt" or u == "" then return v * 72 / 72.27 end
  if u == "bp" then return v end
  if u == "mm" then return v * 72 / 25.4 end
  if u == "cm" then return v * 72 / 2.54 end
  if u == "in" then return v * 72 end
  return v
end
local function n2(x) return string.format("%.2f", x) end
function M.lit(id)
  local n = node.new("whatsit", "pdf_literal")
  n.mode = 0
  n.data = M._lits[id] or ""
  M._lits[id] = nil
  node.write(n)
end
local function picture(w, h, lit, labels)
  M._lits[#M._lits + 1] = "q " .. lit .. " Q"
  local id = #M._lits
  local t = {"\\begingroup\\setlength\\unitlength{1bp}\\begin{picture}(", n2(w), ",", n2(h), ")",
             "\\put(0,0){\\directlua{librocade.lit(", id, ")}}"}
  for _, l in ipairs(labels or {}) do t[#t + 1] = l end
  t[#t + 1] = "\\end{picture}\\endgroup"
  return table.concat(t)
end
local function label(x, y, s, pos)
  return "\\put(" .. n2(x) .. "," .. n2(y) .. "){\\makebox(0,0)[" .. (pos or "c")
    .. "]{\\fontsize{5.5}{6}\\selectfont " .. s .. "}}"
end

local LS = {
  en = {pinzi = "Brick paper (pinzi lattice)", square = "Squared paper (square lattice)",
        cloth = "%d by %d %s", bricks = "bricks", stitches = "stitches",
        cellsize = "cell %s by %s mm", page = "page %d of %d: columns %d to %d, rows %d to %d",
        fromend = "rows counted from the weaver's end (row 1 at the bottom)",
        row = "Row", ground = "ground", offset = "shifted half a brick",
        threads = "%d threads together", plain = "ground only",
        same = "as row %d", rod = "rod %d", legend = "Yarns",
        groundyarn = "Ground", fromleft = "counted from the left edge",
        fromright = "counted from the right edge", inends = "counts in warp ends",
        incells = "counts in %s", booklet = "Weaving booklet",
        size = "%d %s across, %d rows", ticks = "tick each row when it is woven",
        mirror = "mirror (left and right)", flip = "top and bottom", point = "half turn",
        holds = "holds", fails = "does not hold", axis = "axis %s",
        through = "through the middle of column %d", between = "between columns %d and %d",
        rowaxis = "through row %d", rowsbetween = "between rows %d and %d",
        differ = "%d cells differ from their image", cells = "cells that differ",
        symtitle = "Symmetry of %s", lastcloth = "the last woven cloth",
        sep = "; ", stop = ".", colon = ": ", lp = " (", rp = ")", column = "column",
        byshape = "shapes only; colours are not compared",
        -- the booklet turned a quarter turn: a column is one pass of the weft
        csize = "%d columns (one pass each), %d %s in each column",
        cpinzi = "brick paper turned a quarter turn", csquare = "squared paper turned a quarter turn",
        cfromend = "columns counted from the weaver's end (column 1 on the left)",
        fromtop = "counted from the top", frombottom = "counted from the bottom",
        cticks = "tick each column when it is woven", coffset = "shifted half a brick down",
        csame = "as column %d",
        cpage = "page %d of %d: columns %d to %d, cells %d to %d from the top",
        -- before you weave
        prep = "Before you weave",
        prepstrips = "It is wider than the loom: weave it in %d strips of %.1f cm and sew them together.",
        prepcloth = "The cloth is %d %s wide and %d passes long, about %s by %s cm.",
        prepwarp = "The warp: %d ends, %d for each %s, %s mm apart.",
        prepwarpcol = "Colours of the warp, in order from %s:",
        prepleft = "the left edge of the cloth", preptop = "the edge at the top of the columns",
        prepweft = "The ground weft:", prepyarns = "The pattern yarns:",
        prepyarn = "%d %s, on the face about %s; to prepare about %s",
        prepnote = "To prepare: the length on the face times %s (the setting yarn allowance), for the back, "
          .. "the turns and the ends. Agree the factor with the weaver after a test piece.",
        preploom = "On the loom the cloth is about %s by %s cm: %s\\,\\%% longer for take-up along the warp "
          .. "and %s\\,\\%% wider for draw-in across it (the settings take-up and draw-in; agree them with "
          .. "the weaver).",
        prepwind = "Warp to wind: %d ends of about %s each, with %s for the ends of the loom; %s in all.",
        prepgweft = "about %s for %d picks across the loom.",
        preppicks = "The picks: %d of ground and %d of pattern; at most %d bobbin passes in one pick; "
          .. "%d pattern rods (distinct sheds).",
        prepfloat = "The longest float on the face covers %d %s, about %s mm.",
        prepcheck = "To check before weaving:",
        prepwfloat = "floats up to %s mm long can snag in use; a smaller max float binds them more often",
        prepwrods = "%d pattern rods are many to store; a design with more repeats needs fewer",
        prepwpass = "one pick needs %d bobbin passes, which is slow to weave",
        prepwnone = "no long floats, and the rods and bobbin passes are within the usual range.",
        provh = "Where the motifs come from:",
        provnote = "The motifs are interpretations on a stitch grid; none copies a particular cloth.",
        provguid = "guidance: %s", provby = "by %s", provnone = "not recorded",
        provfrom = "after %s",
        brick1 = "brick", stitch1 = "stitch"},
  zh = {pinzi = "品字格纸", square = "田字格纸", cloth = "%d × %d %s", bricks = "块砖", stitches = "格",
        cellsize = "每格 %s × %s 毫米", page = "第 %d 页，共 %d 页：第 %d–%d 列，第 %d–%d 行",
        fromend = "行从织者一端数起（第 1 行在最下面）",
        row = "行", ground = "地", offset = "错开半块砖", threads = "%d 根线并织",
        plain = "只织地", same = "同第 %d 行", rod = "第 %d 杆", legend = "纱线",
        groundyarn = "地色", fromleft = "从左边数起", fromright = "从右边数起",
        inends = "以经纱根数计", incells = "以%s计", booklet = "织造手册",
        size = "宽 %d %s，共 %d 行", ticks = "每织完一行，在方框内打勾",
        mirror = "左右对称", flip = "上下对称", point = "中心对称（转半圈）",
        holds = "成立", fails = "不成立", axis = "对称轴%s",
        through = "穿过第 %d 列的中间", between = "在第 %d 列与第 %d 列之间",
        rowaxis = "穿过第 %d 行", rowsbetween = "在第 %d 行与第 %d 行之间",
        differ = "%d 个格子与其对称像不同", cells = "不同的格子",
        symtitle = "%s 的对称性", lastcloth = "最近织成的织物",
        sep = "；", stop = "。", colon = "：", lp = "（", rp = "）", column = "列",
        byshape = "只比较形状，不比较颜色",
        csize = "共 %d 列（每列一纬），每列 %d %s", cpinzi = "转了四分之一圈的品字格纸",
        csquare = "转了四分之一圈的田字格纸",
        cfromend = "列从织者一端数起（第 1 列在最左边）",
        fromtop = "从上往下数", frombottom = "从下往上数",
        cticks = "每织完一列，在方框内打勾", coffset = "向下错开半块砖", csame = "同第 %d 列",
        cpage = "第 %d 页，共 %d 页：第 %d–%d 列，自上而下第 %d–%d 格",
        prep = "织造之前",
        prepstrips = "织物比织机宽：分成 %d 幅、每幅 %.1f 厘米织造后缝合。",
        prepcloth = "织物宽 %d %s，长 %d 纬，约 %s × %s 厘米。",
        prepwarp = "经纱：%d 根，每%s %d 根，相距 %s 毫米。",
        prepwarpcol = "经纱的颜色顺序，从%s起：",
        prepleft = "织物的左边", preptop = "挑花图上方的那一边",
        prepweft = "地纬：", prepyarns = "花纬纱线：",
        prepyarn = "%d %s，正面约 %s，需备约 %s",
        prepnote = "需备长度为正面长度乘以 %s（设置项 yarn allowance），用于背面、转折与线头。"
          .. "请在试织一小块后与织者商定这个系数。",
        preploom = "织机上的布约为 %s × %s 厘米：经向因织缩长 %s\\,\\%%，纬向因幅缩宽 %s\\,\\%%"
          .. "（设置项 take-up 与 draw-in，请与织者商定）。",
        prepwind = "整经：%d 根，每根约 %s，含织机两端的余量 %s；共约 %s。",
        prepgweft = "%d 纬，每纬横贯织机，共约 %s。",
        preppicks = "纬数：地纬 %d 纬，花纬 %d 纬；一纬中最多 %d 次换梭；挑花杆 %d 根（不同的梭口）。",
        prepfloat = "正面最长的浮线跨 %d %s，约 %s 毫米。",
        prepcheck = "织造前请检查：",
        prepwfloat = "浮线长达 %s 毫米，使用时容易勾丝；减小 max float 可以多加固结点",
        prepwrods = "需要 %d 根挑花杆，较难保存；重复较多的图案所需的杆较少",
        prepwpass = "一纬需要换梭 %d 次，织得较慢",
        prepwnone = "没有过长的浮线，挑花杆与换梭次数都在常见范围内。",
        provh = "纹样的来源：",
        provnote = "这些纹样是在针格上的诠释，并不复制任何一块织物。",
        provguid = "指导：%s", provby = "绘制者：%s", provnone = "未记录",
        provfrom = "依据：%s",
        brick1 = "块砖", stitch1 = "格"},
}
local function ls(lang) return LS[lang] or LS.en end

-- the outline of cell (i, r) of a chart with row 0 at the bottom: x0, x1
-- in cells along the row, from the left edge (offset rows of bricks start
-- half a cell to the right)
local function cellx(i, r, pinzi) local o = (pinzi and r % 2 == 1) and 0.5 or 0; return i + o, i + o + 1 end

-- the grid lines of a block of cells, with counting lines every ten
local function gridlines(cols0, ncols, rows0, nrows, pinzi, cw, ch, ox, oy, count)
  local thin, blue = {}, {}
  local W = (ncols + (pinzi and 0.5 or 0)) * cw
  for k = 0, nrows do
    local y = oy + k * ch
    local t = ((rows0 + k) % count == 0) and blue or thin
    t[#t + 1] = n2(ox) .. " " .. n2(y) .. " m " .. n2(ox + W) .. " " .. n2(y) .. " l"
  end
  for k = 0, nrows - 1 do
    local r = rows0 + k
    local o = (pinzi and r % 2 == 1) and 0.5 or 0
    local y0, y1 = oy + k * ch, oy + (k + 1) * ch
    for j = 0, ncols do
      local c = cols0 + j
      local x = ox + (j + o) * cw
      if not (o > 0 and j == ncols + 1) then
        thin[#thin + 1] = n2(x) .. " " .. n2(y0) .. " m " .. n2(x) .. " " .. n2(y1) .. " l"
      end
    end
  end
  -- counting lines across the rows, straight, at the edges of the bricks
  -- of the even rows
  for j = 0, ncols do
    if (cols0 + j) % count == 0 then
      local x = ox + j * cw
      blue[#blue + 1] = n2(x) .. " " .. n2(oy) .. " m " .. n2(x) .. " " .. n2(oy + nrows * ch) .. " l"
    end
  end
  return "q 0.25 w 0.62 G " .. table.concat(thin, " ") .. " S Q q 0.7 w 0.15 0.35 0.85 RG "
    .. table.concat(blue, " ") .. " S Q"
end

-- the numbers along the bottom and the left edge, every ten
local function gridlabels(cols0, ncols, rows0, nrows, cw, ch, ox, oy, count)
  local L = {}
  for j = 1, ncols do
    local c = cols0 + j
    if c % count == 0 or c == 1 then L[#L + 1] = label(ox + (j - 0.5) * cw, oy - 5, tostring(c)) end
  end
  for k = 1, nrows do
    local r = rows0 + k
    if r % count == 0 or r == 1 then L[#L + 1] = label(ox - 3, oy + (k - 0.5) * ch, tostring(r), "r") end
  end
  return L
end

-- blocks of a grid of cols by rows cells that fit a page of w by h bp,
-- rows from the weaver's end first
local function pageblocks(cols, rows, cw, ch, pinzi, w, h, mx, my, count)
  local pc = max(1, floor((w - mx - (pinzi and 0.5 or 0) * cw - 2) / cw))
  local pr = max(1, floor((h - my - 2) / ch))
  -- pages are cut at a counting line, so that they join up on the table,
  -- or halfway between two if that would leave too much of a page empty
  count = count or 10
  local function cut(n, total)
    if n >= total or n < count then return n end
    local m = n - n % count
    if m < 0.8 * n and count % 2 == 0 then m = n - n % (count // 2) end
    return m
  end
  pc, pr = cut(pc, cols), cut(pr, rows)
  local B = {}
  for r0 = 0, rows - 1, pr do
    for c0 = 0, cols - 1, pc do
      B[#B + 1] = {c0 = c0, nc = min(pc, cols - c0), r0 = r0, nr = min(pr, rows - r0)}
    end
  end
  return B
end

-- the runs of a row, counted from the left (or the right) edge: a list of
-- {y = yarn (0 for the ground), n = cells}, and a key for comparing rows
local function rowruns(nc, at, fromright)
  local runs, key = {}, {}
  local c0, c1, step = 0, nc - 1, 1
  if fromright then c0, c1, step = nc - 1, 0, -1 end
  for c = c0, c1, step do
    local y = at(c)
    key[#key + 1] = y
    local last = runs[#runs]
    if last and last.y == y then last.n = last.n + 1 else runs[#runs + 1] = {y = y, n = 1} end
  end
  return runs, table.concat(key, ",")
end
M.testing.rowruns = rowruns
M.testing.pageblocks = pageblocks

-- \lipaper: blank design paper
-- The layout of design paper: the size of a cell, the pages, and whether
-- the paper is turned to landscape. Cells shrink from <cell> down to
-- <mincell> to bring the whole paper onto one page; paper that does not fit
-- even then is cut over pages at <cell>. With <canturn> (a page of its own
-- is possible) and orientation auto, the paper is turned when that needs
-- fewer pages, or as many pages with larger cells.
local function paperplan(o, cols, rows, pinzi, aspect, count)
  local cw0 = bp(o.cell)
  local cwmin = min(cw0, bp(o.mincell or "4mm"))
  local mx, my, head = 16, 10, 30
  local function plan(W, H)
    H = H - head
    local fit = min((W - mx - 2) / (cols + (pinzi and 0.5 or 0)), aspect * (H - my - 2) / rows)
    local cw = cw0
    if fit < cw0 and fit >= cwmin then cw = 0.9999 * fit end
    return {cw = cw, W = W, H = H, B = pageblocks(cols, rows, cw, cw / aspect, pinzi, W, H, mx, my, count)}
  end
  local P = plan(bp(o.width), bp(o.height))
  local orient = o.orientation or "auto"
  if o.canturn == "true" and orient ~= "portrait" then
    local L = plan(bp(o.height), bp(o.textwidth or o.width))
    if orient == "landscape" or #L.B < #P.B or (#L.B == #P.B and L.cw > P.cw * 1.0001) then
      L.landscape = true
      P = L
    end
  end
  return P
end
M.testing.paperplan = paperplan

-- \lipaper: blank design paper
function M.paper(o)
  local lang = o.lang or M.lang
  local T = ls(lang)
  local pinzi = (o.lattice == "pinzi")
  local Lc = M.last
  local cols = tonumber(o.cols) or ((Lc and Lc.nc) or 40)
  local rows = tonumber(o.rows) or ((Lc and Lc.nr) or 60)
  local aspect = pinzi and (tonumber(o.aspect) or 2) or 1
  local count = max(1, tonumber(o.count) or 10)
  local P = paperplan(o, cols, rows, pinzi, aspect, count)
  if o.orientation == "landscape" and not P.landscape then
    texio.write_nl("term and log", "Package librocade Warning: \\lipaper: paper orientation=landscape "
      .. "needs the paper on pages of its own, outside a box; the paper is drawn upright")
  end
  local cw = P.cw
  local ch = cw / aspect
  local B = P.B
  local mx, my = 16, 10
  local unit = pinzi and T.bricks or T.stitches
  local mm = function(x) return string.format("%.1f", x * 25.4 / 72) end
  if P.landscape then sprint("\\begin{landscape}") end
  for k, b in ipairs(B) do
    if k > 1 then sprint("\\clearpage") end
    sprint("\\noindent{\\small\\textbf{" .. (pinzi and T.pinzi or T.square) .. "}\\quad "
      .. string.format(T.cloth, cols, rows, unit) .. "\\quad "
      .. string.format(T.cellsize, mm(cw), mm(ch)) .. "\\par\\noindent "
      .. string.format(T.page, k, #B, b.c0 + 1, b.c0 + b.nc, b.r0 + 1, b.r0 + b.nr)
      .. "\\quad " .. T.fromend .. "}\\par\\nointerlineskip\\vspace{4pt}\\noindent ")
    local lit = gridlines(b.c0, b.nc, b.r0, b.nr, pinzi, cw, ch, mx, my, count)
    local w = mx + (b.nc + (pinzi and 0.5 or 0)) * cw + 2
    local hgt = my + b.nr * ch + 2
    sprint(picture(w, hgt, lit, gridlabels(b.c0, b.nc, b.r0, b.nr, cw, ch, mx, my, count)))
    sprint("\\par")
  end
  if P.landscape then sprint("\\end{landscape}") end
end

-- the symbols of yarns in black and white charts: drawn in a cell of w by
-- h bp at (x, y)
local function yarnsymbol(k, x, y, w, h)
  local cx, cy = x + w / 2, y + h / 2
  local s = 0.36 * min(w, h)
  local m = (k - 1) % 8 + 1
  if m == 1 then  -- filled square
    return "0 g " .. n2(x + 0.18 * w) .. " " .. n2(y + 0.18 * h) .. " " .. n2(0.64 * w) .. " " .. n2(0.64 * h) .. " re f"
  elseif m == 2 then  -- cross
    return "0 G " .. n2(cx - s) .. " " .. n2(cy - s) .. " m " .. n2(cx + s) .. " " .. n2(cy + s) .. " l "
      .. n2(cx - s) .. " " .. n2(cy + s) .. " m " .. n2(cx + s) .. " " .. n2(cy - s) .. " l S"
  elseif m == 3 then  -- dot
    local r = 0.8 * s
    local kk = 0.5523 * r
    return "0 g " .. n2(cx + r) .. " " .. n2(cy) .. " m "
      .. n2(cx + r) .. " " .. n2(cy + kk) .. " " .. n2(cx + kk) .. " " .. n2(cy + r) .. " " .. n2(cx) .. " " .. n2(cy + r) .. " c "
      .. n2(cx - kk) .. " " .. n2(cy + r) .. " " .. n2(cx - r) .. " " .. n2(cy + kk) .. " " .. n2(cx - r) .. " " .. n2(cy) .. " c "
      .. n2(cx - r) .. " " .. n2(cy - kk) .. " " .. n2(cx - kk) .. " " .. n2(cy - r) .. " " .. n2(cx) .. " " .. n2(cy - r) .. " c "
      .. n2(cx + kk) .. " " .. n2(cy - r) .. " " .. n2(cx + r) .. " " .. n2(cy - kk) .. " " .. n2(cx + r) .. " " .. n2(cy) .. " c f"
  elseif m == 4 then  -- slash
    return "0 G " .. n2(cx - s) .. " " .. n2(cy - s) .. " m " .. n2(cx + s) .. " " .. n2(cy + s) .. " l S"
  elseif m == 5 then  -- triangle
    return "0 g " .. n2(cx - s) .. " " .. n2(cy - 0.8 * s) .. " m " .. n2(cx + s) .. " " .. n2(cy - 0.8 * s)
      .. " l " .. n2(cx) .. " " .. n2(cy + 0.9 * s) .. " l h f"
  elseif m == 6 then  -- plus
    return "0 G " .. n2(cx - s) .. " " .. n2(cy) .. " m " .. n2(cx + s) .. " " .. n2(cy) .. " l "
      .. n2(cx) .. " " .. n2(cy - s) .. " m " .. n2(cx) .. " " .. n2(cy + s) .. " l S"
  elseif m == 7 then  -- diamond
    return "0 g " .. n2(cx) .. " " .. n2(cy - s) .. " m " .. n2(cx + s) .. " " .. n2(cy) .. " l "
      .. n2(cx) .. " " .. n2(cy + s) .. " l " .. n2(cx - s) .. " " .. n2(cy) .. " l h f"
  else  -- open square
    return "0 G " .. n2(cx - s) .. " " .. n2(cy - s) .. " " .. n2(2 * s) .. " " .. n2(2 * s) .. " re S"
  end
end
M.yarnsymbol = yarnsymbol

-- \libooklet: the weaving booklet of the last woven cloth
-- The parts of a weaving booklet for a woven grid Lc (M.last, or the small
-- example of the guide): colours, the tokens of yarns, the instruction of a
-- row, the instructions of a block of rows and the chart of a block. X may
-- give the pattern rods (rodof) and the threads of a pick (threads).
-- With o.direction = "columns" the booklet is turned a quarter turn
-- clockwise, as the artisans read it: a column of the chart is one pass
-- of the weft (a row of the cloth), column 1 (the weaver's end) on the
-- left; the cells of a column run from the top (the left edge of the
-- cloth) down, and the offset rows of bricks become columns shifted half
-- a brick down.
local function bookletkit(Lc, o, X)
  X = X or {}
  local K = {}
  local lang = o.lang or M.lang
  local T = ls(lang)
  K.T, K.lang = T, lang
  local pinzi = (Lc.lattice == "pinzi")
  local nc, nr = Lc.nc, Lc.nr
  local grid, isground, yarn, reps, colours = Lc.grid, Lc.isground, Lc.yarn or {}, Lc.reps or {}, Lc.colours
  local mono = (o.print == "mono")
  local fromright = (o.from == "right" or o.from == "bottom")
  local inends = (o.counts == "ends")
  local cols = (o.direction ~= "rows")
  local b = Lc.b or 2
  K.pinzi, K.mono, K.fromright, K.inends, K.b, K.cols = pinzi, mono, fromright, inends, b, cols
  K.nc, K.nr, K.reps, K.colours = nc, nr, reps, colours
  K.aspect = pinzi and (Lc.aspect or 2) or 1
  K.unit = pinzi and T.bricks or T.stitches
  local function yarnat(c, r)
    local ci = grid[c * nr + r]
    return (ci and not isground[ci]) and (yarn[ci] or 1) or 0
  end
  K.yarnat = yarnat
  local rodof = X.rodof or compute_rods(Lc)
  local threadsof = X.threads or function(r) return last_pick_threads(Lc, r) end
  -- colours for TeX: one per yarn and the ground
  function K.defs()
    local d = {"\\definecolor{LiBkGround}{HTML}{" .. rgbhex(colours[1] or {1, 1, 1}):gsub("#", "") .. "}"}
    for y, ci in ipairs(reps) do
      d[#d + 1] = "\\definecolor{LiBk" .. y .. "}{HTML}{" .. rgbhex(colours[ci] or {0, 0, 0}):gsub("#", "") .. "}"
    end
    return table.concat(d)
  end
  local function token(y)
    if y == 0 then return "\\li@bkground" end
    return mono and ("\\li@bkmono{" .. y .. "}") or ("\\li@bkcolour{" .. y .. "}")
  end
  K.token = token
  function K.count(n) return inends and (n * b) or n end
  -- the yarns, with their colours (and symbols in black and white)
  function K.legend()
    local leg = {"\\textbf{", T.legend, ":}\\quad ", token(0), "~", T.groundyarn, " (",
      hexlabel(colours[1] or {1, 1, 1}), ")"}
    for y, ci in ipairs(reps) do
      leg[#leg + 1] = "\\quad " .. token(y) .. "~" .. hexlabel(colours[ci] or {0, 0, 0})
    end
    if mono then
      for y = 1, #reps do
        local lit = "q 0.4 w " .. yarnsymbol(y, 0, 0, 7, 7) .. " Q"
        leg[#leg + 1] = "\\quad " .. y .. "\\,=\\," .. picture(7, 7, "q 0.3 w 0.6 G 0 0 7 7 re S Q " .. lit, {})
      end
    end
    return table.concat(leg)
  end
  -- the instruction of a row (a column of the turned chart): counted runs
  -- from the chosen edge
  local seen = {}
  function K.runs(r)
    return rowruns(nc, function(c) return yarnat(c, r) end, fromright)
  end
  local function instruction(r)
    local runs, k = K.runs(r)
    local notes = {}
    if pinzi and r % 2 == 1 then notes[#notes + 1] = cols and T.coffset or T.offset end
    local mth = threadsof(r)
    if mth > 1 then notes[#notes + 1] = string.format(T.threads, mth) end
    if rodof[r] then notes[#notes + 1] = string.format(T.rod, rodof[r]) end
    local body
    if #runs == 1 and runs[1].y == 0 then
      body = "\\textit{" .. T.plain .. "}"
    elseif seen[k] then
      body = "\\textit{" .. string.format(cols and T.csame or T.same, seen[k]) .. "}"
    else
      local t = {}
      for _, run in ipairs(runs) do t[#t + 1] = token(run.y) .. "\\," .. K.count(run.n) end
      body = table.concat(t, "\\hskip 0.5em plus 0.3em\\relax ")
      seen[k] = r + 1
    end
    return "\\li@bkrow{" .. (r + 1) .. "}{" .. table.concat(notes, T.sep) .. "}{" .. body .. "}"
  end
  local function plain(q)
    for c = 0, nc - 1 do if yarnat(c, q) ~= 0 then return false end end
    return true
  end
  -- the instructions of rows r0 to r1, in weaving order; rows with ground
  -- only, one after another, are given once
  function K.rows(r0, r1)
    local t = {"\\begin{li@bkrows}", cols and "\\li@bkcolumnstrue " or "\\li@bkcolumnsfalse "}
    local r = r0
    while r <= r1 do
      local q = r
      if plain(r) then
        while q + 1 <= r1 and plain(q + 1) do q = q + 1 end
      end
      if q > r then
        t[#t + 1] = "\\li@bkrow{" .. (r + 1) .. "--" .. (q + 1) .. "}{}{\\textit{" .. T.plain .. "}}"
        r = q + 1
      else
        t[#t + 1] = instruction(r)
        r = r + 1
      end
    end
    t[#t + 1] = "\\end{li@bkrows}"
    return table.concat(t)
  end
  -- the chart of a block of the cloth (columns c0.., rows r0..), cells cw
  -- long; labels every <every> cells (initially at the counting lines)
  function K.chart(blk, cw, every)
    local ch = cw / K.aspect
    local mx, my, count = 16, 10, 10
    every = every or count
    local function cell(y, x0, y0, w, h)
      if mono then
        return "q 0.35 w " .. yarnsymbol(y, x0, y0, w, h) .. " Q"
      end
      local col = colours[reps[y]] or {0, 0, 0}
      return string.format("%.3f %.3f %.3f rg %s %s %s %s re f", col[1], col[2], col[3],
        n2(x0), n2(y0), n2(w), n2(h))
    end
    local f = {}
    if not cols then
      for kk = 0, blk.nr - 1 do
        local r = blk.r0 + kk
        local y0 = my + kk * ch
        for j = 0, blk.nc - 1 do
          local y = yarnat(blk.c0 + j, r)
          if y > 0 then
            f[#f + 1] = cell(y, mx + (j + ((pinzi and r % 2 == 1) and 0.5 or 0)) * cw, y0, cw, ch)
          end
        end
      end
      local lit = table.concat(f, " ") .. " " .. gridlines(blk.c0, blk.nc, blk.r0, blk.nr, pinzi, cw, ch, mx, my, count)
      local w = mx + (blk.nc + (pinzi and 0.5 or 0)) * cw + 2
      local hgt = my + blk.nr * ch + 2
      return picture(w, hgt, lit, gridlabels(blk.c0, blk.nc, blk.r0, blk.nr, cw, ch, mx, my, every))
    end
    -- turned: a pass is a column ch wide, its cells cw tall from the top
    local Wg = (blk.nc + (pinzi and 0.5 or 0)) * cw
    local top = my + Wg
    for kk = 0, blk.nr - 1 do
      local r = blk.r0 + kk
      local sh = (pinzi and r % 2 == 1) and 0.5 or 0
      for j = 0, blk.nc - 1 do
        local y = yarnat(blk.c0 + j, r)
        if y > 0 then f[#f + 1] = cell(y, mx + kk * ch, top - (j + 1 + sh) * cw, ch, cw) end
      end
    end
    -- the grid of the upright chart, turned a quarter turn clockwise
    local lit = table.concat(f, " ") .. " q 0 -1 1 0 " .. n2(mx) .. " " .. n2(top) .. " cm "
      .. gridlines(blk.c0, blk.nc, blk.r0, blk.nr, pinzi, cw, ch, 0, 0, count) .. " Q"
    local L = {}
    for kk = 1, blk.nr do
      local r = blk.r0 + kk
      if r % every == 0 or r == 1 then L[#L + 1] = label(mx + (kk - 0.5) * ch, my - 5, tostring(r)) end
    end
    for j = 1, blk.nc do
      local c = blk.c0 + j
      if c % every == 0 or c == 1 then L[#L + 1] = label(mx - 3, top - (j - 0.5) * cw, tostring(c), "r") end
    end
    return picture(mx + blk.nr * ch + 2, my + Wg + 2, lit, L)
  end
  -- the blocks of the chart on pages of W by H bp, with cells cw long
  function K.blocks(cw, W, H)
    local ch = cw / K.aspect
    local mx, my = 16, 10
    if not cols then return pageblocks(nc, nr, cw, ch, pinzi, W, H, mx, my, 10) end
    -- turned: passes across the page (from the left), cells down it
    local B0 = pageblocks(nr, nc, ch, cw, false, W, H - (pinzi and 0.5 * cw or 0), mx, my, 10)
    local B = {}
    for _, q in ipairs(B0) do B[#B + 1] = {c0 = q.r0, nc = q.nr, r0 = q.c0, nr = q.nc} end
    -- pages from left to right: by passes first
    table.sort(B, function(x, y) if x.r0 ~= y.r0 then return x.r0 < y.r0 end return x.c0 < y.c0 end)
    return B
  end
  return K
end

M.testing.bookletkit = bookletkit

-- the warp and the yarns of a woven cloth, for the page "Before you weave"
local function threadplan(Lc)
  local nc, nr, b = Lc.nc, Lc.nr, Lc.b or 2
  local P = {ends = nc * b, b = b}
  local spacing = (Lc.p or 0.05) * (Lc.aspect or 1)     -- cm between warp ends
  P.spacing, P.width, P.length = spacing, nc * b * spacing, nr * b * (Lc.p or 0.05)
  P.bricklen = b * spacing
  -- the colour of each end: the one it shows most often (as the WIF)
  P.warp = {}
  if Lc.endcolour then
    local prev
    for c = 0, nc - 1 do
      for j = 0, b - 1 do
        local n, best, bn = {}, nil, -1
        for r = 0, nr - 1 do
          local col = Lc.endcolour(c, j, r)
          local k = rgbhex(col)
          n[k] = (n[k] or 0) + 1
          if n[k] > bn then best, bn = k, n[k] end
        end
        if prev and prev.hex == best then prev.n = prev.n + 1
        else prev = {hex = best, n = 1}; P.warp[#P.warp + 1] = prev end
      end
    end
  end
  P.weft = Lc.weft and rgbhex(Lc.weft) or nil
  -- the stitches of each pattern yarn
  P.yarns = {}
  local isground, yarn, grid = Lc.isground, Lc.yarn or {}, Lc.grid
  for c = 0, nc - 1 do
    for r = 0, nr - 1 do
      local ci = grid[c * nr + r]
      if ci and not isground[ci] then
        local y = yarn[ci] or 1
        P.yarns[y] = (P.yarns[y] or 0) + 1
      end
    end
  end
  return P
end
M.testing.threadplan = threadplan

local function fmtlen(cm, lang)
  if cm >= 100 then return string.format("%.1f m", cm / 100) end
  return string.format((lang == "zh") and "%.0f 厘米" or "%.0f cm", cm)
end

-- the page "Before you weave": the threads to prepare, the size on the
-- loom, the picks and what to check (version 3.5: o carries the
-- allowances take-up and draw-in in per cent, the loom waste in cm and
-- the yarn allowance factor)
local LIMITS = {floatmm = 10, rods = 30, passes = 6}
M.bookletlimits = LIMITS
local function prepnum(x, d) return string.format("%." .. (d or 1) .. "f", x) end
local function preparepage(Lc, K, o)
  local T, lang = K.T, K.lang
  local P = threadplan(Lc)
  o = o or {}
  local takeup = tonumber(o.takeup) or 10
  local drawin = tonumber(o.drawin) or 8
  local waste = tonumber(o.waste) or 30
  local allow = tonumber(o.allowance) or 1.5
  local unit1 = K.pinzi and T.brick1 or T.stitch1
  local mm = string.format("%.2f", P.spacing * 10)
  local out = {"\\par\\noindent{\\large\\textbf{", T.prep, "}}\\par\\medskip\\noindent ",
    string.format(T.prepcloth, K.nc, K.unit, K.nr, string.format("%.1f", P.width),
      string.format("%.1f", P.length))}
  -- (version 4) the strips, on a loom narrower than the cloth
  local DM = Lc.designcheck and Lc.designcheck.metrics
  if DM and (DM.strips or 1) > 1 then
    out[#out + 1] = " " .. string.format(T.prepstrips, DM.strips, DM.across / DM.strips)
  end
  out[#out + 1] = "\\par\\medskip\\noindent "
  if lang == "zh" then
    out[#out + 1] = string.format(T.prepwarp, P.ends, unit1, P.b, mm)
  else
    out[#out + 1] = string.format(T.prepwarp, P.ends, P.b, unit1, mm)
  end
  if #P.warp > 0 then
    local defs, list = {}, {}
    for k, run in ipairs(P.warp) do
      defs[#defs + 1] = "\\definecolor{LiBkW" .. k .. "}{HTML}{" .. run.hex:gsub("#", "") .. "}"
      if k <= 24 then
        list[#list + 1] = "\\li@bkswatch{LiBkW" .. k .. "}~" .. hexlabel(nil, run.hex) .. "\\,\\texttimes\\," .. run.n
      end
    end
    if #P.warp > 24 then list[#list + 1] = "\\dots" end
    out[#out + 1] = table.concat(defs) .. " " .. string.format(T.prepwarpcol, K.cols and T.preptop or T.prepleft)
      .. "\\par\\noindent\\hangindent=1.5em\\hangafter=0 " .. table.concat(list, "\\quad ")
  end
  out[#out + 1] = "\\par\\medskip\\noindent "
  -- the size on the loom and the warp to wind
  local lw, ll = P.width * (1 + drawin / 100), P.length * (1 + takeup / 100)
  out[#out + 1] = string.format(T.preploom, prepnum(lw), prepnum(ll), prepnum(takeup, 0), prepnum(drawin, 0))
    .. "\\par\\medskip\\noindent "
  out[#out + 1] = string.format(T.prepwind, P.ends, fmtlen(ll + waste, lang), fmtlen(waste, lang),
    fmtlen(P.ends * (ll + waste), lang)) .. "\\par\\medskip\\noindent "
  local A = M.screening or {}
  local picks = floor((A.picks or Lc.nr * P.b) + 0.5)
  if P.weft then
    local gw = (lang == "zh") and string.format(T.prepgweft, picks, fmtlen(picks * lw, lang))
      or string.format(T.prepgweft, fmtlen(picks * lw, lang), picks)
    out[#out + 1] = "\\definecolor{LiBkWeft}{HTML}{" .. P.weft:gsub("#", "") .. "}" .. T.prepweft
      .. "\\quad\\li@bkswatch{LiBkWeft}~" .. hexlabel(nil, P.weft) .. "; " .. gw .. "\\par\\medskip\\noindent "
  end
  out[#out + 1] = T.prepyarns .. "\\par"
  out[#out + 1] = "\\begin{itemize}\\setlength\\itemsep{1pt}"
  for y, ci in ipairs(K.reps) do
    local n = P.yarns[y] or 0
    out[#out + 1] = "\\item " .. K.token(y) .. "~" .. hexlabel(K.colours[ci] or {0, 0, 0}) .. ": "
      .. string.format(T.prepyarn, n, (n == 1 and lang ~= "zh") and unit1 or K.unit,
        fmtlen(n * P.bricklen, lang), fmtlen(n * P.bricklen * allow, lang))
  end
  out[#out + 1] = "\\end{itemize}\\par\\noindent{\\small\\itshape "
    .. string.format(T.prepnote, prepnum(allow, 1)) .. "}\\par\\medskip\\noindent "
  -- the picks and the checks of the weavability screening
  if M.screening then
    out[#out + 1] = string.format(T.preppicks, picks, floor((A.patternrows or 0) + 0.5),
      floor((A.passes or 0) + 0.5), floor((A.sheds or 0) + 0.5))
    local longest = floor((A.longest or 0) + 0.5)
    local fmm = longest * P.bricklen * 10
    if longest > 0 then
      out[#out + 1] = " " .. string.format(T.prepfloat, longest,
        (longest == 1 and lang ~= "zh") and unit1 or K.unit, prepnum(fmm, 1))
    end
    local warn = {}
    if fmm > LIMITS.floatmm then warn[#warn + 1] = string.format(T.prepwfloat, prepnum(fmm, 0)) end
    if (A.sheds or 0) > LIMITS.rods then warn[#warn + 1] = string.format(T.prepwrods, floor(A.sheds + 0.5)) end
    if (A.passes or 0) > LIMITS.passes then warn[#warn + 1] = string.format(T.prepwpass, floor(A.passes + 0.5)) end
    out[#out + 1] = "\\par\\medskip\\noindent\\textbf{" .. T.prepcheck .. "} "
    if #warn == 0 then
      out[#out + 1] = T.prepwnone
    else
      out[#out + 1] = "\\begin{itemize}\\setlength\\itemsep{1pt}"
      for k, w in ipairs(warn) do
        local stop = (k < #warn) and (lang == "zh" and "；" or ";") or (lang == "zh" and "。" or ".")
        out[#out + 1] = "\\item " .. w .. stop
      end
      out[#out + 1] = "\\end{itemize}"
    end
    out[#out + 1] = "\\par"
  end
  -- the provenance of the motifs woven (version 3.5)
  local figs = distinctfigures(Lc)
  if #figs > 0 then
    local sep = (lang == "zh") and "；" or "; "
    out[#out + 1] = "\\par\\medskip\\noindent\\textbf{" .. T.provh .. "}"
      .. "\\begin{itemize}\\setlength\\itemsep{1pt}"
    for _, fg in ipairs(figs) do
      -- what it is (documented, generated or newly designed), after what,
      -- by whom, and whose guidance informed it; a field not recorded says so
      local parts = {}
      parts[#parts + 1] = (fg.relation ~= "") and ("\\li@provtext{" .. fg.relation .. "}") or T.provnone
      if fg.source ~= "" and fg.source ~= "authors" then
        parts[#parts + 1] = string.format(T.provfrom, "\\li@provtext{" .. fg.source .. "}")
      end
      parts[#parts + 1] = string.format(T.provby, (fg.creator and fg.creator ~= "") and fg.creator
        or "\\li@t{prov-by-authors}")
      parts[#parts + 1] = string.format(T.provguid, (fg.guidance ~= "") and ("\\li@provtext{" .. fg.guidance .. "}")
        or T.provnone)
      out[#out + 1] = "\\item \\textit{\\detokenize{" .. fg.name .. "}}"
        .. ((fg.liname and fg.liname ~= "") and (" (" .. fg.liname .. ")") or "")
        .. ((lang == "zh") and "：" or ": ") .. table.concat(parts, sep)
    end
    out[#out + 1] = "\\end{itemize}\\par\\noindent{\\small\\itshape " .. T.provnote .. "}\\par"
  end
  return table.concat(out)
end

-- The guide to reading a booklet: a small diamond, charted and counted as
-- the booklet does it, with what each part means. Lc0 (the cloth of the
-- booklet, if any) lends its ground and first two yarn colours.
local GUIDE = {
  en = {
    title = "How to read this booklet",
    intro = "This booklet gives a cloth twice: as a chart to look at, and as counted rows to weave by. "
      .. "Both begin with row~1, at the end of the cloth where weaving starts (the weaver's end), and go "
      .. "upwards. The example on this page is a small diamond, %d %s across; the pages that follow give "
      .. "the cloth itself in the same way.",
    cintro = "This booklet gives a cloth twice: as a chart to look at, and as counted columns to weave by. "
      .. "The chart is turned a quarter turn: each column of the chart is one pass of the weft, woven in "
      .. "one go. Column~1, on the left, is the first pass, at the end of the cloth where weaving starts "
      .. "(the weaver's end); each next pass is the next column to the right. The example on this page is "
      .. "a small diamond, %d %s in each column; the pages that follow give the cloth itself in the same way.",
    yarnsh = "1. The yarns",
    yarns = "The legend at the top of the booklet lists every yarn: a small box with its number, and its "
      .. "colour as a code (\\#RRGGBB) for matching the yarn. The box marked g is the ground. The page "
      .. "``Before you weave'' lists the threads to prepare: the warp, the ground weft and how much of each "
      .. "pattern yarn.",
    yarnsmono = " In this black and white booklet each yarn also has a symbol, which stands in the chart "
      .. "for its colour.",
    charth = "2. The chart",
    cellpinzi = "Each cell is one brick of the cloth.", cellsquare = "Each cell is one stitch of the cloth.",
    ccellpinzi = "Each cell is one brick of the cloth; a column of cells is one pass of the weft.",
    ccellsquare = "Each cell is one stitch of the cloth; a column of cells is one pass of the weft.",
    numbers = "Row~1 is at the bottom. Rows are numbered up the left side, columns along the bottom, from the left.",
    cnumbers = "Column~1 is on the left. Columns are numbered along the bottom; the cells of a column are "
      .. "numbered down the left side, from the top.",
    shift = "Every second row (rows 2, 4, 6, \\dots) is shifted half a brick to the right, as on brick paper.",
    cshift = "Every second column (columns 2, 4, 6, \\dots) is shifted half a brick down, as on turned brick paper.",
    blue = "A blue line runs every ten rows and every ten columns, to help counting.",
    cblue = "A blue line runs every ten columns and every ten cells, to help counting.",
    pages = "A large cloth continues over several pages; each page says which columns and rows it holds.",
    cpages = "A long cloth continues over several pages, from left to right; each page says which columns it holds.",
    rowsh = "3. The rows", crowsh = "3. The columns",
    rowsintro = "After each part of the chart come its rows, one line for each row, in the order in which "
      .. "they are woven. For the diamond:",
    crowsintro = "After each part of the chart come its columns, one line for each column, in the order in "
      .. "which they are woven. For the diamond:",
    tick = "Tick the box when the row is woven.", ctick = "Tick the box when the column is woven.",
    counts = "The boxes and numbers give the row in runs, %s: the yarn (g for the ground), then how many "
      .. "%s of it. Together the runs make the width of the cloth. Row~%d reads %s: %s; %s makes %d, the "
      .. "width of the diamond.",
    ccounts = "The boxes and numbers give the column in runs, %s: the yarn (g for the ground), then how many "
      .. "%s of it. Together the runs make the length of a column. Column~%d reads %s: %s; %s makes %d, "
      .. "the length of a column of the diamond.",
    left = "counted from the left edge", right = "counted from the right edge",
    top = "counted from the top", bottom = "counted from the bottom",
    plain = "\\textit{ground only}: the row has no pattern; weave the ground across. Rows of ground only "
      .. "that follow one another are given together, as rows~1--2 here.",
    cplain = "\\textit{ground only}: the column has no pattern; weave the ground through. Columns of ground "
      .. "only that follow one another are given together, as columns~1--2 here.",
    same = "\\textit{as row %d}: the row is woven like row~%d (its own notes still apply).",
    csame = "\\textit{as column %d}: the column is woven like column~%d (its own notes still apply).",
    notes = "Notes in brackets say what else the row needs:",
    cnotes = "Notes in brackets say what else the column needs:",
    noteshift = "\\textit{shifted half a brick}: the bricks of this row sit half a brick to the right, "
      .. "so the count starts half a brick in;",
    cnoteshift = "\\textit{shifted half a brick down}: the bricks of this column sit half a brick lower, "
      .. "so the count starts half a brick down;",
    noterod = "\\textit{rod 3}: the pattern rod that holds the shed of this row; rows with the same rod "
      .. "number use the same shed, and the rods are numbered in the order in which they are first needed;",
    cnoterod = "\\textit{rod 3}: the pattern rod that holds the shed of this column; columns with the same "
      .. "rod number use the same shed, and the rods are numbered in the order in which they are first needed;",
    notethreads = "\\textit{2 threads together}: the pattern pick is woven with two threads at once.",
    workh = "4. Working row by row", cworkh = "4. Working column by column",
    work = {"Before you start, prepare the threads listed on the page ``Before you weave'': the warp, "
        .. "the ground weft and every yarn of the legend.",
      "Start at row~1 and go up, one row at a time.",
      "Open the shed for the pattern: count it out, or bring forward the rod named in the note.",
      "Weave the row, counting from the edge named at the top of the booklet.",
      "Tick the box.",
      "At every blue line, compare the cloth with the chart."},
    cwork = {"Before you start, prepare the threads listed on the page ``Before you weave'': the warp, "
        .. "the ground weft and every yarn of the legend.",
      "Start with column~1, on the left, and move one column to the right for each pass.",
      "Open the shed for the pattern: count it out %s, or bring forward the rod named in the note.",
      "Weave the whole column in one go.",
      "Tick the box.",
      "At every blue line, compare the cloth with the chart."},
    cfrom = {top = "from the top", bottom = "from the bottom"},
    of = "%d %s of %s", ground = "ground", yarn = "yarn %d", plus = " + ",
    brick1 = "brick", bricks = "bricks", stitch1 = "stitch", stitches = "stitches", end1 = "end", ends = "ends",
  },
  zh = {
    title = "如何阅读本手册",
    intro = "本手册把一块织物给出两次：一次是供对照观看的挑花图，一次是供照着织的逐行计数。两者都从第~1~行"
      .. "开始，即织物上开始织的那一端（织者一端），然后向上。本页的例子是一个宽 %d %s的小菱形；"
      .. "后面各页以同样的方式给出织物本身。",
    cintro = "本手册把一块织物给出两次：一次是供对照观看的挑花图，一次是供照着织的逐列计数。挑花图转了"
      .. "四分之一圈：图上的每一列是一纬，一次织完。最左边的第~1~列是第一纬，在织物开始织的那一端"
      .. "（织者一端）；下一纬就是右边的下一列。本页的例子是一个每列 %d %s的小菱形；后面各页以同样的方式"
      .. "给出织物本身。",
    yarnsh = "1. 纱线",
    yarns = "手册开头的图例列出每一色纱线：一个带编号的小方框，以及用于配线的颜色代码（\\#RRGGBB）。"
      .. "标有“地”的方框是地色。“织造之前”一页列出要准备的线：经纱、地纬以及每一色花纬纱线的用量。",
    yarnsmono = "在这本黑白手册中，每色纱线另有一个符号，在挑花图中代替其颜色。",
    charth = "2. 挑花图",
    cellpinzi = "每一格是织物上的一块砖。", cellsquare = "每一格是织物上的一针。",
    ccellpinzi = "每一格是织物上的一块砖；一列格子是一纬。",
    ccellsquare = "每一格是织物上的一针；一列格子是一纬。",
    numbers = "第~1~行在最下面。行号标在左边，列号标在下边，从左边数起。",
    cnumbers = "第~1~列在最左边。列号标在下边；一列中的格子编号标在左边，从上往下数。",
    shift = "每隔一行（第 2、4、6……行）向右错开半块砖，与品字格纸相同。",
    cshift = "每隔一列（第 2、4、6……列）向下错开半块砖，与转过来的品字格纸相同。",
    blue = "每十行、每十列画一条蓝线，便于计数。",
    cblue = "每十列、每十格画一条蓝线，便于计数。",
    pages = "较大的织物会延续到几页；每页注明其所含的列与行。",
    cpages = "较长的织物会从左到右延续到几页；每页注明其所含的列。",
    rowsh = "3. 逐行说明", crowsh = "3. 逐列说明",
    rowsintro = "挑花图的每一部分之后是这些行的说明，每行一句，按织造的先后排列。上面的菱形是这样的：",
    crowsintro = "挑花图的每一部分之后是这些列的说明，每列一句，按织造的先后排列。上面的菱形是这样的：",
    tick = "织完一行，就在方框里打勾。", ctick = "织完一列，就在方框里打勾。",
    counts = "小方框和数字按连续段给出这一行，%s：先是纱线（“地”为地色），再是这一段有多少%s。"
      .. "各段合起来等于织物的宽度。第~%d~行读作 %s：%s；%s = %d，正是菱形的宽度。",
    ccounts = "小方框和数字按连续段给出这一列，%s：先是纱线（“地”为地色），再是这一段有多少%s。"
      .. "各段合起来等于一列的长度。第~%d~列读作 %s：%s；%s = %d，正是菱形一列的长度。",
    left = "从左边数起", right = "从右边数起", top = "从上往下数", bottom = "从下往上数",
    plain = "\\textit{只织地}：这一行没有花纹，整行只织地。连续的只织地的行合在一起给出，例如这里的第~1--2~行。",
    cplain = "\\textit{只织地}：这一列没有花纹，整列只织地。连续的只织地的列合在一起给出，例如这里的第~1--2~列。",
    same = "\\textit{同第 %d 行}：这一行与第~%d~行织法相同（其本身的注释仍然适用）。",
    csame = "\\textit{同第 %d 列}：这一列与第~%d~列织法相同（其本身的注释仍然适用）。",
    notes = "括号里的注释说明这一行的其他要求：", cnotes = "括号里的注释说明这一列的其他要求：",
    noteshift = "\\textit{错开半块砖}：这一行的砖向右错开半块，计数从半块砖处开始；",
    cnoteshift = "\\textit{向下错开半块砖}：这一列的砖向下错开半块，计数从半块砖处开始；",
    noterod = "\\textit{第 3 杆}：存放这一行梭口的挑花杆；杆号相同的行用同一个梭口，"
      .. "挑花杆按其第一次用到的先后编号；",
    cnoterod = "\\textit{第 3 杆}：存放这一列梭口的挑花杆；杆号相同的列用同一个梭口，"
      .. "挑花杆按其第一次用到的先后编号；",
    notethreads = "\\textit{2 根线并织}：这一纬的花纬用两根线一起织。",
    workh = "4. 逐行织造", cworkh = "4. 逐列织造",
    work = {"开织之前，按“织造之前”一页准备好经纱、地纬和图例中的每一色纱线。",
      "从第~1~行开始，一行一行向上织。",
      "开出花纹的梭口：按计数挑出，或使用注释中写明的挑花杆。",
      "从手册开头写明的那一边数起，织完这一行。",
      "在方框里打勾。",
      "每到一条蓝线，把织物与挑花图对照一次。"},
    cwork = {"开织之前，按“织造之前”一页准备好经纱、地纬和图例中的每一色纱线。",
      "从最左边的第~1~列开始，每织一纬向右移一列。",
      "开出花纹的梭口：%s按计数挑出，或使用注释中写明的挑花杆。",
      "一次织完整整一列。",
      "在方框里打勾。",
      "每到一条蓝线，把织物与挑花图对照一次。"},
    cfrom = {top = "从上往下", bottom = "从下往上"},
    of = "%d %s%s", ground = "地", yarn = "%d 号纱线", plus = " + ",
    brick1 = "块砖的", bricks = "块砖的", stitch1 = "针", stitches = "针", end1 = "根经纱的", ends = "根经纱的",
  },
}
M.GUIDE = GUIDE

-- the small diamond of the guide, on the lattice of the booklet: two rows
-- of ground, then seven rows of pattern in yarns 1 and 2
local GUIDEROWS = {
  pinzi = {"....a....", "...aa....", "...aba...", "..abba...", "...aba...", "...aa....", "....a....",
           ".........", "........."},
  square = {"....a....", "...aba...", "..abbba..", ".abbbbba.", "..abbba..", "...aba...", "....a....",
            ".........", "........."},
}
local function guidecloth(pinzi, Lc0)
  local rows = pinzi and GUIDEROWS.pinzi or GUIDEROWS.square
  local nc, nr = #rows[1], #rows
  local grid = {}
  for k, row in ipairs(rows) do
    local r = nr - k
    for c = 0, nc - 1 do
      local ch = row:sub(c + 1, c + 1)
      grid[c * nr + r] = (ch == "a") and 2 or ((ch == "b") and 3 or 1)
    end
  end
  local cols = {{0.08, 0.08, 0.12}, {0.70, 0.17, 0.11}, {0.88, 0.81, 0.74}}
  if Lc0 and Lc0.colours then
    cols[1] = Lc0.colours[1] or cols[1]
    local reps0 = Lc0.reps or {}
    if reps0[1] then cols[2] = Lc0.colours[reps0[1]] or cols[2] end
    if reps0[2] then cols[3] = Lc0.colours[reps0[2]] or cols[3] end
  end
  return {grid = grid, nc = nc, nr = nr, lattice = pinzi and "pinzi" or "square",
          isground = {[1] = true}, yarn = {[2] = 1, [3] = 2}, reps = {2, 3}, colours = cols,
          b = (Lc0 and Lc0.b) or 2, aspect = (Lc0 and Lc0.aspect) or 2}
end
M.testing.guidecloth = guidecloth

-- the rods of the example: a rod for every new pattern, from the bottom
local function guiderods(K)
  local rodof, seen, n = {}, {}, 0
  for r = 0, K.nr - 1 do
    local runs, k = K.runs(r)
    if not (#runs == 1 and runs[1].y == 0) then
      if not seen[k] then n = n + 1; seen[k] = n end
      rodof[r] = seen[k]
    end
  end
  return rodof
end

function M.bookletguide(o, Lc0)
  local lang = o.lang or M.lang
  local G = GUIDE[lang] or GUIDE.en
  local pinzi
  if Lc0 then pinzi = (Lc0.lattice == "pinzi") else pinzi = (o.lattice == "pinzi") end
  local Lg = guidecloth(pinzi, Lc0)
  local K0 = bookletkit(Lg, o)
  local K = bookletkit(Lg, o, {rodof = guiderods(K0), threads = function() return 1 end})
  local T = K.T
  local C = K.cols
  local function g(key) return (C and G["c" .. key]) or G[key] end
  local unitword = K.inends and G.ends or (pinzi and G.bricks or G.stitches)
  -- the worked row (column): the shifted one in the middle of the diamond
  local wr = 5
  local runs = K.runs(wr)
  local tokens, words, sums = {}, {}, {}
  for _, run in ipairs(runs) do
    local n = K.count(run.n)
    tokens[#tokens + 1] = K.token(run.y) .. "\\," .. n
    local one = K.inends and G.end1 or (pinzi and G.brick1 or G.stitch1)
    local what = (run.y == 0) and G.ground or string.format(G.yarn, run.y)
    words[#words + 1] = string.format(G.of, n, (n == 1) and one or unitword, what)
    sums[#sums + 1] = tostring(n)
  end
  local width = K.count(K.nc)
  local sep = (lang == "zh") and "、" or ", "
  local unitcount = (unitword:gsub("的$", ""))
  local edge
  if C then edge = K.fromright and G.bottom or G.top else edge = K.fromright and G.right or G.left end
  local countsline = string.format(g("counts"), edge, unitcount, wr + 1,
    table.concat(tokens, "\\enspace "), table.concat(words, sep), table.concat(sums, G.plus), width)
  local function items(list)
    local t = {"\\begin{itemize}\\setlength\\itemsep{1pt}\\setlength\\parskip{0pt}"}
    for _, x in ipairs(list) do t[#t + 1] = "\\item " .. x end
    t[#t + 1] = "\\end{itemize}"
    return table.concat(t)
  end
  local chartitems
  if C then
    chartitems = pinzi and {G.ccellpinzi, G.cnumbers, G.cshift, G.cblue, G.cpages}
      or {G.ccellsquare, G.cnumbers, G.cblue, G.cpages}
  else
    chartitems = pinzi and {G.cellpinzi, G.numbers, G.shift, G.blue, G.pages}
      or {G.cellsquare, G.numbers, G.blue, G.pages}
  end
  local out = {K.defs(),
    "\\par\\noindent{\\large\\textbf{", G.title, "}}\\par\\smallskip\\begingroup\\small\\noindent ",
    string.format(g("intro"), K.nc, pinzi and T.bricks or T.stitches), "\\par\\medskip\\noindent ",
    "\\textbf{", G.yarnsh, "}\\par\\noindent ", G.yarns, K.mono and G.yarnsmono or "",
    "\\par\\smallskip\\noindent ", K.legend(), "\\par\\medskip\\noindent ",
    "\\textbf{", G.charth, "}\\par\\noindent ",
    "\\begin{minipage}[c]{0.30\\linewidth}\\centering ",
    K.chart({c0 = 0, nc = K.nc, r0 = 0, nr = K.nr}, C and (pinzi and 11 or 9) or (pinzi and 16 or 12), 1),
    "\\end{minipage}\\hfill\\begin{minipage}[c]{0.66\\linewidth}", items(chartitems),
    "\\end{minipage}\\par\\medskip\\noindent ",
    "\\textbf{", g("rowsh"), "}\\par\\noindent ", g("rowsintro"), "\\par\\smallskip",
    K.rows(0, K.nr - 1), "\\par\\smallskip",
    items({g("tick"), countsline, g("plain"), string.format(g("same"), 5, 5),
      g("notes") .. " " .. (pinzi and g("noteshift") or "") .. " " .. g("noterod") .. " " .. G.notethreads}),
    "\\par\\medskip\\noindent\\textbf{", g("workh"), "}\\par",
    "\\begin{enumerate}\\setlength\\itemsep{1pt}\\setlength\\parskip{0pt}"}
  for _, x in ipairs(g("work")) do
    if C then x = x:gsub("%%s", G.cfrom[K.fromright and "bottom" or "top"]) end
    out[#out + 1] = "\\item " .. x
  end
  out[#out + 1] = "\\end{enumerate}\\par\\endgroup"
  sprint(table.concat(out))
end

function M.booklet(o)
  if exportblocked("weaving booklet") then return end
  local Lc = M.last
  if not Lc or not Lc.grid then
    texio.write_nl("term and log", "Package librocade Warning: \\libooklet: no woven cloth yet")
    sprint("\\textit{(no woven cloth yet)}")
    return
  end
  if o.guide == "true" then
    M.bookletguide(o, Lc)
    sprint("\\clearpage")
  end
  local K = bookletkit(Lc, o)
  if o.threads ~= "false" then
    sprint(K.defs() .. preparepage(Lc, K, o))
    -- (version 3.5) the cloth at actual size, after the threads to prepare
    if o.swatch == "true" and token.is_defined("li@recipe@opts") then
      sprint("\\li@bookletswatch")
    else
      sprint("\\clearpage")
    end
  end
  local T = K.T
  local pinzi, nc, nr, C = K.pinzi, K.nc, K.nr, K.cols
  -- room for the title, the legend and the page line above the chart
  local W, H = bp(o.width), bp(o.height) - (C and 110 or 40)
  local mx, my = 16, 10
  local cw = bp(o.cell)
  -- the whole width of the cloth (a whole column, turned) on one page if
  -- the cells stay at least 1.6 mm long
  local fit
  if C then
    fit = (H - my - 4) / (nc + (pinzi and 0.5 or 0))
  else
    fit = (W - mx - (pinzi and 0.5 or 0) * cw - 4) / (nc + (pinzi and 0.5 or 0))
  end
  if fit < cw then cw = max(fit, 1.6 * 72 / 25.4) end
  sprint(K.defs())
  local leg = {"\\noindent{\\large\\textbf{" .. T.booklet .. "}}\\par\\smallskip\\noindent "}
  if C then
    leg[#leg + 1] = table.concat({string.format(T.csize, nr, nc, K.unit), T.sep,
      pinzi and T.cpinzi or T.csquare, T.sep, T.cfromend, T.sep,
      K.fromright and T.frombottom or T.fromtop, T.sep,
      K.inends and T.inends or string.format(T.incells, K.unit), T.sep, T.cticks, T.stop})
  else
    leg[#leg + 1] = table.concat({string.format(T.size, nc, K.unit, nr), T.sep,
      pinzi and T.pinzi or T.square, T.sep, T.fromend, T.sep,
      K.fromright and T.fromright or T.fromleft, T.sep,
      K.inends and T.inends or string.format(T.incells, K.unit), T.sep, T.ticks, T.stop})
  end
  leg[#leg + 1] = "\\par\\smallskip\\noindent " .. K.legend() .. "\\par\\medskip"
  sprint(table.concat(leg))
  local B = K.blocks(cw, W, H)
  for k, blk in ipairs(B) do
    local head
    if C then
      head = string.format(T.cpage, k, #B, blk.r0 + 1, blk.r0 + blk.nr, blk.c0 + 1, blk.c0 + blk.nc)
    else
      head = string.format(T.page, k, #B, blk.c0 + 1, blk.c0 + blk.nc, blk.r0 + 1, blk.r0 + blk.nr)
    end
    sprint("\\par\\noindent{\\small " .. head .. "}\\par\\nointerlineskip\\vspace{4pt}\\noindent ")
    sprint(K.chart(blk, cw))
    sprint("\\par\\medskip")
    -- the instructions for these rows (columns), once the whole width of
    -- the cloth has been shown, in weaving order
    if blk.c0 + blk.nc >= nc then sprint(K.rows(blk.r0, blk.r0 + blk.nr - 1)) end
    if k < #B then sprint("\\clearpage") end
  end
end

-- Symmetry of a chart (version 3.4.1). Cells are compared with their images
-- in a mirror (left and right), in a flip (top and bottom) and in a half
-- turn. Positions are counted in half cells along the row, so that on
-- bricks an offset row lies half a cell to the right: a cell of row r and
-- column i is at u = 2i + (r mod 2) on bricks, u = 2i on squares. A mirror
-- at a sends u to 2a - u in the same row; a flip at k sends row r to k - r
-- (on bricks k is even, so that a row keeps its offset); a half turn does
-- both. For each the axis with the fewest differing cells is found.
function M.symmetry(get, W, Hh, pinzi)
  local function u(i, r) return 2 * i + ((pinzi and r % 2 == 1) and 1 or 0) end
  local function cellat(uu, r)
    if r < 0 or r >= Hh then return nil end
    local o = (pinzi and r % 2 == 1) and 1 or 0
    if (uu - o) % 2 ~= 0 then return nil end
    local i = (uu - o) // 2
    if i < 0 or i >= W then return nil end
    return i
  end
  local filled, umin, umax, rmin, rmax = 0, math.huge, -math.huge, math.huge, -math.huge
  for r = 0, Hh - 1 do
    for i = 0, W - 1 do
      if get(i, r) ~= 0 then
        filled = filled + 1
        local uu = u(i, r)
        umin, umax = min(umin, uu), max(umax, uu)
        rmin, rmax = min(rmin, r), max(rmax, r)
      end
    end
  end
  local R = {filled = filled}
  if filled == 0 then return R end
  local function test(map)
    local bad = {}
    for r = 0, Hh - 1 do
      for i = 0, W - 1 do
        local s = get(i, r)
        local uu, rr = map(u(i, r), r)
        local j = cellat(uu, rr)
        local t = j and get(j, rr) or 0
        if s ~= t and (s ~= 0 or t ~= 0) then bad[#bad + 1] = {i, r} end
      end
    end
    return bad
  end
  local function best(cands, mk)
    local B
    for _, a in ipairs(cands) do
      local bad = test(mk(a))
      if not B or #bad < #B.bad then B = {a = a, bad = bad} end
    end
    return B
  end
  -- candidate axes near the middle of the filled cells, the middle first
  local function around(lo, hi, step)
    local mid = (lo + hi) / 2
    local t = {}
    for a = lo, hi do if (a - lo) % step == 0 then t[#t + 1] = a end end
    table.sort(t, function(x, y) return math.abs(x - mid) < math.abs(y - mid) end)
    return t
  end
  local ku = around(umin, umax, 1)
  local kr = {}
  for _, k in ipairs(around(2 * rmin, 2 * rmax, 1)) do
    if not pinzi or k % 2 == 0 then kr[#kr + 1] = k end
  end
  R.mirror = best(ku, function(a) return function(uu, r) return 2 * a - uu, r end end)
  R.flip = best(kr, function(k) return function(uu, r) return uu, k - r end end)
  local pb
  for _, a in ipairs(ku) do
    for _, k in ipairs(kr) do
      local bad = test(function(uu, r) return 2 * a - uu, k - r end)
      if not pb or #bad < #pb.bad then pb = {a = a, k = k, bad = bad} end
      if #bad == 0 then break end
    end
    if pb and #pb.bad == 0 then break end
  end
  R.point = pb
  return R
end

-- the chart of a chart figure: rows from the top, symbols a to d
local function chartgrid(rowsstr)
  local rows = {}
  for s in tostring(rowsstr):gmatch("[^,%s]+") do rows[#rows + 1] = s end
  local Hh = #rows
  local W = 0
  for _, s in ipairs(rows) do W = max(W, #s) end
  local function get(i, r)
    local s = rows[Hh - r]
    local ch = s and s:sub(i + 1, i + 1) or "."
    local v = ("abcdABCD"):find(ch, 1, true)
    return v and ((v - 1) % 4 + 1) or 0
  end
  return get, W, Hh
end
M.chartgrid = chartgrid

local function axisname(T, a)
  -- a mirror at u = a: a/2 + 0.5 cells from the left edge
  local x = a / 2 + 0.5
  if math.abs(x - floor(x) - 0.5) < 1e-9 then
    return string.format(T.through, floor(x) + 1)
  end
  return string.format(T.between, floor(x), floor(x) + 1)
end
local function rowaxisname(T, k)
  if k % 2 == 0 then return string.format(T.rowaxis, k // 2 + 1) end
  return string.format(T.rowsbetween, (k - 1) // 2 + 1, (k + 1) // 2 + 1)
end

-- \lisymmetry: the report, with the chart and the cells that differ
function M.symmetryreport(o)
  local lang = o.lang or M.lang
  local T = ls(lang)
  local get, W, Hh, pinzi, title, colourof
  if o.rows and o.rows ~= "" then
    get, W, Hh = chartgrid(o.rows)
    pinzi = (o.lattice == "pinzi")
    title = "\\texttt{" .. (o.name or "") .. "}"
  else
    local Lc = M.last
    if not Lc or not Lc.grid then
      sprint("\\textit{(no woven cloth yet)}")
      return
    end
    local grid, isground, yarn = Lc.grid, Lc.isground, Lc.yarn or {}
    W, Hh, pinzi = Lc.nc, Lc.nr, (Lc.lattice == "pinzi")
    get = function(i, r)
      local ci = grid[i * Hh + r]
      return (ci and not isground[ci]) and (yarn[ci] or 1) or 0
    end
    title = T.lastcloth
  end
  local byshape = (o.by == "shape")
  if byshape then
    local g0 = get
    get = function(i, r) return (g0(i, r) ~= 0) and 1 or 0 end
  end
  local R = M.symmetry(get, W, Hh, pinzi)
  M.lastsymmetry = {
    mirror = (R.mirror and #R.mirror.bad == 0) and "yes" or "no",
    flip = (R.flip and #R.flip.bad == 0) and "yes" or "no",
    point = (R.point and #R.point.bad == 0) and "yes" or "no",
    differ = R.mirror and #R.mirror.bad or 0,
    axis = R.mirror and (R.mirror.a / 2 + 0.5) or 0,
  }
  -- the chart, the mirror axis and the differing cells
  local cw = bp(o.cell or "4mm")
  local aspect = pinzi and (tonumber(o.aspect) or 2) or 1
  local mx, my = 16, 10
  -- a large chart (a whole cloth) is drawn smaller, to fit the page
  local Wav, Hav = bp(o.width or "400bp"), 0.62 * bp(o.height or "600bp")
  cw = min(cw, (Wav - mx - 6) / (W + (pinzi and 0.5 or 0)), aspect * (Hav - my - 6) / Hh)
  local ch = cw / aspect
  local f = {}
  local bad = {}
  for _, cr in ipairs(R.mirror and R.mirror.bad or {}) do bad[cr[1] * Hh + cr[2]] = true end
  for r = 0, Hh - 1 do
    for i = 0, W - 1 do
      local s = get(i, r)
      local x0 = mx + (i + ((pinzi and r % 2 == 1) and 0.5 or 0)) * cw
      local y0 = my + r * ch
      if s ~= 0 then
        local g = 0.15 + 0.17 * ((s - 1) % 4)
        f[#f + 1] = string.format("%.2f g %s %s %s %s re f", g, n2(x0), n2(y0), n2(cw), n2(ch))
      end
    end
  end
  f[#f + 1] = gridlines(0, W, 0, Hh, pinzi, cw, ch, mx, my, 10)
  local marks = {}
  for r = 0, Hh - 1 do
    for i = 0, W - 1 do
      if bad[i * Hh + r] then
        local x0 = mx + (i + ((pinzi and r % 2 == 1) and 0.5 or 0)) * cw
        marks[#marks + 1] = string.format("%s %s %s %s re", n2(x0 + 0.6), n2(my + r * ch + 0.6), n2(cw - 1.2), n2(ch - 1.2))
      end
    end
  end
  if #marks > 0 then f[#f + 1] = "q 1.1 w 0.85 0.1 0.1 RG " .. table.concat(marks, " ") .. " S Q" end
  if R.mirror then
    local x = mx + (R.mirror.a / 2 + 0.5) * cw
    f[#f + 1] = string.format("q 0.8 w [3 2] 0 d 0.1 0.55 0.2 RG %s %s m %s %s l S Q", n2(x), n2(my - 3), n2(x), n2(my + Hh * ch + 3))
  end
  local w = mx + (W + (pinzi and 0.5 or 0)) * cw + 4
  local h = my + Hh * ch + 4
  local t = {"\\par\\noindent\\textbf{", string.format(T.symtitle, title), "}",
    byshape and ("\\quad{\\small " .. T.byshape .. "}") or "", "\\par\\smallskip\\noindent "}
  local function line(name, B, axis)
    t[#t + 1] = name .. T.colon .. ((B and #B.bad == 0) and T.holds or T.fails)
    if B then
      local parts = {}
      if axis ~= "" then parts[#parts + 1] = axis end
      if #B.bad > 0 then parts[#parts + 1] = string.format(T.differ, #B.bad) end
      if #parts > 0 then t[#t + 1] = T.lp .. table.concat(parts, T.sep) .. T.rp end
    end
    t[#t + 1] = T.stop .. "\\par\\noindent "
  end
  line(T.mirror, R.mirror, R.mirror and string.format(T.axis, axisname(T, R.mirror.a)) or "")
  line(T.flip, R.flip, R.flip and string.format(T.axis, rowaxisname(T, R.flip.a)) or "")
  line(T.point, R.point, "")
  if R.mirror and #R.mirror.bad > 0 then
    local L = {}
    for k, cr in ipairs(R.mirror.bad) do
      if k > 12 then break end
      L[#L + 1] = string.format("%d/%d", cr[2] + 1, cr[1] + 1)
    end
    local more = #R.mirror.bad > 12
    t[#t + 1] = T.cells .. T.lp .. T.row .. "/" .. T.column .. T.rp .. T.colon
      .. table.concat(L, (lang == "zh") and "、" or ", ")
      .. (more and ((lang == "zh") and "等" or ", \\dots") or T.stop) .. "\\par\\noindent "
  end
  t[#t + 1] = "\\smallskip\\noindent "
  t[#t + 1] = picture(w, h, table.concat(f, " "), gridlabels(0, W, 0, Hh, cw, ch, mx, my, 10))
  t[#t + 1] = "\\par"
  sprint(table.concat(t))
end
function M.symmetryvalue(key)
  local S0 = M.lastsymmetry
  sprint(S0 and tostring(S0[key] or "") or "?")
end

-- on import: a design that is nearly, but not quite, mirror-symmetric
function M.checkdesignsymmetry(name, rowsstr, lattice)
  local get, W, Hh = chartgrid(rowsstr)
  local R = M.symmetry(get, W, Hh, lattice == "pinzi")
  if R.mirror and R.filled > 0 then
    local n = #R.mirror.bad
    if n > 0 and n <= max(2, floor(0.04 * R.filled)) then
      local L = {}
      for k, cr in ipairs(R.mirror.bad) do
        if k > 6 then L[#L + 1] = "..."; break end
        L[#L + 1] = string.format("row %d column %d", cr[2] + 1, cr[1] + 1)
      end
      texio.write_nl("term and log", string.format("Package librocade Warning: design %s is almost "
        .. "mirror-symmetric: %d cells differ from their mirror image (%s); \\lisymmetry{%s} shows them",
        name, n, table.concat(L, ", "), name))
    end
  end
end

-- 3. Counted Stitch Chart exporter (\lichart): .txt (ASCII + legend + rods) or .csv
function M.chart(path, o)
  if exportblocked("chart") then return end
  o = o or {}
  local Lc = M.last
  if not Lc then
    texio.write_nl("term and log", "Package librocade Warning: \\lichart: no woven cloth yet; nothing written")
    return
  end
  local fmt = o.format or "txt"
  local header = (o.header ~= false)
  local show_rods = (o.rods ~= false)
  local rot = quarterturn(o.rotate)
  local nc, nr = Lc.nc, Lc.nr
  local grid, isground, yarn, reps, colours = Lc.grid, Lc.isground, Lc.yarn or {}, Lc.reps or {}, Lc.colours
  local rodof, nrods = compute_rods(Lc)
  local syms = "123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
  local threads = last_has_threads(Lc)

  -- the lines of the chart, top to bottom, as (column, row) of the cloth:
  -- at 0 degrees a line is a pick (the top pick first); turned a quarter
  -- turn (90 to the left, 270 to the right) a line is a column of the cloth
  local function cells()
    local L = {}
    if rot == 0 then
      for r = nr - 1, 0, -1 do
        local t = {}
        for c = 0, nc - 1 do t[#t + 1] = {c, r} end
        L[#L + 1] = {cells = t, pick = r}
      end
    elseif rot == 180 then
      for r = 0, nr - 1 do
        local t = {}
        for c = nc - 1, 0, -1 do t[#t + 1] = {c, r} end
        L[#L + 1] = {cells = t, pick = r}
      end
    elseif rot == 90 then
      for c = nc - 1, 0, -1 do
        local t = {}
        for r = nr - 1, 0, -1 do t[#t + 1] = {c, r} end
        L[#L + 1] = {cells = t}
      end
    else
      for c = 0, nc - 1 do
        local t = {}
        for r = 0, nr - 1 do t[#t + 1] = {c, r} end
        L[#L + 1] = {cells = t}
      end
    end
    return L
  end
  local function yarnat(c, r)
    local ci = grid[c * nr + r]
    return (ci and not isground[ci]) and (yarn[ci] or 1) or 0
  end
  local quarter = (rot == 90 or rot == 270)
  local turned_note = {
    [90] = "# Turned a quarter turn to the left: each line is a column of the cloth; pick 1 (the weaver's end) is the right-hand column.",
    [180] = "# Turned upside down: pick 1 (the weaver's end) is the top line.",
    [270] = "# Turned a quarter turn to the right: each line is a column of the cloth; pick 1 (the weaver's end) is the left-hand column.",
  }
  local function rodline()
    local t = {}
    for r = 0, nr - 1 do t[#t + 1] = rodof[r] and tostring(rodof[r]) or "-" end
    return "# rod of each pick, from pick 1: " .. table.concat(t, ",")
  end

  local lines = {}
  if fmt == "csv" then
    if header then
      lines[#lines + 1] = string.format("# librocade %s,%dx%d,lattice=%s,rods=%d%s",
        M.version, nc, nr, Lc.lattice or "square", nrods, (rot ~= 0) and (",rotate=" .. rot) or "")
      if rot ~= 0 then lines[#lines + 1] = turned_note[rot] end
      if threads then
        local t = {}
        for r = nr - 1, 0, -1 do t[#t + 1] = tostring(last_pick_threads(Lc, r)) end
        lines[#lines + 1] = "# threads per row (grid-threads), top to bottom: " .. table.concat(t, ",")
      end
    end
    for _, line in ipairs(cells()) do
      local row = {}
      for _, cr in ipairs(line.cells) do row[#row + 1] = tostring(yarnat(cr[1], cr[2])) end
      lines[#lines + 1] = table.concat(row, ",")
    end
  else
    if header then
      lines[#lines + 1] = string.format("# librocade %s counted stitch chart (%d cols x %d rows, lattice=%s)",
        M.version, nc, nr, Lc.lattice or "square")
      lines[#lines + 1] = "# . = ground (" .. rgbhex(colours[1] or {0, 0, 0}) .. ")"
      for y, ci in ipairs(reps) do
        local ch = syms:sub(y, y)
        if ch == "" then ch = "*" end
        lines[#lines + 1] = string.format("# %s = yarn %d (%s)", ch, y, rgbhex(colours[ci] or {1, 1, 1}))
      end
      if Lc.lattice == "pinzi" then
        lines[#lines + 1] = quarter
          and "# Pinzi lattice: every other pick (counted from pick 0) is shifted by 0.5 stitch along the pick."
          or "# Pinzi lattice: odd rows (counted from bottom row 0) shift right by 0.5 stitch."
      end
      if rot ~= 0 then lines[#lines + 1] = turned_note[rot] end
      if threads then
        lines[#lines + 1] = "# x2, x3: lay 2 or 3 pattern threads together in the shed of that row (grid-threads)."
      end
      if quarter and show_rods then lines[#lines + 1] = rodline() end
    end
    for _, line in ipairs(cells()) do
      local chars = {}
      for _, cr in ipairs(line.cells) do
        local y = yarnat(cr[1], cr[2])
        if y > 0 then
          local ch = syms:sub(y, y)
          chars[#chars + 1] = (ch ~= "") and ch or "*"
        else
          chars[#chars + 1] = "."
        end
      end
      local s = table.concat(chars)
      local r = line.pick
      if r then
        if threads then
          local mth = last_pick_threads(Lc, r)
          if mth > 1 then s = s .. "  x" .. mth end
        end
        if show_rods and rodof[r] then
          s = s .. "  # rod " .. tostring(rodof[r])
        end
      end
      lines[#lines + 1] = s
    end
  end

  local f = io.open(path, "wb")
  if not f then
    tex.error("librocade: cannot write the chart file " .. path)
    return
  end
  f:write(table.concat(lines, "\n"), "\n")
  f:close()
  M.lastchart = {cols = nc, rows = nr, format = fmt, file = path, rotate = rot}
  texio.write_nl("log", string.format("librocade: wrote %s (%dx%d %s chart)", path, nc, nr, fmt))
end

-- 4. Structured JSON exporter (\lijson)
local function json_val(v)
  local t = type(v)
  if t == "string" then
    return '"' .. v:gsub('\\', '\\\\'):gsub('"', '\\"'):gsub('\n', '\\n') .. '"'
  elseif t == "number" or t == "boolean" then
    return tostring(v)
  elseif t == "table" then
    if #v > 0 or next(v) == nil then
      local items = {}
      for i = 1, #v do items[i] = json_val(v[i]) end
      return "[" .. table.concat(items, ",") .. "]"
    else
      local keys, items = {}, {}
      for k in pairs(v) do keys[#keys + 1] = tostring(k) end
      table.sort(keys)
      for _, k in ipairs(keys) do
        items[#items + 1] = json_val(k) .. ":" .. json_val(v[k])
      end
      return "{" .. table.concat(items, ",") .. "}"
    end
  end
  return "null"
end

function M.json(path, o)
  if exportblocked("JSON") then return end
  o = o or {}
  local Lc = M.last
  if not Lc then
    texio.write_nl("term and log", "Package librocade Warning: \\lijson: no woven cloth yet; nothing written")
    return
  end
  local nc, nr = Lc.nc, Lc.nr
  local grid, isground, yarn, reps, colours = Lc.grid, Lc.isground, Lc.yarn or {}, Lc.reps or {}, Lc.colours
  local rodof, nrods = compute_rods(Lc)

  local threads = {}
  for _, ci in ipairs(reps) do threads[#threads + 1] = rgbhex(colours[ci] or {1, 1, 1}) end

  local rows = {}
  local rods = {}
  for r = 0, nr - 1 do
    rods[#rods + 1] = rodof[r] or 0
    local runs, cur, cnt, any = {}, nil, 0, false
    for c = 0, nc - 1 do
      local ci = grid[c * nr + r]
      local s = (ci and not isground[ci]) and (yarn[ci] or 1) or 0
      if s > 0 then any = true end
      if s == cur then cnt = cnt + 1
      else
        if cur ~= nil then runs[#runs + 1] = cur .. ":" .. cnt end
        cur, cnt = s, 1
      end
    end
    if cur ~= nil then runs[#runs + 1] = cur .. ":" .. cnt end
    rows[#rows + 1] = any and table.concat(runs, ",") or ""
  end

  local A = M.screening or {}
  local doc = {
    generator = "librocade",
    version = M.version,
    title = o.title or "librocade cloth",
    w = nc,
    h = nr,
    stitch = Lc.b or 2,
    lattice = Lc.lattice or "square",
    warp_aspect = Lc.aspect or 1,
    float_direction = Lc.axis or "h",
    ground_direction = Lc.gaxis or (Lc.axis or "h"),
    side = Lc.side or "face",
    technique = Lc.technique or "brocade",
    weave_style = (Lc.technique == "embroidery") and "double-face-embroidery" or "single-face-relief",
    palette = {
      ground = rgbhex(colours[1] or {0, 0, 0}),
      threads = threads,
    },
    rows = rows,
    rods = rods,
    distinct_rods = nrods,
    screening = {
      ends = A.ends or 0,
      picks = A.picks or 0,
      pattern_picks = A.patternrows or 0,
      sheds = A.sheds or 0,
      max_colours = A.colours or 0,
      max_passes = A.passes or 0,
      floats = A.floats or 0,
      ties = A.ties or 0,
      longest_float = A.longest or 0,
      back_floats = A.backfloats or 0,
      turns = A.turns or 0,
      cut_ends = A.cutends or 0,
    },
  }
  if last_has_threads(Lc) then
    -- the number of pattern threads laid together on each row, bottom to top
    local rt = {}
    for r = 0, nr - 1 do rt[#rt + 1] = last_pick_threads(Lc, r) end
    doc.grid_threads = Lc.gridthreads
    doc.row_threads = rt
  end
  if Lc.figures and #Lc.figures > 0 then
    -- the figures of the cloth, from left to right, with their category
    -- (class and category) and creator
    local figs = {}
    for _, fg in ipairs(Lc.figures) do
      local e = {name = fg.name, class = fg.class, category = fg.category,
                 creator = fg.creator}
      -- provenance (version 3.5), only when recorded
      if fg.relation and fg.relation ~= "" then
        e.relation = fg.relation
        e.kind = PROVKIND[fg.relation]
      end
      e.by = (fg.creator and fg.creator ~= "") and fg.creator or "librocade authors"
      if fg.liname and fg.liname ~= "" then e.li_name = fg.liname end
      if fg.source and fg.source ~= "" then e.source = fg.source end
      if fg.guidance and fg.guidance ~= "" then e.guidance = fg.guidance end
      figs[#figs + 1] = e
    end
    doc.figures = figs
  end

  local f = io.open(path, "wb")
  if not f then
    tex.error("librocade: cannot write the JSON file " .. path)
    return
  end
  f:write(json_val(doc), "\n")
  f:close()
  M.lastjson = {cols = nc, rows = nr, file = path}
  texio.write_nl("log", string.format("librocade: wrote %s (%dx%d JSON)", path, nc, nr))
end


------------------------------------------------------------------------
-- Recipes
------------------------------------------------------------------------
-- A recipe is what the designer chose, not the woven cloth: the options
-- of a panel (with those of \lisetup before it), and the palettes,
-- styles and charts that the document declared and the panel uses.
-- \lirecipe writes one; the option recipe=<file> applies one. Options
-- are applied in the order in which they are written, so the objects of
-- a recipe keep their order (a key given twice keeps its last place).

local JNULL = setmetatable({}, {__tostring = function() return "null" end})
local objkeys = setmetatable({}, {__mode = "k"})   -- object -> ordered names

local function jobject()
  local o = {}
  objkeys[o] = {}
  return o
end

local function jset(o, k, v)
  local keys = objkeys[o]
  if o[k] ~= nil then
    for j = #keys, 1, -1 do if keys[j] == k then table.remove(keys, j) end end
  end
  keys[#keys + 1] = k
  o[k] = v
end

local function json_decode(s)
  local i, n = 1, #s
  local function err(msg) error(string.format("%s (character %d)", msg, i), 0) end
  local function ws() i = s:find("[^ \t\r\n]", i) or n + 1 end
  local esc = {['"'] = '"', ["\\"] = "\\", ["/"] = "/", b = "\b", f = "\f",
               n = "\n", r = "\r", t = "\t"}
  local function str()
    local out, j = {}, i + 1
    while true do
      local c = s:sub(j, j)
      if c == "" then err("unfinished string") end
      if c == '"' then i = j + 1; return table.concat(out) end
      if c == "\\" then
        local e = s:sub(j + 1, j + 1)
        if esc[e] then
          out[#out + 1] = esc[e]; j = j + 2
        elseif e == "u" then
          local cp = tonumber(s:sub(j + 2, j + 5), 16)
          if not cp then i = j; err("bad \\u escape") end
          j = j + 6
          if cp >= 0xD800 and cp <= 0xDBFF and s:sub(j, j + 1) == "\\u" then
            local lo = tonumber(s:sub(j + 2, j + 5), 16)
            if lo and lo >= 0xDC00 and lo <= 0xDFFF then
              cp = 0x10000 + (cp - 0xD800) * 0x400 + (lo - 0xDC00); j = j + 6
            end
          end
          out[#out + 1] = utf8.char(cp)
        else
          i = j; err("bad escape")
        end
      else
        local k = s:find('["\\]', j) or n + 1
        out[#out + 1] = s:sub(j, k - 1); j = k
      end
    end
  end
  local value
  value = function()
    ws()
    local c = s:sub(i, i)
    if c == "{" then
      local o = jobject()
      i = i + 1; ws()
      if s:sub(i, i) == "}" then i = i + 1; return o end
      while true do
        ws()
        if s:sub(i, i) ~= '"' then err("expected a name in quotes") end
        local k = str(); ws()
        if s:sub(i, i) ~= ":" then err("expected ':'") end
        i = i + 1
        jset(o, k, value())
        ws()
        local d = s:sub(i, i); i = i + 1
        if d == "}" then return o elseif d ~= "," then i = i - 1; err("expected ',' or '}'") end
      end
    elseif c == "[" then
      local a = {}
      i = i + 1; ws()
      if s:sub(i, i) == "]" then i = i + 1; return a end
      while true do
        a[#a + 1] = value()
        ws()
        local d = s:sub(i, i); i = i + 1
        if d == "]" then return a elseif d ~= "," then i = i - 1; err("expected ',' or ']'") end
      end
    elseif c == '"' then return str()
    elseif s:sub(i, i + 3) == "true" then i = i + 4; return true
    elseif s:sub(i, i + 4) == "false" then i = i + 5; return false
    elseif s:sub(i, i + 3) == "null" then i = i + 4; return JNULL
    else
      local num = s:match("^-?%d+%.?%d*[eE]?[-+]?%d*", i)
      if not num then err("unexpected character") end
      i = i + #num
      local v = tonumber(num)
      if not v then err("bad number") end
      return v
    end
  end
  local v = value(); ws()
  if i <= n then err("text after the end") end
  return v
end

-- The pretty JSON of a recipe: objects in their order, short lists on
-- one line.
local function recipe_json(v, ind)
  ind = ind or ""
  if v == JNULL then return "null" end
  local t = type(v)
  if t == "string" then
    return '"' .. v:gsub('\\', '\\\\'):gsub('"', '\\"'):gsub('\n', '\\n'):gsub('\t', '\\t') .. '"'
  elseif t == "number" then
    if math.type(v) == "integer" or v == math.floor(v) and math.abs(v) < 1e15 then
      return string.format("%d", v)
    end
    return string.format("%.10g", v)
  elseif t == "boolean" then
    return tostring(v)
  elseif objkeys[v] then
    local keys = objkeys[v]
    if #keys == 0 then return "{}" end
    local items, in2 = {}, ind .. "  "
    for _, k in ipairs(keys) do
      items[#items + 1] = in2 .. recipe_json(k) .. ": " .. recipe_json(v[k], in2)
    end
    return "{\n" .. table.concat(items, ",\n") .. "\n" .. ind .. "}"
  elseif t == "table" then
    if #v == 0 then return "[]" end
    local items, len, flat = {}, 0, true
    for j = 1, #v do
      if type(v[j]) == "table" and v[j] ~= JNULL then flat = false end
      items[j] = recipe_json(v[j], ind .. "  ")
      len = len + #items[j] + 2
    end
    if flat and len < 80 then return "[" .. table.concat(items, ", ") .. "]" end
    return "[\n" .. ind .. "  " .. table.concat(items, ",\n" .. ind .. "  ") .. "\n" .. ind .. "]"
  end
  return "null"
end

-- Text that goes from a recipe into TeX: no %, no #, balanced braces,
-- and no control sequence but a length (\linewidth, ...), so that a
-- recipe from elsewhere can only set options.
local recipe_lengths = {linewidth = true, textwidth = true, columnwidth = true,
  paperwidth = true, paperheight = true, textheight = true, hsize = true, vsize = true}
local function recipe_check(s, what)
  if s:find("[%%#]") then error(what .. " contains % or #", 0) end
  if s:find("\\[^%a]") or s:find("\\$") then error(what .. " contains TeX code", 0) end
  for cs in s:gmatch("\\(%a+)") do
    if not recipe_lengths[cs] then error(what .. " contains the command \\" .. cs, 0) end
  end
  local depth = 0
  for c in s:gmatch("[{}]") do
    depth = depth + (c == "{" and 1 or -1)
    if depth < 0 then break end
  end
  if depth ~= 0 then error(what .. " has unbalanced braces", 0) end
  return s
end

local function recipe_hex(v, what)
  if type(v) ~= "string" then error(what .. " is not a colour", 0) end
  local h = v:match("^#?(%x%x%x%x%x%x)$")
  if not h then error(what .. ": " .. v .. " is not a colour RRGGBB", 0) end
  return h:upper()
end

-- A JSON value as the value of an option. A colour "#RRGGBB" becomes a
-- colour defined for the purpose (in X.colours).
local function recipe_value(v, what, X)
  if v == true then return "true" elseif v == false then return "false" end
  if type(v) == "number" then
    if math.type(v) == "integer" or v == math.floor(v) and math.abs(v) < 1e15 then
      return string.format("%d", v)
    end
    return string.format("%.10g", v)
  end
  if type(v) == "string" then
    local h = v:match("^#(%x%x%x%x%x%x)$")
    if h then
      X.ncol = X.ncol + 1
      local k, name = X.ncol, ""
      repeat name = string.char(65 + (k - 1) % 26) .. name; k = (k - 1) // 26 until k == 0
      name = "LiRecipe" .. name
      X.colours[#X.colours + 1] = "\\definecolor{" .. name .. "}{HTML}{" .. h:upper() .. "}"
      return name
    end
    return recipe_check(v, what)
  end
  if type(v) == "table" and v ~= JNULL and not objkeys[v] then
    local items = {}
    for j, e in ipairs(v) do
      local t = recipe_value(e, what, X)
      if t:find(",") then t = "{" .. t .. "}" end
      items[j] = t
    end
    return table.concat(items, ", ")
  end
  error(what .. " cannot be an object or null", 0)
end

-- An ordered object of options as a key list for pgfkeys: null gives the
-- key alone (a style, or a key without a value).
local function recipe_keys(o, what, X)
  if not objkeys[o] then error(what .. " must be an object", 0) end
  local items = {}
  for _, k in ipairs(objkeys[o]) do
    recipe_check(k, what .. ": the name " .. k)
    if k:find("[{},=]") then error(what .. ": the name " .. k .. " is not an option", 0) end
    local v = o[k]
    if v == JNULL then
      items[#items + 1] = k
    else
      items[#items + 1] = k .. "={" .. recipe_value(v, what .. ": " .. k, X) .. "}"
    end
  end
  return table.concat(items, ", ")
end

local function recipe_load(path)
  local file = (kpse and kpse.find_file(path, "tex")) or path
  local f = io.open(file, "rb")
  if not f then error("cannot read the recipe " .. path, 0) end
  local text = f:read("a")
  f:close()
  local ok, R = pcall(json_decode, text)
  if not ok then error("the recipe " .. path .. " is not valid JSON: " .. R, 0) end
  if not objkeys[R] or R.format ~= "librocade-recipe" then
    error(path .. " is not a librocade recipe (\"format\": \"librocade-recipe\")", 0)
  end
  return R
end

local recipe_depth = 0
-- mode "declare" (\liimport): the palettes, styles and charts only
function M.recipe(path, mode)
  local ok, err = pcall(function()
    if recipe_depth > 8 then error("recipes read each other in a circle", 0) end
    local R = recipe_load(path)
    -- the version the recipe was written for; a design from another
    -- program may leave it out
    local rv = type(R.librocade) == "string" and R.librocade or nil
    local a1, b1 = (rv or ""):match("^(%d+)%.(%d+)")
    local a2, b2 = M.version:match("^(%d+)%.(%d+)")
    if rv and (a1 ~= a2 or b1 ~= b2) then
      texio.write_nl("term and log", string.format(
        "Package librocade Warning: The recipe %s was written by librocade %s; this is %s, so the cloth may differ.",
        path, rv, M.version))
    end
    local code, X = {}, {colours = {}, ncol = 0}
    if type(R.libraries) == "table" then
      for _, lib in ipairs(R.libraries) do
        if type(lib) == "string" and not token.is_defined("li@library@" .. lib) then
          error("it needs the library " .. lib .. ": add \\uselibrocadelibrary{" .. lib
                .. "} to the preamble", 0)
        end
      end
    end
    if objkeys[R.palettes] then
      for _, name in ipairs(objkeys[R.palettes]) do
        local P = R.palettes[name]
        recipe_check(name, "palette name")
        if not objkeys[P] or type(P.threads) ~= "table" or #P.threads < 1 then
          error("palette " .. name .. " needs a ground and a list of threads", 0)
        end
        local th = {}
        for j, c in ipairs(P.threads) do th[j] = recipe_hex(c, "palette " .. name) end
        code[#code + 1] = "\\DeclareLiPalette{" .. name .. "}{" .. recipe_hex(P.ground, "palette " .. name)
          .. "}{" .. table.concat(th, ",") .. "}"
      end
    end
    if objkeys[R.styles] then
      for _, name in ipairs(objkeys[R.styles]) do
        recipe_check(name, "style name")
        code[#code + 1] = "\\DeclareLiStyle{" .. name .. "}{"
          .. recipe_keys(R.styles[name], "style " .. name, X) .. "}"
      end
    end
    if objkeys[R.charts] then
      for _, name in ipairs(objkeys[R.charts]) do
        local C = R.charts[name]
        recipe_check(name, "chart name")
        if not objkeys[C] or type(C.rows) ~= "table" or #C.rows < 1 then
          error("chart " .. name .. " needs its rows", 0)
        end
        local rows = {}
        for j, row in ipairs(C.rows) do
          if type(row) ~= "string" or not row:match("^[^,%s\\%%#{}]+$") then
            error("chart " .. name .. ": row " .. j .. " is not a row of a chart", 0)
          end
          rows[j] = row
        end
        local info = {}
        if C.lattice ~= nil then info[#info + 1] = "lattice=" .. recipe_value(C.lattice, "chart " .. name, X) end
        if C.colours ~= nil then
          -- the colour of each symbol: a thread of the palette (1, 2, ...)
          -- or a colour "#RRGGBB"
          if not objkeys[C.colours] then error("chart " .. name .. ": colours must be an object", 0) end
          local map = {}
          for _, sym in ipairs(objkeys[C.colours]) do
            if not sym:match("^[abcdABCD]$") then
              error("chart " .. name .. ": colours: " .. sym .. " is not a symbol a, b, c or d", 0)
            end
            local v = C.colours[sym]
            if type(v) == "number" and v >= 1 and v == math.floor(v) then
              map[#map + 1] = sym .. "=" .. string.format("%d", v)
            elseif type(v) == "string" and v:match("^#?%x%x%x%x%x%x$") then
              map[#map + 1] = sym .. "=" .. v:gsub("^#", ""):upper()
            else
              error("chart " .. name .. ": colours: " .. sym .. " needs a thread number or a colour #RRGGBB", 0)
            end
          end
          info[#info + 1] = "colours={" .. table.concat(map, ", ") .. "}"
        end
        if C.category ~= nil then info[#info + 1] = "category={" .. recipe_value(C.category, "chart " .. name, X) .. "}" end
        if C.creator ~= nil then info[#info + 1] = "creator={" .. recipe_value(C.creator, "chart " .. name, X) .. "}" end
        code[#code + 1] = "\\DeclareLiChartFigure[" .. table.concat(info, ", ") .. "]{" .. name .. "}{"
          .. table.concat(rows, ", ") .. "}"
        -- a design drawn by hand (in the mini program, say) that is nearly
        -- mirror-symmetric: a warning names the cells that differ
        M.checkdesignsymmetry(name, table.concat(rows, ","), tostring(C.lattice or ""))
      end
    end
    if mode == "declare" then
      tex.sprint(table.concat(code))
      texio.write_nl("log", "librocade: imported the palettes, styles and charts of " .. path)
      return
    end
    local keys = R.options ~= nil and recipe_keys(R.options, "options", X) or ""
    for _, c in ipairs(X.colours) do code[#code + 1] = c end
    code[#code + 1] = "\\pgfqkeys{/li brocade}{" .. keys .. "}"
    recipe_depth = recipe_depth + 1
    tex.sprint(table.concat(code))
    tex.sprint("\\directlua{librocade.recipedone()}")
    texio.write_nl("log", "librocade: applied the recipe " .. path)
  end)
  if not ok then tex.error("librocade: recipe " .. path .. ": " .. err) end
end
function M.recipedone() recipe_depth = math.max(0, recipe_depth - 1) end

-- Writing: the options as TeX gave them (detokenized) back into JSON.
local function kv_split(s)
  local items, depth, start = {}, 0, 1
  for j = 1, #s do
    local c = s:sub(j, j)
    if c == "{" then depth = depth + 1
    elseif c == "}" then depth = depth - 1
    elseif c == "," and depth == 0 then items[#items + 1] = s:sub(start, j - 1); start = j + 1 end
  end
  items[#items + 1] = s:sub(start)
  return items
end
local function kv_trim(s) return (s:gsub("^%s+", ""):gsub("%s+$", "")) end
local function kv_unbrace(s)
  s = kv_trim(s)
  if s:sub(1, 1) == "{" and s:sub(-1) == "}" then
    local depth = 0
    for j = 1, #s do
      local c = s:sub(j, j)
      if c == "{" then depth = depth + 1 elseif c == "}" then depth = depth - 1 end
      if depth == 0 and j < #s then return s end
    end
    return kv_trim(s:sub(2, -2))
  end
  return s
end
local function kv_scalar(v)
  v = kv_unbrace(v):gsub("(\\%a+) ", "%1")
  if v == "true" then return true elseif v == "false" then return false end
  if v:match("^-?%d+$") then return math.tointeger(tonumber(v)) or tonumber(v) end
  if v:match("^-?%d*%.%d+$") then return tonumber(v) end
  return v
end
local function kv_value(v)
  local parts = kv_split(kv_unbrace(v))
  if #parts > 1 then
    local a = {}
    for _, p in ipairs(parts) do
      if kv_trim(p) ~= "" then a[#a + 1] = kv_scalar(p) end
    end
    return a
  end
  return kv_scalar(v)
end
-- an ordered object from a key list; recipe=<file> is replaced by the
-- options of that recipe (and its palettes, styles and charts kept in W)
local function kv_object(s, W, warn)
  local o = jobject()
  for _, item in ipairs(kv_split(s)) do
    item = kv_trim(item)
    if item ~= "" then
      local depth, eq = 0, nil
      for j = 1, #item do
        local c = item:sub(j, j)
        if c == "{" then depth = depth + 1 elseif c == "}" then depth = depth - 1
        elseif c == "=" and depth == 0 then eq = j; break end
      end
      local k = eq and kv_trim(item:sub(1, eq - 1)) or kv_unbrace(item)
      local v = eq and kv_value(item:sub(eq + 1)) or JNULL
      if k == "recipe" and type(v) == "string" and W then
        local ok, R = pcall(recipe_load, v)
        if ok then
          for _, part in ipairs({"palettes", "styles", "charts"}) do
            if objkeys[R[part]] then
              for _, n in ipairs(objkeys[R[part]]) do jset(W[part], n, R[part][n]) end
            end
          end
          if objkeys[R.options] then
            for _, n in ipairs(objkeys[R.options]) do jset(o, n, R.options[n]) end
          end
        else
          warn("the recipe " .. v .. " could not be read, so recipe=" .. v .. " is kept as it is")
          jset(o, k, v)
        end
      else
        local bad = false
        local function scan(x)
          if type(x) == "string" then
            for cs in x:gmatch("\\(%a+)") do if not recipe_lengths[cs] then bad = cs end end
          elseif type(x) == "table" and x ~= JNULL then
            for _, e in ipairs(x) do scan(e) end
          end
        end
        scan(v)
        if bad then
          warn("the option " .. k .. " uses the command \\" .. bad .. " and is left out")
        else
          jset(o, k, v)
        end
      end
    end
  end
  return o
end

------------------------------------------------------------------------
-- The artisans' review of a render (version 3.5)
------------------------------------------------------------------------
-- A review compares a render with a woven swatch at the same scale. Each
-- question has two ways to be wrong (lo, hi) and the change of a setting
-- that answers each: step is added to the setting (or, with factor, the
-- setting is multiplied by 1 + step). Questions without a key are
-- answered by hand (the palette, the fringe) and only noted.
local REVIEW = {
  {id = "bricks", key = "brick aspect", lo = 0.15, hi = -0.15, min = 1, max = 3, pinzi = true},
  {id = "ground", key = "grain cover", lo = -0.04, hi = 0.04, min = 0.6, max = 1},
  {id = "grains", key = "grain roundness", lo = 0.1, hi = -0.1, min = 0, max = 1},
  {id = "relief", key = "relief depth", lo = 0.25, hi = -0.2, factor = true, min = 0, max = 3},
  {id = "surface", key = "fibre density", lo = 0.5, hi = -0.5, factor = true, min = 0, max = 4},
  {id = "variation", key = "hand", lo = 0.15, hi = -0.15, min = 0, max = 1},
  {id = "colours"},
  {id = "fringe"},
}
M.REVIEW = REVIEW
local REVIEWTEXT = {
  en = {setting = "Setting", value = "Value", version = "librocade", lattice = "Lattice",
        spc = "Stitches per cm", material = "Material", hand = "Hand-woven variation (hand)",
        aspect = "Brick aspect", cover = "Grain cover", round = "Grain roundness",
        relief = "Relief depth", fibre = "Fibre density", seed = "Seed",
        none = "No change suggested: every answer is ``about right'' or blank.",
        sugg = "Suggested settings for the next render:", note = "To do by hand:",
        colours = "colours %s: match the palette to the yarn (sample a photograph taken with a grey card)",
        fringe = "fringe %s: change fringe or fringe-style",
        words = {colours = {"too dull", "too bright"}, fringe = {"too sparse", "too dense"}},
        lo = "too low", hi = "too high"},
  zh = {setting = "设置", value = "取值", version = "librocade 版本", lattice = "格纸",
        spc = "每厘米针数", material = "材料", hand = "手织变化（hand）",
        aspect = "砖的长宽比", cover = "纱粒覆盖", round = "纱粒圆润度",
        relief = "凸起深度", fibre = "纤维密度", seed = "种子",
        none = "无需修改：所有回答都是“合适”或未填。",
        sugg = "下次渲染建议的设置：", note = "需手动处理：",
        colours = "颜色%s：请按纱线调整调色板（用放了灰卡的照片取色）",
        fringe = "流苏%s：请修改 fringe 或 fringe-style",
        words = {colours = {"太暗淡", "太鲜艳"}, fringe = {"太稀", "太密"}},
        lo = "偏低", hi = "偏高"},
}
-- the settings of the last cloth that a review can change, resolved
local function reviewsettings(o)
  local Lc = M.last or {}
  local gc = Lc.graincover
  local cover = type(gc) == "table" and gc[1] or tonumber(gc)
  return {
    version = M.version, lattice = Lc.lattice or "square",
    spc = Lc.p and (1 / (Lc.p * (Lc.b or 1))) or nil, material = Lc.material or "cotton",
    hand = Lc.hand, ["brick aspect"] = tonumber(o.aspect) or Lc.aspect,
    ["grain cover"] = cover, ["grain cover across"] = type(gc) == "table" and gc[2] or cover,
    ["grain roundness"] = Lc.grainround,
    ["relief depth"] = tonumber(o.relief), ["fibre density"] = tonumber(o.fibre),
  }
end
local function fmtset(v)
  if type(v) == "number" then
    local t = string.format("%.3f", v):gsub("0+$", ""):gsub("%.$", "")
    return t
  end
  return tostring(v or "--")
end
-- \lireviewsettings: the table of settings on the review sheet
function M.reviewsettings(o)
  local T = REVIEWTEXT[o.lang] or REVIEWTEXT.en
  local V = reviewsettings(o)
  local rows = {{T.version, V.version}, {T.lattice, V.lattice},
    {T.spc, V.spc}, {T.material, V.material}, {T.hand, V.hand}}
  if V.lattice == "pinzi" then rows[#rows + 1] = {T.aspect, V["brick aspect"]} end
  rows[#rows + 1] = {T.cover, V["grain cover"]}
  rows[#rows + 1] = {T.round, V["grain roundness"]}
  rows[#rows + 1] = {T.relief, V["relief depth"]}
  rows[#rows + 1] = {T.fibre, V["fibre density"]}
  local out = {"\\begin{tabular}{@{}l@{\\quad}l@{}}"}
  for _, r in ipairs(rows) do
    out[#out + 1] = r[1] .. " & \\texttt{" .. fmtset(r[2]) .. "}\\\\"
  end
  out[#out + 1] = "\\end{tabular}"
  tex.sprint(table.concat(out))
end
-- \lireview{<file>}: the review as a JSON file, to be filled in from the
-- sheet: the settings of the render, the options that make it, the
-- questions with their answers (null until answered: "lo", "ok" or "hi")
-- and the change of setting that each answer asks for
function M.reviewwrite(path, raw, o)
  local V = reviewsettings(o)
  local R = jobject()
  jset(R, "format", "librocade-review")
  jset(R, "format_version", 1)
  jset(R, "librocade", M.version)
  local who = jobject()
  for _, k in ipairs({"reviewer", "date", "cloth", "loom", "yarn", "ends_per_cm", "picks_per_cm"}) do
    jset(who, k, "")
  end
  jset(R, "about", who)
  local set = jobject()
  for _, k in ipairs({"lattice", "spc", "material", "hand", "brick aspect", "grain cover",
                      "grain cover across", "grain roundness", "relief depth", "fibre density"}) do
    if V[k] ~= nil then jset(set, k == "spc" and "stitches per cm" or k, V[k]) end
  end
  jset(R, "settings", set)
  jset(R, "options", raw or "")
  -- the recipe of the cloth reviewed, when one was written (version 3.5:
  -- a review is a record kept beside its recipe)
  if M.lastrecipe then jset(R, "recipe", M.lastrecipe) end
  local qs = {}
  for _, q in ipairs(REVIEW) do
    if not (q.pinzi and V.lattice ~= "pinzi") then
      local e = jobject()
      jset(e, "id", q.id)
      jset(e, "answer", JNULL)
      if q.key then
        jset(e, "key", q.key)
        jset(e, "lo", q.lo); jset(e, "hi", q.hi)
        if q.factor then jset(e, "factor", true) end
      end
      qs[#qs + 1] = e
    end
  end
  jset(R, "questions", qs)
  jset(R, "notes", "")
  local f = io.open(path, "wb")
  if not f then tex.error("librocade: cannot write the review " .. path); return end
  f:write(recipe_json(R), "\n")
  f:close()
  texio.write_nl("log", "librocade: wrote the review " .. path)
  M.lastreview = path
end
-- the name of a review kept beside the last recipe: <recipe>-review.json
function M.reviewname()
  local base = M.lastrecipe and M.lastrecipe:gsub("%.json$", "") or "librocade"
  tex.sprint(-2, base .. "-review.json")
end
-- the changes a filled review asks for: a list of {key, old, new} and a
-- list of notes; R is the decoded review
local function reviewchanges(R)
  local set = type(R.settings) == "table" and R.settings or {}
  local changes, notes = {}, {}
  for _, q in ipairs(type(R.questions) == "table" and R.questions or {}) do
    local a = type(q.answer) == "string" and q.answer:lower() or nil
    if a == "lo" or a == "hi" then
      local def
      for _, d in ipairs(REVIEW) do if d.id == q.id then def = d end end
      local key = q.key or (def and def.key)
      local step = tonumber(q[a]) or (def and def[a])
      local old = key and tonumber(set[key])
      if key and step and old then
        local new = (q.factor or (def and def.factor)) and old * (1 + step) or old + step
        if def and def.min then new = math.max(def.min, math.min(def.max, new)) end
        changes[#changes + 1] = {key = key, old = old, new = new}
      else
        notes[#notes + 1] = {id = q.id, answer = a}
      end
    end
  end
  return changes, notes
end
M.testing.reviewchanges = reviewchanges
-- \lireviewsuggest{<file>}: reads a filled review, typesets the settings
-- it suggests, and keeps them as the style "review suggestions"
function M.reviewsuggest(path, lang)
  local T = REVIEWTEXT[lang] or REVIEWTEXT.en
  local f = io.open(path, "rb")
  if not f then tex.error("librocade: cannot read the review " .. path); return end
  local text = f:read("*a"); f:close()
  local ok, R = pcall(json_decode, text)
  if not ok or type(R) ~= "table" then tex.error("librocade: the review " .. path .. " is not JSON"); return end
  local changes, notes = reviewchanges(R)
  local kv = {}
  for _, c in ipairs(changes) do kv[#kv + 1] = c.key .. "=" .. fmtset(c.new) end
  token.set_macro("li@reviewstyle", table.concat(kv, ", "), "global")
  if #changes == 0 and #notes == 0 then tex.sprint(T.none); return end
  local out = {}
  if #changes > 0 then
    out[#out + 1] = T.sugg .. "\\par\\nopagebreak\\noindent\\texttt{"
    local items = {}
    for _, c in ipairs(changes) do
      items[#items + 1] = c.key:gsub(" ", "-") .. "=" .. fmtset(c.new)
        .. " (" .. fmtset(c.old) .. ")"
    end
    out[#out + 1] = table.concat(items, ", ") .. "}\\par"
  end
  if #notes > 0 then
    out[#out + 1] = "\\noindent " .. T.note .. " "
    local items = {}
    for _, n in ipairs(notes) do
      local fmt = T[n.id]
      local w = T.words[n.id]
      local word = w and w[n.answer == "lo" and 1 or 2] or (n.answer == "lo" and T.lo or T.hi)
      items[#items + 1] = fmt and string.format(fmt, word) or (n.id .. ": " .. word)
    end
    out[#out + 1] = table.concat(items, (lang == "zh") and "；" or "; ") .. "\\par"
  end
  tex.sprint(table.concat(out))
end

-- Frozen presets (version 3.5). An accepted review is frozen as a preset:
-- the material settings after the changes the review asks for, with the
-- version of librocade, the review and its reviewer, and a checksum of the
-- settings, so that a preset changed by hand after freezing is noticed.
-- Only settings of the drawing go into a preset; a change of the brick
-- aspect changes the chart, and is recorded but not applied by it.
local PRESETKEYS = {"material", "hand", "grain cover", "grain roundness", "relief depth", "fibre density"}
local function presetsum(set)
  local parts = {}
  for _, k in ipairs(PRESETKEYS) do
    local v = set[k]
    if v ~= nil and v ~= JNULL then parts[#parts + 1] = k .. "=" .. tostring(v) end
  end
  return string.format("%08x", crc32(table.concat(parts, ";")))
end
function M.reviewaccept(reviewpath, presetpath, name)
  local f = io.open(reviewpath, "rb")
  if not f then tex.error("librocade: cannot read the review " .. reviewpath); return end
  local text = f:read("*a"); f:close()
  local ok, R = pcall(json_decode, text)
  if not ok or type(R) ~= "table" then tex.error("librocade: the review " .. reviewpath .. " is not JSON"); return end
  local set = type(R.settings) == "table" and R.settings or {}
  local changes = reviewchanges(R)
  local new = {}
  for _, k in ipairs(PRESETKEYS) do new[k] = set[k] end
  local across = tonumber(set["grain cover across"])
  local design = jobject()
  for _, c in ipairs(changes) do
    if c.key == "brick aspect" then
      jset(design, "brick aspect", tonumber(fmtset(c.new)))
    else
      if c.key == "grain cover" and across then across = across + (c.new - c.old) end
      new[c.key] = tonumber(fmtset(c.new))
    end
  end
  local P = jobject()
  jset(P, "format", "librocade-preset")
  jset(P, "format_version", 1)
  jset(P, "name", name)
  jset(P, "librocade", M.version)
  jset(P, "frozen", os.date("!%Y-%m-%d", tonumber(os.getenv("SOURCE_DATE_EPOCH") or "") or os.time()))
  jset(P, "review", reviewpath)
  local who = type(R.about) == "table" and R.about.reviewer or ""
  if who and who ~= "" then jset(P, "reviewer", who) end
  local S = jobject()
  for _, k in ipairs(PRESETKEYS) do
    local v = new[k]
    if v ~= nil and v ~= JNULL then
      if k == "grain cover" and across then
        jset(S, k, {tonumber(fmtset(v)), tonumber(fmtset(across))})
      else
        jset(S, k, (type(v) == "number") and tonumber(fmtset(v)) or v)
      end
    end
  end
  jset(P, "settings", S)
  if #objkeys[design] > 0 then jset(P, "design_changes_not_applied", design) end
  local flat = {}
  for _, k in ipairs(PRESETKEYS) do
    local v = S[k]
    if type(v) == "table" then v = fmtset(v[1]) .. "," .. fmtset(v[2]) end
    flat[k] = v
  end
  jset(P, "checksum", presetsum(flat))
  local g = io.open(presetpath, "wb")
  if not g then tex.error("librocade: cannot write the preset " .. presetpath); return end
  g:write(recipe_json(P), "\n")
  g:close()
  texio.write_nl("log", "librocade: froze the preset " .. presetpath)
end
-- preset=<file>: the keys of a frozen preset, as an option list
function M.presetkeys(path)
  local f = io.open(path, "rb")
  if not f then
    local kp = kpse and kpse.find_file and kpse.find_file(path)
    if kp then f = io.open(kp, "rb") end
  end
  if not f then tex.error("librocade: cannot read the preset " .. path); return end
  local text = f:read("*a"); f:close()
  local ok, P = pcall(json_decode, text)
  if not ok or type(P) ~= "table" or P.format ~= "librocade-preset" then
    tex.error("librocade: " .. path .. " is not a librocade preset"); return
  end
  local S = type(P.settings) == "table" and P.settings or {}
  local kv, flat = {}, {}
  for _, k in ipairs(PRESETKEYS) do
    local v = S[k]
    if v ~= nil and v ~= JNULL then
      if type(v) == "table" then
        kv[#kv + 1] = k .. "={" .. fmtset(v[1]) .. "," .. fmtset(v[2]) .. "}"
        flat[k] = fmtset(v[1]) .. "," .. fmtset(v[2])
      else
        kv[#kv + 1] = k .. "=" .. fmtset(v)
        flat[k] = (type(v) == "number") and tonumber(fmtset(v)) or v
      end
    end
  end
  if P.checksum and P.checksum ~= presetsum(flat) then
    texio.write_nl("term and log", "Package librocade Warning: the preset " .. path
      .. " was changed after it was frozen (its checksum differs).")
  end
  token.set_macro("li@presetkeys", table.concat(kv, ", "))
end

-- richwindow(w): the square window of side w cm (on the page, at the size
-- of the cloth) that holds the most pattern stitches of the last cloth;
-- \li@asdx and \li@asdy are the offsets of its middle from the middle of
-- the cloth, in cm (version 3.5, for close-ups)
function M.richwindow(w)
  local Lc = M.last
  token.set_macro("li@asdx", "0"); token.set_macro("li@asdy", "0")
  if not Lc or not Lc.grid or not Lc.P then return end
  local nc, nr, grid, isg = Lc.nc, Lc.nr, Lc.grid, Lc.isground
  local cw, rh = Lc.P * (Lc.aspect or 1), Lc.P
  local ncw, nrw = max(1, min(nc, floor(w / cw))), max(1, min(nr, floor(w / rh)))
  -- prefix sums of the pattern stitches
  local S = {}
  for c = 0, nc do S[c * (nr + 1)] = 0 end
  for r = 0, nr do S[r] = 0 end
  for c = 1, nc do
    for r = 1, nr do
      local v = grid[(c - 1) * nr + (r - 1)]
      local p = (v and not isg[v]) and 1 or 0
      S[c * (nr + 1) + r] = p + S[(c - 1) * (nr + 1) + r] + S[c * (nr + 1) + r - 1] - S[(c - 1) * (nr + 1) + r - 1]
    end
  end
  local best, bc, br, bd = -1, 0, 0, math.huge
  for c0 = 0, nc - ncw do
    for r0 = 0, nr - nrw do
      local c1, r1 = c0 + ncw, r0 + nrw
      local n = S[c1 * (nr + 1) + r1] - S[c0 * (nr + 1) + r1] - S[c1 * (nr + 1) + r0] + S[c0 * (nr + 1) + r0]
      local d = (c0 + ncw / 2 - nc / 2) ^ 2 + (r0 + nrw / 2 - nr / 2) ^ 2
      if n > best or (n == best and d < bd) then best, bc, br, bd = n, c0, r0, d end
    end
  end
  local dx = (bc + ncw / 2 - nc / 2) * cw
  local dy = (br + nrw / 2 - nr / 2) * rh
  token.set_macro("li@asdx", string.format("%.4f", dx))
  token.set_macro("li@asdy", string.format("%.4f", dy))
end

function M.recipewrite(path, raw, o)
  o = o or {}
  local function warn(msg)
    texio.write_nl("term and log", "Package librocade Warning: \\lirecipe: " .. msg .. ".")
  end
  if raw == nil or raw == "" then
    warn("no panel yet; " .. path .. " was not written")
    return
  end
  local W = {palettes = jobject(), styles = jobject(), charts = jobject()}
  local options = kv_object(raw, W, warn)
  -- the names the panel uses: values, keys alone, and the figures woven
  local used = {}
  local function collect(x)
    if type(x) == "string" then used[x] = true
    elseif type(x) == "table" and x ~= JNULL and not objkeys[x] then
      for _, e in ipairs(x) do collect(e) end
    end
  end
  local function walk(obj)
    for _, k in ipairs(objkeys[obj]) do
      local v = obj[k]
      if v == JNULL then used[k] = true else collect(v) end
    end
  end
  walk(options)
  if M.last and M.last.figures then
    for _, fg in ipairs(M.last.figures) do used[fg.name] = true end
  end
  -- styles of the document that the panel names (and those they name)
  local queue = {}
  for k in pairs(used) do queue[#queue + 1] = k end
  table.sort(queue)
  local qi = 1
  while qi <= #queue do
    local k = queue[qi]; qi = qi + 1
    if token.is_defined("li@docstyle@" .. k) and W.styles[k] == nil then
      local so = kv_object(macro("li@style@" .. k), nil, warn)
      jset(W.styles, k, so)
      for _, n in ipairs(objkeys[so]) do
        if so[n] == JNULL then used[n] = true; queue[#queue + 1] = n
        else collect(so[n]) end
      end
    end
  end
  local names = {}
  for k in pairs(used) do names[#names + 1] = k end
  table.sort(names)
  for _, k in ipairs(names) do
    if token.is_defined("li@docpal@" .. k) and W.palettes[k] == nil then
      local g, t = macro("li@palette@" .. k):match("{(%x+)}%s*{([^}]*)}")
      if g then
        local th = {}
        for h in t:gmatch("%x%x%x%x%x%x") do th[#th + 1] = h:upper() end
        local P = jobject()
        jset(P, "ground", g:upper()); jset(P, "threads", th)
        jset(W.palettes, k, P)
      end
    end
    if token.is_defined("li@docchart@" .. k) and W.charts[k] == nil then
      local C = jobject()
      local lat = macro("li@chartlat@" .. k)
      if lat ~= "" then jset(C, "lattice", lat) end
      local cls, cat = macro("li@figclass@" .. k), macro("li@figcategory@" .. k)
      if cls ~= "" then jset(C, "category", cls .. (cat ~= "" and ("/" .. cat) or "")) end
      local cr = macro("li@figcreator@" .. k)
      if cr ~= "" then jset(C, "creator", cr) end
      local cm = macro("li@figcolmap@" .. k)
      if cm ~= "" then
        local map = jobject()
        for sym, v in cm:gmatch("([abcdABCD])%s*=%s*([%w#]+)") do
          local n = tonumber(v)
          if n and #v < 6 then jset(map, sym, math.tointeger(n) or n)
          else jset(map, sym, "#" .. v:gsub("^#", ""):upper()) end
        end
        jset(C, "colours", map)
      end
      local rows = {}
      for row in macro("li@chartrows@" .. k):gmatch("[^,%s]+") do rows[#rows + 1] = row end
      jset(C, "rows", rows)
      jset(W.charts, k, C)
    end
  end
  -- the libraries that provide the palettes, styles and figures it names
  local libs, seen = {}, {}
  for _, k in ipairs(names) do
    local lib = macro("li@libof@" .. k)
    if lib ~= "" and not seen[lib] then seen[lib] = true; libs[#libs + 1] = lib end
  end
  table.sort(libs)
  local R = jobject()
  jset(R, "format", "librocade-recipe")
  jset(R, "format_version", 1)
  jset(R, "librocade", M.version)
  jset(R, "title", o.title or "librocade cloth")
  jset(R, "libraries", libs)
  for _, part in ipairs({"palettes", "styles", "charts"}) do
    if #objkeys[W[part]] > 0 then jset(R, part, W[part]) end
  end
  jset(R, "options", options)
  -- the provenance of the figures woven (version 3.5): for each, its
  -- relation to its source, the source, whose guidance informed it and
  -- its creator, as far as they are recorded
  local prov = {}
  for _, fg in ipairs(distinctfigures(M.last)) do
    local e = jobject()
    jset(e, "figure", fg.name)
    if fg.relation and PROVKIND[fg.relation] then jset(e, "kind", PROVKIND[fg.relation]) end
    for _, k in ipairs({"relation", "source", "guidance", "creator"}) do
      if fg[k] and fg[k] ~= "" then jset(e, k, fg[k]) end
    end
    jset(e, "by", (fg.creator and fg.creator ~= "") and fg.creator or "librocade authors")
    if fg.liname and fg.liname ~= "" then jset(e, "li_name", fg.liname) end
    if not (fg.guidance and fg.guidance ~= "") then jset(e, "guidance", "not recorded") end
    prov[#prov + 1] = e
  end
  if #prov > 0 then jset(R, "provenance", prov) end
  local f = io.open(path, "wb")
  if not f then
    tex.error("librocade: cannot write the recipe " .. path)
    return
  end
  f:write(recipe_json(R), "\n")
  f:close()
  texio.write_nl("log", "librocade: wrote the recipe " .. path)
  M.lastrecipe = path
end


-- \lidrawdown: the drawdown of a WIF (any WIF, from librocade or from
-- weaving software): at each crossing the warp end if it is raised, the
-- weft otherwise. Pick 1 at the bottom, end 1 at the left.
-- o: cell (the width of an end, a TeX dimension), width (of the whole
-- drawdown, instead of cell), aspect (the width of an end over the height
-- of a pick), e0, e1, p0, p1 (1-based ranges, 0 for all), grid
function M.drawdown(path, o)
  o = o or {}
  local f = io.open(path, "rb")
  if not f then
    local k = kpse.find_file(path)
    if k then f = io.open(k, "rb") end
  end
  if not f then
    tex.error("librocade: cannot read the WIF file " .. path)
    return
  end
  local data, sec = {}, nil
  for line in f:lines() do
    line = line:gsub("\r", "")
    local s = line:match("^%s*%[(.-)%]%s*$")
    if s then
      sec = s:upper()
      data[sec] = data[sec] or {}
    elseif sec and not line:match("^%s*;") then
      local k, v = line:match("^%s*([^=]-)%s*=%s*(.-)%s*$")
      if k then
        k = k:upper()
        -- (a pick given on several lines, as AdaCAD reads them: the
        -- shafts or treadles of all of them)
        local old = data[sec][k]
        if old and old ~= "" and (sec == "LIFTPLAN" or sec == "TREADLING") then v = old .. "," .. v end
        data[sec][k] = v
      end
    end
  end
  f:close()
  local function get(s, k) return data[s] and data[s][k] end
  local function list(v)
    local t = {}
    for x in tostring(v or ""):gmatch("[^,%s]+") do t[#t + 1] = tonumber(x) end
    return t
  end
  local function truth(v, d)
    if v == nil then return d end
    v = v:lower()
    return v == "true" or v == "yes" or v == "on" or v == "1"
  end
  local ends = tonumber(get("WARP", "THREADS")) or 0
  local npicks = tonumber(get("WEFT", "THREADS")) or 0
  if ends == 0 or npicks == 0 then
    tex.error("librocade: " .. path .. " gives no warp or no weft threads")
    return
  end
  local range = list(get("COLOR PALETTE", "RANGE") or "0,255")
  local lo, hi = range[1] or 0, range[2] or 255
  if hi <= lo then hi = lo + 1 end
  local ctab = {}
  for k, v in pairs(data["COLOR TABLE"] or {}) do
    local c = list(v)
    if #c >= 3 then
      ctab[tonumber(k)] = {(c[1] - lo) / (hi - lo), (c[2] - lo) / (hi - lo), (c[3] - lo) / (hi - lo)}
    end
  end
  local warpdef = ctab[tonumber(get("WARP", "COLOR") or "")] or {0.15, 0.15, 0.2}
  local weftdef = ctab[tonumber(get("WEFT", "COLOR") or "")] or {0.85, 0.82, 0.75}
  local warpcol, weftcol = {}, {}
  for g = 1, ends do
    warpcol[g] = ctab[tonumber(get("WARP COLORS", tostring(g)) or "")] or warpdef
  end
  for p = 1, npicks do
    weftcol[p] = ctab[tonumber(get("WEFT COLORS", tostring(p)) or "")] or weftdef
  end
  local thread = {}
  for g = 1, ends do thread[g] = list(get("THREADING", tostring(g))) end
  -- a file whose end 1 is at the right, or pick 1 at the top (librocade's
  -- files for AdaCAD say so): drawn as the cloth, end 1 at the left and
  -- pick 1 at the bottom
  local mirror = (tostring(get("PRIVATE LIBROCADE ORIENTATION", "END 1") or ""):lower() == "right")
  local flip = (tostring(get("PRIVATE LIBROCADE ORIENTATION", "PICK 1") or ""):lower() == "top")
  local rising = truth(get("WEAVING", "RISING SHED"), true)
  local raised = {}
  local liftplan = truth(get("CONTENTS", "LIFTPLAN"), false) or (data["LIFTPLAN"] ~= nil
    and data["TREADLING"] == nil)
  for p = 1, npicks do
    local set = {}
    if liftplan then
      for _, s in ipairs(list(get("LIFTPLAN", tostring(p)))) do set[s] = true end
    else
      for _, t in ipairs(list(get("TREADLING", tostring(p)))) do
        for _, s in ipairs(list(get("TIEUP", tostring(t)))) do set[s] = true end
      end
    end
    raised[p] = set
  end
  if mirror then
    local t, c = {}, {}
    for g = 1, ends do t[g], c[g] = thread[ends - g + 1], warpcol[ends - g + 1] end
    thread, warpcol = t, c
  end
  if flip then
    local r, c = {}, {}
    for p = 1, npicks do r[p], c[p] = raised[npicks - p + 1], weftcol[npicks - p + 1] end
    raised, weftcol = r, c
  end
  local e0 = max(1, floor(o.e0 or 1)); local e1 = floor(o.e1 or 0)
  if e1 <= 0 or e1 > ends then e1 = ends end
  local p0 = max(1, floor(o.p0 or 1)); local p1 = floor(o.p1 or 0)
  if p1 <= 0 or p1 > npicks then p1 = npicks end
  local function bp(d) return d and (tex.sp(d) / 65536 * 72 / 72.27) or nil end
  local aspect = tonumber(o.aspect) or 1
  if aspect <= 0 then aspect = 1 end
  local cw = bp(o.cell) or 3.4
  if o.width and o.width ~= "" then cw = bp(o.width) / (e1 - e0 + 1) end
  local ch = cw / aspect
  local groups, order = {}, {}
  local function add(col, s)
    local k = ckey(col)
    if not groups[k] then groups[k] = {}; order[#order + 1] = k end
    local g = groups[k]
    g[#g + 1] = s
  end
  for p = p0, p1 do
    local y = (p - p0) * ch
    local g = e0
    local function face(e)
      local up = false
      for _, s in ipairs(thread[e]) do if raised[p][s] then up = true break end end
      if not rising then up = not up end
      return up and warpcol[e] or weftcol[p]
    end
    local cur, start = face(g), g
    for e = e0 + 1, e1 + 1 do
      local c = (e <= e1) and face(e) or nil
      if c ~= cur then
        add(cur, rect((start - e0) * cw, y, (e - start) * cw, ch))
        cur, start = c, e
      end
    end
  end
  local out = {}
  for _, k in ipairs(order) do out[#out + 1] = k .. " rg " .. table.concat(groups[k], " ") .. " f" end
  local W, H = (e1 - e0 + 1) * cw, (p1 - p0 + 1) * ch
  if o.grid then
    local gl = {}
    for e = 0, e1 - e0 + 1 do gl[#gl + 1] = seg(e * cw, 0, e * cw, H) end
    for p = 0, p1 - p0 + 1 do gl[#gl + 1] = seg(0, p * ch, W, p * ch) end
    out[#out + 1] = "0.6 G 0.1 w " .. table.concat(gl, " ") .. " S"
  end
  out[#out + 1] = "0 G 0.4 w " .. rect(0, 0, W, H) .. " S"
  M.lastdrawdown = {ends = ends, picks = npicks, shafts = tonumber(get("WEAVING", "SHAFTS")) or 0}
  tex.sprint(string.format("\\begin{tikzpicture}\\useasboundingbox (0bp,0bp) rectangle (%sbp,%sbp);",
    f3(W), f3(H)))
  tex.sprint("\\csname pgfsys@invoke\\endcsname{q " .. table.concat(out, " ") .. " Q}\\end{tikzpicture}")
end

-- Smooth (vector) rendering: the paths are drawn as usual and also
-- captured, so that the seed lattice can still find the empty cloth.
-- Writes \LiSeedStitch commands (colours LiSeed<k>) for the seeds that fit.
function M.seedpoints(x0, y0, x1, y1, spacing, margin, size, ground, colours, centre, mirror)
  if not state then return end
  local q = {kind = "seeds", box = {x0, y0, x1, y1}, spacing = spacing,
             margin = margin, size = size, ground = ground, colours = colours, centred = centre,
             mirror = mirror}
  local P = state.P
  local out = {}
  for _, pt in ipairs(weave(state, q)) do
    local off = roff(state.lattice, pt.r)
    out[#out + 1] = string.format("\\LiSeedStitch{LiSeed%d}{%.5f}{%.5f}{%d}",
      pt.k - 1, state.x0 + (pt.c + 0.5 + off) * P, state.y0 + (pt.r + 0.5) * P, size)
  end
  tex.sprint(table.concat(out))
end

------------------------------------------------------------------------
-- Stitch shaders
------------------------------------------------------------------------
-- A stitch shader is a motif written as a function of the stitch
-- position, like a fragment shader evaluated at every pixel. It receives
-- x, y (stitch units from its origin; stitch centres lie on integers),
-- i, j (the same, rounded) and a table P of parameters, and returns the
-- colour of that stitch: 0 or nil leaves it, k >= 1 is thread colour k
-- (cyclically), -1 the ground and -2 the pane ground. The functions
-- below are visible inside a shader without a prefix.

local L = {}
for _, k in ipairs({"abs", "floor", "ceil", "sqrt", "sin", "cos", "exp",
                    "log", "pi", "huge"}) do L[k] = math[k] end
L.min, L.max = math.min, math.max
-- atan2 with signed zeros made positive, so that a half-turn of the
-- origin (-0, -0) gives the same angle as the origin itself
L.atan2 = function(y, x) return math.atan(y + 0.0, x + 0.0) end
L.tau = 2 * math.pi

function L.mod(a, b) return a - b * floor(a / b) end
function L.fract(a) return a - floor(a) end
function L.round(a) return floor(a + 0.5) end
function L.clamp(v, a, b) return v < a and a or (v > b and b or v) end
function L.mix(a, b, t) return a + (b - a) * t end
function L.step(e, x) return x < e and 0 or 1 end
function L.smoothstep(a, b, x)
  local t = L.clamp((x - a) / (b - a), 0, 1)
  return t * t * (3 - 2 * t)
end
function L.sign(x) return x > 0 and 1 or (x < 0 and -1 or 0) end
function L.odd(n) return floor(n) % 2 == 1 end
function L.even(n) return floor(n) % 2 == 0 end

-- the three metrics of the loom: diamonds, squares and circles
function L.l1(x, y) return abs(x) + abs(y) end
function L.linf(x, y) return math.max(abs(x), abs(y)) end
function L.l2(x, y) return sqrt(x * x + y * y) end
L.length = L.l2
function L.norm(x, y, p)
  if p == 1 or p == "l1" then return L.l1(x, y) end
  if p == 2 or p == "l2" then return L.l2(x, y) end
  return L.linf(x, y)
end

-- signed distance functions (after I. Quilez, "2D distance functions")
function L.sdCircle(x, y, r) return L.l2(x, y) - r end
function L.sdBox(x, y, bx, by)
  local dx, dy = abs(x) - bx, abs(y) - by
  return L.l2(math.max(dx, 0), math.max(dy, 0)) + math.min(math.max(dx, dy), 0)
end
function L.sdDiamond(x, y, r) return (abs(x) + abs(y) - r) / sqrt(2) end
function L.sdSegment(px, py, ax, ay, bx, by)
  local pax, pay, bax, bay = px - ax, py - ay, bx - ax, by - ay
  local h = L.clamp((pax * bax + pay * bay) / (bax * bax + bay * bay), 0, 1)
  return L.l2(pax - bax * h, pay - bay * h)
end
function L.sdTriangle(x, y, r)            -- equilateral, apex up
  local k = sqrt(3)
  x = abs(x) - r; y = y + r / k
  if x + k * y > 0 then x, y = (x - k * y) / 2, (-k * x - y) / 2 end
  x = x - L.clamp(x, -2 * r, 0)
  return -L.l2(x, y) * L.sign(y)
end
function L.sdRing(x, y, r, w) return abs(L.l2(x, y) - r) - w / 2 end

-- operators on distances
function L.union(a, b) return math.min(a, b) end
function L.intersect(a, b) return math.max(a, b) end
function L.subtract(a, b) return math.max(a, -b) end
function L.smin(a, b, k)
  local h = math.max(k - abs(a - b), 0) / k
  return math.min(a, b) - h * h * k * 0.25
end
function L.onion(d, w) return abs(d) - w end
function L.inside(d) return d <= 0.5 end  -- a distance in stitches -> on/off

-- domain operations: they return new coordinates
function L.rep(x, p) return x - p * floor(x / p + 0.5) end   -- centred repeat
function L.cell(x, p) return floor(x / p + 0.5) end           -- its index
function L.rot90(x, y, k)
  k = floor(k) % 4
  for _ = 1, k do x, y = -y, x end
  return x, y
end
function L.polar(x, y, n)              -- fold into one of n equal sectors
  local a = L.atan2(y, x)
  local s = L.tau / n
  a = a - s * floor(a / s + 0.5)
  local r = L.l2(x, y)
  return r * math.cos(a), r * math.sin(a)
end

-- Archimedean spiral in any metric: 1 on the spiral line, 0 between.
-- With pitch 2 in the max metric it is the square spiral of the running
-- key: on where fract(max(|x|,|y|)/2 - theta/(2 pi)) < 1/2.
function L.spiral(x, y, pitch, metric, turn)
  local r = L.norm(x, y, metric or "linf")
  local th = L.fract(L.atan2(y, x) / L.tau * (turn or 1))
  return L.fract(r / (pitch or 2) - th) < 0.5 and 1 or 0
end

-- the seven frieze groups (IUC names; Conway's names in brackets),
-- period p along x: fold (x, y) into the fundamental cell
function L.frieze(x, y, p, g)
  if g == "p1" then return L.rep(x, p), y                  -- hop
  elseif g == "p11m" then return L.rep(x, p), abs(y)       -- jump
  elseif g == "p1m1" then return abs(L.rep(x, p)), y       -- sidle
  elseif g == "p2mm" then return abs(L.rep(x, p)), abs(y)  -- spinning jump
  end
  local q = p / 2
  local k = floor(x / q + 0.5)
  local u = x - k * q
  local odd = k % 2 == 1
  if g == "p11g" then return u, odd and -y or y            -- step
  elseif g == "p2" then                                    -- spinning hop
    if odd then return -u, -y end
    return u, y
  elseif g == "p2mg" then return abs(u), odd and -y or y   -- spinning sidle
  end
  error("unknown frieze group " .. tostring(g))
end

-- wallpaper groups of the square lattice, period p
function L.wallpaper(x, y, p, g)
  if g == "cmm" then                     -- the diamond lattice: pmm at 45 degrees
    local a, b = (x + y) / 2, (x - y) / 2
    return abs(L.rep(a, p)), abs(L.rep(b, p))
  end
  local kx, ky = floor(x / p + 0.5), floor(y / p + 0.5)
  local u, v = x - kx * p, y - ky * p
  if g == "p1" then return u, v
  elseif g == "p2" then
    if (kx + ky) % 2 == 1 then return -u, -v end
    return u, v
  elseif g == "pm" then return abs(u), v
  elseif g == "pg" then return u, (kx % 2 == 1) and -v or v
  elseif g == "pmm" then return abs(u), abs(v)
  elseif g == "p4" then
    for _ = 1, 4 do
      if u > 0 and v >= 0 then break end
      u, v = v, -u
    end
    return u, v
  elseif g == "p4m" then
    u, v = abs(u), abs(v)
    if v > u then u, v = v, u end
    return u, v
  end
  error("unknown wallpaper group " .. tostring(g))
end

-- hashing and noise (deterministic: the seed is P.seed)
function L.hash(i, j, s)
  local h = (floor(i) * 374761393 + floor(j) * 668265263
             + floor(s or 0) * 1442695041) & 0xffffffff
  h = ((h ~ (h >> 13)) * 1274126177) & 0xffffffff
  h = h ~ (h >> 16)
  return h / 4294967296
end
function L.noise(x, y, s)
  local ix, iy = floor(x), floor(y)
  local fx, fy = x - ix, y - iy
  local ux, uy = fx * fx * (3 - 2 * fx), fy * fy * (3 - 2 * fy)
  local a, b = L.hash(ix, iy, s), L.hash(ix + 1, iy, s)
  local c, d = L.hash(ix, iy + 1, s), L.hash(ix + 1, iy + 1, s)
  return a + (b - a) * ux + (c - a) * uy + (a - b - c + d) * ux * uy
end
function L.fbm(x, y, octaves, s)
  local f, a, t = 1, 0.5, 0
  for k = 1, octaves or 4 do
    t = t + a * L.noise(x * f, y * f, (s or 0) + 17 * k)
    f, a = f * 2, a * 0.5
  end
  return t
end
-- Voronoi cells of one jittered point per cell of size p, in a metric:
-- returns the distance to the nearest point, to the second nearest, and
-- an identifier of the nearest cell
function L.voronoi(x, y, p, metric, s)
  local cx, cy = floor(x / p), floor(y / p)
  local d1, d2, id = math.huge, math.huge, 0
  for dx = -1, 1 do
    for dy = -1, 1 do
      local gx, gy = cx + dx, cy + dy
      local px = (gx + 0.15 + 0.7 * L.hash(gx, gy, (s or 0) + 1)) * p
      local py = (gy + 0.15 + 0.7 * L.hash(gx, gy, (s or 0) + 2)) * p
      local d = L.norm(x - px, y - py, metric or "l1")
      if d < d1 then d2, d1, id = d1, d, gx * 7919 + gy
      elseif d < d2 then d2 = d end
    end
  end
  return d1, d2, id
end

local shaders = {}
local shader_env = setmetatable({}, {__index = function(_, k)
  local v = L[k]
  if v == nil then v = _G[k] end
  return v
end})
M.shaderlib = L

-- \DeclareLiShader: compile <body> (an expression, or statements with
-- return) into a shader called <name>
-- the shaders whose stitches are dyed into the warp (warp ikat) rather
-- than woven as floats of pattern yarn
local warpdyed = {}
function M.defshader(name, body, layer)
  warpdyed[name] = (layer == "warp") or nil
  local code = body:find("return", 1, true) and body or ("return " .. body)
  local f, err = load("local x, y, i, j, P = ... " .. code,
                      "=shader " .. name, "t", shader_env)
  if not f then
    tex.error("librocade: shader `" .. name .. "' does not compile", {err})
    return
  end
  shaders[name] = f
end

function M.hasshader(name)
  tex.sprint(shaders[name] and "1" or "0")
end
-- the shader <prefix><name> if it exists, otherwise <name>
function M.shaderfor(prefix, name)
  tex.sprint(shaders[prefix .. name] and (prefix .. name) or name)
end

-- >>> brick bands
------------------------------------------------------------------------
-- The bands of the subject and shader libraries (version 4)
------------------------------------------------------------------------
-- A band is a function of the brick: x in half bricks from its axis (in
-- stitches on a square lattice), y in rows from its centre row, and B:
-- B.H, the rows on each side of the centre row (5, 7 and 10 on the three
-- grids), B.bx, the half bricks of a stitch (2 or 1), B.lx, x from the left
-- edge, B.total, the whole width. It gives the thread colour or 0. On
-- bricks x + y is even; a slope of 1 is the diagonal of the bricks.
local brickbands, banddyed = {}, {ikat = true}
M.brickbands = brickbands

-- the unit of a band P apart: its index (from the axis, so that the colours
-- of both halves are alike) and the offset in it
local function bandunit(B, x, P, shift)
  local i = floor((x - (shift or 0)) / P + 0.5)
  return B.mirror and abs(i) or i, x - (shift or 0) - i * P
end
-- by the grid: coarse, standard or fine
local function bygrid(B, a, b, c) return B.H < 7 and a or (B.H < 10 and b or c) end
-- an upright line: bricks one and two in turn, or a column of stitches
local function upright(B, dx) return abs(dx) <= B.bx - 1 end

-- amplitude modulation: the strokes of the carrier, and their tips that
-- draw the envelope
function brickbands.am(x, y, B)
  local p, n = B.bx == 2 and 6 or 4, bygrid(B, 6, 8, 10)
  if B.H >= 10 and B.bx == 2 then p = 8 end
  local i, dx = bandunit(B, x, p)
  local w = (B.H >= 10 and B.bx == 2) and 2 or B.bx - 1
  local E = floor((B.H - 1) * (0.56 + 0.44 * math.cos(2 * math.pi * i / n)) + 0.5) + 1
  if abs(dx) > w or abs(y) > E then
    if abs(dx) <= w + 1 and B.bx == 1 and abs(y) == E - 1 then return 2 end
    return 0
  end
  return abs(y) > E - bygrid(B, 1, 2, 3) and 2 or 1
end

-- frequency modulation: a wave of one height in two strands, its crests
-- close together and far apart in turn
function brickbands.fm(x, y, B)
  local gap = 4
  local A = floor((2 * B.H - gap) / 2) - (B.H >= 10 and 1 or 0)   -- the swing, in rows / 2
  local f = B.H >= 10 and {2, 2, 6, 12, 16, 12, 6, 2} or {2, 2, 4, 8, 12, 8, 4, 2}
  local swing = 2 * A - (2 * A) % 2
  local lo = -B.H + (2 * B.H - gap - swing) // 2
  local t, s, k = abs(x), 1, 1
  local w = f[1] / 2
  local v
  while true do
    if t <= w then v = s > 0 and swing or 0 break end
    t = t - w
    if t <= swing then v = s > 0 and swing - t or t break end
    t, s, k = t - swing, -s, k % #f + 1
    w = f[k]
  end
  v = v + lo
  if floor(v) == y then return 1 end
  if floor(v) + gap == y then return 2 end
  return 0
end

-- a string in memory: a block for each character, its eight bits set into
-- it in two rows of four, a pointer above, and the terminator, empty
function brickbands.memory(_, y, B)
  local b, q, g = bygrid(B, 1, 2, 3), 2 * B.bx, bygrid(B, 0, 0, 1)
  if B.H >= 10 then q = 3 * B.bx end
  local hx, h = 2 * q + B.bx - 1, 2 * b + 1
  if b == 1 then h = 2 elseif b == 2 then h = 3 else h = 5 end
  local P = 2 * hx + 2 + 2 * B.bx
  local n = max(1, floor((B.total - 2 * B.xs) / P))
  local x = B.lx - B.xs - floor((B.total - 2 * B.xs - n * P) / 4) * 2
  local i = floor(x / P)
  if i < 0 or i >= n then return 0 end
  local dx = x - i * P - P / 2
  local chars = floor(#B.bits / 8)
  local ch = i % (chars + 1)
  local yc = B.H >= 7 and -1 or 0
  local v = y - yc
  if abs(v) <= h then
    if abs(dx) > hx then return 0 end
    if ch == chars then                        -- the terminator
      return (abs(v) == h or abs(dx) >= hx - B.bx + 1) and 3 or 0
    end
    if v == 0 or abs(v) > b + g then return 1 end
    for k = 0, 3 do
      if abs(dx - (k - 1.5) * q) <= (B.H >= 10 and B.bx or B.bx - 1) + 0.01 then
        return B.bits:sub(8 * ch + k + (v > 0 and 0 or 4) + 1, 8 * ch + k + (v > 0 and 0 or 4) + 1) == "1"
          and 2 or 1
      end
    end
    return 1
  end
  -- the pointers at the first character and seven further on
  local top = yc + h + 2
  if (i == 0 or i == 7) and y >= top and abs(dx) <= y - top then return 4 end
  if y == yc - h - 2 and abs(dx) <= 2 * B.bx then return 1 end
  return 0
end

-- a clock above, the bits of the text below, and a mark where the data are
-- read
function brickbands.clock(_, y, B)
  local T = bygrid(B, 5, 7, 10) * B.bx
  T = T + T % 2
  if B.bx == 2 then T = T + (4 - T % 4) % 4 end
  local s = bygrid(B, 3, 4, 7)
  local n = floor((B.total - 2 * B.xs) / T)
  local x = B.lx - B.xs - floor((B.total - 2 * B.xs - n * T) / 4) * 2
  if x < 0 or x > n * T then return 0 end
  local k = min(n - 1, floor(x / T))
  local dx = x - k * T
  local hi, thick = B.H - 1, B.H >= 10 and 1 or 0
  local lo = hi - s
  local w = B.bx - 1
  -- the clock: low, then high
  if y >= lo and y <= hi then
    if (y >= hi - thick and dx >= T / 2 - w) or (y <= lo + thick and dx <= T / 2 + w) then return 1 end
    if y >= hi - thick and dx <= w and k > 0 then return 1 end
    if (dx <= w and k > 0) or T - dx <= w or abs(dx - T / 2) <= w then return 1 end
    return 0
  end
  local function bit(j)
    if j < 0 or j >= n then return nil end
    j = j % #B.bits
    return B.bits:sub(j + 1, j + 1) == "1"
  end
  local b1 = bit(k)
  local bot = -hi
  local level = b1 and bot + s or bot
  local r = bygrid(B, 1, 2, 3)
  if abs(y - level) <= 1 and abs(dx - T / 2) <= (B.bx == 2 and r or 1)
     and (B.bx == 2 or abs(y - level) + abs(dx - T / 2) <= 1) then return 3 end
  if y >= bot and y <= bot + s then
    if (b1 and y >= level - thick) or (not b1 and y <= level + thick) then return 2 end
    if dx <= w and bit(k - 1) ~= nil and bit(k - 1) ~= b1 then return 2 end
    if T - dx <= w and bit(k + 1) ~= nil and bit(k + 1) ~= b1 then return 2 end
  end
  return 0
end

-- an optical fibre: two rays cross between the walls of the core, with a
-- pulse in each eye
function brickbands.fibre(x, y, B)
  local A = bygrid(B, 2, 3, 6)
  local wall = A + 2
  if abs(y) == wall or (B.H >= 10 and abs(y) == wall + 1) then return 2 end
  if abs(y) > wall then
    return (abs(y) == B.H and B.H >= 7 and x % 6 < 4) and 1 or 0
  end
  local F = bygrid(B, 2, 1, 2)                  -- half the flat of a ray at the wall
  local P = 2 * A + 2 * F
  local i, dx = bandunit(B, x, P)
  if abs(y) == min(A, A + F - abs(dx)) then
    local _, d2 = bandunit({}, x, 2 * P)
    return ((y > 0) == (abs(d2) <= P / 2)) and 3 or 4
  end
  local r = bygrid(B, 2, 2, 4)
  if B.bx == 1 then r = bygrid(B, 1, 2, 4) end
  if abs(dx) + abs(y) <= r then return 1 + i % 2 end
  return 0
end

-- a photonic crystal: rows of holes, and light along the row left out
function brickbands.crystal(x, y, B)
  local r = B.H >= 10 and 2 or 1
  local P = bygrid(B, 8, 14, 16)
  local function hole(yh, shift)
    local _, dx = bandunit({}, x, P, shift)
    local dy = abs(abs(y) - yh)
    dx = abs(dx)
    if r == 1 then return B.bx == 2 and dx <= 1 and dy <= 1 or dx + dy <= 1 end
    return dx + dy <= 2
  end
  local outer, inner = bygrid(B, 4, 6, 8), bygrid(B, 0, 3, 4)
  if hole(outer, 0) then return 1 end
  if inner > 0 and hole(inner, P / 2) then return 2 end
  if B.H < 7 then
    local _, d = bandunit({}, x, 8)
    return y == abs(d) - 2 + 0 and abs(y) <= 2 and 3 or (y == 2 and abs(d) >= 4) and 3 or 0
  end
  if y == 0 or (B.H >= 10 and abs(y) == 1) then return 3 end
  return 0
end

-- a metasurface: split rings about a core, each turned a quarter turn
function brickbands.metasurface(x, y, B)
  local R = bygrid(B, 5, 5, 8)
  if B.H < 7 then R = 4 end
  if B.H >= 7 and abs(y) == B.H then return x % 6 < 4 and 4 or 0 end
  local i, dx = bandunit(B, x, 2 * R + 6)
  local w, t = B.bx - 1, B.H >= 10 and 1 or 0
  local function ring(q, turn, c)
    local ax, ay = abs(dx), abs(y)
    if ay > q or ax > q + w then return nil end
    if not (ay >= q - t or ax >= q - w - t) then return nil end
    local g = bygrid(B, 1, 1, 2)
    if turn == 0 and y > 0 and ax <= g then return 0 end
    if turn == 2 and y < 0 and ax <= g then return 0 end
    if turn == 1 and dx > 0 and ay <= g then return 0 end
    if turn == 3 and dx < 0 and ay <= g then return 0 end
    return c
  end
  local turn = i % 4
  local c = ring(R, turn, 1 + i % 2)
  if c then return c end
  if B.H >= 10 and B.bx == 1 then
    c = ring(4, (turn + 2) % 4, 3)
    if c then return c end
  end
  if abs(dx) + abs(y) <= (B.H < 10 and 2 or B.bx == 1 and 1 or 4) then return 3 end
  return 0
end

-- etched pillars under their masks on a woven substrate, and the ions that
-- fall between them
function brickbands.etch(x, y, B)
  local H, P = B.H, bygrid(B, 14, 16, 24)
  if B.bx == 1 then P = bygrid(B, 10, 12, 18) end
  local sub = -H + bygrid(B, 1, 2, 3)
  local hw = bygrid(B, 2, 2, 4)
  if B.bx == 1 then hw = bygrid(B, 1, 2, 3) end
  if y <= sub then
    return floor((x + (y % 2) * B.bx * 2 + 0.5) / (2 * B.bx)) % 2 + 1
  end
  local _, dx = bandunit({}, x, P)
  local cap = bygrid(B, 2, 3, 5)
  if abs(dx) <= hw and y <= cap + bygrid(B, 1, 2, 3) then return y >= cap and 4 or 3 end
  _, dx = bandunit({}, x, P, P / 2)
  local foot = sub + 2
  if y >= foot and (upright(B, dx) or (abs(dx) <= bygrid(B, 2, 3, 4) and abs(dx) <= y - foot
     and y <= foot + bygrid(B, 2, 3, 4))) then return 2 end
  return 0
end

-- three-toed footprints, one foot higher than the other
function brickbands.dinoprints(x, y, B)
  local t, d, r = bygrid(B, 7, 9, 12), bygrid(B, 2, 2, 4), bygrid(B, 2, 2, 4)
  local i, dx = bandunit(B, x, bygrid(B, 14, 18, 26))
  local yh = bygrid(B, -4, -4, -6) + (i % 2) * d
  local v, c = y - yh, 1 + i % 3
  if abs(dx) + abs(v) <= r then return c end
  local w = B.H >= 10 and 1 or 0
  if v > 0 and v <= t and abs(dx) <= B.bx - 1 + w then return c end
  local e = bygrid(B, 5, 6, 8)
  if v > 0 and v <= e and abs(dx) >= v and abs(dx) <= v + w * B.bx then return c end
  return 0
end

-- paw prints: a pad and four toes
function brickbands.pawprints(x, y, B)
  local d = bygrid(B, 2, 2, 3)
  local i, dx = bandunit(B, x, bygrid(B, 20, 24, 34))
  local v, c, ax = y + B.H - (i % 2) * d, 1 + i % 2, abs(dx)
  local r = B.H >= 10 and 2 or 1
  local function toe(tx, ty) return max(abs(ax - tx), abs(v - ty)) <= r and abs(ax - tx) + abs(v - ty) <= 3 end
  if B.H < 7 then
    if v <= 2 and v >= 0 and ax <= 4 - abs(v - 1) then return c end
    return (toe(3, 6) or toe(8, 4)) and c or 0
  elseif B.H < 10 then
    if v >= 0 and v <= 4 and ax <= 5 - abs(v - 2) then return c end
    return (toe(3, 9) or toe(8, 6)) and c or 0
  end
  if v >= 0 and v <= 6 and ax <= 8 - abs(v - 3) then return c end
  return (toe(4, 13) or toe(12, 9)) and c or 0
end

-- children hand in hand, a boy and a girl in turn
function brickbands.paperdolls(x, y, B)
  local H = B.H
  local i, dx = bandunit(B, x, bygrid(B, 12, 16, 22))
  local c, ax = 1 + i % 3, abs(dx)
  local r = bygrid(B, 1, 2, 4)
  local yh = bygrid(B, 4, 4, 6)
  if r == 1 then if ax <= 1 and abs(y - yh) <= 1 then return c end
  elseif ax + abs(y - yh) <= r then return c end
  local arm = yh - r - 1                        -- the arms, and the hands joined
  local hip = bygrid(B, -2, -3, -4)
  if y == arm or (H >= 10 and y == arm - 1) then return c end
  if y < arm and y >= hip then
    local w = (i % 2 == 0) and bygrid(B, 2, 2, 4) or bygrid(B, 1, 1, 2) + (arm - y)
    if i % 2 == 1 then w = min(w, bygrid(B, 4, 5, 8)) end
    return ax <= w and c or 0
  end
  local l = bygrid(B, 2, 2, 3)
  if y < hip and abs(ax - l) <= B.bx - 1 + (H >= 10 and B.bx == 1 and 0.5 or 0) then return c end
  return 0
end

-- the running key: square spirals turned by half-turns between two rails
local huipath = {{-10, -3, 8, -3, 8, 3, -4, 3, -4, 0, 2, 0},
  {-12, -5, 10, -5, 10, 5, -8, 5, -8, -1, 4, -1, 4, 2, -2, 2},
  {-20, -8, 16, -8, 16, 8, -14, 8, -14, -4, 10, -4, 10, 4, -8, 4, -8, 0, 4, 0}}
function brickbands.hui(x, y, B)
  if abs(y) == B.H then return 3 end
  if B.mirror and x < 0 then x = -x end
  local R = bygrid(B, 3, 5, 7)
  local P = B.bx == 2 and bygrid(B, 22, 28, 42) or 2 * R + 2
  local i = floor(x / P)
  local dx, v, c = x - i * P - P / 2, y, 1 + i % 2
  if i % 2 == 1 then dx, v = -dx, -v end
  if B.bx == 1 then
    return max(abs(dx), abs(v)) <= R and M.shaderlib.spiral(dx, v, 2, "linf") == 1 and c or 0
  end
  local p = huipath[bygrid(B, 1, 2, 3)]
  for k = 1, #p - 3, 2 do
    local x0, x1, y0, y1 = min(p[k], p[k + 2]), max(p[k], p[k + 2]), min(p[k + 1], p[k + 3]), max(p[k + 1], p[k + 3])
    if dx >= x0 - 1 and dx <= x1 + 1 and v >= y0 and v <= y1 then return c end
  end
  return 0
end

-- nested lozenges, and steps in the gaps between them
function brickbands.nested(x, y, B)
  local R = bygrid(B, 4, 6, 10)
  local P = 2 * R + 4
  local _, dx = bandunit(B, x, P)
  local d = abs(dx) + abs(y)
  if d <= R then
    if B.bx == 2 then return (R - d) % 4 == 0 and 1 + ((R - d) / 4) % 3 or (d < 2 and 1 + ((R - 2) / 4) % 3) or 0 end
    return (R - d) % 4 <= 1 and 1 + ((R - d) // 4) % 3 or 0
  end
  _, dx = bandunit(B, x, P, P / 2)
  return abs(dx) + B.H - abs(y) <= bygrid(B, 2, 4, 6) and 4 or 0
end

-- warp ikat: chevrons whose warp ends each slip by up to one brick
function brickbands.ikat(x, y, B)
  local w = y + B.slip
  if abs(w) > B.H - 1 then return 0 end
  local h = bygrid(B, 3, 4, 6)
  local _, dx = bandunit(B, x, bygrid(B, 12, 16, 24))
  local k = floor((abs(dx) + w + 80 * h) / h) % 4
  return k == 3 and 0 or 1 + k
end

-- pebbles: a mosaic of stones, each nearest to one of many scattered points
function brickbands.pebbles(x, y, B)
  local d1, d2, id = M.shaderlib.voronoi(x, y, bygrid(B, 7, 8, 11), "l1", B.seed)
  if d2 - d1 < 2.1 then return 0 end
  return 1 + id % B.n
end

-- the bricks of a band, lone ones left out: chart[row][column] = colour
local function bandchart(name, P, c0, c1, r0, r1, orr, lat, xs, slip)
  local f, pinzi = brickbands[name], lat == "pinzi"
  local nc = c1 - c0 + 1
  local B = {H = P.bh, bx = pinzi and 2 or 1, total = pinzi and 2 * nc or nc, xs = pinzi and 2 * xs or xs,
             mirror = P.foldany, bits = P.bits or "0", seed = P.seed, n = P.n}
  local t = {}
  for r = r0, r1 do
    t[r] = {}
    local y = (r - orr) * (P.flipy and -1 or 1)
    for c = c0, c1 do
      local x, lx
      if pinzi then
        lx = 2 * (c - c0 + roff(lat, r)) + 1
        x = P.foldx and lx - nc or lx
        lx = lx - (lx + y) % 2
        x = x + (x + y) % 2
      else
        lx = c - c0
        x = lx
        if P.foldx then x = lx - nc // 2; if nc % 2 == 0 and x < 0 then x = x + 1 end end
      end
      -- (both halves alike; the bands of text read from left to right)
      if P.foldx then x = abs(x) end
      B.lx = lx
      B.slip = slip(c, r)
      t[r][c] = floor(f(x, y, B) + 0.5)
    end
  end
  local drop = {}
  for r = r0, r1 do
    local e = pinzi and r % 2 or 0
    for c = c0, c1 do
      if t[r][c] > 0 then
        local function at(a, b) return t[a] and (t[a][b] or 0) > 0 end
        local lone = not (at(r, c - 1) or at(r, c + 1) or at(r + 1, c) or at(r - 1, c)
          or at(r + 1, c - 1 + 2 * e) or at(r - 1, c - 1 + 2 * e))
        if lone and not pinzi then lone = not (at(r + 1, c + 1) or at(r - 1, c + 1)) end
        if lone then drop[#drop + 1] = {r, c} end
      end
    end
  end
  for _, d in ipairs(drop) do t[d[1]][d[2]] = 0 end
  return t
end
M.bandchart = bandchart
-- <<< brick bands

-- Evaluate shader <name> on the stitches of the box (cm). The origin (cm)
-- is moved to the nearest stitch centre of the grid whose corner is
-- (gx, gy) and stitch s. names, rgbs: the TeX colour names and the rgb
-- triples of colours 1..n; ground, pane (and groundrgb, panergb): those of
-- -1 and -2. P: parameters (warpseed, panes and slipprob describe the
-- warp, for slip). In an open loom the stitches go straight into the
-- grid; otherwise (smooth rendering) TikZ fills are written, one path per
-- colour with a rectangle per run of stitches.
function M.shade(name, x0, y0, x1, y1, ox, oy, gx, gy, s, names, rgbs,
                 ground, pane, groundrgb, panergb, params)
  local P = params or {}
  local f = P.band and brickbands[name] or shaders[name]
  if not f then
    tex.error("librocade: unknown shader `" .. name .. "'")
    return
  end
  P.n = #names
  if state then gx, gy = state.x0, state.y0 end   -- the loom's own grid
  local c0, c1 = floor((x0 - gx) / s + 0.5), floor((x1 - gx) / s + 0.5) - 1
  local r0, r1 = floor((y0 - gy) / s + 0.5), floor((y1 - gy) / s + 0.5) - 1
  local oc = floor((ox - gx) / s)            -- origin: centre of this stitch
  local orr = floor((oy - gy) / s)
  P.W, P.H = c1 - c0 + 1, r1 - r0 + 1
  local flip = P.flip and -1 or 1
  -- flipy: the rows reflected about the origin (a motif in the reflected
  -- upper half of a symmetric panel); foldy (cm): the rows above that
  -- line take the values of their reflections below it
  local flipy = P.flipy and -1 or 1
  local foldsum = P.foldy and (floor((2 * P.foldy - 2 * gy) / s + 0.5) - 1) or nil
  shctx = {oc = oc, orr = orr, flip = flip, s = s, gy = gy,
           warpseed = floor(P.warpseed or P.seed or 1), panes = P.panes,
           prob = P.slipprob or 0.22}
  local lat = (state and state.lattice) or P.lattice or "square"
  local runs = {}
  local chart = P.band and bandchart(name, P, c0, c1, r0, r1, orr, lat, P.selvedge or 0,
    function(c, r) return banddyed[name] and L.slip(c - oc, r - orr) or 0 end)
  for r = r0, r1 do
    local rr = r
    if foldsum and r > foldsum - r then rr = foldsum - r end
    P.folded = rr ~= r
    local y = (rr - orr) * flipy
    -- (bf: a band of more or fewer rows than the 15 of the standard grid)
    if P.bf then y = floor(y / P.bf + 0.5) end
    local off = roff(lat, r)
    local run, ca = nil, nil
    for c = c0, c1 do
      -- (xs: the page width of a column over its height, for a figure on
      -- a pinzi lattice; 1 for bands and fields, woven stitch for stitch;
      -- foldx (version 3.6): the columns right of the origin take the
      -- values of their mirror images left of it)
      local cc = (P.foldx and c > oc) and (2 * oc - c) or c
      local x = (cc + off - oc) * flip * (P.xs or 1) / (P.bf or 1)
      local ok, k
      if chart then ok, k = true, chart[r][c]
      else
        ok, k = pcall(f, x, y, floor(x + 0.5), floor(y + 0.5), P)
        -- (version 4: a band reckoned in half bricks; a brick takes the
        -- colour of the half to its right where its own has none)
        if P.halves and ok and (k or 0) == 0 then
          ok, k = pcall(f, x + 1, y, floor(x + 1.5), floor(y + 0.5), P)
        end
      end
      if not ok then
        shctx = nil
        tex.error("librocade: shader `" .. name .. "' failed", {k})
        return
      end
      k = k and floor(k) or 0
      if k ~= run then
        if run and run ~= 0 then runs[#runs + 1] = {run, ca, c - 1, r} end
        run, ca = k, c
      end
    end
    if run and run ~= 0 then runs[#runs + 1] = {run, ca, c1, r} end
  end
  shctx = nil
  if state and not state.shadow then
    state.prims[#state.prims + 1] = {kind = "shader", runs = runs, rgbs = rgbs,
      figx = P.u and ox or nil,
      groundrgb = groundrgb, panergb = panergb, dye = P.band and banddyed[name] or warpdyed[name]}
    return
  end
  local paths = {}
  for _, run in ipairs(runs) do
    local k = run[1]
    local nm
    if k == -1 then nm = ground elseif k == -2 then nm = pane
    else nm = names[(k - 1) % #names + 1] end
    local p = paths[nm]
    if not p then p = {}; paths[nm] = p; paths[#paths + 1] = nm end
    local off = roff(lat, run[4])
    p[#p + 1] = string.format("(%.5f,%.5f) rectangle (%.5f,%.5f)",
      gx + (run[2] + off) * s, gy + run[4] * s, gx + (run[3] + 1 + off) * s, gy + (run[4] + 1) * s)
  end
  local out = {string.format("\\begin{scope}[reset cm, xscale=%.5f, x=1cm, y=1cm]",
                             P.aspect or 1)}
  for _, nm in ipairs(paths) do
    out[#out + 1] = "\\fill[" .. nm .. "] " .. table.concat(paths[nm], " ") .. ";"
  end
  out[#out + 1] = "\\end{scope}"
  tex.sprint(table.concat(out, " "))
end

------------------------------------------------------------------------
-- The interlocking pane (centre=interlock)
------------------------------------------------------------------------
-- Cells in a half-step (centred) lattice: lozenges H rows from the centre
-- to the tip, the Voronoi cells of their centres in the L1 metric, so
-- that every cell shares each of its four sides with a neighbour. From
-- the outside in a cell has the shared outline, an outline of its own in
-- the colour of its row, more outlines while there is room, hooks that
-- grow from the innermost one where the motif leaves the cloth empty, and
-- the motif, at the largest whole unit that keeps clear of the outlines.
-- A cell cut by the edge of the pane, or left blank, is filled with
-- outlines down to its centre.
--   The motifs are measured on the loom (measurebegin), as the fit of a
-- figure pane measures them, so any declared figure can be used.
-- Coordinates in a cell: u across and v up in rows of the page (on a
-- pinzi lattice a brick is xs = 2 wide and rows lie half a brick apart),
-- d = |u| + |v|. Every line is two levels of d wide: two stitches on the
-- square lattice, one brick on the pinzi lattice, whatever the parity of
-- the row.
local I = nil
local IL_PITCH = 4        -- levels of d from one outline to the next
local IL_CLEAR = 2        -- levels kept clear between outline and motif: one
                          -- more on a pinzi lattice, where two are a brick
-- keys: the motif of each row of cells, from the middle row outwards,
-- repeated ("" for a blank row); half: the half height of a cell in rows,
-- or 0 to choose it; box: the pane (cm); xs: width of a column over its
-- height on the page; edge: hooks, teeth or lines; scale: figure scale
function M.interlockbegin(keys, half, x0, y0, x1, y1, ox, oy, gy, s, xs, lat, edge, scale)
  local rows = floor((y1 - y0) / s + 0.5)
  I = {keys = keys, x0 = x0, y0 = y0, x1 = x1, y1 = y1, s = s, xs = xs, lat = lat,
       edge = edge, scale = scale or 1, gy = gy, list = {}, fit = {}}
  I.oc = floor(ox / s)
  I.orr = floor((oy - gy) / s)
  I.foldsum = floor((y0 + y1 - 2 * gy) / s + 0.5) - 1
  local H = floor((half or 0) + 0.5)
  if H <= 0 then
    -- about 24 rows, and such that the edge of the pane cuts a row of
    -- cells half way between its centre and its tip: the motifs of that
    -- row are whole, and the pattern runs on past the edge
    local k = max(0, floor(rows / 2 / 24 + 1e-6))
    H = floor(rows / 2 / (k + 0.5) + 0.5)
    if k > 0 and H > 36 then H = floor(rows / 2 / (k + 1.5) + 0.5) end
  end
  H = max(12, H)
  if xs > 1 and H % 2 == 1 then H = H + 1 end
  I.H = H
  for _, k in ipairs(keys) do
    if k ~= "" and not I.fit[k] then
      I.fit[k] = {u = 1, tried = {}}
      I.list[#I.list + 1] = k
    end
  end
  I.clear = IL_CLEAR + (xs > 1 and 1 or 0)
  I.room = H - IL_PITCH - 1 - I.clear    -- the largest extent of a motif
end
-- the next motif to measure and the unit to draw it at: "<key number>,<unit>"
function M.interlockwant()
  if not I then return end
  for i, k in ipairs(I.list) do
    if not I.fit[k].done then
      I.now = k
      tex.sprint(i .. "," .. I.fit[k].u)
      return
    end
  end
end
function M.interlockkey(i) tex.sprint(I.list[i]) end
-- the motif measured: its stitches about the centre of the cell, and the
-- shift (up to three units) that lets the cell have the most outlines
-- round it, the smallest such shift; or, where the motif has no room, the
-- one that brings it nearest to having it
function M.interlockraster()
  local T = state
  if not (T and T.measuring) then return end
  pop()
  local grid, _, _, isground, _, nr = weave(T)
  local set = {}
  for i, v in pairs(grid) do
    if not isground[v] then
      local c, r = i // nr, i % nr
      set[#set + 1] = {(c + roff(I.lat, r) - I.oc) * I.xs, r - I.orr}
    end
  end
  local f = I.fit[I.now]
  local ext, dx, dy = 0, 0, 0
  if #set > 0 then
    -- the extents along the two diagonals and on the axes
    local a, b, c, d = -math.huge, -math.huge, -math.huge, -math.huge
    for _, q in ipairs(set) do
      a = max(a, q[1] + q[2]); b = max(b, -q[1] - q[2])
      c = max(c, q[1] - q[2]); d = max(d, q[2] - q[1])
    end
    ext = math.huge
    local n, best = 3 * f.u, -math.huge
    for sy = -n, n do
      for k = -n, n do
        local sx = k * I.xs
        local e = max(a + sx + sy, b - sx - sy, c + sx - sy, d - sx + sy)
        local more = (e <= I.room) and floor((I.room - e) / IL_PITCH) or I.room - e
        local by = abs(sx) + abs(sy) - abs(dx) - abs(dy)
        if more > best or (more == best and (by < 0 or (by == 0 and e < ext))) then
          ext, dx, dy, best = e, sx, sy, more
        end
      end
    end
  end
  f.tried[f.u] = {ext = ext, dx = dx, dy = dy, set = set}
  if f.u == 1 and not f.top then
    f.top = max(1, floor(I.room / max(ext, 1) * 1.15 + 0.5))
    if f.top > 1 then f.u = f.top; return end
  end
  if ext <= I.room or f.u == 1 then
    -- figure scale below 1 draws the motif smaller than the cell allows
    local u = f.scaled and f.u or max(1, floor(f.u * min(1, I.scale) + 0.5))
    f.scaled = true
    if u ~= f.u then
      f.u = u
      if not f.tried[u] then return end
    end
    f.done = true
  else
    f.u = f.u - 1
    f.done = f.tried[f.u] ~= nil
  end
end

-- without an open loom: the extent of a motif is taken as ten units
function M.interlockguess()
  local f = I.fit[I.now]
  f.u = max(1, floor(I.room / 10 * min(1, I.scale)))
  f.tried[f.u] = {ext = 10 * f.u, dx = 0, dy = 0, set = {{0, 7.5 * f.u}, {6 * f.u, 0}}}
  f.done = true
end

-- the pattern of a cell as a function of (|u|, |v|): 0 the ground, 1 the
-- shared outline, 2 the colour of the row of cells, 3 the colour of the
-- other rows. The part above the centre (up = 1) and the part below it
-- (up = -1) are made apart, since a motif seldom fills both alike; the
-- left and the right part are always the same.
local function interlockcell(f, up)
  local H = I.H
  local free = -1
  local mask, both = {}, {}
  if f then
    local t = f.tried[f.u]
    free = t.ext + I.clear
    for _, q in ipairs(t.set) do
      local a, b = floor(abs(q[1] + t.dx) + 0.5), floor(abs(q[2] + t.dy) + 0.5)
      for da = -2, 2 do
        -- (one row more below a stitch: where the pane has an even number
        -- of rows, the lattice above the middle lies one row higher
        -- against the motifs of the middle row)
        for db = -2, 1 do
          local i = (a + da) * 1024 + b + db
          both[i] = true
          if (q[2] + t.dy) * up >= -1 then mask[i] = true end
        end
      end
    end
  end
  local cell = {}
  -- the number of outlines after the shared one (none where even the
  -- smallest drawing of a motif leaves no room for it)
  local inner = (not f or H - IL_PITCH - 1 > free) and 1 or 0
  while H - IL_PITCH * (inner + 1) - 1 > free do inner = inner + 1 end
  local last = H - IL_PITCH * inner - 1        -- the inside of the last outline
  if not f then last = -1 end
  for a = 0, H do
    for b = 0, H - a do
      local d = a + b
      local k = 0
      if d >= H - 1 then k = 1
      elseif d >= last then
        local n = (H - d) // IL_PITCH
        if n >= 1 and (H - d) % IL_PITCH <= 1 and d >= 0 then k = 2 + (n - 1) % 2 end
      end
      if k > 0 then cell[a * 1024 + b] = k end
    end
  end
  if not f then
    -- the centre of a cell without a motif: a small lozenge
    for a = 0, 2 do for b = 0, 2 - a do
      if (cell[(a + 1) * 1024 + b] or 0) == 0 or H % IL_PITCH <= 1 then cell[a * 1024 + b] = 3 end
    end end
    return cell
  end
  -- chevrons: the outlines go on into the four corners of the cell as
  -- far as the motif leaves room for them, each from the corner outwards
  local taken = {}
  for n = inner + 1, H // IL_PITCH do
    local D = H - IL_PITCH * n
    for side = 0, 1 do
      local here = side == 0 and both or mask
      local pts, j = {}, 0
      while j <= D / 2 do
        local cs = {}
        for w = 0, 1 do
          local p, q = D - w - j, j
          if p < 0 then break end
          local a, b = p, q
          if side == 1 then a, b = q, p end
          if here[a * 1024 + b] then cs = nil break end
          cs[#cs + 1] = a * 1024 + b
        end
        if not cs then break end
        pts[#pts + 1] = cs
        j = j + 1
      end
      -- (a chevron at least four rows across, two rows clear of the motif)
      local m = min(#pts - 2, D // 3)
      if m >= 4 then
        for q = 1, m do
          for _, c in ipairs(pts[q]) do
            cell[c] = 2 + (n - 1) % 2
            local a, b = c // 1024, c % 1024
            for da = -2, 2 do for db = -2, 2 do
              if a + da >= 0 and b + db >= 0 then taken[(a + da) * 1024 + b + db] = true end
            end end
          end
        end
      end
    end
  end
  if I.edge == "lines" then return cell end
  -- hooks: a bar of <len> levels inwards from the last outline and, for
  -- hooks, a foot along the outline towards the nearer corner; each is
  -- woven only where it keeps clear of the motif and of the axes
  local colour = 2 + (inner - 1) % 2
  local e = 3
  while e < last do
    for sg = -1, 1, 2 do
      for _, len in ipairs({7, 5, 4}) do
        local pts, ok = {}, true
        local function add(ee, d)
          local a, b = (d + sg * ee) / 2, (d - sg * ee) / 2
          if a == floor(a) and b == floor(b) then
            a, b = floor(a), floor(b)
            if a < 1 or b < 1 then return false end
            if mask[a * 1024 + b] or taken[a * 1024 + b] then return false end
            pts[#pts + 1] = a * 1024 + b
          end
          return true
        end
        local foot = (I.edge == "hooks") and 3 or 0
        for d = last - 1, last - len, -1 do
          for w = 0, 1 do ok = ok and add(e + w, d) end
        end
        for d = last - len, last - len + 1 do
          for w = 0, 1 + foot do ok = ok and add(e + w, d) end
        end
        if ok then
          for _, p in ipairs(pts) do cell[p] = colour end
          break
        end
      end
    end
    e = e + 8
  end
  return cell
end

-- (the lattice is folded about the middle of the pane, the motifs and
-- what surrounds them are not: they all stand upright)
shaders["pane:interlock"] = function(x, y, _, _, P)
  local H = I.H
  if P.folded then y = -y end
  local u1, v1 = L.rep(x, 2 * H), L.rep(y, 2 * H)
  local u2, v2 = L.rep(x - H, 2 * H), L.rep(y - H, 2 * H)
  local u, v = u1, v1
  if abs(u2) + abs(v2) < abs(u1) + abs(v1) then u, v = u2, v2 end
  local m, n = floor((x - u) / H + 0.5), floor((y - v) / H + 0.5)
  local cells = I.cells[m .. "," .. n]
  local cell = cells and cells[v < 0 and 2 or 1] or I.blankcell
  local k = cell[floor(abs(u) + 0.5) * 1024 + floor(abs(v) + 0.5)] or 0
  if k >= 2 and n % 2 == 1 then k = 5 - k end
  return k
end

-- lays out the cells; prints, for each motif to draw, "x/y/key/parity/
-- unit/flip" (the centre in cm, with the shift of the motif)
function M.interlocklayout(mirror)
  local H, s, xs = I.H, I.s, I.xs
  I.blankcell = interlockcell(nil, 1)
  I.cells = {}
  local made = {}
  local out = {}
  local W = (I.x1 - I.x0) / 2 / s * xs       -- half width of the pane, in rows
  local R = (I.y1 - I.y0) / 2 / s
  local nn, mm = ceil(R / H), ceil(W / H)
  for n = -nn, nn do
    local k = I.keys[abs(n) % #I.keys + 1]
    local f = (k ~= "") and I.fit[k]
    if f then
      local t = f.tried[f.u]
      local ex, ey = 0, 0
      for _, q in ipairs(t.set) do
        ex, ey = max(ex, abs(q[1] + t.dx)), max(ey, abs(q[2] + t.dy))
      end
      for m = -mm, mm do
        if (m + n) % 2 == 0 and abs(m) * H + ex <= W - 1 and abs(n) * H + ey <= R - 0.5 then
          made[k] = made[k] or {interlockcell(f, 1), interlockcell(f, -1)}
          I.cells[m .. "," .. n] = made[k]
          local r = I.orr - abs(n) * H
          if n > 0 then r = I.foldsum - r end
          local flip = (mirror and m > 0) and -1 or 1
          out[#out + 1] = string.format("%.6f/%.6f/%s/%d/%d/%d",
            (I.oc + 0.5 + (m * H + flip * t.dx) / xs) * s,
            I.gy + (r + 0.5 + t.dy) * s, k, n % 2, f.u, flip)
        end
      end
    end
  end
  tex.sprint(table.concat(out, ","))
end

-- The ikat slip of the warp end under the stitch (i, j) of the shader
-- being evaluated: -1, 0 or 1 stitch, fixed for each end of each strip of
-- the cloth (with probability prob each way), so that one warp end slips
-- alike in every band and field it crosses.
function L.slip(i, j)
  local X = shctx
  if not X then return 0 end
  local c = X.oc + floor(i + 0.5) * X.flip
  local r = X.orr + floor((j or 0) + 0.5)
  local strip = 0
  if X.panes then
    local y = X.gy + (r + 0.5) * X.s
    if y >= X.panes[2] then strip = 2 elseif y >= X.panes[1] then strip = 1 end
  end
  local u = L.hash(c, 7 + strip, X.warpseed)
  return (u < X.prob) and -1 or ((u > 1 - X.prob) and 1 or 0)
end

-- \begin{lishadercode}[<layer>]{<name>} ... \end{lishadercode}: the lines between
-- are read verbatim, so the code may use any Lua syntax (%, #, comments)
function M.collect(name, layer)
  local buf = {}
  local id = "librocade.collect"
  luatexbase.add_to_callback("process_input_buffer", function(line)
    local e = line:find("\\end%s*{lishadercode}")
    if e then
      luatexbase.remove_from_callback("process_input_buffer", id)
      buf[#buf + 1] = line:sub(1, e - 1)
      M.defshader(name, table.concat(buf, "\n"), layer)
      return line:sub(e)
    end
    buf[#buf + 1] = line
    return "%"
  end, id)
end

function M.discard() pop() end

-- Colour of the stitch at (x, y) cm in the last woven region, or nil.
function M.probe(x, y)
  local L = M.last
  if not L then return nil end
  local r = floor((y - L.y0) / L.P)
  local c = floor((x - L.x0) / L.P - roff(L.lattice, r))
  local ci = L.grid[c * L.nr + r]
  return ci and L.colours[ci]
end

return librocade
