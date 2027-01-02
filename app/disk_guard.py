from __future__ import annotations

import shutil
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from app.config import get_data_dir, get_ssd_dir, get_temp_dir
from app.database import Database


@dataclass
class DiskStatus:
    path: str
    total_bytes: int
    used_bytes: int
    free_bytes: int
    used_percent: float
    max_percent: float
    max_additional_bytes: int
    within_limit: bool

    def to_dict(self) -> dict[str, Any]:
        gb = 1024 ** 3
        return {
            "path": self.path,
            "total_gb": round(self.total_bytes / gb, 2),
            "used_gb": round(self.used_bytes / gb, 2),
            "free_gb": round(self.free_bytes / gb, 2),
            "used_percent": round(self.used_percent, 2),
            "max_percent": self.max_percent,
            "budget_left_gb": round(max(0, self.max_additional_bytes) / gb, 2),
            "within_limit": self.within_limit,
        }


class DiskGuard:
    """Enforces the strict <=80% disk usage policy on the media volume (1TB HDD D:)
    while also monitoring the system/model SSD volume (256GB SSD C:).
    """

    def __init__(self, cfg: dict[str, Any], db: Database) -> None:
        self.cfg = cfg
        self.db = db
        self.data_dir = get_data_dir(cfg)
        self.ssd_dir = get_ssd_dir(cfg)
        self.max_percent = float(cfg["storage"].get("max_disk_usage_percent", 80.0))
        self.safety_buffer_bytes = int(
            float(cfg["storage"].get("safety_buffer_gb", 2.0)) * (1024 ** 3)
        )

    def _measure_volume(self, target_dir: Path, max_pct: float = 80.0) -> DiskStatus:
        target_dir.mkdir(parents=True, exist_ok=True)
        usage = shutil.disk_usage(target_dir)
        used_percent = (usage.used / usage.total) * 100.0 if usage.total > 0 else 100.0
        allowed_used_bytes = int(usage.total * (max_pct / 100.0))
        max_additional = max(0, allowed_used_bytes - usage.used - self.safety_buffer_bytes)
        return DiskStatus(
            path=str(target_dir),
            total_bytes=usage.total,
            used_bytes=usage.used,
            free_bytes=usage.free,
            used_percent=used_percent,
            max_percent=max_pct,
            max_additional_bytes=max_additional,
            within_limit=used_percent < max_pct,
        )

    def get_status(self) -> DiskStatus:
        return self._measure_volume(self.data_dir, self.max_percent)

    def get_ssd_status(self) -> DiskStatus:
        return self._measure_volume(self.ssd_dir, 90.0)

    def get_dual_status(self) -> dict[str, Any]:
        media_st = self.get_status()
        ssd_st = self.get_ssd_status()
        same_vol = (
            media_st.total_bytes == ssd_st.total_bytes
            and abs(media_st.free_bytes - ssd_st.free_bytes) < 64 * 1024 * 1024
        )
        return {
            "media": media_st.to_dict(),
            "ssd": ssd_st.to_dict(),
            "same_volume": same_vol,
        }

    def cleanup_safe_files(self) -> int:
        """Delete temporary files, processed downloaded VODs, old rejected clips,
        and (only if enabled > 0 days) old published clips.
        NEVER deletes user's own local source files unless explicitly enabled.
        Returns total bytes freed.
        """
        freed = 0

        # 1. Clear temporary render/audio/Discord preview scratch files on HDD (hidden cache + legacy temp)
        for temp_dir in (get_temp_dir(self.cfg), self.data_dir / "temp"):
            if temp_dir.exists():
                for p in temp_dir.glob("*"):
                    try:
                        if p.is_file():
                            size = p.stat().st_size
                            p.unlink(missing_ok=True)
                            freed += size
                        elif p.is_dir():
                            dir_size = sum(f.stat().st_size for f in p.rglob("*") if f.is_file())
                            shutil.rmtree(p, ignore_errors=True)
                            freed += dir_size
                    except OSError:
                        pass

        # 2. Delete already-processed downloaded YouTube VODs
        if self.cfg["storage"].get("delete_downloaded_vod_after_process", True):
            for src in self.db.list_sources(limit=200):
                if src["source_type"] == "youtube" and src["status"] == "done":
                    for key in ("file_path", "chat_path"):
                        fp = src.get(key)
                        if fp:
                            p = Path(fp)
                            if p.exists() and p.is_file():
                                try:
                                    freed += p.stat().st_size
                                    p.unlink(missing_ok=True)
                                except OSError:
                                    pass
                            self.db.update_source(src["id"], **{key: None})

        # 3. Delete old rejected clips
        rej_days = int(self.cfg["storage"].get("delete_rejected_clips_after_days", 3))
        rej_cutoff = datetime.now(timezone.utc) - timedelta(days=rej_days)
        for clip in self.db.list_clips(status="rejected", limit=200):
            try:
                updated = datetime.fromisoformat(clip["updated_at"])
                if updated < rej_cutoff:
                    p = Path(clip["file_path"])
                    if p.exists() and p.is_file():
                        freed += p.stat().st_size
                        p.unlink(missing_ok=True)
            except Exception:
                pass

        # 4. Optional cleanup of old published clips (0 = disabled / keep forever on 1TB HDD)
        pub_days = int(self.cfg["storage"].get("delete_published_clips_after_days", 0) or 0)
        if pub_days > 0:
            pub_cutoff = datetime.now(timezone.utc) - timedelta(days=pub_days)
            for clip in self.db.list_clips(status="published", limit=200):
                try:
                    pub_ts = clip.get("published_at") or clip.get("updated_at")
                    if pub_ts and datetime.fromisoformat(pub_ts) < pub_cutoff:
                        p = Path(clip["file_path"])
                        if p.exists() and p.is_file():
                            freed += p.stat().st_size
                            p.unlink(missing_ok=True)
                except Exception:
                    pass

        if freed > 0:
            self.db.log(
                "disk_guard",
                f"Đã tự dọn dẹp {freed / (1024 ** 3):.2f} GB file tạm/VOD cũ để giữ ổ cứng dưới {self.max_percent:.0f}%.",
            )
        return freed

    def can_fit_bytes(self, required_bytes: int, allow_cleanup: bool = True) -> tuple[bool, DiskStatus, str]:
        status = self.get_status()
        if status.within_limit and required_bytes <= status.max_additional_bytes:
            return True, status, "OK"

        if allow_cleanup:
            self.cleanup_safe_files()
            status = self.get_status()
            if status.within_limit and required_bytes <= status.max_additional_bytes:
                return True, status, "OK sau khi dọn dẹp file cũ"

        projected_pct = (
            ((status.used_bytes + required_bytes) / status.total_bytes) * 100.0
            if status.total_bytes > 0
            else 100.0
        )
        msg = (
            f"Bị chặn bởi giới hạn ổ cứng {self.max_percent:.0f}% ({status.path}): "
            f"hiện tại {status.used_percent:.1f}%, dự kiến sau tải {projected_pct:.1f}% "
            f"(ngân sách còn lại {status.max_additional_bytes / (1024 ** 3):.2f} GB)."
        )
        return False, status, msg
