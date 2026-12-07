#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
#
# clo_irawan.py: the Irawan-Marschner woven-cloth BSDF for Mitsuba 3.
#
# This file is a port of the 'irawan' plugin of Mitsuba 0.5/0.6
# (src/bsdfs/irawan.cpp and irawan.h, Copyright (c) 2007-2014 Wenzel Jakob
# and others; based on code by Piti Irawan, redistributed with permission),
# and of Noise::perlinNoise (src/librender/noise.cpp), to a Python BSDF for
# Mitsuba 3. Mitsuba 0.6 is licensed under the GNU General Public License
# Version 3, and so is this file. Unlike the rest of clo, this file is NOT
# available under the commercial licence.
#
# This program is free software: you can redistribute it and/or modify it
# under the terms of the GNU General Public License Version 3 as published
# by the Free Software Foundation. It is distributed WITHOUT ANY WARRANTY;
# see <https://www.gnu.org/licenses/>.
"""
The Irawan-Marschner woven-cloth BSDF for Mitsuba 3.

Mitsuba 3 has no Irawan plugin. This module registers one, named
``irawan``, with the parameters of the Mitsuba 0.6 plugin:

    <bsdf type="irawan">
        <string name="filename" value="cloth.wv"/>
        <float  name="repeatU"  value="20"/>
        <float  name="repeatV"  value="20"/>
    </bsdf>

The weave pattern file (.wv) uses the Mitsuba 0.6 grammar unchanged, so
the files written by clo's \\cloirawan, and the examples distributed with
Mitsuba 0.6, can be used as they are. Custom ``$parameters`` in a pattern
file are resolved from the plugin's properties, as in Mitsuba 0.6.

The evaluation follows irawan.cpp line by line: staple yarns (psi != 0)
and filament yarns (psi == 0), the spine radius of curvature for circular,
elliptic, parabolic and hyperbolic spines, the von Mises phase function,
the Seeliger attenuation, the highlight width, the area weighting of warp
and weft, the Perlin-noise variation of umax (``period``) and the TEA-based
intensity variation (``fineness``). Directions are sampled from a cosine-
weighted hemisphere, as in the original. The specular normalisation is
estimated by Monte Carlo at load time, as in the original, with 2^20
samples instead of 10^4; it can also be given as ``specular_normalization``.

Known differences from Mitsuba 0.6: vectorised RGB variants only (kd and
ks are linear RGB); the Monte Carlo estimate of the normalisation uses a different random
sequence, so absolute specular levels can differ by the Monte Carlo error of
the original (about 1 %).

Command line:

    python3 clo_irawan.py scene.xml -o cloth.png --spp 64 --res 768
    python3 clo_irawan.py --self-test

The backend is chosen as in caustics/render_mitsuba.py on the mitsuba
branch: CUDA, then Apple Metal, then LLVM (multi-core CPU). The plugin is
vectorised with Dr.Jit and needs one of these; the scalar variants are not
supported.
"""

from __future__ import annotations

import argparse
import math
import random
import re
import struct
import sys
from pathlib import Path

import numpy as np

try:
    import drjit as dr
    import mitsuba as mi
except ImportError as exc:  # pragma: no cover
    sys.exit("clo_irawan.py needs Mitsuba 3: python3 -m pip install mitsuba\n"
             f"({exc})")

INV_PI = 1.0 / math.pi

# Ken Perlin's reference permutation, as in Mitsuba 0.6 noise.cpp
_PERM = [
    151, 160, 137, 91, 90, 15, 131, 13, 201, 95, 96, 53, 194, 233, 7, 225, 140, 36, 103, 30, 69,
    142, 8, 99, 37, 240, 21, 10, 23, 190, 6, 148, 247, 120, 234, 75, 0, 26, 197, 62, 94, 252,
    219, 203, 117, 35, 11, 32, 57, 177, 33, 88, 237, 149, 56, 87, 174, 20, 125, 136, 171, 168,
    68, 175, 74, 165, 71, 134, 139, 48, 27, 166, 77, 146, 158, 231, 83, 111, 229, 122, 60, 211,
    133, 230, 220, 105, 92, 41, 55, 46, 245, 40, 244, 102, 143, 54, 65, 25, 63, 161, 1, 216, 80,
    73, 209, 76, 132, 187, 208, 89, 18, 169, 200, 196, 135, 130, 116, 188, 159, 86, 164, 100,
    109, 198, 173, 186, 3, 64, 52, 217, 226, 250, 124, 123, 5, 202, 38, 147, 118, 126, 255, 82,
    85, 212, 207, 206, 59, 227, 47, 16, 58, 17, 182, 189, 28, 42, 223, 183, 170, 213, 119, 248,
    152, 2, 44, 154, 163, 70, 221, 153, 101, 155, 167, 43, 172, 9, 129, 22, 39, 253, 19, 98,
    108, 110, 79, 113, 224, 232, 178, 185, 112, 104, 218, 246, 97, 228, 251, 34, 242, 193, 238,
    210, 144, 12, 191, 179, 162, 241, 81, 51, 145, 235, 249, 14, 239, 107, 49, 192, 214, 31,
    181, 199, 106, 157, 184, 84, 204, 176, 115, 121, 50, 45, 127, 4, 150, 254, 138, 236, 205,
    93, 222, 114, 67, 29, 24, 72, 243, 141, 128, 195, 78, 66, 215, 61, 156, 180]
_PERM = _PERM + _PERM

# ---------------------------------------------------------------------------
# Weave pattern files (Mitsuba 0.6 grammar)
# ---------------------------------------------------------------------------
_TOKEN = re.compile(r'"[^"]*"|\$[A-Za-z_]\w*|[A-Za-z_]\w*'
                    r'|[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?|[{}=,]')
_WEAVE_FLOATS = {"ss", "alpha", "beta", "warpArea", "weftArea", "hWidth",
                 "fineness", "period"}
