# Gacha Logic & Depleting-Pool Probability Lab (`Ifeoyewole/CODm`)

> **100% Local-First, Offline Statistical Modeling, Multi-Process Monte Carlo Simulation, and Observational Drift Verification Suite for CODM & Free Fire Draw Systems.**
>
> Operates strictly on published drop-weight tables, regional currency ladders, and zero-cost observational logs — requiring **zero real in-game currency** and **zero interaction with live production game servers**.

For the complete project overview, phased roadmap, and engineering analysis of optimal paths beyond the baseline specification, see **[`full.md`](./full.md)**.
For plugin contracts and AI-agent extension points, see **[`ARCHITECTURE.md`](./ARCHITECTURE.md)**.

---

## Quick Start (Zero External Dependencies)

Requires **Python 3.10+** (tested on Python 3.12) using only the Python standard library.

```bash
# 1. Clone the repository
git clone https://github.com/Ifeoyewole/CODm.git
cd CODm

# 2. Verify all unit tests & exact-vs-Monte-Carlo convergence (< 0.15%)
python -m unittest discover -s tests -v

# 3. Launch the Local Web Control Center at http://127.0.0.1:8765
python run_lab.py serve
```

---

## Unified CLI Commands (`run_lab.py`)

| Command | Purpose |
|---|---|
| `python run_lab.py presets` | List all 6 built-in draw archetypes and regional CP/Diamond ladders |
| `python run_lab.py exact --preset codm_standard_legendary --region 10_cp` | Exact deterministic bitmask DP spin-by-spin & cumulative odds |
| `python run_lab.py simulate --preset codm_mythic_weapon --trials 100000` | Multi-core `ProcessPoolExecutor` Monte Carlo stress test vs. exact DP |
| `python run_lab.py optimize --preset codm_standard_legendary --target epic_plus --discount 1cp_spin1` | Spin-by-spin stop-loss curve, EV Efficiency Index, and EV Cliff Spin |
| `python run_lab.py optimize --budget 500 --target epic_plus` | Cross-preset grid sweep filtered by currency budget |
| `python run_lab.py armory --region 10_cp --pity 75` | CODM Series Armory exact 1D Markov chain + Monte Carlo duplicate-rebate model |
| `python run_lab.py mythic-cards --region 10_cp --level level_5_max` | Mythic Upgrade Card crate EV simulator (Levels 1–5) |
| `python run_lab.py faded-bans --early-cap 3` | Exhaustive Free Fire Faded Wheel 2-item ban optimizer (`C(9, 2) = 36` pairs) |
| `python run_lab.py drift --target epic_plus --spins 1-3` | Observational drift audit (Binomial p-value, Wilson 95% CI, Z-score, BH-FDR) |
| `python run_lab.py ingest --file odds_table.txt` | Parse offline JSON / CSV / plain-text `?` odds panel into a validated preset |
| `python run_lab.py serve --port 8765` | Start the local dark-mode web dashboard (`http://127.0.0.1:8765`) |

---

## Mathematical Foundations

At step $k \in \{1, \dots, N\}$, given the remaining item set $R_k$, the conditional draw probability without replacement is:

$$P_k(i) = \frac{w_i}{\sum_{j \in R_k} w_j}$$

- **Exact Analytical Solver (`core/exact_solver.py`):** Evaluates all $2^N$ subset states (1,024 states for a 10-item CODM draw) in ~2 ms with zero sampling variance, computing both single-item and exact combined-tier first-hit PMFs.
- **Multi-Process Monte Carlo (`core/monte_carlo.py`):** Scales across CPU cores via `ProcessPoolExecutor` for 100k+ trial stress tests, Series Armory pity/rebate mechanics, and Mythic Upgrade Card crates.
- **Observational Drift Verification (`core/drift_analyzer.py`):** Compares zero-CP voucher and public pull logs against exact analytical baselines using exact two-tailed Binomial $p$-values, Wilson Score 95% confidence intervals, Lift Z-scores, and Benjamini–Hochberg FDR correction across `time_window` and `session_state` slices.

---

## Built-In Presets

1. **CODM Standard Legendary** — 10 CP (`4,550`), 20 CP (`7,965`), 30 CP (`11,830`)
2. **CODM Reactive Legendary** — 10 CP (`4,950`), 20 CP (`8,665`), 30 CP (`12,630`)
3. **CODM Mythic Weapon Drop** — 10 CP (`5,810`), 20 CP (`10,185`), 30 CP (`14,730`) + Mythic Upgrade Card crate simulator
4. **CODM Mythic Character Drop** — 10 CP, 20 CP (`7,220` computed from exact steps), 30 CP
5. **CODM Series Armory Pool** — Pity-capped multi-legendary pool (selectable target rate-up, milestone tickets, duplicate rebates, 75-pull hard pity)
6. **Free Fire Faded Wheel** — 10-slot pool with 2 pre-spin filler bans (8 active tiles: `9 -> 19 -> 39 -> 69 -> 99 -> 199 -> 399 -> 599`, total `1,432 Diamonds`)

---

## Downstream AI Upgrade Hooks

- Implement `BaseDrawModel` in `core/contracts.py` to plug in custom soft-pity / banner mechanics.
- Implement `BaseHypothesisTest` in `core/contracts.py` to plug in Bayesian Beta-Binomial or sequential SPRT drift detectors.
- Register custom games or regional ladders via `PresetRegistry` in `core/presets.py` or `core/schema_ingestor.py`.
