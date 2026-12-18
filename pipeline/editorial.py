"""Editorial operations shared by scheduled maintenance and compatibility commands."""
from datetime import date

from . import agents
from .config import STYLE_GUIDE_FILE
from .guardrail import (
    SUCCESSFUL_AUDIT_AGREEMENTS,
    audit_content_hash,
    audit_staleness_reason,
    has_current_audit,
    has_successful_audit,
    run_hypothesis_proposal_guardrail,
)
from .models import AssessmentRefreshProposal, DiscoveryReport
from .readability import review_proposals


def audit_discovery(report, hypotheses, evidence, questions, experiments, generator, auditor,
                    style=STYLE_GUIDE_FILE):
    args = dict(hypotheses=hypotheses, evidence=evidence, questions=questions,
                experiments=experiments, style_guide_file=style)
    report = agents.run_discovery_auditor(auditor, report=report, **args)
    review_proposals(report.questions + report.experiments, auditor, style)
    revised_q, revised_x = agents.run_discovery_reviser(generator, report=report, **args)
    if revised_q or revised_x:
        revised = DiscoveryReport(report.cluster, questions=revised_q, experiments=revised_x)
        followup = agents.run_discovery_auditor(auditor, report=revised, **args)
        review_proposals(followup.questions + followup.experiments, auditor, style)
        if followup.auditor_summary:
            report.auditor_summary = followup.auditor_summary
    return report


def assessments(record, hypotheses, evidence, generator, auditor, style=STYLE_GUIDE_FILE, experiments=None):
    typ = "hypothesis" if record["id"].startswith("H-") else "question"
    proposal = agents.run_assessment_refresher(generator, record_id=record["id"], record_type=typ,
                    record_fm=record, record_body=record["_body"], evidence=evidence, hypotheses=hypotheses,
                    style_guide_file=style)
    if (
        not proposal.is_locked
        and proposal.verdict == "no_change"
        and not has_current_audit(proposal.existing_frontmatter, proposal.existing_body, evidence)
    ):
        proposal.verdict = "pending"
    if not proposal.is_locked and proposal.verdict == "pending":
        proposal = agents.run_assessment_auditor(
            auditor, proposal=proposal, evidence=evidence, style_guide_file=style, experiments=experiments
        )
        if proposal.verdict == "revise":
            proposal = agents.run_assessment_reviser(generator, proposal=proposal, evidence=evidence, style_guide_file=style)
            proposal = agents.run_assessment_auditor(
                auditor, proposal=proposal, evidence=evidence, style_guide_file=style, experiments=experiments
            )
    return proposal


def audit_current_assessment(
    record, hypotheses, evidence, generator, auditor, style=STYLE_GUIDE_FILE, experiments=None
):
    """Submit current record text directly to the auditor: preserve if it passes, revise if it fails."""
    clean_fm = {k: v for k, v in record.items() if not k.startswith("_")}
    body = record["_body"]
    is_locked = bool(clean_fm.get("human_locked") is True or clean_fm.get("trust_tier") in (2, 3))
    typ = "hypothesis" if record["id"].startswith("H-") else "question"
    proposal = AssessmentRefreshProposal(
        record_id=record["id"],
        record_type=typ,
        is_locked=is_locked,
        existing_frontmatter=clean_fm,
        existing_body=body,
        updated_frontmatter=dict(clean_fm),
        updated_body=body,
        change_summary="Audit of current published text.",
        verdict="advisory_only" if is_locked else "pending",
    )
    if is_locked:
        return proposal
    proposal = agents.run_assessment_auditor(
        auditor, proposal=proposal, evidence=evidence, style_guide_file=style, experiments=experiments
    )
    if proposal.verdict == "keep" and proposal.agreement in SUCCESSFUL_AUDIT_AGREEMENTS:
        proposal.updated_body = body
        return proposal
    if generator is not None:
        proposal.verdict = "revise"
        proposal = agents.run_assessment_reviser(
            generator, proposal=proposal, evidence=evidence, style_guide_file=style
        )
        proposal = agents.run_assessment_auditor(
            auditor, proposal=proposal, evidence=evidence, style_guide_file=style, experiments=experiments
        )
    return proposal


def propose(signals, hypotheses, start, cluster, generator, auditor, directory, style=STYLE_GUIDE_FILE):
    report = agents.run_hypothesis_synthesizer(generator, signals, hypotheses, start, cluster,
                                                style_guide_file=style)
    if report.proposals:
        report = agents.run_hypothesis_auditor(auditor, report, hypotheses, style_guide_file=style)
        review_proposals(report.proposals, auditor, style)
        report = run_hypothesis_proposal_guardrail(report, hypotheses, directory, generator.model_name,
                                                   auditor.model_name, date.today().isoformat())
    return report
