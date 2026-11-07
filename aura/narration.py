"""Turn progress events into short, honest, natural spoken narration.

Rules baked into this module (Part A of the feature request):
    - Narrate milestones, not every step. Start line only when the job is
      expected to take more than ~3 s; mid-task lines are throttled (min gap,
      max per task); a concise final line is always produced for narrated jobs.
    - No LLM call. Lines come from rotating Spanish templates with variables.
    - Honesty: success wording ("ya quedó", "listo") requires a *verified*
      event. Unverified finishes say they could not be confirmed; failures say
      what failed. Narration never runs ahead of the event stream.
    - Never delays execution: subscribers must be cheap; speaking is enqueued
      by the app. Narration is dropped on barge-in / "Aura, para".
    - "Sigo en eso" uses one one-shot timer per task (no polling). It fires at
      most once per task and only when the task has been quiet for the
      configured window.

The narrator keeps a tiny per-task state and a bounded phrase-rotation memory.
"""

from __future__ import annotations

import json
import logging
import random
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from aura import events as events_mod
from aura import sanitize

log = logging.getLogger("aura.narration")

VERBOSITIES = ("silent", "minimal", "normal", "chatty")
_VERBOSITY_ORDER = {name: index for index, name in enumerate(VERBOSITIES)}

START_TEMPLATES = (
    "Dame un segundo, {what}…",
    "Voy con eso: {what}.",
    "Ya arranco: {what}.",
    "Dale, me pongo con {what}.",
    "Un momento, estoy con {what}.",
)

RESEARCH_START_TEMPLATES = (
    "Dame un segundo, estoy investigando {what}…",
    "Ya estoy buscando sobre {what}, dame un momento…",
    "Voy a revisar {what} ahora mismo…",
)

GENERIC_START_TEMPLATES = (
    "Dame un segundo, ya me pongo…",
    "Un momento, ya lo hago…",
    "Dale, voy con eso…",
)

# Words that promise a completed action. A mid-task event may only use them
# when it is verified; otherwise the narrator drops the line instead of
# repeating a claim the skill has not proved.
_SUCCESS_CLAIM = re.compile(
    r"(?i)\b(?:listo|lista|ya\s+(?:quedó|quedo|está|esta|guardé|guarde|"
    r"creé|cree|envié|envie|terminé|termine)|guardad[oa]|creado|enviado|"
    r"completad[oa]|hecho|hecha|terminad[oa]|done|saved|sent|created|"
    r"completed)\b"
)

MILESTONE_TEMPLATES = (
    "{detail}",
    "Avanzando: {detail}.",
    "Voy por ahí: {detail}.",
)

FINDING_TEMPLATES = (
    "Encontré algo interesante: {detail}",
    "Mira lo que salió: {detail}",
    "Ya tengo algo: {detail}",
)

WAITING_TEMPLATES = (
    "Estoy esperando: {detail}",
    "Me hace falta tu mano: {detail}",
    "Sigo pendiente de {detail}",
)

STEP_DONE_TEMPLATES = (
    "Listo {detail}.",
    "Ese paso ya quedó: {detail}.",
    "Hecho: {detail}.",
)

TASK_DONE_TEMPLATES = (
    "Listo, ya quedó.",
    "Ya terminé con eso.",
    "Quedó resuelto.",
    "Ya está.",
    "Ahí lo tienes.",
)

TASK_DONE_DETAIL_TEMPLATES = (
    "Listo: {detail}.",
    "Ya quedó: {detail}.",
    "Terminado: {detail}.",
    "Hecho: {detail}.",
)

UNVERIFIED_DONE_TEMPLATES = (
    "Terminé, pero no pude confirmarlo del todo.",
    "Ya lo intenté; no logré comprobarlo, así que no te lo doy por hecho.",
    "Eso quedó planteado, aunque sin confirmación de que se aplicó.",
)

TASK_FAILED_TEMPLATES = (
    "No me salió. {detail}",
    "Se me trabó: {detail}",
    "No lo pude terminar. {detail}",
)

STEP_FAILED_TEMPLATES = (
    "Se me cayó un paso: {detail}",
    "Frené: {detail}",
    "Tuve un problema con eso: {detail}",
)

