# langchain-implementation：LangChain + FastAPI 的 flomo 流式实现

## 1. 项目定位与技术栈

在**不改动** `src/` 与 `streamable_http/` 的前提下，用 LangChain 的 `RunnableSequence`
重写 flomo 笔记读写，并把链上**具名步骤**（`run_name`）直接映射成 SSE 进度帧。

核心验证目标：不做任何业务埋点，仅靠 `chain.astream_events(version="v2")` 的事件流，
就能得到"进度 → 结果 → 错误"三类服务端推送；客户端再用 httpx 逐帧解析并识别截断流。

| 组件 | 用途 | `requirements.txt` 约束 | 本次实测版本 |
| :--- | :--- | :--- | :--- |
| Python | 运行时（使用 `asyncio.timeout`，需 3.11+） | — | 3.11.14 |
| langchain-core | `RunnableSequence` / `with_retry` / `StructuredTool` / `astream_events` | `>=0.3,<0.4` | 0.3.86 |
| FastAPI | 路由、参数校验、异常映射、`StreamingResponse` | `>=0.115` | 0.168.3 |
| uvicorn | ASGI 服务器 | `>=0.30` | 0.56.0 |
| httpx | 上游 webhook 调用 + 客户端（`stream` / `MockTransport`） | `>=0.27` | 0.29.0 |
| pytest | 端到端与单测 | `>=8.0` | 9.2.0 |
| pydantic | 数据契约与配置（由 FastAPI 带入） | 间接依赖 | 2.14.4 |

## 2. 目录结构与文件职责

```text
langchain-implementation/
├── README.md                          # 本文件
├── requirements.txt                   # 独立依赖，不改仓库根 requirements.txt
├── flomo.py                           # 业务层：契约、Mock 库、写/搜/读/删链、LangChain 工具
├── server.py                          # 服务层：FastAPI 路由 + SSE 帧生成 + 错误映射
├── client.py                          # 客户端：httpx 连接池 + SSE 解析 + 结果聚合 + CLI 演示
└── tests/
    └── test_langchain_streamable.py   # 13 条用例：链契约、HTTP 流、错误分层、客户端、重试
```

| 文件 | 职责 | 关键边界 |
| :--- | :--- | :--- |
| `flomo.py` | `WriteNoteInput` 等 Pydantic 契约；`FlomoService` 的内存库与四个业务步骤；`build_write_chain` / `build_search_chain` / `build_read_chain` / `build_delete_chain` 组装链；`build_tools` 暴露 `StructuredTool` | 只做单次业务调用，不管 SSE 分帧/心跳/总超时；`with_retry` 只包在 `submit` 步骤上；出网固定 `trust_env=False`、`follow_redirects=False` |
| `server.py` | 六个路由；`_stream_chain` 把链事件翻译成 `progress` / `result` / `error` 帧；心跳、总超时、断连取消；`X-Request-ID` 与统一错误体 | 不承载业务逻辑；流式端点开流后无法改状态码，失败只能用 `error` 帧表达 |
| `client.py` | `FlomoSSEClient` 的流式与 JSON 调用；SSE 解析（多行 `data`、注释帧、事件 ID）；结果聚合与截断流判定；`run()` 为端到端演示 | 不在每次请求新建 client（丢连接池）；不把"没有终止事件"当成功 |
| `tests/test_langchain_streamable.py` | 后台线程拉起真实 uvicorn（随机端口），用 httpx 流式读取真实分块行为 | 不用 `TestClient`（会缓冲整个响应体，无法验证逐帧到达） |

## 3. 安装

复用仓库根目录的 `.venv`（独立依赖文件，不影响根 `requirements.txt`）：

```bash
# 在仓库根目录执行
.venv/bin/pip install -r langchain-implementation/requirements.txt
```

跑静态检查需要 `ruff`（来自根 `requirements-dev.txt`，若 `.venv` 中尚未安装）：

```bash
.venv/bin/pip install -r requirements-dev.txt
```

## 4. 环境变量

