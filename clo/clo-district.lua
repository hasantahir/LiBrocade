-- clo-district.lua: Scottish district checks, reconstructed from documented
-- descriptions of their structure.
--
-- Copyright (C) 2026 the clo authors.
-- Licensed under AGPL-3.0-or-later OR LicenseRef-Commercial.
--
-- Honesty rules for this library:
--  * Each entry records what the cited sources say about the structure,
--    and how clo reconstructs it. The thread counts and colours of the
--    reconstruction are clo's illustrative choices, NOT the sett of any
--    estate, maker or register entry.
--  * Estate tweeds belong to their estates; registered setts belong to the
--    Scottish Register of Tartans and their owners. The definitive account
--    of the district checks is E. S. Harrison, "Our Scottish District
--    Checks" (1968), which has not been consulted here.

local M = {}

local function err(msg) error("clo: " .. msg, 0) end

-- sources, cited by key in the entries and in the manual
M.sources = {
  hw = "Heriot-Watt University Heritage, The Textile Collection: Tweed "
    .. "(Border shepherds' plaids as the origin of tweed and of the district checks)",
  ps = "Permanent Style, The origins of tweed patterns: Scottish estates and district checks "
    .. "(the Johnstons of Elgin archive)",
  glen = "Wikipedia, Glen plaid (two dark and two light alternating with four dark and four light; "
    .. "Countess of Seafield, 1840s)",
  border = "Wikipedia, Border tartan (light squares of undyed wool, dark squares of dark greys, "
    .. "blues, greens or browns)",
  vfg = "Vintage Fashion Guild, Fabric Friday: district checks (about 1/4 inch per colour)",
  srt = "Scottish Register of Tartans, record Coigach Tweed (estate check), dated 1847, "
    .. "as listed by tartandictionary.org",
  harrison = "E. S. Harrison, Our Scottish District Checks (1968): the definitive account; not consulted",
}

-- each check: roles (colour roles the user maps to yarns), the documented
-- structure, the sources, and a builder returning the colour order as a
-- list of roles (used for warp and weft alike)
local function rep(t, role, n) for _ = 1, n do t[#t + 1] = role end end

M.checks = {}

M.checks["shepherd"] = {
  label = "Shepherd's check (Border check)",
  roles = { "dark", "light" },
  documented = "Equal small checks of one dark colour, usually black, and white or undyed wool, "
    .. "in a right-hand twill; traditionally about a quarter of an inch per colour.",
  sources = { "hw", "border", "vfg", "ps" },
  reconstruction = "2/2 Z twill; block dark and block light threads (block=6 by default).",
  build = function(o)
    local b = o.block or 6
    local t = {}
    rep(t, "dark", b); rep(t, "light", b)
    return t
  end,
}

M.checks["glen-urquhart"] = {
  label = "Glen Urquhart check (glen check)",
  roles = { "dark", "light" },
  documented = "Small and large checks in a twill: two dark and two light threads alternating "
    .. "with four dark and four light, crossing to give irregular checks; first used in the "
    .. "1840s for the gamekeepers of the Countess of Seafield.",
  sources = { "glen", "ps" },
  reconstruction = "2/2 Z twill; (4 dark, 4 light) three times, then (2 dark, 2 light) six "
    .. "times, in warp and weft (48 threads).",
  build = function(o)
    local t = {}
    for _ = 1, o.large or 3 do rep(t, "dark", 4); rep(t, "light", 4) end
    for _ = 1, o.small or 6 do rep(t, "dark", 2); rep(t, "light", 2) end
    return t
  end,
}

M.checks["prince-of-wales"] = {
  label = "Prince of Wales check (glen check with an overcheck)",
  roles = { "dark", "light", "over" },
  documented = "A glen check with a coloured overcheck; without the overcheck the cloth is "
    .. "called a glen check. Edward VIII added red and blue overchecks.",
  sources = { "ps", "glen" },
  reconstruction = "The Glen Urquhart reconstruction with two threads of the overcheck colour "
    .. "in place of the first dark pair of the small check, in warp and weft.",
  build = function(o)
    local t = M.checks["glen-urquhart"].build(o)
    local i = 4 * 2 * (o.large or 3) + 1
    t[i], t[i + 1] = "over", "over"
    return t
  end,
}

M.checks["glen-feshie"] = {
  label = "Glen Feshie check",
  roles = { "dark", "light", "over" },
  documented = "Designed by Janie Ellice for the staff of the Invereshie side of Glen Feshie: "
    .. "the shepherd's check with a scarlet overcheck added.",
  sources = { "ps" },
  reconstruction = "The shepherd's check reconstruction, four blocks of each colour to the "
    .. "repeat, with two threads of the overcheck colour in the middle of one light block, "
    .. "in warp and weft.",
  build = function(o)
    local b = o.block or 6
    local t = {}
    for _ = 1, o.blocks or 4 do rep(t, "dark", b); rep(t, "light", b) end
    local mid = b + math.floor(b / 2)
    t[mid], t[mid + 1] = "over", "over"
    return t
  end,
}

M.checks["coigach"] = {
  label = "Coigach check (gun club check)",
  roles = { "light", "dark", "second" },
  documented = "A variation of the shepherd's check in which the dark lines become two or "
    .. "more colours (navy and brown on a cream ground in the Johnstons example); first woven "
    .. "by Johnstons in 1846 (the Register's record gives 1847); adopted by an American gun "
    .. "club in 1874, whence the name gun club check.",
  sources = { "ps", "srt" },
  reconstruction = "2/2 Z twill; block light, block dark, block light, block second (block=6), "
    .. "in warp and weft.",
  build = function(o)
    local b = o.block or 6
    local t = {}
    rep(t, "light", b); rep(t, "dark", b); rep(t, "light", b); rep(t, "second", b)
    return t
  end,
}

M.order = { "shepherd", "glen-urquhart", "prince-of-wales", "glen-feshie", "coigach" }

-- the colour order of a check, as yarn names; map: role -> yarn name
function M.colour_order(name, map, o)
  local chk = M.checks[name]
  if not chk then
    err("unknown district check '" .. tostring(name) .. "' (" .. table.concat(M.order, ", ") .. ")")
  end
  for _, r in ipairs(chk.roles) do
    if not map[r] then err("the " .. chk.label .. " needs the colour role " .. r .. "=<yarn>") end
  end
  local roles = chk.build(o or {})
  local out = {}
  for i, r in ipairs(roles) do out[i] = map[r] end
  return out, chk
end

return M
