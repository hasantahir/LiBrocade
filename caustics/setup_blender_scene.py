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
import bmesh
import bpy
from mathutils import Matrix


def parse_args():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    ap = argparse.ArgumentParser()
    ap.add_argument("manifest", help="Path to *_scene.json produced by caustic_forge.py")
    ap.add_argument("--color", action="store_true", help="Attach OTM ColorFilter architectural glass plane")
    ap.add_argument("--tri-led", action="store_true", help="Use 3 micro-offset tinted LEDs for subtle multicolour caustics")
    ap.add_argument("--led-offset-mm", type=float, default=1.5, help="Tri-LED cluster radius in mm (0.8-2.0 mm sweet spot)")
    ap.add_argument("--gain", type=float, default=1.6, help="Normalized light gain (auto-scaled by motif coverage)")
    ap.add_argument("--exposure", type=float, default=0.0, help="Fine brightness trim in camera stops (-1.0 = half, +1.0 = 2x)")
    ap.add_argument("--bloom", action="store_true", help="Add subtle optical bloom glow to caustic peaks")
    ap.add_argument(
        "--pinhole-mm",
        type=float,
        default=0.8,
        help="Physical LED pinhole emitter size in mm (0.8 = realistic penumbra; 0 = ideal point Spot)",
    )
    ap.add_argument(
        "--split-angle",
        type=float,
        default=1.8,
        help="Concave C0 V-valley crease threshold in degrees (convex swells and cylinder wall always stay smooth)",
    )
    ap.add_argument("--flat", action="store_true", help="Use raw flat STL face normals")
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
    try:
        bpy.context.scene.render.engine = "LUXCORE"
    except TypeError:
        print("  [Warning] LUXCORE engine not registered in this Blender session; saving scene geometry & standard properties.")


def make_luxcore_glass(
    name: str,
    ior: float,
    dispersion: float = 0.0,
    architectural: bool = False,
    refl_black: bool = False,
    image_path: str | None = None,
):
    mat = bpy.data.materials.new(name=name)
    if not hasattr(mat, "luxcore"):
        return mat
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
    mat.diffuse_color = (*color, 1.0)
    if not hasattr(mat, "luxcore"):
        return mat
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


def apply_optical_crease_shading(
    disc,
    r_opt_exit_m: float,
    concave_split_deg: float,
    mech_corner_deg: float = 25.0,
):
    """
    Preserve smooth C1 optical swells AND the smooth cylindrical side wall (eliminating
    polygonal disco-ball dot arrays) while keeping ONLY:
      1) true mechanical 90-deg perimeter corners (|dihedral| >= mech_corner_deg), and
      2) sharp concave C0 V-valleys on the sculpted optical exit face
         (signed_angle < -concave_split_deg inside r_opt_exit_m).
    Convex edges below mech_corner_deg are NEVER split.
    """
    bm = bmesh.new()
    bm.from_mesh(disc.data)
    bm.normal_update()

    mech_rad = math.radians(mech_corner_deg)
    conc_rad = math.radians(concave_split_deg)
    n_mech, n_conc, n_conv_kept = 0, 0, 0

    for edge in bm.edges:
        if len(edge.link_faces) != 2:
            continue
        # Blender bmesh convention: positive = convex (swells, cylinder wall), negative = concave (V-valleys)
        ang = edge.calc_face_angle_signed(0.0)
        if abs(ang) >= mech_rad:
            edge.smooth = False
            n_mech += 1
        elif ang < -conc_rad:
            # Only sharpen concave C0 V-valleys on the active sculpted exit surface (z > 0.5 mm)
            mid = 0.5 * (edge.verts[0].co + edge.verts[1].co)
            if mid.z > 0.0005 and math.hypot(mid.x, mid.y) <= r_opt_exit_m + 0.0005:
                edge.smooth = False
                n_conc += 1
            else:
                edge.smooth = True
        else:
            edge.smooth = True
            if ang > math.radians(0.5):
                n_conv_kept += 1

    for face in bm.faces:
        face.smooth = True
    bm.to_mesh(disc.data)
    bm.free()
    disc.data.update()

    mod = disc.modifiers.new(name="EdgeSplitCreases", type="EDGE_SPLIT")
    mod.use_edge_angle = False
    mod.use_edge_sharp = True
    print(
        f"  [Shading] mech_corners={n_mech:,}, concave_valleys(>{concave_split_deg:.1f} deg)={n_conc:,}, "
        f"convex_swells/barrel_kept_smooth={n_conv_kept:,}"
    )


def add_aperture_baffle(inner_dia_m: float, outer_dia_m: float, parent_obj):
    """Add a thin matte-black optical baffle ring 1 mm below Z=0 to block rim spill at normal incidence."""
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


