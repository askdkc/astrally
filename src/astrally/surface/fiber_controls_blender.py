"""Transient controls in the dedicated Blender process. No startup file changes."""

import time

import bpy
import fiber_live as live
import numpy as np


class ASTRALLY_PT_fabric(bpy.types.Panel):  # noqa: N801
    bl_label = "Live fabric"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "Astrally"

    @classmethod
    def poll(cls, context):
        return "Fabric running" in context.scene

    def draw(self, context):
        layout = self.layout
        scene = context.scene
        if "Contact error" in scene:
            layout.label(text=scene["Contact error"], icon="ERROR")
        if "ThreadFit inner" in scene.objects:
            layout.label(text="Move Contact with G to shift the inner surface.")
        layout.label(text="Move Grip with G to pull.")
        for key in ("Fabric running", "Reset", "Replay", "Hold grip"):
            layout.prop(scene, f'["{key}"]', toggle=True)
        layout.separator()
        layout.label(text="Move Brush with G to mark the cloth.")
        for key in ("Cut", "Rub", "Radius UV", "Wear per second"):
            layout.prop(scene, f'["{key}"]')
        layout.label(text="Direction   0 Both   1 Warp   2 Weft")
        layout.prop(scene, '["Direction"]')


def interactive(view, session):
    scene = bpy.context.scene
    fabric = view.fabric
    uv = session["grip_uv"] or [0.5, 0.5]
    if fabric.pins[fabric.vertex(uv)]:
        uv = fabric.uv[~fabric.pins][0]
    anchor = fabric.rest[fabric.vertex(uv)]
    size = np.linalg.norm(np.ptp(fabric.rest.reshape(-1, 3), axis=0))

    def handle(name, point, style):
        obj = bpy.data.objects.new(name, None)
        scene.collection.objects.link(obj)
        obj.empty_display_type = style
        obj.empty_display_size = size * 0.055
        obj.show_in_front = True
        obj.location = point
        return obj

    grip = handle("Grip", anchor, "SPHERE")
    handle("Brush", fabric.rest[fabric.vertex((0.35, 0.65))], "CIRCLE")
    grip.select_set(True)
    bpy.context.view_layer.objects.active = grip
    for name in ("Fabric running", "Reset", "Replay", "Hold grip", "Cut", "Rub"):
        scene[name] = name in ("Fabric running", "Hold grip")
    if fabric.contact is not None:
        scene["Fabric running"] = False
        scene["Hold grip"] = session["grip_uv"] is not None
        center = fabric.contact.inner.mean(axis=0)
        handle("Contact", center, "CUBE")
    for name, default, lo, hi in (
        ("Direction", 0, 0, 2),
        ("Radius UV", 0.08, 0.001, 1.0),
        ("Wear per second", 0.5, 0.0, 10.0),
    ):
        scene[name] = default
        scene.id_properties_ui(name).update(min=lo, max=hi)
    bpy.utils.register_class(ASTRALLY_PT_fabric)
    for area in bpy.context.screen.areas:
        if area.type == "VIEW_3D":
            space = area.spaces.active
            space.clip_start = size * 0.0001
            space.region_3d.view_perspective = "CAMERA"
            space.shading.type = "RENDERED"
            space.show_region_ui = True
            space.overlay.show_floor = False
            space.overlay.show_axis_x = space.overlay.show_axis_y = False
    playback = None
    scene_id = scene.session_uid

    def update():
        nonlocal playback
        start = time.perf_counter()
        sc = bpy.context.scene
        if sc.session_uid != scene_id or "Fabric running" not in sc:
            return None
        objects = sc.objects
        if bpy.context.mode != "OBJECT" or bpy.app.is_job_running("RENDER"):
            return 0.1
        if not all(name in objects for name in ("Grip", "Brush", "Simulation", "Render")):
            return None
        if fabric.contact is not None and (
            "Contact" not in objects or "ThreadFit inner" not in objects
        ):
            fabric.contact.close()
            return None
        if sc["Reset"] or sc["Replay"]:
            if "Contact error" in sc:
                del sc["Contact error"]
            if fabric.contact is not None:
                objects["Contact"].location = center
            fabric.reset()
            view.last = None
            view.refresh()
            playback = live.controls(session) if sc["Replay"] else None
            sc["Reset"] = sc["Replay"] = sc["Cut"] = sc["Rub"] = False
            sc["Fabric running"] = playback is not None
            objects["Grip"].location = anchor
        if not sc["Fabric running"]:
            return 0.05
        if playback is not None:
            args = next(playback, None)
            if args is None:
                playback = None
                sc["Fabric running"] = False
                return 0.05
            objects["Grip"].location = anchor + args["offset_m"]
        else:
            args = dict(acceleration=session["acceleration"])
            if fabric.contact is not None:
                args["inner_offset_m"] = np.asarray(objects["Contact"].location) - center
            if sc["Hold grip"]:
                args.update(grip_uv=uv, offset_m=np.asarray(objects["Grip"].location) - anchor)
            if sc["Cut"] or sc["Rub"]:
                point = np.asarray(objects["Brush"].location)
                nearest = np.argmin(np.sum((fabric.xyz - point) ** 2, axis=-1))
                args.update(
                    brush_uv=fabric.uv.reshape(-1, 2)[nearest],
                    radius_uv=sc["Radius UV"],
                    cut=sc["Cut"],
                    abrasion_per_s=sc["Wear per second"] if sc["Rub"] else 0,
                    axis=("both", "warp", "weft")[sc["Direction"]],
                )
        try:
            view.advance(args)
        except ValueError as exc:
            sc["Fabric running"] = False
            sc["Contact error"] = str(exc)
            playback = None
            return 0.05
        if "Contact error" in sc:
            del sc["Contact error"]
        return max(0.001, view.dt - (time.perf_counter() - start))

    bpy.app.timers.register(update)
    return update
