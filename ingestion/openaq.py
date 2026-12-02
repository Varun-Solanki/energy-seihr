from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
import json
import os
from pathlib import Path
from typing import Any

import requests

from .base import NormalizedRecord, SourcePayload


# Representative region centroids (lat, lon, country_iso2) for OpenAQ spatial queries
REGION_CENTROIDS: dict[str, tuple[float, float, str]] = {
    "UK_Yorkshire": (53.8008, -1.5491, "GB"),
    "UK_SouthEast": (51.4545, -0.4500, "GB"),
    "India_UttarPradesh": (26.8467, 80.9462, "IN"),
    "India_Maharashtra": (19.0760, 72.8777, "IN"),
    "India_Delhi": (28.6139, 77.2090, "IN"),
    "India_Bihar": (25.5941, 85.1376, "IN"),
    "India_WestBengal": (22.5726, 88.3639, "IN"),
    "India_MadhyaPradesh": (23.2599, 77.4126, "IN"),
    "India_TamilNadu": (13.0827, 80.2707, "IN"),
    "India_Rajasthan": (26.9124, 75.7873, "IN"),
    "India_Karnataka": (12.9716, 77.5946, "IN"),
    "India_Gujarat": (23.0225, 72.5714, "IN"),
    "India_Haryana": (28.4595, 77.0266, "IN"),
    "India_Telangana": (17.3850, 78.4867, "IN"),
}

OPENAQ_PARAM_IDS: dict[str, int] = {
    "pm10": 1,
    "pm25": 2,
    "o3": 3,
    "co": 4,
    "no2": 5,
    "so2": 6,
    "wind_direction": 22,
    "wind_speed": 34,
}


def _load_openaq_api_key() -> str | None:
    key = os.getenv("OPENAQ_API_KEY")
    if key:
        return key.strip().strip('"').strip("'")
    env_path = Path(".env")
    if env_path.exists():
        for line in env_path.read_text(encoding="utf-8").splitlines():
            stripped = line.strip()
            if stripped.startswith("OPENAQ_API_KEY="):
                return stripped.split("=", 1)[1].strip().strip('"').strip("'")
    return None


@dataclass(frozen=True)
class OpenAQRegionSnapshot:
    """Aggregated OpenAQ air-quality snapshot for a region."""

    region: str
    parameter: str
    mean_value: float | None
    latest_value: float | None
    unit: str
    station_name: str | None
    sensor_id: int | None
    sample_count: int
    records: list[NormalizedRecord]


