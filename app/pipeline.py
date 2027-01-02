from __future__ import annotations

import tempfile
import threading
import time
from pathlib import Path
from typing import Any, Callable

import psutil

from app.assets import AssetLibrary
from app.config import (
    build_clip_description,
    get_data_dir,
    get_downloads_dir,
    get_horizontal_clips_dir,
    get_ssd_dir,
    get_temp_dir,
    get_vertical_clips_dir,
    load_config,
)
from app.database import Database
from app.disk_guard import DiskGuard
from app.editor import VideoEditor
from app.learning import LearningEngine
from app.llm_brain import HybridBrain
from app.signals import detect_candidate_windows
from app.sources import SourceManager, probe_video_duration
from app.transcriber import extract_audio_segment, transcribe_segments


def is_obs_running() -> bool:
    for proc in psutil.process_iter(["name"]):
        try:
            name = (proc.info.get("name") or "").lower()
            if name in ("obs64.exe", "obs32.exe", "obs.exe", "obs"):
                return True
        except Exception:
            continue
    return False


def _fmt_mmss(sec: float) -> str:
    sec = max(0, int(round(sec)))
    h = sec // 3600
    m = (sec % 3600) // 60
    s = sec % 60
    return f"{h}:{m:02d}:{s:02d}" if h > 0 else f"{m:02d}:{s:02d}"


def deduplicate_overlapping_words(
    candidates: list[Any],
    by_id: dict[int, dict[str, Any]],
) -> list[dict[str, Any]]:
    """Eliminate duplicate karaoke subtitle words across overlapping 100s candidate windows
    by splitting each adjacent overlapping pair cleanly at their midpoint timestamp.
    """
    if not candidates:
        return []

    ordered = sorted(enumerate(candidates), key=lambda item: float(item[1].start_sec))
    bounds: list[tuple[int, float, float]] = []
    for pos, (orig_idx, cand) in enumerate(ordered):
        lo = float(cand.start_sec)
        hi = float(cand.end_sec)
        if pos > 0:
            prev_cand = ordered[pos - 1][1]
            if float(prev_cand.end_sec) > lo:
                lo = (float(prev_cand.end_sec) + lo) / 2.0
        if pos + 1 < len(ordered):
            next_cand = ordered[pos + 1][1]
            if hi > float(next_cand.start_sec):
                hi = (hi + float(next_cand.start_sec)) / 2.0
        bounds.append((orig_idx, lo, hi))

    collected: list[dict[str, Any]] = []
    for orig_idx, lo, hi in bounds:
        res = by_id.get(orig_idx, {})
        for seg in res.get("segments", []):
            for w in seg.get("words", []):
                ws = float(w["start"])
                if lo - 1e-3 <= ws < hi + 1e-3:
                    collected.append(w)

    collected.sort(key=lambda w: (float(w["start"]), float(w["end"])))

    deduped: list[dict[str, Any]] = []
    for w in collected:
        txt = (w.get("word") or "").strip()
        if not txt:
            continue
        if deduped:
            prev = deduped[-1]
            if (
                abs(float(w["start"]) - float(prev["start"])) < 0.16
                and txt.lower() == (prev.get("word") or "").strip().lower()
            ):
                continue
        deduped.append(w)
    return deduped


def build_chapter_lines(valid_segs: list[dict[str, Any]], intro_offset_sec: float = 0.0) -> str:
    """Build YouTube-compliant chapter timestamps (`00:00` mandatory start + exact intro offset)."""
    chapter_lines: list[str] = []
    acc_sec = max(0.0, float(intro_offset_sec))
    if acc_sec >= 0.5:
        chapter_lines.append("00:00 Mở đầu")
    else:
        acc_sec = 0.0

    for idx_seg, seg in enumerate(valid_segs, start=1):
        ch_name = seg["chapter"] or f"Highlight #{idx_seg}"
        chapter_lines.append(f"{_fmt_mmss(acc_sec)} {ch_name}")
        acc_sec += float(seg["end_sec"]) - float(seg["start_sec"])
    return "\n".join(chapter_lines)


