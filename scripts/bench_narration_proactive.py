"""Measure the idle and per-message cost of narration/proactive speech.

Two modes:
    python scripts/bench_narration_proactive.py
        Microbenchmarks of imports, idle cost, scheduler and message cycles.
    python scripts/bench_narration_proactive.py --construct
        Builds the real AuraApp controller (no window/server) and prints RSS,
        CPU and thread counts. Used to compare a baseline tree with this one.

No network, no LLM, no UI, no audio device is touched.
"""

from __future__ import annotations

import argparse
import copy
import ctypes
import json
import os
import statistics
import sys
import tempfile
import threading
import time
from pathlib import Path

# Running `python scripts/...` puts scripts/ on sys.path, not the repo root.
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


def _windows_memory() -> dict:
    if os.name != "nt":
        return {}
    try:
        from ctypes import wintypes

        class PROCESS_MEMORY_COUNTERS_EX(ctypes.Structure):
            _fields_ = [
                ("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
                ("PrivateUsage", ctypes.c_size_t),
            ]

        counters = PROCESS_MEMORY_COUNTERS_EX()
        counters.cb = ctypes.sizeof(counters)
        call = ctypes.windll.psapi.GetProcessMemoryInfo
        call.argtypes = [wintypes.HANDLE,
                         ctypes.POINTER(PROCESS_MEMORY_COUNTERS_EX),
                         wintypes.DWORD]
        call.restype = wintypes.BOOL
        handle = ctypes.windll.kernel32.GetCurrentProcess()
        if not call(handle, ctypes.byref(counters), counters.cb):
            return {}
        return {
            "rss_mb": round(counters.WorkingSetSize / (1024 * 1024), 2),
            "private_mb": round(counters.PrivateUsage / (1024 * 1024), 2),
        }
    except Exception:
        return {}


def construct_report(enable_proactive: bool = False,
                     idle_seconds: float = 5.0) -> dict:
    from aura import config

    data_dir = Path(tempfile.mkdtemp(prefix="aura-bench-"))
    config.set_data_dir_for_tests(data_dir)
    sys.argv = ["aura", "--smoke", "1"]
    before = _windows_memory()
    cpu_before = time.process_time()
    threads_before = threading.active_count()
    from aura.app import AuraApp

    app = AuraApp()
    build_cpu = time.process_time() - cpu_before
    built = _windows_memory()
    if enable_proactive:
        cfg = dict(app.settings.get("proactive") or {})
        cfg["enabled"] = True
        cfg["triggers"] = dict(cfg.get("triggers") or {})
        cfg["triggers"]["return_away"] = {"enabled": True, "speak": True}
        app.settings.set("proactive", cfg)
        app.proactive.start()
    timer_started = time.process_time()
    time.sleep(max(0.1, idle_seconds))
    idle_cpu = time.process_time() - timer_started
    idle = _windows_memory()
    proactive = getattr(app, "proactive", None)
    timer = getattr(proactive, "_timer", None) if proactive is not None else None
    report = {
        "construct_cpu_s": round(build_cpu, 3),
        "idle_window_s": idle_seconds,
        "idle_cpu_window_s": round(idle_cpu, 4),
        "threads_before": threads_before,
        "threads_after": threading.active_count(),
        "rss_build_mb": built.get("rss_mb"),
        "rss_idle_mb": idle.get("rss_mb"),
        "private_build_mb": built.get("private_mb"),
        "private_idle_mb": idle.get("private_mb"),
        "proactive_enabled": bool(proactive.config().get("enabled"))
        if proactive is not None else None,
        "proactive_started": proactive.started if proactive is not None else None,
        "proactive_timer": timer is not None,
        "proactive_timer_delay": round(getattr(timer, "interval", 0.0), 1)
        if timer is not None else None,
        "narrator_verbosity": getattr(getattr(app, "narrator", None),
                                      "verbosity", None),
        "before": before,
    }
    if hasattr(app, "narrator"):
        app.narrator.close()
    if hasattr(app, "proactive"):
        app.proactive.stop(clear_queue=True)
    try:
        app.db.close()
    finally:
        from aura import singleinstance

        singleinstance.release()
    return report


class FakeSettings:
    def __init__(self):
        from aura import config

        self.data = copy.deepcopy(config.DEFAULT_SETTINGS)
        self.data["proactive"]["enabled"] = True
        self.data["proactive"]["min_gap_seconds"] = 0
        self.data["proactive"]["daily_cap"] = 100000
        self.data["proactive"]["triggers"]["daily_briefing"]["enabled"] = False
        self.data["proactive"]["triggers"]["return_away"]["enabled"] = False
        self.data["proactive"]["triggers"]["reminders"]["enabled"] = False
        self.data["proactive"]["quiet_hours"]["enabled"] = False

    def get(self, key, default=None):
        return self.data.get(key, default)

    def set(self, key, value):
        self.data[key] = copy.deepcopy(value)


class FakeTimer:
    def __init__(self, delay, callback):
        self.delay = delay
        self.callback = callback

    def cancel(self):
        return None


class BenchClock:
    def __init__(self):
        self.value = 1_700_000_000.0

    def __call__(self):
        return self.value

    def advance(self, seconds):
        self.value += seconds


def module_import_cost() -> dict:
    before = _windows_memory()
    start = time.perf_counter()
    import aura.events  # noqa: F401
    import aura.narration  # noqa: F401
    import aura.presence  # noqa: F401
    import aura.proactive  # noqa: F401
    import aura.proactive_triggers  # noqa: F401
    import aura.sanitize  # noqa: F401

    elapsed = time.perf_counter() - start
    after = _windows_memory()
    return {
        "import_ms": round(elapsed * 1000, 2),
        "rss_delta_mb": round((after.get("rss_mb", 0) - before.get("rss_mb", 0)), 2),
        "modules_threads": threading.active_count(),
    }


def idle_objects_cost() -> dict:
    from aura import events, narration, presence, proactive

    settings = FakeSettings()
    settings.data["proactive"]["enabled"] = False
    clock = BenchClock()
    narrator = narration.Narrator(settings, clock=clock, monotonic=clock)
    bus = events.EventBus()
    narrator.bind(bus)
    manager = proactive.ProactiveManager(
        settings,
        speak=lambda text, priority: None,
        presence=presence.PresenceProbe(),
        clock=clock,
        monotonic=clock,
        timer_factory=FakeTimer,
    )
    manager.start()
    threads = threading.active_count()
    cpu = time.process_time()
    time.sleep(3.0)
    idle_cpu = time.process_time() - cpu
    report = {
        "idle_cpu_3s_s": round(idle_cpu, 4),
        "threads_added": threads - 1,
        "timer_created": manager._timer is not None,
    }
    narrator.close()
    manager.stop(clear_queue=True)
    return report


def message_cycle_cost(iterations: int = 400) -> dict:
    from aura import presence, proactive

    settings = FakeSettings()
    clock = BenchClock()
    now = clock()
    tasks = [{
        "id": 1, "title": "Pagar la luz",
        "due_utc": time.strftime("%Y-%m-%dT%H:%M:%S+00:00",
                                 time.gmtime(now - 300)),
        "has_time": True, "status": "pending", "due_display": "hoy",
    }]
    spoken = []
    notified = []
    llm_calls = []
    manager = proactive.ProactiveManager(
        settings,
        speak=lambda text, priority: spoken.append(text),
        notify=notified.append,
        task_source=lambda: list(tasks),
        presence=presence.Presence(idle_seconds=0.0, fullscreen=False, at=now),
        llm_briefing=lambda text: llm_calls.append(text) or text,
        clock=clock,
        monotonic=clock,
        timer_factory=FakeTimer,
    )
    manager.start()
    from aura.proactive_triggers import Candidate

    samples = []
    for index in range(iterations):
        clock.advance(100)           # past the 60 s trigger cooldown
        candidate = Candidate(
            trigger="background_results", key=f"bench:{index}",
            text="Resultado de prueba listo.", priority="low",
            expires_in=600)
        manager._queue_candidate(candidate, clock(), "bench")
        start = time.perf_counter()
        manager.evaluate(now=clock(),
                         presence=presence.Presence(0.0, False, clock()))
        samples.append((time.perf_counter() - start) * 1000)
    report = {
        "cycles": iterations,
        "spoken": len(spoken),
        "notified": len(notified),
        "cycle_ms_median": round(statistics.median(samples), 3),
        "cycle_ms_p95": round(sorted(samples)[int(len(samples) * 0.95)], 3),
        "llm_calls": len(llm_calls),
    }
    manager.stop(clear_queue=True)
    return report


def scheduler_cost(iterations: int = 2000) -> dict:
    from aura import presence, proactive

    settings = FakeSettings()
    clock = BenchClock()
    now = clock()
    manager = proactive.ProactiveManager(
        settings, speak=lambda text, priority: None,
        presence=presence.Presence(0.0, False, now),
        clock=clock, monotonic=clock, timer_factory=FakeTimer)
    manager.start()
    samples = []
    for _ in range(iterations):
        start = time.perf_counter()
        manager.next_due(now)
        samples.append((time.perf_counter() - start) * 1_000_000)
    manager.stop(clear_queue=True)
    return {
        "calls": iterations,
        "next_due_us_median": round(statistics.median(samples), 2),
        "next_due_us_max": round(max(samples), 2),
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--construct", action="store_true")
    parser.add_argument("--proactive", action="store_true",
                        help="with --construct: enable proactive and measure its timer")
    parser.add_argument("--idle-seconds", type=float, default=5.0,
                        help="with --construct: idle observation window")
    args = parser.parse_args()
    if args.construct:
        print(json.dumps(construct_report(enable_proactive=args.proactive,
                                          idle_seconds=args.idle_seconds),
                         indent=2))
        return
    report = {
        "module_import": module_import_cost(),
        "idle_objects": idle_objects_cost(),
        "scheduler": scheduler_cost(),
        "message_cycle": message_cycle_cost(),
        "real_presence": {},
    }
    try:
        from aura import presence

        report["real_presence"] = {
            "idle_seconds": round(presence.idle_seconds() or 0, 1),
            "fullscreen": presence.foreground_is_fullscreen(),
        }
    except Exception as error:               # pragma: no cover - non Windows
        report["real_presence"] = {"error": type(error).__name__}
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
