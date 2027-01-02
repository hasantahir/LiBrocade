#!/usr/bin/env python3
"""
PDF / JSON / WIF / CSV / SVG -> Backstrap-Loom Li Brocade 3D Video Pipeline v5 (Blender 4.0–5.x+)

Give this script ANY file from a `librocade` export bundle (.json, .wif, .pdf, .csv,
.svg, .png, .jpg) or even the bare filename stem (e.g. `showcase`). Because `librocade`
generates matching same-stem files across extensions, the pipeline automatically discovers
all siblings in the same folder and fuses the highest-fidelity sources:
  1. `<stem>.json` + `<stem>.wif` (preferred): exact stitch grid, hex palette, pinzi
     lattice, and row thread counts fused with WIF per-end `[WARP COLORS]`, `[THREADING]`,
     `[LIFTPLAN]` per-end sheds, `[WEFT THICKNESS]`, and discontinuous carry gap.
  2. `<stem>.wif` standalone (standard or AdaCAD orientation): full WIF-native parser.
  3. `<stem>.json` or `<stem>.csv` standalone.
  4. `<stem>.pdf` / `<stem>.svg` / raster image fallback (or forced via --ignore-siblings).

It automatically:
  1. Discovers same-stem siblings and loads fused JSON+WIF weave data (or falls back
     to moire-resistant PDF/SVG/image analysis).
  2. Builds a backstrap-loom 3D scene in Blender 4.x & 5.x:
       - Several fine, taut warp ends per stitch, which cling together in bundles
         and bend around the sword and the yarn in the shed
       - Two picks per brocade row, in the order a weaver works: lift, sword in,
         sword on edge, shuttle, sword flat, two beats, sword out
       - Coloured yarns of one colour each, put in one after another: from edge to
         edge with a shuttle, or as a short yarn for each coloured area. They rest in
         a shallow arc and are pushed to the fell by the sword
       - A slow opening, a time-lapse with no flicker, then the full cloth
       - Smooth Catmull-Rom yarn crimp, seamless 3-ply helical yarn texture,
         micro-fiber bump, and true yarn-tangent anisotropic sheen
       - Raking broadcast lighting, FOV-exact hero framing, and AgX color management
  3. Renders diagnostic stills and/or exports a ready-to-play H.264 MP4 video.

Run directly with Python (auto-launches Blender) OR inside Blender:
    python3 pdf_to_librocade_video.py kids-dino.json
    python3 pdf_to_librocade_video.py librocade-kids-standalone.pdf

    blender --background --factory-startup --python-exit-code 1 \
        --python pdf_to_librocade_video.py -- \
        kids-dino.json --quality broadcast --output librocade.mp4
"""

import argparse
import csv
import json
import math
import os
import re
import shutil
import subprocess
import sys


# ---------------------------------------------------------------------------
# 0. External Binary Discovery & Auto-Relaunch inside Blender
# ---------------------------------------------------------------------------

def _which_extra(name):
    found = shutil.which(name)
    if found:
        return found
    for d in ("/opt/homebrew/bin", "/usr/local/bin", "/usr/bin"):
        cand = os.path.join(d, name)
        if os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return None


def _find_blender_binary():
    env_bin = os.environ.get("BLENDER_BIN") or os.environ.get("BLENDER_PATH")
    if env_bin and os.path.isfile(env_bin):
        return env_bin
    on_path = _which_extra("blender")
    if on_path:
        return on_path
    mac_paths = [
        "/Applications/Blender.app/Contents/MacOS/Blender",
        os.path.expanduser("~/Applications/Blender.app/Contents/MacOS/Blender"),
    ]
    for p in mac_paths:
        if os.path.isfile(p):
            return p
    return None


try:
    import bpy
    import bmesh
    from mathutils import Vector
    try:
        from bpy_extras import anim_utils as _anim_utils
    except ImportError:
        _anim_utils = None
    IN_BLENDER = True
except ImportError:
    IN_BLENDER = False


if __name__ == "__main__" and not IN_BLENDER:
    blender_bin = _find_blender_binary()
    if not blender_bin:
        sys.stderr.write(
            "[error] Blender 4.0+ not found. Install Blender, add it to PATH, "
            "or set BLENDER_BIN=/path/to/blender.\n"
        )
        sys.exit(1)
    cmd = [
        blender_bin,
        "--background",
        "--factory-startup",
        "--python-exit-code", "1",
        "--python", os.path.abspath(__file__),
        "--",
    ] + sys.argv[1:]
    print(f"[loom] Launching Blender: {' '.join(cmd)}")
    sys.exit(subprocess.call(cmd))

# Import numpy only inside Blender's bundled Python so system `python3` can auto-relaunch cleanly
import numpy as np


# ---------------------------------------------------------------------------
# CLI & Blender 4.x / 5.x Compatibility Helpers
# ---------------------------------------------------------------------------

def parse_args():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    p = argparse.ArgumentParser(
        description="Convert a Li Brocade export bundle (JSON/WIF/CSV/SVG/PDF/image or bare stem) into a loom-accurate 3D animated MP4 video."
    )
    p.add_argument("input", help="Any file in the Li Brocade bundle (.json, .wif, .pdf, .csv, .svg, .png, .jpg) or bare filename stem")
    p.add_argument("--ignore-siblings", action="store_true",
                   help="Disable automatic same-stem sibling discovery (.json/.wif/.csv/.svg/.pdf) and use only the exact input file")
    p.add_argument("-o", "--output", default="",
                   help="Output MP4 video path (default: <stem>_loom.mp4 in --workdir)")
    p.add_argument("--workdir", default="./librocade_render",
                   help="Working directory for frames, raster cache, and optional .blend")
    p.add_argument("--page", type=int, default=1, help="1-indexed PDF page to render (default: 1)")
    p.add_argument("--pdf-dpi", type=int, default=300, help="Rasterization DPI for PDF input")
    p.add_argument("--mode", choices=["hero-showcase", "macro-pick", "full-growth"],
                   default="hero-showcase",
                   help="hero-showcase: macro weave -> timelapse -> full reveal; "
                        "macro-pick: slow 1:1 loom study; full-growth: full top-to-bottom weave")
    p.add_argument("--quality", choices=["preview", "standard", "broadcast"], default="standard",
                   help="Render preset: preview (720p/16spp), standard (1080p/32spp), broadcast (1080p/64spp)")
    p.add_argument("--grid", type=int, default=0,
                   help="Override pick/row count for PDF/image input (0 = auto-detect native rows or quality default)")
    p.add_argument("--brocade", choices=["auto", "local", "through"], default="auto",
                   help="How coloured yarns go in. local: a short yarn for each coloured area; "
                        "through: one yarn per colour from edge to edge, one colour after another; "
                        "auto: through for one-colour rows and all-over colours, otherwise local")
    p.add_argument("--max-float", type=int, default=4,
                   help="Maximum supplementary float span in stitches before inserting a warp tie-down")
    p.add_argument("--seconds", type=float, default=0.0,
                   help="Video length (0 = automatic: about 5 s per slow row, more when it has many colours, "
                        "then 10 s for the time-lapse and the full cloth)")
    p.add_argument("--frames", type=int, default=0,
                   help="Total animation frames (overrides --seconds)")
    p.add_argument("--fps", type=int, default=30, help="Video frame rate")
    p.add_argument("--crf", type=int, default=16, help="FFmpeg H.264 CRF quality (lower = higher quality)")
    p.add_argument("--start-row-frac", type=float, default=None,
                   help="Starting row fraction (0..1) for macro-pick / hero-showcase Act 1 "
                        "(default: the rows near the middle with the most brocade)")
    p.add_argument("--hero-picks", type=int, default=2,
                   help="Rows woven slowly at the start of hero-showcase")
    p.add_argument("--macro-rows", type=int, default=4, help="Slow rows in macro-pick mode")
    p.add_argument("--ends", type=int, default=0,
                   help="Warp threads per stitch column (0 = automatic: 2 for preview, else 3)")
    p.add_argument("--handheld", type=float, default=1.0,
                   help="Strength of the slight handheld camera drift (0 = locked-off tripod)")
    p.add_argument("--macro-zoom", type=float, default=0.62,
                   help="Fraction of cloth width framed during Act 1 macro weaving (default 0.62; 1.10 = full width)")
    p.add_argument("--fuzz", dest="fuzz", action="store_true", default=None,
                   help="Enable subtle cotton flyaway micro-fibers on hero rows (default: on for standard/broadcast)")
    p.add_argument("--no-fuzz", dest="fuzz", action="store_false",
                   help="Disable cotton flyaway micro-fibers")
    p.add_argument("--no-cloth-beam", action="store_true",
                   help="Show loose top fringes during weaving instead of lashing top edge to a wooden cloth beam")
    p.add_argument("--shed-height", type=float, default=0.055, help="Vertical warp shed opening")
    p.add_argument("--shed-depth", type=float, default=0.22, help="Distance below fell line where shed peaks")
    p.add_argument("--no-loom-tools", action="store_true", help="Hide the sword, shuttles, heddle rod and beam")
    p.add_argument("--no-heddle-leashes", action="store_true",
                   help="Hide the cotton heddle-rod lashing and string heddle loops")
    p.add_argument("--direct-mp4", action="store_true",
                   help="Encode MP4 directly via Blender FFmpeg instead of PNG sequence + ffmpeg CLI")
    p.add_argument("--clean-frames", action="store_true",
                   help="Delete intermediate PNG frames after successful MP4 encoding")
    p.add_argument("--save-blend", action="store_true",
                   help="Also save the editable .blend file into --workdir")
    p.add_argument("--still-frame", type=int, default=0,
                   help="Render only a single diagnostic PNG frame (skips full video unless --force-video)")
    p.add_argument("--force-video", action="store_true",
                   help="Render full video even when --still-frame is also specified")
    p.add_argument("--crop-y", type=float, nargs=2, default=None,
                   help="Optional manual normalized Y crop [top_frac bottom_frac] for PDF/image input")
    return p.parse_args(argv)


def enabled_input(node, name):
    for s in node.inputs:
        if s.enabled and s.name == name:
            return s
    return node.inputs[name]


def enabled_output(node, name):
    for s in node.outputs:
        if s.enabled and s.name == name:
            return s
    return node.outputs[name]


def set_input(node, name, value):
    for s in node.inputs:
        if s.enabled and s.name == name:
            if s.type == "RGBA" and isinstance(value, (int, float)):
                s.default_value = (float(value), float(value), float(value), 1.0)
            elif s.type == "VALUE" and isinstance(value, (tuple, list)):
                s.default_value = float(value[0])
            else:
                s.default_value = value
            return True
    if name in node.inputs:
        s = node.inputs[name]
        if s.type == "RGBA" and isinstance(value, (int, float)):
            s.default_value = (float(value), float(value), float(value), 1.0)
        elif s.type == "VALUE" and isinstance(value, (tuple, list)):
            s.default_value = float(value[0])
        else:
            s.default_value = value
        return True
    return False


def ensure_use_nodes(datablock):
    """Enable nodes without triggering Blender 5.x/6.0 deprecation warnings."""
    if bpy.app.version < (5, 0, 0) and hasattr(datablock, "use_nodes"):
        datablock.use_nodes = True


def iter_object_fcurves(obj):
    """Return F-Curves for an animated object on both Blender 4.x and 5.0+ slotted Actions."""
    ad = getattr(obj, "animation_data", None)
    if not ad or not ad.action:
        return []
    action = ad.action
    if hasattr(action, "fcurves"):
        return list(action.fcurves)
    slot = getattr(ad, "action_slot", None)
    if slot is not None:
        if _anim_utils is not None and hasattr(_anim_utils, "action_get_channelbag_for_slot"):
            cb = _anim_utils.action_get_channelbag_for_slot(action, slot)
            if cb is not None:
                return list(cb.fcurves)
        for layer in getattr(action, "layers", ()):
            for strip in getattr(layer, "strips", ()):
                if hasattr(strip, "channelbag"):
                    cb = strip.channelbag(slot)
                    if cb is not None:
                        return list(cb.fcurves)
    return []


def set_keyframe_interpolation(obj, interpolation="LINEAR"):
    for fc in iter_object_fcurves(obj):
        for kp in fc.keyframe_points:
            kp.interpolation = interpolation


def srgb_to_linear(arr):
    arr = np.clip(arr, 0.0, 1.0)
    return np.where(arr <= 0.04045, arr / 12.92, ((arr + 0.055) / 1.055) ** 2.4)


def hex_to_srgb(hex_str):
    s = hex_str.strip().lstrip("#")
    if len(s) == 3:
        s = "".join(ch * 2 for ch in s)
    return np.array([int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)], dtype=np.float32) / 255.0


# ---------------------------------------------------------------------------
# 1. Same-Stem Sibling Discovery, Fused JSON+WIF Loaders & PDF/SVG Fallback
# ---------------------------------------------------------------------------

KNOWN_BUNDLE_EXTS = (".json", ".wif", ".csv", ".svg", ".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff")


def discover_sibling_bundle(input_path):
    """
    Resolve a `librocade` export bundle sharing the same filename stem.
    Accepts any extension (.json, .wif, .csv, .svg, .pdf, .png, .jpg) or a bare stem.
    Also handles `<stem>-adacad.wif` by checking both exact stem and base `<stem>`.
    """
    abs_path = os.path.abspath(input_path)
    base_no_ext, ext_raw = os.path.splitext(abs_path)
    ext = ext_raw.lower()
    if ext not in KNOWN_BUNDLE_EXTS:
        # Treat input as a bare stem (e.g. `showcase` or `out/showcase`)
        stem_base = abs_path
        given_ext = ""
    else:
        stem_base = base_no_ext
        given_ext = ext

    # Strip `-adacad` suffix when looking for base siblings (e.g. showcase-adacad.wif -> showcase.*)
    stem_candidates = [stem_base]
    if stem_base.lower().endswith("-adacad"):
        stem_candidates.append(stem_base[:-7])

    found = {}
    resolved_stem = stem_base
    for cand in stem_candidates:
        cand_found = {}
        for k, exts in (
            ("json", (".json",)),
            ("wif", (".wif",)),
            ("csv", (".csv",)),
            ("svg", (".svg",)),
            ("pdf", (".pdf",)),
            ("raster", (".png", ".jpg", ".jpeg", ".tif", ".tiff")),
        ):
            for e in exts:
                p = cand + e
                if os.path.isfile(p):
                    cand_found[k] = p
                    break
        # Merge without clobbering already-found higher-priority exact-stem matches,
        # except prefer standard `<stem>.wif` over `<stem>-adacad.wif` if standard exists.
        if cand != stem_base and "wif" in cand_found:
            found.setdefault("adacad_wif", found.get("wif"))
            found["wif"] = cand_found["wif"]
            resolved_stem = cand
        for k, v in cand_found.items():
            if k not in found:
                found[k] = v
                if cand != stem_base:
                    resolved_stem = cand

    if os.path.isfile(abs_path):
        if given_ext == ".wif" and "wif" not in found:
            found["wif"] = abs_path
        elif given_ext == ".json" and "json" not in found:
            found["json"] = abs_path
        elif given_ext == ".csv" and "csv" not in found:
            found["csv"] = abs_path
        elif given_ext == ".svg" and "svg" not in found:
            found["svg"] = abs_path
        elif given_ext == ".pdf" and "pdf" not in found:
            found["pdf"] = abs_path
        elif given_ext in (".png", ".jpg", ".jpeg", ".tif", ".tiff") and "raster" not in found:
            found["raster"] = abs_path

    if not found and not os.path.isfile(abs_path):
        raise FileNotFoundError(
            f"Input file or sibling bundle not found for '{input_path}' "
            f"(checked {', '.join(KNOWN_BUNDLE_EXTS[:5])})."
        )

    return {
        "given_path": abs_path,
        "given_ext": given_ext,
        "stem_base": resolved_stem,
        "stem_name": os.path.basename(resolved_stem),
        "files": found,
    }


def _parse_wif_sections(wif_path):
    """
    Parse WIF 1.1 sections, supporting both standard comma-separated [LIFTPLAN]
    and AdaCAD repeated-key single-shaft [LIFTPLAN] lines.
    """
    sections = {}
    cur = None
    with open(wif_path, "r", encoding="utf-8", errors="replace") as f:
        for raw in f:
            line = raw.strip()
            if not line or line.startswith(";"):
                continue
            if line.startswith("[") and line.endswith("]"):
                cur = line[1:-1].strip().upper()
                sections.setdefault(cur, {})
            elif cur is not None and "=" in line:
                k, v = line.split("=", 1)
                k, v = k.strip(), v.strip()
                if cur == "LIFTPLAN":
                    sections[cur].setdefault(k, []).append(v)
                else:
                    sections[cur][k] = v
    return sections


def _wif_color_table_srgb(sections):
    palette_sec = sections.get("COLOR PALETTE", {})
    r_lo, r_hi = 0.0, 255.0
    if "Range" in palette_sec:
        parts = [float(x.strip()) for x in palette_sec["Range"].split(",")]
        if len(parts) == 2 and parts[1] > parts[0]:
            r_lo, r_hi = parts[0], parts[1]
    scale = max(r_hi - r_lo, 1.0)
    table = {}
    for k, v in sections.get("COLOR TABLE", {}).items():
        try:
            idx = int(k)
            rgb = np.array([(float(x.strip()) - r_lo) / scale for x in v.split(",")[:3]], dtype=np.float32)
            table[idx] = np.clip(rgb, 0.0, 1.0)
        except Exception:
            continue
    return table


