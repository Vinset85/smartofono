#!/usr/bin/env python3
"""Integra chiavi mancanti in config.yaml da config.example.yaml.

Eseguito da systemd ExecStartPre prima di ogni avvio app: aggiunge solo
le chiavi presenti nell'esempio versionato ma assenti in config.yaml,
senza sovrascrivere valori già impostati localmente.

Poi applica config.override.yaml con deep merge (override vince).

Preserva da config.yaml esistente:
  home_assistant.token
  mqtt.cmd_secret

Non elimina config.override.yaml dopo l'esecuzione.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

try:
    import yaml
except ImportError:
    print("restore_config_defaults: PyYAML mancante", file=sys.stderr)
    sys.exit(1)

APP_CONFIG = Path("/opt/videocitofono/app/config")
EXAMPLE = APP_CONFIG / "config.example.yaml"
TARGET = APP_CONFIG / "config.yaml"
OVERRIDE = APP_CONFIG / "config.override.yaml"


def _load(path: Path) -> dict:
    """Legge lo YAML; se e' rovinato avvisa e ripiega su `.bak`, mai errore."""
    for p in (path, path.with_name(path.name + ".bak")):
        if not p.is_file():
            continue
        try:
            with open(p, encoding="utf-8") as f:
                dati = yaml.safe_load(f)
        except Exception as e:
            print(f"restore_config_defaults: {p} illeggibile: {e}", file=sys.stderr)
            continue
        if isinstance(dati, dict) and dati:
            return dati
    return {}


def _scrivi(path: Path, testo: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    try:
        modo = path.stat().st_mode & 0o777
    except OSError:
        modo = 0o600
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, modo)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(testo)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def _deep_merge(base: dict, override: dict) -> dict:
    out = dict(base)
    for k, v in (override or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def _merge_missing_keys(base: dict, template: dict) -> dict:
    """Aggiunge a base solo le chiavi mancanti da template (ricorsivo)."""
    out = dict(base)
    for k, v in (template or {}).items():
        if k not in out:
            out[k] = v
        elif isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge_missing_keys(out[k], v)
    return out


def main() -> int:
    if not EXAMPLE.is_file():
        print(f"restore_config_defaults: manca {EXAMPLE}", file=sys.stderr)
        return 1

    existing = _load(TARGET)
    defaults = _load(EXAMPLE)
    if not existing:
        existing = dict(defaults)

    merged = _merge_missing_keys(existing, defaults)
    override = _load(OVERRIDE)
    result = _deep_merge(merged, override)

    token = (existing.get("home_assistant") or {}).get("token")
    if token:
        ha = dict(result.get("home_assistant") or {})
        ha["token"] = token
        result["home_assistant"] = ha

    cmd_secret = (existing.get("mqtt") or {}).get("cmd_secret")
    if cmd_secret:
        mqtt = dict(result.get("mqtt") or {})
        mqtt["cmd_secret"] = cmd_secret
        result["mqtt"] = mqtt

    APP_CONFIG.mkdir(parents=True, exist_ok=True)
    testo = yaml.safe_dump(result, allow_unicode=True, sort_keys=False)
    _scrivi(TARGET, testo)
    _scrivi(TARGET.with_name(TARGET.name + ".bak"), testo)

    added = sorted(set(defaults.keys()) - set(existing.keys()))
    print(
        f"restore_config_defaults: {TARGET} merge-only "
        f"({len(added)} sezioni top-level aggiunte: {', '.join(added) or '-'}), "
        f"override={'si' if override else 'no'}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
