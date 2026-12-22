# System Architecture & AI-Agent Extension Guide

## 1. Design Principles

1. **100% Local-First & Offline:** Zero live game-server traffic, zero real-currency automation, zero third-party CDN or runtime package dependencies.
2. **Exact-First Math, Monte Carlo for Stateful Pools:** Use exact $2^N$ bitmask DP (`core/exact_solver.py`) wherever $N \le 16$ so stop-loss curves and drift baselines have zero Monte Carlo noise. Reserve `ProcessPoolExecutor` Monte Carlo (`core/monte_carlo.py`) for large/stateful pools (Series Armory duplicate conversion, Mythic Upgrade Card crates) and cross-verification.
3. **Clean Plugin Contracts:** All extensible components inherit from explicit ABCs in [`core/contracts.py`](./core/contracts.py) so downstream developers and AI coding agents can add draw engines, hypothesis tests, and game presets without breaking existing modules or tests.

---

## 2. Repository Layout

```text
CODm/
├── README.md                  # Quick start, CLI commands, and math foundations
├── ARCHITECTURE.md            # System design, schemas, and plugin contracts
├── full.md                    # Master overview, initial roadmap, and optimal improvements
├── requirements.txt           # Zero-dependency stdlib primary; optional numpy/scipy
├── run_lab.py                 # Unified CLI entrypoint
├── core/
│   ├── __init__.py            # Package exports
│   ├── contracts.py           # BaseDrawModel, BaseHypothesisTest, PresetRegistry, dataclasses
│   ├── presets.py             # 6 verified draw archetypes, regional ladders, discounts
│   ├── exact_solver.py        # Exact bitmask DP, Bellman next-spin advisor, 1D Markov armory, Faded Wheel bans
│   ├── monte_carlo.py         # Multi-process ProcessPoolExecutor engine + Mythic Card crate simulator
│   ├── optimizer.py           # Grid-search stop-loss, coupon, quantiles, and EV-cliff generator
│   ├── drift_analyzer.py      # SQLite/JSON/CSV store + Binomial / Wilson CI / Z-score / BH-FDR engine
│   └── schema_ingestor.py     # Offline JSON / CSV / plain-text `?` panel parser
├── web/
│   ├── server.py              # Stdlib ThreadingHTTPServer + JSON REST API (http://127.0.0.1:8765)
│   └── index.html             # Single-file dark-mode dashboard (embedded CSS/JS/Canvas)
├── data/
│   ├── sample_pull_logs.json  # 40 realistic tagged zero-CP observations (auto-seeded)
│   └── observations.db        # Auto-initialized SQLite telemetry store (gitignored)
├── docs/
│   └── Gacha_Logic_Depleting_Pool_Probability_Lab_Specification.pdf
└── tests/
    └── test_engine.py         # Automated unit & <0.15% MC convergence verification
```

---

## 3. Core Plugin Contracts (`core/contracts.py`)

### 3.1 `BaseDrawModel`

```python
class BaseDrawModel(ABC):
    @abstractmethod
    def solve_exact(
        self,
        preset: DrawPreset,
        region_tier: Optional[str] = None,
        discount: str = "none",
    ) -> ExactSolveResult: ...

    @abstractmethod
    def simulate(
        self,
        preset: DrawPreset,
        trials: int = 100_000,
        region_tier: Optional[str] = None,
        discount: str = "none",
        seed: Optional[int] = None,
    ) -> Dict[str, Any]: ...
```

- **Reference implementation:** `DepletingPoolDrawModel` in `core/monte_carlo.py`.
- **How to extend:** Subclass `BaseDrawModel` to model soft-pity ramp curves, dual-banner 50/50 guarantees, or cross-draw token shops.

### 3.2 `BaseHypothesisTest`

```python
class BaseHypothesisTest(ABC):
    @property
    @abstractmethod
    def name(self) -> str: ...

    @abstractmethod
    def evaluate(
        self,
        hits: int,
        trials: int,
        expected_rate: float,
        segment_key: str = "overall",
        segment_value: str = "all",
        alpha: float = 0.05,
    ) -> HypothesisTestResult: ...
```

