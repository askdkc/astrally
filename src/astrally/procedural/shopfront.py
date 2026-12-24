"""A street-facing timber facade, with its centre at grade and its front towards -Y."""

from typing import Literal

from PIL import Image
from pydantic import Field

from astrally.direct.shot import Asset
from astrally.movie.project import Record

from .shapes import Mesh


class TextureSet(Record):
    base_color: Asset
    roughness: Asset
    normal_gl: Asset
    repeat_m: float = Field(gt=0.001, le=1000)

    def maps(self):
        return (self.base_color, self.roughness, self.normal_gl)

    def check(self, root):
        sizes = set()
        for asset in self.maps():
            with Image.open(asset.resolve(root), formats=["PNG", "JPEG"]) as image:
                sizes.add(image.size)
                if asset is self.normal_gl and not {"R", "G", "B"}.issubset(image.getbands()):
                    raise ValueError("normal_gl requires RGB channels")
                image.load()
        if len(sizes) != 1:
            raise ValueError("texture set maps must have matching dimensions")


class Shopfront(Record):
    type: Literal["architecture.shopfront"]
    bays: Literal[3, 5, 7] = 3
    textures: dict[Literal["timber", "stone", "tile", "plaster"], TextureSet] = {}


def _eaves(timber, tile, width, detail):
    # Project the course edges along the same roof fall as the supporting deck.
    def pitch(mesh, x, y, z, size, bevel, lip=0):
        start = len(mesh.vertices)
        if detail:
            mesh.chamfered_box((x, y, z), size, bevel)
        else:
            mesh.box((x, y, z), size)
        for v in mesh.vertices[start:]:
            v[2] += 0.48 * v[1] + lip * (0.5 - (v[1] - y) / size[1])

    pitch(timber, 0, -0.68, 3.61, (width, 1.26, 0.085), 0.009)
    if not detail:
        pitch(tile, 0, -0.71, 3.695, (width, 1.32, 0.085), 0.009)
        return
    count = round(width / 0.21)
    step = width / count
    for i in range(count):
        x = -width / 2 + (i + 0.5) * step
        for row in range(5):
            y = -1.235 + row * 0.264
            # The lower lip laps the head of the previous course by 36 mm.
            pitch(tile, x, y, 3.666, (step - 0.003, 0.30, 0.032), 0.004, lip=0.035)
            # Tapered cover courses bridge the longitudinal joints.
            if i:
                seam = x - step / 2
                a, b = y - 0.15, y + 0.15
                tile.stem((seam, a, 3.717 + 0.48 * a), (seam, b, 3.69 + 0.48 * b), 0.06, 0.046, 16)
        if i % 2 == 0:
            pitch(timber, x, -0.7, 3.51, (0.079, 1.23, 0.126), 0.006)


def shopfront(g, s):
    timber, stone, tile, plaster, paper = (Mesh() for _ in range(5))
    span = 2.1
    width = span * s.bays
    half = width / 2

    def part(mesh, center, size, bevel=0.008):
        if g.detail:
            mesh.chamfered_box(center, size, bevel)
        else:
            mesh.box(center, size)

    part(plaster, (0, 0.16, 2.0), (width, 0.32, 3.40))
    part(stone, (0, 0.065, 0.15), (width + 0.4, 0.59, 0.3), 0.018)
    part(stone, (0, -0.47, 0.085), (2.28, 0.49, 0.17), 0.016)
    part(timber, (0, -0.117, 2.68), (width + 0.38, 0.25, 0.24))
    part(timber, (0, -0.096, 3.26), (width + 0.38, 0.20, 0.17))
    for i in range(s.bays + 1):
        x = i * span - half
        # Seat the foot 10 mm into the plinth, clear of the wall and sill planes.
        part(stone, (x, -0.068, 0.44), (0.33, 0.31, 0.3), 0.016)
        part(timber, (x, -0.063, 1.575), (0.206, 0.23, 1.97))
        part(timber, (x, -0.08, 2.99), (0.18, 0.18, 0.38))
        # Butt against the post and beam instead of sharing their cap faces.
        part(timber, (x, -0.6575, 2.88), (0.158, 0.975, 0.16))
        part(timber, (x, -0.366, 2.73), (0.19, 0.248, 0.14))
    for i in range(s.bays):
        x = (i + 0.5) * span - half
        door = i == s.bays // 2
        sill = 0.3475 if door else 1.06
        top = 2.47
        mid = (top + sill) / 2
        part(paper, (x, -0.035, mid), (1.83, 0.057, top - sill))
        for z in (sill, top):
            part(timber, (x, -0.085, z), (1.9, 0.17, 0.095))
        if not g.detail:
            continue
        if not door:
            for j in range(3):
                part(stone, (x + (j - 1) * 0.63, -0.073, 0.46), (0.621, 0.22, 0.316), 0.013)
            part(stone, (x, -0.057, 0.649), (1.91, 0.27, 0.061))
        for j in range(13):
            wide = j in (0, 6, 12)
            part(
                timber,
                (x + (j - 6) * 0.15, -0.091, mid),
                (0.073 if wide else 0.024, 0.067, top - sill),
                0.003,
            )
        for z in (sill + 0.23, top - 0.23, top - 0.34, mid):
            part(timber, (x, -0.133, z), (1.84, 0.028, 0.034), 0.003)
    part(timber, (0, -1.0, 3.005), (width + 0.62, 0.125, 0.09))
    _eaves(timber, tile, width + 0.66, g.detail)

    for name, mesh, color, rough, surface in (
        ("timber", timber, [0.21, 0.068, 0.028], 0.5, "timber"),
        ("plaster", plaster, [0.78, 0.64, 0.44], 0.87, "plaster"),
        ("stone", stone, [0.33, 0.32, 0.27], 0.79, "stone"),
        ("tile", tile, [0.065, 0.085, 0.105], 0.46, "tile"),
    ):
        mesh.register(g, name, color, roughness=rough, surface=surface)
        if maps := s.textures.get(name):
            g.prototypes[name]["textures"] = maps.model_dump()
        g.place(name, (0, 0, 0))
    paper.register(g, "paper", [0.93, 0.68, 0.34], emission=0.53)
    g.place("paper", (0, 0, 0))
