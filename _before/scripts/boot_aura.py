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
SITE_PACKAGES = ROOT / ".venv" / "Lib" / "site-packages"

for candidate in (str(SITE_PACKAGES), str(ROOT)):
    if candidate not in sys.path:
        sys.path.append(candidate)

import runpy  # noqa: E402  (despues de fijar sys.path)

runpy.run_path(str(ROOT / "run_aura.py"), run_name="__main__")
