import SwiftUI

/// Smaller companies whose sales are growing fast, whether or not they are suggestions to buy.
struct EmergingView: View {
    var body: some View {
        Page(title: "Emerging shares", path: "emerging") { (list: EmergingList) in
            Section {
                if list.shares.isEmpty {
                    Text("There are no sales figures yet. They are fetched with the next price update.")
                }
                ForEach(list.shares) { row($0) }
            } header: {
                Text("Best price trend first")
            } footer: {
                Text("\(list.growing) of \(list.companies) smaller UK companies have grown their yearly sales by "
                    + "\(Format.percent(list.growthNeeded, digits: 0)) a year or more, on average over up to "
                    + "\(list.growthYears) years, and grew in the latest one. Not all of them are suggestions to buy: "
                    + "those are on the Today page. "
                    + Self.evidence(list.past, since: list.testedFrom, benchmark: list.benchmark))
            }
        }
        .navigationBarTitleDisplayMode(.inline)
    }

    private func row(_ row: EmergingList.Row) -> some View {
        NavigationLink(value: row.symbol) {
            LabeledContent {
                VStack(alignment: .trailing) {
                    Text(Format.rank(row.rank)).foregroundStyle(.primary)
                    HStack(spacing: 4) { Text("Latest year"); ChangeText(value: row.latestGrowth) }
                        .font(.subheadline)
                }
                .monospacedDigit()
            } label: {
                Text(row.name)
                Text("Sales \(Format.change(row.salesGrowth, digits: 0)) a year over "
                    + "\(row.growthYears == 1 ? "1 year" : "\(row.growthYears) years")")
            }
        }
    }

    /// What the past test says about buying these, good or bad.
    static func evidence(_ past: EmergingPast?, since: String?, benchmark: String) -> String {
        guard let past, let since else { return "There isn't enough history yet to say whether these ideas work." }
        let text = "Tested on past prices since \(Format.date(since)), following these ideas returned "
            + "\(Format.change(past.strategy.yearlyReturn)) a year after costs, against "
            + "\(Format.change(past.benchmark.yearlyReturn)) for a \(benchmark). "
        if past.strategy.yearlyReturn > max(past.benchmark.yearlyReturn, past.averageShare.yearlyReturn) {
            return text + "That is a short test, and in tests like this a few big winners often make all the "
                + "difference, so don't rely on it with real money."
        }
        return text + "So they haven't beaten the market. Don't use them with real money."
    }
}
