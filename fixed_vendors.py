"""Fixed-cost vendors: monthly amounts read from cost_budget (account='fixed').

Some vendors charge a flat monthly fee — no API to poll, no per-unit pricing.
Their config lives in cost_budget alongside the budget targets, distinguished by
account='fixed'. The carry-forward logic is the same: a row entered for month M
applies to every month after M until a newer row replaces it.

The cron divides each vendor's monthly amount by the number of days in the target
month, producing one cost_daily row per vendor per day — identical in shape to
what the cloud providers and Exotel write. The Control Center picks them up
without any change on its side.
"""

import calendar
import json
import logging
import urllib.parse
import urllib.request
from datetime import date

log = logging.getLogger("cost-anomaly.fixed-vendors")

_TIMEOUT = 30


def configured(cfg: dict) -> bool:
    return bool(cfg.get("cost_ch_host") and cfg.get("cost_ch_user")
                and cfg.get("cost_ch_password"))


def fetch_config(cfg: dict, day: date) -> list[dict]:
    """Active fixed vendors as of `day`, with carry-forward.

    Returns [{cost_head, monthly_inr}] — one entry per vendor whose most recent
    cost_budget row (account='fixed', month <= day) is non-zero.
    """
    db = cfg.get("cost_ch_database", "cost_analytics")
    budget_table = cfg.get("cost_ch_budget_table", "cost_budget")
    query = (
        f"SELECT cost_head, argMax(budget_inr, month) AS monthly_inr "
        f"FROM {db}.{budget_table} FINAL "
        f"WHERE account = 'fixed' AND type = {{vtype:String}} "
        f"AND month <= {{month:Date}} "
        f"GROUP BY cost_head "
        f"HAVING monthly_inr > 0 "
        f"FORMAT JSONEachRow"
    )
    month_start = day.replace(day=1)
    qs = urllib.parse.urlencode({
        "query": query,
        "param_vtype": cfg.get("fixed_vendor_type", "Data and Tools"),
        "param_month": month_start.isoformat(),
    })
    scheme = "https" if cfg.get("cost_ch_secure") else "http"
    url = f"{scheme}://{cfg['cost_ch_host']}:{cfg.get('cost_ch_port', 8123)}/?{qs}"
    req = urllib.request.Request(url, headers={
        "X-ClickHouse-User": cfg["cost_ch_user"],
        "X-ClickHouse-Key": cfg["cost_ch_password"],
    })
    resp = urllib.request.urlopen(req, timeout=_TIMEOUT)
    out = []
    for line in resp.read().decode().splitlines():
        if not line.strip():
            continue
        row = json.loads(line)
        out.append({
            "cost_head": row["cost_head"],
            "monthly_inr": float(row["monthly_inr"]),
        })
    return out


def daily_rows(cfg: dict, day: date) -> list[dict]:
    """One priced row per fixed vendor for `day`.

    Returns [{cost_head, service, cost, units}] — same shape as
    vendor_billing.price_units and exotel_billing.fetch_day, so store.py can
    wrap them with _row() identically.
    """
    if not configured(cfg):
        return []
    try:
        vendors = fetch_config(cfg, day)
    except Exception as e:
        log.warning("Fixed vendor config read for %s failed: %s", day, e)
        return []
    if not vendors:
        return []
    days_in_month = calendar.monthrange(day.year, day.month)[1]
    rows = []
    for v in vendors:
        daily_cost = v["monthly_inr"] / days_in_month
        rows.append({
            "cost_head": v["cost_head"],
            "service": v["cost_head"],
            "cost": round(daily_cost, 6),
            "units": None,
        })
    return rows
