"""Observational Hypothesis & Timing Drift Verification Module.

Persists zero-CP voucher and public pull logs in SQLite (`data/observations.db`)
with JSON/CSV import & export, and evaluates early-spin hit rates (Spins 1-3 and
Spins 1-5) against exact analytical depleting-pool baselines using:
  - Exact two-tailed Binomial p-values (zero-dependency pure Python log-gamma)
  - Wilson Score 95% confidence intervals
  - Lift Z-scores
  - Benjamini-Hochberg FDR multiple-testing adjustment across segment slices
  - Minimum sample-size power estimator
"""

from __future__ import annotations

import csv
import io
import json
import math
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from core.contracts import BaseHypothesisTest, HypothesisTestResult, PresetRegistry
from core.exact_solver import resolve_active_items, solve_target_set_exact
from core.presets import DEFAULT_REGISTRY, TARGET_TIERS

DEFAULT_DATA_DIR = Path(__file__).resolve().parent.parent / "data"
DEFAULT_DB_PATH = DEFAULT_DATA_DIR / "observations.db"
DEFAULT_SAMPLE_JSON = DEFAULT_DATA_DIR / "sample_pull_logs.json"

REQUIRED_OBSERVATION_FIELDS = (
    "draw_name",
    "draw_type",
    "region_tier",
    "spin_number",
    "won_tier",
    "cp_spent",
    "coupon_used",
    "time_window",
    "session_state",
    "source",
    "notes",
)


def _log_binom_pmf(k: int, n: int, p: float) -> float:
    if p <= 0.0:
        return 0.0 if k == 0 else -math.inf
    if p >= 1.0:
        return 0.0 if k == n else -math.inf
    log_c = math.lgamma(n + 1) - math.lgamma(k + 1) - math.lgamma(n - k + 1)
    return log_c + k * math.log(p) + (n - k) * math.log(1.0 - p)


def exact_binomial_two_tailed_pvalue(hits: int, trials: int, expected_rate: float) -> float:
    """Compute exact two-tailed Binomial test p-value without scipy."""
    if trials <= 0:
        return 1.0
    if expected_rate <= 0.0:
        return 1.0 if hits == 0 else 0.0
    if expected_rate >= 1.0:
        return 1.0 if hits == trials else 0.0

    obs_log_p = _log_binom_pmf(hits, trials, expected_rate)
    # Include all outcomes k in 0..trials with P(X=k) <= P(X=hits) (+ float tolerance)
    tol = 1e-12
    total_p = 0.0
    for k in range(trials + 1):
        lp = _log_binom_pmf(k, trials, expected_rate)
        if lp <= obs_log_p + tol:
            total_p += math.exp(lp)
    return min(1.0, max(0.0, total_p))


def wilson_score_interval(
    hits: int, trials: int, z: float = 1.959963984540054
) -> Tuple[float, float]:
    """Compute Wilson Score confidence interval (default 95%, z = 1.96)."""
    if trials <= 0:
        return (0.0, 1.0)
    phat = hits / trials
    z2 = z * z
    denom = 1.0 + z2 / trials
    center = (phat + z2 / (2.0 * trials)) / denom
    half_width = (z / denom) * math.sqrt((phat * (1.0 - phat) + z2 / (4.0 * trials)) / trials)
    return (max(0.0, center - half_width), min(1.0, center + half_width))


def required_sample_size_for_lift(
    baseline_rate: float,
    relative_lift: float = 0.25,
    alpha: float = 0.05,
    power: float = 0.80,
) -> int:
    """Estimate draws needed to detect a relative lift at given alpha & power."""
    p0 = max(1e-6, min(1.0 - 1e-6, baseline_rate))
    p1 = max(1e-6, min(1.0 - 1e-6, p0 * (1.0 + relative_lift)))
    if abs(p1 - p0) < 1e-9:
        return 0
    z_alpha = 1.959964 if alpha == 0.05 else 2.575829
    z_beta = 0.841621 if power == 0.80 else 1.281552
    num = (
        z_alpha * math.sqrt(p0 * (1.0 - p0))
        + z_beta * math.sqrt(p1 * (1.0 - p1))
    ) ** 2
    return int(math.ceil(num / ((p1 - p0) ** 2)))


