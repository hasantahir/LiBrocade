#!/usr/bin/env python3
"""
export_mfg_pack.py — Supplier-Ready Optical Manufacturing & Master Mold Package Generator

Reads a solved caustic lens manifest (`*_scene.json`, `*_rgb_scene.json`, or
`*_rgb_sectors_scene.json`) + exact surface array (`*_surface.npz`) and writes a
complete, zero-dependency supplier package (`<stem>_mfg_pack.zip` or with
`--mold-negative`, `<stem>_mold_mfg_pack.zip`) containing:

  1. *_drawing.pdf           — 2-sheet A3 ISO-10110 / mechanical engineering
                               drawing (plan view, hatched section A-A, D-flat
                               clocking, ISO spec table, height & slope maps,
                               STS dynamic safe RPM(r) / cycle-time analysis,
                               centerline profiles, and optical bench QC target).
  2. *_optical_surface.step  — ISO-10303-21 AP214 CAD (mm units): exact
     (or *_mold_surface.step)  Marsden-identity bicubic NURBS surface + analytic
                               datums (S1/back face, outer barrel, D-flat, CA).
  3. *_optical_surface.igs   — IGES 5.3 (mm units): Type 128 bicubic B-spline
     (or *_mold_surface.igs)   surface + Type 100/110 boundary & datum curves.
  4. *_surface_polar_sts.csv — Uniform polar (r_mm, theta_deg, Z_mm) table
     (or *_mold_polar_sts.csv) for STS/FTS diamond turning (DiffSys/NanoCAM).
  5. *_surface_cartesian.csv — Exact (X_mm, Y_mm, Z_mm, Nx, Ny, Nz) point cloud.
  6. *_lens.stl              — Watertight binary STL (mm) of the lens or full
     (or *_mold_insert.stl)    Ø 90 mm negative NiP master mold insert solid.
  7. *_SUPPLIER_README.txt   — Human-readable cover sheet, STS cycle-time table,
                               and bench acceptance checklist.

Usage:
    # Positive PMMA lens manufacturing pack:
    python3 export_mfg_pack.py build/hainan_deer_caustic_scene.json

    # Negative NiP master mold insert pack (zero concave valley fillet, shrinkage-compensated):
    python3 export_mfg_pack.py build/hainan_deer_caustic_scene.json --mold-negative --shrinkage-pct 0.6
"""

from __future__ import annotations

import argparse
import datetime
import json
import math
import shutil
import struct
import zipfile
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Circle, Polygon, Rectangle
from matplotlib.backends.backend_pdf import PdfPages
import numpy as np
from scipy.interpolate import RectBivariateSpline
from scipy.ndimage import map_coordinates

from refractor_solver import analyze_sts_dynamics


# ---------------------------------------------------------------------------
# 1. Exact Exit-Surface Evaluator & Shrinkage-Compensated Negative Mold Surface
# ---------------------------------------------------------------------------

