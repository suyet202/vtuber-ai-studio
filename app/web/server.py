from __future__ import annotations

import mimetypes
import re
import secrets
import threading
from pathlib import Path
from typing import Any

import psutil
from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from pydantic import BaseModel

from app.config import PROJECT_ROOT, get_source_subfolders, load_config, save_config
from app.pipeline import StudioPipeline, is_obs_running
from app.setup_wizard import (
    auto_provision_discord_channels,
    inspect_discord_bot_token,
    save_youtube_client_secrets,
    verify_and_save_gemini_key,
)
from app.uploaders.manager import UploaderManager
from app.uploaders.youtube import YouTubeUploader

STATIC_DIR = Path(__file__).resolve().parent / "static"


class ReferenceRequest(BaseModel):
    url: str


class ManualSourceUrlRequest(BaseModel):
    url: str
    content_mode: str = "livestream"


class ClipUpdateRequest(BaseModel):
    title: str | None = None
    description: str | None = None
    hashtags: list[str] | None = None


class RejectRequest(BaseModel):
    reason: str = "Chưa hợp gu kênh"


class GeminiSetupRequest(BaseModel):
    api_key: str
    model: str = "gemini-helium"


class DiscordInspectRequest(BaseModel):
    bot_token: str


class DiscordProvisionRequest(BaseModel):
    bot_token: str | None = None
    guild_id: str | None = None


class SettingsUpdateRequest(BaseModel):
    youtube_channel_url: str | None = None
    enable_local_folder: bool | None = None
    enable_youtube_watcher: bool | None = None
    max_disk_usage_percent: float | None = None
    max_unpublished_clips: int | None = None
    create_vertical: bool | None = None
    create_horizontal: bool | None = None
    vertical_layout_mode: str | None = None
    pause_when_obs_running: bool | None = None
    ollama_model: str | None = None
    whisper_model_size: str | None = None
    whisper_initial_prompt: str | None = None
    llm_mode: str | None = None
    cloud_provider: str | None = None
    gemini_api_key: str | None = None
    gemini_model: str | None = None
    openai_base_url: str | None = None
    openai_api_key: str | None = None
    openai_model: str | None = None
    data_dir: str | None = None
    local_source_dir: str | None = None
    assets_root_dir: str | None = None
    description_links: str | None = None
    enable_broll: bool | None = None
    enable_memes: bool | None = None
    enable_sfx: bool | None = None
    enable_watermark: bool | None = None
    enable_intro_outro: bool | None = None
    web_access_token: str | None = None
    enable_cloudflare_tunnel: bool | None = None


