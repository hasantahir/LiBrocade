-- The checks of tests/librocade-topology.tex (loaded by it; not run on its
-- own): the last woven cloth hangs together.
topo = {n = 0, failed = 0}
function topo.check(what)
  local T = librocade.lasttopology
  topo.n = topo.n + 1
  local ok = T and T.hangs == "yes"
  texio.write_nl("term and log", (ok and "ok   " or "FAIL ") .. what
    .. (T and string.format(" (%d ends, %d picks, interlacing %s%%, longest face floats %d and %d)",
      T.ends, T.picks, T.interlacing, T.weftfloat, T.warpfloat) or ""))
  if not ok then topo.failed = topo.failed + 1 end
end
function topo.report()
  texio.write_nl("term and log", "")
  if topo.failed > 0 then
    texio.write_nl("term and log", topo.failed .. " of " .. topo.n .. " topology checks failed")
    tex.error("topology checks failed")
  else
    texio.write_nl("term and log", "all " .. topo.n .. " topology checks passed")
  end
end
