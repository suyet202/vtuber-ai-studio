from __future__ import annotations

from pathlib import Path
from typing import Any

import requests

GRAPH_BASE = "https://graph.facebook.com/v21.0"
RUPLOAD_BASE = "https://rupload.facebook.com/video-upload/v21.0"


class FacebookUploader:
    """Meta Graph API uploader (DESCRIPTION ONLY, no redundant separate title):
    - Vertical (9:16) -> Facebook Page Reels
    - Horizontal (16:9) -> Facebook Page Long Video
    """

    def __init__(self, cfg: dict[str, Any]) -> None:
        fcfg = cfg["uploaders"]["facebook"]
        self.enabled = bool(fcfg.get("enabled", False))
        self.page_id = (fcfg.get("page_id") or "").strip()
        self.access_token = (fcfg.get("page_access_token") or "").strip()

    def upload(self, clip: dict[str, Any]) -> str:
        if not self.page_id or not self.access_token:
            raise RuntimeError("Thiếu page_id hoặc page_access_token của Facebook Page.")

        video_path = Path(clip["file_path"])
        if not video_path.exists():
            raise FileNotFoundError(f"Không tìm thấy file clip: {video_path}")

        # Facebook only uses the description (which already includes title, summary, links, hashtags)
        description = (clip.get("description") or "").strip()
        if not description:
            hashtags = " ".join(clip.get("hashtags_list") or [])
            description = f"{clip.get('title', '')}\n\n{hashtags}".strip()

        if clip.get("orientation") == "vertical":
            return self._upload_reel(video_path, description)
        return self._upload_page_video(video_path, description)

    def _upload_reel(self, video_path: Path, description: str) -> str:
        init_resp = requests.post(
            f"{GRAPH_BASE}/{self.page_id}/video_reels",
            data={
                "upload_phase": "start",
                "access_token": self.access_token,
            },
            timeout=60,
        )
        init_resp.raise_for_status()
        video_id = init_resp.json()["video_id"]

        file_size = video_path.stat().st_size
        with video_path.open("rb") as f:
            up_resp = requests.post(
                f"{RUPLOAD_BASE}/{video_id}",
                headers={
                    "Authorization": f"OAuth {self.access_token}",
                    "offset": "0",
                    "file_size": str(file_size),
                },
                data=f,
                timeout=600,
            )
            up_resp.raise_for_status()

        fin_resp = requests.post(
            f"{GRAPH_BASE}/{self.page_id}/video_reels",
            data={
                "upload_phase": "finish",
                "video_id": video_id,
                "video_state": "PUBLISHED",
                "description": description[:2200],
                "access_token": self.access_token,
            },
            timeout=120,
        )
        fin_resp.raise_for_status()
        return str(video_id)

    def _upload_page_video(self, video_path: Path, description: str) -> str:
        # Only send description (Facebook shows it as the post caption for long videos)
        with video_path.open("rb") as f:
            resp = requests.post(
                f"{GRAPH_BASE}/{self.page_id}/videos",
                data={
                    "description": description[:4000],
                    "access_token": self.access_token,
                },
                files={"source": (video_path.name, f, "video/mp4")},
                timeout=1200,
            )
            resp.raise_for_status()
            return str(resp.json().get("id", ""))
