"""Cost-anomaly detection over the report's 7-day window.

Everything is judged against the service's OWN recent history rather than a fixed
ceiling: a ₹2L line that always costs ₹2L is not news, while a ₹20k line that
usually costs ₹3k is. Three conditions must all hold, so a single noisy day cannot
raise an alert on its own:

  * the rise clears an absolute floor      (a 400% jump on ₹20 is trivia)
  * the rise clears a percentage floor     (a 3% wobble on a huge line is noise)
  * today exceeds baseline + N sigma       (a service that swings daily needs a
                                            bigger swing than one that is flat)

The baseline is the mean of the six days before the target day. Detection runs at
two grains: each service line, and each bucket total (GCP / AWS / Maps / Data and
Tools), because a broad creep across many small lines never trips a per-line floor.
"""

import statistics

import money

# Cloud key -> the four buckets the dashboard and the Slack digest report.
BUCKETS = {"GCP": "GCP", "AWS": "AWS", "GMP": "Maps",
           "VENDOR": "Data and Tools", "EXOTEL": "Data and Tools"}
BUCKET_ORDER = ["GCP", "AWS", "Maps", "Data and Tools"]


def bucket_of(section: dict) -> str:
    return BUCKETS.get(section["cloud"], section["cloud"])


def _judge(history: list[float], today: float, min_abs: float, min_pct: float,
           sigma: float) -> dict | None:
    """Return {baseline, delta, pct} when `today` is anomalous against `history`."""
    # Days with no data (a vendor export gap) are zeros in the window; counting
    # them would drag the baseline down and flag a normal day as a spike.
    seen = [v for v in history if v > 0]
    if len(seen) < 3:
        return None
    baseline = sum(seen) / len(seen)
    delta = today - baseline
    pct = delta / baseline * 100.0
    noise = statistics.pstdev(seen)
    if delta >= min_abs and pct >= min_pct and today > baseline + sigma * noise:
        return {"baseline": baseline, "delta": delta, "pct": pct}
    return None


def detect(cfg: dict, report: dict) -> list[dict]:
    """Anomalies for the report's target day, largest rupee impact first.

    Each item: {kind: "bucket"|"service", bucket, account, service, today,
    baseline, delta, pct}. Empty list when everything is within its normal range.
    """
    to_report = lambda sec: money.rate(cfg, sec["currency"], cfg["report_currency"])
    found: list[dict] = []
    daily: dict[str, list[float]] = {}

    for sec in report["sections"]:
        factor = to_report(sec)
        bucket = bucket_of(sec)
        series = [v * factor for v in sec["daily_totals"]]
        acc = daily.setdefault(bucket, [0.0] * len(series))
        daily[bucket] = [a + b for a, b in zip(acc, series)]

        for row in sec["rows"]:
            by_day = [v * factor for v in row["by_day"]]
            hit = _judge(by_day[:-1], by_day[-1], cfg["anomaly_min_abs"],
                         cfg["anomaly_min_pct"], cfg["anomaly_sigma"])
            if hit:
                found.append({"kind": "service", "bucket": bucket, "account": sec["label"],
                              "service": row["service"], "today": by_day[-1], **hit})

    for bucket, series in daily.items():
        hit = _judge(series[:-1], series[-1], cfg["anomaly_bucket_min_abs"],
                     cfg["anomaly_bucket_min_pct"], cfg["anomaly_sigma"])
        if hit:
            found.append({"kind": "bucket", "bucket": bucket, "account": None,
                          "service": None, "today": series[-1], **hit})

    found.sort(key=lambda a: a["delta"], reverse=True)
    return found
