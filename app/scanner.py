"""Storage scanner: runs `du` in the background, caches the result, maps folders to programs."""
import json
import os
import subprocess
import tempfile
import threading
import time

from . import collectors

DEFAULT_PATHS = "/var,/home,/root,/opt,/srv,/usr,/snap,/tmp"

# (folder prefix, program name). The longest matching prefix wins.
RULES = [
    ("/var/lib/docker", "Docker"), ("/var/lib/containerd", "Docker"),
    ("/var/lib/mysql", "MySQL"), ("/var/lib/mariadb", "MariaDB"),
    ("/var/lib/postgresql", "PostgreSQL"), ("/var/lib/mongodb", "MongoDB"),
    ("/var/lib/redis", "Redis"), ("/var/lib/elasticsearch", "Elasticsearch"),
    ("/var/lib/libvirt", "Virtual machines"), ("/var/lib/snapd", "Snap"), ("/snap", "Snap"),
    ("/var/lib/flatpak", "Flatpak"), ("/var/lib/apt", "APT packages"),
    ("/var/cache", "Package caches"), ("/var/log/journal", "systemd journal"),
    ("/var/log/nginx", "Nginx"), ("/var/log/apache2", "Apache"), ("/var/log", "Logs"),
    ("/var/www", "Web files"), ("/var/tmp", "Temp files"), ("/tmp", "Temp files"),
    ("/var/lib", "Other app data"), ("/home", "User files"), ("/root", "User files"),
    ("/usr", "System and packages"), ("/opt", "Optional software"), ("/srv", "Service data"),
]

_lock = threading.Lock()
_scanning = False


def _data_dir() -> str:
    return os.environ.get("SERVERMON_DATA") or os.path.join(tempfile.gettempdir(), "servermon")


def _cache_file() -> str:
    return os.path.join(_data_dir(), "storage.json")


def program_for(path: str) -> str:
    best, name = -1, "Other"
    for prefix, prog in RULES:
        if (path == prefix or path.startswith(prefix + "/")) and len(prefix) > best:
            best, name = len(prefix), prog
    return name


def _du(path: str, depth: int, timeout: int) -> list[tuple[str, int]]:
    real = f"{collectors.ROOT}{path}"
    if not os.path.isdir(real):
        return []
    try:
        r = subprocess.run(
            ["du", "-x", "-d", str(depth), "-B1", "--", real],
            capture_output=True, text=True, timeout=timeout,
            preexec_fn=lambda: os.nice(19),  # low priority: don't slow the server
        )
    except subprocess.TimeoutExpired:
        return []
    out = []
    for line in r.stdout.splitlines():  # du may exit 1 on permission errors; output is still valid
        size, _, p = line.partition("\t")
        if size.isdigit():
            if collectors.ROOT and p.startswith(collectors.ROOT):
                p = p[len(collectors.ROOT):] or "/"
            out.append((p, int(size)))
    return out


def _summarize(entries: list[dict]) -> list[dict]:
    """Size per program without double counting: each folder counts only its own
    files (its size minus the folders listed under it)."""
    sizes = {e["path"]: e["bytes"] for e in entries}
    child_sum: dict[str, int] = {}
    for p, b in sizes.items():
        parent = os.path.dirname(p) or "/"
        if parent in sizes and parent != p:
            child_sum[parent] = child_sum.get(parent, 0) + b
    totals: dict[str, int] = {}
    for e in entries:
        own = max(0, e["bytes"] - child_sum.get(e["path"], 0))
        totals[e["program"]] = totals.get(e["program"], 0) + own
    return sorted(({"program": k, "bytes": v} for k, v in totals.items()), key=lambda x: -x["bytes"])


def scan() -> bool:
    """Run one scan and save it. Returns False if a scan is already running."""
    global _scanning
    with _lock:
        if _scanning:
            return False
        _scanning = True
    try:
        start = time.time()
        paths = [p.strip() for p in os.environ.get("SERVERMON_SCAN_PATHS", DEFAULT_PATHS).split(",") if p.strip()]
        depth = int(os.environ.get("SERVERMON_SCAN_DEPTH", "2"))
        entries = []
        for path in paths:
            for p, size in _du(path, depth, int(os.environ.get("SERVERMON_SCAN_TIMEOUT", "900"))):
                entries.append({"path": p, "bytes": size, "program": program_for(p)})
        data = {
            "scanned_at": int(time.time()), "duration_seconds": round(time.time() - start, 1),
            "entries": entries, "by_program": _summarize(entries),
        }
        os.makedirs(_data_dir(), exist_ok=True)
        tmp = _cache_file() + ".tmp"
        with open(tmp, "w") as f:
            json.dump(data, f)
        os.replace(tmp, _cache_file())
    finally:
        _scanning = False
    return True


def load() -> dict:
    try:
        with open(_cache_file()) as f:
            data = json.load(f)
    except (OSError, ValueError):
        data = {"scanned_at": None, "entries": [], "by_program": []}
    data["scanning"] = _scanning
    return data


def children(path: str, limit: int = 10) -> dict:
    data = load()
    path = "/" + path.strip("/") if path.strip("/") else "/"
    rows = [e for e in data["entries"] if (os.path.dirname(e["path"]) or "/") == path and e["path"] != path]
    rows.sort(key=lambda e: -e["bytes"])
    return {"path": path, "scanned_at": data["scanned_at"], "scanning": data["scanning"], "entries": rows[:limit]}


def start_background() -> None:
    interval = int(os.environ.get("SERVERMON_SCAN_INTERVAL", "3600"))

    def loop():
        while True:
            age = time.time() - (load()["scanned_at"] or 0)
            if age >= interval:
                scan()
                age = 0
            time.sleep(max(60, interval - age))

    threading.Thread(target=loop, daemon=True, name="storage-scanner").start()
