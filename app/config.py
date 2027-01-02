from __future__ import annotations

import copy
import ctypes
import os
import re
import shutil
from pathlib import Path
from typing import Any

import yaml

PROJECT_ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = PROJECT_ROOT / "config.yaml"
EXAMPLE_CONFIG_PATH = PROJECT_ROOT / "config.example.yaml"

_WIN_DRIVE_RE = re.compile(r"^([A-Za-z]):[\\/]")


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    result = copy.deepcopy(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(result.get(k), dict):
            result[k] = _deep_merge(result[k], v)
        else:
            result[k] = copy.deepcopy(v)
    return result


def ensure_config_exists() -> Path:
    if not CONFIG_PATH.exists() and EXAMPLE_CONFIG_PATH.exists():
        CONFIG_PATH.write_text(
            EXAMPLE_CONFIG_PATH.read_text(encoding="utf-8"),
            encoding="utf-8",
        )
    return CONFIG_PATH


def resolve_path(rel_or_abs: str | Path) -> Path:
    s = str(rel_or_abs or "").strip()
    m = _WIN_DRIVE_RE.match(s)
    if m and os.name != "nt":
        # Avoid creating literal 'D:' folders on Linux test hosts
        return (PROJECT_ROOT / "data").resolve()
    p = Path(s)
    return p if p.is_absolute() else (PROJECT_ROOT / p).resolve()


def resolve_media_path(raw_path: str | Path | None, fallback_rel: str) -> Path:
    """Resolve an HDD/media path (e.g. D:/VTuberAIStudio_Data) with automatic fallback
    to `PROJECT_ROOT / fallback_rel` when that drive is not mounted on the host.
    """
    s = str(raw_path or "").strip()
    if not s:
        return (PROJECT_ROOT / fallback_rel).resolve()

    m = _WIN_DRIVE_RE.match(s)
    if m:
        if os.name == "nt":
            drive_root = Path(f"{m.group(1).upper()}:\\")
            if drive_root.exists():
                return Path(s).resolve()
        return (PROJECT_ROOT / fallback_rel).resolve()

    p = Path(s)
    if p.is_absolute():
        anchor = Path(p.anchor) if p.anchor else Path("/")
        if anchor.exists():
            return p
        return (PROJECT_ROOT / fallback_rel).resolve()

    return (PROJECT_ROOT / p).resolve()


def get_ssd_dir(cfg: dict[str, Any]) -> Path:
    """Directory pinned on the 256GB SSD (C:) for SQLite WAL DB and AI model caches."""
    raw = cfg.get("general", {}).get("ssd_dir", "data_ssd")
    return resolve_media_path(raw, "data_ssd")


def get_data_dir(cfg: dict[str, Any]) -> Path:
    """Root directory pinned on the 1TB HDD (D:) holding the clean 3-drawer workspace."""
    raw = cfg.get("general", {}).get("data_dir", "data")
    return resolve_media_path(raw, "data")


def get_cache_dir(cfg: dict[str, Any]) -> Path:
    """Hidden technical cache directory (.system_cache) keeping D: root ultra-clean."""
    return get_data_dir(cfg) / ".system_cache"


def get_downloads_dir(cfg: dict[str, Any]) -> Path:
    return get_cache_dir(cfg) / "downloads"


def get_temp_dir(cfg: dict[str, Any]) -> Path:
    return get_cache_dir(cfg) / "temp"


def get_local_source_dir(cfg: dict[str, Any]) -> Path:
    raw = cfg.get("general", {}).get("local_source_dir", "data/1_NGUON_VIDEO")
    return resolve_media_path(raw, "data/1_NGUON_VIDEO")


def get_source_subfolders(cfg: dict[str, Any]) -> dict[str, Path]:
    base = get_local_source_dir(cfg)
    return {
        "livestream": base / "1_Livestream_Highlight",
        "story": base / "2_Ke_Chuyen_Story",
        "other": base / "3_Nguon_Khac",
    }


def get_assets_dir(cfg: dict[str, Any]) -> Path:
    raw = cfg.get("assets", {}).get("root_dir", "data/2_KHO_TAI_NGUYEN_DUNG_LAI")
    return resolve_media_path(raw, "data/2_KHO_TAI_NGUYEN_DUNG_LAI")


def get_output_clips_dir(cfg: dict[str, Any]) -> Path:
    return get_data_dir(cfg) / "3_VIDEO_XUAT_RA"


def get_vertical_clips_dir(cfg: dict[str, Any]) -> Path:
    return get_output_clips_dir(cfg) / "1_Shorts_Doc_9_16"


def get_horizontal_clips_dir(cfg: dict[str, Any]) -> Path:
    return get_output_clips_dir(cfg) / "2_Video_Ngang_16_9"


def load_config() -> dict[str, Any]:
    ensure_config_exists()
    base: dict[str, Any] = {}
    if EXAMPLE_CONFIG_PATH.exists():
        base = yaml.safe_load(EXAMPLE_CONFIG_PATH.read_text(encoding="utf-8")) or {}
    user_cfg: dict[str, Any] = {}
    if CONFIG_PATH.exists():
        user_cfg = yaml.safe_load(CONFIG_PATH.read_text(encoding="utf-8")) or {}
    cfg = _deep_merge(base, user_cfg)
    _ensure_runtime_dirs(cfg)
    return cfg


def save_config(cfg: dict[str, Any]) -> None:
    CONFIG_PATH.write_text(
        yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    _ensure_runtime_dirs(cfg)


def build_clip_description(
    title: str,
    summary: str,
    hashtags: list[str],
    cfg: dict[str, Any],
    chapters_text: str = "",
) -> str:
    """Build final description from bot-written title + title-based summary + user's custom links + hashtags."""
    ccfg = cfg.get("content", {})
    template = (
        ccfg.get("description_template")
        or "{title}\n\n{summary}\n\n{links}\n\n{hashtags}"
    )
    links = (ccfg.get("description_links") or "").strip()
    tags_str = " ".join(h.strip() for h in hashtags if h and h.strip())

    summary_block = (summary or "").strip()
    if chapters_text.strip():
        summary_block = f"{summary_block}\n\n📌 Mốc thời gian:\n{chapters_text.strip()}".strip()

    try:
        rendered = template.format(
            title=(title or "").strip(),
            summary=summary_block,
            links=links,
            hashtags=tags_str,
        )
    except Exception:
        rendered = "\n\n".join(p for p in [title.strip(), summary_block, links, tags_str] if p)

    lines = [ln.rstrip() for ln in rendered.splitlines()]
    cleaned: list[str] = []
    blank_streak = 0
    for ln in lines:
        if ln == "":
            blank_streak += 1
            if blank_streak <= 1:
                cleaned.append("")
        else:
            blank_streak = 0
            cleaned.append(ln)
    return "\n".join(cleaned).strip()


def _hide_dir_windows(path: Path) -> None:
    if os.name == "nt" and path.exists():
        try:
            ctypes.windll.kernel32.SetFileAttributesW(str(path), 0x02)
        except Exception:
            pass


def _ensure_runtime_dirs(cfg: dict[str, Any]) -> None:
    ssd_dir = get_ssd_dir(cfg)
    data_dir = get_data_dir(cfg)
    cache_dir = get_cache_dir(cfg)
    local_dir = get_local_source_dir(cfg)
    src_subs = get_source_subfolders(cfg)
    assets_dir = get_assets_dir(cfg)
    out_v = get_vertical_clips_dir(cfg)
    out_h = get_horizontal_clips_dir(cfg)

    for sub in [
        ssd_dir,
        ssd_dir / "models",
        ssd_dir / "models" / "whisper",
        data_dir,
        # Hidden technical cache keeping D: super clean
        cache_dir / "downloads",
        cache_dir / "temp",
        cache_dir / "logs",
        cache_dir / "models",
        # Drawer 1: Sources (Livestream vs Storytelling)
        local_dir,
        src_subs["livestream"],
        src_subs["story"],
        src_subs["other"],
        # Drawer 2: Reusable Assets (B-Roll, SFX, Memes, Intro/Outro/Logo)
        assets_dir / "1_Phan_Canh_BRoll" / "hai_huoc",
        assets_dir / "1_Phan_Canh_BRoll" / "kich_tinh",
        assets_dir / "1_Phan_Canh_BRoll" / "bat_ngo",
        assets_dir / "1_Phan_Canh_BRoll" / "chill_buon",
        assets_dir / "1_Phan_Canh_BRoll" / "chuyen_canh",
        assets_dir / "2_SFX_Am_Thanh" / "funny",
        assets_dir / "2_SFX_Am_Thanh" / "shock",
        assets_dir / "2_SFX_Am_Thanh" / "fail",
        assets_dir / "2_SFX_Am_Thanh" / "hype",
        assets_dir / "3_Meme_Hieu_Ung" / "funny",
        assets_dir / "3_Meme_Hieu_Ung" / "shock",
        assets_dir / "3_Meme_Hieu_Ung" / "fail",
        assets_dir / "3_Meme_Hieu_Ung" / "hype",
        assets_dir / "4_Intro_Outro_Logo",
        # Drawer 3: Rendered Outputs
        out_v,
        out_h,
        PROJECT_ROOT / "credentials",
    ]:
        sub.mkdir(parents=True, exist_ok=True)

    _hide_dir_windows(cache_dir)

    # Seamless v1.1 -> v1.3 migration: preserve existing studio.db & cascade XML onto SSD
    target_db = ssd_dir / "studio.db"
    if not target_db.exists():
        for legacy_db in (data_dir / "studio.db", PROJECT_ROOT / "data" / "studio.db"):
            if legacy_db.exists() and legacy_db.resolve() != target_db.resolve():
                try:
                    shutil.copy2(legacy_db, target_db)
                    break
                except OSError:
                    pass

    target_xml = ssd_dir / "models" / "lbpcascade_animeface.xml"
    if not target_xml.exists():
        for legacy_xml in (
            data_dir / "models" / "lbpcascade_animeface.xml",
            cache_dir / "models" / "lbpcascade_animeface.xml",
            PROJECT_ROOT / "data" / "models" / "lbpcascade_animeface.xml",
        ):
            if legacy_xml.exists() and legacy_xml.resolve() != target_xml.resolve():
                try:
                    shutil.copy2(legacy_xml, target_xml)
                    break
                except OSError:
                    pass
