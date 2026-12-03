"""The AI apps the MCP settings offer to connect, and the setup steps each one needs (web and iOS show the same list).

Every preset is a public OAuth client the operator pre-registers here (a client
id and the redirect URIs that app signs in with); the sign-in rules in
mcp_server.config apply to it as to any registry client: PKCE only, a loopback
redirect matches any port, an https redirect matches exactly. Nothing here needs
dynamic client registration, and none of it changes a rule.

Each entry was checked against the app's own documentation on 2026-12-02
(docs_url, and the URLs in the comments):

- Claude Code: https://code.claude.com/docs/en/mcp and
  https://claude.com/docs/connectors/building/authentication. Takes a
  pre-registered --client-id; signs in on http://localhost:<port>/callback
  (random port unless --callback-port). Anthropic asks servers to accept
  http://127.0.0.1/callback as well (one release sent it). Runs on the
  operator's machine: a private address works.
- Codex CLI: https://learn.chatgpt.com/docs/extend/mcp?surface=cli and
  https://learn.chatgpt.com/docs/config-file/config-reference. Takes
  --oauth-client-id. Without RFC 9207 "iss" in the authorization response
  (this server sends none) it signs in on
  http://127.0.0.1:<port>/callback/<callback id>, which `codex mcp add` prints:
  the operator adds that URI. Runs locally.
- Claude Desktop and claude.ai connectors:
  https://support.claude.com/en/articles/11175166-getting-started-with-custom-connectors-using-remote-mcp.
  Connects from Anthropic's cloud, so the server must be reachable from the
  public internet on 443; callback https://claude.ai/api/mcp/auth_callback;
  "Use your own OAuth client" takes a client id.
- ChatGPT: https://developers.openai.com/api/docs/guides/custom-mcp-server and
  https://developers.openai.com/plugins/build/auth. Connects from OpenAI's
  cloud (public https, or OpenAI's Secure MCP Tunnel); static credentials are
  used when given; the callback is https://chatgpt.com/connector/oauth/<id>
  (the stable connector_platform_oauth_redirect only with RFC 9207 "iss"), so
  the operator adds the one ChatGPT shows.
- Cursor: https://cursor.com/docs/context/mcp. A static CLIENT_ID in the
  server's "auth" block; the desktop app signs in on
  http://localhost:8787/callback. Runs locally.
- VS Code with GitHub Copilot:
  https://code.visualstudio.com/docs/agents/reference/mcp-configuration and
  https://code.visualstudio.com/api/extension-guides/ai/mcp. oauthClientId;
  redirects http://127.0.0.1:33418/ and https://vscode.dev/redirect. Runs
  locally.
- Gemini CLI: https://geminicli.com/docs/tools/mcp-server/. oauth.clientId;
  signs in on http://localhost:<port>/oauth/callback; refuses a private
  (including 100.64.0.0/10) authorization server unless allowPrivateNetwork.
- Jarvis: the operator's own app (Integrations > MCP servers > Add server,
  Advanced: Client ID and Callback port); http://127.0.0.1:<port>/callback.
- Any other client: the MCP authorization spec's registration options,
  https://modelcontextprotocol.io/specification/2026-07-28/basic/authorization/client-registration.

Each preset's logo names a mark the web and iOS apps bundle (frontend/src/assets/mcp-logos,
ios/IntelliStock/Resources/Assets.xcassets/McpLogos; sources in their ATTRIBUTIONS.md). A
client with no preset shows its monogram.

Steps are templates: {url} (this server's /mcp address), {client_id}, {name}
(the server's name in the app's config), {port} and {port_flag} (a fixed
callback port, when the client has one), {private_flag} (Gemini's private
network switch, only for a private address). Only these exact placeholders are
replaced, so the JSON braces in a snippet are left alone.
"""
from __future__ import annotations

import ipaddress
import re
from collections.abc import Mapping, Sequence

SERVER_NAME = "intellistock"
NO_URL = "<this server's MCP address>"

# Host suffixes that only resolve inside a private network: Tailscale, mDNS, and the reserved home/internal names.
PRIVATE_SUFFIXES = (".ts.net", ".local", ".localhost", ".internal", ".lan", ".home.arpa", ".intranet", ".corp",
                    ".home", ".private")

