import os
from datetime import timedelta, timezone
from pathlib import Path

import pytest

from lac.pipeline import load_rules

TZ = timezone(timedelta(hours=8))


@pytest.fixture(scope="session")
def cfg():
    return load_rules()


@pytest.fixture(scope="session")
def platform_repo():
    """OSS Alarm Intelligence repo 的本機路徑，由環境變數 OSS_ALARM_REPO 指定。"""
    value = os.environ.get("OSS_ALARM_REPO", "")
    path = Path(value) if value else None
    if not path or not (path / "workers" / "lib" / "normalize.js").is_file():
        pytest.skip("未設定 OSS_ALARM_REPO，略過平台合約測試")
    return path
