-- weavecore.lua: the weaving core shared by librocade (Hainan Li brocade)
-- and clo (Scottish tweed and tartan).
--
-- Copyright (C) 2026 Hasan T Abbas and Guiying (Sarah) Fu, and the clo authors.
-- Licensed under AGPL-3.0-or-later OR LicenseRef-Commercial.
--
-- What is shared:
--   * PNG encoding with LuaTeX's zlib (8-bit RGB, filter 0);
--   * reading WIF 1.1 files: sections, numbered lists, the colour palette
--     and its range, the shed, and the lifted shafts of every pick;
--   * the cyclic interlacement of a draft: which ends are up on a pick.
-- Each package keeps its own data model and its own WIF writer.

local M = { version = "1.0.0" }

local floor, max = math.floor, math.max

---------------------------------------------------------------------------
-- PNG
---------------------------------------------------------------------------
local crc_table
local function crc32(s)
  if zlib and zlib.crc32 then return zlib.crc32(0, s) & 0xffffffff end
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
  for i = 1, #s do c = crc_table[(c ~ s:byte(i)) & 0xff] ~ (c >> 8) end
  return (c ~ 0xffffffff) & 0xffffffff
end
M.crc32 = crc32

local function u32be(n)
  return string.char((n >> 24) & 0xff, (n >> 16) & 0xff, (n >> 8) & 0xff, n & 0xff)
end

local function chunk(ctype, data)
  return u32be(#data) .. ctype .. data .. u32be(crc32(ctype .. data))
end

-- rows: list of h strings of 3 w bytes (RGB, top row first)
function M.png_encode(w, h, rows, level)
  if not (zlib and zlib.compress) then error("weavecore: PNG output needs zlib (LuaTeX)", 0) end
  local raw = {}
  for y = 1, h do raw[y] = "\0" .. rows[y] end
  return "\137PNG\r\n\26\n"
    .. chunk("IHDR", u32be(w) .. u32be(h) .. string.char(8, 2, 0, 0, 0))
    .. chunk("IDAT", zlib.compress(table.concat(raw), level or 6))
    .. chunk("IEND", "")
end

function M.png_write(path, w, h, rows, level)
  local png = M.png_encode(w, h, rows, level)
  local f = io.open(path, "wb")
  if not f then return nil, "cannot write " .. path end
  f:write(png)
  f:close()
  return #png
end

---------------------------------------------------------------------------
-- WIF 1.1
---------------------------------------------------------------------------
-- Sections and keys are upper case; values are trimmed strings.
function M.wif_parse(text)
  local S, sec = {}, nil
  for line in (text .. "\n"):gmatch("(.-)\r?\n") do
    line = line:gsub("\r", "")
    local name = line:match("^%s*%[(.-)%]%s*$")
    if name then
      sec = name:upper()
      S[sec] = S[sec] or {}
    elseif sec and not line:match("^%s*;") then
      local k, v = line:match("^%s*([^=]-)%s*=%s*(.-)%s*$")
      if k and k ~= "" then S[sec][k:upper()] = v end
    end
  end
  return S
end

function M.wif_read(path)
  local f = io.open(path, "r")
  if not f then return nil, "cannot read the WIF file " .. path end
  local text = f:read("a")
  f:close()
  return M.wif_parse(text)
end

function M.wif_get(S, sec, key)
  return S[sec] and S[sec][key]
end

-- "1,3, 4" -> {1, 3, 4}
function M.wif_list(v)
  local t = {}
  for x in tostring(v or ""):gmatch("[^,%s]+") do t[#t + 1] = tonumber(x) end
  return t
end

function M.wif_truth(v, default)
  if v == nil then return default end
  v = v:lower()
  return v == "true" or v == "yes" or v == "on" or v == "1"
end

-- the numbered entries of a section: t[i] = value, and the largest index
function M.wif_numbered(S, sec)
  local t, n = {}, 0
  for k, v in pairs(S[sec] or {}) do
    local i = tonumber(k)
    if i then t[i] = v; n = max(n, i) end
  end
  return t, n
end

-- the colour table scaled to 0..1 by the palette range
function M.wif_colours(S)
  local range = M.wif_list(M.wif_get(S, "COLOR PALETTE", "RANGE") or "0,255")
  local lo, hi = range[1] or 0, range[2] or 255
  if hi <= lo then hi = lo + 1 end
  local ctab = {}
  for k, v in pairs(S["COLOR TABLE"] or {}) do
    local c = M.wif_list(v)
    if #c >= 3 and tonumber(k) then
      ctab[tonumber(k)] = { (c[1] - lo) / (hi - lo), (c[2] - lo) / (hi - lo), (c[3] - lo) / (hi - lo) }
    end
  end
  return ctab
end

function M.wif_rising(S)
  return M.wif_truth(M.wif_get(S, "WEAVING", "RISING SHED"), true)
end

function M.wif_is_liftplan(S)
  return M.wif_truth(M.wif_get(S, "CONTENTS", "LIFTPLAN"), false)
    or (S["LIFTPLAN"] ~= nil and S["TREADLING"] == nil)
end

-- the set of shafts listed for pick p (as written: lifted on a rising
-- shed, sunk on a sinking shed)
function M.wif_shafts_of_pick(S, p, liftplan)
  local set = {}
  if liftplan then
    for _, s in ipairs(M.wif_list(M.wif_get(S, "LIFTPLAN", tostring(p)))) do set[s] = true end
  else
    for _, t in ipairs(M.wif_list(M.wif_get(S, "TREADLING", tostring(p)))) do
      for _, s in ipairs(M.wif_list(M.wif_get(S, "TIEUP", tostring(t)))) do set[s] = true end
    end
  end
  return set
end

---------------------------------------------------------------------------
-- interlacement
---------------------------------------------------------------------------
-- Is end e up (warp on the face) on pick p? threading[e] lists the shafts
-- of end e (a number or a list); lifted is the set of shafts raised.
function M.up(threading_e, lifted)
  if type(threading_e) == "number" then return lifted[threading_e] == true end
  for _, s in ipairs(threading_e) do if lifted[s] then return true end end
  return false
end

M.floor = floor
return M
