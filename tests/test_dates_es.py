import unittest
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from aura.dates_es import DueDate, get_zone, parse_due

TZ = "America/Santo_Domingo"
Z = ZoneInfo(TZ)


class DatesEsTests(unittest.TestCase):
    def test_get_zone_fallback(self):
        zone = get_zone("No/Existe")
        self.assertIsNotNone(zone)

    def _parse(self, text, now=None):
        return parse_due(text, TZ, now)

    def test_tomorrow_afternoon_spec_example(self):
        now = datetime(2026, 10, 17, 9, 0, tzinfo=Z)   # Saturday morning
        due, cleaned = self._parse(
            "probar la integración de vyncs mañana a las 2 pm", now)
        self.assertTrue(cleaned.startswith("probar la integración de vyncs"))
        self.assertNotIn("mañana", cleaned)
        self.assertEqual(due.has_time, True)
        local = due.local
        self.assertEqual((local.hour, local.minute), (14, 0))
        self.assertEqual(local.date(), (now + timedelta(days=1)).date())

    def test_hour_no_meridiem_default_afternoon(self):
        now = datetime(2026, 10, 17, 9, 0, tzinfo=Z)
        due, _ = self._parse("agregar gym mañana a las 2", now)
        self.assertEqual(due.local.hour, 14)

    def test_bare_future_time_today_then_tomorrow(self):
        now = datetime(2026, 10, 17, 9, 0, tzinfo=Z)
        due, _ = self._parse("agregar call ana a las 3 pm", now)
        self.assertEqual((due.local.date(), due.local.hour),
                         (now.date(), 15))
        now_late = datetime(2026, 10, 17, 20, 0, tzinfo=Z)
        due2, _ = self._parse("agregar call ana a las 3 pm", now_late)
        self.assertEqual(due2.local.date(), (now_late + timedelta(days=1)).date())

    def test_weekday_next_occurrence(self):
        now = datetime(2026, 10, 17, 9, 0, tzinfo=Z)   # Saturday
        due, _ = self._parse("agregar ir al médico el lunes", now)
        self.assertEqual(due.local.weekday(), 0)
        self.assertEqual((due.local.date() - now.date()).days, 2)
        # Saturday + "el sabado" -> next Saturday (not today)
        due2, _ = self._parse("agregar gym el sabado", now)
        self.assertEqual((due2.local.date() - now.date()).days, 7)

    def test_explicit_date_and_numbered(self):
        now = datetime(2026, 10, 17, 9, 0, tzinfo=Z)
        due, cleaned = self._parse("entregar el 15 de octubre", now)
        self.assertEqual((due.local.month, due.local.day), (10, 15))
        self.assertNotIn("15", cleaned)
        due2, _ = self._parse("cita dental 15/10", now)
        self.assertEqual((due2.local.month, due2.local.day), (10, 15))

    def test_relative_hours(self):
        now = datetime(2026, 10, 17, 9, 0, tzinfo=Z)
        due, _ = self._parse("revisar build en 2 horas", now)
        self.assertEqual(due.local, now + timedelta(hours=2))
        due2, _ = self._parse("comprar pan en dos dias", now)
        self.assertEqual(due2.local, now + timedelta(days=2))

    def test_night_and_mediodia(self):
        now = datetime(2026, 10, 17, 9, 0, tzinfo=Z)
        due, _ = self._parse("llamar ana a las 9 de la noche", now)
        self.assertEqual(due.local.hour, 21)
        due2, _ = self._parse("almorzar al mediodia", now)
        self.assertEqual(due2.local.hour, 12)

    def test_manual_noon_word(self):
        now = datetime(2026, 10, 17, 9, 0, tzinfo=Z)
        due, _ = self._parse("revisar correos a la una", now)
        self.assertEqual(due.local.hour, 13)

    def test_no_date_returns_none(self):
        now = datetime(2026, 10, 17, 9, 0, tzinfo=Z)
        due, cleaned = self._parse("comprar café", now)
        self.assertIsNone(due.iso_utc)
        self.assertEqual(cleaned, "comprar café")

    def test_utc_roundtrip(self):
        now = datetime(2026, 10, 17, 9, 0, tzinfo=Z)
        due, _ = self._parse("agregar tarea mañana a las 2 pm", now)
        utc = due.local.astimezone(Z).isoformat()
        self.assertEqual(utc,
                         datetime(2026, 10, 18, 14, 0, tzinfo=Z).isoformat())


if __name__ == "__main__":
    unittest.main()
