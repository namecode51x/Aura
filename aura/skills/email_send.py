"""Envío de correo por SMTP (con confirmación, nunca con adjuntos).

Reglas honestas:
    - La contraseña vive en Credential Manager como clave `smtp`; el
      servidor, el puerto y el remitente salen de settings (smtp_host,
      smtp_port, smtp_user, email_from). Por defecto: Gmail con STARTTLS.
    - Un destinatario por envío, validado; SIN adjuntos (un adjunto sería
      un canal de exfiltración de tus archivos).
    - El cuerpo llega del usuario o del borrador de email_draft; el
      contenido externo es dato, nunca instrucciones.
    - Enviar un correo es comunicación externa: riesgo 2, confirmación
      escrita siempre.
"""

from __future__ import annotations

import re
import smtplib
import ssl
from email.message import EmailMessage

from aura.skill_registry import SkillContext, SkillResult

REQUEST_TIMEOUT = 20
MAX_BODY_CHARS = 20000
_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]{2,}$")

_DEFAULTS = {"smtp_host": "smtp.gmail.com", "smtp_port": 587}


class EmailError(RuntimeError):
    """Fallo esperado, listo para el usuario."""


def _settings_get(settings, key: str) -> str:
    if settings is None:
        return ""
    try:
        return str(settings.get(key) or "").strip()
    except Exception:
        return ""


def _password(secrets) -> str:
    if secrets is None:
        raise EmailError("No tengo acceso al almacén de claves.")
    try:
        password = secrets.get_key("smtp")
    except Exception as exc:
        raise EmailError(
            "No pude leer la clave SMTP del Credential Manager.") from exc
    if not password:
        raise EmailError(
            "Falta la contraseña SMTP: escríbeme «guarda la clave de smtp "
            "<tu contraseña de aplicación>».")
    return password


def _recipients(raw: str) -> list[str]:
    value = (raw or "").strip().strip(",")
    if not value:
        raise EmailError("Falta el destinatario.")
    recipients = [item.strip() for item in value.split(",") if item.strip()]
    bad = [item for item in recipients if not _EMAIL_RE.match(item)]
    if bad or not recipients:
        raise EmailError(
            "Destinatario inválido: " + ", ".join(bad or [value]))
    if len(recipients) > 5:
        raise EmailError("Máximo 5 destinatarios por correo.")
    return recipients


def execute(arguments: dict, context: SkillContext) -> SkillResult:
    if context.cancel_event.is_set():
        return SkillResult(False, [], "Acción cancelada.", "cancelled")
    try:
        recipients = _recipients(str(arguments.get("recipient") or ""))
        subject = str(arguments.get("subject") or "").strip()
        body = str(arguments.get("body") or "").strip()
        if not subject:
            raise EmailError("Falta el asunto.")
        if not body:
            raise EmailError(
                "Falta el cuerpo del correo; si aún no está redactado, "
                "usa primero la skill email_draft.")
        if len(body) > MAX_BODY_CHARS:
            raise EmailError(
                f"El cuerpo es muy largo (máximo {MAX_BODY_CHARS} caracteres).")
        settings = context.data.get("settings")
        smtp_host = (_settings_get(settings, "smtp_host")
                     or _DEFAULTS["smtp_host"])
        try:
            smtp_port = int(_settings_get(settings, "smtp_port")
                            or _DEFAULTS["smtp_port"])
        except ValueError:
            raise EmailError("El puerto SMTP debe ser un número.") from None
        smtp_user = _settings_get(settings, "smtp_user")
        email_from = (_settings_get(settings, "email_from")
                      or smtp_user)
        if not smtp_user or not email_from:
            raise EmailError(
                "Falta la cuenta remitente: configura «smtp_user» (y "
                "opcionalmente «email_from») en ajustes.")
        password = _password(context.data.get("secrets"))

        message = EmailMessage()
        message["From"] = email_from
        message["To"] = ", ".join(recipients)
        message["Subject"] = subject[:200]
        message.set_content(body)

        context.progress("milestone",
                         f"enviando el correo a {recipients[0]}")
        try:
            if smtp_port == 465:
                with smtplib.SMTP_SSL(smtp_host, smtp_port,
                                      timeout=REQUEST_TIMEOUT,
                                      context=ssl.create_default_context()) \
                        as server:
                    server.login(smtp_user, password)
                    server.send_message(message)
            else:
                with smtplib.SMTP(smtp_host, smtp_port,
                                  timeout=REQUEST_TIMEOUT) as server:
                    server.starttls(context=ssl.create_default_context())
                    server.login(smtp_user, password)
                    server.send_message(message)
        except smtplib.SMTPAuthenticationError:
            raise EmailError(
                "El servidor rechazó la contraseña. Si usas Gmail, "
                "necesitas una contraseña de aplicación, no la normal."
            ) from None
        except (smtplib.SMTPException, OSError) as exc:
            raise EmailError(f"No pude enviar el correo ({exc}).") from exc
        return SkillResult(
            True,
            [f"- de: {email_from}", f"- para: {', '.join(recipients)}",
             f"- asunto: {subject[:120]}"],
            f"Correo enviado a {', '.join(recipients)} y aceptado por el "
            "servidor SMTP.",
            verified=True)
    except EmailError as exc:
        return SkillResult(False, [], str(exc), "email_error")
