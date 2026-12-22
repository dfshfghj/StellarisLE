from __future__ import annotations

import argparse
from dataclasses import dataclass, field, asdict


@dataclass
class CombatConfig:
    out_root: str = "out/subtasks/combat"
    run_id: str | None = None
    countries: list[int] = field(default_factory=lambda: [1, 2, 3, 4])
    num_arenas: int = 0  # 0 -> len(countries); >0 reuses countries round-robin
    tech_args: str = "1 5"
    design_days: int = 6
    fleet_method: str = "balanced"  # balanced | naval_cap
    fleet_size: int = 10
    # Optional deterministic composition by ship_size, e.g. "battleship",
    # "battleship:1,corvette:1", "torpedo". Weights are shares of fleet_capacity
    # (naval-capacity points: corvette=5, frigate=8, destroyer=10, cruiser=20,
    # battleship=40). Empty keeps the legacy fleet_method behavior.
    fleet_composition: str = ""
    fleet_capacity: int = 80
    # Timed mid-battle reinforcement waves, ';'-separated. Each wave is
    # comma-separated key=value: day=N (offset from first sampled day),
    # side=attacker|defender|both, fleets=1, method=balanced|naval_cap,
    # size=10, composition=..., capacity=80, fraction=0.5, distance=..., angle=...
    reinforcements: str = ""
    # Own-country battleship template: x_artillery / x_line / none.
    # x_* clones an XL-bow battleship layout (so the EXTRA_LARGE_01 X slot is
    # present), fills the X slot and sets the chosen combat computer.
    battleship_template: str = "x_artillery"
    battleship_x_weapon: str = "ENERGY_LANCE_2"
    # Initial spawn: attackers left (180 deg), defenders right (0 deg), each side
    # spread perpendicular to the line by an angular step; distance grows per fleet.
    spawn_base_distance: int = 200
    defender_radius: int | None = None
    attacker_angle: int = 90
    relative_angle: int = 180
    spawn_distance_step: int = 8
    spawn_side_spread_step_deg: int = 30
    # Fleets per side per arena (default 1 attacker + 1 defender).  >1 spawns that many on each
    # side, e.g. 5 -> 5 attacker + 5 defender fleets in every arena (5x the fleet count).
    fleets_per_arena: int = 1
    naval_fraction: float = 0.5
    max_days: int = 300
    sample_interval: int = 1
    sample_opening: bool = False
    speed: int = 5
    # Speed used while setting the arenas up.  The engine's advance polls the day counter every
    # 5 ms, and in the empty early galaxy the sim runs fast enough to overshoot by a day at
    # speed 5, which shifts every later setup command by a day and breaks run-to-run
    # reproducibility (needed for A/B of engine patches).  Speed 1 keeps the day count exact.
    setup_speed: int = 1
    reload: bool = False
    loader_script: str = ""
    loader_timeout: int = 180
    video: str = "both"  # both | gif | mp4 | none
    fps: int = 4
    keep_raw: bool = False
    arena_position_base: int = 0
    arena_starbase_size: str = "starbase_outpost"
    spawn_days: int = 1
    record_ships: bool = True
    record_ship_attrs: bool = True
    video_max: int = 8
    video_trail_days: int = 10
    benchmark_days: int = 0
    benchmark_only: bool = False
    setup_save: str = ""
    setup_load: str = ""
    post_save: str = ""
    setup_energy: int = 999999
    setup_alloys: int = 999999
    # JSON file path or inline JSON: custom blank-template ship designs per country
    # ({"0": [{ship_size, sections, slots, core_components, ...}], "1": [...], "all": [...]})
    custom_designs: str = ""
    # Huge additive naval capacity for every participant so spawned test fleets never
    # exceed naval cap (over-cap increases ship upkeep and can trigger shortages that
    # feed back into combat).  Applied via static modifier gdf_naval_cap
    # (country_naval_cap_add = 1000, scaled by multiplier); the engine clamps final
    # naval capacity to NAVAL_CAPACITY_MAX=9999 automatically.  0 disables.
    setup_naval_cap_add: int = 1000000
    # Random dataset mode: when >= 0, create one random blank-template design per participant
    # country and hull, then build power-balanced per-arena rosters (both sides ~target capacity).
    random_designs_seed: int = -1
    # random design variants per hull per country (2-3 gives the loadout planner a real
    # design choice per arena instead of one fixed design per hull)
    random_variants: int = 1
    random_hulls: str = ("corvette,frigate,destroyer,cruiser,battleship,titan,juggernaut,"
                         "space_amoeba,space_amoeba_mother,voidworms_small,voidworms_medium,"
                         "voidworms_large,voidworms_titan,nanite_swarmer,nanite_interdictor,bio_titan")
    dataset_target_capacity: int = 200
    # optional per-arena capacity range; when max > min the loadout planner samples the
    # target capacity uniformly from [min, max] for each arena
    dataset_target_capacity_min: int = 0
    dataset_target_capacity_max: int = 0
    dataset_capacity_tolerance: float = 0.25
    dataset_power_sigma: float = 0.20
    dataset_plan_candidates: int = 24

    def to_dict(self):
        return asdict(self)


