# Videocitofono — Postazione Esterna (Raspberry Pi 5)

Applicazione GUI Kivy per il pannello esterno del videocitofono. Gestisce:

- Pulsanti chiamata per nominativo (Famiglia X, Appartamento Y, ...)
- Apertura via **PIN** numerico (hash bcrypt + lockout)
- Apertura via **riconoscimento facciale** (ArcFace, con dlib come alternativa)
- Apertura via **badge NFC** (PN532 su USB)
- **Relè locale su GPIO12/13**: PIN, NFC e volto aprono anche se Home Assistant è giù
- **Gestione luminosità adattiva**: schermo a luminosità ridotta a riposo, piena luminosità su tocco o **rilevamento movimento** dalla camera
- **Screensaver** con orologio dopo inattività (risvegliato anche dal movimento)
- Pubblicazione eventi MQTT verso Home Assistant (`cmd_secret` sui comandi)
- Videochiamata **LiveKit** (camera + mic, AEC PipeWire)
- Chiamata diretta script HA via REST API (best-effort: l'apertura non dipende da HA)

## Struttura

```
installer-rpi/
├── app/
│   ├── main.py                 # punto d'ingresso: stato, eventi, comandi MQTT
│   ├── videocitofono.kv        # aspetto di tutte le schermate
│   ├── config/                 # config.example.yaml, da copiare in config.yaml
│   ├── screens/                # home, chiamata, conversazione, PIN, volto, NFC, admin
│   ├── modules/
│   │   ├── door_gpio.py        # impulso locale su GPIO12/13
│   │   ├── pin_manager.py      # PIN con bcrypt e blocco; guest_pin.py per gli ospiti
│   │   ├── nfc_reader.py       # PN532, con ripristino automatico del lettore
│   │   ├── face_engine.py      # volto: face_arcface.py, o dlib in alternativa
│   │   ├── face_verify.py      # regole di apertura: votazione e battito (liveness.py)
│   │   ├── livekit_client.py   # videochiamata
│   │   ├── mqtt_client.py      # eventi e comandi; cmd_auth.py verifica il token
│   │   ├── connectivity.py     # capisce se Home Assistant c'e' o no
│   │   ├── atomico.py          # scritture che resistono a un distacco di corrente
│   │   └── health.py           # telemetria e stato dei sottosistemi
│   └── assets/                 # icone, sfondi, suoni
├── tests/                      # girano anche senza Raspberry, solo stdlib
├── config/                     # go2rtc, Mosquitto, aggiornamenti automatici
├── systemd/                    # servizio, pairing primo avvio, guardiano kiosk, microfono
└── scripts/
    ├── first-boot.sh           # primo avvio zero-touch (Raspberry Pi Imager)
    ├── pairing_server.py       # server pairing locale (:8765, codice 6 cifre a schermo)
    ├── ota_update.sh           # aggiornamento OTA da HA con rollback automatico
    ├── deploy.sh               # dal Mac: copia, installa, riavvia
    ├── install.sh              # sul Pi: pacchetti, venv, servizi, permessi
    ├── restore-backup.sh       # ripristina un backup giornaliero
    ├── copia-per-ha.sh         # consegna l'ultimo backup al mini PC
    └── diagnose_nfc.sh, face_diag.py   # diagnosi a mano
```

## Installazione su RPi5

### Primo avvio zero-touch (consigliato)

Esegui `scripts/first-boot.sh` (o `./scripts/install.sh` sul Pi): installa tutto, abilita l'annuncio mDNS `_smartofono._tcp` e avvia `smartofono-pairing.service`, mostrando a schermo il **codice monouso a 6 cifre**. Apri Home Assistant, clicca sulla scheda **Smartofono** rilevata e inserisci il codice: MQTT, `cmd_secret` ed endpoint LiveKit vengono scritti automaticamente in `app/config/config.override.yaml` (`0600`). Gli aggiornamenti futuri si eseguono da Home Assistant tramite il pulsante **Aggiorna pannello (OTA)**.

### Deploy automatico (Mac → Pi)

Con il Raspberry acceso e raggiungibile via SSH (chiave già configurata):

```bash
cd installer-rpi
./scripts/deploy.sh
```

Opzionale: `DEPLOY_HOST=192.168.1.x DEPLOY_USER=vinset ./scripts/deploy.sh`

Lo script sincronizza la cartella, esegue `install.sh` (venv, pip, copia in `/opt/videocitofono`), aggiunge la sezione `nfc` da `config.example.yaml` se manca in `config.yaml`, e riavvia `videocitofono.service`.

### Installazione manuale sul Pi

```bash
rsync -avz installer-rpi/ vinset@192.168.1.185:/home/vinset/videocitofono-installer/
ssh vinset@192.168.1.185
cd /home/vinset/videocitofono-installer
./scripts/install.sh
```

Lo script:
- installa pacchetti apt (python3, sdl2, picamera2, font emoji, ecc.)
- copia app in `/opt/videocitofono/app`
- crea venv Python in `/opt/videocitofono/venv` (con `--system-site-packages` per picamera2)
- copia `config.example.yaml` in `config.yaml` se mancante
- installa service systemd `videocitofono.service`

## Prima configurazione

Modificare `/opt/videocitofono/app/config/config.yaml`:

1. **`mqtt.broker`** — di solito `localhost` (mosquitto sulla stessa RPi)
2. **`home_assistant.token`** — Long-Lived Access Token da HA
   (Profilo → in fondo → "Crea token")
3. **`campanelli`** — elenco famiglie/appartamenti
4. **`pin.utenti_bootstrap`** — PIN iniziali (verranno hashati al primo avvio)
5. (opzionale) percorsi script HA `script_apri_porta` / `script_apri_cancello`

## Test manuale

```bash
cd /opt/videocitofono/app
../venv/bin/python3 main.py
```

Per uscire dal fullscreen in test: `Esc` (o disabilitare `ui.fullscreen` in config).

## Avvio service

```bash
sudo systemctl start videocitofono.service
sudo systemctl status videocitofono.service
journalctl -u videocitofono -f
```

## Schermate

| Nome          | Funzione                                                                       |
| ------------- | ------------------------------------------------------------------------------ |
| `home`        | Header + lista campanelli + metodi accesso (PIN/Volto/NFC)                     |
| `calling`     | Chiamata in corso (preview camera locale, timer, annulla, MQTT publish)        |
| `pin`         | Tastierino numerico, verifica bcrypt, lockout dopo N tentativi                 |
| `face`        | Preview camera + verifica del volto (ArcFace o dlib) e battito di ciglia      |
| `nfc`         | Lettura badge dal PN532, con cooldown                                          |
| `result`      | Esito accesso (✓/✗) con auto-return                                            |
| `screensaver` | Orologio + data dopo `screensaver_timeout_sec` (default 60s)                   |

## Apertura senza Home Assistant

PIN, NFC e volto si verificano sul Raspberry. L'impulso esce in locale,
**GPIO12 pin 32** (porta) e **GPIO13 pin 33** (cancello), 1 s, 3,3 V, massa
pin 30/34. HA riceve REST e MQTT solo se è raggiungibile: se è giù l'apertura
avviene lo stesso. Configurazione in `relay:` di `config.yaml`.

Il volto apre solo dopo un **battito di ciglia**, sia dalla schermata Volto sia
con la scansione automatica: ferma le foto, non un video del volto mostrato da un
telefono. Senza dlib il battito non si misura e il volto non apre. Si disattiva
con `face_recognition.liveness_enabled` e `auto_recognize.require_liveness`.
Al buio la schermata Volto diventa bianca e illumina il viso.

**PIN**: quelli banali (cifre uguali o in fila) non si possono creare. Troppi
errori bloccano il tastierino per 5, poi 10, 20, 40 e 60 minuti, con avviso ai
telefoni; un PIN giusto azzera il conto.

**NFC**: i telefoni cambiano UID a ogni lettura, perciò non si possono
registrare come badge.

## Chiamata

Senza risposta si chiude dopo 60 secondi, in conversazione dopo 10 minuti. Se
chi ha risposto perde la rete, il pannello lo aspetta 20 secondi. Se rispondono
in due si sente e si vede solo il primo; l'altro subentra quando il primo esce.

GPIO12 è solo il comando. I 12 V della serratura possono uscire dall'header
dell'HAT PoE (F), così in blackout restano sotto l'UPS dello switch: schema
e specifiche della serratura in
[hardware/SCHEMA-SERRATURA.md](../hardware/SCHEMA-SERRATURA.md).

## Eventi MQTT pubblicati

| Topic                        | Payload                                                                  |
| ---------------------------- | ------------------------------------------------------------------------ |
| `videocitofono/chiamata`     | `{"stato":"chiamata_in_corso","campanello":"famiglia_rossi"}`         |
| `videocitofono/chiamata`     | `{"stato":"annullata","campanello":"famiglia_rossi"}`                 |
| `videocitofono/visitatore/foto` | JPEG 640x360 di chi suona                                             |
| `videocitofono/evento`       | `{"tipo":"pin_blocco","dati":{"minuti":5}}`                            |
| `videocitofono/apertura`     | `{"metodo":"pin","utente":"Admin","scope":"porta"}`                      |
| `videocitofono/evento`       | `{"tipo":"boot","dati":{"versione":"1.5.3"}}`                            |

> Sul lato HA li raccoglie `automation.chiamata_videocitofono`, nel package `installer-ha/packages/automations.yaml.fixed`.

## Roadmap

- [x] UI completa (tutte le schermate)
- [x] PIN con bcrypt + lockout
- [x] MQTT publish chiamata/apertura
- [x] HA REST chiamata script porta/cancello
- [x] Relè GPIO locale (apertura anche con HA giù)
- [x] Camera preview (picamera2 + fallback opencv)
- [x] Screensaver
- [x] Brightness adattiva (idle/active). Il pannello e' OLED e non ha
      backlight: la attenua un overlay nero in alpha, che su un emissivo e'
      fisicamente la cosa giusta
- [x] Motion detector da camera per wake-up automatico
- [x] Recognizer facciale reale (ArcFace, con dlib come alternativa)
- [x] Driver NFC (PN532, su USB e non su I2C)
- [x] Schermata Admin (gestione utenti, enrollment)
- [x] Audio bidirezionale (LiveKit)

## Comportamento luminosità / risveglio

| Evento                                    | Effetto                                                       |
| ----------------------------------------- | ------------------------------------------------------------- |
| Boot                                      | Luminosità piena                                              |
| Tocco schermo                             | Luminosità piena + reset timer idle                           |
| Movimento davanti alla camera             | Luminosità piena + reset timer idle (+ wake da screensaver)   |
| Inattività `idle_dim_sec` (default 20s)   | Riduce a `brightness_idle_pct` (default 20%)                  |
| Inattività `screensaver_timeout_sec` (60s)| Mostra screensaver con orologio                               |
| Inattività `display_off_sec` (180s)       | Spegne l'HDMI (`wlr-randr --off`)                             |
| Chiamata in corso (`calling`)             | Forza luminosità piena, disabilita idle/screensaver           |

Configurabile in `config.yaml` sezioni `ui` e `motion`:

```yaml
ui:
  idle_dim_sec: 20
  screensaver_timeout_sec: 60
  display_off_sec: 180
  brightness_idle_pct: 20
  brightness_active_pct: 100

motion:
  enabled: true
  pixel_thresh: 25          # quanto deve cambiare un pixel per "contare"
  area_thresh_pct: 5.0      # % minima di pixel cambiati per generare evento
  cooldown_sec: 2.0
  tick_hz: 1                # 1 valutazione/sec (picamera a basso consumo)
  wake_screensaver: true    # movimento riporta dalla schermata screensaver
```

> **Backlight**: `install.sh` configura una udev rule + aggiunge l'utente al gruppo `video`,
> permettendo la scrittura di `/sys/class/backlight/<dev>/brightness` senza sudo.
> Su display HDMI senza interfaccia backlight standard, il modulo cade su `vcgencmd display_power`
> (solo on/off) o no-op (solo log).

## Schermata Admin

Dalla Home, 5 tocchi in 3 secondi sulla fascia alta (~12%) aprono il PIN.
Solo un utente con `ruolo: admin` entra in Admin (iscrizione/revoca PIN, NFC, volto). Un PIN ospite o utente normale non apre la porta in questo percorso.

Reed antimanomissione GPIO27: `tamper.enabled` resta `false` finché il contatto non è montato.

## Copie di sicurezza e aggiornamenti

L'app fa una copia al giorno in `/opt/videocitofono/backups` e ne tiene 7. Ogni
mattina Home Assistant preleva l'ultima (`installer-ha/pyscript/copia_pi.py`,
istruzioni in `installer-ha/README.md`). Per ripristinarla su un Pi nuovo:
`sudo ./scripts/restore-backup.sh vc-backup-....tar.gz`.

