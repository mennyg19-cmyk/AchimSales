"""Reporting API warehouse provider.

Fetches open rows per known status (MaxRows=10000 each), merges, then always
re-filters client-side by open rules and Company/dataAreaId=achm. Waves also
drop IsDeleted≠0. Applies ghost-row filters (Baruch Dec 9 2026) using shipped
shipment peers pulled in DateFrom/DateTo chunks. Caches briefly.

Per-area failures are isolated: a failed area is marked unavailable (no silent
sample rows). Global sample fallback is used only when every area fails.
If the shipped-peer pull fails, open counts stay unfiltered with a tile warning.

Not used until WH_DASHBOARD_PROVIDER=reporting_api. Default stays sample.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any, Protocol

from web.warehouse.filters import counts_by_status, filter_open_rows, row_is_not_deleted
from web.warehouse.ghost import (
    filter_ghost_loads,
    filter_ghost_shipments,
    filter_waves_linked_to_shipments,
    wave_ids_from_shipments,
)
from web.warehouse.sample import SampleWarehouseProvider
from web.warehouse.schema import (
    AREA_TITLES,
    AREAS,
    KNOWN_WAVE_STATUSES,
    OPEN_STATUS_FETCH,
    PLACEHOLDER_AREAS,
    REPORT_IDS,
    STATUS_COLUMNS,
)
from web.warehouse.timeutil import latest_refresh_utc, utc_to_eastern_display

log = logging.getLogger(__name__)

# Verified MaxRows shape (string) via /api/dev/reporting probe. Status filter
# names besides ShipmentStatus are assumed by analogy; client always re-filters.
_MAX_ROWS = "10000"
_MAX_ROWS_CAP = 10000
_DEFAULT_CACHE_SECONDS = 300
_ACHM = "achm"
# Shipped peer pulls: Gateway documents DateFrom/DateTo (YYYY-MM-DD). Office
# shape assumed PascalCase by analogy; client re-filters OrderNum/company.
_SHIPPED_LOOKBACK_DAYS = 540
_SHIPPED_CHUNK_DAYS = 7
_SHIPPED_MIN_CHUNK_DAYS = 1
_SHIPPED_CHUNK_TIMEOUT_SECONDS = 60.0
# Waves: Released @ MaxRows=10000 500'd / capped in prod — skip unbounded
# Released fetch; derive wave list from kept shipment WaveIds instead.
_WAVE_STATUS_FETCH = ("Created", "Held")

# Stable id keys for merge dedupe (RecId first when present).
_DEDUP_KEYS = {
    "shipments": ("RecId", "ShipmentId"),
    "loads": ("RecId", "LoadId"),
    "work": ("RecId", "WorkId"),
    "clusters": ("RecId", "ClusterId"),
    "waves": ("RecId", "WaveId"),
}


class _ReportClient(Protocol):
    def run_report(self, report_id: str, params: dict[str, Any]) -> Any: ...


@dataclass
class _AreaBundle:
    rows: list[dict] = field(default_factory=list)
    truncated: bool = False
    unrecognized_statuses: tuple[str, ...] = ()


@dataclass
class _Snapshot:
    rows_by_area: dict[str, list[dict]]
    truncated_areas: frozenset[str]
    fetched_at: float
    using_fallback: bool
    error_message: str | None
    provider_label: str
    unrecognized_by_area: dict[str, tuple[str, ...]] = field(default_factory=dict)
    area_errors: dict[str, str] = field(default_factory=dict)
    hidden_counts: dict[str, int] = field(default_factory=dict)
    ghost_filter_warnings: dict[str, str] = field(default_factory=dict)


def row_is_achm(row: dict) -> bool:
    """Keep rows for company achm (Company or dataAreaId). Case-insensitive."""
    for key in ("Company", "dataAreaId"):
        val = (row.get(key) or "").strip().casefold()
        if val == _ACHM:
            return True
    return False


def _dedupe_rows(area: str, rows: list[dict]) -> list[dict]:
    keys = _DEDUP_KEYS[area]
    seen: set[str] = set()
    out: list[dict] = []
    for i, row in enumerate(rows):
        token = None
        for key in keys:
            val = row.get(key)
            if val is not None and str(val).strip() != "":
                token = f"{key}:{val}"
                break
        if token is None:
            token = f"idx:{i}"
        if token in seen:
            continue
        seen.add(token)
        out.append(row)
    return out


def _result_row_count(result: Any, rows: list[dict]) -> int:
    raw = getattr(result, "row_count", None)
    if raw is None and isinstance(result, dict):
        raw = result.get("row_count")
    try:
        if raw is not None:
            return int(raw)
    except (TypeError, ValueError):
        pass
    return len(rows)


def _result_rows(result: Any) -> list[dict]:
    rows = getattr(result, "rows", None)
    if rows is None and isinstance(result, dict):
        rows = result.get("rows")
    return list(rows or [])


def _unrecognized_wave_statuses(rows: list[dict]) -> tuple[str, ...]:
    status_col = STATUS_COLUMNS["waves"]
    found: set[str] = set()
    for row in rows:
        label = (row.get(status_col) or "").strip()
        if label and label not in KNOWN_WAVE_STATUSES and label != "Linked":
            found.add(label)
    return tuple(sorted(found))


def _short_timeout_client(client: _ReportClient) -> _ReportClient:
    """Clone ReportingApiClient with a shorter read timeout when possible."""
    try:
        from web.reporting.http_client import ReportingApiClient
    except Exception:
        return client
    if not isinstance(client, ReportingApiClient):
        return client
    if not client.configured:
        return client
    return ReportingApiClient(
        client.base_url,
        client.api_key,
        timeout=_SHIPPED_CHUNK_TIMEOUT_SECONDS,
        retries=max(2, int(getattr(client, "retries", 2) or 2)),
    )


class ReportingApiWarehouseProvider:
    """Read-only warehouse lists via ReportingApiClient."""

    def __init__(
        self,
        client: _ReportClient,
        *,
        cache_seconds: int = _DEFAULT_CACHE_SECONDS,
        fallback: SampleWarehouseProvider | None = None,
    ):
        self._client = client
        self._cache_seconds = max(0, int(cache_seconds))
        self._fallback = fallback or SampleWarehouseProvider()
        self._snapshot: _Snapshot | None = None

    def get_open_shipments(self) -> list[dict]:
        return list(self._rows("shipments"))

    def get_open_loads(self) -> list[dict]:
        return list(self._rows("loads"))

    def get_open_work(self) -> list[dict]:
        return list(self._rows("work"))

    def get_open_clusters(self) -> list[dict]:
        return list(self._rows("clusters"))

    def get_open_waves(self) -> list[dict]:
        return list(self._rows("waves"))

    def data_as_of(self) -> str:
        snap = self._ensure_snapshot()
        if snap.using_fallback:
            return self._fallback.data_as_of()
        stamps = []
        for area in AREAS:
            if area in snap.area_errors:
                continue
            latest = latest_refresh_utc(snap.rows_by_area.get(area, []))
            if latest is not None:
                stamps.append(latest)
        if not stamps:
            return "Unknown (live provider; no refresh stamps)"
        return utc_to_eastern_display(max(stamps)) or "Unknown"

    def view_meta(self) -> dict[str, Any]:
        snap = self._ensure_snapshot()
        truncated = sorted(snap.truncated_areas)
        unrecognized = {
            area: list(statuses)
            for area, statuses in snap.unrecognized_by_area.items()
            if statuses
        }
        return {
            "provider": snap.provider_label,
            "using_sample_fallback": snap.using_fallback,
            "error_message": snap.error_message,
            "possibly_truncated": bool(truncated),
            "truncated_areas": truncated,
            "unrecognized_statuses": unrecognized,
            "area_errors": dict(snap.area_errors),
            "hidden_counts": dict(snap.hidden_counts),
            "ghost_filter_warnings": dict(snap.ghost_filter_warnings),
        }

    def tile_summary(self) -> dict[str, Any]:
        snap = self._ensure_snapshot()
        tiles = []
        for area in AREAS:
            err = snap.area_errors.get(area)
            if err:
                tiles.append({
                    "key": area,
                    "title": AREA_TITLES[area],
                    "total": None,
                    "by_status": {},
                    "coming_soon": False,
                    "href": f"/whdashboard/{area}",
                    "possibly_truncated": False,
                    "unavailable": True,
                    "error_message": err,
                    "hidden_count": 0,
                    "ghost_filter_warning": None,
                })
                continue
            rows = snap.rows_by_area.get(area, [])
            status_col = STATUS_COLUMNS[area]
            tiles.append({
                "key": area,
                "title": AREA_TITLES[area],
                "total": len(rows),
                "by_status": counts_by_status(rows, status_col),
                "coming_soon": False,
                "href": f"/whdashboard/{area}",
                "possibly_truncated": area in snap.truncated_areas,
                "unavailable": False,
                "error_message": None,
                "hidden_count": int(snap.hidden_counts.get(area, 0)),
                "ghost_filter_warning": snap.ghost_filter_warnings.get(area),
            })
        for key in PLACEHOLDER_AREAS:
            tiles.append({
                "key": key,
                "title": AREA_TITLES[key],
                "total": None,
                "by_status": {},
                "coming_soon": True,
                "href": None,
                "possibly_truncated": False,
                "unavailable": False,
                "error_message": None,
                "hidden_count": 0,
                "ghost_filter_warning": None,
            })
        meta = self.view_meta()
        return {
            "data_as_of": self.data_as_of(),
            "tiles": tiles,
            **meta,
        }

    def _rows(self, area: str) -> list[dict]:
        snap = self._ensure_snapshot()
        if area in snap.area_errors and not snap.using_fallback:
            return []
        return snap.rows_by_area.get(area, [])

    def _ensure_snapshot(self) -> _Snapshot:
        now = time.monotonic()
        if (
            self._snapshot is not None
            and (now - self._snapshot.fetched_at) < self._cache_seconds
        ):
            return self._snapshot
        try:
            self._snapshot = self._fetch_live(now)
        except Exception as exc:
            log.exception("WH dashboard Reporting API failed; using sample data")
            self._snapshot = self._fallback_snapshot(now, str(exc))
        return self._snapshot

    def _fallback_snapshot(self, now: float, error: str) -> _Snapshot:
        return _Snapshot(
            rows_by_area={
                "shipments": self._fallback.get_open_shipments(),
                "loads": self._fallback.get_open_loads(),
                "work": self._fallback.get_open_work(),
                "clusters": self._fallback.get_open_clusters(),
                "waves": self._fallback.get_open_waves(),
            },
            truncated_areas=frozenset(),
            fetched_at=now,
            using_fallback=True,
            error_message=error,
            provider_label="sample",
            unrecognized_by_area={},
            area_errors={},
            hidden_counts={},
            ghost_filter_warnings={},
        )

    def _fetch_live(self, now: float) -> _Snapshot:
        rows_by_area: dict[str, list[dict]] = {}
        truncated: set[str] = set()
        unrecognized_by_area: dict[str, tuple[str, ...]] = {}
        area_errors: dict[str, str] = {}
        hidden_counts: dict[str, int] = {}
        ghost_warnings: dict[str, str] = {}

        # Fetch open lists first (waves: Created/Held only — no Released@10000).
        for area in AREAS:
            try:
                if area == "waves":
                    bundle = self._fetch_wave_enrichment()
                else:
                    bundle = self._fetch_area(area)
                rows_by_area[area] = bundle.rows
                if bundle.truncated:
                    truncated.add(area)
                if bundle.unrecognized_statuses:
                    unrecognized_by_area[area] = bundle.unrecognized_statuses
            except Exception as exc:
                log.exception("WH dashboard area %s failed", area)
                area_errors[area] = str(exc)
                rows_by_area[area] = []

        if len(area_errors) == len(AREAS):
            combined = "; ".join(f"{a}: {area_errors[a]}" for a in AREAS)
            log.error("WH dashboard: every area failed; using sample data")
            return self._fallback_snapshot(now, combined)

        open_ships = list(rows_by_area.get("shipments") or [])
        open_loads = list(rows_by_area.get("loads") or [])
        wave_enrichment = list(rows_by_area.get("waves") or [])

        peers: list[dict] | None = None
        if "shipments" not in area_errors and open_ships:
            try:
                shipped_peers, shipped_incomplete = self._fetch_shipped_peers()
                peers = _dedupe_rows("shipments", open_ships + shipped_peers)
                peers = [r for r in peers if row_is_achm(r)]
                if shipped_incomplete:
                    msg = (
                        "Shipped peer pull hit MaxRows on a 1-day window; "
                        "ghost filter may be incomplete"
                    )
                    ghost_warnings["shipments"] = msg
                    ghost_warnings["loads"] = msg
                    ghost_warnings["waves"] = msg
            except Exception as exc:
                log.exception("WH dashboard shipped peer pull failed")
                warn = (
                    f"Ghost filter skipped (shipped peer pull failed: {exc}). "
                    "Showing unfiltered open counts."
                )
                ghost_warnings["shipments"] = warn
                ghost_warnings["loads"] = warn
                ghost_warnings["waves"] = warn
                peers = None

        kept_ships = open_ships
        if peers is not None and "shipments" not in area_errors:
            kept_ships, hidden_ships = filter_ghost_shipments(open_ships, peers)
            rows_by_area["shipments"] = kept_ships
            if hidden_ships:
                hidden_counts["shipments"] = hidden_ships

        if peers is not None and "loads" not in area_errors:
            kept_loads, hidden_loads = filter_ghost_loads(
                open_loads,
                peer_shipments=peers,
                kept_shipments=kept_ships,
            )
            rows_by_area["loads"] = kept_loads
            if hidden_loads:
                hidden_counts["loads"] = hidden_loads

        if peers is not None and "shipments" not in area_errors:
            # Derive waves from kept shipment WaveIds; enrich with Created/Held.
            wanted_wave_ids = wave_ids_from_shipments(kept_ships)
            if "waves" in area_errors and wanted_wave_ids:
                # Wave table failed — still show stubs from kept shipments.
                del area_errors["waves"]
                enrichment = []
            elif "waves" in area_errors:
                enrichment = None
            else:
                enrichment = wave_enrichment
            if enrichment is not None:
                final_waves, hidden_waves, _stubs = filter_waves_linked_to_shipments(
                    enrichment, kept_ships,
                )
                rows_by_area["waves"] = final_waves
                if hidden_waves:
                    hidden_counts["waves"] = hidden_waves
                unrecognized = _unrecognized_wave_statuses(final_waves)
                if unrecognized:
                    unrecognized_by_area["waves"] = unrecognized
                elif "waves" in unrecognized_by_area:
                    del unrecognized_by_area["waves"]
                truncated.discard("waves")
        elif "waves" not in area_errors and open_ships:
            # Ghost filter skipped — still restrict Created/Held to open WaveIds.
            wanted = wave_ids_from_shipments(open_ships)
            rows_by_area["waves"] = [
                r for r in wave_enrichment
                if (r.get("WaveId") or "").strip() in wanted
            ]
            truncated.discard("waves")

        return _Snapshot(
            rows_by_area=rows_by_area,
            truncated_areas=frozenset(truncated),
            fetched_at=now,
            using_fallback=False,
            error_message=None,
            provider_label="reporting_api",
            unrecognized_by_area=unrecognized_by_area,
            area_errors=area_errors,
            hidden_counts=hidden_counts,
            ghost_filter_warnings=ghost_warnings,
        )

    def _fetch_area(self, area: str) -> _AreaBundle:
        report_id = REPORT_IDS[area]
        status_col = STATUS_COLUMNS[area]
        merged: list[dict] = []
        truncated = False
        for status in OPEN_STATUS_FETCH[area]:
            params = {
                "MaxRows": _MAX_ROWS,
                status_col: status,
            }
            result = self._client.run_report(report_id, params)
            rows = _result_rows(result)
            if _result_row_count(result, rows) >= _MAX_ROWS_CAP:
                truncated = True
            merged.extend(rows)

        merged = _dedupe_rows(area, merged)
        open_rows = filter_open_rows(area, merged)
        achm_rows = [r for r in open_rows if row_is_achm(r)]
        return _AreaBundle(
            rows=achm_rows,
            truncated=truncated,
            unrecognized_statuses=(),
        )

    def _fetch_wave_enrichment(self) -> _AreaBundle:
        """Fetch Created + Held only (Released is derived from kept shipments)."""
        report_id = REPORT_IDS["waves"]
        status_col = STATUS_COLUMNS["waves"]
        merged: list[dict] = []
        truncated = False
        for status in _WAVE_STATUS_FETCH:
            params = {
                "MaxRows": _MAX_ROWS,
                status_col: status,
            }
            result = self._client.run_report(report_id, params)
            rows = _result_rows(result)
            if _result_row_count(result, rows) >= _MAX_ROWS_CAP:
                truncated = True
            merged.extend(rows)
        merged = _dedupe_rows("waves", merged)
        open_rows = filter_open_rows("waves", merged)
        achm_rows = [
            r for r in open_rows
            if row_is_achm(r) and row_is_not_deleted(r)
        ]
        return _AreaBundle(
            rows=achm_rows,
            truncated=truncated,
            unrecognized_statuses=_unrecognized_wave_statuses(achm_rows),
        )

    def _fetch_shipped_peers(self) -> tuple[list[dict], bool]:
        """Pull Shipped shipments in DateFrom/DateTo chunks. Returns (rows, incomplete)."""
        client = _short_timeout_client(self._client)
        report_id = REPORT_IDS["shipments"]
        today = datetime.now(timezone.utc).date()
        start = today - timedelta(days=_SHIPPED_LOOKBACK_DAYS)
        merged: list[dict] = []
        incomplete = False
        cursor = start
        while cursor <= today:
            chunk_end = min(
                cursor + timedelta(days=_SHIPPED_CHUNK_DAYS - 1),
                today,
            )
            rows, hit_cap = self._fetch_shipped_range(client, report_id, cursor, chunk_end)
            if hit_cap:
                # Split until daily; if a single day still caps, mark incomplete.
                split_rows, split_incomplete = self._fetch_shipped_range_split(
                    client, report_id, cursor, chunk_end,
                )
                merged.extend(split_rows)
                incomplete = incomplete or split_incomplete
            else:
                merged.extend(rows)
            cursor = chunk_end + timedelta(days=1)
        merged = _dedupe_rows("shipments", merged)
        return merged, incomplete

    def _fetch_shipped_range(
        self,
        client: _ReportClient,
        report_id: str,
        start: date,
        end: date,
    ) -> tuple[list[dict], bool]:
        params = {
            "MaxRows": _MAX_ROWS,
            "ShipmentStatus": "Shipped",
            "DateFrom": start.isoformat(),
            "DateTo": end.isoformat(),
        }
        result = client.run_report(report_id, params)
        rows = _result_rows(result)
        hit_cap = _result_row_count(result, rows) >= _MAX_ROWS_CAP
        return rows, hit_cap

    def _fetch_shipped_range_split(
        self,
        client: _ReportClient,
        report_id: str,
        start: date,
        end: date,
    ) -> tuple[list[dict], bool]:
        span_days = (end - start).days + 1
        if span_days <= _SHIPPED_MIN_CHUNK_DAYS:
            rows, hit_cap = self._fetch_shipped_range(client, report_id, start, end)
            if hit_cap:
                log.warning(
                    "WH dashboard shipped peers capped on %s..%s",
                    start, end,
                )
            return rows, hit_cap
        mid = start + timedelta(days=span_days // 2)
        left_end = mid - timedelta(days=1)
        left_rows, left_inc = self._fetch_shipped_range_split(
            client, report_id, start, left_end,
        )
        right_rows, right_inc = self._fetch_shipped_range_split(
            client, report_id, mid, end,
        )
        return left_rows + right_rows, left_inc or right_inc
