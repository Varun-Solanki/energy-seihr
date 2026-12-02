from __future__ import annotations

from datetime import date, datetime, timedelta
import json
from pathlib import Path
from typing import Iterable

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

from autopilot.grounding import GroundedScenarioResult
from autopilot.plant_brief import (
    build_feasibility_suggestions,
    build_grid_alternatives_plan,
    build_plant_impact_brief,
    load_top_operating_plants,
)
from autopilot.schemas import AutopilotReport, TippingPointGrid


def _bar(pct: float, width: int = 12) -> str:
    filled = int(round(max(0.0, min(1.0, pct)) * width))
    return "#" * filled + "-" * (width - filled)


def build_action_plan(report: AutopilotReport) -> list[dict[str, str]]:
    """Translate the #1 ranked policy into concrete human-readable actions."""
    if not report.ranked_policies:
        return []
    best = report.ranked_policies[0]
    base_date = date.fromisoformat(report.start_date)

    ordered = sorted(best.schedule.items(), key=lambda kv: kv[1].start_day)
    actions: list[dict[str, str]] = []
    for step_idx, (region, iv) in enumerate(ordered, start=1):
        action_date = (base_date + timedelta(days=int(round(iv.start_day)))).isoformat()
        full_date = (base_date + timedelta(days=int(round(iv.start_day + iv.ramp_days)))).isoformat()
        # Annualized fossil decay rate approximation: 1 - exp(-365 * kappa_boost)
        annual_cut_pct = (1.0 - float(np.exp(-365.0 * iv.kappa_boost))) * 100.0
        if iv.kappa_boost >= 0.025:
            pace = "Strong partial coal load reduction (~35-45% output cut, keeping units online)"
        elif iv.kappa_boost >= 0.012:
            pace = "Moderate partial coal curtailment (~25-35% output cut, keeping units online)"
        else:
            pace = "Gradual coal output trimming (~15-25% cut, keeping units online)"

        if iv.lambda_boost >= 0.04:
            health_trigger = "Strong health-triggered emergency curtailment"
        elif iv.lambda_boost >= 0.015:
            health_trigger = "Moderate hospital-linked policy tightening"
        else:
            health_trigger = "Standard baseline health feedback"

        actions.append(
            {
                "step": str(step_idx),
                "region": region,
                "start_date": action_date,
                "full_rollout_date": full_date,
                "start_day": f"{iv.start_day:.0f}",
                "ramp_days": f"{iv.ramp_days:.0f}",
                "pace": pace,
                "health_trigger": health_trigger,
                "annual_fossil_cut_pct": f"{annual_cut_pct:.0f}%",
                "summary": (
                    f"Phase {step_idx} ({region}): Begin {pace.lower()} on {action_date} "
                    f"(day {iv.start_day:.0f}), reach full speed by {full_date} "
                    f"({iv.ramp_days:.0f}d ramp, ~{annual_cut_pct:.0f}%/yr fossil-cut pace) "
                    f"with {health_trigger.lower()}."
                ),
            }
        )
    return actions


