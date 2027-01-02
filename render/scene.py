"""Build the globe scene and render it. Runs inside Blender:

blender -b --factory-startup --python-exit-code 1 --python render/scene.py -- job.json [--still out.png [--frame N]]

With --probe eevee|cycles instead of a job it only tells what it would render with.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path

import bpy
import numpy as np
from mathutils import Matrix, Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from camera import (  # noqa: E402
    CITY_SIZE, FLAG_HEIGHT, FOV, PIN_HEIGHT, PLATE_HEIGHT, Pin, facing, job_views, pin_free, pin_width, place_pins,
    unit)
from planes import build  # noqa: E402

CAMERA_KEY_S = 8 / 30  # seconds between camera keyframes
EARTH_QUADS = 15  # mesh faces per texture tile and direction
FLAGS = Path(__file__).resolve().parent / "flags"
POLE, PLATE_DEPTH = 0.003, 0.007
WAVE, WAVE_S = 7.0, 1.3  # radians along the flag, seconds per wave
STAR_GAMMA, STAR_GAIN = 1.5, 25.0  # the map is very dark; more contrast keeps faint stars from looking like noise


def log(message: str) -> None:
    print(message, flush=True)


# --- GPU ---------------------------------------------------------------------------------------

@dataclass
class Device:
    engine: str  # eevee or cycles
    kind: str    # OPENGL, VULKAN, OPTIX, CUDA or CPU
    name: str


def find_device(wanted: str) -> Device:
    """Graphics card before CPU, and on both EEVEE before Cycles, which takes at least twice as long."""
    eevee = eevee_device() if wanted == "eevee" else None
    if eevee and eevee.kind != "CPU":
        return eevee
    cycles = cycles_device()
    return eevee if eevee and cycles.kind == "CPU" else cycles


def eevee_device() -> Device | None:
    import gpu
    try:
        gpu.init()
        name = gpu.platform.renderer_get()
    except Exception as exc:  # no graphics context at all
        log(f"GPU EEVEE renderer: none ({exc})")
        return None
    software = any(word in name.lower() for word in ("llvmpipe", "softpipe", "lavapipe", "swrast"))
    log(f"GPU EEVEE renderer: {gpu.platform.backend_type_get()} / {name}")
    return Device("eevee", "CPU" if software else gpu.platform.backend_type_get(), name)


def cycles_device() -> Device:
    """Switches the graphics cards on for Cycles if there are any."""
    prefs = bpy.context.preferences.addons["cycles"].preferences
    for kind in ("OPTIX", "CUDA"):
        try:
            prefs.compute_device_type = kind
        except TypeError:
            continue
        prefs.refresh_devices()
        names = []
        for device in prefs.devices:
            device.use = device.type == kind
            if device.use:
                names.append(device.name)
        if names:
            log(f"GPU Cycles device: {kind} / {', '.join(names)}")
            return Device("cycles", kind, ", ".join(names))
    log("GPU Cycles device: none")
    return Device("cycles", "CPU", "CPU")


def setup_engine(scene: bpy.types.Scene, job: dict) -> None:
    device = find_device(job["engine"])
    if job["gpu"] and device.kind == "CPU":  # it was there when the renderer started, so this is not wanted
        raise RuntimeError("Die Grafikkarte ist nicht mehr erreichbar. Bitte den Render-Container neu starten.")
    if device.engine == "eevee":
        ids = [e.identifier for e in bpy.types.RenderSettings.bl_rna.properties["engine"].enum_items]
        scene.render.engine = next((i for i in ids if i.startswith("BLENDER_EEVEE")), "BLENDER_EEVEE")
        scene.eevee.taa_render_samples = job["eevee_samples"]
    else:
        scene.render.engine = "CYCLES"
        cycles = scene.cycles
        cycles.device = "CPU" if device.kind == "CPU" else "GPU"
        cycles.samples = job["cycles_samples"]
        cycles.use_denoising = True
        cycles.denoiser = "OPTIX" if device.kind == "OPTIX" else "OPENIMAGEDENOISE"
        cycles.max_bounces = 2
        cycles.transparent_max_bounces = 8
        scene.render.use_persistent_data = True
    log(f"ENGINE {scene.render.engine}")


# --- Scene -------------------------------------------------------------------------------------

def add_object(name: str, data) -> bpy.types.Object:
    obj = bpy.data.objects.new(name, data)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def new_material(name: str):
    """Material with only an output node; returns (material, nodes, links, output)."""
    material = bpy.data.materials.new(name)
    nodes = material.node_tree.nodes
    nodes.clear()
    return material, nodes, material.node_tree.links, nodes.new("ShaderNodeOutputMaterial")


def emission_material(name: str, color, strength: float) -> bpy.types.Material:
    material, nodes, links, output = new_material(name)
    emission = nodes.new("ShaderNodeEmission")
    emission.inputs["Color"].default_value = (*color, 1)
    emission.inputs["Strength"].default_value = strength
    links.new(emission.outputs[0], output.inputs["Surface"])
    return material


def lit_material(name: str, color=None, fill: float = 0.3):
    """Diffuse paint that never gets completely dark; returns (material, nodes, links, both colour inputs)."""
    material, nodes, links, output = new_material(name)
    diffuse, emission, add = (nodes.new(f"ShaderNode{kind}") for kind in ("BsdfDiffuse", "Emission", "AddShader"))
    emission.inputs["Strength"].default_value = fill
    links.new(diffuse.outputs[0], add.inputs[0])
    links.new(emission.outputs[0], add.inputs[1])
    links.new(add.outputs[0], output.inputs["Surface"])
    inputs = (diffuse.inputs["Color"], emission.inputs["Color"])
    if color:
        for socket in inputs:
            socket.default_value = (*color, 1)
    return material, nodes, links, inputs


def add_sphere(name: str, radius: float, segments: int, rings: int) -> bpy.types.Object:
    bpy.ops.mesh.primitive_uv_sphere_add(segments=segments, ring_count=rings, radius=radius)
    obj = bpy.context.object
    obj.name = name
    obj.data.polygons.foreach_set("use_smooth", [True] * len(obj.data.polygons))
    return obj


def texture_color(nodes, links, file: str):
    """Colour output of an image with bilinear filtering.

    EEVEE's own linear filter reads from mipmaps, which blurs the earth visibly. The many samples per pixel already
    prevent flicker, so this blends the four nearest texture pixels at full resolution instead.
    """
    def vector(operation: str, a, b=None):
        node = nodes.new("ShaderNodeVectorMath")
        node.operation = operation
        for socket, value in zip(node.inputs, (a, b)):
            if isinstance(value, tuple):
                socket.default_value = value
            elif value is not None:
                links.new(value, socket)
        return node.outputs["Vector"]

    def mix(factor, a, b):
        node = nodes.new("ShaderNodeMix")
        node.data_type = "RGBA"
        for name, value in (("Factor_Float", factor), ("A_Color", a), ("B_Color", b)):
            links.new(value, next(socket for socket in node.inputs if socket.identifier == name))
        return next(socket for socket in node.outputs if socket.identifier == "Result_Color")

    image = bpy.data.images.load(file)
    size = (*image.size, 1)
    position = vector("SUBTRACT", vector("MULTIPLY", nodes.new("ShaderNodeTexCoord").outputs["UV"], size), (0.5, 0.5, 0))
    corner = vector("FLOOR", position)
    split = nodes.new("ShaderNodeSeparateXYZ")
    links.new(vector("FRACTION", position), split.inputs[0])

    def texel(x: int, y: int):
        node = nodes.new("ShaderNodeTexImage")
        node.image, node.interpolation, node.extension = image, "Closest", "EXTEND"
        links.new(vector("DIVIDE", vector("ADD", corner, (x + 0.5, y + 0.5, 0)), size), node.inputs["Vector"])
        return node.outputs["Color"]

    rows = [mix(split.outputs["X"], texel(0, y), texel(1, y)) for y in (0, 1)]
    return mix(split.outputs["Y"], *rows)


def earth_material(name: str, file: str) -> bpy.types.Material:
    material, nodes, links, output = new_material(name)
    color = texture_color(nodes, links, file)
    diffuse = nodes.new("ShaderNodeBsdfDiffuse")
    fill = nodes.new("ShaderNodeEmission")  # keeps the far side of long routes readable
    fill.inputs["Strength"].default_value = 0.3
    add = nodes.new("ShaderNodeAddShader")
    links.new(color, diffuse.inputs["Color"])
    links.new(color, fill.inputs["Color"])
    links.new(diffuse.outputs[0], add.inputs[0])
    links.new(fill.outputs[0], add.inputs[1])
    links.new(add.outputs[0], output.inputs["Surface"])
    return material


def add_earth(earth: dict) -> None:
    """Sphere with one material per texture tile (see worker/texture.py) and a coarse one for all unseen parts.

    lon 0 is +X, lon 90 E is +Y, the north pole is +Z.
    """
    cols, rows, gutter = earth["cols"], earth["rows"], earth["gutter"]
    n, m = cols * EARTH_QUADS, rows * EARTH_QUADS
    lat = np.linspace(np.pi / 2, -np.pi / 2, m + 1)[:, None]
    lon = np.linspace(-np.pi, np.pi, n + 1)[None, :-1]
    vertices = np.stack([np.cos(lat) * np.cos(lon), np.cos(lat) * np.sin(lon), np.sin(lat) * np.ones_like(lon)], axis=-1)
    i, j = (axis.ravel()[:, None] for axis in np.meshgrid(np.arange(m), np.arange(n), indexing="ij"))
    down, right = np.array([[1, 1, 0, 0]]), np.array([[0, 1, 1, 0]])  # counterclockwise from outside
    faces = (i + down) * n + (j + right) % n

    mesh = bpy.data.meshes.new("Earth")
    mesh.from_pydata(vertices.reshape(-1, 3).tolist(), [], faces.tolist())
    mesh.materials.append(earth_material("Earth", earth["base"]))
    slots = np.zeros((rows, cols), int)
    sizes = np.ones((rows, cols, 2))
    for slot, tile in enumerate(earth["tiles"], start=1):
        mesh.materials.append(earth_material(f"Earth {tile['row']} {tile['col']}", tile["file"]))
        slots[tile["row"], tile["col"]] = slot
        sizes[tile["row"], tile["col"]] = tile["size"]
    row, col = i // EARTH_QUADS, j // EARTH_QUADS
    slot, width, height = slots[row, col], sizes[row, col, 0], sizes[row, col, 1]
    u = np.where(slot > 0, (gutter + (j % EARTH_QUADS + right) / EARTH_QUADS * width) / (width + 2 * gutter), (j + right) / n)
    v = np.where(slot > 0, (gutter + (i % EARTH_QUADS + down) / EARTH_QUADS * height) / (height + 2 * gutter), (i + down) / m)
    mesh.polygons.foreach_set("material_index", slot.ravel())
    mesh.polygons.foreach_set("use_smooth", np.ones(len(faces), bool))
    mesh.uv_layers.new().uv.foreach_set("vector", np.stack([u, 1 - v], axis=-1).ravel())
    mesh.update()
    add_object("Earth", mesh)


def add_atmosphere(views: list) -> None:
    shell = add_sphere("Atmosphere", 1, 256, 128)
    for frame, view in enumerate(views):  # lower if the camera is close, so that the flags do not get lost in the haze
        shell.scale = (1 + 0.015 * min(1, view.dist),) * 3
        shell.keyframe_insert("scale", frame=frame + 1)
    shell.visible_shadow = False
    material, nodes, links, output = new_material("Atmosphere")
    material.surface_render_method = "BLENDED"
    material.use_backface_culling = True
    facing = nodes.new("ShaderNodeLayerWeight")
    ramp = nodes.new("ShaderNodeValToRGB")
    ramp.color_ramp.interpolation = "EASE"  # no visible inner edge over dark oceans
    ramp.color_ramp.elements[0].position = 0.2
    ramp.color_ramp.elements[0].color = (0, 0, 0, 1)
    ramp.color_ramp.elements[1].position = 1.0
    ramp.color_ramp.elements[1].color = (0, 0, 0, 1)
    ramp.color_ramp.elements.new(0.83).color = (0.45, 0.45, 0.45, 1)  # limb of the earth below
    clear = nodes.new("ShaderNodeBsdfTransparent")
    glow = nodes.new("ShaderNodeEmission")
    glow.inputs["Color"].default_value = (0.2, 0.5, 1.0, 1)
    mix = nodes.new("ShaderNodeMixShader")
    links.new(facing.outputs["Facing"], ramp.inputs[0])
    links.new(ramp.outputs["Color"], mix.inputs[0])
    links.new(clear.outputs[0], mix.inputs[1])
    links.new(glow.outputs[0], mix.inputs[2])
    links.new(mix.outputs[0], output.inputs["Surface"])
    shell.data.materials.append(material)


def add_sky(scene: bpy.types.Scene, stars: str) -> None:
    """Star map as background. Only the camera sees it, it must not light the earth."""
    world = bpy.data.worlds.new("World")
    scene.world = world
    nodes, links = world.node_tree.nodes, world.node_tree.links
    background = nodes["Background"]
    background.inputs["Color"].default_value = (0.002, 0.003, 0.006, 1)
    if not Path(stars).is_file():
        log(f"WARNING star map missing: {stars}")
        return
    image = nodes.new("ShaderNodeTexEnvironment")  # RA 0 is +X and grows to the left, as on the NASA map
    image.image = bpy.data.images.load(stars)
    path = nodes.new("ShaderNodeLightPath")
    gamma = nodes.new("ShaderNodeGamma")
    gamma.inputs["Gamma"].default_value = STAR_GAMMA
    links.new(image.outputs["Color"], gamma.inputs["Color"])
    links.new(gamma.outputs["Color"], background.inputs["Color"])
    gain = nodes.new("ShaderNodeMath")
    gain.operation = "MULTIPLY"
    gain.inputs[1].default_value = STAR_GAIN
    links.new(path.outputs["Is Camera Ray"], gain.inputs[0])
    links.new(gain.outputs[0], background.inputs["Strength"])


def add_route(points: np.ndarray) -> bpy.types.Curve:
    curve = bpy.data.curves.new("Route", "CURVE")
    curve.dimensions = "3D"
    spline = curve.splines.new("POLY")
    spline.points.add(len(points) - 1)
    spline.points.foreach_set("co", np.column_stack([points, np.ones(len(points))]).ravel())
    curve.bevel_resolution = 3
    curve.use_fill_caps = True
    curve.bevel_factor_mapping_end = "SPLINE"
    curve.materials.append(emission_material("Route", (1.0, 0.35, 0.02), 1.3))
    add_object("Route", curve).visible_shadow = False
    return curve


def add_plane(model: str, livery: str) -> bpy.types.Object:
    """Airliner from planes.py, nose +Y, up +Z, 2 units long or wide."""
    vertices, faces, colors = build(model, livery)
    mesh = bpy.data.meshes.new("Plane")
    mesh.from_pydata(vertices.tolist(), [], faces.tolist())
    mesh.polygons.foreach_set("use_smooth", np.ones(len(faces), bool))
    mesh.set_sharp_from_angle(angle=np.radians(50))
    attribute = mesh.color_attributes.new("Livery", "FLOAT_COLOR", "POINT")
    attribute.data.foreach_set("color", np.column_stack([colors, np.ones(len(colors))]).ravel())
    material, nodes, links, inputs = lit_material("Plane")
    paint = nodes.new("ShaderNodeVertexColor")
    paint.layer_name = "Livery"
    for socket in inputs:
        links.new(paint.outputs["Color"], socket)
    mesh.materials.append(material)
    obj = add_object("Plane", mesh)
    obj.visible_shadow = False
    return obj


def add_mesh(name: str, vertices, faces, materials, parent) -> bpy.types.Object:
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata([tuple(map(float, v)) for v in vertices], [], [tuple(map(int, f)) for f in faces])
    for material in materials:
        mesh.materials.append(material)
    obj = add_object(name, mesh)
    obj.parent = parent
    return obj


def add_round(name: str, profile, color, parent) -> None:
    """Solid of revolution around the pole (y axis), from (radius, height) pairs."""
    n, angle = 24, np.linspace(0, 2 * np.pi, 24, endpoint=False)
    vertices = [(r * np.cos(a), y, r * np.sin(a)) for r, y in profile for a in angle]
    faces = [(k * n + i, (k + 1) * n + i, (k + 1) * n + (i + 1) % n, k * n + (i + 1) % n)
             for k in range(len(profile) - 1) for i in range(n)]
    mesh = add_mesh(name, vertices, faces, [lit_material(name, color)[0]], parent).data
    mesh.polygons.foreach_set("use_smooth", np.ones(len(faces), bool))


def ball(radius: float, height: float) -> list[tuple[float, float]]:
    return [(radius * np.sin(a) + 1e-6, height - radius * np.cos(a)) for a in np.linspace(0, np.pi, 13)]


def rounded(low, high, radius: float) -> list[tuple[float, float]]:
    """Outline of a rectangle with round corners."""
    (x0, y0), (x1, y1) = low, high
    corners = ((x1, y1), (x0, y1), (x0, y0), (x1, y0))
    return [(cx + radius * (np.cos(a) - sx), cy + radius * (np.sin(a) - sy))
            for k, ((cx, cy), (sx, sy)) in enumerate(zip(corners, ((1, 1), (-1, 1), (-1, -1), (1, -1))))
            for a in np.linspace(k, k + 1, 9) * np.pi / 2]


def add_plate(low, high, parent) -> None:
    """Board with round corners."""
    outline = rounded(low, high, 0.01)
    n, z = len(outline), PLATE_DEPTH / 2
    faces = [range(n), range(2 * n - 1, n - 1, -1), *((i, i + n, (i + 1) % n + n, (i + 1) % n) for i in range(n))]
    plate = add_mesh("Plate", [(x, y, side) for side in (z, -z) for x, y in outline], faces,
                     [lit_material("Plate", (0.006, 0.01, 0.025))[0], lit_material("Edge", (0.12, 0.15, 0.25))[0]], parent)
    plate.data.polygons.foreach_set("material_index", [0, 0] + [1] * n)


def add_text(text: str, size: float, color, parent, x: float, y: float, max_width: float) -> None:
    """Centred text on both sides of a plate."""
    font = bpy.data.curves.new("Text", "FONT")
    font.body, font.size, font.align_x = text, size, "CENTER"
    font.offset = size * 0.012  # slightly bolder
    font.extrude = 0.0008
    font.materials.append(emission_material("Text", color, 1))
    for turn, side in ((0, 1), (np.pi, -1)):
        obj = add_object("Text", font)
        obj.visible_shadow = False
        bpy.context.view_layer.update()
        scale = min(1, max_width / max(obj.dimensions.x, 1e-6))
        obj.scale = (scale,) * 3
        obj.rotation_euler.y = turn
        obj.location = (x, y - 0.36 * size * scale, side * (PLATE_DEPTH / 2 + 0.0008))  # y: middle of the capital letters
        obj.parent = parent


def flag_material(image) -> bpy.types.Material:
    material, nodes, links, inputs = lit_material("Flag", fill=0.45)
    picture = nodes.new("ShaderNodeTexImage")
    picture.image, picture.extension = image, "EXTEND"
    for socket in inputs:
        links.new(picture.outputs["Color"], socket)
    output = next(node for node in nodes if node.type == "OUTPUT_MATERIAL")
    clear, mix = nodes.new("ShaderNodeBsdfTransparent"), nodes.new("ShaderNodeMixShader")
    links.new(picture.outputs["Alpha"], mix.inputs[0])
    links.new(clear.outputs[0], mix.inputs[1])
    links.new(output.inputs["Surface"].links[0].from_socket, mix.inputs[2])
    links.new(mix.outputs[0], output.inputs["Surface"])
    return material


def add_flag(country: str, side: int, top: float, parent, frames: int, fps: int) -> None:
    """Cloth at the top of the pole. In the final picture it is seen from its front."""
    image = bpy.data.images.load(str(FLAGS / f"{country}.png"))
    ratio = image.size[0] / image.size[1]
    height = FLAG_HEIGHT * min(1, (1.5 / ratio) ** 0.5)  # long flags are not larger than others
    length, hem = height * ratio, 0.0012 if ratio > 1 else 0  # Nepal is not rectangular and gets no hem
    s, t = np.linspace(0, 1, 40), np.linspace(0, 1, 7)
    x, y = s * length, top - t * height
    if hem:
        s, t, x = np.append(s, 1), np.concatenate([[0], t, [1]]), np.append(x, length + hem)
        y = np.concatenate([[top + hem], y, [top - height - hem]])
    (ss, tt), (xx, yy) = np.meshgrid(s, t), np.meshgrid(x, y)
    rows, columns = ss.shape
    i, j = (axis.ravel() for axis in np.meshgrid(np.arange(rows - 1), np.arange(columns - 1), indexing="ij"))
    faces = np.stack([i, i + 1, i + 1, i], 1) * columns + np.stack([j, j, j + 1, j + 1], 1)
    vertices = np.stack([side * xx, yy, 0 * xx], axis=-1).reshape(-1, 3)
    flag = add_mesh("Flag", vertices, faces, [flag_material(image), lit_material("Hem", (0.02, 0.025, 0.04))[0]], parent)
    mesh = flag.data
    mesh.polygons.foreach_set("use_smooth", np.ones(len(faces), bool))
    if hem:
        mesh.polygons.foreach_set("material_index", ((i == 0) | (i == rows - 2) | (j == columns - 2)).astype(int))
    u = ss if side > 0 else 1 - ss
    loops = np.zeros(len(mesh.loops), int)
    mesh.loops.foreach_get("vertex_index", loops)
    mesh.uv_layers.new().uv.foreach_set("vector", np.stack([u, 1 - tt], axis=-1).reshape(-1, 2)[loops].ravel())
    # sin(angle along the flag - phase) as a mix of two fixed shapes
    flag.shape_key_add(name="Basis")
    along, loose = WAVE * ss + 0.8 * tt, np.minimum(1, 1.6 * ss)
    keys = []
    for name, wave in (("Sine", np.sin(along)), ("Cosine", -np.cos(along))):
        key = flag.shape_key_add(name=name)
        key.slider_min = -1
        moved = vertices + (height * loose * wave)[..., None].reshape(-1, 1) * np.array([0, 0.03, 0.13])
        key.data.foreach_set("co", moved.ravel())
        keys.append(key)
    for frame in range(frames):
        angle = 2 * np.pi * frame / fps / WAVE_S
        for key, value in zip(keys, (np.cos(angle), np.sin(angle))):
            key.value = value
            key.keyframe_insert("value", frame=frame + 1)


def add_pin(airport: dict, pin: Pin, side: int, job: dict) -> bpy.types.Object:
    """Pole with flag and name plate on its right (1) or left (-1) side, seen from the front (+z). y points up."""
    obj = add_object("Pin", None)
    low = pin_free(job["width"] / job["height"])
    has_flag = (FLAGS / f"{airport['country']}.png").is_file()
    top = low + PIN_HEIGHT  # also without a flag, all poles have the same height
    white, gold = (0.85, 0.85, 0.85), (1.0, 0.45, 0.03)
    add_round("Pole", [(POLE, -0.02), (POLE, top + 0.008)], white, obj)
    add_round("Knob", ball(0.0075, top + 0.013), gold, obj)
    add_round("Foot", ball(0.009, 0), white, obj)
    edges = sorted((0, side * pin.width))
    add_plate((edges[0], low), (edges[1], low + PLATE_HEIGHT), obj)
    middle, inner, city = side * pin.width / 2, pin.width - 0.022, airport["city"]
    if city:
        add_text(city, CITY_SIZE, (1, 1, 1), obj, middle, low + 0.65 * PLATE_HEIGHT, inner)
    add_text(airport["code"], (0.4 if city else 0.75) * PLATE_HEIGHT, gold, obj, middle,
             low + (0.24 if city else 0.5) * PLATE_HEIGHT, inner)
    if has_flag:
        add_flag(airport["country"], side, top, obj, job["frames"], job["fps"])
    return obj


def add_pins(job: dict, points: np.ndarray, positions: np.ndarray, views: list) -> None:
    """Stick the pins into the globe at both ends of the route. Only the cloth of the flags moves."""
    widths = tuple(pin_width(airport["city"]) for airport in job["airports"])
    for airport, pin in zip(job["airports"], place_pins(views, points, positions, job["width"] / job["height"], widths)):
        side = 1 if facing(views[-1], [pin])[0] > 0 else -1
        obj = add_pin(airport, pin, side, job)
        obj.location, obj.scale = pin.foot, (pin.size,) * 3
        obj.rotation_mode = "QUATERNION"
        obj.rotation_quaternion = rotation(side * pin.heading, pin.foot, np.cross(side * pin.heading, pin.foot))


def rotation(x, y, z):
    """Quaternion for an object whose local axes point along x, y, z."""
    return Matrix((x, y, z)).transposed().to_quaternion()


def animate(job: dict, points: np.ndarray, progress: np.ndarray, views: list, route, plane) -> None:
    scene = bpy.context.scene
    frames = len(progress)

    camera_data = bpy.data.cameras.new("Camera")
    camera_data.sensor_fit = "AUTO"  # the angle applies to the longer side, as in camera.py
    camera_data.angle = float(FOV)
    camera_data.clip_start, camera_data.clip_end = 0.01, 100
    camera = add_object("Camera", camera_data)
    scene.camera = camera
    camera.rotation_mode = plane.rotation_mode = "QUATERNION"

    previous = None
    step = max(1, round(CAMERA_KEY_S * job["fps"]))
    for frame in sorted({*range(0, frames, step), frames - 1}):
        view = views[frame]
        camera.location = view.position
        quat = rotation(view.right, view.up, -view.forward)
        if previous is not None:
            quat.make_compatible(previous)
        camera.rotation_quaternion = previous = quat
        camera.keyframe_insert("location", frame=frame + 1)
        camera.keyframe_insert("rotation_quaternion", frame=frame + 1)

    last, previous = len(points) - 1, None
    axis = np.arange(len(points))
    positions = np.stack([np.interp(np.array(progress) * last, axis, points[:, k]) for k in range(3)], axis=1)
    departure, arrival = job["intro_frames"], frames - 1 - job["outro_frames"]
    add_pins(job, points, positions[:arrival + 1], views[:arrival + 1])
    heading = unit(np.cross([0.0, 0.0, 1.0], points[0]) + 1e-9)  # only used if the route starts vertically
    for frame, (p, position) in enumerate(zip(progress, positions)):
        i = int(round(p * last))
        normal = unit(position)
        tangent = unit(points[min(i + 8, last)] - points[max(i - 8, 0)])
        # Altitude is exaggerated, so damp the climb angle to keep the attitude plausible.
        climb = tangent.dot(normal)
        level = tangent - climb * normal
        pitch = 0.3 * np.arcsin(np.clip(climb, -1, 1))
        if np.linalg.norm(level) > 1e-6:
            heading = unit(level)
        forward = heading * np.cos(pitch) + normal * np.sin(pitch)
        right = unit(np.cross(forward, normal))
        up = np.cross(right, forward)
        # Sizes follow the camera distance so that plane and line stay readable at any zoom. A standing plane keeps its size.
        dist = float(np.linalg.norm(views[frame].position - position))
        size = 0.022 * float(np.linalg.norm(views[min(max(frame, departure), arrival)].position - position))
        # A bit in front of the route and the ground, which would cut into the plane otherwise.
        plane.location = position + 2.5 * size * unit(views[frame].position - position)
        quat = rotation(right, forward, up)
        if previous is not None:
            quat.make_compatible(previous)
        plane.rotation_quaternion = previous = quat
        plane.scale = (size,) * 3
        for path in ("location", "rotation_quaternion", "scale"):
            plane.keyframe_insert(path, frame=frame + 1)
        route.bevel_factor_end = float(p)
        route.bevel_depth = min(0.0016 * dist, 0.006)
        route.keyframe_insert("bevel_factor_end", frame=frame + 1)
        route.keyframe_insert("bevel_depth", frame=frame + 1)

    # Sun behind and beside the camera position at the arrival: the route is lit, the globe keeps some shading.
    final = views[arrival]
    direction = unit(unit(final.position) + 0.35 * final.up - 0.35 * final.right)
    if job["airports"]:  # on short routes further to the side, which makes the shadows of the pins visible
        extent = np.linalg.norm(points[-1] - points[0]) / 2
        direction = unit(-final.forward + 0.25 * final.up - np.interp(extent, (0.1, 0.5), (0.9, 0.35)) * final.right)
    sun_data = bpy.data.lights.new("Sun", "SUN")
    sun_data.energy = 3.0 * np.clip(0.9 / (direction @ unit(final.position)), 1, 1.5)  # same brightness from the side
    sun_data.use_shadow = bool(job["airports"])  # only the pins cast shadows
    sun = add_object("Sun", sun_data)
    sun.rotation_mode = "QUATERNION"
    sun.rotation_quaternion = Vector(direction).to_track_quat("Z", "Y")


def setup_output(scene: bpy.types.Scene, job: dict) -> None:
    render = scene.render
    render.resolution_x, render.resolution_y = job["width"], job["height"]
    render.resolution_percentage = 100
    render.fps = job["fps"]
    settings = render.image_settings
    if hasattr(settings, "media_type"):
        settings.media_type = "IMAGE"
    settings.file_format = "PNG"
    settings.color_mode = "RGB"
    settings.compression = 15
    scene.view_settings.view_transform = "Standard"
    scene.frame_start, scene.frame_end = 1, job["frames"]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("job", type=Path, nargs="?")
    parser.add_argument("--probe", choices=("eevee", "cycles"), help="only print the device for this engine")
    parser.add_argument("--still", type=Path, help="render a single frame to this PNG")
    parser.add_argument("--frame", type=int, help="frame for --still, default: last")
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:])
    if args.probe:
        log(f"DEVICE {json.dumps(asdict(find_device(args.probe)))}")
        return
    job = json.loads(args.job.read_text())
    points, progress = np.array(job["points"]), np.array(job["progress"])

    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    setup_engine(scene, job)
    setup_output(scene, job)
    add_sky(scene, job["stars"])
    add_earth(job["earth"])
    views = job_views(job)
    add_atmosphere(views)
    animate(job, points, progress, views, add_route(points), add_plane(**job["plane"]))

    if args.still:
        scene.frame_set(args.frame or job["frames"])
        scene.render.filepath = str(args.still.resolve())
        bpy.ops.render.render(write_still=True)
        return

    total, started = job["frames"], time.monotonic()
    done = 0

    def on_write(*_):
        nonlocal done
        done += 1
        log(f"FRAME {done}/{total}")

    bpy.app.handlers.render_write.append(on_write)
    out = args.job.resolve().parent / "frames"
    out.mkdir(exist_ok=True)
    scene.render.filepath = str(out / "####")
    bpy.ops.render.render(animation=True)
    elapsed = time.monotonic() - started
    log(f"RENDERED {done} frames in {elapsed:.1f} s ({elapsed / max(done, 1):.2f} s/frame)")
    if done != total:
        raise RuntimeError(f"Nur {done} von {total} Frames gerendert.")


if __name__ == "__main__":
    main()
