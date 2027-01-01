"""Build the globe scene and render it. Runs inside Blender:

blender -b --factory-startup --python-exit-code 1 --python render/scene.py -- job.json [--still out.png [--frame N]]
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

import bpy
import numpy as np
from mathutils import Matrix, Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from camera import (  # noqa: E402
    FOV, LABEL_ASPECT, LABEL_HEIGHT, camera_path, half_extent, label_boxes, label_margin, unit, visible)

CAMERA_KEY_S = 8 / 30  # seconds between camera keyframes
EARTH_QUADS = 15  # mesh faces per texture tile and direction
LABEL_DEPTH = 0.05  # labels float right in front of the camera, so the globe never cuts into them
LABEL_FADE_S = 0.3
STAR_GAMMA, STAR_GAIN = 1.5, 25.0  # the map is very dark; more contrast keeps faint stars from looking like noise


def log(message: str) -> None:
    print(message, flush=True)


# --- GPU ---------------------------------------------------------------------------------------

def eevee_renderer() -> str:
    import gpu
    try:
        gpu.init()
        return f"{gpu.platform.backend_type_get()} / {gpu.platform.renderer_get()}"
    except Exception as exc:  # no graphics context at all
        return f"none ({exc})"


def is_software(renderer: str) -> bool:
    return any(word in renderer.lower() for word in ("none", "llvmpipe", "softpipe", "lavapipe", "swrast"))


def enable_cycles_gpu() -> str | None:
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
            return f"{kind} / {', '.join(names)}"
    return None


def setup_engine(scene: bpy.types.Scene, job: dict) -> None:
    engine = job["engine"]
    if engine == "eevee":
        renderer = eevee_renderer()
        log(f"GPU EEVEE renderer: {renderer}")
        if is_software(renderer) and not job["allow_cpu"]:
            log("WARNING EEVEE has no GPU context, falling back to Cycles")
            engine = "cycles"
        else:
            ids = [e.identifier for e in bpy.types.RenderSettings.bl_rna.properties["engine"].enum_items]
            scene.render.engine = next((i for i in ids if i.startswith("BLENDER_EEVEE")), "BLENDER_EEVEE")
            scene.eevee.taa_render_samples = job["eevee_samples"]
    if engine == "cycles":
        scene.render.engine = "CYCLES"
        device = enable_cycles_gpu()
        log(f"GPU Cycles device: {device or 'none, using CPU'}")
        if device is None and not job["allow_cpu"]:
            raise RuntimeError("Keine nutzbare GPU gefunden (weder EEVEE noch Cycles). "
                               "NVIDIA-Treiber und Container Toolkit prüfen.")
        cycles = scene.cycles
        cycles.device = "GPU" if device else "CPU"
        cycles.samples = job["cycles_samples"]
        cycles.use_denoising = True
        cycles.denoiser = "OPTIX" if device and device.startswith("OPTIX") else "OPENIMAGEDENOISE"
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
    """Sphere with one material per texture tile (see app/texture.py) and a coarse one for all unseen parts.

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


def add_atmosphere() -> None:
    shell = add_sphere("Atmosphere", 1.015, 256, 128)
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


def add_plane() -> bpy.types.Object:
    """Low-poly airliner, nose +Y, up +Z, about 2 units long."""
    vertices, faces = [], []
    ring = 8
    for y, radius in ((1.0, 0.02), (0.85, 0.08), (0.6, 0.12), (-0.5, 0.12), (-1.0, 0.03)):
        for k in range(ring):
            a = 2 * np.pi * k / ring
            vertices.append((radius * np.cos(a), y, radius * np.sin(a)))
    for row in range(4):
        for k in range(ring):
            a, b = row * ring + k, row * ring + (k + 1) % ring
            faces.append((a, b, b + ring, a + ring))
    faces += [tuple(range(ring)), tuple(range(4 * ring, 5 * ring))]

    def slab(outline, offset):
        base, n = len(vertices), len(outline)
        for sign in (1, -1):
            vertices.extend(tuple(p + sign * o for p, o in zip(point, offset)) for point in outline)
        faces.append(tuple(range(base, base + n)))
        faces.append(tuple(range(base + n, base + 2 * n)))
        faces.extend((base + k, base + (k + 1) % n, base + n + (k + 1) % n, base + n + k) for k in range(n))

    for side in (1, -1):
        slab([(0, 0.3, 0), (side * 0.95, -0.25, 0.05), (side * 0.95, -0.42, 0.05), (0, -0.15, 0)], (0, 0, 0.015))
        slab([(0, -0.7, 0.03), (side * 0.36, -0.92, 0.05), (side * 0.36, -1.02, 0.05), (0, -0.95, 0.03)], (0, 0, 0.012))
    slab([(0, -0.65, 0.05), (0, -0.95, 0.42), (0, -1.07, 0.42), (0, -0.97, 0.05)], (0.012, 0, 0))

    mesh = bpy.data.meshes.new("Plane")
    mesh.from_pydata(vertices, [], faces)
    material, nodes, links, output = new_material("Plane")
    diffuse = nodes.new("ShaderNodeBsdfDiffuse")
    diffuse.inputs["Color"].default_value = (0.9, 0.9, 0.95, 1)
    fill = nodes.new("ShaderNodeEmission")
    fill.inputs["Strength"].default_value = 0.35
    add = nodes.new("ShaderNodeAddShader")
    links.new(diffuse.outputs[0], add.inputs[0])
    links.new(fill.outputs[0], add.inputs[1])
    links.new(add.outputs[0], output.inputs["Surface"])
    mesh.materials.append(material)
    obj = add_object("Plane", mesh)
    obj.visible_shadow = False
    return obj


