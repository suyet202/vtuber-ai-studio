from __future__ import annotations

from pathlib import Path
from typing import Any

from app.config import load_config, resolve_path

YOUTUBE_SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.readonly",
]


class YouTubeUploader:
    """YouTube Data API v3 uploader supporting BOTH Shorts (9:16) and Long-form (16:9)."""

    def __init__(self, cfg: dict[str, Any]) -> None:
        self.ycfg = cfg["uploaders"]["youtube"]
        self.enabled = bool(self.ycfg.get("enabled", False))
        self.secrets_path = resolve_path(
            self.ycfg.get("client_secrets_file", "credentials/youtube_client_secrets.json")
        )
        self.token_path = resolve_path(self.ycfg.get("token_file", "credentials/youtube_token.json"))
        self.default_privacy = self.ycfg.get("default_privacy", "public")
        self.category_id = str(self.ycfg.get("category_id", "20"))

    def _get_credentials(self, allow_interactive: bool = False):
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow

        creds = None
        if self.token_path.exists():
            creds = Credentials.from_authorized_user_file(str(self.token_path), YOUTUBE_SCOPES)

        if not creds or not creds.valid:
            if creds and creds.expired and creds.refresh_token:
                creds.refresh(Request())
            elif allow_interactive:
                if not self.secrets_path.exists():
                    raise FileNotFoundError(
                        f"Không tìm thấy file OAuth YouTube tại: {self.secrets_path}"
                    )
                flow = InstalledAppFlow.from_client_secrets_file(
                    str(self.secrets_path), YOUTUBE_SCOPES
                )
                creds = flow.run_local_server(port=0)
            else:
                raise RuntimeError(
                    "Chưa đăng nhập YouTube API. Hãy chạy auth_youtube.bat 1 lần để cấp quyền."
                )
            self.token_path.parent.mkdir(parents=True, exist_ok=True)
            self.token_path.write_text(creds.to_json(), encoding="utf-8")
        return creds

    def authenticate_interactive(self) -> None:
        self._get_credentials(allow_interactive=True)
        print("Đăng nhập YouTube API thành công! Token đã được lưu tại:", self.token_path)

    def upload(self, clip: dict[str, Any]) -> tuple[str, str]:
        from googleapiclient.discovery import build
        from googleapiclient.http import MediaFileUpload

        video_path = Path(clip["file_path"])
        if not video_path.exists():
            raise FileNotFoundError(f"Không tìm thấy file clip: {video_path}")

        creds = self._get_credentials(allow_interactive=False)
        youtube = build("youtube", "v3", credentials=creds)

        hashtags = list(clip.get("hashtags_list") or [])
        title = (clip.get("title") or "").strip()
        if clip.get("orientation") == "vertical" and "#shorts" not in title.lower():
            if len(title) <= 91:
                title = f"{title} #Shorts"
            if not any(h.lower() == "#shorts" for h in hashtags):
                hashtags.append("#Shorts")

        # Description already contains title + summary + user's links + hashtags
        description = (clip.get("description") or "").strip()
        if not description:
            description = f"{title}\n\n{' '.join(hashtags)}".strip()

        tags = [h.lstrip("#") for h in hashtags if h.strip()][:15]
        body = {
            "snippet": {
                "title": title[:100],
                "description": description[:4900],
                "tags": tags,
                "categoryId": self.category_id,
                "defaultLanguage": "vi",
            },
            "status": {
                "privacyStatus": self.default_privacy,
                "selfDeclaredMadeForKids": False,
            },
        }

        media = MediaFileUpload(
            str(video_path), chunksize=8 * 1024 * 1024, resumable=True, mimetype="video/mp4"
        )
        request = youtube.videos().insert(part="snippet,status", body=body, media_body=media)

        response = None
        while response is None:
            _status, response = request.next_chunk()

        video_id = response["id"]
        if clip.get("orientation") == "vertical":
            url = f"https://www.youtube.com/shorts/{video_id}"
        else:
            url = f"https://www.youtube.com/watch?v={video_id}"
        return video_id, url


if __name__ == "__main__":
    cfg = load_config()
    YouTubeUploader(cfg).authenticate_interactive()
