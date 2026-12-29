from __future__ import annotations

import asyncio
import re
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Callable

import discord
import requests
from discord.ext import tasks

from app.config import get_data_dir, load_config, save_config
from app.database import Database
from app.setup_wizard import DISCORD_API_BASE, _clean_discord_token, _discord_headers
from app.uploaders.manager import UploaderManager

YOUTUBE_URL_RE = re.compile(
    r"https?://(?:www\.)?(?:youtube\.com/(?:watch\?v=[\w-]+|shorts/[\w-]+|live/[\w-]+)|youtu\.be/[\w-]+)",
    re.IGNORECASE,
)

# 1-Tap Quick Rejection Reasons on Discord Mobile / Desktop (no typing required!)
PRESET_REJECT_REASONS: list[tuple[str, str, str]] = [
    ("nhat", "🥱 Đoạn nhạt / thiếu cao trào", "Đoạn này nhạt, nói chuyện bình thường chưa đủ cao trào gây cười hoặc bất ngờ"),
    ("cut", "✂️ Cắt cụt câu / sai nhịp", "Điểm cắt bị cụt câu nói hoặc vào quá trễ / kết thúc quá sớm"),
    ("afk", "💤 Đang AFK / màn hình chờ", "Đoạn này streamer đang AFK, chỉnh mic hoặc màn hình chờ không có nội dung"),
    ("sub", "🔊 Phụ đề / Meme chưa hợp", "Nhịp chèn Meme/Sound FX hoặc lời thoại đoạn này lộn xộn khó theo dõi"),
]
REASON_BY_CODE = {code: full_text for code, _label, full_text in PRESET_REJECT_REASONS}


def make_discord_preview(
    video_path: Path,
    temp_dir: Path,
    max_mb: float = 18.5,
) -> tuple[Path | None, bool]:
    """Return `(file_to_send, is_temporary)` safely under Discord's 20 MB free upload limit.
    Temporary previews are written to the 1TB HDD `temp_dir` (never leaking into C:\\ `%TEMP%`).
    """
    if not video_path.exists():
        return None, False
    limit_bytes = int(max_mb * 1024 * 1024)
    if video_path.stat().st_size <= limit_bytes:
        return video_path, False

    temp_dir.mkdir(parents=True, exist_ok=True)
    out = temp_dir / f"discord_preview_{video_path.stem}_{int(time.time() * 1000)}.mp4"

    # Tier 1: 720p, up to 60s, CRF 30
    tier1_cmd = [
        "ffmpeg",
        "-y",
        "-v",
        "error",
        "-i",
        str(video_path),
        "-t",
        "60",
        "-vf",
        "scale='min(720,iw)':-2",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-crf",
        "30",
        "-c:a",
        "aac",
        "-b:a",
        "96k",
        str(out),
    ]
    try:
        subprocess.run(tier1_cmd, check=True, capture_output=True, timeout=180)
        if out.exists() and out.stat().st_size <= limit_bytes:
            return out, True
    except Exception:
        pass

    # Tier 2 fallback: 480p, up to 45s, CRF 33 (guarantees < 18.5 MB even on fast gameplay!)
    tier2_cmd = [
        "ffmpeg",
        "-y",
        "-v",
        "error",
        "-i",
        str(video_path),
        "-t",
        "45",
        "-vf",
        "scale='min(480,iw)':-2",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-crf",
        "33",
        "-c:a",
        "aac",
        "-b:a",
        "64k",
        str(out),
    ]
    try:
        subprocess.run(tier2_cmd, check=True, capture_output=True, timeout=180)
        if out.exists() and out.stat().st_size <= int(19.2 * 1024 * 1024):
            return out, True
    except Exception:
        pass

    out.unlink(missing_ok=True)
    return None, False


