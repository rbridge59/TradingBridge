import Foundation
import Observation

/// Who is signed in, to which server, and what that server last said about itself.
@MainActor
@Observable
final class Session {
    private(set) var api: API?
    private(set) var status: ServerStatus?
    /// Goes up whenever the pages should load their figures again.
    private(set) var version = 0

    private static let serverKey = "server"

    var isSignedIn: Bool { api != nil }
    var savedServer: String { UserDefaults.standard.string(forKey: Self.serverKey) ?? "" }

    init() {
        if let server = API.serverURL(from: savedServer), let token = Keychain.token {
            api = API(server: server, token: token)
        }
    }

    func signIn(server text: String, password: String) async throws {
        guard let server = API.serverURL(from: text) else {
            throw APIError(message: "That address doesn't look right. Try something like 192.168.1.20:8080.")
        }
        var api = API(server: server)
        api.token = try await api.signIn(password: password)
        Keychain.token = api.token
        UserDefaults.standard.set(server.absoluteString, forKey: Self.serverKey)
        self.api = api
    }

    func signOut() {
        let old = api
        forget()
        Task { try? await old?.signOut() }
    }

    private func forget() {
        Keychain.token = nil
        api = nil
        status = nil
    }

    /// Runs a request, signing out if the server no longer accepts the token.
    func run<T>(_ request: (API) async throws -> T) async throws -> T {
        guard let api else { throw CancellationError() }
        do {
            return try await request(api)
        } catch let error as APIError where error.status == 401 {
            forget()
            throw error
        }
    }

    /// Places or cancels an order, then has every page load its figures again.
    func change(_ request: (API) async throws -> Void) async throws {
        try await run(request)
        version += 1
    }

    func updateStatus() async {
        guard let new: ServerStatus = try? await run({ try await $0.get("status") }) else { return }
        let old = status
        status = new
        if let old, old.ready != new.ready || old.pricesDate != new.pricesDate
            || (old.refreshing && !new.refreshing) {
            version += 1
        }
    }
}
