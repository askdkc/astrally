"""Editable rest-pose tailoring for Astrally's Blender Studio female cage.

Patterns are in millimetres. Rings run from hem to neckline, starting at centre
front. The panels, facings, welts and hardware remain separate editable objects.
"""

import math

import bpy
import numpy as np

TAU = math.tau


def _cloth(name, rgb, roughness, *, metallic=0.0, weave=0.0):
    mat = bpy.data.materials.new(name)
    mat.diffuse_color = (*rgb, 1)
    mat.use_nodes = True
    tree = mat.node_tree
    shader = tree.nodes.get("Principled BSDF")
    shader.inputs["Base Color"].default_value = (*rgb, 1)
    shader.inputs["Roughness"].default_value = roughness
    shader.inputs["Metallic"].default_value = metallic
    if weave:
        shader.inputs["Specular IOR Level"].default_value = 0.245
        shader.inputs["Sheen Weight"].default_value = 0.036
        shader.inputs["Sheen Roughness"].default_value = 0.55
        tex = tree.nodes.new("ShaderNodeTexNoise")
        tex.location = (-660, -40)
        tex.inputs["Scale"].default_value = 540
        tex.inputs["Detail"].default_value = 2
        bump = tree.nodes.new("ShaderNodeBump")
        bump.location = (-360, -40)
        bump.inputs["Distance"].default_value = 0.00036
        bump.inputs["Strength"].default_value = weave
        tree.links.new(tex.outputs["Fac"], bump.inputs["Height"])
        tree.links.new(bump.outputs["Normal"], shader.inputs["Normal"])
    return mat


def _profile(z, station, values):
    """Piecewise cubic Hermite interpolation with monotone tangents."""
    d = np.diff(values) / np.diff(station)
    slopes = np.zeros_like(values)
    a, b = d[:-1], d[1:]
    np.divide(2 * a * b, a + b, where=a * b > 0, out=slopes[1:-1])
    slopes[0], slopes[-1] = d[0], d[-1]
    i = np.clip(np.searchsorted(station, z) - 1, 0, len(d) - 1)
    width = station[i + 1] - station[i]
    t = np.clip((z - station[i]) / width, 0, 1)
    return (
        values[i]
        + (values[i + 1] - values[i]) * t * t * (3 - 2 * t)
        + width * t * (1 - t) * ((1 - t) * slopes[i] - t * slopes[i + 1])
    )


def _sections(z, profile, theta, *, power=0.85, allowance=0):
    """Cut a stack of slightly squared elliptical sections, with a toe rake."""
    table = np.asarray(profile, dtype=float)
    cx, cy, a, b = [_profile(z, table[:, 0], p) for p in table.T[1:5]]
    s, c = np.sin(theta), np.cos(theta)
    x = np.sign(s) * np.abs(s) ** power * (a + allowance)
    y = -np.sign(c) * np.abs(c) ** power * (b + allowance)
    if table.shape[1] == 6:
        x -= y * np.interp(z, table[:, 0], table[:, 5])
    return np.stack(np.broadcast_arrays(x + cx, y + cy, z), axis=-1)


