"""Bootstrap de AURA para accesos directos INSTALADOS (sin procesos shim).

Los .lnk apuntaban directo a ``.venv\\Scripts\\pythonw.exe`` — el launcher
de venv de Windows arranca el interprete real como HIJO y se queda vivo
esperando (un proceso pythonw extra de ~3-4 MB por lanzamiento, tambien
para el overlay de audio). Este stub inserta el site-packages del venv en
``sys.path`` y corre ``run_aura.py`` EN ESTE MISMO proceso: un pythonw por
AURA, cero wrappers.
Correr con el interprete BASE (el ``home`` de ``.venv/pyvenv.cfg``).
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SITE_PACKAGES = ROOT.parent / ".venv" / "Lib" / "site-packages"

for candidate in (str(SITE_PACKAGES), str(ROOT)):
    if candidate not in sys.path:
        sys.path.append(candidate)

# pywin32 (SAPI -> pyttsx3 -> win32com) se activa con un .pth en
# site-packages que SOLO corre si este interprete procesa ese
# site-packages en el arranque. Arrancando con el python BASE la ruta se
# inyecta a mano y el .pth NUNCA corre: sin esto pythoncom muere con
# "No module named 'pywintypes'" y el fallback de voz queda mudo. Se
# replican aqui las mismas rutas que declara pywin32.pth.
import os  # noqa: E402  (despues de fijar sys.path)

for _sub in ("win32", os.path.join("win32", "lib"), "pythonwin",
             "pywin32_system32"):
    _p = os.path.join(str(SITE_PACKAGES), _sub)
    if os.path.isdir(_p) and _p not in sys.path:
        sys.path.append(_p)

import runpy  # noqa: E402  (despues de fijar sys.path)

runpy.run_path(str(ROOT / "run_aura.py"), run_name="__main__")
