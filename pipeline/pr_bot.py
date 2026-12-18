"""Weekly digest builder, safe promotion to content/, and GitHub batch PR bot."""

from __future__ import annotations

import subprocess
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from .config import (
    DIGESTS_DIR,
    EVIDENCE_DIR,
    EXPERIMENTS_DIR,
    HYPOTHESES_DIR,
    PROPOSALS_DIR,
    QUESTIONS_DIR,
    REPO_ROOT,
)
from .guardrail import GuardrailReport, LockedConflictFlag, assert_no_locked_file_edit
from .llm import UsageTracker
from .models import (
    AssessmentRefreshReport,
    AuditResult,
    CandidateSource,
    DiscoveryReport,
    HypothesisProposalReport,
    TriageDecision,
    dump_markdown_frontmatter,
)


@dataclass
class ProcessedItem:
    candidate: CandidateSource
    evidence_id: str
    frontmatter: dict[str, Any]
    body: str
    audit: AuditResult
    guardrail: GuardrailReport
    status: str  # "ready_tier1" | "held_disagreement" | "failed_guardrail"
    staged_path: Path | None = None
    promoted_path: Path | None = None
    related_work_leads: list[dict[str, str]] = field(default_factory=list)


def write_staged_proposal(
    evidence_id: str,
    frontmatter: dict[str, Any],
    body: str,
    proposals_dir: Path = PROPOSALS_DIR,
) -> Path:
    proposals_dir.mkdir(parents=True, exist_ok=True)
    out_path = proposals_dir / f"{evidence_id}.md"
    out_path.write_text(dump_markdown_frontmatter(frontmatter, body), encoding="utf-8")
    return out_path


def promote_to_content(
    item: ProcessedItem,
    evidence_dir: Path = EVIDENCE_DIR,
) -> Path:
    """Safely write a guardrailed Tier 1 Evidence record into content/evidence/."""
    if item.status != "ready_tier1":
        raise ValueError(f"Cannot promote {item.evidence_id} with status '{item.status}'.")
    target_path = evidence_dir / f"{item.evidence_id}.md"
    # Final hard lock check right before writing.
    assert_no_locked_file_edit(target_path)
    target_path.parent.mkdir(parents=True, exist_ok=True)
    target_path.write_text(
        dump_markdown_frontmatter(item.frontmatter, item.body),
        encoding="utf-8",
    )
    item.promoted_path = target_path
    return target_path


def stage_discovery_proposals(
    report: DiscoveryReport,
    proposals_dir: Path = PROPOSALS_DIR,
) -> list[Path]:
    """Write non-dropped Q-xxx and X-xxx proposals to staging/proposals/."""
    staged: list[Path] = []
    proposals_dir.mkdir(parents=True, exist_ok=True)
    for q in report.questions:
        if q.verdict == "drop":
            continue
        p = proposals_dir / f"{q.question_id}.md"
        p.write_text(dump_markdown_frontmatter(q.frontmatter, q.body), encoding="utf-8")
        q.staged_path = p
        staged.append(p)
    for x in report.experiments:
        if x.verdict == "drop":
            continue
        p = proposals_dir / f"{x.experiment_id}.md"
        p.write_text(dump_markdown_frontmatter(x.frontmatter, x.body), encoding="utf-8")
        x.staged_path = p
        staged.append(p)
    return staged


def stage_hypothesis_proposals(
    report: HypothesisProposalReport,
    proposals_dir: Path = PROPOSALS_DIR,
) -> list[Path]:
    """Write non-dropped H-xxx drafts to staging/proposals/ for human approval (NEVER auto-promoted)."""
    staged: list[Path] = []
    proposals_dir.mkdir(parents=True, exist_ok=True)
    for prop in report.proposals:
        if prop.verdict == "drop":
            continue
        p = proposals_dir / f"{prop.hypothesis_id}.md"
        p.write_text(dump_markdown_frontmatter(prop.frontmatter, prop.body), encoding="utf-8")
        prop.staged_path = p
        staged.append(p)
    return staged


