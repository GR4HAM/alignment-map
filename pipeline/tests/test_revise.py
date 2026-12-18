"""Draft edits are built from mocked model answers. No login, network, or content writes required."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pipeline import apply_review, revise
from pipeline.discovery import stub
from pipeline.library import Library, parse

EVIDENCE = """---
id: E-007
title: Critique study
summary: Reviewers used AI feedback to look for mistakes in summaries.
citation: A et al., 2022
authors: [A]
year: 2022
source_url: https://arxiv.org/abs/2206.05802
arxiv_id: "2206.05802"
evidence_type: empirical_study
publication_status: preprint
baseline_quality: basic_baseline
replication_status: single_study
trust_tier: 1
human_locked: false
links:
  - target: H-008
    relation: supports
    section_anchor: Section 3
    reported_result: Critiques helped 45% of the time.
    implication: Critiques help people judge.
    edge_tier: EDGE
last_checked: "2026-12-01"
---

## Study design

Humans judged summaries.

## Observation & Limits

Critiques helped humans.
"""
HYPOTHESIS = """---
id: H-008
title: Critiques help human evaluators
short_label: Critiques help
cluster: scalable-oversight
status: active
trust_tier: 1
human_locked: false
decision_summary: Should teams use critiques when judging?
last_checked: "2026-12-01"
---

## Decision affected

Whether to use single critiques.

## Scope and dependencies

Humans only.

## Current assessment

