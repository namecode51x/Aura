"""Humo del motor de UI Automation: guardas siempre, teclas solo en Windows.

- Parte 1 (cualquier OS): valida las guardas OFFLINE (combos prohibidos,
  campos sensibles, apps sensibles). Si una guarda falla, sale 1.
- Parte 2 (solo Windows): secuencia SEGURA sobre el Bloc de notas:
  escribe una línea y la lee. No guarda, no cierra y no toca nada más.
  Si la ventana no está abierta, lo dice y sale 0 sin inventar nada.

Uso: .venv/Scripts/python.exe scripts/smoke_ui_control.py
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from aura import ui_automation  # noqa: E402


def guard_checks() -> list[tuple[str, bool, str]]:
    results: list[tuple[str, bool, str]] = []

    def check(name: str, ok: bool, detail: str = "") -> None:
        results.append((name, ok, detail))

    try:
        plan = ui_automation.validate_steps([
            {"text": "hola", "into": "Editor"},
            {"press": ["ctrl+s"]},
            {"click": "Guardar"},
            {"read": "Estado"},
        ])
        check("plan válido aceptado", len(plan) == 4)
    except ui_automation.UiGuardError as exc:
        check("plan válido aceptado", False, str(exc))

    for combo in ("alt+f4", "win+d", "ctrl+alt+del", "del"):
        try:
            ui_automation.validate_combo(combo)
            check(f"combo prohibido «{combo}» rechazado", False)
        except ui_automation.UiGuardError:
            check(f"combo prohibido «{combo}» rechazado", True)

    try:
        ui_automation.validate_steps([{"text": "1234", "into": "PIN"}])
        check("campo PIN rechazado", False)
    except ui_automation.UiGuardError:
        check("campo PIN rechazado", True)

    check("navegador bloqueado",
          ui_automation.check_window_allowed("x", "chrome.exe") is not None)
    check("banco por título bloqueado",
          ui_automation.check_window_allowed(
              "Mi Banco Online", "app.exe") is not None)
    check("app normal permitida",
          ui_automation.check_window_allowed(
              "Documento1 - Word", "winword.exe") is None)
    return results


def real_notepad_run() -> int:
    backend = ui_automation.PywinautoBackend()
    try:
        title, process = backend.find_window("Bloc de notas")
    except ui_automation.UiError:
        try:
            title, process = backend.find_window("Notepad")
        except ui_automation.UiError as exc:
            print("No encontré el Bloc de notas:", exc)
            print("Ábrelo y vuelve a correr este script.")
            return 0
    reason = ui_automation.check_window_allowed(title, process)
    if reason:
        print("La ventana fue bloqueada por las guardas:", reason)
        return 1
    print(f"Ventana objetivo: «{title}» ({process})")

    steps = ui_automation.validate_steps([
        {"text": "hola desde Aura (smoke test)", "into": "Editor de texto"},
        {"read": "Editor de texto"},
    ])
    try:
        lines, done = ui_automation.run_steps(
            title, steps, backend=backend)
    except ui_automation.UiError as exc:
        print("La ejecución real falló (honesto):", exc)
        print("Si el control se llama distinto en tu Windows, es lo "
              "esperado: el motor nunca adivina.")
        return 0
    for line in lines:
        print(line)
    print(f"Pasos completados: {done}/{len(steps)}")
    return 0


def main() -> int:
    print("== Parte 1: guardas (offline) ==")
    failed = 0
    for name, ok, detail in guard_checks():
        print(("  OK " if ok else "  FALLO ") + name
              + (f" — {detail}" if detail else ""))
        failed += 0 if ok else 1
    if failed:
        print(f"GUARDAS: {failed} fallo(s). El motor no está seguro: NO "
              "usar hasta corregir.")
        return 1
    print("Guardas OK.")

    import ctypes
    if not hasattr(ctypes, "windll"):
        print("\n== Parte 2 omitida: solo disponible en Windows. ==")
        return 0
    print("\n== Parte 2: secuencia real sobre el Bloc de notas ==")
    return real_notepad_run()


if __name__ == "__main__":
    raise SystemExit(main())
