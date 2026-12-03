"""
setup_blender_scene.py: Build a ready-to-render LuxCoreRender scene from caustic_forge.py output.

Examples:
  blender --background --python-exit-code 1 --python setup_blender_scene.py -- \
      build/li_diamond_scene.json --tri-led --bloom --kinetic --res 1024 --halt-time 12
"""

import argparse
import json
import math
import sys
from pathlib import Path

import addon_utils
import bpy


def parse_args():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    ap = argparse.ArgumentParser()
    ap.add_argument("manifest", help="Path to *_scene.json produced by caustic_forge.py")
    ap.add_argument("--color", action="store_true", help="Attach OTM ColorFilter architectural glass plane")
    ap.add_argument("--tri-led", action="store_true", help="Use 3 micro-offset tinted Spot LEDs for subtle multicolour caustics")
    ap.add_argument("--led-offset-mm", type=float, default=1.5, help="Tri-LED cluster radius in mm (0.8-2.0 mm sweet spot)")
    ap.add_argument("--gain", type=float, default=1.6, help="Normalized light gain (auto-scaled by motif coverage)")
    ap.add_argument("--exposure", type=float, default=0.0, help="Fine brightness trim in camera stops (-1.0 = half, +1.0 = 2x)")
    ap.add_argument("--bloom", action="store_true", help="Add subtle optical bloom glow to caustic peaks")
    ap.add_argument("--split-angle", type=float, default=0.8, help="Edge Split angle in degrees (0.8 keeps sparse C0 creases sharp)")
    ap.add_argument("--flat", action="store_true", help="Use raw flat STL face normals (maximum crease sharpness on HQ meshes)")
    ap.add_argument("--dispersion", type=float, default=0.0, help="PMMA dispersion (0.0044 for spectral white-light)")
    ap.add_argument("--kinetic", action="store_true", help="Add -50 -> 0 -> 0 -> +50 deg Y-rotation turntable keyframes")
    ap.add_argument("--halt-time", type=int, default=30, help="LuxCore halt time in seconds per frame")
    ap.add_argument("--res", type=int, default=1024, help="Square render resolution in pixels")
    ap.add_argument("--res-x", type=int, default=None, help="Output width in pixels (overrides --res)")
    ap.add_argument("--res-y", type=int, default=None, help="Output height in pixels (overrides --res)")
    ap.add_argument("--spin-360", action="store_true", help="Seamless linear 0 -> 360 deg Y-axis turntable loop")
    ap.add_argument("--frames", type=int, default=240, help="Frame count for --spin-360 (240 = 8s at 30fps)")

    ap.add_argument("--denoise", action="store_true", help="Enable LuxCore OIDN denoiser for fast animation frames")
    ap.add_argument("--device", choices=["CPU", "OCL"], default="CPU", help="LuxCore compute device (CPU or OCL)")
    ap.add_argument("--no-overwrite", action="store_true", help="Skip already-rendered PNG frames when resuming")
    ap.add_argument("--render", action="store_true", help="Render single still immediately after saving .blend")
    return ap.parse_args(argv)


def clear_scene():
    """Remove default objects/data while keeping installed add-ons & extensions loaded."""
    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj, do_unlink=True)
    for collection in (
        bpy.data.meshes,
        bpy.data.lights,
        bpy.data.cameras,
        bpy.data.materials,
        bpy.data.node_groups,
        bpy.data.images,
    ):
        for block in list(collection):
            if block.users == 0:
                collection.remove(block)


def ensure_luxcore_enabled():
    """Ensure BlendLuxCore is both registered and present in preferences.addons."""
    addons = bpy.context.preferences.addons
    if not any("luxcore" in k.lower() for k in addons.keys()):
        for mod in addon_utils.modules():
            if "luxcore" in mod.__name__.lower():
                addon_utils.enable(mod.__name__, default_set=True, persistent=True)
                break
    bpy.context.scene.render.engine = "LUXCORE"


