from __future__ import annotations

import socket
import sys
import threading
import webbrowser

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
                f"🌐 **Máy phụ vừa mở Link Điều Khiển Web Từ Xa:**\n{public_url}\n"
                f"*(Bấm vào link để xem video Full HD, tải Meme/SFX lên máy phụ hoặc chỉnh cài đặt)*"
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

    discord_manager.start_or_reload()

    if cfg.get("web", {}).get("enable_cloudflare_tunnel", False):
        threading.Thread(target=tunnel_manager.start, name="tunnel-boot", daemon=True).start()

    app = create_app(
        pipeline=pipeline,
        uploader=uploader,
        discord_manager=discord_manager,
        tunnel_manager=tunnel_manager,
    )

    local_url = f"http://127.0.0.1:{port}" + ("/?setup=1" if setup_mode else "")
    lan_ip = _detect_lan_ip()
    print("=" * 72)
    print("  VTuber AI Studio v1.2 đang chạy 24/7 (Bản 1-Click Không Cần Biết Code)!")
    print(f"  - Mở trực tiếp trên máy này : {local_url}")
    if host == "0.0.0.0" and lan_ip != "127.0.0.1":
        print(f"  - Mở qua mạng nội bộ / VPN  : http://{lan_ip}:{port}")
    print("=" * 72)

    if not no_browser:
        threading.Timer(1.6, lambda: webbrowser.open(local_url)).start()
    uvicorn.run(app, host=host, port=port, log_level="warning")


if __name__ == "__main__":
    main()
