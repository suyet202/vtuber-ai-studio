from __future__ import annotations

import json
import subprocess
import time
from pathlib import Path
from typing import Any

from app.config import (
    PROJECT_ROOT,
    get_data_dir,
    get_downloads_dir,
    get_local_source_dir,
    get_source_subfolders,
    resolve_path,
)
from app.database import Database
from app.disk_guard import DiskGuard

VIDEO_EXTENSIONS = {".mp4", ".mkv", ".mov", ".webm", ".flv", ".ts", ".m4v"}


def probe_video_duration(file_path: str | Path) -> float:
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "default=noprint_wrappers=1:nokey=1",
        str(file_path),
    ]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=30)
        if res.returncode == 0 and res.stdout.strip():
            return float(res.stdout.strip())
    except Exception:
        pass
    return 0.0


def is_file_write_complete(path: Path, wait_sec: float = 3.0) -> bool:
    try:
        size1 = path.stat().st_size
        if size1 <= 0:
            return False
        time.sleep(wait_sec)
        size2 = path.stat().st_size
        return size1 == size2
    except OSError:
        return False


class SourceManager:
    """Manages BOTH local source videos (Livestream / Storytelling / Other) and automatic/manual YouTube VOD downloads."""

    def __init__(self, cfg: dict[str, Any], db: Database, disk_guard: DiskGuard) -> None:
        self.cfg = cfg
        self.db = db
        self.disk_guard = disk_guard
        self.data_dir = get_data_dir(cfg)
        self.local_dir = get_local_source_dir(cfg)
        self.source_subfolders = get_source_subfolders(cfg)
        self.downloads_dir = get_downloads_dir(cfg)
        self.downloads_dir.mkdir(parents=True, exist_ok=True)

    def _yt_dlp_cmd(self, *args: str) -> list[str]:
        cmd = ["yt-dlp"]
        cookies_rel = (self.cfg.get("sources", {}).get("cookies_file") or "").strip()
        if cookies_rel:
            cpath = resolve_path(cookies_rel) if not Path(cookies_rel).is_absolute() else Path(cookies_rel)
            if not cpath.exists():
                cpath = PROJECT_ROOT / cookies_rel
            if cpath.exists() and cpath.is_file() and cpath.stat().st_size > 0:
                cmd.extend(["--cookies", str(cpath)])
        cmd.extend(args)
        return cmd

    def _preferred_format_selector(self) -> str:
        """Prefer H.264 (`avc1`) on GTX 1660 (TU116 NVDEC + i5-9400F lack hardware AV1 decode)."""
        max_h = int(self.cfg["sources"].get("max_download_height", 1080))
        if self.cfg["sources"].get("prefer_h264", True):
            return (
                f"bestvideo[height<={max_h}][vcodec^=avc1][ext=mp4]+bestaudio[ext=m4a]/"
                f"bestvideo[height<={max_h}][ext=mp4]+bestaudio[ext=m4a]/"
                f"best[height<={max_h}][ext=mp4]/best"
            )
        return f"bestvideo[height<={max_h}][ext=mp4]+bestaudio[ext=m4a]/best[height<={max_h}][ext=mp4]/best"

    def _infer_content_mode(self, path: Path) -> str:
        low_parts = [p.lower() for p in path.parts]
        if any("ke_chuyen" in p or "story" in p for p in low_parts):
            return "story"
        if any("nguon_khac" in p or "other" in p for p in low_parts):
            return "other"
        return "livestream"

    def scan_local_sources(self) -> int:
        if not self.cfg["sources"].get("enable_local_folder", True):
            return 0
        added = 0
        scan_targets: list[tuple[Path, str]] = [
            (self.source_subfolders["livestream"], "livestream"),
            (self.source_subfolders["story"], "story"),
            (self.source_subfolders["other"], "other"),
            (self.local_dir, "livestream"),
        ]
        # Backward compatibility: also scan legacy D:/VTuberAIStudio_Data/sources_local if present
        legacy_local = self.data_dir / "sources_local"
        if legacy_local.exists() and legacy_local.resolve() != self.local_dir.resolve():
            scan_targets.append((legacy_local, "livestream"))

        seen_paths: set[Path] = set()
        for folder, default_mode in scan_targets:
            if not folder.exists():
                continue
            for path in sorted(folder.iterdir()):
                if not path.is_file() or path.suffix.lower() not in VIDEO_EXTENSIONS:
                    continue
                if path.name.endswith(".part") or path.name.endswith(".tmp"):
                    continue
                rp = path.resolve()
                if rp in seen_paths:
                    continue
                seen_paths.add(rp)

                ext_id = f"local::{rp}"
                if self.db.get_source_by_external_id(ext_id):
                    continue

                if not is_file_write_complete(path, wait_sec=3.0):
                    self.db.log(
                        "sources",
                        f"File local '{path.name}' đang được ghi (chưa kết thúc) — sẽ kiểm tra lại ở lượt sau.",
                    )
                    continue

                chat_path = None
                for cand in [
                    path.with_suffix(".live_chat.json"),
                    path.with_name(f"{path.stem}.live_chat.json"),
                ]:
                    if cand.exists():
                        chat_path = str(cand.resolve())
                        break

                duration = probe_video_duration(path)
                if duration <= 0:
                    continue
                size_bytes = path.stat().st_size
                mode = default_mode if default_mode != "livestream" else self._infer_content_mode(path)
                self.db.upsert_source(
                    source_type="local",
                    content_mode=mode,
                    external_id=ext_id,
                    title=path.stem,
                    file_path=str(rp),
                    chat_path=chat_path,
                    duration_sec=duration,
                    file_size_bytes=size_bytes,
                    status="queued",
                )
                mode_label = "Kể chuyện (Story)" if mode == "story" else "Livestream/Highlight"
                self.db.log(
                    "sources",
                    f"Phát hiện video nguồn [{mode_label}]: {path.name} ({duration/60:.1f} phút).",
                )
                added += 1
        return added

    def _fetch_video_info(self, url: str) -> dict[str, Any] | None:
        fmt = self._preferred_format_selector()
        cmd = self._yt_dlp_cmd("-f", fmt, "--dump-single-json", "--no-playlist", url)
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
            if res.returncode == 0 and res.stdout.strip():
                return json.loads(res.stdout)
        except Exception:
            pass
        return None

    @staticmethod
    def _is_stream_still_active(meta: dict[str, Any]) -> bool:
        if meta.get("is_live") is True:
            return True
        live_status = (meta.get("live_status") or "").lower()
        if live_status in ("is_live", "is_upcoming", "post_live"):
            return True
        return False

    def enqueue_manual_youtube_url(
        self,
        url: str,
        content_mode: str = "livestream",
    ) -> tuple[bool, str, int | None]:
        """Allow remote queueing of a specific YouTube video/VOD link from Discord or Web UI."""
        url = (url or "").strip()
        if not url.startswith("http"):
            return False, "Đường dẫn YouTube không hợp lệ.", None
        meta = self._fetch_video_info(url)
        if not meta:
            return False, "Không đọc được thông tin video YouTube (hãy kiểm tra link hoặc kết nối mạng).", None
        if self._is_stream_still_active(meta):
            return False, "Buổi livestream này vẫn đang phát! Hãy đợi live kết thúc rồi gửi lại nhé.", None
        vid_id = meta.get("id")
        if not vid_id:
            return False, "Không tìm thấy ID video YouTube.", None
        ext_id = f"yt::{vid_id}"
        existing = self.db.get_source_by_external_id(ext_id)
        if existing:
            return True, f"Video '{existing['title']}' đã có sẵn trong danh sách (#{existing['id']}, trạng thái: {existing['status']}).", int(existing["id"])
        title = meta.get("title") or f"YouTube VOD {vid_id}"
        dur = float(meta.get("duration") or 0)
        clean_mode = content_mode if content_mode in ("livestream", "story", "other") else "livestream"
        src_id = self.db.upsert_source(
            source_type="youtube",
            content_mode=clean_mode,
            external_id=ext_id,
            title=title,
            url=f"https://www.youtube.com/watch?v={vid_id}",
            duration_sec=dur,
            status="queued",
        )
        mode_lbl = "Kể chuyện" if clean_mode == "story" else "Livestream/Highlight"
        self.db.log("sources", f"Đã thêm VOD YouTube [{mode_lbl}] từ xa: '{title}' ({dur/60:.1f} phút).")
        return True, f"Đã xếp hàng [{mode_lbl}] '{title}' ({dur/60:.1f} phút) — AI sẽ tự động tải & cắt clip!", src_id

    def scan_youtube_streams(self) -> int:
        if not self.cfg["sources"].get("enable_youtube_watcher", True):
            return 0
        channel_url = (self.cfg["sources"].get("youtube_channel_url") or "").strip()
        if not channel_url:
            return 0

        streams_url = channel_url.rstrip("/")
        if not streams_url.endswith("/streams") and "watch?v=" not in streams_url:
            streams_url = f"{streams_url}/streams"

        max_check = int(self.cfg["sources"].get("max_streams_to_check", 5))
        min_dur = float(self.cfg["sources"].get("min_vod_duration_minutes", 10)) * 60.0

        cmd = self._yt_dlp_cmd(
            "--flat-playlist",
            "--dump-json",
            "--playlist-end",
            str(max_check),
            streams_url,
        )
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
            if res.returncode != 0:
                self.db.log("sources", f"Lỗi quét kênh YouTube: {res.stderr.strip()[:250]}", "WARNING")
                return 0
        except Exception as e:
            self.db.log("sources", f"Không thể gọi yt-dlp để quét kênh YouTube: {e}", "ERROR")
            return 0

        added = 0
        for line in res.stdout.splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                entry = json.loads(line)
            except json.JSONDecodeError:
                continue

            video_id = entry.get("id")
            if not video_id:
                continue
            ext_id = f"yt::{video_id}"
            if self.db.get_source_by_external_id(ext_id):
                continue

            if self._is_stream_still_active(entry):
                self.db.log(
                    "sources",
                    f"Livestream '{entry.get('title', video_id)}' đang phát / chưa kết thúc — chờ xong hoàn toàn mới tải VOD.",
                )
                continue

            url = entry.get("url") or f"https://www.youtube.com/watch?v={video_id}"
            if not url.startswith("http"):
                url = f"https://www.youtube.com/watch?v={video_id}"

            full_meta = self._fetch_video_info(url)
            if not full_meta:
                continue
            if self._is_stream_still_active(full_meta):
                self.db.log(
                    "sources",
                    f"Livestream '{full_meta.get('title', video_id)}' vẫn đang live hoặc YouTube đang xử lý VOD — sẽ kiểm tra lại lượt sau.",
                )
                continue

            duration = float(full_meta.get("duration") or entry.get("duration") or 0)
            if duration <= 0 or duration < min_dur:
                continue

            title = full_meta.get("title") or entry.get("title") or f"Livestream {video_id}"
            self.db.upsert_source(
                source_type="youtube",
                external_id=ext_id,
                title=title,
                url=url,
                duration_sec=duration,
                status="queued",
            )
            self.db.log(
                "sources",
                f"Stream đã kết thúc & có VOD hoàn chỉnh: '{title}' ({duration/60:.1f} phút) — xếp hàng tải về chạy local.",
            )
            added += 1
        return added

    def estimate_youtube_filesize(self, url: str) -> tuple[int, float, bool]:
        meta = self._fetch_video_info(url)
        if meta:
            duration = float(meta.get("duration") or 0)
            still_live = self._is_stream_still_active(meta)
            size = int(meta.get("filesize") or meta.get("filesize_approx") or 0)
            if size == 0 and meta.get("requested_formats"):
                size = sum(
                    int(f.get("filesize") or f.get("filesize_approx") or 0)
                    for f in meta["requested_formats"]
                )
            if size == 0 and duration > 0:
                size = int(duration * 450_000)
            return size, duration, still_live
        return int(2.5 * (1024 ** 3)), 0.0, False

    def ensure_source_downloaded(self, source: dict[str, Any]) -> tuple[bool, str]:
        if source["source_type"] == "local":
            fp = source.get("file_path")
            if fp and Path(fp).exists():
                return True, "Local source sẵn sàng"
            return False, f"Không tìm thấy file local: {fp}"

        if source.get("file_path") and Path(source["file_path"]).exists():
            return True, "VOD đã tải sẵn"

        url = source.get("url")
        if not url:
            return False, "Thiếu URL YouTube"

        est_bytes, duration, still_live = self.estimate_youtube_filesize(url)
        if still_live:
            return False, "Livestream vẫn đang phát hoặc YouTube chưa xử lý xong VOD."

        ok, status, reason = self.disk_guard.can_fit_bytes(est_bytes, allow_cleanup=True)
        if not ok:
            self.db.update_source(source["id"], status="skipped_disk", error_message=reason)
            self.db.log("disk_guard", f"Tạm dừng tải '{source['title']}': {reason}", "WARNING")
            return False, reason

        hard_cap_bytes = max(50 * 1024 * 1024, status.max_additional_bytes)
        fmt = self._preferred_format_selector()
        video_id = source["external_id"].replace("yt::", "")
        out_template = str(self.downloads_dir / f"{video_id}.%(ext)s")

        self.db.update_source(source["id"], status="downloading", error_message=None)
        self.db.log(
            "sources",
            f"Đang tải VOD '{source['title']}' (chuẩn H.264 tối ưu GTX 1660, ước tính {est_bytes / (1024**3):.2f} GB, ổ đĩa {status.used_percent:.1f}%).",
        )

        cmd = self._yt_dlp_cmd(
            "-f",
            fmt,
            "--merge-output-format",
            "mp4",
            "--max-filesize",
            str(hard_cap_bytes),
            "--write-subs",
            "--sub-langs",
            "live_chat",
            "--no-playlist",
            "-o",
            out_template,
            url,
        )
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=3600)
            if res.returncode != 0:
                err = (res.stderr or res.stdout)[-400:].strip()
                self.db.update_source(source["id"], status="error", error_message=err)
                return False, f"Lỗi tải yt-dlp: {err}"
        except Exception as e:
            self.db.update_source(source["id"], status="error", error_message=str(e))
            return False, str(e)

        video_file = self.downloads_dir / f"{video_id}.mp4"
        if not video_file.exists():
            matches = [
                p for p in self.downloads_dir.glob(f"{video_id}.*")
                if p.suffix.lower() in VIDEO_EXTENSIONS
            ]
            if not matches:
                msg = "Tải xong nhưng không thấy file video (có thể vượt ngưỡng dung lượng 80% ổ cứng)."
                self.db.update_source(source["id"], status="skipped_disk", error_message=msg)
                return False, msg
            video_file = matches[0]

        chat_file = self.downloads_dir / f"{video_id}.live_chat.json"
        actual_duration = duration or probe_video_duration(video_file)
        actual_size = video_file.stat().st_size

        self.db.update_source(
            source["id"],
            file_path=str(video_file.resolve()),
            chat_path=str(chat_file.resolve()) if chat_file.exists() else None,
            duration_sec=actual_duration,
            file_size_bytes=actual_size,
            error_message=None,
        )
        self.db.log(
            "sources",
            f"Đã tải VOD '{source['title']}' về ổ dữ liệu ({actual_size / (1024**3):.2f} GB, live_chat={'có' if chat_file.exists() else 'không'}).",
        )
        return True, "Đã tải xong"
