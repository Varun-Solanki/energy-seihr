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
    parse_natural_language_goal,
    print_autopilot_report,
)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="EPIGRID Policy Autopilot — ask a policy goal in plain English",
        epilog='Example: python scripts/run_autopilot.py "cut hospital days 25% in maharashtra in 1 year"',
    )
    parser.add_argument(
        "query",
        nargs="*",
        help="Plain-English goal, e.g. 'cut hospital days 25% in maharashtra and uttar pradesh'",
    )
    # Optional power-user overrides
    parser.add_argument("--regions", default=None, help="Optional explicit region key override")
    parser.add_argument("--target-reduction", type=float, default=None, help="Optional target cut override (0.25 = 25%%)")
    parser.add_argument("--horizon-days", type=int, default=None, help="Optional horizon override in days")
    parser.add_argument("--candidates", type=int, default=60, help="Candidate policies to search (default: 60)")
    parser.add_argument("--ensemble", type=int, default=40, help="Monte Carlo worlds per top policy (default: 40)")
    parser.add_argument("--top-k", type=int, default=5, help="Top policies to verify (default: 5)")
    parser.add_argument("--no-openaq", action="store_true", help="Disable live OpenAQ API grounding")
    parser.add_argument("--no-estimator", action="store_true", help="Skip LLM/RAG ParameterEstimator")
    parser.add_argument("--output-dir", default="outputs/autopilot", help="Directory for plots and JSON")
    parser.add_argument("--seed", type=int, default=42, help="Random seed")
    args = parser.parse_args()

    raw_query = " ".join(args.query).strip()
    if not raw_query and args.regions is None:
        raw_query = input(
            "What is your policy goal? (e.g. 'cut hospital days 25% in maharashtra in 1 year'): "
        ).strip()

    parsed = parse_natural_language_goal(
        raw_query or "cut hospital days 25% in maharashtra",
        init_path=ROOT / "math" / "initial_values.json",
    )

    regions = (
        [r.strip() for r in args.regions.split(",") if r.strip()]
        if args.regions
        else parsed.regions
    )
    target_reduction = args.target_reduction if args.target_reduction is not None else parsed.target_reduction
    horizon_days = args.horizon_days if args.horizon_days is not None else parsed.horizon_days

    goal_label = "pollution / fossil intensity" if parsed.goal_metric == "pollution" else "hospital-days"
    print(
        f"\nUnderstood Goal: Cut {goal_label} >= {target_reduction * 100:.0f}% | "
        f"Regions: {', '.join(regions)} | Horizon: {horizon_days} days"
    )

    builder = DynamicScenarioBuilder(root=ROOT)
    grounded = builder.build(
        regions=regions,
        horizon_days=horizon_days,
        use_openaq=not args.no_openaq,
        use_estimator=not args.no_estimator,
    )

    goal = AutopilotGoal(
        target_hospital_days_reduction=target_reduction,
        goal_metric=parsed.goal_metric,
        disruption_weight=parsed.disruption_weight,
        n_candidates=args.candidates,
        top_k=args.top_k,
        seed=args.seed,
    )
    uncertainty = UncertaintyConfig(n_runs=args.ensemble, seed=args.seed)

    autopilot = PolicyAutopilot()
    report = autopilot.search(grounded.scenario, goal=goal, uncertainty=uncertainty)

    mapper = TippingPointMapper()
    grid_size = 10 if len(regions) > 3 else 14
    tipping_grids = [mapper.sweep(grounded.scenario, region=r, grid_size=grid_size) for r in regions]

    print_autopilot_report(report, tipping_grids, grounded=grounded)
    saved = generate_all_plots(report, tipping_grids, output_dir=ROOT / args.output_dir)
    print("Generated artifacts:")
    for path in saved:
        print(f"  - {path}")


if __name__ == "__main__":
    main()
