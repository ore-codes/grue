"""Run N playthroughs of one GRUE variant, one after another.

    python run_experiment.py --variant baseline --runs 5 --max-turns 80 --seed 100
    python run_experiment.py --variant all-fixes --runs 5
    python run_experiment.py --variant custom --notes --map --runs 3

Run i uses Jericho seed `seed + i`, so run 3 of every variant meets the same
dwarves in the same places and variants stay comparable.
"""

import argparse
import json

import tracing
from agent import Agent, add_variant_flags, config_from_env

VARIANTS = {
    "baseline": {},
    "notes": {"notes": True},
    "loop": {"loop_detect": True},
    "map": {"map": True},
    "planner": {"planner_parser": True},
    "all-fixes": {"notes": True, "loop_detect": True, "map": True},
    "all-fixes+budget": {"notes": True, "loop_detect": True, "map": True, "budget": True},
    "all-fixes+budget+hints": {"notes": True, "loop_detect": True, "map": True, "budget": True,
                               "hints": True},
    "all-fixes+budget+hints+explore": {"notes": True, "loop_detect": True, "map": True, "budget": True,
                                       "hints": True, "explore": True},
    "custom": {},  # use the individual flags
}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--variant", choices=VARIANTS, default="baseline")
    parser.add_argument("--runs", type=int, default=1)
    parser.add_argument("--seed", type=int, default=0, help="seed of run 0; run i uses seed+i")
    add_variant_flags(parser)
    args = vars(parser.parse_args())

    variant, runs, base_seed = args.pop("variant"), args.pop("runs"), args.pop("seed")
    overrides = {**args, **VARIANTS[variant]}  # preset flags win over unset CLI flags
    cfg = config_from_env(**overrides)
    tracing.init_sentry(cfg.variant, cfg.model)

    print(f"variant={cfg.variant} model={cfg.model} runs={runs} max_turns={cfg.max_turns}")
    for i in range(runs):
        cfg.seed = base_seed + i
        summary = Agent(cfg).run()
        print(json.dumps({k: summary[k] for k in (
            "run_id", "final_score", "points_gained", "turns", "moves",
            "total_tokens", "wall_s", "loops_detected", "parse_errors", "end_reason")}))


if __name__ == "__main__":
    main()
