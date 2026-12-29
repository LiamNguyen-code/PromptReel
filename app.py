"""Giao diện web Gradio (Bước 2-4 trong plan). Chạy: python app.py"""
import hmac
import json
import time
from pathlib import Path

import gradio as gr

from promptreel import (analyzer, batch, config, downloader, history, library, prompt_builder, segments,
                        textutil, video)

TARGET_CHOICES = [(v["label"], k) for k, v in config.TARGETS.items()]


def _duration_label(sec: int) -> str:
    # Ước tính thô từ số đo thực tế (~110 token/giây video + output), giá chuẩn Flash.
    lo = 0.008 + sec * 0.0002
    hi = 0.015 + sec * 0.0004
    return f"{sec} giây (≈ {lo:.2f}-{hi:.2f} USD/video)"


DURATION_CHOICES = [(_duration_label(d), d) for d in config.DURATION_CHOICES]
DEFAULT_DURATION = int(config.MAX_DURATION_SEC) if int(config.MAX_DURATION_SEC) in config.DURATION_CHOICES \
    else config.DURATION_CHOICES[0]
PLATFORM_CHOICES = [(v["label"], k) for k, v in config.PLATFORMS.items()]

def _resolve_key(ui_key: str | None, required: bool = True) -> str:
    """Key nhập trên giao diện. Chỉ dùng key trong .env khi REQUIRE_USER_KEY=0. Không lưu key ở đâu."""
    key = (ui_key or "").strip()
    if not key and not config.REQUIRE_USER_KEY:
        key = config.GEMINI_API_KEY or ""
    if not key and required:
        raise gr.Error("Hãy nhập Gemini API key của bạn (tạo miễn phí ở aistudio.google.com → Get API key).")
    return key


def _render(analysis, info, target, platform, english, calls, api_key, dialogue=""):
    res = prompt_builder.build(analysis, target, platform, info, dialogue)
    en = ""
    if english:
        try:
            en = analyzer.translate_to_english(res["prompt"], usage_out=calls,
                                               api_key=_resolve_key(api_key))
        except analyzer.AnalyzerError as e:
            gr.Warning(str(e))
    params = json.dumps(res["parameters"], ensure_ascii=False, indent=2)
    kid = history.key_id(_resolve_key(api_key, required=False))
    usage = (analyzer.usage_text(calls, kid) if calls
             else "Lần này: không gọi API. " + (analyzer.today_text(kid) if kid else ""))
    return (res["prompt"], en, res["negative_prompt"], params,
            prompt_builder.social_text(res["social"]), usage)


SEG_N = segments.MAX_SEGMENTS


def _export_files(prefix: str, csv_rows: list[list], header: list[str], text: str):
    """Ghi 1 file CSV (mở được bằng Excel) + 1 file TXT vào thư mục tạm (tự xóa sau ~1 giờ)."""
    import csv
    import tempfile
    _cleanup_saved()
    tmp = tempfile.mkdtemp(prefix=f"prl_{prefix}_")
    stamp = time.strftime("%Y%m%d_%H%M")
    csv_path = Path(tmp) / f"{prefix}_{stamp}.csv"
    txt_path = Path(tmp) / f"{prefix}_{stamp}.txt"
    with open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(csv_rows)
    txt_path.write_text(text, encoding="utf-8")
    _SAVED.append((time.time(), tmp))
    return str(csv_path), str(txt_path)


def _slug(text: str, max_len: int = 45) -> str:
    """Tên file từ nội dung: bỏ dấu, chữ thường, nối bằng '-' (vd 'Lộc lớn cuối năm' -> 'loc-lon-cuoi-nam')."""
    import re
    s = prompt_builder._strip_accents(str(text or "")).lower()
    s = re.sub(r"[^a-z0-9]+", "-", s).strip("-")
    if len(s) > max_len:
        s = s[:max_len].rsplit("-", 1)[0]
    return s or "prompt"


def _make_zip(csv_path: str, txt_path: str, entries: list[tuple[str, str]]) -> str:
    """Zip gồm: mỗi prompt/đoạn 1 file .txt (tên theo nội dung) + file CSV và TXT tổng."""
    import zipfile
    zip_path = str(Path(csv_path).with_suffix(".zip"))
    used = set()
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
        for name, text in entries:
            base, n = name, 2
            while base in used:  # tránh trùng tên
                base, n = f"{name}_{n}", n + 1
            used.add(base)
            z.writestr(f"prompts/{base}.txt", text)
        z.write(csv_path, Path(csv_path).name)
        z.write(txt_path, Path(txt_path).name)
    return zip_path


def _export_main(prompt, en, neg, social, seg):
    """File tải về cho tab Tạo prompt: prompt chính, các đoạn 8 giây, negative, bài đăng."""
    segs = list(getattr(seg, "items", None) or [])
    rows = [["Prompt chính", "", prompt, en or ""]]
    rows += [[f"Đoạn {i}/{len(segs)}", "Tạo mới" if i == 1 else "Extend", v, e] for i, (_, v, e) in enumerate(segs, 1)]
    rows += [["Negative prompt", "", neg or "", ""], ["Bài đăng", "", social or "", ""]]
    parts = [f"===== PROMPT CHÍNH =====\n{prompt}"]
    if en:
        parts.append(f"===== PROMPT TIẾNG ANH =====\n{en}")
    for i, (label, v, e) in enumerate(segs, 1):
        parts.append(f"===== {label}{' (Extend trên Flow)' if i > 1 else ''} =====\n{v}" + (f"\n\n--- English ---\n{e}" if e else ""))
    if neg:
        parts.append(f"===== NEGATIVE PROMPT =====\n{neg}")
    if social:
        parts.append(f"===== BÀI ĐĂNG =====\n{social}")
    csv_p, txt_p = _export_files("prompt", rows, ["Loại", "Cách tạo trên Flow", "Prompt tiếng Việt",
                                                  "Prompt tiếng Anh"], "\n\n\n".join(parts) + "\n")
    d = textutil.dialogue_of(prompt)
    name = _slug(" ".join(d.split()[:8]) if d else prompt.split(":", 1)[-1][:60])
    entries = [(f"00_prompt-chinh_{name}", prompt)]
    if en:
        entries.append((f"00_prompt-tieng-anh_{name}", en))
    for i, (_, v, e) in enumerate(segs, 1):
        entries.append((f"{i:02d}_doan-{i}-{len(segs)}{'_extend' if i > 1 else ''}_{name}", v))
        if e:
            entries.append((f"{i:02d}_doan-{i}-{len(segs)}_tieng-anh_{name}", e))
    if social:
        entries.append((f"bai-dang_{name}", social))
    return csv_p, txt_p, _make_zip(csv_p, txt_p, entries)


