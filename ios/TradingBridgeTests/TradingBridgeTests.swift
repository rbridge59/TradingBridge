import XCTest
@testable import TradingBridge

final class TradingBridgeTests: XCTestCase {
    func testServerAddresses() {
        XCTAssertEqual(API.serverURL(from: " 192.168.1.20:8080/ ")?.absoluteString, "http://192.168.1.20:8080")
        XCTAssertEqual(API.serverURL(from: "https://trade.example.com")?.absoluteString, "https://trade.example.com")
        for bad in ["", "  ", "ftp://x", "http://"] {
            XCTAssertNil(API.serverURL(from: bad), bad)
        }
    }

    func testBrandFontsAreInTheApp() {
        for name in ["SpaceGrotesk-Bold", "SpaceGrotesk-SemiBold", "JetBrainsMono-Bold"] {
            XCTAssertNotNil(UIFont(name: name, size: 17), name)
        }
    }

    func testFormatting() {
        XCTAssertEqual(Format.money(-1234.5, symbol: "£"), "−£" + 1234.5.formatted(.number.precision(.fractionLength(2))))
        XCTAssertEqual(Format.change(0.0001).first, Format.percent(0).first)
        XCTAssertTrue(Format.change(-0.05).hasPrefix("−"))
        XCTAssertEqual(Format.rank(1), "Top 1%")
        XCTAssertEqual(Format.rank(0), "Bottom 1%")
        XCTAssertEqual(Format.rank(nil), "Not ranked")
    }

    func testDatesKeepTheirDayInEveryTimeZone() {
        XCTAssertTrue(Format.date("2026-06-01").contains("1"))
        XCTAssertFalse(Format.date("2026-06-01").contains("31"))
    }

    func testOnlyWebPagesAreOpenedAsSources() {
        XCTAssertNotNil(Study.Source(title: "", url: "https://example.com/a").link)
        XCTAssertNil(Study.Source(title: "", url: "tel:123").link)
    }

    /// Servers from before Claude's suggestions don't send them.
    func testTodayFromAnOlderServer() throws {
        let json = #"{"prices_date":"2026-12-24","buy":[],"sell":[],"hold":[],"running":[],"past_hit_rate":0.49}"#
        let today = try API.decoder.decode(Today.self, from: Data(json.utf8))
        XCTAssertNil(today.claude)
        XCTAssertNil(today.emerging)
    }

    /// Runs against a real server when one is given, so the app and the server can't drift apart.
    func testEveryPageAgainstTheServer() async throws {
        let environment = ProcessInfo.processInfo.environment
        guard let address = environment["TB_TEST_SERVER"], let server = API.serverURL(from: address) else {
            throw XCTSkip("Set TB_TEST_SERVER to test against a server")
        }
        var api = API(server: server)
        do {
            _ = try await api.signIn(password: "wrong")
            XCTFail("A wrong password was accepted")
        } catch let error as APIError {
            XCTAssertEqual(error.status, 401)
        }
        api.token = try await api.signIn(password: environment["TB_TEST_PASSWORD"] ?? "")

        let status: ServerStatus = try await api.get("status")
        XCTAssertTrue(status.ready)
        let today: Today = try await api.get("today")
        let doubted = try XCTUnwrap(today.buy.first { $0.avoid != nil })
        XCTAssertEqual(Ticket.buy(doubted).avoid?.text.hasPrefix("Claude says to avoid this share."), true)
        let idea = try XCTUnwrap(today.claude?.buy.first)
        let studied = try await api.share(idea.symbol)
        let study = try XCTUnwrap(studied.study)
        XCTAssertEqual(study.view, "buy")
        XCTAssertNotNil(study.sources.first?.link)
        let shares: [ShareRow] = try await api.get("shares")
        XCTAssertGreaterThan(shares.count, 50)
        let share = try await api.share(shares[0].symbol)
        XCTAssertGreaterThan(share.chart.count, 100)
        XCTAssertEqual(share.chartPage?.host(), "www.tradingview.com")
        let scan: Scan = try await api.get("scan")
        XCTAssertEqual(scan.past.count, 6)
        let emerging: EmergingList = try await api.get("emerging")
        XCTAssertEqual(emerging.shares.count, emerging.growing)
        let grower = try await api.share(try XCTUnwrap(today.emerging?.buy.first).symbol)
        XCTAssertGreaterThan(try XCTUnwrap(grower.slippage), status.costs.slippage)
        let record: Performance = try await api.get("performance")
        XCTAssertNotNil(record.backtest.stats.strategy)
        XCTAssertEqual(record.claude?.picks.isEmpty, false)
        XCTAssertNotNil(record.emerging?.backtest.stats.strategy)

        try await api.place(NewOrder(side: "buy", symbol: shares[0].symbol, amount: 500, maxPrice: 1e6))
        var portfolio: Portfolio = try await api.get("portfolio")
        let order = try XCTUnwrap(portfolio.orders.last)
        XCTAssertEqual(order.amount, 500)
        try await api.cancelOrder(order.id)
        portfolio = try await api.get("portfolio")
        XCTAssertFalse(portfolio.orders.contains { $0.id == order.id })

        try await api.signOut()
        do {
            let _: ServerStatus = try await api.get("status")
            XCTFail("The token still worked after signing out")
        } catch let error as APIError {
            XCTAssertEqual(error.status, 401)
        }
    }
}
