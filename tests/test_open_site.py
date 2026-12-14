"""Webs abiertas por NOMBRE (open_site): sugerida por el cerebro,
confirmada EN VIVO contra la red; sin confirmacion no se abre inventada.

«abre youtube.com» (dominio escrito por el usuario) va directo, como open_url
de siempre. «abre la página de X» pide el dominio al LLM y lo comprueba.
"""

from unittest.mock import Mock, patch

import pytest

from aura.app import AuraApp
from aura import router
from aura.brain import Brain
from aura.intents import parse_intent


# -- intents: el protocolo JSON entiende open_site ----------------------------
def test_open_site_parses_from_llm_json():
    result = parse_intent(
        '{"action": "open_site", "arg": "la pagina de la unad", '
        '"confidence": 0.9}')
    assert result is not None
    assert result.task.action == "open_site"
    assert result.task.arg == "la pagina de la unad"


def test_open_site_without_arg_is_rejected():
    assert parse_intent('{"action": "open_site", "confidence": 0.9}') is None


# -- brain: mapeo y resolucion de dominios ------------------------------------
def test_command_for_maps_open_site():
    result = parse_intent(
        '{"action": "open_site", "arg": "roblox", "confidence": 0.95}')
    command = Brain._command_for(result)
    assert command.intent == "open_site"
    assert command.arg == "roblox"


def _brain(known_text: str):
    brain = Brain.__new__(Brain)
    brain.llm = Mock()
    brain.llm.has_brain.return_value = True
    brain.llm.chat.return_value = (known_text, {"provider": "test"})
    return brain


def test_resolve_site_domain_accepts_a_bare_domain():
    assert _brain("uasd.edu.do\n").resolve_site_domain(
        "la pagina de la uasd") == "uasd.edu.do"


def test_resolve_site_domain_strips_scheme_www_and_paths():
    assert _brain("https://www.roblox.com/games/1\n").resolve_site_domain(
        "roblox") == "roblox.com"


def test_resolve_site_domain_rejects_sentences():
    brain = _brain("Lo siento, no estoy seguro del dominio.")
    assert brain.resolve_site_domain("la pagina de juan") is None


def test_resolve_site_domain_rejects_empty():
    assert _brain("").resolve_site_domain("la pagina") is None
    assert _brain("").resolve_site_domain("   ") is None


def test_resolve_site_domain_without_brain_returns_none():
    brain = _brain("")
    brain.llm.has_brain.return_value = False
    assert brain.resolve_site_domain("roblox") is None
    brain.llm.chat.assert_not_called()


# -- router: fast path determinista -------------------------------------------
def test_router_sends_phraased_sites_to_open_site():
    command = router.route("abre la página de roblox")
    assert command.intent == "open_site"
    assert command.arg == "roblox"
    command = router.route("entra al sitio web de spotify")
    assert command.intent == "open_site"


def test_router_recognizes_common_named_page_phrasings():
    cases = (
        ("ábreme la página de wikipedia", "wikipedia"),
        ("abre la página wikipedia", "wikipedia"),
        ("abre wikipedia página", "wikipedia"),
    )
    for phrase, name in cases:
        command = router.route(phrase)
        assert command is not None, phrase
        assert (command.intent, command.arg) == ("open_site", name)


def test_router_sends_typed_domains_to_open_site():
    command = router.route("abre youtube.com")
    assert command.intent == "open_site"
    assert command.arg == "youtube.com"


def test_router_still_opens_real_apps_without_a_dot():
    command = router.route("abre vscode")
    assert command.intent == "open_app"
    assert command.arg == "vscode"


# -- app: flujo de ejecucion con verificacion en vivo --------------------------
class _App:
    def _app(self):
        app = AuraApp.__new__(AuraApp)
        app.db = Mock()
        app._chat_message = Mock()
        app.brain = Mock()
        app._open_url = Mock()
        app._web_search = Mock()
        return app


@pytest.fixture
def app_cls():
    return _App()


def test_open_site_direct_domain_skips_the_llm(app_cls):
    """Dominio explicito: sin pedirle nada al cerebro, va directo."""
    app = app_cls._app()
    AuraApp._open_site(app, "youtube.com")
    app.brain.resolve_site_domain.assert_not_called()
    app._open_url.assert_called_once_with("https://youtube.com")


def test_open_site_resolves_verifies_and_opens(app_cls):
    app = app_cls._app()
    app.brain.resolve_site_domain.return_value = "roblox.com"
    app._site_resolves = Mock(return_value=True)
    AuraApp._open_site(app, "roblox")
    _wait_for(app._open_url)
    app._site_resolves.assert_called_once_with("https://roblox.com")
    app._open_url.assert_called_once_with("https://roblox.com")
    app._web_search.assert_not_called()


