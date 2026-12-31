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
        shader.inputs["Sheen Weight"].default_value = 0.14
        shader.inputs["Sheen Roughness"].default_value = 0.55
        tex = tree.nodes.new("ShaderNodeTexNoise")
        tex.location = (-660, -40)
        tex.inputs["Scale"].default_value = 720
        tex.inputs["Detail"].default_value = 2
        bump = tree.nodes.new("ShaderNodeBump")
        bump.location = (-360, -40)
        bump.inputs["Distance"].default_value = 0.00022
        bump.inputs["Strength"].default_value = weave
        tree.links.new(tex.outputs["Fac"], bump.inputs["Height"])
        tree.links.new(bump.outputs["Normal"], shader.inputs["Normal"])
    return mat


def _sections(z, profile, theta, *, power=0.85, allowance=0):
    """Cut a stack of slightly squared elliptical sections, with a toe rake."""
    table = np.asarray(profile, dtype=float)
    cx, cy, a, b = [np.interp(z, table[:, 0], p) for p in table.T[1:5]]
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
    (709, 0, -4, 204, 128),
    (714, 0, -4, 204, 128),
    (775, 0, 2, 199, 128),
    (840, 0, 7, 188, 126),
    (910, 0, -12, 177, 123),
    (968, 0, -41, 155, 113),
    (1013, 0, -51, 138, 100),
    (1065, 0, -48, 131, 106),
    (1115, 0, -45, 139, 111),
    (1178, 0, -40, 157, 124),
    (1220, 0, -28, 164, 123),
    (1260, 0, -14, 178, 120),
    (1295, 0, -8, 194, 107),
    (1320, 0, -3, 195, 92),
    (1340, 0, 0, 187, 84),
    (1354, 0, 0, 163, 79),
    (1366, 0, 0, 143, 78),
    (1377, 0, -5, 113, 76),
    (1387, 0, -11, 90, 75),
    (1390, 0, -12, 82, 73),
]
_COLLAR = [
    (1348, 0, -5, 94, 86),
    (1350, 0, -5, 93, 86),
    (1372, 0, -9, 87, 81),
    (1391, 0, -17, 79, 76),
    (1406, 0, -22, 69, 72),
    (1408, 0, -22, 69, 72),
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
    (1349, 158, 6, 45, 49),
    (1359, 148, 5, 32, 35),
    (1361, 133, 5, 15, 16),
    (1362, 127, 4, 5, 6),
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
    theta = _ring(96)
    long_coat = style.get("long", True) and not style.get("skirt", True)
    low = 448 if long_coat else 709
    profile = _TUNIC
    if long_coat:
        profile = [
            (448, 0, -14, 270, 184),
            (452, 0, -14, 269, 183),
            (577, 0, -10, 241, 160),
            (708, 0, -6, 218, 141),
            (805, 0, 5, 198, 133),
        ] + _TUNIC[3:]
    z = np.unique(np.r_[np.arange(low, 1390, 9), _levels(profile).ravel()])[:, None]
    hem = np.clip((931 - z) / (931 - low), 0, 1) ** 2
    h = z + hem * (5 + 4 * np.cos(theta) if long_coat else 28 + 20 * np.cos(theta))
    folds = hem * (7 if long_coat else 4) * np.sin(10 * theta + z / 173) * np.sin(theta / 2)
    jacket = _sections(h, profile, theta, power=0.76, allowance=folds)
    # Turn the neck edge into the facing, below its bound upper edge.
    jacket[-1, :, :2] = jacket[-1, :, :2] * [0.86, 0.85]
    tailor.shell("Crimson | bodice", jacket, cloth)
    tailor.trim("Bodice | turned hem", jacket[0], 1.9, edge, True)
    for sign, label in [(-1, "R"), (1, "L")]:
        for base, title in [(0.56, "Princess"), (math.pi - 0.54, "Back")]:
            seam = _trace(jacket, sign * (base + 0.042 * np.cos(z[:, 0] / 85)))
            tailor.trim(title + " seam." + label, seam, 0.95, edge)
    # The high collar sweeps down at the throat, with a framed edge.
    collar_z = _levels(_COLLAR)
    notch = np.clip((collar_z - 1384) / 24, 0, 1) * 10 * np.exp(-((np.sin(theta / 2) / 0.105) ** 2))
    collar = _sections(collar_z, _COLLAR, theta, power=0.91)
    collar[:, :, 2] -= notch
    tailor.shell("Mandarin | stand", collar, cloth, 2.8)
    for index, name in [(0, "Foot"), (-1, "Top")]:
        tailor.trim("Collar | " + name, collar[index], 1.65, edge, True)
    stitch = collar[-1].copy()
    stitch[:, 2] -= 4
    stitch[:, :2] *= 1.027
    tailor.trim("Collar | thread", stitch, 0.48, edge, True)
    amount = 0.58 if style.get("asymmetric") else 0
    line = _trace(jacket, amount * np.exp(-(((z[:, 0] - 1196) / 130) ** 2)))
    line[:, 1] -= 1
    if amount:
        tailor.trim("Jacket | closure", line, 1.85, edge)
        tailor.trim("Collar | facing", _trace(collar, 0), 2.2, edge)
        for i, height in enumerate((1320, 1255, 1190, 1125, 1060, 955, 895)):
            center = line[np.argmin(abs(z[:, 0] - height))].copy()
            center[1] -= 1.7
            tailor.stud(f"Clasp {i + 1:02d}", center, [7, 4.2, 7], metal)
            tailor.stud(f"Enamel {i + 1:02d}", center + [0, -3, 0], [4.2, 2.6, 4.2], dark)
        anchor = _trace(collar, 0)[1] + [0, -2, 4]
        if style["neck_jewel"]:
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
    z = _levels(_SLEEVE)
    fullness = 12 if style.get("puff") else 3
    ease = np.exp(-(((z - 935) / 69) ** 2))
    folds = ease * (fullness + 1.7 * np.sin(theta * 8 + z / 59))
    folds = folds + 1.1 * np.exp(-(((z - 1035) / 57) ** 2)) * np.cos(z / 7 + 2 * theta)
    grid = _mirror(_sections(z, _SLEEVE, theta, power=0.91, allowance=folds), sign)
    tailor.shell("Sleeve." + label, grid, cloth)
    tailor.trim("Sleeve | welt." + label, _trace(grid, sign * 1.57)[:-3], 1.0, edge)
    cuff_z = np.array([844, 847, 870, 892, 896])[:, None]
    cuff = _mirror(
        _sections(cuff_z, _SLEEVE, theta, power=0.91, allowance=6 + fullness * 0.8), sign
    )
    tailor.shell("Wrist | cuff." + label, cuff, cloth, 2.5)
    for idx, k in [(0, "edge"), (-1, "fold")]:
        tailor.trim("Cuff | " + k + "." + label, cuff[idx], 1.6, edge, True)
    for row in _trace(cuff, sign * 0.66)[1:-1]:
        tailor.stud("Cuff | stud." + label, row + [sign * 1, -1, 0], [4, 3, 4], edge)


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
    cloth = _cloth("Lacquer red | worsted", (0.31, 0.009, 0.017), 0.49, weave=0.34)
    edge = _cloth("Oxide | piping", (0.085, 0.003, 0.007), 0.42, weave=0.20)
    dark = _cloth("Garnet | enamel", (0.16, 0.004, 0.012), 0.19, metallic=0.22)
    twill = _cloth("Ink | twill", (0.021, 0.017, 0.025), 0.58, weave=0.28)
    leather = _cloth("Cordovan | calfskin", (0.021, 0.013, 0.016), 0.33, weave=0.10)
    sole = _cloth("Sole | charcoal", (0.007, 0.006, 0.008), 0.49)
    tint = (0.73, 0.385, 0.115) if style.get("gold", True) else (0.57, 0.61, 0.66)
    metal = _cloth("Hardware | brushed", tint, 0.265, metallic=0.88)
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
