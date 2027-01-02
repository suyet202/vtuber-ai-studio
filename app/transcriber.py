from __future__ import annotations

import gc
import json
import os
import site
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable

from app.config import get_data_dir, get_ssd_dir, get_temp_dir

_DETECTED_GPU_NAME: str | None = None
_DLLS_REGISTERED = False


def _register_windows_cuda_dlls() -> list[str]:
    """Register pip-installed CUDA 12 (`cublas64_12.dll`) and cuDNN 9 (`cudnn_ops64_9.dll`)
    directories on Windows so CTranslate2 / Faster-Whisper runs on GTX 1660 without needing
    a 5.2 GB PyTorch wheel or manual system CUDA Toolkit installation.
    """
    global _DLLS_REGISTERED
    added: list[str] = []
    if os.name != "nt":
        return added

    candidate_roots: list[Path] = []
    try:
        for sp in site.getsitepackages():
            candidate_roots.append(Path(sp))
    except Exception:
        pass
    venv_sp = Path(sys.executable).resolve().parent.parent / "Lib" / "site-packages"
    if venv_sp not in candidate_roots:
        candidate_roots.append(venv_sp)

    dll_dirs: list[Path] = []
    for root in candidate_roots:
        nvidia_root = root / "nvidia"
        if nvidia_root.exists():
            for bin_dir in nvidia_root.glob("*/bin"):
                if bin_dir.is_dir():
                    dll_dirs.append(bin_dir)
        torch_lib = root / "torch" / "lib"
        if torch_lib.is_dir():
            dll_dirs.append(torch_lib)

    cur_path = os.environ.get("PATH", "")
    for d in dll_dirs:
        d_str = str(d.resolve())
        if d_str not in cur_path:
            cur_path = f"{d_str};{cur_path}"
        if not _DLLS_REGISTERED and hasattr(os, "add_dll_directory"):
            try:
                os.add_dll_directory(d_str)
                added.append(d_str)
            except OSError:
                pass
    os.environ["PATH"] = cur_path
    _DLLS_REGISTERED = True
    return added


