"""Replay existing R2 inquiry tasks with default zero-expert production planning."""

import argparse

from military_runtime_ab import ROOT, run
from military_runtime_inquiry import SCENARIOS

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("scenario", choices=SCENARIOS)
    parser.add_argument("--consultation", type=int, choices=[1, 2])
    args = parser.parse_args()
    group = "zero" if args.consultation is None else f"consultation-{args.consultation}"
    run(
        args.scenario,
        directive=SCENARIOS[args.scenario],
        output_root=ROOT / ".runtime-evidence/hima-r3-20261113" / group,
        consultation=args.consultation,
    )
