import Foundation

// These match the server's JSON, with snake_case names converted by the decoder.
// Dates stay as "yyyy-MM-dd" text: they are trading days, not moments in time.

struct ServerStatus: Decodable, Equatable {
    struct Costs: Decodable, Equatable {
        let buyTax: Double
        let slippage: Double
        let commission: Double
    }

    let ready: Bool
    let refreshing: Bool
    let progress: Double
    let error: String?
    let demo: Bool
    let pricesDate: String?
    let currencySymbol: String
    let benchmark: String
    let nextTradeDate: String
    let costs: Costs
}

struct Today: Decodable {
    let pricesDate: String
    let buy: [Idea]
    let sell: [Holding]
    let hold: [Holding]
    let running: [Pick]
    let pastHitRate: Double?
    /// Missing on servers from before Claude's suggestions were added.
    let claude: ClaudeIdeas?
    /// Missing on servers from before emerging shares were added.
    let emerging: EmergingIdeas?
}

/// Growth and worst fall of one line in a test on past prices.
struct TestStats: Decodable {
    let totalReturn: Double
    let yearlyReturn: Double
    let worstFall: Double
}

/// How ideas for smaller, fast-growing companies did on past prices.
struct EmergingPast: Decodable {
    let strategy: TestStats
    let benchmark: TestStats
    let averageShare: TestStats
}

struct EmergingIdeas: Decodable {
    let growing: Int
    let growthNeeded: Double
    let benchmark: String
    let testedFrom: String?
    let past: EmergingPast?
    let buy: [Idea]
    let running: [Pick]
}

/// Every smaller company growing fast enough, best ranked first.
struct EmergingList: Decodable {
    struct Row: Decodable, Identifiable {
        let symbol: String
        let name: String
        let salesGrowth: Double
        let latestGrowth: Double
        let growthYears: Int
        let rank: Double?
        var id: String { symbol }
    }

    let companies: Int
    let growing: Int
    let growthNeeded: Double
    let growthYears: Int
    let benchmark: String
    let testedFrom: String?
    let past: EmergingPast?
    let shares: [Row]
}

struct ClaudeIdeas: Decodable {
    let enabled: Bool
    let reviewing: Bool
    let error: String?
    let reviewDate: String?
    let finished: Bool
    let shortlisted: Int
    let studied: Int
    let saidBuy: Int
    let nextReview: String?
    let costThisMonth: Double?
    let buy: [Idea]
    let running: [Pick]
}

/// What Claude made of one company.
struct Study: Decodable {
    struct Source: Decodable {
        let title: String
        let url: String

        /// Only web pages are ever opened.
        var link: URL? {
            guard let url = URL(string: url), ["http", "https"].contains(url.scheme?.lowercased()) else { return nil }
            return url
        }
    }

    let studiedOn: String
    let view: String
    let conviction: Int
    let summary: String
    let resultsUsed: String
    let reasons: [String]
    let risks: [String]
    let sources: [Source]
}

/// Claude's advice against a share that another method suggests, or that the person holds.
struct Avoid: Decodable {
    let studiedOn: String
    let summary: String

    var text: String {
        "Claude says to avoid this share. \(summary) Studied \(Format.date(studiedOn))."
    }
}

struct Idea: Decodable, Identifiable {
    let symbol: String
    let name: String
    let sector: String
    let price: Double?
    let maxPrice: Double
    let stopPrice: Double
    let forecast: Double
    let suggestedAmount: Double
    let reasons: [String]
    let study: Study?
    /// Missing on older servers, here and below.
    let avoid: Avoid?
    /// Missing on older servers, like the one on a share's page.
    let slippage: Double?
    let held: Bool
    let ordered: Bool
    var id: String { symbol }
}

struct Holding: Decodable, Identifiable {
    let symbol: String
    let name: String
    let shares: Double
    let sharesFree: Double
    let value: Double
    let gain: Double
    let gainPct: Double
    let stopPrice: Double
    let rank: Double?
    let advice: String
    let adviceReason: String
    let avoid: Avoid?
    var id: String { symbol }
}