def _seg_label(s) -> str:
    when = f" · {s['start']:.1f}-{s['end']:.1f}s" if s.get("start") is not None else ""
    warn = " ⚠️ quá dài cho 1 clip, nên rút gọn" if s["words"] > textutil.max_words(config.CLIP_SEC) * 1.75 else ""
    return f"Đoạn {s['no']}{when} · lời thoại {s['words']} chữ{warn}"


def _seg_boxes(items, en_texts=None):
    """Cập nhật SEG_N ô tiếng Việt + SEG_N ô tiếng Anh (ẩn các ô thừa)."""
    vi, en = [], []
    for i in range(SEG_N):
        if i < len(items):
            vi.append(gr.Textbox(value=items[i]["prompt"], label=_seg_label(items[i]), visible=True))
            has_en = bool(en_texts) and i < len(en_texts)
            en.append(gr.Textbox(value=en_texts[i] if has_en else "", label=f"Đoạn {i + 1} (tiếng Anh)",
                                 visible=has_en))
        else:
            vi.append(gr.Textbox(value="", visible=False))
            en.append(gr.Textbox(value="", visible=False))
    return vi + en


class _SegOut(list):
    """Danh sách cập nhật giao diện + `.items` = dữ liệu thô các đoạn [(nhãn, prompt VI, prompt EN)] để xuất file.
    Không đọc ngược giá trị từ component: trong server, update trả về không giữ .value/.visible như khi gọi trực tiếp."""
    items: list = []


def _seg_outputs(analysis, info, target, platform, english, calls, api_key, dialogue, seg_on):
    """[thông báo] + ô từng đoạn. Video <= 1 clip hoặc tắt tách đoạn thì ẩn hết."""
    if not seg_on:
        return _SegOut(["Đang tắt tách đoạn."] + _seg_boxes([]))
    items = segments.build(analysis, target, platform, info, config.CLIP_SEC, dialogue)
    if len(items) <= 1:
        return _SegOut([f"Video không dài quá {config.CLIP_SEC:g} giây: dùng prompt chính ở trên, không cần tách."]
                       + _seg_boxes([]))
    en_texts = None
    if english:
        try:
            en = analyzer.translate_to_english(segments.join_for_translation(items), usage_out=calls,
                                               api_key=_resolve_key(api_key))
            en_texts = segments.split_translation(en, len(items)) or None
            if not en_texts:
                gr.Warning("Bản dịch các đoạn bị lệch số đoạn, chỉ hiện bản tiếng Việt. Bấm 'Viết lại prompt' để thử lại.")
        except analyzer.AnalyzerError as e:
            gr.Warning(str(e))
    msg = (f"Video được tách thành **{len(items)} đoạn** (mỗi đoạn ≤ {config.CLIP_SEC:g} giây) để tạo riêng trên "
           "Veo/Flow rồi ghép lại. Mỗi đoạn là prompt đầy đủ; từ đoạn 2 có câu nối mạch với đoạn trước. "
           "Mẹo: trên Flow dùng **Extend** từ clip trước và dán prompt đoạn tiếp theo để nhân vật liền mạch hơn.")
    out = _SegOut([msg] + _seg_boxes(items, en_texts))
    out.items = [(_seg_label(s), s["prompt"], (en_texts[i] if en_texts and i < len(en_texts) else ""))
                 for i, s in enumerate(items)]
    return out


def split_long_prompt(prompt, max_words):
    try:
        items = segments.split_prompt(prompt, int(max_words or 22))
    except ValueError as e:
        raise gr.Error(str(e))
    if len(items) == 1:
        msg = f"Lời thoại chỉ {items[0]['words']} chữ, nằm gọn trong 1 đoạn, không cần tách."
    else:
        msg = (f"Đã tách thành **{len(items)} đoạn**, mỗi đoạn tối đa {int(max_words)} chữ, ngắt ở cuối câu "
               "hoặc dấu phẩy. Không gọi API.")
    return [msg] + _seg_boxes(items)[:SEG_N]


def run_analysis(api_key, file, link, max_dur, target, platform, split_scenes, english, dialogue="",
                 seg_on=True, context="", progress=gr.Progress()):
    key = _resolve_key(api_key)
    max_dur = config.resolve_max_duration(max_dur)
    kid = history.key_id(key)
    link = (link or "").strip()
    if not file and not link:
        raise gr.Error("Hãy upload một video hoặc dán link TikTok/Facebook.")
    calls = []
    tmp = None
    try:
        if file:  # ưu tiên file upload nếu có cả hai
            path = file if isinstance(file, str) else file.name
            source_name = Path(path).name
        else:
            path, tmp = downloader.download(link, progress=lambda m: progress(0.03, desc=m), max_duration=max_dur)
            source_name = link
        progress(0.05, desc="Kiểm tra video...")
        info = video.validate(path, max_dur)
        scenes = []
        if split_scenes:
            progress(0.15, desc="Tách cảnh...")
            scenes = video.detect_scenes(info.path)
        analysis = analyzer.analyze(info, scenes, platform, progress=lambda m: progress(0.5, desc=m),
                                    usage_out=calls, api_key=key, context=context or "")
    except (video.VideoError, analyzer.AnalyzerError) as e:
        msg = str(e)
        if calls:
            msg += " | " + analyzer.usage_text(calls, kid)
        raise gr.Error(msg)
    finally:
        downloader.cleanup(tmp)  # xóa video đã tải từ link

    progress(0.9, desc="Viết prompt...")
    info_d = info.to_dict()
    info_d.pop("path", None)
    prompt, en, neg, params, social, usage = _render(analysis, info_d, target, platform, english, calls, key, dialogue)
    seg = _seg_outputs(analysis, info_d, target, platform, english, calls, key, dialogue, seg_on)
    if calls:
        usage = analyzer.usage_text(calls, kid)  # gồm cả lượt dịch các đoạn (nếu có)
    history.save(source_name, target, platform, analysis, prompt, en, kid)
    state = {"analysis": analysis, "info": info_d}
    files = list(_export_main(prompt, en, neg, social, seg))
    return [prompt, en, neg, params, social, usage,
            json.dumps(analysis, ensure_ascii=False, indent=2), state, _history_rows(kid)] + seg + files


def rerender(api_key, state, analysis_text, target, platform, english, dialogue="", seg_on=True):
    """Viết lại prompt từ JSON (có thể đã sửa tay) mà không phân tích lại video."""
    if not analysis_text.strip():
        raise gr.Error("Chưa có kết quả phân tích.")
    try:
        analysis = analyzer.parse_json(analysis_text)
    except Exception as e:
        raise gr.Error(f"JSON không hợp lệ: {e}")
    info = (state or {}).get("info")
    calls = []
    out = list(_render(analysis, info, target, platform, english, calls, api_key, dialogue))
    seg = _seg_outputs(analysis, info, target, platform, english, calls, api_key, dialogue, seg_on)
    if calls:
        out[5] = analyzer.usage_text(calls, history.key_id(_resolve_key(api_key, required=False)))
    return out + seg + list(_export_main(out[0], out[1], out[2], out[4], seg))


