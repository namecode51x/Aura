"""Save an AURA API key into Windows Credential Manager — no echo, no logs.

Runs in YOUR own terminal (never in a chat): the key is read with getpass
(hidden input), validated for shape, stored through the same SecretStore the
app uses, and never printed, logged, or written to any file.

Usage (from the project root, in your own PowerShell/cmd):

    .venv\\Scripts\\python.exe scripts\\save_api_key.py            # prompts: provider + key
    .venv\\Scripts\\python.exe scripts\\save_api_key.py --check    # shows only boolean status
"""

from __future__ import annotations

import getpass
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from aura.secrets import PROVIDER_IDS, SecretStore   # noqa: E402

gsk_prefix = "gsk_"


def save_key(provider: str, key: str) -> str:
    store = SecretStore()
    store.set_key(provider, key)
    return f"Clave de {provider} guardada en Credential Manager (servicio 'AURA Desktop')."


def check() -> str:
    status = SecretStore().status()
    lines = [f"  {pid}: {'configurada' if ok else '(sin clave)'}"
             for pid, ok in status.items()]
    return "Estado de claves (solo booleano, nunca valores):\n" + "\n".join(lines)


def main() -> int:
    raw = sys.argv[1:] or []
    if raw and raw[0] == "--check":
        print(check())
        return 0
    print("Proveedores validos:", ", ".join(PROVIDER_IDS))
    provider = (input("Proveedor [groq]: ") or "groq").strip().lower() or "groq"
    if provider not in PROVIDER_IDS:
        print(f"Proveedor invalido: {provider}")
        return 1
    note = "" if provider == "groq" else ""
    key = getpass.getpass(f"Clave de {provider} (oculta, no se imprime): ").strip()
    if len(key) < 8:
        print("La clave es demasiado corta; revisa el copiado.")
        return 1
    if provider == "groq" and not key.startswith(gsk_prefix) and note:
        print("[aviso] Las claves de Groq suelen empezar por 'gsk_'.")
    try:
        print(save_key(provider, key))
    except Exception as exc:                        # keyring unavailable etc.
        print(f"No se pudo escribir en Credential Manager: {type(exc).__name__}")
        print("Alternativa dev (en TU terminal, no en chats):")
        print(f"  setx AURA_{provider.upper()}_API_KEY \"<tu clave>\"")
        return 1
    print("Listo. Ahora corre la prueba real del agente o 'prueba el cerebro' en AURA.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
