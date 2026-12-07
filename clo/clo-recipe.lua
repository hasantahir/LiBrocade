-- clo-recipe.lua: inverse Stearns-Noechel blend solver, illustrative fibre
-- palettes and weave composition for clo.
--
-- Copyright (C) 2026 the clo authors.
-- Licensed under AGPL-3.0-or-later OR LicenseRef-Commercial.
--
-- Predicting fibre blend recipes from reflectance spectra is established
-- colour science; Stearns and Noechel (1944) formulated their empirical
-- mixing function for wool blend recipe prediction. This module implements
-- an inverse solver over clo's 31-band Stearns-Noechel model so that target
-- colours (for example extracted from a photograph by tools/clo_palette.py)
-- can be carried through to a carding recipe, a yarn definition, a draft,
-- a Cusick drape simulation, and WIF / Irawan-Marschner exports in one
-- reproducible LuaLaTeX document.
--
-- DATA HONESTY AND LIMITATIONS:
--   1. The three built-in fibre palettes ('hebridean', 'natural', 'studio')
--      are ILLUSTRATIVE. Their 31-band reflectance curves are smooth
--      Jakob-Hanika spectral upsamplings from chosen sRGB colours, NOT
--      spectrophotometric measurements of dyed wool. Supply measured 31-band
--      spectra (via \clofibre{...}{spectrum={...}} or a custom fibre list)
--      for physical work.
--   2. The Stearns-Noechel function (default wool constant b = 0.15) is
--      least reliable when blending strongly contrasting dyed fleeces, which
--      is precisely the regime favoured by a positive 'dispersion' weight.
--      Predicted high-contrast recipes should be treated as illustrative
--      until checked by dyeing four contrasting fleeces, blending them to a
--      predicted recipe, measuring the result, and refitting b with
--      \clofitblend.

local C = require("clo-colour")
local Y = require("clo-yarn")

local M = {}
local floor, ceil, sqrt, abs, max, min = math.floor, math.ceil, math.sqrt, math.abs, math.max, math.min

local function err(msg) error("clo: " .. msg, 0) end

