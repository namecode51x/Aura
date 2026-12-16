"""Tests del análisis de frames (aura.camera) y del canal de comandos HUD.

Solo las partes puras: numpy + protocolo. La captura WinRT necesita
Windows y se cubre con el smoke manual en la máquina real.
"""

import unittest

import numpy as np

from aura import camera, hud_state
from aura.hud_state import HudState, decode_state, encode_state


def black_frame(h, w):
    return np.zeros((h, w), dtype=np.uint8)


def square_frame(h, w, x, y, size=14, value=255):
    frame = black_frame(h, w)
    frame[y:y + size, x:x + size] = value
    return frame


class MotionTests(unittest.TestCase):
    def test_static_frames_no_motion(self):
        a = black_frame(60, 80)
        motion = camera.motion_of(a, a.copy())
        self.assertEqual(motion.energy, 0.0)
        self.assertIsNone(motion.cx)

    def test_moving_square_centroid_follows(self):
        prev = square_frame(60, 80, 5, 5)
        now = square_frame(60, 80, 50, 30)
        motion = camera.motion_of(now, prev)
        self.assertGreater(motion.energy, 0.0)
        old_cx, new_cx = (5 + 7) / 79, (50 + 7) / 79
        self.assertTrue(old_cx < motion.cx < new_cx)
        old_cy, new_cy = (5 + 7) / 59, (30 + 7) / 59
        self.assertTrue(old_cy < motion.cy < new_cy)

    def test_shape_mismatch_is_honest_zero(self):
        motion = camera.motion_of(black_frame(60, 80), black_frame(30, 40))
        self.assertEqual(motion.energy, 0.0)

    def test_tiny_change_below_min_pixels_is_nothing(self):
        prev = black_frame(60, 80)
        now = black_frame(60, 80)
        now[0, 0] = 255
        motion = camera.motion_of(now, prev)
        self.assertEqual(motion.energy, 0.0)

    def test_gray_from_bgra_takes_green_channel_downsampled(self):
        data = bytearray(8 * 8 * 4)
        for index in range(8 * 8):
            data[index * 4 + 1] = (index % 255) + 1
        gray = camera.gray_from_bgra(bytes(data), 8, 8, step=2)
        self.assertEqual(gray.shape, (4, 4))
        self.assertEqual(int(gray[0, 0]), 1)


class CommandProtocolTests(unittest.TestCase):
    def test_command_roundtrip(self):
        state = HudState(mode="idle", command="focus_next")
        decoded = decode_state(encode_state(state))
        self.assertEqual(decoded.command, "focus_next")

    def test_unknown_command_becomes_empty(self):
        decoded = decode_state(
            b'{"mode": "idle", "command": "hack_the_planet"}')
        self.assertEqual(decoded.command, "")

    def test_commands_catalog(self):
        self.assertEqual(set(hud_state.COMMANDS),
                         {"focus_next", "focus_prev", "dismiss_panels"})

    def test_command_datagram_does_not_touch_board(self):
        board = hud_state.PanelBoard()
        board.update(HudState(mode="idle", command="focus_next"), now=10.0)
        self.assertEqual(board.visible(10.0), (0,))
        self.assertIsNone(board.core().title or None)

    def test_dismiss_hold_is_defined(self):
        self.assertGreater(hud_state.DISMISS_HOLD_SECONDS, 30.0)


if __name__ == "__main__":
    unittest.main()
