"""Navegador controlado por pasos declarativos (datos externos = no confiables).

Generaliza la idea de web_task: abre una URL pública con Playwright y ejecuta
UNA LISTA CERRADA de pasos (goto, type, click, press, extract). Nada de código
libre, nada de submit automático, nada de credenciales:

    - Los pasos llegan validados por el esquema del manifiesto; aquí se
      re-chequean límites y destinos.
    - Nunca escribe en campos de contraseña, pago o código 2FA: esos nombres
      de campo se rechazan antes de tocar la página.
    - Nunca hace clic en botones de pago/confirmación de compra.
    - Si la página pide captcha o login, se detiene y lo dice; no intenta
      burlarlo.
    - Todo el texto de la página es DATO de terceros, nunca instrucciones.
"""

from __future__ import annotations

import re
from urllib.parse import urlparse

from aura import websearch
from aura.skill_registry import SkillContext, SkillResult
from aura.skills.web_task import (
    PROFILE_DIR,
    _import_playwright,
    _is_login_or_captcha,
)

MAX_STEPS = 8
MAX_TEXT_CHARS = 500
MAX_EXTRACT_CHARS = 4000
STEP_TIMEOUT_MS = 8000
GOTO_TIMEOUT_MS = 30000

_ACTIONS = frozenset({"goto", "type", "click", "press", "extract"})

# Campos que JAMÁS se escriben: contraseñas, pagos y códigos de verificación.
_SENSITIVE_FIELD_RE = re.compile(
    r"(?:passw|passwd|contrase|password|cvv|cvc|card|credit|debito|debit|"
    r"tarjeta|expir|caduc|cvv2|pin\b|ssn|token|otp|2fa|verif)",
    re.IGNORECASE,
)
# Botones que JAMÁS se pulsan: pago y confirmación de compra.
_PAYMENT_CLICK_RE = re.compile(
    r"(?:pagar|pago|pay\b|checkout|comprar ahora|finalizar compra|"
    r"confirmar (?:compra|pago|pedido)|place order|complete purchase)",
    re.IGNORECASE,
)


def _check_start_url(url: str) -> str:
    try:
        return websearch.check_url(url)
    except websearch.WebError as exc:
        raise ValueError(exc.message) from None


def _step_target_is_safe(step: dict) -> str | None:
    """Razón de bloqueo o None si el paso puede ejecutarse."""
    action = str(step.get("action") or "").strip().lower()
    selector = str(step.get("selector") or "")
    text = str(step.get("text") or "")
    if action not in _ACTIONS:
        return f"acción no permitida: {action or '(vacía)'}"
    if action == "goto":
        target = str(step.get("url") or "")
        if not target:
            return "goto sin URL"
        try:
            _check_start_url(target)
        except ValueError as exc:
            return f"goto rechazado: {exc}"
        return None
    if action in ("type", "click", "extract") and not selector.strip():
        return f"{action} sin selector"
    if action == "type" and _SENSITIVE_FIELD_RE.search(
            re.sub(r"[-_.]+", " ", selector)):
        return ("no escribo en campos de contraseña, pago ni códigos de "
                "verificación")
    if action == "type" and len(text) > MAX_TEXT_CHARS:
        return f"texto demasiado largo (máximo {MAX_TEXT_CHARS} caracteres)"
    if action == "click" and _PAYMENT_CLICK_RE.search(
            re.sub(r"[-_.]+", " ", selector)):
        return "no confirmo pagos ni compras; eso lo haces tú"
    if action == "press" and not str(step.get("key") or "").strip():
        return "press sin tecla"
    return None


def _sanitize_steps(raw) -> list[dict] | None:
    if not isinstance(raw, list) or not raw:
        return None
    if len(raw) > MAX_STEPS:
        return None
    steps: list[dict] = []
    for item in raw:
        if not isinstance(item, dict):
            return None
        steps.append(item)
    return steps


