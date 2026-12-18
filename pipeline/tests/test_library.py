"""Offline regression fixtures. No network, model subscriptions or real content writes."""
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from pipeline.backfill import from_record
from pipeline.tests.locked import locked_content
from pipeline.config import (EVIDENCE_DIR, EXPERIMENTS_DIR, HYPOTHESES_DIR, QUESTIONS_DIR,
                             STYLE_GUIDE_FILE)
from pipeline.discovery import arxiv_pages, citations, enqueue, rotate, stub
from pipeline.extraction import batches, extract
from pipeline.guardrail import HumanLockViolation, run_evidence_guardrail
from pipeline.library import Library, key, parse
from pipeline.llm import UsageTracker
from pipeline.maintenance import Deferred, Meter, overlay, process, review, stage
from pipeline.models import (detect_flagged_assessments, load_existing_evidence, load_existing_experiments,
                             load_existing_hypotheses, load_existing_questions)
from pipeline.prior_work import candidates, compare


class Fake:
    model_name = "fixture"
    def __init__(self, respond):
        self.respond = respond
        self.calls = []

    def generate_json(self, system, prompt):
        self.calls.append(prompt)
        if system.startswith("Write the evidence page introduction"):
            return {"summary": "Students learned differently from two teachers who made equally many mistakes."}
        if system.startswith("You are the plain-English editor"):
            return dict(keep=True, what="Teacher errors", why="How students learn", takeaway="Patterns matter")
        return self.respond(prompt)


# Synthetic, with the key comparison beyond both old input caps.
QUOTE = "Random and structured errors at matched accuracy led to different recovery."
HTML = (b'<html><head><title>Weak supervision</title></head><body><h4>Report issue</h4>'
        b'<article class="ltx_document"><h1>Title</h1><h2>1 Methods</h2>' +
        b'<p>A long introduction.</p>' * 5000 +
        b'<h2>Appendix E</h2><h3>E.2 Error structure</h3><p>Weak labels and random noise. ' +
        QUOTE.encode() + b'</p><figcaption>Figure 25 Results</figcaption><figcaption>Figure 26 Dynamics</figcaption>'
        b'</article></body></html>')


def generate(prompt):
    hits = []
    if QUOTE in prompt:
        hits.append(dict(section_id="S0004", section_anchor="E.2", target="H-006", relation="limits_scope",
                         reported_result=QUOTE, implication="Bias type matters even at equal accuracy.",
                         verbatim_quote=QUOTE, design={"control": "random noise"}))
    return {"links": hits, "body_markdown": "## Observation & Limits\n\nSynthetic test."}


class LibraryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.ev = load_existing_evidence(EVIDENCE_DIR)
        cls.hs = load_existing_hypotheses(HYPOTHESES_DIR)
        cls.qs = load_existing_questions(QUESTIONS_DIR)
        cls.xs = load_existing_experiments(EXPERIMENTS_DIR)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.lib = Library(Path(tmp.name))
        self.addCleanup(self.lib.db.close)
        self.source = from_record(self.ev["E-006"])
        self.doc = parse(self.source, self.source.source_url, HTML, "html")
        self.lib.save(self.doc, HTML)

    def test_appendix_retrieved_indexed_and_audited(self):
        self.assertGreater(self.source.full_text.index(QUOTE), 65000)
        self.assertEqual(self.source.title, "Weak supervision")
        for figure in ("Figure 25", "Figure 26"):
            self.assertIn(figure, self.doc.sections[-1].text)
        self.lib.rebuild()
        self.assertIn("E.2", self.lib.search("random weak noise")[0]["heading"])
        a, b = Fake(generate), Fake(lambda _: {"agreement": "agreed"})
        fm, _, _, audit = extract(self.doc, a, b, "E-006", self.hs, STYLE_GUIDE_FILE)
        self.assertEqual(audit.agreement, "agreed")
        self.assertEqual(fm["coverage"]["status"], "section_checked")
        self.assertTrue(fm["links"][0]["finding_id"].startswith("E-006-F"))
        self.assertEqual(fm["links"][0]["design"]["models"], "unknown")
        self.assertEqual(len(a.calls), len(b.calls))
        self.assertGreater(len(b.calls), 3)
        self.assertIn(QUOTE, b.calls[-1])
        self.assertTrue(run_evidence_guardrail(fm, self.source.full_text, self.hs,
                                               self.lib.path / "E-006.md").passed)

    def test_bad_anchor_and_disagreement_block(self):
        def wrong(prompt):
            obj = generate(prompt)
            for link in obj["links"]:
                link["section_id"] = "S0001"
            return obj
        fm, _, _, audit = extract(self.doc, Fake(wrong), Fake(lambda _: {"agreement": "agreed"}),
                                    "E-006", self.hs, STYLE_GUIDE_FILE)
        self.assertEqual(fm["trust_tier"], 0)
        self.assertIn("Unverified", audit.auditor_notes)
        self.assertEqual(extract(self.doc, Fake(generate), Fake(lambda _: {"agreement":"disagreed"}),
                                 "E-006", self.hs, STYLE_GUIDE_FILE)[0]["trust_tier"], 0)

    def test_incomplete_and_version_warnings(self):
        incomplete = HTML.replace(b'<h3>E.2 Error structure</h3>', b'<a href="#A5.SS2">Appendix F</a>')
        doc = parse(self.source, "fixture", incomplete, "html")
        self.assertEqual(doc.status, "partial")
        self.assertIn("Referenced appendix missing: F", doc.warnings)
        with self.assertRaises(ValueError):
            parse(replace(self.source, version="v1"), "fixture",
                  HTML.replace(b"Title", b"arXiv:2312.09390v2"), "html")

    def test_revisions_preserve_history_and_reuse_cache(self):
        with patch("pipeline.library.download", return_value=HTML.replace(b"random noise", b"random alterations")) as get:
            self.lib.retrieve(self.source)
            get.assert_not_called()
            revised = self.lib.retrieve(replace(self.source, version="v2"))
            get.assert_called_once()
            self.assertNotEqual(revised.sha, self.doc.sha)
            self.assertIn("random noise", self.lib.load(key(self.source), self.doc.sha).source.full_text)
            self.assertEqual(self.lib.search("alterations")[0]["label"], "S0004")
            self.assertFalse(self.lib.search("noise"))

    def test_persistent_pages_and_repeated_versions(self):
        hits = [replace(stub(f"2401.{i:05}", "arxiv"), version="v1") for i in range(10)]
        with patch("pipeline.discovery.time.sleep"), patch("pipeline.discovery.f.fetch_arxiv_query",
                side_effect=[hits, OSError("down"), hits[5:]]) as fetch:
            with self.assertRaises(OSError):
                arxiv_pages(self.lib, "query", page_size=10)
            self.assertFalse(self.lib.get("arxiv:query").get("success"))
            arxiv_pages(self.lib, "query", page_size=10)
            self.assertEqual(fetch.call_args.kwargs["start"], 5)
            self.assertTrue(self.lib.get("arxiv:query")["success"])
        self.assertTrue(enqueue(self.lib, replace(hits[0], version="v2")))
        self.assertFalse(enqueue(self.lib, hits[0]))
        self.assertEqual(self.lib.db.execute("SELECT count(*) FROM jobs").fetchone()[0], 10)

    def test_citation_progress_including_non_arxiv(self):
        seeds = list(range(20))
        self.assertIn(19, rotate(self.lib, "seed", seeds, 12) + rotate(self.lib, "seed", seeds, 12))
        root = {"id":"W9", "referenced_works":[f"W{i}" for i in range(37)]}
        page = {"meta":{"next_cursor":"page2"}, "results":[{"doi":"https://doi.org/10.0000/foo",
                                                               "title":"Oversight with human judges"}]}
        with patch("pipeline.discovery.openalex", side_effect=[root,page,page,page]*2) as fetch:
            citations(self.lib, self.source)
            citations(self.lib, self.source)
            self.assertIn("W36", fetch.call_args_list[5].kwargs["filter"])
            self.assertEqual(fetch.call_args.kwargs["cursor"], "page2")
        self.assertEqual(self.lib.db.execute("SELECT count(*) FROM jobs").fetchone()[0], 1)

    def test_interrupted_extraction_resumes_and_stages_only_once(self):
        enqueue(self.lib, self.source)
        job = self.lib.db.execute("SELECT * FROM jobs").fetchone()
        a, b = Fake(generate), Fake(lambda _: {"agreement":"agreed"})
        def process_with(calls):
            meter = Meter(self.lib, UsageTracker(), calls, 20, 1)
            clients = (None, meter.wrap(a, "generator", False), meter.wrap(b, "auditor", False))
            return process(self.lib, job, clients, self.hs, self.ev, set(), [])
        with self.assertRaises(Deferred):
            process_with(2)
        self.assertEqual(process_with(40), "staged")
        self.assertEqual(len(a.calls), len(list(batches(self.doc.sections))) + 1)  # Final summary
        self.assertEqual(process_with(0), "unchanged")
        staged = overlay(self.lib, self.ev, [])
        self.assertEqual(staged["E-006"]["coverage"]["status"], "section_checked")
        self.assertEqual(len(staged), len(self.ev))

    def test_locked_records_and_budget(self):
        with tempfile.TemporaryDirectory() as tmp:
            _, e_dir, _ = locked_content(Path(tmp))
            with self.assertRaises(HumanLockViolation):
                stage(self.lib, "E-002", {}, "", {**self.ev["E-002"], "_path": e_dir / "E-002.md"})
        with self.assertRaises(Deferred):
            Meter(self.lib, UsageTracker(), 10, 0, 1).wrap(Fake(generate), "paid", True).generate_json("", "")

    def test_affected_experiment_on_removed_link(self):
        with patch("pipeline.models._git_output", side_effect=[
                "content/evidence/E-006.md", "content/evidence/E-006.md", "",
                "---\nlinks:\n  - target: H-006\n---\n\nOld"]):
            ids = detect_flagged_assessments(self.lib.path, HYPOTHESES_DIR, QUESTIONS_DIR, self.lib.path,
                                             experiments_dir=EXPERIMENTS_DIR)
        self.assertTrue({"H-006", "Q-002", "X-002"} <= set(ids))

    def test_prior_work_is_advisory_and_idempotent(self):
        x = self.xs["X-002"]
        a = Fake(lambda _: dict(index=0, kind="related", overlap=QUOTE,
                    remaining="Test sycophancy specifically.", recommendation="Potentially redundant"))
        b = Fake(lambda _: {"keep": True})
        models = (None, a, b)
        for _ in range(2):
            review(self.lib, x, self.qs, self.hs, self.ev, models, [])
        self.assertEqual(len(a.calls), 1)
        self.assertEqual(len(b.calls), 1)
        staged = (self.lib.path / "review/X-002.md").read_text()
        self.assertIn("Potentially redundant", staged)
        self.assertIn("status: suggested", staged)
        self.assertIn("E.2 Error structure", staged)
        hits = candidates(self.lib, x, self.qs, self.ev)
        self.assertIsNone(compare(x, hits, a, Fake(lambda _: {"keep": False}), "partial")[0])

    def test_numeric_integrity(self):
        from pipeline.guardrail import verify_verbatim_quotes
        for expected, proposed in [("−0.25", "+0.25"), ("-\n2", "2"), ("−12.4", "12.4"),
                                   ("43.4k", "43 4k"), ("12%", "12"), ("0.1", "0.01"),
                                   ("1.20", "120"), ("<0.05", ">0.05")]:
            quote = {"links": [{"verbatim_quote": f"The effect was {proposed} units."}]}
            self.assertTrue(verify_verbatim_quotes(quote, f"The effect was {expected} units."))

    def test_revision_and_soft_issues(self):
        from pipeline.library import Section
        doc = replace(self.doc, sections=[Section("S0004", "Appendix E.2", QUOTE)])
        client = Fake(generate)
        replies = iter([dict(agreement="agreed_with_caveats", framing_issues=["Minor: budget conflation"]),
                        dict(agreement="agreed_with_caveats", framing_issues=["Minor: improve wording"])])
        fm, _, _, audit = extract(doc, client, Fake(lambda _: next(replies)), "E-006", self.hs, STYLE_GUIDE_FILE)
        self.assertEqual(len(client.calls), 3)  # Original, repair, final summary
        self.assertIn("budget conflation", client.calls[1])
        self.assertIn("improve wording", audit.auditor_notes)
        self.assertEqual(fm["trust_tier"], 1)
        self.assertEqual(fm["coverage"]["warnings"], [])
        client = Fake(generate)
        fm, _, _, audit = extract(doc, client, Fake(lambda _: dict(agreement="disagreed")),
                                   "E-006", self.hs, STYLE_GUIDE_FILE)
        self.assertEqual(len(client.calls), 2)
        self.assertEqual(audit.agreement, "disagreed")
        self.assertEqual(fm["coverage"]["status"], "section_checked")
        self.assertEqual(fm["trust_tier"], 0)

    def test_selection_preserves_results_and_independent_lookup(self):
        selector = Fake(lambda _: {"sections":["S0001"]})
        a, b = Fake(generate), Fake(lambda _: {"agreement":"agreed"})
        fm, _, _, _ = extract(self.doc, a, b, "E-006", self.hs, STYLE_GUIDE_FILE, selector=selector)
        self.assertIn("S0004", fm["coverage"]["checked"])
        self.assertIn("S0002", fm["coverage"]["skipped"])
        self.assertEqual(fm["coverage"]["status"], "selected_sections")
        self.assertIn("S0003 Appendix E", b.calls[0])
        def inspect(prompt):
            request = {} if "Requested context" in prompt else {"inspect_sections": ["S0003"]}
            return dict(agreement="agreed", suggested_revisions=request)
        fm, _, _, _ = extract(self.doc, a, Fake(inspect), "E-006", self.hs, STYLE_GUIDE_FILE,
                               selector=selector)
        self.assertIn("S0003", fm["coverage"]["checked"])

    def test_sig_changes_only_rescreen_relevant_decisions(self):
        from pipeline.queueing import prioritize
        src = replace(stub("2408.12345", "targeted"), title="Weak supervision sycophancy")
        enqueue(self.lib, src, 2)
        for i in range(10):
            enqueue(self.lib, stub(f"2308.{i:05}", "arxiv"), 4)
        scope = {"X-002": self.xs["X-002"]}
        prioritize(self.lib, scope, 3)
        self.assertEqual(self.lib.db.execute("SELECT COUNT(*) FROM jobs WHERE status='pending'").fetchone()[0], 3)
        row = self.lib.db.execute("SELECT * FROM jobs WHERE source=?", (key(src),)).fetchone()
        self.assertEqual(row["rank"], 0)
        self.lib.put("screen:" + key(src), self.lib.get("match:" + key(src))["signature"])
        self.lib.db.execute("UPDATE jobs SET status='screened' WHERE source=?", (key(src),))
        prioritize(self.lib, {**scope, "H-015":self.hs["H-015"]}, 3)
        status = lambda: self.lib.db.execute("SELECT status FROM jobs WHERE source=?", (key(src),)).fetchone()[0]
        self.assertEqual(status(), "screened")
        prioritize(self.lib, {"X-002": {**scope["X-002"], "_body":"A new control"}}, 3)
        self.assertEqual(status(), "pending")

    def test_cached_query_variants(self):
        from pipeline.discovery import expand_queries, short_terms
        x = self.xs["X-002"]
        f = Fake(lambda _: {"queries":["asymmetric supervision","weak teachers","structured noise"]})
        self.assertTrue(expand_queries(self.lib, x, f))
        self.assertFalse(expand_queries(self.lib, x, f))
        variants = short_terms(x, self.lib)
        self.assertIn("asymmetric supervision", variants)
        self.assertTrue(all(len(q.split()) <= 3 for q in variants))
        self.assertTrue(expand_queries(self.lib, {**x, "_body":"Updated design"}, f))
        self.assertEqual(len(f.calls), 2)

    def test_no_novelty_and_no_abstract_only_decisions(self):
        x = self.xs["X-002"]
        hits = candidates(self.lib, x, self.qs, self.ev)
        draft = dict(index=0, kind="direct", overlap=QUOTE, remaining="No prior study exists",
                     recommendation="replicate")
        a = Fake(lambda _: draft)
        b = Fake(lambda _: {"keep":True})
        self.assertIsNone(compare(x, hits, a, b, "")[0])
        draft["remaining"] = "Test more interventions"
        hits[0]["coverage"] = "abstract_only"
        self.assertIsNone(compare(x, hits, a, b, "")[0])
        self.assertEqual(b.calls, [])

    def test_manual_edits_are_never_overwritten(self):
        x = self.xs["X-002"]
        fm = {k:v for k,v in x.items() if not k.startswith("_")}
        file = stage(self.lib, x["id"], fm, x["_body"], x)
        file.write_text("manual edit")
        with self.assertRaises(ValueError):
            stage(self.lib, x["id"], fm, "other draft", x)
        self.assertEqual(file.read_text(), "manual edit")

    def test_shared_editorial_commands_stage_without_publishing(self):
        from types import SimpleNamespace
        from pipeline.maintenance import propose_records
        from pipeline.llm import MockLLMClient
        from pipeline.apply_review import checked_draft
        from pipeline.models import HypothesisSignal, append_hypothesis_signals
        args = SimpleNamespace(period="discover-gaps", queue_only=True, cluster="scalable-oversight",
                               min_signals=1)
        models = [MockLLMClient(name, name) for name in ("triage","generator","auditor")]
        propose_records(self.lib, args, models, self.hs, self.qs, self.xs, self.ev, [])
        folder = self.lib.path / "review"
        self.assertTrue(list(folder.glob("Q-*.md")))
        self.assertFalse(list(folder.glob("X-*.md")))
        self.assertTrue(list((self.lib.path / "held").glob("X-*.md")))
        args.period = "propose-hypotheses"
        signal = HypothesisSignal("Evaluate coding assistants", "fixture", "A test", "https://example.org",
                                  "inbox", "Subtle changes in evaluation harnesses", "2026-12-17")
        append_hypothesis_signals(self.lib.path / "signals.jsonl", [signal])
        with patch("pipeline.maintenance.PROPOSED_HYPOTHESES_FILE", self.lib.path / "missing"):
            for _ in range(2):
                propose_records(self.lib, args, models, self.hs, self.qs, self.xs, self.ev, [])
        self.assertEqual(len(list(folder.glob("H-*.md"))), 1)
        for draft in folder.glob("*.md"):
            target, original, text = checked_draft(self.lib, draft.stem)
            self.assertFalse(target.exists())
            self.assertEqual(original, "")
            self.assertIn(draft.stem, text)

    def test_authoritative_versions_and_anchor_provenance(self):
        from pipeline.discovery import check_versions, openalex_search
        source = replace(self.source, version="v3")
        with patch("pipeline.discovery.f._http_get", return_value=""), patch(
                "pipeline.discovery.f._parse_arxiv_atom", return_value=[source]):
            check_versions(self.lib, [source.arxiv_id])
        row = self.lib.db.execute("SELECT * FROM jobs").fetchone()
        self.assertEqual(json.loads(row["metadata"])["version"], "v3")
        with patch("pipeline.discovery.openalex", return_value={"results":[{
                "title":"Important finding", "doi":"https://doi.org/10.0000/foo",
                "abstract_inverted_index":{"test":[0],"abstract":[1]}}]}):
            openalex_search(self.lib, "X-002 correlated noise", "correlated noise")
        self.assertEqual(self.lib.db.execute("SELECT record FROM anchors").fetchone()[0], "X-002")
        self.assertEqual(self.lib.get("oa-leads:X-002 correlated noise")[0]["coverage"], "abstract_only")

    def test_prior_work_receives_entire_cost_table(self):
        source = from_record(self.ev["E-002"])
        raw = b"<h1>Debate</h1><h2>Appendix K Compute Accounting</h2><p>Table 14</p>" + (
            b"Description of each experimental condition. " * 37 +
            b"<p>Opening-only debate 43.4k tokens. Full debate 89.9k tokens.</p>")
        self.lib.save(parse(source, source.source_url, raw, "html"), raw)
        evidence = candidates(self.lib, self.xs["X-001"], self.qs, self.ev)
        self.assertTrue(any("43.4k" in h["excerpt"] and "89.9k" in h["excerpt"] for h in evidence))

    def test_large_auditor_requests_are_batched_and_veto_is_preserved(self):
        from pipeline.extraction import audit_batch
        from pipeline.library import Section
        sections = [Section("S0001", "Method", "early " * 3900),
                    Section("S0002", "Later", "later " * 3800),
                    Section("S0004", "Observation", QUOTE)]
        doc = replace(self.doc, sections=sections)
        def respond(prompt):
            if "Requested context" not in prompt:
                return dict(agreement="agreed", suggested_revisions={"inspect_sections":["S0001","S0002"]})
            return dict(agreement="disagreed" if "later later" in prompt else "agreed")
        auditor = Fake(respond)
        def draft(_):
            return generate(QUOTE), "", []
        result = audit_batch(doc, replace(self.source,full_text=QUOTE), "", {"S0004":sections[2]},
                             draft, auditor, STYLE_GUIDE_FILE)
        self.assertIn("rejected", str(result[4]))
        self.assertEqual(len(auditor.calls), 5)
        self.assertFalse(any("early early" in p and "later later" in p for p in auditor.calls))

    def test_selective_veto_stops_after_repair(self):
        selector = Fake(lambda _: {"sections":["S0001", "S0002", "S0004"]})
        a, b = Fake(generate), Fake(lambda _: {"agreement":"disagreed"})
        fm, _, _, audit = extract(self.doc, a, b, "E-006", self.hs, STYLE_GUIDE_FILE, selector=selector)
        self.assertEqual(len(a.calls), 2)
        self.assertEqual(audit.agreement, "disagreed")
        self.assertEqual(fm["trust_tier"], 0)
        self.assertIn("S0004", fm["coverage"]["skipped"])
        self.assertEqual(fm["coverage"]["status"], "full_text")
