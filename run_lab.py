"""CLI-First Gacha & Native Engine Lab (gacha-native-lab).

Subcommands:
  pull         Offline ADB APK pull & SHA-256 integrity manifest
  inspect-rea  REA static inspection of hashed APKs & lib/*.so slices
  sim          Exact depleting-pool DP + optional parallel Monte Carlo sweeps
  drift        Observational drift audit (Binomial p-value, Wilson CI, Z-score)
  all          Run offline inspection (if APKs present), sim, and drift into reports/
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import List, Optional

from analysis.rea_inspect import run_rea_inspection
from core.drift import ObservationStore, analyze_drift
from core.monte_carlo import DepletingPoolDrawModel
from core.presets import DEFAULT_REGISTRY
from core.solver import solve_depleting_pool_exact
from ingest.adb_pull import AdbError, pull_apk


def _cmd_pull(args: argparse.Namespace) -> int:
    try:
        res = pull_apk(args.pkg, Path(args.out_dir))
    except AdbError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(res, indent=2))
    return 0


def _cmd_inspect_rea(args: argparse.Namespace) -> int:
    res = run_rea_inspection(Path(args.target_dir), reports_dir=Path(args.reports_dir))
    print(f"Native inventory: {res['inventory_path']}")
    print(f"Native summary:   {res['summary_path']}")
    print(f"Evidence bundle:  {res['evidence_path']}")
    return 0


def _cmd_sim(args: argparse.Namespace) -> int:
    preset = DEFAULT_REGISTRY.get(args.preset)
    model = DepletingPoolDrawModel()
    exact = model.solve_exact(preset, region_tier=args.region, discount=args.discount)
    payload = {
        "preset": preset.key,
        "region": args.region,
        "discount": args.discount,
        "total_cost": sum(exact.spin_costs),
        "items": [
            {
                "name": item.name,
                "weight": item.weight,
                "expected_spin": round(exact.expected_spin_per_item[i], 4),
                "expected_cost": round(exact.expected_cost_per_item[i], 2),
            }
            for i, item in enumerate(preset.items)
        ],
    }
    if args.trials > 0:
        mc = model.simulate(preset, trials=args.trials, region_tier=args.region, discount=args.discount)
        payload["monte_carlo"] = {
            "trials": args.trials,
            "mean_total_cost": mc.get("mean_total_cost"),
        }

    reports_dir = Path(args.reports_dir)
    reports_dir.mkdir(parents=True, exist_ok=True)
    out_path = reports_dir / "sim_summary.json"
    out_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(json.dumps(payload, indent=2))
    return 0


def _cmd_drift(args: argparse.Namespace) -> int:
    store = ObservationStore()
    parts = [int(x) for x in args.spins.split("-")]
    spin_window = (parts[0], parts[-1])
    report = analyze_drift(store, preset_key=args.preset, target_tier=args.target, spin_window=spin_window)
    reports_dir = Path(args.reports_dir)
    reports_dir.mkdir(parents=True, exist_ok=True)
    out_path = reports_dir / "drift_report.json"
    out_path.write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
    print(json.dumps(report, indent=2, default=str))
    return 0


def _cmd_all(args: argparse.Namespace) -> int:
    reports_dir = Path(args.reports_dir)
    rea_res = run_rea_inspection(Path(args.target_dir), reports_dir=reports_dir)
    _cmd_sim(args)
    _cmd_drift(args)
    print("\n=== Summary: Verified Findings vs. Unknowns ===")
    print(f"- APKs scanned: {rea_res['inventory']['apk_count']}, .so slices: {rea_res['inventory']['so_count']}")
    print(f"- Exact DP + Drift reports written to: {reports_dir}")
    print("- Server-authoritative unknowns:")
    for u in rea_res["inventory"]["server_authoritative_unknowns"]:
        print(f"  * {u}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="gacha-native-lab: CLI-First Gacha & Native Engine Lab")
    sub = parser.add_subparsers(dest="command", required=True)

    p_pull = sub.add_parser("pull", help="Offline ADB APK pull & SHA-256 manifest")
    p_pull.add_argument("--pkg", required=True, help="Android package name")
    p_pull.add_argument("--out-dir", default="data/apks", help="Output directory")
    p_pull.set_defaults(func=_cmd_pull)

    p_rea = sub.add_parser("inspect-rea", help="Run REA static inspection on APKs/.so slices")
    p_rea.add_argument("--target-dir", default="data/apks", help="Directory containing hashed APKs/.so")
    p_rea.add_argument("--reports-dir", default="reports", help="Reports output directory")
    p_rea.set_defaults(func=_cmd_inspect_rea)

    p_sim = sub.add_parser("sim", help="Run exact depleting-pool DP & optional Monte Carlo")
    p_sim.add_argument("--preset", default="codm_standard_legendary", help="Draw preset key")
    p_sim.add_argument("--region", default="10_cp", help="Regional cost tier")
    p_sim.add_argument("--discount", default="none", help="Discount modifier")
    p_sim.add_argument("--trials", type=int, default=0, help="Optional Monte Carlo trials (0 = exact only)")
    p_sim.add_argument("--reports-dir", default="reports", help="Reports output directory")
    p_sim.set_defaults(func=_cmd_sim)

    p_drift = sub.add_parser("drift", help="Run observational drift audit")
    p_drift.add_argument("--preset", default="codm_standard_legendary", help="Baseline preset key")
    p_drift.add_argument("--target", default="epic_plus", help="Target reward tier")
    p_drift.add_argument("--spins", default="1-3", help="Spin range (e.g. 1-3)")
    p_drift.add_argument("--reports-dir", default="reports", help="Reports output directory")
    p_drift.set_defaults(func=_cmd_drift)

    p_all = sub.add_parser("all", help="Run static inspection, exact sim, and drift audit")
    p_all.add_argument("--target-dir", default="data/apks", help="Directory containing hashed APKs/.so")
    p_all.add_argument("--preset", default="codm_standard_legendary", help="Draw preset key")
    p_all.add_argument("--region", default="10_cp", help="Regional cost tier")
    p_all.add_argument("--discount", default="none", help="Discount modifier")
    p_all.add_argument("--trials", type=int, default=0, help="Optional Monte Carlo trials")
    p_all.add_argument("--target", default="epic_plus", help="Target reward tier")
    p_all.add_argument("--spins", default="1-3", help="Spin range")
    p_all.add_argument("--reports-dir", default="reports", help="Reports output directory")
    p_all.set_defaults(func=_cmd_all)

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
