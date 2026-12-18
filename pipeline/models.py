"""Strict schema models and Markdown+YAML helpers mirroring src/lib/schema.ts."""

from __future__ import annotations

import json
import re
import subprocess
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

import yaml

ID_PATTERNS = {
    "hypothesis": re.compile(r"^H-\d{3}$"),
    "evidence": re.compile(r"^E-\d{3}$"),
    "experiment": re.compile(r"^X-\d{3}$"),
    "question": re.compile(r"^Q-\d{3}$"),
}
ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
FINDING_ID_RE = re.compile(r"^E-\d{3}-F[a-f0-9]+$")

ALLOWED_EVIDENCE_TYPES = {
    "empirical_study",
    "replication",
    "theoretical_argument",
    "proof",
    "unpublished_observation",
}
ALLOWED_PUBLICATION_STATUS = {"peer_reviewed", "preprint", "blog_post", "unpublished", "unknown"}
ALLOWED_BASELINE_QUALITY = {
    "matched_baseline",
    "basic_baseline",
    "no_baseline",
    "not_applicable",
    "unknown",
}
ALLOWED_REPLICATION_STATUS = {
    "independently_replicated",
    "single_study",
    "not_applicable",
}
NEW_EVIDENCE_RELATIONS = {"supports", "challenges", "inconclusive"}
LEGACY_EVIDENCE_RELATIONS = {"limits_scope", "indirect"}
ALLOWED_EVIDENCE_RELATIONS = NEW_EVIDENCE_RELATIONS | LEGACY_EVIDENCE_RELATIONS
ALLOWED_APPLICABILITY = {"direct", "partial", "proxy", "background"}
ALLOWED_AUDIT_AGREEMENT = {"agreed", "agreed_with_caveats", "disagreed"}
ALLOWED_HYPOTHESIS_STATUS = {"active", "contested", "needs_experiment", "stub"}
ALLOWED_QUESTION_STATUS = {"open", "partially_resolved", "resolved"}
ALLOWED_EXPERIMENT_STATUS = {"suggested", "planned", "in_progress", "completed", "abandoned"}
ALLOWED_EXPERIMENT_READINESS = {"idea", "designed", "ready_to_run", "piloted"}
ALLOWED_COMPUTE_ESTIMATE = {"low", "medium", "high", "unknown"}
ALLOWED_TIME_ESTIMATE = {"days", "1-2 weeks", "1-2 months", "3+ months", "unknown"}
ALLOWED_MODEL_ACCESS = {"api_only", "open_weights", "frontier_internal", "unknown"}
ALLOWED_EXPERIENCE_LEVEL = {"beginner_friendly", "intermediate", "advanced", "unknown"}


class SchemaValidationError(ValueError):
    """Raised when a Markdown/YAML record violates the site schema."""


def parse_markdown_frontmatter(text: str) -> tuple[dict[str, Any], str]:
    """Split a YAML-frontmatter Markdown document into (frontmatter_dict, body)."""
    if not text.startswith("---\n"):
        raise SchemaValidationError("Markdown file must start with YAML frontmatter ('---').")
    parts = text.split("\n---\n", 1)
    if len(parts) != 2:
        raise SchemaValidationError("Could not find closing '---' for YAML frontmatter.")
    raw_yaml = parts[0][4:]
    body = parts[1].lstrip("\n")
    data = yaml.safe_load(raw_yaml)
    if not isinstance(data, dict):
        raise SchemaValidationError("YAML frontmatter must parse to a mapping.")
    return data, body


def dump_markdown_frontmatter(frontmatter: dict[str, Any], body: str) -> str:
    """Serialize frontmatter and Markdown body in clean, human-readable YAML."""
    dumped = yaml.safe_dump(
        frontmatter,
        sort_keys=False,
        allow_unicode=True,
        width=100,
    ).strip()
    return f"---\n{dumped}\n---\n\n{body.strip()}\n"


@dataclass
class CandidateSource:
    """A fetched paper or post awaiting triage/extraction."""

    source_id: str  # e.g. "arxiv:2407.04622" or URL hash
    title: str
    authors: list[str]
    year: int
    source_url: str
    abstract: str
    full_text: str
    arxiv_id: str | None = None
    origin: str = "inbox"
    version: str = ""
    published: str = ""
    updated: str = ""


@dataclass
class TriageDecision:
    """Output of the fast triage filter."""

    relevant: bool
    score: float
    candidate_hypotheses: list[str]
    reason: str
    proposed_new_hypothesis: str | None = None


@dataclass
class ProposedQuestion:
    """A candidate Open Question (Q-xxx) surfaced by the Question & Gap Discovery pass."""

    question_id: str
    frontmatter: dict[str, Any]
    body: str
    gap_source: str  # e.g., "cross_paper_tension" | "unsupported_branch" | "paper_limitation" | "missing_crux"
    rationale: str
    verdict: str = "keep"  # "keep" | "revise" | "drop"
    auditor_notes: str = ""
    guardrail_errors: list[str] = field(default_factory=list)
    staged_path: Path | None = None
    promoted_path: Path | None = None


@dataclass
class ProposedExperiment:
    """A candidate Experiment Proposal (X-xxx) surfaced by the Question & Gap Discovery pass."""

    experiment_id: str
    frontmatter: dict[str, Any]
    body: str
    gap_source: str
    rationale: str
    verdict: str = "keep"  # "keep" | "revise" | "drop"
    auditor_notes: str = ""
    guardrail_errors: list[str] = field(default_factory=list)
    staged_path: Path | None = None
    promoted_path: Path | None = None


