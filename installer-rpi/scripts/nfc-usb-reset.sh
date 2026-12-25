#!/usr/bin/env bash
# Reset software del CH340 (PN532 USB) — solo il lettore NFC, non il touch.
# Il touch (1a86:e5e3 su usb 3-1) condivede alimentazione/hub interno: un
# unbind della porta USB padre del CH340 può far fallire l'enumerazione touch.
set -euo pipefail

MODE="${1:-recover}"
CH341_SLEEP="${CH341_SLEEP:-2}"
WAIT_TTY_SEC="${WAIT_TTY_SEC:-50}"

log() { echo "[nfc-usb-reset] $*"; }

wait_ch340_tty() {
  local i
  for ((i = 1; i <= WAIT_TTY_SEC; i++)); do
    if lsusb -d 1a86:7523 >/dev/null 2>&1; then
      return 0
    fi
    sleep 1
  done
  return 1
}

find_ch340_usb_id() {
  local d v p
  for d in /sys/bus/usb/devices/*; do
    [[ -f "${d}/idVendor" && -f "${d}/idProduct" ]] || continue
    v=$(<"${d}/idVendor")
    p=$(<"${d}/idProduct")
    if [[ "${v}" == "1a86" && "${p}" == "7523" ]]; then
      basename "${d}"
      return 0
    fi
  done
  return 1
}

find_ch340_dwc3() {
  local id path base
  id=$(find_ch340_usb_id) || return 1
  path=$(readlink -f "/sys/bus/usb/devices/${id}") || return 1
  while [[ -n "${path}" && "${path}" != "/" ]]; do
    base=$(basename "${path}")
    if [[ "${base}" == *.usb ]]; then
      echo "${base}"
      return 0
    fi
    path=$(dirname "${path}")
  done
  return 1
}

dwc3_has_touch() {
  local dev="$1" d v p
  [[ -n "${dev}" && -d "/sys/bus/platform/drivers/dwc3/${dev}" ]] || return 1
  while IFS= read -r d; do
    [[ -f "${d}/idVendor" && -f "${d}/idProduct" ]] || continue
    v=$(<"${d}/idVendor")
    p=$(<"${d}/idProduct")
    if [[ "${v}" == "1a86" && "${p}" == "e5e3" ]]; then
      return 0
    fi
  done < <(find "/sys/bus/platform/drivers/dwc3/${dev}" -maxdepth 6 -type d 2>/dev/null)
  return 1
}

# Reset DWC3 del solo controller del CH340 (1f00200000.usb).
# Equivalente software dello stacco USB: il PN532 perde HSU appeso.
# Non tocca 1f00300000.usb (touch).
dwc3_reset_ch340_controller() {
  local dev i
  dev=$(find_ch340_dwc3) || {
    if [[ -d /sys/bus/platform/drivers/dwc3/1f00200000.usb ]]; then
      dev="1f00200000.usb"
    else
      return 1
    fi
  }
  if [[ "${dev}" == "1f00300000.usb" ]] || dwc3_has_touch "${dev}"; then
    log "dwc3 ${dev} ha il touch — skip"
    return 1
  fi
  if [[ ! -w /sys/bus/platform/drivers/dwc3/unbind ]]; then
    return 1
  fi
  log "dwc3 unbind/bind ${dev} (controller CH340)"
  echo "${dev}" > /sys/bus/platform/drivers/dwc3/unbind 2>/dev/null || true
  sleep 2
  echo "${dev}" > /sys/bus/platform/drivers/dwc3/bind 2>/dev/null || true
  for ((i = 1; i <= 8; i++)); do
    if [[ -e /sys/bus/platform/drivers/dwc3/${dev} ]] && lsusb -d 1a86:7523 >/dev/null 2>&1; then
      sleep 1
      return 0
    fi
    if [[ ! -e /sys/bus/platform/drivers/dwc3/${dev} ]]; then
      echo "${dev}" > /sys/bus/platform/drivers/dwc3/bind 2>/dev/null || true
    fi
    sleep 1
  done
  [[ -e /sys/bus/platform/drivers/dwc3/${dev} ]] || \
    echo "${dev}" > /sys/bus/platform/drivers/dwc3/bind 2>/dev/null || true
  lsusb -d 1a86:7523 >/dev/null 2>&1
}

# Reset leggero: solo CH340 (mai unbind della porta USB padre del device).
usb_reset_ch340() {
  local id devpath
  id=$(find_ch340_usb_id) || return 1
  log "reset CH340 (${id})"

  if command -v usbreset >/dev/null 2>&1; then
    devpath=$(lsusb -d 1a86:7523 | awk '{printf "/dev/bus/usb/%s/%s", $2, $4}' | tr -d ':')
    if [[ -n "${devpath}" && -e "${devpath}" ]]; then
      log "usbreset ${devpath}"
      usbreset "${devpath}" 2>/dev/null || true
      sleep 2
    fi
  fi

  if [[ -w /sys/bus/usb/drivers/ch341/unbind && -d /sys/bus/usb/devices/${id}:1.0 ]]; then
    log "ch341 unbind/bind ${id}:1.0"
    echo "${id}:1.0" > /sys/bus/usb/drivers/ch341/unbind 2>/dev/null || true
    sleep "${CH341_SLEEP}"
    echo "${id}:1.0" > /sys/bus/usb/drivers/ch341/bind 2>/dev/null || true
    sleep 3
  fi

  return 0
}

disable_ch340_autosuspend() {
  local d v p ctrl auto
  for d in /sys/bus/usb/devices/*; do
    [[ -f "${d}/idVendor" && -f "${d}/idProduct" ]] || continue
    v=$(<"${d}/idVendor")
    p=$(<"${d}/idProduct")
    if [[ "${v}" == "1a86" && "${p}" == "7523" ]]; then
      ctrl="${d}/power/control"
      auto="${d}/power/autosuspend"
      if [[ -w "${ctrl}" ]]; then
        echo on >"${ctrl}" 2>/dev/null || true
      fi
      if [[ -w "${auto}" ]]; then
        echo -1 >"${auto}" 2>/dev/null || true
      fi
      log "autosuspend CH340 disabilitato ($(basename "${d}"))"
      return 0
    fi
  done
  return 1
}

if ! wait_ch340_tty; then
  log "CH340 assente — skip reset NFC"
  exit 0
fi

case "${MODE}" in
  power|hard)
    # Mai VBUS (GPIO42): e' condiviso col touch. Solo DWC3 del bus CH340.
    dwc3_reset_ch340_controller || usb_reset_ch340 || true
    ;;
  *)
    usb_reset_ch340 || log "reset CH340 non riuscito (continuo)"
    ;;
esac

if ! wait_ch340_tty; then
  log "CH340 non tornato"
  exit 0
fi

# Non toccare il touch e non pulse DTR (tiene il PN532 in reset).
disable_ch340_autosuspend || true
log "ok (${MODE})"
exit 0
