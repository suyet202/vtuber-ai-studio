from __future__ import annotations

import json
import subprocess
import tempfile
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from app.config import get_data_dir
from app.database import Database
from app.llm_brain import HybridBrain, OllamaBrain
from app.transcriber import extract_audio_segment, transcribe_segments


class LearningEngine:
    """Closed-loop self-learning & Cloud-Teacher -> Local-Student distillation system:
    1. Learns style from user-recommended YouTube reference videos.
    2. Tracks real YouTube views/likes of published clips at 3d/7d.
    3. Incorporates user Approve / Reject + explicit `reject_reason` feedback into Style Profile
       and Teacher coaching lessons for Local Ollama.
    """

    def __init__(
        self,
        cfg: dict[str, Any],
        db: Database,
        brain: HybridBrain | OllamaBrain,
        gpu_lock: threading.RLock | None = None,
    ) -> None:
        self.cfg = cfg
        self.db = db
        self.brain = brain
        self.gpu_lock = gpu_lock or threading.RLock()

    def sync_config_references(self) -> None:
        for url in self.cfg.get("learning", {}).get("reference_video_urls", []) or []:
            u = (url or "").strip()
            if u:
                self.db.add_reference_video(u)

    def process_pending_references(self) -> int:
        pending = self.db.list_reference_videos(status="pending")
        if not pending:
            return 0

        if not self.brain.ensure_running():
            self.db.log("learning", "AI Brain chưa sẵn sàng, tạm hoãn phân tích video mẫu.", "WARNING")
            return 0

        analyzed_count = 0
        for ref in pending:
            url = ref["url"]
            try:
                meta = self._fetch_youtube_metadata(url)
                title = meta.get("title") or "Video mẫu"
                channel = meta.get("channel") or meta.get("uploader") or ""
                duration = float(meta.get("duration") or 0)
                views = int(meta.get("view_count") or 0)
                video_id = meta.get("id") or ""

                transcript = self._fetch_reference_transcript(url, duration)
                analysis = self.brain.analyze_reference_video(
                    title=title,
                    duration_sec=duration,
                    views_count=views,
                    transcript=transcript or f"(Không lấy được thoại, chỉ phân tích từ tiêu đề: {title})",
                )
                self.db.update_reference_video(
                    ref["id"],
                    video_id=video_id,
                    title=title,
                    channel_name=channel,
                    duration_sec=duration,
                    views_count=views,
                    transcript=transcript[:6000],
                    analysis_json=analysis,
                    status="analyzed",
                    error_message=None,
                )
                self.db.log("learning", f"Đã học phong cách từ video mẫu: '{title}' ({views} views).")
                analyzed_count += 1
            except Exception as e:
                self.db.update_reference_video(
                    ref["id"], status="error", error_message=str(e)[:300]
                )
                self.db.log("learning", f"Lỗi phân tích video mẫu {url}: {e}", "ERROR")

        if analyzed_count > 0:
            self.refresh_style_profile()
        return analyzed_count

    def _fetch_youtube_metadata(self, url: str) -> dict[str, Any]:
        cmd = ["yt-dlp", "--dump-single-json", "--no-playlist", url]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        if res.returncode != 0:
            raise RuntimeError(res.stderr.strip()[:250])
        return json.loads(res.stdout)

    def _fetch_reference_transcript(self, url: str, duration_sec: float) -> str:
        temp_base = get_data_dir(self.cfg) / "temp"
        temp_base.mkdir(parents=True, exist_ok=True)

        with tempfile.TemporaryDirectory(dir=temp_base, prefix="ref_sub_") as tmp:
            tmp_path = Path(tmp)
            cmd = [
                "yt-dlp",
                "--skip-download",
                "--write-subs",
                "--write-auto-subs",
                "--sub-langs",
                "vi,vi-orig",
                "--sub-format",
                "json3/vtt/srt",
                "--no-playlist",
                "-o",
                str(tmp_path / "ref.%(ext)s"),
                url,
            ]
            subprocess.run(cmd, capture_output=True, text=True, timeout=60)
            sub_files = list(tmp_path.glob("ref.*"))
            if sub_files:
                text = self._parse_subtitle_text(sub_files[0])
                if len(text.strip()) > 30:
                    return text.strip()

            if duration_sec <= 300:
                audio_out = tmp_path / "ref_audio.m4a"
                dl_cmd = [
                    "yt-dlp",
                    "-f",
                    "bestaudio[ext=m4a]/bestaudio",
                    "--no-playlist",
                    "-o",
                    str(audio_out),
                    url,
                ]
                r = subprocess.run(dl_cmd, capture_output=True, text=True, timeout=120)
                if r.returncode == 0 and audio_out.exists():
                    wav = extract_audio_segment(
                        audio_out, 0.0, min(180.0, duration_sec or 180.0), tmp_path / "ref.wav"
                    )
                    with self.gpu_lock:
                        res = transcribe_segments(
                            [{"id": "ref", "audio_path": str(wav), "offset_sec": 0.0}],
                            self.cfg,
                            on_warning=lambda w: self.db.log("whisper", w, "WARNING"),
                        )
                    if res:
                        return res[0].get("full_text", "")
        return ""

    @staticmethod
    def _parse_subtitle_text(sub_file: Path) -> str:
        raw = sub_file.read_text(encoding="utf-8", errors="ignore")
        if sub_file.suffix.lower() == ".json3":
            try:
                data = json.loads(raw)
                parts = []
                for ev in data.get("events", []):
                    for seg in ev.get("segs", []):
                        t = (seg.get("utf8") or "").strip()
                        if t:
                            parts.append(t)
                return " ".join(parts)
            except Exception:
                return ""
        lines = []
        for line in raw.splitlines():
            s = line.strip()
            if not s or s.startswith("WEBVTT") or "-->" in s or s.isdigit():
                continue
            lines.append(s)
        return " ".join(lines)

    def update_published_clip_stats(self, force: bool = False) -> int:
        published = self.db.list_published_youtube_clips()
        if not published:
            return 0

        now = datetime.now(timezone.utc)
        track_days = self.cfg.get("learning", {}).get("track_views_after_days", [3, 7])
        min_check_interval = timedelta(hours=12)
        updated = 0

        for clip in published:
            if not force:
                last_check = clip.get("last_stats_check_at")
                if last_check:
                    try:
                        if now - datetime.fromisoformat(last_check) < min_check_interval:
                            continue
                    except Exception:
                        pass
                pub_at = clip.get("published_at")
                if pub_at:
                    try:
                        age_days = (now - datetime.fromisoformat(pub_at)).total_seconds() / 86400.0
                        if age_days < min(track_days) and clip.get("last_stats_check_at"):
                            continue
                    except Exception:
                        pass

            yt_url = clip.get("youtube_url") or f"https://www.youtube.com/watch?v={clip['youtube_video_id']}"
            try:
                meta = self._fetch_youtube_metadata(yt_url)
                views = int(meta.get("view_count") or 0)
                likes = int(meta.get("like_count") or 0)
                comments = int(meta.get("comment_count") or 0)
                self.db.update_clip(
                    clip["id"],
                    views_count=views,
                    likes_count=likes,
                    comments_count=comments,
                    last_stats_check_at=now.isoformat(),
                )
                updated += 1
            except Exception:
                continue

        if updated > 0:
            self.db.log("learning", f"Đã cập nhật lượt view/tương tác cho {updated} clip YouTube đã đăng.")
            self.refresh_style_profile()
        return updated

    def refresh_style_profile(self) -> bool:
        if not self.brain.ensure_running():
            return False

        lcfg = self.cfg.get("learning", {})
        golden, anti = self.db.get_learning_examples(
            golden_limit=int(lcfg.get("top_golden_examples", 5)),
            anti_limit=int(lcfg.get("top_anti_examples", 5)),
        )
        refs = self.db.list_reference_videos(status="analyzed")
        if not refs and not golden and not anti:
            return False

        current = self.db.get_style_profile()
        try:
            new_style = self.brain.synthesize_style_profile(current, refs, golden, anti)
            self.db.update_style_profile(
                summary_rules=new_style.get("summary_rules") or current.get("summary_rules", ""),
                preferred_hooks=new_style.get("preferred_hooks") or [],
                avoid_patterns=new_style.get("avoid_patterns") or [],
                ideal_vertical_sec_min=int(new_style.get("ideal_vertical_sec_min") or 25),
                ideal_vertical_sec_max=int(new_style.get("ideal_vertical_sec_max") or 55),
            )
            provider = getattr(self.brain, "last_provider_used", "AI")
            self.db.log(
                "learning",
                f"Đã cập nhật Hồ sơ phong cách & rút kinh nghiệm từ phản hồi của bạn (bởi {provider}).",
            )
            return True
        except Exception as e:
            self.db.log("learning", f"Lỗi cập nhật Style Profile: {e}", "WARNING")
            return False

    def run_teacher_coaching_session(self) -> dict[str, Any]:
        """Explicitly run a Cloud-Teacher -> Local-Student coaching pass on demand."""
        self.process_pending_references()
        ok = self.refresh_style_profile()
        lessons = self.db.count_teacher_examples()
        provider = getattr(self.brain, "last_provider_used", "AI")
        return {
            "ok": ok,
            "provider_used": provider,
            "teacher_examples_count": lessons,
            "message": (
                f"Đã hoàn tất phiên dạy ngược bằng {provider}! Hiện Local Ollama đã tích lũy {lessons} giáo án mẫu."
                if ok
                else "Chưa có dữ liệu clip duyệt/từ chối hoặc video mẫu nào để tổng hợp bài học."
            ),
        }