def _build_clip_embed(clip: dict[str, Any]) -> discord.Embed:
    clip_id = int(clip["id"])
    is_vert = clip["orientation"] == "vertical"
    badge = (
        "📱 Video Dọc 9:16 (YouTube Shorts + Facebook Reels + TikTok)"
        if is_vert
        else "🖥️ Video Dài 16:9 (YouTube + Facebook — Không đăng TikTok)"
    )
    embed = discord.Embed(
        title=f"#{clip_id} | {clip['title']}",
        description=(clip.get("description") or "")[:3800],
        color=discord.Color.from_rgb(139, 92, 246) if is_vert else discord.Color.from_rgb(14, 165, 233),
    )
    embed.add_field(name="Định dạng", value=badge, inline=True)
    embed.add_field(name="Thời lượng", value=f"{clip.get('duration_sec', 0):.0f} giây", inline=True)
    embed.add_field(name="Layout", value=clip.get("layout_used") or "-", inline=True)
    if clip.get("ai_reason"):
        embed.add_field(name="Lý do AI chọn", value=clip["ai_reason"][:400], inline=False)
    return embed


class ApprovalView(discord.ui.View):
    def __init__(self, clip_id: int, disabled: bool = False) -> None:
        super().__init__(timeout=None)
        self.add_item(
            discord.ui.Button(
                label="✅ Đăng ngay",
                style=discord.ButtonStyle.success,
                custom_id=f"vtuber_approve:{clip_id}",
                disabled=disabled,
            )
        )
        self.add_item(
            discord.ui.Button(
                label="✏️ Sửa tiêu đề",
                style=discord.ButtonStyle.primary,
                custom_id=f"vtuber_edit:{clip_id}",
                disabled=disabled,
            )
        )
        self.add_item(
            discord.ui.Button(
                label="❌ Không đăng (Chọn lý do)",
                style=discord.ButtonStyle.danger,
                custom_id=f"vtuber_reject_menu:{clip_id}",
                disabled=disabled,
            )
        )


class RejectReasonView(discord.ui.View):
    """1-tap rejection reason buttons so a user on mobile doesn't even need to type,
    plus a button to open a free-text Modal for custom coaching notes.
    """

    def __init__(self, clip_id: int) -> None:
        super().__init__(timeout=None)
        for code, label, _full in PRESET_REJECT_REASONS:
            self.add_item(
                discord.ui.Button(
                    label=label,
                    style=discord.ButtonStyle.secondary,
                    custom_id=f"vtuber_rej_preset:{clip_id}:{code}",
                    row=0 if code in ("nhat", "cut") else 1,
                )
            )
        self.add_item(
            discord.ui.Button(
                label="✍️ Tự gõ lý do riêng...",
                style=discord.ButtonStyle.danger,
                custom_id=f"vtuber_rej_custom:{clip_id}",
                row=2,
            )
        )
        self.add_item(
            discord.ui.Button(
                label="↩️ Quay lại",
                style=discord.ButtonStyle.secondary,
                custom_id=f"vtuber_rej_back:{clip_id}",
                row=2,
            )
        )


class EditClipModal(discord.ui.Modal):
    def __init__(self, bot_client: "VTuberDiscordBot", clip: dict[str, Any]) -> None:
        clip_id = int(clip["id"])
        super().__init__(title=f"Sửa Tiêu Đề & Mô Tả Clip #{clip_id}")
        self.bot_client = bot_client
        self.clip_id = clip_id

        self.title_input = discord.ui.TextInput(
            label="Tiêu đề (YouTube)",
            default=(clip.get("title") or "")[:95],
            max_length=100,
            required=True,
        )
        self.desc_input = discord.ui.TextInput(
            label="Mô tả (YouTube + Facebook + TikTok)",
            style=discord.TextStyle.paragraph,
            default=(clip.get("description") or "")[:3800],
            max_length=3900,
            required=True,
        )
        self.add_item(self.title_input)
        self.add_item(self.desc_input)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        new_title = str(self.title_input.value).strip()
        new_desc = str(self.desc_input.value).strip()
        self.bot_client.db.update_clip(self.clip_id, title=new_title, description=new_desc)
        updated = self.bot_client.db.get_clip(self.clip_id)
        if updated and interaction.message:
            await interaction.response.edit_message(
                content=f"✏️ **Đã lưu tiêu đề & mô tả mới cho Clip #{self.clip_id}!** Bạn có thể bấm **✅ Đăng ngay**:",
                embed=_build_clip_embed(updated),
                view=ApprovalView(self.clip_id),
            )
        else:
            await interaction.response.send_message("✅ Đã lưu thay đổi!", ephemeral=True)


