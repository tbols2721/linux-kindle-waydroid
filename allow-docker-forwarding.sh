#!/usr/bin/env bash
# Let Android reach the network on a host that also runs Docker.
#
# Docker sets the iptables FORWARD policy to DROP. Waydroid accepts its bridge
# traffic in its own nftables table, but a packet must pass every table, so
# Docker's drop wins and Kindle reports no internet connection. This script
# accepts the waydroid0 bridge in DOCKER-USER, the chain Docker leaves to the
# administrator, and installs a unit that reapplies the rules when Docker starts.
set -euo pipefail

helper=/usr/local/sbin/waydroid-docker-forward
unit=/etc/systemd/system/waydroid-docker-forward.service

case ${1:-} in
    "") action=apply ;;
    --remove) action=remove ;;
    *) echo "Usage: $0 [--remove]" >&2; exit 2 ;;
esac
[[ $EUID == 0 ]] || { echo "Run with sudo." >&2; exit 1; }
command -v iptables >/dev/null || { echo "iptables is not installed." >&2; exit 1; }

if [[ $action == remove ]]; then
    systemctl disable --now waydroid-docker-forward.service 2>/dev/null || true
    rm -f -- "$unit" "$helper"
    systemctl daemon-reload
    for chain in DOCKER-USER FORWARD; do
        for dir in -i -o; do
            while iptables -D "$chain" "$dir" waydroid0 -j ACCEPT 2>/dev/null; do :; done
        done
    done
    echo "Removed the Waydroid forwarding rules."
    exit 0
fi

install -m 0755 /dev/stdin "$helper" <<'EOF'
#!/bin/sh
# Accept Waydroid's bridge ahead of Docker's FORWARD drop policy. Idempotent.
set -e
chain=DOCKER-USER
iptables -nL "$chain" >/dev/null 2>&1 || chain=FORWARD
for dir in -o -i; do
    iptables -C "$chain" "$dir" waydroid0 -j ACCEPT 2>/dev/null ||
        iptables -I "$chain" "$dir" waydroid0 -j ACCEPT
done
EOF

cat > "$unit" <<'EOF'
[Unit]
Description=Allow Waydroid traffic through Docker's FORWARD drop policy
After=docker.service
PartOf=docker.service

[Service]
Type=oneshot
RemainAfterExit=yes
ExecStart=/usr/local/sbin/waydroid-docker-forward

[Install]
WantedBy=docker.service
EOF
systemctl daemon-reload
systemctl enable --now waydroid-docker-forward.service
iptables -S DOCKER-USER 2>/dev/null || iptables -S FORWARD
echo "Waydroid can forward traffic past Docker's firewall."
