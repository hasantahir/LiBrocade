#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
#
# clo_drape_render.py: render clo's Cusick drape simulation with the
# Irawan-Marschner woven-cloth BSDF in Mitsuba 3.
#
# This tool imports clo_irawan.py, which is a port of the 'irawan' plugin of
# Mitsuba 0.5/0.6 (GNU General Public License Version 3). Because it links
# with clo_irawan.py, this file is licensed under GPL-3.0-only and is NOT
# available under LicenseRef-Commercial.
#
# This program is free software: you can redistribute it and/or modify it
# under the terms of the GNU General Public License Version 3 as published
# by the Free Software Foundation. It is distributed WITHOUT ANY WARRANTY;
# see <https://www.gnu.org/licenses/>.
"""
Render a Cusick drape mesh produced by clo's layer-6 solver (clo-drape.lua)
in Mitsuba 3 using the Irawan-Marschner woven-cloth BSDF (clo_irawan.py).

By default the scene is strictly physical within the two models:
  * geometry: exact vertex positions and triangulation from clo's Cusick
    dynamic-relaxation solver (clo-drape.lua), resting on a circular support
    pedestal of radius Rd;
  * material coordinates: inextensible (u, v) taken directly from the solver's
    warp/weft grid indices (gi, gj) scaled by grid spacing h;
  * reflectance: two-sided Irawan-Marschner BSDF ('irawan') from a .wv file;
  * projection & output: pinhole perspective camera, linear-to-sRGB encoding.

Optional presentation layers (off by default, explicitly opt-in):
  * --swatch-tex PATH   blend clo-render.lua's thread-level multi-fibre PNG
                        with the Irawan BSDF (Mitsuba's .wv format stores a
                        single uniform colour per yarn segment);
  * --closeup           macro camera framing an overhanging Cusick fold crest
                        with micro-bump relief and backlit grazing light;
  * --hairs N           scatter N procedural 3D curling wool stray fibres
                        (Mitsuba linearcurve) rooted on the solved Cusick
                        triangles and coloured from --swatch-tex;
  * --tonemap aces      apply an ACES filmic curve instead of standard sRGB
                        exposure clipping.

Usage:
    python3 clo_drape_render.py cloth-drape.lua cloth.wv -o cloth-drape.png \\
        --spp 48 --width 960 --height 600
    python3 clo_drape_render.py --self-test
"""

from __future__ import annotations

import argparse
import math
import os
import re
import struct
import sys
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image


# ---------------------------------------------------------------------------
# Parse clo-drape.lua saved state (DR.save output)
# ---------------------------------------------------------------------------
def parse_drape_lua(path: str | Path) -> dict:
    """Parse a Lua table file written by clo-drape.lua's DR.save()."""
    text = Path(path).read_text(encoding="utf-8")

    def scalar(key: str) -> float:
        m = re.search(rf"\b{key}\s*=\s*([-+0-9.eE]+)", text)
        if not m:
            raise ValueError(f"missing scalar '{key}' in {path}")
        return float(m.group(1))

    def array(key: str) -> np.ndarray:
        m = re.search(rf"\b{key}\s*=\s*\{{([^}}]*)\}}", text, re.S)
        if not m:
            raise ValueError(f"missing array '{key}' in {path}")
        vals = [float(v) for v in m.group(1).split(",") if v.strip()]
        return np.asarray(vals, dtype=np.float64)

    data = {
        "R": scalar("R"),
        "Rd": scalar("Rd"),
        "h": scalar("h"),
        "N": int(round(scalar("N"))),
        "dc": scalar("dc"),
        "folds": int(round(scalar("folds"))),
        "Bw": scalar("Bw"),
        "Bf": scalar("Bf"),
        "n": int(round(scalar("n"))),
        "x": array("x"),
        "y": array("y"),
        "z": array("z"),
        "gi": array("gi").astype(np.int64),
        "gj": array("gj").astype(np.int64),
    }
    if len(data["x"]) != data["n"]:
        raise ValueError(f"vertex count mismatch in {path}: n={data['n']}, len(x)={len(data['x'])}")
    return data


