"""How to put a reverse proxy in front of the MCP server on a public address (GET /mcp/settings/proxy-guides).

One guide per proxy the runbook supports (docs/runbooks/mcp-public-exposure.md): its steps, with the
operator's host name filled in, and the trusted proxies and client address header to save for it. The web
and iOS settings show them in "Make this server public", so going public needs no file from the repo.

The config files are copies of deploy/mcp-public/ (the api image does not carry deploy/);
backend/tests/test_mcp_proxy_guides.py fails when a copy and its file differ. Never a secret: the
cloudflared tunnel id stays a placeholder the operator fills in.
"""
from __future__ import annotations

from mcp_server import config as signin

EXAMPLE_HOST = "mcp.example.com"        # the host name deploy/mcp-public/ is written for
DOCKER_GATEWAY = "172.31.250.1/32"      # where traffic to the published 127.0.0.1:8090 reaches the container from
GATEWAY_HINT = "The Docker gateway your proxy's traffic reaches the MCP server from"
GUIDE_KEYS = ("cloudflare", "caddy", "nginx", "traefik", "tailscale_funnel")

# deploy/mcp-public/cloudflared.yml
CLOUDFLARED_YML = """# cloudflared tunnel for the MCP server on a public hostname (docs/runbooks/mcp-public-exposure.md).
# Runs on the Docker host beside the stack; the origin is the mcp container's loopback port, so
# nothing is published to the internet but the tunnel itself. Fill in the tunnel id and hostname.
#
#   cloudflared tunnel create intellistock-mcp
#   cloudflared tunnel route dns intellistock-mcp mcp.example.com
#   sudo cloudflared --config /etc/cloudflared/mcp.yml service install
tunnel: <TUNNEL-UUID>
credentials-file: /etc/cloudflared/<TUNNEL-UUID>.json

ingress:
  - hostname: mcp.example.com
    service: http://127.0.0.1:8090
    originRequest:
      # The container serves plain http behind the tunnel; TLS ends at Cloudflare.
      connectTimeout: 10s
      keepAliveTimeout: 30s
      # Cloudflare appends the visitor's address to X-Forwarded-For; the MCP server reads it
      # only from its trusted proxy (the docker gateway, 172.31.250.1, that loopback traffic
      # arrives from) once the app's MCP settings say client_ip_header=x-forwarded-for. Not
      # cf-connecting-ip: if tailscale serve also fronts 127.0.0.1:8090, it passes a client's
      # own Cf-Connecting-Ip through, so anyone on the tailnet or Funnel could name any address.
      httpHostHeader: mcp.example.com
  # Anything else (another hostname pointed at this tunnel) gets nothing.
  - service: http_status:404
"""

# deploy/mcp-public/Caddyfile
CADDYFILE = """# Caddy in front of the MCP server on a public hostname (docs/runbooks/mcp-public-exposure.md).
# Caddy runs on the Docker host and terminates TLS (automatic ACME). Set the app's MCP settings to
#   trusted_proxies ["172.31.250.1/32"], client_ip_header "x-forwarded-for"
# (loopback traffic to the published port reaches the container from the docker gateway).
# Caddy replaces any X-Forwarded-For a client sends (no trusted_proxies here), so the address
# the MCP server reads is the one Caddy saw. Rate limiting needs the caddy-ratelimit plugin;
# without it, rely on the MCP server's own limits and add a WAF or fail2ban in front.
mcp.example.com {
	encode zstd gzip

	request_body {
		max_size 1MB
	}

	# Never served: debug and admin paths do not exist on the MCP server; refuse them at the edge too.
	@blocked path /admin* /debug* /metrics* /docs* /openapi*
	respond @blocked 404

	reverse_proxy 127.0.0.1:8090 {
		# Whole bodies before the MCP server sees them, so slow uploads hold Caddy, not the server's slots.
		request_buffers 1MB
		header_up Host {host}
		header_up X-Forwarded-For {remote_host}
		transport http {
			read_timeout 30s
			write_timeout 60s
		}
	}

	# Optional, with github.com/mholt/caddy-ratelimit:
	# rate_limit {
	# 	zone signin {
	# 		match {
	# 			path /login* /enroll* /token /authorize /register
	# 		}
	# 		key {remote_host}
	# 		events 20
	# 		window 1m
	# 	}
	# }
}
"""