def _parse_wif_structure(wif_path):
    """
    Parse full structural weave geometry from a WIF 1.1 file (standard or AdaCAD).
    Canonicalizes orientation so end 0 is left and row 0 is TOP of the cloth.
    Returns dict with per-end warp colors, selvedge mask, stitch-row down mask,
    row thickness scale, physical aspect, lattice hint, and carry gap.
    """
    sections = _parse_wif_sections(wif_path)
    color_table = _wif_color_table_srgb(sections)
    warp_sec = sections.get("WARP", {})
    weft_sec = sections.get("WEFT", {})
    n_ends = int(warp_sec.get("Threads", 0))
    n_picks = int(weft_sec.get("Threads", 0))
    if n_ends <= 0 or n_picks <= 0 or not color_table:
        return None

    orient = sections.get("PRIVATE LIBROCADE ORIENTATION", {})
    notes_text = " ".join(sections.get("NOTES", {}).values())
    notes_low = notes_text.lower()
    rev_warp = orient.get("End 1", "").strip().lower() == "right" or "end 1 is at the right" in notes_low
    rev_weft = orient.get("Pick 1", "").strip().lower() == "top" or "pick 1 at the top" in notes_low

    bg_idx = int(warp_sec.get("Color", 1))
    gnd_weft_idx = int(weft_sec.get("Color", bg_idx))
    bg_srgb = color_table.get(bg_idx, np.array([0.08, 0.08, 0.12], dtype=np.float32))

    threading_sec = sections.get("THREADING", {})
    warp_cols_sec = sections.get("WARP COLORS", {})
    weft_cols_sec = sections.get("WEFT COLORS", {})
    weft_thick_sec = sections.get("WEFT THICKNESS", {})
    liftplan_sec = sections.get("LIFTPLAN", {})

    thr_raw = [int(threading_sec.get(str(e), ((e - 1) % 2) + 1)) for e in range(1, n_ends + 1)]
    warp_cidx = [int(warp_cols_sec.get(str(e), bg_idx)) for e in range(1, n_ends + 1)]
    weft_cidx = [int(weft_cols_sec.get(str(p), gnd_weft_idx)) for p in range(1, n_picks + 1)]

    # Base weft thickness for 1x/2x/3x scale recovery
    base_thick = float(weft_sec.get("Thickness", 0.0) or 0.0)
    if base_thick <= 0.0:
        wsp = float(weft_sec.get("Spacing", 0.0) or 0.0)
        # AdaCAD stores picks/cm (> 1.0); standard WIF stores cm/pick (< 1.0)
        base_thick = (1.0 / wsp) if wsp > 1.0 else (wsp if wsp > 0.0 else 0.0286)
    weft_thick_mult = []
    for p in range(1, n_picks + 1):
        tv = weft_thick_sec.get(str(p))
        if tv is not None:
            try:
                weft_thick_mult.append(max(1.0, float(tv) / max(base_thick, 1e-6)))
            except Exception:
                weft_thick_mult.append(1.0)
        else:
            weft_thick_mult.append(1.0)

    lift_raw = []
    for p in range(1, n_picks + 1):
        raised = set()
        for entry in liftplan_sec.get(str(p), ()):
            for tok in entry.split(","):
                tok = tok.strip()
                if tok.isdigit():
                    raised.add(int(tok))
        lift_raw.append(raised)

    # Canonicalize to End 0 = left, Pick 0 = bottom
    if rev_warp:
        thr_raw = thr_raw[::-1]
        warp_cidx = warp_cidx[::-1]
    if rev_weft:
        weft_cidx = weft_cidx[::-1]
        weft_thick_mult = weft_thick_mult[::-1]
        lift_raw = lift_raw[::-1]

    warp_end_srgb = np.array([color_table.get(ci, bg_srgb) for ci in warp_cidx], dtype=np.float32)
    selvedge_end_mask = np.linalg.norm(warp_end_srgb - bg_srgb[None, :], axis=-1) > 0.06
    # Also include leading/trailing ends sharing plain-weave selvedge shafts (1, 2) if stripes exist
    if selvedge_end_mask.any():
        left_s = 0
        while left_s < n_ends // 6 and thr_raw[left_s] in (1, 2):
            left_s += 1
        right_s = 0
        while right_s < n_ends // 6 and thr_raw[n_ends - 1 - right_s] in (1, 2):
            right_s += 1
        if left_s >= 4 and selvedge_end_mask[:left_s].any():
            selvedge_end_mask[:left_s] = True
        if right_s >= 4 and selvedge_end_mask[n_ends - right_s:].any():
            selvedge_end_mask[n_ends - right_s:] = True

    # Group canonical bottom-up picks into stitch rows (2 ground picks + 0..k pattern picks)
    sr_down = []
    sr_col = []
    sr_mot = []
    sr_thick = []
    cur_down = np.zeros(n_ends, dtype=bool)
    cur_col = np.broadcast_to(bg_srgb[None, :], (n_ends, 3)).copy()
    cur_mot = np.zeros(n_ends, dtype=bool)
    cur_th = 1.0
    ground_seen = 0

    for p0 in range(n_picks):
        ci = weft_cidx[p0]
        if ci == gnd_weft_idx:
            if ground_seen >= 2 or (ground_seen > 0 and cur_mot.any()):
                sr_down.append(cur_down)
                sr_col.append(cur_col)
                sr_mot.append(cur_mot)
                sr_thick.append(cur_th)
                cur_down = np.zeros(n_ends, dtype=bool)
                cur_col = np.broadcast_to(bg_srgb[None, :], (n_ends, 3)).copy()
                cur_mot = np.zeros(n_ends, dtype=bool)
                cur_th = 1.0
                ground_seen = 0
            ground_seen += 1
        else:
            raised = lift_raw[p0]
            weft_over = np.array([thr_raw[e] not in raised for e in range(n_ends)], dtype=bool)
            cur_down |= weft_over
            p_rgb = color_table.get(ci, bg_srgb)
            # Only treat runs of >=2 ends (bricks) as primary color overwrites; 1-end runs fill if unset
            runs = np.diff(np.concatenate(([0], weft_over.view(np.int8), [0])))
            starts = np.where(runs == 1)[0]
            ends_r = np.where(runs == -1)[0]
            for s, e in zip(starts, ends_r):
                if e - s >= 2:
                    cur_col[s:e] = p_rgb
                    cur_mot[s:e] = True
                else:
                    if not cur_mot[s]:
                        cur_col[s] = p_rgb
                        cur_mot[s] = True
            cur_th = max(cur_th, weft_thick_mult[p0])

    if ground_seen > 0 or cur_mot.any():
        sr_down.append(cur_down)
        sr_col.append(cur_col)
        sr_mot.append(cur_mot)
        sr_thick.append(cur_th)

    # Reverse bottom-up stitch rows so row 0 is TOP (matching internal pipeline convention)
    wif_down_ends = np.stack(sr_down[::-1], axis=0)
    rows_end_srgb = np.stack(sr_col[::-1], axis=0)
    rows_end_mot = np.stack(sr_mot[::-1], axis=0)
    row_thick_mult = np.array(sr_thick[::-1], dtype=np.float32)

    # Extract lattice hint, stitch size, and carry gap from [NOTES]
    lattice_hint = "pinzi" if "pinzi" in notes_low else "square"
    m_st = re.search(r"(\d+)\s+by\s+(\d+)\s+stitches\s+of\s+(\d+)\s+ends", notes_low)
    stitch_cols_hint = int(m_st.group(1)) if m_st else None
    ends_per_stitch_hint = int(m_st.group(3)) if m_st else (2 if (n_ends % 2 == 0 and n_ends > 160) else 1)
    m_gap = re.search(r"gaps\s+of\s+up\s+to\s+(\d+)\s+stitches", notes_low)
    carry_gap = int(m_gap.group(1)) if m_gap else None

    # Physical aspect ratio from spacing (handles both standard cm/thread and AdaCAD threads/cm)
    warp_sp = float(warp_sec.get("Spacing", 0.0) or 0.0)
    weft_sp = float(weft_sec.get("Spacing", 0.0) or 0.0)
    n_srows = wif_down_ends.shape[0]
    if warp_sp > 0.0 and weft_sp > 0.0:
        if warp_sp > 1.0 and weft_sp > 1.0:
            # Density mode (ends/cm, picks/cm)
            phys_w = n_ends / warp_sp
            phys_h = (n_srows * 2.0) / weft_sp
        else:
            # Pitch mode (cm/end, cm/pick)
            phys_w = n_ends * warp_sp
            phys_h = (n_srows * 2.0) * weft_sp
        phys_aspect = phys_w / max(phys_h, 1e-6)
    else:
        phys_aspect = n_ends / max(n_srows * 2.0, 1.0)

    return {
        "n_ends": n_ends,
        "n_picks": n_picks,
        "n_srows": n_srows,
        "bg_srgb": bg_srgb,
        "warp_end_srgb": warp_end_srgb,
        "selvedge_end_mask": selvedge_end_mask,
        "wif_down_ends": wif_down_ends,
        "rows_end_srgb": rows_end_srgb,
        "rows_end_mot": rows_end_mot,
        "row_thick_mult": row_thick_mult,
        "lattice_hint": lattice_hint,
        "stitch_cols_hint": stitch_cols_hint,
        "ends_per_stitch": ends_per_stitch_hint,
        "carry_gap": carry_gap,
        "phys_aspect": phys_aspect,
        "is_adacad": rev_warp or rev_weft,
    }


def _collapse_end_colors_to_cols(warp_end_srgb, selvedge_end_mask, cols):
    """Collapse per-end warp colors into per-stitch-column fallback arrays."""
    n_ends = len(warp_end_srgb)
    eps = max(1, int(round(n_ends / max(cols, 1))))
    warp_srgb = np.zeros((cols, 3), dtype=np.float32)
    selv_cols = np.zeros(cols, dtype=bool)
    for c in range(cols):
        e0 = min(n_ends - 1, c * eps)
        e1 = min(n_ends, e0 + eps)
        warp_srgb[c] = warp_end_srgb[e0:e1].mean(axis=0)
        selv_cols[c] = bool(selvedge_end_mask[e0:e1].any())
    return warp_srgb, selv_cols