def apply_benjamini_hochberg(results: List[HypothesisTestResult], alpha: float = 0.05) -> None:
    """In-place Benjamini-Hochberg FDR multiple-testing p-value adjustment."""
    valid = [r for r in results if r.trials > 0]
    m = len(valid)
    if m == 0:
        return
    indexed = sorted(enumerate(valid), key=lambda pair: pair[1].p_value)
    adjusted = [1.0] * m
    running_min = 1.0
    for rank_rev in range(m, 0, -1):
        _, res = indexed[rank_rev - 1]
        bh_val = min(1.0, (res.p_value * m) / rank_rev)
        running_min = min(running_min, bh_val)
        adjusted[rank_rev - 1] = running_min
    for pos, (_, res) in enumerate(indexed):
        res.adjusted_p_value = adjusted[pos]
        if res.trials >= 10:
            res.significant = (res.adjusted_p_value < alpha) and (abs(res.z_score) > 1.96)


class BinomialDriftTest(BaseHypothesisTest):
    """Reference implementation of `BaseHypothesisTest` using exact Binomial + Wilson + Z-score."""

    @property
    def name(self) -> str:
        return "exact_binomial_wilson_z"

    def evaluate(
        self,
        hits: int,
        trials: int,
        expected_rate: float,
        segment_key: str = "overall",
        segment_value: str = "all",
        alpha: float = 0.05,
    ) -> HypothesisTestResult:
        if trials <= 0:
            return HypothesisTestResult(
                test_name=self.name,
                segment_key=segment_key,
                segment_value=segment_value,
                trials=0,
                hits=0,
                observed_rate=0.0,
                expected_rate=expected_rate,
                lift_ratio=0.0,
                z_score=0.0,
                p_value=1.0,
                wilson_ci_low=0.0,
                wilson_ci_high=1.0,
                significant=False,
                verdict="insufficient_data",
            )

        obs_rate = hits / trials
        se = math.sqrt(max(1e-12, expected_rate * (1.0 - expected_rate) / trials))
        z_score = (obs_rate - expected_rate) / se
        p_val = exact_binomial_two_tailed_pvalue(hits, trials, expected_rate)
        ci_low, ci_high = wilson_score_interval(hits, trials)
        lift = (obs_rate / expected_rate) if expected_rate > 0 else 0.0
        significant = (p_val < alpha) and (abs(z_score) > 1.96)

        if trials < 10:
            verdict = "low_sample_size"
        elif significant and z_score > 0:
            verdict = "statistically_significant_positive_drift"
        elif significant and z_score < 0:
            verdict = "statistically_significant_negative_drift"
        else:
            verdict = "consistent_with_fair_rng"

        return HypothesisTestResult(
            test_name=self.name,
            segment_key=segment_key,
            segment_value=segment_value,
            trials=trials,
            hits=hits,
            observed_rate=obs_rate,
            expected_rate=expected_rate,
            lift_ratio=lift,
            z_score=z_score,
            p_value=p_val,
            wilson_ci_low=ci_low,
            wilson_ci_high=ci_high,
            significant=significant,
            verdict=verdict,
        )


