-- clo-export.lua: WIF 1.1 (read and write) and the Irawan-Marschner woven
-- cloth model for Mitsuba 0.6 (weave pattern file and scene).
--
-- Part of clo (Scottish tweed and tartan simulation for LuaLaTeX).
-- Licensed under AGPL-3.0-or-later OR LicenseRef-Commercial.
--
-- The weave pattern language is the one parsed by the 'irawan' BSDF of
-- Mitsuba 0.5/0.6 (src/bsdfs/irawan.h): a tile of yarn-segment numbers,
-- and one 'yarn' block per segment with its type (warp or weft), fibre
-- twist angle psi and maximum inclination umax (degrees), spine curvature
-- kappa, the width and length of the segment rectangle (in cells), its
-- centre in tile coordinates (V measured upwards), and diffuse and
-- specular colours (linear RGB).  Floats that wrap round the tile are
-- written as two segments that share the float's true centre, so their
-- highlights stay continuous.
--
-- WIF files also drive ThunderLoom, an Irawan-model shader for V-Ray and
-- Mitsuba that reads the weave from WIF.

local D = require("clo-draft")
local core = require("weavecore")

local M = {}
local floor, max, min = math.floor, math.max, math.min

local function err(msg) error("clo: " .. msg, 0) end

---------------------------------------------------------------------------
-- WIF writer
---------------------------------------------------------------------------
-- cloth: { name, draft, warp, weft, yarns, epc, ppc }
function M.write_wif(path, cloth, info)
  local d = cloth.draft
  local nw = D.lcm(#d.threading, #cloth.warp)
  local nf = D.lcm(#d.lifts, #cloth.weft)
  if nw > 20000 or nf > 20000 then err("the WIF repeat would exceed 20000 threads") end
  local pal, idx = {}, {}
  local function reg(yn)
    if not idx[yn] then pal[#pal + 1] = yn; idx[yn] = #pal end
    return idx[yn]
  end
  for _, yn in ipairs(cloth.warp) do reg(yn) end
  for _, yn in ipairs(cloth.weft) do reg(yn) end
  local L = {}
  local function w(s) L[#L + 1] = s end
  w("[WIF]")
  w("Version=1.1")
  w("Date=April 20, 1997")
  w("Developers=wif@mhsoft.com")
  w("Source Program=clo (LuaLaTeX)")
  w("Source Version=" .. (info and info.version or ""))
  w("")
  w("[CONTENTS]")
  w("COLOR PALETTE=true")
  w("TEXT=true")
  w("WEAVING=true")
  w("WARP=true")
  w("WEFT=true")
  w("COLOR TABLE=true")
  w("THREADING=true")
  w("WARP COLORS=true")
  w("WEFT COLORS=true")
  if d.liftplan then w("LIFTPLAN=true") else w("TIEUP=true"); w("TREADLING=true") end
  w("")
  w("[TEXT]")
  w("Title=" .. (cloth.name or "clo cloth"))
  w("Notes=written by clo; colours are the predicted colours of the yarn blends under D65")
  w("")
  w("[COLOR PALETTE]")
  w("Entries=" .. #pal)
  w("Range=0,255")
  w("")
  w("[COLOR TABLE]")
  for i, yn in ipairs(pal) do
    local hex = cloth.yarns[yn].hex
    w(string.format("%d=%d,%d,%d", i, tonumber(hex:sub(1, 2), 16), tonumber(hex:sub(3, 4), 16),
      tonumber(hex:sub(5, 6), 16)))
  end
  w("")
  w("[WEAVING]")
  w("Shafts=" .. d.shafts)
  w("Treadles=" .. (d.liftplan and d.shafts or d.treadles))
  w("Rising Shed=true")
  w("")
  w("[WARP]")
  w("Threads=" .. nw)
  w("Color=" .. idx[cloth.warp[1]])
  w("Spacing=" .. string.format("%.5f", 1 / cloth.epc))
  w("Units=Centimeters")
  w("")
  w("[WEFT]")
  w("Threads=" .. nf)
  w("Color=" .. idx[cloth.weft[1]])
  w("Spacing=" .. string.format("%.5f", 1 / cloth.ppc))
  w("Units=Centimeters")
  w("")
  w("[THREADING]")
  for e = 1, nw do w(e .. "=" .. d.threading[(e - 1) % #d.threading + 1]) end
  w("")
  if d.liftplan then
    w("[LIFTPLAN]")
    for p = 1, nf do w(p .. "=" .. table.concat(d.lifts[(p - 1) % #d.lifts + 1], ",")) end
  else
    w("[TIEUP]")
    for t = 1, d.treadles do
      if d.tieup[t] and #d.tieup[t] > 0 then w(t .. "=" .. table.concat(d.tieup[t], ",")) end
    end
    w("")
    w("[TREADLING]")
    for p = 1, nf do w(p .. "=" .. table.concat(d.treadling[(p - 1) % #d.treadling + 1], ",")) end
  end
  w("")
  w("[WARP COLORS]")
  for e = 1, nw do w(e .. "=" .. idx[cloth.warp[(e - 1) % #cloth.warp + 1]]) end
  w("")
  w("[WEFT COLORS]")
  for p = 1, nf do w(p .. "=" .. idx[cloth.weft[(p - 1) % #cloth.weft + 1]]) end
  w("")
  local f = assert(io.open(path, "w"))
  f:write(table.concat(L, "\n"))
  f:close()
  return nw, nf
end

---------------------------------------------------------------------------
-- WIF reader: returns draft options and colour data
---------------------------------------------------------------------------
function M.read_wif(path)
  local S, msg = core.wif_read(path)
  if not S then err(msg) end
  local W = S["WEAVING"] or {}
  local rising = core.wif_rising(S)
  local shafts = tonumber(W["SHAFTS"])
  local th, nth = core.wif_numbered(S, "THREADING")
  if nth == 0 then err("the WIF file '" .. path .. "' has no THREADING") end
  local threading = {}
  for e = 1, nth do
    -- threads not on any shaft (missing entries) are put on shaft 1
    threading[#threading + 1] = tonumber((th[e] or "1"):match("%d+")) or 1
  end
  local o = { threading = threading }
  local function sets(sec)
    local t, n = core.wif_numbered(S, sec)
    local out = {}
    for i = 1, n do out[i] = core.wif_list(t[i]) end
    return out
  end
  if core.wif_is_liftplan(S) then
    o.liftplan = sets("LIFTPLAN")
  else
    o.tieup, o.treadling = sets("TIEUP"), sets("TREADLING")
  end
  if not rising then
    -- sinking shed: the tie-up lists the shafts that sink; convert
    if not shafts then
      shafts = 0
      for _, s in ipairs(threading) do shafts = max(shafts, s) end
    end
    local function complement(set)
      local inset, out = {}, {}
      for _, s in ipairs(set) do inset[s] = true end
      for s = 1, shafts do if not inset[s] then out[#out + 1] = s end end
      return out
    end
    if o.liftplan then
      for p, set in ipairs(o.liftplan) do o.liftplan[p] = complement(set) end
    else
      local tie = {}
      for t, set in pairs(o.tieup) do tie[t] = complement(set) end
      o.tieup = tie
    end
  end
  -- colours, as hexadecimal sRGB
  local colours = {}
  for i, c in pairs(core.wif_colours(S)) do
    colours[i] = string.format("%02X%02X%02X", floor(c[1] * 255 + 0.5), floor(c[2] * 255 + 0.5),
      floor(c[3] * 255 + 0.5))
  end
  local function colour_list(sec_name, default_sec, n)
    local t = core.wif_numbered(S, sec_name)
    local def = tonumber(core.wif_get(S, default_sec, "COLOR") or "")
    local out = {}
    for i = 1, n do out[i] = tonumber(t[i] or "") or def or 1 end
    return out
  end
  o.warp_colours = colour_list("WARP COLORS", "WARP", #threading)
  local npicks = o.liftplan and #o.liftplan or #o.treadling
  o.weft_colours = colour_list("WEFT COLORS", "WEFT", npicks)
  o.colours = colours
  o.title = core.wif_get(S, "TEXT", "TITLE")
  local wsp = tonumber(core.wif_get(S, "WARP", "SPACING") or "")
  local fsp = tonumber(core.wif_get(S, "WEFT", "SPACING") or "")
  local units = (core.wif_get(S, "WARP", "UNITS") or "centimeters"):lower()
  local f2cm = (units:match("inch") and 2.54) or (units:match("deci") and 0.254) or 1
  if wsp and wsp > 0 then o.epc = 1 / (wsp * f2cm) end
  if fsp and fsp > 0 then o.ppc = 1 / (fsp * f2cm) end
  return o
end

---------------------------------------------------------------------------
-- Irawan-Marschner weave pattern (Mitsuba 0.6 'irawan' BSDF)
---------------------------------------------------------------------------
-- o: umax (deg), alpha, beta, hWidth, ks (linear grey), kappa
function M.write_irawan(path, cloth, o)
  o = o or {}
  local d = cloth.draft
  local Wt = D.lcm(#d.threading, #cloth.warp)
  local Ht = D.lcm(#d.lifts, #cloth.weft)
  if Wt * Ht > 250000 then err("the Irawan tile would have more than 250000 cells") end
  -- the pattern is listed row by row from the top of the tile (V = 1)
  -- down; pick p (counted from the bottom) is row Ht - p + 1
  local cellid = {}
  local yarns = {}
  local warp_cells, weft_cells = 0, 0
  local function yarnstr(type, yname, psi, w, l, cu, cv)
    local y = cloth.yarns[yname]
    local ks = o.ks or 0.04
    return string.format(
      "yarn {\n    type = %s,\n    psi = %.4f,\n    umax = %.4f,\n    kappa = %.4f,\n"
      .. "    width = %.4f,\n    length = %.4f,\n    centerU = %.6f,\n    centerV = %.6f,\n"
      .. "    kd = {%.5f, %.5f, %.5f},\n    ks = {%.5f, %.5f, %.5f}\n  }",
      type, psi, o.umax or 28.6, o.kappa or 0, w, l, cu, cv,
      y.lin[1], y.lin[2], y.lin[3], ks, ks, ks)
  end
  local function psi_of(yname)
    local y = cloth.yarns[yname]
    return (y.direction == "S" and -1 or 1) * y.psi
  end
  -- maximal cyclic runs of true in val[1..n]: list of {start, length}
  local function runs(n, val)
    local out = {}
    for i = 1, n do
      if val[i] and not val[(i - 2) % n + 1] then
        local len = 0
        while val[(i + len - 1) % n + 1] and len < n do len = len + 1 end
        out[#out + 1] = { i, len }
      end
    end
    return out
  end
  -- warp floats: runs of 'up' along each end
  for e = 1, Wt do
    local yname = cloth.warp[(e - 1) % #cloth.warp + 1]
    local up = {}
    for p = 1, Ht do up[p] = D.up(d, e, p) end
    local rs = runs(Ht, up)
    if #rs == 0 then
      local any = false
      for p = 1, Ht do any = any or up[p] end
      if any then err("end " .. e .. " never interlaces; the Irawan model needs interlacing yarns") end
    end
    for _, r in ipairs(rs) do
      local p0, len = r[1], r[2]
      local cu, cv = (e - 0.5) / Wt, (p0 - 1 + len / 2) / Ht
      local id1 = #yarns + 1
      yarns[id1] = yarnstr("warp", yname, psi_of(yname), 1, len, cu, cv)
      local id2 = id1
      if p0 + len - 1 > Ht then
        id2 = #yarns + 1
        yarns[id2] = yarnstr("warp", yname, psi_of(yname), 1, len, cu, cv - 1)
      end
      for k = 0, len - 1 do
        local pp = p0 + k
        local row = Ht - ((pp - 1) % Ht + 1) + 1
        cellid[(row - 1) * Wt + e] = (pp > Ht) and id2 or id1
        warp_cells = warp_cells + 1
      end
    end
  end
  -- weft floats: runs of 'not up' along each pick
  for p = 1, Ht do
    local yname = cloth.weft[(p - 1) % #cloth.weft + 1]
    local down = {}
    for e = 1, Wt do down[e] = not D.up(d, e, p) end
    local rs = runs(Wt, down)
    if #rs == 0 then
      local any = false
      for e = 1, Wt do any = any or down[e] end
      if any then err("pick " .. p .. " never interlaces; the Irawan model needs interlacing yarns") end
    end
    for _, r in ipairs(rs) do
      local e0, len = r[1], r[2]
      local cu, cv = (e0 - 1 + len / 2) / Wt, (p - 0.5) / Ht
      local id1 = #yarns + 1
      yarns[id1] = yarnstr("weft", yname, psi_of(yname), 1, len, cu, cv)
      local id2 = id1
      if e0 + len - 1 > Wt then
        id2 = #yarns + 1
        yarns[id2] = yarnstr("weft", yname, psi_of(yname), 1, len, cu - 1, cv)
      end
      local row = Ht - p + 1
      for k = 0, len - 1 do
        local ee = e0 + k
        cellid[(row - 1) * Wt + ((ee - 1) % Wt + 1)] = (ee > Wt) and id2 or id1
        weft_cells = weft_cells + 1
      end
    end
  end
  local pat = {}
  for i = 1, Wt * Ht do
    if not cellid[i] then err("internal: Irawan cell " .. i .. " has no yarn segment") end
    pat[i] = cellid[i]
  end
  local L = {}
  L[#L + 1] = "/* Irawan-Marschner weave pattern written by clo for Mitsuba 0.6 (irawan BSDF).\n"
    .. "   Tile: " .. Wt .. " ends x " .. Ht .. " picks; one yarn block per float. */"
  L[#L + 1] = "weave {"
  L[#L + 1] = string.format('  name = "%s",', (cloth.name or "clo"):gsub('"', "'"))
  L[#L + 1] = string.format("  tileWidth = %d,\n  tileHeight = %d,", Wt, Ht)
  L[#L + 1] = string.format("  alpha = %.4f,\n  beta = %.4f,\n  ss = 0,\n  hWidth = %.4f,",
    o.alpha or 0.05, o.beta or 4, o.hWidth or 0.5)
  L[#L + 1] = string.format("  warpArea = %d,\n  weftArea = %d,", max(warp_cells, 1), max(weft_cells, 1))
  local rows = {}
  for r = 1, Ht do
    local t = {}
    for c = 1, Wt do t[c] = pat[(r - 1) * Wt + c] end
    rows[r] = "    " .. table.concat(t, ", ")
  end
  L[#L + 1] = "  pattern {\n" .. table.concat(rows, ",\n") .. "\n  },"
  L[#L + 1] = "  " .. table.concat(yarns, ",\n  ")
  L[#L + 1] = "}"
  local f = assert(io.open(path, "w"))
  f:write(table.concat(L, "\n"), "\n")
  f:close()
  return { tile_w = Wt, tile_h = Ht, segments = #yarns }
end

-- A Mitsuba 0.6 scene: a square of cloth under a light, viewed from above.
-- the square of cloth in a scene: its size and the number of weave tiles
-- across it, after finishing
local function scene_geometry(cloth, o)
  local Wt = D.lcm(#cloth.draft.threading, #cloth.warp)
  local Ht = D.lcm(#cloth.draft.lifts, #cloth.weft)
  local fin = cloth.finishing
  local size_cm = o.size_cm or 5
  local tile_w_cm = Wt / cloth.epc * (1 - fin.shrink_width)
  local tile_h_cm = Ht / cloth.ppc * (1 - fin.shrink_length)
  local cam
  if o.view == "top" then
    cam = string.format("0, 0, %.3f", size_cm * 1.87)
  else
    cam = string.format("0, -%.3f, %.3f", size_cm * 0.9, size_cm * 1.7)
  end
  return size_cm, size_cm / tile_w_cm, size_cm / tile_h_cm, cam
end

local function write_text(path, s)
  local f = assert(io.open(path, "w"))
  f:write(s)
  f:close()
end

-- Mitsuba 0.6 scene for the 'irawan' plugin of Mitsuba 0.5/0.6
function M.write_mitsuba06_scene(path, wvfile, cloth, o)
  o = o or {}
  local size_cm, repU, repV, cam = scene_geometry(cloth, o)
  write_text(path, string.format([[<?xml version="1.0" encoding="utf-8"?>
<!-- Mitsuba 0.6 scene written by clo: %s.
     Needs the 'irawan' BSDF of Mitsuba 0.5/0.6. For Mitsuba 3, use the
     -mi3.xml scene with tools/clo_irawan.py.
     The square is %.1f cm wide; units are centimetres. -->
<scene version="0.6.0">
  <integrator type="path"><integer name="maxDepth" value="3"/></integrator>
  <shape type="rectangle">
    <transform name="toWorld">
      <scale x="%.4f" y="%.4f"/>
    </transform>
    <bsdf type="irawan">
      <string name="filename" value="%s"/>
      <float name="repeatU" value="%.4f"/>
      <float name="repeatV" value="%.4f"/>
    </bsdf>
  </shape>
  <emitter type="constant">
    <spectrum name="radiance" value="0.3"/>
  </emitter>
  <emitter type="directional">
    <vector name="direction" x="0.5" y="-0.5" z="-0.7"/>
    <spectrum name="irradiance" value="3"/>
  </emitter>
  <sensor type="perspective">
    <float name="fov" value="30"/>
    <transform name="toWorld">
      <lookat origin="%s" target="0, 0, 0" up="0, 1, 0"/>
    </transform>
    <film type="hdrfilm">
      <integer name="width" value="1024"/>
      <integer name="height" value="1024"/>
    </film>
    <sampler type="independent"><integer name="sampleCount" value="256"/></sampler>
  </sensor>
</scene>
]], cloth.name or "cloth", size_cm, size_cm / 2, size_cm / 2, wvfile, repU, repV, cam))
end

-- Mitsuba 3 scene for the Irawan-Marschner port in tools/clo_irawan.py
function M.write_mitsuba3_scene(path, wvfile, cloth, o)
  o = o or {}
  local size_cm, repU, repV, cam = scene_geometry(cloth, o)
  write_text(path, string.format([[<?xml version="1.0" encoding="utf-8"?>
<!-- Mitsuba 3 scene written by clo: %s.
     The 'irawan' BSDF is not part of Mitsuba 3; render with
       python3 clo_irawan.py %s -o %s.png --spp 64 --res 768
     where clo_irawan.py (in clo/tools) registers a port of the Mitsuba 0.6 plugin.
     The square is %.1f cm wide; units are centimetres. -->
<scene version="3.0.0">
  <default name="spp" value="64"/>
  <default name="res" value="768"/>
  <integrator type="path"><integer name="max_depth" value="3"/></integrator>
  <shape type="rectangle">
    <transform name="to_world">
      <scale x="%.4f" y="%.4f"/>
    </transform>
    <bsdf type="irawan">
      <string name="filename" value="%s"/>
      <float name="repeatU" value="%.4f"/>
      <float name="repeatV" value="%.4f"/>
    </bsdf>
  </shape>
  <emitter type="constant">
    <rgb name="radiance" value="0.3"/>
  </emitter>
  <emitter type="directional">
    <vector name="direction" x="0.5" y="-0.5" z="-0.7"/>
    <rgb name="irradiance" value="3"/>
  </emitter>
  <sensor type="perspective">
    <float name="fov" value="30"/>
    <transform name="to_world">
      <lookat origin="%s" target="0, 0, 0" up="0, 1, 0"/>
    </transform>
    <film type="hdrfilm">
      <integer name="width" value="$res"/>
      <integer name="height" value="$res"/>
    </film>
    <sampler type="independent"><integer name="sample_count" value="$spp"/></sampler>
  </sensor>
</scene>
]], cloth.name or "cloth", path:match("[^/]+$"), (path:match("[^/]+$"):gsub("%.xml$", "")),
    size_cm, size_cm / 2, size_cm / 2, wvfile, repU, repV, cam))
end

return M
