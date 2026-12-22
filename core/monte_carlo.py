"""Multi-process parallel Monte Carlo simulation engine.

Scales across CPU cores via `concurrent.futures.ProcessPoolExecutor` for 100,000+
trial stress tests, pity-capped Series Armory pools, and Mythic Upgrade Card crates.
Uses top-level worker functions for full Windows (`spawn`) compatibility.
"""

from __future__ import annotations

import os
import random
from concurrent.futures import ProcessPoolExecutor
from typing import Any, Dict, List, Optional, Sequence, Tuple

from core.contracts import BaseDrawModel, DrawPreset, ExactSolveResult, PoolItem
from core.exact_solver import evaluate_preset_exact, resolve_active_items
from core.presets import MYTHIC_UPGRADE_CARD_CRATE, apply_discount_ladder


def _depleting_pool_worker(
    args: Tuple[Tuple[float, ...], int, int]
) -> List[List[int]]:
    """Top-level picklable worker executing `trials` draws without replacement."""
    weights, trials, seed = args
    rng = random.Random(seed)
    n = len(weights)
    counts = [[0] * n for _ in range(n)]
    base_weights = list(weights)

    for _ in range(trials):
        rem_idx = list(range(n))
        rem_w = base_weights[:]
        total_w = sum(rem_w)
        for spin in range(n):
            r = rng.random() * total_w
            acc = 0.0
            chosen_pos = len(rem_idx) - 1
            for pos, w in enumerate(rem_w):
                acc += w
                if r <= acc:
                    chosen_pos = pos
                    break
            item_id = rem_idx.pop(chosen_pos)
            chosen_w = rem_w.pop(chosen_pos)
            total_w -= chosen_w
            counts[item_id][spin] += 1

    return counts


def run_depleting_pool_mc(
    items: Sequence[PoolItem],
    costs: Sequence[float],
    trials: int = 100_000,
    seed: int = 42,
    workers: Optional[int] = None,
    preset_key: str = "custom",
    region_tier: str = "custom",
    currency: str = "CP",
) -> Dict[str, Any]:
    """Run multi-process Monte Carlo simulation for a depleting-pool draw."""
    if trials <= 0:
        raise ValueError("trials must be a positive integer.")

    n = len(items)
    weights = tuple(float(item.weight) for item in items)
    active_costs = [float(c) for c in costs[:n]]
    if len(active_costs) < n:
        raise ValueError("Cost ladder length must be >= active item count.")

    cpu_count = os.cpu_count() or 1
    if workers is None:
        effective_workers = 1 if trials < 25_000 else min(cpu_count, 8)
    else:
        effective_workers = max(1, min(int(workers), cpu_count))

    # Split trials deterministically across workers
    base_chunk = trials // effective_workers
    remainder = trials % effective_workers
    tasks: List[Tuple[Tuple[float, ...], int, int]] = []
    for idx in range(effective_workers):
        chunk = base_chunk + (1 if idx < remainder else 0)
        if chunk > 0:
            tasks.append((weights, chunk, seed + idx * 1_000_003))

    merged = [[0] * n for _ in range(n)]
    if effective_workers == 1 or len(tasks) == 1:
        partials = [_depleting_pool_worker(tasks[0])]
    else:
        with ProcessPoolExecutor(max_workers=effective_workers) as pool:
            partials = list(pool.map(_depleting_pool_worker, tasks))

    for part in partials:
        for i in range(n):
            row_m = merged[i]
            row_p = part[i]
            for s in range(n):
                row_m[s] += row_p[s]

    cum_costs: List[float] = []
    running = 0.0
    for c in active_costs:
        running += c
        cum_costs.append(running)

    item_results: List[Dict[str, Any]] = []
    for i, item in enumerate(items):
        spin_probs = [merged[i][s] / trials for s in range(n)]
        cum_probs: List[float] = []
        acc = 0.0
        exp_spin = 0.0
        exp_cost = 0.0
        for s in range(n):
            acc += spin_probs[s]
            cum_probs.append(min(1.0, acc))
            exp_spin += (s + 1) * spin_probs[s]
            exp_cost += cum_costs[s] * spin_probs[s]
        item_results.append(
            {
                "name": item.name,
                "tier": item.tier,
                "base_weight": item.weight,
                "spin_probs": [round(p, 8) for p in spin_probs],
                "cumulative_probs": [round(p, 8) for p in cum_probs],
                "expected_spin": round(exp_spin, 4),
                "expected_cost": round(exp_cost, 2),
            }
        )

    return {
        "preset_key": preset_key,
        "region_tier": region_tier,
        "currency": currency,
        "trials": trials,
        "workers_used": effective_workers,
        "seed": seed,
        "spin_costs": [round(c, 2) for c in active_costs],
        "cumulative_costs": [round(c, 2) for c in cum_costs],
        "items": item_results,
    }


