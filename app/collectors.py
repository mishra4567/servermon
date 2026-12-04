"""Reads server metrics. Paths are configurable so it can read the HOST from inside Docker."""
import os
import socket
import time

import psutil

PROC = os.environ.get("HOST_PROC", "/proc")   # Docker: /host/proc
ROOT = os.environ.get("HOST_ROOT", "")        # Docker: /host/root
psutil.PROCFS_PATH = PROC

SKIP_FS = {
    "tmpfs", "devtmpfs", "overlay", "squashfs", "proc", "sysfs", "cgroup", "cgroup2",
    "devpts", "mqueue", "autofs", "fusectl", "tracefs", "debugfs", "securityfs",
    "pstore", "bpf", "configfs", "hugetlbfs", "nsfs", "efivarfs", "binfmt_misc", "ramfs",
    "iso9660", "erofs", "udf",
}

WARN, CRIT = 80, 90  # percent thresholds for health


def _hostname() -> str:
    try:
        with open(f"{ROOT}/etc/hostname") as f:
            return f.read().strip()
    except OSError:
        return socket.gethostname()


def _level(pct: float) -> str:
    return "critical" if pct >= CRIT else "warning" if pct >= WARN else "ok"


def disks() -> list[dict]:
    out, seen = [], set()
    mounts = f"{PROC}/1/mounts" if os.path.exists(f"{PROC}/1/mounts") else "/proc/mounts"
    try:
        lines = open(mounts).read().splitlines()
    except OSError:
        lines = []
    for line in lines:
        parts = line.split()
        if len(parts) < 3:
            continue
        device, mountpoint, fstype = parts[0], parts[1], parts[2]
        readonly = len(parts) > 3 and "ro" in parts[3].split(",")
        if fstype in SKIP_FS or device in seen or not device.startswith("/"):
            continue
        seen.add(device)
        try:
            u = psutil.disk_usage(f"{ROOT}{mountpoint}")
        except OSError:
            continue
        out.append({
            "device": device, "mount": mountpoint, "fstype": fstype,
            "total": u.total, "used": u.used, "free": u.free,
            "percent": u.percent, "readonly": readonly,
            "health": "ok" if readonly else _level(u.percent),
        })
    return out


def processes(sort: str = "memory", limit: int = 10) -> list[dict]:
    rows = []
    attrs = ["pid", "name", "username", "cpu_percent", "memory_info", "memory_percent"]
    for p in psutil.process_iter(attrs):
        i = p.info
        mi = i.get("memory_info")
        rows.append({
            "pid": i["pid"], "name": i.get("name"), "user": i.get("username"),
            "cpu_percent": i.get("cpu_percent") or 0.0,
            "memory_bytes": mi.rss if mi else 0,
            "memory_percent": round(i.get("memory_percent") or 0.0, 2),
        })
    key = "cpu_percent" if sort == "cpu" else "memory_bytes"
    rows.sort(key=lambda r: r[key], reverse=True)
    return rows[:limit]


def temperatures() -> dict:
    try:
        return {k: [round(t.current, 1) for t in v] for k, v in psutil.sensors_temperatures().items()}
    except (AttributeError, OSError):
        return {}


def overview() -> dict:
    cpu = psutil.cpu_percent(interval=0.3)
    mem, swap, net = psutil.virtual_memory(), psutil.swap_memory(), psutil.net_io_counters()
    disk_list = disks()
    levels = [_level(cpu), _level(mem.percent)] + [d["health"] for d in disk_list]
    health = "critical" if "critical" in levels else "warning" if "warning" in levels else "ok"
    return {
        "hostname": _hostname(),
        "health": health,
        "uptime_seconds": int(time.time() - psutil.boot_time()),
        "load_avg": [round(x, 2) for x in psutil.getloadavg()],
        "cpu": {"percent": cpu, "cores": psutil.cpu_count(), "health": _level(cpu)},
        "memory": {"total": mem.total, "used": mem.used, "available": mem.available,
                   "percent": mem.percent, "health": _level(mem.percent)},
        "swap": {"total": swap.total, "used": swap.used, "percent": swap.percent},
        "network": {"bytes_sent": net.bytes_sent, "bytes_recv": net.bytes_recv},
        "disks": disk_list,
        "temperatures": temperatures(),
        "top_processes": processes("memory", 10),
    }
