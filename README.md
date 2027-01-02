# Smartofono

Videocitofono da incasso con pannello in vetro a filo muro, costruito attorno a
un **Raspberry Pi 5** e integrato in **Home Assistant**. Non è un prodotto
commerciale modificato: sono il progetto meccanico, i disegni di produzione e il
software, nati insieme per un impianto che funziona.

<p align="center">
  <img src="hardware/render/riposo-frontale.jpg?nfc=archi" alt="Pannello a filo muro" width="380">
</p>

<p align="center">
  <img src="hardware/render/func-1-giorno-riposo.jpg?nfc=archi" width="19%" alt="Riposo di giorno">
  <img src="hardware/render/func-2-giorno-chiamata.jpg?nfc=archi" width="19%" alt="Chiamata">
  <img src="hardware/render/func-3-notte-piena.jpg?nfc=archi" width="19%" alt="Notte a piena luce">
</p>

<p align="center">
  <img src="hardware/render/fronte-a-muro.jpg?nfc=archi" width="32%" alt="All'ingresso">
  <img src="hardware/render/riposo-tre-quarti.jpg?nfc=archi" width="32%" alt="Tre quarti">
  <img src="hardware/render/inst-5-finito.jpg?nfc=archi" width="32%" alt="Posa finita">
</p>


Dalla parte esterna c'è un vetro nero da 100 x 240 x 2 mm, con un display OLED
da 5,5 pollici incollato dietro, la camera, il lettore NFC e l'audio
bidirezionale. Dall'interno, Home Assistant squilla sui tablet di casa, mostra
il video, apre il cancello e tiene il registro delle chiamate con i filmati.