class _Tailor:
    def __init__(self, scale):
        self.scale = scale
        self.objects = []
        self.collection = bpy.data.collections.new("Wardrobe")
        bpy.context.scene.collection.children.link(self.collection)

    def _link(self, name, data, mat):
        ob = bpy.data.objects.new(name, data)
        self.collection.objects.link(ob)
        data.materials.append(mat)
        ob["role"] = "garment"
        self.objects.append(ob)
        return ob

    def shell(self, name, grid, mat, thickness=1.6, closed=False, smooth=1, loop=True):
        """Sewn side seam, continuous UV island with a cut on the back."""
        n, m = grid.shape[:2]
        if loop:
            grid = np.roll(grid, m // 2, axis=1)
        idx = np.arange(n * m).reshape(n, m)
        a = idx[:-1].ravel() if loop else idx[:-1, :-1].ravel()
        b = np.roll(idx[:-1], -1, axis=1).ravel() if loop else a + 1
        stride = m if loop else m - 1
        faces = np.stack([a, b, b + m, a + m], axis=1).tolist()
        verts = grid.reshape(-1, 3)
        if closed:
            verts = np.vstack((verts, grid[0].mean(0), grid[-1].mean(0)))
            for row, center in [(idx[0, ::-1], n * m), (idx[-1], n * m + 1)]:
                faces.extend([[int(row[i - 1]), int(row[i]), center] for i in range(m)])
        me = bpy.data.meshes.new(name)
        me.from_pydata((verts * self.scale).tolist(), [], faces)
        me.update()
        uv = me.uv_layers.new(name="Pattern")
        for face in me.polygons:
            face.use_smooth = True
            if face.loop_total == 4:
                j, i = divmod(face.index, stride)
                xy = [(i, j), (i + 1, j), (i + 1, j + 1), (i, j + 1)]
                for loop, (u, v) in zip(face.loop_indices, xy, strict=True):
                    uv.data[loop].uv = (u / stride, 0.6 * v / (n - 1))
            else:
                offset = 0.25 if face.index < len(faces) - m else 0.75
                for uv_idx in face.loop_indices:
                    vi = me.loops[uv_idx].vertex_index
                    t = TAU * (vi % m) / m
                    r = 0.18 if vi < n * m else 0
                    uv.data[uv_idx].uv = (offset + r * math.sin(t), 0.8 + r * math.cos(t))
        obj = self._link(name, me, mat)
        if smooth:
            mod = obj.modifiers.new("Tailored curvature", "SUBSURF")
            mod.levels = mod.render_levels = smooth
        if not closed:
            mod = obj.modifiers.new("Turned lining", "SOLIDIFY")
            mod.thickness = thickness * self.scale
            mod.offset = -1
        return obj

    def trim(self, name, path, radius, mat, cyclic=False):
        curve = bpy.data.curves.new(name, "CURVE")
        curve.dimensions = "3D"
        curve.bevel_depth = radius * self.scale
        curve.bevel_resolution = 2
        curve.use_fill_caps = True
        if "stitch" in name.lower():
            # Space editable stitches by arc length, independent of path resolution.
            row = np.asarray(path)
            if cyclic:
                row = np.concatenate([row, row[:1]])
            distance = np.r_[0, np.cumsum(np.linalg.norm(np.diff(row, axis=0), axis=1))]
            curve.bevel_depth = 0.48 * self.scale
            for a in np.arange(0.3, distance[-1] - 2.7, 3.8):
                spline = curve.splines.new("POLY")
                spline.points.add(2)
                sample = np.array([a, a + 1.35, a + 2.7])
                xyz = np.column_stack([np.interp(sample, distance, col) for col in row.T])
                xyz[1, :2] += xyz[1, :2] / max(1, np.linalg.norm(xyz[1, :2])) * 0.23
                coords = np.column_stack([xyz * self.scale, np.ones(3)])
                spline.points.foreach_set("co", coords.astype("f").ravel())
            return self._link(name, curve, self.thread)
        spline = curve.splines.new("POLY")
        spline.points.add(len(path) - 1)
        coords = np.column_stack([np.asarray(path) * self.scale, np.ones(len(path))])
        spline.points.foreach_set("co", coords.astype("f").ravel())
        spline.use_cyclic_u = cyclic
        return self._link(name, curve, mat)

    def stud(self, name, center, radius, mat):
        t = np.linspace(0, TAU, 24, endpoint=False)
        a = np.linspace(-1.48, 1.48, 12)[:, None]
        xyz = np.stack(
            np.broadcast_arrays(np.cos(a) * np.sin(t), -np.cos(a) * np.cos(t), np.sin(a)), axis=-1
        )
        return self.shell(name, center + xyz * radius, mat, closed=True, smooth=0)


# Rest-cage measurements. Front is -Y. Leave room for the chest, shoulder
# blades and underlayers rather than projecting the cloth onto the skin.
_TUNIC = [
    (709, 0, -6, 231, 176),
    (744, 0, -5, 225, 170),
    (785, 0, -2, 216, 161),
    (839, 0, 1, 203, 148),
    (902, 0, -9, 181, 131),
    (973, 0, -41, 150, 114),
    (1032, 0, -48, 135, 107),
    (1075, 0, -48, 135, 107),
    (1130, 0, -44, 147, 115),
    (1184, 0, -39, 158, 124),
    (1225, 0, -27, 166, 124),
    (1268, 0, -14, 173, 116),
    (1305, 0, -7, 178, 103),
    (1338, 0, -2, 176, 91),
    (1352, 0, 0, 169, 85),
    (1363, 0, 0, 157, 81),
    (1375, 0, -2, 135, 79),
    (1385, 0, -6, 103, 78),
    (1390, 0, -10, 90, 77),
    (1395, 0, -14, 82, 76),
    (1404, 0, -20, 74, 73),
    (1412, 0, -24, 70, 72),
]
_SLEEVE = [
    (844, 351, -42, 39, 48),
    (848, 350, -40, 39, 48),
    (876, 337, -29, 42, 48),
    (927, 308, -5, 48, 51),
    (999, 268, 17, 58, 54),
    (1025, 255, 25, 56, 51),
    (1046, 245, 30, 56, 48),
    (1112, 219, 25, 55, 51),
    (1180, 193, 19, 57, 56),
    (1230, 182, 14, 61, 61),
    (1290, 173, 7, 60, 66),
    (1327, 163, 7, 55, 59),
    (1352, 158, 6, 47, 53),
    (1367, 151, 5, 35, 39),
    (1371, 148, 5, 23, 24),
    (1372, 144, 4, 6, 6),
]
_LEG = [
    (139, 124, 41, 44, 50),
    (270, 121, 39, 62, 66),
    (341, 120, 33, 68, 69),
    (428, 112, 11, 66, 71),
    (467, 106, 1, 69, 73),
    (515, 104, -6, 69, 75),
    (606, 101, -11, 77, 91),
    (704, 99, -16, 92, 104),
    (754, 97, -9, 96, 108),
    (820, 90, 3, 91, 108),
    (884, 85, 0, 100, 125),
]
_BOOT = [
    (-3, 132, -31, 62, 137, 0.27),
    (2, 132, -31, 62, 137, 0.27),
    (18, 132, -31, 62, 137, 0.27),
    (38, 132, -29, 61, 135, 0.27),
    (47, 130, -25, 56, 129, 0.25),
    (55, 126, -13, 50, 110, 0.21),
    (64, 126, 8, 46, 82, 0.18),
    (76, 126, 24, 43, 63, 0.16),
    (102, 124, 35, 40, 54, 0.1),
    (139, 123, 41, 40, 48, 0.04),
    (212, 123, 43, 46, 51, 0.02),
    (282, 122, 40, 59, 63, 0),
    (338, 120, 37, 62, 63, 0),
    (394, 115, 25, 70, 78, 0),
    (400, 114, 23, 71, 79, 0),
]


def _trace(grid, angle):
    """Follow a seam around the editable ring surface by angular station."""
    n, m = grid.shape[:2]
    q = np.broadcast_to(np.asarray(angle), (n,)) * m / TAU
    j = np.floor(q).astype(int)
    f = (q - j)[:, None]
    i = np.arange(n)
    return grid[i, j % m] * (1 - f) + grid[i, (j + 1) % m] * f


def _ring(count):
    return np.linspace(0, TAU, count, endpoint=False)[None, :]


def _levels(profile):
    return np.array([row[0] for row in profile], float)[:, None]


def _jacket(tailor, style, cloth, edge, metal, leather, dark):
    theta = _ring(144)
    long_coat = style.get("long", True) and not style.get("skirt", True)
    low = 448 if long_coat else 737
    profile = _TUNIC
    if long_coat:
        profile = [
            (448, 0, -14, 270, 184),
            (577, 0, -10, 244, 172),
            (708, 0, -6, 223, 166),
        ] + _TUNIC[2:]
    z = np.r_[np.linspace(low, 1344, 91), np.linspace(1348, 1412, 33)][:, None]
    hem = np.clip((923 - z) / (923 - low), 0, 1) ** 2
    folds = hem * 3 * np.sin(10 * theta + z / 173) * np.sin(theta / 2)
    # Two folded vents at the end of the princess seams.
    arc = np.minimum(theta, TAU - theta)
    vent = np.clip((low + 143 - z) / 143, 0, 1)
    inset = np.exp(-(((arc - 0.661) / (0.034 + 0.053 * vent)) ** 4)) * vent
    jacket = _sections(z, profile, theta, power=0.83, allowance=folds - 14 * inset)
    if "construction" in style:
        plan = style["construction"]
        flare = np.clip(plan["hem"] / 0.226, 1, 1.09) - 1
        waist = np.clip(plan["waist"] / 0.142, 0.955, 1.05) - 1
        jacket[:, :, 0] *= 1 + flare * hem + waist * np.exp(-(((z - 1030) / 90) ** 2))
    jacket[:, :, 2] += hem * (6 - 5 * np.cos(theta)) + inset * 9
    # The collar grows out of the same shoulder yoke. Drop its front edge
    # below the chin while leaving room at the nape and trapezius.
    rise = np.clip((z - 1280) / 109, 0, 1)
    drop = rise**2 * (3 - 2 * rise) * np.maximum(0, np.cos(theta)) ** 2
    jacket[:, :, 2] -= 23 * drop * (1 - 0.73 * np.clip((z - 1389) / 23, 0, 1))
    base = int(np.argmin(abs(z[:, 0] - 1390)))
    collar = jacket[base:]
    tailor.shell("Crimson | bodice and stand", jacket, cloth, 2.4)
    tailor.trim("Bodice | turned hem", jacket[0], 1.8, edge, True)
    tailor.trim("Bodice | hem stitching", jacket[1], 0.7, edge, True)
    for sign, label in [(-1, "R"), (1, "L")]:
        angle = _profile(
            z[:, 0],
            np.array([low, low + 143, 1032, 1235, 1352, 1390]),
            np.array([0.661, 0.661, 0.405, 0.52, 0.827, 0.936]),
        )
        for stations, title in [
            (angle - 0.076 * vent[:, 0], "Princess"),
            (math.pi - angle, "Back"),
        ]:
            seam = _trace(jacket, sign * stations)[: base + 1]
            tailor.trim(title + " seam." + label, seam, 1.1, edge)
        cut = _trace(jacket, sign * (angle + 0.076 * vent[:, 0]))
        tailor.trim("Vent | bound return." + label, cut[vent[:, 0] > 0], 1.15, edge)
        yoke = np.arange(base - 17, base + 1)
        tailor.trim(
            "Shoulder | yoke." + label,
            _trace(jacket[yoke], sign * np.linspace(1.4, 0.69, len(yoke))),
            1.45,
            edge,
        )
    for index, name, radius in [
        (0, "Foot", 1.27),
        (2, "Foot stitch", 0.8),
        (-3, "Top stitch", 0.8),
        (-1, "Top", 1.55),
    ]:
        tailor.trim("Collar | " + name, collar[index], radius * 0.78, edge, True)
    amount = style.get("asymmetric", False)
    # Locate the overlap by lateral distance rather than polar angle.
    lateral = (
        _profile(
            z[:, 0],
            np.array([low, 900, 1030, 1250, 1356, 1379, 1390]),
            np.array([-10.0, -8.0, 10.0, 66.0, 94.0, 83.0, 13.0]),
        )
        if amount
        else np.zeros(len(z))
    )
    stations = np.array(
        [
            np.interp(x, row[:37, 0], theta[0, :37])
            if x >= 0
            else -np.interp(-x, row[:37, 0], theta[0, :37])
            for x, row in zip(lateral, jacket, strict=True)
        ]
    )
    line = _trace(jacket, stations)
    line[:, 1] -= 0.7
    if amount:
        tailor.trim("Jacket | closure", line[: base + 1], 1.4, edge)
        stitch = _trace(jacket, stations - 0.041)
        stitch[:, 1] -= 0.45
        tailor.trim("Jacket | overlap stitch", stitch[: base + 1], 0.82, edge)
        # Domed antique brass with a rolled rim and an integral stem.
        for i, height in enumerate(np.linspace(1330, 1126, style.get("buttons", 5))):
            row = int(np.argmin(abs(line[:, 2] - height)))
            x = line[row, 0] - 15
            angle = np.interp(x, jacket[row, :37, 0], theta[0, :37])
            sample = _trace(jacket, angle)
            point = sample[row]
            tangent = (_trace(jacket, angle + 0.025) - _trace(jacket, angle - 0.025))[row]
            tangent /= np.linalg.norm(tangent)
            normal = np.cross(tangent, sample[row + 1] - sample[row - 1])
            normal /= np.linalg.norm(normal)
            up = np.cross(normal, tangent)
            axis = np.array([-3, 1.7, 2.1, 2.4, 3.2, 4.3, 5.3, 5.7, 5.4, 5.8, 7, 7.65, 7.8])[
                :, None, None
            ]
            radius = np.array([3, 3, 4, 8.5, 9.6, 9.6, 9.35, 8.6, 8, 7.5, 5.6, 2.8, 0.8])[
                :, None, None
            ]
            circle = _ring(36)[0, :, None]
            ring = point + normal * axis + radius * (np.cos(circle) * tangent + np.sin(circle) * up)
            tailor.shell(f"Clasp {i + 1:02d}", ring, metal, closed=True)
        anchor = _trace(collar, 0)[1] + [0, -2, 4]
        if style.get("neck_jewel"):
            tailor.stud("Collar | medallion", anchor, [12, 5, 12], metal)
            tailor.stud("Collar | cabochon", anchor + [0, -3.5, 0], [9, 4.5, 9], dark)
    else:
        # A concealed, faced placket with a rolled edge on either side.
        front = line[line[:, 2] < 1350]
        offset = np.array([-12.0, -11.0, -8.0, 0.0, 8.0, 11.0, 12.0])
        panel = np.repeat(front[:, None, :], len(offset), axis=1)
        panel[:, :, 0] += offset[None, :]
        panel[:, :, 1] -= 1.95 - 0.8 * (offset[None, :] / 12) ** 2
        tailor.shell("Jacket | concealed placket", panel, cloth, 1.65, loop=False)
        for index, side in ((0, -1), (-1, 1)):
            tailor.trim("Jacket | cord", panel[:, index], 1.25, edge)
            tailor.trim("Collar | pair", _trace(collar, side * 0.082), 1.25, edge)
        anchor = _trace(collar, 0)[1] + [0, -1, 6]
        if style["neck_jewel"]:
            tailor.stud("Collar | bezel", anchor, [8, 4, 8], metal)
            tailor.stud("Collar | cabochon", anchor + [0, -2.5, 0], [6, 3.5, 6], dark)
        for i, height in enumerate(np.linspace(1336, 885, style["buttons"])):
            q = line[np.argmin(abs(z[:, 0] - height))] + [0, -3.7, 0]
            tailor.stud(f"Placket | button {i + 1:02d}", q, [8.4, 4.6, 8.4], metal)
    if style.get("frogs"):
        for i, height in enumerate([1291, 1209, 1127, 1045, 963, 881]):
            q = line[np.argmin(abs(z[:, 0] - height))].copy()
            q[1] -= 4
            _frog(tailor, q, 18, dark, f"Frog {i}")
    if style["neck_jewel"]:
        _frog(tailor, anchor + [0, -3, 0], 24, metal, "Collar knot")
    if not style.get("belt", True):
        return
    waist = np.array([987, 989, 1005, 1021, 1023])[:, None]
    belt = _sections(waist, _TUNIC, theta, power=0.76, allowance=5.5)
    tailor.shell("Waist | fitted belt", belt, edge if long_coat else leather, 3)
    for row, suffix in [(0, "bottom"), (-1, "top")]:
        tailor.trim("Belt | " + suffix, belt[row], 1.3, edge, True)
    center = _trace(belt, 0)[2] + [0, -4, 0]

    def rounded(x):
        return np.sign(x) * np.abs(x) ** 0.39

    frame = center + np.stack(
        [22 * rounded(np.sin(theta[0])), np.zeros_like(theta[0]), 16 * rounded(np.cos(theta[0]))],
        axis=1,
    )
    tailor.trim("Buckle | frame", frame, 2.1, metal, True)
    tailor.trim("Buckle | tongue", [center + [-20, 0, 0], center + [4, -2, 0]], 1.9, metal)
    tailor.stud("Buckle | pivot", center + [4, -2, 0], [3.3, 2.3, 3.3], metal)


def _frog(tailor, center, radius, mat, name):
    t = _ring(48)[0]
    for side in (-1, 1):
        loop = np.stack(
            [
                side * radius * (0.61 + 0.43 * np.cos(t)),
                1.4 * np.sin(2 * t),
                radius * 0.24 * np.sin(t),
            ],
            1,
        )
        tailor.trim(name + " | knot", center + loop, 1.9, mat, True)
    tailor.stud(name + " | bead", center + [0, -1.5, 0], [5, 4, 5], mat)


def _mirror(grid, sign):
    if sign == 1:
        return grid
    # Reverse winding too, keeping station zero in front.
    return grid[:, (-np.arange(grid.shape[1])) % grid.shape[1]] * [-1, 1, 1]


def _sleeve(tailor, sign, label, cloth, edge, metal, style):
    theta = _ring(48)
    z = np.linspace(852, 1372, 75)[:, None]
    fullness = 12 if style.get("puff") else 3
    ease = np.exp(-(((z - 935) / 69) ** 2))
    folds = ease * (fullness + 1.7 * np.sin(theta * 8 + z / 59))
    folds = folds + 1.1 * np.exp(-(((z - 1035) / 57) ** 2)) * np.cos(z / 7 + 2 * theta)
    grid = _mirror(_sections(z, _SLEEVE, theta, power=0.91, allowance=folds), sign)
    tailor.shell("Sleeve." + label, grid, cloth, closed=True)
    tailor.trim("Sleeve | welt." + label, _trace(grid, sign * 1.57)[:-3], 1.0, edge)
    cuff_z = np.array([837, 839, 844, 863, 883, 888, 890])[:, None]
    cuff = _mirror(
        _sections(cuff_z, _SLEEVE, theta, power=0.91, allowance=5 + fullness * 0.8), sign
    )
    cuff[:, :, 2] += 13 * np.sin(sign * theta) + 11 * np.cos(theta)
    # The inside return follows the angled wrist into the sleeve barrel.
    inside = cuff[-1].copy()
    mid = inside[:, :2].mean(axis=0)
    inside[:, :2] = mid + 0.74 * (inside[:, :2] - mid)
    inside[:, 2] -= 4
    tailor.shell("Wrist | cuff." + label, np.concatenate([cuff, inside[None, :, :]]), cloth, 2.5)
    for idx, k in [(0, "edge"), (2, "topstitch"), (-3, "understitch"), (-1, "fold")]:
        tailor.trim(
            "Cuff | " + k + "." + label, cuff[idx], 1.45 if idx in (0, -1) else 0.72, edge, True
        )


def _boot(tailor, sign, label, leather, sole, metal, simple):
    t = _ring(56)
    boot = _mirror(_sections(_levels(_BOOT), _BOOT, t, power=0.81), sign)
    tailor.shell("Boot | upper." + label, boot, leather, 2.2)
    sole_grid = _mirror(
        _sections(np.array([-9, -8, -6, 1, 5, 7])[:, None], _BOOT, t, power=0.81, allowance=4), sign
    )
    # Raised arch between the heel and the forefoot.
    sole_grid[:, :, 2] += 8 * np.exp(-(((sole_grid[:, :, 1] - 1) / 27) ** 2))
    tailor.shell("Boot | welt sole." + label, sole_grid, sole, closed=True)
    tailor.trim("Boot | sole seam." + label, sole_grid[-1], 1.4, leather, True)
    tailor.trim("Boot | outer seam." + label, _trace(boot, sign * 1.5)[3:], 1.25, sole)
    for z in () if simple else (136, 380):
        levels = z + np.array([-10, -8, 0, 8, 10])[:, None]
        strap = _mirror(_sections(levels, _BOOT, t, power=0.81, allowance=3), sign)
        tailor.shell("Boot | strap." + label, strap, sole, 2)
        buckle = _trace(strap, sign * 0.81)[2] + [sign * 2, -2, 0]
        loop = np.stack([sign * 9 * np.sin(t[0]), 8 * np.sin(t[0]), 9 * np.cos(t[0])], axis=1)
        tailor.trim("Boot | clasp." + label, buckle + loop, 1.8, metal, True)
        tailor.stud("Boot | rivet." + label, buckle, [3.5, 3.5, 3.5], metal)
    tailor.trim("Boot | rim." + label, boot[-1], 2.0, sole, True)


def _skirt(tailor, long, cloth, edge, accent, outer):
    t = _ring(192)
    low = 282 if long else 508
    z = np.linspace(low, 791, 53)[:, None]
    drop = (791 - z) / (791 - low)
    # Alternate knife pleats open progressively below the hip seam.
    wave = t * 20 + 0.14 * np.sin(3 * t + drop * 2)
    flare = drop**1.55
    allowance = (
        np.clip((755 - z) / 125, 0, 1)
        * (6 + 11 * drop)
        * (np.sin(wave) + 0.28 * np.sin(wave * 2 - 1))
    )
    grid = _sections(
        z,
        [
            (low, 0, -11, 276, 208),
            (670, 0, -9, 214, 154),
            (732, 0, -4, 195, 125),
            (791, 0, 1, 190, 121),
        ],
        t,
        power=0.92,
        allowance=allowance + flare * 13,
    )
    grid[:, :, 2] += flare * (3 * np.sin(wave) + 5 * np.sin(t * 3))
    tailor.shell("Skirt | sunray pleats", grid, cloth, 1.8)
    tailor.trim("Skirt | bound hem", grid[0], 2.4, edge, True)
    tailor.trim("Skirt | braid", grid[2], 1.1, accent, True)
    if outer:
        # Curved facings open from centre front, clear of the deepest pleat.
        t = np.linspace(0, TAU, 128)[None, :]
        arc = t + 0.45 * drop**2 * (1 - t / np.pi)
        panel = _sections(
            z,
            [
                (low, 0, -11, 319, 253),
                (670, 0, -9, 237, 179),
                (737, 0, -4, 198, 130),
                (791, 0, 1, 187, 118),
            ],
            arc,
            power=0.90,
        )
        panel[:, :, 2] += drop**2 * (21 + 110 * np.exp(-(((np.minimum(t, TAU - t)) / 0.34) ** 2)))
        tailor.shell("Coat | open skirt", panel, outer, 2.1, loop=False)
        tailor.trim("Coat | bias binding", panel[0], 1.8, edge)
        for i in (0, -1):
            tailor.trim("Coat | facing", panel[:, i], 1.8, edge)


def dress(body, style):
    """Build the visible neutral ensemble. Body and its armature are not modified."""
    world = np.array([tuple(body.matrix_world @ v.co) for v in body.data.vertices])
    scale = np.ptp(world[:, 2]) / 1639.32
    fit = world / scale
    if (
        abs(np.median(fit[:, 0])) > 15
        or abs(fit[:, 2].min()) > 20
        or not 385 < abs(fit[:, 0]).max() < 445
    ):
        raise ValueError("Wardrobe needs the neutral grounded female cage with lowered arms")
    tailor = _Tailor(scale)
    tailor.thread = _cloth("Vermilion | thread", (0.34, 0.036, 0.026), 0.67)
    cloth = _cloth("Lacquer red | worsted", (0.157, 0.0028, 0.0065), 0.77, weave=0.59)
    edge = _cloth("Oxide | piping", (0.084, 0.0027, 0.0056), 0.63, weave=0.20)
    dark = _cloth("Garnet | enamel", (0.16, 0.004, 0.012), 0.19, metallic=0.22)
    twill = _cloth("Ink | twill", (0.021, 0.017, 0.025), 0.58, weave=0.28)
    leather = _cloth("Cordovan | calfskin", (0.021, 0.013, 0.016), 0.33, weave=0.10)
    sole = _cloth("Sole | charcoal", (0.007, 0.006, 0.008), 0.49)
    tint = (0.53, 0.285, 0.104) if style.get("gold", True) else (0.57, 0.61, 0.66)
    metal = _cloth("Hardware | brushed", tint, 0.385, metallic=0.81)
    bottom = twill if style.get("dark_bottom", True) else cloth
    _jacket(tailor, style, cloth, edge, metal, leather, dark)
    long = style.get("long", True)
    skirt = style.get("skirt", True)
    if skirt:
        _skirt(tailor, long, bottom, edge, metal, cloth if style.get("overskirt") else None)
    for sign, label in ((1, "L"), (-1, "R")):
        _sleeve(tailor, sign, label, cloth, edge, metal, style)
        if not skirt:
            z = np.linspace(381, 780, 48)[:, None]
            t = _ring(56)
            trouser = _sections(
                z,
                _LEG,
                t,
                power=0.90,
                allowance=2 * np.cos(9 * t + z / 100) * np.sin((z - 381) * math.pi / 399),
            )
            trouser[:, :, 0] = np.maximum(1.5, trouser[:, :, 0])
            trouser = _mirror(trouser, sign)
            tailor.shell("Trousers." + label, trouser, bottom)
            tailor.trim("Trousers | outside welt." + label, _trace(trouser, sign * 1.57), 1.3, edge)
        _boot(tailor, sign, label, leather, sole, metal, simple=not skirt)
    return tailor.objects
