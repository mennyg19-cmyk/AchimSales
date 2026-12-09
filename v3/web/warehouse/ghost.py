"""Ghost-row filters for warehouse open lists (Baruch, Dec 9 2026).

F&O deletes/replaces shipments and loads without flipping IsDeleted. LastSeenUtc
tracks last-changed, so it cannot detect ghosts. Rules (validated on a live
sample):

- Shipment: hide a not-shipped row when the same OrderNum has another shipment
  (any status) whose created instant is later than this row's UpdatedUtc.
- Load: hide a not-shipped row when its OrderNum got a shipment created after
  the load's last-changed time, OR no kept shipment points at that LoadId.
- Wave: keep only WaveIds referenced by at least one kept shipment.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from typing import Iterable

from web.warehouse.timeutil import parse_eastern_wall_clock, parse_utc_timestamp


def shipment_created_instant(row: dict) -> datetime | None:
    """Best available created instant for a shipment, as UTC-aware datetime."""
    for key in ("ShipmentCreatedUTCDateTime",):
        dt = parse_utc_timestamp(row.get(key))
        if dt is not None:
            return dt
    # Eastern wall clocks (do not treat as GMT).
    for key in ("ShipmentCreatedDateTime", "createdDateTime"):
        dt = parse_eastern_wall_clock(row.get(key))
        if dt is not None:
            return dt
    return None


def row_last_changed_utc(row: dict) -> datetime | None:
    """Prefer UpdatedUtc (true GMT); fall back to modifiedDateTime as Eastern."""
    dt = parse_utc_timestamp(row.get("UpdatedUtc"))
    if dt is not None:
        return dt
    return parse_eastern_wall_clock(row.get("modifiedDateTime"))


def _order_key(row: dict) -> str:
    return (row.get("OrderNum") or "").strip()


def _shipment_token(row: dict) -> str:
    for key in ("ShipmentId", "RecId"):
        val = row.get(key)
        if val is not None and str(val).strip() != "":
            return f"{key}:{val}"
    return ""


def _index_by_order(rows: Iterable[dict]) -> dict[str, list[dict]]:
    by_order: dict[str, list[dict]] = defaultdict(list)
    for row in rows:
        order = _order_key(row)
        if order:
            by_order[order].append(row)
    return by_order


def is_ghost_shipment(row: dict, peers_by_order: dict[str, list[dict]]) -> bool:
    order = _order_key(row)
    if not order:
        return False
    updated = row_last_changed_utc(row)
    if updated is None:
        return False
    token = _shipment_token(row)
    for peer in peers_by_order.get(order, []):
        if token and _shipment_token(peer) == token:
            continue
        created = shipment_created_instant(peer)
        if created is not None and created > updated:
            return True
    return False


def filter_ghost_shipments(
    open_shipments: list[dict],
    peer_shipments: list[dict],
) -> tuple[list[dict], int]:
    """Return (kept open shipments, hidden count)."""
    peers_by_order = _index_by_order(peer_shipments)
    kept: list[dict] = []
    hidden = 0
    for row in open_shipments:
        if is_ghost_shipment(row, peers_by_order):
            hidden += 1
        else:
            kept.append(row)
    return kept, hidden


def is_ghost_load(
    row: dict,
    *,
    peer_shipments_by_order: dict[str, list[dict]],
    kept_load_ids: set[str],
) -> bool:
    load_id = (row.get("LoadId") or "").strip()
    if not load_id or load_id not in kept_load_ids:
        return True
    order = _order_key(row)
    if not order:
        return False
    updated = row_last_changed_utc(row)
    if updated is None:
        return False
    for ship in peer_shipments_by_order.get(order, []):
        created = shipment_created_instant(ship)
        if created is not None and created > updated:
            return True
    return False


def filter_ghost_loads(
    open_loads: list[dict],
    *,
    peer_shipments: list[dict],
    kept_shipments: list[dict],
) -> tuple[list[dict], int]:
    """Return (kept open loads, hidden count)."""
    peers_by_order = _index_by_order(peer_shipments)
    kept_load_ids = {
        (r.get("LoadId") or "").strip()
        for r in kept_shipments
        if (r.get("LoadId") or "").strip()
    }
    kept: list[dict] = []
    hidden = 0
    for row in open_loads:
        if is_ghost_load(
            row,
            peer_shipments_by_order=peers_by_order,
            kept_load_ids=kept_load_ids,
        ):
            hidden += 1
        else:
            kept.append(row)
    return kept, hidden


def wave_ids_from_shipments(shipments: Iterable[dict]) -> set[str]:
    ids: set[str] = set()
    for row in shipments:
        wid = (row.get("WaveId") or "").strip()
        if wid:
            ids.add(wid)
    return ids


def filter_waves_linked_to_shipments(
    wave_rows: list[dict],
    kept_shipments: list[dict],
) -> tuple[list[dict], int, list[dict]]:
    """Keep fetched waves linked to kept shipments; stub any missing WaveIds.

    Returns (final_rows, hidden_fetched_count, stub_rows_added).
    """
    wanted = wave_ids_from_shipments(kept_shipments)
    kept: list[dict] = []
    seen: set[str] = set()
    hidden = 0
    for row in wave_rows:
        wid = (row.get("WaveId") or "").strip()
        if not wid or wid not in wanted:
            hidden += 1
            continue
        if wid in seen:
            continue
        seen.add(wid)
        kept.append(row)
    stubs: list[dict] = []
    for wid in sorted(wanted - seen):
        stub = {
            "WaveId": wid,
            "WaveStatus": "Linked",
            "dataAreaId": "achm",
            "Description": "Derived from kept shipment",
        }
        stubs.append(stub)
        kept.append(stub)
        seen.add(wid)
    return kept, hidden, stubs
