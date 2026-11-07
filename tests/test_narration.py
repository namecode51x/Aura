import copy
import json
import unittest

from aura import config
from aura import events
from aura.narration import (
    GENERIC_START_TEMPLATES,
    Narrator,
    PhraseBank,
    TASK_DONE_DETAIL_TEMPLATES,
    TASK_DONE_TEMPLATES,
    TASK_FAILED_TEMPLATES,
    UNVERIFIED_DONE_TEMPLATES,
)


class FakeSettings:
    def __init__(self, overrides=None):
        self.data = copy.deepcopy(config.DEFAULT_SETTINGS)
        for key, value in (overrides or {}).items():
            if isinstance(value, dict) and isinstance(self.data.get(key), dict):
                self.data[key].update(value)
            else:
                self.data[key] = value

    def get(self, key, default=None):
        return self.data.get(key, default)


class FakeClock:
    def __init__(self, value=1000.0):
        self.value = float(value)

    def __call__(self):
        return self.value

    def advance(self, seconds):
        self.value += seconds


class FakeTimer:
    def __init__(self, delay, callback):
        self.delay = delay
        self.callback = callback
        self.cancelled = False

    def cancel(self):
        self.cancelled = True

    def fire(self):
        if not self.cancelled:
            self.callback()


class Timers:
    def __init__(self):
        self.items = []

    def __call__(self, delay, callback):
        timer = FakeTimer(delay, callback)
        self.items.append(timer)
        return timer


def make_narrator(overrides=None):
    clock = FakeClock()
    timers = Timers()
    spoken = []
    activity = []
    statuses = []
    settings = FakeSettings(overrides)
    narrator = Narrator(
        settings,
        speak=lambda text, priority: spoken.append(text),
        on_status=statuses.append,
        on_activity=activity.append,
        clock=clock,
        monotonic=clock,
        choose=lambda options: options[0],
        timer_factory=timers,
    )
    bus = events.EventBus()
    narrator.bind(bus)
    return narrator, bus, spoken, activity, statuses, clock, timers


def start(bus, task="t1", expected=10.0, detail="investigando Vyncs"):
    bus.emit_kind(events.TASK_STARTED, task, skill="research",
                  detail=detail, expected_seconds=expected)


class PhraseBankTests(unittest.TestCase):
    def test_never_repeats_the_same_phrase_twice_in_a_row(self):
        bank = PhraseBank(choose=lambda options: options[0])
        first = bank.pick(("A", "B", "C"))
        second = bank.pick(("A", "B", "C"))
        third = bank.pick(("A", "B", "C"))
        self.assertNotEqual(first, second)
        self.assertNotEqual(second, third)

    def test_rotates_across_tasks(self):
        narrator, bus, spoken, *_ = make_narrator()
        start(bus, "t1", detail="")
        bus.emit_kind(events.TASK_DONE, "t1", verified=True)
        start(bus, "t2", detail="")
        bus.emit_kind(events.TASK_DONE, "t2", verified=True)
        for index in range(1, len(spoken)):
            self.assertNotEqual(spoken[index - 1], spoken[index])


