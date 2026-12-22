import XCTest
@testable import FlomoTest

/// 骨架冒烟：只证明测试 target 能链接到 App target。
/// 真正的用例从 T1.1 起（ModelsTests / APIClientTests / PollingTests）。
final class SmokeTests: XCTestCase {
    func testThemeTokensAreCentralized() {
        XCTAssertEqual(Theme.Spacing.base, 12)
        XCTAssertEqual(Theme.Radius.card, 12)
    }
}
