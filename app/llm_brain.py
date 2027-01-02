from __future__ import annotations

import json
import os
import re
import subprocess
import threading
import time
from typing import Any

import requests

REF_ANALYSIS_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "hook_style": {"type": "string"},
        "pacing_style": {"type": "string"},
        "title_formula": {"type": "string"},
        "content_type": {"type": "string"},
        "key_takeaways": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["hook_style", "pacing_style", "title_formula", "content_type", "key_takeaways"],
}

STYLE_PROFILE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "summary_rules": {"type": "string"},
        "preferred_hooks": {"type": "array", "items": {"type": "string"}},
        "avoid_patterns": {"type": "array", "items": {"type": "string"}},
        "ideal_vertical_sec_min": {"type": "integer"},
        "ideal_vertical_sec_max": {"type": "integer"},
        "lesson_for_local": {"type": "string"},
    },
    "required": [
        "summary_rules",
        "preferred_hooks",
        "avoid_patterns",
        "ideal_vertical_sec_min",
        "ideal_vertical_sec_max",
    ],
}

EFFECT_CUE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "at_sec": {"type": "number"},
        "mood": {"type": "string"},
        "use_meme": {"type": "boolean"},
        "use_sfx": {"type": "boolean"},
        "use_broll": {"type": "boolean"},
    },
    "required": ["at_sec", "mood", "use_meme", "use_sfx"],
}

VOD_SELECTION_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "vertical_clips": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "start_sec": {"type": "number"},
                    "end_sec": {"type": "number"},
                    "score": {"type": "number"},
                    "title": {"type": "string"},
                    "hook_text": {"type": "string"},
                    "summary": {"type": "string"},
                    "hashtags": {"type": "array", "items": {"type": "string"}},
                    "reason": {"type": "string"},
                    "effect_cues": {"type": "array", "items": EFFECT_CUE_SCHEMA},
                },
                "required": ["start_sec", "end_sec", "title", "hook_text", "summary", "hashtags", "reason"],
            },
        },
        "horizontal_video": {
            "type": "object",
            "properties": {
                "enabled": {"type": "boolean"},
                "title": {"type": "string"},
                "summary": {"type": "string"},
                "hashtags": {"type": "array", "items": {"type": "string"}},
                "reason": {"type": "string"},
                "segments": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "start_sec": {"type": "number"},
                            "end_sec": {"type": "number"},
                            "chapter": {"type": "string"},
                            "effect_cues": {"type": "array", "items": EFFECT_CUE_SCHEMA},
                        },
                        "required": ["start_sec", "end_sec", "chapter"],
                    },
                },
            },
            "required": ["enabled", "title", "summary", "hashtags", "segments"],
        },
        "teacher_note": {"type": "string"},
    },
    "required": ["vertical_clips", "horizontal_video"],
}


def extract_json_dict(text: str) -> dict[str, Any]:
    cleaned = re.sub(r"<think>.*?</think>", "", text or "", flags=re.DOTALL | re.IGNORECASE).strip()
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.IGNORECASE).strip()
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", cleaned, re.DOTALL)
        if match:
            return json.loads(match.group(0))
        raise ValueError(f"AI trả về JSON không hợp lệ: {cleaned[:300]}")


def _sanitize_gemini_model(model_name: str) -> str:
    m = (model_name or "gemini-helium").strip()
    if any(m.startswith(dep) for dep in ("gemini-2.5", "gemini-2.0", "gemini-1.5", "gemini-4-argon")):
        return "gemini-helium"
    return m


