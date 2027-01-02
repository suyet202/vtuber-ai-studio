from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def main() -> int:
    verbose = "--verbose" in sys.argv
    errors: list[str] = []
    warnings: list[str] = []

    print("[SMOKE 1/5] Kiểm tra thư viện Python cốt lõi...")
    for mod in ("fastapi", "uvicorn", "yaml", "cv2", "numpy", "psutil", "requests", "discord"):
        try:
            __import__(mod)
        except Exception as e:
            errors.append(f"Thiếu thư viện Python '{mod}': {e}")

    try:
        import faster_whisper  # noqa: F401
        if verbose:
            print("  [OK] faster_whisper sẵn sàng.")
    except Exception as e:
        warnings.append(f"faster_whisper chưa sẵn sàng ({e})")

    try:
        from google import genai  # noqa: F401
        if verbose:
            print("  [OK] google-genai SDK sẵn sàng.")
    except Exception as e:
        warnings.append(f"google-genai chưa sẵn sàng ({e})")

    print("[SMOKE 2/5] Kiểm tra công cụ FFmpeg, FFprobe, yt-dlp, Deno...")
    for tool in ("ffmpeg", "ffprobe"):
        path = shutil.which(tool)
        if not path:
            errors.append(f"Không tìm thấy {tool} trên PATH.")
        elif verbose:
            print(f"  [OK] {tool}: {path}")

    for opt_tool in ("yt-dlp", "deno", "ollama"):
        path = shutil.which(opt_tool)
        if path and verbose:
            print(f"  [OK] {opt_tool}: {path}")
        elif not path:
            warnings.append(f"Chưa thấy '{opt_tool}' trên PATH.")

    print("[SMOKE 3/5] Kiểm tra cấu hình, Kho 3 ngăn & SQLite tự phục hồi...")
    try:
        from app.assets import AssetLibrary
        from app.config import get_ssd_dir, load_config
        from app.database import Database

        cfg = load_config()
        db = Database(get_ssd_dir(cfg))
        rec = db.recover_interrupted_jobs()
        assets = AssetLibrary(cfg)
        if verbose:
            print(f"  [OK] SQLite WAL OK (khôi phục: {rec}), Kho tài nguyên: {assets.root}")
    except Exception as e:
        errors.append(f"Lỗi khởi tạo config/DB/AssetLibrary: {e}")

    print("[SMOKE 4/5] Kiểm tra tăng tốc phần cứng GTX 1660 (NVENC)...")
    try:
        from app.editor import _has_nvenc

        has_nvenc = _has_nvenc()
        if has_nvenc:
            print("  [OK] Tăng tốc phần cứng NVIDIA NVENC (h264_nvenc) ĐANG HOẠT ĐỘNG!")
        else:
            warnings.append("Chưa mở được NVENC (có thể chưa cài Driver NVIDIA >= 551); hệ thống sẽ tự chạy CPU libx264 an toàn.")
    except Exception as e:
        warnings.append(f"Không kiểm tra được NVENC: {e}")

    print("[SMOKE 5/5] Chạy thử render clip mẫu 2 giây kèm phụ đề tiếng Việt ASS...")
    if shutil.which("ffmpeg"):
        try:
            from app.editor import generate_karaoke_ass

            with tempfile.TemporaryDirectory(prefix="vtuber_smoke_") as tmp:
                tmp_dir = Path(tmp)
                ass_path = tmp_dir / "test.ass"
                out_mp4 = tmp_dir / "smoke_out.mp4"
                generate_karaoke_ass(
                    words=[
                        {"start": 0.1, "end": 0.8, "word": "Kiểm"},
                        {"start": 0.8, "end": 1.6, "word": "tra"},
                        {"start": 1.6, "end": 2.0, "word": "OK!"},
                    ],
                    out_ass=ass_path,
                    play_res_x=640,
                    play_res_y=360,
                    top_title="VTuber AI Studio OK",
                    clip_duration=2.0,
                )
                cmd = [
                    "ffmpeg",
                    "-y",
                    "-v",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "testsrc=size=640x360:rate=24:duration=2",
                    "-f",
                    "lavfi",
                    "-i",
                    "sine=frequency=440:sample_rate=44100:duration=2",
                    "-vf",
                    f"ass={ass_path.name}",
                    "-c:v",
                    "libx264",
                    "-preset",
                    "ultrafast",
                    "-pix_fmt",
                    "yuv420p",
                    "-c:a",
                    "aac",
                    "-b:a",
                    "96k",
                    str(out_mp4),
                ]
                subprocess.run(cmd, cwd=str(tmp_dir), check=True, capture_output=True, timeout=60)
                if not out_mp4.exists() or out_mp4.stat().st_size < 1000:
                    errors.append("File video render thử không hợp lệ hoặc quá nhỏ.")
                else:
                    print(f"  [OK] Render thử video tiếng Việt thành công ({out_mp4.stat().st_size:,} bytes)!")
        except Exception as e:
            errors.append(f"Render thử video mẫu thất bại: {e}")

    print("")
    if warnings:
        print("CẢNH BÁO (không cản trở khởi chạy):")
        for w in warnings:
            print(f"  - {w}")
    if errors:
        print("LỖI CẦN SỬA:")
        for err in errors:
            print(f"  - {err}")
        return 1

    print("[THÀNH CÔNG] Hệ thống VTuber AI Studio v1.3 sẵn sàng hoạt động 24/7!")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
