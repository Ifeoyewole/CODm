# gacha-native-lab — System Architecture & Plugin Hooks

## 1. Design Principles
1. **CLI-First & Local-First:** Zero web UI bloat, zero live process hooking, zero TLS/pinning bypass, zero live-server traffic.
2. **Evidence Discipline:** REA evidence bundles (`reports/rea_evidence/`) are the source of truth for static APK/ELF findings. Stripped symbols, packed/encrypted metadata, and server-authoritative RNG unknowns are recorded explicitly.
3. **Exact-First Math:** `core/solver.py` (exact $2^N$ bitmask DP) is the default fast path, with optional `ProcessPoolExecutor` Monte Carlo (`core/monte_carlo.py`) and observational drift verification (`core/drift.py`).

## 2. Repository Layout
```text
CODm/
├── ingest/
│   └── adb_pull.py          # Offline ADB APK pull + sha256sums.txt integrity
├── analysis/
│   └── rea_inspect.py       # REA static inspection adapter -> reports/
├── core/
│   ├── solver.py            # Exact depleting-pool DP & Markov armory solver
│   ├── monte_carlo.py       # Parallel ProcessPoolExecutor Monte Carlo engine
│   ├── drift.py             # SQLite/JSON observational drift & Binomial/Wilson/Z
│   ├── presets.py           # Verified draw archetypes & regional ladders
│   └── contracts.py         # BaseDrawModel, BaseHypothesisTest, PresetRegistry
├── data/
│   └── pull_logs.json       # Observational pull logs
├── reports/
│   ├── rea_evidence/        # Raw REA evidence bundles
│   ├── native_inventory.json
│   └── native_summary.md
├── tests/
│   └── test_lab.py          # Automated CLI, ingest, REA, and math verification
└── run_lab.py               # Unified CLI: pull, inspect-rea, sim, drift, all
```

## 3. Plugin Hooks for Downstream Agents
- **Swap/Upgrade REA Providers:** Subclass `BaseReaProvider` in `analysis/rea_inspect.py` to plug in Ghidra, JADX, or rizin backends without changing `run_rea_inspection()`.
- **Diff Evidence Bundles:** Compare `reports/rea_evidence/rea_bundle.json` across APK versions to track new ABI slices, localization keys, or stripped symbol changes.
- **Vectorize Monte Carlo Runs:** Subclass `BaseDrawModel` in `core/contracts.py` to plug in NumPy-vectorized samplers while keeping `solve_depleting_pool_exact` as the exact oracle.
