import io
from types import SimpleNamespace
from unittest.mock import Mock, patch

from aura import powershell_guard
from aura.app import AuraApp
from aura.skill_registry import SkillContext, SkillExecutor, SkillRegistry
from aura.skills import powershell_run


SAFE_SCRIPT = "Get-Process | Select-Object -First 3 Name, Id"


def test_guard_allows_benign_read_only_script():
    assert powershell_guard.validate_script(SAFE_SCRIPT) is None


def test_guard_rejects_high_risk_operations():
    for script, reason in (
            ("Format-Volume -DriveLetter C", "discos"),
            ("Set-MpPreference -DisableRealtimeMonitoring $true", "Defender"),
            ("Set-NetFirewallProfile -Profile Domain -Enabled False",
             "Defender"),
            ("Set-ItemProperty HKLM:\\Software\\Aura -Name x -Value y",
             "Registro"),
            ("Invoke-WebRequest https://example.com", "red"),
            ("Get-NetAdapter", "red"),
            ("Restart-Computer", "procesos"),
            ("rundll32.exe powrprof.dll,SetSuspendState", "red"),
            ("Invoke-CimMethod -ClassName Win32_Process", "procesos"),
            ("Remove-Item C:\\Users\\me\\Desktop\\notes.txt", "borrar"),
            ("Set-Content C:\\Windows\\system32\\x.txt bad", "protegidas"),
            ("Start-Process calc.exe", "procesos"),
            ("iex 'Get-Process'", "procesos"),
            ("Get-Process `| Out-Null", "acentos")):
        message = powershell_guard.validate_script(script)
        assert message is not None, script
        assert reason.casefold() in message.casefold(), message


def test_guard_rejects_empty_oversized_and_null_scripts():
    assert powershell_guard.validate_script("") is not None
    assert powershell_guard.validate_script(
        "x" * (powershell_guard.MAX_SCRIPT_CHARS + 1)) is not None
    assert powershell_guard.validate_script("Get-Process\x00") is not None


def test_executor_rejects_blocked_script_before_confirmation():
    registry = SkillRegistry()
    executor = SkillExecutor(registry)

    outcome = executor.request(
        "powershell_run", {"script": "Format-Volume -DriveLetter C"})

    assert outcome.status == "blocked"
    assert "discos" in outcome.summary
    assert executor.confirm_latest("sí").status == "no_pending"


def test_executor_requires_locked_confirmation_for_allowed_script():
    registry = SkillRegistry()
    executor = SkillExecutor(
        registry, confirmation_enabled=lambda _skill: False)

    outcome = executor.request(
        "powershell_run", {"script": SAFE_SCRIPT})

    assert outcome.status == "confirmation_required"
    assert outcome.arguments == {"script": SAFE_SCRIPT}
    assert outcome.confirmation_phrase is None
    assert executor.confirm_latest("no").status == "declined"


def test_skill_execution_is_simulated_and_captures_output():
    process = SimpleNamespace(
        stdout=io.BytesIO(b"Aura test\n"),
        stderr=io.BytesIO(b""),
        wait=Mock(return_value=0),
        kill=Mock(),
    )
    context = SkillContext()
    with patch.object(powershell_run, "os",
                      SimpleNamespace(name="nt")), \
            patch.object(powershell_run.shutil, "which",
                         return_value="powershell.exe"), \
            patch.object(powershell_run.subprocess, "Popen",
                         return_value=process) as popen:
        result = powershell_run.execute({"script": SAFE_SCRIPT}, context)

    assert result.success and result.verified
    assert "Aura test" in result.summary
    call = popen.call_args.args[0]
    assert call[:4] == [
        "powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive"]
    assert call[4] == "-Command"
    kwargs = popen.call_args.kwargs
    assert kwargs["shell"] is False
    assert process.wait.call_args.kwargs["timeout"] == \
        powershell_guard.MAX_TIMEOUT_SECONDS
    assert "$ErrorActionPreference = 'Stop';" in call[5]


def test_skill_times_out_without_claiming_success():
    context = SkillContext()
    process = SimpleNamespace(
        stdout=io.BytesIO(b"partial"),
        stderr=io.BytesIO(b""),
        wait=Mock(side_effect=[
            powershell_run.subprocess.TimeoutExpired("powershell", 20),
            -9,
        ]),
        kill=Mock(),
    )
    with patch.object(powershell_run, "os",
                      SimpleNamespace(name="nt")), \
            patch.object(powershell_run.shutil, "which",
                         return_value="powershell.exe"), \
            patch.object(powershell_run.subprocess, "Popen",
                         return_value=process):
        result = powershell_run.execute({"script": SAFE_SCRIPT}, context)

    assert not result.success
    assert result.error == "timeout"
    assert "20 segundos" in result.summary
    assert "partial" in result.summary
    process.kill.assert_called_once_with()


