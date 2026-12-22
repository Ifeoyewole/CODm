"""Zero-dependency local HTTP + JSON API server for Gacha Logic Probability Lab.

Serves the single-file dark-mode dashboard (`web/index.html`) and JSON REST
endpoints on `http://127.0.0.1:8765` using Python stdlib `http.server`.
"""

from __future__ import annotations

import json
import sys
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import parse_qs, urlparse

# Allow running directly as `python web/server.py`
ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

from core.contracts import PoolItem
from core.drift_analyzer import ObservationStore, analyze_drift
from core.exact_solver import (
    evaluate_next_spin_decision,
    evaluate_preset_exact,
    optimize_faded_wheel_bans,
    solve_depleting_pool_exact,
    solve_series_armory_exact,
)
from core.monte_carlo import (
    DepletingPoolDrawModel,
    run_depleting_pool_mc,
    simulate_mythic_upgrade_cards,
)
from core.optimizer import analyze_draw_strategy_curve, run_grid_search_optimizer
from core.presets import DEFAULT_REGISTRY, DISCOUNT_MODIFIERS, TARGET_TIERS
from core.schema_ingestor import (
    ingest_from_csv_text,
    ingest_from_json_text,
    ingest_from_text,
)

INDEX_HTML_PATH = Path(__file__).resolve().parent / "index.html"


