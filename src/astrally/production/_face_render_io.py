"""Blender process-local settings for intermediate files only. Final evidence is unchanged."""

import bpy


@bpy.app.handlers.persistent
def face_render_init(scene):
    scene.render.use_persistent_data = False
    scene.render.image_settings.exr_codec = "NONE"
    scene.render.image_settings.compression = 0


bpy.app.handlers.render_init.append(face_render_init)
