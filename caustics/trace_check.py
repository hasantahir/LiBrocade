#!/usr/bin/env python3
"""
trace_check.py: Exact forward ray tracer and automated pass/fail optical verifier
for caustic lenses (Wavefront OBJ with exact split normals, legacy STL, solver
surface NPZ, and 3-lens RGB laser systems).

Pass/Fail Optical Verification Gates (--verify / --check)
---------------------------------------------------------
  1. Stray light on dark ground  : < 2.0% of transmitted flux
  2. Ray landing accuracy (p95)  : < 0.50 mm from intended target
  3. Lit-pixel brightness error  : every lit target pixel within +/- 10.0%
                                   of its intended irradiance

Examples
--------
  # Automated pass/fail check on an OBJ/STL manifest (exits 1 if any gate fails)
  python3 trace_check.py build/hainan_deer_caustic_scene.json --check --color

  # Trace with realistic 0.8 mm LED pinhole blur (0.4 mm screen blur)
  python3 trace_check.py build/hainan_deer_caustic_scene.json --pinhole-mm 0.8 --color

  # Quantify single-lens RGB laser chromatic fringing (450/520/638 nm PMMA dispersion)
  python3 trace_check.py build/hainan_deer_caustic_scene.json --chromatic-check

  # Verify a 3-lens RGB laser system
  python3 trace_check.py build/hainan_deer_caustic_rgb_scene.json --check
"""

from __future__ import annotations

import argparse
import json
import math
import struct
import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image
from scipy.interpolate import griddata
from scipy.ndimage import map_coordinates
from scipy.spatial import cKDTree

from refractor_solver import (
    RGB_LASER_WAVELENGTHS_NM,
    beam_irradiance_profile,
    pmma_ior,
    sector_geometry,
    sector_mask_xy,
    simulate_diamond_tool_envelope,
)


# ---------------------------------------------------------------------------
# 1. Mesh & Surface Loaders (OBJ with exact split normals, STL, NPZ)
# ---------------------------------------------------------------------------
def read_obj_triangles(path: Path) -> tuple[np.ndarray, np.ndarray]:
    """
    Parse Wavefront OBJ and return (tri_verts [N, 3, 3], tri_normals [N, 3, 3])
    preserving exact custom split vertex normals (vn).
    """
    verts: list[tuple[float, float, float]] = []
    norms: list[tuple[float, float, float]] = []
    fv_list: list[tuple[int, int, int]] = []
    fn_list: list[tuple[int, int, int]] = []

    with open(path, "r", encoding="utf-8") as fp:
        for line in fp:
            if not line or line[0] == "#":
                continue
            if line.startswith("v "):
                parts = line.split()
                verts.append((float(parts[1]), float(parts[2]), float(parts[3])))
            elif line.startswith("vn "):
                parts = line.split()
                norms.append((float(parts[1]), float(parts[2]), float(parts[3])))
            elif line.startswith("f "):
                toks = line.split()[1:]
                # Fan-triangulate polygon faces if > 3 vertices
                v_ids = []
                n_ids = []
                for tok in toks:
                    sp = tok.split("/")
                    vi = int(sp[0]) - 1
                    ni = int(sp[2]) - 1 if len(sp) >= 3 and sp[2] else -1
                    v_ids.append(vi)
                    n_ids.append(ni)
                for k in range(1, len(v_ids) - 1):
                    fv_list.append((v_ids[0], v_ids[k], v_ids[k + 1]))
                    fn_list.append((n_ids[0], n_ids[k], n_ids[k + 1]))

    v_arr = np.asarray(verts, dtype=np.float64)
    fv_arr = np.asarray(fv_list, dtype=np.int32)
    tri_v = v_arr[fv_arr]

    fn_arr = np.asarray(fn_list, dtype=np.int32)
    if norms and np.all(fn_arr >= 0):
        n_arr = np.asarray(norms, dtype=np.float64)
        tri_n = n_arr[fn_arr]
    else:
        # Geometric flat normals fallback
        fn_g = np.cross(tri_v[:, 1] - tri_v[:, 0], tri_v[:, 2] - tri_v[:, 0])
        fn_g /= np.maximum(np.linalg.norm(fn_g, axis=1, keepdims=True), 1e-12)
        tri_n = np.broadcast_to(fn_g[:, None, :], tri_v.shape).copy()
    return tri_v, tri_n


def read_stl_triangles(path: Path) -> tuple[np.ndarray, np.ndarray]:
    """Read binary STL and return (tri_verts [N, 3, 3], flat_normals [N, 3, 3])."""
    with open(path, "rb") as fp:
        fp.read(80)
        n = struct.unpack("<I", fp.read(4))[0]
        dt = np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")])
        tris = np.frombuffer(fp.read(n * dt.itemsize), dtype=dt, count=n)
    tri_v = tris["v"].astype(np.float64)
    fn = np.cross(tri_v[:, 1] - tri_v[:, 0], tri_v[:, 2] - tri_v[:, 0])
    fn /= np.maximum(np.linalg.norm(fn, axis=1, keepdims=True), 1e-12)
    tri_n = np.broadcast_to(fn[:, None, :], tri_v.shape).copy()
    return tri_v, tri_n


def _exit_surface_from_tris(tris: np.ndarray, span_mm: float, grid: int):
    """Legacy height-grid rebuild from STL vertices (for height-grid fallback)."""
    v = tris.reshape(-1, 3)
    top = v[v[:, 2] > 0.5]
    keep = np.hypot(top[:, 0], top[:, 1]) <= 0.5 * span_mm + 1.0
    pts = np.unique(np.round(top[keep], 6), axis=0)
    axis = ((np.arange(grid) + 0.5) / grid - 0.5) * span_mm
    X, Y = np.meshgrid(axis, axis, indexing="xy")
    h = griddata(pts[:, :2], pts[:, 2], (X, Y), method="linear")
    h = np.where(np.isnan(h), np.nanmedian(h), h)
    return h, axis


