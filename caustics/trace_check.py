#!/usr/bin/env python3
"""
trace_check.py: preview a caustic lens without Blender.

Reads the *_scene.json manifest and the *_lens.stl written by caustic_forge.py,
rebuilds the exit surface z = h(x, y) from the STL, and traces rays by
geometric optics: from a point source at z = -source_mm, through the flat
entrance face at z = 0 and the freeform exit face, to the screen at
z = +screen_mm. The irradiance on the screen is accumulated in a histogram.
With --color each ray carries the colour of the OTM colour mask where it
enters the lens, which previews the --color mode of setup_blender_scene.py.

This is a numerical check of the lens geometry (no dispersion, no Fresnel
losses, no finite source size), not a substitute for a LuxCore render.

Example:
  python3 trace_check.py build/li_diamond_scene.json --rays 4000000 --color
"""

import argparse
import json
import struct
from pathlib import Path

import numpy as np
from PIL import Image
from scipy.interpolate import griddata
from scipy.ndimage import map_coordinates


def read_stl(path: Path) -> np.ndarray:
    with open(path, "rb") as fp:
        fp.read(80)
        n = struct.unpack("<I", fp.read(4))[0]
        dt = np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")])
        tris = np.frombuffer(fp.read(n * dt.itemsize), dtype=dt, count=n)
    return tris["v"].astype(np.float64)


def exit_surface(tris: np.ndarray, span_mm: float, grid: int):
    """Height grid of the upper (exit) surface inside the optical exit aperture."""
    v = tris.reshape(-1, 3)
    top = v[v[:, 2] > 0.5]                       # exclude the flat base at z = 0
    keep = np.hypot(top[:, 0], top[:, 1]) <= 0.5 * span_mm + 1.0
    pts = np.unique(np.round(top[keep], 6), axis=0)
    axis = ((np.arange(grid) + 0.5) / grid - 0.5) * span_mm
    X, Y = np.meshgrid(axis, axis, indexing="xy")
    h = griddata(pts[:, :2], pts[:, 2], (X, Y), method="linear")
    h = np.where(np.isnan(h), np.nanmedian(h), h)
    return h, axis


