# Member 4 — Data Engineering, Backtesting & QA/Testing Lead

## 1. What Was Your Role? (In Simple Words)
A simulation is only as trustworthy as its **real-world data and its tests**. You found, cleaned, and standardized all the real-world energy, air-quality, coal-plant, and health datasets, built the historical backtester to prove accuracy, and wrote the automated `pytest` suite that verifies every module in the project.

Specifically, you built:
1. **Source Registry & Ingestion Pipeline** (`config/source_registry.json`, `ingestion/`): Standardized connectors for OpenAQ v3 (`PM2.5`, `SO2`, `NO2`), DEFRA, National Grid, and NHS Fingertips into one common `NormalizedRecord` format.
2. **Real-World Datasets** (`data/`): Curated Ember India state energy generation/capacity (`19,219` normalized records) and the Global Coal Plant Tracker (`Operating` plants, MW, CO₂, districts).
3. **Validation & Backtesting** (`validation/`): Quantitative accuracy metrics (RMSE, MAE, R², Cumulative Burden Error, Prior Violations, Faithfulness).
4. **Automated Test Suite** (`tests/`): 11 `pytest` test files covering ODE math, ingestion, RAG, Knowledge Graph, LLM validation, metrics, and Policy Autopilot.

---

## 2. Data Ingestion, Validation & QA Flow

```mermaid
flowchart LR
    S1["OpenAQ v3 API\n(PM2.5, SO2, NO2)"] --> ING["ingestion/openaq.py\n& pipeline.py"]
    S2["Ember India CSV\n(2019-2024 Mix)"] --> ING
    S3["Global Coal Plant\nTracker (.xlsx)"] --> PB["autopilot/plant_brief.py\n& grounding.py"]
    S4["DEFRA / National Grid\n/ NHS Fingertips"] --> ING
    ING --> NR["NormalizedRecord\n(Common Schema)"]
    NR --> KG["Member 3: KG & RAG"]
    NR --> VAL["validation/backtester.py\n& metrics.py (RMSE, MAE, R2)"]
    VAL --> TESTS["tests/*.py\n(Full pytest Suite)"]
```

---

## 3. Files You Own & What Each Does

| File | Purpose in Simple Words |
| :--- | :--- |
| `config/source_registry.json` & `source_registry.py` | Central catalog of approved data sources, URLs, and validation rules. |
| `ingestion/base.py` & `pipeline.py` | Defines `SourcePayload`, `NormalizedRecord`, `SourceClient` protocol, and `IngestionPipeline`. |
| `ingestion/openaq.py` | `OpenAQClient` — queries OpenAQ v3 `/locations` and `/sensors/{id}/days` using `OPENAQ_API_KEY`, filtering out low-coverage days (`< 40%`). |
| `ingestion/defra.py`, `national_grid.py`, `fingertips.py`, `phase2.py` | Parsers for UK PM2.5 CSVs, National Grid carbon intensity/generation mix JSON, and NHS Fingertips health pages. |
| `data/processed/ind_normalized_records.jsonl` | 19,219 normalized Indian state energy records (2019–2024 capacity & generation by fuel: Coal, Solar, Wind, Hydro, Gas, Bioenergy). |
| `data/raw/global/Global-Coal-Plant-Tracker-July-2026.xlsx` | Unit-level global coal plant database (MW, status, age, technology, CO₂, district). |
| `validation/metrics.py` | Implements RMSE, MAE, R², Cumulative Burden Error, Parameter Prior Violations, and Faithfulness Score. |
| `validation/backtest.py` & `backtester.py` | Compares simulated `H(t)` against ground truth `NHS_hospitalization_<region>.json` (with synthetic fallback when ground truth is absent). |
| `scripts/ingest_sources.py`, `prepare_normalized_records.py`, `prepare_ground_truth.py`, `validate_source_registry.py` | Data preparation and validation CLI scripts. |
| `tests/*.py` (11 files) | Unit and integration tests (`test_ode.py`, `test_autopilot.py`, `test_phase2_ingestion.py`, `test_source_registry.py`, `test_evidence_store.py`, `test_vector_store.py`, `test_knowledge_graph.py`, `test_rag.py`, `test_llm.py`, `test_advanced_metrics.py`, `test_evaluation_phase7.py`). |

---

## 4. Concrete Example

