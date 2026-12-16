"""Aura mira por la cámara: qué ve AHORA (todo local, nada sale).

Reglas honestas:
    - Abre la cámara ~2 s con MediaFrameReader (winsdk, patrón
      mediasess) y cuenta rostros con FaceDetector de Windows (local,
      sin nube, no identifica a nadie). Luego libera la cámara.
    - Ningún frame se guarda: vive en memoria y muere al cerrar.
    - Si winsdk no está, la cámara está ocupada o Windows no la
      entrega, lo dice: no inventa personas.
    - La cámara es privada: riesgo 1 con confirmación escrita y NUNCA
      entra al catálogo desatendido.
"""

from __future__ import annotations

from aura.skill_registry import SkillContext, SkillResult

from aura import camera


def _describe(snap: dict) -> str:
    faces = int(snap.get("face_count") or 0)
    frames = int(snap.get("frames") or 0)
    if frames == 0:
        return ("Abrí la cámara pero no llegó ningún frame utilizable "
                "(¿otra app la tiene ocupada?).")
    if faces == 0:
        energy = float(snap.get("motion_energy") or 0.0)
        if energy > 0.01:
            return ("No veo rostros, pero sí movimiento en la escena "
                    "(quizá estás fuera del encuadre o muy lejos).")
        return "No veo a nadie frente a la cámara."
    side = str(snap.get("side") or "al centro")
    if faces == 1:
        return f"Te veo: 1 persona, {side}."
    return f"Veo {faces} personas frente a la cámara (la primera {side})."


def execute(arguments: dict, context: SkillContext) -> SkillResult:
    if context.cancel_event.is_set():
        return SkillResult(False, [], "Acción cancelada.", "cancelled")
    action = str(arguments.get("action") or "status").strip().lower()
    if action != "status":
        return SkillResult(False, [], "Acción no soportada: usa status.",
                           "invalid_action")
    try:
        import asyncio

        snap = asyncio.run(camera.snapshot(max_seconds=2.5))
    except ImportError:
        return SkillResult(
            False, [],
            "La visión por cámara no está disponible aquí (falta winsdk).",
            "unavailable")
    except Exception as exc:
        return SkillResult(
            False, [],
            f"No pude abrir la cámara: {exc}. ¿Otra app la está usando?",
            "camera_failed")
    evidence = [f"frames={snap.get('frames', 0)}",
                f"rostros={snap.get('face_count', 0)}",
                f"movimiento={snap.get('motion_energy', 0.0)}"]
    return SkillResult(True, evidence, _describe(snap), "done")