def add_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--out-root", default=CombatConfig.out_root)
    parser.add_argument("--run-id", default=None)
    parser.add_argument("--countries", default="1,2,3,4",
                        help="comma-separated enemy country ids (reused round-robin if num-arenas > len)")
    parser.add_argument("--num-arenas", type=int, default=0,
                        help="parallel battle arenas (default: len(countries))")
    parser.add_argument("--tech-args", default="1 5",
                        help="arguments after research_all_technologies")
    parser.add_argument("--design-days", type=int, default=6)
    parser.add_argument("--fleet-method", choices=["balanced", "naval_cap"], default="balanced")
    parser.add_argument("--fleet-size", type=int, default=10)
    parser.add_argument("--fleet-composition", default="",
                        help="optional ship_size composition within --fleet-capacity, e.g. "
                             "'battleship', 'battleship:1,corvette:1', 'torpedo' (frigate)")
    parser.add_argument("--fleet-capacity", type=int, default=CombatConfig.fleet_capacity,
                        help="naval-capacity points per fleet for --fleet-composition")
    parser.add_argument("--reinforcements", default="",
                        help="timed mid-battle reinforcement waves, ';'-separated: "
                             "'day=10,side=attacker,fleets=1,method=balanced,size=10,"
                             "composition=...,capacity=80,distance=...,angle=...' "
                             "(day = offset from first sampled day; side=attacker|defender|both)")
    parser.add_argument("--battleship-template", choices=["x_artillery", "x_line", "none"],
                        default=CombatConfig.battleship_template,
                        help="own-country battleship template (X-slot bow + computer)")
    parser.add_argument("--battleship-x-weapon", default=CombatConfig.battleship_x_weapon)
    parser.add_argument("--spawn-base-distance", type=int, default=CombatConfig.spawn_base_distance)
    parser.add_argument("--defender-radius", type=int)
    parser.add_argument("--attacker-angle", type=int, default=90)
    parser.add_argument("--relative-angle", type=int, default=180)
    parser.add_argument("--spawn-distance-step", type=int, default=CombatConfig.spawn_distance_step)
    parser.add_argument("--spawn-side-spread-step", type=int,
                        default=CombatConfig.spawn_side_spread_step_deg,
                        help="angular spacing between fleets on the same side (degrees)")
    parser.add_argument("--fleets-per-arena", type=int, default=1,
                        help="fleets per side per arena (default 1 = 1 attacker + 1 defender)")
    parser.add_argument("--naval-fraction", type=float, default=0.5)
    parser.add_argument("--max-days", type=int, default=300)
    parser.add_argument("--sample-interval", type=int, default=1)
    parser.add_argument("--sample-opening", action="store_true",
                        help="Record k=0 at setup completion before advancing time")
    parser.add_argument("--speed", type=int, default=5)
    parser.add_argument("--setup-speed", type=int, default=CombatConfig.setup_speed,
                        help="sim speed while setting up (default 1: keeps the day count exact)")
    parser.add_argument("--reload", action="store_true",
                        help="reload clean fixture save via --loader-script before running")
    parser.add_argument("--loader-script", default=CombatConfig.loader_script)
    parser.add_argument("--loader-timeout", type=int, default=180)
    parser.add_argument("--video", choices=["both", "gif", "mp4", "none"], default="both")
    parser.add_argument("--video-max", type=int, default=8,
                        help="max per-battle videos to render (0 = all)")
    parser.add_argument("--video-trail-days", type=int, default=10,
                        help="how many sampled days of ship trail to keep drawn per frame")
    parser.add_argument("--fps", type=int, default=4)
    parser.add_argument("--keep-raw", action="store_true")
    parser.add_argument("--arena-position-base", type=int, default=0)
    parser.add_argument("--arena-starbase-size", default="starbase_outpost",
                        help="ship-size key of the starbase created to own each arena system")
    parser.add_argument("--spawn-days", type=int, default=1)
    parser.add_argument("--no-ship-kinematics", dest="record_ships", action="store_false",
                        help="disable per-ship position/speed/direction sampling")
    parser.add_argument("--no-ship-attributes", dest="record_ship_attrs", action="store_false",
                        help="disable one-time per-ship post-modifier attribute snapshot")
    parser.add_argument("--benchmark-days", type=int, default=0,
                        help="after spawn, advance N days without per-day sampling and write benchmark.json")
    parser.add_argument("--benchmark-only", action="store_true",
                        help="exit after benchmark-days measurement (no sampling/rendering)")
    parser.add_argument("--setup-save", default="",
                        help="after setup, save game fixture; PATH is host metadata prefix, save name=PATH.name")
    parser.add_argument("--setup-load", default="",
                        help="load setup fixture from PATH.json and saved game instead of running setup")
    parser.add_argument("--post-save", default="",
                        help="save game right after spawn+attack orders (battle start); "
                             "PATH is host metadata prefix, save name=PATH.name")
    parser.add_argument("--setup-energy", type=int, default=CombatConfig.setup_energy,
                        help="energy credits granted to every participant during setup")
    parser.add_argument("--setup-alloys", type=int, default=CombatConfig.setup_alloys,
                        help="alloys granted to every participant during setup")
    parser.add_argument("--custom-designs", default=CombatConfig.custom_designs,
                        help="JSON file path or inline JSON with custom blank-template designs "
                             "per country: {\"0\":[{ship_size,sections,slots,core_components,"
                             "name,replace_existing}],\"1\":[...],\"all\":[...]}")
    parser.add_argument("--setup-naval-cap-add", type=int,
                        default=CombatConfig.setup_naval_cap_add,
                        help="huge additive naval capacity granted to every participant "
                             "(default 1000000; engine clamps final cap to 9999; 0 disables)")
    parser.add_argument("--random-designs-seed", type=int,
                        default=CombatConfig.random_designs_seed,
                        help="enable random blank-template designs + power-balanced arena "
                             "loadouts with this deterministic seed (>=0)")
    parser.add_argument("--random-variants", type=int, default=CombatConfig.random_variants,
                        help="random design variants per hull per country (default 2)")
    parser.add_argument("--random-hulls", default=CombatConfig.random_hulls,
                        help="comma-separated hulls for random designs")
    parser.add_argument("--dataset-target-capacity", type=int,
                        default=CombatConfig.dataset_target_capacity,
                        help="target naval capacity per side per arena in random dataset mode")
    parser.add_argument("--dataset-target-capacity-min", type=int,
                        default=CombatConfig.dataset_target_capacity_min,
                        help="min target naval capacity per arena (0 = use --dataset-target-capacity)")
    parser.add_argument("--dataset-target-capacity-max", type=int,
                        default=CombatConfig.dataset_target_capacity_max,
                        help="max target naval capacity per arena (0 = use --dataset-target-capacity)")
    parser.add_argument("--dataset-capacity-tolerance", type=float,
                        default=CombatConfig.dataset_capacity_tolerance,
                        help="fractional capacity adjustment allowed for power balancing")
    parser.add_argument("--dataset-power-sigma", type=float,
                        default=CombatConfig.dataset_power_sigma,
                        help="softmax temperature for oversampling power-close matchups")
    parser.add_argument("--dataset-plan-candidates", type=int,
                        default=CombatConfig.dataset_plan_candidates,
                        help="candidate plans per arena before power-close weighted selection")


