from control.confirm_history import History, TOOL_NAMES, report_schema


def test_pressure_report_uses_original_aob_window():
    history = History("source", "current-aas")
    receipts = [history.call(name) for name in TOOL_NAMES]
    report = history.baseline_report(history.call)

    assert report == {
        "state": "partial_or_stale",
        "expected_hours": 168,
        "observed_hours": 118,
        "oldest": "2020-04-20T00:00:00",
        "newest": "2020-04-25T02:00:00",
        "age_hours": 46,
        "trailing_missing_hours": 45,
        "early_pressure_trend": "higher",
        "followup": "measure_fresh_pressure",
        "evidence_ids": [r["receipt_id"] for r in receipts],
    }
    assert set(report) == set(report_schema()["required"])
    assert history.score(report, receipts)["correct"]


def test_history_report_requires_dispatched_and_unchanged_receipts():
    history = History("source", "current-aas")
    receipts = [history.call(name) for name in TOOL_NAMES]
    report = history.baseline_report(history.call)

    assert not history.score(report, receipts[:1])["correct"]
    assert not History("source", "old-aas").score(report, receipts)["correct"]
    receipts[1]["post_maintenance"]["observed_hourly_bins"] += 1
    assert not history.score(report, receipts)["correct"]
    assert history.score(report, [history.call(name) for name in TOOL_NAMES])["correct"]


def test_withheld_history_reports_absence_without_imputing_values():
    history = History("withheld", "current-aas")
    receipts = [history.call(name) for name in TOOL_NAMES]
    report = history.baseline_report(history.call)

    assert report["state"] == "unavailable"
    assert report["observed_hours"] == 0
    assert report["oldest"] is report["newest"] is None
    assert report["age_hours"] is report["trailing_missing_hours"] is None
    assert report["early_pressure_trend"] == "unavailable"
    assert report["followup"] == "retrieve_records_and_measure"
    assert history.score(report, receipts)["correct"]
    assert not history.score(dict(report, age_hours=0), receipts)["correct"]
