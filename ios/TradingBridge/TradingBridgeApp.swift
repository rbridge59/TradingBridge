import SwiftUI

@main
struct TradingBridgeApp: App {
    @State private var session = Session()

    init() {
        Brand.styleNavigationTitles()
    }

    var body: some Scene {
        WindowGroup {
            Group {
                if session.isSignedIn {
                    MainView()
                } else {
                    SignInView()
                }
            }
            .environment(session)
        }
    }
}
