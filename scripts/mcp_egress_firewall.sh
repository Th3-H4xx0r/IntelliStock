#!/usr/bin/env bash
# Confine the MCP container's outbound connections to the api's MCP port (review finding S-12).
#
# mcp_net is an ordinary bridge (docker-compose.yml explains why), so without these rules the
# mcp container (172.31.250.10) can open connections to the internet and to every host port
# published on 0.0.0.0. On a public address that container parses every request from the
# internet first; if it were ever compromised, these rules keep it from reaching anything but
# the api's :8012, which still demands the service token and an acting user.
#
# Two chains matter:
#   DOCKER-USER  forwarded traffic: container -> other containers and the internet
#   INPUT        traffic to the host itself (the gateway 172.31.250.1 and its published ports)
# Both get a jump to a chain of our own, MCP-EGRESS, so --remove takes out exactly what --apply added.
#
# Usage (as root on the Docker host):
#   scripts/mcp_egress_firewall.sh            print the rules it would apply (default; changes nothing)
#   scripts/mcp_egress_firewall.sh --apply    apply them (idempotent)
#   scripts/mcp_egress_firewall.sh --check    exit 0 when applied, 1 otherwise
#   scripts/mcp_egress_firewall.sh --remove   take them out
# Not persistent across a reboot: deploy/mcp-public/mcp-egress-firewall.service re-applies it every
# time docker.service starts. Run --check from monitoring: it fails when a rule is missing or extra.
set -euo pipefail

MCP_IP="${MCP_IP:-172.31.250.10}"          # the mcp service's pinned address (docker-compose.yml)
MCP_NET="${MCP_NET:-172.31.250.0/24}"      # mcp_net; the api's address there is dynamic in .128/25
API_PORT="${MCP_API_PORT:-8012}"
CHAIN="MCP-EGRESS"
IPT="${IPTABLES:-iptables}"

rules() {
  # Replies to connections someone else opened to mcp (the reverse proxy's) are always allowed.
  echo "-A $CHAIN -m conntrack --ctstate ESTABLISHED,RELATED -j RETURN"
  # The one new connection mcp may open: to the api's MCP port on mcp_net.
  echo "-A $CHAIN -p tcp -d $MCP_NET --dport $API_PORT -m conntrack --ctstate NEW -j RETURN"
  # Everything else mcp starts is dropped, and logged at most 6 a minute.
  echo "-A $CHAIN -m limit --limit 6/min -j LOG --log-prefix \"mcp-egress-drop: \""
  echo "-A $CHAIN -j DROP"
}

jumps() {
  echo "DOCKER-USER -s $MCP_IP -j $CHAIN"
  echo "INPUT -s $MCP_IP -j $CHAIN"
}

applied() {
  # The chain holds exactly our rules (an emptied or edited chain is NOT applied), and both jumps exist.
  "$IPT" -S "$CHAIN" >/dev/null 2>&1 || return 1
  local rule jump count
  while read -r rule; do
    eval "$IPT" "${rule/-A/-C}" >/dev/null 2>&1 || return 1
  done < <(rules)
  count=$("$IPT" -S "$CHAIN" | sed -n "/^-A $CHAIN /p" | wc -l)
  [ "$count" -eq "$(rules | wc -l)" ] || return 1
  while read -r jump; do
    # shellcheck disable=SC2086
    "$IPT" -C $jump >/dev/null 2>&1 || return 1
  done < <(jumps)
}

case "${1:-}" in
  ""|--print)
    echo "# would create chain $CHAIN:"; rules
    echo "# and insert at the top of each chain:"; jumps | sed 's/^/-I /'
    ;;
  --apply)
    "$IPT" -N "$CHAIN" 2>/dev/null || "$IPT" -F "$CHAIN"
    while read -r rule; do
      # shellcheck disable=SC2086
      eval "$IPT" $rule
    done < <(rules)
    while read -r jump; do
      # shellcheck disable=SC2086
      "$IPT" -C $jump 2>/dev/null || "$IPT" -I $jump
    done < <(jumps)
    echo "applied: mcp ($MCP_IP) may open connections only to $MCP_NET:$API_PORT"
    ;;
  --check)
    if applied; then echo "applied"; else echo "NOT applied"; exit 1; fi
    ;;
  --remove)
    while read -r jump; do
      # shellcheck disable=SC2086
      while "$IPT" -C $jump 2>/dev/null; do "$IPT" -D $jump; done
    done < <(jumps)
    "$IPT" -F "$CHAIN" 2>/dev/null || true
    "$IPT" -X "$CHAIN" 2>/dev/null || true
    echo "removed"
    ;;
  *)
    echo "usage: $0 [--print|--apply|--check|--remove]" >&2; exit 2
    ;;
esac