def _make_handler(store: ObservationStore) -> type[BaseHTTPRequestHandler]:
    model = DepletingPoolDrawModel()

    class LabRequestHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            # Keep terminal logs clean and readable
            sys.stderr.write(f"[web] {self.address_string()} - {format % args}\n")

        def _send_json(self, payload: Any, status: int = HTTPStatus.OK) -> None:
            body = json.dumps(payload, indent=2).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _send_html(self, html_bytes: bytes) -> None:
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(html_bytes)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(html_bytes)

        def _read_json_body(self) -> Dict[str, Any]:
            length = int(self.headers.get("Content-Length", "0"))
            raw = self.rfile.read(length) if length > 0 else b"{}"
            return json.loads(raw.decode("utf-8"))

        def do_GET(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path
            qs = parse_qs(parsed.query)

            try:
                if path in ("/", "/index.html"):
                    self._send_html(INDEX_HTML_PATH.read_bytes())
                    return
                if path == "/api/health":
                    self._send_json(
                        {
                            "status": "ok",
                            "presets_loaded": len(DEFAULT_REGISTRY.list_keys()),
                            "observations_count": store.count(),
                        }
                    )
                    return
                if path == "/api/presets":
                    self._send_json(
                        {
                            "presets": DEFAULT_REGISTRY.to_dict(),
                            "discounts": DISCOUNT_MODIFIERS,
                            "target_tiers": {k: list(v) for k, v in TARGET_TIERS.items()},
                        }
                    )
                    return
                if path == "/api/observations":
                    limit = int(qs.get("limit", ["200"])[0])
                    draw_type = qs.get("draw_type", [None])[0]
                    time_window = qs.get("time_window", [None])[0]
                    session_state = qs.get("session_state", [None])[0]
                    rows = store.list_observations(
                        draw_type=draw_type,
                        time_window=time_window,
                        session_state=session_state,
                        limit=limit,
                    )
                    self._send_json({"count": len(rows), "observations": rows})
                    return
                if path == "/api/drift":
                    preset_key = qs.get("preset", ["codm_standard_legendary"])[0]
                    target_tier = qs.get("target_tier", ["epic_plus"])[0]
                    lo = int(qs.get("spin_min", ["1"])[0])
                    hi = int(qs.get("spin_max", ["3"])[0])
                    report = analyze_drift(
                        store=store,
                        preset_key=preset_key,
                        target_tier=target_tier,
                        spin_window=(lo, hi),
                    )
                    self._send_json(report)
                    return

                self._send_json({"error": f"Not found: {path}"}, status=HTTPStatus.NOT_FOUND)
            except Exception as exc:  # noqa: BLE001
                self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)

        def do_POST(self) -> None:
            parsed = urlparse(self.path)
            path = parsed.path

            try:
                body = self._read_json_body()

                if path == "/api/exact":
                    if "items" in body and "spin_costs" in body:
                        items = [
                            PoolItem(
                                name=str(it["name"]),
                                tier=str(it.get("tier", f"tier_{i + 1}")),
                                weight=float(it["weight"]),
                                category=str(it.get("category", "filler")),
                            )
                            for i, it in enumerate(body["items"])
                        ]
                        costs = [float(c) for c in body["spin_costs"]]
                        exact = solve_depleting_pool_exact(
                            items,
                            costs,
                            preset_key="custom",
                            region_tier="custom",
                            currency=str(body.get("currency", "CP")),
                        )
                        self._send_json(exact.to_dict())
                        return

                    preset_key = str(body.get("preset", "codm_standard_legendary"))
                    preset = DEFAULT_REGISTRY.get(preset_key)
                    region = body.get("region_tier")
                    discount = str(body.get("discount", "none"))
                    if preset.mechanic == "pity_armory":
                        res = solve_series_armory_exact(
                            preset,
                            region_tier=region,
                            target_rate_up=body.get("target_rate_up"),
                            hard_pity=body.get("hard_pity"),
                        )
                        self._send_json(res)
                        return

                    exact = evaluate_preset_exact(
                        preset,
                        region_tier=region,
                        discount=discount,
                        banned_indices=body.get("banned_indices"),
                    )
                    payload = exact.to_dict()
                    if preset.pre_spin_removals == 2:
                        payload["faded_wheel_ban_analysis"] = optimize_faded_wheel_bans(preset)
                    self._send_json(payload)
                    return

                if path == "/api/simulate":
                    trials = int(body.get("trials", 50_000))
                    seed = int(body.get("seed", 42))
                    if "items" in body and "spin_costs" in body:
                        items = [
                            PoolItem(
                                name=str(it["name"]),
                                tier=str(it.get("tier", f"tier_{i + 1}")),
                                weight=float(it["weight"]),
                            )
                            for i, it in enumerate(body["items"])
                        ]
                        costs = [float(c) for c in body["spin_costs"]]
                        res = run_depleting_pool_mc(
                            items,
                            costs,
                            trials=trials,
                            seed=seed,
                            workers=1 if trials < 50_000 else None,
                            currency=str(body.get("currency", "CP")),
                        )
                        self._send_json(res)
                        return

                    preset_key = str(body.get("preset", "codm_standard_legendary"))
                    preset = DEFAULT_REGISTRY.get(preset_key)
                    res = model.simulate(
                        preset=preset,
                        trials=trials,
                        region_tier=body.get("region_tier"),
                        discount=str(body.get("discount", "none")),
                        seed=seed,
                    )
                    self._send_json(res)
                    return

                if path == "/api/optimize":
                    if body.get("mode") == "curve":
                        preset = DEFAULT_REGISTRY.get(
                            str(body.get("preset", "codm_standard_legendary"))
                        )
                        curve = analyze_draw_strategy_curve(
                            preset=preset,
                            region_tier=body.get("region_tier"),
                            target_tier=str(body.get("target_tier", "epic_plus")),
                            discount=str(body.get("discount", "none")),
                        )
                        self._send_json(curve)
                        return

                    preset_keys: Optional[List[str]] = body.get("presets") or None
                    region_tiers: Optional[List[str]] = body.get("regions") or None
                    target_tiers = tuple(
                        body.get(
                            "target_tiers",
                            ["main_weapon", "operator_plus", "epic_plus", "mid_tier_plus"],
                        )
                    )
                    discounts = tuple(
                        body.get(
                            "discounts",
                            ["none", "1cp_spin1", "half_first_3", "rebate_15pct"],
                        )
                    )
                    max_budget = (
                        float(body["max_budget"])
                        if body.get("max_budget") not in (None, "")
                        else None
                    )
                    min_hit_prob = float(body.get("min_hit_prob", 0.0))
                    res = run_grid_search_optimizer(
                        preset_keys=preset_keys,
                        region_tiers=region_tiers,
                        target_tiers=target_tiers,
                        discounts=discounts,
                        max_budget=max_budget,
                        min_hit_prob=min_hit_prob,
                    )
                    self._send_json(res)
                    return

                if path == "/api/next-spin":
                    preset = DEFAULT_REGISTRY.get(
                        str(body.get("preset", "codm_standard_legendary"))
                    )
                    region = body.get("region_tier") or preset.default_region
                    drawn_indices = [int(i) for i in body.get("drawn_indices", [])]
                    target_indices = [int(i) for i in body.get("target_indices", [0, 1])]
                    res = evaluate_next_spin_decision(
                        preset.items,
                        preset.get_ladder(region),
                        drawn_indices=drawn_indices,
                        target_indices=target_indices,
                    )
                    self._send_json(res)
                    return

                if path == "/api/mythic-cards":
                    res = simulate_mythic_upgrade_cards(
                        region_tier=str(body.get("region_tier", "10_cp")),
                        target_level=str(body.get("target_level", "level_5_max")),
                        trials=int(body.get("trials", 10_000)),
                        seed=int(body.get("seed", 42)),
                    )
                    self._send_json(res)
                    return

                if path == "/api/observations":
                    if "csv" in body:
                        inserted = store.import_csv_text(str(body["csv"]))
                        self._send_json({"inserted": inserted, "total": store.count()})
                        return
                    if "observations" in body and isinstance(body["observations"], list):
                        inserted = store.add_many(body["observations"])
                        self._send_json({"inserted": inserted, "total": store.count()})
                        return
                    row_id = store.add_observation(body)
                    self._send_json({"id": row_id, "total": store.count()})
                    return

                if path == "/api/ingest":
                    fmt = str(body.get("format", "text")).lower()
                    content = str(body.get("content", ""))
                    if fmt == "json":
                        parsed_res = ingest_from_json_text(content)
                    elif fmt == "csv":
                        parsed_res = ingest_from_csv_text(content)
                    else:
                        parsed_res = ingest_from_text(content)
                    self._send_json(
                        {
                            "preset": parsed_res["preset_dict"],
                            "raw_weight_sum": parsed_res["raw_weight_sum"],
                            "normalized_weight_sum": parsed_res["normalized_weight_sum"],
                            "warnings": parsed_res["warnings"],
                        }
                    )
                    return

                self._send_json({"error": f"Not found: {path}"}, status=HTTPStatus.NOT_FOUND)
            except Exception as exc:  # noqa: BLE001
                self._send_json({"error": str(exc)}, status=HTTPStatus.BAD_REQUEST)

    return LabRequestHandler


def create_server(
    host: str = "127.0.0.1",
    port: int = 8765,
    db_path: Optional[Path | str] = None,
) -> ThreadingHTTPServer:
    store = ObservationStore(db_path=db_path) if db_path else ObservationStore()
    handler_cls = _make_handler(store)
    return ThreadingHTTPServer((host, port), handler_cls)


def run_server(host: str = "127.0.0.1", port: int = 8765) -> None:
    server = create_server(host=host, port=port)
    print(f"Gacha Logic Probability Lab Web Control Center running at http://{host}:{port}")
    print("Press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down local server...")
    finally:
        server.server_close()


if __name__ == "__main__":
    run_server()
