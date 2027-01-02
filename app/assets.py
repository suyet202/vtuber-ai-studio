from __future__ import annotations

import random
import re
from pathlib import Path
from typing import Any

from app.config import get_assets_dir

MEME_VIDEO_EXTS = {".mp4", ".mov", ".webm", ".mkv", ".gif"}
BROLL_VIDEO_EXTS = {".mp4", ".mov", ".webm", ".mkv"}
SFX_AUDIO_EXTS = {".mp3", ".wav", ".ogg", ".m4a", ".flac"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}

MOOD_FOLDERS = ("funny", "shock", "fail", "hype")
BROLL_CATEGORIES = ("hai_huoc", "kich_tinh", "bat_ngo", "chill_buon", "chuyen_canh")

MOOD_TO_BROLL_MAP = {
    "funny": "hai_huoc",
    "hai_huoc": "hai_huoc",
    "hype": "kich_tinh",
    "kich_tinh": "kich_tinh",
    "shock": "bat_ngo",
    "bat_ngo": "bat_ngo",
    "fail": "chill_buon",
    "sad": "chill_buon",
    "chill": "chill_buon",
    "chill_buon": "chill_buon",
    "story": "chuyen_canh",
    "transition": "chuyen_canh",
    "chuyen_canh": "chuyen_canh",
}


