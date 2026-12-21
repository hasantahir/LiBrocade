#!/usr/bin/env python3
"""
caustic_forge.py: librocade (.tex / .json) or vector .pdf ->
  Exact Meyron-Merigot-Thibert Cartesian-Oval Caustic Lens (watertight OBJ with
  exact analytical split normals + STL + surface NPZ + honest OTM Color Mask +
  STS Nanomachining Report + Automated 3-Gate Ray-Trace Verification + optional
  3-Lens RGB Laser System).
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import pymupdf as fitz
from PIL import Image

from refractor_solver import (
    RGB_LASER_WAVELENGTHS_NM,
    analyze_manufacturability,
    build_exact_crease_split_mesh,
    build_unified_3sector_mesh,
    compute_laguerre_grid,
    export_exact_obj,
    export_stl_from_tris,
    pmma_ior,
    precompute_source_rays,
    solve_exact_refractor,
)


def find_librocade_dir(tex_path: Path, explicit_dir: str | None) -> Path | None:
    """Locate the directory containing librocade.sty and librocade.lua."""
    candidates = []
    if explicit_dir:
        candidates.append(Path(explicit_dir).expanduser().resolve())
    p = tex_path.parent
    candidates.extend([p, p.parent, p.parent.parent, Path.cwd(), Path.cwd().parent, Path.cwd() / "librocade"])
    for cand in candidates:
        if (cand / "librocade.sty").is_file() and (cand / "librocade.lua").is_file():
            return cand
    return None


def compile_tex(
    tex_path: Path,
    build_dir: Path,
    librocade_dir: Path | None,
    lattice: str = "auto",
    brick_aspect: float = 0.0,
) -> tuple[Path, Path | None]:
    """
    Compile a .tex file with lualatex.
    Automatically ensures a structured .json stitch grid is exported for librocade sources,
    and optionally configures default lattice / brick-aspect via \\lisetup when overridden.
    """
    if shutil.which("lualatex") is None:
        raise RuntimeError("lualatex not found in PATH. Install TeX Live / MacTeX first.")

    src_text = tex_path.read_text(encoding="utf-8", errors="replace")
    uses_librocade = bool(re.search(r"\\usepackage(?:\[[^\]]*\])?\{[^}]*librocade[^}]*\}", src_text))
    explicit_json_call = bool(re.search(r"\\(lijson|liexportall|licausticexport)\b", src_text))

    env = os.environ.copy()
    search_dirs = [str(tex_path.parent)]
    if librocade_dir is not None:
        search_dirs.insert(0, str(librocade_dir))
    sep = ";" if os.name == "nt" else ":"
    extra_path = sep.join(search_dirs) + sep
    env["TEXINPUTS"] = extra_path + env.get("TEXINPUTS", "")
    env["LUAINPUTS"] = extra_path + env.get("LUAINPUTS", "")

    auto_json_path = build_dir / f"{tex_path.stem}_librocade.json"
    if auto_json_path.exists():
        auto_json_path.unlink()

    before_jsons = {p: p.stat().st_mtime for p in build_dir.glob("*.json")}

    setup_opts = []
    if lattice and lattice != "auto":
        setup_opts.append(f"lattice={lattice}")
    if brick_aspect and brick_aspect > 0.0:
        setup_opts.append(f"brick-aspect={brick_aspect:g}")

    compile_target = tex_path
    if uses_librocade and (not explicit_json_call or setup_opts):
        wrapper = build_dir / f"_{tex_path.stem}_caustic_wrapper.tex"
        pos_path = tex_path.as_posix()
        json_posix = auto_json_path.as_posix()
        lines = []
        if setup_opts:
            lines.append(f"\\AtBeginDocument{{\\lisetup{{{', '.join(setup_opts)}}}}}")
        if not explicit_json_call:
            lines.append(f"\\AtEndDocument{{\\lijson[title={{{tex_path.stem}}}]{{{json_posix}}}}}")
        lines.append(f"\\input{{{pos_path}}}")
        wrapper.write_text("\n".join(lines) + "\n", encoding="utf-8")
        compile_target = wrapper

    cmd = [
        "lualatex",
        "-interaction=nonstopmode",
        "-halt-on-error",
        f"-jobname={tex_path.stem}",
        f"-output-directory={build_dir}",
        str(compile_target),
    ]
    res = subprocess.run(cmd, cwd=str(build_dir), env=env, capture_output=True, text=True)
    if res.returncode != 0:
        print(res.stdout[-2000:])
        raise RuntimeError(f"LuaLaTeX compilation failed for {tex_path}")

    pdf_path = build_dir / f"{tex_path.stem}.pdf"
    found_json: Path | None = None
    if auto_json_path.is_file():
        found_json = auto_json_path
    elif uses_librocade:
        updated = []
        for cand in build_dir.glob("*.json"):
            if cand.name.endswith("_scene.json"):
                continue
            if cand not in before_jsons or cand.stat().st_mtime > before_jsons[cand]:
                updated.append(cand)
        if updated:
            found_json = max(updated, key=lambda p: p.stat().st_mtime)

    return pdf_path, found_json


def hex_to_srgb(hx: str) -> np.ndarray:
    hx = hx.strip().lstrip("#")
    if len(hx) != 6:
        return np.array([1.0, 1.0, 1.0], dtype=np.float64)
    return np.array([int(hx[i:i + 2], 16) / 255.0 for i in (0, 2, 4)], dtype=np.float64)


def srgb_to_linear(c: np.ndarray) -> np.ndarray:
    return np.power(np.clip(c, 0.0, 1.0), 2.2)


def linear_to_srgb(c: np.ndarray) -> np.ndarray:
    return np.power(np.clip(c, 0.0, 1.0), 1.0 / 2.2)


def load_librocade_json(
    json_path: Path,
    target_res: int = 0,
    proj_mm: float = 100.0,
    trim_margins: bool = False,
    strict: bool = False,
    mirror_for_front_view: bool = True,
    min_thread_luma: float = 0.15,
    stitch_relief: float = 0.0,
    lattice_override: str = "auto",
    brick_aspect_override: float = 0.0,
):
    """
    Decode a native librocade v3.x JSON stitch grid into physically honest linear
    optical irradiance (lum, 0 = dark ground) and linear RGB + filter-transmittance maps:
      - Preserves 品字格 (pinzi) half-brick odd-row stagger, brick_aspect (v3.4+,
        where Px = warp_aspect and Py = 1 / brick_aspect so 2:1 bricks have exact
        45-degree half-brick diagonals), and warp_aspect.
      - Backwards-compatible with v3.0-v3.3 JSON files lacking brick_aspect (defaults to 1.0)
        and supports the lattice=tianzi synonym of square.
      - Mirrors horizontally by default (mirror_for_front_view=True) so the projected
        brocade viewed from the lens side (matching real viewers) faces the exact right
        direction rather than mirrored left-to-right.
      - Preserves each thread's true relative brightness & color tone in linear light
        (dark threads like #24523A stay deep forest green instead of being boosted to
        bright mint), with a configurable min_thread_luma floor for optical resolvability.
      - Optional stitch_relief (0..0.4) adds subtle inter-brick / inter-stitch thread
        shading so individual woven bricks remain visually distinct without creating
        stray-light gaps.
    """
    doc = json.loads(json_path.read_text(encoding="utf-8"))
    if doc.get("generator") != "librocade":
        raise ValueError(f"{json_path} is not a librocade JSON cloth export.")

    w, h = int(doc["w"]), int(doc["h"])
    lattice = str(doc.get("lattice", "square")).lower()
    if lattice_override and lattice_override != "auto":
        lattice = lattice_override.lower()
    if lattice == "tianzi":
        lattice = "square"
    is_pinzi = lattice == "pinzi"

    warp_aspect = max(float(doc.get("warp_aspect", 1.0)), 1e-6)
    if brick_aspect_override and brick_aspect_override > 0.0:
        brick_aspect = float(brick_aspect_override) if is_pinzi else 1.0
    else:
        brick_aspect = float(doc.get("brick_aspect", 1.0)) if is_pinzi else 1.0
    brick_aspect = max(brick_aspect, 1e-6)

    pal = doc.get("palette", {})
    ground_hex = str(pal.get("ground", "#000000"))
    threads_hex = list(pal.get("threads", ["#FFFFFF"]))
    pal_source = pal.get("source") or doc.get("palette_source") or ""

    ground_srgb = hex_to_srgb(ground_hex)
    thread_srgbs = [hex_to_srgb(c) for c in threads_hex]
    thread_lins = [srgb_to_linear(c) for c in thread_srgbs]
    ground_luma = float(0.2126 * ground_srgb[0] + 0.7152 * ground_srgb[1] + 0.0722 * ground_srgb[2])

    # Decode RLE rows (r = 0 is bottom row, matching Cartesian +Y upward)
    grid = np.zeros((h, w), dtype=np.int32)
    for r, row_str in enumerate(doc.get("rows", [])):
        if not row_str or r >= h:
            continue
        col = 0
        for token in row_str.split(","):
            s_str, cnt_str = token.split(":")
            s, cnt = int(s_str), int(cnt_str)
            end = min(col + cnt, w)
            grid[r, col:end] = s
            col = end

    r_offset = 0
    if trim_margins and np.any(grid > 0):
        ys, xs = np.where(grid > 0)
        pad_x = 2
        pad_y = max(2, int(round(2 * brick_aspect)))
        r0, r1 = max(0, int(ys.min()) - pad_y), min(h, int(ys.max()) + pad_y + 1)
        c0, c1 = max(0, int(xs.min()) - pad_x), min(w, int(xs.max()) + pad_x + 1)
        grid = grid[r0:r1, c0:c1]
        r_offset = r0  # Preserve pinzi odd/even row stagger parity
        h, w = grid.shape

    # Exact v3.4+ brick geometry in stitch-size units (matching librocade.lua M.finish/M.svg/M.png):
    #   cell_w = warp_aspect, cell_h = 1 / brick_aspect  =>  brick ratio = warp_aspect * brick_aspect
    cell_w = warp_aspect
    cell_h = 1.0 / brick_aspect
    phys_w = (w + (0.5 if is_pinzi else 0.0)) * cell_w
    phys_h = h * cell_h
    side = max(phys_w, phys_h)

    if is_pinzi:
        # Resolve both horizontal half-brick offsets and vertical brick rows cleanly
        min_res_x = int(math.ceil(1.5 * side / cell_w))
        min_res_y = int(math.ceil(side / cell_h))
        min_pinzi_res = max(min_res_x, min_res_y)
    else:
        min_pinzi_res = int(math.ceil(max(side / cell_w, side / cell_h)))
    if target_res <= 0:
        # Auto-select clean pinzi-resolving resolution (e.g. 143 px for standard 10cm 2:1 brick panels)
        target_res = max(min_pinzi_res, 96)

    # Build honest linear RGB and optical flux LUTs:
    # Normalize against the brightest thread peak so max channel transmittance <= 1.0,
    # preserving exact relative tones of every thread (e.g. #24523A stays deep dark green!).
    peak_all = max((float(np.max(c)) for c in thread_lins), default=1.0)
    peak_all = max(peak_all, 1e-6)
    n_threads = len(thread_lins)
    rgb_lin_lut = np.zeros((n_threads + 1, 3), dtype=np.float64)
    flux_lut = np.zeros(n_threads + 1, dtype=np.float64)
    filt_lin_lut = np.zeros((n_threads + 1, 3), dtype=np.float64)

    for k, c_lin in enumerate(thread_lins, start=1):
        c_norm = c_lin / peak_all
        # Required optical flux >= max(c_norm) so passive filter transmittance <= 1.0;
        # enforce min_thread_luma floor so very dark dyes remain optically resolvable.
        f_k = max(float(np.max(c_norm)), float(min_thread_luma))
        rgb_lin_lut[k] = c_norm
        flux_lut[k] = f_k
        # Passive color filter transmittance: flux_k * filt_k == c_norm (exact true cloth RGB!)
        filt_lin_lut[k] = np.clip(c_norm / f_k, 0.0, 1.0)

    # Supersample 4x on exact physical-aspect square canvas
    ss = 4
    S = target_res * ss
    y_phys = (np.arange(S) + 0.5) / S * side - 0.5 * (side - phys_h)
    x_phys = (np.arange(S) + 0.5) / S * side - 0.5 * (side - phys_w)

    r_float = y_phys / cell_h
    r_idx = np.floor(r_float).astype(np.int32)
    valid_r = (r_idx >= 0) & (r_idx < h)
    r_safe = np.clip(r_idx, 0, h - 1)

    row_shift = np.where(((r_safe + r_offset) % 2 == 1) & is_pinzi, 0.5 * cell_w, 0.0)
    c_float = (x_phys[None, :] - row_shift[:, None]) / cell_w
    c_idx = np.floor(c_float).astype(np.int32)
    valid = valid_r[:, None] & (c_idx >= 0) & (c_idx < w)
    c_safe = np.clip(c_idx, 0, w - 1)

    st = np.where(valid, grid[r_safe[:, None], c_safe], 0)
    st_c = np.clip(st, 0, n_threads)

    # Optional woven-stitch luminance relief (subtle darker thread edge without creating zero-flux ground)
    if stitch_relief > 0.0:
        fy = r_float[:, None] - r_idx[:, None]  # [0, 1) within brick/stitch row
        fx = c_float - c_idx                    # [0, 1) within brick/stitch col
        # Smooth woven pillow profile: 1.0 in center, (1 - relief) at brick/stitch boundary
        relief_prof = (1.0 - stitch_relief) + stitch_relief * (np.sin(np.pi * fx) * np.sin(np.pi * fy))
        relief_prof = np.where(st > 0, relief_prof, 0.0)
    else:
        relief_prof = (st > 0).astype(np.float64)

    active_hi = (st > 0).astype(np.float64)
    lum_hi = flux_lut[st_c] * relief_prof
    rgb_lin_hi = rgb_lin_lut[st_c] * relief_prof[..., None]
    filt_lin_hi = filt_lin_lut[st_c] * active_hi[..., None]

    cov = active_hi.reshape(target_res, ss, target_res, ss).mean(axis=(1, 3))
    lum = lum_hi.reshape(target_res, ss, target_res, ss).mean(axis=(1, 3))
    rgb_lin = rgb_lin_hi.reshape(target_res, ss, target_res, ss, 3).mean(axis=(1, 3))
    filt_lin = filt_lin_hi.reshape(target_res, ss, target_res, ss, 3).mean(axis=(1, 3))

    # Crisp stitch boundary threshold (>= 25% cell coverage) avoids tiny anti-aliased edge slivers
    is_lit = cov >= 0.25
    cov_safe = np.maximum(cov, 1e-6)
    # Normalize lit pixel's luminance & colors by active coverage so edge stitches keep honest tone
    lum = np.where(is_lit, lum / cov_safe, 0.0)
    rgb_lin = np.where(is_lit[..., None], np.clip(rgb_lin / cov_safe[..., None], 0.0, 1.0), 0.0)
    filt_lin = np.where(is_lit[..., None], np.clip(filt_lin / cov_safe[..., None], 0.0, 1.0), 0.0)

    if np.sum(lum) <= 1e-12:
        raise ValueError("librocade cloth has zero pattern stitches (all ground).")

    # Mirror left-to-right for front-projection viewing (camera/viewer on lens side looking +Z!)
    if mirror_for_front_view:
        lum = lum[:, ::-1].copy()
        rgb_lin = rgb_lin[:, ::-1, :].copy()
        filt_lin = filt_lin[:, ::-1, :].copy()

    # --- CAUSTIC COMPLIANCE PREFLIGHT CHECKS ---
    active_pct = float(np.mean(lum > 0.0) * 100.0)
    aspect_ratio = phys_w / max(phys_h, 1e-6)
    brick_w_mm = proj_mm * cell_w / max(side, 1.0)
    brick_h_mm = proj_mm * cell_h / max(side, 1.0)
    stitch_mm = min(brick_w_mm, brick_h_mm)
    warnings = []

    print(
        f"   [librocade] {w}x{h} stitches | lattice={lattice} | brick_aspect={brick_aspect:.2f} | "
        f"warp_aspect={warp_aspect:.2f} | cell={brick_w_mm:.2f}x{brick_h_mm:.2f} mm | "
        f"target_res={target_res} px | front_view_mirror={mirror_for_front_view}"
    )
    if ground_luma > 0.15:
        warnings.append(
            f"Ground {ground_hex} has luminance {ground_luma:.2f} (>0.15). "
            "Logical ground is forced to 0 optical flux automatically, but add `caustic` after `palette=...` for a dark PDF."
        )
    if active_pct < 15.0:
        warnings.append(
            f"Active motif coverage is sparse ({active_pct:.1f}% < 15%). "
            "Try passing --trim or using a denser motif to keep lens sag moderate."
        )
    elif active_pct > 55.0:
        warnings.append(
            f"Active motif coverage is dense ({active_pct:.1f}% > 55%), which lowers dark-void caustic contrast."
        )
    if aspect_ratio < 0.65 or aspect_ratio > 1.55:
        warnings.append(
            f"Cloth aspect ratio is {aspect_ratio:.2f}:1 (far from 1:1 square). "
            "A circular caustic disc works best with roughly square panels or stacked bands."
        )
    if stitch_mm < 0.55:
        warnings.append(
            f"Projected brick/stitch height is {stitch_mm:.2f} mm (<0.55 mm on {proj_mm:.0f} mm screen). "
            "Increase stitch-size in LaTeX so an 0.8 mm LED pinhole resolves individual bricks cleanly."
        )
    if not is_pinzi:
        warnings.append(
            f"Lattice is '{lattice}' instead of authentic Li brocade 'pinzi' (品字格). "
            "Apply the `caustic` style (or set `lattice=pinzi, brick-aspect=2`) in LaTeX."
        )
    if target_res < min_pinzi_res:
        warnings.append(
            f"target_res={target_res} is below the {min_pinzi_res} px needed to resolve "
            f"{'pinzi brick rows and half-brick offsets' if is_pinzi else 'individual stitches'} cleanly. "
            f"Pass --target-res {min_pinzi_res} (or 0 for auto)."
        )
    if not pal_source:
        print("   [NOTE] Palette has no recorded archival source in JSON (open provenance item).")

    for msg in warnings:
        print(f"   [CHECK WARNING] {msg}")
    if strict and warnings:
        raise RuntimeError(f"Aborted due to --strict caustic compliance checks ({len(warnings)} warning(s)).")

    meta_extra = {
        "source_mode": "librocade_json",
        "librocade_title": doc.get("title", ""),
        "librocade_grid": [w, h],
        "librocade_lattice": lattice,
        "librocade_brick_aspect": brick_aspect,
        "librocade_warp_aspect": warp_aspect,
        "librocade_technique": doc.get("technique", "brocade"),
        "librocade_ground_direction": doc.get("ground_direction", "h"),
        "librocade_ground": ground_hex,
        "librocade_threads": threads_hex,
        "palette_provenance": pal_source if pal_source else "unrecorded",
        "librocade_screening": doc.get("screening", {}),
        "target_res": target_res,
        "mirrored_for_front_view": mirror_for_front_view,
        "min_thread_luma": min_thread_luma,
        "stitch_relief": stitch_relief,
        "active_coverage_pct": round(active_pct, 2),
        "projected_stitch_mm": round(stitch_mm, 3),
        "projected_brick_w_mm": round(brick_w_mm, 3),
        "projected_brick_h_mm": round(brick_h_mm, 3),
        "compliance_warnings": warnings,
    }
    return lum, rgb_lin, filt_lin, meta_extra


def rasterize_pdf(
    pdf_path: Path,
    target_res: int = 128,
    invert: bool = False,
    black_thresh: float = 0.08,
    mirror_for_front_view: bool = True,
):
    """Fallback rasterizer for plain non-librocade TikZ PDFs."""
    if target_res <= 0:
        target_res = 128
    doc = fitz.open(str(pdf_path))
    page = doc[0]
    rect = page.rect
    scale = (target_res * 4) / max(rect.width, rect.height)
    pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), colorspace=fitz.csRGB, alpha=False)
    doc.close()

    img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
    arr = np.asarray(img, dtype=np.float64) / 255.0
    side = max(arr.shape[0], arr.shape[1])
    bg = np.median(np.vstack([arr[0], arr[-1], arr[:, 0], arr[:, -1]]), axis=0)
    bg_luma = float(0.2126 * bg[0] + 0.7152 * bg[1] + 0.0722 * bg[2])
    if bg_luma > 0.20 and not invert:
        print(f"   [CHECK WARNING] PDF border luminance is {bg_luma:.2f} (not dark). Pass --invert or use ground=black.")

    canvas = np.broadcast_to(bg, (side, side, 3)).copy()
    y0, x0 = (side - arr.shape[0]) // 2, (side - arr.shape[1]) // 2
    canvas[y0:y0 + arr.shape[0], x0:x0 + arr.shape[1]] = arr

    rgb_small = np.asarray(
        Image.fromarray((canvas * 255).astype(np.uint8)).resize((target_res, target_res), Image.Resampling.BOX),
        dtype=np.float64,
    ) / 255.0
    rgb_srgb = np.flipud(rgb_small)
    if invert:
        rgb_srgb = 1.0 - rgb_srgb
    rgb_lin = srgb_to_linear(rgb_srgb)

    lum = np.max(rgb_lin, axis=2)
    lum = np.where(lum < black_thresh, 0.0, lum)
    filt_lin = np.where(lum[..., None] > 0.0, np.clip(rgb_lin / np.maximum(lum[..., None], 1e-6), 0.0, 1.0), 0.0)
    if np.sum(lum) <= 1e-12:
        raise ValueError("Rendered PDF is completely dark. Try passing --invert.")

    if mirror_for_front_view:
        lum = lum[:, ::-1].copy()
        rgb_lin = rgb_lin[:, ::-1, :].copy()
        filt_lin = filt_lin[:, ::-1, :].copy()

    return lum, rgb_lin, filt_lin, {
        "source_mode": "pdf_raster",
        "target_res": target_res,
        "mirrored_for_front_view": mirror_for_front_view,
        "active_coverage_pct": round(float(np.mean(lum > 0) * 100.0), 2),
    }


def export_otm_colormask_exact(
    sol: dict,
    filt_lin: np.ndarray,
    outer_dia_mm: float,
    out_png: Path,
    res: int = 512,
    tint_strength: float = 1.0,
):
    """
    Generate the entrance-plane OTM color filter PNG aligned directly to the exact
    generalized Laguerre diagram of the solved refractor!
    Uses passive linear filter transmittance (filt_lin = rgb_lin / lum) converted to sRGB
    so dark threads retain their authentic deep color without mint-green boosting.
    """
    mm_axis = ((np.arange(res) + 0.5) / res - 0.5) * outer_dia_mm
    Ym, Xm = np.meshgrid(mm_axis, mm_axis, indexing="ij")
    L0, dx, dy, dz = precompute_source_rays(Xm, Ym, sol["source_mm"], sol["ior"])

    # Compute exact Laguerre cell assignment at every pixel of the color mask
    r_ap = 0.5 * sol["clear_ap_mm"]
    # Seed from solver grid by nearest neighbor, then exact JFA/flood!
    x0_g = sol["x0"][0]
    g_step = float(x0_g[1] - x0_g[0])
    g_min = float(x0_g[0])
    ng = sol["assign"].shape[0]
    ci = np.clip(np.round((Xm - g_min) / g_step).astype(np.int32), 0, ng - 1)
    ri = np.clip(np.round((Ym - g_min) / g_step).astype(np.int32), 0, ng - 1)
    init_a = sol["assign"][ri, ci]

    assign_m, _ = compute_laguerre_grid(
        Xm, Ym, L0, dx, dy, dz,
        sol["u_sites"], sol["v_sites"], sol["screen_mm"], sol["psi"], sol["ior"],
        init_assign=init_a, full_jfa=False,
    )

    iy_act, ix_act = sol["iy_act"], sol["ix_act"]
    site_filt_lin = filt_lin[iy_act, ix_act]  # (M, 3) linear transmittance
    raw_lin = site_filt_lin[assign_m]

    s = float(np.clip(tint_strength, 0.0, 1.0))
    mask_lin = (1.0 - s) * 1.0 + s * raw_lin
    mask_lin[np.hypot(Xm, Ym) > r_ap] = 0.0
    mask_srgb = linear_to_srgb(mask_lin)
    Image.fromarray((np.clip(np.flipud(mask_srgb), 0.0, 1.0) * 255.0).astype(np.uint8)).save(out_png)


def forge_single_lens(
    stem: str,
    lum: np.ndarray,
    rgb_lin: np.ndarray,
    filt_lin: np.ndarray | None,
    source_meta: dict,
    out_dir: Path,
    args,
    ior_val: float,
    wavelength_nm: float = 532.0,
    write_colormask: bool = True,
) -> tuple[Path, dict]:
    """Solve, export (OBJ, STL, NPZ, colormask, manifest), analyze STS manufacturability, and verify."""
    print(f"\n--- Solving exact Cartesian-oval refractor: {stem} (IOR={ior_val:.5f}, lambda={wavelength_nm:.0f} nm) ---")
    sol = solve_exact_refractor(
        lum,
        clear_ap_mm=args.clear_ap_mm,
        proj_mm=args.proj_mm,
        screen_mm=args.screen_mm,
        source_mm=args.source_mm,
        ior=ior_val,
        min_thick_mm=args.min_thick_mm,
        grid_res=args.mesh_res,
        beam_waist_mm=args.beam_waist_mm,
        max_iters=args.newton_iters,
        tol_max_rel=0.025,
        verbose=True,
    )

    print("  Analyzing STS ultra-precision diamond-turning manufacturability & dynamics...")
    mfg, _ = analyze_manufacturability(
        sol,
        tool_radius_mm=args.tool_radius_mm,
        max_slope_limit_deg=args.max_slope_deg,
        wavelength_nm=wavelength_nm,
        outer_dia_mm=args.outer_dia_mm,
    )
    dyn = mfg.get("sts_dynamics", {})
    print(
        f"  [STS Mfg] sag={mfg['sag_mm']:.3f} mm | max_slope={mfg['max_slope_deg']:.2f} deg "
        f"(margin +{mfg['slope_margin_deg']:.1f} deg) | 1mm fine-relief={mfg['fine_relief_1mm_pv_um']:.0f} um"
    )
    print(
        f"  [STS Tool R={mfg['tool_radius_mm']:.2f}mm] Direct PMMA max_dev={mfg['tool_max_deviation_um']:.2f} um "
        f"({mfg['tool_area_affected_pct']:.2f}% area) | Negative NiP Mold max_dev={mfg.get('mold_tool_max_deviation_um', 0.0):.2f} um "
        f"({mfg.get('mold_tool_area_affected_pct', 0.0):.2f}% area)"
    )
    if dyn:
        print(
            f"  [STS Cycle @{dyn['max_accel_limit_g']:.0f}g, {dyn['finish_feed_um_rev']:.0f}um/rev] "
            f"safe RPM={dyn['rpm_const_safe']:.1f} (const) / {dyn['rpm_median_safe']:.1f} (med var) | "
            f"total={dyn['total_cycle_const_min']:.0f} min (const) -> {dyn['total_cycle_var_min']:.0f} min (var RPM, {dyn['var_rpm_speedup']:.1f}x faster)"
        )
    print(
        f"  [Optical Tol] IOR±0.006 shift={mfg['ior_shift_median_mm']:.3f} mm (p95 {mfg['ior_shift_p95_mm']:.3f} mm)"
    )
    for w_msg in mfg["warnings"]:
        print(f"  [MFG WARNING] {w_msg}")

    obj_path = out_dir / f"{stem}_lens.obj"
    stl_path = out_dir / f"{stem}_lens.stl"
    npz_path = out_dir / f"{stem}_surface.npz"
    mask_path = out_dir / f"{stem}_colormask.png"
    meta_path = out_dir / f"{stem}_scene.json"

    print("  Exporting watertight crease-split OBJ (exact split normals), STL, and surface NPZ...")
    tri_v, tri_n, rim_z, exit_clear_ap_mm = build_exact_crease_split_mesh(
        sol, outer_dia_mm=args.outer_dia_mm
    )
    n_tris, n_verts, n_norms = export_exact_obj(
        tri_v, tri_n, obj_path,
        comment=f"librocade MMT exact refractor D{args.outer_dia_mm:.0f}mm CA{args.clear_ap_mm:.0f}mm IOR={ior_val:.5f}",
    )
    export_stl_from_tris(tri_v, stl_path, header=f"caustic_forge MMT D{args.outer_dia_mm:.0f}mm IOR={ior_val:.4f}")

    np.savez_compressed(
        npz_path,
        x0=sol["x0"],
        y0=sol["y0"],
        xe=sol["xe"],
        ye=sol["ye"],
        ze=sol["ze"],
        nx=sol["nx"],
        ny=sol["ny"],
        nz=sol["nz"],
        in_ap=sol["in_ap"],
        assign=sol["assign"],
        u_sites=sol["u_sites"],
        v_sites=sol["v_sites"],
        psi=sol["psi"],
        target_lum=lum,
        target_rgb_lin=rgb_lin,
    )

    if write_colormask and filt_lin is not None:
        export_otm_colormask_exact(
            sol, filt_lin, args.outer_dia_mm, mask_path, tint_strength=args.tint_strength
        )

    spot_cone_deg = (
        2.0 * math.degrees(math.atan((0.5 * args.clear_ap_mm) / args.source_mm))
        if (args.source_mm > 0 and math.isfinite(args.source_mm))
        else 0.0
    )

    manifest = {
        "stem": stem,
        "solver": "meyron_merigot_thibert_exact_cartesian_oval",
        "obj_path": str(obj_path),
        "stl_path": str(stl_path),
        "surface_npz": str(npz_path),
        "colormask_path": str(mask_path) if (write_colormask and filt_lin is not None) else "",
        "outer_dia_mm": args.outer_dia_mm,
        "clear_ap_mm": args.clear_ap_mm,
        "exit_clear_ap_mm": round(exit_clear_ap_mm, 4),
        "proj_mm": args.proj_mm,
        "screen_mm": args.screen_mm,
        "source_mm": args.source_mm,
        "beam_waist_mm": args.beam_waist_mm,
        "wavelength_nm": wavelength_nm,
        "ior": round(ior_val, 6),
        "sag_mm": mfg["sag_mm"],
        "max_slope_deg": mfg["max_slope_deg"],
        "spot_cone_deg": round(spot_cone_deg, 2),
        "rim_z_mm": round(rim_z, 4),
        "triangles": n_tris,
        "obj_vertices": n_verts,
        "obj_normals": n_norms,
        "solver_metrics": {
            "solve_time_s": sol["solve_time_s"],
            "l1_flux_error": round(sol["solver_l1_err"], 6),
            "max_rel_err_pct": round(sol["solver_max_rel_err_pct"], 2),
            "p95_rel_err_pct": round(sol["solver_p95_rel_err_pct"], 2),
            "within_10pct": round(sol["solver_within_10pct"], 2),
            "laguerre_exactness_mismatches": sol["laguerre_exactness_mismatches"],
        },
        "manufacturability": mfg,
        **source_meta,
    }

    # Automatic pass/fail ray-trace verification directly on the exported OBJ mesh!
    if not args.no_verify:
        from trace_check import print_scorecard, rasterize_trace_image, save_linear_png, trace_mesh_exact, evaluate_optical_gates

        tr = trace_mesh_exact(tri_v, tri_n, manifest, n_rays=args.verify_rays, pinhole_mm=0.0, stratified=True, seed=1)
        surf_dict = {
            "x0": sol["x0"],
            "y0": sol["y0"],
            "assign": sol["assign"],
            "u_sites": sol["u_sites"],
            "v_sites": sol["v_sites"],
            "target_lum": lum,
        }
        v_metrics = evaluate_optical_gates(tr, manifest, surf=surf_dict)
        manifest["verification"] = v_metrics
        print_scorecard(f"{stem} (OBJ {n_tris:,} tris)", v_metrics)

        trace_png = out_dir / f"{stem}_verify_trace.png"
        mask_arr = None
        if write_colormask and filt_lin is not None and mask_path.is_file():
            mask_arr = np.asarray(Image.open(mask_path).convert("RGB"), dtype=np.float64) / 255.0
        img_lin = rasterize_trace_image(
            tr, manifest, img_res=512, mask=mask_arr, view="front" if not args.rear_projection else "rear"
        )
        save_linear_png(img_lin, trace_png)

    meta_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    print(f"  Written: {obj_path.name} ({n_tris:,} tris, {n_norms:,} exact normals), {stl_path.name}, {meta_path.name}")
    return meta_path, manifest


def main():
    ap = argparse.ArgumentParser(
        description="Compile librocade (.tex/.json) or .pdf into an exact Meyron-Merigot-Thibert caustic lens."
    )
    ap.add_argument("input", help="Path to librocade .tex, librocade .json export, or .pdf file")
    ap.add_argument("--outdir", default="build", help="Output folder")
    ap.add_argument("--librocade-dir", default=None, help="Directory containing librocade.sty & librocade.lua")
    ap.add_argument(
        "--lattice",
        choices=["auto", "pinzi", "square", "tianzi"],
        default="auto",
        help="Pinzi/square lattice override (auto = respect .tex / JSON configuration)",
    )
    ap.add_argument(
        "--brick-aspect",
        type=float,
        default=0.0,
        help="Pinzi brick width:height aspect override (0 = respect .tex / JSON; librocade v3.4 pinzi default is 2.0)",
    )
    ap.add_argument("--trim", action="store_true", help="Crop empty ground margins on sparse single figures")
    ap.add_argument("--strict", action="store_true", help="Abort on optical compliance, STS mfg, or ray-trace gate failures")
    ap.add_argument("--target-res", type=int, default=0, help="Target OT grid resolution (0 = auto pinzi-resolving; up to 370 for 4 px/stitch)")
    ap.add_argument("--mesh-res", type=int, default=640, help="Solver/OBJ grid resolution (640 default)")
    ap.add_argument("--newton-iters", type=int, default=12, help="Max outer non-paraxial defect-correction iterations (default 12)")
    ap.add_argument("--tint-strength", type=float, default=1.0, help="OTM colour mask strength (0.0-1.0)")
    ap.add_argument("--min-thread-luma", type=float, default=0.25, help="Minimum linear flux floor for dark threads (preserves dark green tones)")
    ap.add_argument("--stitch-relief", type=float, default=0.0, help="Optional woven-stitch edge shading (0.0=flat stitch, 0.15-0.25=woven relief)")
    ap.add_argument("--rear-projection", action="store_true", help="Design for rear-projection viewing instead of default front-view (lens side)")
    ap.add_argument("--outer-dia-mm", type=float, default=70.0, help="Outer PMMA disc diameter (mm)")
    ap.add_argument("--clear-ap-mm", type=float, default=64.0, help="Active optical aperture (mm)")
    ap.add_argument("--proj-mm", type=float, default=100.0, help="Projected square width on screen (mm)")
    ap.add_argument("--screen-mm", type=float, default=350.0, help="Lens-to-screen throw distance (mm)")
    ap.add_argument("--source-mm", type=float, default=700.0, help="Light-source-to-lens distance in mm (0 = collimated)")
    ap.add_argument("--beam-waist-mm", type=float, default=0.0, help="Gaussian laser beam waist w0 in mm (0 = uniform/LED point source)")
    ap.add_argument("--ior", type=float, default=1.491, help="Cast PMMA refractive index (measure actual sheet; default 1.491)")
    ap.add_argument("--min-thick-mm", type=float, default=8.0, help="Minimum structural thickness (mm)")
    ap.add_argument("--tool-radius-mm", type=float, default=0.5, help="Diamond tool nose radius for STS verification (mm)")
    ap.add_argument("--max-slope-deg", type=float, default=15.0, help="STS diamond tool relief-angle slope budget (deg)")
    ap.add_argument("--rgb-lasers", action="store_true", help="Design 3 independent wavelength-matched lenses for R(638nm), G(520nm), B(450nm) lasers")
    ap.add_argument("--rgb-sectors", action="store_true", help="Design ONE unified single PMMA disk partitioned into three baffled 120-deg RGB sectors (638/520/450nm)")
    ap.add_argument("--spoke-margin-mm", type=float, default=0.5, help="Half-width of each radial opaque baffle spoke in --rgb-sectors mode (mm, default 0.5 -> 1.0mm divider)")
    ap.add_argument("--rgb-channel-thresh", type=float, default=0.06, help="Relative per-channel floor in --rgb-lasers / --rgb-sectors mode (default 0.06)")
    ap.add_argument("--verify-rays", type=int, default=3_000_000, help="Number of rays for automated pass/fail verification")
    ap.add_argument("--no-verify", action="store_true", help="Skip automated ray-trace pass/fail verification")
    ap.add_argument("--invert", action="store_true", help="Invert dark-on-white plain PDFs")
    # Backward-compatible ignored flags so old Makefile invocations keep working cleanly
    ap.add_argument("--ot-iters", type=int, default=180, help=argparse.SUPPRESS)
    ap.add_argument("--polar-r", type=int, default=220, help=argparse.SUPPRESS)
    ap.add_argument("--polar-th", type=int, default=540, help=argparse.SUPPRESS)
    args = ap.parse_args()

    in_path = Path(args.input).resolve()
    out_dir = Path(args.outdir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = in_path.stem
    ext = in_path.suffix.lower()
    mirror_front = not args.rear_projection

    print(f"1) Loading pattern source: {in_path.name}")
    if ext == ".json":
        lum, rgb_lin, filt_lin, source_meta = load_librocade_json(
            in_path,
            target_res=args.target_res,
            proj_mm=args.proj_mm,
            trim_margins=args.trim,
            strict=args.strict,
            mirror_for_front_view=mirror_front,
            min_thread_luma=args.min_thread_luma,
            stitch_relief=args.stitch_relief,
            lattice_override=args.lattice,
            brick_aspect_override=args.brick_aspect,
        )
    elif ext == ".tex":
        lrc_dir = find_librocade_dir(in_path, args.librocade_dir)
        if lrc_dir:
            print(f"   Found librocade package at: {lrc_dir}")
        pdf_path, json_path = compile_tex(
            in_path,
            out_dir,
            lrc_dir,
            lattice=args.lattice,
            brick_aspect=args.brick_aspect,
        )
        if json_path is not None:
            print(f"2) Decoding native librocade stitch grid: {json_path.name}")
            lum, rgb_lin, filt_lin, source_meta = load_librocade_json(
                json_path,
                target_res=args.target_res,
                proj_mm=args.proj_mm,
                trim_margins=args.trim,
                strict=args.strict,
                mirror_for_front_view=mirror_front,
                min_thread_luma=args.min_thread_luma,
                stitch_relief=args.stitch_relief,
            )
        else:
            print(f"2) Rasterizing non-librocade PDF: {pdf_path.name}")
            lum, rgb_lin, filt_lin, source_meta = rasterize_pdf(
                pdf_path, target_res=args.target_res, invert=args.invert, mirror_for_front_view=mirror_front
            )
    else:
        print(f"2) Rasterizing PDF: {in_path.name}")
        lum, rgb_lin, filt_lin, source_meta = rasterize_pdf(
            in_path, target_res=args.target_res, invert=args.invert, mirror_for_front_view=mirror_front
        )

    print(f"   Active bright coverage: {source_meta['active_coverage_pct']:.1f}%")

    if args.rgb_lasers:
        print("\n=== 3-LENS CHROMATIC-FREE RGB LASER MODE (638 nm / 520 nm / 450 nm) ===")
        ch_totals = {ch: float(np.sum(rgb_lin[..., c])) for c, ch in enumerate(["R", "G", "B"])}
        max_tot = max(ch_totals.values(), default=1.0)
        channels_meta = {}
        all_passed = True

        for c_idx, ch in enumerate(["R", "G", "B"]):
            ch_lum = rgb_lin[..., c_idx].copy()
            # Keep clean active pixels where channel contributes >= 1% of peak
            ch_peak = float(np.max(ch_lum))
            if ch_peak <= 1e-6:
                print(f"   [RGB] Skipping empty {ch} channel.")
                continue
            ch_lum = np.where(ch_lum >= args.rgb_channel_thresh * ch_peak, ch_lum, 0.0)
            wl = RGB_LASER_WAVELENGTHS_NM[ch]
            n_wl = pmma_ior(wl)
            rel_pwr = ch_totals[ch] / max(max_tot, 1e-12)
            ch_stem = f"{stem}_{ch}"
            ch_meta_path, ch_manifest = forge_single_lens(
                ch_stem,
                ch_lum,
                rgb_lin,
                filt_lin=None,
                source_meta=source_meta,
                out_dir=out_dir,
                args=args,
                ior_val=n_wl,
                wavelength_nm=wl,
                write_colormask=False,
            )
            if not ch_manifest.get("verification", {}).get("all_pass", True):
                all_passed = False
            channels_meta[ch] = {
                "wavelength_nm": wl,
                "ior": round(n_wl, 6),
                "relative_power": round(rel_pwr, 5),
                "scene_json": str(ch_meta_path),
                "obj_path": ch_manifest["obj_path"],
                "stl_path": ch_manifest["stl_path"],
                "verification_pass": ch_manifest.get("verification", {}).get("all_pass", None),
            }

        rgb_manifest = {
            "mode": "rgb_lasers",
            "stem": stem,
            "architecture": "three_wavelength_matched_lenses_dichroic_combined",
            "beam_waist_mm": args.beam_waist_mm,
            "recommended_diffuser_mm": 0.5,
            "laser_safety_note": (
                "RGB laser projection requires an interlocked beam enclosure and formal laser risk "
                "assessment (IEC 60825-1). Use a rotating diffuser (~0.5 mm effective source) to remove speckle."
            ),
            "outer_dia_mm": args.outer_dia_mm,
            "clear_ap_mm": args.clear_ap_mm,
            "proj_mm": args.proj_mm,
            "screen_mm": args.screen_mm,
            "source_mm": args.source_mm,
            "channels": channels_meta,
            **source_meta,
        }
        rgb_meta_path = out_dir / f"{stem}_rgb_scene.json"
        rgb_meta_path.write_text(json.dumps(rgb_manifest, indent=2), encoding="utf-8")
        print(f"\nDone! Written 3-lens RGB laser manifest: {rgb_meta_path.name}")
        if args.strict and not all_passed:
            sys.exit(1)
        return

    if args.rgb_sectors:
        print("\n=== UNIFIED SINGLE-DISK 3-SECTOR PARTITIONED RGB MODE (R:0-120 / G:120-240 / B:240-360 deg) ===")
        sector_defs = [
            ("R", 0, (0.0, 120.0), RGB_LASER_WAVELENGTHS_NM["R"]),
            ("G", 1, (120.0, 240.0), RGB_LASER_WAVELENGTHS_NM["G"]),
            ("B", 2, (240.0, 360.0), RGB_LASER_WAVELENGTHS_NM["B"]),
        ]
        spoke_m = max(0.15, float(args.spoke_margin_mm))
        ch_totals = {ch: float(np.sum(rgb_lin[..., c])) for ch, c, _, _ in sector_defs}
        max_tot = max(ch_totals.values(), default=1.0)
        sols_rgb = {}
        ch_lums = {}
        ch_mfgs = {}

        for ch, c_idx, sec_ang, wl in sector_defs:
            ch_lum = rgb_lin[..., c_idx].copy()
            ch_peak = float(np.max(ch_lum))
            if ch_peak <= 1e-6:
                raise ValueError(
                    f"--rgb-sectors requires non-empty R, G, and B channels ({ch} is empty). "
                    "Use --rgb-lasers for 1- or 2-channel palettes."
                )
            ch_lum = np.where(ch_lum >= args.rgb_channel_thresh * ch_peak, ch_lum, 0.0)
            n_wl = pmma_ior(wl)
            print(
                f"\n--- Solving 120-deg sector {ch} [{sec_ang[0]:.0f}..{sec_ang[1]:.0f} deg]: "
                f"{stem}_sec_{ch} (IOR={n_wl:.5f}, lambda={wl:.0f} nm, spoke_margin={spoke_m:.2f} mm) ---"
            )
            sol = solve_exact_refractor(
                ch_lum,
                clear_ap_mm=args.clear_ap_mm,
                proj_mm=args.proj_mm,
                screen_mm=args.screen_mm,
                source_mm=args.source_mm,
                ior=n_wl,
                min_thick_mm=args.min_thick_mm,
                grid_res=args.mesh_res,
                beam_waist_mm=args.beam_waist_mm,
                max_iters=args.newton_iters,
                tol_max_rel=0.005,
                verbose=True,
                sector_angles_deg=sec_ang,
                spoke_margin_mm=spoke_m,
            )
            mfg, _ = analyze_manufacturability(
                sol,
                tool_radius_mm=args.tool_radius_mm,
                max_slope_limit_deg=args.max_slope_deg,
                wavelength_nm=wl,
            )
            print(
                f"  [STS Mfg {ch}] sag={mfg['sag_mm']:.3f} mm | max_slope={mfg['max_slope_deg']:.2f} deg "
                f"(margin +{mfg['slope_margin_deg']:.1f} deg) | mean_cell={mfg['mean_cell_dia_mm']:.3f} mm | "
                f"diffraction_blur={mfg['diffraction_blur_mm']:.3f} mm"
            )
            for w_msg in mfg["warnings"]:
                print(f"  [MFG WARNING {ch}] {w_msg}")
            sols_rgb[ch] = sol
            ch_lums[ch] = ch_lum
            ch_mfgs[ch] = mfg

        obj_path = out_dir / f"{stem}_rgb_sectors_lens.obj"
        stl_path = out_dir / f"{stem}_rgb_sectors_lens.stl"
        print("\n  Building ONE unified watertight 3-sector PMMA disk (OBJ + STL)...")
        tri_v, tri_n, rim_z, exit_clear_ap_mm = build_unified_3sector_mesh(
            sols_rgb, outer_dia_mm=args.outer_dia_mm
        )
        n_tris, n_verts, n_norms = export_exact_obj(
            tri_v, tri_n, obj_path,
            comment=f"librocade unified 3-sector RGB PMMA disk D{args.outer_dia_mm:.0f}mm CA{args.clear_ap_mm:.0f}mm",
        )
        export_stl_from_tris(
            tri_v, stl_path,
            header=f"caustic_forge 3-sector RGB D{args.outer_dia_mm:.0f}mm",
        )
        print(f"  Written unified disk: {obj_path.name} ({n_tris:,} tris, {n_verts:,} verts, {n_norms:,} exact normals), {stl_path.name}")

        channels_meta = {}
        all_passed = True
        all_machinable = True
        img_rgb_verify = np.zeros((512, 512, 3), dtype=np.float64)

        for ch, c_idx, sec_ang, wl in sector_defs:
            sol = sols_rgb[ch]
            mfg = ch_mfgs[ch]
            if not mfg.get("sts_machinable", True):
                all_machinable = False
            n_wl = pmma_ior(wl)
            rel_pwr = ch_totals[ch] / max(max_tot, 1e-12)
            npz_path = out_dir / f"{stem}_sec_{ch}_surface.npz"
            np.savez_compressed(
                npz_path,
                x0=sol["x0"],
                y0=sol["y0"],
                xe=sol["xe"],
                ye=sol["ye"],
                ze=sol["ze"],
                nx=sol["nx"],
                ny=sol["ny"],
                nz=sol["nz"],
                in_ap=sol["in_ap"],
                assign=sol["assign"],
                u_sites=sol["u_sites"],
                v_sites=sol["v_sites"],
                psi=sol["psi"],
                target_lum=ch_lums[ch],
                target_rgb_lin=rgb_lin,
            )

            v_metrics = {}
            if not args.no_verify:
                from trace_check import (
                    evaluate_optical_gates,
                    print_scorecard,
                    rasterize_trace_image,
                    save_linear_png,
                    trace_mesh_exact,
                )
                ch_meta_v = {
                    "clear_ap_mm": args.clear_ap_mm,
                    "outer_dia_mm": args.outer_dia_mm,
                    "proj_mm": args.proj_mm,
                    "screen_mm": args.screen_mm,
                    "source_mm": args.source_mm,
                    "beam_waist_mm": args.beam_waist_mm,
                    "ior": n_wl,
                }
                tr = trace_mesh_exact(
                    tri_v, tri_n, ch_meta_v,
                    n_rays=max(args.verify_rays, 6_000_000), pinhole_mm=0.0, ior_override=n_wl,
                    stratified=True, seed=30 + c_idx,
                    sector_angles_deg=sec_ang, spoke_margin_mm=spoke_m,
                )
                surf_dict = {
                    "x0": sol["x0"],
                    "y0": sol["y0"],
                    "assign": sol["assign"],
                    "u_sites": sol["u_sites"],
                    "v_sites": sol["v_sites"],
                    "target_lum": ch_lums[ch],
                }
                v_metrics = evaluate_optical_gates(tr, ch_meta_v, surf=surf_dict)
                print_scorecard(f"{stem} sector {ch} [{sec_ang[0]:.0f}..{sec_ang[1]:.0f} deg, {wl:.0f} nm]", v_metrics)
                if not v_metrics.get("all_pass", False):
                    all_passed = False
                ch_img = rasterize_trace_image(
                    tr, ch_meta_v, img_res=512, mask=None,
                    view="front" if not args.rear_projection else "rear",
                )
                img_rgb_verify[..., c_idx] = ch_img[..., 0] * rel_pwr

            channels_meta[ch] = {
                "sector_angles_deg": [sec_ang[0], sec_ang[1]],
                "wavelength_nm": wl,
                "ior": round(n_wl, 6),
                "relative_power": round(rel_pwr, 5),
                "surface_npz": str(npz_path),
                "manufacturability": mfg,
                "verification": v_metrics,
                "verification_pass": v_metrics.get("all_pass", None),
            }

        if not args.no_verify:
            from trace_check import save_linear_png
            save_linear_png(img_rgb_verify, out_dir / f"{stem}_rgb_sectors_verify_trace.png")

        sec_manifest = {
            "mode": "rgb_sectors",
            "stem": stem,
            "architecture": "single_disk_three_baffled_120deg_sectors",
            "obj_path": str(obj_path),
            "stl_path": str(stl_path),
            "spoke_margin_mm": spoke_m,
            "beam_waist_mm": args.beam_waist_mm,
            "recommended_diffuser_mm": 0.5,
            "outer_dia_mm": args.outer_dia_mm,
            "clear_ap_mm": args.clear_ap_mm,
            "exit_clear_ap_mm": round(exit_clear_ap_mm, 4),
            "proj_mm": args.proj_mm,
            "screen_mm": args.screen_mm,
            "source_mm": args.source_mm,
            "rim_z_mm": round(rim_z, 4),
            "triangles": n_tris,
            "obj_vertices": n_verts,
            "obj_normals": n_norms,
            "channels": channels_meta,
            **source_meta,
        }
        sec_meta_path = out_dir / f"{stem}_rgb_sectors_scene.json"
        sec_meta_path.write_text(json.dumps(sec_manifest, indent=2), encoding="utf-8")
        print(f"\nDone! Written unified single-disk 3-sector RGB manifest: {sec_meta_path.name}")
        if args.strict:
            if not all_machinable:
                raise RuntimeError("Aborted due to --strict STS manufacturability warning in 3-sector disk.")
            if not args.no_verify and not all_passed:
                raise RuntimeError("Aborted due to --strict ray-trace pass/fail verification failure in 3-sector disk.")
        return

    meta_path, manifest = forge_single_lens(
        stem, lum, rgb_lin, filt_lin, source_meta, out_dir, args, ior_val=args.ior, wavelength_nm=532.0
    )
    if args.strict:
        if not manifest.get("manufacturability", {}).get("sts_machinable", True):
            raise RuntimeError("Aborted due to --strict STS manufacturability warning.")
        if not args.no_verify and not manifest.get("verification", {}).get("all_pass", False):
            raise RuntimeError("Aborted due to --strict ray-trace pass/fail verification failure.")


if __name__ == "__main__":
    main()
