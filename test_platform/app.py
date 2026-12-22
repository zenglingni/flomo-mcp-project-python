"""FastAPI 应用：路由、模板渲染、统一异常与响应头。

分层约定
--------
- 路由函数只做"取参数 → 调服务 → 选模板/重定向"，不写 SQL；
- 服务层（services/）与执行器（executor.py）负责数据与进程；
- 所有写操作走 POST + 303，刷新不会重复提交。
"""
from __future__ import annotations

import asyncio
import time
from contextlib import closing
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.exceptions import HTTPException as StarletteHTTPException

from test_platform import db, report
from test_platform.api import ApiError, create_api_router
from test_platform.config import (
    CATEGORIES,
    DEFAULT_DB,
    SEVERITIES,
    STATIC_DIR,
    TEMPLATES_DIR,
    TOOL_LABELS,
    TOOLS,
    fmt_minute,
    load_project_env,
)
from test_platform.executor import Runner
from test_platform.models import parse_form
from test_platform.services import balance as balance_service
from test_platform.services import cases as case_service
from test_platform.services import runs as run_service


def get_conn(request: Request):
    """每个请求一条连接：SQLite 连接不能跨线程共享，短连接最省心。"""
    return db.connect(request.app.state.db_path)


def create_app(
    db_path: str | Path = DEFAULT_DB, *, seed: bool = True, start_executor: bool = True
) -> FastAPI:
    """构建应用。

    :param db_path: 数据库文件路径（测试用临时库）
    :param seed: 是否导入既有 11 条用例作为种子（空态测试可关掉）
    :param start_executor: 是否启动执行消费线程；测试关闭后可用假事件驱动状态机
    """
    app = FastAPI(title="flomo-MCP 用例测试平台", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.db_path = str(db_path)
    # 平台自己加载 .env：余额预检与子进程环境复制都依赖 os.environ，
    # 不能指望 worker 子进程里 src.agent_client 的 import 副作用
    load_project_env()

    # 建表与初始化在工厂里同步完成：测试无需处理 lifespan，启动即可用
    with closing(db.connect(app.state.db_path)) as conn:
        db.ensure_schema(conn)
        if seed:
            db.seed_cases(conn)
        db.mark_interrupted(conn)

    templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
    templates.env.filters["minute"] = fmt_minute
    templates.env.globals.update(
        CATEGORIES=CATEGORIES,
        SEVERITIES=SEVERITIES,
        TOOL_LABELS=TOOL_LABELS,
        TOOLS=TOOLS,
    )
    app.state.templates = templates

    @app.middleware("http")
    async def inject_balance(request: Request, call_next):
        """用例页顶部展示余额；放到线程里查，避免外部接口拖慢事件循环。"""
        request.state.balance = None
        if request.method == "GET" and request.url.path.startswith("/cases"):
            request.state.balance = await asyncio.to_thread(balance_service.get_balance)
        return await call_next(request)

    # 执行器挂在 app.state 上：测试可替换为不启线程/假的实现，路由无需感知差异
    app.state.runner = Runner(str(db_path), start=start_executor)
    # 移动端 JSON 接口：独立模块，避免 HTML 路由与接口契约混在一起（契约见 PRD §15）
    app.include_router(create_api_router(get_conn))

    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.middleware("http")
    async def add_timing(request: Request, call_next):
        """暴露服务端耗时，供质量指标（首屏 < 2s）测量。"""
        started = time.perf_counter()
        response = await call_next(request)
        cost = (time.perf_counter() - started) * 1000
        response.headers["Server-Timing"] = f"total;dur={cost:.1f}"
        if request.url.path.startswith("/static/"):
            response.headers.setdefault("Cache-Control", "max-age=3600")
        return response

    @app.exception_handler(ApiError)
    async def api_error(request: Request, exc: ApiError):
        """接口错误的统一形状：``error`` 给用户看，``code`` 给客户端做分支。"""
        payload = {"error": exc.message, "code": exc.code, **exc.extra}
        return JSONResponse(payload, status_code=exc.status_code)

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException):
        """页面走友好错误页，接口保持 JSON，避免前端轮询拿到 HTML。"""
        if request.url.path.startswith("/api/"):
            # 与 ApiError 同一形状：兜底的 404/405 也带机器码，客户端不用写两套解析
            code = {404: "not_found", 405: "method_not_allowed"}.get(exc.status_code, "http_error")
            detail = exc.detail
            # Starlette 默认文案是英文，接口契约要求中文三段式，这里做一次本地化
            if detail == "Not Found":
                detail = "接口不存在：请确认请求路径是否正确、服务版本是否匹配"
            elif detail == "Method Not Allowed":
                detail = "该接口不支持当前请求方法：请检查使用的是 GET 还是 POST"
            return JSONResponse({"error": detail, "code": code}, status_code=exc.status_code)
        return templates.TemplateResponse(
            request, "404.html", {"message": exc.detail}, status_code=exc.status_code
        )

    @app.exception_handler(Exception)
    async def server_error(request: Request, exc: Exception):  # pragma: no cover - 兜底分支
        """兜底 500：页面给友好错误页，接口给 JSON。

        不把堆栈直接渲染到页面——测试人员看到 Traceback 只会更慌，
        真正排障要用的上下文在服务日志与结果页"原始日志"里。
        """
        if request.url.path.startswith("/api/"):
            return JSONResponse({"error": "服务内部错误", "code": "internal_error"}, status_code=500)
        return templates.TemplateResponse(
            request, "500.html", {"message": str(exc)}, status_code=500
        )

    @app.get("/", include_in_schema=False)
    def index():
        """根路径直接进用例列表：平台只有一个主工作区，不做首页仪表盘。"""
        return RedirectResponse("/cases", status_code=302)

    @app.get("/healthz", include_in_schema=False)
    def healthz():
        """存活探针 + 用例总数，供启动冒烟与 CI 快速判断服务是否可用。"""
        with closing(get_conn_local(app)) as conn:
            total = conn.execute("SELECT COUNT(*) AS n FROM test_cases").fetchone()["n"]
        return {"status": "ok", "db": "ok", "cases": total}

    # ------------------------------------------------------------------ 用例管理
    @app.get("/cases", response_class=HTMLResponse)
    def cases_page(request: Request, q: str = "", category: str = "", level: str = "", page: int = 1):
        """用例列表：搜索/类别/级别筛选 + 分页；``hl`` 用于保存后高亮刚编辑的那一行。"""
        with closing(get_conn(request)) as conn:
            data = case_service.list_cases(conn, q=q, category=category, level=level, page=page)
            stats = case_service.summary(conn)
        return templates.TemplateResponse(
            request,
            "cases_list.html",
            {
                **data,
                "cases": data["items"],
                "stats": stats,
                "q": q,
                "category": category,
                "level": level,
                "hl": request.query_params.get("hl", ""),
            },
        )

    @app.get("/cases/new", response_class=HTMLResponse)
    def case_new(request: Request):
        """新建表单：只给级别/类别默认值，其余留空，把必填项控制在测试人员能理解的范围内。"""
        return templates.TemplateResponse(
            request,
            "case_form.html",
            {
                "mode": "new",
                "case_id": "",
                "values": {"severity": "P1", "category": CATEGORIES[0], "expected_tools": []},
                "errors": {},
            },
        )

    @app.post("/cases/new")
    async def case_create(request: Request):
        """表单提交：校验失败返回 422 并保留已填内容，成功则 303 回列表。"""
        values = await read_case_form(request)
        case, errors = parse_form(values)
        if case is None:
            return templates.TemplateResponse(
                request, "case_form.html",
                {"mode": "new", "case_id": "", "values": values, "errors": errors},
                status_code=422,
            )
        with closing(get_conn(request)) as conn:
            try:
                case_service.create_case(conn, case)
            except case_service.DuplicateCaseId:
                return templates.TemplateResponse(
                    request, "case_form.html",
                    {
                        "mode": "new",
                        "case_id": "",
                        "values": values,
                        "errors": {"id": "用例编号已存在，请换一个（例如 DE-12）"},
                    },
                    status_code=422,
                )
        return RedirectResponse(f"/cases?flash=created&hl={case.id}", status_code=303)

    @app.get("/cases/{case_id}/edit", response_class=HTMLResponse)
    def case_edit(request: Request, case_id: str):
        """编辑表单：不存在时走统一 404 页，而不是把异常堆栈抛给用户。"""
        with closing(get_conn(request)) as conn:
            try:
                case = case_service.get_case(conn, case_id)
            except case_service.CaseNotFound as exc:
                raise StarletteHTTPException(404, "用例不存在或已被删除") from exc
        return templates.TemplateResponse(
            request, "case_form.html",
            {"mode": "edit", "case_id": case_id, "values": case, "errors": {}},
        )

    @app.post("/cases/{case_id}/edit")
    async def case_update(request: Request, case_id: str):
        """更新用例：校验失败保留已填内容（422），编号冲突行内报错，成功 303 回列表。"""
        values = await read_case_form(request)
        case, errors = parse_form(values)
        if case is None:
            return templates.TemplateResponse(
                request, "case_form.html",
                {"mode": "edit", "case_id": case_id, "values": values, "errors": errors},
                status_code=422,
            )
        with closing(get_conn(request)) as conn:
            try:
                case_service.update_case(conn, case_id, case)
            except case_service.CaseNotFound as exc:
                raise StarletteHTTPException(404, "用例不存在或已被删除") from exc
            except case_service.DuplicateCaseId:
                return templates.TemplateResponse(
                    request, "case_form.html",
                    {
                        "mode": "edit",
                        "case_id": case_id,
                        "values": values,
                        "errors": {"id": "用例编号已存在，请换一个（例如 DE-12）"},
                    },
                    status_code=422,
                )
        return RedirectResponse(f"/cases?flash=updated&hl={case.id}", status_code=303)

    @app.post("/cases/{case_id}/delete")
    def case_delete(request: Request, case_id: str):
        """删除用例定义；历史执行行保留（详情页显示"用例已删除"），不做引用拦截。"""
        with closing(get_conn(request)) as conn:
            try:
                case_service.delete_case(conn, case_id)
            except case_service.CaseNotFound as exc:
                raise StarletteHTTPException(404, "用例不存在或已被删除") from exc
        return RedirectResponse("/cases?flash=deleted", status_code=303)

    @app.post("/cases/{case_id}/duplicate")
    def case_duplicate(request: Request, case_id: str):
        """复制为 ``xxx-COPY`` 并直接跳到编辑页：复制就是为了改，少一次点击。"""
        with closing(get_conn(request)) as conn:
            try:
                new_id = case_service.duplicate_case(conn, case_id)
            except case_service.CaseNotFound as exc:
                raise StarletteHTTPException(404, "用例不存在或已被删除") from exc
        return RedirectResponse(f"/cases/{new_id}/edit?flash=created", status_code=303)

    @app.post("/cases/{case_id}/toggle")
    async def case_toggle(request: Request, case_id: str):
        """启停开关：停用只是不参与执行，不删用例也不影响历史。"""
        form = await request.form()
        enabled = form.get("enabled", "1") == "1"
        with closing(get_conn(request)) as conn:
            try:
                case_service.set_enabled(conn, case_id, enabled)
            except case_service.CaseNotFound as exc:
                raise StarletteHTTPException(404, "用例不存在或已被删除") from exc
        return RedirectResponse("/cases", status_code=303)

    # ------------------------------------------------------------------ 执行
    @app.post("/runs")
    async def run_create(request: Request):
        """建 run 并交给执行器；已有任务时用 409 拦住，避免并发写同一批 Mock 数据。"""
        runner = request.app.state.runner
        if runner.is_busy():
            return templates.TemplateResponse(
                request,
                "404.html",
                {"message": "已有任务执行中，请等当前任务完成后再发起新的执行"},
                status_code=409,
            )
        form = await request.form()
        case_ids = [str(item) for item in form.getlist("case_ids")]
        mode = str(form.get("mode", "offline"))
        if mode not in {"offline", "real"}:
            mode = "offline"
        if mode == "real":
            # 预检：余额不足/未配 Key 时直接取消，省掉一次注定全失败的 20 秒空跑
            balance = balance_service.get_balance(force=True)
            if balance_service.blocks_execution(balance):
                return RedirectResponse("/cases?flash=nobalance", status_code=303)
        with closing(get_conn(request)) as conn:
            try:
                run_id = run_service.create_run(conn, case_ids, mode=mode)
            except run_service.NoCasesSelected:
                return RedirectResponse("/cases?flash=empty", status_code=303)
        runner.submit(run_id)
        return RedirectResponse(f"/runs/{run_id}", status_code=303)

    @app.get("/runs", response_class=HTMLResponse)
    def runs_page(request: Request, page: int = 1):
        """执行记录列表：只读库，不触碰执行器状态。"""
        with closing(get_conn(request)) as conn:
            data = run_service.list_runs(conn, page=page)
        return templates.TemplateResponse(request, "runs_list.html", data)

    @app.get("/runs/{run_id}", response_class=HTMLResponse)
    def run_detail(request: Request, run_id: int):
        """执行详情：差异与建议在服务层按当前判定口径实时重算，历史口径调整无需迁移数据。"""
        with closing(get_conn(request)) as conn:
            try:
                run = run_service.get_run(conn, run_id)
            except run_service.RunNotFound as exc:
                raise StarletteHTTPException(404, "执行记录不存在") from exc
        return templates.TemplateResponse(request, "run_detail.html", {"run": run})

    @app.get("/api/runs/{run_id}", include_in_schema=False)
    def run_progress(request: Request, run_id: int):
        """轮询接口：执行中页面每秒取一次，终态后前端自动停止；异常保持 JSON 便于前端识别。"""
        with closing(get_conn(request)) as conn:
            try:
                return run_service.progress(conn, run_id)
            except run_service.RunNotFound as exc:
                raise StarletteHTTPException(404, "执行记录不存在") from exc

    @app.get("/runs/{run_id}/export")
    def run_export(request: Request, run_id: int, fmt: str = "md"):
        """导出报告：json 面向机器对比，md 面向人读。"""
        if fmt not in {"md", "json"}:
            raise StarletteHTTPException(400, "未知导出格式，只支持 md 或 json")
        with closing(get_conn(request)) as conn:
            try:
                run = run_service.get_run(conn, run_id)
            except run_service.RunNotFound as exc:
                raise StarletteHTTPException(404, "执行记录不存在") from exc
        stamp = (run["started_at"] or "").replace(" ", "-").replace(":", "")
        name = f"flomo-mcp-run-{run_id}-{stamp}.{fmt}"
        headers = {"Content-Disposition": f'attachment; filename="{name}"'}
        if fmt == "json":
            return JSONResponse(report.build_export(run), headers=headers)
        return Response(
            report.render_markdown(run),
            media_type="text/markdown; charset=utf-8",
            headers=headers,
        )

    @app.get("/help", response_class=HTMLResponse)
    def help_page(request: Request):
        """帮助页：三步上手 + FAQ + 判定口径说明，面向不写代码的测试人员。"""
        return templates.TemplateResponse(request, "help.html", {})

    return app


async def read_case_form(request: Request) -> dict:
    """把表单解析成服务端校验用的字典。

    用 ``await request.form()`` 而不是 FastAPI 的 ``Form()``：urlencoded 解析由 Starlette
    内置完成，无需额外安装 python-multipart。
    """
    form = await request.form()
    return {
        "id": str(form.get("id", "")),
        "name": str(form.get("name", "")),
        "category": str(form.get("category", "")),
        "severity": str(form.get("severity", "P1")),
        "input": str(form.get("input", "")),
        "expected_output": str(form.get("expected_output", "")),
        "expected_tools": [str(item) for item in form.getlist("tools")],
        "max_steps": 5,
        "enabled": form.get("enabled") == "1",
    }


def get_conn_local(app: FastAPI):
    """给不依赖 Request 的场景（健康检查）取连接。"""
    return db.connect(app.state.db_path)


# uvicorn 直接以 "test_platform.app:app" 启动时的默认实例
def _default_app() -> FastAPI:  # pragma: no cover - 仅供外部 ASGI 启动
    """供 `uvicorn test_platform.app:_default_app --factory` 这类启动方式使用。"""
    return create_app()


__all__ = ["create_app", "get_conn", "get_conn_local"]
