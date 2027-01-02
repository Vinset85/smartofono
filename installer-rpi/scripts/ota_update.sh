#!/usr/bin/env bash
# Aggiornamento OTA del pannello Smartofono con rollback automatico.
# Lanciato dal comando MQTT autenticato `ota_update` oppure manualmente sul Pi.
set -euo pipefail

REPO_DIR="${SMARTOFONO_REPO_DIR:-/opt/videocitofono-src}"
APP_DIR="${SMARTOFONO_APP_DIR:-/opt/videocitofono}"
BRANCH="${1:-main}"
SERVICE="${SMARTOFONO_SERVICE:-videocitofono.service}"
LOCK_FILE="/tmp/smartofono-ota.lock"

# Consenti solo nomi branch sicuri
if [[ ! "$BRANCH" =~ ^[A-Za-z0-9._/-]+$ ]]; then
  echo "Branch non valido: $BRANCH" >&2
  exit 2
fi

exec 9>"$LOCK_FILE"
if ! flock -n 9; then
  echo "Aggiornamento OTA già in corso" >&2
  exit 0
fi

if [[ ! -d "$REPO_DIR/.git" ]]; then
  echo "Repository sorgente non trovato in $REPO_DIR" >&2
  exit 1
fi

cd "$REPO_DIR"
PREV_COMMIT="$(git rev-parse HEAD)"

git fetch --quiet origin "$BRANCH"
git checkout --quiet "$BRANCH"
git reset --hard --quiet "origin/$BRANCH"
NEW_COMMIT="$(git rev-parse HEAD)"

if [[ "$PREV_COMMIT" == "$NEW_COMMIT" ]]; then
  echo "Già aggiornato ($NEW_COMMIT)"
  exit 0
fi

cp -f "$REPO_DIR/installer-rpi/app/main.py" "$APP_DIR/main.py"
if [[ -f "$REPO_DIR/installer-rpi/app/videocitofono.kv" ]]; then
  cp -f "$REPO_DIR/installer-rpi/app/videocitofono.kv" "$APP_DIR/videocitofono.kv"
fi

sudo systemctl restart "$SERVICE"

# Verifica salute entro 20 secondi, altrimenti rollback automatico
for _ in $(seq 1 10); do
  sleep 2
  if systemctl is-active --quiet "$SERVICE"; then
    echo "OTA completato: $PREV_COMMIT -> $NEW_COMMIT"
    exit 0
  fi
done

echo "Servizio non attivo dopo OTA, rollback a $PREV_COMMIT" >&2
git reset --hard --quiet "$PREV_COMMIT"
cp -f "$REPO_DIR/installer-rpi/app/main.py" "$APP_DIR/main.py"
if [[ -f "$REPO_DIR/installer-rpi/app/videocitofono.kv" ]]; then
  cp -f "$REPO_DIR/installer-rpi/app/videocitofono.kv" "$APP_DIR/videocitofono.kv"
fi
sudo systemctl restart "$SERVICE"
exit 1