@dataclass
class DiscoveryReport:
    """Full output of a Graph-Level Question & Gap Discovery pass."""

    cluster: str | None
    questions: list[ProposedQuestion] = field(default_factory=list)
    experiments: list[ProposedExperiment] = field(default_factory=list)
    auditor_summary: str = ""


@dataclass
class HypothesisSignal:
    """A persistent raw signal that an alignment paper/agenda may warrant a new H-xxx node."""

    proposed_title: str
    source_id: str
    source_title: str
    source_url: str
    source_origin: str
    abstract_snippet: str
    seen_date: str
    status: str = "pending"  # "pending" | "drafted" | "dismissed"
    drafted_hypothesis_id: str | None = None

    def dedup_key(self) -> tuple[str, str]:
        norm_title = re.sub(r"\s+", " ", self.proposed_title.strip().lower())
        return (self.source_id.strip().lower(), norm_title)


@dataclass
class ProposedHypothesis:
    """A candidate Hypothesis (H-xxx) drafted from accumulated signals for human review."""

    hypothesis_id: str
    frontmatter: dict[str, Any]
    body: str
    source_signals: list[str]
    rationale: str
    matched_signal_keys: list[tuple[str, str]] = field(default_factory=list)
    verdict: str = "keep"  # "keep" | "revise" | "drop"
    auditor_notes: str = ""
    guardrail_errors: list[str] = field(default_factory=list)
    staged_path: Path | None = None


@dataclass
class HypothesisProposalReport:
    """Full output of a Hypothesis Proposal synthesis + adversarial audit pass."""

    cluster: str | None
    proposals: list[ProposedHypothesis] = field(default_factory=list)
    auditor_summary: str = ""
    signals_consumed: int = 0


@dataclass
class AuditResult:
    """Output of the Adversarial Auditor (Model B)."""

    agreement: str  # "agreed" | "agreed_with_caveats" | "disagreed"
    auditor_notes: str
    citation_issues: list[str] = field(default_factory=list)
    framing_issues: list[str] = field(default_factory=list)
    omission_issues: list[str] = field(default_factory=list)
    suggested_revisions: dict[str, Any] = field(default_factory=dict)


def valid_summary(data: dict[str, Any]) -> bool:
    return isinstance(data.get("summary"), str) and len(data["summary"].strip()) >= 10


