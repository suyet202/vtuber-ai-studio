from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

import uvicorn

from app.config import load_config
from app.discord_bot import DiscordBotManager
from app.pipeline import StudioPipeline
from app.tunnel import CloudflareTunnelManager
from app.uploaders.manager import UploaderManager
from app.web.server import create_app


def _detect_lan_ip() -> str:
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"


def _detect_tailscale_ip() -> str:
    ts_bin = shutil.which("tailscale") or (
        r"C:\Program Files\Tailscale\tailscale.exe"
        if os.name == "nt" and Path(r"C:\Program Files\Tailscale\tailscale.exe").exists()
        else None
    )
    if not ts_bin:
        return ""
    try:
        res = subprocess.run([ts_bin, "ip", "-4"], capture_output=True, text=True, timeout=5)
        if res.returncode == 0:
            for line in (res.stdout or "").splitlines():
                ip = line.strip()
                if ip and "." in ip:
                    return ip
    except Exception:
        pass
    return ""


def _has_internet(timeout_sec: float = 3.0) -> bool:
    for host in ("1.1.1.1", "8.8.8.8"):
        try:
            with socket.create_connection((host, 53), timeout=timeout_sec):
                return True
        except OSError:
            continue
    return False


def _open_modern_browser(url: str) -> None:
    if os.name == "nt":
        for cand in (
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        ):
            if Path(cand).exists():
                try:
                    subprocess.Popen([cand, url])
                    return
                except Exception:
                    pass
    try:
        webbrowser.open(url)
    except Exception:
        pass


def main() -> None:
    no_browser = "--no-browser" in sys.argv
    setup_mode = "--setup" in sys.argv
    cfg = load_config()
    port = int(cfg["web"].get("port", 8765))
    host = cfg["web"].get("host", "0.0.0.0")

    pipeline = StudioPipeline()
    uploader = UploaderManager(pipeline.db)
    pipeline.uploader_manager = uploader

    discord_holder: dict[str, DiscordBotManager] = {}

    def _notify_tunnel_url(public_url: str) -> None:
        pipeline.db.log("tunnel", f"🌐 Link điều khiển Web từ xa đã mở: {public_url}")
        mgr = discord_holder.get("mgr")
        if mgr:
            mgr.send_channel_notice(
                f"🌐 **Máy vừa mở Link Điều Khiển Web Từ Xa:**\n{public_url}\n"
                f"*(Bấm vào link để xem video Full HD, quản lý Kho 3 ngăn B-Roll/SFX/Meme hoặc chỉnh cài đặt)*"
            )

    tunnel_manager = CloudflareTunnelManager(local_port=port, on_url_ready=_notify_tunnel_url)

    discord_manager = DiscordBotManager(
        db=pipeline.db,
        uploader=uploader,
        pipeline=pipeline,
        tunnel_manager=tunnel_manager,
        on_feedback=pipeline.learning.refresh_style_profile,
        on_new_ref=pipeline.trigger_now,
    )
    discord_holder["mgr"] = discord_manager

    pipeline.on_queue_full_notify = lambda cnt, lim: discord_manager.send_channel_notice(
        f"⏸️ **Đã đủ {cnt}/{lim} video chưa đăng!**\n"
        f"AI tạm nghỉ không cắt thêm VOD mới cho đỡ tốn ổ cứng. Bạn chỉ cần bấm **✅ Đăng** hoặc **❌ Không đăng** bớt ít nhất 1 video ở trên là AI tự chạy tiếp ngay!"
    )

    pipeline.brain.ensure_running()

    worker_thread = threading.Thread(target=pipeline.run_forever, name="studio-worker", daemon=True)
    worker_thread.start()

    # Smart post-outage network bootstrap: starts Web UI immediately, waits up to 3 min for Router/Wi-Fi
    # after a power outage, then connects Discord + Cloudflare Tunnel and posts a recovery report.
    def _post_boot_network_recovery() -> None:
        waited = 0
        while not _has_internet(timeout_sec=3.0) and waited < 180:
            if waited == 0:
                pipeline.db.log(
                    "recovery",
                    "⏳ Đang chờ Router / Internet có mạng trở lại sau khi khởi động máy...",
                    "WARNING",
                )
            time.sleep(5)
            waited += 5

        discord_manager.start_or_reload()
        if cfg.get("web", {}).get("enable_cloudflare_tunnel", False):
            threading.Thread(target=tunnel_manager.start, name="tunnel-boot", daemon=True).start()

        # Wait briefly for Discord bot readiness then send power-recovery / boot notice
        for _ in range(15):
            if discord_manager.is_online():
                break
            time.sleep(1)

        rec = pipeline.last_recovery_summary or {}
        ts_ip = _detect_tailscale_ip()
        extra_lines = []
        if rec.get("sources_recovered") or rec.get("clips_recovered"):
            extra_lines.append(
                f"🔄 Đã tự khôi phục **{rec.get('sources_recovered', 0)}** video nguồn và "
                f"**{rec.get('clips_recovered', 0)}** clip bị gián đoạn trước đó."
            )
        if ts_ip:
            extra_lines.append(f"🛡️ Link Tailscale nội bộ: `http://{ts_ip}:{port}`")
        if discord_manager.is_online():
            msg = "⚡ **VTuber AI Studio v1.3 vừa khởi động lại & sẵn sàng chạy 24/7!**"
            if extra_lines:
                msg += "\n" + "\n".join(extra_lines)
            discord_manager.send_channel_notice(msg)

    threading.Thread(target=_post_boot_network_recovery, name="net-recovery-boot", daemon=True).start()

    app = create_app(
        pipeline=pipeline,
        uploader=uploader,
        discord_manager=discord_manager,
        tunnel_manager=tunnel_manager,
    )

    local_url = f"http://127.0.0.1:{port}" + ("/?setup=1" if setup_mode else "")
    lan_ip = _detect_lan_ip()
    ts_ip_now = _detect_tailscale_ip()
    print("=" * 72)
    print("  VTuber AI Studio v1.3 đang chạy 24/7 (Win10 LTSC + Tự phục hồi mất điện)!")
    print(f"  - Mở trực tiếp trên máy này : {local_url}")
    if host == "0.0.0.0" and lan_ip != "127.0.0.1":
        print(f"  - Mở qua mạng LAN           : http://{lan_ip}:{port}")
    if ts_ip_now:
        print(f"  - Mở từ xa qua Tailscale    : http://{ts_ip_now}:{port}")
    print("=" * 72)

    if not no_browser:
        threading.Timer(1.6, lambda: _open_modern_browser(local_url)).start()
    uvicorn.run(app, host=host, port=port, log_level="warning")


if __name__ == "__main__":
    main()
