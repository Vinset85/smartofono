"""Porta sul mini PC le copie di sicurezza del videocitofono.

Il Pi fa una copia al giorno (volti, PIN, badge, configurazione) ma la tiene sul
proprio disco: se si guasta o viene rubato si perde tutto. Ogni mattina questo
script va a prendere l'ultima e la mette in /config/vc-backups/pi, che finisce
anche nella copia di Home Assistant.

E' il mini PC a entrare nel Pi, mai il contrario: il Pi sta all'esterno. La
chiave usata puo' solo leggere le copie (installer-rpi/scripts/copia-per-ha.sh).
A mano: servizio pyscript.videocitofono_copia_pi.
"""
import datetime

PI = "vinset@192.168.1.185"
CHIAVI = "/config/.ssh-videocitofono"
DEST = "/config/vc-backups/pi"
DA_TENERE = 7
# Oltre questa eta' il Pi ha smesso di fare copie, anche se risponde.
GIORNI_MAX = 3
AVVISO = "videocitofono_copia_pi"


@pyscript_compile
def _preleva(pi, chiavi, dest, da_tenere):
    """Copia, controlla e ruota. Restituisce il nome dell'ultima copia."""
    import hashlib
    import os
    import re
    import subprocess
    import tarfile

    ssh = ["ssh", "-i", f"{chiavi}/id_ed25519", "-o", "BatchMode=yes",
           "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=15",
           "-o", "ServerAliveInterval=15",
           "-o", "StrictHostKeyChecking=yes",
           "-o", f"UserKnownHostsFile={chiavi}/known_hosts", pi]
    os.makedirs(dest, mode=0o700, exist_ok=True)
    r = subprocess.run(ssh + ["nome"], capture_output=True, text=True, timeout=60)
    if r.returncode:
        raise RuntimeError(r.stderr.strip()[-200:] or "il Pi non risponde")
    impronta, nome = r.stdout.split()
    if not re.fullmatch(r"vc-backup-\d{8}-\d{6}\.tar\.gz", nome):
        raise RuntimeError("nome della copia inatteso")
    finale = os.path.join(dest, nome)
    if not os.path.exists(finale):
        parziale = os.path.join(dest, "in-arrivo.tmp")
        try:
            fd = os.open(parziale, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "wb") as f:
                subprocess.run(ssh + [nome], stdout=f, check=True, timeout=900)
            h = hashlib.sha256()
            with open(parziale, "rb") as f:
                for blocco in iter(lambda: f.read(1 << 20), b""):
                    h.update(blocco)
            if h.hexdigest() != impronta:
                raise RuntimeError("copia arrivata danneggiata")
            with tarfile.open(parziale) as t:
                if "app/config/config.yaml" not in t.getnames():
                    raise RuntimeError("copia incompleta")
            os.replace(parziale, finale)
        finally:
            if os.path.exists(parziale):
                os.remove(parziale)
    copie = sorted(n for n in os.listdir(dest) if n.startswith("vc-backup-"))
    for vecchia in copie[:-da_tenere]:
        os.remove(os.path.join(dest, vecchia))
    return nome


@service
@time_trigger("cron(30 9 * * *)")
def videocitofono_copia_pi(**kwargs):
    """yaml
name: Videocitofono - copia di sicurezza del Pi
description: Porta sul mini PC l'ultima copia di sicurezza del videocitofono.
"""
    errore = None
    try:
        nome = task.executor(_preleva, PI, CHIAVI, DEST, DA_TENERE)
        fatta = datetime.datetime.strptime(nome[10:25], "%Y%m%d-%H%M%S")
        giorni = (datetime.datetime.now() - fatta).days
        if giorni >= GIORNI_MAX:
            errore = f"l'ultima copia fatta dal Pi è di {giorni} giorni fa"
        else:
            log.info(f"copia del Pi al sicuro: {nome}")
    except Exception as e:
        errore = str(e)
    if errore is None:
        persistent_notification.dismiss(notification_id=AVVISO)
        return
    log.error(f"copia del Pi non riuscita: {errore}")
    persistent_notification.create(
        title="Videocitofono — copia di sicurezza",
        message=f"Copia sul mini PC non riuscita: {errore}.",
        notification_id=AVVISO)
    notify.videocitofono(
        title="Videocitofono",
        message="Copia di sicurezza del videocitofono non riuscita.",
        data={"tag": AVVISO, "group": "videocitofono", "channel": "Videocitofono"})