/// A suggestion the server made earlier, with its result so far.
struct Pick: Decodable, Identifiable {
    let symbol: String
    let name: String
    let suggestedOn: String
    let status: String
    let entryDate: String?
    let `return`: Double?
    let benchmarkReturn: Double?
    let stopPrice: Double?
    let avoid: Avoid?
    var id: String { symbol + suggestedOn }
}

struct ShareRow: Decodable, Identifiable {
    let symbol: String
    let name: String
    let sector: String
    let price: Double?
    let forecast: Double?
    let rank: Double?
    var id: String { symbol }
}

/// Shares that jumped at the opening or broke out on the latest day.
struct Scan: Decodable {
    struct Row: Decodable, Identifiable {
        let symbol: String
        let name: String
        let gap: Double
        let move: Double
        let held: Bool
        var id: String { symbol }
    }

    struct Past: Decodable, Identifiable {
        let days: Int
        let marketUpOnly: Bool
        let count: Int
        let `return`: Double
        let averageShare: Double
        let beatAverage: Double
        var id: String { "\(days) \(marketUpOnly)" }
    }

    let pricesDate: String
    let gapSize: Double
    let breakoutGap: Double
    let breakouts: [Row]
    let gaps: [Row]
    let past: [Past]
}

struct ShareDetail: Decodable {
    struct Point: Decodable {
        let date: String
        let price: Double

        init(from decoder: Decoder) throws {
            var pair = try decoder.unkeyedContainer()
            date = try pair.decode(String.self)
            price = try pair.decode(Double.self)
        }
    }

    let symbol: String
    let name: String
    let sector: String
    let price: Double?
    let forecast: Double?
    let rank: Double?
    let reasons: [String]
    let study: Study?
    let avoid: Avoid?
    let slippage: Double?
    let chart: [Point]
    /// Missing on servers from before this was added.
    let chartLink: String?

    var chartPage: URL? {
        guard let chartLink, let url = URL(string: chartLink), url.scheme == "https" else { return nil }
        return url
    }
}

struct Portfolio: Decodable {
    struct Curve: Decodable {
        let dates: [String]
        let account: [Double]
        let benchmark: [Double]
    }

    let startedOn: String
    let startingCash: Double
    let cash: Double
    let value: Double
    let dividends: Double
    let holdings: [Holding]
    let orders: [Order]
    let rejected: [Order]
    let trades: [Trade]
    let curve: Curve
}

struct Order: Decodable, Identifiable {
    let id: Int
    let symbol: String
    let name: String
    let side: String
    let amount: Double?
    let shares: Double?
    let notBefore: String
    let note: String
}

struct Trade: Decodable {
    let name: String
    let side: String
    let date: String
    let shares: Double
    let price: Double
    let cash: Double
}

struct Performance: Decodable {
    struct Live: Decodable {
        let picks: [Pick]
        let judged: Int
        let beatBenchmark: Int
        let averageReturn: Double?
        let averageBenchmark: Double?
    }

    struct Backtest: Decodable {
        struct AllStats: Decodable {
            let strategy: TestStats?
            let benchmark: TestStats?
            let averageShare: TestStats?
        }

        let dates: [String]
        let strategy: [Double]
        let benchmark: [Double]
        let averageShare: [Double]
        let stats: AllStats
        let trades: Int
        let beatBenchmark: Double?
    }

    struct Forecast: Decodable {
        let pastPicks: Int
        let hitRate: Double?
    }

    struct Emerging: Decodable {
        let benchmark: String
        let live: Live
        let backtest: Backtest
    }

    let live: Live
    let claude: Live?
    let emerging: Emerging?
    let backtest: Backtest
    let forecast: Forecast
}

struct NewOrder: Encodable {
    let side: String
    let symbol: String
    var amount: Double?
    var shares: Double?
    var maxPrice: Double?
}
