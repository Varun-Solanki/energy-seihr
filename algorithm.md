# EPIGRID & Policy Autopilot — Simple Algorithm Guide

This guide explains **how the whole project works in simple, everyday English**, with diagrams and a **cheat sheet for every term** (`P50`, `P90`, `x0`, `kappa`, `lambda`, `RK4`, etc.).

---

## 1. The Big Idea in One Sentence
Normally, a simulator only answers *"What happens if I close a plant?"*  
**Policy Autopilot flips it:** You say *"I want to cut pollution in India by 12% in 9 months"*, and the system tests dozens of plans on its own, checks how reliable the best plan is, and tells you **which plants to slow down, by how much, and how to keep electricity flowing to homes.**

---

## 2. How the Whole System Works (7 Simple Steps)

```mermaid
flowchart TD
    U["1. You type a plain-English goal\n'cut hospital days 25% in maharashtra in 1 year'"] --> P["2. Goal Reader (nl_parser.py)\nFinds region, %, days, and goal type"]
    P --> G["3. Real-World Data Loader (grounding.py)\nReads OpenAQ PM2.5 + Ember Energy Mix"]
    G --> S["4. Policy Search (optimizer.py)\nTries 60+ plans using the ODE Simulator"]
    S --> E["5. Reliability Check (ensemble.py)\nRe-runs top 5 plans 40+ times with slight noise"]
    E --> T["6. Tipping-Point Check (tipping_point.py)\nFinds where pollution gets stuck vs. recovers"]
    T --> R["7. Final Output (reporting.py + plant_brief.py)\nAction plan, coal plants, Hydro/Solar replacements, 4 graphs"]
```

### Step 1 & 2: Understanding Your Request (`autopilot/nl_parser.py`)
* You type: `"reduce pollution in India by 12% in 9 months"`.
* The parser automatically figures out:
  * **Where:** `"India"` $\rightarrow$ 6 major Indian states (`Uttar Pradesh`, `Maharashtra`, `Delhi`, `West Bengal`, `Gujarat`, `Tamil Nadu`).
  * **What to cut:** `"pollution"` $\rightarrow$ measure fossil/pollution intensity (`X`), not hospital days (`H`).
  * **Target:** `12%`.
  * **Time:** `9 months` $\rightarrow$ `270 days`.

### Step 3: Loading Real-World Starting Numbers (`autopilot/grounding.py`, `ingestion/openaq.py`)
Instead of guessing, the system looks up today's reality:
* **Air Quality (OpenAQ API):** Pulls real `PM2.5` readings (e.g., Mumbai = `107.5 µg/m³`, Delhi = `125.6 µg/m³`).
* **Energy Mix (Ember India Dataset):** Checks how much electricity comes from coal/gas vs. solar/wind/hydro (e.g., Maharashtra = `80.7%` fossil).
* **Neighbors (`coupling_matrix`):** Nearby states affect each other (closer states share more pollution than far-away states).

### Step 4: How the Simulator Predicts Day by Day (`core/runner.py`, `core/ode_engine.py`)
Every region has **6 buckets (compartments)** that change every day:

```mermaid
flowchart LR
    S["S: Healthy People"] -->|"Pollution pushes people sick"| E["E: Exposed\n(No symptoms yet)"]
    E -->|"After a few days"| I["I: Sick\n(Outpatient)"]
    I -->|"Severe cases"| H["H: In Hospital"]
    I -->|"Mild recovery"| R["R: Recovered"]
    H -->|"Discharged"| R
    R -->|"Immunity fades slowly"| S
    X["X: Fossil Pollution Level\n(0 = clean, 1 = 100% fossil)"] -.->|"More pollution = faster sickness"| S
    H -.->|"Too many hospital cases = pressure to cut fossil"| X
```

* This is a **feedback loop**: Dirty power (`X`) makes people sick (`H`), and rising hospital cases (`H`) force leaders to clean up the grid (`X` goes down).

### Step 5: Searching for the Best Plan (`autopilot/optimizer.py`)
* First, it runs **1 baseline simulation** ("do nothing new") to see what happens without help.
* Then it generates **60+ candidate plans**, each with different:
  * **Start Day** (act early on day 8 vs. wait until day 100)
  * **Ramp Days** (slowly turn down coal over 48 days vs. sudden 10-day drop)
  * **Speed (`kappa+`)** (how fast we shift away from coal)
* It scores every plan: **Big health/pollution win + low disruption = high score.**