def _detect_gpu_name() -> str:
    global _DETECTED_GPU_NAME
    if _DETECTED_GPU_NAME is not None:
        return _DETECTED_GPU_NAME
    try:
        res = subprocess.run(
            ["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        _DETECTED_GPU_NAME = (res.stdout or "").strip() if res.returncode == 0 else ""
    except Exception:
        _DETECTED_GPU_NAME = ""
    return _DETECTED_GPU_NAME


def _normalize_compute_type(compute_type: str, use_cuda: bool) -> str:
    """Protect GTX 16xx (Turing TU116/TU117 without Tensor Cores) against CTranslate2
    `int8_float16` / `float16` NaN / '!!!' transcript corruption by enforcing `int8_float32`.
    """
    if not use_cuda:
        return "int8"
    ctype = (compute_type or "int8_float32").strip().lower()
    gpu_name = _detect_gpu_name().lower()
    is_gtx_16_series = any(tag in gpu_name for tag in ("gtx 1660", "gtx 1650", "gtx 1630"))
    if ctype in ("int8_float16", "float16") and (is_gtx_16_series or not gpu_name):
        return "int8_float32"
    return ctype


def extract_audio_segment(
    video_path: str | Path,
    start_sec: float,
    end_sec: float,
    out_wav: str | Path,
) -> Path:
    out_wav = Path(out_wav)
    duration = max(1.0, end_sec - start_sec)
    cmd = [
        "ffmpeg",
        "-y",
        "-v",
        "error",
        "-ss",
        f"{start_sec:.2f}",
        "-t",
        f"{duration:.2f}",
        "-i",
        str(video_path),
        "-vn",
        "-ac",
        "1",
        "-ar",
        "16000",
        "-c:a",
        "pcm_s16le",
        str(out_wav),
    ]
    subprocess.run(cmd, check=True, capture_output=True, timeout=300)
    return out_wav


def _run_tasks_with_model(
    model: Any,
    tasks: list[dict[str, Any]],
    language: str,
    initial_prompt: str | None = None,
) -> list[dict[str, Any]]:
    results: list[dict[str, Any]] = []
    prompt_arg = (initial_prompt or "").strip() or None
    for task in tasks:
        audio_path = task["audio_path"]
        offset = float(task.get("offset_sec", 0.0))
        segments_iter, _info = model.transcribe(
            audio_path,
            language=language or None,
            initial_prompt=prompt_arg,
            vad_filter=True,
            vad_parameters={"min_silence_duration_ms": 500},
            word_timestamps=True,
            beam_size=5,
        )
        segs = []
        for seg in segments_iter:
            words = []
            for w in seg.words or []:
                words.append(
                    {
                        "start": round(float(w.start) + offset, 3),
                        "end": round(float(w.end) + offset, 3),
                        "word": w.word.strip(),
                    }
                )
            text = seg.text.strip()
            if text:
                segs.append(
                    {
                        "start": round(float(seg.start) + offset, 3),
                        "end": round(float(seg.end) + offset, 3),
                        "text": text,
                        "words": words,
                    }
                )
        results.append(
            {
                "id": task["id"],
                "offset_sec": offset,
                "segments": segs,
                "full_text": " ".join(s["text"] for s in segs),
            }
        )
    return results


def _transcribe_batch_in_process(
    tasks: list[dict[str, Any]],
    model_size: str,
    compute_type: str,
    language: str,
    use_cuda: bool,
    download_root: str | None = None,
    initial_prompt: str | None = None,
) -> dict[str, Any]:
    _register_windows_cuda_dlls()
    from faster_whisper import WhisperModel

    device = "cuda" if use_cuda else "cpu"
    ctype = _normalize_compute_type(compute_type, use_cuda)
    warning_msg = ""
    model = None

    try:
        if device == "cuda":
            try:
                model = WhisperModel(
                    model_size,
                    device="cuda",
                    compute_type=ctype,
                    download_root=download_root,
                )
                results = _run_tasks_with_model(model, tasks, language, initial_prompt)
                return {
                    "results": results,
                    "device_used": "cuda",
                    "compute_type_used": ctype,
                    "warning": "",
                }
            except Exception as cuda_err:
                warning_msg = (
                    f"Faster-Whisper chưa nạp được CUDA trên GPU ({cuda_err}) — "
                    f"đã tạm chuyển sang CPU int8 để không gián đoạn công việc."
                )
                if model is not None:
                    del model
                    model = None
                    gc.collect()

        model = WhisperModel(
            model_size,
            device="cpu",
            compute_type="int8",
            download_root=download_root,
        )
        results = _run_tasks_with_model(model, tasks, language, initial_prompt)
        return {
            "results": results,
            "device_used": "cpu_fallback" if use_cuda else "cpu",
            "compute_type_used": "int8",
            "warning": warning_msg,
        }
    finally:
        if model is not None:
            del model
        gc.collect()


def transcribe_segments(
    tasks: list[dict[str, Any]],
    cfg: dict[str, Any],
    on_warning: Callable[[str], None] | None = None,
) -> list[dict[str, Any]]:
    """Transcribe one or more audio clips using Faster-Whisper.
    When isolate_process=True (default for GTX 1660 6GB), runs in a subprocess so
    100% of VRAM is guaranteed to be released back to Windows before Ollama runs.
    """
    if not tasks:
        return []

    wcfg = cfg["whisper"]
    model_size = wcfg.get("model_size", "medium")
    compute_type = wcfg.get("compute_type", "int8_float32")
    language = wcfg.get("language", "vi")
    initial_prompt = wcfg.get("initial_prompt", "")
    use_cuda = bool(cfg["hardware"].get("use_cuda", True))
    isolate = bool(wcfg.get("isolate_process", True))

    ssd_whisper_dir = get_ssd_dir(cfg) / "models" / "whisper"
    ssd_whisper_dir.mkdir(parents=True, exist_ok=True)
    download_root = str(ssd_whisper_dir)

    if not isolate:
        out = _transcribe_batch_in_process(
            tasks=tasks,
            model_size=model_size,
            compute_type=compute_type,
            language=language,
            use_cuda=use_cuda,
            download_root=download_root,
            initial_prompt=initial_prompt,
        )
        if out.get("warning") and on_warning:
            on_warning(out["warning"])
        return out["results"]

    temp_base = get_temp_dir(cfg)
    temp_base.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(dir=temp_base, prefix="whisper_job_") as tmpdir:
        in_json = Path(tmpdir) / "in.json"
        out_json = Path(tmpdir) / "out.json"
        in_json.write_text(
            json.dumps(
                {
                    "tasks": tasks,
                    "model_size": model_size,
                    "compute_type": compute_type,
                    "language": language,
                    "use_cuda": use_cuda,
                    "download_root": download_root,
                    "initial_prompt": initial_prompt,
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        cmd = [
            sys.executable,
            "-m",
            "app.transcriber",
            str(in_json),
            str(out_json),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=3600)
        if res.returncode != 0 or not out_json.exists():
            raise RuntimeError(
                f"Faster-Whisper subprocess lỗi: {(res.stderr or res.stdout)[-500:]}"
            )
        payload_out = json.loads(out_json.read_text(encoding="utf-8"))
        if isinstance(payload_out, dict):
            if payload_out.get("warning") and on_warning:
                on_warning(payload_out["warning"])
            return payload_out.get("results", [])
        return payload_out


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(2)
    payload = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    out = _transcribe_batch_in_process(
        tasks=payload["tasks"],
        model_size=payload["model_size"],
        compute_type=payload["compute_type"],
        language=payload["language"],
        use_cuda=payload["use_cuda"],
        download_root=payload.get("download_root"),
        initial_prompt=payload.get("initial_prompt"),
    )
    Path(sys.argv[2]).write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