class VerbosityTests(unittest.TestCase):
    def test_silent_speaks_nothing_but_still_feeds_activity(self):
        narrator, bus, spoken, activity, *_ = make_narrator(
            {"narration": {"verbosity": "silent"}})
        start(bus)
        bus.emit_kind(events.MILESTONE, "t1", detail="leyendo")
        bus.emit_kind(events.TASK_FAILED, "t1", detail="se cayó")
        self.assertEqual(spoken, [])
        self.assertTrue(activity)

    def test_minimal_only_start_and_final(self):
        narrator, bus, spoken, *_ = make_narrator(
            {"narration": {"verbosity": "minimal"}})
        start(bus)
        self.assertEqual(len(spoken), 1)
        bus.emit_kind(events.MILESTONE, "t1", detail="leyendo")
        bus.emit_kind(events.FINDING, "t1", detail="dos notas")
        self.assertEqual(len(spoken), 1)
        bus.emit_kind(events.TASK_DONE, "t1", verified=True)
        self.assertEqual(len(spoken), 2)

    def test_minimal_speaks_a_failed_step(self):
        narrator, bus, spoken, *_ = make_narrator(
            {"narration": {"verbosity": "minimal"}})
        start(bus)
        bus.emit_kind(events.STEP_FAILED, "t1", detail="sin permiso")
        self.assertEqual(len(spoken), 2)
        self.assertIn("Se me cayó un paso", spoken[-1])

    def test_muted_voice_keeps_the_feed_but_says_nothing(self):
        narrator, bus, spoken, activity, *_ = make_narrator(
            {"voice_muted_user": True})
        start(bus)
        bus.emit_kind(events.TASK_DONE, "t1", verified=True)
        self.assertEqual(spoken, [])
        self.assertTrue(activity)

    def test_normal_speaks_milestones_and_findings(self):
        narrator, bus, spoken, *rest = make_narrator()
        clock = rest[2]
        start(bus, expected=10)
        clock.advance(8)
        bus.emit_kind(events.MILESTONE, "t1", detail="leyendo tu Notion")
        clock.advance(8)
        bus.emit_kind(events.FINDING, "t1", detail="dos notas nuevas")
        self.assertEqual(len(spoken), 3)
        self.assertIn("dos notas nuevas", spoken[2])

    def test_chatty_adds_completed_steps(self):
        narrator, bus, spoken, *rest = make_narrator(
            {"narration": {"verbosity": "chatty"}})
        clock = rest[2]
        start(bus, expected=10)
        clock.advance(8)
        bus.emit_kind(events.STEP_DONE, "t1", detail="buscar")
        self.assertEqual(len(spoken), 2)
        self.assertIn("buscar", spoken[1])

    def test_instant_command_gets_no_narration(self):
        narrator, bus, spoken, *_ = make_narrator()
        start(bus, expected=0.0, detail="abrir Brave")
        bus.emit_kind(events.TASK_DONE, "t1", verified=True)
        self.assertEqual(spoken, [])


class ThrottleTests(unittest.TestCase):
    def test_minimum_gap_between_midtask_lines(self):
        narrator, bus, spoken, *rest = make_narrator()
        clock = rest[2]
        start(bus, expected=10)
        bus.emit_kind(events.MILESTONE, "t1", detail="uno")
        self.assertEqual(len(spoken), 1)          # throttled right after start
        clock.advance(8)
        bus.emit_kind(events.MILESTONE, "t1", detail="dos")
        self.assertEqual(len(spoken), 2)
        bus.emit_kind(events.MILESTONE, "t1", detail="tres")
        self.assertEqual(len(spoken), 2)

    def test_max_midtask_lines(self):
        narrator, bus, spoken, *rest = make_narrator()
        clock = rest[2]
        start(bus, expected=10)
        for index in range(8):
            clock.advance(10)
            bus.emit_kind(events.MILESTONE, "t1", detail=f"paso {index}")
        self.assertEqual(len(spoken), 1 + 4)

    def test_failures_bypass_the_gap(self):
        narrator, bus, spoken, *_ = make_narrator()
        start(bus, expected=10)
        bus.emit_kind(events.STEP_FAILED, "t1", detail="sin permiso")
        bus.emit_kind(events.STEP_FAILED, "t1", detail="sin red")
        self.assertEqual(len(spoken), 3)