def make_luxcore_glass(
    name: str,
    ior: float,
    dispersion: float = 0.0,
    architectural: bool = False,
    refl_black: bool = False,
    image_path: str | None = None,
):
    mat = bpy.data.materials.new(name=name)
    tree = bpy.data.node_groups.new(name=f"{name}_Nodes", type="luxcore_material_nodes")
    mat.luxcore.node_tree = tree
    mat.luxcore.use_cycles_nodes = False

    out_node = tree.nodes.new("LuxCoreNodeMatOutput")
    out_node.location = (300, 0)

    glass = tree.nodes.new("LuxCoreNodeMatGlass")
    glass.location = (0, 0)
    glass.inputs["Transmission Color"].default_value = (1.0, 1.0, 1.0)
    glass.inputs["Reflection Color"].default_value = (0.0, 0.0, 0.0) if refl_black else (1.0, 1.0, 1.0)
    glass.inputs["IOR"].default_value = ior
    if "Dispersion" in glass.inputs:
        glass.inputs["Dispersion"].default_value = dispersion
    if hasattr(glass, "architectural"):
        glass.architectural = architectural
    if hasattr(glass, "rough"):
        glass.rough = False

    if image_path:
        tex = tree.nodes.new("LuxCoreNodeTexImagemap")
        tex.location = (-320, 0)
        tex.image = bpy.data.images.load(image_path, check_existing=True)
        tree.links.new(tex.outputs["Color"], glass.inputs["Transmission Color"])

    tree.links.new(glass.outputs["Material"], out_node.inputs["Material"])
    return mat


def make_luxcore_matte(name: str, color=(0.85, 0.85, 0.85)):
    mat = bpy.data.materials.new(name=name)
    tree = bpy.data.node_groups.new(name=f"{name}_Nodes", type="luxcore_material_nodes")
    mat.luxcore.node_tree = tree
    mat.luxcore.use_cycles_nodes = False

    out_node = tree.nodes.new("LuxCoreNodeMatOutput")
    matte = tree.nodes.new("LuxCoreNodeMatMatte")
    matte.inputs["Diffuse Color"].default_value = color
    tree.links.new(matte.outputs["Material"], out_node.inputs["Material"])
    return mat


def parent_keep_transform(child_obj, parent_obj):
    """Parent child_obj to parent_obj while preserving its exact world coordinates."""
    bpy.context.view_layer.update()
    child_obj.parent = parent_obj
    child_obj.matrix_parent_inverse = parent_obj.matrix_world.inverted()


def add_aperture_baffle(inner_dia_m: float, outer_dia_m: float, parent_obj):
    """Add a thin matte-black optical baffle ring 1 mm below Z=0 to block rim spill."""
    n_seg = 128
    r_in, r_out = 0.5 * inner_dia_m, 0.5 * outer_dia_m
    verts, faces = [], []
    for i in range(n_seg):
        th = 2.0 * math.pi * i / n_seg
        verts.append((r_in * math.cos(th), r_in * math.sin(th), -0.001))
        verts.append((r_out * math.cos(th), r_out * math.sin(th), -0.001))
    for i in range(n_seg):
        i0, i1 = 2 * i, 2 * i + 1
        i2, i3 = 2 * ((i + 1) % n_seg), 2 * ((i + 1) % n_seg) + 1
        faces.append((i0, i1, i3, i2))

    mesh = bpy.data.meshes.new("ApertureBaffleMesh")
    mesh.from_pydata(verts, [], faces)
    baffle = bpy.data.objects.new("Aperture_Baffle", mesh)
    bpy.context.scene.collection.objects.link(baffle)
    baffle.data.materials.append(make_luxcore_matte("Black_Baffle_Mat", color=(0.0, 0.0, 0.0)))
    parent_keep_transform(baffle, parent_obj)
    return baffle


