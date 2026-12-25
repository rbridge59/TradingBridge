import SwiftUI

struct SignInView: View {
    @Environment(Session.self) private var session
    @State private var server = ""
    @State private var password = ""
    @State private var error: String?
    @State private var working = false

    var body: some View {
        NavigationStack {
            Form {
                Group {
                    Section {} header: {
                        BrandLockup()
                    }
                    Section {
                        TextField("192.168.1.20:8080", text: $server)
                            .keyboardType(.URL)
                            .textInputAutocapitalization(.never)
                            .autocorrectionDisabled()
                            .accessibilityLabel("Server address")
                            .accessibilityIdentifier("server")
                    } header: {
                        Text("Server address")
                    } footer: {
                        Text("The address you open TradingBridge at in a browser. "
                            + "Away from home, use an https:// address or a VPN.")
                    }
                    Section("Password") {
                        SecureField("Password", text: $password)
                            .textContentType(.password)
                            .accessibilityIdentifier("password")
                            .onSubmit(signIn)
                    }
                    Section {
                        Button(working ? "Signing in…" : "Sign in", action: signIn)
                            .disabled(working || server.isEmpty || password.isEmpty)
                    } footer: {
                        if let error { Text(error).foregroundStyle(Color.loss) }
                    }
                }
                .brandRows()
            }
            .brandPage()
            .navigationTitle("TradingBridge")
        }
        .onAppear { server = session.savedServer }
    }

    private func signIn() {
        guard !working else { return }
        working = true
        error = nil
        Task {
            do {
                try await session.signIn(server: server, password: password)
            } catch {
                self.error = error.localizedDescription
            }
            working = false
        }
    }
}