def test_bounded_runner_truncates_large_output():
    process = SimpleNamespace(
        stdout=io.BytesIO(b"x" * (powershell_run._OUTPUT_CHARS + 500)),
        stderr=io.BytesIO(b""),
        wait=Mock(return_value=0),
        kill=Mock(),
    )
    with patch.object(powershell_run.subprocess, "Popen",
                      return_value=process):
        code, stdout, stderr, timed_out, truncated = \
            powershell_run._run_bounded(["powershell.exe"], 20)

    assert code == 0
    assert len(stdout) == powershell_run._OUTPUT_CHARS
    assert stderr == b""
    assert not timed_out
    assert truncated


def test_app_confirmation_shows_complete_script_before_execution():
    app = AuraApp.__new__(AuraApp)
    app._audit = Mock()
    app.db = Mock()
    app._skill_context = Mock(return_value={})
    outcome = SimpleNamespace(
        status="confirmation_required",
        summary="Confirma riesgo 2.",
        arguments={"script": SAFE_SCRIPT},
        risk_level=2,
        confirmation_phrase=None,
    )
    executor = Mock()
    executor.request.return_value = outcome
    app._skill_executor = Mock(return_value=executor)

    text, spoken = AuraApp._run_skill(
        app, "powershell_run", {"script": SAFE_SCRIPT},
        request_text="lista procesos")

    assert SAFE_SCRIPT in text
    assert "Todavía no se ejecutó" in text
    assert "escribirse en el chat" in spoken
    assert executor.request.call_count == 1


def test_disabling_mode_cancels_pending_script_confirmation():
    app = AuraApp.__new__(AuraApp)
    app.settings = Mock()
    app.settings.get.return_value = False
    app._bar_thinking = Mock()
    app._skill_context = Mock(return_value={})
    app._chat_message = Mock()
    executor = Mock()
    executor.confirm_latest.return_value = SimpleNamespace(status="declined")
    app._skill_executor = Mock(return_value=executor)

    AuraApp._resolve_skill_confirm(app, "sí", "powershell_run")

    executor.confirm_latest.assert_called_once_with(
        "no", context_data=app._skill_context.return_value)
    assert "modo avanzado está desactivado" in \
        app._chat_message.call_args.args[1].casefold()


def test_advanced_skill_can_be_disabled_in_native_settings():
    app = AuraApp.__new__(AuraApp)
    app.settings = Mock()
    app.settings.get.return_value = False

    assert AuraApp._skill_enabled(app, "powershell_run") is False


def test_model_planner_receives_advanced_mode_constraints_when_enabled():
    app = AuraApp.__new__(AuraApp)
    app.skill_executor = SimpleNamespace(registry=SimpleNamespace(
        manifests={
            "system_info": SimpleNamespace(risk_level=0),
            "powershell_run": SimpleNamespace(risk_level=2),
        }))
    app.settings = Mock()
    app.settings.get.side_effect = lambda key, default=None: (
        True if key == "advanced_mode_enabled" else default)
    app.brain = SimpleNamespace(llm=Mock())
    app.events = Mock()
    app._audit = Mock()
    app._chat_message = Mock()
    app._skill_enabled = lambda _skill: True
    app._skill_context = Mock(return_value={})
    app._spoken = Mock(side_effect=lambda text, _limit: text)
    run = SimpleNamespace(
        status="completed", reply="No es necesario.", steps=[],
        all_verified=True)
    with patch("aura.agent.AgentLoop") as loop_type:
        loop_type.return_value.run.return_value = run
        result, _spoken = AuraApp._run_agent_task(
            app, "muestra los primeros tres procesos")

    assert result == "No es necesario."
    call = loop_type.return_value.run.call_args
    assert "powershell_run" in call.args[1]
    instructions = call.kwargs["instructions"]
    assert "únicamente" in instructions
    assert "no confiable" in instructions


def test_model_planner_does_not_receive_advanced_skill_when_disabled():
    app = AuraApp.__new__(AuraApp)
    app.skill_executor = SimpleNamespace(registry=SimpleNamespace(
        manifests={
            "system_info": SimpleNamespace(risk_level=0),
            "powershell_run": SimpleNamespace(risk_level=2),
        }))
    app.settings = Mock()
    app.settings.get.return_value = False
    app.brain = SimpleNamespace(llm=Mock())
    app.events = Mock()
    app._audit = Mock()
    app._chat_message = Mock()
    app._skill_enabled = lambda skill: skill != "powershell_run"
    app._skill_context = Mock(return_value={})
    app._spoken = Mock(side_effect=lambda text, _limit: text)
    run = SimpleNamespace(
        status="completed", reply="No lo haré.", steps=[], all_verified=True)
    with patch("aura.agent.AgentLoop") as loop_type:
        loop_type.return_value.run.return_value = run
        AuraApp._run_agent_task(app, "haz algo")

    skill_ids = loop_type.return_value.run.call_args.args[1]
    assert "powershell_run" not in skill_ids


def test_redaction_does_not_persist_script_content():
    from aura.skill_registry import redact

    assert redact({"script": SAFE_SCRIPT}) == {"script": "[REDACTED]"}
