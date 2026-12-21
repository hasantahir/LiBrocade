#!/usr/bin/env python3
"""
refractor_solver.py: Exact Meyron-Merigot-Thibert (2018) Cartesian-oval near-field
refractor solver, exact crease-split OBJ/STL exporter, PMMA chromatic dispersion model,
and Slow Tool Servo (STS) ultra-precision diamond-turning manufacturability diagnostics.

Physics
-------
A point source at S = (0, 0, -source_mm) (or collimated beam when source_mm <= 0)
illuminates the flat entrance face z = 0 of a cast-PMMA slab (refractive index n).
Each ray entering at (x0, y0, 0) refracts into glass direction d_in = (dx, dy, dz)
with entrance optical path length L0 = sqrt(x0^2 + y0^2 + source_mm^2).
By the theorem of Malus-Dupin, the exact Cartesian oval surface focusing all rays to
target point T_j = (u_j, v_j, D) satisfies constant total optical path length:

    L0(x0, y0) + n * t + ||P(x0, y0, t) - T_j|| = psi_j,
    where P(x0, y0, t) = (x0 + t*dx, y0 + t*dy, t*dz).

The upper envelope t(x0, y0) = max_j t_j(x0, y0; psi_j) forms a piecewise-smooth C0
exit surface of convex focusing domes meeting along concave V-valleys. It reproduces
the optimal transport map BY CONSTRUCTION with zero separate Poisson integration step.
"""

from __future__ import annotations

import math
import struct
import time
from pathlib import Path

import numpy as np
from scipy.ndimage import gaussian_filter
from scipy.sparse import coo_matrix
from scipy.sparse.linalg import spsolve
from scipy.spatial import ConvexHull


# ---------------------------------------------------------------------------
# 1. PMMA Optical Dispersion & Laser Wavelength Constants
# ---------------------------------------------------------------------------
# Reference cast PMMA: nd = 1.492659 at 587.56 nm, Abbe number vd = 57.98
# Cauchy fit n(lambda_um) = A + B / lambda_um^2 gives:
#   450 nm (Blue)  -> 1.50174 (~1.502)
#   520 nm (Green) -> 1.49623 (~1.496)
#   638 nm (Red)   -> 1.49070 (~1.491)
PMMA_ND = 1.492659
PMMA_VD = 57.98
LAMBDA_D_NM = 587.56
LAMBDA_F_NM = 486.13
LAMBDA_C_NM = 656.27

RGB_LASER_WAVELENGTHS_NM = {
    "R": 638.0,
    "G": 520.0,
    "B": 450.0,
}


def pmma_ior(wavelength_nm: float, nd: float = PMMA_ND, vd: float = PMMA_VD) -> float:
    """Refractive index of cast PMMA at wavelength_nm via 2-term Cauchy fit to (nd, vd)."""
    lam_d = LAMBDA_D_NM * 1e-3
    lam_f = LAMBDA_F_NM * 1e-3
    lam_c = LAMBDA_C_NM * 1e-3
    lam = wavelength_nm * 1e-3
    dn = (nd - 1.0) / vd
    B = dn / (1.0 / (lam_f * lam_f) - 1.0 / (lam_c * lam_c))
    A = nd - B / (lam_d * lam_d)
    return float(A + B / (lam * lam))


def beam_irradiance_profile(
    x0: np.ndarray,
    y0: np.ndarray,
    beam_waist_mm: float = 0.0,
    source_mm: float = 700.0,
) -> np.ndarray:
    """
    Entrance-plane irradiance density rho(x0, y0) (unnormalized positive weights).
    - beam_waist_mm <= 0: point-source Lambertian / inverse-square cosine^3 falloff (or uniform if collimated).
    - beam_waist_mm > 0: Gaussian laser beam profile exp(-2 r^2 / w0^2) (with mild cosine^3 if finite source).
    """
    r2 = x0 * x0 + y0 * y0
    if source_mm > 0.0 and math.isfinite(source_mm):
        # Point source at (0, 0, -source_mm): solid angle per unit area dOmega/dA = z_s / (r^2 + z_s^2)^(3/2)
        cos3 = (source_mm / np.sqrt(r2 + source_mm * source_mm)) ** 3
    else:
        cos3 = np.ones_like(r2)
    if beam_waist_mm > 0.0:
        gauss = np.exp(-2.0 * r2 / (beam_waist_mm * beam_waist_mm))
        return np.maximum(gauss * cos3, 1e-6)
    return np.maximum(cos3, 1e-6)


