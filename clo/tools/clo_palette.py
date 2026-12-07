#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-or-later OR LicenseRef-Commercial
#
# clo_palette.py: CIELAB palette extractor for clo (Scottish tweed and tartan
# simulation for LuaLaTeX).
"""
Extract four woven-cloth colour roles (warp ground, weft ground, primary
accent, secondary accent / fleck) and non-overlapping spatial sample
coordinates from an image in CIELAB space, and emit JSON metadata or
ready-to-compile clo LaTeX declarations.

Usage:
    python3 clo_palette.py image.jpg --name moor --palette hebridean \\
        --weave windowpane --dispersion 0.70 -o moor-palette.json
    python3 clo_palette.py --self-test
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

import numpy as np
from PIL import Image


# ---------------------------------------------------------------------------
# Colour-space conversions (sRGB <-> linear <-> CIELAB D65)
# ---------------------------------------------------------------------------
def srgb_to_linear(c: np.ndarray) -> np.ndarray:
    return np.where(c <= 0.04045, c / 12.92, np.power(np.clip((c + 0.055) / 1.055, 0.0, 1.0), 2.4))


def linear_to_srgb(c: np.ndarray) -> np.ndarray:
    c = np.clip(c, 0.0, 1.0)
    return np.where(c <= 0.0031308, 12.92 * c, 1.055 * np.power(c, 1.0 / 2.4) - 0.055)


def linear_to_lab(rgb: np.ndarray) -> np.ndarray:
    """Convert (..., 3) linear sRGB to CIE L*a*b* (D65)."""
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    X = (0.4124564 * r + 0.3575761 * g + 0.1804375 * b) / 0.95047
    Y = (0.2126729 * r + 0.7151522 * g + 0.0721750 * b) / 1.00000
    Z = (0.0193339 * r + 0.1191920 * g + 0.9503041 * b) / 1.08883

    def f(t):
        return np.where(t > 0.008856, np.cbrt(np.maximum(t, 0.0)), 7.787 * t + 16.0 / 116.0)

    fx, fy, fz = f(X), f(Y), f(Z)
    L = 116.0 * fy - 16.0
    a = 500.0 * (fx - fy)
    bb = 200.0 * (fy - fz)
    return np.stack([L, a, bb], axis=-1)


def lab_to_linear(lab: np.ndarray) -> np.ndarray:
    """Convert (..., 3) CIE L*a*b* (D65) back to linear sRGB."""
    L, a, b = lab[..., 0], lab[..., 1], lab[..., 2]
    fy = (L + 16.0) / 116.0
    fx = fy + a / 500.0
    fz = fy - b / 200.0

    def finv(t):
        return np.where(t > 0.206893, t ** 3, (t - 16.0 / 116.0) / 7.787)

    X = 0.95047 * finv(fx)
    Y = 1.00000 * finv(fy)
    Z = 1.08883 * finv(fz)
    r = 3.2404542 * X - 1.5371385 * Y - 0.4985314 * Z
    g = -0.9692660 * X + 1.8760108 * Y + 0.0415560 * Z
    bl = 0.0556434 * X - 0.2040259 * Y + 1.0572252 * Z
    return np.clip(np.stack([r, g, bl], axis=-1), 0.0, 1.0)


def linear_to_hex(rgb: np.ndarray) -> str:
    s = np.round(linear_to_srgb(rgb) * 255.0).astype(int)
    return f"{s[0]:02X}{s[1]:02X}{s[2]:02X}"


# ---------------------------------------------------------------------------
# Deterministic k-means++ in CIELAB
# ---------------------------------------------------------------------------
def kmeans_lab(pts: np.ndarray, k: int = 10, iters: int = 28, seed: int = 42):
    rng = np.random.default_rng(seed)
    n = pts.shape[0]
    centers = np.empty((k, 3), dtype=np.float64)
    order = np.argsort(pts[:, 0])
    centers[0] = pts[order[n // 2]]
    d2 = np.sum((pts - centers[0]) ** 2, axis=1)
    for c in range(1, k):
        s = float(d2.sum())
        if s <= 1e-12:
            idx = int(rng.integers(0, n))
        else:
            probs = d2 / s
            idx = int(rng.choice(n, p=probs))
        centers[c] = pts[idx]
        d2 = np.minimum(d2, np.sum((pts - centers[c]) ** 2, axis=1))
    labels = np.zeros(n, dtype=np.int32)
    for _ in range(iters):
        dists = np.sum((pts[:, None, :] - centers[None, :, :]) ** 2, axis=2)
        new_labels = np.argmin(dists, axis=1)
        if np.array_equal(new_labels, labels):
            break
        labels = new_labels
        for c in range(k):
            mask = labels == c
            if np.any(mask):
                centers[c] = pts[mask].mean(axis=0)
    counts = np.bincount(labels, minlength=k).astype(np.float64)
    return centers, labels, counts / counts.sum()


def _best_anchor(lab_img: np.ndarray, target_lab: np.ndarray, existing: list[tuple[float, float]]) -> tuple[float, float]:
    """Find a spatially separated (u, v) coordinate in [0.08, 0.92]^2 whose
    5x5 neighbourhood closely matches target_lab."""
    H, W, _ = lab_img.shape
    pad = np.pad(lab_img, ((2, 2), (2, 2), (0, 0)), mode="edge")
    smooth = sum(
        pad[dy:dy + H, dx:dx + W]
        for dy in range(5) for dx in range(5)
    ) / 25.0
    d_lab = np.sqrt(np.sum((smooth - target_lab[None, None, :]) ** 2, axis=-1))

    y0, y1 = max(1, int(0.08 * H)), min(H - 1, int(0.92 * H))
    x0, x1 = max(1, int(0.08 * W)), min(W - 1, int(0.92 * W))
    sub = d_lab[y0:y1, x0:x1].copy()

    ys = (np.arange(y0, y1) + 0.5) / H
    xs = (np.arange(x0, x1) + 0.5) / W
    uu, vv = np.meshgrid(xs, 1.0 - ys)  # v=0 bottom, v=1 top (TikZ convention)
    for eu, ev in existing:
        dist_uv = np.sqrt((uu - eu) ** 2 + (vv - ev) ** 2)
        sub += 28.0 * np.exp(-((dist_uv / 0.14) ** 2))

    iy, ix = np.unravel_index(np.argmin(sub), sub.shape)
    return round(float(xs[ix]), 3), round(float(1.0 - ys[iy]), 3)


# ---------------------------------------------------------------------------
# Role extraction: image -> warp, weft, accent1, accent2
# ---------------------------------------------------------------------------
def _hue_sep(lab_a: np.ndarray, lab_b: np.ndarray, scale_deg: float = 28.0) -> float:
    """Return a [0.15, 1.0] diversity factor penalising near-duplicate hues
    when both colours are chromatic (C* > 12)."""
    ca = math.hypot(float(lab_a[1]), float(lab_a[2]))
    cb = math.hypot(float(lab_b[1]), float(lab_b[2]))
    if ca < 12.0 or cb < 12.0:
        return 1.0
    ha = math.degrees(math.atan2(float(lab_a[2]), float(lab_a[1])))
    hb = math.degrees(math.atan2(float(lab_b[2]), float(lab_b[1])))
    dh = abs((ha - hb + 180.0) % 360.0 - 180.0)
    return 0.15 + 0.85 * (1.0 - math.exp(-((dh / scale_deg) ** 2)))


def analyse_image(image_path: str | Path, k: int = 14, seed: int = 42, n_roles: int = 4) -> dict:
    img = Image.open(image_path).convert("RGB")
    orig_w, orig_h = img.size
    work_w = 160
    work_h = max(60, int(round(orig_h * work_w / orig_w)))
    small = img.resize((work_w, work_h), Image.Resampling.LANCZOS)
    srgb = np.asarray(small, dtype=np.float64) / 255.0
    lin = srgb_to_linear(srgb)
    lab_img = linear_to_lab(lin)
    pts = lab_img.reshape(-1, 3)

    centers, labels, areas = kmeans_lab(pts, k=k, seed=seed)
    chromas = np.sqrt(centers[:, 1] ** 2 + centers[:, 2] ** 2)
    lums = centers[:, 0]

    # Mean vertical position of each cluster (0 = top of frame, 1 = bottom)
    yy = np.repeat(np.linspace(0.0, 1.0, work_h), work_w)
    mean_y = np.array([float(yy[labels == i].mean()) if np.any(labels == i) else 0.5 for i in range(k)])

    # Down-weight pale overcast sky (L > 76, low chroma), upper bright sky bands,
    # and near-black shadows (L < 10) when selecting the primary woven ground
    def ground_score(i: int) -> float:
        L, C, A = lums[i], chromas[i], areas[i]
        if L > 76.0 and C < 18.0:
            return A * 0.04
        if L < 10.0:
            return A * 0.10
        sky_w = 0.25 if (L > 58.0 and mean_y[i] < 0.30) else 1.0
        lum_w = math.exp(-0.5 * ((L - 40.0) / 22.0) ** 2)
        chroma_w = 1.0 + 0.022 * min(C, 45.0)
        return float(A * sky_w * (0.25 + 0.75 * lum_w) * chroma_w)

    warp_idx = max(range(k), key=ground_score)

    def weft_score(i: int) -> float:
        if i == warp_idx:
            return -1.0
        L, C, A = lums[i], chromas[i], areas[i]
        if L > 78.0 and C < 14.0:
            return A * 0.08
        if L < 10.0:
            return A * 0.10
        sky_w = 0.40 if (L > 58.0 and mean_y[i] < 0.30) else 1.0
        de = float(np.linalg.norm(centers[i] - centers[warp_idx]))
        contrast_w = 1.0 - math.exp(-((de / 14.0) ** 2))
        if de > 62.0:
            contrast_w *= 0.72
        h_div = _hue_sep(centers[i], centers[warp_idx], scale_deg=35.0)
        lum_w = 0.35 + 0.65 * math.exp(-0.5 * ((L - 48.0) / 24.0) ** 2)
        return float((A ** 0.65) * sky_w * contrast_w * h_div * lum_w * (1.0 + 0.022 * min(C, 50.0)))

    weft_idx = max(range(k), key=weft_score)

    def accent1_score(i: int) -> float:
        if i in (warp_idx, weft_idx):
            return -1.0
        C, A, L = chromas[i], areas[i], lums[i]
        if A < 0.004 or L < 14.0 or L > 89.0:
            return -1.0
        sky_w = 0.30 if (L > 58.0 and mean_y[i] < 0.30) else 1.0
        de_min = min(
            float(np.linalg.norm(centers[i] - centers[warp_idx])),
            float(np.linalg.norm(centers[i] - centers[weft_idx])),
        )
        sep = 1.0 - math.exp(-((de_min / 16.0) ** 2))
        h_div = min(
            _hue_sep(centers[i], centers[warp_idx], scale_deg=32.0),
            _hue_sep(centers[i], centers[weft_idx], scale_deg=32.0),
        )
        return float((C ** 1.45) * (A ** 0.20) * sky_w * sep * h_div)

    acc1_idx = max(range(k), key=accent1_score)

    def accent2_score(i: int) -> float:
        if i in (warp_idx, weft_idx, acc1_idx):
            return -1.0
        C, A, L = chromas[i], areas[i], lums[i]
        if A < 0.004 or L < 14.0 or L > 91.0:
            return -1.0
        sky_w = 0.35 if (L > 58.0 and mean_y[i] < 0.30) else 1.0
        de_a1 = float(np.linalg.norm(centers[i] - centers[acc1_idx]))
        de_g = min(
            float(np.linalg.norm(centers[i] - centers[warp_idx])),
            float(np.linalg.norm(centers[i] - centers[weft_idx])),
        )
        sep = (1.0 - math.exp(-((de_a1 / 22.0) ** 2))) * (1.0 - math.exp(-((de_g / 14.0) ** 2)))
        h_div = min(
            _hue_sep(centers[i], centers[warp_idx], scale_deg=38.0),
            _hue_sep(centers[i], centers[weft_idx], scale_deg=45.0),
            _hue_sep(centers[i], centers[acc1_idx], scale_deg=35.0),
        )
        return float(((C + 8.0) ** 1.20) * (A ** 0.35) * sky_w * sep * h_div)

    acc2_idx = max(range(k), key=accent2_score)

    chosen = [
        ("warp", "Warp ground", warp_idx),
        ("weft", "Weft ground", weft_idx),
        ("accent1", "Overcheck accent", acc1_idx),
        ("accent2", "Secondary / fleck", acc2_idx),
    ]
    if n_roles >= 5:
        used = {warp_idx, weft_idx, acc1_idx, acc2_idx}
        def light_score(i: int) -> float:
            if i in used:
                return -1.0
            L, C, A = lums[i], chromas[i], areas[i]
            if A < 0.015 or L < 60.0:
                return -1.0
            sky_w = 0.25 if mean_y[i] < 0.30 else 1.0
            de_min = min(float(np.linalg.norm(centers[i] - centers[u])) for u in used)
            sep = 1.0 - math.exp(-((de_min / 18.0) ** 2))
            return float((A ** 0.5) * (L / 80.0) * (1.0 + 0.02 * C) * sky_w * sep)
        light_idx = max(range(k), key=light_score)
        chosen.append(("light", "Light band / sand", light_idx))
    pins: list[tuple[float, float]] = []
    roles = {}
    for key, label, idx in chosen:
        mask = labels == idx
        c_pts = pts[mask]
        if key in ("accent1", "accent2") and c_pts.shape[0] >= 20:
            c_ch = np.sqrt(c_pts[:, 1] ** 2 + c_pts[:, 2] ** 2)
            thresh = np.percentile(c_ch, 65)
            rep_lab = c_pts[c_ch >= thresh].mean(axis=0)
        else:
            rep_lab = centers[idx]
        rep_lin = lab_to_linear(rep_lab)
        hex_code = linear_to_hex(rep_lin)
        u, v = _best_anchor(lab_img, rep_lab, pins)
        pins.append((u, v))
        roles[key] = {
            "role": key,
            "label": label,
            "hex": hex_code,
            "lab": [round(float(x), 2) for x in rep_lab],
            "area_pct": round(float(areas[idx] * 100.0), 1),
            "anchor_uv": [u, v],
        }

    return {
        "image": str(image_path),
        "width": orig_w,
        "height": orig_h,
        "roles": roles,
    }


def emit_tex_snippet(analysis: dict, name: str, palette: str, weave: str, dispersion: float) -> str:
    r = analysis["roles"]
    w_hex = r["warp"]["hex"]
    f_hex = r["weft"]["hex"]
    a1_hex = r["accent1"]["hex"]
    a2_hex = r["accent2"]["hex"]

    if weave == "herringbone":
        cloth_body = (
            f"  weave={{herringbone 2/2 12 broken}},\n"
            f"  warp={{1 {name}-warp}}, weft={{1 {name}-weft}},\n"
        )
    elif weave == "windowpane":
        cloth_body = (
            f"  weave={{twill 2/2 Z}},\n"
            f"  warp={{20 {name}-warp, 2 {name}-acc1}}, weft={{20 {name}-weft, 2 {name}-acc2}},\n"
        )
    elif weave == "tartan":
        cloth_body = (
            f"  weave={{twill 2/2 Z}},\n"
            f"  threadcount={{W/18 A4 W4 F14 B/2}},\n"
        )
    elif weave == "gunclub":
        cloth_body = (
            f"  weave={{twill 2/2 Z}},\n"
            f"  warp={{4 {name}-acc2, 4 {name}-warp, 4 {name}-acc2, 4 {name}-weft}},\n"
            f"  weft={{4 {name}-acc2, 4 {name}-warp, 4 {name}-acc2, 4 {name}-weft}},\n"
        )
    else:
        raise ValueError(f"unknown weave '{weave}'")

    return (
        f"% Generated by clo_palette.py from {Path(analysis['image']).name}\n"
        f"% Note: built-in fibre palettes use illustrative sRGB-upsampled spectra.\n"
        f"\\clofibrepalette[palette={palette}]\n"
        f"\\cloinvertblend[palette={palette}, dispersion={dispersion:.2f}, count=Nm 5, spinning=woollen, code=W]{{{name}-warp}}{{{w_hex}}}\n"
        f"\\cloinvertblend[palette={palette}, dispersion={dispersion:.2f}, count=Nm 5, spinning=woollen, code=F]{{{name}-weft}}{{{f_hex}}}\n"
        f"\\cloinvertblend[palette={palette}, dispersion={max(0.25, dispersion * 0.55):.2f}, count=Nm 5, spinning=woollen, code=A]{{{name}-acc1}}{{{a1_hex}}}\n"
        f"\\cloinvertblend[palette={palette}, dispersion={max(0.25, dispersion * 0.55):.2f}, count=Nm 5, spinning=woollen, code=B]{{{name}-acc2}}{{{a2_hex}}}\n"
        f"\\clocloth{{{name}}}{{\n"
        f"{cloth_body}"
        f"  epc=8.5, ppc=8.5, loom=hattersley, finishing=waulking}}\n"
    )


def self_test() -> int:
    """Test colour-space round-trip and synthetic landscape role extraction."""
    import tempfile
    failures = 0

    def check(ok: bool, msg: str):
        nonlocal failures
        print(("ok    " if ok else "FAIL  ") + msg)
        if not ok:
            failures += 1

    rng = np.random.default_rng(7)
    lin = rng.uniform(0.02, 0.95, size=(100, 3))
    back = lab_to_linear(linear_to_lab(lin))
    check(float(np.max(np.abs(lin - back))) < 1e-5, "linear sRGB <-> CIELAB round-trip < 1e-5")

    H, W = 120, 160
    img = np.zeros((H, W, 3), dtype=np.uint8)
    img[:, :] = (78, 86, 52)             # olive ground
    img[0:48, 60:160] = (54, 72, 88)     # slate secondary
    img[75:110, 15:65] = (146, 58, 120)  # purple accent
    img[75:110, 95:145] = (218, 166, 32) # gold accent
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "synth_landscape.png"
        Image.fromarray(img).save(p)
        res = analyse_image(p, k=6)
        r = res["roles"]
        w_lab = np.array(r["warp"]["lab"])
        f_lab = np.array(r["weft"]["lab"])
        a1_lab = np.array(r["accent1"]["lab"])
        a2_lab = np.array(r["accent2"]["lab"])
        check(float(np.linalg.norm(w_lab - f_lab)) > 12.0,
              f"warp and weft roles separate cleanly (dE={np.linalg.norm(w_lab - f_lab):.1f})")
        acc_chromas = sorted([math.hypot(a1_lab[1], a1_lab[2]), math.hypot(a2_lab[1], a2_lab[2])])
        check(acc_chromas[0] > 30.0 and acc_chromas[1] > 45.0,
              f"both chromatic accents extracted (C*={acc_chromas[0]:.1f}, {acc_chromas[1]:.1f})")
        tex = emit_tex_snippet(res, "moor", "hebridean", "windowpane", 0.70)
        check("\\cloinvertblend" in tex and "\\clocloth{moor}" in tex, "emits valid clo LaTeX snippet")
    return failures


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="CIELAB palette extractor for clo.")
    ap.add_argument("image", nargs="?", help="Input image (.jpg, .png)")
    ap.add_argument("--name", default="tweed", help="Cloth / yarn prefix name")
    ap.add_argument("--palette", default="hebridean", choices=["hebridean", "natural", "studio"])
    ap.add_argument("--weave", default="windowpane", choices=["herringbone", "windowpane", "gunclub", "tartan"])
    ap.add_argument("--dispersion", type=float, default=0.70, help="Inter-fibre colour dispersion weight (0..1)")
    ap.add_argument("--clusters", type=int, default=14, help="CIELAB k-means clusters")
    ap.add_argument("--roles", type=int, default=4, choices=[4, 5], help="Number of colour roles to extract (4 or 5)")
    ap.add_argument("-o", "--json-out", help="Write analysis JSON to file")
    ap.add_argument("--tex-out", help="Write clo LaTeX definitions snippet to file")
    ap.add_argument("--self-test", action="store_true", help="Run self-tests and exit")
    args = ap.parse_args(argv)

    if args.self_test:
        bad = self_test()
        print("all checks passed" if bad == 0 else f"{bad} checks failed")
        return 1 if bad else 0

    if not args.image:
        ap.error("an input image is required (or --self-test)")

    res = analyse_image(args.image, k=args.clusters, n_roles=args.roles)
    if args.json_out:
        Path(args.json_out).write_text(json.dumps(res, indent=2) + "\n")
    else:
        print(json.dumps(res, indent=2))
    if args.tex_out:
        Path(args.tex_out).write_text(emit_tex_snippet(res, args.name, args.palette, args.weave, args.dispersion))
    return 0


if __name__ == "__main__":
    sys.exit(main())
