"""Conservative policy checks for user-confirmed PowerShell snippets."""

from __future__ import annotations

import re
import unicodedata

MAX_SCRIPT_CHARS = 6000
MAX_TIMEOUT_SECONDS = 20

_BLOCKED_RULES = (
    (r"\b(?:format[- ]volume|format[- ]disk|clear[- ]disk|"
     r"initialize[- ]disk|new[- ]partition|remove[- ]partition|"
     r"set[- ]partition|resize[- ]partition|clean[- ]disk)\b",
     "formatear o modificar discos/particiones"),
    (r"\b(?:set[- ]mppreference|add[- ]mppreference|remove[- ]mppreference|"
     r"set[- ]netfirewallprofile|(?:new|set|enable|disable|remove|"
     r"get)[- ]netfirewallrule|netsh\s+advfirewall|"
     r"set[- ]executionpolicy)\b",
     "cambiar Defender, el firewall o la política de ejecución"),
    (r"\b(?:reg(?:\.exe)?\s+(?:add|delete|import|restore)|"
     r"(?:new|set|remove|clear)[- ]itemproperty|"
     r"(?:new|set|remove)[- ]item\s+[^;\r\n]*(?:hklm:|hkcu:|"
     r"registry::|hkey_(?:local_machine|current_user)))\b|"
     r"\b(?:hklm:|hkcu:|hkey_(?:local_machine|current_user)|"
     r"registry::)",
     "modificar el Registro de Windows"),
    (r"\b(?:invoke[- ]webrequest|iwr|invoke[- ]restmethod|irm|"
     r"start[- ]bitstransfer|webclient|httpclient|"
     r"system\.net|net\.webclient|curl(?:\.exe)?|wget(?:\.exe)?|"
     r"ftp(?:\.exe)?|bitsadmin|certutil\s+-urlcache|"
     r"send[- ]mailmessage|new[- ]pssession|enter[- ]pssession|"
     r"(?:get|set|new|remove|enable|disable|test|invoke)[- ]net\w+|"
     r"resolve[- ]dnsname|test[- ]netconnection|new[- ]smbmapping|"
     r"ssh(?:\.exe)?|scp(?:\.exe)?|"
     r"sc(?:\.exe)?\s+(?:config|create|delete|stop|start)|"
     r"net(?:\.exe)?|rundll32(?:\.exe)?|regsvr32(?:\.exe)?|"
     r"mshta(?:\.exe)?|wscript(?:\.exe)?|cscript(?:\.exe)?|"
     r"wmic(?:\.exe)?|schtasks(?:\.exe)?)\b|"
     r"https?://|\\\\[^\\\s]+\\",
     "acceder a la red o enviar datos fuera del equipo"),
    (r"\b(?:invoke[- ]expression|iex|invoke[- ]command|"
     r"start[- ]process|saps|start[- ]job|start[- ]threadjob|"
     r"add[- ]type|new[- ]object|set[- ]alias|new[- ]alias|"
     r"register[- ]scheduledtask|unregister[- ]scheduledtask|"
     r"set[- ]service|stop[- ]service|stop[- ]process|"
     r"invoke[- ]cimmethod|invoke[- ]wmimethod|"
     r"set[- ]ciminstance|remove[- ]ciminstance|new[- ]cimsession|"
     r"install[- ]module|install[- ]package|add[- ]appxpackage|"
     r"msiexec(?:\.exe)?|winget(?:\.exe)?|"
     r"shutdown(?:\.exe)?|restart[- ]computer|stop[- ]computer|"
     r"restart[- ]service|logoff(?:\.exe)?|bcdedit(?:\.exe)?|"
     r"diskpart(?:\.exe)?|vssadmin(?:\.exe)?|"
     r"takeown(?:\.exe)?|icacls(?:\.exe)?|"
     r"cmd(?:\.exe)?|pwsh(?:\.exe)?|powershell(?:\.exe)?)\b",
     "ejecutar procesos, instalaciones, servicios o comandos privilegiados"),
    (r"\b(?:remove[- ]item|ri|rm|rmdir|rd|del|erase|clear[- ]item|"
     r"clear[- ]content|"
     r"remove[- ]itemproperty)\b",
     "borrar archivos mediante PowerShell; usa las habilidades de archivos "
     "con su confirmación protegida"),
    (r"(?:\$env:(?:windir|systemroot|programfiles|programfiles\(x86\))|"
     r"\\windows\\|\\system32\\|\\syswow64\\|"
     r"\\program files(?: \(x86\))?\\)",
     "acceder a carpetas protegidas del sistema"),
    (r"\b(?:encodedcommand|frombase64string|reflection|"
     r"system\.io|system\.diagnostics|microsoft\.win32|"
     r"system\.management\.automation|runspace|invokescript|"
     r"\[type\]::gettype|marshal::|activator::)\b",
     "usar código ofuscado, reflexión o APIs del sistema"),
    (r"&|(?m:^\s*\.\s+)",
     "usar carga dinámica o invocación indirecta de código"),
)
_RULES = tuple((re.compile(pattern, re.IGNORECASE), reason)
               for pattern, reason in _BLOCKED_RULES)


def validate_script(script: str) -> str | None:
    """Return a blocking explanation, or None when a script can be reviewed.

    This is a conservative deny-list, not a PowerShell sandbox. All accepted
    scripts still require an explicit per-run user confirmation.
    """
    if not isinstance(script, str) or not script.strip():
        return "El modelo no generó un script para revisar."
    if len(script) > MAX_SCRIPT_CHARS:
        return f"El script supera el máximo de {MAX_SCRIPT_CHARS} caracteres."
    if "\x00" in script:
        return "El script contiene caracteres no válidos."
    if "`" in script:
        return "No acepto acentos graves de PowerShell porque pueden ocultar "
        "comandos; pide una versión sencilla del script."
    normalized = unicodedata.normalize("NFKC", script)
    for pattern, reason in _RULES:
        if pattern.search(normalized):
            return f"No puedo ejecutar este script porque intenta {reason}."
    return None
