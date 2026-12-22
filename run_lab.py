"""Unified CLI entrypoint for Gacha Logic & Depleting-Pool Probability Lab.

Examples:
  python run_lab.py presets
  python run_lab.py exact --preset codm_standard_legendary --region 10_cp
  python run_lab.py simulate --preset codm_mythic_weapon --trials 100000
  python run_lab.py optimize --budget 500 --target epic_plus
  python run_lab.py faded-bans
  python run_lab.py armory --region 10_cp --trials 50000
  python run_lab.py mythic-cards --region 10_cp --level level_5_max
  python run_lab.py drift --target epic_plus --spins 1-3
  python run_lab.py ingest --file path/to/odds.txt
  python run_lab.py serve --port 8765
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any, List, Optional

from core.drift_analyzer import ObservationStore, analyze_drift
from core.exact_solver import (
    evaluate_preset_exact,
    optimize_faded_wheel_bans,
    solve_series_armory_exact,
)
from core.monte_carlo import (
    DepletingPoolDrawModel,
    run_series_armory_mc,
    simulate_mythic_upgrade_cards,
)
from core.optimizer import analyze_draw_strategy_curve, run_grid_search_optimizer
from core.presets import DEFAULT_REGISTRY, DISCOUNT_MODIFIERS, TARGET_TIERS
from core.schema_ingestor import ingest_file


def _print_json(data: Any) -> None:
    print(json.dumps(data, indent=2))


def _cmd_presets(args: argparse.Namespace) -> int:
    if args.json:
        _print_json(DEFAULT_REGISTRY.to_dict())
        return 0
    print("Built-In Draw Archetypes & Verified Regional Ladders:")
    print("-" * 78)
    for preset in DEFAULT_REGISTRY.all():
        totals = ", ".join(
            f"{region}={sum(ladder):,} {preset.currency}"
            for region, ladder in preset.regional_ladders.items()
        )
        print(f"  {preset.key:<25} | {preset.game:<9} | {preset.mechanic:<14} | {totals}")
    return 0


def _cmd_exact(args: argparse.Namespace) -> int:
    preset = DEFAULT_REGISTRY.get(args.preset)
    if preset.mechanic == "pity_armory":
        res = solve_series_armory_exact(preset, region_tier=args.region)
        _print_json(res)
        return 0

    exact = evaluate_preset_exact(preset, region_tier=args.region, discount=args.discount)
    if args.json:
        _print_json(exact.to_dict())
        return 0

    print(
        f"Exact Depleting-Pool Solution: {preset.name} "
        f"[region={exact.region_tier}, discount={args.discount}, total={exact.cumulative_costs[-1]:,.0f} {exact.currency}]"
    )
    print("-" * 92)
    header = f"{'Item':<26} {'Weight':>7} {'Spin1-3':>9} {'Spin9+10':>10} {'E[Spin]':>8} {'E[Cost]':>10}"
    print(header)
    print("-" * 92)
    n = len(exact.spin_costs)
    for i, name in enumerate(exact.item_names):
        s13 = exact.cumulative_probabilities[i][min(2, n - 1)] * 100.0
        late = (
            (exact.spin_probabilities[i][-2] + exact.spin_probabilities[i][-1]) * 100.0
            if n >= 2
            else exact.spin_probabilities[i][-1] * 100.0
        )
        print(
            f"{name:<26} {exact.base_weights[i]:>6.2f}% {s13:>8.3f}% {late:>9.3f}% "
            f"{exact.expected_spin_per_item[i]:>8.3f} {exact.expected_cost_per_item[i]:>10,.1f}"
        )
    return 0


def _cmd_simulate(args: argparse.Namespace) -> int:
    preset = DEFAULT_REGISTRY.get(args.preset)
    model = DepletingPoolDrawModel()
    mc = model.simulate(
        preset=preset,
        trials=args.trials,
        region_tier=args.region,
        discount=args.discount,
        seed=args.seed,
        workers=args.workers,
    )
    if args.json or preset.mechanic == "pity_armory":
        _print_json(mc)
        return 0

    exact = evaluate_preset_exact(preset, region_tier=args.region, discount=args.discount)
    max_abs_err = 0.0
    for i in range(len(exact.item_names)):
        for s in range(len(exact.spin_costs)):
            err = abs(mc["items"][i]["spin_probs"][s] - exact.spin_probabilities[i][s])
            if err > max_abs_err:
                max_abs_err = err

    print(
        f"Monte Carlo Simulation: {preset.name} ({mc['trials']:,} trials, "
        f"{mc['workers_used']} worker(s), seed={mc['seed']})"
    )
    print(f"Max absolute spin-probability error vs. Exact DP: {max_abs_err * 100:.4f}%")
    print("-" * 78)
    for i, item in enumerate(mc["items"]):
        print(
            f"  {item['name']:<26} | MC E[Spin]={item['expected_spin']:>6.3f} "
            f"(Exact={exact.expected_spin_per_item[i]:>6.3f}) | "
            f"MC E[Cost]={item['expected_cost']:>8,.1f}"
        )
    return 0


def _cmd_optimize(args: argparse.Namespace) -> int:
    if args.preset:
        preset = DEFAULT_REGISTRY.get(args.preset)
        curve = analyze_draw_strategy_curve(
            preset=preset,
            region_tier=args.region,
            target_tier=args.target,
            discount=args.discount,
        )
        if args.json:
            _print_json(curve)
            return 0
        print(
            f"Stop-Loss Curve: {curve['preset_name']} [{curve['region_tier']}, "
            f"target={curve['target_tier']}, discount={curve['discount']}]"
        )
        print(
            f"EV Cliff Spin: Spin {curve['ev_cliff_spin']} | "
            f"Best EV Efficiency: Spin {curve['best_ev_efficiency_spin']} | "
            f"Uncapped Quantiles: {curve['uncapped_spend_quantiles']}"
        )
        print("-" * 92)
        print(f"{'Cap':>4} {'Cost':>8} {'CumCost':>9} {'CumProb':>9} {'Eff/100':>9} {'E[Spend]':>10} {'Tag':>12}")
        print("-" * 92)
        for row in curve["spin_rows"]:
            tags = []
            if row["is_ev_cliff"]:
                tags.append("EV-CLIFF")
            if row["sweet_spot"]:
                tags.append("SWEET-SPOT")
            print(
                f"{row['spin_cap']:>4} {row['spin_cost']:>8.1f} {row['cumulative_cost']:>9.1f} "
                f"{row['cumulative_hit_prob'] * 100:>8.2f}% {row['ev_efficiency_per_100']:>9.5f} "
                f"{row['expected_spend_with_stop_loss']:>10.1f} {','.join(tags):>12}"
            )
        return 0

    res = run_grid_search_optimizer(
        target_tiers=(args.target,) if args.target else tuple(TARGET_TIERS.keys()),
        discounts=(args.discount,) if args.discount else tuple(DISCOUNT_MODIFIERS.keys()),
        max_budget=args.budget,
        min_hit_prob=args.min_prob,
    )
    if args.json:
        _print_json(res)
        return 0
    print(
        f"Grid-Search Optimizer: evaluated {res['total_strategies_evaluated']} strategies "
        f"({res['sweet_spot_count']} in 30%-70% sweet spot)"
    )
    print("-" * 100)
    for row in res["top_strategies"][:15]:
        print(
            f"  {row['preset_key']:<24} {row['region_tier']:<8} {row['discount']:<13} "
            f"Spin {row['spin_cap']:>2} | Cost={row['cumulative_cost']:>7.1f} | "
            f"Hit={row['cumulative_hit_prob'] * 100:>6.2f}% | Eff/100={row['ev_efficiency_per_100']:.5f}"
        )
    return 0


def _cmd_armory(args: argparse.Namespace) -> int:
    preset = DEFAULT_REGISTRY.get("codm_series_armory")
    exact = solve_series_armory_exact(preset, region_tier=args.region, hard_pity=args.pity)
    mc = run_series_armory_mc(
        preset,
        region_tier=args.region,
        trials=args.trials,
        hard_pity=args.pity,
        seed=args.seed,
    )
    _print_json({"exact_markov": exact, "monte_carlo_with_dup_rebates": mc})
    return 0


def _cmd_mythic_cards(args: argparse.Namespace) -> int:
    res = simulate_mythic_upgrade_cards(
        region_tier=args.region,
        target_level=args.level,
        trials=args.trials,
        seed=args.seed,
    )
    _print_json(res)
    return 0


def _cmd_faded_bans(args: argparse.Namespace) -> int:
    preset = DEFAULT_REGISTRY.get("free_fire_faded_wheel")
    res = optimize_faded_wheel_bans(preset, early_spin_cap=args.early_cap)
    _print_json(res)
    return 0


def _cmd_drift(args: argparse.Namespace) -> int:
    lo_s, hi_s = (int(x) for x in args.spins.split("-", 1))
    store = ObservationStore()
    report = analyze_drift(
        store=store,
        preset_key=args.preset,
        target_tier=args.target,
        spin_window=(lo_s, hi_s),
    )
    if args.json:
        _print_json(report)
        return 0

    ov = report["overall"]
    print(
        f"Observational Drift Report [target={args.target}, spins={lo_s}-{hi_s}, "
        f"N={ov['trials']} / {report['total_observations_in_db']} total]"
    )
    print(
        f"  Overall: hits={ov['hits']}/{ov['trials']} ({ov['observed_rate']*100:.2f}% vs "
        f"baseline {ov['expected_rate']*100:.2f}%), Z={ov['z_score']:.3f}, "
        f"p={ov['p_value']:.4f}, 95% Wilson CI=[{ov['wilson_ci_95'][0]*100:.2f}%, {ov['wilson_ci_95'][1]*100:.2f}%], "
        f"verdict={ov['verdict']}"
    )
    print("  By time_window (BH-FDR adjusted):")
    for row in report["by_time_window"]:
        print(
            f"    {row['segment_value']:<18} N={row['trials']:>3} hits={row['hits']:>2} "
            f"obs={row['observed_rate']*100:>6.2f}% Z={row['z_score']:>6.2f} "
            f"p={row['p_value']:.4f} adj_p={row['adjusted_p_value']:.4f} ({row['verdict']})"
        )
    print("  By session_state (BH-FDR adjusted):")
    for row in report["by_session_state"]:
        print(
            f"    {row['segment_value']:<18} N={row['trials']:>3} hits={row['hits']:>2} "
            f"obs={row['observed_rate']*100:>6.2f}% Z={row['z_score']:>6.2f} "
            f"p={row['p_value']:.4f} adj_p={row['adjusted_p_value']:.4f} ({row['verdict']})"
        )
    pg = report["power_guidance"]
    print(
        f"  Power Guidance: need ~{pg['draws_needed_for_25pct_relative_lift']:,} draws "
        f"for +25% relative lift (~{pg['draws_needed_for_50pct_relative_lift']:,} for +50%)."
    )
    return 0


def _cmd_ingest(args: argparse.Namespace) -> int:
    res = ingest_file(args.file, key=args.key, name=args.name)
    _print_json(
        {
            "raw_weight_sum": res["raw_weight_sum"],
            "normalized_weight_sum": res["normalized_weight_sum"],
            "warnings": res["warnings"],
            "preset": res["preset_dict"],
        }
    )
    return 0


def _cmd_serve(args: argparse.Namespace) -> int:
    from web.server import run_server

    run_server(host=args.host, port=args.port)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="run_lab.py",
        description="Gacha Logic & Depleting-Pool Probability Lab (100% Local-First Offline Suite)",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_pre = sub.add_parser("presets", help="List verified draw presets and regional ladders")
    p_pre.add_argument("--json", action="store_true")
    p_pre.set_defaults(func=_cmd_presets)

    p_ex = sub.add_parser("exact", help="Exact analytical bitmask DP solution")
    p_ex.add_argument("--preset", default="codm_standard_legendary")
    p_ex.add_argument("--region", default=None)
    p_ex.add_argument("--discount", default="none", choices=list(DISCOUNT_MODIFIERS.keys()))
    p_ex.add_argument("--json", action="store_true")
    p_ex.set_defaults(func=_cmd_exact)

    p_sim = sub.add_parser("simulate", help="Multi-process Monte Carlo simulation")
    p_sim.add_argument("--preset", default="codm_standard_legendary")
    p_sim.add_argument("--region", default=None)
    p_sim.add_argument("--discount", default="none", choices=list(DISCOUNT_MODIFIERS.keys()))
    p_sim.add_argument("--trials", type=int, default=100_000)
    p_sim.add_argument("--seed", type=int, default=42)
    p_sim.add_argument("--workers", type=int, default=None)
    p_sim.add_argument("--json", action="store_true")
    p_sim.set_defaults(func=_cmd_simulate)

    p_opt = sub.add_parser("optimize", help="Grid-search stop-loss & EV-cliff optimizer")
    p_opt.add_argument("--preset", default=None, help="Specific preset for full spin-by-spin curve")
    p_opt.add_argument("--region", default=None)
    p_opt.add_argument("--target", default="epic_plus", choices=list(TARGET_TIERS.keys()))
    p_opt.add_argument("--discount", default="none", choices=list(DISCOUNT_MODIFIERS.keys()))
    p_opt.add_argument("--budget", type=float, default=None)
    p_opt.add_argument("--min-prob", type=float, default=0.0)
    p_opt.add_argument("--json", action="store_true")
    p_opt.set_defaults(func=_cmd_optimize)

    p_arm = sub.add_parser("armory", help="CODM Series Armory exact + Monte Carlo evaluator")
    p_arm.add_argument("--region", default="10_cp")
    p_arm.add_argument("--pity", type=int, default=75)
    p_arm.add_argument("--trials", type=int, default=30_000)
    p_arm.add_argument("--seed", type=int, default=42)
    p_arm.set_defaults(func=_cmd_armory)

    p_mc = sub.add_parser("mythic-cards", help="CODM Mythic Upgrade Card crate EV simulator")
    p_mc.add_argument("--region", default="10_cp")
    p_mc.add_argument("--level", default="level_5_max")
    p_mc.add_argument("--trials", type=int, default=20_000)
    p_mc.add_argument("--seed", type=int, default=42)
    p_mc.set_defaults(func=_cmd_mythic_cards)

    p_ff = sub.add_parser("faded-bans", help="Free Fire Faded Wheel 2-item ban optimizer")
    p_ff.add_argument("--early-cap", type=int, default=3)
    p_ff.set_defaults(func=_cmd_faded_bans)

    p_dr = sub.add_parser("drift", help="Observational drift & timing hypothesis verification")
    p_dr.add_argument("--preset", default="codm_standard_legendary")
    p_dr.add_argument("--target", default="epic_plus", choices=list(TARGET_TIERS.keys()))
    p_dr.add_argument("--spins", default="1-3", help="Spin range, e.g. 1-3 or 1-5")
    p_dr.add_argument("--json", action="store_true")
    p_dr.set_defaults(func=_cmd_drift)

    p_ing = sub.add_parser("ingest", help="Parse offline JSON/CSV/text `?` odds file into a preset")
    p_ing.add_argument("--file", required=True)
    p_ing.add_argument("--key", default=None)
    p_ing.add_argument("--name", default=None)
    p_ing.set_defaults(func=_cmd_ingest)

    p_srv = sub.add_parser("serve", help="Start local web control center at http://127.0.0.1:8765")
    p_srv.add_argument("--host", default="127.0.0.1")
    p_srv.add_argument("--port", type=int, default=8765)
    p_srv.set_defaults(func=_cmd_serve)

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    raise SystemExit(main())
