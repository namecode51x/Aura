import json
import os
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import (
    QApplication, QCheckBox, QLabel, QLineEdit, QPushButton)

from aura import qbar
from aura.app import AuraApp
from aura.db import Database


def _catalog():
    return {
        "skills": [
            {
                "id": "safe_skill",
                "name": "Habilidad segura",
                "description": "Consulta información local.",
                "risk_level": 1,
                "confirmation_locked": False,
                "enabled": True,
                "confirmation_enabled": True,
            },
            {
                "id": "locked_skill",
                "name": "Habilidad protegida",
                "description": "Siempre requiere confirmación.",
                "risk_level": 2,
                "confirmation_locked": True,
                "enabled": True,
                "confirmation_enabled": True,
            },
        ],
        "aliases": [{"alias": "el pelado", "target": "Ibai",
                     "service": "twitch"}],
        "credentials": [{"id": "youtube", "name": "YouTube",
                         "configured": True}],
    }


def test_native_panel_shows_skills_and_persists_toggle_changes():
    app = QApplication.instance() or QApplication([])
    changes = []
    catalog = _catalog()
    values = {"skill_enabled": {"safe_skill": True}}
    catalog_reads = []

    def get_catalog():
        catalog_reads.append(True)
        return catalog

    window_type = qbar.build_bar_window(anim_ms=0, forced_effect="painted")
    window = window_type(
        on_submit=None, on_setting=lambda key, value:
        changes.append((key, value)), get_setting=values.get,
        get_skill_catalog=get_catalog, get_activity=lambda: [])
    panel = window._ensure_panel()
    assert catalog_reads == []
    panel.select_category("Habilidades")
    assert len(catalog_reads) == 1

    controls = panel.findChildren(QCheckBox)
    safe_enabled = next(item for item in controls
                        if item.text() == "Habilidad segura  ·  safe_skill")
    safe_enabled.setChecked(False)
    safe_confirmation = next(
        item for item in controls
        if item.text() == "Pedir confirmación · safe_skill")
    safe_confirmation.setChecked(False)
    locked_confirmation = next(
        item for item in controls
        if item.text() == "Confirmación obligatoria · locked_skill")

    assert ("skill_enabled:safe_skill", False) in changes
    assert ("skill_confirmations:safe_skill", False) in changes
    assert not locked_confirmation.isEnabled()
    values["skill_enabled"]["safe_skill"] = True
    panel.select_category("General")
    panel.select_category("Habilidades")
    assert safe_enabled.isChecked()
    assert any("el pelado → Ibai" in label.text()
               for label in panel.findChildren(QLabel))
    assert any("YouTube: Configurada" in label.text()
               for label in panel.findChildren(QLabel))
    window.deleteLater()
    panel.deleteLater()
    app.processEvents()


def test_activity_category_refreshes_and_displays_only_safe_summary():
    app = QApplication.instance() or QApplication([])
    activity_calls = []

    def get_activity():
        activity_calls.append(True)
        return [{"title": "21:30 · safe_skill · Completada",
                 "detail": "muestra los primeros procesos"}]

    window_type = qbar.build_bar_window(anim_ms=0, forced_effect="painted")
    window = window_type(
        on_submit=None, get_setting=lambda _key: 0,
        get_skill_catalog=_catalog, get_activity=get_activity)
    panel = window._ensure_panel()
    assert activity_calls == []
    panel.select_category("Actividad")

    text = "\n".join(label.text() for label in panel.findChildren(QLabel))
    assert activity_calls
    assert "safe_skill · Completada" in text
    assert "muestra los primeros procesos" in text
    assert len(panel._activity_widgets) == 12
    window.deleteLater()
    panel.deleteLater()
    app.processEvents()


def test_native_catalog_contains_status_only_and_activity_reads_audit(tmp_path):
    app = AuraApp.__new__(AuraApp)
    manifest = SimpleNamespace(
        name="PowerShell", description="Script local",
        risk_level=2, confirmation_locked=True)
    app.skill_executor = SimpleNamespace(registry=SimpleNamespace(
        manifests={"powershell_run": manifest}))
    app.settings = SimpleNamespace(get=lambda key, default=None: default)
    app.log = SimpleNamespace(error=lambda *args, **kwargs: None)
    app.aliases = SimpleNamespace(list=lambda: [])
    app.secrets = SimpleNamespace(
        status=lambda: {"youtube": True},
        get_twitch_app_client=lambda: ("client-id", "secret-value"),
        get_spotify_app_client=lambda: ("spotify-id", "spotify-secret"))

    catalog = AuraApp._native_skill_catalog(app)

    assert catalog["skills"][0]["confirmation_locked"]
    assert catalog["credentials"] == [
        {"id": "youtube", "name": "YouTube", "configured": True},
        {"id": "twitch", "name": "Twitch", "configured": True},
        {"id": "spotify", "name": "Spotify", "configured": True},
    ]
    assert "secret-value" not in json.dumps(catalog)
    assert "spotify-secret" not in json.dumps(catalog)

    app.db = Database(Path(tmp_path) / "activity.db")
    detail = json.dumps({
        "skill": "safe_skill",
        "request": "muestra los procesos",
        "arguments": {"secret": "must not appear"},
        "result": "completed",
        "confirmation": "not_required",
    })
    app.db.audit("skill_execution", detail)
    app.db.audit("native_credential", "provider=youtube action=set")
    entries = AuraApp._native_activity(app)

    assert len(entries) == 2
    assert "Credencial guardada" in entries[0]["title"]
    assert "safe_skill" in entries[1]["title"]
    assert "muestra los procesos" == entries[1]["detail"]
    assert "must not appear" not in json.dumps(entries)
    app.db.close()