People find flaws in technical answers.
"""


class ReviseTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        self.dirs = {k: root / k for k in "EHQX"}
        for path in self.dirs.values():
            path.mkdir()
        self.write("E-007", EVIDENCE.replace("EDGE", "1\n    human_locked: false"))
        self.write("H-008", HYPOTHESIS)
        self.lib = Library(root / "library")
        self.addCleanup(self.lib.db.close)
        source = stub("2206.05802", "backfill")
        html = ("<h1>Critique study</h1><p>" + "Intro " * 400 + "</p><h2>Appendix E</h2><p>Comparison gains "
                "were within noise for 5 humans.</p>").encode()
        self.doc = parse(source, source.source_url, html, "html")
        self.lib.save(self.doc, html)
        self.review("E-007", "H-008")
        for module in (revise, apply_review):
            p = patch.object(module, "DIRECTORIES", self.dirs)
            p.start()
            self.addCleanup(p.stop)
        for p in (patch("pipeline.revise.Library", return_value=self.lib),
                  patch("pipeline.apply_review.Library", return_value=self.lib), patch("builtins.print")):
            p.start()
            self.addCleanup(p.stop)

    def write(self, rid, text):
        (self.dirs[rid[0]] / (rid + ".md")).write_text(text)

    def read(self, rid):
        return (self.dirs[rid[0]] / (rid + ".md")).read_text()

    def review(self, *records):
        folder = self.lib.path / "supervision"
        folder.mkdir(exist_ok=True)
        findings = [dict(record=r, section_id="S0002", quote="Comparison gains were within noise",
                         issue="Omitted", replacement="Gains were within noise.") for r in records]
        (folder / ("E-007-" + "a" * 16 + ".json")).write_text(json.dumps(dict(
            model="claude-opus-5-5", source="arxiv:2206.05802", sha256=self.doc.sha,
            reviewed="2026-12-17T00:00:00", review=dict(findings=findings))))

    def edit(self, field, old, new, finding="E-007-aaaaaa#1", decision=False):
        return dict(findings=[finding], priority="high", field=field, old=old, new=new, reason="Why",
                    needs_decision=decision)

    def revise(self, edits, *argv, rid="E-007"):
        with patch("pipeline.revise.invoke", return_value=dict(edits=edits, skipped=[])) as call:
            revise.main([rid, *argv])
        path = self.lib.path / "revisions" / (rid + ".json")
        return (json.loads(path.read_text()) if path.exists() else None), call

    def apply(self, rid):
        with patch("sys.argv", ["apply_review", rid, "--apply"]):
            apply_review.main()

    def test_draft_choice_and_apply(self):
        before = self.read("E-007")
        edits = [self.edit("body", "Critiques helped humans.", "Critiques helped humans. Gains were within noise."),
                 self.edit("links.0.relation", "", "inconclusive")]
        revision, _ = self.revise(edits)
        draft = self.lib.path / "review" / "E-007.md"
        self.assertIn("within noise", draft.read_text())
        from pipeline.models import parse_markdown_frontmatter
        self.assertEqual(parse_markdown_frontmatter(draft.read_text())[0].get("ai_audit"),
                         parse_markdown_frontmatter(before)[0].get("ai_audit"))
        self.assertIn("relation: supports", draft.read_text())
        self.assertTrue(revision["edits"][1]["decision"])
        # Unchanged inputs and editor choices never call the model again.
        _, call = self.revise([])
        call.assert_not_called()
        _, call = self.revise([], "--take", "2", "--drop", "1")
        call.assert_not_called()
        self.assertNotIn("within noise", draft.read_text())
        self.assertIn("relation: inconclusive", draft.read_text())
        self.assertEqual(self.read("E-007"), before)
        self.apply("E-007")
        self.assertIn("relation: inconclusive", self.read("E-007"))
        # A handled finding does not come back after the record changes.
        _, call = self.revise(edits)
        call.assert_not_called()

    def test_undecided_edits_survive_apply(self):
        edits = [self.edit("body", "Critiques helped humans.", "Critiques helped humans. Gains were within noise."),
                 self.edit("links.0.relation", "", "inconclusive")]
        self.revise(edits)
        self.apply("E-007")
        self.assertIn("relation: supports", self.read("E-007"))
        self.assertIn("not in draft", (self.lib.path / "revisions" / "report.md").read_text())
        # New findings must not replace edits that still await a decision.
        folder = self.lib.path / "supervision"
        path = next(folder.glob("*.json"))
        path.rename(folder / ("E-007-" + "b" * 16 + ".json"))
        revision, call = self.revise([])
        call.assert_not_called()
        self.assertEqual([bool(e.get("applied")) for e in revision["edits"]], [True, False])
        with self.assertRaises(SystemExit), patch("sys.stderr"):
            revise.main(["E-007", "--take", "1"])
        self.revise([], "--take", "2")
        self.apply("E-007")
        self.assertIn("relation: inconclusive", self.read("E-007"))
        self.assertEqual(self.read("E-007").count("within noise"), 1)

    def test_ungrounded_edits_stay_out(self):
        bad = [self.edit("body", "Critiques helped humans.", "Critiques helped 99% of humans."),
               self.edit("body", "Not in the record.", "x"),
               self.edit("links.0.implication", "", "See `E-999`."),
               self.edit("links.0.reported_result", "", "Gains were within noise.")]
        revision, call = self.revise(bad)
        self.assertEqual(call.call_count, 2)
        self.assertEqual([bool(e["problem"]) for e in revision["edits"]], [True, True, True, False])
        draft = (self.lib.path / "review" / "E-007.md").read_text()
        self.assertNotIn("99%", draft)
        self.assertNotIn("E-999", draft)
        with self.assertRaises(SystemExit), patch("sys.stderr"):
            revise.main(["E-007", "--take", "1"])

    def test_unclear_introduction_is_rechecked_then_excluded(self):
        edit = self.edit("summary", "", "Assessment of multi-turn ablations.")
        def answer(prompt, schema, reviewer, model):
            if "keep" in schema["properties"]:
                return dict(keep=False, reason="Explain what is compared.")
            return dict(edits=[edit.copy()], skipped=[])
        with patch("pipeline.revise.invoke", side_effect=answer) as call:
            revise.main(["E-007"])
        self.assertEqual(call.call_count, 4)
        self.assertIn("Explain what is compared", call.call_args_list[2].args[0])
        self.assertFalse((self.lib.path / "review" / "E-007.md").exists())

    def test_locked_record_is_advice_only(self):
        self.write("E-007", EVIDENCE.replace("EDGE", "2\n    human_locked: true\n    verified_by: [someone]"))
        revision, _ = self.revise([self.edit("body", "Critiques helped humans.", "Gains were within noise.")])
        self.assertIn("Advice only", revision["note"])
        self.assertFalse((self.lib.path / "review" / "E-007.md").exists())
        self.assertIn("advice only", (self.lib.path / "revisions" / "report.md").read_text())

    def test_hypothesis_scope_needs_a_decision_and_header_is_kept(self):
        item = "E-007-aaaaaa#2"
        revision, _ = self.revise([
            self.edit("body", "single critiques", "several critiques", item),
            self.edit("body", "in technical answers", "in summaries (`E-007`)", item)], rid="H-008")
        self.assertEqual([e["decision"] for e in revision["edits"]], [True, False])
        draft = (self.lib.path / "review" / "H-008.md").read_text()
        self.assertEqual(draft, HYPOTHESIS.replace("in technical answers", "in summaries (`E-007`)"))

    def test_lighter_default_models_and_cross_model_reuse(self):
        edits = [self.edit("body", "Critiques helped humans.", "Critiques helped humans. Gains were within noise.")]
        revision, call = self.revise(edits)
        self.assertEqual(revision["model"], "gpt-6-sol")
        self.assertEqual(call.call_args.kwargs["model"], "gpt-6-sol")
        # Switching reviewer does not redraft unchanged inputs already drafted by another model.
        _, call = self.revise(edits, "--reviewer", "claude")
        call.assert_not_called()
        # Explicit --model forces redrafting with the requested model.
        revision, call = self.revise(edits, "--reviewer", "claude", "--model", "claude-opus-5-5")
        self.assertEqual(call.call_count, 1)
        self.assertEqual(revision["model"], "claude-opus-5-5")
        # Default Claude editor uses Sonnet on a fresh record.
        item = "E-007-aaaaaa#2"
        revision, call = self.revise(
            [self.edit("body", "in technical answers", "in summaries (`E-007`)", item)],
            "--reviewer", "claude", rid="H-008",
        )
        self.assertEqual(revision["model"], "claude-sonnet-5-5")
        self.assertEqual(call.call_args.kwargs["model"], "claude-sonnet-5-5")


if __name__ == "__main__":
    unittest.main()