_WEAVE_ANGLES = {"dWarpUmaxOverDWarp", "dWarpUmaxOverDWeft",
                 "dWeftUmaxOverDWarp", "dWeftUmaxOverDWeft"}
_YARN_FLOATS = {"kappa", "width", "length", "centerU", "centerV"}
_YARN_ANGLES = {"psi", "umax"}


def parse_weave(text: str, lookup=None) -> dict:
    """Parse a Mitsuba 0.6 weave pattern. ``lookup(name, kind)`` resolves
    ``$name`` references (kind is 'float' or 'spectrum')."""
    text = re.sub(r"/\*.*?\*/", " ", text, flags=re.S)
    toks = _TOKEN.findall(text)
    pos = 0

    def peek():
        return toks[pos] if pos < len(toks) else None

    def take(expected=None):
        nonlocal pos
        if pos >= len(toks):
            raise ValueError("unexpected end of the weave pattern")
        t = toks[pos]
        pos += 1
        if expected is not None and t != expected:
            raise ValueError(f"expected '{expected}' in the weave pattern, found '{t}'")
        return t

    def ref(t, kind):
        if lookup is None:
            raise ValueError(f"parameter {t} needs a value")
        return lookup(t[1:], kind)

    def number():
        t = take()
        return ref(t, "float") if t.startswith("$") else float(t)

    def spectrum():
        if peek() == "{":
            take("{")
            r = float(take()); take(",")
            g = float(take()); take(",")
            b = float(take()); take("}")
            return (r, g, b)
        t = take()
        if not t.startswith("$"):
            raise ValueError(f"expected a colour, found '{t}'")
        return ref(t, "spectrum")

    weave = {"name": "", "alpha": 0.0, "beta": 0.0, "ss": 0.0, "hWidth": 0.0,
             "warpArea": 0.0, "weftArea": 0.0, "tileWidth": 0, "tileHeight": 0,
             "dWarpUmaxOverDWarp": 0.0, "dWarpUmaxOverDWeft": 0.0,
             "dWeftUmaxOverDWarp": 0.0, "dWeftUmaxOverDWeft": 0.0,
             "fineness": 0.0, "period": 0.0, "pattern": [], "yarns": []}
    take("weave"); take("{")
    while True:
        key = take()
        if key == "pattern":
            take("{")
            while True:
                weave["pattern"].append(int(take()))
                if take() == "}":
                    break
        elif key == "yarn":
            y = {"type": 0, "psi": 0.0, "umax": 0.0, "kappa": 0.0, "width": 0.0,
                 "length": 0.0, "centerU": 0.0, "centerV": 0.0,
                 "kd": (0.0, 0.0, 0.0), "ks": (0.0, 0.0, 0.0)}
            take("{")
            while True:
                k = take(); take("=")
                if k == "type":
                    t = take()
                    if t not in ("warp", "weft"):
                        raise ValueError(f"unknown yarn type '{t}'")
                    y["type"] = 0 if t == "warp" else 1
                elif k in _YARN_ANGLES:
                    y[k] = math.radians(number())
                elif k in _YARN_FLOATS:
                    y[k] = number()
                elif k in ("kd", "ks"):
                    y[k] = spectrum()
                else:
                    raise ValueError(f"unknown yarn key '{k}'")
                if take() == "}":
                    break
            weave["yarns"].append(y)
        else:
            take("=")
            if key == "name":
                weave["name"] = take().strip('"')
            elif key in ("tileWidth", "tileHeight"):
                weave[key] = int(take())
            elif key in _WEAVE_ANGLES:
                weave[key] = math.radians(number())
            elif key in _WEAVE_FLOATS:
                weave[key] = number()
            else:
                raise ValueError(f"unknown weave key '{key}'")
        t = take()
        if t == "}":
            break
        if t != ",":
            raise ValueError(f"expected ',' or '}}' in the weave pattern, found '{t}'")
    if len(weave["pattern"]) != weave["tileWidth"] * weave["tileHeight"]:
        raise ValueError("the pattern does not have tileWidth x tileHeight entries")
    n = len(weave["yarns"])
    if any(p < 1 or p > n for p in weave["pattern"]):
        raise ValueError("the pattern refers to a yarn that is not listed")
    return weave


# ---------------------------------------------------------------------------
# The model, vectorised with Dr.Jit (LLVM, CUDA and Metal variants)
# ---------------------------------------------------------------------------
def _i0(b: float) -> float:
    """Modified Bessel function I0 (polynomial approximation of irawan.cpp)."""
    ab = abs(b)
    if ab <= 3.75:
        t = (ab / 3.75) ** 2
        return 1.0 + t * (3.5156229 + t * (3.0899424 + t * (1.2067492
               + t * (0.2659732 + t * (0.0360768 + t * 0.0045813)))))
    t = 3.75 / ab
    return math.exp(ab) / math.sqrt(ab) * (0.39894228 + t * (0.01328592
        + t * (0.00225319 + t * (-0.00157565 + t * (0.00916281 + t * (-0.02057706
        + t * (0.02635537 + t * (-0.01647633 + t * 0.00392377))))))))


def _seeliger(c1, c2):
    c1 = dr.maximum(c1, 0.0)
    c2 = dr.maximum(c2, 0.0)
    ok = (c1 != 0.0) & (c2 != 0.0)
    return dr.select(ok, (1.0 / (4.0 * math.pi)) * c1 * c2 / (c1 + c2), 0.0)


