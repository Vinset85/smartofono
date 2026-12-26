"""Il pannello deve funzionare senza Home Assistant, tranne la chiamata."""
from __future__ import annotations

import importlib.util
import json
import os
import stat
import sys
import tarfile
import tempfile
import threading
import time
from pathlib import Path

RPI = Path(__file__).resolve().parents[1]
ROOT = RPI / "app"
sys.path.insert(0, str(ROOT))


def _manca(*moduli) -> bool:
    for m in moduli:
        if importlib.util.find_spec(m) is None:
            print("skip:", m, "non installato")
            return True
    return False


def _publisher():
    from modules.mqtt_client import MqttPublisher
    return MqttPublisher({
        "broker": "127.0.0.1", "port": 1, "topic_chiamata": "c",
        "topic_apertura": "a", "topic_evento": "e"})


class _Finto:
    """Client paho che registra i publish."""

    def __init__(self):
        self.inviati = []

    def publish(self, topic, msg, qos=0, retain=False):
        self.inviati.append((topic, msg, qos, retain))
        return type("R", (), {"rc": 0})()


def test_mqtt_scollegato_non_accoda_aperture_ne_chiamate():
    if _manca("paho"):
        return
    p = _publisher()
    p._client = _Finto()
    p.publish_apertura("pin", "Luca")
    p.publish_chiamata("chiamata_in_corso", "x")
    p.publish("stato", "{}", retain=True)
    assert p._client.inviati == []
    p.publish_evento("tamper")
    assert len(p._client.inviati) == 1
    p._connected.set()
    p.publish_apertura("pin", "Luca")
    assert p._client.inviati[-1][0] == "a"
    assert p._client.inviati[-1][2] == 0  # QoS 0: paho non la ritrasmette


def test_mqtt_avvio_senza_broker_non_blocca():
    if _manca("paho"):
        return
    p = _publisher()
    t = time.monotonic()
    p.start()
    try:
        assert time.monotonic() - t < 1.0
        assert p._client._thread is not None and p._client._thread.is_alive()
    finally:
        p.stop()


def test_mqtt_chiamata_retained_ignorata():
    if _manca("paho"):
        return
    p = _publisher()
    viste = []
    p.on_chiamata(viste.append)

    def msg(retain):
        return type("M", (), {"topic": "c", "retain": retain,
                              "payload": b'{"stato":"chiamata_in_corso"}'})()
    p._on_message(None, None, msg(True))
    assert viste == []
    p._on_message(None, None, msg(False))
    assert viste == ["chiamata_in_corso"]


def test_campanello_offline_non_parte_da_solo():
    if _manca("requests"):
        return
    from modules.connectivity import ConnectivityMonitor
    stato = {"su": False}
    mqtt = type("M", (), {"is_connected": lambda self: stato["su"]})()
    c = ConnectivityMonitor(mqtt, {})
    assert not c.is_online()  # broker assente: non aspetta il giro da 15 s
    stato["su"] = True
    assert c.is_online()
    assert not hasattr(c, "queue_call")


def test_nessun_download_in_avvio():
    main = (ROOT / "main.py").read_text(encoding="utf-8")
    build = main.split("    def build(self):", 1)[1].split("\n    def ", 1)[0]
    for vietato in ("_scarica", "urlopen", "_ha_raggiungibile"):
        assert vietato not in build, vietato
    unit = (RPI / "systemd" / "videocitofono.service").read_text(encoding="utf-8")
    direttive = [r for r in unit.splitlines() if not r.startswith("#")]
    assert not any("network-online" in r for r in direttive)
    inst = (RPI / "scripts" / "install.sh").read_text(encoding="utf-8")
    assert "protect assets/sfondi/" in inst and "protect assets/avatars/" in inst


def _pin(tmp):
    from modules import pin_manager as pm
    pm.USERS_FILE = Path(tmp) / "users.json"
    return pm


