import SwiftUI

/// The russellbridge brand: shared teal mark, neutrals and type, with blue as this app's accent.
/// The accent itself is the AccentColor asset. Body text stays in the system font.
extension Color {
    static let page = Color(light: 0xF7F8FA, dark: 0x0B1215)
    static let surface = Color(light: 0xFFFFFF, dark: 0x121B1F)
    static let rule = Color(light: 0xE3E7EC, dark: 0x22303A)
    static let quiet = Color(light: 0x5B6472, dark: 0x93A1A8)
    static let brandTeal = Color(light: 0x0E7C86, dark: 0x2BB5C0)
}

extension Font {
    static let brandTitle = Font.custom("SpaceGrotesk-Bold", size: 24, relativeTo: .title2)
    static let brandHeadline = Font.custom("SpaceGrotesk-SemiBold", size: 18, relativeTo: .headline)
    static let brandMono = Font.custom("JetBrainsMono-Bold", size: 17, relativeTo: .headline)
}

enum Brand {
    /// Navigation titles are drawn by UIKit, so their font is set there.
    @MainActor
    static func styleNavigationTitles() {
        func font(_ name: String, _ size: CGFloat, _ style: UIFont.TextStyle, limit: CGFloat) -> UIFont {
            let base = UIFont(name: name, size: size) ?? .systemFont(ofSize: size, weight: .bold)
            return UIFontMetrics(forTextStyle: style).scaledFont(for: base, maximumPointSize: limit)
        }
        let bar = UINavigationBar.appearance()
        bar.largeTitleTextAttributes = [.font: font("SpaceGrotesk-Bold", 32, .largeTitle, limit: 44)]
        bar.titleTextAttributes = [.font: font("SpaceGrotesk-SemiBold", 17, .headline, limit: 22)]
    }
}

/// The bridge mark with the app's name beside it, as on the other russellbridge apps.
struct BrandLockup: View {
    var body: some View {
        HStack(spacing: 10) {
            BrandMark().frame(width: 28, height: 28)
            Text("rb\(Text("/").foregroundStyle(Color.quiet))\(Text("trading").foregroundStyle(Color.accentColor))")
                .font(.brandMono)
        }
        .accessibilityElement(children: .ignore)
        .accessibilityLabel("TradingBridge")
    }
}

struct BrandMark: View {
    var body: some View {
        Canvas { context, size in
            context.scaleBy(x: size.width / 32, y: size.height / 32)
            var lines = Path(roundedRect: CGRect(x: 1.5, y: 1.5, width: 29, height: 29), cornerRadius: 7.5)
            lines.move(to: CGPoint(x: 7.5, y: 25))
            lines.addLine(to: CGPoint(x: 7.5, y: 21))
            lines.addCurve(to: CGPoint(x: 16, y: 11.5), control1: CGPoint(x: 7.5, y: 15.5),
                           control2: CGPoint(x: 11, y: 11.5))
            lines.addCurve(to: CGPoint(x: 24.5, y: 21), control1: CGPoint(x: 21, y: 11.5),
                           control2: CGPoint(x: 24.5, y: 15.5))
            lines.addLine(to: CGPoint(x: 24.5, y: 25))
            lines.move(to: CGPoint(x: 5, y: 11.5))
            lines.addLine(to: CGPoint(x: 27, y: 11.5))
            context.stroke(lines, with: .color(.brandTeal), style: StrokeStyle(lineWidth: 2.6, lineCap: .round))
            context.fill(Path(ellipseIn: CGRect(x: 13.2, y: 17.7, width: 5.6, height: 5.6)), with: .color(.accentColor))
        }
    }
}

extension View {
    /// Brand background for a list or form. Its rows need `brandRows()` as well.
    func brandPage() -> some View {
        scrollContentBackground(.hidden).background(Color.page)
    }

    func brandRows() -> some View {
        listRowBackground(Color.surface).listRowSeparatorTint(.rule)
    }
}
