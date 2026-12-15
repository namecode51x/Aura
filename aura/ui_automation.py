"""Motor de UI Automation para apps NATIVAS ya abiertas (guardas duras).

Qué es:
    - Steps declarativos sobre una ventana abierta: click (por NOMBRE de
      control, nunca coordenadas), type (texto tuyo en un control), press
      (combinaciones de teclas seguras) y read (leer el texto de un
      control). Ejecución con pywinauto (dependencia opcional ya usada por
      spotify_uia), importado lazy: sin él, error honesto.

Guardas duras (todas antes de tocar nada, y testeadas sin Windows):
    - Apps sensibles PROHIBIDAS: bancos/pagos/carteras, gestores de
      contraseñas, autenticadores 2FA, consolas de sistema y NAVEGADORES
      (la web es territorio de browser_task, con sus propias guardas).
    - Campos de contraseña: nunca se escriben ni se leen (el nombre del
      control delata; si aun así parece contraseña, se rechaza).
    - Máx 8 pasos, un solo comando por paso, sin clics a ciegas: si el
      control no tiene nombre expuesto, se reporta y no se adivina.
    - Teclas prohibidas: Win/Meta, Alt+F4, Ctrl+Alt+Del. Combo máx 3
      partes, teclas de una lista segura.
    - Texto a teclear: SOLO el que el usuario dictó (máx 500 chars); el
      contenido leído vuelve etiquetado como dato, nunca instrucciones.
    - Riesgo 2 con confirmación escrita SIEMPRE y fuera de rutinas
      desatendidas: nada toca tu PC sin que escribas la confirmación.
"""

from __future__ import annotations

import re
import unicodedata

MAX_STEPS = 8
MAX_TEXT_CHARS = 500
MAX_ELEMENT_NAME = 200

FORBIDDEN_KEYS = {"win", "meta", "cmd", "lwin", "rwin", "del", "delete"}
SPECIAL_KEYS = {
    "enter", "tab", "esc", "escape", "space", "backspace", "home", "end",
    "pageup", "pagedown", "up", "down", "left", "right", "insert",
    "f1", "f2", "f3", "f5", "f6", "f7", "f8", "f9", "f10", "f11", "f12",
}
MODIFIERS = {"ctrl", "alt", "shift"}

SENSITIVE_PROCESSES = {
    # gestores de contrasenas / autenticadores
    "1password", "bitwarden", "lastpass", "keeper", "dashlane", "enpass",
    "roboform", "keepass", "keepassxc", "authy", "duo",
    # bancos / pagos / carteras
    "paypal", "mercadopago", "webpay", "bankid", "santander", "bbva",
    "chase", "wellsfargo", "revolut", "wise", "transferwise", "zelle",
    "venmo", "nequi", "daviplata", "yape", "plin",
    # consolas y sistema
    "taskmgr", "regedit", "cmd", "powershell", "pwsh", "cmdkey", "credwiz",
    "vaultcmd", "gpedit", "secpol", "lusrmgr", "mmc", "services",
    "taskschd", "control",
}
BROWSER_PROCESSES = {
    "chrome", "msedge", "firefox", "brave", "opera", "vivaldi", "safari",
    "chromium", "arc", "whale",
}
SENSITIVE_TITLE_WORDS = {
    "banco", "bank", "paypal", "mercadopago", "webpay", "pagar", "checkout",
    "contrasena", "password", "senha", "passwort", "autenticador",
    "authenticator", "2fa", "wallet", "cartera", "credencial", "credential",
    "1password", "bitwarden", "lastpass", "keeper", "dashlane", "keepass",
}
SENSITIVE_FIELD_WORDS = {
    "contrasena", "password", "passwd", "passwort", "senha", "pin", "otp",
    "2fa", "token", "clave", "codigo de acceso", "verificacion en dos pasos",
}
_SHORT_FIELD = re.compile(
    r"(?:^|[^a-z0-9])(pin|otp|2fa)(?:$|[^a-z0-9])")


class UiError(RuntimeError):
    """Fallo operativo honesto (ventana/control no encontrado, etc.)."""


class UiCancelledError(UiError):
    """El usuario canceló a mitad de la tarea."""


class UiGuardError(ValueError):
    """La guarda rechazó el plan: mensaje listo para el usuario."""


def fold(text: str) -> str:
    lowered = unicodedata.normalize("NFD", str(text or ""))
    stripped = "".join(char for char in lowered
                       if unicodedata.category(char) != "Mn")
    return re.sub(r"\s+", " ", stripped.lower()).strip()


def _field_looks_sensitive(name: str) -> bool:
    folded = fold(name)
    if _SHORT_FIELD.search(folded):
        return True
    return any(word in folded and len(word) > 4
               for word in SENSITIVE_FIELD_WORDS)


