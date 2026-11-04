"""Experimento en vivo del guard de instancia: dos procesos reales.

1) A retiene el mutex 8 s; B (viva A) debe ser RECHAZADA.
2) A muere sin release (simula el zombie de anoche): C adopta el mutex
   abandonado gracias a la espera (WAIT_ABANDONED / WAIT_OBJECT_0).
"""

import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

HOLD = str(Path(__file__).resolve().parent.parent / "scripts" / "vi_mutex.py")
PROBE_ADOPT = str(Path(__file__).resolve().parent.parent /
                  "scripts" / "vi_mutex_adopt.py")


def run(script: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, script], capture_output=True,
                          text=True, cwd=str(Path(__file__).resolve()
                                             .parent.parent), timeout=30)


# 1) A retiene el mutex 8 s
first = subprocess.Popen([sys.executable, HOLD],
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         text=True)
line = first.stdout.readline()
assert line.startswith("HOLD-OK"), f"A no retuvo el mutex: {line!r}"
print("A retiene el mutex (viva) -> correcto")

time.sleep(0.5)
b = run(PROBE_ADOPT)
bad = "Adope" in b.stdout or "OK=False" in b.stdout
print(f"B mientras A vive: {'ADOPTE (FALLA)' if bad else 'RECHAZADA OK'} "
      f"| out={b.stdout.strip()[:60]!r}")

# 2) A muere SIN release (Terminación brusca)
first.kill()
time.sleep(1.0)
c = run(PROBE_ADOPT)
print("C después del zombie:", c.stdout.strip() or "(nada)")
if "-> True" in c.stdout:
    print("ZOMBIE-HEALING OK (C tiene el mutex)")
else:
    print("ZOMBIE-HEALING FALLO", (c.stderr or "")[:200])
