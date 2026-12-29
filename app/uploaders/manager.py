from __future__ import annotations

import json
import threading
from typing import Any

from app.config import load_config
from app.database import Database, utc_now
from app.uploaders.facebook import FacebookUploader
from app.uploaders.tiktok import TikTokUploader
from app.uploaders.youtube import YouTubeUploader


class UploaderManager:
    """Publishes approved clips:
    - Vertical (9:16)   -> YouTube Shorts + Facebook Reels + TikTok
    - Horizontal (16:9) -> YouTube Long + Facebook Page Video (SKIPS TikTok!)
    """

    def __init__(self, db: Database) -> None:
        self.db = db
        self._lock = threading.Lock()

    def publish_clip(self, clip_id: int) -> dict[str, Any]:
        with self._lock:
            clip = self.db.get_clip(clip_id)
            if not clip:
                return {"ok": False, "error": "Clip không tồn tại"}

            cfg = load_config()
            yt = YouTubeUploader(cfg)
            fb = FacebookUploader(cfg)
            tt = TikTokUploader(cfg)

            is_vertical = clip.get("orientation") == "vertical"
            self.db.update_clip(clip_id, status="uploading", upload_errors=None)
            self.db.log(
                "upload",
                f"Đang đăng {'video dọc 9:16' if is_vertical else 'video dài 16:9 (YT & FB)'} #{clip_id}: '{clip['title']}'",
            )

            results: dict[str, Any] = {}
            errors: dict[str, str] = {}
            updates: dict[str, Any] = {}

            enabled_for_this_clip = yt.enabled or fb.enabled or (tt.enabled and is_vertical)

            if yt.enabled:
                try:
                    vid_id, vid_url = yt.upload(clip)
                    updates["youtube_video_id"] = vid_id
                    updates["youtube_url"] = vid_url
                    results["youtube"] = vid_url
                    self.db.log("upload", f"Đã đăng YouTube clip #{clip_id}: {vid_url}")
                except Exception as e:
                    errors["youtube"] = str(e)
                    self.db.log("upload", f"Lỗi đăng YouTube clip #{clip_id}: {e}", "ERROR")

            if fb.enabled:
                try:
                    fb_id = fb.upload(clip)
                    updates["facebook_post_id"] = fb_id
                    results["facebook"] = fb_id
                    self.db.log("upload", f"Đã đăng Facebook clip #{clip_id}: ID {fb_id}")
                except Exception as e:
                    errors["facebook"] = str(e)
                    self.db.log("upload", f"Lỗi đăng Facebook clip #{clip_id}: {e}", "ERROR")

            if tt.enabled:
                if is_vertical:
                    try:
                        tt_id = tt.upload(clip)
                        updates["tiktok_publish_id"] = tt_id
                        results["tiktok"] = tt_id
                        self.db.log("upload", f"Đã đẩy TikTok clip #{clip_id}: {tt_id}")
                    except Exception as e:
                        errors["tiktok"] = str(e)
                        self.db.log("upload", f"Lỗi đăng TikTok clip #{clip_id}: {e}", "ERROR")
                else:
                    self.db.log(
                        "upload",
                        f"Bỏ qua TikTok cho clip #{clip_id} vì đây là video dài ngang 16:9 (chỉ đăng YouTube & Facebook).",
                    )

            if not enabled_for_this_clip:
                updates["status"] = "published"
                updates["published_at"] = utc_now()
                updates["upload_errors"] = "Chưa bật nền tảng upload nào trong config.yaml (chỉ đánh dấu Đã duyệt)."
                self.db.log(
                    "upload",
                    f"Clip #{clip_id} đã được duyệt! (Chưa bật API upload nên lưu cục bộ tại {clip['file_path']})",
                )
            elif results:
                updates["status"] = "published"
                updates["published_at"] = utc_now()
                if errors:
                    updates["upload_errors"] = json.dumps(errors, ensure_ascii=False)
            else:
                updates["status"] = "upload_error"
                updates["upload_errors"] = json.dumps(errors, ensure_ascii=False)

            self.db.update_clip(clip_id, **updates)
            return {"ok": bool(results) or not enabled_for_this_clip, "results": results, "errors": errors}

    def process_approved_clips(self) -> int:
        approved = self.db.list_approved_clips_to_upload()
        count = 0
        for clip in approved:
            self.publish_clip(int(clip["id"]))
            count += 1
        return count