### Step 6: Checking Reliability — "What if our numbers are slightly off?" (`autopilot/ensemble.py`)
* Real life is uncertain. Maybe transmission is 15% higher or lower than we guessed.
* So we take the **Top 5 plans** and run each one **40 to 100 times** with slightly different random parameter guesses ("plausible worlds").
* This gives us **P10, P50, P90** and **Robustness %** (explained in Section 3 below!).

### Step 7: Turning Math into a Real Action Plan (`autopilot/plant_brief.py`, `autopilot/reporting.py`)
* Looks up real operating coal plants in `Global-Coal-Plant-Tracker-July-2026.xlsx` (e.g., `Tiroda`, `Chandrapur`, `Mauda` in Maharashtra).
* **Never recommends shutting a plant 100% down** — instead suggests a **15%–45% partial reduction** so the grid stays stable.
* Uses real regional clean-energy capacity to show **how homes still get electricity** (e.g., `+555 MW` Hydro/Dam, `+888 MW` Solar + Battery, `+444 MW` Wind/Bioenergy, `+333 MW` Gas backup).

---

## 3. Plain-English Glossary (Every Term Explained!)

### Uncertainty & Score Terms
| Term | What It Means in Simple Words | Example from Our Run |
| :--- | :--- | :--- |
| **P50 (Median)** | The **middle / most likely** result out of all 40–100 test worlds. Half of the worlds did better, half did worse. | `P50 Cut = 33.8%` means typically you cut 33.8% of hospital-days. |
| **P10 (Conservative / Bad-Luck Case)** | Only 10% of worlds did worse than this. Think of it as the **"even if things go badly"** guarantee. | `P10 = 20.1%` means even in a tough world, you still get at least ~20% cut. |
| **P90 (Optimistic / Best-Luck Case)** | 90% of worlds are below this. Think of it as the **"if everything goes right"** upside. | `P90 = 51.4%` means in a lucky world, you could cut up to 51%. |
| **90% Band `[P10..P90]`** | The realistic range where **80% of outcomes** land (between bad luck P10 and good luck P90). | `[20.1% .. 51.4%]` |
| **Robustness %** | Out of 40–100 random worlds, **how many actually hit your goal**? | `Robustness = 82.5%` means the plan succeeded in **33 out of 40** plausible worlds. |
| **Det. Cut (Deterministic Cut)** | The result from running **1 single simulation** with the exact average parameters (no randomness). | `Det. Cut = 31.6%` |
| **Disruption (`Disrupt`)** | A `0 to 1` penalty for how harsh or sudden the plan is on the power grid and economy. Lower = gentler. | `0.427` (moderate) vs `0.735` (very abrupt). |
| **Score** | Overall grade combining **how well it hit the goal** minus **penalties for missing the target or causing disruption**. Positive = hits goal cleanly; Negative = fell short of target. | `+0.224` (good, beat 22% target) vs `-0.123` (fell short of 30% target). |

### Model & Equation Terms (`S, E, I, H, R, X`, `x0`, `kappa`, `lambda`)
| Symbol | What It Means in Simple Words |
| :--- | :--- |
| **`S, E, I, H, R`** | The 5 health groups: **S**usceptible (healthy), **E**xposed (breathing bad air, no symptoms), **I**nfected/Affected (sick at home), **H**ospitalized (in hospital), **R**ecovered. |
| **`X` (and `x0`, `X(T)`)** | **Fossil & Pollution Intensity** on a `0.0` (clean) to `1.0` (100% dirty fossil) scale. **`x0`** is the starting value on Day 0; **`X(T)`** is the final value at the end of the simulation. |
| **`kappa` ($\kappa$)** | **Natural / Baseline Clean-up Speed** (`1/day`). How fast a region naturally moves away from fossil fuels even without a new emergency policy. Small (`0.001`) = grid is stuck on coal; Large (`0.01`) = grid is already cleaning up fast. |
| **`kappa+` (`kappa_boost`)** | **Extra Policy Push.** How much *faster* your chosen plan reduces coal/fossil reliance after `start_day`. |
| **`lambda` (`lambda_rate`)** | **Hospital-to-Policy Pressure.** How strongly rising hospital cases (`H`) force the government to cut pollution (`X`). **`lambda+`** is the extra boost to this emergency trigger. |
| **`beta_base` ($\beta_{\text{base}}$)** | **Base Sickness Rate.** How easily people move from Healthy (`S`) to Exposed (`E`) at normal pollution levels. |
| **`beta_sensitivity`** | **Pollution Multiplier.** How much *worse* sickness gets when fossil pollution `X` is high. |
| **`sigma`, `gamma`, `eta`, `rho`, `omega`** | Daily speeds between health buckets: `sigma` (`E -> I`), `gamma` (`I -> R`), `eta` (`I -> H` hospitalization rate), `rho` (`H -> R` hospital discharge rate), `omega` (`R -> S` immunity fading). |
| **`h0`** | **Starting Hospitalized Patients** on Day 0 (scaled up automatically if OpenAQ `PM2.5` is high). |
| **`Start Day` & `Ramp(d)`** | When the policy begins (e.g., Day 8 = Jan 9) and how many days it takes to smoothly reach full strength (e.g., `48 days`). |
| **Tipping Point** | The line where a region goes from **"Recoverable"** (pollution drops below `0.15`) to **"Locked-in"** (too much initial coal `x0` + too slow `kappa` = stays dirty). |

