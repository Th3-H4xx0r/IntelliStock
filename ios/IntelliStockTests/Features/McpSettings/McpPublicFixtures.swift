import Foundation
@testable import IntelliStock

// Public-access bodies for the MCP settings tests and snapshots: the shapes
// backend/mcp_settings.py's view writes (exposure, public_readiness, the
// status additions, client tiers), and the proxy guides
// backend/mcp_proxy_guides.py serves for https://intellistock-mcp.example.com.

nonisolated enum McpPublicFixtures {
    static let base = "https://intellistock-mcp.example.com"
    static let host = "intellistock-mcp.example.com"

    /// An ISO stamp `seconds` from now.
    static func iso(_ seconds: TimeInterval, from now: Date = Date()) -> String {
        let f = ISO8601DateFormatter()
        f.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        return f.string(from: now.addingTimeInterval(seconds))
    }

    static func check(_ id: String, _ level: String, _ ok: Bool?, _ text: String) -> JSON {
        ["id": .string(id), "level": .string(level), "ok": ok.map(JSON.bool) ?? .null, "text": .string(text)]
    }

    /// The backend's checks, with `failing` ids set to false. Each one's text is
    /// what the backend says in that state: its pass or its fail sentence (a
    /// manual check has one).
    static func checks(failing: Set<String> = []) -> [JSON] {
        let rows: [(String, String, String, String)] = [
            ("address", "blocker", "An https public address is set", "No https public address is set"),
            ("container", "blocker", "The MCP server has taken these settings", "The MCP server hasn't confirmed these settings yet"),
            ("client_ip", "blocker", "Trusted proxies and the client address header are set",
             "Trusted proxies and the client address header are not set"),
            ("container_client_ip", "blocker", "The MCP server uses the saved trusted proxies and header",
             "The MCP server isn't using the saved trusted proxies and header yet"),
            ("passkey", "warning", "A passkey is enrolled for intellistock-mcp.example.com",
             "No passkey is enrolled for intellistock-mcp.example.com yet"),
            ("totp_fallback", "warning", "Only passkeys can sign in on the public address",
             "Authenticator codes are allowed on the public address"),
            ("dcr", "warning", "Apps can't register themselves", "Apps can register themselves, with your approval"),
            ("client_tiers", "warning", "No app besides Jarvis has full access", "Claude Code has full access"),
            ("approval_device", "warning", "An iPhone is registered for approvals", "No iPhone is registered for approvals"),
            ("egress", "manual", "", "Check that the MCP server can reach only the API's MCP port"),
            ("edge", "manual", "", "Check that your proxy terminates TLS and rate-limits sign-in"),
        ]
        return rows.map { id, level, passed, failed in
            let ok: Bool? = level == "manual" ? nil : !failing.contains(id)
            return check(id, level, ok, ok == true ? passed : failed)
        }
    }

    static func readiness(failing: Set<String> = [], confirmed: Bool = false) -> JSON {
        let checks = checks(failing: failing)
        let ready = !checks.contains { $0["level"].string == "blocker" && $0["ok"].boolValue == false }
        return ["exposure": "public", "confirmed": .bool(confirmed), "ready": .bool(ready), "checks": .array(checks)]
    }

    static let privateReadiness: JSON = ["exposure": "private", "confirmed": false, "ready": true, "checks": []]

    static func exposure(inForce: String = "public", confirmed: Bool = false, confirmedAt: String? = nil,
                         withdrawn: JSON = .null, totp: Bool = false, idle: Int? = nil, max: Int? = nil,
                         jarvisTier: String = "full", proxies: [String] = ["172.31.250.1/32"],
                         header: String? = "x-forwarded-for") -> JSON {
        ["in_force": .string(inForce), "declared": "auto",
         "trusted_proxies": .array(proxies.map(JSON.string)),
         "client_ip_header": header.map(JSON.string) ?? .null,
         "totp_fallback": .bool(totp),
         "session_idle_days": idle.map(JSON.int) ?? .null, "session_max_days": max.map(JSON.int) ?? .null,
         "jarvis_tier": .string(jarvisTier),
         "public_confirmed": .bool(confirmed),
         "public_confirmed_at": confirmedAt.map(JSON.string) ?? .null,
         "public_confirmed_by": confirmed ? "pranav" : .null,
         "container": ["exposure": .string(inForce), "trusted_proxies": .array(proxies.map(JSON.string)),
                       "client_ip_header": header.map(JSON.string) ?? .null, "public_confirmed": .bool(confirmed),
                       "policy_received": true, "totp_fallback": .bool(totp)],
         "withdrawn": withdrawn]
    }

    static func settingsChangedWithdrawal(now: Date = Date()) -> JSON {
        ["at": .string(iso(-300, from: now)), "reason": "settings_changed",
         "fields": ["trusted_proxies", "client_ip_header"]]
    }

    static func recentAuth(now: Date = Date()) -> [JSON] {
        [
            ["at": .string(iso(-120, from: now)), "event": "session_started", "username": "pranav", "ip": "203.0.113.7",
             "client_id": "claude-code", "session_id": "a1b2c3d4e5f6", "public": true],
            ["at": .string(iso(-150, from: now)), "event": "login_ok", "username": "pranav", "ip": "203.0.113.7",
             "method": "passkey", "via": "passkey", "known_device": true, "public": true],
            ["at": .string(iso(-1_500, from: now)), "event": "login_failed", "username": "admin", "ip": "198.51.100.23",
             "public": true],
            ["at": .string(iso(-1_560, from: now)), "event": "lockout", "ip": "198.51.100.23", "scope": "ip",
             "seconds": 900, "public": true],
            ["at": .string(iso(-7_200, from: now)), "event": "enrolled", "username": "pranav", "ip": "203.0.113.7",
             "public": true],
        ]
    }

    /// The full body on a public address: pending (with the settings-changed
    /// withdrawal and two failing blockers) unless `confirmed`.
    static func settingsJSON(confirmed: Bool = false, withdrawn: Bool = true, failing: Set<String> = ["container", "container_client_ip", "passkey"],
                             totp: Bool = false, passkeys: Int = 0, failures: Int? = 0, now: Date = Date()) -> JSON {
        var status = McpFixtures.full["status"].orderedObjectValue
        status["rp_id"] = .string(host)
        status["passkeys_by_rp_id"] = ["prodhost.tail1234.ts.net": 1, "intellistock-mcp.example.com": .int(passkeys)]
        status["failures_last_hour"] = failures.map(JSON.int) ?? .null
        status["recent_auth"] = .array(recentAuth(now: now))
        status["sessions"] = [["id": "a1b2c3d4e5f6", "username": "pranav", "client_id": "claude-code", "client_name": "Claude Code",
                               "created_at": .string(iso(-120, from: now)), "last_used_at": .string(iso(-60, from: now)),
                               "expires_at": .string(iso(86_400 * 14, from: now))]]
        status["lockouts"] = [["scope": "ip", "username": nil, "address": "198.51.100.23", "until": .string(iso(600, from: now))]]
        var clients = McpFixtures.full["clients"].arrayValue
        let tiers = ["jarvis": "full", "claude-code": "paper", "dcr_7f3a9c": "read"]
        for i in clients.indices {
            var c = clients[i].orderedObjectValue
            c["tier"] = .string(tiers[clients[i]["client_id"].string ?? ""] ?? "read")
            clients[i] = .object(c)
        }
        var presets = McpFixtures.full["client_presets"].arrayValue
        for i in presets.indices where presets[i]["needs_public"].bool {
            var card = presets[i].orderedObjectValue
            card["available"] = true
            card["unavailable_reason"] = nil
            presets[i] = .object(card)
        }
        return McpFixtures.settingsJSON([
            "public_base": .string(base), "public_reach": "public", "rp_id": .string(host),
            "mcp_url": .string(base + "/mcp"),
            "exposure": exposure(confirmed: confirmed, confirmedAt: confirmed ? iso(-86_400, from: now) : nil,
                                 withdrawn: withdrawn && !confirmed ? settingsChangedWithdrawal(now: now) : .null, totp: totp),
            "public_readiness": readiness(failing: confirmed ? [] : failing, confirmed: confirmed),
            "status": .object(status),
            "clients": .array(clients),
            "client_presets": .array(presets),
        ])
    }

    static func settings(confirmed: Bool = false, withdrawn: Bool = true, failing: Set<String> = ["container", "container_client_ip", "passkey"],
                         totp: Bool = false, passkeys: Int = 0, failures: Int? = 0, now: Date = Date()) -> McpSettings {
        McpSettings(json: settingsJSON(confirmed: confirmed, withdrawn: withdrawn, failing: failing, totp: totp,
                                       passkeys: passkeys, failures: failures, now: now))
    }

    /// The private body with the new keys: exposure private, nothing to confirm.
    static var privateSettings: McpSettings {
        McpFixtures.settings([
            "exposure": exposure(inForce: "private", proxies: [], header: nil),
            "public_readiness": privateReadiness,
        ])
    }

    /// `GET /mcp/settings/proxy-guides?public_base=https://intellistock-mcp.example.com`, from the backend.
    static let guidesText = ##"""
{"public_base": "https://intellistock-mcp.example.com", "host": "intellistock-mcp.example.com", "guides": [{"client_ip_header": "x-forwarded-for", "trusted_proxies": ["172.31.250.1/32"], "trusted_proxies_hint": "The Docker gateway your proxy's traffic reaches the MCP server from", "exposure": "auto", "recommended": true, "key": "cloudflare", "name": "Cloudflare Tunnel", "summary": "Cloudflare's edge in front, through a tunnel from this host. Nothing opens on your router", "steps": [{"text": "On the Docker host, sign in to Cloudflare and create the tunnel", "code": "cloudflared tunnel login\ncloudflared tunnel create intellistock-mcp"}, {"text": "Point intellistock-mcp.example.com at the tunnel", "code": "cloudflared tunnel route dns intellistock-mcp intellistock-mcp.example.com"}, {"text": "Save this as /etc/cloudflared/mcp.yml, with the tunnel id the create step printed", "code": "# cloudflared tunnel for the MCP server on a public hostname (docs/runbooks/mcp-public-exposure.md).\n# Runs on the Docker host beside the stack; the origin is the mcp container's loopback port, so\n# nothing is published to the internet but the tunnel itself. Fill in the tunnel id and hostname.\n#\n#   cloudflared tunnel create intellistock-mcp\n#   cloudflared tunnel route dns intellistock-mcp intellistock-mcp.example.com\n#   sudo cloudflared --config /etc/cloudflared/mcp.yml service install\ntunnel: <TUNNEL-UUID>\ncredentials-file: /etc/cloudflared/<TUNNEL-UUID>.json\n\ningress:\n  - hostname: intellistock-mcp.example.com\n    service: http://127.0.0.1:8090\n    originRequest:\n      # The container serves plain http behind the tunnel; TLS ends at Cloudflare.\n      connectTimeout: 10s\n      keepAliveTimeout: 30s\n      # Cloudflare appends the visitor's address to X-Forwarded-For; the MCP server reads it\n      # only from its trusted proxy (the docker gateway, 172.31.250.1, that loopback traffic\n      # arrives from) once the app's MCP settings say client_ip_header=x-forwarded-for. Not\n      # cf-connecting-ip: if tailscale serve also fronts 127.0.0.1:8090, it passes a client's\n      # own Cf-Connecting-Ip through, so anyone on the tailnet or Funnel could name any address.\n      httpHostHeader: intellistock-mcp.example.com\n  # Anything else (another hostname pointed at this tunnel) gets nothing.\n  - service: http_status:404\n"}, {"text": "Run the tunnel as a service", "code": "sudo cloudflared --config /etc/cloudflared/mcp.yml service install"}], "notes": ["In the Cloudflare dashboard, turn on Always Use HTTPS and set the minimum TLS version to 1.2", "Add a WAF rule that blocks every path but /mcp, /token, /authorize, /register, /robots.txt, /login*, /enroll*, /static* and /.well-known/*", "Rate-limit /login*, /enroll*, /token and /authorize to 20 requests a minute per address", "Optional: Cloudflare Access on /login* and /enroll* only, never on /mcp, /token, /authorize, /register or /.well-known/*"]}, {"client_ip_header": "x-forwarded-for", "trusted_proxies": ["172.31.250.1/32"], "trusted_proxies_hint": "The Docker gateway your proxy's traffic reaches the MCP server from", "exposure": "auto", "recommended": false, "key": "caddy", "name": "Caddy", "summary": "Caddy on this host, with an automatic certificate", "steps": [{"text": "Add this site to the Caddyfile on the Docker host", "code": "# Caddy in front of the MCP server on a public hostname (docs/runbooks/mcp-public-exposure.md).\n# Caddy runs on the Docker host and terminates TLS (automatic ACME). Set the app's MCP settings to\n#   trusted_proxies [\"172.31.250.1/32\"], client_ip_header \"x-forwarded-for\"\n# (loopback traffic to the published port reaches the container from the docker gateway).\n# Caddy replaces any X-Forwarded-For a client sends (no trusted_proxies here), so the address\n# the MCP server reads is the one Caddy saw. Rate limiting needs the caddy-ratelimit plugin;\n# without it, rely on the MCP server's own limits and add a WAF or fail2ban in front.\nintellistock-mcp.example.com {\n\tencode zstd gzip\n\n\trequest_body {\n\t\tmax_size 1MB\n\t}\n\n\t# Never served: debug and admin paths do not exist on the MCP server; refuse them at the edge too.\n\t@blocked path /admin* /debug* /metrics* /docs* /openapi*\n\trespond @blocked 404\n\n\treverse_proxy 127.0.0.1:8090 {\n\t\t# Whole bodies before the MCP server sees them, so slow uploads hold Caddy, not the server's slots.\n\t\trequest_buffers 1MB\n\t\theader_up Host {host}\n\t\theader_up X-Forwarded-For {remote_host}\n\t\ttransport http {\n\t\t\tread_timeout 30s\n\t\t\twrite_timeout 60s\n\t\t}\n\t}\n\n\t# Optional, with github.com/mholt/caddy-ratelimit:\n\t# rate_limit {\n\t# \tzone signin {\n\t# \t\tmatch {\n\t# \t\t\tpath /login* /enroll* /token /authorize /register\n\t# \t\t}\n\t# \t\tkey {remote_host}\n\t# \t\tevents 20\n\t# \t\twindow 1m\n\t# \t}\n\t# }\n}\n"}, {"text": "Reload Caddy", "code": "sudo systemctl reload caddy"}], "notes": ["Rate limiting needs the caddy-ratelimit plugin. Without it, the MCP server's own limits apply"]}, {"client_ip_header": "x-real-ip", "trusted_proxies": ["172.31.250.1/32"], "trusted_proxies_hint": "The Docker gateway your proxy's traffic reaches the MCP server from", "exposure": "auto", "recommended": false, "key": "nginx", "name": "nginx", "summary": "nginx on this host, with your own certificate", "steps": [{"text": "Add this to the nginx configuration on the Docker host. The two limit_req_zone lines go in the http block", "code": "# nginx in front of the MCP server on a public hostname (docs/runbooks/mcp-public-exposure.md).\n# Put the two limit_req_zone lines in the http {} block. Set the app's MCP settings to\n#   trusted_proxies [\"172.31.250.1/32\"], client_ip_header \"x-real-ip\"\n# X-Real-IP is set (never appended) from the socket nginx accepted, so a client cannot forge it.\n\nlimit_req_zone $binary_remote_addr zone=mcp_signin:10m rate=20r/m;\nlimit_req_zone $binary_remote_addr zone=mcp_api:10m rate=300r/m;\n\nserver {\n    listen 443 ssl;\n    http2 on;\n    server_name intellistock-mcp.example.com;\n\n    ssl_certificate     /etc/letsencrypt/live/intellistock-mcp.example.com/fullchain.pem;\n    ssl_certificate_key /etc/letsencrypt/live/intellistock-mcp.example.com/privkey.pem;\n    ssl_protocols TLSv1.2 TLSv1.3;\n\n    client_max_body_size 1m;\n    client_body_timeout 10s;\n    client_header_timeout 10s;\n    keepalive_timeout 15s;\n    send_timeout 30s;\n    large_client_header_buffers 4 16k;\n    server_tokens off;\n\n    location ~ ^/(login|enroll|token|authorize|register) {\n        limit_req zone=mcp_signin burst=10 nodelay;\n        limit_req_status 429;\n        include /etc/nginx/mcp_proxy.conf;\n    }\n\n    location / {\n        limit_req zone=mcp_api burst=60 nodelay;\n        limit_req_status 429;\n        include /etc/nginx/mcp_proxy.conf;\n    }\n}\n\n# /etc/nginx/mcp_proxy.conf:\n#   proxy_pass http://127.0.0.1:8090;\n#   proxy_http_version 1.1;\n#   proxy_set_header Host $host;\n#   proxy_set_header X-Real-IP $remote_addr;\n#   proxy_set_header X-Forwarded-For $remote_addr;    # replaced, never appended\n#   proxy_set_header X-Forwarded-Proto https;\n#   proxy_read_timeout 60s;\n#   proxy_buffering off;                               # Streamable HTTP answers stream\n\nserver {\n    listen 80;\n    server_name intellistock-mcp.example.com;\n    return 301 https://$host$request_uri;\n}\n"}, {"text": "Save the proxy settings as /etc/nginx/mcp_proxy.conf", "code": "proxy_pass http://127.0.0.1:8090;\nproxy_http_version 1.1;\nproxy_set_header Host $host;\nproxy_set_header X-Real-IP $remote_addr;\nproxy_set_header X-Forwarded-For $remote_addr;    # replaced, never appended\nproxy_set_header X-Forwarded-Proto https;\nproxy_read_timeout 60s;\nproxy_buffering off;                               # Streamable HTTP answers stream\n"}, {"text": "Check the configuration and reload nginx. The certificate is read from /etc/letsencrypt/live/intellistock-mcp.example.com/", "code": "sudo nginx -t && sudo systemctl reload nginx"}], "notes": ["nginx sets X-Real-IP from the connection it accepted, so a client cannot forge it"]}, {"client_ip_header": "x-forwarded-for", "trusted_proxies": [], "trusted_proxies_hint": "The dokploy-network subnet (the third step prints it)", "exposure": "auto", "recommended": false, "key": "traefik", "name": "Traefik (Dokploy)", "summary": "Dokploy's Traefik routes the host name to the mcp container", "steps": [{"text": "deploy/mcp-public/docker-compose.traefik.yml adds these labels to the mcp container", "code": "# Traefik labels for the MCP server (Dokploy's Traefik), as a compose override:\n#   docker compose -f docker-compose.yml -f deploy/mcp-public/docker-compose.traefik.yml up -d mcp\n# docs/runbooks/mcp-public-exposure.md explains the choices. Prefer cloudflared, Caddy or nginx on\n# the host: joining dokploy-network gives the mcp container a second, dynamic address that\n# scripts/mcp_egress_firewall.sh must also cover (MCP_IP=<that address> ... --apply), and lets every\n# container on dokploy-network reach mcp:8090 directly (and forge X-Forwarded-For from inside the\n# trusted network). Set the app's MCP settings to\n#   trusted_proxies [<dokploy-network subnet>], client_ip_header \"x-forwarded-for\"\n# (docker network inspect dokploy-network -f '{{range .IPAM.Config}}{{.Subnet}}{{end}}').\nservices:\n  mcp:\n    networks:\n      mcp_net:\n        ipv4_address: 172.31.250.10\n      dokploy-network: {}\n    labels:\n      - traefik.enable=true\n      - traefik.docker.network=dokploy-network\n      - traefik.http.services.mcp.loadbalancer.server.port=8090\n      # Everything on the host\n      - traefik.http.routers.mcp.rule=Host(`${MCP_PUBLIC_HOST}`)\n      - traefik.http.routers.mcp.entrypoints=websecure\n      - traefik.http.routers.mcp.tls.certresolver=letsencrypt\n      - traefik.http.routers.mcp.service=mcp\n      - traefik.http.routers.mcp.middlewares=mcp-body,mcp-api-rate\n      # The sign-in paths, tighter\n      - traefik.http.routers.mcp-signin.rule=Host(`${MCP_PUBLIC_HOST}`) && (PathPrefix(`/login`) || PathPrefix(`/enroll`) || Path(`/token`) || Path(`/authorize`) || Path(`/register`))\n      - traefik.http.routers.mcp-signin.priority=100\n      - traefik.http.routers.mcp-signin.entrypoints=websecure\n      - traefik.http.routers.mcp-signin.tls.certresolver=letsencrypt\n      - traefik.http.routers.mcp-signin.service=mcp\n      - traefik.http.routers.mcp-signin.middlewares=mcp-body,mcp-signin-rate\n      - traefik.http.middlewares.mcp-body.buffering.maxRequestBodyBytes=1048576\n      - traefik.http.middlewares.mcp-api-rate.ratelimit.average=300\n      - traefik.http.middlewares.mcp-api-rate.ratelimit.period=1m\n      - traefik.http.middlewares.mcp-api-rate.ratelimit.burst=60\n      - traefik.http.middlewares.mcp-signin-rate.ratelimit.average=20\n      - traefik.http.middlewares.mcp-signin-rate.ratelimit.period=1m\n      - traefik.http.middlewares.mcp-signin-rate.ratelimit.burst=10\n\nnetworks:\n  dokploy-network:\n    external: true\n"}, {"text": "Start the mcp container with it", "code": "MCP_PUBLIC_HOST=intellistock-mcp.example.com docker compose -f docker-compose.yml -f deploy/mcp-public/docker-compose.traefik.yml up -d mcp"}, {"text": "Print the dokploy-network subnet and enter it as the trusted proxy", "code": "docker network inspect dokploy-network -f '{{range .IPAM.Config}}{{.Subnet}}{{end}}'"}], "notes": ["Every container on dokploy-network becomes a trusted proxy. Prefer Cloudflare Tunnel, Caddy or nginx", "Run scripts/mcp_egress_firewall.sh again with MCP_IP set to the container's dokploy-network address"]}, {"client_ip_header": "x-forwarded-for", "trusted_proxies": ["172.31.250.1/32"], "trusted_proxies_hint": "The Docker gateway your proxy's traffic reaches the MCP server from", "exposure": "public", "recommended": false, "key": "tailscale_funnel", "name": "Tailscale Funnel", "summary": "Tailscale puts this machine's .ts.net name on the internet", "steps": [{"text": "Serve the MCP server on this machine's .ts.net name", "code": "tailscale serve --bg --https=443 http://127.0.0.1:8090"}, {"text": "Open it to the internet", "code": "tailscale funnel --bg 443 on"}], "notes": ["Funnel serves only https://<machine>.<tailnet>.ts.net, so that is the public address", "Saving declares the address public: a .ts.net name otherwise reads as private"]}]}
"""##

    static var guidesJSON: JSON { try! JSON(data: Data(guidesText.utf8)) }
    static var guides: McpProxyGuides { McpProxyGuides(json: guidesJSON) }
}
