"""Low-frequency Twitch live monitor for channels explicitly followed by Aura."""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from typing import Callable, Iterable

log = logging.getLogger("aura.twitch_monitor")


@dataclass(frozen=True)
class WatchedChannel:
    login: str
    title: str
    user_id: str
    is_live: bool

    def as_dict(self) -> dict[str, object]:
        return {
            "login": self.login,
            "title": self.title,
            "user_id": self.user_id,
            "is_live": self.is_live,
        }


class TwitchMonitor:
    def __init__(
        self,
        check_live: Callable[[WatchedChannel], bool],
        notify: Callable[[str], None],
        persist: Callable[[list[dict[str, object]]], None],
        watches: Iterable[dict] = (),
        interval_seconds: int = 60,
        on_error: Callable[[WatchedChannel, Exception], None] | None = None,
    ) -> None:
        if interval_seconds < 30:
            raise ValueError("El intervalo de Twitch no puede ser menor de 30 segundos.")
        self._check_live = check_live
        self._notify = notify
        self._persist = persist
        self._on_error = on_error
        self._interval = interval_seconds
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._watches: dict[str, WatchedChannel] = {}
        self._errored: set[str] = set()
        for item in watches:
            if not isinstance(item, dict):
                continue
            login = item.get("login")
            title = item.get("title")
            user_id = item.get("user_id")
            is_live = item.get("is_live")
            if (isinstance(login, str) and login
                    and isinstance(title, str) and title
                    and isinstance(user_id, str) and user_id.isdigit()
                    and isinstance(is_live, bool)):
                self._watches[login.casefold()] = WatchedChannel(
                    login, title, user_id, is_live)

    def watch(self, login: str, title: str, user_id: str,
              is_live: bool) -> None:
        if not login or not title or not user_id.isdigit():
            raise ValueError("El canal de Twitch no está verificado.")
        with self._lock:
            self._watches[login.casefold()] = WatchedChannel(
                login, title, user_id, bool(is_live))
            self._save_locked()
            self._start_locked()

    def unwatch(self, query: str) -> str | None:
        needle = query.strip().casefold().lstrip("@")
        if not needle:
            raise ValueError("Dime qué streamer quieres dejar de vigilar.")
        with self._lock:
            matches = [
                key for key, channel in self._watches.items()
                if needle in {channel.login.casefold(), channel.title.casefold()}
            ]
            if not matches:
                return None
            key = matches[0]
            channel = self._watches.pop(key)
            self._save_locked()
            return channel.title

    def list_watches(self) -> list[WatchedChannel]:
        with self._lock:
            return list(self._watches.values())

    def start(self) -> None:
        with self._lock:
            if self._watches:
                self._start_locked()

    def check_once(self) -> None:
        with self._lock:
            channels = list(self._watches.values())
        for channel in channels:
            try:
                is_live = bool(self._check_live(channel))
            except Exception as exc:
                log.warning("Twitch status check failed for %s",
                            channel.login, exc_info=True)
                with self._lock:
                    first_error = channel.login.casefold() not in self._errored
                    self._errored.add(channel.login.casefold())
                if first_error and self._on_error is not None:
                    try:
                        self._on_error(channel, exc)
                    except Exception:
                        log.warning("Twitch error notification failed for %s",
                                    channel.login, exc_info=True)
                continue
            with self._lock:
                self._errored.discard(channel.login.casefold())
            notify = False
            with self._lock:
                current = self._watches.get(channel.login.casefold())
                if current is None or current.user_id != channel.user_id:
                    continue
                notify = is_live and not current.is_live
                if current.is_live != is_live:
                    self._watches[channel.login.casefold()] = WatchedChannel(
                        current.login, current.title, current.user_id, is_live)
                    self._save_locked()
            if notify:
                try:
                    self._notify(channel.title)
                except Exception:
                    log.warning("Twitch notification failed for %s",
                                channel.login, exc_info=True)

    def stop(self) -> None:
        self._stop.set()
        thread = self._thread
        if thread is not None and thread.is_alive():
            thread.join(timeout=2)

    def _start_locked(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._run, name="aura-twitch-monitor", daemon=True)
        self._thread.start()

    def _run(self) -> None:
        while not self._stop.wait(self._interval):
            self.check_once()

    def _save_locked(self) -> None:
        self._persist([channel.as_dict() for channel in self._watches.values()])