def test_users_rovinato_si_recupera():
    if _manca("bcrypt", "yaml"):
        return
    pm = _pin(tempfile.mkdtemp())
    cfg = {"utenti_bootstrap": [{"nome": "Admin", "pin": "1234", "ruolo": "admin"}]}
    pm.bootstrap_users(cfg)
    m = pm.PinManager(cfg)
    assert m.set_user_pin("Luca", "246810")["ok"]
    pm.USERS_FILE.write_text('[{"nome": "Lu', encoding="utf-8")
    assert m.try_match("246810")["nome"] == "Luca"
    # Revocato vuol dire revocato anche nella copia.
    assert m.clear_user_pin("Luca")
    pm.USERS_FILE.write_text("", encoding="utf-8")
    assert m.try_match("246810") is None
    # Rovinati entrambi: mai ritorno al PIN di fabbrica.
    pm.USERS_FILE.write_text("x", encoding="utf-8")
    pm.USERS_FILE.with_name("users.json.bak").write_text("x", encoding="utf-8")
    pm.bootstrap_users(cfg)
    assert m.try_match("1234") is None


def test_pin_admin_non_duplicato():
    if _manca("bcrypt", "yaml"):
        return
    m = _pin(tempfile.mkdtemp()).PinManager({})
    m.set_admin_pin("1357")
    m.set_user_pin("Luca", "2468")
    try:
        m.set_admin_pin("2468")
        raise AssertionError("PIN duplicato accettato")
    except ValueError:
        pass
    m.set_admin_pin("3690")
    assert m.try_match("3690")["ruolo"] == "admin"


def test_config_rovinata_app_parte():
    if _manca("yaml"):
        return
    from modules import config
    orig = config.ROOT
    tmp = Path(tempfile.mkdtemp())
    (tmp / "config").mkdir()
    try:
        config.ROOT = tmp
        (tmp / "config/config.example.yaml").write_text("a: esempio\n")
        (tmp / "config/config.yaml").write_text("a: [rotto\n")
        assert config.load_config()["a"] == "esempio"
        (tmp / "config/config.yaml.bak").write_text("a: copia\n")
        assert config.load_config()["a"] == "copia"
        (tmp / "config/config.override.yaml").write_text("{{{")
        assert config.load_config()["a"] == "copia"
    finally:
        config.ROOT = orig


def test_restore_config_tollerante():
    if _manca("yaml"):
        return
    spec = importlib.util.spec_from_file_location(
        "rcd", RPI / "scripts" / "restore_config_defaults.py")
    r = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(r)
    d = Path(tempfile.mkdtemp())
    r.APP_CONFIG, r.EXAMPLE = d, d / "config.example.yaml"
    r.TARGET, r.OVERRIDE = d / "config.yaml", d / "config.override.yaml"
    r.EXAMPLE.write_text("ui: {a: 1}\nnuova: 2\n")
    r.TARGET.write_text("ui: {a: 5}\nhome_assistant: {token: abc}\n")
    r.OVERRIDE.write_text("ui: [rotto")
    assert r.main() == 0
    r.TARGET.write_text("ui: {a")  # corrente mancata a meta'
    assert r.main() == 0
    import yaml
    fin = yaml.safe_load(r.TARGET.read_text())
    assert fin["ui"]["a"] == 5 and fin["nuova"] == 2
    assert fin["home_assistant"]["token"] == "abc"


def test_backup_contiene_pin_e_config():
    from modules.backup import BackupRunner
    root = tempfile.mkdtemp()
    for rel in ("app/data/users.json", "app/config/config.yaml",
                "app/config/config.override.yaml"):
        p = Path(root) / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("{}")
    os.makedirs(os.path.join(root, "backups"))
    monco = Path(root) / "backups" / "vc-backup-20261022-000000.tar.gz.tmp"
    monco.write_bytes(b"x")
    b = BackupRunner({}, root=root)
    b._pulisci_parziali()
    assert not monco.exists()
    out = b.snapshot()
    assert out and stat.S_IMODE(os.stat(out).st_mode) == 0o600
    with tarfile.open(out) as tf:
        nomi = set(tf.getnames())
    assert {"app/data/users.json", "app/config/config.yaml",
            "app/config/config.override.yaml"} <= nomi