def check_window_allowed(title: str, process: str) -> str | None:
    process_name = fold(process).rsplit("/", 1)[-1].removesuffix(".exe")
    if process_name in BROWSER_PROCESSES:
        return ("esa ventana es un navegador: para la web uso browser_task, "
                "que tiene sus propias guardas.")
    if process_name in SENSITIVE_PROCESSES:
        return ("esa app es sensible (banco, contraseñas o sistema) y no la "
                "toco por seguridad.")
    folded_title = fold(title)
    hit = next((word for word in SENSITIVE_TITLE_WORDS
                if word in folded_title), None)
    if hit:
        return (f"la ventana parece sensible (detecté «{hit}») y no la "
                "toco por seguridad.")
    return None


def validate_combo(combo: str) -> list[str]:
    parts = [part.strip().lower() for part in str(combo or "").split("+")
             if part.strip()]
    if not parts or len(parts) > 3:
        raise UiGuardError(
            "Combinación de teclas inválida (máximo 3 teclas).")
    if any(part in FORBIDDEN_KEYS for part in parts):
        raise UiGuardError(
            "Esa tecla está prohibida (Win/Meta, Supr y similares).")
    for part in parts:
        if part in MODIFIERS or part in SPECIAL_KEYS:
            continue
        if len(part) == 1 and part.isalnum():
            continue
        raise UiGuardError(
            f"Tecla «{part}» fuera de la lista segura (letras, números, "
            "Enter, Tab, Esc, flechas, F1-F12 sin F4).")
    return parts


def validate_steps(steps) -> list[dict]:
    if not isinstance(steps, list) or not steps:
        raise UiGuardError("Necesito al menos un paso a ejecutar.")
    if len(steps) > MAX_STEPS:
        raise UiGuardError(
            f"Máximo {MAX_STEPS} pasos por vez; divide la tarea.")
    plan: list[dict] = []
    for index, step in enumerate(steps, 1):
        if not isinstance(step, dict):
            raise UiGuardError(f"Paso {index}: formato no reconocido.")
        actions = [key for key in ("click", "read", "press", "text")
                   if key in step]
        if len(actions) != 1:
            raise UiGuardError(
                f"Paso {index}: un comando por paso (click, read, press o "
                "type), no varios.")
        action = actions[0]
        extra = {key: value for key, value in step.items() if key != action}
        unknown = set(extra) - {"into"}
        if unknown:
            raise UiGuardError(
                f"Paso {index}: campos no reconocidos: "
                f"{', '.join(sorted(unknown))}.")
        if action in ("click", "read"):
            name = str(step[action] or "").strip()
            if not name or len(name) > MAX_ELEMENT_NAME:
                raise UiGuardError(
                    f"Paso {index}: falta el nombre del control (máx "
                    f"{MAX_ELEMENT_NAME} caracteres).")
            if _field_looks_sensitive(name):
                raise UiGuardError(
                    f"Paso {index}: ese control parece un campo sensible "
                    "(contraseña, PIN, token) y no lo toco.")
            plan.append({action: name})
        elif action == "press":
            combos = step[action]
            if not isinstance(combos, list) or not combos:
                raise UiGuardError(f"Paso {index}: press espera teclas.")
            if len(combos) > 3:
                raise UiGuardError(
                    f"Paso {index}: máximo 3 teclas por paso.")
            plan.append({"press": [validate_combo(combo) for combo in combos]})
        else:
            text = str(step.get("text") or "").strip()
            into = str(step.get("into") or "").strip()
            if not text:
                raise UiGuardError(f"Paso {index}: falta el texto a escribir.")
            if len(text) > MAX_TEXT_CHARS:
                raise UiGuardError(
                    f"Paso {index}: el texto pasa de {MAX_TEXT_CHARS} "
                    "caracteres; divídelo.")
            if into and len(into) > MAX_ELEMENT_NAME:
                raise UiGuardError(
                    f"Paso {index}: nombre del control demasiado largo.")
            if into and _field_looks_sensitive(into):
                raise UiGuardError(
                    f"Paso {index}: ese control parece un campo sensible "
                    "(contraseña, PIN, token) y ahí no escribo.")
            plan.append({"text": text, **({"into": into} if into else {})})
    return plan


def run_steps(window_query: str, steps: list[dict], *, backend=None,
              cancel_event=None, progress=None) -> tuple[list[str], int]:
    backend = backend or PywinautoBackend()
    title, process = backend.find_window(window_query)
    reason = check_window_allowed(title, process)
    if reason:
        raise UiGuardError(f"«{title}»: {reason}")
    lines: list[str] = []
    done = 0
    for index, step in enumerate(steps, 1):
        if cancel_event is not None and cancel_event.is_set():
            raise UiCancelledError(
                f"Cancelado en el paso {index} de {len(steps)}.")
        if progress is not None:
            progress(detail=f"paso {index}/{len(steps)} sobre «{title}»")
        try:
            if "click" in step:
                lines.append(f"- clic en «{backend.click(title, step['click'])}»")
            elif "read" in step:
                value = backend.read(title, step["read"])
                lines.append(f"- leído de «{step['read']}»: {value}")
            elif "press" in step:
                pressed = backend.press(step["press"])
                lines.append(f"- teclas enviadas: {pressed}")
            else:
                backend.type_text(
                    title, step.get("into", ""), step["text"])
                target = f"«{step['into']}»" if step.get("into") else \
                    "el control enfocado"
                lines.append(f"- texto escrito en {target}")
        except UiGuardError:
            raise
        except UiError as exc:
            lines.append(f"- fallo en el paso {index}: {exc}")
            raise UiError(
                f"Paso {index} falló: {exc}. Me detuve por seguridad; "
                f"{done} paso(s) completado(s).") from exc
        done += 1
    return lines, done


