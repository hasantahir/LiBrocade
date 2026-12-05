#!/usr/bin/env python3
"""
render_mitsuba.py: GPU-accelerated physically based caustic renderer & animator
powered by Mitsuba 3 (Dr.Jit) for Apple Silicon (Metal GPU), NVIDIA (CUDA/OptiX GPU),
and multi-core CPU (LLVM) — replacing Blender + BlendLuxCore.

Key capabilities
----------------
- Auto-selects the fastest available GPU backend (`--backend auto|cuda|metal|llvm|scalar`):
    * NVIDIA GPUs       -> `cuda_ad_rgb` / `cuda_rgb` (CUDA + OptiX ray tracing)
    * Apple Silicon GPU -> `metal_ad_rgb` / `metal_rgb` (Apple Metal hardware ray tracing)
    * Multi-core CPU    -> `llvm_ad_rgb` / `llvm_rgb` -> `scalar_rgb`
- Imports exact-normal Wavefront OBJ (`obj_path`) directly with stored analytical
  split normals (`face_normals=False`, zero EdgeSplit heuristic; `--flat` for facets).
- Forward light tracing (`ptracer` integrator) with 100%-photon-efficient collimated
  spot emitters integrated over Vogel-spiral circular pinhole/diffuser disks
  (`0.8 mm` LED pinhole default; `0.5 mm` rotating diffuser for RGB lasers; `0` = point).
- Exact Gaussian laser beam angular irradiance textures when `beam_waist_mm > 0`.
- Honest OTM architectural colour filter (`--color`, zero-refraction `thindielectric`),
  3-lens chromatic-free RGB laser mode (`*_rgb_scene.json`), and physical PMMA
  Cauchy spectral dispersion (`--dispersion 0.0044`).
- Physically realistic neutral sRGB mode by default; separate `--artistic` mode
  (tri-LED cluster, optical HDR bloom, and AgX Medium High Contrast tone mapping).
- Fast in-place GPU turntable animations (`--kinetic` -50..0..+50 deg sweep and
  `--spin-360` 0..360 deg loop) with zero scene reloads and automatic MP4 encoding
  via system `ffmpeg` or bundled `imageio-ffmpeg`.

Examples
--------
  # Physically realistic single-LED still render on Apple Silicon Metal / NVIDIA CUDA:
  python3 render_mitsuba.py build/hainan_deer_caustic_scene.json --color --res 1024 --spp 256

  # Separate artistic mode (tri-LED + bloom + AgX look):
  python3 render_mitsuba.py build/hainan_deer_caustic_scene.json --artistic --res 1024 --spp 256

  # 3-Lens chromatic-free RGB laser render (638 / 520 / 450 nm + 0.5 mm diffuser):
  python3 render_mitsuba.py build/hainan_deer_caustic_rgb_scene.json --res 1024 --spp 256

  # GPU-accelerated 360-degree kinetic turntable animation -> MP4 video:
  python3 render_mitsuba.py build/hainan_deer_caustic_scene.json --color --spin-360 \
      --frames 120 --res 1024 --spp 128 --video build/hainan_deer_spin360.mp4
"""

from __future__ import annotations

import argparse
import json
import math
import shutil
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image

try:
    import drjit as dr
    import mitsuba as mi
except ImportError as exc:
    sys.exit(
        "ERROR: Mitsuba 3 is not installed in this Python environment.\n"
        "Install with GPU support (Apple Silicon Metal & NVIDIA CUDA):\n"
        "  python3 -m pip install --upgrade mitsuba imageio-ffmpeg\n"
        f"(Original error: {exc})"
    )

# Import exact PMMA Cauchy dispersion curve and RGB laser wavelengths from refractor_solver.py
sys.path.insert(0, str(Path(__file__).resolve().parent))
from refractor_solver import PMMA_ND, PMMA_VD, RGB_LASER_WAVELENGTHS_NM, pmma_ior

# Physical PMMA surface finish -> GGX microfacet roughness alpha
FINISH_ROUGHNESS: dict[str, float] = {
    "ideal": 0.0,
    "diamond-turned": 0.003,
    "vapor-polished": 0.010,
    "etched": 0.045,
}


# ---------------------------------------------------------------------------
# 1. GPU Backend Auto-Selection (CUDA / Apple Silicon Metal / LLVM / Scalar)
# ---------------------------------------------------------------------------
def select_mitsuba_variant(backend: str = "auto") -> tuple[str, str]:
    """
    Select and smoke-test the best Mitsuba 3 RGB variant for the requested backend.
    On `auto`, prioritizes NVIDIA CUDA -> Apple Silicon Metal -> LLVM CPU -> Scalar.
    Returns `(variant_name, human_label)`.
    """
    avail = set(mi.variants())
    candidates_by_backend = {
        "cuda": [("cuda_ad_rgb", "NVIDIA CUDA/OptiX GPU"), ("cuda_rgb", "NVIDIA CUDA/OptiX GPU")],
        "metal": [("metal_ad_rgb", "Apple Silicon Metal GPU"), ("metal_rgb", "Apple Silicon Metal GPU")],
        "llvm": [("llvm_ad_rgb", "LLVM Multi-Core CPU"), ("llvm_rgb", "LLVM Multi-Core CPU")],
        "scalar": [("scalar_rgb", "Scalar CPU")],
    }
    if backend == "auto":
        order = ["cuda", "metal", "llvm", "scalar"]
    else:
        order = [backend]

    errors = []
    for bk in order:
        for var, label in candidates_by_backend[bk]:
            if var not in avail:
                continue
            try:
                mi.set_variant(var)
                if not var.startswith("scalar_"):
                    probe = mi.Float([1.0, 2.0])
                    dr.eval(probe)
                return var, label
            except Exception as exc:
                errors.append(f"{var}: {exc}")

    detail = "\n  ".join(errors) if errors else f"available variants: {sorted(avail)}"
    raise RuntimeError(f"Could not initialize Mitsuba backend '{backend}':\n  {detail}")


# ---------------------------------------------------------------------------
# 2. Spectral Dispersion (CIE 1931 2-deg XYZ -> Linear sRGB) & Post-Processing
# ---------------------------------------------------------------------------
def _cie1931_xyz_analytic(wl_nm: np.ndarray) -> np.ndarray:
    """Wyman-Sloan-Shirley (2013) piecewise Gaussian fit to CIE 1931 2-deg CMFs."""
    w = np.asarray(wl_nm, dtype=np.float64)
    t1 = (w - 442.0) * np.where(w < 442.0, 0.0624, 0.0374)
    t2 = (w - 599.8) * np.where(w < 599.8, 0.0264, 0.0323)
    t3 = (w - 501.1) * np.where(w < 501.1, 0.0490, 0.0382)
    x = 0.362 * np.exp(-0.5 * t1 * t1) + 1.056 * np.exp(-0.5 * t2 * t2) - 0.065 * np.exp(-0.5 * t3 * t3)

    u1 = (w - 568.8) * np.where(w < 568.8, 0.0213, 0.0247)
    u2 = (w - 530.9) * np.where(w < 530.9, 0.0613, 0.0322)
    y = 0.821 * np.exp(-0.5 * u1 * u1) + 0.286 * np.exp(-0.5 * u2 * u2)

    v1 = (w - 437.0) * np.where(w < 437.0, 0.0845, 0.0278)
    v2 = (w - 459.0) * np.where(w < 459.0, 0.0385, 0.0725)
    z = 1.217 * np.exp(-0.5 * v1 * v1) + 0.681 * np.exp(-0.5 * v2 * v2)
    return np.stack([x, y, z], axis=-1)


def _emitter_spd(wl_nm: np.ndarray, spd: str = "phosphor-white") -> np.ndarray:
    """
    Relative spectral power distribution S(lambda) for White LED illumination:
      - 'phosphor-white': realistic ~5200K InGaN blue pump (~450 nm narrow peak)
        + deep cyan trough (~485 nm) + broad YAG:Ce yellow-amber phosphor (~565 nm).
      - 'd65': CIE standard daylight illuminant D65.
      - 'flat': equal-energy flat spectrum.
    """
    w = np.asarray(wl_nm, dtype=np.float64)
    if spd == "flat":
        return np.ones_like(w)
    if spd == "d65":
        d65_wl = np.array([380, 400, 420, 440, 460, 480, 500, 520, 540, 560, 580, 600, 620, 640, 660, 680, 700, 720], dtype=np.float64)
        d65_val = np.array([50.0, 82.8, 93.4, 104.9, 117.8, 115.9, 109.4, 104.8, 104.4, 100.0, 95.8, 90.0, 87.7, 83.7, 80.2, 78.3, 71.6, 61.6], dtype=np.float64)
        return np.interp(w, d65_wl, d65_val)
    # Default: realistic phosphor-converted white LED (InGaN 450 nm + YAG:Ce 565 nm)
    sig_b = np.where(w < 450.0, 9.5, 11.5)
    blue_pump = 1.00 * np.exp(-0.5 * ((w - 450.0) / sig_b) ** 2)
    sig_y = np.where(w < 562.0, 34.0, 54.0)
    yag_hump = 0.62 * np.exp(-0.5 * ((w - 562.0) / sig_y) ** 2)
    red_tail = 0.14 * np.exp(-0.5 * ((w - 618.0) / 34.0) ** 2)
    return np.maximum(blue_pump + yag_hump + red_tail, 1e-4)


