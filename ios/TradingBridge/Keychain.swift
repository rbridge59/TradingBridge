import Foundation
import Security

/// Keeps the sign-in token in the device's keychain. It is never backed up to another device.
enum Keychain {
    private static let query: [CFString: Any] = [
        kSecClass: kSecClassGenericPassword,
        kSecAttrService: "TradingBridge",
        kSecAttrAccount: "token",
    ]

    static var token: String? {
        get {
            var result: CFTypeRef?
            let read = query.merging([kSecReturnData: true]) { $1 }
            guard SecItemCopyMatching(read as CFDictionary, &result) == errSecSuccess,
                  let data = result as? Data
            else { return nil }
            return String(data: data, encoding: .utf8)
        }
        set {
            SecItemDelete(query as CFDictionary)
            guard let newValue else { return }
            let item = query.merging([
                kSecValueData: Data(newValue.utf8),
                kSecAttrAccessible: kSecAttrAccessibleWhenUnlockedThisDeviceOnly,
            ]) { $1 }
            SecItemAdd(item as CFDictionary, nil)
        }
    }
}
