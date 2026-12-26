import SwiftUI

/// Unusual moves on the latest day, and whether buying after them has worked before.
struct ScanView: View {
    var body: some View {
        Page(title: "Jumps and breakouts", path: "scan") { (scan: Scan) in
            Section {
                if scan.breakouts.isEmpty { Text("No breakouts that day.") }
                ForEach(scan.breakouts) { row($0) }
            } header: {
                Text("Breakouts on \(Format.date(scan.pricesDate))")
            } footer: {
                Text("Opened at least \(Format.percent(scan.breakoutGap, digits: 0)) up, closed above the day "
                    + "before's highest price, and were already above their 200-day average. "
                    + "These are not suggestions to buy.")
            }
            Section {
                if scan.gaps.isEmpty { Text("No share jumped that much.") }
                ForEach(scan.gaps) { row($0) }
            } header: {
                Text("Jumps at the opening")
            } footer: {
                Text("Opened at least \(Format.percent(scan.gapSize, digits: 0)) away from the last close. There is "
                    + "usually news behind it, so look it up. Now and then it is only a fault in the price data.")
            }
            if !scan.past.isEmpty {
                Section {
                    ForEach(scan.past.filter { !$0.marketUpOnly }) { past($0) }
                } header: {
                    Text("Do breakouts keep going?")
                } footer: {
                    Text("Every past breakout, bought at the next opening price, after tax and the spread but not "
                        + "dealing fees. Beside it is what the average share did over the same days.")
                }
                Section("Only on days the market rose") {
                    ForEach(scan.past.filter(\.marketUpOnly)) { past($0) }
                }
            }
        }
        .navigationBarTitleDisplayMode(.inline)
    }

    private func row(_ row: Scan.Row) -> some View {
        NavigationLink(value: row.symbol) {
            LabeledContent {
                VStack(alignment: .trailing) {
                    HStack(spacing: 4) { Text("Opened"); ChangeText(value: row.gap) }
                    HStack(spacing: 4) { Text("Closed"); ChangeText(value: row.move) }
                }
                .font(.subheadline)
            } label: {
                Text(row.name)
                if row.held { Text("You hold this") }
            }
        }
    }

    private func past(_ past: Scan.Past) -> some View {
        LabeledContent {
            VStack(alignment: .trailing) {
                Text(Format.change(past.return, digits: 2)).foregroundStyle(.primary)
                Text("Average share \(Format.change(past.averageShare, digits: 2))").font(.subheadline)
            }
            .monospacedDigit()
        } label: {
            Text("Sold after \(length(past.days))")
            Text("\(Format.percent(past.beatAverage, digits: 0)) of \(past.count.formatted()) beat the average share")
        }
    }

    private func length(_ days: Int) -> String {
        switch days {
        case 5: "1 week"
        case 20: "1 month"
        case 60: "3 months"
        default: "\(days) trading days"
        }
    }
}
