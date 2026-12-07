#!/usr/bin/env python3
"""Hot-potato supervisor for the local cursor-provider-proxy.

Runs *alongside* proxy.py (never replaces it).  It owns the exact fixed URL
Agnes is configured against (http://127.0.0.1:18083/v1/chat/completions) and
forwards every request to whichever backend proxy generation is currently
active.  Because the frontend listener never restarts, Agnes sees one stable
endpoint and only a brief blip during a swap -- not the old restart.ps1
"stop the only listener" downtime.

Two backend generations run on internal ports 18084/18085.  A swap =
start the other port, wait for /health, atomically flip the live pointer,
then retire the old process.  A watchdog loop can recover a dead backend
on its own.

Usage:
  python hotpot.py run          stable frontend + watchdog (the main process)
  python hotpot.py health      print frontend/backend health JSON
  python hotpot.py swap [--seed NAME]
                               replace the active backend with a health-gated
                               replacement; optional seed file is copied over
                               proxy.py so the new generation runs new code
  python hotpot.py stop         stop the active backend generation only
"""

import argparse
import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

BASE_DIR = Path(__file__).resolve().parent
PROXY_PY = BASE_DIR / "proxy.py"
PYTHON_EXE = r"C:\Users\__USER__\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"

FRONT_HOST = "127.0.0.1"
FRONT_PORT = 18083  # the fixed URL Agnes is configured against
BACKEND_PORTS = [18084, 18085]

STATE_FILE = BASE_DIR / "hotpot-state.json"
GEN_LOG = BASE_DIR / "hotpot-gens.log"
SUP_LOG = BASE_DIR / "hotpot.log"
NGROK_EXE = r"C:\Users\__USER__\AppData\Local\Microsoft\WinGet\Links\ngrok.exe"
NGROK_TURL = "https://__NGROK_TUNNEL__"
NGROK_LOG = BASE_DIR / "ngrok.log"
NGROC_START_LOCK = BASE_DIR / ".ngrok.lock"

NO_WINDOW = 0x08000000  # CREATE_NO_WINDOW


# ---------------------------------------------------------------- logging
def log(msg: str) -> None:
    line = f"[hotpot {time.strftime('%Y-%m-%d %H:%M:%S')}] {msg}"
    print(line, flush=True)
    try:
        with open(SUP_LOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


def gen_log(msg: str) -> None:
    line = f"[gen {time.strftime('%H:%M:%S')}] {msg}"
    print(line, flush=True)
    try:
        with open(GEN_LOG, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except OSError:
        pass


# ---------------------------------------------------------------- state
class State:
    """The currently active backend generation.  Accessed under lock."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.proc: subprocess.Popen | None = None
        self.port: int = BACKEND_PORTS[0]
        self.label: str = "genesis"
        self.generation: int = 0

    def snapshot(self) -> tuple[int, int, str, "subprocess.Popen | None"]:
        with self.lock:
            return self.port, self.generation, self.label, self.proc


def spawn_backend(port: int) -> subprocess.Popen:
    env = dict(os.environ)
    env["CURSOR_PROVIDER_PROXY_PORT"] = str(port)
    out_log = open(BASE_DIR / f"proxy.gen{port}.log", "a", encoding="utf-8")
    err_log = open(BASE_DIR / f"proxy.gen{port}.err.log", "a", encoding="utf-8")
    proc = subprocess.Popen(
        [PYTHON_EXE, str(PROXY_PY)],
        cwd=str(BASE_DIR),
        env=env,
        stdout=out_log,
        stderr=err_log,
        creationflags=NO_WINDOW,
    )
    gen_log(f"spawned backend pid={proc.pid} port={port}")
    return proc


def wait_healthy(port: int, timeout: float = 20.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/health", timeout=2.0) as r:
                if r.status == 200:
                    return True
        except Exception:
            pass
        time.sleep(0.5)
    return False


# ---------------------------------------------------------------- helpers
def _kill_port_listener(port: int) -> None:
    """Best-effort terminate of whatever process owns `port` (used to retire
    an orphaned backend generation when we don't have its Popen handle)."""
    import ctypes
    # Find the owning PID via wmic/cim (works on Windows without pygetopt).
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             f"(Get-NetTCPConnection -LocalPort {port} -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1).OwningProcess"],
            capture_output=True, text=True, timeout=10,
        )
        pid_text = out.stdout.strip()
        if pid_text:
            pid = int(pid_text)
            print(f"retiring orphan listener pid={pid} on port {port}", flush=True)
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                           capture_output=True, text=True)
    except (OSError, ValueError, subprocess.SubprocessError) as e:
        gen_log(f"could not retire orphan listener on {port}: {e}")


