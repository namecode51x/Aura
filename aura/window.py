"""UI bridge used by the controller when no desktop window is attached."""

from __future__ import annotations

from typing import Callable


class NullWindow:
    def __init__(self, _controller: object) -> None:
        pass

    def start(self) -> None:
        pass

    def stop(self) -> None:
        pass

    def post(self, action: Callable[[], None]) -> None:
        action()

    def open_or_wake(self) -> None:
        pass

    def open_integrations(self) -> None:
        pass

    def append(self, _role: str, _text: str) -> None:
        pass

    def narration(self, _text: str) -> None:
        pass

    def activity(self, _item: object) -> None:
        pass

    def speaking(self, _speaking: bool) -> None:
        pass

    def set_status(self, _text: str) -> None:
        pass

    def listening(self, _listening: bool) -> None:
        pass

    def event(self, _name: str, _value: str) -> None:
        pass

    def show_tasks_hud(self, _payload: dict) -> bool:
        """Sin ventana de escritorio no hay HUD: el controlador usa el chat."""
        return False