class OpenAQClient:
    """Client for OpenAQ v3 API (air quality & meteorology time series)."""

    source_name = "openaq_v3"
    base_url = "https://api.openaq.org/v3"

    def __init__(self, api_key: str | None = None, timeout: int = 20):
        self.api_key = api_key or _load_openaq_api_key()
        self.timeout = timeout

    def _headers(self) -> dict[str, str]:
        if not self.api_key:
            raise RuntimeError("OPENAQ_API_KEY is not configured in environment or .env")
        return {"X-API-Key": self.api_key, "Accept": "application/json"}

    def _get_json(self, path_or_url: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        url = path_or_url if path_or_url.startswith("http") else f"{self.base_url}{path_or_url}"
        resp = requests.get(url, headers=self._headers(), params=params, timeout=self.timeout)
        resp.raise_for_status()
        return resp.json()

    def fetch(self, source_uri: str, local_path: Path | None = None) -> SourcePayload:
        """Fetch an OpenAQ v3 JSON endpoint (or read cached local JSON)."""
        if local_path is not None and local_path.exists():
            raw_text = local_path.read_text(encoding="utf-8")
        else:
            data = self._get_json(source_uri)
            raw_text = json.dumps(data)
            if local_path is not None:
                local_path.parent.mkdir(parents=True, exist_ok=True)
                local_path.write_text(raw_text, encoding="utf-8")
        return SourcePayload(
            source_name=self.source_name,
            source_uri=source_uri,
            local_path=local_path,
            content_type="application/json",
            raw_text=raw_text,
            metadata={"source_family": "openaq"},
        )

    def normalize(self, payload: SourcePayload, region: str | None = None) -> list[NormalizedRecord]:
        """Normalize OpenAQ v3 daily/hourly results into NormalizedRecord entries."""
        if not payload.raw_text:
            return []
        data = json.loads(payload.raw_text)
        records: list[NormalizedRecord] = []
        for item in data.get("results", []):
            param = item.get("parameter", {})
            period_info = item.get("period", {})
            dt_from = (period_info.get("datetimeFrom") or {}).get("utc", "unknown")
            coverage = (item.get("coverage") or {}).get("percentCoverage")
            records.append(
                NormalizedRecord(
                    source_name=self.source_name,
                    record_type=str(param.get("name", "pm25")),
                    period=dt_from[:10] if dt_from != "unknown" else "unknown",
                    region=region,
                    value=item.get("value"),
                    unit=str(param.get("units", "µg/m³")),
                    observed_at=dt_from if dt_from != "unknown" else None,
                    metadata={
                        "summary": item.get("summary"),
                        "percent_coverage": coverage,
                        "source_uri": payload.source_uri,
                    },
                    provenance={"publisher": "OpenAQ v3", "api_endpoint": payload.source_uri},
                )
            )
        return records

    def find_best_sensor(
        self,
        region: str,
        parameter: str = "pm25",
        radius_m: int = 25000,
    ) -> tuple[int | None, str | None]:
        """Locate the most recently updated OpenAQ sensor near a region centroid."""
        coords = REGION_CENTROIDS.get(region)
        if coords is None:
            return None, None
        lat, lon, _ = coords
        param_id = OPENAQ_PARAM_IDS.get(parameter, 2)
        data = self._get_json(
            "/locations",
            params={
                "coordinates": f"{lat},{lon}",
                "radius": radius_m,
                "parameters_id": param_id,
                "limit": 15,
            },
        )
        candidates: list[tuple[str, int, str]] = []
        for loc in data.get("results", []):
            last_dt = ((loc.get("datetimeLast") or {}).get("utc")) or ""
            loc_name = str(loc.get("name") or f"loc-{loc.get('id')}")
            for sensor in loc.get("sensors", []):
                if (sensor.get("parameter") or {}).get("name") == parameter:
                    candidates.append((last_dt, int(sensor["id"]), loc_name))
        if not candidates:
            return None, None
        candidates.sort(key=lambda item: item[0], reverse=True)
        _, sensor_id, station_name = candidates[0]
        return sensor_id, station_name

    def fetch_region_daily_snapshot(
        self,
        region: str,
        parameter: str = "pm25",
        date_from: str | None = None,
        date_to: str | None = None,
        min_coverage_pct: float = 40.0,
        limit: int = 90,
    ) -> OpenAQRegionSnapshot:
        """Fetch daily aggregated measurements for a region and compute summary stats."""
        if not self.api_key:
            return OpenAQRegionSnapshot(
                region=region,
                parameter=parameter,
                mean_value=None,
                latest_value=None,
                unit="µg/m³",
                station_name=None,
                sensor_id=None,
                sample_count=0,
                records=[],
            )

        sensor_id, station_name = self.find_best_sensor(region, parameter=parameter)
        if sensor_id is None:
            return OpenAQRegionSnapshot(
                region=region,
                parameter=parameter,
                mean_value=None,
                latest_value=None,
                unit="µg/m³",
                station_name=None,
                sensor_id=None,
                sample_count=0,
                records=[],
            )

        end_d = date.fromisoformat(date_to) if date_to else date.today()
        start_d = date.fromisoformat(date_from) if date_from else (end_d - timedelta(days=limit))

        data = self._get_json(
            f"/sensors/{sensor_id}/days",
            params={
                "date_from": start_d.isoformat(),
                "date_to": end_d.isoformat(),
                "limit": limit,
            },
        )
        # Fallback without date filter if recent window is empty (e.g. historical sensor)
        if not data.get("results"):
            data = self._get_json(f"/sensors/{sensor_id}/days", params={"limit": min(limit, 30)})

        payload = SourcePayload(
            source_name=self.source_name,
            source_uri=f"{self.base_url}/sensors/{sensor_id}/days",
            content_type="application/json",
            raw_text=json.dumps(data),
        )
        all_records = self.normalize(payload, region=region)
        valid_records = [
            rec
            for rec in all_records
            if isinstance(rec.value, (int, float))
            and (
                rec.metadata is None
                or rec.metadata.get("percent_coverage") is None
                or float(rec.metadata["percent_coverage"]) >= min_coverage_pct
            )
        ]

        values = [float(rec.value) for rec in valid_records if rec.value is not None]
        mean_val = float(sum(values) / len(values)) if values else None
        latest_val = float(values[-1]) if values else None
        unit = valid_records[0].unit if valid_records and valid_records[0].unit else "µg/m³"

        return OpenAQRegionSnapshot(
            region=region,
            parameter=parameter,
            mean_value=mean_val,
            latest_value=latest_val,
            unit=unit,
            station_name=station_name,
            sensor_id=sensor_id,
            sample_count=len(valid_records),
            records=valid_records,
        )
