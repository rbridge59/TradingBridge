import SwiftUI

struct PortfolioView: View {
    @Environment(Session.self) private var session
    @State private var ticket: Ticket?
    @State private var resetting = false
    @State private var newCash = 10_000.0
    @State private var error: String?

    private var symbol: String { session.status?.currencySymbol ?? "£" }
    private var benchmark: String { session.status?.benchmark ?? "Tracker fund" }

    var body: some View {
        NavigationStack {
            Page(title: "Practice portfolio", path: "portfolio") { (portfolio: Portfolio) in
                summary(portfolio)
                if !portfolio.orders.isEmpty { waiting(portfolio.orders) }
                Section("Holdings") {
                    if portfolio.holdings.isEmpty { Text("You don't hold any shares yet.") }
                    ForEach(portfolio.holdings) { HoldingRow(holding: $0, ticket: $ticket) }
                }
                if !portfolio.rejected.isEmpty {
                    Section("Orders that didn't go through") {
                        ForEach(portfolio.rejected) { order in
                            VStack(alignment: .leading) {
                                Text("\(order.side == "buy" ? "Buy" : "Sell") \(order.name)")
                                Text(order.note).font(.subheadline).foregroundStyle(.secondary)
                            }
                        }
                    }
                }
                if !portfolio.trades.isEmpty { trades(portfolio.trades) }
                Section {
                    Button("Start again", role: .destructive) {
                        newCash = portfolio.startingCash
                        resetting = true
                    }
                } footer: {
                    Text("Clears the practice portfolio and lets you choose a new starting amount.")
                }
            }
            .navigationDestination(for: String.self) { ShareView(symbol: $0) }
            .toolbar {
                Button("Sign out") { session.signOut() }
            }
        }
        .sheet(item: $ticket) { OrderView(ticket: $0) }
        .alert("Start again?", isPresented: $resetting) {
            TextField("Practice money", value: $newCash, format: .number).keyboardType(.decimalPad)
            Button("Delete and start again", role: .destructive) {
                attempt { try await $0.reset(startingCash: newCash) }
            }
            Button("Cancel", role: .cancel) {}
        } message: {
            Text("This deletes your practice holdings, orders and trades. Enter the practice money to start with. "
                + "The track record of suggestions is kept.")
        }
        .alert("That didn't work", isPresented: .constant(error != nil)) {
            Button("OK") { error = nil }
        } message: {
            Text(error ?? "")
        }
    }

    @ViewBuilder
    private func summary(_ p: Portfolio) -> some View {
        Section {
            LabeledContent("Total value", value: Format.money(p.value, symbol: symbol)).fontWeight(.semibold)
            LabeledContent("Gain or loss") { ChangeText(value: p.value / p.startingCash - 1) }
            LabeledContent("Cash", value: Format.money(p.cash, symbol: symbol))
            LabeledContent("Dividends received", value: Format.money(p.dividends, symbol: symbol))
        } footer: {
            Text("Started with \(Format.money(p.startingCash, symbol: symbol)) on \(Format.date(p.startedOn)).")
        }
        Section("Compared with a tracker fund") {
            LineChart(
                dates: p.curve.dates,
                series: [
                    .init(name: "Your portfolio", values: p.curve.account),
                    .init(name: benchmark, values: p.curve.benchmark),
                ],
                label: "Value of your practice portfolio over time",
                format: { Format.money($0, symbol: symbol, digits: 0) }
            )
        }
    }

    private func waiting(_ orders: [Order]) -> some View {
        Section("Waiting to trade") {
            ForEach(orders) { order in
                LabeledContent {
                    Button("Cancel") { attempt { try await $0.cancelOrder(order.id) } }
                        .buttonStyle(.bordered)
                } label: {
                    Text("\(order.side == "buy" ? "Buy" : "Sell") \(order.name)")
                    Text("\(size(order)), from \(Format.date(order.notBefore))")
                }
            }
        }
    }

    private func trades(_ trades: [Trade]) -> some View {
        Section("Trades") {
            ForEach(Array(trades.enumerated()), id: \.offset) { _, trade in
                LabeledContent {
                    Text((trade.cash > 0 ? "+" : "") + Format.money(trade.cash, symbol: symbol)).monospacedDigit()
                } label: {
                    Text("\(trade.side == "buy" ? "Bought" : "Sold") \(Format.count(trade.shares)) \(trade.name)")
                    Text("\(Format.date(trade.date)) at \(Format.money(trade.price, symbol: symbol))")
                }
            }
        }
    }

    private func size(_ order: Order) -> String {
        if let amount = order.amount { return Format.money(amount, symbol: symbol) }
        return "\(Format.count(order.shares ?? 0)) shares"
    }

    private func attempt(_ request: @escaping (API) async throws -> Void) {
        Task {
            do { try await session.change(request) } catch { self.error = error.localizedDescription }
        }
    }
}
