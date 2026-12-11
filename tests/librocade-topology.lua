-- Checks of the topology of woven cloths (M.hangs, M.interlacing): known
-- weaves hang together; cloths that can be lifted apart are found, with
-- the threads on top; the result agrees with a search over every set of
-- threads on small cloths; and, after Clapham (1994), every n by n cloth
-- with n < 4 whose threads all pass over and under at least once hangs
-- together, while some 4 by 4 cloth of that kind does not.
--   texlua tests/librocade-topology.lua
-- (from the root of the repository)

tex = {sprint = function() end, error = function(s) error(s) end}
texio = {write_nl = function() end}
token = {get_macro = function() return nil end, is_defined = function() return false end}
kpse = nil
local M = dofile("librocade.lua")

local failed, n = 0, 0
local function check(ok, what, detail)
  n = n + 1
  print(string.format("%s %s%s", ok and "ok  " or "FAIL", what, detail and ("  (" .. detail .. ")") or ""))
  if not ok then failed = failed + 1 end
end

-- a cloth from a rule: up(g, p) true where end g is raised over pick p
local function cloth(E, Q, up)
  local lift = {}
  for p = 1, Q do
    local l = {}
    for g = 1, E do l[g] = up(g, p) and "1" or "0" end
    lift[p] = table.concat(l)
  end
  return lift
end

-- 1. known weaves
local plain = cloth(8, 8, function(g, p) return (g + p) % 2 == 0 end)
local twill = cloth(8, 8, function(g, p) return (g + p) % 4 < 2 end)
local satin = cloth(10, 10, function(g, p) return (2 * g + p) % 5 == 0 end)
check(M.hangs(plain), "plain weave hangs together")
check(M.hangs(twill), "2/2 twill hangs together")
check(M.hangs(satin), "5-end satin hangs together")
local s1 = M.interlacing(plain)
check(math.abs(s1 - 1) < 1e-12, "plain weave alternates at every crossing", s1)
local s2, wf2, ef2 = M.interlacing(twill)
check(math.abs(s2 - 0.5) < 0.08 and wf2 == 2 and ef2 == 2, "2/2 twill: half, face floats of 2",
  string.format("%.3f, %d, %d", s2, wf2, ef2))
local s3, wf3, ef3 = M.interlacing(satin)
check(s3 < s2 and wf3 == 4 and ef3 == 1, "5-end satin: fewer changes, weft floats of 4 on the face",
  string.format("%.3f, %d, %d", s3, wf3, ef3))

-- 2. cloths that fall apart
local loose = cloth(6, 6, function(g, p) return p ~= 4 and (g + p) % 2 == 0 end)
local ok, top = M.hangs(loose)
check(not ok and #top.ends == 0 and #top.picks == 1 and top.picks[1] == 4,
  "a pick over every end lies on top")
local raised = cloth(6, 6, function(g, p) return g == 2 or (g + p) % 2 == 0 end)
ok, top = M.hangs(raised)
check(not ok and #top.ends == 1 and top.ends[1] == 2 and #top.picks == 0,
  "an end over every pick lies on top")
-- two plain-woven blocks, the first over the second: every thread passes
-- over and under, yet the first block lifts off (Clapham's 4 by 4 cloth)
local function block(g, p)
  local a, b = g <= 2, p <= 2
  if a == b then return (g + p) % 2 == 0 end
  return a          -- ends 1, 2 over picks 3, 4; picks 1, 2 over ends 3, 4
end
local four = cloth(4, 4, block)
ok, top = M.hangs(four)
check(not ok and #top.ends + #top.picks == 4, "two stacked blocks of 4 by 4 fall apart",
  ok and "" or (table.concat(top.ends, ",") .. " / " .. table.concat(top.picks, ",")))

-- 3. against a search over every set of threads
local function liftable(lift)
  local Q, E = #lift, #lift[1]
  for mask = 1, (1 << (E + Q)) - 2 do
    local good = true
    for p = 1, Q do
      local inP = (mask >> (E + p - 1)) & 1 == 1
      for g = 1, E do
        local inE = (mask >> (g - 1)) & 1 == 1
        if inP ~= inE then
          local warpover = lift[p]:byte(g) == 49
          -- the thread in the set must pass over the one outside it
          if (inE and not warpover) or (inP and warpover) then good = false; break end
        end
      end
      if not good then break end
    end
    if good then return true end
  end
  return false
end
math.randomseed(20261211)
local agree, trials = 0, 300
for t = 1, trials do
  local E, Q = math.random(1, 4), math.random(1, 4)
  local lift = cloth(E, Q, function() return math.random() < 0.5 end)
  local h, set = M.hangs(lift)
  local fine = (h == not liftable(lift))
  if fine and not h then
    -- the set returned lies over every thread outside it
    local inE, inP = {}, {}
    for _, g in ipairs(set.ends) do inE[g] = true end
    for _, p in ipairs(set.picks) do inP[p] = true end
    for p = 1, Q do
      for g = 1, E do
        if inP[p] ~= (inE[g] or false) and (inP[p] or inE[g]) then
          local warpover = lift[p]:byte(g) == 49
          if (inE[g] and not warpover) or (inP[p] and warpover) then fine = false end
        end
      end
    end
  end
  if fine then agree = agree + 1 end
end
check(agree == trials, "agrees with a search over every set of threads", agree .. " of " .. trials)

-- 4. Clapham's bound for k = 1: n < 4 hangs together, n = 4 need not
local function overunder(lift)
  local Q, E = #lift, #lift[1]
  for p = 1, Q do
    if not lift[p]:find("1") or not lift[p]:find("0") then return false end
  end
  for g = 1, E do
    local o, u = false, false
    for p = 1, Q do if lift[p]:byte(g) == 49 then o = true else u = true end end
    if not (o and u) then return false end
  end
  return true
end
for size = 2, 3 do
  local all, counted = true, 0
  for mask = 0, (1 << (size * size)) - 1 do
    local lift = cloth(size, size, function(g, p) return (mask >> ((p - 1) * size + g - 1)) & 1 == 1 end)
    if overunder(lift) then
      counted = counted + 1
      if not M.hangs(lift) then all = false end
    end
  end
  check(all, string.format("every %d by %d cloth whose threads pass over and under hangs together", size, size),
    counted .. " cloths")
end
check(overunder(four) and not M.hangs(four), "a 4 by 4 cloth of that kind falls apart")

print(failed == 0 and ("all " .. n .. " checks passed") or (failed .. " of " .. n .. " checks failed"))
if failed > 0 then os.exit(1) end
