"""Validate a recorded fleet_war smoke without reconnecting to the engine."""
import argparse
import json
from pathlib import Path

import torch

from .command import active_move
from .learning import HORIZONS, Predictor, episode, lines, mobile


def check(demo, live, checkpoint):
    frames = episode(demo)
    assert frames and (frames[-1][1] == -1).all(), "future labels beyond end"
    assert any(t > 0 for _, _, cmds in frames for _, _, t in cmds)
    assert not (live/"teacher.jsonl").exists()
    run = next(lines(live/"daily_observations.jsonl"))["snapshot"]
    meta = json.loads((live/"run.json").read_text())
    net = Predictor(checkpoint, meta["player_country"], meta["enemy_country"])
    net.observe(run)
    # Node memory follows system IDs when the graph changes order.
    first = net.state[1].clone()
    reverse = Predictor(checkpoint, net.cid, net.enemy)
    reverse.observe(dict(run, systems=run["systems"][::-1]))
    torch.testing.assert_close(first, reverse.state[1].flip(0), atol=1e-5, rtol=1e-5)
    rows = list(lines(live/"daily_observations.jsonl"))
    forecasts = list(lines(live/"forecasts.jsonl"))
    assert len(rows) == len(forecasts)
    for row, forecast in zip(rows, forecasts):
        assert row["day"] == forecast["day"]
        known = set(row["snapshot"]["known_system_ids"])
        for horizon in HORIZONS:
            top = forecast["top_systems"][str(horizon)]
            assert top and all(f["system_id"] in known and 0 <= f["score"] <= 1 for f in top)
    moves = [r for r in lines(live/"order_results.jsonl") if r["action"] == "move_fleet"]
    assert moves and all(r["accepted"] for r in moves)
    by_day = {r["day"]: r["snapshot"] for r in rows}
    for r in moves:
        fid = r["target_fleet_id"]
        def fleet(day):
            return next(f for f in by_day[day]["fleets"] if f["fleet_id"] == fid)
        assert active_move(fleet(r["day"])) is None
        assert active_move(fleet(r["day"]+1)) == r["params"][2]["value"]
    route = sorted({f["system_id"] for row in rows for f in row["snapshot"]["fleets"]
                    if mobile(f) and 0 <= f["system_id"] < 0xFFFFFFFF})
    print("passed", len(rows), "days,", len(moves), "accepted moves, systems", route)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    for key in ("demo", "live", "checkpoint"):
        ap.add_argument(key, type=Path)
    args = ap.parse_args()
    check(args.demo, args.live, args.checkpoint)
