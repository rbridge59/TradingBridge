import SwiftUI

struct TodayView: View {
    @Environment(Session.self) private var session
    @State private var ticket: Ticket?

    private var symbol: String { session.status?.currencySymbol ?? "£" }

    var body: some View {
        NavigationStack {
            Page(title: "What to do today", path: "today") { (today: Today) in
                if !today.sell.isEmpty {
                    Section("Sell") {
                        ForEach(today.sell) { HoldingRow(holding: $0, ticket: $ticket) }
                    }
                }
                if let claude = today.claude, claude.enabled || !claude.buy.isEmpty || !claude.running.isEmpty {
                    claudeSections(claude)
                }
                Section {
                    if today.buy.isEmpty {
                        Text("Nothing new to buy today. New ideas appear when an earlier one is sold "
                            + "and another share qualifies.")
                    }
                    ForEach(today.buy) { idea in ideaRow(idea) }
                } header: {
                    Text("Buy: ideas from price trends")
                } footer: {
                    Text(evidence(today))
                }
                if let emerging = today.emerging { emergingSections(emerging) }
                if !today.hold.isEmpty {
                    Section("Keep") {
                        ForEach(today.hold) { HoldingRow(holding: $0, ticket: $ticket) }
                    }
                }
                if !today.running.isEmpty {
                    Section("Earlier price-trend ideas still running") {
                        ForEach(today.running) { runningRow($0) }
                    }
                }
            }
            .navigationDestination(for: String.self) { ShareView(symbol: $0) }
            .toolbar {
                ToolbarItem(placement: .topBarLeading) { BrandLockup().fixedSize() }
            }
        }
        .sheet(item: $ticket) { OrderView(ticket: $0) }
    }

    @ViewBuilder
    private func claudeSections(_ claude: ClaudeIdeas) -> some View {
        Section {
            if claude.buy.isEmpty { Text("Nothing new from Claude today.") }
            ForEach(claude.buy) { idea in ideaRow(idea) }
        } header: {
            Text("Buy: Claude's ideas")
        } footer: {
            Text(claude.progress + " Claude can be wrong or misread a report, and this can't be tested on "
                + "past years, so check the sources and the track record.")
        }
        if !claude.running.isEmpty {
            Section("Claude's earlier ideas still running") {
                ForEach(claude.running) { runningRow($0) }
            }
        }
    }

    @ViewBuilder
    private func emergingSections(_ emerging: EmergingIdeas) -> some View {
        Section {
            if emerging.buy.isEmpty { Text("No new emerging shares to buy today.") }
            ForEach(emerging.buy) { idea in ideaRow(idea) }
            NavigationLink("All \(emerging.growing) fast-growing companies") { EmergingView() }
        } header: {
            Text("Buy: emerging shares")
        } footer: {
            Text("Smaller UK companies whose sales are growing by \(Format.percent(emerging.growthNeeded, digits: 0)) "
                + "a year or more, with the best price trends. Smaller shares swing more and cost more to trade. "
                + EmergingView.evidence(emerging.past, since: emerging.testedFrom, benchmark: emerging.benchmark))
        }
        if !emerging.running.isEmpty {
            Section("Earlier emerging share ideas still running") {
                ForEach(emerging.running) { runningRow($0) }
            }
        }
    }

    private func runningRow(_ pick: Pick) -> some View {
        NavigationLink(value: pick.symbol) {
            LabeledContent {
                ChangeText(value: pick.return)
            } label: {
                Text(pick.name)
                Text("Sell at or below \(Format.money(pick.stopPrice, symbol: symbol))")
                if pick.avoid != nil { AvoidLabel(text: "Claude says avoid") }
            }
        }
    }

