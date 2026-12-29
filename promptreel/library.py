"""Kho prompt: đọc dữ liệu Google Flow (Google Takeout) + nhân bản prompt tương tự, không trùng.

- Đọc JSON, lọc trùng, chọn mẫu, kiểm tra trùng: chạy trên máy, KHÔNG tốn token.
- Chỉ bước viết nội dung mới gọi Gemini (1 lượt cho tối đa 10-20 prompt, chỉ gửi chữ).
- Prompt nhân bản lưu vào bảng `library` (history.db) nên lần sau không bị lặp lại.
"""
from __future__ import annotations

import difflib
import os
import hashlib
import json
import random
import re
from datetime import datetime
from pathlib import Path

from . import analyzer, config, history, segments, textutil

FLOW_DIR = Path(os.getenv("FLOW_DIR") or (config.ROOT / "media_google_flow"))
SIMILAR = 0.8           # lời thoại giống hơn mức này coi là trùng
AVOID_LIST = 80         # số lời thoại gần nhất gửi kèm để AI tránh lặp (giới hạn token)
BATCH_FULL = 10         # đổi cả cảnh: mỗi lượt gọi viết 10 prompt đầy đủ
BATCH_DIALOGUE = 20     # chỉ đổi lời thoại: mỗi lượt gọi viết 20 lời thoại (rất ít token)

_SCHEMA = """CREATE TABLE IF NOT EXISTS library (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    key TEXT UNIQUE,
    source TEXT,
    media_id TEXT,
    title TEXT,
    model TEXT,
    created_at TEXT,
    prompt TEXT,
    dialogue TEXT,
    sign TEXT,  -- cột cũ, không còn dùng (giữ để tương thích dữ liệu đã có)
    parent_ids TEXT,
    rating INTEGER DEFAULT 0,
    used INTEGER DEFAULT 0
)"""

COLS = ["id", "source", "title", "model", "created_at", "prompt", "dialogue", "parent_ids", "rating", "used"]


class LibraryError(RuntimeError):
    pass


def _conn():
    c = history._conn()
    c.execute(_SCHEMA)
    cols = {r[1] for r in c.execute("PRAGMA table_info(library)")}
    if "segments" not in cols:
        c.execute("ALTER TABLE library ADD COLUMN segments TEXT")  # các đoạn 8 giây (JSON) khi video dài
    if "social" not in cols:
        c.execute("ALTER TABLE library ADD COLUMN social TEXT")  # gợi ý đăng bài TikTok/Facebook (JSON)
    if "project" not in cols:
        c.execute("ALTER TABLE library ADD COLUMN project TEXT")  # project trên Flow = 1 video (nhiều đoạn)
    return c


DATE_RULE = "Nội dung MỚI: đổi ngày/tháng, sự việc, chi tiết, lời khuyên... Không chép câu nào của mẫu, các ý không trùng nhau."
DATE_RULE_NONE = ("Nội dung MỚI: đổi sự việc, chi tiết, lời khuyên... Không chép câu nào của mẫu, các ý không trùng nhau. "
                  "TUYỆT ĐỐI KHÔNG nói ngày/tháng/năm cụ thể (âm hay dương): không 'ngày 15', 'mùng 3', 'tháng 10', "
                  "'rằm', '15/8'... Mẫu có ngày thì bỏ phần đó; chỉ dùng cách nói chung như 'sắp tới', 'thời gian này', "
                  "'cuối năm'.")
DEFAULT_CLONE_SEC = 15  # Kho prompt: độ dài mặc định khi nhân bản (1 prompt, không tách)
WORDS_PER_SEC_CLONE = 39 / 15  # 15 giây ~ 39 chữ


