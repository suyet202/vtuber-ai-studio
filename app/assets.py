from __future__ import annotations

import random
import re
from pathlib import Path
from typing import Any

from app.config import get_assets_dir

MEME_VIDEO_EXTS = {".mp4", ".mov", ".webm", ".mkv", ".gif"}
SFX_AUDIO_EXTS = {".mp3", ".wav", ".ogg", ".m4a", ".flac"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}
MOOD_FOLDERS = ("funny", "shock", "fail", "hype")


class AssetLibrary:
    """Manages local Meme clips, Sound FX, Watermark overlays, and Intro/Outro videos."""

    def __init__(self, cfg: dict[str, Any]) -> None:
        assets_root = get_assets_dir(cfg)
        self.root = assets_root
        self.memes_dir = assets_root / "memes"
        self.sfx_dir = assets_root / "sfx"
        self.overlays_dir = assets_root / "overlays"
        self.intro_outro_dir = assets_root / "intro_outro"
        self.ensure_folders()

    def ensure_folders(self) -> None:
        for base in (self.memes_dir, self.sfx_dir):
            base.mkdir(parents=True, exist_ok=True)
            for mood in MOOD_FOLDERS:
                (base / mood).mkdir(parents=True, exist_ok=True)
        self.overlays_dir.mkdir(parents=True, exist_ok=True)
        self.intro_outro_dir.mkdir(parents=True, exist_ok=True)

    def save_uploaded_asset(
        self,
        asset_kind: str,
        mood: str,
        original_filename: str,
        content: bytes,
    ) -> Path:
        """Allow uploading Meme / SFX / Logo / Intro / Outro directly via Web Dashboard
        (especially helpful when the spare PC is in another location/network).
        """
        safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(original_filename).name).strip("_")
        if not safe_name:
            raise ValueError("Tên file không hợp lệ.")
        ext = Path(safe_name).suffix.lower()
        kind = (asset_kind or "meme").lower()
        mood_clean = (mood or "funny").lower()

        if kind == "meme":
            if ext not in MEME_VIDEO_EXTS:
                raise ValueError(f"Định dạng Meme chưa hỗ trợ ({ext}). Hãy chọn file: {', '.join(sorted(MEME_VIDEO_EXTS))}")
            dest_dir = self.memes_dir / mood_clean if mood_clean in MOOD_FOLDERS else self.memes_dir
            dest = dest_dir / safe_name
        elif kind == "sfx":
            if ext not in SFX_AUDIO_EXTS:
                raise ValueError(f"Định dạng Sound FX chưa hỗ trợ ({ext}). Hãy chọn file: {', '.join(sorted(SFX_AUDIO_EXTS))}")
            dest_dir = self.sfx_dir / mood_clean if mood_clean in MOOD_FOLDERS else self.sfx_dir
            dest = dest_dir / safe_name
        elif kind == "logo":
            if ext not in IMAGE_EXTS:
                raise ValueError("Logo cần là ảnh PNG / WEBP / JPG.")
            dest = self.overlays_dir / ("logo.webp" if ext == ".webp" else "logo.png")
        elif kind in ("intro", "outro"):
            if ext not in {".mp4", ".mov", ".mkv", ".webm"}:
                raise ValueError("Intro / Outro cần là video (.mp4, .mov, .mkv, .webm).")
            dest = self.intro_outro_dir / f"{kind}{ext}"
        else:
            raise ValueError(f"Loại tài nguyên không hợp lệ: {asset_kind}")

        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(content)
        return dest

    def _scan_categorized(self, base_dir: Path, valid_exts: set[str]) -> dict[str, list[Path]]:
        result: dict[str, list[Path]] = {m: [] for m in MOOD_FOLDERS}
        result["general"] = []
        if not base_dir.exists():
            return result

        for p in sorted(base_dir.iterdir()):
            if p.is_file() and p.suffix.lower() in valid_exts:
                result["general"].append(p)

        for mood in MOOD_FOLDERS:
            sub = base_dir / mood
            if sub.exists():
                for p in sorted(sub.rglob("*")):
                    if p.is_file() and p.suffix.lower() in valid_exts:
                        result[mood].append(p)
        return result

    def list_memes(self) -> dict[str, list[Path]]:
        return self._scan_categorized(self.memes_dir, MEME_VIDEO_EXTS)

    def list_sfx(self) -> dict[str, list[Path]]:
        return self._scan_categorized(self.sfx_dir, SFX_AUDIO_EXTS)

    def get_logo_path(self) -> Path | None:
        if not self.overlays_dir.exists():
            return None
        for name in ("logo.png", "watermark.png", "logo.webp"):
            p = self.overlays_dir / name
            if p.exists():
                return p
        return None

    def get_intro_path(self) -> Path | None:
        if not self.intro_outro_dir.exists():
            return None
        for ext in (".mp4", ".mov", ".mkv", ".webm"):
            p = self.intro_outro_dir / f"intro{ext}"
            if p.exists():
                return p
        return None

    def get_outro_path(self) -> Path | None:
        if not self.intro_outro_dir.exists():
            return None
        for ext in (".mp4", ".mov", ".mkv", ".webm"):
            p = self.intro_outro_dir / f"outro{ext}"
            if p.exists():
                return p
        return None

    def pick_meme(self, mood: str = "funny", exclude: set[Path] | None = None) -> Path | None:
        memes = self.list_memes()
        mood = (mood or "funny").lower()
        pool = list(memes.get(mood) or [])
        if not pool:
            pool = list(memes.get("general") or [])
        if not pool:
            for m in MOOD_FOLDERS:
                pool.extend(memes.get(m) or [])
        if exclude:
            filtered = [p for p in pool if p not in exclude]
            if filtered:
                pool = filtered
        return random.choice(pool) if pool else None

    def pick_sfx(self, mood: str = "funny", exclude: set[Path] | None = None) -> Path | None:
        sfx = self.list_sfx()
        mood = (mood or "funny").lower()
        pool = list(sfx.get(mood) or [])
        if not pool:
            pool = list(sfx.get("general") or [])
        if not pool:
            for m in MOOD_FOLDERS:
                pool.extend(sfx.get(m) or [])
        if exclude:
            filtered = [p for p in pool if p not in exclude]
            if filtered:
                pool = filtered
        return random.choice(pool) if pool else None

    def is_green_screen_meme(self, path: Path) -> bool:
        name = path.stem.lower()
        return any(tag in name for tag in ("green", "chroma", "greenscreen", "gs_", "_gs"))

    def summary(self) -> dict[str, Any]:
        memes = self.list_memes()
        sfx = self.list_sfx()
        return {
            "root_dir": str(self.root.resolve()),
            "memes_total": sum(len(v) for v in memes.values()),
            "memes_by_mood": {k: [p.name for p in v] for k, v in memes.items()},
            "sfx_total": sum(len(v) for v in sfx.values()),
            "sfx_by_mood": {k: [p.name for p in v] for k, v in sfx.items()},
            "logo": self.get_logo_path().name if self.get_logo_path() else None,
            "intro": self.get_intro_path().name if self.get_intro_path() else None,
            "outro": self.get_outro_path().name if self.get_outro_path() else None,
        }
