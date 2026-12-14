#!/bin/bash
# Run as root (via sudo) by `weblab record`. Adds iptables rules that redirect
# TCP 80/443 of ONE user (uid) to mitmdump (transparent mode, running as root so
# its own upstream traffic is not redirected), blocks UDP 443 (QUIC) for that uid,
# and rejects IPv6 TCP 80/443 for that uid so browsers fall back to IPv4.
# Rules are tagged and removed on exit, on stop-file, or when the parent tool dies.
set -u
UID_T="$1"; PORT="$2"; TOOLPID="$3"; SESSION="$4"; STOPFILE="$5"; OWNER="$6"; shift 6
TAG="weblab-$$"
RULES4_NAT=(OUTPUT -p tcp -m owner --uid-owner "$UID_T" ! -d 127.0.0.0/8 -m multiport --dports 80,443 -m comment --comment "$TAG" -j REDIRECT --to-ports "$PORT")
RULES4_FLT=(OUTPUT -p udp -m owner --uid-owner "$UID_T" --dport 443 -m comment --comment "$TAG" -j REJECT)
RULES6_TCP=(OUTPUT -p tcp -m owner --uid-owner "$UID_T" ! -d ::1/128 -m multiport --dports 80,443 -m comment --comment "$TAG" -j REJECT --reject-with tcp-reset)
RULES6_UDP=(OUTPUT -p udp -m owner --uid-owner "$UID_T" --dport 443 -m comment --comment "$TAG" -j REJECT)
CLEANED=0
cleanup() {
  [ "$CLEANED" = 1 ] && return; CLEANED=1
  [ -n "${MPID:-}" ] && kill -INT "$MPID" 2>/dev/null && for i in $(seq 1 40); do kill -0 "$MPID" 2>/dev/null || break; sleep 0.25; done
  [ -n "${MPID:-}" ] && kill -9 "$MPID" 2>/dev/null
  while iptables -t nat -D "${RULES4_NAT[@]}" 2>/dev/null; do :; done
  while iptables -D "${RULES4_FLT[@]}" 2>/dev/null; do :; done
  while ip6tables -D "${RULES6_TCP[@]}" 2>/dev/null; do :; done
  while ip6tables -D "${RULES6_UDP[@]}" 2>/dev/null; do :; done
  left=$( (iptables-save; ip6tables-save) 2>/dev/null | grep -c "$TAG")
  echo "HELPER_RULES_LEFT=$left" >> "$SESSION/helper.log"
  chown -R "$OWNER" "$SESSION" 2>/dev/null
  echo "HELPER_DONE" >> "$SESSION/helper.log"
}
trap cleanup EXIT
trap 'exit 0' INT TERM HUP

# start mitmdump first, then add rules once it listens
PYTHONDONTWRITEBYTECODE=1 "$@" >> "$SESSION/mitmdump.log" 2>&1 &
MPID=$!
for i in $(seq 1 80); do
  kill -0 "$MPID" 2>/dev/null || { echo "HELPER_MITM_DIED" >> "$SESSION/helper.log"; exit 1; }
  (exec 3<>/dev/tcp/127.0.0.1/"$PORT") 2>/dev/null && break
  sleep 0.25
done
iptables -t nat -A "${RULES4_NAT[@]}" || { echo "HELPER_IPTABLES_FAIL" >> "$SESSION/helper.log"; exit 1; }
iptables -A "${RULES4_FLT[@]}"
ip6tables -A "${RULES6_TCP[@]}" 2>/dev/null
ip6tables -A "${RULES6_UDP[@]}" 2>/dev/null
chown -R "$OWNER" "$SESSION" 2>/dev/null
echo "HELPER_READY tag=$TAG" >> "$SESSION/helper.log"
while kill -0 "$MPID" 2>/dev/null; do
  [ -e "$STOPFILE" ] && break
  kill -0 "$TOOLPID" 2>/dev/null || break
  sleep 0.5
done
exit 0