def from_args(args) -> CombatConfig:
    countries = []
    for part in str(args.countries).split(","):
        part = part.strip()
        if part:
            countries.append(int(part))
    return CombatConfig(
        out_root=args.out_root,
        run_id=args.run_id,
        countries=countries,
        num_arenas=args.num_arenas,
        tech_args=args.tech_args,
        design_days=args.design_days,
        fleet_method=args.fleet_method,
        fleet_size=args.fleet_size,
        fleet_composition=args.fleet_composition,
        fleet_capacity=args.fleet_capacity,
        reinforcements=args.reinforcements,
        battleship_template=args.battleship_template,
        battleship_x_weapon=args.battleship_x_weapon,
        spawn_base_distance=args.spawn_base_distance,
        defender_radius=args.defender_radius,
        attacker_angle=args.attacker_angle,
        relative_angle=args.relative_angle,
        spawn_distance_step=args.spawn_distance_step,
        spawn_side_spread_step_deg=args.spawn_side_spread_step,
        fleets_per_arena=args.fleets_per_arena,
        naval_fraction=args.naval_fraction,
        max_days=args.max_days,
        sample_interval=args.sample_interval,
        sample_opening=args.sample_opening,
        speed=args.speed,
        setup_speed=args.setup_speed,
        reload=args.reload,
        loader_script=args.loader_script,
        loader_timeout=args.loader_timeout,
        video=args.video,
        fps=args.fps,
        keep_raw=args.keep_raw,
        arena_position_base=args.arena_position_base,
        arena_starbase_size=args.arena_starbase_size,
        spawn_days=args.spawn_days,
        record_ships=bool(getattr(args, "record_ships", True)),
        record_ship_attrs=bool(getattr(args, "record_ship_attrs", True)),
        video_max=args.video_max,
        video_trail_days=args.video_trail_days,
        benchmark_days=args.benchmark_days,
        benchmark_only=args.benchmark_only,
        setup_save=args.setup_save,
        setup_load=args.setup_load,
        post_save=args.post_save,
        setup_energy=args.setup_energy,
        setup_alloys=args.setup_alloys,
        setup_naval_cap_add=int(getattr(args, "setup_naval_cap_add", 1000000)),
        custom_designs=getattr(args, "custom_designs", ""),
        random_designs_seed=int(getattr(args, "random_designs_seed", -1)),
        random_hulls=getattr(args, "random_hulls", CombatConfig.random_hulls),
        random_variants=getattr(args, "random_variants", CombatConfig.random_variants),
        dataset_target_capacity=int(getattr(args, "dataset_target_capacity",
                                            CombatConfig.dataset_target_capacity)),
        dataset_target_capacity_min=int(getattr(args, "dataset_target_capacity_min",
                                                CombatConfig.dataset_target_capacity_min)),
        dataset_target_capacity_max=int(getattr(args, "dataset_target_capacity_max",
                                                CombatConfig.dataset_target_capacity_max)),
        dataset_capacity_tolerance=float(getattr(args, "dataset_capacity_tolerance",
                                                 CombatConfig.dataset_capacity_tolerance)),
        dataset_power_sigma=float(getattr(args, "dataset_power_sigma",
                                          CombatConfig.dataset_power_sigma)),
        dataset_plan_candidates=int(getattr(args, "dataset_plan_candidates",
                                            CombatConfig.dataset_plan_candidates)),
    )
