from __future__ import annotations

import numpy as np

from autopilot import (
    AutopilotGoal,
    DynamicScenarioBuilder,
    EnsembleRunner,
    PolicyAutopilot,
    TippingPointMapper,
    UncertaintyConfig,
    build_feasibility_suggestions,
    build_grid_alternatives_plan,
    build_plant_impact_brief,
    compute_coupling_matrix,
    generate_all_plots,
    parse_natural_language_goal,
    total_hospital_days,
)
from autopilot.plant_brief import CoalPlantSummary
from core.parameters import ModelParameters
from core.runner import PolicyIntervention, Scenario, SimulationRunner
from ingestion.base import SourcePayload
from ingestion.openaq import OpenAQClient, OpenAQRegionSnapshot


def _make_params(region: str, x0: float = 0.45) -> ModelParameters:
    return ModelParameters(
        region=region,
        beta_base=0.5,
        sigma=0.2,
        gamma=0.1,
        eta=0.05,
        rho=0.1,
        omega=0.01,
        beta_sensitivity=1.5,
        x_scale=0.5,
        kappa=0.005,
        lambda_rate=0.05,
        psi_transport=0.001,
        phi_transport=0.002,
        transboundary_lag_days=30,
        s0=900_000.0,
        e0=500.0,
        i0=200.0,
        h0=50.0,
        r0=99_250.0,
        x0=x0,
        pollution_lag_days=90,
        policy_response_days=180,
    )


def _make_scenario(horizon_days: int = 120) -> Scenario:
    return Scenario(
        description="Unit test scenario",
        start_date="2025-01-01",
        end_date=f"2025-05-{horizon_days - 120 + 1:02d}" if horizon_days == 120 else "2025-06-30",
        regions=["Region_A", "Region_B"],
        parameters={
            "Region_A": _make_params("Region_A", x0=0.55),
            "Region_B": _make_params("Region_B", x0=0.40),
        },
        coupling_matrix={("Region_A", "Region_B"): 0.05},
    )


def test_policy_schedule_backward_compatibility_and_effect() -> None:
    runner = SimulationRunner()
    base = Scenario(
        description="Compat test",
        start_date="2025-01-01",
        end_date="2025-06-30",
        regions=["Region_A", "Region_B"],
        parameters={
            "Region_A": _make_params("Region_A", x0=0.55),
            "Region_B": _make_params("Region_B", x0=0.40),
        },
        coupling_matrix={("Region_A", "Region_B"): 0.05},
    )
    out_none = runner.run(base)

    # Zero-boost schedule must match policy_schedule=None bit-for-bit
    zero_sched = Scenario(
        description=base.description,
        start_date=base.start_date,
        end_date=base.end_date,
        regions=base.regions,
        parameters=base.parameters,
        coupling_matrix=base.coupling_matrix,
        policy_schedule={
            "Region_A": PolicyIntervention(start_day=10.0, ramp_days=15.0, kappa_boost=0.0, lambda_boost=0.0),
            "Region_B": PolicyIntervention(start_day=10.0, ramp_days=15.0, kappa_boost=0.0, lambda_boost=0.0),
        },
    )
    out_zero = runner.run(zero_sched)
    assert np.allclose(out_none.trajectory["Region_A"].trajectory, out_zero.trajectory["Region_A"].trajectory)

    # Active boost must reduce final X(T) and cumulative hospital-days
    active_sched = Scenario(
        description=base.description,
        start_date=base.start_date,
        end_date=base.end_date,
        regions=base.regions,
        parameters=base.parameters,
        coupling_matrix=base.coupling_matrix,
        policy_schedule={
            "Region_A": PolicyIntervention(start_day=5.0, ramp_days=15.0, kappa_boost=0.03, lambda_boost=0.04),
            "Region_B": PolicyIntervention(start_day=5.0, ramp_days=15.0, kappa_boost=0.03, lambda_boost=0.04),
        },
    )
    out_active = runner.run(active_sched)
    assert total_hospital_days(out_active.trajectory) < total_hospital_days(out_none.trajectory)
    assert out_active.trajectory["Region_A"].trajectory[-1, 5] < out_none.trajectory["Region_A"].trajectory[-1, 5]


