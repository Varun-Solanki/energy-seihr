from __future__ import annotations

import argparse
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from autopilot import (
    AutopilotGoal,
    DynamicScenarioBuilder,
    PolicyAutopilot,
    TippingPointMapper,
    UncertaintyConfig,
    generate_all_plots,
    print_autopilot_report,
)


def main() -> None:
    parser = argparse.ArgumentParser(description="EPIGRID Policy Autopilot CLI")
    parser.add_argument(
        "--regions",
        default="India_UttarPradesh,India_Maharashtra",
        help="Comma-separated region keys from math/initial_values.json",
    )
    parser.add_argument("--target-reduction", type=float, default=0.30, help="Target hospital-days cut (0.30 = 30%%)")
    parser.add_argument("--horizon-days", type=int, default=365, help="Simulation horizon in days")
    parser.add_argument("--candidates", type=int, default=120, help="Number of candidate policies to search")
    parser.add_argument("--ensemble", type=int, default=100, help="Monte Carlo runs per top policy")
    parser.add_argument("--top-k", type=int, default=5, help="Number of top policies to verify")
    parser.add_argument("--no-openaq", action="store_true", help="Disable live OpenAQ API grounding")
    parser.add_argument("--no-estimator", action="store_true", help="Skip ParameterEstimator and use baseline defaults")
    parser.add_argument("--output-dir", default="outputs/autopilot", help="Directory for plots and JSON")
    parser.add_argument("--seed", type=int, default=42, help="Random seed")
    args = parser.parse_args()

    regions = [r.strip() for r in args.regions.split(",") if r.strip()]
    builder = DynamicScenarioBuilder(root=ROOT)
    grounded = builder.build(
        regions=regions,
        horizon_days=args.horizon_days,
        use_openaq=not args.no_openaq,
        use_estimator=not args.no_estimator,
    )

    goal = AutopilotGoal(
        target_hospital_days_reduction=args.target_reduction,
        n_candidates=args.candidates,
        top_k=args.top_k,
        seed=args.seed,
    )
    uncertainty = UncertaintyConfig(n_runs=args.ensemble, seed=args.seed)

    autopilot = PolicyAutopilot()
    report = autopilot.search(grounded.scenario, goal=goal, uncertainty=uncertainty)

    mapper = TippingPointMapper()
    tipping_grids = [mapper.sweep(grounded.scenario, region=r, grid_size=14) for r in regions]

    print_autopilot_report(report, tipping_grids, grounded=grounded)
    saved = generate_all_plots(report, tipping_grids, output_dir=ROOT / args.output_dir)
    print("Generated artifacts:")
    for path in saved:
        print(f"  - {path}")


if __name__ == "__main__":
    main()
