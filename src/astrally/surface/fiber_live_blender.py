"""Isolated Eevee worker. No installed add-on or embedded auto-run code."""

import hashlib
import json
import sys
import time
from pathlib import Path

import bpy
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import fiber_blender as base  # noqa: E402
import fiber_live as live  # noqa: E402
from materials_blender import Graph  # noqa: E402


def holes(obj):
    tree = bpy.data.node_groups.new("Open broken cells", "GeometryNodeTree")
    for side in ("INPUT", "OUTPUT"):
        tree.interface.new_socket(name="Geometry", in_out=side, socket_type="NodeSocketGeometry")
    src = tree.nodes.new("NodeGroupInput")
    field = tree.nodes.new("GeometryNodeInputNamedAttribute")
    field.data_type = "BOOLEAN"
    field.inputs["Name"].default_value = "ruptured"
    delete = tree.nodes.new("GeometryNodeDeleteGeometry")
    delete.domain = "FACE"
    end = tree.nodes.new("NodeGroupOutput")
    src.location, field.location, end.location = (-240, 0), (-240, -200), (260, 0)
    tree.links.new(src.outputs[0], delete.inputs["Geometry"])
    tree.links.new(field.outputs["Attribute"], delete.inputs["Selection"])
    tree.links.new(delete.outputs[0], end.inputs[0])
    mod = obj.modifiers.new(tree.name, "NODES")
    mod.node_group = tree
    obj.modifiers.move(len(obj.modifiers) - 1, 1)  # cut before inward Solidify


def optics(mat):
    group = mat.node_tree.nodes["Astrally optical stack"].node_tree
    graph = Graph(group)
    shader = group.nodes["Surface substrate"]

    def field(name):
        node = graph.node("ShaderNodeAttribute", name)
        node.attribute_name = name
        return node.outputs["Fac"]

    wear, compression = field("wear"), field("compression")
    for key, driving, amount in (("Roughness", wear, 0.25), ("Sheen Weight", compression, 0.4)):
        socket = shader.inputs[key]
        graph.put(
            socket,
            graph.math("MINIMUM", 1, graph.add(socket.default_value, graph.mul(driving, amount))),
        )
    # Mix outside the optical group so transmission thins with the backing too.
    tree = mat.node_tree
    graph = Graph(tree)
    loss = graph.add(graph.mul(field("strain"), 0.65), graph.mul(field("wear"), 0.55))
    clear = graph.node("ShaderNodeBsdfTransparent", "Open weave")
    mixed = graph.mix(
        tree.nodes["Astrally optical stack"].outputs[0],
        clear.outputs[0],
        graph.math("MINIMUM", 0.93, loss),
        "Stretch and wear",
    )
    graph.put(tree.nodes["Material output"].inputs["Surface"], mixed)


def thread_material(role, job):
    if role.startswith("Stitch"):
        return base.thread_material(role, job)
    mat = bpy.data.materials.new("Live / " + role)
    mat.use_nodes = True
    params = job["material"]["parameters"]
    bsdf = mat.node_tree.nodes["Principled BSDF"]
    bsdf.inputs["Base Color"].default_value = (*params["base_color_linear"], 1)
    bsdf.inputs["Roughness"].default_value = params["roughness"]
    bsdf.inputs["Sheen Weight"].default_value = params["sheen_weight"]
    return mat


def rebuild(obj, cuts, fields, rest):
    sizes, ids, idx, lift = cuts.fragments(fields)
    batch = cuts.batch
    data = bpy.data.hair_curves.new(batch.role)
    if len(sizes):
        data.add_curves(sizes.tolist())
        uv = batch.uv.reshape(-1, 2)[idx]
        xyz = base.position(rest, uv, True)
        data.position_data.foreach_set("vector", np.ascontiguousarray(xyz, np.float32).ravel())
        base.write_attribute(data, "astrally_id_bits", ids, "INT", "CURVE")
        base.write_attribute(data, "radius", batch.radius_m.ravel()[idx])
        base.write_attribute(data, "root_to_tip", batch.along.ravel()[idx])
        base.rest_attrs(data, uv, lift)
    old = obj.data
    data.materials.append(old.materials[0])
    obj.data = data
    if not old.users:
        bpy.data.hair_curves.remove(old)
    return len(sizes), len(idx)


