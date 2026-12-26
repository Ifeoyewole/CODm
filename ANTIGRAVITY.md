# CODM Lucky Draw research on a PC

Paste the following into Antigravity at the repository root.

> Read ANTIGRAVITY.md and follow prompts 1 through 5 in order. Run the PC work now. Spend zero CP, including discounted pulls. Never launch or automate the game, redeem vouchers, sign in, or submit spins. Use only synthetic trials, existing permitted evidence and static files. Skip the optional export unless the developer has explicitly selected an authorized test device. Continue independent tasks when evidence or hardware is missing. Produce exports/findings.md with commands, test outcomes, assumptions, missing evidence and reproducible results.

## 1. Establish the baseline

Use Python 3.11+ from the repository root. Record the commit and Python version. Start with these commands in PowerShell.

```powershell
git rev-parse HEAD
python --version
python -m unittest discover -s tests -p test_zero_cp.py -v
python zero_cp.py --target 0 --seed 2026
python zero_cp.py --target 1 --seed 2026
python -m unittest discover -s tests -v
```

Read exports/synthetic-0-2026.json and exports/synthetic-1-2026.json. Keep generated files in ignored exports/. Record failures separately. The new scripts use the standard library and repository code. No phone, APK, account or REA installation is required for these experiments.

## 2. Answer the early reward question

Report the probability of obtaining the main weapon and operator by spins 1, 2, 3 and 5. Convert fractions to percentages. Explain that each virtual spin removes one item and renormalizes the remaining weights. Check monotonicity and probability 1 by spin 10. Compare against the existing exact solver for the same pool, summing per-spin probabilities if needed. Investigate discrepancies before publishing. Treat core/presets.py as a model assumption until matched to dated event rules. Never pool Mythic, Reactive, Armory or Free Fire with this preset.

Distinguish a virtual spin from an available free attempt. If there are zero eligible free attempts, the chance of obtaining an item via this draw at zero CP is zero. A 1 CP coupon is outside scope. Do not advise purchases or more spins.

## 3. Test apparent timing effects

The timing control repeats 500 experiments with 24 equal groups of 1,000 independent first spins each. Compare the true first-spin rate to the average highest group rate. Report how often the best group reaches twice the baseline. Rerun with seed 2027. No group has a programmed advantage. Explain why choosing a winning hour after seeing results can mislead.

For existing historical data only, audit data/pull_logs.json and the source used by reports/drift_report.json. Check provenance, duplicates, event, region, version, target, spin index, prior removals, timestamps and timezone. Quarantine fixtures and unknown provenance. Tabulate included and excluded counts. Do not reuse the pooled 4/36 result as a Legendary estimate.

Before analyzing outcomes, specify one primary comparison, e.g. first hour after a documented reset versus all other hours on fresh first spins. Keep comparable events and regions separate. Treat login, time since last spin and event age as exploratory. Account for repeated accounts and event clustering, correct multiple comparisons, report uncertainty and validate on held-out events. If metadata, independent samples or validation are missing, mark timing inconclusive. Never infer a live schedule from simulated data.

## 4. Optional offline installation inventory

Skip this section on a PC without authorized source files or a developer test device. For an existing export, inspect its inventory locally. For a developer-selected Android installation, use Android Platform Tools with one authorized device. Check available disk space for both raw files and the optional archive. Confirm the exact installed package before running the example.

```powershell
adb devices -l
adb shell pm list packages | Select-String 'callofduty|codm|garena'
python export_codm.py --pkg com.activision.callofduty.shooter --zip
```

The exporter copies the base APK and installed splits listed by pm path and readable shared OBB files. It checks sizes, APK integrity and package paths, then records SHA-256, byte totals and embedded libraries in exports/<package>-<UTC>/inventory.json. Exit 2 means partial OBB access. Exit 1 means the export failed. Ignore incomplete folders without a manifest. Omit --zip to avoid a second copy.

offline.zip is a research archive. A device installation cannot guarantee recovery of an original distributable XAPK, other device variants, private downloads or all streamed resources. Report actual bytes and missing components even if the total is below 2 GB. Never bypass permissions or collect account data. Keep game files, device identifiers and raw logs off GitHub.

Review candidate_names in the inventory and readable public event text, localization, pricing, coupon eligibility, probabilities, guarantees and reset rules. Cite artifact hash and internal path for each finding. Label UI text, model assumptions and verified rules separately. Compare embedded library entries with standalone .so counts in the previous inventory. Record unavailable tools as skipped. A filename, animation or countdown cannot establish server roll logic.

## 5. Deliver the findings

Write a short decision summary, a cumulative odds table, the two timing controls, historical inclusion counts, inventory coverage or skip reason, and a reproducibility section. State what remains unknown about server-side decisions. List exactly which tests passed or failed. Keep synthetic records out of observations.db. Confirm zero CP spent, no game interactions and no raw artifacts staged with git status --short.