    private func ideaRow(_ idea: Idea) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            NavigationLink(value: idea.symbol) {
                VStack(alignment: .leading) {
                    Text(idea.name).font(.brandHeadline)
                    Text("Last close \(Format.money(idea.price, symbol: symbol))")
                        .font(.subheadline).foregroundStyle(.secondary)
                }
            }
            if let avoid = idea.avoid { AvoidLabel(text: avoid.text) }
            if let study = idea.study { Text(study.summary) }
            Text("Buy at the next open, up to \(Format.money(idea.maxPrice, symbol: symbol)).")
            Text("Sell if it closes at or below \(Format.money(idea.stopPrice, symbol: symbol)), "
                + "or the app says so.")
            if let study = idea.study {
                Text("Claude's conviction: \(study.conviction) out of 5. Tap the name for reasons and sources.")
            } else {
                Text("Forecast: \(Format.change(idea.forecast)) against the average share over 3 months.")
            }
            if idea.ordered || idea.held {
                Text(idea.ordered ? "Order waiting" : "You hold this").foregroundStyle(.secondary)
            } else {
                Button("Buy with practice money") { ticket = .buy(idea) }
                    .buttonStyle(.borderedProminent)
            }
        }
        .font(.subheadline)
        .padding(.vertical, 4)
    }

    private func evidence(_ today: Today) -> String {
        var text = "Worked out from closing prices on \(Format.date(today.pricesDate)). "
        if let rate = today.pastHitRate {
            text += "On past prices, \(Format.percent(rate, digits: 0)) of the top picks beat the average "
                + "share over the next three months. A coin toss would get 50%. "
        }
        if let costs = session.status?.costs {
            text += "Buying and later selling costs about "
                + "\(Format.percent(costs.buyTax + 2 * costs.slippage)) plus two "
                + "\(Format.money(costs.commission, symbol: symbol)) fees, so a smaller forecast "
                + "is unlikely to pay for itself."
        }
        return text
    }
}

extension ClaudeIdeas {
    /// How the latest review went, in a sentence or two.
    var progress: String {
        if let error { return error }
        if reviewing { return "Claude is studying companies now: \(studied) of \(shortlisted) done." }
        guard let reviewDate else { return "Claude's first review starts once prices are up to date." }
        if !finished { return "Claude has studied \(studied) of \(shortlisted) companies and will carry on soon." }
        var text = "On \(Format.date(reviewDate)) Claude read the results and news of \(studied) companies "
            + "and rated \(saidBuy) of them a buy. The next review is due on \(Format.date(nextReview))."
        if let costThisMonth {
            text += " It has cost about \(Format.money(costThisMonth, symbol: "$")) this month."
        }
        return text
    }
}

struct AvoidLabel: View {
    let text: String

    var body: some View {
        Label(text, systemImage: "exclamationmark.triangle").foregroundStyle(Color.caution)
    }
}

struct HoldingRow: View {
    @Environment(Session.self) private var session
    let holding: Holding
    @Binding var ticket: Ticket?

    var body: some View {
        let symbol = session.status?.currencySymbol ?? "£"
        VStack(alignment: .leading, spacing: 8) {
            NavigationLink(value: holding.symbol) {
                LabeledContent {
                    VStack(alignment: .trailing) {
                        Text(Format.money(holding.value, symbol: symbol)).foregroundStyle(.primary)
                        ChangeText(value: holding.gainPct)
                    }
                    .monospacedDigit()
                } label: {
                    Text(holding.name)
                    Text("\(Format.count(holding.shares)) shares")
                }
            }
            if holding.advice == "sell" {
                Text(holding.adviceReason).font(.subheadline)
            } else {
                Text("Sell if it closes at or below \(Format.money(holding.stopPrice, symbol: symbol)).")
                    .font(.subheadline).foregroundStyle(.secondary)
                if let avoid = holding.avoid { AvoidLabel(text: avoid.text).font(.subheadline) }
            }
            if holding.sharesFree > 0 {
                if holding.advice == "sell" {
                    Button("Sell") { ticket = .sell(holding) }.buttonStyle(.borderedProminent)
                } else {
                    Button("Sell") { ticket = .sell(holding) }.buttonStyle(.bordered)
                }
            } else {
                Text("Sale waiting").font(.subheadline).foregroundStyle(.secondary)
            }
        }
        .padding(.vertical, 4)
    }
}