`unattended-upgrades` installa da solo i soli aggiornamenti di sicurezza di
Debian, senza riavviare. Kernel, firmware e pacchetti Raspberry Pi restano a
mano. Prova: `sudo unattended-upgrade --dry-run --debug`; registro in
`/var/log/unattended-upgrades/`.

## Soak 48 h dopo ciclo PoE

Dopo un distacco/riattacco PoE, lasciare l'impianto 48 h e verificare: servizio `videocitofono` attivo, NFC in ascolto, temperatura < 70 °C, nessun `over-current` USB ripetuto, backup giornaliero presente, HA health `status_summary=ok`.

## Note tecniche

- **Font emoji**: i pulsanti usano emoji unicode (🔔, ⌫, ✓, ✗). Servono `fonts-noto-color-emoji` (installati dal `install.sh`).
- **Cursore mouse**: nascosto con `Window.show_cursor=False` se `ui.cursor=false`.
- **Risoluzione**: schermo 5.5" tipico 1280×720 o 1920×1080. Ricalibrare `dp` se necessario tramite `Config.set('graphics', 'density', ...)`.
- **Anteprima dal vivo nella dashboard**: la dà `go2rtc` (stream `pi5cam_h264`), acceso solo mentre qualcuno guarda. La chiamata passa invece da LiveKit.
