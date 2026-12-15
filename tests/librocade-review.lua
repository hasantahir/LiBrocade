-- Checks of the artisans' review loop (version 3.5): the answers of a
-- review turn into small changes of the settings of the drawing, within
-- their bounds; an accepted review is frozen as a preset with a checksum,
-- read back as options, and a preset changed by hand is noticed; a review
-- is kept beside its recipe; a close-up finds the part of the cloth with
-- the most pattern.
--   texlua tests/librocade-review.lua
-- (from the root of the repository)

local sprinted, errors, warnings = {}, {}, {}
local macros = {}
tex = {
  sprint = function(_, s) sprinted[#sprinted + 1] = s or _ end,
  error = function(s) errors[#errors + 1] = s end,
}
texio = {write_nl = function(_, s) if s and s:find("Warning") then warnings[#warnings + 1] = s end end}
token = {
  get_macro = function(name) return macros[name] end,
  is_defined = function(name) return macros[name] ~= nil end,
  set_macro = function(name, value) macros[name] = value end,
}
kpse = nil
local M = dofile("librocade.lua")

local failed = 0
local function check(ok, what, detail)
  print(string.format("%s %s%s", ok and "ok  " or "FAIL", what, detail and ("  (" .. detail .. ")") or ""))
  if not ok then failed = failed + 1 end
end
local function readfile(p) local f = assert(io.open(p, "rb")); local s = f:read("a"); f:close(); return s end
local function writefile(p, s) local f = assert(io.open(p, "wb")); f:write(s); f:close() end
local tmp = os.tmpname()
os.remove(tmp)

-- a small cloth as the last one woven: a block of pattern in one corner
M.last = {nc = 20, nr = 30, P = 0.1, aspect = 2, grid = {}, isground = {[1] = true},
  lattice = "pinzi", p = 0.05, b = 2, hand = 1, material = "cotton",
  graincover = {0.84, 0.86}, grainround = 0.45}
for c = 0, 19 do for r = 0, 29 do M.last.grid[c * 30 + r] = 1 end end
for c = 14, 19 do for r = 22, 29 do M.last.grid[c * 30 + r] = 2 end end

-- 1. a review written beside its recipe
M.lastrecipe = tmp .. "-neon.json"
sprinted = {}
M.reviewname()
check(sprinted[1] == tmp .. "-neon-review.json", "a review is named after the last recipe", sprinted[1])
local rpath = tmp .. "-review.json"
M.reviewwrite(rpath, "seed=3, lattice=pinzi", {aspect = "2", relief = "0.45", fibre = "1", lang = "en"})
local R = readfile(rpath)
check(R:find('"format": "librocade%-review"') ~= nil, "the review is a librocade-review file")
check(R:find('"recipe": "' .. (tmp .. "-neon.json"):gsub("%p", "%%%0") .. '"') ~= nil, "the review names its recipe")
check(R:find('"answer": null') ~= nil, "answers start empty")
check(R:find('"id": "bricks"') ~= nil, "on bricks the review asks about them")

-- 2. answers become changes of the settings, in small steps and within bounds
local changes, notes = M.testing.reviewchanges({
  settings = {["brick aspect"] = 2, ["grain cover"] = 0.98, ["grain roundness"] = 0.45, hand = 0.9,
              ["relief depth"] = 0.4, ["fibre density"] = 1},
  questions = {
    {id = "bricks", answer = "hi", key = "brick aspect", lo = 0.15, hi = -0.15},
    {id = "ground", answer = "hi", key = "grain cover", lo = -0.04, hi = 0.04},
    {id = "grains", answer = "lo", key = "grain roundness", lo = 0.1, hi = -0.1},
    {id = "variation", answer = "lo", key = "hand", lo = 0.15, hi = -0.15},
    {id = "relief", answer = "ok", key = "relief depth", lo = 0.25, hi = -0.2, factor = true},
    {id = "surface", answer = "hi", key = "fibre density", lo = 0.5, hi = -0.5, factor = true},
    {id = "colours", answer = "lo"},
    {id = "fringe"},
  }})
local by = {}
for _, c in ipairs(changes) do by[c.key] = c.new end
check(math.abs((by["brick aspect"] or 0) - 1.85) < 1e-9, "bricks too wide: brick aspect 2 to 1.85", by["brick aspect"])
check(math.abs((by["grain cover"] or 0) - 1.0) < 1e-9, "the grain cover stays at most 1", by["grain cover"])
check(math.abs((by["grain roundness"] or 0) - 0.55) < 1e-9, "grains too square: rounder by 0.1")
check(math.abs((by.hand or 0) - 1.0) < 1e-9, "too regular: hand up, at most 1", by.hand)
check(by["relief depth"] == nil, "an answer of about right changes nothing")
check(math.abs((by["fibre density"] or 0) - 0.5) < 1e-9, "too hairy: fibre density halved", by["fibre density"])
check(#notes == 1 and notes[1].id == "colours", "the colours are left to be done by hand")

-- 3. an accepted review is frozen as a preset, and read back
local filled = {
  format = "librocade-review", format_version = 1,
  about = {reviewer = "A. Weaver"},
  settings = {material = "cotton", hand = 0.85, ["brick aspect"] = 2, ["grain cover"] = 0.84,
              ["grain cover across"] = 0.86, ["grain roundness"] = 0.45, ["relief depth"] = 0.45,
              ["fibre density"] = 1},
  questions = {
    {id = "bricks", answer = "hi", key = "brick aspect", lo = 0.15, hi = -0.15},
    {id = "ground", answer = "lo", key = "grain cover", lo = -0.04, hi = 0.04},
    {id = "variation", answer = "lo", key = "hand", lo = 0.15, hi = -0.15},
  }}
local function enc(v, ind)
  if type(v) == "table" then
    if #v > 0 then
      local t = {} for _, x in ipairs(v) do t[#t + 1] = enc(x) end
      return "[" .. table.concat(t, ",") .. "]"
    end
    local t = {} for k, x in pairs(v) do t[#t + 1] = string.format("%q", k) .. ":" .. enc(x) end
    return "{" .. table.concat(t, ",") .. "}"
  elseif type(v) == "string" then return string.format("%q", v)
  else return tostring(v) end
end
local fpath = tmp .. "-filled.json"
writefile(fpath, enc(filled))
local ppath = tmp .. "-preset.json"
M.reviewaccept(fpath, ppath, "neon-cotton")
local P = readfile(ppath)
check(P:find('"format": "librocade%-preset"') ~= nil, "the preset is a librocade-preset file")
check(P:find('"librocade": "' .. M.version .. '"') ~= nil, "the preset records the version")
check(P:find('"reviewer": "A. Weaver"') ~= nil, "the preset records the reviewer")
check(P:find('"checksum": "%x+"') ~= nil, "the preset carries a checksum")
check(P:find('"design_changes_not_applied"') ~= nil and P:find('"brick aspect": 1.85') ~= nil,
  "a change of the brick aspect is recorded, not applied")
warnings = {}
macros["li@presetkeys"] = nil
M.presetkeys(ppath)
local keys = macros["li@presetkeys"] or ""
check(keys:find("hand=1") ~= nil and keys:find("grain cover={0.8,0.82}") ~= nil,
  "the preset is read back as options", keys)
check(keys:find("brick aspect") == nil, "the preset sets no option of the design")
check(#warnings == 0, "an untouched preset reads without a warning")
writefile(ppath, (P:gsub('"hand": 1', '"hand": 0.5')))
warnings = {}
M.presetkeys(ppath)
check(#warnings == 1 and warnings[1]:find("changed after it was frozen") ~= nil,
  "a preset changed by hand is noticed")

-- 4. a close-up finds the pattern
macros = {}
M.richwindow(0.8)
local dx, dy = tonumber(macros["li@asdx"]), tonumber(macros["li@asdy"])
check(dx and dy and dx > 0.5 and dy > 0.5, "the close-up moves to the block of pattern",
  string.format("%s, %s", tostring(dx), tostring(dy)))

for _, p in ipairs({rpath, fpath, ppath}) do os.remove(p) end
if failed > 0 then print(failed .. " checks failed"); os.exit(1) end
print("all review checks passed")