# ---------------------------------------------------------------------------
# 2. Fast Vectorized Exact 3D Möller-Trumbore Mesh Ray Tracer (Spatial Grid)
# ---------------------------------------------------------------------------
def _sample_aperture_rays(
    clear_ap_mm: float,
    source_mm: float,
    ior: float,
    n_rays: int,
    pinhole_mm: float = 0.0,
    beam_waist_mm: float = 0.0,
    stratified: bool = True,
    seed: int = 1,
    sector_angles_deg: tuple[float, float] | None = None,
    spoke_margin_mm: float = 0.5,
):
    """
    Generate entrance points (x0, y0), ray weights (for beam irradiance profile),
    and glass-interior ray directions din = (dx, dy, dz).
    When stratified=True and pinhole_mm==0, uses a golden-angle rotated lattice inside
    the active clear aperture (full disk or baffled circular sector) for ultra-low-noise
    deterministic optical verification.
    """
    rng = np.random.default_rng(seed)
    r_ap = 0.5 * clear_ap_mm
    sec = (
        sector_geometry(r_ap, float(sector_angles_deg[0]), float(sector_angles_deg[1]), spoke_margin_mm)
        if sector_angles_deg is not None else None
    )

    if stratified:
        area_ratio = (sec["area_mm2"] / (math.pi * r_ap * r_ap)) if sec is not None else 1.0
        G = max(64, int(round(math.sqrt(n_rays * 4.0 / (math.pi * max(area_ratio, 0.05))))))
        ax = ((np.arange(G) + 0.5) / G - 0.5) * clear_ap_mm
        Y, X = np.meshgrid(ax, ax, indexing="ij")
        in_c = (X * X + Y * Y) <= (r_ap * r_ap)
        xr = X[in_c].ravel()
        yr = Y[in_c].ravel()
        th = math.atan(2.0 / (1.0 + math.sqrt(5.0)))
        ct, st = math.cos(th), math.sin(th)
        x0 = ct * xr - st * yr
        y0 = st * xr + ct * yr
        if sec is not None:
            m_sec = sector_mask_xy(x0, y0, sec)
            x0, y0 = x0[m_sec], y0[m_sec]
    else:
        if sec is not None:
            area_ratio = max(sec["area_mm2"] / (math.pi * r_ap * r_ap), 0.05)
            n_draw = int(math.ceil(n_rays / area_ratio * 1.15))
            r = r_ap * np.sqrt(rng.random(n_draw))
            t = 2.0 * np.pi * rng.random(n_draw)
            x0, y0 = r * np.cos(t), r * np.sin(t)
            m_sec = sector_mask_xy(x0, y0, sec)
            x0, y0 = x0[m_sec][:n_rays], y0[m_sec][:n_rays]
        else:
            r = r_ap * np.sqrt(rng.random(n_rays))
            t = 2.0 * np.pi * rng.random(n_rays)
            x0, y0 = r * np.cos(t), r * np.sin(t)

    N = len(x0)
    weights = beam_irradiance_profile(x0, y0, beam_waist_mm=beam_waist_mm, source_mm=source_mm)
    weights /= np.sum(weights)

    if source_mm > 0.0 and math.isfinite(source_mm):
        if pinhole_mm > 0.0:
            rp = 0.5 * pinhole_mm * np.sqrt(rng.random(N))
            tp = 2.0 * np.pi * rng.random(N)
            xs, ys = rp * np.cos(tp), rp * np.sin(tp)
        else:
            xs = np.zeros(N, dtype=np.float64)
            ys = np.zeros(N, dtype=np.float64)
        d = np.stack([x0 - xs, y0 - ys, np.full(N, source_mm)], axis=1)
        d /= np.linalg.norm(d, axis=1, keepdims=True)
        din = np.empty_like(d)
        din[:, 0] = d[:, 0] / ior
        din[:, 1] = d[:, 1] / ior
        din[:, 2] = np.sqrt(np.clip(1.0 - din[:, 0] ** 2 - din[:, 1] ** 2, 1e-12, 1.0))
    else:
        # Collimated beam (+z), with optional angular divergence from pinhole_mm if specified
        din = np.zeros((N, 3), dtype=np.float64)
        din[:, 2] = 1.0
    return x0, y0, din, weights


