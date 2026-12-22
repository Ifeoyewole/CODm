"""Exact analytical dynamic-programming solver for depleting-pool draws.

Uses exact bitmask DP over subset states (2^N states; for N=10, only 1,024 states)
to compute deterministic ground-truth probabilities with zero sampling variance:
  P_k(i) = w_i / sum_{j in R_k} w_j

Also provides:
- Exact combined-tier first-hit PMFs & spend quantiles (no union-bound approximation)
- Dynamic state-dependent next-spin evaluator (given already-drawn items)
- Exact Free Fire Faded Wheel 2-item ban optimizer (all C(10, 2) = 45 pairs)
- Exact 1D absorbing Markov chain solver for pity-capped Series Armory pools
"""

from __future__ import annotations

from itertools import combinations
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from core.contracts import DrawPreset, ExactSolveResult, PoolItem
from core.presets import apply_discount_ladder


def _validate_pool(weights: Sequence[float], costs: Sequence[float]) -> None:
    if not weights:
        raise ValueError("Pool must contain at least one item.")
    if len(weights) > 16:
        raise ValueError(
            f"Exact bitmask DP supports up to 16 items (got {len(weights)}); "
            "use Monte Carlo for larger pools."
        )
    if any(w <= 0 for w in weights):
        raise ValueError("All item weights must be strictly positive.")
    if len(costs) < len(weights):
        raise ValueError(
            f"Cost ladder length ({len(costs)}) must be >= active item count ({len(weights)})."
        )


def resolve_active_items(
    preset: DrawPreset,
    banned_indices: Optional[Sequence[int]] = None,
) -> List[PoolItem]:
    """Return active pool items after applying any pre-spin removals (e.g., Faded Wheel)."""
    items = list(preset.items)
    if preset.pre_spin_removals <= 0:
        return items

    if banned_indices is None:
        default_bans = preset.metadata.get("default_banned_indices")
        if default_bans:
            banned = set(int(i) for i in default_bans)
        else:
            # Default heuristic: remove the lowest-value filler items
            ranked = sorted(
                range(len(items)),
                key=lambda idx: (
                    items[idx].category != "filler",
                    items[idx].token_value,
                    items[idx].personal_value,
                    -items[idx].weight,
                ),
            )
            banned = set(ranked[: preset.pre_spin_removals])
    else:
        banned = set(int(i) for i in banned_indices)

    if len(banned) != preset.pre_spin_removals:
        raise ValueError(
            f"Preset '{preset.key}' requires exactly {preset.pre_spin_removals} pre-spin removals, "
            f"got {len(banned)}."
        )
    if any(idx < 0 or idx >= len(items) for idx in banned):
        raise ValueError(f"Banned indices {sorted(banned)} out of bounds for {len(items)} items.")

    return [item for idx, item in enumerate(items) if idx not in banned]


def solve_depleting_pool_exact(
    items: Sequence[PoolItem],
    costs: Sequence[float],
    preset_key: str = "custom",
    region_tier: str = "custom",
    currency: str = "CP",
) -> ExactSolveResult:
    """Exact bitmask DP solver for sampling without replacement."""
    n = len(items)
    weights = [float(item.weight) for item in items]
    active_costs = [float(c) for c in costs[:n]]
    _validate_pool(weights, active_costs)

    num_states = 1 << n
    total_weight = sum(weights)

    # Precompute remaining weight for every drawn-bitmask in O(2^N)
    rem_weight = [0.0] * num_states
    rem_weight[0] = total_weight
    for mask in range(1, num_states):
        lsb = mask & -mask
        idx = lsb.bit_length() - 1
        rem_weight[mask] = rem_weight[mask ^ lsb] - weights[idx]

    state_prob = [0.0] * num_states
    state_prob[0] = 1.0

    spin_probs = [[0.0] * n for _ in range(n)]

    for mask in range(num_states - 1):
        p = state_prob[mask]
        if p == 0.0:
            continue
        spin_idx = mask.bit_count()
        inv_rem = p / rem_weight[mask]
        remaining_mask = ((num_states - 1) ^ mask)
        m = remaining_mask
        while m:
            lsb = m & -m
            i = lsb.bit_length() - 1
            trans = inv_rem * weights[i]
            spin_probs[i][spin_idx] += trans
            state_prob[mask | lsb] += trans
            m ^= lsb

    cum_costs: List[float] = []
    running = 0.0
    for c in active_costs:
        running += c
        cum_costs.append(running)

    cum_probs: List[List[float]] = []
    expected_spins: List[float] = []
    expected_costs: List[float] = []

    for i in range(n):
        c_row: List[float] = []
        acc = 0.0
        e_spin = 0.0
        e_cost = 0.0
        for s in range(n):
            p_is = spin_probs[i][s]
            acc += p_is
            c_row.append(min(1.0, acc))
            e_spin += (s + 1) * p_is
            e_cost += cum_costs[s] * p_is
        cum_probs.append(c_row)
        expected_spins.append(e_spin)
        expected_costs.append(e_cost)

    return ExactSolveResult(
        preset_key=preset_key,
        region_tier=region_tier,
        currency=currency,
        spin_costs=active_costs,
        cumulative_costs=cum_costs,
        item_names=[item.name for item in items],
        item_tiers=[item.tier for item in items],
        base_weights=weights,
        spin_probabilities=spin_probs,
        cumulative_probabilities=cum_probs,
        expected_spin_per_item=expected_spins,
        expected_cost_per_item=expected_costs,
    )