def words_per_clip() -> int:
    """Số chữ lời thoại tối đa cho 1 clip: Veo phải đọc hết trong clip, không bị cắt chữ.
    Đặt WORDS_PER_CLIP trong .env để đổi; mặc định ~2.5 chữ/giây (clip 8 giây ~ 20 chữ).
    Prompt cũ trên Flow ngắn hơn mức này thì theo prompt cũ."""
    env = os.getenv("WORDS_PER_CLIP", "").strip()
    if env.isdigit() and int(env) > 0:
        return int(env)
    cap = textutil.max_words(config.CLIP_SEC)
    with _conn() as c:
        ws = sorted(textutil.word_count(r[0]) for r in c.execute(
            "SELECT dialogue FROM library WHERE source = 'flow' AND dialogue != ''"))
    return min(ws[len(ws) // 2], cap) if len(ws) >= 5 else cap


def clips_for(video_sec) -> int:
    try:
        sec = float(video_sec or 0)
    except (TypeError, ValueError):
        sec = 0
    return max(1, min(segments.MAX_SEGMENTS, -(-int(round(sec * 10)) // int(config.CLIP_SEC * 10)))) if sec else 1


def make_segments(base_prompt: str, dialogue: str, clips: int, wpc: int) -> list[str]:
    """Cắt lời thoại thành các đoạn vừa 1 clip (ở cuối câu), mỗi đoạn một prompt; từ đoạn 2 có câu nối tiếp
    để dùng Extend trên Flow. Lời thoại ngắn (vừa 1 clip) thì trả về 1 prompt."""
    words = textutil.word_count(dialogue)
    if clips > 1:
        parts = [x for x in segments.split_even(dialogue, clips) if x.strip()]
    elif words > wpc * 1.15:  # dài quá 1 clip: chia đều thành số đoạn cần thiết
        parts = [x for x in segments.split_even(dialogue, -(-words // wpc)) if x.strip()]
    else:
        return [textutil.set_dialogue(base_prompt, dialogue)]
    if len(parts) <= 1:
        return [textutil.set_dialogue(base_prompt, dialogue)]
    base = segments.fit_to_clip(base_prompt)
    cont = segments.CONT_EN if segments._is_english(base_prompt) else segments.CONT_VI
    return [(cont + " " if i else "") + textutil.set_dialogue(base, part) for i, part in enumerate(parts)]


def _key(prompt: str) -> str:
    return hashlib.sha1(re.sub(r"\s+", " ", prompt.strip()).encode()).hexdigest()


def _norm(d: str) -> str:
    d = (d or "").lower()
    return re.sub(r"\W+", " ", d).strip()


# ---------- đọc Google Takeout ----------

def scan(folder: str | Path | None = None) -> dict:
    """Đọc mọi file .json (kể cả thư mục con), lấy prompt, bỏ trùng. Chạy lại chỉ thêm prompt mới."""
    folder = Path(folder or FLOW_DIR)
    if not folder.is_dir():
        raise LibraryError(f"Không thấy thư mục {folder}. Giải nén Google Takeout (Flow) vào đó.")
    files = found = added = 0
    with _conn() as c:
        # Chỉ INSERT prompt mới: INSERT OR IGNORE vẫn "tiêu" số ID nên mỗi lần đọc lại ID nhảy rất xa.
        known = {k: proj for k, proj in c.execute("SELECT key, project FROM library")}
        for f in folder.rglob("*.json"):
            files += 1
            try:
                data = json.loads(f.read_text(encoding="utf-8-sig"))
            except (OSError, ValueError):
                continue
            entries = data.get("mediaEntries") if isinstance(data, dict) else None
            for e in entries or []:
                p = ((e.get("generationInputs") or {}).get("prompt") or "").strip()
                if not p:
                    continue
                found += 1
                key = _key(p)
                if key in known:
                    if known[key] is None and e.get("projectId"):  # kho cũ chưa có cột project: bổ sung
                        c.execute("UPDATE library SET project = ? WHERE key = ?", (e.get("projectId"), key))
                        known[key] = e.get("projectId")
                    continue
                d = textutil.dialogue_of(p)
                c.execute(
                    "INSERT INTO library (key, source, media_id, title, model, created_at, prompt, "
                    "dialogue, project) VALUES (?, 'flow', ?, ?, ?, ?, ?, ?, ?)",
                    (key, e.get("mediaId"), e.get("mediaTitle"), e.get("modelName"),
                     str(e.get("createdAt") or "")[:19], p, d, e.get("projectId")))
                known[key] = e.get("projectId")
                added += 1
    return {"files": files, "prompts": found, "added": added, "total": count()}


def count(source: str | None = None) -> int:
    with _conn() as c:
        if source:
            return c.execute("SELECT COUNT(*) FROM library WHERE source = ?", (source,)).fetchone()[0]
        return c.execute("SELECT COUNT(*) FROM library").fetchone()[0]


def items(view: str = "all", limit: int = 500) -> list[dict]:
    q = f"SELECT {', '.join(COLS)} FROM library"
    where = {"flow": " WHERE source = 'flow'", "clone": " WHERE source = 'clone'",
             "batch": " WHERE source = 'batch'",
             "good": " WHERE rating > 0", "bad": " WHERE rating < 0"}.get(view, "")
    with _conn() as c:
        rows = c.execute(q + where + " ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [dict(zip(COLS, r)) for r in rows]


def get(ids: list[int]) -> list[dict]:
    if not ids:
        return []
    with _conn() as c:
        rows = c.execute(f"SELECT {', '.join(COLS)} FROM library WHERE id IN ({','.join('?' * len(ids))})",
                         ids).fetchall()
    by_id = {r[0]: dict(zip(COLS, r)) for r in rows}
    return [by_id[i] for i in ids if i in by_id]


def rate(ids: list[int], value: int) -> int:
    with _conn() as c:
        return c.execute(f"UPDATE library SET rating = ? WHERE id IN ({','.join('?' * len(ids))})",
                         [value, *ids]).rowcount if ids else 0


def parse_ids(text: str) -> list[int]:
    return [int(x) for x in re.findall(r"\d+", text or "")]


# ---------- chọn mẫu ----------

MAX_VIDEO_PARTS = 8  # một video nối dài hơn mức này coi như nhận diện sai -> dùng riêng đoạn đó

_NUMW = r"(?:một|hai|ba|bốn|tư|năm|sáu|bảy|tám|chín|mười|mươi|giêng|chạp|rằm)"
# Ngày/tháng cụ thể: 'ngày 15', 'mùng 3', 'mồng một', 'tháng 10', 'tháng Giêng', 'rằm', '15/8', 'năm 2026'.
# Không bắt 'ngày mai', 'tháng này', 'ngày một tốt hơn'.
DATE_RE = re.compile(
    rf"(?i)(?<!\w)(?:ngày\s+(?:\d+|mười|hai\s+mươi|ba\s+mươi|rằm)"
    rf"|(?:mùng|mồng)\s+(?:\d+|{_NUMW})"
    rf"|tháng\s+(?:\d+|giêng|chạp|{_NUMW}(?:\s+(?:âm|dương))?(?=[\s,.!?]|$))"
    rf"|rằm|\d{{1,2}}\s*/\s*\d{{1,2}}|năm\s+\d{{4}})(?!\w)")


def has_date(dialogue: str) -> bool:
    """Lời thoại có nhắc ngày/tháng cụ thể (âm hoặc dương)."""
    return bool(DATE_RE.search(dialogue or ""))


def series(row: dict) -> list[dict]:
    """Các đoạn của cùng 1 video (cùng project trên Flow), theo thứ tự tạo. Project quá nhiều đoạn
    (nhiều khả năng chứa nhiều video khác nhau) thì chỉ dùng riêng đoạn đó."""
    with _conn() as c:
        proj = c.execute("SELECT project FROM library WHERE id = ?", (row["id"],)).fetchone()
        if not proj or not proj[0] or row.get("source") != "flow":
            return [row]
        rows = [dict(zip(COLS, r)) for r in c.execute(
            f"SELECT {', '.join(COLS)} FROM library WHERE project = ? AND source = 'flow' AND dialogue != '' "
            "ORDER BY created_at, id", (proj[0],)).fetchall()]
    uniq, seen = [], set()
    for r in rows:  # bỏ các lần tạo lại cùng lời thoại (kể cả bản sửa nhẹ)
        n = _norm(r["dialogue"])
        if n in seen or any(difflib.SequenceMatcher(None, n, s).ratio() > 0.85 for s in seen):
            continue
        seen.add(n)
        uniq.append(r)
    me = _norm(row["dialogue"])
    found = any(_norm(r["dialogue"]) == me or difflib.SequenceMatcher(None, _norm(r["dialogue"]), me).ratio() > 0.85
                for r in uniq)
    return uniq if found and len(uniq) <= MAX_VIDEO_PARTS else [row]


def pick_seeds(k: int = 4, ids: list[int] | None = None) -> list[dict]:
    """Bạn chọn ID thì dùng đúng các ID đó; không thì tự chọn: ưu tiên ⭐, ít dùng làm mẫu, khác nhau nhiều."""
    if ids:
        seeds = get(ids)
        if not seeds:
            raise LibraryError("Không tìm thấy ID mẫu nào trong kho.")
        return seeds
    with _conn() as c:
        rows = [dict(zip(COLS, r)) for r in c.execute(
            f"SELECT {', '.join(COLS)} FROM library WHERE rating >= 0 AND dialogue != '' "
            "AND (source = 'flow' OR rating > 0)").fetchall()]
    if not rows:
        raise LibraryError("Kho chưa có prompt. Bấm 'Đọc thư mục Flow' trước.")
    random.shuffle(rows)
    rows.sort(key=lambda r: (-r["rating"], r["used"]))
    pool, chosen = rows[: max(k * 5, 20)], []
    for r in pool:  # tham lam: lấy mẫu khác các mẫu đã chọn
        if all(difflib.SequenceMatcher(None, _norm(r["dialogue"]), _norm(s["dialogue"])).ratio() < 0.6
               for s in chosen):
            chosen.append(r)
        if len(chosen) == k:
            break
    return chosen or pool[:k]


# ---------- nhân bản ----------

def _is_dup(d: str, existing: list[str]) -> bool:
    n = _norm(d)
    if not n:
        return True
    for e in existing:
        sm = difflib.SequenceMatcher(None, n, e)
        if sm.real_quick_ratio() > SIMILAR and sm.quick_ratio() > SIMILAR and sm.ratio() > SIMILAR:
            return True
    return False


def is_english(prompt: str) -> bool:
    """Phần mô tả (ngoài { }) phải là tiếng Anh như mẫu Flow (cho phép vài chữ Việt như áo bà ba)."""
    outside = re.sub(r"\{[^{}]*\}", " ", prompt or "")
    letters = [c for c in outside if c.isalpha()]
    return bool(letters) and sum(c.isascii() for c in letters) / len(letters) > 0.9


def flow_examples(k: int = 3) -> str:
    """Vài prompt thật trên Flow (tiếng Anh) làm khuôn mẫu: template, câu khóa camera/giọng, kiểu video."""
    try:
        seeds = pick_seeds(k)
    except LibraryError:
        return ""
    return "\n\n".join(f"MẪU {i + 1}:\n{s['prompt']}" for i, s in enumerate(seeds))


# ---------- gợi ý đăng bài (TikTok/Facebook) ----------

_S = {"type": "string"}
SOCIAL_SCHEMA = {"type": "object", "required": ["caption", "hashtags", "hook_ideas", "sensitive"], "properties": {
    "caption": _S, "sensitive": {"type": "boolean"},
    "hashtags": {"type": "array", "items": _S, "minItems": config.POST.get("hashtags_min", 2),
                 "maxItems": config.POST.get("hashtags_max", 4)},
    "hook_ideas": {"type": "array", "items": _S, "minItems": 1, "maxItems": 2}}}
SOCIAL_RULE = ("- social: gợi ý đăng bài TikTok/Facebook cho video đó. caption: MỘT dòng ngắn (tối đa 10 chữ) gọi "
               "thẳng đúng nhóm người xem (vd 'Dân văn phòng, đừng lướt qua'), không hashtag, không emoji. "
               f"hashtags: {config.POST.get('hashtags_min', 2)}-{config.POST.get('hashtags_max', 4)} cái, 1 chủ đề "
               "chung (vd #meohay) + đối tượng cụ thể (vd #danvanphong), viết thường, không dấu, không dấu cách. "
               "sensitive: true nếu nội dung mang tính dự đoán/chiêm nghiệm, không kiểm chứng được. hook_ideas: 1-2 ý hook thay thế cho "
               "1-3 giây đầu.")


def _clean_social(x) -> dict | None:
    if not isinstance(x, dict) or not str(x.get("caption") or "").strip():
        return None
    return {"caption": str(x["caption"]).strip(), "sensitive": bool(x.get("sensitive")),
            "hashtags": [str(h) for h in x.get("hashtags") or []],
            "hook_ideas": [str(h) for h in x.get("hook_ideas") or []]}


def social_of(row_id: int) -> dict | None:
    with _conn() as c:
        r = c.execute("SELECT social FROM library WHERE id = ?", (int(row_id),)).fetchone()
    try:
        return json.loads(r[0]) if r and r[0] else None
    except ValueError:
        return None


def social_block(rows: list[dict]) -> str:
    """Bài đăng cho nhiều prompt, mỗi cái một khối có ID."""
    from . import prompt_builder
    out = []
    for r in rows:
        soc = r.get("social")
        head = f"===== #{r['id']} ====="
        out.append(head + "\n" + (prompt_builder.social_text(soc) if soc else "(chưa có gợi ý đăng bài)"))
    return "\n\n".join(out)


def make_social(ids: list[int], api_key: str, usage_out: list | None = None) -> dict[int, dict]:
    """Viết gợi ý đăng bài cho các prompt chưa có (1 lượt gọi cho tối đa 20 prompt). Lưu vào kho."""
    rows = [r for r in get(ids) if r.get("dialogue")]
    if not rows:
        raise LibraryError("Prompt này không có lời thoại để viết gợi ý đăng bài.")
    client = analyzer._client(api_key)
    kid = history.key_id(api_key)
    done: dict[int, dict] = {}
    for i in range(0, len(rows), 20):
        chunk = rows[i:i + 20]
        system = ("Bạn là người quản lý kênh video ngắn trên TikTok và Facebook. Với mỗi video "
                  "(cho bằng lời thoại), viết gợi ý đăng bài.\n" + SOCIAL_RULE + "\nTrả về JSON.")
        user = "\n".join(f"{j + 1}. {r['dialogue']}" for j, r in enumerate(chunk))
        schema = {"type": "object", "required": ["items"], "properties": {"items": {
            "type": "array", "minItems": len(chunk), "maxItems": len(chunk), "items": SOCIAL_SCHEMA}}}
        cfg = analyzer._gen_config(max_output_tokens=8192, system_instruction=system,
                                   response_mime_type="application/json", response_json_schema=schema)
        try:
            resp = analyzer._generate(client, kid, "social", user, cfg, usage_out)
            got = analyzer.parse_json(resp.text).get("items") or []
        except analyzer.AnalyzerError:
            raise
        except Exception as e:
            raise LibraryError("Lỗi viết gợi ý đăng bài: " + analyzer.api_error_text(e)) from e
        with _conn() as c:
            for r, it in zip(chunk, got):
                soc = _clean_social(it)
                if soc:
                    c.execute("UPDATE library SET social = ? WHERE id = ?",
                              (json.dumps(soc, ensure_ascii=False), r["id"]))
                    done[r["id"]] = soc
    return done


def clone(n: int, api_key: str, *, seed_ids: list[int] | None = None, full: bool = False,
          context: str = "", video_sec=None, progress=None,
          usage_out: list | None = None, no_date: bool = False) -> dict:
    """Nhân bản n prompt. no_date=True: lời thoại không nhắc ngày/tháng cụ thể (bản nào còn ngày bị loại). full=False: giữ cảnh của mẫu, chỉ viết lời thoại mới.
    video_sec: độ dài video mong muốn (để trống = DEFAULT_CLONE_SEC). Luôn ra MỘT prompt, không tách đoạn;
    số chữ lời thoại tối đa = video_sec * WORDS_PER_SEC_CLONE (15 giây ~ 39 chữ).
    Trả về {rows, warnings, seeds, clips, wpc}."""
    n = max(1, min(int(n), 50))
    seeds = pick_seeds(4, seed_ids)
    kid = history.key_id(api_key)
    with _conn() as c:
        existing = [_norm(r[0]) for r in c.execute("SELECT dialogue FROM library WHERE dialogue != ''")]
        recent = [r[0] for r in c.execute(
            "SELECT dialogue FROM library WHERE dialogue != '' ORDER BY id DESC LIMIT ?", (AVOID_LIST,))]
    try:
        sec = float(video_sec or 0) or DEFAULT_CLONE_SEC
    except (TypeError, ValueError):
        sec = DEFAULT_CLONE_SEC
    wpc = max(5, round(sec * WORDS_PER_SEC_CLONE))  # số chữ tối đa cho cả video (1 prompt)
    # Mỗi mẫu -> cả video của nó (các đoạn cùng project). Bỏ mẫu trùng video.
    videos, seen_first = [], set()
    for s in seeds:
        ser = series(s)
        if ser[0]["id"] not in seen_first:
            seen_first.add(ser[0]["id"])
            videos.append(ser)
    vclips = [1 for _ in videos]  # luôn 1 prompt, không tách đoạn
    rewrite = full
    # lời thoại càng dài thì mỗi lượt gọi viết ít cái hơn (giữ output vừa phải)
    batch_size = max(2, BATCH_FULL // max(vclips)) if rewrite else max(3, BATCH_DIALOGUE // max(vclips))
    results, warns, rounds, dropped = [], [], 0, {}
    client = analyzer._client(api_key)

    while len(results) < n and rounds < -(-n // batch_size) + 1:
        rounds += 1
        k = min(batch_size, n - len(results))
        if progress:
            progress(f"AI đang viết {len(results) + 1}-{len(results) + k}/{n}...")
        seed_text = "\n\n".join(
            f"MẪU {i + 1} (video {len(v)} đoạn x {config.CLIP_SEC:g} giây):\n{v[0]['prompt']}"
            + (f"\nLỜI THOẠI ĐẦY ĐỦ CỦA VIDEO NÀY: {' '.join(x['dialogue'] for x in v)}" if len(v) > 1 else "")
            for i, v in enumerate(videos))
        assign = [(len(results) + j) % len(videos) for j in range(k)]  # cái thứ j dùng mẫu nào
        if full:
            task = ("Viết PROMPT ĐẦY ĐỦ mới: giữ đúng cấu trúc, văn phong tiếng Anh, các câu khóa camera/giọng, "
                    "nhân vật như mẫu; đổi hành động, bối cảnh và lời thoại trong { }. Lời thoại tiếng Việt.")
        else:
            task = ("Chỉ viết LỜI THOẠI mới (tiếng Việt) để thay vào phần { } của một mẫu; cảnh giữ nguyên nên lời "
                    "thoại phải hợp với hành động và giọng điệu của mẫu đó. Mỗi cái dùng đúng mẫu được giao (seed).")
        system = f"""Bạn là biên kịch cho kênh video ngắn. Dưới đây là các prompt Veo mẫu của kênh:

{seed_text}

Nhiệm vụ: {task}
Quy tắc:
- Độ dài lời thoại: KHÔNG VƯỢT số chữ ghi cho từng cái (video {sec:g} giây TỐI ĐA {wpc} chữ để đọc kịp, không bị cắt chữ), kể cả khi mẫu dài hơn hay mẫu gồm nhiều đoạn; câu ngắn gọn; cùng giọng văn, cách xưng hô như mẫu.
- Viết MỘT bài nói liền mạch gồm vài câu ngắn; câu đầu tiên là hook gọi đúng nhóm người xem như mẫu.
- {DATE_RULE_NONE if no_date else DATE_RULE}
- Prompt viết bằng tiếng Anh y như mẫu (chỉ lời thoại trong {{ }} là tiếng Việt).
- Prompt chỉ có ĐÚNG MỘT cặp ngoặc {{ }} chứa toàn bộ lời thoại; KHÔNG chia 'Đoạn 1 {{...}} Đoạn 2 {{...}}' (app tự tách đoạn). Lời thoại kết thúc bằng câu trọn ý, không bỏ dở.
- Không emoji, không hashtag; lời thoại không chứa dấu ngoặc nhọn.
- summary: tóm tắt nội dung bằng tiếng Việt tối đa 12 chữ.
{SOCIAL_RULE}{chr(10) + '- Ngữ cảnh thêm của người dùng: ' + context.strip()[:500] if (context or '').strip() else ''}
Trả về JSON."""
        user = [f"Viết {k} cái. Yêu cầu từng cái:"]
        for j in range(k):
            cl = vclips[assign[j]]
            user.append(f"{j + 1}. seed={assign[j] + 1}; video {sec:g} giây, {wpc * cl - 2}-{wpc * cl} chữ (không hơn).")
        avoid = recent + [r["dialogue"] for r in results]
        if avoid:
            user.append("ĐÃ CÓ, không được lặp lại ý:\n" + "\n".join(
                "- " + " ".join(d.split()[:14]) for d in avoid[-AVOID_LIST:]))
        item = {"summary": {"type": "string"}, "dialogue": {"type": "string"}}
        item["social"] = SOCIAL_SCHEMA
        if rewrite:
            item["prompt"] = {"type": "string"}
        if not full:
            item["seed"] = {"type": "integer", "minimum": 1, "maximum": len(videos)}
        schema = {"type": "object", "required": ["items"], "properties": {"items": {
            "type": "array", "minItems": k, "maxItems": k,
            "items": {"type": "object", "properties": item, "required": list(item)}}}}
        cfg = analyzer._gen_config(max_output_tokens=32768, system_instruction=system,
                                   response_mime_type="application/json", response_json_schema=schema,
                                   temperature=1.0)
        try:
            resp = analyzer._generate(client, kid, "clone", "\n\n".join(user), cfg, usage_out)
            got = analyzer.parse_json(resp.text).get("items") or []
        except analyzer.AnalyzerError as e:
            warns.append(f"Dừng sớm: {e}")
            break
        except ValueError as e:
            warns.append(f"Một lượt trả về JSON lỗi, đã bỏ qua: {e}")
            continue
        except Exception as e:
            warns.append("Dừng sớm: " + analyzer.api_error_text(e))
            break

        for j, it in enumerate(got):
            d = str(it.get("dialogue") or "").strip().strip("{}").strip()
            limit_cl = vclips[assign[j] if j < len(assign) else 0]
            if textutil.word_count(d) > wpc * limit_cl * 1.1:
                dropped["lời thoại quá dài, đọc không kịp"] = dropped.get("lời thoại quá dài, đọc không kịp", 0) + 1
                continue
            if no_date and has_date(d):
                dropped["còn nhắc ngày/tháng cụ thể"] = dropped.get("còn nhắc ngày/tháng cụ thể", 0) + 1
                continue
            if _is_dup(d, existing):
                dropped["trùng lời thoại đã có"] = dropped.get("trùng lời thoại đã có", 0) + 1
                continue
            v = videos[assign[j] if j < len(assign) else 0]
            cl = vclips[assign[j] if j < len(assign) else 0]
            if full:
                p = str(it.get("prompt") or "").strip()
                if not textutil.dialogue_of(p):
                    dropped["prompt thiếu lời thoại { }"] = dropped.get("prompt thiếu lời thoại { }", 0) + 1
                    continue
                p = textutil.set_dialogue(p, d)
                if not is_english(p):
                    dropped["prompt không viết bằng tiếng Anh như mẫu"] = dropped.get(
                        "prompt không viết bằng tiếng Anh như mẫu", 0) + 1
                    continue
            else:
                p = textutil.set_dialogue(v[0]["prompt"], d)
            parents = [x["id"] for x in v]
            existing.append(_norm(d))
            results.append({"prompt": p, "dialogue": d, "social": _clean_social(it.get("social")),
                            "summary": str(it.get("summary") or ""), "parents": parents,
                            "segments": [p]})  # 1 prompt duy nhất, không tách đoạn

    saved = _save(results)
    with _conn() as c:  # đếm số lần dùng làm mẫu để lần sau ưu tiên mẫu khác
        c.executemany("UPDATE library SET used = used + 1 WHERE id = ?", [(s["id"],) for s in seeds])
    if dropped:
        warns.append("Đã loại: " + ", ".join(f"{v} cái {k}" for k, v in dropped.items()) + ".")
    if len(saved) < n:
        warns.append(f"Mới tạo được {len(saved)}/{n} prompt (một số bị loại vì trùng hoặc lỗi). Bấm nhân bản lại để thêm.")
    return {"rows": saved, "warnings": warns, "seeds": [v[0] for v in videos], "wpc": wpc,
            "auto_len": False, "sec": sec}


SOURCE_LABEL = {"flow": "Flow", "clone": "Nhân bản", "batch": "Hàng loạt"}


def recent_dialogues(limit: int = AVOID_LIST) -> list[str]:
    """Lời thoại gần nhất trong kho (mọi nguồn) để AI tránh lặp ý."""
    with _conn() as c:
        return [r[0] for r in c.execute(
            "SELECT dialogue FROM library WHERE dialogue != '' ORDER BY id DESC LIMIT ?", (limit,))]


def all_dialogues_norm() -> list[str]:
    with _conn() as c:
        return [_norm(r[0]) for r in c.execute("SELECT dialogue FROM library WHERE dialogue != ''")]


def is_dup(d: str, existing: list[str]) -> bool:
    return _is_dup(d, existing)


def save_batch(rows: list[dict]) -> int:
    """Lưu kết quả tab Hàng loạt vào kho (source='batch') để lần sau không tạo trùng."""
    now = datetime.now().isoformat(timespec="seconds")
    n = 0
    with _conn() as c:
        for r in rows:
            cur = c.execute(
                "INSERT OR IGNORE INTO library (key, source, title, model, created_at, prompt, dialogue, "
                "parent_ids, segments, social) VALUES (?, 'batch', ?, '', ?, ?, ?, '[]', '[]', ?)",
                (_key(r["prompt"]), (r.get("topic") or "")[:80], now, r["prompt"], r["dialogue"],
                 json.dumps(r["social"], ensure_ascii=False) if r.get("social") else None))
            if cur.rowcount:
                r["id"] = cur.lastrowid
                n += 1
    return n


def _save(results: list[dict]) -> list[dict]:
    out = []
    now = datetime.now().isoformat(timespec="seconds")
    with _conn() as c:
        for r in results:
            cur = c.execute(
                "INSERT OR IGNORE INTO library (key, source, title, model, created_at, prompt, dialogue, "
                "parent_ids, segments, social) VALUES (?, 'clone', ?, '', ?, ?, ?, ?, ?, ?)",
                (_key(r["prompt"]), r["summary"][:80], now, r["prompt"], r["dialogue"],
                 json.dumps(r["parents"]), json.dumps(r.get("segments") or [], ensure_ascii=False),
                 json.dumps(r["social"], ensure_ascii=False) if r.get("social") else None))
            if cur.rowcount:
                out.append(dict(r, id=cur.lastrowid))
    return out


def to_csv(rows: list[dict], path: str) -> None:
    """Mỗi đoạn một dòng (dễ copy từng đoạn vào Flow). UTF-8 có BOM để Excel hiện đúng tiếng Việt."""
    import csv
    from . import prompt_builder
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["ID", "Đoạn", "Tổng số đoạn", "Cách tạo trên Flow", "Số chữ", "Lời thoại", "Prompt",
                    "Từ mẫu", "Bài đăng (TikTok/Facebook)"])
        for r in rows:
            segs = r.get("segments") or [r["prompt"]]
            for k, s in enumerate(segs, 1):
                d = textutil.dialogue_of(s)
                w.writerow([r["id"], k, len(segs), "Tạo mới" if k == 1 else "Extend",
                            textutil.word_count(d), d, s, ", ".join(f"#{x}" for x in r.get("parents") or []),
                            prompt_builder.post_text(r["social"]) if k == 1 and r.get("social") else ""])


def to_text(rows: list[dict]) -> str:
    blocks = []
    for r in rows:
        head = f"===== #{r['id']}"
        segs = r.get("segments") or [r["prompt"]]
        if len(segs) == 1:
            blocks.append(f"{head} =====\n{segs[0]}")
        else:
            blocks.append(f"{head} ({len(segs)} đoạn, nối bằng Extend trên Flow) =====\n" + "\n\n".join(
                f"--- Đoạn {i}/{len(segs)}{' (Extend)' if i > 1 else ''} ---\n{s}" for i, s in enumerate(segs, 1)))
        if r.get("social"):
            from . import prompt_builder
            blocks[-1] += "\n\n--- Gợi ý đăng bài (TikTok/Facebook) ---\n" + prompt_builder.post_text(r["social"])
    return "\n\n\n".join(blocks) + "\n"


# ---------- danh sách: tìm kiếm, lọc, phân trang ----------

def _fold(s: str) -> str:
    """Bỏ dấu + chữ thường để tìm kiếm ('Tiếng Việt' khớp 'tieng viet')."""
    from .prompt_builder import _strip_accents
    return re.sub(r"\s+", " ", _strip_accents(s or "").lower()).strip()


def search(query: str = "", view: str = "all", page: int = 1, size: int = 20) -> dict:
    """Trả về {rows, total, page, pages}. Mới nhất lên trên. Tìm trong lời thoại, prompt, tiêu đề/tóm tắt."""
    q = f"SELECT {', '.join(COLS)} FROM library WHERE 1=1"
    args: list = []
    q += {"flow": " AND source = 'flow'", "clone": " AND source = 'clone'", "batch": " AND source = 'batch'",
          "good": " AND rating > 0", "bad": " AND rating < 0"}.get(view, "")
    with _conn() as c:
        rows = [dict(zip(COLS, r)) for r in c.execute(q, args).fetchall()]
    terms = _fold(query).split()
    if terms:
        rows = [r for r in rows
                if all(t in _fold(f"{r['dialogue']} {r['title']} {r['prompt']} #{r['id']}") for t in terms)]
    rows.sort(key=lambda r: (str(r["created_at"] or "").replace("T", " "), r["id"]), reverse=True)
    size = max(1, int(size or 20))
    pages = max(1, -(-len(rows) // size))
    page = min(max(1, int(page or 1)), pages)
    return {"rows": rows[(page - 1) * size: page * size], "total": len(rows), "page": page, "pages": pages}


def detail(row_id: int) -> dict | None:
    """1 prompt kèm các đoạn 8 giây (nếu là bản nhân bản dài)."""
    rows = get([int(row_id)])
    if not rows:
        return None
    r = rows[0]
    with _conn() as c:
        seg = c.execute("SELECT segments FROM library WHERE id = ?", (r["id"],)).fetchone()
    try:
        r["segments"] = json.loads(seg[0]) if seg and seg[0] else []
    except ValueError:
        r["segments"] = []
    return r
