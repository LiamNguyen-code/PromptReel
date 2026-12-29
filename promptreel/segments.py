"""Tách prompt theo đoạn ngắn (Veo 3 trên Google Flow tạo tối đa 8 giây mỗi clip).

Mỗi đoạn là một prompt đầy đủ (nhân vật, giọng, bối cảnh...) để tạo riêng rồi ghép lại;
từ đoạn 2 trở đi có câu nối mạch với đoạn trước. Không gọi API.
"""
from __future__ import annotations

import math
import re

from . import config, prompt_builder, textutil

MAX_SEGMENTS = 20  # 160 giây / 8 giây

CONT_VI = ("Tiếp nối liền mạch từ đoạn trước: giữ nguyên nhân vật, trang phục, giọng nói, bối cảnh và ánh sáng; "
           "bắt đầu đúng từ tư thế và vị trí ở cuối đoạn trước.")
CONT_EN = ("Seamlessly continue from the previous clip: keep the exact same character, outfit, voice, setting and "
           "lighting, starting from the final pose and position of the previous clip.")


# ---------- tách lời thoại ----------

def _sentences(text: str) -> list[str]:
    text = re.sub(r"\s+", " ", (text or "").strip())
    return [s for s in re.split(r"(?<=[.!?…])\s+", text) if s]


def _pieces(text: str, max_words: int) -> list[str]:
    """Câu -> các mảnh <= max_words: ưu tiên ngắt ở dấu chấm, rồi dấu phẩy, cuối cùng mới cắt theo chữ."""
    out = []
    for s in _sentences(text):
        if textutil.word_count(s) <= max_words:
            out.append(s)
            continue
        for clause in re.split(r"(?<=[,;:])\s+", s):
            words = clause.split()
            while len(words) > max_words:
                out.append(" ".join(words[:max_words]))
                words = words[max_words:]
            if words:
                out.append(" ".join(words))
    return out


def split_dialogue(text: str, max_words: int) -> list[str]:
    """Gom các mảnh liền nhau thành đoạn, mỗi đoạn tối đa max_words chữ."""
    max_words = max(5, int(max_words))
    parts, cur = [], []
    for p in _pieces(text, max_words):
        if cur and textutil.word_count(" ".join(cur + [p])) > max_words:
            parts.append(" ".join(cur))
            cur = []
        cur.append(p)
    if cur:
        parts.append(" ".join(cur))
    return parts


def split_even(text: str, n: int) -> list[str]:
    """Chia lời thoại thành đúng n phần gần bằng nhau, ngắt ở ranh giới câu/mảnh nếu được."""
    n = max(1, n)
    total = textutil.word_count(text)
    if not total:
        return [""] * n
    pieces = _pieces(text, max(3, math.ceil(total / n / 2)))  # mảnh nhỏ hơn 1/2 phần để cắt được cân
    cum, c = [], 0
    for p in pieces:
        c += textutil.word_count(p)
        cum.append(c)  # cum[i]: số chữ tính đến hết mảnh i
    cuts, prev = [], -1
    for k in range(1, n):  # chọn điểm cắt gần mốc total*k/n nhất, tăng dần, chừa đủ mảnh cho các phần sau
        hi = len(pieces) - 1 - (n - k)
        if hi <= prev:
            break
        best = min(range(prev + 1, hi + 1), key=lambda i: abs(cum[i] - total * k / n))
        cuts.append(best)
        prev = best
    parts, start = [], 0
    for cut in cuts + [len(pieces) - 1]:
        parts.append(" ".join(pieces[start:cut + 1]))
        start = cut + 1
    return parts + [""] * (n - len(parts))


# ---------- tách theo phân tích video ----------

def _duration(a: dict, info: dict | None) -> float:
    d = (info or {}).get("duration")
    if d:
        return float(d)
    ends = [float(x.get("end", 0) or 0) for x in (a.get("segments") or []) + (a.get("scenes") or [])]
    return max(ends) if ends else 0.0


def plan(a: dict, info: dict | None, seg_sec: float | None = None, dialogue: str = "") -> list[dict]:
    """Danh sách đoạn {start, end, action, camera, dialogue}, mỗi đoạn <= seg_sec giây."""
    seg_sec = float(seg_sec or config.CLIP_SEC)
    dur = _duration(a, info)
    raw = [s for s in (a.get("segments") or []) if isinstance(s, dict)]
    segs: list[dict] = []
    if raw:
        for s in raw:
            st, en = float(s.get("start", 0) or 0), float(s.get("end", 0) or 0)
            k = max(1, math.ceil((en - st) / seg_sec - 0.06))  # đoạn AI trả quá dài thì chia nhỏ tiếp
            lines = split_even(str(s.get("dialogue") or ""), k)
            for j in range(k):
                segs.append({"start": st + (en - st) * j / k, "end": st + (en - st) * (j + 1) / k,
                             "action": str(s.get("action") or ""), "camera": str(s.get("camera") or ""),
                             "dialogue": lines[j]})
    else:  # phân tích cũ chưa có 'segments': chia đều theo thời gian
        n = max(1, math.ceil(dur / seg_sec - 0.06)) if dur else 1
        lines = split_even(prompt_builder._dialogue(a), n)
        scenes = a.get("scenes") or []
        for j in range(n):
            st, en = dur * j / n, dur * (j + 1) / n
            desc = [str(x.get("description", "")) for x in scenes
                    if float(x.get("start", 0) or 0) < en and float(x.get("end", 0) or 0) > st]
            segs.append({"start": st, "end": en, "action": " ".join(desc) if len(scenes) > 1 else "",
                         "camera": "", "dialogue": lines[j]})
    segs = segs[:MAX_SEGMENTS]
    if (dialogue or "").strip():  # lời thoại mới do người dùng nhập: chia đều cho các đoạn
        for s, line in zip(segs, split_even(dialogue.strip(), len(segs))):
            s["dialogue"] = line
    return segs