def solve_target_set_exact(
    items: Sequence[PoolItem],
    costs: Sequence[float],
    target_indices: Sequence[int],
) -> Dict[str, Any]:
    """Compute exact first-hit PMF, cumulative hit curve, and exact spend quantiles
    for hitting ANY item in `target_indices` without replacement.
    """
    n = len(items)
    weights = [float(item.weight) for item in items]
    active_costs = [float(c) for c in costs[:n]]
    _validate_pool(weights, active_costs)

    target_mask = 0
    for idx in target_indices:
        if 0 <= idx < n:
            target_mask |= 1 << idx
    if target_mask == 0:
        raise ValueError("Target set resolved to zero items in the active pool.")

    num_states = 1 << n
    total_weight = sum(weights)

    rem_weight = [0.0] * num_states
    rem_weight[0] = total_weight
    for mask in range(1, num_states):
        lsb = mask & -mask
        idx = lsb.bit_length() - 1
        rem_weight[mask] = rem_weight[mask ^ lsb] - weights[idx]

    # Only need to propagate states where NO target item has been drawn yet!
    no_target_prob = [0.0] * num_states
    no_target_prob[0] = 1.0
    first_hit_pmf = [0.0] * n

    for mask in range(num_states - 1):
        if mask & target_mask:
            continue
        p = no_target_prob[mask]
        if p == 0.0:
            continue
        spin_idx = mask.bit_count()
        inv_rem = p / rem_weight[mask]
        remaining_mask = (num_states - 1) ^ mask
        m = remaining_mask
        while m:
            lsb = m & -m
            i = lsb.bit_length() - 1
            trans = inv_rem * weights[i]
            if lsb & target_mask:
                first_hit_pmf[spin_idx] += trans
            else:
                no_target_prob[mask | lsb] += trans
            m ^= lsb

    cum_costs: List[float] = []
    running = 0.0
    for c in active_costs:
        running += c
        cum_costs.append(running)

    cum_hit_probs: List[float] = []
    acc = 0.0
    expected_spin = 0.0
    expected_spend_uncapped = 0.0
    for s in range(n):
        acc += first_hit_pmf[s]
        cum_hit_probs.append(min(1.0, acc))
        expected_spin += (s + 1) * first_hit_pmf[s]
        expected_spend_uncapped += cum_costs[s] * first_hit_pmf[s]

    quantiles = compute_pmf_quantiles(cum_costs, first_hit_pmf, (0.10, 0.25, 0.50, 0.75, 0.90))

    return {
        "first_hit_pmf": first_hit_pmf,
        "cumulative_hit_probs": cum_hit_probs,
        "spin_costs": active_costs,
        "cumulative_costs": cum_costs,
        "expected_spin": expected_spin,
        "expected_spend_uncapped": expected_spend_uncapped,
        "spend_quantiles": quantiles,
    }


