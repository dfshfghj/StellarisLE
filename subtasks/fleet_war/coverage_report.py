"""Audit enemy personalities, deployment, and combat coverage from engine records."""
from collections import Counter, defaultdict
import json
from pathlib import Path
import re
import sys
import zipfile

from .train_defense import audit


def personalities(save):
    with zipfile.ZipFile(save) as archive:
        data = archive.read("gamestate").decode(errors="replace")
    block = re.search(r"(?ms)^country=\s*\{(.*?)^\}", data)
    if not block:
        raise ValueError("missing country section")
    result = {}
    for match in re.finditer(r"(?ms)^\t(\d+)=\s*\{(.*?)^\t\}", block[1]):
        key = re.search(r'(?m)^\t\tpersonality="([^"]+)"', match[2])
        if key:
            result[int(match[1]) & 0xffffff] = key[1]
    return result


def main(root, save):
    types = personalities(save)
    report = defaultdict(Counter)
    for file in sorted(root.glob("def_*/result.json")):
        path = file.parent
        row = audit(path)
        meta = json.loads((path/"scenario.json").read_text())
        force = meta["initial"][1]
        title = row["mode"]
        if title == "pincer" and len({f[1] for f in force[1:]}) < 2:
            print("check lane split", path.name, flush=True)
        for name in (title, "all", "country_"+str(row["enemy"]), types.get(row["enemy"], "unknown")):
            report[name].update(episodes=1, days=row["days"], battles=int(row["combat_days"]>0),
                                unlocated_majority=int(row["unlocated_days"] > row["days"]/2))
    print(json.dumps(report, indent=2))
    (root/"coverage.json").write_text(json.dumps(dict(personalities=types, counts=report), indent=2))


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))