def execute(arguments: dict, context: SkillContext) -> SkillResult:
    if context.cancel_event.is_set():
        return SkillResult(False, [], "Acción cancelada.", "cancelled")
    start_url = str(arguments.get("url") or "").strip()
    steps = _sanitize_steps(arguments.get("steps"))
    if not start_url:
        return SkillResult(False, [], "Falta la URL de inicio.",
                           "missing_url")
    if steps is None:
        return SkillResult(
            False, [],
            f"Los pasos deben ser una lista de 1 a {MAX_STEPS} acciones "
            "válidas (goto, type, click, press, extract).",
            "invalid_steps")
    try:
        start_url = _check_start_url(start_url)
    except ValueError as exc:
        return SkillResult(False, [], str(exc), "invalid_url")

    for index, step in enumerate(steps, start=1):
        reason = _step_target_is_safe(step)
        if reason:
            return SkillResult(
                False, [], f"Paso {index} rechazado: {reason}.",
                "unsafe_step")

    try:
        playwright_api = _import_playwright()
    except RuntimeError:
        return SkillResult(
            False, [],
            "Playwright no está instalado; no puedo navegar en esta máquina.",
            "playwright_missing", verified=False)

    context.progress("milestone", f"abriendo el navegador en {start_url}")
    evidence: list[str] = []
    try:
        sync_playwright = playwright_api.sync_playwright
        with sync_playwright() as playwright:
            browser = playwright.chromium.launch(
                headless=True,
                args=["--disable-blink-features=AutomationControlled"],
            )
            profile = PROFILE_DIR
            profile.mkdir(parents=True, exist_ok=True)
            context_ = browser.new_context(
                viewport={"width": 1440, "height": 1200},
                user_agent=(
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/125.0 Safari/537.36"
                ),
            )
            try:
                page = context_.new_page()
                page.goto(start_url, wait_until="domcontentloaded",
                          timeout=GOTO_TIMEOUT_MS)
                evidence.append(
                    f"1. abrí {start_url} (título: "
                    f"{(page.title() or 'sin título')[:120]})")
                body_text = (page.locator("body").inner_text() or "").strip()
                if _is_login_or_captcha(body_text):
                    return SkillResult(
                        False, evidence,
                        "La página pide login o captcha; me detengo y no "
                        "intento burlarlo.", "captcha_or_login",
                        verified=False)
                for index, step in enumerate(steps, start=2):
                    if context.cancel_event.is_set():
                        return SkillResult(False, evidence,
                                           "Acción cancelada.", "cancelled")
                    outcome = _run_step(page, index, step, evidence)
                    if outcome is not None:
                        return outcome
                if arguments.get("extract_full_text") is True:
                    body = (page.locator("body").inner_text() or "").strip()
                    evidence.append(
                        f"{len(evidence) + 1}. texto final de "
                        f"{page.url}: {body[:MAX_EXTRACT_CHARS] or '(vacío)'}")
                return SkillResult(
                    True, evidence,
                    f"Tarea de navegador completada en {page.url}: "
                    f"{len(evidence)} paso(s) verificados.",
                    verified=True)
            finally:
                try:
                    context_.close()
                except Exception:
                    pass
                try:
                    browser.close()
                except Exception:
                    pass
    except Exception as exc:
        return SkillResult(
            False, evidence,
            f"No pude completar la tarea de navegador: {exc}",
            "browser_task_failed", verified=False)


def _run_step(page, index: int, step: dict, evidence: list[str]
              ) -> SkillResult | None:
    """Ejecuta un paso; devuelve un SkillResult SOLO para abortar."""
    action = str(step["action"]).strip().lower()
    try:
        if action == "goto":
            target = _check_start_url(str(step.get("url") or ""))
            page.goto(target, wait_until="domcontentloaded",
                      timeout=GOTO_TIMEOUT_MS)
            evidence.append(
                f"{index}. navegué a {target} (título: "
                f"{(page.title() or 'sin título')[:120]})")
        elif action == "type":
            text = str(step.get("text") or "")
            page.fill(str(step["selector"]), text, timeout=STEP_TIMEOUT_MS)
            shown = (text[:40] + "…") if len(text) > 40 else text
            evidence.append(f"{index}. escribí «{shown}» en "
                            f"{str(step['selector'])[:120]}")
        elif action == "click":
            page.click(str(step["selector"]), timeout=STEP_TIMEOUT_MS)
            evidence.append(f"{index}. hice clic en "
                            f"{str(step['selector'])[:120]}")
        elif action == "press":
            page.keyboard.press(str(step["key"]).strip())
            evidence.append(f"{index}. pulsé {str(step['key']).strip()[:40]}")
        elif action == "extract":
            selector = str(step["selector"])
            nodes = page.locator(selector)
            count = min(nodes.count(), 5)
            chunks: list[str] = []
            for node_index in range(count):
                try:
                    chunks.append((nodes.nth(node_index).inner_text()
                                   or "").strip())
                except Exception:
                    continue
            joined = " | ".join(chunk for chunk in chunks if chunk)
            evidence.append(
                f"{index}. extraje {selector[:120]}: "
                f"{joined[:MAX_EXTRACT_CHARS] or '(sin texto visible)'}")
    except Exception as exc:
        return SkillResult(
            False, evidence,
            f"El paso {index} ({action}) falló: {exc}. Lo que hice antes "
            "quedó listado; no invento el resto.", "step_failed",
            verified=False)
    # Tras navegar o hacer clic, la página puede pedir credenciales.
    if action in ("goto", "click"):
        try:
            body_text = (page.locator("body").inner_text() or "").strip()
        except Exception:
            body_text = ""
        if _is_login_or_captcha(body_text):
            return SkillResult(
                False, evidence,
                "La navegación llegó a un login o captcha; me detengo y no "
                "intento burlarlo.", "captcha_or_login", verified=False)
    return None