def promote_discovery_proposals(
    report: DiscoveryReport,
    questions_dir: Path = QUESTIONS_DIR,
    experiments_dir: Path = EXPERIMENTS_DIR,
) -> list[Path]:
    """Safely write guardrailed Tier 1 Q-xxx and X-xxx proposals to content/."""
    promoted: list[Path] = []
    questions_dir.mkdir(parents=True, exist_ok=True)
    experiments_dir.mkdir(parents=True, exist_ok=True)
    for q in report.questions:
        if q.verdict != "keep" or q.guardrail_errors:
            continue
        target = questions_dir / f"{q.question_id}.md"
        assert_no_locked_file_edit(target)
        target.write_text(dump_markdown_frontmatter(q.frontmatter, q.body), encoding="utf-8")
        q.promoted_path = target
        promoted.append(target)
    for x in report.experiments:
        if x.verdict != "keep" or x.guardrail_errors:
            continue
        target = experiments_dir / f"{x.experiment_id}.md"
        assert_no_locked_file_edit(target)
        target.write_text(dump_markdown_frontmatter(x.frontmatter, x.body), encoding="utf-8")
        x.promoted_path = target
        promoted.append(target)
    return promoted


def stage_assessment_refreshes(
    report: AssessmentRefreshReport,
    proposals_dir: Path = PROPOSALS_DIR,
) -> list[Path]:
    """Write non-locked Tier 1 refreshed drafts to staging/proposals/refresh-<ID>.md."""
    staged: list[Path] = []
    proposals_dir.mkdir(parents=True, exist_ok=True)
    for prop in report.proposals:
        if prop.is_locked or prop.verdict in ("drop", "advisory_only"):
            continue
        out = proposals_dir / f"refresh-{prop.record_id}.md"
        out.write_text(dump_markdown_frontmatter(prop.updated_frontmatter, prop.updated_body), encoding="utf-8")
        prop.staged_path = out
        staged.append(out)
    return staged


def promote_assessment_refreshes(
    report: AssessmentRefreshReport,
    hypotheses_dir: Path = HYPOTHESES_DIR,
    questions_dir: Path = QUESTIONS_DIR,
) -> list[Path]:
    """Safely apply guardrailed Tier 1 assessment refreshes to content/. NEVER edits human-locked files."""
    promoted: list[Path] = []
    for prop in report.proposals:
        if prop.is_locked:
            continue
        if prop.verdict not in ("keep", "no_change") or prop.guardrail_errors:
            continue
        target = (
            hypotheses_dir / f"{prop.record_id}.md"
            if prop.record_type == "hypothesis"
            else questions_dir / f"{prop.record_id}.md"
        )
        assert_no_locked_file_edit(target)
        target.write_text(
            dump_markdown_frontmatter(prop.updated_frontmatter, prop.updated_body),
            encoding="utf-8",
        )
        prop.promoted_path = target
        promoted.append(target)
    return promoted


