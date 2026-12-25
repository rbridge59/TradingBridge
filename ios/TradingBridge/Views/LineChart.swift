import Charts
import SwiftUI

/// Up to three lines on one scale. Drag across it to read the values for a day.
struct LineChart: View {
    struct Series {
        let name: String
        let values: [Double]
    }

    let dates: [String]
    let series: [Series]
    let label: String
    let format: (Double) -> String

    @State private var selected: Date?

    private struct Point: Identifiable {
        let id: String
        let day: Date
        let value: Double
        let name: String
    }

    private var points: [Point] {
        // The first line is the subject, so it is drawn last and sits on top.
        series.reversed().flatMap { line in
            zip(dates, line.values).compactMap { date, value in
                Format.day(date).map { Point(id: line.name + date, day: $0, value: value, name: line.name) }
            }
        }
    }

    var body: some View {
        if dates.count < 2 {
            Text("The chart starts once there are two days of prices.").foregroundStyle(.secondary)
        } else {
            VStack(alignment: .leading, spacing: 8) {
                readout
                Chart {
                    ForEach(points) { point in
                        LineMark(x: .value("Date", point.day), y: .value("Value", point.value))
                            .foregroundStyle(by: .value("Line", point.name))
                            .lineStyle(StrokeStyle(lineWidth: 2))
                    }
                    if let index = selectedIndex, let day = Format.day(dates[index]) {
                        RuleMark(x: .value("Date", day)).foregroundStyle(.secondary)
                    }
                }
                .chartForegroundStyleScale(
                    domain: series.map(\.name),
                    range: Array([Color.series1, .series2, .series3].prefix(series.count))
                )
                .chartLegend(.hidden)
                .chartYScale(domain: .automatic(includesZero: false))
                .chartYAxis {
                    AxisMarks { mark in
                        AxisGridLine()
                        AxisValueLabel {
                            if let value = mark.as(Double.self) { Text(format(value)) }
                        }
                    }
                }
                .chartXSelection(value: $selected)
                .frame(height: 220)
                .accessibilityLabel(label)
            }
            .padding(.vertical, 4)
        }
    }

    /// Doubles as the legend: each line's name and colour, with its value on the chosen day.
    private var readout: some View {
        let index = selectedIndex ?? dates.count - 1
        return VStack(alignment: .leading, spacing: 2) {
            Text(Format.date(dates[index]) + " " + dates[index].prefix(4)).foregroundStyle(.secondary)
            ForEach(Array(series.enumerated()), id: \.offset) { position, line in
                HStack(spacing: 6) {
                    if series.count > 1 {
                        Capsule().fill([Color.series1, .series2, .series3][position]).frame(width: 16, height: 3)
                        Text(line.name)
                        Spacer()
                    }
                    Text(format(line.values[index])).fontWeight(.semibold).monospacedDigit()
                }
            }
        }
        .font(.subheadline)
    }

    private var selectedIndex: Int? {
        guard let selected else { return nil }
        return dates.indices.min { a, b in distance(a, selected) < distance(b, selected) }
    }

    private func distance(_ index: Int, _ day: Date) -> TimeInterval {
        abs(Format.day(dates[index])?.timeIntervalSince(day) ?? .infinity)
    }
}
