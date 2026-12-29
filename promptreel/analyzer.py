"""Gọi Gemini API: upload video -> JSON mô tả. Tách riêng để dễ đổi model/nhà cung cấp."""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

from . import config
from .video import VideoInfo

FIELDS = ["subject", "action", "setting", "lighting", "style", "camera", "mood", "pacing", "audio",
          "voice", "dialogue"]
FLAGS = ["camera_static", "has_music"]

SYSTEM_PROMPT = """Bạn là chuyên gia reverse-prompt cho video AI.
Xem video và trả về DUY NHẤT một JSON hợp lệ, không có văn bản nào khác, gồm:
{
  "subject": "chủ thể chính: khuôn mặt, độ tuổi, trang phục, ngoại hình đặc trưng",
  "action": "hành động diễn ra theo thời gian",
  "setting": "bối cảnh, địa điểm, thời điểm",
  "lighting": "ánh sáng, nguồn sáng, tông màu",
  "style": "phong cách (điện ảnh, anime, 3D, tài liệu...)",
  "camera": "góc quay, ống kính, chuyển động camera (pan, tilt, dolly, zoom...)",
  "mood": "không khí, cảm xúc",
  "pacing": "nhịp độ, tốc độ chuyển động",
  "audio": "âm thanh nền, hiệu ứng, nhạc (không chép lời thoại ở đây)",
  "voice": "giọng người nói: giới tính, độ tuổi ước lượng, âm sắc, độ lớn, cảm xúc/thái độ, phát âm, giọng vùng miền (vd giọng Nam Bộ); rỗng nếu không ai nói",
  "dialogue": "chép NGUYÊN VĂN lời thoại theo đúng ngôn ngữ gốc, không dịch, không tóm tắt; rỗng nếu không có lời thoại",
  "camera_static": true nếu máy quay đứng yên hoàn toàn (không pan, zoom, di chuyển), ngược lại false,
  "has_music": true nếu có nhạc nền, ngược lại false,
  "negative_prompt": "những lỗi/yếu tố nên tránh khi tạo lại video này",
  "scenes": [{"start": 0.0, "end": 0.0, "description": "mô tả cảnh", "camera": "camera trong cảnh"}],
  "segments": [{"start": 0.0, "end": 0.0, "action": "hành động trong đoạn", "camera": "camera trong đoạn", "dialogue": "lời nói NGUYÊN VĂN trong đúng khoảng thời gian này, rỗng nếu không có"}]
}
Mô tả cụ thể, dùng thuật ngữ điện ảnh, không phỏng đoán điều không thấy trong video.
Nếu không có âm thanh hoặc không nghe rõ, ghi "không có âm thanh rõ ràng".
Viết tất cả giá trị trong JSON bằng tiếng Việt (riêng "dialogue" giữ nguyên ngôn ngữ gốc)."""

SOCIAL_ADDON = """
Ngoài ra thêm trường "social" để gợi ý đăng bài trên {platform}:
"social": {{"caption": "...", "sensitive": true/false, "hashtags": ["#chude", "#doituong"], "hook_ideas": ["..."]}}
- caption: MỘT dòng ngắn (tối đa 10 chữ), gọi thẳng đúng nhóm người xem mà video nhắm tới để họ dừng lại, không hashtag, không emoji. Ví dụ: "Dân văn phòng, đừng lướt qua", "Ai mới tập gym xem ngay", "Mẹ bỉm nhất định phải biết".
- sensitive: true nếu nội dung mang tính dự đoán/chiêm nghiệm, không kiểm chứng được; ngược lại false.
- hashtags: đúng {hmin}-{hmax} cái: 1 hashtag chủ đề chung (vd #meohay) và hashtag đối tượng cụ thể (vd #danvanphong). Viết thường, tiếng Việt không dấu, chỉ chữ Latin và số, không dấu cách, mỗi cái là một phần tử riêng.
- hook_ideas: 1-2 ý tưởng hook thay thế cho 1-3 giây đầu video."""


