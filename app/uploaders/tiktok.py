from __future__ import annotations

from pathlib import Path
from typing import Any

import requests

TIKTOK_API_BASE = "https://open.tiktokapis.com/v2"


class TikTokUploader:
    """TikTok Content Posting API v2 uploader:
    - ONLY uploads vertical 9:16 clips (NEVER uploads horizontal 16:9 long videos).
    - Uses ONLY the description as the TikTok caption.
    """

    def __init__(self, cfg: dict[str, Any]) -> None:
        tcfg = cfg["uploaders"]["tiktok"]
        self.enabled = bool(tcfg.get("enabled", False))
        self.access_token = (tcfg.get("access_token") or "").strip()
        self.post_mode = (tcfg.get("post_mode") or "inbox").strip().lower()

    def upload(self, clip: dict[str, Any]) -> str:
        # Strict rule: NEVER upload long horizontal 16:9 videos to TikTok
        if clip.get("orientation") != "vertical":
            return "skipped_horizontal"
        if not self.access_token:
            raise RuntimeError("Thiếu TikTok access_token trong config.yaml.")

        video_path = Path(clip["file_path"])
        if not video_path.exists():
            raise FileNotFoundError(f"Không tìm thấy file clip: {video_path}")

        file_size = video_path.stat().st_size
        headers = {
            "Authorization": f"Bearer {self.access_token}",
            "Content-Type": "application/json; charset=UTF-8",
        }

        # TikTok uses ONLY the description as post caption (API key is named 'title' by TikTok spec)
        description = (clip.get("description") or "").strip()
        if not description:
            hashtags = " ".join(clip.get("hashtags_list") or [])
            description = f"{clip.get('title', '')} {hashtags}".strip()

        if self.post_mode == "direct":
            init_url = f"{TIKTOK_API_BASE}/post/publish/video/init/"
            body = {
                "post_info": {
                    "title": description[:2200],
                    "privacy_level": "PUBLIC_TO_EVERYONE",
                    "disable_duet": False,
                    "disable_comment": False,
                    "disable_stitch": False,
                },
                "source_info": {
                    "source": "FILE_UPLOAD",
                    "video_size": file_size,
                    "chunk_size": file_size,
                    "total_chunk_count": 1,
                },
            }
        else:
            init_url = f"{TIKTOK_API_BASE}/post/publish/inbox/video/init/"
            body = {
                "source_info": {
                    "source": "FILE_UPLOAD",
                    "video_size": file_size,
                    "chunk_size": file_size,
                    "total_chunk_count": 1,
                }
            }

        init_resp = requests.post(init_url, headers=headers, json=body, timeout=60)
        init_resp.raise_for_status()
        payload = init_resp.json()
        err = payload.get("error") or {}
        if err.get("code") not in (None, "ok"):
            raise RuntimeError(f"TikTok init error: {err}")

        data = payload.get("data") or {}
        publish_id = data["publish_id"]
        upload_url = data["upload_url"]

        with video_path.open("rb") as f:
            put_resp = requests.put(
                upload_url,
                headers={
                    "Content-Type": "video/mp4",
                    "Content-Length": str(file_size),
                    "Content-Range": f"bytes 0-{file_size - 1}/{file_size}",
                },
                data=f,
                timeout=600,
            )
            put_resp.raise_for_status()

        return str(publish_id)
