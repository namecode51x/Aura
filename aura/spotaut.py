"""Automatizacion de teclado sobre la VENTANA real de Spotify.

El usuario quiere: abrir SU Spotify y que su playlist empiece sola, sin
links raros. Esto hace exactamente eso: toma la ventana de Spotify, le
da focus (como un humanos Alt+Tab) y teclea la busqueda + Enter — la
secuencia que el propio Spotify entiende para abrir el primer resultado
y reproducirlo. Todo con SendInput (teclado del sistema), NADA de shell
ni clics a ciegas.

Disponible solo en Windows; cualquier fallo (ventana no encontrada,
focus denegado, teclado bloqueado) sube OSError con codigo corto para
que app.py lo traduzca a voz honesta.
"""
import ctypes
import ctypes.wintypes as wt
import os
import time

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

SPOTIFY_CLASS = "Spotify_Main"      # clase real del cliente de escritorio
VK_CONTROL = 0x11
VK_RETURN = 0x0D
VK_L = 0x4C
VK_SPACE = 0x20
VK_DOWN = 0x28
VK_UP = 0x26
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
INPUT_KEYBOARD = 1
SW_RESTORE = 9
CHAR_DELAY = 0.03                   # numero de ms prudentes entre teclas
KEY_DELAY = 0.14                    # pausa entre teclas "logicas"


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = (("dx", wt.LONG), ("dy", wt.LONG),
                ("mouseData", wt.DWORD), ("dwFlags", wt.DWORD),
                ("time", wt.DWORD), ("dwExtraInfo", ctypes.POINTER(wt.ULONG)))


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = (("wVk", wt.WORD), ("wScan", wt.WORD),
                ("dwFlags", wt.DWORD), ("time", wt.DWORD),
                ("dwExtraInfo", ctypes.POINTER(wt.ULONG)))


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = (("uMsg", wt.DWORD), ("wParamL", wt.WORD),
                ("wParamH", wt.WORD))


class _INPUTUNION(ctypes.Union):
    _fields_ = (("mi", _MOUSEINPUT), ("ki", _KEYBDINPUT),
                ("hi", _HARDWAREINPUT))


class _INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = (("type", wt.DWORD), ("u", _INPUTUNION))


user32.FindWindowW.argtypes = (wt.LPCWSTR, wt.LPCWSTR)
user32.FindWindowW.restype = wt.HWND
user32.GetForegroundWindow.restype = wt.HWND
user32.SetForegroundWindow.argtypes = (wt.HWND,)
user32.IsIconic.argtypes = (wt.HWND,)
user32.ShowWindow.argtypes = (wt.HWND, wt.INT)


def find_spotify_hwnd() -> int | None:
    """HWND de la ventana principal de Spotify, o None si no esta abierta.

    Cliente nuevo de Spotify (CEF): la clase ya no es constante, asi que
    ademas de la clase legada enumeramos ventanas visibles por PROCESO
    Spotify.exe y nos quedamos con la principal (mayor area).
    """
    hwnd = user32.FindWindowW(SPOTIFY_CLASS, None)
    if hwnd:
        return int(hwnd)
    enumproc = ctypes.WINFUNCTYPE(wt.BOOL, wt.HWND, wt.LPARAM)
    results: list[tuple[int, int, str]] = []

    def _cb(handle, _lparam):
        if user32.IsWindowVisible(handle):
            pid = wt.DWORD()
            user32.GetWindowThreadProcessId(handle, ctypes.byref(pid))
            if _process_name(pid.value) == "spotify.exe":
                cls = ctypes.create_unicode_buffer(64)
                user32.GetClassNameW(handle, cls, 64)
                rect = wt.RECT()
                user32.GetWindowRect(handle, ctypes.byref(rect))
                area = max(0, rect.right - rect.left) * \
                    max(0, rect.bottom - rect.top)
                if area > 100_000 or \
                        cls.value.startswith("Chrome_WidgetWin"):
                    # minimizada: rect (-32000..) da area casi 0; igual
                    # sirve porque activate() la restaura.
                    results.append((area, int(handle), cls.value))
        return True

    user32.IsWindowVisible.argtypes = (wt.HWND,)
    user32.GetClassNameW.argtypes = (wt.HWND, wt.LPWSTR, ctypes.c_int)
    user32.GetWindowRect.argtypes = (wt.HWND, ctypes.POINTER(wt.RECT))
    user32.EnumWindows.argtypes = (enumproc, wt.LPARAM)
    if not user32.EnumWindows(enumproc(_cb), 0):
        return None
    big = [item for item in results if item[0] > 100_000]
    chosen = max(big, key=lambda item: item[0],
                 default=max(results, key=lambda item: item[0],
                             default=None))
    return chosen[1] if chosen else None


_PROC_CACHE: dict[int, str] = {}


