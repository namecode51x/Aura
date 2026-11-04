"""Comparacion de reposo: barra WebView2 vieja VS barra nativa nueva.

Metodo (honesto y repetible):
  VIEJA: proceso `python -m aura --bar-window --url http://127.0.0.1:P/`
         contra un server tonto que sirve una pagina MINIMA pero REALISTA
         (abre EventSource al stream SSE y manda el POST de size, como la
         pagina real de la barra). El arbol medido es barwin + sus hijos
         msedgewebview2.exe. Se espera 12 s a que WebView2 asiente.
  NUEVA: proceso probe que arranca BarController (ventana oculta al inicio,
         se muestra a los 2 s y queda visible: numero conservador). Arbol =
         solo python. Se espera 6 s a que Qt asiente.
  Ventana de medicion: 20 s en ambos. Salida JSON a stdout.

Uso: python scripts/measure_bar_compare.py
"""
from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from scripts.measure_tree import measure  # noqa: E402

PAGE = """<!doctype html><html><head><meta charset="utf-8">
<title>AURA bar</title><style>html,body{margin:0;background:#05070c;
color:#ececec;font:16px 'Segoe UI'}#b{padding:12px 16px}</style></head>
<body><div id="b">Pregúntale a Aura…</div>
<script>
const es = new EventSource('/api/events');
es.onmessage = () => {};
fetch('/api/state').then(r => r.json()).catch(() => {});
function report() {
  fetch('/api/window', {method: 'POST', headers: {'Content-Type':
    'application/json'}, body: JSON.stringify({action: 'size',
    height: document.documentElement.scrollHeight})}).catch(() => {});
}
report(); setInterval(report, 2000);
</script></body></html>"""


class Dummy(BaseHTTPRequestHandler):
    keepalive = 15.0          # igual que SSE_KEEPALIVE_S del server real

    def log_message(self, *a):  # silencio
        return

    def _route(self) -> None:
        if self.path.startswith("/api/state"):
            body = b'{"status":"ok"}'
        elif self.path.startswith("/api/events"):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            try:
                while True:
                    self.wfile.write(b": keepalive\n\n")
                    self.wfile.flush()
                    time.sleep(self.keepalive)
            except Exception:
                pass
            return
        else:
            body = PAGE.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type",
                         "text/html" if b"<" in body[:1]
                         else "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    do_GET = _route

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            self.rfile.read(length)
        self.send_response(204)
        self.end_headers()


def kill_tree(pid: int) -> None:
    subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                   capture_output=True, check=False)


def measure_old(seconds: int) -> dict:
    server = ThreadingHTTPServer(("127.0.0.1", 0), Dummy)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    cmd = [sys.executable, "-m", "aura", "--bar-window",
           "--url", f"http://127.0.0.1:{port}/"]
    proc = subprocess.Popen(cmd, cwd=ROOT, creationflags=getattr(
        subprocess, "CREATE_NO_WINDOW", 0))
    try:
        time.sleep(12)                      # WebView2 asienta
        return measure([proc.pid], seconds)
    finally:
        kill_tree(proc.pid)
        server.shutdown()


def measure_new(seconds: int, show_after: int = 2) -> dict:
    probe = os.path.join(ROOT, "scripts", "qbar_probe.py")
    cmd = [sys.executable, probe]
    if show_after:
        cmd += ["--show-after", str(show_after)]
    proc = subprocess.Popen(cmd, cwd=ROOT, creationflags=getattr(
        subprocess, "CREATE_NO_WINDOW", 0))
    try:
        time.sleep(6)                       # Qt asienta
        return measure([proc.pid], seconds)
    finally:
        kill_tree(proc.pid)


if __name__ == "__main__":
    window = 20
    old = measure_old(window)
    time.sleep(3)
    new_visible = measure_new(window, show_after=2)
    time.sleep(3)
    new_hidden = measure_new(window, show_after=0)
    print(json.dumps({"old_webview2": old, "new_qt_visible": new_visible,
                      "new_qt_hidden": new_hidden,
                      "window_seconds": window}, indent=2))
