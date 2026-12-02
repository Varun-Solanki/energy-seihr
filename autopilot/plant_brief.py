from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
import json
from pathlib import Path
from typing import Any

from autopilot.grounding import GroundedScenarioResult, INDIA_REGION_TO_STATE
from autopilot.schemas import AutopilotReport


DEFAULT_TRACKER_PATH = Path("data/raw/global/Global-Coal-Plant-Tracker-July-2026.xlsx")

REGION_TRACKER_FILTERS: dict[str, tuple[str, tuple[str, ...]]] = {
    "UK_Yorkshire": ("United Kingdom", ("yorkshire",)),
    "UK_SouthEast": ("United Kingdom", ("south east", "kent", "essex", "surrey", "london")),
}


@dataclass(frozen=True)
class CoalPlantSummary:
    """Aggregated operating coal plant record from Global Coal Plant Tracker."""

    plant_name: str
    region: str
    city_or_district: str
    state: str
    total_mw: float
    unit_count: int
    avg_age_years: float | None
    annual_co2_mt: float
    technology: str


def load_top_operating_plants(
    regions: list[str],
    tracker_path: Path = DEFAULT_TRACKER_PATH,
    top_n_per_region: int = 3,
) -> dict[str, list[CoalPlantSummary]]:
    """Extract top operating coal plants by MW capacity for each EPIGRID region."""
    if not tracker_path.exists():
        return {r: [] for r in regions}

    try:
        import openpyxl
    except ImportError:
        return {r: [] for r in regions}

    # Build lookup criteria: region -> (country_name, tuple_of_subnational_substrings)
    filters: dict[str, tuple[str, tuple[str, ...]]] = {}
    for reg in regions:
        if reg in REGION_TRACKER_FILTERS:
            filters[reg] = REGION_TRACKER_FILTERS[reg]
        elif reg in INDIA_REGION_TO_STATE:
            filters[reg] = ("India", (INDIA_REGION_TO_STATE[reg].lower(),))

    if not filters:
        return {r: [] for r in regions}

    target_countries = {v[0] for v in filters.values()}
    grouped: dict[tuple[str, str], dict[str, Any]] = defaultdict(
        lambda: {
            "mw": 0.0,
            "units": 0,
            "ages": [],
            "co2": 0.0,
            "city": "",
            "state": "",
            "tech": "",
        }
    )

    wb = openpyxl.load_workbook(tracker_path, read_only=True, data_only=True)
    if "Units" not in wb.sheetnames:
        wb.close()
        return {r: [] for r in regions}

    ws = wb["Units"]
    rows_iter = ws.iter_rows(values_only=True)
    header = next(rows_iter, None)
    if not header:
        wb.close()
        return {r: [] for r in regions}

    col_idx = {name: i for i, name in enumerate(header)}
    i_country = col_idx.get("Country/Area", 2)
    i_plant = col_idx.get("Plant name", 5)
    i_mw = col_idx.get("Capacity (MW)", 9)
    i_status = col_idx.get("Status", 10)
    i_tech = col_idx.get("Combustion technology", 16)
    i_loc = col_idx.get("Location", 24)
    i_major = col_idx.get("Major area (prefecture, district)", 26)
    i_subnat = col_idx.get("Subnational unit (province, state)", 27)
    i_age = col_idx.get("Plant age (years)", 46)
    i_co2 = col_idx.get("Annual CO2 (million tonnes / annum)", 49)

    for row in rows_iter:
        country = row[i_country]
        if country not in target_countries:
            continue
        status = str(row[i_status] or "").strip().lower()
        if status != "operating":
            continue

        subnat = str(row[i_subnat] or "").strip()
        subnat_low = subnat.lower()
        matched_region = None
        for reg, (c_name, needles) in filters.items():
            if country == c_name and any(n in subnat_low for n in needles):
                matched_region = reg
                break
        if matched_region is None:
            continue

        plant = str(row[i_plant] or "Unknown Plant").strip()
        entry = grouped[(matched_region, plant)]
        entry["mw"] += float(row[i_mw] or 0.0)
        entry["units"] += 1
        if row[i_age] is not None:
            try:
                entry["ages"].append(float(row[i_age]))
            except (TypeError, ValueError):
                pass
        if row[i_co2] is not None:
            try:
                entry["co2"] += float(row[i_co2])
            except (TypeError, ValueError):
                pass
        city = str(row[i_major] or row[i_loc] or "").strip()
        if city and not entry["city"]:
            entry["city"] = city
        if subnat and not entry["state"]:
            entry["state"] = subnat
        tech = str(row[i_tech] or "").strip()
        if tech and not entry["tech"]:
            entry["tech"] = tech

    wb.close()

    by_region: dict[str, list[CoalPlantSummary]] = {r: [] for r in regions}
    for (reg, plant), agg in grouped.items():
        avg_age = float(sum(agg["ages"]) / len(agg["ages"])) if agg["ages"] else None
        by_region[reg].append(
            CoalPlantSummary(
                plant_name=plant,
                region=reg,
                city_or_district=agg["city"] or "Regional grid",
                state=agg["state"] or reg,
                total_mw=round(agg["mw"], 1),
                unit_count=agg["units"],
                avg_age_years=round(avg_age, 1) if avg_age is not None else None,
                annual_co2_mt=round(agg["co2"], 2),
                technology=agg["tech"] or "coal",
            )
        )

    for reg in by_region:
        by_region[reg].sort(key=lambda p: p.total_mw, reverse=True)
        by_region[reg] = by_region[reg][:top_n_per_region]

    return by_region