def add_label(text: str, height: float) -> bpy.types.Object:
    """White text on a dark rounded plate, centred on the object's origin and facing +Z."""
    w, h, radius = height * LABEL_ASPECT / 2, height / 2, height * 0.3
    outline = []
    for k, (sx, sy) in enumerate(((1, 1), (-1, 1), (-1, -1), (1, -1))):
        for a in np.linspace(k, k + 1, 7) * np.pi / 2:
            outline.append((sx * (w - radius) + radius * np.cos(a), sy * (h - radius) + radius * np.sin(a), 0))
    mesh = bpy.data.meshes.new("LabelPlate")
    mesh.from_pydata(outline, [], [tuple(range(len(outline)))])
    mesh.materials.append(emission_material("LabelPlate", (0.006, 0.01, 0.025), 1))
    plate = add_object("LabelPlate", mesh)

    font = bpy.data.curves.new("Label", "FONT")
    font.body = text
    font.size = height * 0.95
    font.align_x = "CENTER"
    font.offset = height * 0.012  # slightly bolder
    font.materials.append(emission_material("Label", (1, 1, 1), 1))
    label = add_object("Label", font)
    label.parent = plate
    bpy.context.view_layer.update()
    corners = np.array(label.bound_box)
    centre = (corners.min(axis=0) + corners.max(axis=0)) / 2
    label.location = (-centre[0], -centre[1], height * 0.01)
    plate.visible_shadow = label.visible_shadow = False
    return plate


def animate_labels(job: dict, points: np.ndarray, views: list, camera) -> None:
    """Pin the airport codes to both ends of the route, as an overlay in camera space."""
    scene = bpy.context.scene
    aspect = job["width"] / job["height"]
    half = np.array(half_extent(aspect)) * LABEL_DEPTH
    offsets = label_boxes(views[-1], points, aspect)[0]
    labels = list(zip(job["labels"], (0, -1), offsets))
    if job["labels"][0] == job["labels"][1]:  # round trip
        labels = labels[:1]
    matrices = []  # the interpolated camera differs slightly from `views` between its keyframes
    for frame in range(len(views)):
        scene.frame_set(frame + 1)
        matrices.append(np.array(camera.matrix_world.inverted()))
    for text, end, offset in labels:
        label = add_label(text, float(2 * half.min() * LABEL_HEIGHT))
        label.parent = camera
        # Hidden behind the globe -> shrink to nothing instead of popping.
        shown = np.array([float(visible(view, points[end][None])[0]) for view in views])
        window = 2 * round(LABEL_FADE_S * job["fps"] / 2) + 1
        size = np.convolve(np.pad(shown, window // 2, mode="edge"), np.ones(window) / window, mode="valid")
        for frame, (matrix, scale) in enumerate(zip(matrices, size)):
            x, y, z = (matrix @ np.append(points[end], 1))[:3]
            if z < 0:
                label.location = (-x / z * LABEL_DEPTH, -y / z * LABEL_DEPTH + offset[1] * half[1], -LABEL_DEPTH)
            label.scale = (max(scale, 1e-4) if z < 0 else 1e-4,) * 3
            label.keyframe_insert("location", frame=frame + 1)
            label.keyframe_insert("scale", frame=frame + 1)


def rotation(x, y, z):
    """Quaternion for an object whose local axes point along x, y, z."""
    return Matrix((x, y, z)).transposed().to_quaternion()


def animate(job: dict, points: np.ndarray, progress: np.ndarray, route, plane) -> None:
    scene = bpy.context.scene
    frames = len(progress)
    aspect = job["width"] / job["height"]
    views = camera_path(points, progress, aspect, label_margin(aspect) if job.get("labels") else 0.8)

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
    if job.get("labels"):
        animate_labels(job, points, views, camera)

    last, previous = len(points) - 1, None
    heading = unit(np.cross([0.0, 0.0, 1.0], points[0]) + 1e-9)  # only used if the route starts vertically
    axis = np.arange(len(points))
    for frame, p in enumerate(progress):
        position = np.array([np.interp(p * last, axis, points[:, k]) for k in range(3)])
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
        # Sizes follow the camera distance so that plane and line stay readable at any zoom.
        dist = float(np.linalg.norm(views[frame].position - position))
        size = 0.022 * dist
        plane.location = position + up * size * 0.15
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

    # Sun behind and beside the final camera position: the route is lit, the globe keeps some shading.
    final = views[-1]
    direction = unit(unit(final.position) + 0.35 * final.up - 0.35 * final.right)
    sun_data = bpy.data.lights.new("Sun", "SUN")
    sun_data.energy = 3.0
    sun_data.use_shadow = False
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
    parser.add_argument("job", type=Path)
    parser.add_argument("--still", type=Path, help="render a single frame to this PNG")
    parser.add_argument("--frame", type=int, help="frame for --still, default: last")
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:])
    job = json.loads(args.job.read_text())
    points, progress = np.array(job["points"]), np.array(job["progress"])

    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    setup_engine(scene, job)
    setup_output(scene, job)
    add_sky(scene, job["stars"])
    add_earth(job["earth"])
    add_atmosphere()
    animate(job, points, progress, add_route(points), add_plane())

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


main()
