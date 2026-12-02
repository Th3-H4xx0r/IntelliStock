import Foundation
import Testing
@testable import IntelliStock

// The cross-language pin: these vectors were produced with CPython's
// json.dumps(..., sort_keys=True, separators=(",", ":"), ensure_ascii=False)
// and hashlib.sha256, the way the API computes body_sha256 (contract §5).

nonisolated let kVectorAHash = "15d67143989b33dd3b4423b0f683824b4394e9af80191b336c6d79c15cec3d5d"

struct ApprovalFingerprintTests {
    private func parse(_ text: String) throws -> JSON { try JSON(data: Data(text.utf8)) }

    @Test func matchesPythonForAnOrder() throws {
        let body = try parse(#"{"symbol":"TQQQ","qty":10,"side":"buy","type":"market","limit_price":null}"#)
        let bytes = try #require(ApprovalFingerprint.canonicalJSON(method: "POST", path: "/brokerages/b1/orders", query: .object(JSONObject()), body: body))
        #expect(String(decoding: bytes, as: UTF8.self) == #"{"body":{"limit_price":null,"qty":10,"side":"buy","symbol":"TQQQ","type":"market"},"method":"POST","path":"/brokerages/b1/orders","query":{}}"#)
        #expect(ApprovalFingerprint.sha256Hex(method: "POST", path: "/brokerages/b1/orders", query: .object(JSONObject()), body: body) == kVectorAHash)
    }

    @Test func matchesPythonForFloatsUnicodeAndEscapes() throws {
        // Keys deliberately out of order; numbers as FastAPI's JSON encoder writes them.
        let body = try parse(#"{"z":1.0,"a":[0.1,1e+16,9500000000000000.0,1e-05,0.0001,-0.0,123.45],"name":"Café ☕ \"q\"\n\t\u0001","nested":{"b":true,"a":null},"B":2,"_k":"x"}"#)
        let query = try parse(#"{"dry":"false"}"#)
        let bytes = try #require(ApprovalFingerprint.canonicalJSON(method: "POST", path: "/instances/alpaca-main/live-command", query: query, body: body))
        #expect(String(decoding: bytes, as: UTF8.self) == #"{"body":{"B":2,"_k":"x","a":[0.1,1e+16,9500000000000000.0,1e-05,0.0001,-0.0,123.45],"name":"Café ☕ \"q\"\n\t\u0001","nested":{"a":null,"b":true},"z":1.0},"method":"POST","path":"/instances/alpaca-main/live-command","query":{"dry":"false"}}"#)
        #expect(ApprovalFingerprint.sha256Hex(method: "POST", path: "/instances/alpaca-main/live-command", query: query, body: body)
                == "75f4624cffd3532685712841e50e14fcd1326bd508569e0d137f76f7f19ea5f8")
    }

    @Test func matchesPythonForANullBodyAndAListQuery() throws {
        let query = try parse(#"{"status":["a","b"]}"#)
        #expect(ApprovalFingerprint.sha256Hex(method: "DELETE", path: "/strategies/doc 7", query: query, body: .null)
                == "3cabaf62f5af592cd98c01381cf5562cd18fb067d5eee33830ceea18d8c1b016")
    }

    @Test(arguments: [
        (5.0, "5.0"), (0.1, "0.1"), (1e16, "1e+16"), (9.5e15, "9500000000000000.0"), (1e-05, "1e-05"),
        (0.0001, "0.0001"), (-0.0, "-0.0"), (0.0, "0.0"), (123.45, "123.45"), (1e22, "1e+22"),
        (1.5e-07, "1.5e-07"), (123456789.125, "123456789.125"), (-2.5, "-2.5"),
    ])
    func pythonFloatReprMatchesPythonRepr(value: Double, repr: String) {
        #expect(pythonFloatRepr(value) == repr)
    }

    @Test func sortsKeysByCodePointNotSwiftCollation() throws {
        // "e\u{0301}" (a decomposed é) sorts before "f" by code point, as Python does,
        // but after it under Swift's String <, which compares canonically.
        let body: JSON = .object(JSONObject([("f", .int(2)), ("e\u{0301}", .int(1)), ("Z", .int(3)), ("_", .int(4))]))
        let bytes = try #require(ApprovalFingerprint.canonicalJSON(method: "GET", path: "/p", query: .object(JSONObject()), body: body))
        #expect(bytes.starts(with: Data("{\"body\":{\"Z\":3,\"_\":4,\"e\u{0301}\":1,\"f\":2}".utf8)))   // bytes, not String ==
    }

    // An approval as the API serves it (FastAPI: ensure_ascii=False, keys in
    // the row's order), made by CPython with the hash the API computes: an
    // astral-plane key that sorts after U+FF01 by code point (before it in
    // UTF-16), DEL and U+2028 left raw, "/" unescaped, the Int64 bounds,
    // floats at the edges of repr's fixed range, false/true/null beside 0
    // and 1, and keys that start with a decomposed and a composed é.
    nonisolated static let servedApproval = Data(base64Encoded: "eyJib2R5Ijp7Iu+8gSI6MSwi8J+YgCI6Miwiei9/IjoiYS9i4oCoY39cdTAwMDBcdTAwMWZcIlxcIiwibWF4Ijo5MjIzMzcyMDM2ODU0Nzc1ODA3LCJtaW4iOi05MjIzMzcyMDM2ODU0Nzc1ODA4LCJmIjpbMS4wLDFlKzE2LDk5OTk5OTk5OTk5OTk5OTguMCw1ZS0zMjQsMS43OTc2OTMxMzQ4NjIzMTU3ZSszMDgsMC4zMDAwMDAwMDAwMDAwMDAwNCwwLjAwMDEsMTAwMDAwMDAwMDAwMDAwMC4wLDIuNWUtMDUsMWUrMjEsLTFlLTA3XSwiZmxhZ3MiOlt0cnVlLGZhbHNlLG51bGwsMCwxLDAuMCwxLjBdLCJuZXN0Ijp7IiI6W10sImXMgSI6e30sIsOpeCI6IsOpIn19LCJib2R5X3NoYTI1NiI6ImYxMjVmZDE1ZmYzNGZiMzJjZjc4MWI3NmVmY2VmM2MwZTYwNjBmMjlmZTkxY2MwZGNjMWY3ZTRiMmE2OTNlYjgiLCJxdWVyeSI6eyJxIjoiMSIsIvCfmIAiOlsieCJdfSwicGF0aCI6Ii9icm9rZXJhZ2VzL2LDqS9vcmRlcnMiLCJtZXRob2QiOiJQT1NUIiwic3RhdHVzIjoicGVuZGluZyIsImlkIjoiYXBfeDEifQ==")!
    /// The same values with every non-ASCII character \u-escaped.
    nonisolated static let servedApprovalEscaped = Data(#"{"body":{"\uff01":1,"\ud83d\ude00":2,"z/\u007f":"a/b\u2028c\u007f\u0000\u001f\"\\","max":9223372036854775807,"min":-9223372036854775808,"f":[1.0,1e+16,9999999999999998.0,5e-324,1.7976931348623157e+308,0.30000000000000004,0.0001,1000000000000000.0,2.5e-05,1e+21,-1e-07],"flags":[true,false,null,0,1,0.0,1.0],"nest":{"":[],"e\u0301":{},"\u00e9x":"\u00e9"}},"body_sha256":"f125fd15ff34fb32cf781b76efcef3c0e6060f29fe91cc0dcc1f7e4b2a693eb8","query":{"q":"1","\ud83d\ude00":["x"]},"path":"/brokerages/b\u00e9/orders","method":"POST","status":"pending","id":"ap_x1"}"#.utf8)
    nonisolated static let servedCanonical = Data(base64Encoded: "eyJib2R5Ijp7ImYiOlsxLjAsMWUrMTYsOTk5OTk5OTk5OTk5OTk5OC4wLDVlLTMyNCwxLjc5NzY5MzEzNDg2MjMxNTdlKzMwOCwwLjMwMDAwMDAwMDAwMDAwMDA0LDAuMDAwMSwxMDAwMDAwMDAwMDAwMDAwLjAsMi41ZS0wNSwxZSsyMSwtMWUtMDddLCJmbGFncyI6W3RydWUsZmFsc2UsbnVsbCwwLDEsMC4wLDEuMF0sIm1heCI6OTIyMzM3MjAzNjg1NDc3NTgwNywibWluIjotOTIyMzM3MjAzNjg1NDc3NTgwOCwibmVzdCI6eyIiOltdLCJlzIEiOnt9LCLDqXgiOiLDqSJ9LCJ6L38iOiJhL2LigKhjf1x1MDAwMFx1MDAxZlwiXFwiLCLvvIEiOjEsIvCfmIAiOjJ9LCJtZXRob2QiOiJQT1NUIiwicGF0aCI6Ii9icm9rZXJhZ2VzL2LDqS9vcmRlcnMiLCJxdWVyeSI6eyJxIjoiMSIsIvCfmIAiOlsieCJdfX0=")!

    @Test(arguments: [servedApproval, servedApprovalEscaped])
    func aServedApprovalHashesAsPythonDoes(served: Data) throws {
        let approval = McpApproval(json: try JSON(data: served))
        #expect(approval.bodySha256 == "f125fd15ff34fb32cf781b76efcef3c0e6060f29fe91cc0dcc1f7e4b2a693eb8")
        #expect(ApprovalFingerprint.canonicalJSON(method: approval.method, path: approval.path, query: approval.query, body: approval.body)
                == Self.servedCanonical)
        #expect(ApprovalFingerprint.matches(approval))
    }

    /// Python keeps 2^64 exact; it doesn't fit an Int, so the app can't
    /// rebuild the hash and Approve stays closed.
    @Test func anIntegerPastInt64NeverMatches() throws {
        let approval = McpApproval(json: try JSON(data: Data(#"{"id":"ap_x2","status":"pending","method":"POST","path":"/p","query":{},"body":{"qty":18446744073709551616},"body_sha256":"9675eee8e4a76d2ea8cd22c8eb9a47606b69557185dce92136c6e10e3c541976"}"#.utf8)))
        #expect(approval.bodySha256 == "9675eee8e4a76d2ea8cd22c8eb9a47606b69557185dce92136c6e10e3c541976")
        #expect(!ApprovalFingerprint.matches(approval))
    }

    /// "é" and "e\u{301}" are two keys to Python but one to a Swift
    /// dictionary, which compares strings canonically; the app keeps one
    /// of them, so the hash can't match and Approve stays closed.
    @Test func canonicallyEquivalentKeysNeverMatch() throws {
        let approval = McpApproval(json: try JSON(data: Data(#"{"id":"ap_x3","status":"pending","method":"POST","path":"/p","query":{},"body":{"\u00e9":1,"e\u0301":2},"body_sha256":"4dff1f615a99576a86f27f87a1b78356d5e1b8e2517b76e991e9247636a636a5"}"#.utf8)))
        #expect(approval.bodySha256 == "4dff1f615a99576a86f27f87a1b78356d5e1b8e2517b76e991e9247636a636a5")
        #expect(approval.body.orderedObject?.count == 1)
        #expect(!ApprovalFingerprint.matches(approval))
    }

    @Test func nonFiniteNumbersHaveNoFingerprint() {
        #expect(ApprovalFingerprint.sha256Hex(method: "POST", path: "/p", query: .null, body: ["x": .double(.nan)]) == nil)
    }

    @Test func messageBytesAreTheContractString() {
        #expect(ApprovalMessage.bytes(id: "ap_7f3c", bodySha256: kVectorAHash, decision: .approve, ts: 1_763_538_000)
                == Data("ap_7f3c|\(kVectorAHash)|approve|1763538000".utf8))
        #expect(ApprovalMessage.bytes(id: "ap_7f3c", bodySha256: kVectorAHash, decision: .deny, ts: 7)
                == Data("ap_7f3c|\(kVectorAHash)|deny|7".utf8))
    }

    @Test func approvalIdsAreValidated() {
        for ok in ["ap_7f3c", "3f2b1c4e-9d1a-4c8e-b2f0-7a6d5e4c3b2a", String(repeating: "a", count: 128)] { #expect(ApprovalIds.isValid(ok)) }
        for bad in ["", "../brokerages", "a/b", "a%2Fb", "ap 1", "ap.1", String(repeating: "a", count: 129)] { #expect(!ApprovalIds.isValid(bad)) }
    }
}