def build_cusick_mesh(drape: dict, scale: float = 100.0, clip_circle: bool = True):
    """Build triangle mesh arrays (positions, normals, uvs, faces) directly
    from clo's Cusick drape solution. Positions are scaled from metres to
    centimetres by default (scale=100).

    When clip_circle is True (and N >= 6), boundary triangles of the Cartesian
    solver grid are trimmed linearly to the circle r_rest = R - 0.85*h so the
    rendered specimen has a circular hem without altering any interior vertex.
    """
    n = drape["n"]
    x = drape["x"] * scale
    y = drape["y"] * scale
    z = drape["z"] * scale
    gi = drape["gi"]
    gj = drape["gj"]
    R = drape["R"]
    h = drape["h"]
    N = drape["N"]

    pos_list = list(np.stack([x, y, z], axis=1))
    u = (gi.astype(np.float64) * h + R) / (2.0 * R)
    v = (gj.astype(np.float64) * h + R) / (2.0 * R)
    uv_list = list(np.stack([u, v], axis=1))
    r_rest = np.sqrt((gi.astype(np.float64) * h) ** 2 + (gj.astype(np.float64) * h) ** 2)

    grid: dict[tuple[int, int], int] = {}
    for idx in range(n):
        grid[(int(gi[idx]), int(gj[idx]))] = idx

    raw_faces: list[tuple[int, int, int]] = []
    for j in range(-N, N):
        for i in range(-N, N):
            a = grid.get((i, j))
            b = grid.get((i + 1, j))
            c = grid.get((i + 1, j + 1))
            d = grid.get((i, j + 1))
            if a is not None and b is not None and c is not None:
                raw_faces.append((a, b, c))
            if a is not None and c is not None and d is not None:
                raw_faces.append((a, c, d))
            if a is not None and b is not None and d is not None and c is None:
                raw_faces.append((a, b, d))
            if b is not None and c is not None and d is not None and a is None:
                raw_faces.append((b, c, d))

    if clip_circle and N >= 6:
        r_trim = R - 0.85 * h
        edge_cache: dict[tuple[int, int], int] = {}

        def clip_edge(i0: int, i1: int) -> int:
            key = (i0, i1) if i0 < i1 else (i1, i0)
            if key in edge_cache:
                return edge_cache[key]
            r0, r1 = float(r_rest[i0]), float(r_rest[i1])
            t = (r_trim - r0) / (r1 - r0) if abs(r1 - r0) > 1e-12 else 0.5
            t = float(np.clip(t, 0.0, 1.0))
            p_new = pos_list[i0] * (1.0 - t) + pos_list[i1] * t
            uv_new = uv_list[i0] * (1.0 - t) + uv_list[i1] * t
            nid = len(pos_list)
            pos_list.append(p_new)
            uv_list.append(uv_new)
            edge_cache[key] = nid
            return nid

        faces_list: list[tuple[int, int, int]] = []
        for a, b, c in raw_faces:
            ina = r_rest[a] <= r_trim
            inb = r_rest[b] <= r_trim
            inc = r_rest[c] <= r_trim
            cnt = int(ina) + int(inb) + int(inc)
            if cnt == 3:
                faces_list.append((a, b, c))
            elif cnt == 0:
                continue
            elif cnt == 1:
                # Rotate so the single inside vertex is first
                if inb:
                    a, b, c = b, c, a
                elif inc:
                    a, b, c = c, a, b
                ab = clip_edge(a, b)
                ac = clip_edge(a, c)
                faces_list.append((a, ab, ac))
            else:
                # Rotate so the single outside vertex is last
                if not ina:
                    a, b, c = b, c, a
                elif not inb:
                    a, b, c = c, a, b
                ac = clip_edge(a, c)
                bc = clip_edge(b, c)
                faces_list.append((a, b, bc))
                faces_list.append((a, bc, ac))
    else:
        faces_list = raw_faces

    pos = np.asarray(pos_list, dtype=np.float64)
    uvs = np.asarray(uv_list, dtype=np.float64)
    faces = np.asarray(faces_list, dtype=np.int32)

    # Smooth area-weighted vertex normals
    v0 = pos[faces[:, 0]]
    v1 = pos[faces[:, 1]]
    v2 = pos[faces[:, 2]]
    fn = np.cross(v1 - v0, v2 - v0)
    normals = np.zeros_like(pos)
    np.add.at(normals, faces[:, 0], fn)
    np.add.at(normals, faces[:, 1], fn)
    np.add.at(normals, faces[:, 2], fn)
    nlen = np.linalg.norm(normals, axis=1, keepdims=True)
    normals = np.where(nlen > 1e-12, normals / np.maximum(nlen, 1e-12), np.array([0.0, 0.0, 1.0]))

    return pos, normals, uvs, faces


