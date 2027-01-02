#!/usr/bin/env bash
# Aggiornamento OTA completo del pannello Smartofono con rollback automatico.
# Lanciato dal comando MQTT autenticato `ota_update` oppure manualmente sul Pi.
set -euo pipefail

REPO_URL="${SMARTOFONO_REPO_URL:-https://github.com/Vinset85/smartofono.git}"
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

_sync_app() {
  rsync -a --delete \
    --exclude='__pycache__' \
    --exclude='data/' \
    --filter='protect assets/sfondi/***' \
    --filter='protect assets/avatars/***' \
    --exclude='config/*.bak' \
    --exclude='config/config.yaml' \
    --exclude='config/config.override.yaml' \
    "$REPO_DIR/installer-rpi/app/" "$APP_DIR/app/"
  # go2rtc.service legge la config da /var/lib/go2rtc/go2rtc.yaml
  if [[ -d /var/lib/go2rtc ]]; then
    sudo install -m 0644 "$REPO_DIR/installer-rpi/config/go2rtc.yaml" \
      /var/lib/go2rtc/go2rtc.yaml
  fi
}

if [[ ! -d "$REPO_DIR/.git" ]]; then
  git clone --depth 1 --branch "$BRANCH" "$REPO_URL" "$REPO_DIR"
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

_sync_app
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
_sync_app
sudo systemctl restart "$SERVICE"
exit 1