def print_autopilot_report(
    report: AutopilotReport,
    tipping_grids: Iterable[TippingPointGrid] | None = None,
    grounded: GroundedScenarioResult | None = None,
) -> None:
    """Print a structured, readable summary of PolicyAutopilot results."""
    g = report.goal
    ens_n = report.ranked_policies[0].ensemble.n_runs if report.ranked_policies and report.ranked_policies[0].ensemble else 0

    sep = "=" * 86
    sub = "-" * 86
    print(f"\n{sep}")
    print("  EPIGRID POLICY AUTOPILOT  |  INVERSE POLICY SEARCH & UNCERTAINTY REPORT")
    print(sep)
    metric_label = "pollution / fossil intensity X(t)" if g.goal_metric == "pollution" else "cumulative hospital-days"
    print(f"  Target Goal       : Cut {metric_label} by >= {g.target_hospital_days_reduction * 100:.1f}%")
    print(f"  Horizon           : {report.horizon_days} days")
    print(f"  Regions           : {', '.join(report.regions)}")
    print(f"  Search Budget     : {g.n_candidates} candidate policies | Top-{g.top_k} verified x {ens_n} worlds")
    print(f"  Disruption Weight : {g.disruption_weight:.2f}")
    print(sub)

    if grounded is not None:
        print("\n[0] DATA GROUNDING & PROVENANCE")
        for reg, prov in grounded.provenance.items():
            pm_str = (
                f"{prov['openaq_pm25_mean']:.1f} ug/m3 ({prov['openaq_station']})"
                if prov.get("openaq_pm25_mean") is not None
                else "unavailable (fallback)"
            )
            print(
                f"  {reg:<20} x0={prov['x0']:.3f} | kappa={prov['kappa']:.5f} | "
                f"h0={prov['h0']:.0f} | OpenAQ={pm_str}"
            )
            print(f"    -> x0 src : {', '.join(prov['x0_sources'])}")
            print(f"    -> h0 src : {prov['h0_source']}")
        if grounded.coupling_provenance:
            pairs = ", ".join(f"{k}={v:.4f}" for k, v in grounded.coupling_provenance.items())
            print(f"  Coupling Matrix     : {pairs}")

    print("\n[1] RANKED POLICY CANDIDATES")
    header = (
        f"  {'Rank':<5} {'ID':<9} {'Det.Cut':>8} {'P50 Cut':>8} "
        f"{'90% Band [P10..P90]':>21} {'Robustness':>12} {'Disrupt':>8} {'Score':>8}"
    )
    print(header)
    print("  " + "-" * (len(header) - 2))

    for pol in report.ranked_policies:
        if pol.ensemble:
            e = pol.ensemble
            band = f"[{e.p10_reduction * 100:5.1f}%..{e.p90_reduction * 100:5.1f}%]"
            p50_str = f"{e.p50_reduction * 100:6.1f}%"
            rob_str = f"{e.robustness_score * 100:5.1f}%"
        else:
            band = "N/A"
            p50_str = "N/A"
            rob_str = "N/A"
        print(
            f"  #{pol.rank:<4} {pol.policy_id:<9} {pol.deterministic_reduction * 100:7.1f}% "
            f"{p50_str:>8} {band:>21} {rob_str:>12} {pol.disruption_cost:8.3f} {pol.objective_score:8.3f}"
        )

    if report.ranked_policies:
        best = report.ranked_policies[0]
        print(f"\n[2] RECOMMENDED POLICY SCHEDULE ({best.policy_id})")
        if best.ensemble:
            if g.goal_metric == "pollution":
                metric_line = (
                    f"P50 Pollution-Days (sum X): {best.ensemble.baseline_hospital_days_p50:,.1f} -> "
                    f"{best.ensemble.policy_hospital_days_p50:,.1f}"
                )
            else:
                metric_line = (
                    f"P50 Hospital-Days: {best.ensemble.baseline_hospital_days_p50:,.0f} -> "
                    f"{best.ensemble.policy_hospital_days_p50:,.0f}"
                )
            print(
                f"  Confidence: Robust in {best.ensemble.robustness_score * 100:.1f}% of plausible worlds "
                f"({best.ensemble.n_runs} Monte Carlo runs) | {metric_line}"
            )
        r_hdr = (
            f"  {'Region':<22} {'Start Day':>10} {'Ramp(d)':>8} "
            f"{'Kappa+':>9} {'Lambda+':>9} {'Base X(T)':>10} {'Pol X(T)':>10}"
        )
        print(r_hdr)
        print("  " + "-" * (len(r_hdr) - 2))
        for region in report.regions:
            iv = best.schedule[region]
            bx = report.baseline_final_x.get(region, 0.0)
            px = best.deterministic_final_x.get(region, 0.0)
            print(
                f"  {region:<22} {iv.start_day:10.1f} {iv.ramp_days:8.1f} "
                f"{iv.kappa_boost:9.5f} {iv.lambda_boost:9.5f} {bx:10.3f} {px:10.3f}"
            )

        actions = build_action_plan(report)
        if actions:
            print(f"\n  WHAT WE SHOULD DO ({best.policy_id} ACTION PLAN):")
            for act in actions:
                print(f"    -> {act['summary']}")

    grids = list(tipping_grids or [])
    if grids:
        print("\n[3] TIPPING-POINT REGIME SUMMARY (Point of No Return)")
        t_hdr = f"  {'Region':<22} {'Recoverable Area':>18} {'Threshold X(T)':>15} {'Min Kappa @ x0~0.5':>20}"
        print(t_hdr)
        print("  " + "-" * (len(t_hdr) - 2))
        for grid in grids:
            rec_frac = float(np.mean(grid.final_x_matrix <= grid.recoverable_threshold_x))
            mid_idx = int(np.argmin(np.abs(grid.x0_values - 0.50)))
            row = grid.final_x_matrix[mid_idx, :]
            ok_kappas = grid.kappa_values[row <= grid.recoverable_threshold_x]
            min_k = f"{ok_kappas[0]:.4f}" if len(ok_kappas) > 0 else "Locked-in"
            print(
                f"  {grid.region:<22} {rec_frac * 100:6.1f}% {_bar(rec_frac, 10)} "
                f"{grid.recoverable_threshold_x:14.2f} {min_k:>20}"
            )

    if report.ranked_policies and report.ranked_policies[0].evidence_citations:
        print("\n[4] RAG EVIDENCE CITATIONS")
        for idx, cite in enumerate(report.ranked_policies[0].evidence_citations, start=1):
            print(f"  [{idx}] {cite['title']} ({cite['source']})")
            print(f"      \"{cite['snippet']}...\"")

    feasibility = build_feasibility_suggestions(report)
    print(f"\n[4] FEASIBILITY & SUGGESTIONS [{feasibility['status']}]")
    print(f"  {feasibility['summary']}")
    for idx, sug in enumerate(feasibility["suggestions"], start=1):
        print(f"    {idx}. {sug}")

    plants_by_region = load_top_operating_plants(report.regions)
    plant_briefs = build_plant_impact_brief(report, grounded=grounded, plants_by_region=plants_by_region)
    if any(plant_briefs.values()):
        print("\n[5] PLANT-LEVEL & CITY IMPACT BRIEF (Partial Curtailment - No Full Shutdown)")
        for region in report.regions:
            entries = plant_briefs.get(region, [])
            if not entries:
                continue
            print(f"  {region}:")
            for entry in entries:
                print(f"    * {entry['impact_summary']}")

    grid_alts = build_grid_alternatives_plan(report, plants_by_region=plants_by_region)
    if grid_alts:
        print("\n[6] GRID ALTERNATIVES & HOUSEHOLD ELECTRICITY SUPPLY")
        for region in report.regions:
            plan = grid_alts.get(region)
            if not plan:
                continue
            print(
                f"  {region}: Curtailing {plan['curtailed_mw']:,.0f} MW (~{plan['curtailment_pct']}%) | "
                f"Retained online coal: {plan['retained_coal_mw']:,.0f} MW"
            )
            for opt in plan["replacement_options"]:
                print(f"    + {opt}")

    print(f"{sep}\n")


