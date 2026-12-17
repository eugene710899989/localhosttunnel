"""创建、查询与关闭固定期限的 Cloudflare Quick Tunnel。"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import re
import selectors
import signal
import socket
import subprocess
import sys
import threading
import time
import uuid


class Tunnel:
    def __init__(self, port: int, *, ttl_seconds: int = 259200, path: str = "/", state_dir=None):
        if not isinstance(port, int) or not 1 <= port <= 65535:
            raise ValueError("本地端口必须介于 1 和 65535")
        if not isinstance(ttl_seconds, int) or ttl_seconds <= 0:
            raise ValueError("有效期必须为正整数秒")
        if not re.fullmatch(r"/(?:[A-Za-z0-9._~-]+/?)*", path) or any(p in {".", ".."} for p in path.split("/")):
            raise ValueError("路径必须以 / 开头，且不能包含查询参数或相对路径段")
        self.port = port
        self.ttl_seconds = ttl_seconds
        self.path = path.rstrip("/") or "/"
        self.directory = Path(state_dir or Path.cwd() / ".local-tunnel" / str(port)).resolve()
        self.state_file = self.directory / "tunnel.json"

    def read(self) -> dict:
        try:
            return json.loads(self.state_file.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}

    def write(self, state: dict) -> None:
        temporary = self.state_file.with_suffix(".tmp")
        temporary.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
        temporary.replace(self.state_file)

    @contextmanager
    def lock(self):
        self.directory.mkdir(parents=True, exist_ok=True)
        with (self.directory / "tunnel.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            yield

    def alive(self, state: dict) -> bool:
        if not state.get("pid"):
            return False
        result = subprocess.run(["ps", "-p", str(state["pid"]), "-o", "command="], capture_output=True, text=True, check=False)
        return result.returncode == 0 and "local_tunnel" in result.stdout and state["id"] in result.stdout

    def status(self) -> dict:
        state = self.read()
        if not state:
            return {"status": "absent"}
        if state["status"] == "active" and time.time() >= state["expires_at"]:
            state["status"] = "expired"
        elif state["status"] in {"active", "starting"} and not self.alive(state):
            state["status"] = "stopped"
        return state

    @classmethod
    def list(cls, state_dir=None) -> list[dict]:
        if state_dir is not None:
            files = [Path(state_dir) / "tunnel.json"]
        else:
            files = (Path.cwd() / ".local-tunnel").glob("*/tunnel.json")
        states = []
        for state_file in files:
            try:
                state = json.loads(state_file.read_text(encoding="utf-8"))
            except FileNotFoundError:
                continue
            states.append(cls(state["port"], state_dir=state_file.parent).status())
        return sorted(states, key=lambda state: state["port"])

    def _stop(self) -> None:
        state = self.read()
        if not state:
            return
        state["status"] = "stopped"
        self.write(state)
        if not self.alive(state):
            return
        os.kill(state["pid"], signal.SIGTERM)
        for _ in range(100):
            if not self.alive(state):
                return
            time.sleep(0.1)
        raise RuntimeError(f"隧道未在十秒内退出，请查看 {self.directory / 'tunnel.log'}")

    def stop(self) -> dict:
        with self.lock():
            self._stop()
        return self.status()

    def create(self) -> dict:
        with socket.create_connection(("127.0.0.1", self.port), timeout=2):
            pass
        with self.lock():
            self._stop()
            identifier = uuid.uuid4().hex
            with (self.directory / "tunnel.log").open("a", encoding="utf-8") as log:
                child = subprocess.Popen(
                    [sys.executable, "-m", "local_tunnel", "_worker", "--port", str(self.port),
                     "--ttl", f"{self.ttl_seconds}s", "--path", self.path,
                     "--state-dir", str(self.directory), "--id", identifier],
                    cwd=Path(__file__).resolve().parents[1], stdout=log, stderr=subprocess.STDOUT,
                    start_new_session=True,
                )
            try:
                for _ in range(750):
                    state = self.read()
                    if state.get("id") == identifier and state["status"] == "active":
                        return state
                    if child.poll() is not None:
                        raise RuntimeError(f"公网隧道启动失败，请查看 {self.directory / 'tunnel.log'}")
                    time.sleep(0.1)
                raise RuntimeError(f"公网隧道启动超时，请查看 {self.directory / 'tunnel.log'}")
            except BaseException:
                if child.poll() is None:
                    child.terminate()
                    child.wait(timeout=10)
                raise

    def run_worker(self, identifier: str) -> None:
        import uvicorn
        from .gateway import Gateway

        state = {"id": identifier, "pid": os.getpid(), "status": "starting",
                 "port": self.port, "path": self.path, "ttl_seconds": self.ttl_seconds}
        self.write(state)
        stopping = False

        def stop(_signum, _frame):
            nonlocal stopping
            stopping = True

        signal.signal(signal.SIGTERM, stop)
        signal.signal(signal.SIGINT, stop)
        child = None
        server = uvicorn.Server(uvicorn.Config(Gateway(self.port, self.path, state), host="127.0.0.1",
                                              port=0, log_level="warning", timeout_graceful_shutdown=1))
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        gateway_port = listener.getsockname()[1]
        thread = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 65
            while not server.started:
                if stopping or not thread.is_alive() or time.monotonic() >= deadline:
                    raise RuntimeError("公网网关启动失败")
                time.sleep(0.05)
            # 每次使用独立配置，避免继承本机其他 Named Tunnel。
            environment = {key: value for key, value in os.environ.items() if not key.startswith("TUNNEL_")}
            child = subprocess.Popen(
                ["cloudflared", "tunnel", "--config", "/dev/null", "--url", f"http://127.0.0.1:{gateway_port}",
                 "--no-autoupdate", "--protocol", "http2", "--grace-period", "2s"],
                env=environment, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            )
            selector = selectors.DefaultSelector()
            selector.register(child.stdout, selectors.EVENT_READ)
            tail = ""
            registered = False
            with selector:
                while not stopping:
                    if state["status"] == "active" and time.time() >= state["expires_at"]:
                        state["status"] = "expired"
                        break
                    if state["status"] == "starting" and time.monotonic() >= deadline:
                        raise RuntimeError("Cloudflare 隧道注册超时")
                    if child.poll() is not None or not thread.is_alive():
                        raise RuntimeError("公网隧道或网关已退出")
                    for key, _ in selector.select(timeout=0.2):
                        chunk = os.read(key.fileobj.fileno(), 16384).decode("utf-8", errors="replace")
                        print(chunk, end="", flush=True)
                        tail = (tail + chunk)[-32768:]
                        registered = registered or "Registered tunnel connection" in tail
                        match = re.search(r"https://([a-z0-9]+(?:-[a-z0-9]+)*\.trycloudflare\.com)\b", tail)
                        if state["status"] == "starting" and registered and match:
                            created = time.time()
                            state.update(origin=match[0], url=match[0] + (self.path if self.path != "/" else ""),
                                         host=match[1], created_at=created, expires_at=created + self.ttl_seconds)
                            state["status"] = "active"
                            self.write(state)
        finally:
            if state["status"] != "expired":
                state["status"] = "stopped"
            self.write(state)
            # 保持端口占用，直到 cloudflared 完全退出。
            if child is not None:
                child.terminate()
                try:
                    child.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    child.kill()
                    child.wait()
                child.stdout.close()
            server.should_exit = True
            thread.join(timeout=5)
            listener.close()


def display(state: dict) -> None:
    output = dict(state)
    for field in ("created_at", "expires_at"):
        if field in output:
            output[field] = datetime.fromtimestamp(output[field], timezone.utc).astimezone().isoformat(timespec="seconds")
    print(json.dumps(output, ensure_ascii=False, indent=2))


def display_list(states: list[dict]) -> None:
    if not states:
        print("暂无转发记录")
        return
    rows = [("PORT", "DOMAIN", "REMAINING", "PATH", "STATUS")]
    now = time.time()
    for state in states:
        remaining = max(0, int(state.get("expires_at", now) - now)) if state["status"] == "active" else 0
        parts = []
        for seconds, unit in ((86400, "d"), (3600, "h"), (60, "m"), (1, "s")):
            value, remaining = divmod(remaining, seconds)
            if value:
                parts.append(f"{value}{unit}")
        rows.append((str(state["port"]), state.get("host", "-"), " ".join(parts) or "0s",
                     state["path"], state["status"]))
    widths = [max(len(row[column]) for row in rows) for column in range(len(rows[0]))]
    for row in rows:
        print("  ".join(value.ljust(width) for value, width in zip(row, widths)).rstrip())