_SAVED: list[tuple[float, str]] = []  # (thời điểm, thư mục tạm) của file đã tải cho người dùng


def _cleanup_saved(max_age: float = 3600) -> None:
    now = time.time()
    for item in list(_SAVED):
        if now - item[0] > max_age:
            downloader.cleanup(item[1])
            _SAVED.remove(item)


def save_from_link(link, kind, progress=gr.Progress()):
    """Tải video MP4 hoặc MP3 từ link để người dùng lưu về máy. Không gọi AI, không cần API key."""
    _cleanup_saved()
    if not (link or "").strip():
        raise gr.Error("Hãy dán link TikTok hoặc Facebook.")
    try:
        path, tmp = downloader.save_media(link, kind, progress=lambda m: progress(0.3, desc=m))
    except video.VideoError as e:
        raise gr.Error(str(e))
    _SAVED.append((time.time(), tmp))  # xóa sau 1 giờ
    size = Path(path).stat().st_size / 1024 / 1024
    return path, f"Xong: **{Path(path).name}** ({size:.1f} MB). Bấm vào file bên dưới để lưu về máy."


def save_mp4(link, progress=gr.Progress()):
    return save_from_link(link, "mp4", progress)


def save_mp3(link, progress=gr.Progress()):
    return save_from_link(link, "mp3", progress)


def _history_rows(kid: str):
    return [[r[0], r[1], r[2], r[3], r[4], (r[5] or "")[:120]] for r in history.recent(kid)]


def show_history(api_key):
    """Chỉ hiện lịch sử của chính key đang nhập."""
    return _history_rows(history.key_id(_resolve_key(api_key)))


def load_history(api_key, run_id):
    kid = history.key_id(_resolve_key(api_key))
    if not run_id:
        raise gr.Error("Nhập ID cần mở.")
    d = history.get(int(run_id), kid)
    if not d:
        raise gr.Error("Không tìm thấy (hoặc bản ghi không thuộc API key này).")
    return d["prompt_vi"], d["prompt_en"], json.dumps(d["analysis"], ensure_ascii=False, indent=2)


def batch_run(api_key, links_text, n, note, target, platform, max_dur, progress=gr.Progress()):
    """Nhiều link nguồn -> n prompt tương tự. Trả về: thông báo, bảng, file CSV, file TXT."""
    key = _resolve_key(api_key)
    kid = history.key_id(key)
    links = batch.parse_links(links_text)
    calls = []
    try:
        res = batch.generate(links, int(n or 5), key, note=note or "",
                             target=target, platform=platform,
                             max_duration=config.resolve_max_duration(max_dur),
                             progress=lambda m: progress(0.5, desc=m), usage_out=calls)
    except (batch.BatchError, analyzer.AnalyzerError) as e:
        msg = str(e)
        if calls:
            msg += " | " + analyzer.usage_text(calls, kid)
        raise gr.Error(msg)

    rows = res["rows"]
    lines = [f"Đã tạo **{len(rows)}/{int(n or 5)} prompt** từ {res['sources']} video nguồn."]
    lines += ["⚠️ " + w for w in res["warnings"]]
    lines.append(analyzer.usage_text(calls, kid) if calls else "Không gọi API.")
    if not rows:
        return "\n\n".join(lines), [], None, None, None

    _cleanup_saved()
    import tempfile
    from datetime import datetime
    tmp = tempfile.mkdtemp(prefix="prl_batch_")
    stamp = datetime.now().strftime("%Y%m%d_%H%M")
    csv_path = str(Path(tmp) / f"prompt_hang_loat_{stamp}.csv")
    txt_path = Path(tmp) / f"prompt_hang_loat_{stamp}.txt"
    batch.to_csv(rows, csv_path)
    txt_path.write_text(batch.to_text(rows), encoding="utf-8")
    _SAVED.append((time.time(), tmp))
    # Lưu cả đợt vào lịch sử (1 bản ghi) để mở lại được ở tab Lịch sử.
    history.save(f"Hàng loạt {len(rows)} prompt ({len(links)} link)", target, platform,
                 {"batch": rows, "links": links}, batch.to_text(rows), "", kid)
    table = [[r["no"], r["topic"], r["dialogue"], r["words"], r["prompt"], r["post"]] for r in rows]
    entries = [(f"{r['no']:02d}_{_slug(r['topic'])}",
                r["prompt"] + "\n\n--- Bài đăng ---\n" + r["post"]) for r in rows]
    return "\n\n".join(lines), table, csv_path, str(txt_path), _make_zip(csv_path, str(txt_path), entries)


# ---------- Kho prompt Flow ----------
LIB_VIEWS = [("Tất cả", "all"), ("Từ Google Flow", "flow"), ("Đã nhân bản", "clone"), ("Hàng loạt", "batch"),
             ("Đánh giá tốt", "good"), ("Không dùng", "bad")]
LIB_N = 50  # số ô hiện kết quả nhân bản (tối đa 50 prompt mỗi lần)


def _lib_table(view="all"):
    star = {1: "⭐", -1: "👎"}
    return [[r["id"], library.SOURCE_LABEL.get(r["source"], "Nhân bản"), star.get(r["rating"], ""),
             r["used"], (r["title"] or "")[:40], (r["dialogue"] or "")[:160]] for r in library.items(view)]


def lib_scan(folder, view):
    try:
        res = library.scan(folder or None)
    except library.LibraryError as e:
        raise gr.Error(str(e))
    msg = (f"Đọc {res['files']} file JSON, thấy {res['prompts']} prompt, thêm mới **{res['added']}**. "
           f"Kho hiện có **{res['total']}** prompt ({library.count('flow')} từ Flow, "
           f"{library.count('clone')} đã nhân bản). Không gọi API.")
    return msg, _lib_table(view)


def lib_rate(ids_text, value, view):
    ids = library.parse_ids(ids_text)
    if not ids:
        raise gr.Error("Nhập ID (cột ID trong bảng), nhiều ID cách nhau bằng dấu phẩy.")
    n = library.rate(ids, value)
    label = {1: "⭐ Tốt", -1: "👎 Không dùng", 0: "bỏ đánh giá"}[value]
    return f"Đã đánh dấu {n} prompt: {label}.", _lib_table(view)