L'unico dettaglio visibile del montaggio è una **fessura d'ombra di 3 mm** su
tutto il perimetro, che è anche la via d'aria: le feritoie di ventilazione si
affacciano lì dentro e guardando il pannello di fronte non si vedono. La cassa
è ventilata e progettata per **IP44 in posa riparata**, non per IP65: il
perché è in [hardware/README.md](hardware/README.md#acqua-e-polvere-ip44-non-ip65).

---

## Funzionalità e potenzialità

### Videochiamata e audio bidirezionale
- **Chiamata audio/video in tempo reale (LiveKit WebRTC)** con simulcast H.264, bassa latenza e cancellazione eco (AEC PipeWire) sul pannello.
- **Notifiche istantanee su smartphone e tablet** con **foto del visitatore** allegata e risposta diretta da Home Assistant (con gestione autoplay anche su iOS in risparmio energetico).
- **Un solo rispondente alla volta**, ripresa automatica in caso di breve caduta di rete, timeout di sicurezza e **registro chiamate** con storico eventi e clip video.
- **Voce guida italiana naturale** (`it-IT-IsabellaNeural` con cache locale e fallback offline Piper) e saluti personalizzati per ogni utente.

### Controllo accessi multi-modalità
- **PIN personali e PIN ospiti a scadenza** (creabili da Home Assistant o dal pannello Admin), con verifica in background, rifiuto codici banali e blocco progressivo anti-brute-force con notifica.
- **Badge NFC (PN532)**: apertura istantanea, iscrizione guidata da pannello e filtro anti-UID casuali dei telefoni.
- **Riconoscimento facciale locale** (ArcFace / dlib) con **anti-spoofing (battito di ciglia)** e **illuminazione schermo automatica al buio**.
- **Funzionamento autonomo anche senza Home Assistant**: relè porta/cancello su GPIO locale, PIN/NFC/volto e audio funzionano anche a server spento o rete assente.

### Sicurezza, sensori e affidabilità
- **Sensore porta aperta (`GPIO 22`, NC con debounce)**: stato porta in tempo reale in Home Assistant (`binary_sensor.porta_videocitofono`), **avviso se la porta resta aperta oltre 3 minuti** (con rimozione automatica alla chiusura), **alert apertura senza sblocco** e **chiusura immediata della chiamata** quando il visitatore entra fisicamente.
- **Antimanomissione (`GPIO 27`, NC)**: allarme immediato in caso di apertura della cassa o taglio cavo.
- **Diagnostica continua e watchdog**: monitoraggio temperatura, alimentazione, over-current USB, stato camera/NFC/MQTT/LiveKit e recupero automatico dei sottosistemi.
- **Backup automatici** giornalieri di configurazione, utenti, badge e volti.

---

## Com'è fatto

```
hardware/                         progetto meccanico: parametri, disegni, modello 3D, render
installer-rpi/                    app sul pannello (Python + Kivy), installer e annuncio mDNS
custom_components/smartofono/     integrazione Home Assistant (HACS, Config Flow, Zeroconf, card automatica)
smartofono_livekit/               add-on Supervisor unificato Smartofono LiveKit (100% supportato)
installer-ha/                     package, pyscript legacy, card e script di deploy
```

## Installazione Plug & Play su Home Assistant

Per riprodurre il progetto senza modifiche manuali a YAML, senza copie in `/config/www` e mantenendo Home Assistant **100% supportato**:

### Prerequisiti per una nuova installazione

1. **Broker MQTT**: installa l'add-on **Mosquitto broker** su Home Assistant e crea un utente dedicato per il pannello (es. `videocitofono`).
2. **Certificati TLS in `/ssl`**: installa l'add-on **Duck DNS** (o Let's Encrypt) in modo da avere `/ssl/fullchain.pem` e `/ssl/privkey.pem` validi per il tuo dominio (es. `tuodominio.duckdns.org`).
3. **Port-forward sul router** verso l'IP LAN di Home Assistant (tutte porte singole, nessun intervallo):

   | Porta WAN → LAN | Protocollo | Uso |
   |---|---|---|
   | `443` | TCP | HTTPS Caddy (Home Assistant + LiveKit signaling + token) |
   | `80` | TCP | Redirect HTTP → HTTPS (opzionale) |
   | `8100` | UDP | LiveKit RTP/RTCP single-port mux |
   | `7881` | TCP | LiveKit ICE/TCP fallback (reti che bloccano UDP) |
   | `3478` | UDP | TURN UDP (chiamate da 4G/5G o reti restrittive) |
   | `5349` | TCP | TURN TLS |

4. **Allineamento segreti automatico (Pairing zero-touch)**:
   - Al primo avvio, l'add-on **Smartofono LiveKit** genera automaticamente `livekit_api_secret`, `token_issuer_secret` ed `egress_secret`.
   - Sul Raspberry Pi, `smartofono-pairing.service` mostra un **codice monouso a 6 cifre direttamente a schermo**; inserendolo nel Config Flow di Home Assistant vengono inviati automaticamente al Pi l'IP LAN di HA, le credenziali MQTT, `cmd_secret` e gli endpoint LiveKit (`config.override.yaml` con permessi `0600`), senza modificare file a mano.

### Procedura (3 passaggi)

1. **Stack video (Add-on Supervisor)**
   - In Home Assistant: **Impostazioni → Componenti aggiuntivi → Raccolta → ⋮ → Repository** → aggiungi `https://github.com/Vinset85/smartofono`.
   - Installa **Smartofono LiveKit**, inserisci il dominio (es. `tuodominio.duckdns.org`), l'IP LAN di HA e l'IP del Raspberry Pi, poi avvialo.
2. **Integrazione Smartofono (HACS)**
   - In **HACS → ⋮ → Repository personalizzati** aggiungi `https://github.com/Vinset85/smartofono` (categoria *Integrazione*), installa **Smartofono** e riavvia Home Assistant.
   - La card Lovelace (`vc-livekit-call.js`) e l'SDK `livekit-client` vengono registrati automaticamente.
