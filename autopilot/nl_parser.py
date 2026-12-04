from __future__ import annotations

from dataclasses import dataclass
from datetime import date
import json
from pathlib import Path
import re


REGION_ALIASES: dict[str, str] = {
    "maharashtra": "India_Maharashtra",
    "mumbai": "India_Maharashtra",
    "pune": "India_Maharashtra",
    "nagpur": "India_Maharashtra",
    "uttar pradesh": "India_UttarPradesh",
    "lucknow": "India_UttarPradesh",
    "kanpur": "India_UttarPradesh",
    "delhi": "India_Delhi",
    "new delhi": "India_Delhi",
    "ncr": "India_Delhi",
    "bihar": "India_Bihar",
    "patna": "India_Bihar",
    "west bengal": "India_WestBengal",
    "bengal": "India_WestBengal",
    "kolkata": "India_WestBengal",
    "madhya pradesh": "India_MadhyaPradesh",
    "bhopal": "India_MadhyaPradesh",
    "tamil nadu": "India_TamilNadu",
    "chennai": "India_TamilNadu",
    "rajasthan": "India_Rajasthan",
    "jaipur": "India_Rajasthan",
    "karnataka": "India_Karnataka",
    "bangalore": "India_Karnataka",
    "bengaluru": "India_Karnataka",
    "gujarat": "India_Gujarat",
    "ahmedabad": "India_Gujarat",
    "haryana": "India_Haryana",
    "gurugram": "India_Haryana",
    "telangana": "India_Telangana",
    "hyderabad": "India_Telangana",
    "yorkshire": "UK_Yorkshire",
    "leeds": "UK_Yorkshire",
    "drax": "UK_Yorkshire",
    "south east": "UK_SouthEast",
    "southeast": "UK_SouthEast",
    "london": "UK_SouthEast",
}

SHORT_ABBREVIATIONS: dict[str, str] = {
    "up": "India_UttarPradesh",
    "mp": "India_MadhyaPradesh",
    "tn": "India_TamilNadu",
    "wb": "India_WestBengal",
}


INDIA_MACRO_REGIONS: list[str] = [
    "India_UttarPradesh",
    "India_Maharashtra",
    "India_Delhi",
    "India_WestBengal",
    "India_Gujarat",
    "India_TamilNadu",
]


@dataclass(frozen=True)
class ParsedGoalQuery:
    """Structured simulation parameters extracted from a plain-English user prompt."""

    raw_query: str
    regions: list[str]
    target_reduction: float
    horizon_days: int
    disruption_weight: float
    goal_metric: str = "hospital_days"


def _load_known_region_keys(init_path: Path) -> list[str]:
    if not init_path.exists():
        return []
    data = json.loads(init_path.read_text(encoding="utf-8"))
    return [k for k in data.keys() if k != "defaults"]


def parse_natural_language_goal(
    query: str,
    init_path: Path = Path("math/initial_values.json"),
) -> ParsedGoalQuery:
    """Parse a plain-English policy request into regions, target %, and horizon days."""
    text = query.strip()
    low = text.lower()

    # 1. Extract regions
    found_regions: list[str] = []
    known_keys = _load_known_region_keys(init_path)

    # Exact EPIGRID keys if user typed them
    for key in known_keys:
        if key.lower() in low and key not in found_regions:
            found_regions.append(key)

    # Human-friendly aliases (longest phrase first so "uttar pradesh" matches before "up")
    for alias in sorted(REGION_ALIASES, key=len, reverse=True):
        if re.search(rf"\b{re.escape(alias)}\b", low):
            mapped = REGION_ALIASES[alias]
            if mapped not in found_regions:
                found_regions.append(mapped)

    # Short state abbreviations as standalone tokens (avoid matching English word "up" unless uppercase or preceded by "in ")
    for abbr, mapped in SHORT_ABBREVIATIONS.items():
        if re.search(rf"\b(?:in|for|and|,)\s+{abbr}\b", low) or re.search(rf"\b{abbr.upper()}\b", text):
            if mapped not in found_regions:
                found_regions.append(mapped)

    # Match any remaining region names from initial_values.json (e.g. "India_Odisha" -> "odisha")
    for key in known_keys:
        short = re.sub(r"^(India_|UK_)", "", key)
        spaced = re.sub(r"([a-z])([A-Z])", r"\1 \2", short).lower()
        if re.search(rf"\b{re.escape(spaced)}\b", low) and key not in found_regions:
            found_regions.append(key)

    # Country-level fallbacks if only country mentioned
    if not found_regions:
        if re.search(r"\buk\b|\bunited kingdom\b|\bbritain\b", low):
            found_regions = ["UK_Yorkshire", "UK_SouthEast"]
        elif re.search(r"\bindia\b", low):
            found_regions = list(INDIA_MACRO_REGIONS)
        else:
            found_regions = ["India_Maharashtra"]

    # 2. Extract target reduction percentage (e.g. "25%", "30 percent")
    pct_match = re.search(r"(\d+(?:\.\d+)?)\s*(?:%|percent|pct)", low)
    if pct_match:
        pct_val = float(pct_match.group(1)) / 100.0
        target_reduction = max(0.05, min(0.80, pct_val))
    else:
        target_reduction = 0.25

    # 3. Extract horizon (years, months, days, or target calendar year)
    horizon_days = 365
    yr_match = re.search(r"(\d+(?:\.\d+)?)\s*(?:years?|yrs?)\b", low)
    mo_match = re.search(r"(\d+(?:\.\d+)?)\s*(?:months?|mos?)\b", low)
    wk_match = re.search(r"(\d+(?:\.\d+)?)\s*(?:weeks?|wks?)\b", low)
    day_match = re.search(r"(\d+)\s*days?\b", low)
    cal_yr_match = re.search(r"\bby\s*(202[6-9]|203\d)\b", low)

    if yr_match:
        horizon_days = max(7, int(round(float(yr_match.group(1)) * 365)))
    elif mo_match:
        horizon_days = max(7, int(round(float(mo_match.group(1)) * 30)))
    elif wk_match:
        horizon_days = max(7, int(round(float(wk_match.group(1)) * 7)))
    elif day_match:
        horizon_days = max(7, int(day_match.group(1)))
    elif cal_yr_match:
        target_yr = int(cal_yr_match.group(1))
        today = date.today()
        horizon_days = max(30, min(1825, (target_yr - today.year) * 365 or 365))

    # 4. Extract disruption preference
    if any(w in low for w in ("minimal disruption", "low disruption", "gentle", "gradual", "minimum disruption")):
        disruption_weight = 0.40
    elif any(w in low for w in ("aggressive", "fast", "urgent", "rapid")):
        disruption_weight = 0.15
    else:
        disruption_weight = 0.25

    # 5. Extract goal metric (pollution/emissions vs hospital-days)
    pollution_kw = ("pollution", "pm2.5", "pm25", "pm10", "air quality", "emissions", "fossil", "co2", "smog", "clean air")
    hospital_kw = ("hospital", "admission", "patient", "health", "burden", "cases")
    if any(w in low for w in pollution_kw) and not any(w in low for w in hospital_kw):
        goal_metric = "pollution"
    else:
        goal_metric = "hospital_days"

    return ParsedGoalQuery(
        raw_query=text,
        regions=found_regions,
        target_reduction=round(target_reduction, 4),
        horizon_days=horizon_days,
        disruption_weight=disruption_weight,
        goal_metric=goal_metric,
    )
