"""Deterministic guardrail: quote verification, schema checks, and HARD human_locked enforcement."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .library import digest
from .models import (
    AssessmentRefreshReport,
    DiscoveryReport,
    HypothesisProposalReport,
    load_contributors,
    load_existing_evidence,
    load_existing_hypotheses,
    parse_markdown_frontmatter,
    validate_evidence_frontmatter,
    validate_experiment_frontmatter,
    validate_hypothesis_frontmatter,
    validate_question_frontmatter,
)


SUCCESSFUL_AUDIT_AGREEMENTS = frozenset({"agreed", "agreed_with_caveats"})


def reviewed_papers(record_fm: dict[str, Any]) -> set[str]:
    """Sources cited directly in a question or prior-work comparison."""
    target_e_ids = {row["evidence_id"] for row in record_fm.get("reviewed_sources") or []}
    prior_id = (record_fm.get("prior_work") or {}).get("evidence_id")
    if prior_id:
        target_e_ids.add(prior_id)
    return target_e_ids


def _supporting_evidence_links(
    record_fm: dict[str, Any],
    evidence: dict[str, dict[str, Any]] | None,
) -> list[dict[str, Any]]:
    """Extract material frontmatter of supporting evidence links for audit hashing."""
    rec_id = str(record_fm.get("id", ""))
    if rec_id.startswith("E-"):
        return [
            {k: v for k, v in link.items() if k not in ("edge_tier", "human_locked", "verified_by")}
            for link in (record_fm.get("links") or [])
            if isinstance(link, dict)
        ]
    if not evidence:
        return []
    target_h_ids: set[str] = set()
    target_e_ids = reviewed_papers(record_fm)
    if rec_id.startswith("H-"):
        target_h_ids = {rec_id}
    elif rec_id.startswith("Q-"):
        target_h_ids = {str(h) for h in (record_fm.get("related_hypotheses") or [])}
    elif rec_id.startswith("X-"):
        targets = record_fm.get("targets") or {}
        if isinstance(targets, dict):
            for t in targets.get("tests") or []:
                if str(t).startswith("H-"):
                    target_h_ids.add(str(t))
            for d in targets.get("distinguishes") or []:
                target_h_ids.add(str(d))
            for r in targets.get("replicates") or []:
                target_e_ids.add(str(r))
    rows: list[dict[str, Any]] = []
    for e_id, ev in sorted(evidence.items()):
        if not isinstance(ev, dict):
            continue
        for link in ev.get("links") or []:
            if not isinstance(link, dict):
                continue
            tgt = str(link.get("target", "")).strip()
            if tgt in target_h_ids or e_id in target_e_ids:
                clean_link = {
                    k: v for k, v in link.items() if k not in ("edge_tier", "human_locked", "verified_by")
                }
                rows.append(
                    {
                        "evidence_id": e_id,
                        "publication_status": ev.get("publication_status"),
                        "baseline_quality": ev.get("baseline_quality"),
                        "replication_status": ev.get("replication_status"),
                        "link": clean_link,
                    }
                )
    rows.sort(
        key=lambda row: (
            row["evidence_id"],
            str(row["link"].get("finding_id", "")),
            str(row["link"].get("target", "")),
            str(row["link"].get("section_anchor", "")),
            str(row["link"].get("relation", "")),
        )
    )
    return rows


def audit_content_hash(
    record_fm: dict[str, Any],
    record_body: str | None = None,
    evidence: dict[str, dict[str, Any]] | None = None,
) -> str:
    """Return sha256 hex digest of assessment text plus supporting evidence link frontmatter."""
    body = record_body if record_body is not None else str(record_fm.get("_body", ""))
    rec_id = str(record_fm.get("id", ""))
    payload: dict[str, Any] = {
        "id": rec_id,
        "title": str(record_fm.get("title", "")).strip(),
        "body": body.strip(),
        "supporting_links": _supporting_evidence_links(record_fm, evidence),
    }
    if rec_id.startswith("H-"):
        payload["decision_summary"] = str(record_fm.get("decision_summary", "")).strip()
    elif rec_id.startswith("Q-"):
        payload["summary"] = str(record_fm.get("summary", "")).strip()
        payload["reviewed_sources"] = record_fm.get("reviewed_sources") or []
    elif rec_id.startswith("X-"):
        payload["summary"] = str(record_fm.get("summary", "")).strip()
        payload["readiness"] = record_fm.get("readiness")
    elif rec_id.startswith("E-"):
        payload["summary"] = str(record_fm.get("summary", "")).strip()
        payload["evidence_type"] = record_fm.get("evidence_type")
        payload["publication_status"] = record_fm.get("publication_status")
        payload["baseline_quality"] = record_fm.get("baseline_quality")
        payload["replication_status"] = record_fm.get("replication_status")
    # Match src/lib/audit-hash.mjs. A search log or credit edit alone is immaterial.
    for field in ("prior_work", "targets", "related_hypotheses", "publication", "source_url"):
        if record_fm.get(field) is not None:
            payload[field] = record_fm[field]
    if (record_fm.get("coverage") or {}).get("sha256"):
        payload["source_sha256"] = record_fm["coverage"]["sha256"]
    return digest(json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str))


def has_successful_audit(record_fm: dict[str, Any]) -> bool:
    """True iff the record has an ai_audit with agreement agreed or agreed_with_caveats."""
    audit = record_fm.get("ai_audit")
    if not isinstance(audit, dict):
        return False
    return str(audit.get("agreement", "")) in SUCCESSFUL_AUDIT_AGREEMENTS


def audit_staleness_reason(
    record_fm: dict[str, Any],
    record_body: str | None = None,
    evidence: dict[str, dict[str, Any]] | None = None,
) -> str | None:
    """Return None when the record has a current successful audit, otherwise a short reason."""
    audit = record_fm.get("ai_audit")
    if not isinstance(audit, dict):
        return "missing ai_audit"
    agreement = str(audit.get("agreement", ""))
    if agreement not in SUCCESSFUL_AUDIT_AGREEMENTS:
        return f"unsuccessful ai_audit agreement ({agreement or 'none'})"
    stored_hash = audit.get("content_hash")
    if not isinstance(stored_hash, str) or not stored_hash:
        return "missing ai_audit.content_hash"
    if stored_hash != audit_content_hash(record_fm, record_body, evidence):
        return "stale ai_audit.content_hash"
    return None


def has_current_audit(
    record_fm: dict[str, Any],
    record_body: str | None = None,
    evidence: dict[str, dict[str, Any]] | None = None,
) -> bool:
    """True iff the record has a successful ai_audit whose content_hash matches current content + evidence."""
    return audit_staleness_reason(record_fm, record_body, evidence) is None


class HumanLockViolation(PermissionError):
    """Hard failure raised whenever an automated agent attempts to edit a human_locked record or edge."""


@dataclass
class LockedConflictFlag:
    """Generated when a new AI Evidence node may affect a human-locked Hypothesis."""

    evidence_id: str
    evidence_citation: str
    target_hypothesis_id: str
    relation: str
    section_anchor: str
    maintainers: list[str]
    implication: str


@dataclass
class GuardrailReport:
    """Result of deterministic validation on a proposed Evidence record."""

    passed: bool
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    locked_conflicts: list[LockedConflictFlag] = field(default_factory=list)


_LIGATURE_MAP = str.maketrans(
    {
        "\ufb00": "ff",
        "\ufb01": "fi",
        "\ufb02": "fl",
        "\ufb03": "ffi",
        "\ufb04": "ffl",
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u2013": "-",
        "\u2014": "-",
        "\u2212": "-",
        "\u00ad": "",  # soft hyphen
    }
)


def _normalize_whitespace(text: str) -> str:
    cleaned = text.translate(_LIGATURE_MAP)
    cleaned = re.sub(r"(?<=[^\W\d_])-[ \t]*\n\s*(?=[^\W\d_])", "", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip().lower().replace(r"\%", "%")
    # Match LaTeX delimiters and PDF typesetting spaces, preserving the symbols.
    cleaned = re.sub(r"\$([^$\d]{0,80}\\[a-z]+[^$\d]{0,80})\$", r"\1", cleaned)
    cleaned = re.sub(r"(?<=}) +(?=-[a-z])", "", cleaned)
    cleaned = re.sub(r"\( +", "(", cleaned)
    cleaned = re.sub(r" +(?=[),:;!?])", "", cleaned)
    return re.sub(r" +\.(?!\d)", ".", cleaned)


def _quote_matches(quote: str, source: str) -> bool:
    # Do not let a substring start inside a signed number or end inside a quantity.
    pattern = re.escape(quote)
    if quote[0].isdigit():
        pattern = r"(?<![\d+.,-])" + pattern
    if quote[-1].isdigit():
        pattern += r"(?![\d%]|[.,]\d)"
    for match in re.finditer(pattern, source):
        if quote[0].isdigit() and source[:match.start()].rstrip().endswith(("-", "+")):
            continue
        return True
    return False


def verify_verbatim_quotes(frontmatter: dict[str, Any], raw_source_text: str) -> list[str]:
    """Ensure every non-empty verbatim_quote actually appears in the fetched source text."""
    errors: list[str] = []
    norm_source = _normalize_whitespace(raw_source_text)
    # Only skip bracketed references between words in the source. Never erase
    # numbers from the supplied quote or strip mathematical punctuation.
    without_refs = re.sub(r"(?<=[a-z]) \[\d+(?:, *\d+)*\] (?=[a-z])", " ", norm_source)
    for i, link in enumerate(frontmatter.get("links", [])):
        quote = str(link.get("verbatim_quote", "")).strip()
        if not quote:
            continue
        norm_quote = _normalize_whitespace(quote)
        if len(norm_quote) < 12:
            errors.append(
                f"links[{i}].verbatim_quote is too short ({len(norm_quote)} chars) to serve as an anchor."
            )
            continue
        if _quote_matches(norm_quote, norm_source):
            continue
        if without_refs != norm_source and _quote_matches(norm_quote, without_refs):
            continue
        errors.append(
            f"links[{i}].verbatim_quote was NOT found verbatim in fetched source text: {quote[:100]!r}"
        )
    return errors


def assert_no_locked_file_edit(target_path: Path) -> None:
    """HARD GUARDRAIL: Refuse any automated overwrite of a human_locked (Tier 2/3) file or locked edge."""
    if not target_path.exists():
        return
    fm, _ = parse_markdown_frontmatter(target_path.read_text(encoding="utf-8"))
    if fm.get("human_locked") is True or fm.get("trust_tier") in (2, 3):
        raise HumanLockViolation(
            f"BLOCKED: Automated agent attempted to modify human-locked file {target_path.name} "
            f"(trust_tier={fm.get('trust_tier')}, verified_by={fm.get('verified_by', [])})."
        )
    for i, link in enumerate(fm.get("links", [])):
        if isinstance(link, dict) and (link.get("human_locked") is True or link.get("edge_tier") in (2, 3)):
            raise HumanLockViolation(
                f"BLOCKED: Automated agent attempted to modify {target_path.name}, which contains "
                f"a human-locked edge links[{i}] -> {link.get('target')}."
            )


def detect_locked_hypothesis_conflicts(
    evidence_frontmatter: dict[str, Any],
    existing_hypotheses: dict[str, dict[str, Any]],
) -> list[LockedConflictFlag]:
    """Flag any link from a new Evidence record targeting a human-locked Hypothesis."""
    flags: list[LockedConflictFlag] = []
    ev_id = str(evidence_frontmatter.get("id", "E-???"))
    citation = str(evidence_frontmatter.get("citation", "Unknown"))
    for link in evidence_frontmatter.get("links", []):
        target_id = str(link.get("target", ""))
        target = existing_hypotheses.get(target_id)
        if target and (target.get("human_locked") is True or target.get("trust_tier") in (2, 3)):
            flags.append(
                LockedConflictFlag(
                    evidence_id=ev_id,
                    evidence_citation=citation,
                    target_hypothesis_id=target_id,
                    relation=str(link.get("relation", "")),
                    section_anchor=str(link.get("section_anchor", "")),
                    maintainers=[str(m) for m in target.get("verified_by", [])],
                    implication=str(link.get("implication", "")),
                )
            )
    return flags


def run_evidence_guardrail(
    frontmatter: dict[str, Any],
    raw_source_text: str,
    existing_hypotheses: dict[str, dict[str, Any]],
    target_content_path: Path,
    allow_staging_tier0: bool = False,
    new_record: bool = False,
) -> GuardrailReport:
    """Run all deterministic checks on an agent-proposed Evidence record."""
    # 1. Hard check: agents may NEVER overwrite a locked file or locked edge.
    assert_no_locked_file_edit(target_content_path)

    errors: list[str] = []
    warnings: list[str] = []

    # 2. Agents may never self-promote to Tier 2/3 or set human_locked: true.
    if frontmatter.get("human_locked") is True or frontmatter.get("trust_tier") in (2, 3):
        errors.append("Automated agents cannot set trust_tier >= 2 or human_locked: true.")
    for i, link in enumerate(frontmatter.get("links", [])):
        if link.get("human_locked") is True or link.get("edge_tier") in (2, 3):
            errors.append(f"Automated agents cannot lock links[{i}] (edge_tier >= 2 / human_locked: true).")

    # 3. Schema + valid Hypothesis ID checks.
    errors.extend(
        validate_evidence_frontmatter(
            frontmatter,
            valid_hypothesis_ids=set(existing_hypotheses.keys()),
            allow_staging_tier0=allow_staging_tier0,
            new_record=new_record,
            warnings=warnings,
        )
    )

    # 4. Deterministic verbatim quote verification.
    errors.extend(verify_verbatim_quotes(frontmatter, raw_source_text))

    # 5. URL sanity check.
    url = str(frontmatter.get("source_url", ""))
    if not (url.startswith("https://") or url.startswith("http://")):
        errors.append(f"source_url must start with http:// or https:// (got {url!r}).")

    # 6. Flag any links that touch human-locked hypotheses (allowed, but requires maintainer notification).
    conflicts = detect_locked_hypothesis_conflicts(frontmatter, existing_hypotheses)
    for c in conflicts:
        warnings.append(
            f"New evidence {c.evidence_id} ({c.relation}) targets human-locked {c.target_hypothesis_id}; "
            f"do not edit {c.target_hypothesis_id} — notify maintainer(s): {', '.join(c.maintainers)}."
        )

    return GuardrailReport(
        passed=len(errors) == 0,
        errors=errors,
        warnings=warnings,
        locked_conflicts=conflicts,
    )


def audit_content_governance(
    hypotheses_dir: Path,
    evidence_dir: Path,
    contributors_file: Path,
) -> list[str]:
    """Mirror src/lib/graph.ts governance checks (can_lock allowlist + author COI rule) in Python."""
    errors: list[str] = []
    contributors = load_contributors(contributors_file)
    hypotheses = load_existing_hypotheses(hypotheses_dir)
    evidence = load_existing_evidence(evidence_dir)

    def _check_reviewers(
        label: str,
        locked: bool,
        verified_by: list[str],
        author_ids: list[str] | None = None,
    ) -> None:
        author_ids = author_ids or []
        if locked and not verified_by:
            errors.append(f"{label}: human_locked: true requires verified_by.")
            return
        for r_id in verified_by:
            c = contributors.get(r_id)
            if not c:
                errors.append(f"{label}: unknown verified_by contributor '{r_id}'.")
            elif locked and not c.get("can_lock"):
                errors.append(f"{label}: contributor '{r_id}' does not have can_lock: true.")
        if locked and author_ids and verified_by:
            independent = [r for r in verified_by if r not in author_ids]
            if not independent:
                errors.append(f"{label}: COI violation — locked solely by paper author(s) {verified_by}.")

    for h_id, h in hypotheses.items():
        _check_reviewers(h_id, bool(h.get("human_locked")), list(h.get("verified_by", [])))

    for e_id, e in evidence.items():
        author_ids = list(e.get("author_contributor_ids", []))
        _check_reviewers(e_id, bool(e.get("human_locked")), list(e.get("verified_by", [])), author_ids)
        for i, link in enumerate(e.get("links", [])):
            _check_reviewers(
                f"{e_id}.links[{i}]->{link.get('target')}",
                bool(link.get("human_locked")),
                list(link.get("verified_by", [])),
                author_ids,
            )

    return errors


def run_discovery_guardrail(
    report: DiscoveryReport,
    existing_hypotheses: dict[str, dict[str, Any]],
    existing_questions: dict[str, dict[str, Any]],
    existing_evidence: dict[str, dict[str, Any]],
    questions_dir: Path,
    experiments_dir: Path,
    generator_model: str,
    auditor_model: str,
    run_date: str,
) -> DiscoveryReport:
    """Validate and enforce hard-lock / schema rules on all proposed Q-xxx and X-xxx."""
    valid_h = set(existing_hypotheses.keys())
    valid_e = set(existing_evidence.keys())
    valid_q = set(existing_questions.keys())

    # First pass: validate Questions (so kept Q-xxx IDs can be referenced by X-xxx targets.tests)
    for q in report.questions:
        if q.verdict == "drop":
            continue
        target_path = questions_dir / f"{q.question_id}.md"
        assert_no_locked_file_edit(target_path)

        if q.verdict == "keep":
            q.frontmatter["trust_tier"] = 1
        else:
            q.frontmatter["trust_tier"] = 0

        q.frontmatter["ai_audit"] = {
            "generator": generator_model,
            "auditor": auditor_model,
            "agreement": "agreed" if q.verdict == "keep" else "agreed_with_caveats",
            "last_run": run_date,
            "content_hash": audit_content_hash(q.frontmatter, q.body, existing_evidence),
        }
        if q.auditor_notes:
            q.frontmatter["ai_audit"]["auditor_notes"] = q.auditor_notes

        errs: list[str] = []
        if q.frontmatter.get("human_locked") is True or q.frontmatter.get("trust_tier") in (2, 3):
            errs.append("Automated agents cannot set trust_tier >= 2 or human_locked: true.")
        errs.extend(
            validate_question_frontmatter(
                q.frontmatter,
                valid_hypothesis_ids=valid_h,
                allow_staging_tier0=(q.verdict != "keep"),
                valid_evidence_ids=valid_e,
            )
        )
        q.guardrail_errors = errs
        if not errs and q.verdict == "keep":
            valid_q.add(q.question_id)

    # Second pass: validate Experiments
    for x in report.experiments:
        if x.verdict == "drop":
            continue
        target_path = experiments_dir / f"{x.experiment_id}.md"
        assert_no_locked_file_edit(target_path)

        if x.verdict == "keep":
            x.frontmatter["trust_tier"] = 1
        else:
            x.frontmatter["trust_tier"] = 0

        x.frontmatter["ai_audit"] = {
            "generator": generator_model,
            "auditor": auditor_model,
            "agreement": "agreed" if x.verdict == "keep" else "agreed_with_caveats",
            "last_run": run_date,
            "content_hash": audit_content_hash(x.frontmatter, x.body, existing_evidence),
        }
        if x.auditor_notes:
            x.frontmatter["ai_audit"]["auditor_notes"] = x.auditor_notes

        errs = []
        if x.frontmatter.get("human_locked") is True or x.frontmatter.get("trust_tier") in (2, 3):
            errs.append("Automated agents cannot set trust_tier >= 2 or human_locked: true.")
        errs.extend(
            validate_experiment_frontmatter(
                x.frontmatter,
                valid_hypothesis_ids=valid_h,
                valid_question_ids=valid_q,
                valid_evidence_ids=valid_e,
                allow_staging_tier0=(x.verdict != "keep"),
            )
        )
        x.guardrail_errors = errs

    return report


def run_hypothesis_proposal_guardrail(
    report: HypothesisProposalReport,
    existing_hypotheses: dict[str, dict[str, Any]],
    hypotheses_dir: Path,
    generator_model: str,
    auditor_model: str,
    run_date: str,
) -> HypothesisProposalReport:
    """Validate and enforce hard-lock / schema rules on proposed H-xxx drafts (staging only)."""
    valid_h = set(existing_hypotheses.keys())

    for prop in report.proposals:
        if prop.verdict == "drop":
            continue
        target_path = hypotheses_dir / f"{prop.hypothesis_id}.md"
        assert_no_locked_file_edit(target_path)

        # Keep proposals at Tier 1 if auditor said 'keep' (ready for human mv into content/hypotheses/),
        # otherwise Tier 0 so it cannot be accidentally moved without editing.
        prop.frontmatter["trust_tier"] = 1 if prop.verdict == "keep" else 0
        prop.frontmatter["human_locked"] = False
        prop.frontmatter["ai_audit"] = {
            "generator": generator_model,
            "auditor": auditor_model,
            "agreement": "agreed" if prop.verdict == "keep" else "agreed_with_caveats",
            "last_run": run_date,
            "content_hash": audit_content_hash(prop.frontmatter, prop.body),
        }
        if prop.auditor_notes:
            prop.frontmatter["ai_audit"]["auditor_notes"] = prop.auditor_notes

        errs: list[str] = []
        if prop.frontmatter.get("human_locked") is True or prop.frontmatter.get("trust_tier") in (2, 3):
            errs.append("Automated agents cannot set trust_tier >= 2 or human_locked: true.")
        errs.extend(
            validate_hypothesis_frontmatter(
                prop.frontmatter,
                valid_hypothesis_ids=valid_h,
                allow_staging_tier0=True,
            )
        )
        prop.guardrail_errors = errs
        if not errs and prop.verdict == "keep":
            valid_h.add(prop.hypothesis_id)

    return report


def _extract_section_text(body: str, heading_prefix: str) -> str | None:
    pattern = re.compile(
        rf"^##\s+{re.escape(heading_prefix)}[^\n]*\n(.*?)(?=^##\s+|\Z)",
        flags=re.MULTILINE | re.DOTALL | re.IGNORECASE,
    )
    match = pattern.search(body)
    return match.group(1).strip() if match else None


def run_assessment_refresh_guardrail(
    report: AssessmentRefreshReport,
    *,
    existing_hypotheses: dict[str, dict[str, Any]],
    existing_evidence: dict[str, dict[str, Any]],
    hypotheses_dir: Path,
    questions_dir: Path,
    generator_model: str,
    auditor_model: str,
    run_date: str,
) -> AssessmentRefreshReport:
    """Enforce hard human-lock protection, immutable fields, and citation validity on assessment refreshes."""
    valid_h = set(existing_hypotheses.keys())

    for prop in report.proposals:
        if prop.is_locked:
            # Hard policy: locked records are advisory-only; never alter frontmatter or body.
            prop.verdict = "advisory_only"
            prop.updated_frontmatter = dict(prop.existing_frontmatter)
            prop.updated_body = prop.existing_body
            prop.guardrail_errors = []
            continue

        if prop.verdict == "drop":
            continue

        target_path = (
            hypotheses_dir / f"{prop.record_id}.md"
            if prop.record_type == "hypothesis"
            else questions_dir / f"{prop.record_id}.md"
        )
        assert_no_locked_file_edit(target_path)

        # Start from existing frontmatter so immutable fields (title, status, relations, trust_tier, etc.)
        # can NEVER be mutated by the LLM.
        updated_fm = dict(prop.existing_frontmatter)
        errs: list[str] = []

        if updated_fm.get("human_locked") is True or updated_fm.get("trust_tier") in (2, 3):
            errs.append("Automated agents cannot modify human_locked or Tier 2/3 records.")

        if prop.verdict == "no_change":
            if not has_current_audit(prop.existing_frontmatter, prop.existing_body, existing_evidence):
                errs.append(
                    f"{prop.record_id}: no_change verdict cannot be accepted without a current, "
                    "hash-matching successful ai_audit."
                )
            else:
                updated_fm["last_checked"] = run_date
        elif prop.verdict == "keep":
            updated_fm["last_checked"] = run_date
            if prop.agreement not in SUCCESSFUL_AUDIT_AGREEMENTS:
                errs.append(
                    f"{prop.record_id}: cannot record a cross-checked audit with agreement='{prop.agreement}'."
                )
            elif prop.record_type in ("hypothesis", "question"):
                ai_audit: dict[str, Any] = {
                    "generator": generator_model,
                    "auditor": auditor_model,
                    "agreement": prop.agreement,
                    "last_run": run_date,
                    "content_hash": audit_content_hash(updated_fm, prop.updated_body, existing_evidence),
                }
                if prop.auditor_notes:
                    ai_audit["auditor_notes"] = prop.auditor_notes
                updated_fm["ai_audit"] = ai_audit

        # Validate that cited E-xxx IDs in the updated body are actually linked to this record (or pre-existing).
        if prop.record_type == "hypothesis":
            target_h_ids = {prop.record_id}
        else:
            target_h_ids = {str(h) for h in updated_fm.get("related_hypotheses", [])}

        linked_e_ids = reviewed_papers(updated_fm).intersection(existing_evidence)
        for e_id, ev in existing_evidence.items():
            for link in ev.get("links", []) or []:
                if str(link.get("target", "")).strip() in target_h_ids:
                    linked_e_ids.add(e_id)
        prior_e_ids = set(re.findall(r"\bE-\d{3}\b", prop.existing_body))
        cited_e_ids = set(re.findall(r"\bE-\d{3}\b", prop.updated_body))
        hallucinated = sorted(cited_e_ids - linked_e_ids - prior_e_ids)
        if hallucinated:
            errs.append(
                f"Updated assessment cites unlinked/unknown evidence ID(s): {', '.join(hallucinated)}"
            )

        if prop.record_type == "hypothesis":
            for preserved_heading in ("Decision affected", "Scope and dependencies"):
                orig_sec = _extract_section_text(prop.existing_body, preserved_heading)
                new_sec = _extract_section_text(prop.updated_body, preserved_heading)
                if orig_sec is not None and orig_sec != new_sec:
                    errs.append(f"Automated refresh must not alter `## {preserved_heading}`.")
            errs.extend(
                validate_hypothesis_frontmatter(
                    updated_fm,
                    valid_hypothesis_ids=valid_h,
                    allow_staging_tier0=False,
                )
            )
        else:
            errs.extend(
                validate_question_frontmatter(
                    updated_fm,
                    valid_hypothesis_ids=valid_h,
                    allow_staging_tier0=False,
                    valid_evidence_ids=set(existing_evidence.keys()),
                )
            )

        prop.updated_frontmatter = updated_fm
        prop.guardrail_errors = errs

    return report