def _radius_of_curvature(u, umax, kappa, w, l):
    rhat = 1.0 + kappa * (1.0 + 1.0 / dr.tan(umax))
    a = 0.5 * w
    base = 0.5 * l - a * dr.sin(umax)
    # circle
    r_circle = base / dr.sin(umax)
    # ellipse
    tmax_e = dr.atan(rhat * dr.tan(umax))
    bhat_e = base / dr.sin(tmax_e)
    ahat_e = bhat_e / rhat
    t_e = dr.atan(rhat * dr.tan(u))
    r_ellipse = dr.power(bhat_e * bhat_e * dr.cos(t_e) * dr.cos(t_e)
                         + ahat_e * ahat_e * dr.sin(t_e) * dr.sin(t_e), 1.5) / (ahat_e * bhat_e)
    # hyperbola
    def atanh(x):
        return dr.log((1.0 + x) / (1.0 - x)) / 2.0
    tmax_h = -atanh(rhat * dr.tan(umax))
    bhat_h = base / dr.sinh(tmax_h)
    ahat_h = bhat_h / rhat
    t_h = -atanh(rhat * dr.tan(u))
    r_hyper = -dr.power(bhat_h * bhat_h * dr.cosh(t_h) * dr.cosh(t_h)
                        + ahat_h * ahat_h * dr.sinh(t_h) * dr.sinh(t_h), 1.5) / (ahat_h * bhat_h)
    # parabola
    tmax_p = dr.tan(umax)
    ahat_p = base / (2.0 * tmax_p)
    t_p = dr.tan(u)
    r_parab = 2.0 * ahat_p * dr.power(1.0 + t_p * t_p, 1.5)
    return dr.select(rhat == 1.0, r_circle,
           dr.select(rhat > 0.0, r_ellipse,
           dr.select(rhat < 0.0, r_hyper, r_parab)))


def _smoothstep(x):
    v = dr.clip(x, 0.0, 1.0)
    return v * v * (3.0 - 2.0 * v)


def _tea_single(v0, v1, rounds):
    """sampleTEASingle of Mitsuba 0.6: the upper 23 bits of the first TEA
    word. (Mitsuba 3's sample_tea_float32 uses the second word instead.)"""
    a, _ = mi.sample_tea_32(v0, v1, rounds)
    return mi.Float(a >> 9) * (1.0 / 8388608.0)


def _perlin1(x, perm):
    """Noise::perlinNoise(Point(x, 0, 0)) of Mitsuba 0.6 (improved noise)."""
    fx = dr.floor(x)
    dx = x - fx
    ix = mi.Int32(fx) & 255

    def grad(i, d):
        p = perm(perm(perm(i)))
        h = p & 15
        # GRAD_PERLIN with dy = dz = 0
        u = dr.select(h < 8, d, 0.0)
        v = dr.select(h < 4, 0.0, dr.select((h == 12) | (h == 14), d, 0.0))
        return dr.select((h & 1) != 0, -u, u) + dr.select((h & 2) != 0, -v, v)

    w0 = grad(ix, dx)
    w1 = grad(ix + 1, dx - 1.0)
    wx = dx * dx * dx * (dx * (dx * 6.0 - 15.0) + 10.0)
    return dr.lerp(w0, w1, wx)


