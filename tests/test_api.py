import os
os.environ["SERVERMON_API_KEY"] = "testkey"
from fastapi.testclient import TestClient
from app.main import app

c = TestClient(app)

def test_auth_required():
    assert c.get("/api/overview").status_code == 401

def test_overview():
    r = c.get("/api/overview", headers={"X-API-Key": "testkey"})
    assert r.status_code == 200
    d = r.json()
    assert d["health"] in ("ok", "warning", "critical")
    assert d["memory"]["total"] > 0 and len(d["top_processes"]) > 0