class AssetLibrary:
    """Manages the clean reusable library (Ngăn 2: 2_KHO_TAI_NGUYEN_DUNG_LAI):
    - 1_Phan_Canh_BRoll (reusable cutaway/transition scenes for storytelling & highlights)
    - 2_SFX_Am_Thanh (categorized sound effects)
    - 3_Meme_Hieu_Ung (normal & green-screen chroma-key memes)
    - 4_Intro_Outro_Logo (watermark logo, intro, outro)
    Also reads legacy v1.2 folders (`memes`, `sfx`, `overlays`, `intro_outro`) transparently!
    """

    def __init__(self, cfg: dict[str, Any]) -> None:
        assets_root = get_assets_dir(cfg)
        self.root = assets_root
        self.broll_dir = assets_root / "1_Phan_Canh_BRoll"
        self.sfx_dir = assets_root / "2_SFX_Am_Thanh"
        self.memes_dir = assets_root / "3_Meme_Hieu_Ung"
        self.branding_dir = assets_root / "4_Intro_Outro_Logo"

        # Legacy v1.2 paths (read-only backward compatibility if user already placed files there)
        self._legacy_memes_dir = assets_root / "memes"
        self._legacy_sfx_dir = assets_root / "sfx"
        self._legacy_overlays_dir = assets_root / "overlays"
        self._legacy_intro_outro_dir = assets_root / "intro_outro"
        self.ensure_folders()

    def ensure_folders(self) -> None:
        self.broll_dir.mkdir(parents=True, exist_ok=True)
        for cat in BROLL_CATEGORIES:
            (self.broll_dir / cat).mkdir(parents=True, exist_ok=True)

        for base in (self.sfx_dir, self.memes_dir):
            base.mkdir(parents=True, exist_ok=True)
            for mood in MOOD_FOLDERS:
                (base / mood).mkdir(parents=True, exist_ok=True)
        self.branding_dir.mkdir(parents=True, exist_ok=True)

    def save_uploaded_asset(
        self,
        asset_kind: str,
        mood: str,
        original_filename: str,
        content: bytes,
    ) -> Path:
        """Upload B-Roll scenes, SFX, Memes, Logo, Intro/Outro directly via Web Dashboard."""
        safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(original_filename).name).strip("_")
        if not safe_name:
            raise ValueError("Tên file không hợp lệ.")
        ext = Path(safe_name).suffix.lower()
        kind = (asset_kind or "meme").lower()
        mood_clean = (mood or "funny").lower()

        if kind == "broll":
            if ext not in BROLL_VIDEO_EXTS:
                raise ValueError(
                    f"Phân cảnh B-Roll dùng lại cần là video ({', '.join(sorted(BROLL_VIDEO_EXTS))})."
                )
            cat = MOOD_TO_BROLL_MAP.get(mood_clean, "chuyen_canh")
            dest = self.broll_dir / cat / safe_name
        elif kind == "meme":
            if ext not in MEME_VIDEO_EXTS:
                raise ValueError(
                    f"Định dạng Meme chưa hỗ trợ ({ext}). Hãy chọn file: {', '.join(sorted(MEME_VIDEO_EXTS))}"
                )
            dest_dir = self.memes_dir / mood_clean if mood_clean in MOOD_FOLDERS else self.memes_dir
            dest = dest_dir / safe_name
        elif kind == "sfx":
            if ext not in SFX_AUDIO_EXTS:
                raise ValueError(
                    f"Định dạng Sound FX chưa hỗ trợ ({ext}). Hãy chọn file: {', '.join(sorted(SFX_AUDIO_EXTS))}"
                )
            dest_dir = self.sfx_dir / mood_clean if mood_clean in MOOD_FOLDERS else self.sfx_dir
            dest = dest_dir / safe_name
        elif kind == "logo":
            if ext not in IMAGE_EXTS:
                raise ValueError("Logo cần là ảnh PNG / WEBP / JPG.")
            dest = self.branding_dir / ("logo.webp" if ext == ".webp" else "logo.png")
        elif kind in ("intro", "outro"):
            if ext not in {".mp4", ".mov", ".mkv", ".webm"}:
                raise ValueError("Intro / Outro cần là video (.mp4, .mov, .mkv, .webm).")
            dest = self.branding_dir / f"{kind}{ext}"
        else:
            raise ValueError(f"Loại tài nguyên không hợp lệ: {asset_kind}")

        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(content)
        return dest

    def resolve_asset_file(self, asset_kind: str, category: str, filename: str) -> Path | None:
        """Safely locate an existing asset file inside the library for preview or deletion."""
        safe_name = Path(filename).name
        if not safe_name or safe_name != filename or ".." in filename:
            return None
        kind = (asset_kind or "").lower()
        cat = (category or "").lower()

        search_bases: list[Path] = []
        if kind == "broll":
            search_bases = [self.broll_dir / cat, self.broll_dir]
        elif kind == "sfx":
            search_bases = [self.sfx_dir / cat, self.sfx_dir, self._legacy_sfx_dir / cat, self._legacy_sfx_dir]
        elif kind == "meme":
            search_bases = [self.memes_dir / cat, self.memes_dir, self._legacy_memes_dir / cat, self._legacy_memes_dir]
        elif kind in ("logo", "intro", "outro"):
            search_bases = [self.branding_dir, self._legacy_overlays_dir, self._legacy_intro_outro_dir]

        root_resolved = self.root.resolve()
        for base in search_bases:
            cand = (base / safe_name).resolve()
            if cand.exists() and cand.is_file() and str(cand).startswith(str(root_resolved)):
                return cand
        return None

    def delete_asset(self, asset_kind: str, category: str, filename: str) -> bool:
        target = self.resolve_asset_file(asset_kind, category, filename)
        if target and target.exists():
            target.unlink(missing_ok=True)
            return True
        return False

    def _scan_categorized(
        self,
        base_dirs: list[Path],
        categories: tuple[str, ...],
        valid_exts: set[str],
    ) -> dict[str, list[Path]]:
        result: dict[str, list[Path]] = {c: [] for c in categories}
        result["general"] = []
        seen: set[Path] = set()

        for base_dir in base_dirs:
            if not base_dir.exists():
                continue
            for p in sorted(base_dir.iterdir()):
                if p.is_file() and p.suffix.lower() in valid_exts:
                    rp = p.resolve()
                    if rp not in seen:
                        seen.add(rp)
                        result["general"].append(p)

            for cat in categories:
                sub = base_dir / cat
                if sub.exists():
                    for p in sorted(sub.rglob("*")):
                        if p.is_file() and p.suffix.lower() in valid_exts:
                            rp = p.resolve()
                            if rp not in seen:
                                seen.add(rp)
                                result[cat].append(p)
        return result

    def list_broll(self) -> dict[str, list[Path]]:
        return self._scan_categorized([self.broll_dir], BROLL_CATEGORIES, BROLL_VIDEO_EXTS)

    def list_memes(self) -> dict[str, list[Path]]:
        return self._scan_categorized([self.memes_dir, self._legacy_memes_dir], MOOD_FOLDERS, MEME_VIDEO_EXTS)

    def list_sfx(self) -> dict[str, list[Path]]:
        return self._scan_categorized([self.sfx_dir, self._legacy_sfx_dir], MOOD_FOLDERS, SFX_AUDIO_EXTS)

    def get_logo_path(self) -> Path | None:
        for folder in (self.branding_dir, self._legacy_overlays_dir):
            if not folder.exists():
                continue
            for name in ("logo.png", "watermark.png", "logo.webp"):
                p = folder / name
                if p.exists():
                    return p
        return None

    def get_intro_path(self) -> Path | None:
        for folder in (self.branding_dir, self._legacy_intro_outro_dir):
            if not folder.exists():
                continue
            for ext in (".mp4", ".mov", ".mkv", ".webm"):
                p = folder / f"intro{ext}"
                if p.exists():
                    return p
        return None

    def get_outro_path(self) -> Path | None:
        for folder in (self.branding_dir, self._legacy_intro_outro_dir):
            if not folder.exists():
                continue
            for ext in (".mp4", ".mov", ".mkv", ".webm"):
                p = folder / f"outro{ext}"
                if p.exists():
                    return p
        return None

    def pick_broll(self, mood: str = "chuyen_canh", exclude: set[Path] | None = None) -> Path | None:
        broll = self.list_broll()
        cat = MOOD_TO_BROLL_MAP.get((mood or "chuyen_canh").lower(), "chuyen_canh")
        pool = list(broll.get(cat) or [])
        if not pool:
            pool = list(broll.get("chuyen_canh") or []) + list(broll.get("general") or [])
        if not pool:
            for c in BROLL_CATEGORIES:
                pool.extend(broll.get(c) or [])
        if exclude:
            filtered = [p for p in pool if p not in exclude]
            if filtered:
                pool = filtered
        return random.choice(pool) if pool else None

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
        broll = self.list_broll()
        memes = self.list_memes()
        sfx = self.list_sfx()
        return {
            "root_dir": str(self.root.resolve()),
            "broll_total": sum(len(v) for v in broll.values()),
            "broll_by_category": {k: [p.name for p in v] for k, v in broll.items()},
            "memes_total": sum(len(v) for v in memes.values()),
            "memes_by_mood": {k: [p.name for p in v] for k, v in memes.items()},
            "sfx_total": sum(len(v) for v in sfx.values()),
            "sfx_by_mood": {k: [p.name for p in v] for k, v in sfx.items()},
            "logo": self.get_logo_path().name if self.get_logo_path() else None,
            "intro": self.get_intro_path().name if self.get_intro_path() else None,
            "outro": self.get_outro_path().name if self.get_outro_path() else None,
        }