# deploy/mcp-public/nginx.conf
NGINX_CONF = """# nginx in front of the MCP server on a public hostname (docs/runbooks/mcp-public-exposure.md).
# Put the two limit_req_zone lines in the http {} block. Set the app's MCP settings to
#   trusted_proxies ["172.31.250.1/32"], client_ip_header "x-real-ip"
# X-Real-IP is set (never appended) from the socket nginx accepted, so a client cannot forge it.

limit_req_zone $binary_remote_addr zone=mcp_signin:10m rate=20r/m;
limit_req_zone $binary_remote_addr zone=mcp_api:10m rate=300r/m;

server {
    listen 443 ssl;
    http2 on;
    server_name mcp.example.com;

    ssl_certificate     /etc/letsencrypt/live/mcp.example.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/mcp.example.com/privkey.pem;
    ssl_protocols TLSv1.2 TLSv1.3;

    client_max_body_size 1m;
    client_body_timeout 10s;
    client_header_timeout 10s;
    keepalive_timeout 15s;
    send_timeout 30s;
    large_client_header_buffers 4 16k;
    server_tokens off;

    location ~ ^/(login|enroll|token|authorize|register) {
        limit_req zone=mcp_signin burst=10 nodelay;
        limit_req_status 429;
        include /etc/nginx/mcp_proxy.conf;
    }

    location / {
        limit_req zone=mcp_api burst=60 nodelay;
        limit_req_status 429;
        include /etc/nginx/mcp_proxy.conf;
    }
}

# /etc/nginx/mcp_proxy.conf:
#   proxy_pass http://127.0.0.1:8090;
#   proxy_http_version 1.1;
#   proxy_set_header Host $host;
#   proxy_set_header X-Real-IP $remote_addr;
#   proxy_set_header X-Forwarded-For $remote_addr;    # replaced, never appended
#   proxy_set_header X-Forwarded-Proto https;
#   proxy_read_timeout 60s;
#   proxy_buffering off;                               # Streamable HTTP answers stream

server {
    listen 80;
    server_name mcp.example.com;
    return 301 https://$host$request_uri;
}
"""

