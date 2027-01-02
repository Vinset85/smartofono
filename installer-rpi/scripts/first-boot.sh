#!/usr/bin/env bash
# Script first-boot per Raspberry Pi Imager (provisioning automatico zero-touch).
# Clona il repository Smartofono, esegue install.sh e avvia pannello + pairing.
set -euo pipefail

APP_USER="${APP_USER:-vinset}"
REPO_URL="${SMARTOFONO_REPO_URL:-https://github.com/Vinset85/smartofono.git}"
REPO_DIR="${SMARTOFONO_REPO_DIR:-/opt/videocitofono-src}"
STAMP="/opt/videocitofono/.first-boot-done"

if [[ -f "$STAMP" ]]; then
  echo "First-boot già completato."
  exit 0
fi

export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y -qq git ca-certificates avahi-daemon

if [[ ! -d "$REPO_DIR/.git" ]]; then
  git clone --depth 1 "$REPO_URL" "$REPO_DIR"
fi
chown -R "$APP_USER:$APP_USER" "$REPO_DIR"

su - "$APP_USER" -c "cd '$REPO_DIR/installer-rpi' && ./scripts/install.sh"

systemctl enable --now avahi-daemon.service
systemctl enable --now smartofono-pairing.service
systemctl enable --now videocitofono.service

touch "$STAMP"
echo "Smartofono pronto: apri Home Assistant e inserisci il codice a 6 cifre mostrato a schermo."
