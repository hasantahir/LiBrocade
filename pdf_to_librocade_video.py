#!/usr/bin/env python3
"""
PDF / JSON / WIF -> Backstrap-Loom Li Brocade 3D Video Pipeline (Blender 4.0–5.x+)

Give this script either:
  - A native `librocade` weave export (.json or .wif, e.g. kids-dino.json) for
    pixel-exact, moire-free stitch geometry and true hex yarn colors, OR
  - A Li Brocade vector PDF or raster image (e.g. librocade-kids-standalone.pdf).

It automatically:
  1. Loads exact weave data (.json / .wif) or rasterizes & analyzes the PDF/image
     with moire-resistant pick-pitch detection and light/dark ground support.
  2. Builds a physically authentic backstrap-loom 3D scene in Blender 4.x & 5.x:
       - Continuous tensioned vertical warp yarns (taut below the fell line,
         relaxing into loose fringes once weaving finishes)
       - Dynamic V-shaped selective pattern sheds and alternating tabby sheds
       - Shuttle-synchronized two-pick weaving (supplementary brocade floats
         with warp tie-down points + ground tabby weft)
       - Smooth, collision-free hardwood sword batten & bamboo shuttle stick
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
    p.add_argument("--grid", type=int, default=0,
                   help="Override pick/row count for PDF/image input (0 = auto-detect native rows or quality default)")
    p.add_argument("--max-float", type=int, default=4,
                   help="Maximum supplementary float span in stitches before inserting a warp tie-down")
    p.add_argument("--frames", type=int, default=300, help="Total animation frames")
    p.add_argument("--fps", type=int, default=60, help="Video frame rate")
    p.add_argument("--crf", type=int, default=16, help="FFmpeg H.264 CRF quality (lower = higher quality)")
    p.add_argument("--start-row-frac", type=float, default=0.38,
                   help="Starting row fraction (0..1) for macro-pick / hero-showcase Act 1")
    p.add_argument("--macro-rows", type=int, default=12, help="Slow hero rows in macro-pick mode")
    p.add_argument("--shed-height", type=float, default=0.055, help="Vertical warp shed opening")
    p.add_argument("--shed-depth", type=float, default=0.22, help="Distance below fell line where shed peaks")
    p.add_argument("--no-loom-tools", action="store_true", help="Hide wooden sword batten and shuttle stick")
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


def smoothstep_py(edge0, edge1, x):
    if edge1 <= edge0:
        return 1.0 if x >= edge1 else 0.0
    t = max(0.0, min(1.0, (x - edge0) / (edge1 - edge0)))
    return t * t * (3.0 - 2.0 * t)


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
                k, v = line.split("=", 1)
                sections[cur][k.strip()] = v.strip()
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


def load_librocade_json(json_path):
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
    sib_wif = os.path.splitext(json_path)[0] + ".wif"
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
    return {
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


def load_librocade_wif(wif_path):
    """Load a librocade WIF file (using sibling JSON if available, else parsing WIF liftplan)."""
    sib_json = os.path.splitext(wif_path)[0] + ".json"
    if os.path.isfile(sib_json):
        print(f"[loom] Using sibling librocade JSON {os.path.basename(sib_json)} + WIF warp colors.")
        return load_librocade_json(sib_json)

    sections = _parse_wif_sections(wif_path)
    color_table = _wif_color_table_srgb(sections)
    warp_sec = sections.get("WARP", {})
    weft_sec = sections.get("WEFT", {})
    n_ends = int(warp_sec.get("Threads", 0))
    n_picks = int(weft_sec.get("Threads", 0))
    if n_ends <= 0 or n_picks <= 0:
        raise ValueError(f"Invalid WIF file (missing WARP/WEFT thread counts): {wif_path}")

    bg_idx = int(warp_sec.get("Color", 1))
    ground_weft_idx = int(weft_sec.get("Color", bg_idx))
    bg_srgb = color_table.get(bg_idx, np.array([0.95, 0.92, 0.88], dtype=np.float32))
    weft_cols_sec = sections.get("WEFT COLORS", {})
    warp_cols_sec = sections.get("WARP COLORS", {})
    threading_sec = sections.get("THREADING", {})
    liftplan_sec = sections.get("LIFTPLAN", {})

    shaft_to_ends = {}
    for e in range(1, n_ends + 1):
        sh = int(threading_sec.get(str(e), ((e - 1) % 2) + 1))
        shaft_to_ends.setdefault(sh, []).append(e - 1)

    stitch_rows_srgb = []
    stitch_rows_motif = []
    cur_row_col = np.broadcast_to(bg_srgb[None, :], (n_ends, 3)).copy()
    cur_row_mot = np.zeros(n_ends, dtype=bool)
    ground_seen = 0

    for p in range(1, n_picks + 1):
        ci = int(weft_cols_sec.get(str(p), ground_weft_idx))
        if ci == ground_weft_idx:
            if ground_seen >= 2 or (ground_seen > 0 and cur_row_mot.any()):
                stitch_rows_srgb.append(cur_row_col)
                stitch_rows_motif.append(cur_row_mot)
                cur_row_col = np.broadcast_to(bg_srgb[None, :], (n_ends, 3)).copy()
                cur_row_mot = np.zeros(n_ends, dtype=bool)
                ground_seen = 0
            ground_seen += 1
        else:
            lifted = set()
            lp = liftplan_sec.get(str(p), "")
            for tok in lp.split(","):
                tok = tok.strip()
                if tok.isdigit():
                    lifted.update(shaft_to_ends.get(int(tok), ()))
            p_rgb = color_table.get(ci, bg_srgb)
            for e0 in range(n_ends):
                if e0 not in lifted:
                    cur_row_col[e0] = p_rgb
                    cur_row_mot[e0] = True

    if ground_seen > 0 or cur_row_mot.any():
        stitch_rows_srgb.append(cur_row_col)
        stitch_rows_motif.append(cur_row_mot)

    rows_arr = np.stack(stitch_rows_srgb[::-1], axis=0)
    mot_arr = np.stack(stitch_rows_motif[::-1], axis=0)
    warp_srgb_full = np.array(
        [color_table.get(int(warp_cols_sec.get(str(e), bg_idx)), bg_srgb) for e in range(1, n_ends + 1)],
        dtype=np.float32,
    )
    if n_ends % 2 == 0 and n_ends > 160:
        rows_arr = rows_arr[:, 0::2, :]
        mot_arr = mot_arr[:, 0::2] | mot_arr[:, 1::2]
        warp_srgb_full = 0.5 * (warp_srgb_full[0::2] + warp_srgb_full[1::2])

    selvedge_mask = np.linalg.norm(warp_srgb_full - bg_srgb[None, :], axis=-1) > 0.06
    mot_arr[:, selvedge_mask] = False
    rows, cols = mot_arr.shape
    aspect = cols / max(rows, 1)
    print(f"[loom] Loaded WIF ({os.path.basename(wif_path)}): {rows} picks x {cols} warps | motif={100.0 * mot_arr.mean():.1f}%")
    return {
        "grid_lin": srgb_to_linear(rows_arr),
        "bg_lin": srgb_to_linear(bg_srgb),
        "warp_lin": srgb_to_linear(warp_srgb_full),
        "is_motif": mot_arr,
        "selvedge_mask": selvedge_mask,
        "aspect": aspect,
        "lattice": "square",
        "row_scale": np.ones(rows, dtype=np.float32),
        "grid_idx": None,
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


def create_packed_motif_image(is_motif):
    rows, cols = is_motif.shape
    img = bpy.data.images.new("MotifMaskImg", width=cols, height=rows, alpha=False, float_buffer=True)
    img.colorspace_settings.name = "Non-Color"
    rgba = np.ones((rows, cols, 4), dtype=np.float32)
    m = is_motif.astype(np.float32)
    rgba[:, :, 0] = m
    rgba[:, :, 1] = m
    rgba[:, :, 2] = m
    img.pixels.foreach_set(rgba.ravel())
    img.pack()
    return img


# ---------------------------------------------------------------------------
# 2. Loom Mesh Builders: Continuous Warps + Bound Brocade Wefts
# ---------------------------------------------------------------------------

def build_continuous_warp_mesh(warp_lin, is_motif, selvedge_mask, tie_mask, width, height, seed=7):
    """
    One continuous vertical polyline per warp yarn:
      Top loose fringe -> Cloth body rows (0..R-1) -> Bottom fringe -> Lower loom apron.
    Bottom fringe clumping (fringe_dx) is stored as an attribute and applied only after
    weaving finishes so bare warps remain straight and taut while under loom tension.
    """
    rng = np.random.default_rng(seed)
    rows, cols = is_motif.shape
    dx = width / cols
    dy = height / rows
    warp_rad = min(dx, dy) * 0.40
    crimp_z = min(dx, dy) * 0.52

    top_fringe_pts = 8
    fringe_len = height * 0.068
    bot_fringe_pts = 8
    bot_apron_pts = 14
    bot_apron_extra = height * 0.36

    verts_list, edges_list, col_list = [], [], []
    row_idx_list, col_u_list, parity_list = [], [], []
    woven_z_list, fringe_dx_list, seed_list, rad_list, apron_list = [], [], [], [], []
    v_offset = 0

    tf_top = np.linspace(1.0, 0.0, top_fringe_pts, endpoint=False, dtype=np.float32)
    tf_bf = np.linspace(0.0, 1.0, bot_fringe_pts + 1, dtype=np.float32)[1:]
    tf_ap = np.linspace(0.0, 1.0, bot_apron_pts + 1, dtype=np.float32)[1:]

    for c in range(cols):
        cx = (c + 0.5) / cols * width - 0.5 * width
        col_u = (c + 0.5) / cols
        parity = 1.0 if (c % 2 == 0) else -1.0
        s_seed = float(rng.random())
        is_selv = bool(selvedge_mask[c])
        w_col = warp_lin[c]

        # 1. Top loose fringe
        f_len_t = fringe_len * (0.78 + 0.36 * rng.random())
        clump_t = math.sin(c * 0.42) * 0.008 + rng.uniform(-0.005, 0.005)
        xs_top = cx + clump_t * (tf_top ** 1.5) + 0.004 * np.sin(tf_top * 5.0 + s_seed * math.tau) * tf_top
        ys_top = (0.5 * height) + tf_top * f_len_t
        zs_top = (0.004 * np.cos(tf_top * 4.0 + s_seed * math.tau) * tf_top).astype(np.float32)
        dx_top = np.zeros(top_fringe_pts, dtype=np.float32)
        r_top = -1.0 - tf_top * 6.0
        ap_top = np.zeros(top_fringe_pts, dtype=np.float32)

        # 2. Cloth body rows (row 0 at top -> row rows-1 at bottom)
        r_idx = np.arange(rows, dtype=np.float32)
        xs_mid = np.full(rows, cx, dtype=np.float32)
        ys_mid = 0.5 * height - (r_idx + 0.5) * dy
        tabby_z = np.where(((r_idx.astype(np.int32) + c) % 2) == 0, 0.55 * crimp_z, -0.55 * crimp_z)
        if is_selv:
            zs_mid = tabby_z * 1.15
        else:
            zs_mid = np.where(
                is_motif[:, c],
                np.where(tie_mask[:, c], 1.05 * crimp_z, -0.92 * crimp_z),
                tabby_z,
            )
        zs_mid = zs_mid.astype(np.float32)
        dx_mid = np.zeros(rows, dtype=np.float32)
        ap_mid = np.zeros(rows, dtype=np.float32)

        # 3. Bottom fringe zone (straight at x=cx while weaving; relaxes by fringe_dx once done)
        f_len_b = fringe_len * (0.78 + 0.36 * rng.random())
        clump_b = math.sin(c * 0.47 + 1.2) * 0.007 + rng.uniform(-0.004, 0.004)
        xs_bf = np.full(bot_fringe_pts, cx, dtype=np.float32)
        dx_bf = (clump_b * (tf_bf ** 1.6) * 0.70 + 0.003 * np.sin(tf_bf * 5.0 + s_seed * math.tau) * tf_bf).astype(np.float32)
        ys_bf = -0.5 * height - tf_bf * f_len_b
        zs_bf = (0.003 * np.cos(tf_bf * 4.0 + s_seed * math.tau) * tf_bf).astype(np.float32)
        r_bf = (rows - 1.0) + tf_bf * (f_len_b / dy)
        ap_bf = np.zeros(bot_fringe_pts, dtype=np.float32)

        # 4. Extended loom apron below bottom fringe (trimmed off once weaving completes)
        xs_ap = np.full(bot_apron_pts, cx, dtype=np.float32)
        dx_ap = np.zeros(bot_apron_pts, dtype=np.float32)
        ys_ap = ys_bf[-1] - tf_ap * bot_apron_extra
        zs_ap = np.zeros(bot_apron_pts, dtype=np.float32)
        r_ap = r_bf[-1] + tf_ap * (bot_apron_extra / dy)
        ap_ap = np.ones(bot_apron_pts, dtype=np.float32)

        xs = np.concatenate([xs_top, xs_mid, xs_bf, xs_ap])
        ys = np.concatenate([ys_top, ys_mid, ys_bf, ys_ap])
        zs = np.zeros_like(xs, dtype=np.float32)
        w_z = np.concatenate([zs_top, zs_mid, zs_bf, zs_ap]).astype(np.float32)
        f_dx = np.concatenate([dx_top, dx_mid, dx_bf, dx_ap]).astype(np.float32)
        r_all = np.concatenate([r_top, r_idx, r_bf, r_ap]).astype(np.float32)
        ap_all = np.concatenate([ap_top, ap_mid, ap_bf, ap_ap]).astype(np.float32)

        n = len(xs)
        verts_list.append(np.column_stack([xs, ys, zs]).astype(np.float32))
        edges_list.append(np.column_stack([
            np.arange(v_offset, v_offset + n - 1, dtype=np.int32),
            np.arange(v_offset + 1, v_offset + n, dtype=np.int32),
        ]))

        rgba = np.array([w_col[0], w_col[1], w_col[2], 1.0], dtype=np.float32)
        col_list.append(np.repeat(rgba[None, :], n, axis=0))
        row_idx_list.append(r_all)
        col_u_list.append(np.full(n, col_u, dtype=np.float32))
        parity_list.append(np.full(n, parity, dtype=np.float32))
        woven_z_list.append(w_z)
        fringe_dx_list.append(f_dx)
        seed_list.append(np.full(n, s_seed, dtype=np.float32))
        rad_list.append(np.full(n, warp_rad * (1.12 if is_selv else 1.0), dtype=np.float32))
        apron_list.append(ap_all)
        v_offset += n

    mesh = bpy.data.meshes.new("LoomWarpsMesh")
    verts = np.vstack(verts_list)
    edges = np.vstack(edges_list)
    mesh.vertices.add(len(verts))
    mesh.vertices.foreach_set("co", verts.ravel())
    mesh.edges.add(len(edges))
    mesh.edges.foreach_set("vertices", edges.ravel())
    mesh.update()

    ca = mesh.attributes.new(name="thread_color", type="FLOAT_COLOR", domain="POINT")
    ca.data.foreach_set("color", np.vstack(col_list).ravel())

    for name, data in [
        ("row_index", np.concatenate(row_idx_list)),
        ("col_u", np.concatenate(col_u_list)),
        ("col_parity", np.concatenate(parity_list)),
        ("woven_z", np.concatenate(woven_z_list)),
        ("fringe_dx", np.concatenate(fringe_dx_list)),
        ("strand_seed", np.concatenate(seed_list)),
        ("strand_radius", np.concatenate(rad_list)),
        ("is_apron", np.concatenate(apron_list)),
    ]:
        a = mesh.attributes.new(name=name, type="FLOAT", domain="POINT")
        a.data.foreach_set("value", data)

    obj = bpy.data.objects.new("LoomWarps", mesh)
    bpy.context.collection.objects.link(obj)
    print(f"[loom] Built {cols} continuous full-length warp yarns ({len(verts):,} verts).")
    return obj


def build_weft_picks_mesh(grid_lin, bg_lin, is_motif, selvedge_mask, width, height,
                          lattice="square", row_scale=None, grid_idx=None, max_float=4, seed=19):
    """
    Creates both horizontal weft passes for every row r = 0..R-1:
      1. Ground tabby binding weft (full width, passes over/under warps).
      2. Supplementary colored brocade floats with:
         - True pinzi brick staggering (when lattice == 'pinzi')
         - Twill warp tie-down dips for long runs (returned as tie_mask for LoomWarps)
         - Per-float shuttle travel bounds (x_start_u, x_end_u) so floats emerge
           progressively in lockstep behind the moving shuttle tip.
    """
    rng = np.random.default_rng(seed)
    rows, cols = is_motif.shape
    dx = width / cols
    dy = height / rows
    ground_rad = min(dx, dy) * 0.41
    motif_rad_base = min(dx, dy) * 0.56
    crimp_z = min(dx, dy) * 0.54
    if row_scale is None:
        row_scale = np.ones(rows, dtype=np.float32)

    tie_mask = np.zeros((rows, cols), dtype=bool)

    verts_list, edges_list, col_list = [], [], []
    row_idx_list, is_pat_list, seed_list, rad_list = [], [], [], []
    x_start_list, x_end_list, whip_scale_list = [], [], []
    v_offset = 0

    def add_pick(pts, rgb, r_val, pat_flag, s_seed, rad, u0, u1, whip_sc):
        nonlocal v_offset
        n = len(pts)
        verts_list.append(pts.astype(np.float32))
        edges_list.append(np.column_stack([
            np.arange(v_offset, v_offset + n - 1, dtype=np.int32),
            np.arange(v_offset + 1, v_offset + n, dtype=np.int32),
        ]))
        rgba = np.array([rgb[0], rgb[1], rgb[2], 1.0], dtype=np.float32)
        col_list.append(np.repeat(rgba[None, :], n, axis=0))
        row_idx_list.append(np.full(n, r_val, dtype=np.float32))
        is_pat_list.append(np.full(n, pat_flag, dtype=np.float32))
        seed_list.append(np.full(n, s_seed, dtype=np.float32))
        rad_list.append(np.full(n, rad, dtype=np.float32))
        x_start_list.append(np.full(n, u0, dtype=np.float32))
        x_end_list.append(np.full(n, u1, dtype=np.float32))
        whip_scale_list.append(np.full(n, whip_sc, dtype=np.float32))
        v_offset += n

    c_indices = np.arange(cols, dtype=np.int32)
    xs_full = (c_indices + 0.5) / cols * width - 0.5 * width
    t7 = np.linspace(0.0, 1.0, 7, dtype=np.float32)
    # Clamp sin >= 0 so float32 rounding at t=1.0 never yields NaN in fractional power
    arch7 = np.power(np.maximum(0.0, np.sin(math.pi * t7)), 0.65).astype(np.float32)

    for r in range(rows):
        cy = 0.5 * height - (r + 0.5) * dy
        reverse_dir = (r % 2 == 1)
        pinzi_shift = (0.5 * dx) if (lattice == "pinzi" and (r % 2 == 1)) else 0.0
        motif_rad = motif_rad_base * float(row_scale[r])

        # 1. Ground tabby weft (travels opposite to pattern shuttle: return stroke)
        zs_g = np.where(((r + c_indices) % 2) == 0, -0.50 * crimp_z, 0.50 * crimp_z).astype(np.float32)
        ys_g = np.full(cols, cy - 0.14 * dy, dtype=np.float32)
        pts_g = np.column_stack([xs_full, ys_g, zs_g])
        if not reverse_dir:
            pts_g = pts_g[::-1]
        add_pick(pts_g, bg_lin, float(r), 0.0, float(rng.random()), ground_rad, 0.0, 1.0, 1.0)

        # 2. Supplementary colored brocade floats
        c = 0
        while c < cols:
            if not is_motif[r, c] or selvedge_mask[c]:
                c += 1
                continue
            start_c = c
            ref_col = grid_lin[r, c]
            ref_id = int(grid_idx[r, c]) if grid_idx is not None else -1

            if lattice == "pinzi":
                end_c = start_c
                c += 1
            else:
                while (c + 1 < cols and not selvedge_mask[c + 1] and is_motif[r, c + 1]):
                    if grid_idx is not None:
                        same = (int(grid_idx[r, c + 1]) == ref_id)
                    else:
                        same = (np.linalg.norm(grid_lin[r, c + 1] - ref_col) < 0.08)
                    if not same:
                        break
                    c += 1
                end_c = c
                c += 1

            run_col = grid_lin[r, start_c:end_c + 1].mean(axis=0)
            run_len = end_c - start_c + 1

            if run_len <= max_float or lattice == "pinzi":
                xa = xs_full[start_c] + pinzi_shift - 0.50 * dx
                xb = xs_full[end_c] + pinzi_shift + 0.50 * dx
                xs_p = np.linspace(xa, xb, 7, dtype=np.float32)
                ys_p = np.full(7, cy + 0.06 * dy, dtype=np.float32)
                arch_h = (1.30 + 0.45 * min(1.0, (run_len - 1) / 3.0)) * crimp_z
                zs_p = (-0.42 * crimp_z) + arch7 * arch_h
            else:
                tie_cols = []
                last_tie = start_c - 1
                for cc in range(start_c + 1, end_c):
                    if (cc - last_tie) > max_float or ((cc + r) % (max_float + 1) == 0 and (cc - last_tie) >= 2):
                        tie_cols.append(cc)
                        tie_mask[r, cc] = True
                        last_tie = cc

                pts_x, pts_z = [], []
                seg_bounds = [start_c] + tie_cols + [end_c]
                for si in range(len(seg_bounds) - 1):
                    sa = seg_bounds[si]
                    sb = seg_bounds[si + 1]
                    x0_s = xs_full[sa] - (0.50 * dx if si == 0 else 0.0)
                    x1_s = xs_full[sb] + (0.50 * dx if si == len(seg_bounds) - 2 else 0.0)
                    t_seg = np.linspace(0.0, 1.0, 6, dtype=np.float32)
                    if si > 0:
                        t_seg = t_seg[1:]
                    xs_seg = x0_s + (x1_s - x0_s) * t_seg
                    arch_seg = np.power(np.maximum(0.0, np.sin(math.pi * t_seg)), 0.65).astype(np.float32)
                    zs_seg = (-0.42 * crimp_z) + arch_seg * (1.65 * crimp_z)
                    pts_x.append(xs_seg)
                    pts_z.append(zs_seg)
                xs_p = np.concatenate(pts_x)
                ys_p = np.full(len(xs_p), cy + 0.06 * dy, dtype=np.float32)
                zs_p = np.concatenate(pts_z)

            x_min_f, x_max_f = float(xs_p[0]), float(xs_p[-1])
            u_left = max(0.0, min(1.0, (x_min_f + 0.5 * width) / width))
            u_right = max(0.0, min(1.0, (x_max_f + 0.5 * width) / width))
            if reverse_dir:
                pts_p = np.column_stack([xs_p, ys_p, zs_p])[::-1]
                u0, u1 = 1.0 - u_right, 1.0 - u_left
            else:
                pts_p = np.column_stack([xs_p, ys_p, zs_p])
                u0, u1 = u_left, u_right
            u1 = max(u0 + 0.005, u1)

            whip_sc = min(1.0, (x_max_f - x_min_f) / max(3.5 * dx, 1e-4))
            add_pick(pts_p, run_col, float(r), 1.0, float(rng.random()), motif_rad, u0, u1, whip_sc)

    mesh = bpy.data.meshes.new("LoomWeftsMesh")
    verts = np.vstack(verts_list)
    edges = np.vstack(edges_list)
    mesh.vertices.add(len(verts))
    mesh.vertices.foreach_set("co", verts.ravel())
    mesh.edges.add(len(edges))
    mesh.edges.foreach_set("vertices", edges.ravel())
    mesh.update()

    ca = mesh.attributes.new(name="thread_color", type="FLOAT_COLOR", domain="POINT")
    ca.data.foreach_set("color", np.vstack(col_list).ravel())

    for name, data in [
        ("row_index", np.concatenate(row_idx_list)),
        ("is_pattern", np.concatenate(is_pat_list)),
        ("strand_seed", np.concatenate(seed_list)),
        ("strand_radius", np.concatenate(rad_list)),
        ("x_start_u", np.concatenate(x_start_list)),
        ("x_end_u", np.concatenate(x_end_list)),
        ("whip_scale", np.concatenate(whip_scale_list)),
    ]:
        a = mesh.attributes.new(name=name, type="FLOAT", domain="POINT")
        a.data.foreach_set("value", data)

    obj = bpy.data.objects.new("LoomWefts", mesh)
    bpy.context.collection.objects.link(obj)
    print(f"[loom] Built {len(verts_list):,} horizontal weft & brocade picks ({len(verts):,} verts, {int(tie_mask.sum())} warp ties).")
    return obj, tie_mask


# ---------------------------------------------------------------------------
# 3. Materials: Seamless 3-Ply Helical Yarn + True Yarn-Tangent Anisotropy
# ---------------------------------------------------------------------------

def create_yarn_material_seamless():
    """Matte, spun cotton/ramie thread shader with longitudinal fibers and deep 3-ply crevices."""
    mat = bpy.data.materials.new(name="LiBrocadeYarnMat")
    ensure_use_nodes(mat)
    nt = mat.node_tree
    nt.nodes.clear()
    links = nt.links

    out = nt.nodes.new("ShaderNodeOutputMaterial")
    out.location = (1080, 0)

    bsdf = nt.nodes.new("ShaderNodeBsdfPrincipled")
    bsdf.location = (680, 0)
    set_input(bsdf, "Roughness", 0.92)
    set_input(bsdf, "Specular IOR Level", 0.06)
    set_input(bsdf, "Anisotropic", 0.0)
    set_input(bsdf, "Anisotropic Rotation", 0.0)
    if not set_input(bsdf, "Sheen Weight", 0.12):
        set_input(bsdf, "Sheen", 0.12)
    set_input(bsdf, "Sheen Roughness", 0.95)
    set_input(bsdf, "Sheen Tint", (0.94, 0.93, 0.90, 1.0))

    attr_col = nt.nodes.new("ShaderNodeAttribute")
    attr_col.attribute_name = "thread_color"
    attr_col.location = (-620, 320)

    attr_seed = nt.nodes.new("ShaderNodeAttribute")
    attr_seed.attribute_name = "strand_seed"
    attr_seed.location = (-620, 120)

    map_val = nt.nodes.new("ShaderNodeMapRange")
    map_val.inputs["From Min"].default_value = 0.0
    map_val.inputs["From Max"].default_value = 1.0
    map_val.inputs["To Min"].default_value = 0.92
    map_val.inputs["To Max"].default_value = 1.07
    map_val.location = (-360, 120)

    hsv = nt.nodes.new("ShaderNodeHueSaturation")
    hsv.inputs["Saturation"].default_value = 0.95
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

    # Tighter 3-ply helical twist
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

    # Longitudinally stretched spun-cotton micro-fibers (lower U freq, higher circumference freq)
    u_noise = nt.nodes.new("ShaderNodeMath")
    u_noise.operation = "MULTIPLY"
    u_noise.inputs[1].default_value = 28.0
    u_noise.location = (-720, -680)

    cx_sc = nt.nodes.new("ShaderNodeMath")
    cx_sc.operation = "MULTIPLY"
    cx_sc.inputs[1].default_value = 1.8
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
    sy_sc.inputs[1].default_value = 1.8
    sy_sc.location = (-520, -1000)

    comb_noise = nt.nodes.new("ShaderNodeCombineXYZ")
    comb_noise.location = (-320, -820)

    noise_fib = nt.nodes.new("ShaderNodeTexNoise")
    noise_fib.inputs["Scale"].default_value = 5.5
    noise_fib.inputs["Detail"].default_value = 8.0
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
    bump.inputs["Strength"].default_value = 0.34
    bump.inputs["Distance"].default_value = 0.0012
    bump.location = (520, -180)

    # Strictly matte cotton roughness [0.88, 0.98]
    rough_map = nt.nodes.new("ShaderNodeMapRange")
    rough_map.inputs["From Min"].default_value = 0.0
    rough_map.inputs["From Max"].default_value = 1.0
    rough_map.inputs["To Min"].default_value = 0.88
    rough_map.inputs["To Max"].default_value = 0.98
    rough_map.location = (400, 20)

    # Deeper inter-ply crevice darkening so twisted threads separate clearly
    ao_mix = nt.nodes.new("ShaderNodeMix")
    ao_mix.data_type = "RGBA"
    ao_mix.blend_type = "MULTIPLY"
    ao_mix.inputs["Factor"].default_value = 0.36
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

    links.new(noise_fib.outputs["Fac"], rough_map.inputs["Value"])
    links.new(rough_map.outputs["Result"], bsdf.inputs["Roughness"])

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
    set_input(bsdf, "Roughness", 0.34)
    set_input(bsdf, "Coat Weight", 0.25)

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
    ramp.color_ramp.elements[0].color = (0.14, 0.065, 0.025, 1.0)
    ramp.color_ramp.elements[1].position = 0.78
    ramp.color_ramp.elements[1].color = (0.36, 0.19, 0.085, 1.0)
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
# 4. Geometry Nodes: Smooth Catmull-Rom Sweep + Shedding + Shuttle-Synced Wefts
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


def make_gn_builders(nodes, links):
    def math_n(op, a=None, b=None, clamp=False, loc=(0, 0)):
        nd = nodes.new("ShaderNodeMath")
        nd.operation = op
        nd.use_clamp = clamp
        nd.location = loc
        if isinstance(a, (int, float)):
            nd.inputs[0].default_value = a
        elif a is not None:
            links.new(a, nd.inputs[0])
        if isinstance(b, (int, float)):
            nd.inputs[1].default_value = b
        elif b is not None:
            links.new(b, nd.inputs[1])
        return nd.outputs[0]

    def map_r(val, f0, f1, t0=0.0, t1=1.0, smooth=True, loc=(0, 0)):
        nd = nodes.new("ShaderNodeMapRange")
        nd.interpolation_type = "SMOOTHSTEP" if smooth else "LINEAR"
        nd.clamp = True
        nd.location = loc
        if isinstance(val, (int, float)):
            nd.inputs["Value"].default_value = val
        else:
            links.new(val, nd.inputs["Value"])
        nd.inputs["From Min"].default_value = f0
        nd.inputs["From Max"].default_value = f1
        nd.inputs["To Min"].default_value = t0
        nd.inputs["To Max"].default_value = t1
        return nd.outputs["Result"]

    def named_f(name, loc=(0, 0)):
        nd = nodes.new("GeometryNodeInputNamedAttribute")
        nd.data_type = "FLOAT"
        nd.inputs["Name"].default_value = name
        nd.location = loc
        return enabled_output(nd, "Attribute")

    return math_n, map_r, named_f


def attach_warp_shed_gn(warp_obj, controller, motif_img, material, rows, height,
                        shed_height=0.055, shed_depth=0.22, profile_res=6, spline_res=3):
    mod = warp_obj.modifiers.new(name="WarpShedDynamics", type="NODES")
    ng = bpy.data.node_groups.new("GN_WarpShedDynamics", "GeometryNodeTree")
    mod.node_group = ng
    ng.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    ng.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")

    nodes, links = ng.nodes, ng.links
    math_n, map_r, named_f = make_gn_builders(nodes, links)

    gin = nodes.new("NodeGroupInput")
    gin.location = (-1600, 200)
    gout = nodes.new("NodeGroupOutput")
    gout.location = (2000, 200)

    m2c = nodes.new("GeometryNodeMeshToCurve")
    m2c.location = (-1380, 200)
    links.new(gin.outputs["Geometry"], m2c.inputs["Mesh"])

    ctrl = nodes.new("GeometryNodeObjectInfo")
    ctrl.transform_space = "RELATIVE"
    ctrl.inputs["Object"].default_value = controller
    ctrl.location = (-1600, -180)
    sep_ctrl = nodes.new("ShaderNodeSeparateXYZ")
    sep_ctrl.location = (-1400, -180)
    links.new(ctrl.outputs["Location"], sep_ctrl.inputs["Vector"])
    row_pos = sep_ctrl.outputs["X"]
    shed_damp = sep_ctrl.outputs["Y"]
    finish_relax = sep_ctrl.outputs["Z"]

    active_row = math_n("FLOOR", row_pos, loc=(-1180, -120))
    phase = math_n("FRACT", row_pos, loc=(-1180, -260))

    still_weaving = math_n("LESS_THAN", active_row, float(rows) - 0.5, loc=(-960, -80))
    is_finished = math_n("SUBTRACT", 1.0, still_weaving, loc=(-760, -80))

    ep_up = map_r(phase, 0.00, 0.14, 0.0, 1.0, True, (-960, -220))
    ep_dn = math_n("SUBTRACT", 1.0, map_r(phase, 0.40, 0.54, 0.0, 1.0, True, (-960, -360)), loc=(-760, -360))
    e_pat = math_n("MULTIPLY",
                   math_n("MULTIPLY", math_n("MULTIPLY", ep_up, ep_dn, loc=(-580, -280)), still_weaving, loc=(-400, -260)),
                   shed_damp, loc=(-220, -260))

    et_up = map_r(phase, 0.56, 0.66, 0.0, 1.0, True, (-960, -520))
    et_dn = math_n("SUBTRACT", 1.0, map_r(phase, 0.84, 0.96, 0.0, 1.0, True, (-960, -660)), loc=(-760, -660))
    e_tab = math_n("MULTIPLY",
                   math_n("MULTIPLY", math_n("MULTIPLY", et_up, et_dn, loc=(-580, -580)), still_weaving, loc=(-400, -560)),
                   shed_damp, loc=(-220, -560))

    b_tab = map_r(phase, 0.82, 0.96, 0.0, 1.0, True, (-960, -780))
    woven_front = math_n("ADD", active_row, b_tab, loc=(-760, -780))

    attr_row = named_f("row_index", (-1380, -860))
    attr_col_u = named_f("col_u", (-1380, -1000))
    attr_parity = named_f("col_parity", (-1380, -1140))
    attr_woven_z = named_f("woven_z", (-1380, -1280))
    attr_fringe_dx = named_f("fringe_dx", (-1380, -1420))
    attr_rad = named_f("strand_radius", (-1380, -1560))
    attr_apron = named_f("is_apron", (-1380, -1700))

    del_apron_sel = math_n("MULTIPLY", attr_apron, is_finished, loc=(-560, 40))
    del_apron = nodes.new("GeometryNodeDeleteGeometry")
    del_apron.domain = "POINT"
    del_apron.location = (-340, 200)
    links.new(m2c.outputs["Curve"], del_apron.inputs["Geometry"])
    links.new(del_apron_sel, del_apron.inputs["Selection"])

    v_coord = math_n("DIVIDE", math_n("ADD", active_row, 0.5, loc=(-960, -900)), float(rows), clamp=True,
                     loc=(-760, -900))
    uv_comb = nodes.new("ShaderNodeCombineXYZ")
    uv_comb.location = (-560, -940)
    links.new(attr_col_u, uv_comb.inputs["X"])
    links.new(v_coord, uv_comb.inputs["Y"])

    img_tex = nodes.new("GeometryNodeImageTexture")
    img_tex.interpolation = "Closest"
    img_tex.extension = "EXTEND"
    img_tex.inputs["Image"].default_value = motif_img
    img_tex.location = (-360, -940)
    links.new(uv_comb.outputs["Vector"], img_tex.inputs["Vector"])

    sep_rgb = nodes.new("FunctionNodeSeparateColor")
    sep_rgb.location = (-140, -940)
    links.new(img_tex.outputs["Color"], sep_rgb.inputs["Color"])
    motif_val = sep_rgb.outputs["Red"]

    pat_dir = math_n("SUBTRACT", 1.0, math_n("MULTIPLY", motif_val, 2.0, loc=(40, -940)), loc=(220, -940))

    row_mod = math_n("MODULO", active_row, 2.0, loc=(-560, -1140))
    row_sign = math_n("SUBTRACT", 1.0, math_n("MULTIPLY", row_mod, 2.0, loc=(-360, -1140)), loc=(-180, -1140))
    tab_dir = math_n("MULTIPLY", attr_parity, row_sign, loc=(40, -1140))

    dy = height / rows
    fell_y = math_n("SUBTRACT", 0.5 * height, math_n("MULTIPLY", active_row, dy, loc=(-760, -1300)), loc=(-560, -1300))

    pos_nd = nodes.new("GeometryNodeInputPosition")
    pos_nd.location = (-760, -1480)
    sep_pos = nodes.new("ShaderNodeSeparateXYZ")
    sep_pos.location = (-560, -1480)
    links.new(pos_nd.outputs["Position"], sep_pos.inputs["Vector"])

    dist_below = math_n("SUBTRACT", fell_y, sep_pos.outputs["Y"], loc=(-360, -1400))
    tent_front = map_r(dist_below, 0.0, shed_depth, 0.0, 1.0, False, (-140, -1300))
    bottom_beam_y = -0.5 * height - height * 0.42
    tent_back = map_r(sep_pos.outputs["Y"], bottom_beam_y, bottom_beam_y + 0.55 * height, 0.0, 1.0, False,
                      (-140, -1480))
    tent = math_n("MULTIPLY", tent_front, tent_back, loc=(80, -1380))

    z_pat = math_n("MULTIPLY", math_n("MULTIPLY", e_pat, pat_dir, loc=(380, -700)), shed_height, loc=(540, -700))
    z_tab = math_n("MULTIPLY", math_n("MULTIPLY", e_tab, tab_dir, loc=(380, -920)), 0.42 * shed_height, loc=(540, -920))
    z_shed = math_n("MULTIPLY", tent, math_n("ADD", z_pat, z_tab, loc=(700, -800)), loc=(860, -800))

    delta_r = math_n("SUBTRACT", attr_row, woven_front, loc=(-360, -680))
    is_woven = math_n("SUBTRACT", 1.0, map_r(delta_r, -0.8, 0.0, 0.0, 1.0, True, (-140, -680)), loc=(80, -680))
    is_woven_or_done = math_n("MAXIMUM", is_woven, is_finished, loc=(240, -640))

    z_woven_part = math_n("MULTIPLY", is_woven_or_done, attr_woven_z, loc=(440, -520))
    z_unwoven_part = math_n("MULTIPLY", math_n("SUBTRACT", 1.0, is_woven_or_done, loc=(260, -580)), z_shed,
                            loc=(980, -680))
    z_total = math_n("ADD", z_woven_part, z_unwoven_part, loc=(1140, -580))

    x_fringe_off = math_n("MULTIPLY", attr_fringe_dx, finish_relax, loc=(1140, -420))

    comb_off = nodes.new("ShaderNodeCombineXYZ")
    comb_off.location = (1280, -540)
    links.new(x_fringe_off, comb_off.inputs["X"])
    links.new(z_total, comb_off.inputs["Z"])

    set_pos = nodes.new("GeometryNodeSetPosition")
    set_pos.location = (220, 200)
    links.new(del_apron.outputs["Geometry"], set_pos.inputs["Geometry"])
    links.new(comb_off.outputs["Vector"], set_pos.inputs["Offset"])

    mesh_out = add_yarn_sweep_stage(
        nodes, links, set_pos.outputs["Geometry"], attr_rad, material,
        profile_res=profile_res, spline_res=spline_res, x_start=600,
    )
    links.new(mesh_out, gout.inputs["Geometry"])


def attach_weft_beatup_gn(weft_obj, controller, material, shed_depth=0.22, profile_res=6, spline_res=3):
    mod = weft_obj.modifiers.new(name="WeftShuttleBeatUp", type="NODES")
    ng = bpy.data.node_groups.new("GN_WeftShuttleBeatUp", "GeometryNodeTree")
    mod.node_group = ng
    ng.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    ng.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")

    nodes, links = ng.nodes, ng.links
    math_n, map_r, named_f = make_gn_builders(nodes, links)

    gin = nodes.new("NodeGroupInput")
    gin.location = (-1600, 200)
    gout = nodes.new("NodeGroupOutput")
    gout.location = (2000, 200)

    m2c = nodes.new("GeometryNodeMeshToCurve")
    m2c.location = (-1380, 200)
    links.new(gin.outputs["Geometry"], m2c.inputs["Mesh"])

    ctrl = nodes.new("GeometryNodeObjectInfo")
    ctrl.transform_space = "RELATIVE"
    ctrl.inputs["Object"].default_value = controller
    ctrl.location = (-1600, -180)
    sep_ctrl = nodes.new("ShaderNodeSeparateXYZ")
    sep_ctrl.location = (-1400, -180)
    links.new(ctrl.outputs["Location"], sep_ctrl.inputs["Vector"])
    row_pos = sep_ctrl.outputs["X"]

    active_row = math_n("FLOOR", row_pos, loc=(-1180, -120))
    phase = math_n("FRACT", row_pos, loc=(-1180, -260))

    attr_row = named_f("row_index", (-1380, -520))
    attr_is_pat = named_f("is_pattern", (-1380, -660))
    attr_rad = named_f("strand_radius", (-1380, -800))
    attr_u0 = named_f("x_start_u", (-1380, -940))
    attr_u1 = named_f("x_end_u", (-1380, -1080))
    attr_whip_sc = named_f("whip_scale", (-1380, -1220))

    s_pat = map_r(phase, 0.14, 0.38, 0.0, 1.0, False, (-960, -240))
    b_pat = map_r(phase, 0.38, 0.54, 0.0, 1.0, True, (-960, -380))
    s_tab = map_r(phase, 0.64, 0.82, 0.0, 1.0, False, (-960, -540))
    b_tab = map_r(phase, 0.82, 0.96, 0.0, 1.0, True, (-960, -680))

    inv_pat = math_n("SUBTRACT", 1.0, attr_is_pat, loc=(-760, -640))
    s_shuttle = math_n("ADD", math_n("MULTIPLY", s_pat, attr_is_pat, loc=(-560, -260)),
                       math_n("MULTIPLY", s_tab, inv_pat, loc=(-560, -540)), loc=(-360, -380))
    b_active = math_n("ADD", math_n("MULTIPLY", b_pat, attr_is_pat, loc=(-560, -400)),
                      math_n("MULTIPLY", b_tab, inv_pat, loc=(-560, -680)), loc=(-360, -520))

    u_span = math_n("MAXIMUM", math_n("SUBTRACT", attr_u1, attr_u0, loc=(-760, -1000)), 0.005, loc=(-560, -1000))
    s_local = math_n("DIVIDE", math_n("SUBTRACT", s_shuttle, attr_u0, loc=(-560, -880)), u_span, clamp=True,
                     loc=(-360, -940))

    is_future = math_n("GREATER_THAN", attr_row, math_n("ADD", active_row, 0.5, loc=(-960, -840)), loc=(-760, -840))
    is_past = math_n("LESS_THAN", attr_row, math_n("SUBTRACT", active_row, 0.5, loc=(-960, -980)), loc=(-760, -980))

    trim_raw = math_n("MAXIMUM", is_past, math_n("MULTIPLY", math_n("SUBTRACT", 1.0, is_future, loc=(-560, -780)),
                                                 s_local, loc=(-360, -780)), loc=(-160, -840))

    should_del = math_n("LESS_THAN", trim_raw, 0.004, loc=(40, -840))
    del_geo = nodes.new("GeometryNodeDeleteGeometry")
    try:
        del_geo.domain = "CURVE"
    except TypeError:
        del_geo.domain = "POINT"
    del_geo.location = (-860, 200)
    links.new(m2c.outputs["Curve"], del_geo.inputs["Geometry"])
    links.new(should_del, del_geo.inputs["Selection"])

    trim = nodes.new("GeometryNodeTrimCurve")
    trim.mode = "FACTOR"
    trim.location = (-560, 200)
    links.new(del_geo.outputs["Geometry"], trim.inputs["Curve"])
    links.new(trim_raw, trim.inputs["End"])

    not_past = math_n("SUBTRACT", 1.0, is_past, loc=(-160, -980))
    unbeaten = math_n("MULTIPLY", not_past, math_n("SUBTRACT", 1.0, b_active, loc=(-160, -520)), loc=(80, -600))

    sp = nodes.new("GeometryNodeSplineParameter")
    sp.location = (-160, -1140)
    t_fac = sp.outputs["Factor"]
    arch_t = math_n("MULTIPLY", math_n("MULTIPLY", t_fac, math_n("SUBTRACT", 1.0, t_fac, loc=(40, -1140)),
                                       loc=(200, -1140)), 4.0, loc=(360, -1140))

    y_rest_dist = math_n("ADD", 0.56 * shed_depth, math_n("MULTIPLY", attr_is_pat, 0.14 * shed_depth, loc=(80, -720)),
                         loc=(260, -720))
    y_off = math_n("MULTIPLY", math_n("MULTIPLY", unbeaten, y_rest_dist, loc=(440, -660)), -1.0, loc=(600, -660))

    whip_base = math_n("ADD", 0.003, math_n("MULTIPLY", attr_is_pat, 0.005, loc=(120, -960)), loc=(280, -960))
    whip_env = math_n("MULTIPLY", math_n("MULTIPLY", unbeaten, whip_base, loc=(440, -960)), attr_whip_sc, loc=(600, -960))
    z_off = math_n("MULTIPLY", whip_env, arch_t, loc=(780, -960))

    comb_off = nodes.new("ShaderNodeCombineXYZ")
    comb_off.location = (940, -760)
    links.new(y_off, comb_off.inputs["Y"])
    links.new(z_off, comb_off.inputs["Z"])

    set_pos = nodes.new("GeometryNodeSetPosition")
    set_pos.location = (180, 200)
    links.new(trim.outputs["Curve"], set_pos.inputs["Geometry"])
    links.new(comb_off.outputs["Vector"], set_pos.inputs["Offset"])

    mesh_out = add_yarn_sweep_stage(
        nodes, links, set_pos.outputs["Geometry"], attr_rad, material,
        profile_res=profile_res, spline_res=spline_res, x_start=600,
    )
    links.new(mesh_out, gout.inputs["Geometry"])


# ---------------------------------------------------------------------------
# 5. Smooth Pacing & Collision-Free BMesh Sword Batten & Bamboo Shuttle
# ---------------------------------------------------------------------------

def compute_start_row(rows, mode, start_row_frac, macro_rows):
    if mode == "full-growth":
        return 0.0
    if mode == "macro-pick":
        r0 = max(2.0, min(float(rows - macro_rows - 2), start_row_frac * rows))
        return float(math.floor(r0))
    r0 = max(4.0, min(float(rows - 16), start_row_frac * rows))
    return float(math.floor(r0))


def row_pos_at_frame(frame, total_frames, rows, mode, start_row_frac, macro_rows):
    u = max(0.0, min(1.0, (frame - 1.0) / max(1.0, total_frames - 1.0)))
    if mode == "full-growth":
        return min(1.0, u / 0.88) * rows
    if mode == "macro-pick":
        r0 = compute_start_row(rows, mode, start_row_frac, macro_rows)
        return r0 + min(1.0, u / 0.92) * macro_rows
    r0 = compute_start_row(rows, mode, start_row_frac, macro_rows)
    r_mid = min(float(rows - 4), r0 + 10.0)
    if u < 0.54:
        return r0 + (u / 0.54) * (r_mid - r0)
    if u < 0.84:
        t = (u - 0.54) / 0.30
        t_ease = t * t * (3.0 - 2.0 * t)
        return r_mid + t_ease * (rows - r_mid)
    return float(rows)


def controller_state_at_frame(frame, total_frames, rows, mode, start_row_frac, macro_rows):
    rp = row_pos_at_frame(frame, total_frames, rows, mode, start_row_frac, macro_rows)
    rp_prev = row_pos_at_frame(max(1, frame - 1), total_frames, rows, mode, start_row_frac, macro_rows)
    rp_next = row_pos_at_frame(min(total_frames, frame + 1), total_frames, rows, mode, start_row_frac, macro_rows)
    speed = 0.5 * (rp_next - rp_prev)
    shed_damp = 1.0 - 0.94 * smoothstep_py(0.15, 0.55, speed)

    finish_relax = 0.0
    if rp >= rows - 1e-4:
        u = (frame - 1.0) / max(1.0, total_frames - 1.0)
        u_done = 0.88 if mode == "full-growth" else 0.84
        finish_relax = smoothstep_py(u_done, min(1.0, u_done + 0.08), u)
    return rp, shed_damp, finish_relax


def create_loom_tools(width, height, rows, shed_depth, total_frames, mode, start_row_frac, macro_rows, wood_mat):
    dy = height / rows

    batten_mesh = bpy.data.meshes.new("SwordBattenMesh")
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    for v in bm.verts:
        v.co.x *= width * 1.36
        v.co.y *= 0.038
        v.co.z *= 0.008
    bm.to_mesh(batten_mesh)
    bm.free()
    for p in batten_mesh.polygons:
        p.use_smooth = True
    batten = bpy.data.objects.new("SwordBatten", batten_mesh)
    bpy.context.collection.objects.link(batten)
    bev = batten.modifiers.new("Bevel", "BEVEL")
    bev.width = 0.0025
    bev.segments = 3
    batten.data.materials.append(wood_mat)

    shuttle_len = width * 0.54
    shuttle_mesh = bpy.data.meshes.new("WeftShuttleMesh")
    bm = bmesh.new()
    bmesh.ops.create_cone(
        bm, cap_ends=True, cap_tris=False, segments=16,
        radius1=0.0042, radius2=0.0042, depth=shuttle_len,
    )
    bmesh.ops.rotate(
        bm, verts=bm.verts, cent=(0, 0, 0),
        matrix=Vector((0, 0, 1)).rotation_difference(Vector((1, 0, 0))).to_matrix(),
    )
    bm.to_mesh(shuttle_mesh)
    bm.free()
    for p in shuttle_mesh.polygons:
        p.use_smooth = True
    shuttle = bpy.data.objects.new("WeftShuttleRod", shuttle_mesh)
    bpy.context.collection.objects.link(shuttle)
    shuttle.data.materials.append(wood_mat)

    park_x = 0.50 * width + 0.50 * shuttle_len + 0.12 * width
    last_active_batten_y = -0.5 * height - 0.025
    last_active_shuttle_x = park_x
    last_active_shuttle_y = -0.5 * height - 0.65 * shed_depth

    for f in range(1, total_frames + 1):
        rp, shed_damp, finish_relax = controller_state_at_frame(
            f, total_frames, rows, mode, start_row_frac, macro_rows
        )
        ar = math.floor(rp)
        ph = rp - ar
        fell_y = 0.5 * height - min(ar, rows) * dy

        if ar >= rows:
            b_y = last_active_batten_y + finish_relax * (-0.95)
            b_tilt = 0.06 * (1.0 - finish_relax)
            s_dir = 1.0 if last_active_shuttle_x >= 0.0 else -1.0
            s_x = last_active_shuttle_x + finish_relax * (s_dir * width * 0.90)
            s_y = last_active_shuttle_y + finish_relax * (-0.95)
            batten.location = (0.0, b_y, 0.002)
            batten.rotation_euler = (b_tilt, 0.0, 0.0)
            shuttle.location = (s_x, s_y, 0.001)
        else:
            if ph < 0.14:
                k = smoothstep_py(0.00, 0.14, ph)
                retract_dist = k * (0.86 * shed_depth)
                tilt = 0.06 + k * 0.50
            elif ph < 0.38:
                retract_dist = 0.86 * shed_depth
                tilt = 0.56
            elif ph < 0.54:
                k = smoothstep_py(0.38, 0.54, ph)
                retract_dist = (1.0 - k) * (0.86 * shed_depth)
                tilt = 0.56 - k * 0.48
            elif ph < 0.64:
                k = smoothstep_py(0.54, 0.64, ph)
                retract_dist = k * (0.68 * shed_depth)
                tilt = 0.08 + k * 0.24
            elif ph < 0.82:
                retract_dist = 0.68 * shed_depth
                tilt = 0.32
            elif ph < 0.96:
                k = smoothstep_py(0.82, 0.96, ph)
                retract_dist = (1.0 - k) * (0.68 * shed_depth)
                tilt = 0.32 - k * 0.26
            else:
                retract_dist = 0.0
                tilt = 0.06

            b_y = fell_y - retract_dist * shed_damp - 0.024
            batten.location = (0.0, b_y, 0.002)
            batten.rotation_euler = (tilt * shed_damp + 0.06 * (1.0 - shed_damp), 0.0, 0.0)

            fwd_dir = -1.0 if (ar % 2 == 1) else 1.0
            if ph < 0.54:
                s_p = smoothstep_py(0.14, 0.38, ph)
                sx = fwd_dir * (-park_x + s_p * 2.0 * park_x)
                sy = fell_y - 0.64 * shed_depth
            else:
                s_t = smoothstep_py(0.64, 0.82, ph)
                sx = fwd_dir * (park_x - s_t * 2.0 * park_x)
                sy = fell_y - 0.50 * shed_depth

            if shed_damp < 0.45:
                s_hide = 1.0 - smoothstep_py(0.28, 0.45, shed_damp)
                sx = sx * (1.0 - s_hide) + (fwd_dir * park_x) * s_hide

            shuttle.location = (sx, sy, 0.001)
            last_active_batten_y = b_y
            last_active_shuttle_x = sx
            last_active_shuttle_y = sy

        batten.keyframe_insert("location", frame=f)
        batten.keyframe_insert("rotation_euler", frame=f)
        shuttle.keyframe_insert("location", frame=f)

    for obj in (batten, shuttle):
        set_keyframe_interpolation(obj, "LINEAR")

    return batten, shuttle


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


def setup_scene_and_camera(args, width, height, rows):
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
    scene.render.resolution_percentage = 100

    world = bpy.data.worlds.new("LoomStudioWorld")
    scene.world = world
    ensure_use_nodes(world)
    bg = world.node_tree.nodes.get("Background")
    if bg:
        bg.inputs["Color"].default_value = (0.018, 0.017, 0.016, 1.0)
        bg.inputs["Strength"].default_value = 0.35

    controller = bpy.data.objects.new("Loom_Controller", None)
    controller.empty_display_type = "PLAIN_AXES"
    controller.empty_display_size = 0.1
    bpy.context.collection.objects.link(controller)

    for f in range(1, args.frames + 1):
        rp, shed_damp, finish_relax = controller_state_at_frame(
            f, args.frames, rows, args.mode, args.start_row_frac, args.macro_rows
        )
        controller.location = (rp, shed_damp, finish_relax)
        controller.keyframe_insert("location", frame=f)

    set_keyframe_interpolation(controller, "LINEAR")

    def add_area(name, loc, target, energy, size, color):
        ld = bpy.data.lights.new(name=name, type="AREA")
        ld.energy = energy
        ld.size = size
        ld.color = color
        lo = bpy.data.objects.new(name, ld)
        lo.location = loc
        lo.rotation_euler = (Vector(target) - Vector(loc)).to_track_quat("-Z", "Y").to_euler()
        bpy.context.collection.objects.link(lo)

    add_area("Key_Raking_Left", (-2.2, 1.4, 1.05), (0.0, 0.0, 0.0), 210.0, 1.1, (1.0, 0.96, 0.91))
    add_area("Fill_Soft_Right", (2.1, -1.6, 1.85), (0.0, 0.0, 0.0), 60.0, 2.2, (0.86, 0.94, 1.0))
    add_area("Rim_Shed_Glance", (0.8, 2.3, 0.65), (0.0, -0.1, 0.03), 135.0, 0.85, (1.0, 0.93, 0.84))

    cam_data = bpy.data.cameras.new("LoomCamera")
    cam_data.lens = 68.0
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
    dy = height / rows
    r0 = compute_start_row(rows, args.mode, args.start_row_frac, args.macro_rows)
    start_fell_y = 0.5 * height - r0 * dy

    if args.mode == "macro-pick":
        end_fell_y = 0.5 * height - (r0 + args.macro_rows) * dy
        target.location = (0.0, start_fell_y - 0.05, 0.0)
        target.keyframe_insert("location", frame=1)
        target.location = (0.0, end_fell_y - 0.05, 0.0)
        target.keyframe_insert("location", frame=args.frames)

        cam_obj.location = (0.18, start_fell_y - 0.85, 0.92)
        cam_obj.keyframe_insert("location", frame=1)
        cam_obj.location = (-0.12, end_fell_y - 0.88, 0.95)
        cam_obj.keyframe_insert("location", frame=args.frames)
    elif args.mode == "hero-showcase":
        f_mid = max(2, int(round(args.frames * 0.54)))
        f_hold = max(f_mid + 1, int(round(args.frames * 0.90)))
        r_mid = min(float(rows - 4), r0 + 10.0)
        mid_fell_y = 0.5 * height - r_mid * dy

        target.location = (0.0, start_fell_y - 0.07, 0.0)
        target.keyframe_insert("location", frame=1)
        target.location = (0.0, mid_fell_y - 0.07, 0.0)
        target.keyframe_insert("location", frame=f_mid)
        target.location = (0.0, 0.0, 0.0)
        target.keyframe_insert("location", frame=f_hold)
        target.location = (0.0, 0.0, 0.0)
        target.keyframe_insert("location", frame=args.frames)

        cam_obj.location = (0.20, start_fell_y - 0.98, 1.02)
        cam_obj.keyframe_insert("location", frame=1)
        cam_obj.location = (-0.16, mid_fell_y - 1.12, 1.18)
        cam_obj.keyframe_insert("location", frame=f_mid)
        cam_obj.location = (0.0, -0.10, dist)
        cam_obj.keyframe_insert("location", frame=f_hold)
        cam_obj.location = (0.0, -0.04, dist)
        cam_obj.keyframe_insert("location", frame=args.frames)
    else:
        target.location = (0.0, 0.35 * height, 0.0)
        target.keyframe_insert("location", frame=1)
        target.location = (0.0, 0.0, 0.0)
        target.keyframe_insert("location", frame=args.frames)

        cam_obj.location = (0.22, -0.40 * height, dist * 0.62)
        cam_obj.keyframe_insert("location", frame=1)
        cam_obj.location = (0.0, -0.06, dist)
        cam_obj.keyframe_insert("location", frame=args.frames)

    for obj in (cam_obj, target):
        set_keyframe_interpolation(obj, "BEZIER")

    configure_cycles_gpu(scene)
    scene.cycles.samples = samples
    scene.cycles.use_denoising = True
    scene.cycles.max_bounces = 6
    scene.cycles.diffuse_bounces = 3
    scene.cycles.glossy_bounces = 3

    scene.render.use_motion_blur = mb
    scene.render.motion_blur_shutter = 0.38
    if hasattr(scene.render.image_settings, "media_type"):
        scene.render.image_settings.media_type = "IMAGE"
    scene.render.image_settings.file_format = "PNG"

    try:
        scene.view_settings.view_transform = "AgX"
        scene.view_settings.look = "AgX - Medium High Contrast"
    except Exception:
        scene.view_settings.view_transform = "Filmic"

    return controller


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

    rows, _ = is_motif.shape
    height = 1.60
    width = height * aspect

    motif_img = create_packed_motif_image(is_motif)
    yarn_mat = create_yarn_material_seamless()
    wood_mat = create_hardwood_material()

    controller = setup_scene_and_camera(args, width, height, rows)

    weft_obj, tie_mask = build_weft_picks_mesh(
        grid_lin, bg_lin, is_motif, selvedge_mask, width, height,
        lattice=lattice, row_scale=row_scale, grid_idx=grid_idx, max_float=args.max_float,
    )
    warp_obj = build_continuous_warp_mesh(warp_lin, is_motif, selvedge_mask, tie_mask, width, height)

    attach_warp_shed_gn(
        warp_obj, controller, motif_img, yarn_mat, rows, height,
        shed_height=args.shed_height, shed_depth=args.shed_depth,
        profile_res=profile_res, spline_res=spline_res,
    )
    attach_weft_beatup_gn(
        weft_obj, controller, yarn_mat,
        shed_depth=args.shed_depth, profile_res=profile_res, spline_res=spline_res,
    )

    if not args.no_loom_tools:
        create_loom_tools(
            width, height, rows, args.shed_depth, args.frames,
            args.mode, args.start_row_frac, args.macro_rows, wood_mat,
        )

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
