"""Tests del motor de gestos (aura.gestures): puro, determinista."""

import unittest

from aura.gestures import (SWIPE_LEFT, SWIPE_RIGHT, WAVE, GestureEngine)

BASE = 1000.0


def sweep(engine, start_t, x0, x1, steps=10, energy=0.05, dt=0.05,
          face_count=1):
    """Un barrido lateral de la mano: frames espaciados dt."""
    for index in range(steps):
        t = start_t + index * dt
        x = x0 + (x1 - x0) * index / (steps - 1)
        gesture = engine.update(t, face_count, x, energy)
        if gesture:
            return t, gesture
    return None, None


class SwipeTests(unittest.TestCase):
    def setUp(self):
        self.engine = GestureEngine()

    def test_swipe_right_detected(self):
        _, gesture = sweep(self.engine, BASE, 0.2, 0.7)
        self.assertEqual(gesture, SWIPE_RIGHT)

    def test_swipe_left_detected(self):
        _, gesture = sweep(self.engine, BASE, 0.7, 0.2)
        self.assertEqual(gesture, SWIPE_LEFT)

    def test_cooldown_blocks_immediate_second_swipe(self):
        sweep(self.engine, BASE, 0.2, 0.7)
        _, gesture = sweep(self.engine, BASE + 0.6, 0.2, 0.7)
        self.assertIsNone(gesture)

    def test_second_swipe_after_cooldown_works(self):
        sweep(self.engine, BASE, 0.2, 0.7)
        _, gesture = sweep(self.engine, BASE + 2.0, 0.2, 0.7)
        self.assertEqual(gesture, SWIPE_RIGHT)

    def test_small_drift_is_not_a_swipe(self):
        _, gesture = sweep(self.engine, BASE, 0.30, 0.36, steps=20)
        self.assertIsNone(gesture)

    def test_slow_drift_beyond_window_is_not_a_swipe(self):
        _, gesture = sweep(self.engine, BASE, 0.2, 0.7, steps=30, dt=0.1)
        self.assertIsNone(gesture)


class WaveTests(unittest.TestCase):
    def setUp(self):
        self.engine = GestureEngine()

    def test_wave_detected(self):
        t = BASE
        xs = [0.5, 0.58, 0.5, 0.58, 0.5, 0.58, 0.5, 0.58, 0.5, 0.58]
        gesture = None
        for x in xs:
            gesture = self.engine.update(t, 1, x, 0.06)
            if gesture:
                break
            t += 0.15
        self.assertEqual(gesture, WAVE)

    def test_low_energy_is_not_a_wave(self):
        gesture = None
        t = BASE
        for x in (0.5, 0.6, 0.4, 0.6, 0.4, 0.6):
            gesture = self.engine.update(t, 1, x, 0.005)
            t += 0.15
        self.assertIsNone(gesture)


class PresenceTests(unittest.TestCase):
    def setUp(self):
        self.engine = GestureEngine()

    def test_no_faces_no_gestures(self):
        _, gesture = sweep(self.engine, BASE, 0.2, 0.7, face_count=0)
        self.assertIsNone(gesture)
        self.assertFalse(self.engine.present)

    def test_presence_flip_resets_trail(self):
        sweep(self.engine, BASE, 0.2, 0.55, steps=8)
        self.engine.update(BASE + 0.5, 0, None, None)
        self.engine.update(BASE + 0.6, 1, 0.6, 0.05)
        gesture = self.engine.update(BASE + 0.7, 1, 0.65, 0.05)
        self.assertIsNone(gesture)

    def test_noise_floor_clears_trail(self):
        _, gesture = sweep(self.engine, BASE, 0.2, 0.5, steps=6)
        gesture = self.engine.update(BASE + 0.4, 1, 0.5, 0.0)
        self.assertIsNone(gesture)


class GestureMeaningTests(unittest.TestCase):
    def test_gesture_catalog(self):
        from aura.gestures import GESTURES
        self.assertEqual(set(GESTURES),
                         {SWIPE_LEFT, SWIPE_RIGHT, WAVE})

    def test_gestures_map_to_hud_commands(self):
        from aura.camera import GESTURE_TO_COMMAND
        self.assertEqual(GESTURE_TO_COMMAND[SWIPE_RIGHT], "focus_next")
        self.assertEqual(GESTURE_TO_COMMAND[SWIPE_LEFT], "focus_prev")
        self.assertEqual(GESTURE_TO_COMMAND[WAVE], "dismiss_panels")


if __name__ == "__main__":
    unittest.main()
