from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import date, timedelta
import json
import math
from pathlib import Path
from typing import Any

from core.parameters import ModelParameters
from core.runner import Scenario
from ingestion.openaq import OpenAQClient, OpenAQRegionSnapshot, REGION_CENTROIDS


# Map EPIGRID region keys to state names in data/processed/ind_normalized_records.jsonl
INDIA_REGION_TO_STATE: dict[str, str] = {
    "India_UttarPradesh": "Uttar Pradesh",
    "India_Maharashtra": "Maharashtra",
    "India_Delhi": "Delhi",
    "India_Bihar": "Bihar",
    "India_WestBengal": "West Bengal",
    "India_MadhyaPradesh": "Madhya Pradesh",
    "India_TamilNadu": "Tamil Nadu",
    "India_Rajasthan": "Rajasthan",
    "India_Karnataka": "Karnataka",
    "India_Gujarat": "Gujarat",
    "India_Haryana": "Haryana",
    "India_Telangana": "Telangana",
}


@dataclass(frozen=True)
class GroundedScenarioResult:
    """A Scenario paired with full data-grounding provenance."""

    scenario: Scenario
    provenance: dict[str, dict[str, Any]] = field(default_factory=dict)
    coupling_provenance: dict[str, float] = field(default_factory=dict)


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r_km = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2.0 * r_km * math.asin(math.sqrt(a))


def compute_coupling_matrix(regions: list[str]) -> tuple[dict[tuple[str, str], float], dict[str, float]]:
    """Compute distance-decay transboundary coupling weights between regions."""
    coupling: dict[tuple[str, str], float] = {}
    provenance: dict[str, float] = {}

    for src in regions:
        for dst in regions:
            if src == dst:
                continue
            c_src = REGION_CENTROIDS.get(src)
            c_dst = REGION_CENTROIDS.get(dst)
            if c_src is None or c_dst is None:
                weight = 0.02
            else:
                dist_km = _haversine_km(c_src[0], c_src[1], c_dst[0], c_dst[1])
                # Decay over 800 km characteristic transport scale, bounded to [0.005, 0.12]
                weight = max(0.005, min(0.12, 0.12 * math.exp(-dist_km / 800.0)))
                # Prevailing downwind boost for known pairs
                if (src, dst) in {("UK_Yorkshire", "UK_SouthEast"), ("India_Delhi", "India_UttarPradesh")}:
                    weight = min(0.15, weight * 1.35)
            weight = round(weight, 5)
            coupling[(src, dst)] = weight
            provenance[f"{src}->{dst}"] = weight
    return coupling, provenance


def _load_india_energy_mix(
    region: str,
    records_path: Path,
) -> tuple[float | None, float | None, str | None]:
    """Extract latest fossil share (0-1) and daily decay trend kappa from normalized energy records."""
    state_name = INDIA_REGION_TO_STATE.get(region)
    if not state_name or not records_path.exists():
        return None, None, None

    yearly_fossil: dict[int, float] = {}
    yearly_clean: dict[int, float] = {}

    with records_path.open("r", encoding="utf-8") as fh:
        for line in fh:
            if state_name not in line:
                continue
            row = json.loads(line)
            if row.get("region") != state_name:
                continue
            meta = row.get("metadata") or {}
            if meta.get("category") != "Electricity generation" or meta.get("subcategory") != "Aggregate fuel":
                continue
            var = meta.get("variable")
            year = int(row["period"])
            val = float(row["value"] or 0.0)
            if var == "Fossil":
                yearly_fossil[year] = val
            elif var == "Clean":
                yearly_clean[year] = val

    common_years = sorted(set(yearly_fossil) & set(yearly_clean))
    if not common_years:
        return None, None, None

    shares: dict[int, float] = {}
    for yr in common_years:
        total = yearly_fossil[yr] + yearly_clean[yr]
        if total > 0:
            shares[yr] = yearly_fossil[yr] / total

    if not shares:
        return None, None, None

    latest_yr = max(shares)
    latest_share = shares[latest_yr]

    # Estimate baseline daily decay rate kappa from multi-year fossil share trend
    kappa_est = 0.0015  # default slow baseline transition when fossil share is sticky/growing
    if len(shares) >= 2:
        first_yr = min(shares)
        span_days = max(365, (latest_yr - first_yr) * 365)
        share_drop = shares[first_yr] - shares[latest_yr]
        if share_drop > 0.005 and shares[first_yr] > 0:
            # Exponential decay approximation: share(t) = share(0) * exp(-kappa * t)
            kappa_est = max(0.0005, min(0.01, -math.log(max(shares[latest_yr], 1e-4) / shares[first_yr]) / span_days))
        else:
            kappa_est = 0.0010

    return float(latest_share), float(round(kappa_est, 6)), f"Ember/India energy ({latest_yr}, fossil={latest_share:.1%})"