# ---------------------------------------------------------------- frontend
HOP_BY_HOP = {"connection", "content-length", "transfer-encoding", "proxy-authenticate",
              "proxy-authorization", "te", "trailers", "upgrade"}


class Frontend(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server: "FrontServer"  # type: ignore

    def log_message(self, fmt: str, *args) -> None:
        pass  # keep stdout quiet; debug via state file

    # ---- plumbing
    def _read_body(self) -> bytes:
        te = (self.headers.get("Transfer-Encoding") or "").lower()
        if te == "chunked":
            body = b""
            while True:
                size = int(self.rfile.readline().strip() or 0, 16)
                if not size:
                    self.rfile.readline()  # trailing CRLF
                    break
                body += self.rfile.read(size)
                self.rfile.readline()
            return body
        n = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(n) if n else b""

    def _send_simple(self, status: int, payload: bytes, ct: str = "application/json") -> None:
        self.send_response(status)
        self.send_header("Content-Type", ct)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def _forward(self, body: bytes) -> None:
        st, gen, label, proc = self.server.state.snapshot()
        # proc may be None when we adopted an orphan backend (no Popen handle).
        # In that case the port liveness check in wait_healthy tells us the
        # backend is up.  If we own a Popen, use poll(); otherwise always try
        # the connection and let the OSError branch trigger recovery.
        if proc is not None and proc.poll() is not None:
            self.server.request_recovery()
            self._send_simple(503, json.dumps({"error": "backend recovering; retry shortly"}).encode())
            return
        try:
            sock = socket.create_connection(("127.0.0.1", st), timeout=15)
        except Exception as e:
            import traceback
            with open(GEN_LOG, "a", encoding="utf-8") as f:
                f.write(f"[forward-err {time.strftime('%H:%M:%S')}] connect {st}: {e!r}\n")
            self.server.request_recovery()
            self._send_simple(503, json.dumps({"error": f"backend unreachable: {e}"}).encode())
            return
        try:
            self._pipe(sock, body)
        except Exception:
            import traceback
            with open(GEN_LOG, "a", encoding="utf-8") as f:
                f.write(f"[forward-err {time.strftime('%H:%M:%S')}] pipe: {traceback.format_exc()}\n")
            try:
                self._send_simple(502, b'{"error":"forward failed"}')
            except Exception:
                pass
        finally:
            try:
                sock.close()
            except Exception:
                pass

    def _pipe(self, sock: socket.socket, body: bytes) -> None:
        st, _, _, _ = self.server.state.snapshot()
        host_hdr = f"Host: 127.0.0.1:{st}\r\n"
        # Build the raw request the backend expects (it's a plain BaseHTTPServer).
        verb = "POST" if self.command == "POST" else self.command
        path_and_query = self.path or "/"
        req = f"{verb} {path_and_query} HTTP/1.1\r\n" + host_hdr
        req += "".join(f"{k}: {v}\r\n" for k, v in self.headers.items()
                       if k.lower() not in HOP_BY_HOP)
        if "content-length" not in {k.lower() for k in self.headers}:
            req += "Content-Length: 0\r\n"
        req += "\r\n"
        sock.sendall(req.encode("utf-8") + body)

        # Read the upstream response headers.
        buf = b""
        while b"\r\n\r\n" not in buf:
            c = sock.recv(65536)
            if not c:
                break
            buf += c
        if not buf:
            self._send_simple(502, b'{"error":"upstream closed"}')
            return
        head, _, rest = buf.partition(b"\r\n\r\n")
        lines = head.decode("latin-1").split("\r\n")
        status = int(lines[0].split(" ", 2)[1]) if len(lines[0].split(" ", 2)) > 1 else 502
        resp_headers = lines[1:]

        self.send_response(status)
        upstream_len: int | None = None
        is_stream = False
        for h in resp_headers:
            k, _, v = h.partition(":")
            lk = k.strip().lower()
            if lk in HOP_BY_HOP:
                continue
            if lk == "content-length":
                try:
                    upstream_len = int(v.strip())
                except ValueError:
                    upstream_len = None
            if "text/event-stream" in v:
                is_stream = True
            self.send_header(k.strip(), v.strip())
        if is_stream:
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            self.wfile.flush()
            self._stream(sock, rest)
        else:
            # Read the full upstream body. rest holds any leading bytes pulled
            # past the header marker during the header read.
            data = rest
            if upstream_len is not None:
                need = upstream_len - len(data)
                while need > 0:
                    c = sock.recv(min(65536, need))
                    if not c:
                        break
                    data += c
                    need -= len(c)
                data = data[:upstream_len]
            else:
                # No content-length: read until the upstream closes the socket.
                while True:
                    c = sock.recv(65536)
                    if not c:
                        break
                    data += c
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    def _stream(self, sock: socket.socket, rest: bytes) -> None:
        pending = rest
        while True:
            if pending:
                self._chunk(pending)
                pending = b""
            c = sock.recv(65536)
            if not c:
                break
            self._chunk(c)
        self.wfile.write(b"0\r\n\r\n")
        self.wfile.flush()

    def _chunk(self, data: bytes) -> None:
        self.wfile.write(f"{len(data):x}\r\n".encode() + data + b"\r\n")
        self.wfile.flush()

    # ---- HTTP verbs
    def do_GET(self) -> None:
        if self.path.split("?")[0] in {"/health", "/health/liveliness", "/supervisor/health"}:
            st, gen, label, proc = self.server.state.snapshot()
            payload = json.dumps({
                "status": "ok",
                "frontend": f"{FRONT_HOST}:{FRONT_PORT}",
                "backend_port": st,
                "generation": gen,
                "label": label,
                "backend_alive": proc is not None and proc.poll() is None,
            }).encode()
            self._send_simple(200, payload)
            return
        self._forward(b"")

    def do_POST(self) -> None:
        self._forward(self._read_body())

    def do_PUT(self) -> None:
        self._forward(self._read_body())


class FrontServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, state: State) -> None:
        super().__init__((FRONT_HOST, FRONT_PORT), Frontend)
        self.state = state
        self.recovery = threading.Event()
        self.recovery_lock = threading.Lock()

    def request_recovery(self) -> None:
        with self.recovery_lock:
            if not self.recovery.is_set():
                self.recovery.set()
                threading.Thread(target=self._recovery_worker, daemon=True).start()

    def _recovery_worker(self) -> None:
        st, gen, label, proc = self.state.snapshot()
        gen_log(f"recovery requested ({label} on {st}, alive={proc is not None and proc.poll() is None})")
        time.sleep(0.5)
        # Re-check: maybe the backend is actually fine now (transient blip).
        if wait_healthy(st, timeout=2.0):
            gen_log(f"backend {st} is healthy again; aborting recovery")
            self.recovery.clear()
            return
        with self.state.lock:
            if self.state.proc is not None and self.state.proc.poll() is None:
                self.recovery.clear()
                return
        new_port = BACKEND_PORTS[1] if st == BACKEND_PORTS[0] else BACKEND_PORTS[0]
        new_proc = spawn_backend(new_port)
        if wait_healthy(new_port):
            with self.state.lock:
                self.state.proc = new_proc
                self.state.port = new_port
                self.state.generation = gen + 1
                self.state.label = f"gen{gen + 1}"
            gen_log(f"recovery OK: now {new_port} gen{gen + 1}")
        else:
            if new_proc.poll() is None:
                new_proc.kill()
            gen_log(f"recovery FAILED on {new_port}; keeping {st}")
        # Retire the old backend's listener if we have to.
        if label != "orphan":
            pass  # old Popen already terminated by the caller when relevant
        self.recovery.clear()


