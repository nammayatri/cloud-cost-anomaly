"""The compact daily Slack digest's thread messages.

The root message (the budget table) is built in slack.py. This module builds the
two replies that go under it, both as plain mrkdwn text:

  1. biggest increases and decreases inside each bucket, in ONE long message;
  2. the anomaly alert, only when something tripped (see anomaly.py).

Movers are ranked by rupees moved, not percent: a 400% jump on a ₹20 line is
trivia, a 12% rise on the biggest line is what is worth chasing.
"""

import anomaly
import money

TOP_N = 3
_MAX_ALERTS = 10


def _account(section: dict) -> str:
    """Billing-project suffix is an implementation detail for Maps; keep the rest."""
    label = section["label"]
    if section["cloud"] != "GMP":
        return label
    return label.replace("GMP ", "", 1).strip() or "Maps"


def _movers(report: dict) -> dict[str, list[dict]]:
    by_bucket: dict[str, list[dict]] = {b: [] for b in anomaly.BUCKET_ORDER}
    for sec in report["sections"]:
        for row in sec["rows"]:
            delta = row["today_report"] - row["yesterday_report"]
            if delta:
                by_bucket.setdefault(anomaly.bucket_of(sec), []).append({
                    "delta": delta, "service": row["service"], "account": _account(sec),
                    "today": row["today_report"], "prev": row["yesterday_report"],
                    "pct": row["dod_pct"]})
    return by_bucket


def _pct(p) -> str:
    if p is None:
        return ""
    return "new" if p == float("inf") else f"{p:+.0f}%"


def _line(cfg: dict, emoji: str, m: dict) -> str:
    sign = "+" if m["delta"] > 0 else "-"
    return (f"{emoji} {m['service']} _({m['account']})_ — {money.fmt(cfg, m['today'])} "
            f"from {money.fmt(cfg, m['prev'])}, *{sign}{money.fmt(cfg, abs(m['delta']))}* "
            f"({_pct(m['pct'])})")


def movers_message(cfg: dict, report: dict) -> str:
    """One message: for every bucket, its biggest increases then biggest decreases."""
    out = [f"*Biggest movers vs the previous day — {report['date'].isoformat()}*"]
    for bucket, items in _movers(report).items():
        ups = sorted((m for m in items if m["delta"] > 0), key=lambda m: -m["delta"])[:TOP_N]
        downs = sorted((m for m in items if m["delta"] < 0), key=lambda m: m["delta"])[:TOP_N]
        if not ups and not downs:
            continue
        out.append(f"\n*{bucket}*")
        out += [_line(cfg, ":small_red_triangle:", m) for m in ups] or ["_no increases_"]
        out += [_line(cfg, ":small_red_triangle_down:", m) for m in downs] or ["_no decreases_"]
    return "\n".join(out)


def anomaly_message(cfg: dict, report: dict, found: list[dict], mention: str, link: str) -> str:
    """The alert. Tagged, because an anomaly is the one thing here worth a ping."""
    head = f":rotating_light: *Cost anomaly — {report['date'].isoformat()}*"
    if mention:
        head += f"  {mention}"
    lines = [head]
    for a in found[:_MAX_ALERTS]:
        what = (f"*{a['bucket']}* total" if a["kind"] == "bucket"
                else f"*{a['service']}* _({a['account']})_")
        lines.append(f"• {what} — {money.fmt(cfg, a['today'])} vs usual "
                     f"{money.fmt(cfg, a['baseline'])} (6-day avg), "
                     f"*+{money.fmt(cfg, a['delta'])}* ({a['pct']:+.0f}%)")
    if len(found) > _MAX_ALERTS:
        lines.append(f"_…and {len(found) - _MAX_ALERTS} more — see the dashboard_")
    if link:
        lines.append(f"<{link}|Open in Control Center>")
    return "\n".join(lines)