def plot_ensemble_fanchart(report: AutopilotReport, output_path: Path) -> Path:
    """Plot P10-P90 uncertainty fan charts for H(t) and X(t) of the top policy."""
    best = report.ranked_policies[0]
    assert best.ensemble is not None
    regions = report.regions[:4]
    n_reg = len(regions)

    fig, axes = plt.subplots(n_reg, 2, figsize=(13, 4.2 * n_reg), squeeze=False)
    for row_idx, region in enumerate(regions):
        fan = best.ensemble.region_fans[region]
        iv = best.schedule[region]
        t = fan.time_days

        # Left: Hospitalizations H(t)
        ax_h = axes[row_idx, 0]
        ax_h.plot(t, fan.baseline_h_p50, "--", color="#6c757d", linewidth=1.8, label="Baseline P50")
        ax_h.fill_between(t, fan.policy_h_p10, fan.policy_h_p90, color="#1f77b4", alpha=0.22, label="Policy P10-P90")
        ax_h.plot(t, fan.policy_h_p50, color="#1f77b4", linewidth=2.2, label=f"{best.policy_id} P50")
        ax_h.axvline(iv.start_day, color="#d62728", linestyle=":", linewidth=1.5, label=f"Start day ({iv.start_day:.0f})")
        ax_h.set_title(f"{region} - Hospitalized H(t) Ensemble")
        ax_h.set_xlabel("Days")
        ax_h.set_ylabel("Hospitalized (H)")
        ax_h.grid(True, alpha=0.25)
        ax_h.legend(fontsize=8)

        # Right: Fossil Dependency X(t)
        ax_x = axes[row_idx, 1]
        ax_x.plot(t, fan.baseline_x_p50, "--", color="#6c757d", linewidth=1.8, label="Baseline P50")
        ax_x.fill_between(t, fan.policy_x_p10, fan.policy_x_p90, color="#2ca02c", alpha=0.22, label="Policy P10-P90")
        ax_x.plot(t, fan.policy_x_p50, color="#2ca02c", linewidth=2.2, label=f"{best.policy_id} P50")
        ax_x.axvline(iv.start_day, color="#d62728", linestyle=":", linewidth=1.5, label=f"Start day ({iv.start_day:.0f})")
        ax_x.set_ylim(0.0, 1.0)
        ax_x.set_title(f"{region} - Fossil Dependency X(t) Ensemble")
        ax_x.set_xlabel("Days")
        ax_x.set_ylabel("Fossil Share X (0-1)")
        ax_x.grid(True, alpha=0.25)
        ax_x.legend(fontsize=8)

    fig.suptitle(
        f"Policy Autopilot Fan Chart ({best.policy_id}) - Robust in {best.ensemble.robustness_score * 100:.1f}% of {best.ensemble.n_runs} Worlds",
        fontsize=13,
        fontweight="bold",
    )
    fig.tight_layout(rect=[0, 0, 1, 0.96])
    fig.savefig(output_path, dpi=150)
    plt.close(fig)
    return output_path


