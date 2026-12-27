#!/usr/bin/env bash
# Installa o aggiorna lo stack video (LiveKit, egress, token issuer, Caddy)
# sull'host di Home Assistant. Ferma le chiamate per una ventina di secondi.
#
#   ./scripts/deploy-livekit-stack.sh
#   HA_HOST=192.168.0.10 ./scripts/deploy-livekit-stack.sh
#
# Prerequisiti: addon "Advanced SSH & Web Terminal" con la chiave pubblica di
# questo Mac, certificati in /ssl, porte inoltrate sul router (vedi
# livekit/README.md) e i segreti in /addons/livekit/.secrets sull'host
# (modello: livekit/.secrets.example). Le card si aggiornano con ../deploy.sh.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
HA="${HA_USER:-hassio}@${HA_HOST:-192.168.1.160}"
CHIAVE="${SSH_KEY:-$HOME/.ssh/id_videocitofono}"
OPZIONI=(-o StrictHostKeyChecking=accept-new)
[[ -f "$CHIAVE" ]] && OPZIONI+=(-i "$CHIAVE")
LAVORO="$(mktemp -d)"
trap 'rm -rf "$LAVORO"' EXIT

cp -R "$ROOT/livekit" "$LAVORO/"
rm -f "$LAVORO/livekit/.secrets"
python3 "$ROOT/scripts/personalizza.py" "$LAVORO"

echo "==> [1/3] copia su ${HA}"
COPYFILE_DISABLE=1 tar -C "$LAVORO/livekit" -czf - . \
  | ssh "${OPZIONI[@]}" "$HA" 'rm -rf /tmp/livekit && mkdir /tmp/livekit && tar -xzf - -C /tmp/livekit'

echo "==> [2/3] configurazione e avvio"
ssh "${OPZIONI[@]}" "$HA" 'sudo sh -s' <<'REMOTO'
set -eu
trap 'rm -rf /tmp/livekit' EXIT
VISTA=/addons/livekit
HOST=/mnt/data/supervisor/addons/local/livekit
mkdir -p "$VISTA"
if [ ! -f "$VISTA/.secrets" ]; then
    echo "ERRORE: manca $VISTA/.secrets (modello: $VISTA/.secrets.example)" >&2
    cp /tmp/livekit/.secrets.example "$VISTA/"
    exit 1
fi
. "$VISTA/.secrets"
: "${LIVEKIT_API_SECRET:?manca in .secrets}"

# La chiave vera entra solo qui: nel repo c'e' il segnaposto, e copiarlo
# cosi' com'e' farebbe rifiutare ogni chiamata.
for f in livekit.yaml egress.yaml; do
    printf 's|SOSTITUISCI_CON_IL_TUO_LIVEKIT_API_SECRET|%s|\n' "$LIVEKIT_API_SECRET" \
        | sed -i -f /dev/stdin "/tmp/livekit/$f"
    if grep -q SOSTITUISCI "/tmp/livekit/$f"; then
        echo "ERRORE: chiave non inserita in $f" >&2
        exit 1
    fi
done
cp -r /tmp/livekit/. "$VISTA/"
chmod 640 "$VISTA/livekit.yaml" "$VISTA/egress.yaml"
chmod +x "$VISTA/start.sh" "$VISTA/restart-issuer.sh"

# Il demone docker risolve i bind mount sul filesystem dell'HOST, che l'addon
# SSH non vede: un `cp` diretto creerebbe la cartella nel contenitore, e docker
# monterebbe directory vuote al posto dei file. Serve un contenitore di passaggio.
# 640 e gruppo root: l'egress gira come uid 1001, gid 0.
tar -C "$VISTA" -cf - livekit.yaml egress.yaml Caddyfile \
  | docker run --rm -i -v "$HOST:/t" alpine sh -c '
        cd /t && rm -rf livekit.yaml egress.yaml Caddyfile && tar -xf - &&
        chown 0:0 livekit.yaml egress.yaml Caddyfile &&
        chmod 640 livekit.yaml egress.yaml && chmod 644 Caddyfile'

"$VISTA/start.sh"
REMOTO

echo "==> [3/3] verifica"
ssh "${OPZIONI[@]}" "$HA" 'sleep 5
curl -fsS http://127.0.0.1:8081/health && echo
curl -fsS -o /dev/null -w "livekit %{http_code}\n" http://127.0.0.1:7880/
curl -fsSk https://127.0.0.1/livekit-token/health && echo'
