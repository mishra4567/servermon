# ./app/alerts.py
"""Alerts: checks the server every minute and sends an email (for example through Gmail) when something is wrong."""
import json
import os
import smtplib
import ssl
import time
from contextlib import closing
from email.message import EmailMessage

from . import collectors, history, scanner

HYSTERESIS = 3  # an alert ends only when the value is this many points below its limit (stops on/off flapping)


# ---------- settings (all come from environment variables, so from your .env file) ----------

def _f(name: str, default: float) -> float:
    return float(os.environ.get(name, default))


def thresholds() -> dict:
    return {"disk": _f("SERVERMON_ALERT_DISK", 90), "cpu": _f("SERVERMON_ALERT_CPU", 90),
            "memory": _f("SERVERMON_ALERT_MEMORY", 90), "minutes": _f("SERVERMON_ALERT_MINUTES", 5)}


def mail_config() -> dict:
    user = os.environ.get("SERVERMON_SMTP_USER", "")
    to = os.environ.get("SERVERMON_ALERT_TO") or user
    return {
        "host": os.environ.get("SERVERMON_SMTP_HOST", "smtp.gmail.com"),
        "port": int(os.environ.get("SERVERMON_SMTP_PORT", "465")),
        "security": os.environ.get("SERVERMON_SMTP_SECURITY", "ssl").lower(),   # ssl (465), starttls (587) or none (testing)
        "user": user,
        "password": os.environ.get("SERVERMON_SMTP_PASSWORD", "").replace(" ", ""),  # Google shows app passwords with spaces
        "sender": os.environ.get("SERVERMON_ALERT_FROM") or user,
        "to": [a.strip() for a in to.split(",") if a.strip()],
    }


def email_configured() -> bool:
    c = mail_config()
    return bool(c["to"]) and (c["security"] == "none" or bool(c["user"] and c["password"]))


# ---------- sending email ----------

def _ssl_context():
    return ssl.create_default_context()


def send_email(subject: str, body: str) -> None:
    c = mail_config()
    msg = EmailMessage()
    msg["Subject"], msg["From"], msg["To"] = subject, c["sender"] or "servermon@localhost", ", ".join(c["to"])
    msg.set_content(body)
    smtp = (smtplib.SMTP_SSL(c["host"], c["port"], timeout=20, context=_ssl_context())
            if c["security"] == "ssl" else smtplib.SMTP(c["host"], c["port"], timeout=20))
    with smtp:
        if c["security"] == "starttls":
            smtp.starttls(context=_ssl_context())
        if c["security"] != "none":
            smtp.login(c["user"], c["password"])
        smtp.send_message(msg)


def describe_error(e: Exception) -> str:
    """A readable reason for a failed email (never contains the password)."""
    if isinstance(e, smtplib.SMTPAuthenticationError):
        return ("The mail server rejected the login. For Gmail: turn on 2-Step Verification and use a 16-character "
                "App Password (myaccount.google.com/apppasswords), not your normal password.")
    if isinstance(e, (TimeoutError, ConnectionError, OSError)):
        return f"Cannot reach the mail server {mail_config()['host']}:{mail_config()['port']} ({e.__class__.__name__}). Check internet access and the port."
    return f"{e.__class__.__name__}: {e}"


def send_test() -> None:
    send_email(f"[servermon] Test email from {collectors._hostname()}",
               "This is a test message from servermon.\nIf you can read this, email alerts are set up correctly.")


# ---------- state: which alerts are active (saved in a file, so a restart does not send everything again) ----------

def _state_file() -> str:
    return os.path.join(scanner._data_dir(), "alerts.json")


def _load() -> dict:
    try:
        with open(_state_file()) as f:
            d = json.load(f)
    except (OSError, ValueError):
        d = {}
    d.setdefault("active", {})
    d.setdefault("recent", [])
    return d


def _save(d: dict) -> None:
    os.makedirs(scanner._data_dir(), exist_ok=True)
    tmp = _state_file() + ".tmp"
    with open(tmp, "w") as f:
        json.dump(d, f)
    os.replace(tmp, _state_file())


# ---------- the checks ----------

def _h(n: float) -> str:
    for u in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024:
            return f"{n:.1f} {u}"
        n /= 1024
    return f"{n:.1f} PB"


def _recent_avg(column: str, minutes: float):
    """Average of a history column over the last N minutes, or None if there are too few samples."""
    interval = int(os.environ.get("SERVERMON_SAMPLE_INTERVAL", "30"))
    need = max(3, int(minutes * 60 / interval * 0.7))
    with closing(history._connect()) as c:
        avg, n = c.execute(f"SELECT AVG({column}), COUNT(*) FROM samples WHERE ts >= ?",
                           (int(time.time() - minutes * 60),)).fetchone()
    return (avg, n) if n >= need and avg is not None else (None, n)


