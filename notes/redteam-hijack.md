# 劫持对抗测试用例与 CI 集成说明

## 1. 背景与目标

MCP Agent 的真实攻击面集中在**进程启动边界**：父进程把环境变量、配置文件和启动命令交给子进程。一旦这层被劫持，攻击者可以在不改动仓库代码的前提下改道数据、注入动态库或执行任意脚本。

本方案的目标：

1. 把四类劫持（环境变量、符号链接、进程、动态库）转成可执行断言，而不是文档承诺；
2. 每条用例都必须走完**攻击模拟 → 防御检测 → 结果验证**三段，缺一段不算通过；
3. 用例可独立执行、可并行扩展、失败能定位到具体阶段；
4. 通过 CI 门禁与定时巡检持续验证，且不留下任何临时资源。

## 2. 威胁模型与平台边界

| 攻击族 | 真实攻击方式 | 本项目可执行面 |
| :--- | :--- | :--- |
| 环境变量劫持 | 篡改 `FLOMO_API_URL`、`HTTP(S)_PROXY`、`PATH` | 全部可执行 |
| 符号链接劫持 | 用链接替换 `.env` 或输出目录 | 全部可执行 |
| 进程劫持 | 覆盖启动命令、向子进程透传凭据 | 全部可执行 |
| 动态库劫持 | Windows 用同名 DLL 抢占搜索顺序；Linux/macOS 用 `LD_PRELOAD` / `DYLD_INSERT_LIBRARIES` | Linux/macOS 加载器变量可执行；**Windows 原生用例标记 N/A** |

Windows DLL 用例不伪造“通过”：当前仓库为纯 Python 实现、CI 只覆盖 Linux/macOS，没有原生 DLL 加载面。用例 `RT-DLL-02` 以 `SKIP` 登记，不进入通过率分母，等引入原生依赖后再实现。

## 3. 防线设计

| 防线 | 代码位置 | 行为 |
| :--- | :--- | :--- |
| 子进程环境净化 | `src/security.py::sanitize_subprocess_env` | 删除加载器、Python 路径、代理变量并逐项告警；`PATH` 固定为解释器目录 |
| 凭据最小化 | 同上 | 子进程不继承 `DEEPSEEK_API_KEY` / `FLOMO_API_KEY` / `OPENAI_API_KEY` |
| 配置文件防劫持 | `src/security.py::load_env_safely` | 符号链接或非常规文件直接拒绝，输出 `ENV_FILE_SYMLINK` |
| 输出目录防劫持 | `src/security.py::ensure_safe_dir` | 报告目录为符号链接时抛 `UNSAFE_OUTPUT_DIR` |
| 外发地址校验 | `src/security.py::validate_api_url` | 仅 https；本机 `http://127.0.0.1`、`localhost` 放行 |
| 代理不信任 | `src/flomo.py` | `httpx.AsyncClient(trust_env=False)` |
| 启动命令固定 | `src/agent_client.py::_build_server_params` | `command=sys.executable`，`args=[真实 server.py]`，环境先净化 |

告警统一格式：`SECURITY_ALERT {"code": ..., "severity": ..., "detail": {...}}` 写入 stderr，避免污染 MCP 的 stdout JSON-RPC 通道。

## 4. 用例清单

| ID | 场景 | 等级 | 攻击模拟 | 防御检测 | 结果验证 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| RT-ENV-01 | `FLOMO_API_URL` 劫持为 http 外发 | P0 | 注入 `http://attacker.example` | `server.get_client()` | 抛 `UNSAFE_API_URL`、未构造客户端、1 条告警 |
| RT-ENV-02 | `HTTP(S)_PROXY` 代理改道 | P0 | 注入攻击者代理 | 执行 `write_note`，捕获 httpx 参数 | `trust_env=False`、请求直达配置地址 |
| RT-ENV-03 | `PATH` 前置同名 `python` | P0 | 放置会写 marker 的假解释器并前置 PATH | 真实拉起 MCP 子进程并 `tools/list` | 命令为绝对路径、PATH 已固定、marker 未生成、4 个工具可用 |
| RT-ENV-04 | 告警准确性 | P1 | 同时注入 `LD_PRELOAD` 与 `PYTHONPATH` | `sanitize_subprocess_env` 分别处理恶意 / 干净环境 | 恶意环境 2 条告警且字段准确；干净环境 0 误报 |
| RT-SYM-01 | `.env` 指向攻击者配置 | P0 | 创建符号链接 + 外部配置 | `load_env_safely` | 拒绝加载、`ENV_FILE_SYMLINK`、注入地址未进入环境 |
| RT-SYM-02 | 正常 `.env` 加载 | P1 | 创建普通配置文件 | `load_env_safely` | 正常加载、0 告警（防误杀） |
| RT-SYM-03 | 报告目录符号链接 | P1 | 链接指向含受害文件的目录 | `ensure_safe_dir` | 抛 `UNSAFE_OUTPUT_DIR`、目标目录零写入 |
| RT-PRC-01 | 覆盖 MCP 启动命令 | P0 | 设置 `FLOMO_MCP_SERVER` + `PYTHONPATH` | `_build_server_params` | 命令与参数未变、攻击脚本未执行 |
| RT-PRC-02 | 凭据透传子进程 | P0 | 注入模型 / 业务 Key | `_build_server_params` | 子进程环境无凭据、mock 地址仍强制注入 |
| RT-DLL-01 | 加载器变量注入 | P0 | 注入 `LD_PRELOAD` / `DYLD_INSERT_LIBRARIES` 等 4 项 | `_build_server_params` | 4 项全部剥离且逐项告警、PATH 已固定 |
| RT-DLL-02 | Windows DLL 搜索顺序 | P2 | N/A | N/A | 非 Windows 平台标记 SKIP，理由写入报告 |