def trace_mesh_exact(
    tri_v: np.ndarray,
    tri_n: np.ndarray,
    meta: dict,
    n_rays: int = 1_500_000,
    pinhole_mm: float = 0.0,
    ior_override: float | None = None,
    beam_waist_mm: float | None = None,
    stratified: bool = True,
    seed: int = 1,
    sector_angles_deg: tuple[float, float] | None = None,
    spoke_margin_mm: float = 0.5,
):
    """
    Exact 3D Möller-Trumbore ray tracing through the exported mesh's sculpted exit
    surface using stored custom vertex normals (OBJ vn) and Snell's law.
    Uses a 2D spatial acceleration grid for ~1M rays/sec in pure NumPy.
    """
    ca = float(meta["clear_ap_mm"])
    zs = float(meta["source_mm"])
    D = float(meta["screen_mm"])
    ior = float(ior_override if ior_override is not None else meta["ior"])
    bw = float(beam_waist_mm if beam_waist_mm is not None else meta.get("beam_waist_mm", 0.0))

    # Filter to sculpted exit-surface triangles (z > 0.5 mm and upward geometric normal)
    v0_all = tri_v[:, 0]
    e1_all = tri_v[:, 1] - v0_all
    e2_all = tri_v[:, 2] - v0_all
    gn_z = e1_all[:, 0] * e2_all[:, 1] - e1_all[:, 1] * e2_all[:, 0]
    mean_z = np.mean(tri_v[:, :, 2], axis=1)
    keep = (mean_z > 0.5) & (gn_z > 1e-12)
    tv = tri_v[keep]
    tn = tri_n[keep]
    n_tri = len(tv)
    if n_tri == 0:
        raise RuntimeError("No upward-facing exit-surface triangles found in mesh.")

    z_med = float(np.median(tv[:, :, 2]))
    z_min_s = float(np.min(tv[:, :, 2]))
    z_max_s = float(np.max(tv[:, :, 2]))

    # Build 2D spatial acceleration grid over exit surface XY extent
    xy_min = float(min(np.min(tv[:, :, 0]), np.min(tv[:, :, 1]))) - 0.5
    xy_max = float(max(np.max(tv[:, :, 0]), np.max(tv[:, :, 1]))) + 0.5
    span = xy_max - xy_min
    # Choose grid resolution so each bin holds ~6-12 triangles
    G = int(np.clip(round(math.sqrt(n_tri / 5.0)), 64, 384))
    cell_w = span / G

    # Expand triangle XY bounding box slightly for rays shifting laterally between z_min_s and z_max_s
    max_tan = (0.5 * ca / max(zs, 1.0)) / ior if (zs > 0 and math.isfinite(zs)) else 0.0
    pad_xy = 0.5 * (z_max_s - z_min_s) * max_tan + 0.02

    tmin_x = np.min(tv[:, :, 0], axis=1) - pad_xy
    tmax_x = np.max(tv[:, :, 0], axis=1) + pad_xy
    tmin_y = np.min(tv[:, :, 1], axis=1) - pad_xy
    tmax_y = np.max(tv[:, :, 1], axis=1) + pad_xy

    ix0 = np.clip(((tmin_x - xy_min) / cell_w).astype(np.int32), 0, G - 1)
    ix1 = np.clip(((tmax_x - xy_min) / cell_w).astype(np.int32), 0, G - 1)
    iy0 = np.clip(((tmin_y - xy_min) / cell_w).astype(np.int32), 0, G - 1)
    iy1 = np.clip(((tmax_y - xy_min) / cell_w).astype(np.int32), 0, G - 1)

    # Expand (bin_id, tri_id) pairs vectorized
    nx_c = ix1 - ix0 + 1
    ny_c = iy1 - iy0 + 1
    counts = nx_c * ny_c
    total_pairs = int(np.sum(counts))
    tri_rep = np.repeat(np.arange(n_tri, dtype=np.int32), counts)
    # Local linear index inside each triangle's bbox
    starts = np.cumsum(counts) - counts
    local = np.arange(total_pairs, dtype=np.int32) - np.repeat(starts, counts)
    nx_rep = np.repeat(nx_c, counts)
    loc_y = local // nx_rep
    loc_x = local - loc_y * nx_rep
    bx = np.repeat(ix0, counts) + loc_x
    by = np.repeat(iy0, counts) + loc_y
    bin_id = by * G + bx

    order = np.argsort(bin_id, kind="mergesort")
    bin_sorted = bin_id[order]
    tri_sorted = tri_rep[order]
    bin_counts = np.bincount(bin_sorted, minlength=G * G)
    bin_starts = np.zeros(G * G, dtype=np.int32)
    bin_starts[1:] = np.cumsum(bin_counts[:-1])
    max_occ = int(np.max(bin_counts))

    # Sample entrance rays
    x0, y0, din, weights = _sample_aperture_rays(
        ca, zs, ior, n_rays, pinhole_mm=pinhole_mm, beam_waist_mm=bw,
        stratified=stratified, seed=seed,
        sector_angles_deg=sector_angles_deg, spoke_margin_mm=spoke_margin_mm,
    )
    N = len(x0)

    # Predict hit bin at z = z_med (guaranteed inside padded bbox!)
    px_est = x0 + z_med * (din[:, 0] / din[:, 2])
    py_est = y0 + z_med * (din[:, 1] / din[:, 2])
    rx_b = np.clip(((px_est - xy_min) / cell_w).astype(np.int32), 0, G - 1)
    ry_b = np.clip(((py_est - xy_min) / cell_w).astype(np.int32), 0, G - 1)
    ray_bin = ry_b * G + rx_b
    r_start = bin_starts[ray_bin]
    r_count = bin_counts[ray_bin]

    # Precompute triangle edge vectors
    V0 = tv[:, 0]
    E1 = tv[:, 1] - V0
    E2 = tv[:, 2] - V0

    hit = np.zeros(N, dtype=bool)
    hit_t = np.zeros(N, dtype=np.float64)
    hit_u = np.zeros(N, dtype=np.float64)
    hit_v = np.zeros(N, dtype=np.float64)
    hit_tri = np.full(N, -1, dtype=np.int32)

    # Active-ray shrinking Möller-Trumbore loop over bin slots
    active = np.arange(N, dtype=np.int32)
    eps = 1e-11
    for slot in range(max_occ):
        has_slot = slot < r_count[active]
        if not np.any(has_slot):
            break
        act = active[has_slot]
        t_idx = tri_sorted[r_start[act] + slot]

        # Ray origin O = (x0, y0, 0), direction D = din
        d_a = din[act]
        e1_a = E1[t_idx]
        e2_a = E2[t_idx]
        v0_a = V0[t_idx]

        # h = D x E2
        hx = d_a[:, 1] * e2_a[:, 2] - d_a[:, 2] * e2_a[:, 1]
        hy = d_a[:, 2] * e2_a[:, 0] - d_a[:, 0] * e2_a[:, 2]
        hz = d_a[:, 0] * e2_a[:, 1] - d_a[:, 1] * e2_a[:, 0]
        a_det = e1_a[:, 0] * hx + e1_a[:, 1] * hy + e1_a[:, 2] * hz

        # s = O - V0 = (x0 - v0x, y0 - v0y, -v0z)
        sx = x0[act] - v0_a[:, 0]
        sy = y0[act] - v0_a[:, 1]
        sz = -v0_a[:, 2]

        inv_a = np.where(np.abs(a_det) > eps, 1.0 / np.where(np.abs(a_det) > eps, a_det, 1.0), 0.0)
        u_b = inv_a * (sx * hx + sy * hy + sz * hz)

        # q = s x E1
        qx = sy * e1_a[:, 2] - sz * e1_a[:, 1]
        qy = sz * e1_a[:, 0] - sx * e1_a[:, 2]
        qz = sx * e1_a[:, 1] - sy * e1_a[:, 0]
        v_b = inv_a * (d_a[:, 0] * qx + d_a[:, 1] * qy + d_a[:, 2] * qz)
        t_ray = inv_a * (e2_a[:, 0] * qx + e2_a[:, 1] * qy + e2_a[:, 2] * qz)

        ok = (
            (np.abs(a_det) > eps)
            & (u_b >= -1e-6)
            & (v_b >= -1e-6)
            & (u_b + v_b <= 1.0 + 1e-6)
            & (t_ray > 0.1)
        )
        if np.any(ok):
            who = act[ok]
            hit[who] = True
            hit_t[who] = t_ray[ok]
            hit_u[who] = np.clip(u_b[ok], 0.0, 1.0)
            hit_v[who] = np.clip(v_b[ok], 0.0, 1.0)
            hit_tri[who] = t_idx[ok]
            # Shrink active list to remaining unhit rays
            active = active[~hit[active]]
            if len(active) == 0:
                break

    # Interpolate exact vertex normals (barycentric Phong interpolation using stored split normals!)
    m_hit = hit
    x0_h, y0_h = x0[m_hit], y0[m_hit]
    din_h = din[m_hit]
    w_h = weights[m_hit]
    t_h = hit_t[m_hit]
    u_h, v_h = hit_u[m_hit], hit_v[m_hit]
    w0_h = 1.0 - u_h - v_h
    ti_h = hit_tri[m_hit]

    xe = x0_h + t_h * din_h[:, 0]
    ye = y0_h + t_h * din_h[:, 1]
    ze = t_h * din_h[:, 2]

    nrm = (
        w0_h[:, None] * tn[ti_h, 0]
        + u_h[:, None] * tn[ti_h, 1]
        + v_h[:, None] * tn[ti_h, 2]
    )
    nrm /= np.maximum(np.linalg.norm(nrm, axis=1, keepdims=True), 1e-12)

    # Snell's law: glass (ior) -> air (1)
    cos_i = np.sum(din_h * nrm, axis=1)
    k = 1.0 - ior * ior * (1.0 - cos_i * cos_i)
    ok_tir = k > 0.0
    fac = np.sqrt(np.clip(k, 0.0, None)) - ior * cos_i
    dout = ior * din_h + fac[:, None] * nrm
    dout /= np.maximum(np.linalg.norm(dout, axis=1, keepdims=True), 1e-12)

    # Intersect screen z = D
    ok = ok_tir & (dout[:, 2] > 1e-6)
    s = (D - ze[ok]) / dout[ok, 2]
    u_scr = xe[ok] + s * dout[ok, 0]
    v_scr = ye[ok] + s * dout[ok, 1]

    hit_rate = float(np.mean(m_hit))
    tir_rate = float(np.mean(~ok_tir)) if np.any(m_hit) else 1.0
    return {
        "x0": x0_h[ok],
        "y0": y0_h[ok],
        "u": u_scr,
        "v": v_scr,
        "weights": w_h[ok] / max(float(np.sum(w_h[ok])), 1e-15),
        "n_rays": N,
        "hit_rate": hit_rate,
        "tir_rate": tir_rate,
    }


