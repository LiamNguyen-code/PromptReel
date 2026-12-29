"""Lưu lịch sử và thống kê chi phí bằng SQLite.

KHÔNG lưu API key. Mỗi bản ghi chỉ có `key_id` = mã băm SHA-256 rút gọn của key (một chiều, không
khôi phục được key) để tách lịch sử và hạn mức của từng người dùng.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime

from . import config

_SCHEMA = """CREATE TABLE IF NOT EXISTS runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    filename TEXT,
    target TEXT,
    platform TEXT,
    analysis_json TEXT,
    prompt_vi TEXT,
    prompt_en TEXT,
    key_id TEXT
)"""

_USAGE_SCHEMA = """CREATE TABLE IF NOT EXISTS usage (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    day TEXT NOT NULL,
    kind TEXT,
    model TEXT,
    input_tokens INTEGER,
    output_tokens INTEGER,
    cost_usd REAL,
    key_id TEXT
)"""


# Bộ nhớ đệm phân tích video nguồn (theo link công khai) cho chức năng tạo hàng loạt:
# dùng lại không phải gọi API lần nữa.
_SOURCE_SCHEMA = """CREATE TABLE IF NOT EXISTS sources (
    url TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    analysis_json TEXT
)"""


def key_id(api_key: str | None) -> str:
    """Mã băm một chiều của API key (không thể suy ngược ra key)."""
    if not api_key:
        return ""
    # "v2p:" là salt từ tên cũ của app; giữ nguyên để lịch sử đã lưu vẫn khớp với key.
    return hashlib.sha256(("v2p:" + api_key.strip()).encode()).hexdigest()[:16]


def _conn():
    c = sqlite3.connect(config.DB_PATH)
    c.execute(_SCHEMA)
    c.execute(_USAGE_SCHEMA)
    c.execute(_SOURCE_SCHEMA)
    for table in ("runs", "usage"):  # nâng cấp DB cũ chưa có cột key_id
        cols = {r[1] for r in c.execute(f"PRAGMA table_info({table})")}
        if "key_id" not in cols:
            c.execute(f"ALTER TABLE {table} ADD COLUMN key_id TEXT")
    return c


def estimate_cost(input_tokens: int, output_tokens: int) -> float:
    return (input_tokens * config.PRICE_INPUT_PER_M + output_tokens * config.PRICE_OUTPUT_PER_M) / 1_000_000


def log_usage(kind: str, model: str, input_tokens: int, output_tokens: int, kid: str = "") -> float:
    cost = estimate_cost(input_tokens, output_tokens)
    now = datetime.now()
    with _conn() as c:
        c.execute(
            "INSERT INTO usage (created_at, day, kind, model, input_tokens, output_tokens, cost_usd, key_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (now.isoformat(timespec="seconds"), now.date().isoformat(), kind, model,
             input_tokens, output_tokens, cost, kid),
        )
    return cost


def usage_summary(kid: str | None = None, day: str | None = None) -> dict:
    """Tổng lượt gọi/token/chi phí ước tính hôm nay và từ trước đến nay. kid=None: tất cả key."""
    day = day or datetime.now().date().isoformat()
    q = ("SELECT COUNT(*), COALESCE(SUM(input_tokens),0), COALESCE(SUM(output_tokens),0), "
         "COALESCE(SUM(cost_usd),0) FROM usage WHERE 1=1")
    args: list = []
    if kid is not None:
        q += " AND COALESCE(key_id,'') = ?"
        args.append(kid)
    with _conn() as c:
        t = c.execute(q + " AND day = ?", (*args, day)).fetchone()
        a = c.execute(q, args).fetchone()
    keys = ["calls", "input_tokens", "output_tokens", "cost_usd"]
    return {"today": dict(zip(keys, t)), "all_time": dict(zip(keys, a))}


def save(filename: str, target: str, platform: str, analysis: dict, prompt_vi: str,
         prompt_en: str = "", kid: str = "") -> int:
    with _conn() as c:
        cur = c.execute(
            "INSERT INTO runs (created_at, filename, target, platform, analysis_json, prompt_vi, prompt_en, key_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (datetime.now().isoformat(timespec="seconds"), filename, target, platform,
             json.dumps(analysis, ensure_ascii=False), prompt_vi, prompt_en, kid),
        )
        return cur.lastrowid


def recent(kid: str | None = None, limit: int = 50) -> list[tuple]:
    q = "SELECT id, created_at, filename, target, platform, prompt_vi FROM runs"
    args: list = []
    if kid is not None:
        q += " WHERE COALESCE(key_id,'') = ?"
        args.append(kid)
    with _conn() as c:
        return c.execute(q + " ORDER BY id DESC LIMIT ?", (*args, limit)).fetchall()


def get(run_id: int, kid: str | None = None) -> dict | None:
    q = "SELECT id, created_at, filename, target, platform, analysis_json, prompt_vi, prompt_en FROM runs WHERE id = ?"
    args: list = [run_id]
    if kid is not None:
        q += " AND COALESCE(key_id,'') = ?"
        args.append(kid)
    with _conn() as c:
        row = c.execute(q, args).fetchone()
    if not row:
        return None
    keys = ["id", "created_at", "filename", "target", "platform", "analysis_json", "prompt_vi", "prompt_en"]
    d = dict(zip(keys, row))
    d["analysis"] = json.loads(d.pop("analysis_json") or "{}")
    return d


def get_source(url: str) -> dict | None:
    with _conn() as c:
        row = c.execute("SELECT analysis_json FROM sources WHERE url = ?", (url,)).fetchone()
    return json.loads(row[0]) if row else None


def save_source(url: str, analysis: dict) -> None:
    with _conn() as c:
        c.execute("INSERT OR REPLACE INTO sources (url, created_at, analysis_json) VALUES (?, ?, ?)",
                  (url, datetime.now().isoformat(timespec="seconds"), json.dumps(analysis, ensure_ascii=False)))
