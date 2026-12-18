"""Readability is a separate veto, including after a scientific recheck."""
import json
import unittest
from unittest.mock import Mock

from pipeline.config import STYLE_GUIDE_FILE
from pipeline.editorial import audit_discovery
from pipeline.models import DiscoveryReport, ProposedExperiment
from pipeline.readability import review_intro, summarize_evidence


PASS = dict(keep=True, what="Reviewing answers", why="People miss errors",
            takeaway="Whether AI advice helps", reason="")
FAIL = dict(keep=False, reason="Explain who checks the answer.")


class ReadabilityTests(unittest.TestCase):
    def test_reader_cannot_use_technical_body_or_audit_to_fill_in_blanks(self):
        reader = Mock(return_value=PASS)
        record = dict(id="H-010", title="A claim", decision_summary="Should we use this check?",
                      _body="specialist material", ai_audit={"agreement": "agreed"})
        self.assertFalse(review_intro(record, reader, "guide"))
        system, prompt = reader.call_args.args
        self.assertIn("guide", system)
        self.assertNotIn("_body", prompt)
        self.assertNotIn("ai_audit", prompt)
        for reply in [None, {}, dict(PASS, keep="true"), dict(PASS, why=" "), dict(PASS, takeaway=None)]:
            reader.return_value = reply
            self.assertTrue(review_intro(record, reader, "guide"))
        self.assertTrue(review_intro(dict(id="Q-001"), reader, "guide"))

    def test_scientific_approval_cannot_override_a_second_readability_veto(self):
        x = ProposedExperiment("X-001", dict(id="X-001", title="An ablation", summary="Compare two arms."),
                               "Research details", "missing_crux", "")
        science = {"experiment_reviews": [dict(id="X-001", verdict="keep")]}
        auditor, generator = Mock(), Mock()
        auditor.generate_json.side_effect = [science, FAIL, science, FAIL]
        generator.generate_json.return_value = {"experiments": [dict(id="X-001", summary="Two new arms.")]}
        report = audit_discovery(DiscoveryReport(None, experiments=[x]), {}, {}, {}, {}, generator, auditor)
        self.assertIn(FAIL["reason"], generator.generate_json.call_args.args[1])
        self.assertEqual(report.experiments[0].verdict, "revise")
        self.assertIn(FAIL["reason"], x.auditor_notes)
        self.assertIn("Two new arms.", auditor.generate_json.call_args.args[1])

    def test_evidence_summary_uses_all_findings_and_gets_one_repair(self):
        fm = dict(id="E-003", title="Original title", links=[
            dict(reported_result="Helped on reading"), dict(reported_result="Unclear on maths")])
        generator, auditor = Mock(), Mock()
        generator.generate_json.side_effect = [dict(summary="Unclear draft."), dict(summary="Rewritten draft.")]
        auditor.generate_json.side_effect = [FAIL, PASS]
        self.assertFalse(summarize_evidence(fm, generator, auditor, STYLE_GUIDE_FILE))
        self.assertEqual(fm["summary"], "Rewritten draft.")
        self.assertEqual(fm["title"], "Original title")
        self.assertIn(FAIL["reason"], generator.generate_json.call_args.args[1])
        self.assertEqual(len(json.loads(auditor.generate_json.call_args.args[1])["reference_findings"]), 2)
        generator.generate_json.side_effect = [dict(summary="Unclear draft.")] * 2
        auditor.generate_json.side_effect = [FAIL, FAIL]
        self.assertIn(FAIL["reason"], summarize_evidence(fm, generator, auditor, STYLE_GUIDE_FILE))