def _series_armory_worker(
    args: Tuple[float, float, int, float, Tuple[Tuple[int, int], ...], float, int, int]
) -> Tuple[List[int], List[float], int, int]:
    """Worker for pity-capped CODM Series Armory Monte Carlo simulation."""
    (
        p_target,
        p_off_banner,
        hard_pity,
        pull_cost,
        milestones_tuple,
        dup_cp_equiv,
        trials,
        seed,
    ) = args
    rng = random.Random(seed)
    milestones = dict(milestones_tuple)

    pulls_list: List[int] = []
    net_costs: List[float] = []
    off_banner_total = 0
    pity_hits = 0

    for _ in range(trials):
        free_tickets = 0
        paid_pulls = 0
        dup_rebate_cp = 0.0
        for k in range(1, hard_pity + 1):
            if free_tickets > 0:
                free_tickets -= 1
            else:
                paid_pulls += 1

            if k == hard_pity:
                pity_hits += 1
                pulls_list.append(k)
                net_costs.append(max(0.0, paid_pulls * pull_cost - dup_rebate_cp))
                break

            r = rng.random()
            if r < p_target:
                pulls_list.append(k)
                net_costs.append(max(0.0, paid_pulls * pull_cost - dup_rebate_cp))
                break
            elif r < p_target + p_off_banner:
                off_banner_total += 1
            else:
                # Approximate duplicate filler token conversion after spin 10
                if k > 10 and rng.random() < 0.35:
                    dup_rebate_cp += dup_cp_equiv

            if k in milestones:
                free_tickets += milestones[k]

    return pulls_list, net_costs, off_banner_total, pity_hits


def run_series_armory_mc(
    preset: DrawPreset,
    region_tier: Optional[str] = None,
    trials: int = 50_000,
    target_rate_up: Optional[float] = None,
    hard_pity: Optional[int] = None,
    seed: int = 42,
    workers: Optional[int] = None,
) -> Dict[str, Any]:
    """Run Monte Carlo simulation for pity-capped CODM Series Armory pools."""
    region = region_tier or preset.default_region
    pity = int(hard_pity or preset.hard_pity or 75)
    pull_cost = float(preset.get_ladder(region)[0])

    total_w = sum(it.weight for it in preset.items)
    target_item = next(it for it in preset.items if it.tier == "main_weapon")
    off_item = next((it for it in preset.items if it.tier == "operator"), None)
    p_target = (
        float(target_rate_up)
        if target_rate_up is not None
        else target_item.weight / total_w
    )
    p_off = (off_item.weight / total_w) if off_item else 0.0
    milestones = tuple(
        sorted(
            (int(k), int(v))
            for k, v in preset.metadata.get("milestone_free_tickets", {}).items()
        )
    )
    dup_cp = float(preset.metadata.get("duplicate_token_conversion_cp_equiv", 15.0))

    cpu_count = os.cpu_count() or 1
    effective_workers = (
        1 if trials < 20_000 else min(workers or cpu_count, cpu_count, 8)
    )
    base_chunk = trials // effective_workers
    remainder = trials % effective_workers
    tasks = []
    for idx in range(effective_workers):
        chunk = base_chunk + (1 if idx < remainder else 0)
        if chunk > 0:
            tasks.append(
                (p_target, p_off, pity, pull_cost, milestones, dup_cp, chunk, seed + idx * 99991)
            )

    if effective_workers == 1:
        results = [_series_armory_worker(tasks[0])]
    else:
        with ProcessPoolExecutor(max_workers=effective_workers) as pool:
            results = list(pool.map(_series_armory_worker, tasks))

    all_pulls: List[int] = []
    all_costs: List[float] = []
    off_banner_total = 0
    pity_hits = 0
    for pulls_chunk, costs_chunk, off_c, pity_c in results:
        all_pulls.extend(pulls_chunk)
        all_costs.extend(costs_chunk)
        off_banner_total += off_c
        pity_hits += pity_c

    all_costs.sort()
    n = len(all_costs)

    def _q(frac: float) -> float:
        idx = min(n - 1, max(0, int(frac * (n - 1))))
        return round(all_costs[idx], 2)

    return {
        "preset_key": preset.key,
        "region_tier": region,
        "currency": preset.currency,
        "trials": trials,
        "hard_pity": pity,
        "per_pull_target_prob": round(p_target, 6),
        "mean_pulls_to_target": round(sum(all_pulls) / n, 4),
        "mean_net_cost_after_rebates": round(sum(all_costs) / n, 2),
        "mean_off_banner_legendaries": round(off_banner_total / n, 4),
        "pity_hit_rate": round(pity_hits / n, 6),
        "net_cost_quantiles": {
            "p10": _q(0.10),
            "p25": _q(0.25),
            "p50": _q(0.50),
            "p75": _q(0.75),
            "p90": _q(0.90),
        },
    }


