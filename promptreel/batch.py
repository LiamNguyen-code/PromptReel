"""Tạo hàng loạt: nhiều link video nguồn -> N prompt mẫu tương tự (không trùng nội dung).

Tiết kiệm lượt gọi (chạy được với gói free):
- Phân tích mỗi video nguồn 1 lần rồi lưu lại (bảng sources); lần sau dùng lại không tốn API.
- Sinh BATCH_SIZE ý tưởng mỗi lượt gọi (50 prompt = 3 lượt), chỉ gửi chữ, không gửi lại video.
- Gặp lỗi 429/5xx thì đợi rồi thử lại; hết lượt giữa chừng thì trả về phần đã tạo được.
"""
from __future__ import annotations

import csv
import difflib
import re
import time
from collections import Counter
from urllib.parse import urlsplit, urlunsplit

from . import analyzer, downloader, history, prompt_builder, textutil, video

MAX_SOURCES = 10
BATCH_SIZE = 20
PAUSE_SEC = 4          # nghỉ giữa các lượt gọi để không vượt giới hạn/phút của gói free
RETRY_WAITS = [20, 40, 60]
SIMILAR = 0.8          # lời thoại giống nhau hơn mức này thì bỏ

ITEM_FIELDS = ["topic", "subject", "action", "setting", "lighting", "style", "camera", "mood",
               "pacing", "audio", "voice", "dialogue", "negative_prompt", "caption"]


class BatchError(RuntimeError):
    pass


def parse_links(text: str) -> list[str]:
    links, seen = [], set()
    for raw in re.split(r"[\s,]+", text or ""):
        raw = raw.strip()
        if raw and downloader.is_url(raw):
            key = normalize(raw)
            if key not in seen:
                seen.add(key)
                links.append(raw)
    return links


def normalize(url: str) -> str:
    """Bỏ tham số (?locale=..., ?is_from=...) để cùng một video dùng chung bộ nhớ đệm."""
    s = urlsplit(url.strip())
    return urlunsplit((s.scheme.lower(), s.netloc.lower().removeprefix("www.").removeprefix("m."),
                       s.path.rstrip("/"), "", ""))


def _fatal(msg: str) -> bool:
    return any(s in msg for s in ("402", "API key", "Chưa có API key", "lượt gọi API hôm nay", "ngân sách"))


def _retry(fn, progress, label: str):
    for attempt in range(len(RETRY_WAITS) + 1):
        try:
            return fn()
        except analyzer.AnalyzerError as e:
            msg = str(e)
            busy = "429" in msg or "5xx" in msg
            if not busy or attempt == len(RETRY_WAITS):
                raise
            wait = RETRY_WAITS[attempt]
            if progress:
                progress(f"{label}: Gemini báo bận/giới hạn, đợi {wait} giây rồi thử lại...")
            time.sleep(wait)


def analyze_sources(links: list[str], api_key: str, max_duration: float, progress=None,
                    usage_out: list | None = None) -> tuple[list[dict], list[str]]:
    """Trả về (danh sách phân tích, cảnh báo). Link đã phân tích trước đó lấy từ bộ nhớ đệm."""
    analyses, warns = [], []
    for n, url in enumerate(links, 1):
        key = normalize(url)
        cached = history.get_source(key)
        if cached:
            analyses.append(cached)
            continue
        label = f"Video nguồn {n}/{len(links)}"
        tmp = None
        try:
            if progress:
                progress(f"{label}: đang tải...")
            path, tmp = downloader.download(url, max_duration=max_duration)
            info = video.validate(path, max_duration)
            a = _retry(lambda: analyzer.analyze(
                info, [], "none", progress=(lambda m: progress(f"{label}: {m}")) if progress else None,
                usage_out=usage_out, api_key=api_key), progress, label)
            a["_aspect_ratio"] = info.aspect_ratio
            history.save_source(key, a)
            analyses.append(a)
            time.sleep(PAUSE_SEC)
        except (video.VideoError, analyzer.AnalyzerError) as e:
            warns.append(f"Bỏ qua {url}: {e}")
            if _fatal(str(e)):  # hết tiền / key sai / chạm hạn mức ngày: các link sau cũng sẽ lỗi
                break
        finally:
            downloader.cleanup(tmp)
    return analyses, warns