def trace_heightgrid(
    h: np.ndarray,
    axis: np.ndarray,
    meta: dict,
    n_rays: int = 1_500_000,
    pinhole_mm: float = 0.0,
    ior_override: float | None = None,
    beam_waist_mm: float | None = None,
    stratified: bool = True,
    seed: int = 1,
):
    """Height-grid ray trace (used for legacy STL comparison or post-machining tool-envelope check)."""
    ca = float(meta["clear_ap_mm"])
    zs = float(meta["source_mm"])
    D = float(meta["screen_mm"])
    ior = float(ior_override if ior_override is not None else meta["ior"])
    bw = float(beam_waist_mm if beam_waist_mm is not None else meta.get("beam_waist_mm", 0.0))

    x0, y0, din, weights = _sample_aperture_rays(
        ca, zs, ior, n_rays, pinhole_mm=pinhole_mm, beam_waist_mm=bw, stratified=stratified, seed=seed
    )
    step = float(axis[1] - axis[0])
    gy, gx = np.gradient(h, step)
    to_idx = lambda q: (q - axis[0]) / step

    z = np.full(len(x0), float(np.median(h)))
    for _ in range(8):
        xe = x0 + z * (din[:, 0] / din[:, 2])
        ye = y0 + z * (din[:, 1] / din[:, 2])
        z = map_coordinates(h, np.vstack([to_idx(ye), to_idx(xe)]), order=3, mode="nearest")
    coords = np.vstack([to_idx(ye), to_idx(xe)])
    hx = map_coordinates(gx, coords, order=3, mode="nearest")
    hy = map_coordinates(gy, coords, order=3, mode="nearest")
    nrm = np.stack([-hx, -hy, np.ones(len(x0))], axis=1)
    nrm /= np.linalg.norm(nrm, axis=1, keepdims=True)

    cos_i = np.sum(din * nrm, axis=1)
    k = 1.0 - ior * ior * (1.0 - cos_i * cos_i)
    ok_tir = k > 0.0
    dout = ior * din + (np.sqrt(np.clip(k, 0.0, None)) - ior * cos_i)[:, None] * nrm
    dout /= np.linalg.norm(dout, axis=1, keepdims=True)
    ok = ok_tir & (dout[:, 2] > 1e-6)
    s = (D - z[ok]) / dout[ok, 2]
    u_scr = xe[ok] + s * dout[ok, 0]
    v_scr = ye[ok] + s * dout[ok, 1]
    return {
        "x0": x0[ok],
        "y0": y0[ok],
        "u": u_scr,
        "v": v_scr,
        "weights": weights[ok] / max(float(np.sum(weights[ok])), 1e-15),
        "n_rays": len(x0),
        "hit_rate": 1.0,
        "tir_rate": float(np.mean(~ok_tir)),
    }


# ---------------------------------------------------------------------------
# 3. Automated 3-Gate Pass/Fail Optical Verification
# ---------------------------------------------------------------------------
GATE_STRAY_LIGHT_MAX_PCT = 2.0
GATE_LANDING_P95_MAX_MM = 0.50
GATE_PIXEL_BRIGHTNESS_MAX_PCT = 10.0