def build(a: dict, target: str = "veo", platform: str = "none", info: dict | None = None,
          seg_sec: float | None = None, dialogue: str = "") -> list[dict]:
    """Mỗi đoạn một prompt đầy đủ. Trả về [{no, start, end, words, prompt}]."""
    segs = plan(a, info, seg_sec, dialogue)
    preset_ar = config.PLATFORMS.get(platform, {}).get("aspect_ratio")
    out = []
    for i, s in enumerate(segs, 1):
        sa = dict(a, scenes=[], dialogue=s["dialogue"])
        if s["action"]:
            sa["action"] = s["action"]
        if s["camera"]:
            sa["camera"] = s["camera"]
        if not s["dialogue"].strip():
            sa["dialogue"] = ""
        info_s = dict(info or {}, duration=round(s["end"] - s["start"], 1),
                      aspect_ratio=preset_ar or (info or {}).get("aspect_ratio"))
        # Gợi ý nền tảng (hook 1-3 giây đầu...) chỉ áp dụng cho đoạn đầu.
        p = prompt_builder.build(sa, target, platform if i == 1 else "none", info_s)["prompt"]
        if i > 1:
            p = CONT_VI + " " + p
        out.append({"no": i, "start": s["start"], "end": s["end"],
                    "words": textutil.word_count(s["dialogue"]), "prompt": p})
    return out


# ---------- tách prompt có sẵn (dán vào) ----------

def _is_english(prompt: str) -> bool:
    outside = re.sub(r"\{[^{}]*\}", " ", prompt or "")
    letters = [c for c in outside if c.isalpha()]
    return bool(letters) and sum(c.isascii() for c in letters) / len(letters) > 0.95


def fit_to_clip(prompt: str, clip_sec: float | None = None) -> str:
    """Prompt viết cho cả video -> dùng cho 1 đoạn: đổi độ dài thành độ dài clip,
    bỏ các dòng mốc thời gian 'Cảnh 1 (0.0s-4.0s): ...' của video gốc."""
    sec = f"{float(clip_sec or config.CLIP_SEC):g}"
    p = re.sub(r"(?im)^\s*(?:cảnh|scene)\s+\d+\s*\(\s*[\d.,]+\s*s?\s*-\s*[\d.,]+\s*s\s*\).*(?:\n|$)", "", prompt)
    p = re.sub(r"(?i)(độ dài(?: khoảng| tầm| chừng)?\s*)\d+(?:[.,]\d+)?(\s*giây)", rf"\g<1>{sec}\2", p)
    p = re.sub(r"(?i)\b((?:duration|length)\b[^\n,;]{0,25}?)\d+(?:\.\d+)?(\s*(?:seconds?|secs?|s)\b)",
               rf"\g<1>{sec}\2", p)
    p = re.sub(r"(?i)\b\d+(?:\.\d+)?(-second\b)", rf"{sec}\1", p)
    p = re.sub(r"\b([Aa]) (8|11|18|80)(-second)", r"\1n \2\3", p)  # "A 8-second" -> "An 8-second"
    return re.sub(r"\n{3,}", "\n\n", p).strip()


def split_prompt(prompt: str, max_words: int) -> list[dict]:
    """Prompt có lời thoại dài trong { } -> nhiều prompt, mỗi prompt một phần lời thoại."""
    prompt = (prompt or "").strip()
    d = textutil.dialogue_of(prompt)
    if not d:
        raise ValueError("Không thấy lời thoại trong ngoặc { }. Đặt lời thoại vào { } để tách.")
    parts = split_dialogue(d, max_words)
    if len(parts) > 1:  # cùng số đoạn nhưng chia đều hơn (tránh đoạn cuối quá ngắn), miễn không vượt max_words
        even = [x for x in split_even(d, len(parts)) if x.strip()]
        if len(even) == len(parts) and all(textutil.word_count(x) <= max_words for x in even):
            parts = even
    if len(parts) > MAX_SEGMENTS:
        raise ValueError(f"Lời thoại cần {len(parts)} đoạn, nhiều hơn mức tối đa {MAX_SEGMENTS}. "
                         "Tăng số chữ mỗi đoạn hoặc rút ngắn lời thoại.")
    cont = CONT_EN if _is_english(prompt) else CONT_VI
    base = fit_to_clip(prompt) if len(parts) > 1 else prompt
    out = []
    for i, part in enumerate(parts, 1):
        p = textutil.set_dialogue(base, part)
        if i > 1:
            p = cont + " " + p
        out.append({"no": i, "start": None, "end": None, "words": textutil.word_count(part), "prompt": p})
    return out


def join_for_translation(items: list[dict]) -> str:
    return "\n@@@@@\n".join(x["prompt"] for x in items)


def split_translation(text: str, n: int) -> list[str]:
    parts = [p.strip() for p in re.split(r"\n?\s*@@@@@\s*\n?", text or "")]
    return parts if len(parts) == n else []
