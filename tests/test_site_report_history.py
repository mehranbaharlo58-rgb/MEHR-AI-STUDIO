from __future__ import annotations

import pytest

from mehr_ai_studio.site_report_history import SiteReportHistory


def _result():
    return {
        "ok": True,
        "report_date": "2026-12-06",
        "project_name": "پروژه",
        "markdown": "# گزارش",
    }


def _payload():
    return {"site_location": "گرگان", "project_name": "پروژه"}


def test_history_round_trip_survives_store_reopen(tmp_path):
    path = tmp_path / "reports.sqlite3"
    saved = SiteReportHistory(path).save(_result(), _payload())
    reopened = SiteReportHistory(path)
    loaded = reopened.get(saved["report_id"])

    assert loaded is not None
    assert loaded["markdown"] == "# گزارش"
    assert loaded["payload"] == _payload()
    assert reopened.list_recent()[0]["report_id"] == saved["report_id"]


def test_history_list_limit_is_bounded(tmp_path):
    history = SiteReportHistory(tmp_path / "reports.sqlite3")
    with pytest.raises(ValueError):
        history.list_recent(0)
    with pytest.raises(ValueError):
        history.list_recent(101)
    with pytest.raises(ValueError):
        history.list_recent(True)


def test_history_does_not_save_failed_or_incomplete_result(tmp_path):
    history = SiteReportHistory(tmp_path / "reports.sqlite3")
    with pytest.raises(ValueError):
        history.save({"ok": False}, _payload())
    with pytest.raises(ValueError):
        history.save({"ok": True, "markdown": ""}, _payload())
    assert history.list_recent() == []


def test_history_unknown_and_oversized_ids_return_none(tmp_path):
    history = SiteReportHistory(tmp_path / "reports.sqlite3")
    assert history.get("missing") is None
    assert history.get("x" * 65) is None
