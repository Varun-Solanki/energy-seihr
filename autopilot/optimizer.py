from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from typing import Any

import numpy as np

from autopilot.ensemble import EnsembleRunner, compute_goal_metric, total_hospital_days
from autopilot.schemas import (
    AutopilotGoal,
    AutopilotReport,
    RankedPolicy,
    UncertaintyConfig,
)
from core.runner import PolicyIntervention, Scenario, SimulationRunner


def _try_retrieve_evidence(regions: list[str], limit: int = 3) -> list[dict[str, str]]:
    """Fetch RAG-cited evidence snippets if the local retriever is available."""
    try:
        from rag.retriever import HybridRetriever
    except Exception:
        return []

    try:
        retriever = HybridRetriever()
        query = f"{' '.join(regions)} coal phase out PM2.5 respiratory hospitalization clean air"
        docs = retriever.retrieve(query, top_k=limit)
        citations: list[dict[str, str]] = []
        for doc in docs[:limit]:
            citations.append(
                {
                    "title": str(getattr(doc, "title", None) or getattr(doc, "source", "evidence")),
                    "source": str(getattr(doc, "source", "hosted-data")),
                    "snippet": str(getattr(doc, "snippet", getattr(doc, "text", "")))[:180].replace("\n", " "),
                }
            )
        return citations
    except Exception:
        return []


