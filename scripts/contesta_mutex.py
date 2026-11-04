"""Experimento en vivo del guard de instancia: dos procesos reales."""
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

HOLDER = (
    "from aura import singleinstance; import time\n"
    "assert singleinstance.acquire()\n"
    "print('HOLD-OK', flush=True)\n"
    "time.sleep(8)\n"
    "singleinstance.release()\n"
)

# 1) instancia A retiene el mutex 8 s
first = subprocess.Popen(
    [sys.executable, "-c", HOLDER], stdout=subprocess.PIPE,
    stderr=subprocess.STDOUT, text=True, cwd=str(Path.cwd()))
time.sleep(2.5)
assert "HOLD-OK" in (first.stdout.read(64) or ""), "A no retuvo el mutex"
print("A retiene el mutex (viva) -> correcto")

# 2) instancia B de la misma clase debe quedar RECHAZADA (3 s de espera max)
B = subprocess.run(
    [sys.executable, "-c",
     "from aura import singleinstance\n"
     "assert singleinstance.acquire()\n"
     "print('ADOPTED-BADLY')\n"
     "singleinstance.release()\n"],
    capture_output=True, text=True, cwd=str(Path.cwd()), timeout=20)
taken = "ADOPTADO MAL" in (B.stdout + B.stderr) or \
    "ADOPTED-BADLY" in (B.stdout + B.stderr)
print("B mientras A vive:", "ADOPTE (FALLA)" if taken else "RECHAZADA OK",
      "| rc:", B.returncode)

# 3) A muere SIN release (Terminación brusca): C debe poder adoptar el
#    mutex abandonado (est simulo el zombie de anoche).
first.kill()
time.sleep(1.0)
C = subprocess.run(
    [sys.executable, "-c",
     "from aura import singleinstance\n"
     "ok = singleinstance.acquire()\n"
     "print('C adopta/crea ->', ok)\n"
     "singleinstance.release()\n"],
    capture_output=True, text=True, cwd=str(Path.cwd()), timeout=20)
print("C stdout:", C.stdout.strip() or "(nada)")
print("C stderr:", (C.stderr.strip() or "(nada)")[:200])
if "C adopta/crea -> True" in C.stdout:
    print("ZOMBIE-HEALING OK (C tiene el mutex)")
else:
    print("ZOMBIE-HEALING FALLO")
