"""Flusso JPEG della chiamata, per la Android TV.

Il WebView di PiPup non disegna il video WebRTC. Gli stessi frame della
camera diventano un MJPEG continuo sulla porta 8091: la TV lo mostra
come un'immagine, senza ricaricare un file a ogni fotogramma.
"""

import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

PORT = 8091
# Senza immagini nuove per questo tempo la chiamata e' finita: si chiude, o un
# thread per ogni TV collegata resterebbe acceso per sempre.
STREAM_FERMO_SEC = 30.0
_lock = threading.Lock()
_jpeg = b""
_seq = 0
_started = False


def publish_array(arr, width, height):
    """Codifica un frame YUV420 (I420). Non apre la camera."""
    import cv2

    yuv = arr.reshape((int(height) * 3 // 2, int(width)))
    # COLOR_YUV420p2RGB in OpenCV e' YV12: scambia U e V e rende l'immagine blu.
    code = getattr(cv2, "COLOR_YUV2BGR_I420", cv2.COLOR_YUV2BGR_IYUV)
    bgr = cv2.cvtColor(yuv, code)
    small = cv2.resize(bgr, (640, 360), interpolation=cv2.INTER_AREA)
    ok, buf = cv2.imencode(".jpg", small, [int(cv2.IMWRITE_JPEG_QUALITY), 70])
    if not ok:
        return
    global _jpeg, _seq
    with _lock:
        _jpeg = buf.tobytes()
        _seq += 1


def ultimo() -> bytes:
    """Ultima immagine della camera in chiamata, vuota se non ce n'e'."""
    with _lock:
        return _jpeg


def clear():
    global _jpeg
    with _lock:
        _jpeg = b""


def _page(_name):
    html = """<!DOCTYPE html>
<html lang="it"><head><meta charset="utf-8">
<style>
html,body{margin:0;width:100%;height:100%;background:#000;overflow:hidden}
img{width:100%;height:100%;object-fit:cover;background:#000;display:block}
</style></head>
<body><img src="/stream" alt=""></body></html>
"""
    return html.encode("utf-8")


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_GET(self):
        path = self.path.split("?", 1)[0]
        if path == "/stream":
            self._stream()
            return
        if path == "/frame.jpg":
            self._one()
            return
        name = ""
        try:
            qs = parse_qs(urlparse(self.path).query)
            name = (qs.get("n") or [""])[0].strip()
        except Exception:
            name = ""
        body = _page(name)
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _one(self):
        with _lock:
            data = _jpeg
        if not data:
            self.send_response(404)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", "image/jpeg")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _stream(self):
        self.send_response(200)
        self.send_header("Cache-Control", "no-cache, no-store")
        self.send_header("Pragma", "no-cache")
        self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
        self.end_headers()
        seen = -1
        ultimo = time.monotonic()
        # Nessun Content-Length: la fine dello stream e' la chiusura.
        self.close_connection = True
        try:
            while True:
                with _lock:
                    seq = _seq
                    data = _jpeg
                if data and seq != seen:
                    seen = seq
                    ultimo = time.monotonic()
                    head = (
                        b"--frame\r\nContent-Type: image/jpeg\r\n"
                        b"Content-Length: " + str(len(data)).encode() + b"\r\n\r\n"
                    )
                    self.wfile.write(head + data + b"\r\n")
                    self.wfile.flush()
                elif time.monotonic() - ultimo > STREAM_FERMO_SEC:
                    return
                time.sleep(0.02)
        except Exception:
            return

    def log_message(self, fmt, *args):
        return


def ensure_server():
    global _started
    with _lock:
        if _started:
            return
        try:
            server = ThreadingHTTPServer(("0.0.0.0", PORT), _Handler)
        except OSError:
            return
        _started = True
    threading.Thread(
        target=server.serve_forever, name="tv-frame", daemon=True
    ).start()