| 变量 | 默认值 | 作用 | 边界行为 |
| :--- | :--- | :--- | :--- |
| `FLOMO_API_URL` | 空 | flomo IWH Webhook 地址 | 为空时服务照常启动、`/healthz` 正常，只有写笔记时才返回 `config_error` |
| `FLOMO_TIMEOUT_S` | `10` | 单次上游 HTTP 超时（不含重试累计） | 非法数值回退默认值并记 warning，不阻断启动 |
| `FLOMO_MAX_ATTEMPTS` | `3` | `submit` 步骤最大尝试次数（含首次） | 透传给 `with_retry(stop_after_attempt=...)` |
| `FLOMO_BACKOFF_BASE_S` | `0.2` | 指数退避基值 | 仅用于调参与文档说明 |
| `FLOMO_BACKOFF_MAX_S` | `2.0` | 指数退避上限 | 同上 |
| `SSE_HEARTBEAT_S` | `10` | 队列空闲多久发一条 `: ping` 注释帧 | 过大会被网关判定 idle 断开 |
| `SSE_TOTAL_TIMEOUT_S` | `60` | 整条链（含重试）的总超时 | 超时以 `error` 帧 `tool_timeout` 收尾 |

**`mock.test` 短路行为**：`submit_write` 里只要 URL 含 `mock.test` 就直接返回
`{"status": 200, "message": "mock写入成功"}`，不会发起任何真实网络请求。
因此本地演示与测试统一使用 `FLOMO_API_URL=https://mock.test`。

**URL 安全白名单**：`https` 一律允许；`http` 仅允许 `localhost` / `127.0.0.1` / `::1`；
其余（`file://`、公网 `http://` 等）一律抛 `FlomoConfigError`（`UNSAFE_API_URL`）。

## 5. 接口说明

| 方法 | 路径 | 媒体类型 | 说明 |
| :--- | :--- | :--- | :--- |
| GET | `/healthz` | JSON | 存活探针，不触达上游 |
| GET | `/v1/tools` | JSON | LangChain 工具清单（名称/描述/Schema/是否流式） |
| POST | `/v1/notes` | `text/event-stream` | 写笔记：`validate → submit → finalize` |
| POST | `/v1/notes/search` | `text/event-stream` | 搜索：`validate → search` |
| GET | `/v1/notes/{id}` | JSON | 读取单条笔记 |
| DELETE | `/v1/notes/{id}` | JSON | 删除笔记 |

### 5.1 请求与响应示例

```bash
curl -s http://127.0.0.1:8766/healthz
# {"status":"ok","api_url_configured":true,"engine":"langchain"}

curl -s http://127.0.0.1:8766/v1/tools
# {"tools":[{"name":"write_note","description":"Write note to flomo","streaming":true,"input_schema":{...}}, ...]}

curl -s -X POST http://127.0.0.1:8766/v1/notes \
  -H 'content-type: application/json' -d '{"content":"LangChain #AI"}'
curl -s -X POST http://127.0.0.1:8766/v1/notes/search \
  -H 'content-type: application/json' -d '{"keyword":"AI"}'
curl -s http://127.0.0.1:8766/v1/notes/1
# {"id":1,"content":"今天学习了 MCP 协议 #AI","tag":"AI"}
```

### 5.2 SSE 帧格式

每帧三个字段，**空行结尾**分帧：

```text
id: <自增序号，从 1 开始>
event: <progress | result | error>
data: <单行 JSON，UTF-8 不转义>

```

写笔记的完整帧序列：

```text
id: 1
event: progress
data: {"step":1,"total":3,"message":"校验参数与配置"}

id: 2
event: progress
data: {"step":2,"total":3,"message":"提交到 flomo"}

id: 3
event: progress
data: {"step":3,"total":3,"message":"写入完成"}

id: 4
event: result
data: {"success":true,"message":"mock写入成功"}

```

搜索的结果帧形如：

```text
id: 3
event: result
data: {"keyword":"AI","total":1,"notes":[{"id":1,"content":"今天学习了 MCP 协议 #AI","tag":"AI"}]}
```