class OllamaBrain:
    """Local LLM brain via Ollama with auto-start, shared gpu_lock, and strict keep_alive=0 to free GTX 1660 VRAM."""

    def __init__(self, cfg: dict[str, Any], gpu_lock: threading.RLock | None = None) -> None:
        ocfg = cfg.get("ollama", {})
        self.base_url = ocfg.get("base_url", "http://127.0.0.1:11434").rstrip("/")
        self.model = ocfg.get("model", "qwen2.5:7b-instruct-q3_K_M")
        self.timeout = int(ocfg.get("timeout_seconds", 240))
        self.num_ctx = int(ocfg.get("num_ctx", 8192))
        self.gpu_lock = gpu_lock or threading.RLock()

    def is_available(self) -> bool:
        try:
            r = requests.get(f"{self.base_url}/api/tags", timeout=4)
            return r.status_code == 200
        except Exception:
            return False

    def ensure_running(self) -> bool:
        if self.is_available():
            return True
        try:
            creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            subprocess.Popen(
                ["ollama", "serve"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=creationflags,
            )
            for _ in range(15):
                time.sleep(1.0)
                if self.is_available():
                    return True
        except Exception:
            pass
        return self.is_available()

    def unload_model(self) -> None:
        try:
            requests.post(
                f"{self.base_url}/api/generate",
                json={"model": self.model, "prompt": "", "keep_alive": 0},
                timeout=15,
            )
        except Exception:
            pass

    def chat_json(self, system_prompt: str, user_prompt: str, keep_alive: int | str = 0) -> dict[str, Any]:
        with self.gpu_lock:
            if not self.ensure_running():
                raise RuntimeError("Không kết nối được Ollama ở cổng 11434.")
            payload: dict[str, Any] = {
                "model": self.model,
                "stream": False,
                "format": "json",
                "keep_alive": keep_alive,
                "options": {
                    "temperature": 0.4,
                    "num_ctx": self.num_ctx,
                },
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
            }
            if any(k in self.model.lower() for k in ("qwen3", "deepseek")):
                payload["think"] = False

            try:
                resp = requests.post(
                    f"{self.base_url}/api/chat",
                    json=payload,
                    timeout=self.timeout,
                )
                resp.raise_for_status()
                content = resp.json().get("message", {}).get("content", "").strip()
                return extract_json_dict(content)
            finally:
                if keep_alive == 0:
                    self.unload_model()


class CloudLLMBrain:
    """Zero-VRAM Cloud Teacher LLM supporting Google Gemini (Interactions API) and OpenAI-compatible APIs."""

    def __init__(self, cfg: dict[str, Any]) -> None:
        lcfg = cfg.get("llm", {})
        self.provider = (lcfg.get("cloud_provider") or "gemini").strip().lower()
        self.gemini_api_key = (lcfg.get("gemini_api_key") or os.environ.get("GEMINI_API_KEY") or "").strip()
        self.gemini_model = _sanitize_gemini_model(lcfg.get("gemini_model") or "gemini-helium")
        self.openai_base_url = (lcfg.get("openai_base_url") or "https://api.openai.com/v1").rstrip("/")
        self.openai_api_key = (lcfg.get("openai_api_key") or os.environ.get("OPENAI_API_KEY") or "").strip()
        self.openai_model = (lcfg.get("openai_model") or "gpt-4o-mini").strip()

    def is_configured(self) -> bool:
        if self.provider == "openai_compatible":
            return bool(self.openai_api_key)
        return bool(self.gemini_api_key)

    def provider_label(self) -> str:
        if self.provider == "openai_compatible":
            return f"Cloud API ({self.openai_model})"
        return f"Gemini API ({self.gemini_model})"

    def chat_json(
        self,
        system_prompt: str,
        user_prompt: str,
        json_schema: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        if not self.is_configured():
            raise RuntimeError("Chưa điền API Key cho Cloud AI.")

        if self.provider == "openai_compatible":
            resp = requests.post(
                f"{self.openai_base_url}/chat/completions",
                headers={
                    "Authorization": f"Bearer {self.openai_api_key}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": self.openai_model,
                    "response_format": {"type": "json_object"},
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": user_prompt},
                    ],
                },
                timeout=120,
            )
            resp.raise_for_status()
            text = resp.json()["choices"][0]["message"]["content"]
            return extract_json_dict(text)

        # Official Google GenAI SDK >= 3.8.0 Interactions API
        from google import genai

        client = genai.Client(api_key=self.gemini_api_key)
        kwargs: dict[str, Any] = {
            "model": self.gemini_model,
            "system_instruction": system_prompt,
            "input": user_prompt,
            "store": False,
        }
        if json_schema:
            kwargs["response_format"] = {
                "type": "text",
                "mime_type": "application/json",
                "schema": json_schema,
            }
        interaction = client.interactions.create(**kwargs)
        return extract_json_dict(interaction.output_text or "{}")


class HybridBrain:
    """Teacher–Student ('API Cloud Dạy Ngược Local Ollama') Brain:
    - `hybrid_teacher`: Uses Cloud API to master style rules, bootstrap initial VOD examples,
      and periodically critique/coach Local Ollama using user's Approve/Reject + `reject_reason`s;
      Local Ollama runs 24/7 for free armed with the distilled Teacher examples!
    - `cloud_first`: Uses Cloud API (0 VRAM, ~4s) with automatic seamless fallback to Local Ollama.
    - `local_only`: 100% free offline Local Ollama, still enriched by all previously saved Teacher examples.
    """

    def __init__(
        self,
        cfg: dict[str, Any],
        db: Any = None,
        gpu_lock: threading.RLock | None = None,
    ) -> None:
        self.cfg = cfg
        self.db = db
        self.gpu_lock = gpu_lock or threading.RLock()
        self.local = OllamaBrain(cfg, gpu_lock=self.gpu_lock)
        self.cloud = CloudLLMBrain(cfg)
        lcfg = cfg.get("llm", {})
        self.mode = (lcfg.get("mode") or "hybrid_teacher").strip().lower()
        self.bootstrap_cloud_vods = int(lcfg.get("bootstrap_cloud_vods", 5))
        self.distill_every_n_vods = max(1, int(lcfg.get("distill_every_n_vods", 3)))
        self.last_provider_used: str = "chưa gọi"

    def is_available(self) -> bool:
        if self.mode in ("cloud_first", "hybrid_teacher") and self.cloud.is_configured():
            return True
        return self.local.is_available()

    def ensure_running(self) -> bool:
        local_ok = self.local.ensure_running()
        if self.mode != "local_only" and self.cloud.is_configured():
            return True
        return local_ok

    def unload_model(self) -> None:
        self.local.unload_model()

    def _prefer_cloud_for_teaching_task(self) -> bool:
        return self.mode in ("hybrid_teacher", "cloud_first") and self.cloud.is_configured()

    def _prefer_cloud_for_vod_clipping(self) -> bool:
        if not self.cloud.is_configured() or self.mode == "local_only":
            return False
        if self.mode == "cloud_first":
            return True
        # hybrid_teacher mode:
        teacher_count = self.db.count_teacher_examples() if self.db else 0
        if teacher_count < self.bootstrap_cloud_vods:
            return True
        processed = self.db.count_processed_sources() if self.db else 0
        if processed > 0 and (processed % self.distill_every_n_vods == 0):
            return True
        return False

    def _call_with_routing(
        self,
        prefer_cloud: bool,
        system_prompt: str,
        user_prompt: str,
        json_schema: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any], str]:
        if prefer_cloud and self.cloud.is_configured():
            try:
                res = self.cloud.chat_json(system_prompt, user_prompt, json_schema=json_schema)
                self.last_provider_used = self.cloud.provider_label()
                return res, "cloud"
            except Exception as e:
                if self.db:
                    self.db.log(
                        "llm",
                        f"API Cloud tạm bận ({e}) — tự động chuyển mượt sang Local Ollama ({self.local.model}).",
                        "WARNING",
                    )

        res = self.local.chat_json(system_prompt, user_prompt, keep_alive=0)
        self.last_provider_used = f"Local Ollama ({self.local.model})"
        return res, "local"

    def analyze_reference_video(
        self,
        title: str,
        duration_sec: float,
        views_count: int,
        transcript: str,
    ) -> dict[str, Any]:
        system = (
            "Bạn là đạo diễn dựng clip và biên tập viên trưởng cho kênh VTuber Việt Nam. "
            "Hãy phân tích video mẫu và chỉ trả về JSON hợp lệ bằng tiếng Việt."
        )
        user = f"""Phân tích phong cách dựng clip từ video mẫu này:
- Tiêu đề: {title}
- Thời lượng: {duration_sec:.0f} giây
- Lượt xem: {views_count}
- Lời thoại (transcript):
{transcript[:3500]}

Hãy trả về đúng cấu trúc JSON:
{{
  "hook_style": "Cách mở đầu 3 giây đầu để giữ chân người xem",
  "pacing_style": "Nhịp độ nói/cắt cảnh",
  "title_formula": "Công thức đặt tiêu đề của video này",
  "content_type": "Thể loại nội dung (tấu hài, giật mình, tương tác chat, highlight game...)",
  "key_takeaways": ["3 bài học ngắn gọn để AI áp dụng khi cắt clip mới"]
}}"""
        out, _src = self._call_with_routing(
            prefer_cloud=self._prefer_cloud_for_teaching_task(),
            system_prompt=system,
            user_prompt=user,
            json_schema=REF_ANALYSIS_SCHEMA,
        )
        return out

    def synthesize_style_profile(
        self,
        current_profile: dict[str, Any],
        references: list[dict[str, Any]],
        golden_clips: list[dict[str, Any]],
        anti_clips: list[dict[str, Any]],
    ) -> dict[str, Any]:
        system = (
            "Bạn là Giám đốc Nội dung AI (Teacher) huấn luyện cho biên tập viên AI Local của kênh VTuber Việt Nam. "
            "Hãy tổng hợp kinh nghiệm từ video mẫu, clip view cao và ĐẶC BIỆT là các lý do chủ kênh từ chối đăng (`reject_reason`) "
            "thành bộ quy tắc sắc bén, cụ thể để lần sau AI cắt clip chuẩn gu hơn. Chỉ trả về JSON hợp lệ."
        )

        ref_summary = [
            {
                "title": r.get("title"),
                "views": r.get("views_count"),
                "duration_sec": r.get("duration_sec"),
                "analysis": r.get("analysis"),
            }
            for r in references[:6]
        ]
        golden_summary = [
            {
                "title": c.get("title"),
                "orientation": c.get("orientation"),
                "duration_sec": c.get("duration_sec"),
                "views": c.get("views_count"),
                "likes": c.get("likes_count"),
                "hook": c.get("hook_text"),
            }
            for c in golden_clips
        ]
        anti_summary = [
            {
                "title": c.get("title"),
                "duration_sec": c.get("duration_sec"),
                "status": c.get("status"),
                "views": c.get("views_count"),
                "reject_reason": c.get("reject_reason") or "Chưa rõ lý do",
            }
            for c in anti_clips
        ]

        user = f"""Dữ liệu học tập & phản hồi của chủ kênh:
1. Quy tắc cũ: {current_profile.get('summary_rules', '')}
2. Video mẫu chủ kênh yêu thích: {json.dumps(ref_summary, ensure_ascii=False)}
3. Clip đã đăng thành công / được duyệt: {json.dumps(golden_summary, ensure_ascii=False)}
4. Clip bị chủ kênh TỪ CHỐI ĐĂNG (chú ý kỹ cột reject_reason!) hoặc view thấp: {json.dumps(anti_summary, ensure_ascii=False)}

Hãy cập nhật bộ quy tắc phong cách và viết 1 bài dặn dò ngắn (`lesson_for_local`) dạy cho AI Local bằng JSON:
{{
  "summary_rules": "Đoạn tổng hợp 4-6 câu quy tắc cốt lõi về gu chọn đoạn hay, nhịp cắt đầu/cuối và đặt tiêu đề",
  "preferred_hooks": ["3-5 mẫu mở đầu / tiêu đề thu hút đúng gu kênh"],
  "avoid_patterns": ["3-5 lỗi cụ thể CẤM LẶP LẠI dựa trực tiếp trên lý do chủ kênh từ chối"],
  "ideal_vertical_sec_min": 25,
  "ideal_vertical_sec_max": 55,
  "lesson_for_local": "Lời dặn cụ thể 2-3 câu của Đạo diễn Cloud dạy AI Local cách chọn điểm cắt và tránh lỗi chủ kênh vừa chê"
}}"""
        out, used = self._call_with_routing(
            prefer_cloud=self._prefer_cloud_for_teaching_task(),
            system_prompt=system,
            user_prompt=user,
            json_schema=STYLE_PROFILE_SCHEMA,
        )
        if used == "cloud" and self.db and out.get("lesson_for_local"):
            self.db.add_teacher_example(
                source_title="Phiên chấm bài & rút kinh nghiệm từ phản hồi chủ kênh",
                task_type="critique",
                input_excerpt=json.dumps(anti_summary[:4], ensure_ascii=False),
                teacher_output=out,
                lesson_notes=str(out.get("lesson_for_local", "")),
                quality_score=9.5,
            )
        return out

    def select_clips_for_vod(
        self,
        vod_title: str,
        candidates_payload: list[dict[str, Any]],
        style_profile: dict[str, Any],
        golden_clips: list[dict[str, Any]],
        anti_clips: list[dict[str, Any]],
        create_vertical: bool,
        max_vertical: int,
        v_min_sec: int,
        v_max_sec: int,
        create_horizontal: bool,
        h_min_sec: int,
        h_max_sec: int,
        content_mode: str = "livestream",
    ) -> dict[str, Any]:
        is_story = (content_mode or "livestream").strip().lower() == "story"
        if is_story:
            mode_system_rule = (
                "CHẾ ĐỘ ĐẶC BIỆT — VIDEO KỂ CHUYỆN (STORYTELLING): "
                "Nguồn này là video kể chuyện / tâm sự / giải thích có mạch cốt truyện rõ ràng. "
                "Hãy chọn điểm cắt GIỮ TRỌN VẸN MẠCH TRUYỆN (Mở đầu gây tò mò -> Diễn biến -> Cú twist / Bài học / Kết trọn câu), "
                "TUYỆT ĐỐI KHÔNG cắt đứt ngang câu kể hay bỏ mất phần dẫn chuyện! "
                "Ở những chỗ chuyển cảnh, minh họa tình huống hoặc nhấn mạnh cảm xúc, hãy gợi ý `use_broll: true` kèm `use_sfx: true` "
                "để hệ thống chèn phân cảnh dùng lại (B-Roll) và hiệu ứng âm thanh làm câu chuyện sinh động hơn. "
            )
            mode_header = f"Tên video KỂ CHUYỆN (Story): {vod_title}"
        else:
            mode_system_rule = (
                "CHẾ ĐỘ LIVESTREAM HIGHLIGHT: "
                "Ưu tiên những pha phản ứng mạnh, tấu hài, giật mình, tương tác chat bùng nổ, mở đầu cuốn ngay từ 3 giây đầu, không cắt cụt câu. "
            )
            mode_header = f"Tên buổi livestream: {vod_title}"

        system = (
            "Bạn là biên tập viên AI chuyên nghiệp cho kênh VTuber Việt Nam. "
            "Bạn nhận danh sách các phân đoạn nổi bật (kèm timestamp chính xác theo giây, điểm âm thanh, điểm chat và lời thoại). "
            + mode_system_rule
            + "Nhiệm vụ: "
            "1) Chọn các clip dọc (9:16) viral nhất, mở đầu cuốn ngay từ 3 giây đầu, không cắt cụt câu. "
            "2) Chọn kịch bản ghép video dài ngang (16:9) hấp dẫn nhất để đăng YouTube & Facebook (KHÔNG đăng TikTok). "
            "3) TỰ VIẾT tiêu đề tiếng Việt thật cuốn hút (`title`), và viết `summary` (1-2 câu mô tả ngắn bám sát tiêu đề, KHÔNG bịa link/hashtag vào summary). "
            "4) Gợi ý mốc `effect_cues` (thời điểm chèn Phân cảnh dùng lại `use_broll`, Meme `use_meme`, Sound FX `use_sfx` đúng lúc cao trào funny/shock/fail/hype/story). "
            "5) Tuyệt đối TRÁNH các lỗi mà chủ kênh đã ghi trong mục lý do từ chối (`reject_reason`). "
            "Chỉ chọn start_sec, end_sec, at_sec nằm TRONG phạm vi timestamp đã cung cấp. Chỉ trả về JSON hợp lệ."
        )

        golden_brief = [
            {"title": c["title"], "views": c["views_count"], "duration": c["duration_sec"]}
            for c in golden_clips[:5]
        ]
        anti_brief = [
            {
                "title": c["title"],
                "status": c["status"],
                "views": c["views_count"],
                "reject_reason": c.get("reject_reason") or "",
            }
            for c in anti_clips[:6]
        ]

        teacher_lessons_block = ""
        if self.db:
            lessons = self.db.list_teacher_examples(limit=3)
            if lessons:
                compact_lessons = []
                for ls in lessons:
                    compact_lessons.append(
                        {
                            "source": ls.get("source_title"),
                            "type": ls.get("task_type"),
                            "lesson": ls.get("lesson_notes"),
                            "sample_titles": [
                                vc.get("title")
                                for vc in (ls.get("teacher_output", {}).get("vertical_clips") or [])[:2]
                                if isinstance(vc, dict) and vc.get("title")
                            ],
                        }
                    )
                teacher_lessons_block = (
                    "\n=== GIÁO ÁN & BÀI MẪU ĐẠO DIỄN AI CLOUD ĐÃ DẠY (HÃY HỌC THEO!) ===\n"
                    + json.dumps(compact_lessons, ensure_ascii=False)
                    + "\n"
                )

        user = f"""{mode_header}

=== HỒ SƠ PHONG CÁCH & PHẢN HỒI CỦA CHỦ KÊNH ===
Quy tắc cốt lõi: {style_profile.get('summary_rules', '')}
Mẫu hook/tiêu đề được ưa chuộng: {json.dumps(style_profile.get('preferred_hooks_list', []), ensure_ascii=False)}
CẤM LẶP LẠI CÁC LỖI NÀY: {json.dumps(style_profile.get('avoid_patterns_list', []), ensure_ascii=False)}
Clip thành công (tham khảo): {json.dumps(golden_brief, ensure_ascii=False)}
Clip bị TỪ CHỐI ĐĂNG & Lý do chủ kênh chê (đọc kỹ để tránh!): {json.dumps(anti_brief, ensure_ascii=False)}
{teacher_lessons_block}
=== YÊU CẦU ĐẦU RA ===
- Chế độ biên tập: {"KỂ CHUYỆN (giữ liền mạch cốt truyện, chèn B-Roll & SFX minh họa)" if is_story else "LIVESTREAM HIGHLIGHT"}
- Tạo clip dọc 9:16: {"CÓ" if create_vertical else "KHÔNG"} (tối đa {max_vertical} clip, mỗi clip dài {v_min_sec}-{v_max_sec} giây).
- Tạo video dài ngang 16:9 (YouTube & Facebook): {"CÓ" if create_horizontal else "KHÔNG"} (ghép các phân đoạn hay nhất theo mạch thú vị, tổng thời lượng mục tiêu {h_min_sec}-{h_max_sec} giây).

=== CÁC PHÂN ĐOẠN ỨNG VIÊN ===
{json.dumps(candidates_payload, ensure_ascii=False)}

Hãy trả về đúng cấu trúc JSON sau:
{{
  "vertical_clips": [
    {{
      "start_sec": 123.5,
      "end_sec": 168.0,
      "score": 9.2,
      "title": "Tiêu đề tiếng Việt ngắn gọn dưới 75 ký tự, cực hút mắt",
      "hook_text": "Dòng tiêu đề ngắn 4-8 từ in trên đầu video dọc",
      "summary": "1-2 câu mô tả tự nhiên mở rộng từ chính tiêu đề này (không kèm link, không kèm hashtag)",
      "hashtags": ["#vtuber", "#vtubervn", "#shorts", "#gaming"],
      "reason": "Lý do chọn đoạn này",
      "effect_cues": [
        {{"at_sec": 136.0, "mood": "shock", "use_meme": true, "use_sfx": true, "use_broll": false}}
      ]
    }}
  ],
  "horizontal_video": {{
    "enabled": true,
    "title": "Tiêu đề video dài YouTube & Facebook 16:9 cực hấp dẫn bằng tiếng Việt",
    "summary": "2-3 câu mô tả ngắn bám sát tiêu đề video dài (không kèm link, không kèm hashtag)",
    "hashtags": ["#vtubervn", "#highlight", "#livestream"],
    "reason": "Lý do chọn mạch ghép video dài này",
    "segments": [
      {{
        "start_sec": 120.0,
        "end_sec": 210.0,
        "chapter": "Tên chương ngắn gọn",
        "effect_cues": [
          {{"at_sec": 165.0, "mood": "funny", "use_meme": true, "use_sfx": true, "use_broll": true}}
        ]
      }}
    ]
  }},
  "teacher_note": "1-2 câu rút kinh nghiệm biên tập ngắn gọn từ video này để dạy AI Local"
}}"""
        prefer_cloud = self._prefer_cloud_for_vod_clipping()
        plan, used = self._call_with_routing(
            prefer_cloud=prefer_cloud,
            system_prompt=system,
            user_prompt=user,
            json_schema=VOD_SELECTION_SCHEMA,
        )

        # When Cloud Teacher directs a VOD, automatically record it as a few-shot lesson for Local Ollama!
        if used == "cloud" and self.db and (plan.get("vertical_clips") or (plan.get("horizontal_video") or {}).get("segments")):
            note = (
                plan.get("teacher_note")
                or (plan.get("vertical_clips") or [{}])[0].get("reason")
                or "Bài mẫu chọn điểm cắt cao trào & đặt tiêu đề tiếng Việt từ Cloud Teacher."
            )
            self.db.add_teacher_example(
                source_title=vod_title,
                task_type="vod_selection",
                input_excerpt=json.dumps(candidates_payload[:2], ensure_ascii=False),
                teacher_output=plan,
                lesson_notes=str(note),
                quality_score=9.2,
            )
            self.db.log(
                "llm",
                f"🎓 Đạo diễn {self.cloud.provider_label()} vừa dựng mẫu '{vod_title}' và lưu thêm 1 giáo án dạy cho Local Ollama!",
            )
        elif self.db:
            self.db.log(
                "llm",
                f"🧠 Local Ollama ({self.local.model}) đã chọn xong kịch bản clip cho '{vod_title}' (áp dụng {self.db.count_teacher_examples()} bài mẫu đã học).",
            )

        return plan
