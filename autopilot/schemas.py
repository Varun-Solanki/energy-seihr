from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from core.runner import PolicyIntervention


@dataclass(frozen=True)
class UncertaintyConfig:
    """Prior uncertainty configuration for Monte Carlo ensemble sampling."""

    n_runs: int = 100
    relative_std: float = 0.15
    seed: int = 42
    perturbed_fields: tuple[str, ...] = (
        "beta_base",
        "sigma",
        "gamma",
        "eta",
        "rho",
        "beta_sensitivity",
        "kappa",
        "lambda_rate",
    )


@dataclass(frozen=True)
class AutopilotGoal:
    """Goal and search space specification for PolicyAutopilot."""

    target_hospital_days_reduction: float = 0.30
    goal_metric: str = "hospital_days"  # "hospital_days" or "pollution"
    disruption_weight: float = 0.25
    n_candidates: int = 160
    top_k: int = 5
    min_start_day: float = 0.0
    max_start_day: float = 180.0
    min_ramp_days: float = 7.0
    max_ramp_days: float = 90.0
    max_kappa_boost: float = 0.04
    max_lambda_boost: float = 0.08
    seed: int = 42


@dataclass(frozen=True)
class RegionFanChart:
    """Percentile bands for H(t) and X(t) across an ensemble."""

    region: str
    time_days: np.ndarray
    baseline_h_p50: np.ndarray
    policy_h_p10: np.ndarray
    policy_h_p50: np.ndarray
    policy_h_p90: np.ndarray
    baseline_x_p50: np.ndarray
    policy_x_p10: np.ndarray
    policy_x_p50: np.ndarray
    policy_x_p90: np.ndarray


@dataclass(frozen=True)
class EnsembleResult:
    """Uncertainty quantification across N plausible parameter worlds."""

    n_runs: int
    target_reduction: float
    robustness_score: float  # Fraction of worlds achieving >= target_reduction
    mean_reduction: float
    p10_reduction: float
    p50_reduction: float
    p90_reduction: float
    baseline_hospital_days_p50: float
    policy_hospital_days_p50: float
    reduction_samples: np.ndarray
    region_fans: dict[str, RegionFanChart]


@dataclass(frozen=True)
class RankedPolicy:
    """A candidate policy ranked by PolicyAutopilot."""

    rank: int
    policy_id: str
    schedule: dict[str, PolicyIntervention]
    deterministic_reduction: float
    deterministic_baseline_h_days: float
    deterministic_policy_h_days: float
    deterministic_final_x: dict[str, float]
    disruption_cost: float
    objective_score: float
    ensemble: EnsembleResult | None = None
    evidence_citations: list[dict[str, str]] = field(default_factory=list)


@dataclass(frozen=True)
class AutopilotReport:
    """Complete output of a PolicyAutopilot search."""

    goal: AutopilotGoal
    regions: list[str]
    horizon_days: int
    baseline_final_x: dict[str, float]
    ranked_policies: list[RankedPolicy]
    all_candidate_scores: list[dict[str, Any]]
    start_date: str = "2025-01-01"


@dataclass(frozen=True)
class TippingPointGrid:
    """2D sweep of initial fossil dependency (x0) vs. policy speed (kappa)."""

    region: str
    horizon_days: int
    x0_values: np.ndarray
    kappa_values: np.ndarray
    final_x_matrix: np.ndarray
    hospital_days_matrix: np.ndarray
    recoverable_threshold_x: float = 0.15
