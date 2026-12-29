"""Ghép JSON phân tích thành prompt tiếng Việt theo template của model đích (không tốn API)."""
from __future__ import annotations

import re

from . import config


def _clean(v) -> str:
    return str(v or "").strip().rstrip(".")


def _lower_first(v) -> str:
    v = _clean(v)
    return v[:1].lower() + v[1:]


def _sentence(label: str, v) -> str:
    v = _clean(v)
    return f"{label}{v}." if v else ""


def _scene_lines(a: dict) -> list[str]:
    scenes = a.get("scenes") or []
    if len(scenes) <= 1:
        return []
    out = []
    for i, s in enumerate(scenes, 1):
        cam = _clean(s.get("camera"))
        line = f"Cảnh {i} ({float(s.get('start', 0)):.1f}s-{float(s.get('end', 0)):.1f}s): {_clean(s.get('description'))}."
        if cam:
            line += f" Camera: {cam}."
        out.append(line)
    return out


def parameters(a: dict, info: dict | None, platform: str) -> dict:
    preset = config.PLATFORMS.get(platform, config.PLATFORMS["none"])
    info = info or {}
    return {
        "aspect_ratio": preset.get("aspect_ratio") or info.get("aspect_ratio") or "16:9",
        "duration_sec": info.get("duration"),
        "fps": info.get("fps"),
    }


def _params_text(p: dict) -> str:
    parts = [f"tỉ lệ khung hình {p['aspect_ratio']}"]
    if p.get("duration_sec"):
        parts.append(f"độ dài khoảng {round(float(p['duration_sec']))} giây")
    if p.get("fps"):
        parts.append(f"{round(float(p['fps']))} fps")
    return "Thông số: " + ", ".join(parts) + "."


def _no_voice(v) -> bool:
    v = _clean(v).lower()
    return not v or v.startswith(("không có", "không nghe", "không ai"))


def _dialogue(a: dict) -> str:
    d = str(a.get("dialogue") or "").strip().strip("{}").strip()  # giữ nguyên văn, kể cả dấu câu
    return "" if _no_voice(d) else d


def _avoid_list(a: dict, has_dialogue: bool, multi_scene: bool) -> str:
    items = []
    if a.get("camera_static"):
        items += ["không di chuyển máy quay", "không zoom"]
    if not multi_scene:
        items.append("không chuyển cảnh")
    items.append("không thay đổi ngoại hình nhân vật")
    if has_dialogue:
        items.append("không thay đổi giọng nói")
    items += ["không thêm nhân vật khác", "không phụ đề"]
    if a.get("has_music") is False:
        items.append("không nhạc nền")
    return ", ".join(items)


def build_veo(a: dict, platform: str, params: dict) -> str:
    """Theo cấu trúc prompt Veo hay dùng: khóa camera/giọng -> giữ nhân dạng -> hành động ->
    giọng nói -> bối cảnh -> lời thoại nguyên văn trong {} -> danh sách 'không...'."""
    dialogue = _dialogue(a)
    voice = "" if _no_voice(a.get("voice")) else _clean(a.get("voice"))
    multi = len(a.get("scenes") or []) > 1
    out = []

    locks = []
    if a.get("camera_static"):
        locks.append("KHÓA CỐ ĐỊNH VỊ TRÍ MÁY QUAY, KHÔNG THAY ĐỔI GÓC MÁY")
    if dialogue or voice:
        locks.append("TUYỆT ĐỐI KHÔNG THAY ĐỔI GIỌNG NÓI")
    if locks:
        out.append(", ".join(locks) + " TRONG TOÀN BỘ VIDEO VÀ CÁC ĐOẠN NỐI TIẾP.")

    subject = _clean(a.get("subject"))
    if subject:
        out.append(f"Giữ nguyên bố cục hình ảnh gốc và giữ nguyên khuôn mặt, nhân dạng, trang phục, "
                   f"ngoại hình của nhân vật: {_lower_first(subject)}.")
    style = _clean(a.get("style"))
    head = f"Phong cách {_lower_first(style)}" if style else "Phong cách điện ảnh chân thực"
    action = _clean(a.get("action"))
    if action:
        if action[:1].islower():  # phân tích cũ: hành động viết tiếp sau chủ thể
            action = "Nhân vật " + action
        out.append(f"{head}. {action}.")
    if voice:
        out.append(f"Giọng nói phải giữ nhất quán tuyệt đối trong suốt video: {_lower_first(voice)}.")
    out += [x for x in (_sentence("Bối cảnh: ", a.get("setting")),
                        _sentence("Ánh sáng: ", a.get("lighting")),
                        _sentence("Không khí: ", a.get("mood")),
                        _sentence("Máy quay: ", a.get("camera")),
                        _sentence("Nhịp độ: ", a.get("pacing"))) if x]
    if dialogue:
        tone = f", thể hiện đúng cảm xúc: {_lower_first(a.get('mood'))}" if _clean(a.get("mood")) else ""
        out.append(f"Nhân vật đọc chính xác từng chữ trong ngoặc {{{dialogue}}}{tone}.")
    if _clean(a.get("audio")) and not _no_voice(a.get("audio")):
        out.append(_sentence("Âm thanh nền: ", a.get("audio")))
    avoid = _avoid_list(a, bool(dialogue), multi)
    out.append("Chuyển động và chi tiết môi trường tự nhiên, chân thực. " + avoid[:1].upper() + avoid[1:] + ".")

    text = " ".join(out)
    extra = _scene_lines(a) + config.PLATFORMS[platform]["lines"]
    if extra:
        text += "\n\n" + "\n".join(extra)
    return text + "\n\n" + _params_text(params)


