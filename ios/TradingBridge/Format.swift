import SwiftUI

enum Format {
    static func money(_ value: Double?, symbol: String, digits: Int = 2) -> String {
        guard let value else { return "–" }
        return (value < 0 ? "−" : "") + symbol + fixed(value, digits)
    }

    static func percent(_ value: Double?, digits: Int = 1) -> String {
        guard let value else { return "–" }
        return fixed(value * 100, digits) + "%"
    }

    /// A change with its sign. Anything that rounds to zero gets no sign.
    static func change(_ value: Double?, digits: Int = 1) -> String {
        guard let value else { return "–" }
        let text = percent(value, digits: digits)
        if text == percent(0, digits: digits) { return text }
        return (value < 0 ? "−" : "+") + text
    }

    static func count(_ value: Double) -> String {
        value.formatted(.number.precision(.fractionLength(0...2)))
    }

    static func rank(_ rank: Double?) -> String {
        guard let rank else { return "Not ranked" }
        let share = { (v: Double) in "\(max(1, Int((v * 100).rounded(.up))))%" }
        return rank >= 0.5 ? "Top \(share(1 - rank))" : "Bottom \(share(rank))"
    }

    static func day(_ text: String) -> Date? {
        try? Date(text, strategy: .iso8601.year().month().day())
    }

    static func date(_ text: String?) -> String {
        guard let text, let date = day(text) else { return "–" }
        // The text is read as midnight UTC, so it has to be written in UTC as well.
        var style = Date.FormatStyle.dateTime.weekday(.abbreviated).day().month(.abbreviated)
        style.timeZone = .gmt
        return date.formatted(style)
    }

    private static func fixed(_ value: Double, _ digits: Int) -> String {
        abs(value).formatted(.number.precision(.fractionLength(digits)))
    }
}

/// A gain or loss, coloured, with a sign so that colour is never the only clue.
struct ChangeText: View {
    let value: Double?
    var body: some View {
        let text = Format.change(value)
        Text(text)
            .foregroundStyle(text.hasPrefix("+") ? Color.gain : text.hasPrefix("−") ? Color.loss : .primary)
            .monospacedDigit()
    }
}

extension Color {
    static let gain = Color(light: 0x15803D, dark: 0x4ADE80)
    static let loss = Color(light: 0xB3282A, dark: 0xFF8584)
    static let caution = Color(light: 0x9A3412, dark: 0xFDBA74)
    static let series1 = Color(light: 0x2563EB, dark: 0x3B82F6)
    static let series2 = Color(light: 0xD97706, dark: 0xD97706)
    static let series3 = Color(light: 0x0E9AA7, dark: 0x1F9AA5)

    init(light: UInt32, dark: UInt32) {
        self.init(uiColor: UIColor { traits in
            let hex = traits.userInterfaceStyle == .dark ? dark : light
            return UIColor(
                red: CGFloat(hex >> 16 & 0xFF) / 255,
                green: CGFloat(hex >> 8 & 0xFF) / 255,
                blue: CGFloat(hex & 0xFF) / 255,
                alpha: 1
            )
        })
    }
}