class ExactExitSurface:
    """
    Evaluates the physical exit surface Z(X, Y) and outward unit normal (Nx, Ny, Nz)
    at arbitrary physical exit coordinates (X, Y) in mm, using fixed-point inversion
    of the solved non-paraxial exit map (xe(x0, y0), ye(x0, y0)) plus smooth raised-cosine
    blending onto the constant-height mounting rim out to outer_dia_mm.
    """

    def __init__(self, surf: dict, meta: dict, flat_margin_mm: float = 0.8):
        self.is_mold = False
        self.x0 = np.asarray(surf["x0"], dtype=np.float64)
        self.y0 = np.asarray(surf["y0"], dtype=np.float64)
        self.xe = np.asarray(surf["xe"], dtype=np.float64)
        self.ye = np.asarray(surf["ye"], dtype=np.float64)
        self.ze = np.asarray(surf["ze"], dtype=np.float64)
        self.nx = np.asarray(surf["nx"], dtype=np.float64)
        self.ny = np.asarray(surf["ny"], dtype=np.float64)
        self.nz = np.asarray(surf["nz"], dtype=np.float64)
        self.in_ap = np.asarray(surf["in_ap"], dtype=bool)

        self.outer_dia_mm = float(meta["outer_dia_mm"])
        self.clear_ap_mm = float(meta["clear_ap_mm"])
        self.r_out = 0.5 * self.outer_dia_mm
        self.r_ap = 0.5 * self.clear_ap_mm
        self.flat_margin_mm = float(flat_margin_mm)
        self.flat_y = self.r_out - self.flat_margin_mm

        self.rim_z = float(meta.get("rim_z_mm", np.median(self.ze[self.in_ap])))
        r_exit_ap = float(np.max(np.hypot(self.xe[self.in_ap], self.ye[self.in_ap])))
        self.r_opt_exit = float(meta.get("exit_clear_ap_mm", 2.0 * r_exit_ap)) * 0.5
        self.r_opt_exit = min(self.r_opt_exit, self.r_out - 0.6)

        self.axis = self.x0[0]
        self.n_grid = len(self.axis)
        self.a_min = float(self.axis[0])
        self.dx = float(self.axis[1] - self.axis[0])

        self._dx_map = self.xe - self.x0
        self._dy_map = self.ye - self.y0

        z_act = self.ze[self.in_ap]
        self.z_min = float(np.min(z_act))
        self.z_max = float(np.max(z_act))
        self.sag_mm = self.z_max - self.z_min

    def _to_idx(self, x: np.ndarray, y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        ix = np.clip((x - self.a_min) / self.dx, 0.0, self.n_grid - 1.0)
        iy = np.clip((y - self.a_min) / self.dx, 0.0, self.n_grid - 1.0)
        return iy, ix

    def evaluate(self, X: np.ndarray, Y: np.ndarray, with_normals: bool = False):
        """Evaluate Z(X, Y) [and optionally (Nx, Ny, Nz)] at arbitrary mm coordinates."""
        X = np.asarray(X, dtype=np.float64)
        Y = np.asarray(Y, dtype=np.float64)
        orig_shape = X.shape
        xf = X.ravel()
        yf = Y.ravel()

        r = np.hypot(xf, yf)
        r_sample = min(self.r_opt_exit, float(np.max(np.hypot(self.xe[self.in_ap], self.ye[self.in_ap]))) - 0.15)
        scale = np.where(r > r_sample, r_sample / np.maximum(r, 1e-12), 1.0)
        xq = xf * scale
        yq = yf * scale

        xg = xq.copy()
        yg = yq.copy()
        for _ in range(6):
            coords = np.vstack(self._to_idx(xg, yg))
            dxe = map_coordinates(self._dx_map, coords, order=1, mode="nearest")
            dye = map_coordinates(self._dy_map, coords, order=1, mode="nearest")
            xg = xq - dxe
            yg = yq - dye

        coords = np.vstack(self._to_idx(xg, yg))
        z_act = map_coordinates(self.ze, coords, order=1, mode="nearest")

        r_blend_end = self.r_out - 0.35
        t = np.clip((r - r_sample) / max(r_blend_end - r_sample, 1e-6), 0.0, 1.0)
        blend = 0.5 * (1.0 - np.cos(np.pi * t))
        Z = (1.0 - blend) * z_act + blend * self.rim_z

        if not with_normals:
            return Z.reshape(orig_shape)

        nx_v = map_coordinates(self.nx, coords, order=1, mode="nearest")
        ny_v = map_coordinates(self.ny, coords, order=1, mode="nearest")
        nz_v = map_coordinates(self.nz, coords, order=1, mode="nearest")
        nx_b = (1.0 - blend) * nx_v
        ny_b = (1.0 - blend) * ny_v
        nz_b = (1.0 - blend) * nz_v + blend * 1.0
        n_len = np.maximum(np.sqrt(nx_b**2 + ny_b**2 + nz_b**2), 1e-12)
        return (
            Z.reshape(orig_shape),
            (nx_b / n_len).reshape(orig_shape),
            (ny_b / n_len).reshape(orig_shape),
            (nz_b / n_len).reshape(orig_shape),
        )


class NegativeMoldSurface:
    """
    Exact shrinkage-compensated, handedness-inverted negative master mold insert
    surface (electroless NiP on steel/brass) for UV cast-and-cure or optical
    injection-compression molding.

    Handedness physics (180-deg flip about Y axis when demolding):
      - Mold coordinate (X_m, Y_m) casts lens point (X_p, Y_p) = (-(1-s_xy)*X_m, (1-s_xy)*Y_m)
      - Clocking D-flat remains at +Y (12 o'clock) on BOTH mold and cast part!
      - Mold cavity height:
            Z_mold(X_m, Y_m) = z_base + (z_max - Z_lens(X_p, Y_p)) / (1 - s_z)
      - Sharp concave V-valleys in Z_lens become sharp CONVEX ridges in Z_mold
        (zero diamond tool-nose fillet error!).
      - Flat parting land sits at Z_parting = z_base + z_max / (1 - s_z), so laying
        an optical flat glass S1 plate directly onto the parting land automatically
        sets the exact cast lens thickness Z_min..Z_max with zero shims.
    """

    def __init__(
        self,
        pos_surf: ExactExitSurface,
        shrinkage_xy_pct: float = 0.6,
        shrinkage_z_pct: float | None = None,
        mold_base_mm: float = 12.0,
        mold_od_mm: float | None = None,
        draft_deg: float = 3.0,
        mold_material: str = "Electroless NiP (10-12% P, 150 um) on Stavax / C360 Brass",
    ):
        self.is_mold = True
        self.pos = pos_surf
        self.shrink_xy_pct = float(shrinkage_xy_pct)
        self.shrink_z_pct = float(shrinkage_xy_pct if shrinkage_z_pct is None else shrinkage_z_pct)
        self.s_xy = self.shrink_xy_pct / 100.0
        self.s_z = self.shrink_z_pct / 100.0
        self.scale_xy = 1.0 / max(1.0 - self.s_xy, 0.5)
        self.scale_z = 1.0 / max(1.0 - self.s_z, 0.5)

        self.mold_base_mm = float(mold_base_mm)
        self.draft_deg = float(draft_deg)
        self.mold_material = mold_material

        # Shrinkage-compensated cavity dimensions
        self.cav_dia_mm = pos_surf.outer_dia_mm * self.scale_xy
        self.clear_ap_mm = pos_surf.clear_ap_mm * self.scale_xy
        self.r_cav = 0.5 * self.cav_dia_mm
        self.r_ap = 0.5 * self.clear_ap_mm
        self.flat_margin_mm = pos_surf.flat_margin_mm * self.scale_xy
        self.flat_y = pos_surf.flat_y * self.scale_xy

        # Overall mold insert outer diameter (flange/parting land outside cavity)
        self.outer_dia_mm = float(mold_od_mm) if mold_od_mm else max(self.cav_dia_mm + 20.0, 90.0)
        self.r_out = 0.5 * self.outer_dia_mm

        # Key Z elevations above Mold Back Datum A (Z = 0)
        self.z_min = self.mold_base_mm  # Deepest point in cavity (corresponds to lens z_max)
        self.sag_mm = pos_surf.sag_mm * self.scale_z
        self.z_cav_max = self.mold_base_mm + self.sag_mm  # Highest convex ridge (lens z_min)
        self.z_rim_land = self.mold_base_mm + (pos_surf.z_max - pos_surf.rim_z) * self.scale_z
        self.z_parting = self.mold_base_mm + pos_surf.z_max * self.scale_z  # Flat glass S1 seat!
        self.rim_z = self.z_parting  # Outer insert boundary height (for STEP/IGES edge loop)
        self.z_max = self.z_parting
        self.cav_depth_rim_mm = self.z_parting - self.z_rim_land
        self.draft_run_mm = self.cav_depth_rim_mm * math.tan(math.radians(max(self.draft_deg, 0.5)))

    def evaluate_cavity_only(self, X: np.ndarray, Y: np.ndarray, with_normals: bool = False):
        """Evaluate inverted optical cavity height (without the outer parting step) for NURBS/STS."""
        X = np.asarray(X, dtype=np.float64)
        Y = np.asarray(Y, dtype=np.float64)
        # 180-deg flip about Y axis (X_part = -X_mold / scale_xy) + shrinkage pre-compensation
        Xp = -X / self.scale_xy
        Yp = Y / self.scale_xy
        if not with_normals:
            Zp = self.pos.evaluate(Xp, Yp, with_normals=False)
            return self.mold_base_mm + (self.pos.z_max - Zp) * self.scale_z

        Zp, nx_p, ny_p, nz_p = self.pos.evaluate(Xp, Yp, with_normals=True)
        Zm = self.mold_base_mm + (self.pos.z_max - Zp) * self.scale_z
        # Derivative transform: dZ_m/dX_m = (scale_z/scale_xy) * dZ_p/dX_p; dZ_m/dY_m = -(scale_z/scale_xy) * dZ_p/dY_p
        # Since n_p ~ (-dZ_p/dX_p, -dZ_p/dY_p, 1), outward +Z normal on mold has:
        #   n_m ~ (-dZ_m/dX_m, -dZ_m/dY_m, 1) ~ ((scale_z/scale_xy)*n_px, -(scale_z/scale_xy)*n_py, n_pz)
        ratio = self.scale_z / self.scale_xy
        nx_m = ratio * nx_p
        ny_m = -ratio * ny_p
        nz_m = nz_p
        n_len = np.maximum(np.sqrt(nx_m**2 + ny_m**2 + nz_m**2), 1e-12)
        return Zm, nx_m / n_len, ny_m / n_len, nz_m / n_len

    def evaluate(self, X: np.ndarray, Y: np.ndarray, with_normals: bool = False):
        """Evaluate full mold insert top surface including tapered 3-deg demold wall & parting land."""
        X = np.asarray(X, dtype=np.float64)
        Y = np.asarray(Y, dtype=np.float64)
        if with_normals:
            Zc, nx_c, ny_c, nz_c = self.evaluate_cavity_only(X, Y, with_normals=True)
        else:
            Zc = self.evaluate_cavity_only(X, Y, with_normals=False)

        # Signed distance outside cavity perimeter (circle r = r_cav clipped by D-flat y = flat_y)
        r = np.hypot(X, Y)
        d_outside = np.maximum(r - self.r_cav, Y - self.flat_y)
        # Smooth linear draft wall rising from z_rim_land to z_parting over draft_run_mm
        t_wall = np.clip(d_outside / max(self.draft_run_mm, 1e-4), 0.0, 1.0)
        Z_wall = self.z_rim_land + t_wall * (self.z_parting - self.z_rim_land)
        Z = np.where(d_outside > 0.0, Z_wall, Zc)

        if not with_normals:
            return Z
        # On flat parting land (t_wall >= 1) normal is +Z; inside cavity keep exact normal
        nx_m = np.where(d_outside > 0.0, 0.0, nx_c)
        ny_m = np.where(d_outside > 0.0, 0.0, ny_c)
        nz_m = np.where(d_outside > 0.0, 1.0, nz_c)
        return Z, nx_m, ny_m, nz_m


# ---------------------------------------------------------------------------
# 2. Bicubic B-Spline Fit (Marsden Identity => Exact X=u, Y=v, Z=spline(u,v))
# ---------------------------------------------------------------------------

def fit_nurbs_surface(eval_surf: ExactExitSurface | NegativeMoldSurface, n_ctrl: int = 161) -> dict:
    """
    Fit an exact clamped bicubic B-spline surface Z(x, y) over [-r_span, +r_span]^2.
    For negative molds, fits the smooth optical cavity out to r_cav (so the vertical/3-deg
    parting wall never induces Gibbs ringing inside the optical Clear Aperture!).
    """
    is_mold = getattr(eval_surf, "is_mold", False)
    r_span = eval_surf.r_cav if is_mold else eval_surf.r_out
    rim_z_fit = eval_surf.z_rim_land if is_mold else eval_surf.rim_z

    xs = np.linspace(-r_span, r_span, n_ctrl)
    ys = np.linspace(-r_span, r_span, n_ctrl)
    XX, YY = np.meshgrid(xs, ys, indexing="ij")
    if is_mold:
        ZZ = eval_surf.evaluate_cavity_only(XX, YY, with_normals=False)
    else:
        ZZ = eval_surf.evaluate(XX, YY, with_normals=False)

    rim_mask = np.hypot(XX, YY) >= (r_span - 0.30)
    ZZ = np.where(rim_mask, rim_z_fit, ZZ)

    spline = RectBivariateSpline(xs, ys, ZZ, kx=3, ky=3, s=0.0)
    tx, ty = spline.get_knots()
    nu = len(tx) - 4
    nv = len(ty) - 4
    cz = spline.get_coeffs().reshape(nu, nv)

    gx = (tx[1 : nu + 1] + tx[2 : nu + 2] + tx[3 : nu + 3]) / 3.0
    gy = (ty[1 : nv + 1] + ty[2 : nv + 2] + ty[3 : nv + 3]) / 3.0

    chk_axis = np.linspace(-eval_surf.r_ap, eval_surf.r_ap, 257)
    Xc, Yc = np.meshgrid(chk_axis, chk_axis, indexing="ij")
    in_ca = np.hypot(Xc, Yc) <= eval_surf.r_ap
    Z_true = (
        eval_surf.evaluate_cavity_only(Xc, Yc, with_normals=False)
        if is_mold
        else eval_surf.evaluate(Xc, Yc, with_normals=False)
    )
    Z_fit = spline(chk_axis, chk_axis, grid=True)
    err_um = (Z_fit[in_ca] - Z_true[in_ca]) * 1000.0

    return {
        "tx": tx,
        "ty": ty,
        "gx": gx,
        "gy": gy,
        "cz": cz,
        "nu": nu,
        "nv": nv,
        "r_span": r_span,
        "rim_z_fit": rim_z_fit,
        "fit_rms_um": float(np.sqrt(np.mean(err_um**2))),
        "fit_p95_um": float(np.percentile(np.abs(err_um), 95)),
        "fit_pv_um": float(np.max(np.abs(err_um))),
    }


# ---------------------------------------------------------------------------
# 3. Pure-Python ISO-10303-21 AP214 STEP Exporter (mm units)
# ---------------------------------------------------------------------------

def _compress_knots(knots: np.ndarray, tol: float = 1e-10) -> tuple[list[int], list[float]]:
    mults: list[int] = []
    vals: list[float] = []
    for k in knots:
        kf = float(k)
        if vals and abs(kf - vals[-1]) <= tol:
            mults[-1] += 1
        else:
            vals.append(kf)
            mults.append(1)
    return mults, vals


def export_step_ap214(
    nurbs: dict,
    eval_surf: ExactExitSurface | NegativeMoldSurface,
    meta: dict,
    out_path: Path,
) -> None:
    """
    Write a valid ISO-10303-21 AP214 STEP CAD file (explicit MILLIMETRE units)
    for either a positive PMMA lens or a negative NiP master mold insert.
    """
    now_iso = datetime.datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
    is_mold = getattr(eval_surf, "is_mold", False)
    stem = f"{meta['stem']}_mold" if is_mold else meta["stem"]

    r_span = nurbs["r_span"]
    rim_z_fit = nurbs["rim_z_fit"]
    r_cav = eval_surf.r_cav if is_mold else eval_surf.r_out
    r_out = eval_surf.r_out
    r_ap = eval_surf.r_ap
    flat_y = eval_surf.flat_y
    flat_x = math.sqrt(max(r_cav * r_cav - flat_y * flat_y, 1e-9))

    lines: list[str] = []
    eid = 0

    def add(body: str) -> int:
        nonlocal eid
        eid += 1
        lines.append(f"#{eid}={body};")
        return eid

    app_ctx = add("APPLICATION_CONTEXT('automotive design')")
    add(f"APPLICATION_PROTOCOL_DEFINITION('international standard','automotive_design',2000,#{app_ctx})")
    prod_ctx = add(f"PRODUCT_CONTEXT('',#{app_ctx},'mechanical')")
    desc_str = (
        f"{stem} Negative NiP Master Mold Insert (OD{eval_surf.outer_dia_mm:.1f}mm CAV{eval_surf.cav_dia_mm:.2f}mm)"
        if is_mold
        else f"{stem} PMMA Caustic Lens (D{eval_surf.outer_dia_mm:.1f}mm CA{eval_surf.clear_ap_mm:.1f}mm)"
    )
    prod = add(f"PRODUCT('{stem}','{desc_str}','',(#{prod_ctx}))")
    pdf = add(f"PRODUCT_DEFINITION_FORMATION('1','{'Master NiP Mold Insert' if is_mold else 'Optical cast PMMA lens'}',#{prod})")
    pdc = add(f"PRODUCT_DEFINITION_CONTEXT('part definition',#{app_ctx},'design')")
    pdef = add(f"PRODUCT_DEFINITION('design','',#{pdf},#{pdc})")
    pds = add(f"PRODUCT_DEFINITION_SHAPE('','',#{pdef})")

    u_len = add("(LENGTH_UNIT()NAMED_UNIT(*)SI_UNIT(.MILLI.,.METRE.))")
    u_ang = add("(NAMED_UNIT(*)PLANE_ANGLE_UNIT()SI_UNIT($,.RADIAN.))")
    u_sol = add("(NAMED_UNIT(*)SOLID_ANGLE_UNIT()SI_UNIT($,.STERADIAN.))")
    unc = add(f"UNCERTAINTY_MEASURE_WITH_UNIT(LENGTH_MEASURE(1.E-4),#{u_len},'distance_accuracy_value','1e-4 mm')")
    geom_ctx = add(
        f"(GEOMETRIC_REPRESENTATION_CONTEXT(3)"
        f"GLOBAL_UNCERTAINTY_ASSIGNED_CONTEXT((#{unc}))"
        f"GLOBAL_UNIT_ASSIGNED_CONTEXT((#{u_len},#{u_ang},#{u_sol}))"
        f"REPRESENTATION_CONTEXT('{stem}','3D'))"
    )

    origin = add("CARTESIAN_POINT('Origin',(0.,0.,0.))")
    z_dir = add("DIRECTION('Z',(0.,0.,1.))")
    x_dir = add("DIRECTION('X',(1.,0.,0.))")
    y_dir = add("DIRECTION('Y',(0.,1.,0.))")
    ny_dir = add("DIRECTION('-Y',(0.,-1.,0.))")
    nx_dir = add("DIRECTION('-X',(-1.,0.,0.))")
    axis_world = add(f"AXIS2_PLACEMENT_3D('World',#{origin},#{z_dir},#{x_dir})")

    # --- 1. Freeform Optical Surface (S2 lens OR inverted negative mold cavity) ---
    gx, gy, cz = nurbs["gx"], nurbs["gy"], nurbs["cz"]
    nu, nv = nurbs["nu"], nurbs["nv"]
    u_mults, u_knots = _compress_knots(nurbs["tx"])
    v_mults, v_knots = _compress_knots(nurbs["ty"])

    cp_rows = []
    for i in range(nu):
        row_ids = []
        xi = float(gx[i])
        for j in range(nv):
            pid = add(f"CARTESIAN_POINT('',({xi:.6f},{float(gy[j]):.6f},{float(cz[i, j]):.6f}))")
            row_ids.append(f"#{pid}")
        cp_rows.append("(" + ",".join(row_ids) + ")")

    surf_label = "Mold_Negative_Optical_Cavity" if is_mold else "S2_Freeform_Optical_Exit"
    bspline_surf = add(
        f"B_SPLINE_SURFACE_WITH_KNOTS('{surf_label}',3,3,({','.join(cp_rows)}),"
        f".UNSPECIFIED.,.F.,.F.,.F.,({','.join(str(m) for m in u_mults)}),"
        f"({','.join(str(m) for m in v_mults)}),"
        f"({','.join(f'{k:.6f}' for k in u_knots)}),"
        f"({','.join(f'{k:.6f}' for k in v_knots)}),.UNSPECIFIED.)"
    )

    c00 = add(f"CARTESIAN_POINT('',({-r_span:.6f},{-r_span:.6f},{rim_z_fit:.6f}))")
    c10 = add(f"CARTESIAN_POINT('',({r_span:.6f},{-r_span:.6f},{rim_z_fit:.6f}))")
    c11 = add(f"CARTESIAN_POINT('',({r_span:.6f},{r_span:.6f},{rim_z_fit:.6f}))")
    c01 = add(f"CARTESIAN_POINT('',({-r_span:.6f},{r_span:.6f},{rim_z_fit:.6f}))")
    v00, v10, v11, v01 = (add(f"VERTEX_POINT('',#{p})") for p in (c00, c10, c11, c01))

    def make_line_edge(va, vb, pa, d_id):
        vec = add(f"VECTOR('',#{d_id},1.)")
        ln = add(f"LINE('',#{pa},#{vec})")
        ec = add(f"EDGE_CURVE('',#{va},#{vb},#{ln},.T.)")
        return add(f"ORIENTED_EDGE('',*,*,#{ec},.T.)")

    oe1 = make_line_edge(v00, v10, c00, x_dir)
    oe2 = make_line_edge(v10, v11, c10, y_dir)
    oe3 = make_line_edge(v11, v01, c11, nx_dir)
    oe4 = make_line_edge(v01, v00, c01, ny_dir)
    el_top = add(f"EDGE_LOOP('',(#{oe1},#{oe2},#{oe3},#{oe4}))")
    fb_top = add(f"FACE_OUTER_BOUND('',#{el_top},.T.)")
    face_s2 = add(f"ADVANCED_FACE('{surf_label}',(#{fb_top}),#{bspline_surf},.T.)")

    # --- 2. Analytic Reference Datums (Blank / Mold Insert) ---
    p_rim_ctr = add(f"CARTESIAN_POINT('RimCenter',(0.,0.,{rim_z_fit:.6f}))")
    ax_bot = add(f"AXIS2_PLACEMENT_3D('Datum_Z0',#{origin},#{z_dir},#{x_dir})")
    ax_rim = add(f"AXIS2_PLACEMENT_3D('RimLand',#{p_rim_ctr},#{z_dir},#{x_dir})")

    ref_curves = []
    circ_ca = add(f"CIRCLE('Clear_Aperture_CA{eval_surf.clear_ap_mm:.2f}',#{ax_rim},{r_ap:.6f})")
    ref_curves.append(f"#{circ_ca}")

    if is_mold:
        # Mold Insert outer cylinder (Ø 90 mm) + Z=0 back datum + Z=z_parting parting face + cavity OD/D-flat refs
        z_part = eval_surf.z_parting
        p_part_ctr = add(f"CARTESIAN_POINT('PartingCenter',(0.,0.,{z_part:.6f}))")
        ax_part = add(f"AXIS2_PLACEMENT_3D('PartingPlane',#{p_part_ctr},#{z_dir},#{x_dir})")

        # Outer full cylinder seam at (+r_out, 0)
        p_ob = add(f"CARTESIAN_POINT('',({r_out:.6f},0.,0.))")
        p_ot = add(f"CARTESIAN_POINT('',({r_out:.6f},0.,{z_part:.6f}))")
        v_ob = add(f"VERTEX_POINT('',#{p_ob})")
        v_ot = add(f"VERTEX_POINT('',#{p_ot})")
        circ_ob = add(f"CIRCLE('Mold_OD_Bot',#{ax_bot},{r_out:.6f})")
        circ_ot = add(f"CIRCLE('Mold_OD_Parting',#{ax_part},{r_out:.6f})")
        ec_ob = add(f"EDGE_CURVE('',#{v_ob},#{v_ob},#{circ_ob},.T.)")
        ec_ot = add(f"EDGE_CURVE('',#{v_ot},#{v_ot},#{circ_ot},.T.)")

        # Back face (Z = 0)
        plane_back = add(f"PLANE('Mold_Back_DatumA',#{ax_bot})")
        el_back = add(f"EDGE_LOOP('',(#{add(f'ORIENTED_EDGE(\'\',*,*,#{ec_ob},.F.)')}))")
        face_back = add(f"ADVANCED_FACE('Mold_Back_DatumA',(#{add(f'FACE_OUTER_BOUND(\'\',#{el_back},.T.)')}),#{plane_back},.F.)")

        # Outer cylinder barrel (Ø mold_od_mm)
        cyl_od = add(f"CYLINDRICAL_SURFACE('Mold_Outer_OD{eval_surf.outer_dia_mm:.0f}',#{ax_bot},{r_out:.6f})")
        el_c_bot = add(f"EDGE_LOOP('',(#{add(f'ORIENTED_EDGE(\'\',*,*,#{ec_ob},.T.)')}))")
        el_c_top = add(f"EDGE_LOOP('',(#{add(f'ORIENTED_EDGE(\'\',*,*,#{ec_ot},.F.)')}))")
        face_od = add(
            f"ADVANCED_FACE('Mold_Outer_OD{eval_surf.outer_dia_mm:.0f}',"
            f"(#{add(f'FACE_BOUND(\'\',#{el_c_bot},.T.)')},#{add(f'FACE_BOUND(\'\',#{el_c_top},.T.)')}),#{cyl_od},.T.)"
        )

        # Cavity OD circle + Parting plane OD circle + D-flat key reference line
        circ_cav = add(f"CIRCLE('Cavity_OD_{eval_surf.cav_dia_mm:.2f}',#{ax_rim},{r_cav:.6f})")
        circ_cav_top = add(f"CIRCLE('Cavity_Parting_Edge',#{ax_part},{r_cav + eval_surf.draft_run_mm:.6f})")
        ref_curves.extend([f"#{circ_cav}", f"#{circ_cav_top}", f"#{circ_ot}"])

        shell_blank = add(f"OPEN_SHELL('Mold_Insert_Datums',(#{face_back},#{face_od}))")
    else:
        # Positive PMMA lens analytic blank: S1 flat entrance (Z=0), Ø 70 barrel, clocking D-flat
        p_bot_l = add(f"CARTESIAN_POINT('',({-flat_x:.6f},{flat_y:.6f},0.))")
        p_bot_r = add(f"CARTESIAN_POINT('',({flat_x:.6f},{flat_y:.6f},0.))")
        p_top_l = add(f"CARTESIAN_POINT('',({-flat_x:.6f},{flat_y:.6f},{rim_z_fit:.6f}))")
        p_top_r = add(f"CARTESIAN_POINT('',({flat_x:.6f},{flat_y:.6f},{rim_z_fit:.6f}))")
        vb_l, vb_r, vt_l, vt_r = (add(f"VERTEX_POINT('',#{p})") for p in (p_bot_l, p_bot_r, p_top_l, p_top_r))

        circ_bot = add(f"CIRCLE('OuterDia_Bot',#{ax_bot},{r_out:.6f})")
        circ_top = add(f"CIRCLE('OuterDia_Top',#{ax_rim},{r_out:.6f})")
        ec_arc_bot = add(f"EDGE_CURVE('',#{vb_l},#{vb_r},#{circ_bot},.T.)")
        ec_arc_top = add(f"EDGE_CURVE('',#{vt_l},#{vt_r},#{circ_top},.T.)")

        vec_nx = add(f"VECTOR('',#{nx_dir},1.)")
        vec_z = add(f"VECTOR('',#{z_dir},1.)")
        ec_flat_bot = add(f"EDGE_CURVE('',#{vb_r},#{vb_l},#{add(f'LINE(\'\',#{p_bot_r},#{vec_nx})')},.T.)")
        ec_flat_top = add(f"EDGE_CURVE('',#{vt_r},#{vt_l},#{add(f'LINE(\'\',#{p_top_r},#{vec_nx})')},.T.)")
        ec_vert_l = add(f"EDGE_CURVE('',#{vb_l},#{vt_l},#{add(f'LINE(\'\',#{p_bot_l},#{vec_z})')},.T.)")
        ec_vert_r = add(f"EDGE_CURVE('',#{vb_r},#{vt_r},#{add(f'LINE(\'\',#{p_bot_r},#{vec_z})')},.T.)")

        plane_s1 = add(f"PLANE('S1_Flat_Entrance',#{ax_bot})")
        el_s1 = add(
            f"EDGE_LOOP('',(#{add(f'ORIENTED_EDGE(\'\',*,*,#{ec_arc_bot},.F.)')},"
            f"#{add(f'ORIENTED_EDGE(\'\',*,*,#{ec_flat_bot},.F.)')}))"
        )
        face_s1 = add(f"ADVANCED_FACE('S1_Flat_Entrance',(#{add(f'FACE_OUTER_BOUND(\'\',#{el_s1},.T.)')}),#{plane_s1},.F.)")

        cyl_surf = add(f"CYLINDRICAL_SURFACE('Outer_Barrel',#{ax_bot},{r_out:.6f})")
        el_cyl = add(
            f"EDGE_LOOP('',("
            f"#{add(f'ORIENTED_EDGE(\'\',*,*,#{ec_arc_bot},.T.)')},"
            f"#{add(f'ORIENTED_EDGE(\'\',*,*,#{ec_vert_r},.T.)')},"
            f"#{add(f'ORIENTED_EDGE(\'\',*,*,#{ec_arc_top},.F.)')},"
            f"#{add(f'ORIENTED_EDGE(\'\',*,*,#{ec_vert_l},.F.)')}))"
        )
        face_cyl = add(f"ADVANCED_FACE('Outer_Barrel_D{eval_surf.outer_dia_mm:.0f}',(#{add(f'FACE_OUTER_BOUND(\'\',#{el_cyl},.T.)')}),#{cyl_surf},.T.)")

        p_flat_ref = add(f"CARTESIAN_POINT('DFlat_Ref',(0.,{flat_y:.6f},0.))")
        ax_flat = add(f"AXIS2_PLACEMENT_3D('DFlat_Plane',#{p_flat_ref},#{y_dir},#{nx_dir})")
        plane_flat = add(f"PLANE('Clocking_D_Flat',#{ax_flat})")
        el_flat = add(
            f"EDGE_LOOP('',("
            f"#{add(f'ORIENTED_EDGE(\'\',*,*,#{ec_flat_bot},.T.)')},"
            f"#{add(f'ORIENTED_EDGE(\'\',*,*,#{ec_vert_l},.T.)')},"
            f"#{add(f'ORIENTED_EDGE(\'\',*,*,#{ec_flat_top},.F.)')},"
            f"#{add(f'ORIENTED_EDGE(\'\',*,*,#{ec_vert_r},.F.)')}))"
        )
        face_flat = add(f"ADVANCED_FACE('Clocking_D_Flat',(#{add(f'FACE_OUTER_BOUND(\'\',#{el_flat},.T.)')}),#{plane_flat},.T.)")
        shell_blank = add(f"OPEN_SHELL('Lens_Blank_Datums',(#{face_s1},#{face_cyl},#{face_flat}))")

    shell_s2 = add(f"OPEN_SHELL('{surf_label}_Shell',(#{face_s2}))")
    sbsm = add(f"SHELL_BASED_SURFACE_MODEL('{stem}_Surfaces',(#{shell_s2},#{shell_blank}))")
    geom_set = add(f"GEOMETRIC_SET('Reference_Datums',({','.join(ref_curves)}))")
    shape_rep = add(f"SHAPE_REPRESENTATION('{stem}',(#{axis_world},#{sbsm},#{geom_set}),#{geom_ctx})")
    add(f"SHAPE_DEFINITION_REPRESENTATION(#{pds},#{shape_rep})")

    header = "\n".join([
        "ISO-10303-21;",
        "HEADER;",
        f"FILE_DESCRIPTION(('librocade {desc_str} (mm) - NURBS + Analytic Datums'),'2;1');",
        f"FILE_NAME('{out_path.name}','{now_iso}',('librocade caustic_forge'),('LiBrocade Optical Caustics'),'export_mfg_pack.py','librocade','');",
        "FILE_SCHEMA(('AUTOMOTIVE_DESIGN { 1 0 10303 214 1 1 1 1 }'));",
        "ENDSEC;",
        "DATA;",
    ])
    footer = "\nENDSEC;\nEND-ISO-10303-21;\n"
    out_path.write_text(header + "\n" + "\n".join(lines) + footer, encoding="ascii")


# ---------------------------------------------------------------------------
# 4. Pure-Python IGES 5.3 Exporter (Type 128 B-Spline Surface + Circles, mm)
# ---------------------------------------------------------------------------

def _iges_hollerith(s: str) -> str:
    return f"{len(s)}H{s}"


def export_iges_53(
    nurbs: dict,
    eval_surf: ExactExitSurface | NegativeMoldSurface,
    meta: dict,
    out_path: Path,
) -> None:
    """Write an IGES 5.3 CAD file (explicit MM units) with Type 128 B-spline + boundary curves."""
    is_mold = getattr(eval_surf, "is_mold", False)
    r_cav = eval_surf.r_cav if is_mold else eval_surf.r_out
    r_out = eval_surf.r_out
    r_ap = eval_surf.r_ap
    rim_z = nurbs["rim_z_fit"]
    flat_y = eval_surf.flat_y
    flat_x = math.sqrt(max(r_cav * r_cav - flat_y * flat_y, 1e-9))
    now_str = datetime.datetime.now().strftime("%Y%m%d.%H%M%S")
    stem = f"{meta['stem']}_mold" if is_mold else meta["stem"]

    def pad80(text: str, sec: str, seq: int) -> str:
        return f"{text:<72.72s}{sec}{seq:7d}"

    s_lines = [
        pad80(f"librocade {'Negative NiP Mold Insert' if is_mold else 'Optical Caustic Lens'}: {stem} (MM)", "S", 1),
        pad80(f"OD={eval_surf.outer_dia_mm:.2f}mm CA={eval_surf.clear_ap_mm:.2f}mm IOR={meta['ior']:.5f}", "S", 2),
    ]

    g_fields = [
        _iges_hollerith(","), _iges_hollerith(";"),
        _iges_hollerith(stem), _iges_hollerith(out_path.name),
        _iges_hollerith("librocade export_mfg_pack.py"), _iges_hollerith("IGES 5.3"),
        "32", "38", "6", "308", "15", _iges_hollerith(stem),
        "1.0", "2", _iges_hollerith("MM"), "1", "0.1",
        _iges_hollerith(now_str), "1.0E-5", f"{r_out * 2.0:.4f}",
        _iges_hollerith("librocade"), _iges_hollerith("LiBrocade"),
        "11", "0", _iges_hollerith(now_str),
    ]
    g_blob = ",".join(g_fields) + ";"
    g_lines = []
    idx = 0
    g_seq = 1
    while idx < len(g_blob):
        g_lines.append(pad80(g_blob[idx : idx + 72], "G", g_seq))
        idx += 72
        g_seq += 1

    d_lines: list[str] = []
    p_lines: list[str] = []
    d_seq = 1
    p_seq = 1

    def add_entity(etype: int, form: int, label: str, params: list[str]) -> None:
        nonlocal d_seq, p_seq
        de_ptr = d_seq
        p_start = p_seq
        p_tokens = [str(etype)] + params
        cur = ""
        entity_p_lines: list[str] = []
        for i, tok in enumerate(p_tokens):
            sep = ";" if i == len(p_tokens) - 1 else ","
            piece = tok + sep
            if len(cur) + len(piece) > 64:
                entity_p_lines.append(cur)
                cur = piece
            else:
                cur += piece
        if cur:
            entity_p_lines.append(cur)
        for pl in entity_p_lines:
            p_lines.append(f"{pl:<64.64s}{de_ptr:8d}P{p_seq:7d}")
            p_seq += 1
        p_count = len(entity_p_lines)
        de1 = f"{etype:8d}{p_start:8d}{0:8d}{1:8d}{0:8d}{0:8d}{0:8d}{0:8d}00000000D{d_seq:7d}"
        d_seq += 1
        de2 = f"{etype:8d}{0:8d}{0:8d}{p_count:8d}{form:8d}{'':16s}{label:<8.8s}{0:8d}D{d_seq:7d}"
        d_seq += 1
        d_lines.extend([de1, de2])

    tx, ty = nurbs["tx"], nurbs["ty"]
    gx, gy, cz = nurbs["gx"], nurbs["gy"], nurbs["cz"]
    nu, nv = nurbs["nu"], nurbs["nv"]
    p128 = [str(nu - 1), str(nv - 1), "3", "3", "0", "0", "1", "0", "0"]
    p128.extend(f"{float(v):.6f}" for v in tx)
    p128.extend(f"{float(v):.6f}" for v in ty)
    p128.extend(["1.0"] * (nu * nv))
    for j in range(nv):
        yj = float(gy[j])
        for i in range(nu):
            p128.extend([f"{float(gx[i]):.6f}", f"{yj:.6f}", f"{float(cz[i, j]):.6f}"])
    p128.extend([f"{float(tx[0]):.6f}", f"{float(tx[-1]):.6f}", f"{float(ty[0]):.6f}", f"{float(ty[-1]):.6f}"])
    add_entity(128, 0, "MOLD_CAV" if is_mold else "S2_OPTIC", p128)

    add_entity(100, 0, "CAV_BOT" if is_mold else "OD_BOT", ["0.0", "0.0", "0.0", f"{-flat_x:.6f}", f"{flat_y:.6f}", f"{flat_x:.6f}", f"{flat_y:.6f}"])
    add_entity(100, 0, "CAV_RIM" if is_mold else "OD_TOP", [f"{rim_z:.6f}", "0.0", "0.0", f"{-flat_x:.6f}", f"{flat_y:.6f}", f"{flat_x:.6f}", f"{flat_y:.6f}"])
    add_entity(100, 0, "CA_RING", [f"{rim_z:.6f}", "0.0", "0.0", f"{r_ap:.6f}", "0.0", f"{r_ap:.6f}", "0.0"])
    add_entity(110, 0, "DFLAT_B", [f"{flat_x:.6f}", f"{flat_y:.6f}", "0.0", f"{-flat_x:.6f}", f"{flat_y:.6f}", "0.0"])
    add_entity(110, 0, "DFLAT_T", [f"{flat_x:.6f}", f"{flat_y:.6f}", f"{rim_z:.6f}", f"{-flat_x:.6f}", f"{flat_y:.6f}", f"{rim_z:.6f}"])
    if is_mold:
        add_entity(100, 0, "MOLD_OD", [f"{eval_surf.z_parting:.6f}", "0.0", "0.0", f"{r_out:.6f}", "0.0", f"{r_out:.6f}", "0.0"])

    t_line = f"S{len(s_lines):7d}G{len(g_lines):7d}D{len(d_lines):7d}P{len(p_lines):7d}{'':40s}T{1:7d}"
    out_path.write_text("\n".join(s_lines + g_lines + d_lines + p_lines + [t_line]) + "\n", encoding="ascii")


# ---------------------------------------------------------------------------
# 5. Watertight Binary STL for Negative Mold Insert Solid
# ---------------------------------------------------------------------------

def export_mold_insert_stl(mold_surf: NegativeMoldSurface, out_stl: Path, nr: int = 240, nth: int = 540) -> int:
    """Export a 100% watertight binary STL of the complete Ø mold_od_mm negative mold insert."""
    r_out = mold_surf.r_out
    rs = np.linspace(0.0, r_out, nr)
    thetas = np.linspace(0.0, 2.0 * math.pi, nth, endpoint=False)
    z_c = float(mold_surf.evaluate(np.array([0.0]), np.array([0.0]))[0])

    RR, TT = np.meshgrid(rs[1:], thetas, indexing="ij")
    XX = RR * np.cos(TT)
    YY = RR * np.sin(TT)
    ZZ = mold_surf.evaluate(XX, YY, with_normals=False)

    m = np.arange(nth)
    mn = (m + 1) % nth

    # Top center fan
    p_ct = np.broadcast_to(np.array([0.0, 0.0, z_c]), (nth, 3))
    r0_m = np.column_stack([XX[0, m], YY[0, m], ZZ[0, m]])
    r0_mn = np.column_stack([XX[0, mn], YY[0, mn], ZZ[0, mn]])
    fan_top = np.stack([p_ct, r0_m, r0_mn], axis=1)

    # Top polar rings (cavity + 3-deg draft wall + flat parting land)
    P00 = np.stack([XX[:-1, m], YY[:-1, m], ZZ[:-1, m]], axis=-1).reshape(-1, 3)
    P10 = np.stack([XX[1:, m], YY[1:, m], ZZ[1:, m]], axis=-1).reshape(-1, 3)
    P11 = np.stack([XX[1:, mn], YY[1:, mn], ZZ[1:, mn]], axis=-1).reshape(-1, 3)
    P01 = np.stack([XX[:-1, mn], YY[:-1, mn], ZZ[:-1, mn]], axis=-1).reshape(-1, 3)
    top_1 = np.stack([P00, P10, P11], axis=1)
    top_2 = np.stack([P00, P11, P01], axis=1)

    # Outer cylindrical barrel wall (Z=0 to Z=z_parting)
    b_m = np.column_stack([XX[-1, m], YY[-1, m], np.zeros(nth)])
    b_mn = np.column_stack([XX[-1, mn], YY[-1, mn], np.zeros(nth)])
    t_m = np.column_stack([XX[-1, m], YY[-1, m], ZZ[-1, m]])
    t_mn = np.column_stack([XX[-1, mn], YY[-1, mn], ZZ[-1, mn]])
    wall_1 = np.stack([b_m, b_mn, t_mn], axis=1)
    wall_2 = np.stack([b_m, t_mn, t_m], axis=1)

    # Bottom flat Datum A fan (Z = 0, outward normal -Z)
    p_cb = np.broadcast_to(np.array([0.0, 0.0, 0.0]), (nth, 3))
    fan_bot = np.stack([p_cb, b_mn, b_m], axis=1)

    tris = np.concatenate([fan_top, top_1, top_2, wall_1, wall_2, fan_bot], axis=0).astype(np.float32)
    v0, v1, v2 = tris[:, 0], tris[:, 1], tris[:, 2]
    nrm = np.cross(v1 - v0, v2 - v0)
    nlen = np.maximum(np.linalg.norm(nrm, axis=-1, keepdims=True), 1e-12)
    nrm = (nrm / nlen).astype(np.float32)

    n_tris = len(tris)
    header = f"librocade Negative NiP Mold Insert OD{mold_surf.outer_dia_mm:.0f}mm (mm)".encode("ascii")[:80].ljust(80, b" ")
    dtype = np.dtype([("n", "<f4", 3), ("v0", "<f4", 3), ("v1", "<f4", 3), ("v2", "<f4", 3), ("attr", "<u2")])
    rec = np.zeros(n_tris, dtype=dtype)
    rec["n"] = nrm
    rec["v0"] = v0
    rec["v1"] = v1
    rec["v2"] = v2
    with out_stl.open("wb") as f:
        f.write(header)
        f.write(struct.pack("<I", n_tris))
        f.write(rec.tobytes())
    return n_tris


# ---------------------------------------------------------------------------
# 6. Exact Cartesian & Polar STS Heightfield CSV Tables (Zero Tessellation Error)
# ---------------------------------------------------------------------------

def export_heightfield_tables(
    eval_surf: ExactExitSurface | NegativeMoldSurface,
    meta: dict,
    cart_csv: Path,
    polar_csv: Path,
    cart_step_mm: float = 0.25,
    polar_nr: int = 321,
    polar_nth: int = 720,
) -> tuple[int, int]:
    """Export exact (X, Y, Z, Nx, Ny, Nz) Cartesian and (r, theta, Z) STS polar tables."""
    is_mold = getattr(eval_surf, "is_mold", False)
    r_span = eval_surf.r_cav if is_mold else eval_surf.r_out
    flat_y = eval_surf.flat_y

    # 1. Cartesian point cloud clipped to optical disk/cavity + clocking D-flat
    n_c = int(round(2.0 * r_span / cart_step_mm)) + 1
    ax = np.linspace(-r_span, r_span, n_c)
    Xc, Yc = np.meshgrid(ax, ax, indexing="ij")
    mask = (np.hypot(Xc, Yc) <= r_span + 1e-9) & (Yc <= flat_y + 1e-9)
    xm, ym = Xc[mask], Yc[mask]
    if is_mold:
        zm, nxm, nym, nzm = eval_surf.evaluate_cavity_only(xm, ym, with_normals=True)
        mode_note = (
            f"# INVERTED NEGATIVE MASTER MOLD CAVITY (Handedness flipped X -> -X, Shrinkage XY={eval_surf.shrink_xy_pct:.2f}% Z={eval_surf.shrink_z_pct:.2f}%)\n"
            f"# Material: {eval_surf.mold_material} | Parting Plane Z={eval_surf.z_parting:.4f} mm | Rim Land Z={eval_surf.z_rim_land:.4f} mm"
        )
    else:
        zm, nxm, nym, nzm = eval_surf.evaluate(xm, ym, with_normals=True)
        mode_note = f"# Material: Optical Cast PMMA (n={meta['ior']:.5f} at {meta.get('wavelength_nm', 532.0):.0f} nm)"

    header_c = "\n".join([
        f"# librocade Exact Freeform Optical Surface (Cartesian, Units: mm)",
        f"# Part: {meta['stem']} | Cavity/Lens Dia: {2*r_span:.3f} mm | Clear Aperture: {eval_surf.clear_ap_mm:.3f} mm",
        f"# Datum Z=0: {'Mold Back Face' if is_mold else 'Flat Optical Entrance Face (S1)'}",
        f"# Clocking D-Flat: Y <= +{flat_y:.3f} mm (12 o'clock / +Y)",
        mode_note,
        f"# Pitch: {cart_step_mm:.3f} mm | Points: {len(xm)} | Z_min={float(np.min(zm)):.4f} mm | Z_max={float(np.max(zm)):.4f} mm",
        "X_mm,Y_mm,Z_mm,Nx,Ny,Nz",
    ])
    arr_c = np.column_stack([xm, ym, zm, nxm, nym, nzm])
    with cart_csv.open("w", encoding="ascii") as f:
        f.write(header_c + "\n")
        np.savetxt(f, arr_c, fmt="%.5f,%.5f,%.6f,%.6f,%.6f,%.6f")

    # 2. Polar STS/FTS diamond-turning table (r_mm, theta_deg, Z_mm)
    rs = np.linspace(0.0, r_span, polar_nr)
    thetas_deg = np.linspace(0.0, 360.0, polar_nth, endpoint=False)
    RR, TT = np.meshgrid(rs, np.radians(thetas_deg), indexing="ij")
    Xp = RR * np.cos(TT)
    Yp = RR * np.sin(TT)
    Zp = eval_surf.evaluate_cavity_only(Xp, Yp, with_normals=False) if is_mold else eval_surf.evaluate(Xp, Yp, with_normals=False)
    TT_deg = np.broadcast_to(thetas_deg[None, :], RR.shape)

    header_p = "\n".join([
        f"# librocade Exact Freeform Optical Surface (Polar STS/FTS Diamond Turning, Units: mm & deg)",
        f"# Part: {meta['stem']} | Turning Span Dia: {2*r_span:.3f} mm | Clear Aperture: {eval_surf.clear_ap_mm:.3f} mm",
        f"# Datum Z=0: {'Mold Back Face' if is_mold else 'Flat Entrance Face (S1)'} | theta=90 deg (+Y) = Clocking D-Flat",
        mode_note,
        f"# Grid: nr={polar_nr} (dr={r_span/(polar_nr-1):.4f} mm) x nth={polar_nth} (dtheta={360.0/polar_nth:.2f} deg)",
        "r_mm,theta_deg,Z_mm",
    ])
    arr_p = np.column_stack([RR.ravel(), TT_deg.ravel(), Zp.ravel()])
    with polar_csv.open("w", encoding="ascii") as f:
        f.write(header_p + "\n")
        np.savetxt(f, arr_p, fmt="%.5f,%.3f,%.6f")

    return len(xm), arr_p.shape[0]


# ---------------------------------------------------------------------------
# 7. 2-Sheet A3 ISO-10110 / Mechanical Engineering Drawing PDF
# ---------------------------------------------------------------------------

def _draw_dim_line(ax, p1, p2, label, text_offset=(0, 0), fontsize=7.5, color="#111111"):
    ax.annotate(
        "",
        xy=p2,
        xytext=p1,
        arrowprops=dict(arrowstyle="<->", color=color, lw=0.75, shrinkA=0, shrinkB=0),
    )
    mx = 0.5 * (p1[0] + p2[0]) + text_offset[0]
    my = 0.5 * (p1[1] + p2[1]) + text_offset[1]
    ax.text(
        mx, my, label,
        fontsize=fontsize, color=color, ha="center", va="center",
        bbox=dict(boxstyle="square,pad=0.15", fc="white", ec="none", alpha=0.92),
    )


def _draw_sheet_frame(fig, sheet_num: int, total_sheets: int, meta: dict, eval_surf, rev: str = "A"):
    is_mold = getattr(eval_surf, "is_mold", False)
    ax_bg = fig.add_axes([0.0, 0.0, 1.0, 1.0])
    ax_bg.set_xlim(0, 420)
    ax_bg.set_ylim(0, 297)
    ax_bg.axis("off")

    ax_bg.add_patch(Rectangle((8, 8), 404, 281, fill=False, ec="#111111", lw=1.2))
    ax_bg.add_patch(Rectangle((12, 12), 396, 273, fill=False, ec="#111111", lw=0.6))

    for i, col_lbl in enumerate(["1", "2", "3", "4", "5", "6"]):
        x0 = 12 + i * (396 / 6.0)
        if i > 0:
            ax_bg.plot([x0, x0], [8, 12], color="#111111", lw=0.6)
            ax_bg.plot([x0, x0], [285, 289], color="#111111", lw=0.6)
        xc = x0 + 396 / 12.0
        ax_bg.text(xc, 10, col_lbl, fontsize=6.5, ha="center", va="center")
        ax_bg.text(xc, 287, col_lbl, fontsize=6.5, ha="center", va="center")
    for j, row_lbl in enumerate(["D", "C", "B", "A"]):
        y0 = 12 + j * (273 / 4.0)
        if j > 0:
            ax_bg.plot([8, 12], [y0, y0], color="#111111", lw=0.6)
            ax_bg.plot([408, 412], [y0, y0], color="#111111", lw=0.6)
        yc = y0 + 273 / 8.0
        ax_bg.text(10, yc, row_lbl, fontsize=6.5, ha="center", va="center")
        ax_bg.text(410, yc, row_lbl, fontsize=6.5, ha="center", va="center")

    if is_mold:
        ax_bg.add_patch(Rectangle((12, 276.5), 396, 8.5, fill=True, fc="#9B2226", ec="#111111", lw=0.7))
        ax_bg.text(
            210, 280.75,
            f"MASTER MOLD CAVITY — INVERTED NEGATIVE (HANDEDNESS FLIPPED X → −X | SHRINKAGE XY={eval_surf.shrink_xy_pct:.2f}% Z={eval_surf.shrink_z_pct:.2f}%) — DO NOT USE AS POSITIVE LENS",
            fontsize=7.2, fontweight="bold", color="white", ha="center", va="center",
        )

    tx0, ty0, tw, th = 248, 12, 160, 42
    ax_bg.add_patch(Rectangle((tx0, ty0), tw, th, fill=True, fc="#FAFAFC", ec="#111111", lw=1.0))
    for yy in [ty0 + 14, ty0 + 28]:
        ax_bg.plot([tx0, tx0 + tw], [yy, yy], color="#111111", lw=0.6)
    ax_bg.plot([tx0 + 86, tx0 + 86], [ty0, ty0 + 28], color="#111111", lw=0.6)
    ax_bg.plot([tx0 + 126, tx0 + 126], [ty0, ty0 + 28], color="#111111", lw=0.6)

    title_str = meta.get("librocade_title") or meta["stem"]
    today_str = datetime.date.today().isoformat()
    if is_mold:
        ax_bg.text(tx0 + 3, ty0 + 38.5, "PART TITLE / NEGATIVE MASTER MOLD INSERT", fontsize=5.5, color="#9B2226", fontweight="bold", va="top")
        ax_bg.text(tx0 + 3, ty0 + 31.5, f"{title_str} — MOLD  [{meta['stem']}_mold]", fontsize=8.0, fontweight="bold", va="center")
        ax_bg.text(tx0 + 3, ty0 + 25.5, "MOLD SUBSTRATE & OPTICAL PLATING", fontsize=5.5, color="#555555", va="top")
        ax_bg.text(tx0 + 3, ty0 + 18.5, eval_surf.mold_material[:44], fontsize=6.6, fontweight="bold", va="center")
    else:
        ax_bg.text(tx0 + 3, ty0 + 38.5, "PART TITLE / FREEFORM CAUSTIC OPTIC", fontsize=5.5, color="#555555", va="top")
        ax_bg.text(tx0 + 3, ty0 + 31.5, f"{title_str}  [{meta['stem']}]", fontsize=8.5, fontweight="bold", va="center")
        ax_bg.text(tx0 + 3, ty0 + 25.5, "MATERIAL & OPTICAL INDEX", fontsize=5.5, color="#555555", va="top")
        ax_bg.text(
            tx0 + 3, ty0 + 18.5,
            f"Optical Cast PMMA  (n={meta['ior']:.5f} @ {meta.get('wavelength_nm', 532.0):.0f} nm)",
            fontsize=7.2, fontweight="bold", va="center",
        )

    ax_bg.text(tx0 + 89, ty0 + 25.5, "UNITS", fontsize=5.5, color="#555555", va="top")
    ax_bg.text(tx0 + 89, ty0 + 18.5, "MILLIMETERS", fontsize=7.2, fontweight="bold", va="center")
    ax_bg.text(tx0 + 129, ty0 + 25.5, "REV / DATE", fontsize=5.5, color="#555555", va="top")
    ax_bg.text(tx0 + 129, ty0 + 18.5, f"Rev {rev} | {today_str}", fontsize=6.8, va="center")

    ax_bg.text(tx0 + 3, ty0 + 11.5, "UNLESS OTHERWISE SPECIFIED", fontsize=5.5, color="#555555", va="top")
    ax_bg.text(
        tx0 + 3, ty0 + 4.8,
        "Linear: ±0.05 mm (mold) | ±0.10 mm (part) | Break outer edges 0.3×45°"
        if is_mold
        else "Linear: ±0.10 mm | Ang: ±0.5° | Break outer edges 0.3×45° (outside CA)",
        fontsize=6.0, va="center",
    )
    ax_bg.text(tx0 + 89, ty0 + 11.5, "PROJECTION", fontsize=5.5, color="#555555", va="top")
    ax_bg.text(tx0 + 89, ty0 + 4.8, "3rd Angle (ISO)", fontsize=6.8, va="center")
    ax_bg.text(tx0 + 129, ty0 + 11.5, "SHEET", fontsize=5.5, color="#555555", va="top")
    ax_bg.text(tx0 + 129, ty0 + 4.8, f"{sheet_num} of {total_sheets}  (A3)", fontsize=7.2, fontweight="bold", va="center")
    return ax_bg


def export_engineering_drawing_pdf(
    eval_surf: ExactExitSurface | NegativeMoldSurface,
    nurbs: dict,
    surf: dict,
    meta: dict,
    sts_dyn: dict,
    out_pdf: Path,
) -> None:
    """Generate a crisp 2-sheet A3 Landscape optical/mold engineering drawing + STS dynamics PDF."""
    is_mold = getattr(eval_surf, "is_mold", False)
    r_out = eval_surf.r_out
    r_cav = eval_surf.r_cav if is_mold else eval_surf.r_out
    r_ap = eval_surf.r_ap
    flat_y = eval_surf.flat_y
    flat_x = math.sqrt(max(r_cav * r_cav - flat_y * flat_y, 1e-9))
    chord_len = 2.0 * flat_x
    z_min = eval_surf.z_min
    z_max = eval_surf.z_max
    sag = eval_surf.sag_mm
    mfg = meta.get("manufacturability", {})
    ver = meta.get("verification", {})

    # Evaluation grid
    n_plot = 281
    ax_mm = np.linspace(-r_out, r_out, n_plot)
    XX, YY = np.meshgrid(ax_mm, ax_mm, indexing="ij")
    ZZ = eval_surf.evaluate(XX, YY, with_normals=False)
    ZZ_cav = eval_surf.evaluate_cavity_only(XX, YY, with_normals=False) if is_mold else ZZ
    dmm = float(ax_mm[1] - ax_mm[0])
    dZ_dx, dZ_dy = np.gradient(ZZ_cav, dmm, dmm)
    slope_deg = np.degrees(np.arctan(np.hypot(dZ_dx, dZ_dy)))
    in_disk = (np.hypot(XX, YY) <= r_out) if is_mold else ((np.hypot(XX, YY) <= r_out) & (YY <= flat_y))
    in_ca = np.hypot(XX, YY) <= r_ap

    top_shift = 0.025 if is_mold else 0.0

    with PdfPages(str(out_pdf)) as pdf:
        # =====================================================================
        # SHEET 1: Mechanical & Optical Drawing (Plan + Section A-A + Specs)
        # =====================================================================
        fig1 = plt.figure(figsize=(420 / 25.4, 297 / 25.4), dpi=200)
        _draw_sheet_frame(fig1, 1, 2, meta, eval_surf)

        # --- View 1: Plan View ---
        ax_plan = fig1.add_axes([0.055, 0.355, 0.40, 0.56 - top_shift])
        ax_plan.set_aspect("equal")
        ax_plan.set_xlim(-r_out * 1.48, r_out * 1.48)
        ax_plan.set_ylim(-r_out * 1.38, r_out * 1.44)
        ax_plan.axis("off")
        ax_plan.set_title(
            "FRONT / PLAN VIEW — INVERTED NEGATIVE MOLD CAVITY (SCALE NTS)"
            if is_mold
            else "FRONT / PLAN VIEW — S2 FREEFORM CAUSTIC EXIT FACE (SCALE NTS)",
            fontsize=8.3, fontweight="bold", pad=5,
        )

        # Topographic relief contours inside CA
        Z_masked = np.where(in_ca, ZZ_cav, np.nan)
        z_lo_c = float(np.nanmin(Z_masked))
        z_hi_c = float(np.nanmax(Z_masked))
        ax_plan.contour(XX, YY, Z_masked, levels=np.linspace(z_lo_c, z_hi_c, 11), colors="#6B8EAE", linewidths=0.45, alpha=0.75)

        # Cavity / lens perimeter (arc + clocking D-flat at +Y)
        th_r = math.degrees(math.atan2(flat_y, flat_x))
        th_l = math.degrees(math.atan2(flat_y, -flat_x))
        th_arc = np.radians(np.linspace(th_l, th_r + 360.0, 400))
        if is_mold:
            # Outer Ø 90 mm steel/NiP insert ring + 4x M4 mounting holes on bolt circle
            ax_plan.add_patch(Circle((0, 0), r_out, fill=False, ec="#111111", lw=1.5))
            r_bc = 0.5 * (r_out + r_cav + eval_surf.draft_run_mm)
            ax_plan.add_patch(Circle((0, 0), r_bc, fill=False, ec="#888888", lw=0.45, ls=":"))
            for ang_h in [45, 135, 225, 315]:
                hx = r_bc * math.cos(math.radians(ang_h))
                hy = r_bc * math.sin(math.radians(ang_h))
                ax_plan.add_patch(Circle((hx, hy), 2.1, fill=False, ec="#333333", lw=0.8))
                ax_plan.plot([hx - 3.2, hx + 3.2], [hy, hy], color="#666666", lw=0.4)
                ax_plan.plot([hx, hx], [hy - 3.2, hy + 3.2], color="#666666", lw=0.4)
            # Cavity wall outline (solid crimson/dark)
            ax_plan.plot(r_cav * np.cos(th_arc), r_cav * np.sin(th_arc), color="#9B2226", lw=1.3)
            ax_plan.plot([-flat_x, flat_x], [flat_y, flat_y], color="#9B2226", lw=1.5)
        else:
            ax_plan.plot(r_cav * np.cos(th_arc), r_cav * np.sin(th_arc), color="#111111", lw=1.4)
            ax_plan.plot([-flat_x, flat_x], [flat_y, flat_y], color="#111111", lw=1.6)

        ax_plan.add_patch(Circle((0, 0), r_ap, fill=False, ec="#0B5394", lw=1.0, ls="--"))
        ax_plan.plot([-r_out * 1.15, r_out * 1.15], [0, 0], color="#888888", lw=0.5, ls="-.")
        ax_plan.plot([0, 0], [-r_out * 1.15, r_out * 1.15], color="#888888", lw=0.5, ls="-.")

        for sx in [-r_out * 1.18, r_out * 1.18]:
            ax_plan.plot([sx, sx], [0, -7], color="#C0392B", lw=1.2)
            ax_plan.annotate("", xy=(sx, 0), xytext=(sx, -7), arrowprops=dict(arrowstyle="->", color="#C0392B", lw=1.2))
            ax_plan.text(sx, -10.5, "A", fontsize=8.5, fontweight="bold", color="#C0392B", ha="center", va="center")

        # Outer Diameter dimension (bottom)
        ax_plan.plot([-r_out, -r_out], [0, -r_out * 1.24], color="#444444", lw=0.45)
        ax_plan.plot([r_out, r_out], [0, -r_out * 1.24], color="#444444", lw=0.45)
        _draw_dim_line(
            ax_plan, (-r_out, -r_out * 1.20), (r_out, -r_out * 1.20),
            f"{'INSERT ' if is_mold else ''}Ø {eval_surf.outer_dia_mm:.2f} ± {'0.05' if is_mold else '0.10'}", fontsize=7.2
        )

        # Clear Aperture / Cavity callout
        ang_ca = math.radians(-42)
        ax_plan.annotate(
            f"OPTICAL CA Ø {eval_surf.clear_ap_mm:.2f}\n(CAVITY Ø {eval_surf.cav_dia_mm:.2f})"
            if is_mold
            else f"CLEAR APERTURE\nCA Ø {eval_surf.clear_ap_mm:.2f} (OPTICAL ZONE)",
            xy=(r_ap * math.cos(ang_ca), r_ap * math.sin(ang_ca)),
            xytext=(r_out * 0.90, -r_out * 0.85),
            fontsize=6.6, color="#0B5394", fontweight="bold",
            arrowprops=dict(arrowstyle="->", color="#0B5394", lw=0.8),
            ha="left", va="top",
        )

        # D-Flat clocking dimension
        ax_plan.plot([flat_x, r_out * 1.28], [flat_y, flat_y], color="#444444", lw=0.45)
        ax_plan.plot([0, r_out * 1.28], [0, 0], color="#444444", lw=0.45)
        _draw_dim_line(ax_plan, (r_out * 1.23, 0), (r_out * 1.23, flat_y), f"{flat_y:.2f} ± 0.05", fontsize=6.8)
        ax_plan.plot([-flat_x, -flat_x], [flat_y, r_out * 1.24], color="#444444", lw=0.45)
        ax_plan.plot([flat_x, flat_x], [flat_y, r_out * 1.24], color="#444444", lw=0.45)
        _draw_dim_line(
            ax_plan, (-flat_x, r_out * 1.19), (flat_x, r_out * 1.19),
            f"D-FLAT KEY {chord_len:.2f}", fontsize=6.6
        )
        ax_plan.text(
            0, r_out * 1.33,
            "▲ CLOCKING KEY (+Y = TOP OF CAST BROCADE; X FLIPPED FOR DEMOLD)"
            if is_mold
            else "▲ CLOCKING FLAT (+Y = TOP OF PROJECTED BROCADE)",
            fontsize=6.5, fontweight="bold", ha="center", color="#9B2226" if is_mold else "#111111",
        )

        # Left side callout
        if is_mold:
            ax_plan.annotate(
                f"FLAT PARTING LAND\nZ = {eval_surf.z_parting:.2f} (GLASS S1 SEAT)\n4× M4 BOLTS ON Ø {2*r_bc:.1f}",
                xy=(-r_out * 0.92, r_out * 0.20),
                xytext=(-r_out * 1.45, r_out * 0.68),
                fontsize=6.2, color="#333333",
                arrowprops=dict(arrowstyle="->", color="#444444", lw=0.7),
                ha="left", va="bottom",
            )
        else:
            ax_plan.annotate(
                f"MOUNTING RIM\n({0.5*(eval_surf.outer_dia_mm - eval_surf.clear_ap_mm):.1f} mm WIDE, FLAT Z={eval_surf.rim_z:.2f})",
                xy=(-r_out * 0.96, r_out * 0.16),
                xytext=(-r_out * 1.44, r_out * 0.65),
                fontsize=6.5, color="#333333",
                arrowprops=dict(arrowstyle="->", color="#444444", lw=0.7),
                ha="left", va="bottom",
            )

        # --- View 2: Section A-A (X-Z Cross-Section through Y = 0) ---
        ax_sec = fig1.add_axes([0.055, 0.075, 0.48, 0.245])
        x_sec = np.linspace(-r_out, r_out, 601)
        z_sec = eval_surf.evaluate(x_sec, np.zeros_like(x_sec), with_normals=False)
        z_scale = 1.35 if is_mold else 2.0
        poly_x = np.concatenate([[-r_out], x_sec, [r_out, -r_out]])
        poly_z = np.concatenate([[0.0], z_sec * z_scale, [0.0, 0.0]])
        fc_hatch = "#F5ECE4" if is_mold else "#EBF2F7"
        ec_prof = "#9B2226" if is_mold else "#0B5394"
        ax_sec.add_patch(Polygon(np.column_stack([poly_x, poly_z]), closed=True, fc=fc_hatch, ec="#111111", lw=1.2, hatch="///"))
        ax_sec.plot(x_sec, z_sec * z_scale, color=ec_prof, lw=1.5)
        ax_sec.axhline(0.0, color="#111111", lw=1.3)

        ax_sec.plot([-r_ap, -r_ap], [0, z_max * z_scale + 4], color="#0B5394", lw=0.7, ls="--")
        ax_sec.plot([r_ap, r_ap], [0, z_max * z_scale + 4], color="#0B5394", lw=0.7, ls="--")
        ax_sec.axvline(0.0, color="#888888", lw=0.5, ls="-.")

        # Datum A symbol at left edge of Z=0
        dx_a = -r_out + 4.5
        ax_sec.add_patch(Polygon([[dx_a, 0], [dx_a + 2.0, -3.5], [dx_a - 2.0, -3.5]], closed=True, fc="#111111", ec="#111111"))
        ax_sec.plot([dx_a, dx_a], [-3.5, -7.2], color="#111111", lw=0.8)
        ax_sec.add_patch(Rectangle((dx_a - 2.5, -11.5), 5.0, 4.3, fill=True, fc="white", ec="#111111", lw=0.9))
        ax_sec.text(dx_a, -9.35, "A", fontsize=7.5, fontweight="bold", ha="center", va="center")

        # Right vertical dimension
        ax_sec.plot([r_out, r_out + 11], [0, 0], color="#444444", lw=0.45)
        ax_sec.plot([r_out, r_out + 11], [eval_surf.rim_z * z_scale, eval_surf.rim_z * z_scale], color="#444444", lw=0.45)
        _draw_dim_line(
            ax_sec, (r_out + 8.5, 0), (r_out + 8.5, eval_surf.rim_z * z_scale),
            f"{'Z_parting' if is_mold else 'Z_rim'}\n{eval_surf.rim_z:.2f}±0.05", fontsize=6.6
        )

        # Left vertical dimension
        z_left_ref = eval_surf.mold_base_mm if is_mold else z_max
        ax_sec.plot([-r_out - 11, -r_out], [0, 0], color="#444444", lw=0.45)
        ax_sec.plot([-r_out - 11, 0], [z_left_ref * z_scale, z_left_ref * z_scale], color="#444444", lw=0.4, ls=":")
        _draw_dim_line(
            ax_sec, (-r_out - 8.5, 0), (-r_out - 8.5, z_left_ref * z_scale),
            f"{'Z_base' if is_mold else 'Z_max'}\n{z_left_ref:.2f}", fontsize=6.6
        )

        if is_mold:
            idx_pk = int(np.argmax(z_sec[np.abs(x_sec) <= r_ap]))
            x_pk = x_sec[np.abs(x_sec) <= r_ap][idx_pk]
            z_pk = z_sec[np.abs(x_sec) <= r_ap][idx_pk]
            ax_sec.annotate(
                f"CONVEX CAUSTIC RIDGES (Z_cav={z_min:.2f}..{eval_surf.z_cav_max:.2f}) | {eval_surf.draft_deg:.1f}° DRAFT WALL",
                xy=(x_pk, z_pk * z_scale),
                xytext=(0, z_max * z_scale + 7.5),
                fontsize=6.8, fontweight="bold", color="#9B2226", ha="center",
                arrowprops=dict(arrowstyle="->", color="#9B2226", lw=0.7),
            )
            ax_sec.text(1.5, -5.2, "MOLD BACK DATUM A (Z = 0.000, PARALLEL TO PARTING LAND ≤ 10 µm)", fontsize=6.5, fontweight="bold", ha="center")
        else:
            idx_min = int(np.argmin(z_sec))
            ax_sec.annotate(
                f"Z_min = {z_min:.2f} mm  |  ACTIVE SAG ΔZ = {sag:.3f} mm",
                xy=(x_sec[idx_min], z_sec[idx_min] * z_scale),
                xytext=(0, z_max * z_scale + 7.0),
                fontsize=7.2, fontweight="bold", color="#0B5394", ha="center",
                arrowprops=dict(arrowstyle="->", color="#0B5394", lw=0.7),
            )
            ax_sec.text(1.5, -5.2, "S1: FLAT OPTICAL ENTRANCE FACE (DATUM A, Z = 0.000, FLATNESS ≤ 10 µm)", fontsize=6.7, fontweight="bold", ha="center")

        _draw_dim_line(ax_sec, (-r_ap, z_max * z_scale + 2.5), (r_ap, z_max * z_scale + 2.5), f"CA Ø {eval_surf.clear_ap_mm:.2f}", fontsize=6.8, color="#0B5394")
        ax_sec.annotate(
            "0.3×45° CHAMFER\n(OUTER EDGES ONLY)",
            xy=(r_out, 0), xytext=(r_out - 3.0, -10.8),
            fontsize=6.0, arrowprops=dict(arrowstyle="->", color="#444444", lw=0.65), ha="center",
        )
        ax_sec.set_xlim(-r_out - 16, r_out + 18)
        ax_sec.set_ylim(-13.5, z_max * z_scale + 12.0)
        ax_sec.axis("off")
        ax_sec.set_title(
            f"SECTION A–A (Y = 0, VERTICAL Z SCALE {z_scale:.2g}:1 FOR CLARITY — ALL DIMENSIONS TRUE mm)",
            fontsize=8.0, fontweight="bold", pad=3,
        )

        # --- Right Panel: ISO 10110 & STS Manufacturing Specification Block ---
        ax_spec = fig1.add_axes([0.555, 0.21, 0.41, 0.715 - top_shift])
        ax_spec.set_xlim(0, 100)
        ax_spec.set_ylim(0, 100)
        ax_spec.axis("off")

        hdr_col = "#9B2226" if is_mold else "#1B365D"
        ax_spec.add_patch(Rectangle((0, 0), 100, 100, fill=True, fc="#FCFDFE", ec="#111111", lw=0.9))
        ax_spec.add_patch(Rectangle((0, 93.5), 100, 6.5, fill=True, fc=hdr_col, ec="#111111", lw=0.9))
        ax_spec.text(
            50, 96.75,
            "MASTER MOLD INSERT & STS DIAMOND-TURNING SPECIFICATIONS"
            if is_mold
            else "OPTICAL & MANUFACTURING SPECIFICATIONS (ISO 10110 / CNC / STS)",
            fontsize=7.8, fontweight="bold", color="white", ha="center", va="center",
        )

        mold_dev = mfg.get("mold_tool_max_deviation_um", 0.0)
        dir_dev = mfg.get("tool_max_deviation_um", 0.0)

        if is_mold:
            spec_rows = [
                ("1. Mold Material", f"{eval_surf.mold_material} (high-phosphorus optical NiP ≥ 150 µm)."),
                ("2. Target Cast Resin", f"Optical UV acrylate / cast PMMA (n={meta['ior']:.5f} @ {meta.get('wavelength_nm', 532.0):.0f} nm)."),
                ("3. Shrinkage Scaling", f"Pre-compensated XY = +{eval_surf.shrink_xy_pct:.2f}% (×{eval_surf.scale_xy:.5f}) | Z = +{eval_surf.shrink_z_pct:.2f}% (×{eval_surf.scale_z:.5f})."),
                ("4. Handedness (Flip)", "INVERTED NEGATIVE: X_mold = −X_part so cast part matches upright brocade on demold."),
                ("5. Insert Geometry", f"Insert OD Ø {eval_surf.outer_dia_mm:.2f} ± 0.05 mm | Cavity Ø {eval_surf.cav_dia_mm:.2f} mm | CA Ø {eval_surf.clear_ap_mm:.2f} mm."),
                ("6. Elevations (Z)", f"Back Z=0 | Base Z_min={eval_surf.z_min:.3f} | Rim Land={eval_surf.z_rim_land:.3f} | Parting={eval_surf.z_parting:.3f} mm."),
                ("7. Demold Draft", f"{eval_surf.draft_deg:.1f}° tapered sidewall (rim to parting plane); clocking D-flat key at +Y={flat_y:.2f} mm."),
                ("8. Zero-Fillet Advantage", f"Convex ridges cut SHARP: R=0.5mm max dev = {mold_dev:.2f} µm (vs {dir_dev:.2f} µm cutting PMMA directly!)."),
                ("9. Form & Roughness", "Cavity over CA: PV ≤ 3–5 µm (RMS ≤ 1 µm); Direct diamond-turned Ra ≤ 5 nm (NO buffing!)."),
                ("10. Parting Flatness", "Parting plane (Z_parting) flatness ≤ 5 µm, parallel to Datum A ≤ 10 µm (seats flat S1 glass)."),
                ("11. Max Cavity Slope", f"{mfg.get('max_slope_deg', meta.get('max_slope_deg', 0.0)):.2f}° (clearance margin +{mfg.get('slope_margin_deg', 0.0):.1f}° vs 15° relief budget)."),
                ("12. STS Safe RPM", f"@{sts_dyn['max_accel_limit_g']:.0f}g slide limit: {sts_dyn['rpm_const_safe']:.1f} RPM (const) / {sts_dyn['rpm_median_safe']:.1f} RPM (med adaptive)."),
                ("13. STS Cycle Time", f"Finish ({sts_dyn['finish_feed_um_rev']:.0f} µm/rev, Ra≈{sts_dyn['kinematic_scallop_ra_nm']:.1f} nm): {sts_dyn['total_cycle_const_min']:.0f} min const → {sts_dyn['total_cycle_var_min']:.0f} min var ({sts_dyn['var_rpm_speedup']:.1f}×)."),
                ("14. Release & Handling", "Optional fluorosilane/DLC nano-release coating (<10 nm); never touch cavity ridges."),
                ("15. CAD Hierarchy", f"Use Polar/Cartesian CSV for STS/FTS; STEP/IGES NURBS RMS={nurbs['fit_rms_um']:.2f} µm (p95={nurbs['fit_p95_um']:.2f} µm)."),
                ("16. First-Article QC", f"Cast 1 PMMA test piece against flat glass on parting plane → check {meta['proj_mm']:.0f}×{meta['proj_mm']:.0f} mm caustic."),
            ]
        else:
            spec_rows = [
                ("1. Material", "Optical-Grade Cast PMMA (e.g., Acrylite / Altuglas / Shinkolite). NO extruded PMMA."),
                ("2. Refractive Index", f"Design n = {meta['ior']:.5f} ± 0.002 at λ = {meta.get('wavelength_nm', 532.0):.0f} nm (request lot CoA)."),
                ("3. Outer Geometry", f"Ø {eval_surf.outer_dia_mm:.2f} ± 0.10 mm; Clocking D-flat at Y = +{flat_y:.2f} ± 0.05 mm (chord {chord_len:.2f} mm)."),
                ("4. Clear Aperture", f"CA Ø {eval_surf.clear_ap_mm:.2f} mm concentric within ±0.05 mm (exit CA Ø {meta.get('exit_clear_ap_mm', eval_surf.clear_ap_mm):.2f} mm)."),
                ("5. Thickness / Sag", f"Base Z_min = {z_min:.3f} mm | Rim Z_rim = {eval_surf.rim_z:.3f} ± 0.05 mm | Max Z_max = {z_max:.3f} mm | Sag = {sag:.3f} mm."),
                ("6. Form Accuracy (S2)", "PV ≤ 5–10 µm (RMS ≤ 2 µm) over Clear Aperture against exact CSV/STEP surface data."),
                ("7. Roughness (S1, S2)", "Optical polish: Ra ≤ 10 nm (diamond-turned) or Ra ≤ 20 nm (micro-milled + light polish)."),
                ("8. Valley Preservation", "CRITICAL: Do NOT aggressively buff S2. Sharp concave caustic creases must be preserved."),
                ("9. S1 Flatness & Par.", "S1 (Z=0 entrance face) flatness ≤ 10 µm over CA; parallelism to rim ≤ 0.05 mm."),
                ("10. Scratch–Dig", "60-40 (MIL-PRF-13830B) / ISO 10110-7: 5/ 3×0.16 over Clear Aperture."),
                ("11. Max Surface Slope", f"{mfg.get('max_slope_deg', meta.get('max_slope_deg', 0.0)):.2f}° (clearance margin +{mfg.get('slope_margin_deg', 0.0):.1f}° vs 15° relief budget)."),
                ("12. STS Safe RPM", f"@{sts_dyn['max_accel_limit_g']:.0f}g slide limit: {sts_dyn['rpm_const_safe']:.1f} RPM (const) / {sts_dyn['rpm_median_safe']:.1f} RPM (med adaptive)."),
                ("13. STS Cycle Time", f"Total est ({sts_dyn['finish_feed_um_rev']:.0f} µm/rev, Ra≈{sts_dyn['kinematic_scallop_ra_nm']:.1f} nm): {sts_dyn['total_cycle_const_min']:.0f} min const → {sts_dyn['total_cycle_var_min']:.0f} min var ({sts_dyn['var_rpm_speedup']:.1f}×)."),
                ("14. Tool Nose Radius", f"Direct PMMA R=0.5mm dev={dir_dev:.2f} µm (vs {mold_dev:.2f} µm on Negative NiP Mold); rec. R=0.20–0.25 mm."),
                ("15. CAD Data Hierarchy", f"Prefer Polar/Cartesian CSV for STS/FTS; STEP/IGES NURBS fit RMS={nurbs['fit_rms_um']:.2f} µm (p95={nurbs['fit_p95_um']:.2f} µm)."),
                ("16. Optical QC Test", f"Ø0.8 mm LED at Z=−{meta['source_mm']:.0f} mm (S1 side), D-flat UP → {meta['proj_mm']:.0f}×{meta['proj_mm']:.0f} mm motif at +{meta['screen_mm']:.0f} mm."),
            ]

        y_cur = 90.0
        dy_row = 5.45
        for idx_r, (k_txt, v_txt) in enumerate(spec_rows):
            if idx_r % 2 == 1:
                ax_spec.add_patch(Rectangle((0.3, y_cur - 3.6), 99.4, dy_row, fill=True, fc="#F3F6FA", ec="none"))
            ax_spec.text(2.0, y_cur - 0.8, k_txt, fontsize=6.6, fontweight="bold", color=hdr_col, va="center")
            ax_spec.text(26.5, y_cur - 0.8, v_txt, fontsize=6.25, color="#111111", va="center")
            y_cur -= dy_row

        pdf.savefig(fig1)
        plt.close(fig1)

        # =====================================================================
        # SHEET 2: Metrology Maps + STS Dynamic RPM(r)/Cycle-Time + Centerlines
        # =====================================================================
        fig2 = plt.figure(figsize=(420 / 25.4, 297 / 25.4), dpi=200)
        _draw_sheet_frame(fig2, 2, 2, meta, eval_surf)

        y_top_row = 0.505 - (0.025 if is_mold else 0.0)
        h_top_row = 0.405 - (0.015 if is_mold else 0.0)

        # Panel 2A: Height Map
        ax_h = fig2.add_axes([0.055, y_top_row, 0.245, h_top_row])
        Z_show = np.where(in_disk, ZZ, np.nan)
        im_h = ax_h.imshow(
            Z_show.T, origin="lower", extent=[-r_out, r_out, -r_out, r_out],
            cmap="viridis", vmin=float(np.nanmin(Z_show)), vmax=float(np.nanmax(Z_show)),
        )
        ax_h.add_patch(Circle((0, 0), r_ap, fill=False, ec="white", lw=1.0, ls="--"))
        if is_mold:
            ax_h.add_patch(Circle((0, 0), r_cav, fill=False, ec="#FFCC00", lw=0.9))
        ax_h.plot([-flat_x, flat_x], [flat_y, flat_y], color="white", lw=1.5)
        ax_h.set_title(
            f"{'MOLD CAVITY' if is_mold else 'S2'} HEIGHT MAP Z(X, Y) [mm]\nOptical Sag = {sag:.3f} mm  (CA dashed)",
            fontsize=7.8, fontweight="bold",
        )
        ax_h.set_xlabel("X [mm]", fontsize=7)
        ax_h.set_ylabel("Y [mm]  (+Y = D-Flat)", fontsize=7)
        ax_h.tick_params(labelsize=6.5)
        cb_h = fig2.colorbar(im_h, ax=ax_h, fraction=0.046, pad=0.03)
        cb_h.ax.tick_params(labelsize=6.5)
        cb_h.set_label("Z [mm]", fontsize=6.8)

        # Panel 2B: Slope Map
        ax_s = fig2.add_axes([0.390, y_top_row, 0.245, h_top_row])
        S_show = np.where(in_ca, slope_deg, np.nan)
        s_vmax = max(float(np.nanmax(S_show)), 10.0)
        im_s = ax_s.imshow(
            S_show.T, origin="lower", extent=[-r_out, r_out, -r_out, r_out],
            cmap="inferno", vmin=0.0, vmax=s_vmax,
        )
        ax_s.add_patch(Circle((0, 0), r_ap, fill=False, ec="#00E5FF", lw=1.0, ls="--"))
        ax_s.add_patch(Circle((0, 0), r_cav, fill=False, ec="#999999", lw=0.7))
        ax_s.set_title(
            f"LOCAL SLOPE |∇Z| [deg]\nMax = {mfg.get('max_slope_deg', s_vmax):.2f}° (limit 15.0°)",
            fontsize=7.8, fontweight="bold",
        )
        ax_s.set_xlabel("X [mm]", fontsize=7)
        ax_s.set_ylabel("Y [mm]", fontsize=7)
        ax_s.tick_params(labelsize=6.5)
        cb_s = fig2.colorbar(im_s, ax=ax_s, fraction=0.046, pad=0.03)
        cb_s.ax.tick_params(labelsize=6.5)
        cb_s.set_label("Slope [deg]", fontsize=6.8)

        # Panel 2C: Expected Projected Caustic QC Reference
        ax_qc = fig2.add_axes([0.720, y_top_row, 0.245, h_top_row])
        if "target_rgb_lin" in surf:
            rgb_t = np.asarray(surf["target_rgb_lin"], dtype=np.float64)
            qc_srgb = np.power(np.clip(rgb_t[:, ::-1, :], 0.0, 1.0), 1.0 / 2.2)
            ax_qc.imshow(qc_srgb, origin="lower", extent=[-0.5 * meta["proj_mm"], 0.5 * meta["proj_mm"], -0.5 * meta["proj_mm"], 0.5 * meta["proj_mm"]])
        else:
            lum_t = np.asarray(surf["target_lum"], dtype=np.float64)
            ax_qc.imshow(lum_t[:, ::-1], origin="lower", cmap="gray", extent=[-0.5 * meta["proj_mm"], 0.5 * meta["proj_mm"], -0.5 * meta["proj_mm"], 0.5 * meta["proj_mm"]])
        ax_qc.set_title(
            f"{'EXPECTED CAST PART BENCH QC' if is_mold else 'EXPECTED BENCH QC PROJECTION'}\n{meta['proj_mm']:.0f}×{meta['proj_mm']:.0f} mm @ Z=+{meta['screen_mm']:.0f} mm (D-Flat UP)",
            fontsize=7.8, fontweight="bold",
        )
        ax_qc.set_xlabel("Screen X [mm]", fontsize=7)
        ax_qc.set_ylabel("Screen Y [mm]", fontsize=7)
        ax_qc.tick_params(labelsize=6.5)

        # Panel 2D (Bottom-Left): Centerline Height Profiles
        ax_prof = fig2.add_axes([0.055, 0.105, 0.235, 0.305])
        x_p = np.linspace(-r_out, r_out, 501)
        z_h = eval_surf.evaluate(x_p, np.zeros_like(x_p), with_normals=False)
        y_p = np.linspace(-r_out, r_out if is_mold else flat_y, 501)
        z_v = eval_surf.evaluate(np.zeros_like(y_p), y_p, with_normals=False)
        ax_prof.plot(x_p, z_h, color="#0B5394", lw=1.1, label="Horizontal (Y=0)")
        ax_prof.plot(y_p, z_v, color="#C0392B", lw=0.95, ls="--", label="Vertical (X=0)")
        ax_prof.axvline(-r_ap, color="#666666", lw=0.55, ls=":")
        ax_prof.axvline(r_ap, color="#666666", lw=0.55, ls=":")
        ax_prof.set_title("CENTERLINE PROFILES Z(X,0) & Z(0,Y) [mm]", fontsize=7.4, fontweight="bold")
        ax_prof.set_xlabel("Position [mm] (CA = ±{:.1f})".format(r_ap), fontsize=6.8)
        ax_prof.set_ylabel("Z above Datum A [mm]", fontsize=6.8)
        ax_prof.grid(True, lw=0.35, alpha=0.45)
        ax_prof.legend(fontsize=6.3, loc="best")
        ax_prof.tick_params(labelsize=6.3)

        # Panel 2E (Bottom-Center): STS Dynamic Safe Spindle Speed RPM(r) & Azimuthal Stroke!
        ax_sts = fig2.add_axes([0.335, 0.105, 0.220, 0.305])
        r_prof = np.asarray(sts_dyn["r_mm_profile"], dtype=np.float64)
        rpm_prof = np.asarray(sts_dyn["rpm_safe_profile"], dtype=np.float64)
        az_prof = np.asarray(sts_dyn["az_pv_mm_profile"], dtype=np.float64)
        l1 = ax_sts.plot(r_prof, rpm_prof, color="#1B365D", lw=1.4, label=f"Safe RPM(r) @{sts_dyn['max_accel_limit_g']:.0f}g")
        ax_sts.axhline(sts_dyn["rpm_const_safe"], color="#C0392B", lw=0.9, ls="--", label=f"Const RPM = {sts_dyn['rpm_const_safe']:.1f}")
        ax_sts.fill_between(r_prof, sts_dyn["rpm_const_safe"], rpm_prof, color="#1B365D", alpha=0.10)
        ax_sts.set_xlabel("Radius r [mm]", fontsize=6.8)
        ax_sts.set_ylabel("Safe Spindle Speed [RPM]", fontsize=6.8, color="#1B365D")
        ax_sts.tick_params(labelsize=6.3)
        ax_sts.grid(True, lw=0.35, alpha=0.45)
        ax_sts2 = ax_sts.twinx()
        l2 = ax_sts2.plot(r_prof, az_prof, color="#D97706", lw=1.0, ls=":", label="Azimuthal PV [mm]")
        ax_sts2.set_ylabel("Azimuthal Stroke PV [mm]", fontsize=6.5, color="#D97706")
        ax_sts2.tick_params(labelsize=6.2, colors="#D97706")
        ax_sts.set_title(
            f"STS DYNAMICS ({sts_dyn['total_cycle_const_min']:.0f}m const → {sts_dyn['total_cycle_var_min']:.0f}m var)",
            fontsize=7.3, fontweight="bold",
        )
        lines_leg = l1 + ax_sts.get_lines()[1:2] + l2
        ax_sts.legend(lines_leg, [ln.get_label() for ln in lines_leg], fontsize=5.8, loc="upper right")

        # Panel 2F (Bottom-Right above Title Block): Manifest & Direct-vs-Mold Comparison
        ax_man = fig2.add_axes([0.595, 0.215, 0.37, 0.205])
        ax_man.set_xlim(0, 100)
        ax_man.set_ylim(0, 100)
        ax_man.axis("off")
        ax_man.add_patch(Rectangle((0, 0), 100, 100, fill=True, fc="#FCFDFE", ec="#111111", lw=0.8))
        ax_man.add_patch(Rectangle((0, 82), 100, 18, fill=True, fc=hdr_col, ec="#111111", lw=0.8))
        ax_man.text(50, 91, "PACKAGE MANIFEST, STS CYCLE & TOOL-FILLET COMPARISON", fontsize=7.0, fontweight="bold", color="white", ha="center", va="center")

        pfx = f"{meta['stem']}_mold" if is_mold else meta["stem"]
        f_col = max(34, len(pfx) + 19)
        if is_mold:
            man_lines = [
                f"• {pfx + '_drawing.pdf':<{f_col}s}: 2-sheet A3 Master Mold drawing",
                f"• {pfx + '_surface.step':<{f_col}s}: AP214 NURBS (RMS {nurbs['fit_rms_um']:.2f} µm)",
                f"• {pfx + '_surface.igs':<{f_col}s}: IGES 5.3 Type 128 + datums",
                f"• {pfx + '_polar_sts.csv':<{f_col}s}: STS Polar (r, θ, Z) cavity",
                f"• {pfx + '_cartesian.csv':<{f_col}s}: Exact (X,Y,Z,Nx,Ny,Nz)",
                f"• {pfx + '_insert.stl':<{f_col}s}: Ø{eval_surf.outer_dia_mm:.0f} mm mold insert STL",
                f"• Fillet R=0.5: PMMA {dir_dev:.2f} µm → NiP Mold {mold_dev:.2f} µm | Gates: {'PASS' if ver.get('all_pass') else 'CHECK'}",
            ]
        else:
            man_lines = [
                f"• {pfx + '_drawing.pdf':<{f_col}s}: 2-sheet A3 ISO-10110 drawing",
                f"• {pfx + '_optical_surface.step':<{f_col}s}: AP214 NURBS (RMS {nurbs['fit_rms_um']:.2f} µm)",
                f"• {pfx + '_optical_surface.igs':<{f_col}s}: IGES 5.3 Type 128 + datums",
                f"• {pfx + '_surface_polar_sts.csv':<{f_col}s}: STS Polar (r, θ, Z) heightfield",
                f"• {pfx + '_surface_cartesian.csv':<{f_col}s}: Exact (X,Y,Z,Nx,Ny,Nz)",
                f"• {pfx + '_lens.stl':<{f_col}s}: Watertight binary STL (mm)",
                f"• Gates: Stray={ver.get('stray_light_pct', 0.0):.2f}% | p95={ver.get('landing_err_p95_mm', 0.0):.3f}mm | Corr={ver.get('target_corr', 1.0):.4f}",
            ]
        yy = 72
        for ml in man_lines:
            ax_man.text(1.8, yy, ml, fontsize=5.6, family="monospace", va="center")
            yy -= 11.2

        pdf.savefig(fig2)
        plt.close(fig2)


# ---------------------------------------------------------------------------
# 8. Supplier Cover Sheet + ZIP Bundler
# ---------------------------------------------------------------------------

def export_single_mfg_pack(
    manifest_path: Path,
    nurbs_grid: int = 161,
    cart_step_mm: float = 0.25,
    polar_nr: int = 321,
    polar_nth: int = 720,
    flat_margin_mm: float = 0.8,
    mold_negative: bool = False,
    shrinkage_pct: float = 0.6,
    shrinkage_z_pct: float | None = None,
    mold_base_mm: float = 12.0,
    mold_od_mm: float | None = None,
    mold_draft_deg: float = 3.0,
    mold_material: str = "Electroless NiP (10-12% P, 150 um) on Stavax / C360 Brass",
    max_accel_g: float = 3.0,
    finish_feed_um_rev: float = 5.0,
) -> Path:
    meta = json.loads(manifest_path.read_text(encoding="utf-8"))
    stem = meta["stem"]
    surf_path = Path(meta.get("surface_npz", ""))
    if not surf_path.is_file():
        surf_path = manifest_path.with_name(f"{stem}_surface.npz")
    if not surf_path.is_file():
        raise FileNotFoundError(
            f"Missing exact surface file {surf_path}. Re-run caustic_forge.py on the mitsuba branch first."
        )

    surf = dict(np.load(surf_path))
    pos_surf = ExactExitSurface(surf, meta, flat_margin_mm=flat_margin_mm)

    if mold_negative:
        eval_surf: ExactExitSurface | NegativeMoldSurface = NegativeMoldSurface(
            pos_surf,
            shrinkage_xy_pct=shrinkage_pct,
            shrinkage_z_pct=shrinkage_z_pct,
            mold_base_mm=mold_base_mm,
            mold_od_mm=mold_od_mm,
            draft_deg=mold_draft_deg,
            mold_material=mold_material,
        )
        pack_tag = f"{stem}_mold_mfg_pack"
        pfx = f"{stem}_mold"
    else:
        eval_surf = pos_surf
        pack_tag = f"{stem}_mfg_pack"
        pfx = stem

    # Compute or retrieve STS dynamic kinematics (respects CLI --max-accel-g / --finish-feed)
    mfg = meta.get("manufacturability", {})
    sts_dyn = analyze_sts_dynamics(
        pos_surf.ze * (eval_surf.scale_z if mold_negative else 1.0),
        pos_surf.x0 * (eval_surf.scale_xy if mold_negative else 1.0),
        pos_surf.y0 * (eval_surf.scale_xy if mold_negative else 1.0),
        clear_ap_mm=eval_surf.clear_ap_mm,
        outer_dia_mm=eval_surf.cav_dia_mm if mold_negative else eval_surf.outer_dia_mm,
        max_accel_g=max_accel_g,
        feed_fin_um_rev=finish_feed_um_rev,
        tool_radius_mm=float(mfg.get("tool_radius_mm", 0.5)),
    )

    pack_dir = manifest_path.parent / pack_tag
    if pack_dir.exists():
        shutil.rmtree(pack_dir)
    pack_dir.mkdir(parents=True, exist_ok=True)

    print(f"\n=== Generating {'Negative NiP Master Mold' if mold_negative else 'Supplier Lens'} Pack: {pfx} ===")
    if mold_negative:
        print(
            f"  Mold Insert: OD={eval_surf.outer_dia_mm:.2f} mm | Cavity={eval_surf.cav_dia_mm:.2f} mm | "
            f"CA={eval_surf.clear_ap_mm:.2f} mm | Shrinkage XY={eval_surf.shrink_xy_pct:.2f}% Z={eval_surf.shrink_z_pct:.2f}%"
        )
        print(
            f"  Elevations : Z_base={eval_surf.z_min:.3f} mm | Z_rim_land={eval_surf.z_rim_land:.3f} mm | "
            f"Z_parting={eval_surf.z_parting:.3f} mm | Draft={eval_surf.draft_deg:.1f} deg"
        )
        # Built-in handedness + shrinkage round-trip verification (virtual cast & 180-deg demold flip!)
        chk_x = np.linspace(-pos_surf.r_ap * 0.8, pos_surf.r_ap * 0.8, 33)
        Xc, Yc = np.meshgrid(chk_x, chk_x, indexing="ij")
        in_c = np.hypot(Xc, Yc) <= pos_surf.r_ap * 0.8
        z_true = pos_surf.evaluate(Xc[in_c], Yc[in_c])
        # Virtual cast at mold coords (-X_p * scale_xy, Y_p * scale_xy), then shrink back by (1 - s_z):
        z_mold_eval = eval_surf.evaluate_cavity_only(-Xc[in_c] * eval_surf.scale_xy, Yc[in_c] * eval_surf.scale_xy)
        z_cast_shrunk = (eval_surf.z_parting - z_mold_eval) * (1.0 - eval_surf.s_z)
        roundtrip_err_um = float(np.max(np.abs(z_cast_shrunk - z_true)) * 1000.0)
        print(f"  [Mold Handedness & Shrinkage Self-Check] Max virtual cast-back error = {roundtrip_err_um:.4f} um [PASS]")
        assert roundtrip_err_um < 0.05, f"Mold handedness/shrinkage error too large: {roundtrip_err_um} um"
    else:
        print(
            f"  Geometry: D={eval_surf.outer_dia_mm:.2f} mm | CA={eval_surf.clear_ap_mm:.2f} mm | "
            f"Z_min={eval_surf.z_min:.3f} mm | Z_rim={eval_surf.rim_z:.3f} mm | "
            f"Z_max={eval_surf.z_max:.3f} mm | Sag={eval_surf.sag_mm:.3f} mm"
        )

    print(
        f"  [STS Dynamics @{sts_dyn['max_accel_limit_g']:.0f}g, {sts_dyn['finish_feed_um_rev']:.0f} um/rev] "
        f"Safe RPM={sts_dyn['rpm_const_safe']:.1f} (const) / {sts_dyn['rpm_median_safe']:.1f} (med var) | "
        f"Total lathe time: {sts_dyn['total_cycle_const_min']:.0f} min (const) -> {sts_dyn['total_cycle_var_min']:.0f} min (var, {sts_dyn['var_rpm_speedup']:.1f}x faster)"
    )

    print(f"  1) Fitting Marsden-identity bicubic NURBS surface ({nurbs_grid}x{nurbs_grid})...")
    nurbs = fit_nurbs_surface(eval_surf, n_ctrl=nurbs_grid)
    print(
        f"     CAD NURBS accuracy over CA: RMS={nurbs['fit_rms_um']:.2f} um | "
        f"p95={nurbs['fit_p95_um']:.2f} um | max={nurbs['fit_pv_um']:.2f} um"
    )

    step_path = pack_dir / (f"{pfx}_surface.step" if mold_negative else f"{pfx}_optical_surface.step")
    igs_path = pack_dir / (f"{pfx}_surface.igs" if mold_negative else f"{pfx}_optical_surface.igs")
    cart_csv = pack_dir / (f"{pfx}_cartesian.csv" if mold_negative else f"{pfx}_surface_cartesian.csv")
    polar_csv = pack_dir / (f"{pfx}_polar_sts.csv" if mold_negative else f"{pfx}_surface_polar_sts.csv")
    pdf_path = pack_dir / f"{pfx}_drawing.pdf"
    readme_path = pack_dir / (f"{stem}_MOLD_SUPPLIER_README.txt" if mold_negative else f"{stem}_SUPPLIER_README.txt")

    print("  2) Writing ISO-10303-21 AP214 STEP (.step) & IGES 5.3 (.igs) in mm...")
    export_step_ap214(nurbs, eval_surf, meta, step_path)
    export_iges_53(nurbs, eval_surf, meta, igs_path)

    print("  3) Writing exact Cartesian & Polar STS/FTS heightfield tables (.csv)...")
    n_cart, n_polar = export_heightfield_tables(
        eval_surf, meta, cart_csv, polar_csv,
        cart_step_mm=cart_step_mm, polar_nr=polar_nr, polar_nth=polar_nth,
    )

    if mold_negative:
        stl_out = pack_dir / f"{pfx}_insert.stl"
        print("  4) Writing watertight negative mold insert STL...")
        n_tris = export_mold_insert_stl(eval_surf, stl_out)
        print(f"     Written: {stl_out.name} ({n_tris:,} tris)")
    else:
        for key in ["stl_path", "colormask_path"]:
            src = Path(meta.get(key, "")) if meta.get(key) else None
            if src and src.is_file():
                shutil.copy2(src, pack_dir / src.name)

    print("  5) Rendering 2-sheet A3 ISO-10110 engineering drawing PDF (with STS dynamics)...")
    export_engineering_drawing_pdf(eval_surf, nurbs, surf, meta, sts_dyn, pdf_path)

    r_cav_d = eval_surf.r_cav if mold_negative else eval_surf.r_out
    flat_x = math.sqrt(max(r_cav_d**2 - eval_surf.flat_y**2, 1e-9))
    dir_dev = mfg.get("tool_max_deviation_um", 0.0)
    mold_dev = mfg.get("mold_tool_max_deviation_um", 0.0)

    if mold_negative:
        readme_text = f"""NEGATIVE MASTER MOLD INSERT PACKAGE — {stem}
Generated: {datetime.date.today().isoformat()} by librocade export_mfg_pack.py --mold-negative

*** CRITICAL: THIS IS AN INVERTED NEGATIVE MASTER MOLD CAVITY (HANDEDNESS FLIPPED X -> -X) ***
When optical resin / PMMA is cast into this cavity against a flat optical glass plate resting
on the parting plane (Z = {eval_surf.z_parting:.3f} mm) and demolded, the finished lens automatically
recovers the exact upright Li brocade orientation, exact thickness, and zero valley-fillet error.

1. MOLD INSERT DIMENSIONS (ALL UNITS: MILLIMETERS)
   - Insert Outer Diameter    : {eval_surf.outer_dia_mm:.2f} ± 0.05 mm
   - Cavity Diameter (scaled) : {eval_surf.cav_dia_mm:.2f} mm (casts Ø {pos_surf.outer_dia_mm:.2f} mm lens after {eval_surf.shrink_xy_pct:.2f}% shrinkage)
   - Clear Aperture (scaled)  : {eval_surf.clear_ap_mm:.2f} mm (casts CA Ø {pos_surf.clear_ap_mm:.2f} mm)
   - Clocking D-Flat Key (+Y) : Y = +{eval_surf.flat_y:.2f} ± 0.05 mm (chord {2*flat_x:.2f} mm)
   - Shrinkage Compensation   : XY = +{eval_surf.shrink_xy_pct:.2f}% (x{eval_surf.scale_xy:.5f}) | Z = +{eval_surf.shrink_z_pct:.2f}% (x{eval_surf.scale_z:.5f})
   - Datum A (Z = 0.000)      : Flat Mold Back Face (parallel to parting plane <= 10 um)
   - Base Backing Thickness   : {eval_surf.z_min:.3f} mm (below deepest optical cavity point)
   - Cavity Rim Land Height   : {eval_surf.z_rim_land:.3f} mm (optical cavity max ridge Z = {eval_surf.z_cav_max:.3f} mm)
   - Flat Parting Plane (Z)   : {eval_surf.z_parting:.3f} ± 0.02 mm (seats flat optical glass S1 cover plate)
   - Perimeter Demold Draft   : {eval_surf.draft_deg:.1f} deg (from rim land to parting plane)

2. WHY NEGATIVE NiP MOLDING DELIVERS MAXIMUM OPTICAL PERFORMANCE
   - Direct PMMA turning (R=0.50 mm tool): concave V-valley max fillet dev = {dir_dev:.2f} um
   - Negative NiP Mold (R=0.50 mm tool)  : convex ridge max fillet dev    = {mold_dev:.2f} um
   - Result: virtually ZERO concave tool-fillet stray light + scalable low-cost UV-cast replication!

3. STS DIAMOND-TURNING KINEMATICS & CYCLE-TIME ESTIMATE (a_max={sts_dyn['max_accel_limit_g']:.0f}g, feed={sts_dyn['finish_feed_um_rev']:.0f} um/rev)
   - Safe Constant Spindle Speed : {sts_dyn['rpm_const_safe']:.1f} RPM (Finish: {sts_dyn['finish_pass_const_rpm_min']:.0f} min | Total: {sts_dyn['total_cycle_const_min']:.0f} min)
   - Adaptive Variable RPM(r)    : median {sts_dyn['rpm_median_safe']:.1f} RPM (Finish: {sts_dyn['finish_pass_var_rpm_min']:.0f} min | Total: {sts_dyn['total_cycle_var_min']:.0f} min, {sts_dyn['var_rpm_speedup']:.1f}x faster)
   - Peak Z Accel at 60 RPM      : {sts_dyn['peak_z_accel_at_60rpm_g']:.2f} g | Max Azimuthal PV Stroke: {sts_dyn['max_azimuthal_pv_mm']:.3f} mm
   - Kinematic Turning Scallop   : Ra ~ {sts_dyn['kinematic_scallop_ra_nm']:.2f} nm (zero post-polishing required!)

4. FILES INCLUDED
   - {pdf_path.name}       : 2-sheet A3 Master Mold ISO-10110 drawing + STS RPM(r) chart
   - {step_path.name}     : ISO-10303-21 AP214 CAD (mm, NURBS RMS={nurbs['fit_rms_um']:.2f} um)
   - {igs_path.name}      : IGES 5.3 Type 128 B-spline + cavity/parting curves (mm)
   - {polar_csv.name}     : Exact STS Polar (r, theta, Z) cavity table ({n_polar:,} pts)
   - {cart_csv.name}      : Exact Cartesian (X, Y, Z, Nx, Ny, Nz) cavity table ({n_cart:,} pts)
   - {pfx}_insert.stl     : Watertight Ø {eval_surf.outer_dia_mm:.0f} mm mold insert solid STL (mm)
"""
    else:
        readme_text = f"""MANUFACTURING DATA PACKAGE — {stem}
Generated: {datetime.date.today().isoformat()} by librocade export_mfg_pack.py

1. KEY DIMENSIONS (ALL UNITS: MILLIMETERS)
   - Outer Diameter (OD)      : {eval_surf.outer_dia_mm:.2f} ± 0.10 mm
   - Clear Aperture (CA)      : {eval_surf.clear_ap_mm:.2f} mm (concentric ±0.05 mm)
   - Clocking D-Flat (+Y/top) : Y = +{eval_surf.flat_y:.2f} ± 0.05 mm (cut {eval_surf.flat_margin_mm:.2f} mm, chord {2*flat_x:.2f} mm)
   - Datum A (Z = 0.000)      : S1 Flat Optical Entrance Face
   - Base Min Thickness (Z)   : {eval_surf.z_min:.3f} mm
   - Mounting Rim Height (Z)  : {eval_surf.rim_z:.3f} ± 0.05 mm
   - Overall Max Thickness    : {eval_surf.z_max:.3f} mm (Active Optical Sag = {eval_surf.sag_mm:.3f} mm)
   - Max Surface Slope        : {mfg.get('max_slope_deg', meta.get('max_slope_deg', 0.0)):.2f} deg (vs. 15 deg tool clearance)

2. MATERIAL & OPTICAL SPECIFICATIONS
   - Material                 : Optical-Grade Cast PMMA (NO extruded acrylic)
   - Refractive Index         : n = {meta['ior']:.5f} ± 0.002 at {meta.get('wavelength_nm', 532.0):.0f} nm (request lot CoA)
   - Form Tolerance (S2, CA)  : PV <= 5-10 um (RMS <= 2 um)
   - Surface Roughness (CA)   : Ra <= 10 nm (STS diamond-turned) or Ra <= 20 nm (micro-milled + light polish)
   - IMPORTANT POLISH NOTE    : Do NOT aggressively buff S2 — sharp concave caustic valleys must remain crisp!
   - S1 Entrance Flatness     : <= 10 um over CA; parallelism to rim <= 0.05 mm
   - Scratch-Dig              : 60-40 (MIL-PRF-13830B) / ISO 10110-7: 5/ 3x0.16

3. STS DIAMOND-TURNING KINEMATICS & CYCLE-TIME ESTIMATE (a_max={sts_dyn['max_accel_limit_g']:.0f}g, feed={sts_dyn['finish_feed_um_rev']:.0f} um/rev)
   - Safe Constant Spindle Speed : {sts_dyn['rpm_const_safe']:.1f} RPM (Finish: {sts_dyn['finish_pass_const_rpm_min']:.0f} min | Total: {sts_dyn['total_cycle_const_min']:.0f} min)
   - Adaptive Variable RPM(r)    : median {sts_dyn['rpm_median_safe']:.1f} RPM (Finish: {sts_dyn['finish_pass_var_rpm_min']:.0f} min | Total: {sts_dyn['total_cycle_var_min']:.0f} min, {sts_dyn['var_rpm_speedup']:.1f}x faster)
   - Peak Z Accel at 60 RPM      : {sts_dyn['peak_z_accel_at_60rpm_g']:.2f} g | Max Azimuthal PV Stroke: {sts_dyn['max_azimuthal_pv_mm']:.3f} mm
   - Tool Fillet Comparison (R=0.50 mm): Direct PMMA = {dir_dev:.2f} um vs. Negative NiP Mold = {mold_dev:.2f} um

4. FILES INCLUDED
   - {pdf_path.name}          : 2-sheet A3 dimensioned ISO-10110 drawing + STS RPM(r) chart
   - {step_path.name}        : ISO-10303-21 AP214 CAD (mm, NURBS RMS={nurbs['fit_rms_um']:.2f} um)
   - {igs_path.name}         : IGES 5.3 Type 128 B-spline + datums (mm)
   - {polar_csv.name}        : Exact STS Polar (r, theta, Z) table ({n_polar:,} pts)
   - {cart_csv.name}         : Exact Cartesian (X, Y, Z, Nx, Ny, Nz) table ({n_cart:,} pts)
   - {stem}_lens.stl         : Watertight binary STL mesh (mm)

5. SIMPLE OPTICAL BENCH ACCEPTANCE TEST
   Place a small-die / Ø 0.8 mm pinhole white LED at Z = -{meta['source_mm']:.0f} mm facing the FLAT entrance
   face (S1), with the clocking D-flat at 12 o'clock (+Y). On a matte white screen at Z = +{meta['screen_mm']:.0f} mm
   behind S2, the lens projects a crisp {meta['proj_mm']:.0f} x {meta['proj_mm']:.0f} mm Li brocade caustic matching Sheet 2.
"""
    readme_path.write_text(readme_text, encoding="utf-8")

    zip_path = manifest_path.parent / f"{pack_tag}.zip"
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for fp in sorted(pack_dir.iterdir()):
            if fp.is_file():
                zf.write(fp, arcname=f"{pack_tag}/{fp.name}")

    size_mb = zip_path.stat().st_size / (1024 * 1024)
    print(f"  Done! Supplier bundle written to: {zip_path.name} ({size_mb:.2f} MB)")
    return zip_path


def main():
    ap = argparse.ArgumentParser(
        description="Generate a supplier-ready optical CAD + ISO-10110 drawing + STS dynamics + optional NiP negative mold ZIP bundle."
    )
    ap.add_argument("manifest", help="Path to *_scene.json or *_rgb_scene.json")
    ap.add_argument("--nurbs-grid", type=int, default=161, help="NURBS control-point grid per axis (default 161)")
    ap.add_argument("--cart-step-mm", type=float, default=0.25, help="Cartesian CSV pitch in mm (default 0.25)")
    ap.add_argument("--polar-nr", type=int, default=321, help="Polar STS radial samples (default 321)")
    ap.add_argument("--polar-nth", type=int, default=720, help="Polar STS angular samples (default 720)")
    ap.add_argument("--flat-margin-mm", type=float, default=0.8, help="Clocking D-flat radial cut depth in mm (default 0.8)")
    ap.add_argument("--max-accel-g", type=float, default=3.0, help="STS Z-slide acceleration limit in g (default 3.0)")
    ap.add_argument("--finish-feed-um", type=float, default=5.0, help="STS optical finishing spiral feed in um/rev (default 5.0)")
    # Negative NiP Master Mold Insert options
    ap.add_argument("--mold-negative", action="store_true", help="Export shrinkage-compensated inverted negative NiP master mold insert")
    ap.add_argument("--shrinkage-pct", type=float, default=0.6, help="XY resin/PMMA casting shrinkage compensation in percent (default 0.6)")
    ap.add_argument("--shrinkage-z-pct", type=float, default=None, help="Optional anisotropic Z shrinkage compensation in percent (default = XY)")
    ap.add_argument("--mold-base-mm", type=float, default=12.0, help="Mold insert solid backing thickness below deepest cavity point (mm, default 12.0)")
    ap.add_argument("--mold-od-mm", type=float, default=None, help="Overall mold insert outer diameter (mm, default cavity_dia + 20 mm)")
    ap.add_argument("--mold-draft-deg", type=float, default=3.0, help="Perimeter cavity demold draft angle in degrees (default 3.0)")
    ap.add_argument(
        "--mold-material",
        default="Electroless NiP (10-12% P, 150 um) on Stavax / C360 Brass",
        help="Mold substrate & optical plating specification string",
    )
    args = ap.parse_args()

    mpath = Path(args.manifest).resolve()
    meta = json.loads(mpath.read_text(encoding="utf-8"))

    common_kw = dict(
        nurbs_grid=args.nurbs_grid,
        cart_step_mm=args.cart_step_mm,
        polar_nr=args.polar_nr,
        polar_nth=args.polar_nth,
        flat_margin_mm=args.flat_margin_mm,
        mold_negative=args.mold_negative,
        shrinkage_pct=args.shrinkage_pct,
        shrinkage_z_pct=args.shrinkage_z_pct,
        mold_base_mm=args.mold_base_mm,
        mold_od_mm=args.mold_od_mm,
        mold_draft_deg=args.mold_draft_deg,
        mold_material=args.mold_material,
        max_accel_g=args.max_accel_g,
        finish_feed_um_rev=args.finish_feed_um,
    )

    if meta.get("mode") == "rgb_lasers" and "channels" in meta:
        for _, ch_info in meta["channels"].items():
            ch_json = Path(ch_info["scene_json"])
            if not ch_json.is_file():
                ch_json = mpath.parent / ch_json.name
            export_single_mfg_pack(ch_json, **common_kw)
    else:
        export_single_mfg_pack(mpath, **common_kw)


if __name__ == "__main__":
    main()
