"""Small Core Audio endpoint-volume adapter using the Windows COM API."""

from __future__ import annotations

import ctypes
import uuid

_ENUMERATOR_CLSID = "BCDE0395-E52F-467C-8E3D-C4579291692E"
_ENUMERATOR_IID = "A95664D2-9614-4F35-A746-DE8DB63617E6"
_ENDPOINT_VOLUME_IID = "5CDF2C82-841E-4546-9722-0CF74078229A"


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_uint32), ("Data2", ctypes.c_uint16),
        ("Data3", ctypes.c_uint16), ("Data4", ctypes.c_ubyte * 8),
    ]

    @classmethod
    def parse(cls, value: str) -> "_GUID":
        return cls.from_buffer_copy(uuid.UUID(value).bytes_le)


def _call(interface: ctypes.c_void_p, index: int, result_type,
          argument_types: tuple, *arguments):
    table = ctypes.cast(
        interface, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    function = ctypes.WINFUNCTYPE(
        result_type, ctypes.c_void_p, *argument_types)(table[index])
    return function(interface, *arguments)


def set_master_volume(percent: int) -> None:
    if not 0 <= int(percent) <= 100:
        raise ValueError("El volumen debe estar entre 0 y 100.")
    if not hasattr(ctypes, "WinDLL"):
        raise OSError("El control de volumen solo está disponible en Windows.")

    ole32 = ctypes.WinDLL("ole32")
    ole32.CoInitialize.argtypes = (ctypes.c_void_p,)
    ole32.CoInitialize.restype = ctypes.c_long
    initialized = ole32.CoInitialize(None) >= 0
    ole32.CoCreateInstance.argtypes = (
        ctypes.POINTER(_GUID), ctypes.c_void_p, ctypes.c_ulong,
        ctypes.POINTER(_GUID), ctypes.POINTER(ctypes.c_void_p))
    ole32.CoCreateInstance.restype = ctypes.c_long
    ole32.CoUninitialize.argtypes = ()
    enumerator = ctypes.c_void_p()
    device = ctypes.c_void_p()
    endpoint = ctypes.c_void_p()
    try:
        clsid = _GUID.parse(_ENUMERATOR_CLSID)
        iid = _GUID.parse(_ENUMERATOR_IID)
        hr = ole32.CoCreateInstance(
            ctypes.byref(clsid), None, 23, ctypes.byref(iid),
            ctypes.byref(enumerator))
        if hr < 0:
            raise OSError(f"Core Audio no inició (HRESULT 0x{hr & 0xFFFFFFFF:08X}).")

        hr = _call(
            enumerator, 4, ctypes.c_long,
            (ctypes.c_int, ctypes.c_int,
             ctypes.POINTER(ctypes.c_void_p)),
            0, 1, ctypes.byref(device))
        if hr < 0:
            raise OSError("Windows no encontró un dispositivo de salida.")

        endpoint_iid = _GUID.parse(_ENDPOINT_VOLUME_IID)
        hr = _call(
            device, 3, ctypes.c_long,
            (ctypes.POINTER(_GUID), ctypes.c_ulong, ctypes.c_void_p,
             ctypes.POINTER(ctypes.c_void_p)),
            ctypes.byref(endpoint_iid), 23, None, ctypes.byref(endpoint))
        if hr < 0:
            raise OSError("No pude acceder al control maestro de volumen.")

        hr = _call(
            endpoint, 7, ctypes.c_long,
            (ctypes.c_float, ctypes.c_void_p),
            ctypes.c_float(percent / 100.0), None)
        if hr < 0:
            raise OSError("Windows rechazó el cambio de volumen.")
    finally:
        for interface in (endpoint, device, enumerator):
            if interface.value:
                _call(interface, 2, ctypes.c_ulong, ())
        if initialized:
            ole32.CoUninitialize()
