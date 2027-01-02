#!/usr/bin/env python3
"""
PDF / JSON / WIF -> Backstrap-Loom Li Brocade 3D Video Pipeline (Blender 4.0–5.x+)

Give this script either:
  - A native `librocade` weave export (.json or .wif, e.g. kids-dino.json) for
    pixel-exact, moire-free stitch geometry and true hex yarn colors. This is the
    best input. Keep the .json and the .wif in one folder: the .json holds the
    stitches, the .wif adds the coloured stripes at the two side edges. OR
  - A Li Brocade vector PDF or raster image (e.g. librocade-kids-standalone.pdf).

It automatically:
  1. Loads exact weave data (.json / .wif) or rasterizes & analyzes the PDF/image
     with moire-resistant pick-pitch detection and light/dark ground support. A drawn
     cloth is read stitch by stitch (square or brick lattice), without its fringe.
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
        description="Convert a Li Brocade JSON/WIF/PDF/image into a loom-accurate 3D animated MP4 video."
    )
    p.add_argument("input", help="Input Li Brocade file (.json, .wif, .pdf, .png, .jpg)")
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
    p.add_argument("--scale", type=int, default=100,
                   help="Picture size in percent (200 = 3840x2160 for standard; sharper, about 4x slower)")
    p.add_argument("--samples", type=int, default=0,
                   help="Cycles samples per pixel (0 = from --quality; more = cleaner fine threads)")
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
    p.add_argument("--shed-height", type=float, default=0.055, help="Vertical warp shed opening")
    p.add_argument("--shed-depth", type=float, default=0.22, help="Distance below fell line where shed peaks")
    p.add_argument("--no-loom-tools", action="store_true", help="Hide the sword, shuttles, heddle rod and beam")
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
# 1. Exact JSON / WIF Loaders & Moire-Resistant PDF / Image Analyzer
# ---------------------------------------------------------------------------

def _parse_wif_sections(wif_path):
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
                k, v = (t.strip() for t in line.split("=", 1))
                # Files for AdaCAD give each raised shaft of a pick on a line of its own.
                if cur in ("LIFTPLAN", "TIEUP", "TREADLING") and sections[cur].get(k):
                    v = sections[cur][k] + "," + v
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


def _extract_wif_warp_stripes(wif_path, stitch_cols, bg_srgb):
    """Extract per-column warp colors and selvedge mask from a librocade WIF file."""
    sections = _parse_wif_sections(wif_path)
    color_table = _wif_color_table_srgb(sections)
    warp_sec = sections.get("WARP", {})
    n_ends = int(warp_sec.get("Threads", 0))
    default_col_idx = int(warp_sec.get("Color", 1))
    warp_cols_sec = sections.get("WARP COLORS", {})

    if n_ends <= 0 or not color_table:
        return None, None

    ends_per_stitch = max(1, int(round(n_ends / max(stitch_cols, 1))))
    warp_srgb = np.repeat(bg_srgb[None, :], stitch_cols, axis=0)
    selvedge_mask = np.zeros(stitch_cols, dtype=bool)
    bg_ref = color_table.get(default_col_idx, bg_srgb)

    for c in range(stitch_cols):
        e0 = c * ends_per_stitch + 1
        e1 = min(n_ends, e0 + ends_per_stitch - 1)
        cols_here = []
        for e in range(e0, e1 + 1):
            ci = int(warp_cols_sec.get(str(e), default_col_idx))
            cols_here.append(color_table.get(ci, bg_ref))
        col_c = np.mean(cols_here, axis=0).astype(np.float32)
        warp_srgb[c] = col_c
        if np.linalg.norm(col_c - bg_ref) > 0.06:
            selvedge_mask[c] = True

    return warp_srgb, selvedge_mask


def load_librocade_json(json_path, wif_path=None):
    """Load exact stitch grid, palette, lattice, and optional sibling WIF warp stripes."""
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

    # Check sibling .wif for exact warp selvedge stripe colors
    stem = os.path.splitext(json_path)[0]
    sib_wif = next((f for f in (stem + ".wif", wif_path or "", stem + "-adacad.wif") if os.path.isfile(f)),
                   stem + ".wif")
    warp_srgb = None
    selvedge_mask = None
    if os.path.isfile(sib_wif):
        warp_srgb, selvedge_mask = _extract_wif_warp_stripes(sib_wif, cols, bg_srgb)

    if warp_srgb is None:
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
    else:
        row_scale = np.ones(rows, dtype=np.float32)

    aspect = (cols * warp_aspect) / max(rows, 1)
    grid_lin = srgb_to_linear(grid_srgb)
    bg_lin = srgb_to_linear(bg_srgb)
    warp_lin = srgb_to_linear(warp_srgb)

    print(
        f"[loom] Loaded librocade JSON ({os.path.basename(json_path)}): "
        f"{rows} picks x {cols} cols | lattice={lattice} | aspect={aspect:.3f} "
        f"| ground={pal['ground']} | motif={100.0 * is_motif.mean():.1f}%"
        + (f" | warp stripes from {os.path.basename(sib_wif)}" if os.path.isfile(sib_wif) else "")
    )
    if not os.path.isfile(sib_wif):
        print(f"[loom] Note: the coloured side stripes are not in the JSON. Put {os.path.basename(sib_wif)} "
              "beside it to weave them.")
    return {
        "shift_rows": ((rows - 1 - np.arange(rows)) % 2 == 1) & (lattice == "pinzi"),
        "grid_lin": grid_lin,
        "bg_lin": bg_lin,
        "warp_lin": warp_lin,
        "is_motif": is_motif,
        "selvedge_mask": selvedge_mask,
        "aspect": aspect,
        "lattice": lattice,
        "row_scale": row_scale,
        "grid_idx": grid_idx,
    }


def _wif_int_lists(section):
    return {int(k): [int(t) for t in v.split(",") if t.strip().isdigit()]
            for k, v in section.items() if k.isdigit()}


def _bricks_from_floats(over, per_stitch, shift_rows):
    """
    Turn the floats of one yarn, end by end, back into the bricks of the chart. Where two
    bricks of a colour touch, an end binds the floats, so a brick may show only in part,
    next to another one. Other single ends only tie the yarn down on the back.
    """
    k = per_stitch
    shifted = np.zeros_like(over)
    shifted[:, :over.shape[1] - k // 2] = over[:, k // 2:]
    ends = np.where(shift_rows[:, None], shifted, over)
    cells = ends[:, :ends.shape[1] // k * k].reshape(len(over), -1, k)
    full = cells.all(axis=2)
    if k < 2:
        return full
    no_first = cells[:, :, -1] & ~full
    no_last = cells[:, :, 0] & ~full
    bricks = full.copy()
    pair = no_last[:, :-1] & no_first[:, 1:]        # two halves that face away from each other
    bricks[:, :-1] |= pair
    bricks[:, 1:] |= pair
    for c in range(1, full.shape[1]):               # bound to the brick on its left
        bricks[:, c] |= no_first[:, c] & bricks[:, c - 1]
    for c in range(full.shape[1] - 2, -1, -1):      # bound to the brick on its right
        bricks[:, c] |= no_last[:, c] & bricks[:, c + 1]
    return bricks


def load_librocade_wif(wif_path):
    """Load a WIF file. A librocade JSON of the same name beside it is used first."""
    stem = os.path.splitext(wif_path)[0]
    for base in (stem, stem[:-7] if stem.lower().endswith("-adacad") else stem):
        if os.path.isfile(base + ".json"):
            print(f"[loom] Using {os.path.basename(base)}.json for the stitches.")
            return load_librocade_json(base + ".json", wif_path)

    sections = _parse_wif_sections(wif_path)
    color_table = _wif_color_table_srgb(sections)
    warp_sec = sections.get("WARP", {})
    weft_sec = sections.get("WEFT", {})
    n_ends = int(warp_sec.get("Threads", 0))
    n_picks = int(weft_sec.get("Threads", 0))
    if n_ends <= 0 or n_picks <= 0:
        raise ValueError(f"Invalid WIF file (missing WARP/WEFT thread counts): {wif_path}")

    bg_idx = int(warp_sec.get("Color", "1").split(",")[0])
    ground_idx = int(weft_sec.get("Color", str(bg_idx)).split(",")[0])
    fallback = np.array([0.95, 0.92, 0.88], dtype=np.float32)
    bg_srgb = color_table.get(bg_idx, fallback)

    threading = _wif_int_lists(sections.get("THREADING", {}))
    lifts = _wif_int_lists(sections.get("LIFTPLAN", {}))
    if not lifts:
        tieup = _wif_int_lists(sections.get("TIEUP", {}))
        lifts = {k: [sh for t in v for sh in tieup.get(t, [])]
                 for k, v in _wif_int_lists(sections.get("TREADLING", {})).items()}
    shaft = np.array([threading.get(e, [(e - 1) % 2 + 1])[0] for e in range(1, n_ends + 1)])
    weft_cols = {int(k): int(v) for k, v in sections.get("WEFT COLORS", {}).items() if k.isdigit()}
    warp_cols = {int(k): int(v) for k, v in sections.get("WARP COLORS", {}).items() if k.isdigit()}
    pick_col = [weft_cols.get(p, ground_idx) for p in range(1, n_picks + 1)]
    over = np.stack([~np.isin(shaft, lifts.get(p, [])) for p in range(1, n_picks + 1)])
    end_col = [warp_cols.get(e, bg_idx) for e in range(1, n_ends + 1)]

    # Put end 1 at the left and pick 1 at the bottom, whichever way the file runs.
    side = sections.get("PRIVATE LIBROCADE ORIENTATION", {})
    if side.get("End 1", "left").lower() == "right":
        over, end_col = over[:, ::-1], end_col[::-1]
    if side.get("Pick 1", "bottom").lower() == "top":
        over, pick_col = over[::-1], pick_col[::-1]

    notes = " ".join(sections.get("NOTES", {}).values())
    m = re.search(r"of (\d+) by (\d+) stitches of (\d+) ends by (\d+) picks", notes)
    per_stitch, per_row = (int(m.group(3)), int(m.group(4))) if m else (1, 2)
    lattice = "pinzi" if re.search(r"lattice: *pinzi", notes, re.I) and per_stitch % 2 == 0 else "square"

    # A chart row is its ground picks and then its pattern picks.
    row_of, rows, grounds = [], 0, per_row
    for p in range(n_picks):
        if pick_col[p] == ground_idx:
            if grounds >= per_row:
                rows, grounds = rows + 1, 0
            grounds += 1
        elif not m:                         # other programs: a pattern pick closes its row
            rows, grounds = max(rows, 1), per_row
        row_of.append(max(rows - 1, 0))
    rows = max(row_of) + 1
    odd = np.arange(rows) % 2 == 1
    shift_rows = odd if lattice == "pinzi" else np.zeros(rows, dtype=bool)
    row_of = np.array(row_of)
    bricks = _bricks_from_floats(over, per_stitch, shift_rows[row_of])
    grid_idx = np.zeros((rows, bricks.shape[1]), dtype=np.int32)
    for p in range(n_picks):
        if pick_col[p] != ground_idx:
            grid_idx[row_of[p], bricks[p]] = pick_col[p]
    grid_idx = grid_idx[::-1].copy()
    shift_rows = shift_rows[::-1].copy()
    cols = grid_idx.shape[1]

    ends_rgb = np.array([color_table.get(c, bg_srgb) for c in end_col], dtype=np.float32)
    warp_srgb = ends_rgb[:cols * per_stitch].reshape(cols, per_stitch, 3).mean(axis=1)
    selvedge_mask = np.linalg.norm(warp_srgb - bg_srgb[None, :], axis=-1) > 0.06
    grid_idx[:, selvedge_mask] = 0
    is_motif = grid_idx > 0
    grid_srgb = np.broadcast_to(bg_srgb[None, None, :], (rows, cols, 3)).copy()
    for c in np.unique(grid_idx[is_motif]):
        grid_srgb[grid_idx == c] = color_table.get(int(c), fallback)

    # Only a librocade file says how its spacing is to be read.
    if m and lattice == "pinzi":
        aspect = 2.0 * cols / rows
    else:
        aspect = cols / max(rows, 1)
    if m and "Thickness" in warp_sec:
        try:
            sx, sy = float(warp_sec["Spacing"]), float(weft_sec["Spacing"])
            aspect = (cols * per_stitch * sx) / (rows * per_row * sy)
        except (KeyError, ValueError, ZeroDivisionError):
            pass
    print(f"[loom] Loaded WIF ({os.path.basename(wif_path)}): {rows} picks x {cols} cols | lattice={lattice} "
          f"| aspect={aspect:.3f} | side stripes={int(selvedge_mask.sum())} | motif={100.0 * is_motif.mean():.1f}%")
    return {
        "grid_lin": srgb_to_linear(grid_srgb),
        "bg_lin": srgb_to_linear(bg_srgb),
        "warp_lin": srgb_to_linear(warp_srgb),
        "is_motif": is_motif,
        "selvedge_mask": selvedge_mask,
        "aspect": aspect,
        "lattice": lattice,
        "shift_rows": shift_rows,
        "row_scale": np.ones(rows, dtype=np.float32),
        "grid_idx": grid_idx,
    }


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


def _trim_fringe(dist_page, y0, y1):
    """
    Move the top and bottom edge in past a dense fringe. The bare page shows between the
    threads of a fringe, but not through woven cloth, however dark and thick the fringe is.
    """
    seen = (dist_page < 0.03).mean(axis=1)
    h = y1 - y0
    inside = float(np.percentile(seen[y0 + h // 4:y1 - h // 4], 98))
    if h < 80 or inside > 0.02:             # cloth in the colour of the page: cannot tell
        return y0, y1
    limit = max(0.003, 2.0 * inside)
    top = np.where(seen[y0:y0 + h // 4] > limit)[0]
    bot = np.where(seen[y1 - h // 4:y1] > limit)[0]
    pad = 2                                 # the soft edge where the last gap ends
    if len(top):
        y0 += int(top[-1]) + 1 + pad
    if len(bot):
        y1 += int(bot[0]) - h // 4 - pad
    return y0, y1


def _comb_fit(energy, period, slack=0.015):
    """Best period near `period`, and where its gaps lie, for a profile that peaks in the gaps."""
    n = np.arange(len(energy), dtype=np.float64)
    e = (energy - energy.mean()) * np.hanning(len(energy))
    best = max(np.linspace(period * (1 - slack), period * (1 + slack), 241),
               key=lambda q: abs(np.sum(e * np.exp(-2j * np.pi * n / q))))
    z = np.sum(e * np.exp(-2j * np.pi * n / best))
    return float(best), float((-np.angle(z) / (2 * np.pi)) % 1.0) * float(best)


def _find_grid(core):
    """
    Find the grid of a drawn cloth from the gaps between its threads: the height and length
    of a stitch, where the first one lies, and whether the rows are staggered like bricks
    (pinzi). Returns None if the picture has no clear grid, as with a photograph.
    """
    ch, cw, _ = core.shape
    lum = core.mean(axis=2)
    if ch < 300 or cw < 300:
        return None

    # The gaps between bricks repeat at the true pitch; the motifs only repeat more coarsely.
    gap_y, gap_x = np.abs(np.diff(lum, axis=0)), np.abs(np.diff(lum, axis=1))

    def peak(img, lo, hi):
        g = img - img.mean(axis=1, keepdims=True)
        p = (np.abs(np.fft.rfft(g * np.hanning(g.shape[1]), axis=1)) ** 2).mean(axis=0)
        if hi <= lo + 10:
            return 0, 0.0
        k = lo + int(np.argmax(p[lo:hi]))
        return k, float(p[k] / (np.median(p[lo:hi]) + 1e-12))

    step = max(1, cw // 900)
    k_y, sharp_y = peak(gap_y[:, ::step].T, 60, min(480, ch // 4))
    k_x, sharp_x = peak(gap_x[::max(1, ch // 900)], 30, min(480, cw // 6))
    if min(sharp_x, sharp_y) < 25.0:
        return None
    ty, tx = ch / k_y, cw / k_x
    if not 1.3 <= tx / ty <= 2.6:
        return None

    ty, y_gap = _comb_fit(gap_y.mean(axis=1), ty)
    first = y_gap + 0.5
    while first > 0.5 * ty:
        first -= ty
    if first < -0.25 * ty:                  # only a sliver of this row is in the picture
        first += ty
    n_rows = int((ch - first) / ty + 0.25)
    mid = np.clip((first + (np.arange(n_rows) + 0.5) * ty).astype(int), 0, ch - 1)
    tx, _ = _comb_fit(gap_x[mid[::2]].mean(axis=0), tx)
    gaps = [_comb_fit(gap_x[mid[k::2]].mean(axis=0), tx, 1e-6)[1] + 0.5 for k in (0, 1)]
    lag = ((gaps[1] - gaps[0]) / tx) % 1.0
    if min(lag, 1.0 - lag) < 0.25:          # a square grid, two ground picks to a stitch
        x = (_comb_fit(gap_x.mean(axis=0), tx, 1e-6)[1] + 0.5 + 0.25 * tx) % tx - 0.25 * tx
        rows = [lum[m] for m in mid]
        jump = [np.mean([np.abs(a - b).mean() for a, b in zip(rows[k::2], rows[k + 1::2])]) for k in (0, 1)]
        y = first + (ty if jump[0] > jump[1] else 0.0)
        if y - 2.0 * ty > -0.5 * ty:
            y -= 2.0 * ty
        return {"ty": 2.0 * ty, "tx": tx, "y": y, "x": x, "rows": int(round((ch - y) / (2.0 * ty))),
                "cols": int(round((cw - x) / tx)), "shifted": None}
    if not 0.35 < lag < 0.65 or tx / ty < 1.6:
        return None
    # The rows whose bricks start at the edge of the cloth are the unshifted ones.
    start = [(g + 0.25 * tx) % tx - 0.25 * tx for g in gaps]
    shifted = int(start[1] > start[0])      # 1: the odd rows from the top are shifted
    return {"ty": ty, "tx": tx, "y": first, "x": start[1 - shifted], "rows": n_rows,
            "cols": int(round((cw - start[1 - shifted]) / tx)), "shifted": shifted}


def _read_grid(core, lat):
    """Read one colour per stitch from its middle, clear of gaps, shadows and neighbours."""
    ch, cw, _ = core.shape
    rows, cols, ty, tx = lat["rows"], lat["cols"], lat["ty"], lat["tx"]
    shift_rows = np.zeros(rows, dtype=bool)
    if lat["shifted"] is not None:
        shift_rows = np.arange(rows) % 2 == lat["shifted"]
    cell = np.zeros((rows, cols, 3), dtype=np.float32)
    for r in range(rows):
        ya = int(np.clip(lat["y"] + (r + 0.28) * ty, 0, ch - 1))
        yb = int(np.clip(math.ceil(lat["y"] + (r + 0.72) * ty), ya + 1, ch))
        for c in range(cols):
            x = lat["x"] + (c + (0.5 if shift_rows[r] else 0.0)) * tx
            xa = int(np.clip(x + 0.25 * tx, 0, cw - 1))
            xb = int(np.clip(math.ceil(x + 0.75 * tx), xa + 1, cw))
            cell[r, c] = np.median(core[ya:yb, xa:xb].reshape(-1, 3), axis=0)

    # The ground is the most common colour; the side stripes keep one colour all the way down.
    mr, mc = max(2, rows // 10), max(2, cols // 10)
    inner = cell[mr:rows - mr, mc:cols - mc].reshape(-1, 3)
    keys = (np.round(inner * 12.0) @ np.array([169.0, 13.0, 1.0])).astype(int)
    vals, cnt = np.unique(keys, return_counts=True)
    bg = np.median(inner[keys == vals[np.argmax(cnt)]], axis=0).astype(np.float32)
    diff = cell - bg
    far = np.linalg.norm(diff, axis=-1)
    # Warp stripes run straight up, so they are read without the shift of the bricks.
    column, steady = np.zeros((cols, 3), dtype=np.float32), np.zeros(cols, dtype=bool)
    ya, yb = int(0.1 * ch), int(0.9 * ch)
    for c in range(cols):
        xa = int(np.clip(lat["x"] + (c + 0.2) * tx, 0, cw - 1))
        xb = int(np.clip(math.ceil(lat["x"] + (c + 0.8) * tx), xa + 1, cw))
        line = np.median(core[ya:yb, xa:xb], axis=1)
        column[c] = np.median(line, axis=0)
        steady[c] = (np.linalg.norm(line - column[c], axis=-1) < 0.25).mean() > 0.72
    stripe = steady & (np.linalg.norm(column - bg, axis=-1) > 0.12)
    stripe[max(3, cols // 12):cols - max(3, cols // 12)] = False

    # A second ground, such as a darker panel, differs in lightness but hardly in colour.
    unit = bg / max(float(np.linalg.norm(bg)), 1e-6)
    along = diff @ unit
    across = np.linalg.norm(diff - along[..., None] * unit, axis=-1)
    dark = np.linalg.norm(bg) < 0.35
    motif = far > 0.15 if dark else np.hypot(across / 0.085, along / 0.30) > 1.0
    if stripe.any():                        # nothing is brocaded outside the stripes
        idx = np.where(stripe)[0]
        left, right = idx[idx < cols // 2], idx[idx >= cols // 2]
        edge = np.zeros(cols, dtype=bool)
        if len(left):
            edge[:left.max() + 1] = True
        if len(right):
            edge[right.min():] = True
        motif[:, edge] = False
        # A cord or seam beside the stripes counts as one of them.
        stripe |= edge & (np.linalg.norm(column - bg, axis=-1) > 0.12)
    warp = np.repeat(bg[None], cols, axis=0)
    warp[stripe] = column[stripe]
    cell[~motif] = bg
    return cell, motif, stripe, warp, bg, shift_rows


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

    # 2. Vertical bounds (exclude loose warp fringes which contain page-bg gaps between strands)
    if manual_crop_y is not None:
        y0 = max(0, int(round(manual_crop_y[0] * h)))
        y1 = min(h, int(round(manual_crop_y[1] * h)))
    else:
        inner_x0 = x0 + max(1, int(0.05 * (x1 - x0)))
        inner_x1 = x1 - max(1, int(0.05 * (x1 - x0)))
        row_solid = (dist_page[:, inner_x0:inner_x1] > 0.04).mean(axis=1)
        row_sat = (sat[:, inner_x0:inner_x1] > 0.16).mean(axis=1)
        woven_rows = np.where((row_solid > 0.94) | (row_sat > 0.24))[0]
        if len(woven_rows) > 10:
            y0 = max(0, int(woven_rows[0]))
            y1 = min(h, int(woven_rows[-1]) + 1)
        else:
            y0, y1 = int(0.08 * h), int(0.92 * h)

        y0, y1 = _trim_fringe(dist_page[:, inner_x0:inner_x1], y0, y1)
        x0, x1 = _trim_fringe(dist_page[y0:y1].T, x0, x1)      # some cloths have side fringes

    core = rgb[y0:y1, x0:x1]
    ch, cw, _ = core.shape
    aspect = cw / max(ch, 1)

    # A drawn cloth is read stitch by stitch, just as its chart has it.
    lat = _find_grid(core) if grid_rows <= 0 else None
    if lat is not None:
        cell, motif, stripe, warp, bg, shift_rows = _read_grid(core, lat)
        print(f"[loom] Found the drawn grid: {lat['rows']} rows of {lat['cols']} stitches, "
              f"{'square' if lat['shifted'] is None else 'staggered like bricks (pinzi)'}.")
        side = np.where(stripe)[0]
        return {
            "grid_lin": srgb_to_linear(cell), "bg_lin": srgb_to_linear(bg),
            "warp_lin": srgb_to_linear(warp), "is_motif": motif, "selvedge_mask": stripe,
            "aspect": lat["cols"] * lat["tx"] / (lat["rows"] * lat["ty"]),
            "lattice": "square" if lat["shifted"] is None else "pinzi", "shift_rows": shift_rows,
            "row_scale": np.ones(lat["rows"], dtype=np.float32), "grid_idx": None,
            "meta": {"crop": (x0, x1, y0, y1), "bg_srgb": bg, "motif_pct": 100.0 * float(motif.mean()),
                     "selvedge_cols": (int((side < lat["cols"] // 2).sum()),
                                       int((side >= lat["cols"] // 2).sum()))},
        }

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

    # Detect continuous vertical selvedge columns by color divergence from bg_mean_srgb
    # (works on both cream AND dark saturated indigo/black grounds)
    col_diff_bg = np.linalg.norm(grid_mean - bg_mean_srgb[None, None, :], axis=-1)
    col_is_stripe = (col_diff_bg[margin_r:rows - margin_r] > 0.10).mean(axis=0) > 0.72
    max_selv = max(2, min(8, cols // 14))
    left_selv_cols = 0
    while left_selv_cols < max_selv and col_is_stripe[left_selv_cols]:
        left_selv_cols += 1
    right_selv_cols = 0
    while right_selv_cols < max_selv and col_is_stripe[cols - 1 - right_selv_cols]:
        right_selv_cols += 1
    if left_selv_cols > 0 and right_selv_cols > 0 and abs(left_selv_cols - right_selv_cols) <= 1:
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
    for c in range(cols):
        if selvedge_mask[c]:
            c_a, c_b = rx[c], max(rx[c] + 1, rx[c + 1])
            col_patch = core[:, c_a:c_b].reshape(-1, 3)
            warp_srgb[c] = np.percentile(col_patch, 65, axis=0).astype(np.float32)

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


def load_brocade_input(input_path, grid_rows, default_rows, workdir, page=1, dpi=300, manual_crop_y=None):
    abs_path = os.path.abspath(input_path)
    if not os.path.exists(abs_path):
        raise FileNotFoundError(f"Input file not found: {abs_path}")

    ext = os.path.splitext(abs_path)[1].lower()
    if ext == ".json":
        return load_librocade_json(abs_path)
    if ext == ".wif":
        return load_librocade_wif(abs_path)

    png_path = rasterize_pdf_to_png(abs_path, workdir, page=page, dpi=dpi)
    img = bpy.data.images.load(png_path, check_existing=True)
    w, h = img.size
    buf = np.empty(w * h * 4, dtype=np.float32)
    img.pixels.foreach_get(buf)
    rgba = buf.reshape((h, w, 4))[::-1]
    alpha = rgba[:, :, 3:4]
    rgb = rgba[:, :, :3] * alpha + (1.0 - alpha)

    spec = analyze_brocade_rgb(rgb, grid_rows=grid_rows, default_rows=default_rows, manual_crop_y=manual_crop_y)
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


def create_packed_shed_image(over_ends, bind_ends, dims, plan, seed=5):
    """
    One pixel per (warp end, row):
      R = 1 when this end stays down on the pattern pick (the float passes over it)
      G = 0.5 + sideways pull towards the middle of its bundle on that pick
      B = how far from the fell a coloured yarn lies at this end (0 = no yarn here)
    """
    rng = np.random.default_rng(seed)
    rows = over_ends.shape[0]
    down = over_ends & ~bind_ends
    n = down.shape[1]
    base = _bundle_edges(n, 0.040, 0.080, dims["pitch"], rng)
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


def end_masks(is_motif, labels, tie_mask, shift_rows, lattice, ends):
    """
    The same draft warp end by warp end: where a float passes over an end, and where an end
    rides over the float to bind it. Shifted rows of the brick lattice move by half a
    brick, and one end binds each brick to the next one of its colour.
    """
    over = np.repeat(is_motif, ends, axis=1)
    bind = np.repeat(tie_mask & is_motif, ends, axis=1)
    if lattice == "pinzi":
        joined = is_motif[:, 1:] & is_motif[:, :-1] & (labels[:, 1:] == labels[:, :-1])
        bind[:, ends::ends] |= joined
        k = ends // 2
        for m in (over, bind):
            m[shift_rows, k:] = m[shift_rows, :-k].copy()
            m[shift_rows, :k] = False
    return over, bind


def build_warp_mesh(warp_lin, over_ends, bind_ends, selvedge_mask, dims, seed=7):
    """
    `ends` fine warp yarns per stitch column. Each is two polylines:
      fringe -> cloth -> fringe, and the loom apron down to the warp beam.
    They meet end to end while weaving, so cutting the cloth off the loom is
    just the apron sliding away. Nothing is ever deleted, so motion blur works.
    """
    rng = np.random.default_rng(seed)
    rows, cols, ends = dims["rows"], dims["cols"], dims["ends"]
    width, height, dy = dims["width"], dims["height"], dims["dy"]
    n = cols * ends
    amp, fringe_len = dims["warp_amp"], dims["fringe_len"]
    rest_dx = _bundle_offsets(_bundle_edges(n, 0.014, 0.036, dims["pitch"], rng), dims["pitch"])

    r_idx = np.arange(rows, dtype=np.float32)
    y_mid = 0.5 * height - (r_idx + 0.5) * dy
    tf = np.linspace(0.0, 1.0, 9)[1:]
    t_top = tf[::-1]
    n_ap = max(24, int(round(0.42 * height / dy)))
    t_ap = np.linspace(0.0, 1.0, n_ap + 1)

    strands = []
    for e in range(n):
        c = e // ends
        x = (e + 0.5) * dims["pitch"] - 0.5 * width
        seed_e, parity = float(rng.random()), (1.0 if e % 2 == 0 else -1.0)
        over = np.where((r_idx.astype(int) + e) % 2 == 0, amp, -amp)
        # Under a float the ends are pressed into the cloth; a tie end rides over it.
        z_mid = np.where(over_ends[:, e],
                         np.where(bind_ends[:, e], dims["ground_rad"] + 1.5 * dims["float_rad"],
                                  0.45 * over - 0.55 * amp),
                         over)
        len_t = fringe_len * rng.uniform(0.78, 1.12)
        len_b = fringe_len * rng.uniform(0.78, 1.12)
        clump_t = 0.008 * math.sin(e * 0.42 / ends) + rng.uniform(-0.005, 0.005)
        clump_b = 0.007 * math.sin(e * 0.47 / ends + 1.2) + rng.uniform(-0.004, 0.004)
        wav = seed_e * math.tau

        xs = np.full(8 + rows + 8, x)
        xs[:8] += clump_t * t_top ** 1.5 + 0.004 * np.sin(5.0 * t_top + wav) * t_top
        ys = np.concatenate([0.5 * height + t_top * len_t, y_mid, -0.5 * height - tf * len_b])
        wz = np.concatenate([0.004 * np.cos(4.0 * t_top + wav) * t_top, z_mid,
                             0.006 * np.cos(4.0 * tf + wav) * tf])
        fdx = np.concatenate([np.zeros(8 + rows),
                              clump_b * tf ** 1.6 + 0.003 * np.sin(5.0 * tf + wav) * tf])
        ridx = np.concatenate([-1.0 - 6.0 * t_top, r_idx, rows - 0.5 + tf * len_b / dy])
        common = {
            "col_u": (e + 0.5) / n, "col_parity": parity, "strand_seed": seed_e,
            "strand_radius": dims["warp_rad"] * (1.06 if selvedge_mask[c] else 1.0),
            "rest_dx": rest_dx[e],
            "ground_arc": float(rest_arc(x, -0.5 * width, 0.5 * width, 0.0, dims)),
        }
        rgb = warp_lin[c] * rng.uniform(0.93, 1.05)
        strands.append((np.column_stack([xs, ys, np.zeros_like(xs)]), rgb,
                        dict(common, row_index=ridx, woven_z=wz, fringe_dx=fdx, is_apron=0.0)))
        y0 = ys[-1]
        y_ap = y0 + t_ap * (dims["beam_y"] - y0)
        strands.append((np.column_stack([np.full(n_ap + 1, x), y_ap, np.zeros(n_ap + 1)]), rgb,
                        dict(common, row_index=rows + 999.0, woven_z=0.0, fringe_dx=0.0, is_apron=1.0)))

    obj = _polyline_object("LoomWarps", strands, (
        "row_index", "col_u", "col_parity", "woven_z", "fringe_dx", "rest_dx", "ground_arc",
        "strand_seed", "strand_radius", "is_apron"))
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


def plan_brocade_yarns(is_motif, labels, shift_rows, dims, technique="auto", seed=23):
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
    gap = max(2, int(round(0.08 * cols)))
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
            v["shift"] = 0.5 if shift_rows[r] else 0.0
            t += v["sec"]
            v["t1"] = 0.95 * t / total
            # Separate yarns never lie in one exact line before they are beaten in.
            v["lift"] = (1.3 * dims["dy"] * i if v["full"] else
                         (1.3 * len(through) + 1.1 * float(rng.random())) * dims["dy"])
        plan.append(yarns)
    return plan


def yarn_x_range(v, dims):
    """Left and right end of a planned yarn. A through yarn runs from edge to edge."""
    off = v["shift"] * dims["dx"] - 0.5 * dims["width"]
    x0, x1 = v["a"] * dims["dx"] + off, (v["b"] + 1) * dims["dx"] + off
    if v["full"]:
        return -0.5 * dims["width"], 0.5 * dims["width"]
    return x0 - 0.3 * dims["dx"], x1 + 0.3 * dims["dx"]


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
                    lattice="square", shift_rows=None, row_scale=None, seed=19):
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
    subs = np.array([-0.40, 0.0, 0.40]) if lattice == "pinzi" else np.array([-0.27, 0.27])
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

        shift = 0.5 * dx if shift_rows is not None and shift_rows[r] else 0.0
        order = {lab: i for i, lab in enumerate(sorted({v["lab"] for v in plan[r]}))}
        for v in plan[r]:
            on, a, b = v["on"], v["a"], v["b"]
            up = on & ~tie_mask[r]
            z = np.repeat(np.where(up, z_top, z_back - 0.6 * order[v["lab"]] * dims["float_rad"]), k)
            z[np.repeat(on & tie_mask[r], k)] = 0.15 * z_top
            if lattice == "pinzi":
                z = np.where(np.repeat(up, k) & np.tile(np.abs(subs) > 0.3, cols), 0.70 * z_top, z)
            # Shifted rows end half a brick later, but no yarn may stick out of the edge.
            xs = xs_cell[a * k:(b + 1) * k] + shift
            out = xs - (0.5 * width - 0.5 * dims["pitch"])
            xs = np.where(out > 0.0, 0.5 * width - 0.5 * dims["pitch"] + 0.02 * out, xs)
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


# ---------------------------------------------------------------------------
# 3. Materials: Seamless 3-Ply Helical Yarn + True Yarn-Tangent Anisotropy
# ---------------------------------------------------------------------------

def create_yarn_material_seamless():
    mat = bpy.data.materials.new(name="LiBrocadeYarnMat")
    ensure_use_nodes(mat)
    nt = mat.node_tree
    nt.nodes.clear()
    links = nt.links

    out = nt.nodes.new("ShaderNodeOutputMaterial")
    out.location = (1080, 0)

    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.location = (680, 0)
    set_input(bsdf, "Roughness", 0.46)
    set_input(bsdf, "Specular IOR Level", 0.30)
    set_input(bsdf, "Anisotropic", 0.45)
    set_input(bsdf, "Anisotropic Rotation", 0.0)
    if not set_input(bsdf, "Sheen Weight", 0.85):
        set_input(bsdf, "Sheen", 0.85)
    set_input(bsdf, "Sheen Roughness", 0.38)
    set_input(bsdf, "Sheen Tint", (1.0, 0.99, 0.95, 1.0))

    attr_col = nt.nodes.new("ShaderNodeAttribute")
    attr_col.attribute_name = "thread_color"
    attr_col.location = (-620, 320)

    attr_seed = nt.nodes.new("ShaderNodeAttribute")
    attr_seed.attribute_name = "strand_seed"
    attr_seed.location = (-620, 120)

    map_val = nt.nodes.new("ShaderNodeMapRange")
    map_val.inputs["From Min"].default_value = 0.0
    map_val.inputs["From Max"].default_value = 1.0
    map_val.inputs["To Min"].default_value = 0.90
    map_val.inputs["To Max"].default_value = 1.10
    map_val.location = (-360, 120)

    hsv = nt.nodes.new("ShaderNodeHueSaturation")
    hsv.inputs["Saturation"].default_value = 1.04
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
    u_twist.inputs[1].default_value = 900.0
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

    u_noise = nt.nodes.new("ShaderNodeMath")
    u_noise.operation = "MULTIPLY"
    u_noise.inputs[1].default_value = 90.0
    u_noise.location = (-720, -680)

    cx_sc = nt.nodes.new("ShaderNodeMath")
    cx_sc.operation = "MULTIPLY"
    cx_sc.inputs[1].default_value = 0.45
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
    sy_sc.inputs[1].default_value = 0.45
    sy_sc.location = (-520, -1000)

    comb_noise = nt.nodes.new("ShaderNodeCombineXYZ")
    comb_noise.location = (-320, -820)

    noise_fib = nt.nodes.new("ShaderNodeTexNoise")
    noise_fib.inputs["Scale"].default_value = 3.2
    noise_fib.inputs["Detail"].default_value = 6.0
    noise_fib.inputs["Roughness"].default_value = 0.72
    noise_fib.location = (-100, -820)

    m_ply = nt.nodes.new("ShaderNodeMath")
    m_ply.operation = "MULTIPLY"
    m_ply.inputs[1].default_value = 0.68
    m_ply.location = (240, -240)

    m_fib = nt.nodes.new("ShaderNodeMath")
    m_fib.operation = "MULTIPLY"
    m_fib.inputs[1].default_value = 0.32
    m_fib.location = (240, -680)

    m_sum = nt.nodes.new("ShaderNodeMath")
    m_sum.operation = "ADD"
    m_sum.location = (400, -320)

    bump = nt.nodes.new("ShaderNodeBump")
    bump.inputs["Strength"].default_value = 0.52
    bump.inputs["Distance"].default_value = 0.0008
    bump.location = (520, -180)

    rough_map = nt.nodes.new("ShaderNodeMapRange")
    rough_map.inputs["From Min"].default_value = 0.0
    rough_map.inputs["From Max"].default_value = 1.0
    rough_map.inputs["To Min"].default_value = 0.55
    rough_map.inputs["To Max"].default_value = 0.78
    rough_map.location = (400, 20)

    ao_mix = nt.nodes.new("ShaderNodeMix")
    ao_mix.data_type = "RGBA"
    ao_mix.blend_type = "MULTIPLY"
    ao_mix.inputs["Factor"].default_value = 0.22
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

    links.new(ply_01.outputs["Result"], rough_map.inputs["Value"])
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
    set_input(bsdf, "Roughness", 0.48)
    set_input(bsdf, "Coat Weight", 0.10)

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
    ramp.color_ramp.elements[0].position = 0.25
    ramp.color_ramp.elements[0].color = (0.27, 0.145, 0.060, 1.0)
    ramp.color_ramp.elements[1].position = 0.78
    ramp.color_ramp.elements[1].color = (0.52, 0.32, 0.150, 1.0)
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
    on_sword = g.ramp(x - tip, 0.0, 0.16 * dims["width"])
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

    # Neighbouring ends cling together below the fell, more so in an open shed.
    openness = g.clamp(mag / (0.35 * dims["shed_height"]))
    cling = g.ramp(dist, 0.0, 0.42 * dims["shed_depth"]) * (
        1.0 - g.ramp(dist, 0.9 * dims["shed_depth"], 3.0 * dims["shed_depth"]) * 0.75)
    pull = (bundle_dx * ch["is_pat"] * openness * 0.34 * (1.0 - ch["fast"]) + g.attr("rest_dx") * 0.26)
    pull = pull * cling * (1.0 - ch["relax"])

    dz = g.lerp(z_bare, g.attr("woven_z"), g.max(woven, ch["relax"]))
    # Below the last row the stored shape is the loose fringe, which appears once cut.
    dx = pull * (1.0 - woven) + g.attr("fringe_dx") * ch["relax"]
    dy_cut = g.attr("is_apron") * ch["cut"] * -1.0
    g.move_and_sweep(g.vec(dx, dy_cut, dz), g.attr("strand_radius"), material, profile_res, spline_res)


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


def _plain_yarn_material(name, rgb):
    mat = bpy.data.materials.new(name)
    ensure_use_nodes(mat)
    bsdf = mat.node_tree.nodes.get("Principled BSDF")
    if bsdf:
        set_input(bsdf, "Base Color", (float(rgb[0]), float(rgb[1]), float(rgb[2]), 1.0))
        set_input(bsdf, "Roughness", 0.8)
    return mat


def create_loom_tools(timeline, keys, dims, wood_mat, palette, ground_rgb):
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
    heddle = _rod("HeddleRod", 1.24 * d["width"], 0.011, wood_mat)
    beam = _rod("WarpBeam", 1.24 * d["width"], 0.026, wood_mat)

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
        for ob in (sword, tab_sh, *shuttles.values()):
            ob.keyframe_insert("location", frame=f)
            ob.keyframe_insert("rotation_euler", frame=f)
        for ob in (heddle, beam):
            ob.keyframe_insert("location", frame=f)
    for ob in (sword, tab_sh, heddle, beam, *shuttles.values(), *bobbins.values()):
        set_keyframe_interpolation(ob, "LINEAR")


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
    """Dark indigo cloth below the loom, like the weaver's lap, in place of an empty void."""
    bm = bmesh.new()
    bmesh.ops.create_grid(bm, x_segments=1, y_segments=1, size=12.0 * height)
    mesh = bpy.data.meshes.new("BackdropMesh")
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new("Backdrop", mesh)
    obj.location = (0.0, 0.0, -0.45)
    bpy.context.collection.objects.link(obj)
    mat = bpy.data.materials.new("BackdropCloth")
    ensure_use_nodes(mat)
    nt = mat.node_tree
    bsdf = nt.nodes.get("Principled BSDF")
    if bsdf:
        set_input(bsdf, "Roughness", 0.95)
        noise = nt.nodes.new("ShaderNodeTexNoise")
        noise.inputs["Scale"].default_value = 1.6
        ramp = nt.nodes.new("ShaderNodeValToRGB")
        ramp.color_ramp.elements[0].position = 0.35
        ramp.color_ramp.elements[0].color = (0.006, 0.007, 0.012, 1.0)
        ramp.color_ramp.elements[1].position = 0.70
        ramp.color_ramp.elements[1].color = (0.020, 0.023, 0.036, 1.0)
        geo = nt.nodes.new("ShaderNodeNewGeometry")
        nt.links.new(geo.outputs["Position"], noise.inputs["Vector"])
        nt.links.new(noise.outputs["Fac"], ramp.inputs["Fac"])
        nt.links.new(ramp.outputs["Color"], bsdf.inputs["Base Color"])
    mesh.materials.append(mat)
    return obj