def clone_run(api_key, seed_text, mode, n, context, view, video_sec=None, no_date=False, progress=gr.Progress()):
    key = _resolve_key(api_key)
    kid = history.key_id(key)
    calls = []
    try:
        res = library.clone(int(n or 5), key, seed_ids=library.parse_ids(seed_text), full=(mode == "full"),
                            context=context or "", video_sec=video_sec, no_date=bool(no_date),
                            progress=lambda m: progress(0.5, desc=m), usage_out=calls)
    except (library.LibraryError, analyzer.AnalyzerError) as e:
        raise gr.Error(str(e))
    rows = res["rows"]
    seeds = ", ".join(f"#{s['id']}" for s in res["seeds"])
    if rows:
        lines = [f"Đã nhân bản **{len(rows)}/{int(n or 5)}** prompt từ mẫu {seeds}. Đã lưu vào kho "
                 "(lần sau không lặp lại)."]
    else:
        lines = [f"❌ Chưa tạo được prompt nào (mẫu {seeds}). Kho không thay đổi."]
    multi = sum(1 for r in rows if len(r.get("segments") or []) > 1)
    if multi:
        lines.append(("📏 Độ dài lấy theo video mẫu trong kho. " if res.get("auto_len") else "")
                     + f"🎬 {multi} prompt dài hơn 1 clip {config.CLIP_SEC:g} giây nên đã tách thành nhiều đoạn "
                     f"(~{res['wpc']} chữ/đoạn, tối đa để Veo đọc kịp trong 1 clip). Trên Flow: tạo **Đoạn 1**, rồi "
                     "**Extend** clip đó và dán **Đoạn 2**, cứ thế tiếp tục.")
    if rows and res.get("sec"):
        lines.append(f"📏 Mỗi prompt là 1 video {res['sec']:g} giây (không tách đoạn), lời thoại tối đa {res['wpc']} chữ.")
    lines += ["⚠️ " + w for w in res["warnings"]]
    lines.append(analyzer.usage_text(calls, kid) if calls
                 else "Không có lượt gọi nào thành công (lượt lỗi không tính token). " + analyzer.today_text(kid))
    csv_path = txt_path = zip_path = None
    if rows:
        _cleanup_saved()
        import tempfile
        tmp = tempfile.mkdtemp(prefix="prl_clone_")
        stamp = time.strftime('%Y%m%d_%H%M')
        csv_path = str(Path(tmp) / f"nhan_ban_{stamp}.csv")
        txt_path = str(Path(tmp) / f"nhan_ban_{stamp}.txt")
        library.to_csv(rows, csv_path)
        Path(txt_path).write_text(library.to_text(rows), encoding="utf-8")
        entries = []
        for r in rows:
            segs_r = r.get("segments") or [r["prompt"]]
            base = f"{r['id']:03d}_{_slug(r.get('summary'))}"
            for k, s in enumerate(segs_r, 1):
                suffix = f"_doan-{k}-{len(segs_r)}{'_extend' if k > 1 else ''}" if len(segs_r) > 1 else ""
                entries.append((base + suffix, s))
        zip_path = _make_zip(csv_path, txt_path, entries)
        _SAVED.append((time.time(), tmp))
    flat = []  # mỗi đoạn một ô để copy dán vào Flow
    for r in rows:
        segs = r.get("segments") or [r["prompt"]]
        head = f"#{r['id']}"
        for k, s in enumerate(segs, 1):
            part = (f" · Đoạn {k}/{len(segs)}{' (Extend)' if k > 1 else ''}" if len(segs) > 1
                    else f" · từ mẫu {', '.join('#' + str(x) for x in r['parents'])}")
            flat.append((head + part + f" · {textutil.word_count(textutil.dialogue_of(s))} chữ", s))
    if len(flat) > LIB_N:
        lines.append(f"Trang chỉ hiện {LIB_N}/{len(flat)} ô; tải file CSV/TXT để có đủ tất cả.")
    boxes = []
    for i in range(LIB_N):
        if i < len(flat):
            boxes.append(gr.Textbox(value=flat[i][1], label=flat[i][0], visible=True))
        else:
            boxes.append(gr.Textbox(value="", visible=False))
    social = library.social_block(rows) if rows else ""
    return ["\n\n".join(lines), csv_path, txt_path, zip_path, _lib_table(view), social] + boxes


# ---------- Danh sách prompt ----------
LIST_VIEWS = LIB_VIEWS


def list_run(query, view, size, page):
    res = library.search(query or "", view, int(page or 1), int(size or 20))
    star = {1: "⭐", -1: "👎"}
    table = [[r["id"], str(r["created_at"] or "")[:16].replace("T", " "),
              library.SOURCE_LABEL.get(r["source"], "Nhân bản"), star.get(r["rating"], ""),
              textutil.word_count(r["dialogue"]), (r["dialogue"] or "")[:150], (r["title"] or "")[:50]]
             for r in res["rows"]]
    info = (f"**{res['total']}** prompt · trang **{res['page']}/{res['pages']}**"
            + (f" · tìm: “{query}”" if (query or "").strip() else ""))
    return info, table, [r["id"] for r in res["rows"]], res["page"]


def list_page(query, view, size, page, delta):
    return list_run(query, view, size, int(page or 1) + delta)


def _social_view(row_id):
    soc = library.social_of(row_id) if row_id else None
    if soc:
        return prompt_builder.social_text(soc)
    return "(Prompt này chưa có gợi ý đăng bài. Bấm 'Tạo gợi ý đăng bài' để AI viết, 1 lượt gọi nhỏ.)"


def list_social(api_key, sel_id, progress=gr.Progress()):
    if not sel_id:
        raise gr.Error("Bấm chọn một dòng trong bảng trước.")
    key = _resolve_key(api_key)
    calls = []
    progress(0.5, desc="AI đang viết gợi ý đăng bài...")
    try:
        library.make_social([int(sel_id)], key, usage_out=calls)
    except (library.LibraryError, analyzer.AnalyzerError) as e:
        raise gr.Error(str(e))
    return _social_view(sel_id)


def list_select(ids, evt: gr.SelectData):
    i = evt.index[0] if isinstance(evt.index, (list, tuple)) else evt.index
    if not ids or i is None or i >= len(ids):
        return "", "", None, ""
    r = library.detail(ids[i])
    if not r:
        return "", "", None, ""
    segs = r.get("segments") or []
    if len(segs) > 1:
        body = "\n\n".join(f"--- Đoạn {k}/{len(segs)}{' (Extend)' if k > 1 else ''} ---\n{s}"
                           for k, s in enumerate(segs, 1))
    else:
        body = r["prompt"]
    star = {1: " · ⭐", -1: " · 👎"}.get(r["rating"], "")
    head = (f"**#{r['id']}** · {library.SOURCE_LABEL.get(r['source'], 'Nhân bản')}"
            + f" · {str(r['created_at'] or '')[:16].replace('T', ' ')}"
            + f" · {textutil.word_count(r['dialogue'])} chữ" + (f" · {len(segs)} đoạn" if len(segs) > 1 else "")
            + star + (f"\n\n{r['title']}" if r["title"] else ""))
    return head, body, r["id"], _social_view(r["id"])


def list_rate(sel_id, value, query, view, size, page):
    if not sel_id:
        raise gr.Error("Bấm chọn một dòng trong bảng trước.")
    library.rate([int(sel_id)], value)
    return list_run(query, view, size, page)