1. **Live OpenAQ + Ember Data Grounding:**
   * `OpenAQClient` queries `/v3/locations?coordinates=19.076,72.8777&parameters_id=2` for Maharashtra, finds `Mumbai`, fetches 57 valid daily `PM2.5` readings (mean `107.5 µg/m³`), and normalizes them.
   * `ind_normalized_records.jsonl` provides Maharashtra's 2024 fossil share (`80.7%`) and installed clean capacities (`Hydro: 3,431 MW`, `Solar: 8,989 MW`, `Wind: 5,216 MW`, `Bioenergy: 2,984 MW`).
2. **Validation Metrics (`tests/test_advanced_metrics.py`):**
   * Predicted hospital total = `60` vs. actual = `50` $\rightarrow$ **Cumulative Burden Error = 20.0%**.
   * Valid AI parameters $\rightarrow$ **0 Prior Violations**; physically impossible parameters (e.g., negative transmission rate) $\rightarrow$ **3 Violations caught**.
   * AI explanation matching 5/8 keywords $\rightarrow$ **Faithfulness Score = 0.625 (62.5%)**.

---

## 5. 10 Hard Questions & Answers (Viva / Interview Prep)

**Q1. Why normalize all heterogeneous datasets (CSV, JSON, HTML, OpenAQ API) into `NormalizedRecord`?**
**A:** Downstream consumers (`knowledge_graph`, `Retriever`, `grounding.py`) shouldn't need custom parsing logic for every API. A single schema (`source_name`, `record_type`, `period`, `region`, `value`, `unit`, `provenance`) makes every new data source plug-and-play.

**Q2. How does `OpenAQClient` ensure bad or partial sensor days don't corrupt `x0` or `h0`?**
**A:** OpenAQ v3 `/days` returns `coverage.percentCoverage` for each day. `OpenAQClient.fetch_region_daily_snapshot()` filters out any day with `< 40%` hourly coverage before computing `mean_value`.

**Q3. Why is `DefraPm25Client` fragile compared to `OpenAQClient`?**
**A:** `DefraPm25Client` reads CSV columns by integer position (`row.iloc[0]`, `row.iloc[1]`, `row.iloc[-1]`). If a CSV column order changes, it silently misparses. `OpenAQClient` reads typed JSON fields with explicit UTC timestamps and units (`µg/m³`).

**Q4. What is the current biggest limitation in `validation/backtester.py`?**
**A:** When `data/ground_truth/NHS_hospitalization_<region>.json` is missing, `backtester.py` generates synthetic hospitalization data. That tests pipeline execution, *not* real-world predictive accuracy — real dated hospitalization series are needed for true out-of-sample validation.

**Q5. Why must we separate *Ensemble Robustness* (Member 2) from *Backtest Accuracy* (Member 4)?**
**A:** An ensemble tells you how sensitive a policy is to parameter uncertainty (*confidence*), whereas backtesting compares simulated `H(t)` against real historical `H(t)` using RMSE/MAE/R² (*predictive validity*). You need both.

**Q6. How do your unit tests in `tests/test_autopilot.py` stay fast and reliable without hitting live OpenAQ/LLM APIs?**
**A:** They use lightweight stub/mock objects (`StubOpenAQ`, synthetic `CoalPlantSummary`) and `tmp_path` fixtures so `pytest` runs deterministically offline in ~10 seconds without consuming API quota.

**Q7. How did you verify that Member 2's Option B (`policy_schedule`) didn't break any existing simulations?**
**A:** `test_policy_schedule_backward_compatibility_and_effect` runs `SimulationRunner` with `policy_schedule=None` and compares the full trajectory array against a zero-boost `PolicyIntervention` using `np.allclose()`, proving bit-for-bit equivalence.

**Q8. Why is `Global-Coal-Plant-Tracker-July-2026.xlsx` better than web search for plant-level recommendations?**
**A:** It provides structured, unit-level ground truth (`Status == "operating"`, exact MW, unit age, combustion technology, annual CO₂, and district) offline, preventing LLM hallucination of fake plant names or capacities.

**Q9. What is the difference between `Cumulative Burden Error` and point-wise `RMSE`?**
**A:** `RMSE` penalizes day-to-day timing errors across the entire curve, while `Cumulative Burden Error` measures whether total hospital-days over the whole period match (`|sum(pred) - sum(actual)| / sum(actual)`), which matters most for healthcare capacity planning.

**Q10. What single data addition would improve the project the most from here?**
**A:** Acquiring real daily/weekly respiratory hospitalization time series (for UK regions or Indian states) to populate `data/ground_truth/` so `backtester.py` can calibrate `beta_base`, `eta`, and `pollution_lag_days` against real outcomes instead of defaults.