def spectral_dispersion_bands(
    n_bands: int, base_ior: float, dispersion: float, spd: str = "phosphor-white"
) -> list[tuple[float, float, np.ndarray]]:
    """
    Build `n_bands` visible wavelengths (415..685 nm), their cast-PMMA Cauchy IORs
    (scaled by `dispersion / 0.0044`, where 0.0044 is physical PMMA nd=1.492659, vd=57.98),
    and UNCLIPPED linear-Rec.709 spectral weights derived from exact CIE 1931 2-deg XYZ
    weighted by the chosen emitter SPD (`phosphor-white`, `d65`, or `flat`).

    Because negative out-of-gamut matrix lobes are preserved during summation across
    wavelengths and clipped ONCE after spectral integration, this is mathematically
    identical to full linear CIE 1931 XYZ accumulation with zero per-band clipping error!
    """
    wls = np.linspace(415.0, 685.0, max(5, int(n_bands)))
    spd_w = _emitter_spd(wls, spd=spd)
    xyz = _cie1931_xyz_analytic(wls) * spd_w[:, None]
    # CIE XYZ -> linear Rec.709 / sRGB matrix (unclipped for exact linear XYZ summation!)
    M_xyz_to_srgb = np.array([
        [+3.2406, -1.5372, -0.4986],
        [-0.9689, +1.8758, +0.0415],
        [+0.0557, -0.2040, +1.0570],
    ], dtype=np.float64)
    rgb = xyz @ M_xyz_to_srgb.T
    # White-balance so non-dispersed sum integrates cleanly to neutral white (1, 1, 1)
    ch_sum = np.maximum(rgb.sum(axis=0, keepdims=True), 1e-12)
    rgb /= ch_sum

    scale = dispersion / 0.0044
    n_ref = pmma_ior(532.0, nd=PMMA_ND, vd=PMMA_VD)
    bands = []
    for wl, w_rgb in zip(wls, rgb):
        dn = (pmma_ior(float(wl), nd=PMMA_ND, vd=PMMA_VD) - n_ref) * scale
        bands.append((float(wl), float(base_ior + dn), w_rgb.astype(np.float32)))
    return bands


def vogel_disk_points(n: int, radius: float) -> list[tuple[float, float]]:
    """Deterministic low-discrepancy sunflower/Vogel spiral inside disk of given radius."""
    if n <= 1 or radius <= 1e-9:
        return [(0.0, 0.0)]
    golden_angle = math.pi * (3.0 - math.sqrt(5.0))
    pts = []
    for k in range(n):
        r = radius * math.sqrt((k + 0.5) / n)
        th = k * golden_angle
        pts.append((r * math.cos(th), r * math.sin(th)))
    return pts


def golden_r2_square_points(n: int, side: float) -> list[tuple[float, float]]:
    """Deterministic 2D golden-R2 (plastic constant) quasi-random points inside [-side/2, +side/2]^2."""
    if n <= 1 or side <= 1e-9:
        return [(0.0, 0.0)]
    g = 1.32471795724474602596
    a1, a2 = 1.0 / g, 1.0 / (g * g)
    pts = []
    for k in range(1, n + 1):
        u = ((0.5 + k * a1) % 1.0) - 0.5
        v = ((0.5 + k * a2) % 1.0) - 0.5
        pts.append((u * side, v * side))
    return pts


def emitter_die_points(n: int, size_m: float, shape: str = "disk") -> list[tuple[float, float]]:
    """Sample deterministic emitter die points for circular pinhole/diffuser or square LED die."""
    if n <= 1 or size_m <= 1e-9:
        return [(0.0, 0.0)]
    if shape == "square":
        return golden_r2_square_points(n, size_m)
    return vogel_disk_points(n, 0.5 * size_m)


def apply_optical_bloom(hdr: np.ndarray, threshold: float = 1.6, weight: float = 0.04, radius_frac: float = 0.015) -> np.ndarray:
    """Physically inspired separable Gaussian HDR bloom on caustic highlights (artistic mode)."""
    from scipy.ndimage import gaussian_filter

    sigma = max(1.0, radius_frac * min(hdr.shape[0], hdr.shape[1]))
    bright = np.maximum(hdr - threshold, 0.0)
    if float(np.max(bright)) <= 1e-6:
        return hdr
    glow = np.empty_like(hdr)
    for c in range(3):
        glow[..., c] = gaussian_filter(bright[..., c], sigma=sigma, mode="nearest")
    return hdr + weight * glow


def _agx_default_contrast_approx(x: np.ndarray) -> np.ndarray:
    """Troy Sobotka / Blender 4+ AgX 6th-order sigmoid curve approximation."""
    x2 = x * x
    x4 = x2 * x2
    return (
        +15.5 * x4 * x2
        - 40.14 * x4 * x
        + 31.96 * x4
        - 6.868 * x2 * x
        + 0.4298 * x2
        + 0.1191 * x
        - 0.00232
    )


def tonemap_image(
    hdr: np.ndarray,
    exposure_stops: float = 0.0,
    artistic: bool = False,
    bloom: bool = False,
    grayscale: bool = False,
) -> np.ndarray:
    """
    Convert linear HDR radiance buffer [H, W, 3] into display uint8 sRGB [H, W, 3].
    - Realistic mode (default): exact neutral linear -> IEC 61966-2-1 sRGB transfer.
    - Artistic mode (--artistic): HDR bloom + AgX Medium High Contrast tone mapping.
    """
    img = np.maximum(hdr.astype(np.float32), 0.0)
    if exposure_stops != 0.0:
        img = img * float(2.0 ** exposure_stops)

    if bloom:
        img = apply_optical_bloom(img)

    if artistic:
        # AgX inset matrix (linear sRGB -> AgX log working space)
        agx_mat = np.array([
            [0.842479062253094, 0.0423282422610123, 0.0423756549057051],
            [0.0784335999999992, 0.878468636469772, 0.0784336],
            [0.0792237451477643, 0.0791661274605434, 0.879142973793104],
        ], dtype=np.float32)
        agx_inv = np.array([
            [+1.19687900512017, -0.0528968517574562, -0.0529716355144438],
            [-0.0980208811401368, +1.15190312990417, -0.0980434501171241],
            [-0.0990297440797205, -0.0989611768448433, +1.15107367264116],
        ], dtype=np.float32)
        val = np.einsum("...j,ij->...i", img, agx_mat)
        val = np.maximum(val, 1e-10)
        # Log2 encoding over [-12.47393, +4.026069] stops
        min_ev, max_ev = -12.47393, 4.026069
        val = np.clip((np.log2(val) - min_ev) / (max_ev - min_ev), 0.0, 1.0)
        val = _agx_default_contrast_approx(val)
        val = np.einsum("...j,ij->...i", val, agx_inv)
        # Medium-High Contrast punch look (slight power + saturation lift)
        luma = 0.2126 * val[..., 0:1] + 0.7152 * val[..., 1:2] + 0.0722 * val[..., 2:3]
        val = luma + 1.15 * (val - luma)
        srgb = np.clip(np.power(np.clip(val, 0.0, 1.0), 1.12), 0.0, 1.0)
    else:
        # Exact neutral IEC 61966-2-1 sRGB transfer (matches Blender Standard view transform)
        lin = np.clip(img, 0.0, 1.0)
        srgb = np.where(
            lin <= 0.0031308,
            12.92 * lin,
            1.055 * np.power(np.maximum(lin, 1e-12), 1.0 / 2.4) - 0.055,
        )

    if grayscale:
        y = 0.2126 * srgb[..., 0] + 0.7152 * srgb[..., 1] + 0.0722 * srgb[..., 2]
        srgb = np.stack([y, y, y], axis=-1)

    return np.clip(np.round(srgb * 255.0), 0, 255).astype(np.uint8)


# ---------------------------------------------------------------------------
# 3. Geometry Helpers (Aperture Baffle Mesh & Gaussian Beam Texture)
# ---------------------------------------------------------------------------
def _is_scalar_variant() -> bool:
    return str(mi.variant()).startswith("scalar_")


def _to_mi_float_buf(arr: np.ndarray):
    a = np.ascontiguousarray(arr.ravel(), dtype=np.float32)
    return a if _is_scalar_variant() else mi.Float(a)


def _to_mi_uint_buf(arr: np.ndarray):
    a = np.ascontiguousarray(arr.ravel(), dtype=np.uint32)
    return a if _is_scalar_variant() else mi.UInt32(a)


def build_baffle_mesh(inner_dia_m: float, outer_dia_m: float, z_m: float = -0.001, n_seg: int = 128):
    """Build an in-memory Mitsuba Mesh for the thin matte-black optical aperture baffle ring."""
    r_in, r_out = 0.5 * inner_dia_m, 0.5 * outer_dia_m
    th = np.linspace(0.0, 2.0 * np.pi, n_seg, endpoint=False)
    ct, st = np.cos(th), np.sin(th)
    verts = np.zeros((2 * n_seg, 3), dtype=np.float32)
    verts[0::2, 0], verts[0::2, 1], verts[0::2, 2] = r_in * ct, r_in * st, z_m
    verts[1::2, 0], verts[1::2, 1], verts[1::2, 2] = r_out * ct, r_out * st, z_m
    normals = np.zeros_like(verts)
    normals[:, 2] = -1.0

    faces = np.zeros((2 * n_seg, 3), dtype=np.uint32)
    idx = np.arange(n_seg, dtype=np.uint32)
    nxt = (idx + 1) % n_seg
    i0, i1, i2, i3 = 2 * idx, 2 * idx + 1, 2 * nxt, 2 * nxt + 1
    faces[0::2] = np.stack([i0, i1, i3], axis=1)
    faces[1::2] = np.stack([i0, i3, i2], axis=1)

    props = mi.Properties()
    props["bsdf"] = mi.load_dict({"type": "diffuse", "reflectance": {"type": "rgb", "value": [0.0, 0.0, 0.0]}})
    mesh = mi.Mesh(
        "Aperture_Baffle",
        vertex_count=len(verts),
        face_count=len(faces),
        props=props,
        has_vertex_normals=True,
        has_vertex_texcoords=False,
    )
    m_params = mi.traverse(mesh)
    m_params["vertex_positions"] = _to_mi_float_buf(verts)
    m_params["vertex_normals"] = _to_mi_float_buf(normals)
    m_params["faces"] = _to_mi_uint_buf(faces)
    m_params.update()
    return mesh


