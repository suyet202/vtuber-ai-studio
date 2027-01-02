from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from app.assets import AssetLibrary
from app.config import get_data_dir, get_ssd_dir, get_temp_dir


def _has_nvenc() -> bool:
    """Perform a real 1-frame runtime NVENC session probe (verifies NVIDIA driver >= 551+
    actually opens GTX 1660 h264_nvenc rather than crashing mid-render).
    """
    try:
        res = subprocess.run(
            [
                "ffmpeg",
                "-hide_banner",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                "nullsrc=s=256x256:d=0.1",
                "-frames:v",
                "1",
                "-c:v",
                "h264_nvenc",
                "-f",
                "null",
                "-",
            ],
            capture_output=True,
            text=True,
            timeout=12,
        )
        return res.returncode == 0
    except Exception:
        return False


def _has_audio_stream(file_path: Path) -> bool:
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-select_streams",
        "a",
        "-show_entries",
        "stream=codec_type",
        "-of",
        "csv=p=0",
        str(file_path),
    ]
    try:
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=15)
        return bool(res.stdout.strip())
    except Exception:
        return False


def _ass_time(seconds: float) -> str:
    seconds = max(0.0, seconds)
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = seconds % 60
    cs = int(round((s - int(s)) * 100))
    sec_int = int(s)
    if cs >= 100:
        cs = 0
        sec_int += 1
        if sec_int >= 60:
            sec_int = 0
            m += 1
            if m >= 60:
                m = 0
                h += 1
    return f"{h}:{m:02d}:{sec_int:02d}.{cs:02d}"


def _ass_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}").replace("\n", "\\N")


def _wrap_title(text: str, max_chars_per_line: int = 24) -> str:
    words = text.strip().split()
    lines: list[str] = []
    cur: list[str] = []
    for w in words:
        if cur and sum(len(x) for x in cur) + len(cur) + len(w) > max_chars_per_line:
            lines.append(" ".join(cur))
            cur = [w]
        else:
            cur.append(w)
    if cur:
        lines.append(" ".join(cur))
    return "\\N".join(lines[:3])


def generate_karaoke_ass(
    words: list[dict[str, Any]],
    out_ass: Path,
    play_res_x: int,
    play_res_y: int,
    font_name: str = "Arial",
    sub_margin_v: int = 380,
    sub_font_size: int = 68,
    top_title: str = "",
    clip_duration: float = 60.0,
) -> Path:
    """Create UTF-8 ASS subtitle file with word-by-word yellow karaoke highlight + optional top Hook Banner."""
    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {play_res_x}
PlayResY: {play_res_y}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,{font_name},{sub_font_size},&H00FFFFFF,&H0000FFFF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,5,2,2,60,60,{sub_margin_v},1
Style: TopTitle,{font_name},62,&H0000F2FF,&H00FFFFFF,&H00000000,&H99000000,-1,0,0,0,100,100,0,0,3,10,0,8,70,70,170,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    events: list[str] = []

    if top_title.strip():
        wrapped = _wrap_title(top_title.strip(), 22)
        events.append(
            f"Dialogue: 1,0:00:00.00,{_ass_time(clip_duration)},TopTitle,,0,0,0,,{_ass_escape(wrapped)}"
        )

    chunks: list[list[dict[str, Any]]] = []
    cur: list[dict[str, Any]] = []
    for w in words:
        word_text = (w.get("word") or "").strip()
        if not word_text:
            continue
        if cur:
            gap = float(w["start"]) - float(cur[-1]["end"])
            cur_chars = sum(len(x["word"]) + 1 for x in cur)
            if len(cur) >= 5 or cur_chars + len(word_text) > 26 or gap > 0.7:
                chunks.append(cur)
                cur = []
        cur.append({"start": float(w["start"]), "end": float(w["end"]), "word": word_text})
    if cur:
        chunks.append(cur)

    for chunk in chunks:
        c_end_limit = max(c["end"] for c in chunk)
        for idx, active in enumerate(chunk):
            st = max(0.0, active["start"])
            ed = active["end"]
            if idx + 1 < len(chunk):
                ed = max(ed, min(chunk[idx + 1]["start"], c_end_limit))
            if ed <= st:
                ed = st + 0.12
            parts = []
            for j, item in enumerate(chunk):
                escaped = _ass_escape(item["word"])
                if j == idx:
                    parts.append(r"{\c&H0000FFFF&\fscx108\fscy108}" + escaped + r"{\c&H00FFFFFF&\fscx100\fscy100}")
                else:
                    parts.append(escaped)
            line_text = " ".join(parts)
            events.append(
                f"Dialogue: 0,{_ass_time(st)},{_ass_time(ed)},Default,,0,0,0,,{line_text}"
            )

    out_ass.write_text(header + "\n".join(events) + "\n", encoding="utf-8-sig")
    return out_ass