| 事件 | 载荷字段 | 何时发送 |
| :--- | :--- | :--- |
| `progress` | `step` / `total` / `message` | 链上具名节点 `on_chain_start` 命中阶段表时 |
| `result` | 写：`success` / `message`；搜：`keyword` / `total` / `notes` | 根链 `on_chain_end` 且 `parent_ids` 为空时 |
| `error` | `code` / `message` | 链内抛出异常、总超时、配置缺失等；此后流立即结束 |

另有心跳注释帧 `: ping`（客户端与解析器必须忽略以 `:` 开头的行），
用于在链路长时间无事件时避免中间代理按 idle 超时掐断连接。

### 5.3 错误码

JSON 端点的错误体统一为：

```json
{"error": {"code": "note_not_found", "message": "找不到 ID 为 999 的笔记", "request_id": "8f2c1d4e9a7b3c60"}}
```

| code | HTTP | 触发点 | 说明 |
| :--- | :--- | :--- | :--- |
| `invalid_request` | 422 | FastAPI `RequestValidationError` | 参数/路径校验失败，`message` 含字段级原因（如 `body.content: Value error, content 不能为空白`） |
| `validation_error` | 422 | `FlomoValidationError` | 预留给语义校验，当前代码路径未触发 |
| `note_not_found` | 404 | `NoteNotFoundError` | 读取/删除不存在的 ID |
| `permission_denied` | 403 | `PermissionDeniedError` | 删除 ID=3（Mock 固定规则） |
| `upstream_error` | 502 | `UpstreamError` | 上游返回非 2xx 且不是 5xx/429 |
| `config_error` | 500 | `FlomoConfigError` | 未配置、URL 非法或不在安全白名单内 |
| `flomo_error` | 502 | `FlomoError` 基类 | 未细分的业务异常兜底 |
| `tool_timeout` | —（SSE `error` 帧） | `asyncio.timeout(SSE_TOTAL_TIMEOUT_S)` | 整条链执行超时 |
| `internal_error` | 500 / SSE `error` 帧 | 未预期异常 | 完整堆栈只写日志，响应体不含内部细节 |

注意：**流式端点一旦开流，HTTP 状态码已经是 200**，之后的失败只能用 `error` 帧表达；
这也是参数校验必须在开流前完成（得到 JSON 422）的原因。

客户端侧的 `FlomoClientError.code` 分为四类：`network_error`（连不上/超时）、
`http_error`（流式端点非 200）、`protocol_error`（帧格式错误 / 帧数超限 / 流被截断）、
`remote_error`（服务端回了 `error` 帧，如删 ID=3 的 403）。

## 6. 运行方式

目录名含连字符，**不能**用 `python -m langchain_implementation.server` 导入，直接以脚本启动。
以下命令均在仓库根目录执行（与根 `README.md` 中「LangChain 实现（SSE）」小节一致）：

```bash
# dev：前台运行，带调试日志
FLOMO_API_URL=https://mock.test .venv/bin/python langchain-implementation/server.py \
  --port 8766 --log-level debug

# start：后台常驻（把日志落到文件）
FLOMO_API_URL=https://mock.test nohup .venv/bin/python langchain-implementation/server.py \
  --port 8766 > /tmp/flomo-langchain.log 2>&1 &

# 等价的 uvicorn CLI 方式（便于加 --reload 等参数）
FLOMO_API_URL=https://mock.test .venv/bin/uvicorn server:app \
  --app-dir langchain-implementation --host 127.0.0.1 --port 8766
```

启动参数：`--host`（默认 `127.0.0.1`）、`--port`（默认 `8766`）、
`--api-url`（覆盖 `FLOMO_API_URL`）、`--log-level`（默认 `info`）。

### 手工联调步骤与预期输出

```bash
# 终端 A
FLOMO_API_URL=https://mock.test .venv/bin/python langchain-implementation/server.py --port 8766
# 终端 B
.venv/bin/python langchain-implementation/client.py --base-url http://127.0.0.1:8766
```

终端 B 的预期输出（本次实际运行结果）：

