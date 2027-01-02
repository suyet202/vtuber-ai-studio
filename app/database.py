from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from app.config import resolve_media_path


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class Database:
    def __init__(self, ssd_dir: str | Path) -> None:
        base_dir = resolve_media_path(ssd_dir, "data_ssd")
        base_dir.mkdir(parents=True, exist_ok=True)
        self.db_path = base_dir / "studio.db"
        self._init_schema()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path, timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self.connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS sources (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    source_type TEXT NOT NULL,         -- 'youtube' | 'local'
                    content_mode TEXT NOT NULL DEFAULT 'livestream', -- 'livestream' | 'story' | 'other'
                    external_id TEXT UNIQUE NOT NULL,  -- youtube video id or normalized local path
                    title TEXT NOT NULL,
                    url TEXT,
                    file_path TEXT,
                    chat_path TEXT,
                    duration_sec REAL DEFAULT 0,
                    file_size_bytes INTEGER DEFAULT 0,
                    status TEXT NOT NULL DEFAULT 'queued', -- queued | downloading | processing | done | skipped_disk | error
                    error_message TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS clips (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    source_id INTEGER NOT NULL,
                    orientation TEXT NOT NULL,         -- 'vertical' | 'horizontal'
                    layout_used TEXT,                  -- 'smart_anime_split' | 'blur_framed' | 'horizontal_compilation'
                    title TEXT NOT NULL,
                    description TEXT NOT NULL,
                    hashtags TEXT NOT NULL,            -- JSON array
                    hook_text TEXT,
                    transcript_excerpt TEXT,
                    ai_reason TEXT,
                    ai_score REAL DEFAULT 0,
                    start_sec REAL DEFAULT 0,
                    end_sec REAL DEFAULT 0,
                    duration_sec REAL DEFAULT 0,
                    segments_json TEXT,                -- JSON list of {start, end} for horizontal compilation
                    file_path TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending_approval',
                        -- pending_approval | approved | rejected | uploading | published | upload_error
                    discord_message_id TEXT,
                    reject_reason TEXT,
                    youtube_video_id TEXT,
                    youtube_url TEXT,
                    facebook_post_id TEXT,
                    tiktok_publish_id TEXT,
                    upload_errors TEXT,
                    views_count INTEGER DEFAULT 0,
                    likes_count INTEGER DEFAULT 0,
                    comments_count INTEGER DEFAULT 0,
                    last_stats_check_at TEXT,
                    published_at TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY (source_id) REFERENCES sources(id)
                );

                CREATE TABLE IF NOT EXISTS reference_videos (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    url TEXT UNIQUE NOT NULL,
                    video_id TEXT,
                    title TEXT,
                    channel_name TEXT,
                    duration_sec REAL DEFAULT 0,
                    views_count INTEGER DEFAULT 0,
                    transcript TEXT,
                    analysis_json TEXT,                -- JSON style analysis extracted by Brain
                    status TEXT NOT NULL DEFAULT 'pending', -- pending | analyzed | error
                    error_message TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS style_profile (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    summary_rules TEXT NOT NULL DEFAULT '',
                    preferred_hooks TEXT NOT NULL DEFAULT '[]',
                    avoid_patterns TEXT NOT NULL DEFAULT '[]',
                    ideal_vertical_sec_min INTEGER DEFAULT 28,
                    ideal_vertical_sec_max INTEGER DEFAULT 55,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS teacher_examples (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    source_title TEXT NOT NULL,
                    task_type TEXT NOT NULL DEFAULT 'vod_selection', -- 'vod_selection' | 'critique'
                    input_excerpt TEXT NOT NULL DEFAULT '',
                    teacher_output_json TEXT NOT NULL DEFAULT '{}',
                    lesson_notes TEXT NOT NULL DEFAULT '',
                    quality_score REAL DEFAULT 9.0,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS activity_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    level TEXT NOT NULL DEFAULT 'INFO',
                    stage TEXT NOT NULL,
                    message TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )
            # Safe schema migration for v1.1/v1.2 databases missing content_mode
            cols = {r["name"] for r in conn.execute("PRAGMA table_info(sources)").fetchall()}
            if "content_mode" not in cols:
                conn.execute("ALTER TABLE sources ADD COLUMN content_mode TEXT NOT NULL DEFAULT 'livestream'")

            conn.execute(
                """
                INSERT OR IGNORE INTO style_profile (id, summary_rules, updated_at)
                VALUES (1, ?, ?)
                """,
                (
                    "Ưu tiên đoạn VTuber có biểu cảm mạnh, cười lớn, phản ứng bất ngờ, "
                    "tương tác hài hước với chat hoặc pha xử lý game đáng nhớ. "
                    "3 giây đầu phải có câu nói/tình huống gây tò mò ngay lập tức. "
                    "Tiêu đề tiếng Việt ngắn gọn, tự nhiên, không giật tít lố.",
                    utc_now(),
                ),
            )

    def recover_interrupted_jobs(self, downloads_dir: Path | None = None) -> dict[str, int]:
        """Recover sources & clips interrupted mid-flight by a sudden power outage or crash."""
        now = utc_now()
        cleaned_files = 0
        if downloads_dir and downloads_dir.exists():
            for pattern in ("*.part", "*.tmp", "*.ytdl", "*.part-Frag*"):
                for p in downloads_dir.glob(pattern):
                    try:
                        p.unlink(missing_ok=True)
                        cleaned_files += 1
                    except OSError:
                        pass

        with self.connect() as conn:
            src_cur = conn.execute(
                """
                UPDATE sources
                SET status = 'queued',
                    error_message = 'Tự khôi phục sau khi máy mất điện / khởi động lại',
                    updated_at = ?
                WHERE status IN ('downloading', 'processing')
                """,
                (now,),
            )
            sources_recovered = int(src_cur.rowcount or 0)

            clip_cur = conn.execute(
                """
                UPDATE clips
                SET status = 'approved',
                    updated_at = ?
                WHERE status = 'uploading'
                """,
                (now,),
            )
            clips_recovered = int(clip_cur.rowcount or 0)

        if sources_recovered or clips_recovered or cleaned_files:
            self.log(
                "recovery",
                f"⚡ Đã tự phục hồi sau mất điện/khởi động lại: {sources_recovered} video nguồn quay lại hàng chờ, "
                f"{clips_recovered} clip chờ đăng tiếp, dọn {cleaned_files} file tải dở.",
            )
        return {
            "sources_recovered": sources_recovered,
            "clips_recovered": clips_recovered,
            "temp_files_cleaned": cleaned_files,
        }

    # ---------- Logs ----------
    def log(self, stage: str, message: str, level: str = "INFO") -> None:
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO activity_logs (level, stage, message, created_at) VALUES (?, ?, ?, ?)",
                (level.upper(), stage, message, utc_now()),
            )
            conn.execute(
                "DELETE FROM activity_logs WHERE id NOT IN (SELECT id FROM activity_logs ORDER BY id DESC LIMIT 500)"
            )

    def get_logs(self, limit: int = 80) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM activity_logs ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
            return [dict(r) for r in rows]

    # ---------- Sources ----------
    def get_source_by_external_id(self, external_id: str) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                "SELECT * FROM sources WHERE external_id = ?", (external_id,)
            ).fetchone()
            return dict(row) if row else None

    def upsert_source(
        self,
        source_type: str,
        external_id: str,
        title: str,
        url: str | None = None,
        file_path: str | None = None,
        chat_path: str | None = None,
        duration_sec: float = 0,
        file_size_bytes: int = 0,
        status: str = "queued",
        content_mode: str = "livestream",
    ) -> int:
        now = utc_now()
        existing = self.get_source_by_external_id(external_id)
        with self.connect() as conn:
            if existing:
                return int(existing["id"])
            cur = conn.execute(
                """
                INSERT INTO sources (
                    source_type, content_mode, external_id, title, url, file_path, chat_path,
                    duration_sec, file_size_bytes, status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    source_type,
                    content_mode or "livestream",
                    external_id,
                    title,
                    url,
                    file_path,
                    chat_path,
                    duration_sec,
                    file_size_bytes,
                    status,
                    now,
                    now,
                ),
            )
            return int(cur.lastrowid)

    def update_source(self, source_id: int, **fields: Any) -> None:
        if not fields:
            return
        fields["updated_at"] = utc_now()
        cols = ", ".join(f"{k} = ?" for k in fields)
        vals = list(fields.values()) + [source_id]
        with self.connect() as conn:
            conn.execute(f"UPDATE sources SET {cols} WHERE id = ?", vals)

    def get_next_queued_source(self) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT * FROM sources
                WHERE status IN ('queued', 'skipped_disk')
                ORDER BY CASE source_type WHEN 'local' THEN 0 ELSE 1 END, id ASC
                LIMIT 1
                """
            ).fetchone()
            return dict(row) if row else None

    def list_sources(self, limit: int = 50) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM sources ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
            return [dict(r) for r in rows]

    def count_processed_sources(self) -> int:
        with self.connect() as conn:
            row = conn.execute("SELECT COUNT(*) AS cnt FROM sources WHERE status = 'done'").fetchone()
            return int(row["cnt"]) if row else 0

    # ---------- Clips ----------
    def create_clip(self, **fields: Any) -> int:
        now = utc_now()
        fields.setdefault("created_at", now)
        fields.setdefault("updated_at", now)
        if isinstance(fields.get("hashtags"), list):
            fields["hashtags"] = json.dumps(fields["hashtags"], ensure_ascii=False)
        if isinstance(fields.get("segments_json"), (list, dict)):
            fields["segments_json"] = json.dumps(fields["segments_json"], ensure_ascii=False)
        cols = ", ".join(fields.keys())
        placeholders = ", ".join("?" for _ in fields)
        with self.connect() as conn:
            cur = conn.execute(
                f"INSERT INTO clips ({cols}) VALUES ({placeholders})",
                list(fields.values()),
            )
            return int(cur.lastrowid)

    def update_clip(self, clip_id: int, **fields: Any) -> None:
        if not fields:
            return
        fields["updated_at"] = utc_now()
        if isinstance(fields.get("hashtags"), list):
            fields["hashtags"] = json.dumps(fields["hashtags"], ensure_ascii=False)
        cols = ", ".join(f"{k} = ?" for k in fields)
        vals = list(fields.values()) + [clip_id]
        with self.connect() as conn:
            conn.execute(f"UPDATE clips SET {cols} WHERE id = ?", vals)

    def get_clip(self, clip_id: int) -> dict[str, Any] | None:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM clips WHERE id = ?", (clip_id,)).fetchone()
            return self._hydrate_clip(dict(row)) if row else None

    def list_clips(self, status: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        with self.connect() as conn:
            if status:
                rows = conn.execute(
                    "SELECT * FROM clips WHERE status = ? ORDER BY id DESC LIMIT ?",
                    (status, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM clips ORDER BY id DESC LIMIT ?", (limit,)
                ).fetchall()
            return [self._hydrate_clip(dict(r)) for r in rows]

    def count_unpublished_clips(self) -> int:
        """Count clips already rendered that have NOT been published or rejected yet.
        Used for the '5 unpublished videos -> pause working' safety cap.
        """
        with self.connect() as conn:
            row = conn.execute(
                """
                SELECT COUNT(*) AS cnt FROM clips
                WHERE status IN ('pending_approval', 'approved', 'uploading', 'upload_error')
                """
            ).fetchone()
            return int(row["cnt"]) if row else 0

    def list_clips_needing_discord(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM clips
                WHERE status = 'pending_approval'
                  AND (discord_message_id IS NULL OR discord_message_id = '')
                ORDER BY id ASC
                """
            ).fetchall()
            return [self._hydrate_clip(dict(r)) for r in rows]

    def list_approved_clips_to_upload(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM clips WHERE status = 'approved' ORDER BY id ASC"
            ).fetchall()
            return [self._hydrate_clip(dict(r)) for r in rows]

    def list_published_youtube_clips(self) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT * FROM clips
                WHERE status = 'published' AND youtube_video_id IS NOT NULL AND youtube_video_id != ''
                ORDER BY id DESC
                """
            ).fetchall()
            return [self._hydrate_clip(dict(r)) for r in rows]

    def get_learning_examples(
        self, golden_limit: int = 5, anti_limit: int = 5
    ) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        with self.connect() as conn:
            golden_rows = conn.execute(
                """
                SELECT * FROM clips
                WHERE status IN ('published', 'approved')
                ORDER BY views_count DESC, likes_count DESC, id DESC
                LIMIT ?
                """,
                (golden_limit,),
            ).fetchall()
            anti_rows = conn.execute(
                """
                SELECT * FROM clips
                WHERE status = 'rejected'
                   OR (status = 'published' AND last_stats_check_at IS NOT NULL AND views_count < 100)
                ORDER BY
                    CASE
                        WHEN status = 'rejected' AND reject_reason IS NOT NULL AND reject_reason != '' THEN 0
                        WHEN status = 'rejected' THEN 1
                        ELSE 2
                    END,
                    id DESC
                LIMIT ?
                """,
                (anti_limit,),
            ).fetchall()
            return (
                [self._hydrate_clip(dict(r)) for r in golden_rows],
                [self._hydrate_clip(dict(r)) for r in anti_rows],
            )

    @staticmethod
    def _hydrate_clip(row: dict[str, Any]) -> dict[str, Any]:
        try:
            row["hashtags_list"] = json.loads(row.get("hashtags") or "[]")
        except Exception:
            row["hashtags_list"] = []
        try:
            row["segments"] = json.loads(row.get("segments_json") or "[]")
        except Exception:
            row["segments"] = []
        return row

    # ---------- Teacher Examples (API Cloud Dạy Ngược Local Ollama) ----------
    def add_teacher_example(
        self,
        source_title: str,
        task_type: str,
        input_excerpt: str,
        teacher_output: dict[str, Any] | str,
        lesson_notes: str = "",
        quality_score: float = 9.0,
    ) -> int:
        out_str = (
            json.dumps(teacher_output, ensure_ascii=False)
            if isinstance(teacher_output, (dict, list))
            else str(teacher_output)
        )
        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO teacher_examples (
                    source_title, task_type, input_excerpt, teacher_output_json,
                    lesson_notes, quality_score, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    source_title[:200],
                    task_type,
                    input_excerpt[:4000],
                    out_str[:8000],
                    lesson_notes[:2000],
                    float(quality_score),
                    utc_now(),
                ),
            )
            conn.execute(
                "DELETE FROM teacher_examples WHERE id NOT IN (SELECT id FROM teacher_examples ORDER BY id DESC LIMIT 40)"
            )
            return int(cur.lastrowid)

    def list_teacher_examples(self, limit: int = 4) -> list[dict[str, Any]]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM teacher_examples ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                try:
                    d["teacher_output"] = json.loads(d.get("teacher_output_json") or "{}")
                except Exception:
                    d["teacher_output"] = {}
                out.append(d)
            return out

    def count_teacher_examples(self) -> int:
        with self.connect() as conn:
            row = conn.execute("SELECT COUNT(*) AS cnt FROM teacher_examples").fetchone()
            return int(row["cnt"]) if row else 0

    # ---------- Reference Videos ----------
    def add_reference_video(self, url: str) -> int:
        now = utc_now()
        with self.connect() as conn:
            existing = conn.execute(
                "SELECT id FROM reference_videos WHERE url = ?", (url,)
            ).fetchone()
            if existing:
                return int(existing["id"])
            cur = conn.execute(
                """
                INSERT INTO reference_videos (url, status, created_at, updated_at)
                VALUES (?, 'pending', ?, ?)
                """,
                (url, now, now),
            )
            return int(cur.lastrowid)

    def update_reference_video(self, ref_id: int, **fields: Any) -> None:
        if not fields:
            return
        fields["updated_at"] = utc_now()
        if isinstance(fields.get("analysis_json"), (dict, list)):
            fields["analysis_json"] = json.dumps(fields["analysis_json"], ensure_ascii=False)
        cols = ", ".join(f"{k} = ?" for k in fields)
        vals = list(fields.values()) + [ref_id]
        with self.connect() as conn:
            conn.execute(f"UPDATE reference_videos SET {cols} WHERE id = ?", vals)

    def list_reference_videos(self, status: str | None = None) -> list[dict[str, Any]]:
        with self.connect() as conn:
            if status:
                rows = conn.execute(
                    "SELECT * FROM reference_videos WHERE status = ? ORDER BY id DESC",
                    (status,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM reference_videos ORDER BY id DESC"
                ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                try:
                    d["analysis"] = json.loads(d.get("analysis_json") or "{}")
                except Exception:
                    d["analysis"] = {}
                out.append(d)
            return out

    def delete_reference_video(self, ref_id: int) -> None:
        with self.connect() as conn:
            conn.execute("DELETE FROM reference_videos WHERE id = ?", (ref_id,))

    # ---------- Style Profile ----------
    def get_style_profile(self) -> dict[str, Any]:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM style_profile WHERE id = 1").fetchone()
            d = dict(row) if row else {}
            try:
                d["preferred_hooks_list"] = json.loads(d.get("preferred_hooks") or "[]")
            except Exception:
                d["preferred_hooks_list"] = []
            try:
                d["avoid_patterns_list"] = json.loads(d.get("avoid_patterns") or "[]")
            except Exception:
                d["avoid_patterns_list"] = []
            return d

    def update_style_profile(
        self,
        summary_rules: str,
        preferred_hooks: list[str] | None = None,
        avoid_patterns: list[str] | None = None,
        ideal_vertical_sec_min: int | None = None,
        ideal_vertical_sec_max: int | None = None,
    ) -> None:
        current = self.get_style_profile()
        with self.connect() as conn:
            conn.execute(
                """
                UPDATE style_profile
                SET summary_rules = ?,
                    preferred_hooks = ?,
                    avoid_patterns = ?,
                    ideal_vertical_sec_min = ?,
                    ideal_vertical_sec_max = ?,
                    updated_at = ?
                WHERE id = 1
                """,
                (
                    summary_rules,
                    json.dumps(
                        preferred_hooks
                        if preferred_hooks is not None
                        else current.get("preferred_hooks_list", []),
                        ensure_ascii=False,
                    ),
                    json.dumps(
                        avoid_patterns
                        if avoid_patterns is not None
                        else current.get("avoid_patterns_list", []),
                        ensure_ascii=False,
                    ),
                    ideal_vertical_sec_min or current.get("ideal_vertical_sec_min", 28),
                    ideal_vertical_sec_max or current.get("ideal_vertical_sec_max", 55),
                    utc_now(),
                ),
            )