def test_backup_ogni_giorno_anche_con_riavvii():
    from modules.backup import BackupRunner
    root = tempfile.mkdtemp()
    os.makedirs(os.path.join(root, "backups"))
    b = BackupRunner({}, root=root)
    assert b._attesa_sec() == 3600.0  # nessuna copia riuscita: riprova
    f = Path(root) / "backups" / "vc-backup-20261225-120000.tar.gz"
    f.write_bytes(b"x")
    fa = time.time() - 20 * 3600
    os.utime(f, (fa, fa))
    assert abs(b._attesa_sec() - 4 * 3600) < 10


def test_copia_per_ha_da_solo_le_copie():
    import subprocess
    d = Path(tempfile.mkdtemp())
    for n in ("vc-backup-20261224-010101.tar.gz", "vc-backup-20261225-010101.tar.gz"):
        (d / n).write_text(n)
    (d / "vc-backup-20261226-010101.tar.gz.tmp").write_text("a meta'")
    (d / "segreto").write_text("no")
    sh = Path(__file__).resolve().parents[1] / "scripts" / "copia-per-ha.sh"

    def chiedi(cosa):
        return subprocess.run(["sh", str(sh)], capture_output=True, text=True, env={
            "PATH": os.environ["PATH"], "CARTELLA_COPIE": str(d), "SSH_ORIGINAL_COMMAND": cosa})
    ultima = "vc-backup-20261225-010101.tar.gz"
    assert chiedi("nome").stdout.split()[1] == ultima
    assert chiedi(ultima).stdout == ultima
    for no in ("", "sh", "segreto", "../segreto", "nome; cat segreto", "nome\nsegreto",
               ultima + "\nsegreto", ultima + " segreto", "/etc/passwd"):
        r = chiedi(no)
        assert r.returncode and not r.stdout, no


def test_backup_non_riempie_il_disco():
    import errno
    from modules import backup as bk
    root = tempfile.mkdtemp()
    os.makedirs(os.path.join(root, "backups"))
    f = Path(root) / "a.txt"
    f.write_text("a")
    b = bk.BackupRunner({"targets": [str(f)]}, root=root)
    assert bk.PRIMO_SNAPSHOT_SEC >= 300  # niente archivi a ogni riavvio
    minimo, add = bk.SPAZIO_MINIMO, tarfile.TarFile.add
    try:
        bk.SPAZIO_MINIMO = 1 << 62
        assert b.snapshot() is None

        def pieno(*_a, **_k):
            raise OSError(errno.ENOSPC, "No space left on device")
        bk.SPAZIO_MINIMO, tarfile.TarFile.add = 0, pieno
        assert b.snapshot() is None
    finally:
        bk.SPAZIO_MINIMO, tarfile.TarFile.add = minimo, add
    assert os.listdir(b.dest_dir) == []


class _Pn532Finto:
    """PN532 su seriale: risponde solo alla velocita' a cui si trova."""
    baud_chip = 921600

    def __init__(self, _dev, baudrate, timeout=None):
        self.baudrate, self._rx, self._nuova = baudrate, b"", None

    def __enter__(self):
        return self

    def __exit__(self, *_a):
        pass

    in_waiting = property(lambda self: len(self._rx))

    def reset_input_buffer(self):
        self._rx = b""

    def flush(self):
        pass

    def read(self, n):
        out, self._rx = self._rx[:n], self._rx[n:]
        return out

    def write(self, dati):
        cls = type(self)
        if self.baudrate != cls.baud_chip:
            return
        ack = bytes.fromhex("0000ff00ff00")
        if dati == ack:
            if self._nuova:
                cls.baud_chip, self._nuova = self._nuova, None
            return
        f = dati[dati.index(b"\x00\x00\xff"):]
        ln = f[3]
        corpo = f[5:5 + ln]
        assert (f[3] + f[4]) & 0xFF == 0 and len(f) == ln + 7
        assert (sum(corpo) + f[5 + ln]) & 0xFF == 0
        if corpo[1] == 0x10:
            self._nuova = {4: 115200}[corpo[2]]
        self._rx = ack + bytes([0, 0, 0xFF, 2, 0xFE, 0xD5, corpo[1] + 1, 0, 0])


