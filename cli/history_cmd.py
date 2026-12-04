import json as jsonlib
import time

import typer
from rich.text import Text

BLOCKS = " ▁▂▃▄▅▆▇█"
HEIGHT = 8


def _fmt(v: float, unit: str) -> str:
    if unit == "B/s":
        for u in ("B/s", "KB/s", "MB/s", "GB/s"):
            if v < 1024:
                return f"{v:.1f} {u}"
            v /= 1024
        return f"{v:.1f} TB/s"
    return f"{v:.1f}{unit}"


def draw(vals: list[float], ymax: float) -> list[str]:
    """Bar chart made of block characters. Returns HEIGHT rows, top row first."""
    eighths = [max(0, min(HEIGHT * 8, round(v / ymax * HEIGHT * 8))) for v in vals]
    rows = []
    for r in range(HEIGHT - 1, -1, -1):
        rows.append("".join(BLOCKS[max(0, min(8, e - r * 8))] for e in eighths))
    return rows


def register(app, get, console):
    @app.command()
    def history(
        metric: str = typer.Argument("cpu", help="cpu, memory, swap, load, disk, net_in, net_out"),
        rng: str = typer.Option("1h", "--range", "-r", help="30m, 6h, 24h, 7d ..."),
        json: bool = typer.Option(False, "--json"),
    ):
        """Graph of a metric over time, drawn in the terminal."""
        width = max(20, min(console.width - 14, 200))
        d = get("/api/history", {"metric": metric, "range": rng, "points": width})
        if json:
            print(jsonlib.dumps(d, indent=2))
            return
        pts = d["points"]
        if len(pts) < 2:
            console.print("[yellow]Not enough data yet.[/yellow] A sample is saved every 30 seconds, "
                          "try again in a minute or two.")
            return
        vals, unit = [p["v"] for p in pts], d["unit"]
        top = max(vals)
        ymax = min(100.0, max(10.0, top * 1.25)) if unit == "%" else max(top * 1.1, 0.001)
        rows = draw(vals, ymax)
        console.print(f"[bold]{metric}[/bold] over the last {rng}   "
                      f"min {_fmt(d['min'], unit)}  avg {_fmt(d['avg'], unit)}  max {_fmt(d['max'], unit)}")
        labels = {0: _fmt(ymax, unit), HEIGHT - 1: _fmt(0, unit)}
        for i, row in enumerate(rows):
            console.print(Text(f"{labels.get(i, ''):>9} │{row}", style="cyan"), no_wrap=True, overflow="crop")
        fmt = "%m-%d %H:%M" if d["bucket_seconds"] * width >= 86400 else "%H:%M"
        left, right = (time.strftime(fmt, time.gmtime(pts[i]["t"])) for i in (0, -1))
        pad = max(1, len(vals) - len(left) - len(right))
        console.print(f"{'':>9} └{left}{' ' * pad}{right}   (UTC)")