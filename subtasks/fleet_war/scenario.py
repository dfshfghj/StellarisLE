"""Create a small defensive exercise in an isolated 2200 human-player fixture."""
import argparse
from .policy import military_fleets
from .visibility import visible_foreign_fleets, known_system_ids
from ..common.harness import GameSession


def spawn(name, n, star, angle):
    return (f'effect create_fleet = {{ name = "{name}" effect = {{ set_owner = prev '
            f'while = {{ count = {n} create_ship = {{ random_existing_design = corvette }} }} '
            f'set_fleet_stance = aggressive set_location = {{ target = event_target:{star} '
            f'distance = 130 angle = {angle} }} }} }}')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--friend", type=int, required=True)
    ap.add_argument("--foe", type=int, required=True)
    ap.add_argument("--name", required=True)
    ap.add_argument("--reload-base", action="store_true")
    ap.add_argument("--toggle-ai", action="store_true", help="Toggle once per fresh process for scripted raids")
    args = ap.parse_args()
    s = GameSession(speed=5)
    if args.reload_base:
        from .branching import load_branch
        load_branch(s, "save games/unitednationsofearth_-15512622/2200.01.11.sav")
    if s.cur_day != 792010 or s.hello()["player_country_id"] != 0:
        raise ValueError("requires fresh isolated 2200.01.11 player 0 fixture")
    s.console("communications")
    if args.toggle_ai:
        s.console("ai")
    s.console("effect capital_scope = { solar_system = { system_star = { save_global_event_target_as = fw_home } random_neighbor_system = { system_star = { save_global_event_target_as = fw_gate } } } }")
    s.console(spawn("Reserve", args.friend, "fw_home", 40) +
              " last_created_fleet = { save_global_event_target_as = fw_reserve }")
    s.advance(2)
    s.console("war 0 1 wg_humiliation")
    s.advance(2)
    s.console("play 1")
    s.advance(1)
    s.console(spawn("Raid", args.foe, "fw_gate", 240) +
              " last_created_fleet = { save_global_event_target_as = fw_raid }")
    s.advance(1)
    s.console("effect event_target:fw_raid = { auto_follow_fleet = { target = event_target:fw_reserve attack_fleet = yes } }")
    s.console("play 0")
    s.advance(1)
    both = s.observe([0, 1])
    for fleets in (military_fleets(both[0]), military_fleets(both[1]), visible_foreign_fleets(both[0])):
        print([(f["fleet_id"], f["system_id"], f["ship_count"]) for f in fleets], flush=True)
    print("known", len(known_system_ids(both[0])), "war", both[0]["war"]["at_war"], flush=True)
    if not both[0]["war"]["at_war"] or min(len(military_fleets(both[c])) for c in (0, 1)) < 2:
        raise RuntimeError("exercise setup failed")
    print(s.ec.savegame(args.name), flush=True)


if __name__ == "__main__":
    main()
