"""Cấu hình chung. Đọc từ biến môi trường / file .env."""
import json
import os
from pathlib import Path

try:
    from dotenv import load_dotenv

    load_dotenv(Path(__file__).resolve().parent.parent / ".env")
except ImportError:  # python-dotenv là tùy chọn
    pass

ROOT = Path(__file__).resolve().parent.parent

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
# 1 = giao diện web bắt mỗi người tự nhập API key, KHÔNG dùng key trong .env (an toàn khi chia sẻ app).
# 0 = nếu ô API key để trống thì dùng key trong .env. (CLI luôn dùng key trong .env hoặc --api-key.)
REQUIRE_USER_KEY = os.getenv("REQUIRE_USER_KEY", "1").strip() not in ("0", "false", "no", "")
# Mật khẩu chung để vào trang (bắt buộc khi đưa app lên internet). Để trống = không cần đăng nhập.
APP_PASSWORD = os.getenv("APP_PASSWORD", "")
# Tên model đổi rất nhanh -> để trong .env, kiểm tra trang giá của Google.
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash")
API_TIMEOUT_SEC = int(os.getenv("API_TIMEOUT_SEC", "300"))

# Các mức giới hạn độ dài video cho người dùng chọn (giây). Mặc định = MAX_DURATION_SEC.
DURATION_CHOICES = [20, 30, 50, 80, 120, 160]
MAX_DURATION_LIMIT = float(os.getenv("MAX_DURATION_LIMIT", "160"))  # trần cứng, không chọn vượt được
DURATION_CHOICES = [d for d in DURATION_CHOICES if d <= MAX_DURATION_LIMIT] or [int(MAX_DURATION_LIMIT)]
MAX_DURATION_SEC = min(float(os.getenv("MAX_DURATION_SEC", "20")), MAX_DURATION_LIMIT)
MAX_FILE_MB = float(os.getenv("MAX_FILE_MB", "300"))
# Tab "Tải video / MP3": không gọi AI nên không tốn token, chỉ giới hạn để tránh tải file quá lớn.
DOWNLOAD_MAX_DURATION = float(os.getenv("DOWNLOAD_MAX_DURATION", "1800"))  # giây (30 phút)
DOWNLOAD_MAX_MB = float(os.getenv("DOWNLOAD_MAX_MB", "500"))
ALLOWED_EXTS = {".mp4", ".mov", ".webm"}
MIME_TYPES = {".mp4": "video/mp4", ".mov": "video/quicktime", ".webm": "video/webm"}

# --- Kiểm soát chi phí ---
# Trần token output mỗi lần gọi (gồm cả token "suy nghĩ" của model, vẫn bị tính tiền).
MAX_OUTPUT_TOKENS = int(os.getenv("MAX_OUTPUT_TOKENS", "4096"))
# Video > 30 giây có nhiều cảnh hơn -> JSON dài hơn, cần trần output cao hơn để không bị cắt cụt.
MAX_OUTPUT_TOKENS_LONG = int(os.getenv("MAX_OUTPUT_TOKENS_LONG", "8192"))


def resolve_max_duration(value) -> float:
    """Giới hạn người dùng chọn, kẹp trong [1, MAX_DURATION_LIMIT]. Không hợp lệ -> mặc định."""
    try:
        v = float(value)
    except (TypeError, ValueError):
        return MAX_DURATION_SEC
    return max(1.0, min(v, MAX_DURATION_LIMIT))
# Số lần gọi API tối đa mỗi ngày (0 = không giới hạn). Tính cả lần thử lại và lần dịch.
DAILY_CALL_LIMIT = int(os.getenv("DAILY_CALL_LIMIT", "50"))
# Số tiền ước tính tối đa mỗi ngày, USD (0 = không giới hạn).
DAILY_BUDGET_USD = float(os.getenv("DAILY_BUDGET_USD", "1"))
# Số lần thử lại khi JSON lỗi.
JSON_RETRIES = int(os.getenv("JSON_RETRIES", "1"))
# Mức suy nghĩ (vd: low). Để trống = mặc định của model. Model cũ có thể không hỗ trợ.
THINKING_LEVEL = os.getenv("THINKING_LEVEL", "").strip()
# Giá USD / 1 triệu token, chỉ để ƯỚC TÍNH (giá chuẩn Flash từ 1/1/2027 theo plan). Kiểm tra trang giá Google.
PRICE_INPUT_PER_M = float(os.getenv("PRICE_INPUT_PER_M", "1.5"))
PRICE_OUTPUT_PER_M = float(os.getenv("PRICE_OUTPUT_PER_M", "7.5"))

DB_PATH =Path(os.getenv("HISTORY_DB", ROOT / "history.db"))

with open(Path(__file__).with_name("presets.json"), encoding="utf-8-sig") as f:
    PRESETS = json.load(f)

PLATFORMS: dict = PRESETS["platforms"]
TARGETS: dict = PRESETS["targets"]
POST: dict = PRESETS.get("post", {})
# Độ dài tối đa mỗi clip của model tạo video (Veo 3 trên Google Flow: 8 giây) -> tách prompt theo đoạn.
CLIP_SEC = float(os.getenv("VEO_CLIP_SEC", "8"))