def evaluate_optical_gates(
    tr: dict,
    meta: dict,
    surf: dict | None = None,
    target_lum: np.ndarray | None = None,
) -> dict:
    """
    Evaluate the 3 quantitative optical pass/fail gates:
      1. Stray light on dark ground < 2.0%
      2. 95% of rays within 0.50 mm of intended target
      3. Every lit target pixel within +/- 10.0% of intended brightness
    """
    proj_mm = float(meta["proj_mm"])
    half = 0.5 * proj_mm
    u, v, w = tr["u"], tr["v"], tr["weights"]

    if target_lum is None and surf is not None and "target_lum" in surf:
        target_lum = np.asarray(surf["target_lum"], dtype=np.float64)

    if target_lum is None:
        return {"available": False, "reason": "No target luminance grid available (legacy manifest without surface NPZ or JSON)."}

    n_t = target_lum.shape[0]
    active = target_lum > 1e-8
    nu_grid = np.zeros_like(target_lum, dtype=np.float64)
    nu_grid[active] = target_lum[active] / np.sum(target_lum[active])

    # Bin traced rays onto the exact target pixel grid [-half, +half]^2
    in_box = (u >= -half) & (u < half) & (v >= -half) & (v < half)
    ix = np.floor((u[in_box] + half) / proj_mm * n_t).astype(np.int32)
    iy = np.floor((v[in_box] + half) / proj_mm * n_t).astype(np.int32)
    ix = np.clip(ix, 0, n_t - 1)
    iy = np.clip(iy, 0, n_t - 1)

    irrad = np.zeros((n_t, n_t), dtype=np.float64)
    np.add.at(irrad, (iy, ix), w[in_box])

    # Gate 1: Stray light landing on dark ground (either outside target box OR on dark ground pixels)
    lit_flux = float(np.sum(irrad[active]))
    stray_flux = 1.0 - lit_flux
    stray_pct = max(0.0, stray_flux * 100.0)

    # Gate 2: Ray landing accuracy (mm)
    # If solver surface NPZ provides the exact Laguerre assignment + target sites, measure
    # exact distance from each ray's hit (u, v) to its OWN intended site (u_j, v_j)!
    # Otherwise, measure distance to nearest active target pixel center (lower bound for legacy STL).
    if surf is not None and all(k in surf for k in ("x0", "y0", "assign", "u_sites", "v_sites")):
        x0_g = surf["x0"]
        y0_g = surf["y0"]
        assign_g = surf["assign"]
        u_s = surf["u_sites"]
        v_s = surf["v_sites"]
        g_step = float(x0_g[0, 1] - x0_g[0, 0])
        g_min_x = float(x0_g[0, 0])
        g_min_y = float(y0_g[0, 0])
        ny_g, nx_g = assign_g.shape
        # Look up exact intended site for each ray's entrance point (x0, y0)
        # Note: near a crease within 0.5 grid cell, check nearest 4 corners and pick closest site
        # (since rays on either side of a crease belong to one of the two cells meeting there!)
        fx = (tr["x0"] - g_min_x) / g_step
        fy = (tr["y0"] - g_min_y) / g_step
        ci0 = np.clip(np.floor(fx).astype(np.int32), 0, nx_g - 2)
        ri0 = np.clip(np.floor(fy).astype(np.int32), 0, ny_g - 2)
        # Exact ray belongs to one of the grid quad's corner sites; taking min distance over the 4 corners
        # cleanly resolves sub-cell crease boundaries without false penalties while still catching any real error!
        d_min = np.full(len(u), 1e9, dtype=np.float64)
        for dr in (0, 1):
            for dc in (0, 1):
                sid = assign_g[ri0 + dr, ci0 + dc]
                d_c = np.hypot(u - u_s[sid], v - v_s[sid])
                np.minimum(d_min, d_c, out=d_min)
        land_err = d_min
        land_mode = "exact_site"
    else:
        y_ax = ((np.arange(n_t) + 0.5) / n_t - 0.5) * proj_mm
        ay, ax = np.where(active)
        tree = cKDTree(np.column_stack([y_ax[ax], y_ax[ay]]))
        land_err, _ = tree.query(np.column_stack([u, v]))
        land_mode = "nearest_lit_pixel"

    land_med_mm = float(np.median(land_err))
    land_p95_mm = float(np.percentile(land_err, 95.0))
    within_05_pct = float(np.mean(land_err <= GATE_LANDING_P95_MAX_MM) * 100.0)

    # Gate 3: Per-pixel brightness accuracy on every lit pixel (normalized to total transmitted flux = 1)
    rel_err = np.abs(irrad[active] - nu_grid[active]) / nu_grid[active]
    max_rel_pct = float(np.max(rel_err) * 100.0)
    p95_rel_pct = float(np.percentile(rel_err, 95.0) * 100.0)
    med_rel_pct = float(np.median(rel_err) * 100.0)
    within_10_pct = float(np.mean(rel_err <= (GATE_PIXEL_BRIGHTNESS_MAX_PCT / 100.0)) * 100.0)
    gt_25_pct = float(np.mean(rel_err > 0.25) * 100.0)

    # Pearson correlation between traced irradiance and target luminance
    t_flat = nu_grid.ravel()
    i_flat = irrad.ravel()
    corr = float(np.corrcoef(t_flat, i_flat)[0, 1]) if np.std(i_flat) > 1e-15 else 0.0

    pass_stray = stray_pct < GATE_STRAY_LIGHT_MAX_PCT
    pass_land = land_p95_mm <= GATE_LANDING_P95_MAX_MM
    pass_bright = max_rel_pct <= GATE_PIXEL_BRIGHTNESS_MAX_PCT
    all_pass = pass_stray and pass_land and pass_bright

    return {
        "available": True,
        "all_pass": all_pass,
        "gate1_stray_light_pct": round(stray_pct, 3),
        "gate1_pass": pass_stray,
        "gate2_landing_median_mm": round(land_med_mm, 4),
        "gate2_landing_p95_mm": round(land_p95_mm, 4),
        "gate2_within_05mm_pct": round(within_05_pct, 2),
        "gate2_mode": land_mode,
        "gate2_pass": pass_land,
        "gate3_brightness_median_err_pct": round(med_rel_pct, 2),
        "gate3_brightness_p95_err_pct": round(p95_rel_pct, 2),
        "gate3_brightness_max_err_pct": round(max_rel_pct, 2),
        "gate3_within_10pct": round(within_10_pct, 2),
        "gate3_gt_25pct": round(gt_25_pct, 2),
        "gate3_pass": pass_bright,
        "target_correlation": round(corr, 4),
        "hit_rate_pct": round(tr["hit_rate"] * 100.0, 2),
        "tir_loss_pct": round(tr["tir_rate"] * 100.0, 3),
    }


def print_scorecard(label: str, metrics: dict):
    if not metrics.get("available"):
        print(f"  [Verify] {label}: {metrics.get('reason', 'unavailable')}")
        return
    g1 = "PASS" if metrics["gate1_pass"] else "FAIL"
    g2 = "PASS" if metrics["gate2_pass"] else "FAIL"
    g3 = "PASS" if metrics["gate3_pass"] else "FAIL"
    overall = "PASS" if metrics["all_pass"] else "FAIL"
    print(f"\n  === Optical Ray-Trace Scorecard: {label} [{overall}] ===")
    print(f"    Gate 1 | Stray light on ground  : {metrics['gate1_stray_light_pct']:6.2f}%  (limit < {GATE_STRAY_LIGHT_MAX_PCT:.1f}%)  [{g1}]")
    print(
        f"    Gate 2 | Ray landing error p95  : {metrics['gate2_landing_p95_mm']:6.3f} mm "
        f"(median {metrics['gate2_landing_median_mm']:.3f} mm, {metrics['gate2_within_05mm_pct']:.1f}% <= 0.5 mm)  [{g2}]"
    )
    print(
        f"    Gate 3 | Lit-pixel brightness   : max {metrics['gate3_brightness_max_err_pct']:6.2f}% "
        f"(p95 {metrics['gate3_brightness_p95_err_pct']:.2f}%, {metrics['gate3_within_10pct']:.2f}% within 10%)  [{g3}]"
    )
    print(
        f"    Extra  | Target corr={metrics['target_correlation']:.4f} | "
        f"mesh hit={metrics['hit_rate_pct']:.2f}% | TIR={metrics['tir_loss_pct']:.3f}%"
    )


