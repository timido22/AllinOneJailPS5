#!/bin/sh
# End-user all-in-one entrypoint:
#   1. render dnsmasq config;
#   2. create/refresh the self-signed manuals.playstation.net certificate;
#   3. start dnsmasq + nginx + watcher via supervisord.
set -eu

is_ipv4() {
    echo "$1" | grep -Eq '^([0-9]{1,3}\.){3}[0-9]{1,3}$'
}

: "${SERVER_IP:?SERVER_IP is required}"
if ! is_ipv4 "$SERVER_IP"; then
    echo "SERVER_IP must be a plain IPv4 address, got: $SERVER_IP" >&2
    exit 1
fi

: "${UPSTREAM_DNS_1:=1.1.1.1}"
: "${UPSTREAM_DNS_2:=8.8.8.8}"
for upstream in "$UPSTREAM_DNS_1" "$UPSTREAM_DNS_2"; do
    if ! is_ipv4 "$upstream"; then
        echo "UPSTREAM_DNS_1/2 must be IPv4 addresses, got: $upstream" >&2
        exit 1
    fi
done

sed \
    -e "s|@@SERVER_IP@@|$SERVER_IP|g" \
    -e "s|@@UPSTREAM_DNS_1@@|$UPSTREAM_DNS_1|g" \
    -e "s|@@UPSTREAM_DNS_2@@|$UPSTREAM_DNS_2|g" \
    /app/dnsmasq.conf.template > /etc/dnsmasq.conf

if [ "${DNS_STRICT_OFFLINE:-0}" = "1" ]; then
    sed -i '/^server=/d' /etc/dnsmasq.conf
    echo "dnsmasq: strict offline mode, no upstream servers"
fi

echo "dnsmasq: manuals.playstation.net -> $SERVER_IP (upstreams: $UPSTREAM_DNS_1, $UPSTREAM_DNS_2; strict_offline=${DNS_STRICT_OFFLINE:-0})"

# Generate the self-signed certificate before nginx starts.
/usr/local/bin/40-generate-cert

exec supervisord -c /etc/supervisord.conf
