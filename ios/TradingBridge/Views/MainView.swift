import SwiftUI

struct MainView: View {
    @Environment(Session.self) private var session
    @Environment(\.scenePhase) private var scenePhase

    var body: some View {
        TabView {
            TodayView().tabItem { Label("Today", systemImage: "checklist") }
            PortfolioView().tabItem { Label("Portfolio", systemImage: "briefcase") }
            SharesView().tabItem { Label("Shares", systemImage: "list.number") }
            RecordView().tabItem { Label("Track record", systemImage: "chart.xyaxis.line") }
        }
        .task(id: scenePhase) {
            guard scenePhase == .active else { return }
            while !Task.isCancelled {
                await session.updateStatus()
                let busy = session.status.map { $0.refreshing || !$0.ready } ?? true
                try? await Task.sleep(for: .seconds(busy ? 4 : 60))
            }
        }
    }
}

/// A page that loads one thing from the server and shows it as a list.
struct Page<Value: Decodable, Content: View>: View {
    @Environment(Session.self) private var session
    let title: String
    let path: String
    @ViewBuilder let content: (Value) -> Content

    @State private var value: Value?
    @State private var error: String?

    var body: some View {
        List {
            Group {
                StatusNotices()
                if let error {
                    Section {
                        Label(error, systemImage: "exclamationmark.triangle")
                        Button("Try again") { Task { await load() } }
                    }
                }
                if let value { content(value) }
            }
            .brandRows()
        }
        .brandPage()
        .overlay {
            if value == nil && error == nil {
                if session.status?.ready == false {
                    ContentUnavailableView("Getting prices", systemImage: "arrow.down.circle",
                        description: Text("The server's first download takes a few minutes."))
                } else {
                    ProgressView()
                }
            }
        }
        .navigationTitle(title)
        .refreshable { await load() }
        .task(id: session.version) { await load() }
    }

    private func load() async {
        do {
            value = try await session.run { try await $0.get(path) }
            error = nil
        } catch let failure as APIError where failure.status == 503 {
            value = nil // still loading its prices; the status check will bring us back
            error = nil
        } catch let failure as APIError {
            error = failure.message
        } catch {
            // Cancelled because the page went away or started loading again.
        }
    }
}

private struct StatusNotices: View {
    @Environment(Session.self) private var session

    var body: some View {
        if let status = session.status, status.demo || status.refreshing || status.error != nil {
            Section {
                if status.demo {
                    Label("Demo: these prices are made up.", systemImage: "info.circle")
                }
                if status.refreshing {
                    ProgressView(value: status.progress) { Text("Updating prices") }
                } else if let error = status.error {
                    Label(error, systemImage: "exclamationmark.triangle")
                }
            }
            .font(.subheadline)
        }
    }
}
