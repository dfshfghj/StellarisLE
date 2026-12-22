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

    policy: str = "scripted"
    checkpoint: str = ""
    engage_ratio: float = 1.15        # attack only with this much power advantage
    retreat_ratio: float = 0.55       # disengage below this share of enemy power
    allow_split: bool = False         # split a fleet when overwhelmingly stronger
    split_ratio: float = 2.5
    min_split_ships: int = 8

    use_emergency_ftl: bool = True    # abandon a losing fight instead of feeding it
    use_cloak: bool = True            # cloak a fleet that has to sit near a stronger enemy
    use_jump_drive: bool = True       # take the jump drive on long hauls
    jump_min_hops: int = 3            # lane hops from which a jump is worth its cooldown

    # R01-R08 / A01-A03 / E01-E02
    target_war_id: int = 0            # 0 = bind the war between player and enemy
    objective_systems: list[int] = field(default_factory=list)
    memory_days: int = 5              # stale contact memory window (never targeted)
    teacher_truth: bool = True        # log enemy truth separately from policy input
    omniscient: bool = False          # offline tests only; default policy is own-visible
    init_save: str = ""               # save fixture after setup, before decisions
    save_path: str = ""               # optional path hint/result for init save
    branch_save: str = ""             # save a branch at episode end
    load_save: str = ""               # load this branch before the first decision
    resume_state: str = ""            # branch_state.json to restore memory/war ids
    branch_id: str = ""
    rng_mode: str = "save_state"      # save_state (reproducible) | resample
    sample_id: str = ""
    verify_ai_lock: bool = True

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
    ap.add_argument("--policy", default="scripted", choices=("scripted", "hold", "advance", "defend", "learned"))
    ap.add_argument("--checkpoint", default="", help="Graph policy weights for --policy learned")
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
    ap.add_argument("--target-war-id", type=int, default=0,
                    help="bind the episode to this war id (0 = war between player and enemy)")
    ap.add_argument("--objective-system", type=int, action="append", default=[],
                    dest="objective_systems", help="script-designated objective system id")
    ap.add_argument("--memory-days", type=int, default=5,
                    help="days to keep stale enemy contact memory (memory is never targeted)")
    ap.add_argument("--no-teacher-truth", action="store_true",
                    help="do not write the separate enemy-truth teacher log")
    ap.add_argument("--init-save", default="", metavar="NAME",
                    help="save the fixture after setup, before the first decision")
    ap.add_argument("--save-path", default="", metavar="PATH",
                    help="game-relative path hint for --init-save")
    ap.add_argument("--branch-save", default="", metavar="NAME",
                    help="save a branch at the end of the episode")
    ap.add_argument("--load-save", default="", metavar="PATH",
                    help="load this save before the first decision (no setup replay)")
    ap.add_argument("--resume-state", default="", metavar="JSON",
                    help="restore branch_state.json written by an earlier run")
    ap.add_argument("--branch-id", default="")
    ap.add_argument("--rng-mode", default="save_state", choices=("save_state", "resample"),
                    help="save_state = reproducible continuation; resample = not RNG-preserving")
    ap.add_argument("--sample-id", default="")
    ap.add_argument("--no-verify-ai-lock", action="store_true",
                    help="record AI lock as unverified for this run")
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
        checkpoint=args.checkpoint,
        engage_ratio=float(args.engage_ratio),
        retreat_ratio=float(args.retreat_ratio),
        allow_split=bool(args.allow_split),
        split_ratio=float(args.split_ratio),
        min_split_ships=int(args.min_split_ships),
        use_emergency_ftl=not bool(args.no_emergency_ftl),
        use_cloak=not bool(args.no_cloak),
        use_jump_drive=not bool(args.no_jump_drive),
        jump_min_hops=max(1, int(args.jump_min_hops)),
        target_war_id=int(args.target_war_id),
        objective_systems=[int(x) for x in (args.objective_systems or [])],
        memory_days=max(0, int(args.memory_days)),
        teacher_truth=not bool(args.no_teacher_truth),
        init_save=str(args.init_save),
        save_path=str(args.save_path),
        branch_save=str(args.branch_save),
        load_save=str(args.load_save),
        resume_state=str(args.resume_state),
        branch_id=str(args.branch_id),
        rng_mode=str(args.rng_mode),
        sample_id=str(args.sample_id),
        verify_ai_lock=not bool(args.no_verify_ai_lock),
        tag=str(args.tag),
        out_dir=str(args.out_dir),
    )