```text
[1] /healthz -> {'status': 'ok', 'api_url_configured': True, 'engine': 'langchain'}
[2] /v1/tools -> ['write_note', 'search_note', 'read_note', 'delete_note']
[3] 写入（逐帧输出）
  · 进度 1/3 校验参数与配置
  · 进度 2/3 提交到 flomo
  · 进度 3/3 写入完成
  · result {"success": true, "message": "mock写入成功"}
[4] 搜索（逐帧输出）
  · 进度 1/2 开始检索
  · 进度 2/2 检索完成
  · result {"keyword": "AI", "total": 1, "notes": [{"id": 1, "content": "今天学习了 MCP 协议 #AI", "tag": "AI"}]}
[5] 读取 -> {'id': 1, 'content': '今天学习了 MCP 协议 #AI', 'tag': 'AI'}
[6] 删除 -> {'success': True, 'message': '笔记 (ID: 2) 已成功删除'}
```

想直观看"逐帧到达"而不是一次打印完，可用：

```bash
curl -N -s -X POST http://127.0.0.1:8766/v1/notes \
  -H 'content-type: application/json' -d '{"content":"LangChain #AI"}'
```

## 7. 测试步骤

测试不依赖外部服务：`FLOMO_API_URL` 固定为 `https://mock.test`，
服务端由用例在后台线程用真实 uvicorn 在随机端口拉起。

```bash
# 1) 安装依赖
.venv/bin/pip install -r langchain-implementation/requirements.txt

# 2) 跑本套件（预期 13 passed）
.venv/bin/python -m pytest langchain-implementation/tests -v

# 3) 静态检查（预期 All checks passed!）
.venv/bin/ruff check langchain-implementation
```

13 条用例与覆盖点：

| # | 用例 | 覆盖点 |
| :--- | :--- | :--- |
| 1 | `test_chain_stage_events_are_ordered` | 写链 `validate → submit → finalize`、搜链 `validate → search` 的 `run_name` 事件顺序（进度帧的源头） |
| 2 | `test_healthz_and_tool_manifest` | `/healthz` 的 `engine=langchain`；`/v1/tools` 四个工具名、`streaming` 标记、Schema 含 `properties` |
| 3 | `test_write_stream_order_and_completeness` | 写流为 3 progress + 1 result；`text/event-stream`；事件 ID `1..4` 连续；进度 `(1,3)(2,3)(3,3)`；结果文案逐字一致 |
| 4 | `test_search_stream` | 搜流为 2 progress + 1 result；`(1,2)(2,2)`；关键词 `AI` 命中 ID=1 |
| 5 | `test_json_read_delete_and_consistency` | JSON 读写删；删除后 404 `note_not_found`；再搜「生活」为 0（同一份内存库） |
| 6 | `test_error_mapping` | 删 ID=3 → 403 `permission_denied`；读 999 → 404 且带 `request_id`；`/v1/notes/0` → 422 `invalid_request` |
| 7 | `test_validation_errors` | 空白 `content`、空 `keyword`、`content` 类型错误均在开流前返回 422 |
| 8 | `test_stream_error_event_when_config_missing` | 清空 `api_url` 后流以 `error` 帧收尾，`code=config_error`，且全程无 `result` |
| 9 | `test_client_end_to_end` | 客户端与真实服务端协同：`progress_steps`、结果聚合、JSON 调用、删 ID=3 抛 `remote_error` 且含 403 |
| 10 | `test_client_detects_truncated_stream` | 只有 progress 的伪流判为 `protocol_error`，不当成功 |
| 11 | `test_format_content_and_payload` | 换行统一、空行折叠、首尾去空白、标签去重保序；webhook 载荷只含 `content` |
| 12 | `test_with_retry_then_success` | 首次 503、第二次 200：`with_retry` 生效，调用 2 次后成功 |
| 13 | `test_with_retry_exhausted` | 持续 500：重试恰好 `max_attempts` 次后抛 `RetryableUpstreamError` |

## 8. 实测结果

本次运行环境：macOS，Python 3.11.14，pytest 9.2.0（2026-12-18）。

