"""Controlli statici + logica dei template MQTT/notify (stdlib only)."""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PKG = ROOT / "packages"
CFG = (PKG / "configuration.yaml.fixed").read_text()
AUTO = (PKG / "automations.yaml.fixed").read_text()


def test_guest_pins_usa_get_items_non_metodo():
    assert "value_json.get('items'" in CFG
    assert "value_json.items |" not in CFG


def test_chiamata_stato_con_guard_mapping():
    assert "value_json.stato if value_json is mapping else value" in AUTO


def test_registra_risposta_tollerante_non_json():
    assert "trigger.payload_json.stato if trigger.payload_json is mapping else trigger.payload" in AUTO


def _stato(value_json, value):
    raw = value_json.get("stato") if isinstance(value_json, dict) else value
    if raw in (None, ""):
        raw = value
    return str(raw).strip()


def test_logica_stato_json_e_stringa():
    assert _stato({"stato": "chiamata_in_corso"}, "x") == "chiamata_in_corso"
    assert _stato(None, "annullata") == "annullata"
    assert _stato("nope", "risposto_audio") == "risposto_audio"


def test_notify_group_e_url_relativo():
    assert "name: videocitofono" in CFG
    assert CFG.split("name: videocitofono", 1)[1].count("service: mobile_app_") == 3
    assert "action: notify.videocitofono" in AUTO
    assert "tag: videocitofono_chiamata" in AUTO
    assert "url: '{{ nav_path }}'" in AUTO
    assert "casa-esempio.duckdns.org" not in AUTO.split("Videocitofono - Notifica mobile chiamata", 1)[-1][:2500]


def test_frigate_notifica_volto_conosciuto():
    assert "id: '1761000000033'" in AUTO
    chunk = AUTO.split("Frigate - Mario riconosciuto", 1)[1][:1800]
    assert "frigate/tracked_object_update" in chunk
    assert "== 'mario'" in chunk
    assert ">= 0.8" in chunk
    assert "action: notify.videocitofono" in chunk
    assert "last_triggered" in chunk


def test_clear_notification_su_fine_chiamata():
    assert "message: clear_notification" in AUTO
    chunk = AUTO.split("Videocitofono - Stop suoneria su fine chiamata", 1)[1][:1800]
    assert "clear_notification" in chunk
    assert "tag: videocitofono_chiamata" in chunk


def test_mqtt_unique_id_su_tutti_i_sensori():
    for uid in (
        "vc_online",
        "vc_stato_chiamata",
        "vc_stato_chiamata_raw",
        "vc_ultimo_campanello",
        "vc_volti",
        "vc_nfc",
        "vc_evento",
        "vc_health",
        "vc_nfc_reader",
        "vc_anomaly",
        "vc_guest_pins",
        "vc_registro",
    ):
        assert f"unique_id: {uid}" in CFG


def test_cmd_mqtt_non_espone_helper_negli_script():
    scripts = (PKG / "scripts.yaml.fixed").read_text()
    assert "states('input_text.videocitofono_cmd_token')" not in scripts
    assert "action: pyscript.videocitofono_mqtt_cmd" in scripts
    mqtt_cmd = (ROOT / "pyscript" / "mqtt_cmd.py").read_text()
    assert "videocitofono_cmd_secret" in mqtt_cmd
    assert "jsonable_kwargs" in mqtt_cmd
    assert "_purge_cmd_retain" in mqtt_cmd
    assert 'payload=""' in mqtt_cmd.replace(" ", "") or 'payload=""' in mqtt_cmd
    assert "retain=True" in mqtt_cmd
    icone = (ROOT / "pyscript" / "icone.py").read_text()
    assert "pyscript.videocitofono_mqtt_cmd" in icone
    assert AUTO.count("pyscript.videocitofono_mqtt_cmd") >= 1
    assert "Videocitofono - Alert NFC non in ascolto" in AUTO
    assert "notification_id: videocitofono_nfc_down" in AUTO
    assert "Videocitofono - NFC ascolto ripristinato" in AUTO
    assert "- id: '1761000000026'" in AUTO
    assert "- id: '1761000000027'" in AUTO
    assert "- id: '1761000000028'" in AUTO
    assert "- id: '1761000000029'" in AUTO
    assert "- id: '1761000000031'" in AUTO
    assert "- id: '1761000000032'" in AUTO
    assert "nfc_recovering" in AUTO
    assert "minutes: 12" in AUTO
    assert AUTO.count("- id: '1761000000024'") == 1
    for name in ("icone.py", "sfondi.py", "volti.py", "nfc.py", "guest_pin.py"):
        src = (ROOT / "pyscript" / name).read_text()
        assert "pyscript.videocitofono_mqtt_cmd" in src
        assert "    videocitofono_mqtt_cmd(" not in src
        assert "\nvideocitofono_mqtt_cmd(" not in src


