import Foundation
import UserNotifications

/// The push the MCP server sends when an app starts a new session: category
/// "MCP_SESSION", title "New MCP sign-in", body "{client} signed in from {ip}.
/// Not you? Revoke it now.", data `{"session_id": <12 hex>}`. `apns_sender`
/// puts `category` and every data key at the top level, beside `aps`.
/// The category carries one action, End session, which ends that session.
nonisolated enum McpSessionPush {
    static let category = "MCP_SESSION"
    static let endActionId = "MCP_SESSION_END"
    static let endActionTitle = "End session"

    /// The session a push names: category "MCP_SESSION" (top level, or inside
    /// aps) and a hex session id of 8 to 64 characters. Else nil.
    static func sessionId(from userInfo: [AnyHashable: Any]) -> String? {
        let pushCategory = (userInfo["category"] as? String)
            ?? ((userInfo["aps"] as? [String: Any])?["category"] as? String)
        guard pushCategory == category, let id = userInfo["session_id"] as? String, isValid(id) else { return nil }
        return id.lowercased()
    }

    static func isValid(_ id: String) -> Bool {
        (8...64).contains(id.count) && id.allSatisfy(\.isHexDigit)
    }

    /// The notification category: End session is destructive, needs the
    /// iPhone unlocked, and brings the app forward. The revoke runs through
    /// the signed-in AppServices, which attach only once a scene connects; a
    /// background launch connects none, so a background action could end
    /// nothing.
    static func notificationCategory() -> UNNotificationCategory {
        let end = UNNotificationAction(identifier: endActionId, title: endActionTitle,
                                       options: [.destructive, .authenticationRequired, .foreground])
        return UNNotificationCategory(identifier: category, actions: [end], intentIdentifiers: [], options: [])
    }
}
