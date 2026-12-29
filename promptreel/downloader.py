"""Tải video từ link TikTok / Facebook bằng yt-dlp.

Lưu ý: chỉ dùng với video bạn có quyền sử dụng; tải video có thể vi phạm điều khoản của nền tảng.
yt-dlp hay bị hỏng khi TikTok/Facebook đổi giao diện -> cập nhật: pip install -U yt-dlp
"""
from __future__ import annotations

import re
import shutil
import tempfile
import time
from pathlib import Path
from urllib.parse import urlparse

from . import config
from .video import VideoError

ALLOWED_DOMAINS = {
    "tiktok": ("tiktok.com",),
    "facebook": ("facebook.com", "fb.watch", "fb.com"),
}


def detect_site(url: str) -> str | None:
    host = (urlparse(url.strip()).hostname or "").lower()
    for site, domains in ALLOWED_DOMAINS.items():
        if any(host == d or host.endswith("." + d) for d in domains):
            return site
    return None


def is_url(s: str) -> bool:
    return bool(s) and s.strip().lower().startswith(("http://", "https://"))


class _Quiet:
    def debug(self, msg): pass
    def info(self, msg): pass
    def warning(self, msg): pass
    def error(self, msg): pass


def download(url: str, progress=None, max_duration: float | None = None) -> tuple[str, str]:
    """Tải video (≤ 720p) để PHÂN TÍCH. Trả (đường dẫn file, thư mục tạm). Gọi cleanup() khi xong."""
    opts = {
        # ≤ 720p là đủ để phân tích, đỡ tốn dung lượng
        "format": "bv*[height<=720][ext=mp4]+ba[ext=m4a]/b[height<=720][ext=mp4]/bv*[height<=720]+ba/b[height<=720]/b",
        "merge_output_format": "mp4",
        "outtmpl": "video.%(ext)s",
    }
    return _fetch(url, opts, config.resolve_max_duration(max_duration), progress, config.ALLOWED_EXTS)


def save_media(url: str, kind: str = "mp4", progress=None) -> tuple[str, str]:
    """Tải về để NGƯỜI DÙNG LƯU: kind='mp4' (video chất lượng tốt nhất ≤ 1080p) hoặc 'mp3' (chỉ âm thanh).

    Trả (đường dẫn file, thư mục tạm). Không gọi API AI nên không tốn token.
    """
    if not shutil.which("ffmpeg"):
        raise VideoError("Cần cài ffmpeg để tải " + ("MP3" if kind == "mp3" else "video")
                         + ". Mở PowerShell, chạy: winget install Gyan.FFmpeg rồi mở lại app.")
    name = "%(title).70B [%(id)s].%(ext)s"
    if kind == "mp3":
        opts = {
            # Tách âm thanh từ chính video (không lấy "nhạc gốc" riêng của TikTok, có thể dài/khác video)
            "format": "b[acodec!=none][vcodec!=none]/bv*+ba/b",
            "format_sort": ["res:480"],  # chỉ cần âm thanh -> lấy bản video nhẹ
            "outtmpl": name,
            "postprocessors": [{"key": "FFmpegExtractAudio", "preferredcodec": "mp3",
                                "preferredquality": "192"}],
        }
        exts = {".mp3"}
    elif kind == "mp4":
        opts = {
            "format": "bv*+ba/b",
            # Ưu tiên H.264 (mở được trên mọi máy), rồi mới tới độ phân giải ≤ 1080p
            "format_sort": ["vcodec:h264", "res:1080", "ext:mp4:m4a"],
            "merge_output_format": "mp4",
            "outtmpl": name,
        }
        exts = {".mp4"}
    else:
        raise ValueError(kind)
    path, tmp = _fetch(url, opts, config.DOWNLOAD_MAX_DURATION, progress, exts,
                       max_mb=config.DOWNLOAD_MAX_MB, what="video" if kind == "mp4" else "âm thanh")
    return _tidy_name(path), tmp


def _tidy_name(path: str) -> str:
    """Bỏ phần '40K views · 3.5K reactions ｜' mà Facebook chèn vào tiêu đề."""
    p = Path(path)
    new = re.sub(r"^[\d.,]+[KMB]?\s+views?\s*·\s*[\d.,]+[KMB]?\s+reactions?\s*[|｜]\s*", "", p.name, flags=re.I)
    if new != p.name and new:
        target = p.with_name(new)
        p.rename(target)
        return str(target)
    return path


