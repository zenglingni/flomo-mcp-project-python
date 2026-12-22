"""移动端 JSON 接口（iOS 伴生客户端）。

契约的唯一事实源是 ``PRD-test-platform.md §15``，本模块只负责实现，不重新定义字段。

设计边界
--------
- 只读 + 触发执行，**不提供任何写用例的接口**：用例维护留在 Web 端；
- 不改动既有 HTML 路由，避免 Web 端回归；
- 错误一律抛 :class:`ApiError`，由 ``app.py`` 注册的处理器转成
  ``{"error": "<中文三段式>", "code": "<机器码>"}``，客户端按 ``code`` 分支而非文案；
- 不含鉴权：平台定位为单机/局域网工具，对外开放需另开 spec。
"""
from __future__ import annotations

from contextlib import closing
from typing import Any, Callable

from fastapi import APIRouter, Request

from test_platform.services import balance as balance_service
from test_platform.services import cases as case_service
from test_platform.services import runs as run_service

PREVIEW_LEN = 80
MAX_PAGE_SIZE = 200
REQUESTED_MODES = ("offline", "real")


class ApiError(Exception):
    """接口级错误。

    :param status_code: HTTP 状态码
    :param code: 机器码（客户端据此分支，文案可自由调整）
    :param message: 中文三段式文案，可直接展示给用户
    :param extra: 附加字段（如 409 的 ``current_run_id``），合并进错误体
    """

    def __init__(self, status_code: int, code: str, message: str, extra: dict[str, Any] | None = None) -> None:
        """参数含义见类文档；``extra`` 为 None 时归一成空字典，调用方无需再判空。"""
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.extra = extra or {}


def _case_brief(row: dict[str, Any]) -> dict[str, Any]:
    """列表用的精简结构：只给输入指令前 80 字，避免单条 2000 字把响应撑大。"""
    return {
        "id": row["id"],
        "name": row["name"],
        "category": row["category"],
        "severity": row["severity"],
        "expected_tools": row["expected_tools"],
        "input_preview": (row.get("input") or "")[:PREVIEW_LEN],
        "updated_at": row["updated_at"],
        "enabled": bool(row["enabled"]),
    }


def _run_summary(row) -> dict:
    """执行记录的列表摘要。

    只给列表要显示的字段：``error`` 与逐条结果这类长内容留给详情接口，
    列表被几十条日志拖慢没有意义。``pass_rate`` 未结束时给 ``None``，
    与进度接口同口径，避免客户端把"还在跑"显示成 0%。
    """
    finished = row["finished_at"] is not None
    return {
        "id": int(row["id"]),
        "status": row["status"],
        "mode": row["mode"],
        "total": int(row["total"] or 0),
        "passed": int(row["passed"] or 0),
        "failed": int(row["failed"] or 0),
        "pass_rate": row["pass_rate"] if finished else None,
        "elapsed_ms": row["elapsed_ms"],
        # 表里没有 created_at：排队中 started_at 为空，客户端显示"排队中"而不是假时间
        "started_at": row["started_at"],
        "finished": finished,
    }


def _current_run_id(conn) -> int | None:
    """取当前占用执行器的 run，用于 409 时让客户端能直接跳过去看。"""
    row = conn.execute(
        "SELECT id FROM test_runs WHERE status IN ('queued','running') ORDER BY id DESC LIMIT 1"
    ).fetchone()
    return int(row["id"]) if row else None