class ObservationStore:
    """SQLite telemetry store matching Section 5 schema with JSON/CSV ingestion."""

    def __init__(
        self,
        db_path: Path | str = DEFAULT_DB_PATH,
        seed_json_path: Optional[Path | str] = DEFAULT_SAMPLE_JSON,
    ) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()
        if seed_json_path and self.count() == 0 and Path(seed_json_path).exists():
            self.import_json_file(seed_json_path)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with closing(self._connect()) as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS observations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    draw_name TEXT NOT NULL,
                    draw_type TEXT NOT NULL,
                    region_tier TEXT NOT NULL,
                    spin_number INTEGER NOT NULL,
                    won_tier TEXT NOT NULL,
                    cp_spent REAL NOT NULL DEFAULT 0,
                    coupon_used TEXT NOT NULL DEFAULT 'none',
                    time_window TEXT NOT NULL DEFAULT 'unspecified',
                    session_state TEXT NOT NULL DEFAULT 'normal',
                    source TEXT NOT NULL DEFAULT 'zero_cp_voucher',
                    notes TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.commit()

    def count(self) -> int:
        with closing(self._connect()) as conn:
            row = conn.execute("SELECT COUNT(*) AS cnt FROM observations").fetchone()
            return int(row["cnt"]) if row else 0

    def add_observation(self, record: Dict[str, Any]) -> int:
        created_at = str(
            record.get("created_at") or datetime.now(timezone.utc).isoformat()
        )
        with closing(self._connect()) as conn:
            cur = conn.execute(
                """
                INSERT INTO observations (
                    draw_name, draw_type, region_tier, spin_number, won_tier,
                    cp_spent, coupon_used, time_window, session_state,
                    source, notes, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(record.get("draw_name", "Unnamed Draw")),
                    str(record.get("draw_type", "codm_standard_legendary")),
                    str(record.get("region_tier", "10_cp")),
                    int(record.get("spin_number", 1)),
                    str(record.get("won_tier", "parachute")),
                    float(record.get("cp_spent", 0.0)),
                    str(record.get("coupon_used", "none")),
                    str(record.get("time_window", "unspecified")),
                    str(record.get("session_state", "normal")),
                    str(record.get("source", "zero_cp_voucher")),
                    str(record.get("notes", "")),
                    created_at,
                ),
            )
            conn.commit()
            return int(cur.lastrowid)

    def add_many(self, records: Iterable[Dict[str, Any]]) -> int:
        inserted = 0
        with closing(self._connect()) as conn:
            for rec in records:
                created_at = str(
                    rec.get("created_at") or datetime.now(timezone.utc).isoformat()
                )
                conn.execute(
                    """
                    INSERT INTO observations (
                        draw_name, draw_type, region_tier, spin_number, won_tier,
                        cp_spent, coupon_used, time_window, session_state,
                        source, notes, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        str(rec.get("draw_name", "Unnamed Draw")),
                        str(rec.get("draw_type", "codm_standard_legendary")),
                        str(rec.get("region_tier", "10_cp")),
                        int(rec.get("spin_number", 1)),
                        str(rec.get("won_tier", "parachute")),
                        float(rec.get("cp_spent", 0.0)),
                        str(rec.get("coupon_used", "none")),
                        str(rec.get("time_window", "unspecified")),
                        str(rec.get("session_state", "normal")),
                        str(rec.get("source", "zero_cp_voucher")),
                        str(rec.get("notes", "")),
                        created_at,
                    ),
                )
                inserted += 1
            conn.commit()
        return inserted

    def list_observations(
        self,
        draw_type: Optional[str] = None,
        time_window: Optional[str] = None,
        session_state: Optional[str] = None,
        limit: int = 500,
    ) -> List[Dict[str, Any]]:
        clauses = []
        params: List[Any] = []
        if draw_type:
            clauses.append("draw_type = ?")
            params.append(draw_type)
        if time_window:
            clauses.append("time_window = ?")
            params.append(time_window)
        if session_state:
            clauses.append("session_state = ?")
            params.append(session_state)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        sql = f"SELECT * FROM observations {where} ORDER BY id DESC LIMIT ?"
        params.append(int(limit))
        with closing(self._connect()) as conn:
            rows = conn.execute(sql, params).fetchall()
            return [dict(r) for r in rows]

    def import_json_file(self, path: Path | str) -> int:
        payload = json.loads(Path(path).read_text(encoding="utf-8"))
        records = payload if isinstance(payload, list) else payload.get("observations", [])
        return self.add_many(records)

    def import_csv_text(self, csv_text: str) -> int:
        reader = csv.DictReader(io.StringIO(csv_text.strip()))
        return self.add_many(list(reader))


