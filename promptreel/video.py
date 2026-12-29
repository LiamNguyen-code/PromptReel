"""Kiểm tra và tiền xử lý video: metadata (ffmpeg/OpenCV), tách cảnh (PySceneDetect)."""
from __future__ import annotations

import re
import shutil
import subprocess
from dataclasses import dataclass, asdict
from pathlib import Path

from . import config


class VideoError(ValueError):
    """Lỗi video không hợp lệ (thông báo bằng tiếng Việt cho người dùng)."""


@dataclass
class VideoInfo:
    path: str
    duration: float
    width: int
    height: int
    fps: float
    size_mb: float

    @property
    def aspect_ratio(self) -> str:
        if not self.width or not self.height:
            return "không rõ"
        r = self.width / self.height
        known = {"16:9": 16 / 9, "9:16": 9 / 16, "1:1": 1.0, "4:5": 0.8, "4:3": 4 / 3, "21:9": 21 / 9}
        name, val = min(known.items(), key=lambda kv: abs(kv[1] - r))
        return name if abs(val - r) < 0.05 else f"{self.width}:{self.height}"

    def to_dict(self) -> dict:
        d = asdict(self)
        d["aspect_ratio"] = self.aspect_ratio
        return d


def _probe_ffmpeg(path: Path) -> tuple[float, int, int, float] | None:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return None
    proc = subprocess.run(
        [ffmpeg, "-hide_banner", "-i", str(path)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    out = proc.stderr
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", out)
    if not m:
        return None
    duration = int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3])
    width = height = 0
    fps = 0.0
    vm = re.search(r"Stream.*Video:.*?(\d{2,5})x(\d{2,5})", out)
    if vm:
        width, height = int(vm[1]), int(vm[2])
    fm = re.search(r"(\d+(?:\.\d+)?)\s*fps", out)
    if fm:
        fps = float(fm[1])
    # Video quay dọc trên điện thoại: kích thước lưu ngang nhưng có cờ xoay 90 độ
    if re.search(r"rotat\w*\D*-?(90|270)", out):
        width, height = height, width
    return duration, width, height, fps


def _probe_opencv(path: Path) -> tuple[float, int, int, float] | None:
    try:
        import cv2
    except ImportError:
        return None
    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        return None
    fps = cap.get(cv2.CAP_PROP_FPS) or 0.0
    frames = cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0
    w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    cap.release()
    if fps <= 0 or frames <= 0:
        return None
    return frames / fps, w, h, fps


def validate(path: str | Path, max_duration: float | None = None) -> VideoInfo:
    """Kiểm tra định dạng, dung lượng, độ dài. Ném VideoError nếu không hợp lệ."""
    max_duration = config.resolve_max_duration(max_duration)
    p = Path(path)
    if not p.is_file():
        raise VideoError(f"Không tìm thấy file: {p}")
    if p.suffix.lower() not in config.ALLOWED_EXTS:
        raise VideoError(
            f"Định dạng {p.suffix or '(không có)'} không được hỗ trợ. Chỉ nhận: "
            + ", ".join(sorted(config.ALLOWED_EXTS))
        )
    size_mb = p.stat().st_size / 1024 / 1024
    if size_mb > config.MAX_FILE_MB:
        raise VideoError(f"File quá lớn ({size_mb:.1f} MB). Giới hạn {config.MAX_FILE_MB:.0f} MB.")

    meta = _probe_ffmpeg(p) or _probe_opencv(p)
    if meta is None:
        raise VideoError("Không đọc được thông tin video (file hỏng hoặc thiếu ffmpeg).")
    duration, w, h, fps = meta
    if duration > max_duration + 0.05:
        hint = ("Hãy chọn mức 'Độ dài tối đa' cao hơn, hoặc cắt ngắn video."
                if max_duration < config.MAX_DURATION_LIMIT else "Hãy cắt ngắn video rồi thử lại.")
        raise VideoError(f"Video dài {duration:.1f} giây, vượt giới hạn {max_duration:.0f} giây. {hint}")
    return VideoInfo(str(p), round(duration, 2), w, h, round(fps, 2), round(size_mb, 2))


def detect_scenes(path: str | Path, threshold: float = 27.0) -> list[tuple[float, float]]:
    """Trả về danh sách (start, end) theo giây. Lỗi/không có thư viện -> danh sách rỗng."""
    try:
        from scenedetect import ContentDetector, detect
    except ImportError:
        return []
    try:
        scenes = detect(str(path), ContentDetector(threshold=threshold))
    except Exception:
        return []
    return [(round(s.get_seconds(), 2), round(e.get_seconds(), 2)) for s, e in scenes]
