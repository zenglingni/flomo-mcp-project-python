import SwiftUI

/// 指标带（原型 P4-B）：一行四格，而不是四张卡片。
///
/// 为什么不用卡片
/// ------------
/// 四张卡片会各占一块留白，四项指标本来就是"一起看"的关系；一条横带更容易横向扫读，
/// 也把纵向空间留给真正需要滚动的内容——逐条结果。
///
/// 异常格（例如 P0 失败 > 0）单独反白变红：这是"本次结论不可用/不通过"的信号，
/// 和其他三项中性指标放在同一视觉层级会被扫过去。
struct MetricBand: View {
    struct Metric: Identifiable {
        let id: String
        let title: String
        let value: String
        var isAlert: Bool = false
    }

    let metrics: [Metric]
    /// 指标带下方的一句结论，例如「P0 未通过，本次判为不通过」
    var note: String?

    var body: some View {
        VStack(alignment: .leading, spacing: 8) {
            HStack(spacing: 0) {
                ForEach(Array(metrics.enumerated()), id: \.element.id) { index, metric in
                    cell(metric)
                    if index < metrics.count - 1 {
                        Rectangle()
                            .fill(Theme.separator)
                            .frame(width: 1, height: 30)
                    }
                }
            }
            .padding(.vertical, 12)
            .background(Theme.card, in: RoundedRectangle(cornerRadius: Theme.Radius.card))

            if let note {
                Text(note)
                    .font(.caption)
                    .foregroundStyle(Theme.fail)
                    .padding(.leading, 2)
                    .accessibilityLabel("结论：\(note)")
            }
        }
    }

    private func cell(_ metric: Metric) -> some View {
        VStack(spacing: 4) {
            Text(metric.title)
                .font(.caption2)
                .foregroundStyle(metric.isAlert ? Color.white.opacity(0.85) : Color.secondary)

            Text(metric.value)
                // 语义字号而不是固定 17pt：Dynamic Type 放大时跟着走
                .font(.headline)
                .monospacedDigit()
                .lineLimit(1)
                .minimumScaleFactor(0.7)
                .foregroundStyle(metric.isAlert ? Color.white : Color.primary)
        }
        .frame(maxWidth: .infinity)
        .padding(.vertical, 4)
        .background {
            if metric.isAlert {
                RoundedRectangle(cornerRadius: 8).fill(Theme.failFill)
                    .padding(.horizontal, 4)
                    .padding(.vertical, 2)
            }
        }
        // 朗读成一个整体：「通过率 92%」。逐字读"通""过""率"和"9""2"毫无意义，
        // 异常格再补一句提示，让看不见颜色的人也知道该关注
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("\(metric.title) \(metric.value)")
        .accessibilityValue(metric.isAlert ? "需要关注" : "")
    }
}

#Preview {
    VStack(spacing: 16) {
        MetricBand(
            metrics: [
                MetricBand.Metric(id: "rate", title: "通过率", value: "92%"),
                MetricBand.Metric(id: "p0", title: "P0 失败", value: "1", isAlert: true),
                MetricBand.Metric(id: "time", title: "总耗时", value: "11.3s"),
                MetricBand.Metric(id: "mode", title: "模式", value: "离线"),
            ],
            note: "P0 未通过，本次判为不通过"
        )
        MetricBand(
            metrics: [
                MetricBand.Metric(id: "rate", title: "通过率", value: "—"),
                MetricBand.Metric(id: "p0", title: "P0 失败", value: "—"),
                MetricBand.Metric(id: "time", title: "总耗时", value: "0.8s"),
                MetricBand.Metric(id: "mode", title: "模式", value: "真实"),
            ]
        )
    }
    .padding()
    .background(Theme.canvas)
}