- **Reference implementation:** `BinomialDriftTest` in `core/drift_analyzer.py`.
- **How to extend:** Subclass `BaseHypothesisTest` to plug in Bayesian Beta-Binomial posterior credible intervals, Sequential Probability Ratio Tests (SPRT), or Chi-Squared goodness-of-fit tests across all 10 item tiers simultaneously.

### 3.3 `PresetRegistry`

```python
registry = PresetRegistry()
registry.register(my_custom_preset)
preset = registry.get("codm_standard_legendary")
```

- **Reference instance:** `DEFAULT_REGISTRY` in `core/presets.py`.
- **How to extend:** Use `core/schema_ingestor.py` to ingest offline JSON, CSV, or `?` text exports and register them dynamically into `DEFAULT_REGISTRY`.

---

## 4. SQLite Telemetry Schema (`data/observations.db`)

Auto-created by `ObservationStore` in `core/drift_analyzer.py` and seeded from `data/sample_pull_logs.json` when empty:

| Column | Type | Description |
|---|---|---|
| `id` | `INTEGER PRIMARY KEY AUTOINCREMENT` | Unique observation ID |
| `draw_name` | `TEXT NOT NULL` | Specific banner/draw title (e.g., `Krig 6 Ice Drake Redux`) |
| `draw_type` | `TEXT NOT NULL` | Preset key (`codm_mythic_weapon`, `codm_standard_legendary`, etc.) |
| `region_tier` | `TEXT NOT NULL` | Regional cost tier (`10_cp`, `20_cp`, `30_cp`, `global_diamonds`) |
| `spin_number` | `INTEGER NOT NULL` | 1-indexed spin number on which the reward occurred |
| `won_tier` | `TEXT NOT NULL` | Canonical reward tier (`main_weapon`, `operator`, `secondary_epic`, `parachute`, etc.) |
| `cp_spent` | `REAL NOT NULL` | Currency spent on that spin (`0` or `1` for zero-CP / 1 CP voucher logs) |
| `coupon_used` | `TEXT NOT NULL` | Discount or voucher identifier (`1cp_spin1`, `free_milestone_ticket`, `none`) |
| `time_window` | `TEXT NOT NULL` | Time bucket (`00_00_utc_reset`, `morning`, `afternoon`, `night`) |
| `session_state` | `TEXT NOT NULL` | Session tag (`fresh_login`, `post_loss`, `dormant_return`, `normal`) |
| `source` | `TEXT NOT NULL` | Provenance (`zero_cp_voucher`, `public_log`, `web_dashboard`) |
| `notes` | `TEXT NOT NULL` | Free-form verification note |
| `created_at` | `TEXT NOT NULL` | UTC ISO-8601 timestamp |

---

## 5. Local HTTP JSON API (`web/server.py`)

Served at `http://127.0.0.1:8765`:

- `GET /` — Serves `web/index.html`
- `GET /api/health` — Engine readiness, preset count, and SQLite observation count
- `GET /api/presets` — Full preset catalog, regional ladders, discount modifiers, and target tiers
- `POST /api/exact` — Exact analytical DP solution for a built-in preset or custom `items` + `spin_costs`
- `POST /api/simulate` — Multi-process Monte Carlo simulation for preset or custom pool
- `POST /api/optimize` — Stop-loss spin curve (`mode: "curve"`) or cross-preset budget grid sweep
- `POST /api/next-spin` — State-dependent Bellman next-spin advisor given `drawn_indices`
- `POST /api/mythic-cards` — Mythic Upgrade Card crate EV simulation
- `GET /api/drift` — Overall & sliced (`time_window`, `session_state`) statistical drift report with BH-FDR
- `GET /api/observations` & `POST /api/observations` — Query, insert single log, or batch import JSON/CSV
- `POST /api/ingest` — Parse offline `?` odds text/CSV/JSON into a validated preset

---

## 6. Verification Gate

Every code change must satisfy:

```bash
python -m unittest discover -s tests -v
```

Specifically, `TestExactSolverAndMonteCarloConvergence.test_monte_carlo_converges_within_0_15_percent_of_exact` asserts that multi-process Monte Carlo spin probabilities stay within `< 0.15%` (`0.0015`) of exact bitmask DP ground truth.
