# Member 2 — Mathematical Modeling, ODE Solver & Uncertainty Lead

## 1. What Was Your Role? (In Simple Words)
You built the **mathematical brain and physics engine** of EPIGRID. While traditional epidemiology models only track diseases (`S -> E -> I -> H -> R`), you added a **sixth coupled variable `X(t)` (fossil fuel & pollution intensity)** that pushes people into sickness *and* gets pushed down when hospitalizations rise high enough to force policy action.

On top of that, you built:
1. The **RK4 numerical solver** (`RK4Engine`) that steps the differential equations forward day by day.
2. The **transboundary coupling math** so pollution in one region (e.g. Delhi or Yorkshire) spills into neighboring regions (Uttar Pradesh or South East).
3. The **Monte Carlo Ensemble (`EnsembleRunner`)** and **Tipping-Point Mapper (`TippingPointMapper`)** to measure confidence (`"robust in 92% of worlds"`) and find where a region gets locked into fossil dependency.

---

## 2. Mathematical Model & Solver Flow

```mermaid
flowchart TD
    IV["math/initial_values.json + grounding.py\nInitial State: S0, E0, I0, H0, R0, X0"] --> RK4["core/ode_engine.py (RK4Engine)\n4th-Order Runge-Kutta Stepper"]
    subgraph Coupled SEIHR-Energy ODEs per Region
        S["S: Susceptible"] -->|"(beta_base * (1 + beta_sens*(X-0.5)) * S*I/N) + transboundary"| E["E: Exposed"]
        E -->|"sigma * E"| I["I: Affected"]
        I -->|"eta * I"| H["H: Hospitalized"]
        I -->|"gamma * I"| R["R: Recovered"]
        H -->|"rho * H"| R
        R -->|"omega * R"| S
        H -.->|"Policy Pressure: -lambda_rate * (H/N)"| X["X: Fossil Intensity (0..1)"]
        X -.->|"Raises beta(X)"| S
    end
    RK4 --> ENS["autopilot/ensemble.py\nPerturbs priors x N worlds -> P10 / P50 / P90"]
    RK4 --> TPM["autopilot/tipping_point.py\nSweeps x0 vs. kappa -> Regime Heatmap"]
```

---

## 3. Files You Own & What Each Does

| File | Purpose in Simple Words |
| :--- | :--- |
| `core/ode_engine.py` | Implements `RK4Engine.integrate()` — 4th-order Runge-Kutta ODE solver returning `SimulationResult(time, trajectory)`. |
| `core/parameters.py` | Defines `ModelParameters` dataclass holding all 30 parameters per region (transmission, recovery, pollution sensitivity, policy feedback, transboundary coupling, initial states, lags). |
| `core/runner.py` | Implements `SimulationRunner`, `Scenario`, and `PolicyIntervention`. Computes coupled multi-region derivatives `_seihr_derivatives()` and bounds `X` to `[0, 1]` and compartments to `>= 0`. |
| `math/initial_values.json` | Stores baseline population compartments (`s0`–`x0`) for 36 Indian states/UTs and 2 UK regions, plus default parameters. |
| `autopilot/ensemble.py` | Implements `EnsembleRunner` — samples perturbed parameter worlds within schema bounds, runs paired baseline vs. policy simulations, and computes `P10`/`P50`/`P90` fan charts + robustness score. |
| `autopilot/tipping_point.py` | Implements `TippingPointMapper` — sweeps initial fossil dependency `x0` vs. decay rate `kappa` on a 2D grid to locate the recoverable vs. locked-in boundary. |
| `autopilot/grounding.py` | Implements `DynamicScenarioBuilder` and Haversine distance-decay `compute_coupling_matrix()` to ground `x0`, `kappa`, `h0`, and transboundary weights in real data. |
| `scripts/test_simulation_core.py` | Standalone sanity script for the simulation core. |

---

## 4. Concrete Example

In `core/runner.py`, the two key coupling equations are:

1. **Pollution-modulated transmission:**
   $$\beta(X) = \beta_{\text{base}} \cdot \bigl(1 + \beta_{\text{sensitivity}} \cdot (X - 0.5)\bigr)$$
   When `X = 0.857` (Maharashtra grounded from Ember 2024 + Mumbai OpenAQ PM2.5), $(X - 0.5) = +0.357$, amplifying transmission above baseline. When policy drives $X \to 0$, $(X - 0.5) = -0.5$, cutting transmission.

2. **Fossil intensity dynamics with timed intervention:**
   $$\frac{dX}{dt} = -\bigl(\kappa + w(t)\,\kappa_{\text{boost}}\bigr) X - \bigl(\lambda_{\text{rate}} + w(t)\,\lambda_{\text{boost}}\bigr)\frac{H}{N} + \sum_{j \neq i} c_{j \to i}\,\phi_{\text{transport}}\,X_j$$
   Here $w(t) \in [0, 1]$ ramps linearly from `start_day` over `ramp_days`.