def build_feasibility_suggestions(report: AutopilotReport) -> dict[str, Any]:
    """Assess whether the goal is achievable and generate concrete fallback suggestions."""
    if not report.ranked_policies:
        return {
            "achievable": False,
            "status": "NO_CANDIDATES",
            "summary": "No candidate policies were evaluated.",
            "suggestions": ["Increase candidate budget or verify scenario parameters."],
        }

    best = report.ranked_policies[0]
    target = report.goal.target_hospital_days_reduction
    det_cut = best.deterministic_reduction
    p50_cut = best.ensemble.p50_reduction if best.ensemble else det_cut
    p90_cut = best.ensemble.p90_reduction if best.ensemble else det_cut
    rob = best.ensemble.robustness_score if best.ensemble else 0.0

    if p50_cut >= target and rob >= 0.50:
        return {
            "achievable": True,
            "status": "ACHIEVABLE",
            "summary": (
                f"Target ({target * 100:.1f}%) is achievable: {best.policy_id} delivers "
                f"{p50_cut * 100:.1f}% median cut (robust in {rob * 100:.1f}% of worlds)."
            ),
            "suggestions": [
                "Lock in early start_day so the health->policy feedback loop compounds before peak burden.",
                "Monitor OpenAQ PM2.5 weekly during ramp-up to verify X(t) tracks the target trajectory.",
            ],
        }

    suggestions = [
        (
            f"Calibrate target to realistic supply-side ceiling: current grid phase-out achieves "
            f"{p50_cut * 100:.1f}% median cut (up to {p90_cut * 100:.1f}% at P90) over {report.horizon_days} days; "
            f"consider a {max(10.0, round(p50_cut * 100, -1)):.0f}%–{min(target * 100, round(p90_cut * 100)):.0f}% near-term target."
        ),
        (
            "Pair coal phase-out with direct exposure/health measures (clean cooking/heating, indoor air filtration, "
            "high-PM2.5 respiratory advisories, and hospital triage capacity) — cutting fossil share X to 0 alone "
            "cannot eliminate baseline transmission (beta_base)."
        ),
        (
            "Start phase-out immediately (start_day <= 14) with a smoother ramp if grid stability allows, "
            "and coordinate neighboring upwind regions to reduce transboundary PM2.5 inflow."
        ),
    ]
    return {
        "achievable": False,
        "status": "PARTIALLY_ACHIEVABLE" if p90_cut >= target else "UNLIKELY_UNDER_CURRENT_LEVERS",
        "summary": (
            f"Target ({target * 100:.1f}% cut in {report.horizon_days}d) is not reliably achievable with grid "
            f"phase-out alone: best policy {best.policy_id} reaches {p50_cut * 100:.1f}% median "
            f"(robustness {rob * 100:.1f}%, P90={p90_cut * 100:.1f}%)."
        ),
        "suggestions": suggestions,
    }