PRESETS: tuple[dict, ...] = (
    {"key": "claude-code", "name": "Claude Code", "client_id": "claude-code",
     "redirect_uris": ["http://localhost/callback", "http://127.0.0.1/callback"],
     "registration": "client_id", "needs_public": False, "callback_port": None,
     "logo": "claudecode", "monogram": "CC", "docs_url": "https://code.claude.com/docs/en/mcp",
     "summary": "Anthropic's coding agent in your terminal",
     "steps": [
         {"text": "In a terminal, add the server:",
          "code": "claude mcp add --transport http --client-id {client_id}{port_flag} {name} {url}"},
         {"text": "Sign in: run /mcp in Claude Code and choose {name}, or run:", "code": "claude mcp login {name}"},
     ]},
    {"key": "codex", "name": "Codex CLI", "client_id": "codex",
     "redirect_uris": ["http://127.0.0.1/callback"],
     "registration": "client_id", "needs_public": False, "callback_port": None,
     "logo": "codex", "monogram": "Cx", "docs_url": "https://learn.chatgpt.com/docs/extend/mcp?surface=cli",
     "summary": "OpenAI's coding agent in your terminal",
     "steps": [
         {"text": "In a terminal, add the server:", "code": "codex mcp add {name} --url {url} --oauth-client-id {client_id}"},
         {"text": "Or add it to ~/.codex/config.toml:",
          "code": "[mcp_servers.{name}]\nurl = \"{url}\"\nscopes = [\"mcp\"]\noauth_resource = \"{url}\"\n\n"
                  "[mcp_servers.{name}.oauth]\nclient_id = \"{client_id}\""},
         {"text": "Codex prints the callback address it signs in with (http://127.0.0.1:<port>/callback/…). "
                  "Add it to this app's redirect URIs under Connected apps; the port doesn't matter."},
         {"text": "Sign in:", "code": "codex mcp login {name}"},
     ]},
    {"key": "claude-ai", "name": "Claude Desktop & claude.ai", "client_id": "claude-ai",
     "redirect_uris": ["https://claude.ai/api/mcp/auth_callback"],
     "registration": "client_id", "needs_public": True, "callback_port": None,
     "logo": "claude", "monogram": "Cl",
     "docs_url": "https://support.claude.com/en/articles/11175166-getting-started-with-custom-connectors-using-remote-mcp",
     "summary": "Custom connector in the Claude apps",
     "steps": [
         {"text": "In Claude, open Customize › Connectors, then + Add › Add custom connector, and enter:", "code": "{url}"},
         {"text": "Under OAuth client, choose Use your own OAuth client and enter the client ID:", "code": "{client_id}"},
         {"text": "Choose Connect and sign in."},
     ]},
    {"key": "chatgpt", "name": "ChatGPT", "client_id": "chatgpt",
     "redirect_uris": ["https://chatgpt.com/connector_platform_oauth_redirect"],
     "registration": "client_id", "needs_public": True, "callback_port": None,
     "logo": "openai", "monogram": "GP", "docs_url": "https://developers.openai.com/api/docs/guides/custom-mcp-server",
     "summary": "Custom MCP server in ChatGPT",
     "steps": [
         {"text": "In ChatGPT, open Plugins, then + › Add custom MCP server, and enter:", "code": "{url}"},
         {"text": "Choose OAuth with static credentials and enter the client ID:", "code": "{client_id}"},
         {"text": "ChatGPT shows the callback URL it signs in with. Add it to this app's redirect URIs under "
                  "Connected apps if it isn't there."},
         {"text": "ChatGPT asks you to sign in the first time it uses a tool."},
     ]},
    {"key": "cursor", "name": "Cursor", "client_id": "cursor",
     "redirect_uris": ["http://localhost/callback"],
     "registration": "client_id", "needs_public": False, "callback_port": None,
     "logo": "cursor", "monogram": "Cu", "docs_url": "https://cursor.com/docs/context/mcp",
     "summary": "AI code editor",
     "steps": [
         {"text": "Add the server to ~/.cursor/mcp.json:",
          "code": '{"mcpServers": {"{name}": {"url": "{url}", "auth": {"CLIENT_ID": "{client_id}", "scopes": ["mcp"]}}}}'},
         {"text": "In Cursor's MCP settings, sign in to {name}."},
     ]},
    {"key": "vscode", "name": "VS Code", "client_id": "vscode",
     "redirect_uris": ["http://127.0.0.1/", "https://vscode.dev/redirect"],
     "registration": "client_id", "needs_public": False, "callback_port": None,
     "logo": "visualstudiocode", "monogram": "VS",
     "docs_url": "https://code.visualstudio.com/docs/agents/reference/mcp-configuration",
     "summary": "GitHub Copilot in VS Code",
     "steps": [
         {"text": "Add the server to .mcp.json in your workspace (or ~/.copilot/mcp-config.json):",
          "code": '{"mcpServers": {"{name}": {"type": "http", "url": "{url}", "oauthClientId": "{client_id}", '
                  '"tools": ["*"]}}}'},
         {"text": "VS Code opens your browser to sign in the first time it connects, or choose Authenticate on "
                  "the server."},
     ]},
    {"key": "gemini-cli", "name": "Gemini CLI", "client_id": "gemini-cli",
     "redirect_uris": ["http://localhost/oauth/callback"],
     "registration": "client_id", "needs_public": False, "callback_port": None,
     "logo": "googlegemini", "monogram": "Ge", "docs_url": "https://geminicli.com/docs/tools/mcp-server/",
     "summary": "Google's agent in your terminal",
     "steps": [
         {"text": "Add the server to ~/.gemini/settings.json:",
          "code": '{"mcpServers": {"{name}": {"httpUrl": "{url}", "oauth": {"enabled": true, '
                  '"clientId": "{client_id}", "scopes": ["mcp"]{private_flag}}}}}'},
         {"text": "In Gemini CLI, sign in:", "code": "/mcp auth {name}"},
     ]},
    {"key": "jarvis", "name": "Jarvis", "client_id": "jarvis",
     "redirect_uris": ["http://127.0.0.1/callback"],
     "registration": "client_id", "needs_public": False, "callback_port": 8765,
     "logo": "jarvis", "monogram": "J", "docs_url": None,
     "summary": "Your Jarvis assistant",
     "steps": [
         {"text": "In Jarvis, open Integrations › MCP servers › Add server. Name it {name} and enter the address:",
          "code": "{url}"},
         {"text": "Set Access to Sign in. Under Advanced, enter the client ID:", "code": "{client_id}"},
         {"text": "Set the callback port to {port} (any free port works), save, then open the server and tap "
                  "Sign in."},
     ]},
    {"key": "other", "name": "Other app", "client_id": "",
     "redirect_uris": [],
     "registration": "manual", "needs_public": False, "callback_port": None,
     "logo": "modelcontextprotocol", "monogram": "+",
     "docs_url": "https://modelcontextprotocol.io/specification/2026-07-28/basic/authorization/client-registration",
     "summary": "Any MCP client",
     "steps": [
         {"text": "Point the app at this server:", "code": "{url}"},
         {"text": "If the app asks for a client ID, add it here with Add app and the redirect URL the app shows, "
                  "then enter the same client ID in the app."},
         {"text": "If the app registers itself, turn on Let apps register themselves; it can't sign in until you "
                  "approve it."},
     ]},
)

