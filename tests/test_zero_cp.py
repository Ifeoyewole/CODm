import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from export_codm import export
from zero_cp import cumulative, experiment


class OfflineTests(unittest.TestCase):
    def test_exact(self):
        self.assertEqual(cumulative([1, 3], 0), [0.25, 1.0])
        for i, p in enumerate(cumulative([1, 1, 1], 1), 1):
            self.assertAlmostEqual(p, i / 3)

    def test_control(self):
        a = experiment(rounds=5, per_hour=100)
        self.assertEqual(a, experiment(rounds=5, per_hour=100))
        self.assertEqual(a["cp_spent"], 0)
        self.assertAlmostEqual(a["probability_by_spin"][1], 0.0008)
        self.assertEqual(a["probability_by_spin"][10], 1)

    @patch("export_codm.adb", return_value="List of devices attached\na unauthorized")
    def test_no_authorized_device(self, mock):
        with self.assertRaises(RuntimeError):
            export("example.game", Path("unused"))
        mock.assert_called_once_with("devices")

    def test_fake_export(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            apk = root / "fixture.apk"
            with zipfile.ZipFile(apk, "w") as z:
                z.writestr("AndroidManifest.xml", "fixture")
                z.writestr("lib/arm64-v8a/libfixture.so", "fixture")

            def fake(*args):
                if args == ("devices",):
                    return "List of devices attached\na device"
                self.assertEqual(args[:2], ("-s", "a"))
                if args[2:4] == ("shell", "pm"):
                    return "package:/demo/base.apk\npackage:/demo/split.apk"
                if args[2:4] == ("shell", "ls"):
                    if denied:
                        raise RuntimeError("permission denied")
                    return "main.1.example.game.obb"
                if args[2:4] == ("shell", "stat"):
                    return str(3 if args[-1].endswith(".obb") else apk.stat().st_size)
                self.assertEqual(args[2], "pull")
                Path(args[-1]).write_bytes(b"obb" if args[-2].endswith(".obb") else apk.read_bytes())
                return ""

            for denied in (False, True):
                dest = root / str(denied)
                with patch("export_codm.adb", side_effect=fake):
                    report = export("example.game", dest, True)
                self.assertEqual(report["apk_count"], 2)
                self.assertEqual(report["embedded_library_entries"], 2)
                self.assertEqual(bool(report["obb_issues"]), denied)
                self.assertEqual(report["obb_count"], int(not denied))
                with zipfile.ZipFile(next(dest.glob("*/offline.zip"))) as archive:
                    self.assertIsNone(archive.testzip())
                    self.assertIn("inventory.json", archive.namelist())
