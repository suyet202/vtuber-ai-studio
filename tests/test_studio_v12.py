from __future__ import annotations

import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
import yaml
from fastapi.testclient import TestClient

import app.config as cfg_mod
from app.assets import AssetLibrary
from app.database import Database
from app.discord_bot import make_discord_preview
from app.disk_guard import DiskGuard
from app.editor import VideoEditor, generate_karaoke_ass
from app.llm_brain import HybridBrain
from app.pipeline import StudioPipeline, build_chapter_lines, deduplicate_overlapping_words
from app.uploaders.manager import UploaderManager
from app.web.server import create_app


@dataclass
class _FakeCand:
    start_sec: float
    end_sec: float
    audio_score: float = 8.0
    chat_score: float = 7.0
    chat_samples: list[str] | None = None


def _make_isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, extra_cfg: dict[str, Any] | None = None) -> tuple[Path, Path, dict[str, Any]]:
    """Redirect PROJECT_ROOT / CONFIG_PATH onto tmp_path with distinct SSD & HDD directories."""
    ssd_dir = tmp_path / "ssd_c"
    hdd_dir = tmp_path / "hdd_d"
    local_src = hdd_dir / "sources_local"
    assets_dir = hdd_dir / "assets"

    base_example = yaml.safe_load((Path(__file__).resolve().parent.parent / "config.example.yaml").read_text(encoding="utf-8"))
    base_example["general"]["ssd_dir"] = str(ssd_dir)
    base_example["general"]["data_dir"] = str(hdd_dir)
    base_example["general"]["local_source_dir"] = str(local_src)
    base_example["assets"]["root_dir"] = str(assets_dir)
    base_example["hardware"]["prefer_nvenc"] = False
    base_example["editing"]["max_unpublished_clips"] = 5

    if extra_cfg:
        base_example = cfg_mod._deep_merge(base_example, extra_cfg)

    example_path = tmp_path / "config.example.yaml"
    user_cfg_path = tmp_path / "config.yaml"
    example_path.write_text(yaml.safe_dump(base_example, allow_unicode=True, sort_keys=False), encoding="utf-8")

    monkeypatch.setattr(cfg_mod, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(cfg_mod, "EXAMPLE_CONFIG_PATH", example_path)
    monkeypatch.setattr(cfg_mod, "CONFIG_PATH", user_cfg_path)

    loaded = cfg_mod.load_config()
    return ssd_dir, hdd_dir, loaded


def _generate_sample_video(out_mp4: Path, duration_sec: float = 6.0, width: int = 1280, height: int = 720) -> Path:
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        "ffmpeg",
        "-y",
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        f"testsrc=size={width}x{height}:rate=24:duration={duration_sec}",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency=440:sample_rate=44100:duration={duration_sec}",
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
    subprocess.run(cmd, check=True, capture_output=True, timeout=60)
    return out_mp4


def test_split_drive_paths_fallback_and_db_migration(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # 1. Verify unmounted Windows D:/... path safely falls back on Linux/single-drive host
    monkeypatch.setattr(cfg_mod, "PROJECT_ROOT", tmp_path)
    resolved = cfg_mod.resolve_media_path("D:/VTuberAIStudio_Data", "data")
    assert resolved == (tmp_path / "data").resolve()

    # 2. Create a legacy v1.1 studio.db in data/studio.db and confirm auto-migration to ssd_dir
    legacy_dir = tmp_path / "hdd_d"
    legacy_dir.mkdir(parents=True, exist_ok=True)
    legacy_db = Database(legacy_dir)
    src_id = legacy_db.upsert_source("local", "local::old", "VOD Cu v1.1")
    assert src_id >= 1

    ssd_dir, hdd_dir, cfg = _make_isolated_env(tmp_path, monkeypatch)
    assert (ssd_dir / "studio.db").exists()
    migrated_db = Database(ssd_dir)
    assert migrated_db.get_source_by_external_id("local::old") is not None

    guard = DiskGuard(cfg, migrated_db)
    dual = guard.get_dual_status()
    assert "media" in dual and "ssd" in dual
    assert dual["media"]["path"] == str(hdd_dir)
    assert dual["ssd"]["path"] == str(ssd_dir)


def test_five_unpublished_clips_pause_and_resume_with_reject_reason(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _ssd, hdd, _cfg = _make_isolated_env(tmp_path, monkeypatch)
    pipeline = StudioPipeline()
    uploader = UploaderManager(pipeline.db)
    pipeline.uploader_manager = uploader

    notices: list[tuple[int, int]] = []
    pipeline.on_queue_full_notify = lambda cnt, lim: notices.append((cnt, lim))

    # Queue 1 pending VOD and 5 unpublished clips
    src_id = pipeline.db.upsert_source("local", "local::vod1", "Livestream Test", file_path=str(hdd / "dummy.mp4"))
    clip_ids = []
    for i in range(5):
        cid = pipeline.db.create_clip(
            source_id=src_id,
            orientation="vertical",
            layout_used="blur_framed",
            title=f"Clip #{i+1}",
            description="Mo ta",
            hashtags=["#vtuber"],
            file_path=str(hdd / f"c{i}.mp4"),
            status="pending_approval",
        )
        clip_ids.append(cid)

    assert pipeline.db.count_unpublished_clips() == 5

    # Pipeline MUST pause at 5/5 without processing the queued VOD
    with patch.object(pipeline, "process_source") as mock_proc:
        pipeline.run_one_cycle()
        mock_proc.assert_not_called()
        assert pipeline.current_state == "paused_queue_full"
        assert notices == [(5, 5)]

    # Rejecting 1 clip via Web API WITH a specific reject_reason drops unpublished count to 4/5 and unpauses!
    app = create_app(pipeline, uploader)
    client = TestClient(app)
    with patch.object(pipeline.learning, "refresh_style_profile", return_value=True):
        resp = client.post(
            f"/api/clips/{clip_ids[0]}/reject",
            json={"reason": "Đang AFK chỉnh mic, đừng cắt đoạn màn hình chờ"},
        )
        assert resp.status_code == 200
        assert "Đang AFK chỉnh mic" in resp.json()["reason"]

    assert pipeline.db.count_unpublished_clips() == 4
    rejected_clip = pipeline.db.get_clip(clip_ids[0])
    assert rejected_clip is not None
    assert rejected_clip["status"] == "rejected"
    assert rejected_clip["reject_reason"] == "Đang AFK chỉnh mic, đừng cắt đoạn màn hình chờ"

    # Verify Status endpoint reflects 4/5 not full
    st = client.get("/api/status").json()
    assert st["queue"]["unpublished_count"] == 4
    assert st["queue"]["max_unpublished"] == 5
    assert st["queue"]["is_full"] is False


def test_hybrid_teacher_student_distillation_and_reject_reason_injection(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _ssd, hdd, cfg = _make_isolated_env(
        tmp_path,
        monkeypatch,
        extra_cfg={
            "llm": {
                "mode": "hybrid_teacher",
                "cloud_provider": "gemini",
                "gemini_api_key": "fake-test-gemini-key",
                "gemini_model": "gemini-helium",
                "bootstrap_cloud_vods": 1,
                "distill_every_n_vods": 5,
            },
            "ollama": {"model": "qwen3:4b"},
        },
    )
    db = Database(cfg_mod.get_ssd_dir(cfg))
    src_id = db.upsert_source("local", "local::s1", "VOD Mau")
    db.create_clip(
        source_id=src_id,
        orientation="vertical",
        layout_used="blur_framed",
        title="Clip bi che",
        description="desc",
        hashtags=["#vtuber"],
        file_path=str(hdd / "rej.mp4"),
        status="rejected",
        reject_reason="Cắt cụt câu đùa cuối clip",
    )

    brain = HybridBrain(cfg, db=db)
    golden, anti = db.get_learning_examples()
    style = db.get_style_profile()
    cands = [{"candidate_id": 0, "start_sec": 10.0, "end_sec": 90.0, "transcript_lines": ["[12.0s - 20.0s] Pha xử lý cực hài"]}]

    cloud_sample_plan = {
        "vertical_clips": [
            {
                "start_sec": 12.0,
                "end_sec": 45.0,
                "score": 9.5,
                "title": "Pha Tấu Hài Đi Vào Lòng Đất",
                "hook_text": "Cú lừa thế kỷ!",
                "summary": "Khoảnh khắc cười ra nước mắt trên sóng live.",
                "hashtags": ["#vtubervn", "#shorts"],
                "reason": "Mở đầu cuốn ngay 2s đầu và trọn vẹn câu chuyện",
                "effect_cues": [{"at_sec": 20.0, "mood": "funny", "use_meme": True, "use_sfx": True}],
            }
        ],
        "horizontal_video": {"enabled": False, "title": "", "summary": "", "hashtags": [], "segments": []},
        "teacher_note": "Luôn chừa thêm 1.5 giây sau tiếng cười để không bị cắt cụt câu đùa.",
    }

    # VOD #1 (teacher_examples == 0 < bootstrap_cloud_vods=1) -> Cloud Teacher directs & stores lesson!
    with patch.object(brain.cloud, "chat_json", return_value=cloud_sample_plan) as mock_cloud:
        plan1 = brain.select_clips_for_vod(
            vod_title="Live Buoi 1",
            candidates_payload=cands,
            style_profile=style,
            golden_clips=golden,
            anti_clips=anti,
            create_vertical=True,
            max_vertical=2,
            v_min_sec=25,
            v_max_sec=55,
            create_horizontal=False,
            h_min_sec=240,
            h_max_sec=600,
        )
        assert mock_cloud.called
        sent_user_prompt = mock_cloud.call_args[0][1]
        # Reject reason MUST be injected into the prompt!
        assert "Cắt cụt câu đùa cuối clip" in sent_user_prompt
        assert plan1["vertical_clips"][0]["title"] == "Pha Tấu Hài Đi Vào Lòng Đất"

    assert db.count_teacher_examples() == 1

    # VOD #2 (teacher_examples == 1 >= bootstrap_cloud_vods=1) -> Local Ollama runs FREE with distilled Teacher lesson injected & think=False!
    captured_ollama_payload: dict[str, Any] = {}

    def _fake_ollama_post(url: str, json: dict[str, Any] | None = None, timeout: int = 30) -> Any:
        resp = MagicMock()
        resp.status_code = 200
        resp.raise_for_status = lambda: None
        if url.endswith("/api/chat") and json is not None:
            captured_ollama_payload.update(json)
            import json as _json

            resp.json.return_value = {"message": {"content": _json.dumps(cloud_sample_plan, ensure_ascii=False)}}
        else:
            resp.json.return_value = {}
        return resp

    with patch.object(brain.local, "ensure_running", return_value=True), patch("app.llm_brain.requests.post", side_effect=_fake_ollama_post):
        _plan2 = brain.select_clips_for_vod(
            vod_title="Live Buoi 2",
            candidates_payload=cands,
            style_profile=style,
            golden_clips=golden,
            anti_clips=anti,
            create_vertical=True,
            max_vertical=2,
            v_min_sec=25,
            v_max_sec=55,
            create_horizontal=False,
            h_min_sec=240,
            h_max_sec=600,
        )

    assert captured_ollama_payload["think"] is False
    local_prompt = captured_ollama_payload["messages"][1]["content"]
    assert "GIÁO ÁN & BÀI MẪU ĐẠO DIỄN AI CLOUD ĐÃ DẠY" in local_prompt
    assert "Luôn chừa thêm 1.5 giây sau tiếng cười" in local_prompt
    assert "Cắt cụt câu đùa cuối clip" in local_prompt


def test_1click_wizard_gemini_discord_and_pin_security(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _make_isolated_env(tmp_path, monkeypatch)
    pipeline = StudioPipeline()
    uploader = UploaderManager(pipeline.db)
    discord_mgr = MagicMock()
    discord_mgr.is_online.return_value = True
    app = create_app(pipeline, uploader, discord_manager=discord_mgr)
    client = TestClient(app)

    # 1. 1-Click Gemini Setup
    fake_interaction = MagicMock()
    fake_interaction.output_text = "OK"
    fake_genai_client = MagicMock()
    fake_genai_client.interactions.create.return_value = fake_interaction

    with patch("google.genai.Client", return_value=fake_genai_client):
        r_gem = client.post("/api/setup/gemini", json={"api_key": "AIzaSyFakeKey123456"})
        assert r_gem.status_code == 200
        assert r_gem.json()["ok"] is True

    saved_cfg = cfg_mod.load_config()
    assert saved_cfg["llm"]["gemini_api_key"] == "AIzaSyFakeKey123456"
    assert saved_cfg["llm"]["mode"] == "hybrid_teacher"

    # 2. 1-Click Discord Bot Token Inspection + Automatic Channel Creation (#duyet-video-ai & #video-mau-ai)
    def _fake_discord_get(url: str, headers: dict[str, str], timeout: int = 15) -> Any:
        m = MagicMock()
        m.status_code = 200
        m.raise_for_status = lambda: None
        if url.endswith("/users/@me"):
            m.json.return_value = {"id": "9988776655", "username": "MiuVTuberBot"}
        elif url.endswith("/oauth2/applications/@me"):
            m.json.return_value = {"id": "1122334455", "name": "MiuVTuberBot"}
        elif url.endswith("/users/@me/guilds"):
            m.json.return_value = [{"id": "555666777", "name": "Server Của Miu"}]
        elif url.endswith("/guilds/555666777/channels"):
            m.json.return_value = [{"id": "101", "name": "general", "type": 0}]
        return m

    created_channels: list[str] = []

    def _fake_discord_post(url: str, headers: dict[str, str], json: dict[str, Any], timeout: int = 15) -> Any:
        m = MagicMock()
        m.status_code = 201
        if url.endswith("/channels"):
            cname = json["name"]
            created_channels.append(cname)
            cid = "7001" if "duyet" in cname else "7002"
            m.json.return_value = {"id": cid, "name": cname, "type": 0}
        else:
            m.json.return_value = {"id": "msg1"}
        return m

    fake_token = "MTIzNDU2Nzg5MDEyMzQ1Njc4OQ.GhIjKl.MnOpQrStUvWxYz1234567890"
    with patch("app.setup_wizard.requests.get", side_effect=_fake_discord_get), patch(
        "app.setup_wizard.requests.post", side_effect=_fake_discord_post
    ):
        r_ins = client.post("/api/setup/discord-inspect", json={"bot_token": fake_token})
        assert r_ins.status_code == 200
        assert "client_id=1122334455" in r_ins.json()["invite_url"]
        assert r_ins.json()["bot_name"] == "MiuVTuberBot"

        r_prov = client.post("/api/setup/discord-provision", json={})
        assert r_prov.status_code == 200
        assert r_prov.json()["approval_channel_id"] == "7001"
        assert r_prov.json()["reference_channel_id"] == "7002"
        assert created_channels == ["duyet-video-ai", "video-mau-ai"]
        assert discord_mgr.start_or_reload.called

    # 3. Remote Asset Upload + Remote PIN Authentication
    r_up = client.post(
        "/api/assets/upload",
        data={"kind": "meme", "mood": "funny"},
        files={"file": ("cat_laugh_green.mp4", b"fake-mp4-bytes", "video/mp4")},
    )
    assert r_up.status_code == 200
    assert r_up.json()["assets"]["memes_total"] == 1

    client.post("/api/settings", json={"web_access_token": "2468"})
    # Unauthenticated request must now fail with 401
    assert client.get("/api/status").status_code == 401
    # Authenticated via header or query token succeeds
    assert client.get("/api/status", headers={"X-Studio-Token": "2468"}).status_code == 200
    assert client.get("/api/status?token=2468").status_code == 200


def test_media_dedup_chapters_ffmpeg_renders_and_discord_preview(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _ssd, hdd, cfg = _make_isolated_env(tmp_path, monkeypatch)

    # 1. Midpoint deduplication of overlapping 100s candidate windows
    cands = [_FakeCand(0.0, 100.0), _FakeCand(80.0, 180.0)]  # Overlap 80s..100s (midpoint = 90.0s)
    by_id = {
        0: {
            "segments": [
                {
                    "words": [
                        {"start": 75.0, "end": 75.5, "word": "Xin"},
                        {"start": 88.0, "end": 88.5, "word": "chào"},
                        {"start": 93.0, "end": 93.4, "word": "bạn"},
                    ]
                }
            ]
        },
        1: {
            "segments": [
                {
                    "words": [
                        {"start": 88.0, "end": 88.5, "word": "chào"},  # duplicate before midpoint!
                        {"start": 93.0, "end": 93.4, "word": "bạn"},   # after midpoint!
                        {"start": 110.0, "end": 110.5, "word": "nhé"},
                    ]
                }
            ]
        },
    }
    words = deduplicate_overlapping_words(cands, by_id)
    assert [w["word"] for w in words] == ["Xin", "chào", "bạn", "nhé"]

    # 2. Chapter timestamp offset when intro.mp4 (6s) is present
    chapters = build_chapter_lines(
        [
            {"start_sec": 10.0, "end_sec": 40.0, "chapter": "Pha mở màn"},
            {"start_sec": 100.0, "end_sec": 150.0, "chapter": "Cao trào"},
        ],
        intro_offset_sec=6.0,
    )
    assert chapters.splitlines() == [
        "00:00 Mở đầu",
        "00:06 Pha mở màn",
        "00:36 Cao trào",
    ]

    # 3. Real FFmpeg Vertical 9:16 + Single-Pass Horizontal 16:9 Compilation + Intro Offset + Discord Preview
    src_mp4 = _generate_sample_video(tmp_path / "sample_vod.mp4", duration_sec=8.0)
    intro_mp4 = _generate_sample_video(cfg_mod.get_assets_dir(cfg) / "intro_outro" / "intro.mp4", duration_sec=2.0)
    assert intro_mp4.exists()

    assets = AssetLibrary(cfg)
    editor = VideoEditor(cfg, assets)

    sample_words = [
        {"start": 0.5, "end": 1.2, "word": "Pha"},
        {"start": 1.2, "end": 2.0, "word": "highlight"},
        {"start": 2.0, "end": 2.8, "word": "cực"},
        {"start": 2.8, "end": 3.5, "word": "cháy"},
    ]
    ass_test = tmp_path / "test_subs.ass"
    generate_karaoke_ass(sample_words, ass_test, 1080, 1920, top_title="Cú lừa thế kỷ")
    assert "Cú lừa thế kỷ" in ass_test.read_text(encoding="utf-8-sig")

    vert_out, layout = editor.render_vertical_clip(
        video_path=src_mp4,
        start_sec=0.0,
        end_sec=4.0,
        words=sample_words,
        hook_text="Highlight tiếng Việt!",
        out_path=hdd / "clips" / "vertical" / "v_test.mp4",
    )
    assert vert_out.exists() and vert_out.stat().st_size > 1000
    assert layout == "blur_framed"

    horiz_out, intro_dur = editor.render_horizontal_compilation(
        video_path=src_mp4,
        segments=[{"start_sec": 0.0, "end_sec": 5.0, "chapter": "Đoạn 1", "effect_cues": []}],
        all_words=sample_words,
        out_path=hdd / "clips" / "horizontal" / "h_test.mp4",
    )
    assert horiz_out.exists() and horiz_out.stat().st_size > 1000
    assert 1.5 <= intro_dur <= 2.6

    # 4. Discord preview compressor writes to HDD temp (under threshold when forced max_mb=0.0001) and cleans cleanly
    temp_dir = hdd / "temp"
    preview_file, is_temp = make_discord_preview(horiz_out, temp_dir=temp_dir, max_mb=0.0001)
    assert preview_file is not None and is_temp is True
    assert preview_file.parent == temp_dir
    preview_file.unlink(missing_ok=True)
    assert not preview_file.exists()
