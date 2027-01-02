#!/usr/bin/env python3
"""Server HTTP locale di pairing zero-touch per Smartofono (porta 8765).

Genera un codice monouso a 6 cifre (valido 10 minuti, anti-brute-force) e
consente all'integrazione Home Assistant di inviare in un clic i parametri
MQTT, cmd_secret e LiveKit al Raspberry Pi senza modifiche manuali.
"""
from __future__ import annotations

import hmac
import json
import os
import secrets
import stat
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

DEFAULT_PORT = 8765
CODE_TTL_SECONDS = 600
MAX_FAILED_ATTEMPTS = 5
DEFAULT_CONFIG_PATH = Path(
    os.environ.get("SMARTOFONO_CONFIG_PATH", "/opt/videocitofono/config.json")
)


class PairingState:
    """Stato thread-safe del pairing con codice monouso e anti-brute-force."""

    def __init__(
        self,
        config_path: Path = DEFAULT_CONFIG_PATH,
        ttl_seconds: int = CODE_TTL_SECONDS,
        max_attempts: int = MAX_FAILED_ATTEMPTS,
        restart_cmd: list[str] | None = None,
    ) -> None:
        self.config_path = Path(config_path)
        self.ttl_seconds = ttl_seconds
        self.max_attempts = max_attempts
        self.restart_cmd = restart_cmd
        self._lock = threading.Lock()
        self._code: str = ""
        self._expires_at: float = 0.0
        self._failed_attempts: int = 0
        self._paired: bool = False
        self.regenerate_code()

    @property
    def code(self) -> str:
        with self._lock:
            return self._code

    def regenerate_code(self) -> str:
        with self._lock:
            self._code = f"{secrets.randbelow(1_000_000):06d}"
            self._expires_at = time.monotonic() + self.ttl_seconds
            self._failed_attempts = 0
            self._paired = False
            return self._code

    def status(self) -> dict[str, Any]:
        with self._lock:
            now = time.monotonic()
            return {
                "paired": self._paired,
                "active": (not self._paired)
                and (now < self._expires_at)
                and (self._failed_attempts < self.max_attempts),
                "expires_in": max(0, int(self._expires_at - now)),
            }

    def claim(self, payload: dict[str, Any]) -> tuple[int, dict[str, Any]]:
        """Valida il codice di pairing e salva la configurazione in modo atomico."""
        code = str(payload.get("code", "")).strip()
        with self._lock:
            if self._paired:
                return 409, {"ok": False, "error": "already_paired"}
            if self._failed_attempts >= self.max_attempts:
                return 429, {"ok": False, "error": "too_many_attempts"}
            if time.monotonic() >= self._expires_at:
                return 410, {"ok": False, "error": "code_expired"}
            if not code or not hmac.compare_digest(code, self._code):
                self._failed_attempts += 1
                return 403, {"ok": False, "error": "invalid_code"}

            self._apply_config(payload)
            self._paired = True
            self._code = ""

        if self.restart_cmd:
            try:
                subprocess.Popen(
                    self.restart_cmd,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            except OSError:
                pass

        return 200, {"ok": True, "paired": True}

    def _apply_config(self, payload: dict[str, Any]) -> None:
        current: dict[str, Any] = {}
        if self.config_path.exists():
            try:
                current = json.loads(self.config_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                current = {}

        mqtt_cfg = dict(current.get("mqtt") or {})
        for src, dst in (
            ("mqtt_host", "host"),
            ("mqtt_port", "port"),
            ("mqtt_user", "username"),
            ("mqtt_password", "password"),
            ("mqtt_prefix", "prefix"),
            ("cmd_secret", "cmd_secret"),
        ):
            val = payload.get(src)
            if val not in (None, ""):
                mqtt_cfg[dst] = val
        current["mqtt"] = mqtt_cfg

        lk_cfg = dict(current.get("livekit") or {})
        for src, dst in (
            ("token_url", "token_url"),
            ("token_secret", "token_secret"),
        ):
            val = payload.get(src)
            if val not in (None, ""):
                lk_cfg[dst] = val
        if lk_cfg:
            current["livekit"] = lk_cfg

        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(
            dir=str(self.config_path.parent), prefix=".config.", suffix=".tmp"
        )
        try:
            os.fchmod(fd, stat.S_IRUSR | stat.S_IWUSR)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(current, fh, indent=2, ensure_ascii=False)
                fh.write("\n")
            os.replace(tmp_name, self.config_path)
            os.chmod(self.config_path, stat.S_IRUSR | stat.S_IWUSR)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise


def make_handler(state: PairingState) -> type[BaseHTTPRequestHandler]:
    class PairingHandler(BaseHTTPRequestHandler):
        def _send_json(self, code: int, body: dict[str, Any]) -> None:
            raw = json.dumps(body).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:  # noqa: N802
            if self.path == "/pairing/status":
                self._send_json(200, state.status())
                return
            self._send_json(404, {"ok": False, "error": "not_found"})

        def do_POST(self) -> None:  # noqa: N802
            if self.path != "/pairing/claim":
                self._send_json(404, {"ok": False, "error": "not_found"})
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                self._send_json(400, {"ok": False, "error": "invalid_length"})
                return
            if length <= 0 or length > 16384:
                self._send_json(400, {"ok": False, "error": "invalid_body"})
                return
            try:
                payload = json.loads(self.rfile.read(length).decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                self._send_json(400, {"ok": False, "error": "invalid_json"})
                return
            if not isinstance(payload, dict):
                self._send_json(400, {"ok": False, "error": "invalid_json"})
                return
            status_code, resp = state.claim(payload)
            self._send_json(status_code, resp)

        def log_message(self, fmt: str, *args: Any) -> None:
            return

    return PairingHandler


def main() -> int:
    port = int(os.environ.get("SMARTOFONO_PAIRING_PORT", str(DEFAULT_PORT)))
    restart = ["sudo", "systemctl", "restart", "videocitofono.service"]
    state = PairingState(restart_cmd=restart)
    server = ThreadingHTTPServer(("0.0.0.0", port), make_handler(state))
    print(f"SMARTOFONO PAIRING CODE: {state.code}", flush=True)
    print(f"In ascolto su http://0.0.0.0:{port}/pairing/claim (valido {CODE_TTL_SECONDS}s)", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
