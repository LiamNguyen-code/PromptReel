"""Xử lý lời thoại trong prompt: lời thoại nằm trong ngoặc { }."""
from __future__ import annotations

import re

WORDS_PER_SEC = 2.5  # tốc độ Veo đọc tiếng Việt thong thả; clip 8 giây ~ 20 chữ (đọc kịp, không mất chữ)

# Nhãn "Đoạn 1", "Đoạn 2:"... AI hay đặt trước từng khối { } khi chia lời thoại.
_SEG_LABEL = r"(?:(?:Đoạn|đoạn|ĐOẠN|Part|part|Segment|segment)\s*\d+\s*[:.\-–]?\s*)?"


def max_words(clip_sec: float) -> int:
    return int(round(float(clip_sec) * WORDS_PER_SEC))


def dialogue_of(prompt: str) -> str:
    """Lời thoại = nội dung các khối { } (nhiều khối thì nối lại theo thứ tự)."""
    parts = [m.strip() for m in re.findall(r"\{([^{}]+)\}", prompt or "") if m.strip()]
    return " ".join(parts)


def word_count(text: str) -> int:
    return len(re.findall(r"\w+", text or ""))


def set_dialogue(prompt: str, dialogue: str) -> str:
    """Đặt lời thoại vào khối { } đầu tiên, xoá các khối còn lại (và nhãn "Đoạn N" đi kèm)."""
    if not dialogue_of(prompt):
        return prompt
    out, seen, pos = [], False, 0
    for m in re.finditer(_SEG_LABEL + r"\{[^{}]+\}", prompt):
        out.append(prompt[pos:m.start()])
        if not seen:
            out.append("{" + dialogue.strip() + "}")
            seen = True
        pos = m.end()
    out.append(prompt[pos:])
    text = "".join(out)
    text = re.sub(r"\}\s+([.,;])", r"}\1", text)
    return re.sub(r"[ \t]{2,}", " ", text)