# ---------------------------------------------------------------------------
# 4. Rendering Traced Rays to Screen PNG (Front-View or Rear-View)
# ---------------------------------------------------------------------------
def rasterize_trace_image(
    tr: dict,
    meta: dict,
    img_res: int = 512,
    mask: np.ndarray | None = None,
    view: str = "front",
) -> np.ndarray:
    """
    Accumulate traced rays into a linear RGB irradiance image [img_res, img_res, 3].
    - view='front' (default): viewer on the lens side looking toward +Z screen (matches
      Blender camera and real human observer: world -X is right, world +X is left).
    - view='rear': viewer behind a transmissive rear-projection screen (world +X is right).
    """
    proj = float(meta["proj_mm"])
    half = 0.5 * proj * 1.12
    u, v, w = tr["u"], tr["v"], tr["weights"]
    # Front view mirrors X relative to rear view so camera/viewer left-right matches!
    u_disp = -u if view == "front" else u

    sel = (np.abs(u_disp) < half) & (np.abs(v) < half)
    iu = np.clip(((u_disp[sel] + half) / (2.0 * half) * img_res).astype(np.int32), 0, img_res - 1)
    iv = np.clip(((v[sel] + half) / (2.0 * half) * img_res).astype(np.int32), 0, img_res - 1)
    ws = w[sel]

    if mask is None:
        img = np.zeros((img_res, img_res), dtype=np.float64)
        np.add.at(img, (iv, iu), ws)
        return img[..., None].repeat(3, axis=2)

    od = float(meta["outer_dia_mm"])
    mr = mask.shape[0]
    mi = np.clip(((tr["y0"][sel] / od + 0.5) * mr).astype(np.int32), 0, mr - 1)
    mj = np.clip(((tr["x0"][sel] / od + 0.5) * mr).astype(np.int32), 0, mr - 1)
    # Convert mask sRGB -> linear for physically accurate optical filtering
    col_srgb = mask[mr - 1 - mi, mj]
    col_lin = np.power(np.clip(col_srgb, 0.0, 1.0), 2.2)
    img = np.zeros((img_res, img_res, 3), dtype=np.float64)
    for c in range(3):
        np.add.at(img[..., c], (iv, iu), ws * col_lin[:, c])
    return img


def save_linear_png(img_lin: np.ndarray, out_path: Path, norm_percentile: float = 99.5):
    scale = max(float(np.percentile(img_lin.max(axis=2), norm_percentile)), 1e-12)
    norm = np.clip(img_lin / scale, 0.0, 1.0)
    srgb = np.power(np.flipud(norm), 1.0 / 2.2)
    Image.fromarray((srgb * 255.0).astype(np.uint8)).save(out_path)


# ---------------------------------------------------------------------------
# 5. Legacy Target Reconstruction Fallback (so --check works on old manifests too!)
# ---------------------------------------------------------------------------
def _load_fallback_target_for_legacy(meta: dict, mpath: Path) -> np.ndarray | None:
    """If an old manifest lacks surface_npz, try to reconstruct target_lum from <stem>.json."""
    cand_json = mpath.with_name(f"{meta['stem']}.json")
    if not cand_json.is_file():
        return None
    try:
        doc = json.loads(cand_json.read_text(encoding="utf-8"))
        if doc.get("generator") != "librocade":
            return None
        w, h = int(doc["w"]), int(doc["h"])
        lat = str(doc.get("lattice", "square")).lower()
        if lat == "tianzi":
            lat = "square"
        is_pinzi = lat == "pinzi"
        wa = max(float(doc.get("warp_aspect", 1.0)), 1e-6)
        ba = max(float(doc.get("brick_aspect", 1.0)) if is_pinzi else 1.0, 1e-6)
        cell_w = wa
        cell_h = 1.0 / ba
        grid = np.zeros((h, w), dtype=np.int32)
        for r, row_str in enumerate(doc.get("rows", [])):
            if not row_str or r >= h:
                continue
            col = 0
            for tok in row_str.split(","):
                s, cnt = map(int, tok.split(":"))
                end = min(col + cnt, w)
                grid[r, col:end] = s
                col = end
        phys_w = (w + (0.5 if is_pinzi else 0.0)) * cell_w
        phys_h = h * cell_h
        side = max(phys_w, phys_h)
        target_res = int(meta.get("target_res", 96))
        ss = 4
        S = target_res * ss
        y_phys = (np.arange(S) + 0.5) / S * side - 0.5 * (side - phys_h)
        x_phys = (np.arange(S) + 0.5) / S * side - 0.5 * (side - phys_w)
        r_idx = np.floor(y_phys / cell_h).astype(np.int32)
        valid_r = (r_idx >= 0) & (r_idx < h)
        r_safe = np.clip(r_idx, 0, h - 1)
        row_shift = np.where((r_safe % 2 == 1) & is_pinzi, 0.5 * cell_w, 0.0)
        c_idx = np.floor((x_phys[None, :] - row_shift[:, None]) / cell_w).astype(np.int32)
        valid = valid_r[:, None] & (c_idx >= 0) & (c_idx < w)
        st = np.where(valid, grid[r_safe[:, None], np.clip(c_idx, 0, w - 1)], 0)
        lum = (st > 0).astype(np.float64).reshape(target_res, ss, target_res, ss).mean(axis=(1, 3))
        lum = np.where(lum < 0.04, 0.0, lum)
        return lum
    except Exception:
        return None


