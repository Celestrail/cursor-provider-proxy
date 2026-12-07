"""Cursor provider proxy restart script for Windows Scheduled Task.

Starts proxy.py directly on port 18083 without a supervisor/frontend layer.
Designed to run as a scheduled task at logon and on failure recovery.
"""
from __future__ import annotations

import json
import logging
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

PROXY_DIR = Path(r"__PROXY_HOME__")
PYTHON_EXE = Path(r"J:\Users\__USER__\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe")
PROXY_SCRIPT = PROXY_DIR / "proxy.py"
PORT = 18083
TIMEOUT = 5
DELAY_BEFORE_START = 30  # seconds to wait after logon before starting proxy
DELAY_CHECK = 5          # seconds between health checks


def is_listening() -> bool:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(1.5)
            return sock.connect_ex(("127.0.0.1", PORT)) == 0
    except Exception:
        return False


def is_healthy() -> bool:
    try:
        req = urllib.request.Request(f"http://127.0.0.1:{PORT}/health", headers={"Connection": "close"})
        with urllib.request.urlopen(req, timeout=TIMEOUT) as response:
            if response.status != 200:
                return False
            body = json.loads(response.read().decode("utf-8"))
            return body.get("status") == "ok"
    except Exception:
        return False


def start_proxy() -> None:
    import urllib.request
    
    startupinfo = subprocess.STARTUPINFO()
    startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    
    proc = subprocess.Popen(
        [str(PYTHON_EXE), str(PROXY_SCRIPT)],
        cwd=str(PROXY_DIR),
        stdin=subprocess.DEVNULL,
        stdout=open(PROXY_DIR / "proxy.watchdog.out.log", "ab"),
        stderr=open(PROXY_DIR / "proxy.watchdog.err.log", "ab"),
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        startupinfo=startupinfo,
    )
    print(f"Started proxy process PID={proc.pid}", file=sys.stderr, flush=True)


def main() -> int:
    import urllib.request
    
    # Set up logging
    logging.basicConfig(
        filename=PROXY_DIR / "proxy.watchdog.log",
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
    )
    
    log = logging.getLogger("restart_proxy")
    log.info("Proxy restart script started")
    
    # Wait for user login + network ready
    log.info(f"Waiting {DELAY_BEFORE_START}s before starting proxy...")
    time.sleep(DELAY_BEFORE_START)
    
    # Start proxy if not already running
    if not is_listening():
        log.info("Port 18083 not listening, starting proxy...")
        start_proxy()
    else:
        log.info("Port 18083 already listening, skipping start")
    
    # Wait for proxy to become healthy
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        if is_healthy():
            log.info("Proxy is healthy on port %s", PORT)
            return 0
        time.sleep(DELAY_CHECK)
    
    log.error("Proxy did not become healthy within 60s")
    return 1


if __name__ == "__main__":
    sys.exit(main())



