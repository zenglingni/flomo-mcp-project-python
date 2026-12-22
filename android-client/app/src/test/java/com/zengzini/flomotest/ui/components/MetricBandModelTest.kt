package com.zengzini.flomotest.ui.components

import com.zengzini.flomotest.core.RunSummaryBlockDto
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * T3.2 验收测试：指标带降级口径（A6）。
 *
 * 把这条规则写成单测而不是只靠截图，是因为它是**业务判断**：
 * 「哪些数字在异常时不可信」一旦写反，截图也很难一眼看出来。
 */
class MetricBandModelTest {

    @Test
    fun `正常批次四格都显示真实值`() {
        val model = metricBandModel(
            RunSummaryBlockDto(
                total = 12, passed = 11, failed = 1,
                p0Failed = 0, passRate = 92, elapsedMs = 4000,
                mode = "offline", finished = true, error = null,
            ),
        )

        assertEquals("92%", model.passRateText)
        assertEquals("0", model.p0FailedText)
        assertEquals("4s", model.elapsedText)
        assertEquals("离线", model.modeText)
        assertFalse(model.degraded)
    }

    @Test
    fun `整批异常时通过率与P0失败降级 耗时与模式保留`() {
        // A6 的核心：不是四格全抹掉。耗时/模式是事实，保留它才能判断"是否真的发起过调用"
        val model = metricBandModel(
            RunSummaryBlockDto(
                total = 11, passed = 0, failed = 11,
                p0Failed = 6, passRate = 0, elapsedMs = 11000,
                mode = "real", finished = true,
                error = "模型账户余额不足，整批未执行",
            ),
        )

        assertEquals("通过率应降级", "—", model.passRateText)
        assertEquals("P0 失败应降级", "—", model.p0FailedText)
        assertEquals("耗时应保留真实值", "11s", model.elapsedText)
        assertEquals("模式应保留真实值", "真实", model.modeText)
        assertTrue(model.degraded)
    }

    @Test
    fun `异常时passRate为0也不显示0个百分点`() {
        // 0% 与 — 的差别是"用例全失败"和"这批不算数"，语义完全不同
        val model = metricBandModel(
            RunSummaryBlockDto(passRate = 0, p0Failed = 3, error = "boom"),
        )

        assertEquals("—", model.passRateText)
        assertEquals("—", model.p0FailedText)
    }

    @Test
    fun `缺字段时各格独立降级 不互相影响`() {
        val model = metricBandModel(RunSummaryBlockDto(total = 1, mode = ""))

        assertEquals("—", model.passRateText)
        assertEquals("0", model.p0FailedText) // 缺省 0 是有效数字，不该抹掉
        assertEquals("—", model.elapsedText)
        assertEquals("—", model.modeText)
        assertFalse(model.degraded)
    }

    @Test
    fun `无障碍文案在异常时说明指标不具参考性`() {
        val model = metricBandModel(
            RunSummaryBlockDto(passRate = 0, elapsedMs = 2000, mode = "real", error = "余额不足"),
        )

        assertTrue(model.accessibilityText.contains("不具参考性"))
        assertTrue(model.accessibilityText.contains("2s"))
    }
}