def write_mesh_ply(path: Path, pos: np.ndarray, normals: np.ndarray, uvs: np.ndarray, faces: np.ndarray):
    """Write a binary little-endian PLY mesh with positions, normals, and UVs."""
    nverts = pos.shape[0]
    nfaces = faces.shape[0]
    verts = np.empty(
        nverts,
        dtype=[
            ("x", "<f4"), ("y", "<f4"), ("z", "<f4"),
            ("nx", "<f4"), ("ny", "<f4"), ("nz", "<f4"),
            ("u", "<f4"), ("v", "<f4"),
        ],
    )
    verts["x"] = pos[:, 0]
    verts["y"] = pos[:, 1]
    verts["z"] = pos[:, 2]
    verts["nx"] = normals[:, 0]
    verts["ny"] = normals[:, 1]
    verts["nz"] = normals[:, 2]
    verts["u"] = uvs[:, 0]
    verts["v"] = uvs[:, 1]

    fbuf = bytearray(nfaces * 13)
    for idx, (a, b, c) in enumerate(faces):
        struct.pack_into("<Biii", fbuf, idx * 13, 3, int(a), int(b), int(c))

    header = (
        "ply\n"
        "format binary_little_endian 1.0\n"
        f"element vertex {nverts}\n"
        "property float x\n"
        "property float y\n"
        "property float z\n"
        "property float nx\n"
        "property float ny\n"
        "property float nz\n"
        "property float u\n"
        "property float v\n"
        f"element face {nfaces}\n"
        "property list uchar int vertex_indices\n"
        "end_header\n"
    ).encode("ascii")

    with open(path, "wb") as fp:
        fp.write(header)
        fp.write(verts.tobytes())
        fp.write(fbuf)


# ---------------------------------------------------------------------------
# Tone mapping / sRGB output
# ---------------------------------------------------------------------------
def linear_to_srgb_img(img: np.ndarray, exposure: float = 1.0, tonemap: str = "srgb") -> np.ndarray:
    x = np.maximum(img * exposure, 0.0)
    if tonemap == "aces":
        x = (x * (2.51 * x + 0.03)) / (x * (2.43 * x + 0.59) + 0.14)
    x = np.clip(x, 0.0, 1.0)
    srgb = np.where(x <= 0.0031308, 12.92 * x, 1.055 * np.power(x, 1.0 / 2.4) - 0.055)
    return np.clip(np.round(srgb * 255.0), 0, 255).astype(np.uint8)


def _auto_repeat(wv_path: Path, specimen_cm: float) -> tuple[float, float]:
    """Infer repeatU, repeatV across the specimen diameter from the .wv file."""
    text = wv_path.read_text(encoding="utf-8", errors="ignore")
    m = re.search(r"tile\s+([\d.]+)\s+([\d.]+)\s+mm", text)
    if m:
        tile_w_cm = float(m.group(1)) / 10.0
        tile_h_cm = float(m.group(2)) / 10.0
        return max(1.0, specimen_cm / tile_w_cm), max(1.0, specimen_cm / tile_h_cm)
    return max(1.0, specimen_cm / 2.4), max(1.0, specimen_cm / 2.4)


def _make_bump_map(swatch_path: Path, out_path: Path):
    """Derive a subtle micro-relief luminance bump map from clo-render.lua's swatch PNG."""
    im = np.asarray(Image.open(swatch_path).convert("RGB"), dtype=np.float64) / 255.0
    lum = 0.2126 * im[..., 0] + 0.7152 * im[..., 1] + 0.0722 * im[..., 2]
    # Normalise contrast gently so yarn crowns and fibre locks catch grazing light
    lo, hi = np.percentile(lum, 5), np.percentile(lum, 95)
    norm = np.clip((lum - lo) / max(hi - lo, 1e-4), 0.0, 1.0)
    Image.fromarray(np.round(norm * 255.0).astype(np.uint8), mode="L").save(out_path)


