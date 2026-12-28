#!/bin/sh
# Create a self-signed certificate for the User's Guide hostnames.
# The certificate lives in the ps5-certs named volume, so it survives restarts.
# It is regenerated on first start, when SERVER_IP changes, or with RECREATE_CERT=1.
set -eu

CERT=/etc/nginx/certs/manuals.crt
KEY=/etc/nginx/certs/manuals.key
IP_MARKER=/etc/nginx/certs/server-ip

regenerate=0
if [ "${RECREATE_CERT:-0}" = "1" ]; then
    regenerate=1
fi

if [ -s "$CERT" ] && [ -s "$KEY" ]; then
    if [ -f "$IP_MARKER" ] && [ "$(cat "$IP_MARKER")" = "${SERVER_IP:-}" ]; then
        echo "cert: using existing $CERT"
        exit 0
    fi
    echo "cert: SERVER_IP changed or certificate marker missing, regenerating"
    regenerate=1
fi

if [ "$regenerate" = "1" ] || [ ! -s "$CERT" ] || [ ! -s "$KEY" ]; then
    mkdir -p /etc/nginx/certs

    SAN="DNS:manuals.playstation.net,DNS:manual.playstation.net,DNS:doc.dl.playstation.net"
    if echo "${SERVER_IP:-}" | grep -Eq '^([0-9]{1,3}\.){3}[0-9]{1,3}$'; then
        SAN="$SAN,IP:${SERVER_IP}"
    fi

    echo "cert: generating self-signed certificate ($SAN)"
    openssl req -x509 -newkey rsa:2048 -nodes -sha256 -days 3650 \
        -keyout "$KEY" -out "$CERT" \
        -subj "/CN=manuals.playstation.net" \
        -addext "subjectAltName=$SAN" \
        -addext "keyUsage=digitalSignature,keyEncipherment" \
        -addext "extendedKeyUsage=serverAuth" >/dev/null

    chmod 600 "$KEY"
    printf '%s\n' "${SERVER_IP:-}" > "$IP_MARKER"
fi