3. **Raspberry Pi (first-boot + pairing + OTA)**
   - Avvia il Raspberry Pi con `installer-rpi/scripts/first-boot.sh` (o `./installer-rpi/scripts/install.sh`): il Pi annuncia `_smartofono._tcp.local.` e mostra a schermo il **codice a 6 cifre**.
   - In Home Assistant clicca **"Nuovo dispositivo rilevato: Smartofono → Configura"** e inserisci il codice a schermo: il pannello si configura e si riavvia da solo (entità, notifiche push con foto, registro eventi in `.storage`, voce notturna, TV PiP, copia giornaliera, icone/sfondi, servizi NFC/volti/PIN ospiti e **aggiornamenti OTA** dal pulsante `Aggiorna pannello (OTA)` con rollback automatico).

### hardware — il pannello

Tutte le quote nascono da **un unico file di parametri**, quindi i disegni 2D e
il modello 3D non possono divergere. `parametri.py` non si limita a tenere i
numeri: cerca le compenetrazioni fra componenti e **esce con errore** se due
pezzi occupano lo stesso volume. È il controllo che ha fatto emergere la metà
degli errori di questo progetto, compreso un altoparlante che collideva con la
camera e una squadretta che finiva sotto il disco NVMe.

| Documento | Cosa contiene |
|---|---|
| [hardware/README.md](hardware/README.md) | il progetto e il perché di ogni scelta |
| [hardware/PRODUZIONE.md](hardware/PRODUZIONE.md) | cosa ordinare, a chi, cosa controllare |
| [hardware/ASSEMBLAGGIO.md](hardware/ASSEMBLAGGIO.md) | il montaggio, passo per passo |
| [hardware/COMPONENTI.md](hardware/COMPONENTI.md) | distinta elettronica: datasheet, link, prezzi indicativi |
| [hardware/SCHEMA-SERRATURA.md](hardware/SCHEMA-SERRATURA.md) | 12 V della serratura dall'HAT PoE, specifiche e schema |
| [hardware/MISURE.md](hardware/MISURE.md) | il rilievo col calibro dei pezzi reali |

Per rigenerare disegni e modello dopo una modifica alle quote:

```bash
cd hardware
python3 parametri.py      # verifica le interferenze, esporta le quote
python3 genera_dxf.py     # i sette DXF
python3 anteprime.py      # i PNG di controllo
./genera_3d.sh            # render e STL (richiede OpenSCAD)
python3 verifica_cad.py   # i file scritti dicono quello che dicono i parametri?
```

I due script intermedi hanno bisogno di `ezdxf` e `matplotlib`:

```bash
python3 -m venv .venv-cad && .venv-cad/bin/pip install ezdxf matplotlib
```

### installer-rpi — il pannello esterno

Applicazione Kivy a schermo intero. Quello che fa, nell'ordine in cui lo si
incontra usandolo: mostra l'indirizzo a riposo, squilla su Home Assistant
quando si tocca un campanello, apre la conversazione audio-video, e apre il
cancello da PIN, da badge NFC o riconoscendo un volto.

```bash
cd installer-rpi
cp app/config/config.example.yaml app/config/config.yaml
# compila almeno le sezioni mqtt, home_assistant e campanelli
sudo ./scripts/install.sh
```

### installer-ha — la parte interna

```bash
cd installer-ha
cp secrets.yaml.example /config/secrets.yaml   # e riempilo
./install.sh
```

L'installer copia package, pyscript, card e temi, poi **controlla che in
`secrets.yaml` ci siano tutte le chiavi** che i package richiedono: senza
quelle Home Assistant non riparte, ed è un errore che si scopre col sistema
già giù.

---

## Hardware

La distinta completa (specifiche dai datasheet, link di acquisto, prezzi
indicativi) è in [hardware/COMPONENTI.md](hardware/COMPONENTI.md).