def build_sector_baffle_mesh(
    inner_dia_m: float,
    outer_dia_m: float,
    spoke_margin_m: float = 0.0005,
    z_m: float = -0.0012,
    n_seg: int = 128,
):
    """
    Build an in-memory Mitsuba Mesh for the physical 3-sector RGB optical baffle:
      1. Outer circular matte-black aperture ring [r_in, r_out]
      2. Three matte-black radial divider blades at 0, 120, 240 deg of width 2 * spoke_margin_m
      3. Central hub hexagon blocking the 3-spoke junction (r <= spoke_margin_m / sin(60 deg))
    """
    r_in, r_out = 0.5 * inner_dia_m, 0.5 * outer_dia_m
    th = np.linspace(0.0, 2.0 * np.pi, n_seg, endpoint=False)
    ct, st = np.cos(th), np.sin(th)
    verts_list = []
    faces_list = []
    v_off = 0

    # 1. Outer aperture ring
    ring_v = np.zeros((2 * n_seg, 3), dtype=np.float32)
    ring_v[0::2, 0], ring_v[0::2, 1], ring_v[0::2, 2] = r_in * ct, r_in * st, z_m
    ring_v[1::2, 0], ring_v[1::2, 1], ring_v[1::2, 2] = r_out * ct, r_out * st, z_m
    ring_f = np.zeros((2 * n_seg, 3), dtype=np.uint32)
    idx = np.arange(n_seg, dtype=np.uint32)
    nxt = (idx + 1) % n_seg
    i0, i1, i2, i3 = 2 * idx, 2 * idx + 1, 2 * nxt, 2 * nxt + 1
    ring_f[0::2] = np.stack([i0, i1, i3], axis=1)
    ring_f[1::2] = np.stack([i0, i3, i2], axis=1)
    verts_list.append(ring_v)
    faces_list.append(ring_f + v_off)
    v_off += len(ring_v)

    # 2. Three radial divider blades at 0, 120, 240 deg (width = 2 * spoke_margin_m)
    d = max(0.0001, float(spoke_margin_m))
    r_blade = r_in + 0.002
    for ang_deg in (0.0, 120.0, 240.0):
        rad = math.radians(ang_deg)
        tx, ty = math.cos(rad), math.sin(rad)
        nx, ny = -ty, tx
        bv = np.array([
            [-d * nx, -d * ny, z_m],
            [r_blade * tx - d * nx, r_blade * ty - d * ny, z_m],
            [r_blade * tx + d * nx, r_blade * ty + d * ny, z_m],
            [d * nx, d * ny, z_m],
        ], dtype=np.float32)
        bf = np.array([[0, 1, 2], [0, 2, 3]], dtype=np.uint32) + v_off
        verts_list.append(bv)
        faces_list.append(bf)
        v_off += 4

    # 3. Central hub disk covering r <= spoke_margin_m / sin(60 deg) + 0.1 mm
    r_hub = d / math.sin(math.radians(60.0)) + 0.0001
    n_hub = 12
    th_h = np.linspace(0.0, 2.0 * np.pi, n_hub, endpoint=False)
    hv = np.zeros((n_hub + 1, 3), dtype=np.float32)
    hv[0] = [0.0, 0.0, z_m]
    hv[1:, 0] = r_hub * np.cos(th_h)
    hv[1:, 1] = r_hub * np.sin(th_h)
    hv[1:, 2] = z_m
    hf = np.array([[0, 1 + k, 1 + (k + 1) % n_hub] for k in range(n_hub)], dtype=np.uint32) + v_off
    verts_list.append(hv)
    faces_list.append(hf)

    verts = np.vstack(verts_list)
    faces = np.vstack(faces_list)
    normals = np.zeros_like(verts)
    normals[:, 2] = -1.0

    props = mi.Properties()
    props["bsdf"] = mi.load_dict({"type": "diffuse", "reflectance": {"type": "rgb", "value": [0.0, 0.0, 0.0]}})
    mesh = mi.Mesh(
        "Aperture_Baffle",
        vertex_count=len(verts),
        face_count=len(faces),
        props=props,
        has_vertex_normals=True,
        has_vertex_texcoords=False,
    )
    m_params = mi.traverse(mesh)
    m_params["vertex_positions"] = _to_mi_float_buf(verts)
    m_params["vertex_normals"] = _to_mi_float_buf(normals)
    m_params["faces"] = _to_mi_uint_buf(faces)
    m_params.update()
    return mesh


def build_gaussian_spot_texture(
    beam_waist_mm: float, source_mm: float, half_cone_deg: float, res: int = 256
) -> np.ndarray:
    """
    Build a 2D angular transmittance texture for Mitsuba's `spot` emitter encoding
    the exact Gaussian laser beam irradiance exp(-2 r^2 / w0^2) on the z=0 entrance face.
    In Mitsuba `spot`, UV maps (-tan(cutoff), +tan(cutoff)) linearly across [0, 1]^2.
    """
    tan_c = math.tan(math.radians(half_cone_deg))
    ax = np.linspace(-tan_c, tan_c, res, dtype=np.float64)
    ty, tx = np.meshgrid(ax, ax, indexing="ij")
    r_mm = source_mm * np.hypot(tx, ty)
    g = np.exp(-2.0 * (r_mm * r_mm) / (beam_waist_mm * beam_waist_mm))
    return np.repeat(g[..., None].astype(np.float32), 3, axis=-1)


def build_sector_spot_texture(
    a0_deg: float,
    a1_deg: float,
    spoke_margin_mm: float,
    beam_waist_mm: float,
    source_mm: float,
    half_cone_deg: float,
    misalign_dx_mm: float = 0.0,
    misalign_dy_mm: float = 0.0,
    res: int = 512,
) -> np.ndarray:
    """
    Build a 2D angular transmittance texture for a baffled 120-deg RGB sector emitter.
    Uses Mitsuba's verified world-XY `spot` mapping (col -> +X, row -> +Y) and applies
    optional lateral beam misalignment (misalign_dx_mm, misalign_dy_mm) so misaligning
    a beam or removing the physical 3-blade baffle honestly exposes inter-sector cross-talk.
    """
    tan_c = math.tan(math.radians(half_cone_deg))
    ax = np.linspace(-tan_c, tan_c, res, dtype=np.float64)
    ty, tx = np.meshgrid(ax, ax, indexing="ij")
    x_mm = source_mm * tx - float(misalign_dx_mm)
    y_mm = source_mm * ty - float(misalign_dy_mm)

    th0, th1 = math.radians(a0_deg), math.radians(a1_deg)
    n0x, n0y = -math.sin(th0), math.cos(th0)
    n1x, n1y = math.sin(th1), -math.cos(th1)
    # Beam slightly overfills the spoke baffle edge by 0.15 mm so the physical 3-blade baffle
    # cleanly defines the aperture (and removing --no-baffle or misaligning honestly leaks light!)
    d_beam = max(0.0, float(spoke_margin_mm) - 0.15)
    f0 = n0x * x_mm + n0y * y_mm - d_beam
    f1 = n1x * x_mm + n1y * y_mm - d_beam
    edge_w = 0.08
    m0 = np.clip((f0 + 0.5 * edge_w) / edge_w, 0.0, 1.0)
    m1 = np.clip((f1 + 0.5 * edge_w) / edge_w, 0.0, 1.0)
    mask = m0 * m1

    if beam_waist_mm > 0.0:
        r2 = (source_mm * tx) ** 2 + (source_mm * ty) ** 2
        mask = mask * np.exp(-2.0 * r2 / (beam_waist_mm * beam_waist_mm))
    return np.repeat(mask[..., None].astype(np.float32), 3, axis=-1)


def load_colormask_linear_bitmap(path: Path) -> np.ndarray:
    """
    Load `_colormask.png` as linear RGB float32 matching Mitsuba's rectangle UV convention.
    In `caustic_forge.py`, row 0 of `_colormask.png` corresponds to +y0 (top) and col 0 to -x0 (left).
    In Mitsuba `rectangle`, local (-1, -1) has UV=(0, 0) and (+1, +1) has UV=(1, 1), and Mitsuba
    `bitmap` maps UV v=0 to row 0 (top) of the array — so flipping vertically aligns row 0 with -y0
    so that +y0 sits at v=1 (top) and +x0 sits at u=1 (right), matching the lens mesh 1-to-1.
    """
    im = Image.open(path).convert("RGB")
    srgb = np.asarray(im, dtype=np.float32) / 255.0
    # Convert sRGB PNG back to physical linear transmittance
    lin = np.where(srgb <= 0.04045, srgb / 12.92, np.power((srgb + 0.055) / 1.055, 2.4))
    return np.ascontiguousarray(lin[::-1, :, :], dtype=np.float32)


