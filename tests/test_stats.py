from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from verkehrszaehler.config import load_config
from verkehrszaehler.events import (
    HornEvent,
    OperationTick,
    RejectedToneEvent,
    VehicleEvent,
)
from verkehrszaehler.stats.aggregator import Aggregator
from verkehrszaehler.stats.report import (
    build_report,
    percentile_from_hist,
    share_above,
    to_records,
)
from verkehrszaehler.stats.store import StatsStore
from verkehrszaehler.timeutil import interval_start

TZ = ZoneInfo("Europe/Berlin")


def ts(text: str) -> float:
    return datetime.fromisoformat(text).timestamp()


def test_interval_start_local_and_dst():
    assert interval_start(ts("2026-12-11T11:29:59+01:00"), 15, TZ) == "2026-12-11T11:15:00+01:00"
    assert interval_start(ts("2026-07-01T00:07:00+02:00"), 60, TZ) == "2026-07-01T00:00:00+02:00"
    # Rückstellung Ende Oktober: 02:30 gibt es zweimal, Offset unterscheidet
    a = interval_start(ts("2026-10-25T02:30:00+02:00"), 15, TZ)
    b = interval_start(ts("2026-10-25T02:30:00+01:00"), 15, TZ)
    assert a != b and a.endswith("+02:00") and b.endswith("+01:00")


def test_percentiles_from_histogram():
    hist = {40: 50, 45: 30, 50: 20}  # 100 Fahrzeuge
    assert percentile_from_hist(hist, 5, 0.5) == pytest.approx(45.0)
    assert percentile_from_hist(hist, 5, 0.85) == pytest.approx(51.25)
    assert share_above(hist, 5, 50) == pytest.approx(0.20)
    assert share_above(hist, 5, 47.5) == pytest.approx(0.35)
    assert percentile_from_hist({}, 5, 0.85) is None


def test_aggregate_store_report_roundtrip(tmp_path):
    cfg = load_config()
    agg = Aggregator(cfg.storage, TZ)
    t = ts("2026-12-11T08:05:00+01:00")
    for i, v in enumerate([42, 48, 51, 55, 38]):
        agg.add(VehicleEvent(t + i * 60, "richtung_a", "pkw", float(v), 4.5, 20))
    agg.add(VehicleEvent(t + 30, "richtung_b", "lkw_bus", None, 9.0, 20))
    agg.add(HornEvent(t + 100, 0.5, -20.0, 420.0))
    agg.add(RejectedToneEvent(t + 200, 12.0))
    agg.add(OperationTick(t + 10, "video", 600.0, 7200))
    agg.add(OperationTick(t + 10, "audio", 900.0))

    db = tmp_path / "s.sqlite"
    store = StatsStore(db, "Test", 15)
    snap = agg.drain()
    store.write(snap)
    store.write(snap)  # zweites Schreiben addiert (Upsert)
    store.close()

    ro = StatsStore(db, readonly=True)
    assert ro.meta()["site_name"] == "Test"
    rows = build_report(ro, "hour")
    assert len(rows) == 1
    r = rows[0]
    assert r.vehicles == 12
    assert r.count_by_dir == {"richtung_a": 10, "richtung_b": 2}
    assert r.speed_n == 10
    assert r.speed_mean == pytest.approx(46.8)
    assert r.speed_max == 55
    assert r.horns == 2 and r.rejected == 2
    header, recs = to_records(rows, "hour", 15, 5.0, 50)
    rec = recs[0]
    assert rec["abdeckung_video_pct"] == pytest.approx(100 * 1200 / 3600, abs=0.1)
    assert rec["anteil_ueber_50_pct"] == pytest.approx(40.0)
    assert "fahrzeuge_richtung_a" in header and "klasse_lkw_bus" in header
    only_b = build_report(ro, "total", direction="richtung_b")
    assert only_b[0].vehicles == 2
    ro.close()


def test_single_events_optional(tmp_path):
    cfg = load_config(overrides={"storage": {"store_single_events": True}})
    agg = Aggregator(cfg.storage, TZ)
    agg.add(VehicleEvent(ts("2026-12-11T08:05:00+01:00"), "a", "pkw", 33.0, 4.0, 10))
    store = StatsStore(tmp_path / "e.sqlite")
    store.write(agg.drain())
    assert store.conn.execute("SELECT count(*) FROM events").fetchone()[0] == 1
    store.close()