def write_weekly_digest(
    items: list[ProcessedItem],
    run_date: str | None = None,
    digests_dir: Path = DIGESTS_DIR,
    usage: UsageTracker | None = None,
    candidates_fetched: int | None = None,
    discovery: DiscoveryReport | None = None,
    unmapped_hypotheses: list[tuple[CandidateSource, str]] | None = None,
    triage_rejections: list[tuple[CandidateSource, TriageDecision]] | None = None,
    hypothesis_proposals: HypothesisProposalReport | None = None,
    pending_hypothesis_signals: int = 0,
    assessment_refresh: AssessmentRefreshReport | None = None,
    ambiguous_publications: list[dict[str, Any]] | None = None,
) -> Path:
    """Write a concise 5-minute batch review digest in staging/digests/."""
    run_date = run_date or date.today().isoformat()
    digests_dir.mkdir(parents=True, exist_ok=True)
    out_path = digests_dir / f"digest-{run_date}.md"

    ready = [x for x in items if x.status == "ready_tier1"]
    disagreed = [x for x in items if x.status == "held_disagreement"]
    failed = [x for x in items if x.status == "failed_guardrail"]
    conflicts: list[LockedConflictFlag] = []
    for x in items:
        conflicts.extend(x.guardrail.locked_conflicts)

    lines = [
        f"# Weekly Intake Digest — {run_date}",
        "",
        f"- **Candidates fetched:** {candidates_fetched if candidates_fetched is not None else len(items)}",
        f"- **Filtered out at triage:** {len(triage_rejections or [])}",
        f"- **Ready for Tier 1 batch PR:** {len(ready)}",
        f"- **Held (AI reviewers disagreed):** {len(disagreed)}",
        f"- **Blocked by deterministic guardrail:** {len(failed)}",
        f"- **Conflict flags on human-locked hypotheses:** {len(conflicts)}",
    ]
    if usage is not None:
        lines.extend(
            [
                "",
                "## Feasibility Metrics (Cost & Latency)",
                f"- **LLM calls:** {usage.calls} total ({usage.cli_calls} CLI subscription, {usage.api_calls} API)",
                f"- **API tokens:** {usage.input_tokens:,} input / {usage.output_tokens:,} output",
                f"- **Estimated marginal API cost:** \\${usage.estimated_cost_usd:.4f}",
                f"- **Total LLM wait time:** {usage.elapsed_seconds:.1f}s",
            ]
        )
    lines.extend(
        [
            "",
            "## Quick 5-Minute Sanity Checklist",
            "- [ ] No duplicate papers already in `content/evidence/`",
            "- [ ] Primary source URLs resolve and section anchors look plausible",
            "- [ ] Plain-English summaries & second AI reviewer notes follow `content/STYLE_GUIDE.md`",
            "- [ ] Any human-locked hypothesis conflicts below have a maintainer ping",
            "",
        ]
    )

    if ready:
        lines.append("## Ready for Tier 1 Promotion")
        for x in ready:
            targets = ", ".join(f"`{l['target']}` ({l['relation']})" for l in x.frontmatter.get("links", []))
            lines.append(
                f"- **`{x.evidence_id}`** — {x.frontmatter.get('citation')} "
                f"([{x.frontmatter.get('title')}]({x.frontmatter.get('source_url')})) → {targets}"
            )
            if x.audit.auditor_notes:
                lines.append(f"  - *Second AI reviewer's note:* {x.audit.auditor_notes}")
        lines.append("")

    if conflicts:
        lines.append("## Human-Locked Hypothesis Conflict Flags (Do NOT overwrite locked text)")
        for c in conflicts:
            maintainers = ", ".join(c.maintainers) if c.maintainers else "unassigned"
            lines.append(
                f"- **`{c.evidence_id}`** ({c.evidence_citation}, {c.section_anchor}) "
                f"`{c.relation}` locked **`{c.target_hypothesis_id}`** — ping `{maintainers}`: {c.implication}"
            )
        lines.append("")

    if disagreed:
        lines.append("## Held in Staging (AI Reviewers Disagreed)")
        for x in disagreed:
            lines.append(f"- **`{x.evidence_id}`** — {x.frontmatter.get('title')}: {x.audit.auditor_notes}")
        lines.append("")

    if failed:
        lines.append("## Blocked by Guardrail")
        for x in failed:
            lines.append(f"- **`{x.evidence_id}`** — {x.frontmatter.get('title')}: {'; '.join(x.guardrail.errors)}")
        lines.append("")

    if ambiguous_publications:
        lines.append("## Ambiguous Publication Matches (Manual Check Needed)")
        for entry in ambiguous_publications:
            ev_id = entry.get("evidence_id", "intake")
            title = entry.get("title", "Untitled")
            url = entry.get("source_url", "")
            title_md = f"[{title}]({url})" if url else title
            note = entry.get("note", "Ambiguous venue match.")
            lines.append(f"- **`{ev_id}`** — {title_md}: {note}")
            for cand in entry.get("candidates") or []:
                doi_part = f" · DOI `{cand['doi']}`" if cand.get("doi") else ""
                lines.append(
                    f"  - Candidate: [{cand['venue']}]({cand['url']}) ({cand['year']}{doi_part}) — {cand.get('reason', '')}"
                )
        lines.append("")

    if unmapped_hypotheses:
        lines.append("## Unmapped Alignment Papers (Proposed New Hypotheses)")
        for cand, proposed_title in unmapped_hypotheses:
            lines.append(
                f"- **Signal:** *{proposed_title}* — from [{cand.title}]({cand.source_url})"
            )
        if pending_hypothesis_signals > 0:
            lines.append(
                f"\n*Total pending signals in `staging/intake/proposed_hypotheses.jsonl`: {pending_hypothesis_signals}. "
                f"Run `--propose-hypotheses-only` to synthesize staged `H-xxx.md` drafts.*"
            )
        lines.append("")

    if hypothesis_proposals is not None and hypothesis_proposals.proposals:
        lines.append("## Proposed New Hypotheses (Human Approval Required)")
        lines.append(
            f"- *Synthesized from {hypothesis_proposals.signals_consumed} pending signal(s). "
            f"Hypotheses are NEVER auto-promoted—review the staged file and move approved ones into `content/hypotheses/`.*"
        )
        if hypothesis_proposals.auditor_summary:
            lines.append(f"- *Second AI reviewer summary:* {hypothesis_proposals.auditor_summary}")
        lines.append("")
        for prop in hypothesis_proposals.proposals:
            status_tag = prop.verdict.upper()
            if prop.guardrail_errors:
                status_tag += f" [GUARDRAIL BLOCKED: {'; '.join(prop.guardrail_errors)}]"
            lines.append(
                f"- **`{prop.hypothesis_id}`** [{status_tag} · `{prop.frontmatter.get('cluster')}`] — "
                f"**{prop.frontmatter.get('title')}**"
            )
            if prop.frontmatter.get("decision_summary"):
                lines.append(f"  - *Decision summary:* {prop.frontmatter.get('decision_summary')}")
            rels = prop.frontmatter.get("relations", {}) or {}
            rel_parts = [
                f"{k}: {', '.join(f'`{t}`' for t in v)}"
                for k, v in rels.items()
                if v
            ]
            if rel_parts:
                lines.append(f"  - *DAG relations:* {'; '.join(rel_parts)}")
            if prop.rationale:
                lines.append(f"  - *Why it's missing:* {prop.rationale}")
            if prop.auditor_notes:
                lines.append(f"  - *Second AI reviewer's note:* {prop.auditor_notes}")
            if prop.staged_path is not None:
                lines.append(
                    f"  - *Approve:* `mv {prop.staged_path} content/hypotheses/{prop.hypothesis_id}.md`"
                )
        lines.append("")

    leads: list[tuple[str, dict[str, str]]] = []
    for x in items:
        for lead in x.related_work_leads:
            leads.append((x.evidence_id, lead))
    if leads:
        lines.append("## Related Work Leads (from analyzed papers)")
        for ev_id, lead in leads:
            hint = f" ({lead['citation_hint']})" if lead.get("citation_hint") else ""
            why = f" — {lead['why_relevant']}" if lead.get("why_relevant") else ""
            lines.append(f"- **{lead['title']}**{hint} *(cited in `{ev_id}`)*{why}")
        lines.append("")

    if triage_rejections:
        lines.append("## Triage Rejections (Spot-check for false negatives)")
        lines.append("| Candidate | Origin | Score | Reason |")
        lines.append("|---|---|---:|---|")
        for cand, decision in triage_rejections:
            safe_title = cand.title.replace("|", "\\|")[:80]
            safe_reason = decision.reason.replace("|", "\\|")
            lines.append(
                f"| [{safe_title}]({cand.source_url}) | `{cand.origin}` | {decision.score:.2f} | {safe_reason} |"
            )
        lines.append("")

    if discovery is not None:
        lines.append(
            f"## Question & Gap Discovery ({discovery.cluster or 'all clusters'})"
        )
        if discovery.auditor_summary:
            lines.append(f"- *Second AI reviewer summary:* {discovery.auditor_summary}")
        lines.append("")

        if discovery.questions:
            lines.append("### Proposed Open Questions (`Q-xxx`)")
            for q in discovery.questions:
                rel_h = ", ".join(f"`{h}`" for h in q.frontmatter.get("related_hypotheses", []))
                status_tag = q.verdict.upper()
                if q.guardrail_errors:
                    status_tag += f" [GUARDRAIL BLOCKED: {'; '.join(q.guardrail_errors)}]"
                lines.append(
                    f"- **`{q.question_id}`** [{status_tag} · `{q.gap_source}`] — "
                    f"**{q.frontmatter.get('title')}** (links: {rel_h})"
                )
                if q.rationale:
                    lines.append(f"  - *Why it's missing:* {q.rationale}")
                if q.auditor_notes:
                    lines.append(f"  - *Second AI reviewer's note:* {q.auditor_notes}")
            lines.append("")

        if discovery.experiments:
            lines.append("### Proposed Experiments (`X-xxx`)")
            for x in discovery.experiments:
                status_tag = x.verdict.upper()
                if x.guardrail_errors:
                    status_tag += f" [GUARDRAIL BLOCKED: {'; '.join(x.guardrail_errors)}]"
                lines.append(
                    f"- **`{x.experiment_id}`** [{status_tag} · `{x.gap_source}` · "
                    f"{x.frontmatter.get('compute_estimate')} compute / {x.frontmatter.get('time_estimate')}] — "
                    f"**{x.frontmatter.get('title')}**"
                )
                if x.frontmatter.get("summary"):
                    lines.append(f"  - *Summary:* {x.frontmatter.get('summary')}")
                if x.auditor_notes:
                    lines.append(f"  - *Second AI reviewer's note:* {x.auditor_notes}")
            lines.append("")

    if assessment_refresh is not None:
        lines.append(f"## Assessment Refresh (base: `{assessment_refresh.base_ref}`)")
        lines.append(f"- **Flagged records checked:** {len(assessment_refresh.flagged_ids)}")
        locked_props = [p for p in assessment_refresh.proposals if p.is_locked]
        tier1_props = [p for p in assessment_refresh.proposals if not p.is_locked]
        promoted_cnt = sum(1 for p in tier1_props if p.promoted_path is not None)
        lines.append(f"- **Tier 1 records promoted:** {promoted_cnt}/{len(tier1_props)}")
        lines.append(f"- **Human-locked records (advisory only):** {len(locked_props)}")
        lines.append("")

        if locked_props:
            lines.append("### Human-Locked Records (Advisory Only — Not Auto-Edited)")
            for prop in locked_props:
                maintainers = ", ".join(prop.existing_frontmatter.get("verified_by", [])) or "unassigned"
                lines.append(
                    f"- **`{prop.record_id}`** (`Tier {prop.existing_frontmatter.get('trust_tier')}`, "
                    f"maintainers: `{maintainers}`) — {prop.existing_frontmatter.get('title')}"
                )
                if prop.change_summary:
                    lines.append(f"  - *Advisory:* {prop.change_summary}")
                if prop.recommended_status_change:
                    lines.append(
                        f"  - *Suggested status change (human approval required):* "
                        f"`{prop.existing_frontmatter.get('status')}` -> `{prop.recommended_status_change}` "
                        f"({prop.recommended_status_reason})"
                    )
            lines.append("")

        if tier1_props:
            lines.append("### Tier 1 Assessment Refreshes")
            for prop in tier1_props:
                tag = prop.verdict.upper()
                if prop.guardrail_errors:
                    tag += f" [GUARDRAIL BLOCKED: {'; '.join(prop.guardrail_errors)}]"
                elif prop.promoted_path is not None:
                    tag += " · PROMOTED"
                elif prop.staged_path is not None:
                    tag += f" · STAGED ({prop.staged_path.name})"
                lines.append(
                    f"- **`{prop.record_id}`** [{tag}] — {prop.existing_frontmatter.get('title')}"
                )
                if prop.change_summary:
                    lines.append(f"  - *Change:* {prop.change_summary}")
                if prop.auditor_notes:
                    lines.append(f"  - *Second AI reviewer's note:* {prop.auditor_notes}")
                if prop.recommended_status_change:
                    lines.append(
                        f"  - *Suggested status change (human approval required):* "
                        f"`{prop.existing_frontmatter.get('status')}` -> `{prop.recommended_status_change}` "
                        f"({prop.recommended_status_reason})"
                    )
            lines.append("")

    out_path.write_text("\n".join(lines).strip() + "\n", encoding="utf-8")
    return out_path


