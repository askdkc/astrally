"""Generate a small directional contact test. No painted damage or brush cuts."""

import argparse
from pathlib import Path

import numpy as np

from astrally.surface import fiber_panel
from astrally.surface.fiber_live import Fabric
from astrally.surface.fiber_threadfit import triangles


def generate(root):
    root.mkdir(parents=True, exist_ok=False)
    fabric_panel = root / "cotton"
    fiber_panel.init(fabric_panel, "cotton")
    fabric = Fabric(fiber_panel.compile_panel(fabric_panel))
    outer = fabric.rest.reshape(-1, 3)
    center = fabric.rest[fabric.vertex((0.5, 0.5))]
    corners = np.array([[-1, -1, 0], [1, -1, 0], [1, 1, 0], [-1, 1, 0]]) * 0.0006
    # Approach, a fast strike on sample 21, then withdraw.
    height = np.r_[np.linspace(-0.001, 0.0004, 20), np.linspace(0.0026, -0.001, 20)]
    inner = center + corners[None] + height[:, None, None] * [0, 0, 1]
    shape = (len(height), *outer.shape)
    np.savez(
        root / "impact.npz",
        frame_ids=np.arange(1, len(height) + 1),
        inner_xyz=inner,
        inner_tri=[[0, 1, 2], [0, 2, 3]],
        outer_xyz=np.broadcast_to(outer, shape),
        outer_tri=triangles(fabric.pins.shape).reshape(-1, 3),
        escape_xyz=np.broadcast_to([0.0, 0.0, 1.0], shape),
    )
    fiber_panel.save(
        root / "impact.json",
        dict(
            version="astrally.fabric-live/1",
            frames=len(height),
            fps=60,
            response=dict(weft_limit=0.14, warp_limit=0.14),
        ),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    generate(parser.parse_args().out)
