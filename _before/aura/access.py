"""Permisos granulares de AURA (access list, bajo tu control).

AURA por defecto esta LIMITADO a la lista de apps descubierta y no ve tu
pantalla. Cada capacidad extra se activa SOLO cuando tu la apalabras en
chat, queda guardada en `grants` (settings.json, revisable) y cada uso
queda auditado en la base local. Sin trust ciego:

    - open_apps_full : abrir cualquier app/ruta (no solo la lista)
    - screen_vision  : capturar tu pantalla y describirla con el cerebro
    - screen_watch   : mirarla en vivo (varias veces por minuto)

Los permisos se dan con "permite ..." y se quitan con "revoca ...";
"revoca todo" apaga todo de golpe. NADA se graba fuera de tu máquina
(se manda la imagen al proveedor de IA SOLO cuando tú pides describir).
"""

from __future__ import annotations

GRANT_OPEN_APPS_FULL = "open_apps_full"
GRANT_SCREEN_VISION = "screen_vision"
GRANT_SCREEN_WATCH = "screen_watch"
# Permisos del modo Jarvis (OpenJarvis): apagados por defecto.
GRANT_JARVIS_SHELL = "jarvis_shell"
GRANT_JARVIS_FILES = "jarvis_files"

# Orden humano para avisos / 'estado de permisos'.
GRANT_LABELS = {
    GRANT_OPEN_APPS_FULL: "abrir cualquier app o ruta de tu PC",
    GRANT_SCREEN_VISION: "ver tu pantalla (captura + descripción con IA)",
    GRANT_SCREEN_WATCH: "mirar tu pantalla en vivo (cambia y te aviso)",
    GRANT_JARVIS_SHELL: "Jarvis: usar la terminal y ejecutar código",
    GRANT_JARVIS_FILES: "Jarvis: escribir y modificar archivos",
}

COPY_GRANTEE = {
    GRANT_OPEN_APPS_FULL:
        "Listo: ya puedo abrir lo que me digas de tu PC (apps, carpetas y "
        "archivos). Lo dejo escrito en el log local con cada uso.",
    GRANT_SCREEN_VISION:
        "Listo: puedo mirar tu pantalla cuando me pongas 'mira mi "
        "pantalla'. La captura viaja al proveedor de IA solo en ese "
        "momento, nada se guarda de lado de AURA.",
    GRANT_SCREEN_WATCH:
        "Listo: modo vigía activo. Se queda mirando y te avisa cuando la "
        "pantalla cambia de verdad. 'deja de mirar' lo apaga.",
    GRANT_JARVIS_SHELL:
        "Listo: el modo Jarvis puede usar la terminal y ejecutar código. "
        "Cada uso queda en tu log local y 'revoca los permisos de jarvis' "
        "lo apaga.",
    GRANT_JARVIS_FILES:
        "Listo: el modo Jarvis puede escribir y modificar archivos. "
        "Puedes revocarlo cuando quieras.",
}

COPY_REVOKED = {
    GRANT_OPEN_APPS_FULL:
        "Vuelvo a la lista estricta de apps: solo lo descubierto y lo que "
        "aprobaste aparte.",
    GRANT_SCREEN_VISION:
        "Ya no miro tu pantalla, ni a petición ni en vivo.",
    GRANT_SCREEN_WATCH:
        "Modo vigía apagado: me quedo con la vista en mi asunto.",
    GRANT_JARVIS_SHELL:
        "Jarvis ya no puede usar la terminal ni ejecutar código.",
    GRANT_JARVIS_FILES:
        "Jarvis ya no puede escribir ni modificar archivos.",
}


def _as_dict(grants: dict | None) -> dict:
    return dict(grants or {})


def is_granted(grants: dict | None, perm: str) -> bool:
    return bool(_as_dict(grants).get(perm))


def grant(grants: dict | None, perm: str) -> dict:
    out = _as_dict(grants)
    out[perm] = True
    return out


def revoke(grants: dict | None, perm: str) -> dict:
    out = _as_dict(grants)
    out.pop(perm, None)
    return out


def revoke_all() -> dict:
    return {}


def status_lines(grants: dict | None, brain_note: str = "") -> str:
    """Copia honesta para 'estado de permisos'."""
    data = _as_dict(grants)
    lines = ["Estado de mis permisos:"]
    for perm, label in GRANT_LABELS.items():
        mark = "SI" if data.get(perm) else "no"
        lines.append(f"  - {label}: {mark}")
    if brain_note:
        lines.append(brain_note)
    return "\n".join(lines)
