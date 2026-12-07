"""Direct proxy watchdog for Agnes.

Keeps proxy.py available on 127.0.0.1:18083 without introducing a proxying
frontend. It adopts an already-healthy listener and only starts proxy.py when
needed. The Windows scheduled task owns this process and restarts it if the
watchdog itself exits.
"""
from __future__ import annotations

import json
import logging
import os
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

PROXY_DIR = Path(__file__).resolve().parent
PYTHON = Path(sys.executable).with_name("python.exe")
PROXY = PROXY_DIR / "proxy.py"
HOST = "127.0.0.1"
PORT = 18083
HEALTH_URL = f"http://{HOST}:{PORT}/health"
LOG = PROXY_DIR / "watch_proxy.log"
CHECK_SECONDS = 10
START_GRACE_SECONDS = 60

logging.basicConfig(
    filename=str(LOG),
    level=logging.INFO,
    format="[watch %(asctime)s] %(levelname)s %(message)s",
)
log = logging.getLogger("watch_proxy")


def listener_exists() -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(1.5)
        return sock.connect_ex((HOST, PORT)) == 0


def healthy() -> bool:
    try:
        req = urllib.request.Request(HEALTH_URL, headers={"Connection": "close"})
        with urllib.request.urlopen(req, timeout=5) as response:
            if response.status != 200:
                return False
            body = json.loads(response.read().decode("utf-8"))
            return body.get("status") == "ok"
    except Exception as exc:
        log.debug("health failed: %r", exc)
        return False


def start_proxy() -> subprocess.Popen[bytes]:
    if not PROXY.exists():
        raise FileNotFoundError(PROXY)
    stdout = open(PROXY_DIR / "proxy.watchdog.out.log", "ab", buffering=0)
    stderr = open(PROXY_DIR / "proxy.watchdog.err.log", "ab", buffering=0)
    creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    proc = subprocess.Popen(
        [str(PYTHON), str(PROXY)],
        cwd=str(PROXY_DIR),
        stdin=subprocess.DEVNULL,
        stdout=stdout,
        stderr=stderr,
        creationflags=creationflags,
    )
    log.info("started proxy pid=%s", proc.pid)
    return proc


def wait_until_healthy(proc: subprocess.Popen[bytes] | None) -> bool:
    deadline = time.monotonic() + START_GRACE_SECONDS
    while time.monotonic() < deadline:
        if healthy():
            log.info("proxy healthy")
            return True
        if proc is not None and proc.poll() is not None:
            log.error("proxy exited during startup code=%s", proc.returncode)
            return False
        time.sleep(2)
    log.error("proxy did not become healthy within %ss", START_GRACE_SECONDS)
    return False


def run() -> int:
    log.info("watchdog started python=%s proxy=%s", PYTHON, PROXY)
    child: subprocess.Popen[bytes] | None = None
    while True:
        if healthy():
            time.sleep(CHECK_SECONDS)
            continue

        if listener_exists():
            # A listener exists but is not healthy. Do not kill it immediately:
            # a startup registry refresh may still be in progress.
            log.warning("port %s is occupied but health is not ready", PORT)
            time.sleep(5)
            if healthy():
                continue
            log.error("occupied listener stayed unhealthy; watchdog will not kill an unknown process")
            time.sleep(CHECK_SECONDS)
            continue

        try:
            child = start_proxy()
            wait_until_healthy(child)
        except Exception:
            log.exception("failed to start proxy")
            time.sleep(CHECK_SECONDS)


if __name__ == "__main__":
    raise SystemExit(run())