# deploy/mcp-public/docker-compose.traefik.yml
TRAEFIK_COMPOSE = """# Traefik labels for the MCP server (Dokploy's Traefik), as a compose override:
#   docker compose -f docker-compose.yml -f deploy/mcp-public/docker-compose.traefik.yml up -d mcp
# docs/runbooks/mcp-public-exposure.md explains the choices. Prefer cloudflared, Caddy or nginx on
# the host: joining dokploy-network gives the mcp container a second, dynamic address that
# scripts/mcp_egress_firewall.sh must also cover (MCP_IP=<that address> ... --apply), and lets every
# container on dokploy-network reach mcp:8090 directly (and forge X-Forwarded-For from inside the
# trusted network). Set the app's MCP settings to
#   trusted_proxies [<dokploy-network subnet>], client_ip_header "x-forwarded-for"
# (docker network inspect dokploy-network -f '{{range .IPAM.Config}}{{.Subnet}}{{end}}').
services:
  mcp:
    networks:
      mcp_net:
        ipv4_address: 172.31.250.10
      dokploy-network: {}
    labels:
      - traefik.enable=true
      - traefik.docker.network=dokploy-network
      - traefik.http.services.mcp.loadbalancer.server.port=8090
      # Everything on the host
      - traefik.http.routers.mcp.rule=Host(`${MCP_PUBLIC_HOST}`)
      - traefik.http.routers.mcp.entrypoints=websecure
      - traefik.http.routers.mcp.tls.certresolver=letsencrypt
      - traefik.http.routers.mcp.service=mcp
      - traefik.http.routers.mcp.middlewares=mcp-body,mcp-api-rate
      # The sign-in paths, tighter
      - traefik.http.routers.mcp-signin.rule=Host(`${MCP_PUBLIC_HOST}`) && (PathPrefix(`/login`) || PathPrefix(`/enroll`) || Path(`/token`) || Path(`/authorize`) || Path(`/register`))
      - traefik.http.routers.mcp-signin.priority=100
      - traefik.http.routers.mcp-signin.entrypoints=websecure
      - traefik.http.routers.mcp-signin.tls.certresolver=letsencrypt
      - traefik.http.routers.mcp-signin.service=mcp
      - traefik.http.routers.mcp-signin.middlewares=mcp-body,mcp-signin-rate
      - traefik.http.middlewares.mcp-body.buffering.maxRequestBodyBytes=1048576
      - traefik.http.middlewares.mcp-api-rate.ratelimit.average=300
      - traefik.http.middlewares.mcp-api-rate.ratelimit.period=1m
      - traefik.http.middlewares.mcp-api-rate.ratelimit.burst=60
      - traefik.http.middlewares.mcp-signin-rate.ratelimit.average=20
      - traefik.http.middlewares.mcp-signin-rate.ratelimit.period=1m
      - traefik.http.middlewares.mcp-signin-rate.ratelimit.burst=10

networks:
  dokploy-network:
    external: true
"""

DEPLOY_FILES = {
    "cloudflared.yml": CLOUDFLARED_YML,
    "Caddyfile": CADDYFILE,
    "nginx.conf": NGINX_CONF,
    "docker-compose.traefik.yml": TRAEFIK_COMPOSE,
}


def host_of(public_base: object) -> str | None:
    """The host name of a valid https public address, else None."""
    if not isinstance(public_base, str) or not public_base.startswith("https://"):
        return None
    return signin.public_base_host(public_base)


def _nginx_proxy_conf() -> str:
    """/etc/nginx/mcp_proxy.conf, as nginx.conf spells it in its closing comment."""
    lines = NGINX_CONF.split("# /etc/nginx/mcp_proxy.conf:", 1)[1].splitlines()
    out = []
    for line in lines[1:]:
        if not line.startswith("#   "):
            break
        out.append(line[len("#   "):])
    return "\n".join(out) + "\n"


def _fill(text: str, host: str) -> str:
    return text.replace(EXAMPLE_HOST, host)


def _step(text: str, code: str | None = None) -> dict:
    return {"text": text, "code": code}


