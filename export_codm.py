"""Optional read-only device export for offline inventory. No install or launch."""
import argparse
import hashlib
import json
import re
import subprocess
import zipfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath


def adb(*args):
    proc = subprocess.run(["adb", *args], capture_output=True, text=True,
                          errors="replace", timeout=3600)
    if proc.returncode:
        raise RuntimeError((proc.stderr or proc.stdout).strip() or "ADB failed")
    return proc.stdout.strip()


def inventory(path):
    with zipfile.ZipFile(path) as apk:
        names = apk.namelist()
        if "AndroidManifest.xml" not in names or apk.testzip() is not None:
            raise ValueError(f"Invalid APK: {path.name}")
        libs = [n for n in names if n.startswith("lib/") and n.endswith(".so")]
        return {"library_count": len(libs), "libraries": libs,
                "candidate_names": [n for n in names if re.search(
                    r"draw|lottery|probabil|coupon|gacha|reward", n, re.I)]}


def export(pkg, root, archive=False):
    if not re.fullmatch(r"[A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)+", pkg):
        raise ValueError("Invalid package name")
    devices = [line.split() for line in adb("devices").splitlines()[1:] if line.strip()]
    if len(devices) != 1 or devices[0][1:2] != ["device"]:
        raise RuntimeError("Connect exactly one authorized developer device")
    serial = devices[0][0]

    def run(*args):
        return adb("-s", serial, *args)

    paths = run("shell", "pm", "path", pkg)
    apks = [s[8:] for s in paths.splitlines() if s.startswith("package:")]
    names = [PurePosixPath(p).name for p in apks]
    if ("base.apk" not in names or len(set(names)) != len(names)
            or any(not re.fullmatch(r"[\w.-]+\.apk", n) for n in names)):
        raise ValueError("Missing base APK or ambiguous split list")
    folder = root / (pkg + "-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ"))
    folder.mkdir(parents=True)
    print("Export directory", folder)
    files = {}
    errors = []

    def copy(remote, relative):
        dest = folder / relative
        dest.parent.mkdir(parents=True, exist_ok=True)
        size = int(run("shell", "stat", "-c", "%s", remote))
        run("pull", remote, str(dest))
        if not size or dest.stat().st_size != size:
            raise ValueError(f"Incomplete transfer: {relative}")
        with dest.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        entry = {"bytes": size, "sha256": digest}
        if relative.endswith(".apk"):
            entry.update(inventory(dest))
        files[relative] = entry

    for remote, name in zip(apks, names):
        copy(remote, "apks/" + name)
    obb = "Android/obb/" + pkg
    try:
        listing = run("shell", "ls", "-1", "/sdcard/" + obb)
    except RuntimeError as exc:
        errors.append(str(exc))
        listing = ""
    for name in listing.splitlines():
        if not re.fullmatch(r"[\w.-]+\.obb", name):
            errors.append("Skipped unexpected OBB directory entry")
            continue
        try:
            copy("/sdcard/" + obb + "/" + name, obb + "/" + name)
        except (RuntimeError, ValueError) as exc:
            errors.append(str(exc))
    if paths != run("shell", "pm", "path", pkg):
        raise RuntimeError("Package paths changed during export. Retry in a fresh folder.")
    manifest = {"package": pkg, "apk_count": len(apks), "files": files,
                "obb_issues": errors, "obb_count": len(files) - len(apks),
                "total_bytes": sum(f["bytes"] for f in files.values()),
                "embedded_library_entries": sum(f.get("library_count", 0) for f in files.values()),
                "scope": "Installed splits and readable shared OBB files only"}
    (folder / "inventory.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    if archive:
        with zipfile.ZipFile(folder / "offline.zip", "x", allowZip64=True) as bundle:
            for name in [*files, "inventory.json"]:
                bundle.write(folder / name, name)
    print("APKs", len(apks), "OBBs", manifest["obb_count"], "bytes", manifest["total_bytes"])
    for issue in errors:
        print("OBB warning", issue)
    return manifest


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pkg", required=True)
    parser.add_argument("--zip", action="store_true", help="Also save a ZIP64 research archive")
    args = parser.parse_args()
    try:
        result = export(args.pkg, Path("exports"), args.zip)
    except (OSError, ValueError, RuntimeError, subprocess.TimeoutExpired, zipfile.BadZipFile) as exc:
        parser.exit(1, f"Export stopped: {exc}\n")
    if result["obb_issues"]:
        parser.exit(2, "Partial export. Review inventory.json for OBB access issues.\n")
