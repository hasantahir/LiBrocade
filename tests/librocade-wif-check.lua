-- The checks of tests/librocade-wif.tex (loaded by it; not run on its
-- own): a standard WIF and a WIF for AdaCAD of the same cloth. The file for
-- AdaCAD is read here as AdaCAD 5 reads it (projects/ui/src/app/core/
-- model/wif.ts and provider/file.service.ts of AdaCAD): on each line of a
-- lift plan or a tie-up only the first number after "=" (the lines of a
-- pick add up), the threading counted from the right, the drawdown drawn
-- through the tie-up; AdaCAD shows pick 1 at the top and end 1 on the
-- right. Its drawdown must be the cloth's, the right way up.
wifcheck = {n = 0, failed = 0}
local function check(what, ok, detail)
  wifcheck.n = wifcheck.n + 1
  texio.write_nl("term and log", (ok and "ok   " or "FAIL ") .. what .. (detail and (" (" .. detail .. ")") or ""))
  if not ok then wifcheck.failed = wifcheck.failed + 1 end
end
local function slurp(path)
  local f = io.open(path, "rb")
  local s = f:read("a")
  f:close()
  return (s:gsub("\r\n", "\n"):gsub("\r", "\n"))
end
-- the lines after "[NAME]" up to the first line without "=" (as AdaCAD)
local function lines(text, name)
  local i = text:find("[" .. name .. "]", 1, true)
  local out = {}
  if not i then return out end
  local pos = text:find("\n", i) + 1
  while true do
    local j = text:find("\n", pos)
    if not j then break end
    local line = text:sub(pos, j - 1)
    if not line:find("=") then break end
    out[#out + 1] = line
    pos = j + 1
  end
  return out
end
local function keyval(text, section, key)
  local i = text:find("[" .. section .. "]", 1, true)
  return tonumber(text:match(key .. "=([%d%.]+)", i))
end
-- AdaCAD's reading: drawdown[row][col], row 1 = pick 1 (top), col 1 = warp N
local function adacad(path)
  local t = slurp(path)
  local warps, wefts = keyval(t, "WARP", "Threads"), keyval(t, "WEFT", "Threads")
  local thr = {}
  for _, l in ipairs(lines(t, "THREADING")) do
    local w, f = l:match("^(%d*)=(%d*)")
    thr[warps - tonumber(w) + 1] = tonumber(f)
  end
  local tie = {}
  for _, l in ipairs(lines(t, "TIEUP")) do
    local tr, f = l:match("^(%d*)=(%d*)")
    tie[tonumber(tr)] = tie[tonumber(tr)] or {}
    tie[tonumber(tr)][tonumber(f)] = true
    for d in l:gmatch(",(%d)") do tie[tonumber(tr)][tonumber(d)] = true end
  end
  local lift = {}
  for _, l in ipairs(lines(t, "LIFTPLAN")) do
    local p, tr = l:match("^(%d*)=(%d*)")
    p, tr = tonumber(p), tonumber(tr)
    if tr and tr > 0 then
      lift[p] = lift[p] or {}
      for f in pairs(tie[tr] or {}) do lift[p][f] = true end
    end
  end
  local dd = {}
  for r = 1, wefts do
    dd[r] = {}
    for c = 1, warps do dd[r][c] = (lift[r] or {})[thr[c] or -1] and true or false end
  end
  return dd, warps, wefts
end
function wifcheck.run(std, ada)
  local truth, ends = librocade.wif("", {liftsonly = true, quiet = true})
  local Q = #truth
  local t = slurp(std)
  check("standard file: a lift plan with the shafts of a pick on one line, no tie-up",
    t:find("[LIFTPLAN]", 1, true) ~= nil and t:find("[TIEUP]", 1, true) == nil
    and t:find("\n%d+=%d+,%d+") ~= nil)
  local dd0 = adacad(std)
  local up0 = 0
  for r = 1, #dd0 do for c = 1, #dd0[r] do if dd0[r][c] then up0 = up0 + 1 end end end
  check("standard file: AdaCAD finds no tie-up and draws nothing raised (the stripes reported)",
    up0 == 0, up0 .. " raised")
  local dd, warps, wefts = adacad(ada)
  check("file for AdaCAD: as many ends and picks as the cloth", warps == ends and wefts == Q,
    warps .. " by " .. wefts)
  local bad, up = 0, 0
  for r = 1, Q do
    -- AdaCAD row r is pick Q - r + 1 of the cloth; column c is end c
    local s = truth[Q - r + 1]
    for c = 1, ends do
      local want = s:byte(c) == 49
      if want then up = up + 1 end
      if dd[r][c] ~= want then bad = bad + 1 end
    end
  end
  check("file for AdaCAD: AdaCAD's drawdown is the cloth's, the right way up", bad == 0,
    bad .. " cells differ, " .. up .. " raised")
  check("file for AdaCAD: spacing in ends per centimetre",
    (keyval(slurp(ada), "WARP", "Spacing") or 0) > 1)
end
-- Every brick of the face must show: in the pattern pick of its yarn at
-- least one of its ends stays down. (Up to version 4.0.0 the brick on the
-- axis of a motif had both of its ends raised.)
function wifcheck.bricks()
  local Lc = librocade.last
  local lift = librocade.wif("", {liftsonly = true, quiet = true})
  local nr, nc, b = Lc.nr, Lc.nc, Lc.b or 1
  local hb = math.floor(b / 2)
  local p, hidden, n = 0, 0, 0
  for r = 0, nr - 1 do
    local order, seen = {}, {}
    local function yarnat(c)
      local ci = Lc.grid[c * nr + r]
      return ci and not Lc.isground[ci] and Lc.yarn[ci] or nil
    end
    for c = 0, nc - 1 do
      local y = yarnat(c)
      if y and not seen[y] then seen[y] = true; order[#order + 1] = y end
    end
    local shift = (Lc.lattice == "pinzi" and r % 2 == 1) and hb or 0
    for i = 0, b - 1 do
      p = p + 1
      if i == hb then
        for _, y in ipairs(order) do
          p = p + 1
          for c = 0, nc - 1 do
            if yarnat(c) == y then
              n = n + 1
              if not lift[p]:sub(c * b + shift + 1, c * b + shift + b):find("0") then hidden = hidden + 1 end
            end
          end
        end
      end
    end
  end
  check("every brick of the face shows", hidden == 0, hidden .. " of " .. n .. " hidden")
end
function wifcheck.report()
  texio.write_nl("term and log", "")
  if wifcheck.failed > 0 then
    texio.write_nl("term and log", wifcheck.failed .. " of " .. wifcheck.n .. " WIF checks failed")
    tex.error("WIF checks failed")
  else
    texio.write_nl("term and log", "all " .. wifcheck.n .. " WIF checks passed")
  end
end