def _define_bsdf():
    """Define the BSDF class for the current Mitsuba variant."""

    class IrawanBSDF(mi.BSDF):
        """Irawan-Marschner woven cloth BRDF (port of Mitsuba 0.6 'irawan')."""

        def __init__(self, props):
            mi.BSDF.__init__(self, props)
            if not mi.variant().endswith("rgb") or mi.variant().startswith("scalar"):
                raise RuntimeError("the irawan port needs a vectorised RGB variant "
                                   "(llvm_ad_rgb, cuda_ad_rgb or metal_ad_rgb)")
            fn = str(props.get("filename"))
            resolver = mi.file_resolver() if hasattr(mi, "file_resolver") else mi.Thread.thread().file_resolver()
            path = resolver.resolve(fn)
            if not Path(str(path)).exists():
                raise RuntimeError(f'weave pattern file "{fn}" could not be found')

            def lookup(name, kind):
                if name not in props:
                    raise ValueError(f"the weave pattern needs the parameter '{name}'")
                v = props.get(name)
                if kind == "float":
                    return float(v)
                try:
                    return tuple(float(c) for c in v)
                except TypeError:
                    return (float(v),) * 3

            self.weave = parse_weave(Path(str(path)).read_text(), lookup)
            self.repeat_u = float(props.get("repeatU"))
            self.repeat_v = float(props.get("repeatV"))
            wv = self.weave
            self.tw, self.th = wv["tileWidth"], wv["tileHeight"]
            ys = wv["yarns"]
            cols = {k: [float(y[k]) for y in ys] for k in
                    ("type", "psi", "umax", "kappa", "width", "length", "centerU", "centerV")}
            for k in ("kd", "ks"):
                for c in range(3):
                    cols[f"{k}{c}"] = [float(y[k][c]) for y in ys]
            self._cols = {k: mi.Float(v) for k, v in cols.items()}
            self._pattern = mi.UInt32(wv["pattern"])
            self._perm = mi.Int32(_PERM)
            self.i0_beta = _i0(wv["beta"])

            flags_s = (mi.BSDFFlags.GlossyReflection | mi.BSDFFlags.FrontSide
                       | mi.BSDFFlags.Anisotropic | mi.BSDFFlags.SpatiallyVarying)
            flags_d = (mi.BSDFFlags.DiffuseReflection | mi.BSDFFlags.FrontSide
                       | mi.BSDFFlags.SpatiallyVarying)
            self.m_components = [flags_s, flags_d]
            self.m_flags = flags_s | flags_d

            if "specular_normalization" in props:
                self.spec_norm = float(props.get("specular_normalization"))
            else:
                self.spec_norm = self._estimate_normalisation()

        # -- helpers ------------------------------------------------------------
        def _gather(self, key, idx):
            return dr.gather(mi.Float, self._cols[key], idx)

        def _perm_at(self, i):
            return dr.gather(mi.Int32, self._perm, mi.UInt32(i))

        def _pattern_at(self, i):
            return dr.gather(mi.UInt32, self._pattern, i)

        def _von_mises(self, cos_x):
            b = self.weave["beta"]
            return dr.exp(b * cos_x) / (2.0 * math.pi * self.i0_beta)

        # -- the two scattering integrands -----------------------------------
        def _filament(self, u, v, wi, wo, umax, kappa, w, l):
            wv = self.weave
            ss = wv["ss"]
            if ss < 0.0 or ss >= 1.0:
                return dr.zeros(mi.Float, dr.width(u))
            valid = (w * dr.sin(umax) < l) & (kappa >= -1.0)
            h = dr.normalize(wo + wi)
            u_of_v = dr.atan(h.y / h.z)
            valid &= dr.abs(u_of_v) < umax
            n = dr.normalize(mi.Vector3f(dr.sin(v), dr.sin(u_of_v) * dr.cos(v),
                                         dr.cos(u_of_v) * dr.cos(v)))
            t = dr.normalize(mi.Vector3f(0.0, dr.cos(u_of_v), -dr.sin(u_of_v)))
            R = _radius_of_curvature(dr.minimum(dr.abs(u_of_v), (1.0 - ss) * umax),
                                     (1.0 - ss) * umax, kappa, w, l)
            a = 0.5 * w
            t_cross_h = dr.cross(t, h)
            Gu = a * (R + a * dr.cos(v)) / (dr.norm(wi + wo) * dr.abs(t_cross_h.x))
            fc = wv["alpha"] + self._von_mises(-dr.dot(wi, wo))
            A = _seeliger(dr.dot(n, wi), dr.dot(n, wo))
            if ss == 0.0:
                As = A
            else:
                As = A * (1.0 - _smoothstep((dr.abs(u_of_v) - (1.0 - ss) * umax) / (ss * umax)))
            fs = Gu * fc * As * math.pi * l
            delta_y = l * wv["hWidth"]
            y_of_v = dr.clip(u_of_v * 0.5 * l / umax, 0.5 * (delta_y - l), 0.5 * (l - delta_y))
            hit = dr.abs(y_of_v - u * 0.5 * l / umax) < 0.5 * delta_y
            return dr.select(valid & hit, fs / delta_y, 0.0)

        def _staple(self, u, v, wi, wo, psi, umax, kappa, w, l):
            wv = self.weave
            valid = (w * dr.sin(umax) < l) & (kappa >= -1.0)
            h = dr.normalize(wi + wo)
            su, cu = dr.sin(u), dr.cos(u)
            D = (h.y * cu - h.z * su) / (dr.sqrt(h.x * h.x + dr.square(h.y * su + h.z * cu))
                                         * dr.tan(psi))
            v_of_u = dr.atan2(-h.y * su - h.z * cu, h.x) + dr.safe_acos(D)
            valid &= (dr.abs(D) < 1.0) & (dr.abs(v_of_u) < math.pi / 2.0)
            n = dr.normalize(mi.Vector3f(dr.sin(v_of_u), su * dr.cos(v_of_u), cu * dr.cos(v_of_u)))
            R = _radius_of_curvature(dr.abs(u), umax, kappa, w, l)
            a = 0.5 * w
            Gv = a * (R + a * dr.cos(v_of_u)) / (dr.norm(wi + wo) * dr.dot(n, h) * dr.abs(dr.sin(psi)))
            fc = wv["alpha"] + self._von_mises(-dr.dot(wi, wo))
            A = _seeliger(dr.dot(n, wi), dr.dot(n, wo))
            fs = Gv * fc * A * 2.0 * w * umax
            delta_x = w * wv["hWidth"]
            x_of_u = dr.clip(v_of_u * w / math.pi, 0.5 * (delta_x - w), 0.5 * (w - delta_x))
            hit = dr.abs(x_of_u - v * w / math.pi) < 0.5 * delta_x
            return dr.select(valid & hit, fs / delta_x, 0.0)

        # -- evaluation ---------------------------------------------------------
        def _evaluate(self, uv, wi, wo, active, specular=True, diffuse=True, init=False):
            """irawan.cpp eval(). With init=True, returns the unnormalised
            specular term divided by cos(wo), as during configure()."""
            wv = self.weave
            W, H = self.tw, self.th
            cos_i = mi.Frame3f.cos_theta(wi)
            cos_o = mi.Frame3f.cos_theta(wo)
            active = active & (cos_i > 0.0) & (cos_o > 0.0)

            x = uv.x * self.repeat_u * W
            y = (1.0 - uv.y) * self.repeat_v * H
            fx, fy = dr.floor(x), dr.floor(y)
            lx = fx - W * dr.floor(fx / W)
            ly = fy - H * dr.floor(fy / H)
            lin = mi.UInt32(lx + ly * W)
            yid = self._pattern_at(lin) - 1

            ytype = self._gather("type", yid)
            psi = self._gather("psi", yid)
            umax = self._gather("umax", yid)
            kappa = self._gather("kappa", yid)
            w = self._gather("width", yid)
            l = self._gather("length", yid)
            cu_ = self._gather("centerU", yid)
            cv_ = self._gather("centerV", yid)

            cx = dr.floor(fx / W) * W + cu_ * W
            cy = dr.floor(fy / H) * H + (1.0 - cv_) * H
            px = x - cx
            py = -(y - cy)

            weft = ytype == 1.0
            px, py = dr.select(weft, -py, px), dr.select(weft, px, py)
            wi = mi.Vector3f(dr.select(weft, -wi.y, wi.x), dr.select(weft, wi.x, wi.y), wi.z)
            wo = mi.Vector3f(dr.select(weft, -wo.y, wo.x), dr.select(weft, wo.x, wo.y), wo.z)
            d_warp = dr.select(weft, wv["dWeftUmaxOverDWarp"], wv["dWarpUmaxOverDWarp"])
            d_weft = dr.select(weft, wv["dWeftUmaxOverDWeft"], wv["dWarpUmaxOverDWeft"])

            if wv["period"] > 0.0:
                pos_x, pos_y = mi.UInt32(cx), mi.UInt32(cy)
                r1 = _perlin1((cx * (H * self.repeat_v + _tea_single(pos_x, 2 * pos_y, 8))
                               + cy) / wv["period"], self._perm_at)
                r2 = _perlin1((cy * (W * self.repeat_u + _tea_single(pos_x, 2 * pos_y + 1, 8))
                               + cx) / wv["period"], self._perm_at)
                umax = umax + r1 * d_warp + r2 * d_weft

            u = py / (l / 2.0) * umax
            v = px * math.pi / w

            warp_a, weft_a = wv["warpArea"], wv["weftArea"]
            area = dr.select(weft, (warp_a + weft_a) / weft_a, (warp_a + weft_a) / warp_a)

            result = mi.Color3f(0.0)
            if specular or init:
                integrand = dr.select(psi != 0.0,
                                      self._staple(u, v, wi, wo, psi, umax, kappa, w, l),
                                      self._filament(u, v, wi, wo, umax, kappa, w, l))
                variation = 1.0
                if wv["fineness"] > 0.0:
                    i1 = mi.UInt32((cx + px) * wv["fineness"])
                    i2 = mi.UInt32((cy + py) * wv["fineness"])
                    xi = _tea_single(i1, i2, 8)
                    variation = dr.minimum(-dr.log(xi), 10.0)
                if init:
                    return dr.select(active, variation * integrand * area, 0.0)
                ks = mi.Color3f(self._gather("ks0", yid), self._gather("ks1", yid),
                                self._gather("ks2", yid))
                result += ks * (variation * integrand * self.spec_norm * area)
            if diffuse:
                kd = mi.Color3f(self._gather("kd0", yid), self._gather("kd1", yid),
                                self._gather("kd2", yid))
                result += kd * INV_PI
            return dr.select(active, result * cos_o, 0.0)

        def _estimate_normalisation(self, n=1 << 20, seed=7):
            """configure(): average reflectance under diffuse illumination."""
            rng = np.random.default_rng(seed)
            cols = rng.random((6, n))
            wi = mi.warp.square_to_cosine_hemisphere(mi.Point2f(cols[0], cols[1]))
            wo = mi.warp.square_to_cosine_hemisphere(mi.Point2f(cols[2], cols[3]))
            uv = mi.Point2f(cols[4], cols[5])
            vals = self._evaluate(uv, wi, wo, mi.Bool(True), init=True)
            total = float(np.asarray(vals, dtype=np.float64).sum())
            if total == 0.0:
                return 0.0
            return n / (total * math.pi)

        # -- Mitsuba 3 interface -----------------------------------------------
        def _enabled(self, ctx):
            return (ctx.is_enabled(mi.BSDFFlags.GlossyReflection, 0),
                    ctx.is_enabled(mi.BSDFFlags.DiffuseReflection, 1))

        def eval(self, ctx, si, wo, active=True):
            spec, diff = self._enabled(ctx)
            if not (spec or diff):
                return mi.Color3f(0.0)
            return self._evaluate(si.uv, si.wi, wo, active, spec, diff)

        def pdf(self, ctx, si, wo, active=True):
            ok = (mi.Frame3f.cos_theta(si.wi) > 0.0) & (mi.Frame3f.cos_theta(wo) > 0.0)
            return dr.select(active & ok, mi.warp.square_to_cosine_hemisphere_pdf(wo), 0.0)

        def eval_pdf(self, ctx, si, wo, active=True):
            return self.eval(ctx, si, wo, active), self.pdf(ctx, si, wo, active)

        def sample(self, ctx, si, sample1, sample2, active=True):
            spec, diff = self._enabled(ctx)
            cos_i = mi.Frame3f.cos_theta(si.wi)
            active = active & (cos_i > 0.0)
            bs = dr.zeros(mi.BSDFSample3f)
            bs.wo = mi.warp.square_to_cosine_hemisphere(sample2)
            bs.pdf = mi.warp.square_to_cosine_hemisphere_pdf(bs.wo)
            bs.eta = 1.0
            bs.sampled_type = mi.UInt32(+mi.BSDFFlags.GlossyReflection)
            bs.sampled_component = mi.UInt32(0)
            if not (spec or diff):
                return bs, mi.Color3f(0.0)
            value = self._evaluate(si.uv, si.wi, bs.wo, active, spec, diff)
            active = active & (bs.pdf > 0.0)
            return bs, dr.select(active, value / bs.pdf, 0.0)

        def to_string(self):
            return (f"IrawanBSDF[name=\"{self.weave['name']}\", tile={self.tw}x{self.th}, "
                    f"yarns={len(self.weave['yarns'])}, repeatU={self.repeat_u}, "
                    f"repeatV={self.repeat_v}, specular_normalization={self.spec_norm:.6g}]")

    return IrawanBSDF


