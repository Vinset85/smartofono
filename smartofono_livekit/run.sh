#!/usr/bin/env bash
set -euo pipefail

OPTIONS="/data/options.json"
GEN_SECRETS="/data/generated_secrets.env"

opt() {
  jq -r ".$1 // empty" "$OPTIONS" 2>/dev/null || true
}

DOMAIN="$(opt domain)"
HA_LAN_IP="$(opt ha_lan_ip)"
RPI_LAN_IP="$(opt rpi_lan_ip)"
LIVEKIT_API_KEY="$(opt livekit_api_key)"
LIVEKIT_API_SECRET="$(opt livekit_api_secret)"
TOKEN_ISSUER_SECRET="$(opt token_issuer_secret)"
EGRESS_SECRET="$(opt egress_secret)"
EGRESS_ENABLED="$(jq -r 'if .egress_enabled == false then "0" else "1" end' "$OPTIONS" 2>/dev/null || echo 1)"

if [ -z "$HA_LAN_IP" ]; then
  HA_LAN_IP="$(hostname -I 2>/dev/null | awk '{print $1}')"
fi
HA_LAN_IP="${HA_LAN_IP:-127.0.0.1}"
RPI_LAN_IP="${RPI_LAN_IP:-smartofono.local}"
LIVEKIT_API_KEY="${LIVEKIT_API_KEY:-videocitofono}"

# Genera automaticamente i segreti se lasciati vuoti (plug & play)
if [ -f "$GEN_SECRETS" ]; then
  # shellcheck disable=SC1090
  . "$GEN_SECRETS"
fi
touch "$GEN_SECRETS"
chmod 600 "$GEN_SECRETS"

gen_hex() {
  python3 -c 'import secrets; print(secrets.token_hex(32))'
}

if [ -z "$LIVEKIT_API_SECRET" ]; then
  LIVEKIT_API_SECRET="${GEN_LIVEKIT_API_SECRET:-$(gen_hex)}"
  grep -q '^GEN_LIVEKIT_API_SECRET=' "$GEN_SECRETS" || echo "GEN_LIVEKIT_API_SECRET=$LIVEKIT_API_SECRET" >> "$GEN_SECRETS"
fi
if [ -z "$TOKEN_ISSUER_SECRET" ]; then
  TOKEN_ISSUER_SECRET="${GEN_TOKEN_ISSUER_SECRET:-$(gen_hex)}"
  grep -q '^GEN_TOKEN_ISSUER_SECRET=' "$GEN_SECRETS" || echo "GEN_TOKEN_ISSUER_SECRET=$TOKEN_ISSUER_SECRET" >> "$GEN_SECRETS"
fi
if [ -z "$EGRESS_SECRET" ]; then
  EGRESS_SECRET="${GEN_EGRESS_SECRET:-$(gen_hex)}"
  grep -q '^GEN_EGRESS_SECRET=' "$GEN_SECRETS" || echo "GEN_EGRESS_SECRET=$EGRESS_SECRET" >> "$GEN_SECRETS"
fi

# Cartella registrazioni MP4 in /homeassistant/www/videocitofono -> /out
REC_DIR="/homeassistant/www/videocitofono"
mkdir -p "$REC_DIR"
chmod 775 "$REC_DIR" || true
rm -rf /out
ln -s "$REC_DIR" /out

# Condivide il token_secret con l'integrazione HA (zero copia-incolla)
TOKEN_ISSUER_SECRET="$TOKEN_ISSUER_SECRET" DOMAIN="$DOMAIN" python3 -c '
import json, os, pathlib
p = pathlib.Path("/homeassistant/.smartofono_livekit.json")
p.write_text(json.dumps({
    "token_secret": os.environ.get("TOKEN_ISSUER_SECRET", ""),
    "domain": os.environ.get("DOMAIN", ""),
}, indent=2) + "\n", encoding="utf-8")
os.chmod(p, 0o600)
' || true

# Render config runtime in /tmp/lk
mkdir -p /tmp/lk
sed \
  -e "s|SOSTITUISCI_CON_IL_TUO_LIVEKIT_API_SECRET|${LIVEKIT_API_SECRET}|g" \
  -e "s|casa-esempio.duckdns.org|${DOMAIN}|g" \
  -e "s|192.168.1.160|${HA_LAN_IP}|g" \
  /app/templates/livekit.yaml > /tmp/lk/livekit.yaml

sed \
  -e "s|SOSTITUISCI_CON_IL_TUO_LIVEKIT_API_SECRET|${LIVEKIT_API_SECRET}|g" \
  /app/templates/egress.yaml > /tmp/lk/egress.yaml

sed \
  -e "s|casa-esempio.duckdns.org|${DOMAIN}|g" \
  -e "s|192.168.1.185|${RPI_LAN_IP}|g" \
  /app/templates/Caddyfile > /tmp/lk/Caddyfile

PIDS=()
cleanup() {
  echo "==> Arresto stack Smartofono LiveKit..."
  for pid in "${PIDS[@]:-}"; do
    kill "$pid" 2>/dev/null || true
  done
  wait 2>/dev/null || true
}
trap cleanup TERM INT EXIT

echo "==> [1/5] Avvio redis-server (127.0.0.1:6379)"
redis-server --bind 127.0.0.1 --port 6379 --save '' --appendonly no --daemonize no &
PIDS+=($!)

for _ in $(seq 1 30); do
  if redis-cli -h 127.0.0.1 ping 2>/dev/null | grep -q PONG; then
    echo "    redis -> PONG"
    break
  fi
  sleep 0.5
done

echo "==> [2/5] Avvio livekit-server (:7880)"
/usr/local/bin/livekit-server --config /tmp/lk/livekit.yaml &
PIDS+=($!)
sleep 2

if [ "$EGRESS_ENABLED" = "1" ]; then
  echo "==> [3/5] Avvio livekit-egress"
  EGRESS_BIN="$(command -v egress || echo /bin/egress)"
  EGRESS_CONFIG_FILE=/tmp/lk/egress.yaml "$EGRESS_BIN" &
  PIDS+=($!)
else
  echo "==> [3/5] livekit-egress disabilitato"
fi

echo "==> [4/5] Avvio token-issuer (:8081)"
LIVEKIT_API_KEY="$LIVEKIT_API_KEY" \
LIVEKIT_API_SECRET="$LIVEKIT_API_SECRET" \
LIVEKIT_HOST="${DOMAIN:+wss://${DOMAIN}/livekit}" \
LIVEKIT_HOST_LAN="ws://${HA_LAN_IP}:7880" \
LIVEKIT_INTERNAL_URL="http://127.0.0.1:7880" \
EGRESS_ENABLED="$EGRESS_ENABLED" \
EGRESS_SECRET="$EGRESS_SECRET" \
EGRESS_OUT_DIR="/out" \
TOKEN_ISSUER_SECRET="$TOKEN_ISSUER_SECRET" \
TOKEN_ISSUER_PORT="8081" \
  /app/venv/bin/uvicorn issuer:app --app-dir /app --host 0.0.0.0 --port 8081 &
PIDS+=($!)

echo "==> [5/5] Avvio Caddy edge (:443)"
/usr/local/bin/caddy run --config /tmp/lk/Caddyfile --adapter caddyfile &
PIDS+=($!)

# Attendi che uno dei processi termini; se uno cade, Supervisor riavvia l'addon
wait -n "${PIDS[@]}"
exit $?