def create_app(
    pipeline: StudioPipeline,
    uploader: UploaderManager,
    discord_manager: Any = None,
    tunnel_manager: Any = None,
) -> FastAPI:
    app = FastAPI(title="VTuber AI Studio", version="1.3.0")

    @app.middleware("http")
    async def optional_pin_auth_middleware(request: Request, call_next: Any) -> Any:
        path = request.url.path
        if not path.startswith("/api/") or path == "/api/auth/check":
            return await call_next(request)

        cfg = load_config()
        expected = (cfg.get("web", {}).get("access_token") or "").strip()
        if not expected:
            return await call_next(request)

        provided = (
            request.headers.get("X-Studio-Token")
            or request.query_params.get("token")
            or ""
        ).strip()
        if not provided or not secrets.compare_digest(provided, expected):
            return JSONResponse(
                status_code=401,
                content={"detail": "Cần nhập mã PIN điều khiển từ xa để truy cập Studio."},
            )
        return await call_next(request)

    @app.get("/", response_class=HTMLResponse)
    def index() -> HTMLResponse:
        html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
        return HTMLResponse(content=html)

    @app.get("/api/auth/check")
    def auth_check(request: Request) -> dict[str, Any]:
        cfg = load_config()
        expected = (cfg.get("web", {}).get("access_token") or "").strip()
        if not expected:
            return {"protected": False, "authenticated": True}
        provided = (request.headers.get("X-Studio-Token") or request.query_params.get("token") or "").strip()
        ok = bool(provided) and secrets.compare_digest(provided, expected)
        return {"protected": True, "authenticated": ok}

    @app.get("/api/status")
    def get_status() -> dict[str, Any]:
        cfg = load_config()
        dual_disk = pipeline.disk_guard.get_dual_status()
        vm = psutil.virtual_memory()
        acfg = cfg.get("assets", {})
        ccfg = cfg.get("content", {})
        lcfg = cfg.get("llm", {})
        dcfg = cfg.get("discord", {})
        wcfg = cfg.get("web", {})

        is_full, unpub_count, max_unpub = pipeline.is_queue_full()
        has_gemini = bool((lcfg.get("gemini_api_key") or "").strip())
        has_openai = bool((lcfg.get("openai_api_key") or "").strip())
        has_discord = bool(dcfg.get("enabled") and (dcfg.get("bot_token") or "").strip() and dcfg.get("approval_channel_id"))
        has_yt_channel = bool((cfg["sources"].get("youtube_channel_url") or "").strip())

        return {
            "state": pipeline.current_state,
            "current_job": pipeline.current_job,
            "obs_running": is_obs_running(),
            "ollama_online": pipeline.brain.local.is_available(),
            "nvenc_enabled": pipeline.editor.use_nvenc,
            "ram_used_gb": round(vm.used / (1024 ** 3), 2),
            "ram_total_gb": round(vm.total / (1024 ** 3), 2),
            "ram_percent": round(vm.percent, 1),
            "disk": dual_disk["media"],
            "dual_disk": dual_disk,
            "queue": {
                "unpublished_count": unpub_count,
                "max_unpublished": max_unpub,
                "is_full": is_full,
            },
            "llm_info": {
                "mode": lcfg.get("mode", "hybrid_teacher"),
                "cloud_configured": pipeline.brain.cloud.is_configured(),
                "cloud_label": pipeline.brain.cloud.provider_label() if pipeline.brain.cloud.is_configured() else "Chưa nối API",
                "local_model": cfg["ollama"].get("model", "qwen2.5:7b-instruct-q3_K_M"),
                "last_provider_used": pipeline.brain.last_provider_used,
                "teacher_examples_count": pipeline.db.count_teacher_examples(),
            },
            "discord_status": {
                "configured": has_discord,
                "online": bool(discord_manager and discord_manager.is_online()),
                "approval_channel_id": str(dcfg.get("approval_channel_id") or ""),
            },
            "tunnel": {
                "running": bool(tunnel_manager and tunnel_manager.is_running()),
                "public_url": (tunnel_manager.public_url if tunnel_manager else "") or "",
            },
            "setup_checklist": {
                "youtube_or_source": has_yt_channel,
                "gemini_api": has_gemini or has_openai,
                "discord_bot": has_discord,
                "is_first_run": not (has_yt_channel or has_gemini or has_discord),
            },
            "settings": {
                "youtube_channel_url": cfg["sources"].get("youtube_channel_url", ""),
                "enable_local_folder": cfg["sources"].get("enable_local_folder", True),
                "enable_youtube_watcher": cfg["sources"].get("enable_youtube_watcher", True),
                "max_disk_usage_percent": cfg["storage"].get("max_disk_usage_percent", 80.0),
                "max_unpublished_clips": cfg["editing"].get("max_unpublished_clips", 5),
                "create_vertical": cfg["editing"].get("create_vertical", True),
                "create_horizontal": cfg["editing"].get("create_horizontal", True),
                "vertical_layout_mode": cfg["editing"]["vertical"].get("layout_mode", "smart_anime_split"),
                "pause_when_obs_running": cfg["general"].get("pause_when_obs_running", False),
                "ollama_model": cfg["ollama"].get("model", "qwen2.5:7b-instruct-q3_K_M"),
                "whisper_model_size": cfg["whisper"].get("model_size", "medium"),
                "whisper_initial_prompt": cfg["whisper"].get("initial_prompt", ""),
                "llm_mode": lcfg.get("mode", "hybrid_teacher"),
                "cloud_provider": lcfg.get("cloud_provider", "gemini"),
                "gemini_model": lcfg.get("gemini_model", "gemini-helium"),
                "has_gemini_key": has_gemini,
                "openai_base_url": lcfg.get("openai_base_url", "https://api.openai.com/v1"),
                "openai_model": lcfg.get("openai_model", "gpt-4o-mini"),
                "has_openai_key": has_openai,
                "data_dir": cfg["general"].get("data_dir", "D:/VTuberAIStudio_Data"),
                "local_source_dir": cfg["general"].get("local_source_dir", "D:/VTuberAIStudio_Data/1_NGUON_VIDEO"),
                "assets_root_dir": acfg.get("root_dir", "D:/VTuberAIStudio_Data/2_KHO_TAI_NGUYEN_DUNG_LAI"),
                "resolved_local_source_dir": str(pipeline.sources.local_dir),
                "description_links": ccfg.get("description_links", ""),
                "enable_broll": acfg.get("enable_broll", True),
                "enable_memes": acfg.get("enable_memes", True),
                "enable_sfx": acfg.get("enable_sfx", True),
                "enable_watermark": acfg.get("enable_watermark", True),
                "enable_intro_outro": acfg.get("enable_intro_outro", True),
                "has_access_token": bool((wcfg.get("access_token") or "").strip()),
                "enable_cloudflare_tunnel": bool(wcfg.get("enable_cloudflare_tunnel", False)),
                "has_youtube_cookies": (PROJECT_ROOT / "credentials" / "youtube_cookies.txt").exists(),
            },
            "recovery": getattr(pipeline, "last_recovery_summary", {}),
        }

    # ---------- 1-Click Zero-Code Setup Wizard Routes ----------
    @app.post("/api/setup/gemini")
    def setup_gemini_1click(req: GeminiSetupRequest) -> dict[str, Any]:
        try:
            res = verify_and_save_gemini_key(req.api_key, req.model)
            pipeline.reload_config()
            pipeline.db.log("setup", res["message"])
            return res
        except Exception as e:
            raise HTTPException(status_code=400, detail=str(e))

    @app.post("/api/setup/discord-inspect")
    def setup_discord_inspect(req: DiscordInspectRequest) -> dict[str, Any]:
        try:
            return inspect_discord_bot_token(req.bot_token)
        except Exception as e:
            raise HTTPException(status_code=400, detail=str(e))

    @app.post("/api/setup/discord-provision")
    def setup_discord_provision(req: DiscordProvisionRequest) -> dict[str, Any]:
        try:
            res = auto_provision_discord_channels(
                raw_token=req.bot_token,
                guild_id=req.guild_id,
            )
            pipeline.reload_config()
            if discord_manager is not None:
                discord_manager.start_or_reload()
            pipeline.db.log("setup", res["message"])
            return res
        except Exception as e:
            raise HTTPException(status_code=400, detail=str(e))

    @app.post("/api/setup/youtube-secret")
    async def setup_youtube_secret(file: UploadFile = File(...)) -> dict[str, Any]:
        try:
            raw = await file.read()
            dest = save_youtube_client_secrets(raw)
            return {
                "ok": True,
                "message": f"✅ Đã lưu file khóa YouTube ({dest.name})! Bấm nút Đăng nhập YouTube bên cạnh để cấp quyền nhé.",
            }
        except Exception as e:
            raise HTTPException(status_code=400, detail=str(e))

    @app.post("/api/setup/youtube-auth")
    def setup_youtube_auth() -> dict[str, Any]:
        try:
            cfg = load_config()
            yt = YouTubeUploader(cfg)
            yt.authenticate_interactive()
            cfg.setdefault("uploaders", {}).setdefault("youtube", {})["enabled"] = True
            save_config(cfg)
            pipeline.reload_config()
            pipeline.db.log("setup", "✅ Đã đăng nhập & bật tự động đăng YouTube thành công!")
            return {"ok": True, "message": "🎉 Đã kết nối kênh YouTube thành công!"}
        except Exception as e:
            raise HTTPException(status_code=400, detail=str(e))

    @app.post("/api/setup/youtube-cookies")
    async def setup_youtube_cookies(file: UploadFile = File(...)) -> dict[str, Any]:
        raw = await file.read()
        if not raw or len(raw) > 5 * 1024 * 1024:
            raise HTTPException(status_code=400, detail="File cookies không hợp lệ (rỗng hoặc > 5MB).")
        dest = PROJECT_ROOT / "credentials" / "youtube_cookies.txt"
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(raw)
        pipeline.db.log("setup", "🍪 Đã cập nhật file youtube_cookies.txt giúp yt-dlp tải YouTube không bị chặn bot.")
        return {"ok": True, "message": "✅ Đã lưu file youtube_cookies.txt thành công!"}

    # ---------- Remote Cloudflare HTTPS Tunnel ----------
    @app.post("/api/tunnel/start")
    def start_remote_tunnel() -> dict[str, Any]:
        if tunnel_manager is None:
            raise HTTPException(status_code=400, detail="Trình quản lý Tunnel chưa được khởi tạo.")
        try:
            url = tunnel_manager.start()
            if not url:
                raise RuntimeError(tunnel_manager.last_error or "Không lấy được URL trycloudflare.")
            return {"ok": True, "public_url": url, "message": f"🌐 Đã mở link điều khiển từ xa: {url}"}
        except Exception as e:
            raise HTTPException(status_code=400, detail=str(e))

    @app.post("/api/tunnel/stop")
    def stop_remote_tunnel() -> dict[str, Any]:
        if tunnel_manager is not None:
            tunnel_manager.stop()
        return {"ok": True, "message": "Đã đóng đường hầm điều khiển từ xa."}

    # ---------- Assets & Remote Browser Asset Upload (Drawer 2: B-Roll, SFX, Meme, Logo/Intro/Outro) ----------
    @app.get("/api/assets")
    def get_assets() -> dict[str, Any]:
        return pipeline.assets.summary()

    @app.post("/api/assets/upload")
    async def upload_asset_file(
        kind: str = Form("meme"),
        mood: str = Form("funny"),
        file: UploadFile = File(...),
    ) -> dict[str, Any]:
        raw = await file.read()
        if len(raw) > 250 * 1024 * 1024:
            raise HTTPException(status_code=400, detail="File quá lớn (tối đa 250 MB mỗi nguyên liệu).")
        try:
            saved = pipeline.assets.save_uploaded_asset(
                asset_kind=kind,
                mood=mood,
                original_filename=file.filename or "asset.mp4",
                content=raw,
            )
            pipeline.db.log("assets", f"Đã tải lên kho tài nguyên dùng lại: {saved.name} ({kind}/{mood}).")
            return {
                "ok": True,
                "saved_name": saved.name,
                "message": f"✅ Đã thêm '{saved.name}' vào kho {kind.upper()}!",
                "assets": pipeline.assets.summary(),
            }
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))

    @app.get("/api/assets/file")
    def preview_asset_file(
        kind: str = Query(...),
        category: str = Query(""),
        filename: str = Query(...),
    ) -> FileResponse:
        target = pipeline.assets.resolve_asset_file(kind, category, filename)
        if not target:
            raise HTTPException(status_code=404, detail="Không tìm thấy file tài nguyên")
        mt, _ = mimetypes.guess_type(str(target))
        return FileResponse(str(target), media_type=mt or "application/octet-stream")

    @app.delete("/api/assets/file")
    def remove_asset_file(
        kind: str = Query(...),
        category: str = Query(""),
        filename: str = Query(...),
    ) -> dict[str, Any]:
        ok = pipeline.assets.delete_asset(kind, category, filename)
        if not ok:
            raise HTTPException(status_code=404, detail="Không tìm thấy file cần xóa")
        pipeline.db.log("assets", f"Đã xóa tài nguyên '{filename}' khỏi kho {kind}/{category}.")
        return {"ok": True, "assets": pipeline.assets.summary()}

    # ---------- Pipeline & Sources (Drawer 1: Livestream vs Storytelling) ----------
    @app.post("/api/trigger")
    def trigger_scan() -> dict[str, Any]:
        full, cnt, lim = pipeline.is_queue_full()
        if full:
            return {
                "ok": False,
                "message": f"⏸️ Đang có đủ {cnt}/{lim} video chưa đăng! Hãy bấm Đăng hoặc Không đăng bớt để AI chạy tiếp nhé.",
            }
        pipeline.trigger_now()
        return {"ok": True, "message": "▶️ Đã kích hoạt quét nguồn & xử lý ngay!"}

    @app.post("/api/cleanup")
    def manual_cleanup() -> dict[str, Any]:
        freed = pipeline.disk_guard.cleanup_safe_files()
        return {
            "ok": True,
            "freed_gb": round(freed / (1024 ** 3), 3),
            "disk": pipeline.disk_guard.get_status().to_dict(),
        }

    @app.get("/api/sources")
    def list_sources() -> list[dict[str, Any]]:
        return pipeline.db.list_sources(limit=50)

    @app.post("/api/sources/add-url")
    def add_manual_source_url(req: ManualSourceUrlRequest) -> dict[str, Any]:
        ok, msg, src_id = pipeline.sources.enqueue_manual_youtube_url(
            req.url, content_mode=req.content_mode
        )
        if not ok:
            raise HTTPException(status_code=400, detail=msg)
        pipeline.trigger_now()
        return {"ok": True, "id": src_id, "message": msg}

    @app.post("/api/sources/upload")
    async def upload_local_source(
        content_mode: str = Form("story"),
        file: UploadFile = File(...),
    ) -> dict[str, Any]:
        safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(file.filename or "source.mp4").name).strip("_")
        if not safe_name or Path(safe_name).suffix.lower() not in {".mp4", ".mkv", ".mov", ".webm", ".flv", ".ts", ".m4v"}:
            raise HTTPException(status_code=400, detail="Chỉ hỗ trợ file video (.mp4, .mkv, .mov, .webm).")
        subs = get_source_subfolders(load_config())
        mode_key = content_mode if content_mode in subs else "other"
        dest_dir = subs[mode_key]
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = dest_dir / safe_name
        with dest.open("wb") as out_f:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                out_f.write(chunk)
        pipeline.db.log("sources", f"Đã tải video nguồn [{mode_key}] lên Ngăn 1: {dest.name}")
        pipeline.trigger_now()
        return {
            "ok": True,
            "saved_path": str(dest),
            "message": f"✅ Đã đưa '{dest.name}' vào Ngăn 1 ({dest_dir.name}) — AI sẽ tự động quét & cắt!",
        }

    # ---------- Clips Approval & Reject with Reason ----------
    @app.get("/api/clips")
    def list_clips(status: str | None = None) -> list[dict[str, Any]]:
        return pipeline.db.list_clips(status=status, limit=100)

    @app.get("/api/clips/{clip_id}/video")
    def stream_clip_video(clip_id: int) -> FileResponse:
        clip = pipeline.db.get_clip(clip_id)
        if not clip:
            raise HTTPException(status_code=404, detail="Không tìm thấy clip")
        p = Path(clip["file_path"])
        if not p.exists():
            raise HTTPException(status_code=404, detail="File video đã bị xóa hoặc không tồn tại")
        return FileResponse(str(p), media_type="video/mp4")

    @app.patch("/api/clips/{clip_id}")
    def update_clip(clip_id: int, req: ClipUpdateRequest) -> dict[str, Any]:
        clip = pipeline.db.get_clip(clip_id)
        if not clip:
            raise HTTPException(status_code=404, detail="Không tìm thấy clip")
        updates: dict[str, Any] = {}
        if req.title is not None:
            updates["title"] = req.title.strip()
        if req.description is not None:
            updates["description"] = req.description.strip()
        if req.hashtags is not None:
            updates["hashtags"] = [h.strip() for h in req.hashtags if h.strip()]
        pipeline.db.update_clip(clip_id, **updates)
        return {"ok": True, "clip": pipeline.db.get_clip(clip_id)}

    @app.post("/api/clips/{clip_id}/approve")
    def approve_clip(clip_id: int) -> dict[str, Any]:
        clip = pipeline.db.get_clip(clip_id)
        if not clip:
            raise HTTPException(status_code=404, detail="Không tìm thấy clip")
        pipeline.db.update_clip(clip_id, status="approved")
        pipeline.db.log("web", f"Bạn đã bấm [✅ Đăng] clip #{clip_id} trên Web Dashboard.")

        def _do_upload() -> None:
            uploader.publish_clip(clip_id)
            pipeline.trigger_now()
            pipeline.learning.refresh_style_profile()

        threading.Thread(target=_do_upload, daemon=True).start()
        return {"ok": True, "message": "✅ Đã duyệt! Đang tự động đăng lên các nền tảng."}

    @app.post("/api/clips/{clip_id}/retry-upload")
    def retry_upload_clip(clip_id: int) -> dict[str, Any]:
        clip = pipeline.db.get_clip(clip_id)
        if not clip:
            raise HTTPException(status_code=404, detail="Không tìm thấy clip")
        pipeline.db.update_clip(clip_id, status="approved", upload_errors=None)

        def _do_retry() -> None:
            uploader.publish_clip(clip_id)
            pipeline.trigger_now()

        threading.Thread(target=_do_retry, daemon=True).start()
        return {"ok": True, "message": "🔄 Đang thử đăng lại clip..."}

    @app.post("/api/clips/{clip_id}/reject")
    def reject_clip(clip_id: int, req: RejectRequest) -> dict[str, Any]:
        clip = pipeline.db.get_clip(clip_id)
        if not clip:
            raise HTTPException(status_code=404, detail="Không tìm thấy clip")
        clean_reason = (req.reason or "").strip() or "Chưa hợp gu kênh"
        pipeline.db.update_clip(clip_id, status="rejected", reject_reason=clean_reason)
        pipeline.db.log("web", f"Bạn đã từ chối clip #{clip_id} với lý do: '{clean_reason}'.")
        # Dropping unpublished count from 5 -> 4 immediately unpauses the pipeline!
        pipeline.trigger_now()
        threading.Thread(target=pipeline.learning.refresh_style_profile, daemon=True).start()
        return {
            "ok": True,
            "reason": clean_reason,
            "message": f"🗑️ Đã loại bỏ clip & dạy AI tránh lỗi: '{clean_reason}'",
        }

    # ---------- Learning & Cloud-Teacher Coaching ----------
    @app.get("/api/learning")
    def get_learning_state() -> dict[str, Any]:
        return {
            "style_profile": pipeline.db.get_style_profile(),
            "references": pipeline.db.list_reference_videos(),
            "teacher_examples": pipeline.db.list_teacher_examples(limit=10),
        }

    @app.post("/api/learning/references")
    def add_reference(req: ReferenceRequest) -> dict[str, Any]:
        url = req.url.strip()
        if not url.startswith("http"):
            raise HTTPException(status_code=400, detail="Vui lòng nhập đường dẫn YouTube hợp lệ")
        ref_id = pipeline.db.add_reference_video(url)
        pipeline.trigger_now()
        return {"ok": True, "id": ref_id, "message": "🧠 Đã thêm video mẫu! AI sẽ tự phân tích ngay."}

    @app.delete("/api/learning/references/{ref_id}")
    def delete_reference(ref_id: int) -> dict[str, Any]:
        pipeline.db.delete_reference_video(ref_id)
        return {"ok": True}

    @app.post("/api/learning/refresh")
    def refresh_learning() -> dict[str, Any]:
        def _job() -> None:
            pipeline.learning.process_pending_references()
            pipeline.learning.update_published_clip_stats(force=True)
            pipeline.learning.refresh_style_profile()

        threading.Thread(target=_job, daemon=True).start()
        return {"ok": True, "message": "Đang cập nhật lượt view YouTube và tối ưu lại Hồ sơ phong cách..."}

    @app.post("/api/learning/teach")
    def trigger_teacher_coaching() -> dict[str, Any]:
        res = pipeline.learning.run_teacher_coaching_session()
        return res

    # ---------- Settings ----------
    @app.post("/api/settings")
    def update_settings(req: SettingsUpdateRequest) -> dict[str, Any]:
        cfg = load_config()
        if req.youtube_channel_url is not None:
            cfg["sources"]["youtube_channel_url"] = req.youtube_channel_url.strip()
        if req.enable_local_folder is not None:
            cfg["sources"]["enable_local_folder"] = req.enable_local_folder
        if req.enable_youtube_watcher is not None:
            cfg["sources"]["enable_youtube_watcher"] = req.enable_youtube_watcher
        if req.max_disk_usage_percent is not None:
            cfg["storage"]["max_disk_usage_percent"] = max(40.0, min(90.0, float(req.max_disk_usage_percent)))
        if req.max_unpublished_clips is not None:
            cfg["editing"]["max_unpublished_clips"] = max(1, min(50, int(req.max_unpublished_clips)))
        if req.create_vertical is not None:
            cfg["editing"]["create_vertical"] = req.create_vertical
        if req.create_horizontal is not None:
            cfg["editing"]["create_horizontal"] = req.create_horizontal
        if req.vertical_layout_mode is not None:
            cfg["editing"]["vertical"]["layout_mode"] = req.vertical_layout_mode
        if req.pause_when_obs_running is not None:
            cfg["general"]["pause_when_obs_running"] = req.pause_when_obs_running
        if req.ollama_model is not None and req.ollama_model.strip():
            cfg["ollama"]["model"] = req.ollama_model.strip()
        if req.whisper_model_size is not None:
            cfg["whisper"]["model_size"] = req.whisper_model_size.strip()
        if req.whisper_initial_prompt is not None:
            cfg["whisper"]["initial_prompt"] = req.whisper_initial_prompt.strip()

        lcfg = cfg.setdefault("llm", {})
        if req.llm_mode is not None:
            lcfg["mode"] = req.llm_mode.strip()
        if req.cloud_provider is not None:
            lcfg["cloud_provider"] = req.cloud_provider.strip()
        if req.gemini_api_key is not None and req.gemini_api_key.strip():
            lcfg["gemini_api_key"] = req.gemini_api_key.strip()
        if req.gemini_model is not None and req.gemini_model.strip():
            lcfg["gemini_model"] = req.gemini_model.strip()
        if req.openai_base_url is not None and req.openai_base_url.strip():
            lcfg["openai_base_url"] = req.openai_base_url.strip()
        if req.openai_api_key is not None and req.openai_api_key.strip():
            lcfg["openai_api_key"] = req.openai_api_key.strip()
        if req.openai_model is not None and req.openai_model.strip():
            lcfg["openai_model"] = req.openai_model.strip()

        if req.data_dir is not None and req.data_dir.strip():
            cfg["general"]["data_dir"] = req.data_dir.strip()
        if req.local_source_dir is not None and req.local_source_dir.strip():
            cfg["general"]["local_source_dir"] = req.local_source_dir.strip()
        if req.assets_root_dir is not None and req.assets_root_dir.strip():
            cfg.setdefault("assets", {})["root_dir"] = req.assets_root_dir.strip()

        if req.description_links is not None:
            cfg.setdefault("content", {})["description_links"] = req.description_links.strip()
        if req.enable_broll is not None:
            cfg.setdefault("assets", {})["enable_broll"] = req.enable_broll
        if req.enable_memes is not None:
            cfg.setdefault("assets", {})["enable_memes"] = req.enable_memes
        if req.enable_sfx is not None:
            cfg.setdefault("assets", {})["enable_sfx"] = req.enable_sfx
        if req.enable_watermark is not None:
            cfg.setdefault("assets", {})["enable_watermark"] = req.enable_watermark
        if req.enable_intro_outro is not None:
            cfg.setdefault("assets", {})["enable_intro_outro"] = req.enable_intro_outro

        wcfg = cfg.setdefault("web", {})
        if req.web_access_token is not None:
            # "__CLEAR__" clears PIN; non-empty sets new PIN
            if req.web_access_token == "__CLEAR__":
                wcfg["access_token"] = ""
            elif req.web_access_token.strip():
                wcfg["access_token"] = req.web_access_token.strip()
        if req.enable_cloudflare_tunnel is not None:
            wcfg["enable_cloudflare_tunnel"] = req.enable_cloudflare_tunnel

        save_config(cfg)
        pipeline.reload_config()
        pipeline.trigger_now()
        pipeline.db.log("settings", "Đã lưu cấu hình mới từ giao diện Web.")
        return {"ok": True}

    @app.get("/api/logs")
    def get_logs() -> list[dict[str, Any]]:
        return pipeline.db.get_logs(limit=80)

    return app
