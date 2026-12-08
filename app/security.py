# ./app/security.py
"""Security helpers: lockout after failed logins, real client IP behind a proxy, key and docs checks."""
import ipaddress
import os
import threading
import time

from fastapi import HTTPException

_lock = threading.Lock()
_fails: dict[str, list[float]] = {}   # ip -> times of recent failed attempts
_locked: dict[str, float] = {}        # ip -> time when its lock ends


def _int(name: str, default: int) -> int:
    return int(os.environ.get(name, default))


def _networks() -> list:
    """Proxies we trust, from SERVERMON_TRUSTED_PROXIES (comma list of IPs or networks)."""
    out = []
    for item in os.environ.get("SERVERMON_TRUSTED_PROXIES", "").split(","):
        if item.strip():
            try:
                out.append(ipaddress.ip_network(item.strip(), strict=False))
            except ValueError:
                pass
    return out


def _is_trusted(ip: str, nets: list) -> bool:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    return any(addr in n for n in nets)


def client_ip(request) -> str:
    """Address of the caller. X-Forwarded-For is believed only when the direct caller is a trusted proxy,
    so nobody can fake their address by sending that header themselves."""
    direct = request.client.host if request.client else "unknown"
    nets = _networks()
    if not nets or not _is_trusted(direct, nets):
        return direct
    hops = [h.strip() for h in request.headers.get("x-forwarded-for", "").split(",") if h.strip()]
    for hop in reversed(hops):          # from the right: skip our own proxies, the first other address is the caller
        if not _is_trusted(hop, nets):
            return hop
    return direct


def check_locked(ip: str) -> None:
    """Refuse the request (HTTP 429) while this address is locked."""
    now = time.time()
    with _lock:
        until = _locked.get(ip, 0)
        if until <= now:
            _locked.pop(ip, None)
            return
    wait = int(until - now) + 1
    raise HTTPException(status_code=429, detail=f"Too many failed attempts. Try again in {wait} seconds.",
                        headers={"Retry-After": str(wait)})


def record_failure(ip: str) -> None:
    now = time.time()
    window, limit, lock = _int("SERVERMON_FAIL_WINDOW", 300), _int("SERVERMON_MAX_FAILS", 5), _int("SERVERMON_LOCKOUT", 300)
    with _lock:
        recent = [t for t in _fails.get(ip, []) if now - t < window] + [now]
        if len(recent) >= limit:
            _locked[ip] = now + lock
            _fails.pop(ip, None)
            print(f"[servermon] {ip} locked for {lock}s after {limit} failed logins", flush=True)
        else:
            _fails[ip] = recent
            print(f"[servermon] failed login from {ip} ({len(recent)}/{limit})", flush=True)
        if len(_fails) > 5000:  # keep memory small if someone sprays many addresses
            for k in [k for k, v in _fails.items() if now - v[-1] >= window]:
                del _fails[k]
            for k in [k for k, v in _locked.items() if v <= now]:
                del _locked[k]


def record_success(ip: str) -> None:
    with _lock:
        _fails.pop(ip, None)


def reset() -> None:
    with _lock:
        _fails.clear()
        _locked.clear()


def docs_enabled() -> bool:
    """The /docs page can be switched off on a real server with SERVERMON_DOCS=0."""
    return os.environ.get("SERVERMON_DOCS", "1") != "0"


def check_key_strength(key: str) -> None:
    if len(key) < 24:
        print("[servermon] WARNING: SERVERMON_API_KEY is short. Use a long random key (at least 32 characters).", flush=True)