---------------------------------------------------------------------------
-- Illustrative fibre palettes (sRGB colours upsampled via Jakob-Hanika;
-- NOT spectrophotometric measurements)
---------------------------------------------------------------------------
M.palette_specs = {
  hebridean = {
    label = "Hebridean-style palette (16 illustrative sRGB-upsampled fleeces)",
    illustrative = true,
    fibres = {
      { id = "peat",      label = "Peat soot",        srgb = "221C18" },
      { id = "fleece",    label = "Undyed fleece",    srgb = "EDE5D2" },
      { id = "heather",   label = "Heather bell",     srgb = "8F3878" },
      { id = "gorse",     label = "Whin / gorse",     srgb = "DAA61E" },
      { id = "crottle",   label = "Crottle lichen",   srgb = "994D20" },
      { id = "loch",      label = "Sea loch",         srgb = "205478" },
      { id = "slate",     label = "Slate grey",       srgb = "4E5F6E" },
      { id = "bracken",   label = "Autumn bracken",   srgb = "BF5322" },
      { id = "lichen",    label = "Moor lichen",      srgb = "7D9644" },
      { id = "moss",      label = "Bog moss",         srgb = "2A5430" },
      { id = "rowan",     label = "Rowan berry",      srgb = "BC2B28" },
      { id = "blaeberry", label = "Blaeberry",        srgb = "3A2F6A" },
      { id = "granite",   label = "Granite grey",     srgb = "9C978E" },
      { id = "claret",    label = "Claret",           srgb = "6E1F32" },
      { id = "ochre",     label = "Peat ochre",       srgb = "C98934" },
      { id = "kelp",      label = "Kelp green",       srgb = "1C6E6A" },
    },
  },
  natural = {
    label = "Botanical-dye palette (12 illustrative sRGB-upsampled fleeces)",
    illustrative = true,
    fibres = {
      { id = "peat",      label = "Peat soot",        srgb = "261E19" },
      { id = "fleece",    label = "Undyed fleece",    srgb = "EFE7D4" },
      { id = "blackface", label = "Grey fleece",      srgb = "78736A" },
      { id = "crottle",   label = "Crottle lichen",   srgb = "8E461E" },
      { id = "myrtle",    label = "Bog myrtle",       srgb = "9A8B3A" },
      { id = "gorse",     label = "Gorse blossom",    srgb = "CFA128" },
      { id = "heather",   label = "Heather tips",     srgb = "6B6E36" },
      { id = "blaeberry", label = "Blaeberry",        srgb = "4A3B62" },
      { id = "dulse",     label = "Red dulse",        srgb = "843038" },
      { id = "alder",     label = "Alder bark",       srgb = "543828" },
      { id = "woad",      label = "Woad",             srgb = "2E5170" },
      { id = "birch",     label = "Birch leaf",       srgb = "B89D46" },
    },
  },
  studio = {
    label = "Wide-gamut palette (19 illustrative sRGB-upsampled fleeces)",
    illustrative = true,
    fibres = {
      { id = "charcoal",  label = "Charcoal",         srgb = "1E1F22" },
      { id = "ecru",      label = "Ecru fleece",      srgb = "F2EBD8" },
      { id = "prussian",  label = "Deep blue",        srgb = "153A66" },
      { id = "azure",     label = "Azure blue",       srgb = "2482CC" },
      { id = "turquoise", label = "Turquoise",        srgb = "188E90" },
      { id = "emerald",   label = "Pine green",       srgb = "1B6B44" },
      { id = "moss",      label = "Moss green",       srgb = "3A5E34" },
      { id = "lichen",    label = "Lichen green",     srgb = "8BA042" },
      { id = "gold",      label = "Gorse gold",       srgb = "E4B222" },
      { id = "amber",     label = "Amber",            srgb = "E08B28" },
      { id = "vermilion", label = "Vermilion",        srgb = "D63A24" },
      { id = "crimson",   label = "Crimson",          srgb = "A21E34" },
      { id = "heather",   label = "Heather magenta",  srgb = "96367C" },
      { id = "blaeberry", label = "Indigo violet",    srgb = "3A2E6E" },
      { id = "rust",      label = "Bracken rust",     srgb = "B04A22" },
      { id = "sandstone", label = "Sandstone",        srgb = "D4B082" },
      { id = "slate",     label = "Slate",            srgb = "526474" },
      { id = "umber",     label = "Umber",            srgb = "4A3526" },
      { id = "granite",   label = "Granite",          srgb = "A29E96" },
    },
  },
}

local palette_cache = {}

-- Compile a palette (31-band spectra, Lab, linear RGB, pairwise Lab distances)
function M.get_palette(name_or_list, sn_b)
  sn_b = sn_b or 0.15
  local cache_key
  local spec
  if type(name_or_list) == "string" then
    spec = M.palette_specs[name_or_list]
    if not spec then
      err("unknown fibre palette '" .. name_or_list .. "' (use hebridean, natural or studio)")
    end
    cache_key = name_or_list .. "|" .. string.format("%.4f", sn_b)
    if palette_cache[cache_key] then return palette_cache[cache_key] end
  elseif type(name_or_list) == "table" then
    spec = { label = "Custom palette", fibres = name_or_list }
  else
    err("palette must be a palette name or a list of fibres")
  end

  local sn = C.stearns_noechel(sn_b)
  local items = {}
  local any_illustrative = false
  for idx, entry in ipairs(spec.fibres) do
    local f
    local is_measured = (entry.spectrum ~= nil) or (entry.R ~= nil and entry.source == "spectrum")
    if entry.R and entry.lin then
      f = entry
    else
      f = Y.make_fibre(entry.id or entry.name or ("f" .. idx), { srgb = entry.srgb, spectrum = entry.spectrum })
    end
    if not is_measured then any_illustrative = true end
    local lab = { C.lab(f.lin[1], f.lin[2], f.lin[3]) }
    local chroma = sqrt(lab[2] * lab[2] + lab[3] * lab[3])
    local F = {}
    for l = 1, #C.lambda do F[l] = sn.f(f.R[l]) end
    items[idx] = {
      id = entry.id or entry.name or f.name,
      label = entry.label or entry.id or f.name,
      srgb = C.linear_to_hex(f.lin[1], f.lin[2], f.lin[3]),
      R = f.R,
      lin = f.lin,
      lab = lab,
      chroma = chroma,
      F = F,
      illustrative = not is_measured,
    }
  end

  -- Precompute pairwise CIELAB distances between palette fleeces
  local K = #items
  local dist = {}
  for i = 1, K do
    dist[i] = {}
    for j = 1, K do
      local dL = items[i].lab[1] - items[j].lab[1]
      local da = items[i].lab[2] - items[j].lab[2]
      local db = items[i].lab[3] - items[j].lab[3]
      dist[i][j] = sqrt(dL * dL + da * da + db * db)
    end
  end

  local compiled = {
    name = type(name_or_list) == "string" and name_or_list or "custom",
    label = spec.label,
    illustrative = (spec.illustrative ~= nil) and spec.illustrative or any_illustrative,
    items = items,
    dist = dist,
    sn_b = sn_b,
  }
  if cache_key then palette_cache[cache_key] = compiled end
  return compiled
