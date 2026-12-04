import os
import tempfile

tmp = tempfile.mkdtemp()
os.makedirs(f"{tmp}/data/big"); os.makedirs(f"{tmp}/data/small")
open(f"{tmp}/data/big/f", "wb").write(b"x" * 300_000)
open(f"{tmp}/data/small/f", "wb").write(b"x" * 20_000)
open(f"{tmp}/data/own", "wb").write(b"x" * 50_000)
os.environ.update(SERVERMON_API_KEY="testkey", SERVERMON_DATA=f"{tmp}/cache", SERVERMON_SCAN_PATHS=f"{tmp}/data")

from fastapi.testclient import TestClient
from app import scanner
from app.main import app

H = {"X-API-Key": "testkey"}
c = TestClient(app)


def test_program_mapping():
    assert scanner.program_for("/var/lib/docker/overlay2") == "Docker"
    assert scanner.program_for("/var/lib/mysql") == "MySQL"
    assert scanner.program_for("/var/log/nginx") == "Nginx"
    assert scanner.program_for("/var/log/syslog") == "Logs"
    assert scanner.program_for("/home/bob") == "User files"
    assert scanner.program_for("/var/lib/dockerx") == "Other app data"  # prefix needs a / boundary
    assert scanner.program_for("/weird") == "Other"


def test_scan_and_top():
    assert scanner.scan() is True
    r = c.get("/api/storage/top", params={"path": f"{tmp}/data"}, headers=H).json()
    names = [e["path"].rsplit("/", 1)[1] for e in r["entries"]]
    assert names[0] == "big" and "small" in names
    assert r["entries"][0]["bytes"] >= 300_000


def test_summary_has_no_double_counting():
    total = sum(p["bytes"] for p in scanner.load()["by_program"])
    root = [e for e in scanner.load()["entries"] if e["path"] == f"{tmp}/data"][0]["bytes"]
    assert total == root


def test_auth():
    assert c.get("/api/storage/top").status_code == 401
