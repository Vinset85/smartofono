#!/usr/bin/env bash
# Migra lo stack LiveKit dai 5 container manuali all'add-on Supervisor locale
# `local_smartofono_livekit` (elimina l'avviso "Sistema non supportato").
#
# Rollback in caso di problemi:
#   ssh hassio@192.168.1.160 "sudo sh -c 'ha addons stop local_smartofono_livekit; /addons/livekit-backup-20270102/start.sh'"
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
HA="${HA_USER:-hassio}@${HA_HOST:-192.168.1.160}"
CHIAVE="${SSH_KEY:-$HOME/.ssh/id_videocitofono}"
OPZIONI=(-o StrictHostKeyChecking=accept-new)
[[ -f "$CHIAVE" ]] && OPZIONI+=(-i "$CHIAVE")

LAVORO="$(mktemp -d)"
trap 'rm -rf "$LAVORO"' EXIT

mkdir -p "$LAVORO/addon/token_issuer" "$LAVORO/addon/templates"
cp "$ROOT/../smartofono_livekit"/{config.yaml,Dockerfile,run.sh} "$LAVORO/addon/"
cp "$ROOT/../smartofono_livekit/token_issuer"/{issuer.py,requirements.txt} "$LAVORO/addon/token_issuer/"
cp "$ROOT/../smartofono_livekit/templates"/{livekit.yaml,egress.yaml,Caddyfile} "$LAVORO/addon/templates/"

DOMAIN="$(python3 -c '
import json, pathlib
p = pathlib.Path("'"$ROOT"'/personale.json")
d = json.loads(p.read_text()) if p.exists() else {}
print(d.get("casa-esempio.duckdns.org", d.get("dominio", "")))
')"

echo "==> [1/4] Copia add-on in /addons/smartofono_livekit su ${HA}"
COPYFILE_DISABLE=1 tar -C "$LAVORO/addon" -czf - . \
  | ssh "${OPZIONI[@]}" "$HA" 'sudo sh -c "rm -rf /addons/smartofono_livekit && mkdir -p /addons/smartofono_livekit && tar -xzf - -C /addons/smartofono_livekit && chmod +x /addons/smartofono_livekit/run.sh"'

echo "==> [2/4] Ricarica store Supervisor e build add-on local_smartofono_livekit"
ssh "${OPZIONI[@]}" "$HA" "sudo env DOMAIN='${DOMAIN}' sh -s" <<'REMOTO'
set -eu
TOK="$(cat /run/s6/container_environment/SUPERVISOR_TOKEN)"
sup() {
  local method="$1" path="$2" body="${3:-}"
  if [ -n "$body" ]; then
    curl -fsS -X "$method" -H "Authorization: Bearer $TOK" -H "Content-Type: application/json" -d "$body" "http://supervisor${path}"
  else
    curl -fsS -X "$method" -H "Authorization: Bearer $TOK" "http://supervisor${path}"
  fi
}

sup POST /store/reload >/dev/null
sleep 2

# Installa o ricostruisce
INSTALLED="$(sup GET /addons/local_smartofono_livekit/info | python3 -c 'import json,sys; d=json.load(sys.stdin).get("data",{}); print("1" if d.get("version") else "0")')"
if [ "$INSTALLED" = "1" ]; then
  echo "    add-on gia' installato -> rebuild"
  sup POST /addons/local_smartofono_livekit/rebuild >/dev/null
else
  echo "    installazione nuovo add-on (build immagine, ~2-3 min)..."
  sup POST /addons/local_smartofono_livekit/install >/dev/null
fi

# Carica i segreti esistenti da /addons/livekit/.secrets per transizione trasparente
LIVEKIT_API_KEY="videocitofono"
LIVEKIT_API_SECRET=""
TOKEN_ISSUER_SECRET=""
EGRESS_SECRET=""
if [ -f /addons/livekit/.secrets ]; then
  . /addons/livekit/.secrets
fi

OPTS="$(DOMAIN="$DOMAIN" LIVEKIT_API_KEY="$LIVEKIT_API_KEY" LIVEKIT_API_SECRET="$LIVEKIT_API_SECRET" TOKEN_ISSUER_SECRET="$TOKEN_ISSUER_SECRET" EGRESS_SECRET="$EGRESS_SECRET" python3 -c '
import json, os
print(json.dumps({"options": {
  "domain": os.environ.get("DOMAIN", ""),
  "ha_lan_ip": "192.168.1.160",
  "rpi_lan_ip": "192.168.1.185",
  "livekit_api_key": os.environ.get("LIVEKIT_API_KEY", "videocitofono"),
  "livekit_api_secret": os.environ.get("LIVEKIT_API_SECRET", ""),
  "token_issuer_secret": os.environ.get("TOKEN_ISSUER_SECRET", ""),
  "egress_secret": os.environ.get("EGRESS_SECRET", ""),
  "egress_enabled": True,
}}))
')"

sup POST /addons/local_smartofono_livekit/options "$OPTS" >/dev/null
sup POST /addons/local_smartofono_livekit/options '{"boot":"auto","watchdog":true}' >/dev/null 2>&1 || true

echo "==> [3/4] Rimozione vecchi container manuali e avvio add-on"
docker rm -f livekit livekit-egress livekit-redis livekit-caddy livekit-token-issuer 2>/dev/null || true
sup POST /addons/local_smartofono_livekit/start >/dev/null
REMOTO

echo "==> [4/4] Verifica servizi e stato Supervisor"
ssh "${OPZIONI[@]}" "$HA" 'sudo sh -c "
  sleep 8
  curl -fsS http://127.0.0.1:8081/health && echo
  curl -fsS -o /dev/null -w \"livekit %{http_code}\n\" http://127.0.0.1:7880/
  curl -fsSk https://127.0.0.1/livekit-token/health && echo
  TOK=\$(cat /run/s6/container_environment/SUPERVISOR_TOKEN)
  curl -fsS -H \"Authorization: Bearer \$TOK\" http://supervisor/supervisor/info | python3 -c \"import json,sys; d=json.load(sys.stdin)[\\\"data\\\"]; print(\\\"supervisor supported=\\\", d.get(\\\"supported\\\"), \\\"healthy=\\\", d.get(\\\"healthy\\\"))\"
"'