end

---------------------------------------------------------------------------
-- Helper: resolve target spec (hex string, linear rgb, or 31-band R)
---------------------------------------------------------------------------
local function resolve_target(target)
  if type(target) == "string" then
    local r, g, b = C.hex_to_srgb(target)
    local lin = { C.to_linear(r), C.to_linear(g), C.to_linear(b) }
    local R = C.upsample(lin[1], lin[2], lin[3])
    local lin2 = { C.spectrum_to_linear(R) }
    return R, lin2, { C.lab(lin2[1], lin2[2], lin2[3]) }, C.linear_to_hex(lin[1], lin[2], lin[3])
  elseif type(target) == "table" and #target == 31 then
    local lin = { C.spectrum_to_linear(target) }
    return target, lin, { C.lab(lin[1], lin[2], lin[3]) }, C.linear_to_hex(lin[1], lin[2], lin[3])
  elseif type(target) == "table" and #target == 3 then
    local R = C.upsample(target[1], target[2], target[3])
    local lin2 = { C.spectrum_to_linear(R) }
    return R, lin2, { C.lab(lin2[1], lin2[2], lin2[3]) }, C.linear_to_hex(target[1], target[2], target[3])
  else
    err("target colour must be a hex string, {r,g,b} linear triplet, or 31-band spectrum")
  end
end

-- Evaluate Stearns-Noechel blended spectrum and metrics for simplex weights w
local function eval_blend(items, dist, w, sn, target_F, target_lin)
  local NL = #C.lambda
  local K = #items
  local R = {}
  local rms2 = 0
  for l = 1, NL do
    local Fsum = 0
    for k = 1, K do
      if w[k] > 0 then Fsum = Fsum + w[k] * items[k].F[l] end
    end
    local rl = min(max(sn.inv(Fsum), 0), 1)
    R[l] = rl
    local df = Fsum - target_F[l]
    rms2 = rms2 + df * df
  end
  local lin = { C.spectrum_to_linear(R) }
  local de00 = C.delta_e00(lin, target_lin)
  local disp = 0
  for i = 1, K do
    if w[i] > 0 then
      for j = i + 1, K do
        if w[j] > 0 then
          disp = disp + 2 * w[i] * w[j] * dist[i][j]
        end
      end
    end
  end
  return R, lin, de00, disp, sqrt(rms2 / NL)
end

-- Exact 2-coordinate simplex descent minimising ||F^T w - f_t||^2
local function solve_sn_nnls(items, target_F, iters)
  local K = #items
  local NL = #C.lambda
  local w = {}
  for k = 1, K do w[k] = 1 / K end
  local curF = {}
  for l = 1, NL do
    local s = 0
    for k = 1, K do s = s + w[k] * items[k].F[l] end
    curF[l] = s
  end
  for _ = 1, (iters or 80) do
    for i = 1, K do
      for j = i + 1, K do
        if w[i] > 0 or w[j] > 0 then
          local num, den = 0, 0
          local Fi, Fj = items[i].F, items[j].F
          for l = 1, NL do
            local d = Fi[l] - Fj[l]
            num = num + (target_F[l] - curF[l]) * d
            den = den + d * d
          end
          if den > 1e-12 then
            local step = num / den
            if step > w[j] then step = w[j] end
            if step < -w[i] then step = -w[i] end
            if abs(step) > 1e-9 then
              w[i] = w[i] + step
              w[j] = w[j] - step
              for l = 1, NL do curF[l] = curF[l] + step * (Fi[l] - Fj[l]) end
            end
          end
        end
      end
    end
  end
  return w
