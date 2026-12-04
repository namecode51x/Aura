"""Clima real para Aura, con datos de Open-Meteo (sin clave, uso no comercial).

Regla: si un dato no llega, se dice "sin dato". Nunca se estima ni se inventa.
"""
from __future__ import annotations

import math
import urllib.parse

GEO_URL = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
HOSTS = ("geocoding-api.open-meteo.com", "api.open-meteo.com")
MAX_BYTES = 200_000

CODIGOS = {
    0: "despejado", 1: "mayormente despejado", 2: "parcialmente nublado", 3: "nublado",
    45: "niebla", 48: "niebla con escarcha",
    51: "llovizna ligera", 53: "llovizna", 55: "llovizna intensa",
    56: "llovizna helada", 57: "llovizna helada intensa",
    61: "lluvia ligera", 63: "lluvia", 65: "lluvia fuerte",
    66: "lluvia helada", 67: "lluvia helada fuerte",
    71: "nieve ligera", 73: "nieve", 75: "nieve fuerte", 77: "granos de nieve",
    80: "chubascos ligeros", 81: "chubascos", 82: "chubascos violentos",
    85: "chubascos de nieve", 86: "chubascos de nieve fuertes",
    95: "tormenta", 96: "tormenta con granizo", 97: "tormenta fuerte",
    99: "tormenta con granizo fuerte",
}


def _get_json(url: str) -> dict:
    """GET JSON reutilizando el control SSRF, timeout y tamaño de Aura."""
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https" or parts.hostname not in HOSTS:
        raise ValueError("dominio no permitido")
    from aura.websearch import fetch_json
    return fetch_json(url, timeout=8, max_bytes=MAX_BYTES)


def _fallo(texto: str) -> dict:
    return {"ok": False, "verified": False, "texto": texto, "voz": texto}


def _numero(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return value if math.isfinite(value) else None


def _diario(daily: dict, key: str, index: int):
    values = daily.get(key)
    if not isinstance(values, list) or index >= len(values):
        return None
    return values[index]


def _fmt(value, unidad: str) -> str:
    return "sin dato" if value is None else f"{round(value)}{unidad}"


def _descripcion(code) -> str:
    return CODIGOS.get(code, "sin dato") if _numero(code) is not None else "sin dato"


def consultar_clima(lugar: str, dia: str = "hoy", get_json=None) -> dict:
    get_json = get_json or _get_json
    if not isinstance(lugar, str) or not 2 <= len(lugar.strip()) <= 80:
        return _fallo("Dime la ciudad, por ejemplo: qué clima hace en Valparaíso.")
    if dia not in ("hoy", "mañana"):
        return _fallo("Solo puedo darte el clima de hoy o de mañana.")
    lugar = lugar.strip()

    try:
        geo = get_json(GEO_URL + "?" + urllib.parse.urlencode(
            {"name": lugar, "count": 5, "language": "es", "format": "json"}))
        results = geo.get("results") or []
        if not results:
            return _fallo(f"No encontré ningún lugar llamado «{lugar}».")
        sitio = results[0]
        url = FORECAST_URL + "?" + urllib.parse.urlencode({
            "latitude": sitio["latitude"],
            "longitude": sitio["longitude"],
            "current": "temperature_2m,apparent_temperature,weather_code,wind_speed_10m",
            "daily": "weather_code,temperature_2m_max,temperature_2m_min,"
                     "precipitation_probability_max",
            "timezone": "auto",
            "forecast_days": 2,
        }, safe=",")
        data = get_json(url)
        if data.get("error"):
            return _fallo("El servicio del clima rechazó la consulta. No tengo el dato.")
        daily = data.get("daily") or {}
        current = data.get("current") or {}
        index = 0 if dia == "hoy" else 1
        fecha = _diario(daily, "time", index)
        maxima = _numero(_diario(daily, "temperature_2m_max", index))
        minima = _numero(_diario(daily, "temperature_2m_min", index))
        lluvia = _numero(_diario(daily, "precipitation_probability_max", index))
        cielo = _descripcion(_diario(daily, "weather_code", index))
    except Exception as exc:  # red, HTTP, JSON o formato inesperado
        return _fallo(f"No pude consultar el clima ({type(exc).__name__}). No voy a inventarlo.")

    if not fecha or (maxima is None and minima is None):
        return _fallo("El servicio respondió sin pronóstico. No tengo el dato.")

    nombre = ", ".join(dict.fromkeys(
        str(p) for p in (sitio.get("name"), sitio.get("admin1"), sitio.get("country")) if p))
    lineas = [f"Clima de {dia} ({fecha}) en {nombre}:", f"- Cielo: {cielo}",
              f"- Máxima {_fmt(maxima, ' °C')}, mínima {_fmt(minima, ' °C')}",
              f"- Probabilidad de lluvia: {_fmt(lluvia, ' %')}"]
    voz = (f"{dia.capitalize()} en {sitio.get('name', lugar)}: {cielo}, "
           f"máxima {_fmt(maxima, ' grados')} y mínima {_fmt(minima, ' grados')}.")

    if dia == "hoy":
        ahora = _numero(current.get("temperature_2m"))
        if ahora is not None:
            sensacion = _numero(current.get("apparent_temperature"))
            viento = _numero(current.get("wind_speed_10m"))
            lineas.insert(1, f"- Ahora: {_fmt(ahora, ' °C')} (sensación {_fmt(sensacion, ' °C')}), "
                             f"viento {_fmt(viento, ' km/h')}")
            voz += f" Ahora hay {_fmt(ahora, ' grados')}."

    consejos = []
    if lluvia is not None and lluvia >= 50:
        consejos.append("lleva paraguas")
    if minima is not None and minima <= 10:
        consejos.append("abrígate")
    if consejos:
        consejo = "Yo que tú: " + " y ".join(consejos) + "."
        lineas.append(consejo)
        voz += " " + consejo

    lineas.append(f"Fuente: Open-Meteo (CC BY 4.0) {url}")
    return {"ok": True, "verified": True, "texto": "\n".join(lineas), "voz": voz,
            "fuente_url": url, "lugar": nombre, "fecha": fecha}