def configure_luxcore_emitter(
    name: str,
    loc: tuple[float, float, float],
    rgb: tuple[float, float, float],
    spot_gain_val: float,
    exposure_val: float,
    cone_rad: float,
    pinhole_mm: float,
):
    """
    Create either a physically accurate collimated Area LED pinhole emitter (--pinhole-mm > 0)
    or an ideal mathematical point Spot emitter (--pinhole-mm <= 0) with matched radiant flux.
    """
    use_area = pinhole_mm > 1e-4
    if use_area:
        d_pin_m = pinhole_mm * 0.001
        bpy.ops.object.light_add(type="AREA", location=loc, rotation=(math.pi, 0.0, 0.0))
        em = bpy.context.active_object
        em.name = name
        em.data.shape = "SQUARE"
        em.data.size = d_pin_m
        # Exact radiometric equivalence to Spot radiant intensity: L_area = I_spot / A_emitter
        gain_to_set = spot_gain_val / (d_pin_m * d_pin_m)
    else:
        bpy.ops.object.light_add(type="SPOT", location=loc, rotation=(math.pi, 0.0, 0.0))
        em = bpy.context.active_object
        em.name = name
        em.data.spot_size = cone_rad
        em.data.spot_blend = 0.0
        gain_to_set = spot_gain_val

    em.data.color = rgb
    if not hasattr(em.data, "luxcore"):
        return em

    lc = em.data.luxcore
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

    if use_area:
        if hasattr(lc, "spread_angle"):
            lc.spread_angle = 0.5 * cone_rad
        if hasattr(lc, "visible"):
            lc.visible = False

    lc.gain = gain_to_set
    if hasattr(lc, "exposure"):
        lc.exposure = exposure_val
    mode_tag = f"AREA {pinhole_mm:.2f}mm" if use_area else "SPOT point"
    print(f"  [Light] {em.name} ({mode_tag}): spot_eq_gain={spot_gain_val:.3f}, exp={exposure_val:+.2f}, {color_props_set}={rgb}")
    return em