end

-- Polish weights on an active index set under CIEDE2000 + dispersion objective
local function polish_simplex(items, dist, active, w_init, sn, target_F, target_lin, dispersion, tol_de)
  local K = #items
  local w = {}
  for k = 1, K do w[k] = w_init[k] or 0 end
  local s = 0
  for _, idx in ipairs(active) do s = s + w[idx] end
  if s <= 0 then
    for _, idx in ipairs(active) do w[idx] = 1 / #active end
  else
    for _, idx in ipairs(active) do w[idx] = w[idx] / s end
  end

  local function obj(ww)
    local _, _, de00, dp, rms = eval_blend(items, dist, ww, sn, target_F, target_lin)
    local over = max(0, de00 - tol_de)
    -- At dispersion=0 minimise spectral and perceptual error strictly;
    -- as dispersion rises, favour broader inter-fibre colour contrast while
    -- penalising excursions above tol_de.
    local rms_w = (1 - 0.85 * dispersion) * 0.25
    local de_w = (1 - 0.70 * dispersion) * 0.85 + 0.25
    local fidelity = de_w * de00 * de00 + 180.0 * over * over + rms_w * rms * rms
    local reward = dispersion * 0.16 * dp
    return fidelity - reward, de00, dp
  end

  local best_val = obj(w)
  local steps = { 0.16, 0.08, 0.04, 0.02, 0.01, 0.005, 0.002 }
  for _, delta in ipairs(steps) do
    for _ = 1, 6 do
      local improved = false
      for a = 1, #active do
        local i = active[a]
        for b = 1, #active do
          if a ~= b then
            local j = active[b]
            if w[j] >= delta then
              w[i] = w[i] + delta
              w[j] = w[j] - delta
              local val = obj(w)
              if val < best_val - 1e-9 then
                best_val = val
                improved = true
              else
                w[i] = w[i] - delta
                w[j] = w[j] + delta
              end
            end
          end
        end
      end
      if not improved then break end
    end
  end
  return w, best_val
end

