import SwiftUI

struct RecordView: View {
    @Environment(Session.self) private var session

    private var benchmark: String { session.status?.benchmark ?? "Tracker fund" }

    var body: some View {
        NavigationStack {
            Page(title: "Do they work?", path: "performance") { (record: Performance) in
                if let claude = record.claude, !claude.picks.isEmpty {
                    live(claude, title: "Live: Claude's ideas")
                }
                live(record.live, title: "Live: price-trend ideas")
                if let emerging = record.emerging {
                    live(emerging.live, title: "Live: emerging share ideas", benchmark: emerging.benchmark)
                }
                test(record.backtest, record.forecast)
                if let emerging = record.emerging { emergingTest(emerging) }
            }
            .navigationDestination(for: String.self) { ShareView(symbol: $0) }
        }
    }

    private func live(_ live: Performance.Live, title: String, benchmark: String? = nil) -> some View {
        Section {
            if live.judged > 0 {
                LabeledContent("Beat the \(benchmark ?? self.benchmark)", value: "\(live.beatBenchmark) of \(live.judged)")
                LabeledContent("Average return") { ChangeText(value: live.averageReturn) }
                LabeledContent("Tracker, same dates") { ChangeText(value: live.averageBenchmark) }
            }
            if live.picks.isEmpty { Text("No suggestions yet.") }
            ForEach(live.picks) { pick in
                NavigationLink(value: pick.symbol) {
                    LabeledContent {
                        ChangeText(value: pick.return)
                    } label: {
                        Text(pick.name)
                        Text("\(Format.date(pick.suggestedOn)) · \(Self.statusText(pick.status))")
                    }
                }
            }
        } header: {
            Text(title)
        } footer: {
            Text("Every suggestion is recorded on the day it's made and can't be changed afterwards. "
                + "This is the evidence that matters most.")
        }
    }

    @ViewBuilder
    private func test(_ test: Performance.Backtest, _ forecast: Performance.Forecast) -> some View {
        Section {
            Text(Self.verdict(test.stats, forecast))
            growth(test, benchmark: benchmark)
        } header: {
            Text("Price-trend ideas tested on past prices")
        } footer: {
            Text("The test uses today's list of companies, so shares that did badly and dropped out of the index "
                + "are missing. That flatters the suggestions and “a little of every share” alike, "
                + "so compare those two with each other.")
        }
    }

    @ViewBuilder
    private func growth(_ test: Performance.Backtest, benchmark: String) -> some View {
        LineChart(
            dates: test.dates,
            series: [
                .init(name: "Following every suggestion", values: test.strategy),
                .init(name: benchmark, values: test.benchmark),
                .init(name: "A little of every share", values: test.averageShare),
            ],
            label: "Growth of the suggestions compared with the market",
            format: { Format.change($0 - 1, digits: 0) }
        )
        stats("Following every suggestion", test.stats.strategy)
        stats(benchmark, test.stats.benchmark)
        stats("A little of every share", test.stats.averageShare)
    }

    private func emergingTest(_ emerging: Performance.Emerging) -> some View {
        let test = emerging.backtest
        return Section {
            if test.stats.strategy == nil {
                Text("There isn't enough history yet to test these.")
            } else {
                growth(test, benchmark: emerging.benchmark)
            }
        } header: {
            Text("Emerging share ideas tested on past prices")
        } footer: {
            Text("Weak evidence: there are only four years of sales figures, so the test is short. "
                + "\(Format.percent(test.beatBenchmark, digits: 0)) of \(test.trades.formatted()) finished trades beat "
                + "the tracker, so the result rests on a few big winners. Companies that failed or shrank "
                + "are missing from today's list.")
        }
    }

    @ViewBuilder
    private func stats(_ name: String, _ stats: TestStats?) -> some View {
        if let stats {
            LabeledContent {
                Text("\(Format.change(stats.yearlyReturn)) a year").monospacedDigit()
            } label: {
                Text(name)
                Text("Worst fall \(Format.change(stats.worstFall, digits: 0))")
            }
        }
    }

    static func statusText(_ status: String) -> String {
        switch status {
        case "waiting": "New"
        case "open": "Running"
        case "closing": "Selling"
        case "closed": "Sold"
        case "missed": "Skipped, opened too high"
        default: status
        }
    }

    static func verdict(_ stats: Performance.Backtest.AllStats, _ forecast: Performance.Forecast) -> String {
        guard let strategy = stats.strategy, let average = stats.averageShare else {
            return "There isn't enough price history yet to test the method."
        }
        let lead = "After costs, following every suggestion would have grown "
            + "\(Format.change(strategy.yearlyReturn)) a year, against \(Format.change(average.yearlyReturn)) "
            + "for simply owning a little of every share. "
        if strategy.yearlyReturn <= average.yearlyReturn {
            return lead + "On this evidence the suggestions don't beat the market, "
                + "so don't use them with real money."
        }
        if (forecast.hitRate ?? 0) < 0.53 {
            return lead + "That lead is weak evidence, because the individual forecasts were right "
                + "only slightly more often than a coin toss."
        }
        return lead + "That is encouraging, but past results often don't repeat, "
            + "so watch how the live suggestions do."
    }
}
