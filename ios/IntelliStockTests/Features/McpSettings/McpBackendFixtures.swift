import Foundation
@testable import IntelliStock

// GET /mcp/settings bodies exactly as the backend produced them (2026-12-02),
// for the decoding tests of the platform-neutral contract: MCP on with a
// private (tailnet) address, MCP off, and a public address.

nonisolated enum McpBackendFixtures {
    static var on: McpSettings { McpSettings(json: try! JSON(data: Data(onText.utf8))) }
    static var off: McpSettings { McpSettings(json: try! JSON(data: Data(offText.utf8))) }
    static var publicAddress: McpSettings { McpSettings(json: try! JSON(data: Data(publicText.utf8))) }

    static let onText = #"""
{
  "enabled": true,
  "public_base": "https://prodhost.tail1234.ts.net:8443",
  "public_reach": "private",
  "rp_id": "prodhost.tail1234.ts.net",
  "jarvis_client_id": "jarvis",
  "jarvis_callback_port": 8765,
  "jarvis_redirect_uri": "http://127.0.0.1:8765/callback",
  "registry_migrated": true,
  "extra_allowed_hosts": [],
  "chatbot_approval_ttl_min": null,
  "dcr_enabled": true,
  "mcp_url": "https://prodhost.tail1234.ts.net:8443/mcp",
  "clients": [
    {
      "client_id": "jarvis",
      "name": "Jarvis",
      "redirect_uris": [
        "http://127.0.0.1:8765/callback"
      ],
      "enabled": true,
      "status": "approved",
      "origin": "migrated",
      "builtin": false,
      "loopback_any_port": true,
      "created_at": "2026-12-02T23:18:52.066485Z",
      "created_by": null,
      "approved_at": "2026-12-02T23:18:52.066485Z",
      "approved_by": null,
      "last_used_at": "2025-12-03T22:13:20.000000Z",
      "active_sessions": 1,
      "add_command": null,
      "preset": "jarvis",
      "logo": "jarvis",
      "monogram": "J",
      "setup_steps": [
        {
          "text": "In Jarvis, open Integrations \u203a MCP servers \u203a Add server. Name it intellistock and enter the address:",
          "code": "https://prodhost.tail1234.ts.net:8443/mcp"
        },
        {
          "text": "Set Access to Sign in. Under Advanced, enter the client ID:",
          "code": "jarvis"
        },
        {
          "text": "Set the callback port to 8765 (any free port works), save, then open the server and tap Sign in.",
          "code": null
        }
      ]
    },
    {
      "client_id": "claude-code",
      "name": "Claude Code",
      "redirect_uris": [
        "http://localhost:8766/callback"
      ],
      "enabled": true,
      "status": "approved",
      "origin": "operator",
      "builtin": false,
      "loopback_any_port": true,
      "created_at": "2026-12-02T23:18:52.235916Z",
      "created_by": "pwuser",
      "approved_at": "2026-12-02T23:18:52.235916Z",
      "approved_by": "pwuser",
      "last_used_at": "2025-12-03T08:20:00.000000Z",
      "active_sessions": 1,
      "add_command": "claude mcp add --transport http --client-id claude-code --callback-port 8766 intellistock https://prodhost.tail1234.ts.net:8443/mcp",
      "preset": "claude-code",
      "logo": "claudecode",
      "monogram": "CC",
      "setup_steps": [
        {
          "text": "In a terminal, add the server:",
          "code": "claude mcp add --transport http --client-id claude-code --callback-port 8766 intellistock https://prodhost.tail1234.ts.net:8443/mcp"
        },
        {
          "text": "Sign in: run /mcp in Claude Code and choose intellistock, or run:",
          "code": "claude mcp login intellistock"
        }
      ]
    },
    {
      "client_id": "0b6f1f9e-3c1a-4a55-9d1e-6d4f1f3f2a10",
      "name": "Raycast",
      "redirect_uris": [
        "http://127.0.0.1:6274/callback"
      ],
      "enabled": false,
      "status": "pending",
      "origin": "dcr",
      "builtin": false,
      "loopback_any_port": true,
      "created_at": "2025-12-03T22:13:20.000000Z",
      "created_by": null,
      "approved_at": null,
      "approved_by": null,
      "last_used_at": null,
      "active_sessions": 0,
      "add_command": null,
      "preset": null,
      "logo": null,
      "monogram": "R",
      "setup_steps": []
    }
  ],
  "client_presets": [
    {
      "key": "claude-code",
      "name": "Claude Code",
      "summary": "Anthropic's coding agent in your terminal",
      "client_id": "claude-code",
      "redirect_uris": [
        "http://localhost/callback",
        "http://127.0.0.1/callback"
      ],
      "registration": "client_id",
      "registerable": true,
      "loopback": true,
      "needs_dcr": false,
      "needs_public": false,
      "docs_url": "https://code.claude.com/docs/en/mcp",
      "logo": "claudecode",
      "monogram": "CC",
      "connected": true,
      "connected_client_id": "claude-code",
      "available": true,
      "unavailable_reason": null,
      "steps": [
        {
          "text": "In a terminal, add the server:",
          "code": "claude mcp add --transport http --client-id claude-code --callback-port 8766 intellistock https://prodhost.tail1234.ts.net:8443/mcp"
        },
        {
          "text": "Sign in: run /mcp in Claude Code and choose intellistock, or run:",
          "code": "claude mcp login intellistock"
        }
      ]
    },
    {
      "key": "codex",
      "name": "Codex CLI",
      "summary": "OpenAI's coding agent in your terminal",
      "client_id": "codex",
      "redirect_uris": [
        "http://127.0.0.1/callback"
      ],
      "registration": "client_id",
      "registerable": true,
      "loopback": true,
      "needs_dcr": false,
      "needs_public": false,
      "docs_url": "https://learn.chatgpt.com/docs/extend/mcp?surface=cli",
      "logo": "codex",
      "monogram": "Cx",
      "connected": false,
      "connected_client_id": null,
      "available": true,
      "unavailable_reason": null,
      "steps": [
        {
          "text": "In a terminal, add the server:",
          "code": "codex mcp add intellistock --url https://prodhost.tail1234.ts.net:8443/mcp --oauth-client-id codex"
        },
        {
          "text": "Or add it to ~/.codex/config.toml:",
          "code": "[mcp_servers.intellistock]\nurl = \"https://prodhost.tail1234.ts.net:8443/mcp\"\nscopes = [\"mcp\"]\noauth_resource = \"https://prodhost.tail1234.ts.net:8443/mcp\"\n\n[mcp_servers.intellistock.oauth]\nclient_id = \"codex\""
        },
        {
          "text": "Codex prints the callback address it signs in with (http://127.0.0.1:<port>/callback/\u2026). Add it to this app's redirect URIs under Connected apps; the port doesn't matter.",
          "code": null
        },
        {
          "text": "Sign in:",
          "code": "codex mcp login intellistock"
        }
      ]
    },
    {
      "key": "claude-ai",
      "name": "Claude Desktop & claude.ai",
      "summary": "Custom connector in the Claude apps",
      "client_id": "claude-ai",
      "redirect_uris": [
        "https://claude.ai/api/mcp/auth_callback"
      ],
      "registration": "client_id",
      "registerable": true,
      "loopback": false,
      "needs_dcr": false,
      "needs_public": true,
      "docs_url": "https://support.claude.com/en/articles/11175166-getting-started-with-custom-connectors-using-remote-mcp",
      "logo": "claude",
      "monogram": "Cl",
      "connected": false,
      "connected_client_id": null,
      "available": false,
      "unavailable_reason": "Needs a public address. This app connects from the cloud, which can't reach a private address like this one.",
      "steps": [
        {
          "text": "In Claude, open Customize \u203a Connectors, then + Add \u203a Add custom connector, and enter:",
          "code": "https://prodhost.tail1234.ts.net:8443/mcp"
        },
        {
          "text": "Under OAuth client, choose Use your own OAuth client and enter the client ID:",
          "code": "claude-ai"
        },
        {
          "text": "Choose Connect and sign in.",
          "code": null
        }
      ]
    },
    {
      "key": "chatgpt",
      "name": "ChatGPT",
      "summary": "Custom MCP server in ChatGPT",
      "client_id": "chatgpt",
      "redirect_uris": [
        "https://chatgpt.com/connector_platform_oauth_redirect"
      ],
      "registration": "client_id",
      "registerable": true,
      "loopback": false,
      "needs_dcr": false,
      "needs_public": true,
      "docs_url": "https://developers.openai.com/api/docs/guides/custom-mcp-server",
      "logo": "openai",
      "monogram": "GP",
      "connected": false,
      "connected_client_id": null,
      "available": false,
      "unavailable_reason": "Needs a public address. This app connects from the cloud, which can't reach a private address like this one.",
      "steps": [
        {
          "text": "In ChatGPT, open Plugins, then + \u203a Add custom MCP server, and enter:",
          "code": "https://prodhost.tail1234.ts.net:8443/mcp"
        },
        {
          "text": "Choose OAuth with static credentials and enter the client ID:",
          "code": "chatgpt"
        },
        {
          "text": "ChatGPT shows the callback URL it signs in with. Add it to this app's redirect URIs under Connected apps if it isn't there.",
          "code": null
        },
        {
          "text": "ChatGPT asks you to sign in the first time it uses a tool.",
          "code": null
        }
      ]
    },
    {
      "key": "cursor",
      "name": "Cursor",
      "summary": "AI code editor",
      "client_id": "cursor",
      "redirect_uris": [
        "http://localhost/callback"
      ],
      "registration": "client_id",
      "registerable": true,
      "loopback": true,
      "needs_dcr": false,
      "needs_public": false,
      "docs_url": "https://cursor.com/docs/context/mcp",
      "logo": "cursor",
      "monogram": "Cu",
      "connected": false,
      "connected_client_id": null,
      "available": true,
      "unavailable_reason": null,
      "steps": [
        {
          "text": "Add the server to ~/.cursor/mcp.json:",
          "code": "{\"mcpServers\": {\"intellistock\": {\"url\": \"https://prodhost.tail1234.ts.net:8443/mcp\", \"auth\": {\"CLIENT_ID\": \"cursor\", \"scopes\": [\"mcp\"]}}}}"
        },
        {
          "text": "In Cursor's MCP settings, sign in to intellistock.",
          "code": null
        }
      ]
    },
    {
      "key": "vscode",
      "name": "VS Code",
      "summary": "GitHub Copilot in VS Code",
      "client_id": "vscode",
      "redirect_uris": [
        "http://127.0.0.1/",
        "https://vscode.dev/redirect"
      ],
      "registration": "client_id",
      "registerable": true,
      "loopback": true,
      "needs_dcr": false,
      "needs_public": false,
      "docs_url": "https://code.visualstudio.com/docs/agents/reference/mcp-configuration",
      "logo": "visualstudiocode",
      "monogram": "VS",
      "connected": false,
      "connected_client_id": null,
      "available": true,
      "unavailable_reason": null,
      "steps": [
        {
          "text": "Add the server to .mcp.json in your workspace (or ~/.copilot/mcp-config.json):",
          "code": "{\"mcpServers\": {\"intellistock\": {\"type\": \"http\", \"url\": \"https://prodhost.tail1234.ts.net:8443/mcp\", \"oauthClientId\": \"vscode\", \"tools\": [\"*\"]}}}"
        },
        {
          "text": "VS Code opens your browser to sign in the first time it connects, or choose Authenticate on the server.",
          "code": null
        }
      ]
    },
    {
      "key": "gemini-cli",
      "name": "Gemini CLI",
      "summary": "Google's agent in your terminal",
      "client_id": "gemini-cli",
      "redirect_uris": [
        "http://localhost/oauth/callback"
      ],
      "registration": "client_id",
      "registerable": true,
      "loopback": true,
      "needs_dcr": false,
      "needs_public": false,
      "docs_url": "https://geminicli.com/docs/tools/mcp-server/",
      "logo": "googlegemini",
      "monogram": "Ge",
      "connected": false,
      "connected_client_id": null,
      "available": true,
      "unavailable_reason": null,
      "steps": [
        {
          "text": "Add the server to ~/.gemini/settings.json:",
          "code": "{\"mcpServers\": {\"intellistock\": {\"httpUrl\": \"https://prodhost.tail1234.ts.net:8443/mcp\", \"oauth\": {\"enabled\": true, \"clientId\": \"gemini-cli\", \"scopes\": [\"mcp\"], \"allowPrivateNetwork\": true}}}}"
        },
        {
          "text": "In Gemini CLI, sign in:",
          "code": "/mcp auth intellistock"
        }
      ]
    },
    {
      "key": "jarvis",
      "name": "Jarvis",
      "summary": "Your Jarvis assistant",
      "client_id": "jarvis",
      "redirect_uris": [
        "http://127.0.0.1/callback"
      ],
      "registration": "client_id",
      "registerable": true,
      "loopback": true,
      "needs_dcr": false,
      "needs_public": false,
      "docs_url": null,
      "logo": "jarvis",
      "monogram": "J",
      "connected": true,
      "connected_client_id": "jarvis",
      "available": true,
      "unavailable_reason": null,
      "steps": [
        {
          "text": "In Jarvis, open Integrations \u203a MCP servers \u203a Add server. Name it intellistock and enter the address:",
          "code": "https://prodhost.tail1234.ts.net:8443/mcp"
        },
        {
          "text": "Set Access to Sign in. Under Advanced, enter the client ID:",
          "code": "jarvis"
        },
        {
          "text": "Set the callback port to 8765 (any free port works), save, then open the server and tap Sign in.",
          "code": null
        }
      ]
    },
    {
      "key": "other",
      "name": "Other app",
      "summary": "Any MCP client",
      "client_id": "",
      "redirect_uris": [],
      "registration": "manual",
      "registerable": false,
      "loopback": false,
      "needs_dcr": false,
      "needs_public": false,
      "docs_url": "https://modelcontextprotocol.io/specification/2026-07-28/basic/authorization/client-registration",
      "logo": "modelcontextprotocol",
      "monogram": "+",
      "connected": false,
      "connected_client_id": null,
      "available": true,
      "unavailable_reason": null,
      "steps": [
        {
          "text": "Point the app at this server:",
          "code": "https://prodhost.tail1234.ts.net:8443/mcp"
        },
        {
          "text": "If the app asks for a client ID, add it here with Add app and the redirect URL the app shows, then enter the same client ID in the app.",
          "code": null
        },
        {
          "text": "If the app registers itself, turn on Let apps register themselves; it can't sign in until you approve it.",
          "code": null
        }
      ]
    }
  ],
  "sources": {
    "enabled": "app",
    "public_base": "app",
    "jarvis_client_id": "default",
    "jarvis_callback_port": "env",
    "extra_allowed_hosts": "default",
    "chatbot_approval_ttl_min": "default",
    "dcr_enabled": "app"
  },
  "secrets": {
    "service_token": "env",
    "totp_enc_key": "generated"
  },
  "status": {
    "listener_running": false,
    "mcp_reachable": true,
    "last_report_at": "2026-12-02T23:18:52.567591Z",
    "settings_applied": true,
    "kill_switch": false,
    "enrolled_users": 1,
    "active_sessions": 2,
    "sessions": [
      {
        "id": "a1b2c3d4e5f6",
        "username": "pranav",
        "client_id": "jarvis",
        "created_at": "2025-12-02T18:26:40.000000Z",
        "last_used_at": "2025-12-03T22:13:20.000000Z",
        "expires_at": "2026-01-01T20:40:00.000000Z",
        "client_name": "Jarvis"
      },
      {
        "id": "b1b2c3d4e5f6",
        "username": "pranav",
        "client_id": "claude-code",
        "created_at": "2025-12-02T18:26:40.000000Z",
        "last_used_at": "2025-12-03T22:13:20.000000Z",
        "expires_at": "2026-01-01T20:40:00.000000Z",
        "client_name": "Claude Code"
      }
    ],
    "lockouts": [],
    "schema_hash": "56b99310f59066f160695cdfb8f66486e6a12bc53c12149b2e133fd8478fe1a6",
    "mcp_schema_hash": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    "configured": true,
    "problems": []
  },
  "commands": [],
  "updated_at": "2026-12-02T23:18:52.564505Z",
  "updated_by": "pwuser"
}
"""#

    static let offText = #"""
{
  "enabled": false,
  "public_base": null,
  "public_reach": null,
  "rp_id": null,
  "jarvis_client_id": "jarvis",
  "jarvis_callback_port": 8765,
  "jarvis_redirect_uri": "http://127.0.0.1:8765/callback",
  "registry_migrated": true,
  "extra_allowed_hosts": [],
  "chatbot_approval_ttl_min": null,
  "dcr_enabled": false,
  "mcp_url": null,
  "clients": [
    {
      "client_id": "jarvis",
      "name": "Jarvis",
      "redirect_uris": [
        "http://127.0.0.1:8765/callback"
      ],
      "enabled": true,
      "status": "approved",
      "origin": "migrated",
      "builtin": false,
      "loopback_any_port": true,
      "created_at": "2026-12-02T23:18:52.066485Z",
      "created_by": null,
      "approved_at": "2026-12-02T23:18:52.066485Z",
      "approved_by": null,
      "last_used_at": null,
      "active_sessions": 0,
      "add_command": null,
      "preset": "jarvis",
      "logo": "jarvis",
      "monogram": "J",
      "setup_steps": [
        {
          "text": "In Jarvis, open Integrations \u203a MCP servers \u203a Add server. Name it intellistock and enter the address:",
          "code": "<this server's MCP address>"
        },
        {
          "text": "Set Access to Sign in. Under Advanced, enter the client ID:",
          "code": "jarvis"
        },
        {
          "text": "Set the callback port to 8765 (any free port works), save, then open the server and tap Sign in.",
          "code": null
        }
      ]
    }
  ],
  "client_presets": [
    {
      "key": "claude-code",
      "name": "Claude Code",
      "summary": "Anthropic's coding agent in your terminal",
      "client_id": "claude-code",
      "redirect_uris": [
        "http://localhost/callback",
        "http://127.0.0.1/callback"
      ],
      "registration": "client_id",
      "registerable": true,
      "loopback": true,
      "needs_dcr": false,
      "needs_public": false,
      "docs_url": "https://code.claude.com/docs/en/mcp",
      "logo": "claudecode",
      "monogram": "CC",
      "connected": false,
      "connected_client_id": null,
      "available": false,
      "unavailable_reason": "Set this server's public address first (Advanced).",
      "steps": [
        {
          "text": "In a terminal, add the server:",
          "code": "claude mcp add --transport http --client-id claude-code intellistock <this server's MCP address>"
        },
        {
          "text": "Sign in: run /mcp in Claude Code and choose intellistock, or run:",
          "code": "claude mcp login intellistock"
        }
      ]
    },
    {
      "key": "codex",
      "name": "Codex CLI",
      "summary": "OpenAI's coding agent in your terminal",
      "client_id": "codex",
      "redirect_uris": [
        "http://127.0.0.1/callback"
      ],
      "registration": "client_id",
      "registerable": true,
      "loopback": true,
      "needs_dcr": false,
      "needs_public": false,
      "docs_url": "https://learn.chatgpt.com/docs/extend/mcp?surface=cli",
      "logo": "codex",
      "monogram": "Cx",
      "connected": false,
      "connected_client_id": null,
      "available": false,
      "unavailable_reason": "Set this server's public address first (Advanced).",
      "steps": [
        {
          "text": "In a terminal, add the server:",
          "code": "codex mcp add intellistock --url <this server's MCP address> --oauth-client-id codex"
        },
        {
          "text": "Or add it to ~/.codex/config.toml:",
          "code": "[mcp_servers.intellistock]\nurl = \"<this server's MCP address>\"\nscopes = [\"mcp\"]\noauth_resource = \"<this server's MCP address>\"\n\n[mcp_servers.intellistock.oauth]\nclient_id = \"codex\""
        },
        {
          "text": "Codex prints the callback address it signs in with (http://127.0.0.1:<port>/callback/\u2026). Add it to this app's redirect URIs under Connected apps; the port doesn't matter.",
          "code": null
        },
        {
          "text": "Sign in:",
          "code": "codex mcp login intellistock"
        }
      ]
    },
    {
      "key": "claude-ai",
      "name": "Claude Desktop & claude.ai",
      "summary": "Custom connector in the Claude apps",
      "client_id": "claude-ai",
      "redirect_uris": [
        "https://claude.ai/api/mcp/auth_callback"
      ],
      "registration": "client_id",
      "registerable": true,
      "loopback": false,
      "needs_dcr": false,
      "needs_public": true,
      "docs_url": "https://support.claude.com/en/articles/11175166-getting-started-with-custom-connectors-using-remote-mcp",
      "logo": "claude",
      "monogram": "Cl",
      "connected": false,
      "connected_client_id": null,
      "available": false,
      "unavailable_reason": "Set this server's public address first (Advanced).",
      "steps": [
        {
          "text": "In Claude, open Customize \u203a Connectors, then + Add \u203a Add custom connector, and enter:",
          "code": "<this server's MCP address>"
        },
        {
          "text": "Under OAuth client, choose Use your own OAuth client and enter the client ID:",
          "code": "claude-ai"
        },
        {
          "text": "Choose Connect and sign in.",
          "code": null
        }
      ]
    },
    {
      "key": "chatgpt",
      "name": "ChatGPT",
      "summary": "Custom MCP server in ChatGPT",
      "client_id": "chatgpt",
      "redirect_uris": [
        "https://chatgpt.com/connector_platform_oauth_redirect"
      ],
      "registration": "client_id",
      "registerable": true,
      "loopback": false,
      "needs_dcr": false,
      "needs_public": true,
      "docs_url": "https://developers.openai.com/api/docs/guides/custom-mcp-server",
      "logo": "openai",
      "monogram": "GP",
      "connected": false,
      "connected_client_id": null,
      "available": false,
      "unavailable_reason": "Set this server's public address first (Advanced).",
      "steps": [
        {
          "text": "In ChatGPT, open Plugins, then + \u203a Add custom MCP server, and enter:",
          "code": "<this server's MCP address>"
        },
        {
          "text": "Choose OAuth with static credentials and enter the client ID:",
          "code": "chatgpt"
        },
        {
          "text": "ChatGPT shows the callback URL it signs in with. Add it to this app's redirect URIs under Connected apps if it isn't there.",
          "code": null
        },
        {
          "text": "ChatGPT asks you to sign in the first time it uses a tool.",
          "code": null
        }
      ]
    },
    {
      "key": "cursor",
      "name": "Cursor",
      "summary": "AI code editor",
      "client_id": "cursor",
      "redirect_uris": [
        "http://localhost/callback"
      ],
      "registration": "client_id",
      "registerable": true,
      "loopback": true,
      "needs_dcr": false,
      "needs_public": false,
      "docs_url": "https://cursor.com/docs/context/mcp",
      "logo": "cursor",
      "monogram": "Cu",
      "connected": false,
      "connected_client_id": null,
      "available": false,
      "unavailable_reason": "Set this server's public address first (Advanced).",
      "steps": [
        {
          "text": "Add the server to ~/.cursor/mcp.json:",
          "code": "{\"mcpServers\": {\"intellistock\": {\"url\": \"<this server's MCP address>\", \"auth\": {\"CLIENT_ID\": \"cursor\", \"scopes\": [\"mcp\"]}}}}"
        },
        {
          "text": "In Cursor's MCP settings, sign in to intellistock.",
          "code": null
        }
      ]
    },
    {
      "key": "vscode",
      "name": "VS Code",
      "summary": "GitHub Copilot in VS Code",
      "client_id": "vscode",
      "redirect_uris": [
        "http://127.0.0.1/",
        "https://vscode.dev/redirect"
      ],
      "registration": "client_id",
      "registerable": true,
      "loopback": true,
      "needs_dcr": false,
      "needs_public": false,
      "docs_url": "https://code.visualstudio.com/docs/agents/reference/mcp-configuration",
      "logo": "visualstudiocode",
      "monogram": "VS",
      "connected": false,
      "connected_client_id": null,
      "available": false,
      "unavailable_reason": "Set this server's public address first (Advanced).",
      "steps": [
        {
          "text": "Add the server to .mcp.json in your workspace (or ~/.copilot/mcp-config.json):",
          "code": "{\"mcpServers\": {\"intellistock\": {\"type\": \"http\", \"url\": \"<this server's MCP address>\", \"oauthClientId\": \"vscode\", \"tools\": [\"*\"]}}}"
        },
        {
          "text": "VS Code opens your browser to sign in the first time it connects, or choose Authenticate on the server.",
          "code": null
        }
      ]
    },
    {
      "key": "gemini-cli",
      "name": "Gemini CLI",
      "summary": "Google's agent in your terminal",
      "client_id": "gemini-cli",
      "redirect_uris": [
        "http://localhost/oauth/callback"
      ],
      "registration": "client_id",
      "registerable": true,
      "loopback": true,
      "needs_dcr": false,
      "needs_public": false,
      "docs_url": "https://geminicli.com/docs/tools/mcp-server/",
      "logo": "googlegemini",
      "monogram": "Ge",
      "connected": false,
      "connected_client_id": null,
      "available": false,
      "unavailable_reason": "Set this server's public address first (Advanced).",
      "steps": [
        {
          "text": "Add the server to ~/.gemini/settings.json:",
          "code": "{\"mcpServers\": {\"intellistock\": {\"httpUrl\": \"<this server's MCP address>\", \"oauth\": {\"enabled\": true, \"clientId\": \"gemini-cli\", \"scopes\": [\"mcp\"]}}}}"
        },
        {
          "text": "In Gemini CLI, sign in:",
          "code": "/mcp auth intellistock"
        }
      ]
    },
    {
      "key": "jarvis",
      "name": "Jarvis",
      "summary": "Your Jarvis assistant",
      "client_id": "jarvis",
      "redirect_uris": [
        "http://127.0.0.1/callback"
      ],
      "registration": "client_id",
      "registerable": true,
      "loopback": true,
      "needs_dcr": false,
      "needs_public": false,
      "docs_url": null,
      "logo": "jarvis",
      "monogram": "J",
      "connected": true,
      "connected_client_id": "jarvis",
      "available": false,
      "unavailable_reason": "Set this server's public address first (Advanced).",
      "steps": [
        {
          "text": "In Jarvis, open Integrations \u203a MCP servers \u203a Add server. Name it intellistock and enter the address:",
          "code": "<this server's MCP address>"
        },
        {
          "text": "Set Access to Sign in. Under Advanced, enter the client ID:",
          "code": "jarvis"
        },
        {
          "text": "Set the callback port to 8765 (any free port works), save, then open the server and tap Sign in.",
          "code": null
        }
      ]
    },
    {
      "key": "other",
      "name": "Other app",
      "summary": "Any MCP client",
      "client_id": "",
      "redirect_uris": [],
      "registration": "manual",
      "registerable": false,
      "loopback": false,
      "needs_dcr": false,
      "needs_public": false,
      "docs_url": "https://modelcontextprotocol.io/specification/2026-07-28/basic/authorization/client-registration",
      "logo": "modelcontextprotocol",
      "monogram": "+",
      "connected": false,
      "connected_client_id": null,
      "available": false,
      "unavailable_reason": "Set this server's public address first (Advanced).",
      "steps": [
        {
          "text": "Point the app at this server:",
          "code": "<this server's MCP address>"
        },
        {
          "text": "If the app asks for a client ID, add it here with Add app and the redirect URL the app shows, then enter the same client ID in the app.",
          "code": null
        },
        {
          "text": "If the app registers itself, turn on Let apps register themselves; it can't sign in until you approve it.",
          "code": null
        }
      ]
    }
  ],
  "sources": {
    "enabled": "default",
    "public_base": "default",
    "jarvis_client_id": "default",
    "jarvis_callback_port": "env",
    "extra_allowed_hosts": "default",
    "chatbot_approval_ttl_min": "default",
    "dcr_enabled": "default"
  },
  "secrets": {
    "service_token": "env",
    "totp_enc_key": "missing"
  },
  "status": {
    "listener_running": false,
    "mcp_reachable": false,
    "last_report_at": null,
    "settings_applied": null,
    "kill_switch": null,
    "enrolled_users": null,
    "active_sessions": null,
    "sessions": [],
    "lockouts": [],
    "schema_hash": "56b99310f59066f160695cdfb8f66486e6a12bc53c12149b2e133fd8478fe1a6",
    "mcp_schema_hash": null,
    "configured": null,
    "problems": []
  },
  "commands": [],
  "updated_at": null,
  "updated_by": null
}
"""#

    static let publicText = #"""
{
  "enabled": true,
  "public_base": "https://mcp.example.com",
  "public_reach": "public",
  "rp_id": "mcp.example.com",
  "jarvis_client_id": "jarvis",
  "jarvis_callback_port": 8765,
  "jarvis_redirect_uri": "http://127.0.0.1:8765/callback",
  "registry_migrated": true,
  "extra_allowed_hosts": [],
  "chatbot_approval_ttl_min": null,
  "dcr_enabled": true,
  "mcp_url": "https://mcp.example.com/mcp",
  "clients": [
    {
      "client_id": "jarvis",
      "name": "Jarvis",
      "redirect_uris": [
        "http://127.0.0.1:8765/callback"
      ],
      "enabled": true,
      "status": "approved",
      "origin": "migrated",
      "builtin": false,
      "loopback_any_port": true,
      "created_at": "2026-12-02T23:18:52.066485Z",
      "created_by": null,
      "approved_at": "2026-12-02T23:18:52.066485Z",
      "approved_by": null,
      "last_used_at": "2025-12-03T22:13:20.000000Z",
      "active_sessions": 1,
      "add_command": null,
      "preset": "jarvis",
      "logo": "jarvis",
      "monogram": "J",
      "setup_steps": [
        {
          "text": "In Jarvis, open Integrations \u203a MCP servers \u203a Add server. Name it intellistock and enter the address:",
          "code": "https://mcp.example.com/mcp"
        },
        {
          "text": "Set Access to Sign in. Under Advanced, enter the client ID:",
          "code": "jarvis"
        },
        {
          "text": "Set the callback port to 8765 (any free port works), save, then open the server and tap Sign in.",
          "code": null
        }
      ]
    },
    {
      "client_id": "claude-code",
      "name": "Claude Code",
      "redirect_uris": [
        "http://localhost:8766/callback"
      ],
      "enabled": true,
      "status": "approved",
      "origin": "operator",
      "builtin": false,
      "loopback_any_port": true,
      "created_at": "2026-12-02T23:18:52.235916Z",
      "created_by": "pwuser",
      "approved_at": "2026-12-02T23:18:52.235916Z",
      "approved_by": "pwuser",
      "last_used_at": "2025-12-03T08:20:00.000000Z",
      "active_sessions": 1,
      "add_command": "claude mcp add --transport http --client-id claude-code --callback-port 8766 intellistock https://mcp.example.com/mcp",
      "preset": "claude-code",
      "logo": "claudecode",
      "monogram": "CC",
      "setup_steps": [
        {
          "text": "In a terminal, add the server:",
          "code": "claude mcp add --transport http --client-id claude-code --callback-port 8766 intellistock https://mcp.example.com/mcp"
        },
        {
          "text": "Sign in: run /mcp in Claude Code and choose intellistock, or run:",
          "code": "claude mcp login intellistock"
        }
      ]
    },
    {
      "client_id": "0b6f1f9e-3c1a-4a55-9d1e-6d4f1f3f2a10",
      "name": "Raycast",
      "redirect_uris": [
        "http://127.0.0.1:6274/callback"
      ],
      "enabled": false,
      "status": "pending",
      "origin": "dcr",
      "builtin": false,
      "loopback_any_port": true,
      "created_at": "2025-12-03T22:13:20.000000Z",
      "created_by": null,
      "approved_at": null,
      "approved_by": null,
      "last_used_at": null,
      "active_sessions": 0,
      "add_command": null,
      "preset": null,
      "logo": null,
      "monogram": "R",
      "setup_steps": []
    }
  ],
  "client_presets": [
    {
      "key": "claude-code",
      "name": "Claude Code",
      "summary": "Anthropic's coding agent in your terminal",
      "client_id": "claude-code",
      "redirect_uris": [
        "http://localhost/callback",
        "http://127.0.0.1/callback"
      ],
      "registration": "client_id",
      "registerable": true,
      "loopback": true,
      "needs_dcr": false,
      "needs_public": false,
      "docs_url": "https://code.claude.com/docs/en/mcp",
      "logo": "claudecode",
      "monogram": "CC",
      "connected": true,
      "connected_client_id": "claude-code",
      "available": true,
      "unavailable_reason": null,
      "steps": [
        {
          "text": "In a terminal, add the server:",
          "code": "claude mcp add --transport http --client-id claude-code --callback-port 8766 intellistock https://mcp.example.com/mcp"
        },
        {
          "text": "Sign in: run /mcp in Claude Code and choose intellistock, or run:",
          "code": "claude mcp login intellistock"
        }
      ]
    },
    {
      "key": "codex",
      "name": "Codex CLI",
      "summary": "OpenAI's coding agent in your terminal",
      "client_id": "codex",
      "redirect_uris": [
        "http://127.0.0.1/callback"
      ],
      "registration": "client_id",
      "registerable": true,
      "loopback": true,
      "needs_dcr": false,
      "needs_public": false,
      "docs_url": "https://learn.chatgpt.com/docs/extend/mcp?surface=cli",
      "logo": "codex",
      "monogram": "Cx",
      "connected": false,
      "connected_client_id": null,
      "available": true,
      "unavailable_reason": null,
      "steps": [
        {
          "text": "In a terminal, add the server:",
          "code": "codex mcp add intellistock --url https://mcp.example.com/mcp --oauth-client-id codex"
        },
        {
          "text": "Or add it to ~/.codex/config.toml:",
          "code": "[mcp_servers.intellistock]\nurl = \"https://mcp.example.com/mcp\"\nscopes = [\"mcp\"]\noauth_resource = \"https://mcp.example.com/mcp\"\n\n[mcp_servers.intellistock.oauth]\nclient_id = \"codex\""
        },
        {
          "text": "Codex prints the callback address it signs in with (http://127.0.0.1:<port>/callback/\u2026). Add it to this app's redirect URIs under Connected apps; the port doesn't matter.",
          "code": null
        },
        {
          "text": "Sign in:",
          "code": "codex mcp login intellistock"
        }
      ]
    },
    {
      "key": "claude-ai",
      "name": "Claude Desktop & claude.ai",
      "summary": "Custom connector in the Claude apps",
      "client_id": "claude-ai",
      "redirect_uris": [
        "https://claude.ai/api/mcp/auth_callback"
      ],
      "registration": "client_id",
      "registerable": true,
      "loopback": false,
      "needs_dcr": false,
      "needs_public": true,
      "docs_url": "https://support.claude.com/en/articles/11175166-getting-started-with-custom-connectors-using-remote-mcp",
      "logo": "claude",
      "monogram": "Cl",
      "connected": false,
      "connected_client_id": null,
      "available": true,
      "unavailable_reason": null,
      "steps": [
        {
          "text": "In Claude, open Customize \u203a Connectors, then + Add \u203a Add custom connector, and enter:",
          "code": "https://mcp.example.com/mcp"
        },
        {
          "text": "Under OAuth client, choose Use your own OAuth client and enter the client ID:",
          "code": "claude-ai"
        },
        {
          "text": "Choose Connect and sign in.",
          "code": null
        }
      ]
    },
    {
      "key": "chatgpt",
      "name": "ChatGPT",
      "summary": "Custom MCP server in ChatGPT",
      "client_id": "chatgpt",
      "redirect_uris": [
        "https://chatgpt.com/connector_platform_oauth_redirect"
      ],
      "registration": "client_id",
      "registerable": true,
      "loopback": false,
      "needs_dcr": false,
      "needs_public": true,
      "docs_url": "https://developers.openai.com/api/docs/guides/custom-mcp-server",
      "logo": "openai",
      "monogram": "GP",
      "connected": false,
      "connected_client_id": null,
      "available": true,
      "unavailable_reason": null,
      "steps": [
        {
          "text": "In ChatGPT, open Plugins, then + \u203a Add custom MCP server, and enter:",
          "code": "https://mcp.example.com/mcp"
        },
        {
          "text": "Choose OAuth with static credentials and enter the client ID:",
          "code": "chatgpt"
        },
        {
          "text": "ChatGPT shows the callback URL it signs in with. Add it to this app's redirect URIs under Connected apps if it isn't there.",
          "code": null
        },
        {
          "text": "ChatGPT asks you to sign in the first time it uses a tool.",
          "code": null
        }
      ]
    },
    {
      "key": "cursor",
      "name": "Cursor",
      "summary": "AI code editor",
      "client_id": "cursor",
      "redirect_uris": [
        "http://localhost/callback"
      ],
      "registration": "client_id",
      "registerable": true,
      "loopback": true,
      "needs_dcr": false,
      "needs_public": false,
      "docs_url": "https://cursor.com/docs/context/mcp",
      "logo": "cursor",
      "monogram": "Cu",
      "connected": false,
      "connected_client_id": null,
      "available": true,
      "unavailable_reason": null,
      "steps": [
        {
          "text": "Add the server to ~/.cursor/mcp.json:",
          "code": "{\"mcpServers\": {\"intellistock\": {\"url\": \"https://mcp.example.com/mcp\", \"auth\": {\"CLIENT_ID\": \"cursor\", \"scopes\": [\"mcp\"]}}}}"
        },
        {
          "text": "In Cursor's MCP settings, sign in to intellistock.",
          "code": null
        }
      ]
    },
    {
      "key": "vscode",
      "name": "VS Code",
      "summary": "GitHub Copilot in VS Code",
      "client_id": "vscode",
      "redirect_uris": [
        "http://127.0.0.1/",
        "https://vscode.dev/redirect"
      ],
      "registration": "client_id",
      "registerable": true,
      "loopback": true,
      "needs_dcr": false,
      "needs_public": false,
      "docs_url": "https://code.visualstudio.com/docs/agents/reference/mcp-configuration",
      "logo": "visualstudiocode",
      "monogram": "VS",
      "connected": false,
      "connected_client_id": null,
      "available": true,
      "unavailable_reason": null,
      "steps": [
        {
          "text": "Add the server to .mcp.json in your workspace (or ~/.copilot/mcp-config.json):",
          "code": "{\"mcpServers\": {\"intellistock\": {\"type\": \"http\", \"url\": \"https://mcp.example.com/mcp\", \"oauthClientId\": \"vscode\", \"tools\": [\"*\"]}}}"
        },
        {
          "text": "VS Code opens your browser to sign in the first time it connects, or choose Authenticate on the server.",
          "code": null
        }
      ]
    },
    {
      "key": "gemini-cli",
      "name": "Gemini CLI",
      "summary": "Google's agent in your terminal",
      "client_id": "gemini-cli",
      "redirect_uris": [
        "http://localhost/oauth/callback"
      ],
      "registration": "client_id",
      "registerable": true,
      "loopback": true,
      "needs_dcr": false,
      "needs_public": false,
      "docs_url": "https://geminicli.com/docs/tools/mcp-server/",
      "logo": "googlegemini",
      "monogram": "Ge",
      "connected": false,
      "connected_client_id": null,
      "available": true,
      "unavailable_reason": null,
      "steps": [
        {
          "text": "Add the server to ~/.gemini/settings.json:",
          "code": "{\"mcpServers\": {\"intellistock\": {\"httpUrl\": \"https://mcp.example.com/mcp\", \"oauth\": {\"enabled\": true, \"clientId\": \"gemini-cli\", \"scopes\": [\"mcp\"]}}}}"
        },
        {
          "text": "In Gemini CLI, sign in:",
          "code": "/mcp auth intellistock"
        }
      ]
    },
    {
      "key": "jarvis",
      "name": "Jarvis",
      "summary": "Your Jarvis assistant",
      "client_id": "jarvis",
      "redirect_uris": [
        "http://127.0.0.1/callback"
      ],
      "registration": "client_id",
      "registerable": true,
      "loopback": true,
      "needs_dcr": false,
      "needs_public": false,
      "docs_url": null,
      "logo": "jarvis",
      "monogram": "J",
      "connected": true,
      "connected_client_id": "jarvis",
      "available": true,
      "unavailable_reason": null,
      "steps": [
        {
          "text": "In Jarvis, open Integrations \u203a MCP servers \u203a Add server. Name it intellistock and enter the address:",
          "code": "https://mcp.example.com/mcp"
        },
        {
          "text": "Set Access to Sign in. Under Advanced, enter the client ID:",
          "code": "jarvis"
        },
        {
          "text": "Set the callback port to 8765 (any free port works), save, then open the server and tap Sign in.",
          "code": null
        }
      ]
    },
    {
      "key": "other",
      "name": "Other app",
      "summary": "Any MCP client",
      "client_id": "",
      "redirect_uris": [],
      "registration": "manual",
      "registerable": false,
      "loopback": false,
      "needs_dcr": false,
      "needs_public": false,
      "docs_url": "https://modelcontextprotocol.io/specification/2026-07-28/basic/authorization/client-registration",
      "logo": "modelcontextprotocol",
      "monogram": "+",
      "connected": false,
      "connected_client_id": null,
      "available": true,
      "unavailable_reason": null,
      "steps": [
        {
          "text": "Point the app at this server:",
          "code": "https://mcp.example.com/mcp"
        },
        {
          "text": "If the app asks for a client ID, add it here with Add app and the redirect URL the app shows, then enter the same client ID in the app.",
          "code": null
        },
        {
          "text": "If the app registers itself, turn on Let apps register themselves; it can't sign in until you approve it.",
          "code": null
        }
      ]
    }
  ],
  "sources": {
    "enabled": "app",
    "public_base": "app",
    "jarvis_client_id": "default",
    "jarvis_callback_port": "env",
    "extra_allowed_hosts": "default",
    "chatbot_approval_ttl_min": "default",
    "dcr_enabled": "app"
  },
  "secrets": {
    "service_token": "env",
    "totp_enc_key": "generated"
  },
  "status": {
    "listener_running": false,
    "mcp_reachable": true,
    "last_report_at": "2026-12-02T23:18:52.567591Z",
    "settings_applied": null,
    "kill_switch": false,
    "enrolled_users": 1,
    "active_sessions": 2,
    "sessions": [
      {
        "id": "a1b2c3d4e5f6",
        "username": "pranav",
        "client_id": "jarvis",
        "created_at": "2025-12-02T18:26:40.000000Z",
        "last_used_at": "2025-12-03T22:13:20.000000Z",
        "expires_at": "2026-01-01T20:40:00.000000Z",
        "client_name": "Jarvis"
      },
      {
        "id": "b1b2c3d4e5f6",
        "username": "pranav",
        "client_id": "claude-code",
        "created_at": "2025-12-02T18:26:40.000000Z",
        "last_used_at": "2025-12-03T22:13:20.000000Z",
        "expires_at": "2026-01-01T20:40:00.000000Z",
        "client_name": "Claude Code"
      }
    ],
    "lockouts": [],
    "schema_hash": "56b99310f59066f160695cdfb8f66486e6a12bc53c12149b2e133fd8478fe1a6",
    "mcp_schema_hash": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    "configured": true,
    "problems": []
  },
  "commands": [],
  "updated_at": "2026-12-02T23:18:52.735367Z",
  "updated_by": "pwuser"
}
"""#
}