def plot_policy_ranking_bars(report: AutopilotReport, output_path: Path) -> Path:
    """Grouped bar chart comparing top-k policies on reduction, robustness, and disruption."""
    policies = report.ranked_policies
    labels = [f"#{p.rank} {p.policy_id}" for p in policies]
    p50_cuts = [
        (p.ensemble.p50_reduction * 100) if p.ensemble else (p.deterministic_reduction * 100)
        for p in policies
    ]
    robustness = [(p.ensemble.robustness_score * 100) if p.ensemble else 0.0 for p in policies]
    disruption = [p.disruption_cost * 100 for p in policies]

    x = np.arange(len(labels))
    width = 0.26

    fig, ax = plt.subplots(figsize=(10.5, 5.2))
    b1 = ax.bar(x - width, p50_cuts, width, label="Median H-Days Cut (%)", color="#1f77b4")
    b2 = ax.bar(x, robustness, width, label="Robustness (% Worlds)", color="#2ca02c")
    b3 = ax.bar(x + width, disruption, width, label="Disruption Index (x100)", color="#ff7f0e")

    target_pct = report.goal.target_hospital_days_reduction * 100
    ax.axhline(target_pct, color="#d62728", linestyle="--", linewidth=1.4, label=f"Target Cut ({target_pct:.0f}%)")

    for bars in (b1, b2, b3):
        for bar in bars:
            h = bar.get_height()
            ax.annotate(
                f"{h:.1f}",
                xy=(bar.get_x() + bar.get_width() / 2, h),
                xytext=(0, 3),
                textcoords="offset points",
                ha="center",
                va="bottom",
                fontsize=8,
            )

    ax.set_xticks(x)
    ax.set_xticklabels(labels)
    ax.set_ylabel("Percentage / Index")
    ax.set_title("Top Ranked Policies: Impact vs. Robustness vs. Disruption")
    ax.grid(True, axis="y", alpha=0.25)
    ax.legend()
    fig.tight_layout()
    fig.savefig(output_path, dpi=150)
    plt.close(fig)
    return output_path


