from __future__ import annotations

import re
import subprocess
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
import yaml
from fastapi.testclient import TestClient

import app.config as cfg_mod
from app.assets import AssetLibrary
from app.database import Database
from app.editor import VideoEditor
from app.llm_brain import HybridBrain
from app.pipeline import StudioPipeline
from app.signals import detect_candidate_windows
from app.sources import SourceManager
from app.uploaders.manager import UploaderManager
from app.web.server import create_app

REPO_ROOT = Path(__file__).resolve().parent.parent


def _setup_v13_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, Path, dict[str, Any]]:
    ssd_dir = tmp_path / "ssd_c"
    hdd_dir = tmp_path / "hdd_d"
    base_example = yaml.safe_load((REPO_ROOT / "config.example.yaml").read_text(encoding="utf-8"))
    base_example["general"]["ssd_dir"] = str(ssd_dir)
    base_example["general"]["data_dir"] = str(hdd_dir)
    base_example["general"]["local_source_dir"] = str(hdd_dir / "1_NGUON_VIDEO")
    base_example["assets"]["root_dir"] = str(hdd_dir / "2_KHO_TAI_NGUYEN_DUNG_LAI")
    base_example["hardware"]["prefer_nvenc"] = False

    example_path = tmp_path / "config.example.yaml"
    user_cfg_path = tmp_path / "config.yaml"
    example_path.write_text(yaml.safe_dump(base_example, allow_unicode=True, sort_keys=False), encoding="utf-8")

    monkeypatch.setattr(cfg_mod, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(cfg_mod, "EXAMPLE_CONFIG_PATH", example_path)
    monkeypatch.setattr(cfg_mod, "CONFIG_PATH", user_cfg_path)
    loaded = cfg_mod.load_config()
    return ssd_dir, hdd_dir, loaded


def _gen_mp4(out_mp4: Path, duration_sec: float = 5.0, w: int = 640, h: int = 360) -> Path:
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            "ffmpeg", "-y", "-v", "error",
            "-f", "lavfi", "-i", f"testsrc=size={w}x{h}:rate=24:duration={duration_sec}",
            "-f", "lavfi", "-i", f"sine=frequency=440:sample_rate=44100:duration={duration_sec}",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "96k", str(out_mp4),
        ],
        check=True,
        capture_output=True,
        timeout=60,
    )
    return out_mp4


def test_all_windows_scripts_use_crlf_and_safe_cmd_syntax() -> None:
    bat_files = list(REPO_ROOT.rglob("*.bat")) + list(REPO_ROOT.rglob("*.ps1"))
    assert len(bat_files) >= 8
    for p in bat_files:
        raw = p.read_bytes()
        # Every LF must be preceded by CR (strict CRLF)
        lone_lf = raw.replace(b"\r\n", b"").count(b"\n")
        assert lone_lf == 0, f"{p.name} contains {lone_lf} non-CRLF Unix line endings!"

    # Verify no unescaped ')' inside echo lines within if (...) blocks in .bat files
    for bat in REPO_ROOT.rglob("*.bat"):
        text = bat.read_text(encoding="utf-8", errors="ignore")
        in_block = False
        for lineno, line in enumerate(text.splitlines(), start=1):
            stripped = line.strip()
            if re.match(r"^(if|else)\b.*\(\s*$", stripped, re.IGNORECASE):
                in_block = True
                continue
            if stripped == ")":
                in_block = False
                continue
            if in_block and stripped.lower().startswith("echo "):
                assert ")" not in stripped.replace("^)", ""), (
                    f"{bat.name}:{lineno} has unescaped ')' inside if-block echo: {stripped}"
                )

    # Verify PowerShell installer avoids PowerShell 7-only operators (??) for Win10 LTSC PS 5.1 compatibility
    ps1_text = (REPO_ROOT / "scripts" / "install_win10_ltsc.ps1").read_text(encoding="utf-8")
    assert "??" not in ps1_text
    assert "Tls12" in ps1_text
    assert "Tailscale" in ps1_text
    assert "RustDesk" in ps1_text
    assert "faster_whisper" in ps1_text


