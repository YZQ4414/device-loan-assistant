"""路径、业务时点与课程大模型配置。"""
from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_SOURCE_DIR = BASE_DIR / "值班资料"
DEFAULT_DB_PATH = BASE_DIR / "data" / "borrow.db"

# 接班时点，逾期判断与界面默认业务日期都以它为准。
HANDOVER_AT = "2026-12-18 17:00"

# 交付要求：用自己的软件再借出 RB-04，借用人使用虚构代称。
DELIVERY_ASSET = "RB-04"
DELIVERY_BORROWER = "林嘉禾"
DELIVERY_TEACHER = "陈佑楷"
DELIVERY_AT = "2026-12-18 17:20"

load_dotenv(BASE_DIR / ".env")


def db_path() -> Path:
    """运行时数据库位置；BORROW_DB 可指向试用副本。"""
    raw = os.getenv("BORROW_DB", "").strip()
    return Path(raw).expanduser() if raw else DEFAULT_DB_PATH


def provider_config() -> dict:
    cfg = {
        "base_url": os.getenv("COURSE_BASE_URL", "").strip(),
        "api_key": os.getenv("COURSE_API_KEY", "").strip(),
        "model": os.getenv("COURSE_MODEL", "").strip(),
    }
    cfg["configured"] = bool(
        cfg["base_url"].startswith("https://") and cfg["api_key"] and cfg["model"]
    )
    return cfg