def _is_http_url(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    cleaned = value.strip()
    return cleaned.startswith(("https://", "http://")) and len(cleaned) > 8 and not any(ch.isspace() for ch in cleaned)


def _validate_aliases(data: dict[str, Any], rec_id: str) -> list[str]:
    errors: list[str] = []
    aliases = data.get("aliases")
    if aliases is None:
        return errors
    if not isinstance(aliases, list):
        return [f"{rec_id}: aliases must be a list of strings."]
    if len(aliases) > 8:
        errors.append(f"{rec_id}: aliases may contain at most 8 entries (got {len(aliases)}).")
    for i, item in enumerate(aliases):
        if not isinstance(item, str) or len(item.strip()) < 2:
            errors.append(f"{rec_id}: aliases[{i}] must be a string of at least 2 characters.")
    return errors


def _validate_ai_audit(data: dict[str, Any], rec_id: str) -> list[str]:
    errors: list[str] = []
    audit = data.get("ai_audit")
    if audit is None:
        return errors
    if not isinstance(audit, dict):
        return [f"{rec_id}: ai_audit must be a mapping."]
    for field_name in ("generator", "auditor"):
        if not isinstance(audit.get(field_name), str):
            errors.append(f"{rec_id}: ai_audit.{field_name} must be a string.")
    if audit.get("agreement") not in ALLOWED_AUDIT_AGREEMENT:
        errors.append(f"{rec_id}: invalid ai_audit.agreement '{audit.get('agreement')}'.")
    if not isinstance(audit.get("last_run"), str) or not ISO_DATE_RE.match(audit["last_run"]):
        errors.append(f"{rec_id}: ai_audit.last_run must be YYYY-MM-DD.")
    if audit.get("auditor_notes") is not None and not isinstance(audit.get("auditor_notes"), str):
        errors.append(f"{rec_id}: ai_audit.auditor_notes must be a string.")
    if "scope" in audit and audit["scope"] not in ("selected_excerpts", "linked_findings"):
        errors.append(f"{rec_id}: unknown ai_audit.scope.")
    content_hash = audit.get("content_hash")
    if content_hash is not None and (not isinstance(content_hash, str) or not SHA256_RE.match(content_hash)):
        errors.append(f"{rec_id}: ai_audit.content_hash must be a 64-character lowercase sha256 hex digest.")
    return errors


def _validate_publication(
    data: dict[str, Any],
    rec_id: str,
    *,
    new_record: bool = False,
    warnings: list[str] | None = None,
) -> list[str]:
    errors: list[str] = []
    pub = data.get("publication")
    if pub is not None:
        if not isinstance(pub, dict):
            errors.append(f"{rec_id}: publication must be a mapping.")
        else:
            if not isinstance(pub.get("venue"), str) or len(pub["venue"].strip()) < 2:
                errors.append(f"{rec_id}: publication.venue must be a string of at least 2 characters.")
            pub_year = pub.get("year")
            if not isinstance(pub_year, int) or isinstance(pub_year, bool) or not (1950 <= pub_year <= 2100):
                errors.append(f"{rec_id}: publication.year must be an integer between 1950 and 2100.")
            if not _is_http_url(pub.get("url")):
                errors.append(f"{rec_id}: publication.url must be a valid http(s) URL.")
            if not isinstance(pub.get("checked"), str) or not ISO_DATE_RE.match(pub["checked"]):
                errors.append(f"{rec_id}: publication.checked must be YYYY-MM-DD.")
            if pub.get("doi") is not None and (not isinstance(pub.get("doi"), str) or not pub["doi"].strip()):
                errors.append(f"{rec_id}: publication.doi must be a non-empty string when provided.")
    if data.get("publication_status") == "peer_reviewed" and not pub:
        msg = f"{rec_id}: publication_status 'peer_reviewed' requires publication metadata."
        if new_record:
            errors.append(msg)
        elif warnings is not None:
            warnings.append(msg)
    return errors


def validate_evidence_frontmatter(
    data: dict[str, Any],
    valid_hypothesis_ids: set[str],
    allow_staging_tier0: bool = False,
    *,
    new_record: bool = False,
    warnings: list[str] | None = None,
) -> list[str]:
    """Validate an Evidence YAML dict against src/lib/schema.ts rules.

    Returns a list of error messages (empty list means valid).
    """
    errors: list[str] = []

    rec_id = str(data.get("id", ""))
    if not ID_PATTERNS["evidence"].match(rec_id):
        errors.append(f"Invalid evidence id '{rec_id}' (expected E-xxx).")

    errors.extend(_validate_aliases(data, rec_id))
    errors.extend(_validate_ai_audit(data, rec_id))

    for req in ("title", "citation", "source_url", "last_checked"):
        if not isinstance(data.get(req), str) or len(str(data.get(req)).strip()) < 3:
            errors.append(f"{rec_id}: missing or invalid string field '{req}'.")

    if not ISO_DATE_RE.match(str(data.get("last_checked", ""))):
        errors.append(f"{rec_id}: last_checked must be YYYY-MM-DD.")

    links = data.get("links")
    locked = data.get("human_locked") or (isinstance(links, list) and any(
        isinstance(link, dict) and link.get("human_locked") for link in links))
    if not locked and not (allow_staging_tier0 and data.get("trust_tier") == 0) and not valid_summary(data):
        errors.append(f"{rec_id}: missing evidence introduction.")

    authors = data.get("authors")
    if not isinstance(authors, list) or len(authors) == 0:
        errors.append(f"{rec_id}: authors must be a non-empty list.")

    year = data.get("year")
    if not isinstance(year, int) or isinstance(year, bool) or not (1950 <= year <= 2100):
        errors.append(f"{rec_id}: year must be an integer between 1950 and 2100.")

    if data.get("evidence_type") not in ALLOWED_EVIDENCE_TYPES:
        errors.append(f"{rec_id}: invalid evidence_type '{data.get('evidence_type')}'.")
    if data.get("publication_status") not in ALLOWED_PUBLICATION_STATUS:
        errors.append(f"{rec_id}: invalid publication_status '{data.get('publication_status')}'.")
    errors.extend(_validate_publication(data, rec_id, new_record=new_record, warnings=warnings))
    if data.get("baseline_quality") not in ALLOWED_BASELINE_QUALITY:
        errors.append(f"{rec_id}: invalid baseline_quality '{data.get('baseline_quality')}'.")
    if data.get("replication_status") not in ALLOWED_REPLICATION_STATUS:
        errors.append(f"{rec_id}: invalid replication_status '{data.get('replication_status')}'.")

    tier = data.get("trust_tier")
    if tier not in (0, 1, 2, 3):
        errors.append(f"{rec_id}: trust_tier must be 0, 1, 2, or 3.")
    elif tier == 0 and not allow_staging_tier0:
        errors.append(f"{rec_id}: Tier 0 drafts cannot be promoted to content/.")

    human_locked = data.get("human_locked")
    if not isinstance(human_locked, bool):
        errors.append(f"{rec_id}: human_locked must be a boolean.")
    if tier in (2, 3) and not human_locked:
        errors.append(f"{rec_id}: Tier {tier} requires human_locked: true.")

    if not isinstance(links, list) or len(links) == 0:
        errors.append(f"{rec_id}: links must be a non-empty list.")
    else:
        for i, link in enumerate(links):
            if not isinstance(link, dict):
                errors.append(f"{rec_id}: links[{i}] must be a mapping.")
                continue
            target = str(link.get("target", ""))
            if target not in valid_hypothesis_ids:
                errors.append(f"{rec_id}: links[{i}].target '{target}' does not exist in content/hypotheses/.")
            relation = link.get("relation")
            if relation not in ALLOWED_EVIDENCE_RELATIONS:
                errors.append(f"{rec_id}: links[{i}].relation '{relation}' is invalid.")
            elif new_record and relation in LEGACY_EVIDENCE_RELATIONS:
                errors.append(
                    f"{rec_id}: links[{i}].relation '{relation}' is legacy; new links must use "
                    "supports|challenges|inconclusive plus applicability."
                )
            applicability = link.get("applicability")
            if applicability is not None:
                if applicability not in ALLOWED_APPLICABILITY:
                    errors.append(f"{rec_id}: links[{i}].applicability '{applicability}' is invalid.")
            elif new_record:
                errors.append(f"{rec_id}: links[{i}].applicability is required on new links.")
            scope_limit = link.get("scope_limit")
            if scope_limit is not None and (not isinstance(scope_limit, str) or len(scope_limit.strip()) < 5):
                errors.append(f"{rec_id}: links[{i}].scope_limit must be a string of at least 5 characters.")
            design = link.get("design")
            if design is not None:
                if not isinstance(design, dict) or not all(
                    isinstance(k, str) and isinstance(v, str) for k, v in design.items()
                ):
                    errors.append(f"{rec_id}: links[{i}].design must be a mapping of strings.")
            finding_id = link.get("finding_id")
            if finding_id is not None and (not isinstance(finding_id, str) or not FINDING_ID_RE.match(finding_id)):
                errors.append(f"{rec_id}: links[{i}].finding_id '{finding_id}' is invalid.")
            for req in ("section_anchor", "reported_result", "implication"):
                if not isinstance(link.get(req), str) or len(link.get(req, "").strip()) < 2:
                    errors.append(f"{rec_id}: links[{i}].{req} is missing or too short.")
            edge_tier = link.get("edge_tier")
            if edge_tier not in (0, 1, 2, 3):
                errors.append(f"{rec_id}: links[{i}].edge_tier must be 0..3.")
            elif edge_tier == 0 and not allow_staging_tier0:
                errors.append(f"{rec_id}: links[{i}].edge_tier cannot be 0 in content/.")
            if edge_tier in (2, 3) and not link.get("human_locked"):
                errors.append(f"{rec_id}: links[{i}] at Tier {edge_tier} requires human_locked: true.")

    return errors


def validate_question_frontmatter(
    data: dict[str, Any],
    valid_hypothesis_ids: set[str],
    allow_staging_tier0: bool = False,
    *,
    valid_evidence_ids: set[str] | None = None,
) -> list[str]:
    """Validate an Open Question (Q-xxx) YAML dict against src/lib/schema.ts."""
    errors: list[str] = []
    rec_id = str(data.get("id", ""))
    if not ID_PATTERNS["question"].match(rec_id):
        errors.append(f"Invalid question id '{rec_id}' (expected Q-xxx).")

    errors.extend(_validate_aliases(data, rec_id))
    errors.extend(_validate_ai_audit(data, rec_id))

    title = str(data.get("title", "")).strip()
    if len(title) < 5:
        errors.append(f"{rec_id}: title must be at least 5 characters.")

    if not (allow_staging_tier0 and data.get("trust_tier") == 0) and not valid_summary(data):
        errors.append(f"{rec_id}: missing question introduction.")

    short_label = str(data.get("short_label", "")).strip()
    if not (3 <= len(short_label) <= 60):
        errors.append(f"{rec_id}: short_label must be 3..60 characters (got {len(short_label)}).")

    cluster = str(data.get("cluster", "")).strip()
    if len(cluster) < 2:
        errors.append(f"{rec_id}: cluster is required.")

    if data.get("status") not in ALLOWED_QUESTION_STATUS:
        errors.append(f"{rec_id}: invalid status '{data.get('status')}'.")

    tier = data.get("trust_tier")
    if tier not in (0, 1, 2, 3):
        errors.append(f"{rec_id}: trust_tier must be 0..3.")
    elif tier == 0 and not allow_staging_tier0:
        errors.append(f"{rec_id}: Tier 0 drafts cannot be promoted to content/.")

    human_locked = data.get("human_locked")
    if not isinstance(human_locked, bool):
        errors.append(f"{rec_id}: human_locked must be a boolean.")
    if tier in (2, 3) and not human_locked:
        errors.append(f"{rec_id}: Tier {tier} requires human_locked: true.")

    related = data.get("related_hypotheses")
    if not isinstance(related, list) or len(related) == 0:
        errors.append(f"{rec_id}: related_hypotheses must be a non-empty list.")
    else:
        for h_id in related:
            if str(h_id) not in valid_hypothesis_ids:
                errors.append(f"{rec_id}: related_hypotheses references unknown '{h_id}'.")

    search_cov = data.get("search_coverage")
    if search_cov is not None:
        if not isinstance(search_cov, dict):
            errors.append(f"{rec_id}: search_coverage must be a mapping.")
        else:
            if not isinstance(search_cov.get("checked"), str) or not ISO_DATE_RE.match(search_cov["checked"]):
                errors.append(f"{rec_id}: search_coverage.checked must be YYYY-MM-DD.")
            sources = search_cov.get("sources")
            if not isinstance(sources, list) or len(sources) == 0 or not all(
                isinstance(s, str) and s.strip() for s in sources
            ):
                errors.append(f"{rec_id}: search_coverage.sources must be a non-empty list of strings.")
            limits = search_cov.get("limits")
            if not isinstance(limits, str) or len(limits.strip()) < 5:
                errors.append(f"{rec_id}: search_coverage.limits must be a string of at least 5 characters.")

    reviewed = data.get("reviewed_sources")
    if reviewed is not None:
        if not isinstance(reviewed, list):
            errors.append(f"{rec_id}: reviewed_sources must be a list.")
        else:
            for i, entry in enumerate(reviewed):
                if not isinstance(entry, dict):
                    errors.append(f"{rec_id}: reviewed_sources[{i}] must be a mapping.")
                    continue
                ev_id = str(entry.get("evidence_id", ""))
                if not ID_PATTERNS["evidence"].match(ev_id):
                    errors.append(f"{rec_id}: reviewed_sources[{i}].evidence_id '{ev_id}' is invalid.")
                elif valid_evidence_ids is not None and ev_id not in valid_evidence_ids:
                    errors.append(f"{rec_id}: reviewed_sources[{i}].evidence_id '{ev_id}' does not exist.")
                if entry.get("applicability") not in ALLOWED_APPLICABILITY:
                    errors.append(f"{rec_id}: reviewed_sources[{i}].applicability '{entry.get('applicability')}' is invalid.")
                if not isinstance(entry.get("reason"), str) or len(entry["reason"].strip()) < 5:
                    errors.append(f"{rec_id}: reviewed_sources[{i}].reason must be at least 5 characters.")

    if not ISO_DATE_RE.match(str(data.get("last_checked", ""))):
        errors.append(f"{rec_id}: last_checked must be YYYY-MM-DD.")

    return errors


def validate_experiment_frontmatter(
    data: dict[str, Any],
    valid_hypothesis_ids: set[str],
    valid_question_ids: set[str],
    valid_evidence_ids: set[str],
    allow_staging_tier0: bool = False,
) -> list[str]:
    """Validate an Experiment Proposal (X-xxx) YAML dict against src/lib/schema.ts."""
    errors: list[str] = []
    rec_id = str(data.get("id", ""))
    if not ID_PATTERNS["experiment"].match(rec_id):
        errors.append(f"Invalid experiment id '{rec_id}' (expected X-xxx).")

    errors.extend(_validate_aliases(data, rec_id))
    errors.extend(_validate_ai_audit(data, rec_id))

    if len(str(data.get("title", "")).strip()) < 5:
        errors.append(f"{rec_id}: title must be at least 5 characters.")

    short_label = str(data.get("short_label", "")).strip()
    if not (3 <= len(short_label) <= 60):
        errors.append(f"{rec_id}: short_label must be 3..60 characters (got {len(short_label)}).")

    if len(str(data.get("cluster", "")).strip()) < 2:
        errors.append(f"{rec_id}: cluster is required.")

    if data.get("status") not in ALLOWED_EXPERIMENT_STATUS:
        errors.append(f"{rec_id}: invalid status '{data.get('status')}'.")

    readiness = data.get("readiness")
    if readiness is not None and readiness not in ALLOWED_EXPERIMENT_READINESS:
        errors.append(f"{rec_id}: invalid readiness '{readiness}'.")

    tier = data.get("trust_tier")
    if tier not in (0, 1, 2, 3):
        errors.append(f"{rec_id}: trust_tier must be 0..3.")
    elif tier == 0 and not allow_staging_tier0:
        errors.append(f"{rec_id}: Tier 0 drafts cannot be promoted to content/.")

    human_locked = data.get("human_locked")
    if not isinstance(human_locked, bool):
        errors.append(f"{rec_id}: human_locked must be a boolean.")
    if tier in (2, 3) and not human_locked:
        errors.append(f"{rec_id}: Tier {tier} requires human_locked: true.")

    targets = data.get("targets")
    if not isinstance(targets, dict):
        errors.append(f"{rec_id}: targets must be a mapping.")
    else:
        for t in targets.get("tests", []) or []:
            t_str = str(t)
            if t_str not in valid_hypothesis_ids and t_str not in valid_question_ids:
                errors.append(f"{rec_id}: targets.tests references unknown '{t_str}'.")
        for d in targets.get("distinguishes", []) or []:
            if str(d) not in valid_hypothesis_ids:
                errors.append(f"{rec_id}: targets.distinguishes references unknown '{d}'.")
        for r in targets.get("replicates", []) or []:
            if str(r) not in valid_evidence_ids:
                errors.append(f"{rec_id}: targets.replicates references unknown '{r}'.")

    if data.get("compute_estimate") not in ALLOWED_COMPUTE_ESTIMATE:
        errors.append(f"{rec_id}: invalid compute_estimate '{data.get('compute_estimate')}'.")
    if data.get("time_estimate") not in ALLOWED_TIME_ESTIMATE:
        errors.append(f"{rec_id}: invalid time_estimate '{data.get('time_estimate')}'.")
    if data.get("model_access") not in ALLOWED_MODEL_ACCESS:
        errors.append(f"{rec_id}: invalid model_access '{data.get('model_access')}'.")
    if data.get("experience_level") not in ALLOWED_EXPERIENCE_LEVEL:
        errors.append(f"{rec_id}: invalid experience_level '{data.get('experience_level')}'.")
    if not valid_summary(data):
        errors.append(f"{rec_id}: summary must be at least 10 characters.")
    if not ISO_DATE_RE.match(str(data.get("last_checked", ""))):
        errors.append(f"{rec_id}: last_checked must be YYYY-MM-DD.")

    return errors


def validate_hypothesis_frontmatter(
    data: dict[str, Any],
    valid_hypothesis_ids: set[str],
    allow_staging_tier0: bool = True,
) -> list[str]:
    """Validate a Hypothesis (H-xxx) YAML dict against src/lib/schema.ts."""
    errors: list[str] = []
    rec_id = str(data.get("id", ""))
    if not ID_PATTERNS["hypothesis"].match(rec_id):
        errors.append(f"Invalid hypothesis id '{rec_id}' (expected H-xxx).")

    errors.extend(_validate_aliases(data, rec_id))
    errors.extend(_validate_ai_audit(data, rec_id))

    if len(str(data.get("title", "")).strip()) < 5:
        errors.append(f"{rec_id}: title must be at least 5 characters.")

    short_label = str(data.get("short_label", "")).strip()
    if not (3 <= len(short_label) <= 60):
        errors.append(f"{rec_id}: short_label must be 3..60 characters (got {len(short_label)}).")

    if len(str(data.get("cluster", "")).strip()) < 2:
        errors.append(f"{rec_id}: cluster is required.")

    if data.get("status") not in ALLOWED_HYPOTHESIS_STATUS:
        errors.append(f"{rec_id}: invalid status '{data.get('status')}'.")

    tier = data.get("trust_tier")
    if tier not in (0, 1, 2, 3):
        errors.append(f"{rec_id}: trust_tier must be 0..3.")
    elif tier == 0 and not allow_staging_tier0:
        errors.append(f"{rec_id}: Tier 0 drafts cannot be promoted to content/.")

    human_locked = data.get("human_locked")
    if not isinstance(human_locked, bool):
        errors.append(f"{rec_id}: human_locked must be a boolean.")
    if tier in (2, 3) and not human_locked:
        errors.append(f"{rec_id}: Tier {tier} requires human_locked: true.")

    decision_summary = str(data.get("decision_summary", "")).strip()
    if len(decision_summary) < 10:
        errors.append(f"{rec_id}: decision_summary must be at least 10 characters.")

    relations = data.get("relations", {})
    if not isinstance(relations, dict):
        errors.append(f"{rec_id}: relations must be a mapping.")
    else:
        for rel_key in ("depends_on", "refines", "conflicts_with", "competes_for_decision"):
            targets = relations.get(rel_key, [])
            if not isinstance(targets, list):
                errors.append(f"{rec_id}: relations.{rel_key} must be a list.")
                continue
            for target_id in targets:
                t_str = str(target_id)
                if t_str == rec_id:
                    errors.append(f"{rec_id}: relations.{rel_key} cannot reference itself.")
                elif t_str not in valid_hypothesis_ids:
                    errors.append(f"{rec_id}: relations.{rel_key} references unknown '{t_str}'.")

    if not ISO_DATE_RE.match(str(data.get("last_checked", ""))):
        errors.append(f"{rec_id}: last_checked must be YYYY-MM-DD.")

    next_review = data.get("next_review_due")
    if next_review is not None and not ISO_DATE_RE.match(str(next_review)):
        errors.append(f"{rec_id}: next_review_due must be YYYY-MM-DD.")

    return errors


def load_hypothesis_signals(signals_file: Path) -> list[HypothesisSignal]:
    """Load persisted hypothesis signals from staging/intake/proposed_hypotheses.jsonl."""
    if not signals_file.exists():
        return []
    signals: list[HypothesisSignal] = []
    for line in signals_file.read_text(encoding="utf-8").splitlines():
        raw = line.strip()
        if not raw:
            continue
        try:
            obj = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if not isinstance(obj, dict) or not obj.get("proposed_title"):
            continue
        signals.append(
            HypothesisSignal(
                proposed_title=str(obj.get("proposed_title", "")).strip(),
                source_id=str(obj.get("source_id", "")).strip(),
                source_title=str(obj.get("source_title", "")).strip(),
                source_url=str(obj.get("source_url", "")).strip(),
                source_origin=str(obj.get("source_origin", "unknown")).strip(),
                abstract_snippet=str(obj.get("abstract_snippet", "")).strip(),
                seen_date=str(obj.get("seen_date", "")).strip(),
                status=str(obj.get("status", "pending")).strip(),
                drafted_hypothesis_id=obj.get("drafted_hypothesis_id"),
            )
        )
    return signals


def append_hypothesis_signals(signals_file: Path, new_signals: list[HypothesisSignal]) -> int:
    """Append deduplicated hypothesis signals to the persistent JSONL queue. Returns count added."""
    if not new_signals:
        return 0
    existing = load_hypothesis_signals(signals_file)
    seen_keys = {s.dedup_key() for s in existing}
    to_add: list[HypothesisSignal] = []
    for sig in new_signals:
        key = sig.dedup_key()
        if not sig.proposed_title.strip() or key in seen_keys:
            continue
        seen_keys.add(key)
        to_add.append(sig)
    if not to_add:
        return 0
    signals_file.parent.mkdir(parents=True, exist_ok=True)
    with signals_file.open("a", encoding="utf-8") as fh:
        for sig in to_add:
            fh.write(json.dumps(asdict(sig), ensure_ascii=False) + "\n")
    return len(to_add)


def mark_hypothesis_signals_drafted(
    signals_file: Path,
    consumed_keys: set[tuple[str, str]],
    hypothesis_id_map: dict[tuple[str, str], str] | None = None,
) -> None:
    """Mark processed signals as 'drafted' in the JSONL queue so they are not re-synthesized."""
    if not signals_file.exists() or not consumed_keys:
        return
    signals = load_hypothesis_signals(signals_file)
    changed = False
    for sig in signals:
        key = sig.dedup_key()
        if key in consumed_keys and sig.status == "pending":
            sig.status = "drafted"
            if hypothesis_id_map and key in hypothesis_id_map:
                sig.drafted_hypothesis_id = hypothesis_id_map[key]
            changed = True
    if not changed:
        return
    with signals_file.open("w", encoding="utf-8") as fh:
        for sig in signals:
            fh.write(json.dumps(asdict(sig), ensure_ascii=False) + "\n")


def load_existing_hypotheses(hypotheses_dir: Path) -> dict[str, dict[str, Any]]:
    """Load all published hypotheses keyed by ID (e.g. 'H-001')."""
    result: dict[str, dict[str, Any]] = {}
    if not hypotheses_dir.exists():
        return result
    for path in sorted(hypotheses_dir.glob("H-*.md")):
        fm, body = parse_markdown_frontmatter(path.read_text(encoding="utf-8"))
        fm["_path"] = path
        fm["_body"] = body
        result[str(fm["id"])] = fm
    return result


def load_existing_evidence(evidence_dir: Path) -> dict[str, dict[str, Any]]:
    """Load all published evidence records keyed by ID (e.g. 'E-001')."""
    result: dict[str, dict[str, Any]] = {}
    if not evidence_dir.exists():
        return result
    for path in sorted(evidence_dir.glob("E-*.md")):
        fm, body = parse_markdown_frontmatter(path.read_text(encoding="utf-8"))
        fm["_path"] = path
        fm["_body"] = body
        result[str(fm["id"])] = fm
    return result


def load_existing_questions(questions_dir: Path) -> dict[str, dict[str, Any]]:
    """Load all published open questions keyed by ID (e.g. 'Q-001')."""
    result: dict[str, dict[str, Any]] = {}
    if not questions_dir.exists():
        return result
    for path in sorted(questions_dir.glob("Q-*.md")):
        fm, body = parse_markdown_frontmatter(path.read_text(encoding="utf-8"))
        fm["_path"] = path
        fm["_body"] = body
        result[str(fm["id"])] = fm
    return result


def load_existing_experiments(experiments_dir: Path) -> dict[str, dict[str, Any]]:
    """Load all published experiment proposals keyed by ID (e.g. 'X-001')."""
    result: dict[str, dict[str, Any]] = {}
    if not experiments_dir.exists():
        return result
    for path in sorted(experiments_dir.glob("X-*.md")):
        fm, body = parse_markdown_frontmatter(path.read_text(encoding="utf-8"))
        fm["_path"] = path
        fm["_body"] = body
        result[str(fm["id"])] = fm
    return result


def load_contributors(contributors_file: Path) -> dict[str, dict[str, Any]]:
    """Load contributors.yaml keyed by contributor id."""
    if not contributors_file.exists():
        return {}
    raw = yaml.safe_load(contributors_file.read_text(encoding="utf-8")) or {}
    return {str(c["id"]): c for c in raw.get("contributors", [])}


def _next_prefixed_id(prefix: str, primary_dir: Path, proposals_dir: Path | None = None) -> str:
    max_num = 0
    dirs = [primary_dir] + ([proposals_dir] if proposals_dir else [])
    pat = re.compile(rf"^{re.escape(prefix)}-(\d{{3}})\.md$")
    for d in dirs:
        if not d.exists():
            continue
        for p in d.glob(f"{prefix}-*.md"):
            match = pat.match(p.name)
            if match:
                max_num = max(max_num, int(match.group(1)))
    return f"{prefix}-{max_num + 1:03d}"


def next_hypothesis_id(hypotheses_dir: Path, proposals_dir: Path | None = None) -> str:
    """Compute the next sequential H-xxx ID across content/hypotheses and staging/proposals."""
    return _next_prefixed_id("H", hypotheses_dir, proposals_dir)


def next_evidence_id(evidence_dir: Path, proposals_dir: Path | None = None) -> str:
    """Compute the next sequential E-xxx ID across content/evidence and staging/proposals."""
    return _next_prefixed_id("E", evidence_dir, proposals_dir)


def next_question_id(questions_dir: Path, proposals_dir: Path | None = None) -> str:
    """Compute the next sequential Q-xxx ID across content/questions and staging/proposals."""
    return _next_prefixed_id("Q", questions_dir, proposals_dir)


def next_experiment_id(experiments_dir: Path, proposals_dir: Path | None = None) -> str:
    """Compute the next sequential X-xxx ID across content/experiments and staging/proposals."""
    return _next_prefixed_id("X", experiments_dir, proposals_dir)


@dataclass
class AssessmentRefreshProposal:
    """Proposed assessment refresh for an existing Hypothesis (H-xxx) or Open Question (Q-xxx)."""

    record_id: str
    record_type: str  # "hypothesis" | "question"
    is_locked: bool
    existing_frontmatter: dict[str, Any]
    existing_body: str
    updated_frontmatter: dict[str, Any]
    updated_body: str
    change_summary: str = ""
    recommended_status_change: str | None = None
    recommended_status_reason: str = ""
    verdict: str = "pending"  # "keep" | "revise" | "drop" | "advisory_only" | "no_change"
    agreement: str = "agreed_with_caveats"
    auditor_notes: str = ""
    guardrail_errors: list[str] = field(default_factory=list)
    promoted_path: Path | None = None
    staged_path: Path | None = None


@dataclass
class AssessmentRefreshReport:
    """Combined result of an assessment refresh pass over flagged H-xxx and Q-xxx records."""

    base_ref: str
    flagged_ids: list[str] = field(default_factory=list)
    proposals: list[AssessmentRefreshProposal] = field(default_factory=list)
    auditor_summary: str = ""


def replace_markdown_section(body: str, heading_prefix: str, new_section_body: str) -> str:
    """Replace the body under a level-2 heading matching `## <heading_prefix>...`, preserving other sections.

    If the heading is not found, appends `## <heading_prefix>\\n\\n<new_section_body>` at the end.
    """
    cleaned_new = new_section_body.strip()
    pattern = re.compile(
        rf"(^##\s+{re.escape(heading_prefix)}[^\n]*\n)(.*?)(?=^##\s+|\Z)",
        flags=re.MULTILINE | re.DOTALL | re.IGNORECASE,
    )
    match = pattern.search(body)
    if match:
        header = match.group(1)
        replacement = f"{header}\n{cleaned_new}\n\n"
        updated = body[: match.start()] + replacement + body[match.end() :].lstrip("\n")
        return updated.strip() + "\n"
    base = body.strip()
    if base:
        return f"{base}\n\n## {heading_prefix}\n\n{cleaned_new}\n"
    return f"## {heading_prefix}\n\n{cleaned_new}\n"


def _git_output(repo_root: Path, args: list[str]) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(repo_root),
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or f"git {' '.join(args)} failed")
    return proc.stdout