def test_mqtt_cmd_ignora_context_ha():
    ns: dict = {}
    src = (ROOT / "pyscript" / "mqtt_cmd.py").read_text().split("@service")[0]
    exec(src, ns)

    class Ctx:
        pass

    out = ns["jsonable_kwargs"]({"ttl": 120, "on": True, "context": Ctx()})
    assert out == {"ttl": 120, "on": True}
    out2 = ns["jsonable_kwargs"]({"enabled": False, "ttl": 15})
    assert out2["on"] is False
    body = json.loads(ns["cmd_payload"]("livekit_preview", context=Ctx(), ttl=30, on=True))
    assert body["action"] == "livekit_preview"
    assert body["ttl"] == 30
    assert "context" not in body


def test_fingerprint_rimosso():
    assert "videocitofono_finger_enabled" not in CFG
    assert "videocitofono_metodo_fingerprint_icona" not in CFG
    assert "videocitofono_finger_enabled" not in AUTO
    scripts = (PKG / "scripts.yaml.fixed").read_text()
    assert "fingerprint" not in scripts
    assert "finger_enabled" not in scripts
    icone = (ROOT / "pyscript" / "icone.py").read_text()
    assert "metodo_fingerprint_icona" not in icone
    lov = (ROOT / "lovelace" / "lovelace.lovelace.fixed").read_text()
    data = json.loads(lov)
    views = ((data.get("data") or {}).get("config") or {}).get("views") or []
    assert len(views) >= 1
    assert "finger_enabled" not in lov
    assert "metodo_fingerprint_icona" not in lov
    assert "Iscrivi nuova impronta" not in lov
    assert "icons8-rfid-signal-100.png" not in CFG
    assert "icons8-rfid-signal-500.png" not in CFG
    assert "SKIP_FILES" in icone


def test_home_mostra_anteprime_frigate():
    lov = json.loads((ROOT / "lovelace" / "lovelace.lovelace.fixed").read_text())
    views = ((lov.get("data") or {}).get("config") or {}).get("views") or []
    home = next((v for v in views if v.get("path") == "home"), None)
    assert home is not None
    blob = json.dumps(home)
    assert "camera.ingresso_cucina" in blob
    assert "camera.ingresso_principale" in blob
    assert "camera.ingresso_laterale" in blob
    assert '"camera_view": "live"' in blob
    cams = [
        c
        for s in (home.get("sections") or [])
        for c in (s.get("cards") or [])
        if c.get("type") == "picture-entity"
    ]
    assert {c.get("entity") for c in cams} == {
        "camera.ingresso_cucina",
        "camera.ingresso_principale",
        "camera.ingresso_laterale",
    }
    assert all(c.get("camera_view") == "live" for c in cams)
    assert all(c.get("fit_mode") == "contain" for c in cams)
    assert all((c.get("grid_options") or {}).get("columns") == 12 for c in cams)