class HonestyTests(unittest.TestCase):
    def test_verified_success_uses_success_wording(self):
        narrator, bus, spoken, *_ = make_narrator()
        start(bus, expected=10)
        bus.emit_kind(events.TASK_DONE, "t1", verified=True)
        allowed = list(TASK_DONE_TEMPLATES) + [
            template.format(detail="investigando Vyncs")
            for template in TASK_DONE_DETAIL_TEMPLATES]
        self.assertIn(spoken[-1], allowed)

    def test_unverified_finish_never_claims_success(self):
        narrator, bus, spoken, *_ = make_narrator()
        start(bus, expected=10)
        bus.emit_kind(events.TASK_DONE, "t1", verified=False,
                      detail="creo que quedó")
        self.assertIn(spoken[-1], UNVERIFIED_DONE_TEMPLATES)
        for line in TASK_DONE_TEMPLATES:
            self.assertNotEqual(spoken[-1], line)

    def test_late_progress_after_the_final_is_not_narrated(self):
        narrator, bus, spoken, *_ = make_narrator()
        start(bus, expected=10)
        bus.emit_kind(events.TASK_FAILED, "t1", detail="faltó la clave")
        before = len(spoken)
        bus.emit_kind(events.MILESTONE, "t1", detail="todavía leyendo")
        self.assertEqual(len(spoken), before)

    def test_failure_is_narrated_truthfully(self):
        narrator, bus, spoken, *_ = make_narrator()
        start(bus, expected=10)
        bus.emit_kind(events.TASK_FAILED, "t1", detail="faltó la clave")
        self.assertIn(spoken[-1], [
            template.format(detail="faltó la clave")
            for template in TASK_FAILED_TEMPLATES])
        self.assertIn("faltó la clave", spoken[-1])

    def test_empty_failure_still_has_truthful_default(self):
        narrator, bus, spoken, *_ = make_narrator()
        start(bus, expected=10)
        bus.emit_kind(events.TASK_FAILED, "t1", detail="")
        self.assertIn("no me salió", spoken[-1].lower())
        self.assertIn("no terminó bien", spoken[-1])


class HonestyGuardTests(unittest.TestCase):
    def test_unverified_success_claim_is_not_repeated(self):
        narrator, bus, spoken, *_ = make_narrator()
        start(bus, expected=10)
        before = len(spoken)
        bus.emit_kind(events.MILESTONE, "t1", detail="ya guardé la nota",
                      verified=False)
        self.assertEqual(len(spoken), before)

    def test_unknown_detail_does_not_claim_research(self):
        narrator, bus, spoken, *_ = make_narrator()
        bus.emit_kind(events.TASK_STARTED, "t1", skill="tasks",
                      detail="", expected_seconds=10)
        self.assertIn(spoken[-1], GENERIC_START_TEMPLATES)

    def test_emergency_stop_suppresses_a_late_final(self):
        narrator, bus, spoken, *_ = make_narrator()
        start(bus, expected=10)
        narrator.stop()
        bus.emit_kind(events.TASK_DONE, "t1", verified=True)
        self.assertEqual(len(spoken), 1)

    def test_instant_command_creates_no_stale_timer(self):
        narrator, bus, spoken, *rest = make_narrator()
        timers = rest[3]
        start(bus, expected=0.0, detail="abrir Brave")
        bus.emit_kind(events.TASK_DONE, "t1", verified=True)
        self.assertEqual(len(timers.items), 1)
        self.assertTrue(timers.items[0].cancelled)

    def test_unknown_duration_gets_a_delayed_start(self):
        narrator, bus, spoken, *rest = make_narrator()
        clock, timers = rest[2], rest[3]
        start(bus, expected=0.0)
        self.assertEqual(spoken, [])
        self.assertEqual(timers.items[-1].delay, 3.0)
        clock.advance(3)
        timers.items[-1].fire()
        self.assertEqual(len(spoken), 1)
        self.assertIn("investigando Vyncs", spoken[0])
        self.assertEqual(timers.items[-1].delay, 55.0)

    def test_delayed_start_is_not_disabled_with_stale_reminders(self):
        narrator, bus, spoken, *rest = make_narrator(
            {"narration": {"stale_max": 0}})
        clock, timers = rest[2], rest[3]
        start(bus, expected=0.0)
        clock.advance(3)
        timers.items[-1].fire()
        self.assertEqual(len(spoken), 1)
        self.assertEqual(len(timers.items), 1)

    def test_tray_delivery_is_not_audited_as_spoken(self):
        settings = FakeSettings()
        clock = FakeClock()
        audit = []
        narrator = Narrator(
            settings,
            speak=lambda text, priority: "tray",
            audit=lambda event, detail: audit.append((event, detail)),
            clock=clock,
            monotonic=clock,
            choose=lambda options: options[0],
            timer_factory=Timers(),
        )
        bus = events.EventBus()
        narrator.bind(bus)
        start(bus, expected=10)
        bus.emit_kind(events.TASK_DONE, "t1", verified=True)
        deliveries = [
            json.loads(detail)["delivery"]
            for name, detail in audit if name == "narration"
        ]
        self.assertEqual(deliveries, ["tray", "tray"])


