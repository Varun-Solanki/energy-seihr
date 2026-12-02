from __future__ import annotations

from dataclasses import replace
from datetime import datetime

import numpy as np

from autopilot.ensemble import total_hospital_days
from autopilot.schemas import TippingPointGrid
from core.runner import Scenario, SimulationRunner


class TippingPointMapper:
    """Sweeps initial fossil dependency (x0) vs. policy speed (kappa) per region."""

    def __init__(self, runner: SimulationRunner | None = None):
        self.runner = runner or SimulationRunner()

    def sweep(
        self,
        base_scenario: Scenario,
        region: str,
        x0_range: tuple[float, float] = (0.10, 0.90),
        kappa_range: tuple[float, float] = (0.001, 0.045),
        grid_size: int = 18,
        recoverable_threshold_x: float = 0.15,
    ) -> TippingPointGrid:
        if region not in base_scenario.parameters:
            raise ValueError(f"Region {region!r} not in scenario parameters")

        start = datetime.fromisoformat(base_scenario.start_date)
        end = datetime.fromisoformat(base_scenario.end_date)
        horizon_days = (end - start).days + 1

        x0_values = np.linspace(x0_range[0], x0_range[1], grid_size)
        kappa_values = np.linspace(kappa_range[0], kappa_range[1], grid_size)

        final_x_matrix = np.zeros((grid_size, grid_size), dtype=float)
        hospital_days_matrix = np.zeros((grid_size, grid_size), dtype=float)

        base_params = base_scenario.parameters[region]

        for i, x0_val in enumerate(x0_values):
            for j, kappa_val in enumerate(kappa_values):
                updated_params = dict(base_scenario.parameters)
                updated_params[region] = replace(
                    base_params,
                    x0=float(x0_val),
                    kappa=float(kappa_val),
                )
                sweep_scenario = replace(
                    base_scenario,
                    parameters=updated_params,
                    policy_schedule=None,
                )
                out = self.runner.run(sweep_scenario)
                final_x_matrix[i, j] = float(out.trajectory[region].trajectory[-1, 5])
                hospital_days_matrix[i, j] = total_hospital_days({region: out.trajectory[region]})

        return TippingPointGrid(
            region=region,
            horizon_days=horizon_days,
            x0_values=x0_values,
            kappa_values=kappa_values,
            final_x_matrix=final_x_matrix,
            hospital_days_matrix=hospital_days_matrix,
            recoverable_threshold_x=recoverable_threshold_x,
        )