def test_open_site_unverified_domain_never_opens(app_cls):
    """El dominio sugerido NO confirma: no se abre, cae a la busqueda."""
    app = app_cls._app()
    app.brain.resolve_site_domain.return_value = "roblox-que-no-existe.com"
    app._site_resolves = Mock(return_value=False)
    AuraApp._open_site(app, "roblox")
    app._open_url.assert_not_called()
    app._web_search.assert_called_once_with("roblox")


def _wait_for(mock_obj, count=1, timeout=2.0):
    import time
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if mock_obj.call_count >= count:
            return
        time.sleep(0.01)


def test_open_site_guesses_domain_without_brain(app_cls):
    """Sin cerebro: .com/.org/.net verificados EN VIVO; el .com abre."""
    app = app_cls._app()
    app.brain = None
    app._site_resolves = Mock(return_value=True)
    AuraApp._open_site(app, "shein")
    _wait_for(app._open_url)
    app._open_url.assert_called_once_with("https://shein.com")
    app._web_search.assert_not_called()


def test_open_site_llm_domain_failure_does_not_guess(app_cls):
    """El dominio del cerebro existia y no verifico: NO se adivina otro."""
    app = app_cls._app()
    app.brain.resolve_site_domain.return_value = "roblox.com"
    app._site_resolves = Mock(return_value=False)
    AuraApp._open_site(app, "roblox")
    _wait_for(app._web_search)
    checked = [call.args[0] for call in app._site_resolves.call_args_list]
    assert checked == ["https://roblox.com"]
    app._open_url.assert_not_called()
    app._web_search.assert_called_once_with("roblox")


def test_open_app_known_brand_goes_to_site_not_app_error(app_cls):
    """«abre netflix» sin app instalada: su web, nunca 'no está registrada'."""
    from aura import social_resolvers

    app = app_cls._app()
    app.apps = Mock()
    app.apps.resolve.return_value = None
    catalog = Mock()
    catalog.match.return_value = []
    app._installed_apps = Mock(return_value=catalog)
    app._open_site = Mock()
    AuraApp._open_app(app, "netflix")
    app._open_site.assert_called_once_with("netflix")

    assert social_resolvers.match_web_service("netflix") == "netflix"


def test_open_app_non_brand_keeps_the_honest_fallback(app_cls):
    """Un alias que no es app ni marca web mantiene el flujo de siempre."""
    app = app_cls._app()
    app.apps = Mock()
    app.apps.resolve.return_value = None
    catalog = Mock()
    catalog.match.return_value = []
    app._installed_apps = Mock(return_value=catalog)
    app._grants = Mock(return_value=frozenset())
    app._open_site = Mock()
    app.db = Mock()

    def raise_not_in_list(alias, **kwargs):
        from aura.launcher import LauncherError
        raise LauncherError("no esta en la lista")

    app.apps.launch = Mock(side_effect=raise_not_in_list)
    AuraApp._open_app(app, "programa-raro")
    app._open_site.assert_called_once_with("programa-raro")


def test_open_site_without_the_brain_falls_back_to_search(app_cls):
    app = app_cls._app()
    app.brain = None
    app._site_resolves = Mock()
    AuraApp._open_site(app, "la pagina de la unad")
    app._site_resolves.assert_not_called()
    app._open_url.assert_not_called()
    app._web_search.assert_called_once_with("la pagina de la unad")


def test_open_site_empty_name_asks(app_cls):
    app = app_cls._app()
    AuraApp._open_site(app, "  ")
    app._web_search.assert_not_called()
    app._open_url.assert_not_called()


def test_site_resolves_rejects_local_and_private_hosts(app_cls):
    app = app_cls._app()
    with patch("socket.getaddrinfo", return_value=[]):
        assert app._site_resolves("http://localhost:8737/api") is False
        assert app._site_resolves("http://127.0.0.1/x") is False
        assert app._site_resolves("https://169.254.169.254/metadata") is False
    with patch("socket.getaddrinfo", side_effect=OSError("no dns")):
        assert app._site_resolves(
            "https://dominio-que-nadie-registra.com") is False


def test_site_resolves_tolerates_4xx_bot_blocks(app_cls):
    """Un 403/401 demuestra que el dominio existe: no es un invento."""
    import urllib.error

    from unittest.mock import patch

    app = app_cls._app()

    def fake_urlopen(request, timeout=6):
        raise urllib.error.HTTPError(request.full_url, 403, "Forbidden",
                                     {}, None)

    with patch("socket.getaddrinfo", return_value=[]), \
            patch("urllib.request.urlopen", fake_urlopen):
        assert app._site_resolves("https://sitio-existe.com/area") is True


def test_site_resolves_rejects_500(app_cls):
    from unittest.mock import patch

    import urllib.error

    app = app_cls._app()

    def fake_urlopen(request, timeout=6):
        raise urllib.error.HTTPError(request.full_url, 500, "boom", {}, None)

    with patch("socket.getaddrinfo", return_value=[]), \
            patch("urllib.request.urlopen", fake_urlopen):
        assert app._site_resolves("https://sitio-cayo.com") is False
