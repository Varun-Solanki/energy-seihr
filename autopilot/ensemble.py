from __future__ import annotations

from dataclasses import replace

import numpy as np

from autopilot.schemas import EnsembleResult, RegionFanChart, UncertaintyConfig
from core.parameters import ModelParameters
from core.runner import Scenario, SimulationRunner


# Bounds aligned with contracts/parameter_schema.json
PARAMETER_BOUNDS: dict[str, tuple[float, float]] = {
    "beta_base": (1e-4, 2.0),
    "sigma": (1e-4, 1.0),
    "gamma": (1e-4, 1.0),
    "eta": (1e-4, 1.0),
    "rho": (1e-4, 1.0),
    "omega": (0.0, 0.1),
    "beta_sensitivity": (0.0, 5.0),
    "x_scale": (0.0, 1.0),
    "kappa": (0.0, 0.1),
    "lambda_rate": (0.0, 0.2),
}


def total_hospital_days(trajectories: dict[str, object]) -> float:
    """Sum H(t) across all regions and timesteps (daily grid => hospital-days)."""
    return float(sum(np.sum(res.trajectory[:, 3]) for res in trajectories.values()))


def total_pollution_exposure(trajectories: dict[str, object]) -> float:
    """Sum X(t) (fossil/pollution intensity) across all regions and timesteps."""
    return float(sum(np.sum(res.trajectory[:, 5]) for res in trajectories.values()))


def compute_goal_metric(trajectories: dict[str, object], goal_metric: str = "hospital_days") -> float:
    if goal_metric == "pollution":
        return total_pollution_exposure(trajectories)
    return total_hospital_days(trajectories)


class EnsembleRunner:
    """Runs paired baseline vs. policy Monte Carlo ensembles over parameter priors."""

    def __init__(self, runner: SimulationRunner | None = None):
        self.runner = runner or SimulationRunner()

    def sample_parameters(
        self,
        base_params: dict[str, ModelParameters],
        config: UncertaintyConfig,
        rng: np.random.Generator,
    ) -> dict[str, ModelParameters]:
        sampled: dict[str, ModelParameters] = {}
        for region, params in base_params.items():
            updates: dict[str, float] = {}
            for field_name in config.perturbed_fields:
                base_val = float(getattr(params, field_name))
                if base_val <= 0.0:
                    continue
                noise = rng.normal(loc=1.0, scale=config.relative_std)
                low, high = PARAMETER_BOUNDS.get(field_name, (0.0, float("inf")))
                updates[field_name] = float(np.clip(base_val * noise, low, high))
            sampled[region] = replace(params, **updates)
        return sampled

    def run(
        self,
        policy_scenario: Scenario,
        target_reduction: float = 0.30,
        config: UncertaintyConfig | None = None,
        goal_metric: str = "hospital_days",
    ) -> EnsembleResult:
        cfg = config or UncertaintyConfig()
        rng = np.random.default_rng(cfg.seed)

        regions = policy_scenario.regions
        base_h_runs: dict[str, list[np.ndarray]] = {r: [] for r in regions}
        pol_h_runs: dict[str, list[np.ndarray]] = {r: [] for r in regions}
        base_x_runs: dict[str, list[np.ndarray]] = {r: [] for r in regions}
        pol_x_runs: dict[str, list[np.ndarray]] = {r: [] for r in regions}

        reduction_samples: list[float] = []
        baseline_totals: list[float] = []
        policy_totals: list[float] = []
        time_days: np.ndarray | None = None

        for _ in range(cfg.n_runs):
            sampled_params = self.sample_parameters(policy_scenario.parameters, cfg, rng)
            baseline_world = replace(policy_scenario, parameters=sampled_params, policy_schedule=None)
            policy_world = replace(policy_scenario, parameters=sampled_params)

            base_out = self.runner.run(baseline_world)
            pol_out = self.runner.run(policy_world)

            if time_days is None:
                time_days = base_out.trajectory[regions[0]].time

            base_hd = compute_goal_metric(base_out.trajectory, goal_metric)
            pol_hd = compute_goal_metric(pol_out.trajectory, goal_metric)
            reduction = (base_hd - pol_hd) / base_hd if base_hd > 0 else 0.0

            baseline_totals.append(base_hd)
            policy_totals.append(pol_hd)
            reduction_samples.append(reduction)

            for r in regions:
                base_h_runs[r].append(base_out.trajectory[r].trajectory[:, 3])
                pol_h_runs[r].append(pol_out.trajectory[r].trajectory[:, 3])
                base_x_runs[r].append(base_out.trajectory[r].trajectory[:, 5])
                pol_x_runs[r].append(pol_out.trajectory[r].trajectory[:, 5])

        reduction_arr = np.asarray(reduction_samples, dtype=float)
        robustness = float(np.mean(reduction_arr >= target_reduction))

        region_fans: dict[str, RegionFanChart] = {}
        assert time_days is not None
        for r in regions:
            bh = np.vstack(base_h_runs[r])
            ph = np.vstack(pol_h_runs[r])
            bx = np.vstack(base_x_runs[r])
            px = np.vstack(pol_x_runs[r])
            region_fans[r] = RegionFanChart(
                region=r,
                time_days=time_days,
                baseline_h_p50=np.percentile(bh, 50, axis=0),
                policy_h_p10=np.percentile(ph, 10, axis=0),
                policy_h_p50=np.percentile(ph, 50, axis=0),
                policy_h_p90=np.percentile(ph, 90, axis=0),
                baseline_x_p50=np.percentile(bx, 50, axis=0),
                policy_x_p10=np.percentile(px, 10, axis=0),
                policy_x_p50=np.percentile(px, 50, axis=0),
                policy_x_p90=np.percentile(px, 90, axis=0),
            )

        return EnsembleResult(
            n_runs=cfg.n_runs,
            target_reduction=target_reduction,
            robustness_score=robustness,
            mean_reduction=float(np.mean(reduction_arr)),
            p10_reduction=float(np.percentile(reduction_arr, 10)),
            p50_reduction=float(np.percentile(reduction_arr, 50)),
            p90_reduction=float(np.percentile(reduction_arr, 90)),
            baseline_hospital_days_p50=float(np.percentile(baseline_totals, 50)),
            policy_hospital_days_p50=float(np.percentile(policy_totals, 50)),
            reduction_samples=reduction_arr,
            region_fans=region_fans,
        )