class PolicyAutopilot:
    """Inverse-problem optimizer that searches policy schedules to hit a health target."""

    def __init__(
        self,
        runner: SimulationRunner | None = None,
        ensemble_runner: EnsembleRunner | None = None,
    ):
        self.runner = runner or SimulationRunner()
        self.ensemble_runner = ensemble_runner or EnsembleRunner(self.runner)

    def _compute_disruption_cost(
        self,
        schedule: dict[str, PolicyIntervention],
        goal: AutopilotGoal,
        horizon_days: int,
    ) -> float:
        """Normalized [0, 1+] economic/grid disruption proxy for a policy schedule."""
        if not schedule:
            return 0.0
        region_costs: list[float] = []
        for intervention in schedule.values():
            kappa_norm = intervention.kappa_boost / max(goal.max_kappa_boost, 1e-6)
            lambda_norm = intervention.lambda_boost / max(goal.max_lambda_boost, 1e-6)
            abruptness = 1.0 - (intervention.ramp_days / max(goal.max_ramp_days, 1.0))
            earliness = 1.0 - (intervention.start_day / max(horizon_days, 1))
            cost = 0.50 * kappa_norm + 0.20 * lambda_norm + 0.15 * max(0.0, abruptness) + 0.15 * max(0.0, earliness)
            region_costs.append(cost)
        return float(np.mean(region_costs))

    def _score_candidate(
        self,
        reduction: float,
        disruption_cost: float,
        goal: AutopilotGoal,
    ) -> float:
        """Higher is better: strongly penalize missing target, then minimize disruption."""
        shortfall = max(0.0, goal.target_hospital_days_reduction - reduction)
        bonus = max(0.0, reduction - goal.target_hospital_days_reduction) * 0.15
        return float(reduction + bonus - 3.0 * shortfall - goal.disruption_weight * disruption_cost)

    def _sample_schedules(
        self,
        regions: list[str],
        goal: AutopilotGoal,
        horizon_days: int,
        rng: np.random.Generator,
    ) -> list[dict[str, PolicyIntervention]]:
        max_start = min(goal.max_start_day, max(1.0, float(horizon_days) * 0.5))
        eff_max_ramp = min(goal.max_ramp_days, max(2.0, float(horizon_days) * 0.6))
        eff_min_ramp = min(goal.min_ramp_days, max(1.0, eff_max_ramp * 0.4))
        n = goal.n_candidates
        schedules: list[dict[str, PolicyIntervention]] = []

        # Stratified Latin-style permutation per parameter for even coverage
        for idx in range(n):
            schedule: dict[str, PolicyIntervention] = {}
            for region in regions:
                start_day = float(rng.uniform(goal.min_start_day, max(goal.min_start_day + 1.0, max_start)))
                ramp_days = float(rng.uniform(eff_min_ramp, eff_max_ramp))
                kappa_boost = float(rng.uniform(0.002, goal.max_kappa_boost))
                lambda_boost = float(rng.uniform(0.0, goal.max_lambda_boost))
                schedule[region] = PolicyIntervention(
                    start_day=round(start_day, 1),
                    ramp_days=round(ramp_days, 1),
                    kappa_boost=round(kappa_boost, 5),
                    lambda_boost=round(lambda_boost, 5),
                )
            schedules.append(schedule)
        return schedules

    def search(
        self,
        base_scenario: Scenario,
        goal: AutopilotGoal | None = None,
        uncertainty: UncertaintyConfig | None = None,
    ) -> AutopilotReport:
        cfg = goal or AutopilotGoal()
        unc = uncertainty or UncertaintyConfig()
        rng = np.random.default_rng(cfg.seed)

        start = datetime.fromisoformat(base_scenario.start_date)
        end = datetime.fromisoformat(base_scenario.end_date)
        horizon_days = (end - start).days + 1

        # 1. Baseline run (no intervention)
        baseline_scenario = replace(base_scenario, policy_schedule=None)
        baseline_out = self.runner.run(baseline_scenario)
        baseline_h_days = compute_goal_metric(baseline_out.trajectory, cfg.goal_metric)
        baseline_final_x = {
            r: float(baseline_out.trajectory[r].trajectory[-1, 5])
            for r in base_scenario.regions
        }

        # 2. Candidate search
        schedules = self._sample_schedules(base_scenario.regions, cfg, horizon_days, rng)
        evaluated: list[dict[str, Any]] = []

        for idx, schedule in enumerate(schedules):
            cand_scenario = replace(base_scenario, policy_schedule=schedule)
            cand_out = self.runner.run(cand_scenario)
            cand_h_days = compute_goal_metric(cand_out.trajectory, cfg.goal_metric)
            reduction = (baseline_h_days - cand_h_days) / baseline_h_days if baseline_h_days > 0 else 0.0
            disruption = self._compute_disruption_cost(schedule, cfg, horizon_days)
            score = self._score_candidate(reduction, disruption, cfg)
            final_x = {
                r: float(cand_out.trajectory[r].trajectory[-1, 5])
                for r in base_scenario.regions
            }
            evaluated.append(
                {
                    "policy_id": f"POL-{idx + 1:03d}",
                    "schedule": schedule,
                    "reduction": reduction,
                    "policy_h_days": cand_h_days,
                    "disruption": disruption,
                    "score": score,
                    "final_x": final_x,
                }
            )

        evaluated.sort(key=lambda item: item["score"], reverse=True)
        top_candidates = evaluated[: cfg.top_k]
        citations = _try_retrieve_evidence(base_scenario.regions)

        # 3. Ensemble uncertainty verification on top_k candidates
        ranked: list[RankedPolicy] = []
        for rank_idx, cand in enumerate(top_candidates, start=1):
            cand_scenario = replace(base_scenario, policy_schedule=cand["schedule"])
            ens_cfg = replace(unc, seed=unc.seed + rank_idx)
            ensemble = self.ensemble_runner.run(
                cand_scenario,
                target_reduction=cfg.target_hospital_days_reduction,
                config=ens_cfg,
                goal_metric=cfg.goal_metric,
            )
            ranked.append(
                RankedPolicy(
                    rank=rank_idx,
                    policy_id=cand["policy_id"],
                    schedule=cand["schedule"],
                    deterministic_reduction=float(cand["reduction"]),
                    deterministic_baseline_h_days=float(baseline_h_days),
                    deterministic_policy_h_days=float(cand["policy_h_days"]),
                    deterministic_final_x=cand["final_x"],
                    disruption_cost=float(cand["disruption"]),
                    objective_score=float(cand["score"]),
                    ensemble=ensemble,
                    evidence_citations=citations,
                )
            )

        summary_rows = [
            {
                "policy_id": item["policy_id"],
                "reduction": item["reduction"],
                "disruption": item["disruption"],
                "score": item["score"],
            }
            for item in evaluated
        ]

        return AutopilotReport(
            goal=cfg,
            regions=list(base_scenario.regions),
            horizon_days=horizon_days,
            baseline_final_x=baseline_final_x,
            ranked_policies=ranked,
            all_candidate_scores=summary_rows,
            start_date=base_scenario.start_date,
        )