def trace(meta: dict, h: np.ndarray, axis: np.ndarray, n_rays: int, img_res: int,
          mask: np.ndarray | None, pinhole_mm: float = 0.0, seed: int = 1):
    rng = np.random.default_rng(seed)
    ca, zs, D, n_ior = meta["clear_ap_mm"], meta["source_mm"], meta["screen_mm"], meta["ior"]
    proj = meta["proj_mm"]
    # entry points uniform over the clear aperture (a uniform beam)
    r = 0.5 * ca * np.sqrt(rng.random(n_rays))
    t = 2.0 * np.pi * rng.random(n_rays)
    x0, y0 = r * np.cos(t), r * np.sin(t)
    # incident direction from point or finite circular pinhole source, refracted at the flat face
    if pinhole_mm > 0.0:
        rp = 0.5 * pinhole_mm * np.sqrt(rng.random(n_rays))
        tp = 2.0 * np.pi * rng.random(n_rays)
        xs, ys = rp * np.cos(tp), rp * np.sin(tp)
    else:
        xs = np.zeros(n_rays)
        ys = np.zeros(n_rays)
    d = np.stack([x0 - xs, y0 - ys, np.full(n_rays, zs)], axis=1)
    d /= np.linalg.norm(d, axis=1, keepdims=True)
    din = d.copy()
    din[:, :2] /= n_ior
    din[:, 2] = np.sqrt(np.clip(1.0 - din[:, 0] ** 2 - din[:, 1] ** 2, 1e-9, 1.0))
    # gradient of h for the surface normal
    step = axis[1] - axis[0]
    gy, gx = np.gradient(h, step)
    to_idx = lambda q: (q - axis[0]) / step
    # intersect the exit surface: fixed-point iteration on z = h(x, y)
    z = np.full(n_rays, float(np.median(h)))
    for _ in range(8):
        xe, ye = x0 + z * din[:, 0] / din[:, 2], y0 + z * din[:, 1] / din[:, 2]
        coords = np.vstack([to_idx(ye), to_idx(xe)])
        z = map_coordinates(h, coords, order=3, mode="nearest")
    coords = np.vstack([to_idx(ye), to_idx(xe)])
    hx = map_coordinates(gx, coords, order=3, mode="nearest")
    hy = map_coordinates(gy, coords, order=3, mode="nearest")
    nrm = np.stack([-hx, -hy, np.ones(n_rays)], axis=1)
    nrm /= np.linalg.norm(nrm, axis=1, keepdims=True)
    # Snell's law in vector form, glass (n) to air (1)
    eta = n_ior
    cos_i = np.sum(din * nrm, axis=1)
    k = 1.0 - eta ** 2 * (1.0 - cos_i ** 2)
    ok = k > 0.0                                   # rays lost to total internal reflection
    dout = eta * din + (np.sqrt(np.clip(k, 0.0, None)) - eta * cos_i)[:, None] * nrm
    dout /= np.linalg.norm(dout, axis=1, keepdims=True)
    s = (D - z) / dout[:, 2]
    u, v = xe + s * dout[:, 0], ye + s * dout[:, 1]
    half = 0.5 * proj * 1.1
    sel = ok & (np.abs(u) < half) & (np.abs(v) < half)
    iu = ((u[sel] + half) / (2 * half) * img_res).astype(int)
    iv = ((v[sel] + half) / (2 * half) * img_res).astype(int)
    if mask is None:
        img = np.zeros((img_res, img_res))
        np.add.at(img, (iv, iu), 1.0)
        img = img[..., None].repeat(3, axis=2)
    else:
        od = meta["outer_dia_mm"]
        mr = mask.shape[0]
        mi = np.clip(((y0[sel] / od + 0.5) * mr).astype(int), 0, mr - 1)
        mj = np.clip(((x0[sel] / od + 0.5) * mr).astype(int), 0, mr - 1)
        col = mask[mr - 1 - mi, mj]                # the mask is stored with y down
        img = np.zeros((img_res, img_res, 3))
        for c in range(3):
            np.add.at(img[..., c], (iv, iu), col[:, c])
    return img, float(np.mean(~ok))


def main():
    ap = argparse.ArgumentParser(description="Forward ray trace of a caustic_forge.py lens.")
    ap.add_argument("manifest", help="*_scene.json written by caustic_forge.py")
    ap.add_argument("--rays", type=int, default=4_000_000)
    ap.add_argument("--res", type=int, default=400, help="Screen image resolution (pixels)")
    ap.add_argument("--grid", type=int, default=512, help="Resolution of the rebuilt height grid")
    ap.add_argument("--pinhole-mm", type=float, default=0.0, help="Optional circular pinhole diameter in mm (0 = point source)")
    ap.add_argument("--color", action="store_true", help="Tint rays by the OTM colour mask")
    ap.add_argument("--out", default=None, help="Output PNG (default <stem>_trace.png)")
    args = ap.parse_args()

    mpath = Path(args.manifest).resolve()
    meta = json.loads(mpath.read_text())
    tris = read_stl(Path(meta["stl_path"]))
    span_mm = float(meta.get("exit_clear_ap_mm", meta["clear_ap_mm"]))
    h, axis = exit_surface(tris, span_mm, args.grid)
    mask = None
    if args.color:
        mask = np.asarray(Image.open(meta["colormask_path"]).convert("RGB"), dtype=np.float64) / 255.0
    img, tir = trace(meta, h, axis, args.rays, args.res, mask, pinhole_mm=args.pinhole_mm)
    img = img / max(np.percentile(img.max(axis=2), 99.5), 1e-9)
    out = Path(args.out) if args.out else mpath.with_name(f"{meta['stem']}_trace.png")
    Image.fromarray((np.clip(np.flipud(img), 0, 1) ** (1 / 2.2) * 255).astype(np.uint8)).save(out)
    print(f"Traced {args.rays:,} rays; lost to total internal reflection: {100 * tir:.2f}%; wrote {out}")


if __name__ == "__main__":
    main()
