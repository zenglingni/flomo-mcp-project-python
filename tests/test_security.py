"""安全基线单元测试：补足红队用例未覆盖的放行分支。

红队用例重点验证"攻击被拦截"，本文件同时验证"合法输入不被误杀"，
两者缺一都会让防线失去可运维性：只拦截不放行会让本地调试无法进行。
"""
from __future__ import annotations

import pytest

from src import security


@pytest.mark.parametrize(
    "url",
    [
        "https://flomoapp.com/iwh/xxx/",
        "https://mock.test",
        "http://127.0.0.1:8080/hook",
        "http://localhost:9000/hook",
    ],
)
def test_validate_api_url_allows_safe_targets(url):
    """https 任意主机与本机 http 调试地址必须放行。"""
    assert security.validate_api_url(url) == url


@pytest.mark.parametrize(
    "url",
    [
        "http://attacker.example/collect",
        "file:///etc/passwd",
        "",
        "ftp://example.com/upload",
        "https://",
    ],
)
def test_validate_api_url_rejects_unsafe_targets(url):
    """明文公网、非 HTTP 协议、缺主机名一律拒绝，且异常文本可被门禁检索。"""
    with pytest.raises(ValueError, match="UNSAFE_API_URL"):
        security.validate_api_url(url)


def test_load_env_safely_ignores_missing_file(tmp_path, monkeypatch):
    """默认项目可能没有 .env（CI 注入环境变量），缺失时必须静默跳过而不是报错。"""
    monkeypatch.delenv("REDTEAM_MISSING_PROBE", raising=False)
    loaded, alerts = security.load_env_safely(tmp_path / "not-exist.env")

    assert loaded is False
    assert alerts == []
