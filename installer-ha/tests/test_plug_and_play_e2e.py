"""Test end-to-end emulato del flusso Plug & Play (add-on -> pairing -> config.override.yaml)."""
from __future__ import annotations

import importlib.util
import json
import os
import stat
import sys
import tempfile
import threading
import time
from http.server import HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "custom_components" / "smartofono"))

import pairing as ha_pairing  # noqa: E402


def _load_pairing_server():
    spec = importlib.util.spec_from_file_location(
        "pairing_server_e2e", ROOT / "installer-rpi" / "scripts" / "pairing_server.py"
    )
    mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(mod)
    return mod


def test_plug_and_play_e2e_emulato():
    ps = _load_pairing_server()
    with tempfile.TemporaryDirectory(prefix="smartofono-e2e-") as tmp:
        tmp_path = Path(tmp)
        ha_cfg = tmp_path / "ha_config"
        rpi_cfg = tmp_path / "rpi_config"
        ha_cfg.mkdir()
        rpi_cfg.mkdir()

        # 1. Emula l'add-on smartofono_livekit che condivide token_secret in /config/.smartofono_livekit.json
        lk_secret = "lk_test_secret_" + ha_pairing.generate_cmd_secret()[:16]
        shared = ha_cfg / ".smartofono_livekit.json"
        shared.write_text(
            json.dumps({"token_secret": lk_secret, "domain": "casa.example.org"}) + "\n",
            encoding="utf-8",
        )
        os.chmod(shared, 0o600)

        # Verifica lettura automatica lato integrazione HA
        assert ha_pairing.read_livekit_token_secret(str(ha_cfg)) == lk_secret

        # 2. Avvia il vero pairing_server su porta locale effimera
        override_path = rpi_cfg / "config.override.yaml"
        code_path = rpi_cfg / "pairing_code.json"
        state = ps.PairingState(
            config_path=override_path,
            restart_cmd=["true"],
            code_file=code_path,
        )
        code = state.code
        assert len(code) == 6 and code.isdigit()

        srv = HTTPServer(("127.0.0.1", 0), ps.make_handler(state))
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            # 3. Codice errato deve fallire
            ok_bad, err_bad = ha_pairing.claim_panel_sync(
                "127.0.0.1", "000000", port=port, cmd_secret="abc"
            )
            assert not ok_bad and err_bad

            # 4. Pairing reale con codice valido e segreti completi
            cmd_secret = ha_pairing.generate_cmd_secret()
            ok, err = ha_pairing.claim_panel_sync(
                "127.0.0.1",
                code,
                port=port,
                cmd_secret=cmd_secret,
                mqtt_prefix="videocitofono",
                token_url="http://192.168.1.160:8081/token",
                ws_url="ws://192.168.1.160:7880",
                token_secret=lk_secret,
                ha_token="eyJ_fake_ha_token_e2e",
                mqtt_host="192.168.1.160",
                mqtt_port=1883,
                mqtt_user="smartofono",
                mqtt_password="pw_test_mqtt",
            )
            assert ok, f"Pairing fallito: {err}"

            # 5. Verifica config.override.yaml scritto con permessi 0600 e contenuto completo
            assert override_path.exists()
            mode = stat.S_IMODE(override_path.stat().st_mode)
            assert mode == 0o600, f"Permessi attesi 0600, trovati {oct(mode)}"
            raw = override_path.read_text(encoding="utf-8")
            assert cmd_secret in raw
            assert lk_secret in raw
            assert "ws://192.168.1.160:7880" in raw
            assert "http://192.168.1.160:8081/token" in raw
            assert "eyJ_fake_ha_token_e2e" in raw
            assert "pw_test_mqtt" in raw

            # 6. Il codice monouso non deve essere riutilizzabile
            time.sleep(0.05)
            ok_reuse, _ = ha_pairing.claim_panel_sync(
                "127.0.0.1", code, port=port, cmd_secret=cmd_secret
            )
            assert not ok_reuse, "Il codice pairing non doveva essere riutilizzabile"
        finally:
            srv.shutdown()
            srv.server_close()


def test_addon_run_sh_genera_e_condivide_segreti():
    """Verifica la logica di generazione/condivisione segreti di smartofono_livekit/run.sh."""
    import subprocess

    with tempfile.TemporaryDirectory(prefix="smartofono-addon-") as tmp:
        tmp_path = Path(tmp)
        data_dir = tmp_path / "data"
        ha_dir = tmp_path / "homeassistant"
        data_dir.mkdir()
        ha_dir.mkdir()
        (data_dir / "options.json").write_text(
            json.dumps({"domain": "casa.example.org", "ha_lan_ip": "127.0.0.1"}), encoding="utf-8"
        )
        # Esegue la parte di generazione + condivisione segreti di run.sh in sandbox
        run_src = (ROOT / "smartofono_livekit" / "run.sh").read_text(encoding="utf-8")
        head = run_src.split("# Render config runtime", 1)[0]
        head = (
            head.replace('"/data/options.json"', f'"{data_dir}/options.json"')
            .replace('"/data/generated_secrets.env"', f'"{data_dir}/generated_secrets.env"')
            .replace('"/homeassistant/www/videocitofono"', f'"{ha_dir}/www/videocitofono"')
            .replace('"/homeassistant/.smartofono_livekit.json"', f'"{ha_dir}/.smartofono_livekit.json"')
            .replace("rm -rf /out\nln -s", "true # skip /out\ntrue #")
        )
        script = tmp_path / "run_head.sh"
        script.write_text(head, encoding="utf-8")
        subprocess.run(["bash", str(script)], check=True)
        secret_1 = ha_pairing.read_livekit_token_secret(str(ha_dir))
        assert len(secret_1) == 64
        # Secondo avvio: il segreto deve restare identico (idempotente)
        subprocess.run(["bash", str(script)], check=True)
        secret_2 = ha_pairing.read_livekit_token_secret(str(ha_dir))
        assert secret_1 == secret_2


def test_config_flow_usa_api_reale_ha_auth():
    """Verifica che config_flow.py usi hass.auth.async_get_users e TOKEN_TYPE_LONG_LIVED_ACCESS_TOKEN."""
    src = (ROOT / "custom_components" / "smartofono" / "config_flow.py").read_text(encoding="utf-8")
    assert "auth_manager_from_config" not in src
    assert "async_get_active_user" not in src
    assert "self.hass.auth.async_get_users()" in src
    assert "TOKEN_TYPE_LONG_LIVED_ACCESS_TOKEN" in src
    assert "async_create_refresh_token" in src
    assert "async_create_access_token" in src


def test_script_plug_and_play_sintassi_bash():
    import subprocess

    for rel in (
        "smartofono_livekit/run.sh",
        "installer-rpi/scripts/ota_update.sh",
        "installer-rpi/scripts/first-boot.sh",
    ):
        subprocess.run(["bash", "-n", str(ROOT / rel)], check=True)


if __name__ == "__main__":
    test_addon_run_sh_genera_e_condivide_segreti()
    test_config_flow_usa_api_reale_ha_auth()
    test_script_plug_and_play_sintassi_bash()
    test_plug_and_play_e2e_emulato()
    print("Suite E2E Plug & Play emulata: 4/4 OK")
