# streamable_http — MCP Streamable HTTP 原生实现

本目录用官方 MCP SDK 的 **Streamable HTTP** 传输，把同一套 flomo 工具暴露成 HTTP 服务。
核心命题只有一句：**协议层无状态 + 显式应用层状态 + 按工具固定响应形态**。

它不是代理层，也不包一层自定义 RPC：`server.py` 里是货真价实的 `@mcp.tool()` 声明，
`client.py` 里是官方 `streamable_http_client` + `ClientSession`。
做的唯一"额外"设计是按工具把响应形态拆成 SSE 与一次性 JSON 两类，并让进度按需推送。

---

## 1. 定位

| 维度 | 本实现的做法 |
| :--- | :--- |
| 传输 | MCP Streamable HTTP（`POST` + `text/event-stream` 或 `application/json`） |
| 协议状态 | **无状态**：不下发 `mcp-session-id`，不维护独立 GET 推送流，每个 POST 独立完成握手 |
| 应用状态 | **显式**：笔记数据在 `flomo.py` 的进程内库里，不寄存在传输层会话上 |
| 响应形态 | 按工具固定：写/搜走 SSE，读/删走 JSON（两个 `FastMCP` 实例实现） |
| 进度 | 按需：客户端订阅（`progress_callback`）才有 `notifications/progress` 帧 |
| 错误 | 业务/参数/配置错误落 `isError` 工具结果；只有传输层问题才是 JSON-RPC 错误 |

与 `src/` 的 stdio 版关系：工具名、`description`、`inputSchema` 逐字段一致（有测试守卫）；
差别只在传输层——stdio 是进程内管道，本目录是 HTTP 端点。

---

## 2. 目录结构与文件职责

```
streamable_http/
├── __init__.py    # 包说明：为何三文件、为何 flomo.py 是副本、运行方式（无副作用导入）
├── server.py      # 服务端：两个 FastMCP 实例 + Starlette 组合 app + CLI 启动入口
├── client.py      # 客户端：按端点分流调用，演示订阅/不订阅进度
├── flomo.py       # 业务 Service 层：src/flomo.py 的逐字节副本（禁止修改）
└── README.md      # 本文档
```

| 文件 | 关键内容 |
| :--- | :--- |
| `server.py` | `STREAM_PATH`/`JSON_PATH` 常量；`get_client()` 统一配置与地址安全校验；`_build_mcp()` 唯一的服务级差异是 `json_response`；4 个工具；`_asgi_route()` 取 SDK 内部路由；`_lifespan()` 同时启动两个 session manager；`app`；`main()` |
| `client.py` | `on_progress()` 进度回调；`connect()` 传输→会话→initialize 的上下文管理；`run()` 全链路演示（写→搜→读→删）；`main()` 参数解析 |
| `flomo.py` | `FlomoClient`：`write_note`（mock.test 短路 / 真实 webhook）、`search_note`、`read_note`、`delete_note`，类级共享的 `_mock_database` |

---

## 3. 为什么是三个文件，为什么 `flomo.py` 是副本

**为什么三文件。** 一份"能跑的最小 HTTP MCP"天然是三块：服务端（协议 + 工具注册）、
客户端（证明服务端形态可用）、业务层（怎么读写笔记）。业务层与 MCP 协议无关，
单独成文件才能被单测、被其他入口（stdio 版、LangChain 版）复用。

**为什么 `flomo.py` 不 import `src/flomo.py`。** `src/` 与 `streamable_http/` 是两个
独立的可运行入口，import 根不同（`src/server.py` 靠 `sys.path.append` 注入自身目录）。
复制一份可以让本目录自成一体、复制即用；而且 HTTP 版不允许顺手"改进"业务逻辑——
否则两套入口的行为会悄悄分叉。

