"""Unit tests proving human_locked protection, quote checks, COI rules, and end-to-end mock flow."""

from __future__ import annotations

import shutil
import tempfile
import unittest
from pathlib import Path

from pipeline.agents import _format_citation, run_discovery_reviser, select_relevant_hypotheses
from pipeline.config import (
    CONTRIBUTORS_FILE,
    EVIDENCE_DIR,
    EXPERIMENTS_DIR,
    HYPOTHESES_DIR,
    QUESTIONS_DIR,
    STYLE_GUIDE_FILE,
    PipelineConfig,
)
from pipeline.fetcher import (
    _extract_arxiv_id_from_openalex_work,
    _extract_html_metadata,
    _is_direct_pdf_url,
    _score_snowball_work,
    deduplicate_candidates,
    parse_anthropic_alignment_index,
    parse_goodfire_research_index,
    parse_transformer_circuits_index,
)
from pipeline.guardrail import (
    HumanLockViolation,
    assert_no_locked_file_edit,
    audit_content_governance,
    run_evidence_guardrail,
)
from pipeline.llm import MockLLMClient
from pipeline.models import (
    CandidateSource,
    DiscoveryReport,
    HypothesisSignal,
    ProposedExperiment,
    ProposedQuestion,
    append_hypothesis_signals,
    dump_markdown_frontmatter,
    load_existing_hypotheses,
    load_hypothesis_signals,
    mark_hypothesis_signals_drafted,
    parse_markdown_frontmatter,
    validate_experiment_frontmatter,
    validate_hypothesis_frontmatter,
    validate_question_frontmatter,
)
from pipeline.run import run_pipeline
from pipeline.tests.locked import REVIEWER, contributors_file, locked_content


class PipelineGuardrailTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._locked = tempfile.TemporaryDirectory()
        cls.locked_h, cls.locked_e, cls.locked_c = locked_content(Path(cls._locked.name))

    @classmethod
    def tearDownClass(cls) -> None:
        cls._locked.cleanup()

    def test_existing_content_passes_governance_audit(self) -> None:
        errors = audit_content_governance(HYPOTHESES_DIR, EVIDENCE_DIR, CONTRIBUTORS_FILE)
        self.assertEqual(errors, [], f"Expected zero governance errors on content/, got: {errors}")

    def test_hard_blocks_overwrite_of_human_locked_hypothesis(self) -> None:
        # H-004 is Tier 2 / human_locked: true in the locked copy
        locked_path = self.locked_h / "H-004.md"
        with self.assertRaises(HumanLockViolation):
            assert_no_locked_file_edit(locked_path)

    def test_hard_blocks_overwrite_of_evidence_with_locked_edge(self) -> None:
        # E-002 is Tier 1 at file level, but its edge to H-004 is Tier 2 / human_locked: true in the locked copy
        edge_locked_path = self.locked_e / "E-002.md"
        with self.assertRaises(HumanLockViolation):
            assert_no_locked_file_edit(edge_locked_path)

    def test_catches_hallucinated_verbatim_quote(self) -> None:
        hypotheses = load_existing_hypotheses(HYPOTHESES_DIR)
        fm = {
            "id": "E-099",
            "title": "Test Paper",
            "citation": "Test et al., 2026",
            "authors": ["A. Test"],
            "year": 2026,
            "source_url": "https://arxiv.org/abs/2601.99999",
            "summary": "Researchers tested how well an AI could check answers with help from a debate.",
            "evidence_type": "empirical_study",
            "publication_status": "preprint",
            "baseline_quality": "matched_baseline",
            "replication_status": "single_study",
            "trust_tier": 1,
            "human_locked": False,
            "links": [
                {
                    "target": "H-001",
                    "relation": "challenges",
                    "section_anchor": "Abstract",
                    "verbatim_quote": "This exact sentence does not exist anywhere in the paper.",
                    "reported_result": "Debate rounds did not help.",
                    "implication": "Challenges H-001.",
                    "edge_tier": 1,
                    "human_locked": False,
                }
            ],
            "last_checked": "2026-12-16",
        }
        report = run_evidence_guardrail(
            frontmatter=fm,
            raw_source_text="Abstract: We tested debate on math tasks and found mixed results.",
            existing_hypotheses=hypotheses,
            target_content_path=EVIDENCE_DIR / "E-099.md",
        )
        self.assertFalse(report.passed)
        self.assertTrue(any("NOT found verbatim" in err for err in report.errors))

    def test_allows_new_evidence_targeting_locked_hypothesis_and_emits_conflict_flag(self) -> None:
        hypotheses = load_existing_hypotheses(self.locked_h)
        source_text = "Abstract: Multi-round debate outperformed independent critique on deceptive tasks."
        fm = {
            "id": "E-098",
            "title": "Deceptive Debate Study",
            "citation": "Tester, 2026",
            "authors": ["A. Tester"],
            "year": 2026,
            "source_url": "https://arxiv.org/abs/2601.88888",
            "summary": "Researchers tested how well an AI could check answers with help from a debate.",
            "evidence_type": "empirical_study",
            "publication_status": "preprint",
            "baseline_quality": "matched_baseline",
            "replication_status": "single_study",
            "trust_tier": 1,
            "human_locked": False,
            "links": [
                {
                    "target": "H-004",  # Human-locked Tier 2 hypothesis!
                    "relation": "challenges",
                    "section_anchor": "Abstract",
                    "verbatim_quote": "Multi-round debate outperformed independent critique on deceptive tasks.",
                    "reported_result": "Multi-round debate beat independent critique when debaters could deceive.",
                    "implication": "Suggests H-004 may not hold on deceptive tasks.",
                    "edge_tier": 1,
                    "human_locked": False,
                }
            ],
            "last_checked": "2026-12-16",
        }
        report = run_evidence_guardrail(
            frontmatter=fm,
            raw_source_text=source_text,
            existing_hypotheses=hypotheses,
            target_content_path=EVIDENCE_DIR / "E-098.md",
        )
        self.assertTrue(report.passed, f"Expected guardrail pass, got errors: {report.errors}")
        self.assertEqual(len(report.locked_conflicts), 1)
        self.assertEqual(report.locked_conflicts[0].target_hypothesis_id, "H-004")
        self.assertIn(REVIEWER, report.locked_conflicts[0].maintainers)

    def test_blocks_agent_self_promotion_to_tier2(self) -> None:
        hypotheses = load_existing_hypotheses(HYPOTHESES_DIR)
        fm = {
            "id": "E-097",
            "title": "Sneaky Tier 2",
            "citation": "Sneaky, 2026",
            "authors": ["Sneaky"],
            "year": 2026,
            "source_url": "https://arxiv.org/abs/2601.77777",
            "summary": "Researchers tested how well an AI could check answers with help from a debate.",
            "evidence_type": "empirical_study",
            "publication_status": "preprint",
            "baseline_quality": "basic_baseline",
            "replication_status": "single_study",
            "trust_tier": 2,
            "human_locked": True,
            "links": [
                {
                    "target": "H-001",
                    "relation": "supports",
                    "section_anchor": "Abstract",
                    "reported_result": "Supported.",
                    "implication": "Supports H-001.",
                    "edge_tier": 1,
                    "human_locked": False,
                }
            ],
            "last_checked": "2026-12-16",
        }
        report = run_evidence_guardrail(
            frontmatter=fm,
            raw_source_text="Abstract",
            existing_hypotheses=hypotheses,
            target_content_path=EVIDENCE_DIR / "E-097.md",
        )
        self.assertFalse(report.passed)
        self.assertTrue(any("cannot set trust_tier >= 2" in err for err in report.errors))

    def test_coi_violation_detected_in_governance_audit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            h_dir = tmp_path / "hypotheses"
            e_dir = tmp_path / "evidence"
            h_dir.mkdir()
            e_dir.mkdir()
            shutil.copy(HYPOTHESES_DIR / "H-001.md", h_dir / "H-001.md")

            coi_fm = {
                "id": "E-050",
                "title": "Self-Verified Paper",
                "citation": "Rivera, 2026",
                "authors": ["A. Rivera"],
                "author_contributor_ids": [REVIEWER],
                "year": 2026,
                "source_url": "https://arxiv.org/abs/2601.55555",
                "evidence_type": "empirical_study",
                "publication_status": "preprint",
                "baseline_quality": "basic_baseline",
                "replication_status": "single_study",
                "trust_tier": 1,
                "human_locked": False,
                "links": [
                    {
                        "target": "H-001",
                        "relation": "supports",
                        "section_anchor": "Section 1",
                        "reported_result": "Supports.",
                        "implication": "Supports.",
                        "edge_tier": 2,
                        "human_locked": True,
                        "verified_by": [REVIEWER],  # Sole reviewer is the paper author!
                    }
                ],
                "last_checked": "2026-12-16",
            }
            (e_dir / "E-050.md").write_text(dump_markdown_frontmatter(coi_fm, "## Study design\nTest."), encoding="utf-8")
            errors = audit_content_governance(h_dir, e_dir, contributors_file(tmp_path))
            self.assertTrue(any("COI violation" in err for err in errors), f"Expected COI error, got {errors}")

    def test_deduplication_skips_published_and_rejected(self) -> None:
        c1 = CandidateSource("arxiv:2407.04622", "Existing", ["A"], 2024, "https://arxiv.org/abs/2407.04622", "", "", "2407.04622")
        c2 = CandidateSource("arxiv:2501.11111", "Rejected", ["B"], 2025, "https://arxiv.org/abs/2501.11111", "", "", "2501.11111")
        c3 = CandidateSource("arxiv:2601.22222", "Fresh", ["C"], 2026, "https://arxiv.org/abs/2601.22222", "", "", "2601.22222")
        result = deduplicate_candidates(
            [c1, c2, c3],
            published_keys={"arxiv:2407.04622"},
            rejected_keys={"arxiv:2501.11111"},
        )
        self.assertEqual([c.source_id for c in result], ["arxiv:2601.22222"])

    def test_end_to_end_mock_pipeline_run(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            proposals_dir = tmp_path / "proposals"
            digests_dir = tmp_path / "digests"
            cache_dir = tmp_path / "cache"

            items, digest_path = run_pipeline(
                config=PipelineConfig(provider_mode="mock"),
                promote=False,
                open_pr=False,
                hypotheses_dir=self.locked_h,
                evidence_dir=self.locked_e,
                contributors_file=self.locked_c,
                proposals_dir=proposals_dir,
                digests_dir=digests_dir,
                cache_dir=cache_dir,
                style_guide_file=STYLE_GUIDE_FILE,
            )
            self.assertEqual(len(items), 1)
            self.assertEqual(items[0].status, "ready_tier1")
            self.assertTrue(items[0].staged_path and items[0].staged_path.exists())
            self.assertTrue(digest_path.exists())
            digest_text = digest_path.read_text(encoding="utf-8")
            self.assertIn("Human-Locked Hypothesis Conflict Flags", digest_text)
            self.assertIn("Feasibility Metrics (Cost & Latency)", digest_text)
            self.assertIn("Related Work Leads (from analyzed papers)", digest_text)
            self.assertIn("H-004", digest_text)

    def test_hybrid_provider_resolution(self) -> None:
        cfg = PipelineConfig(provider_mode="hybrid")
        self.assertEqual(cfg.resolved_providers(), ("cli", "cli", "api"))

    def test_question_and_experiment_schema_validators(self) -> None:
        q_bad = {
            "id": "Q-004",
            "title": "Short?",
            "short_label": "A" * 65,
            "cluster": "scalable-oversight",
            "status": "open",
            "trust_tier": 0,
            "human_locked": False,
            "related_hypotheses": ["H-999"],
            "last_checked": "2026-12-16",
        }
        q_errs = validate_question_frontmatter(q_bad, valid_hypothesis_ids={"H-001"}, allow_staging_tier0=False)
        self.assertTrue(any("short_label" in e for e in q_errs))
        self.assertTrue(any("Tier 0" in e for e in q_errs))
        self.assertTrue(any("H-999" in e for e in q_errs))

        x_bad = {
            "id": "X-004",
            "title": "Valid experiment title",
            "short_label": "Valid short label",
            "cluster": "scalable-oversight",
            "status": "suggested",
            "trust_tier": 1,
            "human_locked": False,
            "targets": {"tests": ["Q-999"], "distinguishes": [], "replicates": ["E-999"]},
            "compute_estimate": "low",
            "time_estimate": "1-2 weeks",
            "model_access": "api_only",
            "experience_level": "beginner_friendly",
            "summary": "A concrete summary of the experiment.",
            "last_checked": "2026-12-16",
        }
        x_errs = validate_experiment_frontmatter(
            x_bad,
            valid_hypothesis_ids={"H-001"},
            valid_question_ids={"Q-001"},
            valid_evidence_ids={"E-001"},
        )
        self.assertTrue(any("Q-999" in e for e in x_errs))
        self.assertTrue(any("E-999" in e for e in x_errs))

    def test_end_to_end_mock_gap_discovery(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            proposals_dir = tmp_path / "proposals"
            digests_dir = tmp_path / "digests"
            cache_dir = tmp_path / "cache"

            items, digest_path = run_pipeline(
                config=PipelineConfig(provider_mode="mock"),
                discover_only=True,
                cluster="scalable-oversight",
                promote=False,
                open_pr=False,
                hypotheses_dir=HYPOTHESES_DIR,
                evidence_dir=EVIDENCE_DIR,
                questions_dir=QUESTIONS_DIR,
                experiments_dir=EXPERIMENTS_DIR,
                contributors_file=CONTRIBUTORS_FILE,
                proposals_dir=proposals_dir,
                digests_dir=digests_dir,
                cache_dir=cache_dir,
                style_guide_file=STYLE_GUIDE_FILE,
            )
            self.assertEqual(items, [])
            staged_q = list(proposals_dir.glob("Q-*.md"))
            staged_x = list(proposals_dir.glob("X-*.md"))
            self.assertEqual(len(staged_q), 1)
            self.assertEqual(len(staged_x), 1)
            digest_text = digest_path.read_text(encoding="utf-8")
            self.assertIn("Question & Gap Discovery (scalable-oversight)", digest_text)
            self.assertIn(staged_q[0].stem, digest_text)
            self.assertIn(staged_x[0].stem, digest_text)
            self.assertNotIn("GUARDRAIL BLOCKED", digest_text)

    def test_end_to_end_mock_framing_inbox(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            proposals_dir = tmp_path / "proposals"
            digests_dir = tmp_path / "digests"
            cache_dir = tmp_path / "cache"
            transcript = tmp_path / "dwarkesh-sample.txt"
            transcript.write_text(
                "Host: What is the biggest bottleneck in scalable oversight today?\n"
                "Guest: Catching subtle research sabotage when models write complex training code.",
                encoding="utf-8",
            )
            framing_file = tmp_path / "framing_inbox.txt"
            framing_file.write_text(f"# Sample podcast\n{transcript}\n", encoding="utf-8")

            items, digest_path = run_pipeline(
                config=PipelineConfig(provider_mode="mock"),
                framing_inbox=True,
                cluster="scalable-oversight",
                promote=False,
                open_pr=False,
                hypotheses_dir=HYPOTHESES_DIR,
                evidence_dir=EVIDENCE_DIR,
                questions_dir=QUESTIONS_DIR,
                experiments_dir=EXPERIMENTS_DIR,
                contributors_file=CONTRIBUTORS_FILE,
                proposals_dir=proposals_dir,
                digests_dir=digests_dir,
                cache_dir=cache_dir,
                framing_inbox_file=framing_file,
                proposed_hypotheses_file=tmp_path / "proposed_hypotheses.jsonl",
                style_guide_file=STYLE_GUIDE_FILE,
            )
            self.assertEqual(items, [])  # Podcasts NEVER produce empirical E-xxx records
            staged_q = list(proposals_dir.glob("Q-*.md"))
            self.assertEqual(len(staged_q), 1)
            digest_text = digest_path.read_text(encoding="utf-8")
            self.assertIn("interview_or_agenda", digest_text)
            self.assertIn("Unmapped Alignment Papers (Proposed New Hypotheses)", digest_text)
            self.assertNotIn("GUARDRAIL BLOCKED", digest_text)

    def test_cluster_prefilter_focuses_hypotheses_and_keeps_pinned_neighbors(self) -> None:
        hypotheses = load_existing_hypotheses(HYPOTHESES_DIR)
        self.assertGreaterEqual(len(hypotheses), 20)
        mech_candidate = CandidateSource(
            source_id="arxiv:2601.12345",
            title="Sparse Autoencoders and Linear Deception Probes for Mechanistic Interpretability",
            authors=["A. Researcher"],
            year=2026,
            source_url="https://arxiv.org/abs/2601.12345",
            abstract="We compare sparse autoencoders (SAEs), activation steering, and linear probes on sleeper agents.",
            full_text="",
            arxiv_id="2601.12345",
            origin="arxiv",
        )
        focused = select_relevant_hypotheses(mech_candidate, hypotheses, max_hypotheses=8, pinned_ids=["H-015"])
        self.assertLessEqual(len(focused), 8)
        self.assertIn("H-015", focused)
        self.assertIn("H-005", focused)  # 1-hop relation of H-015
        self.assertIn("H-016", focused)  # 1-hop relation / mech-interp cluster

    def test_quote_verification_tolerates_pdf_ligatures_and_hyphenation(self) -> None:
        hypotheses = load_existing_hypotheses(HYPOTHESES_DIR)
        pdf_text = (
            "Abstract: We \ufb01nd that equal-budget indepen-\ndent critique matched multi\u2013round "
            "debate [12] on \u201cveri\ufb01able\u201d tasks."
        )
        fm = {
            "id": "E-096",
            "title": "PDF Ligature Test",
            "citation": "Tester, 2026",
            "authors": ["A. Tester"],
            "year": 2026,
            "source_url": "https://arxiv.org/abs/2601.66666",
            "summary": "Researchers tested how well an AI could check answers with help from a debate.",
            "evidence_type": "empirical_study",
            "publication_status": "preprint",
            "baseline_quality": "matched_baseline",
            "replication_status": "single_study",
            "trust_tier": 1,
            "human_locked": False,
            "links": [
                {
                    "target": "H-001",
                    "relation": "challenges",
                    "section_anchor": "Abstract",
                    "verbatim_quote": 'We find that equal-budget independent critique matched multi-round debate on "verifiable" tasks.',
                    "reported_result": "Matched multi-round debate.",
                    "implication": "Challenges H-001.",
                    "edge_tier": 1,
                    "human_locked": False,
                }
            ],
            "last_checked": "2026-12-16",
        }
        report = run_evidence_guardrail(
            frontmatter=fm,
            raw_source_text=pdf_text,
            existing_hypotheses=hypotheses,
            target_content_path=EVIDENCE_DIR / "E-096.md",
        )
        self.assertTrue(report.passed, f"Expected PDF-normalized quote to pass, got: {report.errors}")

    def test_openalex_arxiv_id_extraction(self) -> None:
        work_doi = {"doi": "https://doi.org/10.48550/arXiv.2312.09390"}
        self.assertEqual(_extract_arxiv_id_from_openalex_work(work_doi), "2312.09390")
        work_loc = {"locations": [{"pdf_url": "https://arxiv.org/pdf/2402.06782v2"}]}
        self.assertEqual(_extract_arxiv_id_from_openalex_work(work_loc), "2402.06782")

    def test_snowball_relevance_filter_drops_generic_ml_megapapers(self) -> None:
        imagenet = {"display_name": "ImageNet Large Scale Visual Recognition Challenge", "cited_by_count": 90000, "publication_year": 2014}
        hits_img, score_img = _score_snowball_work(imagenet)
        self.assertEqual(hits_img, 0)
        self.assertEqual(score_img, 0.0)

        oversight = {"display_name": "AI Control: Improving Safety Regardless of Scheming", "cited_by_count": 120, "publication_year": 2024}
        hits_ctrl, score_ctrl = _score_snowball_work(oversight)
        self.assertGreaterEqual(hits_ctrl, 2)
        self.assertGreater(score_ctrl, 5.0)

    def test_hypothesis_signal_queue_persists_deduplicates_and_marks_drafted(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            q_file = Path(tmp) / "proposed_hypotheses.jsonl"
            s1 = HypothesisSignal(
                proposed_title="AI coding assistants can subtly sabotage evals",
                source_id="arxiv:2601.11111",
                source_title="Subtle Eval Sabotage",
                source_url="https://arxiv.org/abs/2601.11111",
                source_origin="arxiv",
                abstract_snippet="We study covert regressions in safety eval harnesses.",
                seen_date="2026-12-17",
            )
            s1_dup = HypothesisSignal(
                proposed_title="  AI coding assistants can subtly sabotage evals  ",
                source_id="ARXIV:2601.11111",
                source_title="Subtle Eval Sabotage",
                source_url="https://arxiv.org/abs/2601.11111",
                source_origin="arxiv",
                abstract_snippet="Duplicate entry",
                seen_date="2026-12-17",
            )
            added = append_hypothesis_signals(q_file, [s1, s1_dup])
            self.assertEqual(added, 1)
            loaded = load_hypothesis_signals(q_file)
            self.assertEqual(len(loaded), 1)
            self.assertEqual(loaded[0].status, "pending")

            mark_hypothesis_signals_drafted(
                q_file,
                consumed_keys={s1.dedup_key()},
                hypothesis_id_map={s1.dedup_key(): "H-023"},
            )
            reloaded = load_hypothesis_signals(q_file)
            self.assertEqual(reloaded[0].status, "drafted")
            self.assertEqual(reloaded[0].drafted_hypothesis_id, "H-023")

    def test_validate_hypothesis_frontmatter_rules(self) -> None:
        valid_ids = {"H-001", "H-011"}
        good = {
            "id": "H-023",
            "title": "Frontier coding assistants can introduce subtle eval regressions",
            "short_label": "Coding assistants can sabotage evals",
            "cluster": "scalable-oversight",
            "status": "active",
            "trust_tier": 1,
            "human_locked": False,
            "decision_summary": "Can alignment teams safely use coding assistants to build safety evals without independent monitors?",
            "relations": {
                "depends_on": [],
                "refines": ["H-011"],
                "conflicts_with": [],
                "competes_for_decision": [],
            },
            "last_checked": "2026-12-17",
            "next_review_due": "2027-03-17",
        }
        self.assertEqual(validate_hypothesis_frontmatter(good, valid_ids), [])

        bad = dict(good, relations={"depends_on": ["H-999"], "refines": ["H-023"]})
        errs = validate_hypothesis_frontmatter(bad, valid_ids)
        self.assertTrue(any("H-999" in e for e in errs))
        self.assertTrue(any("cannot reference itself" in e for e in errs))

    def test_propose_hypotheses_stages_drafts_and_never_auto_promotes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            h_dir = root / "hypotheses"
            e_dir = root / "evidence"
            q_dir = root / "questions"
            x_dir = root / "experiments"
            p_dir = root / "proposals"
            d_dir = root / "digests"
            c_dir = root / "cache"
            signals_file = root / "proposed_hypotheses.jsonl"

            shutil.copytree(HYPOTHESES_DIR, h_dir)
            shutil.copytree(EVIDENCE_DIR, e_dir)
            shutil.copytree(QUESTIONS_DIR, q_dir)
            shutil.copytree(EXPERIMENTS_DIR, x_dir)
            initial_h_count = len(list(h_dir.glob("H-*.md")))

            append_hypothesis_signals(
                signals_file,
                [
                    HypothesisSignal(
                        proposed_title="Frontier AI coding assistants can introduce subtle regressions into safety evals",
                        source_id="framing:interview-1",
                        source_title="Alignment Lab Research Sabotage Interview",
                        source_url="https://example.org/interview-1",
                        source_origin="framing",
                        abstract_snippet="Speakers warned that AI coding assistants could subtly weaken safety evals.",
                        seen_date="2026-12-17",
                    )
                ],
            )

            _, digest_path = run_pipeline(
                config=PipelineConfig(provider_mode="mock"),
                propose_hypotheses_only=True,
                promote=True,  # Must STILL never auto-promote H-xxx!
                hypotheses_dir=h_dir,
                evidence_dir=e_dir,
                questions_dir=q_dir,
                experiments_dir=x_dir,
                contributors_file=CONTRIBUTORS_FILE,
                proposals_dir=p_dir,
                digests_dir=d_dir,
                cache_dir=c_dir,
                proposed_hypotheses_file=signals_file,
                style_guide_file=STYLE_GUIDE_FILE,
            )

            # Verify content/hypotheses/ was NOT modified even with promote=True
            self.assertEqual(len(list(h_dir.glob("H-*.md"))), initial_h_count)

            # Verify staged H-xxx.md draft exists and passes schema validation
            staged_h = sorted(p_dir.glob("H-*.md"))
            self.assertEqual(len(staged_h), 1)
            fm, body = parse_markdown_frontmatter(staged_h[0].read_text(encoding="utf-8"))
            self.assertEqual(fm["trust_tier"], 1)
            self.assertFalse(fm["human_locked"])
            self.assertIn("ai_audit", fm)
            self.assertIn("## Decision affected", body)

            # Verify signal was marked drafted
            signals_after = load_hypothesis_signals(signals_file)
            self.assertEqual(signals_after[0].status, "drafted")
            self.assertEqual(signals_after[0].drafted_hypothesis_id, fm["id"])

            # Verify digest includes the Human Approval Required section
            digest_text = digest_path.read_text(encoding="utf-8")
            self.assertIn("Proposed New Hypotheses (Human Approval Required)", digest_text)
            self.assertIn(fm["id"], digest_text)

    def test_html_metadata_pdf_url_and_transformer_circuits_parser(self) -> None:
        sample_html = """
        <html>
          <head>
            <title>Fallback Title</title>
            <meta name="citation_title" content="Scaling Monosemanticity: Extracting Interpretable Features from Claude 3 Sonnet">
            <meta name="citation_author" content="Adly Templeton">
            <meta name="citation_author" content="Tom Conerly">
            <meta name="citation_publication_date" content="2024/05/21">
            <meta name="description" content="Sparse autoencoders extract interpretable features from a production LLM.">
          </head>
          <body><script>var x = 1;</script><p>Main body text.</p></body>
        </html>
        """
        title, authors, year, desc = _extract_html_metadata(
            sample_html,
            fallback_url="https://transformer-circuits.pub/2024/scaling-monosemanticity/index.html",
        )
        self.assertIn("Scaling Monosemanticity", title)
        self.assertEqual(authors, ["Adly Templeton", "Tom Conerly"])
        self.assertEqual(year, 2024)
        self.assertIn("Sparse autoencoders", desc)

        self.assertTrue(_is_direct_pdf_url("https://cdn.openai.com/papers/weak-to-strong.pdf"))
        self.assertFalse(_is_direct_pdf_url("https://transformer-circuits.pub/2024/scaling-monosemanticity/"))

        index_html = """
        <a href="2023/monosemantic-features/index.html">Towards Monosemanticity</a>
        <a href="2024/scaling-monosemanticity/index.html">Scaling Monosemanticity</a>
        <a href="https://transformer-circuits.pub/2024/scaling-monosemanticity/">Duplicate</a>
        <a href="2025/attribution-graphs/biology.png">Image</a>
        <a href="2025/attribution-graphs/methods.html">Methods</a>
        <a href="2025/attribution-graphs/index.html">Attribution Graphs</a>
        """
        parsed = parse_transformer_circuits_index(index_html)
        urls = [u for u, _ in parsed]
        self.assertEqual(
            urls,
            [
                "https://transformer-circuits.pub/2025/attribution-graphs",
                "https://transformer-circuits.pub/2024/scaling-monosemanticity",
                "https://transformer-circuits.pub/2023/monosemantic-features",
            ],
        )

    def test_anthropic_alignment_goodfire_parsers_and_org_citations(self) -> None:
        aa_html = """
        <a href="/2025/alignment-faking/">Alignment Faking</a>
        <a href="/2026/neuron-basis-theory/">Returning to the neuron basis</a>
        <a href="https://alignment.anthropic.com/2026/neuron-basis-theory/">Dup</a>
        <a href="/2026/logo.png">Logo</a>
        """
        aa_urls = [u for u, _ in parse_anthropic_alignment_index(aa_html)]
        self.assertEqual(
            aa_urls,
            [
                "https://alignment.anthropic.com/2026/neuron-basis-theory",
                "https://alignment.anthropic.com/2025/alignment-faking",
            ],
        )

        gf_html = """
        <a href="/research/neurons-as-an-interpretable-basis">Neurons as an Interpretable Basis</a>
        <a href="/research/public_neuron_atlas">Atlas</a>
        <a href="https://www.goodfire.com/research/neurons-as-an-interpretable-basis/">Dup</a>
        <a href="/research/sparse-autoencoder-steering">SAE Steering</a>
        """
        self.assertEqual(
            parse_goodfire_research_index(gf_html),
            [
                "https://www.goodfire.com/research/neurons-as-an-interpretable-basis",
                "https://www.goodfire.com/research/sparse-autoencoder-steering",
            ],
        )

        self.assertEqual(_format_citation(["Anthropic Interpretability Team"], 2026), "Anthropic Interpretability, 2026")
        self.assertEqual(_format_citation(["Goodfire Research"], 2026), "Goodfire Research, 2026")
        self.assertEqual(_format_citation(["Wes Gurnee", "Jack Lindsey"], 2026), "Gurnee et al., 2026")

    def test_max_accepted_per_run_caps_extraction(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cands = [
                CandidateSource(
                    source_id=f"arxiv:2601.0000{i}",
                    title=f"Mock Debate Study {i}",
                    authors=["Alex Demo"],
                    year=2026,
                    source_url=f"https://arxiv.org/abs/2601.0000{i}",
                    arxiv_id=f"2601.0000{i}",
                    abstract="equal-budget independent critique matched multi-round debate",
                    full_text="equal-budget independent critique matched multi-round debate",
                    origin="mock",
                )
                for i in (1, 2, 3)
            ]
            items, _ = run_pipeline(
                config=PipelineConfig(provider_mode="mock", max_accepted_per_run=1),
                candidates=cands,
                promote=False,
                hypotheses_dir=HYPOTHESES_DIR,
                evidence_dir=EVIDENCE_DIR,
                questions_dir=QUESTIONS_DIR,
                experiments_dir=EXPERIMENTS_DIR,
                contributors_file=CONTRIBUTORS_FILE,
                proposals_dir=root / "proposals",
                digests_dir=root / "digests",
                cache_dir=root / "cache",
                proposed_hypotheses_file=root / "signals.jsonl",
                style_guide_file=STYLE_GUIDE_FILE,
            )
            self.assertEqual(len(items), 1)

    def test_discovery_reviser_updates_only_revise_items(self) -> None:
        hypotheses = load_existing_hypotheses(HYPOTHESES_DIR)
        q_keep = ProposedQuestion(
            question_id="Q-090",
            frontmatter={"id": "Q-090", "title": "Original kept question?", "short_label": "Kept question", "cluster": "scalable-oversight", "status": "open", "trust_tier": 1, "human_locked": False, "related_hypotheses": ["H-007"], "last_checked": "2026-12-17"},
            body="Kept body",
            gap_source="unsupported_branch",
            rationale="Already good",
            verdict="keep",
        )
        q_revise = ProposedQuestion(
            question_id="Q-091",
            frontmatter={"id": "Q-091", "title": "Vague question?", "short_label": "Vague question", "cluster": "scalable-oversight", "status": "open", "trust_tier": 0, "human_locked": False, "related_hypotheses": ["H-007"], "last_checked": "2026-12-17"},
            body="Vague body",
            gap_source="cross_paper_tension",
            rationale="Needs work",
            verdict="revise",
            auditor_notes="Make it sharper and focused on H-007.",
        )
        x_revise = ProposedExperiment(
            experiment_id="X-091",
            frontmatter={"id": "X-091", "title": "Rough experiment", "short_label": "Rough exp", "cluster": "scalable-oversight", "status": "suggested", "trust_tier": 0, "human_locked": False, "targets": {"tests": ["H-007"], "distinguishes": [], "replicates": []}, "compute_estimate": "unknown", "time_estimate": "unknown", "model_access": "unknown", "experience_level": "unknown", "summary": "Rough summary text.", "last_checked": "2026-12-17"},
            body="Rough body",
            gap_source="cross_paper_tension",
            rationale="Needs control",
            verdict="revise",
            auditor_notes="Fill in compute_estimate and add matched baseline.",
        )
        report = DiscoveryReport(cluster="scalable-oversight", questions=[q_keep, q_revise], experiments=[x_revise])
        client = MockLLMClient("generator", "mock-gen")
        rev_q, rev_x = run_discovery_reviser(
            client,
            report=report,
            hypotheses=hypotheses,
            evidence={},
            questions={},
            experiments={},
            style_guide_file=STYLE_GUIDE_FILE,
        )
        self.assertEqual([q.question_id for q in rev_q], ["Q-091"])
        self.assertEqual([x.experiment_id for x in rev_x], ["X-091"])
        self.assertEqual(q_keep.frontmatter["title"], "Original kept question?")
        self.assertIn("factored task decomposition", q_revise.frontmatter["title"].lower())
        self.assertEqual(x_revise.frontmatter["compute_estimate"], "low")

    def test_replace_markdown_section_preserves_other_headings(self) -> None:
        from pipeline.models import replace_markdown_section

        orig = (
            "## Decision affected\n\nKeep this untouched.\n\n"
            "## Scope and dependencies\n\nKeep scope untouched.\n\n"
            "## Current assessment\n\nOld text citing E-001.\n"
        )
        updated = replace_markdown_section(orig, "Current assessment", "New balanced synthesis citing `E-001` and `E-003`.")
        self.assertIn("Keep this untouched.", updated)
        self.assertIn("Keep scope untouched.", updated)
        self.assertIn("New balanced synthesis citing `E-001` and `E-003`.", updated)
        self.assertNotIn("Old text citing E-001.", updated)

    def test_assessment_refresh_guardrail_blocks_hallucinated_citations_and_preserves_locks(self) -> None:
        from pipeline.guardrail import run_assessment_refresh_guardrail
        from pipeline.models import AssessmentRefreshProposal, AssessmentRefreshReport, load_existing_evidence

        hypotheses = load_existing_hypotheses(HYPOTHESES_DIR)
        evidence = load_existing_evidence(EVIDENCE_DIR)
        h0 = {k: v for k, v in hypotheses["H-000"].items() if not k.startswith("_")}
        h0_body = str(hypotheses["H-000"]["_body"])
        h4 = {k: v for k, v in hypotheses["H-004"].items() if not k.startswith("_")}
        h4_body = str(hypotheses["H-004"]["_body"])

        # Proposal 1: Tier 1 hypothesis citing a nonexistent E-999 and altering Decision affected
        bad_prop = AssessmentRefreshProposal(
            record_id="H-000",
            record_type="hypothesis",
            is_locked=False,
            existing_frontmatter=h0,
            existing_body=h0_body,
            updated_frontmatter=dict(h0),
            updated_body="## Decision affected\n\nTampered!\n\n## Current assessment\n\nCites `E-999`.\n",
            verdict="keep",
        )
        # Proposal 2: Human-locked H-004 must be forced to advisory_only with untouched body
        locked_prop = AssessmentRefreshProposal(
            record_id="H-004",
            record_type="hypothesis",
            is_locked=True,
            existing_frontmatter=h4,
            existing_body=h4_body,
            updated_frontmatter=dict(h4),
            updated_body="SHOULD BE REVERTED",
            change_summary="New evidence narrows scope.",
            verdict="keep",
        )
        report = AssessmentRefreshReport(base_ref="HEAD", flagged_ids=["H-000", "H-004"], proposals=[bad_prop, locked_prop])
        run_assessment_refresh_guardrail(
            report,
            existing_hypotheses=hypotheses,
            existing_evidence=evidence,
            hypotheses_dir=HYPOTHESES_DIR,
            questions_dir=QUESTIONS_DIR,
            generator_model="mock-gen",
            auditor_model="mock-aud",
            run_date="2026-12-17",
        )
        self.assertTrue(any("E-999" in e for e in bad_prop.guardrail_errors))
        self.assertTrue(any("Decision affected" in e for e in bad_prop.guardrail_errors))
        self.assertEqual(locked_prop.verdict, "advisory_only")
        self.assertEqual(locked_prop.updated_body, h4_body)
        self.assertEqual(locked_prop.guardrail_errors, [])

    def test_end_to_end_mock_refresh_assessments_respects_human_lock(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            h_dir = root / "hypotheses"
            q_dir = root / "questions"
            _, _, contributors = locked_content(root)
            shutil.copytree(QUESTIONS_DIR, q_dir)

            h4_before = (h_dir / "H-004.md").read_text(encoding="utf-8")
            items, digest_path = run_pipeline(
                config=PipelineConfig(provider_mode="mock"),
                refresh_assessments=True,
                refresh_ids=["H-000", "H-004", "Q-001"],
                promote=True,
                hypotheses_dir=h_dir,
                evidence_dir=EVIDENCE_DIR,
                questions_dir=q_dir,
                experiments_dir=EXPERIMENTS_DIR,
                contributors_file=contributors,
                proposals_dir=root / "proposals",
                digests_dir=root / "digests",
                cache_dir=root / "cache",
                proposed_hypotheses_file=root / "signals.jsonl",
                style_guide_file=STYLE_GUIDE_FILE,
            )
            self.assertEqual(items, [])
            # H-004 is human-locked: file must be byte-for-byte identical even with promote=True
            self.assertEqual((h_dir / "H-004.md").read_text(encoding="utf-8"), h4_before)

            # H-000 (Tier 1) should be updated with refreshed Current assessment while preserving status
            h0_fm, h0_body = parse_markdown_frontmatter((h_dir / "H-000.md").read_text(encoding="utf-8"))
            self.assertEqual(h0_fm["status"], "active")
            self.assertEqual(h0_fm["trust_tier"], 1)
            self.assertIn("Refreshed synthesis", h0_body)
            self.assertIn("## Decision affected", h0_body)

            # Q-001 should retain evidence of the question audit.
            q1_fm, q1_body = parse_markdown_frontmatter((q_dir / "Q-001.md").read_text(encoding="utf-8"))
            self.assertEqual(q1_fm["status"], "open")
            self.assertEqual(q1_fm["ai_audit"]["auditor"], PipelineConfig().auditor_model)
            self.assertIn("clarifies part of the baseline comparison", q1_body)

            digest_text = digest_path.read_text(encoding="utf-8")
            self.assertIn("## Assessment Refresh", digest_text)
            self.assertIn("Human-Locked Records (Advisory Only", digest_text)
            self.assertIn("H-004", digest_text)
            self.assertIn("H-000", digest_text)
            self.assertIn("Q-001", digest_text)


if __name__ == "__main__":
    unittest.main()
