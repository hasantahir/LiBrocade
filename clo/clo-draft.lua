-- clo-draft.lua: weave drafts, colour orders, tartan threadcounts,
-- interlacement, floats and loom limits.
--
-- Part of clo (Scottish tweed and tartan simulation for LuaLaTeX).
-- Licensed under AGPL-3.0-or-later OR LicenseRef-Commercial.
--
-- Conventions
--   Ends (warp threads) are numbered 1..E from left to right, picks (weft
--   threads) 1..P from the bottom of the cloth (the first woven) upwards.
--   Shafts and treadles are numbered from 1.  The shed is rising: a shaft
--   tied to a pressed treadle lifts its ends, which then lie on the face.
--   up(e, p) == true means end e passes over pick p on the face.

local M = {}
local floor, max, min, abs = math.floor, math.max, math.min, math.abs

local function err(msg) error("clo: " .. msg, 0) end

local function gcd(a, b) while b ~= 0 do a, b = b, a % b end return a end
local function lcm(a, b) return a // gcd(a, b) * b end
M.lcm = lcm

---------------------------------------------------------------------------
-- Small parsers
---------------------------------------------------------------------------

-- "1 2 3 4", "1,2,3,4", "1-4", "4-1", "(1 2)*3", "[1-4]x2"
function M.parse_numbers(s)
  if type(s) == "table" then return s end
  s = tostring(s)
  -- expand groups (...)*n or [...]xn, innermost first
  local changed = true
  while changed do
    changed = false
    s = s:gsub("[%(%[]([^%(%)%[%]]*)[%)%]]%s*[x%*]%s*(%d+)", function(body, n)
      changed = true
      local t = {}
      for _ = 1, tonumber(n) do t[#t + 1] = body end
      return " " .. table.concat(t, " ") .. " "
    end)
  end
  local out = {}
  for tok in s:gmatch("[^%s,;]+") do
    local a, b = tok:match("^(%d+)%-(%d+)$")
    if a then
      a, b = tonumber(a), tonumber(b)
      local step = (b >= a) and 1 or -1
      for v = a, b, step do out[#out + 1] = v end
    elseif tok:match("^%d+$") then
      out[#out + 1] = tonumber(tok)
    else
      err("cannot read '" .. tok .. "' in the number list '" .. s .. "'")
    end
  end
  return out
end

-- tie-up "1:1,2; 2:2,3; 3:3,4; 4:4,1"  ->  { [1] = {1,2}, ... }
function M.parse_tieup(s)
  if type(s) == "table" then return s end
  local t = {}
  for item in tostring(s):gmatch("[^;]+") do
    local tr, shafts = item:match("^%s*(%d+)%s*:%s*(.-)%s*$")
    if not tr then err("cannot read the tie-up entry '" .. item .. "'") end
    t[tonumber(tr)] = M.parse_numbers(shafts)
  end
  return t
end

-- treadling or lift plan: "1 2 3 4" or "1+2 2+3" (several per pick)
function M.parse_sets(s)
  if type(s) == "table" then return s end
  s = tostring(s)
  local changed = true
  while changed do
    changed = false
    s = s:gsub("[%(%[]([^%(%)%[%]]*)[%)%]]%s*[x%*]%s*(%d+)", function(body, n)
      changed = true
      local t = {}
      for _ = 1, tonumber(n) do t[#t + 1] = body end
      return " " .. table.concat(t, " ") .. " "
    end)
  end
  local out = {}
  for tok in s:gmatch("[^%s,;]+") do
    local set = {}
    for v in tok:gmatch("[^%+]+") do
      local a, b = v:match("^(%d+)%-(%d+)$")
      if a then
        for k = tonumber(a), tonumber(b), (tonumber(b) >= tonumber(a)) and 1 or -1 do set[#set + 1] = k end
      elseif v:match("^%d+$") then
        set[#set + 1] = tonumber(v)
      else
        err("cannot read '" .. tok .. "' in '" .. s .. "'")
      end
    end
    out[#out + 1] = set
  end
  return out
end

---------------------------------------------------------------------------
-- Weave generators.  Each returns { shafts, treadles, threading, tieup,
-- treadling, name }.
---------------------------------------------------------------------------
local W = {}
M.weaves = W

local function twill_tieup(over, under)
  local n = over + under
  local t = {}
  for tr = 1, n do
    t[tr] = {}
    for k = 0, over - 1 do t[tr][#t[tr] + 1] = (tr - 1 + k) % n + 1 end
  end
  return t
end

-- plain weave (tabby)
function W.plain()
  return { name = "plain weave", shafts = 2, treadles = 2,
           threading = { 1, 2 }, tieup = { { 1 }, { 2 } }, treadling = { { 1 }, { 2 } } }
end

-- over/under twill, e.g. 2/2.  direction "Z" rises to the right, "S" to the left.
function W.twill(over, under, direction)
  over, under = over or 2, under or 2
  local n = over + under
  local th, tr = {}, {}
  for i = 1, n do th[i] = i end
  -- Z: treadles 1, 2, ..., n (the twill line rises to the right);
  -- S: treadles n, n-1, ..., 1 (it rises to the left)
  for p = 1, n do
    tr[p] = { ((direction or "Z") == "S") and (n - p + 1) or p }
  end
  return { name = string.format("%d/%d %s twill", over, under, direction or "Z"),
           shafts = n, treadles = n, threading = th, tieup = twill_tieup(over, under),
           treadling = tr }
end

-- herringbone on an over/under twill.  'width' ends per stripe; the
-- reversal is a broken point (a clean cut, as tweed herringbones are
-- usually woven) or a point (mirror, as in a point twill).
function W.herringbone(over, under, width, point)
  over, under = over or 2, under or 2
  local n = over + under
  width = width or 2 * n
  local th = {}
  for i = 1, width do th[#th + 1] = (i - 1) % n + 1 end
  local last = th[#th]
  if point == "point" then
    local s = last
    for _ = 1, width do
      s = (s - 2) % n + 1
      th[#th + 1] = s
    end
  else
    -- broken point: start the reverse run half a repeat away
    local s = (last - 1 - floor(n / 2)) % n + 1
    for _ = 1, width do
      th[#th + 1] = s
      s = (s - 2) % n + 1
    end
  end
  local tr = {}
  for p = 1, n do tr[p] = { p } end
  return { name = string.format("%d/%d herringbone (%s point, %d ends)", over, under,
           point == "point" and "mirrored" or "broken", width),
           shafts = n, treadles = n, threading = th, tieup = twill_tieup(over, under),
           treadling = tr }
end

-- hopsack (basket) n x n: plain weave with ends and picks in groups of n
function W.hopsack(n)
  n = n or 2
  local th, tr = {}, {}
  for i = 1, n do th[#th + 1] = 1 end
  for i = 1, n do th[#th + 1] = 2 end
  for i = 1, n do tr[#tr + 1] = { 1 } end
  for i = 1, n do tr[#tr + 1] = { 2 } end
  return { name = string.format("%dx%d hopsack", n, n), shafts = 2, treadles = 2,
           threading = th, tieup = { { 1 }, { 2 } }, treadling = tr }
end

-- broken twill 2/2 (four shafts, threading 1 2 4 3), as in some district checks
function W.broken_twill()
  return { name = "2/2 broken twill", shafts = 4, treadles = 4,
           threading = { 1, 2, 4, 3 }, tieup = twill_tieup(2, 2),
           treadling = { { 1 }, { 2 }, { 3 }, { 4 } } }
end

-- "twill 2/2 Z", "plain", "herringbone 2/2 8 broken", "hopsack 2", ...
function M.weave_from_spec(spec)
  local words = {}
  for w in tostring(spec):gmatch("%S+") do words[#words + 1] = w end
  local kind = (words[1] or ""):lower()
  local function ratio(s)
    local a, b = (s or ""):match("^(%d+)/(%d+)$")
    return tonumber(a), tonumber(b)
  end
  if kind == "plain" or kind == "tabby" then return W.plain() end
  if kind == "twill" then
    local a, b = ratio(words[2])
    return W.twill(a or 2, b or 2, (words[3] or "Z"):upper())
  end
  if kind == "herringbone" then
    local a, b = ratio(words[2])
    return W.herringbone(a or 2, b or 2, tonumber(words[3]), words[4])
  end
  if kind == "hopsack" or kind == "basket" then return W.hopsack(tonumber(words[2]) or 2) end
  if kind == "broken" then return W.broken_twill() end
  err("unknown weave '" .. tostring(spec) .. "' (use plain, twill a/b Z|S, "
    .. "herringbone a/b width broken|point, hopsack n, broken twill)")
end

---------------------------------------------------------------------------
-- Colour orders
---------------------------------------------------------------------------

-- "4 dark, 4 light", "(4 dark 4 light)x6 2 red", "dark*4 light*4"
-- returns a list of yarn names, one per thread
function M.parse_order(s)
  if type(s) == "table" then return s end
  s = tostring(s)
  local changed = true
  while changed do
    changed = false
    s = s:gsub("[%(%[]([^%(%)%[%]]*)[%)%]]%s*[x%*]%s*(%d+)", function(body, n)
      changed = true
      local t = {}
      for _ = 1, tonumber(n) do t[#t + 1] = body end
      return " " .. table.concat(t, ", ") .. " "
    end)
  end
  local out = {}
  local pending
  for tok in s:gmatch("[^%s,;]+") do
    local name, n = tok:match("^([%a_][%w_%-]*)%*(%d+)$")
    if name then
      for _ = 1, tonumber(n) do out[#out + 1] = name end
    elseif tok:match("^%d+$") then
      if pending then err("two counts in a row in the colour order '" .. s .. "'") end
      pending = tonumber(tok)
    else
      local count = pending or 1
      for _ = 1, count do out[#out + 1] = tok end
      pending = nil
    end
  end
  if pending then err("the colour order '" .. s .. "' ends with a count") end
  if #out == 0 then err("empty colour order") end
  return out
end

-- Tartan threadcount in the notation of the Scottish Register of Tartans:
-- colour codes followed by thread counts; a slash marks a pivot and makes
-- the sett symmetrical (reflective); pivot counts are full counts and are
-- not repeated when the sett reverses.  Without slashes the sett is
-- asymmetrical (repeating).  Examples: "K/4 R8 Y/2" -> 22 threads,
-- "K4 R8 Y2" -> 14 threads.
-- codes: table mapping colour code -> yarn name
function M.parse_threadcount(s, codes)
  local items, symmetric = {}, false
  for tok in tostring(s):gmatch("%S+") do
    local code, slash, n = tok:match("^(%a+)(/?)(%d+)$")
    if not code then err("cannot read '" .. tok .. "' in the threadcount '" .. s .. "'") end
    if slash == "/" then symmetric = true end
    items[#items + 1] = { code = code, n = tonumber(n), pivot = (slash == "/") }
  end
  if #items == 0 then err("empty threadcount") end
  local seq = {}
  if symmetric then
    if not (items[1].pivot and items[#items].pivot) then
      err("in a symmetrical threadcount the first and last stripes are the pivots "
        .. "(written with a slash, e.g. K/4 ... Y/2): '" .. s .. "'")
    end
    for i = 1, #items do seq[#seq + 1] = items[i] end
    for i = #items - 1, 2, -1 do seq[#seq + 1] = items[i] end
  else
    seq = items
  end
  local out = {}
  for _, it in ipairs(seq) do
    local yarn = codes and codes[it.code] or it.code
    if codes and not codes[it.code] then
      err("no yarn has the tartan colour code '" .. it.code .. "' (define one with code=" .. it.code .. ")")
    end
    for _ = 1, it.n do out[#out + 1] = yarn end
  end
  return out, symmetric
end

---------------------------------------------------------------------------
-- Cloth (draft + colour orders + sett)
---------------------------------------------------------------------------

-- Build a normalised draft table from user options.
-- o.weave (spec string) or o.threading/o.tieup/o.treadling (or o.liftplan)
function M.make_draft(o)
  local d
  if o.weave and o.weave ~= "" then
    d = M.weave_from_spec(o.weave)
  else
    d = { name = o.name or "custom draft" }
  end
  if o.threading then d.threading = M.parse_numbers(o.threading) end
  if o.tieup then d.tieup = M.parse_tieup(o.tieup) end
  if o.treadling then d.treadling = M.parse_sets(o.treadling) end
  if o.liftplan then
    d.liftplan = M.parse_sets(o.liftplan)
    d.tieup, d.treadling = nil, nil
  end
  if not d.threading or #d.threading == 0 then err("the draft has no threading") end
  if not d.liftplan and (not d.tieup or not d.treadling) then
    err("the draft needs a tie-up and a treadling, or a lift plan")
  end
  local shafts = 0
  for _, s in ipairs(d.threading) do shafts = max(shafts, s) end
  d.shafts = max(d.shafts or 0, shafts)
  if d.liftplan then
    d.lifts = d.liftplan
  else
    local tread = 0
    for t in pairs(d.tieup) do tread = max(tread, t) end
    for _, set in ipairs(d.treadling) do for _, t in ipairs(set) do tread = max(tread, t) end end
    d.treadles = max(d.treadles or 0, tread)
    d.lifts = {}
    for p, set in ipairs(d.treadling) do
      local lifted = {}
      for _, t in ipairs(set) do
        for _, s in ipairs(d.tieup[t] or {}) do lifted[s] = true end
      end
      local l = {}
      for s in pairs(lifted) do l[#l + 1] = s end
      table.sort(l)
      d.lifts[p] = l
    end
  end
  d.liftset = {}
  for p, l in ipairs(d.lifts) do
    d.liftset[p] = {}
    for _, s in ipairs(l) do d.liftset[p][s] = true end
  end
  return d
end

-- up(e, p) for any e >= 1, p >= 1 (the draft repeats)
function M.up(d, e, p)
  local s = d.threading[(e - 1) % #d.threading + 1]
  local L = d.liftset[(p - 1) % #d.liftset + 1]
  return L[s] == true
end

-- weave repeat size
function M.repeat_size(d)
  return #d.threading, #d.liftset
end

---------------------------------------------------------------------------
-- Floats: the longest runs of a thread on one side, over one weave repeat
-- taken cyclically (the cloth repeats).  A run as long as the repeat means
-- the thread never interlaces.
---------------------------------------------------------------------------
function M.floats(d)
  local E, P = M.repeat_size(d)
  -- the weave repeat for floats must be cyclic in both directions
  local res = { warp_face = { len = 0 }, warp_back = { len = 0 },
                weft_face = { len = 0 }, weft_back = { len = 0 },
                repeat_ends = E, repeat_picks = P }
  local function scan(n, val, cmp)
    -- longest cyclic run where val(i) == cmp, returns len, start
    local best, bstart = 0, nil
    local all = true
    for i = 1, n do if val(i) ~= cmp then all = false break end end
    if all then return math.huge, 1 end
    -- start just after a break
    local s0
    for i = 1, n do if val(i) ~= cmp then s0 = i break end end
    local run, start = 0, nil
    for k = 1, n do
      local i = (s0 + k - 1) % n + 1
      if val(i) == cmp then
        if run == 0 then start = i end
        run = run + 1
        if run > best then best, bstart = run, start end
      else
        run = 0
      end
    end
    return best, bstart
  end
  for e = 1, E do
    local f, s = scan(P, function(p) return M.up(d, e, p) end, true)
    if f > res.warp_face.len then res.warp_face = { len = f, thread = e, from = s } end
    local b, sb = scan(P, function(p) return M.up(d, e, p) end, false)
    if b > res.warp_back.len then res.warp_back = { len = b, thread = e, from = sb } end
  end
  for p = 1, P do
    local f, s = scan(E, function(e) return M.up(d, e, p) end, false)
    if f > res.weft_face.len then res.weft_face = { len = f, thread = p, from = s } end
    local b, sb = scan(E, function(e) return M.up(d, e, p) end, true)
    if b > res.weft_back.len then res.weft_back = { len = b, thread = p, from = sb } end
  end
  return res
end

---------------------------------------------------------------------------
-- Looms.  Limits are checks on what can be woven, not on what can be drawn.
---------------------------------------------------------------------------
M.looms = {
  handloom = {
    label = "hand loom (treadle, worked entirely by hand)",
    process = "hand", pick_cv = 0.05,
  },
  hattersley = {
    -- Hattersley Domestic Loom: treadle-powered, 2 to 8 shafts, rotary
    -- shuttle box for six shuttles; 36 or 40 inch reed space.
    label = "Hattersley Domestic Loom (single width, treadle-powered)",
    process = "hand-powered machine", max_shafts = 8, max_shuttles = 6,
    max_width_cm = 101.6, pick_cv = 0.02,
  },
  ["double-width"] = {
    -- double-width treadle looms used for Harris Tweed since the early
    -- 1990s carry around 1,400 ends
    label = "double-width treadle loom",
    process = "hand-powered machine", max_ends = 1450, pick_cv = 0.015,
  },
  power = {
    label = "power loom (mill)", process = "machine", pick_cv = 0.008,
  },
}

-- d: draft, weft: list of weft yarn names (one per pick of the colour
-- repeat), ends: total ends, width_cm
function M.check_loom(loomname, d, weft, ends, width_cm)
  local L = M.looms[loomname or "handloom"]
  if not L then err("unknown loom '" .. tostring(loomname) .. "' (handloom, hattersley, double-width, power)") end
  local issues = {}
  if L.max_shafts and d.shafts > L.max_shafts then
    issues[#issues + 1] = string.format("the draft needs %d shafts; the %s has at most %d",
      d.shafts, L.label, L.max_shafts)
  end
  if L.max_shuttles and weft then
    local seen, n = {}, 0
    for _, y in ipairs(weft) do if not seen[y] then seen[y] = true; n = n + 1 end end
    if n > L.max_shuttles then
      issues[#issues + 1] = string.format("the weft uses %d different yarns; the shuttle box of the %s holds %d",
        n, L.label, L.max_shuttles)
    end
  end
  if L.max_width_cm and width_cm and width_cm > L.max_width_cm then
    issues[#issues + 1] = string.format("the cloth is %.1f cm wide in the reed; the %s takes at most %.1f cm",
      width_cm, L.label, L.max_width_cm)
  end
  if L.max_ends and ends and ends > L.max_ends then
    issues[#issues + 1] = string.format("%d ends exceed the about %d ends of a %s", ends, L.max_ends, L.label)
  end
  return issues, L
end

return M