def test_vista_citofono_schermo_compatta():
    lov = json.loads((ROOT / "lovelace" / "lovelace.lovelace.fixed").read_text())
    views = ((lov.get("data") or {}).get("config") or {}).get("views") or []
    schermo = next((v for v in views if v.get("path") == "vc-schermo"), None)
    originale = next((v for v in views if v.get("path") == "vc-minimal"), None)
    assert originale is not None
    assert schermo is not None
    assert schermo.get("title") == "Citofono schermo"
    assert schermo.get("theme") == "Videocitofono Minimal Schermo"
    blob = json.dumps(schermo)
    assert "162px" not in blob
    assert "custom:vc-livekit-preview" in blob
    sb = json.dumps(schermo.get("sidebar") or {})
    assert "custom:vc-registro-card" not in sb
    tema = (ROOT / "themes" / "vc-minimal-schermo.yaml").read_text()
    assert "ha-view-sections-row-gap: 8px" in tema


def test_vista_atrio_premium():
    lov = json.loads((ROOT / "lovelace" / "lovelace.lovelace.fixed").read_text())
    views = ((lov.get("data") or {}).get("config") or {}).get("views") or []
    atrio = next((v for v in views if v.get("path") == "vc-atrio"), None)
    assert atrio is not None
    assert next((v for v in views if v.get("path") == "vc-schermo"), None)
    assert next((v for v in views if v.get("path") == "vc-minimal"), None)
    assert atrio.get("title") == "Atrio"
    assert atrio.get("theme") == "Videocitofono Atrio"
    assert atrio.get("max_columns") == 4
    blob = json.dumps(atrio)
    assert "custom:vc-livekit-preview" in blob
    assert "custom:vc-registro-card" in blob
    assert "script.videocitofono_apri_porta" in blob
    assert "script.cancello_ingresso" in blob
    assert "script.cancello_strada" in blob
    assert '"column_span": 3' in blob
    tema = (ROOT / "themes" / "vc-atrio.yaml").read_text()
    assert "Videocitofono Atrio:" in tema
    assert "#d4af55" in tema


def test_call_card_usa_icone_mdi():
    js = (ROOT / "www" / "vc-livekit-call.js").read_text()
    assert "mdi:door-open" in js
    assert "mdi:phone-hangup" in js
    assert "mdi:microphone" in js
    assert "mdi:video" in js
    assert "mdi:phone-ring" in js
    assert "🎙" not in js
    assert "🔓" not in js


def test_android_tv_picture_in_picture():
    pip = (ROOT / "www" / "vc-tv-pip.js").read_text()
    call = (ROOT / "www" / "vc-livekit-call.js").read_text()
    assert "isAndroidTv" in pip
    assert "identity_prefix: 'tv'" in pip
    assert "vc-livekit-call-v3" in pip
    assert "Android TV" in pip
    assert ".wrap.pip" in call
    assert "vc-pip-close" in call
    assert "identity_prefix: 'ha'" in call
    start = AUTO.split("alias: Chiamata videocitofono", 1)[1].split("alias:", 1)[0]
    assert "vcTvPip.open" in start
    assert "/lovelace/conversazione" in start
    stop = AUTO.split("alias: Videocitofono - Stop suoneria su fine chiamata", 1)[1].split("alias:", 1)[0]
    assert "vcTvPip.close" in stop
    assert "go('/lovelace')" in stop
    assert "browser_mod.navigate" not in start
    assert "browser_mod.navigate" not in stop
    pip = (ROOT / "pyscript" / "tv_pip.py").read_text()
    assert "7979" in pip
    assert '"/cancel?id=" + POPUP_ID' in pip
    assert "videocitofono_tv_mac" in pip
    assert "_livekit_token" not in pip
    assert "videocitofono_tv_pip" in AUTO
    assert "videocitofono_tv_ui" in AUTO
    assert "modo: show" in AUTO
    assert "modo: hide" in AUTO
    assert "/api/webhook/videocitofono_tv_ui" in pip
    assert '"width": 480' in pip
    assert "8091" in pip
    assert "Citofono di casa" in pip
    assert "Cercano " in pip
    assert "Apri porta" in pip
    assert "Chiudi" in pip
    assert '"id": "audio"' not in pip


