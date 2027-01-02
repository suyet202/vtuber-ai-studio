from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

HYPE_CHAT_PATTERN = re.compile(
    r"(kkk+|haha+|hihi+|lmao|lmfao|wtf|omg|clm|vl|vc|ảo|cháy|đỉnh|cười|xỉu|trời ơi|ối|\?\?\+|!!!+|w{3,}|😂|🤣|🔥|💀|😱)",
    re.IGNORECASE,
)


@dataclass
class CandidateWindow:
    start_sec: float
    end_sec: float
    score: float
    audio_score: float
    chat_score: float
    chat_samples: list[str]


def compute_audio_energy_per_second(video_path: str | Path, duration_sec: float) -> np.ndarray:
    """Extract 8kHz mono PCM via FFmpeg and compute 1-second RMS energy curve (CPU-only, ~0 VRAM)."""
    cmd = [
        "ffmpeg",
        "-v",
        "error",
        "-i",
        str(video_path),
        "-ac",
        "1",
        "-ar",
        "8000",
        "-f",
        "s16le",
        "pipe:1",
    ]
    proc = subprocess.run(cmd, capture_output=True, timeout=1800)
    if proc.returncode != 0 or not proc.stdout:
        n = max(1, int(duration_sec))
        return np.zeros(n, dtype=np.float32)

    samples = np.frombuffer(proc.stdout, dtype=np.int16).astype(np.float32) / 32768.0
    sr = 8000
    num_secs = max(1, len(samples) // sr)
    trimmed = samples[: num_secs * sr].reshape(num_secs, sr)
    rms = np.sqrt(np.mean(trimmed ** 2, axis=1) + 1e-12)

    # Normalize with robust z-score (median/MAD) so loud reactions stand out
    med = float(np.median(rms))
    mad = float(np.median(np.abs(rms - med))) + 1e-6
    z = (rms - med) / (1.4826 * mad)
    return np.clip(z, 0.0, 10.0)


def parse_youtube_live_chat(chat_path: str | Path, num_secs: int) -> tuple[np.ndarray, dict[int, list[str]]]:
    """Parse yt-dlp *.live_chat.json (NDJSON) into per-second hype scores & sample messages."""
    scores = np.zeros(max(1, num_secs), dtype=np.float32)
    samples_by_bucket: dict[int, list[str]] = {}
    p = Path(chat_path)
    if not p.exists():
        return scores, samples_by_bucket

    try:
        with p.open("r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                try:
                    item = json.loads(line)
                except json.JSONDecodeError:
                    continue

                action_root = item.get("replayChatItemAction") or {}
                offset_ms = int(action_root.get("videoOffsetTimeMsec") or -1)
                if offset_ms < 0:
                    continue
                sec = offset_ms // 1000
                if sec >= len(scores):
                    continue

                for action in action_root.get("actions", []):
                    add_item = (action.get("addChatItemAction") or {}).get("item") or {}
                    text_renderer = add_item.get("liveChatTextMessageRenderer")
                    paid_renderer = add_item.get("liveChatPaidMessageRenderer")
                    renderer = text_renderer or paid_renderer
                    if not renderer:
                        continue

                    runs = (renderer.get("message") or {}).get("runs") or []
                    msg_text = "".join(r.get("text", "") for r in runs).strip()

                    weight = 1.0
                    if paid_renderer:
                        weight = 4.0  # Super Chat is a strong highlight signal!
                    elif msg_text and HYPE_CHAT_PATTERN.search(msg_text):
                        weight = 2.0

                    scores[sec] += weight
                    if msg_text:
                        bucket = sec // 15
                        bucket_list = samples_by_bucket.setdefault(bucket, [])
                        if len(bucket_list) < 6:
                            bucket_list.append(msg_text[:80])
    except Exception:
        pass

    if np.max(scores) > 0:
        # Smooth over 5-second rolling window and normalize to 0..10
        kernel = np.ones(5, dtype=np.float32) / 5.0
        smoothed = np.convolve(scores, kernel, mode="same")
        med = float(np.median(smoothed))
        p95 = float(np.percentile(smoothed, 95)) + 1e-6
        scores = np.clip((smoothed - med) / max(0.5, p95 - med) * 5.0, 0.0, 10.0)

    return scores, samples_by_bucket


def detect_candidate_windows(
    video_path: str | Path,
    duration_sec: float,
    chat_path: str | Path | None = None,
    window_sec: int = 90,
    max_candidates: int = 12,
    content_mode: str = "livestream",
) -> list[CandidateWindow]:
    """Identify the best candidate windows across a VOD:
    - `livestream`: high-energy audio + live chat peaks.
    - `story`: chronological narrative windows preserving full storytelling arc (never skips 0:00 intro).
    """
    audio_curve = compute_audio_energy_per_second(video_path, duration_sec)
    total_secs = len(audio_curve)
    if duration_sec <= 0:
        duration_sec = float(total_secs)

    # Storytelling mode: preserve chronological narrative flow with generous overlap
    if content_mode == "story":
        story_win = max(window_sec, 120)
        windows: list[CandidateWindow] = []
        if total_secs <= story_win * max_candidates:
            step = max(75, story_win - 20)
            for start in range(0, total_secs, step):
                end = min(total_secs, start + story_win)
                if start > 0 and (end - start) < 15:
                    continue
                seg = audio_curve[start:end]
                # Reward steady speaking activity rather than brief screams
                speech_density = float(np.mean(seg > 0.15) * 6.0 + np.mean(seg)) if len(seg) else 0.0
                windows.append(CandidateWindow(float(start), float(end), round(speech_density, 3), round(speech_density, 3), 0.0, []))
            return windows[:max_candidates]

        # Long storytelling video: evenly sample key chronological chapters biased toward active speech
        step = max(story_win, total_secs // max_candidates)
        for start in range(0, total_secs, step):
            end = min(total_secs, start + story_win)
            if end - start < 20:
                continue
            seg = audio_curve[start:end]
            speech_density = float(np.mean(seg > 0.15) * 6.0 + np.mean(seg))
            windows.append(CandidateWindow(float(start), float(end), round(speech_density, 3), round(speech_density, 3), 0.0, []))
        return windows[:max_candidates]

    # Short videos (< 20 min): cover the whole video in overlapping windows
    if total_secs <= 1200:
        windows = []
        step = max(60, window_sec - 15)
        for start in range(0, total_secs, step):
            end = min(total_secs, start + window_sec)
            if end - start < 20:
                continue
            a_sc = float(np.mean(audio_curve[start:end]) + 0.5 * np.max(audio_curve[start:end]))
            windows.append(CandidateWindow(float(start), float(end), a_sc, a_sc, 0.0, []))
        return windows[:max_candidates]

    chat_curve = np.zeros(total_secs, dtype=np.float32)
    chat_samples_map: dict[int, list[str]] = {}
    has_chat = False
    if chat_path and Path(chat_path).exists():
        chat_curve, chat_samples_map = parse_youtube_live_chat(chat_path, total_secs)
        has_chat = bool(np.max(chat_curve) > 0)

    # Combine audio peak + chat hype (chat gets higher weight when available for VTubers!)
    if has_chat:
        combined = 0.45 * audio_curve + 0.55 * chat_curve
    else:
        combined = audio_curve

    # Smooth combined signal over 20s window to find sustained hype moments
    k = min(20, max(1, total_secs // 10))
    smooth = np.convolve(combined, np.ones(k, dtype=np.float32) / k, mode="same")

    # Skip first 60s (often "Starting Soon" screen) and last 30s (ending screen) if VOD > 20m
    search_start = 60 if total_secs > 1200 else 0
    search_end = total_secs - 30 if total_secs > 1200 else total_secs

    picked: list[CandidateWindow] = []
    min_gap = window_sec * 0.75
    work = smooth.copy()
    work[:search_start] = -1.0
    work[search_end:] = -1.0

    for _ in range(max_candidates):
        peak_sec = int(np.argmax(work))
        peak_val = float(work[peak_sec])
        if peak_val <= 0:
            break

        # Center window slightly before peak (25s lead-in for setup/context, 65s reaction/payoff)
        w_start = max(0, peak_sec - int(window_sec * 0.35))
        w_end = min(total_secs, w_start + window_sec)
        w_start = max(0, w_end - window_sec)

        a_sc = float(np.max(audio_curve[w_start:w_end]))
        c_sc = float(np.max(chat_curve[w_start:w_end])) if has_chat else 0.0

        samples: list[str] = []
        for b in range(w_start // 15, (w_end // 15) + 1):
            samples.extend(chat_samples_map.get(b, [])[:2])
        samples = samples[:8]

        picked.append(
            CandidateWindow(
                start_sec=float(w_start),
                end_sec=float(w_end),
                score=round(peak_val, 3),
                audio_score=round(a_sc, 3),
                chat_score=round(c_sc, 3),
                chat_samples=samples,
            )
        )

        # Suppress neighborhood to avoid overlapping duplicates
        sup_start = max(0, int(peak_sec - min_gap))
        sup_end = min(total_secs, int(peak_sec + min_gap))
        work[sup_start:sup_end] = -1.0

    picked.sort(key=lambda w: w.start_sec)
    return picked
