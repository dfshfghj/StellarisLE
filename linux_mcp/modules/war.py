"""War status read.

Wars have no memory-database RVA in the bridge, so this tool does not read
memory directly: it asks the Engine API for an observation and returns the `war`
block the controller builds from CRelation's war list + CWar fields.

The verdict is the engine's own, not a force comparison: CPeaceOffer::AcceptOffer
writes the winning side (CWar+0x136 defender_victory / +0x137 attacker_victory)
and CWar::OnEnd then sets +0x138 (ended); a status quo peace leaves both victory
flags clear. Because CWar::ToBeKilled() reaps an ended war almost immediately,
pass the war ids from earlier calls in `war_ids` and the controller replays them
straight from the CWar database (`tracked_wars` in the reply).
"""
from __future__ import annotations

from ..jsonrpc import ToolError


def register(server, link=None):
    def handler(args):
        from ..engine_action_adapter import _client

        cid = args.get("country_id")
        if not isinstance(cid, int):
            cid = None
        war_ids = args.get("war_ids") or []
        try:
            war_ids = [int(w) for w in war_ids]
        except (TypeError, ValueError):
            raise ToolError("war_ids must be a list of integers")
        try:
            client = _client()
            if cid is None:
                hello = client.hello()
                cid = hello.get("player_country_id")
            if cid in (None, 0xFFFFFFFF):
                raise ToolError("no player country (front end?)")
            obs = client.observe([int(cid)], war_ids=war_ids)
        except ToolError:
            raise
        except Exception as e:  # EngineError and socket problems both land here
            raise ToolError(str(e))
        for country in obs.get("countries") or []:
            if country.get("country_id") != cid:
                continue
            war = country.get("war") or {"at_war": False, "count": 0, "wars": []}
            out = {"success": True, "country_id": cid, "day": obs.get("day")}
            out.update(war)
            out["tracked_wars"] = [
                w for w in (obs.get("tracked_wars") or [])
                if w.get("present") or w.get("war_id") in war_ids
            ]
            return out
        raise ToolError("country %s is not present in the observation" % cid)

    server.add_tool(
        "stellaris_get_war_status",
        "Reports the player's wars: which side we are on (attacker/defender), our war "
        "exhaustion, every opponent's exhaustion, and the engine's own result once a war is "
        "over (ended / attacker_won / defender_won / outcome_for_us = win|loss|draw). Pass the "
        "war ids from earlier replies in war_ids to keep reading a war after the game reaps "
        "it; those come back in tracked_wars.",
        {"type": "object",
         "properties": {"country_id": {"type": "integer"},
                        "war_ids": {"type": "array", "items": {"type": "integer"}}},
         "additionalProperties": False},
        handler)