class BargeInAndStaleTests(unittest.TestCase):
    def test_barge_in_drops_every_active_task(self):
        narrator, bus, spoken, *_ = make_narrator()
        start(bus, "t1", expected=10)
        start(bus, "t2", expected=10, detail="otra cosa")
        before = len(spoken)
        narrator.barge_in()
        bus.emit_kind(events.TASK_DONE, "t1", verified=True)
        bus.emit_kind(events.TASK_DONE, "t2", verified=True)
        self.assertEqual(len(spoken), before)

    def test_barge_in_drops_the_final_of_the_old_task(self):
        narrator, bus, spoken, *_ = make_narrator()
        start(bus, expected=10)
        self.assertEqual(len(spoken), 1)
        narrator.barge_in()
        bus.emit_kind(events.TASK_DONE, "t1", verified=True)
        self.assertEqual(len(spoken), 1)
        start(bus, "t2", expected=10, detail="otra cosa")
        self.assertEqual(len(spoken), 2)

    def test_stale_line_fires_once_after_quiet_window(self):
        narrator, bus, spoken, *rest = make_narrator(
            {"narration": {"stale_after_seconds": 5, "stale_max": 1}})
        clock, timers = rest[2], rest[3]
        start(bus, expected=10)
        self.assertTrue(timers.items)
        clock.advance(6)
        timers.items[-1].fire()
        self.assertTrue(any("Sigo en eso" in line for line in spoken))
        count = len(spoken)
        timers.items[-1].fire()
        self.assertEqual(len(spoken), count)

    def test_one_timer_per_task_is_not_recreated_per_event(self):
        narrator, bus, spoken, *rest = make_narrator()
        timers = rest[3]
        start(bus, expected=10)
        self.assertEqual(len(timers.items), 1)
        bus.emit_kind(events.MILESTONE, "t1", detail="leyendo")
        self.assertEqual(len(timers.items), 1)

    def test_stale_timer_does_not_speak_after_finish(self):
        narrator, bus, spoken, *rest = make_narrator(
            {"narration": {"stale_after_seconds": 5}})
        clock, timers = rest[2], rest[3]
        start(bus, expected=10)
        timer = timers.items[-1]
        bus.emit_kind(events.TASK_DONE, "t1", verified=True)
        clock.advance(30)
        timer.fire()
        self.assertEqual(len(spoken), 2)          # start + final only

    def test_status_summary_reports_real_elapsed_and_steps(self):
        narrator, bus, spoken, *rest = make_narrator()
        clock = rest[2]
        start(bus, expected=10, detail="investigando sobre gatos")
        bus.emit_kind(events.STEP_DONE, "t1", detail="buscar")
        clock.advance(70)
        summary = narrator.status_summary()
        self.assertIn("investigando sobre gatos", summary)
        self.assertIn("minuto", summary)

    def test_status_summary_without_work_is_honest(self):
        narrator, *_ = make_narrator()
        self.assertIn("no tengo", narrator.status_summary())


if __name__ == "__main__":
    unittest.main()