def _schema(with_social: bool) -> dict:
    s = {"type": "string"}
    props = {f: s for f in FIELDS}
    props["negative_prompt"] = s
    props.update({f: {"type": "boolean"} for f in FLAGS})
    props["scenes"] = {
        "type": "array",
        "maxItems": 20,
        "items": {
            "type": "object",
            "properties": {"start": {"type": "number"}, "end": {"type": "number"},
                           "description": s, "camera": s},
            "required": ["start", "end", "description", "camera"],
        },
    }
    props["segments"] = {
        "type": "array",
        "maxItems": 25,
        "items": {
            "type": "object",
            "properties": {"start": {"type": "number"}, "end": {"type": "number"},
                           "action": s, "camera": s, "dialogue": s},
            "required": ["start", "end", "action", "camera", "dialogue"],
        },
    }
    required = FIELDS + FLAGS + ["negative_prompt", "scenes", "segments"]
    if with_social:
        props["social"] = {
            "type": "object",
            "properties": {"caption": s, "sensitive": {"type": "boolean"},
                           "hashtags": {"type": "array", "items": s,
                                        "minItems": config.POST.get("hashtags_min", 2),
                                        "maxItems": config.POST.get("hashtags_max", 4)},
                           "hook_ideas": {"type": "array", "items": s, "minItems": 1, "maxItems": 2}},
            "required": ["caption", "hashtags", "hook_ideas"],
        }
        required.append("social")
    return {"type": "object", "properties": props, "required": required}


class AnalyzerError(RuntimeError):
    pass


def _client(api_key: str):
    """Tạo client cho đúng một yêu cầu. Key chỉ nằm trong bộ nhớ, không ghi ra đâu cả."""
    if not api_key:
        raise AnalyzerError("Chưa có API key. Tạo key ở aistudio.google.com (Get API key) rồi nhập vào ô API key.")
    from google import genai
    from google.genai import types

    # Có timeout và không tự thử lại: tránh treo hoặc gọi lặp ngoài kiểm soát (vd lỗi 402/429).
    return genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(timeout=config.API_TIMEOUT_SEC * 1000,
                                       retry_options=types.HttpRetryOptions(attempts=1)),
    )


def api_error_text(e: Exception) -> str:
    s = str(e)
    if s.startswith("402") or "prepayment credits are depleted" in s:
        return ("Tài khoản Gemini đã hết tiền trả trước (lỗi 402). Nạp thêm ở aistudio.google.com, "
                "hoặc dùng key của một project chưa bật thanh toán để dùng gói free.")
    if s.startswith("429"):
        return "Vượt giới hạn tốc độ/lượt dùng của Gemini (lỗi 429). Đợi một lúc rồi thử lại."
    if s.startswith(("500", "502", "503", "504")):
        return ("Máy chủ Gemini đang quá tải hoặc xử lý quá lâu (lỗi 5xx, phía Google). "
                "Đợi 1-2 phút rồi bấm phân tích lại.")
    if s.startswith("404"):
        return f"Không tìm thấy model '{config.GEMINI_MODEL}' (lỗi 404). Sửa GEMINI_MODEL trong .env."
    if s.startswith(("400", "401", "403")) and ("API key" in s or "API_KEY" in s or "permission" in s.lower()) \
            or s.startswith(("401", "403")):
        return "API key không hợp lệ hoặc không có quyền (lỗi 400/401/403). Kiểm tra lại API key."
    return f"Lỗi gọi Gemini API: {s[:300]}"


def check_quota(kid: str = "") -> None:
    """Chặn trước khi gọi API nếu key này đã vượt số lượt hoặc ngân sách trong ngày."""
    from . import history

    today = history.usage_summary(kid)["today"]
    if config.DAILY_CALL_LIMIT and today["calls"] >= config.DAILY_CALL_LIMIT:
        raise AnalyzerError(
            f"Đã dùng hết {config.DAILY_CALL_LIMIT} lượt gọi API hôm nay (DAILY_CALL_LIMIT trong .env).")
    if config.DAILY_BUDGET_USD and today["cost_usd"] >= config.DAILY_BUDGET_USD:
        raise AnalyzerError(
            f"Chi phí ước tính hôm nay đã đạt {today['cost_usd']:.3f} USD, chạm ngân sách "
            f"{config.DAILY_BUDGET_USD} USD/ngày (DAILY_BUDGET_USD trong .env).")


def _gen_config(max_output_tokens: int | None = None, **kw):
    from google.genai import types

    if config.THINKING_LEVEL:
        kw["thinking_config"] = types.ThinkingConfig(thinking_level=config.THINKING_LEVEL)
    return types.GenerateContentConfig(max_output_tokens=max_output_tokens or config.MAX_OUTPUT_TOKENS, **kw)