_CLASSES = {}


def register():
    """Register the plugin as 'irawan' for the current variant."""
    v = mi.variant()
    if v not in _CLASSES:
        _CLASSES[v] = _define_bsdf()
    cls = _CLASSES[v]
    mi.register_bsdf("irawan", lambda props: cls(props))


# ---------------------------------------------------------------------------
# A literal scalar transcription of irawan.cpp, used by the self-test
# ---------------------------------------------------------------------------
_M32 = 0xFFFFFFFF


def _tea(v0, v1, rounds):
    s = 0
    for _ in range(rounds):
        s = (s + 0x9E3779B9) & _M32
        v0 = (v0 + ((((v1 << 4) + 0xA341316C) & _M32) ^ ((v1 + s) & _M32)
                    ^ (((v1 >> 5) + 0xC8013EA4) & _M32))) & _M32
        v1 = (v1 + ((((v0 << 4) + 0xAD90777D) & _M32) ^ ((v0 + s) & _M32)
                    ^ (((v0 >> 5) + 0x7E95761E) & _M32))) & _M32
    return v0, v1


def _tea_float(v0, v1, rounds):
    # sampleTEASingle of Mitsuba 0.6: the upper 23 bits of the low word
    bits = (_tea(v0, v1, rounds)[0] >> 9) | 0x3F800000
    return struct.unpack("<f", struct.pack("<I", bits))[0] - 1.0


