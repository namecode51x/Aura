# Verifies the hotkey / message-loop registration without opening the UI.
# Registers Ctrl+Alt+J for 8 seconds and asks Windows whether it succeeded.

from __future__ import annotations

import ctypes
import time

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_NOREPEAT = 0x4000

user32 = ctypes.WinDLL("user32", use_last_error=True)

ok = user32.RegisterHotKey(None, 1, MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, ord("J"))
print("registered:", bool(ok))
if ok:
    time.sleep(8)
    user32.UnregisterHotKey(None, 1)
    print("hotkey test window passed")
