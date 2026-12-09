"""Warehouse dashboard: open-status filters, UTC→ET stamps, allowlist routes."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timezone
from typing import Any

from web import create_app
from web.config import Config
from web.data.migrate import migrate
from web.data.repositories.users import UserRepository
from web.warehouse.access import (
    DEFAULT_ALLOWED_EMAILS,
    email_may_access_wh_dashboard,
    parse_allowed_emails,
)
from web.warehouse.filters import (
    filter_open_rows,
    is_open_cluster,
    is_open_load,
    is_open_shipment,
    is_open_wave,
    is_open_work,
)
from web.warehouse.filters import row_is_not_deleted
from web.warehouse.reporting_api import ReportingApiWarehouseProvider, row_is_achm
from web.warehouse.sample import SampleWarehouseProvider
from web.warehouse.schema import (
    OPEN_STATUS_FETCH,
    REPORT_IDS,
    STATUS_COLUMNS,
)
from web.warehouse.timeutil import parse_utc_timestamp, utc_to_eastern_display

_ALLOWED = "bgrossman@achimonline.com"


@dataclass
class _FakeResult:
    report_id: str
    columns: list[str]
    rows: list[dict]
    row_count: int


class _FakeReportClient:
    """Records run_report calls; returns configured rows per (report_id, status)."""

    def __init__(
        self,
        by_key: dict[tuple[str, str], list[dict]] | None = None,
        *,
        fail: Exception | None = None,
        fail_report_ids: dict[str, Exception] | None = None,
        fail_shipped_peers: Exception | None = None,
        row_count_override: dict[tuple[str, str], int] | None = None,
        shipped_rows: list[dict] | None = None,
        shipped_cap_dates: set[str] | None = None,
    ):
        self.by_key = by_key or {}
        self.fail = fail
        self.fail_report_ids = fail_report_ids or {}
        self.fail_shipped_peers = fail_shipped_peers
        self.row_count_override = row_count_override or {}
        self.shipped_rows = shipped_rows or []
        self.shipped_cap_dates = shipped_cap_dates or set()
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def run_report(self, report_id: str, params: dict[str, Any]) -> _FakeResult:
        self.calls.append((report_id, dict(params)))
        if self.fail is not None:
            raise self.fail
        if report_id in self.fail_report_ids:
            raise self.fail_report_ids[report_id]
        # Ghost-filter shipped peer chunks use DateFrom/DateTo.
        if (
            report_id == REPORT_IDS["shipments"]
            and params.get("ShipmentStatus") == "Shipped"
            and "DateFrom" in params
        ):
            if self.fail_shipped_peers is not None:
                raise self.fail_shipped_peers
            date_from = params.get("DateFrom") or ""
            date_to = params.get("DateTo") or date_from
            rows = []
            for row in self.shipped_rows:
                created = (row.get("createdDateTime") or "")[:10]
                if date_from <= created <= date_to:
                    rows.append(dict(row))
            count = 10000 if date_from in self.shipped_cap_dates else len(rows)
            return _FakeResult(report_id, [], rows, count)
        status = None
        for key, val in params.items():
            if key.endswith("Status"):
                status = val
                break
        rows = list(self.by_key.get((report_id, status), []))
        count = self.row_count_override.get((report_id, status), len(rows))
        return _FakeResult(report_id, [], rows, count)


def test_open_shipment_excludes_shipped():
    assert is_open_shipment("Open")
    assert is_open_shipment("Waved")
    assert not is_open_shipment("Shipped")
    assert not is_open_shipment("shipped")


def test_open_load_excludes_shipped():
    assert is_open_load("Loaded")
    assert not is_open_load("Shipped")


def test_open_work_excludes_closed_and_cancelled():
    assert is_open_work("Open")
    assert is_open_work("InProcess")
    assert not is_open_work("Closed")
    assert not is_open_work("Cancelled")
    assert not is_open_work("Canceled")


def test_open_cluster_excludes_closed():
    assert is_open_cluster("Open")
    assert is_open_cluster("Passed")
    assert is_open_cluster("InProcess")
    assert not is_open_cluster("Closed")


def test_open_wave_excludes_shipped_only():
    assert is_open_wave("Created")
    assert is_open_wave("Released")
    assert is_open_wave("Held")
    assert is_open_wave("Picked")  # not Shipped → open per Nov 19 rule
    assert not is_open_wave("Shipped")
    assert not is_open_wave("shipped")


def test_row_is_not_deleted():
    assert row_is_not_deleted({"IsDeleted": 0})
    assert row_is_not_deleted({"IsDeleted": "0"})
    assert row_is_not_deleted({})
    assert not row_is_not_deleted({"IsDeleted": 1})
    assert not row_is_not_deleted({"IsDeleted": "1"})


def test_filter_open_rows_work():
    rows = [
        {"WorkStatus": "Open", "WorkId": "1"},
        {"WorkStatus": "Closed", "WorkId": "2"},
        {"WorkStatus": "Cancelled", "WorkId": "3"},
        {"WorkStatus": "InProcess", "WorkId": "4"},
    ]
    open_rows = filter_open_rows("work", rows)
    assert [r["WorkId"] for r in open_rows] == ["1", "4"]


def test_utc_refresh_stamp_converts_to_eastern():
    display = utc_to_eastern_display("2026-11-11T20:13:03Z")
    assert display is not None
    assert display == "2026-11-11 15:13 ET"


def test_rfc822_gmt_refresh_stamp_converts_to_eastern():
    display = utc_to_eastern_display("Thu, 05 Nov 2026 09:34:36 GMT")
    assert display == "2026-11-05 04:34 ET"


def test_parse_utc_naive_treated_as_utc():
    dt = parse_utc_timestamp("2026-11-11 20:13:03")
    assert dt is not None
    assert dt.tzinfo is not None
    assert dt.astimezone(timezone.utc).hour == 20


def test_row_is_achm_company_or_data_area():
    assert row_is_achm({"Company": "achm"})
    assert row_is_achm({"dataAreaId": "ACHM"})
    assert not row_is_achm({"Company": "DEMO"})
    assert not row_is_achm({})


def test_sample_provider_matches_nov11_totals():
    prov = SampleWarehouseProvider()
    assert len(prov.get_open_shipments()) == 642
    assert len(prov.get_open_loads()) == 608
    assert len(prov.get_open_work()) == 729
    assert len(prov.get_open_clusters()) == 111
    assert len(prov.get_open_waves()) == 60
    summary = prov.tile_summary()
    by_key = {t["key"]: t for t in summary["tiles"]}
    assert by_key["shipments"]["by_status"] == {
        "Waved": 311, "InProcess": 292, "Open": 34, "Loaded": 5,
    }
    assert by_key["waves"]["coming_soon"] is False
    assert by_key["waves"]["by_status"] == {
        "Released": 40, "Created": 18, "Held": 2,
    }
    assert by_key["due_dates"]["coming_soon"] is True
    assert "2026-11-11" in summary["data_as_of"]


def test_parse_allowed_emails_default_and_casefold():
    assert parse_allowed_emails(None) == frozenset(DEFAULT_ALLOWED_EMAILS)
    assert parse_allowed_emails("") == frozenset(DEFAULT_ALLOWED_EMAILS)
    assert parse_allowed_emails("  A@X.com , b@y.com ") == frozenset({"a@x.com", "b@y.com"})
    assert email_may_access_wh_dashboard("BGROSSMAN@achimonline.com", DEFAULT_ALLOWED_EMAILS)
    assert not email_may_access_wh_dashboard("admin@x.com", DEFAULT_ALLOWED_EMAILS)


def _cfg(tmp_path, *, allowed=_ALLOWED) -> Config:
    return Config(
        app_env="dev", auth_mode="dev", flask_secret="t",
        tenant_id="", client_id="", client_secret="",
        reporting_api_base_url="", reporting_api_key="",
        precious_db_path=tmp_path / "p.db", cache_db_path=tmp_path / "c.db",
        litestream_blob_url="", new_app_marker=True,
        outbox_dir=tmp_path / "outbox",
        wh_dashboard_provider="sample",
        wh_dashboard_allowed_emails=(allowed,),
    )


def _login(client, app, *, email=_ALLOWED, role="salesman"):
    UserRepository(app.config["DB"]).upsert(email, display_name=email, role=role)
    with client.session_transaction() as s:
        s["v3_user"] = {
            "email": email, "name": email, "role": role, "is_dev": False,
        }


def test_wh_dashboard_allowlisted_ok(tmp_path):
    app = create_app(_cfg(tmp_path))
    migrate(app.config["DB"])
    client = app.test_client()
    _login(client, app, email=_ALLOWED, role="salesman")
    for path in ("/whdashboard", "/WHdashboard"):
        resp = client.get(path)
        assert resp.status_code == 200, path
        body = resp.get_data(as_text=True)
        assert "Warehouse Dashboard" in body
        assert "642" in body


def test_wh_dashboard_admin_not_on_list_forbidden(tmp_path):
    app = create_app(_cfg(tmp_path))
    migrate(app.config["DB"])
    client = app.test_client()
    _login(client, app, email="admin@x.com", role="admin")
    assert client.get("/whdashboard").status_code == 403
    assert client.get("/WHdashboard").status_code == 403


def test_wh_dashboard_other_user_forbidden(tmp_path):
    app = create_app(_cfg(tmp_path))
    migrate(app.config["DB"])
    client = app.test_client()
    _login(client, app, email="rep@x.com", role="salesman")
    assert client.get("/whdashboard").status_code == 403


def test_wh_list_shipments_allowlisted(tmp_path):
    app = create_app(_cfg(tmp_path))
    migrate(app.config["DB"])
    client = app.test_client()
    _login(client, app, email="BGrossman@AchimOnline.com")
    resp = client.get("/whdashboard/shipments")
    assert resp.status_code == 200
    body = resp.get_data(as_text=True)
    assert "642 open" in body
    assert "SHP-DEMO-" in body
    assert client.get("/WHdashboard/shipments").status_code == 200


def test_wh_list_waves_allowlisted(tmp_path):
    app = create_app(_cfg(tmp_path))
    migrate(app.config["DB"])
    client = app.test_client()
    _login(client, app)
    resp = client.get("/whdashboard/waves")
    assert resp.status_code == 200
    body = resp.get_data(as_text=True)
    assert "60 open" in body
    assert "WV-DEMO-" in body
    assert client.get("/whdashboard/due_dates").status_code == 404


def _achm_row(area: str, status: str, rid: int, **extra) -> dict:
    status_col = STATUS_COLUMNS[area]
    row = {
        status_col: status,
        "RecId": rid,
        "OrderNum": f"SO-{rid}",
        "UpdatedUtc": "Thu, 05 Nov 2026 09:34:36 GMT",
    }
    if area == "shipments":
        row["Company"] = "achm"
        row["ShipmentId"] = f"SHP-{rid}"
        row["LoadId"] = f"LD-{rid}"
        row["WaveId"] = f"WV-{rid}"
        row["createdDateTime"] = "2026-11-05 04:00:00"
    else:
        row["dataAreaId"] = "achm"
        if area == "loads":
            row["LoadId"] = f"LD-{rid}"
            row["LastSeenUtc"] = "Thu, 05 Nov 2026 10:00:00 GMT"
            row["createdDateTime"] = "2026-11-05 05:00:00"
        elif area == "work":
            row["WorkId"] = f"WRK-{rid}"
            row["LastImportedUTC"] = "Thu, 05 Nov 2026 11:00:00 GMT"
        elif area == "waves":
            row["WaveId"] = f"WV-{rid}"
            row["IsDeleted"] = 0
            row["LastSeenUtc"] = "Thu, 05 Nov 2026 13:00:00 GMT"
        else:
            row["ClusterId"] = f"CL-{rid}"
            row["LastSeenUtc"] = "Thu, 05 Nov 2026 12:00:00 GMT"
    row.update(extra)
    return row


def _seed_empty_status_keys(by_key: dict) -> None:
    for area, statuses in OPEN_STATUS_FETCH.items():
        for status in statuses:
            by_key.setdefault((REPORT_IDS[area], status), [])


def test_reporting_api_provider_fetches_per_status_and_filters():
    by_key: dict[tuple[str, str], list[dict]] = {}
    # Shipments: mix achm open, demo, and shipped (shipped must drop client-side).
    by_key[(REPORT_IDS["shipments"], "Waved")] = [
        _achm_row("shipments", "Waved", 1),
        {"ShipmentStatus": "Waved", "Company": "DEMO", "RecId": 2, "ShipmentId": "X"},
        _achm_row("shipments", "Shipped", 3),  # if API ignores filter
    ]
    by_key[(REPORT_IDS["shipments"], "Open")] = [
        _achm_row("shipments", "Open", 4),
    ]
    for status in OPEN_STATUS_FETCH["loads"]:
        by_key[(REPORT_IDS["loads"], status)] = [
            _achm_row("loads", status, 10 + hash(status) % 50),
        ]
    for status in OPEN_STATUS_FETCH["work"]:
        by_key[(REPORT_IDS["work"], status)] = [
            _achm_row("work", status, 20 + hash(status) % 50),
        ]
    for status in OPEN_STATUS_FETCH["clusters"]:
        by_key[(REPORT_IDS["clusters"], status)] = [
            _achm_row("clusters", status, 30 + hash(status) % 50),
        ]
    for status in OPEN_STATUS_FETCH["waves"]:
        by_key[(REPORT_IDS["waves"], status)] = [
            _achm_row("waves", status, 40 + hash(status) % 50),
        ]

    client = _FakeReportClient(by_key)
    prov = ReportingApiWarehouseProvider(client, cache_seconds=60)
    ships = prov.get_open_shipments()
    assert {r["RecId"] for r in ships} == {1, 4}
    assert all(row_is_achm(r) for r in ships)

    open_calls = [
        (rid, p) for rid, p in client.calls
        if "DateFrom" not in p
    ]
    shipped_peer_calls = [
        (rid, p) for rid, p in client.calls
        if p.get("ShipmentStatus") == "Shipped" and "DateFrom" in p
    ]
    expected_open = sum(len(v) for v in OPEN_STATUS_FETCH.values())
    assert len(open_calls) == expected_open
    assert shipped_peer_calls, "expected DateFrom/DateTo shipped peer chunks"
    for report_id, params in client.calls:
        assert params["MaxRows"] == "10000"
        assert "ShipmentStatus" in params or any(k.endswith("Status") for k in params)
    wave_calls = [p for rid, p in open_calls if rid == REPORT_IDS["waves"]]
    assert len(wave_calls) == len(OPEN_STATUS_FETCH["waves"])
    assert {p["WaveStatus"] for p in wave_calls} == set(OPEN_STATUS_FETCH["waves"])
    assert "Released" not in {p["WaveStatus"] for p in wave_calls}

    summary = prov.tile_summary()
    assert summary["provider"] == "reporting_api"
    assert summary["using_sample_fallback"] is False
    assert summary["possibly_truncated"] is False
    assert summary["area_errors"] == {}
    assert summary["data_as_of"].endswith(" ET")
    by_key_tiles = {t["key"]: t for t in summary["tiles"]}
    assert by_key_tiles["waves"]["coming_soon"] is False
    assert by_key_tiles["waves"]["unavailable"] is False
    # Waves derived from kept shipment WaveIds (WV-1, WV-4).
    assert by_key_tiles["waves"]["total"] == 2
    assert by_key_tiles["due_dates"]["coming_soon"] is True


def test_reporting_api_provider_truncation_warning():
    by_key = {
        (REPORT_IDS["shipments"], "Open"): [
            _achm_row("shipments", "Open", i) for i in range(3)
        ],
    }
    _seed_empty_status_keys(by_key)
    override = {(REPORT_IDS["shipments"], "Open"): 10000}
    client = _FakeReportClient(by_key, row_count_override=override)
    prov = ReportingApiWarehouseProvider(client, cache_seconds=60)
    summary = prov.tile_summary()
    assert summary["possibly_truncated"] is True
    assert "shipments" in summary["truncated_areas"]
    by_key_tiles = {t["key"]: t for t in summary["tiles"]}
    assert by_key_tiles["shipments"]["possibly_truncated"] is True


def test_reporting_api_provider_falls_back_to_sample_when_every_area_fails():
    client = _FakeReportClient(fail=RuntimeError("boom from API"))
    prov = ReportingApiWarehouseProvider(client, cache_seconds=60)
    summary = prov.tile_summary()
    assert summary["using_sample_fallback"] is True
    assert summary["provider"] == "sample"
    assert "boom from API" in (summary["error_message"] or "")
    assert summary["area_errors"] == {}
    assert len(prov.get_open_shipments()) == 642
    assert len(prov.get_open_waves()) == 60


def test_reporting_api_provider_isolates_single_area_failure():
    by_key: dict[tuple[str, str], list[dict]] = {}
    _seed_empty_status_keys(by_key)
    rid = 1000
    for area in ("shipments", "loads", "work", "clusters"):
        for status in OPEN_STATUS_FETCH[area]:
            # No WaveId on shipments → wave table failure stays unavailable.
            row = _achm_row(area, status, rid)
            if area == "shipments":
                row["WaveId"] = ""
            by_key[(REPORT_IDS[area], status)] = [row]
            rid += 1

    client = _FakeReportClient(
        by_key,
        fail_report_ids={REPORT_IDS["waves"]: RuntimeError("waves 500")},
    )
    prov = ReportingApiWarehouseProvider(client, cache_seconds=60)
    summary = prov.tile_summary()
    assert summary["using_sample_fallback"] is False
    assert summary["provider"] == "reporting_api"
    assert summary["error_message"] is None
    assert "waves" in summary["area_errors"]
    assert "waves 500" in summary["area_errors"]["waves"]
    by_key_tiles = {t["key"]: t for t in summary["tiles"]}
    assert by_key_tiles["waves"]["unavailable"] is True
    assert "waves 500" in (by_key_tiles["waves"]["error_message"] or "")
    assert by_key_tiles["shipments"]["unavailable"] is False
    assert by_key_tiles["shipments"]["total"] == len(OPEN_STATUS_FETCH["shipments"])
    assert len(prov.get_open_shipments()) == len(OPEN_STATUS_FETCH["shipments"])
    assert prov.get_open_waves() == []


def test_reporting_api_derives_waves_when_wave_table_fails_but_shipments_have_wave_ids():
    by_key: dict[tuple[str, str], list[dict]] = {}
    _seed_empty_status_keys(by_key)
    by_key[(REPORT_IDS["shipments"], "Open")] = [
        _achm_row("shipments", "Open", 7, WaveId="WV-KEEP"),
    ]
    client = _FakeReportClient(
        by_key,
        fail_report_ids={REPORT_IDS["waves"]: RuntimeError("waves 500")},
    )
    prov = ReportingApiWarehouseProvider(client, cache_seconds=60)
    summary = prov.tile_summary()
    assert "waves" not in summary["area_errors"]
    waves = prov.get_open_waves()
    assert len(waves) == 1
    assert waves[0]["WaveId"] == "WV-KEEP"


def test_reporting_api_provider_cache_avoids_repeat_calls():
    by_key = {}
    for area, statuses in OPEN_STATUS_FETCH.items():
        for status in statuses:
            by_key[(REPORT_IDS[area], status)] = [
                _achm_row(area, status, 1),
            ]
    client = _FakeReportClient(by_key)
    prov = ReportingApiWarehouseProvider(client, cache_seconds=300)
    prov.get_open_shipments()
    first = len(client.calls)
    prov.get_open_loads()
    prov.get_open_waves()
    prov.tile_summary()
    assert len(client.calls) == first


def test_reporting_api_waves_filters_deleted_and_flags_unknown_status():
    by_key: dict[tuple[str, str], list[dict]] = {}
    _seed_empty_status_keys(by_key)
    # No open shipments → ghost filter skipped; Created/Held enrichment only.
    by_key[(REPORT_IDS["waves"], "Created")] = [
        _achm_row("waves", "Created", 1),
        _achm_row("waves", "Created", 2, IsDeleted=1),
        # Status filter ignored by API → open unrecognized status still kept.
        _achm_row("waves", "Executing", 3),
        _achm_row("waves", "Shipped", 4),
    ]
    client = _FakeReportClient(by_key)
    prov = ReportingApiWarehouseProvider(client, cache_seconds=60)
    waves = prov.get_open_waves()
    assert {r["RecId"] for r in waves} == {1, 3}
    summary = prov.tile_summary()
    assert summary["unrecognized_statuses"]["waves"] == ["Executing"]


def test_ghost_filter_hides_replaced_shipments_and_orphan_loads():
    from web.warehouse.ghost import filter_ghost_loads, filter_ghost_shipments

    # Ghost open shipment replaced by a later Shipped on the same order.
    ghost = _achm_row(
        "shipments", "Open", 10,
        OrderNum="SO-1",
        ShipmentId="SID-OLD",
        LoadId="LD-OLD",
        WaveId="WV-OLD",
        UpdatedUtc="2026-11-01 15:00:00",
        createdDateTime="2026-10-01 10:00:00",
    )
    # Real partial open shipment — newer sibling is older than its UpdatedUtc.
    real = _achm_row(
        "shipments", "Waved", 11,
        OrderNum="SO-2",
        ShipmentId="SID-00356003",
        LoadId="LD-REAL",
        WaveId="WV-REAL",
        UpdatedUtc="2026-11-10 12:00:00",
        createdDateTime="2026-11-10 08:00:00",
    )
    shipped_replace = _achm_row(
        "shipments", "Shipped", 12,
        OrderNum="SO-1",
        ShipmentId="SID-NEW",
        LoadId="LD-NEW",
        WaveId="WV-NEW",
        createdDateTime="2026-11-05 12:00:00",  # after ghost UpdatedUtc (ET→UTC)
        UpdatedUtc="2026-11-05 17:00:00",
    )
    older_sibling = _achm_row(
        "shipments", "Shipped", 13,
        OrderNum="SO-2",
        ShipmentId="SID-EARLIER",
        LoadId="LD-EARLIER",
        WaveId="WV-EARLIER",
        createdDateTime="2026-11-09 10:00:00",  # before real UpdatedUtc
        UpdatedUtc="2026-11-09 15:00:00",
    )
    peers = [ghost, real, shipped_replace, older_sibling]
    kept, hidden = filter_ghost_shipments([ghost, real], peers)
    assert hidden == 1
    assert [r["ShipmentId"] for r in kept] == ["SID-00356003"]

    ghost_load = _achm_row(
        "loads", "Open", 20,
        OrderNum="SO-1",
        LoadId="LD-OLD",
        UpdatedUtc="2026-11-01 15:00:00",
    )
    orphan_load = _achm_row(
        "loads", "Open", 21,
        OrderNum="SO-9",
        LoadId="LD-ORPHAN",
        UpdatedUtc="2026-11-10 12:00:00",
    )
    real_load = _achm_row(
        "loads", "Waved", 22,
        OrderNum="SO-2",
        LoadId="LD-REAL",
        # Last-changed after the kept shipment's Eastern created clock.
        UpdatedUtc="2026-11-10T20:00:00Z",
    )
    kept_loads, hidden_loads = filter_ghost_loads(
        [ghost_load, orphan_load, real_load],
        peer_shipments=peers,
        kept_shipments=kept,
    )
    assert hidden_loads == 2
    assert [r["LoadId"] for r in kept_loads] == ["LD-REAL"]


def test_reporting_api_applies_ghost_filter_with_shipped_peers():
    by_key: dict[tuple[str, str], list[dict]] = {}
    _seed_empty_status_keys(by_key)
    by_key[(REPORT_IDS["shipments"], "Open")] = [
        _achm_row(
            "shipments", "Open", 10,
            OrderNum="SO-1",
            ShipmentId="SID-OLD",
            LoadId="LD-OLD",
            WaveId="WV-OLD",
            UpdatedUtc="2026-11-01T15:00:00Z",
            createdDateTime="2026-10-01 10:00:00",
        ),
        _achm_row(
            "shipments", "Open", 11,
            OrderNum="SO-2",
            ShipmentId="SID-REAL",
            LoadId="LD-REAL",
            WaveId="WV-REAL",
            UpdatedUtc="2026-11-10T12:00:00Z",
            createdDateTime="2026-11-10 08:00:00",
        ),
    ]
    by_key[(REPORT_IDS["loads"], "Open")] = [
        _achm_row(
            "loads", "Open", 20,
            OrderNum="SO-1",
            LoadId="LD-OLD",
            UpdatedUtc="2026-11-01T15:00:00Z",
        ),
        _achm_row(
            "loads", "Open", 21,
            OrderNum="SO-2",
            LoadId="LD-REAL",
            UpdatedUtc="2026-11-10T20:00:00Z",
        ),
    ]
    by_key[(REPORT_IDS["waves"], "Created")] = [
        _achm_row("waves", "Created", 30, WaveId="WV-OLD"),
        _achm_row("waves", "Created", 31, WaveId="WV-REAL"),
        _achm_row("waves", "Created", 32, WaveId="WV-ORPHAN"),
    ]
    shipped_rows = [
        _achm_row(
            "shipments", "Shipped", 12,
            OrderNum="SO-1",
            ShipmentId="SID-NEW",
            LoadId="LD-NEW",
            WaveId="WV-NEW",
            createdDateTime="2026-11-05 12:00:00",
            UpdatedUtc="2026-11-05T17:00:00Z",
        ),
    ]
    client = _FakeReportClient(by_key, shipped_rows=shipped_rows)
    prov = ReportingApiWarehouseProvider(client, cache_seconds=60)
    summary = prov.tile_summary()
    assert summary["hidden_counts"]["shipments"] == 1
    assert summary["hidden_counts"]["loads"] == 1
    assert summary["hidden_counts"]["waves"] >= 1
    ships = prov.get_open_shipments()
    assert [r["ShipmentId"] for r in ships] == ["SID-REAL"]
    loads = prov.get_open_loads()
    assert [r["LoadId"] for r in loads] == ["LD-REAL"]
    wave_ids = {r["WaveId"] for r in prov.get_open_waves()}
    assert wave_ids == {"WV-REAL"}
    by_key_tiles = {t["key"]: t for t in summary["tiles"]}
    assert by_key_tiles["shipments"]["hidden_count"] == 1
    assert by_key_tiles["shipments"]["ghost_filter_warning"] is None


def test_reporting_api_skips_ghost_filter_when_shipped_peers_fail():
    by_key: dict[tuple[str, str], list[dict]] = {}
    _seed_empty_status_keys(by_key)
    by_key[(REPORT_IDS["shipments"], "Open")] = [
        _achm_row("shipments", "Open", 10, OrderNum="SO-1", ShipmentId="SID-OLD"),
    ]
    client = _FakeReportClient(
        by_key,
        fail_shipped_peers=RuntimeError("shipped peers down"),
    )
    prov = ReportingApiWarehouseProvider(client, cache_seconds=60)
    summary = prov.tile_summary()
    assert summary["using_sample_fallback"] is False
    assert "Ghost filter skipped" in (summary["ghost_filter_warnings"].get("shipments") or "")
    assert summary["hidden_counts"] == {}
    assert len(prov.get_open_shipments()) == 1
    by_key_tiles = {t["key"]: t for t in summary["tiles"]}
    assert "Ghost filter skipped" in (by_key_tiles["shipments"]["ghost_filter_warning"] or "")


def test_wh_dashboard_live_area_error_renders_unavailable(tmp_path):
    by_key: dict[tuple[str, str], list[dict]] = {}
    _seed_empty_status_keys(by_key)
    for status in OPEN_STATUS_FETCH["shipments"]:
        by_key[(REPORT_IDS["shipments"], status)] = [
            _achm_row("shipments", status, 1, WaveId=""),
        ]
    fake = _FakeReportClient(
        by_key,
        fail_report_ids={REPORT_IDS["waves"]: RuntimeError("waves down")},
    )
    app = create_app(_cfg(tmp_path))
    migrate(app.config["DB"])
    app.config["WH_DASHBOARD_PROVIDER"] = ReportingApiWarehouseProvider(
        fake, cache_seconds=60
    )
    client = app.test_client()
    _login(client, app)
    overview = client.get("/whdashboard")
    assert overview.status_code == 200
    body = overview.get_data(as_text=True)
    assert "Unavailable" in body
    assert "waves down" in body
    assert "SAMPLE DATA" not in body
    assert "live" in body
    detail = client.get("/whdashboard/waves")
    assert detail.status_code == 200
    detail_body = detail.get_data(as_text=True)
    assert "Unavailable" in detail_body
    assert "waves down" in detail_body
    assert "SAMPLE DATA" not in detail_body
    ships = client.get("/whdashboard/shipments")
    assert ships.status_code == 200
    ships_body = ships.get_data(as_text=True)
    assert "Unavailable" not in ships_body
    assert "SHP-1" in ships_body or "1 open" in ships_body