STALE_TEMPLATES = (
    "Sigo en eso, dame un poco más de tiempo.",
    "Todavía voy con eso; no se me olvidó.",
    "Sigo trabajando en eso, ya te digo.",
)

STATUS_TEMPLATES = (
    "Llevo {elapsed} con {what}; ya hice {steps}.",
    "Voy por {what}, {elapsed} en esto y {steps}.",
    "Estoy en {what}; llevamos {elapsed} y ya van {steps}.",
)

TRIVIAL_SECONDS = 2.5


@dataclass
class _TaskState:
    task_id: str
    skill: str = ""
    opened_at: float = 0.0
    expected_seconds: float = 0.0
    last_event_at: float = 0.0
    detail: str = ""
    mid_lines: int = 0
    steps: int = 0
    last_line_at: float = 0.0
    stale_sent: int = 0
    stale_timer: Any = None
    stale_seq: int = 0
    timer_kind: str = ""
    finished: bool = False
    verified: bool = False
    suppressed: bool = False
    narrated: bool = False
    untrusted: bool = False


class PhraseBank:
    """Rotate template variants without repeating the previous spoken line."""

    def __init__(self, choose: Callable[[list[str]], str] = random.choice):
        self._choose = choose
        self._lock = threading.Lock()
        self._last: str = ""

    def pick(self, pool: tuple[str, ...], **variables: Any) -> str:
        with self._lock:
            candidates = [line for line in pool
                          if _render(line, variables) != self._last]
            rendered = [_render(line, variables)
                        for line in (candidates or list(pool))]
            choice = self._choose(rendered)
            if choice == self._last and len(rendered) > 1:
                index = (rendered.index(choice) + 1) % len(rendered)
                choice = rendered[index]
            self._last = choice
            return choice


def _render(template: str, variables: dict[str, Any]) -> str:
    try:
        return template.format(**variables)
    except (KeyError, IndexError, ValueError):     # pragma: no cover
        return template


@dataclass
class NarrationPolicy:
    verbosity: str = "normal"
    min_gap_seconds: float = 7.0
    max_midtask_lines: int = 4
    start_expected_seconds: float = 3.0
    stale_after_seconds: float = 55.0
    stale_max: int = 1
    speak_trivial_finals: bool = False
    follow_smoke: bool = True

    @classmethod
    def from_settings(cls, settings: Any) -> "NarrationPolicy":
        raw = (settings.get("narration") or {}) if settings is not None else {}
        verbosity = str(raw.get("verbosity") or "normal").strip().lower()
        if verbosity not in VERBOSITIES:
            verbosity = "normal"
        policy = cls(verbosity=verbosity)
        for attribute, default in (
            ("min_gap_seconds", 7.0),
            ("start_expected_seconds", 3.0),
            ("stale_after_seconds", 55.0),
        ):
            try:
                value = float(raw.get(attribute, default))
            except (TypeError, ValueError):
                value = default
            if not (value >= 0):
                value = default
            setattr(policy, attribute, value)
        policy.min_gap_seconds = max(3.0, min(60.0, policy.min_gap_seconds))
        try:
            policy.max_midtask_lines = max(
                1, min(12, int(raw.get("max_midtask_lines", 4))))
        except (TypeError, ValueError):
            policy.max_midtask_lines = 4
        try:
            policy.stale_max = max(0, min(3, int(raw.get("stale_max", 1))))
        except (TypeError, ValueError):
            policy.stale_max = 1
        policy.speak_trivial_finals = bool(
            raw.get("speak_trivial_finals", False))
        return policy


