from __future__ import annotations

import os
import re
import shutil
import subprocess
import threading
import time
import urllib.request
from pathlib import Path
from typing import Callable

from app.config import PROJECT_ROOT

TRYCLOUDFLARE_URL_RE = re.compile(r"https://[a-zA-Z0-9-]+\.trycloudflare\.com")
CLOUDFLARED_WIN_URL = "https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-windows-amd64.exe"


class CloudflareTunnelManager:
    """1-Click HTTPS Quick Tunnel so a non-coder can open the remote spare PC's Web Dashboard
    from anywhere without router port-forwarding or static IP configuration.
    """

    def __init__(self, local_port: int = 8765, on_url_ready: Callable[[str], None] | None = None) -> None:
        self.local_port = local_port
        self.on_url_ready = on_url_ready
        self._proc: subprocess.Popen[str] | None = None
        self._lock = threading.Lock()
        self.public_url: str = ""
        self.last_error: str = ""

    def _ensure_binary(self) -> str:
        found = shutil.which("cloudflared")
        if found:
            return found

        tools_dir = PROJECT_ROOT / "credentials"
        tools_dir.mkdir(parents=True, exist_ok=True)
        bin_path = tools_dir / ("cloudflared.exe" if os.name == "nt" else "cloudflared")
        if bin_path.exists() and bin_path.stat().st_size > 1_000_000:
            return str(bin_path)

        if os.name == "nt":
            urllib.request.urlretrieve(CLOUDFLARED_WIN_URL, str(bin_path))
            return str(bin_path)

        raise RuntimeError(
            "Chưa tìm thấy công cụ cloudflared trên máy. Trên Windows hệ thống sẽ tự động tải về trong 1 cú click."
        )

    def is_running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def start(self, wait_for_url_sec: float = 18.0) -> str:
        with self._lock:
            if self.is_running() and self.public_url:
                return self.public_url

            self.stop()
            self.public_url = ""
            self.last_error = ""
            binary = self._ensure_binary()

            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            self._proc = subprocess.Popen(
                [
                    binary,
                    "tunnel",
                    "--url",
                    f"http://127.0.0.1:{self.local_port}",
                    "--no-autoupdate",
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="ignore",
                creationflags=creationflags,
            )

            ready_event = threading.Event()

            def _reader() -> None:
                assert self._proc is not None and self._proc.stdout is not None
                for line in self._proc.stdout:
                    m = TRYCLOUDFLARE_URL_RE.search(line)
                    if m and not self.public_url:
                        self.public_url = m.group(0)
                        ready_event.set()
                        if self.on_url_ready:
                            try:
                                self.on_url_ready(self.public_url)
                            except Exception:
                                pass

            threading.Thread(target=_reader, name="cloudflared-reader", daemon=True).start()

        deadline = time.time() + wait_for_url_sec
        while time.time() < deadline:
            if ready_event.wait(timeout=0.5):
                return self.public_url
            if self._proc and self._proc.poll() is not None:
                break

        if not self.public_url:
            self.last_error = "Đang khởi tạo đường hầm Cloudflare (hãy kiểm tra kết nối mạng trên máy phụ)."
        return self.public_url

    def stop(self) -> None:
        if self._proc is not None:
            try:
                self._proc.terminate()
                self._proc.wait(timeout=4)
            except Exception:
                try:
                    self._proc.kill()
                except Exception:
                    pass
            self._proc = None
        self.public_url = ""
