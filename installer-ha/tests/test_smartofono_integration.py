"""Test di integrità per l'integrazione HA custom_components/smartofono."""
from __future__ import annotations

import json
import py_compile
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
COMP = REPO / "custom_components" / "smartofono"


def test_hacs_e_manifest_validi():
    hacs = json.loads((REPO / "hacs.json").read_text())
    assert hacs["name"] == "Smartofono"

    manifest = json.loads((COMP / "manifest.json").read_text())
    assert manifest["domain"] == "smartofono"
    assert manifest["config_flow"] is True
    assert "mqtt" in manifest["dependencies"]
    assert any(z.get("type") == "_smartofono._tcp.local." for z in manifest.get("zeroconf", []))


def test_traduzioni_e_stringhe_valide():
    for rel in ("strings.json", "translations/it.json", "translations/en.json"):
        data = json.loads((COMP / rel).read_text())
        assert "config" in data and "options" in data


def test_moduli_python_compilano():
    py_files = sorted(COMP.glob("*.py"))
    assert len(py_files) >= 6
    for p in py_files:
        py_compile.compile(str(p), doraise=True)


def test_notifiche_senza_query_su_image_proxy():
    src = (COMP / "notifications.py").read_text()
    assert '"/api/image_proxy/image.smartofono_visitatore"' in src
    assert "image.smartofono_visitatore?" not in src
    assert '"VC_APRI_PORTA"' in src
    assert '"clear_notification"' in src


def test_registro_eventi_usa_storage_privato():
    src = (COMP / "history.py").read_text()
    assert "from homeassistant.helpers.storage import Store" in src
    assert '"/config/www' not in src
    assert 'path("www"' not in src
    assert "MAX_ENTRIES = 100" in src


def test_servizi_accessi_dichiarati():
    src = (COMP / "access.py").read_text()
    svc = (COMP / "services.yaml").read_text()
    for nome in (
        "nfc_iscrivi",
        "nfc_rimuovi",
        "volto_iscrivi",
        "volto_rimuovi",
        "pin_ospite_crea",
        "pin_ospite_rimuovi",
    ):
        assert nome in src and f"{nome}:" in svc


def test_avahi_mdns_allineato_a_zeroconf():
    avahi = (REPO / "installer-rpi" / "config" / "avahi-smartofono.service").read_text()
    manifest = json.loads((COMP / "manifest.json").read_text())
    assert "<type>_smartofono._tcp</type>" in avahi
    assert any(z.get("type") == "_smartofono._tcp.local." for z in manifest["zeroconf"])


def test_addon_root_e_nessun_ip_cablato():
    addon = REPO / "smartofono_livekit"
    assert (addon / "config.yaml").is_file()
    assert (addon / "Dockerfile").is_file()
    assert (addon / "run.sh").is_file()
    assert (addon / "token_issuer" / "issuer.py").is_file()
    assert (addon / "templates" / "livekit.yaml").is_file()
    const_src = (COMP / "const.py").read_text()
    assert "192.168." not in const_src


def test_protocollo_cmd_e_servizi_migrati():
    init_src = (COMP / "__init__.py").read_text()
    assert 'f"{prefix}/cmd"' in init_src
    assert '"wake"' in init_src
    assert "porta_aperta" in init_src
    for rel in ("night_voice.py", "backup.py", "assets.py", "tv_pip.py"):
        assert (COMP / rel).is_file(), rel
    svc = (COMP / "services.yaml").read_text()
    for nome in ("content_b64", "valid_hours", "carica_defaults", "tv_pip"):
        assert nome in svc


def test_card_frontend_incluse():
    www = COMP / "www"
    assert (www / "vc-livekit-call.js").is_file()
    assert (www / "vc-livekit.js").is_file()
    assert any(www.glob("livekit-client-*.umd.min.js"))


def test_pairing_server_e_client_end_to_end():
    import importlib.util
    import stat
    import tempfile
    import threading
    from http.server import ThreadingHTTPServer

    srv_path = REPO / "installer-rpi" / "scripts" / "pairing_server.py"
    spec = importlib.util.spec_from_file_location("pairing_server", srv_path)
    assert spec and spec.loader
    ps = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ps)

    cli_path = COMP / "pairing.py"
    cspec = importlib.util.spec_from_file_location("smartofono_pairing", cli_path)
    assert cspec and cspec.loader
    pc = importlib.util.module_from_spec(cspec)
    cspec.loader.exec_module(pc)

    with tempfile.TemporaryDirectory() as tmp:
        cfg_file = Path(tmp) / "config.override.yaml"
        code_file = Path(tmp) / "pairing-code"
        state = ps.PairingState(
            config_path=cfg_file, ttl_seconds=60, max_attempts=3, code_file=code_file
        )
        assert code_file.read_text().strip() == state.code
        server = ThreadingHTTPServer(("127.0.0.1", 0), ps.make_handler(state))
        port = server.server_address[1]
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        try:
            # Codice errato -> 403
            ok, err = pc.claim_panel_sync(
                "127.0.0.1", "000000", cmd_secret="abc", port=port
            )
            assert not ok and err == "invalid_code"

            # Codice valido -> 200 e salvataggio atomico 0600 in config.override.yaml
            secret = pc.generate_cmd_secret()
            assert len(secret) == 64
            ok, err = pc.claim_panel_sync(
                "127.0.0.1",
                state.code,
                cmd_secret=secret,
                mqtt_host="192.168.1.160",
                mqtt_prefix="videocitofono",
                token_url="http://192.168.1.160:8081/token",
                ws_url="ws://192.168.1.160:7880",
                token_secret="tok123",
                ha_token="hatok123",
                port=port,
            )
            assert ok and err == "ok"
            saved = ps._load_mapping(cfg_file)
            assert saved["mqtt"]["broker"] == "192.168.1.160"
            assert saved["mqtt"]["cmd_secret"] == secret
            assert saved["home_assistant"]["token"] == "hatok123"
            assert saved["livekit"]["token_secret"] == "tok123"
            assert saved["livekit"]["ws_url"] == "ws://192.168.1.160:7880"
            assert not code_file.exists()
            mode = stat.S_IMODE(cfg_file.stat().st_mode)
            assert mode == 0o600

            # Secondo tentativo dopo pairing -> 409
            ok, err = pc.claim_panel_sync(
                "127.0.0.1", "123456", cmd_secret="xyz", port=port
            )
            assert not ok and err == "already_paired"
        finally:
            server.shutdown()
            server.server_close()


def test_ota_script_e_servizi():
    ota = REPO / "installer-rpi" / "scripts" / "ota_update.sh"
    assert ota.is_file()
    ota_src = ota.read_text()
    assert "rollback" in ota_src.lower()
    assert "flock" in ota_src
    assert "rsync -a --delete" in ota_src
    assert "config/config.override.yaml" in ota_src
    unit = REPO / "installer-rpi" / "systemd" / "smartofono-pairing.service"
    assert unit.is_file()
    fb = REPO / "installer-rpi" / "scripts" / "first-boot.sh"
    assert fb.is_file()
    vc_svc = (REPO / "installer-rpi" / "systemd" / "videocitofono.service").read_text()
    assert "192.168.1.160" not in vc_svc
    svc = (COMP / "services.yaml").read_text()
    assert "aggiorna_pannello:" in svc
    assert "abbina_pannello:" in svc
    btn = (COMP / "button.py").read_text()
    assert '"ota_update"' in btn
