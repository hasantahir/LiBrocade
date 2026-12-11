-- The checks of tests/librocade-geometry.tex (loaded by it; not run on its
-- own): every chart of \LiGeometry is symmetric from left to right and from
-- top to bottom, and the nested diamonds lie exactly on their outlines.
geo = {n = 0, failed = 0}
local function fail(what)
  geo.failed = geo.failed + 1
  texio.write_nl("term and log", "FAIL " .. what)
end
function geo.check(lat, shape, opts, text)
  local rows = {}
  for r in text:gmatch("[^,]+") do rows[#rows + 1] = r end
  local H, W = #rows, #rows[1]
  local what = lat .. " " .. shape .. " [" .. opts .. "]"
  geo.n = geo.n + 1
  for k = 1, H do
    if #rows[k] ~= W then return fail(what .. ": rows of different lengths") end
    if rows[k] ~= rows[H + 1 - k] then return fail(what .. ": not symmetric from top to bottom") end
    -- on bricks an offset row (odd, counted from the bottom) is read half
    -- a brick to the right: its last brick has no mirror image
    local r = H - k
    local odd = lat == "pinzi" and r % 2 == 1
    local row = rows[k]
    local last = odd and W - 1 or W
    if odd and row:sub(W, W) ~= "." then return fail(what .. ": an offset row reaches the last column") end
    for i = 1, last do
      if row:sub(i, i) ~= row:sub(last + 1 - i, last + 1 - i) then
        return fail(what .. ": not symmetric from left to right in row " .. k)
      end
    end
  end
  -- the nested diamonds: every marked cell lies on an outline, and every
  -- outline is closed (4d cells, bricks or squares)
  local size = tonumber(opts:match("size=(%d+)"))
  local sp = tonumber(opts:match("spacing=(%d+)"))
  local rings = tonumber(opts:match("rings=(%d+)") or "0")
  if shape ~= "diamond" or not size or not sp or rings > 0 then return end
  if lat == "pinzi" then
    if size % 2 == 1 then size = size + 1 end
    if sp % 2 == 1 then sp = sp + 1 end
  end
  local rc, n = (H - 1) // 2, (W - 1) // 2
  local count = {}
  for k = 1, H do
    local r = H - k
    for i = 1, W do
      local u = lat == "pinzi" and 2 * (i - 1 - n) + r % 2 or i - 1 - n
      local d = math.abs(u) + math.abs(r - rc)
      local on = d <= size and (size - d) % sp == 0
      local c = rows[k]:sub(i, i)
      if (c ~= ".") ~= on then
        return fail(what .. string.format(": cell %d, %d is '%s'", k, i, c))
      end
      if on then count[d] = (count[d] or 0) + 1 end
    end
  end
  for d, c in pairs(count) do
    local want = d == 0 and 1 or 4 * d
    if c ~= want then return fail(what .. ": outline " .. d .. " has " .. c .. " cells") end
  end
end
function geo.report()
  texio.write_nl("term and log", "")
  if geo.failed > 0 then
    texio.write_nl("term and log", geo.failed .. " of " .. geo.n .. " geometry checks failed")
    tex.error("geometry checks failed")
  else
    texio.write_nl("term and log", "all " .. geo.n .. " geometry checks passed")
  end
end