# ---------------------------------------------------------------- supervisor
class Supervisor:
    def __init__(self) -> None:
        self.state = State()

    # ---- run (main process)
    def start(self) -> None:
        log(f"python={PYTHON_EXE} exists={Path(PYTHON_EXE).exists()}")
        port = self._ensure_live_backend()
        front = FrontServer(self.state)
        log(f"stable frontend listening on {FRONT_HOST}:{FRONT_PORT}")
        self._ensure_ngrok()
        # Watchdog runs in a daemon thread; serve_forever blocks the main
        # thread so the process lives as long as the frontend does.
        threading.Thread(
            target=self._watchdog_loop,
            args=(front,),
            daemon=True,
        ).start()
        try:
            front.serve_forever()
        except KeyboardInterrupt:
            log("supervisor stopped by user")
        finally:
            front.server_close()

    def _ensure_live_backend(self) -> int:
        """Start (or re-attach to) a live backend generation.

        If a previous supervisor already left a healthy proxy generation on
        one of the internal ports (orphaned when it was killed), reuse that
        process instead of spawning a duplicate that cannot bind the port.
        """
        for port in BACKEND_PORTS:
            if wait_healthy(port, timeout=2.0):
                gen_log(f"found healthy orphan backend on {port}; reusing instead of spawning")
                with self.state.lock:
                    # We don't own the Popen handle for an orphan, so track
                    # it by polling the port instead of the process object.
                    self.state.proc = None
                    self.state.port = port
                    self.state.generation = 0
                    self.state.label = "orphan"
                self._adopt_orphan = port
                return port
        # No orphan alive on either internal port: spawn a fresh one.
        port = self.state.port
        proc = spawn_backend(port)
        with self.state.lock:
            self.state.proc = proc
            self.state.generation += 1
            self.state.label = f"gen{self.state.generation}"
        # proxy.py blocks on refresh_opencode_registry() at startup (up to its
        # own 20s urlopen timeout when there's no network). Give it room.
        ok = wait_healthy(port, timeout=60.0)
        gen_log(f"initial backend on {port} healthy={ok}")
        return port

    def _watchdog_loop(self, front: FrontServer) -> None:
        while True:
            st, gen, label, proc = self.state.snapshot()
            alive = proc is not None and proc.poll() is None
            STATE_FILE.write_text(json.dumps({
                "frontend": f"{FRONT_HOST}:{FRONT_PORT}",
                "backend_port": st,
                "generation": gen,
                "label": label,
                "alive": alive,
                "ts": time.time(),
            }, indent=2))
            if not alive:
                gen_log(f"watchdog: backend {label} on {st} died; recovery triggered")
                front.request_recovery()
            if front.recovery.is_set():
                front.recovery.wait(timeout=2.0)
            time.sleep(2)

    # ---- swap (hot potato)
    def swap(self, seed: str | None = None) -> None:
        old_port, old_gen, old_label, old_proc = self.state.snapshot()
        new_port = BACKEND_PORTS[1] if old_port == BACKEND_PORTS[0] else BACKEND_PORTS[0]
        if seed:
            src = BASE_DIR / seed
            if src.exists():
                PROXY_PY.write_bytes(src.read_bytes())
                gen_log(f"seeded proxy.py from {seed}")
            else:
                gen_log(f"seed {seed} not found; reusing live proxy.py")
        gen_log(f"swap: starting replacement on {new_port} (old={old_label}@{old_port})")
        new_proc = spawn_backend(new_port)
        if not wait_healthy(new_port, timeout=60.0):
            if new_proc.poll() is None:
                new_proc.kill()
            gen_log(f"swap FAILED: replacement on {new_port} not healthy; {old_label} stays up")
            return
        with self.state.lock:
            self.state.proc = new_proc
            self.state.port = new_port
            self.state.generation = old_gen + 1
            self.state.label = f"gen{old_gen + 1}"
        gen_log(f"swap: live target now {new_port} gen{old_gen + 1}; retiring {old_label}@{old_port}")
        if old_proc is not None and old_proc.poll() is None:
            old_proc.terminate()
            try:
                old_proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                old_proc.kill()
        elif old_label == "orphan":
            # Retire the orphaned generation by finding whatever process is
            # listening on old_port and terminating it (its children too).
            _kill_port_listener(old_port)
        self._ensure_ngrok()
        gen_log("swap complete")

    # ---- ngrok
    def _ensure_ngrok(self) -> None:
        if not Path(NGROK_EXE).exists():
            log("ngrok not found; skipping tunnel")
            return
        running = "ngrok.exe" in subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq ngrok.exe"],
            capture_output=True, text=True).stdout
        if running:
            return
        try:
            NGROC_START_LOCK.touch(exist_ok=True)
            p = subprocess.Popen(
                [NGROK_EXE, "http", f"{FRONT_HOST}:{FRONT_PORT}",
                 "--url", NGROK_TURL, "--log", str(NGROK_LOG), "--log-format", "logfmt"],
                cwd=str(BASE_DIR),
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=NO_WINDOW,
            )
            log(f"ngrok started pid={p.pid} url={NGROK_TURL}")
        finally:
            try:
                NGROC_START_LOCK.unlink(missing_ok=True)
            except OSError:
                pass

    # ---- stop / health helpers
    def stop_backend(self) -> None:
        st, gen, label, proc = self.state.snapshot()
        if proc is not None and proc.poll() is None:
            proc.terminate()
            log(f"stopped backend {label} on {st}")
        else:
            log("no live backend to stop")

    def health(self) -> dict:
        st, gen, label, proc = self.state.snapshot()
        out = {
            "status": "ok",
            "frontend": f"{FRONT_HOST}:{FRONT_PORT}",
            "backend_port": st,
            "generation": gen,
            "label": label,
            "backend_alive": proc is not None and proc.poll() is None,
        }
        try:
            with urllib.request.urlopen(f"http://{FRONT_HOST}:{FRONT_PORT}/supervisor/health", timeout=3) as r:
                out["frontend_responding"] = True
                out["frontend_body"] = json.loads(r.read().decode())
        except Exception as e:
            out["frontend_responding"] = False
            out["error"] = str(e)
        return out


def main() -> None:
    parser = argparse.ArgumentParser(description="cursor-provider-proxy hot-potato supervisor")
    sub = parser.add_subparsers(dest="cmd")
    sub.add_parser("run", help="stable frontend + watchdog (default)")
    sub.add_parser("health", help="print health JSON")
    p_swap = sub.add_parser("swap", help="health-gated replacement of the active backend")
    p_swap.add_argument("--seed", default=None, help="seed file name in the proxy dir copied over proxy.py")
    sub.add_parser("stop", help="stop the active backend generation only")
    args = parser.parse_args()
    cmd = args.cmd or "run"
    sup = Supervisor()

    if cmd == "health":
        print(json.dumps(sup.health(), indent=2))
        return
    if cmd == "stop":
        sup.stop_backend()
        return
    if cmd == "swap":
        sup.swap(seed=getattr(args, "seed", None))
        return
    sup.start()


if __name__ == "__main__":
    main()


