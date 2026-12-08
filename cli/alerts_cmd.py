import json as jsonlib
import time

import typer
from rich.table import Table


def _utc(ts):
    return time.strftime("%Y-%m-%d %H:%M", time.gmtime(ts))


def register(app, request, console):
    @app.command()
    def alerts(
        test: bool = typer.Option(False, "--test", help="Send a test email now"),
        json: bool = typer.Option(False, "--json"),
    ):
        """Active alerts, recent alerts, and email status. Use --test to check that email works."""
        if test:
            d = request("POST", "/api/alerts/test")
            console.print(f"[green]Test email sent to {', '.join(d['to'])}[/green]  (check the inbox, and the spam folder)")
            return
        d = request("GET", "/api/alerts")
        if json:
            print(jsonlib.dumps(d, indent=2))
            return
        t = d["thresholds"]
        mail = f"[green]on[/green] -> {', '.join(d['to'])}" if d["email_configured"] else "[yellow]not set up[/yellow] (alerts show here only)"
        console.print(f"Email: {mail}")
        console.print(f"Limits: disk {t['disk']:g}%   CPU {t['cpu']:g}% and memory {t['memory']:g}% for {t['minutes']:g} min   "
                      f"reminder every {d['repeat_hours']:g} h")
        if d["active"]:
            tb = Table(title="Active alerts", title_style="bold red")
            for col in ("Since (UTC)", "Problem", "Details", "Emailed"):
                tb.add_column(col)
            for a in d["active"]:
                tb.add_row(_utc(a["since"]), a["title"], a["detail"], "yes" if a["notified"] else "not yet")
            console.print(tb)
        else:
            console.print("[green]No active alerts.[/green]")
        if d["recent"]:
            tb = Table(title="Recently resolved")
            for col in ("Started (UTC)", "Resolved (UTC)", "Problem"):
                tb.add_column(col)
            for a in d["recent"][:10]:
                tb.add_row(_utc(a["since"]), _utc(a["resolved_at"]), a["title"])
            console.print(tb)