def _ref_perlin(x):
    ix = math.floor(x)
    dx = x - ix
    ix &= 255

    def grad(i, d):
        h = _PERM[_PERM[_PERM[i]]] & 15
        u = d if h < 8 else 0.0
        v = 0.0 if h < 4 else (d if h in (12, 14) else 0.0)
        return (-u if h & 1 else u) + (-v if h & 2 else v)

    w0, w1 = grad(ix, dx), grad(ix + 1, dx - 1.0)
    wx = 6 * dx ** 5 - 15 * dx ** 4 + 10 * dx ** 3
    return w0 + (w1 - w0) * wx


def _ref_eval(wv, rep_u, rep_v, spec_norm, uv, wi, wo, diffuse=True):
    """Literal scalar transcription of IrawanClothBRDF::eval (RGB)."""
    def norm(a):
        return math.sqrt(sum(c * c for c in a))

    def normalize(a):
        n = norm(a)
        return tuple(c / n for c in a)

    def dot(a, b):
        return sum(x * y for x, y in zip(a, b))

    def cross(a, b):
        return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])

    def seeliger(c1, c2):
        c1, c2 = max(0.0, c1), max(0.0, c2)
        if c1 == 0.0 or c2 == 0.0:
            return 0.0
        return 1.0 / (4.0 * math.pi) * c1 * c2 / (c1 + c2)

    def von_mises(cx, b):
        return math.exp(b * cx) / (2 * math.pi * _i0(b))

    def radius(u, umax, kappa, w, l):
        rhat = 1.0 + kappa * (1.0 + 1.0 / math.tan(umax))
        a = 0.5 * w
        if rhat == 1.0:
            return (0.5 * l - a * math.sin(umax)) / math.sin(umax)
        if rhat > 0.0:
            tmax = math.atan(rhat * math.tan(umax))
            bh = (0.5 * l - a * math.sin(umax)) / math.sin(tmax)
            ah = bh / rhat
            t = math.atan(rhat * math.tan(u))
            return (bh * bh * math.cos(t) ** 2 + ah * ah * math.sin(t) ** 2) ** 1.5 / (ah * bh)
        if rhat < 0.0:
            at = lambda z: math.log((1 + z) / (1 - z)) / 2
            tmax = -at(rhat * math.tan(umax))
            bh = (0.5 * l - a * math.sin(umax)) / math.sinh(tmax)
            ah = bh / rhat
            t = -at(rhat * math.tan(u))
            return -(bh * bh * math.cosh(t) ** 2 + ah * ah * math.sinh(t) ** 2) ** 1.5 / (ah * bh)
        tmax = math.tan(umax)
        ah = (0.5 * l - a * math.sin(umax)) / (2 * tmax)
        t = math.tan(u)
        return 2 * ah * (1 + t * t) ** 1.5

    if wi[2] <= 0 or wo[2] <= 0:
        return (0.0, 0.0, 0.0)
    W, H = wv["tileWidth"], wv["tileHeight"]
    x, y = uv[0] * rep_u * W, (1 - uv[1]) * rep_v * H
    lx, ly = int(x) % W, int(y) % H
    yarn = wv["yarns"][wv["pattern"][lx + ly * W] - 1]
    cx = (int(x) // W) * W + yarn["centerU"] * W
    cy = (int(y) // H) * H + (1 - yarn["centerV"]) * H
    x, y = x - cx, -(y - cy)
    om_i, om_r = list(wi), list(wo)
    psi, umax, kappa = yarn["psi"], yarn["umax"], yarn["kappa"]
    w, l = yarn["width"], yarn["length"]
    if yarn["type"] == 0:
        dwa, dwe = wv["dWarpUmaxOverDWarp"], wv["dWarpUmaxOverDWeft"]
    else:
        dwa, dwe = wv["dWeftUmaxOverDWarp"], wv["dWeftUmaxOverDWeft"]
        x, y = -y, x
        om_i = [-om_i[1], om_i[0], om_i[2]]
        om_r = [-om_r[1], om_r[0], om_r[2]]
    if wv["period"] > 0:
        px, py = int(cx) & _M32, int(cy) & _M32
        r1 = _ref_perlin((cx * (H * rep_v + _tea_float(px, (2 * py) & _M32, 8)) + cy) / wv["period"])
        r2 = _ref_perlin((cy * (W * rep_u + _tea_float(px, (2 * py + 1) & _M32, 8)) + cx) / wv["period"])
        umax = umax + r1 * dwa + r2 * dwe
    u = y / (l / 2.0) * umax
    v = x * math.pi / w
    alpha, beta, hw = wv["alpha"], wv["beta"], wv["hWidth"]
    integrand = 0.0
    if psi != 0.0:
        if not (w * math.sin(umax) >= l or kappa < -1.0):
            h = normalize([a + b for a, b in zip(om_i, om_r)])
            D = (h[1] * math.cos(u) - h[2] * math.sin(u)) / (
                math.sqrt(h[0] ** 2 + (h[1] * math.sin(u) + h[2] * math.cos(u)) ** 2) * math.tan(psi))
            vu = math.atan2(-h[1] * math.sin(u) - h[2] * math.cos(u), h[0]) + math.acos(max(-1, min(1, D)))
            if abs(D) < 1.0 and abs(vu) < math.pi / 2:
                n = normalize((math.sin(vu), math.sin(u) * math.cos(vu), math.cos(u) * math.cos(vu)))
                R = radius(abs(u), umax, kappa, w, l)
                a = 0.5 * w
                s = [p + q for p, q in zip(om_i, om_r)]
                Gv = a * (R + a * math.cos(vu)) / (norm(s) * dot(n, h) * abs(math.sin(psi)))
                fs = Gv * (alpha + von_mises(-dot(om_i, om_r), beta)) * seeliger(dot(n, om_i), dot(n, om_r))
                fs *= 2.0 * w * umax
                dx = w * hw
                xu = min(max(vu * w / math.pi, 0.5 * (dx - w)), 0.5 * (w - dx))
                if abs(xu - v * w / math.pi) < 0.5 * dx:
                    integrand = fs / dx
    else:
        ss = wv["ss"]
        if 0.0 <= ss < 1.0 and not (w * math.sin(umax) >= l or kappa < -1.0):
            h = normalize([a + b for a, b in zip(om_r, om_i)])
            uv_ = math.atan(h[1] / h[2])
            if abs(uv_) < umax:
                n = normalize((math.sin(v), math.sin(uv_) * math.cos(v), math.cos(uv_) * math.cos(v)))
                t = normalize((0.0, math.cos(uv_), -math.sin(uv_)))
                R = radius(min(abs(uv_), (1 - ss) * umax), (1 - ss) * umax, kappa, w, l)
                a = 0.5 * w
                s = [p + q for p, q in zip(om_i, om_r)]
                Gu = a * (R + a * math.cos(v)) / (norm(s) * abs(cross(t, h)[0]))
                A = seeliger(dot(n, om_i), dot(n, om_r))
                if ss != 0.0:
                    z = (abs(uv_) - (1 - ss) * umax) / (ss * umax)
                    z = min(max(z, 0.0), 1.0)
                    A *= 1.0 - z * z * (3 - 2 * z)
                fs = Gu * (alpha + von_mises(-dot(om_i, om_r), beta)) * A * math.pi * l
                dy = l * hw
                yv = min(max(uv_ * 0.5 * l / umax, 0.5 * (dy - l)), 0.5 * (l - dy))
                if abs(yv - u * 0.5 * l / umax) < 0.5 * dy:
                    integrand = fs / dy
    variation = 1.0
    if wv["fineness"] > 0.0:
        i1 = int((cx + x) * wv["fineness"]) & _M32
        i2 = int((cy + y) * wv["fineness"]) & _M32
        xi = _tea_float(i1, i2, 8)
        variation = min(-math.log(xi), 10.0) if xi > 0 else 10.0
    area = (wv["warpArea"] + wv["weftArea"]) / (wv["warpArea"] if yarn["type"] == 0 else wv["weftArea"])
    out = []
    for c in range(3):
        val = yarn["ks"][c] * variation * integrand * spec_norm * area
        if diffuse:
            val += yarn["kd"][c] / math.pi
        out.append(val * wo[2])
    return tuple(out)


# ---------------------------------------------------------------------------
# Self-test and command line
# ---------------------------------------------------------------------------
_TEST_WEAVE = """/* a 2/2 twill with staple yarns and a filament satin float, for the test */
weave {
  name = "test", tileWidth = 4, tileHeight = 4,
  alpha = 0.05, beta = 4, ss = 0.2, hWidth = 0.5, warpArea = 8, weftArea = 8,
  dWarpUmaxOverDWarp = 20, dWarpUmaxOverDWeft = 20,
  dWeftUmaxOverDWarp = 10, dWeftUmaxOverDWeft = 10, fineness = 3, period = 3,
  pattern { 1, 1, 2, 2,  3, 1, 1, 4,  3, 3, 1, 1,  2, 3, 3, 1 },
  yarn { type = warp, psi = 30, umax = 25, kappa = 0.3, width = 1, length = 2,
         centerU = 0.375, centerV = 0.75, kd = {0.3, 0.2, 0.1}, ks = $ks },
  yarn { type = weft, psi = -28, umax = 20, kappa = -0.4, width = 1, length = 2,
         centerU = 0.75, centerV = 0.875, kd = {0.1, 0.2, 0.3}, ks = $ks },
  yarn { type = weft, psi = 0, umax = 30, kappa = 0, width = 1, length = 2,
         centerU = 0.25, centerV = 0.5, kd = {0.2, 0.2, 0.2}, ks = $ks },
  yarn { type = warp, psi = 0, umax = 22, kappa = 0.6, width = 1, length = 3,
         centerU = 0.875, centerV = 0.25, kd = {0.4, 0.3, 0.2}, ks = $ks }
}
"""


def _cos_hemi(a, b):
    r, phi = math.sqrt(a), 2.0 * math.pi * b
    return (r * math.cos(phi), r * math.sin(phi), math.sqrt(max(0.0, 1.0 - a)))


def select_variant(backend="auto"):
    order = {"auto": ["cuda", "metal", "llvm"]}.get(backend, [backend])
    names = {"cuda": "cuda_ad_rgb", "metal": "metal_ad_rgb", "llvm": "llvm_ad_rgb"}
    errors = []
    for b in order:
        v = names[b]
        if v not in mi.variants():
            continue
        try:
            mi.set_variant(v)
            dr.eval(mi.Float([1.0, 2.0]))
            return v
        except Exception as exc:  # pragma: no cover
            errors.append(f"{v}: {exc}")
    raise RuntimeError("no usable Mitsuba 3 variant: " + "; ".join(errors))


def self_test(backend="auto", tmpdir=None) -> int:
    import tempfile
    select_variant(backend)
    register()
    tmp = Path(tmpdir or tempfile.mkdtemp())
    wvfile = tmp / "test.wv"
    wvfile.write_text(_TEST_WEAVE)
    failures = 0

    def check(ok, label):
        nonlocal failures
        print(("ok    " if ok else "FAIL  ") + label)
        failures += 0 if ok else 1

    # 1. TEA of Mitsuba 3 against the Mitsuba 0.6 definition
    rng = random.Random(3)
    pairs = [(rng.getrandbits(32), rng.getrandbits(32)) for _ in range(64)]
    m3 = list(_tea_single(mi.UInt32([p[0] for p in pairs]),
                          mi.UInt32([p[1] for p in pairs]), 8))
    ref = [_tea_float(a, b, 8) for a, b in pairs]
    check(max(abs(a - b) for a, b in zip(m3, ref)) < 1e-7, "TEA (8 rounds) matches Mitsuba 0.6")

    # 2. the parser
    wv = parse_weave(_TEST_WEAVE, lambda n, k: (0.07, 0.07, 0.07))
    check(len(wv["yarns"]) == 4 and wv["tileWidth"] * wv["tileHeight"] == 16
          and abs(wv["yarns"][1]["psi"] + math.radians(28)) < 1e-12,
          "weave parser reads tiles, yarns, angles and $parameters")

    # 3. the vectorised port against the literal transcription
    ks = 0.07
    bsdf = mi.load_dict({"type": "irawan", "filename": str(wvfile), "repeatU": 2.0,
                         "repeatV": 3.0, "ks": mi.ScalarColor3f(ks, ks, ks)})
    spec_norm = getattr(bsdf, "spec_norm", None)
    check(spec_norm is not None and spec_norm > 0,
          f"specular normalisation estimated ({spec_norm:.5g})")
    n = 4000
    samples = []
    for _ in range(n):
        uv = (rng.random(), rng.random())
        a, b, c, d = rng.random(), rng.random(), rng.random(), rng.random()
        wi = _cos_hemi(a, b)
        wo = _cos_hemi(c, d)
        samples.append((uv, wi, wo))
    ref_vals = [_ref_eval(wv, 2.0, 3.0, spec_norm, *s) for s in samples]
    ref_spec = [_ref_eval(wv, 2.0, 3.0, spec_norm, *s, diffuse=False) for s in samples]
    ctx = mi.BSDFContext()
    si = dr.zeros(mi.SurfaceInteraction3f, n)
    si.uv = mi.Point2f([s[0][0] for s in samples], [s[0][1] for s in samples])
    si.wi = mi.Vector3f(*[[s[1][k] for s in samples] for k in range(3)])
    wo = mi.Vector3f(*[[s[2][k] for s in samples] for k in range(3)])
    val = bsdf.eval(ctx, si, wo)
    arr = np.asarray(val)
    if arr.shape[0] != 3:
        arr = arr.T
    got = [tuple(arr[:, i]) for i in range(n)]
    mismatches = 0
    for g, r in zip(got, ref_vals):
        for gc, rc in zip(g, r):
            if abs(gc - rc) > 1e-3 * max(1e-2, abs(rc)):
                mismatches += 1
    lit = sum(1 for r in ref_spec if r[0] > 0)
    # Float32 against Float64: a few lanes fall on the other side of a
    # highlight boundary; allow 0.5 % of the channels.
    check(lit > n // 50 and mismatches <= 0.005 * 3 * n,
          f"vectorised port equals a literal transcription of irawan.cpp "
          f"({lit} of {n} queries lit by a highlight; {mismatches} of {3 * n} channels differ)")

    # 4. reciprocity: f(wi, wo) = f(wo, wi)
    rec_bad = 0
    for uv, wi, wo in samples[:1000]:
        f1 = _ref_eval(wv, 2.0, 3.0, spec_norm, uv, wi, wo)
        f2 = _ref_eval(wv, 2.0, 3.0, spec_norm, uv, wo, wi)
        for a, b in zip(f1, f2):
            if abs(a / wo[2] - b / wi[2]) > 1e-9 * max(1.0, abs(a / wo[2])):
                rec_bad += 1
    check(rec_bad == 0, "the BRDF is reciprocal")

    # 5. the normalisation: the specular BRDF averaged over cosine-weighted
    #    directions and the tile, times pi, equals ks
    m = 1 << 20
    col = np.random.default_rng(11).random((6, m))
    si = dr.zeros(mi.SurfaceInteraction3f, m)
    si.uv = mi.Point2f(col[4], col[5])
    si.wi = mi.warp.square_to_cosine_hemisphere(mi.Point2f(col[0], col[1]))
    wo = mi.warp.square_to_cosine_hemisphere(mi.Point2f(col[2], col[3]))
    ctx_s = mi.BSDFContext()
    ctx_s.component = 0
    f = bsdf.eval(ctx_s, si, wo) / mi.Frame3f.cos_theta(wo)
    mean = float(np.asarray(f.x, dtype=np.float64).mean()) * math.pi
    check(abs(mean / ks - 1.0) < 0.05,
          f"specular albedo under diffuse light equals ks ({mean:.5f} for ks = {ks})")
    return failures


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("scene", nargs="?", help="Mitsuba 3 scene (XML)")
    ap.add_argument("-o", "--output", help="output image (.png or .exr)")
    ap.add_argument("--spp", type=int, help="samples per pixel")
    ap.add_argument("--res", type=int, help="image width and height in pixels")
    ap.add_argument("--backend", default="auto", choices=["auto", "cuda", "metal", "llvm"])
    ap.add_argument("--self-test", action="store_true", help="check the port and exit")
    args = ap.parse_args(argv)
    if args.self_test:
        bad = self_test(args.backend)
        print(f"{'all checks passed' if bad == 0 else f'{bad} checks failed'}")
        return 1 if bad else 0
    if not args.scene:
        ap.error("a scene file is needed (or --self-test)")
    variant = select_variant(args.backend)
    register()
    params = {}
    if args.spp:
        params["spp"] = args.spp
    if args.res:
        params["res"] = args.res
    scene_path = Path(args.scene)
    (mi.file_resolver() if hasattr(mi, "file_resolver") else mi.Thread.thread().file_resolver()).prepend(
        str(scene_path.resolve().parent))
    scene = mi.load_file(str(scene_path), **params)
    print(f"[Mitsuba {mi.__version__}, {variant}] rendering {scene_path.name}")
    img = mi.render(scene)
    out = Path(args.output or scene_path.with_suffix(".png"))
    mi.util.write_bitmap(str(out), img)
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
