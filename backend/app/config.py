from __future__ import annotations
import os
from pathlib import Path

PROJECT_NAME = "舱隙"

_DEFAULT_DB = Path(__file__).resolve().parents[2] / "data" / "podrift.db"


def db_path() -> Path:
    """每次调用都重新读环境变量，便于测试/多实例指向不同库。"""
    p = Path(os.environ.get("PODRIFT_DB", str(_DEFAULT_DB)))
    p.parent.mkdir(parents=True, exist_ok=True)
    return p