def _curtailment_pct(kappa_boost: float) -> int:
    """Map kappa_boost to a partial load-reduction percentage (never 100% shutdown)."""
    # Cap partial curtailment between 15% and 45% so plants stay online for grid stability
    pct = 15 + int(round((min(kappa_boost, 0.04) / 0.04) * 30))
    return max(15, min(45, pct))


def load_regional_clean_capacity(
    region: str,
    records_path: Path = Path("data/processed/ind_normalized_records.jsonl"),
) -> dict[str, float]:
    """Load latest regional installed capacity (MW) by fuel from normalized records."""
    state_name = INDIA_REGION_TO_STATE.get(region)
    if not state_name or not records_path.exists():
        return {}

    latest_yr = -1
    by_year: dict[int, dict[str, float]] = defaultdict(dict)
    with records_path.open("r", encoding="utf-8") as fh:
        for line in fh:
            if state_name not in line:
                continue
            row = json.loads(line)
            if row.get("region") != state_name:
                continue
            meta = row.get("metadata") or {}
            if meta.get("category") != "Capacity" or meta.get("subcategory") != "Fuel":
                continue
            yr = int(row["period"])
            var = str(meta.get("variable") or "")
            val = row.get("value")
            if val is not None and var:
                by_year[yr][var] = float(val)
                if yr > latest_yr:
                    latest_yr = yr

    return by_year.get(latest_yr, {})


def build_plant_impact_brief(
    report: AutopilotReport,
    grounded: GroundedScenarioResult | None = None,
    plants_by_region: dict[str, list[CoalPlantSummary]] | None = None,
) -> dict[str, list[dict[str, Any]]]:
    """Generate plant-level & city-impact partial-curtailment guidance per region."""
    plants_map = plants_by_region or load_top_operating_plants(report.regions)
    best = report.ranked_policies[0] if report.ranked_policies else None

    briefs: dict[str, list[dict[str, Any]]] = {}
    for region in report.regions:
        plants = plants_map.get(region, [])
        prov = grounded.provenance.get(region, {}) if grounded else {}
        station = prov.get("openaq_station") or "regional air-quality monitors"
        pm25 = prov.get("openaq_pm25_mean")
        pm_note = f"{pm25:.1f} ug/m3 PM2.5 at {station}" if pm25 is not None else station
        iv = best.schedule.get(region) if best else None
        start_str = f"day {iv.start_day:.0f}" if iv else "phase 1"
        cut_pct = _curtailment_pct(iv.kappa_boost) if iv else 25

        region_entries: list[dict[str, Any]] = []
        for p in plants:
            age_txt = f"{p.avg_age_years:.0f} yrs old" if p.avg_age_years is not None else "operating"
            curtailed_mw = round(p.total_mw * (cut_pct / 100.0), 0)
            retained_mw = round(p.total_mw - curtailed_mw, 0)
            dispatch_note = (
                f"Keep {retained_mw:,.0f} MW online for grid inertia and reduce output by ~{cut_pct}% "
                f"(-{curtailed_mw:,.0f} MW) during high-PM2.5 windows (no full plant shutdown)"
            )
            region_entries.append(
                {
                    "plant_name": p.plant_name,
                    "city_or_district": p.city_or_district,
                    "total_mw": p.total_mw,
                    "curtailed_mw": curtailed_mw,
                    "retained_mw": retained_mw,
                    "curtailment_pct": cut_pct,
                    "unit_count": p.unit_count,
                    "annual_co2_mt": p.annual_co2_mt,
                    "technology": p.technology,
                    "impact_summary": (
                        f"{p.plant_name} ({p.total_mw:,.0f} MW, {p.unit_count} units, {age_txt}, "
                        f"{p.annual_co2_mt:.1f} Mt CO2/yr) near {p.city_or_district}: "
                        f"{dispatch_note} starting {start_str} to cut local/downwind PM2.5 (currently {pm_note}). "
                        f"Pair with respiratory clinics and grid-worker reskilling in {p.city_or_district}."
                    ),
                }
            )
        briefs[region] = region_entries
    return briefs


