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

import os

# BLAS en un hilo ANTES de que numpy exista: numpy trae scipy-openblas
# (MAX_THREADS=24) que reserva ~96 MB arenas aunque la CPU tenga 4. AURA
# usa numpy para imsizes pequenas (blur de sombra, visualizador) — el
# hilo extra de BLAS no aporta y la RAM residente baja ~100 MB.
# El usuario puede forzar otros valores poniendo la variable primero.
for _var in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS",
             "NUMEXPR_NUM_THREADS"):
    os.environ.setdefault(_var, "1")

from aura.version import VERSION  # noqa: F401, E402

__all__ = ["VERSION"]
