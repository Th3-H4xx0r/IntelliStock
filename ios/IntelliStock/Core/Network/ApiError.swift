import Foundation

/// A user-facing API error, ported from `api_error.dart`.
///
/// FastAPI's `{detail}` may be a string, a list of `{msg|message}` validation
/// objects, or any other value; all three flatten into one message. Without a
/// detail, transport failures get the same friendly copy the Flutter app showed.
nonisolated struct ApiError: Error, LocalizedError, Equatable, Sendable {
    let message: String
    let statusCode: Int?
    /// A validation answer's full list of problems (`{"errors": […]}`);
    /// `message` is the first. Empty when the body has none.
    let errors: [String]
    /// The body's machine-readable `code` (`password_incorrect`), if any.
    let code: String?
    /// A 429's wait: the body's `retry_after_s`, else the `Retry-After` header.
    let retryAfterSeconds: Int?

    init(message: String, statusCode: Int? = nil, errors: [String] = [], code: String? = nil, retryAfterSeconds: Int? = nil) {
        self.message = message
        self.statusCode = statusCode
        self.errors = errors
        self.code = code
        self.retryAfterSeconds = retryAfterSeconds
    }

    var errorDescription: String? { message }

    static func from(status: Int?, body: Data?, transport: URLError?, retryAfter header: String? = nil) -> ApiError {
        let json: JSON? = if let body, !body.isEmpty { try? JSON(data: body) } else { nil }
        let message = json.flatMap(detailMessage) ?? fallbackMessage(status: status, transport: transport)
        let errors = (json?["errors"].arrayValue ?? []).compactMap { item -> String? in
            let text = item.isObject ? (item["msg"].string ?? item["message"].string) : item.string
            return text?.isEmpty == false ? text : nil
        }
        let code: String? = if case .string(let c)? = json?["code"], !c.isEmpty { c } else { nil }
        let retryAfter = json?["retry_after_s"].int
            ?? header.flatMap { Int($0.trimmingCharacters(in: .whitespaces)) }
        return ApiError(message: message, statusCode: status, errors: errors, code: code, retryAfterSeconds: retryAfter)
    }

    /// FastAPI's `{detail}` as one message, or nil when there is none.
    private static func detailMessage(_ json: JSON) -> String? {
        let detail = json["detail"]
        switch detail {
        case .null:
            return nil
        case .string(let s):
            return s
        case .array(let items):
            return items.map { item -> String in
                if item.object != nil {
                    return item["msg"].string ?? item["message"].string ?? item.dartDescription
                }
                return item.dartDescription
            }.joined(separator: "; ")
        default:
            return detail.dartDescription
        }
    }

    private static func fallbackMessage(status: Int?, transport: URLError?) -> String {
        if let transport {
            switch transport.code {
            case .timedOut:
                return "Request timed out. Check your connection and try again."
            case .notConnectedToInternet, .cannotFindHost, .cannotConnectToHost, .networkConnectionLost,
                 .dnsLookupFailed, .internationalRoamingOff, .dataNotAllowed, .callIsActive,
                 .secureConnectionFailed, .serverCertificateUntrusted, .serverCertificateHasBadDate,
                 .serverCertificateNotYetValid, .serverCertificateHasUnknownRoot, .clientCertificateRejected,
                 .appTransportSecurityRequiresSecureConnection:
                return "Cannot reach the server. Check your connection."
            default:
                return "Something went wrong."
            }
        }
        // Dio's bad-response message is a paragraph about validateStatus; the
        // status code is the only part of it a person can act on.
        if let status { return "The server responded with status \(status)." }
        return "Something went wrong."
    }
}
