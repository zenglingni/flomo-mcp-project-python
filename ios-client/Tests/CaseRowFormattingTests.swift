import XCTest
@testable import FlomoTest

/// T1.2：列表行派生字段的展示口径。
///
/// 这些字段纯函数化，不依赖视图即可断言——日期切错、工具名漏映射这类问题
/// 靠眼睛看列表很难发现（12-22 和 12-23 只差一个字符）。
final class CaseRowFormattingTests: XCTestCase {
    private func makeCase(
        expectedTools: [String] = ["search_note"],
        updatedAt: String = "2026-12-22 12:43:28"
    ) -> CaseBrief {
        CaseBrief(
            id: "DE-01",
            name: "搜索命中",
            category: "核心功能",
            severity: "P0",
            expectedTools: expectedTools,
            inputPreview: "搜索关键词「AI」的笔记",
            updatedAt: updatedAt,
            enabled: true
        )
    }

    func testToolSummaryUsesChineseLabels() {
        XCTAssertEqual(makeCase(expectedTools: ["search_note"]).toolSummary, "搜索笔记")
        XCTAssertEqual(
            makeCase(expectedTools: ["write_note", "read_note"]).toolSummary,
            "写入笔记 + 读取笔记"
        )
    }

    /// 空数组的语义是"不应调用任何工具"，留白会被读成"没限制"
    func testEmptyToolsExplicitlySaysNoTool() {
        XCTAssertEqual(makeCase(expectedTools: []).toolSummary, "不调用工具")
    }

    /// 服务端新增工具时原样展示，不能变成空白
    func testUnknownToolFallsBackToRawName() {
        XCTAssertEqual(makeCase(expectedTools: ["export_note"]).toolSummary, "export_note")
    }

    func testShortDateDropsYear() {
        XCTAssertEqual(makeCase(updatedAt: "2026-12-22 12:43:28").shortUpdatedDate, "12-22")
        XCTAssertEqual(makeCase(updatedAt: "2026-01-05 00:00:00").shortUpdatedDate, "01-05")
        // 只有日期没有时间也要能切
        XCTAssertEqual(makeCase(updatedAt: "2026-12-22").shortUpdatedDate, "12-22")
    }

    /// 格式不符时原样返回：宁可显示难看的时间，也不显示空白或 `—`
    func testMalformedDateIsReturnedAsIs() {
        XCTAssertEqual(makeCase(updatedAt: "2026/12/22").shortUpdatedDate, "2026/12/22")
        XCTAssertEqual(makeCase(updatedAt: "").shortUpdatedDate, "")
    }
}