def detect_flagged_assessments(
    repo_root: Path,
    hypotheses_dir: Path,
    questions_dir: Path,
    evidence_dir: Path,
    base_ref: str = "HEAD",
    cluster: str | None = None,
    stale_by_date: bool = False,
    experiments_dir: Path | None = None,
) -> list[str]:
    """Mirror scripts/review-changes.mjs: return sorted H-xxx and Q-xxx IDs affected by evidence changes.

    When `stale_by_date=True` (or if git inspection is unavailable), falls back to flagging any H-xxx
    whose `last_checked` is older than a linked E-xxx's `last_checked`, plus related Q-xxx records.
    """
    affected_h: set[str] = set()
    affected_e: set[str] = set()
    experiments = load_existing_experiments(experiments_dir) if experiments_dir else {}
    hypotheses = load_existing_hypotheses(hypotheses_dir)
    questions = load_existing_questions(questions_dir)

    used_git = False
    if not stale_by_date:
        try:
            before_out = _git_output(repo_root, ["ls-tree", "-r", "--name-only", base_ref, "--", "content/evidence"])
            before = {line.strip() for line in before_out.splitlines() if line.strip()}
            changed_out = _git_output(repo_root, ["diff", "--no-renames", "--name-only", base_ref, "--", "content/evidence"])
            added_out = _git_output(
                repo_root, ["ls-files", "--others", "--exclude-standard", "--", "content/evidence"]
            )
            touched = {
                line.strip()
                for line in (changed_out.splitlines() + added_out.splitlines())
                if re.search(r"/E-\d+\.md$", line.strip())
            }
            for rel_path in touched:
                old_text = ""
                if rel_path in before:
                    try:
                        old_text = _git_output(repo_root, ["show", f"{base_ref}:{rel_path}"]).strip()
                    except RuntimeError:
                        old_text = ""
                full_path = repo_root / rel_path
                cur_text = full_path.read_text(encoding="utf-8").strip() if full_path.exists() else ""
                if old_text == cur_text:
                    continue
                affected_e.add(Path(rel_path).stem)
                for raw in (old_text, cur_text):
                    if not raw:
                        continue
                    try:
                        fm, _ = parse_markdown_frontmatter(raw)
                    except ValueError:
                        continue
                    for link in fm.get("links", []) or []:
                        target = str(link.get("target", "")).strip()
                        if target in hypotheses:
                            affected_h.add(target)
            used_git = True
        except (RuntimeError, FileNotFoundError):
            used_git = False

    if stale_by_date or not used_git:
        evidence = load_existing_evidence(evidence_dir)
        for ev in evidence.values():
            ev_date = str(ev.get("last_checked", ""))
            for link in ev.get("links", []) or []:
                target = str(link.get("target", "")).strip()
                if target in hypotheses:
                    h_date = str(hypotheses[target].get("last_checked", ""))
                    if ev_date and h_date and ev_date > h_date:
                        affected_h.add(target)
                        affected_e.add(ev["id"])

    affected: set[str] = set(affected_h)
    for q_id, q_fm in questions.items():
        rel_h = q_fm.get("related_hypotheses", []) or []
        if any(h in affected_h for h in rel_h):
            affected.add(q_id)

    for x_id, x in experiments.items():
        targets = x["targets"]
        if (affected.intersection(targets["tests"] + targets["distinguishes"]) or
                affected_e.intersection(targets["replicates"]) or
                (x.get("prior_work") or {}).get("evidence_id") in affected_e):
            affected.add(x_id)
    if cluster:
        filtered: set[str] = set()
        for rid in affected:
            rec = hypotheses.get(rid) or questions.get(rid) or experiments.get(rid) or {}
            if rec.get("cluster") == cluster:
                filtered.add(rid)
        affected = filtered

    h_sorted = sorted(rid for rid in affected if rid.startswith("H-"))
    q_sorted = sorted(rid for rid in affected if rid.startswith("Q-"))
    return h_sorted + q_sorted + sorted(i for i in affected if i.startswith("X-"))