**代价与守卫。** 副本会漂移，所以
`tests/test_streamable_http.py::test_flomo_copy_is_identical_to_src` 用 `read_bytes()`
**逐字节**比较 `streamable_http/flomo.py` 与 `src/flomo.py`：行尾、空白、BOM 的任何差异都会红。
要改业务逻辑，请改 `src/flomo.py` 后重新复制，**不要**直接编辑本目录的副本。

---

## 4. 端点与响应形态

| 端点 | 工具 | 响应媒体类型 | 内容 |
| :--- | :--- | :--- | :--- |
| `POST /mcp/stream` | `write_note`、`search_note` | `text/event-stream`（SSE） | 客户端订阅时先出 `notifications/progress` 帧（1/3→2/3→3/3、1/2→2/2），最后一帧是 `tools/call` 结果 |
| `POST /mcp/json` | `read_note`、`delete_note` | `application/json` | 一次性结果，无任何通知帧；即使客户端传了 `progress_callback` 也收不到进度 |

两个端点都是无状态：响应里没有 `mcp-session-id`，客户端 `get_session_id()` 返回 `None`。
`DELETE` 方法由 SDK 路由保留（有状态模式下用于终止会话），无状态模式下不命中任何会话。

**为什么必须是两个端点。** 官方 SDK 的 `json_response` 是 **server 级** 配置
（构建 `StreamableHTTPSessionManager` 时一次性传入），没有请求级的开关。
要"按工具固定媒体类型"，只能建两个实例：

1. `stream_mcp = FastMCP(..., json_response=False, streamable_http_path="/mcp/stream")`
2. `json_mcp = FastMCP(..., json_response=True, streamable_http_path="/mcp/json")`
3. Starlette 用**精确路径** `Route` 挂两个实例内部的 ASGI endpoint（不用 `Mount`，
   避免 `/mcp/stream` → `/mcp/stream/` 的 307 重定向）
4. 一个 `lifespan` 同时 `run()` 两个 `session_manager`（漏一个，该端点首个请求就会
   报 "No read stream writer available"）

---

## 5. 工具清单与 Schema 来源

| 工具 | 端点 | 签名 | 说明 |
| :--- | :--- | :--- | :--- |
| `write_note` | `/mcp/stream` | `content: str` | 写入笔记，3 步进度 |
| `search_note` | `/mcp/stream` | `keyword: str` | 按正文/标签检索，2 步进度 |
| `read_note` | `/mcp/json` | `id: int` | 按 ID 读取单条 |
| `delete_note` | `/mcp/json` | `id: int` | 按 ID 删除（ID=3 在 mock 里固定"权限不足"） |

Schema 来源：**函数签名 + 类型注解 + docstring**，由 FastMCP 自动翻译：

- `name` = 函数名；`inputSchema` = 参数类型注解生成的 JSON Schema；
- `description` = **docstring 原文**（例如 `"""Write note to flomo"""`）。

因此本目录四个工具的 docstring 必须与 `src/server.py` 逐字一致——多写一句参数说明
都会让 `description` 漂移，`test_tool_split_matches_stdio` 立刻失败。
详细的参数 / 返回 / 异常语义写成了函数体内的注释，而不是 docstring。

`ctx: Context` 是 FastMCP 按类型注解自动注入的，**不会**进入 `inputSchema`，
客户端不需要（也不应该）传它。

---

## 6. 运行

```bash
# 终端 A：启动服务端（无状态，两个端点）
FLOMO_API_URL=https://mock.test .venv/bin/python -m streamable_http.server --port 8766

# 终端 B：客户端演示（写/搜走流式端点，读/删走 JSON 端点）
.venv/bin/python -m streamable_http.client \
  --stream-url http://127.0.0.1:8766/mcp/stream \
  --json-url http://127.0.0.1:8766/mcp/json
```

预期输出（片段）：

