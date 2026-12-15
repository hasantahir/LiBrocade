#!/usr/bin/env python3
"""
export_mfg_pack.py — Supplier-Ready Optical Manufacturing Data Package Generator

Reads a solved caustic lens manifest (`*_scene.json`, `*_rgb_scene.json`, or
`*_rgb_sectors_scene.json`) + exact surface array (`*_surface.npz`) and writes a
complete, zero-dependency supplier package (`<stem>_mfg_pack.zip`) containing:

  1. <stem>_drawing.pdf          — 2-sheet A3 ISO-10110 / mechanical engineering
                                   drawing (plan view, hatched section A-A, D-flat
                                   clocking, Z-magnified detail, ISO spec table,
                                   height & slope metrology maps, and QC target).
  2. <stem>_optical_surface.step — ISO-10303-21 AP214 CAD (mm units): exact
                                   Marsden-identity bicubic NURBS optical face
                                   (B_SPLINE_SURFACE_WITH_KNOTS) + analytic outer
                                   cylinder, D-flat, clear-aperture ring, and Z=0
                                   entrance face. (Auto-upgrades to trimmed solid
                                   STEP if OpenCASCADE / cadquery is installed.)
  3. <stem>_optical_surface.igs  — IGES 5.3 (mm units): Type 128 bicubic B-spline
                                   optical surface + Type 100/110 boundary curves.
  4. <stem>_surface_polar_sts.csv — Uniform polar (r_mm, theta_deg, Z_mm) table
                                   for STS/FTS diamond turning (DiffSys/NanoCAM).
  5. <stem>_surface_cartesian.csv — Exact (X_mm, Y_mm, Z_mm, Nx, Ny, Nz) point
                                   cloud across the lens + D-flat (0.25 mm pitch).
  6. <stem>_lens.stl             — Watertight binary STL (mm) for rapid visualization.
  7. <stem>_SUPPLIER_README.txt  — Human-readable cover sheet & inspection checklist.

Usage:
    python3 export_mfg_pack.py build/hainan_deer_caustic_scene.json
    python3 export_mfg_pack.py build/hainan_deer_caustic_scene.json --nurbs-grid 181
"""

from __future__ import annotations

import argparse
import datetime
import json
import math
import shutil
import zipfile
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Arc, Circle, FancyArrowPatch, Polygon, Rectangle
from matplotlib.backends.backend_pdf import PdfPages
import numpy as np
from scipy.interpolate import RectBivariateSpline
from scipy.ndimage import map_coordinates


# ---------------------------------------------------------------------------
# 1. Exact Exit-Surface Evaluator (Sub-Nanometer Inversion of (xe, ye))
# ---------------------------------------------------------------------------

class ExactExitSurface:
    """
    Evaluates the physical exit surface Z(X, Y) and outward unit normal (Nx, Ny, Nz)
    at arbitrary physical exit coordinates (X, Y) in mm, using fixed-point inversion
    of the solved non-paraxial exit map (xe(x0, y0), ye(x0, y0)) plus smooth raised-cosine
    blending onto the constant-height mounting rim out to outer_dia_mm.
    """

    def __init__(self, surf: dict, meta: dict, flat_margin_mm: float = 0.8):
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

        # Precompute displacement fields dx_map = xe - x0, dy_map = ye - y0
        self._dx_map = self.xe - self.x0
        self._dy_map = self.ye - self.y0

        # Active optical height stats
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
        # Clamp query radially to active optical exit radius for smooth rim extrusion
        r_sample = min(self.r_opt_exit, float(np.max(np.hypot(self.xe[self.in_ap], self.ye[self.in_ap]))) - 0.15)
        scale = np.where(r > r_sample, r_sample / np.maximum(r, 1e-12), 1.0)
        xq = xf * scale
        yq = yf * scale

        # Fixed-point inversion: find (xg, yg) such that (xe(xg, yg), ye(xg, yg)) = (xq, yq)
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

        # Smooth raised-cosine blend from r_sample to r_out -> exact constant rim_z
        r_blend_end = self.r_out - 0.35
        t = np.clip((r - r_sample) / max(r_blend_end - r_sample, 1e-6), 0.0, 1.0)
        blend = 0.5 * (1.0 - np.cos(np.pi * t))
        Z = (1.0 - blend) * z_act + blend * self.rim_z

        if not with_normals:
            return Z.reshape(orig_shape)

        nx_v = map_coordinates(self.nx, coords, order=1, mode="nearest")
        ny_v = map_coordinates(self.ny, coords, order=1, mode="nearest")
        nz_v = map_coordinates(self.nz, coords, order=1, mode="nearest")
        # Blend normals toward +Z on the flat rim
        nx_b = (1.0 - blend) * nx_v
        ny_b = (1.0 - blend) * ny_v
        nz_b = (1.0 - blend) * nz_v + blend * 1.0
        n_len = np.sqrt(nx_b**2 + ny_b**2 + nz_b**2)
        n_len = np.maximum(n_len, 1e-12)
        return (
            Z.reshape(orig_shape),
            (nx_b / n_len).reshape(orig_shape),
            (ny_b / n_len).reshape(orig_shape),
            (nz_b / n_len).reshape(orig_shape),
        )


# ---------------------------------------------------------------------------
# 2. Bicubic B-Spline Fit (Marsden Identity => Exact X=u, Y=v, Z=spline(u,v))
# ---------------------------------------------------------------------------

def fit_nurbs_surface(eval_surf: ExactExitSurface, n_ctrl: int = 161) -> dict:
    """
    Fit an exact clamped bicubic B-spline surface Z(x, y) over [-r_out, +r_out]^2.
    Using Greville abscissae for (X, Y) control points satisfies the Marsden identity:
    X(u, v) == u and Y(u, v) == v identically to machine precision.
    """
    r_out = eval_surf.r_out
    xs = np.linspace(-r_out, r_out, n_ctrl)
    ys = np.linspace(-r_out, r_out, n_ctrl)
    XX, YY = np.meshgrid(xs, ys, indexing="ij")
    ZZ = eval_surf.evaluate(XX, YY, with_normals=False)
    # Enforce exact flat rim_z on the outer boundary border so STEP/IGES edge loops are exact
    rim_mask = np.hypot(XX, YY) >= (r_out - 0.30)
    ZZ = np.where(rim_mask, eval_surf.rim_z, ZZ)

    spline = RectBivariateSpline(xs, ys, ZZ, kx=3, ky=3, s=0.0)
    tx, ty = spline.get_knots()
    nu = len(tx) - 4
    nv = len(ty) - 4
    cz = spline.get_coeffs().reshape(nu, nv)

    # Greville abscissae for degree 3: average of 3 consecutive interior knots
    gx = (tx[1 : nu + 1] + tx[2 : nu + 2] + tx[3 : nu + 3]) / 3.0
    gy = (ty[1 : nv + 1] + ty[2 : nv + 2] + ty[3 : nv + 3]) / 3.0

    # Measure fit accuracy inside the Clear Aperture against high-res exact evaluator
    chk_axis = np.linspace(-eval_surf.r_ap, eval_surf.r_ap, 257)
    Xc, Yc = np.meshgrid(chk_axis, chk_axis, indexing="ij")
    in_ca = np.hypot(Xc, Yc) <= eval_surf.r_ap
    Z_true = eval_surf.evaluate(Xc, Yc, with_normals=False)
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
        "r_out": r_out,
        "rim_z": eval_surf.rim_z,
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


