"""The proxy guides the settings screens show (mcp_proxy_guides): copies of deploy/mcp-public/ that never drift,
and values the settings accept."""
from __future__ import annotations

from pathlib import Path

import pytest

import mcp_proxy_guides as guides
from mcp_server import config as signin

DEPLOY = Path(__file__).resolve().parents[2] / "deploy" / "mcp-public"


@pytest.mark.parametrize("name", sorted(guides.DEPLOY_FILES))
def test_each_copy_matches_its_deploy_file(name):
    assert guides.DEPLOY_FILES[name] == (DEPLOY / name).read_text(encoding="utf-8")


def test_every_guide_saves_values_the_settings_accept():
    for item in guides.guides("intellistock-mcp.example.net"):
        assert item["client_ip_header"] in signin.CLIENT_IP_HEADERS
        assert signin.parse_trusted_proxies(item["trusted_proxies"]) is not None
        assert item["exposure"] in signin.EXPOSURES and item["steps"]
        assert all(step["text"] and not step["text"].endswith(".") for step in item["steps"])
        # The host is filled in everywhere except the Traefik override, which reads MCP_PUBLIC_HOST.
        codes = "\n".join(step["code"] or "" for step in item["steps"])
        assert guides.EXAMPLE_HOST not in codes


def test_the_nginx_proxy_settings_come_from_the_config_file():
    conf = guides._nginx_proxy_conf()
    assert conf.startswith("proxy_pass http://127.0.0.1:8090;") and "X-Real-IP" in conf and "#   " not in conf


def test_an_address_without_https_gets_the_example_host():
    assert guides.host_of("http://127.0.0.1:8090") is None and guides.host_of(None) is None
    assert guides.view(None)["host"] == guides.EXAMPLE_HOST and guides.view(None)["public_base"] is None
    assert guides.view("https://a.example.org:8443")["host"] == "a.example.org"
