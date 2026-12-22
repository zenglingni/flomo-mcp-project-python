import Foundation

/// 轮询节奏与停止条件的唯一来源。
///
/// 为什么单独抽出来
/// --------------
/// 进度页 1 秒、执行记录列表 2 秒，两处节奏不同又都得能停。节奏散落在各个模型里，
/// 改一次就要翻三个文件；更要紧的是"什么时候该停"（终态、离开页面、进后台）
/// 如果各写一遍，迟早有一处漏掉，然后变成"退到后台还在偷偷打接口"。
enum Polling {
    /// 执行进度：1 秒
    static let progressInterval: Duration = .seconds(1)
    /// 执行记录列表：2 秒
    static let runListInterval: Duration = .seconds(2)

    /// 可被取消的睡眠。返回 `false` 表示任务已被取消，调用方应立即退出循环。
    ///
    /// `Task.sleep` 抛 `CancellationError` 是正常路径，不该冒泡成用户可见的错误——
    /// 用户离开页面不是"失败"，弹一个错误提示反而莫名其妙。
    static func sleep(for interval: Duration) async -> Bool {
        do {
            try await Task.sleep(for: interval)
            return true
        } catch {
            return false
        }
    }
}