---

## 4. Visual Summary of All Algorithms Used

```mermaid
flowchart LR
    A1["1. Regex + Alias Parser\n(nl_parser.py)\nReads plain English"] --> A2["2. Haversine Distance Decay\n(grounding.py)\nComputes neighbor pollution links"]
    A2 --> A3["3. Hybrid RAG + Knowledge Graph\n(rag/ + knowledge_graph/)\nFinds evidence from docs & web"]
    A3 --> A4["4. Schema-Bounded LLM\n(llm/ + validator.py)\nTurns text into safe numbers"]
    A4 --> A5["5. RK4 ODE Solver\n(ode_engine.py + runner.py)\nSimulates day-by-day curves"]
    A5 --> A6["6. Random Search + Scoring\n(optimizer.py)\nFinds best policy schedule"]
    A6 --> A7["7. Paired Monte Carlo\n(ensemble.py)\nComputes P10 / P50 / P90 & Robustness"]
    A7 --> A8["8. 2D Grid Sweep\n(tipping_point.py)\nDraws Point-of-No-Return heatmap"]
    A8 --> A9["9. MW-Balanced Dispatch\n(plant_brief.py)\nSplits curtailed coal into Hydro/Solar/Wind"]
```

### Quick Plain-English Summary of Each Algorithm
1. **Regex & Alias Matching (`nl_parser.py`):** Scans your sentence for city/state names, `%` numbers, and time words (`months`, `years`) in milliseconds.
2. **Haversine Distance Decay (`grounding.py`):** Uses Earth's curvature distance between two cities/states so closer neighbors exchange more pollution than distant ones.
3. **Hybrid RAG + Knowledge Graph (`rag/`, `knowledge_graph/`):** Combines keyword search (`hosted-data/`), AI meaning search (ChromaDB vector similarity), web snippets (Tavily), and a relationship map (`DOWNWIND_OF`) to gather evidence.
4. **Schema-Bounded LLM (`llm/llama_client.py`, `llm/validator.py`):** Asks an LLM for model numbers in strict JSON, then checks every number against min/max safety limits (falling back to rule-based numbers if offline).
5. **RK4 — 4th-Order Runge-Kutta (`core/ode_engine.py`):** A classic physics/math method that checks the slope 4 times per day (`k1, k2, k3, k4`) so the daily curves stay smooth and accurate instead of drifting.
6. **Two-Stage Inverse Search (`autopilot/optimizer.py`):** Tests 60+ random candidate policies fast, ranks them by `Goal Achievement - Shortfall Penalty - Disruption Cost`, and only runs heavy uncertainty checks on the Top 5.
7. **Paired Counterfactual Monte Carlo (`autopilot/ensemble.py`):** For each random world, runs **both** "do nothing" and "apply policy" using the *exact same* random parameters, then counts how often the policy wins (`Robustness %`) and reports `P10 / P50 / P90`.
8. **2D Parameter Sweep (`autopilot/tipping_point.py`):** Tests a grid of starting coal levels (`x0`) vs. clean-up speeds (`kappa`) and draws the `X(T) = 0.15` boundary line.
9. **MW-Balanced Grid Allocation (`autopilot/plant_brief.py`):** Caps coal curtailment at `15%–45%` (never 100% shutdown) and splits the reduced megawatts across real regional **Hydro/Dam (25%)**, **Solar + Battery (40%)**, **Wind/Bioenergy (20%)**, and **Gas Peaking (15%)**.
10. **Backtesting & Weight Adjustment (`validation/`):** Compares past predictions against real data using **RMSE**, **MAE**, **$R^2$**, and **Cumulative Burden Error**, and adjusts future RAG document weights based on accuracy.