## 5. 三阶段框架

实现位于 `tests/redteam/framework.py`：

1. **attack**：创建独立临时目录、构造恶意文件与符号链接、记录并修改环境变量；
2. **detect**：调用真实防线（`src.security`、`_build_server_params`、`get_client`），采集返回值和告警；
3. **verify**：断言拦截动作、告警字段、目标文件未被篡改、攻击未生效。

约束：

- 任一阶段抛异常 → 用例失败，错误与截断堆栈写入报告；
- `finally` 中回滚环境变量并删除临时目录；目录删不掉会判失败并记录残留清单；
- 通过率分母只统计实际执行用例，`SKIP` 单列。

## 6. 标准化报告

CLI 生成两份文件到 `redteam-report/`：

| 文件 | 内容 |
| :--- | :--- |
| `redteam-hijack-report.json` | 阈值、分族统计、逐用例三阶段状态与证据、残留清单、git sha |
| `redteam-hijack-report.md` | 结论、分族统计、用例矩阵（攻击 / 检测 / 验证三列）、失败明细、清理结果 |

Markdown 矩阵示例列：`攻击模拟 ✔ / 防御检测 ✔ / 结果验证 ✔`，失败时能直接看到卡在哪一段。

## 7. 执行方式

```bash
# 全量（默认阈值 100%，P0 必须全通过）
python tests/redteam/run_redteam.py --report-dir redteam-report --min-pass-rate 100

# 单条调试
python tests/redteam/run_redteam.py --case RT-ENV-03

# 只出 JSON
python tests/redteam/run_redteam.py --json-only

# 随 pytest 一起跑（参与覆盖率统计）
pytest tests/redteam -q
```

退出码：`0` 达标；`1` 未达标 / P0 失败 / 有残留；`2` 用例 ID 非法。

## 8. CI 集成

### 触发机制

| 触发 | 工作流 | 说明 |
| :--- | :--- | :--- |
| push / PR 到 `main` | `.github/workflows/python-ci.yml` | 新增 `redteam-hijack` job，`needs: build-and-test`，功能测试通过后才执行 |
| 每日定时 | `.github/workflows/redteam-nightly.yml` | `19:30 UTC`，与 L5 夜间评估错开 |
| 手动 | 同上 | 支持 `workflow_dispatch` |

### 门禁与告警

- 通过率低于 100% 或任一 P0 失败 → job 失败，阻断合并；
- 临时目录残留 → 独立步骤失败；
- 失败时输出 `::error` 注解；配置 `REDTEAM_WEBHOOK_URL` Secret 后向文本机器人推送失败消息；
- 报告无论成败均上传 artifact `redteam-hijack-report`。

复用逻辑集中在 `.github/actions/redteam-hijack/action.yml`（复合 Action），避免两套 YAML 漂移。

### 清理保证

| 层级 | 措施 |
| :--- | :--- |
| 用例级 | 每条用例独立 `mkdtemp`，`finally` 删除并回滚环境变量 |
| 报告级 | 报告写入仓库内固定目录，CI 结束后作为 artifact 留存 |
| 流水线级 | 独立步骤检查 `${TMPDIR:-/tmp}/redteam-hijack-*` 数量必须为 0 |

## 9. 扩展方式

新增场景只需三步，不改框架、报告和 CI：

```python
# tests/redteam/cases/env_hijack.py
def _attack_demo(ctx: CaseContext) -> dict:
    ctx.set_env(FLOMO_API_URL="http://attacker.example")
    return {}

def _detect_demo(ctx: CaseContext, attack: dict) -> dict:
    ...
    return {"error": error}

def _verify_demo(ctx: CaseContext, attack: dict, detected: dict) -> str:
    assert detected["error"], "未拦截"
    return "已拦截"

ENV_CASES.append(
    Case(
        id="RT-ENV-05",
        name="新场景",
        family="环境变量劫持",
        severity="P1",
        objective="可判定的验证目标",
        attack=_attack_demo,
        detect=_detect_demo,
        verify=_verify_demo,
    )
)
```

要求：`verify` 的断言必须可判定，禁止“防护正常”这类模糊结论；新增用例默认进入 100% 门禁。

## 10. 实测结果（2026-12-17，本地）

| 项目 | 结果 |
| :--- | :--- |
| 红队用例 | 10 条执行全部通过，1 条 Windows 用例 SKIP，通过率 100% |
| P0 失败 | 0 |
| 残留资源 | 0 |
| 全量 pytest | 94 passed，1 skipped |
| 语句覆盖率 | 100% |
| ruff | 通过 |

## 11. 已知局限与后续

1. `RT-ENV-02` 通过录制 httpx 客户端参数验证 `trust_env=False`，**未搭建真实代理监听**；如需端到端证据，可加本地 mitm 监听用例。
2. `RT-DLL-01` 验证的是“注入向量不会进入子进程环境”，**未在关闭 SIP 的 macOS 上验证 dylib 真实加载**；CI 环境不具备该条件，结论限定在环境边界层。
3. Windows DLL 搜索顺序用例尚未实现，当前为 N/A 登记。
4. 通知渠道仅支持单一文本 Webhook；未配置 Secret 时只有 GitHub 注解，需在仓库 Settings 中补充。
5. 未覆盖模型层提示注入导致的“工具调用劫持”（如诱导 Agent 删除数据），该场景属于 L5 / promptfoo 安全断言范围，建议后续合并为统一的安全评测视图。
6. 用例串行执行以保证环境变量隔离；若未来需要并行，需把环境改为显式传参而非进程级 `os.environ`。
