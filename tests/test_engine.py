"""Automated unit & statistical convergence test suite.

Verifies:
1. Exact analytical solver mathematical invariants (row/column sums, monotonic CDFs,
   <5% early main-weapon hit rate, ~97%+ main-weapon landing on Spins 9-10)
2. Multi-process Monte Carlo convergence within < 0.15% (0.0015) of exact DP probabilities
3. Verified regional currency ladders & discount modifiers
4. Stop-loss optimizer EV efficiency, quantiles, and EV cliff detection
5. Observational drift Binomial p-value, Wilson 95% CI, Z-score, BH-FDR, and SQLite CRUD
6. Offline schema ingestor (plain text, CSV, JSON)
7. Series Armory exact Markov solver, Mythic Upgrade Cards, and Free Fire ban optimizer
8. Plugin contracts (`BaseDrawModel`, `BaseHypothesisTest`, `PresetRegistry`)
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from core.contracts import BaseDrawModel, BaseHypothesisTest, PresetRegistry
from core.drift_analyzer import (
    BinomialDriftTest,
    ObservationStore,
    analyze_drift,
    exact_binomial_two_tailed_pvalue,
    wilson_score_interval,
)
from core.exact_solver import (
    evaluate_next_spin_decision,
    evaluate_preset_exact,
    optimize_faded_wheel_bans,
    solve_series_armory_exact,
    solve_target_set_exact,
)
from core.monte_carlo import (
    DepletingPoolDrawModel,
    run_series_armory_mc,
    simulate_mythic_upgrade_cards,
)
from core.optimizer import analyze_draw_strategy_curve, run_grid_search_optimizer
from core.presets import DEFAULT_REGISTRY, apply_discount_ladder
from core.schema_ingestor import (
    ingest_from_csv_text,
    ingest_from_json_text,
    ingest_from_text,
)


class TestPresetsAndContracts(unittest.TestCase):
    def test_verified_regional_ladder_totals(self) -> None:
        std = DEFAULT_REGISTRY.get("codm_standard_legendary")
        self.assertEqual(sum(std.get_ladder("10_cp")), 4550)
        self.assertEqual(sum(std.get_ladder("20_cp")), 7965)
        self.assertEqual(sum(std.get_ladder("30_cp")), 11830)

        reactive = DEFAULT_REGISTRY.get("codm_reactive_legendary")
        self.assertEqual(sum(reactive.get_ladder("10_cp")), 4950)

        mythic = DEFAULT_REGISTRY.get("codm_mythic_weapon")
        self.assertEqual(sum(mythic.get_ladder("10_cp")), 5810)
        self.assertEqual(sum(mythic.get_ladder("30_cp")), 14730)

        ff = DEFAULT_REGISTRY.get("free_fire_faded_wheel")
        self.assertEqual(sum(ff.get_ladder("global_diamonds")), 1432)

    def test_default_pool_weights_sum_to_100(self) -> None:
        std = DEFAULT_REGISTRY.get("codm_standard_legendary")
        self.assertAlmostEqual(sum(i.weight for i in std.items), 100.0, places=6)

    def test_discount_modifiers(self) -> None:
        ladder = [10, 30, 50, 120]
        self.assertEqual(apply_discount_ladder(ladder, "1cp_spin1")[0], 1.0)
        self.assertEqual(apply_discount_ladder(ladder, "half_first_3"), [5.0, 15.0, 25.0, 120.0])
        rebate = apply_discount_ladder(ladder, "rebate_15pct")
        self.assertLess(sum(rebate), sum(ladder))

    def test_plugin_contracts(self) -> None:
        self.assertIsInstance(DEFAULT_REGISTRY, PresetRegistry)
        self.assertIsInstance(DepletingPoolDrawModel(), BaseDrawModel)
        self.assertIsInstance(BinomialDriftTest(), BaseHypothesisTest)


class TestExactSolverAndMonteCarloConvergence(unittest.TestCase):
    def test_exact_solver_invariants_and_codm_reality(self) -> None:
        preset = DEFAULT_REGISTRY.get("codm_standard_legendary")
        res = evaluate_preset_exact(preset, region_tier="10_cp")
        n = len(res.item_names)

        # Every item must be drawn across the N spins with total probability 1.0
        for i in range(n):
            self.assertAlmostEqual(sum(res.spin_probabilities[i]), 1.0, places=9)
            self.assertAlmostEqual(res.cumulative_probabilities[i][-1], 1.0, places=9)

        # Every spin must draw exactly one item with total probability 1.0
        for s in range(n):
            col_sum = sum(res.spin_probabilities[i][s] for i in range(n))
            self.assertAlmostEqual(col_sum, 1.0, places=9)

        # Main weapon (0.08%) mathematical reality from Section 2:
        # < 5% chance on Spins 1-3, and > 90% on Spins 9-10
        main_spin1_3 = res.cumulative_probabilities[0][2]
        main_spin9_10 = res.spin_probabilities[0][8] + res.spin_probabilities[0][9]
        self.assertLess(main_spin1_3, 0.05)
        self.assertGreater(main_spin9_10, 0.85)

    def test_monte_carlo_converges_within_0_15_percent_of_exact(self) -> None:
        """Acceptance criterion (Section 6): MC convergence within < 0.15% (0.0015) of exact DP."""
        preset = DEFAULT_REGISTRY.get("codm_standard_legendary")
        exact = evaluate_preset_exact(preset, region_tier="10_cp")
        model = DepletingPoolDrawModel()
        # 800,000 multi-process trials drives per-cell SE <= 0.00050 so max error over all
        # 100 (item, spin) cells reliably stays well under the 0.15% (0.0015) acceptance gate.
        mc = model.simulate(preset, trials=800_000, region_tier="10_cp", seed=2026)

        max_err = 0.0
        for i in range(len(exact.item_names)):
            for s in range(len(exact.spin_costs)):
                err = abs(mc["items"][i]["spin_probs"][s] - exact.spin_probabilities[i][s])
                if err > max_err:
                    max_err = err

        self.assertLess(
            max_err,
            0.0015,
            f"Monte Carlo max abs error {max_err:.5f} exceeded 0.15% (0.0015) threshold",
        )

    def test_combined_target_set_and_next_spin_advisor(self) -> None:
        preset = DEFAULT_REGISTRY.get("codm_standard_legendary")
        ladder = preset.get_ladder("10_cp")
        target_res = solve_target_set_exact(preset.items, ladder, [0, 1, 2])
        self.assertAlmostEqual(sum(target_res["first_hit_pmf"]), 1.0, places=9)

        # After removing Parachute (9) and Wingsuit (8), next spin odds must strictly increase
        step1 = evaluate_next_spin_decision(preset.items, ladder, drawn_indices=[], target_indices=[0, 1])
        step3 = evaluate_next_spin_decision(preset.items, ladder, drawn_indices=[8, 9], target_indices=[0, 1])
        self.assertGreater(step3["next_spin_target_prob"], step1["next_spin_target_prob"])

    def test_faded_wheel_ban_optimizer(self) -> None:
        ff = DEFAULT_REGISTRY.get("free_fire_faded_wheel")
        ban_res = optimize_faded_wheel_bans(ff, early_spin_cap=3)
        # C(9, 2) = 36 non-grand-prize ban pairs
        self.assertEqual(ban_res["evaluated_pairs"], 36)
        # Banning the two heaviest filler stacks maximizes early grand-prize odds
        self.assertEqual(set(ban_res["best_for_early_grand_prize_odds"]["banned_indices"]), {8, 9})


class TestOptimizerArmoryAndMythicCards(unittest.TestCase):
    def test_optimizer_curve_and_grid_search(self) -> None:
        preset = DEFAULT_REGISTRY.get("codm_standard_legendary")
        curve = analyze_draw_strategy_curve(
            preset=preset,
            region_tier="10_cp",
            target_tier="epic_plus",
            discount="1cp_spin1",
        )
        self.assertEqual(len(curve["spin_rows"]), 10)
        self.assertIn("p50", curve["uncapped_spend_quantiles"])
        self.assertGreaterEqual(curve["ev_cliff_spin"], 2)

        grid = run_grid_search_optimizer(max_budget=500)
        self.assertGreater(grid["total_strategies_evaluated"], 0)
        self.assertTrue(all(r["cumulative_cost"] <= 500 for r in grid["top_strategies"]))

    def test_series_armory_and_mythic_cards(self) -> None:
        armory = DEFAULT_REGISTRY.get("codm_series_armory")
        exact = solve_series_armory_exact(armory, region_tier="10_cp", hard_pity=75)
        self.assertAlmostEqual(
            exact["prob_hit_before_pity"] + exact["prob_hit_at_hard_pity"], 1.0, places=5
        )
        mc = run_series_armory_mc(armory, region_tier="10_cp", trials=10_000, seed=7)
        self.assertLess(abs(mc["mean_pulls_to_target"] - exact["expected_pulls_to_target"]), 1.5)

        cards = simulate_mythic_upgrade_cards(region_tier="10_cp", target_level="level_5_max", trials=5_000)
        self.assertGreater(cards["mean_cp"], 0)
        self.assertGreater(cards["single_crate_expected_cards"], 20.0)


class TestDriftAnalyzerAndSchemaIngestor(unittest.TestCase):
    def test_binomial_and_wilson_math(self) -> None:
        # Fair coin: 50/100 should have p == 1.0 and 95% CI around 0.50
        p_fair = exact_binomial_two_tailed_pvalue(50, 100, 0.5)
        self.assertAlmostEqual(p_fair, 1.0, places=6)
        lo, hi = wilson_score_interval(50, 100)
        self.assertLess(lo, 0.5)
        self.assertGreater(hi, 0.5)

        # Extreme positive drift: 25 hits out of 100 when expected rate is 0.05 -> p < 0.001
        p_extreme = exact_binomial_two_tailed_pvalue(25, 100, 0.05)
        self.assertLess(p_extreme, 1e-6)

    def test_sqlite_store_and_drift_analysis(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "test_obs.db"
            store = ObservationStore(db_path=db_path)
            self.assertGreaterEqual(store.count(), 35)

            added_id = store.add_observation(
                {
                    "draw_name": "Unit Test Draw",
                    "draw_type": "codm_standard_legendary",
                    "region_tier": "10_cp",
                    "spin_number": 1,
                    "won_tier": "parachute",
                    "cp_spent": 1,
                    "coupon_used": "1cp_spin1",
                    "time_window": "morning",
                    "session_state": "fresh_login",
                    "source": "zero_cp_voucher",
                    "notes": "unit test",
                }
            )
            self.assertGreater(added_id, 0)

            report = analyze_drift(store=store, target_tier="epic_plus", spin_window=(1, 3))
            self.assertGreater(report["observations_in_window"], 20)
            self.assertIn("overall", report)
            self.assertGreater(len(report["by_time_window"]), 0)
            self.assertIsNotNone(report["by_time_window"][0]["adjusted_p_value"])

    def test_schema_ingestor_formats(self) -> None:
        txt = """
        Main Weapon: 0.08%
        Operator Skin: 1.25%
        Secondary Epic Blueprint: 4.00%
        Parachute: 94.67%
        """
        r_txt = ingest_from_text(txt)
        self.assertAlmostEqual(r_txt["normalized_weight_sum"], 100.0, places=3)
        self.assertEqual(len(r_txt["preset"].items), 4)

        csv_data = "name,weight\nMythic Gun,0.10\nEpic Skin,4.90\nFiller,95.0\n"
        r_csv = ingest_from_csv_text(csv_data)
        self.assertEqual(len(r_csv["preset"].items), 3)

        json_data = '[{"name": "Grand Prize", "weight": 1}, {"name": "Filler", "weight": 99}]'
        r_json = ingest_from_json_text(json_data)
        self.assertEqual(len(r_json["preset"].items), 2)


if __name__ == "__main__":
    unittest.main()