class StudioPipeline:
    """Always-on 24/7 sequential GTX 1660 (6GB VRAM) + 16GB RAM orchestrator.
    Automatically recovers interrupted jobs after power loss, enforces the 5-clip unpublished cap,
    and adapts cutting strategy between Livestream Highlights and Storytelling sources.
    """

    def __init__(self, uploader_manager: Any = None) -> None:
        self.cfg = load_config()
        self.gpu_lock = threading.RLock()
        self.db = Database(get_ssd_dir(self.cfg))
        self.disk_guard = DiskGuard(self.cfg, self.db)
        self.assets = AssetLibrary(self.cfg)
        self.sources = SourceManager(self.cfg, self.db, self.disk_guard)
        self.brain = HybridBrain(self.cfg, db=self.db, gpu_lock=self.gpu_lock)
        self.learning = LearningEngine(self.cfg, self.db, self.brain, gpu_lock=self.gpu_lock)
        self.editor = VideoEditor(self.cfg, self.assets)
        self.uploader_manager = uploader_manager

        self._stop_event = threading.Event()
        self._wake_event = threading.Event()
        self._lock = threading.Lock()
        self.current_state: str = "idle"
        self.current_job: str = ""
        self._notified_queue_full: bool = False
        self.on_queue_full_notify: Callable[[int, int], None] | None = None
        self.last_recovery_summary: dict[str, int] = self.db.recover_interrupted_jobs(
            downloads_dir=get_downloads_dir(self.cfg)
        )

    def reload_config(self) -> None:
        with self._lock:
            self.cfg = load_config()
            self.disk_guard = DiskGuard(self.cfg, self.db)
            self.assets = AssetLibrary(self.cfg)
            self.sources = SourceManager(self.cfg, self.db, self.disk_guard)
            self.brain = HybridBrain(self.cfg, db=self.db, gpu_lock=self.gpu_lock)
            self.learning = LearningEngine(self.cfg, self.db, self.brain, gpu_lock=self.gpu_lock)
            self.editor = VideoEditor(self.cfg, self.assets)

    def trigger_now(self) -> None:
        self._wake_event.set()

    def stop(self) -> None:
        self._stop_event.set()
        self._wake_event.set()

    def max_unpublished_limit(self) -> int:
        return int(self.cfg.get("editing", {}).get("max_unpublished_clips", 5))

    def is_queue_full(self) -> tuple[bool, int, int]:
        limit = self.max_unpublished_limit()
        count = self.db.count_unpublished_clips()
        return (limit > 0 and count >= limit), count, limit

    def run_forever(self) -> None:
        self.db.log(
            "system",
            "VTuber AI Studio v1.3 (24/7 Win10 LTSC) đã khởi động — Tự phục hồi sau mất điện, Kho 3 ngăn & tự dừng khi đủ 5 video chờ duyệt.",
        )
        while not self._stop_event.is_set():
            try:
                self.run_one_cycle()
            except Exception as e:
                self.db.log("system", f"Lỗi vòng lặp worker (tự phục hồi ở lượt sau): {e}", "ERROR")
                self.current_state = "idle"
                self.current_job = ""
            poll_sec = max(60, int(self.cfg["general"].get("poll_interval_minutes", 10)) * 60)
            self._wake_event.clear()
            self._wake_event.wait(timeout=poll_sec)

    def run_one_cycle(self) -> None:
        self.reload_config()

        # 1. Process approved uploads immediately first (frees queue slots!)
        if self.uploader_manager is not None:
            self.current_state = "uploading"
            self.current_job = "Kiểm tra clip đã duyệt để đăng"
            self.uploader_manager.process_approved_clips()

        # 2. Mandatory Queue Cap: Pause creating new clips if >= 5 unpublished videos are waiting!
        full, unpub_count, max_unpub = self.is_queue_full()
        if full:
            self.current_state = "paused_queue_full"
            self.current_job = (
                f"Đang có {unpub_count}/{max_unpub} video chưa đăng — AI tạm nghỉ, "
                f"bạn bấm Đăng hoặc Không đăng bớt là AI tự chạy tiếp!"
            )
            if not self._notified_queue_full:
                self._notified_queue_full = True
                self.db.log(
                    "pipeline",
                    f"⏸️ Đã đủ {unpub_count}/{max_unpub} video chưa đăng. AI tạm dừng cắt thêm VOD mới để chờ bạn duyệt bớt.",
                )
                if self.on_queue_full_notify:
                    try:
                        self.on_queue_full_notify(unpub_count, max_unpub)
                    except Exception:
                        pass
            return
        self._notified_queue_full = False

        # 3. Optional OBS pause
        if self.cfg["general"].get("pause_when_obs_running", False) and is_obs_running():
            self.current_state = "paused_obs"
            self.current_job = "Đang tạm dừng vì OBS đang chạy"
            return

        # 4. Clean safe temp files & update self-learning memory
        self.disk_guard.cleanup_safe_files()
        self.learning.sync_config_references()

        self.current_state = "learning"
        self.current_job = "Kiểm tra video mẫu & lượt view YouTube"
        self.learning.process_pending_references()
        self.learning.update_published_clip_stats(force=False)

        # 5. Scan local folder + YouTube ended livestreams
        self.current_state = "scanning_sources"
        self.current_job = "Quét thư mục source máy & livestream YouTube đã kết thúc"
        self.sources.scan_local_sources()
        self.sources.scan_youtube_streams()

        # 6. Process one queued source completely
        source = self.db.get_next_queued_source()
        if source:
            self.process_source(source)

        full_after, cnt_after, lim_after = self.is_queue_full()
        if full_after:
            self.current_state = "paused_queue_full"
            self.current_job = (
                f"Đã đủ {cnt_after}/{lim_after} video chưa đăng — tạm nghỉ chờ bạn duyệt bớt"
            )
        else:
            self.current_state = "idle"
            self.current_job = ""

    def process_source(self, source: dict[str, Any]) -> None:
        src_id = int(source["id"])
        title = source["title"]

        full, unpub_count, max_unpub = self.is_queue_full()
        if full:
            self.current_state = "paused_queue_full"
            self.current_job = f"Đang có {unpub_count}/{max_unpub} video chưa đăng — tạm nghỉ chờ duyệt"
            return

        self.current_state = "downloading"
        self.current_job = f"Chuẩn bị nguồn: {title}"
        ready, _msg = self.sources.ensure_source_downloaded(source)
        if not ready:
            return

        source = self.db.get_source_by_external_id(source["external_id"]) or source
        video_path = Path(source["file_path"])
        chat_path = source.get("chat_path")
        content_mode = (source.get("content_mode") or "livestream").strip().lower()
        duration = float(source.get("duration_sec") or 0) or probe_video_duration(video_path)

        required_render_budget = max(int(2.5 * (1024 ** 3)), int(video_path.stat().st_size * 0.45))
        ok_disk, _, disk_msg = self.disk_guard.can_fit_bytes(required_render_budget, allow_cleanup=True)
        if not ok_disk:
            self.db.update_source(src_id, status="skipped_disk", error_message=disk_msg)
            self.db.log("disk_guard", f"Tạm dừng xử lý '{title}': {disk_msg}", "WARNING")
            return

        self.db.update_source(src_id, status="processing", error_message=None)
        mode_tag = "Kể chuyện (Story)" if content_mode == "story" else "Livestream/Highlight"
        self.db.log("pipeline", f"Bắt đầu xử lý nguồn [{mode_tag}]: {title} ({duration/60:.1f} phút)")

        try:
            # Step 1: Audio + Chat Highlight Scan (or chronological narrative windows for storytelling)
            self.current_state = "analyzing_signals"
            self.current_job = f"Quét mạch truyện/âm thanh [{mode_tag}]: {title}"
            candidates = detect_candidate_windows(
                video_path=video_path,
                duration_sec=duration,
                chat_path=chat_path,
                window_sec=100,
                max_candidates=14,
                content_mode=content_mode,
            )
            if not candidates:
                raise RuntimeError("Không tìm thấy phân đoạn âm thanh hợp lệ trong video.")

            # Step 2: Faster-Whisper Vietnamese Transcription (gpu_lock + isolated subprocess -> 100% VRAM freed)
            self.current_state = "transcribing"
            self.current_job = f"Faster-Whisper bóc thoại tiếng Việt ({len(candidates)} phân đoạn)"
            temp_dir = get_temp_dir(self.cfg)
            temp_dir.mkdir(parents=True, exist_ok=True)
            candidates_payload: list[dict[str, Any]] = []

            with tempfile.TemporaryDirectory(dir=temp_dir, prefix="asr_") as tmp:
                tmp_path = Path(tmp)
                tasks = []
                for idx, cand in enumerate(candidates):
                    wav = extract_audio_segment(
                        video_path, cand.start_sec, cand.end_sec, tmp_path / f"cand_{idx:02d}.wav"
                    )
                    tasks.append({"id": idx, "audio_path": str(wav), "offset_sec": cand.start_sec})

                with self.gpu_lock:
                    asr_results = transcribe_segments(
                        tasks,
                        self.cfg,
                        on_warning=lambda w: self.db.log("whisper", w, "WARNING"),
                    )
                by_id = {r["id"]: r for r in asr_results}

                for idx, cand in enumerate(candidates):
                    res = by_id.get(idx, {})
                    segs = res.get("segments", [])
                    transcript_lines = [
                        f"[{s['start']:.1f}s - {s['end']:.1f}s] {s['text']}" for s in segs
                    ]
                    candidates_payload.append(
                        {
                            "candidate_id": idx,
                            "start_sec": cand.start_sec,
                            "end_sec": cand.end_sec,
                            "audio_peak_score": cand.audio_score,
                            "chat_hype_score": cand.chat_score,
                            "chat_samples": cand.chat_samples,
                            "transcript_lines": transcript_lines,
                        }
                    )

            all_words = deduplicate_overlapping_words(candidates, by_id)

            # Step 3: Hybrid Brain (Cloud Teacher or Local Ollama Student) selects clips + titles + B-Roll/Meme/SFX cues
            self.current_state = "llm_selecting"
            self.current_job = "AI chọn đoạn hay, tự viết tiêu đề & chấm điểm chèn Phân cảnh/Meme/SFX"
            if not self.brain.ensure_running():
                raise RuntimeError("Chưa kết nối được Ollama (cổng 11434) hoặc Gemini API.")

            style_profile = self.db.get_style_profile()
            lcfg = self.cfg["learning"]
            golden, anti = self.db.get_learning_examples(
                golden_limit=int(lcfg.get("top_golden_examples", 5)),
                anti_limit=int(lcfg.get("top_anti_examples", 5)),
            )

            ecfg = self.cfg["editing"]
            vcfg = ecfg["vertical"]
            hcfg = ecfg["horizontal"]

            h_min = min(int(hcfg.get("target_min_duration_sec", 240)), max(90, int(duration * 0.4)))
            h_max = min(int(hcfg.get("target_max_duration_sec", 900)), max(180, int(duration * 0.85)))

            plan = self.brain.select_clips_for_vod(
                vod_title=title,
                candidates_payload=candidates_payload,
                style_profile=style_profile,
                golden_clips=golden,
                anti_clips=anti,
                create_vertical=bool(ecfg.get("create_vertical", True)),
                max_vertical=int(vcfg.get("max_clips_per_vod", 4)),
                v_min_sec=int(style_profile.get("ideal_vertical_sec_min") or vcfg.get("min_duration_sec", 25)),
                v_max_sec=int(style_profile.get("ideal_vertical_sec_max") or vcfg.get("max_duration_sec", 58)),
                create_horizontal=bool(ecfg.get("create_horizontal", True)),
                h_min_sec=h_min,
                h_max_sec=h_max,
                content_mode=content_mode,
            )
            self.brain.unload_model()

            # Step 4A: Render Vertical 9:16 Clips into Drawer 3 (3_VIDEO_XUAT_RA/1_Shorts_Doc_9_16)
            vert_dir = get_vertical_clips_dir(self.cfg)
            horiz_dir = get_horizontal_clips_dir(self.cfg)
            clips_created = 0
            stopped_by_cap = False
            if ecfg.get("create_vertical", True):
                v_items = sorted(
                    (plan.get("vertical_clips") or []),
                    key=lambda x: float(x.get("score") or 0),
                    reverse=True,
                )[: int(vcfg.get("max_clips_per_vod", 4))]
                for i, item in enumerate(v_items, start=1):
                    full_now, cur_unpub, max_unpub = self.is_queue_full()
                    if full_now:
                        stopped_by_cap = True
                        self.db.log(
                            "pipeline",
                            f"⏸️ Đã chạm mốc {cur_unpub}/{max_unpub} video chưa đăng — dừng xuất thêm clip mới để chờ bạn duyệt.",
                        )
                        break

                    st = max(0.0, float(item.get("start_sec", 0)))
                    ed = min(duration, float(item.get("end_sec", 0)))
                    if ed - st < 10:
                        continue
                    clip_title = (item.get("title") or f"Highlight {i} - {title}").strip()[:95]
                    clip_summary = (item.get("summary") or item.get("description") or "").strip()
                    hashtags = item.get("hashtags") or ["#vtuber", "#vtubervn", "#shorts"]
                    full_desc = build_clip_description(clip_title, clip_summary, hashtags, self.cfg)

                    self.current_state = "rendering_vertical"
                    self.current_job = f"Render clip dọc {i}/{len(v_items)}: {clip_title[:40]}"
                    out_file = vert_dir / f"src{src_id}_v{i}_{int(time.time())}.mp4"
                    with self.gpu_lock:
                        out_path, layout_used = self.editor.render_vertical_clip(
                            video_path=video_path,
                            start_sec=st,
                            end_sec=ed,
                            words=all_words,
                            hook_text=item.get("hook_text") or clip_title,
                            out_path=out_file,
                            effect_cues=item.get("effect_cues") or [],
                        )
                    self.db.create_clip(
                        source_id=src_id,
                        orientation="vertical",
                        layout_used=layout_used,
                        title=clip_title,
                        description=full_desc,
                        hashtags=hashtags,
                        hook_text=item.get("hook_text") or "",
                        ai_reason=item.get("reason") or "",
                        ai_score=float(item.get("score") or 8.0),
                        start_sec=st,
                        end_sec=ed,
                        duration_sec=round(ed - st, 2),
                        file_path=str(out_path.resolve()),
                        status="pending_approval",
                    )
                    clips_created += 1

            # Step 4B: Render Horizontal 16:9 Long Video into Drawer 3 (3_VIDEO_XUAT_RA/2_Video_Ngang_16_9)
            h_plan = plan.get("horizontal_video") or {}
            full_before_h, cur_unpub, max_unpub = self.is_queue_full()
            if full_before_h and not stopped_by_cap and ecfg.get("create_horizontal", True):
                stopped_by_cap = True
                self.db.log(
                    "pipeline",
                    f"⏸️ Đã đủ {cur_unpub}/{max_unpub} video chưa đăng — tạm bỏ qua xuất thêm video dài cho tới khi bạn duyệt bớt.",
                )
            elif not full_before_h and ecfg.get("create_horizontal", True) and h_plan.get("enabled", True):
                raw_segs = h_plan.get("segments") or []
                valid_segs = []
                for s in raw_segs:
                    st = max(0.0, float(s.get("start_sec", 0)))
                    ed = min(duration, float(s.get("end_sec", 0)))
                    if ed - st >= 12:
                        valid_segs.append(
                            {
                                "start_sec": st,
                                "end_sec": ed,
                                "chapter": (s.get("chapter") or "").strip(),
                                "effect_cues": s.get("effect_cues") or [],
                            }
                        )
                if valid_segs:
                    h_title = (h_plan.get("title") or f"Tổng hợp - {title}").strip()[:95]
                    h_summary = (h_plan.get("summary") or h_plan.get("description") or "").strip()
                    h_tags = h_plan.get("hashtags") or ["#vtubervn", "#highlight", "#livestream"]

                    self.current_state = "rendering_horizontal"
                    self.current_job = f"Render video dài 16:9 (YT & FB): {h_title[:45]}"
                    out_file = horiz_dir / f"src{src_id}_h1_{int(time.time())}.mp4"
                    with self.gpu_lock:
                        out_path, intro_offset_sec = self.editor.render_horizontal_compilation(
                            video_path=video_path,
                            segments=valid_segs,
                            all_words=all_words,
                            out_path=out_file,
                        )

                    chapters_text = build_chapter_lines(valid_segs, intro_offset_sec=intro_offset_sec)
                    h_desc = build_clip_description(
                        h_title, h_summary, h_tags, self.cfg, chapters_text=chapters_text
                    )
                    total_h_dur = intro_offset_sec + sum(s["end_sec"] - s["start_sec"] for s in valid_segs)
                    self.db.create_clip(
                        source_id=src_id,
                        orientation="horizontal",
                        layout_used="horizontal_compilation",
                        title=h_title,
                        description=h_desc,
                        hashtags=h_tags,
                        ai_reason=h_plan.get("reason") or "",
                        ai_score=9.0,
                        duration_sec=round(total_h_dur, 2),
                        segments_json=valid_segs,
                        file_path=str(out_path.resolve()),
                        status="pending_approval",
                    )
                    clips_created += 1

            self.db.update_source(src_id, status="done", error_message=None)
            self.db.log(
                "pipeline",
                f"Hoàn tất '{title}': đã tạo {clips_created} video chờ duyệt (hiện có {self.db.count_unpublished_clips()}/{self.max_unpublished_limit()} video chưa đăng).",
            )

            if source["source_type"] == "youtube" and self.cfg["storage"].get("delete_downloaded_vod_after_process", True):
                for p_str in (source.get("file_path"), source.get("chat_path")):
                    if p_str:
                        Path(p_str).unlink(missing_ok=True)
                self.db.update_source(src_id, file_path=None, chat_path=None)
                self.db.log("disk_guard", f"Đã tự xóa file VOD gốc '{title}' sau khi dựng xong để giữ ổ cứng luôn thoáng.")
            elif source["source_type"] == "local" and self.cfg["storage"].get("delete_local_source_after_process", False):
                Path(source["file_path"]).unlink(missing_ok=True)
                self.db.update_source(src_id, file_path=None)

        except Exception as e:
            self.brain.unload_model()
            self.db.update_source(src_id, status="error", error_message=str(e)[:400])
            self.db.log("pipeline", f"Lỗi xử lý '{title}': {e}", "ERROR")
