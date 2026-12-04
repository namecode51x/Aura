"""Pruebas con respuestas simuladas: no tocan la red."""
import unittest

from aura import clima_core

GEO = {"results": [{"name": "Valparaíso", "admin1": "Valparaíso", "country": "Chile",
                    "latitude": -33.0, "longitude": -71.6}]}
FORECAST = {
    "current": {"temperature_2m": 15.4, "apparent_temperature": 14.2, "wind_speed_10m": 11},
    "daily": {"time": ["2026-12-03", "2026-12-04"], "weather_code": [61, 0],
              "temperature_2m_max": [18.1, 21], "temperature_2m_min": [9.2, 12],
              "precipitation_probability_max": [80, None]},
}


def fake(geo=GEO, forecast=FORECAST):
    return lambda url: geo if "geocoding" in url else forecast


class ClimaTests(unittest.TestCase):
    def test_hoy(self):
        result = clima_core.consultar_clima("Valparaíso", get_json=fake())
        self.assertTrue(result["verified"])
        for expected in ("lluvia ligera", "Máxima 18 °C", "80 %", "paraguas", "abrígate"):
            self.assertIn(expected, result["texto"])
        self.assertIn("api.open-meteo.com", result["fuente_url"])

    def test_manana_sin_dato_no_inventa(self):
        result = clima_core.consultar_clima("Valparaíso", "mañana", fake())
        self.assertIn("Probabilidad de lluvia: sin dato", result["texto"])
        self.assertNotIn("Ahora:", result["texto"])

    def test_lugar_inexistente(self):
        result = clima_core.consultar_clima("Xyzzy", get_json=fake(geo={}))
        self.assertFalse(result["ok"])

    def test_error_de_red(self):
        def boom(url):
            raise TimeoutError
        result = clima_core.consultar_clima("Santiago", get_json=boom)
        self.assertFalse(result["verified"])
        self.assertIn("No voy a inventarlo", result["texto"])

    def test_respuesta_vacia(self):
        result = clima_core.consultar_clima("Santiago", get_json=fake(forecast={}))
        self.assertFalse(result["ok"])

    def test_entrada_invalida(self):
        self.assertFalse(clima_core.consultar_clima(" ")["ok"])
        self.assertFalse(clima_core.consultar_clima("Santiago", "ayer")["ok"])

    def test_dominio_no_permitido(self):
        with self.assertRaises(ValueError):
            clima_core._get_json("https://example.com/x")


if __name__ == "__main__":
    unittest.main()