| Componente | Modello | Note | Indicativo |
|---|---|---|---|
| Single board computer | Raspberry Pi 5 8 GB | Bookworm 64 bit, avvio da NVMe | € 97 |
| Alimentazione e rete | PoE HAT (F) Waveshare | un cavo solo fino al pannello | € 20 |
| Display | AMOLED 5,5" 1080×1920, HDMI + touch USB | emissivo: il nero è spento | € 93 |
| Camera | Raspberry Pi Camera Module 3 (IMX708) | variante standard, non wide | € 30 |
| NFC | PN532 su USB | l'antenna non è centrata sul PCB | € 16 |
| Audio | Raspiaudio Mic+ V3 + cassa 3 W 8 Ω | cancellazione d'eco in PipeWire | € 36 |
| Scheda NVMe | GeeekPi N05 M.2 2230/2242 | SSD a parte | € 14 |
| Unità interna | Home Assistant OS | MQTT, LiveKit | — |

Il display è **OLED e non IPS**, nonostante la scheda prodotto dica entrambe le
cose. Lo dimostrano due prove indipendenti, raccontate in
[hardware/README.md](hardware/README.md): il pannello nudo misura 0,4 mm col
calibro, troppo poco per starci un backlight, e il nero **resta nero guardando
lo schermo di sbieco a 45°**, dove un IPS perde l'allineamento dei cristalli e
schiarisce. Cambia due cose concrete: la luminosità notturna si abbassa in
software, senza un pin dedicato, e il **burn-in** diventa l'unico rischio da
mitigare.

---

## Stato

Il **progetto meccanico è completo e verificabile**: i sette disegni, il modello
3D e gli STL si rigenerano da zero e il controllo interferenze passa. Il rilievo
col calibro dei componenti reali è finito, quindi il vetro — il pezzo
irreversibile — si può ordinare.

Il **software gira su un impianto reale** da mesi: chiamata, video, apertura
cancello, NFC, PIN, riconoscimento facciale, registro chiamate con i filmati,
annunci vocali, pannello di salute.

PIN, NFC, volto e **apertura della porta** restano sul Raspberry anche se
Home Assistant è giù: l'impulso esce da **GPIO12** (pin 32). La serratura
12 V si può alimentare dall'header dell'HAT PoE, così in blackout resta
sotto lo stesso UPS dello switch: schema e specifiche in
[hardware/SCHEMA-SERRATURA.md](hardware/SCHEMA-SERRATURA.md).
La videochiamata e le notifiche sul telefono, invece, passano da HA.

Resta aperto:

- il **reed switch** antimanomissione è previsto nel telaio ma non acquistato;
- alcune prove a banco elencate in [hardware/MISURE.md](hardware/MISURE.md):
  il touch attraverso il vetro, la portata NFC attraverso vetro e alluminio,
  la prova termica a scatola chiusa.

---

## Replicarlo

Il progetto nasce per un muro in particolare, ma le quote sono tutte
parametriche: cambiare la larghezza del vetro o la profondità della cassa è una
riga in `hardware/parametri.py`, e i disegni seguono. Due cose vanno comunque
adattate:

- **gli indirizzi di rete**. Gli script usano `${VAR:-default}` e i default
  sono della rete di sviluppo: si passano da variabile d'ambiente, per esempio
  `HA_HOST=192.168.0.10 ./deploy.sh`;
- **i segreti**. Non ce n'è nessuno nel repository: `secrets.yaml.example`
  elenca le chiavi da generare, e i segreti di LiveKit si fanno con
  `openssl rand -hex 32`.

---

## Crediti e licenza

Le icone in `installer-rpi/app/assets/avatars/` vengono da
[Icons8](https://icons8.com) e restano soggette alla loro licenza: se usi questo
progetto, l'attribuzione a Icons8 va mantenuta oppure le icone vanno sostituite.
I dettagli sono in [NOTICE](NOTICE).

Il resto — disegni, parametri, codice e documentazione — è pubblicato con
licenza MIT: vedi [LICENSE](LICENSE).