def _generate(client, kid: str, kind: str, contents, cfg, usage_out: list | None = None):
    """Gọi API một lần: kiểm tra hạn mức trước, ghi token và chi phí ước tính sau."""
    from . import history

    check_quota(kid)
    # Lỗi 5xx của Google thường chỉ thoáng qua: tự thử lại 2 lần (đợi 5 rồi 15 giây).
    # Không thử lại lỗi 4xx (402 hết tiền, 429 hết lượt, key sai) để không gọi lặp vô ích.
    for wait in (5, 15, None):
        try:
            resp = client.models.generate_content(model=config.GEMINI_MODEL, contents=contents, config=cfg)
            break
        except Exception as e:
            if wait is None or not str(e).startswith(("500", "502", "503", "504")):
                raise
            time.sleep(wait)
    u = resp.usage_metadata
    inp = (u.prompt_token_count or 0) if u else 0
    out = ((u.candidates_token_count or 0) + (u.thoughts_token_count or 0)) if u else 0
    cost = history.log_usage(kind, config.GEMINI_MODEL, inp, out, kid)
    if usage_out is not None:
        usage_out.append({"kind": kind, "input_tokens": inp, "output_tokens": out, "cost_usd": cost})
    return resp


def today_text(kid: str = "") -> str:
    from . import history

    t = history.usage_summary(kid)["today"]
    lim = f"/{config.DAILY_CALL_LIMIT}" if config.DAILY_CALL_LIMIT else ""
    bud = f"/{config.DAILY_BUDGET_USD}" if config.DAILY_BUDGET_USD else ""
    return f"Hôm nay (key này): {t['calls']}{lim} lượt, ≈ {t['cost_usd']:.4f}{bud} USD. (Tiền là quy đổi theo giá trả phí; key free không bị tính tiền, chỉ giới hạn số lượt.)"


def usage_text(calls: list[dict], kid: str = "") -> str:
    inp = sum(c["input_tokens"] for c in calls)
    out = sum(c["output_tokens"] for c in calls)
    cost = sum(c["cost_usd"] for c in calls)
    return (f"Lần này: {len(calls)} lượt gọi, {inp:,} token vào, {out:,} token ra, ≈ {cost:.4f} USD. "
            + today_text(kid))


def parse_json(text: str) -> dict:
    """Parse JSON, chịu được trường hợp model bọc trong ```json ... ```."""
    text = (text or "").strip()
    m = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if m:
        text = m.group(1).strip()
    if not text.startswith("{"):
        start, end = text.find("{"), text.rfind("}")
        if start != -1 and end > start:
            text = text[start:end + 1]
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("JSON không phải object")
    return data


def _upload(client, path: str, progress=None):
    from google.genai import types

    mime = config.MIME_TYPES.get(Path(path).suffix.lower(), "video/mp4")
    if progress:
        progress("Đang upload video lên Gemini...")
    f = client.files.upload(file=path, config=types.UploadFileConfig(mime_type=mime))
    deadline = time.time() + 600  # video dài (tới 160 giây) cần nhiều thời gian xử lý hơn
    while f.state and f.state.name == "PROCESSING":
        if time.time() > deadline:
            raise AnalyzerError("Gemini xử lý video quá lâu, hãy thử lại.")
        if progress:
            progress("Gemini đang xử lý video...")
        time.sleep(2)
        f = client.files.get(name=f.name)
    if f.state and f.state.name == "FAILED":
        raise AnalyzerError("Gemini không xử lý được video này.")
    return f


MAX_SCENES = 20


def merge_scenes(scenes: list[tuple[float, float]], max_n: int) -> list[tuple[float, float]]:
    """Gộp các cảnh liền nhau cho còn tối đa max_n cảnh (chia đều theo số cảnh)."""
    if len(scenes) <= max_n:
        return list(scenes)
    out = []
    n = len(scenes)
    for i in range(max_n):
        a, b = i * n // max_n, (i + 1) * n // max_n - 1
        out.append((scenes[a][0], scenes[b][1]))
    return out