class View:
    def __init__(self, job, session):
        self.fabric = live.Fabric(job, live.Response(**session["response"]), session["backend"])
        self.dt = 1 / session["fps"]
        base.setup(job, live=True)
        scene = bpy.context.scene
        scene.render.engine = "BLENDER_EEVEE"
        scene.render.fps = session["fps"]
        scene.render.resolution_x = scene.render.resolution_y = 768
        scene.camera.data.ortho_scale *= 0.68
        scene.render.film_transparent = False
        render = scene.objects["Render"]
        sheet = render.data
        self.refine = 1 if job["lod"] == "far" else job["panel"]["render_refine"]
        for key in ("strain", "wear", "compression"):
            sheet.attributes.new(key, "FLOAT", "FACE")
        sheet.attributes.new("ruptured", "BOOLEAN", "FACE")
        holes(render)
        optics(sheet.materials[0])
        group = render.modifiers[0].node_group
        self.threads = []
        self.counts = {}
        self.last = None
        self.split = None
        self.break_count = 0
        for batch in base.textile(job):
            data = bpy.data.hair_curves.new(batch.role)
            data.materials.append(thread_material(batch.role, job))
            obj = base.object_for(batch.role, data)
            base.bind(obj, group)
            self.threads.append(
                (obj.name, live.ThreadCuts(batch, (self.fabric.rows - 1, self.fabric.cols - 1)))
            )
        self.refresh()

    def attach_contact(self, root, session, upstream):
        from fiber_threadfit import Contact, threadfit

        config = session["contact"]
        path = root / "contact.npz"
        if (
            config["commit"] != threadfit.COMMIT
            or hashlib.sha256(path.read_bytes()).hexdigest() != config["sha256"]
        ):
            raise ValueError("ThreadFit input changed")
        contact = Contact(
            self.fabric, path, upstream, session["frames"], config["gap"], config["search"]
        )
        self.fabric.contact = contact
        mesh = bpy.data.meshes.new("Inner surface")
        mesh.from_pydata(contact.inner.tolist(), [], contact.shot["inner_tri"].tolist())
        mesh.update()
        base.object_for("ThreadFit inner", mesh).hide_select = True
        bpy.context.scene["threadfit_sha256"] = config["sha256"]

    def refresh(self):
        objects = bpy.context.scene.objects
        if self.fabric.contact is not None:
            inner = objects["ThreadFit inner"].data
            inner.vertices.foreach_set("co", self.fabric.contact.inner.ravel())
            inner.update()
        sim = objects["Simulation"].data
        sheet = objects["Render"].data
        sim.vertices.foreach_set("co", self.fabric.xyz.astype(np.float32).ravel())
        sim.update()
        fields = self.fabric.cell_fields()
        fields["ruptured"] = fields["warp"] | fields["weft"]
        for key in ("wear", "strain", "compression", "ruptured"):
            values = fields[key].repeat(self.refine, axis=0).repeat(self.refine, axis=1)
            dtype = bool if key == "ruptured" else np.float32
            sheet.attributes[key].data.foreach_set("value", values.astype(dtype).ravel())
        sheet.update()
        state = np.stack((fields["warp"], fields["weft"]))
        # An additional broken edge can isolate a piece inside an already
        # open band without changing either cell mask.
        count = np.count_nonzero(self.fabric.damage == live.FULL)
        if count != self.break_count or not np.array_equal(self.last, state):
            self.break_count = count
            removed = fields["ruptured"].repeat(self.refine, axis=0).repeat(self.refine, axis=1)
            uv = live.rim_uv(removed)
            rest = np.zeros((*uv.shape[:2], 3), np.float32)
            rest[..., :2] = uv
            sheet.attributes["rest_uv"].data.foreach_set("vector", rest.ravel())
            sheet.update()
            fields["split"] = self.fabric.split_cells()
            for name, cuts in self.threads:
                if self.last is not None:
                    index = {"Warp": 0, "Weft": 1}.get(name)
                    if index is not None and np.array_equal(
                        self.last[index] | self.split, state[index] | fields["split"]
                    ):
                        continue
                    if index is None and np.array_equal(self.last.any(axis=0), fields["ruptured"]):
                        continue
                self.counts[name] = rebuild(objects[name], cuts, fields, self.fabric.rest)
            self.last = state
            self.split = fields["split"]

    def advance(self, args):
        self.fabric.step(self.dt, **args)
        self.refresh()