def test_power_outage_job_recovery(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    ssd_dir, hdd_dir, cfg = _setup_v13_env(tmp_path, monkeypatch)
    dl_dir = cfg_mod.get_downloads_dir(cfg)
    dl_dir.mkdir(parents=True, exist_ok=True)
    part_file = dl_dir / "abc123.mp4.part"
    part_file.write_bytes(b"partial-download")

    db = Database(ssd_dir)
    s1 = db.upsert_source("youtube", "yt::s1", "Interrupted Download", status="downloading")
    s2 = db.upsert_source("local", "local::s2", "Interrupted Render", status="processing", content_mode="story")
    s3 = db.upsert_source("local", "local::s3", "Already Done", status="done")
    c1 = db.create_clip(
        source_id=s3,
        orientation="vertical",
        layout_used="blur_framed",
        title="Interrupted Upload",
        description="desc",
        hashtags=["#vtuber"],
        file_path=str(hdd_dir / "c1.mp4"),
        status="uploading",
    )

    # Starting StudioPipeline MUST automatically recover interrupted jobs and clean .part files
    pipeline = StudioPipeline()
    assert pipeline.last_recovery_summary["sources_recovered"] == 2
    assert pipeline.last_recovery_summary["clips_recovered"] == 1
    assert pipeline.last_recovery_summary["temp_files_cleaned"] == 1
    assert not part_file.exists()

    assert db.get_source_by_external_id("yt::s1")["status"] == "queued"
    assert db.get_source_by_external_id("local::s2")["status"] == "queued"
    assert db.get_source_by_external_id("local::s2")["content_mode"] == "story"
    assert db.get_source_by_external_id("local::s3")["status"] == "done"
    assert db.get_clip(c1)["status"] == "approved"


def test_three_drawer_layout_storytelling_and_reusable_broll(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _ssd, hdd_dir, cfg = _setup_v13_env(tmp_path, monkeypatch)

    # 1. Clean 3-Drawer directories exist
    assert (hdd_dir / "1_NGUON_VIDEO" / "2_Ke_Chuyen_Story").is_dir()
    assert (hdd_dir / "2_KHO_TAI_NGUYEN_DUNG_LAI" / "1_Phan_Canh_BRoll" / "hai_huoc").is_dir()
    assert (hdd_dir / "3_VIDEO_XUAT_RA" / "1_Shorts_Doc_9_16").is_dir()
    assert (hdd_dir / ".system_cache" / "temp").is_dir()

    # 2. Local source in 2_Ke_Chuyen_Story auto-detects content_mode='story'
    story_mp4 = _gen_mp4(hdd_dir / "1_NGUON_VIDEO" / "2_Ke_Chuyen_Story" / "ke_chuyen_ma.mp4", duration_sec=6.0)
    pipeline = StudioPipeline()
    with patch("app.sources.is_file_write_complete", return_value=True):
        added = pipeline.sources.scan_local_sources()
    assert added == 1
    src = pipeline.db.list_sources(limit=5)[0]
    assert src["content_mode"] == "story"

    # 3. Storytelling signal windowing + LLM prompt rules
    cands = detect_candidate_windows(story_mp4, duration_sec=25.0, content_mode="story")
    assert len(cands) >= 1 and cands[0].start_sec == 0.0

    brain = HybridBrain(cfg, db=pipeline.db)
    brain.cloud.gemini_api_key = "fake-key"
    brain.mode = "cloud_first"
    with patch.object(brain.cloud, "chat_json", return_value={"vertical_clips": [], "horizontal_video": {"enabled": False, "title": "", "summary": "", "hashtags": [], "segments": []}}) as mock_cloud:
        brain.select_clips_for_vod(
            vod_title="Kể chuyện đêm khuya",
            candidates_payload=[{"candidate_id": 0, "start_sec": 0.0, "end_sec": 25.0, "transcript_lines": []}],
            style_profile=pipeline.db.get_style_profile(),
            golden_clips=[],
            anti_clips=[],
            create_vertical=True,
            max_vertical=2,
            v_min_sec=20,
            v_max_sec=50,
            create_horizontal=False,
            h_min_sec=120,
            h_max_sec=300,
            content_mode="story",
        )
        assert "VIDEO KỂ CHUYỆN" in mock_cloud.call_args[0][0]
        assert "use_broll" in mock_cloud.call_args[0][0]

    # 4. Upload B-Roll via Web API, preview it, render a real clip with B-Roll cutaway, then delete it!
    uploader = UploaderManager(pipeline.db)
    app = create_app(pipeline, uploader)
    client = TestClient(app)

    broll_src = _gen_mp4(tmp_path / "broll_sample.mp4", duration_sec=2.0, w=640, h=360)
    r_up = client.post(
        "/api/assets/upload",
        data={"kind": "broll", "mood": "hai_huoc"},
        files={"file": ("canh_hai_01.mp4", broll_src.read_bytes(), "video/mp4")},
    )
    assert r_up.status_code == 200
    assert r_up.json()["assets"]["broll_total"] == 1

    r_prev = client.get("/api/assets/file", params={"kind": "broll", "category": "hai_huoc", "filename": "canh_hai_01.mp4"})
    assert r_prev.status_code == 200

    # Render vertical clip with B-Roll cue + Vietnamese ASS subtitles
    editor = VideoEditor(cfg, pipeline.assets)
    out_v, _ = editor.render_vertical_clip(
        video_path=story_mp4,
        start_sec=0.0,
        end_sec=5.0,
        words=[{"start": 0.5, "end": 1.5, "word": "Truyện"}, {"start": 1.6, "end": 2.6, "word": "hay"}],
        hook_text="Kể chuyện siêu cuốn!",
        out_path=cfg_mod.get_vertical_clips_dir(cfg) / "story_broll_test.mp4",
        effect_cues=[{"at_sec": 1.8, "mood": "funny", "use_meme": False, "use_sfx": False, "use_broll": True}],
    )
    assert out_v.exists() and out_v.stat().st_size > 1000

    # Upload cookies + delete B-Roll via API
    r_ck = client.post("/api/setup/youtube-cookies", files={"file": ("youtube_cookies.txt", b"# Netscape HTTP Cookie File\n", "text/plain")})
    assert r_ck.status_code == 200
    assert client.get("/api/status").json()["settings"]["has_youtube_cookies"] is True

    r_del = client.delete("/api/assets/file", params={"kind": "broll", "category": "hai_huoc", "filename": "canh_hai_01.mp4"})
    assert r_del.status_code == 200
    assert r_del.json()["assets"]["broll_total"] == 0