def simulate_mythic_upgrade_cards(
    region_tier: str = "10_cp",
    target_level: str = "level_5_max",
    trials: int = 20_000,
    seed: int = 42,
) -> Dict[str, Any]:
    """Simulate Mythic Upgrade Card crates to estimate expected CP to max a Mythic weapon."""
    crate_cfg = MYTHIC_UPGRADE_CARD_CRATE
    cost_map: Dict[str, int] = crate_cfg["cost_per_10_crates_by_region"]  # type: ignore[assignment]
    if region_tier not in cost_map:
        raise KeyError(f"Unknown region '{region_tier}'. Available: {', '.join(cost_map)}")
    targets: Dict[str, int] = crate_cfg["level_card_targets"]  # type: ignore[assignment]
    if target_level not in targets:
        raise KeyError(f"Unknown target level '{target_level}'. Available: {', '.join(targets)}")

    cost_per_10 = float(cost_map[region_tier])
    cost_per_1 = cost_per_10 / 10.0
    needed_cards = int(targets[target_level])
    outcomes: List[Dict[str, float]] = crate_cfg["card_outcomes"]  # type: ignore[assignment]
    milestones: Dict[int, int] = crate_cfg["milestone_bonuses"]  # type: ignore[assignment]

    # Exact single-crate EV
    single_crate_ev = sum(o["cards"] * o["prob"] for o in outcomes)

    # Precompute CDF for fast sampling
    cdf: List[Tuple[float, int]] = []
    acc = 0.0
    for o in outcomes:
        acc += float(o["prob"])
        cdf.append((acc, int(o["cards"])))

    rng = random.Random(seed)
    crates_needed: List[int] = []
    cp_needed: List[float] = []

    for _ in range(trials):
        cards = 0
        opened = 0
        while cards < needed_cards:
            opened += 1
            r = rng.random()
            won_cards = cdf[-1][1]
            for thresh, c_val in cdf:
                if r <= thresh:
                    won_cards = c_val
                    break
            cards += won_cards
            if opened in milestones:
                cards += milestones[opened]
        crates_needed.append(opened)
        cp_needed.append(opened * cost_per_1)

    cp_needed.sort()
    n = len(cp_needed)

    def _q(frac: float) -> float:
        return round(cp_needed[min(n - 1, int(frac * (n - 1)))], 2)

    return {
        "crate_name": crate_cfg["crate_name"],
        "region_tier": region_tier,
        "target_level": target_level,
        "cards_required": needed_cards,
        "single_crate_expected_cards": round(single_crate_ev, 4),
        "cost_per_10_crates_cp": cost_per_10,
        "trials": trials,
        "mean_crates": round(sum(crates_needed) / n, 2),
        "mean_cp": round(sum(cp_needed) / n, 2),
        "cp_quantiles": {
            "p10": _q(0.10),
            "p25": _q(0.25),
            "p50": _q(0.50),
            "p75": _q(0.75),
            "p90": _q(0.90),
        },
    }


class DepletingPoolDrawModel(BaseDrawModel):
    """Reference implementation of the `BaseDrawModel` plugin contract."""

    def solve_exact(
        self,
        preset: DrawPreset,
        region_tier: Optional[str] = None,
        discount: str = "none",
    ) -> ExactSolveResult:
        return evaluate_preset_exact(preset, region_tier=region_tier, discount=discount)

    def simulate(
        self,
        preset: DrawPreset,
        trials: int = 100_000,
        region_tier: Optional[str] = None,
        discount: str = "none",
        seed: Optional[int] = None,
        workers: Optional[int] = None,
    ) -> Dict[str, Any]:
        if preset.mechanic == "pity_armory":
            return run_series_armory_mc(
                preset,
                region_tier=region_tier,
                trials=trials,
                seed=42 if seed is None else seed,
                workers=workers,
            )
        region = region_tier or preset.default_region
        active_items = resolve_active_items(preset)
        ladder = apply_discount_ladder(preset.get_ladder(region), discount=discount)
        return run_depleting_pool_mc(
            items=active_items,
            costs=ladder,
            trials=trials,
            seed=42 if seed is None else seed,
            workers=workers,
            preset_key=preset.key,
            region_tier=region,
            currency=preset.currency,
        )