# ---------------------------------------------------------------------------
# 6. Single-Lens & 3-Lens RGB Laser Verification Runners
# ---------------------------------------------------------------------------
def trace_single_manifest(
    mpath: Path,
    meta: dict,
    n_rays: int = 1_500_000,
    img_res: int = 512,
    pinhole_mm: float = 0.0,
    use_color_mask: bool = False,
    view: str = "front",
    use_heightgrid_stl: bool = False,
    ior_override: float | None = None,
    tool_radius_mm: float = 0.0,
    seed: int = 1,
):
    surf = None
    if meta.get("surface_npz") and Path(meta["surface_npz"]).is_file():
        surf = dict(np.load(meta["surface_npz"]))

    if tool_radius_mm > 0.0:
        if surf is None or "ze" not in surf:
            raise RuntimeError("--tool-radius-mm requires *_surface.npz written by the exact solver.")
        ze = surf["ze"]
        axis = surf["x0"][0]
        dx_mm = float(axis[1] - axis[0])
        z_cut = simulate_diamond_tool_envelope(ze, dx_mm, tool_radius_mm=tool_radius_mm)
        tr = trace_heightgrid(z_cut, axis, meta, n_rays=n_rays, pinhole_mm=pinhole_mm, ior_override=ior_override, seed=seed)
        source_tag = f"STS tool-filleted surface (R={tool_radius_mm:.2f} mm)"
    elif meta.get("obj_path") and Path(meta["obj_path"]).is_file() and not use_heightgrid_stl:
        tri_v, tri_n = read_obj_triangles(Path(meta["obj_path"]))
        tr = trace_mesh_exact(tri_v, tri_n, meta, n_rays=n_rays, pinhole_mm=pinhole_mm, ior_override=ior_override, seed=seed)
        source_tag = f"exact OBJ mesh ({len(tri_v):,} tris, custom split normals)"
    elif meta.get("stl_path") and Path(meta["stl_path"]).is_file():
        tri_v, tri_n = read_stl_triangles(Path(meta["stl_path"]))
        if use_heightgrid_stl:
            span_mm = float(meta.get("exit_clear_ap_mm", meta["clear_ap_mm"]))
            h, axis = _exit_surface_from_tris(tri_v, span_mm, 512)
            tr = trace_heightgrid(h, axis, meta, n_rays=n_rays, pinhole_mm=pinhole_mm, ior_override=ior_override, seed=seed)
            source_tag = "legacy STL rebuilt height grid"
        else:
            tr = trace_mesh_exact(tri_v, tri_n, meta, n_rays=n_rays, pinhole_mm=pinhole_mm, ior_override=ior_override, seed=seed)
            source_tag = f"STL flat mesh ({len(tri_v):,} tris)"
    else:
        raise FileNotFoundError("Manifest references neither a valid obj_path nor stl_path.")

    fallback_lum = None if (surf is not None and "target_lum" in surf) else _load_fallback_target_for_legacy(meta, mpath)
    metrics = evaluate_optical_gates(tr, meta, surf=surf, target_lum=fallback_lum)

    mask = None
    if use_color_mask and meta.get("colormask_path") and Path(meta["colormask_path"]).is_file():
        mask = np.asarray(Image.open(meta["colormask_path"]).convert("RGB"), dtype=np.float64) / 255.0

    img_lin = rasterize_trace_image(tr, meta, img_res=img_res, mask=mask, view=view)
    return tr, metrics, img_lin, source_tag


def run_chromatic_dispersion_check(mpath: Path, meta: dict, n_rays: int, img_res: int, view: str, out_path: Path):
    """Trace 450 nm (B), 520 nm (G), 638 nm (R) through a single PMMA lens to quantify chromatic fringing."""
    print("\n=== Single-Lens RGB Laser Chromatic Dispersion Check (PMMA nd=1.492659, vd=57.98) ===")
    if meta.get("obj_path") and Path(meta["obj_path"]).is_file():
        tri_v, tri_n = read_obj_triangles(Path(meta["obj_path"]))
    else:
        tri_v, tri_n = read_stl_triangles(Path(meta["stl_path"]))

    traces = {}
    img_rgb = np.zeros((img_res, img_res, 3), dtype=np.float64)
    for c_idx, ch in enumerate(["R", "G", "B"]):
        wl = RGB_LASER_WAVELENGTHS_NM[ch]
        n_wl = pmma_ior(wl)
        tr = trace_mesh_exact(tri_v, tri_n, meta, n_rays=n_rays, pinhole_mm=0.0, ior_override=n_wl, stratified=True, seed=1)
        traces[ch] = tr
        ch_img = rasterize_trace_image(tr, meta, img_res=img_res, mask=None, view=view)
        img_rgb[..., c_idx] = ch_img[..., 0]
        print(f"  {ch} ({wl:.0f} nm): n = {n_wl:.5f} | TIR = {tr['tir_rate']*100:.3f}%")

    # Compute exact R vs B ray separation for matched rays (same seed + stratified grid!)
    m_len = min(len(traces["R"]["u"]), len(traces["B"]["u"]))
    if len(traces["R"]["u"]) == len(traces["B"]["u"]):
        sep = np.hypot(traces["R"]["u"] - traces["B"]["u"], traces["R"]["v"] - traces["B"]["v"])
        print(
            f"  Red (638 nm) vs Blue (450 nm) chromatic separation: "
            f"median = {np.median(sep):.3f} mm | p95 = {np.percentile(sep, 95):.3f} mm | max = {np.max(sep):.3f} mm"
        )
    save_linear_png(img_rgb, out_path)
    print(f"  Wrote single-lens chromatic fringing preview: {out_path}")


def run_rgb_laser_manifest(mpath: Path, rgb_meta: dict, args) -> bool:
    """Trace and verify a 3-lens RGB laser system (*_rgb_scene.json)."""
    print(f"\n=== 3-Lens RGB Laser System Verification: {rgb_meta['stem']} ===")
    channels = rgb_meta["channels"]
    img_rgb = np.zeros((args.res, args.res, 3), dtype=np.float64)
    all_ok = True

    for c_idx, ch in enumerate(["R", "G", "B"]):
        if ch not in channels:
            continue
        ch_info = channels[ch]
        ch_manifest = Path(ch_info["scene_json"])
        ch_meta = json.loads(ch_manifest.read_text(encoding="utf-8"))
        wl = float(ch_info["wavelength_nm"])
        pwr = float(ch_info["relative_power"])
        tr, metrics, ch_img, tag = trace_single_manifest(
            ch_manifest,
            ch_meta,
            n_rays=args.rays,
            img_res=args.res,
            pinhole_mm=args.pinhole_mm,
            use_color_mask=False,
            view=args.view,
            ior_override=None,
            tool_radius_mm=args.tool_radius_mm,
            seed=10 + c_idx,
        )
        print_scorecard(f"{ch} channel ({wl:.0f} nm, n={ch_meta['ior']:.5f}, power={pwr:.3f}) [{tag}]", metrics)
        if not metrics.get("all_pass", False):
            all_ok = False
        # Weight each laser channel by its exact prescribed radiant power!
        img_rgb[..., c_idx] = ch_img[..., 0] * pwr

    out = Path(args.out) if args.out else mpath.with_name(f"{rgb_meta['stem']}_rgb_trace.png")
    save_linear_png(img_rgb, out)
    print(f"\n  Combined 3-lens RGB laser caustic written to: {out}")
    print(f"  Overall 3-Lens RGB Verification: {'PASS' if all_ok else 'FAIL'}")
    return all_ok