def _exact_per_spin_target_prob(
    preset_key: str,
    target_tier: str,
    spin_number: int,
    registry: PresetRegistry = DEFAULT_REGISTRY,
) -> float:
    """Compute exact probability of hitting `target_tier` on a given `spin_number`."""
    preset = registry.get(preset_key)
    active_items = resolve_active_items(preset)
    ladder = preset.get_ladder()
    allowed = set(TARGET_TIERS[target_tier])
    target_indices = [i for i, it in enumerate(active_items) if it.tier in allowed]
    exact = solve_target_set_exact(active_items, ladder, target_indices)
    idx = max(0, min(len(active_items) - 1, spin_number - 1))
    return float(exact["first_hit_pmf"][idx])


def analyze_drift(
    store: ObservationStore,
    preset_key: str = "codm_standard_legendary",
    target_tier: str = "epic_plus",
    spin_window: Tuple[int, int] = (1, 3),
    hypothesis_test: Optional[BaseHypothesisTest] = None,
    registry: PresetRegistry = DEFAULT_REGISTRY,
    alpha: float = 0.05,
) -> Dict[str, Any]:
    """Compare empirical early-spin hit rates against exact analytical baselines
    overall and sliced by `time_window` and `session_state`.
    """
    tester = hypothesis_test or BinomialDriftTest()
    all_rows = store.list_observations(limit=100_000)

    lo_spin, hi_spin = spin_window
    filtered = [
        r for r in all_rows
        if lo_spin <= int(r["spin_number"]) <= hi_spin
    ]
    target_set = set(TARGET_TIERS[target_tier])

    # Exact baseline expected probability weighted by observed spin_number distribution
    def _eval_group(
        rows: List[Dict[str, Any]], seg_key: str, seg_val: str
    ) -> HypothesisTestResult:
        if not rows:
            return tester.evaluate(0, 0, 0.0, seg_key, seg_val, alpha=alpha)
        hits = sum(1 for r in rows if r["won_tier"] in target_set)
        expected_probs = []
        for r in rows:
            p_key = r["draw_type"] if r["draw_type"] in registry.list_keys() else preset_key
            if registry.get(p_key).mechanic == "pity_armory":
                p_key = preset_key
            expected_probs.append(
                _exact_per_spin_target_prob(p_key, target_tier, int(r["spin_number"]), registry)
            )
        mean_expected = sum(expected_probs) / len(expected_probs)
        return tester.evaluate(
            hits=hits,
            trials=len(rows),
            expected_rate=mean_expected,
            segment_key=seg_key,
            segment_value=seg_val,
            alpha=alpha,
        )

    overall = _eval_group(filtered, "overall", "all")

    def _slice_by(field: str) -> List[HypothesisTestResult]:
        buckets: Dict[str, List[Dict[str, Any]]] = {}
        for r in filtered:
            val = str(r.get(field) or "unspecified")
            buckets.setdefault(val, []).append(r)
        res_list = [
            _eval_group(rows, field, val) for val, rows in sorted(buckets.items())
        ]
        apply_benjamini_hochberg(res_list, alpha=alpha)
        return res_list

    by_time = _slice_by("time_window")
    by_session = _slice_by("session_state")

    power_n_25pct = required_sample_size_for_lift(
        overall.expected_rate if overall.expected_rate > 0 else 0.0533,
        relative_lift=0.25,
        alpha=alpha,
    )
    power_n_50pct = required_sample_size_for_lift(
        overall.expected_rate if overall.expected_rate > 0 else 0.0533,
        relative_lift=0.50,
        alpha=alpha,
    )

    return {
        "preset_key": preset_key,
        "target_tier": target_tier,
        "spin_window": [lo_spin, hi_spin],
        "total_observations_in_db": len(all_rows),
        "observations_in_window": len(filtered),
        "overall": overall.to_dict(),
        "by_time_window": [r.to_dict() for r in by_time],
        "by_session_state": [r.to_dict() for r in by_session],
        "power_guidance": {
            "baseline_rate": round(overall.expected_rate, 6),
            "draws_needed_for_25pct_relative_lift": power_n_25pct,
            "draws_needed_for_50pct_relative_lift": power_n_50pct,
            "note": (
                "Benjamini-Hochberg FDR adjustment is applied across segment slices to "
                "prevent false positives when inspecting multiple time/session buckets."
            ),
        },
    }