```text
$ .venv/bin/python -m pytest langchain-implementation/tests -v
...
langchain-implementation/tests/test_langchain_streamable.py::test_with_retry_exhausted PASSED [100%]

============================== 13 passed in 3.05s ==============================

$ .venv/bin/ruff check langchain-implementation
All checks passed!
```

客户端联调输出见上一节，与预期一致（3 段写入进度、2 段搜索进度、JSON 读删正常）。

## 9. 常见问题排查

| 现象 | 可能原因 | 处理 |
| :--- | :--- | :--- |
| 进度帧"一次性全到"，`curl` 看不到逐条输出 | 反向代理/网关缓冲响应（nginx `proxy_buffering`、CDN、公司代理），或中间层对响应做了 gzip | 已带 `X-Accel-Buffering: no` 与 `Cache-Control: no-cache`；仍无效则关掉网关的 `proxy_buffering`、调大 `proxy_read_timeout`，并用 `curl -N` 复测 |
| TLS 报错（`CERTIFICATE_VERIFY_FAILED` / `SSL: WRONG_VERSION_NUMBER`） | 代码固定 `trust_env=False`，不走系统/环境变量代理；企业根证书未进 `certifi` 时自签链校验失败 | 本机联调改用 `http://127.0.0.1`（白名单内）；确需经企业 CA 时通过 `FlomoSettings.transport` 注入自定义 transport |
| 写链首次请求明显慢（首帧 progress 迟到） | 首次 import `langchain_core` 与首次建立 httpx 连接的一次性开销 | 属冷启动成本，预热一次 `/healthz` + 一次写请求即可；不影响后续请求 |
| 客户端抛 `protocol_error: SSE 流结束但未收到 result/error 终止事件` | 流被中途掐断：网关/负载均衡 read timeout、进程被重启、连接被重置（总超时不会触发这条，服务端会先发 `tool_timeout`） | 调大 `SSE_TOTAL_TIMEOUT_S` 与网关 read timeout；确认 `SSE_HEARTBEAT_S` 小于网关 idle 超时 |
| 客户端抛 `http_error`（流式端点非 200） | 请求在开流前就失败：`content`/`keyword` 空白、`id < 1`、`content` 为空 | 看错误体里的 `error.code`：`invalid_request` 即参数问题，按 422 处理 |
| 收到 `error` 帧且 `code=config_error` | `FLOMO_API_URL` 为空，或地址不是 https / 本机回环 | 设置 `FLOMO_API_URL=https://mock.test` 或真实 webhook 地址 |
| 删 `/v1/notes/3` 返回 403 | 设计如此，ID=3 是固定的权限不足演示 | 换其他 ID；真实权限模型不在本实现范围内 |
| 启动报 `address already in use` | 端口被占用 | 换 `--port`，或先停掉旧进程 |
| 请求 `/v1/notes/abc` 返回 422 | 路径参数类型校验失败 | 按 `invalid_request` 处理，改用正整数 ID |

## 10. 已知限制

1. **笔记库是进程内存**：`FlomoService._mock_database` 为类级 `list`，重启即丢，多副本不共享。
2. **无鉴权、无限流**：默认只监听 `127.0.0.1`，公网部署必须叠加 Token / mTLS 与限流。
3. **ID=3 固定 403** 是 Mock 演示规则，不代表真实权限模型。
4. **读/删无流式进度**：单步操作走一次性 JSON，只有写/搜提供 SSE。
5. **SSE 不支持断线续传**：未实现 `Last-Event-ID`，事件 ID 仅用于排障与乱序检测；断流后只能整次重试。
6. **配置在导入时固化**：`settings` / `service` / 链都是模块级单例，改环境变量需重启进程。
7. **重试只覆盖 `submit` 步骤**，且 5xx 重试会拉长总耗时，受 `SSE_TOTAL_TIMEOUT_S` 约束。
8. **只有单条笔记的写入接口**，没有批量写入、更新与分页搜索。
9. **依赖 Python 3.11+**（`asyncio.timeout`），目录名含连字符导致不能 `python -m` 启动。
