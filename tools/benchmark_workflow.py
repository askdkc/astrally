"""Run on both checkouts with the same Python, Lispect, Z3 and guides."""

import argparse
import hashlib
import json
import statistics
import tempfile
import timeit
from pathlib import Path

from astrally.direct.shot import Asset
from astrally.docs.production import production_root, skill_paths
from astrally.face.workflow import messages
from astrally.master.gate import messages as master_messages
from astrally.movie.project import fingerprint, sha256
from astrally.production import gates, supervision, transitions
from astrally.scripts.cel_law import verify_program


def measure(fn, loops=1, digest=fingerprint):
    expected = digest(fn())
    samples = timeit.repeat(fn, number=loops, repeat=5)
    if digest(fn()) != expected:
        raise ValueError("Unstable workflow result")
    return dict(ns=round(statistics.median(samples) * 1e9 / loops), digest=expected)


def compare(before, after):
    if before.keys() != after.keys():
        raise ValueError("Mismatched workflow cases")
    claims = []
    for name, row in after.items():
        old = before[name]
        if row["digest"] != old["digest"]:
            raise ValueError(f"Changed result: {name}")
        prior = old["ns"]
        if type(prior) is not int or not 0 < prior < 2**63:
            raise ValueError("Invalid baseline time")
        row["before_ns"] = prior
        row["speedup"] = round(prior / row["ns"], 3)
        claims.append(
            f"(defthm faster-{name} ((n i64)) (requires (= n {prior})) (< {row['ns']} n))"
        )
    program = "\n".join(claims)
    proof = verify_program(program, len(claims), subject="workflow medians")
    return dict(results=after, proof=proof, program=program)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory).resolve()
        revision = root / "revision"
        revision.mkdir()
        for i in range(200):
            (revision / str(i)).write_bytes(bytes([i]) * 256)
        panel = root / "panel"
        panel.write_bytes(bytes(range(256)) * 32768)
        asset = Asset(file=panel.name, sha256=sha256(panel))
        payload = dict(stage=13, phase=10, files={str(i): asset.sha256 for i in range(2000)})
        guidance = production_root()

        def read_panel():
            if hasattr(asset, "read_verified"):
                raw = asset.read_verified(root)
            else:
                raw = asset.resolve(root).read_bytes()
                if hashlib.sha256(raw).hexdigest() != asset.sha256:
                    raise ValueError("Changed panel")
            return raw

        def signatures():
            return gates._messages(payload), messages(payload), master_messages(payload)

        results = {
            "transition": measure(lambda: transitions.evaluate("strategy", 1, 3, 1, 0)),
            "policy": measure(lambda: verify_program(transitions.source(), 7)),
            "routing": measure(lambda: supervision.route("Create a CG model and animate it"), 100),
            "guides": measure(
                lambda: [str(p.relative_to(guidance)) for p in skill_paths(guidance).values()], 50
            ),
            "revision": measure(lambda: supervision.files(revision), 5),
            "signatures": measure(signatures, 5),
            "panel": measure(read_panel, 5, lambda raw: hashlib.sha256(raw).hexdigest()),
        }
        if args.baseline:
            results = compare(json.loads(args.baseline.read_text()), results)
        print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