def capture(root, view, session):
    times = []
    contact = view.fabric.contact
    trace = []
    pins = view.fabric.pins
    for args in live.controls(session):
        start = time.perf_counter()
        view.advance(args)
        bpy.context.view_layer.update()
        times.append((time.perf_counter() - start) * 1000)
        if contact is not None:
            trace.append(contact.last)
        if not np.array_equal(view.fabric.xyz[pins], view.fabric.rest[pins]):
            raise RuntimeError("pin drift")
    target = str(root / "panel.blend")
    bpy.ops.wm.save_as_mainfile(filepath=target, compress=True)
    bpy.ops.wm.open_mainfile(filepath=target, load_ui=False, use_scripts=False)
    scene = bpy.context.scene
    deps = bpy.context.evaluated_depsgraph_get()
    sim = base.get_positions(scene.objects["Simulation"].data)
    np.testing.assert_array_equal(sim, view.fabric.xyz.reshape(-1, 3).astype(np.float32))
    opened = int(view.last.any(axis=0).sum())
    if contact is not None:
        np.testing.assert_array_equal(
            base.get_positions(scene.objects["ThreadFit inner"].data), contact.inner
        )
        if contact.active_faces != 2 * (len(contact.cells) - opened):
            raise RuntimeError("contact and display disagree on the opening")
    render = scene.objects["Render"]
    faces = len(render.data.polygons) - opened * view.refine**2
    actual = render.evaluated_get(deps).data
    keep = ~view.last.any(axis=0)
    borders = np.pad(keep, 1)
    rims = sum(np.count_nonzero(np.diff(borders, axis=i)) for i in (0, 1)) * view.refine
    if len(actual.polygons) != faces * 2 + rims:
        raise RuntimeError("unexpected shell topology after reopening")
    grid = sim.reshape(view.fabric.xyz.shape)
    normals = np.empty_like(grid)
    scene.objects["Simulation"].data.vertices.foreach_get("normal", normals.ravel())
    error = 0.0
    fields = view.fabric.cell_fields()
    fields["split"] = view.fabric.split_cells()
    for name, cuts in view.threads:
        curves, points = view.counts[name]
        data = scene.objects[name].evaluated_get(deps).data
        if (len(data.curves), len(data.points)) != (curves, points):
            raise RuntimeError(f"curve topology changed: {name}")
        if points:
            _, _, idx, lift = cuts.fragments(fields)
            uv = cuts.batch.uv.reshape(-1, 2)[idx]
            direction = base.position(normals, uv, True)
            direction /= np.maximum(np.linalg.norm(direction, axis=1, keepdims=True), 1e-12)
            target_xyz = base.position(grid, uv, True) + direction * lift[:, None]
            diff = np.linalg.norm(base.get_positions(data) - target_xyz, axis=1).max()
            if not diff <= 3e-6:
                raise RuntimeError(f"thread attachment failed: {name} {diff} m")
            error = max(error, float(diff))
    scene.render.image_settings.file_format = "PNG"
    scene.render.filepath = str(root / "preview.png")
    bpy.ops.render.render(write_still=True)
    report = dict(
        blender=bpy.app.version_string,
        backend=session["backend"],
        frames=len(times),
        reopened=True,
        max_attachment_error_m=error,
        max_update_ms=max(times),
        mass_kg=view.fabric.mass_kg,
        broken_edges=int((view.fabric.damage == live.FULL).sum()),
        opened_cells=opened,
        remaining_quads=faces,
        curves_and_points=view.counts,
        median_update_ms=float(np.median(times)),
        p95_update_ms=float(np.percentile(times, 95)),
    )
    if contact is not None:
        report["threadfit"] = dict(
            **session["contact"],
            rebuilds=contact.rebuilds,
            steps=trace,
            contact_breaks=sum(t["contact_breaks"] for t in trace),
            worst_residual_m=max(t["residual_m"] for t in trace),
        )
    (root / "observed.json").write_text(json.dumps(report, indent=2, allow_nan=False))


def main(root):
    job, session = (json.loads((root / name).read_bytes()) for name in ("job.json", "session.json"))
    view = View(job, session)
    if "contact" in session:
        view.attach_contact(root, session, Path(sys.argv[-2]))
    if bpy.app.background:
        try:
            capture(root, view, session)
        finally:
            if view.fabric.contact is not None:
                view.fabric.contact.close()
    else:
        from fiber_controls_blender import interactive

        interactive(view, session)


if __name__ == "__main__":
    main(Path(sys.argv[-1]))