# ---------------------------------------------------------------------------
# 4. Mitsuba 3 Scene Builder & In-Place GPU Turntable Engine
# ---------------------------------------------------------------------------
class MitsubaCausticRig:
    """
    Reusable GPU-resident Mitsuba 3 caustic scene for a single PMMA lens.
    Supports instant in-place updates of:
      - pinhole / rotating-diffuser source positions (`emitter.to_world`)
      - spectral refractive index (`lens.bsdf.eta`)
      - turntable Y-axis rotation (`lens` + `filter`/`baffle` around lens bbox center)
    with zero disk I/O or scene reloads between passes or animation frames.
    """

    def __init__(
        self,
        meta: dict,
        res_x: int,
        res_y: int,
        use_color: bool = False,
        flat: bool = False,
        emitter_rgb: tuple[float, float, float] = (1.0, 1.0, 1.0),
        gain: float = 1.2,
        power_scale: float = 1.0,
        max_depth: int = 10,
        samples_per_pass: int = 32,
        tri_led: bool = False,
        led_offset_mm: float = 1.5,
        roughness: float = 0.0,
        use_baffle: bool = True,
        ambient: float = 0.0,
        emitter_offset_mm: tuple[float, float] = (0.0, 0.0),
        emitter_tilt_deg: tuple[float, float] = (0.0, 0.0),
        sector_channels: dict | None = None,
        sector_misalign_mm: float = 0.0,
        rgb_crosstalk: bool = False,
    ):
        self.meta = meta
        self.res_x = res_x
        self.res_y = res_y
        self.use_color = bool(use_color and meta.get("colormask_path") and Path(meta["colormask_path"]).is_file())
        self.tri_led = tri_led and not rgb_crosstalk and (sector_channels is None)
        self.rgb_crosstalk = bool(rgb_crosstalk)
        self.sector_channels = sector_channels
        self.led_offset_mm = float(led_offset_mm)
        self.roughness = max(0.0, float(roughness))
        self.use_baffle = bool(use_baffle)
        self.ambient = max(0.0, float(ambient))
        self.emitter_offset_m = (float(emitter_offset_mm[0]) * 0.001, float(emitter_offset_mm[1]) * 0.001)
        self.emitter_tilt_deg = (float(emitter_tilt_deg[0]), float(emitter_tilt_deg[1]))
        self.src_z = -float(meta["source_mm"]) * 0.001
        self.scr_z = float(meta["screen_mm"]) * 0.001
        self.proj_m = float(meta["proj_mm"]) * 0.001
        self.outer_dia_m = float(meta["outer_dia_mm"]) * 0.001
        self.clear_ap_m = float(meta["clear_ap_mm"]) * 0.001
        self.base_ior = float(meta.get("ior", pmma_ior(520.0)))
        self.beam_waist_mm = float(meta.get("beam_waist_mm", 0.0))

        # Match exact LuxCore camera geometry: lens-side viewer at (0, 0, cam_z) looking at +Z screen
        baffle_r = 0.5 * (float(meta["outer_dia_mm"]) + 20.0) * 0.001
        cam_z = max(0.065, baffle_r + 0.020)
        d_cam = max(0.05, self.scr_z - cam_z)
        aspect = res_x / float(res_y)
        visible_h = self.proj_m / 0.65
        visible_w = visible_h * aspect
        fov_y_deg = math.degrees(2.0 * math.atan(0.5 * visible_h / d_cam))

        # Calibrated physical radiant intensity I [W/sr] so a motif with ~22-35% active coverage
        # and Matte screen (albedo=0.85) reaches ~0.85-0.95 linear radiance at white peak when gain=1.2.
        # Physics: E_screen = I * (r_ap^2 / z_s^2) / A_active; L_screen = (albedo / pi) * E_screen.
        cov_frac = max(0.03, float(meta.get("active_coverage_pct", 35.0)) / 100.0)
        r_ap_m = 0.5 * self.clear_ap_m
        z_s_m = abs(self.src_z)
        omega_lens = math.pi * r_ap_m * r_ap_m / max(z_s_m * z_s_m, 1e-6)
        a_active = cov_frac * self.proj_m * self.proj_m
        # Account for Gaussian beam total flux reduction relative to uniform disk
        beam_flux_fac = 1.0
        if self.beam_waist_mm > 0.0:
            u_g = 2.0 * (0.5 * float(meta["clear_ap_mm"])) ** 2 / (self.beam_waist_mm ** 2)
            beam_flux_fac = max((1.0 - math.exp(-u_g)) / max(u_g, 1e-9), 0.1)
        # Target peak radiance ~0.82 at gain=1.0 (leaves clean headroom before clipping, matching LuxCore)
        self.screen_albedo = 0.85
        fresnel_trans = 0.92  # ~4% reflection at each PMMA-air interface
        color_boost = 1.35 if self.use_color else 1.0
        base_intensity = (0.82 * math.pi / (self.screen_albedo * fresnel_trans)) * (a_active / max(omega_lens * beam_flux_fac, 1e-9))
        self.spot_intensity = base_intensity * gain * color_boost * power_scale
        self.emitter_rgb = tuple(float(c) for c in emitter_rgb)

        # Spot cone tightly encompasses the lens clear aperture (expanded if unbaffled or offset emitters)
        extra_margin = 1.5
        if not self.use_baffle:
            extra_margin = max(extra_margin, 0.5 * (float(meta["outer_dia_mm"]) - float(meta["clear_ap_mm"])) + 3.0)
        if self.tri_led or self.rgb_crosstalk:
            extra_margin += self.led_offset_mm
        extra_margin += math.hypot(emitter_offset_mm[0], emitter_offset_mm[1]) + abs(sector_misalign_mm)
        half_cone_deg = math.degrees(
            math.atan2(0.5 * float(meta["clear_ap_mm"]) + extra_margin, float(meta["source_mm"]))
        )
        self.half_cone_deg = half_cone_deg

        # Build lens BSDF: smooth cast PMMA `dielectric` or GGX micro-roughness `roughdielectric`
        if self.roughness > 1e-6:
            lens_bsdf = {
                "type": "roughdielectric",
                "distribution": "ggx",
                "alpha": self.roughness,
                "int_ior": self.base_ior,
                "ext_ior": 1.0,
            }
        else:
            lens_bsdf = {
                "type": "dielectric",
                "int_ior": self.base_ior,
                "ext_ior": 1.0,
            }

        # Build lens shape from exact-normal Wavefront OBJ (or STL fallback)
        obj_path = meta.get("obj_path", "")
        if obj_path and Path(obj_path).is_file():
            lens_shape = {
                "type": "obj",
                "filename": str(Path(obj_path).resolve()),
                "face_normals": bool(flat),
                "to_world": mi.ScalarTransform4f().scale(0.001),
                "bsdf": lens_bsdf,
            }
            self.mesh_desc = f"{Path(obj_path).name} ({'flat' if flat else 'exact split normals'})"
        else:
            stl_path = str(Path(meta["stl_path"]).resolve())
            lens_shape = {
                "type": "ply" if stl_path.lower().endswith(".ply") else "obj",
                "filename": stl_path,
                "face_normals": bool(flat),
                "to_world": mi.ScalarTransform4f().scale(0.001),
                "bsdf": lens_bsdf,
            }
            self.mesh_desc = Path(stl_path).name

        # Build emitter(s)
        spot_tex_dict = None
        if self.beam_waist_mm > 0.0 and self.sector_channels is None:
            gauss_tex = build_gaussian_spot_texture(
                self.beam_waist_mm, float(meta["source_mm"]), half_cone_deg, res=256
            )
            spot_tex_dict = {"type": "bitmap", "bitmap": mi.Bitmap(gauss_tex), "raw": True}

        # Target shift corresponding to optional angular tilt (deg)
        tgt_x = abs(self.src_z) * math.tan(math.radians(self.emitter_tilt_deg[0]))
        tgt_y = abs(self.src_z) * math.tan(math.radians(self.emitter_tilt_deg[1]))
        self._emitter_target = (tgt_x, tgt_y)

        def make_spot_dict(origin, rgb, intensity_val, custom_tex=None):
            d = {
                "type": "spot",
                "to_world": mi.ScalarTransform4f().look_at(
                    origin=origin, target=[tgt_x, tgt_y, 0.0], up=[0.0, 1.0, 0.0]
                ),
                "intensity": {"type": "rgb", "value": [rgb[0] * intensity_val, rgb[1] * intensity_val, rgb[2] * intensity_val]},
                "cutoff_angle": half_cone_deg,
                "beam_width": half_cone_deg,
            }
            tex = custom_tex if custom_tex is not None else spot_tex_dict
            if tex is not None:
                d["texture"] = tex
            return d

        # Auto-cap wavefront batch size to a clean power of 2 so GPU VRAM stays safely bounded
        # even at 4K/8K UHD (<= ~16M active rays/launch) and sample_count is always divisible.
        raw_batch = max(1, min(int(samples_per_pass), 16_000_000 // max(int(res_x) * int(res_y), 1)))
        self.eff_spp_pass = 1 << (raw_batch.bit_length() - 1)

        scene_dict = {
            "type": "scene",
            "integrator": {
                "type": "ptracer",
                "max_depth": int(max_depth),
                "samples_per_pass": self.eff_spp_pass,
                "hide_emitters": True,
            },
            "sensor": {
                "type": "perspective",
                "fov": fov_y_deg,
                "fov_axis": "y",
                # Mitsuba camera looks along +Z with +Y up and +X image-left (exact front-view lens-side observer!)
                "to_world": mi.ScalarTransform4f().look_at(
                    origin=[0.0, 0.0, cam_z], target=[0.0, 0.0, self.scr_z], up=[0.0, 1.0, 0.0]
                ),
                "sampler": {"type": "independent", "sample_count": self.eff_spp_pass},
                "film": {
                    "type": "hdrfilm",
                    "width": int(res_x),
                    "height": int(res_y),
                    "pixel_format": "rgb",
                    "rfilter": {"type": "tent"},
                },
            },
            "lens": lens_shape,
            "screen": {
                "type": "rectangle",
                # Face -Z towards lens/camera
                "to_world": (
                    mi.ScalarTransform4f()
                    .translate([0.0, 0.0, self.scr_z])
                    .rotate([0.0, 1.0, 0.0], 180.0)
                    .scale([0.5 * visible_w * 1.25, 0.5 * visible_h * 1.25, 1.0])
                ),
                "bsdf": {
                    "type": "diffuse",
                    "reflectance": {"type": "rgb", "value": [self.screen_albedo, self.screen_albedo, self.screen_albedo]},
                },
            },
        }

        self.sector_specs: list[tuple[str, str, float, tuple[float, float, float], float, float, float]] = []
        if self.sector_channels is not None:
            # Model B: Unified single-disk 3-sector RGB (3 sector-masked spot beams onto ONE disk)
            spoke_m_mm = float(meta.get("spoke_margin_mm", 0.5))
            r_ap_mm = 0.5 * float(meta["clear_ap_mm"])
            # Exact area boost factor (full disk / one 120-deg baffled sector ~ 3.09x)
            d_sp = spoke_m_mm
            dth_r = math.asin(min(d_sp / max(r_ap_mm, 1e-6), 0.999))
            s_apx = d_sp / math.tan(math.radians(60.0))
            s_mx = math.sqrt(max(r_ap_mm * r_ap_mm - d_sp * d_sp, 1e-6))
            sec_area = 0.5 * r_ap_mm * r_ap_mm * (math.radians(120.0) - 2.0 * dth_r) - d_sp * (s_mx - s_apx)
            sec_area_boost = (math.pi * r_ap_mm * r_ap_mm) / max(sec_area, 1.0)

            ch_rgbs = {"R": (1.0, 0.0, 0.0), "G": (0.0, 1.0, 0.0), "B": (0.0, 0.0, 1.0)}
            # Deterministic beam misalignment offsets for alignment tolerance tests
            mis_map = {
                "R": (+sector_misalign_mm, 0.0),
                "G": (0.0, 0.0),
                "B": (-0.5 * sector_misalign_mm, +0.866 * sector_misalign_mm),
            }
            self.emitter_base_offsets = []
            for ch in ("R", "G", "B"):
                if ch not in self.sector_channels:
                    continue
                cinfo = self.sector_channels[ch]
                a0, a1 = float(cinfo["sector_angles_deg"][0]), float(cinfo["sector_angles_deg"][1])
                ior_c = float(cinfo["ior"])
                pwr_c = float(cinfo["relative_power"])
                mdx_mm, mdy_mm = mis_map[ch]
                tex_arr = build_sector_spot_texture(
                    a0, a1, spoke_m_mm, self.beam_waist_mm, float(meta["source_mm"]),
                    half_cone_deg, misalign_dx_mm=mdx_mm, misalign_dy_mm=mdy_mm, res=512,
                )
                tex_dict = {"type": "bitmap", "bitmap": mi.Bitmap(tex_arr), "raw": True}
                ename = f"emitter_{ch}"
                intens_c = self.spot_intensity * sec_area_boost * pwr_c
                ox, oy = mdx_mm * 0.001, mdy_mm * 0.001
                self.emitter_base_offsets.append((ename, ox, oy))
                self.sector_specs.append((ch, ename, ior_c, ch_rgbs[ch], intens_c, ox, oy))
                scene_dict[ename] = make_spot_dict([ox, oy, self.src_z], ch_rgbs[ch], intens_c, custom_tex=tex_dict)
        elif self.tri_led:
            r_off = self.led_offset_mm * 0.001
            tri_specs = [
                ("emitter_0", 0.0, (1.00, 0.45, 0.40)),
                ("emitter_1", 120.0, (0.68, 1.00, 0.50)),
                ("emitter_2", 240.0, (0.42, 0.68, 1.00)),
            ]
            per_gain = self.spot_intensity / 2.1
            self.emitter_base_offsets = []
            for ename, ang_deg, rgb in tri_specs:
                ang = math.radians(ang_deg)
                ox, oy = r_off * math.cos(ang), r_off * math.sin(ang)
                self.emitter_base_offsets.append((ename, ox, oy))
                scene_dict[ename] = make_spot_dict([ox, oy, self.src_z], rgb, per_gain)
        else:
            ox0, oy0 = self.emitter_offset_m
            self.emitter_base_offsets = [("emitter_0", ox0, oy0)]
            scene_dict["emitter_0"] = make_spot_dict([ox0, oy0, self.src_z], self.emitter_rgb, self.spot_intensity)

        # Mount physical matte-black aperture baffle unless --no-baffle is requested
        if self.use_baffle:
            if self.sector_channels is not None:
                scene_dict["baffle"] = build_sector_baffle_mesh(
                    inner_dia_m=(float(meta["clear_ap_mm"]) - 0.4) * 0.001,
                    outer_dia_m=(float(meta["outer_dia_mm"]) + 40.0) * 0.001,
                    spoke_margin_m=float(meta.get("spoke_margin_mm", 0.5)) * 0.001,
                    z_m=-0.0012,
                )
            else:
                scene_dict["baffle"] = build_baffle_mesh(
                    inner_dia_m=(float(meta["clear_ap_mm"]) - 0.4) * 0.001,
                    outer_dia_m=(float(meta["outer_dia_mm"]) + 40.0) * 0.001,
                    z_m=-0.0012,
                )

        if self.use_color:
            cm_lin = load_colormask_linear_bitmap(Path(meta["colormask_path"]))
            # Zero-refraction architectural colour filter 1 mm behind entrance face
            scene_dict["filter"] = {
                "type": "rectangle",
                "to_world": (
                    mi.ScalarTransform4f()
                    .translate([0.0, 0.0, -0.001])
                    .scale([0.5 * self.outer_dia_m, 0.5 * self.outer_dia_m, 1.0])
                ),
                "bsdf": {
                    "type": "thindielectric",
                    "int_ior": 1.00001,
                    "ext_ior": 1.0,
                    "specular_reflectance": {"type": "rgb", "value": [0.0, 0.0, 0.0]},
                    "specular_transmittance": {
                        "type": "bitmap",
                        "bitmap": mi.Bitmap(cm_lin),
                        "raw": True,
                        "filter_type": "bilinear",
                        "wrap_mode": "clamp",
                    },
                },
            }

        self.scene = mi.load_dict(scene_dict)
        self.params = mi.traverse(self.scene)

        # Cache initial lens (and baffle) vertex positions & exact split normals for instant GPU rotation!
        self._lens_p0 = np.array(self.params["lens.vertex_positions"], dtype=np.float32).reshape(-1, 3)
        self._has_lens_vn = "lens.vertex_normals" in self.params and len(self.params["lens.vertex_normals"]) == len(self._lens_p0) * 3
        self._lens_n0 = (
            np.array(self.params["lens.vertex_normals"], dtype=np.float32).reshape(-1, 3)
            if self._has_lens_vn
            else None
        )
        # Pivot around lens bounding-box center (matching Blender ORIGIN_GEOMETRY / BOUNDS)
        pmin, pmax = self._lens_p0.min(axis=0), self._lens_p0.max(axis=0)
        self._pivot = (0.5 * (pmin + pmax)).astype(np.float32)

        self._baffle_p0 = None
        self._baffle_n0 = None
        if "baffle.vertex_positions" in self.params:
            self._baffle_p0 = np.array(self.params["baffle.vertex_positions"], dtype=np.float32).reshape(-1, 3)
            self._baffle_n0 = np.array(self.params["baffle.vertex_normals"], dtype=np.float32).reshape(-1, 3)
        self._current_deg = 0.0

    def set_turntable_angle(self, angle_deg: float):
        """Rotate lens + attached colour filter or aperture baffle rigidly about Y through lens center."""
        if abs(angle_deg - self._current_deg) < 1e-6:
            return
        rad = math.radians(angle_deg)
        c, s = math.cos(rad), math.sin(rad)
        # Right-handed rotation about +Y: x' = c*x + s*z, y' = y, z' = -s*x + c*z
        R_T = np.array([[c, 0.0, -s], [0.0, 1.0, 0.0], [s, 0.0, c]], dtype=np.float32)

        p_rot = (self._lens_p0 - self._pivot) @ R_T + self._pivot
        self.params["lens.vertex_positions"] = _to_mi_float_buf(p_rot)
        if self._has_lens_vn and self._lens_n0 is not None:
            n_rot = self._lens_n0 @ R_T
            self.params["lens.vertex_normals"] = _to_mi_float_buf(n_rot)

        if self._baffle_p0 is not None:
            bp_rot = (self._baffle_p0 - self._pivot) @ R_T + self._pivot
            bn_rot = self._baffle_n0 @ R_T
            self.params["baffle.vertex_positions"] = _to_mi_float_buf(bp_rot)
            self.params["baffle.vertex_normals"] = _to_mi_float_buf(bn_rot)

        if self.use_color and "filter.to_world" in self.params:
            px, py, pz = float(self._pivot[0]), float(self._pivot[1]), float(self._pivot[2])
            self.params["filter.to_world"] = (
                mi.ScalarTransform4f()
                .translate([px, py, pz])
                .rotate([0.0, 1.0, 0.0], angle_deg)
                .translate([-px, -py, -pz])
                .translate([0.0, 0.0, -0.001])
                .scale([0.5 * self.outer_dia_m, 0.5 * self.outer_dia_m, 1.0])
            )

        self.params.update()
        self._current_deg = angle_deg

    def _set_emitter_offset(self, dx_m: float, dy_m: float):
        tx, ty = self._emitter_target
        for ename, ox, oy in self.emitter_base_offsets:
            self.params[f"{ename}.to_world"] = mi.ScalarTransform4f().look_at(
                origin=[ox + dx_m, oy + dy_m, self.src_z],
                target=[tx, ty, 0.0],
                up=[0.0, 1.0, 0.0],
            )

    def render_hdr(
        self,
        spp: int = 256,
        pinhole_mm: float = 0.8,
        pinhole_samples: int = 16,
        emitter_shape: str = "disk",
        dispersion: float = 0.0,
        spectral_samples: int = 9,
        spd: str = "phosphor-white",
        seed: int = 0,
    ) -> np.ndarray:
        """
        Render linear HDR RGB image [H, W, 3] on GPU with exact circular or square-die
        emitter integration, linear CIE 1931 XYZ PMMA dispersion, and explicit support
        for unified 3-sector RGB (Model B) and single-disk unmasked 3-LED cross-talk (Model C).
        """
        size_m = max(0.0, float(pinhole_mm)) * 0.001
        pts = emitter_die_points(pinhole_samples if size_m > 1e-9 else 1, size_m, shape=emitter_shape)
        n_pts = len(pts)

        integrator = self.scene.integrator()
        sensor = self.scene.sensors()[0]
        acc = np.zeros((self.res_y, self.res_x, 3), dtype=np.float64)

        if self.sector_channels is not None:
            # Model B: Single unified 3-sector PMMA disk — trace each narrowband wavelength with exact IOR
            n_ch = len(self.sector_specs)
            n_passes = n_pts * max(n_ch, 1)
            spp_per_pass = max(
                self.eff_spp_pass,
                int(math.ceil(spp / (n_passes * self.eff_spp_pass))) * self.eff_spp_pass,
            )
            pass_idx = 0
            for ch, ename, ior_c, rgb_c, intens_c, ox_c, oy_c in self.sector_specs:
                self.params["lens.bsdf.eta"] = float(ior_c)
                # Activate ONLY this sector's emitter (zero out others so 100% of photons go to active sector)
                for _, en_k, _, _, _, _, _ in self.sector_specs:
                    if en_k == ename:
                        self.params[f"{en_k}.intensity.value"] = [
                            rgb_c[0] * intens_c, rgb_c[1] * intens_c, rgb_c[2] * intens_c
                        ]
                        self.params[f"{en_k}.sampling_weight"] = 1.0
                    else:
                        self.params[f"{en_k}.intensity.value"] = [0.0, 0.0, 0.0]
                        self.params[f"{en_k}.sampling_weight"] = 0.0
                for dx_m, dy_m in pts:
                    self.params[f"{ename}.to_world"] = mi.ScalarTransform4f().look_at(
                        origin=[ox_c + dx_m, oy_c + dy_m, self.src_z],
                        target=[ox_c, oy_c, 0.0],
                        up=[0.0, 1.0, 0.0],
                    )
                    self.params.update()
                    img = integrator.render(
                        self.scene, sensor, seed=seed + pass_idx * 9973, spp=spp_per_pass, evaluate=True
                    )
                    dr.eval(img)
                    acc += np.asarray(img, dtype=np.float64)
                    pass_idx += 1
            # Restore baseline emitters
            for _, en_k, _, rgb_k, int_k, ox_k, oy_k in self.sector_specs:
                self.params[f"{en_k}.intensity.value"] = [rgb_k[0] * int_k, rgb_k[1] * int_k, rgb_k[2] * int_k]
                self.params[f"{en_k}.sampling_weight"] = 1.0
                self.params[f"{en_k}.to_world"] = mi.ScalarTransform4f().look_at(
                    origin=[ox_k, oy_k, self.src_z], target=[ox_k, oy_k, 0.0], up=[0.0, 1.0, 0.0]
                )
            self.params["lens.bsdf.eta"] = self.base_ior
            self.params.update()
            hdr = np.maximum(acc / n_pts, 0.0)
        elif self.rgb_crosstalk:
            # Model C: Single unmasked PMMA disk illuminated by 3 offset narrowband RGB LEDs (638/520/450nm)
            r_off = self.led_offset_mm * 0.001
            xtalk_specs = [
                ("R", RGB_LASER_WAVELENGTHS_NM["R"], 0.0, (1.0, 0.0, 0.0)),
                ("G", RGB_LASER_WAVELENGTHS_NM["G"], 120.0, (0.0, 1.0, 0.0)),
                ("B", RGB_LASER_WAVELENGTHS_NM["B"], 240.0, (0.0, 0.0, 1.0)),
            ]
            n_passes = n_pts * 3
            spp_per_pass = max(
                self.eff_spp_pass,
                int(math.ceil(spp / (n_passes * self.eff_spp_pass))) * self.eff_spp_pass,
            )
            pass_idx = 0
            for _, wl_nm, ang_deg, rgb_c in xtalk_specs:
                n_wl = pmma_ior(wl_nm, nd=PMMA_ND, vd=PMMA_VD)
                ang = math.radians(ang_deg)
                ox_c, oy_c = r_off * math.cos(ang), r_off * math.sin(ang)
                self.params["lens.bsdf.eta"] = float(n_wl)
                self.params["emitter_0.intensity.value"] = [
                    rgb_c[0] * self.spot_intensity,
                    rgb_c[1] * self.spot_intensity,
                    rgb_c[2] * self.spot_intensity,
                ]
                for dx_m, dy_m in pts:
                    self.params["emitter_0.to_world"] = mi.ScalarTransform4f().look_at(
                        origin=[ox_c + dx_m, oy_c + dy_m, self.src_z],
                        target=[0.0, 0.0, 0.0],
                        up=[0.0, 1.0, 0.0],
                    )
                    self.params.update()
                    img = integrator.render(
                        self.scene, sensor, seed=seed + pass_idx * 9973, spp=spp_per_pass, evaluate=True
                    )
                    dr.eval(img)
                    acc += np.asarray(img, dtype=np.float64)
                    pass_idx += 1
            self.params["lens.bsdf.eta"] = self.base_ior
            self.params["emitter_0.intensity.value"] = [
                self.emitter_rgb[0] * self.spot_intensity,
                self.emitter_rgb[1] * self.spot_intensity,
                self.emitter_rgb[2] * self.spot_intensity,
            ]
            self._set_emitter_offset(0.0, 0.0)
            self.params.update()
            hdr = np.maximum(acc / n_pts, 0.0)
        else:
            if dispersion > 1e-6:
                bands = spectral_dispersion_bands(spectral_samples, self.base_ior, dispersion, spd=spd)
            else:
                bands = [(532.0, self.base_ior, np.array([1.0, 1.0, 1.0], dtype=np.float32))]

            n_passes = n_pts * len(bands)
            spp_per_pass = max(
                self.eff_spp_pass,
                int(math.ceil(spp / (n_passes * self.eff_spp_pass))) * self.eff_spp_pass,
            )
            pass_idx = 0
            for _, n_wl, w_rgb in bands:
                if dispersion > 1e-6:
                    self.params["lens.bsdf.eta"] = float(n_wl)
                for dx_m, dy_m in pts:
                    self._set_emitter_offset(dx_m, dy_m)
                    self.params.update()
                    img = integrator.render(
                        self.scene, sensor, seed=seed + pass_idx * 9973, spp=spp_per_pass, evaluate=True
                    )
                    dr.eval(img)
                    arr = np.asarray(img, dtype=np.float64)
                    acc += arr * w_rgb[None, None, :]
                    pass_idx += 1

            # Restore default IOR & emitter position cleanly
            if dispersion > 1e-6:
                self.params["lens.bsdf.eta"] = self.base_ior
            self._set_emitter_offset(0.0, 0.0)
            self.params.update()
            # Clip once AFTER linear CIE XYZ spectral summation (zero per-wavelength gamut clipping!)
            hdr = np.maximum(acc / n_pts, 0.0)

        # Optional physical gallery-wall ambient light floor (matte screen reflectance * ambient irradiance)
        if self.ambient > 0.0:
            hdr = hdr + (self.screen_albedo * self.ambient)
        return hdr.astype(np.float32)


# ---------------------------------------------------------------------------
# 5. Animation Schedule & Video Encoding
# ---------------------------------------------------------------------------
def compute_frame_angles(mode: str, frames: int, step: int) -> list[tuple[int, float]]:
    """
    Return [(frame_number, angle_deg), ...] matching setup_blender_scene.py:
      - 'kinetic': -50 deg (frame 1) -> 0 deg (frame 50) -> 0 deg (frame 75) -> +50 deg (frame 120)
      - 'spin_360': seamless linear 0 .. 360 * (frames-1)/frames deg over `frames` frames
    """
    out = []
    if mode == "spin_360":
        for f in range(1, frames + 1, max(1, step)):
            deg = 360.0 * (f - 1) / float(frames)
            out.append((f, deg))
    else:
        # Piecewise smoothstep (like Blender Bezier easing) matching (-50, 0, 0, +50)
        def smooth(t: float) -> float:
            t = max(0.0, min(1.0, t))
            return t * t * (3.0 - 2.0 * t)

        f_in = max(2, int(round(frames * 50.0 / 120.0)))
        f_hold = max(f_in + 1, int(round(frames * 75.0 / 120.0)))
        for f in range(1, frames + 1, max(1, step)):
            if f <= f_in:
                deg = -50.0 * (1.0 - smooth((f - 1) / float(f_in - 1)))
            elif f <= f_hold:
                deg = 0.0
            else:
                deg = 50.0 * smooth((f - f_hold) / float(max(frames - f_hold, 1)))
            out.append((f, deg))
    return out


def find_ffmpeg_executable(preferred: str = "ffmpeg") -> str | None:
    """Find system ffmpeg or fall back automatically to bundled imageio-ffmpeg binary."""
    exe = shutil.which(preferred)
    if exe:
        return exe
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


def encode_frames_to_video(
    frames_dir: Path,
    video_path: Path,
    fps: int = 30,
    crf: int = 17,
    grayscale: bool = False,
    ffmpeg_exe: str = "ffmpeg",
) -> Path:
    """Encode sequential PNG frames in `frames_dir` into an H.264 MP4 (or GIF) video."""
    exe = find_ffmpeg_executable(ffmpeg_exe)
    if not exe:
        raise RuntimeError(
            "No ffmpeg executable found (install `ffmpeg` or `python3 -m pip install imageio-ffmpeg`)."
        )
    pngs = sorted(frames_dir.glob("frame_*.png"))
    if not pngs:
        raise RuntimeError(f"No frame_*.png files found in {frames_dir}")

    # Write concat demuxer file so arbitrary --step frame numbering encodes seamlessly!
    list_file = frames_dir / "_ffmpeg_frames.txt"
    dt = 1.0 / max(fps, 1)
    lines = []
    for p in pngs:
        safe = str(p.resolve()).replace("'", "'\\''")
        lines.append(f"file '{safe}'\n")
        lines.append(f"duration {dt:.8f}\n")
    # Repeat final frame per ffmpeg concat spec
    safe_last = str(pngs[-1].resolve()).replace("'", "'\\''")
    lines.append(f"file '{safe_last}'\n")
    list_file.write_text("".join(lines), encoding="utf-8")

    vf = "format=gray,pad=ceil(iw/2)*2:ceil(ih/2)*2" if grayscale else "pad=ceil(iw/2)*2:ceil(ih/2)*2"
    cmd = [
        exe, "-y",
        "-f", "concat", "-safe", "0", "-i", str(list_file),
        "-r", str(fps),
        "-c:v", "libx264", "-pix_fmt", "yuv420p",
        "-crf", str(crf), "-preset", "medium",
        "-vf", vf,
        "-movflags", "+faststart",
        str(video_path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    list_file.unlink(missing_ok=True)
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg failed (exit {proc.returncode}):\n{proc.stderr[-1500:]}")
    print(f"Encoded video ({len(pngs)} frames @ {fps} fps): {video_path}")
    return video_path


def save_exr_if_requested(hdr: np.ndarray, exr_path: Path):
    """Save 32-bit float linear OpenEXR via Mitsuba Bitmap."""
    bmp = mi.Bitmap(hdr.astype(np.float32), mi.Bitmap.PixelFormat.RGB)
    bmp.write(str(exr_path))


# ---------------------------------------------------------------------------
# 6. CLI Entrypoint (Stills, 3-Lens RGB Lasers, Animations & Video)
# ---------------------------------------------------------------------------
def parse_args():
    ap = argparse.ArgumentParser(
        description="GPU-accelerated Mitsuba 3 caustic renderer & animator (Apple Silicon Metal + NVIDIA CUDA)."
    )
    ap.add_argument("manifest", nargs="?", help="Path to *_scene.json, *_rgb_scene.json, or *_rgb_sectors_scene.json from caustic_forge.py")
    ap.add_argument(
        "--backend",
        choices=["auto", "cuda", "metal", "llvm", "scalar"],
        default="auto",
        help="Compute backend (default: auto -> CUDA GPU -> Apple Silicon Metal GPU -> LLVM CPU)",
    )
    ap.add_argument("--color", action="store_true", help="Model D: Attach honest OTM ColorFilter architectural glass plane")
    ap.add_argument(
        "--rgb-crosstalk",
        action="store_true",
        help="Model C: Simulate 3 offset narrowband RGB LEDs (638/520/450nm) through ONE unmasked PMMA disk (honest cross-talk & ghost lobes)",
    )
    ap.add_argument(
        "--artistic",
        action="store_true",
        help="Separate artistic mode: enables --tri-led, --bloom, and AgX Medium High Contrast look",
    )
    ap.add_argument("--tri-led", action="store_true", help="Artistic: 3 micro-offset tinted LEDs")
    ap.add_argument("--led-offset-mm", type=float, default=1.5, help="LED cluster radius in mm (--rgb-crosstalk or --tri-led)")
    ap.add_argument("--bloom", action="store_true", help="Artistic: optical HDR bloom glow on caustic peaks")
    ap.add_argument("--gain", type=float, default=1.2, help="Normalized light gain (auto-scaled by motif coverage)")
    ap.add_argument("--exposure", type=float, default=0.0, help="Fine brightness trim in camera stops")
    ap.add_argument(
        "--pinhole-mm", "--die-mm",
        dest="pinhole_mm",
        type=float,
        default=None,
        help="Physical emitter diameter / square die width in mm (default 0.8 LED, 0.5 RGB diffuser; 0 = ideal point)",
    )
    ap.add_argument(
        "--emitter-shape",
        choices=["disk", "square"],
        default="disk",
        help="Emitter die shape: circular pinhole/diffuser ('disk') or square CSP/SMD LED die ('square')",
    )
    ap.add_argument(
        "--pinhole-samples",
        type=int,
        default=None,
        help="Low-discrepancy samples across emitter die/diffuser (default 16 stills, 8 animation frames)",
    )
    ap.add_argument(
        "--finish",
        choices=list(FINISH_ROUGHNESS.keys()),
        default="ideal",
        help="Physical PMMA surface finish: ideal (0), diamond-turned (0.003), vapor-polished (0.010), etched (0.045)",
    )
    ap.add_argument(
        "--roughness",
        type=float,
        default=None,
        help="Explicit GGX micro-roughness alpha (overrides --finish; 0 = ideal smooth dielectric)",
    )
    ap.add_argument("--ambient", type=float, default=0.0, help="Physical matte gallery-wall ambient irradiance floor (e.g. 0.002)")
    ap.add_argument("--no-baffle", action="store_true", help="Omit matte-black aperture/spoke baffle (honestly exposes rim spill or inter-sector leak)")
    ap.add_argument("--rgb-misalign-mm", type=float, default=0.0, help="Lateral RGB channel misalignment in mm (Models A & B alignment tolerance)")
    ap.add_argument("--rgb-tilt-deg", type=float, default=0.0, help="Angular RGB channel tilt perturbation in deg (Model A dichroic tolerance)")
    ap.add_argument("--flat", action="store_true", help="Force flat face normals (ignore OBJ custom split normals)")
    ap.add_argument(
        "--dispersion",
        type=float,
        default=None,
        help="PMMA Cauchy spectral dispersion (default: 0.0044 physical cast PMMA for White LED, 0.0 for narrowband RGB; pass 0 for monochromatic)",
    )
    ap.add_argument(
        "--spd",
        choices=["phosphor-white", "d65", "flat"],
        default="phosphor-white",
        help="White LED emitter spectrum for spectral dispersion (default: phosphor-white InGaN 450nm + YAG:Ce 565nm)",
    )
    ap.add_argument("--spectral-samples", type=int, default=9, help="Wavelength bands for --dispersion > 0 (default 9)")
    ap.add_argument("--spp", type=int, default=256, help="Samples per pixel (ptracer light-tracing passes)")
    ap.add_argument("--samples-per-pass", type=int, default=32, help="Mitsuba ptracer wavefront batch size per pass")
    ap.add_argument("--max-depth", type=int, default=8, help="Maximum ray bounce depth (default 8)")
    ap.add_argument("--res", type=int, default=1024, help="Square output resolution in pixels")
    ap.add_argument("--res-x", type=int, default=None, help="Output width in pixels (overrides --res)")
    ap.add_argument("--res-y", type=int, default=None, help="Output height in pixels (overrides --res)")
    ap.add_argument("--grayscale", action="store_true", help="Output monochrome luminance frames/video")
    ap.add_argument("--exr", action="store_true", help="Also write 32-bit float linear OpenEXR image")
    ap.add_argument("--out", type=str, default=None, help="Explicit output PNG path (still mode)")
    # Animation & video options
    ap.add_argument("--kinetic", action="store_true", help="Render -50 -> 0 -> 0 -> +50 deg Y-rotation turntable animation")
    ap.add_argument("--spin-360", action="store_true", help="Render seamless 0 -> 360 deg Y-rotation turntable loop")
    ap.add_argument("--frames", type=int, default=120, help="Total animation frame count (120 kinetic, 240 spin-360)")
    ap.add_argument("--step", type=int, default=1, help="Frame stride (e.g. 4 for quick preview)")
    ap.add_argument("--frames-dir", type=str, default=None, help="Output directory for PNG frames")
    ap.add_argument("--no-overwrite", action="store_true", help="Skip existing PNG frames when resuming")
    ap.add_argument("--video", type=str, default=None, help="Encode rendered animation frames to MP4 at this path")
    ap.add_argument("--encode-only", action="store_true", help="Skip rendering and only encode --frames-dir to --video")
    ap.add_argument("--fps", type=int, default=30, help="Video framerate (default 30)")
    ap.add_argument("--crf", type=int, default=17, help="H.264 quality factor (lower = higher quality, default 17)")
    ap.add_argument("--ffmpeg", type=str, default="ffmpeg", help="ffmpeg executable path (auto-falls back to imageio-ffmpeg)")
    args = ap.parse_args()
    if args.artistic:
        args.tri_led = True
        args.bloom = True
    return args


def render_single_or_rgb(meta: dict, args, out_dir: Path):
    res_x = args.res_x or args.res
    res_y = args.res_y or args.res
    mode = meta.get("mode", "single")
    is_rgb_lasers = mode == "rgb_lasers"
    is_rgb_sectors = mode == "rgb_sectors"
    is_rgb_crosstalk = bool(args.rgb_crosstalk and not is_rgb_lasers and not is_rgb_sectors)
    is_narrowband_rgb = is_rgb_lasers or is_rgb_sectors or is_rgb_crosstalk
    is_anim = bool(args.kinetic or args.spin_360)
    anim_mode = "spin_360" if args.spin_360 else "kinetic"

    if args.pinhole_mm is None:
        pinhole_mm = float(meta.get("recommended_diffuser_mm", 0.5)) if (is_rgb_lasers or is_rgb_sectors) else 0.8
    else:
        pinhole_mm = float(args.pinhole_mm)

    if args.pinhole_samples is None:
        pinhole_samples = 8 if is_anim else 16
    else:
        pinhole_samples = max(1, int(args.pinhole_samples))

    roughness = float(args.roughness) if args.roughness is not None else FINISH_ROUGHNESS[args.finish]
    use_baffle = not bool(args.no_baffle)

    # Physical PMMA dispersion defaults ON (0.0044) for White LED single-lens renders, OFF for narrowband RGB
    if args.dispersion is None:
        disp_val = 0.0 if (is_narrowband_rgb or args.artistic) else 0.0044
    else:
        disp_val = 0.0 if is_narrowband_rgb else float(args.dispersion)

    n_wl_passes = 3 if (is_rgb_sectors or is_rgb_crosstalk) else (args.spectral_samples if disp_val > 1e-6 else 1)
    n_passes_est = (pinhole_samples if pinhole_mm > 1e-6 else 1) * n_wl_passes
    pass_spp_cap = min(int(args.samples_per_pass), max(1, int(math.ceil(args.spp / n_passes_est))))

    rigs: list[tuple[str, MitsubaCausticRig]] = []
    if is_rgb_lasers:
        # Model A: 3 independent wavelength-matched lenses combined via dichroics
        ch_colors = {"R": (1.0, 0.0, 0.0), "G": (0.0, 1.0, 0.0), "B": (0.0, 0.0, 1.0)}
        m_mm = float(args.rgb_misalign_mm)
        t_deg = float(args.rgb_tilt_deg)
        mis_off = {"R": (+m_mm, 0.0), "G": (0.0, 0.0), "B": (-0.5 * m_mm, +0.866 * m_mm)}
        mis_tilt = {"R": (+t_deg, 0.0), "G": (0.0, 0.0), "B": (-0.5 * t_deg, +0.866 * t_deg)}
        for ch in ("R", "G", "B"):
            if ch not in meta.get("channels", {}):
                continue
            ch_info = meta["channels"][ch]
            ch_meta = json.loads(Path(ch_info["scene_json"]).read_text(encoding="utf-8"))
            pwr = float(ch_info["relative_power"])
            print(
                f"  [Model A RGB {ch}] {ch_info['wavelength_nm']:.0f} nm | IOR={ch_meta['ior']:.5f} | "
                f"power={pwr:.3f} | beam_waist={ch_meta.get('beam_waist_mm', 0.0)} mm"
            )
            rig = MitsubaCausticRig(
                ch_meta,
                res_x=res_x,
                res_y=res_y,
                use_color=False,
                flat=args.flat,
                emitter_rgb=ch_colors[ch],
                gain=args.gain,
                power_scale=pwr,
                max_depth=args.max_depth,
                samples_per_pass=pass_spp_cap,
                tri_led=False,
                roughness=roughness,
                use_baffle=use_baffle,
                ambient=0.0,
                emitter_offset_mm=mis_off[ch],
                emitter_tilt_deg=mis_tilt[ch],
            )
            rigs.append((ch, rig))
    elif is_rgb_sectors:
        # Model B: ONE unified single PMMA disk partitioned into 3 baffled 120-deg RGB sectors
        rig = MitsubaCausticRig(
            meta,
            res_x=res_x,
            res_y=res_y,
            use_color=False,
            flat=args.flat,
            emitter_rgb=(1.0, 1.0, 1.0),
            gain=args.gain,
            power_scale=1.0,
            max_depth=args.max_depth,
            samples_per_pass=pass_spp_cap,
            tri_led=False,
            roughness=roughness,
            use_baffle=use_baffle,
            ambient=0.0,
            sector_channels=meta["channels"],
            sector_misalign_mm=float(args.rgb_misalign_mm),
        )
        print(
            f"  [Model B 3-Sector Disk] {rig.mesh_desc} | spoke_margin={meta.get('spoke_margin_mm', 0.5):.2f} mm | "
            f"baffle={use_baffle} | misalign={args.rgb_misalign_mm:.2f} mm"
        )
        rigs.append(("sectors", rig))
    else:
        # Track 1 White LED, Model D OTM Color Filter (--color), or Model C Unmasked 3-LED Cross-Talk (--rgb-crosstalk)
        rig = MitsubaCausticRig(
            meta,
            res_x=res_x,
            res_y=res_y,
            use_color=(args.color and not is_rgb_crosstalk),
            flat=args.flat,
            emitter_rgb=(1.0, 1.0, 1.0),
            gain=args.gain,
            power_scale=1.0,
            max_depth=args.max_depth,
            samples_per_pass=pass_spp_cap,
            tri_led=(args.tri_led and not is_rgb_crosstalk),
            led_offset_mm=args.led_offset_mm,
            roughness=roughness,
            use_baffle=use_baffle,
            ambient=0.0,
            rgb_crosstalk=is_rgb_crosstalk,
        )
        print(
            f"  [Mesh] {rig.mesh_desc} | IOR={rig.base_ior:.5f} | roughness={roughness:.4f} ({args.finish}) | "
            f"baffle={use_baffle} | color_filter={rig.use_color}"
        )
        rigs.append(("mono", rig))

    if args.artistic:
        mode_str = "ARTISTIC (tri-LED/bloom/AgX)"
    elif is_rgb_lasers:
        mode_str = f"MODEL A: 3-LENS DICHROIC RGB LASERS (misalign={args.rgb_misalign_mm:.2f}mm, tilt={args.rgb_tilt_deg:.2f}deg)"
    elif is_rgb_sectors:
        mode_str = f"MODEL B: SINGLE-DISK 3-SECTOR PARTITIONED RGB (baffle={use_baffle}, misalign={args.rgb_misalign_mm:.2f}mm)"
    elif is_rgb_crosstalk:
        mode_str = f"MODEL C: SINGLE-DISK UNMASKED 3-LED CROSS-TALK (offset={args.led_offset_mm:.2f}mm, 638/520/450nm)"
    elif args.color:
        mode_str = f"MODEL D: WHITE LED + OTM COLOR FILTER (spd={args.spd}, disp={disp_val:.4f})"
    else:
        mode_str = f"TRACK 1: WHITE LED COLORLESS PMMA (spd={args.spd}, disp={disp_val:.4f})"

    print(
        f"  [Render] {mode_str} | {res_x}x{res_y} | spp={args.spp} | "
        f"emitter={pinhole_mm:.2f} mm {args.emitter_shape} ({pinhole_samples} pts) | "
        f"roughness={roughness:.4f} | ambient={args.ambient:.4f}"
    )

    ambient_floor = float(max(0.0, args.ambient)) * 0.85

    def render_at_angle(angle_deg: float, frame_seed: int) -> np.ndarray:
        acc = np.zeros((res_y, res_x, 3), dtype=np.float32)
        for ch_idx, (_, r) in enumerate(rigs):
            r.set_turntable_angle(angle_deg)
            acc += r.render_hdr(
                spp=args.spp,
                pinhole_mm=pinhole_mm,
                pinhole_samples=pinhole_samples,
                emitter_shape=args.emitter_shape,
                dispersion=disp_val,
                spectral_samples=args.spectral_samples,
                spd=args.spd,
                seed=frame_seed + ch_idx * 100003,
            )
        if ambient_floor > 0.0:
            acc = acc + ambient_floor
        return acc

    if not is_anim:
        t0 = time.perf_counter()
        hdr = render_at_angle(0.0, frame_seed=1)
        srgb_u8 = tonemap_image(
            hdr,
            exposure_stops=args.exposure,
            artistic=args.artistic,
            bloom=args.bloom,
            grayscale=args.grayscale,
        )
        if is_rgb_lasers:
            suffix = "_rgb_mitsuba_render.png"
        elif is_rgb_sectors:
            suffix = "_rgb_sectors_mitsuba_render.png"
        elif is_rgb_crosstalk:
            suffix = "_rgb_crosstalk_mitsuba_render.png"
        elif args.artistic:
            suffix = "_artistic_mitsuba_render.png"
        elif args.color:
            suffix = "_color_mitsuba_render.png"
        else:
            suffix = "_white_mitsuba_render.png"
        out_path = Path(args.out) if args.out else (out_dir / f"{meta['stem']}{suffix}")
        out_path.parent.mkdir(parents=True, exist_ok=True)
        Image.fromarray(srgb_u8, mode="RGB").save(out_path)
        if args.exr:
            save_exr_if_requested(hdr, out_path.with_suffix(".exr"))
        dt = time.perf_counter() - t0
        print(f"Rendered caustic image in {dt:.2f}s -> {out_path}")
        return

    # Animation mode (--kinetic or --spin-360)
    frames_dir = Path(args.frames_dir) if args.frames_dir else (out_dir / f"{meta['stem']}_frames")
    frames_dir.mkdir(parents=True, exist_ok=True)
    schedule = compute_frame_angles(anim_mode, frames=args.frames, step=args.step)
    total_n = len(schedule)
    print(f"  [Anim] {anim_mode}: {total_n} frames (1..{args.frames}, step={args.step}) -> {frames_dir}")

    t_all = time.perf_counter()
    rendered_count = 0
    for idx, (fnum, deg) in enumerate(schedule, start=1):
        fpath = frames_dir / f"frame_{fnum:04d}.png"
        if args.no_overwrite and fpath.is_file():
            continue
        t_f = time.perf_counter()
        hdr = render_at_angle(deg, frame_seed=fnum * 7919)
        srgb_u8 = tonemap_image(
            hdr,
            exposure_stops=args.exposure,
            artistic=args.artistic,
            bloom=args.bloom,
            grayscale=args.grayscale,
        )
        Image.fromarray(srgb_u8, mode="RGB").save(fpath)
        if args.exr:
            save_exr_if_requested(hdr, fpath.with_suffix(".exr"))
        rendered_count += 1
        if rendered_count % 10 == 0 and not _is_scalar_variant():
            dr.flush_malloc_cache()
        dt_f = time.perf_counter() - t_f
        elapsed = time.perf_counter() - t_all
        eta = (elapsed / rendered_count) * (total_n - idx)
        if idx == 1 or idx == total_n or idx % max(1, total_n // 12) == 0:
            print(f"    frame {fnum:04d}/{args.frames:04d} ({idx:3d}/{total_n:3d}) | angle={deg:+6.1f} deg | {dt_f:.2f}s/frame | ETA {eta:.1f}s")

    print(f"Finished {total_n} frames in {time.perf_counter() - t_all:.2f}s -> {frames_dir}")
    if args.video:
        encode_frames_to_video(
            frames_dir=frames_dir,
            video_path=Path(args.video),
            fps=args.fps,
            crf=args.crf,
            grayscale=args.grayscale,
            ffmpeg_exe=args.ffmpeg,
        )


def main():
    args = parse_args()
    if args.encode_only:
        if not args.frames_dir or not args.video:
            sys.exit("ERROR: --encode-only requires both --frames-dir and --video.")
        encode_frames_to_video(
            frames_dir=Path(args.frames_dir),
            video_path=Path(args.video),
            fps=args.fps,
            crf=args.crf,
            grayscale=args.grayscale,
            ffmpeg_exe=args.ffmpeg,
        )
        return

    if not args.manifest:
        sys.exit("ERROR: manifest path (*_scene.json or *_rgb_scene.json) is required.")

    var, label = select_mitsuba_variant(args.backend)
    print(f"[Mitsuba {mi.__version__}] Active variant: {var} ({label})")

    meta_path = Path(args.manifest).resolve()
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    out_dir = meta_path.parent
    render_single_or_rgb(meta, args, out_dir)


if __name__ == "__main__":
    main()
