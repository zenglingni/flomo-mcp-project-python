package com.zengzini.flomotest

import androidx.compose.ui.test.assertIsDisplayed
import androidx.compose.ui.test.assertIsEnabled
import androidx.compose.ui.test.assertIsNotEnabled
import androidx.compose.ui.test.junit4.createAndroidComposeRule
import androidx.compose.ui.test.onAllNodesWithText
import androidx.compose.ui.test.onNodeWithContentDescription
import androidx.compose.ui.test.onNodeWithText
import androidx.compose.ui.test.performClick
import com.zengzini.flomotest.fixture.FixtureInterceptor
import com.zengzini.flomotest.fixture.FixtureScenario
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.RuleChain
import org.junit.rules.TestRule
import org.junit.runner.Description
import org.junit.runners.model.Statement

/**
 * T4.3 核心流程 UI 测试。
 *
 * 传输层用 [FixtureInterceptor] 替换 OkHttp，其余（解码、错误映射、状态机、渲染）与线上同一份代码。
 *
 * 时序上的一个坑：`createAndroidComposeRule` 在规则求值时就启动 Activity，首屏请求随即发出。
 * 早先的写法是"先装 fixture 再 `recreate()`"，但 `recreate()` 会复用 ViewModel，
 * init 里那次加载不会重跑——于是首屏到底走 fixture 还是走真实网络，取决于
 * DataStore 读地址与网络超时的赛跑，同一个用例时过时不过。
 *
 * 现改为 [RuleChain] 把 [FixtureRule] 套在外层：fixture 先装，Activity 后启动，
 * 首屏请求必然命中 fixture。场景由每个用例上的 [WithFixture] 声明。
 */
class CoreFlowsTest {

    private val composeRule = createAndroidComposeRule<MainActivity>()

    @get:Rule
    val rules: TestRule = RuleChain.outerRule(FixtureRule()).around(composeRule)

    private fun waitForText(text: String) {
        composeRule.waitUntil(timeoutMillis = 10_000) {
            composeRule.onAllNodesWithText(text).fetchSemanticsNodes().isNotEmpty()
        }
    }

    /** 从列表走到执行确认面板的公共前置动作 */
    private fun selectFirstCaseAndOpenSheet() {
        waitForText("写入笔记")
        composeRule.onNodeWithContentDescription("选择 写入笔记").performClick()
        waitForText("已选 1 条")
        composeRule.onNodeWithText("执行").performClick()
        waitForText("开始执行")
    }

    @Test
    @WithFixture(FixtureScenario.Normal)
    fun 列表渲染_显示用例名称与计数() {
        waitForText("共 2 条")
        composeRule.onNodeWithText("写入笔记").assertIsDisplayed()
        composeRule.onNodeWithText("搜索未命中").assertIsDisplayed()
    }

    @Test
    @WithFixture(FixtureScenario.Normal)
    fun 用例详情_点行进入并展示输入与期望() {
        waitForText("写入笔记")
        composeRule.onNodeWithText("写入笔记").performClick()

        waitForText("用例详情")
        composeRule.onNodeWithText("输入指令").assertIsDisplayed()
        composeRule.onNodeWithText("期望结果").assertIsDisplayed()
        composeRule.onNodeWithText("写入「子倪加油」").assertIsDisplayed()
    }

    @Test
    @WithFixture(FixtureScenario.Empty)
    fun 空态_没有用例时给出指引而不是按钮() {
        waitForText("还没有用例")
        composeRule.onNodeWithText("请先在 Web 端创建用例，这里会自动同步").assertIsDisplayed()
    }

    @Test
    @WithFixture(FixtureScenario.NetworkError)
    fun 连接失败_显示可操作文案与重试入口() {
        waitForText("加载失败")
        composeRule.onNodeWithText("重试").assertIsDisplayed()
    }

    @Test
    @WithFixture(FixtureScenario.Normal)
    fun 离线执行_提交后进入进度页并展示结果指标() {
        selectFirstCaseAndOpenSheet()

        composeRule.onNodeWithText("开始执行").performClick()

        waitForText("执行 #1")
        waitForText("通过率")
        composeRule.onNodeWithText("100%").assertIsDisplayed()
        composeRule.onNodeWithText("逐条结果（1）").assertIsDisplayed()
    }

    @Test
    @WithFixture(FixtureScenario.InsufficientBalance)
    fun 真实模式确认面板_余额不足时主按钮禁用() {
        selectFirstCaseAndOpenSheet()

        // 切到真实模型：触发余额展示与禁用逻辑
        composeRule.onNodeWithText("真实模型").performClick()
        waitForText("开始执行")

        // 余额不足时禁用，而不是让用户点了再吃 422
        composeRule.onNodeWithText("开始执行").assertIsNotEnabled()

        // 切回离线应恢复可点，证明禁用是针对真实模式的判断而非面板卡死
        composeRule.onNodeWithText("离线").performClick()
        composeRule.onNodeWithText("开始执行").assertIsEnabled()
    }

    @Test
    @WithFixture(FixtureScenario.BatchError)
    fun 整批环境异常_显示横幅且通过率与P0降级() {
        selectFirstCaseAndOpenSheet()
        composeRule.onNodeWithText("开始执行").performClick()

        // T3.2 的闭环：横幅解释"为什么这批不算数"，指标带把误导性数字抹掉
        waitForText("本批执行环境异常")
        composeRule.onNodeWithText("模型账户余额不足，整批未执行").assertIsDisplayed()

        // 降级后不再有 0% 这种会被误读的数字；耗时与模式仍保留真实值。
        // 注意用 JUnit 的 assertTrue：Kotlin 的 assert 在 Android 上编译后被检查条件关了，等于空跑。
        val zeroRateNodes = composeRule.onAllNodesWithText("0%").fetchSemanticsNodes()
        assertTrue("整批异常时不应显示 0% 通过率，实际节点数 ${zeroRateNodes.size}", zeroRateNodes.isEmpty())
        composeRule.onNodeWithText("1s").assertIsDisplayed()
        composeRule.onNodeWithText("真实").assertIsDisplayed()
    }
}

/** 声明本用例要跑在哪个 fixture 场景上；缺省为 [FixtureScenario.Normal] */
@Retention(AnnotationRetention.RUNTIME)
@Target(AnnotationTarget.FUNCTION)
annotation class WithFixture(val value: FixtureScenario)

/**
 * 在 Activity 启动之前把传输层 fixture 装好，并在用例结束后复位。
 *
 * 用 [TestRule]（而非 `@Before`）是刻意的：`@Before` 跑在 compose 规则启动 Activity 之后，
 * 首屏请求已经出网了。
 */
private class FixtureRule : TestRule {
    override fun apply(base: Statement, description: Description): Statement = object : Statement() {
        override fun evaluate() {
            val scenario = description.getAnnotation(WithFixture::class.java)?.value
                ?: FixtureScenario.Normal
            FixtureInterceptor.install(scenario)
            try {
                base.evaluate()
            } finally {
                FixtureInterceptor.reset()
            }
        }
    }
}
