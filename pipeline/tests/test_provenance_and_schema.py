"""Unit tests for extended schema validators, audit provenance rules, and prompt checks."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from pipeline import editorial
from pipeline.agents import (
    _collect_linked_evidence,
    run_adversarial_auditor,
    run_assessment_auditor,
    run_assessment_refresher,
)
from pipeline.config import STYLE_GUIDE_FILE
from pipeline.guardrail import (
    audit_content_hash,
    has_current_audit,
    has_successful_audit,
    run_assessment_refresh_guardrail,
)
from pipeline.library import Library
from pipeline.maintenance import audit_records
from pipeline.models import (
    AssessmentRefreshProposal,
    AssessmentRefreshReport,
    CandidateSource,
    dump_markdown_frontmatter,
    parse_markdown_frontmatter,
    validate_evidence_frontmatter,
    validate_experiment_frontmatter,
    validate_hypothesis_frontmatter,
    validate_question_frontmatter,
)


def _sample_evidence(**overrides):
    base = {
        "id": "E-010",
        "aliases": ["debate baseline study"],
        "summary": "An AI judge read debates on reading tasks, with no matched compute budget.",
        "title": "Sample Debate Study",
        "citation": "Tester et al., 2026",
        "authors": ["A. Tester"],
        "year": 2026,
        "source_url": "https://arxiv.org/abs/2601.01010",
        "evidence_type": "empirical_study",
        "publication_status": "unknown",
        "baseline_quality": "basic_baseline",
        "replication_status": "single_study",
        "trust_tier": 1,
        "human_locked": False,
        "ai_audit": {
            "generator": "gen-model",
            "auditor": "aud-model",
            "agreement": "agreed_with_caveats",
            "last_run": "2026-12-18",
            "content_hash": "a" * 64,
        },
        "links": [
            {
                "finding_id": "E-010-F0123456789ab",
                "target": "H-001",
                "relation": "supports",
                "applicability": "partial",
                "scope_limit": "Tested only with AI judges on verifiable reading tasks.",
                "design": {"benchmark": "QuALITY", "judge_type": "llm", "task_family": "reading"},
                "section_anchor": "Section 4.1",
                "reported_result": "Debate outperformed assigned-side consultancy.",
                "implication": "Supports debate over assigned-side consultancy.",
                "edge_tier": 1,
                "human_locked": False,
            }
        ],
        "last_checked": "2026-12-18",
    }
    base.update(overrides)
    return base


def _sample_hypothesis(h_id="H-001", **overrides):
    base = {
        "id": h_id,
        "title": "Extra rounds of debate help weak judges more than a single critique",
        "short_label": "Extra debate rounds help weak judges",
        "cluster": "scalable-oversight",
        "status": "active",
        "trust_tier": 1,
        "human_locked": False,
        "decision_summary": "Should a team spend compute on extra debate rounds instead of one critique?",
        "relations": {
            "depends_on": [],
            "refines": [],
            "conflicts_with": [],
            "competes_for_decision": [],
        },
        "last_checked": "2026-12-18",
    }
    base.update(overrides)
    return base


HYPOTHESIS_BODY = (
    "## Decision affected\n\n"
    "Choosing between multi-round debate and a single independent critique.\n\n"
    "## Scope and dependencies\n\n"
    "Applies to fixed-budget judging.\n\n"
    "## Current assessment\n\n"
    "Current evidence (`E-010`) is limited to AI judges; no independent replication identified.\n\n"
    "## What would change the assessment\n\n"
    "**Would strengthen the claim:** Equal-budget gains for multi-round debate.\n\n"
    "**Would weaken the claim:** Parity with a single critique at equal budget.\n\n"
    "**Relevant experiment:** `X-001`.\n"
)


class CapturingClient:
    def __init__(self, model_name, responder):
        self.model_name = model_name
        self.responder = responder
        self.calls = []

    def generate_json(self, system_prompt, user_prompt):
        self.calls.append((system_prompt, user_prompt))
        return self.responder(system_prompt, user_prompt)


class ExtendedValidatorTests(unittest.TestCase):
    def test_evidence_validator_accepts_extended_fields_and_legacy_relations(self):
        ev = _sample_evidence(
            publication_status="peer_reviewed",
            publication={
                "venue": "NeurIPS",
                "year": 2026,
                "url": "https://proceedings.neurips.cc/paper/2026",
                "checked": "2026-12-18",
                "doi": "10.1234/neurips.2026",
            },
        )
        self.assertEqual(validate_evidence_frontmatter(ev, {"H-001"}, new_record=True), [])

        legacy = _sample_evidence()
        legacy["links"] = [dict(legacy["links"][0], relation="limits_scope")]
        legacy["links"][0].pop("applicability")
        self.assertEqual(validate_evidence_frontmatter(legacy, {"H-001"}, new_record=False), [])

    def test_evidence_validator_peer_reviewed_warning_vs_new_record_error(self):
        ev = _sample_evidence(publication_status="peer_reviewed")
        warnings = []
        errs_existing = validate_evidence_frontmatter(ev, {"H-001"}, new_record=False, warnings=warnings)
        self.assertEqual(errs_existing, [])
        self.assertEqual(len(warnings), 1)
        self.assertIn("publication", warnings[0])

        errs_new = validate_evidence_frontmatter(ev, {"H-001"}, new_record=True)
        self.assertTrue(any("peer_reviewed" in e and "publication" in e for e in errs_new))

    def test_evidence_validator_rejects_legacy_relations_and_missing_applicability_on_new_records(self):
        for legacy_rel in ("indirect", "limits_scope"):
            ev = _sample_evidence()
            ev["links"] = [dict(ev["links"][0], relation=legacy_rel)]
            errs = validate_evidence_frontmatter(ev, {"H-001"}, new_record=True)
            self.assertTrue(any("legacy" in e for e in errs), f"Expected legacy error for {legacy_rel}")

        ev_no_app = _sample_evidence()
        link = dict(ev_no_app["links"][0])
        link.pop("applicability")
        ev_no_app["links"] = [link]
        errs = validate_evidence_frontmatter(ev_no_app, {"H-001"}, new_record=True)
        self.assertTrue(any("applicability" in e for e in errs))

    def test_evidence_validator_rejects_malformed_new_fields(self):
        bad = _sample_evidence(
            aliases=["a"] * 9,
            ai_audit={
                "generator": "g",
                "auditor": "a",
                "agreement": "agreed",
                "last_run": "2026-12-18",
                "content_hash": "not-a-sha256",
            },
            publication={"venue": "X", "year": True, "url": "ftp://bad", "checked": "bad-date"},
        )
        bad["links"] = [
            dict(
                bad["links"][0],
                applicability="invalid",
                scope_limit="tiny",
                design={"judge_type": 123},
                finding_id="BAD-ID",
            )
        ]
        errs = validate_evidence_frontmatter(bad, {"H-001"})
        for needle in (
            "aliases",
            "content_hash",
            "publication.venue",
            "publication.year",
            "publication.url",
            "publication.checked",
            "applicability",
            "scope_limit",
            "design",
            "finding_id",
        ):
            self.assertTrue(any(needle in e for e in errs), f"Expected error mentioning {needle}, got {errs}")

    def test_question_experiment_and_hypothesis_extended_validators(self):
        q = {
            "id": "Q-001",
            "aliases": ["debate vs critique"],
            "title": "Does a reply beat two independent reviews?",
            "short_label": "Reply vs two reviews",
            "summary": "Compare one reply against two independent reviews at the same cost.",
            "cluster": "scalable-oversight",
            "status": "open",
            "trust_tier": 1,
            "human_locked": False,
            "related_hypotheses": ["H-001"],
            "search_coverage": {
                "checked": "2026-12-18",
                "sources": ["arXiv", "OpenAlex"],
                "limits": "Samples indexed titles and abstracts only.",
            },
            "reviewed_sources": [
                {"evidence_id": "E-010", "applicability": "partial", "reason": "Unequal budget comparison."}
            ],
            "ai_audit": {
                "generator": "gen",
                "auditor": "aud",
                "agreement": "agreed",
                "last_run": "2026-12-18",
                "content_hash": "b" * 64,
            },
            "last_checked": "2026-12-18",
        }
        self.assertEqual(validate_question_frontmatter(q, {"H-001"}, valid_evidence_ids={"E-010"}), [])

        q_bad = dict(
            q,
            search_coverage={"checked": "bad", "sources": [], "limits": "no"},
            reviewed_sources=[{"evidence_id": "E-999", "applicability": "wrong", "reason": "bad"}],
        )
        q_errs = validate_question_frontmatter(q_bad, {"H-001"}, valid_evidence_ids={"E-010"})
        for needle in ("search_coverage.checked", "search_coverage.sources", "search_coverage.limits", "E-999", "applicability"):
            self.assertTrue(any(needle in e for e in q_errs), f"Expected {needle} in {q_errs}")

        x = {
            "id": "X-001",
            "aliases": ["equal-budget debate test"],
            "title": "Compare debate reply against two reviews",
            "short_label": "Debate vs two reviews",
            "cluster": "scalable-oversight",
            "status": "suggested",
            "readiness": "designed",
            "trust_tier": 1,
            "human_locked": False,
            "targets": {"tests": ["Q-001"], "distinguishes": ["H-001"], "replicates": ["E-010"]},
            "compute_estimate": "low",
            "time_estimate": "1-2 weeks",
            "model_access": "api_only",
            "experience_level": "beginner_friendly",
            "summary": "Compare a reply against a second independent review at the same cost.",
            "last_checked": "2026-12-18",
        }
        self.assertEqual(validate_experiment_frontmatter(x, {"H-001"}, {"Q-001"}, {"E-010"}), [])
        x_bad = dict(x, readiness="shipped")
        self.assertTrue(
            any("readiness" in e for e in validate_experiment_frontmatter(x_bad, {"H-001"}, {"Q-001"}, {"E-010"}))
        )

        h = _sample_hypothesis(aliases=["multi-round debate"])
        self.assertEqual(validate_hypothesis_frontmatter(h, {"H-001"}), [])
        h_bad = _sample_hypothesis(ai_audit={"generator": "g", "auditor": "a", "agreement": "agreed", "last_run": "2026-12-18", "content_hash": "short"})
        self.assertTrue(any("content_hash" in e for e in validate_hypothesis_frontmatter(h_bad, {"H-001"})))


class AuditProvenanceTests(unittest.TestCase):
    def test_has_successful_audit_requires_agreed_or_agreed_with_caveats(self):
        self.assertFalse(has_successful_audit(_sample_hypothesis()))
        self.assertFalse(has_successful_audit(_sample_hypothesis(ai_audit={"agreement": "disagreed"})))
        self.assertTrue(has_successful_audit(_sample_hypothesis(ai_audit={"agreement": "agreed"})))
        self.assertTrue(has_successful_audit(_sample_hypothesis(ai_audit={"agreement": "agreed_with_caveats"})))

    def test_audit_content_hash_detects_assessment_and_supporting_evidence_changes(self):
        ev = {"E-010": _sample_evidence()}
        h = _sample_hypothesis()
        h_hash = audit_content_hash(h, HYPOTHESIS_BODY, ev)
        self.assertEqual(len(h_hash), 64)

        # Unrelated timestamp change does not alter the hash.
        h_later = dict(h, last_checked="2026-12-19")
        self.assertEqual(audit_content_hash(h_later, HYPOTHESIS_BODY, ev), h_hash)

        # Material assessment body edit invalidates hash.
        self.assertNotEqual(
            audit_content_hash(h, HYPOTHESIS_BODY + "\nExtra unsupported claim.\n", ev),
            h_hash,
        )

        # Material supporting evidence link change invalidates hash.
        ev_changed = {"E-010": _sample_evidence()}
        ev_changed["E-010"]["links"] = [dict(ev_changed["E-010"]["links"][0], relation="challenges")]
        self.assertNotEqual(audit_content_hash(h, HYPOTHESIS_BODY, ev_changed), h_hash)

    def test_refresher_forces_audit_when_missing_or_stale_and_allows_no_change_when_current(self):
        ev = {"E-010": _sample_evidence()}
        h_no_audit = _sample_hypothesis()
        hs = {"H-001": {**h_no_audit, "_body": HYPOTHESIS_BODY}}

        gen_no_change = CapturingClient(
            "gen-model",
            lambda _s, _u: {
                "needs_update": False,
                "current_assessment_markdown": "",
                "change_summary": "No text change needed.",
            },
        )
        aud_keep = CapturingClient(
            "aud-model",
            lambda _s, _u: {
                "verdict": "keep",
                "agreement": "agreed_with_caveats",
                "auditor_notes": "Accurate summary.",
            },
        )

        # 1. Missing ai_audit -> must NOT return no_change; must run auditor.
        prop_missing = run_assessment_refresher(
            gen_no_change,
            record_id="H-001",
            record_type="hypothesis",
            record_fm=h_no_audit,
            record_body=HYPOTHESIS_BODY,
            evidence=ev,
            hypotheses=hs,
            style_guide_file=STYLE_GUIDE_FILE,
        )
        self.assertEqual(prop_missing.verdict, "pending")
        prop_audited = editorial.assessments(hs["H-001"], hs, ev, gen_no_change, aud_keep, STYLE_GUIDE_FILE)
        self.assertEqual(prop_audited.verdict, "keep")
        self.assertEqual(len(aud_keep.calls), 1)

        # 2. Stale content_hash -> must NOT return no_change; must run auditor.
        h_stale = _sample_hypothesis(
            ai_audit={
                "generator": "gen-model",
                "auditor": "aud-model",
                "agreement": "agreed",
                "last_run": "2026-12-17",
                "content_hash": "0" * 64,
            }
        )
        prop_stale = run_assessment_refresher(
            gen_no_change,
            record_id="H-001",
            record_type="hypothesis",
            record_fm=h_stale,
            record_body=HYPOTHESIS_BODY,
            evidence=ev,
            hypotheses=hs,
            style_guide_file=STYLE_GUIDE_FILE,
        )
        self.assertEqual(prop_stale.verdict, "pending")

        # 3. Current hash-matching audit -> no_change allowed and skips auditor.
        valid_hash = audit_content_hash(h_no_audit, HYPOTHESIS_BODY, ev)
        h_current = _sample_hypothesis(
            ai_audit={
                "generator": "gen-model",
                "auditor": "aud-model",
                "agreement": "agreed",
                "last_run": "2026-12-17",
                "content_hash": valid_hash,
            }
        )
        self.assertTrue(has_current_audit(h_current, HYPOTHESIS_BODY, ev))
        aud_unused = CapturingClient("aud-model", lambda _s, _u: {"verdict": "keep", "agreement": "agreed"})
        prop_current = editorial.assessments(
            {**h_current, "_body": HYPOTHESIS_BODY}, hs, ev, gen_no_change, aud_unused, STYLE_GUIDE_FILE
        )
        self.assertEqual(prop_current.verdict, "no_change")
        self.assertEqual(aud_unused.calls, [])

    def test_guardrail_blocks_no_change_without_current_audit_and_writes_hash_on_keep(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            h_dir = root / "hypotheses"
            q_dir = root / "questions"
            h_dir.mkdir()
            q_dir.mkdir()
            ev = {"E-010": _sample_evidence()}

            h_unaudited = _sample_hypothesis()
            (h_dir / "H-001.md").write_text(dump_markdown_frontmatter(h_unaudited, HYPOTHESIS_BODY), encoding="utf-8")
            hs = {"H-001": {**h_unaudited, "_body": HYPOTHESIS_BODY, "_path": h_dir / "H-001.md"}}

            # no_change on unaudited record must be blocked (never creates an audit).
            bad_no_change = AssessmentRefreshProposal(
                record_id="H-001",
                record_type="hypothesis",
                is_locked=False,
                existing_frontmatter=h_unaudited,
                existing_body=HYPOTHESIS_BODY,
                updated_frontmatter=dict(h_unaudited),
                updated_body=HYPOTHESIS_BODY,
                verdict="no_change",
            )
            run_assessment_refresh_guardrail(
                AssessmentRefreshReport("test", ["H-001"], [bad_no_change]),
                existing_hypotheses=hs,
                existing_evidence=ev,
                hypotheses_dir=h_dir,
                questions_dir=q_dir,
                generator_model="gen-model",
                auditor_model="aud-model",
                run_date="2026-12-18",
            )
            self.assertTrue(any("no_change" in e for e in bad_no_change.guardrail_errors))
            self.assertNotIn("ai_audit", bad_no_change.updated_frontmatter)

            # keep writes ai_audit.content_hash matching audit_content_hash.
            good_keep = AssessmentRefreshProposal(
                record_id="H-001",
                record_type="hypothesis",
                is_locked=False,
                existing_frontmatter=h_unaudited,
                existing_body=HYPOTHESIS_BODY,
                updated_frontmatter=dict(h_unaudited),
                updated_body=HYPOTHESIS_BODY,
                verdict="keep",
                agreement="agreed_with_caveats",
                auditor_notes="Checked.",
            )
            run_assessment_refresh_guardrail(
                AssessmentRefreshReport("test", ["H-001"], [good_keep]),
                existing_hypotheses=hs,
                existing_evidence=ev,
                hypotheses_dir=h_dir,
                questions_dir=q_dir,
                generator_model="gen-model",
                auditor_model="aud-model",
                run_date="2026-12-18",
            )
            self.assertEqual(good_keep.guardrail_errors, [])
            expected_hash = audit_content_hash(good_keep.updated_frontmatter, HYPOTHESIS_BODY, ev)
            self.assertEqual(good_keep.updated_frontmatter["ai_audit"]["content_hash"], expected_hash)

            # no_change with existing valid hash-matching audit preserves it cleanly.
            h_audited = dict(good_keep.updated_frontmatter)
            ok_no_change = AssessmentRefreshProposal(
                record_id="H-001",
                record_type="hypothesis",
                is_locked=False,
                existing_frontmatter=h_audited,
                existing_body=HYPOTHESIS_BODY,
                updated_frontmatter=dict(h_audited),
                updated_body=HYPOTHESIS_BODY,
                verdict="no_change",
            )
            run_assessment_refresh_guardrail(
                AssessmentRefreshReport("test", ["H-001"], [ok_no_change]),
                existing_hypotheses=hs,
                existing_evidence=ev,
                hypotheses_dir=h_dir,
                questions_dir=q_dir,
                generator_model="other-gen",
                auditor_model="other-aud",
                run_date="2026-12-19",
            )
            self.assertEqual(ok_no_change.guardrail_errors, [])
            self.assertEqual(ok_no_change.updated_frontmatter["ai_audit"], h_audited["ai_audit"])

    def test_maintenance_audit_command_dry_run_preserve_and_revise_flow(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            lib = Library(root / "library")
            self.addCleanup(lib.db.close)
            h_dir = root / "hypotheses"
            q_dir = root / "questions"
            e_dir = root / "evidence"
            for d in (h_dir, q_dir, e_dir):
                d.mkdir()

            ev_fm = _sample_evidence()
            ev_body = "## Study design\n\nSetup.\n\n## Observation & Limits\n\nLimits.\n"
            ev_fm["ai_audit"]["content_hash"] = audit_content_hash(ev_fm, ev_body)
            ev_path = e_dir / "E-010.md"
            ev_path.write_text(dump_markdown_frontmatter(ev_fm, ev_body), encoding="utf-8")
            evidence = {"E-010": {**ev_fm, "_body": ev_body, "_path": ev_path}}

            h1_fm = _sample_hypothesis("H-001")
            h1_path = h_dir / "H-001.md"
            h1_path.write_text(dump_markdown_frontmatter(h1_fm, HYPOTHESIS_BODY), encoding="utf-8")

            h2_fm = _sample_hypothesis("H-002")
            h2_fm["ai_audit"] = {
                "generator": "gen-model",
                "auditor": "aud-model",
                "agreement": "agreed",
                "last_run": "2026-12-18",
                "content_hash": audit_content_hash(h2_fm, HYPOTHESIS_BODY, evidence),
            }
            h2_path = h_dir / "H-002.md"
            h2_path.write_text(dump_markdown_frontmatter(h2_fm, HYPOTHESIS_BODY), encoding="utf-8")

            hypotheses = {
                "H-001": {**h1_fm, "_body": HYPOTHESIS_BODY, "_path": h1_path},
                "H-002": {**h2_fm, "_body": HYPOTHESIS_BODY, "_path": h2_path},
            }

            # 1. Dry-run finds only H-001 (missing audit) and stages nothing.
            dry_log = []
            found = audit_records(
                lib,
                hypotheses=hypotheses,
                questions={},
                experiments={},
                evidence=evidence,
                missing_only=True,
                dry_run=True,
                log=dry_log,
                hypotheses_dir=h_dir,
                questions_dir=q_dir,
                evidence_dir=e_dir,
            )
            self.assertEqual([rid for rid, _ in found], ["H-001"])
            self.assertFalse((lib.path / "review" / "H-001.md").exists())

            # 2. Passing audit preserves exact text and stages with content_hash.
            gen = CapturingClient("gen-model", lambda _s, _u: {})
            aud_pass = CapturingClient(
                "aud-model",
                lambda _s, _u: {
                    "verdict": "keep",
                    "agreement": "agreed",
                    "auditor_notes": "Balanced and grounded.",
                },
            )
            pass_log = []
            audit_records(
                lib,
                hypotheses=hypotheses,
                questions={},
                experiments={},
                evidence=evidence,
                missing_only=True,
                dry_run=False,
                models=(None, gen, aud_pass),
                log=pass_log,
                hypotheses_dir=h_dir,
                questions_dir=q_dir,
                evidence_dir=e_dir,
            )
            staged_fm, staged_body = parse_markdown_frontmatter((lib.path / "review" / "H-001.md").read_text())
            self.assertEqual(staged_body.strip(), HYPOTHESIS_BODY.strip())
            self.assertEqual(
                staged_fm["ai_audit"]["content_hash"],
                audit_content_hash(staged_fm, staged_body, evidence),
            )
            self.assertEqual(gen.calls, [])

            # 3. Failing initial audit runs reviser and stages proposed corrections.
            (lib.path / "review" / "H-001.md").unlink()
            aud_replies = iter(
                [
                    {
                        "verdict": "revise",
                        "agreement": "disagreed",
                        "auditor_notes": "Note that E-010 used AI judges only.",
                    },
                    {
                        "verdict": "keep",
                        "agreement": "agreed_with_caveats",
                        "auditor_notes": "Revised assessment addresses judge mismatch.",
                    },
                ]
            )
            gen_revise = CapturingClient(
                "gen-model",
                lambda _s, _u: {
                    "current_assessment_markdown": (
                        "Evidence (`E-010`) comes from AI-judge reading tasks only; "
                        "no independent replication identified."
                    ),
                    "change_summary": "Clarified AI-judge scope limit.",
                },
            )
            aud_revise = CapturingClient("aud-model", lambda _s, _u: next(aud_replies))
            audit_records(
                lib,
                hypotheses=hypotheses,
                questions={},
                experiments={},
                evidence=evidence,
                missing_only=True,
                dry_run=False,
                models=(None, gen_revise, aud_revise),
                log=[],
                hypotheses_dir=h_dir,
                questions_dir=q_dir,
                evidence_dir=e_dir,
            )
            rev_fm, rev_body = parse_markdown_frontmatter((lib.path / "review" / "H-001.md").read_text())
            self.assertIn("AI-judge reading tasks only", rev_body)
            self.assertIn("## What would change the assessment", rev_body)
            self.assertEqual(
                rev_fm["ai_audit"]["content_hash"],
                audit_content_hash(rev_fm, rev_body, evidence),
            )

    def test_directly_reviewed_papers_included_even_without_target_overlap(self):
        evidence = {rid: _sample_evidence(id=rid) for rid in ("E-010", "E-011", "E-012")}
        question = {"id": "Q-001", "related_hypotheses": ["H-002"],
                    "reviewed_sources": [{"evidence_id": "E-010"}],
                    "prior_work": {"evidence_id": "E-011"}}
        rows = _collect_linked_evidence({"H-002"}, evidence, question)
        self.assertEqual([r["evidence_id"] for r in rows], ["E-010", "E-011"])
        original = audit_content_hash(question, "", evidence)
        evidence.pop("E-012")
        self.assertEqual(original, audit_content_hash(question, "", evidence))
        evidence.pop("E-011")
        self.assertNotEqual(original, audit_content_hash(question, "", evidence))

    def test_prompts_include_applicability_and_assessment_audit_checks(self):
        ev_auditor = CapturingClient(
            "aud-model",
            lambda _s, _u: {"agreement": "agreed", "auditor_notes": "OK."},
        )
        candidate = CandidateSource(
            "arxiv:2601.01010", "Study", ["A. Author"], 2026,
            "https://arxiv.org/abs/2601.01010", "Abstract", "Full text.", "2601.01010",
        )
        run_adversarial_auditor(ev_auditor, candidate, _sample_evidence(), "## Study design\nTest.", STYLE_GUIDE_FILE)
        ev_sys = ev_auditor.calls[0][0]
        for phrase in (
            "human vs AI judges",
            "training-time vs inference-time",
            "equal-budget vs unequal-budget",
            "verifiable vs open-ended",
            "laboratory demonstrations vs deployment conditions",
            "statistical non-significance vs demonstrated equivalence",
        ):
            self.assertIn(phrase, ev_sys)

        assess_auditor = CapturingClient(
            "aud-model",
            lambda _s, _u: {"verdict": "keep", "agreement": "agreed", "auditor_notes": "OK."},
        )
        prop = AssessmentRefreshProposal(
            record_id="H-001",
            record_type="hypothesis",
            is_locked=False,
            existing_frontmatter=_sample_hypothesis(),
            existing_body=HYPOTHESIS_BODY,
            updated_frontmatter=_sample_hypothesis(),
            updated_body=HYPOTHESIS_BODY,
            verdict="pending",
        )
        run_assessment_auditor(assess_auditor, proposal=prop, evidence={"E-010": _sample_evidence()}, style_guide_file=STYLE_GUIDE_FILE)
        assess_sys = assess_auditor.calls[0][0]
        self.assertIn(
            "Does the assessment imply broader replication or independence than the study designs justify?",
            assess_sys,
        )
        self.assertIn("## What would change the assessment", assess_sys)


if __name__ == "__main__":
    unittest.main()
