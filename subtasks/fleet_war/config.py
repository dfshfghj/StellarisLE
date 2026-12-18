"""Configuration for the fleet-war subtask."""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class WarConfig:
    # -1 = whatever country the bridge reports as the player/human country
    player_country: int = -1
    enemy_country: int = 7
    war_goal: str = "wg_humiliation"
    declare_war: bool = True

    # one-off console fixture, replayed before the episode (e.g. research_all_technologies)
    setup_commands: list[str] = field(default_factory=list)

    max_days: int = 720
    # A war is reaped almost immediately after it ends (CWar::ToBeKilled is true as soon as
    # +0x138 is set), so sample daily: this is the window in which the result is readable.
    decision_days: int = 1
    sample_days: int = 3
    speed: int = 5

    policy: str = "scripted"          # scripted | hold
    engage_ratio: float = 1.15        # attack only with this much power advantage
    retreat_ratio: float = 0.55       # disengage below this share of enemy power
    allow_split: bool = False         # split a fleet when overwhelmingly stronger
    split_ratio: float = 2.5
    min_split_ships: int = 8

    use_emergency_ftl: bool = True    # abandon a losing fight instead of feeding it
    use_cloak: bool = True            # cloak a fleet that has to sit near a stronger enemy
    use_jump_drive: bool = True       # take the jump drive on long hauls
    jump_min_hops: int = 3            # lane hops from which a jump is worth its cooldown

    tag: str = ""
    out_dir: str = ""


def add_arguments(ap) -> None:
    ap.add_argument("--player-country", type=int, default=-1,
                    help="player country id (-1 = bridge reported country)")
    ap.add_argument("--enemy-country", type=int, default=7, help="enemy country id")
    ap.add_argument("--war-goal", default="wg_humiliation", help="war goal key for the fixture")
    ap.add_argument("--no-declare-war", action="store_true",
                    help="assume the war is already running")
    ap.add_argument("--setup-command", action="append", default=[], dest="setup_commands",
                    metavar="CMD", help="console command run once before the episode (repeatable)")
    ap.add_argument("--max-days", type=int, default=720)
    ap.add_argument("--decision-days", type=int, default=1,
                    help="days between two fleet orders (1 keeps the war-result window short)")
    ap.add_argument("--sample-days", type=int, default=3,
                    help="days between two battle-log samples")
    ap.add_argument("--speed", type=int, default=5)
    ap.add_argument("--policy", default="scripted", choices=("scripted", "hold"))
    ap.add_argument("--engage-ratio", type=float, default=1.15)
    ap.add_argument("--retreat-ratio", type=float, default=0.55)
    ap.add_argument("--allow-split", action="store_true")
    ap.add_argument("--split-ratio", type=float, default=2.5)
    ap.add_argument("--min-split-ships", type=int, default=8)
    ap.add_argument("--no-emergency-ftl", action="store_true",
                    help="never abandon a losing fight with emergency FTL")
    ap.add_argument("--no-cloak", action="store_true", help="never toggle fleet cloaking")
    ap.add_argument("--no-jump-drive", action="store_true",
                    help="always use lane moves, never the jump drive")
    ap.add_argument("--jump-min-hops", type=int, default=3,
                    help="lane hops from which a jump drive move is preferred")
    ap.add_argument("--tag", default="")
    ap.add_argument("--out-dir", default="", help="output directory (default: runs/fleet_war_<ts>)")


def from_args(args) -> WarConfig:
    return WarConfig(
        player_country=int(args.player_country),
        enemy_country=int(args.enemy_country),
        war_goal=str(args.war_goal),
        declare_war=not bool(args.no_declare_war),
        setup_commands=list(args.setup_commands or []),
        max_days=int(args.max_days),
        decision_days=max(1, int(args.decision_days)),
        sample_days=max(1, int(args.sample_days)),
        speed=int(args.speed),
        policy=str(args.policy),
        engage_ratio=float(args.engage_ratio),
        retreat_ratio=float(args.retreat_ratio),
        allow_split=bool(args.allow_split),
        split_ratio=float(args.split_ratio),
        min_split_ships=int(args.min_split_ships),
        use_emergency_ftl=not bool(args.no_emergency_ftl),
        use_cloak=not bool(args.no_cloak),
        use_jump_drive=not bool(args.no_jump_drive),
        jump_min_hops=max(1, int(args.jump_min_hops)),
        tag=str(args.tag),
        out_dir=str(args.out_dir),
    )