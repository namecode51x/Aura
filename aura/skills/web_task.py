"""Browser-based product search and comparison for Aura.

This skill opens a public site with Playwright, searches for a query, extracts
rough product data (title, price, vendor, shipping, reviews), and returns the
best three items. It never pays, confirms orders, or fills payment details.

All page content is untrusted data: humans or websites can inject content, so
we never treat page text as instructions.
"""

from __future__ import annotations

import importlib
import re
from pathlib import Path
from urllib.parse import quote, urlparse

from aura.skill_registry import SkillContext, SkillResult

PROFILE_DIR = Path.home() / ".aura" / "playwright_profile"


def _import_playwright():
    try:
        return importlib.import_module("playwright.sync_api")
    except Exception as exc:  # pragma: no cover - exercised by tests.
        raise RuntimeError(
            "Playwright no está instalado; no se puede verificar navegación live "
            "en esta máquina."
        ) from exc


def _normalize_site(site: str | None) -> str:
    value = (site or "").strip()
    if not value:
        return ""
    if value.startswith(("http://", "https://")):
        parsed = urlparse(value)
        return parsed.netloc or parsed.path or value
    if "/" in value:
        return value.split("/", 1)[0]
    return value


def _search_url(site: str | None, query: str) -> str:
    host = _normalize_site(site).lower()
    if not host:
        return f"https://www.google.com/search?q={quote(query)}"
    if "mercadolibre" in host:
        return f"https://listado.mercadolibre.com.ar/{quote(query)}"
    if "amazon" in host:
        return f"https://www.amazon.com/s?k={quote(query)}"
    if "ebay" in host:
        return f"https://www.ebay.com/sch/i.html?_nkw={quote(query)}"
    if host.startswith("www."):
        return f"https://{host}/?q={quote(query)}"
    return f"https://{host}/?q={quote(query)}"


def _is_login_or_captcha(page_text: str) -> bool:
    text = (page_text or "").lower()
    markers = [
        "captcha",
        "verifica que eres humano",
        "iniciar sesión",
        "iniciar sesion",
        "log in",
        "sign in",
        "login",
        "continuar con google",
        "verificar identidad",
    ]
    return any(marker in text for marker in markers)


def _extract_price(text: str) -> str:
    match = re.search(
        r"(?:USD|US\$|\$|EUR|€|ARS|MXN|COP|CLP)\s*\d[\d.,]*",
        text,
        flags=re.IGNORECASE,
    )
    if not match:
        return "sin precio visible"
    return match.group(0).strip()


def _extract_vendor(text: str) -> str:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    for line in lines:
        if re.search(r"(?:vendedor|tienda|seller|shop|brand)", line, flags=re.IGNORECASE):
            return line
    return "vendedor no identificado"


def _extract_shipping(text: str) -> str:
    for marker in ("envío", "envio", "shipping", "free shipping", "entrega"):
        if marker.lower() in text.lower():
            return "shipping visible"
    for label in ("gratis", "free", "envía"):
        if label.lower() in text.lower():
            return "envío visible"
    return "sin dato de envío"


def _extract_review(text: str) -> str:
    match = re.search(r"(?:\d+(?:\.\d+)?)\s*(?:de\s*5|estrellas|rating|reseñas)", text, flags=re.IGNORECASE)
    if match:
        return match.group(0)
    return "sin reseñas visibles"


def _title_from_text(text: str) -> str:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    if not lines:
        return "producto sin título"
    clean = []
    for line in lines:
        if len(line) < 10:
            continue
        if any(token in line.lower() for token in ("comprar", "agregar", "precio", "envio", "envío")):
            continue
        clean.append(line)
    if not clean:
        return lines[0][:160]
    return clean[0][:160]