def _source_summary(analyses: list[dict]) -> str:
    keys = [("subject", "nhân vật"), ("action", "hành động"), ("setting", "bối cảnh"), ("lighting", "ánh sáng"),
            ("style", "phong cách"), ("camera", "camera"), ("mood", "không khí"), ("voice", "giọng"),
            ("audio", "âm thanh")]
    out = []
    for i, a in enumerate(analyses, 1):
        parts = [f"{lb}: {str(a.get(k, ''))[:220]}" for k, lb in keys if a.get(k)]
        if a.get("dialogue"):
            parts.append(f"lời thoại: {{{str(a['dialogue'])[:400]}}}")
        out.append(f"Video mẫu {i}: " + "; ".join(parts))
    return "\n".join(out)


def _majority(values, default):
    vals = [v for v in values if v is not None]
    return Counter(vals).most_common(1)[0][0] if vals else default


def _target_words(analyses: list[dict], clip_sec: float) -> int:
    counts = sorted(textutil.word_count(a.get("dialogue")) for a in analyses if a.get("dialogue"))
    return counts[len(counts) // 2] if counts else textutil.max_words(clip_sec)


def _schema(n: int) -> dict:
    s = {"type": "string"}
    props = {f: s for f in ITEM_FIELDS}
    props["hashtags"] = {"type": "array", "items": s, "minItems": 2, "maxItems": 4}
    props["sensitive"] = {"type": "boolean"}
    props["prompt"] = s
    req = ITEM_FIELDS + ["hashtags", "sensitive", "prompt"]
    return {"type": "object", "required": ["items"], "properties": {"items": {
        "type": "array", "minItems": n, "maxItems": n,
        "items": {"type": "object", "properties": props, "required": req}}}}


def _instructions(summary: str, words: int, note: str, examples: str = "") -> str:
    return f"""Bạn là biên kịch cho kênh video ngắn TikTok/Facebook. Dưới đây là phân tích các video mẫu của kênh:
{summary}

Nhiệm vụ: viết các ý tưởng video MỚI, TƯƠNG TỰ video mẫu nhưng KHÔNG TRÙNG nội dung. Mỗi ý tưởng là mô tả đủ chi tiết để tạo video AI 8 giây.
GIỮ giống video mẫu: thể loại, cách quay (camera), kiểu nhân vật nói thẳng vào máy quay, giọng điệu, cấu trúc lời thoại.
THAY ĐỔI ở mỗi ý tưởng: ngoại hình/trang phục nhân vật (vẫn cùng kiểu nhân vật), bối cảnh, thời điểm/ánh sáng, chủ đề và chi tiết lời thoại (tháng, sự việc, con số, lời dặn...).
Quy tắc:
- Không chép câu nào từ lời thoại mẫu. Các ý tưởng không được giống nhau.
- dialogue: tiếng Việt nói được thành lời, khoảng {words} chữ (tối đa {words + 3} chữ), không emoji, không ngoặc nhọn.
- subject: mô tả nhân vật cụ thể (tuổi, khuôn mặt, trang phục). voice: giới tính, tuổi, âm sắc, cảm xúc, giọng vùng miền.
- caption: 1 dòng tối đa 10 chữ gọi thẳng đối tượng người xem. hashtags: 2-4 cái, viết thường không dấu.
- sensitive: true nếu nội dung mang tính dự đoán/chiêm nghiệm, không kiểm chứng được.
- topic: chủ đề ngắn 2-5 chữ (vd "mẹo tiết kiệm điện").
- Tất cả viết bằng tiếng Việt, ngắn gọn (riêng trường prompt viết tiếng Anh).
- prompt: prompt Veo HOÀN CHỈNH BẰNG TIẾNG ANH, GIỐNG CÁC PROMPT MẪU CỦA KÊNH Ở DƯỚI NHẤT CÓ THỂ (chép template, các câu khóa camera/giọng, thứ tự câu, độ dài, văn phong, câu kết), chỉ đổi nhân vật/hành động/bối cảnh/giọng theo ý tưởng; đặt đúng lời thoại tiếng Việt trong MỘT cặp {{ }}.{chr(10) + '- Yêu cầu thêm của người dùng: ' + note if note else ''}
{chr(10) + "PROMPT MẪU CỦA KÊNH (Google Flow):" + chr(10) + examples if examples else ""}
Trả về JSON."""


def _norm_dialogue(d: str) -> str:
    d = (d or "").lower()
    return re.sub(r"\W+", " ", d).strip()


def generate(links: list[str], n: int, api_key: str, *, note: str = "",
             target: str = "veo", platform: str = "none", max_duration: float = 20, clip_sec: float = 8,
             progress=None, usage_out: list | None = None) -> dict:
    """Trả về {rows, warnings, sources}. rows: [{no, topic, dialogue, words, prompt, post}]."""
    if not links:
        raise BatchError("Hãy dán ít nhất 1 link video nguồn (TikTok/Facebook).")
    if len(links) > MAX_SOURCES:
        raise BatchError(f"Tối đa {MAX_SOURCES} video nguồn mỗi lần (3-5 video là đủ để AI nắm phong cách).")
    n = max(1, min(int(n), 100))
    kid = history.key_id(api_key)

    analyses, warns = analyze_sources(links, api_key, max_duration, progress, usage_out)
    if not analyses:
        raise BatchError("Không phân tích được video nguồn nào.\n" + "\n".join(warns))

    from . import library
    words = min(_target_words(analyses, clip_sec), library.words_per_clip())  # Veo đọc kịp trong 1 clip
    summary = _source_summary(analyses)
    camera_static = _majority([a.get("camera_static") for a in analyses], False)
    has_music = _majority([a.get("has_music") for a in analyses], None)
    aspect = _majority([a.get("_aspect_ratio") for a in analyses], None)
    system = _instructions(summary, words, (note or "").strip(), library.flow_examples(3))

    items: list[dict] = []
    # kho chung: lời thoại đã tạo trước đây (mọi tab) để không tạo trùng
    seen = [_norm_dialogue(a.get("dialogue")) for a in analyses if a.get("dialogue")]
    stored = library.all_dialogues_norm()
    recent = library.recent_dialogues()
    dup_old = 0
    rounds = 0
    max_rounds = -(-n // BATCH_SIZE) + 1  # thêm 1 lượt bù cho ý tưởng bị loại vì trùng
    while len(items) < n and rounds < max_rounds:
        rounds += 1
        k = min(BATCH_SIZE, n - len(items))
        if progress:
            progress(f"Đang viết ý tưởng {len(items) + 1}-{len(items) + k}/{n}...")
        user = [f"Viết {k} ý tưởng."]
        if items:
            user.append("ĐÃ CÓ (không được lặp lại nhân vật+bối cảnh+lời thoại tương tự):\n" + "\n".join(
                f"- {it['topic']} | {it['subject'][:50]} | {it['setting'][:50]} | "
                f"{' '.join(it['dialogue'].split()[:10])}" for it in items))
        if recent:
            user.append("ĐÃ TẠO Ở CÁC LẦN TRƯỚC (không được lặp lại ý lời thoại):\n" + "\n".join(
                "- " + " ".join(d.split()[:14]) for d in recent))
        cfg = analyzer._gen_config(max_output_tokens=32768, system_instruction=system,
                                   response_mime_type="application/json",
                                   response_json_schema=_schema(k), temperature=1.0)
        client = analyzer._client(api_key)

        def call():
            try:
                r = analyzer._generate(client, kid, "batch", "\n\n".join(user), cfg, usage_out)
            except analyzer.AnalyzerError:
                raise
            except Exception as e:
                raise analyzer.AnalyzerError(analyzer.api_error_text(e)) from e
            return analyzer.parse_json(r.text).get("items") or []

        try:
            got = _retry(call, progress, "Viết ý tưởng")
        except analyzer.AnalyzerError as e:
            warns.append(f"Dừng sớm: {e}")
            break
        except ValueError as e:
            warns.append(f"Một lượt trả về JSON lỗi, đã bỏ qua: {e}")
            continue
        for it in got:
            it = {f: str(it.get(f, "") or "").strip() for f in ITEM_FIELDS} | {
                "hashtags": it.get("hashtags") or [], "sensitive": bool(it.get("sensitive")),
                "prompt_en": str(it.get("prompt") or "").strip()}
            it["dialogue"] = it["dialogue"].strip("{} ")
            nd = _norm_dialogue(it["dialogue"])
            if not nd or any(difflib.SequenceMatcher(None, nd, s).ratio() > SIMILAR for s in seen):
                continue
            if library.is_dup(it["dialogue"], stored):
                dup_old += 1
                continue
            seen.append(nd)
            items.append(it)
        if len(items) < n:
            time.sleep(PAUSE_SEC)

    if dup_old:
        warns.append(f"Đã loại {dup_old} ý tưởng trùng với prompt đã tạo ở các lần trước.")
    if len(items) < n:
        warns.append(f"Mới tạo được {len(items)}/{n} prompt. Bấm tạo lại để làm thêm "
                     "(video nguồn đã lưu nên không tốn lượt phân tích lại).")

    rows = []
    info = {"duration": clip_sec, "aspect_ratio": aspect}
    for no, it in enumerate(items, 1):
        a = dict(it, camera_static=camera_static, has_music=has_music, scenes=[])
        pe = it.get("prompt_en") or ""
        if textutil.dialogue_of(pe) and library.is_english(pe):  # theo template Flow (tiếng Anh)
            prompt = textutil.set_dialogue(pe, it["dialogue"])
        else:
            prompt = prompt_builder.build(a, target, platform, info)["prompt"]
        tags = list(it["hashtags"])
        post = prompt_builder.post_text({"caption": it["caption"], "sensitive": it["sensitive"], "hashtags": tags})
        rows.append({"no": no, "topic": it["topic"], "dialogue": it["dialogue"],
                     "words": textutil.word_count(it["dialogue"]), "prompt": prompt, "post": post,
                     "social": {"caption": it["caption"], "sensitive": it["sensitive"], "hashtags": tags,
                                "hook_ideas": []}})
    saved = library.save_batch(rows)
    if rows:
        warns.append(f"Đã lưu {saved} prompt vào kho (xem ở tab Danh sách prompt, nguồn 'Hàng loạt'); "
                     "lần sau sẽ không tạo trùng.")
    return {"rows": rows, "warnings": warns, "sources": len(analyses)}


def to_csv(rows: list[dict], path: str) -> None:
    """CSV mở được bằng Excel (UTF-8 có BOM để hiện đúng tiếng Việt)."""
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["STT", "Chủ đề", "Lời thoại", "Số chữ", "Prompt", "Bài đăng"])
        for r in rows:
            w.writerow([r["no"], r["topic"], r["dialogue"], r["words"], r["prompt"], r["post"]])


def to_text(rows: list[dict]) -> str:
    return "\n\n\n".join(
        f"===== #{r['no']} - {r['topic']} =====\n"
        f"{r['prompt']}\n\n--- Bài đăng ---\n{r['post']}" for r in rows) + "\n"
