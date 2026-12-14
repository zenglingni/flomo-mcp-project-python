"""
@file test_e2e.py
@desc L3 E2E 集成测试。通过 subprocess 启动真实 Server 进程进行 Stdio 通信。

测试策略：真实子进程 + 真实 stdio 管道，而不是 import 后直接调函数，也不是 mock。
    理由：L1/L2 已经把"函数逻辑"覆盖完了，这里唯一需要验证的是"进程真的能起来、
    真的能在管道上完成一次 JSON-RPC 握手并调用工具"——这类问题（import 路径错、
    __main__ 入口没写、stdout 被日志污染导致报文错位）只有换成真实进程才会暴露。
    全程把 FLOMO_API_URL 指向 mock 地址，因此即便真的走到 Service 也不会写脏真实账号。
覆盖范围：
1. 进程可启动：python src/server.py 能在 stdio 模式下常驻并响应，而不是启动即崩。
2. 握手流程：initialize → notifications/initialized → tools/list → tools/call。
3. 工具清单：至少包含 4 个业务工具。
4. 业务调用：search_note 返回的文本里带 "Found"。
5. 协议校验：整段会话落盘成 trace，交给 L4 check_trace 状态机复核时序与配对。
依赖：pytest（asyncio 标记）、asyncio.subprocess（拉起子进程）、json（报文编解码）；
      同目录的 tests/check_trace.py（validate_trace 协议校验器），无第三方 mock 库。
"""
import asyncio
import json
import os
import sys

import pytest

from .check_trace import validate_trace

# 💡 用绝对路径定位被测脚本与抓包文件，保证从任意目录运行都一致
# 若用相对路径，pytest 的 rootdir 与当前工作目录不一致时会找不到 server.py
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SERVER_SCRIPT = os.path.join(PROJECT_ROOT, "src", "server.py")
# 待优化点：trace 文件名写死在项目根目录，并发执行（pytest-xdist）或多分支同时跑时会互相覆盖。
TRACE_FILE = os.path.join(PROJECT_ROOT, "test_trace.jsonl")

@pytest.mark.asyncio
async def test_e2e_handshake_and_call():
    """场景：以真实子进程方式启动 src/server.py，完整走一遍 MCP 会话。

    预期行为：initialize 返回 result；tools/list 至少包含 4 个业务工具；
              tools/call search_note 的文本含 "Found"；最后由 validate_trace 判定协议合规。
    为什么需要：这是"单元测试全绿但根本跑不起来"的唯一防线——
    包路径、入口写法、stdio 读写方式这三类问题在 import 式单测里完全不可见。
    """
    # 清理旧文件
    # 不清理的话，上次残留的 trace 会让 validate_trace 读到两段会话，出现莫名的"重复请求 ID"
    if os.path.exists(TRACE_FILE):
        os.remove(TRACE_FILE)
    
    # 拉起真实的 Python Server 进程
    env = os.environ.copy()
    # 💡 子进程是全新解释器，pytest.ini 里的 pythonpath=. 对它不生效，必须显式注入环境变量
    env["FLOMO_API_URL"] = "https://mock.test"
    # 💡 注入 PYTHONPATH：server.py 内部 `from flomo import FlomoClient` 依赖 src 目录在路径上；
    # 用 os.pathsep 拼接并保留原有值，避免把调用方已有的 PYTHONPATH 覆盖掉。
    env["PYTHONPATH"] = PROJECT_ROOT + os.pathsep + env.get("PYTHONPATH", "")

    # 💡 用 sys.executable 而不是裸 "python"，避免 CI 里 PATH 指向别的解释器
    # （常见事故：CI 的 python 没装 mcp 依赖，子进程启动即 ModuleNotFoundError，
    #  而这里读到的只是一行裸错误，断言失败信息会非常难读）
    process = await asyncio.create_subprocess_exec(
        sys.executable, SERVER_SCRIPT,
        # stdin/stdout 走管道传 JSON-RPC 报文；stderr 单独留管道，用于把底层异常打出来排障
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=env
    )

    with open(TRACE_FILE, 'w', encoding='utf-8') as trace:
        async def send(payload):
            # JSON-RPC over stdio 的报文分隔符是换行：子进程按行解析，必须补 "\n" 并 flush
            process.stdin.write((json.dumps(payload) + "\n").encode())
            await process.stdin.drain()
            # 双向落盘：只有同时记下 client->server 与 server->client，
            # check_trace 才能做 ID 配对与丢包检测
            trace.write(json.dumps({"direction": "client->server", "payload": payload}) + "\n")

        async def recv():
            # 读一行 = 读一条报文；若服务端往 stdout 打了任何非 JSON 日志，这里 json.loads 会直接炸
            line = await process.stdout.readline()
            msg = json.loads(line.decode())
            trace.write(json.dumps({"direction": "server->client", "payload": msg}) + "\n")
            return msg

        # 1. Initialize
        # 💡 修复核心：clientInfo 必须包含 version 字段！
        # MCP 的 pydantic 模型把 version 定义成必填，缺了会直接回 error 而不是 result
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
        # 子进程的异常栈只在 stderr 里，不主动捞出来，断言失败时就只剩一句"缺少 result"
        if "error" in res:
            stderr_output = (await process.stderr.read()).decode()
            print(f"❌ Server Stderr:\n{stderr_output}")
            
        assert "result" in res

        # 2. Initialized 通知
        # 协议要求握手完成后必须补发这条通知（不带 id），否则服务端不会进入就绪态
        await send({"jsonrpc": "2.0", "method": "notifications/initialized"})

        # 3. tools/list
        await send({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        res = await recv()
        # 💡 断言"至少包含"这四个工具：新增工具不会让用例变红，删工具依然会被拦住
        tool_names = {tool["name"] for tool in res["result"]["tools"]}
        assert {"write_note", "search_note", "read_note", "delete_note"} <= tool_names

        # 4. tools/call
        # 用 search_note 而不是 write_note：查询类调用在 mock 分支下无副作用，
        # 即使 FLOMO_API_URL 被误配也不会往真实账号写数据
        await send({"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "search_note", "arguments": {"keyword": "MCP"}}})
        res = await recv()
        assert "Found" in res["result"]["content"][0]["text"]

    # 先 terminate 再 wait：Stdio Server 不会自己退出，不杀进程会留下僵尸子进程拖住 pytest
    process.terminate()
    await process.wait()

    # 5. L4 协议校验
    # 待优化点：本用例只断言 result 存在，没有断言 isError 标记与 content 结构，
    # 业务层错误被包装成 isError=true 时这里发现不了（check_trace 也只校验协议骨架）。
    assert validate_trace(TRACE_FILE) is True
