# Member 1 — System Architecture, Policy Autopilot & Reporting Lead

## 1. What Was Your Role? (In Simple Words)
Imagine building a car: someone builds the engine (Member 2), someone builds the GPS and fuel brain (Member 3), and someone collects the road maps and tests the brakes (Member 4). **You built the entire car chassis, steering wheel, dashboard, and autopilot.**

Specifically, you:
1. **Designed the overall EPIGRID system architecture** so all 4 parts talk to each other cleanly through strict data contracts (`contracts/parameter_schema.json`, `config/settings.py`).
2. **Built the "What Should We Do?" Policy Autopilot** (`autopilot/optimizer.py`), turning a passive calculator (*"what happens if I do X?"*) into an active decision system (*"I want to cut pollution by 12% in India — tell me the best plan"*).
3. **Built the Plain-English Interface** (`autopilot/nl_parser.py`) so users don't need to know technical flags or region codes.
4. **Built the Real-World Action Plan & Visuals** (`autopilot/plant_brief.py`, `autopilot/reporting.py`) — translating math into named coal plants, partial curtailment (never full shutdowns), clean grid replacements (hydro/solar/wind), and 4 charts.

---

## 2. System Architecture Diagram

```mermaid
flowchart LR
    U["User Plain-English Goal\n(e.g. 'reduce pollution in India 12% in 9 months')"] --> NLP["nl_parser.py\nExtracts regions, %, days, metric"]
    NLP --> GR["grounding.py\nLoads OpenAQ + Energy Mix + Coupling"]
    GR --> OPT["optimizer.py (PolicyAutopilot)\nSearches 60+ candidate schedules"]
    OPT <--> SIM["Member 2: SimulationRunner\n(RK4 ODE Engine)"]
    OPT --> ENS["Member 2: EnsembleRunner\n(40-100 Monte Carlo Worlds)"]
    OPT --> RAG["Member 3: HybridRetriever\n(RAG Citations)"]
    ENS --> REP["reporting.py + plant_brief.py\nAction Plan, Coal Plants, Hydro/Solar Alts, 4 PNGs"]
```

---

## 3. Files You Own & What Each Does

| File | Purpose in Simple Words |
| :--- | :--- |
| `config/settings.py` | Loads API keys (`OPENROUTER_API_KEY`, `TAVILY_API_KEY`, `OPENAQ_API_KEY`) and project settings from `.env`. |
| `contracts/parameter_schema.json` | Defines the strict JSON rules (min/max bounds, required fields) for all 30 model parameters so no component passes garbage numbers. |
| `autopilot/schemas.py` | Defines clean Python dataclasses (`AutopilotGoal`, `EnsembleResult`, `RankedPolicy`, `AutopilotReport`, `TippingPointGrid`). |
| `autopilot/nl_parser.py` | Converts plain English (`"cut hospital days 25% in maharashtra in 1 year"`) into structured parameters (`regions=["India_Maharashtra"]`, `target_reduction=0.25`, `horizon_days=365`, `goal_metric="hospital_days"`). |
| `autopilot/optimizer.py` | Samples candidate policy schedules (`start_day`, `ramp_days`, `kappa_boost`, `lambda_boost`), scores each using `SimulationRunner`, and verifies the Top-K with `EnsembleRunner`. |
| `autopilot/plant_brief.py` | Checks feasibility (`ACHIEVABLE` vs. `PARTIALLY_ACHIEVABLE`), extracts top operating coal plants from `Global-Coal-Plant-Tracker-July-2026.xlsx`, enforces **partial curtailment (15%–45%, never 100% shutdown)**, and calculates MW-balanced Hydro/Solar/Wind replacements. |
| `autopilot/reporting.py` | Prints the structured `[0]`–`[6]` terminal report and saves 4 Matplotlib charts + `autopilot_report.json` into unique timestamped folders (`outputs/autopilot/run_YYYYMMDD_HHMMSS_.../`). |
| `scripts/run_autopilot.py` | Main CLI entrypoint for Policy Autopilot. |
| `scripts/run_scenario.py`, `scripts/scenario_builder.py` | Original forward-simulation CLI scripts (kept intact). |
| `ieee.tex`, `README.md` | Project documentation and IEEE paper draft. |

---

## 4. Concrete Example

**User runs:**
```powershell
python scripts/run_autopilot.py "cut hospital days 25% in maharashtra in 1 year" --no-estimator
```

1. `nl_parser.py` understands: `regions=["India_Maharashtra"]`, `target_reduction=0.25`, `horizon_days=365`, `goal_metric="hospital_days"`.
2. `optimizer.py` tests 60 schedules and picks `POL-032` (`start_day=7.5`, `ramp_days=48.0`, `kappa_boost=0.01453`).
3. `EnsembleRunner` confirms `33.8%` median cut (`75.0%` robustness across 40 worlds, score `+0.219`).
4. `plant_brief.py` translates this into:
   * **Coal plants:** Keep `Tiroda` (2,442 MW online, -26% / -858 MW), `Chandrapur` (2,161 MW online, -759 MW), `Mauda` (1,717 MW online, -603 MW) — **no full shutdown**.
   * **Grid replacement (2,220 MW total):** `+555 MW` Hydro/Dam + `+888 MW` Solar + 4h BESS + `+444 MW` Wind/Bioenergy + `+333 MW` Gas Peaking.