def analyze(info: VideoInfo, scenes: list[tuple[float, float]] | None = None,
            platform: str = "none", retries: int | None = None, progress=None,
            usage_out: list | None = None, api_key: str = "", context: str = "") -> dict:
    """Phân tích video, trả dict JSON. Thử lại khi JSON lỗi."""
    from .history import key_id

    retries = config.JSON_RETRIES if retries is None else retries
    client = _client(api_key)
    kid = key_id(api_key)
    check_quota(kid)  # chặn trước cả bước upload
    try:
        uploaded = _upload(client, info.path, progress)
    except AnalyzerError:
        raise
    except Exception as e:  # lỗi ngay ở bước upload (402 hết tiền, 429, key sai...)
        raise AnalyzerError(api_error_text(e)) from e

    # Luôn tạo gợi ý đăng bài (thêm ~200 token output); nền tảng chỉ đổi giọng văn của gợi ý.
    with_social = True
    plat_label = (config.PLATFORMS[platform]["label"] if platform != "none"
                  else "mạng xã hội (TikTok, Facebook)")
    instructions = SYSTEM_PROMPT + SOCIAL_ADDON.format(platform=plat_label,
                                                       hmin=config.POST.get("hashtags_min", 2),
                                                       hmax=config.POST.get("hashtags_max", 4))

    user_text = f"Video dài {info.duration} giây, khung hình {info.aspect_ratio}."
    scenes = merge_scenes(scenes or [], MAX_SCENES)
    if scenes and len(scenes) > 1:
        ranges = "; ".join(f"cảnh {i + 1}: {s:.1f}s-{e:.1f}s" for i, (s, e) in enumerate(scenes))
        user_text += f" Phần mềm tách cảnh phát hiện {len(scenes)} cảnh ({ranges}). Mô tả từng cảnh trong 'scenes'."
    else:
        user_text += " Video có thể chỉ có 1 cảnh; 'scenes' khi đó gồm 1 phần tử cho toàn bộ video."

    seg = config.CLIP_SEC
    user_text += (f" 'segments': chia TOÀN BỘ video thành các đoạn liên tiếp, mỗi đoạn dài tối đa {seg:g} giây "
                  f"(video ≤ {seg:g} giây thì chỉ 1 đoạn). Ưu tiên cắt ở chỗ chuyển cảnh hoặc chỗ ngắt câu, "
                  "không cắt giữa câu nói. Lời thoại của mỗi đoạn phải đúng phần được nói trong khoảng đó.")
    if info.duration > 30:
        user_text += " Video khá dài: mỗi mô tả cảnh/đoạn chỉ 1-2 câu ngắn gọn."
    if (context or "").strip():
        user_text += ("\nNgữ cảnh người dùng cung cấp (dùng để hiểu đúng video và viết gợi ý đăng bài; "
                      "không bịa thêm chi tiết không có trong video): " + context.strip()[:500])
    cfg = _gen_config(
        max_output_tokens=config.MAX_OUTPUT_TOKENS_LONG if info.duration > 30 else config.MAX_OUTPUT_TOKENS,
        system_instruction=instructions,
        response_mime_type="application/json",
        response_json_schema=_schema(with_social),
        temperature=0.4,
    )

    last_err: Exception | None = None
    try:
        for attempt in range(retries + 1):
            if progress:
                progress(f"Đang phân tích video (lần {attempt + 1})...")
            try:
                resp = _generate(client, kid, "analyze", [uploaded, user_text], cfg, usage_out)
                data = parse_json(resp.text)
                for k in FIELDS:
                    data.setdefault(k, "")
                data.setdefault("scenes", [])
                data.setdefault("segments", [])
                data.setdefault("negative_prompt", "")
                return data
            except (ValueError, json.JSONDecodeError) as e:
                last_err = e
            except AnalyzerError:
                raise
            except Exception as e:  # lỗi API: 402 hết tiền, 429 quá giới hạn...
                raise AnalyzerError(api_error_text(e)) from e
        raise AnalyzerError(f"AI trả về JSON không hợp lệ sau {retries + 1} lần thử: {last_err}")
    finally:
        try:
            client.files.delete(name=uploaded.name)
        except Exception:
            pass


def translate_to_english(text: str, usage_out: list | None = None, api_key: str = "") -> str:
    """Bước LLM thứ hai: dịch prompt sang tiếng Anh, giữ nguyên cấu trúc."""
    from .history import key_id

    client = _client(api_key)
    kid = key_id(api_key)
    cfg = _gen_config(
        system_instruction=(
            "Translate this AI-video prompt from Vietnamese to natural English. "
            "Keep the exact structure, line breaks, headings and UPPERCASE emphasis. Use standard "
            "cinematography terms. Text inside curly braces { } is spoken dialogue: copy it verbatim, "
            "do NOT translate it. Keep every separator line @@@@@ exactly as is. Output only the translation."),
        temperature=0.2,
    )
    try:
        resp = _generate(client, kid, "translate", text, cfg, usage_out)
    except AnalyzerError:
        raise
    except Exception as e:
        raise AnalyzerError("Lỗi dịch sang tiếng Anh: " + api_error_text(e)) from e
    return (resp.text or "").strip()