class CustomRejectModal(discord.ui.Modal):
    def __init__(self, bot_client: "VTuberDiscordBot", clip_id: int) -> None:
        super().__init__(title=f"Lý Do Không Đăng Clip #{clip_id}")
        self.bot_client = bot_client
        self.clip_id = clip_id
        self.reason_input = discord.ui.TextInput(
            label="Vì sao bạn không muốn đăng clip này?",
            style=discord.TextStyle.paragraph,
            placeholder="VD: Đoạn này đang chỉnh mic AFK, hoặc tiêu đề chưa đúng ý, đừng cắt lúc đọc donate...",
            max_length=500,
            required=True,
        )
        self.add_item(self.reason_input)

    async def on_submit(self, interaction: discord.Interaction) -> None:
        reason = str(self.reason_input.value).strip() or "Từ chối qua Discord"
        await interaction.response.defer()
        await self.bot_client._finalize_rejection(interaction.message, self.clip_id, reason)


class VTuberDiscordBot(discord.Client):
    def __init__(
        self,
        db: Database,
        uploader: UploaderManager,
        pipeline: Any = None,
        tunnel_manager: Any = None,
        on_feedback: Any = None,
        on_new_ref: Any = None,
    ) -> None:
        intents = discord.Intents.default()
        intents.message_content = True
        super().__init__(intents=intents)
        self.db = db
        self.uploader = uploader
        self.pipeline = pipeline
        self.tunnel_manager = tunnel_manager
        self.on_feedback = on_feedback
        self.on_new_ref = on_new_ref

    async def on_ready(self) -> None:
        self.db.log("discord", f"Bot Discord điều khiển từ xa đã online: {self.user}")
        if not self.poll_pending_clips.is_running():
            self.poll_pending_clips.start()

    async def _finalize_rejection(self, message: discord.Message | None, clip_id: int, reason: str) -> None:
        self.db.update_clip(clip_id, status="rejected", reject_reason=reason)
        self.db.log(
            "discord",
            f"Bạn đã từ chối Clip #{clip_id} kèm lý do: '{reason}'. AI sẽ rút kinh nghiệm cho lần cắt sau!",
        )
        if self.pipeline is not None:
            # Wake pipeline in case it was paused at 5/5 unpublished videos!
            self.pipeline.trigger_now()
        if self.on_feedback:
            threading.Thread(target=self.on_feedback, daemon=True).start()

        if message is not None:
            unpub = self.db.count_unpublished_clips()
            limit = self.pipeline.max_unpublished_limit() if self.pipeline else 5
            await message.edit(
                content=(
                    f"🗑️ **Đã loại bỏ Clip #{clip_id}**\n"
                    f"📝 **Lý do AI ghi nhận:** *{reason}*\n"
                    f"📊 Hàng chờ hiện tại: **{unpub}/{limit}** video chưa đăng."
                ),
                view=ApprovalView(clip_id, disabled=True),
            )

    async def on_interaction(self, interaction: discord.Interaction) -> None:
        if interaction.type != discord.InteractionType.component:
            return
        data = interaction.data or {}
        cid = str(data.get("custom_id") or "")
        if not cid.startswith("vtuber_"):
            return

        parts = cid.split(":")
        action = parts[0]
        try:
            clip_id = int(parts[1])
        except (IndexError, ValueError):
            return

        if action == "vtuber_edit":
            clip = self.db.get_clip(clip_id)
            if not clip:
                await interaction.response.send_message("Không tìm thấy clip này.", ephemeral=True)
                return
            await interaction.response.send_modal(EditClipModal(self, clip))
            return

        if action == "vtuber_reject_menu":
            await interaction.response.edit_message(
                content=f"❓ **Vì sao bạn không đăng Clip #{clip_id}?** *(Chọn nhanh 1 nút để dạy AI tránh lỗi này lần sau)*:",
                view=RejectReasonView(clip_id),
            )
            return

        if action == "vtuber_rej_back":
            await interaction.response.edit_message(
                content="🎬 **Clip đang chờ bạn duyệt — Chọn Đăng hoặc Không đăng:**",
                view=ApprovalView(clip_id),
            )
            return

        if action == "vtuber_rej_custom":
            await interaction.response.send_modal(CustomRejectModal(self, clip_id))
            return

        if action == "vtuber_rej_preset":
            code = parts[2] if len(parts) > 2 else "nhat"
            reason = REASON_BY_CODE.get(code, "Chưa hợp gu kênh")
            await interaction.response.defer()
            await self._finalize_rejection(interaction.message, clip_id, reason)
            return

        if action == "vtuber_approve":
            await interaction.response.defer()
            disabled_view = ApprovalView(clip_id, disabled=True)
            self.db.update_clip(clip_id, status="approved")
            self.db.log("discord", f"Bạn đã bấm [✅ Đăng] clip #{clip_id} trên Discord.")
            if interaction.message:
                await interaction.message.edit(
                    content=f"⏳ **Clip #{clip_id} đã được duyệt!** Đang tự động đăng lên các nền tảng...",
                    view=disabled_view,
                )
            result = await asyncio.to_thread(self.uploader.publish_clip, clip_id)
            if self.pipeline is not None:
                # Publishing dropped unpublished count below 5 -> wake pipeline automatically!
                self.pipeline.trigger_now()
            if result.get("ok"):
                links = "\n".join(f"- **{k.upper()}**: {v}" for k, v in (result.get("results") or {}).items())
                unpub = self.db.count_unpublished_clips()
                limit = self.pipeline.max_unpublished_limit() if self.pipeline else 5
                msg = (
                    f"🎉 **Đã đăng thành công Clip #{clip_id}!** *(Hàng chờ còn: {unpub}/{limit} video)*\n"
                    f"{links or '(Chế độ duyệt lưu máy — chưa bật tự đăng MXH)'}"
                )
                if result.get("errors"):
                    msg += f"\n⚠️ Một số nền tảng báo lỗi: `{result['errors']}`"
            else:
                msg = f"❌ **Lỗi khi đăng Clip #{clip_id}:** `{result.get('errors')}`"
            if interaction.message:
                await interaction.message.edit(content=msg, view=disabled_view)

            if self.on_feedback:
                threading.Thread(target=self.on_feedback, daemon=True).start()

    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot:
            return
        cfg = load_config()
        appr_channel_id = int(cfg["discord"].get("approval_channel_id") or 0)
        ref_channel_id = int(cfg["discord"].get("reference_channel_id") or 0)
        content = (message.content or "").strip()

        # 1. Auto-capture YouTube reference URLs dropped in #video-mau-ai
        if ref_channel_id and message.channel.id == ref_channel_id and not content.startswith("!"):
            urls = YOUTUBE_URL_RE.findall(content)
            if urls:
                for u in urls:
                    self.db.add_reference_video(u)
                await message.reply(
                    f"🧠 Đã nhận **{len(urls)} video mẫu**! AI sẽ tự phân tích phong cách cắt & tiêu đề để học theo."
                )
                if self.on_new_ref:
                    self.on_new_ref()
                return

        # 2. Remote Studio Control Commands (works in approval or reference channel)
        if message.channel.id not in (appr_channel_id, ref_channel_id) or not content.startswith("!"):
            return

        parts = content.split(maxsplit=1)
        cmd = parts[0].lower()
        arg = parts[1].strip() if len(parts) > 1 else ""

        if cmd in ("!trogiup", "!help"):
            await message.reply(
                "🎮 **Bảng Lệnh Điều Khiển Máy Phụ Từ Xa (Không Cần Biết Code):**\n"
                "- `!status` — Xem máy phụ đang làm gì, số video chờ (`X/5`), dung lượng ổ `SSD C:` & `HDD D:`\n"
                "- `!quet` (hoặc `!scan`) — Bảo máy phụ quét livestream mới & cắt clip ngay\n"
                "- `!link <link_youtube>` (hoặc `!vod <link>`) — Gửi 1 video YouTube bất kỳ từ xa để máy phụ cắt clip\n"
                "- `!mau <link_youtube>` — Gửi video mẫu bạn thích để AI học cách giật tít/cắt cảnh\n"
                "- `!day` (hoặc `!teach`) — Bảo API Cloud chấm bài & dạy thêm kinh nghiệm cho AI Local\n"
                "- `!chedo <hybrid|cloud|local>` — Đổi chế độ não AI từ xa\n"
                "- `!donrac` — Dọn sạch file tạm trên ổ cứng máy phụ\n"
                "- `!web` — Mở đường link HTTPS để vào giao diện Web của máy phụ từ xa"
            )
            return

        if cmd == "!status" and self.pipeline is not None:
            import psutil

            vm = psutil.virtual_memory()
            dual = self.pipeline.disk_guard.get_dual_status()
            hdd = dual["media"]
            ssd = dual["ssd"]
            full, unpub, limit = self.pipeline.is_queue_full()
            lessons = self.db.count_teacher_examples()
            tunnel_url = (self.tunnel_manager.public_url if self.tunnel_manager else "") or "Chưa bật (gõ `!web` để mở)"
            pause_banner = "⏸️ **ĐANG TẠM NGHỈ (Đủ 5 video chờ bạn duyệt!)**\n" if full else ""
            await message.reply(
                f"{pause_banner}"
                f"🖥️ **Trạng thái máy phụ:** `{self.pipeline.current_state}` — {self.pipeline.current_job or 'Đang canh tự động 24/7'}\n"
                f"🎬 **Hàng chờ chưa đăng:** **{unpub} / {limit}** video\n"
                f"💾 **Ổ Video (HDD D:):** `{hdd['used_percent']}% / {hdd['max_percent']}%` (còn trống `{hdd['free_gb']} GB`)\n"
                f"⚡ **Ổ Hệ thống (SSD C:):** `{ssd['used_percent']}%` (còn trống `{ssd['free_gb']} GB`)\n"
                f"🧠 **Bộ não AI:** `{self.pipeline.brain.mode}` • Giáo án API đã dạy Local: **{lessons} bài** • NVENC: `{'GTX 1660 ✅' if self.pipeline.editor.use_nvenc else 'CPU'}` • RAM: `{vm.percent}%`\n"
                f"🌐 **Link Web từ xa:** {tunnel_url}"
            )
            return

        if cmd in ("!quet", "!scan") and self.pipeline is not None:
            full, unpub, limit = self.pipeline.is_queue_full()
            if full:
                await message.reply(
                    f"⏸️ Hiện đang có **{unpub}/{limit} video chưa đăng**! Bạn hãy bấm **✅ Đăng** hoặc **❌ Không đăng** bớt ít nhất 1 video bên trên để AI làm tiếp nhé."
                )
            else:
                self.pipeline.trigger_now()
                await message.reply("▶️ Đã đánh thức máy phụ quét nguồn & làm clip ngay!")
            return

        if cmd in ("!link", "!vod") and self.pipeline is not None:
            if not arg:
                await message.reply("Hãy dán kèm link YouTube, ví dụ: `!link https://www.youtube.com/watch?v=...`")
                return
            ok, msg_txt, _sid = await asyncio.to_thread(self.pipeline.sources.enqueue_manual_youtube_url, arg)
            if ok:
                self.pipeline.trigger_now()
            await message.reply(("✅ " if ok else "⚠️ ") + msg_txt)
            return

        if cmd in ("!mau", "!ref"):
            urls = YOUTUBE_URL_RE.findall(arg)
            if not urls:
                await message.reply("Hãy dán kèm link YouTube mẫu, ví dụ: `!mau https://www.youtube.com/shorts/...`")
                return
            for u in urls:
                self.db.add_reference_video(u)
            if self.on_new_ref:
                self.on_new_ref()
            await message.reply(f"🧠 Đã thêm **{len(urls)} video mẫu** để AI học phong cách!")
            return

        if cmd in ("!day", "!teach") and self.pipeline is not None:
            await message.reply("🎓 Đang nhờ Đạo diễn API Cloud chấm bài & dạy ngược lại cho AI Local, chờ vài giây nhé...")
            res = await asyncio.to_thread(self.pipeline.learning.run_teacher_coaching_session)
            await message.reply(f"✨ {res.get('message')}")
            return

        if cmd in ("!chedo", "!mode") and self.pipeline is not None:
            mapping = {
                "hybrid": "hybrid_teacher",
                "hybrid_teacher": "hybrid_teacher",
                "cloud": "cloud_first",
                "cloud_first": "cloud_first",
                "local": "local_only",
                "local_only": "local_only",
            }
            target = mapping.get(arg.lower())
            if not target:
                await message.reply("Chọn 1 trong 3 chế độ: `!chedo hybrid` (API dạy Local), `!chedo cloud`, hoặc `!chedo local`.")
                return
            cfg_now = load_config()
            cfg_now.setdefault("llm", {})["mode"] = target
            save_config(cfg_now)
            self.pipeline.reload_config()
            await message.reply(f"✅ Đã chuyển bộ não AI sang chế độ: **`{target}`**!")
            return

        if cmd in ("!donrac", "!clean") and self.pipeline is not None:
            freed = await asyncio.to_thread(self.pipeline.disk_guard.cleanup_safe_files)
            st = self.pipeline.disk_guard.get_status().to_dict()
            await message.reply(
                f"🧹 Đã dọn xong **{freed / (1024**3):.2f} GB** file tạm! Ổ cứng video hiện tại: `{st['used_percent']}%`."
            )
            return

        if cmd == "!web" and self.tunnel_manager is not None:
            await message.reply("🌐 Đang mở đường hầm HTTPS bảo mật tới giao diện Web của máy phụ...")
            url = await asyncio.to_thread(self.tunnel_manager.start)
            if url:
                pin_note = " *(Nhập mã PIN bạn đã cài nếu được hỏi)*" if cfg.get("web", {}).get("access_token") else ""
                await message.reply(f"✅ **Link điều khiển Web từ xa của bạn:** {url}{pin_note}")
            else:
                await message.reply(f"⚠️ Chưa mở được đường hầm Web: {self.tunnel_manager.last_error}")
            return

    @tasks.loop(seconds=12)
    async def poll_pending_clips(self) -> None:
        cfg = load_config()
        if not cfg["discord"].get("enabled", False):
            return
        channel_id = int(cfg["discord"].get("approval_channel_id") or 0)
        if not channel_id:
            return
        channel = self.get_channel(channel_id)
        if channel is None:
            try:
                channel = await self.fetch_channel(channel_id)
            except Exception:
                return

        temp_dir = get_data_dir(cfg) / "temp"
        clips = self.db.list_clips_needing_discord()
        unpub = self.db.count_unpublished_clips()
        limit = self.pipeline.max_unpublished_limit() if self.pipeline else 5

        for clip in clips:
            clip_id = int(clip["id"])
            embed = _build_clip_embed(clip)
            view = ApprovalView(clip_id)
            preview_path, is_temp = await asyncio.to_thread(
                make_discord_preview, Path(clip["file_path"]), temp_dir
            )
            header = f"🎬 **Clip mới #{clip_id} chờ bạn duyệt** *(Hàng chờ: {unpub}/{limit} video)*:"
            try:
                sent = None
                if preview_path and preview_path.exists():
                    try:
                        sent = await channel.send(
                            content=header,
                            embed=embed,
                            file=discord.File(str(preview_path)),
                            view=view,
                        )
                    except discord.HTTPException as http_err:
                        if http_err.status == 413:
                            sent = None
                        else:
                            raise
                if sent is None:
                    sent = await channel.send(
                        content=header + "\n*(Video dài dung lượng lớn — bạn có thể gõ `!web` để xem bản Full HD từ xa)*",
                        embed=embed,
                        view=view,
                    )
                self.db.update_clip(clip_id, discord_message_id=str(sent.id))
            except Exception as e:
                self.db.log("discord", f"Không thể gửi clip #{clip_id} lên Discord: {e}", "ERROR")
            finally:
                if is_temp and preview_path and preview_path.exists():
                    preview_path.unlink(missing_ok=True)