def build_grid_alternatives_plan(
    report: AutopilotReport,
    plants_by_region: dict[str, list[CoalPlantSummary]] | None = None,
) -> dict[str, dict[str, Any]]:
    """Recommend clean power replacements so households keep reliable electricity during coal curtailment."""
    plants_map = plants_by_region or load_top_operating_plants(report.regions)
    best = report.ranked_policies[0] if report.ranked_policies else None

    plans: dict[str, dict[str, Any]] = {}
    for region in report.regions:
        iv = best.schedule.get(region) if best else None
        cut_pct = _curtailment_pct(iv.kappa_boost) if iv else 25
        plants = plants_map.get(region, [])
        top_coal_mw = sum(p.total_mw for p in plants)
        cap = load_regional_clean_capacity(region)

        # If regional coal capacity is known, estimate curtailed MW from top plants (or regional coal)
        ref_coal_mw = top_coal_mw if top_coal_mw > 0 else float(cap.get("Coal", 4000.0))
        mw_to_replace = round(ref_coal_mw * (cut_pct / 100.0), 0)

        hydro_mw = float(cap.get("Hydro", 0.0))
        solar_mw = float(cap.get("Solar", 0.0))
        wind_mw = float(cap.get("Wind", 0.0))
        bio_mw = float(cap.get("Bioenergy", 0.0))
        gas_mw = float(cap.get("Gas", 0.0))

        # Practical dispatch mix to replace curtailed MW without blackouts
        hydro_boost_mw = round(min(mw_to_replace * 0.25, max(300.0, hydro_mw * 0.25)), 0)
        solar_bess_mw = round(mw_to_replace * 0.40, 0)
        wind_mw_share = round(mw_to_replace * 0.20, 0)
        peaking_backup_mw = round(max(0.0, mw_to_replace - hydro_boost_mw - solar_bess_mw - wind_mw_share), 0)

        options = [
            (
                f"Hydro / Dam Dispatch (+{hydro_boost_mw:,.0f} MW): Increase hydro reservoir & pumped-storage "
                f"dispatch during evening peak hours (existing regional hydro: {hydro_mw:,.0f} MW) to stabilize voltage."
            ),
            (
                f"Solar + 4h Battery Storage (+{solar_bess_mw:,.0f} MW): Shift daytime household load to solar "
                f"(existing: {solar_mw:,.0f} MW) with utility BESS discharging into evening peak."
            ),
            (
                f"Wind + Bioenergy Firming (+{wind_mw_share:,.0f} MW): Expand wind scheduling "
                f"(existing: {wind_mw:,.0f} MW) and dispatchable bioenergy (existing: {bio_mw:,.0f} MW)."
            ),
            (
                f"Flexible Gas Peaking & Grid Import (+{peaking_backup_mw:,.0f} MW): Keep existing gas "
                f"({gas_mw:,.0f} MW) and interstate grid corridors on standby for sudden demand spikes."
            ),
        ]
        plans[region] = {
            "curtailment_pct": cut_pct,
            "curtailed_mw": mw_to_replace,
            "retained_coal_mw": round(ref_coal_mw - mw_to_replace, 0),
            "replacement_options": options,
        }
    return plans