BY_KEY = {preset["key"]: preset for preset in PRESETS}
_PLACEHOLDER = re.compile(r"\{(url|client_id|name|port|port_flag|private_flag)\}")


def get(key: object) -> dict | None:
    return BY_KEY.get(key) if isinstance(key, str) else None


def registerable(preset: Mapping) -> bool:
    """A preset the operator can add with one tap (it has a client id and redirect URIs)."""
    return preset.get("registration") == "client_id" and bool(preset.get("client_id"))


def address_reach(public_base: str | None, declared: str | None = None) -> str | None:
    """"private" when the public address is a tailnet, LAN or loopback host, "public" for any other; None without one.

    A cloud-hosted app (claude.ai, ChatGPT) can reach only a public one. An address the operator declared public
    (declared "public": Tailscale Funnel on a .ts.net name) is public.
    """
    if not public_base:
        return None
    if declared == "public":
        return "public"
    match = re.fullmatch(r"https?://(\[[0-9a-fA-F:.]+\]|[^/:]+)(?::\d+)?", public_base.strip())
    if match is None:
        return None
    host = match.group(1).strip("[]").lower()
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        ip = None
    if ip is not None:
        return "public" if ip.is_global else "private"
    if host == "localhost" or "." not in host or host.endswith(PRIVATE_SUFFIXES):
        return "private"
    return "public"