def compute_pmf_quantiles(
    values: Sequence[float],
    probs: Sequence[float],
    quantiles: Sequence[float] = (0.10, 0.25, 0.50, 0.75, 0.90),
) -> Dict[str, float]:
    """Compute exact distribution quantiles from a discrete sorted value/probability PMF."""
    pairs = sorted(zip(values, probs), key=lambda pair: pair[0])
    result: Dict[str, float] = {}
    for q in quantiles:
        key = f"p{int(round(q * 100))}"
        cdf = 0.0
        chosen = pairs[-1][0]
        for val, p in pairs:
            cdf += p
            if cdf + 1e-12 >= q:
                chosen = val
                break
        result[key] = round(float(chosen), 2)
    return result


def evaluate_preset_exact(
    preset: DrawPreset,
    region_tier: Optional[str] = None,
    discount: str = "none",
    banned_indices: Optional[Sequence[int]] = None,
) -> ExactSolveResult:
    """High-level wrapper to solve any depleting-pool or Faded Wheel preset."""
    if preset.mechanic == "pity_armory":
        raise ValueError(
            "Series Armory uses a pity-capped pool; call solve_series_armory_exact() "
            "or run_series_armory_mc()."
        )
    region = region_tier or preset.default_region
    active_items = resolve_active_items(preset, banned_indices=banned_indices)
    raw_ladder = preset.get_ladder(region)
    eff_ladder = apply_discount_ladder(raw_ladder, discount=discount)
    return solve_depleting_pool_exact(
        items=active_items,
        costs=eff_ladder,
        preset_key=preset.key,
        region_tier=region,
        currency=preset.currency,
    )


def evaluate_next_spin_decision(
    items: Sequence[PoolItem],
    costs: Sequence[float],
    drawn_indices: Iterable[int],
    target_indices: Iterable[int],
) -> Dict[str, Any]:
    """State-dependent stopping advisor (Bellman-style live re-normalization).

    Given the exact items already pulled on earlier spins, computes the exact
    probability and marginal CP efficiency of taking the next spin.
    """
    drawn_set = set(int(i) for i in drawn_indices)
    target_set = set(int(i) for i in target_indices)
    spin_next = len(drawn_set) + 1
    if spin_next > len(items):
        return {"status": "pool_exhausted", "next_spin": None}
    if drawn_set & target_set:
        return {
            "status": "target_already_acquired",
            "next_spin": spin_next,
            "recommendation": "STOP — target item already obtained.",
        }

    remaining_items = [item for i, item in enumerate(items) if i not in drawn_set]
    rem_weight = sum(item.weight for item in remaining_items)
    target_rem_weight = sum(
        items[i].weight for i in target_set if i not in drawn_set and 0 <= i < len(items)
    )
    next_cost = float(costs[spin_next - 1])
    next_hit_prob = target_rem_weight / rem_weight if rem_weight > 0 else 0.0
    marginal_ev_per_100 = (next_hit_prob / next_cost) * 100.0 if next_cost > 0 else 0.0
    expected_personal_value = (
        sum(item.weight * item.personal_value for item in remaining_items) / rem_weight
        if rem_weight > 0
        else 0.0
    )
    net_ev = expected_personal_value - next_cost

    return {
        "status": "active",
        "next_spin": spin_next,
        "next_spin_cost": round(next_cost, 2),
        "remaining_items": len(remaining_items),
        "next_spin_target_prob": round(next_hit_prob, 6),
        "marginal_prob_per_100_currency": round(marginal_ev_per_100, 6),
        "expected_personal_value": round(expected_personal_value, 2),
        "expected_net_value": round(net_ev, 2),
        "recommendation": (
            "TAKE SPIN (positive personal Net EV)"
            if net_ev > 0
            else "STOP (negative personal Net EV — past value cliff)"
        ),
    }