def create_api_router(get_conn: Callable[[Request], Any]) -> APIRouter:
    """构建 API 路由。

    :param get_conn: 连接工厂（由 ``app.py`` 注入，避免本模块反依赖应用模块）
    """
    router = APIRouter(prefix="/api", include_in_schema=False)

    @router.get("/cases")
    def api_cases(
        request: Request,
        q: str = "",
        category: str = "",
        level: str = "",
        page: int = 1,
        page_size: int = case_service.PAGE_SIZE,
    ):
        """用例列表：搜索与筛选在服务端完成，客户端不做本地全文检索。"""
        size = max(1, min(page_size, MAX_PAGE_SIZE))
        with closing(get_conn(request)) as conn:
            data = case_service.list_cases(
                conn, q=q, category=category, level=level, page=page, size=size
            )
        return {
            "items": [_case_brief(row) for row in data["items"]],
            "total": data["total"],
            "page": data["page"],
            "pages": data["pages"],
        }

    @router.get("/cases/{case_id}")
    def api_case(request: Request, case_id: str):
        """用例详情：补全输入指令与期望结果（列表里只有摘要）。"""
        with closing(get_conn(request)) as conn:
            try:
                row = case_service.get_case(conn, case_id)
            except case_service.CaseNotFound as exc:
                raise ApiError(
                    404, "case_not_found", "用例不存在或已被删除：请返回列表刷新后再试"
                ) from exc
        data = _case_brief(row)
        # 详情不需要摘要：完整 input 已经给出，避免客户端拿到两份语义重叠的字段
        data.pop("input_preview")
        data.update(
            input=row["input"],
            expected_output=row["expected_output"],
            max_steps=row["max_steps"],
        )
        return data

    @router.post("/runs", status_code=201)
    async def api_run_create(request: Request):
        """创建执行：JSON 请求体，成功 201 并立即返回 run 编号（不等待执行）。"""
        runner = request.app.state.runner
        with closing(get_conn(request)) as conn:
            # 并发保护优先于参数校验：已经满载时再校验参数只会让用户以为"参数被拒"
            if runner.is_busy():
                raise ApiError(
                    409,
                    "run_in_progress",
                    "已有任务在执行中，请等当前任务完成后再发起新的执行",
                    {"current_run_id": _current_run_id(conn)},
                )

            try:
                payload = await request.json()
            except Exception as exc:  # 非法 JSON 也要给结构化错误，不能抛 500
                raise ApiError(
                    400, "invalid_body", "请求体不是合法的 JSON：请检查提交格式后重试"
                ) from exc
            if not isinstance(payload, dict):
                raise ApiError(400, "invalid_body", "请求体必须是 JSON 对象：包含 case_ids 与 mode 两个字段")

            raw_ids = payload.get("case_ids")
            if not isinstance(raw_ids, list):
                raise ApiError(400, "invalid_body", "case_ids 必须是数组：传入要执行的用例编号列表")
            case_ids = [str(item) for item in raw_ids if str(item)]
            if not case_ids:
                raise ApiError(400, "empty_selection", "没有选择任何用例：请先勾选至少一条用例再执行")

            mode = str(payload.get("mode", "offline"))
            if mode not in REQUESTED_MODES:
                raise ApiError(
                    400, "invalid_mode", f"执行模式无效：只能是 {' 或 '.join(REQUESTED_MODES)}"
                )

            placeholders = ",".join("?" for _ in case_ids)
            rows = conn.execute(
                f"SELECT id, enabled FROM test_cases WHERE id IN ({placeholders})", case_ids
            ).fetchall()
            existing = {row["id"] for row in rows}
            missing = [case_id for case_id in case_ids if case_id not in existing]
            if missing:
                raise ApiError(
                    404,
                    "case_not_found",
                    f"用例不存在或已被删除：{', '.join(missing)}。请返回列表刷新后重试",
                )

            if mode == "real":
                # 与 Web 端同一套预检：把注定失败的一批挡在提交前，省掉 20 秒空跑
                balance = balance_service.get_balance(force=True)
                state = balance.get("state")
                if state == "nokey":
                    raise ApiError(
                        422, "model_key_missing", "未配置模型 Key，无法使用真实模式：请到设置页确认配置，或改用离线模式"
                    )
                if state == "insufficient":
                    raise ApiError(
                        422,
                        "insufficient_balance",
                        f"模型账户余额不足（当前 ¥{balance.get('total', '')}），执行已取消：请充值后重试，或改用离线模式",
                    )

            try:
                run_id = run_service.create_run(conn, case_ids, mode=mode)
            except run_service.NoCasesSelected as exc:
                raise ApiError(
                    400, "empty_selection", "没有可执行的用例：所选用例可能都已停用，请启用后重试"
                ) from exc
            accepted = conn.execute(
                "SELECT total FROM test_runs WHERE id = ?", (run_id,)
            ).fetchone()["total"]

        runner.submit(run_id)
        return {"run_id": run_id, "accepted": accepted, "mode": mode}

    @router.get("/balance")
    def api_balance(force: bool = False):
        """模型账户余额（客户端设置页展示，真实模式预检也靠它）。

        **查询失败不返回 5xx**：余额是附加信息，拿不到不代表服务不可用。
        用 ``state`` 让界面分支：``ok`` / ``insufficient`` / ``nokey`` / ``unknown``。
        """
        balance = balance_service.get_balance(force=force)
        return {
            "state": balance["state"],
            "available": balance["available"],
            "total": balance["total"],
            "currency": balance["currency"],
            "error": balance["error"],
            "blocks_execution": balance_service.blocks_execution(balance),
        }

    @router.get("/runs")
    def api_runs(
        request: Request,
        page: int = 1,
        page_size: int = run_service.RUN_PAGE_SIZE,
    ):
        """执行记录列表（最新在前）。

        客户端靠 ``items`` 里有没有未结束记录来决定要不要轮询，因此这里必须
        给出 ``finished``：让它自己拿 ``status`` 猜终态，迟早会和执行器的新状态对不上。
        """
        size = max(1, min(page_size, MAX_PAGE_SIZE))
        with closing(get_conn(request)) as conn:
            data = run_service.list_runs(conn, page=page, size=size)
        return {
            "items": [_run_summary(row) for row in data["items"]],
            "total": data["total"],
            "page": data["page"],
            "pages": data["pages"],
        }

    @router.get("/runs/{run_id}/results")
    def api_run_results(request: Request, run_id: int):
        """执行结果详情：概览 + 逐条结果（含差异、建议与原始日志）。"""
        with closing(get_conn(request)) as conn:
            try:
                run = run_service.get_run(conn, run_id)
            except run_service.RunNotFound as exc:
                raise ApiError(404, "run_not_found", "执行记录不存在：请返回列表刷新后再试") from exc

        results = [
            {
                "case_id": item["case_id"],
                "name": item["name"],
                "severity": item["severity"],
                "status": item["status"],
                "success": bool(item["success"]),
                "latency_ms": item["latency_ms"],
                "steps": item["steps"],
                "answer": item["answer"],
                "trace": item["trace"],
                "expected_tools": item["expected_tools"],
                "diffs": item["diffs"],
                # kinds 是机器可读判定结果；中文标签只用于界面展示
                "kinds": item["kinds"],
                "kind_labels": item["kind_labels"],
                "suggestion": item["suggestion"],
                "stdout": item["stdout"],
            }
            for item in run["results"]
        ]
        return {
            "summary": {
                "total": run["total"],
                "passed": run["passed"],
                "failed": run["failed"],
                "p0_failed": len(run["p0_failed"]),
                "p0_failed_cases": run["p0_failed"],
                "pass_rate": run["pass_rate"],
                "elapsed_ms": run["elapsed_ms"],
                "mode": run["mode"],
                "finished": run["finished_at"] is not None,
                "error": run["error"],
            },
            "results": results,
        }

    return router


__all__ = ["ApiError", "create_api_router"]