def client_for(preset: Mapping, clients: Sequence[Mapping]) -> Mapping | None:
    """The registry client made from a preset: one carrying its key, else one with its client id."""
    for item in clients:
        if item.get("preset") == preset["key"]:
            return item
    if preset.get("client_id"):
        for item in clients:
            if item.get("client_id") == preset["client_id"] and not item.get("preset"):
                return item
    return None


def preset_of(client: Mapping) -> dict | None:
    """The preset a registry client came from (its stored key, else a preset with its client id)."""
    found = get(client.get("preset"))
    if found is not None:
        return found
    for preset in PRESETS:
        if preset.get("client_id") and preset["client_id"] == client.get("client_id"):
            return preset
    return None


def fixed_port(redirect_uris: Sequence[str]) -> int | None:
    """The port of the first loopback redirect URI that names one (a client pinned to one callback port)."""
    for uri in redirect_uris or []:
        match = re.fullmatch(r"http://(?:127\.0\.0\.1|localhost|\[::1\]):(\d{1,5})/.*", uri or "")
        if match is not None:
            return int(match.group(1))
    return None


def render_steps(preset: Mapping, *, client_id: str | None, redirect_uris: Sequence[str] | None,
                 mcp_url: str | None, reach: str | None) -> list[dict]:
    """The preset's steps with this server's address and the client's id filled in."""
    port = fixed_port(redirect_uris or []) or preset.get("callback_port")
    values = {
        "url": mcp_url or NO_URL,
        "client_id": client_id or preset.get("client_id") or "",
        "name": SERVER_NAME,
        "port": str(port) if port else "",
        "port_flag": f" --callback-port {port}" if port and preset["key"] == "claude-code" else "",
        "private_flag": ', "allowPrivateNetwork": true' if reach == "private" else "",
    }

    def fill(text: str) -> str:
        return _PLACEHOLDER.sub(lambda match: values[match.group(1)], text)

    out = []
    for step in preset.get("steps") or []:
        out.append({"text": fill(step["text"]), "code": fill(step["code"]) if step.get("code") else None})
    return out


def availability(preset: Mapping, *, public_base: str | None, reach: str | None,
                 dcr_enabled: bool) -> str | None:
    """Why the app can't connect to this server as it is set up, or None when it can."""
    if not public_base:
        return "Set this server's public address first (Advanced)."
    if preset.get("needs_public") and reach == "private":
        return ("Needs a public address. This app connects from the cloud, which can't reach a private address "
                "like this one.")
    if preset.get("registration") == "dcr" and not dcr_enabled:
        return "Needs Let apps register themselves turned on. You approve the app after it registers."
    return None


def views(clients: Sequence[Mapping], *, public_base: str | None, mcp_url: str | None,
          dcr_enabled: bool, reach: str | None = None) -> list[dict]:
    """Every preset as the apps show it: registered or not, available or why not, and its filled-in steps.

    reach: who can reach the address (mcp_settings.public_reach); address_reach(public_base) when not given.
    """
    reach = reach or address_reach(public_base)
    out = []
    for preset in PRESETS:
        client = client_for(preset, clients)
        client_id = client.get("client_id") if client is not None else preset.get("client_id")
        uris = list(client.get("redirect_uris") or []) if client is not None else list(preset["redirect_uris"])
        reason = availability(preset, public_base=public_base, reach=reach, dcr_enabled=dcr_enabled)
        out.append({
            "key": preset["key"], "name": preset["name"], "summary": preset["summary"],
            "client_id": preset["client_id"], "redirect_uris": list(preset["redirect_uris"]),
            "registration": preset["registration"], "registerable": registerable(preset),
            "loopback": any(uri.startswith("http://") for uri in preset["redirect_uris"]),
            "needs_dcr": preset["registration"] == "dcr", "needs_public": preset["needs_public"],
            "docs_url": preset["docs_url"], "logo": preset["logo"], "monogram": preset["monogram"],
            "connected": client is not None, "connected_client_id": None if client is None else client_id,
            "available": reason is None, "unavailable_reason": reason,
            "steps": render_steps(preset, client_id=client_id, redirect_uris=uris, mcp_url=mcp_url, reach=reach),
        })
    return out
