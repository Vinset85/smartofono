"""Picture-in-picture sulle Android TV, fuori da Home Assistant.

Le TV (provato su Xiaomi MiTV-MSSP2 e MSSP3) ricevono l'overlay da
PiPup, app che disegna sopra qualunque programma. Home Assistant non deve
essere aperto sulla TV.

Prima installazione, una volta per TV: PiPup (fork con WebView,
https://github.com/desertblade/PiPup/releases), permesso "Mostra sopra
altre app", porta 7979. Senza quell'app Android non lascia comparire
un riquadro sopra le altre applicazioni.

- pyscript.videocitofono_tv_pip modo=show|hide
- pyscript.videocitofono_tv_action nonce, azione: apri|chiudi|risposto_audio|risposto_video
"""

import base64
import importlib.util
import json
import os
import time
from pathlib import Path
from urllib.parse import urlencode

_spec = importlib.util.spec_from_file_location(
    "vc_tv_http_raw", "/config/pyscript/modules/vc_tv_http.py"
)
_http = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_http)


def _pick(obj, key, default=None):
    """Niente .get: pyscript lo interpreta come lettura di stato."""
    if obj is None:
        return default
    try:
        if key in obj:
            return obj[key]
    except Exception:
        return default
    return default


PIP_PORT = 7979
POPUP_ID = "videocitofono"
TV_PAGE = "http://192.168.1.185:8091/"
_NONCES = {}


def _origin():
    try:
        raw = json.loads(Path("/config/.storage/core.config").read_text(encoding="utf-8"))
        data = _pick(raw, "data") if isinstance(raw, dict) else {}
        data = data or {}
        for key in ("external_url", "internal_url"):
            url = str(_pick(data, key) or "").strip().rstrip("/")
            if url.startswith("http"):
                return url
    except Exception as err:
        log.warning(f"tv pip origin: {err}")  # noqa: F821
    return ""


def _tv_mac():
    """Indirizzi MAC delle TV, da `videocitofono_tv_mac` in secrets.yaml.

    Una TV puo' averne due: quello registrato dal telecomando Android TV e
    quello con cui risponde in Wi-Fi. Vanno elencati entrambi.
    """
    try:
        righe = Path("/config/secrets.yaml").read_text(encoding="utf-8").splitlines()
    except Exception as err:
        log.warning(f"tv pip secrets: {type(err).__name__}")  # noqa: F821
        return []
    for riga in righe:
        if riga.startswith("videocitofono_tv_mac:"):
            valore = riga.split(":", 1)[1].strip().strip("'\"")
            return [m.strip().lower() for m in valore.split(",") if m.strip()]
    return []


def _arp_ipv4(mac):
    found = []
    try:
        lines = Path("/proc/net/arp").read_text(encoding="utf-8").splitlines()[1:]
    except Exception:
        lines = []
    for line in lines:
        parts = line.split()
        if len(parts) < 4:
            continue
        ip, flags, hw = parts[0], parts[2], parts[3]
        if hw.lower() == mac and flags != "0x0" and ip.count(".") == 3:
            found.append(ip)
    return found


def _configured_hosts():
    hosts = []
    try:
        raw = json.loads(Path("/config/.storage/core.config_entries").read_text(encoding="utf-8"))
    except Exception:
        return hosts
    for entry in _pick(_pick(raw, "data") or {}, "entries") or []:
        if _pick(entry, "domain") != "androidtv_remote":
            continue
        host = str(_pick(_pick(entry, "data") or {}, "host") or "").strip()
        if host:
            hosts.append(host)
    return hosts


def _targets():
    hosts = []
    for mac in _tv_mac():
        hosts.extend(_arp_ipv4(mac))
    for host in _configured_hosts():
        hosts.append(host)
    out = []
    for host in hosts:
        if host not in out:
            out.append(host)
    return out


def _base_url(host):
    if ":" in host and not host.startswith("["):
        return f"http://[{host}]:{PIP_PORT}"
    return f"http://{host}:{PIP_PORT}"


def _notify_url(host):
    return _base_url(host) + "/notify"


def _cancel_url(host):
    return _base_url(host) + "/cancel?id=" + POPUP_ID


def _post_json(url, body, timeout=2):
    try:
        code, _raw = task.executor(  # noqa: F821
            _http.post_json,
            url,
            body,
            {"Content-Type": "application/json"},
            timeout,
        )
        return code
    except Exception as err:
        return type(err).__name__