def _generate_cusick_hairs(
    tdir: Path,
    pos: np.ndarray,
    normals: np.ndarray,
    uvs: np.ndarray,
    faces: np.ndarray,
    *,
    n_hairs: int,
    swatch_tex: Path | None,
    tex_rep: float,
    focus_center: np.ndarray,
    focus_radius: float,
    seed: int = 17,
) -> list[tuple[Path, list[float]]]:
    """Generate procedural 3D curling wool stray fibres (Mitsuba linearcurve)
    rooted directly on the solved Cusick mesh triangles within focus_radius of
    focus_center, coloured from swatch_tex at each hair's exact material (u, v)."""
    rng = np.random.default_rng(seed)

    # Filter faces near the macro close-up region
    v0 = pos[faces[:, 0]]
    v1 = pos[faces[:, 1]]
    v2 = pos[faces[:, 2]]
    centroids = (v0 + v1 + v2) / 3.0
    dists = np.linalg.norm(centroids - focus_center[None, :], axis=1)
    mask = dists <= focus_radius
    if np.count_nonzero(mask) < 20:
        mask = np.ones(faces.shape[0], dtype=bool)
    f_sub = faces[mask]
    p0, p1, p2 = pos[f_sub[:, 0]], pos[f_sub[:, 1]], pos[f_sub[:, 2]]
    n0, n1, n2 = normals[f_sub[:, 0]], normals[f_sub[:, 1]], normals[f_sub[:, 2]]
    uv0, uv1, uv2 = uvs[f_sub[:, 0]], uvs[f_sub[:, 1]], uvs[f_sub[:, 2]]

    areas = 0.5 * np.linalg.norm(np.cross(p1 - p0, p2 - p0), axis=1)
    probs = areas / max(float(areas.sum()), 1e-12)
    tri_idx = rng.choice(f_sub.shape[0], size=n_hairs, p=probs)

    # Uniform barycentric coordinates
    r1 = np.sqrt(rng.uniform(0.0, 1.0, size=n_hairs))
    r2 = rng.uniform(0.0, 1.0, size=n_hairs)
    w0 = 1.0 - r1
    w1 = r1 * (1.0 - r2)
    w2 = r1 * r2

    roots = w0[:, None] * p0[tri_idx] + w1[:, None] * p1[tri_idx] + w2[:, None] * p2[tri_idx]
    ns = w0[:, None] * n0[tri_idx] + w1[:, None] * n1[tri_idx] + w2[:, None] * n2[tri_idx]
    ns /= np.maximum(np.linalg.norm(ns, axis=1, keepdims=True), 1e-12)
    h_uvs = w0[:, None] * uv0[tri_idx] + w1[:, None] * uv1[tri_idx] + w2[:, None] * uv2[tri_idx]

    # Build orthonormal tangent frame (t1, t2) at each root
    up = np.where(np.abs(ns[:, 2:3]) < 0.9, np.array([[0.0, 0.0, 1.0]]), np.array([[1.0, 0.0, 0.0]]))
    t1 = np.cross(up, ns)
    t1 /= np.maximum(np.linalg.norm(t1, axis=1, keepdims=True), 1e-12)
    t2 = np.cross(ns, t1)

    # Sample hair colours from the high-res thread-level swatch texture at exact (u, v)
    if swatch_tex is not None and swatch_tex.exists():
        tex_img = np.asarray(Image.open(swatch_tex).convert("RGB"), dtype=np.float64) / 255.0
        th, tw, _ = tex_img.shape
        su = (h_uvs[:, 0] * tex_rep) % 1.0
        sv = (1.0 - (h_uvs[:, 1] * tex_rep) % 1.0) % 1.0
        px = np.clip((su * tw).astype(np.int32), 0, tw - 1)
        py = np.clip((sv * th).astype(np.int32), 0, th - 1)
        srgb_cols = tex_img[py, px]
        # Convert to linear sRGB and quantise into 8 representative colour buckets
        lin_cols = np.where(srgb_cols <= 0.04045, srgb_cols / 12.92, np.power((srgb_cols + 0.055) / 1.055, 2.4))
        # Deterministic 8-cluster k-means in linear RGB (fast, < 0.05 s)
        n_buckets = 8
        c_idx = rng.choice(n_hairs, size=n_buckets, replace=False)
        centers = lin_cols[c_idx].copy()
        for _ in range(10):
            d2 = np.sum((lin_cols[:, None, :] - centers[None, :, :]) ** 2, axis=2)
            buckets = np.argmin(d2, axis=1)
            for b in range(n_buckets):
                bm = buckets == b
                if np.any(bm):
                    centers[b] = lin_cols[bm].mean(axis=0)
    else:
        n_buckets = 1
        buckets = np.zeros(n_hairs, dtype=np.int32)
        centers = np.array([[0.32, 0.30, 0.27]])

    # Fine, realistic wool stray fibres (~25-45 um radius, smooth 7-point curves)
    # so the underlying twill yarns and twisted fibre locks remain crisply visible.
    phi = rng.uniform(0.0, 2.0 * math.pi, size=n_hairs)
    tilt = rng.uniform(0.90, 1.42, size=n_hairs)   # tangential grazing wisps
    length = rng.uniform(0.14, 0.34, size=n_hairs)
    r_base = rng.uniform(0.0024, 0.0042, size=n_hairs)
    crimp_amp = rng.uniform(0.015, 0.042, size=n_hairs)
    crimp_ph = rng.uniform(0.0, 2.0 * math.pi, size=n_hairs)
    curl = rng.uniform(-0.07, 0.07, size=n_hairs)

    dir_t = np.cos(phi)[:, None] * t1 + np.sin(phi)[:, None] * t2
    dir_p = -np.sin(phi)[:, None] * t1 + np.cos(phi)[:, None] * t2
    dir_h = np.cos(tilt)[:, None] * ns + np.sin(tilt)[:, None] * dir_t

    ts = np.linspace(0.0, 1.0, 7)
    rad_scale = np.array([1.0, 0.95, 0.86, 0.74, 0.58, 0.40, 0.20])

    outputs: list[tuple[Path, list[float]]] = []
    for b in range(n_buckets):
        idxs = np.where(buckets == b)[0]
        if idxs.size == 0:
            continue
        cpath = tdir / f"hairs_{b}.txt"
        lines: list[str] = []
        for i in idxs:
            rt = roots[i]
            dh = dir_h[i]
            dp = dir_p[i]
            nn = ns[i]
            L = length[i]
            rb = r_base[i]
            ca = crimp_amp[i]
            cp_ = crimp_ph[i]
            cu = curl[i]
            for s, rs in zip(ts, rad_scale):
                lat = ca * math.sin(s * 5.2 + cp_) + cu * s * s
                # droop slightly toward surface near the tip
                arch = -0.10 * L * (s * s)
                pt = rt + (s * L) * dh + lat * dp + arch * nn
                lines.append(f"{pt[0]:.5f} {pt[1]:.5f} {pt[2]:.5f} {rb * rs:.5f}\n")
            lines.append("\n")
        cpath.write_text("".join(lines), encoding="ascii")
        # Slight lift so backlit fine wool fibres glow softly like real translucent keratin
        col = np.clip(centers[b] * 1.15 + 0.015, 0.01, 0.96).tolist()
        outputs.append((cpath, col))
    return outputs


