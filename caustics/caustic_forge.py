#!/usr/bin/env python3
"""
caustic_forge.py: librocade (.tex / .json) or vector .pdf -> Watertight Caustic STL + OTM Color Mask + Blender Manifest
"""

import argparse
import json
import math
import os
import re
import shutil
import struct
import subprocess
from pathlib import Path

import numpy as np
import pymupdf as fitz
from PIL import Image
from scipy.fft import dctn, idctn
from scipy.ndimage import map_coordinates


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
    If the file uses librocade, automatically ensures a structured .json stitch grid is exported
    even if the source .tex did not call \\lijson / \\liexportall / \\licausticexport, and
    optionally configures default lattice / brick-aspect via \\lisetup when overridden.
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

    # If it is a librocade file without an explicit JSON export (or with CLI overrides), wrap cleanly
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
    # Run inside build_dir so relative \lijson{name} writes cleanly into build_dir
    res = subprocess.run(cmd, cwd=str(build_dir), env=env, capture_output=True, text=True)
    if res.returncode != 0:
        print(res.stdout[-2000:])
        raise RuntimeError(f"LuaLaTeX compilation failed for {tex_path}")

    pdf_path = build_dir / f"{tex_path.stem}.pdf"

    # Locate the freshly written librocade JSON (either auto-injected or user-named via \lijson)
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


def hex_to_rgb(hx: str) -> np.ndarray:
    hx = hx.strip().lstrip("#")
    if len(hx) != 6:
        return np.array([1.0, 1.0, 1.0], dtype=np.float64)
    return np.array([int(hx[i:i + 2], 16) / 255.0 for i in (0, 2, 4)], dtype=np.float64)


