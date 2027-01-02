#!/usr/bin/env python3
"""Replaces create_yarn_material_seamless() with a matte, spun-cotton thread shader."""
import ast
import sys

TARGET = sys.argv[1] if len(sys.argv) > 1 else "pdf_to_librocade_video.py"

with open(TARGET, "r", encoding="utf-8") as f:
    src = f.read()

start_idx = src.index("def create_yarn_material_seamless():")
end_idx = src.index("def create_hardwood_material():")

new_fn = '''def create_yarn_material_seamless():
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


'''

src = src[:start_idx] + new_fn + src[end_idx:]
ast.parse(src)
with open(TARGET, "w", encoding="utf-8") as f:
    f.write(src)
print(f"Updated thread shader in {TARGET}")