def build_grok(a: dict, platform: str, params: dict) -> str:
    lighting = _lower_first(a.get("lighting"))
    lines = [
        f"{_clean(a.get('subject'))}, {_lower_first(a.get('action'))}.",
        _sentence("Bối cảnh: ", a.get("setting")),
        _sentence("Camera: ", a.get("camera")),
        _sentence("Phong cách: ", "; ".join(x for x in [_clean(a.get("style")), lighting] if x)),
    ]
    d = _dialogue(a)
    if d:
        voice = "" if _no_voice(a.get("voice")) else f" bằng {_lower_first(a.get('voice'))}"
        lines.append(f"Nhân vật nói{voice}, đọc đúng từng chữ: {{{d}}}.")
    text = " ".join(x for x in lines if x)
    scenes = _scene_lines(a)
    if scenes:
        text += "\n" + "\n".join(scenes)
    plat = config.PLATFORMS[platform]["lines"]
    if plat:
        text += "\n" + " ".join(plat[:2])
    return text + "\n" + _params_text(params)


def build_claude(a: dict, platform: str, params: dict) -> str:
    sec = [
        "Dưới đây là mô tả có cấu trúc của một video. Hãy giúp tôi chỉnh sửa, mở rộng và viết lại "
        "thành prompt tạo video hoàn chỉnh (cho Veo hoặc Grok), giữ đúng các chi tiết đã có.",
        "",
        "## Mô tả video",
    ]
    labels = [("subject", "Chủ thể"), ("action", "Hành động"), ("setting", "Bối cảnh"),
              ("lighting", "Ánh sáng"), ("style", "Phong cách"), ("camera", "Camera"),
              ("mood", "Không khí"), ("pacing", "Nhịp độ"), ("audio", "Âm thanh"),
              ("voice", "Giọng nói"), ("dialogue", "Lời thoại (nguyên văn)")]
    sec += [f"- **{lb}:** {_clean(a.get(k))}" for k, lb in labels if _clean(a.get(k))]
    scenes = _scene_lines(a)
    if scenes:
        sec += ["", "## Các cảnh"] + [f"- {s}" for s in scenes]
    plat = config.PLATFORMS[platform]
    if plat["lines"]:
        sec += ["", f"## Yêu cầu nền tảng: {plat['label']}"] + [f"- {x}" for x in plat["lines"]]
    sec += ["", "## Thông số", f"- {_params_text(params)}"]
    if _clean(a.get("negative_prompt")):
        sec += ["", "## Cần tránh", f"- {_clean(a.get('negative_prompt'))}"]
    return "\n".join(sec)


BUILDERS = {"veo": build_veo, "grok": build_grok, "claude": build_claude}


def build(analysis: dict, target: str = "veo", platform: str = "none", info: dict | None = None,
          dialogue: str = "") -> dict:
    """Trả về {prompt, negative_prompt, parameters, social}. dialogue: lời thoại mới thay cho lời gốc."""
    if (dialogue or "").strip():
        analysis = {**analysis, "dialogue": dialogue.strip()}
    if target not in BUILDERS:
        raise ValueError(f"Model đích không hợp lệ: {target}")
    if platform not in config.PLATFORMS:
        raise ValueError(f"Nền tảng không hợp lệ: {platform}")
    p = parameters(analysis, info, platform)
    return {
        "prompt": BUILDERS[target](analysis, platform, p),
        "negative_prompt": _clean(analysis.get("negative_prompt")),
        "parameters": p,
        "social": analysis.get("social"),
    }


def _strip_accents(s: str) -> str:
    import unicodedata
    s = s.replace("đ", "d").replace("Đ", "D")
    return "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")


def post_text(social: dict) -> str:
    """Bài đăng dán thẳng lên Facebook/TikTok: caption / miễn trừ / credit + hashtag."""
    post = config.POST
    lines = [_clean(social.get("caption"))]
    if social.get("sensitive") and post.get("disclaimer"):
        lines.append(post["disclaimer"])
    tail = " ".join(x for x in [post.get("credit", ""), " ".join(clean_hashtags(social.get("hashtags")))] if x)
    if tail:
        lines.append(tail)
    return "\n".join(x for x in lines if x)


def clean_hashtags(tags) -> list[str]:
    """Tách, lọc ký tự lạ (vd chữ Trung lẫn vào), bỏ trùng."""
    out: list[str] = []
    for raw in tags or []:
        for part in re.split(r"[,#]+", str(raw)):
            t = re.sub(r"[^0-9A-Za-zÀ-ỹ_]", "", part)
            if len(t) >= 2 and t.lower() not in {x[1:] for x in out}:
                out.append("#" + _strip_accents(t).lower())
    return out[:5]


def social_text(social: dict | None) -> str:
    if not social:
        return ("(Chưa có gợi ý đăng bài cho kết quả này. Bấm 'Phân tích video' lại để tạo, "
                "kết quả cũ được phân tích trước khi có tính năng này.)")
    hooks = "\n".join(f"- {h}" for h in social.get("hook_ideas") or [])
    text = post_text(social)
    if hooks:
        text += "\n\n----- Ý tưởng hook thay thế (không dán) -----\n" + hooks
    return text