```
[1] 流式端点（SSE，按需订阅进度）
    · 已连接 http://127.0.0.1:8766/mcp/stream（session=无（无状态））
    tools -> ['write_note', 'search_note']
    · 进度 1/3 校验参数与配置
    · 进度 2/3 提交到 flomo
    · 进度 3/3 写入完成
[2] write_note -> Write success: {'success': True, 'message': 'mock写入成功'}
    · 进度 1/2 开始检索
    · 进度 2/2 检索完成
[3] search_note -> Found 1 notes: [...]
[4] JSON 端点（application/json，一次性返回）
    · 已连接 http://127.0.0.1:8766/mcp/json（session=无（无状态））
    tools -> ['read_note', 'delete_note']
[5] read_note -> Note Details: {'id': 1, ...}
[6] delete_note -> 笔记 (ID: 2) 已成功删除
```

CLI 参数：`--host`（默认 `127.0.0.1`，环境变量 `MCP_HOST`）、`--port`（默认 `8766`，`MCP_PORT`）、
`--api-url`（覆盖 `FLOMO_API_URL`，仍会做安全校验）、`--log-level`。
安全规则：`FLOMO_API_URL` 只允许 `https`；`http` 仅限 `localhost` / `127.0.0.1` / `::1`，
否则 `get_client()` 抛 `UNSAFE_API_URL`（表现为 `isError` 结果，不会崩服务）。

---

## 7. 测试步骤

```bash
# 只跑本套件（端到端，真实 uvicorn + 真实 HTTP 分块传输）
.venv/bin/python -m pytest tests/test_streamable_http.py -v
# 预期：8 passed

# 静态检查（CI 同款口径）
.venv/bin/ruff check streamable_http tests/test_streamable_http.py
# 预期：All checks passed!
```

每条用例的断言点：

| # | 用例 | 断言点 |
| :--- | :--- | :--- |
| 1 | `test_tool_split_matches_stdio` | 工具拆分契约：`/mcp/stream` 只有 `{write_note, search_note}`、`/mcp/json` 只有 `{read_note, delete_note}`；两者并集等于 stdio 的 4 个工具，且 `description`、`inputSchema` **逐字段相等**（防 Schema 漂移） |
| 2 | `test_response_media_types` | 媒体类型：裸 httpx + `_meta.progressToken` 请求，流式端点 `content-type` 以 `text/event-stream` 开头且 body 含 `notifications/progress` 与 `Write success`；JSON 端点 `application/json` 且 body 不含任何 `notifications` |
| 3 | `test_stateless_both_endpoints` | 无状态无 session：两个端点 `get_session_id()` 均为 `None`，各自 `list_tools` 只返回本端点的 2 个工具 |
| 4 | `test_crud_chain` | CRUD 全链路：写→搜（命中 1 条）→读 ID=1→删 ID=2→再搜"生活"为 0 条（证明删除写进共享内存库） |
| 5 | `test_progress_is_on_demand` | 按需进度：`write_note` 订阅后序号恰为 `[1,2,3]`、`search_note` 为 `[1,2]`；`search_note` 不传回调时无回调但结果正常；JSON 端点即使订阅也收不到进度 |
| 6 | `test_errors_are_is_error_results` | `isError` 语义：空 keyword、`id="abc"` 类型错误、`delete_note(3)` 权限不足三者均为 `isError=True` 且文本含原因；随后 `read_note(1)` 仍成功（错误不污染连接） |
| 7 | `test_unconfigured_api_url_degrades_to_is_error` | 未配置地址降级：`monkeypatch` 把 `server.api_url` 置空后，两个端点都返回 `isError` 且提示"未配置 FLOMO_API_URL"，服务不崩 |
| 8 | `test_flomo_copy_is_identical_to_src` | 副本一致：`streamable_http/flomo.py` 与 `src/flomo.py` **字节相等** |

测试细节：`FLOMO_API_URL=https://mock.test` 在导入 `server` 之前用 `os.environ.setdefault` 固定，
`FlomoClient.write_note` 对含 `mock.test` 的地址直接短路返回，所以**不触网、不写真实 flomo**；
`endpoints` fixture 是 module 作用域（两个 session manager 的 `run()` 只能执行一次），
用例间靠 `_reset_database` 重置类级内存库来隔离数据。

