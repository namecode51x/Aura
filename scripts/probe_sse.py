"""Live probe: open SSE stream, send a real command, see the reply stream."""
import http.client
import json
import time
from urllib.request import Request, urlopen

state = json.loads(urlopen("http://127.0.0.1:8737/api/state", timeout=5).read())
tok = state["token"]

conn = http.client.HTTPConnection("127.0.0.1", 8737, timeout=8)
conn.request("GET", "/api/stream")
resp = conn.getresponse()
first = resp.read1(200)
print("stream abierto:", first.splitlines()[0])

req = Request("http://127.0.0.1:8737/api/send",
              data=json.dumps({"text": "mis tareas"}).encode(),
              headers={"Content-Type": "application/json",
                       "X-AURA-Token": tok},
              method="POST")
urlopen(req, timeout=5)

got = b""
deadline = time.time() + 6
while time.time() < deadline:
    if b"Tienes" in got or b"Nada pendiente" in got:
        break
    got += resp.read1(512)
print("evento msg en vivo ->", b"event: msg" in got)
print("respuesta de tarea llego ->",
      b"Tienes" in got or b"Nada pendiente" in got)
conn.close()