def plot_intervention_timeline(report: AutopilotReport, output_path: Path) -> Path:
    """Gantt-style timeline of regional policy start_day and ramp_days for #1 policy."""
    best = report.ranked_policies[0]
    regions = report.regions

    fig, ax = plt.subplots(figsize=(10.5, max(3.6, 1.2 * len(regions) + 1.5)))
    y_pos = np.arange(len(regions))

    for idx, region in enumerate(regions):
        iv = best.schedule[region]
        # Pre-action baseline period
        ax.barh(idx, iv.start_day, left=0.0, height=0.45, color="#dee2e6", edgecolor="#adb5bd", label="Pre-policy" if idx == 0 else "")
        # Ramp period
        ax.barh(idx, iv.ramp_days, left=iv.start_day, height=0.45, color="#ffb703", edgecolor="#fb8500", label="Ramp-up" if idx == 0 else "")
        # Full active period
        active_start = iv.start_day + iv.ramp_days
        remaining = max(0.0, report.horizon_days - active_start)
        ax.barh(idx, remaining, left=active_start, height=0.45, color="#2a9d8f", edgecolor="#1d7874", label="Full Phase-Out" if idx == 0 else "")
        ax.text(
            iv.start_day + 4,
            idx,
            f"start={iv.start_day:.0f}d, ramp={iv.ramp_days:.0f}d, dk={iv.kappa_boost:.3f}",
            va="center",
            fontsize=8.5,
            color="#111111",
            fontweight="bold",
        )

    ax.set_yticks(y_pos)
    ax.set_yticklabels(regions)
    ax.invert_yaxis()
    ax.set_xlim(0, report.horizon_days)
    ax.set_xlabel("Simulation Day")
    ax.set_title(f"Regional Policy Rollout Timeline ({best.policy_id})")
    ax.grid(True, axis="x", alpha=0.25)
    ax.legend(loc="lower right")
    fig.tight_layout()
    fig.savefig(output_path, dpi=150)
    plt.close(fig)
    return output_path


def plot_tipping_point_heatmaps(grids: list[TippingPointGrid], output_path: Path) -> Path:
    """2D heatmap of final fossil dependency X(T) across x0 and kappa."""
    grids = grids[:4]
    n = len(grids)
    fig, axes = plt.subplots(1, n, figsize=(6.2 * n, 5.0), squeeze=False)

    for idx, grid in enumerate(grids):
        ax = axes[0, idx]
        im = ax.imshow(
            grid.final_x_matrix,
            origin="lower",
            aspect="auto",
            extent=[
                float(grid.kappa_values[0]),
                float(grid.kappa_values[-1]),
                float(grid.x0_values[0]),
                float(grid.x0_values[-1]),
            ],
            cmap="RdYlGn_r",
            vmin=0.0,
            vmax=0.9,
        )
        # Contour marking recoverable vs locked-in boundary
        K, X0 = np.meshgrid(grid.kappa_values, grid.x0_values)
        if np.min(grid.final_x_matrix) < grid.recoverable_threshold_x < np.max(grid.final_x_matrix):
            cs = ax.contour(
                K,
                X0,
                grid.final_x_matrix,
                levels=[grid.recoverable_threshold_x],
                colors=["#111111"],
                linewidths=2.0,
                linestyles="--",
            )
            ax.clabel(cs, fmt={grid.recoverable_threshold_x: f"Tipping X={grid.recoverable_threshold_x:.2f}"}, fontsize=8)

        ax.set_title(f"{grid.region} - Final X(T) after {grid.horizon_days}d")
        ax.set_xlabel("Policy Speed kappa (1/day)")
        ax.set_ylabel("Initial Fossil Dependency x0")
        fig.colorbar(im, ax=ax, label="Final X(T)")

    fig.suptitle("Tipping-Point Map: Recoverable (Green) vs. Locked-In Fossil (Red)", fontsize=12.5, fontweight="bold")
    fig.tight_layout(rect=[0, 0, 1, 0.94])
    fig.savefig(output_path, dpi=150)
    plt.close(fig)
    return output_path


