"""Fixed host worker. Only finite, bounded offsets to existing pose attributes."""

import json
import math
import subprocess
import sys
from pathlib import Path


def validate(edits):
    if not isinstance(edits, list) or not 1 <= len(edits) <= 24000:
        raise ValueError("Expected bounded Blender edit list")
    for item in edits:
        dense = set(item) == {"mesh", "view", "channel", "offsets"}
        if not dense and set(item) != {"mesh", "view", "center", "sigma", "delta"}:
            raise ValueError("Unknown Blender edit field")
        if item["view"] not in (
            "front",
            "front_right",
            "right",
            "back_right",
            "back",
            "back_left",
            "left",
            "front_left",
        ):
            raise ValueError("Unknown angle")
        if not isinstance(item["mesh"], str) or not item["mesh"]:
            raise ValueError("Missing mesh")
        if dense:
            if item["channel"] not in ("turn", "turn_half", "chroma"):
                raise ValueError("Unknown channel")
            if not isinstance(item["offsets"], list) or not item["offsets"]:
                raise ValueError("Empty corrective")
            bound = 1.0 if item["channel"] == "chroma" else 0.03
            for index, x, y, z in item["offsets"]:
                if (
                    type(index) is not int
                    or index < 0
                    or any(
                        type(t) not in (int, float) or not math.isfinite(t) or abs(t) > bound
                        for t in (x, y, z)
                    )
                ):
                    raise ValueError("Invalid corrective")
            continue
        for name in ("center", "sigma", "delta"):
            v = item[name]
            if (
                not isinstance(v, list)
                or len(v) != 3
                or any(type(t) not in (int, float) or not math.isfinite(t) for t in v)
            ):
                raise ValueError("Expected finite 3-vector")
        if min(item["sigma"]) <= 0 or max(map(abs, item["delta"])) > 0.03:
            raise ValueError("Invalid influence or displacement")


def apply(path, edits):
    from astrally.blender_bridge.runner import resolve_blender

    validate(edits)
    recipe = path.with_name("edits.json")
    recipe.write_text(json.dumps(edits, allow_nan=False))
    subprocess.run(
        [
            resolve_blender(),
            "-b",
            "--factory-startup",
            "--disable-autoexec",
            "--python-exit-code",
            "1",
            "-P",
            str(Path(__file__).resolve()),
            "--",
            str(path),
        ],
        cwd=path.parent,
        check=True,
        stdout=subprocess.PIPE,
    )
    path.with_name("edited.blend").replace(path)


if __name__ == "__main__":
    import bpy
    import numpy as np

    path = Path(sys.argv[-1])
    edits = json.loads(path.with_name("edits.json").read_text())
    validate(edits)
    bpy.ops.wm.open_mainfile(filepath=str(path), load_ui=False, use_scripts=False)
    for item in edits:
        mesh = bpy.context.scene.objects[item["mesh"]].data
        key = item.get("channel", "turn") + "_" + item["view"]
        attr = mesh.attributes.get(key)
        if (
            key.startswith("chroma_")
            and item["mesh"].startswith(("Lid ink ", "Lashes."))
            and "Pigment" not in mesh.color_attributes
        ):
            mat = mesh.materials[0]
            base = mat.node_tree.nodes.get("Emission")
            if not base:
                raise ValueError("Missing ink material")
            colors = np.tile(
                np.asarray(base.inputs[0].default_value, dtype=np.float32),
                (len(mesh.vertices), 1),
            )
            layer = mesh.color_attributes.new(name="Pigment", type="FLOAT_COLOR", domain="POINT")
            layer.data.foreach_set("color", colors.ravel())
            mesh.materials[0] = bpy.data.materials["Pigment"]
            obj = bpy.context.scene.objects[item["mesh"]]
            tint = obj.modifiers.new("Ink hue", "NODES")
            tint.node_group = bpy.data.node_groups["Mio • iris sector response"]
        if attr is None and (key.startswith("turn_") or "Pigment" in mesh.color_attributes):
            attr = mesh.attributes.new(key, "FLOAT_VECTOR", "POINT")
        if attr is None:
            raise ValueError("Missing material channel")
        if attr.domain != "POINT" or attr.data_type != "FLOAT_VECTOR":
            raise ValueError("Not a registered vertex pose")
        v = np.empty((len(mesh.vertices), 3), np.float32)
        delta = np.empty_like(v)
        mesh.vertices.foreach_get("co", v.ravel())
        attr.data.foreach_get("vector", delta.ravel())
        if "offsets" in item:
            offsets = np.asarray(item["offsets"])
            ids = offsets[:, 0].astype(int)
            if len(np.unique(ids)) != len(ids) or ids.max() >= len(v) or ids.min() < 0:
                raise ValueError("Invalid vertex list")
            delta[ids] += offsets[:, 1:]
        else:
            q = (v + delta - item["center"]) / item["sigma"]
            delta += np.exp(-0.5 * (q * q).sum(1))[:, None] * item["delta"]
        attr.data.foreach_set("vector", delta.ravel())
    bpy.ops.wm.save_as_mainfile(filepath=str(path.with_name("edited.blend")))
