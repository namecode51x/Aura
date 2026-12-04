"""Proactive speech: triggers, interruption rules, queue, follow-up, audit.

This is the "Aura speaks first" system. It is OFF by default and has no effect
on idle cost until the user enables it in Settings.

Hard boundaries:
    - Every message comes from a registered trigger (or an explicit app signal
      with evidence). Aura never starts an open-ended conversation.
    - No speech while muted, in quiet hours, in Do Not Disturb, during a
      fullscreen app, while Aura speaks, while the user speaks/records/types,
      or while the user is away (queued + quiet notification instead).
    - Low-priority items are delivered as one digest, not read one by one.
    - Cooldowns, a global minimum gap, a daily cap, de-duplication and queue
      expiry prevent nagging. Expired items are dropped, never spoken stale.
    - Only one timer exists (next-due arming). Triggers use local data only;
      the Gmail trigger never sees message bodies.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
import threading
import time
from dataclasses import dataclass, field

import requests
from datetime import datetime, timedelta
from typing import Any, Callable

from aura import narration as narration_mod
from aura import presence as presence_mod
from aura import sanitize

log = logging.getLogger("aura.proactive")

DEFAULT_CFG: dict[str, Any] = {
    "enabled": False,
    "onboarded": False,             # one-time explanation; never auto-enables
    "talkativeness": "normal",       # less | normal | more
    "daily_cap": 8,
    "hourly_cap": 4,
    "min_gap_seconds": 900.0,
    "quiet_hours": {"enabled": True, "start": "22:30", "end": "07:30"},
    "dnd_until": 0.0,
    "away_threshold_seconds": 600.0,
    "followup_seconds": 10.0,
    "ignored_interventions": 0,
    "checkin_declined_until": 0.0,
    "checkin_decline_cooldown_seconds": 3600.0,
    "delivery_history": [],
    "recent_phrase_hashes": [],
    "fullscreen_suppression": True,
    "sound_cue": False,
    "voice_volume": 1.0,
    "gmail_interval_minutes": 15,
    "gmail_vip_rules": [],
    "muted_triggers": [],
    "delivered": {},
    "watches": [],
    "triggers": {
        "reminders": {"enabled": True, "speak": True},
        "background_results": {"enabled": True, "speak": True},
        "integration_signals": {"enabled": True, "speak": True},
        "screen_context": {"enabled": True, "speak": True},
        "gmail_vip": {"enabled": False, "speak": False},
        "daily_briefing": {"enabled": True, "speak": True, "time": "08:00",
                           "llm_summary": False},
        "return_away": {"enabled": True, "speak": True},
        "wellness": {"enabled": False, "speak": True, "interval_minutes": 90,
                     "max_per_day": 3},
    },
}

_PROFILE_LIMITS = {
    0: (0, 0, float("inf")),
    1: (2, 1, 3600.0),
    2: (4, 2, 1800.0),
    3: (6, 3, 1200.0),
    4: (8, 4, 900.0),
}
_DELIVERY_HISTORY_LIMIT = 256
_RECENT_PHRASES_LIMIT = 8
_AUTO_BACKOFF_AFTER_IGNORED = 3

_YES = {"si", "sí", "dale", "hazlo", "claro", "ok", "vale", "adelante",
        "de acuerdo", "perfecto"}
_NO = {"no", "dejalo", "déjalo", "no gracias", "mejor no", "cancela",
       "olvidalo", "olvídalo", "nada"}
_NEVER = re.compile(
    r"(?:no\s+me\s+avises(?:\s+(?:mas|más))?(?:\s+de\s+esto)?"
    r"|deja\s+de\s+avisarme(?:\s+de\s+esto)?"
    r"|no\s+quiero\s+que\s+me\s+avises(?:\s+de\s+esto)?)", re.IGNORECASE)
_SNOOZE = re.compile(
    r"(?:pospon|posponme|snooze|más\s+tarde|mas\s+tarde|en\s+rato|"
    r"deja(?:lo)?\s+(?:para\s+)?(?:luego|despues|después)|"
    r"en\s+(?P<minutes>\d{1,3})\s*(?:min|minutos?)|"
    r"(?P<hours>\d{1,2})\s*(?:h|horas?))", re.IGNORECASE)
_TRUSTED_ACTION_TYPES = frozenset({"reschedule", "complete"})
MAX_QUEUE = 30
MAX_DELIVERED_KEYS = 300
DEDUPE_RETENTION_S = 7 * 86400
WATCH_RETENTION_S = 24 * 3600
MAX_WATCHES = 20


# --------------------------------------------------------------------------
# Interruption gate
# --------------------------------------------------------------------------
@dataclass
class GateState:
    enabled: bool
    dnd_until: float
    quiet_hours: dict[str, Any]
    min_gap_seconds: float
    daily_cap: int
    delivered_today: int
    last_delivered_at: float | None
    speaking: bool
    user_speaking: bool
    typing: bool
    idle_seconds: float | None
    away_threshold: float
    fullscreen: bool
    fullscreen_suppression: bool
    muted: bool = False
    microphone_in_use: bool = False
    call_app_active: bool = False
    session_locked: bool = False
    hourly_cap: int = 2
    delivered_last_hour: int = 0


@dataclass(frozen=True)
class Decision:
    mode: str           # speak | notify | defer | drop
    reason: str
    notify: bool = False


def _in_quiet_hours(local: datetime, cfg: dict[str, Any]) -> bool:
    if not cfg.get("enabled", True):
        return False
    from aura.proactive_triggers import parse_hhmm

    start = parse_hhmm(str(cfg.get("start") or "22:30"), (22, 30))
    end = parse_hhmm(str(cfg.get("end") or "07:30"), (7, 30))
    minutes = local.hour * 60 + local.minute
    start_m, end_m = start[0] * 60 + start[1], end[0] * 60 + end[1]
    if start_m == end_m:
        return False
    if start_m < end_m:
        return start_m <= minutes < end_m
    return minutes >= start_m or minutes < end_m      # crosses midnight


def decide(state: GateState, candidate: Any, now: float) -> Decision:
    """The single place that decides how a proactive item is delivered."""
    if not state.enabled:
        return Decision("drop", "disabled")
    local = datetime.fromtimestamp(now)
    if state.dnd_until and now < state.dnd_until:
        return Decision("defer", "dnd")
    if _in_quiet_hours(local, state.quiet_hours):
        return Decision("defer", "quiet_hours")
    if state.speaking:
        return Decision("defer", "aura_speaking")
    if state.user_speaking:
        return Decision("defer", "user_speaking")
    if state.typing:
        return Decision("defer", "user_typing")
    if state.fullscreen:
        return Decision("defer", "fullscreen")
    if state.microphone_in_use:
        return Decision("defer", "microphone_in_use")
    if state.call_app_active:
        return Decision("defer", "meeting_or_call")
    if state.session_locked:
        return Decision("defer", "session_locked")
    if state.idle_seconds is not None and \
            state.idle_seconds >= state.away_threshold:
        return Decision("defer", "away", notify=True)
    if state.daily_cap <= 0 or state.hourly_cap <= 0:
        return Decision("drop", "proactivity_zero")
    if state.delivered_today >= state.daily_cap:
        return Decision("defer", "daily_cap")
    if state.delivered_last_hour >= state.hourly_cap:
        return Decision("defer", "hourly_cap")
    # Urgent items still respect the daily cap but not the global gap: two
    # things due right now should both be said, not queued 15 min apart.
    if (getattr(candidate, "priority", "normal") != "urgent"
            and state.last_delivered_at is not None
            and now - state.last_delivered_at < state.min_gap_seconds):
        return Decision("defer", "min_gap")
    if state.muted or not getattr(candidate, "speak", True):
        return Decision("notify", "muted" if state.muted else "notify_only")
    return Decision("speak", "ok")


# --------------------------------------------------------------------------
# Manager
# --------------------------------------------------------------------------
@dataclass
class _Queued:
    candidate: Any
    expires_at: float
    reason: str
    not_before: float = 0.0
    notified: bool = False


@dataclass
class FollowupResult:
    action: str                     # accept | dismiss | snooze | never | none
    candidate: Any = None
    minutes: int = 0
    reason: str = ""


class ProactiveManager:
    """Owns triggers, the gate, the queue and the single scheduled timer."""

    def __init__(
        self,
        settings: Any,
        *,
        speak: Callable[[str, str], None],
        notify: Callable[[str], None] | None = None,
        on_activity: Callable[[dict[str, Any]], None] | None = None,
        on_dnd: Callable[[bool], None] | None = None,
        audit: Callable[[str, str], None] | None = None,
        memory: Any = None,
        task_source: Callable[[], list[Any]] | None = None,
        presence: presence_mod.PresenceProbe | None = None,
        gmail_provider: Callable[[], list[dict[str, Any]]] | None = None,
        daily_briefing_provider: Callable[[], str | None] | None = None,
        llm_briefing: Callable[[str], str] | None = None,
        clock: Callable[[], float] = time.time,
        monotonic: Callable[[], float] = time.monotonic,
        timer_factory: Callable[[float, Callable[[], None]], Any] | None = None,
        state_provider: Callable[[], dict[str, Any]] | None = None,
        profile_store: Any = None,
        on_proactivity_change: Callable[[int, str], None] | None = None,
    ) -> None:
        self.settings = settings
        self._profile_store = profile_store
        self._on_proactivity_change = on_proactivity_change
        self._speak = speak
        self._notify = notify or (lambda text: None)
        self._on_activity = on_activity or (lambda item: None)
        self._on_dnd = on_dnd or (lambda active: None)
        self._dnd_state: bool | None = None
        self._audit = audit or (lambda event, detail: None)
        self._memory = memory
        self._task_source = task_source or (lambda: [])
        self._presence = presence or presence_mod.PresenceProbe()
        self._gmail_provider = gmail_provider
        self._daily_briefing_provider = daily_briefing_provider
        self._llm_briefing = llm_briefing
        self._clock = clock
        self._monotonic = monotonic
        self._timer_factory = timer_factory or _default_timer
        self._state_provider = state_provider or (lambda: {})
        self._lock = threading.RLock()
        self._triggers: dict[str, Any] | None = None
        self._timer: Any = None
        self._timer_seq = 0
        self._queue: list[_Queued] = []
        self._last_trigger_at: dict[str, float] = {}
        self._last_key_at: dict[str, float] = {}
        self._followup: dict[str, Any] | None = None
        self._last_candidate: Any = None
        self._notified_keys: dict[str, float] = {}
        self._last_delivered_at: float | None = None
        self._daily_day = ""
        self._daily_count = 0
        self._llm_day = ""
        self._emergency_until = 0.0
        self._started = False

    # -- config helpers -----------------------------------------------------
    def config(self) -> dict[str, Any]:
        raw = self.settings.get("proactive") or {}
        merged = json.loads(json.dumps(DEFAULT_CFG))
        _deep_merge(merged, raw)
        if self._profile_store is not None:
            profile = self._profile_store.get()
            merged["quiet_hours"] = {
                "enabled": profile["quiet_hours_enabled"],
                "start": profile["quiet_hours_start"],
                "end": profile["quiet_hours_end"],
            }
        return merged

    def _limits(self, cfg: dict[str, Any]) -> tuple[int, int, float]:
        def integer(key: str, default: int) -> int:
            try:
                return max(0, int(cfg.get(key, default)))
            except (TypeError, ValueError):
                return default

        def seconds(key: str, default: float) -> float:
            try:
                return max(0.0, float(cfg.get(key, default)))
            except (TypeError, ValueError):
                return default

        daily = integer("daily_cap", 8)
        hourly = integer("hourly_cap", 4)
        gap = seconds("min_gap_seconds", 900.0)
        if self._profile_store is not None:
            profile = self._profile_store.get()
            level = int(profile.get("proactivity", 2))
            profile_daily, profile_hourly, profile_gap = _PROFILE_LIMITS.get(
                level, _PROFILE_LIMITS[2])
            daily = min(daily, profile_daily)
            hourly = min(hourly, profile_hourly)
            gap = max(gap, profile_gap)
        if cfg.get("talkativeness") == "quiet":
            daily = hourly = 0
        elif cfg.get("talkativeness") == "less":
            daily = min(daily, 2)
            hourly = min(hourly, 1)
            gap = max(gap, 3600.0)
        return daily, hourly, gap

    def _update_config(self, **patch: Any) -> dict[str, Any]:
        cfg = self.config()
        cfg.update(patch)
        self.settings.set("proactive", cfg)
        return cfg

    def _trigger_cfg(self, cfg: dict[str, Any], name: str) -> dict[str, Any]:
        return dict((cfg.get("triggers") or {}).get(name) or {})

    def trigger_enabled(self, cfg: dict[str, Any], name: str) -> bool:
        if name in (cfg.get("muted_triggers") or []):
            return False
        entry = self._trigger_cfg(cfg, name)
        default = self._manifest(name).enabled_by_default
        return bool(entry.get("enabled", default))

    def _manifest(self, name: str):
        from aura import proactive_triggers

        return proactive_triggers.TRIGGERS[name]

    # -- lifecycle ----------------------------------------------------------
    def start(self) -> None:
        with self._lock:
            if self._started:
                return
            self._started = True
        self._sync_dnd()
        self.arm()

    def stop(self, *, clear_queue: bool = False) -> None:
        with self._lock:
            self._started = False
            self._cancel_timer()
            if clear_queue:
                self._queue.clear()
            self._followup = None

    def emergency_stop(self) -> None:
        """"Aura, para": drop queued proactive items, keep the scheduler."""
        with self._lock:
            dropped = len(self._queue)
            self._queue.clear()
            self._followup = None
            # Do not let a trigger that was just cancelled be regenerated by
            # the next tick (an overdue reminder would otherwise speak 0.5 s
            # after the user said "para").
            self._emergency_until = self._clock() + 30.0
        self._audit_json({"trigger": "emergency_stop", "delivery": "dropped",
                          "queued_dropped": dropped})
        if self._started and self.config().get("enabled"):
            self.arm()

    def reload(self) -> None:
        """Settings changed: rebuild plugins and re-arm the single timer."""
        with self._lock:
            self._triggers = None
            self._cancel_timer()
        if self.config().get("enabled"):
            self.start()
            self.arm()

    @property
    def started(self) -> bool:
        return self._started

    # -- trigger plumbing ---------------------------------------------------
    def _plugins(self) -> dict[str, Any]:
        with self._lock:
            if self._triggers is not None:
                return self._triggers
        from aura import proactive_triggers

        cfg = self.config()
        triggers_cfg = dict(cfg.get("triggers") or {})
        if "gmail_vip" in triggers_cfg:
            triggers_cfg["gmail_vip"] = dict(
                triggers_cfg["gmail_vip"],
                vip_rules=cfg.get("gmail_vip_rules") or [],
                interval_minutes=cfg.get("gmail_interval_minutes", 15),
            )
        plugins = proactive_triggers.build_triggers(
            {"triggers": triggers_cfg}, gmail_provider=self._gmail_provider)
        with self._lock:
            self._triggers = plugins
        return plugins

    def _tasks(self) -> list[Any]:
        try:
            return list(self._task_source() or [])
        except Exception:
            log.warning("proactive task source failed", exc_info=True)
            return []

    def _gate_state(self, cfg: dict[str, Any], presence: Any,
                    now: float) -> GateState:
        live = {}
        try:
            live = dict(self._state_provider() or {})
        except Exception:
            log.debug("state provider failed", exc_info=True)
        self._roll_daily(now, cfg)
        daily_cap, hourly_cap, min_gap = self._limits(cfg)
        history = _delivery_timestamps(cfg, now)
        last_delivered_at = max(
            history, default=self._last_delivered_at)

        def number(key: str, default: float) -> float:
            value = cfg.get(key)
            if value is None:
                return default
            try:
                return float(value)
            except (TypeError, ValueError):
                return default

        return GateState(
            enabled=bool(cfg.get("enabled")),
            dnd_until=number("dnd_until", 0.0),
            quiet_hours=dict(cfg.get("quiet_hours") or {}),
            min_gap_seconds=min_gap,
            daily_cap=daily_cap,
            delivered_today=self._daily_count,
            last_delivered_at=last_delivered_at,
            speaking=bool(live.get("speaking")),
            user_speaking=bool(live.get("user_speaking")),
            typing=bool(live.get("typing")),
            idle_seconds=presence.idle_seconds,
            away_threshold=number("away_threshold_seconds", 600.0),
            fullscreen=bool(presence.fullscreen) or bool(live.get("fullscreen")),
            fullscreen_suppression=True,
            muted=bool(live.get("muted")),
            microphone_in_use=bool(live.get("microphone_in_use")),
            call_app_active=bool(live.get("call_app_active")),
            session_locked=bool(live.get("session_locked")),
            hourly_cap=hourly_cap,
            delivered_last_hour=sum(
                1 for timestamp in history
                if now - float(timestamp) < 3600.0
                and float(timestamp) <= now),
        )

    def _roll_daily(self, now: float, cfg: dict[str, Any] | None = None) -> None:
        day = datetime.fromtimestamp(now).strftime("%Y-%m-%d")
        cfg = cfg or self.config()
        history = _delivery_timestamps(cfg, now)
        self._daily_day = day
        self._daily_count = sum(
            1 for timestamp in history
            if datetime.fromtimestamp(float(timestamp)).strftime("%Y-%m-%d")
            == day)

    # -- evaluation ---------------------------------------------------------
    def evaluate(self, now: float | None = None,
                 presence: presence_mod.Presence | None = None) -> list[dict]:
        """One scheduler pass. Returns a per-candidate result list (tests/UI)."""
        now = self._clock() if now is None else float(now)
        cfg = self.config()
        self._sync_dnd(now)
        if not cfg.get("enabled") or not self._started:
            self._cancel_timer()
            return []
        daily_cap, hourly_cap, _ = self._limits(cfg)
        if daily_cap <= 0 or hourly_cap <= 0:
            self._cancel_timer()
            return []
        if now < self._emergency_until:
            self.arm()
            return []
        presence = presence or self._presence.snapshot()
        results: list[dict] = []
        with self._lock:
            self._roll_daily(now, cfg)
            self._expire_followup(now)
            self._expire_queue(now, results)
            plugins = self._plugins()
            queued = self._queued_candidates(now, results)
            candidates = self._collect(cfg, plugins, presence, now, results)
            # A candidate that is already queued must not be emitted twice
            # (e.g. an overdue reminder deferred while the user was away).
            queued_keys = {candidate.key for candidate in queued}
            candidates = [candidate for candidate in candidates
                          if candidate.key not in queued_keys] + queued
            candidates = self._filter(cfg, candidates, now)
        self._maybe_briefing_llm(candidates, cfg, now)
        lows = [item for item in candidates if item.priority == "low"]
        highs = [item for item in candidates if item.priority != "low"]
        highs.sort(key=lambda item: _priority_rank(item.priority))
        ordered = highs + ([_digest(lows)] if lows else [])
        for candidate in ordered:
            results.append(self._deliver(candidate, cfg, presence, now))
        self._publish_status(cfg, now)
        self.arm()
        return results

    def _collect(self, cfg: dict[str, Any], plugins: dict[str, Any],
                 presence: presence_mod.Presence, now: float,
                 results: list[dict]) -> list[Any]:
        from aura import proactive_triggers

        ctx = proactive_triggers.TriggerContext(
            now=now, tasks=proactive_triggers._task_dicts(self._tasks()),
            presence_idle=presence.idle_seconds,
            presence_fullscreen=presence.fullscreen,
            user_name=(
                str(self._profile_store.get().get("name") or "")
                if self._profile_store is not None else
                str(self.settings.get("user_name") or "")),
            settings={
                "weather_summary": self.settings.get("weather_summary"),
                "google_briefing_provider": self._daily_briefing_provider,
            },
        )
        collected: list[Any] = []
        for name in ("reminders", "daily_briefing"):
            if not self.trigger_enabled(cfg, name):
                continue
            plugin = plugins.get(name)
            if plugin is None:
                continue
            for candidate in plugin.candidates(ctx):
                collected.append(candidate)
        if self.trigger_enabled(cfg, "return_away"):
            plugin = plugins.get("return_away")
            if plugin is not None:
                collected.extend(plugin.candidates(
                    ctx, float(cfg.get("away_threshold_seconds") or 600.0)))
        if self.trigger_enabled(cfg, "wellness"):
            plugin = plugins.get("wellness")
            if plugin is not None:
                collected.extend(plugin.candidates(ctx))
        if self.trigger_enabled(cfg, "gmail_vip"):
            plugin = plugins.get("gmail_vip")
            if plugin is not None:
                collected.extend(plugin.candidates(ctx))
        # Trigger speak/notify preference is applied here, not in templates.
        for candidate in collected:
            entry = self._trigger_cfg(cfg, candidate.trigger)
            if "speak" in entry:
                candidate.speak = bool(entry["speak"])
        return collected

    def _queued_candidates(self, now: float,
                           results: list[dict]) -> list[Any]:
        out: list[Any] = []
        for item in list(self._queue):
            if item.not_before > now:
                continue
            self._queue.remove(item)
            if isinstance(getattr(item.candidate, "item", None), dict):
                # Re-check the gate, but don't re-apply trigger cooldowns to
                # something we already decided to deliver later.
                item.candidate.item["from_queue"] = True
                item.candidate.item["_queued_expires_at"] = item.expires_at
            out.append(item.candidate)
        return out

    def _maybe_briefing_llm(self, candidates: list[Any],
                            cfg: dict[str, Any], now: float) -> None:
        """At most one LLM call per day, only if the user enabled it.

        Quota/network failure keeps the template text: the briefing still says
        the same structured facts, just less polished.
        """
        if self._llm_briefing is None:
            return
        entry = self._trigger_cfg(cfg, "daily_briefing")
        if not entry.get("llm_summary"):
            return
        day = datetime.fromtimestamp(now).strftime("%Y-%m-%d")
        if self._llm_day == day:
            return
        briefing = next((item for item in candidates
                         if item.trigger == "daily_briefing"), None)
        if briefing is None:
            return
        if isinstance(getattr(briefing, "item", None), dict) \
                and briefing.item.get("personal_data"):
            return
        self._llm_day = day           # count the attempt, success or not
        try:
            summary = self._llm_briefing(briefing.text)
        except Exception:
            log.info("briefing LLM call failed", exc_info=True)
            return
        if summary and str(summary).strip():
            briefing.text = sanitize.clean_external_text(str(summary), 220)
            briefing.untrusted_text = True
            self._audit_json({"trigger": "daily_briefing", "delivery": "llm",
                              "priority": "normal"})

    def _filter(self, cfg: dict[str, Any], candidates: list[Any],
                now: float) -> list[Any]:
        delivered = dict(cfg.get("delivered") or {})
        kept: list[Any] = []
        for candidate in candidates:
            details = candidate.item if isinstance(
                getattr(candidate, "item", None), dict) else {}
            watched = bool(details.get("watched"))
            from_queue = bool(details.get("from_queue"))
            if self.trigger_enabled(cfg, candidate.trigger) is False \
                    and candidate.trigger != "digest" and not watched:
                self._audit_json({
                    "trigger": candidate.trigger, "key": candidate.key,
                    "priority": candidate.priority, "delivery": "dropped",
                    "reason": "muted",
                })
                continue
            if (getattr(candidate, "check_in", False)
                    and now < float(cfg.get("checkin_declined_until") or 0)):
                continue
            if not from_queue:
                entry = delivered.get(candidate.key)
                if entry and entry.get("state") == candidate.dedupe_state \
                        and now - float(entry.get("ts") or 0) \
                        < DEDUPE_RETENTION_S:
                    continue
            cooldown = _trigger_cooldown(candidate.trigger)
            if not from_queue and not watched:
                last_trigger = self._last_trigger_at.get(candidate.trigger, 0.0)
                if now - last_trigger < cooldown:
                    # Skip, do not queue: a queued item would bypass the
                    # cooldown in the next tick and speak too early.
                    continue
                last_key = self._last_key_at.get(candidate.key, 0.0)
                if now - last_key < cooldown:
                    continue
            kept.append(candidate)
        return kept

    def _deliver(self, candidate: Any, cfg: dict[str, Any],
                 presence: presence_mod.Presence, now: float) -> dict:
        state = self._gate_state(cfg, presence, now)
        decision = decide(state, candidate, now)
        result = {
            "trigger": candidate.trigger, "key": candidate.key,
            "priority": candidate.priority, "mode": decision.mode,
            "reason": decision.reason,
        }
        if decision.mode == "drop":
            self._audit_json({**result, "delivery": "dropped"})
            return result
        if decision.mode == "defer":
            self._queue_candidate(candidate, now, decision.reason)
            if decision.notify:
                self._notify_quiet(candidate)
            self._audit_json({**result, "delivery": "deferred"})
            return result
        if decision.mode == "notify":
            self._notify_quiet(candidate)
            self._last_candidate = candidate
            self._mark_delivered(candidate, cfg, now, count=True)
            self._last_delivered_at = now
            self._audit_json({**result, "delivery": "notified"})
            self._publish_activity(candidate, "notified", decision.reason)
            return result
        # speak
        text = candidate.text
        if candidate.untrusted_text:
            text = sanitize.clean_external_text(text, 180)
        # External text (task titles, subjects, any future trigger) is data:
        # strip URLs, long IDs, markup and instruction markers before it can
        # reach the voice or a Windows notification.
        text = sanitize.clean_external_text(text, 220)
        if candidate.offer:
            # The offer is a fixed local template; it is what makes the short
            # follow-up window ("sí" / "déjalo") natural instead of a dead end.
            text = (text.rstrip() + " " + candidate.offer).strip()
        phrase_hashes = list(cfg.get("recent_phrase_hashes") or [])
        phrase_hash = _phrase_hash(text)
        if phrase_hash in phrase_hashes:
            for prefix in ("Te lo recuerdo: ", "Como recordatorio, ",
                           "Un aviso más: "):
                variant = prefix + text
                variant_hash = _phrase_hash(variant)
                if variant_hash not in phrase_hashes:
                    text, phrase_hash = variant, variant_hash
                    break
            else:
                self._mark_delivered(candidate, cfg, now, count=False)
                self._audit_json({**result, "delivery": "dropped",
                                  "reason": "recent_phrase"})
                return {**result, "mode": "drop",
                        "reason": "recent_phrase"}
        phrase_hashes.append(phrase_hash)
        cfg["recent_phrase_hashes"] = phrase_hashes[-_RECENT_PHRASES_LIMIT:]
        self._last_candidate = candidate
        self._speak(text, "normal")
        self._mark_delivered(candidate, cfg, now, count=True)
        self._last_delivered_at = now
        self._open_followup(candidate, cfg, now)
        self._audit_json({**result, "delivery": "spoken"})
        self._publish_activity(candidate, "spoken", decision.reason)
        return result

    def _notify_quiet(self, candidate: Any) -> None:
        """One quiet Windows notification per candidate, never a repeat."""
        now = self._clock()
        last = self._notified_keys.get(candidate.key, 0.0)
        if now - last < 3600:
            return
        self._notified_keys[candidate.key] = now
        if len(self._notified_keys) > 200:
            ordered = sorted(self._notified_keys.items(), key=lambda pair: pair[1])
            self._notified_keys = dict(ordered[-200:])
        text = sanitize.clean_external_text(candidate.text, 160)
        try:
            self._notify(text)
        except Exception:                    # pragma: no cover - tray failures
            log.debug("proactive notification failed", exc_info=True)

    def notify_watched(self, key: str, text: str, *,
                       verified: bool = True) -> dict | None:
        """Deliver only if the user asked to be told when this work ends.

        This is how background sync/index jobs satisfy "avísame cuando X
        termine" without turning every periodic job into a proactive message.
        """
        if not self._match_watch(f"{key} {text}"):
            return None
        return self.notify_result(key, text, trigger="background_results",
                                  verified=verified)

    def _mark_delivered(self, candidate: Any, cfg: dict[str, Any],
                        now: float, *, count: bool) -> None:
        delivered = dict(cfg.get("delivered") or {})
        delivered[candidate.key] = {"state": candidate.dedupe_state, "ts": now}
        # A digest speaks for its children: mark each child so tomorrow's
        # evaluation does not repeat them individually.
        children = (candidate.item or {}).get("children") if isinstance(
            getattr(candidate, "item", None), dict) else None
        if isinstance(children, dict):
            for child_key, child_state in children.items():
                delivered[str(child_key)] = {"state": str(child_state),
                                            "ts": now}
        if len(delivered) > MAX_DELIVERED_KEYS:
            ordered = sorted(delivered.items(),
                             key=lambda pair: pair[1].get("ts") or 0)
            delivered = dict(ordered[-MAX_DELIVERED_KEYS:])
        cfg["delivered"] = delivered
        if count:
            history = [
                timestamp for timestamp in _delivery_timestamps(cfg, now)
                if now - timestamp < DEDUPE_RETENTION_S
            ]
            history.append(now)
            cfg["delivery_history"] = history[-_DELIVERY_HISTORY_LIMIT:]
        self.settings.set("proactive", cfg)
        self._last_trigger_at[candidate.trigger] = now
        self._last_key_at[candidate.key] = now
        if count:
            self._daily_count += 1
        if candidate.trigger == "daily_briefing":
            plugin = (self._triggers or {}).get("daily_briefing")
            if plugin is not None:
                plugin.mark_delivered(now)

    def _queue_candidate(self, candidate: Any, now: float, reason: str,
                         expires_in: float | None = None,
                         not_before: float | None = None,
                         expires_at: float | None = None) -> None:
        if expires_at is not None:
            expiry = float(expires_at)
        elif expires_in is not None:
            expiry = now + float(expires_in)
        else:
            # A requeued item keeps its original expiry; otherwise a message
            # deferred behind DND/quiet hours could live forever.
            preserved = None
            if isinstance(getattr(candidate, "item", None), dict):
                preserved = candidate.item.get("_queued_expires_at")
            expiry = float(preserved or (now + candidate.expires_in))
        with self._lock:
            for existing in self._queue:
                if existing.candidate.key == candidate.key:
                    existing.candidate = candidate
                    existing.reason = reason
                    existing.expires_at = expiry
                    existing.not_before = max(existing.not_before,
                                              float(not_before or 0.0))
                    return
            if len(self._queue) >= MAX_QUEUE:
                self._queue.pop(0)
            self._queue.append(_Queued(
                candidate=candidate,
                expires_at=expiry,
                reason=reason,
                not_before=float(not_before or 0.0),
            ))

    # -- queue maintenance -------------------------------------------------
    def _expire_queue(self, now: float, results: list[dict]) -> None:
        for item in list(self._queue):
            if item.expires_at <= now:
                self._queue.remove(item)
                payload = {
                    "trigger": item.candidate.trigger,
                    "key": item.candidate.key,
                    "priority": item.candidate.priority,
                    "delivery": "dropped", "reason": "expired",
                }
                self._audit_json(payload)
                results.append({**payload, "mode": "drop"})

    def _expire_followup(self, now: float) -> None:
        item = self._followup
        if item is not None and now > item["until"]:
            self._followup = None
            self._record_ignored(item["candidate"])

    def _record_ignored(self, candidate: Any) -> None:
        cfg = self.config()
        try:
            streak = max(0, int(cfg.get("ignored_interventions", 0))) + 1
        except (TypeError, ValueError):
            streak = 1
        cfg["ignored_interventions"] = streak
        if streak >= _AUTO_BACKOFF_AFTER_IGNORED:
            cfg["ignored_interventions"] = 0
            level = 0
            if self._profile_store is not None:
                level = int(self._profile_store.get().get("proactivity", 2))
                if level > 0:
                    level -= 1
                    if self._on_proactivity_change is not None:
                        self._on_proactivity_change(
                            level, "three_interventions_ignored")
                    else:
                        self._profile_store.update("proactivity", level)
            self._audit_json({
                "trigger": candidate.trigger,
                "reaction": "ignored_backoff",
                "proactivity": level,
            })
        else:
            self._audit_json({
                "trigger": candidate.trigger,
                "reaction": "ignored",
                "ignored_streak": streak,
            })
        self.settings.set("proactive", cfg)

    # -- follow-up window ---------------------------------------------------
    def _open_followup(self, candidate: Any,
                       cfg: dict[str, Any] | None, now: float) -> None:
        try:
            seconds = float((cfg or {}).get("followup_seconds", 10.0))
        except (TypeError, ValueError):
            seconds = 10.0
        self._followup = {
            "candidate": candidate,
            "until": now + max(3.0, min(60.0, seconds)),
        }

    def followup_open(self, now: float | None = None) -> bool:
        now = self._clock() if now is None else now
        self._expire_followup(now)
        return self._followup is not None

    def handle_followup(self, text: str,
                        now: float | None = None) -> FollowupResult | None:
        """Interpret "sí / déjalo / pospón 10 minutos" inside the window.

        Returns None when there is no window or the reply is unrelated, so the
        normal router handles the turn.
        """
        now = self._clock() if now is None else now
        with self._lock:
            self._expire_followup(now)
            item = self._followup
            if item is None:
                return None
            normalized = _normalize(text)
            if not normalized:
                return None
            candidate = item["candidate"]
            if _NEVER.search(normalized):
                self._followup = None
                cfg = self.config()
                cfg["ignored_interventions"] = 0
                self.settings.set("proactive", cfg)
                self._mute_candidate(candidate)
                self._audit_reaction(candidate, "never")
                return FollowupResult("never", candidate)
            if normalized in _NO:
                self._followup = None
                cfg = self.config()
                cfg["ignored_interventions"] = 0
                if getattr(candidate, "check_in", False):
                    try:
                        cooldown = max(60.0, float(
                            cfg.get("checkin_decline_cooldown_seconds", 3600)))
                    except (TypeError, ValueError):
                        cooldown = 3600.0
                    cfg["checkin_declined_until"] = now + cooldown
                self.settings.set("proactive", cfg)
                self._audit_reaction(candidate, "dismissed")
                return FollowupResult("dismiss", candidate)
            if normalized in _YES:
                self._followup = None
                cfg = self.config()
                cfg["ignored_interventions"] = 0
                self.settings.set("proactive", cfg)
                self._audit_reaction(candidate, "accepted")
                return FollowupResult("accept", candidate)
            snooze = _SNOOZE.search(normalized)
            if snooze:
                minutes = _snooze_minutes(snooze)
                self._followup = None
                cfg = self.config()
                cfg["ignored_interventions"] = 0
                self.settings.set("proactive", cfg)
                self._audit_reaction(candidate, f"snoozed:{minutes}m")
                self._queue_candidate(candidate, now, "snoozed",
                                      not_before=now + minutes * 60,
                                      expires_in=max(candidate.expires_in,
                                                     minutes * 60 + 1800))
                # The old timer was armed for the previous item; re-arm so
                # the snoozed message is actually delivered on time.
                self.arm()
                return FollowupResult("snooze", candidate, minutes=minutes)
            # The user changed the subject: close the window, let the router
            # handle the new request.
            self._followup = None
            self._record_ignored(candidate)
            return None

    def candidate_action(self, candidate: Any) -> dict[str, Any] | None:
        """Validated action for a follow-up "yes" (app executes it)."""
        action = getattr(candidate, "action", None)
        if not isinstance(action, dict):
            return None
        if action.get("type") not in _TRUSTED_ACTION_TYPES:
            return None
        return dict(action)

    # -- app signals --------------------------------------------------------
    def notify_result(self, key: str, text: str, *,
                      trigger: str = "background_results",
                      priority: str = "normal",
                      verified: bool = False,
                      untrusted: bool = False,
                      offer: str | None = None,
                      action: dict[str, Any] | None = None,
                      sensitive: bool = False) -> dict | None:
        """App reports a background result; delivered on the next tick."""
        cfg = self.config()
        watched = self._match_watch(f"{key} {text}")
        if not cfg.get("enabled"):
            return None
        if not watched and not self.trigger_enabled(cfg, trigger):
            return None
        from aura.proactive_triggers import Candidate

        if untrusted:
            text = sanitize.clean_external_text(text, 180)
        candidate = Candidate(
            trigger=trigger, key=f"{trigger}:{key}", text=text,
            priority=priority,
            expires_in=300 if trigger == "screen_context" else 2 * 3600,
            offer=offer,
            action=action, dedupe_state=str(key),
            untrusted_text=untrusted, sensitive=sensitive,
            item={"watched": bool(watched), "watch": watched or "",
                  "verified": bool(verified)},
        )
        entry = self._trigger_cfg(cfg, trigger)
        if "speak" in entry:
            candidate.speak = bool(entry["speak"])
        with self._lock:
            self._queue_candidate(candidate, self._clock(), "signal",
                                  expires_in=2 * 3600)
            if watched:
                cfg["watches"] = [item for item in (cfg.get("watches") or [])
                                  if item.get("phrase") != watched]
                self.settings.set("proactive", cfg)
        self.arm(immediate=True)
        return {"trigger": trigger, "key": candidate.key,
                "priority": priority, "text": text, "verified": verified}

    def notify_failure(self, key: str, text: str) -> dict | None:
        return self.notify_result(key, text, trigger="integration_signals",
                                  priority="urgent", verified=True)

    def watch_for(self, phrase: str) -> str | None:
        """'Aura, avísame cuando X termine' -> bounded, explicit watch."""
        cleaned = sanitize.safe_title(str(phrase or "").strip(" .!?"))
        if not cleaned:
            return None
        cfg = self.config()
        watches = [item for item in (cfg.get("watches") or [])
                   if isinstance(item, dict)]
        now = self._clock()
        watches = [item for item in watches
                   if now - float(item.get("created") or 0) < WATCH_RETENTION_S]
        watches.append({"phrase": cleaned, "created": now})
        cfg["watches"] = watches[-MAX_WATCHES:]
        self.settings.set("proactive", cfg)
        if self._memory is not None:
            try:
                self._memory.remember(
                    f"Aura debe avisarme cuando termine: {cleaned}")
            except Exception:
                log.debug("watch memory save failed", exc_info=True)
        return cleaned

    def _match_watch(self, label: str) -> str | None:
        cfg = self.config()
        words = {word for word in re.findall(r"[a-z0-9áéíóúñ]{3,}",
                                              label.casefold())}
        for item in reversed(cfg.get("watches") or []):
            phrase = str(item.get("phrase") or "")
            tokens = {word for word in re.findall(r"[a-z0-9áéíóúñ]{3,}",
                                                   phrase.casefold())}
            if tokens and tokens & words:
                return phrase
        return None

    # -- commands -----------------------------------------------------------
    def set_dnd(self, minutes: float | None = None, *, until_midnight: bool = False
                ) -> float:
        now = self._clock()
        until = 0.0
        if minutes:
            until = now + max(1.0, float(minutes)) * 60
        elif until_midnight:
            local = datetime.fromtimestamp(now)
            tomorrow = (local + timedelta(days=1)).replace(
                hour=0, minute=0, second=0, microsecond=0)
            until = tomorrow.timestamp()
        self._update_config(dnd_until=until)
        self._sync_dnd(now)
        self._audit_json({
            "trigger": "dnd", "delivery": "set",
            "minutes": round((until - now) / 60, 1) if until else 0,
        })
        # Re-arm at the DND end instead of leaving a distant reminder timer
        # running past the moment the user expects messages to resume.
        self.arm()
        return until

    def clear_dnd(self, now: float | None = None) -> None:
        self._update_config(dnd_until=0.0)
        self._sync_dnd(self._clock() if now is None else now)
        self._audit_json({"trigger": "dnd", "delivery": "cleared"})
        self.arm()

    def _sync_dnd(self, now: float | None = None) -> bool:
        """Notify the tray once when DND starts or expires (no polling)."""
        now = self._clock() if now is None else now
        active = float(self.config().get("dnd_until") or 0.0) > now
        if active != self._dnd_state:
            self._dnd_state = active
            try:
                self._on_dnd(active)
            except Exception:               # pragma: no cover - UI optional
                log.debug("dnd indicator callback failed", exc_info=True)
        return active

    def dnd_active(self, now: float | None = None) -> bool:
        now = self._clock() if now is None else now
        return float(self.config().get("dnd_until") or 0) > now

    def adjust_talkativeness(self, direction: str) -> str:
        """Global 'habla menos / habla más' for narration and proactive."""
        levels = ["quiet", "less", "normal", "more"]
        cfg = self.config()
        current = str(cfg.get("talkativeness") or "normal")
        index = levels.index(current) if current in levels else 2
        index = max(0, min(len(levels) - 1, index + (
            1 if direction == "more" else -1)))
        new_level = levels[index]
        base = DEFAULT_CFG
        if new_level == "quiet":
            cfg["daily_cap"] = 0
            cfg["min_gap_seconds"] = 3600.0
        elif new_level == "less":
            cfg["daily_cap"] = max(1, int(base["daily_cap"]) // 2)
            cfg["min_gap_seconds"] = 1800.0
        elif new_level == "more":
            cfg["daily_cap"] = int(base["daily_cap"]) * 2
            cfg["min_gap_seconds"] = 600.0
        else:
            cfg["daily_cap"] = base["daily_cap"]
            cfg["min_gap_seconds"] = base["min_gap_seconds"]
        cfg["talkativeness"] = new_level
        self.settings.set("proactive", cfg)
        narration = dict(self.settings.get("narration") or {})
        order = ["silent", "minimal", "normal", "chatty"]
        current_n = str(narration.get("verbosity") or "normal")
        idx_n = order.index(current_n) if current_n in order else 2
        if direction == "more":
            idx_n = min(len(order) - 1, idx_n + 1)
        else:
            idx_n = max(0, idx_n - 1)
        narration["verbosity"] = order[idx_n]
        self.settings.set("narration", narration)
        return narration["verbosity"]

    def _mute_candidate(self, candidate: Any) -> str:
        """Create explicit mute rules for the candidate's real trigger(s)."""
        if getattr(candidate, "trigger", "") == "digest":
            item = getattr(candidate, "item", {}) or {}
            names = [name for name in (item.get("triggers") or [])
                     if name in _known_triggers()]
            labels = [self.mute_trigger(name) for name in names]
            return ", ".join(labels)
        return self.mute_trigger(str(getattr(candidate, "trigger", "")))

    def mute_last_trigger(self) -> str | None:
        """"Ya no me avises de esto" outside the follow-up window."""
        candidate = self._last_candidate
        if candidate is None:
            return None
        label = self._mute_candidate(candidate)
        return label or None

    def mute_trigger(self, name: str) -> str:
        cfg = self.config()
        muted = [item for item in (cfg.get("muted_triggers") or [])
                 if item != name]
        muted.append(name)
        self.settings.set("proactive", {**cfg, "muted_triggers": muted})
        label = _safe_label(name)
        if self._memory is not None:
            try:                            # explicit user-approved preference
                self._memory.remember(
                    f"No avisarme de: {label} (pedido por el usuario)")
            except Exception:
                log.debug("mute-rule memory save failed", exc_info=True)
        self._audit_json({"trigger": name, "delivery": "muted",
                          "reason": "user_rule"})
        self._queue = [
            item for item in self._queue
            if item.candidate.trigger != name
            and name not in ((getattr(item.candidate, "item", {}) or {})
                             .get("triggers") or [])
        ]
        return label

    def test_message(self) -> str:
        """Settings button: an explicit one-shot sample, bypassing the queue.

        The master toggle still governs speech (hard rule), so a disabled
        manager answers with an explanation instead of talking.
        """
        if not self.config().get("enabled"):
            return ("Primero activa los avisos proactivos; así no hablo "
                    "solo de la nada.")
        try:
            live = self._state_provider() or {}
        except Exception:
            live = {}
        if live.get("muted"):
            return ("La voz está silenciada. Actívala para escuchar la "
                    "prueba; el aviso igual puede salir como notificación.")
        text = ("Así me voy a oír cuando tenga algo que contarte, "
                "sin interrumpirte si estás ocupado.")
        self._speak(text, "normal")
        self._audit_json({"trigger": "test", "delivery": "spoken",
                          "priority": "normal"})
        return text

    # -- scheduling ---------------------------------------------------------
    def next_due(self, now: float | None = None) -> float | None:
        cfg = self.config()
        daily_cap, hourly_cap, min_gap = self._limits(cfg)
        if (not cfg.get("enabled") or daily_cap <= 0 or hourly_cap <= 0):
            return None
        now = self._clock() if now is None else float(now)
        self._expire_followup(now)
        candidates: list[float] = []
        with self._lock:
            queued = list(self._queue)
        for item in queued:
            candidates.append(max(0.0, item.expires_at - now))
            if item.not_before > now:
                candidates.append(item.not_before - now)
            # Wake at the actual gate boundary instead of polling every couple
            # of minutes while a message waits. Only return-from-away needs a
            # short probe because Windows has no "user came back" event.
            reason = item.reason
            if reason == "away":
                candidates.append(120.0)
            elif reason == "dnd" and float(cfg.get("dnd_until") or 0) > now:
                candidates.append(float(cfg["dnd_until"]) - now)
            elif reason == "quiet_hours":
                remaining = _quiet_hours_remaining(now, cfg)
                if remaining is not None:
                    candidates.append(remaining)
            elif reason == "min_gap" and self._last_delivered_at is not None:
                try:
                    gap = float(cfg.get("min_gap_seconds") or 900.0)
                except (TypeError, ValueError):
                    gap = 900.0
                candidates.append(max(15.0, self._last_delivered_at + gap - now))
            elif reason == "daily_cap":
                candidates.append(_seconds_to_midnight(now))
            elif reason in ("user_typing", "user_speaking", "aura_speaking"):
                candidates.append(15.0)
            else:
                candidates.append(120.0)
        if self._followup is not None:
            candidates.append(max(0.0, self._followup["until"] - now))
        if self.trigger_enabled(cfg, "daily_briefing"):
            from aura import proactive_triggers

            plugin = (self._plugins().get("daily_briefing"))
            day = datetime.fromtimestamp(now).strftime("%Y-%m-%d")
            delivered = (cfg.get("delivered") or {}).get(f"briefing:{day}")
            delivered_day = day if (isinstance(delivered, dict)
                                    and delivered.get("state") == day) else ""
            wait = proactive_triggers.next_briefing_seconds(
                self._trigger_cfg(cfg, "daily_briefing"), now, delivered_day)
            if wait is not None:
                candidates.append(wait)
        if self.trigger_enabled(cfg, "gmail_vip") and self._gmail_provider:
            plugin = (self._plugins().get("gmail_vip"))
            if plugin is not None and plugin.rules:
                candidates.append(max(
                    60.0, plugin.interval_seconds -
                    (now - plugin._last_check)))
        if self.trigger_enabled(cfg, "return_away"):
            candidates.append(120.0)       # one wake-up every 2 min while enabled
        if self.trigger_enabled(cfg, "wellness"):
            plugin = (self._plugins().get("wellness"))
            if plugin is not None:
                candidates.append(plugin.interval_seconds)
        if self.trigger_enabled(cfg, "reminders"):
            tasks = self._tasks()
            soon_ms = None
            for task in tasks:
                due = _task_due_epoch(task)
                if due is None:
                    continue
                if due <= now:
                    soon_ms = 1800.0        # overdue sweep, no busy loop
                    break
                wait = max(60.0, due - now - 30 * 60)
                soon_ms = wait if soon_ms is None else min(soon_ms, wait)
            if soon_ms is not None:
                candidates.append(soon_ms)
        last = max(_delivery_timestamps(cfg, now),
                   default=self._last_delivered_at)
        if last is not None:
            gap = min_gap
            if gap > 0:
                candidates.append(max(15.0, last + gap - now))
        dnd_until = float(cfg.get("dnd_until") or 0.0)
        if dnd_until > now:
            candidates.append(dnd_until - now)
        if self._emergency_until > now:
            candidates.append(self._emergency_until - now)
        if not candidates:
            return None
        # A far-future reminder must not turn into a half-hour polling loop.
        # New tasks and syncs call arm(immediate=True); return-from-away and
        # queued items add their own short wakes while they need attention.
        minimum_wait = 0.1 if self._followup is not None else 15.0
        return max(minimum_wait, min(6 * 3600.0, min(candidates)))

    def arm(self, *, immediate: bool = False) -> None:
        cfg = self.config()
        if not cfg.get("enabled") or not self._started:
            self._cancel_timer()
            return
        delay = 1.0 if immediate else self.next_due()
        if delay is None:
            delay = 6 * 3600.0              # nothing scheduled: rare safety wake
        with self._lock:
            self._cancel_timer()
            self._timer_seq += 1
            seq = self._timer_seq

            def fire() -> None:
                self._on_timer(seq)

            self._timer = self._timer_factory(max(0.5, delay), fire)

    def _on_timer(self, seq: int) -> None:
        with self._lock:
            if seq != self._timer_seq:
                return
            self._timer = None
        try:
            self.evaluate()
        except Exception:
            log.warning("proactive evaluation failed", exc_info=True)
            self.arm()

    def _cancel_timer(self) -> None:
        timer, self._timer = self._timer, None
        if timer is not None:
            try:
                timer.cancel()
            except Exception:               # pragma: no cover
                pass

    # -- diagnostics / audit ------------------------------------------------
    def status(self, now: float | None = None) -> dict[str, Any]:
        now = self._clock() if now is None else now
        cfg = self.config()
        self._roll_daily(now, cfg)
        daily_cap, hourly_cap, _ = self._limits(cfg)
        delivered_last_hour = sum(
            1 for timestamp in _delivery_timestamps(cfg, now)
            if now - timestamp < 3600.0)
        dnd_until = float(cfg.get("dnd_until") or 0)
        return {
            "enabled": bool(cfg.get("enabled")),
            "dnd_active": dnd_until > now,
            "dnd_minutes_left": round((dnd_until - now) / 60, 1)
            if dnd_until > now else 0,
            "queued": len(self._queue),
            "delivered_today": self._daily_count,
            "delivered_last_hour": delivered_last_hour,
            "daily_cap": daily_cap,
            "talkativeness": cfg.get("talkativeness"),
            "hourly_cap": hourly_cap,
            "muted_triggers": list(cfg.get("muted_triggers") or []),
            "followup_open": self.followup_open(now),
        }

    def triggers_public(self) -> list[dict[str, Any]]:
        from aura import proactive_triggers

        return [manifest.public_dict()
                for manifest in proactive_triggers.TRIGGERS.values()]

    def _publish_activity(self, candidate: Any, delivery: str,
                          reason: str) -> None:
        try:
            self._on_activity({
                "kind": "proactive", "trigger": candidate.trigger,
                "priority": candidate.priority, "delivery": delivery,
                "text": sanitize.clean_external_text(candidate.text, 140),
                "reason": reason,
            })
        except Exception:                    # pragma: no cover
            log.debug("proactive activity callback failed", exc_info=True)

    def _publish_status(self, cfg: dict[str, Any], now: float) -> None:
        if not self._queue and not self.followup_open(now):
            return
        try:
            self._on_activity({
                "kind": "proactive_status",
                "queued": len(self._queue),
                "dnd": self.dnd_active(now),
            })
        except Exception:                    # pragma: no cover
            log.debug("proactive status callback failed", exc_info=True)

    def _audit_reaction(self, candidate: Any, reaction: str) -> None:
        self._audit_json({
            "trigger": candidate.trigger, "key": candidate.key,
            "reaction": reaction, "delivery": "followup",
        })

    def _audit_json(self, payload: dict[str, Any]) -> None:
        """Audit only what the history needs; never email subjects/bodies."""
        safe = dict(payload)
        try:
            self._audit("proactive", json.dumps(safe, ensure_ascii=False,
                                               sort_keys=True))
        except Exception:                    # pragma: no cover - db closed
            log.debug("proactive audit failed", exc_info=True)


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------
def _delivery_timestamps(cfg: dict[str, Any], now: float) -> list[float]:
    raw = cfg.get("delivery_history")
    if not isinstance(raw, list):
        return []
    timestamps = []
    for value in raw:
        try:
            timestamp = float(value)
        except (TypeError, ValueError, OverflowError):
            continue
        if 0 <= now - timestamp < DEDUPE_RETENTION_S:
            timestamps.append(timestamp)
    return timestamps


