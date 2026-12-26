import SwiftUI

struct SharesView: View {
    @Environment(Session.self) private var session
    @State private var search = ""

    var body: some View {
        NavigationStack {
            Page(title: "All shares", path: "shares") { (shares: [ShareRow]) in
                Section {
                    NavigationLink("Emerging shares") { EmergingView() }
                    NavigationLink("Jumps and breakouts") { ScanView() }
                }
                Section {
                    ForEach(shares.filter(matches)) { share in
                        NavigationLink(value: share.symbol) {
                            LabeledContent {
                                VStack(alignment: .trailing) {
                                    Text(Format.rank(share.rank)).foregroundStyle(.primary)
                                    Text(Format.change(share.forecast)).font(.subheadline)
                                }
                                .monospacedDigit()
                            } label: {
                                Text(share.name)
                                Text(share.sector)
                            }
                        }
                    }
                } header: {
                    Text("Best forecast first")
                } footer: {
                    Text("The forecast is how far a share is expected to beat or lag the average share "
                        + "over three months.")
                }
            }
            .searchable(text: $search, prompt: "Find a share")
            .navigationDestination(for: String.self) { ShareView(symbol: $0) }
        }
    }

    private func matches(_ share: ShareRow) -> Bool {
        let text = search.trimmingCharacters(in: .whitespaces)
        return text.isEmpty
            || "\(share.name) \(share.symbol) \(share.sector)".localizedCaseInsensitiveContains(text)
    }
}

struct ShareView: View {
    @Environment(Session.self) private var session
    let symbol: String
    @State private var ticket: Ticket?

    var body: some View {
        let currency = session.status?.currencySymbol ?? "£"
        Page(title: "Share", path: "shares/\(symbol)") { (share: ShareDetail) in
            Section {
                VStack(alignment: .leading) {
                    Text(share.name).font(.brandTitle)
                    Text("\(share.symbol) · \(share.sector)").foregroundStyle(.secondary)
                }
                LabeledContent("Last close", value: Format.money(share.price, symbol: currency))
                LabeledContent("Forecast over 3 months", value: Format.change(share.forecast))
                LabeledContent("Ranking", value: Format.rank(share.rank))
            }
            Section("Price") {
                LineChart(
                    dates: share.chart.map(\.date),
                    series: [.init(name: "Price", values: share.chart.map(\.price))],
                    label: "\(share.name) closing price over two years",
                    format: { Format.money($0, symbol: currency) }
                )
                if let page = share.chartPage {
                    Link(destination: page) { Label("Live charts and news on TradingView", systemImage: "safari") }
                }
            }
            if let study = share.study { StudySection(study: study) }
            Section("Behind the ranking") {
                ForEach(share.reasons, id: \.self) { Text($0) }
            }
            if share.price != nil {
                Button("Buy with practice money") { ticket = .buy(share) }
            }
        }
        .navigationBarTitleDisplayMode(.inline)
        .sheet(item: $ticket) { OrderView(ticket: $0) }
    }
}

private struct StudySection: View {
    let study: Study

    var body: some View {
        Section {
            Text("\(Text(title).bold()) \(study.summary)")
            LabeledContent("Conviction", value: "\(study.conviction) out of 5")
            points("For", study.reasons)
            points("What could go wrong", study.risks)
            ForEach(Array(study.sources.enumerated()), id: \.offset) { _, source in
                if let link = source.link {
                    Link(destination: link) { Label(source.title, systemImage: "safari") }
                }
            }
        } header: {
            Text("Claude's view")
        } footer: {
            Text("Results used: \(study.resultsUsed). Studied \(Format.date(study.studiedOn)).")
        }
    }

    private var title: String {
        switch study.view {
        case "buy": "Buy."
        case "avoid": "Avoid."
        default: "Hold."
        }
    }

    private func points(_ title: String, _ items: [String]) -> some View {
        VStack(alignment: .leading, spacing: 6) {
            Text(title).font(.subheadline.bold())
            ForEach(items, id: \.self) { Text("• \($0)") }
        }
    }
}
