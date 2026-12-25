"""HTTP bloccante per il riquadro TV. Modulo normale, non uno script pyscript."""

import json
import urllib.request


def post_json(url, body, headers, timeout):
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=dict(headers), method="POST")
    resp = urllib.request.urlopen(req, timeout=timeout)
    try:
        raw = resp.read()
        return resp.status, raw.decode("utf-8")
    finally:
        resp.close()
