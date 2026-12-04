import hmac
import os
import threading
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, HTTPException
from fastapi.security import APIKeyHeader
from fastapi.middleware.cors import CORSMiddleware

from . import collectors, scanner, history

API_KEY = os.environ.get("SERVERMON_API_KEY", "")
if not API_KEY:
    raise RuntimeError("Set SERVERMON_API_KEY (see .env.example)")


@asynccontextmanager
async def lifespan(app: FastAPI):
    if os.environ.get("SERVERMON_SCAN", "1") != "0":
        scanner.start_background()
    if os.environ.get("SERVERMON_SAMPLE", "1") != "0":
        history.start_background()
    yield


app = FastAPI(title="servermon", version="0.2.0", lifespan=lifespan)
# Pages that may call this API from a browser, e.g. SERVERMON_CORS_ORIGINS=http://127.0.0.1:5500,http://localhost:5500
_origins = [o.strip() for o in os.environ.get("SERVERMON_CORS_ORIGINS", "").split(",") if o.strip()]
if _origins:
    app.add_middleware(CORSMiddleware, allow_origins=_origins, allow_methods=["GET", "POST"], allow_headers=["X-API-Key"])


api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)


def auth(key: str | None = Depends(api_key_header)):
    if not hmac.compare_digest((key or "").encode(), API_KEY.encode()):
        raise HTTPException(status_code=401, detail="Invalid or missing API key")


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