def load_librocade_json(json_path, wif_path=None, allow_sibling_wif=True):
    """
    Load exact stitch grid, palette, lattice, and row threads from `<stem>.json`,
    fusing full per-end `[WARP COLORS]`, `[LIFTPLAN]` sheds, `[WEFT THICKNESS]`,
    and carry gap from sibling `<stem>.wif` when available.
    """
    with open(json_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    if "rows" not in data or "palette" not in data:
        raise ValueError(f"{json_path} does not look like a librocade stitch JSON export.")

    cols = int(data["w"])
    rows_raw = data["rows"]
    rows = len(rows_raw)
    lattice = str(data.get("lattice", "square")).lower()
    warp_aspect = float(data.get("warp_aspect", 2.0 if lattice == "pinzi" else 1.0))

    pal = data["palette"]
    bg_srgb = hex_to_srgb(pal["ground"])
    thread_srgb = [hex_to_srgb(h) for h in pal.get("threads", [])]

    # Decode RLE rows. librocade JSON stores row 0 at the bottom -> reverse so row 0 is TOP.
    grid_idx = np.zeros((rows, cols), dtype=np.int32)
    for r_bot, spec in enumerate(rows_raw):
        r_top = rows - 1 - r_bot
        if not spec:
            continue
        c = 0
        for tok in spec.split(","):
            tok = tok.strip()
            if not tok or ":" not in tok:
                continue
            val_s, cnt_s = tok.split(":", 1)
            val, cnt = int(val_s), int(cnt_s)
            end_c = min(cols, c + cnt)
            grid_idx[r_top, c:end_c] = val
            c = end_c

    grid_srgb = np.broadcast_to(bg_srgb[None, None, :], (rows, cols, 3)).copy()
    is_motif = grid_idx > 0
    for idx_1, rgb_c in enumerate(thread_srgb, start=1):
        grid_srgb[grid_idx == idx_1] = rgb_c

    # Fuse sibling WIF if provided or discoverable
    if wif_path is None and allow_sibling_wif:
        cand_wif = os.path.splitext(json_path)[0] + ".wif"
        if os.path.isfile(cand_wif):
            wif_path = cand_wif

    wif_data = _parse_wif_structure(wif_path) if (wif_path and os.path.isfile(wif_path)) else None
    warp_end_lin = None
    selvedge_end_mask = None
    wif_down_ends = None
    native_ends = None
    carry_gap = None

    if wif_data is not None:
        warp_srgb, selvedge_mask = _collapse_end_colors_to_cols(
            wif_data["warp_end_srgb"], wif_data["selvedge_end_mask"], cols
        )
        warp_end_lin = srgb_to_linear(wif_data["warp_end_srgb"])
        selvedge_end_mask = wif_data["selvedge_end_mask"]
        if wif_data["n_srows"] == rows:
            wif_down_ends = wif_data["wif_down_ends"]
        if wif_data["n_ends"] % cols == 0:
            native_ends = wif_data["n_ends"] // cols
        carry_gap = wif_data["carry_gap"]
    else:
        warp_srgb = np.repeat(bg_srgb[None, :], cols, axis=0)
        selvedge_mask = np.zeros(cols, dtype=bool)
        col_has_motif = is_motif.any(axis=0)
        nz = np.where(col_has_motif)[0]
        if len(nz) > 0:
            left_m = int(nz[0])
            right_m = cols - 1 - int(nz[-1])
            if 2 <= left_m <= cols // 8:
                selvedge_mask[:left_m] = True
            if 2 <= right_m <= cols // 8:
                selvedge_mask[cols - right_m:] = True

    is_motif[:, selvedge_mask] = False

    row_threads = data.get("row_threads")
    if isinstance(row_threads, list) and len(row_threads) == rows:
        row_scale = np.array(row_threads[::-1], dtype=np.float32)
        row_scale = 0.88 + 0.10 * np.clip(row_scale, 1.0, 3.0)
    elif wif_data is not None and wif_data["n_srows"] == rows:
        row_scale = 0.88 + 0.10 * np.clip(wif_data["row_thick_mult"], 1.0, 3.0)
    else:
        row_scale = np.ones(rows, dtype=np.float32)

    aspect = wif_data["phys_aspect"] if wif_data is not None else ((cols * warp_aspect) / max(rows, 1))
    grid_lin = srgb_to_linear(grid_srgb)
    bg_lin = srgb_to_linear(bg_srgb)
    warp_lin = srgb_to_linear(warp_srgb)

    wif_note = ""
    if wif_data is not None:
        wif_note = (
            f" + WIF {os.path.basename(wif_path)} "
            f"({wif_data['n_ends']} ends x {wif_data['n_picks']} picks, exact liftplan)"
        )
    print(
        f"[loom] Loaded librocade JSON ({os.path.basename(json_path)}){wif_note}: "
        f"{rows} rows x {cols} cols | lattice={lattice} | aspect={aspect:.3f} "
        f"| ground={pal['ground']} | motif={100.0 * is_motif.mean():.1f}%"
    )
    return {
        "grid_lin": grid_lin,
        "bg_lin": bg_lin,
        "warp_lin": warp_lin,
        "warp_end_lin": warp_end_lin,
        "selvedge_end_mask": selvedge_end_mask,
        "wif_down_ends": wif_down_ends,
        "native_ends": native_ends,
        "carry_gap": carry_gap,
        "is_motif": is_motif,
        "selvedge_mask": selvedge_mask,
        "aspect": aspect,
        "lattice": lattice,
        "row_scale": row_scale,
        "grid_idx": grid_idx,
    }


def load_librocade_wif(wif_path):
    """
    Standalone WIF 1.1 loader (standard or AdaCAD) preserving full per-end warp colors,
    exact [LIFTPLAN] per-end sheds, [WEFT THICKNESS] scaling, lattice hint, and aspect.
    """
    wif_data = _parse_wif_structure(wif_path)
    if wif_data is None:
        raise ValueError(f"Invalid WIF file (missing WARP/WEFT thread counts or palette): {wif_path}")

    n_ends = wif_data["n_ends"]
    rows = wif_data["n_srows"]
    eps = wif_data["ends_per_stitch"]
    if wif_data["stitch_cols_hint"] and n_ends % wif_data["stitch_cols_hint"] == 0:
        cols = wif_data["stitch_cols_hint"]
        eps = n_ends // cols
    elif eps > 1 and n_ends % eps == 0:
        cols = n_ends // eps
    else:
        cols = n_ends
        eps = 1

    # Collapse per-end face pattern to stitch columns cleanly (respecting pinzi odd-row +1 end shift)
    lattice = wif_data["lattice_hint"]
    bg_srgb = wif_data["bg_srgb"]
    rows_arr = np.broadcast_to(bg_srgb[None, None, :], (rows, cols, 3)).copy()
    mot_arr = np.zeros((rows, cols), dtype=bool)
    end_srgb = wif_data["rows_end_srgb"]
    end_mot = wif_data["rows_end_mot"]
    for r in range(rows):
        r_bot = rows - 1 - r
        shift = 1 if (lattice == "pinzi" and eps >= 2 and r_bot % 2 == 1) else 0
        for c in range(cols):
            e0 = min(n_ends - 1, c * eps + shift)
            e1 = min(n_ends, e0 + eps)
            m_here = end_mot[r, e0:e1]
            if m_here.any():
                # Pick first motif end color (bricks are uniform per stitch)
                first_idx = int(np.where(m_here)[0][0])
                rows_arr[r, c] = end_srgb[r, e0 + first_idx]
                mot_arr[r, c] = True

    warp_srgb, selvedge_mask = _collapse_end_colors_to_cols(
        wif_data["warp_end_srgb"], wif_data["selvedge_end_mask"], cols
    )
    mot_arr[:, selvedge_mask] = False
    row_scale = 0.88 + 0.10 * np.clip(wif_data["row_thick_mult"], 1.0, 3.0)
    aspect = wif_data["phys_aspect"]

    print(
        f"[loom] Loaded standalone WIF ({os.path.basename(wif_path)}, "
        f"{'AdaCAD' if wif_data['is_adacad'] else 'Standard'}): "
        f"{rows} rows x {cols} cols ({n_ends} ends x {wif_data['n_picks']} picks) "
        f"| lattice={lattice} | aspect={aspect:.3f} | motif={100.0 * mot_arr.mean():.1f}%"
    )
    return {
        "grid_lin": srgb_to_linear(rows_arr),
        "bg_lin": srgb_to_linear(bg_srgb),
        "warp_lin": srgb_to_linear(warp_srgb),
        "warp_end_lin": srgb_to_linear(wif_data["warp_end_srgb"]),
        "selvedge_end_mask": wif_data["selvedge_end_mask"],
        "wif_down_ends": wif_data["wif_down_ends"],
        "native_ends": eps,
        "carry_gap": wif_data["carry_gap"],
        "is_motif": mot_arr,
        "selvedge_mask": selvedge_mask,
        "aspect": aspect,
        "lattice": lattice,
        "row_scale": row_scale,
        "grid_idx": None,
    }


def load_librocade_csv(csv_path):
    """Fallback loader for a standalone numeric or hex stitch-chart CSV."""
    rows_raw = []
    with open(csv_path, "r", encoding="utf-8", errors="replace", newline="") as f:
        for row in csv.reader(f):
            cleaned = [c.strip() for c in row if c.strip() != ""]
            if cleaned:
                rows_raw.append(cleaned)
    if not rows_raw:
        raise ValueError(f"Empty CSV file: {csv_path}")

    # Skip a non-data header row if first row contains alphabetic non-hex headers
    def _is_data_tok(tok):
        if tok.startswith("#") and len(tok) in (4, 7):
            return True
        try:
            int(tok)
            return True
        except ValueError:
            return False

    if not all(_is_data_tok(t) for t in rows_raw[0][:min(4, len(rows_raw[0]))]):
        rows_raw = rows_raw[1:]
    if not rows_raw:
        raise ValueError(f"No stitch data rows found in CSV: {csv_path}")

    cols = max(len(r) for r in rows_raw)
    rows = len(rows_raw)
    default_pal = [
        "#AE2B1D", "#C18919", "#D3C2B2", "#2A6673",
        "#651C16", "#715114", "#1D404A", "#766D66",
    ]
    bg_srgb = hex_to_srgb("#14141E")
    grid_srgb = np.broadcast_to(bg_srgb[None, None, :], (rows, cols, 3)).copy()
    grid_idx = np.zeros((rows, cols), dtype=np.int32)
    hex_map = {}

    for r_i, row in enumerate(rows_raw):
        for c_i, tok in enumerate(row[:cols]):
            if tok.startswith("#") and len(tok) in (4, 7):
                rgb = hex_to_srgb(tok)
                grid_srgb[r_i, c_i] = rgb
                if np.linalg.norm(rgb - bg_srgb) > 0.04:
                    if tok not in hex_map:
                        hex_map[tok] = len(hex_map) + 1
                    grid_idx[r_i, c_i] = hex_map[tok]
            else:
                val = int(tok)
                grid_idx[r_i, c_i] = val
                if val > 0:
                    grid_srgb[r_i, c_i] = hex_to_srgb(default_pal[(val - 1) % len(default_pal)])

    is_motif = grid_idx > 0
    warp_srgb = np.repeat(bg_srgb[None, :], cols, axis=0)
    selvedge_mask = np.zeros(cols, dtype=bool)
    aspect = (cols * 2.0) / max(rows, 1)
    print(f"[loom] Loaded standalone CSV ({os.path.basename(csv_path)}): {rows} rows x {cols} cols | motif={100.0 * is_motif.mean():.1f}%")
    return {
        "grid_lin": srgb_to_linear(grid_srgb),
        "bg_lin": srgb_to_linear(bg_srgb),
        "warp_lin": srgb_to_linear(warp_srgb),
        "warp_end_lin": None,
        "selvedge_end_mask": None,
        "wif_down_ends": None,
        "native_ends": None,
        "carry_gap": None,
        "is_motif": is_motif,
        "selvedge_mask": selvedge_mask,
        "aspect": aspect,
        "lattice": "square",
        "row_scale": np.ones(rows, dtype=np.float32),
        "grid_idx": grid_idx,
    }


def rasterize_svg_to_png(svg_path, workdir, dpi=300):
    """Rasterize a standalone SVG fallback using rsvg-convert, Inkscape, or CairoSVG."""
    abs_path = os.path.abspath(svg_path)
    stem = os.path.splitext(os.path.basename(abs_path))[0]
    raster_png = os.path.join(os.path.abspath(workdir), f"_{stem}_{dpi}dpi.png")

    rsvg = _which_extra("rsvg-convert")
    if rsvg:
        subprocess.run([rsvg, "-d", str(dpi), "-p", str(dpi), "-o", raster_png, abs_path], check=True)
        print(f"[loom] Rasterized SVG via rsvg-convert ({dpi} DPI) -> {raster_png}")
        return raster_png

    inkscape = _which_extra("inkscape")
    if inkscape:
        subprocess.run([inkscape, abs_path, f"--export-dpi={dpi}", f"--export-filename={raster_png}"], check=True)
        print(f"[loom] Rasterized SVG via Inkscape ({dpi} DPI) -> {raster_png}")
        return raster_png

    try:
        import cairosvg
        cairosvg.svg2png(url=abs_path, write_to=raster_png, dpi=dpi)
        print(f"[loom] Rasterized SVG via CairoSVG ({dpi} DPI) -> {raster_png}")
        return raster_png
    except Exception:
        pass

    raise RuntimeError(
        "Cannot rasterize standalone SVG (no rsvg-convert, inkscape, or cairosvg found). "
        "Place a matching .json, .wif, or .pdf with the same filename stem in the folder."
    )


def rasterize_pdf_to_png(input_path, workdir, page=1, dpi=300):
    abs_path = os.path.abspath(input_path)
    if not os.path.exists(abs_path):
        raise FileNotFoundError(f"Input file not found: {abs_path}")

    if not abs_path.lower().endswith(".pdf"):
        return abs_path

    stem = os.path.splitext(os.path.basename(abs_path))[0]
    raster_base = os.path.join(os.path.abspath(workdir), f"_{stem}_p{page}_{dpi}dpi")
    raster_png = raster_base + ".png"

    pdftoppm_bin = _which_extra("pdftoppm")
    if pdftoppm_bin:
        cmd = [
            pdftoppm_bin, "-png", "-r", str(dpi),
            "-f", str(page), "-l", str(page), "-singlefile",
            abs_path, raster_base,
        ]
        subprocess.run(cmd, check=True)
        print(f"[loom] Rasterized PDF via pdftoppm ({dpi} DPI, page {page}) -> {raster_png}")
        return raster_png

    gs_bin = _which_extra("gs") or _which_extra("gswin64c")
    if gs_bin:
        cmd = [
            gs_bin, "-dSAFER", "-dBATCH", "-dNOPAUSE", "-sDEVICE=png16m",
            f"-r{dpi}", f"-dFirstPage={page}", f"-dLastPage={page}",
            f"-sOutputFile={raster_png}", abs_path,
        ]
        subprocess.run(cmd, check=True)
        print(f"[loom] Rasterized PDF via Ghostscript ({dpi} DPI, page {page}) -> {raster_png}")
        return raster_png

    try:
        import pypdfium2 as pdfium
        doc = pdfium.PdfDocument(abs_path)
        pil_img = doc[page - 1].render(scale=dpi / 72.0).to_pil().convert("RGB")
        pil_img.save(raster_png)
        print(f"[loom] Rasterized PDF via pypdfium2 ({dpi} DPI, page {page}) -> {raster_png}")
        return raster_png
    except ImportError:
        pass

    try:
        import fitz
        doc = fitz.open(abs_path)
        pix = doc[page - 1].get_pixmap(dpi=dpi, alpha=False)
        pix.save(raster_png)
        print(f"[loom] Rasterized PDF via PyMuPDF ({dpi} DPI, page {page}) -> {raster_png}")
        return raster_png
    except ImportError:
        pass

    sips_bin = _which_extra("sips")
    if page == 1 and sips_bin:
        print("[loom] Warning: falling back to macOS `sips` (ignores --pdf-dpi; install Poppler for crisp 300 DPI).")
        subprocess.run([sips_bin, "-s", "format", "png", abs_path, "--out", raster_png], check=True)
        return raster_png

    raise RuntimeError(
        "Could not rasterize PDF. Install Poppler (`brew install poppler` or `apt install poppler-utils`) "
        "or Ghostscript so `pdftoppm` or `gs` is available."
    )


def _detect_native_pick_rows(core_rgb):
    """Detect native woven pick-row count from 1D vertical luminance periodicity (avoids moire)."""
    ch, cw, _ = core_rgb.shape
    if ch < 120:
        return None
    x_a, x_b = int(cw * 0.14), int(cw * 0.86)
    lum = (0.299 * core_rgb[:, x_a:x_b, 0] +
           0.587 * core_rgb[:, x_a:x_b, 1] +
           0.114 * core_rgb[:, x_a:x_b, 2])
    prof = lum.mean(axis=1)
    win = max(5, min(21, (ch // 50) | 1))
    kernel = np.ones(win, dtype=np.float32) / win
    smooth = np.convolve(prof, kernel, mode="same")
    hp = prof - smooth
    spec = np.abs(np.fft.rfft(hp * np.hanning(ch)))
    lo, hi = max(60, int(ch / 25)), min(240, int(ch / 4))
    if hi <= lo + 5:
        return None
    band = spec[lo:hi]
    peak_idx = int(np.argmax(band))
    peak_freq = lo + peak_idx
    peak_val = float(band[peak_idx])
    med_val = float(np.median(band)) + 1e-6
    if peak_val / med_val < 7.5:
        return None
    # Alternating tabby/motif rows can create a strong sub-harmonic at rows/2;
    # promote to 2*peak_freq when a matching fundamental peak exists.
    dbl_lo = max(lo, 2 * peak_freq - 4)
    dbl_hi = min(hi, 2 * peak_freq + 5)
    if peak_freq < 110 and dbl_hi > dbl_lo:
        dbl_band = spec[dbl_lo:dbl_hi]
        dbl_idx = int(np.argmax(dbl_band))
        if float(dbl_band[dbl_idx]) / med_val >= 5.0:
            peak_freq = dbl_lo + dbl_idx
    return peak_freq


def analyze_brocade_rgb(rgb, grid_rows=0, default_rows=130, manual_crop_y=None):
    """
    Moire-resistant pure-NumPy analysis of an RGB float32 [0..1] brocade image (top-to-bottom).
    Handles both light (cream/white) and dark (indigo/black) traditional Li grounds.
    """
    h, w, _ = rgb.shape
    corners = np.concatenate([
        rgb[:max(4, h // 40), :max(4, w // 40)].reshape(-1, 3),
        rgb[:max(4, h // 40), -max(4, w // 40):].reshape(-1, 3),
        rgb[-max(4, h // 40):, :max(4, w // 40)].reshape(-1, 3),
        rgb[-max(4, h // 40):, -max(4, w // 40):].reshape(-1, 3),
    ], axis=0)
    page_bg = np.median(corners, axis=0).astype(np.float32)
    dist_page = np.linalg.norm(rgb - page_bg[None, None, :], axis=-1)

    cmax = rgb.max(axis=-1)
    cmin = rgb.min(axis=-1)
    sat = np.where(cmax > 1e-5, (cmax - cmin) / np.maximum(cmax, 1e-5), 0.0)

    # 1. Horizontal bounds (works on both colored selvedges and dark/achromatic cloths)
    mid_y0, mid_y1 = int(h * 0.16), int(h * 0.84)
    col_fg = (dist_page[mid_y0:mid_y1] > 0.06).mean(axis=0)
    fg_x = np.where(col_fg > 0.65)[0]
    if len(fg_x) >= 16:
        x0, x1 = int(fg_x[0]), int(fg_x[-1]) + 1
    else:
        x0, x1 = 0, w

    # 2. Vertical bounds: strictly exclude both loose fringe tips (page-bg gaps)
    #    and dense fringe roots (high horizontal strand contrast, low saturation)
    if manual_crop_y is not None:
        y0 = max(0, int(round(manual_crop_y[0] * h)))
        y1 = min(h, int(round(manual_crop_y[1] * h)))
    else:
        inner_x0 = x0 + max(1, int(0.08 * (x1 - x0)))
        inner_x1 = x1 - max(1, int(0.08 * (x1 - x0)))
        row_bg_gap = (dist_page[:, inner_x0:inner_x1] < 0.06).mean(axis=1)
        row_sat = (sat[:, inner_x0:inner_x1] > 0.18).mean(axis=1)
        row_hstd = np.std(rgb[:, inner_x0:inner_x1].mean(axis=-1), axis=1)

        # Solid woven interior has essentially zero page-background gaps
        solid_rows = np.where(row_bg_gap < 0.004)[0]
        sat_rows = np.where(row_sat > 0.24)[0]
        if len(solid_rows) > 10:
            y0, y1 = int(solid_rows[0]), int(solid_rows[-1]) + 1
            # Trim dense dark fringe roots outside the first/last colored woven border
            if len(sat_rows) > 10:
                first_sat, last_sat = int(sat_rows[0]), int(sat_rows[-1])
                while y0 < first_sat and row_sat[y0] < 0.20 and row_hstd[y0] > 0.08:
                    y0 += 1
                while y1 - 1 > last_sat and row_sat[y1 - 1] < 0.20 and row_hstd[y1 - 1] > 0.08:
                    y1 -= 1
        elif len(sat_rows) > 10:
            y0, y1 = int(sat_rows[0]), int(sat_rows[-1]) + 1
        else:
            y0, y1 = int(0.08 * h), int(0.92 * h)

    core = rgb[y0:y1, x0:x1]
    ch, cw, _ = core.shape
    aspect = cw / max(ch, 1)

    # Auto-detect native pick count to eliminate vertical moire beating
    detected_rows = _detect_native_pick_rows(core)
    if grid_rows > 0:
        rows = grid_rows
    elif detected_rows is not None:
        rows = detected_rows
        print(f"[loom] Auto-detected native weave pitch: {rows} pick rows (prevents moire).")
    else:
        rows = default_rows
    cols = max(40, int(round(rows * aspect)))

    # If target rows differs from detected native rows, blur vertically across 1 native pick
    # pitch first so inter-pick shadow creases cannot alias into fake horizontal bands.
    core_for_mask = core
    if detected_rows is not None and abs(rows - detected_rows) > 2:
        pitch_px = max(3, int(round(ch / detected_rows)))
        k = np.ones(pitch_px, dtype=np.float32) / pitch_px
        core_for_mask = np.empty_like(core)
        for ch_i in range(3):
            for x_i in range(cw):
                core_for_mask[:, x_i, ch_i] = np.convolve(core[:, x_i, ch_i], k, mode="same")

    ry = np.linspace(0, ch, rows + 1, dtype=int)
    rx = np.linspace(0, cw, cols + 1, dtype=int)

    # First pass: box-mean on anti-aliased core for stable ground mode & selvedge detection
    grid_mean = np.zeros((rows, cols, 3), dtype=np.float32)
    for r in range(rows):
        r_a, r_b = ry[r], max(ry[r] + 1, ry[r + 1])
        for c in range(cols):
            c_a, c_b = rx[c], max(rx[c] + 1, rx[c + 1])
            grid_mean[r, c] = core_for_mask[r_a:r_b, c_a:c_b].mean(axis=(0, 1))

    # Estimate dominant ground color from the central interior (safe from selvedges & borders)
    margin_r = max(3, int(rows * 0.10))
    margin_c = max(4, int(cols * 0.12))
    interior = grid_mean[margin_r:rows - margin_r, margin_c:cols - margin_c].reshape(-1, 3)
    quant = np.round(interior * 16.0).astype(np.int32)
    keys = quant[:, 0] * 289 + quant[:, 1] * 17 + quant[:, 2]
    vals, counts = np.unique(keys, return_counts=True)
    dom_key = vals[np.argmax(counts)]
    bg_mean_srgb = np.median(interior[keys == dom_key], axis=0).astype(np.float32)

    # Detect continuous vertical selvedge columns (handles dark outer pinstripes & multi-stripe bands)
    col_diff_bg = np.linalg.norm(grid_mean - bg_mean_srgb[None, None, :], axis=-1)
    col_vert_std = np.std(grid_mean[margin_r:rows - margin_r], axis=0).mean(axis=-1)
    col_is_stripe = ((col_diff_bg[margin_r:rows - margin_r] > 0.10).mean(axis=0) > 0.70) & (col_vert_std < 0.16)
    max_selv = max(4, min(14, cols // 10))

    def _scan_selvedge_depth(flags):
        last_stripe = 0
        gap_run = 0
        for idx, is_s in enumerate(flags[:max_selv]):
            if is_s:
                last_stripe = idx + 1
                gap_run = 0
            else:
                gap_run += 1
                # Allow up to 2 dark pinstripe gap columns inside/before the selvedge band
                if gap_run > 2:
                    break
        return last_stripe

    left_selv_cols = _scan_selvedge_depth(col_is_stripe)
    right_selv_cols = _scan_selvedge_depth(col_is_stripe[::-1])
    if left_selv_cols > 0 and right_selv_cols > 0 and abs(left_selv_cols - right_selv_cols) <= 2:
        sym = max(left_selv_cols, right_selv_cols)
        left_selv_cols = right_selv_cols = sym
    elif left_selv_cols == 0 and right_selv_cols == 0:
        left_selv_cols = right_selv_cols = max(2, int(round(cols * 0.03)))

    selvedge_mask = np.zeros(cols, dtype=bool)
    selvedge_mask[:left_selv_cols] = True
    selvedge_mask[cols - right_selv_cols:] = True

    # Chromaticity-aware motif distance: suppresses pure shadow-crease darkening along bg vector
    # (on light grounds, inter-pick shadow creases darken neutrally without shifting hue/chroma).
    diff = grid_mean - bg_mean_srgb[None, None, :]
    bg_norm = float(np.linalg.norm(bg_mean_srgb))
    if bg_norm > 0.08:
        bg_dir = bg_mean_srgb / bg_norm
        proj = np.sum(diff * bg_dir[None, None, :], axis=-1)
        perp = np.linalg.norm(diff - proj[:, :, None] * bg_dir[None, None, :], axis=-1)
        # Allow deeper neutral shadow creases on bright grounds before calling a motif
        proj_thresh = 0.36 if bg_norm > 0.75 else 0.22
        motif_score = np.hypot(perp / 0.078, proj / proj_thresh)
        is_motif = motif_score > 1.0
    else:
        is_motif = np.linalg.norm(diff, axis=-1) > 0.14

    is_motif[:, selvedge_mask] = False

    # Second pass: sample vivid un-diluted yarn colors from the original sharp core
    grid_srgb = np.broadcast_to(bg_mean_srgb[None, None, :], (rows, cols, 3)).copy()
    ground_samples = []
    for r in range(rows):
        r_a, r_b = ry[r], max(ry[r] + 1, ry[r + 1])
        for c in range(cols):
            c_a, c_b = rx[c], max(rx[c] + 1, rx[c + 1])
            patch = core[r_a:r_b, c_a:c_b].reshape(-1, 3)
            if is_motif[r, c]:
                d_bg = np.linalg.norm(patch - bg_mean_srgb[None, :], axis=-1)
                k_top = max(1, int(math.ceil(len(d_bg) * 0.35)))
                top_idx = np.argpartition(d_bg, -k_top)[-k_top:]
                grid_srgb[r, c] = np.median(patch[top_idx], axis=0)
            elif not selvedge_mask[c] and margin_r <= r < rows - margin_r:
                if (r + c) % 7 == 0:
                    ground_samples.append(np.percentile(patch, 72, axis=0))
            else:
                grid_srgb[r, c] = np.median(patch, axis=0)

    if ground_samples:
        bg_srgb = np.median(np.array(ground_samples, dtype=np.float32), axis=0).astype(np.float32)
    else:
        bg_srgb = bg_mean_srgb
    grid_srgb[~is_motif & ~selvedge_mask[None, :]] = bg_srgb

    warp_srgb = np.repeat(bg_srgb[None, :], cols, axis=0)
    mid_r0, mid_r1 = int(ch * 0.12), int(ch * 0.88)
    for c in range(cols):
        if selvedge_mask[c]:
            c_a, c_b = rx[c], max(rx[c] + 1, rx[c + 1])
            col_patch = core[mid_r0:mid_r1, c_a:c_b].reshape(-1, 3)
            med = np.median(col_patch, axis=0).astype(np.float32)
            # Keep dark pinstripes dark, lift colored stripe threads cleanly off shadow creases
            if np.linalg.norm(med - bg_srgb) > 0.09:
                warp_srgb[c] = np.percentile(col_patch, 65, axis=0).astype(np.float32)
            else:
                warp_srgb[c] = med

    meta = {
        "crop": (x0, x1, y0, y1),
        "selvedge_cols": (left_selv_cols, right_selv_cols),
        "bg_srgb": bg_srgb,
        "motif_pct": 100.0 * float(is_motif.mean()),
    }
    return {
        "grid_lin": srgb_to_linear(grid_srgb),
        "bg_lin": srgb_to_linear(bg_srgb),
        "warp_lin": srgb_to_linear(warp_srgb),
        "is_motif": is_motif,
        "selvedge_mask": selvedge_mask,
        "aspect": aspect,
        "lattice": "square",
        "row_scale": np.ones(rows, dtype=np.float32),
        "grid_idx": None,
        "meta": meta,
    }


def load_brocade_input(input_path, grid_rows, default_rows, workdir, page=1, dpi=300,
                       manual_crop_y=None, ignore_siblings=False):
    bundle = discover_sibling_bundle(input_path)
    files = bundle["files"]
    ext = bundle["given_ext"]
    abs_path = bundle["given_path"]

    if not ignore_siblings:
        found_list = ", ".join(sorted(k for k in files if k != "adacad_wif"))
        print(f"[loom] Bundle '{bundle['stem_name']}': discovered [{found_list}]")
        if "json" in files:
            return load_librocade_json(files["json"], wif_path=files.get("wif"))
        if "wif" in files:
            return load_librocade_wif(files["wif"])
        if "csv" in files:
            return load_librocade_csv(files["csv"])
        # Fall through to visual/raster sibling if only pdf/svg/raster exist
        visual_path = files.get("pdf") or files.get("svg") or files.get("raster") or abs_path
    else:
        if not os.path.isfile(abs_path):
            raise FileNotFoundError(f"Input file not found: {abs_path}")
        if ext == ".json":
            return load_librocade_json(abs_path, wif_path=None, allow_sibling_wif=False)
        if ext == ".wif":
            return load_librocade_wif(abs_path)
        if ext == ".csv":
            return load_librocade_csv(abs_path)
        visual_path = abs_path

    v_ext = os.path.splitext(visual_path)[1].lower()
    if v_ext == ".svg":
        png_path = rasterize_svg_to_png(visual_path, workdir, dpi=dpi)
    else:
        png_path = rasterize_pdf_to_png(visual_path, workdir, page=page, dpi=dpi)

    img = bpy.data.images.load(png_path, check_existing=True)
    w, h = img.size
    buf = np.empty(w * h * 4, dtype=np.float32)
    img.pixels.foreach_get(buf)
    rgba = buf.reshape((h, w, 4))[::-1]
    alpha = rgba[:, :, 3:4]
    rgb = rgba[:, :, :3] * alpha + (1.0 - alpha)

    spec = analyze_brocade_rgb(rgb, grid_rows=grid_rows, default_rows=default_rows, manual_crop_y=manual_crop_y)
    spec.setdefault("warp_end_lin", None)
    spec.setdefault("selvedge_end_mask", None)
    spec.setdefault("wif_down_ends", None)
    spec.setdefault("native_ends", None)
    spec.setdefault("carry_gap", None)
    meta = spec["meta"]
    x0, x1, y0, y1 = meta["crop"]
    rows, cols = spec["is_motif"].shape
    print(
        f"[loom] Analyzed {w}x{h} -> core [{x0}:{x1}, {y0}:{y1}] -> {rows} picks x {cols} warps "
        f"| selvedges={meta['selvedge_cols']} | ground sRGB={np.round(meta['bg_srgb'], 2)} "
        f"| motif={meta['motif_pct']:.1f}%"
    )
    return spec


# ---------------------------------------------------------------------------
# 2. Loom Mesh Builders: Fine Warp Ends + Continuous Brocade Wefts
# ---------------------------------------------------------------------------

def loom_dims(width, height, rows, cols, ends, shed_depth, shed_height):
    """Every size that the meshes, the node groups and the tools must agree on."""
    dx, dy = width / cols, height / rows
    pitch = width / (cols * ends)
    warp_rad = min(0.52 * pitch, 0.30 * dy)
    ground_rad = 0.31 * min(dx * 1.5, dy)
    fringe_len = height * 0.068
    beam_y = -0.5 * height - fringe_len - height * 0.42
    sword_w = 0.33 * shed_depth
    sword_len = 1.42 * width
    shuttle_len = 0.30 * width
    return {
        "width": width, "height": height, "rows": rows, "cols": cols, "ends": ends,
        "dx": dx, "dy": dy, "pitch": pitch,
        "warp_rad": warp_rad, "ground_rad": ground_rad,
        "float_rad": 0.27 * dy,
        "warp_amp": ground_rad + 0.55 * warp_rad,
        "fringe_len": fringe_len, "beam_y": beam_y,
        "shed_depth": shed_depth, "shed_height": shed_height,
        "heddle_dist": 1.50 * shed_depth,
        "sword_w": sword_w, "sword_t": 0.145 * sword_w, "sword_len": sword_len,
        "sword_rest": 0.80 * shed_depth,
        "sword_park": 0.5 * width + 0.5 * sword_len + 0.12 + 0.05 * width,
        "shuttle_len": shuttle_len, "shuttle_rad": 0.030 * shed_depth,
        "shuttle_dist": 0.40 * shed_depth,
        "shuttle_park": 0.5 * width + 0.5 * shuttle_len + 0.25 + 0.25 * width,
        "weft_arc": 0.23 * shed_depth,
    }


def _bundle_edges(n, w_lo, w_hi, pitch, rng):
    """Random run boundaries: neighbouring warps cling together in groups w_lo to w_hi wide."""
    lo = max(2, int(round(w_lo / pitch)))
    hi = max(lo + 1, int(round(w_hi / pitch)))
    edges, e = [0], 0
    while e < n:
        e += int(rng.integers(lo, hi + 1))
        edges.append(min(e, n))
    return edges


def _bundle_offsets(edges, pitch):
    """Distance from every end to the middle of its bundle."""
    off = np.zeros(edges[-1], dtype=np.float32)
    for a, b in zip(edges[:-1], edges[1:]):
        if b > a:
            off[a:b] = (0.5 * (a + b - 1) - np.arange(a, b)) * pitch
    return off


def create_packed_shed_image(is_motif, tie_mask, dims, plan, wif_down_ends=None, seed=5):
    """
    One pixel per (warp end, row):
      R = 1 when this end stays down on the pattern pick (the float passes over it)
      G = 0.5 + sideways pull towards the middle of its bundle on that pick
      B = how far from the fell a coloured yarn lies at this end (0 = no yarn here)
    """
    rng = np.random.default_rng(seed)
    rows, cols, ends = is_motif.shape[0], is_motif.shape[1], dims["ends"]
    n_target = cols * ends
    if wif_down_ends is not None and wif_down_ends.shape[0] == rows:
        n_wif = wif_down_ends.shape[1]
        if n_wif == n_target:
            down = wif_down_ends.copy()
        else:
            idx_map = np.minimum(n_wif - 1, (np.arange(n_target) * n_wif) // n_target)
            down = wif_down_ends[:, idx_map]
    else:
        down = np.repeat(is_motif & ~tie_mask, ends, axis=1)
    n = down.shape[1]
    base = _bundle_edges(n, 0.014, 0.032, dims["pitch"], rng)
    rgba = np.ones((rows, n, 4), dtype=np.float32)
    rgba[:, :, 0] = down
    rgba[:, :, 2] = 0.0
    x_end = (np.arange(n) + 0.5) * dims["pitch"] - 0.5 * dims["width"]
    for r in range(rows):
        changes = (np.where(down[r, 1:] != down[r, :-1])[0] + 1).tolist()
        for v in plan[r]:
            x0, x1 = yarn_x_range(v, dims)
            here = (x_end > x0) & (x_end < x1)
            rgba[r, here, 2] = np.maximum(rgba[r, here, 2], rest_arc(x_end[here], x0, x1, v["lift"], dims))
        rgba[r, :, 1] = 0.5 + _bundle_offsets(sorted(set(base) | set(changes)), dims["pitch"])
    img = bpy.data.images.new("ShedDraftImg", width=n, height=rows, alpha=False, float_buffer=True)
    img.colorspace_settings.name = "Non-Color"
    img.pixels.foreach_set(rgba.ravel())
    img.pack()
    return img


def _polyline_object(name, strands, float_attrs):
    """strands: list of (points Nx3, rgb, {attr: scalar or N-array})."""
    counts = [len(s[0]) for s in strands]
    total = sum(counts)
    starts = np.cumsum([0] + counts[:-1])
    verts = np.concatenate([s[0] for s in strands]).astype(np.float32)
    first = np.ones(total, dtype=bool)
    first[starts] = False
    b = np.where(first)[0].astype(np.int32)
    edges = np.column_stack([b - 1, b])

    mesh = bpy.data.meshes.new(name + "Mesh")
    mesh.vertices.add(total)
    mesh.vertices.foreach_set("co", verts.ravel())
    mesh.edges.add(len(edges))
    mesh.edges.foreach_set("vertices", edges.ravel())
    mesh.update()

    rgba = np.ones((total, 4), dtype=np.float32)
    rgba[:, :3] = np.repeat(np.array([s[1] for s in strands], dtype=np.float32), counts, axis=0)
    mesh.attributes.new(name="thread_color", type="FLOAT_COLOR", domain="POINT").data.foreach_set(
        "color", rgba.ravel())
    for key in float_attrs:
        data = np.concatenate([np.broadcast_to(np.asarray(s[2][key], dtype=np.float32), (n,))
                               for s, n in zip(strands, counts)])
        mesh.attributes.new(name=key, type="FLOAT", domain="POINT").data.foreach_set(
            "value", np.ascontiguousarray(data))

    obj = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(obj)
    return obj


def build_warp_mesh(warp_lin, is_motif, selvedge_mask, tie_mask, dims,
                    warp_end_lin=None, selvedge_end_mask=None, wif_down_ends=None,
                    use_cloth_beam=True, seed=7):
    """
    `ends` fine warp yarns per stitch column. Each is two polylines:
      fringe -> cloth -> fringe, and the loom apron down to the warp beam.
    When `use_cloth_beam` is True, the top fringe stays tucked neatly inside the
    heading cloth beam while weaving (`relax == 0`), unfurling smoothly once cut.
    """
    rng = np.random.default_rng(seed)
    rows, cols, ends = dims["rows"], dims["cols"], dims["ends"]
    width, height, dy = dims["width"], dims["height"], dims["dy"]
    n = cols * ends
    amp, fringe_len = dims["warp_amp"], dims["fringe_len"]
    rest_dx = _bundle_offsets(_bundle_edges(n, 0.010, 0.024, dims["pitch"], rng), dims["pitch"])

    r_idx = np.arange(rows, dtype=np.float32)
    y_mid = 0.5 * height - (r_idx + 0.5) * dy
    tf = np.linspace(0.0, 1.0, 9)[1:]
    t_top = tf[::-1]
    n_ap = max(24, int(round(0.42 * height / dy)))
    t_ap = np.linspace(0.0, 1.0, n_ap + 1)

    use_wif_colors = warp_end_lin is not None and len(warp_end_lin) > 0
    use_wif_selv = selvedge_end_mask is not None and len(selvedge_end_mask) > 0
    use_wif_down = wif_down_ends is not None and wif_down_ends.shape[0] == rows

    strands = []
    for e in range(n):
        c = e // ends
        w_idx = min(len(warp_end_lin) - 1, (e * len(warp_end_lin)) // n) if use_wif_colors else c
        x = (e + 0.5) * dims["pitch"] - 0.5 * width
        seed_e, parity = float(rng.random()), (1.0 if e % 2 == 0 else -1.0)
        over = np.where((r_idx.astype(int) + e) % 2 == 0, amp, -amp)
        # Under a float the ends are pressed into the cloth; a tie/binding end rides over it.
        if use_wif_down:
            d_idx = min(wif_down_ends.shape[1] - 1, (e * wif_down_ends.shape[1]) // n)
            is_down_e = wif_down_ends[:, d_idx]
            # Bind-over wherever JSON marks motif but WIF explicitly lifts this warp end
            is_bind_e = is_motif[:, c] & ~is_down_e
            z_mid = np.where(is_down_e, 0.45 * over - 0.55 * amp,
                             np.where(is_bind_e, dims["ground_rad"] + 1.25 * dims["float_rad"], over))
        else:
            z_mid = np.where(is_motif[:, c],
                             np.where(tie_mask[:, c], dims["ground_rad"] + 1.5 * dims["float_rad"],
                                      0.45 * over - 0.55 * amp),
                             over)
        len_t = fringe_len * rng.uniform(0.78, 1.12)
        len_b = fringe_len * rng.uniform(0.78, 1.12)
        clump_t = 0.008 * math.sin(e * 0.42 / ends) + rng.uniform(-0.005, 0.005)
        clump_b = 0.007 * math.sin(e * 0.47 / ends + 1.2) + rng.uniform(-0.004, 0.004)
        wav = seed_e * math.tau
        # Subtle organic hand-spun wander so bare warps do not look like CAD wires
        wander_amp = 0.22 * dims["pitch"]
        wander_freq = rng.uniform(5.0, 9.0)

        xs = np.full(8 + rows + 8, x)
        top_dx_rel = clump_t * t_top ** 1.5 + 0.004 * np.sin(5.0 * t_top + wav) * t_top
        xs[:8] += top_dx_rel
        # Slight hand-spun organic wobble along cloth & lower warps
        ys = np.concatenate([0.5 * height + t_top * len_t, y_mid, -0.5 * height - tf * len_b])
        xs[8:] += wander_amp * np.sin(ys[8:] * wander_freq + wav)
        wz = np.concatenate([0.004 * np.cos(4.0 * t_top + wav) * t_top, z_mid,
                             0.006 * np.cos(4.0 * tf + wav) * tf])
        # While lashed to the ClothBeam (relax == 0), pull top fringe straight into the beam core
        if use_cloth_beam:
            tuck_dx = np.concatenate([-top_dx_rel, np.zeros(rows + 8)])
            tuck_dy = np.concatenate([-(t_top * len_t) + t_top * 0.012, np.zeros(rows + 8)])
            tuck_dz = np.concatenate([-t_top * 0.012, np.zeros(rows + 8)])
        else:
            tuck_dx = np.zeros(8 + rows + 8)
            tuck_dy = np.zeros(8 + rows + 8)
            tuck_dz = np.zeros(8 + rows + 8)
        fdx = np.concatenate([np.zeros(8 + rows),
                              clump_b * tf ** 1.6 + 0.003 * np.sin(5.0 * tf + wav) * tf])
        ridx = np.concatenate([-1.0 - 6.0 * t_top, r_idx, rows - 0.5 + tf * len_b / dy])
        common = {
            "col_u": (e + 0.5) / n, "col_parity": parity, "strand_seed": seed_e,
            "strand_radius": dims["warp_rad"] * (
                1.06 if (selvedge_end_mask[w_idx] if use_wif_selv else selvedge_mask[c]) else 1.0
            ),
            "rest_dx": rest_dx[e],
            "ground_arc": float(rest_arc(x, -0.5 * width, 0.5 * width, 0.0, dims)),
        }
        base_warp_rgb = warp_end_lin[w_idx] if use_wif_colors else warp_lin[c]
        rgb = base_warp_rgb * rng.uniform(0.92, 1.06)
        strands.append((np.column_stack([xs, ys, np.zeros_like(xs)]), rgb,
                        dict(common, row_index=ridx, woven_z=wz, fringe_dx=fdx,
                             tuck_dx=tuck_dx, tuck_dy=tuck_dy, tuck_dz=tuck_dz, is_apron=0.0)))
        y0 = ys[-1]
        y_ap = y0 + t_ap * (dims["beam_y"] - y0)
        x_ap = x + wander_amp * np.sin(y_ap * wander_freq + wav) * (1.0 - t_ap)
        strands.append((np.column_stack([x_ap, y_ap, np.zeros(n_ap + 1)]), rgb,
                        dict(common, row_index=rows + 999.0, woven_z=0.0, fringe_dx=0.0,
                             tuck_dx=0.0, tuck_dy=0.0, tuck_dz=0.0, is_apron=1.0)))

    obj = _polyline_object("LoomWarps", strands, (
        "row_index", "col_u", "col_parity", "woven_z", "fringe_dx", "tuck_dx", "tuck_dy", "tuck_dz",
        "rest_dx", "ground_arc", "strand_seed", "strand_radius", "is_apron"))
    print(f"[loom] Built {n} warp ends ({ends} per stitch, {len(obj.data.vertices):,} verts).")
    return obj


def classify_yarn_colors(grid_lin, is_motif, grid_idx):
    """
    Give each motif cell a yarn number, so that one colour in one row is one yarn.
    JSON input knows its yarns. For PDF/image input the sampled colours are grouped.
    """
    labels = np.zeros(is_motif.shape, dtype=np.int32)
    if not is_motif.any():
        return labels, np.zeros((1, 3), dtype=np.float32)
    px = grid_lin[is_motif]
    if grid_idx is not None:
        raw = grid_idx[is_motif]
        ids = np.unique(raw)
        lab = np.searchsorted(ids, raw)
    else:
        per = np.power(np.clip(px, 0.0, 1.0), 1.0 / 2.2)
        bins, inv, cnt = np.unique(np.round(per * 14.0).astype(int), axis=0,
                                   return_inverse=True, return_counts=True)
        inv = np.asarray(inv).ravel()
        centers = np.stack([np.bincount(inv, weights=per[:, k]) for k in range(3)], axis=1) / cnt[:, None]
        leaders = []
        for i in np.argsort(-cnt):
            if leaders and cnt[i] < 0.002 * len(per):
                break
            if all(np.linalg.norm(centers[i] - m) > 0.13 for m in leaders):
                leaders.append(centers[i])
            if len(leaders) >= 16:
                break
        lead = np.array(leaders)
        lab = np.argmin(np.linalg.norm(per[:, None, :] - lead[None], axis=-1), axis=1)
    n = int(lab.max()) + 1
    palette = np.stack([np.median(px[lab == k], axis=0) if (lab == k).any() else px[0] for k in range(n)])
    labels[is_motif] = lab
    return labels, palette.astype(np.float32)


def compute_tie_mask(is_motif, labels, lattice, max_float):
    """Long floats are caught under one warp every `max_float` stitches."""
    rows, cols = is_motif.shape
    tie = np.zeros((rows, cols), dtype=bool)
    if lattice == "pinzi":
        return tie
    for r in range(rows):
        c = 0
        while c < cols:
            if not is_motif[r, c]:
                c += 1
                continue
            a = c
            while c + 1 < cols and is_motif[r, c + 1] and labels[r, c + 1] == labels[r, a]:
                c += 1
            b = c
            c += 1
            if b - a + 1 <= max_float:
                continue
            last = a - 1
            for cc in range(a + 1, b):
                if (cc - last) > max_float or ((cc + r) % (max_float + 1) == 0 and (cc - last) >= 2):
                    tie[r, cc] = True
                    last = cc
    return tie


def plan_brocade_yarns(is_motif, labels, tie_mask, dims, technique="auto", carry_gap=None, seed=23):
    """
    Decide how the coloured yarns of each row are put in. One yarn has one colour.
      through: one yarn crosses the whole cloth and floats only where the chart has its
               colour (tong wei, the continuous weft). It is carried by a shuttle.
      local:   a short yarn of its own for each coloured area, on its own small bobbin
               (duan wei, the discontinuous weft).
    "auto" sends a row of one colour through, and also a colour that is used across most
    of the row. Other colours go in area by area. Yarns go in one after another.
    Returns, for each row, a list of dicts in working order, with the time slot `t0..t1`
    of each yarn inside the row's laying time and its real length in `sec`.
    """
    rng = np.random.default_rng(seed)
    rows, cols = is_motif.shape
    gap = int(carry_gap) if (carry_gap is not None and carry_gap >= 2) else max(2, int(round(0.08 * cols)))
    used = {}
    plan = []
    for r in range(rows):
        colours = np.unique(labels[r][is_motif[r]])
        through, local = [], []
        for lab in colours:
            on = is_motif[r] & (labels[r] == lab)
            cells = np.where(on)[0]
            cuts = np.where(np.diff(cells) > gap)[0]
            a = [int(cells[0])] + [int(cells[i + 1]) for i in cuts]
            b = [int(cells[i]) for i in cuts] + [int(cells[-1])]
            covered = sum(y - x + 1 for x, y in zip(a, b)) / cols
            whole = technique == "through" or (
                technique == "auto" and (len(colours) == 1 or covered > 0.45))
            if whole:
                used[lab] = used.get(lab, 0) + 1
                through.append({"lab": int(lab), "a": 0, "b": cols - 1, "full": True,
                                "forward": used[lab] % 2 == 1, "on": on, "sec": 0.60})
            else:
                for x, y in zip(a, b):
                    part = np.zeros(cols, dtype=bool)
                    part[x:y + 1] = on[x:y + 1]
                    local.append({"lab": int(lab), "a": x, "b": y, "full": False,
                                  "forward": r % 2 == 0, "on": part, "sec": 0.34})
        # The weaver works across the cloth, and back again on the next row.
        local.sort(key=lambda v: v["a"], reverse=r % 2 == 1)
        yarns = through + local
        total = sum(v["sec"] for v in yarns)
        t = 0.0
        for i, v in enumerate(yarns):
            v["t0"] = 0.95 * t / total
            t += v["sec"]
            v["t1"] = 0.95 * t / total
            # Separate yarns never lie in one exact line before they are beaten in.
            v["lift"] = (1.3 * dims["dy"] * i if v["full"] else
                         (1.3 * len(through) + 1.1 * float(rng.random())) * dims["dy"])
        plan.append(yarns)
    return plan


def yarn_x_range(v, dims):
    """Left and right end of a planned yarn. A through yarn runs from edge to edge."""
    x0, x1 = v["a"] * dims["dx"] - 0.5 * dims["width"], (v["b"] + 1) * dims["dx"] - 0.5 * dims["width"]
    return (x0, x1) if v["full"] else (x0 - 0.3 * dims["dx"], x1 + 0.3 * dims["dx"])


def yarn_reach(v, dims):
    """How far below the fell the bobbin or shuttle runs. Short yarns stay close to the fell."""
    x0, x1 = yarn_x_range(v, dims)
    return dims["shuttle_dist"] if v["full"] else min(dims["shuttle_dist"], 0.03 + 0.35 * (x1 - x0))


def rest_arc(x, x0, x1, lift, dims):
    """Distance from the fell of a yarn that lies loose in the shed: a shallow arc."""
    u = np.clip((x - x0) / max(x1 - x0, 1e-6), 0.0, 1.0)
    part = min(1.0, (x1 - x0) / dims["width"])
    hump = 4.0 * u * (1.0 - u) * part ** 0.5
    ripple = 0.06 * np.sin(x * 9.0 / dims["width"] + 40.0 * lift)
    return dims["weft_arc"] * (0.25 + 0.80 * hump + ripple) + lift


# How the pull of the hand turns into the position of the yarn's leading end.
def run_line(full, dims):
    """Leading end of the yarn = a * eased time + b, in parts of the yarn's own length."""
    if not full:
        return 1.30, -0.15
    park = dims["shuttle_park"]
    return 2.0 * park / dims["width"], 0.5 - (park + 0.34 * dims["shuttle_len"]) / dims["width"]


def build_weft_mesh(bg_lin, is_motif, palette, tie_mask, dims, plan,
                    lattice="square", row_scale=None, seed=19):
    """
    For each row: one ground weft, then the coloured yarns that `plan` lists. A coloured
    yarn floats over the motif and runs under the cloth between its floats. It is laid
    as two flat strands, which sit side by side the way soft floss does.
    `u_dir` is the distance along the yarn in the direction of work, from 0 to 1.
    """
    rng = np.random.default_rng(seed)
    rows, cols, ends = dims["rows"], dims["cols"], dims["ends"]
    width, height, dx, dy = dims["width"], dims["height"], dims["dx"], dims["dy"]
    if row_scale is None:
        row_scale = np.ones(rows, dtype=np.float32)
    n = cols * ends
    e_idx = np.arange(n)
    xs_g = (e_idx + 0.5) * dims["pitch"] - 0.5 * width
    subs = np.array([-0.40, 0.0, 0.40]) if lattice == "pinzi" else np.array([-0.36, 0.0, 0.36])
    k = len(subs)
    xs_cell = (((np.arange(cols)[:, None] + 0.5 + subs[None]) * dx) - 0.5 * width).ravel()

    z_top = dims["ground_rad"] + 0.9 * dims["warp_rad"] + 0.55 * dims["float_rad"]
    z_back = -(dims["ground_rad"] + 2.0 * dims["warp_rad"] + 0.9 * dims["float_rad"])
    strands = []

    def add(xs, y, zs, rgb, r, pat, rad, forward, x0, x1, lift, slot, full, reach):
        pts = np.column_stack([xs, np.full(len(xs), y), zs])
        u = np.clip((xs - x0) / (x1 - x0), 0.0, 1.0)
        run_a, run_b = run_line(full, dims)
        strands.append((pts, rgb, {
            "row_index": float(r), "is_pattern": pat, "strand_seed": float(rng.random()),
            "strand_radius": rad, "u_dir": u if forward else 1.0 - u,
            "slot_0": slot[0], "slot_1": slot[1], "run_a": run_a, "run_b": run_b,
            "reach": reach, "arc": rest_arc(xs, x0, x1, lift, dims)}))

    for r in range(rows):
        cy = 0.5 * height - (r + 0.5) * dy
        zs_g = np.where((r + e_idx) % 2 == 0, -0.22, 0.22) * dims["ground_rad"]
        add(xs_g, cy - 0.14 * dy, zs_g, bg_lin, r, 0.0, dims["ground_rad"], r % 2 == 1,
            -0.5 * width, 0.5 * width, 0.0, (0.0, 1.0), True, dims["shuttle_dist"])

        shift = 0.5 * dx if (lattice == "pinzi" and (rows - 1 - r) % 2 == 1) else 0.0
        order = {lab: i for i, lab in enumerate(sorted({v["lab"] for v in plan[r]}))}
        for v in plan[r]:
            on, a, b = v["on"], v["a"], v["b"]
            up = on & ~tie_mask[r]
            z = np.repeat(np.where(up, z_top, z_back - 0.6 * order[v["lab"]] * dims["float_rad"]), k)
            z[np.repeat(on & tie_mask[r], k)] = 0.15 * z_top
            edge_sub = np.tile(np.abs(subs) > 0.25, cols)
            if lattice == "pinzi":
                z = np.where(np.repeat(up, k) & edge_sub, 0.35 * z_top, z)
            else:
                # Cushion each stitch slightly at its center and curve softly down at float boundaries
                prev_up = np.concatenate([[False], up[:-1]])
                next_up = np.concatenate([up[1:], [False]])
                left_edge = np.tile(subs < -0.25, cols) & np.repeat(up & ~prev_up, k)
                right_edge = np.tile(subs > 0.25, cols) & np.repeat(up & ~next_up, k)
                z = np.where(left_edge | right_edge, 0.62 * z_top, z)
                center_sub = np.tile(np.abs(subs) < 0.05, cols) & np.repeat(up, k)
                z = np.where(center_sub, 1.06 * z_top, z)
            xs = xs_cell[a * k:(b + 1) * k] + shift
            zs = z[a * k:(b + 1) * k]
            if not v["full"]:
                # Tuck both ends down into the cloth.
                xs = np.concatenate([[xs[0] - 0.30 * dx], xs, [xs[-1] + 0.30 * dx]])
                zs = np.concatenate([[-0.5 * z_top], zs, [-0.5 * z_top]])
            x0, x1 = yarn_x_range(v, dims)
            rad = dims["float_rad"] * float(row_scale[r])
            tone = rng.uniform(0.94, 1.05)
            for side in (-1.0, 1.0):
                add(xs, cy + (0.06 + 0.23 * side) * dy, zs * (1.0 + 0.05 * side), palette[v["lab"]] * tone,
                    r, 1.0, rad, v["forward"], x0, x1, v["lift"], (v["t0"], v["t1"]), v["full"],
                    yarn_reach(v, dims))

    obj = _polyline_object("LoomWefts", strands, (
        "row_index", "is_pattern", "strand_seed", "strand_radius", "u_dir",
        "slot_0", "slot_1", "run_a", "run_b", "reach", "arc"))
    print(f"[loom] Built {len(strands):,} weft yarns ({len(obj.data.vertices):,} verts, "
          f"{int(tie_mask.sum())} warp ties).")
    return obj


def build_cotton_fuzz_mesh(grid_lin, bg_lin, is_motif, dims, r_focus_lo, r_focus_hi, seed=41):
    """
    Scatters short, ultra-fine curved cotton flyaway micro-fibers across the woven cloth
    (densest in the hero macro rows) to break up smooth cylindrical yarn silhouettes.
    """
    rng = np.random.default_rng(seed)
    rows, cols = dims["rows"], dims["cols"]
    width, height, dx, dy = dims["width"], dims["height"], dims["dx"], dims["dy"]
    z_surf = dims["ground_rad"] + 0.85 * dims["warp_rad"]
    fuzz_rad = 0.20 * dims["warp_rad"]

    strands = []
    # 2,400 dense hero-band micro-fibers + 1,000 subtle fibers across the rest of the cloth
    for count, lo_r, hi_r in ((2400, max(0, r_focus_lo), min(rows - 1, r_focus_hi)),
                              (1000, 0, rows - 1)):
        if hi_r < lo_r:
            continue
        for _ in range(count):
            r = int(rng.integers(lo_r, hi_r + 1))
            c = int(rng.integers(0, cols))
            x0 = (c + float(rng.random())) * dx - 0.5 * width
            y0 = 0.5 * height - (r + float(rng.random())) * dy
            z0 = z_surf + (0.65 * dims["float_rad"] if is_motif[r, c] else 0.0)
            flen = rng.uniform(0.0028, 0.0068)
            ang = rng.uniform(0.0, math.tau)
            elev = rng.uniform(0.25, 0.95)
            vx, vy = math.cos(ang) * math.cos(elev), math.sin(ang) * math.cos(elev)
            vz = math.sin(elev)
            bend = rng.uniform(-0.35, 0.35)
            pts = np.array([
                [x0, y0, z0],
                [x0 + 0.5 * flen * vx, y0 + 0.5 * flen * vy, z0 + 0.55 * flen * vz],
                [x0 + flen * (vx + bend * vy), y0 + flen * (vy - bend * vx), z0 + 0.80 * flen * vz],
            ], dtype=np.float32)
            base_c = grid_lin[r, c] if is_motif[r, c] else bg_lin
            # Slight dusty lightening so backlit cotton fuzz reads delicately
            rgb = np.clip(base_c * 0.82 + 0.14, 0.0, 1.0).astype(np.float32)
            strands.append((pts, rgb, {
                "row_index": float(r),
                "strand_radius": fuzz_rad * rng.uniform(0.75, 1.25),
            }))

    obj = _polyline_object("CottonFuzz", strands, ("row_index", "strand_radius"))
    print(f"[loom] Built {len(strands):,} hero cotton flyaway micro-fibers.")
    return obj


def create_fuzz_material():
    """Soft, matte translucent cotton fuzz shader."""
    mat = bpy.data.materials.new(name="CottonFuzzMat")
    ensure_use_nodes(mat)
    nt = mat.node_tree
    nt.nodes.clear()
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    set_input(bsdf, "Roughness", 0.96)
    set_input(bsdf, "Specular IOR Level", 0.04)
    set_input(bsdf, "Subsurface Weight", 0.35)
    if not set_input(bsdf, "Sheen Weight", 0.28):
        set_input(bsdf, "Sheen", 0.28)
    set_input(bsdf, "Sheen Roughness", 0.85)
    attr_col = nt.nodes.new("ShaderNodeAttribute")
    attr_col.attribute_name = "thread_color"
    nt.links.new(attr_col.outputs["Color"], bsdf.inputs["Base Color"])
    nt.links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    return mat


def attach_fuzz_motion(fuzz_obj, rig, material):
    """Reveals each micro-fiber smoothly once its row is woven."""
    g = GNGraph(fuzz_obj, "CottonFuzzReveal")
    ch = g.channels(rig)
    front_row = ch["row"] + ch["beaten"]
    woven = 1.0 - g.ramp(g.attr("row_index") - front_row, -0.6, 0.1)
    rad = g.attr("strand_radius") * g.max(woven, ch["relax"])
    m2c = g.node("GeometryNodeMeshToCurve")
    g.links.new(g.gin.outputs["Geometry"], m2c.inputs["Mesh"])
    set_rad = g.node("GeometryNodeSetCurveRadius")
    g.links.new(m2c.outputs["Curve"], set_rad.inputs["Curve"])
    g.links.new(rad.s, set_rad.inputs["Radius"])
    prof = g.node("GeometryNodeCurvePrimitiveCircle")
    prof.inputs["Resolution"].default_value = 4
    prof.inputs["Radius"].default_value = 1.0
    c2m = g.node("GeometryNodeCurveToMesh")
    g.links.new(set_rad.outputs["Curve"], c2m.inputs["Curve"])
    g.links.new(prof.outputs["Curve"], c2m.inputs["Profile Curve"])
    set_input(c2m, "Fill Caps", False)
    if "Scale" in c2m.inputs:
        g.links.new(rad.s, c2m.inputs["Scale"])
    set_mat = g.node("GeometryNodeSetMaterial")
    g.links.new(c2m.outputs["Mesh"], set_mat.inputs["Geometry"])
    set_mat.inputs["Material"].default_value = material
    g.links.new(set_mat.outputs["Geometry"], g.gout.inputs["Geometry"])


# ---------------------------------------------------------------------------
# 3. Materials: Seamless 3-Ply Helical Yarn + True Yarn-Tangent Anisotropy
# ---------------------------------------------------------------------------

def create_yarn_material_seamless():
    """Matte hand-spun cotton/ramie yarn shader with longitudinal fibers and 3-ply crevices."""
    mat = bpy.data.materials.new(name="LiBrocadeYarnMat")
    ensure_use_nodes(mat)
    nt = mat.node_tree
    nt.nodes.clear()
    links = nt.links

    out = nt.nodes.new("ShaderNodeOutputMaterial")
    out.location = (1080, 0)

    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.location = (680, 0)
    # Matte hand-spun cotton: kills silver/plastic glare while keeping tactile depth
    set_input(bsdf, "Roughness", 0.90)
    set_input(bsdf, "Specular IOR Level", 0.07)
    set_input(bsdf, "Anisotropic", 0.04)
    set_input(bsdf, "Anisotropic Rotation", 0.0)
    if not set_input(bsdf, "Sheen Weight", 0.14):
        set_input(bsdf, "Sheen", 0.14)
    set_input(bsdf, "Sheen Roughness", 0.90)
    set_input(bsdf, "Sheen Tint", (0.95, 0.94, 0.90, 1.0))

    attr_col = nt.nodes.new("ShaderNodeAttribute")
    attr_col.attribute_name = "thread_color"
    attr_col.location = (-620, 320)

    attr_seed = nt.nodes.new("ShaderNodeAttribute")
    attr_seed.attribute_name = "strand_seed"
    attr_seed.location = (-620, 120)

    map_val = nt.nodes.new("ShaderNodeMapRange")
    map_val.inputs["From Min"].default_value = 0.0
    map_val.inputs["From Max"].default_value = 1.0
    map_val.inputs["To Min"].default_value = 0.91
    map_val.inputs["To Max"].default_value = 1.08
    map_val.location = (-360, 120)

    hsv = nt.nodes.new("ShaderNodeHueSaturation")
    hsv.inputs["Saturation"].default_value = 0.98
    hsv.location = (-80, 240)

    attr_u = nt.nodes.new("ShaderNodeAttribute")
    attr_u.attribute_name = "yarn_u"
    attr_u.location = (-960, -180)

    attr_cx = nt.nodes.new("ShaderNodeAttribute")
    attr_cx.attribute_name = "yarn_cx"
    attr_cx.location = (-960, -340)

    attr_sy = nt.nodes.new("ShaderNodeAttribute")
    attr_sy.attribute_name = "yarn_sy"
    attr_sy.location = (-960, -500)

    attr_tan = nt.nodes.new("ShaderNodeAttribute")
    attr_tan.attribute_name = "yarn_tangent"
    attr_tan.location = (220, -480)
    norm_tan = nt.nodes.new("ShaderNodeVectorMath")
    norm_tan.operation = "NORMALIZE"
    norm_tan.location = (440, -480)

    theta = nt.nodes.new("ShaderNodeMath")
    theta.operation = "ARCTAN2"
    theta.location = (-720, -400)

    theta_3 = nt.nodes.new("ShaderNodeMath")
    theta_3.operation = "MULTIPLY"
    theta_3.inputs[1].default_value = 3.0
    theta_3.location = (-520, -400)

    u_twist = nt.nodes.new("ShaderNodeMath")
    u_twist.operation = "MULTIPLY"
    u_twist.inputs[1].default_value = 620.0
    u_twist.location = (-720, -180)

    seed_phase = nt.nodes.new("ShaderNodeMath")
    seed_phase.operation = "MULTIPLY"
    seed_phase.inputs[1].default_value = math.tau
    seed_phase.location = (-720, -20)

    u_plus_seed = nt.nodes.new("ShaderNodeMath")
    u_plus_seed.operation = "ADD"
    u_plus_seed.location = (-520, -180)

    helix_arg = nt.nodes.new("ShaderNodeMath")
    helix_arg.operation = "ADD"
    helix_arg.location = (-320, -280)

    ply_sin = nt.nodes.new("ShaderNodeMath")
    ply_sin.operation = "SINE"
    ply_sin.location = (-120, -280)

    ply_01 = nt.nodes.new("ShaderNodeMapRange")
    ply_01.inputs["From Min"].default_value = -1.0
    ply_01.inputs["From Max"].default_value = 1.0
    ply_01.inputs["To Min"].default_value = 0.0
    ply_01.inputs["To Max"].default_value = 1.0
    ply_01.location = (60, -280)

    # Longitudinally stretched spun-cotton micro-fibers
    u_noise = nt.nodes.new("ShaderNodeMath")
    u_noise.operation = "MULTIPLY"
    u_noise.inputs[1].default_value = 36.0
    u_noise.location = (-720, -680)

    cx_sc = nt.nodes.new("ShaderNodeMath")
    cx_sc.operation = "MULTIPLY"
    cx_sc.inputs[1].default_value = 1.6
    cx_sc.location = (-720, -820)

    seed_off = nt.nodes.new("ShaderNodeMath")
    seed_off.operation = "MULTIPLY"
    seed_off.inputs[1].default_value = 17.3
    seed_off.location = (-720, -960)

    cx_off = nt.nodes.new("ShaderNodeMath")
    cx_off.operation = "ADD"
    cx_off.location = (-520, -860)

    sy_sc = nt.nodes.new("ShaderNodeMath")
    sy_sc.operation = "MULTIPLY"
    sy_sc.inputs[1].default_value = 1.6
    sy_sc.location = (-520, -1000)

    comb_noise = nt.nodes.new("ShaderNodeCombineXYZ")
    comb_noise.location = (-320, -820)

    noise_fib = nt.nodes.new("ShaderNodeTexNoise")
    noise_fib.inputs["Scale"].default_value = 4.8
    noise_fib.inputs["Detail"].default_value = 5.0
    noise_fib.inputs["Roughness"].default_value = 0.78
    noise_fib.location = (-100, -820)

    m_ply = nt.nodes.new("ShaderNodeMath")
    m_ply.operation = "MULTIPLY"
    m_ply.inputs[1].default_value = 0.58
    m_ply.location = (240, -240)

    m_fib = nt.nodes.new("ShaderNodeMath")
    m_fib.operation = "MULTIPLY"
    m_fib.inputs[1].default_value = 0.42
    m_fib.location = (240, -680)

    m_sum = nt.nodes.new("ShaderNodeMath")
    m_sum.operation = "ADD"
    m_sum.location = (400, -320)

    bump = nt.nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.24
    bump.inputs["Distance"].default_value = 0.0011
    bump.location = (520, -180)

    rough_map = nt.nodes.new("ShaderNodeMapRange")
    rough_map.inputs["From Min"].default_value = 0.0
    rough_map.inputs["From Max"].default_value = 1.0
    rough_map.inputs["To Min"].default_value = 0.84
    rough_map.inputs["To Max"].default_value = 0.96
    rough_map.location = (400, 20)

    # Richer inter-ply crevice darkening so twisted strands separate without sheen
    ao_mix = nt.nodes.new("ShaderNodeMix")
    ao_mix.data_type = "RGBA"
    ao_mix.blend_type = "MULTIPLY"
    ao_mix.inputs["Factor"].default_value = 0.34
    ao_mix.location = (400, 240)

    links.new(attr_col.outputs["Color"], hsv.inputs["Color"])
    links.new(attr_seed.outputs["Fac"], map_val.inputs["Value"])
    links.new(map_val.outputs["Result"], hsv.inputs["Value"])
    links.new(hsv.outputs["Color"], enabled_input(ao_mix, "A"))
    links.new(ply_01.outputs["Result"], enabled_input(ao_mix, "B"))
    links.new(enabled_output(ao_mix, "Result"), bsdf.inputs["Base Color"])

    links.new(attr_sy.outputs["Fac"], theta.inputs[0])
    links.new(attr_cx.outputs["Fac"], theta.inputs[1])
    links.new(theta.outputs[0], theta_3.inputs[0])
    links.new(attr_u.outputs["Fac"], u_twist.inputs[0])
    links.new(attr_seed.outputs["Fac"], seed_phase.inputs[0])
    links.new(u_twist.outputs[0], u_plus_seed.inputs[0])
    links.new(seed_phase.outputs[0], u_plus_seed.inputs[1])
    links.new(theta_3.outputs[0], helix_arg.inputs[0])
    links.new(u_plus_seed.outputs[0], helix_arg.inputs[1])
    links.new(helix_arg.outputs[0], ply_sin.inputs[0])
    links.new(ply_sin.outputs[0], ply_01.inputs["Value"])

    links.new(attr_u.outputs["Fac"], u_noise.inputs[0])
    links.new(attr_cx.outputs["Fac"], cx_sc.inputs[0])
    links.new(attr_seed.outputs["Fac"], seed_off.inputs[0])
    links.new(cx_sc.outputs[0], cx_off.inputs[0])
    links.new(seed_off.outputs[0], cx_off.inputs[1])
    links.new(attr_sy.outputs["Fac"], sy_sc.inputs[0])
    links.new(u_noise.outputs[0], comb_noise.inputs["X"])
    links.new(cx_off.outputs[0], comb_noise.inputs["Y"])
    links.new(sy_sc.outputs[0], comb_noise.inputs["Z"])
    links.new(comb_noise.outputs["Vector"], noise_fib.inputs["Vector"])

    links.new(ply_01.outputs["Result"], m_ply.inputs[0])
    links.new(noise_fib.outputs["Fac"], m_fib.inputs[0])
    links.new(m_ply.outputs[0], m_sum.inputs[0])
    links.new(m_fib.outputs[0], m_sum.inputs[1])
    links.new(m_sum.outputs[0], bump.inputs["Height"])
    links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])

    links.new(m_sum.outputs[0], rough_map.inputs["Value"])
    links.new(rough_map.outputs["Result"], bsdf.inputs["Roughness"])

    if "Tangent" in bsdf.inputs:
        links.new(attr_tan.outputs["Vector"], norm_tan.inputs[0])
        links.new(norm_tan.outputs["Vector"], bsdf.inputs["Tangent"])

    links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    return mat


def create_hardwood_material():
    mat = bpy.data.materials.new(name="LoomHardwoodMat")
    ensure_use_nodes(mat)
    nt = mat.node_tree
    nt.nodes.clear()
    links = nt.links

    out = nt.nodes.new("ShaderNodeOutputMaterial")
    out.location = (520, 0)
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.location = (220, 0)
    set_input(bsdf, "Roughness", 0.42)
    set_input(bsdf, "Coat Weight", 0.12)

    tc = nt.nodes.new("ShaderNodeTexCoord")
    tc.location = (-560, 0)
    mp = nt.nodes.new("ShaderNodeMapping")
    mp.inputs["Scale"].default_value = (1.5, 18.0, 18.0)
    mp.location = (-360, 0)

    noise = nt.nodes.new("ShaderNodeTexNoise")
    noise.inputs["Scale"].default_value = 6.0
    noise.inputs["Detail"].default_value = 6.0
    noise.inputs["Distortion"].default_value = 1.4
    noise.location = (-160, 0)

    ramp = nt.nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.elements[0].position = 0.22
    ramp.color_ramp.elements[0].color = (0.09, 0.042, 0.018, 1.0)
    ramp.color_ramp.elements[1].position = 0.78
    ramp.color_ramp.elements[1].color = (0.24, 0.115, 0.048, 1.0)
    ramp.location = (20, 120)

    bump = nt.nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.08
    bump.inputs["Distance"].default_value = 0.002
    bump.location = (20, -140)

    links.new(tc.outputs["Object"], mp.inputs["Vector"])
    links.new(mp.outputs["Vector"], noise.inputs["Vector"])
    links.new(noise.outputs["Fac"], ramp.inputs["Fac"])
    links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])
    links.new(noise.outputs["Fac"], bump.inputs["Height"])
    links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    links.new(bsdf.outputs["BSDF"], out.inputs["Surface"])
    return mat


# ---------------------------------------------------------------------------
# 4. Geometry Nodes: Taut Warps, Yarn Lay and the Smooth Yarn Sweep
# ---------------------------------------------------------------------------

def add_yarn_sweep_stage(nodes, links, curve_socket, rad_socket, material,
                         profile_res=6, spline_res=3, x_start=600):
    set_type = nodes.new("GeometryNodeCurveSplineType")
    set_type.spline_type = "CATMULL_ROM"
    set_type.location = (x_start - 420, 200)
    links.new(curve_socket, set_type.inputs["Curve"])

    set_res = nodes.new("GeometryNodeSetSplineResolution")
    set_res.inputs["Resolution"].default_value = spline_res
    set_res.location = (x_start - 220, 200)
    links.new(set_type.outputs["Curve"], set_res.inputs["Geometry"])

    sp_curve = nodes.new("GeometryNodeSplineParameter")
    sp_curve.location = (x_start - 220, -120)

    store_u = nodes.new("GeometryNodeStoreNamedAttribute")
    store_u.data_type = "FLOAT"
    store_u.domain = "POINT"
    store_u.inputs["Name"].default_value = "yarn_u"
    store_u.location = (x_start, 200)
    links.new(set_res.outputs["Geometry"], store_u.inputs["Geometry"])
    links.new(sp_curve.outputs["Length"], enabled_input(store_u, "Value"))

    tan_in = nodes.new("GeometryNodeInputTangent")
    tan_in.location = (x_start, -120)

    store_tan = nodes.new("GeometryNodeStoreNamedAttribute")
    store_tan.data_type = "FLOAT_VECTOR"
    store_tan.domain = "POINT"
    store_tan.inputs["Name"].default_value = "yarn_tangent"
    store_tan.location = (x_start + 200, 200)
    links.new(store_u.outputs["Geometry"], store_tan.inputs["Geometry"])
    links.new(tan_in.outputs["Tangent"], enabled_input(store_tan, "Value"))

    set_rad = nodes.new("GeometryNodeSetCurveRadius")
    set_rad.location = (x_start + 400, 200)
    links.new(store_tan.outputs["Geometry"], set_rad.inputs["Curve"])
    links.new(rad_socket, set_rad.inputs["Radius"])

    prof = nodes.new("GeometryNodeCurvePrimitiveCircle")
    prof.inputs["Resolution"].default_value = profile_res
    prof.inputs["Radius"].default_value = 1.0
    prof.location = (x_start - 200, -340)

    sp_prof = nodes.new("GeometryNodeSplineParameter")
    sp_prof.location = (x_start - 200, -520)

    ang_mul = nodes.new("ShaderNodeMath")
    ang_mul.operation = "MULTIPLY"
    ang_mul.inputs[1].default_value = math.tau
    ang_mul.location = (x_start, -520)
    links.new(sp_prof.outputs["Factor"], ang_mul.inputs[0])

    cos_n = nodes.new("ShaderNodeMath")
    cos_n.operation = "COSINE"
    cos_n.location = (x_start + 180, -460)
    links.new(ang_mul.outputs[0], cos_n.inputs[0])

    sin_n = nodes.new("ShaderNodeMath")
    sin_n.operation = "SINE"
    sin_n.location = (x_start + 180, -600)
    links.new(ang_mul.outputs[0], sin_n.inputs[0])

    store_cx = nodes.new("GeometryNodeStoreNamedAttribute")
    store_cx.data_type = "FLOAT"
    store_cx.domain = "POINT"
    store_cx.inputs["Name"].default_value = "yarn_cx"
    store_cx.location = (x_start + 380, -340)
    links.new(prof.outputs["Curve"], store_cx.inputs["Geometry"])
    links.new(cos_n.outputs[0], enabled_input(store_cx, "Value"))

    store_sy = nodes.new("GeometryNodeStoreNamedAttribute")
    store_sy.data_type = "FLOAT"
    store_sy.domain = "POINT"
    store_sy.inputs["Name"].default_value = "yarn_sy"
    store_sy.location = (x_start + 580, -340)
    links.new(store_cx.outputs["Geometry"], store_sy.inputs["Geometry"])
    links.new(sin_n.outputs[0], enabled_input(store_sy, "Value"))

    c2m = nodes.new("GeometryNodeCurveToMesh")
    c2m.location = (x_start + 640, 200)
    links.new(set_rad.outputs["Curve"], c2m.inputs["Curve"])
    links.new(store_sy.outputs["Geometry"], c2m.inputs["Profile Curve"])
    set_input(c2m, "Fill Caps", True)
    if "Scale" in c2m.inputs:
        links.new(rad_socket, c2m.inputs["Scale"])

    smooth = nodes.new("GeometryNodeSetShadeSmooth")
    smooth.location = (x_start + 840, 200)
    links.new(c2m.outputs["Mesh"], smooth.inputs["Geometry"])
    set_input(smooth, "Shade Smooth", True)

    set_mat = nodes.new("GeometryNodeSetMaterial")
    set_mat.location = (x_start + 1040, 200)
    links.new(smooth.outputs["Geometry"], set_mat.inputs["Geometry"])
    set_mat.inputs["Material"].default_value = material
    return set_mat.outputs["Geometry"]


class Ex:
    """Wraps a geometry-node socket so that the motion can be written as arithmetic."""

    def __init__(self, g, socket):
        self.g, self.s = g, socket

    def __add__(self, o): return self.g.m("ADD", self, o)
    def __radd__(self, o): return self.g.m("ADD", o, self)
    def __sub__(self, o): return self.g.m("SUBTRACT", self, o)
    def __rsub__(self, o): return self.g.m("SUBTRACT", o, self)
    def __mul__(self, o): return self.g.m("MULTIPLY", self, o)
    def __rmul__(self, o): return self.g.m("MULTIPLY", o, self)
    def __truediv__(self, o): return self.g.m("DIVIDE", self, o)


class GNGraph:
    def __init__(self, obj, name):
        mod = obj.modifiers.new(name=name, type="NODES")
        ng = bpy.data.node_groups.new("GN_" + name, "GeometryNodeTree")
        mod.node_group = ng
        ng.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
        ng.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
        self.nodes, self.links = ng.nodes, ng.links
        self._i = 0
        self.gin = self.node("NodeGroupInput")
        self.gout = self.node("NodeGroupOutput")

    def node(self, kind):
        nd = self.nodes.new(kind)
        nd.location = (-1800 + 190 * (self._i % 12), -170 * (self._i // 12))
        self._i += 1
        return nd

    def plug(self, value, socket):
        if isinstance(value, Ex):
            self.links.new(value.s, socket)
        else:
            socket.default_value = value

    def m(self, op, *args, clamp=False):
        nd = self.node("ShaderNodeMath")
        nd.operation = op
        nd.use_clamp = clamp
        for i, a in enumerate(args):
            self.plug(float(a) if isinstance(a, (int, float)) else a, nd.inputs[i])
        return Ex(self, nd.outputs[0])

    def max(self, a, b): return self.m("MAXIMUM", a, b)
    def smax(self, a, b, k): return self.m("SMOOTH_MAX", a, b, k)
    def smin(self, a, b, k): return self.m("SMOOTH_MIN", a, b, k)
    def clamp(self, a): return self.m("ADD", a, 0.0, clamp=True)
    def lerp(self, a, b, t): return a + (b - a) * t

    def ramp(self, v, lo, hi, kind="SMOOTHSTEP"):
        """0..1 eased step of v between lo and hi."""
        nd = self.node("ShaderNodeMapRange")
        nd.interpolation_type = kind
        nd.clamp = True
        for key, val in (("Value", v), ("From Min", lo), ("From Max", hi)):
            self.plug(val, nd.inputs[key])
        return Ex(self, nd.outputs["Result"])

    def attr(self, name):
        nd = self.node("GeometryNodeInputNamedAttribute")
        nd.data_type = "FLOAT"
        nd.inputs["Name"].default_value = name
        return Ex(self, enabled_output(nd, "Attribute"))

    def split(self, socket):
        nd = self.node("ShaderNodeSeparateXYZ")
        self.links.new(socket, nd.inputs["Vector"])
        return [Ex(self, nd.outputs[i]) for i in range(3)]

    def vec(self, x=0.0, y=0.0, z=0.0):
        nd = self.node("ShaderNodeCombineXYZ")
        for v, s in zip((x, y, z), nd.inputs):
            self.plug(v, s)
        return nd.outputs["Vector"]

    def channels(self, rig):
        """Read the per-frame loom state from the rig empties."""
        out = {}
        for empty, names in rig:
            nd = self.node("GeometryNodeObjectInfo")
            nd.transform_space = "ORIGINAL"
            nd.inputs["Object"].default_value = empty
            out.update(zip(names, self.split(nd.outputs["Location"])))
        return out

    def move_and_sweep(self, offset, radius, material, profile_res, spline_res):
        m2c = self.node("GeometryNodeMeshToCurve")
        self.links.new(self.gin.outputs["Geometry"], m2c.inputs["Mesh"])
        sp = self.node("GeometryNodeSetPosition")
        self.links.new(m2c.outputs["Curve"], sp.inputs["Geometry"])
        self.links.new(offset, sp.inputs["Offset"])
        mesh = add_yarn_sweep_stage(self.nodes, self.links, sp.outputs["Geometry"], radius.s, material,
                                    profile_res=profile_res, spline_res=spline_res, x_start=1000)
        self.links.new(mesh, self.gout.inputs["Geometry"])


def pushed_by_sword(g, ch, y):
    """The sword meets the lowest part of a loose yarn first and its ends last."""
    return g.m("MINIMUM", g.max(y, ch["front"]), 0.0) * (1.0 - ch["fast"])


def attach_warp_motion(warp_obj, rig, shed_img, material, dims, profile_res=6, spline_res=2):
    g = GNGraph(warp_obj, "WarpTension")
    ch = g.channels(rig)
    height, dy, rows = dims["height"], dims["dy"], dims["rows"]
    pos = g.node("GeometryNodeInputPosition")
    x, y, _ = g.split(pos.outputs["Position"])
    col_u, seed, parity = g.attr("col_u"), g.attr("strand_seed"), g.attr("col_parity")

    # Distance below the fell line (the last beaten pick).
    front_row = ch["row"] + ch["beaten"]
    fell = 0.5 * height - front_row * dy
    dist = fell - y
    woven = 1.0 - g.ramp(g.attr("row_index") - front_row, -0.9, 0.0)

    # Which layer is this end in for the current pick?
    tex = g.node("GeometryNodeImageTexture")
    tex.interpolation = "Closest"
    tex.extension = "EXTEND"
    tex.inputs["Image"].default_value = shed_img
    g.links.new(g.vec(col_u, g.clamp((ch["row"] + 0.5) / float(rows))), tex.inputs["Vector"])
    rgb = g.node("FunctionNodeSeparateColor")
    g.links.new(tex.outputs["Color"], rgb.inputs["Color"])
    pat_dir = 1.0 - Ex(g, rgb.outputs["Red"]) * 2.0
    bundle_dx = Ex(g, rgb.outputs["Green"]) - 0.5
    yarn_arc = Ex(g, rgb.outputs["Blue"])
    tab_dir = parity * (1.0 - g.m("MODULO", ch["row"], 2.0) * 2.0)
    layer = g.lerp(g.lerp(tab_dir, pat_dir, ch["is_pat"]), parity, ch["fast"])

    # Taut thread: straight from the fell to whatever props it up, straight on to the beam.
    def tent(support_dist):
        up = dist / g.max(support_dist, 0.008)
        down = (y - dims["beam_y"]) / g.max(fell - support_dist - dims["beam_y"], 0.05)
        return g.max(g.smin(up, down, 0.10), 0.0)

    # The heddle does not lift all ends at the same instant.
    lag = seed * 0.16 + g.m("SINE", col_u * 9.0 + ch["row"]) * 0.07 + 0.07
    lift = g.ramp(ch["lift"] * 1.30 - lag, 0.0, 1.0)
    z_heddle = tent(dims["heddle_dist"]) * lift * dims["shed_height"] * (seed * 0.12 + 0.94)
    # The sword props up only the ends that its tip has already passed.
    tip = ch["sword_x"] - 0.5 * dims["sword_len"]
    on_sword = g.ramp(x - tip, 0.0, 0.08 * dims["width"])
    sword_d = ch["sword_d"] - ch["beaten"] * dy
    z_sword = tent(sword_d) * on_sword * ch["sword_h"] * 1.12
    mag = g.smax(z_heddle, z_sword, 0.004)

    # Bend over and under the yarn lying in the shed.
    arc = g.lerp(g.attr("ground_arc"), yarn_arc, ch["is_pat"])
    lay_off = pushed_by_sword(g, ch, arc * ch["settle"] * -1.0)
    weft_y = 0.5 * height - (ch["row"] + 0.5) * dy + lay_off
    near = 1.0 - g.ramp(g.m("ABSOLUTE", y - weft_y), 0.25 * dy, 2.4 * dy)
    laid = g.ramp(lay_off * -1.0, 0.0, 1.6 * dy) * (1.0 - ch["fast"])
    mag = g.max(mag, near * laid * (dims["float_rad"] + 0.8 * dims["warp_rad"]))

    # Short, damped shiver after each lift and beat.
    span = g.clamp(dist / (2.2 * dims["shed_depth"]))
    shiver = g.m("SINE", span * math.pi) * ch["ring"] * (seed - 0.35)
    z_bare = layer * mag + shiver

    # Subtler natural warp grouping below the fell (avoids stark venetian-blind gaps).
    openness = g.clamp(mag / (0.35 * dims["shed_height"]))
    cling = g.ramp(dist, 0.0, 0.42 * dims["shed_depth"]) * (
        1.0 - g.ramp(dist, 0.9 * dims["shed_depth"], 3.0 * dims["shed_depth"]) * 0.75)
    pull = (bundle_dx * ch["is_pat"] * openness * 0.16 * (1.0 - ch["fast"]) + g.attr("rest_dx") * 0.14)
    pull = pull * cling * (1.0 - ch["relax"])

    unrelaxed = 1.0 - ch["relax"]
    dz = g.lerp(z_bare, g.attr("woven_z"), g.max(woven, ch["relax"])) + g.attr("tuck_dz") * unrelaxed
    # Top fringe stays tucked neatly behind ClothBeam until cut (`relax`), bottom fringe unfurls once cut.
    dx = pull * (1.0 - woven) + g.attr("fringe_dx") * ch["relax"] + g.attr("tuck_dx") * unrelaxed
    dy_off = g.attr("is_apron") * ch["cut"] * -1.0 + g.attr("tuck_dy") * unrelaxed
    g.move_and_sweep(g.vec(dx, dy_off, dz), g.attr("strand_radius"), material, profile_res, spline_res)


def attach_weft_motion(weft_obj, rig, material, dims, profile_res=6, spline_res=2):
    g = GNGraph(weft_obj, "WeftLay")
    ch = g.channels(rig)
    row, is_pat, u = g.attr("row_index"), g.attr("is_pattern"), g.attr("u_dir")
    past = g.m("LESS_THAN", row, ch["row"] - 0.5)
    active = (1.0 - past) * g.m("LESS_THAN", row, ch["row"] + 0.5)

    same = is_pat * ch["is_pat"] + (1.0 - is_pat) * (1.0 - ch["is_pat"])   # the yarn being laid now
    done = is_pat * (1.0 - ch["is_pat"])                                   # brocade already beaten in
    # Each yarn has its own turn. Its leading end follows its own bobbin or shuttle.
    turn = g.ramp(ch["lay"], g.attr("slot_0"), g.attr("slot_1"), "SMOOTHERSTEP")
    tip = g.clamp(turn * g.attr("run_a") + g.attr("run_b"))
    tip = g.lerp(tip, ch["lay"], ch["fast"])
    laid = g.ramp(tip * 1.01 - u, 0.0, 0.008)
    # In the time-lapse the yarns of a row are laid together.
    shown = g.lerp(same * laid + done, laid, ch["fast"])
    visible = past + active * shown

    # First a straight line from the edge of the last float to the bobbin, then a loose arc.
    slack = g.max(ch["settle"], g.ramp(ch["lay"], g.attr("slot_1"), g.attr("slot_1") + 0.12))
    trail = g.clamp(u / g.max(tip, 0.001)) * g.attr("reach") * -1.0
    off = pushed_by_sword(g, ch, g.lerp(trail, g.attr("arc") * -1.0, slack)) * active * same
    loose = g.ramp(off * -1.0, 0.0, 1.6 * dims["dy"])
    pos = g.node("GeometryNodeInputPosition")
    _, _, z = g.split(pos.outputs["Position"])
    g.move_and_sweep(g.vec(0.0, off, z * loose * -0.94), g.attr("strand_radius") * visible,
                     material, profile_res, spline_res)


# ---------------------------------------------------------------------------
# 5. The Weaver: Timeline, Loom State and Wooden Tools
# ---------------------------------------------------------------------------
#
# A brocade row is two picks, each made in the order a backstrap weaver works:
#   lift the heddle -> slide the sword in flat -> turn it on edge to hold the shed
#   -> pass the shuttle -> leave the yarn in an arc -> turn the sword flat
#   -> beat twice -> draw the sword out.
# All of it is worked out here per moment in time; the node groups only read it.

CHANNELS = (
    ("row", "is_pat", "lift"),
    ("sword_x", "sword_d", "sword_h"),
    ("lay", "settle", "front"),
    ("beaten", "ring", "fast"),
    ("relax", "cut", "forward"),
)
LAY_START, LAY_SHARE = 0.36, 0.20   # when in a pick the yarn is laid, and for how long
PATTERN_SHARE = 0.56   # part of a row's time that goes to the brocade pick


def ease(t, a, b):
    """Smootherstep: starts and stops with no jolt in speed or acceleration."""
    t = max(0.0, min(1.0, (t - a) / (b - a)))
    return t * t * t * (t * (6.0 * t - 15.0) + 10.0)


def mix(a, b, t):
    return a + (b - a) * t


class LoomTimeline:
    def __init__(self, is_motif, dims, plan, mode, seconds, fps, start_row_frac, hero_picks, macro_rows):
        self.d, self.mode, self.fps, self.plan = dims, mode, fps, plan
        self.rows = rows = dims["rows"]
        self.has_pat = is_motif.any(axis=1)
        n = 0
        if mode != "full-growth":
            n = macro_rows if mode == "macro-pick" else min(hero_picks, max(1, rows // 4))
            n = max(1, min(n, rows))
        self.r0 = self._pick_start(is_motif, start_row_frac, n) if n else 0
        self.r1 = min(rows, self.r0 + n)

        # Seconds are counted for a slow row of 5 s, in which one shuttle takes 0.56 s.
        # A slow row with many yarns gets more time, because each one is put in by itself.
        brocade_sec = 5.0 * PATTERN_SHARE
        self.extra = np.zeros(rows)
        for r in range(self.r0, self.r1):
            laying = min(4.0, sum(v["sec"] for v in plan[r]))
            self.extra[r] = max(0.0, laying / brocade_sec - LAY_SHARE)
        # A plain row has no brocade pick and so takes less time.
        self.cost = np.where(self.has_pat, 1.0 + self.extra * PATTERN_SHARE, 1.0 - PATTERN_SHARE)
        self.cum = np.concatenate([[0.0], np.cumsum(self.cost)])
        slow = 5.0 * float(self.cost[self.r0:self.r1].sum())

        if mode == "full-growth":
            self.T = float(seconds) if seconds > 0 else 20.0
            self.t1, self.t2 = 0.0, 0.84 * self.T
        elif mode == "macro-pick":
            self.T = float(seconds) if seconds > 0 else slow / 0.96
            self.t1 = self.t2 = 0.96 * self.T
        else:
            self.T = float(seconds) if seconds > 0 else slow + 10.0
            self.t1 = self.T * slow / (slow + 10.0)
            self.t2 = self.t1 + 0.60 * (self.T - self.t1)
        self.w0, self.w1, self.w_end = self.cum[self.r0], self.cum[self.r1], self.cum[rows]
        self.relax_len = min(1.4, 0.16 * (self.T - self.t1))
        if self.t2 > self.t1:
            self._plan_lapse()

    def _pick_start(self, is_motif, frac, n):
        """Start on rows with plenty of brocade, or the opening shed has nothing to show."""
        last = max(0, self.rows - n - 1)
        if frac is not None:
            return int(max(0, min(last, math.floor(frac * self.rows))))
        m = is_motif.astype(np.int8)
        busy = np.abs(np.diff(m, axis=1)).sum(axis=1) + 0.25 * m.sum(axis=1)
        lo, hi = int(0.30 * self.rows), int(0.50 * self.rows)
        best = max(range(lo, max(lo + 1, hi)),
                   key=lambda r: busy[r:r + n].sum() + 20.0 * self.has_pat[r:r + n].sum())
        return int(max(0, min(last, best)))

    def work_at(self, t):
        """Work done by time t. Steady at first, then speeding up with no visible join."""
        if t < self.t1:
            return self.w0 + (self.w1 - self.w0) * t / self.t1
        if self.t2 <= self.t1:
            return self.w1
        return float(np.interp(t, self.lapse_t, self.lapse_w))

    def _plan_lapse(self):
        """Time-lapse speed: leaves the weaver's pace gently, runs, and slows for the last rows."""
        x = np.linspace(0.0, 1.0, 2001)
        span, left = self.t2 - self.t1, self.w_end - self.w1
        up = np.array([ease(v, 0.0, 0.55) for v in x])
        down = np.array([1.0 - 0.75 * ease(v, 0.72, 1.0) for v in x])
        bump = up * down
        v0 = (self.w1 - self.w0) / self.t1 if self.t1 > 0 else 0.0
        v0 = min(v0, 0.9 * left / span)
        def area(y):
            return np.concatenate([[0.0], np.cumsum(0.5 * (y[1:] + y[:-1]))]) * (span / 2000.0)
        base, extra = area(v0 * (1.0 - up)), area(bump)
        self.lapse_t = self.t1 + x * span
        self.lapse_w = self.w1 + base + extra * (left - base[-1]) / extra[-1]

    def locate(self, w):
        if w >= self.w_end - 1e-7:
            return self.rows, 0.0
        r = int(np.searchsorted(self.cum, w + 1e-9, side="right") - 1)
        done = (w - self.cum[r]) / self.cost[r]
        return r, max(0.0, min(1.0, done))

    def phase(self, r, q):
        """Which pick of row r is being made, and how far along its steps it is (0..1)."""
        if r >= self.rows:
            return False, 0.0
        if not self.has_pat[r]:
            return False, q
        x = self.extra[r]
        v = q * self.cost[r] / PATTERN_SHARE
        if v >= 1.0 + x:
            return False, (v - 1.0 - x) * PATTERN_SHARE / (1.0 - PATTERN_SHARE)
        if v > LAY_START:                       # stretch only the laying of the yarns
            v = (LAY_START + (v - LAY_START) * LAY_SHARE / (LAY_SHARE + x)
                 if v < LAY_START + LAY_SHARE + x else v - x)
        return True, v

    def smooth_fell(self, t):
        """Height of the fell line averaged over about a second, for the camera to follow."""
        ts = [max(0.0, t + 0.15 * k) for k in range(-4, 5)]
        r = np.interp([self.work_at(u) for u in ts], self.cum, np.arange(self.rows + 1))
        return 0.5 * self.d["height"] - float(np.mean(r)) * self.d["dy"]

    def state(self, t):
        d, dy = self.d, self.d["dy"]
        w = self.work_at(t)
        r, q = self.locate(w)
        speed = (self.work_at(t + 0.05) - self.work_at(max(0.0, t - 0.05))) / (0.05 + min(t, 0.05))
        finished = r >= self.rows
        fast = 1.0 if finished or self.mode == "full-growth" else ease(speed, 0.9, 2.4)
        if self.mode == "hero-showcase":
            # Be in the time-lapse rhythm before the first fast row calls for a full shed.
            fast = max(fast, ease(t, self.t1, self.t1 + 0.14 * (self.t2 - self.t1)))

        is_pat, p = self.phase(r, q)
        block = PATTERN_SHARE if is_pat else 1.0 - PATTERN_SHARE
        forward = r % 2 == 1                    # way of the ground shuttle
        sec = block / max(speed, 1e-3)          # length of this pick in seconds

        lift = max(0.0, min(1.0, p / 0.15)) * (1.0 - max(0.0, min(1.0, (p - 0.52) / 0.13)))

        # Sword: always from the weaver's right.
        inside = ease(p, 0.07, 0.29) * (1.0 - ease(p, 0.835, 1.0))
        on_edge = ease(p, 0.26, 0.37) * (1.0 - ease(p, 0.54, 0.65))
        half_w = 0.5 * d["sword_w"]
        hit = dy + half_w                       # the sword edge touches the fell
        if p < 0.64:
            dist = d["sword_rest"]
        elif p < 0.735:                         # first beat: speeds up into the cloth
            dist = mix(d["sword_rest"], hit + 0.45 * dy, ((p - 0.64) / 0.095) ** 2.2)
        elif p < 0.785:
            dist = hit + 0.45 * dy + ease(p, 0.735, 0.785) * 0.30 * d["sword_rest"]
        elif p < 0.825:                         # second, shorter beat
            dist = mix(hit + 0.45 * dy + 0.30 * d["sword_rest"], hit, ((p - 0.785) / 0.04) ** 1.8)
        else:
            dist = mix(hit, 0.62 * d["sword_rest"], ease(p, 0.84, 0.95))
        # The yarn stays where the sword has pushed it, even after the sword goes back.
        front = hit - dist
        if p < 0.64:
            front = -1.0
        elif p >= 0.825:
            front = 0.0
        elif p >= 0.735:
            front = max(-0.45 * dy, front)
        tilt = on_edge * math.radians(82.0)

        # Laying time of this pick, shared out among its yarns by their slots.
        lay = max(0.0, min(1.0, (p - LAY_START) / LAY_SHARE))
        settle = ease(p, 0.53, 0.66)

        is_first_beat = is_pat or finished or not self.has_pat[r]
        beaten = ease(p, 0.70, 0.825) if is_first_beat else 1.0

        ring = 0.0
        for at, amp in ((0.15, 0.0022), (0.735, 0.0030), (0.825, 0.0036)):
            dt = (p - at) * sec
            if dt > 0.0:
                ring += amp * math.exp(-dt / 0.10) * math.sin(math.tau * 8.0 * dt)
        ring *= 1.0 - ease(p, 0.94, 1.0)
        jolt = sum(amp * math.exp(-((p - at) * sec / 0.045) ** 2) for at, amp in ((0.735, 0.0016), (0.825, 0.0026)))

        # Time-lapse: no single pick can be seen, so the sword keeps its own steady beat
        # inside one fixed shed. Opening every shed at this speed is what made it flicker.
        turn, plain = lay, not is_pat
        sword_x = mix(d["sword_park"], 0.0, inside)
        beat = (0.5 - 0.5 * math.cos(math.tau * 1.6 * t)) ** 1.5
        sword_x = mix(sword_x, 0.0, fast)
        dist = mix(dist, hit + 0.010 + 0.30 * d["shed_depth"] * beat, fast)
        tilt = mix(tilt, math.radians(7.0), fast)
        lift *= 1.0 - fast
        ring *= 1.0 - fast
        jolt *= 1.0 - fast
        lay = mix(lay, q, fast)
        beaten = mix(beaten, q, fast)

        relax = cut = 0.0
        if finished:
            # Drawn out to the right and on until it is clear of the final wide shot.
            sword_x = ease(t, self.t2, self.t2 + 1.6 * self.relax_len) * (d["sword_park"] + 3.0 * d["height"])
            relax = ease(t, self.t2 + 0.3 * self.relax_len, self.t2 + 1.5 * self.relax_len)
            x = max(0.0, (t - self.t2 - 0.3 * self.relax_len) / self.relax_len)
            cut = min(6.0, 1.6 * x * x)
            lay, settle, front, beaten = 1.0, 1.0, 0.0, 0.0

        half_h = half_w * abs(math.sin(tilt)) + 0.5 * d["sword_t"] * abs(math.cos(tilt))
        return {
            "row": float(r), "is_pat": float(is_pat), "lift": lift,
            "sword_x": sword_x, "sword_d": dist, "sword_h": half_h,
            "lay": lay, "settle": settle, "front": front,
            "beaten": beaten, "ring": ring, "fast": fast,
            "relax": relax, "cut": cut, "forward": float(forward),
            # for the tools only
            "tilt": tilt, "jolt": jolt, "turn": turn, "plain": plain,
        }

    def key_times(self, frames):
        """
        (frame, time) pairs for the keyframes. At a slow change of pick the state resets,
        so both sides of the change get a key. Without them motion blur would smear
        the old pick into the new one.
        """
        out = []

        def pick_id(t):
            r, q = self.locate(self.work_at(t))
            return r, self.phase(r, q)[0]

        for f in range(1, frames + 1):
            t = (f - 1) / self.fps
            out.append((float(f), t))
            if f == frames:
                break
            t_next = f / self.fps
            a, b = pick_id(t), pick_id(t_next)
            if a != b and self.state(t)["fast"] < 0.95:
                lo, hi = t, t_next
                for _ in range(18):
                    m = 0.5 * (lo + hi)
                    lo, hi = (m, hi) if pick_id(m) == a else (lo, m)
                fa = min(max(1.0 + lo * self.fps, f + 0.01), f + 0.97)
                out += [(fa, lo), (fa + 0.01, hi)]
        return out


def create_loom_rig(timeline, frames):
    """Key the loom state on a few hidden empties that the node groups read."""
    keys = [(f, timeline.state(t)) for f, t in timeline.key_times(frames)]
    rig = []
    for i, names in enumerate(CHANNELS):
        empty = bpy.data.objects.new(f"Loom_State_{i + 1}_" + "_".join(names), None)
        empty.empty_display_size = 0.05
        empty.hide_render = True
        bpy.context.collection.objects.link(empty)
        for f, s in keys:
            empty.location = [s[n] for n in names]
            empty.keyframe_insert("location", frame=f)
        set_keyframe_interpolation(empty, "LINEAR")
        rig.append((empty, names))
    return rig, keys


def _tool_object(name, stations, ring, material):
    """Skin a tool along X. stations: (x, half width in Y, half thickness in Z)."""
    bm = bmesh.new()
    loops = []
    for x, hy, hz in stations:
        loop = []
        for i in range(ring):
            a = math.tau * i / ring
            loop.append(bm.verts.new((x, hy * math.cos(a), hz * math.sin(a))))
        loops.append(loop)
    for la, lb in zip(loops[:-1], loops[1:]):
        for i in range(ring):
            j = (i + 1) % ring
            bm.faces.new((la[i], la[j], lb[j], lb[i]))
    bm.faces.new(loops[0])
    bm.faces.new(loops[-1])
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    mesh = bpy.data.meshes.new(name + "Mesh")
    bm.to_mesh(mesh)
    bm.free()
    for p in mesh.polygons:
        p.use_smooth = len(p.vertices) == 4
    mesh.materials.append(material)
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(obj)
    return obj


def _rod(name, length, radius, material):
    st = [(-0.5 * length, 0.6 * radius), (-0.498 * length, radius), (0.498 * length, radius), (0.5 * length, 0.6 * radius)]
    return _tool_object(name, [(x, r, r) for x, r in st], 20, material)


def _bamboo_rod(name, length, radius, material, nodes=5):
    """Natural bamboo pole with subtle internode ridges along X."""
    xs = np.linspace(-0.5 * length, 0.5 * length, 96)
    node_pos = np.linspace(-0.38 * length, 0.38 * length, nodes)
    st = []
    for x in xs:
        r = radius * (0.98 + 0.02 * math.sin(x * 7.0 / max(length, 1e-4)))
        if abs(x) > 0.495 * length:
            r *= 0.65
        for np_x in node_pos:
            d = abs(x - np_x)
            if d < 0.016:
                r += radius * 0.14 * math.exp(-((d / 0.0055) ** 2))
        st.append((float(x), float(r), float(r)))
    return _tool_object(name, st, 20, material)


def build_heddle_leashes(heddle_obj, rig, shed_img, dims, seed=31):
    """
    Authentic hand-tied unbleached raw-cotton string heddles (zongxian) on HeddleRod:
      1. A snug, muted raw-linen/hemp lashing cord seated flush against the bamboo rod
         (10 vertices per turn so it never clips into the bamboo or floats like a coil).
      2. Ground-heddle loops on alternate warp columns that connect the rod to the resting
         warp sheet during neutral/time-lapse frames and cradle ONLY the lifted warps
         during open sheds (collapsing cleanly on lowered warps so no comb teeth dangle
         into empty gaps).
    """
    rng = np.random.default_rng(seed)
    cols, width, rows = dims["cols"], dims["width"], dims["rows"]
    dx = dims["dx"]
    rod_r = 0.0105
    leash_rad = 0.62 * dims["warp_rad"]
    strands = []

    # A. Snug raw-cotton lashing cord hugging the bamboo surface (10 pts/turn for smooth fit)
    turns = cols * 0.50
    n_lash = max(480, int(round(turns * 10)))
    xs_sp = np.linspace(-0.502 * width, 0.502 * width, n_lash, dtype=np.float32)
    ang_sp = np.linspace(0.0, math.tau * turns, n_lash, dtype=np.float32) + rng.uniform(-0.10, 0.10, n_lash).astype(np.float32)
    r_sp = rod_r + 0.35 * leash_rad + rng.uniform(-0.05 * leash_rad, 0.08 * leash_rad, n_lash).astype(np.float32)
    pts_sp = np.column_stack([
        xs_sp,
        r_sp * np.cos(ang_sp),
        r_sp * np.sin(ang_sp),
    ]).astype(np.float32)
    strands.append((pts_sp, (0.38, 0.33, 0.27), {
        "col_u": np.linspace(0.0, 1.0, n_lash, dtype=np.float32),
        "col_parity": np.ones(n_lash, dtype=np.float32),
        "is_loop": 0.0,
        "w_top": np.ones(n_lash, dtype=np.float32),
        "strand_radius": leash_rad * 0.90,
    }))

    # B. Ground-heddle loops on alternate warp columns (every even column)
    for c in range(0, cols, 2):
        cx = (c + 0.5) * dx - 0.5 * width + rng.uniform(-0.10 * dx, 0.10 * dx)
        col_u = (c + 0.5) / cols
        tilt_x = rng.uniform(-0.14 * dx, 0.14 * dx)
        tone = rng.uniform(0.88, 1.08)
        col_rgb = (0.42 * tone, 0.37 * tone, 0.30 * tone)
        for side in (-1.0, 1.0):
            pts = np.array([
                [cx, 0.0, rod_r + 0.30 * leash_rad],
                [cx + 0.18 * tilt_x, side * (rod_r + 0.25 * leash_rad), 0.12 * rod_r],
                [cx + 0.50 * tilt_x, side * 0.38 * rod_r, 0.0],
                [cx + 0.82 * tilt_x, side * 0.16 * rod_r, 0.0],
                [cx + tilt_x, 0.0, -dims["warp_rad"]],
            ], dtype=np.float32)
            strands.append((pts, col_rgb, {
                "col_u": col_u,
                "col_parity": 1.0,
                "is_loop": 1.0,
                "w_top": np.array([1.0, 1.0, 0.55, 0.20, 0.0], dtype=np.float32),
                "strand_radius": leash_rad * rng.uniform(0.82, 1.02),
            }))

    obj = _polyline_object("HeddleLeashes", strands, ("col_u", "col_parity", "is_loop", "w_top", "strand_radius"))

    # Matte raw unbleached cotton/hemp shader (low specular, subtle organic fiber bump)
    mat = bpy.data.materials.new("HeddleLeashCottonMat")
    ensure_use_nodes(mat)
    nt = mat.node_tree
    nt.nodes.clear()
    out_n = nt.nodes.new("ShaderNodeOutputMaterial")
    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    set_input(bsdf, "Roughness", 0.96)
    set_input(bsdf, "Specular IOR Level", 0.03)
    if not set_input(bsdf, "Sheen Weight", 0.16):
        set_input(bsdf, "Sheen", 0.16)
    set_input(bsdf, "Sheen Roughness", 0.92)
    attr_col = nt.nodes.new("ShaderNodeAttribute")
    attr_col.attribute_name = "thread_color"
    geo = nt.nodes.new("ShaderNodeNewGeometry")
    noise = nt.nodes.new("ShaderNodeTexNoise")
    noise.inputs["Scale"].default_value = 380.0
    noise.inputs["Detail"].default_value = 4.0
    bump = nt.nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.25
    bump.inputs["Distance"].default_value = 0.0006
    nt.links.new(attr_col.outputs["Color"], bsdf.inputs["Base Color"])
    nt.links.new(geo.outputs["Position"], noise.inputs["Vector"])
    nt.links.new(noise.outputs["Fac"], bump.inputs["Height"])
    nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    nt.links.new(bsdf.outputs["BSDF"], out_n.inputs["Surface"])

    g = GNGraph(obj, "HeddleLeashesAttach")
    ch = g.channels(rig)
    h_info = g.node("GeometryNodeObjectInfo")
    h_info.transform_space = "ORIGINAL"
    h_info.inputs["Object"].default_value = heddle_obj
    _, h_y, h_z = g.split(h_info.outputs["Location"])

    col_u = g.attr("col_u")
    tex = g.node("GeometryNodeImageTexture")
    tex.interpolation = "Closest"
    tex.extension = "EXTEND"
    tex.inputs["Image"].default_value = shed_img
    g.links.new(g.vec(col_u, g.clamp((ch["row"] + 0.5) / float(rows))), tex.inputs["Vector"])
    rgb = g.node("FunctionNodeSeparateColor")
    g.links.new(tex.outputs["Color"], rgb.inputs["Color"])
    pat_dir = 1.0 - Ex(g, rgb.outputs["Red"]) * 2.0
    tab_dir = g.attr("col_parity") * (1.0 - g.m("MODULO", ch["row"], 2.0) * 2.0)
    layer = g.lerp(g.lerp(tab_dir, pat_dir, ch["is_pat"]), g.attr("col_parity"), ch["fast"])

    is_loop = g.attr("is_loop")
    w_top = g.attr("w_top")

    # At rest/time-lapse, loops tie rod down to warp sheet (z=0); on open shed, cradle ONLY lifted warps
    is_lifted = g.ramp(layer, 0.05, 0.25)
    in_shed = g.ramp(ch["lift"], 0.05, 0.22) * (1.0 - ch["fast"])
    show_loop = g.lerp(1.0, is_lifted, in_shed)
    z_target = g.lerp(0.0, ch["lift"] * dims["shed_height"], in_shed)
    z_loop = g.lerp(z_target, h_z, w_top)
    z_final = g.lerp(h_z, g.lerp(h_z, z_loop, show_loop), is_loop)

    # Fade cleanly during cloth cut/relax
    vis = (1.0 - g.ramp(ch["relax"], 0.05, 0.35)) * g.lerp(1.0, show_loop, is_loop)
    rad = g.attr("strand_radius") * vis

    m2c = g.node("GeometryNodeMeshToCurve")
    g.links.new(g.gin.outputs["Geometry"], m2c.inputs["Mesh"])
    set_type = g.node("GeometryNodeCurveSplineType")
    set_type.spline_type = "CATMULL_ROM"
    g.links.new(m2c.outputs["Curve"], set_type.inputs["Curve"])
    set_res = g.node("GeometryNodeSetSplineResolution")
    set_res.inputs["Resolution"].default_value = 3
    g.links.new(set_type.outputs["Curve"], set_res.inputs["Geometry"])

    sp = g.node("GeometryNodeSetPosition")
    g.links.new(set_res.outputs["Geometry"], sp.inputs["Geometry"])
    g.links.new(g.vec(0.0, h_y, z_final), sp.inputs["Offset"])

    set_rad = g.node("GeometryNodeSetCurveRadius")
    g.links.new(sp.outputs["Geometry"], set_rad.inputs["Curve"])
    g.links.new(rad.s, set_rad.inputs["Radius"])
    prof = g.node("GeometryNodeCurvePrimitiveCircle")
    prof.inputs["Resolution"].default_value = 6
    prof.inputs["Radius"].default_value = 1.0
    c2m = g.node("GeometryNodeCurveToMesh")
    g.links.new(set_rad.outputs["Curve"], c2m.inputs["Curve"])
    g.links.new(prof.outputs["Curve"], c2m.inputs["Profile Curve"])
    set_input(c2m, "Fill Caps", False)
    if "Scale" in c2m.inputs:
        g.links.new(rad.s, c2m.inputs["Scale"])
    smooth = g.node("GeometryNodeSetShadeSmooth")
    g.links.new(c2m.outputs["Mesh"], smooth.inputs["Geometry"])
    set_input(smooth, "Shade Smooth", True)
    set_mat = g.node("GeometryNodeSetMaterial")
    g.links.new(smooth.outputs["Geometry"], set_mat.inputs["Geometry"])
    set_mat.inputs["Material"].default_value = mat
    g.links.new(set_mat.outputs["Geometry"], g.gout.inputs["Geometry"])
    return obj


def _plain_yarn_material(name, rgb):
    mat = bpy.data.materials.new(name)
    ensure_use_nodes(mat)
    bsdf = mat.node_tree.nodes.get("Principled BSDF")
    if bsdf:
        set_input(bsdf, "Base Color", (float(rgb[0]), float(rgb[1]), float(rgb[2]), 1.0))
        set_input(bsdf, "Roughness", 0.8)
    return mat


def create_loom_tools(timeline, keys, dims, wood_mat, palette, ground_rgb, use_cloth_beam=True):
    d = dims
    # Sword: a broad, thin blade with a pointed tip at both ends.
    L, hw, ht = d["sword_len"], 0.5 * d["sword_w"], 0.5 * d["sword_t"]
    st = []
    for s in np.linspace(-1.0, 1.0, 61):
        taper = math.sqrt(max(0.0, 1.0 - max(0.0, (abs(s) - 0.80) / 0.20) ** 2))
        st.append((0.5 * L * s, hw * max(0.03, taper), ht * max(0.12, taper)))
    sword = _tool_object("SwordBatten", st, 24, wood_mat)

    def shuttle(name, rgb):
        sl, sr = d["shuttle_len"], d["shuttle_rad"]
        stick = _rod(name, sl, 0.55 * sr, wood_mat)
        prof = [(s, 0.58 + 0.42 * math.sqrt(max(0.0, 1.0 - s * s))) for s in np.linspace(-1.0, 1.0, 25)]
        wound = _tool_object(name + "Yarn", [(0.34 * sl * s, sr * k, sr * k) for s, k in prof], 20,
                             _plain_yarn_material(name + "YarnMat", rgb))
        wound.parent = stick
        return stick

    # One shuttle or bobbin per colour. Only the slow rows, and the one that leads into the
    # time-lapse, can show them.
    seen = [(r, v) for r in range(timeline.r0, min(timeline.r1 + 1, d["rows"]))
            for v in timeline.plan[r]] if timeline.r1 > timeline.r0 else []
    shuttles = {c: shuttle(f"BrocadeShuttle{c}", palette[c])
                for c in sorted({v["lab"] for _, v in seen if v["full"]})}
    bob_len = 0.055
    bobbins = {}
    for c in sorted({v["lab"] for _, v in seen if not v["full"]}):
        br = 0.8 * d["shuttle_rad"]
        bobbins[c] = _tool_object(f"Bobbin{c}", [
            (0.5 * bob_len * u, br * (1.0 - 0.75 * u * u), br * (1.0 - 0.75 * u * u))
            for u in np.linspace(-1.0, 1.0, 13)], 14, _plain_yarn_material(f"Bobbin{c}Mat", palette[c]))
    tab_sh = shuttle("GroundShuttle", ground_rgb)
    heddle = _bamboo_rod("HeddleRod", 1.24 * d["width"], 0.0105, wood_mat, nodes=6)
    beam = _rod("WarpBeam", 1.24 * d["width"], 0.026, wood_mat)
    cloth_beam = _rod("ClothBeam", 1.18 * d["width"], 0.022, wood_mat) if use_cloth_beam else None

    half_h, park = 0.5 * d["height"], d["shuttle_park"]
    rows = d["rows"]
    # Every through yarn leaves its shuttle on the other side, where it waits for its next turn.
    trips = {c: [(r, v) for r, v in seen if v["full"] and v["lab"] == c] for c in shuttles}

    def brocade_x(c, r, turn, is_pat):
        x = None
        for rr, v in trips[c]:
            way = 1.0 if v["forward"] else -1.0
            if x is None:
                x = -way * park
            if rr < r or (rr == r and not is_pat):
                x = way * park
            elif rr == r:
                x = way * mix(-park, park, ease(turn, v["t0"], v["t1"]))
        return x

    for f, s in keys:
        r = int(s["row"])
        ri = min(r, rows)
        fell = half_h - ri * d["dy"]
        out_of_way = s["fast"]
        sword.location = (s["sword_x"], fell - s["sword_d"], 0.0)
        sword.rotation_euler = (s["tilt"], 0.0, 0.006 * math.sin(0.9 * f / timeline.fps))

        way = 1.0 if s["forward"] else -1.0
        run = ease(s["turn"], 0.0, 1.0) if s["plain"] and r < rows else 0.0
        moves = [(tab_sh, way * mix(-park, park, run))]
        moves += [(ob, brocade_x(c, r, s["turn"], bool(s["is_pat"]))) for c, ob in shuttles.items()]
        for ob, x in moves:
            # Off to the side for the time-lapse, and hidden there by the frame edge.
            ob.location = (x + math.copysign(1.5 * out_of_way, x), fell - d["shuttle_dist"], 0.0)
            ob.rotation_euler = (4.0 * x, 0.0, 0.05 * math.sin(2.2 * x))

        # A bobbin comes up between the lowered warps at one side of its motif, crosses
        # the motif inside the shed and goes down again at the other side.
        for c, ob in bobbins.items():
            size = 0.0
            for rr, v in seen:
                m = (s["turn"] - v["t0"]) / (v["t1"] - v["t0"])
                if rr != r or not s["is_pat"] or v["full"] or v["lab"] != c or not 0.0 < m < 1.0:
                    continue
                x0, x1 = yarn_x_range(v, d)
                a, b = run_line(False, d)
                u = a * ease(m, 0.0, 1.0) + b
                x = mix(x0, x1, u if v["forward"] else 1.0 - u)
                size = ease(m, 0.0, 0.25) * (1.0 - ease(m, 0.75, 1.0)) * (1.0 - s["fast"])
                ob.location = (x, fell - yarn_reach(v, d) * max(0.0, min(1.0, u)), -0.05 * (1.0 - size))
            ob.scale = (max(size, 0.001),) * 3
            ob.keyframe_insert("location", frame=f)
            ob.keyframe_insert("scale", frame=f)

        y_cut = s["cut"]
        y_h = max(fell - s["beaten"] * d["dy"] - d["heddle_dist"], d["beam_y"] + 0.08)
        heddle.location = (0.0, y_h - y_cut, 0.016 + d["shed_height"] * 1.05 * ease(s["lift"], 0.0, 1.0)
                           + 1.1 * d["warp_rad"])
        beam.location = (0.0, d["beam_y"] - y_cut, 0.0)
        if cloth_beam is not None:
            cloth_beam.location = (0.0, half_h + 0.022 + y_cut, -0.005)
            cloth_beam.keyframe_insert("location", frame=f)
        for ob in (sword, tab_sh, *shuttles.values()):
            ob.keyframe_insert("location", frame=f)
            ob.keyframe_insert("rotation_euler", frame=f)
        for ob in (heddle, beam):
            ob.keyframe_insert("location", frame=f)
    all_tools = [sword, tab_sh, heddle, beam, *shuttles.values(), *bobbins.values()]
    if cloth_beam is not None:
        all_tools.append(cloth_beam)
    for ob in all_tools:
        set_keyframe_interpolation(ob, "LINEAR")
    return heddle


def key_cloth_jolt(objs, keys):
    """The whole tensioned cloth gives a little under each beat."""
    for ob in objs:
        for f, s in keys:
            ob.location = (0.0, s["jolt"], 0.0)
            ob.keyframe_insert("location", frame=f)
        set_keyframe_interpolation(ob, "LINEAR")


# ---------------------------------------------------------------------------
# 6. Cycles GPU, Lighting, FOV-Exact Camera & Automated MP4 Video Export
# ---------------------------------------------------------------------------

def configure_cycles_gpu(scene):
    scene.render.engine = "CYCLES"
    prefs = bpy.context.preferences.addons.get("cycles")
    if not prefs:
        scene.cycles.device = "CPU"
        return
    cp = prefs.preferences
    backends = ("METAL", "OPTIX", "CUDA", "HIP", "ONEAPI") if sys.platform == "darwin" else (
        "OPTIX", "CUDA", "HIP", "ONEAPI", "METAL"
    )
    for backend in backends:
        try:
            cp.compute_device_type = backend
            cp.get_devices()
            gpus = [d for d in cp.devices if d.type == backend]
            if gpus:
                for d in cp.devices:
                    d.use = (d.type == backend)
                scene.cycles.device = "GPU"
                print(f"[loom] Cycles GPU enabled ({backend}: {[d.name for d in gpus]})")
                return
        except Exception:
            continue
    try:
        cp.compute_device_type = "NONE"
    except Exception:
        pass
    scene.cycles.device = "CPU"
    print("[loom] Cycles falling back to CPU.")


def compute_full_reveal_distance(width, height, lens_mm, sensor_width_mm, res_x, res_y, margin=1.14):
    total_h = height * 1.155
    total_w = width * 1.04
    aspect_frame = res_x / max(res_y, 1)
    if aspect_frame >= 1.0:
        sw = sensor_width_mm
        sh = sensor_width_mm / aspect_frame
    else:
        sh = sensor_width_mm
        sw = sensor_width_mm * aspect_frame
    dist_v = (total_h * margin) * lens_mm / sh
    dist_h = (total_w * margin) * lens_mm / sw
    return max(dist_v, dist_h)


def create_backdrop(height):
    """Textured dark-stained hardwood & indigo lap cloth below the loom (z = -0.18)."""
    bm = bmesh.new()
    bmesh.ops.create_grid(bm, x_segments=1, y_segments=1, size=12.0 * height)
    mesh = bpy.data.meshes.new("BackdropMesh")
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new("Backdrop", mesh)
    obj.location = (0.0, 0.0, -0.18)
    bpy.context.collection.objects.link(obj)
    mat = bpy.data.materials.new("BackdropWorkbench")
    ensure_use_nodes(mat)
    nt = mat.node_tree
    bsdf = nt.nodes.get("Principled BSDF")
    if bsdf:
        set_input(bsdf, "Roughness", 0.94)
        set_input(bsdf, "Specular IOR Level", 0.05)
        geo = nt.nodes.new("ShaderNodeNewGeometry")
        mp = nt.nodes.new("ShaderNodeMapping")
        mp.inputs["Scale"].default_value = (1.8, 12.0, 1.0)
        grain = nt.nodes.new("ShaderNodeTexNoise")
        grain.inputs["Scale"].default_value = 3.2
        grain.inputs["Detail"].default_value = 7.0
        grain.inputs["Roughness"].default_value = 0.72
        grain.inputs["Distortion"].default_value = 0.8
        weave_tex = nt.nodes.new("ShaderNodeTexWave")
        weave_tex.wave_type = "BANDS"
        weave_tex.bands_direction = "X"
        weave_tex.inputs["Scale"].default_value = 48.0
        weave_tex.inputs["Distortion"].default_value = 1.2
        ramp = nt.nodes.new("ShaderNodeValToRGB")
        ramp.color_ramp.elements[0].position = 0.25
        ramp.color_ramp.elements[0].color = (0.011, 0.010, 0.012, 1.0)
        ramp.color_ramp.elements[1].position = 0.78
        ramp.color_ramp.elements[1].color = (0.026, 0.021, 0.022, 1.0)
        bump = nt.nodes.new("ShaderNodeBump")
        bump.inputs["Strength"].default_value = 0.14
        bump.inputs["Distance"].default_value = 0.003
        nt.links.new(geo.outputs["Position"], mp.inputs["Vector"])
        nt.links.new(mp.outputs["Vector"], grain.inputs["Vector"])
        nt.links.new(geo.outputs["Position"], weave_tex.inputs["Vector"])
        nt.links.new(grain.outputs["Fac"], ramp.inputs["Fac"])
        nt.links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])
        nt.links.new(grain.outputs["Fac"], bump.inputs["Height"])
        nt.links.new(bump.outputs["Normal"], bsdf.inputs["Normal"])
    mesh.materials.append(mat)
    return obj


def camera_pose(t, timeline, width, height, full_dist, lens, sensor, aspect_frame, handheld, macro_zoom=0.62):
    """
    Camera position, aim, and DoF f-stop at time t.
    Act 1 opens on a rich macro view (~62% width by default) from the weaver's seat
    with shallow DoF, then glides seamlessly back to the tack-sharp full cloth reveal.
    """
    view_w = max(macro_zoom * width, 0.55 * height * aspect_frame * 0.55)
    near = min(view_w * lens / (sensor * min(1.0, aspect_frame)), full_dist)
    hero_y = timeline.smooth_fell(t) - 0.032 * height      # center tightly around active fell & shed
    if timeline.mode == "full-growth":
        k = ease(t, 0.30 * timeline.T, 0.90 * timeline.T)
        hero_y = min(hero_y, 0.28 * height)
    elif timeline.mode == "macro-pick":
        k = 0.0
    else:
        k = ease(t, timeline.t1 - 0.4, mix(timeline.t1, timeline.T, 0.80))

    look = Vector((0.20, -0.76, 1.0)).normalized()
    top = Vector((0.0, -0.04, 1.0)).normalized()
    direction = look.lerp(top, k).normalized()
    aim = Vector((0.0, mix(hero_y, 0.0, k), 0.0))
    dist = near * (full_dist / near) ** k
    pos = aim + direction * dist
    fstop = mix(2.6, 8.0, k)

    # Slow drift of hands that are trying to hold still. It fades for the final shot.
    amp = handheld * 0.0040 * dist * (1.0 - 0.9 * k)
    sway = lambda a, b, c: (math.sin(a * t + c) + 0.55 * math.sin(b * t + 2.1 * c)) / 1.55
    pos += amp * Vector((sway(0.83, 1.97, 0.4), sway(0.71, 1.61, 1.9), 0.8 * sway(0.57, 1.33, 3.1)))
    aim += 0.55 * amp * Vector((sway(0.94, 2.23, 5.0), sway(0.77, 1.84, 2.6), 0.0))
    return pos, aim, fstop


def setup_scene_and_camera(args, width, height, timeline):
    scene = bpy.context.scene
    scene.frame_start = 1
    scene.frame_end = args.frames
    scene.render.fps = args.fps

    presets = {
        "preview":   (1280, 720, 24, False),
        "standard":  (1920, 1080, 64, True),
        "broadcast": (1920, 1080, 128, True),
    }
    rx, ry, samples, mb = presets[args.quality]
    scene.render.resolution_x = rx
    scene.render.resolution_y = ry
    scene.render.resolution_percentage = 100

    world = bpy.data.worlds.new("LoomStudioWorld")
    scene.world = world
    ensure_use_nodes(world)
    bg = world.node_tree.nodes.get("Background")
    if bg:
        bg.inputs["Color"].default_value = (0.018, 0.017, 0.016, 1.0)
        bg.inputs["Strength"].default_value = 0.60

    def add_area(name, loc, target, energy, size, color):
        ld = bpy.data.lights.new(name=name, type="AREA")
        ld.energy = energy
        ld.size = size
        ld.color = color
        lo = bpy.data.objects.new(name, ld)
        lo.location = loc
        lo.rotation_euler = (Vector(target) - Vector(loc)).to_track_quat("-Z", "Y").to_euler()
        bpy.context.collection.objects.link(lo)

    add_area("Key_Soft_Daylight", (-2.2, 1.4, 1.35), (0.0, 0.0, 0.0), 185.0, 2.4, (1.0, 0.96, 0.91))
    add_area("Fill_Soft_Right", (2.1, -1.6, 1.95), (0.0, 0.0, 0.0), 65.0, 3.0, (0.88, 0.94, 1.0))
    add_area("Fill_Under_Shed", (0.0, -2.4, 0.55), (0.0, -0.2, 0.0), 38.0, 2.8, (0.94, 0.95, 0.98))
    add_area("Rim_Soft_Back", (0.8, 2.3, 0.95), (0.0, -0.1, 0.02), 60.0, 2.2, (1.0, 0.95, 0.88))

    cam_data = bpy.data.cameras.new("LoomCamera")
    cam_data.lens = 50.0
    cam_data.sensor_width = 36.0
    cam_data.dof.use_dof = True
    cam_data.dof.aperture_fstop = 4.5
    cam_obj = bpy.data.objects.new("LoomCamera", cam_data)
    bpy.context.collection.objects.link(cam_obj)
    scene.camera = cam_obj

    target = bpy.data.objects.new("LoomCamTarget", None)
    bpy.context.collection.objects.link(target)
    cam_data.dof.focus_object = target

    track = cam_obj.constraints.new(type="TRACK_TO")
    track.target = target
    track.track_axis = "TRACK_NEGATIVE_Z"
    track.up_axis = "UP_Y"

    dist = compute_full_reveal_distance(width, height, cam_data.lens, cam_data.sensor_width, rx, ry, margin=1.14)
    for f in range(1, args.frames + 1):
        pos, aim, fstop = camera_pose(
            (f - 1) / args.fps, timeline, width, height, dist,
            cam_data.lens, cam_data.sensor_width, rx / ry, args.handheld,
            macro_zoom=args.macro_zoom,
        )
        cam_obj.location = pos
        target.location = aim
        cam_data.dof.aperture_fstop = fstop
        cam_obj.keyframe_insert("location", frame=f)
        target.keyframe_insert("location", frame=f)
        cam_data.keyframe_insert("dof.aperture_fstop", frame=f)
    for obj in (cam_obj, target, cam_data):
        set_keyframe_interpolation(obj, "LINEAR")

    create_backdrop(height)

    configure_cycles_gpu(scene)
    scene.cycles.samples = samples
    scene.cycles.use_adaptive_sampling = True
    scene.cycles.adaptive_threshold = 0.015
    scene.cycles.use_denoising = True
    if hasattr(scene.cycles, "filter_width"):
        scene.cycles.filter_width = 1.65
    scene.cycles.max_bounces = 6
    scene.cycles.diffuse_bounces = 3
    scene.cycles.glossy_bounces = 3

    scene.render.use_motion_blur = mb
    scene.render.motion_blur_shutter = 0.50
    if hasattr(scene.render.image_settings, "media_type"):
        scene.render.image_settings.media_type = "IMAGE"
    scene.render.image_settings.file_format = "PNG"

    try:
        scene.view_settings.view_transform = "AgX"
        scene.view_settings.look = "AgX - Medium High Contrast"
    except Exception:
        scene.view_settings.view_transform = "Filmic"

    return cam_obj


def render_to_mp4(scene, output_mp4, workdir, fps, crf, direct_mp4=False, clean_frames=False):
    abs_mp4 = os.path.abspath(output_mp4)
    os.makedirs(os.path.dirname(abs_mp4), exist_ok=True)
    ffmpeg_bin = _which_extra("ffmpeg")
    frame_count = scene.frame_end - scene.frame_start + 1

    if direct_mp4 or not ffmpeg_bin:
        if not direct_mp4 and not ffmpeg_bin:
            print("[loom] ffmpeg CLI not found; encoding MP4 directly via Blender FFmpeg.")
        if hasattr(scene.render.image_settings, "media_type"):
            scene.render.image_settings.media_type = "VIDEO"
        scene.render.image_settings.file_format = "FFMPEG"
        scene.render.ffmpeg.format = "MPEG4"
        scene.render.ffmpeg.codec = "H264"
        scene.render.ffmpeg.constant_rate_factor = "HIGH"
        scene.render.ffmpeg.ffmpeg_preset = "GOOD"
        scene.render.filepath = abs_mp4
        bpy.ops.render.render(animation=True)
        print(f"[loom] Video rendered directly -> {abs_mp4}")
        return abs_mp4

    frames_dir = os.path.join(os.path.abspath(workdir), "frames")
    os.makedirs(frames_dir, exist_ok=True)
    if hasattr(scene.render.image_settings, "media_type"):
        scene.render.image_settings.media_type = "IMAGE"
    scene.render.image_settings.file_format = "PNG"
    scene.render.filepath = os.path.join(frames_dir, "frame_")
    print(f"[loom] Rendering {frame_count} frames to {frames_dir} ...")
    bpy.ops.render.render(animation=True)

    cmd = [
        ffmpeg_bin, "-y",
        "-framerate", str(fps),
        "-start_number", str(scene.frame_start),
        "-i", os.path.join(frames_dir, "frame_%04d.png"),
        "-frames:v", str(frame_count),
        "-c:v", "libx264",
        "-pix_fmt", "yuv420p",
        "-crf", str(crf),
        "-preset", "slow",
        "-movflags", "+faststart",
        abs_mp4,
    ]
    print(f"[loom] Encoding MP4 via ffmpeg -> {abs_mp4}")
    subprocess.run(cmd, check=True)

    if clean_frames:
        shutil.rmtree(frames_dir, ignore_errors=True)
        print(f"[loom] Cleaned up intermediate frames in {frames_dir}")

    print(f"[loom] Done! Video saved to: {abs_mp4}")
    return abs_mp4


# ---------------------------------------------------------------------------
# Entrypoint
# ---------------------------------------------------------------------------

def main():
    args = parse_args()
    os.makedirs(args.workdir, exist_ok=True)
    bpy.ops.wm.read_factory_settings(use_empty=True)

    bundle = discover_sibling_bundle(args.input)
    stem = bundle["stem_name"]
    output_mp4 = args.output if args.output else os.path.join(args.workdir, f"{stem}_loom.mp4")

    default_rows = {"preview": 90, "standard": 130, "broadcast": 160}[args.quality]
    profile_res = 8 if args.quality == "preview" else 10
    spline_res = 2 if args.quality == "preview" else 3

    spec = load_brocade_input(
        args.input,
        grid_rows=args.grid,
        default_rows=default_rows,
        workdir=args.workdir,
        page=args.page,
        dpi=args.pdf_dpi,
        manual_crop_y=args.crop_y,
        ignore_siblings=args.ignore_siblings,
    )
    grid_lin = spec["grid_lin"]
    bg_lin = spec["bg_lin"]
    warp_lin = spec["warp_lin"]
    warp_end_lin = spec.get("warp_end_lin")
    selvedge_end_mask = spec.get("selvedge_end_mask")
    wif_down_ends = spec.get("wif_down_ends")
    native_ends = spec.get("native_ends")
    carry_gap = spec.get("carry_gap")
    is_motif = spec["is_motif"]
    selvedge_mask = spec["selvedge_mask"]
    aspect = spec["aspect"]
    lattice = spec["lattice"]
    row_scale = spec["row_scale"]
    grid_idx = spec["grid_idx"]

    if args.ends > 0:
        ends = args.ends
    elif native_ends is not None and native_ends >= 1:
        ends = int(native_ends)
    else:
        ends = 2 if args.quality == "preview" else 3

    rows, cols = is_motif.shape
    height = 1.60
    width = height * aspect
    dims = loom_dims(width, height, rows, cols, ends, args.shed_depth, args.shed_height)

    labels, palette = classify_yarn_colors(grid_lin, is_motif, grid_idx)
    tie_mask = compute_tie_mask(is_motif, labels, lattice, args.max_float)
    plan = plan_brocade_yarns(is_motif, labels, tie_mask, dims, args.brocade, carry_gap=carry_gap)
    seconds = args.frames / args.fps if args.frames > 0 else args.seconds
    timeline = LoomTimeline(is_motif, dims, plan, args.mode, seconds, args.fps,
                            args.start_row_frac, args.hero_picks, args.macro_rows)
    if args.frames <= 0:
        args.frames = max(2, int(round(timeline.T * args.fps)))
    print(f"[loom] {args.frames} frames at {args.fps} fps ({timeline.T:.1f} s), "
          f"starting at row {timeline.r0 + 1} of {rows}.")

    yarn_mat = create_yarn_material_seamless()
    wood_mat = create_hardwood_material()
    setup_scene_and_camera(args, width, height, timeline)
    rig, keys = create_loom_rig(timeline, args.frames)

    use_cloth_beam = (not args.no_loom_tools) and (not args.no_cloth_beam)
    use_fuzz = args.fuzz if args.fuzz is not None else (args.quality != "preview")

    warp_obj = build_warp_mesh(
        warp_lin, is_motif, selvedge_mask, tie_mask, dims,
        warp_end_lin=warp_end_lin, selvedge_end_mask=selvedge_end_mask,
        wif_down_ends=wif_down_ends, use_cloth_beam=use_cloth_beam,
    )
    weft_obj = build_weft_mesh(bg_lin, is_motif, palette, tie_mask, dims, plan,
                               lattice=lattice, row_scale=row_scale)
    shed_img = create_packed_shed_image(is_motif, tie_mask, dims, plan, wif_down_ends=wif_down_ends)
    attach_warp_motion(warp_obj, rig, shed_img, yarn_mat, dims, max(7, profile_res - 2), spline_res)
    attach_weft_motion(weft_obj, rig, yarn_mat, dims, profile_res, spline_res)

    jolt_objs = [warp_obj, weft_obj]
    if use_fuzz:
        fuzz_mat = create_fuzz_material()
        fuzz_obj = build_cotton_fuzz_mesh(
            grid_lin, bg_lin, is_motif, dims,
            r_focus_lo=timeline.r0 - 20, r_focus_hi=timeline.r1 + 14,
        )
        attach_fuzz_motion(fuzz_obj, rig, fuzz_mat)
        jolt_objs.append(fuzz_obj)
    key_cloth_jolt(jolt_objs, keys)

    if not args.no_loom_tools:
        heddle_obj = create_loom_tools(
            timeline, keys, dims, wood_mat, palette, bg_lin, use_cloth_beam=use_cloth_beam
        )
        if not args.no_heddle_leashes:
            build_heddle_leashes(heddle_obj, rig, shed_img, dims)

    if args.save_blend:
        blend_path = os.path.join(args.workdir, f"{stem}_loom.blend")
        bpy.ops.wm.save_as_mainfile(filepath=os.path.abspath(blend_path))
        print(f"[loom] Saved editable Blender scene -> {blend_path}")

    scene = bpy.context.scene
    if args.still_frame > 0:
        scene.frame_set(args.still_frame)
        still_png = os.path.join(args.workdir, f"{stem}_still_f{args.still_frame:04d}.png")
        if hasattr(scene.render.image_settings, "media_type"):
            scene.render.image_settings.media_type = "IMAGE"
        scene.render.image_settings.file_format = "PNG"
        scene.render.filepath = os.path.abspath(still_png)
        bpy.ops.render.render(write_still=True)
        print(f"[loom] Rendered diagnostic still -> {still_png}")

    if args.still_frame == 0 or args.force_video:
        render_to_mp4(
            scene, output_mp4, args.workdir,
            fps=args.fps, crf=args.crf,
            direct_mp4=args.direct_mp4, clean_frames=args.clean_frames,
        )


if __name__ == "__main__":
    main()