def _fetch(url: str, extra: dict, max_duration: float, progress, exts,
           max_mb: float | None = None, what: str = "video") -> tuple[str, str]:
    try:
        import yt_dlp
    except ImportError:
        raise VideoError("Chưa cài yt-dlp. Chạy: pip install yt-dlp")

    url = (url or "").strip()
    if not is_url(url):
        raise VideoError("Link không hợp lệ (phải bắt đầu bằng http:// hoặc https://).")
    if not detect_site(url):
        raise VideoError("Chỉ hỗ trợ link TikTok và Facebook.")

    tmp = tempfile.mkdtemp(prefix="prl_")
    opts = {
        "quiet": True, "no_warnings": True, "noplaylist": True, "logger": _Quiet(),
        "socket_timeout": 30, "retries": 3, "extractor_retries": 3,
        "max_filesize": int((max_mb or config.MAX_FILE_MB) * 1024 * 1024),
        "windowsfilenames": True,
        **extra,
    }
    opts["outtmpl"] = str(Path(tmp) / extra.get("outtmpl", "video.%(ext)s"))
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg:
        opts["ffmpeg_location"] = str(Path(ffmpeg).parent)

    last: Exception | None = None
    for attempt in range(3):  # TikTok hay chặn ngẫu nhiên -> thử lại vài lần
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                # 1) Đọc thông tin (chưa tải) để chặn video quá dài
                if progress:
                    progress("Đang đọc thông tin video từ link..." + (f" (lần {attempt + 1})" if attempt else ""))
                info = ydl.extract_info(url, download=False)
                if info.get("_type") == "playlist" or info.get("entries"):
                    raise VideoError("Link là danh sách/album nhiều video. Hãy dán link của một video.")
                dur = info.get("duration")
                if dur and dur > max_duration + 0.5:
                    hint = (" Hãy chọn mức 'Độ dài tối đa' cao hơn."
                            if max_duration < config.MAX_DURATION_LIMIT else "")
                    raise VideoError(f"Video trên link dài {dur:.0f} giây, vượt giới hạn "
                                     f"{max_duration:.0f} giây.{hint}")
                # 2) Tải luôn từ thông tin vừa đọc, không gửi thêm request trang web
                if progress:
                    progress(f"Đang tải {what} từ link...")
                ydl.process_ie_result(info, download=True)
            last = None
            break
        except VideoError:
            cleanup(tmp)
            raise
        except Exception as e:
            last = e
            if not _retryable(e):
                break
            time.sleep(2 * (attempt + 1))
    if last is not None:
        cleanup(tmp)
        raise VideoError(_friendly(last)) from last

    files = [p for p in Path(tmp).iterdir() if p.suffix.lower() in exts]
    if not files:
        cleanup(tmp)
        raise VideoError(f"Tải xong nhưng không có file {'/'.join(sorted(e[1:] for e in exts))} "
                         "(có thể file vượt dung lượng cho phép).")
    return str(files[0]), tmp


def cleanup(tmp: str | None) -> None:
    if tmp:
        shutil.rmtree(tmp, ignore_errors=True)


def _retryable(e: Exception) -> bool:
    low = str(e).lower()
    permanent = ("unsupported url", "private", "login", "cookies", "registered users",
                 "not available", "removed", "does not exist")
    return not any(p in low for p in permanent)


def _friendly(e: Exception) -> str:
    s = str(e)
    low = s.lower()
    if "login" in low or "cookies" in low or "private" in low or "registered users" in low:
        return ("Video riêng tư hoặc cần đăng nhập nên không tải được. "
                "Hãy tải video về máy rồi upload file.")
    if "ip address is blocked" in low or "http error 403" in low:
        return ("Nền tảng chặn tải từ mạng/IP này (hoặc video không tồn tại). Thử mạng khác, "
                "hoặc tải video về máy rồi upload file.")
    if "unsupported url" in low:
        return "Link không phải link video được hỗ trợ."
    if "unable to extract" in low or "unable to download" in low or "unexpected response" in low:
        return ("Không tải được video từ link (nền tảng có thể đã đổi cách hiển thị). "
                "Thử cập nhật: pip install -U yt-dlp, hoặc tải video về máy rồi upload file.")
    return f"Không tải được video từ link: {s[:300]}"
