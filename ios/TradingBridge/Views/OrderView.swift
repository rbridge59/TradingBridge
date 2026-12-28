import SwiftUI

/// What an order form needs to know before the person fills it in.
struct Ticket: Identifiable {
    let side: String
    let symbol: String
    let name: String
    let suggested: Double
    var maxPrice: Double?
    var slippage: Double?
    var avoid: Avoid?
    var id: String { side + symbol }

    static func buy(_ idea: Idea) -> Ticket {
        Ticket(side: "buy", symbol: idea.symbol, name: idea.name,
               suggested: idea.suggestedAmount.rounded(.down), maxPrice: idea.maxPrice, slippage: idea.slippage,
               avoid: idea.avoid)
    }

    static func buy(_ share: ShareDetail) -> Ticket {
        Ticket(side: "buy", symbol: share.symbol, name: share.name, suggested: 1000, slippage: share.slippage,
               avoid: share.avoid)
    }

    static func sell(_ holding: Holding) -> Ticket {
        Ticket(side: "sell", symbol: holding.symbol, name: holding.name, suggested: holding.sharesFree)
    }

    func order(size: Double) -> NewOrder {
        side == "buy"
            ? NewOrder(side: side, symbol: symbol, amount: size, maxPrice: maxPrice)
            : NewOrder(side: side, symbol: symbol, shares: size)
    }
}

struct OrderView: View {
    @Environment(Session.self) private var session
    @Environment(\.dismiss) private var dismiss
    let ticket: Ticket

    @State private var size: Double?
    @State private var error: String?
    @State private var working = false

    private var symbol: String { session.status?.currencySymbol ?? "£" }
    private var buying: Bool { ticket.side == "buy" }

    var body: some View {
        NavigationStack {
            Form {
                Group {
                    if let avoid = ticket.avoid { Section { AvoidLabel(text: avoid.text) } }
                    Section {
                        TextField("Amount", value: $size, format: .number)
                            .keyboardType(.decimalPad)
                            .accessibilityIdentifier("size")
                    } header: {
                        Text(buying ? "Practice money to spend (\(symbol))" : "Shares to sell")
                    } footer: {
                        Text(explanation)
                    }
                    Section {
                        Button(working ? "Placing order…" : "Place practice order", action: place)
                            .disabled(working || (size ?? 0) <= 0)
                    } footer: {
                        if let error { Text(error).foregroundStyle(Color.loss) }
                    }
                }
                .brandRows()
            }
            .brandPage()
            .navigationTitle("\(buying ? "Buy" : "Sell") \(ticket.name)")
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) { Button("Cancel") { dismiss() } }
            }
        }
        .onAppear { size = ticket.suggested }
    }

    private var explanation: String {
        guard let status = session.status else { return "" }
        var text = "The order goes through at the opening price on \(Format.date(status.nextTradeDate)), "
            + "or the next trading day after that."
        if let limit = ticket.maxPrice {
            text += " It will be skipped if the price opens above \(Format.money(limit, symbol: symbol))."
        }
        if buying {
            text += " Costs are taken off as they would be for real: \(Format.percent(status.costs.buyTax)) tax, "
                + "about \(Format.percent(ticket.slippage ?? status.costs.slippage, digits: 2)) for the spread and a "
                + "\(Format.money(status.costs.commission, symbol: symbol)) dealing fee."
        }
        return text
    }

    private func place() {
        guard let size, !working else { return }
        working = true
        error = nil
        Task {
            do {
                try await session.change { try await $0.place(ticket.order(size: size)) }
                dismiss()
            } catch {
                self.error = error.localizedDescription
            }
            working = false
        }
    }
}
