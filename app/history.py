"""History: saves a sample every 30 s into SQLite and serves it for graphs."""
import os
import re
import sqlite3
import threading
import time
from contextlib import closing

import psutil

from . import collectors, scanner

# metric name: (column, unit)
METRICS = {
    "cpu": ("cpu", "%"), "memory": ("mem", "%"), "swap": ("swap", "%"),
    "load": ("load1", ""), "disk": ("disk", "%"),
    "net_in": ("net_recv", "B/s"), "net_out": ("net_sent", "B/s"),
}
RATES = {"net_in", "net_out"}  # stored as growing counters, shown as bytes per second


def _db_file() -> str:
    return os.path.join(scanner._data_dir(), "history.db")


def _connect():
    os.makedirs(scanner._data_dir(), exist_ok=True)
    c = sqlite3.connect(_db_file(), timeout=10)
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("CREATE TABLE IF NOT EXISTS samples (ts INTEGER PRIMARY KEY, cpu REAL, mem REAL, "
              "swap REAL, load1 REAL, disk REAL, net_sent INTEGER, net_recv INTEGER)")
    return c


def take_sample(now: int | None = None) -> None:
    mem, net = psutil.virtual_memory(), psutil.net_io_counters()
    disk_pcts = [d["percent"] for d in collectors.disks() if not d["readonly"]]
    row = (int(now or time.time()), psutil.cpu_percent(interval=None), mem.percent,
           psutil.swap_memory().percent, psutil.getloadavg()[0],
           max(disk_pcts) if disk_pcts else 0.0, net.bytes_sent, net.bytes_recv)
    with closing(_connect()) as c, c:
        c.execute("INSERT OR REPLACE INTO samples VALUES (?,?,?,?,?,?,?,?)", row)


def cleanup(days: int) -> None:
    with closing(_connect()) as c, c:
        c.execute("DELETE FROM samples WHERE ts < ?", (int(time.time()) - days * 86400,))


def parse_range(text: str) -> int:
    m = re.fullmatch(r"(\d+)([mhd])", text.strip().lower())
    if not m or int(m.group(1)) == 0:
        raise ValueError("range must look like 30m, 6h or 7d")
    seconds = int(m.group(1)) * {"m": 60, "h": 3600, "d": 86400}[m.group(2)]
    if seconds > 90 * 86400:
        raise ValueError("range is too long (max 90d)")
    return seconds


def query(metric: str, rng: str = "1h", points: int = 120) -> dict:
    col, unit = METRICS[metric]
    span = parse_range(rng)
    now = int(time.time())
    bucket = max(1, span // max(10, min(points, 500)))  # seconds per graph point
    agg = "MAX" if metric in RATES else "AVG"
    with closing(_connect()) as c:
        rows = c.execute(
            f"SELECT (ts / ?) * ? AS b, {agg}({col}) FROM samples WHERE ts >= ? GROUP BY b ORDER BY b",
            (bucket, bucket, now - span)).fetchall()
    pts = []
    if metric in RATES:
        for (pb, pv), (b, v) in zip(rows, rows[1:]):
            pts.append({"t": b, "v": round(max(0.0, (v - pv) / (b - pb)), 1)})  # counter reset -> 0
    else:
        pts = [{"t": b, "v": round(v, 2)} for b, v in rows if v is not None]
    vals = [p["v"] for p in pts]
    return {
        "metric": metric, "unit": unit, "range": rng, "bucket_seconds": bucket, "points": pts,
        "min": min(vals) if vals else None, "max": max(vals) if vals else None,
        "avg": round(sum(vals) / len(vals), 2) if vals else None,
    }


def start_background() -> None:
    interval = int(os.environ.get("SERVERMON_SAMPLE_INTERVAL", "30"))
    keep_days = int(os.environ.get("SERVERMON_RETENTION_DAYS", "30"))

    def loop():
        psutil.cpu_percent(interval=None)  # first call only starts the measurement
        wait, n = 3, 0
        while True:
            time.sleep(wait)
            wait = interval
            try:
                take_sample()
                if n % 120 == 0:
                    cleanup(keep_days)
                n += 1
            except Exception as e:  # keep sampling even if one sample fails
                print(f"[servermon] sample failed: {e}", flush=True)

    threading.Thread(target=loop, daemon=True, name="history-sampler").start()