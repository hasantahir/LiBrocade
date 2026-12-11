-- Checks of recipes (\lirecipe and recipe=<file>): writing keeps the order
-- of the options and the palettes, styles and charts of the document;
-- reading gives the same options back; a recipe can only set options.
--   texlua tests/librocade-recipe.lua
-- (from the root of the repository)

local sprinted, errors, warnings = {}, {}, {}
local macros = {}
tex = {
  sprint = function(s) sprinted[#sprinted + 1] = s end,
  error = function(s) errors[#errors + 1] = s end,
}
texio = {write_nl = function(_, s) if s and s:find("Warning") then warnings[#warnings + 1] = s end end}
token = {
  get_macro = function(name) return macros[name] end,
  is_defined = function(name) return macros[name] ~= nil end,
}
kpse = nil
local M = dofile("librocade.lua")

local failed = 0
local function check(ok, what, detail)
  print(string.format("%s %s%s", ok and "ok  " or "FAIL", what, detail and ("  (" .. detail .. ")") or ""))
  if not ok then failed = failed + 1 end
end
local function reset() sprinted, errors, warnings = {}, {}, {} end
local function readfile(p) local f = assert(io.open(p, "rb")); local s = f:read("a"); f:close(); return s end
local function writefile(p, s) local f = assert(io.open(p, "wb")); f:write(s); f:close() end
local tmp = os.tmpname()

-- 1. writing
macros = {
  ["li@docpal@mine"] = "", ["li@palette@mine"] = "\\li@loadpalette {2B1D16}{E8C547,D9534F}",
  ["li@docstyle@my look"] = "", ["li@style@my look"] = "fibres=true, fringe=both",
  ["li@docchart@mystar"] = "", ["li@chartrows@mystar"] = "..a.., aaaaa",
  ["li@chartlat@mystar"] = "pinzi", ["li@figclass@mystar"] = "innovative",
  ["li@figcategory@mystar"] = "original", ["li@figcreator@mystar"] = "A. Weaver",
  ["li@libof@crab"] = "heritage",
}
M.last = {figures = {{name = "mystar"}, {name = "crab"}}}
reset()
M.recipewrite(tmp, "lattice=pinzi,seed=3, palette=mine, figure-sequence={mystar, crab}, my look, "
  .. "width=8cm, fit-width=\\linewidth , colours={{rgb,255:red,1;green,2;blue,3}, red}, "
  .. "seed=4, bad=\\input {x}", {title = "Test"})
local W = readfile(tmp)
local pos = function(s) return W:find(s, 1, true) or -1 end
check(pos('"format": "librocade-recipe"') > 0 and pos('"title": "Test"') > 0, "a recipe is written")
check(pos('"seed": 4') > pos('"colours"') and select(2, W:gsub('"seed"', "")) == 1,
  "an option given twice keeps its last value and place")
check(pos('"bad"') < 0 and #warnings == 1 and warnings[1]:find("\\input", 1, true) ~= nil,
  "an option with TeX code is left out, with a warning")
check(pos('"fit-width": "\\\\linewidth"') > 0, "a length stays")
check(pos('"rgb,255:red,1;green,2;blue,3"') > 0, "a list keeps a braced item whole")
check(pos('"my look": null') > 0, "a key alone is null")
check(pos('"mine": {') > 0 and pos('"threads": ["E8C547", "D9534F"]') > 0, "the palette of the document")
check(pos('"my look": {') > 0 and pos('"fibres": true') > 0, "the style of the document")
check(pos('"rows": ["..a..", "aaaaa"]') > 0 and pos('"creator": "A. Weaver"') > 0
  and pos('"category": "innovative/original"') > 0, "the chart of the document")
check(pos('"libraries": ["heritage"]') > 0, "the library of a figure it weaves")

-- 2. reading it back
macros = {["li@library@heritage"] = ""}
reset()
M.recipe(tmp)
local R = table.concat(sprinted)
check(#errors == 0, "the recipe is read", errors[1])
check(R:find("\\DeclareLiPalette{mine}{2B1D16}{E8C547,D9534F}", 1, true) ~= nil, "the palette is declared")
check(R:find("\\DeclareLiStyle{my look}{fibres={true}, fringe={both}}", 1, true) ~= nil, "the style is declared")
check(R:find("\\DeclareLiChartFigure[lattice=pinzi, category={innovative/original}, creator={A. Weaver}]{mystar}{..a.., aaaaa}", 1, true) ~= nil,
  "the chart is declared")
check(R:find("\\pgfqkeys{/li brocade}{lattice={pinzi}, palette={mine}, figure-sequence={mystar, crab}, my look, "
  .. "width={8cm}, fit-width={\\linewidth}, colours={{rgb,255:red,1;green,2;blue,3}, red}, seed={4}}", 1, true) ~= nil,
  "the options come back in order", R:match("\\pgfqkeys[^\n]*"))
M.recipedone()

-- 3. what a recipe may not do
local function try(json)
  writefile(tmp, json)
  reset()
  M.recipe(tmp)
  M.recipedone()
  return #errors > 0, table.concat(sprinted), errors[1] or ""
end
local head = '{"format": "librocade-recipe", "librocade": "' .. M.version .. '", '
local bad, out, msg = try(head .. '"options": {"seed": "\\\\input{secret}"}}')
check(bad and out == "", "a command other than a length is refused", msg)
bad, out = try(head .. '"options": {"seed": "1%"}}')
check(bad and out == "", "a per cent sign is refused")
bad, out = try(head .. '"options": {"seed": "{1"}}')
check(bad and out == "", "unbalanced braces are refused")
bad, out = try(head .. '"options": {"a=b": 1}}')
check(bad and out == "", "an option name with = is refused")
bad, out = try(head .. '"charts": {"x": {"rows": ["a\\\\par"]}}}')
check(bad and out == "", "a chart row with TeX code is refused")
bad, out, msg = try(head .. '"options": {"seed": 2,, }}')
check(bad and msg:find("not valid JSON") ~= nil, "invalid JSON is reported", msg)
bad, out, msg = try('{"options": {"seed": 2}}')
check(bad and msg:find("not a librocade recipe") ~= nil, "a file without the format is refused")
bad, out, msg = try(head .. '"libraries": ["kids"], "options": {"seed": 2}}')
check(bad and msg:find("uselibrocadelibrary{kids}", 1, true) ~= nil, "a missing library is named")

-- 4. colours, text and versions
bad, out = try(head .. '"options": {"ground": "#aa3300", "colours": ["#112233", "red!40!black"]}}')
check(not bad and out:find("\\definecolor{LiRecipeA}{HTML}{AA3300}", 1, true) ~= nil
  and out:find("ground={LiRecipeA}", 1, true) ~= nil
  and out:find("colours={LiRecipeB, red!40!black}", 1, true) ~= nil, "a colour #RRGGBB is defined for the purpose")
bad, out = try(head .. '"charts": {"x": {"creator": "\\u9ece\\u9526 \\ud83e\\uddf5", "rows": ["a"]}}}')
check(not bad and out:find("creator={黎锦 🧵}", 1, true) ~= nil, "\\u escapes, with surrogate pairs")
bad, out = try('{"format": "librocade-recipe", "librocade": "3.3.1", "options": {"seed": 2}}')
check(not bad and #warnings == 1 and warnings[1]:find("3.3.1", 1, true) ~= nil, "another version gives a warning")
bad, out = try(head .. '"options": {"scale": 0.5, "n": -3, "on": false, "x": null}}')
check(out:find("scale={0.5}, n={-3}, on={false}, x}", 1, true) ~= nil, "numbers, booleans and null")

-- 5. designs from the mini program: the colour of each symbol, \liimport
bad, out = try(head .. '"charts": {"m": {"lattice": "pinzi", "colours": {"a": 1, "b": "#c8553d"}, "rows": ["ab"]}}, '
  .. '"options": {"seed": 2}}')
check(not bad and out:find("\\DeclareLiChartFigure[lattice=pinzi, colours={a=1, b=C8553D}]{m}{ab}", 1, true) ~= nil,
  "the colours of a chart: a thread number or a colour", out)
bad, out, msg = try(head .. '"charts": {"m": {"colours": {"e": 1}, "rows": ["a"]}}}')
check(bad and msg:find("not a symbol") ~= nil, "a colour for a symbol other than a to d is refused", msg)
bad, out, msg = try(head .. '"charts": {"m": {"colours": {"a": "red"}, "rows": ["a"]}}}')
check(bad and msg:find("thread number or a colour") ~= nil, "a colour by name is refused", msg)
writefile(tmp, head .. '"palettes": {"p": {"ground": "#000000", "threads": ["#FFFFFF"]}}, '
  .. '"charts": {"m": {"rows": ["a"]}}, "options": {"seed": 5}}')
reset()
M.recipe(tmp, "declare")
out = table.concat(sprinted)
check(#errors == 0 and out:find("\\DeclareLiPalette{p}", 1, true) ~= nil
  and out:find("\\DeclareLiChartFigure", 1, true) ~= nil and out:find("pgfqkeys", 1, true) == nil
  and out:find("recipedone", 1, true) == nil, "\\liimport declares, and applies no option")
bad, out = try('{"format": "librocade-recipe", "app": {"name": "mini program"}, "options": {"seed": 2}}')
check(not bad and #warnings == 0, "a design without a version and with fields of its own is read quietly")
macros = {
  ["li@docchart@m"] = "", ["li@chartrows@m"] = "ab", ["li@chartlat@m"] = "square",
  ["li@figcolmap@m"] = "a=1, b=C8553D",
}
M.last = {figures = {{name = "m"}}}
reset()
M.recipewrite(tmp, "figure-sequence={m}", {title = "Design"})
W = readfile(tmp)
check(W:find('"colours": {', 1, true) ~= nil and W:find('"a": 1', 1, true) ~= nil
  and W:find('"b": "#C8553D"', 1, true) ~= nil, "the colours of a chart are written back")

os.remove(tmp)
if failed > 0 then print(failed .. " checks failed"); os.exit(1) end
print("all checks passed")