def load_librocade_json(
    json_path: Path,
    target_res: int = 0,
    proj_mm: float = 100.0,
    trim_margins: bool = False,
    strict: bool = False,
    lattice_override: str = "auto",
    brick_aspect_override: float = 0.0,
):
    """
    Decode a native librocade v3.x JSON stitch grid into optical luminance (0 = dark ground)
    and RGB maps, preserving 品字格 (pinzi) odd-row stagger, brick_aspect (v3.4+), and
    warp_aspect, and running optical compliance checks.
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

    ground_rgb = hex_to_rgb(ground_hex)
    thread_rgbs = [hex_to_rgb(c) for c in threads_hex]
    ground_luma = float(0.2126 * ground_rgb[0] + 0.7152 * ground_rgb[1] + 0.0722 * ground_rgb[2])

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

    # Optional bounding-box trim for sparse single figures (keeps 2-stitch breathing border)
    r_offset = 0
    if trim_margins and np.any(grid > 0):
        ys, xs = np.where(grid > 0)
        pad_x = 2
        pad_y = max(2, int(round(2 * brick_aspect)))
        r0, r1 = max(0, int(ys.min()) - pad_y), min(h, int(ys.max()) + pad_y + 1)
        c0, c1 = max(0, int(xs.min()) - pad_x), min(w, int(xs.max()) + pad_x + 1)
        grid = grid[r0:r1, c0:c1]
        r_offset = r0  # Preserve pinzi row parity
        h, w = grid.shape

    # Exact v3.4+ brick geometry in stitch-size units (matching librocade.lua M.finish/M.svg/M.png)
    cell_w = warp_aspect
    cell_h = 1.0 / brick_aspect
    phys_w = (w + (0.5 if is_pinzi else 0.0)) * cell_w
    phys_h = h * cell_h
    side = max(phys_w, phys_h)

    if is_pinzi:
        min_res_x = int(math.ceil(1.5 * side / cell_w))
        min_res_y = int(math.ceil(side / cell_h))
        min_pinzi_res = max(min_res_x, min_res_y)
    else:
        min_pinzi_res = int(math.ceil(max(side / cell_w, side / cell_h)))
    if target_res <= 0:
        target_res = max(min_pinzi_res, 96)

    # Supersample 4x on exact physical-aspect square canvas, then box-average to target_res
    ss = 4
    S = target_res * ss
    y_phys = (np.arange(S) + 0.5) / S * side - 0.5 * (side - phys_h)
    x_phys = (np.arange(S) + 0.5) / S * side - 0.5 * (side - phys_w)

    r_idx = np.floor(y_phys / cell_h).astype(np.int32)
    valid_r = (r_idx >= 0) & (r_idx < h)
    r_safe = np.clip(r_idx, 0, h - 1)

    row_shift = np.where(((r_safe + r_offset) % 2 == 1) & is_pinzi, 0.5 * cell_w, 0.0)
    c_idx = np.floor((x_phys[None, :] - row_shift[:, None]) / cell_w).astype(np.int32)
    valid = valid_r[:, None] & (c_idx >= 0) & (c_idx < w)
    c_safe = np.clip(c_idx, 0, w - 1)

    st = np.where(valid, grid[r_safe[:, None], c_safe], 0)

    # Map stitch index -> RGB (0 = true black optical void, 1..K = normalized vivid thread hue)
    lut = np.zeros((len(thread_rgbs) + 1, 3), dtype=np.float64)
    for k, rgb_k in enumerate(thread_rgbs, start=1):
        # Boost dark dye threads to full transmittance luminance while keeping exact hue
        mx = float(np.max(rgb_k))
        lut[k] = rgb_k / mx if mx > 1e-4 else np.array([1.0, 1.0, 1.0])

    rgb_hi = lut[np.clip(st, 0, len(thread_rgbs))]
    lum_hi = (st > 0).astype(np.float64)

    rgb = rgb_hi.reshape(target_res, ss, target_res, ss, 3).mean(axis=(1, 3))
    lum = lum_hi.reshape(target_res, ss, target_res, ss).mean(axis=(1, 3))

    # Normalize per-pixel RGB by active coverage so partial-edge cells keep pure hue
    cov = np.maximum(lum[..., None], 1e-6)
    rgb = np.where(lum[..., None] > 0.05, np.clip(rgb / cov, 0.0, 1.0), 0.0)
    lum = np.where(lum < 0.04, 0.0, lum)
    if np.sum(lum) <= 1e-12:
        raise ValueError("librocade cloth has zero pattern stitches (all ground).")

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
        f"target_res={target_res} px | ground={ground_hex} (Y={ground_luma:.2f})"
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
        "librocade_screening": doc.get("screening", {}),
        "target_res": target_res,
        "active_coverage_pct": round(active_pct, 2),
        "projected_stitch_mm": round(stitch_mm, 3),
        "projected_brick_w_mm": round(brick_w_mm, 3),
        "projected_brick_h_mm": round(brick_h_mm, 3),
        "compliance_warnings": warnings,
    }
    return lum, rgb, meta_extra


def rasterize_pdf(pdf_path: Path, target_res: int = 96, invert: bool = False, black_thresh: float = 0.04):
    """Fallback rasterizer for plain non-librocade TikZ PDFs."""
    if target_res <= 0:
        target_res = 96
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
    rgb = np.flipud(rgb_small)

    lum = np.max(rgb, axis=2)
    if invert:
        lum = 1.0 - lum
        rgb = 1.0 - rgb
    lum = np.where(lum < black_thresh, 0.0, lum)
    if np.sum(lum) <= 1e-12:
        raise ValueError("Rendered PDF is completely dark. Try passing --invert.")
    return lum, rgb, {"source_mode": "pdf_raster", "active_coverage_pct": round(float(np.mean(lum > 0) * 100.0), 2)}


def power_diagram_2d(weights: np.ndarray, active_mask: np.ndarray, y_axis: np.ndarray, x_axis: np.ndarray):
    """Exact separable 2D Power diagram via L3-chunked Legendre transform."""
    ny, ms = weights.shape[0], len(x_axis)
    f = np.where(active_mask, -weights, 1e30)
    half_y2 = 0.5 * (y_axis * y_axis)
    half_x2 = 0.5 * (x_axis * x_axis)
    neg_xy = -np.outer(x_axis, y_axis)  # (ms, ny)

    row_vals = np.empty((ny, ms), dtype=np.float64)
    row_argx = np.empty((ny, ms), dtype=np.int32)
    step_r = max(1, 2_000_000 // max(ms * ny, 1))
    g_x = f + half_y2[None, :]
    for r0 in range(0, ny, step_r):
        r1 = min(ny, r0 + step_r)
        cand = neg_xy[None, :, :] + g_x[r0:r1, None, :]
        idx = np.argmin(cand, axis=2)
        row_argx[r0:r1] = idx
        row_vals[r0:r1] = np.take_along_axis(cand, idx[..., None], axis=2)[..., 0] + half_x2[None, :]

    assign_iy = np.empty((ms, ms), dtype=np.int32)
    step_c = max(1, 2_000_000 // max(ms * ny, 1))
    g_y = row_vals + half_y2[:, None]
    for c0 in range(0, ms, step_c):
        c1 = min(ms, c0 + step_c)
        cand = neg_xy[:, :, None] + g_y[None, :, c0:c1]
        assign_iy[:, c0:c1] = np.argmin(cand, axis=1)
    assign_ix = row_argx[assign_iy, np.arange(ms)[None, :]]
    return assign_iy, assign_ix


def regularize_transport_within_strokes(u_map: np.ndarray, v_map: np.ndarray, n_target: int, passes: int = 6):
    """
    Suppress discrete Power-cell quantization ripples inside contiguous bright strokes
    while strictly preserving sharp C0 transport jumps across dark ground voids.
    """
    thresh = 1.65 / max(n_target, 1)
    thresh2 = thresh * thresh
    sigma2 = (0.8 * thresh) ** 2
    u_s, v_s = u_map.copy(), v_map.copy()
    for _ in range(passes):
        u_acc = 2.0 * u_s
        v_acc = 2.0 * v_s
        w_acc = np.full_like(u_s, 2.0)
        for dy, dx in [(-1, 0), (1, 0), (0, -1), (0, 1)]:
            un = np.roll(u_s, (dy, dx), axis=(0, 1))
            vn = np.roll(v_s, (dy, dx), axis=(0, 1))
            dist2 = (un - u_s) ** 2 + (vn - v_s) ** 2
            cond = np.where(dist2 <= thresh2, np.exp(-dist2 / sigma2), 0.0)
            if dy == -1:
                cond[-1, :] = 0.0
            elif dy == 1:
                cond[0, :] = 0.0
            if dx == -1:
                cond[:, -1] = 0.0
            elif dx == 1:
                cond[:, 0] = 0.0
            u_acc += cond * un
            v_acc += cond * vn
            w_acc += cond
        u_s = u_acc / w_acc
        v_s = v_acc / w_acc
    return u_s, v_s


def solve_circular_otm(target_lum: np.ndarray, mesh_res: int = 384, ot_iters: int = 180):
    """Multi-scale Power-diagram optimal transport from a circular aperture to a square target."""
    n_t = target_lum.shape[0]
    active = target_lum > 1e-7
    mu_t = np.zeros_like(target_lum)
    mu_t[active] = target_lum[active] / np.sum(target_lum[active])
    y_axis = (np.arange(n_t) + 0.5) / n_t - 0.5

    w = np.zeros((n_t, n_t), dtype=np.float64)
    for lvl, (n_src, iters, lr) in enumerate([(128, 120, 0.45), (mesh_res, ot_iters, 0.25)], start=1):
        x_axis = (np.arange(n_src) + 0.5) / n_src - 0.5
        Ys, Xs = np.meshgrid(x_axis, x_axis, indexing="ij")
        in_circle = (Xs**2 + Ys**2) <= 0.25
        cell_mass = 1.0 / float(np.sum(in_circle))
        w_prev = w.copy()
        step = lr / (np.max(mu_t) + 1e-12) * (1.0 / (n_t * n_t))
        for it in range(iters):
            beta = it / (it + 3.0)
            w_mom = w + beta * (w - w_prev)
            iy, ix = power_diagram_2d(w_mom, active, y_axis, x_axis)
            counts = np.bincount((iy * n_t + ix)[in_circle], minlength=n_t * n_t).reshape(n_t, n_t)
            mu_hat = counts * cell_mass
            w_next = np.where(active, w_mom + step * (mu_t - mu_hat), 0.0)
            w_next[active] -= np.mean(w_next[active])
            w_prev, w = w, w_next
        print(f"  [OT Level {lvl}/2, {n_src}^2] L1 flux error = {np.sum(np.abs(mu_t - mu_hat)):.4f}")

    x_axis = (np.arange(mesh_res) + 0.5) / mesh_res - 0.5
    Ys, Xs = np.meshgrid(x_axis, x_axis, indexing="ij")
    iy, ix = power_diagram_2d(w, active, y_axis, x_axis)

    flat_id = iy.ravel() * n_t + ix.ravel()
    xs_f, ys_f = Xs.ravel(), Ys.ravel()
    counts = np.bincount(flat_id, minlength=n_t * n_t)
    mx = np.divide(np.bincount(flat_id, weights=xs_f, minlength=n_t * n_t), np.maximum(counts, 1))
    my = np.divide(np.bincount(flat_id, weights=ys_f, minlength=n_t * n_t), np.maximum(counts, 1))
    dx_c, dy_c = xs_f - mx[flat_id], ys_f - my[flat_id]
    vx = np.divide(np.bincount(flat_id, weights=dx_c**2, minlength=n_t * n_t), np.maximum(counts, 1))
    vy = np.divide(np.bincount(flat_id, weights=dy_c**2, minlength=n_t * n_t), np.maximum(counts, 1))

    dy_pix = 1.0 / n_t
    u_map = (
        y_axis[ix].ravel() + np.clip(dx_c / np.maximum(np.sqrt(3.0 * vx[flat_id]), 1e-4), -1.0, 1.0) * 0.5 * dy_pix
    ).reshape(mesh_res, mesh_res)
    v_map = (
        y_axis[iy].ravel() + np.clip(dy_c / np.maximum(np.sqrt(3.0 * vy[flat_id]), 1e-4), -1.0, 1.0) * 0.5 * dy_pix
    ).reshape(mesh_res, mesh_res)
    u_map, v_map = regularize_transport_within_strokes(u_map, v_map, n_t)
    return u_map, v_map, w, active, y_axis


def integrate_neumann(gx: np.ndarray, gy: np.ndarray, dx: float) -> np.ndarray:
    ny, nx = gx.shape
    div = np.zeros((ny, nx), dtype=np.float64)
    div[:, 0] += gx[:, 0] / dx
    div[:, 1:-1] += (gx[:, 1:-1] - gx[:, :-2]) / dx
    div[:, -1] -= gx[:, -2] / dx
    div[0, :] += gy[0, :] / dx
    div[1:-1, :] += (gy[1:-1, :] - gy[:-2, :]) / dx
    div[-1, :] -= gy[-2, :] / dx

    rhs_hat = dctn(div, type=2, norm="ortho")
    ky, kx = np.arange(ny)[:, None], np.arange(nx)[None, :]
    lam = (2.0 * np.cos(np.pi * kx / nx) - 2.0 + 2.0 * np.cos(np.pi * ky / ny) - 2.0) / (dx * dx)
    h_hat = np.zeros_like(rhs_hat)
    mask = np.abs(lam) > 1e-12
    h_hat[mask] = rhs_hat[mask] / lam[mask]
    return idctn(h_hat, type=2, norm="ortho")


def solve_heightfield(
    u_norm,
    v_norm,
    clear_ap_mm,
    outer_dia_mm,
    proj_mm,
    screen_mm,
    source_mm,
    ior,
    min_thick_mm=8.0,
):
    """
    Solve the freeform exit surface z = h(X_exit, Y_exit) over an expanded exit aperture
    that accommodates lateral beam divergence inside the thick PMMA slab, tracing each
    exit point back to its flat-face entrance coordinate (x0, y0, 0).
    """
    n_src = u_norm.shape[0]
    r_act = 0.5 * clear_ap_mm
    r_out = 0.5 * outer_dia_mm

    # Diverging beam expands radially inside the thick slab by ~ h * tan(asin(sin(theta)/ior))
    sin_in = (r_act / math.hypot(r_act, source_mm)) / ior
    tan_in = sin_in / math.sqrt(max(1.0 - sin_in * sin_in, 1e-6))
    est_shift_mm = (min_thick_mm + 4.0) * tan_in + 0.35
    r_opt_exit = min(r_act + est_shift_mm, r_out - 0.8)
    solve_span_mm = min(2.0 * (r_opt_exit + 0.35), outer_dia_mm - 0.6)

    dx = solve_span_mm / n_src
    coords = ((np.arange(n_src) + 0.5) / n_src - 0.5) * solve_span_mm
    Y, X = np.meshgrid(coords, coords, indexing="ij")
    in_circ = (X**2 + Y**2) <= r_act**2
    in_exit = (X**2 + Y**2) <= r_opt_exit**2

    h = np.full((n_src, n_src), min_thick_mm + 1.5, dtype=np.float64)
    for _ in range(8):
        x0, y0 = X.copy(), Y.copy()
        for _ in range(3):
            r_inc = np.sqrt(x0**2 + y0**2 + source_mm**2)
            din_x, din_y = (x0 / r_inc) / ior, (y0 / r_inc) / ior
            din_z = np.sqrt(np.clip(1.0 - din_x**2 - din_y**2, 1e-6, 1.0))
            x0 = X - h * (din_x / din_z)
            y0 = Y - h * (din_y / din_z)

        r0 = np.hypot(x0, y0)
        sc0 = np.where(r0 > r_act, r_act / np.maximum(r0, 1e-12), 1.0)
        iu = np.clip((x0 * sc0 / clear_ap_mm + 0.5) * n_src - 0.5, 0.0, n_src - 1.0)
        iv = np.clip((y0 * sc0 / clear_ap_mm + 0.5) * n_src - 0.5, 0.0, n_src - 1.0)
        U = map_coordinates(u_norm, np.vstack([iv.ravel(), iu.ravel()]), order=1, mode="nearest").reshape(n_src, n_src) * proj_mm
        V = map_coordinates(v_norm, np.vstack([iv.ravel(), iu.ravel()]), order=1, mode="nearest").reshape(n_src, n_src) * proj_mm

        vx, vy, vz = U - X, V - Y, screen_mm - h
        vn = np.sqrt(vx**2 + vy**2 + vz**2)
        nx_v, ny_v, nz_v = ior * din_x - vx / vn, ior * din_y - vy / vn, ior * din_z - vz / vn
        h = integrate_neumann(-nx_v / nz_v, -ny_v / nz_v, dx)
        h = h - np.min(h[in_exit]) + min_thick_mm
    return h, X, Y, in_circ, solve_span_mm, 2.0 * r_opt_exit


def sample_disk_height(x_mm, y_mm, h_grid, solve_span_mm, exit_clear_ap_mm, outer_dia_mm, rim_z):
    n = h_grid.shape[0]
    r = np.hypot(x_mm, y_mm)
    r_opt, r_out = 0.5 * exit_clear_ap_mm, 0.5 * outer_dia_mm
    scale = np.where(r > r_opt, r_opt / np.maximum(r, 1e-12), 1.0)
    u = np.clip((x_mm * scale / solve_span_mm + 0.5) * n - 0.5, 0.0, n - 1.0)
    v = np.clip((y_mm * scale / solve_span_mm + 0.5) * n - 0.5, 0.0, n - 1.0)
    # Cubic B-spline interpolation avoids piecewise-bilinear Cartesian grid slope kinks on polar rings
    z_act = map_coordinates(h_grid, np.vstack([v, u]), order=3, mode="nearest")
    t = np.clip((r - r_opt) / max(r_out - r_opt, 1e-6), 0.0, 1.0)
    blend = 0.5 * (1.0 - np.cos(np.pi * t))
    return (1.0 - blend) * z_act + blend * rim_z


def _build_polar_radii(r_act: float, r_opt_exit: float, r_out: float, n_r: int) -> tuple[np.ndarray, int]:
    """Build radial ring positions with exact rings at r_act and r_opt_exit for clean rim masking."""
    base = np.linspace(0.0, r_out, max(n_r - 1, 8))
    # Drop base points too close to r_act or r_opt_exit to avoid sliver rings, then insert exact radii
    min_gap = 0.25 * (r_out / max(n_r, 1))
    keep = (np.abs(base - r_act) > min_gap) & (np.abs(base - r_opt_exit) > min_gap)
    radii = np.unique(np.concatenate([base[keep], [0.0, r_act, r_opt_exit, r_out]]))
    k_act = int(np.argmin(np.abs(radii[1:] - r_act)))
    return radii, k_act


def export_circular_stl(
    h_grid,
    X,
    Y,
    solve_span_mm,
    clear_ap_mm,
    exit_clear_ap_mm,
    outer_dia_mm,
    stl_path: Path,
    flat_margin_mm: float = 0.8,
    n_r: int = 220,
    n_th: int = 540,
):
    r_act = 0.5 * clear_ap_mm
    r_opt = 0.5 * exit_clear_ap_mm
    r_out = 0.5 * outer_dia_mm
    ring = (np.hypot(X, Y) >= r_opt - 0.8) & (np.hypot(X, Y) <= r_opt)
    rim_z = float(np.median(h_grid[ring]))
    flat_y = r_out - flat_margin_mm

    radii, k_act = _build_polar_radii(r_act, r_opt, r_out, n_r)
    nr_eff = len(radii) - 1
    thetas = np.linspace(0.0, 2.0 * np.pi, n_th, endpoint=False)
    z_c = float(
        sample_disk_height(
            np.array([0.0]), np.array([0.0]), h_grid, solve_span_mm, exit_clear_ap_mm, outer_dia_mm, rim_z
        )[0]
    )

    RR, TT = np.meshgrid(radii[1:], thetas, indexing="ij")
    XX = RR * np.cos(TT)
    YY = np.minimum(RR * np.sin(TT), flat_y)
    ZZ = sample_disk_height(
        XX.ravel(), YY.ravel(), h_grid, solve_span_mm, exit_clear_ap_mm, outer_dia_mm, rim_z
    ).reshape(nr_eff, n_th)

    m = np.arange(n_th)
    mn = (m + 1) % n_th

    # 1. Top center fan (n_th tris)
    p_ct = np.broadcast_to(np.array([0.0, 0.0, z_c]), (n_th, 3))
    r0_m = np.column_stack([XX[0, m], YY[0, m], ZZ[0, m]])
    r0_mn = np.column_stack([XX[0, mn], YY[0, mn], ZZ[0, mn]])
    fan_top = np.stack([p_ct, r0_m, r0_mn], axis=1)

    # 2. Top polar quads (2 * (nr_eff - 1) * n_th tris)
    P00 = np.stack([XX[:-1, m], YY[:-1, m], ZZ[:-1, m]], axis=-1).reshape(-1, 3)
    P10 = np.stack([XX[1:, m], YY[1:, m], ZZ[1:, m]], axis=-1).reshape(-1, 3)
    P11 = np.stack([XX[1:, mn], YY[1:, mn], ZZ[1:, mn]], axis=-1).reshape(-1, 3)
    P01 = np.stack([XX[:-1, mn], YY[:-1, mn], ZZ[:-1, mn]], axis=-1).reshape(-1, 3)
    quads_top_1 = np.stack([P00, P10, P11], axis=1)
    quads_top_2 = np.stack([P00, P11, P01], axis=1)

    # 3. Outer cylindrical barrel wall (2 * n_th tris)
    b_out_m = np.column_stack([XX[-1, m], YY[-1, m], np.zeros(n_th)])
    b_out_mn = np.column_stack([XX[-1, mn], YY[-1, mn], np.zeros(n_th)])
    t_out_m = np.column_stack([XX[-1, m], YY[-1, m], ZZ[-1, m]])
    t_out_mn = np.column_stack([XX[-1, mn], YY[-1, mn], ZZ[-1, mn]])
    wall_1 = np.stack([b_out_m, b_out_mn, t_out_mn], axis=1)
    wall_2 = np.stack([b_out_m, t_out_mn, t_out_m], axis=1)

    # 4. Bottom flat face split cleanly at r_act so optical entrance vs mounting lip are distinct (3 * n_th tris)
    p_cb = np.broadcast_to(np.array([0.0, 0.0, 0.0]), (n_th, 3))
    b_in_m = np.column_stack([XX[k_act, m], YY[k_act, m], np.zeros(n_th)])
    b_in_mn = np.column_stack([XX[k_act, mn], YY[k_act, mn], np.zeros(n_th)])
    bot_ann_1 = np.stack([b_in_m, b_out_mn, b_out_m], axis=1)
    bot_ann_2 = np.stack([b_in_m, b_in_mn, b_out_mn], axis=1)
    bot_fan = np.stack([p_cb, b_in_mn, b_in_m], axis=1)

    arr = np.concatenate(
        [fan_top, quads_top_1, quads_top_2, wall_1, wall_2, bot_ann_1, bot_ann_2, bot_fan], axis=0
    ).astype(np.float32)
    v0, v1, v2 = arr[:, 0], arr[:, 1], arr[:, 2]
    nrm = np.cross(v1 - v0, v2 - v0)
    nrm /= np.maximum(np.linalg.norm(nrm, axis=1, keepdims=True), 1e-12)

    dtype = np.dtype([("n", "<f4", 3), ("v0", "<f4", 3), ("v1", "<f4", 3), ("v2", "<f4", 3), ("a", "<u2")])
    buf = np.zeros(len(arr), dtype=dtype)
    buf["n"], buf["v0"], buf["v1"], buf["v2"] = nrm, v0, v1, v2
    with open(stl_path, "wb") as fp:
        fp.write(f"caustic_forge D{outer_dia_mm:.0f}mm CA{clear_ap_mm:.0f}mm PMMA (mm)".encode().ljust(80, b" "))
        fp.write(struct.pack("<I", len(arr)))
        buf.tofile(fp)
    return rim_z, len(arr)


def export_otm_colormask(
    w,
    active,
    y_axis,
    target_rgb,
    clear_ap_mm,
    outer_dia_mm,
    out_png: Path,
    res: int = 512,
    tint_strength: float = 1.0,
):
    mm_axis = ((np.arange(res) + 0.5) / res - 0.5) * outer_dia_mm
    iy_hi, ix_hi = power_diagram_2d(w, active, y_axis, mm_axis / clear_ap_mm)
    Ym, Xm = np.meshgrid(mm_axis, mm_axis, indexing="ij")
    raw_rgb = target_rgb[iy_hi, ix_hi].copy()

    s = float(np.clip(tint_strength, 0.0, 1.0))
    mask = (1.0 - s) * 1.0 + s * raw_rgb
    mask[np.sqrt(Xm**2 + Ym**2) > 0.5 * clear_ap_mm] = 0.0
    Image.fromarray((np.clip(np.flipud(mask), 0.0, 1.0) * 255).astype(np.uint8)).save(out_png)


def main():
    ap = argparse.ArgumentParser(description="Compile librocade (.tex/.json) or .pdf into a caustic STL & Blender manifest.")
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
    ap.add_argument("--strict", action="store_true", help="Abort if optical compliance checks raise warnings")
    ap.add_argument("--target-res", type=int, default=0, help="Target OT grid resolution (0 = auto pinzi-resolving)")
    ap.add_argument("--mesh-res", type=int, default=384, help="Solver grid resolution (384 default, 512 for ultra-HQ)")
    ap.add_argument("--ot-iters", type=int, default=180, help="Fine-level OT iterations (240 for ultra-HQ)")
    ap.add_argument("--polar-r", type=int, default=220, help="Radial STL rings (256 for HQ)")
    ap.add_argument("--polar-th", type=int, default=540, help="Angular STL segments (720 for HQ)")
    ap.add_argument("--tint-strength", type=float, default=1.0, help="OTM colour saturation (0.25-1.0)")
    ap.add_argument("--outer-dia-mm", type=float, default=70.0, help="Outer PMMA disc diameter (mm)")
    ap.add_argument("--clear-ap-mm", type=float, default=64.0, help="Active optical aperture (mm)")
    ap.add_argument("--proj-mm", type=float, default=100.0, help="Projected square width on screen (mm)")
    ap.add_argument("--screen-mm", type=float, default=350.0, help="Lens-to-screen throw distance (mm)")
    ap.add_argument("--source-mm", type=float, default=700.0, help="LED-to-lens distance (mm)")
    ap.add_argument("--ior", type=float, default=1.491, help="Refractive index (cast PMMA = 1.491)")
    ap.add_argument("--min-thick-mm", type=float, default=8.0, help="Minimum structural thickness (mm)")
    ap.add_argument("--invert", action="store_true", help="Invert dark-on-white plain PDFs")
    args = ap.parse_args()

    in_path = Path(args.input).resolve()
    out_dir = Path(args.outdir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    stem = in_path.stem
    ext = in_path.suffix.lower()

    print(f"1) Loading pattern source: {in_path.name}")
    if ext == ".json":
        lum, rgb, source_meta = load_librocade_json(
            in_path,
            target_res=args.target_res,
            proj_mm=args.proj_mm,
            trim_margins=args.trim,
            strict=args.strict,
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
            lum, rgb, source_meta = load_librocade_json(
                json_path,
                target_res=args.target_res,
                proj_mm=args.proj_mm,
                trim_margins=args.trim,
                strict=args.strict,
            )
        else:
            print(f"2) Rasterizing non-librocade PDF: {pdf_path.name}")
            lum, rgb, source_meta = rasterize_pdf(pdf_path, target_res=args.target_res, invert=args.invert)
    else:
        print(f"2) Rasterizing PDF: {in_path.name}")
        lum, rgb, source_meta = rasterize_pdf(in_path, target_res=args.target_res, invert=args.invert)

    print(f"   Active bright coverage: {source_meta['active_coverage_pct']:.1f}%")

    print("3) Solving circular-aperture Optimal Transport...")
    u_norm, v_norm, w, active, y_axis = solve_circular_otm(
        lum, mesh_res=args.mesh_res, ot_iters=args.ot_iters
    )

    print("4) Integrating non-paraxial Snell heightfield...")
    h, X, Y, in_circ, solve_span_mm, exit_clear_ap_mm = solve_heightfield(
        u_norm,
        v_norm,
        args.clear_ap_mm,
        args.outer_dia_mm,
        args.proj_mm,
        args.screen_mm,
        args.source_mm,
        args.ior,
        args.min_thick_mm,
    )
    sag = float(np.ptp(h[in_circ]))
    dh_dy, dh_dx = np.gradient(h, solve_span_mm / args.mesh_res)
    max_slope = float(np.max(np.degrees(np.arctan(np.sqrt(dh_dx**2 + dh_dy**2)))[in_circ]))
    print(f"   Active sag = {sag:.3f} mm | Max slope = {max_slope:.2f} deg")

    stl_path = out_dir / f"{stem}_lens.stl"
    mask_path = out_dir / f"{stem}_colormask.png"
    meta_path = out_dir / f"{stem}_scene.json"

    print("5) Exporting watertight STL, OTM color mask, and Blender manifest...")
    rim_z, n_tris = export_circular_stl(
        h,
        X,
        Y,
        solve_span_mm,
        args.clear_ap_mm,
        exit_clear_ap_mm,
        args.outer_dia_mm,
        stl_path,
        n_r=args.polar_r,
        n_th=args.polar_th,
    )
    export_otm_colormask(
        w, active, y_axis, rgb, args.clear_ap_mm, args.outer_dia_mm, mask_path, tint_strength=args.tint_strength
    )

    spot_cone_deg = 2.0 * math.degrees(math.atan((0.5 * args.clear_ap_mm) / args.source_mm))
    manifest = {
        "stem": stem,
        "stl_path": str(stl_path),
        "colormask_path": str(mask_path),
        "outer_dia_mm": args.outer_dia_mm,
        "clear_ap_mm": args.clear_ap_mm,
        "exit_clear_ap_mm": round(exit_clear_ap_mm, 4),
        "proj_mm": args.proj_mm,
        "screen_mm": args.screen_mm,
        "source_mm": args.source_mm,
        "ior": args.ior,
        "sag_mm": round(sag, 4),
        "max_slope_deg": round(max_slope, 2),
        "spot_cone_deg": round(spot_cone_deg, 2),
        "rim_z_mm": round(rim_z, 4),
        "triangles": n_tris,
        **source_meta,
    }
    meta_path.write_text(json.dumps(manifest, indent=2))
    print(f"Done! Written: {stl_path.name} ({n_tris:,} tris), {mask_path.name}, {meta_path.name}")


if __name__ == "__main__":
    main()