In our Maharashtra run (`POL-032`), `EnsembleRunner` ran this 40 times with $\pm 15\%$ parameter noise and showed hospital-days dropped from **971.4M** to **648.5M** (`33.8%` median cut, robust in `82.5%` of worlds).

---

## 5. 10 Hard Questions & Answers (Viva / Interview Prep)

**Q1. Why did you choose 4th-order Runge-Kutta (RK4) over simple Euler integration?**
**A:** Euler integration has $O(\Delta t)$ global error and can oscillate or go negative on stiff coupled compartments (`E -> I -> H`) with daily steps ($\Delta t = 1$ day). RK4 evaluates four intermediate slopes per step (`k1..k4`), giving $O(\Delta t^4)$ accuracy with zero extra tuning.

**Q2. Why do you clip `dX_dt` to `[-0.1, 0.1]` and bound the trajectory in `_bound_joint_trajectory()`?**
**A:** Fossil dependency `X` is a normalized `[0, 1]` index; a grid cannot physically decarbonize by more than 10% per day, and numerical overshoot outside `[0, 1]` or negative populations (`S, E, I, H, R < 0`) would break epidemiological mass conservation.

**Q3. In `beta(X) = beta_base * (1 + beta_sensitivity * (X - 0.5))`, what happens if `beta_sensitivity > 2` and `X = 0`?**
**A:** Notice that if `beta_sensitivity = 3.0` and `X = 0`, `1 + 3 * (-0.5) = -0.5`, which would make `beta` negative! That's a classic edge case in linear modulation — in practice `beta_sensitivity` defaults to `1.0` (so `beta(0) = 0.5 * beta_base > 0`), and `beta` should be clamped at `max(0.0, ...)` if `beta_sensitivity > 2` is ever used.

**Q4. Why did `EnsembleRunner` use *paired counterfactuals* instead of comparing one fixed baseline against 100 policy runs?**
**A:** In each Monte Carlo world $w$, we sample a random parameter set $\theta_w$ and run **both** the baseline (`policy_schedule=None`) and the policy (`policy_schedule=...`) on that *exact same* $\theta_w$. Comparing them within the same world isolates the true policy effect from random parameter variance.

**Q5. How do you ensure sampled parameters in `EnsembleRunner` don't violate physical laws?**
**A:** Every perturbed parameter is clipped against `PARAMETER_BOUNDS` (aligned with `contracts/parameter_schema.json`), e.g., `kappa` in `[0, 0.1]`, `lambda_rate` in `[0, 0.2]`, and rates `sigma, gamma, eta, rho` in `[1e-4, 1.0]`.

**Q6. What caused the baseline `X(t)` to drop to `0.000` in 1 year before we added `grounding.py`?**
**A:** `math/initial_values.json` had a static default `kappa = 0.01/day`. Over 365 days, $e^{-0.01 \times 365} \approx 0.026$, meaning the baseline decarbonized ~97% on its own! Grounding `kappa` from multi-year Ember energy trends (`~0.0005–0.0010/day`) fixed that unrealistic baseline decay.

**Q7. How does `compute_coupling_matrix()` calculate transboundary weights?**
**A:** It computes the Haversine great-circle distance $d_{ij}$ between region centroids and applies exponential distance decay $0.12 \cdot e^{-d_{ij}/800\text{ km}}$ clamped to `[0.005, 0.12]`, with a `1.35x` downwind multiplier for known corridors (`UK_Yorkshire -> UK_SouthEast`, `India_Delhi -> India_UttarPradesh`).

**Q8. What is the difference between `psi_transport` and `phi_transport` in `_seihr_derivatives()`?**
**A:** `psi_transport` couples source region fossil intensity $X_j$ directly into target region exposure $dE_i/dt$ (health spillover), whereas `phi_transport` couples $X_j$ into target region $dX_i/dt$ (transboundary pollution inflow raising local pollution intensity).

**Q9. What does the Tipping-Point Heatmap (`TippingPointMapper`) actually reveal?**
**A:** By sweeping `x0` vs. `kappa`, it shows the regime boundary (`X(T) = 0.15` contour) where a region's baseline policy speed `kappa` is too weak to overcome transboundary inflow and initial fossil lock-in, vs. where it recovers cleanly.

**Q10. Which parameters in `ModelParameters` are currently metadata-only and not yet active delay equations in `runner.py`?**
**A:** `pollution_lag_days`, `policy_response_days`, and `transboundary_lag_days` are validated and stored on `ModelParameters`, but `_seihr_derivatives()` currently evaluates instantaneous states rather than a delayed history buffer $X(t - \tau)$. Adding a delay differential buffer is the next mathematical upgrade.
