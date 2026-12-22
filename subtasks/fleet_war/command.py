"""Shared visible action space for the demonstration and graph policies."""
from .visibility import MILITARY_CLASSES
from .policy import _distances


def mobile(f):
    return f["ship_class"] in MILITARY_CLASSES and f["ships"] > 0


def choices(snapshot, fleet):
    start = fleet["system_id"]
    if active_move(fleet) is not None:
        return {}
    graph = {s["system_id"]: s["lanes"] for s in snapshot["systems"]}
    if fleet["in_combat"] or fleet["in_ftl"] or start not in graph:
        return {}
    return {s: d for s, d in _distances(graph, start).items() if d and s in graph}


def active_move(fleet):
    return next((order.get("ref_id") for order in fleet.get("orders", [])
                 if order.get("type") == "move_fleet" and order.get("executing")), None)


def defend(snap, cid, enemy, fleet, options):
    """Concentrate co-located mobile fleets against a reachable border threat."""
    home = {s["system_id"] for s in snap["systems"] if s["owner"] == cid}
    border = {v for s in snap["systems"] if s["system_id"] in home for v in s["lanes"]}
    threats = {}
    for contact in snap["visible_enemies"]:
        sid = contact["system_id"]
        if mobile(contact) and contact["owner_id"] == enemy and sid in home | border:
            threats[sid] = threats.get(sid, 0.) + contact["power"]
    here = fleet["system_id"]
    ready = sum(f["power"] for f in snap["fleets"] if mobile(f)
                and f["system_id"] == here and not f["in_ftl"] and not f["in_combat"]
                and active_move(f) is None)
    reachable = [s for s in threats if s in options and options[s] <= 2]
    if reachable:
        target = max(reachable, key=lambda s: (s in home, threats[s], -options[s]))
        if target in home or ready >= 1.05 * threats[target]:
            return target
    if here not in home:
        return min(home.intersection(options), key=options.get, default=None)
    return None


class Commander:
    def __init__(self, cfg, cid, enemy):
        self.cid, self.enemy = cid, enemy
        self.pending = {}
        self.defensive = cfg.policy == "defend"
        self.model = None
        if cfg.policy == "learned":
            from .learning import Predictor
            self.model = Predictor(cfg.checkpoint, cid, enemy)

    def decide(self, snap):
        if self.model:
            self.model.observe(snap)
        targets = {s["system_id"] for s in snap["systems"] if s["owner"] == self.enemy}
        orders, trace = [], []
        for f in snap["fleets"]:
            if not mobile(f):
                continue
            fid = f["fleet_id"]
            pending = self.pending.get(fid)
            active = active_move(f)
            if active is not None:
                trace.append(dict(fleet_id=fid, candidate="continue", target=active))
                continue
            if pending and f["system_id"] != pending[0] and snap["day"] - pending[1] < 2:
                trace.append(dict(fleet_id=fid, candidate="continue", target=pending[0]))
                continue
            self.pending.pop(fid, None)
            options = choices(snap, f)
            if not options:
                continue
            if self.model:
                dest = self.model.choose(f, options)
            elif self.defensive:
                dest = defend(snap, self.cid, self.enemy, f, options)
            else:
                dest = min(targets.intersection(options), key=lambda s: (options[s], s), default=None)
            trace.append(dict(fleet_id=fid, candidate="move" if dest is not None else "hold",
                              target=dest, options=sorted(options)))
            if dest is not None:
                orders.append(("move_fleet", [(0, self.cid), (0, fid), (0, dest), (0, 0)]))
                self.pending[fid] = (dest, snap["day"])
        return orders, trace

    def feedback(self, results):
        for result in results:
            if not result.get("accepted"):
                self.pending.pop(result["target_fleet_id"], None)