---

## 8. 实测结果

本次修订（仅增注释与文档，未改行为）在 macOS + Python 3.11.14、`mcp` 1.30.0、
`starlette` 1.10.0、`uvicorn` 0.56.0 下实际执行：

```
.venv/bin/python -m pytest tests/test_streamable_http.py -v   →  8 passed in 0.67s
.venv/bin/ruff check streamable_http tests/test_streamable_http.py  →  All checks passed!
git status --short streamable_http/flomo.py                    →  （无输出，副本未改动）
```

---

## 9. 排查表

| 现象 | 常见原因 | 处理 |
| :--- | :--- | :--- |
| 客户端能连上但一直不显进度，或首个结果要等十几秒才到 | 反向代理 / 网关（Nginx、ALB、CDN）缓冲了 SSE：`proxy_buffering on`、`gzip` 压缩、或缓冲整个 body | 对 `/mcp/stream` 关缓冲与压缩：`proxy_buffering off; proxy_cache off; gzip off;`，并把读超时调大；同时确认响应头是 `text/event-stream` 而不是被改写 |
| `list_tools` 只看到 2 个工具，或模型只能调用一半能力 | 工具被拆到两个端点：`/mcp/stream` 是写/搜，`/mcp/json` 是读/删 | 客户端 / Host 配置里**两个端点都接**，并把两次 `tools/list` 合并后再交给模型（本目录 `client.py` 就是这样演示的） |
| 有状态客户端报错：找不到会话、`400` / `404`，或调用前必须"先 initialize 再复用" | 服务端是无状态：不下发 `mcp-session-id`，请求落到另一个副本也没有会话可查 | 客户端不要在请求里硬塞旧的 `mcp-session-id`，也不要假设会话可复用；每个 POST 独立握手即可。确实需要会话 / 服务端主动推送时，改成 `stateless_http=False` 并配粘性路由 |
| 写完再搜搜不到，或两个端点数据不一致 | 数据在**进程内**的类级 `_mock_database`：多进程 / 多副本各自一份，重启即丢；测试之间也会串扰 | 单进程单副本演示没问题；多副本请换成外部共享存储。测试里用 `_reset_database` 重置种子数据 |
| 启动后某个端点首个请求报 `No read stream writer available` | `lifespan` 里只 `run()` 了一个 `session_manager` | 两个实例必须各自进入 `async with ... .run()`，见 `_lifespan()` |
| 请求被 307 重定向到带尾斜杠的路径 | 用 `Mount` 挂载导致路径规范化 | 用精确路径 `Route` 注册（`_asgi_route()` 的做法） |
| 工具报 `UNSAFE_API_URL` / `未配置 FLOMO_API_URL` | 地址非 https（且非回环），或环境变量没设 | 生产配 https；本机联调可用 `http://127.0.0.1`；`python -m streamable_http.server` 时把变量前置 |

---

## 10. 已知限制

1. **未实现鉴权**：端点没有 Token / mTLS / 限流，只适合本机或可信内网。
   默认 `--host 127.0.0.1` 就是出于这个考虑；公网部署前必须补鉴权与配额。
2. **笔记库是进程内存**：`flomo.py` 的 `FlomoClient._mock_database` 是类级共享列表，
   进程退出即丢失、多副本不共享。生产应替换为持久化存储（数据库 / flomo API）。
3. **无服务端主动推送**：`stateless_http=True` 不保留独立 GET 流，服务端不能主动发消息
   （采样请求、服务端通知都不可用）；需要时应改 `stateless_http=False` 并为会话配置粘性路由。
4. **工具清单分裂**：两个端点各 2 个工具，客户端必须合并；无法在单个端点看到完整 4 个。
5. **进度粒度固定**：进度步数是写死在工具里的（写 3 步、搜 2 步），不是按数据量动态计算。