def _default_timer(delay: float, callback: Callable[[], None]) -> Any:
    timer = threading.Timer(max(0.1, delay), callback)
    timer.daemon = True
    timer.start()
    return timer


def _deep_merge(base: dict[str, Any], extra: dict[str, Any]) -> None:
    for key, value in (extra or {}).items():
        if isinstance(value, dict) and isinstance(base.get(key), dict):
            _deep_merge(base[key], value)
        else:
            base[key] = value


def _quiet_hours_remaining(now: float, cfg: dict[str, Any]) -> float | None:
    quiet = dict(cfg.get("quiet_hours") or {})
    local = datetime.fromtimestamp(now)
    if not _in_quiet_hours(local, quiet):
        return None
    from aura.proactive_triggers import parse_hhmm

    hour, minute = parse_hhmm(str(quiet.get("end") or "07:30"), (7, 30))
    end = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if end <= local:
        end += timedelta(days=1)
    return max(15.0, (end - local).total_seconds())


def _seconds_to_midnight(now: float) -> float:
    local = datetime.fromtimestamp(now)
    tomorrow = (local + timedelta(days=1)).replace(
        hour=0, minute=0, second=0, microsecond=0)
    return max(15.0, (tomorrow - local).total_seconds())


def _priority_rank(priority: str) -> int:
    return {"urgent": 0, "normal": 1, "low": 2}.get(priority, 1)


