"""Comprobación manual rápida del parser de comandos de Aura.

Uso: .venv/Scripts/python.exe scripts/check_aura_commands.py
No toca red ni credenciales: solo imprime la clasificación.
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from aura.commands import parse  # noqa: E402

CASES = [
    "Aura, qué skills tienes",
    "jarvis, que habilidades tienes",
    r"indexa la carpeta D:\Proyectos\Notas",
    "busca en mi conocimiento sobre presupuesto",
    "qué carpetas tengo",
    "lista las carpetas",
    "re-indexa",
    r"quita la carpeta D:\Proyectos\Notas",
    "borra el índice",
    "activa el modo jarvis",
    "desactiva el modo jarvis",
    "modo jarvis",
    "abre vscode",
    "recuérdame comprar pan",
]


def main() -> None:
    for text in CASES:
        command = parse(text)
        if command is None:
            print(f"{text!r:55} -> (no es comando de Aura)")
            continue
        print(f"{text!r:55} -> {command.kind:18} arg={command.arg!r} "
              f"frase={command.confirmation_phrase!r}")


if __name__ == "__main__":
    main()
