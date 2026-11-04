from aura.startup import startup_command


def test_startup_command_launches_aura_without_opening_the_bar():
    command = startup_command()
    assert "run_aura.py" in command
    assert "--windows-sign-in" in command
    assert "--show-window" not in command