def guides(host: str) -> list[dict]:
    """Every guide for host, in GUIDE_KEYS order (the recommended one first)."""
    common = {"client_ip_header": "x-forwarded-for", "trusted_proxies": [DOCKER_GATEWAY],
              "trusted_proxies_hint": GATEWAY_HINT, "exposure": "auto", "recommended": False}
    out = [
        {**common, "key": "cloudflare", "name": "Cloudflare Tunnel", "recommended": True,
         "summary": "Cloudflare's edge in front, through a tunnel from this host. Nothing opens on your router",
         "steps": [
             _step("On the Docker host, sign in to Cloudflare and create the tunnel",
                   "cloudflared tunnel login\ncloudflared tunnel create intellistock-mcp"),
             _step(f"Point {host} at the tunnel", f"cloudflared tunnel route dns intellistock-mcp {host}"),
             _step("Save this as /etc/cloudflared/mcp.yml, with the tunnel id the create step printed",
                   _fill(CLOUDFLARED_YML, host)),
             _step("Run the tunnel as a service", "sudo cloudflared --config /etc/cloudflared/mcp.yml service install"),
         ],
         "notes": [
             "In the Cloudflare dashboard, turn on Always Use HTTPS and set the minimum TLS version to 1.2",
             "Add a WAF rule that blocks every path but /mcp, /token, /authorize, /register, /robots.txt, /login*, "
             "/enroll*, /static* and /.well-known/*",
             "Rate-limit /login*, /enroll*, /token and /authorize to 20 requests a minute per address",
             "Optional: Cloudflare Access on /login* and /enroll* only, never on /mcp, /token, /authorize, /register "
             "or /.well-known/*",
         ]},
        {**common, "key": "caddy", "name": "Caddy",
         "summary": "Caddy on this host, with an automatic certificate",
         "steps": [
             _step("Add this site to the Caddyfile on the Docker host", _fill(CADDYFILE, host)),
             _step("Reload Caddy", "sudo systemctl reload caddy"),
         ],
         "notes": ["Rate limiting needs the caddy-ratelimit plugin. Without it, the MCP server's own limits apply"]},
        {**common, "key": "nginx", "name": "nginx", "client_ip_header": "x-real-ip",
         "summary": "nginx on this host, with your own certificate",
         "steps": [
             _step("Add this to the nginx configuration on the Docker host. The two limit_req_zone lines go in the "
                   "http block", _fill(NGINX_CONF, host)),
             _step("Save the proxy settings as /etc/nginx/mcp_proxy.conf", _nginx_proxy_conf()),
             _step(f"Check the configuration and reload nginx. The certificate is read from /etc/letsencrypt/live/{host}/",
                   "sudo nginx -t && sudo systemctl reload nginx"),
         ],
         "notes": ["nginx sets X-Real-IP from the connection it accepted, so a client cannot forge it"]},
        {**common, "key": "traefik", "name": "Traefik (Dokploy)", "trusted_proxies": [],
         "trusted_proxies_hint": "The dokploy-network subnet (the third step prints it)",
         "summary": "Dokploy's Traefik routes the host name to the mcp container",
         "steps": [
             _step("deploy/mcp-public/docker-compose.traefik.yml adds these labels to the mcp container",
                   TRAEFIK_COMPOSE),
             _step("Start the mcp container with it",
                   f"MCP_PUBLIC_HOST={host} docker compose -f docker-compose.yml "
                   "-f deploy/mcp-public/docker-compose.traefik.yml up -d mcp"),
             _step("Print the dokploy-network subnet and enter it as the trusted proxy",
                   "docker network inspect dokploy-network -f '{{range .IPAM.Config}}{{.Subnet}}{{end}}'"),
         ],
         "notes": [
             "Every container on dokploy-network becomes a trusted proxy. Prefer Cloudflare Tunnel, Caddy or nginx",
             "Run scripts/mcp_egress_firewall.sh again with MCP_IP set to the container's dokploy-network address",
         ]},
        {**common, "key": "tailscale_funnel", "name": "Tailscale Funnel", "exposure": "public",
         "summary": "Tailscale puts this machine's .ts.net name on the internet",
         "steps": [
             _step("Serve the MCP server on this machine's .ts.net name",
                   "tailscale serve --bg --https=443 http://127.0.0.1:8090"),
             _step("Open it to the internet", "tailscale funnel --bg 443 on"),
         ],
         "notes": [
             "Funnel serves only https://<machine>.<tailnet>.ts.net, so that is the public address",
             "Saving declares the address public: a .ts.net name otherwise reads as private",
         ]},
    ]
    return sorted(out, key=lambda item: GUIDE_KEYS.index(item["key"]))


def view(public_base: str | None) -> dict:
    """The GET /mcp/settings/proxy-guides answer for a valid https public address, or the example host without one."""
    host = host_of(public_base) if public_base else None
    host = host or EXAMPLE_HOST
    return {"public_base": public_base if host_of(public_base) else None, "host": host, "guides": guides(host)}
