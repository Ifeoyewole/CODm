"""REA-powered static APK & ELF inspection adapter.

Invokes REA in static mode (CLI `rea` or pluggable provider) against hashed
APKs and `lib/*.so` slices, stores structured evidence bundles under
`reports/rea_evidence/`, and normalizes non-sensitive findings into
`reports/native_inventory.json` and `reports/native_summary.md`.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import zipfile
from abc import ABC, abstractmethod
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional


DEFAULT_SERVER_UNKNOWNS = [
    "Server-side CSPRNG seed and per-spin roll state",
    "Server-authoritative drop-weight overrides or dynamic pity adjustments",
    "Account-level or region-level server-side A/B flags",
]


class BaseReaProvider(ABC):
    """Plugin contract for swapping/upgrading static binary inspection backends."""

    @property
    @abstractmethod
    def name(self) -> str:
        """Human-readable backend identifier (e.g. 'rea-cli', 'ghidra', 'jadx')."""

    @abstractmethod
    def inspect_artifact(self, target_path: Path, scope: str = "summary") -> Dict[str, Any]:
        """Run a scoped static query against an APK or .so slice."""


class ReaCliProvider(BaseReaProvider):
    """Default REA CLI static-mode provider."""

    def __init__(self, rea_bin: Optional[str] = None) -> None:
        self._rea_bin = rea_bin or shutil.which("rea")

    @property
    def name(self) -> str:
        return "rea-cli"

    def is_available(self) -> bool:
        return self._rea_bin is not None

    def inspect_artifact(self, target_path: Path, scope: str = "summary") -> Dict[str, Any]:
        if not self._rea_bin:
            return {
                "provider": self.name,
                "target": str(target_path),
                "scope": scope,
                "status": "unavailable",
                "reason": "`rea` CLI not found in PATH",
                "findings": {},
            }

        proc = subprocess.run(
            [self._rea_bin, "inspect", "--static", "--scope", scope, "--json", str(target_path)],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            return {
                "provider": self.name,
                "target": str(target_path),
                "scope": scope,
                "status": "error",
                "reason": (proc.stderr or proc.stdout or "").strip(),
                "findings": {},
            }

        try:
            parsed = json.loads(proc.stdout)
        except json.JSONDecodeError:
            parsed = {"raw_output": proc.stdout[:4000]}

        return {
            "provider": self.name,
            "target": str(target_path),
            "scope": scope,
            "status": "ok",
            "findings": parsed,
        }


def _scan_apk_slices(apk_path: Path) -> Dict[str, Any]:
    """Extract non-sensitive ABI, .so, and manifest/localization slice metadata from an APK."""
    abis: Dict[str, List[str]] = {"arm64-v8a": [], "armeabi-v7a": [], "other": []}
    localization_keys: List[str] = []
    has_manifest = False

    if not apk_path.exists() or not zipfile.is_zipfile(apk_path):
        return {
            "apk": str(apk_path),
            "valid_zip": False,
            "abis": abis,
            "has_manifest": False,
            "localization_files": [],
        }

    with zipfile.ZipFile(apk_path, "r") as zf:
        for name in zf.namelist():
            if name == "AndroidManifest.xml":
                has_manifest = True
            elif name.startswith("lib/arm64-v8a/") and name.endswith(".so"):
                abis["arm64-v8a"].append(Path(name).name)
            elif name.startswith("lib/armeabi-v7a/") and name.endswith(".so"):
                abis["armeabi-v7a"].append(Path(name).name)
            elif name.startswith("lib/") and name.endswith(".so"):
                abis["other"].append(name)
            elif any(k in name.lower() for k in ("draw", "gacha", "luck", "voucher", "localization", "strings")):
                if len(localization_keys) < 50:
                    localization_keys.append(name)

    return {
        "apk": str(apk_path),
        "valid_zip": True,
        "abis": abis,
        "has_manifest": has_manifest,
        "localization_files": localization_keys,
    }


def run_rea_inspection(
    target_dir: Path,
    reports_dir: Path = Path("reports"),
    provider: Optional[BaseReaProvider] = None,
) -> Dict[str, Any]:
    """Run static inspection on APKs/.so slices in `target_dir` and write normalized reports."""
    provider = provider or ReaCliProvider()
    evidence_dir = reports_dir / "rea_evidence"
    evidence_dir.mkdir(parents=True, exist_ok=True)
    reports_dir.mkdir(parents=True, exist_ok=True)

    apks = sorted(target_dir.glob("*.apk")) if target_dir.exists() else []
    so_files = sorted(target_dir.rglob("*.so")) if target_dir.exists() else []

    apk_slices = [_scan_apk_slices(apk) for apk in apks]
    evidence_records: List[Dict[str, Any]] = []

    for artifact in [*apks, *so_files[:20]]:
        ev = provider.inspect_artifact(artifact, scope="symbols_and_sections")
        evidence_records.append(ev)

    evidence_bundle = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "provider": provider.name,
        "target_dir": str(target_dir),
        "records": evidence_records,
    }
    evidence_path = evidence_dir / "rea_bundle.json"
    evidence_path.write_text(json.dumps(evidence_bundle, indent=2), encoding="utf-8")

    inventory = {
        "generated_at": evidence_bundle["generated_at"],
        "provider": provider.name,
        "target_dir": str(target_dir),
        "apk_count": len(apks),
        "so_count": len(so_files),
        "apk_slices": apk_slices,
        "evidence_bundle": str(evidence_path),
        "stripped_or_unavailable": [
            r["target"] for r in evidence_records if r.get("status") != "ok"
        ],
        "server_authoritative_unknowns": DEFAULT_SERVER_UNKNOWNS,
    }

    inv_path = reports_dir / "native_inventory.json"
    inv_path.write_text(json.dumps(inventory, indent=2), encoding="utf-8")

    summary_lines = [
        "# Native & APK Static Inspection Summary",
        "",
        f"- **Generated:** {inventory['generated_at']}",
        f"- **Provider:** `{inventory['provider']}`",
        f"- **Target Directory:** `{inventory['target_dir']}`",
        f"- **APKs Scanned:** {inventory['apk_count']} | **`.so` Slices Found:** {inventory['so_count']}",
        f"- **Evidence Bundle:** `{evidence_path}`",
        "",
        "## Server-Authoritative Unknowns (Explicit Boundaries)",
        *[f"- {u}" for u in DEFAULT_SERVER_UNKNOWNS],
        "",
    ]
    if inventory["stripped_or_unavailable"]:
        summary_lines.extend([
            "## Stripped / Unavailable Artifacts",
            *[f"- `{item}`" for item in inventory["stripped_or_unavailable"][:20]],
            "",
        ])

    summary_path = reports_dir / "native_summary.md"
    summary_path.write_text("\n".join(summary_lines), encoding="utf-8")

    return {
        "inventory_path": str(inv_path),
        "summary_path": str(summary_path),
        "evidence_path": str(evidence_path),
        "inventory": inventory,
    }
