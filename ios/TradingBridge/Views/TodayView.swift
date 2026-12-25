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
                Section {
                    if today.buy.isEmpty {
                        Text("Nothing new to buy today. New ideas appear when an earlier one is sold "
                            + "and another share qualifies.")
                    }
                    ForEach(today.buy) { idea in ideaRow(idea) }
                } header: {
                    Text("Buy")
                } footer: {
                    Text(evidence(today))
                }
                if !today.hold.isEmpty {
                    Section("Keep") {
                        ForEach(today.hold) { HoldingRow(holding: $0, ticket: $ticket) }
                    }
                }
                if !today.running.isEmpty {
                    Section("Earlier ideas still running") {
                        ForEach(today.running) { pick in
                            NavigationLink(value: pick.symbol) {
                                LabeledContent {
                                    ChangeText(value: pick.return)
                                } label: {
                                    Text(pick.name)
                                    Text("Sell at or below \(Format.money(pick.stopPrice, symbol: symbol))")
                                }
                            }
                        }
                    }
                }
            }
            .navigationDestination(for: String.self) { ShareView(symbol: $0) }
        }
        .sheet(item: $ticket) { OrderView(ticket: $0) }
    }

    private func ideaRow(_ idea: Idea) -> some View {
        VStack(alignment: .leading, spacing: 10) {
            NavigationLink(value: idea.symbol) {
                VStack(alignment: .leading) {
                    Text(idea.name).font(.headline)
                    Text("Last close \(Format.money(idea.price, symbol: symbol))")
                        .font(.subheadline).foregroundStyle(.secondary)
                }
            }
            Text("Buy at the next open, up to \(Format.money(idea.maxPrice, symbol: symbol)).")
            Text("Sell if it closes at or below \(Format.money(idea.stopPrice, symbol: symbol)), "
                + "or the app says so.")
            Text("Forecast: \(Format.change(idea.forecast)) against the average share over 3 months.")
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
