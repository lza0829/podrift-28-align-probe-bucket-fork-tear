from __future__ import annotations
import os
import sys
from pathlib import Path

import pytest

# 让 `import app...` 可用，且每个测试用独立临时库。
BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))


@pytest.fixture()
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("PODRIFT_DB", str(tmp_path / "test.db"))
    # 重新导入，确保 config/db 读到新的环境变量
    for mod in list(sys.modules):
        if mod == "app" or mod.startswith("app."):
            del sys.modules[mod]
    from fastapi.testclient import TestClient
    from app.main import app

    # raise_server_exceptions=False：让未捕获异常落成 500 响应，
    # 便于断言「半截失败整笔回滚」而不是让异常穿透测试。
    with TestClient(app, raise_server_exceptions=False) as c:
        yield c
