"""Read-only, allowlisted identification of the selected Claude desktop client.

This probe never reads conversation text, sends input, or infers quota status.
"""

from __future__ import annotations

import argparse
import json
import logging
from dataclasses import asdict, dataclass
from urllib.parse import urlsplit

log = logging.getLogger("aura.claude_ui_probe")

_BROWSER_PROCESSES = frozenset({"chrome.exe", "msedge.exe"})
_CLAUDE_DESKTOP_PROCESSES = frozenset({"claude.exe"})
_CLAUDE_HOSTS = frozenset({"claude.ai"})
_ADDRESS_CONTROL_NAMES = frozenset({
    "address and search bar",
    "search or enter address",
    "omnibox",
})


@dataclass(frozen=True)
class WindowCandidate:
    process_name: str
    address_url: str = ""


@dataclass(frozen=True)
class ClaudeClientProbe:
    client: str
    state: str
    matching_windows: int
    usage_state: str
    message: str


def _is_claude_url(value: str) -> bool:
    candidate = (value or "").strip()
    if not candidate:
        return False
    try:
        parsed = urlsplit(candidate if "://" in candidate else "//" + candidate)
    except ValueError:
        return False
    host = (parsed.hostname or "").rstrip(".").lower()
    return host in _CLAUDE_HOSTS or host.endswith(".claude.ai")


def classify_claude_windows(
    client: str,
    candidates: list[WindowCandidate],
) -> ClaudeClientProbe:
    """Classify already-inspected windows without retaining their titles or content."""
    if client not in {"claude_web", "claude_desktop"}:
        raise ValueError("El cliente Claude seleccionado no es válido.")

    matches = []
    browser_candidates = False
    for candidate in candidates:
        process_name = candidate.process_name.rsplit("\\", 1)[-1].lower()
        if client == "claude_desktop":
            if process_name in _CLAUDE_DESKTOP_PROCESSES:
                matches.append(candidate)
            continue
        if process_name not in _BROWSER_PROCESSES:
            continue
        browser_candidates = True
        if _is_claude_url(candidate.address_url):
            matches.append(candidate)

    if len(matches) > 1:
        return ClaudeClientProbe(
            client, "ambiguous", len(matches), "unknown",
            "Hay varias ventanas Claude posibles; Aura no elegirá una al azar.")
    if len(matches) == 1:
        return ClaudeClientProbe(
            client, "connected", 1, "unknown",
            "Cliente identificado. El estado de uso todavía debe verificarse.")
    if client == "claude_web" and browser_candidates:
        return ClaudeClientProbe(
            client, "unverified", 0, "unknown",
            "Hay un navegador abierto, pero no se pudo verificar claude.ai "
            "en su barra de direcciones.")
    return ClaudeClientProbe(
        client, "not_open", 0, "unknown",
        "No se encontró una ventana activa del cliente Claude seleccionado.")


def _browser_address(window) -> str:
    try:
        elements = window.descendants(control_type="Edit")
    except Exception as exc:
        log.debug("Could not inspect browser accessibility tree (%s)",
                  type(exc).__name__)
        return ""
    for element in elements:
        try:
            name = (element.element_info.name or "").strip().lower()
            if name not in _ADDRESS_CONTROL_NAMES:
                continue
            value = element.get_value()
            return value if isinstance(value, str) else ""
        except Exception as exc:
            log.debug("Could not inspect a browser address control (%s)",
                      type(exc).__name__)
    return ""


def probe_claude_client(client: str) -> ClaudeClientProbe:
    """Inspect only the selected app identity; no usage or chat text is read."""
    if client not in {"claude_web", "claude_desktop"}:
        raise ValueError("El cliente Claude seleccionado no es válido.")
    try:
        import psutil
        from pywinauto import Desktop
    except ImportError:
        return ClaudeClientProbe(
            client, "unavailable", 0, "unknown",
            "La inspección de accesibilidad de Windows no está disponible.")

    try:
        # Restrict browser inspection to the foreground window, so URLs from
        # unrelated tabs/windows are never queried.
        windows = Desktop(backend="uia").windows(
            visible_only=True, active_only=True)
    except Exception as exc:
        log.warning("Claude UIA window enumeration failed (%s)",
                    type(exc).__name__)
        return ClaudeClientProbe(
            client, "unavailable", 0, "unknown",
            "Windows no permitió consultar las ventanas visibles.")

    candidates: list[WindowCandidate] = []
    for window in windows:
        try:
            process_id = int(window.element_info.process_id)
            process_name = psutil.Process(process_id).name()
            if client == "claude_desktop":
                if process_name.rsplit("\\", 1)[-1].lower() in _CLAUDE_DESKTOP_PROCESSES:
                    candidates.append(WindowCandidate(process_name))
            elif process_name.rsplit("\\", 1)[-1].lower() in _BROWSER_PROCESSES:
                candidates.append(WindowCandidate(
                    process_name, _browser_address(window)))
        except (psutil.Error, AttributeError, OSError, ValueError) as exc:
            log.debug("Could not inspect a visible window (%s)",
                      type(exc).__name__)

    return classify_claude_windows(client, candidates)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Read-only probe for the selected Claude desktop client.")
    parser.add_argument(
        "--client",
        required=True,
        choices=("claude_web", "claude_desktop"),
        help="Inspect only the active browser window or Claude Desktop.")
    args = parser.parse_args()
    print(json.dumps(asdict(probe_claude_client(args.client)),
                     ensure_ascii=False))


if __name__ == "__main__":
    main()
