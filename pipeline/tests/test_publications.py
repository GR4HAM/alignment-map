"""Regression coverage for review-only publication reconciliation."""
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

from pipeline.agents import run_generator
from pipeline.config import STYLE_GUIDE_FILE
from pipeline.library import Library
from pipeline.models import CandidateSource
from pipeline.pr_bot import write_weekly_digest
from pipeline.publications import (
    PAPER_STATE,
    check_intake_publication,
    classify_non_venue_status,
    read_arxiv,
    recheck_publications,
    resolve_intake_publication,
)

PAPER = {
    "title": "Paper about effects",
    "authors": ["First Author", "Second Person"],
    "source_url": "https://arxiv.org/abs/2502.01234",
    "arxiv_id": "2502.01234",
    "year": 2025,
    "publication_status": "preprint",
    "coverage": {"version": "v1"},
    "links": [{"target": "H-001", "human_locked": True}],
}
ARXIV = {"2502.01234": {"version": "v3"}}


def work(url, *, doi=None, authors=None, venue_type="conference"):
    return {
        "title": PAPER["title"],
        "publication_year": 2026,
        "type": "article",
        "doi": doi,
        "authorships": [{"author": {"display_name": name}} for name in (authors or PAPER["authors"])],
        "primary_location": {
            "landing_page_url": url,
            "source": {"display_name": "Main Proceedings", "type": venue_type},
        },
    }


class PublicationTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.lib = Library(Path(directory.name))
        self.addCleanup(self.lib.db.close)

    def test_atom_extracts_publication_metadata_and_version(self):
        feed = """<feed xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom">
          <entry><id>https://arxiv.org/abs/2502.01234v3</id><title>Paper about effects</title>
          <arxiv:doi>https://doi.org/10.1234/ABCD</arxiv:doi>
          <arxiv:journal_ref>Main Proceedings</arxiv:journal_ref></entry></feed>"""
        with patch("pipeline.publications.fetcher._http_get", return_value=feed):
            data = read_arxiv(["2502.01234"])["2502.01234"]
        self.assertEqual(data["doi"], "10.1234/abcd")
        self.assertEqual(data["version"], "v3")
        self.assertEqual(data["journal_ref"], "Main Proceedings")

    def test_one_proceedings_match_is_reported_with_versions_and_lock(self):
        result = work("https://proceedings.mlr.press/v300/paper.html", venue_type="ebook platform")
        with patch("pipeline.publications.read_arxiv", return_value=ARXIV), patch(
            "pipeline.publications.openalex", return_value={"results": [result]}
        ):
            recheck_publications(self.lib, {"E-001": PAPER}, [], force=True)
        report = (self.lib.path / "publications.md").read_text()
        self.assertIn("Publication match for review", report)
        self.assertIn("Assessed version v1. Latest arXiv version v3", report)
        self.assertIn("Human-locked", report)
        self.assertIn("H-001", report)
        self.assertIn("proceedings.mlr.press", report)
        self.assertEqual(PAPER["publication_status"], "preprint")

    def test_bare_preprint_and_unverified_journal_reference(self):
        preprint = work(PAPER["source_url"], doi="https://doi.org/10.48550/arXiv.2502.01234")
        with patch("pipeline.publications.read_arxiv", return_value={
            "2502.01234": {"journal_ref": "An unverified claim in author metadata"}
        }), patch("pipeline.publications.openalex", return_value={"results": [preprint]}):
            recheck_publications(self.lib, {"E-001": PAPER}, [], force=True)
        row = self.lib.get(PAPER_STATE + "E-001")
        self.assertEqual(row["candidates"], [])
        self.assertEqual(row["result"], "Ambiguous publication lead")

    def test_explicit_doi_links_a_renamed_article(self):
        arxiv = {"2502.01234": {"doi": "10.1234/paper"}}
        article = work("https://journal.example/articles/paper", doi="10.1234/paper", venue_type="journal")
        article["title"] = "The published paper with a different title"
        with patch("pipeline.publications.read_arxiv", return_value=arxiv), patch(
            "pipeline.publications.openalex", side_effect=[article, {"results": []}]
        ):
            recheck_publications(self.lib, {"E-001": PAPER}, [])
        row = self.lib.get(PAPER_STATE + "E-001")
        self.assertEqual(row["result"], "Publication match for review")
        self.assertIn("DOI matches", row["candidates"][0]["reason"])

    def test_competing_venues_are_ambiguous(self):
        results = [work("https://conference.example/a"), work("https://conference.example/b")]
        with patch("pipeline.publications.read_arxiv", return_value=ARXIV), patch(
            "pipeline.publications.openalex", return_value={"results": results}
        ):
            recheck_publications(self.lib, {"E-001": PAPER}, [])
        self.assertEqual(self.lib.get(PAPER_STATE + "E-001")["result"], "Ambiguous publication lead")

    def test_partial_identity_is_ambiguous(self):
        other = work("https://conference.example/a", authors=["Different Author"])
        with patch("pipeline.publications.read_arxiv", return_value=ARXIV), patch(
            "pipeline.publications.openalex", return_value={"results": [other]}
        ):
            recheck_publications(self.lib, {"E-001": PAPER}, [])
        self.assertEqual(self.lib.get(PAPER_STATE + "E-001")["result"], "Ambiguous publication lead")

    def test_online_cadence_and_offline_cache(self):
        evidence = {"E-001": PAPER, "E-002": dict(PAPER, year=2020)}
        with patch("pipeline.publications.read_arxiv", return_value=ARXIV), patch(
            "pipeline.publications.openalex", return_value={"results": []}
        ) as lookup:
            recheck_publications(self.lib, evidence, [], offline=True, force=True, today=date(2026, 1, 1))
            self.assertEqual(lookup.call_count, 0)
            recheck_publications(self.lib, evidence, [], today=date(2026, 1, 1))
            self.assertEqual(lookup.call_count, 2)
            recheck_publications(self.lib, evidence, [], today=date(2026, 2, 1))
            self.assertEqual(lookup.call_count, 3)
            recheck_publications(self.lib, evidence, [], today=date(2026, 4, 1))
            self.assertEqual(lookup.call_count, 5)
            recheck_publications(self.lib, evidence, [], offline=True, force=True, today=date(2026, 5, 1))
            self.assertEqual(lookup.call_count, 5)
        self.assertIn("2026-04-01", (self.lib.path / "publications.md").read_text())

    def test_intake_reports_once_without_mutating_source(self):
        from pipeline.backfill import from_record

        source = from_record(PAPER)
        log = []
        with patch("pipeline.publications.load_existing_evidence", return_value={}), patch(
            "pipeline.publications.read_arxiv", return_value=ARXIV
        ), patch("pipeline.publications.openalex", return_value={"results": []}) as lookup:
            check_intake_publication(self.lib, source, log, offline=True)
            check_intake_publication(self.lib, source, log)
            check_intake_publication(self.lib, source, log)
        self.assertEqual(lookup.call_count, 1)
        self.assertEqual(len(log), 1)
        self.assertEqual(source.source_url, PAPER["source_url"])
        self.assertEqual(source.arxiv_id, PAPER["arxiv_id"])

    def test_intake_resolution_confirmed_venue_sets_peer_reviewed_and_metadata(self):
        from pipeline.backfill import from_record

        source = from_record(PAPER)
        venue_work = work("https://proceedings.mlr.press/v300/paper.html", doi="10.1234/conf", venue_type="conference")
        with patch("pipeline.publications.load_existing_evidence", return_value={}), patch(
            "pipeline.publications.read_arxiv", return_value=ARXIV
        ), patch("pipeline.publications.openalex", return_value={"results": [venue_work]}):
            res = resolve_intake_publication(source, lib=self.lib, log=[], today=date(2026, 12, 18))
        self.assertEqual(res["publication_status"], "peer_reviewed")
        self.assertFalse(res["ambiguous"])
        self.assertEqual(
            res["publication"],
            {
                "venue": "Main Proceedings",
                "year": 2026,
                "url": "https://proceedings.mlr.press/v300/paper.html",
                "checked": "2026-12-18",
                "doi": "10.1234/conf",
            },
        )

    def test_intake_resolution_no_venue_classifies_preprint_blog_and_unpublished(self):
        arxiv_src = CandidateSource(
            "arxiv:2502.01234", "Preprint Study", ["A. Author"], 2025,
            "https://arxiv.org/abs/2502.01234", "", "", "2502.01234", "arxiv",
        )
        blog_src = CandidateSource(
            "url:af", "Alignment Forum Post", ["A. Author"], 2025,
            "https://www.alignmentforum.org/posts/abc/example", "", "", None, "rss",
        )
        unpub_src = CandidateSource(
            "url:doc", "Working Draft", ["A. Author"], 2025,
            "https://docs.google.com/document/d/example", "", "", None, "unpublished",
        )
        self.assertEqual(classify_non_venue_status(arxiv_src), "preprint")
        self.assertEqual(classify_non_venue_status(blog_src), "blog_post")
        self.assertEqual(classify_non_venue_status(unpub_src), "unpublished")
        with patch("pipeline.publications.read_arxiv", return_value=ARXIV), patch(
            "pipeline.publications.openalex", return_value={"results": []}
        ):
            self.assertEqual(resolve_intake_publication(arxiv_src)["publication_status"], "preprint")
            self.assertEqual(resolve_intake_publication(blog_src)["publication_status"], "blog_post")
            self.assertEqual(resolve_intake_publication(unpub_src)["publication_status"], "unpublished")

    def test_intake_resolution_failed_lookup_returns_unknown(self):
        from pipeline.backfill import from_record

        source = from_record(PAPER)
        with patch("pipeline.publications.read_arxiv", side_effect=OSError("offline")), patch(
            "pipeline.publications.openalex", side_effect=OSError("offline")
        ):
            res = resolve_intake_publication(source)
        self.assertEqual(res["publication_status"], "unknown")
        self.assertIsNone(res["publication"])
        self.assertFalse(res["ambiguous"])

    def test_intake_resolution_ambiguous_match_stays_non_peer_reviewed_and_flags_digest(self):
        from pipeline.backfill import from_record

        source = from_record(PAPER)
        competing = [work("https://conference.example/a"), work("https://conference.example/b")]
        with patch("pipeline.publications.read_arxiv", return_value=ARXIV), patch(
            "pipeline.publications.openalex", return_value={"results": competing}
        ):
            res = resolve_intake_publication(source)
        self.assertEqual(res["publication_status"], "preprint")
        self.assertIsNone(res["publication"])
        self.assertTrue(res["ambiguous"])
        digest_path = write_weekly_digest(
            [],
            run_date="2026-12-18",
            digests_dir=self.lib.path / "digests",
            ambiguous_publications=[
                {
                    "evidence_id": "E-099",
                    "title": source.title,
                    "source_url": source.source_url,
                    "note": res["note"],
                    "candidates": res["candidates"],
                }
            ],
        )
        digest_text = digest_path.read_text(encoding="utf-8")
        self.assertIn("Ambiguous Publication Matches", digest_text)
        self.assertIn("E-099", digest_text)
        self.assertIn("Main Proceedings", digest_text)

    def test_generator_ignores_model_publication_status_and_uses_lookup(self):
        class ModelTryingToClaimPeerReview:
            model_name = "fake-gen"

            def generate_json(self, system_prompt, user_prompt):
                return {
                    "evidence_type": "empirical_study",
                    "publication_status": "peer_reviewed",
                    "baseline_quality": "matched_baseline",
                    "replication_status": "single_study",
                    "links": [
                        {
                            "target": "H-001",
                            "relation": "supports",
                            "applicability": "partial",
                            "scope_limit": "Uses AI judges rather than human judges.",
                            "design": {"benchmark": "QuALITY", "judge_type": "llm", "task_family": "qa"},
                            "section_anchor": "Abstract",
                            "verbatim_quote": "Sample verbatim quote from abstract.",
                            "reported_result": "Debate helped weak judges on reading comprehension.",
                            "implication": "Supports H-001 in extractive settings.",
                        }
                    ],
                    "body_markdown": "## Study design\n\nTest.\n\n## Observation & Limits\n\nLimits.",
                }

        candidate = CandidateSource(
            "arxiv:2502.01234", "Paper about effects", ["First Author"], 2025,
            "https://arxiv.org/abs/2502.01234", "Abstract", "Sample verbatim quote from abstract.", "2502.01234",
        )
        hypotheses = {"H-001": {"title": "Debate helps", "cluster": "scalable-oversight", "status": "active"}}
        fm_no_lookup, _, _ = run_generator(
            ModelTryingToClaimPeerReview(), candidate, "E-099", hypotheses, STYLE_GUIDE_FILE
        )
        self.assertEqual(fm_no_lookup["publication_status"], "unknown")
        self.assertNotIn("publication", fm_no_lookup)
        self.assertEqual(fm_no_lookup["links"][0]["applicability"], "partial")
        self.assertEqual(fm_no_lookup["links"][0]["design"]["benchmark"], "QuALITY")
        self.assertTrue(fm_no_lookup["links"][0]["finding_id"].startswith("E-099-F"))

        confirmed = {
            "publication_status": "peer_reviewed",
            "publication": {
                "venue": "NeurIPS",
                "year": 2025,
                "url": "https://proceedings.neurips.cc/paper/2025",
                "checked": "2026-12-18",
            },
        }
        fm_confirmed, _, _ = run_generator(
            ModelTryingToClaimPeerReview(), candidate, "E-099", hypotheses, STYLE_GUIDE_FILE,
            publication_info=confirmed,
        )
        self.assertEqual(fm_confirmed["publication_status"], "peer_reviewed")
        self.assertEqual(fm_confirmed["publication"]["venue"], "NeurIPS")

    def test_unresolved_unknown_record_rechecks_monthly(self):
        evidence = {"E-002": dict(PAPER, year=2020, publication_status="unknown")}
        with patch("pipeline.publications.read_arxiv", return_value=ARXIV), patch(
            "pipeline.publications.openalex", return_value={"results": []}
        ) as lookup:
            recheck_publications(self.lib, evidence, [], today=date(2026, 1, 1))
            self.assertEqual(lookup.call_count, 1)
            recheck_publications(self.lib, evidence, [], today=date(2026, 2, 1))
            self.assertEqual(lookup.call_count, 2)


if __name__ == "__main__":
    unittest.main()
