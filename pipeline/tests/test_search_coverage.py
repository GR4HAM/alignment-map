"""Verify that discovery logs support only the coverage actually observed."""
from datetime import date
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from pipeline.apply_review import checked_draft
from pipeline.guardrail import audit_content_hash
from pipeline.library import Library, digest as checksum
from pipeline.maintenance import main, stage
from pipeline.models import dump_markdown_frontmatter, parse_markdown_frontmatter, validate_question_frontmatter
from pipeline.search_coverage import digest, summary, sync_question_search_coverage


class MemoryLibrary:
    def __init__(self, path):
        self.path = path
        self.state = {}

    def get(self, name, default=None):
        return self.state.get(name, default)

    def put(self, name, value):
        self.state[name] = value


class SearchCoverageTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.lib = MemoryLibrary(Path(temp.name))
        self.q_dir = self.lib.path / "questions"
        self.q_dir.mkdir()
        self.question = {"id": "Q-008", "title": "Agent audit logs"}
        self.arxiv = "Q-008 agent audit logs"
        self.openalex = "OpenAlex " + self.arxiv

    def test_absent_success_omits_summary(self):
        self.lib.put("error:" + self.openalex, "unavailable")
        self.lib.put("success:Q-008 obsolete terms", "2026-03-01T10:00:00+00:00")
        self.assertIsNone(summary(self.lib, self.question))

    def test_summary_lists_actual_sources_and_discloses_partial_coverage(self):
        self.lib.put("success:" + self.arxiv, "2026-03-01T10:00:00+00:00")
        self.lib.put("error:" + self.openalex, "unavailable")
        result = summary(self.lib, self.question)
        self.assertEqual(result["checked"], "2026-03-01")
        self.assertEqual(result["sources"], ["arXiv"])
        self.assertIn("No attempt is logged for 4 of the 6", result["limits"])
        self.assertIn("latest attempt failed for 1 of the 6", result["limits"])
        self.assertIn("full-text review", result["limits"])

    def test_historical_success_is_preserved_when_latest_attempt_fails(self):
        self.lib.put("success:" + self.openalex, "2026-01-03T10:00:00+00:00")
        self.lib.put("error:" + self.openalex, "")
        result = summary(self.lib, self.question)
        self.assertEqual(result["checked"], "2026-01-03")
        self.assertEqual(result["sources"], ["OpenAlex"])
        self.assertIn("latest attempt failed", result["limits"])

    def test_digest_flags_overdue_incomplete_absent_and_rotates_benchmark(self):
        records = {"Q-008": self.question, "X-999": {"id": "X-999", "title": "Example design"}}
        self.lib.put("success:" + self.arxiv, "2026-01-01T10:00:00+00:00")
        entries = []
        digest(self.lib, records, entries, today=date(2026, 4, 3))
        output = "\n".join(entries)
        self.assertIn("Q-008 · Incomplete", output)
        self.assertIn("Q-008 · Literature search overdue", output)
        self.assertIn("X-999 · No successful", output)
        self.assertIn("Quarterly search benchmark", output)
        entries.clear()
        digest(self.lib, records, entries, today=date(2026, 4, 10))
        self.assertNotIn("Quarterly search benchmark", "\n".join(entries))
        digest(self.lib, records, entries, today=date(2026, 7, 1))
        self.assertIn("Quarterly search benchmark", "\n".join(entries))

    def write_question(self, **fields):
        fm = {
            "id": "Q-008",
            "title": "Agent audit logs for oversight?",
            "short_label": "Agent audit logs",
            "summary": "Can reviewers catch hidden failures by inspecting structured agent audit logs?",
            "cluster": "evals-redteaming",
            "status": "open",
            "trust_tier": 1,
            "human_locked": False,
            "related_hypotheses": ["H-001"],
            "last_checked": "2026-03-01",
            **fields,
        }
        body = "## Why this question matters\n\nMatters.\n\n## What would resolve it\n\nEvidence.\n"
        path = self.q_dir / f"{fm['id']}.md"
        path.write_text(dump_markdown_frontmatter(fm, body), encoding="utf-8")
        return fm, body, path

    def sync(self, **kwargs):
        return sync_question_search_coverage(self.lib, self.q_dir, stage=stage, **kwargs)

    def test_stages_unlocked_questions_with_coverage(self):
        _, _, source = self.write_question()
        self.write_question(id="Q-009", trust_tier=2, human_locked=True, verified_by=["reviewer-1"])
        self.write_question(id="Q-010")
        self.lib.put("success:" + self.arxiv, "2026-03-01T10:00:00+00:00")
        self.lib.put("success:Q-009 multi-agent safety evaluations", "2026-03-01T10:00:00+00:00")
        before = {path: path.read_bytes() for path in self.q_dir.glob("*.md")}

        dry_log = []
        self.assertEqual(self.sync(dry_run=True, log=dry_log), ["Q-008"])
        self.assertIn("Would stage", dry_log[0])
        review_dir = self.lib.path / "review"
        self.assertFalse(review_dir.exists())
        self.assertIsNone(self.lib.get("draft:Q-008"))

        self.assertEqual(self.sync(), ["Q-008"])
        self.assertEqual(list(review_dir.iterdir()), [review_dir / source.name])
        self.assertEqual({path: path.read_bytes() for path in self.q_dir.glob("*.md")}, before)
        with patch.dict("pipeline.apply_review.DIRECTORIES", {"Q": self.q_dir}):
            target, original, draft = checked_draft(self.lib, "Q-008")
        self.assertEqual(target, source)
        self.assertEqual(original.encode("utf-8"), before[source])
        fm, _ = parse_markdown_frontmatter(draft)
        self.assertEqual(fm["search_coverage"]["checked"], "2026-03-01")
        self.assertEqual(fm["search_coverage"]["sources"], ["arXiv"])
        self.assertEqual(validate_question_frontmatter(fm, {"H-001"}), [])
        self.assertEqual(self.sync(), [])

        # apply_review keeps its draft on disk. A later search can still produce an update.
        source.write_text(draft, encoding="utf-8")
        self.lib.put("success:" + self.arxiv, "2026-03-02T10:00:00+00:00")
        self.assertEqual(self.sync(), ["Q-008"])
        with patch.dict("pipeline.apply_review.DIRECTORIES", {"Q": self.q_dir}):
            _, new_base, new_draft = checked_draft(self.lib, "Q-008")
        self.assertEqual(new_base, draft)
        self.assertEqual(parse_markdown_frontmatter(new_draft)[0]["search_coverage"]["checked"], "2026-03-02")

    def test_merges_untouched_draft_with_audit_and_body_intact(self):
        source_fm, _, source = self.write_question()
        original = {**source_fm, "_path": source}
        updated = {**source_fm, "summary": "Updated by editorial review."}
        body = "## Staged assessment\n\n  Updated analysis.\n\n"
        updated["ai_audit"] = {"agreement": "agreed", "content_hash": audit_content_hash(updated, body)}
        old_header = dump_markdown_frontmatter(updated, "").partition("\n---\n")[0]
        draft = stage(self.lib, "Q-008", updated, body, original, text=old_header + "\n---\n\n" + body)
        self.lib.put("success:" + self.arxiv, "2026-03-01T10:00:00+00:00")
        self.assertEqual(self.sync(), ["Q-008"])

        fm, after = parse_markdown_frontmatter(draft.read_text(encoding="utf-8"))
        self.assertEqual(after, body)
        self.assertEqual(fm.pop("search_coverage")["checked"], "2026-03-01")
        self.assertEqual(fm, updated)
        self.assertEqual(audit_content_hash(fm, after), fm["ai_audit"]["content_hash"])
        self.assertEqual(self.lib.get("draft:Q-008"), {
            "base": checksum(source.read_bytes()),
            "draft": checksum(draft.read_bytes()),
        })

    def test_skips_drift_manual_edits_and_locked_drafts(self):
        source_fm, source_body, source = self.write_question()
        base = source.read_bytes()
        original = {**source_fm, "_path": source}
        self.lib.put("success:" + self.arxiv, "2026-03-01T10:00:00+00:00")
        for reason in ("manual edits", "source drift", "locked draft"):
            with self.subTest(reason=reason):
                fm = {**source_fm, "human_locked": reason == "locked draft"}
                draft = stage(self.lib, "Q-008", fm, source_body, original)
                if reason == "manual edits":
                    draft.write_text("Manually edited.", encoding="utf-8")
                if reason == "source drift":
                    source.write_bytes(base + b"Working tree edit.\n")
                before = draft.read_bytes()
                stamp = self.lib.get("draft:Q-008")
                self.assertEqual(self.sync(), [])
                self.assertEqual(draft.read_bytes(), before)
                self.assertEqual(self.lib.get("draft:Q-008"), stamp)
                draft.unlink()
                source.write_bytes(base)

    def test_weekly_discovers_all_questions_without_widening_review_or_prioritization(self):
        lib = Library(self.lib.path / "maintenance")
        self.addCleanup(lib.db.close)
        lib.put("last_month", date.today().isoformat()[:7])
        with (
            patch("pipeline.maintenance.Library", return_value=lib),
            patch("pipeline.maintenance.discover") as discover,
            patch("pipeline.maintenance.prioritize") as prioritize,
            patch("pipeline.maintenance.review") as review,
            patch("pipeline.maintenance.recheck_publications"),
        ):
            main(["weekly", "--index-only"])
        targeted = discover.call_args.args[2]
        model_scope = prioritize.call_args.args[1]
        reviewed = {call.args[1]["id"] for call in review.call_args_list}
        for qid in ("Q-008", "Q-009", "Q-010"):
            self.assertIn(qid, targeted)
            self.assertNotIn(qid, model_scope)
            self.assertNotIn(qid, reviewed)


if __name__ == "__main__":
    unittest.main()