def test_ensemble_runner_percentiles_and_robustness() -> None:
    scenario = Scenario(
        description="Ensemble test",
        start_date="2025-01-01",
        end_date="2025-06-30",
        regions=["Region_A"],
        parameters={"Region_A": _make_params("Region_A", x0=0.60)},
        policy_schedule={
            "Region_A": PolicyIntervention(start_day=5.0, ramp_days=15.0, kappa_boost=0.03, lambda_boost=0.02)
        },
    )
    ens = EnsembleRunner().run(
        scenario,
        target_reduction=0.05,
        config=UncertaintyConfig(n_runs=15, relative_std=0.12, seed=7),
    )
    assert ens.n_runs == 15
    assert 0.0 <= ens.robustness_score <= 1.0
    assert ens.p10_reduction <= ens.p50_reduction <= ens.p90_reduction
    fan = ens.region_fans["Region_A"]
    assert np.all(fan.policy_h_p10 <= fan.policy_h_p50 + 1e-9)
    assert np.all(fan.policy_h_p50 <= fan.policy_h_p90 + 1e-9)


def test_autopilot_search_tipping_point_and_plots(tmp_path) -> None:
    scenario = Scenario(
        description="Autopilot end-to-end test",
        start_date="2025-01-01",
        end_date="2025-06-30",
        regions=["Region_A", "Region_B"],
        parameters={
            "Region_A": _make_params("Region_A", x0=0.60),
            "Region_B": _make_params("Region_B", x0=0.45),
        },
        coupling_matrix={("Region_A", "Region_B"): 0.05},
    )
    goal = AutopilotGoal(
        target_hospital_days_reduction=0.10,
        n_candidates=16,
        top_k=3,
        seed=11,
    )
    unc = UncertaintyConfig(n_runs=10, seed=11)
    report = PolicyAutopilot().search(scenario, goal=goal, uncertainty=unc)

    assert len(report.ranked_policies) == 3
    assert report.ranked_policies[0].objective_score >= report.ranked_policies[1].objective_score
    assert report.ranked_policies[0].deterministic_reduction > 0.0
    assert report.ranked_policies[0].ensemble is not None

    grid = TippingPointMapper().sweep(scenario, region="Region_A", grid_size=6)
    assert grid.final_x_matrix.shape == (6, 6)
    # Higher kappa (last column) should yield lower final X than lowest kappa (first column)
    assert np.all(grid.final_x_matrix[:, -1] <= grid.final_x_matrix[:, 0] + 1e-6)

    saved = generate_all_plots(report, [grid], output_dir=tmp_path)
    names = {p.name for p in saved}
    assert {
        "autopilot_ensemble_fanchart.png",
        "autopilot_policy_ranking.png",
        "autopilot_timeline_gantt.png",
        "autopilot_tipping_point_heatmap.png",
        "autopilot_report.json",
    }.issubset(names)
    for p in saved:
        assert p.exists() and p.stat().st_size > 0

    # Calling generate_all_plots a second time must create a new folder, not overwrite
    saved_2 = generate_all_plots(report, [grid], output_dir=tmp_path)
    assert saved_2[0].parent != saved[0].parent
    assert all(p.exists() for p in saved) and all(p.exists() for p in saved_2)


def test_openaq_normalize_and_dynamic_grounding(tmp_path) -> None:
    import json

    sample_json = {
        "results": [
            {
                "value": 60.0,
                "parameter": {"id": 2, "name": "pm25", "units": "µg/m³"},
                "period": {"datetimeFrom": {"utc": "2024-11-01T00:00:00Z"}},
                "coverage": {"percentCoverage": 90.0},
            }
        ]
    }
    client = OpenAQClient(api_key="test-key")
    payload = SourcePayload(
        source_name="openaq_v3",
        source_uri="https://api.openaq.org/v3/sensors/1/days",
        raw_text=json.dumps(sample_json),
    )
    recs = client.normalize(payload, region="India_UttarPradesh")
    assert len(recs) == 1
    assert recs[0].value == 60.0
    assert recs[0].period == "2024-11-01"

    # Mock OpenAQ snapshot so test stays offline
    class StubOpenAQ:
        def fetch_region_daily_snapshot(self, region: str, **kwargs) -> OpenAQRegionSnapshot:
            return OpenAQRegionSnapshot(
                region=region,
                parameter="pm25",
                mean_value=64.0,
                latest_value=64.0,
                unit="µg/m³",
                station_name="StubStation",
                sensor_id=999,
                sample_count=30,
                records=[],
            )

    coupling, prov = compute_coupling_matrix(["UK_Yorkshire", "UK_SouthEast"])
    assert coupling[("UK_Yorkshire", "UK_SouthEast")] > coupling[("UK_SouthEast", "UK_Yorkshire")]
    assert "UK_Yorkshire->UK_SouthEast" in prov

    grounded = DynamicScenarioBuilder(openaq_client=StubOpenAQ()).build(
        regions=["India_UttarPradesh", "India_Maharashtra"],
        horizon_days=180,
        use_openaq=True,
        use_estimator=False,
    )
    up = grounded.scenario.parameters["India_UttarPradesh"]
    # Grounded x0 and h0 should differ from static defaults (0.4 and 8400)
    assert up.x0 != 0.4
    assert up.h0 > 8400.0
    assert up.kappa < 0.01
    assert grounded.provenance["India_UttarPradesh"]["openaq_station"] == "StubStation"


