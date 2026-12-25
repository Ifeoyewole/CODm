"""Offline ADB APK pull and SHA-256 integrity verification.

Queries `adb shell pm path <pkg>`, pulls base + split APKs, records OBB/data
paths without touching live sessions, and writes `sha256sums.txt` before any
unpacking or static analysis. Fails loudly if `adb` is missing, disconnected,
or unauthorized.
"""

from __future__ import annotations

import argparse
import hashlib
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Optional


class AdbError(RuntimeError):
    """Raised when ADB is missing, disconnected, unauthorized, or fails."""


def _run_adb(args: List[str], adb_bin: str = "adb") -> str:
    try:
        proc = subprocess.run(
            [adb_bin, *args],
            capture_output=True,
            text=True,
            check=False,
        )
    except FileNotFoundError as exc:
        raise AdbError(f"`adb` binary not found: {adb_bin}") from exc
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        raise AdbError(f"adb {' '.join(args)} failed (exit {proc.returncode}): {detail}")
    return proc.stdout


def check_adb_ready(adb_bin: Optional[str] = None) -> str:
    """Verify `adb` is installed and a single authorized device is connected."""
    resolved = adb_bin or shutil.which("adb")
    if not resolved:
        raise AdbError("`adb` binary not found in PATH. Install Android Platform Tools.")

    devices_out = _run_adb(["devices"], adb_bin=resolved)
    lines = [ln.strip() for ln in devices_out.splitlines()[1:] if ln.strip()]
    if not lines:
        raise AdbError("No ADB devices connected. Connect a device and enable USB debugging.")

    authorized = []
    for ln in lines:
        parts = ln.split()
        if len(parts) >= 2:
            serial, state = parts[0], parts[1]
            if state == "unauthorized":
                raise AdbError(f"ADB device {serial} is unauthorized. Accept the RSA prompt on device.")
            if state == "offline":
                raise AdbError(f"ADB device {serial} is offline.")
            if state == "device":
                authorized.append(serial)

    if not authorized:
        raise AdbError(f"No authorized ADB device found. Raw output: {devices_out.strip()}")
    return resolved


def compute_sha256(file_path: Path) -> str:
    """Compute SHA-256 hex digest of a file."""
    h = hashlib.sha256()
    with file_path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def write_sha256sums(files: List[Path], out_file: Path) -> Path:
    """Write `sha256sums.txt` for all pulled APK artifacts."""
    lines = [f"{compute_sha256(p)}  {p.name}" for p in sorted(files)]
    out_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out_file


def pull_apk(pkg: str, out_dir: Path, adb_bin: Optional[str] = None) -> Dict[str, object]:
    """Pull base + split APKs for `pkg` into `out_dir` and write `sha256sums.txt`."""
    resolved_adb = check_adb_ready(adb_bin=adb_bin)
    out_dir.mkdir(parents=True, exist_ok=True)

    pm_out = _run_adb(["shell", "pm", "path", pkg], adb_bin=resolved_adb)
    remote_paths = [
        ln.removeprefix("package:").strip()
        for ln in pm_out.splitlines()
        if ln.strip().startswith("package:")
    ]
    if not remote_paths:
        raise AdbError(f"Package `{pkg}` not found on device (pm path returned empty).")

    pulled_files: List[Path] = []
    for remote in remote_paths:
        local_name = Path(remote).name
        local_path = out_dir / local_name
        _run_adb(["pull", remote, str(local_path)], adb_bin=resolved_adb)
        pulled_files.append(local_path)

    # Note OBB path without touching live sessions
    obb_notes: List[str] = []
    try:
        obb_out = _run_adb(["shell", "ls", f"/sdcard/Android/obb/{pkg}"], adb_bin=resolved_adb)
        obb_notes = [ln.strip() for ln in obb_out.splitlines() if ln.strip()]
    except AdbError:
        obb_notes = []

    sums_path = write_sha256sums(pulled_files, out_dir / "sha256sums.txt")
    return {
        "package": pkg,
        "out_dir": str(out_dir),
        "pulled_apks": [str(p) for p in pulled_files],
        "obb_paths": obb_notes,
        "sha256sums": str(sums_path),
    }


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Offline ADB APK pull & SHA-256 integrity tool.")
    parser.add_argument("--pkg", required=True, help="Android package name (e.g. com.activision.callofduty.shooter)")
    parser.add_argument("--out-dir", required=True, help="Destination directory for pulled APKs and sha256sums.txt")
    args = parser.parse_args(argv)

    try:
        result = pull_apk(args.pkg, Path(args.out_dir))
    except AdbError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    print(f"Pulled {len(result['pulled_apks'])} APK(s) for {result['package']} -> {result['out_dir']}")
    print(f"SHA-256 manifest: {result['sha256sums']}")
    if result["obb_paths"]:
        print(f"Noted OBB files: {', '.join(result['obb_paths'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