def test_native_panel_skill_preferences_are_persisted():
    app = AuraApp.__new__(AuraApp)
    values = {}
    app.settings = SimpleNamespace(
        get=lambda key: values.get(key),
        set=lambda key, value: values.__setitem__(key, value))
    app.db = SimpleNamespace(audit=lambda *_: None)
    app.window = SimpleNamespace(post=lambda callback: callback())

    AuraApp._apply_native_setting(
        app, "skill_enabled:safe_skill", False)
    AuraApp._apply_native_setting(
        app, "skill_confirmations:safe_skill", False)

    assert values == {
        "skill_enabled": {"safe_skill": False},
        "skill_confirmations": {"safe_skill": False},
    }


def test_native_panel_manages_aliases_and_masks_api_secrets():
    app = QApplication.instance() or QApplication([])
    changes = []
    saved_credentials = {}
    catalog = _catalog()

    def on_setting(key, value):
        if key == "credential:save":
            saved_credentials[value["provider"]] = value["secret"]
            changes.append((key, value["provider"]))
        else:
            changes.append((key, value))
        return True

    window_type = qbar.build_bar_window(anim_ms=0, forced_effect="painted")
    window = window_type(
        on_submit=None,
        on_setting=on_setting,
        get_setting=lambda _key: 0,
        get_skill_catalog=lambda: catalog,
        get_activity=lambda: [])
    panel = window._ensure_panel()
    panel.select_category("Habilidades")

    panel._alias_input.setText("mi streamer")
    panel._target_input.setText("Ibai")
    panel._alias_service.setCurrentIndex(
        panel._alias_service.findData("twitch"))
    panel._save_alias_from_panel()
    assert changes[-1] == (
        "aliases:set",
        {"alias": "mi streamer", "target": "Ibai", "service": "twitch"})

    field = panel._credential_fields["youtube"]
    assert field.echoMode() == QLineEdit.EchoMode.Password
    field.setText("private-api-key")
    secret_save = next(
        button for button in panel.findChildren(QPushButton)
        if button.text() == "Guardar clave de YouTube")
    secret_save.click()
    assert changes[-1] == ("credential:save", "youtube")
    assert saved_credentials == {"youtube": "private-api-key"}
    assert field.text() == ""

    serialized = json.dumps(changes)
    assert "private-api-key" not in serialized
    window.deleteLater()
    panel.deleteLater()
    app.processEvents()


def test_native_credential_actions_never_audit_secret_values():
    app = AuraApp.__new__(AuraApp)
    saved = {}
    audit = []
    app.secrets = SimpleNamespace(
        set_key=lambda provider, secret: saved.__setitem__(provider, secret),
        delete_key=lambda _provider: True,
        set_twitch_app_client=lambda client_id, secret:
        saved.update(twitch=(client_id, secret)),
        delete_twitch_app_client=lambda: True)
    app.db = SimpleNamespace(
        audit=lambda event, detail: audit.append((event, detail)))
    app.log = SimpleNamespace(warning=lambda *args: None)

    assert AuraApp._apply_native_setting(
        app, "credential:save",
        {"provider": "youtube", "secret": "secret-api-key"})
    assert AuraApp._apply_native_setting(
        app, "twitch_credential:save",
        {"client_id": "twitch-client", "client_secret": "twitch-secret"})

    assert saved == {
        "youtube": "secret-api-key",
        "twitch": ("twitch-client", "twitch-secret"),
    }
    audit_text = json.dumps(audit)
    assert "secret-api-key" not in audit_text
    assert "twitch-secret" not in audit_text
    assert "twitch-client" not in audit_text
    assert audit == [
        ("native_credential", "provider=youtube action=set"),
        ("native_credential", "provider=twitch action=set"),
    ]