def camera_pose(t, timeline, width, height, full_dist, lens, sensor, aspect_frame, handheld):
    """
    Camera position and aim at time t. The weaving is seen from the weaver's seat, a
    little to one side and nearly still. Then one continuous move goes to the full cloth.
    """
    # Keep both edges in view, so that the shuttle and the sword can be seen arriving.
    view_w = max(1.10 * width, 0.62 * height * aspect_frame * 0.55)
    near = min(view_w * lens / (sensor * min(1.0, aspect_frame)), full_dist)
    hero_y = timeline.smooth_fell(t) - 0.045 * height      # follow the work down the cloth
    if timeline.mode == "full-growth":
        k = ease(t, 0.30 * timeline.T, 0.90 * timeline.T)
        hero_y = min(hero_y, 0.28 * height)
    elif timeline.mode == "macro-pick":
        k = 0.0
    else:
        k = ease(t, timeline.t1 - 0.4, mix(timeline.t1, timeline.T, 0.80))

    look = Vector((0.24, -0.66, 1.0)).normalized()
    top = Vector((0.0, -0.05, 1.0)).normalized()
    direction = look.lerp(top, k).normalized()
    aim = Vector((0.0, mix(hero_y, 0.0, k), 0.0))
    dist = near * (full_dist / near) ** k
    pos = aim + direction * dist

    # Slow drift of hands that are trying to hold still. It fades for the final shot.
    amp = handheld * 0.0045 * dist * (1.0 - 0.9 * k)
    sway = lambda a, b, c: (math.sin(a * t + c) + 0.55 * math.sin(b * t + 2.1 * c)) / 1.55
    pos += amp * Vector((sway(0.83, 1.97, 0.4), sway(0.71, 1.61, 1.9), 0.8 * sway(0.57, 1.33, 3.1)))
    aim += 0.55 * amp * Vector((sway(0.94, 2.23, 5.0), sway(0.77, 1.84, 2.6), 0.0))
    return pos, aim