def test_nfc_ritrova_il_chip_a_ogni_velocita():
    from modules import nfc_reader as nr
    vero, esiste = sys.modules.get("serial"), nr.os.path.exists
    sys.modules["serial"] = type("S", (), {"Serial": _Pn532Finto})
    nr.os.path.exists = lambda p: True
    try:
        # guasto reale di dicembre 2026: chip fermo a 921600, richiamato a 115200
        for baud in (921600, 460800, 230400, 115200):
            _Pn532Finto.baud_chip = baud
            assert nr.allinea_pn532("tty:USB0:pn532") == baud
            assert _Pn532Finto.baud_chip == 115200
        _Pn532Finto.baud_chip = 0  # spento davvero
        assert nr.allinea_pn532("tty:USB0:pn532") == 0
    finally:
        nr.os.path.exists = esiste
        if vero is None:
            del sys.modules["serial"]
        else:
            sys.modules["serial"] = vero


def _rele(scrivi, ms=60):
    from modules.door_gpio import DoorRelay
    r = DoorRelay({"enabled": False, "pulse_ms": 100})
    r.enabled, r._backend, r.pulse_s = True, "finto", ms / 1000.0
    r._claim_output = lambda gpio: None
    r._write = scrivi
    return r


def test_rele_si_spegne_sempre():
    livelli, guasti = [], [2]

    def scrivi(gpio, level):
        if not level and guasti[0]:
            guasti[0] -= 1
            raise OSError("bus occupato")
        livelli.append(level)
    r = _rele(scrivi)
    assert r.pulse("porta")
    time.sleep(1.5)
    assert livelli == [1, 0]


def test_rele_trova_il_chip_per_nome():
    from modules import door_gpio as dg

    class Lg:
        def __init__(self, chip):
            self.chip, self.chiusi = chip, []

        def gpiochip_open(self, n):
            return n

        def gpio_get_chip_info(self, h):
            return [0, 32, f"gpiochip{h}", self.chip[h]]

        def gpiochip_close(self, h):
            self.chiusi.append(h)
    vero = dg.glob.glob
    try:
        for chip in ({4: "pinctrl-rp1", 10: "gpio-brcmstb@1"},
                     # kernel 6.12.119: al 4 c'e' un altro chip
                     {0: "gpio-brcmstb@1", 4: "gpio-brcmstb@2", 15: "pinctrl-rp1"}):
            dg.glob.glob = lambda _p, c=chip: [f"/dev/gpiochip{n}" for n in c]
            lg = Lg(chip)
            n = [k for k, v in chip.items() if v == "pinctrl-rp1"][0]
            assert dg.apri_gpiochip(lg) == (n, n)
            assert n not in lg.chiusi
        dg.glob.glob = lambda _p: ["/dev/gpiochip4"]
        assert dg.apri_gpiochip(Lg({4: "gpio-brcmstb@2"})) is None
    finally:
        dg.glob.glob = vero


def test_rele_impulsi_sovrapposti():
    eventi = []
    r = _rele(lambda g, l: eventi.append((time.monotonic(), l)), ms=200)
    r.pulse("porta")
    time.sleep(0.1)
    r.pulse("porta")
    time.sleep(0.5)
    assert [l for _, l in eventi] == [1, 1, 0]
    assert eventi[2][0] - eventi[1][0] >= 0.19  # il secondo dura per intero


class _VoltoFinto:
    """Motore finto: `chi` e' il nome riconosciuto, "?" ignoto, None nessuno."""
    can_locate = True

    def __init__(self):
        self.chi, self.box = None, (100, 100, 200, 240)

    def locate(self, rgb, vicino=None):
        return self.box if self.chi else None

    def scan_frame(self, rgb, vicino=None):
        if not self.chi:
            return None
        if self.chi == "?":
            return {"match": False, "bbox": self.box}
        return {"match": True, "nome": self.chi, "distance": 0.1,
                "margin": 0.9, "bbox": self.box}