---------------------------------------------------------------------------
-- Public: Inverse Stearns-Noechel blend solver
---------------------------------------------------------------------------
function M.invert_blend(target, palette_name, opts)
  opts = opts or {}
  local sn_b = tonumber(opts["sn-b"] or opts.sn_b) or 0.15
  local dispersion = tonumber(opts.dispersion)
  if dispersion == nil then dispersion = 0.65 end
  dispersion = min(max(dispersion, 0), 1)
  local max_fibres = floor(tonumber(opts["max-fibres"] or opts.max_fibres) or 5)
  local min_frac = tonumber(opts["min-fraction"] or opts.min_fraction) or 0.05
  local tol_de = tonumber(opts.tolerance) or 1.5

  local palette = M.get_palette(palette_name or "hebridean", sn_b)
  local items, dist = palette.items, palette.dist
  local K = #items
  local sn = C.stearns_noechel(sn_b)

  local target_R, target_lin, target_lab, target_hex = resolve_target(target)
  local target_F = {}
  for l = 1, #C.lambda do target_F[l] = sn.f(target_R[l]) end

  -- 1. Baseline Stearns-Noechel simplex NNLS
  local w_nnls = solve_sn_nnls(items, target_F, 90)
  local all_idx = {}
  for k = 1, K do all_idx[k] = k end

  -- 2. Second starting point weighting higher-chroma fibres near target lightness
  local w_vivid = {}
  local sum_v = 0
  for k = 1, K do
    local dL = abs(items[k].lab[1] - target_lab[1])
    local score = (0.3 + items[k].chroma / 45.0) / (1.0 + dL / 40.0)
    w_vivid[k] = score
    sum_v = sum_v + score
  end
  for k = 1, K do w_vivid[k] = w_vivid[k] / sum_v end

  local w1, val1 = polish_simplex(items, dist, all_idx, w_nnls, sn, target_F, target_lin, dispersion, tol_de)
  local w2, val2 = polish_simplex(items, dist, all_idx, w_vivid, sn, target_F, target_lin, dispersion, tol_de)
  local w_best = (val2 < val1) and w2 or w1

  local function prune_and_polish(w_src, disp_scale)
    local ranked = {}
    for k = 1, K do
      if w_src[k] >= 1e-4 then ranked[#ranked + 1] = { k = k, w = w_src[k] } end
    end
    table.sort(ranked, function(a, b) return a.w > b.w end)
    local active = {}
    for i = 1, min(#ranked, max_fibres) do
      if i <= 3 or ranked[i].w >= min_frac * 0.6 then
        active[#active + 1] = ranked[i].k
      end
    end
    if #active == 0 then active = { 1 } end
    local wp = {}
    for k = 1, K do wp[k] = 0 end
    for _, idx in ipairs(active) do wp[idx] = w_src[idx] end
    local ws = polish_simplex(items, dist, active, wp, sn, target_F, target_lin, dispersion * disp_scale, tol_de)
    local fa = {}
    for _, idx in ipairs(active) do
      if ws[idx] >= min_frac then fa[#fa + 1] = idx end
    end
    if #fa == 0 then fa = { active[1] } end
    if #fa < #active then
      ws = polish_simplex(items, dist, fa, ws, sn, target_F, target_lin, dispersion * disp_scale * 0.5, tol_de)
    end
    local _, _, de_val, dp_val = eval_blend(items, dist, ws, sn, target_F, target_lin)
    if de_val > tol_de + 0.3 then
      ws = polish_simplex(items, dist, fa, ws, sn, target_F, target_lin, 0.0, 0.2)
      _, _, de_val, dp_val = eval_blend(items, dist, ws, sn, target_F, target_lin)
    end
    return ws, fa, de_val, dp_val
  end

  local w_sparse, final_active, de_s, dp_s = prune_and_polish(w_best, 0.85)
  if de_s > tol_de + 0.3 then
    local w_n, fa_n, de_n, dp_n = prune_and_polish(w_nnls, 0.25)
    if de_n < de_s - 0.2 then
      w_sparse, final_active, de_s, dp_s = w_n, fa_n, de_n, dp_n
    end
  end

  -- 3. Round to integer percentages summing to 100%, minimising CIEDE2000
  local pcts = {}
  local tot_pct = 0
  for _, idx in ipairs(final_active) do
    local p = max(1, floor(w_sparse[idx] * 100 + 0.5))
    pcts[idx] = p
    tot_pct = tot_pct + p
  end
  local function w_from_pcts(p_map)
    local ww = {}
    for k = 1, K do ww[k] = 0 end
    local s = 0
    for _, idx in ipairs(final_active) do s = s + p_map[idx] end
    for _, idx in ipairs(final_active) do ww[idx] = p_map[idx] / s end
    return ww
  end
  while tot_pct ~= 100 do
    local dir = (tot_pct < 100) and 1 or -1
    local best_idx, best_de = nil, 1e9
    for _, idx in ipairs(final_active) do
      if pcts[idx] + dir >= 1 then
        pcts[idx] = pcts[idx] + dir
        local _, _, de00 = eval_blend(items, dist, w_from_pcts(pcts), sn, target_F, target_lin)
        if de00 < best_de then best_de, best_idx = de00, idx end
        pcts[idx] = pcts[idx] - dir
      end
    end
    if not best_idx then break end
    pcts[best_idx] = pcts[best_idx] + dir
    tot_pct = tot_pct + dir
  end

  local w_final = w_from_pcts(pcts)
  local R_b, lin_b, de00, disp_de, rms = eval_blend(items, dist, w_final, sn, target_F, target_lin)
  local hex_b = C.linear_to_hex(lin_b[1], lin_b[2], lin_b[3])
  local lab_b = { C.lab(lin_b[1], lin_b[2], lin_b[3]) }

  local recipe = {}
  local any_illus = false
  for _, idx in ipairs(final_active) do
    local it = items[idx]
    if it.illustrative then any_illus = true end
    recipe[#recipe + 1] = {
      fibre = it.id,
      label = it.label,
      pct = pcts[idx],
      fraction = pcts[idx] / 100,
      hex = it.srgb,
      lin = it.lin,
      lab = it.lab,
      R = it.R,
      illustrative = it.illustrative,
    }
  end
  table.sort(recipe, function(a, b)
    if a.pct ~= b.pct then return a.pct > b.pct end
    return a.fibre < b.fibre
  end)

  local bparts = {}
  for _, r in ipairs(recipe) do bparts[#bparts + 1] = string.format("%s:%d", r.fibre, r.pct) end

  return {
    palette = palette.name,
    palette_label = palette.label,
    illustrative = any_illus,
    sn_b = sn_b,
    dispersion_param = dispersion,
    tolerance = tol_de,
    within_tolerance = (de00 <= tol_de),
    recipe = recipe,
    blend_string = table.concat(bparts, ", "),
    R = R_b,
    lin = lin_b,
    hex = hex_b,
    lab = lab_b,
    target_R = target_R,
    target_lin = target_lin,
    target_hex = target_hex,
    target_lab = target_lab,
    delta_e00 = de00,
    dispersion_de = disp_de,
    spectral_rms = rms,
  }
end

---------------------------------------------------------------------------
-- Compose a woven cloth structure from yarn roles
---------------------------------------------------------------------------
-- style: "herringbone" | "windowpane" | "gunclub" | "barleycorn" | "tartan"
function M.compose_weave(style, yarn_names, opts)
  opts = opts or {}
  style = (style or "windowpane"):lower()
  local w = yarn_names.warp or "warp"
  local f = yarn_names.weft or w
  local a1 = yarn_names.accent1 or f
  local a2 = yarn_names.accent2 or a1

  if style == "herringbone" then
    local period = floor(tonumber(opts.period) or 12)
    return {
      weave = string.format("herringbone 2/2 %d broken", period),
      warp = "1 " .. w,
      weft = "1 " .. f,
      description = string.format("2/2 broken herringbone (%d-end chevron)", period),
    }
  elseif style == "windowpane" then
    local ground = floor(tonumber(opts.ground) or 22)
    local pane = floor(tonumber(opts.pane) or 2)
    return {
      weave = "twill 2/2 Z",
      warp = string.format("%d %s, %d %s", ground, w, pane, a1),
      weft = string.format("%d %s, %d %s", ground, f, pane, a2),
      description = string.format("2/2 Z twill ground with %d-thread windowpane overcheck", pane),
    }
  elseif style == "gunclub" then
    local blk = floor(tonumber(opts.block) or 4)
    return {
      weave = "twill 2/2 Z",
      warp = string.format("%d %s, %d %s, %d %s, %d %s", blk, a2, blk, w, blk, a2, blk, f),
      weft = string.format("%d %s, %d %s, %d %s, %d %s", blk, a2, blk, w, blk, a2, blk, f),
      description = "2/2 Z twill gun-club check",
    }
  elseif style == "barleycorn" then
    return {
      threading = "1 2 3 4 5 6 7 8",
      tieup = "1:1+2+5+7, 2:2+3+6+8, 3:3+4+7+1, 4:4+5+8+2, 5:1+3+5+6, 6:2+4+6+7, 7:3+5+7+8, 8:4+6+8+1",
      treadling = "1 2 3 4 5 6 7 8",
      warp = string.format("1 %s, 1 %s", w, f),
      weft = string.format("1 %s, 1 %s", f, w),
      description = "8-shaft barleycorn weave",
    }
  elseif style == "tartan" then
    local nW = floor(tonumber(opts.n_warp) or 18)
    local nF = floor(tonumber(opts.n_weft) or 14)
    local nA = floor(tonumber(opts.n_accent1) or 4)
    local nB = floor(tonumber(opts.n_accent2) or 2)
    local function even(x, lo) x = max(lo, x); return x + (x % 2) end
    nW, nF, nA, nB = even(nW, 8), even(nF, 6), even(nA, 2), even(nB, 2)
    local tc = string.format("W/%d A%d W4 F%d B/%d", nW, nA, nF, nB)
    return {
      weave = "twill 2/2 Z",
      threadcount = tc,
      description = string.format("Symmetrical 2/2 Z twill tartan (%s, illustrative)", tc),
    }
  else
    err("unknown weave style '" .. style .. "' (herringbone, windowpane, gunclub, barleycorn or tartan)")
  end
end

return M