class Narrator:
    """Event subscriber that speaks milestones and writes the activity feed."""

    def __init__(
        self,
        settings: Any,
        *,
        speak: Callable[[str, str], str | None] | None = None,
        on_status: Callable[[str], None] | None = None,
        on_activity: Callable[[dict[str, Any]], None] | None = None,
        audit: Callable[[str, str], None] | None = None,
        clock: Callable[[], float] = time.time,
        monotonic: Callable[[], float] = time.monotonic,
        choose: Callable[[list[str]], str] = random.choice,
        timer_factory: Callable[[float, Callable[[], None]], Any] | None = None,
    ) -> None:
        self.settings = settings
        self._speak = speak or (lambda text, priority: None)
        self._on_status = on_status or (lambda line: None)
        self._on_activity = on_activity or (lambda item: None)
        self._audit = audit or (lambda event, detail: None)
        self._clock = clock
        self._monotonic = monotonic
        self._choose = choose
        self._timer_factory = timer_factory or _default_timer
        self.bank = PhraseBank(choose)
        self._lock = threading.RLock()
        self._tasks: dict[str, _TaskState] = {}
        self._active_task: str | None = None
        self._status_line = ""
        self._suppressed_tasks: set[str] = set()
        self._bus: events_mod.EventBus | None = None
        self._token: int | None = None
        self._closed = False

    # -- wiring ------------------------------------------------------------
    def bind(self, bus: events_mod.EventBus) -> None:
        self.unbind()
        self._bus = bus
        self._token = bus.subscribe(self.on_event)

    def unbind(self) -> None:
        bus, token = self._bus, self._token
        self._bus, self._token = None, None
        if bus is not None and token is not None:
            bus.unsubscribe(token)
        with self._lock:
            for state in self._tasks.values():
                self._cancel_stale(state)
            self._tasks.clear()
            self._active_task = None
            self._suppressed_tasks.clear()

    def close(self) -> None:
        self._closed = True
        self.unbind()

    # -- public state ------------------------------------------------------
    @property
    def verbosity(self) -> str:
        return NarrationPolicy.from_settings(self.settings).verbosity

    def is_silent(self) -> bool:
        return self.verbosity == "silent"

    def status_line(self) -> str:
        with self._lock:
            return self._status_line

    def active_task_ids(self) -> list[str]:
        with self._lock:
            return [task_id for task_id, state in self._tasks.items()
                    if not state.finished]

    def status_summary(self, now: float | None = None) -> str:
        """Short spoken status for "Aura, ¿cómo vas?" (no LLM)."""
        with self._lock:
            state = self._current_state()
            if state is None:
                return "Ahora mismo no tengo ningún trabajo corriendo."
            now = self._monotonic() if now is None else now
            elapsed = max(0.0, now - state.opened_at)
            steps = max(1, state.steps)
            what = self._speakable_detail(state, state.detail) or "eso"
            return self.bank.pick(
                STATUS_TEMPLATES, elapsed=_elapsed_text(elapsed),
                what=_short(what, 60), steps=_steps_text(steps))

    # -- event handling ----------------------------------------------------
    def on_event(self, event: events_mod.WorkEvent) -> None:
        if self._closed:
            return
        try:
            self._handle(event)
        except Exception:                   # narration must never break work
            log.warning("narrator event handling failed", exc_info=True)

    def _handle(self, event: events_mod.WorkEvent) -> None:
        now = self._monotonic()
        policy = NarrationPolicy.from_settings(self.settings)
        self._publish_activity(event)
        if event.kind == events_mod.TASK_STARTED:
            self._start(event, now)
            return
        with self._lock:
            state = self._tasks.get(event.task_id)
            if state is None and event.task_id in self._suppressed_tasks:
                # Emergency stop cleared the task: its late finish must not
                # speak. A fresh TASK_STARTED for the same id reactivates it.
                if event.kind == events_mod.TASK_STARTED:
                    self._suppressed_tasks.discard(event.task_id)
                else:
                    return
            if state is None:                 # event without a start: adopt it
                state = self._start(event, now)
            if state.finished or state.suppressed:
                # Skills can emit a late progress line after a timeout or a
                # terminal event; never narrate work that already ended.
                return
            state.last_event_at = now
            # A step label must not replace the task's overall description;
            # "cómo vas" should still name the job, not just the last step.
            if event.detail and event.kind != events_mod.STEP_DONE:
                state.detail = event.detail
            if event.untrusted:
                state.untrusted = True
            if event.kind == events_mod.STEP_DONE:
                state.steps += 1
            if event.kind == events_mod.TASK_DONE:
                state.steps += 1
                state.verified = bool(event.verified)
                self._finish(event, state, policy, now)
                return
            if event.kind == events_mod.TASK_FAILED:
                state.verified = False
                self._fail_final(event, state, policy, now)
                return
            if event.kind in (events_mod.STEP_FAILED, events_mod.WAITING):
                self._speak_mid(event, state, policy, now, urgent=(
                    event.kind == events_mod.STEP_FAILED))
            elif event.kind == events_mod.FINDING:
                if _VERBOSITY_ORDER[policy.verbosity] >= _VERBOSITY_ORDER["normal"]:
                    self._speak_mid(event, state, policy, now)
            elif event.kind == events_mod.MILESTONE:
                if _VERBOSITY_ORDER[policy.verbosity] >= _VERBOSITY_ORDER["normal"]:
                    self._speak_mid(event, state, policy, now)
            elif event.kind == events_mod.STEP_DONE:
                if policy.verbosity == "chatty":
                    self._speak_mid(event, state, policy, now)
            self._arm_stale(state, policy)
            self._set_status(self._status_for(state, now))

    def _start(self, event: events_mod.WorkEvent,
               now: float) -> _TaskState:
        with self._lock:
            previous = self._tasks.get(event.task_id)
            if previous is not None:
                self._cancel_stale(previous)
            state = _TaskState(
                task_id=event.task_id, skill=event.skill, opened_at=now,
                expected_seconds=max(0.0, event.expected_seconds),
                last_event_at=now, detail=event.detail,
                untrusted=bool(event.untrusted),
            )
            self._tasks[event.task_id] = state
            self._active_task = event.task_id
            if len(self._tasks) > 24:        # bounded bookkeeping
                oldest = min(self._tasks, key=lambda key: self._tasks[key].opened_at)
                if oldest != self._active_task:
                    self._cancel_stale(self._tasks.pop(oldest))
        policy = NarrationPolicy.from_settings(self.settings)
        if (policy.verbosity != "silent"
                and state.expected_seconds >= policy.start_expected_seconds
                and self._speech_allowed()):
            delivery = self._speak_line(
                self._start_line(state.skill, event.detail), "low")
            state.last_line_at = now
            state.narrated = delivery in ("spoken", "tray", "logged")
            self._audit("narration", json.dumps({
                "task": event.task_id, "skill": event.skill,
                "phase": "start", "verified": False,
                "delivery": delivery,
            }, ensure_ascii=False))
        self._arm_stale(state, policy)
        self._set_status(self._status_for(state, now))
        return state

    def _finish(self, event: events_mod.WorkEvent, state: _TaskState,
                policy: NarrationPolicy, now: float) -> None:
        state.finished = True
        self._cancel_stale(state)
        elapsed = max(0.0, now - state.opened_at)
        trivial = (state.expected_seconds < 1.0
                   and elapsed < TRIVIAL_SECONDS
                   and state.mid_lines == 0)
        if state.suppressed:
            self._audit("narration", json.dumps({
                "task": event.task_id, "phase": "final",
                "delivery": "dropped", "reason": "barge_in",
            }, ensure_ascii=False))
        elif not self._speech_allowed():
            self._audit("narration", json.dumps({
                "task": event.task_id, "phase": "final",
                "delivery": "muted",
            }, ensure_ascii=False))
        elif policy.verbosity == "silent":
            pass
        elif event.facts.get("spoken"):
            # The skill's own answer already went out by voice (research
            # streaming, for example). Don't repeat the same result twice.
            self._audit("narration", json.dumps({
                "task": event.task_id, "phase": "final",
                "delivery": "already_spoken",
            }, ensure_ascii=False))
        elif trivial and not policy.speak_trivial_finals:
            # Instant commands already answer themselves in chat; narrating
            # them would just echo. No fake "narrated" claim in the audit.
            pass
        else:
            line = self._final_line(event, state, policy)
            delivery = self._speak_line(line, "normal")
            state.narrated = delivery in ("spoken", "tray", "logged")
            self._audit("narration", json.dumps({
                "task": event.task_id, "skill": state.skill,
                "phase": "final", "verified": bool(event.verified),
                "elapsed_s": round(elapsed, 1), "delivery": delivery,
            }, ensure_ascii=False))
        self._set_status("")
        # Keep the state for the feed summary but stop stale timers.
        if len(self._tasks) > 24:
            for key in sorted(self._tasks, key=lambda k: self._tasks[k].opened_at):
                if not self._tasks[key].finished:
                    continue
                self._tasks.pop(key, None)
                break

    def _fail_final(self, event: events_mod.WorkEvent, state: _TaskState,
                    policy: NarrationPolicy, now: float) -> None:
        state.finished = True
        self._cancel_stale(state)
        if state.suppressed:
            self._audit("narration", json.dumps({
                "task": event.task_id, "phase": "failed",
                "delivery": "dropped", "reason": "barge_in",
            }, ensure_ascii=False))
            self._set_status("")
            return
        if not self._speech_allowed():
            self._audit("narration", json.dumps({
                "task": event.task_id, "phase": "failed",
                "delivery": "muted",
            }, ensure_ascii=False))
            self._set_status("")
            return
        if policy.verbosity == "silent":
            self._set_status("")
            return
        detail = self._speakable_detail(state, event.detail) \
            or "no terminó bien"
        delivery = self._speak_line(
            self.bank.pick(TASK_FAILED_TEMPLATES, detail=_short(detail, 90)),
            "normal")
        state.narrated = delivery in ("spoken", "tray", "logged")
        self._set_status("")
        self._audit("narration", json.dumps({
            "task": event.task_id, "skill": state.skill,
            "phase": "failed", "verified": False, "delivery": delivery,
        }, ensure_ascii=False))

    def _speak_mid(self, event: events_mod.WorkEvent, state: _TaskState,
                   policy: NarrationPolicy, now: float,
                   *, urgent: bool = False) -> None:
        if policy.verbosity == "silent" or state.suppressed:
            return
        # minimal = start of long jobs + final result only. The one exception
        # is a failed step: the user needs to know work stopped.
        if policy.verbosity == "minimal" and event.kind != events_mod.STEP_FAILED:
            return
        if not self._speech_allowed():
            return
        if not urgent:
            if state.mid_lines >= policy.max_midtask_lines:
                return
            if now - state.last_line_at < policy.min_gap_seconds:
                return
        detail = self._speakable_detail(state, event.detail)
        if not detail:
            return
        if not event.verified and _SUCCESS_CLAIM.search(detail):
            # The skill cannot prove it finished, so don't repeat its success
            # wording. The failure/terminal event (if any) still narrates.
            self._audit("narration", json.dumps({
                "task": event.task_id, "phase": event.kind,
                "delivery": "dropped", "reason": "unverified_claim",
            }, ensure_ascii=False))
            return
        pool = {
            events_mod.MILESTONE: MILESTONE_TEMPLATES,
            events_mod.FINDING: FINDING_TEMPLATES,
            events_mod.WAITING: WAITING_TEMPLATES,
            events_mod.STEP_DONE: STEP_DONE_TEMPLATES,
            events_mod.STEP_FAILED: STEP_FAILED_TEMPLATES,
        }.get(event.kind)
        if pool is None:
            return
        line = self.bank.pick(pool, detail=_short(detail, 90))
        delivery = self._speak_line(line, "low")
        state.mid_lines += 1
        state.last_line_at = now
        state.narrated = delivery in ("spoken", "tray", "logged")
        self._audit("narration", json.dumps({
            "task": event.task_id, "skill": state.skill,
            "phase": event.kind, "verified": bool(event.verified),
            "delivery": delivery,
        }, ensure_ascii=False))

    # -- phrasing ----------------------------------------------------------
    def _start_line(self, skill: str, detail: str) -> str:
        what = _short(self._speakable_detail(None, detail), 70)
        if skill in ("research", "research_web") or (
                what and "investig" in what.lower()):
            topic = re.sub(
                r"^(?:investigando|buscando|investigar|revisando)"
                r"(?:\s+sobre)?\s+",
                "", what, flags=re.IGNORECASE).strip()
            if topic:
                return self.bank.pick(
                    RESEARCH_START_TEMPLATES, what=_short(topic, 60))
            return self.bank.pick(GENERIC_START_TEMPLATES)
        if not what:
            return self.bank.pick(GENERIC_START_TEMPLATES)
        return self.bank.pick(START_TEMPLATES, what=what)

    def _final_line(self, event: events_mod.WorkEvent, state: _TaskState,
                    policy: NarrationPolicy) -> str:
        detail = self._speakable_detail(state, event.detail or state.detail)
        if not event.verified:
            return self.bank.pick(UNVERIFIED_DONE_TEMPLATES)
        if detail and policy.verbosity in ("normal", "chatty"):
            return self.bank.pick(TASK_DONE_DETAIL_TEMPLATES,
                                  detail=_short(detail, 80))
        return self.bank.pick(TASK_DONE_TEMPLATES)

    def _speakable_detail(self, state: _TaskState | None,
                          detail: str) -> str:
        """Details may embed titles/subjects: always treat them as data."""
        value = (detail or "").strip()
        if not value:
            return ""
        return _short(sanitize.clean_external_text(value, 110), 110)

    def _status_for(self, state: _TaskState, now: float) -> str:
        detail = _short(self._speakable_detail(state, state.detail), 60)
        elapsed = _elapsed_text(max(0.0, now - state.opened_at))
        if detail:
            return f"⏳ {detail} · {elapsed}"
        return f"⏳ trabajando · {elapsed}"

    # -- stale ("sigo en eso") ---------------------------------------------
    def _arm_stale(self, state: _TaskState,
                   policy: NarrationPolicy) -> None:
        if (policy.verbosity == "silent" or not self._speech_allowed()):
            return
        if (state.stale_sent >= policy.stale_max
                and (state.narrated
                     or state.expected_seconds
                     >= policy.start_expected_seconds)):
            return
        if state.finished or state.suppressed:
            return
        if state.stale_timer is not None:
            # One timer per task: events update last_event_at, and a timer that
            # fires while the task is still busy re-arms itself. Avoids a new
            # timer thread for every milestone.
            return
        if (not state.narrated
                and state.expected_seconds < policy.start_expected_seconds):
            elapsed = max(0.0, self._monotonic() - state.opened_at)
            delay = max(0.1, policy.start_expected_seconds - elapsed)
            state.timer_kind = "start"
        else:
            delay = max(5.0, policy.stale_after_seconds)
            state.timer_kind = "stale"
        state.stale_seq += 1
        seq = state.stale_seq
        task_id = state.task_id

        def fire() -> None:
            self._stale_fired(task_id, seq)

        state.stale_timer = self._timer_factory(delay, fire)

    def _cancel_stale(self, state: _TaskState) -> None:
        timer = state.stale_timer
        state.stale_timer = None
        state.timer_kind = ""
        if timer is not None:
            try:
                timer.cancel()
            except Exception:                # pragma: no cover
                pass

    def _stale_fired(self, task_id: str, seq: int) -> None:
        rearm = False
        start_line = False
        with self._lock:
            state = self._tasks.get(task_id)
            if (state is None or state.finished or state.suppressed
                    or state.stale_seq != seq):
                return
            state.stale_timer = None
            timer_kind = state.timer_kind
            state.timer_kind = ""
            policy = NarrationPolicy.from_settings(self.settings)
            if not self._speech_allowed():
                return
            if timer_kind == "start":
                start_line = not state.narrated
                rearm = True
            elif state.stale_sent >= policy.stale_max:
                return
            elif self._monotonic() - state.last_event_at \
                    < policy.stale_after_seconds:
                rearm = True
            else:
                state.stale_sent += 1
                state.narrated = True
                self._set_status(self._status_for(state, self._monotonic()))
        if start_line and policy.verbosity != "silent":
            delivery = self._speak_line(
                self._start_line(state.skill, state.detail), "low")
            state.last_line_at = self._monotonic()
            state.narrated = delivery in ("spoken", "tray", "logged")
            self._audit("narration", json.dumps({
                "task": task_id, "skill": state.skill,
                "phase": "start", "verified": False,
                "delivery": delivery, "after_seconds": round(
                    max(0.0, self._monotonic() - state.opened_at), 1),
            }, ensure_ascii=False))
        if rearm:
            self._arm_stale(state, policy)
            return
        if policy.verbosity != "silent":
            delivery = self._speak_line(
                self.bank.pick(STALE_TEMPLATES), "low")
            state.narrated = delivery in ("spoken", "tray", "logged")
            self._audit("narration", json.dumps({
                "task": task_id, "phase": "stale", "delivery": delivery,
            }, ensure_ascii=False))

    # -- barge-in / stop ---------------------------------------------------
    def barge_in(self) -> None:
        """User spoke/typed a new command: drop low-priority narration."""
        dropped: list[str] = []
        with self._lock:
            for state in self._tasks.values():
                if state.finished or state.suppressed:
                    continue
                state.suppressed = True
                dropped.append(state.task_id)
                self._cancel_stale(state)
        if not dropped:
            return
        self._set_status("")
        for task_id in dropped:
            self._audit("narration", json.dumps({
                "task": task_id, "phase": "dropped", "reason": "barge_in",
            }, ensure_ascii=False))

    def stop(self) -> None:
        """Emergency stop: silence narration state (app stops TTS too)."""
        with self._lock:
            for state in self._tasks.values():
                state.suppressed = True
                self._suppressed_tasks.add(state.task_id)
                self._cancel_stale(state)
            self._tasks.clear()
            self._active_task = None
            if len(self._suppressed_tasks) > 64:
                self._suppressed_tasks = set(
                    list(self._suppressed_tasks)[-64:])
        self._set_status("")

    # -- output helpers ----------------------------------------------------
    def _speech_allowed(self) -> bool:
        return not bool(self.settings.get("voice_muted_user"))

    def _speak_line(self, text: str, priority: str) -> str:
        line = _short((text or "").strip(), 180)
        if not line or self._closed:
            return "suppressed"
        if not self._speech_allowed():
            return "muted"
        try:
            result = self._speak(line, priority)
            if result in ("spoken", "tray", "logged", "muted",
                          "suppressed", "failed"):
                return result
            return "spoken"
        except Exception:                    # pragma: no cover - safety net
            log.warning("narration speech callback failed", exc_info=True)
            return "failed"

    def _set_status(self, line: str) -> None:
        self._status_line = line
        try:
            self._on_status(line)
        except Exception:                    # pragma: no cover
            log.debug("narration status callback failed", exc_info=True)

    def _publish_activity(self, event: events_mod.WorkEvent) -> None:
        text = sanitize.clean_external_text(event.detail, 120) \
            if event.untrusted else _short((event.detail or "").strip(), 120)
        item = {
            "kind": event.kind,
            "task": event.task_id,
            "skill": event.skill,
            "text": text,
            "verified": bool(event.verified),
            "ok": event.ok,
            "at": event.at,
        }
        try:
            self._on_activity(item)
        except Exception:                    # pragma: no cover
            log.debug("activity callback failed", exc_info=True)

    def _current_state(self) -> _TaskState | None:
        active = self._active_task
        state = self._tasks.get(active) if active else None
        if state is not None and not state.finished:
            return state
        running = [item for item in self._tasks.values()
                   if not item.finished and not item.suppressed]
        if not running:
            return None
        return max(running, key=lambda item: item.opened_at)


def _default_timer(delay: float, callback: Callable[[], None]) -> Any:
    timer = threading.Timer(max(0.1, delay), callback)
    timer.daemon = True
    timer.start()
    return timer


def _short(text: str, limit: int) -> str:
    value = " ".join((text or "").split())
    if len(value) <= limit:
        return value
    return value[:max(0, limit - 1)].rstrip(" ,.;:") + "…"


def _elapsed_text(seconds: float) -> str:
    seconds = int(max(0.0, seconds))
    if seconds < 60:
        return f"{seconds} segundos"
    minutes = seconds // 60
    if minutes < 60:
        return f"{minutes} minuto" if minutes == 1 else f"{minutes} minutos"
    hours = minutes // 60
    return f"{hours} hora" if hours == 1 else f"{hours} horas"


def _steps_text(steps: int) -> str:
    return "un paso" if steps == 1 else f"{steps} pasos"
