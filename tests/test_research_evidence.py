"""Validación por código de citas, fuentes independientes e informes."""

import json
import unittest

from aura.research import DeepResearcher, Source


class ResearchEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.one = Source(
            "https://alpha.example/report", "Informe Alpha",
            "texto: El informe registró 12 casos durante 2025.")
        self.two = Source(
            "https://beta.example/data", "Datos Beta",
            "texto: En 2025 se registraron 12 casos en el informe.")

    def parse(self, claims, sources=None, contradictions=None):
        return DeepResearcher._candidate_claims(json.dumps({
            "claims": claims,
            "contradictions": contradictions or [],
        }), sources or [self.one, self.two])

    def test_invented_citation_is_rejected(self):
        candidates, invalid = self.parse([{
            "id": "c1", "text": "El dato ocurrió.", "citations": [{
                "url": "https://invented.example/page", "quote": "dato literal"}],
        }])
        self.assertEqual(candidates, [])
        self.assertTrue(invalid)

    def test_quote_not_found_in_page_is_rejected(self):
        candidates, invalid = self.parse([{
            "id": "c1", "text": "El informe registró 99 casos.",
            "citations": [{"url": self.one.url,
                           "quote": "El informe registró 99 casos."}],
        }], [self.one])
        self.assertEqual(candidates, [])
        self.assertTrue(invalid)

    def test_one_source_is_reported_without_confirmation(self):
        candidates, invalid = self.parse([{
            "id": "c1", "text": "El informe registró 12 casos.",
            "citations": [{"url": self.one.url,
                           "quote": "El informe registró 12 casos durante 2025."}],
        }], [self.one])
        self.assertFalse(invalid)
        report = DeepResearcher._format_report(candidates, [], [self.one], False)
        self.assertIn("según informe alpha, sin confirmar", report.lower())
        self.assertNotIn("Confirmado\n- El informe", report)

    def test_copied_source_text_does_not_count_as_independent(self):
        copied = Source("https://gamma.example/copy", "Copia",
                        self.one.excerpt)
        candidates, _ = self.parse([{
            "id": "c1", "text": "El informe registró 12 casos.",
            "citations": [
                {"url": self.one.url, "quote": "El informe registró 12 casos durante 2025."},
                {"url": copied.url, "quote": "El informe registró 12 casos durante 2025."},
            ],
        }], [self.one, copied])
        report = DeepResearcher._format_report(candidates, [], [self.one, copied], False)
        self.assertIn("sin confirmar", report)
        self.assertNotIn("\nConfirmado\n- El informe registró 12 casos", report)

    def test_contradiction_shows_both_versions_with_dates(self):
        second = Source("https://beta.example/report", "Informe Beta",
                        "texto: El informe registró 18 casos durante 2025.")
        contradictions = [{"topic": "Casos reportados en 2025", "versions": [
            {"text": "Alpha informa 12 casos.", "url": self.one.url,
             "quote": "El informe registró 12 casos durante 2025."},
            {"text": "Beta informa 18 casos.", "url": second.url,
             "quote": "El informe registró 18 casos durante 2025."},
        ]}]
        candidates, invalid = self.parse([], [self.one, second], contradictions)
        self.assertFalse(invalid)
        report = DeepResearcher._format_report(candidates, [], [self.one, second], False)
        contradiction_section = report.split("Contradicciones", 1)[1]
        self.assertIn("Alpha informa 12 casos", contradiction_section)
        self.assertIn("Beta informa 18 casos", contradiction_section)
        self.assertIn("sin fecha", contradiction_section)

if __name__ == "__main__":
    unittest.main()
