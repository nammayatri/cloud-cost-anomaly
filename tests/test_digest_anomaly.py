import datetime as dt
import json
from unittest import mock

import anomaly
import collect
import digest
import slack
from tests.factories import frames

CFG = {"report_currency": "INR", "currency": "INR", "usd_inr_rate": 96.0,
       "monthly_budgets": {"GCP": 3_000_000}, "projection_days": 30, "mention": "U1,U2",
       "anomaly_min_abs": 10000.0, "anomaly_min_pct": 50.0, "anomaly_bucket_min_abs": 25000.0,
       "anomaly_bucket_min_pct": 25.0, "anomaly_sigma": 2.0,
       "control_center_dashboard": "https://cc.example/analytics/executive-cost",
       "slack_bot_token": "x", "slack_channel_id": "C1"}
TARGET = dt.date(2026, 9, 16)


def _report(today_compute, today_storage=1000.0):
    usage = {}
    for i in range(6, 0, -1):
        usage[TARGET - dt.timedelta(days=i)] = {"Compute Engine": 50000.0 + i * 10, "Storage": 1000.0}
    usage[TARGET] = {"Compute Engine": today_compute, "Storage": today_storage}
    s = collect._build_section(CFG, "GCP ny-prod", "GCP", "INR", frames(usage), TARGET)
    return {"date": TARGET, "sections": [s], "gmp_apis": None, "rides": None,
            "totals": collect._totals(CFG, [s])}


def test_normal_day_raises_nothing():
    assert anomaly.detect(CFG, _report(50100.0)) == []


def test_spike_is_flagged_at_service_and_bucket_level():
    found = anomaly.detect(CFG, _report(120000.0))
    kinds = {(a["kind"], a["service"]) for a in found}
    assert ("service", "Compute Engine") in kinds
    assert ("bucket", None) in kinds
    top = found[0]
    assert round(top["delta"]) == 69965 and top["bucket"] == "GCP"


def test_small_absolute_jump_is_ignored_even_at_huge_percent():
    # Storage 1,000 -> 6,000 is +500% but only ₹5,000.
    assert anomaly.detect(CFG, _report(50000.0, today_storage=6000.0)) == []


def test_data_gaps_do_not_fake_a_baseline():
    report = _report(50000.0)
    row = report["sections"][0]["rows"][0]
    row["by_day"] = [0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 50000.0]
    assert [a for a in anomaly.detect(CFG, report) if a["kind"] == "service"] == []


def test_movers_message_groups_by_bucket_with_increases_and_decreases():
    text = digest.movers_message(CFG, _report(120000.0))
    assert "*GCP*" in text and "Compute Engine" in text and "+₹69,990" in text


def test_anomaly_message_tags_and_links():
    report = _report(120000.0)
    text = digest.anomaly_message(CFG, report, anomaly.detect(CFG, report), "<@U1> <@U2>", "http://l")
    assert "<@U1>" in text and "Compute Engine" in text and "http://l" in text


def test_dashboard_link_pins_the_day():
    assert slack.dashboard_link(CFG, TARGET) == \
        "https://cc.example/analytics/executive-cost?from=2026-09-16&to=2026-09-16"
    assert slack.dashboard_link({"control_center_dashboard": None}, TARGET) == ""


def _post(report):
    with mock.patch.object(slack, "WebClient") as wc, \
            mock.patch.object(slack, "_upload_id", return_value="F1"), \
            mock.patch.object(slack.image_render, "render", return_value="/tmp/x.png"), \
            mock.patch.object(slack, "_post_blocks", return_value={"channel": "C1", "ts": "1.0"}) as root:
        slack.post(CFG, report, "/tmp/wb.xlsx")
    return wc.return_value.chat_postMessage.call_args_list, root


def test_quiet_day_posts_root_plus_one_reply():
    replies, root = _post(_report(50100.0))
    assert len(replies) == 1
    assert "U1" in json.dumps(root.call_args.kwargs["blocks"])


def test_anomaly_day_posts_root_plus_two_replies_in_one_thread():
    replies, _ = _post(_report(120000.0))
    assert len(replies) == 2
    assert all(c.kwargs["thread_ts"] == "1.0" for c in replies)
    assert "Cost anomaly" in replies[1].kwargs["text"]