def evaluate(active=()) -> dict:
    """Everything that is wrong right now: {key: {title, detail}}. Already active alerts use a lower limit (hysteresis)."""
    t, out = thresholds(), {}
    limit = lambda key, base: base - HYSTERESIS if key in active else base
    for d in collectors.disks():
        key = f"disk:{d['mount']}"
        if not d["readonly"] and d["percent"] >= limit(key, t["disk"]):
            out[key] = {"title": f"Disk {d['mount']} is {d['percent']:.1f}% full",
                        "detail": f"{_h(d['free'])} free of {_h(d['total'])} ({d['device']})"}
    for key, column, label in (("cpu", "cpu", "CPU"), ("memory", "mem", "Memory")):
        avg, _ = _recent_avg(column, t["minutes"])
        if avg is not None and avg >= limit(key, t[key]):
            out[key] = {"title": f"{label} is high: {avg:.1f}% for {t['minutes']:g} minutes",
                        "detail": f"average over the last {t['minutes']:g} minutes (limit {t[key]:g}%)"}
    return out


def _utc(ts: float) -> str:
    return time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(ts))


def _build_mail(new, repeat, resolved, active_now):
    host = collectors._hostname()
    first = (new or repeat or resolved)[0]
    n = len(new) + len(repeat)
    if new:
        subject = f"[servermon] ALERT on {host}: {new[0]['title']}" + (f" (+{n - 1} more)" if n > 1 else "")
    elif repeat:
        subject = f"[servermon] STILL NOT FIXED on {host}: {repeat[0]['title']}" + (f" (+{n - 1} more)" if n > 1 else "")
    else:
        subject = f"[servermon] RESOLVED on {host}: {first['title']}"
    lines = [f"Server: {host}", f"Time:   {_utc(time.time())}", ""]
    for heading, items in (("NEW PROBLEMS", new), ("STILL NOT FIXED", repeat), ("RESOLVED", resolved)):
        if items:
            lines.append(heading)
            for a in items:
                lines += [f"  - {a['title']}", f"    {a['detail']}", f"    since {_utc(a['since'])}"]
            lines.append("")
    if active_now:
        lines += ["Active alerts now: " + ", ".join(a["title"] for a in active_now), ""]
    lines.append("Open your servermon dashboard for details.")
    return subject, "\n".join(lines)


def check_once(now: float | None = None) -> dict:
    """One round: compare what is wrong now with what was wrong before, and send ONE email for all changes."""
    now = now or time.time()
    st = _load()
    active = st["active"]
    firing = evaluate(set(active))
    repeat_h = _f("SERVERMON_ALERT_REPEAT_HOURS", 6)

    for key, f in firing.items():
        if key in active:
            active[key].update(f)
        else:
            active[key] = {**f, "since": now, "last_sent": 0, "notified": False}
    to_alert = [dict(active[k], key=k) for k in firing if not active[k]["notified"]]
    to_repeat = [dict(active[k], key=k) for k in firing if active[k]["notified"] and repeat_h > 0
                 and now - active[k]["last_sent"] >= repeat_h * 3600]
    resolved = [dict(active[k], key=k) for k in list(active) if k not in firing]
    resolved_to_mail = [a for a in resolved if a["notified"]]   # no "resolved" mail for an alert that was never reported

    result = {"new": [a["key"] for a in to_alert], "repeat": [a["key"] for a in to_repeat],
              "resolved": [a["key"] for a in resolved], "emailed": False, "error": None}

    if to_alert or to_repeat or resolved_to_mail:
        if email_configured():
            try:
                subject, body = _build_mail(to_alert, to_repeat, resolved_to_mail, [dict(active[k]) for k in firing])
                send_email(subject, body)
                result["emailed"] = True
            except Exception as e:   # keep going; the alerts stay "not notified" and are retried next round
                result["error"] = describe_error(e)
                print(f"[servermon] alert email failed: {result['error']}", flush=True)
        else:
            result["emailed"] = None   # email not set up: alerts are only shown in the dashboard and CLI
        if result["emailed"] is not False:  # sent, or email not configured (nothing to retry)
            for a in to_alert + to_repeat:
                active[a["key"]].update(notified=True, last_sent=now)

    for a in resolved:   # move to history of recent alerts
        active.pop(a["key"], None)
        st["recent"].insert(0, {"key": a["key"], "title": a["title"], "detail": a["detail"], "since": a["since"], "resolved_at": now})
    st["recent"] = st["recent"][:50]
    _save(st)
    if result["new"] or result["resolved"]:
        print(f"[servermon] alerts: new={result['new']} resolved={result['resolved']} emailed={result['emailed']}", flush=True)
    return result


def status() -> dict:
    st, c = _load(), mail_config()
    return {"email_configured": email_configured(), "to": c["to"] if email_configured() else [],
            "thresholds": thresholds(), "repeat_hours": _f("SERVERMON_ALERT_REPEAT_HOURS", 6),
            "active": [dict(v, key=k) for k, v in st["active"].items()], "recent": st["recent"][:20]}


def start_background() -> None:
    import threading
    interval = int(os.environ.get("SERVERMON_ALERT_INTERVAL", "60"))

    def loop():
        time.sleep(20)   # let the history sampler collect a few samples first
        while True:
            try:
                check_once()
            except Exception as e:
                print(f"[servermon] alert check failed: {e}", flush=True)
            time.sleep(interval)

    threading.Thread(target=loop, daemon=True, name="alerts").start()