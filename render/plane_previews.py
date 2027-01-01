"""Render the pictures of all aircraft for the web page. Runs inside Blender:

blender -b --factory-startup --python-exit-code 1 --python render/plane_previews.py -- app/static/planes
"""
import sys
from pathlib import Path

import bpy
import numpy as np
from mathutils import Vector

sys.path.insert(0, str(Path(__file__).resolve().parent))
from planes import PLANES  # noqa: E402
from scene import add_object, add_plane  # noqa: E402

out = Path(sys.argv[sys.argv.index("--") + 1]).resolve()
out.mkdir(parents=True, exist_ok=True)
bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
scene.render.engine = "BLENDER_EEVEE"
scene.render.resolution_x, scene.render.resolution_y = 480, 270
scene.render.film_transparent = True
scene.render.image_settings.media_type = "IMAGE"
scene.render.image_settings.file_format = "WEBP"
scene.render.image_settings.color_mode = "RGBA"
scene.render.image_settings.quality = 85
scene.view_settings.view_transform = "Standard"

camera_data = bpy.data.cameras.new("Camera")
camera_data.type = "ORTHO"
camera = scene.camera = add_object("Camera", camera_data)
view = Vector((0.75, 0.5, 0.55)).to_track_quat("Z", "Y")  # right side from ahead and above
camera.rotation_euler = view.to_euler()
right, up, back = np.array(view.to_matrix()).T
sun = add_object("Sun", bpy.data.lights.new("Sun", "SUN"))
sun.data.energy = 3.0
sun.data.use_shadow = False
sun.rotation_euler = Vector((0.5, 0.3, 1)).to_track_quat("Z", "Y").to_euler()

for model, plane in PLANES.items():
    for livery in plane.liveries:
        obj = add_plane(model, livery)
        points = np.array([vertex.co for vertex in obj.data.vertices])
        x, y = points @ right, points @ up
        camera.location = Vector((x.min() + x.max()) / 2 * right + (y.min() + y.max()) / 2 * up + 5 * back)
        camera_data.ortho_scale = 1.04 * max(np.ptp(x), np.ptp(y) * 16 / 9)
        scene.render.filepath = str(out / f"{model}-{livery}.webp")
        bpy.ops.render.render(write_still=True)
        bpy.data.objects.remove(obj)