def optimize_faded_wheel_bans(
    preset: DrawPreset,
    early_spin_cap: int = 3,
) -> Dict[str, Any]:
    """Exhaustively evaluate all C(10, 2) = 45 pre-spin ban pairs for Free Fire Faded Wheel."""
    if preset.pre_spin_removals != 2:
        raise ValueError("Faded Wheel ban optimizer requires pre_spin_removals == 2.")

    items = list(preset.items)
    ladder = preset.get_ladder()
    candidates: List[Dict[str, Any]] = []

    for ban_a, ban_b in combinations(range(len(items)), 2):
        # Never evaluate banning the grand prize itself
        if items[ban_a].tier == "main_weapon" or items[ban_b].tier == "main_weapon":
            continue
        active = [it for idx, it in enumerate(items) if idx not in (ban_a, ban_b)]
        res = solve_depleting_pool_exact(active, ladder, preset.key, preset.default_region, preset.currency)
        grand_idx = next(i for i, it in enumerate(active) if it.tier == "main_weapon")
        early_grand_prob = res.cumulative_probabilities[grand_idx][early_spin_cap - 1]
        # Expected token yield across the first `early_spin_cap` spins
        expected_early_tokens = sum(
            active[i].token_value * res.cumulative_probabilities[i][early_spin_cap - 1]
            for i in range(len(active))
        )
        candidates.append(
            {
                "banned_indices": [ban_a, ban_b],
                "banned_names": [items[ban_a].name, items[ban_b].name],
                "early_grand_prize_prob": round(early_grand_prob, 6),
                "expected_early_token_yield": round(expected_early_tokens, 4),
                "expected_grand_prize_cost": round(res.expected_cost_per_item[grand_idx], 2),
            }
        )

    best_by_grand_odds = max(candidates, key=lambda c: c["early_grand_prize_prob"])
    best_by_fallback_tokens = max(candidates, key=lambda c: c["expected_early_token_yield"])

    return {
        "evaluated_pairs": len(candidates),
        "early_spin_cap": early_spin_cap,
        "best_for_early_grand_prize_odds": best_by_grand_odds,
        "best_for_fallback_token_yield": best_by_fallback_tokens,
        "top_5_by_grand_odds": sorted(
            candidates, key=lambda c: c["early_grand_prize_prob"], reverse=True
        )[:5],
    }


def solve_series_armory_exact(
    preset: DrawPreset,
    region_tier: Optional[str] = None,
    target_rate_up: Optional[float] = None,
    hard_pity: Optional[int] = None,
) -> Dict[str, Any]:
    """Exact 1D absorbing Markov-chain solver for pity-capped CODM Series Armory pools.

    Computes the exact pull distribution to obtain the selected target Legendary
    under per-pull rate `p_target`, off-banner rate `p_other`, milestone free-ticket
    rebates, and a guaranteed hard-pity ceiling.
    """
    region = region_tier or preset.default_region
    pity = int(hard_pity or preset.hard_pity or 75)
    pull_cost = float(preset.get_ladder(region)[0])

    total_w = sum(it.weight for it in preset.items)
    target_item = next(it for it in preset.items if it.tier == "main_weapon")
    p_target = (
        float(target_rate_up)
        if target_rate_up is not None
        else (target_item.weight / total_w)
    )
    if not (0.0 < p_target <= 1.0):
        raise ValueError("target_rate_up must be in (0, 1].")

    milestones: Dict[int, int] = {
        int(k): int(v) for k, v in preset.metadata.get("milestone_free_tickets", {}).items()
    }

    # Exact PMF of pull number k in 1..pity where target is first won
    pmf: List[float] = []
    surv = 1.0
    for k in range(1, pity + 1):
        if k == pity:
            hit_k = surv
        else:
            hit_k = surv * p_target
        pmf.append(hit_k)
        surv -= hit_k

    # Effective net CP paid by pull k accounting for milestone free tickets earned strictly before pull k
    net_costs: List[float] = []
    free_tickets_earned = 0
    for k in range(1, pity + 1):
        paid_pulls = max(1, k - free_tickets_earned)
        net_costs.append(paid_pulls * pull_cost)
        if k in milestones:
            free_tickets_earned += milestones[k]

    expected_pulls = sum((k + 1) * p for k, p in enumerate(pmf))
    expected_net_cp = sum(c * p for c, p in zip(net_costs, pmf))
    quantiles = compute_pmf_quantiles(net_costs, pmf)

    return {
        "preset_key": preset.key,
        "region_tier": region,
        "currency": preset.currency,
        "hard_pity": pity,
        "per_pull_target_prob": round(p_target, 6),
        "single_pull_cost": pull_cost,
        "expected_pulls_to_target": round(expected_pulls, 4),
        "expected_net_cost": round(expected_net_cp, 2),
        "prob_hit_before_pity": round(sum(pmf[:-1]), 6),
        "prob_hit_at_hard_pity": round(pmf[-1], 6),
        "spend_quantiles": quantiles,
        "cumulative_curve": [
            {
                "pull": k + 1,
                "cum_prob": round(sum(pmf[: k + 1]), 6),
                "net_cost": round(net_costs[k], 2),
            }
            for k in range(pity)
        ],
    }