def _verificatore():
    from modules import face_verify
    v = _VoltoFinto()
    ver = face_verify.FaceVerifier(v, {}, True, 5.0)
    ver.ear = 0.30
    ver.liveness._leggi = lambda rgb, box: (ver.ear, box, None)
    ver.liveness.is_supported = lambda: True
    ver.t = 100.0

    def avanti(sec, ear=0.30):
        ver.ear = ear
        for _ in range(max(1, round(sec / 0.05))):
            ver.t += 0.05
            ver.frame(None, ver.t)
        return ver.stato
    return v, ver, avanti


def test_volto_apre_solo_con_battito():
    if _manca("numpy"):
        return
    v, ver, avanti = _verificatore()
    v.chi = "Anna"
    assert avanti(6) == "battito"      # somiglianza altissima ma nessun battito
    avanti(0.15, 0.10)
    assert avanti(0.3) == "ok"
    assert ver.match["nome"] == "Anna"


def test_volto_battito_di_un_altro_non_vale():
    if _manca("numpy"):
        return
    v, ver, avanti = _verificatore()
    v.chi = "Bruno"
    avanti(1)
    avanti(0.15, 0.10)
    assert avanti(0.3) == "ok"
    v.chi = "Anna"                      # stesso posto, altra persona
    assert avanti(2) == "battito" and ver.match["nome"] == "Anna"
    avanti(0.15, 0.10)
    v.box = (400, 100, 500, 240)        # il volto salta altrove
    assert avanti(2) == "battito"
    avanti(0.15, 0.10)
    v.chi = None
    assert avanti(1.5) == "nessuno"     # se ne va e torna: si ricomincia
    v.chi = "Anna"
    assert avanti(2) == "battito"
    v.chi = "?"
    assert avanti(1) == "sconosciuto"


def test_volto_senza_rilevatore_non_apre():
    if _manca("numpy"):
        return
    v, ver, avanti = _verificatore()
    ver.liveness.is_supported = lambda: False
    v.chi = "Anna"
    assert avanti(3) == "non_disponibile"


def test_battito_foto_inclinata_non_vale():
    if _manca("numpy"):
        return
    from modules.liveness import LivenessChecker
    for passo in (0.5, 2, 6):
        lv, t = LivenessChecker(), 0.0
        import math
        for g in [x * passo for x in range(int(75 / passo))]:
            k = math.cos(math.radians(g))   # si accorciano occhi e volto insieme
            t += 0.05
            lv.osserva(0.31 * k, (100, 100, 200, 100 + 140 * k), t)
        assert lv.ear_min < 0.14 and not lv.is_alive(), passo
    lv = LivenessChecker()
    lv.osserva(0.31, (100, 100, 200, 240), 0)
    lv.osserva(0.10, (100, 100, 200, 240), 5)   # troppo tardi: altra foto
    assert not lv.is_alive()


def test_battito_dito_davanti_agli_occhi_non_vale():
    if _manca("numpy"):
        return
    import numpy as np
    from modules.liveness import LivenessChecker
    box = (100, 100, 200, 240)
    volto = np.random.default_rng(1).normal(120, 30, (80, 64)).astype("float32")
    chiusi = volto.copy()
    chiusi[28:40, 10:24] = chiusi[28:40, 41:55] = 110   # solo le palpebre
    dito = volto.copy()
    dito[28:40] = 110                                   # copre anche il naso
    for secondo, atteso in ((chiusi, True), (dito, False)):
        lv = LivenessChecker()
        lv.osserva(0.31, box, 0.0, volto)
        lv.osserva(0.10, box, 0.1, secondo)
        assert lv.is_alive() is atteso


def test_volto_vincitore():
    from modules.face_match import vincitore
    assert vincitore(["a", "a", "a", None, "b"], 3, 2) == "a"
    assert vincitore(["a", "a", "a", "b", "b"], 3, 2) == ""
    assert vincitore(["a", "a", None], 3, 2) == "" and vincitore([], 1, 0) == ""