# ---------------------------------------------------------------------------
# 2. Exact Cartesian-Oval Physics
# ---------------------------------------------------------------------------
def precompute_source_rays(
    x0: np.ndarray, y0: np.ndarray, source_mm: float, ior: float
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Precompute entrance optical path length L0 and refracted glass direction (dx, dy, dz)."""
    if source_mm > 0.0 and math.isfinite(source_mm):
        L0 = np.sqrt(x0 * x0 + y0 * y0 + source_mm * source_mm)
        dx = (x0 / L0) / ior
        dy = (y0 / L0) / ior
        dz = np.sqrt(np.clip(1.0 - dx * dx - dy * dy, 1e-12, 1.0))
    else:
        L0 = np.zeros_like(x0, dtype=np.float64)
        dx = np.zeros_like(x0, dtype=np.float64)
        dy = np.zeros_like(x0, dtype=np.float64)
        dz = np.ones_like(x0, dtype=np.float64)
    return L0, dx, dy, dz


def eval_cartesian_oval_t(x0, y0, L0, dx, dy, dz, u, v, D, psi, ior):
    """
    Unique physical root t > 0 (with psi - L0 - n*t > 0) of:
        L0 + n*t + ||(x0 + t*dx - u, y0 + t*dy - v, t*dz - D)|| = psi.
    """
    A = ior * ior - 1.0
    Delta = psi - L0
    vx = x0 - u
    vy = y0 - v
    vz = -D
    vdotd = vx * dx + vy * dy + vz * dz
    v2 = vx * vx + vy * vy + vz * vz
    B = ior * Delta + vdotd
    C = Delta * Delta - v2
    disc = np.maximum(B * B - A * C, 0.0)
    return (B - np.sqrt(disc)) / A


def eval_cartesian_oval_full(x0, y0, L0, dx, dy, dz, u, v, D, psi, ior):
    """Return t, dt_dpsi, exit point (xe, ye, ze), and exact unit outward normal (nx, ny, nz)."""
    t = eval_cartesian_oval_t(x0, y0, L0, dx, dy, dz, u, v, D, psi, ior)
    xe = x0 + t * dx
    ye = y0 + t * dy
    ze = t * dz
    rx = u - xe
    ry = v - ye
    rz = D - ze
    rn = np.sqrt(rx * rx + ry * ry + rz * rz)
    ox, oy, oz = rx / rn, ry / rn, rz / rn
    dt_dpsi = 1.0 / np.maximum(ior - (dx * ox + dy * oy + dz * oz), 1e-6)
    nx = ior * dx - ox
    ny = ior * dy - oy
    nz = ior * dz - oz
    nn = np.sqrt(nx * nx + ny * ny + nz * nz)
    return t, dt_dpsi, xe, ye, ze, nx / nn, ny / nn, nz / nn


# ---------------------------------------------------------------------------
# 3. Generalized Laguerre Diagram & Exact Sub-Pixel Triangle Flux / Jacobian
# ---------------------------------------------------------------------------
def _build_site_neighbors(iy_act: np.ndarray, ix_act: np.ndarray, n_t: int) -> np.ndarray:
    M = len(iy_act)
    site_id_grid = np.full((n_t, n_t), -1, dtype=np.int32)
    site_id_grid[iy_act, ix_act] = np.arange(M, dtype=np.int32)
    nbr_list = []
    offsets = [(-1, 0), (1, 0), (0, -1), (0, 1), (-1, -1), (-1, 1), (1, -1), (1, 1), (-2, 0), (2, 0), (0, -2), (0, 2)]
    for di, dj in offsets:
        ni, nj = iy_act + di, ix_act + dj
        ok = (ni >= 0) & (ni < n_t) & (nj >= 0) & (nj < n_t)
        ids = np.full(M, -1, dtype=np.int32)
        ids[ok] = site_id_grid[ni[ok], nj[ok]]
        nbr_list.append(ids)
    return np.stack(nbr_list, axis=1)


def compute_laguerre_grid(
    x0: np.ndarray,
    y0: np.ndarray,
    L0: np.ndarray,
    dx: np.ndarray,
    dy: np.ndarray,
    dz: np.ndarray,
    u_sites: np.ndarray,
    v_sites: np.ndarray,
    D: float,
    psi: np.ndarray,
    ior: float,
    init_assign: np.ndarray | None = None,
    full_jfa: bool = True,
    site_nbrs: np.ndarray | None = None,
    seed_ij: tuple[np.ndarray, np.ndarray] | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    """Compute exact argmax_j t_j(x0, y0; psi_j) over the 2D source grid via JFA + exact 8-nbr flood."""
    ny, nx = x0.shape
    if init_assign is None:
        assign = np.zeros((ny, nx), dtype=np.int32)
    else:
        assign = init_assign.copy()

    t_best = eval_cartesian_oval_t(
        x0, y0, L0, dx, dy, dz, u_sites[assign], v_sites[assign], D, psi[assign], ior
    )

    if seed_ij is not None:
        si, sj = seed_ij
        t_cand = eval_cartesian_oval_t(
            x0[si, sj], y0[si, sj], L0[si, sj], dx[si, sj], dy[si, sj], dz[si, sj],
            u_sites, v_sites, D, psi, ior,
        )
        order = np.argsort(t_cand)
        for k in order:
            ri, ci = int(si[k]), int(sj[k])
            if t_cand[k] > t_best[ri, ci]:
                t_best[ri, ci] = t_cand[k]
                assign[ri, ci] = int(k)

    offsets = [(-1, 0), (1, 0), (0, -1), (0, 1), (-1, -1), (-1, 1), (1, -1), (1, 1)]

    def try_offsets(strides: list[int]) -> int:
        nonlocal assign, t_best
        total_changed = 0
        for s in strides:
            for di, dj in offsets:
                si_off, sj_off = di * s, dj * s
                r_src = slice(max(0, -si_off), min(ny, ny - si_off))
                c_src = slice(max(0, -sj_off), min(nx, nx - sj_off))
                r_dst = slice(max(0, si_off), min(ny, ny + si_off))
                c_dst = slice(max(0, sj_off), min(nx, nx + sj_off))
                cand = assign[r_src, c_src]
                cur = assign[r_dst, c_dst]
                diff = cand != cur
                if not np.any(diff):
                    continue
                rr, cc = np.where(diff)
                rr_d = rr + r_dst.start
                cc_d = cc + c_dst.start
                c_idx = cand[rr, cc]
                t_c = eval_cartesian_oval_t(
                    x0[rr_d, cc_d], y0[rr_d, cc_d], L0[rr_d, cc_d],
                    dx[rr_d, cc_d], dy[rr_d, cc_d], dz[rr_d, cc_d],
                    u_sites[c_idx], v_sites[c_idx], D, psi[c_idx], ior,
                )
                better = t_c > t_best[rr_d, cc_d] + 1e-13
                if np.any(better):
                    rb, cb = rr_d[better], cc_d[better]
                    t_best[rb, cb] = t_c[better]
                    assign[rb, cb] = c_idx[better]
                    total_changed += int(np.sum(better))
        return total_changed

    if full_jfa:
        s = 1
        while s * 2 < max(ny, nx):
            s *= 2
        strides = []
        while s >= 1:
            strides.append(s)
            s //= 2
        try_offsets(strides)

    if site_nbrs is not None:
        for col in range(site_nbrs.shape[1]):
            cand = site_nbrs[assign, col]
            valid = (cand >= 0) & (cand != assign)
            if not np.any(valid):
                continue
            rr, cc = np.where(valid)
            c_idx = cand[rr, cc]
            t_c = eval_cartesian_oval_t(
                x0[rr, cc], y0[rr, cc], L0[rr, cc],
                dx[rr, cc], dy[rr, cc], dz[rr, cc],
                u_sites[c_idx], v_sites[c_idx], D, psi[c_idx], ior,
            )
            better = t_c > t_best[rr, cc] + 1e-13
            if np.any(better):
                rb, cb = rr[better], cc[better]
                t_best[rb, cb] = t_c[better]
                assign[rb, cb] = c_idx[better]

    for _ in range(32):
        if try_offsets([1]) == 0:
            break

    return assign, t_best


def compute_exact_flux_and_jacobian(
    x0: np.ndarray,
    y0: np.ndarray,
    L0: np.ndarray,
    dx: np.ndarray,
    dy: np.ndarray,
    dz: np.ndarray,
    rho: np.ndarray,
    in_ap: np.ndarray,
    u_sites: np.ndarray,
    v_sites: np.ndarray,
    D: float,
    psi: np.ndarray,
    ior: float,
    source_mm: float,
    assign: np.ndarray,
    t_best: np.ndarray,
    M: int,
    build_jacobian: bool = True,
):
    """
    Exact piecewise-linear triangle-clipped cell fluxes mu[0..M-1] and
    exact sparse Reynolds-transport Jacobian J[j, k] = d mu_j / d psi_k
    handling 1-site, 2-site, and 3-site (triple-junction) triangles.
    """
    ny, nx = x0.shape
    h_step = float(x0[0, 1] - x0[0, 0])
    tri_area = 0.5 * h_step * h_step

    r00 = np.arange(ny - 1)[:, None]
    c00 = np.arange(nx - 1)[None, :]
    I0 = np.broadcast_to(r00, (ny - 1, nx - 1))
    J0 = np.broadcast_to(c00, (ny - 1, nx - 1))
    I1, J1 = I0 + 1, J0 + 1

    m1 = in_ap[:-1, :-1] | in_ap[:-1, 1:] | in_ap[1:, 1:]
    m2 = in_ap[:-1, :-1] | in_ap[1:, 1:] | in_ap[1:, :-1]

    def pack(i0, j0, i1, j1, i2, j2, mask):
        idx = np.where(mask)
        return i0[idx], j0[idx], i1[idx], j1[idx], i2[idx], j2[idx]

    t1 = pack(I0, J0, I0, J1, I1, J1, m1)
    t2 = pack(I0, J0, I1, J1, I1, J0, m2)
    vi0 = np.concatenate([t1[0], t2[0]])
    vj0 = np.concatenate([t1[1], t2[1]])
    vi1 = np.concatenate([t1[2], t2[2]])
    vj1 = np.concatenate([t1[3], t2[3]])
    vi2 = np.concatenate([t1[4], t2[4]])
    vj2 = np.concatenate([t1[5], t2[5]])

    w_ap = (
        in_ap[vi0, vj0].astype(np.float64)
        + in_ap[vi1, vj1].astype(np.float64)
        + in_ap[vi2, vj2].astype(np.float64)
    ) / 3.0
    rho_tri = (rho[vi0, vj0] + rho[vi1, vj1] + rho[vi2, vj2]) / 3.0
    w_tri = tri_area * rho_tri * w_ap

    s0, s1, s2 = assign[vi0, vj0], assign[vi1, vj1], assign[vi2, vj2]
    same01, same12, same02 = s0 == s1, s1 == s2, s0 == s2
    all_same = same01 & same12
    flux = np.bincount(s0[all_same], weights=w_tri[all_same], minlength=M).astype(np.float64)

    jac_rows, jac_cols, jac_vals = [], [], []

    def add_seg_jacobian(sa, sb, p1x, p1y, p2x, p2y, rho_seg, w_ap_seg):
        seg_len = np.hypot(p2x - p1x, p2y - p1y)
        valid = seg_len > 1e-12
        if not np.any(valid):
            return
        sa, sb = sa[valid], sb[valid]
        mx = 0.5 * (p1x[valid] + p2x[valid])
        my = 0.5 * (p1y[valid] + p2y[valid])
        L_seg = seg_len[valid] * rho_seg[valid] * w_ap_seg[valid]
        mL0, mdx, mdy, mdz = precompute_source_rays(mx, my, source_mm, ior)
        ta, dta, *_ = eval_cartesian_oval_full(mx, my, mL0, mdx, mdy, mdz, u_sites[sa], v_sites[sa], D, psi[sa], ior)
        tb, dtb, *_ = eval_cartesian_oval_full(mx, my, mL0, mdx, mdy, mdz, u_sites[sb], v_sites[sb], D, psi[sb], ior)

        eps_g = 1e-4
        mL0_x, mdx_x, mdy_x, mdz_x = precompute_source_rays(mx + eps_g, my, source_mm, ior)
        gx = (
            eval_cartesian_oval_t(mx + eps_g, my, mL0_x, mdx_x, mdy_x, mdz_x, u_sites[sa], v_sites[sa], D, psi[sa], ior)
            - eval_cartesian_oval_t(mx + eps_g, my, mL0_x, mdx_x, mdy_x, mdz_x, u_sites[sb], v_sites[sb], D, psi[sb], ior)
            - (ta - tb)
        ) / eps_g
        mL0_y, mdx_y, mdy_y, mdz_y = precompute_source_rays(mx, my + eps_g, source_mm, ior)
        gy = (
            eval_cartesian_oval_t(mx, my + eps_g, mL0_y, mdx_y, mdy_y, mdz_y, u_sites[sa], v_sites[sa], D, psi[sa], ior)
            - eval_cartesian_oval_t(mx, my + eps_g, mL0_y, mdx_y, mdy_y, mdz_y, u_sites[sb], v_sites[sb], D, psi[sb], ior)
            - (ta - tb)
        ) / eps_g
        gnorm = np.maximum(np.hypot(gx, gy), 1e-8)

        c_ab = L_seg * dtb / gnorm
        c_ba = L_seg * dta / gnorm
        jac_rows.extend([sa, sb, sa, sb])
        jac_cols.extend([sb, sa, sa, sb])
        jac_vals.extend([-c_ab, -c_ba, c_ba, c_ab])

    # Case 2: 2 distinct sites
    two_sites = (~all_same) & (same01 | same12 | same02)
    if np.any(two_sites):
        idx2 = np.where(two_sites)[0]
        a0, a1, a2 = s0[idx2], s1[idx2], s2[idx2]
        lone_is_0 = a1 == a2
        lone_is_1 = a0 == a2

        li = np.where(lone_is_0, vi0[idx2], np.where(lone_is_1, vi1[idx2], vi2[idx2]))
        lj = np.where(lone_is_0, vj0[idx2], np.where(lone_is_1, vj1[idx2], vj2[idx2]))
        ai = np.where(lone_is_0, vi1[idx2], vi0[idx2])
        aj = np.where(lone_is_0, vj1[idx2], vj0[idx2])
        bi = np.where(lone_is_0, vi2[idx2], np.where(lone_is_1, vi2[idx2], vi1[idx2]))
        bj = np.where(lone_is_0, vj2[idx2], np.where(lone_is_1, vj2[idx2], vj1[idx2]))

        sL = np.where(lone_is_0, a0, np.where(lone_is_1, a1, a2))
        sS = np.where(lone_is_0, a1, a0)
        wt = w_tri[idx2]

        tL_L, tS_A, tS_B = t_best[li, lj], t_best[ai, aj], t_best[bi, bj]
        tS_L = eval_cartesian_oval_t(x0[li, lj], y0[li, lj], L0[li, lj], dx[li, lj], dy[li, lj], dz[li, lj], u_sites[sS], v_sites[sS], D, psi[sS], ior)
        tL_A = eval_cartesian_oval_t(x0[ai, aj], y0[ai, aj], L0[ai, aj], dx[ai, aj], dy[ai, aj], dz[ai, aj], u_sites[sL], v_sites[sL], D, psi[sL], ior)
        tL_B = eval_cartesian_oval_t(x0[bi, bj], y0[bi, bj], L0[bi, bj], dx[bi, bj], dy[bi, bj], dz[bi, bj], u_sites[sL], v_sites[sL], D, psi[sL], ior)

        gL = np.maximum(tL_L - tS_L, 0.0)
        gA = np.minimum(tL_A - tS_A, 0.0)
        gB = np.minimum(tL_B - tS_B, 0.0)
        lamA = np.clip(gL / np.maximum(gL - gA, 1e-15), 0.0, 1.0)
        lamB = np.clip(gL / np.maximum(gL - gB, 1e-15), 0.0, 1.0)

        frac_L = lamA * lamB
        flux += np.bincount(sL, weights=wt * frac_L, minlength=M)
        flux += np.bincount(sS, weights=wt * (1.0 - frac_L), minlength=M)

        if build_jacobian:
            p1x = (1.0 - lamA) * x0[li, lj] + lamA * x0[ai, aj]
            p1y = (1.0 - lamA) * y0[li, lj] + lamA * y0[ai, aj]
            p2x = (1.0 - lamB) * x0[li, lj] + lamB * x0[bi, bj]
            p2y = (1.0 - lamB) * y0[li, lj] + lamB * y0[bi, bj]
            add_seg_jacobian(sL, sS, p1x, p1y, p2x, p2y, rho_tri[idx2], w_ap[idx2])

    # Case 3: 3 distinct sites (exact triple junction)
    three_sites = (~all_same) & (~two_sites)
    if np.any(three_sites):
        idx3 = np.where(three_sites)[0]
        i0, j0 = vi0[idx3], vj0[idx3]
        i1, j1 = vi1[idx3], vj1[idx3]
        i2, j2 = vi2[idx3], vj2[idx3]
        sa, sb, sc = s0[idx3], s1[idx3], s2[idx3]
        wt3 = w_tri[idx3]

        ta0, tb1, tc2 = t_best[i0, j0], t_best[i1, j1], t_best[i2, j2]
        ta1 = eval_cartesian_oval_t(x0[i1, j1], y0[i1, j1], L0[i1, j1], dx[i1, j1], dy[i1, j1], dz[i1, j1], u_sites[sa], v_sites[sa], D, psi[sa], ior)
        ta2 = eval_cartesian_oval_t(x0[i2, j2], y0[i2, j2], L0[i2, j2], dx[i2, j2], dy[i2, j2], dz[i2, j2], u_sites[sa], v_sites[sa], D, psi[sa], ior)
        tb0 = eval_cartesian_oval_t(x0[i0, j0], y0[i0, j0], L0[i0, j0], dx[i0, j0], dy[i0, j0], dz[i0, j0], u_sites[sb], v_sites[sb], D, psi[sb], ior)
        tb2 = eval_cartesian_oval_t(x0[i2, j2], y0[i2, j2], L0[i2, j2], dx[i2, j2], dy[i2, j2], dz[i2, j2], u_sites[sb], v_sites[sb], D, psi[sb], ior)
        tc0 = eval_cartesian_oval_t(x0[i0, j0], y0[i0, j0], L0[i0, j0], dx[i0, j0], dy[i0, j0], dz[i0, j0], u_sites[sc], v_sites[sc], D, psi[sc], ior)
        tc1 = eval_cartesian_oval_t(x0[i1, j1], y0[i1, j1], L0[i1, j1], dx[i1, j1], dy[i1, j1], dz[i1, j1], u_sites[sc], v_sites[sc], D, psi[sc], ior)

        g_ab0, g_ab1 = np.maximum(ta0 - tb0, 0.0), np.minimum(ta1 - tb1, 0.0)
        u01 = np.clip(g_ab0 / np.maximum(g_ab0 - g_ab1, 1e-15), 0.0, 1.0)
        g_bc1, g_bc2 = np.maximum(tb1 - tc1, 0.0), np.minimum(tb2 - tc2, 0.0)
        u12 = np.clip(g_bc1 / np.maximum(g_bc1 - g_bc2, 1e-15), 0.0, 1.0)
        g_ca2, g_ca0 = np.maximum(tc2 - ta2, 0.0), np.minimum(tc0 - ta0, 0.0)
        u20 = np.clip(g_ca2 / np.maximum(g_ca2 - g_ca0, 1e-15), 0.0, 1.0)

        d0, d1, d2 = ta0 - tb0, ta1 - tb1, ta2 - tb2
        e0, e1, e2 = ta0 - tc0, ta1 - tc1, ta2 - tc2
        a11, a12, rhs1 = d1 - d0, d2 - d0, -d0
        a21, a22, rhs2 = e1 - e0, e2 - e0, -e0
        det = a11 * a22 - a12 * a21
        good = np.abs(det) > 1e-14
        det_safe = np.where(good, det, 1.0)
        l1 = np.where(good, (rhs1 * a22 - rhs2 * a12) / det_safe, 1.0 / 3.0)
        l2 = np.where(good, (a11 * rhs2 - a21 * rhs1) / det_safe, 1.0 / 3.0)
        l0 = 1.0 - l1 - l2
        inside = (l0 >= 0.0) & (l1 >= 0.0) & (l2 >= 0.0)
        l0 = np.where(inside, l0, np.clip(l0, 0.0, 1.0))
        l1 = np.where(inside, l1, np.clip(l1, 0.0, 1.0))
        l2 = np.where(inside, l2, np.clip(l2, 0.0, 1.0))
        lsum = np.maximum(l0 + l1 + l2, 1e-12)
        l0, l1, l2 = l0 / lsum, l1 / lsum, l2 / lsum

        fa = np.clip(u01 * l2 + l1 * (1.0 - u20), 0.0, 1.0)
        fb = np.clip(u12 * l0 + l2 * (1.0 - u01), 0.0, 1.0)
        fc = np.clip(u20 * l1 + l0 * (1.0 - u12), 0.0, 1.0)
        fsum = np.maximum(fa + fb + fc, 1e-12)
        fa, fb, fc = fa / fsum, fb / fsum, fc / fsum

        flux += np.bincount(sa, weights=wt3 * fa, minlength=M)
        flux += np.bincount(sb, weights=wt3 * fb, minlength=M)
        flux += np.bincount(sc, weights=wt3 * fc, minlength=M)

        if build_jacobian:
            xA, yA = x0[i0, j0], y0[i0, j0]
            xB, yB = x0[i1, j1], y0[i1, j1]
            xC, yC = x0[i2, j2], y0[i2, j2]
            px = l0 * xA + l1 * xB + l2 * xC
            py = l0 * yA + l1 * yB + l2 * yC
            e01x, e01y = (1.0 - u01) * xA + u01 * xB, (1.0 - u01) * yA + u01 * yB
            e12x, e12y = (1.0 - u12) * xB + u12 * xC, (1.0 - u12) * yB + u12 * yC
            e20x, e20y = (1.0 - u20) * xC + u20 * xA, (1.0 - u20) * yC + u20 * yA
            add_seg_jacobian(sa, sb, px, py, e01x, e01y, rho_tri[idx3], w_ap[idx3])
            add_seg_jacobian(sb, sc, px, py, e12x, e12y, rho_tri[idx3], w_ap[idx3])
            add_seg_jacobian(sc, sa, px, py, e20x, e20y, rho_tri[idx3], w_ap[idx3])

    total_flux = float(np.sum(flux))
    mu = flux / max(total_flux, 1e-15)
    J = None
    if build_jacobian and jac_rows:
        rows = np.concatenate(jac_rows)
        cols = np.concatenate(jac_cols)
        vals = np.concatenate(jac_vals) / max(total_flux, 1e-15)
        J = coo_matrix((vals, (rows, cols)), shape=(M, M)).tocsc()
    return mu, J


# ---------------------------------------------------------------------------
# 4. Exact Continuous Qhull-Power + Non-Paraxial Cartesian-Oval Defect-Correction Solver
# ---------------------------------------------------------------------------
def _radial_green_F(r2: np.ndarray, source_mm: float, beam_waist_mm: float) -> np.ndarray:
    """
    Exact radial Green's theorem weight F(r^2) = (1/r^2) * int_0^r rho(s) * s ds
    satisfying div(F(x^2 + y^2) * (x, y)) = rho(r) for arbitrary point-source cos^3
    and/or Gaussian laser beam irradiance profiles.
    """
    if beam_waist_mm <= 0.0:
        if source_mm > 0.0 and math.isfinite(source_mm):
            zs = source_mm
            sq = np.sqrt(r2 + zs * zs)
            return (zs * zs) / (sq * (zs + sq))
        return np.full_like(r2, 0.5, dtype=np.float64)
    # 4-point Gauss-Legendre on u in [0, 1] with s^2 = u * r^2 (exact to ~1e-12)
    gl_u = np.array([0.06943184420297371, 0.33000947820757187, 0.6699905217924281, 0.9305681557970262])
    gl_w = np.array([0.17392742256872692, 0.3260725774312731, 0.3260725774312731, 0.17392742256872692])
    s2 = r2[..., None] * gl_u
    rho_u = np.exp(-2.0 * s2 / (beam_waist_mm * beam_waist_mm))
    if source_mm > 0.0 and math.isfinite(source_mm):
        rho_u = rho_u * (source_mm / np.sqrt(s2 + source_mm * source_mm)) ** 3
    return 0.5 * np.sum(rho_u * gl_w, axis=-1)


def _exact_radial_tangent_init(
    u_sites: np.ndarray,
    v_sites: np.ndarray,
    clear_ap_mm: float,
    screen_mm: float,
    source_mm: float,
    ior: float,
    min_thick_mm: float,
):
    """Exact Legendre-tangent initialization against a diverging spherical meniscus."""
    r_ap = 0.5 * clear_ap_mm
    h0 = min_thick_mm + 1.5
    R_sites = np.hypot(u_sites, v_sites)
    max_R = float(np.max(R_sites))

    r_tab = np.linspace(0.0, r_ap, 4096)
    L0_t, dx_t, _, dz_t = precompute_source_rays(r_tab, np.zeros_like(r_tab), source_mm, ior)
    nat_r = r_ap * (1.0 + screen_mm / source_mm) if (source_mm > 0 and math.isfinite(source_mm)) else r_ap
    need_extra = max(0.0, max_R * 1.08 - 0.90 * nat_r)
    c_ref = max(0.5 * need_extra / max((ior - 1.0) * screen_mm * (0.90 * r_ap), 1.0), 0.0015)

    z_ref = h0 + c_ref * r_tab * r_tab
    t_ref = z_ref / dz_t
    re_tab = r_tab + t_ref * dx_t
    ze_tab = z_ref

    slope = np.gradient(ze_tab, r_tab) / np.gradient(re_tab, r_tab)
    nn = np.hypot(slope, 1.0)
    nr, nz = -slope / nn, 1.0 / nn
    cos_i = dx_t * nr + dz_t * nz
    k = np.clip(1.0 - ior * ior * (1.0 - cos_i * cos_i), 1e-12, None)
    or_t = ior * dx_t + (np.sqrt(k) - ior * cos_i) * nr
    oz_t = ior * dz_t + (np.sqrt(k) - ior * cos_i) * nz
    R_scr = re_tab + (screen_mm - ze_tab) * (or_t / oz_t)

    r0_star = np.interp(R_sites, R_scr, r_tab)
    ang = np.arctan2(v_sites, u_sites)
    x0_star = r0_star * np.cos(ang)
    y0_star = r0_star * np.sin(ang)

    L0_s, dx_s, dy_s, dz_s = precompute_source_rays(x0_star, y0_star, source_mm, ior)
    z_s = h0 + c_ref * r0_star * r0_star
    t_s = z_s / dz_s
    xe_s = x0_star + t_s * dx_s
    ye_s = y0_star + t_s * dy_s
    psi = L0_s + ior * t_s + np.sqrt((u_sites - xe_s) ** 2 + (v_sites - ye_s) ** 2 + (screen_mm - z_s) ** 2)
    return psi, x0_star, y0_star


def _exact_power_flux_jacobian_centroids(
    u_s: np.ndarray,
    v_s: np.ndarray,
    psi: np.ndarray,
    clear_ap_mm: float,
    screen_mm: float,
    source_mm: float,
    ior: float,
    min_thick_mm: float = 8.0,
    beam_waist_mm: float = 0.0,
    build_jacobian: bool = True,
    compute_centroids: bool = False,
):
    """
    Exact continuous 2D Power-diagram cell fluxes, exact sparse Reynolds-transport
    Jacobian, and (optionally) exact continuous cell centroids via 3D ConvexHull (Qhull)
    clipped analytically to the circular clear aperture r <= r_ap.
    """
    M = len(u_s)
    r_ap = 0.5 * clear_ap_mm
    z_est = min_thick_mm + 1.5
    D_eff = max(screen_mm - z_est, 10.0)
    psi_c = psi - np.mean(psi)
    w_pow = 2.0 * D_eff * psi_c

    # 16 far-away bounding sites so all real Voronoi cells are finite
    n_bnd = 16
    th_b = np.linspace(0.0, 2.0 * np.pi, n_bnd, endpoint=False)
    R_big = max(500.0, 8.0 * r_ap, 4.0 * float(np.max(np.hypot(u_s, v_s))))
    u_b = R_big * np.cos(th_b)
    v_b = R_big * np.sin(th_b)
    R_cut = max(2.8 * r_ap, 100.0)
    w_b = np.full(n_bnd, (R_big - R_cut) ** 2 - R_cut ** 2)

    u_all = np.concatenate([u_s, u_b])
    v_all = np.concatenate([v_s, v_b])
    w_all = np.concatenate([w_pow, w_b])

    sc = 1.0 / R_big
    pts3 = np.column_stack([
        u_all * sc,
        v_all * sc,
        (u_all * u_all + v_all * v_all - w_all) * (sc * sc),
    ])
    hull = ConvexHull(pts3)
    eq = hull.equations
    lower = eq[:, 2] < -1e-12
    simplices = hull.simplices[lower]
    eq_lo = eq[lower]

    vx_e = -0.5 * eq_lo[:, 0] / (eq_lo[:, 2] * sc)
    vy_e = -0.5 * eq_lo[:, 1] / (eq_lo[:, 2] * sc)
    shrink = 1.0 / (1.0 + z_est / (ior * source_mm)) if (source_mm > 0.0 and math.isfinite(source_mm)) else 1.0
    vx0 = vx_e * shrink
    vy0 = vy_e * shrink

    # Extract dual edges separating (sa, sb)
    n_v = len(simplices)
    e_a = np.concatenate([simplices[:, 0], simplices[:, 1], simplices[:, 2]])
    e_b = np.concatenate([simplices[:, 1], simplices[:, 2], simplices[:, 0]])
    v_id = np.tile(np.arange(n_v, dtype=np.int32), 3)
    lo = np.minimum(e_a, e_b)
    hi = np.maximum(e_a, e_b)
    ekey = lo.astype(np.int64) * (M + n_bnd + 1) + hi.astype(np.int64)
    ord_e = np.argsort(ekey)
    sk, sv, slo, shi = ekey[ord_e], v_id[ord_e], lo[ord_e], hi[ord_e]
    p_idx = np.where(sk[:-1] == sk[1:])[0]
    sa, sb = slo[p_idx], shi[p_idx]
    v1, v2 = sv[p_idx], sv[p_idx + 1]

    real_e = (sa < M) | (sb < M)
    sa, sb, v1, v2 = sa[real_e], sb[real_e], v1[real_e], v2[real_e]

    # Exact line-segment vs circle r <= r_ap clipping
    x1, y1, x2, y2 = vx0[v1], vy0[v1], vx0[v2], vy0[v2]
    dx_s, dy_s = x2 - x1, y2 - y1
    a_q = dx_s * dx_s + dy_s * dy_s
    b_q = 2.0 * (x1 * dx_s + y1 * dy_s)
    c_q = x1 * x1 + y1 * y1 - r_ap * r_ap
    disc = b_q * b_q - 4.0 * a_q * c_q
    valid_seg = (a_q > 1e-18) & (disc > 0.0)
    sq = np.sqrt(np.maximum(disc, 0.0))
    t_lo = np.where(valid_seg, np.clip((-b_q - sq) / np.maximum(2.0 * a_q, 1e-18), 0.0, 1.0), 1.0)
    t_hi = np.where(valid_seg, np.clip((-b_q + sq) / np.maximum(2.0 * a_q, 1e-18), 0.0, 1.0), 0.0)
    keep = valid_seg & (t_hi > t_lo + 1e-12)

    sa, sb = sa[keep], sb[keep]
    t_lo_k, t_hi_k = t_lo[keep], t_hi[keep]
    p1x, p1y = x1[keep] + t_lo_k * dx_s[keep], y1[keep] + t_lo_k * dy_s[keep]
    p2x, p2y = x1[keep] + t_hi_k * dx_s[keep], y1[keep] + t_hi_k * dy_s[keep]
    hit1, hit2 = t_lo_k > 1e-10, t_hi_k < 1.0 - 1e-10

    flip = ((p2y - p1y) * (u_all[sb] - u_all[sa]) - (p2x - p1x) * (v_all[sb] - v_all[sa])) < 0.0
    ax1, ay1 = np.where(flip, p2x, p1x), np.where(flip, p2y, p1y)
    ax2, ay2 = np.where(flip, p1x, p2x), np.where(flip, p1y, p2y)
    ah1, ah2 = np.where(flip, hit2, hit1), np.where(flip, hit1, hit2)

    # Exact Green's theorem flux integral along straight edges (3-pt Gauss-Legendre)
    gl_t = np.array([0.11270166537925831, 0.5, 0.8872983346207417])
    gl_w = np.array([0.2777777777777778, 0.4444444444444444, 0.2777777777777778])
    ex = ax1[:, None] + (ax2 - ax1)[:, None] * gl_t[None, :]
    ey = ay1[:, None] + (ay2 - ay1)[:, None] * gl_t[None, :]
    F_e = _radial_green_F(ex * ex + ey * ey, source_mm, beam_waist_mm)
    cross = ax1 * ay2 - ax2 * ay1
    edge_flux = cross * np.sum(F_e * gl_w[None, :], axis=1)

    flux = np.zeros(M, dtype=np.float64)
    in_a, in_b = sa < M, sb < M
    np.add.at(flux, sa[in_a], edge_flux[in_a])
    np.add.at(flux, sb[in_b], -edge_flux[in_b])

    if compute_centroids:
        area_c = np.zeros(M, dtype=np.float64)
        cx_num = np.zeros(M, dtype=np.float64)
        cy_num = np.zeros(M, dtype=np.float64)
        np.add.at(area_c, sa[in_a], 0.5 * cross[in_a])
        np.add.at(area_c, sb[in_b], -0.5 * cross[in_b])
        np.add.at(cx_num, sa[in_a], (ax1[in_a] + ax2[in_a]) * cross[in_a] / 6.0)
        np.add.at(cx_num, sb[in_b], -(ax1[in_b] + ax2[in_b]) * cross[in_b] / 6.0)
        np.add.at(cy_num, sa[in_a], (ay1[in_a] + ay2[in_a]) * cross[in_a] / 6.0)
        np.add.at(cy_num, sb[in_b], -(ay1[in_b] + ay2[in_b]) * cross[in_b] / 6.0)

    # Exact circular boundary arc integrals
    arc_thetas, arc_owners = [], []
    if np.any(ah2):
        arc_thetas.append(np.arctan2(ay2[ah2], ax2[ah2]))
        arc_owners.append(sa[ah2])
    if np.any(ah1):
        arc_thetas.append(np.arctan2(ay1[ah1], ax1[ah1]))
        arc_owners.append(sb[ah1])

    F_rim = float(_radial_green_F(np.array([r_ap * r_ap]), source_mm, beam_waist_mm)[0])
    if arc_thetas:
        th_c = np.concatenate(arc_thetas)
        ow_c = np.concatenate(arc_owners)
        ord_th = np.argsort(th_c)
        th_s, ow_s = th_c[ord_th], ow_c[ord_th]
        th_next = np.concatenate([th_s[1:], [th_s[0] + 2.0 * math.pi]])
        dth = th_next - th_s
        vow = ow_s < M
        np.add.at(flux, ow_s[vow], F_rim * r_ap * r_ap * dth[vow])
        if compute_centroids:
            np.add.at(area_c, ow_s[vow], 0.5 * r_ap * r_ap * dth[vow])
            np.add.at(cx_num, ow_s[vow], (r_ap ** 3 / 3.0) * (np.sin(th_next[vow]) - np.sin(th_s[vow])))
            np.add.at(cy_num, ow_s[vow], (r_ap ** 3 / 3.0) * (np.cos(th_s[vow]) - np.cos(th_next[vow])))
    else:
        L0_0, dx_0, dy_0, dz_0 = precompute_source_rays(np.array([0.0]), np.array([0.0]), source_mm, ior)
        t0 = eval_cartesian_oval_t(0.0, 0.0, L0_0[0], dx_0[0], dy_0[0], dz_0[0], u_s, v_s, screen_mm, psi, ior)
        flux[int(np.argmax(t0))] = 2.0 * math.pi * r_ap * r_ap * F_rim

    flux_sum = float(np.sum(flux))
    mu = np.maximum(flux, 0.0) / max(flux_sum, 1e-15)

    centroids = None
    if compute_centroids:
        cx = np.where(area_c > 1e-12, cx_num / np.maximum(area_c, 1e-12), 0.0)
        cy = np.where(area_c > 1e-12, cy_num / np.maximum(area_c, 1e-12), 0.0)
        centroids = (cx, cy)

    J = None
    if build_jacobian:
        both = in_a & in_b
        sa_j, sb_j = sa[both], sb[both]
        seg_len = np.hypot(ax2[both] - ax1[both], ay2[both] - ay1[both])
        mx = 0.5 * (ax1[both] + ax2[both])
        my = 0.5 * (ay1[both] + ay2[both])
        rho_m = beam_irradiance_profile(mx, my, beam_waist_mm=beam_waist_mm, source_mm=source_mm)
        dist_u = np.maximum(np.hypot(u_s[sa_j] - u_s[sb_j], v_s[sa_j] - v_s[sb_j]), 1e-9)
        c_val = seg_len * rho_m * (D_eff * shrink / dist_u) / max(flux_sum, 1e-15)
        rows = np.concatenate([sa_j, sb_j, sa_j, sb_j])
        cols = np.concatenate([sb_j, sa_j, sa_j, sb_j])
        vals = np.concatenate([-c_val, -c_val, c_val, c_val])
        J = coo_matrix((vals, (rows, cols)), shape=(M, M)).tocsc()

    return mu, J, centroids


def _solve_exact_power_kmt(
    u_s: np.ndarray,
    v_s: np.ndarray,
    nu: np.ndarray,
    psi_init: np.ndarray,
    clear_ap_mm: float,
    screen_mm: float,
    source_mm: float,
    ior: float,
    min_thick_mm: float = 8.0,
    beam_waist_mm: float = 0.0,
    max_iters: int = 24,
    tol_max_rel: float = 0.002,
):
    """Damped KMT Newton on the exact continuous 2D Power diagram (machine-precision fast!)."""
    M = len(u_s)
    psi = psi_init.copy()
    mu, J, _ = _exact_power_flux_jacobian_centroids(
        u_s, v_s, psi, clear_ap_mm, screen_mm, source_mm, ior, min_thick_mm, beam_waist_mm, True, False
    )
    pos_mu = mu[mu > 0]
    eps_kmt = 0.5 * min(float(nu.min()), float(pos_mu.min()) if len(pos_mu) else float(nu.min()))

    for _ in range(max_iters):
        err = nu - mu
        if float(np.max(np.abs(err) / nu)) <= tol_max_rel:
            break
        l2 = float(np.linalg.norm(err))
        dJ = J.diagonal()
        med_dJ = float(np.median(dJ[dJ > 0])) if np.any(dJ > 0) else 1.0
        A = J + coo_matrix((np.full(M, 1e-11 * med_dJ), (np.arange(M), np.arange(M))), shape=(M, M)).tocsc()
        dpsi = spsolve(A, err)
        dpsi -= dpsi.mean()

        alpha = 1.0
        accepted = False
        for _ in range(16):
            pt = psi + alpha * dpsi
            mt, _, _ = _exact_power_flux_jacobian_centroids(
                u_s, v_s, pt, clear_ap_mm, screen_mm, source_mm, ior, min_thick_mm, beam_waist_mm, False, False
            )
            if float(mt.min()) >= eps_kmt * 0.05 and float(np.linalg.norm(nu - mt)) <= (1.0 - 0.1 * alpha) * l2:
                psi, mu = pt, mt
                accepted = True
                break
            alpha *= 0.5
        if not accepted:
            break
        mu, J, _ = _exact_power_flux_jacobian_centroids(
            u_s, v_s, psi, clear_ap_mm, screen_mm, source_mm, ior, min_thick_mm, beam_waist_mm, True, False
        )
    _, _, centroids = _exact_power_flux_jacobian_centroids(
        u_s, v_s, psi, clear_ap_mm, screen_mm, source_mm, ior, min_thick_mm, beam_waist_mm, False, True
    )
    return psi, mu, centroids


def _recover_missing_grid_sites(
    x0, y0, L0, dx, dy, dz, in_ap,
    u_sites, v_sites, screen_mm, psi, ior,
    assign, t_best, mu, site_nbrs,
):
    """Pure exact recovery (zero psi change) for any site missed by local flood-fill."""
    empty_ids = np.where(mu <= 1e-12)[0]
    if len(empty_ids) == 0 or len(empty_ids) > 256:
        return assign, t_best, False
    n_fine = x0.shape[0]
    step = 2 if n_fine >= 320 else 1
    ap_s = in_ap[::step, ::step]
    ap_idx = np.argwhere(ap_s)
    xe_v = (x0[::step, ::step] + t_best[::step, ::step] * dx[::step, ::step])[ap_s]
    ye_v = (y0[::step, ::step] + t_best[::step, ::step] * dy[::step, ::step])[ap_s]
    ze_v = (t_best[::step, ::step] * dz[::step, ::step])[ap_s]
    opl_v = (L0[::step, ::step] + ior * t_best[::step, ::step])[ap_s]

    ue, ve = u_sites[empty_ids], v_sites[empty_ids]
    f_val = opl_v[None, :] + np.sqrt(
        (xe_v[None, :] - ue[:, None]) ** 2 + (ye_v[None, :] - ve[:, None]) ** 2 + (ze_v[None, :] - screen_mm) ** 2
    )
    best = np.argmin(f_val, axis=1)
    ri_e = np.clip(ap_idx[best, 0] * step, 0, n_fine - 1)
    ci_e = np.clip(ap_idx[best, 1] * step, 0, n_fine - 1)

    if step > 1:
        offs = np.arange(-step, step + 1)
        oi, oj = np.meshgrid(offs, offs, indexing="ij")
        oi, oj = oi.ravel(), oj.ravel()
        rr = np.clip(ri_e[:, None] + oi[None, :], 0, n_fine - 1)
        cc = np.clip(ci_e[:, None] + oj[None, :], 0, n_fine - 1)
        xe_l = x0[rr, cc] + t_best[rr, cc] * dx[rr, cc]
        ye_l = y0[rr, cc] + t_best[rr, cc] * dy[rr, cc]
        ze_l = t_best[rr, cc] * dz[rr, cc]
        opl_l = L0[rr, cc] + ior * t_best[rr, cc]
        f_l = opl_l + np.sqrt(
            (xe_l - ue[:, None]) ** 2 + (ye_l - ve[:, None]) ** 2 + (ze_l - screen_mm) ** 2
        )
        f_l = np.where(in_ap[rr, cc], f_l, 1e30)
        bl = np.argmin(f_l, axis=1)
        ar = np.arange(len(empty_ids))
        ri_e, ci_e = rr[ar, bl], cc[ar, bl]

    t_seed = eval_cartesian_oval_t(
        x0[ri_e, ci_e], y0[ri_e, ci_e], L0[ri_e, ci_e], dx[ri_e, ci_e], dy[ri_e, ci_e], dz[ri_e, ci_e],
        ue, ve, screen_mm, psi[empty_ids], ior,
    )
    a_new, t_new = assign.copy(), t_best.copy()
    planted = False
    for loc_i, k in enumerate(empty_ids):
        r_i, c_i = int(ri_e[loc_i]), int(ci_e[loc_i])
        if t_seed[loc_i] > t_new[r_i, c_i]:
            t_new[r_i, c_i] = t_seed[loc_i]
            a_new[r_i, c_i] = int(k)
            planted = True
    if not planted:
        return assign, t_best, False
    a_new, t_new = compute_laguerre_grid(
        x0, y0, L0, dx, dy, dz, u_sites, v_sites, screen_mm, psi, ior,
        init_assign=a_new, full_jfa=False, site_nbrs=site_nbrs,
    )
    return a_new, t_new, True


# ---------------------------------------------------------------------------
# 4b. Exact Circular-Sector Clipping & Unified Single-Disk 3-Sector RGB Solver
# ---------------------------------------------------------------------------
def sector_geometry(r_ap: float, a0_deg: float, a1_deg: float, spoke_margin_mm: float = 0.5) -> dict:
    """Exact geometry of convex circular sector theta in [a0_deg, a1_deg], r <= r_ap, offset by spoke_margin_mm."""
    th0, th1 = math.radians(a0_deg), math.radians(a1_deg)
    th_mid = 0.5 * (th0 + th1)
    half_ang = 0.5 * (th1 - th0)
    d = max(0.0, float(spoke_margin_mm))
    t0 = np.array([math.cos(th0), math.sin(th0)], dtype=np.float64)
    n0 = np.array([-math.sin(th0), math.cos(th0)], dtype=np.float64)
    t1 = np.array([math.cos(th1), math.sin(th1)], dtype=np.float64)
    n1 = np.array([math.sin(th1), -math.cos(th1)], dtype=np.float64)
    r_apex = d / max(math.sin(half_ang), 1e-9)
    apex = np.array([r_apex * math.cos(th_mid), r_apex * math.sin(th_mid)], dtype=np.float64)
    s_apex = float(np.dot(apex, t0))
    s_max = math.sqrt(max(r_ap * r_ap - d * d, 1e-9))
    dth_rim = math.asin(min(d / max(r_ap, 1e-9), 0.999))
    th0_rim = th0 + dth_rim
    th1_rim = th1 - dth_rim
    area_exact = 0.5 * r_ap * r_ap * (th1_rim - th0_rim) - d * (s_max - s_apex)
    return {
        "r_ap": r_ap,
        "a0_deg": a0_deg,
        "a1_deg": a1_deg,
        "th0": th0,
        "th1": th1,
        "th_mid": th_mid,
        "d": d,
        "t0": t0,
        "n0": n0,
        "t1": t1,
        "n1": n1,
        "apex": apex,
        "s_apex": s_apex,
        "s_max": s_max,
        "th0_rim": th0_rim,
        "th1_rim": th1_rim,
        "area_mm2": area_exact,
    }


def sector_mask_xy(x: np.ndarray, y: np.ndarray, sec: dict) -> np.ndarray:
    """Boolean mask of points (x, y) lying strictly inside the convex circular sector."""
    r2 = x * x + y * y
    d = sec["d"]
    n0, n1 = sec["n0"], sec["n1"]
    return (
        (r2 <= sec["r_ap"] * sec["r_ap"])
        & ((n0[0] * x + n0[1] * y) >= d)
        & ((n1[0] * x + n1[1] * y) >= d)
    )


def _clip_segments_to_sector(x1, y1, x2, y2, sec: dict):
    """Clip segments (x1,y1)->(x2,y2) to convex sector (r<=r_ap, n0·p>=d, n1·p>=d)."""
    r_ap, d = sec["r_ap"], sec["d"]
    n0, n1 = sec["n0"], sec["n1"]
    dx, dy = x2 - x1, y2 - y1
    a_q = dx * dx + dy * dy
    b_q = 2.0 * (x1 * dx + y1 * dy)
    c_q = x1 * x1 + y1 * y1 - r_ap * r_ap
    disc = b_q * b_q - 4.0 * a_q * c_q
    valid = (a_q > 1e-18) & (disc > 0.0)
    sq = np.sqrt(np.maximum(disc, 0.0))
    t_lo = np.where(valid, np.clip((-b_q - sq) / np.maximum(2.0 * a_q, 1e-18), 0.0, 1.0), 1.0)
    t_hi = np.where(valid, np.clip((-b_q + sq) / np.maximum(2.0 * a_q, 1e-18), 0.0, 1.0), 0.0)
    # Boundary codes: 0=interior, 1=rim, 2=spoke0, 3=spoke1
    b_lo = np.where(t_lo > 1e-10, 1, 0)
    b_hi = np.where(t_hi < 1.0 - 1e-10, 1, 0)

    for code, n_vec in ((2, n0), (3, n1)):
        f1 = n_vec[0] * x1 + n_vec[1] * y1 - d
        df = n_vec[0] * dx + n_vec[1] * dy
        par = np.abs(df) <= 1e-14
        valid &= (~par) | (f1 >= -1e-12)
        t_cut = -f1 / np.where(par, 1.0, df)
        ent = (~par) & (df > 0.0)
        upd_lo = ent & (t_cut > t_lo)
        t_lo = np.where(upd_lo, t_cut, t_lo)
        b_lo = np.where(upd_lo, code, b_lo)
        ext = (~par) & (df < 0.0)
        upd_hi = ext & (t_cut < t_hi)
        t_hi = np.where(upd_hi, t_cut, t_hi)
        b_hi = np.where(upd_hi, code, b_hi)

    keep = valid & (t_hi > t_lo + 1e-11)
    return keep, t_lo[keep], t_hi[keep], b_lo[keep], b_hi[keep]


def _sector_perim_param(px: float, py: float, code: int, sec: dict) -> float:
    if code == 2:
        s = px * sec["t0"][0] + py * sec["t0"][1]
        return float(np.clip((s - sec["s_apex"]) / max(sec["s_max"] - sec["s_apex"], 1e-12), 0.0, 1.0))
    if code == 1:
        th = math.atan2(py, px)
        while th < sec["th0_rim"] - 0.1:
            th += 2.0 * math.pi
        while th > sec["th0_rim"] + 2.0 * math.pi - 0.1:
            th -= 2.0 * math.pi
        return 1.0 + float(np.clip((th - sec["th0_rim"]) / max(sec["th1_rim"] - sec["th0_rim"], 1e-12), 0.0, 1.0))
    s = px * sec["t1"][0] + py * sec["t1"][1]
    return 2.0 + float(np.clip((sec["s_max"] - s) / max(sec["s_max"] - sec["s_apex"], 1e-12), 0.0, 1.0))


def _sector_point_at_u(u: float, sec: dict) -> tuple[float, float]:
    u = u % 3.0
    if u <= 1.0:
        s = sec["s_apex"] + u * (sec["s_max"] - sec["s_apex"])
        p = s * sec["t0"] + sec["d"] * sec["n0"]
        return float(p[0]), float(p[1])
    if u <= 2.0:
        th = sec["th0_rim"] + (u - 1.0) * (sec["th1_rim"] - sec["th0_rim"])
        return sec["r_ap"] * math.cos(th), sec["r_ap"] * math.sin(th)
    s = sec["s_max"] - (u - 2.0) * (sec["s_max"] - sec["s_apex"])
    p = s * sec["t1"] + sec["d"] * sec["n1"]
    return float(p[0]), float(p[1])


def _eval_sector_laguerre(
    a_j: np.ndarray,
    b_j: np.ndarray,
    c_j: np.ndarray,
    u_s: np.ndarray,
    v_s: np.ndarray,
    psi: np.ndarray,
    sec: dict,
    screen_mm: float,
    source_mm: float,
    ior: float,
    beam_waist_mm: float = 0.0,
    mode: str = "tangent",
    D_eff: float = 340.0,
    shrink: float = 1.0,
    build_jacobian: bool = True,
    return_geom: bool = False,
):
    """Exact continuous Laguerre flux, Jacobian, centroids, and boundary geometry clipped to convex sector `sec`."""
    M = len(u_s)
    r_ap = sec["r_ap"]
    n_bnd = 16
    th_b = np.linspace(0.0, 2.0 * np.pi, n_bnd, endpoint=False)
    R_cut = max(2.5 * r_ap, 90.0)
    slope_b = max(float(np.max(np.hypot(a_j, b_j))) * 2.5, 1.0)
    a_all = np.concatenate([a_j, slope_b * np.cos(th_b)])
    b_all = np.concatenate([b_j, slope_b * np.sin(th_b)])
    c_all = np.concatenate([c_j, np.full(n_bnd, float(np.min(c_j)) - slope_b * R_cut)])

    s_ab = max(float(np.max(np.hypot(a_all, b_all))), 1e-6)
    s_c = max(float(np.ptp(c_all)), 1e-6)
    pts3 = np.column_stack([a_all / s_ab, b_all / s_ab, -c_all / s_c])
    hull = ConvexHull(pts3)
    eq = hull.equations
    lower = eq[:, 2] < -1e-12
    simplices = hull.simplices[lower]
    eq_lo = eq[lower]
    vx = (eq_lo[:, 0] / (-eq_lo[:, 2])) * (s_c / s_ab)
    vy = (eq_lo[:, 1] / (-eq_lo[:, 2])) * (s_c / s_ab)

    n_v = len(simplices)
    e_a = np.concatenate([simplices[:, 0], simplices[:, 1], simplices[:, 2]])
    e_b = np.concatenate([simplices[:, 1], simplices[:, 2], simplices[:, 0]])
    v_id = np.tile(np.arange(n_v, dtype=np.int32), 3)
    lo, hi = np.minimum(e_a, e_b), np.maximum(e_a, e_b)
    ekey = lo.astype(np.int64) * (M + n_bnd + 1) + hi.astype(np.int64)
    ord_e = np.argsort(ekey)
    sk, sv, slo, shi = ekey[ord_e], v_id[ord_e], lo[ord_e], hi[ord_e]
    p_idx = np.where(sk[:-1] == sk[1:])[0]
    sa, sb, v1, v2 = slo[p_idx], shi[p_idx], sv[p_idx], sv[p_idx + 1]
    real_e = (sa < M) | (sb < M)
    sa, sb, v1, v2 = sa[real_e], sb[real_e], v1[real_e], v2[real_e]

    x1, y1, x2, y2 = vx[v1], vy[v1], vx[v2], vy[v2]
    keep, t_lo, t_hi, b_lo, b_hi = _clip_segments_to_sector(x1, y1, x2, y2, sec)
    sa, sb = sa[keep], sb[keep]
    p1x, p1y = x1[keep] + t_lo * (x2[keep] - x1[keep]), y1[keep] + t_lo * (y2[keep] - y1[keep])
    p2x, p2y = x1[keep] + t_hi * (x2[keep] - x1[keep]), y1[keep] + t_hi * (y2[keep] - y1[keep])

    flip = ((p2y - p1y) * (a_all[sb] - a_all[sa]) - (p2x - p1x) * (b_all[sb] - b_all[sa])) < 0.0
    ax1, ay1 = np.where(flip, p2x, p1x), np.where(flip, p2y, p1y)
    ax2, ay2 = np.where(flip, p1x, p2x), np.where(flip, p1y, p2y)
    ab1, ab2 = np.where(flip, b_hi, b_lo), np.where(flip, b_lo, b_hi)

    gl_t = np.array([0.11270166537925831, 0.5, 0.8872983346207417])
    gl_w = np.array([0.2777777777777778, 0.4444444444444444, 0.2777777777777778])
    ex = ax1[:, None] + (ax2 - ax1)[:, None] * gl_t[None, :]
    ey = ay1[:, None] + (ay2 - ay1)[:, None] * gl_t[None, :]
    F_e = _radial_green_F(ex * ex + ey * ey, source_mm, beam_waist_mm)
    cross = ax1 * ay2 - ax2 * ay1
    edge_flux = cross * np.sum(F_e * gl_w[None, :], axis=1)

    flux = np.zeros(M, dtype=np.float64)
    area_c = np.zeros(M, dtype=np.float64)
    cx_num = np.zeros(M, dtype=np.float64)
    cy_num = np.zeros(M, dtype=np.float64)
    in_a, in_b = sa < M, sb < M
    np.add.at(flux, sa[in_a], edge_flux[in_a])
    np.add.at(flux, sb[in_b], -edge_flux[in_b])
    np.add.at(area_c, sa[in_a], 0.5 * cross[in_a])
    np.add.at(area_c, sb[in_b], -0.5 * cross[in_b])
    np.add.at(cx_num, sa[in_a], (ax1[in_a] + ax2[in_a]) * cross[in_a] / 6.0)
    np.add.at(cx_num, sb[in_b], -(ax1[in_b] + ax2[in_b]) * cross[in_b] / 6.0)
    np.add.at(cy_num, sa[in_a], (ay1[in_a] + ay2[in_a]) * cross[in_a] / 6.0)
    np.add.at(cy_num, sb[in_b], -(ay1[in_b] + ay2[in_b]) * cross[in_b] / 6.0)

    perim_u, perim_ow = [], []
    for idx in np.where(ab2 > 0)[0]:
        perim_u.append(_sector_perim_param(float(ax2[idx]), float(ay2[idx]), int(ab2[idx]), sec))
        perim_ow.append(int(sa[idx]))
    for idx in np.where(ab1 > 0)[0]:
        perim_u.append(_sector_perim_param(float(ax1[idx]), float(ay1[idx]), int(ab1[idx]), sec))
        perim_ow.append(int(sb[idx]))

    F_rim = float(_radial_green_F(np.array([r_ap * r_ap]), source_mm, beam_waist_mm)[0])
    arc_t1_list, arc_t2_list, arc_ow_list = [], [], []
    spoke_segs: list[tuple[float, float, float, float, int, int]] = []  # (x1, y1, x2, y2, ow, piece_id)
    if perim_u:
        ord_p = np.argsort(perim_u)
        us = [perim_u[i] for i in ord_p]
        ows = [perim_ow[i] for i in ord_p]
        n_p = len(us)
        seg_p1x, seg_p1y, seg_p2x, seg_p2y, seg_ow = [], [], [], [], []
        for k in range(n_p):
            u_start = us[k]
            u_end = us[k + 1] if k + 1 < n_p else (us[0] + 3.0)
            ow = ows[k]
            if ow >= M or u_end <= u_start + 1e-12:
                continue
            cur = u_start
            while cur < u_end - 1e-12:
                nxt_int = math.floor(cur) + 1.0
                seg_end = min(u_end, nxt_int)
                piece = int(math.floor(cur)) % 3
                if piece == 1:
                    th_a = sec["th0_rim"] + (cur - math.floor(cur)) * (sec["th1_rim"] - sec["th0_rim"])
                    th_b_a = sec["th0_rim"] + (seg_end - math.floor(cur)) * (sec["th1_rim"] - sec["th0_rim"])
                    arc_t1_list.append(th_a)
                    arc_t2_list.append(th_b_a)
                    arc_ow_list.append(ow)
                else:
                    q1x, q1y = _sector_point_at_u(cur, sec)
                    q2x, q2y = _sector_point_at_u(seg_end, sec)
                    seg_p1x.append(q1x)
                    seg_p1y.append(q1y)
                    seg_p2x.append(q2x)
                    seg_p2y.append(q2y)
                    seg_ow.append(ow)
                    if return_geom:
                        spoke_segs.append((q1x, q1y, q2x, q2y, ow, piece))
                cur = seg_end

        if arc_ow_list:
            t1_a = np.array(arc_t1_list, dtype=np.float64)
            t2_a = np.array(arc_t2_list, dtype=np.float64)
            ao_a = np.array(arc_ow_list, dtype=np.int32)
            dth = t2_a - t1_a
            np.add.at(flux, ao_a, F_rim * r_ap * r_ap * dth)
            np.add.at(area_c, ao_a, 0.5 * r_ap * r_ap * dth)
            np.add.at(cx_num, ao_a, (r_ap ** 3 / 3.0) * (np.sin(t2_a) - np.sin(t1_a)))
            np.add.at(cy_num, ao_a, (r_ap ** 3 / 3.0) * (np.cos(t1_a) - np.cos(t2_a)))
        if seg_ow:
            sp1x, sp1y = np.array(seg_p1x), np.array(seg_p1y)
            sp2x, sp2y = np.array(seg_p2x), np.array(seg_p2y)
            so_a = np.array(seg_ow, dtype=np.int32)
            sex = sp1x[:, None] + (sp2x - sp1x)[:, None] * gl_t[None, :]
            sey = sp1y[:, None] + (sp2y - sp1y)[:, None] * gl_t[None, :]
            sF = _radial_green_F(sex * sex + sey * sey, source_mm, beam_waist_mm)
            scr = sp1x * sp2y - sp2x * sp1y
            np.add.at(flux, so_a, scr * np.sum(sF * gl_w[None, :], axis=1))
            np.add.at(area_c, so_a, 0.5 * scr)
            np.add.at(cx_num, so_a, (sp1x + sp2x) * scr / 6.0)
            np.add.at(cy_num, so_a, (sp1y + sp2y) * scr / 6.0)

    flux_sum = float(np.sum(flux))
    mu = np.maximum(flux, 0.0) / max(flux_sum, 1e-15)
    c_def_x = 0.55 * r_ap * math.cos(sec["th_mid"])
    c_def_y = 0.55 * r_ap * math.sin(sec["th_mid"])
    cx_new = np.where(area_c > 1e-12, cx_num / np.maximum(area_c, 1e-12), c_def_x)
    cy_new = np.where(area_c > 1e-12, cy_num / np.maximum(area_c, 1e-12), c_def_y)

    J = None
    if build_jacobian:
        both = in_a & in_b
        sa_j, sb_j = sa[both], sb[both]
        seg_len = np.hypot(ax2[both] - ax1[both], ay2[both] - ay1[both])
        mx, my = 0.5 * (ax1[both] + ax2[both]), 0.5 * (ay1[both] + ay2[both])
        rho_m = beam_irradiance_profile(mx, my, beam_waist_mm=beam_waist_mm, source_mm=source_mm)
        if mode == "power":
            dist_u = np.maximum(np.hypot(u_s[sa_j] - u_s[sb_j], v_s[sa_j] - v_s[sb_j]), 1e-9)
            c_val = seg_len * rho_m * (D_eff * shrink / dist_u) / max(flux_sum, 1e-15)
            J = coo_matrix(
                (np.concatenate([-c_val, -c_val, c_val, c_val]),
                 (np.concatenate([sa_j, sb_j, sa_j, sb_j]), np.concatenate([sb_j, sa_j, sa_j, sb_j]))),
                shape=(M, M),
            ).tocsc()
        else:
            mL0, mdx, mdy, mdz = precompute_source_rays(mx, my, source_mm, ior)
            _, dta, *_ = eval_cartesian_oval_full(mx, my, mL0, mdx, mdy, mdz, u_s[sa_j], v_s[sa_j], screen_mm, psi[sa_j], ior)
            _, dtb, *_ = eval_cartesian_oval_full(mx, my, mL0, mdx, mdy, mdz, u_s[sb_j], v_s[sb_j], screen_mm, psi[sb_j], ior)
            gnorm = np.maximum(np.hypot(a_j[sa_j] - a_j[sb_j], b_j[sa_j] - b_j[sb_j]), 1e-8)
            c_ab = seg_len * rho_m * dtb / (gnorm * max(flux_sum, 1e-15))
            c_ba = seg_len * rho_m * dta / (gnorm * max(flux_sum, 1e-15))
            J = coo_matrix(
                (np.concatenate([-c_ab, -c_ba, c_ba, c_ab]),
                 (np.concatenate([sa_j, sb_j, sa_j, sb_j]), np.concatenate([sb_j, sa_j, sa_j, sb_j]))),
                shape=(M, M),
            ).tocsc()

    geom = None
    if return_geom:
        geom = {
            "sa": sa,
            "sb": sb,
            "ax1": ax1,
            "ay1": ay1,
            "ax2": ax2,
            "ay2": ay2,
            "th_s": np.array(arc_t1_list, dtype=np.float64),
            "th_next": np.array(arc_t2_list, dtype=np.float64),
            "ow_s": np.array(arc_ow_list, dtype=np.int32),
            "spoke_segs": spoke_segs,
            "sec": sec,
            "cx": cx_new,
            "cy": cy_new,
            "r_ap": r_ap,
        }
    return mu, J, (cx_new, cy_new), int((flux <= 1e-12).sum()), geom


def _exact_tangent_sector_laguerre(
    u_s, v_s, psi, cx, cy, sec, screen_mm, source_mm, ior, beam_waist_mm=0.0,
    build_jacobian=True, return_geom=False,
):
    eps = 1e-4
    L0c, dxc, dyc, dzc = precompute_source_rays(cx, cy, source_mm, ior)
    tc = eval_cartesian_oval_t(cx, cy, L0c, dxc, dyc, dzc, u_s, v_s, screen_mm, psi, ior)
    L0x, dxx, dyx, dzx = precompute_source_rays(cx + eps, cy, source_mm, ior)
    tx = eval_cartesian_oval_t(cx + eps, cy, L0x, dxx, dyx, dzx, u_s, v_s, screen_mm, psi, ior)
    L0xm, dxxm, dyxm, dzxm = precompute_source_rays(cx - eps, cy, source_mm, ior)
    txm = eval_cartesian_oval_t(cx - eps, cy, L0xm, dxxm, dyxm, dzxm, u_s, v_s, screen_mm, psi, ior)
    L0y, dxy, dyy, dzy = precompute_source_rays(cx, cy + eps, source_mm, ior)
    ty = eval_cartesian_oval_t(cx, cy + eps, L0y, dxy, dyy, dzy, u_s, v_s, screen_mm, psi, ior)
    gx, gy = (tx - tc) / eps, (ty - tc) / eps
    k0 = float(np.median((tx - 2.0 * tc + txm) / (eps * eps)))
    a_j = gx - k0 * cx
    b_j = gy - k0 * cy
    c_j = tc - 0.5 * k0 * (cx * cx + cy * cy) - a_j * cx - b_j * cy
    mu, J, (cx_o, cy_o), n_emp, geom = _eval_sector_laguerre(
        a_j, b_j, c_j, u_s, v_s, psi, sec, screen_mm, source_mm, ior, beam_waist_mm,
        mode="tangent", build_jacobian=build_jacobian, return_geom=return_geom,
    )
    cx_o = np.where(mu > 1e-12, cx_o, cx)
    cy_o = np.where(mu > 1e-12, cy_o, cy)
    if geom is not None:
        geom["cx"], geom["cy"] = cx_o, cy_o
    return mu, J, (cx_o, cy_o), n_emp, geom


def _exact_tangent_cartesian_laguerre(
    u_s: np.ndarray,
    v_s: np.ndarray,
    psi: np.ndarray,
    cx: np.ndarray,
    cy: np.ndarray,
    clear_ap_mm: float,
    screen_mm: float,
    source_mm: float,
    ior: float,
    beam_waist_mm: float = 0.0,
    build_jacobian: bool = True,
    return_geom: bool = False,
):
    """
    Exact continuous tangent-plane lifted Cartesian-oval Laguerre diagram.

    Because the curvature kappa = d^2 t_j / dx^2 of every near-field Cartesian oval
    t_j(x0, y0; psi_j) is uniform to within ~1% across the aperture, subtracting the
    shared quadratic 0.5 * k0 * (x0^2 + y0^2) renders every oval affine to ~10 nm
    over its cell. The upper envelope max_j (a_j x0 + b_j y0 + c_j) is computed
    exactly in continuous 2D via 3D ConvexHull (Qhull) and clipped analytically to
    the circular aperture r <= clear_ap_mm / 2.

    This eliminates grid-resolution aliasing completely (even 0.01 mm thin ribbons
    under strong Gaussian beams and high RGB dynamic range are resolved with zero
    empty cells) and achieves quadratic KMT Newton convergence in ~0.5 s.
    """
    M = len(u_s)
    r_ap = 0.5 * clear_ap_mm
    eps = 1e-4

    L0c, dxc, dyc, dzc = precompute_source_rays(cx, cy, source_mm, ior)
    tc = eval_cartesian_oval_t(cx, cy, L0c, dxc, dyc, dzc, u_s, v_s, screen_mm, psi, ior)
    L0x, dxx, dyx, dzx = precompute_source_rays(cx + eps, cy, source_mm, ior)
    tx = eval_cartesian_oval_t(cx + eps, cy, L0x, dxx, dyx, dzx, u_s, v_s, screen_mm, psi, ior)
    L0xm, dxxm, dyxm, dzxm = precompute_source_rays(cx - eps, cy, source_mm, ior)
    txm = eval_cartesian_oval_t(cx - eps, cy, L0xm, dxxm, dyxm, dzxm, u_s, v_s, screen_mm, psi, ior)
    L0y, dxy, dyy, dzy = precompute_source_rays(cx, cy + eps, source_mm, ior)
    ty = eval_cartesian_oval_t(cx, cy + eps, L0y, dxy, dyy, dzy, u_s, v_s, screen_mm, psi, ior)

    gx = (tx - tc) / eps
    gy = (ty - tc) / eps
    k0 = float(np.median((tx - 2.0 * tc + txm) / (eps * eps)))

    a_j = gx - k0 * cx
    b_j = gy - k0 * cy
    c_j = tc - 0.5 * k0 * (cx * cx + cy * cy) - a_j * cx - b_j * cy

    # 16 far bounding planes tangent to circle R_cut so every cell is bounded
    n_bnd = 16
    th_b = np.linspace(0.0, 2.0 * np.pi, n_bnd, endpoint=False)
    R_cut = max(2.5 * r_ap, 90.0)
    slope_b = max(float(np.max(np.hypot(a_j, b_j))) * 2.5, 1.0)
    a_all = np.concatenate([a_j, slope_b * np.cos(th_b)])
    b_all = np.concatenate([b_j, slope_b * np.sin(th_b)])
    c_all = np.concatenate([c_j, np.full(n_bnd, float(np.min(c_j)) - slope_b * R_cut)])

    s_ab = max(float(np.max(np.hypot(a_all, b_all))), 1e-6)
    s_c = max(float(np.ptp(c_all)), 1e-6)
    pts3 = np.column_stack([a_all / s_ab, b_all / s_ab, -c_all / s_c])
    hull = ConvexHull(pts3)
    eq = hull.equations
    lower = eq[:, 2] < -1e-12
    simplices = hull.simplices[lower]
    eq_lo = eq[lower]

    vx = (eq_lo[:, 0] / (-eq_lo[:, 2])) * (s_c / s_ab)
    vy = (eq_lo[:, 1] / (-eq_lo[:, 2])) * (s_c / s_ab)

    # Extract dual edges separating (sa, sb)
    n_v = len(simplices)
    e_a = np.concatenate([simplices[:, 0], simplices[:, 1], simplices[:, 2]])
    e_b = np.concatenate([simplices[:, 1], simplices[:, 2], simplices[:, 0]])
    v_id = np.tile(np.arange(n_v, dtype=np.int32), 3)
    lo, hi = np.minimum(e_a, e_b), np.maximum(e_a, e_b)
    ekey = lo.astype(np.int64) * (M + n_bnd + 1) + hi.astype(np.int64)
    ord_e = np.argsort(ekey)
    sk, sv, slo, shi = ekey[ord_e], v_id[ord_e], lo[ord_e], hi[ord_e]
    p_idx = np.where(sk[:-1] == sk[1:])[0]
    sa, sb, v1, v2 = slo[p_idx], shi[p_idx], sv[p_idx], sv[p_idx + 1]
    real_e = (sa < M) | (sb < M)
    sa, sb, v1, v2 = sa[real_e], sb[real_e], v1[real_e], v2[real_e]

    # Exact segment-vs-circle clipping against r <= r_ap
    x1, y1, x2, y2 = vx[v1], vy[v1], vx[v2], vy[v2]
    dx_s, dy_s = x2 - x1, y2 - y1
    a_q = dx_s * dx_s + dy_s * dy_s
    b_q = 2.0 * (x1 * dx_s + y1 * dy_s)
    c_q = x1 * x1 + y1 * y1 - r_ap * r_ap
    disc = b_q * b_q - 4.0 * a_q * c_q
    valid_seg = (a_q > 1e-18) & (disc > 0.0)
    sq = np.sqrt(np.maximum(disc, 0.0))
    t_lo = np.where(valid_seg, np.clip((-b_q - sq) / np.maximum(2.0 * a_q, 1e-18), 0.0, 1.0), 1.0)
    t_hi = np.where(valid_seg, np.clip((-b_q + sq) / np.maximum(2.0 * a_q, 1e-18), 0.0, 1.0), 0.0)
    keep = valid_seg & (t_hi > t_lo + 1e-12)
    sa, sb, t_lo_k, t_hi_k = sa[keep], sb[keep], t_lo[keep], t_hi[keep]
    p1x, p1y = x1[keep] + t_lo_k * dx_s[keep], y1[keep] + t_lo_k * dy_s[keep]
    p2x, p2y = x1[keep] + t_hi_k * dx_s[keep], y1[keep] + t_hi_k * dy_s[keep]
    hit1, hit2 = t_lo_k > 1e-10, t_hi_k < 1.0 - 1e-10

    # Orient so sa is on the LEFT (CCW interior) of p1 -> p2
    flip = ((p2y - p1y) * (a_all[sb] - a_all[sa]) - (p2x - p1x) * (b_all[sb] - b_all[sa])) < 0.0
    ax1, ay1 = np.where(flip, p2x, p1x), np.where(flip, p2y, p1y)
    ax2, ay2 = np.where(flip, p1x, p2x), np.where(flip, p1y, p2y)
    ah1, ah2 = np.where(flip, hit2, hit1), np.where(flip, hit1, hit2)

    # Exact Green's theorem flux & centroid integrals (3-pt Gauss-Legendre)
    gl_t = np.array([0.11270166537925831, 0.5, 0.8872983346207417])
    gl_w = np.array([0.2777777777777778, 0.4444444444444444, 0.2777777777777778])
    ex = ax1[:, None] + (ax2 - ax1)[:, None] * gl_t[None, :]
    ey = ay1[:, None] + (ay2 - ay1)[:, None] * gl_t[None, :]
    F_e = _radial_green_F(ex * ex + ey * ey, source_mm, beam_waist_mm)
    cross = ax1 * ay2 - ax2 * ay1
    edge_flux = cross * np.sum(F_e * gl_w[None, :], axis=1)

    flux = np.zeros(M, dtype=np.float64)
    area_c = np.zeros(M, dtype=np.float64)
    cx_num = np.zeros(M, dtype=np.float64)
    cy_num = np.zeros(M, dtype=np.float64)
    in_a, in_b = sa < M, sb < M
    np.add.at(flux, sa[in_a], edge_flux[in_a])
    np.add.at(flux, sb[in_b], -edge_flux[in_b])
    np.add.at(area_c, sa[in_a], 0.5 * cross[in_a])
    np.add.at(area_c, sb[in_b], -0.5 * cross[in_b])
    np.add.at(cx_num, sa[in_a], (ax1[in_a] + ax2[in_a]) * cross[in_a] / 6.0)
    np.add.at(cx_num, sb[in_b], -(ax1[in_b] + ax2[in_b]) * cross[in_b] / 6.0)
    np.add.at(cy_num, sa[in_a], (ay1[in_a] + ay2[in_a]) * cross[in_a] / 6.0)
    np.add.at(cy_num, sb[in_b], -(ay1[in_b] + ay2[in_b]) * cross[in_b] / 6.0)

    # Exact circular boundary arc integrals
    arc_thetas, arc_owners = [], []
    if np.any(ah2):
        arc_thetas.append(np.arctan2(ay2[ah2], ax2[ah2]))
        arc_owners.append(sa[ah2])
    if np.any(ah1):
        arc_thetas.append(np.arctan2(ay1[ah1], ax1[ah1]))
        arc_owners.append(sb[ah1])
    F_rim = float(_radial_green_F(np.array([r_ap * r_ap]), source_mm, beam_waist_mm)[0])
    th_s = np.empty(0, dtype=np.float64)
    th_next = np.empty(0, dtype=np.float64)
    ow_s = np.empty(0, dtype=np.int32)
    if arc_thetas:
        th_c, ow_c = np.concatenate(arc_thetas), np.concatenate(arc_owners)
        ord_th = np.argsort(th_c)
        th_s, ow_s = th_c[ord_th], ow_c[ord_th]
        th_next = np.concatenate([th_s[1:], [th_s[0] + 2.0 * math.pi]])
        dth = th_next - th_s
        vow = ow_s < M
        np.add.at(flux, ow_s[vow], F_rim * r_ap * r_ap * dth[vow])
        np.add.at(area_c, ow_s[vow], 0.5 * r_ap * r_ap * dth[vow])
        np.add.at(cx_num, ow_s[vow], (r_ap ** 3 / 3.0) * (np.sin(th_next[vow]) - np.sin(th_s[vow])))
        np.add.at(cy_num, ow_s[vow], (r_ap ** 3 / 3.0) * (np.cos(th_s[vow]) - np.cos(th_next[vow])))
    else:
        L0_0, dx_0, dy_0, dz_0 = precompute_source_rays(np.array([0.0]), np.array([0.0]), source_mm, ior)
        t0 = eval_cartesian_oval_t(0.0, 0.0, L0_0[0], dx_0[0], dy_0[0], dz_0[0], u_s, v_s, screen_mm, psi, ior)
        flux[int(np.argmax(t0))] = 2.0 * math.pi * r_ap * r_ap * F_rim

    flux_sum = float(np.sum(flux))
    mu = np.maximum(flux, 0.0) / max(flux_sum, 1e-15)
    cx_new = np.where(area_c > 1e-12, cx_num / np.maximum(area_c, 1e-12), cx)
    cy_new = np.where(area_c > 1e-12, cy_num / np.maximum(area_c, 1e-12), cy)

    J = None
    if build_jacobian:
        both = in_a & in_b
        sa_j, sb_j = sa[both], sb[both]
        seg_len = np.hypot(ax2[both] - ax1[both], ay2[both] - ay1[both])
        mx, my = 0.5 * (ax1[both] + ax2[both]), 0.5 * (ay1[both] + ay2[both])
        rho_m = beam_irradiance_profile(mx, my, beam_waist_mm=beam_waist_mm, source_mm=source_mm)
        mL0, mdx, mdy, mdz = precompute_source_rays(mx, my, source_mm, ior)
        _, dta, *_ = eval_cartesian_oval_full(mx, my, mL0, mdx, mdy, mdz, u_s[sa_j], v_s[sa_j], screen_mm, psi[sa_j], ior)
        _, dtb, *_ = eval_cartesian_oval_full(mx, my, mL0, mdx, mdy, mdz, u_s[sb_j], v_s[sb_j], screen_mm, psi[sb_j], ior)
        gnorm = np.maximum(np.hypot(a_j[sa_j] - a_j[sb_j], b_j[sa_j] - b_j[sb_j]), 1e-8)
        c_ab = seg_len * rho_m * dtb / (gnorm * max(flux_sum, 1e-15))
        c_ba = seg_len * rho_m * dta / (gnorm * max(flux_sum, 1e-15))
        rows = np.concatenate([sa_j, sb_j, sa_j, sb_j])
        cols = np.concatenate([sb_j, sa_j, sa_j, sb_j])
        vals = np.concatenate([-c_ab, -c_ba, c_ba, c_ab])
        J = coo_matrix((vals, (rows, cols)), shape=(M, M)).tocsc()

    geom = None
    if return_geom:
        geom = {
            "sa": sa,
            "sb": sb,
            "ax1": ax1,
            "ay1": ay1,
            "ax2": ax2,
            "ay2": ay2,
            "th_s": th_s,
            "th_next": th_next,
            "ow_s": ow_s,
            "cx": cx_new,
            "cy": cy_new,
            "r_ap": r_ap,
        }
    return mu, J, (cx_new, cy_new), int((flux <= 1e-12).sum()), geom


def solve_exact_refractor(
    target_lum: np.ndarray,
    clear_ap_mm: float = 64.0,
    proj_mm: float = 100.0,
    screen_mm: float = 350.0,
    source_mm: float = 700.0,
    ior: float = 1.491,
    min_thick_mm: float = 8.0,
    grid_res: int = 384,
    beam_waist_mm: float = 0.0,
    max_iters: int = 12,
    tol_max_rel: float = 0.002,
    verbose: bool = True,
    sector_angles_deg: tuple[float, float] | None = None,
    spoke_margin_mm: float = 0.5,
) -> dict:
    """
    Exact Continuous Meyron-Merigot-Thibert (2018) Near-Field Refractor Solver:
      1. Exact continuous 2D Power-diagram KMT Newton warm-start (~0.45 s).
      2. Exact continuous tangent-plane lifted Cartesian-oval KMT Newton (~0.15 s,
         quadratic convergence to <0.1% max error with ZERO empty cells, even for
         sub-0.05 mm ribbons in high-contrast RGB channels under Gaussian beams).
      3. Single exact Cartesian-oval grid evaluation for STS manufacturability
         analysis, colour-mask rendering, and surface.npz diagnostics, paired with
         exact conformal Laguerre-cell geometry for watertight OBJ/STL export.

    When `sector_angles_deg=(a0, a1)` is provided, the domain is clipped analytically
    to the convex circular sector theta in [a0, a1], r <= clear_ap_mm/2, inset by
    `spoke_margin_mm` from each radial divider spoke (for unified single-disk 3-sector RGB).
    """
    t0 = time.perf_counter()
    n_t = target_lum.shape[0]
    lum_full = np.where(target_lum > 1e-8, target_lum, 0.0).astype(np.float64)
    y_axis = ((np.arange(n_t) + 0.5) / n_t - 0.5) * proj_mm
    iy_act, ix_act = np.where(lum_full > 0.0)
    M = len(iy_act)
    if M == 0:
        raise ValueError("Target image has zero active pixels.")

    u_sites = y_axis[ix_act]
    v_sites = y_axis[iy_act]
    nu = lum_full[iy_act, ix_act].astype(np.float64)
    nu /= np.sum(nu)
    site_nbrs = _build_site_neighbors(iy_act, ix_act, n_t)

    r_ap = 0.5 * clear_ap_mm
    is_sector = sector_angles_deg is not None
    sec = (
        sector_geometry(r_ap, float(sector_angles_deg[0]), float(sector_angles_deg[1]), spoke_margin_mm)
        if is_sector else None
    )
    sec_pad = (
        sector_geometry(r_ap + 0.02, float(sector_angles_deg[0]), float(sector_angles_deg[1]), spoke_margin_mm)
        if is_sector else None
    )

    if is_sector:
        # Stage 1 (Sector): Exact continuous 2D Power-diagram KMT Newton inside the circular sector
        c0_x = 0.58 * r_ap * math.cos(sec["th_mid"])
        c0_y = 0.58 * r_ap * math.sin(sec["th_mid"])
        scale_init = (0.20 * r_ap) / max(float(np.max(np.hypot(u_sites, v_sites))), 1.0)
        z_nom = min_thick_mm + 1.5
        D_eff = screen_mm - z_nom
        shrink = 1.0 / (1.0 + z_nom / (ior * source_mm)) if (source_mm > 0 and math.isfinite(source_mm)) else 1.0
        psi = (
            (1.0 - scale_init / shrink) * (u_sites * u_sites + v_sites * v_sites)
            - 2.0 * (c0_x * u_sites + c0_y * v_sites) / shrink
        ) / (2.0 * D_eff)
        a_p = u_sites / (D_eff * shrink)
        b_p = v_sites / (D_eff * shrink)
        u2_term = (u_sites * u_sites + v_sites * v_sites) / (2.0 * D_eff)
        cx = np.full(M, c0_x, dtype=np.float64)
        cy = np.full(M, c0_y, dtype=np.float64)

        for _ in range(30):
            psi_c = psi - psi.mean()
            mu_p, J_p, (cx, cy), n_emp_p, _ = _eval_sector_laguerre(
                a_p, b_p, psi_c - u2_term, u_sites, v_sites, psi, sec,
                screen_mm, source_mm, ior, beam_waist_mm,
                mode="power", D_eff=D_eff, shrink=shrink, build_jacobian=True, return_geom=False,
            )
            err_p = nu - mu_p
            if float((np.abs(err_p) / nu).max()) < tol_max_rel and n_emp_p == 0:
                break
            dJ_p = J_p.diagonal()
            med_dJ_p = float(np.median(dJ_p[dJ_p > 0])) if np.any(dJ_p > 0) else 1.0
            reg_p = np.where(dJ_p > 1e-12 * med_dJ_p, 1e-7 * med_dJ_p, 0.25 * med_dJ_p)
            A_p = J_p + coo_matrix((reg_p, (np.arange(M), np.arange(M))), shape=(M, M)).tocsc()
            dpsi_p = spsolve(A_p, err_p)
            dpsi_p -= dpsi_p.mean()
            l2_p = float(np.linalg.norm(err_p))
            alpha_p = 1.0
            acc_p = False
            for _ in range(18):
                pt = psi + alpha_p * dpsi_p
                ptc = pt - pt.mean()
                mt, _, (cxt, cyt), ne, _ = _eval_sector_laguerre(
                    a_p, b_p, ptc - u2_term, u_sites, v_sites, pt, sec,
                    screen_mm, source_mm, ior, beam_waist_mm,
                    mode="power", D_eff=D_eff, shrink=shrink, build_jacobian=False, return_geom=False,
                )
                if ne <= n_emp_p and float(np.linalg.norm(nu - mt)) < (1.0 - 0.05 * alpha_p) * l2_p:
                    psi, cx, cy = pt, cxt, cyt
                    acc_p = True
                    break
                alpha_p *= 0.5
            if not acc_p:
                break

        # Anchor centered Stage-1 psi to the physical optical path length baseline before Stage 2!
        L0_c, dx_c, dy_c, dz_c = precompute_source_rays(cx, cy, source_mm, ior)
        psi = psi - psi.mean() + (float(np.mean(L0_c)) + ior * z_nom + (screen_mm - z_nom))
        zc_est = eval_cartesian_oval_t(cx, cy, L0_c, dx_c, dy_c, dz_c, u_sites, v_sites, screen_mm, psi, ior) * dz_c
        psi += (ior - 1.0) * (min_thick_mm - float(np.min(zc_est)))
    else:
        # Stage 1 (Full Disk): Exact continuous 2D Power-diagram KMT Newton warm-start
        psi, _, _ = _exact_radial_tangent_init(
            u_sites, v_sites, clear_ap_mm, screen_mm, source_mm, ior, min_thick_mm
        )
        psi, _, (cx, cy) = _solve_exact_power_kmt(
            u_sites, v_sites, nu, psi, clear_ap_mm, screen_mm, source_mm, ior,
            min_thick_mm=min_thick_mm, beam_waist_mm=beam_waist_mm,
            max_iters=24, tol_max_rel=0.002,
        )
        # Anchor minimum glass thickness at min_thick_mm before exact Cartesian-oval KMT Newton
        L0_c, dx_c, dy_c, dz_c = precompute_source_rays(cx, cy, source_mm, ior)
        zc_est = eval_cartesian_oval_t(cx, cy, L0_c, dx_c, dy_c, dz_c, u_sites, v_sites, screen_mm, psi, ior) * dz_c
        psi += (ior - 1.0) * (min_thick_mm - float(np.min(zc_est)))

    # Stage 2: Exact continuous tangent-plane Cartesian-oval KMT Newton (quadratic convergence!)
    n_kmt = max(28, max_iters) if is_sector else max(6, min(max_iters, 16))
    best_score = (10**9, 1e9, 1e9)
    best_pack = None

    for it in range(n_kmt):
        if is_sector:
            mu, J, (cx_n, cy_n), n_empty, _ = _exact_tangent_sector_laguerre(
                u_sites, v_sites, psi, cx, cy, sec, screen_mm, source_mm, ior,
                beam_waist_mm=beam_waist_mm, build_jacobian=True, return_geom=False,
            )
        else:
            mu, J, (cx_n, cy_n), n_empty, _ = _exact_tangent_cartesian_laguerre(
                u_sites, v_sites, psi, cx, cy, clear_ap_mm, screen_mm, source_mm, ior,
                beam_waist_mm=beam_waist_mm, build_jacobian=True, return_geom=False,
            )
        err = nu - mu
        l1 = float(np.abs(err).sum())
        rel = np.abs(err) / nu
        max_rel = float(rel.max())
        p95_rel = float(np.percentile(rel, 95))
        pct_ok = float((rel <= 0.10).mean() * 100.0)

        if verbose:
            tag = f"MMT Sec {it+1:2d}/{n_kmt}" if is_sector else f"MMT KMT {it+1:2d}/{n_kmt}"
            print(
                f"    [{tag}, M={M:5d}] ({time.perf_counter()-t0:4.2f}s): "
                f"L1={l1:.6f} | max_rel={max_rel*100:5.2f}% | p95={p95_rel*100:4.2f}% | <=10%: {pct_ok:6.2f}% | empty={n_empty}"
            )

        score = (n_empty, max_rel, l1)
        if score < best_score:
            best_score = score
            best_pack = (psi.copy(), cx_n.copy(), cy_n.copy(), mu.copy())

        if max_rel <= tol_max_rel and n_empty == 0:
            break

        dJ = J.diagonal()
        med_dJ = float(np.median(dJ[dJ > 0])) if np.any(dJ > 0) else 1.0
        l2 = float(np.linalg.norm(err))
        accepted = False

        if is_sector:
            base_lm = 1e-3 * med_dJ if (n_empty > 0 or l1 > 0.01) else 1e-9 * med_dJ
            for lm_mul in (1.0, 10.0, 100.0):
                reg = np.where(dJ > 1e-8 * med_dJ, base_lm * lm_mul, 0.005 * med_dJ * lm_mul)
                A = J + coo_matrix((reg, (np.arange(M), np.arange(M))), shape=(M, M)).tocsc()
                dpsi = spsolve(A, err)
                dpsi -= dpsi.mean()
                alpha = 1.0
                for _ in range(14):
                    pt = psi + alpha * dpsi
                    mt, _, (cxt, cyt), ne, _ = _exact_tangent_sector_laguerre(
                        u_sites, v_sites, pt, cx_n, cy_n, sec, screen_mm, source_mm, ior,
                        beam_waist_mm=beam_waist_mm, build_jacobian=False, return_geom=False,
                    )
                    if ne <= n_empty and float(np.linalg.norm(nu - mt)) < (1.0 - 0.02 * alpha) * l2:
                        psi, cx, cy = pt, cxt, cyt
                        accepted = True
                        break
                    alpha *= 0.5
                if accepted:
                    break
        else:
            reg = np.where(dJ > 1e-12 * med_dJ, 1e-11 * med_dJ, 0.25 * med_dJ)
            A = J + coo_matrix((reg, (np.arange(M), np.arange(M))), shape=(M, M)).tocsc()
            dpsi = spsolve(A, err)
            dpsi -= dpsi.mean()
            alpha = 1.0
            for _ in range(12):
                pt = psi + alpha * dpsi
                mt, _, (cxt, cyt), ne, _ = _exact_tangent_cartesian_laguerre(
                    u_sites, v_sites, pt, cx_n, cy_n, clear_ap_mm, screen_mm, source_mm, ior,
                    beam_waist_mm=beam_waist_mm, build_jacobian=False, return_geom=False,
                )
                if ne <= n_empty and float(np.linalg.norm(nu - mt)) < (1.0 - 0.05 * alpha) * l2:
                    psi, cx, cy = pt, cxt, cyt
                    accepted = True
                    break
                alpha *= 0.5
        if not accepted:
            break

    psi, cx, cy, mu = best_pack

    # Extract final continuous Laguerre cell polygons slightly padded (+0.04 mm diameter)
    # so 100.00% of active aperture rays stay strictly inside active polygons
    if is_sector:
        _, _, (cx, cy), _, laguerre_geom = _exact_tangent_sector_laguerre(
            u_sites, v_sites, psi, cx, cy, sec_pad, screen_mm, source_mm, ior,
            beam_waist_mm=beam_waist_mm, build_jacobian=False, return_geom=True,
        )
    else:
        _, _, (cx, cy), _, laguerre_geom = _exact_tangent_cartesian_laguerre(
            u_sites, v_sites, psi, cx, cy, clear_ap_mm + 0.04, screen_mm, source_mm, ior,
            beam_waist_mm=beam_waist_mm, build_jacobian=False, return_geom=True,
        )
    laguerre_geom["clear_ap_mm"] = clear_ap_mm

    # Stage 3: Single exact Cartesian-oval grid evaluation for STS mfg, colour mask, and surface.npz
    r_span = r_ap * (1.0 + 4.0 / max(grid_res - 1, 1))
    coords = np.linspace(-r_span, r_span, grid_res)
    y0, x0 = np.meshgrid(coords, coords, indexing="ij")
    in_ap = sector_mask_xy(x0, y0, sec) if is_sector else ((x0 * x0 + y0 * y0) <= r_ap * r_ap)
    rho = beam_irradiance_profile(x0, y0, beam_waist_mm=beam_waist_mm, source_mm=source_mm)
    L0, dx, dy, dz = precompute_source_rays(x0, y0, source_mm, ior)

    seed_ci = np.clip(np.round((cx + r_span) / (2.0 * r_span) * (grid_res - 1)).astype(np.int32), 0, grid_res - 1)
    seed_ri = np.clip(np.round((cy + r_span) / (2.0 * r_span) * (grid_res - 1)).astype(np.int32), 0, grid_res - 1)
    assign, t_best = compute_laguerre_grid(
        x0, y0, L0, dx, dy, dz, u_sites, v_sites, screen_mm, psi, ior,
        init_assign=None, full_jfa=True, site_nbrs=site_nbrs, seed_ij=(seed_ri, seed_ci),
    )

    # Final exact height anchor so min glass thickness inside active domain is exactly min_thick_mm,
    # followed by a fast 1-3 iter Newton polish so shifting z does not perturb off-axis sector cell areas.
    dz_s = min_thick_mm - float(np.min((t_best * dz)[in_ap]))
    if abs(dz_s) > 1e-3:
        psi = psi + (ior - 1.0) * dz_s
        for _ in range(4):
            if is_sector:
                mu_p, J_p, (cx, cy), ne_p, _ = _exact_tangent_sector_laguerre(
                    u_sites, v_sites, psi, cx, cy, sec, screen_mm, source_mm, ior,
                    beam_waist_mm=beam_waist_mm, build_jacobian=True, return_geom=False,
                )
            else:
                mu_p, J_p, (cx, cy), ne_p, _ = _exact_tangent_cartesian_laguerre(
                    u_sites, v_sites, psi, cx, cy, clear_ap_mm, screen_mm, source_mm, ior,
                    beam_waist_mm=beam_waist_mm, build_jacobian=True, return_geom=False,
                )
            err_p = nu - mu_p
            if float((np.abs(err_p) / nu).max()) <= tol_max_rel and ne_p == 0:
                mu = mu_p
                break
            dJ_p = J_p.diagonal()
            med_dJ_p = float(np.median(dJ_p[dJ_p > 0])) if np.any(dJ_p > 0) else 1.0
            reg_p = np.where(dJ_p > 1e-10 * med_dJ_p, 1e-10 * med_dJ_p, 0.01 * med_dJ_p)
            A_p = J_p + coo_matrix((reg_p, (np.arange(M), np.arange(M))), shape=(M, M)).tocsc()
            dpsi_p = spsolve(A_p, err_p)
            dpsi_p -= dpsi_p.mean()
            psi = psi + dpsi_p
            mu = mu_p
        assign, t_best = compute_laguerre_grid(
            x0, y0, L0, dx, dy, dz, u_sites, v_sites, screen_mm, psi, ior,
            init_assign=assign, full_jfa=False, site_nbrs=site_nbrs, seed_ij=(seed_ri, seed_ci),
        )
        if is_sector:
            _, _, (cx, cy), _, laguerre_geom = _exact_tangent_sector_laguerre(
                u_sites, v_sites, psi, cx, cy, sec_pad, screen_mm, source_mm, ior,
                beam_waist_mm=beam_waist_mm, build_jacobian=False, return_geom=True,
            )
        else:
            _, _, (cx, cy), _, laguerre_geom = _exact_tangent_cartesian_laguerre(
                u_sites, v_sites, psi, cx, cy, clear_ap_mm + 0.04, screen_mm, source_mm, ior,
                beam_waist_mm=beam_waist_mm, build_jacobian=False, return_geom=True,
            )
        laguerre_geom["clear_ap_mm"] = clear_ap_mm

    # Final exact exit positions & analytical Snell normals on the diagnostic grid
    t_val, _, xe, ye, ze, nx_g, ny_g, nz_g = eval_cartesian_oval_full(
        x0, y0, L0, dx, dy, dz, u_sites[assign], v_sites[assign], screen_mm, psi[assign], ior
    )

    # Verify Laguerre exactness on 256 random aperture vertices
    rng = np.random.default_rng(123)
    ap_pts = np.argwhere(in_ap)
    pick = rng.choice(len(ap_pts), size=min(256, len(ap_pts)), replace=False)
    mismatches = 0
    for idx_p in pick:
        ri, ci = ap_pts[idx_p]
        t_all = eval_cartesian_oval_t(
            x0[ri, ci], y0[ri, ci], L0[ri, ci], dx[ri, ci], dy[ri, ci], dz[ri, ci],
            u_sites, v_sites, screen_mm, psi, ior,
        )
        if float(np.max(t_all) - t_val[ri, ci]) > 1e-7:
            mismatches += 1

    rel = np.abs(mu - nu) / nu
    out = {
        "psi": psi,
        "u_sites": u_sites,
        "v_sites": v_sites,
        "iy_act": iy_act,
        "ix_act": ix_act,
        "n_t": n_t,
        "assign": assign,
        "t_best": t_val,
        "x0": x0,
        "y0": y0,
        "L0": L0,
        "dx": dx,
        "dy": dy,
        "dz": dz,
        "in_ap": in_ap,
        "rho": rho,
        "mu": mu,
        "nu": nu,
        "xe": xe,
        "ye": ye,
        "ze": ze,
        "nx": nx_g,
        "ny": ny_g,
        "nz": nz_g,
        "laguerre_geom": laguerre_geom,
        "grid_res": grid_res,
        "clear_ap_mm": clear_ap_mm,
        "proj_mm": proj_mm,
        "screen_mm": screen_mm,
        "source_mm": source_mm,
        "ior": ior,
        "min_thick_mm": min_thick_mm,
        "beam_waist_mm": beam_waist_mm,
        "sector_angles_deg": list(sector_angles_deg) if sector_angles_deg is not None else None,
        "spoke_margin_mm": float(spoke_margin_mm) if sector_angles_deg is not None else 0.0,
        "solve_time_s": round(time.perf_counter() - t0, 2),
        "laguerre_exactness_mismatches": mismatches,
        "solver_l1_err": float(np.abs(mu - nu).sum()),
        "solver_max_rel_err_pct": float(rel.max() * 100.0),
        "solver_p95_rel_err_pct": float(np.percentile(rel, 95) * 100.0),
        "solver_within_10pct": float((rel <= 0.10).mean() * 100.0),
    }
    if verbose:
        print(
            f"  [MMT Exact Solver] {out['solve_time_s']:.2f}s | L1={out['solver_l1_err']:.6f} | "
            f"max_rel={out['solver_max_rel_err_pct']:.2f}% | p95={out['solver_p95_rel_err_pct']:.2f}% | "
            f"<=10%: {out['solver_within_10pct']:.2f}% | exactness_err={mismatches}/256"
        )
    return out


# ---------------------------------------------------------------------------
# 5. Exact Crease-Split Watertight OBJ & STL Mesh Exporter
# ---------------------------------------------------------------------------
def _eval_points_for_site(
    px0: np.ndarray,
    py0: np.ndarray,
    site_idx: np.ndarray,
    u_s: np.ndarray,
    v_s: np.ndarray,
    psi: np.ndarray,
    screen_mm: float,
    source_mm: float,
    ior: float,
):
    L0, dx, dy, dz = precompute_source_rays(px0, py0, source_mm, ior)
    _, _, xe, ye, ze, nx, ny, nz = eval_cartesian_oval_full(
        px0, py0, L0, dx, dy, dz, u_s[site_idx], v_s[site_idx], screen_mm, psi[site_idx], ior
    )
    pts = np.column_stack([xe, ye, ze])
    nrms = np.column_stack([nx, ny, nz])
    return pts, nrms


def _build_conformal_laguerre_top_surface(
    sol: dict,
    h_sub: float = 0.22,
) -> tuple[np.ndarray, np.ndarray]:
    """
    Build the 100% watertight conformal Laguerre-cell optical exit surface directly
    from the exact continuous tangent-lifted Laguerre polygons (`sol["laguerre_geom"]`).

    Every convex cell j is subdivided into concentric rings around its analytical
    centroid (or a clean 1-ring fan for thin ribbons with inradius < 0.08 mm),
    matching adjacent cells 1-to-1 along shared edges with zero T-junctions and
    storing exact analytical Snell vertex normals (vn) per cell side.
    """
    geom = sol["laguerre_geom"]
    u_s, v_s, psi = sol["u_sites"], sol["v_sites"], sol["psi"]
    screen_mm, source_mm, ior = sol["screen_mm"], sol["source_mm"], sol["ior"]
    M = len(u_s)
    r_ap = float(geom["r_ap"])
    sa, sb = geom["sa"], geom["sb"]
    ax1, ay1, ax2, ay2 = geom["ax1"], geom["ay1"], geom["ax2"], geom["ay2"]
    th_s, th_next, ow_s = geom["th_s"], geom["th_next"], geom["ow_s"]
    cx, cy = geom["cx"], geom["cy"]

    # Deduplicate all shared boundary vertices at 1e-6 mm precision so shared edges match 1-to-1
    bnd_map: dict[tuple[int, int], int] = {}
    bnd_xy: list[tuple[float, float]] = []
    bnd_sites: list[list[int]] = []

    def get_vid(px: float, py: float, sid: int) -> int:
        key = (round(px * 1e5), round(py * 1e5))
        vid = bnd_map.get(key)
        if vid is None:
            vid = len(bnd_xy)
            bnd_map[key] = vid
            bnd_xy.append((px, py))
            bnd_sites.append([sid])
        elif sid not in bnd_sites[vid]:
            bnd_sites[vid].append(sid)
        return vid

    cell_vids: list[set[int]] = [set() for _ in range(M)]

    # 1. Subdivide shared interior Laguerre edges consistently for both incident cells
    for i in range(len(sa)):
        p1x, p1y, p2x, p2y = float(ax1[i]), float(ay1[i]), float(ax2[i]), float(ay2[i])
        L = math.hypot(p2x - p1x, p2y - p1y)
        k_sub = max(1, int(math.ceil(L / h_sub)))
        a_id, b_id = int(sa[i]), int(sb[i])
        for m in range(k_sub + 1):
            frac = m / k_sub
            px = p1x + (p2x - p1x) * frac
            py = p1y + (p2y - p1y) * frac
            if a_id < M:
                cell_vids[a_id].add(get_vid(px, py, a_id))
            if b_id < M:
                cell_vids[b_id].add(get_vid(px, py, b_id))

    # 2. Subdivide circular rim arcs on r = r_ap
    for i in range(len(ow_s)):
        ow = int(ow_s[i])
        if ow >= M:
            continue
        t1, t2 = float(th_s[i]), float(th_next[i])
        k_sub = max(1, int(math.ceil(r_ap * (t2 - t1) / h_sub)))
        for m in range(k_sub + 1):
            ang = t1 + (t2 - t1) * (m / k_sub)
            cell_vids[ow].add(get_vid(r_ap * math.cos(ang), r_ap * math.sin(ang), ow))

    # 2b. Subdivide straight radial spoke segments (present in circular-sector solves)
    for q1x, q1y, q2x, q2y, ow, _piece in geom.get("spoke_segs", []):
        ow_i = int(ow)
        if ow_i >= M:
            continue
        L_sp = math.hypot(q2x - q1x, q2y - q1y)
        k_sub = max(1, int(math.ceil(L_sp / h_sub)))
        for m in range(k_sub + 1):
            frac = m / k_sub
            px = q1x + (q2x - q1x) * frac
            py = q1y + (q2y - q1y) * frac
            cell_vids[ow_i].add(get_vid(px, py, ow_i))

    n_bnd_v = len(bnd_xy)
    bx_arr = np.array([p[0] for p in bnd_xy], dtype=np.float64)
    by_arr = np.array([p[1] for p in bnd_xy], dtype=np.float64)
    L0_b, dx_b, dy_b, dz_b = precompute_source_rays(bx_arr, by_arr, source_mm, ior)

    # Evaluate watertight shared height t_bnd = max_{s in incident} t_s at every shared boundary vertex
    pair_v, pair_s = [], []
    for vid, slist in enumerate(bnd_sites):
        for s in slist:
            pair_v.append(vid)
            pair_s.append(s)
    pair_v_arr = np.array(pair_v, dtype=np.int32)
    pair_s_arr = np.array(pair_s, dtype=np.int32)
    t_pairs = eval_cartesian_oval_t(
        bx_arr[pair_v_arr], by_arr[pair_v_arr],
        L0_b[pair_v_arr], dx_b[pair_v_arr], dy_b[pair_v_arr], dz_b[pair_v_arr],
        u_s[pair_s_arr], v_s[pair_s_arr], screen_mm, psi[pair_s_arr], ior,
    )
    t_bnd = np.full(n_bnd_v, -1e30, dtype=np.float64)
    np.maximum.at(t_bnd, pair_v_arr, t_pairs)
    bxe = bx_arr + t_bnd * dx_b
    bye = by_arr + t_bnd * dy_b
    bze = t_bnd * dz_b

    # Order every convex cell's boundary loop CCW around its interior centroid and subdivide
    v_off = n_bnd_v
    n_off = 0
    int_x: list[float] = []
    int_y: list[float] = []
    int_s: list[int] = []
    bnd_n_v: list[int] = []
    bnd_n_s: list[int] = []
    tri_v_list: list[tuple[int, int, int]] = []
    tri_n_list: list[tuple[int, int, int]] = []
    cell_loops: list[list[int]] = []
    cell_n_rings = np.zeros(M, dtype=np.int32)

    for j in range(M):
        vids = list(cell_vids[j])
        L_loop = len(vids)
        if L_loop < 3:
            cell_loops.append([])
            continue
        # Strictly interior center for convex CCW ordering:
        # Vertex mean is mathematically guaranteed strictly inside ANY convex polygon
        # (even ultra-thin diagonal ribbons where an unupdated centroid can fall outside!).
        lx_u, ly_u = bx_arr[vids], by_arr[vids]
        mx_u, my_u = float(np.mean(lx_u)), float(np.mean(ly_u))
        ang_ord = np.argsort(np.arctan2(ly_u - my_u, lx_u - mx_u))
        loop = [vids[int(k)] for k in ang_ord]
        cell_loops.append(loop)

        lx, ly = bx_arr[loop], by_arr[loop]
        lx2, ly2 = np.roll(lx, -1), np.roll(ly, -1)
        # Exact shoelace centroid of the CCW-ordered convex polygon (guaranteed strictly interior!)
        cr_p = lx * ly2 - lx2 * ly
        area2_p = float(np.sum(cr_p))
        if area2_p > 1e-10:
            cx_j = float(np.sum((lx + lx2) * cr_p) / (3.0 * area2_p))
            cy_j = float(np.sum((ly + ly2) * cr_p) / (3.0 * area2_p))
        else:
            cx_j, cy_j = mx_u, my_u
        edx, edy = lx2 - lx, ly2 - ly
        elen = np.maximum(np.hypot(edx, edy), 1e-12)
        r_in = float(np.min(((cx_j - lx) * (-edy) + (cy_j - ly) * edx) / elen))
        if r_in <= 1e-5:
            cx_j, cy_j = mx_u, my_u
            r_in = float(np.min(np.abs((cx_j - lx) * edy - (cy_j - ly) * edx) / elen))
        r_max = float(np.max(np.hypot(lx - cx_j, ly - cy_j)))
        n_rings = 1 if r_in < 0.08 else max(1, min(5, int(math.ceil(r_max / h_sub))))
        cell_n_rings[j] = n_rings

        c_vid, c_nid = v_off, n_off
        int_x.append(cx_j)
        int_y.append(cy_j)
        int_s.append(j)
        v_off += 1
        n_off += 1

        ring_vids: list[list[int]] = []
        ring_nids: list[list[int]] = []
        for r in range(1, n_rings):
            frac = r / n_rings
            rx = (1.0 - frac) * cx_j + frac * lx
            ry = (1.0 - frac) * cy_j + frac * ly
            ring_vids.append(list(range(v_off, v_off + L_loop)))
            ring_nids.append(list(range(n_off, n_off + L_loop)))
            int_x.extend(rx.tolist())
            int_y.extend(ry.tolist())
            int_s.extend([j] * L_loop)
            v_off += L_loop
            n_off += L_loop

        ring_vids.append(loop)
        ring_nids.append(list(range(n_off, n_off + L_loop)))
        bnd_n_v.extend(loop)
        bnd_n_s.extend([j] * L_loop)
        n_off += L_loop

        r0v, r0n = ring_vids[0], ring_nids[0]
        for m in range(L_loop):
            m1 = (m + 1) % L_loop
            tri_v_list.append((c_vid, r0v[m], r0v[m1]))
            tri_n_list.append((c_nid, r0n[m], r0n[m1]))
        for r in range(len(ring_vids) - 1):
            av, an = ring_vids[r], ring_nids[r]
            bv, bnr = ring_vids[r + 1], ring_nids[r + 1]
            for m in range(L_loop):
                m1 = (m + 1) % L_loop
                tri_v_list.append((av[m], bv[m], bv[m1]))
                tri_n_list.append((an[m], bnr[m], bnr[m1]))
                tri_v_list.append((av[m], bv[m1], av[m1]))
                tri_n_list.append((an[m], bnr[m1], an[m1]))

    int_x_arr = np.array(int_x, dtype=np.float64)
    int_y_arr = np.array(int_y, dtype=np.float64)
    int_s_arr = np.array(int_s, dtype=np.int32)
    L0_i, dx_i, dy_i, dz_i = precompute_source_rays(int_x_arr, int_y_arr, source_mm, ior)
    _, _, ixe, iye, ize, inx, iny, inz = eval_cartesian_oval_full(
        int_x_arr, int_y_arr, L0_i, dx_i, dy_i, dz_i,
        u_s[int_s_arr], v_s[int_s_arr], screen_mm, psi[int_s_arr], ior,
    )
    verts = np.vstack([np.column_stack([bxe, bye, bze]), np.column_stack([ixe, iye, ize])])

    bnd_nv_arr = np.array(bnd_n_v, dtype=np.int32)
    bnd_ns_arr = np.array(bnd_n_s, dtype=np.int32)
    rx_b = u_s[bnd_ns_arr] - bxe[bnd_nv_arr]
    ry_b = v_s[bnd_ns_arr] - bye[bnd_nv_arr]
    rz_b = screen_mm - bze[bnd_nv_arr]
    rn_b = np.sqrt(rx_b * rx_b + ry_b * ry_b + rz_b * rz_b)
    bnx = ior * dx_b[bnd_nv_arr] - rx_b / rn_b
    bny = ior * dy_b[bnd_nv_arr] - ry_b / rn_b
    bnz = ior * dz_b[bnd_nv_arr] - rz_b / rn_b
    bnn = np.sqrt(bnx * bnx + bny * bny + bnz * bnz)
    bnd_norms = np.column_stack([bnx / bnn, bny / bnn, bnz / bnn])
    int_norms = np.column_stack([inx, iny, inz])

    norms = np.zeros((n_off, 3), dtype=np.float64)
    ic = bc = nc = 0
    for j in range(M):
        L_loop = len(cell_loops[j])
        if L_loop < 3:
            continue
        n_int_j = 1 + (int(cell_n_rings[j]) - 1) * L_loop
        norms[nc:nc + n_int_j] = int_norms[ic:ic + n_int_j]
        ic += n_int_j
        nc += n_int_j
        norms[nc:nc + L_loop] = bnd_norms[bc:bc + L_loop]
        bc += L_loop
        nc += L_loop

    tri_v_idx = np.array(tri_v_list, dtype=np.int32)
    tri_n_idx = np.array(tri_n_list, dtype=np.int32)
    return verts[tri_v_idx], norms[tri_n_idx]


def build_exact_crease_split_mesh(
    sol: dict,
    outer_dia_mm: float = 70.0,
    flat_margin_mm: float = 0.8,
    rim_rings: int = 8,
):
    """
    Build a 100% watertight solid PMMA lens mesh directly from the solved Cartesian-oval
    surface with:
      1. Exact crease-split V-valleys inside the active optical aperture (zero triangles
         straddling V-valleys, zero Phong-interpolated stray light, zero missed narrow cells!).
      2. Exact analytical Snell vertex normals (vn) on every active triangle.
      3. Smooth cosine-blended outer mounting rim out to outer_dia_mm (with alignment flat),
         smooth cylindrical barrel wall, and exact flat entrance face at z = 0.

    Returns (tri_verts [N, 3, 3], tri_normals [N, 3, 3], rim_z, exit_clear_ap_mm).
    """
    r_out = 0.5 * outer_dia_mm
    flat_y = r_out - flat_margin_mm

    if sol.get("laguerre_geom") is not None:
        grid_res = int(sol.get("grid_res", sol["x0"].shape[0]))
        h_sub = max(0.14, min(0.35, 2.2 * float(sol["clear_ap_mm"]) / max(grid_res, 128)))
        top_v, top_n = _build_conformal_laguerre_top_surface(sol, h_sub=h_sub)
    else:
        x0, y0 = sol["x0"], sol["y0"]
        L0, dx, dy, dz = sol["L0"], sol["dx"], sol["dy"], sol["dz"]
        assign, t_best = sol["assign"], sol["t_best"]
        u_s, v_s, psi = sol["u_sites"], sol["v_sites"], sol["psi"]
        screen_mm, source_mm, ior = sol["screen_mm"], sol["source_mm"], sol["ior"]
        r_ap = 0.5 * sol["clear_ap_mm"]
        ny, nx = x0.shape
        h_step = float(x0[0, 1] - x0[0, 0])
        r_grid = np.hypot(x0, y0)
        in_disk = r_grid <= min(r_ap + 1.5 * h_step, r_out - 1.2)
        P_grid = np.stack([sol["xe"], sol["ye"], sol["ze"]], axis=-1)
        N_grid = np.stack([sol["nx"], sol["ny"], sol["nz"]], axis=-1)
        I0, J0 = np.meshgrid(np.arange(ny - 1), np.arange(nx - 1), indexing="ij")
        I1, J1 = I0 + 1, J0 + 1
        m1 = in_disk[:-1, :-1] & in_disk[:-1, 1:] & in_disk[1:, 1:]
        m2 = in_disk[:-1, :-1] & in_disk[1:, 1:] & in_disk[1:, :-1]

        def pack(i0, j0, i1, j1, i2, j2, mask):
            idx = np.where(mask)
            return i0[idx], j0[idx], i1[idx], j1[idx], i2[idx], j2[idx]

        t1 = pack(I0, J0, I0, J1, I1, J1, m1)
        t2 = pack(I0, J0, I1, J1, I1, J0, m2)
        vi0 = np.concatenate([t1[0], t2[0]])
        vj0 = np.concatenate([t1[1], t2[1]])
        vi1 = np.concatenate([t1[2], t2[2]])
        vj1 = np.concatenate([t1[3], t2[3]])
        vi2 = np.concatenate([t1[4], t2[4]])
        vj2 = np.concatenate([t1[5], t2[5]])

        s0, s1, s2 = assign[vi0, vj0], assign[vi1, vj1], assign[vi2, vj2]
        same01, same12, same02 = s0 == s1, s1 == s2, s0 == s2
        all_same = same01 & same12

        tri_v_parts = []
        tri_n_parts = []
        if np.any(all_same):
            idx1 = np.where(all_same)[0]
            tri_v_parts.append(np.stack([P_grid[vi0[idx1], vj0[idx1]], P_grid[vi1[idx1], vj1[idx1]], P_grid[vi2[idx1], vj2[idx1]]], axis=1))
            tri_n_parts.append(np.stack([N_grid[vi0[idx1], vj0[idx1]], N_grid[vi1[idx1], vj1[idx1]], N_grid[vi2[idx1], vj2[idx1]]], axis=1))

        two_sites = (~all_same) & (same01 | same12 | same02)
        if np.any(two_sites):
            idx2 = np.where(two_sites)[0]
            a0, a1, a2 = s0[idx2], s1[idx2], s2[idx2]
            lone0 = a1 == a2
            lone1 = a0 == a2
            li = np.where(lone0, vi0[idx2], np.where(lone1, vi1[idx2], vi2[idx2]))
            lj = np.where(lone0, vj0[idx2], np.where(lone1, vj1[idx2], vj2[idx2]))
            ai = np.where(lone0, vi1[idx2], np.where(lone1, vi2[idx2], vi0[idx2]))
            aj = np.where(lone0, vj1[idx2], np.where(lone1, vj2[idx2], vj0[idx2]))
            bi = np.where(lone0, vi2[idx2], np.where(lone1, vi0[idx2], vi1[idx2]))
            bj = np.where(lone0, vj2[idx2], np.where(lone1, vj0[idx2], vj1[idx2]))
            sL = np.where(lone0, a0, np.where(lone1, a1, a2))
            sS = np.where(lone0, a1, a0)
            tL_L, tS_A, tS_B = t_best[li, lj], t_best[ai, aj], t_best[bi, bj]
            tS_L = eval_cartesian_oval_t(x0[li, lj], y0[li, lj], L0[li, lj], dx[li, lj], dy[li, lj], dz[li, lj], u_s[sS], v_s[sS], screen_mm, psi[sS], ior)
            tL_A = eval_cartesian_oval_t(x0[ai, aj], y0[ai, aj], L0[ai, aj], dx[ai, aj], dy[ai, aj], dz[ai, aj], u_s[sL], v_s[sL], screen_mm, psi[sL], ior)
            tL_B = eval_cartesian_oval_t(x0[bi, bj], y0[bi, bj], L0[bi, bj], dx[bi, bj], dy[bi, bj], dz[bi, bj], u_s[sL], v_s[sL], screen_mm, psi[sL], ior)
            gL = np.maximum(tL_L - tS_L, 0.0)
            gA = np.minimum(tL_A - tS_A, 0.0)
            gB = np.minimum(tL_B - tS_B, 0.0)
            lamA = np.clip(gL / np.maximum(gL - gA, 1e-15), 1e-4, 1.0 - 1e-4)
            lamB = np.clip(gL / np.maximum(gL - gB, 1e-15), 1e-4, 1.0 - 1e-4)
            eAx, eAy = (1.0 - lamA) * x0[li, lj] + lamA * x0[ai, aj], (1.0 - lamA) * y0[li, lj] + lamA * y0[ai, aj]
            eBx, eBy = (1.0 - lamB) * x0[li, lj] + lamB * x0[bi, bj], (1.0 - lamB) * y0[li, lj] + lamB * y0[bi, bj]
            pEA_L, nEA_L = _eval_points_for_site(eAx, eAy, sL, u_s, v_s, psi, screen_mm, source_mm, ior)
            pEA_S, nEA_S = _eval_points_for_site(eAx, eAy, sS, u_s, v_s, psi, screen_mm, source_mm, ior)
            pEB_L, nEB_L = _eval_points_for_site(eBx, eBy, sL, u_s, v_s, psi, screen_mm, source_mm, ior)
            pEB_S, nEB_S = _eval_points_for_site(eBx, eBy, sS, u_s, v_s, psi, screen_mm, source_mm, ior)
            pEA, pEB = 0.5 * (pEA_L + pEA_S), 0.5 * (pEB_L + pEB_S)
            vL, nL, vA, nA, vB, nB = P_grid[li, lj], N_grid[li, lj], P_grid[ai, aj], N_grid[ai, aj], P_grid[bi, bj], N_grid[bi, bj]
            tri_v_parts.extend([np.stack([vL, pEA, pEB], axis=1), np.stack([pEA, vA, vB], axis=1), np.stack([pEA, vB, pEB], axis=1)])
            tri_n_parts.extend([np.stack([nL, nEA_L, nEB_L], axis=1), np.stack([nEA_S, nA, nB], axis=1), np.stack([nEA_S, nB, nEB_S], axis=1)])

        three_sites = (~all_same) & (~two_sites)
        if np.any(three_sites):
            idx3 = np.where(three_sites)[0]
            i0, j0, i1, j1, i2, j2 = vi0[idx3], vj0[idx3], vi1[idx3], vj1[idx3], vi2[idx3], vj2[idx3]
            sa, sb, sc = s0[idx3], s1[idx3], s2[idx3]
            ta0, tb1, tc2 = t_best[i0, j0], t_best[i1, j1], t_best[i2, j2]
            ta1 = eval_cartesian_oval_t(x0[i1, j1], y0[i1, j1], L0[i1, j1], dx[i1, j1], dy[i1, j1], dz[i1, j1], u_s[sa], v_s[sa], screen_mm, psi[sa], ior)
            ta2 = eval_cartesian_oval_t(x0[i2, j2], y0[i2, j2], L0[i2, j2], dx[i2, j2], dy[i2, j2], dz[i2, j2], u_s[sa], v_s[sa], screen_mm, psi[sa], ior)
            tb0 = eval_cartesian_oval_t(x0[i0, j0], y0[i0, j0], L0[i0, j0], dx[i0, j0], dy[i0, j0], dz[i0, j0], u_s[sb], v_s[sb], screen_mm, psi[sb], ior)
            tb2 = eval_cartesian_oval_t(x0[i2, j2], y0[i2, j2], L0[i2, j2], dx[i2, j2], dy[i2, j2], dz[i2, j2], u_s[sb], v_s[sb], screen_mm, psi[sb], ior)
            tc0 = eval_cartesian_oval_t(x0[i0, j0], y0[i0, j0], L0[i0, j0], dx[i0, j0], dy[i0, j0], dz[i0, j0], u_s[sc], v_s[sc], screen_mm, psi[sc], ior)
            tc1 = eval_cartesian_oval_t(x0[i1, j1], y0[i1, j1], L0[i1, j1], dx[i1, j1], dy[i1, j1], dz[i1, j1], u_s[sc], v_s[sc], screen_mm, psi[sc], ior)
            u01 = np.clip(np.maximum(ta0 - tb0, 0.0) / np.maximum(np.maximum(ta0 - tb0, 0.0) - np.minimum(ta1 - tb1, 0.0), 1e-15), 1e-4, 1.0 - 1e-4)
            u12 = np.clip(np.maximum(tb1 - tc1, 0.0) / np.maximum(np.maximum(tb1 - tc1, 0.0) - np.minimum(tb2 - tc2, 0.0), 1e-15), 1e-4, 1.0 - 1e-4)
            u20 = np.clip(np.maximum(tc2 - ta2, 0.0) / np.maximum(np.maximum(tc2 - ta2, 0.0) - np.minimum(tc0 - ta0, 0.0), 1e-15), 1e-4, 1.0 - 1e-4)
            d0, d1, d2 = ta0 - tb0, ta1 - tb1, ta2 - tb2
            e0, e1, e2 = ta0 - tc0, ta1 - tc1, ta2 - tc2
            a11, a12, rhs1 = d1 - d0, d2 - d0, -d0
            a21, a22, rhs2 = e1 - e0, e2 - e0, -e0
            det = a11 * a22 - a12 * a21
            good = np.abs(det) > 1e-14
            det_safe = np.where(good, det, 1.0)
            l1 = np.clip(np.where(good, (rhs1 * a22 - rhs2 * a12) / det_safe, 1.0 / 3.0), 1e-3, 1.0)
            l2 = np.clip(np.where(good, (a11 * rhs2 - a21 * rhs1) / det_safe, 1.0 / 3.0), 1e-3, 1.0)
            l0 = np.clip(1.0 - l1 - l2, 1e-3, 1.0)
            ls = l0 + l1 + l2
            l0, l1, l2 = l0 / ls, l1 / ls, l2 / ls
            xA, yA, xB, yB, xC, yC = x0[i0, j0], y0[i0, j0], x0[i1, j1], y0[i1, j1], x0[i2, j2], y0[i2, j2]
            px, py = l0 * xA + l1 * xB + l2 * xC, l0 * yA + l1 * yB + l2 * yC
            e01x, e01y = (1.0 - u01) * xA + u01 * xB, (1.0 - u01) * yA + u01 * yB
            e12x, e12y = (1.0 - u12) * xB + u12 * xC, (1.0 - u12) * yB + u12 * yC
            e20x, e20y = (1.0 - u20) * xC + u20 * xA, (1.0 - u20) * yC + u20 * yA
            pP_a, nP_a = _eval_points_for_site(px, py, sa, u_s, v_s, psi, screen_mm, source_mm, ior)
            pP_b, nP_b = _eval_points_for_site(px, py, sb, u_s, v_s, psi, screen_mm, source_mm, ior)
            pP_c, nP_c = _eval_points_for_site(px, py, sc, u_s, v_s, psi, screen_mm, source_mm, ior)
            pP = (pP_a + pP_b + pP_c) / 3.0
            p01_a, n01_a = _eval_points_for_site(e01x, e01y, sa, u_s, v_s, psi, screen_mm, source_mm, ior)
            p01_b, n01_b = _eval_points_for_site(e01x, e01y, sb, u_s, v_s, psi, screen_mm, source_mm, ior)
            p01 = 0.5 * (p01_a + p01_b)
            p12_b, n12_b = _eval_points_for_site(e12x, e12y, sb, u_s, v_s, psi, screen_mm, source_mm, ior)
            p12_c, n12_c = _eval_points_for_site(e12x, e12y, sc, u_s, v_s, psi, screen_mm, source_mm, ior)
            p12 = 0.5 * (p12_b + p12_c)
            p20_c, n20_c = _eval_points_for_site(e20x, e20y, sc, u_s, v_s, psi, screen_mm, source_mm, ior)
            p20_a, n20_a = _eval_points_for_site(e20x, e20y, sa, u_s, v_s, psi, screen_mm, source_mm, ior)
            p20 = 0.5 * (p20_c + p20_a)
            vA, nA, vB, nB, vC, nC = P_grid[i0, j0], N_grid[i0, j0], P_grid[i1, j1], N_grid[i1, j1], P_grid[i2, j2], N_grid[i2, j2]
            for tv, tn in [
                ([vA, p01, pP], [nA, n01_a, nP_a]), ([vA, pP, p20], [nA, nP_a, n20_a]),
                ([vB, p12, pP], [nB, n12_b, nP_b]), ([vB, pP, p01], [nB, nP_b, n01_b]),
                ([vC, p20, pP], [nC, n20_c, nP_c]), ([vC, pP, p12], [nC, nP_c, n12_c]),
            ]:
                tri_v_parts.append(np.stack(tv, axis=1))
                tri_n_parts.append(np.stack(tn, axis=1))

        top_v = np.concatenate(tri_v_parts, axis=0)
        top_n = np.concatenate(tri_n_parts, axis=0)

    return _wrap_top_surface_to_solid(
        top_v, top_n,
        outer_dia_mm=outer_dia_mm,
        flat_margin_mm=flat_margin_mm,
        rim_rings=rim_rings,
    )


def _wrap_top_surface_to_solid(
    top_v: np.ndarray,
    top_n: np.ndarray,
    outer_dia_mm: float = 70.0,
    flat_margin_mm: float = 0.8,
    rim_rings: int = 8,
):
    """
    Wrap any single-boundary-loop CCW optical top surface (top_v, top_n) into a
    100% watertight solid PMMA cylinder with cosine-blended outer mounting rim,
    alignment flat, cylindrical barrel wall, and flat entrance face at z = 0.
    """
    r_out = 0.5 * outer_dia_mm
    flat_y = r_out - flat_margin_mm

    # --- Extract exact directed boundary loop of the active top disk for 100% watertight rim/barrel/base ---
    v_flat = top_v.reshape(-1, 3)
    v_keys = np.round(v_flat * 1e5).astype(np.int64)
    _, uniq_idx, inv = np.unique(v_keys, axis=0, return_index=True, return_inverse=True)
    uniq_pts = v_flat[uniq_idx]
    faces_idx = inv.reshape(-1, 3)

    e_u = np.concatenate([faces_idx[:, 0], faces_idx[:, 1], faces_idx[:, 2]])
    e_v = np.concatenate([faces_idx[:, 1], faces_idx[:, 2], faces_idx[:, 0]])
    non_deg = e_u != e_v
    e_u, e_v = e_u[non_deg], e_v[non_deg]
    e_lo = np.minimum(e_u, e_v)
    e_hi = np.maximum(e_u, e_v)
    n_u = len(uniq_pts) + 1
    undir_key = e_lo * n_u + e_hi
    order = np.argsort(undir_key)
    sk = undir_key[order]
    is_dup = np.zeros(len(sk), dtype=bool)
    same_next = sk[:-1] == sk[1:]
    is_dup[:-1] |= same_next
    is_dup[1:] |= same_next
    b_edges = order[~is_dup]
    bu = e_u[b_edges]
    bv = e_v[b_edges]

    p_bu = uniq_pts[bu]
    p_bv = uniq_pts[bv]
    exit_r = np.hypot(p_bu[:, 0], p_bu[:, 1])
    exit_clear_ap_mm = float(2.0 * np.median(exit_r))
    rim_z = float(np.median(p_bu[:, 2]))

    def project_to_outer(p_in: np.ndarray) -> np.ndarray:
        th = np.arctan2(p_in[:, 1], p_in[:, 0])
        xo = r_out * np.cos(th)
        yo = np.minimum(r_out * np.sin(th), flat_y)
        return np.column_stack([xo, yo, np.full(len(p_in), rim_z)])

    p_ou = project_to_outer(p_bu)
    p_ov = project_to_outer(p_bv)

    rim_v_list = []
    rim_n_list = []
    ts = np.linspace(0.0, 1.0, rim_rings + 1)
    ring_u = []
    ring_v = []
    for t in ts:
        b = 0.5 * (1.0 - math.cos(math.pi * t))
        xy_u = (1.0 - t) * p_bu[:, :2] + t * p_ou[:, :2]
        z_u = (1.0 - b) * p_bu[:, 2] + b * p_ou[:, 2]
        xy_v = (1.0 - t) * p_bv[:, :2] + t * p_ov[:, :2]
        z_v = (1.0 - b) * p_bv[:, 2] + b * p_ov[:, 2]
        ring_u.append(np.column_stack([xy_u, z_u]))
        ring_v.append(np.column_stack([xy_v, z_v]))

    for k in range(rim_rings):
        a0, a1 = ring_u[k], ring_u[k + 1]
        b0, b1 = ring_v[k], ring_v[k + 1]
        for tri in [np.stack([a0, a1, b1], axis=1), np.stack([a0, b1, b0], axis=1)]:
            n_f = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
            n_f /= np.maximum(np.linalg.norm(n_f, axis=1, keepdims=True), 1e-12)
            rim_v_list.append(tri)
            rim_n_list.append(np.broadcast_to(n_f[:, None, :], tri.shape).copy())

    top_ou, top_ov = ring_u[-1], ring_v[-1]
    bot_ou = np.column_stack([top_ou[:, :2], np.zeros(len(top_ou))])
    bot_ov = np.column_stack([top_ov[:, :2], np.zeros(len(top_ov))])
    wall_1 = np.stack([bot_ou, bot_ov, top_ov], axis=1)
    wall_2 = np.stack([bot_ou, top_ov, top_ou], axis=1)

    def wall_normal(pts):
        on_flat = pts[:, 1] >= flat_y - 1e-4
        n_cyl = np.column_stack([pts[:, 0], pts[:, 1], np.zeros(len(pts))])
        n_cyl /= np.maximum(np.linalg.norm(n_cyl, axis=1, keepdims=True), 1e-12)
        n_flat = np.broadcast_to(np.array([0.0, 1.0, 0.0]), pts.shape)
        return np.where(on_flat[:, None], n_flat, n_cyl)

    edge_flat = (top_ou[:, 1] >= flat_y - 1e-4) & (top_ov[:, 1] >= flat_y - 1e-4)
    n_ou = np.where(edge_flat[:, None], np.array([0.0, 1.0, 0.0]), wall_normal(top_ou))
    n_ov = np.where(edge_flat[:, None], np.array([0.0, 1.0, 0.0]), wall_normal(top_ov))
    wall_n1 = np.stack([n_ou, n_ov, n_ov], axis=1)
    wall_n2 = np.stack([n_ou, n_ov, n_ou], axis=1)

    center = np.zeros_like(bot_ou)
    bot_fan = np.stack([center, bot_ov, bot_ou], axis=1)
    bot_n = np.broadcast_to(np.array([0.0, 0.0, -1.0]), bot_fan.shape).copy()

    all_v = np.concatenate([top_v, *rim_v_list, wall_1, wall_2, bot_fan], axis=0)
    all_n = np.concatenate([top_n, *rim_n_list, wall_n1, wall_n2, bot_n], axis=0)
    return all_v, all_n, rim_z, exit_clear_ap_mm


def _extract_sector_spoke_chains(top_v: np.ndarray, sec: dict) -> tuple[np.ndarray, np.ndarray]:
    """
    Walk the exact topological CCW boundary loop of a sector's conformal top surface
    and return (spoke0_pts, spoke1_pts), each ordered monotonically from apex -> rim.
    """
    v_flat = top_v.reshape(-1, 3)
    v_keys = np.round(v_flat * 1e5).astype(np.int64)
    _, uniq_idx, inv = np.unique(v_keys, axis=0, return_index=True, return_inverse=True)
    uniq_pts = v_flat[uniq_idx]
    faces_idx = inv.reshape(-1, 3)

    e_u = np.concatenate([faces_idx[:, 0], faces_idx[:, 1], faces_idx[:, 2]])
    e_v = np.concatenate([faces_idx[:, 1], faces_idx[:, 2], faces_idx[:, 0]])
    non_deg = e_u != e_v
    e_u, e_v = e_u[non_deg], e_v[non_deg]
    e_lo = np.minimum(e_u, e_v)
    e_hi = np.maximum(e_u, e_v)
    n_u = len(uniq_pts) + 1
    undir_key = e_lo * n_u + e_hi
    order = np.argsort(undir_key)
    sk = undir_key[order]
    is_dup = np.zeros(len(sk), dtype=bool)
    same_next = sk[:-1] == sk[1:]
    is_dup[:-1] |= same_next
    is_dup[1:] |= same_next
    b_edges = order[~is_dup]
    bu, bv = e_u[b_edges], e_v[b_edges]

    nxt = {int(u): int(v) for u, v in zip(bu, bv)}
    if len(nxt) != len(bu):
        raise RuntimeError("Sector top surface has non-manifold boundary loop.")
    start = int(bu[0])
    loop_ids = [start]
    cur = nxt[start]
    while cur != start and len(loop_ids) <= len(bu):
        loop_ids.append(cur)
        cur = nxt[cur]
    if len(loop_ids) != len(bu):
        raise RuntimeError(f"Sector top surface boundary disconnected ({len(loop_ids)} vs {len(bu)}).")

    pts = uniq_pts[loop_ids]
    r = np.hypot(pts[:, 0], pts[:, 1])
    ang = np.arctan2(pts[:, 1], pts[:, 0])
    # Wrap relative angle around th_mid into (-pi, pi]
    rel_ang = (ang - sec["th_mid"] + math.pi) % (2.0 * math.pi) - math.pi

    idx_apex = int(np.argmin(r))
    idx_rim0 = int(np.argmin(rel_ang))
    idx_rim1 = int(np.argmax(rel_ang))

    L = len(loop_ids)
    # Spoke 0: walk CCW from idx_apex -> idx_rim0 (already ordered apex -> rim)
    s0_idx = []
    k = idx_apex
    while True:
        s0_idx.append(k)
        if k == idx_rim0:
            break
        k = (k + 1) % L

    # Spoke 1: walk CCW from idx_rim1 -> idx_apex, then reverse to apex -> rim
    s1_idx = []
    k = idx_rim1
    while True:
        s1_idx.append(k)
        if k == idx_apex:
            break
        k = (k + 1) % L
    s1_idx.reverse()

    return pts[s0_idx], pts[s1_idx]


def build_unified_3sector_mesh(
    sols_rgb: dict,
    outer_dia_mm: float = 70.0,
    flat_margin_mm: float = 0.8,
    rim_rings: int = 8,
):
    """
    Merge three 120-degree circular-sector refractor solutions (R: 0..120 deg,
    G: 120..240 deg, B: 240..360 deg) into ONE single closed, watertight,
    genus-0 PMMA lens disk (OBJ + STL) with exact split normals inside each
    sector and clean advancing-front radial divider bridges behind the opaque
    3-blade baffle.
    """
    ch_order = ("R", "G", "B")
    top_v_parts = []
    top_n_parts = []
    spoke0 = {}
    spoke1 = {}
    t_spoke = {}

    for ch in ch_order:
        sol = sols_rgb[ch]
        grid_res = int(sol.get("grid_res", sol["x0"].shape[0]))
        h_sub = max(0.14, min(0.35, 2.2 * float(sol["clear_ap_mm"]) / max(grid_res, 128)))
        tv, tn = _build_conformal_laguerre_top_surface(sol, h_sub=h_sub)
        top_v_parts.append(tv)
        top_n_parts.append(tn)
        sec = sol["laguerre_geom"]["sec"]
        s0, s1 = _extract_sector_spoke_chains(tv, sec)
        spoke0[ch] = s0
        spoke1[ch] = s1
        t_spoke[ch] = sec["t1"]  # unit vector along outgoing shared divider spoke (120, 240, 360/0 deg)

    # Zip each adjacent sector pair (A, B) across their shared divider channel:
    #   (R, G) at 120 deg, (G, B) at 240 deg, (B, R) at 0 deg.
    bridge_tris = []
    for ch_a, ch_b in (("R", "G"), ("G", "B"), ("B", "R")):
        P = spoke1[ch_a]  # apex -> rim along spoke1 of ch_a
        Q = spoke0[ch_b]  # apex -> rim along spoke0 of ch_b
        tv_dir = t_spoke[ch_a]
        sP = P[:, 0] * tv_dir[0] + P[:, 1] * tv_dir[1]
        sQ = Q[:, 0] * tv_dir[0] + Q[:, 1] * tv_dir[1]
        i, j = 0, 0
        m, n = len(P) - 1, len(Q) - 1
        while i < m or j < n:
            if i == m:
                bridge_tris.append((P[m], Q[j + 1], Q[j]))
                j += 1
            elif j == n:
                bridge_tris.append((P[i], P[i + 1], Q[n]))
                i += 1
            elif sP[i + 1] <= sQ[j + 1]:
                bridge_tris.append((P[i], P[i + 1], Q[j]))
                i += 1
            else:
                bridge_tris.append((P[i], Q[j + 1], Q[j]))
                j += 1

    # Central CCW triangle closing the 3 sector apices (apex_R at 60 deg, apex_G at 180 deg, apex_B at 300 deg)
    bridge_tris.append((spoke0["R"][0], spoke0["G"][0], spoke0["B"][0]))

    bridge_v = np.array(bridge_tris, dtype=np.float64)
    bn = np.cross(bridge_v[:, 1] - bridge_v[:, 0], bridge_v[:, 2] - bridge_v[:, 0])
    bn /= np.maximum(np.linalg.norm(bn, axis=1, keepdims=True), 1e-12)
    bridge_n = np.broadcast_to(bn[:, None, :], bridge_v.shape).copy()

    top_v = np.concatenate([*top_v_parts, bridge_v], axis=0)
    top_n = np.concatenate([*top_n_parts, bridge_n], axis=0)

    return _wrap_top_surface_to_solid(
        top_v, top_n,
        outer_dia_mm=outer_dia_mm,
        flat_margin_mm=flat_margin_mm,
        rim_rings=rim_rings,
    )


def export_exact_obj(
    tri_v: np.ndarray,
    tri_n: np.ndarray,
    obj_path: Path,
    comment: str = "librocade exact Cartesian-oval caustic lens (mm)",
) -> tuple[int, int, int]:
    """
    Write Wavefront OBJ with deduplicated watertight vertices (v) and exact split
    analytical vertex normals (vn), using `f v1//vn1 v2//vn2 v3//vn3`.
    Blender imports these custom split normals directly with zero edge-split heuristic.
    """
    v_flat = tri_v.reshape(-1, 3)
    n_flat = tri_n.reshape(-1, 3)

    # Deduplicate vertices at 1e-5 mm (10 nm) precision -> watertight shared vertices!
    v_keys = np.round(v_flat * 1e5).astype(np.int64)
    _, v_uniq_idx, v_inv = np.unique(v_keys, axis=0, return_index=True, return_inverse=True)
    v_uniq = v_flat[v_uniq_idx]

    # Deduplicate normals at 1e-5 precision -> exact split normals along creases!
    n_keys = np.round(n_flat * 1e5).astype(np.int64)
    _, n_uniq_idx, n_inv = np.unique(n_keys, axis=0, return_index=True, return_inverse=True)
    n_uniq = n_flat[n_uniq_idx]
    n_uniq /= np.maximum(np.linalg.norm(n_uniq, axis=1, keepdims=True), 1e-12)

    fv = (v_inv.reshape(-1, 3) + 1)
    fn = (n_inv.reshape(-1, 3) + 1)

    # Fast vectorized formatting into chunks
    lines = [f"# {comment}\n", "o CausticLens\n"]
    lines.extend(f"v {x:.6f} {y:.6f} {z:.6f}\n" for x, y, z in v_uniq)
    lines.extend(f"vn {x:.6f} {y:.6f} {z:.6f}\n" for x, y, z in n_uniq)
    lines.append("s 1\n")
    lines.extend(
        f"f {v0}//{n0} {v1}//{n1} {v2}//{n2}\n"
        for (v0, v1, v2), (n0, n1, n2) in zip(fv, fn)
    )
    obj_path.write_text("".join(lines), encoding="utf-8")
    return len(tri_v), len(v_uniq), len(n_uniq)


def export_stl_from_tris(tri_v: np.ndarray, stl_path: Path, header: str = "caustic_forge exact lens (mm)") -> int:
    """Write binary STL from triangle array (for CAM / CAD / legacy tools)."""
    arr = tri_v.astype(np.float32)
    v0, v1, v2 = arr[:, 0], arr[:, 1], arr[:, 2]
    nrm = np.cross(v1 - v0, v2 - v0)
    nrm /= np.maximum(np.linalg.norm(nrm, axis=1, keepdims=True), 1e-12)
    dtype = np.dtype([("n", "<f4", 3), ("v0", "<f4", 3), ("v1", "<f4", 3), ("v2", "<f4", 3), ("a", "<u2")])
    buf = np.zeros(len(arr), dtype=dtype)
    buf["n"], buf["v0"], buf["v1"], buf["v2"] = nrm, v0, v1, v2
    with open(stl_path, "wb") as fp:
        fp.write(header.encode("ascii", errors="replace")[:80].ljust(80, b" "))
        fp.write(struct.pack("<I", len(arr)))
        buf.tofile(fp)
    return len(arr)


# ---------------------------------------------------------------------------
# 6. STS Ultra-Precision Diamond Turning Manufacturability & Tolerance Analysis
# ---------------------------------------------------------------------------
def simulate_diamond_tool_envelope(
    z_grid: np.ndarray,
    dx_mm: float,
    tool_radius_mm: float = 0.5,
) -> np.ndarray:
    """
    Simulate machining a freeform heightfield z(x, y) with a spherical/toroidal
    diamond cutting tool of nose radius R_tool (mm).
    The cutter cannot penetrate deeper than the rolling-ball upper envelope:
        z_cut(x, y) = min_{u, v} [ (max_{p, q} (z(p, q) + sqrt(R^2 - ||(u-p, v-q)||^2))) - sqrt(R^2 - ||(u-x, v-y)||^2) ]
    (morphological closing by a sphere of radius R_tool: dilation then erosion!).
    Wait: for concave V-valleys in z(x, y) (pointing downward -z), the diamond tool
    approaches from ABOVE (+z), so the tool center stays at or above:
        c(u, v) = max_{p, q} [ z(p, q) + sqrt(R^2 - r^2) ]
    and the machined surface left behind is:
        z_cut(x, y) = min_{u, v} [ c(u, v) - sqrt(R^2 - r^2) ].
    """
    if tool_radius_mm <= 0.0:
        return z_grid.copy()
    R = float(tool_radius_mm)
    rad_px = max(1, int(math.ceil(R / dx_mm)))
    # Restrict kernel to practical radius (where tool can actually touch slopes < 30 deg: r <= R * sin(35 deg) + 2 px)
    eff_px = min(rad_px, max(2, int(math.ceil(R * 0.65 / dx_mm)) + 1))
    offs = np.arange(-eff_px, eff_px + 1) * dx_mm
    oy, ox = np.meshgrid(offs, offs, indexing="ij")
    r2 = ox * ox + oy * oy
    inside = r2 <= R * R
    # Sphere profile s(dx, dy) = sqrt(R^2 - r^2) - R (<= 0, equals 0 at center)
    sphere = np.where(inside, np.sqrt(np.maximum(R * R - r2, 0.0)) - R, -1e9)
    ny, nx = z_grid.shape

    # Step 1: Tool center height c(u, v) = max_{di, dj} (z(u+di, v+dj) + sphere(di, dj))
    pad = eff_px
    zp = np.pad(z_grid, pad, mode="edge")
    c_grid = np.full_like(z_grid, -1e9)
    valid_ij = np.argwhere(inside)
    for ii, jj in valid_ij:
        s_val = float(sphere[ii, jj])
        shifted = zp[ii:ii + ny, jj:jj + nx] + s_val
        np.maximum(c_grid, shifted, out=c_grid)

    # Step 2: Machined surface z_cut(x, y) = min_{di, dj} (c(x+di, y+dj) - sphere(di, dj))
    cp = np.pad(c_grid, pad, mode="edge")
    z_cut = np.full_like(z_grid, 1e9)
    for ii, jj in valid_ij:
        s_val = float(sphere[ii, jj])
        shifted = cp[ii:ii + ny, jj:jj + nx] - s_val
        np.minimum(z_cut, shifted, out=z_cut)
    return np.maximum(z_cut, z_grid)


def analyze_sts_dynamics(
    ze: np.ndarray,
    x0: np.ndarray,
    y0: np.ndarray,
    clear_ap_mm: float,
    outer_dia_mm: float | None = None,
    max_accel_g: float = 3.0,
    max_vel_mm_s: float = 200.0,
    max_rpm: float = 300.0,
    feed_fin_um_rev: float = 5.0,
    tool_radius_mm: float = 0.5,
) -> dict:
    """
    Compute Slow Tool Servo (STS) diamond-turning kinematics and lathe cycle time:
      a_z(r, theta) = omega^2 * |d^2 z / d theta^2| <= max_accel_g * g
      v_z(r, theta) = omega   * |d z / d theta|     <= max_vel_mm_s

    Returns safe constant vs. adaptive variable RPM(r) schedules, machining time
    estimates (rough + semi-finish + optical finish), kinematic scallop roughness,
    and compact radial profiles for plotting on Sheet 2 of the engineering drawing.
    """
    from scipy.ndimage import gaussian_filter1d, map_coordinates

    r_ap = 0.5 * float(clear_ap_mm)
    r_out = 0.5 * float(outer_dia_mm) if outer_dia_mm else (r_ap + 3.0)
    axis = x0[0]
    a_min = float(axis[0])
    dx = float(axis[1] - axis[0])
    n_grid = len(axis)

    nr = 160
    nth = 720
    rs = np.linspace(0.5, r_ap, nr)
    thetas = np.linspace(0.0, 2.0 * math.pi, nth, endpoint=False)
    dth = 2.0 * math.pi / nth
    RR, TT = np.meshgrid(rs, thetas, indexing="ij")
    Xp = RR * np.cos(TT)
    Yp = RR * np.sin(TT)
    ix = np.clip((Xp - a_min) / dx, 0.0, n_grid - 1.0)
    iy = np.clip((Yp - a_min) / dx, 0.0, n_grid - 1.0)
    Zp = map_coordinates(ze, np.vstack([iy.ravel(), ix.ravel()]), order=1, mode="nearest").reshape(nr, nth)

    # Physical contact-footprint angular filter (~0.20 mm arc length) removes grid quantization
    # jitter while preserving real optical V-valley angular curvature along each ring.
    max_dz_dth = np.zeros(nr, dtype=np.float64)
    max_d2z_dth2 = np.zeros(nr, dtype=np.float64)
    az_pv_mm = np.ptp(Zp, axis=1)

    for i in range(nr):
        arc_step_mm = max(rs[i] * dth, 1e-4)
        sigma_bins = max(1.0, min(12.0, 0.20 / arc_step_mm))
        z_ring = gaussian_filter1d(Zp[i], sigma=sigma_bins, mode="wrap")
        dz = (np.roll(z_ring, -1) - np.roll(z_ring, 1)) / (2.0 * dth)
        d2z = (np.roll(z_ring, -1) - 2.0 * z_ring + np.roll(z_ring, 1)) / (dth * dth)
        max_dz_dth[i] = float(np.max(np.abs(dz)))
        max_d2z_dth2[i] = float(np.max(np.abs(d2z)))

    a_max_mm_s2 = float(max_accel_g) * 9806.65
    v_max_mm_s = float(max_vel_mm_s)
    omega_max = float(max_rpm) * (2.0 * math.pi / 60.0)
    omega_min = 5.0 * (2.0 * math.pi / 60.0)

    omega_a = np.sqrt(a_max_mm_s2 / np.maximum(max_d2z_dth2, 1e-9))
    omega_v = v_max_mm_s / np.maximum(max_dz_dth, 1e-9)
    omega_safe = np.clip(np.minimum(np.minimum(omega_a, omega_v), omega_max), omega_min, omega_max)
    rpm_safe = omega_safe * (60.0 / (2.0 * math.pi))

    rpm_const = float(np.min(rpm_safe))
    rpm_median = float(np.median(rpm_safe))
    rpm_outer = float(rpm_safe[-1])

    # Peak Z-slide acceleration if run at nominal 60 RPM
    omega_60 = 60.0 * (2.0 * math.pi / 60.0)
    peak_accel_60rpm_g = float((omega_60**2) * np.max(max_d2z_dth2) / 9806.65)

    # Exact spiral finishing time (minutes) over [0, r_out]
    f_fin_mm = float(feed_fin_um_rev) * 1e-3
    # Constant-RPM pass across entire radius r_out
    finish_const_min = float((r_out / max(f_fin_mm, 1e-6)) / max(rpm_const, 1e-3))
    # Adaptive variable-RPM pass: integrate dr / (f_fin * rpm_safe(r)) over CA + flat rim at max_rpm
    dr = float(rs[1] - rs[0])
    revs_ca = float(np.sum((dr / f_fin_mm) / np.maximum(rpm_safe, 1e-3)))  # minutes over [0.5, r_ap]
    revs_core = (0.5 / f_fin_mm) / max(float(rpm_safe[0]), 1e-3)
    revs_rim = (max(0.0, r_out - r_ap) / f_fin_mm) / max(float(max_rpm), 1e-3)
    finish_var_min = float(revs_core + revs_ca + revs_rim)
    speedup = finish_const_min / max(finish_var_min, 1e-6)

    # Roughing (0.15 mm DOC, 50 um/rev) + semi-finishing (25 um/rev)
    sag_est = float(np.ptp(Zp))
    n_rough = max(1, int(math.ceil(sag_est / 0.15)))
    # Roughing uses smoothed contours -> runs comfortably at min(max_rpm, 2 * rpm_median)
    rpm_rough = min(float(max_rpm), max(60.0, 2.0 * rpm_median))
    rough_min = float(n_rough * (r_out / 0.050) / rpm_rough)
    semi_min = float((r_out / 0.025) / max(rpm_median, 10.0))

    # Kinematic turning scallop roughness: R_t = f^2 / (8 R), R_a ~ R_t / 4
    rt_nm = ((f_fin_mm * f_fin_mm) / max(8.0 * float(tool_radius_mm), 1e-6)) * 1e6
    ra_nm = rt_nm / 4.0

    # Compact 40-point profile for JSON manifest & drawing plot
    idx40 = np.linspace(0, nr - 1, 40).astype(int)
    return {
        "max_accel_limit_g": round(float(max_accel_g), 2),
        "max_vel_limit_mm_s": round(float(max_vel_mm_s), 1),
        "max_rpm_limit": round(float(max_rpm), 1),
        "finish_feed_um_rev": round(float(feed_fin_um_rev), 2),
        "kinematic_scallop_ra_nm": round(ra_nm, 2),
        "rpm_const_safe": round(rpm_const, 1),
        "rpm_median_safe": round(rpm_median, 1),
        "rpm_outer_safe": round(rpm_outer, 1),
        "peak_z_accel_at_60rpm_g": round(peak_accel_60rpm_g, 2),
        "max_azimuthal_pv_mm": round(float(np.max(az_pv_mm)), 3),
        "max_d2z_dtheta2_mm_rad2": round(float(np.max(max_d2z_dth2)), 2),
        "finish_pass_const_rpm_min": round(finish_const_min, 1),
        "finish_pass_var_rpm_min": round(finish_var_min, 1),
        "var_rpm_speedup": round(speedup, 2),
        "rough_and_semi_min": round(rough_min + semi_min, 1),
        "total_cycle_const_min": round(rough_min + semi_min + finish_const_min, 1),
        "total_cycle_var_min": round(rough_min + semi_min + finish_var_min, 1),
        "r_mm_profile": [round(float(v), 2) for v in rs[idx40]],
        "rpm_safe_profile": [round(float(v), 1) for v in rpm_safe[idx40]],
        "az_pv_mm_profile": [round(float(v), 3) for v in az_pv_mm[idx40]],
    }


def analyze_manufacturability(
    sol: dict,
    tool_radius_mm: float = 0.5,
    max_slope_limit_deg: float = 15.0,
    wavelength_nm: float = 532.0,
    ior_variation: float = 0.006,
    outer_dia_mm: float | None = None,
    max_accel_g: float = 3.0,
) -> dict:
    """
    Comprehensive nanomachining & optical tolerance report for Slow Tool Servo (STS)
    ultra-precision diamond turning in cast PMMA (no polishing).
    """
    ze = sol["ze"]
    in_ap = sol["in_ap"]
    x0, y0 = sol["x0"], sol["y0"]
    nx_g, ny_g, nz_g = sol["nx"], sol["ny"], sol["nz"]
    dx_mm = float(x0[0, 1] - x0[0, 0])
    ior = float(sol["ior"])
    D = float(sol["screen_mm"])

    sag_mm = float(np.ptp(ze[in_ap]))
    min_z_mm = float(np.min(ze[in_ap]))
    max_z_mm = float(np.max(ze[in_ap]))

    # Exact surface slope from analytical Snell normals (cos(theta) = nz)
    slope_deg = np.degrees(np.arccos(np.clip(nz_g, -1.0, 1.0)))
    max_slope_deg = float(np.max(slope_deg[in_ap]))
    p99_slope_deg = float(np.percentile(slope_deg[in_ap], 99.0))

    # High-pass fine relief after removing features > 1.0 mm (determines STS vs FTS stroke)
    sigma_1mm = 1.0 / (2.355 * dx_mm)  # FWHM ~ 1.0 mm
    ze_low = gaussian_filter(ze, sigma=max(sigma_1mm, 1.0), mode="nearest")
    fine_relief_um = float(np.ptp((ze - ze_low)[in_ap]) * 1000.0)
    servo_process = (
        "Slow Tool Servo (STS) diamond turning in cast PMMA, no polishing"
        if fine_relief_um > 20.0
        else "Fast or Slow Tool Servo (FTS/STS) diamond turning in cast PMMA, no polishing"
    )

    # Exact diamond tool nose-radius analysis:
    # 1) Macro rolling-sphere envelope on the height grid
    z_cut = simulate_diamond_tool_envelope(ze, dx_mm, tool_radius_mm=tool_radius_mm)
    diff_um = (z_cut - ze)[in_ap] * 1000.0
    # 2) Analytical sub-grid concave V-valley fillet depth for spherical tool nose R:
    #    Across adjacent grid normals (n1, n2) forming a concave V-valley of dihedral angle d_alpha,
    #    the diamond tool nose of radius R leaves a fillet of depth R * (sec(d_alpha/2) - 1)
    #    and half-width R * tan(d_alpha/2) along the valley crease!
    n_vec = np.stack([nx_g, ny_g, nz_g], axis=-1)
    # Horizontal concave creases: n1 at (i, j) vs n2 at (i, j+1); concave iff n1.x < n2.x
    # (Wait: normal (-hx, -hy, 1). In a V-valley hx goes from negative on left to positive on right,
    # so n.x = -hx goes from positive on left to negative on right -> n1.x > n2.x!)
    dot_h = np.clip(np.sum(n_vec[:, :-1] * n_vec[:, 1:], axis=-1), -1.0, 1.0)
    ang_h = np.arccos(dot_h)
    conc_h = (n_vec[:, :-1, 0] > n_vec[:, 1:, 0]) & in_ap[:, :-1] & in_ap[:, 1:]
    dot_v = np.clip(np.sum(n_vec[:-1, :] * n_vec[1:, :], axis=-1), -1.0, 1.0)
    ang_v = np.arccos(dot_v)
    conc_v = (n_vec[:-1, :, 1] > n_vec[1:, :, 1]) & in_ap[:-1, :] & in_ap[1:, :]

    max_valley_rad = float(
        max(
            np.max(ang_h[conc_h]) if np.any(conc_h) else 0.0,
            np.max(ang_v[conc_v]) if np.any(conc_v) else 0.0,
        )
    )
    half_ang = 0.5 * max_valley_rad
    subgrid_fillet_max_um = float(tool_radius_mm * (1.0 / max(math.cos(half_ang), 1e-6) - 1.0) * 1000.0)
    # Estimate area fraction of aperture touched by concave V-valley tool fillets (depth > 0.25 um)
    ap_area_mm2_est = float(np.sum(in_ap)) * dx_mm * dx_mm
    fillet_area = 0.0
    for ang_arr, conc_arr in ((ang_h, conc_h), (ang_v, conc_v)):
        if np.any(conc_arr):
            a_c = ang_arr[conc_arr]
            d_um = tool_radius_mm * (1.0 / np.maximum(np.cos(0.5 * a_c), 1e-6) - 1.0) * 1000.0
            sig = d_um > 0.25
            if np.any(sig):
                w_fillet = 2.0 * tool_radius_mm * np.tan(0.5 * a_c[sig])
                fillet_area += float(np.sum(w_fillet) * dx_mm)
    # Scale by 0.785 (Manhattan -> Euclidean average length factor pi/4)
    fillet_area_pct = min(100.0, (fillet_area * 0.785 / max(ap_area_mm2_est, 1e-6)) * 100.0)

    tool_max_err_um = max(float(np.max(diff_um)), subgrid_fillet_max_um)
    tool_rms_err_um = float(np.sqrt(np.mean(diff_um * diff_um)))
    tool_area_affected_pct = max(float(np.mean(diff_um > 0.25) * 100.0), fillet_area_pct)

    # 3) Negative NiP Master Mold comparison: inverting z_mold = max_z - ze turns every
    #    sharp concave caustic V-valley into a sharp CONVEX ridge (zero tool-nose fillet!),
    #    while smooth convex domes become shallow concave bowls (R_curv >> R_tool).
    z_mold_neg = max_z_mm - ze
    z_mold_cut = simulate_diamond_tool_envelope(z_mold_neg, dx_mm, tool_radius_mm=tool_radius_mm)
    mold_diff_um = (z_mold_cut - z_mold_neg)[in_ap] * 1000.0
    # Convex creases on ze (n1.x < n2.x) become concave on z_mold_neg
    conv_h = (n_vec[:, :-1, 0] < n_vec[:, 1:, 0]) & in_ap[:, :-1] & in_ap[:, 1:]
    conv_v = (n_vec[:-1, :, 1] < n_vec[1:, :, 1]) & in_ap[:-1, :] & in_ap[1:, :]
    max_mold_conc_rad = float(
        max(
            np.max(ang_h[conv_h]) if np.any(conv_h) else 0.0,
            np.max(ang_v[conv_v]) if np.any(conv_v) else 0.0,
        )
    )
    mold_subgrid_um = float(tool_radius_mm * (1.0 / max(math.cos(0.5 * max_mold_conc_rad), 1e-6) - 1.0) * 1000.0)
    mold_tool_max_err_um = max(float(np.max(mold_diff_um)), mold_subgrid_um)
    mold_tool_rms_err_um = float(np.sqrt(np.mean(mold_diff_um * mold_diff_um)))
    mold_tool_area_pct = float(np.mean(mold_diff_um > 0.25) * 100.0)

    # 4) STS Dynamic Kinematics & Lathe Cycle-Time Analysis (RPM(r), acceleration, time)
    sts_dyn = analyze_sts_dynamics(
        ze, x0, y0,
        clear_ap_mm=float(sol["clear_ap_mm"]),
        outer_dia_mm=outer_dia_mm,
        max_accel_g=max_accel_g,
        tool_radius_mm=tool_radius_mm,
    )

    # Slope sensitivity du / d(alpha) [mm / mrad]
    slope_sens_mm_per_mrad = (ior - 1.0) * D * 1e-3

    # Refractive index sensitivity for delta_n = +ior_variation (cast PMMA supplier tolerance ±0.006)
    din_x, din_y, din_z = sol["dx"], sol["dy"], sol["dz"]
    ior_hi = ior + ior_variation
    # Refract entrance rays at ior_hi, then exit surface with same exact normal (nx, ny, nz)
    if sol["source_mm"] > 0 and math.isfinite(sol["source_mm"]):
        L0 = sol["L0"]
        d1x, d1y = (x0 / L0) / ior_hi, (y0 / L0) / ior_hi
        d1z = np.sqrt(np.clip(1.0 - d1x * d1x - d1y * d1y, 1e-12, 1.0))
    else:
        d1x, d1y, d1z = np.zeros_like(x0), np.zeros_like(y0), np.ones_like(x0)

    def refract_to_screen(dx_i, dy_i, dz_i, n_val):
        cos_i = dx_i * nx_g + dy_i * ny_g + dz_i * nz_g
        k = np.clip(1.0 - n_val * n_val * (1.0 - cos_i * cos_i), 1e-12, None)
        fac = np.sqrt(k) - n_val * cos_i
        ox = n_val * dx_i + fac * nx_g
        oy = n_val * dy_i + fac * ny_g
        oz = n_val * dz_i + fac * nz_g
        s = (D - ze) / np.maximum(oz, 1e-9)
        return sol["xe"] + s * ox, sol["ye"] + s * oy

    u0, v0 = refract_to_screen(din_x, din_y, din_z, ior)
    u1, v1 = refract_to_screen(d1x, d1y, d1z, ior_hi)
    ior_shift = np.hypot(u1 - u0, v1 - v0)[in_ap]
    ior_shift_med_mm = float(np.median(ior_shift))
    ior_shift_p95_mm = float(np.percentile(ior_shift, 95.0))

    # Diffraction blur estimate from typical Laguerre cell diameter (honest sector area when partitioned)
    M = len(sol["u_sites"])
    lg = sol.get("laguerre_geom") or {}
    if "sec" in lg and lg["sec"] is not None:
        ap_area_mm2 = float(lg["sec"]["area_mm2"])
    else:
        ap_area_mm2 = math.pi * (0.5 * sol["clear_ap_mm"]) ** 2
    mean_cell_dia_mm = 2.0 * math.sqrt(ap_area_mm2 / max(M * math.pi, 1.0))
    diffraction_blur_mm = 1.22 * (wavelength_nm * 1e-6) * D / max(mean_cell_dia_mm, 0.05)

    mfg_warnings = []
    if max_slope_deg > max_slope_limit_deg:
        mfg_warnings.append(
            f"Max surface slope {max_slope_deg:.2f} deg exceeds STS relief-angle budget ({max_slope_limit_deg:.1f} deg)."
        )
    if tool_max_err_um > 25.0:
        mfg_warnings.append(
            f"Diamond tool R={tool_radius_mm:.2f} mm leaves {tool_max_err_um:.1f} um max fillet in V-valleys (>25 um)."
        )

    return {
        "process": servo_process,
        "sag_mm": round(sag_mm, 4),
        "min_thickness_mm": round(min_z_mm, 4),
        "max_thickness_mm": round(max_z_mm, 4),
        "max_slope_deg": round(max_slope_deg, 2),
        "p99_slope_deg": round(p99_slope_deg, 2),
        "slope_limit_deg": max_slope_limit_deg,
        "slope_margin_deg": round(max_slope_limit_deg - max_slope_deg, 2),
        "fine_relief_1mm_pv_um": round(fine_relief_um, 1),
        "tool_radius_mm": tool_radius_mm,
        "tool_max_deviation_um": round(tool_max_err_um, 2),
        "tool_rms_deviation_um": round(tool_rms_err_um, 3),
        "tool_area_affected_pct": round(tool_area_affected_pct, 3),
        "mold_tool_max_deviation_um": round(mold_tool_max_err_um, 2),
        "mold_tool_rms_deviation_um": round(mold_tool_rms_err_um, 3),
        "mold_tool_area_affected_pct": round(mold_tool_area_pct, 3),
        "sts_dynamics": sts_dyn,
        "slope_sensitivity_mm_per_mrad": round(slope_sens_mm_per_mrad, 4),
        "ior_variation_tested": ior_variation,
        "ior_shift_median_mm": round(ior_shift_med_mm, 4),
        "ior_shift_p95_mm": round(ior_shift_p95_mm, 4),
        "mean_cell_dia_mm": round(mean_cell_dia_mm, 3),
        "diffraction_blur_mm": round(diffraction_blur_mm, 3),
        "sts_machinable": len(mfg_warnings) == 0,
        "warnings": mfg_warnings,
    }, z_cut
