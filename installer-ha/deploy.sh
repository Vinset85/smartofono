#!/usr/bin/env bash
# Aggiorna il videocitofono su un Home Assistant gia' installato, dal Mac.
#
#   ./deploy.sh            aggiorna
#   ./deploy.sh --prova    dice cosa cambierebbe, senza scrivere niente
#
# Entra con la chiave SSH (SSH_KEY per usarne un'altra). Non riavvia Home Assistant e non tocca
# configuration.yaml, la dashboard e le automazioni che non sono del
# videocitofono: vedi scripts/aggiorna_ha.py. Per la prima installazione
# c'e' install.sh, per lo stack video scripts/deploy-livekit-stack.sh.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")" && pwd)"
HA="${HA_USER:-hassio}@${HA_HOST:-192.168.1.160}"
CHIAVE="${SSH_KEY:-$HOME/.ssh/id_videocitofono}"
OPZIONI=(-o StrictHostKeyChecking=accept-new)
[[ -f "$CHIAVE" ]] && OPZIONI+=(-i "$CHIAVE")
LAVORO="$(mktemp -d)"
trap 'rm -rf "$LAVORO"' EXIT

cp -R "$ROOT"/{pyscript,www,themes,packages,scripts} "$LAVORO/"
find "$LAVORO" -name __pycache__ -prune -exec rm -rf {} +
python3 "$ROOT/scripts/personalizza.py" "$LAVORO"

echo "==> Home Assistant su ${HA}"
COPYFILE_DISABLE=1 tar -C "$LAVORO" -czf - . \
  | ssh "${OPZIONI[@]}" "$HA" \
      "sudo PROVA='${1:-}' sh -c '
        export SUPERVISOR_TOKEN=\"\$(cat /run/s6/container_environment/SUPERVISOR_TOKEN)\"
        docker exec -i -e SUPERVISOR_TOKEN -e PROVA homeassistant sh -c \"
          rm -rf /tmp/vc && mkdir /tmp/vc && tar -xzf - -C /tmp/vc &&
          python3 /tmp/vc/scripts/aggiorna_ha.py \\\$PROVA; e=\\\$?
          rm -rf /tmp/vc; exit \\\$e\"'"