def test_volti_nomi_ed_esiti():
    if _manca("numpy"):
        return
    from modules.face_engine import FaceEngineFacade

    class Dlib:
        storage_dir = "/tmp"

        def delete_user(self, n):
            return {"ok": False}

        def rename_user(self, a, b):
            return {"ok": True}

        def reload_library(self):
            pass
    f = FaceEngineFacade({"engine": "dlib"}, dlib_recognizer=Dlib())
    assert f._sanitize_name(" Anna Rossi/.. ") == "Anna_Rossi"
    assert f.delete_user("x") is False
    assert f.rename_user("a", "b") is True


def test_tts_senza_internet_passa_a_piper():
    from modules import tts as t
    vecchia = t.EDGE_ATTESA_SEC
    t.EDGE_ATTESA_SEC = 0.2
    try:
        x = t.Tts(enabled=False)
        x.cache_dir = tempfile.mkdtemp()
        giri = []
        fine = threading.Event()

        def appesa(_testo):
            giri.append(1)
            fine.wait(5)
            return False
        x.prepara = appesa
        t0 = time.monotonic()
        assert x._speak_edge("ciao") is False
        assert x._speak_edge("altra frase") is False  # in pausa: non riprova
        assert time.monotonic() - t0 < 1.0 and len(giri) == 1
        fine.set()
    finally:
        t.EDGE_ATTESA_SEC = vecchia


def test_nfc_una_sola_apertura():
    main = (ROOT / "main.py").read_text(encoding="utf-8")
    corpo = main.split("def _on_nfc_tag", 1)[1].split("\n    def ", 1)[0]
    ramo = corpo.split("handler(uid)", 1)[1].split("rec = ", 1)[0]
    assert "return" in ramo
    assert "rest_ok" not in (ROOT / "screens" / "nfc.py").read_text(encoding="utf-8")


def test_segreti_non_nei_log():
    main = (ROOT / "main.py").read_text(encoding="utf-8")
    assert 'cmd MQTT ignorato: %s", payload' not in main
    assert '4-8 cifre): %r", pin' not in main


def test_json_atomico():
    from modules.atomico import leggi_json, scrivi_testo
    p = Path(tempfile.mkdtemp()) / "x.json"
    assert leggi_json(p, list) is None
    scrivi_testo(p, json.dumps([1]))
    assert stat.S_IMODE(p.stat().st_mode) == 0o600
    p.write_text("{}")  # tipo sbagliato: usa la copia
    assert leggi_json(p, list) == [1]
    assert not p.with_name("x.json.tmp").exists()


def _badge(uid):
    return type("Tag", (), {"identifier": bytes.fromhex(uid)})()


def test_nfc_badge_appoggiato_vale_una_volta():
    from modules.nfc_reader import NfcReader
    letti = []
    r = NfcReader(cooldown_sec=0.2, on_tag=letti.append)
    for _ in range(8):  # resta sul lettore ben oltre l'attesa
        r._on_connect(_badge("04aabbcc"))
        time.sleep(0.05)
    assert letti == ["04aabbcc"]
    time.sleep(0.25)  # tolto e riappoggiato
    r._on_connect(_badge("04aabbcc"))
    assert len(letti) == 2


def test_nfc_iscrizione_non_apre():
    from modules.nfc_reader import NfcReader, uid_casuale
    letti, esito = [], []
    r = NfcReader(on_tag=letti.append)
    r.is_reader_ready = lambda: True
    t = threading.Thread(target=lambda: esito.append(r.enroll_next(2.0)))
    t.start()
    time.sleep(0.1)
    r._on_connect(_badge("04aabbcc"))
    t.join(2)
    r._on_connect(_badge("04aabbcc"))  # ancora appoggiato
    assert esito == ["04aabbcc"] and letti == []
    assert uid_casuale("08A1B2C3")
    assert not uid_casuale("04aabbcc") and not uid_casuale("08a1b2c3d4e5f6")


