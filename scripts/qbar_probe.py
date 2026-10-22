"""Proceso probe de la barra nativa para mediciones (no se usa en AURA).

Arranca BarController y se queda en reposo: la ventana nace OCULTA (igual
que en AURA); con --show-after N se muestra a los N segundos y queda visible
para medir el coste en el peor caso (visible e inactiva).
"""
from __future__ import annotations

import argparse
import sys
import time
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--show-after", type=int, default=0,
                        help="segundos hasta mostrar la barra (0 = oculta)")
    args = parser.parse_args()

    from aura import qbar

    controller = qbar.BarController(lambda text: None)
    if not controller.start():
        print("probe: barra no arranco", file=sys.stderr)
        return 1
    if args.show_after:
        deadline = time.time() + args.show_after
        while time.time() < deadline:
            time.sleep(0.1)
        controller.show_bar()
    # reposo: sin nada que hacer; el hilo Qt duerme en su event loop
    while True:
        time.sleep(3600)


if __name__ == "__main__":
    raise SystemExit(main())