# ---------------------------------------------------------------------------
# Mitsuba 3 scene assembly & rendering
# ---------------------------------------------------------------------------
def render_cusick(
    drape_path: Path,
    wv_path: Path,
    out_path: Path,
    *,
    swatch_tex: Path | None = None,
    swatch_mm: float = 36.0,
    tex_weight: float = 0.45,
    closeup: bool = False,
    hairs: int = 0,
    width: int = 960,
    height: int = 600,
    spp: int = 96,
    elevation: float = 21.0,
    azimuth: float = 35.0,
    exposure: float = 1.05,
    tonemap: str = "srgb",
    backend: str | None = None,
):
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import mitsuba as mi
    import clo_irawan

    variant = clo_irawan.select_variant(backend or "auto")
    clo_irawan.register()

    drape = parse_drape_lua(drape_path)
    pos, normals, uvs, faces = build_cusick_mesh(drape, scale=100.0)

    R_cm = drape["R"] * 100.0
    Rd_cm = drape["Rd"] * 100.0
    spec_cm = 2.0 * R_cm
    z_min = float(pos[:, 2].min())
    z_max = float(pos[:, 2].max())
    z_mid = 0.5 * (z_min + z_max)

    # Pedestal sits cleanly beneath the fixed disc region without poking through
    # chord triangles near r = Rd.
    table_z = z_min - 2.0
    pedestal_top = -0.28

    repeat_u, repeat_v = _auto_repeat(wv_path, spec_cm)
    tex_rep = spec_cm / (swatch_mm / 10.0)

    with tempfile.TemporaryDirectory() as td:
        tdir = Path(td)
        ply_path = tdir / "cusick_cloth.ply"
        write_mesh_ply(ply_path, pos, normals, uvs, faces)

        # Pure Irawan-Marschner BSDF (two-sided so hanging fold undersides render cleanly)
        irawan_bsdf = {
            "type": "irawan",
            "filename": str(wv_path.resolve()),
            "repeatU": float(repeat_u),
            "repeatV": float(repeat_v),
        }

        if swatch_tex is not None and swatch_tex.exists() and tex_weight > 0.0:
            uv_xform = mi.ScalarTransform4f().scale([tex_rep, tex_rep, 1.0])
            diffuse_layer = {
                "type": "diffuse",
                "reflectance": {
                    "type": "bitmap",
                    "filename": str(swatch_tex.resolve()),
                    "wrap_mode": "repeat",
                    "filter_type": "bilinear",
                    "to_uv": uv_xform,
                },
            }
            blended = {
                "type": "blendbsdf",
                "weight": float(np.clip(tex_weight, 0.0, 1.0)),
                "bsdf_0": irawan_bsdf,
                "bsdf_1": diffuse_layer,
            }
            if closeup:
                bump_path = tdir / "micro_bump.png"
                _make_bump_map(swatch_tex, bump_path)
                cloth_bsdf = {
                    "type": "twosided",
                    "bsdf": {
                        "type": "bumpmap",
                        "texture": {
                            "type": "bitmap",
                            "filename": str(bump_path),
                            "raw": True,
                            "wrap_mode": "repeat",
                            "to_uv": uv_xform,
                        },
                        "scale": 0.45,
                        "bsdf": blended,
                    },
                }
            else:
                cloth_bsdf = {"type": "twosided", "bsdf": blended}
        else:
            cloth_bsdf = {"type": "twosided", "bsdf": irawan_bsdf}

        el = math.radians(elevation)
        az = math.radians(azimuth)

        if closeup:
            # Frame the front overhanging Cusick fold crest along the viewing azimuth
            ux, uy = math.cos(az), math.sin(az)
            # Find solved vertices in the front sector (r in [0.55 R, 0.92 R])
            r_xy = np.hypot(pos[:, 0], pos[:, 1])
            dot_f = (pos[:, 0] * ux + pos[:, 1] * uy) / np.maximum(r_xy, 1e-6)
            front_mask = (r_xy >= 0.52 * R_cm) & (r_xy <= 0.92 * R_cm) & (dot_f >= 0.78)
            if np.any(front_mask):
                sub = pos[front_mask]
                focus = np.array([
                    float(np.mean(sub[:, 0])),
                    float(np.mean(sub[:, 1])),
                    float(np.percentile(sub[:, 2], 55)),
                ])
            else:
                focus = np.array([0.70 * R_cm * ux, 0.70 * R_cm * uy, z_mid])
            cam_dist = spec_cm * 0.54
            cam_origin = [
                float(focus[0] + cam_dist * math.cos(el) * ux),
                float(focus[1] + cam_dist * math.cos(el) * uy),
                float(focus[2] + cam_dist * math.sin(el) + 1.4),
            ]
            cam_target = [float(focus[0] - 2.0 * ux), float(focus[1] - 2.0 * uy), float(focus[2] - 0.15)]
            fov = 22.0
            # Grazing warm key + backlit rim to separate 3D stray wool fibres along the fold crest
            perp_x, perp_y = -uy, ux
            key_pos = [float(focus[0] + 18.0 * perp_x + 8.0 * ux), float(focus[1] + 18.0 * perp_y + 8.0 * uy), float(focus[2] + 14.0)]
            rim_pos = [float(focus[0] - 24.0 * ux - 10.0 * perp_x), float(focus[1] - 24.0 * uy - 10.0 * perp_y), float(focus[2] + 9.5)]
            fill_pos = [float(focus[0] - 18.0 * perp_x + 16.0 * ux), float(focus[1] - 18.0 * perp_y + 16.0 * uy), float(focus[2] + 12.0)]
        else:
            focus = np.array([0.0, 0.0, z_mid])
            cam_dist = spec_cm * 1.34
            cam_origin = [
                cam_dist * math.cos(el) * math.cos(az),
                cam_dist * math.cos(el) * math.sin(az),
                z_mid + cam_dist * math.sin(el) + 0.6,
            ]
            cam_target = [0.0, 0.0, z_mid - 0.8]
            fov = 30.0
            key_pos = [-18.0, 32.0, 24.0]
            rim_pos = None
            fill_pos = [24.0, -34.0, 20.0]

        scene_dict = {
            "type": "scene",
            "integrator": {
                "type": "path",
                "max_depth": 6,
            },
            "sensor": {
                "type": "perspective",
                "fov": fov,
                "fov_axis": "y",
                "to_world": mi.ScalarTransform4f().look_at(
                    origin=cam_origin,
                    target=cam_target,
                    up=[0.0, 0.0, 1.0],
                ),
                "sampler": {
                    "type": "independent",
                    "sample_count": spp,
                },
                "film": {
                    "type": "hdrfilm",
                    "width": width,
                    "height": height,
                    "rfilter": {"type": "gaussian"},
                    "pixel_format": "rgb",
                },
            },
            "env": {
                "type": "constant",
                "radiance": {"type": "rgb", "value": [0.12, 0.125, 0.135] if closeup else [0.22, 0.225, 0.235]},
            },
            "key_light": {
                "type": "rectangle",
                "to_world": (
                    mi.ScalarTransform4f()
                    .look_at(origin=key_pos, target=cam_target, up=[0.0, 0.0, 1.0])
                    .scale([12.0, 10.0, 1.0] if closeup else [16.0, 14.0, 1.0])
                ),
                "emitter": {
                    "type": "area",
                    "radiance": {"type": "rgb", "value": [12.5, 11.8, 10.8] if closeup else [11.5, 11.2, 10.7]},
                },
            },
            "fill_light": {
                "type": "rectangle",
                "to_world": (
                    mi.ScalarTransform4f()
                    .look_at(origin=fill_pos, target=cam_target, up=[0.0, 0.0, 1.0])
                    .scale([16.0, 14.0, 1.0] if closeup else [18.0, 16.0, 1.0])
                ),
                "emitter": {
                    "type": "area",
                    "radiance": {"type": "rgb", "value": [2.2, 2.35, 2.6] if closeup else [2.6, 2.7, 2.9]},
                },
            },
            "bench": {
                "type": "rectangle",
                "to_world": mi.ScalarTransform4f().translate([0.0, 0.0, table_z]).scale([140.0, 140.0, 1.0]),
                "bsdf": {
                    "type": "diffuse",
                    "reflectance": {"type": "rgb", "value": [0.12, 0.115, 0.11] if closeup else [0.32, 0.305, 0.285]},
                },
            },
            "support_disc": {
                "type": "cylinder",
                "p0": [0.0, 0.0, pedestal_top - 0.55],
                "p1": [0.0, 0.0, pedestal_top],
                "radius": float(Rd_cm * 0.93),
                "bsdf": {
                    "type": "roughplastic",
                    "alpha": 0.30,
                    "diffuse_reflectance": {"type": "rgb", "value": [0.18, 0.18, 0.19]},
                },
            },
            "support_stem": {
                "type": "cylinder",
                "p0": [0.0, 0.0, table_z],
                "p1": [0.0, 0.0, pedestal_top - 0.55],
                "radius": 1.6,
                "bsdf": {
                    "type": "roughplastic",
                    "alpha": 0.35,
                    "diffuse_reflectance": {"type": "rgb", "value": [0.10, 0.10, 0.11]},
                },
            },
            "cloth": {
                "type": "ply",
                "filename": str(ply_path),
                "face_normals": False,
                "bsdf": cloth_bsdf,
            },
        }

        if rim_pos is not None:
            scene_dict["rim_light"] = {
                "type": "rectangle",
                "to_world": (
                    mi.ScalarTransform4f()
                    .look_at(origin=rim_pos, target=cam_target, up=[0.0, 0.0, 1.0])
                    .scale([14.0, 9.0, 1.0])
                ),
                "emitter": {
                    "type": "area",
                    "radiance": {"type": "rgb", "value": [16.0, 14.5, 12.0]},
                },
            }

        if hairs > 0:
            hair_sets = _generate_cusick_hairs(
                tdir,
                pos,
                normals,
                uvs,
                faces,
                n_hairs=hairs,
                swatch_tex=swatch_tex,
                tex_rep=tex_rep,
                focus_center=focus,
                focus_radius=(spec_cm * 0.36 if closeup else spec_cm * 0.65),
            )
            for b_idx, (cpath, col) in enumerate(hair_sets):
                scene_dict[f"wool_hairs_{b_idx}"] = {
                    "type": "linearcurve",
                    "filename": str(cpath),
                    "bsdf": {
                        "type": "diffuse",
                        "reflectance": {"type": "rgb", "value": col},
                    },
                }

        # parallel=False avoids a Mitsuba/Dr.Jit GIL deadlock when loading Python BSDFs
        scene = mi.load_dict(scene_dict, parallel=False)
        img = mi.render(scene, spp=spp)
        arr = np.asarray(img, dtype=np.float64)

    rgb8 = linear_to_srgb_img(arr, exposure=exposure, tonemap=tonemap)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(rgb8).save(out_path)
    return {
        "output": str(out_path),
        "variant": variant,
        "vertices": int(pos.shape[0]),
        "faces": int(faces.shape[0]),
        "drape_coefficient": drape["dc"],
        "folds": drape["folds"],
        "repeat_u": round(repeat_u, 2),
        "repeat_v": round(repeat_v, 2),
        "layered_swatch_tex": bool(swatch_tex is not None and swatch_tex.exists() and tex_weight > 0.0),
    }


