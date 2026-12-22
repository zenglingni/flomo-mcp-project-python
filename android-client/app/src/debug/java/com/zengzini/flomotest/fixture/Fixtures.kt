package com.zengzini.flomotest.fixture

/**
 * UI 测试场景。
 *
 * 放在 `src/debug`：只在 debug 变体参与编译，release 包里不存在这些假数据，
 * 避免"测试数据被带进线上包"这类事故。
 */
enum class FixtureScenario {
    /** 正常：2 条用例、可创建执行、有结果 */
    Normal,

    /** 空列表：验证"还没有用例"空态 */
    Empty,

    /** 传输层直接失败：验证错误文案与重试入口 */
    NetworkError,

    /** 整批环境异常：验证横幅 + 指标降级（A6） */
    BatchError,

    /** 余额不足：验证真实模式确认面板禁用主按钮 */
    InsufficientBalance,
}

data class FixtureResponse(val status: Int, val body: String)

/** 按方法 + 路径 + 查询串返回响应体。路径匹配顺序从具体到宽泛，避免 /api/cases/c1 被列表规则吃掉 */
object Fixtures {

    fun respond(
        scenario: FixtureScenario,
        method: String,
        path: String,
        query: String?,
    ): FixtureResponse = when {
        path == "/healthz" -> ok("""{"status":"ok","db":"ok","cases":2}""")

        path == "/api/balance" -> if (scenario == FixtureScenario.InsufficientBalance) {
            ok("""{"state":"insufficient","available":false,"total":"0.12","currency":"CNY","blocks_execution":true}""")
        } else {
            ok("""{"state":"ok","available":true,"total":"12.50","currency":"CNY","blocks_execution":false}""")
        }

        path == "/api/cases" -> listCases(scenario, query)

        path.startsWith("/api/cases/") -> caseDetail(path.removePrefix("/api/cases/"))

        path == "/api/runs" && method == "POST" ->
            FixtureResponse(201, """{"run_id":1,"accepted":1,"mode":"offline"}""")

        path == "/api/runs" -> ok(
            """{"items":[{"id":1,"status":"passed","mode":"offline","total":1,"passed":1,"failed":0,
            "pass_rate":100,"elapsed_ms":1000,"started_at":"2026-12-22 18:00","finished":true}],
            "total":1,"page":1,"pages":1}""",
        )

        path == "/api/runs/1/results" -> results(scenario)

        path == "/api/runs/1" -> progress(scenario)

        else -> FixtureResponse(404, """{"error":"fixture 未覆盖该路径：$path","code":"not_found"}""")
    }

    private fun listCases(scenario: FixtureScenario, query: String?): FixtureResponse {
        if (scenario == FixtureScenario.Empty) {
            return ok("""{"items":[],"total":0,"page":1,"pages":0}""")
        }
        // 模拟服务端筛选：带 q= 时只回匹配项，让"搜索只发一次"能在 UI 上被观察到
        val items = when {
            query?.contains("q=%E5%86%99") == true || query?.contains("q=写") == true -> CASE_1
            query?.contains("level=P1") == true -> CASE_2
            else -> "$CASE_1,$CASE_2"
        }
        return ok("""{"items":[$items],"total":2,"page":1,"pages":1}""")
    }

    private fun caseDetail(id: String): FixtureResponse = ok(
        """{"id":"$id","name":"写入笔记","category":"核心功能","severity":"P0",
        "expected_tools":["write_note"],"updated_at":"2026-12-22 10:00","enabled":true,
        "input":"写入「子倪加油」","expected_output":"笔记写入成功","max_steps":6}""",
    )

    private fun progress(scenario: FixtureScenario): FixtureResponse {
        val errored = scenario == FixtureScenario.BatchError
        return ok(
            """{"id":1,"status":"${if (errored) "error" else "passed"}","mode":"offline",
            "total":1,"done":1,"passed":${if (errored) 0 else 1},"failed":${if (errored) 1 else 0},
            "elapsed_ms":1000,"current":null,"error":null,"finished":true,
            "pass_rate":${if (errored) 0 else 100},"p0_failed":0,"current_case":null}""",
        )
    }

    private fun results(scenario: FixtureScenario): FixtureResponse {
        if (scenario == FixtureScenario.BatchError) {
            return ok(
                """{"summary":{"total":1,"passed":0,"failed":1,"p0_failed":0,
                "p0_failed_cases":[],"pass_rate":0,"elapsed_ms":1000,"mode":"real",
                "finished":true,"error":"模型账户余额不足，整批未执行"},
                "results":[{"case_id":"c1","name":"写入笔记","severity":"P0","status":"failed",
                "success":false,"latency_ms":1000,"steps":0,"answer":"","trace":[],
                "expected_tools":["write_note"],"diffs":[],"kinds":["no_answer"],
                "kind_labels":["没有最终回答"],"suggestion":"","stdout":""}]}""",
            )
        }
        return ok(
            """{"summary":{"total":1,"passed":1,"failed":0,"p0_failed":0,"p0_failed_cases":[],
            "pass_rate":100,"elapsed_ms":1000,"mode":"offline","finished":true,"error":null},
            "results":[{"case_id":"c1","name":"写入笔记","severity":"P0","status":"passed",
            "success":true,"latency_ms":1000,"steps":1,"answer":"笔记写入成功",
            "trace":[{"step":1,"tool":"write_note","arguments":"{\"content\":\"子倪加油\"}",
            "ok":true,"result":"{\"ok\":true}"}],
            "expected_tools":["write_note"],
            "diffs":[{"expected":"write_note","actual":"write_note","kind":"ok"}],
            "kinds":[],"kind_labels":[],"suggestion":"","stdout":"执行日志"}]}""",
        )
    }

    private fun ok(body: String) = FixtureResponse(200, body)

    private const val CASE_1 =
        """{"id":"c1","name":"写入笔记","category":"核心功能","severity":"P0",
        "expected_tools":["write_note"],"input_preview":"写入「子倪加油」",
        "updated_at":"2026-12-22 10:00","enabled":true}"""

    private const val CASE_2 =
        """{"id":"c2","name":"搜索未命中","category":"边界场景","severity":"P1",
        "expected_tools":["search_note"],"input_preview":"搜索 not-exists-xyz",
        "updated_at":"2026-12-22 11:00","enabled":true}"""
}