def configure_luxcore_spot(sp, rgb, gain_val: float, exposure_val: float):
    """Set Spot light colour, gain, and exposure using LuxCore's native properties."""
    sp.data.color = rgb
    if not hasattr(sp.data, "luxcore"):
        return
    lc = sp.data.luxcore
    lc.use_cycles_settings = False
    if hasattr(lc, "color_mode"):
        items = [it.identifier for it in lc.bl_rna.properties["color_mode"].enum_items]
        for cand in items:
            if cand.lower() == "rgb":
                lc.color_mode = cand
                break

    color_props_set = []
    for prop in lc.bl_rna.properties:
        if prop.type == "FLOAT" and prop.array_length == 3 and prop.subtype == "COLOR":
            setattr(lc, prop.identifier, rgb)
            color_props_set.append(prop.identifier)

    lc.gain = gain_val
    if hasattr(lc, "exposure"):
        lc.exposure = exposure_val
    print(f"  [Light] {sp.name}: gain={gain_val:.3f}, exp={exposure_val:+.2f}, {color_props_set}={rgb}")


def main():
    args = parse_args()
    meta_path = Path(args.manifest).resolve()
    meta = json.loads(meta_path.read_text())
    out_dir = meta_path.parent
    stem = meta["stem"]

    clear_scene()
    ensure_luxcore_enabled()
    scene = bpy.context.scene

    # 1. Configure LuxCoreRender + Light Tracing + Denoiser + Darkroom World
    cfg = scene.luxcore.config
    cfg.engine = "PATH"
    if hasattr(cfg, "device"):
        cfg.device = args.device
    if hasattr(cfg, "sampler"):
        cfg.sampler = "SOBOL"  # Flicker-free for kinetic animations
    if hasattr(cfg.path, "depth_total"):
        cfg.path.depth_total = 12
    if hasattr(cfg.path, "depth_specular"):
        cfg.path.depth_specular = 12
    if hasattr(cfg.path, "hybridbackforward_enable"):
        cfg.path.hybridbackforward_enable = True
    if hasattr(cfg.path, "hybridbackforward_lightpartition"):
        prop = cfg.path.bl_rna.properties["hybridbackforward_lightpartition"]
        cfg.path.hybridbackforward_lightpartition = 50.0 if prop.hard_max > 1.5 else 0.5
    if hasattr(cfg.path, "use_clamping"):
        cfg.path.use_clamping = False

    scene.luxcore.halt.enable = True
    scene.luxcore.halt.use_time = True
    scene.luxcore.halt.time = args.halt_time

    if args.denoise and hasattr(scene.luxcore, "denoiser"):
        scene.luxcore.denoiser.enabled = True
        if hasattr(scene.luxcore.denoiser, "type"):
            scene.luxcore.denoiser.type = "OIDN"

    res_x = args.res_x or args.res
    res_y = args.res_y or args.res
    scene.render.resolution_x = res_x
    scene.render.resolution_y = res_y

    scene.render.fps = 30
    scene.render.image_settings.file_format = "PNG"
    scene.render.use_overwrite = not args.no_overwrite
    scene.render.use_placeholder = False

    world = bpy.data.worlds.new("DarkroomWorld")
    scene.world = world
    if hasattr(world, "luxcore"):
        world.luxcore.light = "none"

    # 2. Import STL (mm -> m) + Shading + Center Pivot Origin
    if hasattr(bpy.ops.wm, "stl_import"):
        bpy.ops.wm.stl_import(filepath=meta["stl_path"], global_scale=0.001)
    else:
        bpy.ops.import_mesh.stl(filepath=meta["stl_path"], global_scale=0.001)

    disc = bpy.context.active_object
    disc.name = f"{stem}_PMMA_Disc"
    if not args.flat:
        bpy.ops.object.shade_smooth()
        mod = disc.modifiers.new(name="EdgeSplitCreases", type="EDGE_SPLIT")
        mod.use_edge_angle = True
        mod.split_angle = math.radians(args.split_angle)
    disc.data.materials.append(make_luxcore_glass("Cast_PMMA", meta["ior"], dispersion=args.dispersion))

    # Center origin before parenting filter/baffle so rotation pivots cleanly without shifting children
    bpy.ops.object.origin_set(type="ORIGIN_GEOMETRY", center="BOUNDS")

    # 3. Attach OTM Color Filter (if --color) OR Black Aperture Baffle Ring (if clear PMMA)
    if args.color:
        od_m = meta["outer_dia_mm"] * 0.001
        bpy.ops.mesh.primitive_plane_add(size=od_m, location=(0.0, 0.0, -0.001))
        filt = bpy.context.active_object
        filt.name = "OTM_ColorFilter"
        filt.data.materials.append(
            make_luxcore_glass(
                "OTM_Filter_Mat",
                ior=1.0,
                architectural=True,
                refl_black=True,
                image_path=meta["colormask_path"],
            )
        )
        parent_keep_transform(filt, disc)
    else:
        add_aperture_baffle(
            inner_dia_m=(meta["clear_ap_mm"] - 0.5) * 0.001,
            outer_dia_m=(meta["outer_dia_mm"] + 20.0) * 0.001,
            parent_obj=disc,
        )

    # 4. Exact-cone Spot Light OR Micro-Offset Tri-LED Cluster aimed upward (+Z)
    src_z = -meta["source_mm"] * 0.001
    # Conservation of flux: sparse motifs concentrate the same beam into fewer mm^2
    cov_pct = float(meta.get("active_coverage_pct", 35.0))
    cov_scale = max(0.15, min(1.5, cov_pct / 35.0))
    total_gain = args.gain * cov_scale * (2.5 if args.color else 1.0)
    print(f"  [Flux Norm] active_coverage={cov_pct:.1f}% -> gain_scale={cov_scale:.2f}, total_gain={total_gain:.3f}")

    cone_rad = math.radians(meta["spot_cone_deg"])

    if args.tri_led:
        # Three hues summing to balanced warm white on overlap with crisp colour fringes on edges
        r_off = args.led_offset_mm * 0.001
        tri_specs = [
            ("LED_WarmRose", 0.0, (1.00, 0.45, 0.40)),
            ("LED_SoftGold", 120.0, (0.68, 1.00, 0.50)),
            ("LED_IceCyan", 240.0, (0.42, 0.68, 1.00)),
        ]
        per_led_gain = total_gain / 2.1
        for name, ang_deg, rgb in tri_specs:
            ang = math.radians(ang_deg)
            loc = (r_off * math.cos(ang), r_off * math.sin(ang), src_z)
            bpy.ops.object.light_add(type="SPOT", location=loc, rotation=(math.pi, 0.0, 0.0))
            sp = bpy.context.active_object
            sp.name = name
            sp.data.spot_size = cone_rad
            sp.data.spot_blend = 0.0
            configure_luxcore_spot(sp, rgb, per_led_gain, args.exposure)
    else:
        bpy.ops.object.light_add(type="SPOT", location=(0.0, 0.0, src_z), rotation=(math.pi, 0.0, 0.0))
        spot = bpy.context.active_object
        spot.name = "LED_Pinhole_Spot"
        spot.data.spot_size = cone_rad
        spot.data.spot_blend = 0.0
        configure_luxcore_spot(spot, (1.0, 1.0, 1.0), total_gain, args.exposure)

    # 5 & 6. Safe Camera Clearance, Auto-Framing, and Full-Frame Matte Projection Screen
    #        (locked Linear tonemapper + AgX are configured below)
    scr_z = meta["screen_mm"] * 0.001
    proj_m = meta["proj_mm"] * 0.001
    baffle_r = 0.5 * (meta["outer_dia_mm"] + 20.0) * 0.001
    cam_z = max(0.065, baffle_r + 0.020)  # Clears spinning disc + baffle at 90/270 deg
    d_cam = max(0.05, scr_z - cam_z)

    aspect = res_x / float(res_y)
    visible_h = proj_m / 0.65  # Focused brocade fills 65% of vertical frame height
    visible_w = visible_h * aspect

    # Matte white receiver screen sized 25% larger than the camera frustum so arcs never clip
    bpy.ops.mesh.primitive_plane_add(size=1.0, location=(0.0, 0.0, scr_z), rotation=(math.pi, 0.0, 0.0))
    screen = bpy.context.active_object
    screen.name = "Projection_Screen"
    screen.scale = (visible_w * 1.25, visible_h * 1.25, 1.0)
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    screen.data.materials.append(make_luxcore_matte("Matte_Screen"))

    # Upright camera with aspect-independent vertical framing
    cam_data = bpy.data.cameras.new("CausticCam")
    cam_data.sensor_fit = "VERTICAL"
    cam_data.sensor_height = 24.0
    cam_data.lens = 24.0 * d_cam / visible_h
    cam_obj = bpy.data.objects.new("CausticCam", cam_data)
    scene.collection.objects.link(cam_obj)
    cam_obj.location = (0.0, 0.0, cam_z)
    cam_obj.rotation_euler = (0.0, math.pi, 0.0)  # +Z forward, +Y up
    scene.camera = cam_obj
    print(f"  [Camera] z={cam_z*1000:.1f} mm, lens={cam_data.lens:.1f} mm, screen={visible_w*1250:.0f}x{visible_h*1250:.0f} mm")


    if hasattr(cam_data, "luxcore"):
        ip = cam_data.luxcore.imagepipeline
        tm = ip.tonemapper
        if hasattr(tm, "enabled"):
            tm.enabled = True
        tm.type = "TONEMAP_LINEAR"
        # Explicitly disable auto-brightness so darkroom frames never auto-boost or flicker
        for prop in tm.bl_rna.properties:
            if prop.type == "BOOLEAN" and "auto" in prop.identifier.lower():
                setattr(tm, prop.identifier, False)
        if hasattr(tm, "linear_scale"):
            tm.linear_scale = 1.0
        elif hasattr(tm, "scale"):
            tm.scale = 1.0
        print(f"  [Tonemapper] type={tm.type}, linear_scale={getattr(tm, 'linear_scale', getattr(tm, 'scale', 'n/a'))}")

        if args.bloom and hasattr(ip, "bloom"):
            ip.bloom.enabled = True
            if hasattr(ip.bloom, "radius"):
                ip.bloom.radius = 0.015
            if hasattr(ip.bloom, "weight"):
                ip.bloom.weight = 0.03
            if hasattr(ip.bloom, "threshold"):
                ip.bloom.threshold = 1.8

    # Natural highlight roll-off without auto-exposure pumping
    try:
        scene.view_settings.view_transform = "AgX"
        scene.view_settings.look = "AgX - Medium High Contrast"
    except TypeError:
        pass

    # 7. Kinetic Turntable Keyframes (either seamless 360-deg spin or -50..+50 reveal)
    if args.spin_360:
        scene.frame_start, scene.frame_end = 1, args.frames
        prev_interp = bpy.context.preferences.edit.keyframe_new_interpolation_type
        bpy.context.preferences.edit.keyframe_new_interpolation_type = "LINEAR"
        try:
            disc.rotation_euler[1] = 0.0
            disc.keyframe_insert(data_path="rotation_euler", index=1, frame=1)
            disc.rotation_euler[1] = 2.0 * math.pi
            disc.keyframe_insert(data_path="rotation_euler", index=1, frame=args.frames + 1)
        finally:
            bpy.context.preferences.edit.keyframe_new_interpolation_type = prev_interp
        scene.frame_set(1)  # Starts directly on crisp 0-deg brocade focus
    elif args.kinetic:
        scene.frame_start, scene.frame_end = 1, 120
        for frame, deg in [(1, -50.0), (50, 0.0), (75, 0.0), (120, 50.0)]:
            disc.rotation_euler[1] = math.radians(deg)
            disc.keyframe_insert(data_path="rotation_euler", index=1, frame=frame)
        scene.frame_set(50)  # Park playhead at crisp 0-deg focus

    blend_path = out_dir / f"{stem}_scene.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(blend_path))
    print(f"Saved ready-to-render Blender scene: {blend_path}")

    if args.render:
        render_path = out_dir / f"{stem}_luxcore_render.png"
        scene.render.filepath = str(render_path)
        bpy.ops.render.render(write_still=True)
        print(f"Rendered caustic image: {render_path}")



if __name__ == "__main__":
    main()