def list_use_seed(sel_id, seeds_text):
    if not sel_id:
        raise gr.Error("Bấm chọn một dòng trong bảng trước.")
    ids = library.parse_ids(seeds_text)
    if int(sel_id) not in ids:
        ids.append(int(sel_id))
    gr.Info(f"Đã thêm #{sel_id} vào ô 'ID prompt mẫu' ở tab Thư viện prompt.")
    return ", ".join(map(str, ids))


# delete_cache: Gradio tự xóa file tạm (video upload, file tải về) cũ hơn 1 giờ, kiểm tra mỗi 30 phút.
# Chạy local: REQUIRE_USER_KEY=0 và có key trong .env -> ẩn ô nhập key.
USE_ENV_KEY = (not config.REQUIRE_USER_KEY) and bool(config.GEMINI_API_KEY)

PURPLE = gr.themes.Color(name="brand", c50="#f5f0ff", c100="#ece2fe", c200="#d9c5fd", c300="#bf9dfb",
                         c400="#a06ef6", c500="#8b3dff", c600="#7d2ae8", c700="#6a1fcf", c800="#5719a8",
                         c900="#46158a", c950="#2c0b5c")

THEME = gr.themes.Base(
    primary_hue=PURPLE, secondary_hue="teal", neutral_hue="slate",
    font=[gr.themes.GoogleFont("Plus Jakarta Sans"), "system-ui", "sans-serif"],
    font_mono=[gr.themes.GoogleFont("JetBrains Mono"), "ui-monospace", "monospace"],
    radius_size=gr.themes.sizes.radius_lg,
).set(
    body_background_fill="#f2f3f5",
    background_fill_primary="#ffffff",
    block_background_fill="#ffffff",
    block_border_width="0px",
    block_radius="16px",
    block_shadow="0 1px 3px rgba(13, 18, 22, .06), 0 1px 2px rgba(13, 18, 22, .04)",
    block_label_text_weight="600",
    block_label_text_color="#3c4043",
    input_background_fill="#f7f8fa",
    input_border_color="#e3e5e8",
    input_border_color_focus="#8b3dff",
    input_radius="10px",
    button_large_radius="999px",
    button_medium_radius="999px",
    button_small_radius="999px",
    button_primary_background_fill="linear-gradient(90deg, #7d2ae8 0%, #8b3dff 50%, #00c4cc 140%)",
    button_primary_background_fill_hover="linear-gradient(90deg, #6a1fcf 0%, #7d2ae8 50%, #00b3ba 140%)",
    button_primary_text_color="#ffffff",
    button_primary_border_color="transparent",
    button_primary_shadow="0 4px 14px rgba(125, 42, 232, .28)",
    button_secondary_background_fill="#ffffff",
    button_secondary_background_fill_hover="#f5f0ff",
    button_secondary_border_color="#e3e5e8",
    button_secondary_text_color="#2c0b5c",
    checkbox_background_color_selected="#7d2ae8",
)

CSS = """
.gradio-container { max-width: 1320px !important; margin: 0 auto !important; padding-top: 18px !important; }
footer { display: none !important; }

/* Hero */
#app-header { position: relative; overflow: hidden; padding: 34px 36px; border-radius: 20px; margin-bottom: 12px;
  background: linear-gradient(115deg, #00c4cc 0%, #5a32fa 48%, #7d2ae8 100%); color: #fff;
  box-shadow: 0 10px 30px rgba(90, 50, 250, .22); }
#app-header::after { content: ""; position: absolute; right: -80px; top: -80px; width: 320px; height: 320px;
  border-radius: 50%; background: rgba(255,255,255,.10); }
#app-header .brand { display: flex; align-items: center; gap: 12px; margin-bottom: 10px; }
#app-header .logo { width: 40px; height: 40px; border-radius: 12px; background: #fff; color: #7d2ae8;
  display: grid; place-items: center; font-weight: 800; font-size: 17px; }
#app-header h1 { margin: 0; font-size: 28px; font-weight: 800; letter-spacing: -.02em; color: #fff; }
#app-header p { margin: 0; color: rgba(255,255,255,.9); font-size: 15px; line-height: 1.6; max-width: 820px; }
#app-header .chips { margin-top: 16px; display: flex; flex-wrap: wrap; gap: 8px; position: relative; z-index: 1; }
#app-header .chip { font-size: 12.5px; font-weight: 600; padding: 6px 12px; border-radius: 999px;
  background: rgba(255,255,255,.18); backdrop-filter: blur(4px); color: #fff; }

/* Tab bar dạng thanh điều hướng viên thuốc */
.tabs > .tab-wrapper, div[role="tablist"] { background: #fff; border-radius: 999px; padding: 6px !important;
  box-shadow: 0 1px 3px rgba(13,18,22,.06); border: none !important; margin-bottom: 14px; gap: 4px; }
div[role="tablist"] button[role="tab"] { border-radius: 999px !important; border: none !important;
  padding: 8px 18px !important; font-weight: 600; color: #3c4043; }
div[role="tablist"] button[role="tab"]:hover { background: #f5f0ff; color: #7d2ae8; }
div[role="tablist"] button[role="tab"][aria-selected="true"] { background: #7d2ae8 !important; color: #fff !important; }
div[role="tablist"] button[role="tab"][aria-selected="true"]::after { display: none !important; }
.tabitem { border: none !important; background: transparent !important; padding: 0 !important; }

/* Nội dung */
.tab-intro { background: #fff; border-radius: 14px; padding: 12px 18px !important; color: #5f6368;
  font-size: 14px; border-left: 4px solid #8b3dff; }
.tab-intro * { border: none !important; box-shadow: none !important; background: transparent !important;
  padding-left: 0 !important; margin: 0 !important; }
.status-box p { font-size: 13.5px; color: #3c4043; }
button.lg { font-weight: 700 !important; }
.gr-group, .group { border-radius: 16px !important; }
#app-footer { text-align: center; color: #9aa0a6; font-size: 12.5px; padding: 22px 0 6px; }
"""

HEADER = f"""
<div id="app-header">
  <div class="brand"><div class="logo">PR</div><h1>PromptReel</h1></div>
  <p>Phân tích video và chuyển thành prompt chi tiết cho các model tạo video AI. Tạo hàng loạt biến thể,
  tách lời thoại theo từng clip và quản lý thư viện prompt ở cùng một nơi.</p>
  <div class="chips">
    <span class="chip">Model phân tích: {config.GEMINI_MODEL}</span>
    <span class="chip">Video tối đa {config.MAX_DURATION_LIMIT:.0f} giây</span>
    <span class="chip">MP4 · MOV · WEBM · TikTok · Facebook</span>
    <span class="chip">Clip {config.CLIP_SEC:g} giây / đoạn</span>
  </div>
</div>
"""

