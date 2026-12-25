import Foundation

struct APIError: LocalizedError, Equatable {
    let message: String
    var status = 0
    var errorDescription: String? { message }
}

/// Talks to the TradingBridge server.
struct API {
    let server: URL
    var token: String?
    var urlSession: URLSession = .shared

    /// Accepts what people type, such as "192.168.1.20:8080" or "https://trade.example.com/".
    static func serverURL(from text: String) -> URL? {
        var text = text.trimmingCharacters(in: .whitespacesAndNewlines)
        while text.hasSuffix("/") { text.removeLast() }
        guard !text.isEmpty else { return nil }
        if !text.contains("://") { text = "http://" + text }
        guard let url = URL(string: text), let scheme = url.scheme?.lowercased(),
              ["http", "https"].contains(scheme), url.host()?.isEmpty == false
        else { return nil }
        return url
    }

    func get<T: Decodable>(_ path: String) async throws -> T {
        let data = try await send("GET", path)
        do {
            return try Self.decoder.decode(T.self, from: data)
        } catch {
            throw APIError(message: "The server sent something this app doesn't understand. "
                + "Check that the app and the server are both up to date.")
        }
    }

    func share(_ symbol: String) async throws -> ShareDetail {
        try await get("shares/\(symbol)")
    }

    func signIn(password: String) async throws -> String {
        struct Reply: Decodable { let token: String }
        let data = try await send("POST", "login", body: ["password": password])
        return try Self.decoder.decode(Reply.self, from: data).token
    }

    func place(_ order: NewOrder) async throws {
        _ = try await send("POST", "orders", body: order)
    }

    func cancelOrder(_ id: Int) async throws {
        _ = try await send("DELETE", "orders/\(id)")
    }

    func reset(startingCash: Double) async throws {
        _ = try await send("POST", "portfolio/reset", body: ["starting_cash": startingCash])
    }

    func signOut() async throws {
        _ = try await send("POST", "logout")
    }

    static let decoder: JSONDecoder = {
        let decoder = JSONDecoder()
        decoder.keyDecodingStrategy = .convertFromSnakeCase
        return decoder
    }()

    private func send(_ method: String, _ path: String) async throws -> Data {
        try await send(method, path, bodyData: nil)
    }

    private func send(_ method: String, _ path: String, body: some Encodable) async throws -> Data {
        let encoder = JSONEncoder()
        encoder.keyEncodingStrategy = .convertToSnakeCase
        return try await send(method, path, bodyData: try encoder.encode(body))
    }

    private func send(_ method: String, _ path: String, bodyData: Data?) async throws -> Data {
        var request = URLRequest(url: server.appending(path: "api/v1/\(path)"), timeoutInterval: 20)
        request.httpMethod = method
        request.httpBody = bodyData
        if bodyData != nil {
            request.setValue("application/json", forHTTPHeaderField: "Content-Type")
        }
        if let token {
            request.setValue("Bearer \(token)", forHTTPHeaderField: "Authorization")
        }

        let data: Data, response: URLResponse
        do {
            (data, response) = try await urlSession.data(for: request)
        } catch let error as URLError {
            if error.code == .cancelled { throw CancellationError() }
            if error.code == .appTransportSecurityRequiresSecureConnection {
                throw APIError(message: "Use an https:// address. Plain http:// only works on your own network.")
            }
            throw APIError(message: "Can't reach the server. Check the address, and that the server is running.")
        }

        let status = (response as? HTTPURLResponse)?.statusCode ?? 0
        guard (200..<300).contains(status) else {
            struct Failure: Decodable { let detail: String }
            let detail = try? JSONDecoder().decode(Failure.self, from: data).detail
            throw APIError(message: detail ?? "The server couldn't do that (error \(status)).", status: status)
        }
        return data
    }
}
