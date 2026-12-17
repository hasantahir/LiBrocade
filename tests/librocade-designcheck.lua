-- librocade-designcheck.lua: the helpers of tests/librocade-designcheck.tex
-- (loaded by it; not run on its own).
--
-- Copyright (C) 2026 Hasan T Abbas, 符桂英 (Guiying (Sarah) Fu), 王芳 (Wang Fang) and 杨美娇 (Yang Meijiao)
-- SPDX-License-Identifier: AGPL-3.0-or-later OR LicenseRef-Commercial
dc = {n = 0, failed = {}}
function dc.check(name, ok, detail)
  dc.n = dc.n + 1
  if not ok then dc.failed[#dc.failed + 1] = name .. (detail and (" (" .. detail .. ")") or "") end
end
function dc.issues()
  local L = librocade.last
  local t = {}
  if L and L.designcheck then
    for _, it in ipairs(L.designcheck.issues) do
      if it.level == "error" then t[it.id] = true end
    end
  end
  return t
end
function dc.errors()
  local L = librocade.last
  return (L and L.designcheck) and L.designcheck.errors or -1
end
function dc.list()
  local t = {}
  for k in pairs(dc.issues()) do t[#t + 1] = k end
  table.sort(t)
  return table.concat(t, ",")
end
function dc.report()
  if #dc.failed == 0 then
    texio.write_nl("term and log", "all " .. dc.n .. " design checks passed")
  else
    for _, f in ipairs(dc.failed) do texio.write_nl("term and log", "FAILED: " .. f) end
    texio.write_nl("term and log", #dc.failed .. " of " .. dc.n .. " design checks failed")
  end
end
