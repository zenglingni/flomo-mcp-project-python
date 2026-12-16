"""
@file test_mock_server.py
@desc tests/samples/mock_server.py 的冒烟用例：守住"数据集注入"这条隐式契约。

测试策略：真实拉起子进程 + 真实 stdio 协议，不 import mock_server 模块。
    理由：mock_server 的价值恰恰在于"进程启动时把数据注入到真实 server"，
    import 式测试会绕开 import 顺序与 sys.path 注入，等于没测到关键路径。

覆盖范围：
1. 注入生效：检索 N005 应命中注入数据集里的第 5 条笔记。
   若有人把 FlomoClient._mock_database 从类属性改成实例属性（或改了 import 顺序），
    注入会静默失效——此时服务仍能正常启动、仍返回 "Found"，只是数据退回默认 3 条。
    这种退化不会报错，只能靠本用例的"专属标记"拦住。
2. 数据集缺失时快速失败：不能静默用默认数据继续跑，否则会产出残缺样本而不自知。
"""
import asyncio
import json
import os
import sys

import pytest

# 💡 与其它测试保持一致：支持 `python tests/test_mock_server.py` 直跑
current_dir = os.path.dirname(os.path.abspath(__file__))
project_root = os.path.dirname(current_dir)
if project_root not in sys.path:
    sys.path.insert(0, project_root)

MOCK_SERVER = os.path.join(project_root, "tests", "samples", "mock_server.py")


def _env(fixture: str | None = None) -> dict[str, str]:
    env = os.environ.copy()
    env["FLOMO_API_URL"] = "https://mock.test"
    # 子进程是全新解释器，pytest.ini 的 pythonpath 不生效，必须显式注入
    env["PYTHONPATH"] = project_root + os.pathsep + env.get("PYTHONPATH", "")
    if fixture is not None:
        env["FIXTURE"] = fixture
    return env


@pytest.mark.asyncio
async def test_mock_server_serves_injected_dataset():
    """场景：以真实子进程启动 mock_server，检索数据集里独有的笔记。

    预期行为：search_note("N005") 返回 "Found 1 notes" 且正文含"第5条笔记"、tag 为 N005。
    为什么需要：N005 是注入数据集独有的标记，默认内置 3 条笔记里不存在。
    一旦注入失效，服务依然能启动、依然返回 "Found"，只是悄悄退化成默认数据，
    最终会产出看似正常、实则与预期无关的样本。
    """
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        MOCK_SERVER,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=_env(),
    )
    try:

        async def send(payload):
            process.stdin.write((json.dumps(payload) + "\n").encode())
            await process.stdin.drain()

        async def recv():
            line = await asyncio.wait_for(process.stdout.readline(), timeout=15)
            # 子进程启动失败时 readline 会拿到空行；不主动捞 stderr 就只能看到一句断言失败
            if not line:
                stderr = (await process.stderr.read()).decode()
                raise AssertionError(f"mock_server 未返回任何报文，stderr:\n{stderr}")
            return json.loads(line.decode())

        await send(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "0.1.0",
                    "capabilities": {},
                    "clientInfo": {"name": "mock-server-smoke", "version": "1.0.0"},
                },
            }
        )
        await recv()
        await send({"jsonrpc": "2.0", "method": "notifications/initialized"})

        await send(
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": "search_note", "arguments": {"keyword": "N005"}},
            }
        )
        text = (await recv())["result"]["content"][0]["text"]

        assert "Found 1 notes" in text
        assert "第5条笔记" in text
        assert "'tag': 'N005'" in text
    finally:
        # Stdio Server 不会自己退出，不清理会留下僵尸子进程拖住 pytest
        process.terminate()
        await process.wait()


@pytest.mark.asyncio
async def test_mock_server_fails_loudly_when_fixture_missing():
    """场景：FIXTURE 指向一个不存在的文件。

    预期行为：进程以非 0 退出，且 stderr 明确提示数据集文件不存在。
    为什么需要：若缺失数据集时静默回落到默认 3 条笔记，样本生成会"成功"但内容错位，
    比直接失败更难发现。
    """
    missing = os.path.join(project_root, "tests", "samples", "not-exist-fixture.json")
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        MOCK_SERVER,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=_env(fixture=missing),
    )
    _, stderr = await asyncio.wait_for(process.communicate(), timeout=15)

    assert process.returncode != 0
    assert "数据集文件不存在" in stderr.decode()
