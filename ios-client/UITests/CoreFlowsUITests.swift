import XCTest

/// 三条主路径 + 空态 + 连接失败的 UI 回归（T4.3）。
///
/// 数据全部来自 `UITestMode` 的 fixture（`-ui-testing 1`），因此**不需要真实服务**，
/// 也不会因为本地数据库里有没有用例而时绿时红。
final class CoreFlowsUITests: XCTestCase {
    override func setUp() {
        super.setUp()
        continueAfterFailure = false
    }

    private func launch(scenario: String = "default") -> XCUIApplication {
        let app = XCUIApplication()
        app.launchArguments = ["-ui-testing", "-ui-scenario", scenario]
        app.launch()
        return app
    }

    /// 行元素被 `.accessibilityElement(children: .combine)` 合成，类型不稳定，
    /// 用 `descendants(matching: .any)` 按标识符找最稳
    private func row(_ app: XCUIApplication, _ id: String) -> XCUIElement {
        app.descendants(matching: .any)["case-row-\(id)"]
    }

    // MARK: - 主路径 1：列表加载

    func testCaseListShowsFixtureRows() {
        let app = launch()

        XCTAssertTrue(row(app, "DE-01").waitForExistence(timeout: 15), "列表未渲染出 fixture 数据")
        XCTAssertTrue(row(app, "DE-02").exists)
        XCTAssertTrue(row(app, "DE-12").exists, "停用用例也应出现在列表里")
    }

    // MARK: - 主路径 2：勾选 → 离线执行 → 进度页

    func testOfflineRunNavigatesToProgress() {
        let app = launch()
        XCTAssertTrue(row(app, "DE-01").waitForExistence(timeout: 15))

        app.buttons["select-mode-toggle"].tap()
        row(app, "DE-01").tap()
        app.buttons["submit-run"].tap()

        // 离线不弹确认面板，直接进进度页
        XCTAssertTrue(
            app.navigationBars["执行 #1"].waitForExistence(timeout: 15),
            "离线执行应直接进入进度页，不应停留在列表或弹确认"
        )
    }

    // MARK: - 主路径 3：执行记录 → 详情

    func testRunsTabShowsHistoryAndOpensDetail() {
        let app = launch()
        XCTAssertTrue(row(app, "DE-01").waitForExistence(timeout: 15))

        app.tabBars.buttons["执行记录"].tap()

        let runRow = app.buttons.containing(NSPredicate(format: "label CONTAINS %@", "#1")).firstMatch
        XCTAssertTrue(runRow.waitForExistence(timeout: 15), "执行记录列表未渲染")
        runRow.tap()

        XCTAssertTrue(
            app.navigationBars["执行 #1"].waitForExistence(timeout: 15),
            "点击记录应进入进度页"
        )
    }

    // MARK: - 真实模式确认面板

    func testRealModeRequiresConfirmation() {
        let app = launch()
        XCTAssertTrue(row(app, "DE-01").waitForExistence(timeout: 15))

        app.buttons["select-mode-toggle"].tap()
        row(app, "DE-01").tap()

        // 切到真实模式
        let realSegment = app.segmentedControls.buttons["真实"]
        if realSegment.waitForExistence(timeout: 5) {
            realSegment.tap()
        } else {
            app.buttons["真实"].tap()
        }

        app.buttons["submit-run"].tap()

        XCTAssertTrue(
            app.staticTexts["使用真实模型执行？"].waitForExistence(timeout: 10),
            "真实模式必须先弹确认面板"
        )
        XCTAssertTrue(app.buttons["confirm-start"].exists, "主按钮应存在")

        // 改走离线：面板关闭并直接创建执行
        app.buttons["confirm-use-offline"].tap()
        XCTAssertTrue(app.navigationBars["执行 #1"].waitForExistence(timeout: 15))
    }

    // MARK: - 空态

    func testEmptyListShowsEmptyState() {
        let app = launch(scenario: "empty")

        XCTAssertTrue(
            app.staticTexts["还没有用例"].waitForExistence(timeout: 15),
            "空数据应进入空态，而不是一直骨架屏或报错"
        )
    }

    // MARK: - 连接失败

    func testConnectionFailureOffersRetry() {
        let app = launch(scenario: "unreachable")

        XCTAssertTrue(app.staticTexts["加载失败"].waitForExistence(timeout: 15))
        XCTAssertTrue(app.buttons["重试"].exists, "失败态必须给出可执行动作")
    }
}