def _move_or_stream_copy(src: Path, dst: Path) -> Path:
    """Move temp file to final output without loading multi-hundred-MB videos into RAM."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    if src.resolve() == dst.resolve():
        return dst
    try:
        shutil.move(str(src), str(dst))
    except OSError:
        shutil.copyfile(str(src), str(dst))
    return dst


class VideoEditor:
    """FFmpeg NVENC-accelerated editor supporting:
    - Vertical 9:16 (Smart Anime Split / Blur Framed) + Vietnamese karaoke subtitles
    - Horizontal 16:9 Long-form highlight compilation + Intro/Outro + single-pass subtitles/overlays
    - Auto Meme Video/GIF overlays (with green screen colorkey), Sound FX mixing, and Channel Logo watermark
    """

    def __init__(self, cfg: dict[str, Any], assets: AssetLibrary | None = None) -> None:
        self.cfg = cfg
        self.assets = assets or AssetLibrary(cfg)
        self.data_dir = get_data_dir(cfg)
        self.ssd_dir = get_ssd_dir(cfg)
        self.temp_dir = get_temp_dir(cfg)
        self.temp_dir.mkdir(parents=True, exist_ok=True)

        ssd_cascade = self.ssd_dir / "models" / "lbpcascade_animeface.xml"
        hdd_cascade = self.data_dir / "models" / "lbpcascade_animeface.xml"
        self.cascade_path = ssd_cascade if ssd_cascade.exists() else hdd_cascade

        self.ffmpeg_threads = str(int(cfg["hardware"].get("ffmpeg_threads", 4)))
        self.use_nvenc = bool(cfg["hardware"].get("prefer_nvenc", True)) and _has_nvenc()

    def _video_codec_args(self) -> list[str]:
        if self.use_nvenc:
            return [
                "-c:v",
                "h264_nvenc",
                "-preset",
                "p4",
                "-rc",
                "vbr",
                "-cq",
                "23",
                "-b:v",
                "0",
                "-pix_fmt",
                "yuv420p",
            ]
        return [
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "23",
            "-threads",
            self.ffmpeg_threads,
            "-pix_fmt",
            "yuv420p",
        ]

    def _resolve_effect_events(
        self,
        effect_cues: list[dict[str, Any]],
        clip_start_sec: float,
        clip_duration: float,
        max_memes: int,
        max_sfx: int,
        max_broll: int = 0,
    ) -> tuple[list[tuple[float, Path]], list[tuple[float, Path]], list[tuple[float, Path]]]:
        acfg = self.cfg.get("assets", {})
        enable_memes = bool(acfg.get("enable_memes", True))
        enable_sfx = bool(acfg.get("enable_sfx", True))
        enable_broll = bool(acfg.get("enable_broll", True))

        meme_events: list[tuple[float, Path]] = []
        sfx_events: list[tuple[float, Path]] = []
        broll_events: list[tuple[float, Path]] = []
        used_memes: set[Path] = set()
        used_sfx: set[Path] = set()
        used_broll: set[Path] = set()

        sorted_cues = sorted(effect_cues or [], key=lambda c: float(c.get("at_sec", 0)))
        last_meme_t = -99.0
        last_sfx_t = -99.0
        last_broll_t = -99.0

        for cue in sorted_cues:
            raw_t = float(cue.get("at_sec", 0))
            rel_t = raw_t - clip_start_sec if raw_t >= clip_start_sec else raw_t
            if rel_t < 1.5 or rel_t > max(2.0, clip_duration - 2.5):
                continue
            mood = str(cue.get("mood") or "funny").lower()

            if (
                enable_broll
                and max_broll > 0
                and cue.get("use_broll", False)
                and len(broll_events) < max_broll
                and (rel_t - last_broll_t >= 9.0)
            ):
                b_path = self.assets.pick_broll(mood, exclude=used_broll)
                if b_path:
                    broll_events.append((round(rel_t, 2), b_path))
                    used_broll.add(b_path)
                    last_broll_t = rel_t

            if enable_memes and cue.get("use_meme", True) and len(meme_events) < max_memes and (rel_t - last_meme_t >= 7.0):
                m_path = self.assets.pick_meme(mood, exclude=used_memes)
                if m_path:
                    meme_events.append((round(rel_t, 2), m_path))
                    used_memes.add(m_path)
                    last_meme_t = rel_t

            if enable_sfx and cue.get("use_sfx", True) and len(sfx_events) < max_sfx and (rel_t - last_sfx_t >= 4.0):
                s_path = self.assets.pick_sfx(mood, exclude=used_sfx)
                if s_path:
                    sfx_events.append((round(rel_t, 2), s_path))
                    used_sfx.add(s_path)
                    last_sfx_t = rel_t

        return meme_events, sfx_events, broll_events

    def _apply_effects_and_watermark(
        self,
        base_video: Path,
        out_path: Path,
        canvas_w: int,
        canvas_h: int,
        meme_events: list[tuple[float, Path]],
        sfx_events: list[tuple[float, Path]],
        ass_subtitle_file: Path | None = None,
        work_dir: Path | None = None,
        broll_events: list[tuple[float, Path]] | None = None,
    ) -> Path:
        """Overlay optional reusable B-Roll cutaways (muted to preserve narration),
        ASS subtitles, Meme clips (green-screen colorkey), SFX audio,
        and Logo watermark in a SINGLE combined FFmpeg encode pass.
        """
        acfg = self.cfg.get("assets", {})
        logo_path = self.assets.get_logo_path() if acfg.get("enable_watermark", True) else None
        has_ass = ass_subtitle_file is not None and ass_subtitle_file.exists()
        broll_list = broll_events or []

        if not has_ass and not broll_list and not meme_events and not sfx_events and not logo_path:
            return _move_or_stream_copy(base_video, out_path)

        sfx_vol = float(acfg.get("sfx_volume", 0.55))
        meme_vol = float(acfg.get("meme_volume", 0.55))
        has_base_audio = _has_audio_stream(base_video)

        inputs: list[str] = ["-threads", self.ffmpeg_threads, "-i", str(base_video.resolve())]
        fc_parts: list[str] = []
        v_curr = "0:v"
        next_idx = 1

        # 1. Reusable B-Roll Cutaway scenes (muted, placed BEFORE ASS subtitles so text stays crisp!)
        for b_i, (t_sec, b_path) in enumerate(broll_list):
            inputs.extend(["-i", str(b_path.resolve())])
            idx = next_idx
            next_idx += 1
            if canvas_w <= 1080:
                # Vertical 9:16: sleek centered B-Roll frame above subtitles
                bw, bh = canvas_w, int(canvas_h * 0.48)
                pos_x, pos_y = "0", str(int(canvas_h * 0.22))
            else:
                # Horizontal 16:9: full-screen cutaway
                bw, bh = canvas_w, canvas_h
                pos_x, pos_y = "0", "0"
            fc_parts.append(
                f"[{idx}:v]trim=duration=3.5,setpts=PTS-STARTPTS+{t_sec:.2f}/TB,"
                f"scale={bw}:{bh}:force_original_aspect_ratio=increase,crop={bw}:{bh},fps=30[bv{b_i}]"
            )
            v_next = f"vb{b_i}"
            fc_parts.append(
                f"[{v_curr}][bv{b_i}]overlay={pos_x}:{pos_y}:enable='between(t,{t_sec:.2f},{t_sec + 3.5:.2f})':eof_action=pass[{v_next}]"
            )
            v_curr = v_next

        if has_ass and ass_subtitle_file is not None:
            # Using bare filename + cwd=ass_subtitle_file.parent avoids Windows 'D:\' colon escaping bugs in libass!
            fc_parts.append(f"[{v_curr}]ass={ass_subtitle_file.name}[vsub]")
            v_curr = "vsub"

        audio_labels: list[str] = []
        if has_base_audio:
            fc_parts.append("[0:a]aresample=48000,aformat=channel_layouts=stereo[a0]")
            audio_labels.append("[a0]")

        if logo_path and logo_path.exists():
            inputs.extend(["-i", str(logo_path.resolve())])
            logo_w = 135 if canvas_w <= 1080 else 160
            fc_parts.append(f"[{next_idx}:v]scale={logo_w}:-1[wm]")
            fc_parts.append(f"[{v_curr}][wm]overlay=W-w-32:32[vwm]")
            v_curr = "vwm"
            next_idx += 1

        meme_w = int(canvas_w * 0.42) if canvas_w <= 1080 else int(canvas_w * 0.28)
        for m_i, (t_sec, m_path) in enumerate(meme_events):
            inputs.extend(["-i", str(m_path.resolve())])
            idx = next_idx
            next_idx += 1

            v_chain = f"[{idx}:v]trim=duration=4.5,setpts=PTS-STARTPTS+{t_sec:.2f}/TB,scale={meme_w}:-2:flags=lanczos,format=rgba"
            if self.assets.is_green_screen_meme(m_path):
                v_chain += ",colorkey=0x00FF00:0.28:0.15"
            v_chain += f"[mv{m_i}]"
            fc_parts.append(v_chain)

            if canvas_w <= 1080:
                pos_x, pos_y = "W-w-30", "H-h-560"
            else:
                pos_x, pos_y = "W-w-45", "H-h-150"

            v_next = f"vm{m_i}"
            fc_parts.append(
                f"[{v_curr}][mv{m_i}]overlay={pos_x}:{pos_y}:enable='gte(t,{t_sec:.2f})':eof_action=pass[{v_next}]"
            )
            v_curr = v_next

            if has_base_audio and m_path.suffix.lower() != ".gif" and _has_audio_stream(m_path):
                delay_ms = int(t_sec * 1000)
                fc_parts.append(
                    f"[{idx}:a]atrim=duration=4.5,asetpts=PTS-STARTPTS,aresample=48000,aformat=channel_layouts=stereo,"
                    f"volume={meme_vol:.2f},adelay={delay_ms}|{delay_ms}[ma{m_i}]"
                )
                audio_labels.append(f"[ma{m_i}]")

        if has_base_audio:
            for s_i, (t_sec, s_path) in enumerate(sfx_events):
                inputs.extend(["-i", str(s_path.resolve())])
                idx = next_idx
                next_idx += 1
                delay_ms = int(t_sec * 1000)
                fc_parts.append(
                    f"[{idx}:a]atrim=duration=4.0,asetpts=PTS-STARTPTS,aresample=48000,aformat=channel_layouts=stereo,"
                    f"volume={sfx_vol:.2f},adelay={delay_ms}|{delay_ms}[sa{s_i}]"
                )
                audio_labels.append(f"[sa{s_i}]")

        map_args: list[str] = [
            "-map",
            f"[{v_curr}]" if not v_curr.startswith("0:") else v_curr,
        ]
        audio_codec_args: list[str] = []
        if len(audio_labels) > 1:
            fc_parts.append(
                f"{''.join(audio_labels)}amix=inputs={len(audio_labels)}:duration=first:dropout_transition=0:normalize=0,"
                f"alimiter=limit=0.95[aout]"
            )
            map_args.extend(["-map", "[aout]"])
            audio_codec_args = ["-c:a", "aac", "-b:a", "192k", "-ar", "48000"]
        elif len(audio_labels) == 1:
            # No SFX/meme audio mixed -> lossless audio stream copy if only video changed!
            fc_parts = [p for p in fc_parts if not p.endswith("[a0]")]
            map_args.extend(["-map", "0:a:0?"])
            audio_codec_args = ["-c:a", "copy"]

        cmd = [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            *inputs,
            "-filter_complex",
            ";".join(fc_parts),
            *map_args,
            *self._video_codec_args(),
            *audio_codec_args,
            "-movflags",
            "+faststart",
            str(out_path.resolve()),
        ]
        run_cwd = str((work_dir or (ass_subtitle_file.parent if ass_subtitle_file else out_path.parent)).resolve())
        try:
            subprocess.run(cmd, cwd=run_cwd, check=True, capture_output=True, timeout=1200)
        except Exception:
            # Safe fallback: if a user-dropped meme/SFX/B-Roll file is corrupted, still deliver clean base video!
            _move_or_stream_copy(base_video, out_path)
        return out_path

    def detect_anime_avatar_box(
        self,
        video_path: str | Path,
        start_sec: float,
        end_sec: float,
    ) -> tuple[int, int, int, int] | None:
        if not self.cascade_path.exists():
            return None

        cascade = cv2.CascadeClassifier(str(self.cascade_path))
        if cascade.empty():
            return None

        cap = cv2.VideoCapture(str(video_path))
        if not cap.isOpened():
            return None

        try:
            fps = cap.get(cv2.CAP_PROP_FPS) or 30.0
            vid_w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 1920)
            vid_h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 1080)
            duration = max(1.0, end_sec - start_sec)
            sample_times = np.linspace(
                start_sec + 0.5,
                max(start_sec + 1.0, end_sec - 0.5),
                num=min(12, max(4, int(duration // 3))),
            )

            boxes: list[tuple[float, float, float, float]] = []
            for t in sample_times:
                cap.set(cv2.CAP_PROP_POS_FRAMES, int(t * fps))
                ok, frame = cap.read()
                if not ok or frame is None:
                    continue
                scale = 640.0 / max(1, vid_w)
                small = cv2.resize(frame, (640, max(1, int(vid_h * scale))))
                gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
                gray = cv2.equalizeHist(gray)
                faces = cascade.detectMultiScale(gray, scaleFactor=1.1, minNeighbors=4, minSize=(28, 28))
                if len(faces) > 0:
                    fx, fy, fw, fh = max(faces, key=lambda b: b[2] * b[3])
                    boxes.append((fx / scale, fy / scale, fw / scale, fh / scale))

            if len(boxes) < max(2, int(len(sample_times) * 0.30)):
                return None

            arr = np.array(boxes, dtype=np.float32)
            med_cx = float(np.median(arr[:, 0] + arr[:, 2] / 2.0))
            med_cy = float(np.median(arr[:, 1] + arr[:, 3] / 2.0))
            med_w = float(np.median(arr[:, 2]))

            crop_w = int(min(vid_w, max(med_w * 3.0, vid_w * 0.28)))
            crop_h = int(min(vid_h, crop_w * (760.0 / 1080.0)))
            crop_x = int(max(0, min(vid_w - crop_w, med_cx - crop_w / 2.0)))
            crop_y = int(max(0, min(vid_h - crop_h, med_cy - crop_h * 0.38)))
            return (crop_x, crop_y, crop_w, crop_h)
        finally:
            cap.release()

    def render_vertical_clip(
        self,
        video_path: str | Path,
        start_sec: float,
        end_sec: float,
        words: list[dict[str, Any]],
        hook_text: str,
        out_path: str | Path,
        effect_cues: list[dict[str, Any]] | None = None,
    ) -> tuple[Path, str]:
        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        duration = max(1.0, end_sec - start_sec)

        vcfg = self.cfg["editing"]["vertical"]
        acfg = self.cfg.get("assets", {})
        requested_layout = vcfg.get("layout_mode", "smart_anime_split")
        burn_subs = bool(vcfg.get("burn_subtitles", True))
        show_title = bool(vcfg.get("show_top_title", True))
        font_name = vcfg.get("font_name", "Arial")

        avatar_box = None
        if requested_layout == "smart_anime_split":
            avatar_box = self.detect_anime_avatar_box(video_path, start_sec, end_sec)

        layout_used = "smart_anime_split" if avatar_box else "blur_framed"

        rel_words = [
            {
                "start": max(0.0, float(w["start"]) - start_sec),
                "end": max(0.0, float(w["end"]) - start_sec),
                "word": w["word"],
            }
            for w in words
            if float(w["end"]) >= start_sec and float(w["start"]) <= end_sec
        ]

        meme_events, sfx_events, broll_events = self._resolve_effect_events(
            effect_cues=effect_cues or [],
            clip_start_sec=start_sec,
            clip_duration=duration,
            max_memes=int(acfg.get("max_memes_per_vertical", 2)),
            max_sfx=int(acfg.get("max_sfx_per_vertical", 3)),
            max_broll=int(acfg.get("max_broll_per_vertical", 2)),
        )

        with tempfile.TemporaryDirectory(dir=self.temp_dir, prefix="vert_") as tmp:
            tmp_dir = Path(tmp)
            ass_file = tmp_dir / "subs.ass"
            has_ass = burn_subs or (show_title and bool(hook_text.strip()))
            if has_ass:
                generate_karaoke_ass(
                    words=rel_words if burn_subs else [],
                    out_ass=ass_file,
                    play_res_x=1080,
                    play_res_y=1920,
                    font_name=font_name,
                    sub_margin_v=430 if layout_used == "blur_framed" else 690,
                    sub_font_size=68,
                    top_title=hook_text if show_title else "",
                    clip_duration=duration,
                )

            if layout_used == "smart_anime_split" and avatar_box:
                ax, ay, aw, ah = avatar_box
                fc = (
                    f"[0:v]split=2[game_src][ava_src];"
                    f"[game_src]scale=1080:1160:force_original_aspect_ratio=increase,crop=1080:1160[top];"
                    f"[ava_src]crop={aw}:{ah}:{ax}:{ay},scale=1080:760:force_original_aspect_ratio=increase,crop=1080:760[bot];"
                    f"[top][bot]vstack=inputs=2[base]"
                )
            else:
                fc = (
                    "[0:v]split=2[bg_src][fg_src];"
                    "[bg_src]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,"
                    "boxblur=25:3,eq=brightness=-0.12[bg];"
                    "[fg_src]scale=1080:-2[fg];"
                    "[bg][fg]overlay=(W-w)/2:(H-h)/2[base]"
                )

            # If B-Roll is overlaid in pass 2, defer ASS subtitles to pass 2 so subs stay cleanly above B-Roll!
            defer_ass_to_effects = has_ass and bool(broll_events)
            if has_ass and not defer_ass_to_effects:
                fc += ";[base]ass=subs.ass[vout]"
            else:
                fc += ";[base]copy[vout]"

            base_out = tmp_dir / "base_vert.mp4"
            has_src_audio = _has_audio_stream(Path(video_path))
            audio_args = (
                [
                    "-map",
                    "0:a:0",
                    "-c:a",
                    "aac",
                    "-b:a",
                    "160k",
                    "-ar",
                    "48000",
                    "-af",
                    "loudnorm=I=-14:TP=-1.5:LRA=11",
                ]
                if has_src_audio
                else []
            )
            cmd = [
                "ffmpeg",
                "-y",
                "-v",
                "error",
                "-threads",
                self.ffmpeg_threads,
                "-ss",
                f"{start_sec:.3f}",
                "-t",
                f"{duration:.3f}",
                "-i",
                str(Path(video_path).resolve()),
                "-filter_complex",
                fc,
                "-map",
                "[vout]",
                *self._video_codec_args(),
                *audio_args,
                "-movflags",
                "+faststart",
                str(base_out.resolve()),
            ]
            subprocess.run(cmd, cwd=str(tmp_dir), check=True, capture_output=True, timeout=900)

            self._apply_effects_and_watermark(
                base_video=base_out,
                out_path=out_path,
                canvas_w=1080,
                canvas_h=1920,
                meme_events=meme_events,
                sfx_events=sfx_events,
                ass_subtitle_file=ass_file if defer_ass_to_effects else None,
                work_dir=tmp_dir,
                broll_events=broll_events,
            )
        return out_path, layout_used

    def _normalize_intro_outro(self, src: Path, dst: Path) -> Path:
        has_aud = _has_audio_stream(src)
        if has_aud:
            cmd = [
                "ffmpeg",
                "-y",
                "-v",
                "error",
                "-threads",
                self.ffmpeg_threads,
                "-i",
                str(src.resolve()),
                "-vf",
                "scale=1920:1080:force_original_aspect_ratio=decrease,pad=1920:1080:(ow-iw)/2:(oh-ih)/2,fps=30",
                "-af",
                "aresample=48000",
                *self._video_codec_args(),
                "-c:a",
                "aac",
                "-b:a",
                "192k",
                "-ar",
                "48000",
                "-ac",
                "2",
                str(dst.resolve()),
            ]
        else:
            # Generate silent stereo track so concat never mismatches audio streams
            cmd = [
                "ffmpeg",
                "-y",
                "-v",
                "error",
                "-threads",
                self.ffmpeg_threads,
                "-i",
                str(src.resolve()),
                "-f",
                "lavfi",
                "-i",
                "anullsrc=channel_layout=stereo:sample_rate=48000",
                "-vf",
                "scale=1920:1080:force_original_aspect_ratio=decrease,pad=1920:1080:(ow-iw)/2:(oh-ih)/2,fps=30",
                "-shortest",
                *self._video_codec_args(),
                "-c:a",
                "aac",
                "-b:a",
                "192k",
                "-ar",
                "48000",
                "-ac",
                "2",
                str(dst.resolve()),
            ]
        subprocess.run(cmd, check=True, capture_output=True, timeout=300)
        return dst

    def render_horizontal_compilation(
        self,
        video_path: str | Path,
        segments: list[dict[str, Any]],
        all_words: list[dict[str, Any]],
        out_path: str | Path,
    ) -> tuple[Path, float]:
        """Render 1920x1080 horizontal compilation for YouTube & Facebook (NOT TikTok).
        Returns `(out_path, intro_duration_sec)` so chapter timestamps match exact intro offset!
        """
        out_path = Path(out_path)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        hcfg = self.cfg["editing"]["horizontal"]
        acfg = self.cfg.get("assets", {})
        burn_subs = bool(hcfg.get("burn_subtitles", True))
        fade_sec = float(hcfg.get("crossfade_sec", 0.35))
        font_name = self.cfg["editing"]["vertical"].get("font_name", "Arial")
        has_src_audio = _has_audio_stream(Path(video_path))

        intro_duration_sec = 0.0

        with tempfile.TemporaryDirectory(dir=self.temp_dir, prefix="horiz_") as tmp:
            tmp_dir = Path(tmp)
            part_files: list[Path] = []
            compiled_words: list[dict[str, Any]] = []
            compiled_cues: list[dict[str, Any]] = []
            running_offset = 0.0

            if acfg.get("enable_intro_outro", True):
                intro = self.assets.get_intro_path()
                if intro and intro.exists():
                    try:
                        intro_part = self._normalize_intro_outro(intro, tmp_dir / "intro_part.mp4")
                        part_files.append(intro_part)
                        from app.sources import probe_video_duration

                        intro_duration_sec = probe_video_duration(intro_part)
                        running_offset += intro_duration_sec
                    except Exception:
                        intro_duration_sec = 0.0

            for idx, seg in enumerate(segments):
                st = float(seg["start_sec"])
                ed = float(seg["end_sec"])
                dur = max(2.0, ed - st)
                part_file = tmp_dir / f"part_{idx:02d}.mp4"

                for w in all_words:
                    ws = float(w["start"])
                    we = float(w["end"])
                    if we >= st and ws <= ed:
                        compiled_words.append(
                            {
                                "start": running_offset + max(0.0, ws - st),
                                "end": running_offset + max(0.0, we - st),
                                "word": w["word"],
                            }
                        )

                for cue in seg.get("effect_cues") or []:
                    ct = float(cue.get("at_sec", 0))
                    if st <= ct <= ed:
                        compiled_cues.append(
                            {
                                "at_sec": running_offset + (ct - st),
                                "mood": cue.get("mood", "funny"),
                                "use_meme": cue.get("use_meme", True),
                                "use_sfx": cue.get("use_sfx", True),
                                "use_broll": cue.get("use_broll", False),
                            }
                        )

                vf_parts = [
                    "scale=1920:1080:force_original_aspect_ratio=decrease",
                    "pad=1920:1080:(ow-iw)/2:(oh-ih)/2",
                    "fps=30",
                ]
                af_parts = ["aresample=48000"]
                if fade_sec > 0 and dur > fade_sec * 3:
                    fade_out_start = max(0.1, dur - fade_sec)
                    vf_parts.append(f"fade=t=in:st=0:d={fade_sec:.2f}")
                    vf_parts.append(f"fade=t=out:st={fade_out_start:.2f}:d={fade_sec:.2f}")
                    af_parts.append(f"afade=t=in:st=0:d={fade_sec:.2f}")
                    af_parts.append(f"afade=t=out:st={fade_out_start:.2f}:d={fade_sec:.2f}")

                if has_src_audio:
                    cmd_part = [
                        "ffmpeg",
                        "-y",
                        "-v",
                        "error",
                        "-threads",
                        self.ffmpeg_threads,
                        "-ss",
                        f"{st:.3f}",
                        "-t",
                        f"{dur:.3f}",
                        "-i",
                        str(Path(video_path).resolve()),
                        "-vf",
                        ",".join(vf_parts),
                        "-af",
                        ",".join(af_parts),
                        *self._video_codec_args(),
                        "-c:a",
                        "aac",
                        "-b:a",
                        "192k",
                        "-ar",
                        "48000",
                        "-ac",
                        "2",
                        str(part_file.resolve()),
                    ]
                else:
                    cmd_part = [
                        "ffmpeg",
                        "-y",
                        "-v",
                        "error",
                        "-threads",
                        self.ffmpeg_threads,
                        "-ss",
                        f"{st:.3f}",
                        "-t",
                        f"{dur:.3f}",
                        "-i",
                        str(Path(video_path).resolve()),
                        "-f",
                        "lavfi",
                        "-i",
                        "anullsrc=channel_layout=stereo:sample_rate=48000",
                        "-vf",
                        ",".join(vf_parts),
                        "-shortest",
                        *self._video_codec_args(),
                        "-c:a",
                        "aac",
                        "-b:a",
                        "192k",
                        "-ar",
                        "48000",
                        "-ac",
                        "2",
                        str(part_file.resolve()),
                    ]
                subprocess.run(cmd_part, check=True, capture_output=True, timeout=900)
                part_files.append(part_file)
                running_offset += dur

            if acfg.get("enable_intro_outro", True):
                outro = self.assets.get_outro_path()
                if outro and outro.exists():
                    try:
                        outro_part = self._normalize_intro_outro(outro, tmp_dir / "outro_part.mp4")
                        part_files.append(outro_part)
                    except Exception:
                        pass

            concat_list = tmp_dir / "concat.txt"
            concat_list.write_text(
                "\n".join(f"file '{p.name}'" for p in part_files),
                encoding="utf-8",
            )

            merged = tmp_dir / "merged.mp4"
            subprocess.run(
                [
                    "ffmpeg",
                    "-y",
                    "-v",
                    "error",
                    "-f",
                    "concat",
                    "-safe",
                    "0",
                    "-i",
                    concat_list.name,
                    "-c",
                    "copy",
                    merged.name,
                ],
                cwd=str(tmp_dir),
                check=True,
                capture_output=True,
                timeout=600,
            )

            ass_file: Path | None = None
            if burn_subs and compiled_words:
                ass_file = tmp_dir / "horiz_subs.ass"
                generate_karaoke_ass(
                    words=compiled_words,
                    out_ass=ass_file,
                    play_res_x=1920,
                    play_res_y=1080,
                    font_name=font_name,
                    sub_margin_v=75,
                    sub_font_size=56,
                    top_title="",
                    clip_duration=running_offset,
                )

            meme_events, sfx_events, broll_events = self._resolve_effect_events(
                effect_cues=compiled_cues,
                clip_start_sec=0.0,
                clip_duration=running_offset,
                max_memes=int(acfg.get("max_memes_per_horizontal", 6)),
                max_sfx=int(acfg.get("max_sfx_per_horizontal", 10)),
                max_broll=int(acfg.get("max_broll_per_horizontal", 6)),
            )

            # Single combined post-concat pass (B-Roll + ASS subtitles + watermark + green-screen memes + SFX)
            self._apply_effects_and_watermark(
                base_video=merged,
                out_path=out_path,
                canvas_w=1920,
                canvas_h=1080,
                meme_events=meme_events,
                sfx_events=sfx_events,
                ass_subtitle_file=ass_file,
                work_dir=tmp_dir,
                broll_events=broll_events,
            )

        return out_path, intro_duration_sec