5. `reporting.py` saves all 4 PNGs and `autopilot_report.json` into a new timestamped folder so previous runs are never overwritten.

---

## 5. 10 Hard Questions & Answers (Viva / Interview Prep)

**Q1. Why did you build Policy Autopilot as a separate layer on top of `SimulationRunner` instead of rewriting `core/runner.py`?**
**A:** Keeping `SimulationRunner` as a pure forward simulator (`Scenario -> RunOutput`) preserves backward compatibility for all existing unit tests, backtests, and `run_scenario.py`. We only added a single optional `policy_schedule=None` field in `Scenario`, so existing code runs bit-for-bit identically while Autopilot treats the simulator as a black-box environment.

**Q2. How does Autopilot solve the "inverse problem" without needing Reinforcement Learning (RL)?**
**A:** RL is expensive to train and hard to debug when the environment is a deterministic ODE. Instead, we use a two-stage search: (1) sample `N` (e.g., 60–160) candidate schedules across the parameter space (`start_day`, `ramp_days`, `kappa_boost`, `lambda_boost`) and score them deterministically; (2) run expensive Monte Carlo ensembles *only* on the Top-K candidates. This gives near-optimal policies in seconds.

**Q3. Explain the exact objective function in `PolicyAutopilot._score_candidate()`. Why is the shortfall penalty 3.0×?**
**A:** `score = reduction + 0.15 * max(0, reduction - target) - 3.0 * max(0, target - reduction) - disruption_weight * disruption_cost`. Missing the user's target is penalized 3× more heavily than extra reduction is rewarded, ensuring policies that actually hit the goal rank above low-disruption policies that fail to meet the target.

**Q4. Why can `objective_score` be negative, and what does that tell the user?**
**A:** When even the best policy falls short of an aggressive target (e.g., 23.7% achieved vs. 30% target in 1 year), the `3.0 * shortfall` penalty plus `disruption_weight * disruption_cost` makes the score negative. Instead of hiding this, `build_feasibility_suggestions()` flags it as `PARTIALLY_ACHIEVABLE` and tells the user what is realistically achievable.

**Q5. How does `disruption_cost` prevent Autopilot from just maxing out `kappa_boost` and shutting everything down on day 0?**
**A:** `_compute_disruption_cost()` penalizes four things: large `kappa_boost` (50% weight), large `lambda_boost` (20%), abrupt `ramp_days` (15%), and very early `start_day` (15%). Among two policies that both hit the target, the smoother, less disruptive one wins.

**Q6. How do you ensure the system never recommends shutting down a coal plant completely?**
**A:** In `autopilot/plant_brief.py`, `_curtailment_pct()` maps `kappa_boost` to a bounded partial load-reduction between **15% and 45%**, always keeping 55%–85% of each plant's capacity online for grid inertia, and `build_grid_alternatives_plan()` balances every curtailed MW with Hydro, Solar+BESS, Wind/Bioenergy, and Gas peaking.

**Q7. How does `nl_parser.py` avoid false positives on short abbreviations like `"up"` (Uttar Pradesh)?**
**A:** Simple substring matching would turn `"clean up"` or `"ramp up"` into `India_UttarPradesh`. So `SHORT_ABBREVIATIONS` only matches `"up"` if it is uppercase (`"UP"`) or preceded by a preposition/separator (`"in up"`, `"for up"`, `"and up"`).

**Q8. Why does `"India"` map to 6 macro-regions instead of all 36 `India_*` regions in `initial_values.json`?**
**A:** Running 36 regions simultaneously would trigger 36 OpenAQ API calls (risking the 60 req/min rate limit), 36×2 = 72 subplots, and 3,600+ tipping-point runs. Selecting 6 representative macro-regions (`UttarPradesh`, `Maharashtra`, `Delhi`, `WestBengal`, `Gujarat`, `TamilNadu`) covers North, West, East, and South India while keeping execution fast and readable.

**Q9. How does `contracts/parameter_schema.json` protect the pipeline?**
**A:** It acts as a hard boundary between AI/user inputs and the ODE solver — rejecting invalid types, missing required fields, or physically impossible values (e.g., negative `beta_base` or `x0 > 1.0`) before integration starts.

**Q10. Why do you save each run to a timestamped folder instead of overwriting `outputs/autopilot/`?**
**A:** Policy analysis requires comparing runs (e.g., 1-year vs. 2-year horizon, or Maharashtra vs. all-India). `_next_run_dir()` creates `run_YYYYMMDD_HHMMSS_<regions>/` (with a collision suffix if needed) so charts and JSON reports from earlier experiments are never lost.
