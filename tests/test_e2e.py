"""
@file test_e2e.py
@desc L3 E2E 集成测试。通过 subprocess 启动真实 Server 进程进行 Stdio 通信。
"""
import asyncio
import json
import os
import sys

import pytest

from .check_trace import validate_trace

# 💡 用绝对路径定位被测脚本与抓包文件，保证从任意目录运行都一致
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SERVER_SCRIPT = os.path.join(PROJECT_ROOT, "src", "server.py")
TRACE_FILE = os.path.join(PROJECT_ROOT, "test_trace.jsonl")

@pytest.mark.asyncio
async def test_e2e_handshake_and_call():
    # 清理旧文件
    if os.path.exists(TRACE_FILE):
        os.remove(TRACE_FILE)
    
    # 拉起真实的 Python Server 进程
    env = os.environ.copy()
    env["FLOMO_API_URL"] = "https://mock.test"
    env["PYTHONPATH"] = PROJECT_ROOT + os.pathsep + env.get("PYTHONPATH", "")

    # 💡 用 sys.executable 而不是裸 "python"，避免 CI 里 PATH 指向别的解释器
    process = await asyncio.create_subprocess_exec(
        sys.executable, SERVER_SCRIPT,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=env
    )

    with open(TRACE_FILE, 'w', encoding='utf-8') as trace:
        async def send(payload):
            process.stdin.write((json.dumps(payload) + "\n").encode())
            await process.stdin.drain()
            trace.write(json.dumps({"direction": "client->server", "payload": payload}) + "\n")

        async def recv():
            line = await process.stdout.readline()
            msg = json.loads(line.decode())
            trace.write(json.dumps({"direction": "server->client", "payload": msg}) + "\n")
            return msg

        # 1. Initialize
        # 💡 修复核心：clientInfo 必须包含 version 字段！
        await send({
            "jsonrpc": "2.0", 
            "id": 1, 
            "method": "initialize", 
            "params": {
                "protocolVersion": "0.1.0", 
                "capabilities": {}, 
                "clientInfo": {
                    "name": "e2e-test",
                    "version": "1.0.0"  # 👈 补上这个
                }
            }
        })
        res = await recv()
        
        # 如果还是报错，就把底层的 stderr 打印出来
        if "error" in res:
            stderr_output = (await process.stderr.read()).decode()
            print(f"❌ Server Stderr:\n{stderr_output}")
            
        assert "result" in res

        # 2. Initialized 通知
        await send({"jsonrpc": "2.0", "method": "notifications/initialized"})

        # 3. tools/list
        await send({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        res = await recv()
        # 💡 断言"至少包含"这四个工具：新增工具不会让用例变红，删工具依然会被拦住
        tool_names = {tool["name"] for tool in res["result"]["tools"]}
        assert {"write_note", "search_note", "read_note", "delete_note"} <= tool_names

        # 4. tools/call
        await send({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "search_note", "arguments": {"keyword": "MCP"}}})
        res = await recv()
        assert "Found" in res["result"]["content"][0]["text"]

    process.terminate()
    await process.wait()

    # 5. L4 协议校验
    assert validate_trace(TRACE_FILE) is True