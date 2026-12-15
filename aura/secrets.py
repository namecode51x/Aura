"""API-key storage in Windows Credential Manager (spec §3/§9: never in files).

Thin wrapper over the `keyring` package (ctypes Windows backend, stdlib-ish
footprint). Service name is fixed so all AURA keys live in one folder you can
inspect/delete from Control Panel > Credential Manager.

Chat-visible commands live in aura.brain; this module is storage only.
The keyring import is deliberately local: the module imports fine even if
keyring is somehow unavailable, so the app never hard-fails over secrets.
"""

from __future__ import annotations

SERVICE = "AURA Desktop"
PROVIDER_IDS = ("groq", "openrouter", "elevenlabs", "openai", "github",
                "youtube", "discord", "tavily")
INTEGRATION_IDS = (
    "notion", "ticktick", "spotify", "youtube",
    "gmail", "google_calendar", "microsoft_calendar", "google_drive",
    "github",
)


class SecretStore:
    """Named get/set/delete over Windows Credential Manager with keyring."""

    def __init__(self, service: str = SERVICE, backend: object | None = None):
        self._service = service
        self._backend = backend          # tests inject a fake

    def _keyring(self):
        if self._backend is not None:
            return self._backend
        import keyring

        return keyring

    def get_key(self, provider: str) -> str | None:
        """Return the stored key or None. Blank stored keys read as None."""
        if provider not in PROVIDER_IDS:
            raise ValueError(f"provider desconocido: {provider}")
        data = self._keyring().get_password(self._service, provider)
        data = (data or "").strip()       # None, "", "   " all mean unset
        return data or None

    def set_key(self, provider: str, key: str) -> None:
        if provider not in PROVIDER_IDS:
            raise ValueError(f"provider desconocido: {provider}")
        key = (key or "").strip()
        if not key:
            raise ValueError("clave vacia")
        self._keyring().set_password(self._service, provider, key)

    def delete_key(self, provider: str) -> bool:
        if provider not in PROVIDER_IDS:
            raise ValueError(f"provider desconocido: {provider}")
        if self.get_key(provider) is None:
            return False
        self._keyring().delete_password(self._service, provider)
        return True

    def status(self) -> dict[str, bool]:
        """Which providers have a key configured (booleans only, no secrets)."""
        return {pid: self.get_key(pid) is not None for pid in PROVIDER_IDS}

    def get_integration_secret(self, integration: str) -> str | None:
        self._validate_integration(integration)
        data = self._keyring().get_password(
            self._service, f"integration:{integration}")
        data = (data or "").strip()
        return data or None

    def set_integration_secret(self, integration: str, secret: str) -> None:
        self._validate_integration(integration)
        secret = (secret or "").strip()
        if not secret:
            raise ValueError("secreto vacio")
        self._keyring().set_password(
            self._service, f"integration:{integration}", secret)

    def delete_integration_secret(self, integration: str) -> bool:
        self._validate_integration(integration)
        keyring = self._keyring()
        keys = (f"integration:{integration}",
                f"integration:{integration}:refresh",
                f"integration:{integration}:expires_at",
                f"integration:{integration}:calendar_delta_state")
        removed = False
        for key in keys:
            if keyring.get_password(self._service, key) is not None:
                keyring.delete_password(self._service, key)
                removed = True
        return removed

    def get_integration_oauth_client(
            self, integration: str) -> tuple[str, str] | None:
        self._validate_integration(integration)
        keyring = self._keyring()
        client_id = (keyring.get_password(
            self._service, f"integration:{integration}:client_id") or "").strip()
        client_secret = (keyring.get_password(
            self._service, f"integration:{integration}:client_secret") or "").strip()
        if not client_id:
            return None
        return client_id, client_secret

    def set_integration_oauth_client(
            self, integration: str, client_id: str, client_secret: str) -> None:
        self._validate_integration(integration)
        client_id = (client_id or "").strip()
        client_secret = (client_secret or "").strip()
        if not client_id:
            raise ValueError("client_id es requerido")
        keyring = self._keyring()
        keyring.set_password(
            self._service, f"integration:{integration}:client_id", client_id)
        secret_key = f"integration:{integration}:client_secret"
        if client_secret:
            keyring.set_password(self._service, secret_key, client_secret)
        elif keyring.get_password(self._service, secret_key) is not None:
            keyring.delete_password(self._service, secret_key)

    def set_integration_oauth_tokens(
            self, integration: str, access_token: str,
            refresh_token: str = "", expires_in: int | None = None) -> None:
        self._validate_integration(integration)
        access_token = (access_token or "").strip()
        if not access_token:
            raise ValueError("access_token vacio")
        keyring = self._keyring()
        keyring.set_password(
            self._service, f"integration:{integration}", access_token)
        refresh_token = (refresh_token or "").strip()
        refresh_key = f"integration:{integration}:refresh"
        if refresh_token:
            keyring.set_password(self._service, refresh_key, refresh_token)
        elif keyring.get_password(self._service, refresh_key) is not None:
            keyring.delete_password(self._service, refresh_key)
        expires_key = f"integration:{integration}:expires_at"
        if expires_in is not None:
            import time

            keyring.set_password(
                self._service, expires_key,
                str(int(time.time()) + max(0, expires_in)))
        elif keyring.get_password(self._service, expires_key) is not None:
            keyring.delete_password(self._service, expires_key)

    def get_integration_oauth_refresh(self, integration: str) -> str | None:
        self._validate_integration(integration)
        data = self._keyring().get_password(
            self._service, f"integration:{integration}:refresh")
        return (data or "").strip() or None

    def get_integration_state(self, integration: str, name: str) -> str | None:
        self._validate_integration(integration)
        if integration != "microsoft_calendar" or name != "calendar_delta_state":
            raise ValueError("estado de integración desconocido")
        value = self._keyring().get_password(
            self._service, f"integration:{integration}:{name}")
        return (value or "").strip() or None

    def set_integration_state(
            self, integration: str, name: str, value: str) -> None:
        self._validate_integration(integration)
        value = (value or "").strip()
        if (integration != "microsoft_calendar"
                or name != "calendar_delta_state"
                or not value or len(value) > 16_384):
            raise ValueError("estado de integración inválido")
        self._keyring().set_password(
            self._service, f"integration:{integration}:{name}", value)

    def delete_integration_state(self, integration: str, name: str) -> bool:
        self._validate_integration(integration)
        if integration != "microsoft_calendar" or name != "calendar_delta_state":
            raise ValueError("estado de integración desconocido")
        keyring = self._keyring()
        key = f"integration:{integration}:{name}"
        if keyring.get_password(self._service, key) is None:
            return False
        keyring.delete_password(self._service, key)
        return True

    def get_integration_oauth_expiry(self, integration: str) -> int | None:
        self._validate_integration(integration)
        data = self._keyring().get_password(
            self._service, f"integration:{integration}:expires_at")
        try:
            return int(data) if data else None
        except ValueError:
            return None

    def delete_integration_oauth_client(self, integration: str) -> bool:
        """Borra el client id/secret de una integracion."""
        self._validate_integration(integration)
        keyring = self._keyring()
        removed = False
        for key in (f"integration:{integration}:client_id",
                    f"integration:{integration}:client_secret"):
            if keyring.get_password(self._service, key) is not None:
                keyring.delete_password(self._service, key)
                removed = True
        return removed

    def get_oauth_broker_key(self, broker: str) -> str | None:
        if broker != "ticktick":
            raise ValueError("oauth broker desconocido")
        value = self._keyring().get_password(
            self._service, f"oauth-broker:{broker}:api-key")
        return (value or "").strip() or None

    def set_oauth_broker_key(self, broker: str, api_key: str) -> None:
        if broker != "ticktick":
            raise ValueError("oauth broker desconocido")
        api_key = (api_key or "").strip()
        if len(api_key) < 32 or len(api_key) > 256:
            raise ValueError("la clave del servicio debe tener entre 32 y 256 caracteres")
        self._keyring().set_password(
            self._service, f"oauth-broker:{broker}:api-key", api_key)

    def delete_oauth_broker_key(self, broker: str) -> bool:
        if broker != "ticktick":
            raise ValueError("oauth broker desconocido")
        keyring = self._keyring()
        key = f"oauth-broker:{broker}:api-key"
        if keyring.get_password(self._service, key) is None:
            return False
        keyring.delete_password(self._service, key)
        return True

    def get_spotify_app_client(self) -> tuple[str, str]:
        """Client ID y Client Secret de la app de Spotify.

        Van SOLO en Credential Manager (nunca en settings.json, logs ni
        memoria a largo plazo). Se usan para el flujo de Client
        Credentials (catalogo de lectura, sin login del usuario).
        """
        keyring = self._keyring()
        client_id = (keyring.get_password(
            self._service, "spotify:client_id") or "").strip()
        client_secret = (keyring.get_password(
            self._service, "spotify:client_secret") or "").strip()
        return client_id, client_secret

    def set_spotify_app_client(self, client_id: str, client_secret: str) -> None:
        client_id = (client_id or "").strip()
        client_secret = (client_secret or "").strip()
        if not client_id or not client_secret:
            raise ValueError("client_id y client_secret son requeridos")
        keyring = self._keyring()
        keyring.set_password(self._service, "spotify:client_id", client_id)
        keyring.set_password(self._service, "spotify:client_secret",
                             client_secret)

    def delete_spotify_app_client(self) -> bool:
        keyring = self._keyring()
        removed = False
        for key in ("spotify:client_id", "spotify:client_secret"):
            if keyring.get_password(self._service, key) is not None:
                keyring.delete_password(self._service, key)
                removed = True
        return removed

    def get_twitch_app_client(self) -> tuple[str, str] | None:
        keyring = self._keyring()
        client_id = (keyring.get_password(
            self._service, "twitch:client_id") or "").strip()
        client_secret = (keyring.get_password(
            self._service, "twitch:client_secret") or "").strip()
        if not client_id or not client_secret:
            return None
        return client_id, client_secret

    def set_twitch_app_client(self, client_id: str,
                              client_secret: str) -> None:
        client_id = (client_id or "").strip()
        client_secret = (client_secret or "").strip()
        if not client_id or not client_secret:
            raise ValueError("Client ID y Client Secret son requeridos")
        keyring = self._keyring()
        keyring.set_password(self._service, "twitch:client_id", client_id)
        keyring.set_password(
            self._service, "twitch:client_secret", client_secret)

    def delete_twitch_app_client(self) -> bool:
        keyring = self._keyring()
        removed = False
        for key in ("twitch:client_id", "twitch:client_secret"):
            if keyring.get_password(self._service, key) is not None:
                keyring.delete_password(self._service, key)
                removed = True
        return removed

    def get_kick_app_client(self) -> tuple[str, str] | None:
        keyring = self._keyring()
        client_id = (keyring.get_password(
            self._service, "kick:client_id") or "").strip()
        client_secret = (keyring.get_password(
            self._service, "kick:client_secret") or "").strip()
        if not client_id or not client_secret:
            return None
        return client_id, client_secret

    def set_kick_app_client(self, client_id: str,
                            client_secret: str) -> None:
        client_id = (client_id or "").strip()
        client_secret = (client_secret or "").strip()
        if (len(client_id) < 3 or len(client_id) > 256
                or len(client_secret) < 8 or len(client_secret) > 512
                or any(char in client_id + client_secret for char in "\r\n\0")):
            raise ValueError("Client ID o Client Secret de Kick inválidos")
        keyring = self._keyring()
        keyring.set_password(self._service, "kick:client_id", client_id)
        keyring.set_password(
            self._service, "kick:client_secret", client_secret)

    def delete_kick_app_client(self) -> bool:
        keyring = self._keyring()
        removed = False
        for key in ("kick:client_id", "kick:client_secret"):
            if keyring.get_password(self._service, key) is not None:
                keyring.delete_password(self._service, key)
                removed = True
        return removed

    @staticmethod
    def _validate_integration(integration: str) -> None:
        if integration not in INTEGRATION_IDS:
            raise ValueError(f"integracion desconocida: {integration}")


class FailingKeyring:
    """Test double that simulates keyring being unusable."""

    def __getattr__(self, name):
        raise RuntimeError("keyring no disponible")
