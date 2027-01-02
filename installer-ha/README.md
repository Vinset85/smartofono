# Unità interna — Home Assistant

Questa è la parte che sta in casa: i package che definiscono entità e
automazioni, i pyscript che fanno il lavoro, le card della dashboard e lo stack
LiveKit per le videochiamate.

## Prerequisiti

- **Home Assistant OS** (collaudato su HAOS x86_64 su mini PC)
- add-on **Mosquitto broker** (o broker MQTT esterno raggiungibile)
- certificati TLS in `/ssl/fullchain.pem` e `/ssl/privkey.pem` (es. add-on **Duck DNS** o Let's Encrypt)
- **port-forward sul router** verso l'IP LAN di HA: TCP `443` (e `80` opzionale), UDP `8100`, TCP `7881`, UDP `3478`, TCP `5349` (dettagli in [livekit/README.md](livekit/README.md))
- solo per l'installazione **manuale (legacy)**: integrazione **Pyscript** (da HACS) e add-on **Advanced SSH & Web Terminal**

## Installazione Plug & Play (consigliata)

1. **Add-on LiveKit**: aggiungi `https://github.com/Vinset85/smartofono` in **Impostazioni → Componenti aggiuntivi → Repository** e installa **Smartofono LiveKit** (avvia `redis`, `livekit-server`, `egress`, `token-issuer` e `Caddy` in un unico container gestito dal Supervisor, senza avvisi *Sistema non supportato*).
2. **Integrazione HACS**: aggiungi `https://github.com/Vinset85/smartofono` in **HACS → Repository personalizzati** (*Integrazione*), installa **Smartofono** e riavvia HA. Il Raspberry Pi viene rilevato automaticamente via mDNS (`_smartofono._tcp.local.`), con Config Flow grafico, card Lovelace autoinstallante, notifiche push con foto, registro eventi, voce notturna, TV PiP, copia giornaliera, icone/sfondi e servizi NFC/volti/PIN ospiti.
3. **Pairing zero-touch e OTA**: al primo avvio il Raspberry Pi mostra a schermo un codice monouso a 6 cifre (`smartofono-pairing.service`). Inserendolo nel Config Flow di **Smartofono** (o via servizio `smartofono.abbina_pannello`), HA rileva automaticamente il proprio IP LAN e le credenziali MQTT e invia tutto al Pi in `config.override.yaml` (`0600`). Gli aggiornamenti successivi del Pi si lanciano direttamente da HA con il pulsante **Aggiorna pannello (OTA)** (`smartofono.aggiorna_pannello`), con rollback automatico in caso di errore.

Per migrare un'installazione esistente dai container Docker manuali all'add-on Supervisor: `./scripts/install-livekit-addon.sh`.

---

## Installazione manuale (legacy con `packages/` e `pyscript/`)

L'installer gira **sull'host di Home Assistant**, non dal Mac: ha bisogno di
vedere `/config`. Dal terminale dell'addon SSH, con la cartella del progetto
raggiungibile:

```bash
cd installer-ha
cp secrets.yaml.example /config/secrets.yaml   # e riempilo
./install.sh
```

Se la configurazione non sta in `/config`, passa il percorso:
`HA_CONFIG=/percorso ./install.sh`.

Lo script copia i package, i pyscript, gli asset di `www/`, le card, i temi e i
default, poi **controlla che in `secrets.yaml` ci siano tutte le chiavi che i
package richiedono**. Quel controllo è il motivo per cui esiste: i package
usano `!secret`, e una chiave che manca non dà un errore di configurazione, dà
un Home Assistant che non riparte — e lo scopri col sistema già giù.

Non riavvia HA da solo. Dopo l'installazione: **Impostazioni > Sistema >
Riavvia**, e le card custom vanno aggiunte a mano in **Impostazioni >
Dashboard > Risorse** come `/local/<nome>.js`, tipo "modulo JavaScript".

## Struttura

```
installer-ha/
├── install.sh                  prima installazione, sull'host di HA
├── deploy.sh                   aggiornamenti successivi, dal Mac via SSH
├── secrets.yaml.example        le chiavi da generare, senza valori
├── personale.example.json      nomi e dominio veri al posto dei segnaposto
├── packages/                   *.fixed: entità, automazioni e script di HA
├── pyscript/                   la logica: registro chiamate, NFC, volti, PIN
│                               ospiti, audit, voce notturna, icone, TV
├── www/                        le card custom, SDK LiveKit, suoneria
├── lovelace/                   la dashboard completa, da adattare
├── themes/                     Minimal, Minimal Schermo e Atrio
├── config/                     go2rtc e i default del pannello
├── livekit/                    lo stack delle videochiamate (Docker)
├── scripts/                    quello che usa deploy.sh, e il deploy di LiveKit
└── tests/                      template, deploy e sicurezza (solo stdlib)
```

I file in `packages/` hanno estensione `.fixed` e l'installer la toglie quando
li copia: in `/config/packages/` arrivano come `configuration.yaml`,
`automations.yaml` e `scripts.yaml`.

## Aggiornare

```bash
./deploy.sh --prova    # dice cosa cambierebbe
./deploy.sh
```

Lo script sostituisce una per una le automazioni e gli script del videocitofono
e lascia stare tutto il resto dell'impianto. Fa una copia in
`/config/vc-backups/`, chiede a Home Assistant se la configurazione è valida e,
se non lo è, rimette i file di prima. Non riavvia niente e non modifica
`configuration.yaml`: se lì manca un helper o un sensore, lo segnala.

Nel repository nomi e dominio sono inventati. Quelli veri vanno in
`personale.json` (modello: `personale.example.json`), che git ignora e che il
deploy applica al volo.

## I segreti

Nel repository non c'è nessuna credenziale: `secrets.yaml.example` elenca le
chiavi con un segnaposto al posto del valore. Quelle che vanno **generate** e
non recuperate da qualche parte sono `vc_egress_secret` e
`videocitofono_cmd_secret`, più i segreti di LiveKit, che stanno
in `/addons/livekit/.secrets` sull'host:

```bash
openssl rand -hex 32
```

## Copie di sicurezza

`pyscript/copia_pi.py` porta ogni mattina alle 9:30 l'ultima copia del Pi in
`/config/vc-backups/pi` e avvisa i telefoni se non ci riesce. Usa una chiave sua,
da creare una volta sola dentro Home Assistant:

```bash
mkdir -m 700 /config/.ssh-videocitofono && cd /config/.ssh-videocitofono
ssh-keygen -t ed25519 -N '' -C copie-videocitofono -f id_ed25519
ssh-keyscan -t ed25519 192.168.1.185 > known_hosts
```

La parte pubblica va in `~/.ssh/authorized_keys` del Pi, su una riga sola, con i
limiti che le permettono soltanto di leggere le copie:

```
restrict,from="192.168.1.160",command="/opt/videocitofono/scripts/copia-per-ha.sh" ssh-ed25519 AAAA... copie-videocitofono
```

Le copie del Pi entrano così anche nella copia automatica di Home Assistant
(Impostazioni → Sistema → Backup), che va tenuta attiva, cifrata e con una
destinazione fuori casa. La chiave di cifratura va conservata altrove: senza,
le copie non si aprono.

## MQTT

Il pannello e Home Assistant si parlano su MQTT sotto il prefisso
`videocitofono/`. I gruppi, come stanno nel codice:

| Prefisso | Direzione | A cosa serve |
|---|---|---|
| `cmd/...` | HA → pannello | comandi: apri, parla, risveglia, ricarica config |
| `chiamata`, `apertura`, `evento` | pannello → HA | cosa è accaduto al cancello |
| `visitatore/foto` | pannello → HA | foto JPEG di chi suona, per la notifica sui telefoni |
| `responder/audio`, `responder/video`, `talkback/audio` | nei due versi | la conversazione |
| `nfc/...`, `volti/...`, `guest_pins/...` | nei due versi | anagrafiche: badge, volti, PIN ospiti |
| `health`, `status`, `logs`, `audit`, `anomaly` | pannello → HA | diagnostica e registro |

L'elenco esatto dei topic sta in `installer-rpi/app/modules/mqtt_client.py` e
nei pyscript che li ascoltano: è lì che va guardato, perché una tabella scritta
a mano si scolla dal codice al primo topic nuovo.

## Cosa è pubblico e cosa no

Tutto quello che sta in `/config/www` è leggibile da Internet **senza login**
sotto `/local/`. Per questo il registro delle chiamate sta fuori, in
`/config/videocitofono_registro.json`, e i filmati, che invece devono stare lì
per poterli riprodurre, hanno nel nome una parte casuale. L'anteprima dal vivo
passa da Caddy solo con una firma rilasciata da Home Assistant.

## Cosa l'installer non fa, e perché

- **non installa gli addon**: su HAOS passano dall'UI o dall'API del supervisor
  con un token dedicato, che è un altro giro di autenticazione;
- **non installa HACS**: la sua prima installazione è interattiva e vuole
  un'autenticazione GitHub;
- **non tocca i certificati**: restano al setup di HA con DuckDNS e Let's
  Encrypt;
- **non crea gli helper a mano**: `input_text`, `input_select` e
  `input_boolean` li definiscono i package, quindi arrivano col riavvio.