def export_step_ap214(nurbs: dict, eval_surf: ExactExitSurface, meta: dict, out_path: Path) -> None:
    """
    Write a valid ISO-10303-21 AP214 STEP CAD file (explicit MILLIMETRE units)
    containing:
      - Exact bicubic B_SPLINE_SURFACE_WITH_KNOTS (S2 freeform optical surface,
        bounded by exact coplanar rim edges at Z = rim_z),
      - Analytic Z = 0 flat entrance plane disc (S1, clipped by the D-flat),
      - Analytic Ø outer_dia_mm cylindrical barrel wall + clocking D-flat plane,
      - Reference Clear Aperture circle (CA Ø clear_ap_mm at Z = rim_z).
    """
    now_iso = datetime.datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
    stem = meta["stem"]
    r_out = eval_surf.r_out
    r_ap = eval_surf.r_ap
    rim_z = eval_surf.rim_z
    flat_y = eval_surf.flat_y
    flat_x = math.sqrt(max(r_out * r_out - flat_y * flat_y, 1e-9))

    lines: list[str] = []
    eid = 0

    def add(body: str) -> int:
        nonlocal eid
        eid += 1
        lines.append(f"#{eid}={body};")
        return eid

    # --- Product / Units Boilerplate (AP214, exact mm) ---
    app_ctx = add("APPLICATION_CONTEXT('automotive design')")
    add(f"APPLICATION_PROTOCOL_DEFINITION('international standard','automotive_design',2000,#{app_ctx})")
    prod_ctx = add(f"PRODUCT_CONTEXT('',#{app_ctx},'mechanical')")
    prod = add(f"PRODUCT('{stem}','{stem} PMMA Caustic Lens (D{eval_surf.outer_dia_mm:.1f}mm CA{eval_surf.clear_ap_mm:.1f}mm)','',(#{prod_ctx}))")
    pdf = add(f"PRODUCT_DEFINITION_FORMATION('1','Optical cast PMMA lens',#{prod})")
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
    nz_dir = add("DIRECTION('-Z',(0.,0.,-1.))")
    nx_dir = add("DIRECTION('-X',(-1.,0.,0.))")
    axis_world = add(f"AXIS2_PLACEMENT_3D('World',#{origin},#{z_dir},#{x_dir})")

    # --- 1. Freeform Optical Exit Surface (S2) as B_SPLINE_SURFACE_WITH_KNOTS ---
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

    cp_matrix_str = "(" + ",".join(cp_rows) + ")"
    um_str = "(" + ",".join(str(m) for m in u_mults) + ")"
    vm_str = "(" + ",".join(str(m) for m in v_mults) + ")"
    uk_str = "(" + ",".join(f"{k:.6f}" for k in u_knots) + ")"
    vk_str = "(" + ",".join(f"{k:.6f}" for k in v_knots) + ")"

    bspline_surf = add(
        f"B_SPLINE_SURFACE_WITH_KNOTS('S2_Freeform_Optical_Exit',3,3,{cp_matrix_str},"
        f".UNSPECIFIED.,.F.,.F.,.F.,{um_str},{vm_str},{uk_str},{vk_str},.UNSPECIFIED.)"
    )

    # Exact coplanar rectangular outer boundary on Z = rim_z
    c00 = add(f"CARTESIAN_POINT('',({-r_out:.6f},{-r_out:.6f},{rim_z:.6f}))")
    c10 = add(f"CARTESIAN_POINT('',({r_out:.6f},{-r_out:.6f},{rim_z:.6f}))")
    c11 = add(f"CARTESIAN_POINT('',({r_out:.6f},{r_out:.6f},{rim_z:.6f}))")
    c01 = add(f"CARTESIAN_POINT('',({-r_out:.6f},{r_out:.6f},{rim_z:.6f}))")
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
    face_s2 = add(f"ADVANCED_FACE('S2_Freeform_Exit',(#{fb_top}),#{bspline_surf},.T.)")

    # --- 2. Analytic Reference Lens Blank: S1 Entrance (Z=0), Cylinder Barrel, Clocking D-Flat ---
    p_bot_l = add(f"CARTESIAN_POINT('',({-flat_x:.6f},{flat_y:.6f},0.))")
    p_bot_r = add(f"CARTESIAN_POINT('',({flat_x:.6f},{flat_y:.6f},0.))")
    p_top_l = add(f"CARTESIAN_POINT('',({-flat_x:.6f},{flat_y:.6f},{rim_z:.6f}))")
    p_top_r = add(f"CARTESIAN_POINT('',({flat_x:.6f},{flat_y:.6f},{rim_z:.6f}))")
    vb_l, vb_r, vt_l, vt_r = (add(f"VERTEX_POINT('',#{p})") for p in (p_bot_l, p_bot_r, p_top_l, p_top_r))

    p_rim_ctr = add(f"CARTESIAN_POINT('RimCenter',(0.,0.,{rim_z:.6f}))")
    ax_bot = add(f"AXIS2_PLACEMENT_3D('S1_Entrance',#{origin},#{z_dir},#{x_dir})")
    ax_top = add(f"AXIS2_PLACEMENT_3D('RimTop',#{p_rim_ctr},#{z_dir},#{x_dir})")

    # Bottom circle arc (from vb_l CCW around bottom to vb_r) + D-flat chord (vb_r -> vb_l)
    circ_bot = add(f"CIRCLE('OuterDia_Bot',#{ax_bot},{r_out:.6f})")
    circ_top = add(f"CIRCLE('OuterDia_Top',#{ax_top},{r_out:.6f})")
    ec_arc_bot = add(f"EDGE_CURVE('',#{vb_l},#{vb_r},#{circ_bot},.T.)")
    ec_arc_top = add(f"EDGE_CURVE('',#{vt_l},#{vt_r},#{circ_top},.T.)")

    vec_nx = add(f"VECTOR('',#{nx_dir},1.)")
    vec_z = add(f"VECTOR('',#{z_dir},1.)")
    ln_flat_bot = add(f"LINE('',#{p_bot_r},#{vec_nx})")
    ln_flat_top = add(f"LINE('',#{p_top_r},#{vec_nx})")
    ln_vert_l = add(f"LINE('',#{p_bot_l},#{vec_z})")
    ln_vert_r = add(f"LINE('',#{p_bot_r},#{vec_z})")

    ec_flat_bot = add(f"EDGE_CURVE('',#{vb_r},#{vb_l},#{ln_flat_bot},.T.)")
    ec_flat_top = add(f"EDGE_CURVE('',#{vt_r},#{vt_l},#{ln_flat_top},.T.)")
    ec_vert_l = add(f"EDGE_CURVE('',#{vb_l},#{vt_l},#{ln_vert_l},.T.)")
    ec_vert_r = add(f"EDGE_CURVE('',#{vb_r},#{vt_r},#{ln_vert_r},.T.)")

    # S1 Flat Entrance Face (normal -Z)
    plane_s1 = add(f"PLANE('S1_Flat_Entrance',#{ax_bot})")
    el_s1 = add(
        f"EDGE_LOOP('',(#{add(f'ORIENTED_EDGE(\'\',*,*,#{ec_arc_bot},.F.)')},"
        f"#{add(f'ORIENTED_EDGE(\'\',*,*,#{ec_flat_bot},.F.)')}))"
    )
    face_s1 = add(f"ADVANCED_FACE('S1_Flat_Entrance',(#{add(f'FACE_OUTER_BOUND(\'\',#{el_s1},.T.)')}),#{plane_s1},.F.)")

    # Cylindrical Outer Barrel Wall (Ø outer_dia_mm)
    cyl_surf = add(f"CYLINDRICAL_SURFACE('Outer_Barrel',#{ax_bot},{r_out:.6f})")
    el_cyl = add(
        f"EDGE_LOOP('',("
        f"#{add(f'ORIENTED_EDGE(\'\',*,*,#{ec_arc_bot},.T.)')},"
        f"#{add(f'ORIENTED_EDGE(\'\',*,*,#{ec_vert_r},.T.)')},"
        f"#{add(f'ORIENTED_EDGE(\'\',*,*,#{ec_arc_top},.F.)')},"
        f"#{add(f'ORIENTED_EDGE(\'\',*,*,#{ec_vert_l},.F.)')}))"
    )
    face_cyl = add(f"ADVANCED_FACE('Outer_Barrel_D{eval_surf.outer_dia_mm:.0f}',(#{add(f'FACE_OUTER_BOUND(\'\',#{el_cyl},.T.)')}),#{cyl_surf},.T.)")

    # Clocking D-Flat Plane (Y = +flat_y, normal +Y)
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

    # Reference Clear Aperture Circle (CA Ø clear_ap_mm)
    circ_ca = add(f"CIRCLE('Clear_Aperture_CA{eval_surf.clear_ap_mm:.0f}',#{ax_top},{r_ap:.6f})")

    shell_s2 = add(f"OPEN_SHELL('Optical_Freeform_S2',(#{face_s2}))")
    shell_blank = add(f"OPEN_SHELL('Lens_Blank_Datums',(#{face_s1},#{face_cyl},#{face_flat}))")
    sbsm = add(f"SHELL_BASED_SURFACE_MODEL('{stem}_Surfaces',(#{shell_s2},#{shell_blank}))")
    geom_set = add(f"GEOMETRIC_SET('Reference_Datums',(#{circ_ca}))")
    shape_rep = add(f"SHAPE_REPRESENTATION('{stem}',(#{axis_world},#{sbsm},#{geom_set}),#{geom_ctx})")
    add(f"SHAPE_DEFINITION_REPRESENTATION(#{pds},#{shape_rep})")

    header = "\n".join([
        "ISO-10303-21;",
        "HEADER;",
        f"FILE_DESCRIPTION(('librocade Freeform PMMA Caustic Lens (mm) - NURBS S2 + Analytic Datums'),'2;1');",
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


def export_iges_53(nurbs: dict, eval_surf: ExactExitSurface, meta: dict, out_path: Path) -> None:
    """
    Write an IGES 5.3 file (explicit MM units) with:
      - Entity 128: Bicubic Rational/Polynomial B-Spline Optical Surface (S2)
      - Entity 100: Outer Diameter circle (Z=0 & Z=rim_z) and Clear Aperture ring
      - Entity 110: Clocking D-flat chord lines (Z=0 & Z=rim_z)
    Universally readable by SolidWorks, Mastercam, Fusion 360, NX, Creo, Rhino, DiffSys.
    """
    r_out = eval_surf.r_out
    r_ap = eval_surf.r_ap
    rim_z = eval_surf.rim_z
    flat_y = eval_surf.flat_y
    flat_x = math.sqrt(max(r_out * r_out - flat_y * flat_y, 1e-9))
    now_str = datetime.datetime.now().strftime("%Y%m%d.%H%M%S")

    def pad80(text: str, sec: str, seq: int) -> str:
        return f"{text:<72.72s}{sec}{seq:7d}"

    # Start section
    s_lines = [
        pad80(f"librocade Optical Caustic Lens: {meta['stem']} (Units: MM)", "S", 1),
        pad80(f"D={eval_surf.outer_dia_mm:.2f}mm CA={eval_surf.clear_ap_mm:.2f}mm Z_rim={rim_z:.4f}mm IOR={meta['ior']:.5f}", "S", 2),
    ]

    # Global section (Units flag 2 = MM!)
    g_fields = [
        _iges_hollerith(","),
        _iges_hollerith(";"),
        _iges_hollerith(meta["stem"]),
        _iges_hollerith(out_path.name),
        _iges_hollerith("librocade export_mfg_pack.py"),
        _iges_hollerith("IGES 5.3"),
        "32", "38", "6", "308", "15",
        _iges_hollerith(meta["stem"]),
        "1.0",
        "2",                    # Units flag 2 = Millimeters
        _iges_hollerith("MM"),
        "1", "0.1",
        _iges_hollerith(now_str),
        "1.0E-5",
        f"{r_out * 2.0:.4f}",
        _iges_hollerith("librocade"),
        _iges_hollerith("LiBrocade"),
        "11",                   # IGES 5.3
        "0",
        _iges_hollerith(now_str),
    ]
    g_blob = ",".join(g_fields) + ";"
    g_lines = []
    idx = 0
    g_seq = 1
    while idx < len(g_blob):
        chunk = g_blob[idx : idx + 72]
        g_lines.append(pad80(chunk, "G", g_seq))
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

        # Pack parameter records (max 64 chars per line, col 66-72 = DE pointer)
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

        # Directory Entry (2 lines x 80 chars)
        de1 = f"{etype:8d}{p_start:8d}{0:8d}{1:8d}{0:8d}{0:8d}{0:8d}{0:8d}00000000D{d_seq:7d}"
        d_seq += 1
        de2 = f"{etype:8d}{0:8d}{0:8d}{p_count:8d}{form:8d}{'':16s}{label:<8.8s}{0:8d}D{d_seq:7d}"
        d_seq += 1
        d_lines.extend([de1, de2])

    # Entity 128: Bicubic B-Spline Surface (S2 Freeform Exit)
    tx, ty = nurbs["tx"], nurbs["ty"]
    gx, gy, cz = nurbs["gx"], nurbs["gy"], nurbs["cz"]
    nu, nv = nurbs["nu"], nurbs["nv"]
    k1, k2 = nu - 1, nv - 1
    m1, m2 = 3, 3

    p128 = [
        str(k1), str(k2), str(m1), str(m2),
        "0", "0", "1", "0", "0",  # non-closed, polynomial (prop3=1), non-periodic
    ]
    p128.extend(f"{float(v):.6f}" for v in tx)
    p128.extend(f"{float(v):.6f}" for v in ty)
    p128.extend(["1.0"] * (nu * nv))
    # IGES 128 control point ordering: i varies fastest (0..K1) for each j (0..K2)
    for j in range(nv):
        yj = float(gy[j])
        for i in range(nu):
            p128.append(f"{float(gx[i]):.6f}")
            p128.append(f"{yj:.6f}")
            p128.append(f"{float(cz[i, j]):.6f}")
    p128.extend([
        f"{float(tx[0]):.6f}", f"{float(tx[-1]):.6f}",
        f"{float(ty[0]):.6f}", f"{float(ty[-1]):.6f}",
    ])
    add_entity(128, 0, "S2_OPTIC", p128)

    # Entity 100: Circular arcs for Outer Dia (clipped by D-flat) and full CA ring
    # Arc from (-flat_x, flat_y) CCW around bottom to (+flat_x, flat_y)
    add_entity(100, 0, "OD_BOT", [
        "0.0", "0.0", "0.0",
        f"{-flat_x:.6f}", f"{flat_y:.6f}",
        f"{flat_x:.6f}", f"{flat_y:.6f}",
    ])
    add_entity(100, 0, "OD_TOP", [
        f"{rim_z:.6f}", "0.0", "0.0",
        f"{-flat_x:.6f}", f"{flat_y:.6f}",
        f"{flat_x:.6f}", f"{flat_y:.6f}",
    ])
    add_entity(100, 0, "CA_RING", [
        f"{rim_z:.6f}", "0.0", "0.0",
        f"{r_ap:.6f}", "0.0",
        f"{r_ap:.6f}", "0.0",
    ])
    # Entity 110: D-flat chord lines at Z=0 and Z=rim_z
    add_entity(110, 0, "DFLAT_B", [
        f"{flat_x:.6f}", f"{flat_y:.6f}", "0.0",
        f"{-flat_x:.6f}", f"{flat_y:.6f}", "0.0",
    ])
    add_entity(110, 0, "DFLAT_T", [
        f"{flat_x:.6f}", f"{flat_y:.6f}", f"{rim_z:.6f}",
        f"{-flat_x:.6f}", f"{flat_y:.6f}", f"{rim_z:.6f}",
    ])

    t_line = f"S{len(s_lines):7d}G{len(g_lines):7d}D{len(d_lines):7d}P{len(p_lines):7d}{'':40s}T{1:7d}"
    all_lines = s_lines + g_lines + d_lines + p_lines + [t_line]
    out_path.write_text("\n".join(all_lines) + "\n", encoding="ascii")


# ---------------------------------------------------------------------------
# 5. Exact Cartesian & Polar STS Heightfield CSV Tables (Zero Tessellation Error)
# ---------------------------------------------------------------------------

def export_heightfield_tables(
    eval_surf: ExactExitSurface,
    meta: dict,
    cart_csv: Path,
    polar_csv: Path,
    cart_step_mm: float = 0.25,
    polar_nr: int = 321,
    polar_nth: int = 720,
) -> tuple[int, int]:
    """Export exact (X, Y, Z, Nx, Ny, Nz) Cartesian and (r, theta, Z) STS polar tables."""
    r_out = eval_surf.r_out
    flat_y = eval_surf.flat_y

    # 1. Cartesian point cloud clipped to physical disk + clocking D-flat
    n_c = int(round(2.0 * r_out / cart_step_mm)) + 1
    ax = np.linspace(-r_out, r_out, n_c)
    Xc, Yc = np.meshgrid(ax, ax, indexing="ij")
    mask = (np.hypot(Xc, Yc) <= r_out + 1e-9) & (Yc <= flat_y + 1e-9)
    xm, ym = Xc[mask], Yc[mask]
    zm, nxm, nym, nzm = eval_surf.evaluate(xm, ym, with_normals=True)

    header_c = "\n".join([
        f"# librocade Exact Freeform Optical Surface (Cartesian, Units: mm)",
        f"# Part: {meta['stem']} | Outer Dia: {eval_surf.outer_dia_mm:.3f} mm | Clear Aperture: {eval_surf.clear_ap_mm:.3f} mm",
        f"# Datum Z=0: Flat Optical Entrance Face (S1) | S2 Exit Surface: Z(X,Y)",
        f"# Clocking D-Flat: Y <= +{flat_y:.3f} mm (12 o'clock / +Y = top of projected motif)",
        f"# Material: Optical Cast PMMA (n={meta['ior']:.5f} at {meta.get('wavelength_nm', 532.0):.0f} nm)",
        f"# Pitch: {cart_step_mm:.3f} mm | Points: {len(xm)} | Z_min={eval_surf.z_min:.4f} mm | Z_rim={eval_surf.rim_z:.4f} mm | Z_max={eval_surf.z_max:.4f} mm",
        "X_mm,Y_mm,Z_mm,Nx,Ny,Nz",
    ])
    arr_c = np.column_stack([xm, ym, zm, nxm, nym, nzm])
    with cart_csv.open("w", encoding="ascii") as f:
        f.write(header_c + "\n")
        np.savetxt(f, arr_c, fmt="%.5f,%.5f,%.6f,%.6f,%.6f,%.6f")

    # 2. Polar STS/FTS diamond-turning table (r_mm, theta_deg, Z_mm)
    rs = np.linspace(0.0, r_out, polar_nr)
    thetas_deg = np.linspace(0.0, 360.0, polar_nth, endpoint=False)
    RR, TT = np.meshgrid(rs, np.radians(thetas_deg), indexing="ij")
    Xp = RR * np.cos(TT)
    Yp = RR * np.sin(TT)
    Zp = eval_surf.evaluate(Xp, Yp, with_normals=False)
    TT_deg = np.broadcast_to(thetas_deg[None, :], RR.shape)

    header_p = "\n".join([
        f"# librocade Exact Freeform Optical Surface (Polar STS/FTS Diamond Turning, Units: mm & deg)",
        f"# Part: {meta['stem']} | Outer Dia: {eval_surf.outer_dia_mm:.3f} mm | Clear Aperture: {eval_surf.clear_ap_mm:.3f} mm",
        f"# Datum Z=0: Flat Entrance Face (S1) | theta=90 deg (+Y) = Clocking D-Flat (Y <= +{flat_y:.3f} mm)",
        f"# Material: Optical Cast PMMA (n={meta['ior']:.5f} at {meta.get('wavelength_nm', 532.0):.0f} nm)",
        f"# Grid: nr={polar_nr} (dr={r_out/(polar_nr-1):.4f} mm) x nth={polar_nth} (dtheta={360.0/polar_nth:.2f} deg)",
        "r_mm,theta_deg,Z_mm",
    ])
    arr_p = np.column_stack([RR.ravel(), TT_deg.ravel(), Zp.ravel()])
    with polar_csv.open("w", encoding="ascii") as f:
        f.write(header_p + "\n")
        np.savetxt(f, arr_p, fmt="%.5f,%.3f,%.6f")

    return len(xm), arr_p.shape[0]


# ---------------------------------------------------------------------------
# 6. 2-Sheet A3 ISO-10110 / Mechanical Engineering Drawing PDF
# ---------------------------------------------------------------------------

def _draw_dim_line(ax, p1, p2, label, text_offset=(0, 0), fontsize=7.5, color="#111111"):
    """Draw a clean mechanical dimension line with arrowheads and centered text."""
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


def _draw_sheet_frame(fig, sheet_num: int, total_sheets: int, meta: dict, eval_surf: ExactExitSurface, rev: str = "A"):
    """Draw ISO A3 border, zone indices, and formal engineering title block."""
    ax_bg = fig.add_axes([0.0, 0.0, 1.0, 1.0])
    ax_bg.set_xlim(0, 420)
    ax_bg.set_ylim(0, 297)
    ax_bg.axis("off")

    # Outer & inner drawing borders (A3: 420 x 297 mm)
    ax_bg.add_patch(Rectangle((8, 8), 404, 281, fill=False, ec="#111111", lw=1.2))
    ax_bg.add_patch(Rectangle((12, 12), 396, 273, fill=False, ec="#111111", lw=0.6))

    # Zone ticks: 1..6 horizontal, A..D vertical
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

    # Title Block (bottom-right: X=248..408, Y=12..54)
    tx0, ty0, tw, th = 248, 12, 160, 42
    ax_bg.add_patch(Rectangle((tx0, ty0), tw, th, fill=True, fc="#FAFAFC", ec="#111111", lw=1.0))
    # Horizontal dividers
    for yy in [ty0 + 14, ty0 + 28]:
        ax_bg.plot([tx0, tx0 + tw], [yy, yy], color="#111111", lw=0.6)
    # Vertical dividers
    ax_bg.plot([tx0 + 86, tx0 + 86], [ty0, ty0 + 28], color="#111111", lw=0.6)
    ax_bg.plot([tx0 + 126, tx0 + 126], [ty0, ty0 + 28], color="#111111", lw=0.6)

    title_str = meta.get("librocade_title") or meta["stem"]
    today_str = datetime.date.today().isoformat()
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
        "Linear: ±0.10 mm | Ang: ±0.5° | Break outer edges 0.3×45° (outside CA)",
        fontsize=6.2, va="center",
    )
    ax_bg.text(tx0 + 89, ty0 + 11.5, "PROJECTION", fontsize=5.5, color="#555555", va="top")
    ax_bg.text(tx0 + 89, ty0 + 4.8, "3rd Angle (ISO)", fontsize=6.8, va="center")
    ax_bg.text(tx0 + 129, ty0 + 11.5, "SHEET", fontsize=5.5, color="#555555", va="top")
    ax_bg.text(tx0 + 129, ty0 + 4.8, f"{sheet_num} of {total_sheets}  (A3)", fontsize=7.2, fontweight="bold", va="center")

    return ax_bg


def export_engineering_drawing_pdf(
    eval_surf: ExactExitSurface,
    nurbs: dict,
    surf: dict,
    meta: dict,
    out_pdf: Path,
) -> None:
    """Generate a crisp 2-sheet A3 Landscape optical & mechanical engineering drawing PDF."""
    r_out = eval_surf.r_out
    r_ap = eval_surf.r_ap
    flat_y = eval_surf.flat_y
    flat_x = math.sqrt(max(r_out * r_out - flat_y * flat_y, 1e-9))
    chord_len = 2.0 * flat_x
    rim_z = eval_surf.rim_z
    z_min = eval_surf.z_min
    z_max = eval_surf.z_max
    sag = eval_surf.sag_mm
    mfg = meta.get("manufacturability", {})
    ver = meta.get("verification", {})

    # High-res evaluation grid for contours, sections, and metrology plots
    n_plot = 281
    ax_mm = np.linspace(-r_out, r_out, n_plot)
    XX, YY = np.meshgrid(ax_mm, ax_mm, indexing="ij")
    ZZ = eval_surf.evaluate(XX, YY, with_normals=False)
    dmm = float(ax_mm[1] - ax_mm[0])
    dZ_dx, dZ_dy = np.gradient(ZZ, dmm, dmm)
    slope_deg = np.degrees(np.arctan(np.hypot(dZ_dx, dZ_dy)))
    in_disk = (np.hypot(XX, YY) <= r_out) & (YY <= flat_y)
    in_ca = np.hypot(XX, YY) <= r_ap

    with PdfPages(str(out_pdf)) as pdf:
        # =====================================================================
        # SHEET 1: Mechanical & Optical Manufacturing Drawing (Plan + Section + Specs)
        # =====================================================================
        fig1 = plt.figure(figsize=(420 / 25.4, 297 / 25.4), dpi=200)
        _draw_sheet_frame(fig1, 1, 2, meta, eval_surf)

        # --- View 1: Plan View (S2 Freeform Exit Face) ---
        ax_plan = fig1.add_axes([0.055, 0.36, 0.40, 0.56])
        ax_plan.set_aspect("equal")
        ax_plan.set_xlim(-r_out * 1.48, r_out * 1.48)
        ax_plan.set_ylim(-r_out * 1.38, r_out * 1.44)
        ax_plan.axis("off")
        ax_plan.set_title("FRONT / PLAN VIEW — S2 FREEFORM CAUSTIC EXIT FACE (SCALE NTS)", fontsize=8.5, fontweight="bold", pad=6)

        # Topographic relief contours inside CA (light reference lines)
        Z_masked = np.where(in_ca, ZZ, np.nan)
        levels = np.linspace(z_min, z_max, 11)
        ax_plan.contour(XX, YY, Z_masked, levels=levels, colors="#6B8EAE", linewidths=0.45, alpha=0.75)

        # Outer profile: arc + clocking D-flat at +Y
        th_r = math.degrees(math.atan2(flat_y, flat_x))
        th_l = math.degrees(math.atan2(flat_y, -flat_x))
        th_arc = np.radians(np.linspace(th_l, th_r + 360.0, 400))
        ax_plan.plot(r_out * np.cos(th_arc), r_out * np.sin(th_arc), color="#111111", lw=1.4)
        ax_plan.plot([-flat_x, flat_x], [flat_y, flat_y], color="#111111", lw=1.6)

        # Clear Aperture dashed circle
        ax_plan.add_patch(Circle((0, 0), r_ap, fill=False, ec="#0B5394", lw=1.0, ls="--"))
        # Centerlines
        ax_plan.plot([-r_out * 1.15, r_out * 1.15], [0, 0], color="#888888", lw=0.5, ls="-.")
        ax_plan.plot([0, 0], [-r_out * 1.15, r_out * 1.15], color="#888888", lw=0.5, ls="-.")

        # Section cut A-A markers
        for sx in [-r_out * 1.18, r_out * 1.18]:
            ax_plan.plot([sx, sx], [0, -7], color="#C0392B", lw=1.2)
            ax_plan.annotate("", xy=(sx, 0), xytext=(sx, -7), arrowprops=dict(arrowstyle="->", color="#C0392B", lw=1.2))
            ax_plan.text(sx, -10.5, "A", fontsize=8.5, fontweight="bold", color="#C0392B", ha="center", va="center")

        # Dimensions on Plan View
        # Outer Diameter (bottom)
        ax_plan.plot([-r_out, -r_out], [0, -r_out * 1.24], color="#444444", lw=0.45)
        ax_plan.plot([r_out, r_out], [0, -r_out * 1.24], color="#444444", lw=0.45)
        _draw_dim_line(
            ax_plan, (-r_out, -r_out * 1.20), (r_out, -r_out * 1.20),
            f"Ø {eval_surf.outer_dia_mm:.2f} ± 0.10", fontsize=7.5
        )

        # Clear Aperture callout (leader arrow)
        ang_ca = math.radians(-42)
        ax_plan.annotate(
            f"CLEAR APERTURE\nCA Ø {eval_surf.clear_ap_mm:.2f} (OPTICAL ZONE)",
            xy=(r_ap * math.cos(ang_ca), r_ap * math.sin(ang_ca)),
            xytext=(r_out * 0.92, -r_out * 0.85),
            fontsize=6.8, color="#0B5394", fontweight="bold",
            arrowprops=dict(arrowstyle="->", color="#0B5394", lw=0.8),
            ha="left", va="top",
        )

        # D-Flat clocking dimension (right side vertical from center + chord top)
        ax_plan.plot([flat_x, r_out * 1.28], [flat_y, flat_y], color="#444444", lw=0.45)
        ax_plan.plot([0, r_out * 1.28], [0, 0], color="#444444", lw=0.45)
        _draw_dim_line(
            ax_plan, (r_out * 1.23, 0), (r_out * 1.23, flat_y),
            f"{flat_y:.2f} ± 0.05", text_offset=(0, 0), fontsize=7.0
        )
        ax_plan.plot([-flat_x, -flat_x], [flat_y, r_out * 1.24], color="#444444", lw=0.45)
        ax_plan.plot([flat_x, flat_x], [flat_y, r_out * 1.24], color="#444444", lw=0.45)
        _draw_dim_line(
            ax_plan, (-flat_x, r_out * 1.19), (flat_x, r_out * 1.19),
            f"D-FLAT {chord_len:.2f} (CUT {eval_surf.flat_margin_mm:.2f})", fontsize=6.8
        )
        ax_plan.text(0, r_out * 1.33, "▲ CLOCKING FLAT (+Y = TOP OF PROJECTED BROCADE)", fontsize=6.8, fontweight="bold", ha="center", color="#111111")

        # Mounting rim note
        ax_plan.annotate(
            f"MOUNTING RIM\n({0.5*(eval_surf.outer_dia_mm - eval_surf.clear_ap_mm):.1f} mm WIDE, FLAT Z={rim_z:.2f})",
            xy=(-r_out * 0.96, r_out * 0.16),
            xytext=(-r_out * 1.44, r_out * 0.65),
            fontsize=6.5, color="#333333",
            arrowprops=dict(arrowstyle="->", color="#444444", lw=0.7),
            ha="left", va="bottom",
        )

        # --- View 2: Section A-A (X-Z Cross-Section through Y = 0) ---
        ax_sec = fig1.add_axes([0.055, 0.075, 0.48, 0.245])
        x_sec = np.linspace(-r_out, r_out, 501)
        z_sec = eval_surf.evaluate(x_sec, np.zeros_like(x_sec), with_normals=False)
        # Visual Z exaggeration (2x) clearly labeled so fine caustic relief is readable
        z_scale = 2.0
        poly_x = np.concatenate([[-r_out], x_sec, [r_out, -r_out]])
        poly_z = np.concatenate([[0.0], z_sec * z_scale, [0.0, 0.0]])
        ax_sec.add_patch(Polygon(np.column_stack([poly_x, poly_z]), closed=True, fc="#EBF2F7", ec="#111111", lw=1.2, hatch="///"))
        ax_sec.plot(x_sec, z_sec * z_scale, color="#0B5394", lw=1.5)
        ax_sec.axhline(0.0, color="#111111", lw=1.3)

        # CA vertical guides
        ax_sec.plot([-r_ap, -r_ap], [0, z_max * z_scale + 4], color="#0B5394", lw=0.7, ls="--")
        ax_sec.plot([r_ap, r_ap], [0, z_max * z_scale + 4], color="#0B5394", lw=0.7, ls="--")
        ax_sec.axvline(0.0, color="#888888", lw=0.5, ls="-.")

        # Datum A symbol on S1 Entrance Face (placed near left edge, clear of centered S1 label)
        dx_a = -r_out + 4.0
        ax_sec.add_patch(Polygon([[dx_a, 0], [dx_a + 2.0, -3.5], [dx_a - 2.0, -3.5]], closed=True, fc="#111111", ec="#111111"))
        ax_sec.plot([dx_a, dx_a], [-3.5, -7.2], color="#111111", lw=0.8)
        ax_sec.add_patch(Rectangle((dx_a - 2.5, -11.5), 5.0, 4.3, fill=True, fc="white", ec="#111111", lw=0.9))
        ax_sec.text(dx_a, -9.35, "A", fontsize=7.5, fontweight="bold", ha="center", va="center")

        # Vertical thickness dimensions
        ax_sec.plot([r_out, r_out + 10], [0, 0], color="#444444", lw=0.45)
        ax_sec.plot([r_out, r_out + 10], [rim_z * z_scale, rim_z * z_scale], color="#444444", lw=0.45)
        _draw_dim_line(
            ax_sec, (r_out + 7.5, 0), (r_out + 7.5, rim_z * z_scale),
            f"Z_rim\n{rim_z:.2f}±0.05", fontsize=6.8
        )

        # Max thickness & min thickness dimensions on left
        ax_sec.plot([-r_out - 10, -r_out], [0, 0], color="#444444", lw=0.45)
        ax_sec.plot([-r_out - 10, x_sec[int(np.argmax(z_sec))]], [z_max * z_scale, z_max * z_scale], color="#444444", lw=0.4, ls=":")
        _draw_dim_line(
            ax_sec, (-r_out - 7.5, 0), (-r_out - 7.5, z_max * z_scale),
            f"Z_max\n{z_max:.2f}", fontsize=6.8
        )

        # Min base thickness & sag callout
        idx_min = int(np.argmin(z_sec))
        ax_sec.annotate(
            f"Z_min = {z_min:.2f} mm  |  ACTIVE SAG ΔZ = {sag:.3f} mm",
            xy=(x_sec[idx_min], z_sec[idx_min] * z_scale),
            xytext=(0, z_max * z_scale + 7.0),
            fontsize=7.2, fontweight="bold", color="#0B5394", ha="center",
            arrowprops=dict(arrowstyle="->", color="#0B5394", lw=0.7),
        )
        # Clear aperture span
        _draw_dim_line(ax_sec, (-r_ap, z_max * z_scale + 2.5), (r_ap, z_max * z_scale + 2.5), f"CA Ø {eval_surf.clear_ap_mm:.2f}", fontsize=7.0, color="#0B5394")

        # S1 & S2 callouts + chamfer note
        ax_sec.text(1.5, -5.2, "S1: FLAT OPTICAL ENTRANCE FACE (DATUM A, Z = 0.000, FLATNESS ≤ 10 µm)", fontsize=6.7, fontweight="bold", ha="center")
        ax_sec.annotate(
            "0.3×45° CHAMFER\n(OUTER EDGES ONLY)",
            xy=(r_out, 0), xytext=(r_out - 3.0, -10.8),
            fontsize=6.2, arrowprops=dict(arrowstyle="->", color="#444444", lw=0.65), ha="center",
        )

        ax_sec.set_xlim(-r_out - 15, r_out + 16)
        ax_sec.set_ylim(-13.5, z_max * z_scale + 11.5)
        ax_sec.axis("off")
        ax_sec.set_title("SECTION A–A (Y = 0, VERTICAL Z SCALE 2:1 FOR CLARITY — ALL DIMENSIONS TRUE mm)", fontsize=8.0, fontweight="bold", pad=3)

        # --- Right Panel: ISO 10110 Optical & Machining Specification Block ---
        ax_spec = fig1.add_axes([0.555, 0.21, 0.41, 0.715])
        ax_spec.set_xlim(0, 100)
        ax_spec.set_ylim(0, 100)
        ax_spec.axis("off")

        ax_spec.add_patch(Rectangle((0, 0), 100, 100, fill=True, fc="#FCFDFE", ec="#111111", lw=0.9))
        ax_spec.add_patch(Rectangle((0, 93.5), 100, 6.5, fill=True, fc="#1B365D", ec="#111111", lw=0.9))
        ax_spec.text(50, 96.75, "OPTICAL & MANUFACTURING SPECIFICATIONS (ISO 10110 / CNC / STS)", fontsize=8.0, fontweight="bold", color="white", ha="center", va="center")

        spec_rows = [
            ("1. Material", f"Optical-Grade Cast PMMA (e.g., Acrylite / Altuglas / Shinkolite). NO extruded PMMA."),
            ("2. Refractive Index", f"Design n = {meta['ior']:.5f} ± 0.002 at λ = {meta.get('wavelength_nm', 532.0):.0f} nm (request lot CoA)."),
            ("3. Outer Geometry", f"Ø {eval_surf.outer_dia_mm:.2f} ± 0.10 mm; Clocking D-flat at Y = +{flat_y:.2f} ± 0.05 mm (chord {chord_len:.2f} mm)."),
            ("4. Clear Aperture", f"CA Ø {eval_surf.clear_ap_mm:.2f} mm concentric within ±0.05 mm (exit CA Ø {meta.get('exit_clear_ap_mm', eval_surf.clear_ap_mm):.2f} mm)."),
            ("5. Thickness / Sag", f"Base Z_min = {z_min:.3f} mm | Rim Z_rim = {rim_z:.3f} ± 0.05 mm | Max Z_max = {z_max:.3f} mm | Sag = {sag:.3f} mm."),
            ("6. Form Accuracy (S2)", "PV ≤ 5–10 µm (RMS ≤ 2 µm) over Clear Aperture against exact CSV/STEP surface data."),
            ("7. Roughness (S1, S2)", "Optical polish: Ra ≤ 10 nm (diamond-turned) or Ra ≤ 20 nm (micro-milled + light polish)."),
            ("8. Valley Preservation", "CRITICAL: Do NOT aggressively buff S2. Sharp concave caustic creases must be preserved."),
            ("9. S1 Flatness & Par.", "S1 (Z=0 entrance face) flatness ≤ 10 µm over CA; parallelism to rim ≤ 0.05 mm."),
            ("10. Scratch–Dig", "60-40 (MIL-PRF-13830B) / ISO 10110-7: 5/ 3×0.16 over Clear Aperture."),
            ("11. Max Surface Slope", f"{mfg.get('max_slope_deg', meta.get('max_slope_deg', 0.0)):.2f}° (clearance margin +{mfg.get('slope_margin_deg', 0.0):.1f}° vs. 15° relief budget)."),
            ("12. Fine-Relief Stroke", f"1 mm high-pass stroke: {mfg.get('fine_relief_1mm_pv_um', 0.0):.0f} µm PV (feasible for Slow Tool Servo diamond turning)."),
            ("13. Tool Nose Radius", f"Compensate R ≤ 0.50 mm (recommended R = 0.20–0.25 mm; R=0.50 max fillet dev {mfg.get('tool_max_deviation_um', 0.0):.2f} µm)."),
            ("14. CAD Data Hierarchy", f"Prefer Polar/Cartesian CSV for STS/FTS; STEP/IGES NURBS fit RMS={nurbs['fit_rms_um']:.2f} µm (p95={nurbs['fit_p95_um']:.2f} µm)."),
            ("15. Optical QC Test", f"Point/Ø0.8 mm LED at Z = -{meta['source_mm']:.0f} mm (S1 side), D-flat UP (+Y) → crisp {meta['proj_mm']:.0f}×{meta['proj_mm']:.0f} mm motif at +{meta['screen_mm']:.0f} mm."),
            ("16. Brocade Metadata", f"Grid {meta.get('librocade_grid', ['?','?'])[0]}×{meta.get('librocade_grid', ['?','?'])[1]} | lattice={meta.get('librocade_lattice','?')} | brick_aspect={meta.get('librocade_brick_aspect', 1.0):.2f} | Gate check: {'PASS' if ver.get('all_pass') else 'SEE JSON'}."),
        ]

        y_cur = 90.0
        dy_row = 5.45
        for idx_r, (k_txt, v_txt) in enumerate(spec_rows):
            if idx_r % 2 == 1:
                ax_spec.add_patch(Rectangle((0.3, y_cur - 3.6), 99.4, dy_row, fill=True, fc="#F3F6FA", ec="none"))
            ax_spec.text(2.0, y_cur - 0.8, k_txt, fontsize=6.7, fontweight="bold", color="#1B365D", va="center")
            ax_spec.text(26.5, y_cur - 0.8, v_txt, fontsize=6.4, color="#111111", va="center")
            y_cur -= dy_row

        pdf.savefig(fig1)
        plt.close(fig1)

        # =====================================================================
        # SHEET 2: Metrology Height & Slope Maps, Centerline Profiles & QC Target
        # =====================================================================
        fig2 = plt.figure(figsize=(420 / 25.4, 297 / 25.4), dpi=200)
        _draw_sheet_frame(fig2, 2, 2, meta, eval_surf)

        # Panel 2A: Height Map Z(X, Y)
        ax_h = fig2.add_axes([0.055, 0.505, 0.245, 0.405])
        Z_show = np.where(in_disk, ZZ, np.nan)
        im_h = ax_h.imshow(
            Z_show.T, origin="lower", extent=[-r_out, r_out, -r_out, r_out],
            cmap="viridis", vmin=z_min, vmax=z_max,
        )
        ax_h.add_patch(Circle((0, 0), r_ap, fill=False, ec="white", lw=1.0, ls="--"))
        ax_h.plot([-flat_x, flat_x], [flat_y, flat_y], color="white", lw=1.5)
        ax_h.set_title(f"S2 HEIGHT MAP Z(X, Y) [mm]\nPV Sag = {sag:.3f} mm  (CA dashed)", fontsize=8.0, fontweight="bold")
        ax_h.set_xlabel("X [mm]", fontsize=7)
        ax_h.set_ylabel("Y [mm]  (+Y = D-Flat)", fontsize=7)
        ax_h.tick_params(labelsize=6.5)
        cb_h = fig2.colorbar(im_h, ax=ax_h, fraction=0.046, pad=0.03)
        cb_h.ax.tick_params(labelsize=6.5)
        cb_h.set_label("Z [mm]", fontsize=6.8)

        # Panel 2B: Slope Map |∇Z| [deg]
        ax_s = fig2.add_axes([0.390, 0.505, 0.245, 0.405])
        S_show = np.where(in_ca, slope_deg, np.nan)
        s_vmax = max(float(np.nanmax(S_show)), 10.0)
        im_s = ax_s.imshow(
            S_show.T, origin="lower", extent=[-r_out, r_out, -r_out, r_out],
            cmap="inferno", vmin=0.0, vmax=s_vmax,
        )
        ax_s.add_patch(Circle((0, 0), r_ap, fill=False, ec="#00E5FF", lw=1.0, ls="--"))
        ax_s.add_patch(Circle((0, 0), r_out, fill=False, ec="#999999", lw=0.7))
        ax_s.set_title(f"S2 LOCAL SLOPE |∇Z| [deg]\nMax = {mfg.get('max_slope_deg', s_vmax):.2f}° (limit 15.0°)", fontsize=8.0, fontweight="bold")
        ax_s.set_xlabel("X [mm]", fontsize=7)
        ax_s.set_ylabel("Y [mm]", fontsize=7)
        ax_s.tick_params(labelsize=6.5)
        cb_s = fig2.colorbar(im_s, ax=ax_s, fraction=0.046, pad=0.03)
        cb_s.ax.tick_params(labelsize=6.5)
        cb_s.set_label("Slope [deg]", fontsize=6.8)

        # Panel 2C: Expected Projected Caustic QC Reference
        ax_qc = fig2.add_axes([0.720, 0.505, 0.245, 0.405])
        if "target_rgb_lin" in surf:
            rgb_t = np.asarray(surf["target_rgb_lin"], dtype=np.float64)
            # Front-view display (unmirror horizontally so it matches viewer looking at screen!)
            qc_srgb = np.power(np.clip(rgb_t[:, ::-1, :], 0.0, 1.0), 1.0 / 2.2)
            ax_qc.imshow(qc_srgb, origin="lower", extent=[-0.5 * meta["proj_mm"], 0.5 * meta["proj_mm"], -0.5 * meta["proj_mm"], 0.5 * meta["proj_mm"]])
        else:
            lum_t = np.asarray(surf["target_lum"], dtype=np.float64)
            ax_qc.imshow(lum_t[:, ::-1], origin="lower", cmap="gray", extent=[-0.5 * meta["proj_mm"], 0.5 * meta["proj_mm"], -0.5 * meta["proj_mm"], 0.5 * meta["proj_mm"]])
        ax_qc.set_title(
            f"EXPECTED BENCH QC PROJECTION\n{meta['proj_mm']:.0f}×{meta['proj_mm']:.0f} mm @ Z=+{meta['screen_mm']:.0f} mm (D-Flat UP)",
            fontsize=8.0, fontweight="bold",
        )
        ax_qc.set_xlabel("Screen X [mm]", fontsize=7)
        ax_qc.set_ylabel("Screen Y [mm]", fontsize=7)
        ax_qc.tick_params(labelsize=6.5)

        # Panel 2D: Centerline Profiles (Horizontal Y=0 & Vertical X=0)
        ax_prof = fig2.add_axes([0.06, 0.11, 0.48, 0.31])
        x_p = np.linspace(-r_out, r_out, 601)
        z_h = eval_surf.evaluate(x_p, np.zeros_like(x_p), with_normals=False)
        y_p = np.linspace(-r_out, flat_y, 601)
        z_v = eval_surf.evaluate(np.zeros_like(y_p), y_p, with_normals=False)
        ax_prof.plot(x_p, z_h, color="#0B5394", lw=1.2, label="Horizontal Centerline (Y = 0)")
        ax_prof.plot(y_p, z_v, color="#C0392B", lw=1.0, ls="--", label="Vertical Centerline (X = 0, clipped at D-Flat)")
        ax_prof.axvline(-r_ap, color="#666666", lw=0.6, ls=":")
        ax_prof.axvline(r_ap, color="#666666", lw=0.6, ls=":")
        ax_prof.axvline(flat_y, color="#C0392B", lw=0.7, ls="-.")
        ax_prof.axhline(rim_z, color="#888888", lw=0.6, ls=":")
        ax_prof.set_title("EXACT CENTERLINE HEIGHT PROFILES Z(X, 0) & Z(0, Y) — TRUE DIMENSIONS [mm]", fontsize=8.0, fontweight="bold")
        ax_prof.set_xlabel("Radial Position [mm]  (Clear Aperture = ±{:.1f} mm, D-Flat = +{:.2f} mm)".format(r_ap, flat_y), fontsize=7.2)
        ax_prof.set_ylabel("Thickness Z above S1 [mm]", fontsize=7.2)
        ax_prof.grid(True, lw=0.4, alpha=0.45)
        ax_prof.legend(fontsize=7.0, loc="lower right")
        ax_prof.tick_params(labelsize=6.8)

        # Panel 2E: Supplier File Manifest & Optical Verification Scorecard
        ax_man = fig2.add_axes([0.57, 0.22, 0.39, 0.21])
        ax_man.set_xlim(0, 100)
        ax_man.set_ylim(0, 100)
        ax_man.axis("off")
        ax_man.add_patch(Rectangle((0, 0), 100, 100, fill=True, fc="#FCFDFE", ec="#111111", lw=0.8))
        ax_man.add_patch(Rectangle((0, 82), 100, 18, fill=True, fc="#1B365D", ec="#111111", lw=0.8))
        ax_man.text(50, 91, "PACKAGE FILE MANIFEST & OPTICAL VERIFICATION", fontsize=7.5, fontweight="bold", color="white", ha="center", va="center")

        f_col = max(36, len(meta["stem"]) + 23)
        man_lines = [
            f"• {meta['stem'] + '_drawing.pdf':<{f_col}s}: 2-sheet A3 ISO-10110 drawing",
            f"• {meta['stem'] + '_optical_surface.step':<{f_col}s}: AP214 NURBS CAD (RMS {nurbs['fit_rms_um']:.2f} µm)",
            f"• {meta['stem'] + '_optical_surface.igs':<{f_col}s}: IGES 5.3 Type 128 B-spline (mm)",
            f"• {meta['stem'] + '_surface_polar_sts.csv':<{f_col}s}: Polar (r, θ, Z) for STS/FTS",
            f"• {meta['stem'] + '_surface_cartesian.csv':<{f_col}s}: Exact (X, Y, Z, Nx, Ny, Nz)",
            f"• {meta['stem'] + '_lens.stl':<{f_col}s}: Watertight binary STL (mm)",
            f"• Optical Gates: Stray={ver.get('stray_light_pct', 0.0):.2f}% | p95 err={ver.get('landing_err_p95_mm', 0.0):.3f} mm | Corr={ver.get('target_corr', 1.0):.4f}",
        ]
        yy = 72
        for ml in man_lines:
            ax_man.text(2.0, yy, ml, fontsize=5.9, family="monospace", va="center")
            yy -= 11.2

        pdf.savefig(fig2)
        plt.close(fig2)


# ---------------------------------------------------------------------------
# 7. Supplier Cover Sheet + ZIP Bundler
# ---------------------------------------------------------------------------

def export_single_mfg_pack(
    manifest_path: Path,
    nurbs_grid: int = 161,
    cart_step_mm: float = 0.25,
    polar_nr: int = 321,
    polar_nth: int = 720,
    flat_margin_mm: float = 0.8,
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
    eval_surf = ExactExitSurface(surf, meta, flat_margin_mm=flat_margin_mm)

    pack_dir = manifest_path.parent / f"{stem}_mfg_pack"
    if pack_dir.exists():
        shutil.rmtree(pack_dir)
    pack_dir.mkdir(parents=True, exist_ok=True)

    print(f"\n=== Generating Supplier Manufacturing Pack: {stem} ===")
    print(
        f"  Geometry: D={eval_surf.outer_dia_mm:.2f} mm | CA={eval_surf.clear_ap_mm:.2f} mm | "
        f"Z_min={eval_surf.z_min:.3f} mm | Z_rim={eval_surf.rim_z:.3f} mm | "
        f"Z_max={eval_surf.z_max:.3f} mm | Sag={eval_surf.sag_mm:.3f} mm"
    )

    print(f"  1) Fitting Marsden-identity bicubic NURBS surface ({nurbs_grid}x{nurbs_grid})...")
    nurbs = fit_nurbs_surface(eval_surf, n_ctrl=nurbs_grid)
    print(
        f"     CAD NURBS accuracy over CA: RMS={nurbs['fit_rms_um']:.2f} um | "
        f"p95={nurbs['fit_p95_um']:.2f} um | max={nurbs['fit_pv_um']:.2f} um"
    )

    step_path = pack_dir / f"{stem}_optical_surface.step"
    igs_path = pack_dir / f"{stem}_optical_surface.igs"
    cart_csv = pack_dir / f"{stem}_surface_cartesian.csv"
    polar_csv = pack_dir / f"{stem}_surface_polar_sts.csv"
    pdf_path = pack_dir / f"{stem}_drawing.pdf"
    readme_path = pack_dir / f"{stem}_SUPPLIER_README.txt"

    print("  2) Writing ISO-10303-21 AP214 STEP (.step) & IGES 5.3 (.igs) in mm...")
    export_step_ap214(nurbs, eval_surf, meta, step_path)
    export_iges_53(nurbs, eval_surf, meta, igs_path)

    print("  3) Writing exact Cartesian & Polar STS/FTS heightfield tables (.csv)...")
    n_cart, n_polar = export_heightfield_tables(
        eval_surf, meta, cart_csv, polar_csv,
        cart_step_mm=cart_step_mm, polar_nr=polar_nr, polar_nth=polar_nth,
    )

    print("  4) Rendering 2-sheet A3 ISO-10110 engineering drawing PDF...")
    export_engineering_drawing_pdf(eval_surf, nurbs, surf, meta, pdf_path)

    # Copy watertight STL (and OTM colormask if present) into the supplier bundle
    for key in ["stl_path", "colormask_path"]:
        src = Path(meta.get(key, "")) if meta.get(key) else None
        if src and src.is_file():
            shutil.copy2(src, pack_dir / src.name)

    mfg = meta.get("manufacturability", {})
    flat_x = math.sqrt(max(eval_surf.r_out**2 - eval_surf.flat_y**2, 1e-9))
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
   - Refractive Index         : n = {meta['ior']:.5f} ± 0.002 at {meta.get('wavelength_nm', 532.0):.0f} nm
                                (Please share sheet lot CoA if n differs by > 0.003)
   - Form Tolerance (S2, CA)  : PV ≤ 5–10 um (RMS ≤ 2 um)
   - Surface Roughness (CA)   : Ra ≤ 10 nm (STS diamond-turned) or Ra ≤ 20 nm (micro-milled + light polish)
   - IMPORTANT POLISH NOTE    : Do NOT aggressively buff S2 — sharp concave caustic valleys must remain crisp!
   - S1 Entrance Flatness     : ≤ 10 um over CA; parallelism to rim ≤ 0.05 mm
   - Scratch-Dig              : 60-40 (MIL-PRF-13830B) / ISO 10110-7: 5/ 3x0.16
   - Protective Chamfers      : 0.3 x 45 deg on outer perimeter edges only (outside Clear Aperture)

3. FILES INCLUDED IN THIS PACKAGE
   - {pdf_path.name}
       2-sheet A3 dimensioned ISO-10110 engineering drawing (plan, section A-A, height/slope maps, QC target).
   - {step_path.name}
       ISO-10303-21 AP214 CAD (mm): bicubic NURBS S2 surface (RMS fit {nurbs['fit_rms_um']:.2f} um) + analytic datums.
   - {igs_path.name}
       IGES 5.3 CAD (mm): Type 128 B-spline optical surface + Type 100/110 outer/CA/D-flat boundaries.
   - {polar_csv.name}
       Exact polar heightfield ({n_polar:,} pts: nr={polar_nr} x nth={polar_nth}) for STS/FTS diamond turning.
   - {cart_csv.name}
       Exact Cartesian point cloud + unit normals ({n_cart:,} pts at {cart_step_mm:.2f} mm pitch).
   - {stem}_lens.stl
       Watertight binary STL mesh (mm) for quick 3D preview & quoting.

4. SIMPLE OPTICAL BENCH ACCEPTANCE TEST
   Place a small-die / Ø 0.8 mm pinhole white LED at Z = -{meta['source_mm']:.0f} mm facing the FLAT entrance
   face (S1), with the clocking D-flat at 12 o'clock (+Y). On a matte white screen at Z = +{meta['screen_mm']:.0f} mm
   behind S2, the lens projects a crisp {meta['proj_mm']:.0f} x {meta['proj_mm']:.0f} mm Li brocade caustic matching Sheet 2.
"""
    readme_path.write_text(readme_text, encoding="utf-8")

    zip_path = manifest_path.parent / f"{stem}_mfg_pack.zip"
    with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for fp in sorted(pack_dir.iterdir()):
            if fp.is_file():
                zf.write(fp, arcname=f"{stem}_mfg_pack/{fp.name}")

    size_mb = zip_path.stat().st_size / (1024 * 1024)
    print(f"  Done! Supplier bundle written to: {zip_path.name} ({size_mb:.2f} MB)")
    return zip_path


def main():
    ap = argparse.ArgumentParser(
        description="Generate a supplier-ready optical CAD + 2D ISO-10110 drawing + STS heightfield ZIP bundle."
    )
    ap.add_argument("manifest", help="Path to *_scene.json or *_rgb_scene.json")
    ap.add_argument("--nurbs-grid", type=int, default=161, help="NURBS control-point grid per axis (default 161)")
    ap.add_argument("--cart-step-mm", type=float, default=0.25, help="Cartesian CSV pitch in mm (default 0.25)")
    ap.add_argument("--polar-nr", type=int, default=321, help="Polar STS radial samples (default 321)")
    ap.add_argument("--polar-nth", type=int, default=720, help="Polar STS angular samples (default 720)")
    ap.add_argument("--flat-margin-mm", type=float, default=0.8, help="Clocking D-flat radial cut depth in mm (default 0.8)")
    args = ap.parse_args()

    mpath = Path(args.manifest).resolve()
    meta = json.loads(mpath.read_text(encoding="utf-8"))

    if meta.get("mode") == "rgb_lasers" and "channels" in meta:
        for ch, ch_info in meta["channels"].items():
            ch_json = Path(ch_info["scene_json"])
            if not ch_json.is_file():
                ch_json = mpath.parent / ch_json.name
            export_single_mfg_pack(
                ch_json,
                nurbs_grid=args.nurbs_grid,
                cart_step_mm=args.cart_step_mm,
                polar_nr=args.polar_nr,
                polar_nth=args.polar_nth,
                flat_margin_mm=args.flat_margin_mm,
            )
    else:
        export_single_mfg_pack(
            mpath,
            nurbs_grid=args.nurbs_grid,
            cart_step_mm=args.cart_step_mm,
            polar_nr=args.polar_nr,
            polar_nth=args.polar_nth,
            flat_margin_mm=args.flat_margin_mm,
        )


if __name__ == "__main__":
    main()