def _trigger_cooldown(name: str) -> float:
    try:
        from aura import proactive_triggers

        return proactive_triggers.TRIGGERS[name].cooldown_seconds
    except Exception:
        return 60.0


def _digest(candidates: list[Any]) -> Any:
    from aura import proactive_triggers

    digest = proactive_triggers.digest_candidates(candidates)
    return digest or candidates[0]


def _normalize(text: str) -> str:
    import unicodedata

    value = unicodedata.normalize("NFKD", str(text or "").lower())
    value = "".join(char for char in value if not unicodedata.combining(char))
    return " ".join(value.replace("¡", "").replace("¿", "")
                    .strip(" .!?,").split())


def _phrase_hash(text: str) -> str:
    return hashlib.sha256(_normalize(text).encode("utf-8")).hexdigest()


def _snooze_minutes(match: re.Match) -> int:
    if match.group("hours"):
        return max(1, int(match.group("hours")) * 60)
    if match.group("minutes"):
        return max(1, min(720, int(match.group("minutes"))))
    return 10


def _safe_label(name: str) -> str:
    try:
        from aura import proactive_triggers

        return proactive_triggers.TRIGGERS[name].label_es
    except Exception:
        return sanitize.safe_title(name)


def _known_triggers() -> frozenset[str]:
    try:
        from aura import proactive_triggers

        return frozenset(proactive_triggers.TRIGGERS)
    except Exception:                        # pragma: no cover
        return frozenset()


