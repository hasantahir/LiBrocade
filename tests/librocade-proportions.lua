-- The checks of tests/librocade-proportions.tex
pc = {n = 0, bad = {}, ref = {}}
function pc.check(what, ok, got)
  pc.n = pc.n + 1
  if not ok then pc.bad[#pc.bad + 1] = what .. " (" .. tostring(got) .. ")" end
end
-- within a part of the size on the standard grid at medium density
function pc.near(what, v, r, tol)
  pc.check(what, math.abs(v / r - 1) <= tol, string.format("%.1f against %.1f mm", v, r))
end
-- the sizes of the last cloth in mm: its bands (2h+1 rows), pane, motifs
function pc.sizes(bandh)
  local m = librocade.last.designcheck.metrics
  local mm = m.stitchmm
  return {band = (2 * bandh + 1) * mm, pane = m.pane.H * mm, motif = m.height * m.pane.H * mm}
end
function pc.cloth(lat, k, bandh)
  local s = pc.sizes(bandh)
  local m = librocade.last.designcheck.metrics
  pc.ref[lat] = pc.ref[lat] or s
  local r = pc.ref[lat]
  texio.write_nl("term and log", string.format("SIZES %s: band %.1f pane %.1f motif %.1f mm",
    k, s.band, s.pane, s.motif))
  pc.near(k .. ": band", s.band, r.band, 0.08)
  pc.near(k .. ": pane", s.pane, r.pane, 0.08)
  pc.near(k .. ": motif", s.motif, r.motif, 0.10)
  pc.check(k .. ": no motif touches", (m.touch or 0) == 0, m.touch)
  pc.check(k .. ": not empty", not m.gap or m.gap < 1.45, m.gap)
end
function pc.finish()
  if #pc.bad == 0 then
    texio.write_nl("term and log", "all " .. pc.n .. " proportion checks passed")
  else
    for _, b in ipairs(pc.bad) do texio.write_nl("term and log", "FAILED: " .. b) end
    tex.error(#pc.bad .. " of " .. pc.n .. " proportion checks failed")
  end
end