def self_test() -> int:
    """Verify Lua drape parsing, mesh triangulation, and binary PLY export."""
    failures = 0

    def check(ok: bool, msg: str):
        nonlocal failures
        print(("ok    " if ok else "FAIL  ") + msg)
        if not ok:
            failures += 1

    # Synthetic 3x3 circular grid matching DR.save format
    sample = (
        "return {R=0.15,Rd=0.09,h=0.075,N=2,dc=0.55,folds=6,it=100,res=1e-5,Bw=4e-5,Bf=4e-5,n=5,\n"
        "x={0,-0.075,0.075,0,0},\n"
        "y={0,0,0,-0.075,0.075},\n"
        "z={0,-0.01,-0.01,-0.01,-0.01},\n"
        "gi={0,-1,1,0,0},\n"
        "gj={0,0,0,-1,1}}\n"
    )
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "sample-drape.lua"
        p.write_text(sample, encoding="utf-8")
        d = parse_drape_lua(p)
        check(d["n"] == 5 and abs(d["dc"] - 0.55) < 1e-9, "parses DR.save Lua table")
        pos, normals, uvs, faces = build_cusick_mesh(d, scale=100.0)
        check(pos.shape == (5, 3) and faces.shape[0] == 4, f"triangulates Cusick grid ({faces.shape[0]} faces)")
        check(np.all(np.isfinite(normals)) and np.allclose(np.linalg.norm(normals, axis=1), 1.0, atol=1e-5),
              "computes unit vertex normals")
        ply = Path(td) / "out.ply"
        write_mesh_ply(ply, pos, normals, uvs, faces)
        check(ply.exists() and ply.stat().st_size > 200, "writes binary PLY mesh")
    return failures


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description="Render clo's Cusick drape mesh with the Irawan-Marschner BSDF in Mitsuba 3 (GPL-3.0-only)."
    )
    ap.add_argument("drape", nargs="?", type=Path, help="Cusick drape .lua file written by clo-drape.lua")
    ap.add_argument("wv", nargs="?", type=Path, help="Irawan-Marschner .wv weave pattern from \\cloirawan")
    ap.add_argument("-o", "--output", type=Path, help="Output PNG path")
    ap.add_argument("--swatch-tex", type=Path, default=None,
                    help="Optional clo-render.lua PNG to blend multi-fibre heathering onto Irawan shading")
    ap.add_argument("--swatch-mm", type=float, default=36.0,
                    help="Physical width (mm) of --swatch-tex (default 36.0)")
    ap.add_argument("--tex-weight", type=float, default=0.45,
                    help="Blend weight of --swatch-tex vs Irawan BSDF (0=pure Irawan, default 0.45)")
    ap.add_argument("--closeup", action="store_true",
                    help="Macro camera framing a Cusick fold crest with bump relief and rim light")
    ap.add_argument("--hairs", type=int, default=0,
                    help="Number of procedural 3D curling wool stray fibres (linearcurve) to add")
    ap.add_argument("--width", type=int, default=960)
    ap.add_argument("--height", type=int, default=600)
    ap.add_argument("--spp", type=int, default=96)
    ap.add_argument("--elevation", type=float, default=21.0, help="Camera elevation in degrees")
    ap.add_argument("--azimuth", type=float, default=35.0, help="Camera azimuth in degrees")
    ap.add_argument("--exposure", type=float, default=1.05)
    ap.add_argument("--tonemap", choices=["srgb", "aces"], default="srgb")
    ap.add_argument("--backend", choices=["cuda", "metal", "llvm"], default=None)
    ap.add_argument("--self-test", action="store_true", help="Run self-tests and exit")
    args = ap.parse_args(argv)

    if args.self_test:
        bad = self_test()
        print("all checks passed" if bad == 0 else f"{bad} checks failed")
        return 1 if bad else 0

    if not args.drape or not args.wv or not args.output:
        ap.error("drape .lua file, .wv file and -o/--output are required (or --self-test)")

    info = render_cusick(
        args.drape,
        args.wv,
        args.output,
        swatch_tex=args.swatch_tex,
        swatch_mm=args.swatch_mm,
        tex_weight=args.tex_weight,
        closeup=args.closeup,
        hairs=args.hairs,
        width=args.width,
        height=args.height,
        spp=args.spp,
        elevation=args.elevation,
        azimuth=args.azimuth,
        exposure=args.exposure,
        tonemap=args.tonemap,
        backend=args.backend,
    )
    print(
        f"wrote {info['output']} ({args.width}x{args.height}, {args.spp} spp, "
        f"{info['vertices']} verts / {info['faces']} tris, DC={info['drape_coefficient']:.2f}, "
        f"folds={info['folds']}, layered_tex={info['layered_swatch_tex']}, {info['variant']})"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