def test_feasibility_suggestions_and_plant_brief() -> None:
    scenario = Scenario(
        description="Feasibility & plant brief test",
        start_date="2025-01-01",
        end_date="2025-06-30",
        regions=["India_UttarPradesh"],
        parameters={"India_UttarPradesh": _make_params("India_UttarPradesh", x0=0.75)},
    )
    # Impossible 85% target in 181 days should trigger suggestions
    goal = AutopilotGoal(target_hospital_days_reduction=0.85, n_candidates=8, top_k=2, seed=5)
    report = PolicyAutopilot().search(scenario, goal=goal, uncertainty=UncertaintyConfig(n_runs=6, seed=5))

    feas = build_feasibility_suggestions(report)
    assert feas["achievable"] is False
    assert len(feas["suggestions"]) >= 2

    stub_plants = {
        "India_UttarPradesh": [
            CoalPlantSummary(
                plant_name="Anpara Thermal Power Station",
                region="India_UttarPradesh",
                city_or_district="Sonbhadra",
                state="Uttar Pradesh",
                total_mw=2630.0,
                unit_count=7,
                avg_age_years=24.0,
                annual_co2_mt=14.2,
                technology="subcritical",
            )
        ]
    }
    briefs = build_plant_impact_brief(report, plants_by_region=stub_plants)
    assert len(briefs["India_UttarPradesh"]) == 1
    entry = briefs["India_UttarPradesh"][0]
    assert "Anpara Thermal Power Station" in entry["impact_summary"]
    assert "Sonbhadra" in entry["impact_summary"]
    assert "no full plant shutdown" in entry["impact_summary"].lower()
    assert entry["retained_mw"] > 0 and 15 <= entry["curtailment_pct"] <= 45

    alts = build_grid_alternatives_plan(report, plants_by_region=stub_plants)
    up_alt = alts["India_UttarPradesh"]
    assert up_alt["curtailed_mw"] > 0 and up_alt["retained_coal_mw"] > 0
    joined_opts = " ".join(up_alt["replacement_options"])
    assert "Hydro / Dam Dispatch" in joined_opts
    assert "Solar + 4h Battery Storage" in joined_opts


def test_natural_language_goal_parser() -> None:
    q1 = parse_natural_language_goal("cut hospital days by 25% in maharashtra in 1 year")
    assert q1.regions == ["India_Maharashtra"]
    assert q1.target_reduction == 0.25
    assert q1.horizon_days == 365

    q2 = parse_natural_language_goal("reduce hospitalizations 30 percent in uttar pradesh and delhi over 2 years with minimal disruption")
    assert set(q2.regions) == {"India_UttarPradesh", "India_Delhi"}
    assert q2.target_reduction == 0.30
    assert q2.horizon_days == 730
    assert q2.disruption_weight == 0.40

    q3 = parse_natural_language_goal("fast action in yorkshire for 6 months")
    assert q3.regions == ["UK_Yorkshire"]
    assert q3.horizon_days == 180
    assert q3.disruption_weight == 0.15

    q4 = parse_natural_language_goal("reduce pollution in India by 12% in 9 months")
    assert len(q4.regions) == 6 and all(r.startswith("India_") for r in q4.regions)
    assert q4.target_reduction == 0.12
    assert q4.horizon_days == 270
    assert q4.goal_metric == "pollution"

    q5 = parse_natural_language_goal("reduce pollution in mumbai by 7% in 14 days")
    assert q5.regions == ["India_Maharashtra"]
    assert q5.target_reduction == 0.07
    assert q5.horizon_days == 14
    assert q5.goal_metric == "pollution"
