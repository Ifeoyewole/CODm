"""Exact depleting-pool analytical solver (canonical entrypoint)."""

from core.exact_solver import (
    evaluate_next_spin_decision,
    optimize_faded_wheel_bans,
    solve_depleting_pool_exact,
    solve_series_armory_exact,
)

__all__ = [
    "evaluate_next_spin_decision",
    "optimize_faded_wheel_bans",
    "solve_depleting_pool_exact",
    "solve_series_armory_exact",
]
