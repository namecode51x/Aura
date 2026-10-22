"""AURA Desktop - ultra-light voice/text personal assistant for Windows.

Phase 1 scope (offline, no credentials):
    - persistent settings (JSON) under %LOCALAPPDATA%\\AURA Desktop
    - SQLite schema for later phases (messages, audit, memory, task mapping, sync)
    - dark Tkinter chat window with global hotkey (Ctrl+Alt+J)
    - system tray icon with menu
    - deterministic fast-path command router (Spanish/English)
    - allowlist-based app launcher
    - single instance (named mutex)
"""

from aura.version import VERSION  # noqa: F401

__all__ = ["VERSION"]
