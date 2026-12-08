# ./app/main.py
import hmac
import os
import threading
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.security import APIKeyHeader

from . import alerts, collectors, history, scanner, security

API_KEY = os.environ.get("SERVERMON_API_KEY", "")
if not API_KEY:
    raise RuntimeError("Set SERVERMON_API_KEY (see .env.example)")
security.check_key_strength(API_KEY)


@asynccontextmanager
async def lifespan(app: FastAPI):
    if os.environ.get("SERVERMON_SCAN", "1") != "0":
        scanner.start_background()
    if os.environ.get("SERVERMON_SAMPLE", "1") != "0":
        history.start_background()
    if os.environ.get("SERVERMON_ALERTS", "1") != "0":
        alerts.start_background()
    yield


docs = security.docs_enabled()   # SERVERMON_DOCS=0 hides /docs and /openapi.json
app = FastAPI(title="servermon", version="0.4.0", lifespan=lifespan,
              docs_url="/docs" if docs else None, redoc_url=None, openapi_url="/openapi.json" if docs else None)

# Pages that may call this API from a browser, e.g. SERVERMON_CORS_ORIGINS=http://127.0.0.1:5500,http://localhost:5500
_origins = [o.strip() for o in os.environ.get("SERVERMON_CORS_ORIGINS", "").split(",") if o.strip()]
if _origins:
    app.add_middleware(CORSMiddleware, allow_origins=_origins, allow_methods=["GET", "POST"], allow_headers=["X-API-Key"])


api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)


def auth(request: Request, key: str | None = Depends(api_key_header)):
    ip = security.client_ip(request)
    security.check_locked(ip)                      # locked addresses get 429, even with the right key
    if not hmac.compare_digest((key or "").encode(), API_KEY.encode()):
        security.record_failure(ip)
        raise HTTPException(status_code=401, detail="Invalid or missing API key")
    security.record_success(ip)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    resp = await call_next(request)
    resp.headers["X-Content-Type-Options"] = "nosniff"
    resp.headers["Cache-Control"] = "no-store"     # never let browsers or proxies keep server data
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.headers["X-Frame-Options"] = "DENY"
    return resp


@app.get("/api/health")
def health():
    return {"status": "up"}  # no auth: for Docker healthcheck only, exposes nothing


@app.get("/api/overview", dependencies=[Depends(auth)])
def overview():
    return collectors.overview()


@app.get("/api/disks", dependencies=[Depends(auth)])
def disks():
    return collectors.disks()


@app.get("/api/processes", dependencies=[Depends(auth)])
def processes(sort: str = "memory", limit: int = 15):
    if sort not in ("memory", "cpu"):
        raise HTTPException(status_code=400, detail="sort must be memory or cpu")
    return collectors.processes(sort, min(limit, 200))


@app.get("/api/storage/top", dependencies=[Depends(auth)])
def storage_top(path: str = "/", limit: int = 10):
    """Biggest folders directly under `path` (from the last scan)."""
    return scanner.children(path, min(limit, 200))


@app.get("/api/storage/programs", dependencies=[Depends(auth)])
def storage_programs():
    """Total space per program (from the last scan)."""
    d = scanner.load()
    return {"scanned_at": d["scanned_at"], "scanning": d["scanning"], "programs": d["by_program"]}


@app.post("/api/storage/scan", dependencies=[Depends(auth)], status_code=202)
def storage_scan():
    """Start a scan now, in the background."""
    if scanner._scanning:
        return {"status": "already running"}
    threading.Thread(target=scanner.scan, daemon=True).start()
    return {"status": "started"}


@app.get("/api/history", dependencies=[Depends(auth)])
def get_history(metric: str = "cpu", range: str = "1h", points: int = 120):
    """Graph data. metric: cpu, memory, swap, load, disk, net_in, net_out. range: 30m, 6h, 7d ..."""
    if metric not in history.METRICS:
        raise HTTPException(status_code=400, detail=f"metric must be one of: {', '.join(history.METRICS)}")
    try:
        return history.query(metric, range, points)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

@app.get("/api/alerts", dependencies=[Depends(auth)])
def get_alerts():
    """Active alerts, recent resolved alerts, limits, and whether email is set up."""
    return alerts.status()


@app.post("/api/alerts/test", dependencies=[Depends(auth)])
def alerts_test():
    """Send a test email now."""
    if not alerts.email_configured():
        raise HTTPException(status_code=400, detail="Email is not set up. Set SERVERMON_SMTP_USER, SERVERMON_SMTP_PASSWORD and SERVERMON_ALERT_TO in .env")
    try:
        alerts.send_test()
    except Exception as e:
        raise HTTPException(status_code=502, detail=alerts.describe_error(e))
    return {"status": "sent", "to": alerts.mail_config()["to"]}