def test_badge_e_pin_ospite_sopravvivono_a_un_file_rovinato():
    from modules.guest_pin import GuestPinManager
    from modules.nfc_reader import NfcLibrary
    d = Path(tempfile.mkdtemp())
    NfcLibrary(str(d / "nfc.json")).add("04AABBCC", "Mario")
    (d / "nfc.json").write_text('{"04')
    assert NfcLibrary(str(d / "nfc.json")).find_by_uid("04aabbcc")["nome"] == "Mario"
    g = GuestPinManager(str(d / "ospiti.json"))
    rid, pin = g.create("Idraulico", max_uses=1)
    (d / "ospiti.json").write_text("")
    g = GuestPinManager(str(d / "ospiti.json"))
    assert g.try_match(pin, consume=False)["id"] == rid
    assert g.consuma(rid) and not g.consuma(rid)
    assert g.try_match(pin) is None


def test_pin_banali_e_prefissi_rifiutati():
    if _manca("bcrypt"):
        return
    from modules import pin_manager as pm
    vecchio, pm.USERS_FILE = pm.USERS_FILE, Path(tempfile.mkdtemp()) / "users.json"
    try:
        m = pm.PinManager({})
        for pin in ("1234", "9876", "0000", "121212"):
            assert pm.pin_banale(pin) and not m.set_user_pin("Luca", pin)["ok"]
        assert m.set_user_pin("Luca", "2580")["ok"]
        assert m.set_user_pin("Luca", "258013")["ok"]  # il proprio si allunga
        assert m.set_user_pin("Luca", "2580")["ok"]
        assert not m.set_user_pin("Anna", "258099")["ok"]
        assert m.rifiuto("25801") and not m.rifiuto("739164")
    finally:
        pm.USERS_FILE = vecchio


def test_pin_blocco_sempre_piu_lungo():
    if _manca("bcrypt"):
        return
    from modules.pin_manager import PinManager
    m = PinManager({"max_tentativi": 5, "lockout_secondi": 300})
    durate = []
    for _ in range(5):
        for _ in range(5):
            m.register_failure()
        durate.append(round(m.lockout_remaining, -1))
    assert durate == [300, 600, 1200, 2400, 3600]
    m._lockout_until = 0.0
    m.registra_successo()
    for _ in range(5):
        m.register_failure()
    assert m.lockout_remaining <= 300


def test_chiamata_si_sente_solo_il_primo_che_risponde():
    if _manca("numpy"):
        return
    import asyncio
    from modules.livekit_client import LiveKitSubscribeClient

    class Audio:
        def __init__(self):
            self.voci, self.fermate = [], 0

        def feed_webrtc_pcm(self, pcm, rate, canali):
            self.voci.append(pcm)

        def stop_webrtc(self):
            self.fermate += 1

    class Rtc:
        @staticmethod
        async def AudioStream(track, **_):
            for _ in range(3):
                await asyncio.sleep(0)
                yield type("E", (), {"frame": type("F", (), {"data": track})()})()
    ab = Audio()
    lk = LiveKitSubscribeClient(audio_backchannel=ab)
    assert lk.rispondente == ""
    lk._in_linea = ["ha-uno", "ha-due"]

    async def prova():
        await lk._consume_audio(Rtc, b"due", "ha-due")
        assert ab.voci == [] and ab.fermate == 0
        await lk._consume_audio(Rtc, b"uno", "ha-uno")
    asyncio.run(prova())
    assert ab.voci == [b"uno"] * 3 and ab.fermate == 1


def test_saluti_naturali_e_senza_ripetizioni():
    import datetime as dt
    from modules.greetings import all_greetings, build_greeting

    mattina = dt.datetime(2026, 12, 26, 9, 0)
    viste = [build_greeting("Mario", "M", now=mattina) for _ in range(8)]
    for a, b in zip(viste, viste[1:]):
        assert a != b, f"ripetizione consecutiva: {a}"
    tutte = all_greetings("Mario", "M")
    assert len(tutte) >= 10
    assert all("Mario" in f for f in tutte)


def test_tts_voce_italiana_predefinita():
    from modules import tts
    assert tts.EDGE_DEFAULT_VOICE == "it-IT-IsabellaNeural"
