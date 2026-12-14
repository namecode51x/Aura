import unittest

from aura.diagnostics import CheckState, DiagnosticCheck, format_report


class DiagnosticReportTests(unittest.TestCase):
    def test_report_counts_review_items_without_claiming_full_health(self):
        report, spoken = format_report([
            DiagnosticCheck(
                "Entrada de voz", CheckState.REVIEW,
                "El micrófono no está disponible."),
            DiagnosticCheck(
                "Base local", CheckState.OK,
                "SQLite responde."),
            DiagnosticCheck(
                "Red", CheckState.INFO,
                "No probada."),
        ])

        self.assertIn("Detecté 1 punto(s) que conviene revisar.", report)
        self.assertIn("REVISAR · Entrada de voz", report)
        self.assertNotIn("no detectaron problemas", report)
        self.assertIn("Detecté 1 punto(s)", spoken)

    def test_clean_report_is_explicit_about_unchecked_network_and_audio(self):
        report, spoken = format_report([
            DiagnosticCheck(
                "Base local", CheckState.OK,
                "SQLite responde."),
        ])

        self.assertIn("Las comprobaciones locales no detectaron problemas.", report)
        self.assertIn("No capturé audio ni hice llamadas externas.", report)
        self.assertIn("No probé micrófono ni conexión externa.", spoken)

    def test_report_rejects_an_empty_checklist(self):
        with self.assertRaises(ValueError):
            format_report([])


if __name__ == "__main__":
    unittest.main()
