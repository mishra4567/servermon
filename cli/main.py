import json as jsonlib
import os
import time

import httpx
import typer
from rich.console import Console
from rich.table import Table
from . import alerts_cmd

from . import history_cmd

app = typer.Typer(help="servermon: see what is going on in your server.", no_args_is_help=True)
console = Console()
COLORS = {"ok": "green", "warning": "yellow", "critical": "red"}


def _request(method: str, path: str, params: dict | None = None):
    url = os.environ.get("SERVERMON_URL", "http://127.0.0.1:8080")
    key = os.environ.get("SERVERMON_API_KEY", "")
    try:
        r = httpx.request(method, url + path, params=params, headers={"X-API-Key": key}, timeout=10)
        r.raise_for_status()
        return r.json()
    except httpx.HTTPStatusError as e:
        console.print(f"[red]API error {e.response.status_code}:[/red] {e.response.text}")
    except httpx.HTTPError as e:
        console.print(f"[red]Cannot reach {url}:[/red] {e}")
    raise typer.Exit(1)


def _get(path: str, params: dict | None = None):
    return _request("GET", path, params)


def human(n: float) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024:
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} PB"


def pct(value: float, level: str) -> str:
    return f"[{COLORS.get(level, 'white')}]{value:.1f}%[/]"


@app.command()
def status(json: bool = typer.Option(False, "--json", help="Raw JSON output")):
    """One-screen summary: health, CPU, RAM, disks."""
    d = _get("/api/overview")
    if json:
        print(jsonlib.dumps(d, indent=2))
        return
    days, rem = divmod(d["uptime_seconds"], 86400)
    hours, rem = divmod(rem, 3600)
    c = COLORS[d["health"]]
    console.print(f"[bold]{d['hostname']}[/bold]  health: [{c}]{d['health'].upper()}[/]  "
                  f"uptime: {days}d {hours}h {rem // 60}m")
    console.print(f"CPU   {pct(d['cpu']['percent'], d['cpu']['health'])}  ({d['cpu']['cores']} cores, "
                  f"load {' '.join(map(str, d['load_avg']))})")
    m = d["memory"]
    console.print(f"RAM   {pct(m['percent'], m['health'])}  ({human(m['used'])} / {human(m['total'])})")
    console.print(f"Swap  {d['swap']['percent']:.1f}%  ({human(d['swap']['used'])} / {human(d['swap']['total'])})")
    console.print(f"Net   sent {human(d['network']['bytes_sent'])}, received {human(d['network']['bytes_recv'])}\n")
    _disks_table(d["disks"])
    _ps_table(d["top_processes"], "Top programs by memory")


def _disks_table(rows):
    t = Table(title="Disks")
    for col in ("Mount", "Device", "Type", "Used", "Total", "Use%"):
        t.add_column(col)
    for r in rows:
        t.add_row(r["mount"], r["device"], r["fstype"], human(r["used"]), human(r["total"]),
                  pct(r["percent"], r["health"]))
    console.print(t)


def _ps_table(rows, title):
    t = Table(title=title)
    for col in ("PID", "Name", "User", "CPU%", "Memory"):
        t.add_column(col)
    for r in rows:
        t.add_row(str(r["pid"]), str(r["name"]), str(r["user"]), f"{r['cpu_percent']:.1f}",
                  f"{human(r['memory_bytes'])} ({r['memory_percent']}%)")
    console.print(t)


@app.command()
def disks(json: bool = typer.Option(False, "--json")):
    """Usage per disk and partition."""
    d = _get("/api/disks")
    print(jsonlib.dumps(d, indent=2)) if json else _disks_table(d)


@app.command()
def ps(sort: str = "mem", top: int = 15, json: bool = typer.Option(False, "--json")):
    """Programs and what they use. --sort mem|cpu"""
    d = _get("/api/processes", {"sort": "cpu" if sort == "cpu" else "memory", "limit": top})
    print(jsonlib.dumps(d, indent=2)) if json else _ps_table(d, f"Top {top} programs by {sort}")



def _age(ts):
    if not ts:
        return "never"
    m = int((time.time() - ts) / 60)
    return "just now" if m < 1 else f"{m} min ago" if m < 120 else f"{m // 60} h ago"


@app.command()
def storage(
    path: str = typer.Argument("/", help="Folder to look into, e.g. /var"),
    top: int = typer.Option(10, help="How many rows"),
    programs: bool = typer.Option(False, "--programs", help="Show total space per program"),
    scan: bool = typer.Option(False, "--scan", help="Start a new scan now"),
    json: bool = typer.Option(False, "--json"),
):
    """What uses the space: biggest folders, or per program with --programs."""
    if scan:
        console.print(_request("POST", "/api/storage/scan")["status"])
        console.print("Scan runs in the background (can take minutes). Check again later.")
        return
    if programs:
        d = _get("/api/storage/programs")
        rows = d["programs"][:top]
    else:
        d = _get("/api/storage/top", {"path": path, "limit": top})
        rows = d["entries"]
    if json:
        print(jsonlib.dumps(d, indent=2))
        return
    if not d["scanned_at"]:
        console.print("[yellow]No scan result yet.[/yellow] " +
                      ("A scan is running, try again soon." if d["scanning"] else "Run: servermon storage --scan"))
        return
    t = Table(title="Space per program" if programs else f"Biggest folders in {path}",
              caption=f"scanned {_age(d['scanned_at'])}" + (" (new scan running)" if d["scanning"] else ""))
    t.add_column("Program" if programs else "Folder")
    if not programs:
        t.add_column("Program")
    t.add_column("Size", justify="right")
    for r in rows:
        t.add_row(*([r["program"]] if programs else [r["path"], r["program"]]), human(r["bytes"]))
    console.print(t)
    if not rows and not programs:
        console.print(f"[yellow]Nothing scanned under {path}.[/yellow] Scanned roots are set by SERVERMON_SCAN_PATHS.")

alerts_cmd.register(app, _request, console)
history_cmd.register(app, _get, console)

if __name__ == "__main__": 
    app()
