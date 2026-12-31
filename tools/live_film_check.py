"""Run or replay a director-authorized production with the installed live roles."""

import argparse
import json
from pathlib import Path

from astrally.movie.project import read_json
from astrally.production import automatic, live_sessions, supervision


def check(root, go=None, budget=7):
    plan = supervision.Plan.model_validate(read_json(root / "job.json"))
    if not plan.studio or plan.studio.kind != "film":
        raise ValueError("Requires an existing pinned film job")
    result = automatic.produce(root, go=go, budget=budget)
    history = root / "history"
    board = read_json(history / "board/lock.json")
    calls = list(board["sessions"]["calls"])
    stages = []
    for path in sorted(history.glob("r[0-9]*/result.json")):
        row = read_json(path)
        calls.extend(row["sessions"])
        stages.append(
            dict(
                revision=row["id"],
                stage=row["stage"],
                scores=row["inspection"]["measurements"],
                checks=row["review"]["checks"] if row["review"] else None,
            )
        )
    live_sessions.check(calls, [c["role"] for c in calls])
    if result["status"] == "candidate" and (
        len(result["passed"]) != len(plan.stages)
        or not all(
            any(
                r["stage"] == stage and r["checks"] and set(r["checks"].values()) == {"pass"}
                for r in stages
            )
            for stage in plan.stages
        )
    ):
        raise ValueError("Incomplete film review")
    return dict(result=result, stages=stages, calls=calls)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--go", help="Operator's digest after human board review")
    parser.add_argument("--budget", type=int, default=7)
    args = parser.parse_args()
    response = check(args.root.resolve(strict=True), args.go, args.budget)
    print(json.dumps(response, indent=2, ensure_ascii=False))
    raise SystemExit(0 if response["result"]["status"] == "candidate" else 1)
