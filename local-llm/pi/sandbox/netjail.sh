#!/bin/sh
# Runs inside pasta's network namespace (as namespace root) before bwrap.
# The namespace uses the fake 192.0.2.0/24 (TEST-NET-1), so the real LAN subnet is not
# connected; these routes make every private/LAN/link-local/CGNAT range unreachable.
# 127.0.0.1 here is the namespace's own loopback, and pasta forwards no ports to the host.
set -e
for net in 10.0.0.0/8 172.16.0.0/12 192.168.0.0/16 100.64.0.0/10 169.254.0.0/16 198.18.0.0/15 224.0.0.0/4 240.0.0.0/4 0.0.0.0/8; do
	ip route add unreachable "$net" 2>/dev/null || true
done
exec "$@"
