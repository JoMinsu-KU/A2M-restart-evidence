"""Render an isolated mounting/shading check with Blender's CPU renderer.

blender -b -t 6 --python tools/prepare_mold_preview.py -- assets/mold/mold.usdc output.jpg
"""

from pathlib import Path
import sys

import bpy
from mathutils import Vector


def aim(obj, point):
    obj.rotation_euler = (Vector(point) - obj.location).to_track_quat("-Z", "Y").to_euler()


def softbox(name, pos, energy, width, height, color):
    data = bpy.data.lights.new(name, "AREA")
    data.energy = energy
    data.shape = "RECTANGLE"
    data.size, data.size_y = width, height
    data.color = color
    obj = bpy.data.objects.new(name, data)
    bpy.context.collection.objects.link(obj)
    obj.location = pos
    aim(obj, (-0.18, 0, 0.1))


args = sys.argv[sys.argv.index("--") + 1 :]
bpy.ops.wm.read_factory_settings(use_empty=True)
scene = bpy.context.scene
bpy.ops.wm.usd_import(
    filepath=str(Path(args[0]).resolve()),
    import_materials=True,
    import_usd_preview=True,
    import_textures_mode="IMPORT_NONE",
)
moving = bpy.data.objects.get("Moving")
if not moving:
    raise RuntimeError("Missing moving half after USD import")
moving.location.x -= 0.50
mesh_objects = [o for o in scene.objects if o.type == "MESH"]
if len(mesh_objects) != 111:
    raise RuntimeError(f"Expected 111 independent CAD bodies, got {len(mesh_objects)}")
scene.render.engine = "CYCLES"
scene.cycles.device = "CPU"
scene.cycles.samples = 18
scene.cycles.use_denoising = True
scene.render.resolution_x, scene.render.resolution_y = 1000, 640
scene.render.resolution_percentage = 100
scene.view_settings.view_transform = "AgX"
scene.world = bpy.data.worlds.new("Diffuse studio fill")
scene.world.use_nodes = True
scene.world.node_tree.nodes["Background"].inputs["Color"].default_value = (0.17, 0.19, 0.22, 1)
scene.world.node_tree.nodes["Background"].inputs["Strength"].default_value = 0.42
softbox("Key", (1.6, -1.5, 2.2), 160, 2.0, 1.2, (1, 0.95, 0.88))
softbox("Fill", (-1.4, -1.0, 0.7), 100, 1.4, 0.7, (0.80, 0.89, 1))
softbox("Rim", (-0.4, 1.1, 1.7), 180, 1.8, 0.55, (0.85, 0.93, 1))
bpy.ops.mesh.primitive_plane_add(size=200, location=(0, 0, -0.381))
mat = bpy.data.materials.new("Neutral backdrop")
mat.use_nodes = True
mat.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = (0.035, 0.045, 0.055, 1)
mat.node_tree.nodes["Principled BSDF"].inputs["Roughness"].default_value = 0.76
bpy.context.object.data.materials.append(mat)
bpy.ops.object.camera_add(location=(1.18, -2.55, 1.20))
camera = bpy.context.object
camera.data.lens = 55
aim(camera, (-0.28, 0.015, 0.080))
scene.camera = camera
scene.render.image_settings.file_format = "JPEG"
scene.render.image_settings.quality = 92
scene.render.filepath = str(Path(args[1]).resolve())
bpy.ops.render.render(write_still=True)
