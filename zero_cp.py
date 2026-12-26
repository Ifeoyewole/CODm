"""PC-only experiment. No ADB, network, account or currency access."""
import argparse
import json
import random
from collections import defaultdict
from pathlib import Path

from core.presets import DEFAULT_CODM_10_ITEM_POOL


def cumulative(weights, target):
    """Propagate probability mass only while the target remains undrawn."""
    states = {0: 1.0}
    result = []
    for _ in weights:
        following = defaultdict(float)
        for mask, mass in states.items():
            remaining = [i for i in range(len(weights)) if not mask & (1 << i)]
            total = sum(weights[i] for i in remaining)
            for i in remaining:
                if i != target:
                    following[mask | (1 << i)] += mass * weights[i] / total
        result.append(max(0.0, 1 - sum(following.values())))
        states = following
    return result


def experiment(target=0, seed=2026, rounds=500, per_hour=1000):
    pool = DEFAULT_CODM_10_ITEM_POOL
    weights = [item.weight for item in pool]
    odds = cumulative(weights, target)
    rng = random.Random(seed)
    # Each hour is an independent group of fresh draws under identical odds.
    maxima = []
    first = None
    for _ in range(rounds):
        hits = [sum(rng.random() < odds[0] for _ in range(per_hour))
                for _ in range(24)]
        if first is None:
            first = hits
        maxima.append(max(hits) / per_hour)
    return {
        "source": "synthetic, standard Legendary preset, weighted without replacement",
        "target": pool[target].name, "cp_spent": 0,
        "probability_by_spin": dict(enumerate(odds, 1)),
        "equal_odds_timing_control": {
            "seed": seed, "rounds": rounds, "fresh_first_spins_per_hour": per_hour,
            "first_round_hits_in_24_groups": first,
            "mean_best_group_rate": sum(maxima) / rounds,
            "fraction_with_best_group_at_least_twice_baseline":
                sum(rate >= 2 * odds[0] for rate in maxima) / rounds,
            "interpretation": "All groups have identical true odds. No real timing inference."
        }
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", type=int, choices=range(10), default=0,
                        help="Zero-based preset index, 0 main weapon, 1 operator")
    parser.add_argument("--seed", type=int, default=2026)
    args = parser.parse_args()
    output = Path("exports") / f"synthetic-{args.target}-{args.seed}.json"
    output.parent.mkdir(exist_ok=True)
    report = json.dumps(experiment(args.target, args.seed), indent=2)
    output.write_text(report + "\n", encoding="utf-8")
    print(report, output, sep="\n")