def _task_due_epoch(task: Any) -> float | None:
    raw = task.get("due_utc") if isinstance(task, dict) else \
        getattr(task, "due_utc", None)
    if not raw:
        return None
    try:
        return datetime.fromisoformat(str(raw).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return None


def digest_key(candidate: Any) -> str:
    """Stable short id for audit (avoids logging sensitive text)."""
    return hashlib.sha1(str(getattr(candidate, "key", "")).encode()).hexdigest()[:12]


@dataclass
class StreamerStatus:
    platform: str
    username: str
    is_live: bool = False
    title: str = ""
    url: str = ""
    status: str = "offline"
    note: str = ""


class StreamerAlertMonitor:
    """Periodic, deduplicated live checks for Twitch/Kick/YouTube/TikTok."""

    def __init__(self, settings: Any | None = None,
                 notify: Callable[[str], None] | None = None,
                 speak: Callable[[str], None] | None = None,
                 request_fn: Callable[..., requests.Response] | None = None,
                 clock: Callable[[], float] = time.time):
        self.settings = settings or {}
        self._notify = notify or (lambda message: None)
        self._speak = speak or (lambda message: None)
        self._request = request_fn or requests.get
        self._clock = clock
        self._cache: dict[str, StreamerStatus] = {}

    def _cfg(self) -> dict[str, Any]:
        if isinstance(self.settings, dict):
            value = self.settings.get("streamer_alerts") or {}
            return value if isinstance(value, dict) else {}
        if hasattr(self.settings, "get"):
            value = self.settings.get("streamer_alerts") or {}
            return value if isinstance(value, dict) else {}
        return {}

    def _watchers(self) -> list[dict[str, Any]]:
        cfg = self._cfg()
        watchers = cfg.get("watchers") or []
        return [w for w in watchers if isinstance(w, dict)]

    def add_watcher(self, platform: str, username: str, display_name: str | None = None,
                    channel_id: str | None = None) -> dict[str, Any]:
        platform = str(platform or "").strip().lower()
        username = str(username or "").strip()
        if not platform or not username:
            raise ValueError("platform y username son obligatorios")
        if platform not in {"twitch", "kick", "youtube", "tiktok"}:
            raise ValueError("plataforma no soportada")
        watcher = {
            "platform": platform,
            "username": username,
            "display_name": (display_name or username).strip(),
            "channel_id": (channel_id or "").strip(),
        }
        cfg = self._cfg()
        existing = [item for item in self._watchers() if item.get("platform") == platform and item.get("username") == username]
        if not existing:
            watchers = self._watchers()
            watchers.append(watcher)
            cfg["watchers"] = watchers
        self._save_cfg(cfg)
        return watcher

    def remove_watcher(self, platform: str, username: str) -> bool:
        platform = str(platform or "").strip().lower()
        username = str(username or "").strip()
        cfg = self._cfg()
        watchers = [w for w in self._watchers() if not (w.get("platform") == platform and w.get("username") == username)]
        if len(watchers) == len(self._watchers()):
            return False
        cfg["watchers"] = watchers
        self._save_cfg(cfg)
        return True

    def list_watchers(self) -> list[dict[str, Any]]:
        return [dict(item) for item in self._watchers()]

    def live_now(self) -> list[StreamerStatus]:
        statuses: list[StreamerStatus] = []
        for watcher in self._watchers():
            status = self.check_watcher(watcher)
            if status.is_live:
                statuses.append(status)
        return statuses

    def check_watcher(self, watcher: dict[str, Any]) -> StreamerStatus:
        platform = str(watcher.get("platform") or "").strip().lower()
        username = str(watcher.get("username") or "").strip()
        if not platform or not username:
            return StreamerStatus(platform, username, False, status="misconfigured", note="falta username")
        if platform == "twitch":
            return self._check_twitch(username)
        if platform == "kick":
            return self._check_kick(username)
        if platform == "youtube":
            return self._check_youtube(watcher.get("channel_id") or username)
        if platform == "tiktok":
            return StreamerStatus(platform, username, False, status="unsupported",
                                  note="TikTok no expone una API oficial para vigilar cuentas ajenas; requiere proveedor externo y hay que avisarlo claramente.")
        return StreamerStatus(platform, username, False, status="unsupported", note="plataforma no soportada")

    def poll(self) -> list[StreamerStatus]:
        items: list[StreamerStatus] = []
        for watcher in self._watchers():
            status = self.check_watcher(watcher)
            key = f"{status.platform}:{status.username}"
            prev = self._cache.get(key)
            if status.is_live and (prev is None or not prev.is_live):
                message = f"{status.username} está en vivo en {status.platform}"
                if status.title:
                    message += f": {status.title}"
                if status.url:
                    message += f" — {status.url}"
                self._notify(message)
                self._speak(message)
                items.append(status)
            self._cache[key] = status
        return items

    def _save_cfg(self, cfg: dict[str, Any]) -> None:
        if isinstance(self.settings, dict):
            self.settings["streamer_alerts"] = cfg
            return
        if hasattr(self.settings, "set"):
            self.settings.set("streamer_alerts", cfg)

    def _credential(self, key: str) -> str | None:
        try:
            from aura.secrets import SecretStore
            store = SecretStore()
            ring = getattr(store, "_keyring", lambda: None)()
            if ring is None:
                return None
            value = (ring.get_password("AURA Desktop", key) or "").strip()
            return value or None
        except Exception:
            return None

    def _check_twitch(self, username: str) -> StreamerStatus:
        client_id = self._credential("twitch:client_id")
        token = self._credential("twitch:access_token")
        if not client_id or not token:
            return StreamerStatus("twitch", username, False, status="not_configured",
                                  note="Falta client_id o access_token en Credential Manager.")
        try:
            response = self._request(
                "https://api.twitch.tv/helix/streams",
                params={"user_login": username},
                headers={
                    "Client-ID": client_id,
                    "Authorization": f"Bearer {token}",
                },
                timeout=15,
            )
            payload = response.json() if hasattr(response, "json") else {}
            items = payload.get("data") or []
            if not items:
                return StreamerStatus("twitch", username, False, status="offline")
            stream = items[0]
            return StreamerStatus(
                "twitch",
                username,
                True,
                title=str(stream.get("title") or ""),
                url=f"https://www.twitch.tv/{username}",
                status="live",
            )
        except Exception as exc:  # pragma: no cover - network dependent
            return StreamerStatus("twitch", username, False, status="error", note=str(exc))

    def _check_kick(self, username: str) -> StreamerStatus:
        token = self._credential("kick:access_token")
        client_id = self._credential("kick:client_id")
        if not client_id or not token:
            return StreamerStatus("kick", username, False, status="not_configured",
                                  note="Falta client_id o access_token en Credential Manager.")
        try:
            response = self._request(
                "https://api.kick.com/public/v1/users",
                params={"username": username},
                headers={
                    "Accept": "application/json",
                    "Authorization": f"Bearer {token}",
                    "X-Kick-Client-Id": client_id,
                },
                timeout=15,
            )
            payload = response.json() if hasattr(response, "json") else {}
            data = payload.get("data") or {}
            if not data:
                return StreamerStatus("kick", username, False, status="offline")
            if isinstance(data, list):
                user = data[0] if data else {}
            else:
                user = data
            live = bool(user.get("is_live") or user.get("livestream") or user.get("streaming"))
            title = str((user.get("livestream") or {}).get("title") or user.get("title") or "")
            return StreamerStatus(
                "kick",
                username,
                live,
                title=title,
                url=f"https://kick.com/{username}",
                status="live" if live else "offline",
            )
        except Exception as exc:  # pragma: no cover - network dependent
            return StreamerStatus("kick", username, False, status="error", note=str(exc))

    def _check_youtube(self, username_or_channel: str) -> StreamerStatus:
        token = self._credential("integration:youtube")
        if not token:
            return StreamerStatus("youtube", username_or_channel, False, status="not_configured",
                                  note="Se necesita un token OAuth de YouTube en Credential Manager.")
        try:
            response = self._request(
                "https://www.googleapis.com/youtube/v3/search",
                params={
                    "part": "snippet",
                    "channelId": username_or_channel,
                    "eventType": "live",
                    "type": "video",
                    "maxResults": 1,
                },
                headers={"Authorization": f"Bearer {token}"},
                timeout=15,
            )
            payload = response.json() if hasattr(response, "json") else {}
            items = payload.get("items") or []
            if not items:
                return StreamerStatus("youtube", username_or_channel, False, status="offline")
            item = items[0]
            title = item.get("snippet", {}).get("title") or ""
            return StreamerStatus(
                "youtube",
                username_or_channel,
                True,
                title=title,
                url=f"https://www.youtube.com/watch?v={item.get('id', {}).get('videoId', '')}",
                status="live",
            )
        except Exception as exc:  # pragma: no cover - network dependent
            return StreamerStatus("youtube", username_or_channel, False, status="error", note=str(exc))