def save_report_json(report: AutopilotReport, output_path: Path) -> Path:
    """Persist structured Autopilot results to JSON for downstream inspection."""
    plants_by_region = load_top_operating_plants(report.regions)
    payload = {
        "goal": {
            "target_hospital_days_reduction": report.goal.target_hospital_days_reduction,
            "disruption_weight": report.goal.disruption_weight,
            "n_candidates": report.goal.n_candidates,
            "top_k": report.goal.top_k,
        },
        "regions": report.regions,
        "horizon_days": report.horizon_days,
        "baseline_final_x": report.baseline_final_x,
        "recommended_action_plan": build_action_plan(report),
        "feasibility": build_feasibility_suggestions(report),
        "plant_impact_brief": build_plant_impact_brief(report, plants_by_region=plants_by_region),
        "grid_alternatives": build_grid_alternatives_plan(report, plants_by_region=plants_by_region),
        "ranked_policies": [
            {
                "rank": p.rank,
                "policy_id": p.policy_id,
                "deterministic_reduction": p.deterministic_reduction,
                "disruption_cost": p.disruption_cost,
                "objective_score": p.objective_score,
                "robustness_score": p.ensemble.robustness_score if p.ensemble else None,
                "p10_reduction": p.ensemble.p10_reduction if p.ensemble else None,
                "p50_reduction": p.ensemble.p50_reduction if p.ensemble else None,
                "p90_reduction": p.ensemble.p90_reduction if p.ensemble else None,
                "schedule": {
                    reg: {
                        "start_day": iv.start_day,
                        "ramp_days": iv.ramp_days,
                        "kappa_boost": iv.kappa_boost,
                        "lambda_boost": iv.lambda_boost,
                    }
                    for reg, iv in p.schedule.items()
                },
            }
            for p in report.ranked_policies
        ],
    }
    output_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return output_path


def _next_run_dir(base_dir: Path, regions: list[str]) -> Path:
    """Create a unique timestamped run folder so previous outputs are never overwritten."""
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    slug = "_".join(r.replace("India_", "").replace("UK_", "") for r in regions[:2]) or "run"
    if len(regions) > 2:
        slug = f"{slug}_plus{len(regions) - 2}"
    candidate = base_dir / f"run_{stamp}_{slug}"
    suffix = 2
    while candidate.exists():
        candidate = base_dir / f"run_{stamp}_{slug}_{suffix}"
        suffix += 1
    candidate.mkdir(parents=True, exist_ok=True)
    return candidate


def generate_all_plots(
    report: AutopilotReport,
    tipping_grids: list[TippingPointGrid] | None = None,
    output_dir: Path | str = "outputs/autopilot",
) -> list[Path]:
    """Generate all Autopilot charts and JSON summary into a unique run folder under output_dir."""
    base_dir = Path(output_dir)
    base_dir.mkdir(parents=True, exist_ok=True)
    out_dir = _next_run_dir(base_dir, report.regions)

    saved: list[Path] = []
    if report.ranked_policies and report.ranked_policies[0].ensemble is not None:
        saved.append(plot_ensemble_fanchart(report, out_dir / "autopilot_ensemble_fanchart.png"))
    if report.ranked_policies:
        saved.append(plot_policy_ranking_bars(report, out_dir / "autopilot_policy_ranking.png"))
        saved.append(plot_intervention_timeline(report, out_dir / "autopilot_timeline_gantt.png"))
    if tipping_grids:
        saved.append(plot_tipping_point_heatmaps(tipping_grids, out_dir / "autopilot_tipping_point_heatmap.png"))
    saved.append(save_report_json(report, out_dir / "autopilot_report.json"))
    return saved