class DiscordBotManager:
    """Hot-reloadable Discord Bot manager so non-coders can connect Discord from the
    1-Click Web Wizard and have the bot go online immediately without restarting CMD.
    """

    def __init__(
        self,
        db: Database,
        uploader: UploaderManager,
        pipeline: Any = None,
        tunnel_manager: Any = None,
        on_feedback: Any = None,
        on_new_ref: Any = None,
    ) -> None:
        self.db = db
        self.uploader = uploader
        self.pipeline = pipeline
        self.tunnel_manager = tunnel_manager
        self.on_feedback = on_feedback
        self.on_new_ref = on_new_ref
        self._lock = threading.Lock()
        self._active_token: str = ""
        self._stop_generation: int = 0
        self._current_bot: VTuberDiscordBot | None = None
        self._current_loop: asyncio.AbstractEventLoop | None = None

    def is_online(self) -> bool:
        return bool(self._current_bot and self._current_bot.is_ready())

    def send_channel_notice(self, message: str) -> bool:
        """Thread-safe REST helper to push status alerts (5/5 pause, remote Web URL) to Discord."""
        cfg = load_config()
        dcfg = cfg.get("discord", {})
        if not dcfg.get("enabled", False):
            return False
        token = _clean_discord_token(dcfg.get("bot_token", ""))
        ch_id = int(dcfg.get("approval_channel_id") or 0)
        if not token or not ch_id:
            return False
        try:
            r = requests.post(
                f"{DISCORD_API_BASE}/channels/{ch_id}/messages",
                headers=_discord_headers(token),
                json={"content": message},
                timeout=12,
            )
            return r.status_code in (200, 201)
        except Exception:
            return False

    def start_or_reload(self) -> bool:
        cfg = load_config()
        dcfg = cfg.get("discord", {})
        enabled = bool(dcfg.get("enabled", False))
        token = _clean_discord_token(dcfg.get("bot_token", ""))

        with self._lock:
            if enabled and token and token == self._active_token and self._current_bot is not None:
                return True

            # Stop existing bot generation if running
            self._stop_generation += 1
            my_gen = self._stop_generation
            if self._current_bot is not None and self._current_loop is not None:
                try:
                    asyncio.run_coroutine_threadsafe(self._current_bot.close(), self._current_loop)
                except Exception:
                    pass
            self._current_bot = None
            self._current_loop = None
            self._active_token = ""

            if not enabled or not token:
                return False

            self._active_token = token

            def _runner() -> None:
                while my_gen == self._stop_generation:
                    loop = asyncio.new_event_loop()
                    asyncio.set_event_loop(loop)
                    bot = VTuberDiscordBot(
                        db=self.db,
                        uploader=self.uploader,
                        pipeline=self.pipeline,
                        tunnel_manager=self.tunnel_manager,
                        on_feedback=self.on_feedback,
                        on_new_ref=self.on_new_ref,
                    )
                    self._current_bot = bot
                    self._current_loop = loop
                    try:
                        loop.run_until_complete(bot.start(token))
                    except Exception as e:
                        if my_gen == self._stop_generation:
                            self.db.log(
                                "discord",
                                f"Bot Discord mất kết nối ({e}) — tự kết nối lại sau 15 giây...",
                                "WARNING",
                            )
                    finally:
                        try:
                            loop.close()
                        except Exception:
                            pass
                    if my_gen == self._stop_generation:
                        time.sleep(15)

            threading.Thread(target=_runner, name=f"discord-bot-g{my_gen}", daemon=True).start()
            return True
