"""Verification suite for gacha-native-lab (ingest, REA, core math, CLI)."""

from __future__ import annotations

import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from analysis.rea_inspect import BaseReaProvider, run_rea_inspection
from core.drift import ObservationStore, analyze_drift
from core.monte_carlo import DepletingPoolDrawModel
from core.presets import DEFAULT_REGISTRY
from ingest.adb_pull import AdbError, check_adb_ready, write_sha256sums
from run_lab import main as cli_main


class _MockReaProvider(BaseReaProvider):
    @property
    def name(self) -> str:
        return "mock-rea"

    def inspect_artifact(self, target_path: Path, scope: str = "summary") -> dict:
        return {
            "provider": self.name,
            "target": str(target_path),
            "scope": scope,
            "status": "ok",
            "findings": {"stripped": True},
        }


class TestGachaNativeLab(unittest.TestCase):
    def test_adb_fails_loudly_when_missing(self) -> None:
        with self.assertRaises(AdbError):
            check_adb_ready(adb_bin="__nonexistent_adb_binary__")

    def test_sha256sums_manifest(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "base.apk"
            p.write_bytes(b"apk-bytes")
            sums = write_sha256sums([p], Path(tmp) / "sha256sums.txt")
            text = sums.read_text(encoding="utf-8")
            self.assertIn("base.apk", text)
            self.assertEqual(len(text.strip().split()[0]), 64)

    def test_rea_inspection_produces_inventory_and_summary(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            apk_dir = Path(tmp) / "apks"
            apk_dir.mkdir()
            apk_path = apk_dir / "base.apk"
            with zipfile.ZipFile(apk_path, "w") as zf:
                zf.writestr("AndroidManifest.xml", "<manifest/>")
                zf.writestr("lib/arm64-v8a/libunity.so", b"\x7fELF")

            reports_dir = Path(tmp) / "reports"
            res = run_rea_inspection(apk_dir, reports_dir=reports_dir, provider=_MockReaProvider())
            self.assertTrue(Path(res["inventory_path"]).exists())
            self.assertTrue(Path(res["summary_path"]).exists())
            inv = json.loads(Path(res["inventory_path"]).read_text(encoding="utf-8"))
            self.assertEqual(inv["apk_count"], 1)
            self.assertIn("libunity.so", inv["apk_slices"][0]["abis"]["arm64-v8a"])
            self.assertTrue(len(inv["server_authoritative_unknowns"]) >= 1)

    def test_exact_solver_and_drift(self) -> None:
        preset = DEFAULT_REGISTRY.get("codm_standard_legendary")
        exact = DepletingPoolDrawModel().solve_exact(preset, region_tier="10_cp")
        self.assertAlmostEqual(sum(exact.spin_costs), 4550.0, places=2)

        store = ObservationStore()
        report = analyze_drift(store, preset_key="codm_standard_legendary", target_tier="epic_plus", spin_window=(1, 3))
        self.assertIn("overall", report)

    def test_cli_all_subcommand(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rc = cli_main(["all", "--target-dir", tmp, "--reports-dir", str(Path(tmp) / "reports")])
            self.assertEqual(rc, 0)
            self.assertTrue((Path(tmp) / "reports" / "native_inventory.json").exists())
            self.assertTrue((Path(tmp) / "reports" / "sim_summary.json").exists())
            self.assertTrue((Path(tmp) / "reports" / "drift_report.json").exists())


if __name__ == "__main__":
    unittest.main()
