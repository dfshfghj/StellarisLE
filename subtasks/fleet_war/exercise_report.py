"""Summarize actual on-field forces at first combat exit for the defensive exercises."""
import json
from pathlib import Path
import sys

from .command import mobile
from .learning import lines


def summarize(paths):
    rows = []
    for path in paths:
        for own, enemy in zip(lines(path/"daily_observations.jsonl"),
                              lines(path/"teacher.jsonl"), strict=True):
            if own["day"] != enemy["day"]:
                raise ValueError("different observation dates")
            friends = [f for f in own["snapshot"]["fleets"] if mobile(f)]
            foes = [f for f in enemy["fleets"] if mobile(f)]
            if not rows:
                front = {f["system_id"] for f in friends}
                home = {s["system_id"] for s in own["snapshot"]["systems"] if s["owner"] == own["snapshot"]["country_id"]}
                front |= {v for s in own["snapshot"]["systems"] if s["system_id"] in home for v in s["lanes"]}
            def force(fleets):
                field = [f for f in fleets if f["system_id"] in front]
                return dict(ships=sum(f["ships"] for f in field),
                            power=round(sum(f["power"] for f in field), 2))
            row = dict(day=own["day"], ours=force(friends), raid=force(foes),
                       fighting=sorted({f["system_id"] for f in friends+foes
                                        if f["in_combat"] and f["system_id"] in front}))
            if rows and row["day"] != rows[-1]["day"] + 1:
                raise ValueError("non-contiguous daily samples")
            rows.append(row)
    first = next((i for i,r in enumerate(rows) if r["fighting"]), None)
    end = next((r for r in rows[first+1:] if not r["fighting"]), None) if first is not None else None
    return dict(start=rows[0], first_contact=rows[first] if first is not None else None,
                first_exit=end, last=rows[-1])


if __name__ == "__main__":
    print(json.dumps(summarize([Path(p) for p in sys.argv[1:]])))
