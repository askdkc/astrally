"""Offline contact sheet with measured point pairs and the actual rotation captures."""

import json
import shutil
from pathlib import Path

from astrally.movie.project import read_json, sha256

from .regions import ORBIT


def review(out, pack, root):
    report = read_json(out / "reopened/shape.json")
    summary = read_json(out / "report.json")
    refs = out / "references"
    refs.mkdir()
    for key, cam in pack.views.items():
        target = refs / f"{key}.png"
        shutil.copyfile(cam.reference.resolve(root), target)
        if sha256(target) != cam.reference.sha256:
            raise ValueError("Changed reference")
    policy = read_json(out / "guard.json")
    data = dict(
        primary=policy["primary_passed"],
        supplemental=policy["supplemental_passed"],
        blockers=policy["blockers"],
        whole=policy["whole"],
        failures=summary["below_target"],
        views=report["views"],
        initial=read_json(out / "initial/shape.json")["views"],
        points={key: cam.features for key, cam in pack.views.items()},
        origin=report["origins"],
        angles={k: cam.yaw for k, cam in pack.views.items()},
        orbit=ORBIT,
        blocked=summary["texture_blocked"],
        count=summary["incompatible_tracks"],
        digest=report["source_sha256"],
    )
    encoded = json.dumps(data, ensure_ascii=True, allow_nan=False).replace("<", "\\u003c")
    page = Path(__file__).with_suffix(".html").read_text(encoding="utf8")
    (out / "index.html").write_text(page.replace("REPORT_JSON", encoded), encoding="utf8")