def _issue_nonce():
    now = time.time()
    for key, exp in list(_NONCES.items()):
        if exp < now:
            _NONCES.pop(key, None)
    nonce = base64.urlsafe_b64encode(os.urandom(18)).decode("ascii").rstrip("=")
    _NONCES[nonce] = now + 220
    return nonce


def _nonce_ok(nonce):
    exp = None
    key = str(nonce or "")
    if key in _NONCES:
        exp = _NONCES[key]
    return bool(exp and exp >= time.time())


def _each(url_for, body):
    hosts = _targets()
    if not hosts:
        log.warning("tv pip: nessuna Android TV da raggiungere")  # noqa: F821
        return
    results = []
    for host in hosts:
        status = _post_json(url_for(host), body)
        results.append(f"{host}:{status}")
    log.warning("tv pip " + " ".join(results))  # noqa: F821


def _broadcast(body):
    _each(_notify_url, body)


def _dismiss():
    """Chiude il riquadro. Un nuovo avviso non sostituisce quello gia' aperto."""
    _each(_cancel_url, {})


def _first_name(campanello):
    """Primo nome del campanello, dal nome configurato o dall'identificativo."""
    raw = str(campanello or "").strip()
    for n in ("1", "2", "3", "4"):
        try:
            cid = str(state.get("input_text.videocitofono_campanello" + n + "_id") or "").strip()  # noqa: F821
        except Exception:
            cid = ""
        if not cid or cid != raw:
            continue
        try:
            full = str(state.get("input_text.videocitofono_campanello" + n + "_nome") or "").strip()  # noqa: F821
        except Exception:
            full = ""
        if full and full not in ("unknown", "unavailable", "default"):
            raw = full
        break
    parts = raw.replace("_", " ").split()
    first = parts[0] if parts else ""
    low = first.lower()
    if low in ("", "sconosciuto", "unknown", "unavailable", "none", "visitatore", "default"):
        return ""
    if first.islower():
        first = first[:1].upper() + first[1:]
    return first


@service
def videocitofono_tv_pip(modo="show", campanello=""):
    """Mostra o chiude il riquadro PiPup sulle Android TV."""
    modo = str(modo or "show").strip().lower()
    if modo == "hide":
        _dismiss()
        return
    origin = _origin()
    if not origin:
        log.warning("tv pip: pagina non preparata")  # noqa: F821
        return
    nonce = _issue_nonce()
    first = _first_name(campanello)
    phrase = ("Cercano " + first + "…") if first else "Cercano qualcuno…"
    page = TV_PAGE + "?" + urlencode({"n": first})
    _broadcast({
        "id": POPUP_ID,
        "duration": 200,
        "position": 2,
        "padding": 10,
        "title": "Citofono di casa",
        "titleColor": "#F6E7C1",
        "titleSize": 15,
        "message": phrase,
        "messageColor": "#FFFFFF",
        "messageSize": 18,
        "backgroundColor": "#14161A",
        "borderColor": "#C6A15B",
        "borderWidth": 2,
        "cornerRadius": 18,
        "buttonSize": 16,
        "buttonTextColor": "#FFFFFF",
        "buttons": [
            {"id": "door", "label": "Apri porta", "backgroundColor": "#2e7d32"},
            {"id": "end", "label": "Chiudi", "backgroundColor": "#d33"},
        ],
        "callback": origin + "/api/webhook/videocitofono_tv_ui?" + urlencode({"nonce": nonce}),
        "media": {"web": {"uri": page, "width": 480, "height": 270}},
    })


@service
def videocitofono_tv_action(nonce="", azione=""):
    """Pulsanti del riquadro TV. Il nonce vale solo per la chiamata in corso."""
    azione = str(azione or "").strip()
    if azione == "audio":
        azione = "risposto_audio"
    elif azione == "video":
        azione = "risposto_video"
    elif azione == "door":
        azione = "apri"
    elif azione == "end":
        azione = "chiudi"
    if not _nonce_ok(nonce):
        log.warning("tv pip: azione rifiutata")  # noqa: F821
        return
    if azione == "apri":
        script.videocitofono_apri_porta()  # noqa: F821
    elif azione == "chiudi":
        script.videocitofono_chiudi()  # noqa: F821
    elif azione in ("risposto_audio", "risposto_video"):
        mqtt.publish(  # noqa: F821
            topic="videocitofono/chiamata",
            payload=azione,
            qos=0,
            retain=False,
        )
    else:
        log.warning(f"tv pip: azione sconosciuta {azione}")  # noqa: F821