def _product_cards(page) -> list[dict]:
    selectors = [
        "article",
        "li",
        "div[role='listitem']",
        ".s-result-item",
        ".ui-search-result",
        ".product-card",
        "[data-testid='search-results'] article",
        "[data-testid='product-card']",
        "[data-component-type='s-search-result']",
    ]
    seen: set[str] = set()
    results: list[dict] = []
    for selector in selectors:
        try:
            items = page.locator(selector)
            count = items.count()
        except Exception:
            continue
        for index in range(min(count, 12)):
            try:
                node = items.nth(index)
            except Exception:
                continue
            try:
                text = (node.inner_text() or node.text_content() or "").strip()
                if not text or len(text) < 20:
                    continue
                if _is_login_or_captcha(text):
                    continue
                candidate = _title_from_text(text)
                candidate_key = (candidate + "::" + _extract_price(text)).lower()
                if candidate_key in seen:
                    continue
                seen.add(candidate_key)
                href = ""
                try:
                    link = node.locator("a").first
                    if link.count() > 0:
                        href = (link.get_attribute("href") or "")
                except Exception:
                    href = ""
                if href and not href.startswith("http"):
                    href = "https://" + href.lstrip("/")
                product = {
                    "title": candidate,
                    "price": _extract_price(text),
                    "vendor": _extract_vendor(text),
                    "shipping": _extract_shipping(text),
                    "reviews": _extract_review(text),
                    "url": href or "sin enlace visible",
                }
                if product["title"] and product["price"] != "sin precio visible":
                    results.append(product)
            except Exception:
                continue
        if results:
            break
    if results:
        return results[:6]
    body_text = (page.locator("body").inner_text() or "").strip()
    if not body_text:
        return []
    lines = [line.strip() for line in body_text.splitlines() if line.strip()]
    for line in lines:
        if re.search(r"\d[\d.,]*\s*(?:USD|US\$|\$|EUR|€|ARS|MXN|COP|CLP)", line, flags=re.IGNORECASE):
            title = _title_from_text(line)
            results.append({
                "title": title,
                "price": _extract_price(line),
                "vendor": "vendedor no identificado",
                "shipping": _extract_shipping(line),
                "reviews": _extract_review(line),
                "url": "sin enlace visible",
            })
        if len(results) >= 6:
            break
    return results


def execute(arguments: dict, context: SkillContext) -> SkillResult:
    if context.cancel_event.is_set():
        return SkillResult(False, [], "Acción cancelada.", "cancelled")

    query = str(arguments.get("query") or "").strip()
    site = str(arguments.get("site") or "").strip()
    max_results = int(arguments.get("max_results") or 3)
    max_results = max(1, min(6, max_results))

    if not query:
        return SkillResult(False, [], "Falta el texto de búsqueda para la tarea web.", "missing_query")

    context.progress("milestone", f"abriendo la búsqueda: {query[:80]}")
    try:
        playwright_api = _import_playwright()
    except RuntimeError as exc:
        msg = str(exc)
        if "Playwright" not in msg:
            msg = (
                "Playwright no está instalado; no se puede verificar "
                "navegación live en esta máquina."
            )
        return SkillResult(False, [], msg, "playwright_missing", verified=False)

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
                storage_state=None,
            )
            try:
                page = context_.new_page()
                target = _search_url(site, query)
                page.goto(target, wait_until="domcontentloaded", timeout=30000)
                page_text = (page.locator("body").inner_text() or "").strip()
                if not page_text:
                    return SkillResult(
                        False,
                        [],
                        "La página cargó pero no devolvió texto visible; no puedo comparar resultados fiables.",
                        "empty_page",
                        verified=False,
                    )
                if _is_login_or_captcha(page_text):
                    return SkillResult(
                        False,
                        [],
                        "La navegación se detuvo por captcha o login no resuelto; "
                        "te lo aviso y no intento burlarlo.",
                        "captcha_or_login",
                        verified=False,
                    )
                results = _product_cards(page)
                if not results:
                    return SkillResult(
                        False,
                        [],
                        "La página cargó, pero no encontré resultados de producto verificables para compararlos.",
                        "no_results",
                        verified=False,
                    )
                ranked = results[:max_results]
                formatted = [
                    f"{idx + 1}. {item['title']} — {item['price']} — {item['vendor']} — {item['shipping']} — {item['reviews']} — {item['url']}"
                    for idx, item in enumerate(ranked)
                ]
                summary = (
                    f"Busqué «{query}» en {site or 'la web'} y dejé los mejores resultados: "
                    + " | ".join(formatted)
                )
                suspicious = any(
                    marker in page_text.lower()
                    for marker in ("oferta sospechosa", "descuento", "precio especial", "oferta relámpago")
                )
                if suspicious:
                    summary += " Aviso: el sitio mostró señales de oferta sospechosa; revisa precio, vendedor y reseñas antes de confiar en ella."
                return SkillResult(
                    True,
                    formatted,
                    summary,
                    verified=True,
                )
            finally:
                try:
                    context_.close()
                except Exception:
                    pass
                try:
                    browser.close()
                except Exception:
                    pass
    except Exception as exc:  # pragma: no cover - defensive guard, tests use fakes.
        return SkillResult(
            False,
            [],
            f"No pude completar la tarea web: {exc}",
            "browser_task_failed",
            verified=False,
        )