def _process_name(pid: int) -> str:
    """Nombre del exe por PID ('spotify.exe'), con cache por proceso."""
    cached = _PROC_CACHE.get(pid)
    if cached:
        return cached
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    kernel32.OpenProcess.restype = ctypes.c_void_p
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, 0, pid)
    try:
        if not handle:
            _PROC_CACHE[pid] = "?"
            return "?"
        buf = ctypes.create_unicode_buffer(600)
        size = wt.DWORD(len(buf) - 1)
        if not kernel32.QueryFullProcessImageNameW(
                handle, 0, buf, ctypes.byref(size)) or not buf.value:
            _PROC_CACHE[pid] = "?"
            return "?"
        name = os.path.basename(buf.value).lower()
        _PROC_CACHE[pid] = name
        return name
    finally:
        if handle:
            kernel32.CloseHandle(handle)


def activate(hwnd: int) -> bool:
    """Da focus a la ventana (SW_RESTORE + SetForegroundWindow)."""
    if not hwnd:
        return False
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)
        time.sleep(0.25)
    if user32.GetForegroundWindow() == hwnd:
        return True
    # El permiso de foreground se compra con un pulso ALT sintetico:
    # asi Windows deja a otro proceso robar el focus, igual que el usuario.
    user32.keybd_event(0x12, 0, 0, 0)          # ALT down
    ok = bool(user32.SetForegroundWindow(hwnd))
    user32.keybd_event(0x12, 0, KEYEVENTF_KEYUP, 0)
    time.sleep(0.15)
    return ok and user32.GetForegroundWindow() == hwnd


def _flush(events: list[_INPUT]) -> None:
    arr = (_INPUT * len(events))(*events)
    if not user32.SendInput(len(events), arr, ctypes.sizeof(_INPUT)):
        raise OSError("sendinput")


def _key_event(vk: int = 0, scan: int = 0, flags: int = 0) -> _INPUT:
    ev = _INPUT()
    ev.type = INPUT_KEYBOARD
    ev.ki.wVk = vk
    ev.ki.wScan = scan
    ev.ki.dwFlags = flags
    return ev


def _tap_vk(vk: int) -> None:
    _flush([_key_event(vk=vk), _key_event(vk=vk, flags=KEYEVENTF_KEYUP)])
    time.sleep(KEY_DELAY)


def send_enter() -> None:
    _tap_vk(VK_RETURN)


def send_space() -> None:
    """Play/pausa del contexto ACTIVO de Spotify (atajoSpace del cliente)."""
    _tap_vk(VK_SPACE)


def send_down(times: int = 1) -> None:
    """Flecha ABAJO: mueve la seleccion en los resultados de busqueda."""
    for _ in range(max(1, times)):
        _tap_vk(VK_DOWN)
        time.sleep(0.12)


def send_up(times: int = 1) -> None:
    """Flecha ARRIBA: mueve la seleccion en los resultados de busqueda."""
    for _ in range(max(1, times)):
        _tap_vk(VK_UP)
        time.sleep(0.12)


def send_escape() -> None:
    """ESC: cierra el menu/popup abierto en el cliente."""
    _tap_vk(0x1B)


def send_media_play_pause() -> None:
    """Tecla global de Windows play/pause (VK 0xB3): pausa lo que suena."""
    _tap_vk(0xB3)


def send_ctrl_l() -> None:
    """Focus del campo de busqueda de Spotify (Ctrl+L, atajo oficial)."""
    events = [_key_event(vk=VK_CONTROL), _key_event(vk=VK_L),
              _key_event(vk=VK_L, flags=KEYEVENTF_KEYUP),
              _key_event(vk=VK_CONTROL, flags=KEYEVENTF_KEYUP)]
    _flush(events)
    time.sleep(0.28)


def send_text(text: str) -> None:
    """Teclea texto visible (UNICODE), una tecla a la vez."""
    for ch in text:
        if ch in "\r\n":
            continue
        scan = ord(ch)
        _flush([_key_event(scan=scan, flags=KEYEVENTF_UNICODE),
                _key_event(scan=scan,
                           flags=KEYEVENTF_UNICODE | KEYEVENTF_KEYUP)])
        time.sleep(CHAR_DELAY)


def search_and_play(query: str) -> bool:
    """En SU Spotify: Ctrl+L, escribe la busqueda, Enter (1er resultado).

    Spotify: el Enter en la caja de busqueda abre el top result; esa
    pagina es lo que suena al volver a Enter/Space en algunos clientes.
    Devuelve True si el teclado llego a destino (la verificacion del
    audio la hace mediasess, no aqui).
    """
    hwnd = find_spotify_hwnd()
    if not hwnd:
        raise OSError("spotify_window")
    if not activate(hwnd):
        raise OSError("spotify_focus")
    time.sleep(0.35)
    send_ctrl_l()
    send_text(query)
    time.sleep(0.3)
    send_enter()
    return True
