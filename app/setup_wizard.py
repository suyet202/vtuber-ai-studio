from __future__ import annotations

from pathlib import Path
from typing import Any

import requests

from app.config import PROJECT_ROOT, load_config, save_config
from app.llm_brain import _sanitize_gemini_model

DISCORD_API_BASE = "https://discord.com/api/v10"
# Manage Channels (16) + View Channels (1024) + Send Messages (2048) +
# Embed Links (16384) + Attach Files (32768) + Read Message History (65536)
DISCORD_BOT_PERMISSIONS = 117776


def _clean_discord_token(raw_token: str) -> str:
    t = (raw_token or "").strip().strip('"').strip("'")
    if t.lower().startswith("bot "):
        t = t[4:].strip()
    return t


def _discord_headers(token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bot {token}",
        "Content-Type": "application/json",
        "User-Agent": "VTuberAIStudio (https://github.com/suyet202/vtuber-ai-studio, 1.2)",
    }


def verify_and_save_gemini_key(api_key: str, model: str = "gemini-helium") -> dict[str, Any]:
    """1-Click Gemini API connection & live verification for non-coders."""
    clean_key = (api_key or "").strip().strip('"').strip("'")
    if not clean_key:
        raise ValueError("Bạn chưa copy mã Gemini API! Hãy bấm nút Bước 1 để mở trang lấy mã, bấm Copy rồi quay lại bấm Dán nhé.")

    clean_model = _sanitize_gemini_model(model or "gemini-helium")

    from google import genai

    client = genai.Client(api_key=clean_key)
    interaction = client.interactions.create(
        model=clean_model,
        input="Trả lời đúng 1 từ: OK",
        store=False,
    )
    _ = interaction.output_text

    cfg = load_config()
    lcfg = cfg.setdefault("llm", {})
    lcfg["cloud_provider"] = "gemini"
    lcfg["gemini_api_key"] = clean_key
    lcfg["gemini_model"] = clean_model
    if lcfg.get("mode") == "local_only":
        lcfg["mode"] = "hybrid_teacher"
    else:
        lcfg.setdefault("mode", "hybrid_teacher")
    save_config(cfg)

    return {
        "ok": True,
        "model": clean_model,
        "mode": lcfg["mode"],
        "message": f"✅ Kết nối thành công với Google Gemini ({clean_model})! Chế độ 'API dạy ngược Local' đã sẵn sàng.",
    }


def inspect_discord_bot_token(raw_token: str) -> dict[str, Any]:
    """Validate pasted Discord Bot Token, auto-discover Application ID & Bot Name,
    and build a 1-click OAuth2 invite link so the user never touches URL Generator.
    """
    token = _clean_discord_token(raw_token)
    if not token or len(token) < 25:
        raise ValueError("Token Bot chưa đúng. Trong trang Discord mục 'Bot', bạn hãy bấm 'Reset Token' rồi bấm 'Copy' nhé!")

    headers = _discord_headers(token)
    me_resp = requests.get(f"{DISCORD_API_BASE}/users/@me", headers=headers, timeout=15)
    if me_resp.status_code == 401:
        raise ValueError("Token Bot không hợp lệ hoặc đã bị đổi mới. Bạn hãy bấm 'Reset Token' rồi Copy lại nhé!")
    me_resp.raise_for_status()
    me_data = me_resp.json()
    bot_id = str(me_data.get("id") or "")
    bot_name = me_data.get("username") or "VTuber AI Bot"

    app_id = bot_id
    app_resp = requests.get(f"{DISCORD_API_BASE}/oauth2/applications/@me", headers=headers, timeout=15)
    if app_resp.status_code == 200:
        app_json = app_resp.json()
        app_id = str(app_json.get("id") or bot_id)

    guilds_resp = requests.get(f"{DISCORD_API_BASE}/users/@me/guilds", headers=headers, timeout=15)
    guilds: list[dict[str, str]] = []
    if guilds_resp.status_code == 200:
        for g in guilds_resp.json() or []:
            guilds.append({"id": str(g["id"]), "name": str(g.get("name") or "Discord Server")})

    invite_url = (
        f"https://discord.com/oauth2/authorize?client_id={app_id}"
        f"&permissions={DISCORD_BOT_PERMISSIONS}&scope=bot"
    )

    cfg = load_config()
    cfg.setdefault("discord", {})["bot_token"] = token
    save_config(cfg)

    return {
        "ok": True,
        "app_id": app_id,
        "bot_name": bot_name,
        "invite_url": invite_url,
        "guilds": guilds,
        "message": (
            f"✅ Đã nhận diện Bot '{bot_name}'! "
            + (
                f"Bot đã có mặt trong Server '{guilds[0]['name']}' — bấm Bước cuối bên dưới để tự tạo kênh duyệt ngay!"
                if guilds
                else "Bây giờ hãy bấm nút màu xanh [➕ Mời Bot vào Server Discord] bên dưới nhé!"
            )
        ),
    }


