"""AURA Desktop entry point for the INSTALLED copy.

Boot order matters and is the whole point of this file:
    1) import only the tiny stdlib-heavy `aura.updater` module,
    2) if an update was staged by a previous session, swap `aura/`,
       `scripts/` and `requirements.txt` into place (see updater marker),
    3) drop any stale `aura.*` entries from sys.modules so the real app
       imports the freshly swapped code, then start it.

Dev guard: in the repo (`.git` present) updater refuses to swap, so running
this file in dev is equivalent to running `python -m aura.app`.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

# La barra es NATIVA (PySide6, aura/qbar.py): la rama de la ventana
# WebView2 (`--bar-window`) fue eliminada — aviso honesto y fuera.
if "--bar-window" in sys.argv:
    print("AURA: la ventana WebView2 fue eliminada; la barra ahora es "
          "nativa (PySide6) y la web vive en tu navegador.",
          file=sys.stderr)
    raise SystemExit(2)

from aura import updater  # noqa: E402  (before the swap, on purpose)

NOTICE = updater.apply_pending_update(ROOT)
if NOTICE:
    print("[aura updater]", NOTICE)

for _name in [n for n in sys.modules
              if n == "aura" or n.startswith("aura.")]:
    del sys.modules[_name]

from aura.app import main  # noqa: E402

if __name__ == "__main__":
    main()