def test_quota_video_e_purge_avvio():
    reg = (ROOT / "pyscript" / "update_registro_videocitofono.py").read_text()
    assert "VIDEO_MAX_BYTES" in reg
    assert "VIDEO_MAX_FILES" in reg
    assert "def _enforce_video_quota" in reg
    assert '@time_trigger("startup")' in reg


def test_livekit_turn_relay_porte_basse():
    lk = (ROOT / "livekit" / "livekit.yaml").read_text()
    assert "relay_range_start: 8102" in lk
    assert "relay_range_end: 8106" in lk
    assert "udp_port: 3478" in lk


def test_token_issuer_richiede_secret():
    src = (ROOT / "livekit" / "token_issuer" / "issuer.py").read_text()
    assert "ALLOW_INSECURE_TOKEN_ISSUER" in src
    assert "TOKEN_ISSUER_SECRET non configurato" in src
    assert "if TOKEN_ISSUER_SECRET:" not in src.split("def issue_token", 1)[-1][:500]
    start = (ROOT / "livekit" / "start.sh").read_text()
    assert "TOKEN_ISSUER_SECRET=" in start
    assert '-e TOKEN_ISSUER_SECRET="$TOKEN_ISSUER_SECRET"' in start
    js = (ROOT / "www" / "vc-livekit.js").read_text()
    assert "X-VC-Token" in js
    assert "input_text.videocitofono_lk_token" in js
    conf = (ROOT / "packages" / "configuration.yaml.fixed").read_text()
    assert "initial: !secret videocitofono_lk_token" in conf
    assert "videocitofono_lk_token:" in (ROOT / "secrets.yaml.example").read_text()
    assert "initial_state: false" in AUTO
    assert "1761000000006" in AUTO


def _aggiorna_ha():
    """Carica scripts/aggiorna_ha.py senza le librerie del contenitore di HA."""
    import re

    src = (ROOT / "scripts" / "aggiorna_ha.py").read_text()
    ns: dict = {"re": re}
    exec(src[src.index("def _blocchi("):src.index("def prepara(")], ns)
    return ns


def test_deploy_unisce_senza_perdere_voci():
    ns = _aggiorna_ha()
    vivo = "- id: '1'\n  alias: mia\n- id: '2'\n  alias: vecchia\n- id: '3'\n  alias: altra\n"
    repo = "- id: '2'\n  alias: nuova\n- id: '4'\n  alias: aggiunta\n"
    out = ns["unisci"](vivo, repo, ns["AUTOMAZIONI"])
    assert out == (
        "- id: '1'\n  alias: mia\n- id: '2'\n  alias: nuova\n- id: '3'\n  alias: altra\n"
        "- id: '4'\n  alias: aggiunta\n"
    )
    assert ns["unisci"](out, repo, ns["AUTOMAZIONI"]) == out
    scr = ns["unisci"]("casa_mia:\n  alias: a\nvc:\n  alias: b\n", "vc:\n  alias: c\n", ns["SCRIPT"])
    assert scr == "casa_mia:\n  alias: a\nvc:\n  alias: c\n"


def test_deploy_riconosce_tutte_le_voci_del_repo():
    ns = _aggiorna_ha()
    scripts = (PKG / "scripts.yaml.fixed").read_text()
    assert len(ns["_blocchi"](AUTO, ns["AUTOMAZIONI"])) == AUTO.count("\n- id:") + 1
    assert "videocitofono_apri_porta" in ns["_blocchi"](scripts, ns["SCRIPT"])


def test_guasti_avvisano_i_telefoni():
    """Un avviso solo dentro HA non lo vede nessuno."""
    voci = {b[:13]: b for b in AUTO.replace('"', "'").split("- id: '")}
    for i in ("1761000000020", "1761000000022", "1761000000026", "1761000000035",
              "1761000000036"):
        assert "action: notify.videocitofono" in voci[i], i
    # Il broker sta sul Pi: spento lui, il sensore va unavailable, non off.
    assert "not is_state('binary_sensor.videocitofono_online', 'on')" in voci["1761000000035"]
    assert "event: start" in voci["1761000000035"]


