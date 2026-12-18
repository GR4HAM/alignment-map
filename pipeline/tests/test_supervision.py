"""Codex and Claude runs are mocked here. No login, network, or content writes required."""
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from pipeline.discovery import enqueue, stub
from pipeline.library import Library, key, parse
from pipeline.supervision import invoke, review_schema, payload, supervise, validate


class SupervisionTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.lib = Library(Path(folder.name))
        self.addCleanup(self.lib.db.close)
        self.source = stub("2312.09390", "backfill")
        self.quote = "The difference was −0.25 units."
        html = ("<h1>Oversight</h1><p>" + "Intro " * 12000 +
                "</p><h2>Appendix E.2</h2><p>" + self.quote + "</p>").encode()
        self.doc = parse(self.source, self.source.source_url, html, "html")
        self.lib.save(self.doc, html)
        self.ev = {"E-006":dict(id="E-006", arxiv_id=self.source.arxiv_id,
                                source_url=self.source.source_url, authors=["A"], year=2023,
                                title="Oversight", human_locked=True, links=[{"target":"H-006"}])}
        self.records = {"H-006":dict(id="H-006", title="Weak supervision")}
        self.review = dict(verdict="corrections_proposed", summary="Compare the controls.",
                           uncertainties=[], pipeline_suggestion="",
                           findings=[dict(record="H-006", section_id="S0002", quote=self.quote,
                                          issue="Sign reversed.", replacement="A decrease.")])
        enqueue(self.lib, self.source)
        self.lib.db.execute("UPDATE jobs SET status='held'")

    def test_codex_command(self):
        def run(cmd, **kwargs):
            self.assertEqual(cmd[:4], ["codex", "exec", "--model", "gpt-6-astra"])
            self.assertEqual(cmd[cmd.index("--sandbox")+1], "read-only")
            self.assertIn("--ephemeral", cmd)
            self.assertNotIn("OPENAI_API_KEY", kwargs["env"])
            self.assertEqual(kwargs["input"], "test")
            self.assertEqual(cmd[-1], "-")
            schema = json.loads(Path(cmd[cmd.index("--output-schema")+1]).read_text())
            fields = schema["properties"]["findings"]["items"]["properties"]
            self.assertEqual(fields["record"]["enum"], ["E-006","H-006"])
            self.assertIn("S0002", fields["section_id"]["enum"])
            Path(cmd[cmd.index("--output-last-message")+1]).write_text(json.dumps(self.review))
            return subprocess.CompletedProcess(cmd, 0)
        data = payload(self.doc, self.ev["E-006"], None, self.records, {})
        with patch("pipeline.supervision.subprocess.run", side_effect=run):
            self.assertEqual(invoke("test", review_schema(data)), self.review)

    def test_claude_command(self):
        data = payload(self.doc, self.ev["E-006"], None, self.records, {})
        schema = review_schema(data)
        reply = dict(is_error=False, structured_output=self.review, modelUsage={"claude-opus-5-5": {}})

        def run(cmd, **kwargs):
            self.assertEqual(cmd[:4], ["claude", "-p", "--model", "claude-opus-5-5"])
            self.assertEqual(cmd[cmd.index("--tools")+1], "")
            self.assertIn("--safe-mode", cmd)
            self.assertIn("--no-session-persistence", cmd)
            self.assertNotIn("ANTHROPIC_API_KEY", kwargs["env"])
            self.assertEqual(kwargs["input"], "test")
            self.assertEqual(json.loads(cmd[cmd.index("--json-schema")+1]), schema)
            return subprocess.CompletedProcess(cmd, code, json.dumps(reply), "")
        code = 0
        with patch("pipeline.supervision.subprocess.run", side_effect=run), patch.dict(
                "os.environ", {"ANTHROPIC_API_KEY": "secret"}):
            self.assertEqual(invoke("test", schema, "claude"), self.review)
            reply["modelUsage"] = {"another-model": {}}
            with self.assertRaisesRegex(ValueError, "did not use"):
                invoke("test", schema, "claude")
            code, reply = 1, dict(is_error=True, result="Usage limit reached")
            with self.assertRaisesRegex(ValueError, "Usage limit reached"):
                invoke("test", schema, "claude")

    def test_reviewer_choice_and_shared_cache(self):
        with patch("pipeline.supervision.invoke", return_value=self.review) as call:
            log = []
            def check(**kwargs):
                return supervise(self.lib, self.ev, self.records, {}, log, 1, **kwargs)
            self.assertEqual(check(), 1)
            # Switching models continues through the backlog without repeating finished papers.
            self.assertEqual(check(reviewer="claude"), 0)
            self.assertIn("Existing Astra review", log[-1])
            # Naming a paper requests a second opinion, which is then cached itself.
            self.assertEqual(check(reviewer="claude", papers=["E-006"]), 1)
            self.assertEqual(call.call_args.args[2], "claude")
            self.assertIn("[Opus review]", log[-1])
            self.assertEqual(check(reviewer="claude", papers=["E-006"]), 0)
            self.assertEqual(call.call_count, 2)
        models = {json.loads(f.read_text())["model"] for f in (self.lib.path / "supervision").glob("*.json")}
        self.assertEqual(models, {"gpt-6-astra", "claude-opus-5-5"})

    def test_hold_is_advisory_and_cached_even_for_locked_source(self):
        log = []
        with patch("pipeline.supervision.invoke", return_value=self.review) as call:
            def check(**kwargs):
                return supervise(self.lib, self.ev, self.records, {}, log, 1, **kwargs)
            check(dry_run=True)
            call.assert_not_called()
            self.assertEqual(check(), 1)
            self.assertIn(self.quote, call.call_args.args[0])
            self.assertEqual(check(), 0)
            self.assertEqual(call.call_count, 1)
            self.records["H-006"]["title"] = "New research question"
            self.assertEqual(check(), 1)
        self.assertEqual(self.lib.db.execute("SELECT status FROM jobs").fetchone()[0], "held")
        self.assertFalse((self.lib.path / "review").exists())
        self.assertTrue(self.ev["E-006"]["human_locked"])
        self.assertEqual(len(list((self.lib.path / "supervision").glob("*.md"))), 2)

    def test_bad_grounding_stays_out_of_reports(self):
        data = payload(self.doc, self.ev["E-006"], None, self.records, {})
        for change in (dict(record="X-999"), dict(section_id="S0001"),
                       dict(quote=self.quote.replace("−", "+"))):
            bad = {**self.review, "findings":[{**self.review["findings"][0], **change}]}
            with self.assertRaises(ValueError):
                validate(bad, data)
            with patch("pipeline.supervision.invoke", return_value=bad):
                log = []
                supervise(self.lib, self.ev, self.records, {}, log, 1)
                self.assertIn("failed", log[0])
        self.assertFalse(list((self.lib.path / "supervision").glob("*.md")))

    def test_explicit_backfill_without_a_hold(self):
        self.lib.db.execute("UPDATE jobs SET status='pending'")
        with patch("pipeline.supervision.invoke", return_value=self.review) as call:
            self.assertEqual(supervise(self.lib, self.ev, self.records, {}, [], 1), 0)
            self.assertEqual(supervise(self.lib, self.ev, self.records, {}, [], 1, backfill=True), 1)
            self.assertEqual(call.call_count, 1)
        self.assertIn(key(self.source), call.call_args.args[0])

    def test_weekly_opt_in_and_model_free_modes(self):
        from pipeline import maintenance
        with patch("pipeline.maintenance.Library", return_value=self.lib), patch(
            "pipeline.maintenance.review"), patch("pipeline.maintenance.prioritize", return_value={}), patch(
            "pipeline.supervision.invoke", return_value=self.review) as call, patch.dict(
            "os.environ", {"HA_WEEKLY_SUPERVISE": "1"}), patch("builtins.print"):
            weekly = ["weekly", "--queue-only", "--items", "0", "--calls", "1"]
            maintenance.main(weekly + ["--offline"])
            maintenance.main(weekly + ["--index-only"])
            maintenance.main(weekly + ["--supervise", "0"])
            maintenance.main(["daily", "--queue-only", "--items", "0"])
            call.assert_not_called()
            maintenance.main(weekly)
            maintenance.main(weekly)
            self.assertEqual(call.call_count, 1)

    def test_invoke_custom_model_override(self):
        data = payload(self.doc, self.ev["E-006"], None, self.records, {})
        schema = review_schema(data)

        def run_codex(cmd, **kwargs):
            self.assertEqual(cmd[:4], ["codex", "exec", "--model", "gpt-6-sol"])
            Path(cmd[cmd.index("--output-last-message") + 1]).write_text(json.dumps(self.review))
            return subprocess.CompletedProcess(cmd, 0)

        with patch("pipeline.supervision.subprocess.run", side_effect=run_codex):
            self.assertEqual(invoke("test", schema, "codex", model="gpt-6-sol"), self.review)

        reply = dict(is_error=False, structured_output=self.review, modelUsage={"claude-sonnet-5-5": {}})

        def run_claude(cmd, **kwargs):
            self.assertEqual(cmd[:4], ["claude", "-p", "--model", "claude-sonnet-5-5"])
            return subprocess.CompletedProcess(cmd, 0, json.dumps(reply), "")

        with patch("pipeline.supervision.subprocess.run", side_effect=run_claude):
            self.assertEqual(invoke("test", schema, "claude", model="claude-sonnet-5-5"), self.review)
