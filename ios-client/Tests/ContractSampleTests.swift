import XCTest
@testable import FlomoTest

/// 契约样本解码（见 specs/api-contract-snapshot/spec.md）。
///
/// 样本文件 `specs/api-json/samples/*.json` 由真实服务端抓取，服务端 pytest
/// （`test_platform/tests/test_contract_snapshot.py`）与 Android 单测读的是同一份。
/// 这里不再手抄 JSON：抄一份就等于多一个会过期的副本，服务端真改了字段，抄的那份照样绿。
final class ContractSampleTests: XCTestCase {

    private func sampleData(_ name: String) throws -> Data {
        let url = try XCTUnwrap(
            Bundle(for: ContractSampleTests.self).url(forResource: name, withExtension: "json"),
            "找不到契约样本 \(name).json：检查 project.yml 里 FlomoTestTests 的 sources 是否包含 ../specs/api-json/samples"
        )
        return try Data(contentsOf: url)
    }

    private func decode<T: Decodable>(_ type: T.Type, from name: String) throws -> T {
        try JSONDecoder().decode(type, from: try sampleData(name))
    }

    /// 执行中的进度：`current` 是对象，`pass_rate` 必须是 nil。
    ///
    /// 这条锁的是"服务端把 current 从对象改成字符串"这类漂移——iOS 曾因按对象建模而躲过，
    /// Android 按字符串建模则在真实模式必然炸。两端现在都从同一份样本验。
    func testRunningProgressSampleDecodesCurrentObject() throws {
        let progress = try decode(RunProgress.self, from: "run_progress_running")

        XCTAssertFalse(progress.finished)
        let current = try XCTUnwrap(progress.current, "执行中 current 必须解成对象")
        XCTAssertFalse(current.caseID.isEmpty)
        XCTAssertFalse(current.name.isEmpty)
        XCTAssertEqual(progress.currentCase, current.name, "两个字段服务端给的是同一个名字")
        XCTAssertNil(progress.passRate, "未结束时 pass_rate 必须为 nil，否则界面会显示 0%")
    }

    /// 终态进度：`pass_rate` 是整数，`current` 为 nil
    func testFinishedProgressSampleDecodesPassRate() throws {
        let progress = try decode(RunProgress.self, from: "run_progress_finished")

        XCTAssertTrue(progress.finished)
        XCTAssertNil(progress.current)
        XCTAssertNotNil(progress.passRate)
        XCTAssertEqual(progress.done, progress.total, "终态时已完成数应等于总数")
    }

    /// 结果详情：trace 是对象数组，P0 失败清单是字符串数组
    func testResultsSampleDecodesTraceAndP0List() throws {
        let results = try decode(RunResults.self, from: "run_results")

        XCTAssertTrue(results.summary.finished)
        // P0 失败口径：计数与清单长度必须一致，否则"P0 门禁"和列表会各说各话
        XCTAssertEqual(results.summary.p0Failed, results.summary.p0FailedCases.count)
        let first = try XCTUnwrap(results.results.first)
        XCTAssertFalse(first.caseID.isEmpty)
        let step = try XCTUnwrap(first.trace.first, "trace 应被解析成对象列表")
        XCTAssertFalse(step.tool.isEmpty)
    }

    /// 用例列表：只给 `input_preview`，不含完整 `input`
    func testCasesListSampleDecodesBrief() throws {
        let page = try decode(CasePage.self, from: "cases_list")

        XCTAssertFalse(page.items.isEmpty)
        let first = try XCTUnwrap(page.items.first)
        XCTAssertFalse(first.id.isEmpty)
        XCTAssertFalse(first.inputPreview.isEmpty, "列表项必须带预览，否则列表行是空白")
        XCTAssertGreaterThanOrEqual(page.total, page.items.count)
    }

    /// 执行记录列表：状态/模式/时间都必须解出来
    func testRunsListSampleDecodesSummary() throws {
        let page = try decode(RunPage.self, from: "runs_list")

        XCTAssertFalse(page.items.isEmpty)
        let first = try XCTUnwrap(page.items.first)
        XCTAssertFalse(first.status.isEmpty)
        XCTAssertFalse(first.mode.isEmpty)
    }

    /// 余额：`state` 与 `blocks_execution` 是真实模式确认面板的开关
    func testBalanceSampleDecodes() throws {
        let balance = try decode(Balance.self, from: "balance")

        XCTAssertFalse(balance.state.isEmpty)
        XCTAssertFalse(balance.currency.isEmpty)
        XCTAssertFalse(balance.total.isEmpty, "余额数字应能直接展示")
    }

    /// 创建执行 201：`run_id` 用于跳转进度页，`accepted` 用于发现"勾了 5 条只收 3 条"
    func testCreateRunSampleDecodes() throws {
        let created = try decode(CreateRunResponse.self, from: "run_create")

        XCTAssertGreaterThan(created.runID, 0)
        XCTAssertGreaterThan(created.accepted, 0)
        XCTAssertEqual(created.mode, "offline")
    }
}