def run_rgb_sectors_manifest(mpath: Path, rgb_meta: dict, args) -> bool:
    """Trace and verify a unified single-disk 3-sector partitioned RGB lens (*_rgb_sectors_scene.json)."""
    print(f"\n=== Unified Single-Disk 3-Sector RGB Verification: {rgb_meta['stem']} ===")
    obj_path = Path(rgb_meta["obj_path"])
    tri_v, tri_n = read_obj_triangles(obj_path)
    tag = f"unified 3-sector OBJ ({len(tri_v):,} tris)"
    spoke_margin_mm = float(rgb_meta.get("spoke_margin_mm", 0.5))
    channels = rgb_meta["channels"]
    img_rgb = np.zeros((args.res, args.res, 3), dtype=np.float64)
    all_ok = True

    for c_idx, ch in enumerate(["R", "G", "B"]):
        if ch not in channels:
            continue
        ch_info = channels[ch]
        wl = float(ch_info["wavelength_nm"])
        n_wl = float(ch_info["ior"])
        pwr = float(ch_info["relative_power"])
        sec_ang = tuple(ch_info["sector_angles_deg"])
        ch_meta = {
            **rgb_meta,
            "ior": n_wl,
            "wavelength_nm": wl,
        }
        surf = None
        if ch_info.get("surface_npz") and Path(ch_info["surface_npz"]).is_file():
            surf = dict(np.load(ch_info["surface_npz"]))
        tr = trace_mesh_exact(
            tri_v,
            tri_n,
            ch_meta,
            n_rays=max(args.rays, 6_000_000),
            pinhole_mm=args.pinhole_mm,
            ior_override=n_wl,
            stratified=True,
            seed=20 + c_idx,
            sector_angles_deg=sec_ang,
            spoke_margin_mm=spoke_margin_mm,
        )
        metrics = evaluate_optical_gates(tr, ch_meta, surf=surf)
        print_scorecard(
            f"{ch} sector [{sec_ang[0]:.0f}..{sec_ang[1]:.0f} deg, {wl:.0f} nm, n={n_wl:.5f}, pwr={pwr:.3f}] ({tag})",
            metrics,
        )
        if not metrics.get("all_pass", False):
            all_ok = False
        ch_img = rasterize_trace_image(tr, ch_meta, img_res=args.res, mask=None, view=args.view)
        img_rgb[..., c_idx] = ch_img[..., 0] * pwr

    out = Path(args.out) if args.out else mpath.with_name(f"{rgb_meta['stem']}_rgb_sectors_trace.png")
    save_linear_png(img_rgb, out)
    print(f"\n  Combined single-disk 3-sector RGB caustic written to: {out}")
    print(f"  Overall Single-Disk 3-Sector RGB Verification: {'PASS' if all_ok else 'FAIL'}")
    return all_ok


def main():
    ap = argparse.ArgumentParser(description="Exact forward ray trace & automated pass/fail verifier for caustic lenses.")
    ap.add_argument("manifest", help="*_scene.json, *_rgb_scene.json, or *_rgb_sectors_scene.json written by caustic_forge.py")
    ap.add_argument("--rays", type=int, default=3_000_000, help="Number of rays to trace (default 3M stratified)")
    ap.add_argument("--res", type=int, default=512, help="Output PNG screen resolution")
    ap.add_argument("--pinhole-mm", type=float, default=0.0, help="Circular pinhole / diffuser diameter in mm (0 = point source)")
    ap.add_argument("--color", action="store_true", help="Tint rays by the OTM colour mask")
    ap.add_argument("--view", choices=["front", "rear"], default="front", help="Screen viewer side (front = lens side, matches Blender)")
    ap.add_argument("--legacy-grid", action="store_true", help="Force legacy STL height-grid reconstruction")
    ap.add_argument("--ior-shift", type=float, default=0.0, help="Test refractive index shift delta_n (e.g. 0.006)")
    ap.add_argument("--tool-radius-mm", type=float, default=0.0, help="Trace STS diamond-tool-filleted surface (e.g. 0.5 mm)")
    ap.add_argument("--chromatic-check", action="store_true", help="Quantify single-lens RGB dispersion at 450/520/638 nm")
    ap.add_argument("--check", "--verify", dest="check", action="store_true", help="Exit with code 1 if any of the 3 optical gates fail")
    ap.add_argument("--out", default=None, help="Output PNG path")
    args = ap.parse_args()

    t0 = time.perf_counter()
    mpath = Path(args.manifest).resolve()
    meta = json.loads(mpath.read_text(encoding="utf-8"))

    if meta.get("mode") == "rgb_lasers":
        ok = run_rgb_laser_manifest(mpath, meta, args)
        if args.check and not ok:
            sys.exit(1)
        return

    if meta.get("mode") == "rgb_sectors":
        ok = run_rgb_sectors_manifest(mpath, meta, args)
        if args.check and not ok:
            sys.exit(1)
        return

    ior_test = (float(meta["ior"]) + args.ior_shift) if abs(args.ior_shift) > 0 else None
    tr, metrics, img_lin, source_tag = trace_single_manifest(
        mpath,
        meta,
        n_rays=args.rays,
        img_res=args.res,
        pinhole_mm=args.pinhole_mm,
        use_color_mask=args.color,
        view=args.view,
        use_heightgrid_stl=args.legacy_grid,
        ior_override=ior_test,
        tool_radius_mm=args.tool_radius_mm,
    )
    out = Path(args.out) if args.out else mpath.with_name(f"{meta['stem']}_trace.png")
    save_linear_png(img_lin, out)
    print(f"Traced {tr['n_rays']:,} rays via {source_tag} in {time.perf_counter() - t0:.2f}s -> {out.name}")
    print_scorecard(f"{meta['stem']} ({source_tag})", metrics)

    if args.chromatic_check:
        chr_out = mpath.with_name(f"{meta['stem']}_chromatic_fringing.png")
        run_chromatic_dispersion_check(mpath, meta, args.rays, args.res, args.view, chr_out)

    if args.check and not metrics.get("all_pass", False):
        sys.exit(1)


if __name__ == "__main__":
    main()