def setup_scene_and_camera(args, width, height, timeline):
    scene = bpy.context.scene
    scene.frame_start = 1
    scene.frame_end = args.frames
    scene.render.fps = args.fps

    presets = {
        "preview":   (1280, 720, 16, False),
        "standard":  (1920, 1080, 32, True),
        "broadcast": (1920, 1080, 64, True),
    }
    rx, ry, samples, mb = presets[args.quality]
    scene.render.resolution_x = rx
    scene.render.resolution_y = ry
    scene.render.resolution_percentage = max(10, args.scale)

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

    add_area("Key_Raking_Left", (-2.2, 1.4, 1.05), (0.0, 0.0, 0.0), 210.0, 1.7, (1.0, 0.96, 0.91))
    add_area("Fill_Soft_Right", (2.1, -1.6, 1.85), (0.0, 0.0, 0.0), 60.0, 2.2, (0.86, 0.94, 1.0))
    add_area("Rim_Shed_Glance", (0.8, 2.3, 0.65), (0.0, -0.1, 0.03), 135.0, 0.85, (1.0, 0.93, 0.84))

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
        pos, aim = camera_pose((f - 1) / args.fps, timeline, width, height, dist,
                               cam_data.lens, cam_data.sensor_width, rx / ry, args.handheld)
        cam_obj.location = pos
        target.location = aim
        cam_obj.keyframe_insert("location", frame=f)
        target.keyframe_insert("location", frame=f)
    for obj in (cam_obj, target):
        set_keyframe_interpolation(obj, "LINEAR")

    create_backdrop(height)

    configure_cycles_gpu(scene)
    scene.cycles.samples = args.samples if args.samples > 0 else samples
    scene.cycles.use_denoising = True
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

    stem = os.path.splitext(os.path.basename(args.input))[0]
    output_mp4 = args.output if args.output else os.path.join(args.workdir, f"{stem}_loom.mp4")

    default_rows = {"preview": 90, "standard": 130, "broadcast": 160}[args.quality]
    profile_res = 6 if args.quality == "preview" else 8
    spline_res = 2

    spec = load_brocade_input(
        args.input,
        grid_rows=args.grid,
        default_rows=default_rows,
        workdir=args.workdir,
        page=args.page,
        dpi=args.pdf_dpi,
        manual_crop_y=args.crop_y,
    )
    grid_lin = spec["grid_lin"]
    bg_lin = spec["bg_lin"]
    warp_lin = spec["warp_lin"]
    is_motif = spec["is_motif"]
    selvedge_mask = spec["selvedge_mask"]
    aspect = spec["aspect"]
    lattice = spec["lattice"]
    row_scale = spec["row_scale"]
    grid_idx = spec["grid_idx"]

    shift_rows = spec.get("shift_rows", np.zeros(len(is_motif), dtype=bool))
    ends = args.ends if args.ends > 0 else (2 if args.quality == "preview" else 3)
    if lattice == "pinzi":
        # A brick is twice as long as it is high, and shifted rows need half a brick.
        ends = max(2, args.ends + args.ends % 2) if args.ends > 0 else 4

    rows, cols = is_motif.shape
    height = 1.60
    width = height * aspect
    dims = loom_dims(width, height, rows, cols, ends, args.shed_depth, args.shed_height)

    labels, palette = classify_yarn_colors(grid_lin, is_motif, grid_idx)
    tie_mask = compute_tie_mask(is_motif, labels, lattice, args.max_float)
    over_ends, bind_ends = end_masks(is_motif, labels, tie_mask, shift_rows, lattice, ends)
    plan = plan_brocade_yarns(is_motif, labels, shift_rows, dims, args.brocade)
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

    warp_obj = build_warp_mesh(warp_lin, over_ends, bind_ends, selvedge_mask, dims)
    weft_obj = build_weft_mesh(bg_lin, is_motif, palette, tie_mask, dims, plan,
                               lattice=lattice, shift_rows=shift_rows, row_scale=row_scale)
    shed_img = create_packed_shed_image(over_ends, bind_ends, dims, plan)
    attach_warp_motion(warp_obj, rig, shed_img, yarn_mat, dims, max(5, profile_res - 2), spline_res)
    attach_weft_motion(weft_obj, rig, yarn_mat, dims, profile_res, spline_res)
    key_cloth_jolt((warp_obj, weft_obj), keys)

    if not args.no_loom_tools:
        create_loom_tools(timeline, keys, dims, wood_mat, palette, bg_lin)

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