def _load_ground_truth_h0(region: str, root: Path) -> float | None:
    gt_path = root / "data" / "ground_truth" / f"NHS_hospitalization_{region}.json"
    if not gt_path.exists():
        return None
    try:
        data = json.loads(gt_path.read_text(encoding="utf-8"))
        series = data.get("hospitalization_timeseries") or []
        if series:
            first_val = series[0]
            if isinstance(first_val, dict):
                return float(first_val.get("value", 0.0))
            return float(first_val)
    except Exception:
        return None
    return None


class DynamicScenarioBuilder:
    """Builds a data-grounded Scenario using OpenAQ, energy mix records, and ParameterEstimator."""

    def __init__(
        self,
        root: Path | None = None,
        openaq_client: OpenAQClient | None = None,
    ):
        self.root = root or Path(".")
        self.openaq = openaq_client or OpenAQClient()

    def build(
        self,
        regions: list[str],
        horizon_days: int = 365,
        use_openaq: bool = True,
        use_estimator: bool = True,
    ) -> GroundedScenarioResult:
        init_path = self.root / "math" / "initial_values.json"
        init_data = json.loads(init_path.read_text(encoding="utf-8"))
        defaults = init_data["defaults"]
        ind_records_path = self.root / "data" / "processed" / "ind_normalized_records.jsonl"

        start = date(2025, 1, 1)
        end = start + timedelta(days=horizon_days - 1)

        estimator = None
        if use_estimator:
            try:
                from core.parameter_estimator import ParameterEstimator

                estimator = ParameterEstimator()
            except Exception:
                estimator = None

        params_by_region: dict[str, ModelParameters] = {}
        provenance: dict[str, dict[str, Any]] = {}

        for region in regions:
            reg_init = init_data.get(region)
            if reg_init is None:
                raise ValueError(f"Region {region!r} not found in math/initial_values.json")

            # 1. Start from ParameterEstimator (if enabled) or defaults
            if estimator is not None:
                try:
                    base_params = estimator.estimate_for_scenario(
                        region=region,
                        scenario_description=f"Baseline energy-health simulation for {region}",
                        start_date=start.isoformat(),
                        end_date=end.isoformat(),
                        use_cache=True,
                    )
                    prior_src = "ParameterEstimator (RAG/LLM or deterministic fallback)"
                except Exception:
                    base_params = self._from_defaults(region, reg_init, defaults)
                    prior_src = "math/initial_values.json defaults (estimator error fallback)"
            else:
                base_params = self._from_defaults(region, reg_init, defaults)
                prior_src = "math/initial_values.json defaults"

            # 2. Ground x0 & baseline kappa from energy mix + OpenAQ PM2.5
            energy_share, energy_kappa, energy_src = _load_india_energy_mix(region, ind_records_path)
            pm25_snap: OpenAQRegionSnapshot | None = None
            if use_openaq:
                try:
                    pm25_snap = self.openaq.fetch_region_daily_snapshot(region, parameter="pm25", limit=60)
                except Exception:
                    pm25_snap = None

            x0_val = float(base_params.x0)
            kappa_val = float(base_params.kappa)
            x0_sources: list[str] = []

            if energy_share is not None:
                x0_val = energy_share
                x0_sources.append(energy_src or "India energy mix")
            if energy_kappa is not None:
                kappa_val = energy_kappa

            if pm25_snap and pm25_snap.mean_value is not None:
                # Normalize PM2.5 relative to 80 ug/m3 high-pollution reference
                pm25_index = max(0.05, min(0.95, pm25_snap.mean_value / 80.0))
                if energy_share is not None:
                    x0_val = round(0.65 * energy_share + 0.35 * pm25_index, 4)
                else:
                    x0_val = round(pm25_index, 4)
                x0_sources.append(
                    f"OpenAQ {pm25_snap.station_name} (mean PM2.5={pm25_snap.mean_value:.1f} {pm25_snap.unit}, n={pm25_snap.sample_count}d)"
                )

            # 3. Dynamic h0 (ground truth JSON if present, else PM2.5-adjusted baseline)
            gt_h0 = _load_ground_truth_h0(region, self.root)
            h0_val = float(base_params.h0)
            i0_val = float(base_params.i0)
            e0_val = float(base_params.e0)
            if gt_h0 is not None:
                h0_val = gt_h0
                h0_src = f"data/ground_truth/NHS_hospitalization_{region}.json"
            elif pm25_snap and pm25_snap.mean_value is not None:
                # WHO 24h guideline ~ 15 ug/m3; excess pollution scales active respiratory burden
                excess_factor = 1.0 + max(0.0, (pm25_snap.mean_value - 15.0) / 50.0)
                h0_val = round(float(reg_init["h0"]) * excess_factor, 1)
                i0_val = round(float(reg_init["i0"]) * excess_factor, 1)
                e0_val = round(float(reg_init["e0"]) * excess_factor, 1)
                h0_src = f"PM2.5-scaled baseline (factor={excess_factor:.2f}x from {pm25_snap.mean_value:.1f} ug/m3)"
            else:
                h0_src = "math/initial_values.json"

            params_by_region[region] = replace(
                base_params,
                x0=float(max(0.01, min(0.99, x0_val))),
                kappa=float(kappa_val),
                h0=h0_val,
                i0=i0_val,
                e0=e0_val,
            )
            provenance[region] = {
                "x0": params_by_region[region].x0,
                "x0_sources": x0_sources or ["math/initial_values.json"],
                "kappa": params_by_region[region].kappa,
                "kappa_source": energy_src or prior_src,
                "h0": params_by_region[region].h0,
                "h0_source": h0_src,
                "priors_source": prior_src,
                "openaq_pm25_mean": pm25_snap.mean_value if pm25_snap else None,
                "openaq_station": pm25_snap.station_name if pm25_snap else None,
            }

        # 4. Data-driven transboundary coupling matrix
        coupling_matrix, coupling_prov = compute_coupling_matrix(regions)

        scenario = Scenario(
            description=f"Data-grounded Policy Autopilot for {', '.join(regions)}",
            start_date=start.isoformat(),
            end_date=end.isoformat(),
            regions=regions,
            parameters=params_by_region,
            coupling_matrix=coupling_matrix,
        )
        return GroundedScenarioResult(
            scenario=scenario,
            provenance=provenance,
            coupling_provenance=coupling_prov,
        )

    def _from_defaults(
        self,
        region: str,
        reg_init: dict[str, Any],
        defaults: dict[str, Any],
    ) -> ModelParameters:
        return ModelParameters(
            region=region,
            beta_base=float(defaults["beta_base"]),
            sigma=float(defaults["sigma"]),
            gamma=float(defaults["gamma"]),
            eta=float(defaults["eta"]),
            rho=float(defaults["rho"]),
            omega=float(defaults["omega"]),
            beta_sensitivity=float(defaults["beta_sensitivity"]),
            x_scale=float(defaults["x_scale"]),
            kappa=float(defaults["kappa"]),
            lambda_rate=float(defaults["lambda_rate"]),
            psi_transport=float(defaults["psi_transport"]),
            phi_transport=float(defaults["phi_transport"]),
            transboundary_lag_days=int(defaults["transboundary_lag_days"]),
            s0=float(reg_init["s0"]),
            e0=float(reg_init["e0"]),
            i0=float(reg_init["i0"]),
            h0=float(reg_init["h0"]),
            r0=float(reg_init["r0"]),
            x0=float(reg_init["x0"]),
            pollution_lag_days=int(defaults["pollution_lag_days"]),
            policy_response_days=int(defaults["policy_response_days"]),
        )