def test_conversazione_non_tagliata_a_tre_minuti():
    voci = {b[:13]: b for b in AUTO.replace('"', "'").split("- id: '")}
    t = voci["1761000000004"]
    assert "minutes: 11" in t and "startswith('risposto')" in t


def test_notifica_con_la_foto_non_risuona():
    voci = {b[:13]: b for b in AUTO.split("- id: '")}
    seconda = voci["1761000000021"].split("wait_for_trigger", 1)[1]
    assert "image.videocitofono_visitatore" in seconda
    # niente query nell'URL della foto: l'iPhone riceverebbe 404
    assert "image: /api/image_proxy/image.videocitofono_visitatore\n" in seconda
    assert "state: chiamata_in_corso" in seconda  # non se hanno gia' risposto
    assert "alert_once: true" in seconda and "sound: none" in seconda
    assert "tag: videocitofono_chiamata" in seconda


def test_copia_del_pi_controllata_e_non_pubblica():
    src = (ROOT / "pyscript" / "copia_pi.py").read_text()
    assert 'DEST = "/config/vc-backups/pi"' in src
    assert "StrictHostKeyChecking=yes" in src
    assert "hexdigest() != impronta" in src
    assert "notify.videocitofono(" in src


def test_niente_dati_privati_sotto_www():
    """/local/ e' leggibile da Internet senza login."""
    reg = (ROOT / "pyscript" / "update_registro_videocitofono.py").read_text()
    assert 'REGISTRO_FILE = "/config/videocitofono_registro.json"' in reg
    assert "cat /config/videocitofono_registro.json" in CFG
    # Il nome del filmato deve avere una parte casuale.
    riga = next(r for r in AUTO.splitlines() if r.strip().startswith("video_file:"))
    assert riga.count("| random") >= 3


def test_anteprima_richiede_firma_ha():
    caddy = (ROOT / "livekit" / "Caddyfile").read_text()
    blocco = caddy.split("handle /go2rtc/api/stream.mp4", 1)[1]
    assert blocco.index("forward_auth") < blocco.index("192.168.1.185:1984")
    assert "header Cookie *session*" not in caddy
    js = (ROOT / "www" / "vc-livekit-preview.js").read_text()
    assert "auth/sign_path" in js
    assert "authSig=" in js
    # Dopo un'interruzione di go2rtc la card deve riagganciare anche da
    # 'live', altrimenti resta IN DIRETTA con schermo nero per sempre.
    assert "SESS.stato === 'live'" not in js.split("_retryStream() {", 1)[1].split("}", 1)[0]
    go2 = (ROOT.parent / "installer-rpi" / "config" / "go2rtc.yaml").read_text()
    assert "--rotation 180" not in go2


def test_token_issuer_blindato():
    src = (ROOT / "livekit" / "token_issuer" / "issuer.py").read_text()
    assert "hmac.compare_digest" in src
    assert "openapi_url=None" in src
    assert "TTL_MAX_SECONDS = 7200" in src


def test_repo_senza_nomi_veri():
    """Nomi e dominio veri stanno in personale.json, che git ignora."""
    ignorati = (ROOT.parent / ".gitignore").read_text()
    assert "installer-ha/personale.json" in ignorati
    esempio = json.loads((ROOT / "personale.example.json").read_text())
    testo = AUTO + CFG + (PKG / "scripts.yaml.fixed").read_text()
    testo += (ROOT / "www" / "vc-registro-card.js").read_text()
    testo += (ROOT / "livekit" / "Caddyfile").read_text()
    for segnaposto in esempio:
        assert segnaposto in testo, segnaposto


def test_video_visitatore_parte_senza_tocco():
    """Su iPhone in risparmio energetico `autoplay` mostra il pulsante play."""
    js = (ROOT / "www" / "vc-livekit-call.js").read_text()
    video = js.split("if (track.kind === 'video') {")[1].split("track.kind === 'audio'")[0]
    assert "setAttribute('autoplay'" not in video
    assert "this._avviaVideo(el, track)" in video
    assert "NotAllowedError') this._disegna(" in js
