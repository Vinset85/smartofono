#!/bin/sh
# Consegna l'ultima copia di sicurezza al mini PC, e nient'altro.
#
# E' il comando obbligato della chiave SSH di Home Assistant (vedi README):
# chi ha quella chiave non puo' aprire una shell ne' leggere altri file.
#   nome                    impronta e nome dell'ultima copia
#   vc-backup-....tar.gz    il contenuto di quella copia
set -eu
cd "${CARTELLA_COPIE:-/opt/videocitofono/backups}"
richiesta="${SSH_ORIGINAL_COMMAND:-}"
if [ "$richiesta" = nome ]; then
    ultima="$(ls -1 | grep -E '^vc-backup-[0-9]{8}-[0-9]{6}\.tar\.gz$' | sort | tail -n 1)"
    [ -n "$ultima" ] || { echo "nessuna copia" >&2; exit 1; }
    exec sha256sum "$ultima"
fi
case "$richiesta" in *[!a-z0-9.-]*) richiesta= ;; esac
printf '%s' "$richiesta" | grep -Eq '^vc-backup-[0-9]{8}-[0-9]{6}\.tar\.gz$' \
    || { echo "richiesta non ammessa" >&2; exit 1; }
exec cat "$richiesta"
