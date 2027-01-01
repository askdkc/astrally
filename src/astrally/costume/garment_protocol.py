"""Shared by Astrally and Blender's standard-library-only playback check."""

import json
import subprocess


def packet(settings, layers, body, audit, cols=0, playback=None):
    """Use the original rest shapes and pin targets even on measured playback."""

    def numbers(values):
        return " ".join(map(str, values))

    def vectors(rows):
        return " ".join(numbers(row) for row in rows)

    count = len(layers[0]["samples"])
    yield numbers(
        [
            int(audit),
            count,
            settings["rate"],
            settings["substeps"],
            settings["iterations"],
            len(layers),
            int(bool(body)),
            cols,
            settings["max_pin_m"],
            settings["max_strain"],
            settings["clearance_m"],
            settings["body_clearance_m"],
        ]
    )
    meshes = [*layers, body] if body else layers
    for k, mesh in enumerate(meshes):
        yield numbers([len(mesh["samples"][0]), len(mesh["triangles"])])
        yield vectors(mesh.get("rest") or mesh["samples"][0])
        yield vectors(mesh["triangles"])
        if k < len(layers):
            yield numbers([len(mesh["pins"]), *mesh["pins"]])
            yield numbers(settings["fabrics"][k])
    for mesh in meshes:
        yield vectors(mesh["samples"][0])
    for i in range(count):
        for layer in layers:
            targets = layer.get("targets")
            yield vectors(
                targets[i]
                if targets is not None
                else (layer["samples"][i][v] for v in layer["pins"])
            )
        if body:
            yield vectors(playback[i][-1] if playback is not None else body["samples"][i])
        if audit:
            for k, layer in enumerate(layers):
                yield vectors(playback[i][k] if playback is not None else layer["samples"][i])


def contact_status(row, swept=False):
    suffix = "_swept" if swept else ""
    if any(row["swept" if swept else "hits"]) or any(row["thickness" + suffix]):
        return "penetration"
    if any(row["below_target" + suffix]):
        return "below_target"
    return "pass"


def contact_summary(rows):
    def minima(key):
        return [
            min((r[key][i] for r in rows if r[key][i] is not None), default=None) for i in range(3)
        ]

    statuses = {contact_status(row, swept) for row in rows for swept in (False, True)}
    status = next((v for v in ("penetration", "below_target", "pass") if v in statuses), None)
    return dict(
        order=["body", "layers", "self"],
        intervals=max(0, len(rows) - 1),
        status=status,
        minimum_m=minima("minimum_m"),
        gap_m=minima("gap_m"),
        **{
            key: [sum(r[key][i] for r in rows) for i in range(3)]
            for key in ("thickness", "thickness_swept", "below_target", "below_target_swept")
        },
    )


def replay(engine, settings, layers, body, playback, expected=None):
    """Independently audit cache or evaluated Blender coordinates without solving."""
    count = len(layers[0]["samples"])
    if len(playback) != count:
        raise ValueError("incomplete garment playback")
    proc = subprocess.run(
        [engine],
        input="\n".join(packet(settings, layers, body, True, playback=playback)),
        capture_output=True,
        text=True,
        timeout=3600,
    )
    if proc.returncode:
        raise ValueError(f"garment playback failed: {proc.stderr.strip()[:500]}")
    rows = []
    for i, line in enumerate(proc.stdout.splitlines()):
        row = json.loads(line)
        if row["index"] != i or i >= count or any(row["thickness"] + row["thickness_swept"]):
            raise ValueError("invalid garment playback or thickness violation")
        if expected is not None and any(
            row[key] != expected[i][key]
            for key in (
                "hits",
                "swept",
                "thickness",
                "thickness_swept",
                "below_target",
                "below_target_swept",
                "minimum_m",
                "gap_m",
                "pin",
                "strain",
            )
        ):
            raise ValueError(f"garment playback metrics differ at sample {i}")
        del row["xyz"]
        rows.append(row)
    if len(rows) != count:
        raise ValueError("incomplete garment replay")
    return contact_summary(rows)