def auto_provision_discord_channels(
    raw_token: str | None = None,
    guild_id: str | None = None,
    approval_channel_name: str = "duyet-video-ai",
    reference_channel_name: str = "video-mau-ai",
) -> dict[str, Any]:
    """Automatically locate the user's Discord server, create `#duyet-video-ai` & `#video-mau-ai`
    text channels (without requiring the user to copy 19-digit Channel IDs!), save config.yaml,
    and post a welcome message.
    """
    cfg = load_config()
    token = _clean_discord_token(raw_token or cfg.get("discord", {}).get("bot_token", ""))
    if not token:
        raise ValueError("Chưa có Token Bot Discord. Hãy thực hiện Bước dán Token trước nhé!")

    headers = _discord_headers(token)
    guilds_resp = requests.get(f"{DISCORD_API_BASE}/users/@me/guilds", headers=headers, timeout=15)
    guilds_resp.raise_for_status()
    guilds = guilds_resp.json() or []
    if not guilds:
        raise ValueError(
            "Bot chưa được mời vào Server Discord nào của bạn! "
            "Hãy bấm nút [➕ Mời Bot vào Server] ở bước trên, chọn Server rồi bấm lại nút này nhé."
        )

    chosen_guild = None
    if guild_id:
        for g in guilds:
            if str(g.get("id")) == str(guild_id):
                chosen_guild = g
                break
    if chosen_guild is None:
        chosen_guild = guilds[0]

    gid = str(chosen_guild["id"])
    gname = str(chosen_guild.get("name") or "Server Discord")

    ch_resp = requests.get(f"{DISCORD_API_BASE}/guilds/{gid}/channels", headers=headers, timeout=15)
    ch_resp.raise_for_status()
    channels = ch_resp.json() or []
    text_channels = [c for c in channels if int(c.get("type", -1)) == 0]

    def _find_or_create_text_channel(preferred_names: list[str], create_name: str, topic: str) -> dict[str, Any]:
        for c in text_channels:
            cname = str(c.get("name") or "").lower()
            if cname in preferred_names:
                return c
        create_resp = requests.post(
            f"{DISCORD_API_BASE}/guilds/{gid}/channels",
            headers=headers,
            json={"name": create_name, "type": 0, "topic": topic},
            timeout=15,
        )
        if create_resp.status_code in (200, 201):
            return create_resp.json()
        # Fallback if user unticked Manage Channels when inviting bot
        if text_channels:
            return text_channels[0]
        raise RuntimeError(
            f"Không thể tự tạo kênh #{create_name} (HTTP {create_resp.status_code}). "
            f"Hãy tạo 1 kênh chữ trong Server hoặc mời lại Bot với đủ quyền."
        )

    appr_ch = _find_or_create_text_channel(
        [approval_channel_name, "duyet-clip", "duyet-video"],
        approval_channel_name,
        "Kênh duyệt video tự động [✅ Đăng / ❌ Không đăng] của VTuber AI Studio",
    )
    ref_ch = _find_or_create_text_channel(
        [reference_channel_name, "video-mau"],
        reference_channel_name,
        "Thả link video YouTube mẫu bạn thích vào đây để AI tự học phong cách cắt clip!",
    )

    appr_id = int(appr_ch["id"])
    ref_id = int(ref_ch["id"])

    dcfg = cfg.setdefault("discord", {})
    dcfg["enabled"] = True
    dcfg["bot_token"] = token
    dcfg["guild_id"] = int(gid)
    dcfg["approval_channel_id"] = appr_id
    dcfg["reference_channel_id"] = ref_id
    save_config(cfg)

    welcome_text = (
        f"🎉 **VTuber AI Studio v1.2 đã tự động kết nối vào `{gname}`!**\n"
        f"- 🎬 Kênh duyệt clip: <#{appr_id}> (đủ **5 video chưa đăng** AI sẽ tự tạm nghỉ chờ bạn duyệt)\n"
        f"- 🧠 Kênh thả video mẫu cho AI học: <#{ref_id}>\n"
        f"- 📱 Trên mỗi video gửi về, bạn chỉ cần bấm **✅ Đăng ngay**, **✏️ Sửa tiêu đề**, hoặc **❌ Không đăng (chọn lý do 1 chạm)**.\n"
        f"- 💡 Gõ `!trogiup` hoặc `!status` tại đây bất cứ lúc nào để xem trạng thái máy phụ từ xa!"
    )
    try:
        requests.post(
            f"{DISCORD_API_BASE}/channels/{appr_id}/messages",
            headers=headers,
            json={"content": welcome_text},
            timeout=15,
        )
    except Exception:
        pass

    return {
        "ok": True,
        "guild_id": gid,
        "guild_name": gname,
        "approval_channel_id": str(appr_id),
        "approval_channel_name": str(appr_ch.get("name") or approval_channel_name),
        "reference_channel_id": str(ref_id),
        "reference_channel_name": str(ref_ch.get("name") or reference_channel_name),
        "message": (
            f"🎉 Hoàn tất! Đã tự chuẩn bị kênh #{appr_ch.get('name')} & #{ref_ch.get('name')} "
            f"trong Server '{gname}' và gửi tin nhắn chào mừng về Discord của bạn!"
        ),
    }


def save_youtube_client_secrets(content: bytes) -> Path:
    import json

    parsed = json.loads(content.decode("utf-8"))
    if "installed" not in parsed and "web" not in parsed:
        raise ValueError("File JSON này không phải OAuth Client ID của Google Cloud (thiếu khóa 'installed' hoặc 'web').")
    dest = PROJECT_ROOT / "credentials" / "youtube_client_secrets.json"
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(content)
    return dest