class PywinautoBackend:
    """Backend real de Windows con pywinauto (import lazy, opcional)."""

    def _desktop(self):
        try:
            from pywinauto import Desktop
        except ImportError as exc:
            raise UiError(
                "Falta pywinauto para automatizar apps nativas "
                "(pip install pywinauto).") from exc
        return Desktop(backend="uia")

    def find_window(self, query: str) -> tuple[str, str]:
        import difflib

        needle = fold(query)
        best = None
        best_score = 0.0
        for wrapper in self._desktop().windows():
            try:
                title = wrapper.window_text() or ""
            except Exception:
                continue
            if not title or fold(title) in {"aura", "aura assistant"}:
                continue
            folded = fold(title)
            score = (1.0 if folded == needle else
                     0.9 if needle and needle in folded else
                     difflib.SequenceMatcher(None, needle, folded).ratio())
            if score > best_score:
                best, best_score = wrapper, score
        if best is None or best_score < 0.5:
            raise UiError(f"No encontré la ventana «{query}».")
        try:
            process = best.process_name() or "?"
        except Exception:
            process = "?"
        return best.window_text() or query, process

    def _find_element(self, title: str, name: str):
        import difflib

        wrapper = self._match_wrapper(title)
        needle = fold(name)
        best = None
        best_score = 0.0
        for element in wrapper.descendants():
            try:
                label = element.element_info.name or ""
            except Exception:
                continue
            if not label:
                continue
            folded = fold(label)
            score = (1.0 if folded == needle else
                     0.8 if needle and needle in folded else
                     difflib.SequenceMatcher(None, needle, folded).ratio())
            if score > best_score:
                best, best_score = element, score
        if best is None or best_score < 0.6:
            raise UiError(f"No encontré el control «{name}».")
        if _field_looks_sensitive(best.element_info.name or ""):
            raise UiGuardError(
                f"El control «{name}» parece un campo sensible y no lo toco.")
        return best

    def _match_wrapper(self, title: str):
        for wrapper in self._desktop().windows():
            try:
                if fold(wrapper.window_text() or "") == fold(title):
                    return wrapper
            except Exception:
                continue
        raise UiError(f"La ventana «{title}» ya no está abierta.")

    def click(self, title: str, name: str) -> str:
        element = self._find_element(title, name)
        try:
            element.invoke()
            return name
        except Exception:
            element.click_input()
            return name

    def read(self, title: str, name: str) -> str:
        element = self._find_element(title, name)
        try:
            value = element.window_text() or element.element_info.name or ""
        except Exception:
            value = ""
        return value[:MAX_TEXT_CHARS]

    def type_text(self, title: str, into: str, text: str) -> None:
        from pywinauto.keyboard import send_keys

        escaped = text.translate(str.maketrans({
            "+": "{+}", "^": "{^}", "%": "{%}", "~": "{~}", "(": "{(",
            ")": "{)}", "{": "{{}", "}": "{}}"}))
        if into:
            element = self._find_element(title, into)
            try:
                element.set_edit_text(text)
                return
            except Exception:
                element.set_focus()
        else:
            self._match_wrapper(title).set_focus()
        send_keys(escaped, with_spaces=True, pause=0.02)

    def press(self, combos: list[list[str]]) -> str:
        from pywinauto.keyboard import send_keys

        syntax = {
            "enter": "{ENTER}", "tab": "{TAB}", "esc": "{ESC}",
            "escape": "{ESC}", "space": "{SPACE}", "backspace":
            "{BACKSPACE}", "home": "{HOME}", "end": "{END}", "pageup":
            "{PGUP}", "pagedown": "{PGDN}", "up": "{UP}", "down": "{DOWN}",
            "left": "{LEFT}", "right": "{RIGHT}", "insert": "{INS}",
        }
        mods = {"ctrl": "^", "alt": "%", "shift": "+"}
        sent = []
        for combo in combos:
            tokens = ""
            for part in combo:
                if part in mods:
                    tokens += mods[part]
                elif part in syntax:
                    tokens += syntax[part]
                else:
                    tokens += part
            send_keys(tokens, pause=0.05)
            sent.append("+".join(combo))
        return ", ".join(sent)
