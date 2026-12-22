"""Grid-search stop-loss, coupon, and EV-cliff decision matrix generator.

Sweeps across draw presets, regional currency ladders, spin caps (Spin 1..N),
target tiers, and discount modifiers (`none`, `1cp_spin1`, `half_first_3`,
`rebate_15pct`) using exact bitmask DP for zero-error probability curves and
spend-percentile thresholds.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence

from core.contracts import DrawPreset, PresetRegistry
from core.exact_solver import (
    compute_pmf_quantiles,
    resolve_active_items,
    solve_target_set_exact,
)
from core.presets import (
    DEFAULT_REGISTRY,
    DISCOUNT_MODIFIERS,
    TARGET_TIERS,
    apply_discount_ladder,
)


def _resolve_target_indices(preset_items: Sequence[Any], target_tier: str) -> List[int]:
    if target_tier not in TARGET_TIERS:
        raise ValueError(
            f"Unknown target_tier '{target_tier}'. Available: {', '.join(TARGET_TIERS)}"
        )
    allowed = set(TARGET_TIERS[target_tier])
    return [idx for idx, item in enumerate(preset_items) if item.tier in allowed]


def analyze_draw_strategy_curve(
    preset: DrawPreset,
    region_tier: Optional[str] = None,
    target_tier: str = "epic_plus",
    discount: str = "none",
    banned_indices: Optional[Sequence[int]] = None,
) -> Dict[str, Any]:
    """Compute spin-by-spin stop-loss curve, EV Efficiency Index, and EV Cliff Spin."""
    if preset.mechanic == "pity_armory":
        raise ValueError("Grid-search depleting-pool optimizer does not apply to pity_armory.")

    region = region_tier or preset.default_region
    active_items = resolve_active_items(preset, banned_indices=banned_indices)
    raw_costs = preset.get_ladder(region)
    eff_costs = apply_discount_ladder(raw_costs, discount=discount)
    target_indices = _resolve_target_indices(active_items, target_tier)

    exact = solve_target_set_exact(active_items, eff_costs, target_indices)
    first_hit_pmf: List[float] = exact["first_hit_pmf"]
    cum_probs: List[float] = exact["cumulative_hit_probs"]
    cum_costs: List[float] = exact["cumulative_costs"]
    n = len(active_items)

    # Identify EV Cliff Spin: spin where marginal probability-per-currency drops most sharply
    # relative to the previous spin (comparing marginal_eff[k] / marginal_eff[k-1])
    marginal_effs: List[float] = []
    for k in range(n):
        c_k = eff_costs[k]
        m_eff = (first_hit_pmf[k] / c_k) if c_k > 0 else 0.0
        marginal_effs.append(m_eff)

    cliff_spin = 1
    steepest_drop_ratio = float("inf")
    for k in range(1, n):
        prev_m = marginal_effs[k - 1]
        if prev_m > 0:
            ratio = marginal_effs[k] / prev_m
            if ratio < steepest_drop_ratio:
                steepest_drop_ratio = ratio
                cliff_spin = k + 1

    rows: List[Dict[str, Any]] = []
    for cap in range(1, n + 1):
        cum_p = cum_probs[cap - 1]
        cum_c = cum_costs[cap - 1]
        ev_eff_raw = (cum_p / cum_c) if cum_c > 0 else 0.0
        ev_eff_per_100 = ev_eff_raw * 100.0

        # Exact capped spend PMF (stop early if target hits before `cap`, else stop at `cap`)
        capped_values = cum_costs[:cap]
        capped_probs = list(first_hit_pmf[:cap])
        miss_prob = max(0.0, 1.0 - cum_p)
        capped_probs[-1] += miss_prob
        capped_expected_spend = sum(v * p for v, p in zip(capped_values, capped_probs))
        capped_quantiles = compute_pmf_quantiles(capped_values, capped_probs)

        # Sweet-spot tag: realistic 30%-70% hit window before the late-ladder cliff
        in_sweet_spot = 0.30 <= cum_p <= 0.70 and cap <= max(5, cliff_spin)

        rows.append(
            {
                "spin_cap": cap,
                "spin_cost": round(eff_costs[cap - 1], 2),
                "cumulative_cost": round(cum_c, 2),
                "marginal_hit_prob": round(first_hit_pmf[cap - 1], 6),
                "cumulative_hit_prob": round(cum_p, 6),
                "ev_efficiency_index": round(ev_eff_raw, 8),
                "ev_efficiency_per_100": round(ev_eff_per_100, 6),
                "marginal_prob_per_100": round(marginal_effs[cap - 1] * 100.0, 6),
                "expected_spend_with_stop_loss": round(capped_expected_spend, 2),
                "spend_quantiles": capped_quantiles,
                "is_ev_cliff": cap == cliff_spin,
                "sweet_spot": in_sweet_spot,
            }
        )

    best_efficiency_row = max(rows, key=lambda r: r["ev_efficiency_index"])

    return {
        "preset_key": preset.key,
        "preset_name": preset.name,
        "game": preset.game,
        "region_tier": region,
        "currency": preset.currency,
        "target_tier": target_tier,
        "discount": discount,
        "discount_label": DISCOUNT_MODIFIERS.get(discount, discount),
        "ev_cliff_spin": cliff_spin,
        "best_ev_efficiency_spin": best_efficiency_row["spin_cap"],
        "uncapped_expected_spin": round(exact["expected_spin"], 4),
        "uncapped_expected_spend": round(exact["expected_spend_uncapped"], 2),
        "uncapped_spend_quantiles": exact["spend_quantiles"],
        "spin_rows": rows,
    }


def run_grid_search_optimizer(
    registry: PresetRegistry = DEFAULT_REGISTRY,
    preset_keys: Optional[Sequence[str]] = None,
    region_tiers: Optional[Sequence[str]] = None,
    target_tiers: Sequence[str] = ("main_weapon", "operator_plus", "epic_plus", "mid_tier_plus"),
    discounts: Sequence[str] = ("none", "1cp_spin1", "half_first_3", "rebate_15pct"),
    max_budget: Optional[float] = None,
    min_hit_prob: float = 0.0,
) -> Dict[str, Any]:
    """Run full grid sweep across presets, regions, target tiers, spin caps, and discounts."""
    keys = list(preset_keys) if preset_keys else registry.list_keys()
    matrix_rows: List[Dict[str, Any]] = []
    sweet_spots: List[Dict[str, Any]] = []

    for key in keys:
        preset = registry.get(key)
        if preset.mechanic == "pity_armory":
            continue
        regions = (
            [r for r in region_tiers if r in preset.regional_ladders]
            if region_tiers
            else list(preset.regional_ladders.keys())
        )
        for region in regions:
            for target_tier in target_tiers:
                for discount in discounts:
                    # 1 CP voucher applies specifically to CP draws; skip on Diamonds unless requested
                    if preset.currency != "CP" and discount in ("1cp_spin1", "rebate_15pct"):
                        continue
                    curve = analyze_draw_strategy_curve(
                        preset=preset,
                        region_tier=region,
                        target_tier=target_tier,
                        discount=discount,
                    )
                    for row in curve["spin_rows"]:
                        if max_budget is not None and row["cumulative_cost"] > max_budget:
                            continue
                        if row["cumulative_hit_prob"] < min_hit_prob:
                            continue
                        entry = {
                            "preset_key": preset.key,
                            "preset_name": preset.name,
                            "game": preset.game,
                            "region_tier": region,
                            "currency": preset.currency,
                            "target_tier": target_tier,
                            "discount": discount,
                            "spin_cap": row["spin_cap"],
                            "cumulative_cost": row["cumulative_cost"],
                            "cumulative_hit_prob": row["cumulative_hit_prob"],
                            "ev_efficiency_per_100": row["ev_efficiency_per_100"],
                            "expected_spend_with_stop_loss": row["expected_spend_with_stop_loss"],
                            "uncapped_quantiles": curve["uncapped_spend_quantiles"],
                            "ev_cliff_spin": curve["ev_cliff_spin"],
                            "sweet_spot": row["sweet_spot"],
                        }
                        matrix_rows.append(entry)
                        if 0.30 <= entry["cumulative_hit_prob"] <= 0.70:
                            sweet_spots.append(entry)

    matrix_rows.sort(key=lambda r: r["ev_efficiency_per_100"], reverse=True)
    sweet_spots.sort(key=lambda r: r["ev_efficiency_per_100"], reverse=True)

    return {
        "total_strategies_evaluated": len(matrix_rows),
        "sweet_spot_count": len(sweet_spots),
        "top_strategies": matrix_rows[:50],
        "top_sweet_spots": sweet_spots[:25],
    }