NOTICE = ("Prompt được dựng lại từ nội dung hình ảnh và âm thanh của video (reverse prompting), không phải prompt "
          "gốc của tác giả, vì thông tin đó không nằm trong file video.")

with gr.Blocks(title="PromptReel", delete_cache=(1800, 3600)) as demo:
    gr.HTML(HEADER)
    state = gr.State({})
    with gr.Accordion("Cài đặt API", open=not USE_ENV_KEY):
        api_key = gr.Textbox(
            label="Gemini API key",
            type="password",
            placeholder="Dán API key (tạo miễn phí tại aistudio.google.com → Get API key)",
            info=("Key chỉ dùng trong phiên làm việc này và không được lưu. Chi phí gọi API tính vào tài khoản "
                  "Google của key."),
            visible=USE_ENV_KEY is False,
        )
        if USE_ENV_KEY:
            gr.Markdown("Đang dùng API key cấu hình trong file `.env` (chế độ chạy local).")

    # ---------------- Phân tích video ----------------
    with gr.Tab("Phân tích video"):
        gr.Markdown(NOTICE, elem_classes="tab-intro")
        with gr.Row(equal_height=False):
            with gr.Column(scale=5, min_width=340):
                with gr.Group():
                    vid = gr.File(label="Tải video lên (mp4 / mov / webm)", file_types=[".mp4", ".mov", ".webm"])
                    link = gr.Textbox(label="Hoặc dán link TikTok / Facebook",
                                      placeholder="https://www.tiktok.com/@.../video/...",
                                      info="Chỉ dùng video bạn có quyền sử dụng. Video riêng tư sẽ không tải được.")
                with gr.Group():
                    with gr.Row():
                        target = gr.Dropdown(TARGET_CHOICES, value="veo", label="Model đích")
                        platform = gr.Dropdown(PLATFORM_CHOICES, value="none", label="Nền tảng đăng")
                    max_dur = gr.Dropdown(DURATION_CHOICES, value=DEFAULT_DURATION, label="Độ dài video tối đa",
                                          info="Video càng dài càng tốn token. Chi phí là ước tính.")
                with gr.Accordion("Tuỳ chọn nâng cao", open=False):
                    english = gr.Checkbox(label="Xuất thêm bản tiếng Anh (+1 lượt gọi API)")
                    split = gr.Checkbox(label="Tách cảnh (mỗi cảnh một đoạn mô tả)", value=False)
                    seg_on = gr.Checkbox(label=f"Tách prompt theo đoạn {config.CLIP_SEC:g} giây", value=True,
                                         info="Video dài hơn 1 clip: mỗi đoạn một prompt để tạo riêng rồi ghép.")
                    context = gr.Textbox(label="Ngữ cảnh bổ sung", lines=2,
                                         placeholder="vd: video quảng cáo sản phẩm, nhân vật là đầu bếp",
                                         info="Gửi kèm khi phân tích để AI hiểu video đúng hơn.")
                    dialogue = gr.Textbox(label="Lời thoại thay thế", lines=3,
                                          placeholder="Để trống để giữ lời thoại gốc của video",
                                          info="Thay phần lời thoại trong ngoặc { }. Sửa xong bấm "
                                               "'Viết lại prompt', không tốn token.")
                btn = gr.Button("Phân tích video", variant="primary", size="lg")
                rebtn = gr.Button("Viết lại prompt (không phân tích lại)", variant="secondary")
            with gr.Column(scale=7, min_width=420):
                out_usage = gr.Markdown("", elem_classes="status-box")
                out_vi = gr.Textbox(label="Prompt tiếng Việt", lines=12, interactive=True, buttons=["copy"])
                out_en = gr.Textbox(label="Prompt tiếng Anh", lines=6, interactive=True, buttons=["copy"])
                out_neg = gr.Textbox(label="Negative prompt", lines=2, interactive=True, buttons=["copy"])
                with gr.Row():
                    out_params = gr.Code(label="Thông số gợi ý", language="json")
                    out_social = gr.Textbox(label="Gợi ý bài đăng", lines=8, buttons=["copy"])
                with gr.Accordion("Tải kết quả", open=True):
                    with gr.Row():
                        out_csv = gr.File(label="Excel (.csv)", interactive=False)
                        out_txt = gr.File(label="Văn bản (.txt)", interactive=False)
                        out_zip = gr.File(label="Trọn gói (.zip)", interactive=False)
                with gr.Accordion(f"Prompt theo từng đoạn {config.CLIP_SEC:g} giây", open=True):
                    seg_msg = gr.Markdown("")
                    seg_vi, seg_en = [], []
                    for i in range(SEG_N):
                        seg_vi.append(gr.Textbox(label=f"Đoạn {i + 1}", lines=6, buttons=["copy"],
                                                 interactive=True, visible=False))
                        seg_en.append(gr.Textbox(label=f"Đoạn {i + 1} (tiếng Anh)", lines=6, buttons=["copy"],
                                                 interactive=True, visible=False))
                with gr.Accordion("Dữ liệu phân tích (JSON, có thể chỉnh sửa)", open=False):
                    out_json = gr.Code(language="json", interactive=True)

    # ---------------- Tách đoạn ----------------
    with gr.Tab("Tách đoạn"):
        gr.Markdown(
            f"Dán prompt có lời thoại dài trong ngoặc `{{ }}`. Công cụ chia lời thoại thành nhiều đoạn vừa một clip "
            f"{config.CLIP_SEC:g} giây, mỗi đoạn là một prompt đầy đủ (giữ nguyên nhân vật, giọng, bối cảnh) kèm "
            "câu nối mạch. Không gọi API.", elem_classes="tab-intro")
        with gr.Row():
            with gr.Column(scale=3):
                s_prompt = gr.Textbox(label="Prompt có lời thoại dài", lines=8)
                s_use = gr.Button("Lấy prompt từ tab Phân tích video", size="sm", variant="secondary")
            with gr.Column(scale=1, min_width=260):
                s_words = gr.Number(value=library.words_per_clip(), precision=0, minimum=5, maximum=80,
                                    label="Số chữ tối đa mỗi đoạn",
                                    info=f"Nói thong thả khoảng {textutil.max_words(config.CLIP_SEC)} chữ / clip.")
                s_btn = gr.Button("Tách đoạn", variant="primary")
        s_msg = gr.Markdown("", elem_classes="status-box")
        s_boxes = [gr.Textbox(label=f"Đoạn {i + 1}", lines=6, buttons=["copy"], interactive=True, visible=False)
                   for i in range(SEG_N)]
        s_btn.click(split_long_prompt, [s_prompt, s_words], [s_msg] + s_boxes)
        s_use.click(lambda s: s, out_vi, s_prompt)

    # ---------------- Thư viện prompt ----------------
    with gr.Tab("Thư viện prompt"):
        gr.Markdown(
            "Nhập prompt từ dữ liệu Google Flow (Google Takeout) và tạo biến thể mới từ các prompt mẫu. Biến thể "
            "được lưu vào thư viện để lần sau không trùng lặp. Chỉ bước tạo biến thể gọi API.",
            elem_classes="tab-intro")
        with gr.Row():
            l_dir = gr.Textbox(value=str(library.FLOW_DIR), label="Thư mục Takeout (Google Flow)", scale=5)
            l_scan = gr.Button("Nhập dữ liệu", scale=1, variant="secondary")
        with gr.Row(equal_height=False):
            with gr.Column(scale=3):
                l_seeds = gr.Textbox(label="ID prompt mẫu", placeholder="vd: 12, 35, 60 (để trống để tự chọn)",
                                     info="Tự chọn ưu tiên prompt được đánh giá tốt, ít dùng và đa dạng nội dung.")
                l_ctx = gr.Textbox(label="Yêu cầu bổ sung", lines=3,
                                   placeholder="vd: chủ đề mẹo nấu ăn nhanh; giọng vui vẻ, năng động")
                l_mode = gr.Radio([("Chỉ đổi lời thoại (giữ cảnh, ít token)", "dialogue"),
                                   ("Đổi cả cảnh và lời thoại", "full")], value="dialogue", label="Cách tạo biến thể")
            with gr.Column(scale=2, min_width=280):
                with gr.Row():
                    l_n = gr.Number(value=5, precision=0, minimum=1, maximum=50, label="Số prompt",
                                    info="1-50")
                    l_len = gr.Number(value=library.DEFAULT_CLONE_SEC, precision=0, minimum=1, maximum=120,
                                      label="Độ dài video (giây)",
                                      info=f"Mặc định {library.DEFAULT_CLONE_SEC} giây")
                l_nodate = gr.Checkbox(value=False, label="Không nhắc ngày tháng cụ thể",
                                       info="Lời thoại dùng cách nói chung, bản nào còn ngày cụ thể sẽ bị loại.")
                l_btn = gr.Button("Tạo biến thể", variant="primary", size="lg")
        l_msg = gr.Markdown("", elem_classes="status-box")
        with gr.Row():
            l_csv = gr.File(label="Excel (.csv)", interactive=False)
            l_file = gr.File(label="Văn bản (.txt)", interactive=False)
            l_zip = gr.File(label="Trọn gói (.zip)", interactive=False)
        l_social = gr.Textbox(label="Gợi ý bài đăng", lines=8, buttons=["copy"])
        l_boxes = [gr.Textbox(lines=6, buttons=["copy"], interactive=True, visible=False) for _ in range(LIB_N)]
        with gr.Accordion("Quản lý thư viện", open=False):
            with gr.Row():
                l_view = gr.Dropdown(LIB_VIEWS, value="all", label="Hiển thị", scale=2)
                l_ids = gr.Textbox(label="ID cần đánh giá", placeholder="vd: 5, 18", scale=2)
                l_good = gr.Button("Đánh giá tốt", scale=1)
                l_bad = gr.Button("Không dùng", scale=1)
                l_clear = gr.Button("Bỏ đánh giá", scale=1)
            l_rate_msg = gr.Markdown("")
            l_table = gr.Dataframe(headers=["ID", "Nguồn", "Đánh giá", "Số lần làm mẫu", "Tiêu đề / Tóm tắt",
                                            "Lời thoại"], interactive=False, wrap=True, max_height=600)
        l_scan.click(lib_scan, [l_dir, l_view], [l_msg, l_table])
        l_view.change(_lib_table, l_view, l_table)
        l_good.click(lambda i, v: lib_rate(i, 1, v), [l_ids, l_view], [l_rate_msg, l_table])
        l_bad.click(lambda i, v: lib_rate(i, -1, v), [l_ids, l_view], [l_rate_msg, l_table])
        l_clear.click(lambda i, v: lib_rate(i, 0, v), [l_ids, l_view], [l_rate_msg, l_table])
        l_btn.click(clone_run, [api_key, l_seeds, l_mode, l_n, l_ctx, l_view, l_len, l_nodate],
                    [l_msg, l_csv, l_file, l_zip, l_table, l_social] + l_boxes)
        demo.load(_lib_table, l_view, l_table)

    # ---------------- Danh sách prompt ----------------
    with gr.Tab("Danh sách prompt"):
        gr.Markdown("Tìm kiếm toàn bộ prompt trong thư viện (không cần gõ dấu, mới nhất lên trên). Chọn một dòng "
                    "để xem đầy đủ và sao chép.", elem_classes="tab-intro")
        with gr.Row():
            ls_q = gr.Textbox(label="Tìm kiếm", placeholder="Từ khoá hoặc #ID", scale=4)
            ls_view = gr.Dropdown(LIST_VIEWS, value="all", label="Nguồn", scale=2)
            ls_size = gr.Dropdown([20, 50, 100], value=20, label="Mỗi trang", scale=1)
            ls_btn = gr.Button("Tìm", variant="primary", scale=1)
        with gr.Row():
            ls_prev = gr.Button("‹ Trang trước", size="sm")
            ls_page = gr.Number(value=1, precision=0, minimum=1, label="Trang", scale=0, min_width=90)
            ls_next = gr.Button("Trang sau ›", size="sm")
            ls_info = gr.Markdown("")
        ls_ids = gr.State([])
        ls_sel = gr.State(None)
        ls_table = gr.Dataframe(headers=["ID", "Ngày", "Nguồn", "Đánh giá", "Số chữ", "Lời thoại", "Tiêu đề / Tóm tắt"],
                                interactive=False, wrap=True, max_height=650)
        with gr.Group():
            ls_head = gr.Markdown("")
            ls_detail = gr.Textbox(label="Prompt đầy đủ", lines=10, buttons=["copy"])
            ls_social = gr.Textbox(label="Gợi ý bài đăng", lines=6, buttons=["copy"])
        with gr.Row():
            ls_good = gr.Button("Đánh giá tốt", size="sm")
            ls_bad = gr.Button("Không dùng", size="sm")
            ls_clear = gr.Button("Bỏ đánh giá", size="sm")
            ls_seed = gr.Button("Dùng làm mẫu", size="sm", variant="secondary")
            ls_soc_btn = gr.Button("Tạo gợi ý bài đăng", size="sm", variant="secondary")
        ls_inputs = [ls_q, ls_view, ls_size]
        ls_out = [ls_info, ls_table, ls_ids, ls_page]
        ls_btn.click(lambda *a: list_run(*a, 1), ls_inputs, ls_out)
        ls_q.submit(lambda *a: list_run(*a, 1), ls_inputs, ls_out)
        for comp in (ls_view, ls_size):
            comp.change(lambda *a: list_run(*a, 1), ls_inputs, ls_out)
        ls_page.submit(list_run, ls_inputs + [ls_page], ls_out)
        ls_prev.click(lambda *a: list_page(*a, -1), ls_inputs + [ls_page], ls_out)
        ls_next.click(lambda *a: list_page(*a, 1), ls_inputs + [ls_page], ls_out)
        ls_table.select(list_select, ls_ids, [ls_head, ls_detail, ls_sel, ls_social])
        ls_soc_btn.click(list_social, [api_key, ls_sel], ls_social)
        ls_good.click(lambda s, *a: list_rate(s, 1, *a), [ls_sel] + ls_inputs + [ls_page], ls_out)
        ls_bad.click(lambda s, *a: list_rate(s, -1, *a), [ls_sel] + ls_inputs + [ls_page], ls_out)
        ls_clear.click(lambda s, *a: list_rate(s, 0, *a), [ls_sel] + ls_inputs + [ls_page], ls_out)
        ls_seed.click(list_use_seed, [ls_sel, l_seeds], l_seeds)
        demo.load(lambda *a: list_run(*a, 1), ls_inputs, ls_out)

    # ---------------- Tạo hàng loạt ----------------
    with gr.Tab("Tạo hàng loạt"):
        gr.Markdown(
            "Dán link 3-5 video mẫu. AI học phong cách (cách quay, kiểu nhân vật, giọng điệu) rồi viết nhiều prompt "
            "mới tương tự nhưng không trùng nội dung. Ước tính: 50 prompt từ 5 video ≈ 0,2-0,3 USD. Video nguồn "
            "đã phân tích được lưu lại để dùng lại miễn phí.", elem_classes="tab-intro")
        with gr.Row(equal_height=False):
            with gr.Column(scale=3):
                b_links = gr.Textbox(label="Link video mẫu (mỗi dòng một link)", lines=7,
                                     placeholder="https://www.tiktok.com/@.../video/...\nhttps://www.facebook.com/reel/...")
                b_note = gr.Textbox(label="Yêu cầu bổ sung", lines=2,
                                    placeholder="vd: chủ đề review đồ công nghệ; giọng trẻ trung; bối cảnh văn phòng")
            with gr.Column(scale=2, min_width=280):
                b_n = gr.Number(value=5, precision=0, minimum=1, maximum=100, label="Số prompt cần tạo",
                                info="1-100. Mỗi lượt gọi viết tối đa 20 prompt.")
                with gr.Row():
                    b_target = gr.Dropdown(TARGET_CHOICES, value="veo", label="Model đích")
                    b_platform = gr.Dropdown(PLATFORM_CHOICES, value="none", label="Nền tảng đăng")
                b_dur = gr.Dropdown(DURATION_CHOICES, value=DEFAULT_DURATION, label="Độ dài video nguồn tối đa")
                b_btn = gr.Button("Tạo prompt hàng loạt", variant="primary", size="lg")
        b_msg = gr.Markdown("", elem_classes="status-box")
        with gr.Row():
            b_csv = gr.File(label="Excel (.csv)", interactive=False)
            b_txt = gr.File(label="Văn bản (.txt)", interactive=False)
            b_zip = gr.File(label="Trọn gói (.zip)", interactive=False)
        b_table = gr.Dataframe(headers=["STT", "Chủ đề", "Lời thoại", "Số chữ", "Prompt", "Bài đăng"],
                               interactive=False, wrap=True, max_height=700)
        b_btn.click(batch_run, [api_key, b_links, b_n, b_note, b_target, b_platform, b_dur],
                    [b_msg, b_table, b_csv, b_txt, b_zip])

    # ---------------- Tải video ----------------
    with gr.Tab("Tải video"):
        gr.Markdown(
            "Tải video (MP4) hoặc âm thanh (MP3) từ link TikTok / Facebook công khai. Không gọi AI, không cần API "
            "key. Chỉ tải nội dung bạn có quyền sử dụng. File trên máy chủ tự xoá sau khoảng 1 giờ.",
            elem_classes="tab-intro")
        dl_link = gr.Textbox(label="Link TikTok / Facebook",
                             placeholder="https://www.tiktok.com/@.../video/...")
        with gr.Row():
            dl_mp4 = gr.Button("Tải video MP4", variant="primary")
            dl_mp3 = gr.Button("Tải âm thanh MP3", variant="secondary")
        dl_msg = gr.Markdown("", elem_classes="status-box")
        dl_file = gr.File(label="File tải về", interactive=False)
        dl_mp4.click(save_mp4, dl_link, [dl_file, dl_msg])
        dl_mp3.click(save_mp3, dl_link, [dl_file, dl_msg])

    # ---------------- Lịch sử ----------------
    with gr.Tab("Lịch sử"):
        gr.Markdown("Lịch sử phân tích của API key đang dùng.", elem_classes="tab-intro")
        with gr.Row():
            hload = gr.Button("Tải lịch sử", variant="secondary", scale=1)
            hid = gr.Number(label="ID cần mở", precision=0, scale=1)
            hbtn = gr.Button("Mở", variant="primary", scale=1)
        hist = gr.Dataframe(headers=["ID", "Thời gian", "Nguồn", "Model", "Nền tảng", "Prompt"],
                            interactive=False, wrap=True)
        h_vi = gr.Textbox(label="Prompt tiếng Việt", lines=8, buttons=["copy"])
        h_en = gr.Textbox(label="Prompt tiếng Anh", lines=5, buttons=["copy"])
        h_json = gr.Code(label="Dữ liệu phân tích (JSON)", language="json")
        hload.click(show_history, api_key, hist)
        hbtn.click(load_history, [api_key, hid], [h_vi, h_en, h_json])

    gr.HTML('<div id="app-footer">PromptReel · Powered by Google Gemini</div>')

    btn.click(run_analysis, [api_key, vid, link, max_dur, target, platform, split, english, dialogue, seg_on,
                             context],
              [out_vi, out_en, out_neg, out_params, out_social, out_usage, out_json, state, hist, seg_msg]
              + seg_vi + seg_en + [out_csv, out_txt, out_zip])
    rebtn.click(rerender, [api_key, state, out_json, target, platform, english, dialogue, seg_on],
                [out_vi, out_en, out_neg, out_params, out_social, out_usage, seg_msg] + seg_vi + seg_en
                + [out_csv, out_txt, out_zip])


def _check_password(username: str, password: str) -> bool:
    """Mật khẩu chung: tên đăng nhập nhập gì cũng được, chỉ kiểm tra mật khẩu."""
    return hmac.compare_digest((password or "").encode(), config.APP_PASSWORD.encode())


if __name__ == "__main__":
    auth = None
    if config.APP_PASSWORD:
        auth = _check_password
    else:
        print("CẢNH BÁO: chưa đặt APP_PASSWORD trong .env, ai vào được link cũng dùng được app.")
    demo.launch(
        inbrowser=True,
        auth=auth,
        auth_message="Nhập mật khẩu để truy cập PromptReel.",
        theme=THEME,
        css=CSS,
    )