def main():
    args = parse_args()
    meta_path = Path(args.manifest).resolve()
    meta = json.loads(meta_path.read_text())
    out_dir = meta_path.parent
    stem = meta["stem"]

    clear_scene()
    ensure_luxcore_enabled()
    scene = bpy.context.scene

    # 1. Configure LuxCoreRender + Balanced Hybrid Light Tracing + Denoiser + Darkroom World
    if hasattr(scene, "luxcore"):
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
            # 65% forward light tracing + 35% backward camera paths keeps both caustics and direct beam converged
            prop = cfg.path.bl_rna.properties["hybridbackforward_lightpartition"]
            cfg.path.hybridbackforward_lightpartition = 65.0 if prop.hard_max > 1.5 else 0.65
        if hasattr(cfg.path, "hybridbackforward_lightpartition_opencl"):
            prop_ocl = cfg.path.bl_rna.properties["hybridbackforward_lightpartition_opencl"]
            cfg.path.hybridbackforward_lightpartition_opencl = 100.0 if prop_ocl.hard_max > 1.5 else 1.0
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

    # 2. Import STL (mm -> m), bake scale, apply concave-only optical crease shading, pure clear PMMA glass
    if hasattr(bpy.ops.wm, "stl_import"):
        bpy.ops.wm.stl_import(filepath=meta["stl_path"], global_scale=0.001)
    else:
        bpy.ops.import_mesh.stl(filepath=meta["stl_path"], global_scale=0.001)

    disc = bpy.context.active_object
    disc.name = f"{stem}_PMMA_Disc"
    if disc.data.users > 1:
        disc.data = disc.data.copy()
    if abs(disc.scale.x - 1.0) > 1e-7 or abs(disc.scale.y - 1.0) > 1e-7 or abs(disc.scale.z - 1.0) > 1e-7:
        disc.data.transform(Matrix.Diagonal((disc.scale.x, disc.scale.y, disc.scale.z, 1.0)))
        disc.scale = (1.0, 1.0, 1.0)
        disc.data.update()

    exit_ap_mm = float(meta.get("exit_clear_ap_mm", meta["clear_ap_mm"] + 1.3))
    r_opt_exit_m = 0.5 * exit_ap_mm * 0.001
    if not args.flat:
        apply_optical_crease_shading(disc, r_opt_exit_m=r_opt_exit_m, concave_split_deg=args.split_angle)
    disc.data.materials.append(make_luxcore_glass("Cast_PMMA", meta["ior"], dispersion=args.dispersion))

    # Center origin before parenting filter/baffle so rotation pivots cleanly without shifting children
    bpy.ops.object.origin_set(type="ORIGIN_GEOMETRY", center="BOUNDS")

    # 3. Attach OTM Color Filter (if --color) OR Thin Matte-Black Aperture Baffle Ring (if clear PMMA)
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

    # 4. Collimated Finite-Pinhole LED Emitter OR Micro-Offset Tri-LED Cluster aimed upward (+Z)
    src_z = -meta["source_mm"] * 0.001
    cov_pct = float(meta.get("active_coverage_pct", 35.0))
    cov_scale = max(0.15, min(1.5, cov_pct / 35.0))
    total_gain = args.gain * cov_scale * (2.5 if args.color else 1.0)
    print(f"  [Flux Norm] active_coverage={cov_pct:.1f}% -> gain_scale={cov_scale:.2f}, total_gain={total_gain:.3f}")

    cone_rad = math.radians(meta["spot_cone_deg"])

    if args.tri_led:
        r_off_m = args.led_offset_mm * 0.001
        tri_specs = [
            ("LED_WarmRose", 0.0, (1.00, 0.45, 0.40)),
            ("LED_SoftGold", 120.0, (0.68, 1.00, 0.50)),
            ("LED_IceCyan", 240.0, (0.42, 0.68, 1.00)),
        ]
        per_led_gain = total_gain / 2.1
        for name, ang_deg, rgb in tri_specs:
            ang = math.radians(ang_deg)
            loc = (r_off_m * math.cos(ang), r_off_m * math.sin(ang), src_z)
            configure_luxcore_emitter(name, loc, rgb, per_led_gain, args.exposure, cone_rad, args.pinhole_mm)
    else:
        configure_luxcore_emitter(
            "LED_Pinhole_Spot", (0.0, 0.0, src_z), (1.0, 1.0, 1.0), total_gain, args.exposure, cone_rad, args.pinhole_mm
        )

    # 5 & 6. Safe Camera Clearance, Auto-Framing, and Full-Frame Matte Projection Screen
    scr_z = meta["screen_mm"] * 0.001
    proj_m = meta["proj_mm"] * 0.001
    baffle_r = 0.5 * (meta["outer_dia_mm"] + 20.0) * 0.001
    cam_z = max(0.065, baffle_r + 0.020)  # Clears spinning disc + baffle at 90/270 deg
    d_cam = max(0.05, scr_z - cam_z)

    aspect = res_x / float(res_y)
    visible_h = proj_m / 0.65  # Focused brocade fills 65% of vertical frame height
    visible_w = visible_h * aspect

    bpy.ops.mesh.primitive_plane_add(size=1.0, location=(0.0, 0.0, scr_z), rotation=(math.pi, 0.0, 0.0))
    screen = bpy.context.active_object
    screen.name = "Projection_Screen"
    screen.scale = (visible_w * 1.25, visible_h * 1.25, 1.0)
    bpy.ops.object.transform_apply(location=False, rotation=False, scale=True)
    screen.data.materials.append(make_luxcore_matte("Matte_Screen"))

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

    try:
        scene.view_settings.view_transform = "AgX"
        scene.view_settings.look = "AgX - Medium High Contrast"
    except TypeError:
        pass

    # 7. Kinetic Turntable Keyframes (either seamless linear 360-deg spin or -50..+50 reveal)
    def set_linear_fcurves(obj):
        ad = getattr(obj, "animation_data", None)
        act = getattr(ad, "action", None)
        if act is None:
            return
        # Compatible with both Blender 4.x (act.fcurves) and Blender 5.0+ layered actions
        fcurves = getattr(act, "fcurves", None)
        if fcurves is not None:
            for fc in fcurves:
                for kp in fc.keyframe_points:
                    kp.interpolation = "LINEAR"
        for layer in getattr(act, "layers", []):
            for strip in getattr(layer, "strips", []):
                for bag in getattr(strip, "channelbags", []):
                    for fc in getattr(bag, "fcurves", []):
                        for kp in fc.keyframe_points:
                            kp.interpolation = "LINEAR"

    if args.spin_360:
        scene.frame_start, scene.frame_end = 1, args.frames
        prev_interp = bpy.context.preferences.edit.keyframe_new_interpolation_type
        bpy.context.preferences.edit.keyframe_new_interpolation_type = "LINEAR"
        try:
            disc.rotation_euler[1] = 0.0
            disc.keyframe_insert(data_path="rotation_euler", index=1, frame=1)
            disc.rotation_euler[1] = 2.0 * math.pi
            disc.keyframe_insert(data_path="rotation_euler", index=1, frame=args.frames + 1)
            set_linear_fcurves(disc)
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