def open_batch_pr(
    promoted_paths: list[Path],
    digest_path: Path,
    run_date: str | None = None,
    repo_root: Path = REPO_ROOT,
) -> str:
    """Create branch agent/intake-YYYY-MM-DD, commit Tier 1 additions, and open a GitHub PR via gh CLI."""
    if not promoted_paths:
        return "No Tier 1 files to promote; skipping PR creation."
    run_date = run_date or date.today().isoformat()
    branch = f"agent/intake-{run_date}"

    subprocess.run(["git", "checkout", "-b", branch], cwd=repo_root, check=True)
    rel_paths = [str(p.relative_to(repo_root)) for p in promoted_paths]
    subprocess.run(["git", "add", *rel_paths], cwd=repo_root, check=True)
    subprocess.run(
        ["git", "commit", "-m", f"Agent batch intake ({run_date}): add {len(promoted_paths)} Tier 1 evidence record(s)"],
        cwd=repo_root,
        check=True,
    )
    subprocess.run(["git", "push", "-u", "origin", branch], cwd=repo_root, check=True)

    pr_body = digest_path.read_text(encoding="utf-8")
    proc = subprocess.run(
        [
            "gh",
            "pr",
            "create",
            "--title",
            f"Weekly AI Cross-Checked Intake ({run_date})",
            "--body",
            pr_body,
        ],
        cwd=repo_root,
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()
