"""Pure tests for the continuous Aura voice-call state machine."""

from aura.voice_call import CallState, VoiceCallSession


def test_call_starts_listening_and_ends():
    states = []
    call = VoiceCallSession(states.append)

    assert call.start() is True
    assert call.state == CallState.LISTENING
    assert call.end() is True
    assert call.state == CallState.INACTIVE
    assert states[-1] == CallState.INACTIVE


def test_call_pause_and_resume():
    call = VoiceCallSession()
    call.start()

    assert call.pause() is True
    assert call.state == CallState.PAUSED
    assert call.pause() is False
    assert call.resume() is True
    assert call.state == CallState.LISTENING


def test_call_turn_and_speech_states():
    call = VoiceCallSession()
    call.start()

    assert call.begin_turn() is True
    call.user_turn()
    assert call.state == CallState.THINKING
    assert call.begin_speaking() is True
    assert call.state == CallState.SPEAKING
    assert call.finish_speaking() is True
    assert call.state == CallState.LISTENING
    assert call.turn_count == 1


def test_barge_in_returns_to_listening_and_stops_speaking_state():
    call = VoiceCallSession()
    call.start()
    call.begin_turn()
    call.begin_speaking()

    assert call.barge_in() is True
    assert call.state == CallState.LISTENING


def test_idle_seconds_remains_non_negative():
    call = VoiceCallSession()
    call.start()
    assert call.idle_seconds(now=call.last_user_turn_at) == 0.0
    assert call.idle_seconds(now=call.last_user_turn_at - 1.0) == 0.0
