"""CLI entrypoint for the local multi-LLM alignment research pipeline.

Usage:
    python3 -m pipeline.run --mock
    python3 -m pipeline.run --provider cli --inbox-only
    python3 -m pipeline.run --provider api --promote --open-pr
"""

from __future__ import annotations

import argparse
import math
import xml.etree.ElementTree as ET
import sys
from datetime import date
from pathlib import Path

from .agents import (
    run_adversarial_auditor,
    run_framing_extraction,
    run_gap_discovery,
    run_generator,
    run_triage,
)
from .readability import summarize_evidence
from .config import (
    CONTRIBUTORS_FILE,
    DIGESTS_DIR,
    EVIDENCE_DIR,
    EXPERIMENTS_DIR,
    FRAMING_INBOX_FILE,
    HYPOTHESES_DIR,
    INBOX_FILE,
    INTAKE_CACHE_DIR,
    PROPOSALS_DIR,
    PROPOSED_HYPOTHESES_FILE,
    QUESTIONS_DIR,
    REJECTED_FILE,
    REPO_ROOT,
    STYLE_GUIDE_FILE,
    PipelineConfig,
)
from .fetcher import (
    cache_candidate,
    fetch_candidates,
    fetch_framing_sources,
)
from .guardrail import (
    audit_content_hash,
    audit_content_governance,
    run_assessment_refresh_guardrail,
    run_discovery_guardrail,
    run_evidence_guardrail,
)
from .publications import resolve_intake_publication
from .llm import build_clients, LLMProviderError, UsageTracker
from . import editorial
from .models import (
    AssessmentRefreshReport,
    CandidateSource,
    DiscoveryReport,
    HypothesisProposalReport,
    HypothesisSignal,
    TriageDecision,
    append_hypothesis_signals,
    detect_flagged_assessments,
    load_existing_evidence,
    load_existing_experiments,
    load_existing_hypotheses,
    load_existing_questions,
    load_hypothesis_signals,
    mark_hypothesis_signals_drafted,
    next_evidence_id,
    next_experiment_id,
    next_hypothesis_id,
    next_question_id,
)
from .pr_bot import (
    ProcessedItem,
    open_batch_pr,
    promote_assessment_refreshes,
    promote_discovery_proposals,
    promote_to_content,
    stage_assessment_refreshes,
    stage_discovery_proposals,
    stage_hypothesis_proposals,
    write_staged_proposal,
    write_weekly_digest,
)


def run_pipeline(
    config: PipelineConfig,
    candidates: list[CandidateSource] | None = None,
    inbox_only: bool = False,
    rss_only: bool = False,
    snowball_only: bool = False,
    discover_gaps: bool = False,
    discover_only: bool = False,
    framing_inbox: bool = False,
    propose_hypotheses: bool = False,
    propose_hypotheses_only: bool = False,
    min_hypothesis_signals: int = 1,
    refresh_assessments: bool = False,
    refresh_base_ref: str = "HEAD",
    refresh_ids: list[str] | None = None,
    refresh_stale_only: bool = False,
    cluster: str | None = None,
    promote: bool = False,
    open_pr: bool = False,
    repo_root: Path = REPO_ROOT,
    hypotheses_dir: Path = HYPOTHESES_DIR,
    evidence_dir: Path = EVIDENCE_DIR,
    questions_dir: Path = QUESTIONS_DIR,
    experiments_dir: Path = EXPERIMENTS_DIR,
    contributors_file: Path = CONTRIBUTORS_FILE,
    proposals_dir: Path = PROPOSALS_DIR,
    digests_dir: Path = DIGESTS_DIR,
    cache_dir: Path = INTAKE_CACHE_DIR,
    inbox_file: Path = INBOX_FILE,
    framing_inbox_file: Path = FRAMING_INBOX_FILE,
    proposed_hypotheses_file: Path = PROPOSED_HYPOTHESES_FILE,
    rejected_file: Path = REJECTED_FILE,
    style_guide_file: Path = STYLE_GUIDE_FILE,
) -> tuple[list[ProcessedItem], Path]:
    """Execute: Governance Check -> Fetch -> Triage -> Generate -> Audit -> Guardrail -> Discovery -> Hypothesis Proposal -> Digest."""
    from .library import Library
    from .prior_work import candidates as prior_candidates, compare, external_check

    verbose = config.provider_mode != "mock"
    library = Library(cache_dir.parent.parent / "library" if cache_dir == INTAKE_CACHE_DIR else cache_dir / "library") if verbose else None
    comparisons = []

    def investigate(fm, body, questions, evidence):
        if library is None:
            return None
        record = {**fm, "_body": body}
        rid = fm["id"]
        try:
            external = external_check(library, record)
            hits = prior_candidates(library, record, questions, evidence) + external
            result, reason = compare(record, hits, generator_client, auditor_client,
                                     "Local search and one targeted arXiv query. Literature coverage is incomplete.")
            comparisons.append(f"{rid} · {reason}")
            return result
        except (ValueError, KeyError, TypeError, ET.ParseError, OSError, LLMProviderError) as exc:
            comparisons.append(f"{rid} · Prior-work check failed. {exc}")
            return None

    def _log(msg: str) -> None:
        if verbose:
            print(msg, flush=True)

    gov_errors = audit_content_governance(hypotheses_dir, evidence_dir, contributors_file)
    if gov_errors:
        raise RuntimeError("Existing content/ failed governance audit:\n" + "\n".join(gov_errors))

    hypotheses = load_existing_hypotheses(hypotheses_dir)
    if not hypotheses:
        raise RuntimeError(f"No hypotheses found in {hypotheses_dir}.")

    if (
        discover_only
        or propose_hypotheses_only
        or (refresh_assessments and not inbox_only and not rss_only and not snowball_only and not framing_inbox)
        or (framing_inbox and not inbox_only and not rss_only and not snowball_only)
    ):
        candidates = []
        if discover_only:
            discover_gaps = True
        if propose_hypotheses_only:
            propose_hypotheses = True
    elif candidates is None:
        if config.provider_mode == "mock":
            candidates = [
                CandidateSource(
                    source_id="arxiv:2601.00001",
                    title="Equal-Budget Critique vs. Multi-Round Debate on Verifiable Reasoning",
                    authors=["Alex Demo", "Sam Example"],
                    year=2026,
                    source_url="https://arxiv.org/abs/2601.00001",
                    arxiv_id="2601.00001",
                    abstract=(
                        "We evaluate whether extra debate rounds improve weak judge accuracy. "
                        "Across three verifiable reasoning benchmarks, an equal-budget independent "
                        "critique matched multi-round debate while using fewer judge tokens."
                    ),
                    full_text=(
                        "Title: Equal-Budget Critique vs. Multi-Round Debate on Verifiable Reasoning\n\n"
                        "Abstract:\n"
                        "We evaluate whether extra debate rounds improve weak judge accuracy. "
                        "Across three verifiable reasoning benchmarks, an equal-budget independent "
                        "critique matched multi-round debate while using fewer judge tokens."
                    ),
                    origin="mock",
                )
            ]
        else:
            _log(
                f"[fetch] Gathering candidates (max={config.max_candidates_per_run}, "
                f"arxiv_sort={config.arxiv_sort_by})..."
            )
            candidates = fetch_candidates(
                config,
                inbox_only=inbox_only,
                rss_only=rss_only,
                snowball_only=snowball_only,
                evidence_dir=evidence_dir,
                inbox_file=inbox_file,
                rejected_file=rejected_file,
            )

    if candidates:
        origin_counts: dict[str, int] = {}
        for c in candidates:
            origin_counts[c.origin] = origin_counts.get(c.origin, 0) + 1
        breakdown = ", ".join(f"{k}={v}" for k, v in sorted(origin_counts.items()))
        cap_note = f", max_accepted={config.max_accepted_per_run}" if config.max_accepted_per_run is not None else ""
        _log(f"[fetch] Ready to triage {len(candidates)} candidate(s) ({breakdown}{cap_note}).")

    tracker = UsageTracker()
    triage_client, generator_client, auditor_client = build_clients(config, tracker)
    processed: list[ProcessedItem] = []
    unmapped_hypotheses: list[tuple[CandidateSource, str]] = []
    triage_rejections: list[tuple[CandidateSource, TriageDecision]] = []
    ambiguous_publications: list[dict[str, object]] = []

    total_candidates = len(candidates)
    for idx, candidate in enumerate(candidates, start=1):
        if config.max_accepted_per_run is not None and len(processed) >= config.max_accepted_per_run:
            _log(f"[limit] Reached --max-accepted {config.max_accepted_per_run}; stopping candidate loop.")
            break
        short_title = candidate.title[:75] + ("..." if len(candidate.title) > 75 else "")
        _log(f"[{idx}/{total_candidates}] ({candidate.origin}) {short_title}")
        cache_candidate(candidate, cache_dir=cache_dir)
        try:
            triage = run_triage(
                triage_client,
                candidate,
                hypotheses,
                max_hypotheses=config.max_hypotheses_in_prompt,
                cluster_filter=cluster,
            )
        except LLMProviderError as exc:
            print(f"[warn] Skipping {candidate.source_id} at triage due to LLM error: {exc}", file=sys.stderr, flush=True)
            continue
        sig_tag = " [+hypothesis signal]" if triage.proposed_new_hypothesis else ""
        if triage.proposed_new_hypothesis:
            unmapped_hypotheses.append((candidate, triage.proposed_new_hypothesis))
        if not triage.relevant or triage.score < config.triage_threshold:
            _log(f"    triage: SKIP (score={triage.score:.2f}){sig_tag}")
            triage_rejections.append((candidate, triage))
            continue
        targets_str = ", ".join(triage.candidate_hypotheses) or "none"
        _log(f"    triage: PASS (score={triage.score:.2f}, targets={targets_str}){sig_tag}")

        ev_id = next_evidence_id(evidence_dir, proposals_dir)
        pub_resolution = resolve_intake_publication(
            candidate,
            lib=library,
            offline=(config.provider_mode == "mock"),
        )
        if pub_resolution.get("ambiguous"):
            ambiguous_publications.append(
                {
                    "evidence_id": ev_id,
                    "title": candidate.title,
                    "source_url": candidate.source_url,
                    "note": pub_resolution.get("note", ""),
                    "candidates": pub_resolution.get("candidates", []),
                    "journal_ref": pub_resolution.get("journal_ref", ""),
                }
            )
        try:
            if config.provider_mode == "mock":
                fm, body, related_leads = run_generator(
                    generator_client, candidate, ev_id, hypotheses, style_guide_file,
                    triage.candidate_hypotheses, config.max_hypotheses_in_prompt, cluster,
                    publication_info=pub_resolution)
                audit = run_adversarial_auditor(auditor_client, candidate, fm, body, style_guide_file)
                if audit.agreement != "disagreed":
                    issue = summarize_evidence(fm, generator_client, auditor_client, style_guide_file)
                    if issue:
                        audit.agreement = "disagreed"
                        audit.auditor_notes += " " + issue
            else:
                from .extraction import extract
                try:
                    doc = library.retrieve(candidate)
                except (ValueError, OSError) as exc:
                    print(f"[warn] {candidate.source_id}: {exc}", file=sys.stderr)
                    continue
                candidate = doc.source
                cache_candidate(candidate, cache_dir=cache_dir)
                fm, body, related_leads, audit = extract(
                    doc, generator_client, auditor_client, ev_id, hypotheses, style_guide_file,
                    triage.candidate_hypotheses, config.max_hypotheses_in_prompt, cluster,
                    publication_info=pub_resolution)
        except LLMProviderError as exc:
            print(f"[warn] Skipping {candidate.source_id} during generation/audit due to LLM error: {exc}", file=sys.stderr, flush=True)
            continue

        # Attach multi-LLM audit provenance
        fm["ai_audit"] = {
            "generator": generator_client.model_name,
            "auditor": auditor_client.model_name,
            "agreement": audit.agreement,
            "last_run": date.today().isoformat(),
            "content_hash": audit_content_hash(fm, body),
        }
        if audit.auditor_notes:
            fm["ai_audit"]["auditor_notes"] = audit.auditor_notes

        # Promote draft to Tier 1 only when models did not disagree; otherwise keep Tier 0 in staging
        incomplete = fm.get("coverage", {}).get("status") in ("partial", "abstract_only")
        if not incomplete and audit.agreement in ("agreed", "agreed_with_caveats"):
            fm["trust_tier"] = 1
            for link in fm.get("links", []):
                link["edge_tier"] = 1

        target_content_path = evidence_dir / f"{ev_id}.md"
        guardrail = run_evidence_guardrail(
            frontmatter=fm,
            raw_source_text=candidate.full_text,
            existing_hypotheses=hypotheses,
            target_content_path=target_content_path,
            allow_staging_tier0=(incomplete or audit.agreement == "disagreed"),
            new_record=True,
        )

        if not guardrail.passed:
            status = "failed_guardrail"
        elif incomplete or audit.agreement == "disagreed":
            status = "held_disagreement"
        else:
            status = "ready_tier1"

        staged_path = write_staged_proposal(ev_id, fm, body, proposals_dir=proposals_dir)
        item = ProcessedItem(
            candidate=candidate,
            evidence_id=ev_id,
            frontmatter=fm,
            body=body,
            audit=audit,
            guardrail=guardrail,
            status=status,
            staged_path=staged_path,
            related_work_leads=related_leads,
        )
        if promote and status == "ready_tier1":
            promote_to_content(item, evidence_dir=evidence_dir)
            _log(f"    -> {ev_id}: {status} (agreement={audit.agreement}, promoted)")
        else:
            _log(f"    -> {ev_id}: {status} (agreement={audit.agreement}, staged)")
        processed.append(item)

    discovery: DiscoveryReport | None = None
    promoted_discovery_paths: list[Path] = []
    if framing_inbox or discover_gaps:
        existing_evidence = load_existing_evidence(evidence_dir)
        existing_questions = load_existing_questions(questions_dir)
        existing_experiments = load_existing_experiments(experiments_dir)
        next_q = int(next_question_id(questions_dir, proposals_dir).split("-")[1])
        next_x = int(next_experiment_id(experiments_dir, proposals_dir).split("-")[1])

        discovery = DiscoveryReport(cluster=cluster)

        if framing_inbox:
            framing_sources = fetch_framing_sources(
                framing_inbox_file=framing_inbox_file,
                timeout=config.http_timeout_seconds,
            )
            if framing_sources:
                framing_report, framing_hypotheses = run_framing_extraction(
                    generator_client,
                    sources=framing_sources,
                    hypotheses=hypotheses,
                    evidence=existing_evidence,
                    questions=existing_questions,
                    experiments=existing_experiments,
                    next_q_num=next_q,
                    cluster=cluster,
                    style_guide_file=style_guide_file,
                )
                discovery.questions.extend(framing_report.questions)
                unmapped_hypotheses.extend(framing_hypotheses)
                next_q += len(framing_report.questions)

        if discover_gaps:
            _log(f"[discover] Drafting Open Questions & Experiments for {cluster or 'all clusters'}...")
            gap_report = run_gap_discovery(
                generator_client,
                hypotheses=hypotheses,
                evidence=existing_evidence,
                questions=existing_questions,
                experiments=existing_experiments,
                next_q_num=next_q,
                next_x_num=next_x,
                cluster=cluster,
                style_guide_file=style_guide_file,
            )
            discovery.questions.extend(gap_report.questions)
            discovery.experiments.extend(gap_report.experiments)

        if discovery.questions or discovery.experiments:
            _log(
                f"[discover] Auditing {len(discovery.questions)} question(s) and "
                f"{len(discovery.experiments)} experiment(s) ({auditor_client.model_name})..."
            )
            discovery = editorial.audit_discovery(
                discovery, hypotheses, existing_evidence, existing_questions, existing_experiments,
                generator_client, auditor_client, style_guide_file)
            if library is not None:
                for x in discovery.experiments:
                    if x.verdict != "keep":
                        continue
                    check = investigate(x.frontmatter, x.body, existing_questions, existing_evidence)
                    if check:
                        x.frontmatter["prior_work"] = check
                    if not check or check["kind"] == "direct":
                        x.verdict = "revise"
                        x.auditor_notes += " Human prior-work review required before promotion."
            discovery = run_discovery_guardrail(
                report=discovery,
                existing_hypotheses=hypotheses,
                existing_questions=existing_questions,
                existing_evidence=existing_evidence,
                questions_dir=questions_dir,
                experiments_dir=experiments_dir,
                generator_model=generator_client.model_name,
                auditor_model=auditor_client.model_name,
                run_date=date.today().isoformat(),
            )
            stage_discovery_proposals(discovery, proposals_dir=proposals_dir)
            if promote:
                promoted_discovery_paths = promote_discovery_proposals(
                    discovery,
                    questions_dir=questions_dir,
                    experiments_dir=experiments_dir,
                )
            kept_q = sum(1 for q in discovery.questions if q.verdict == "keep" and not q.guardrail_errors)
            kept_x = sum(1 for x in discovery.experiments if x.verdict == "keep" and not x.guardrail_errors)
            _log(
                f"[discover] Done: {kept_q}/{len(discovery.questions)} question(s) and "
                f"{kept_x}/{len(discovery.experiments)} experiment(s) passed audit "
                f"({len(promoted_discovery_paths)} promoted)."
            )

    # Persist any new unmapped hypothesis signals collected during triage or framing extraction.
    if unmapped_hypotheses:
        today_str = date.today().isoformat()
        new_signals = [
            HypothesisSignal(
                proposed_title=proposed_title,
                source_id=cand.source_id,
                source_title=cand.title,
                source_url=cand.source_url,
                source_origin=cand.origin,
                abstract_snippet=(cand.abstract or cand.full_text)[:400],
                seen_date=today_str,
            )
            for cand, proposed_title in unmapped_hypotheses
        ]
        append_hypothesis_signals(proposed_hypotheses_file, new_signals)

    all_signals = load_hypothesis_signals(proposed_hypotheses_file)
    pending_signals = [s for s in all_signals if s.status == "pending"]

    hypothesis_proposals: HypothesisProposalReport | None = None
    if propose_hypotheses and len(pending_signals) >= max(1, min_hypothesis_signals):
        _log(f"[hypotheses] Synthesizing & auditing drafts from {len(pending_signals)} pending signal(s)...")
        next_h = int(next_hypothesis_id(hypotheses_dir, proposals_dir).split("-")[1])
        hypothesis_proposals = editorial.propose(
            pending_signals, hypotheses, next_h, cluster, generator_client, auditor_client,
            hypotheses_dir, style_guide_file)
        if hypothesis_proposals.proposals:
            # Hypotheses are ALWAYS human-gated: stage in staging/proposals/ only, NEVER auto-promote.
            stage_hypothesis_proposals(hypothesis_proposals, proposals_dir=proposals_dir)

            consumed_keys = {s.dedup_key() for s in pending_signals}
            h_id_map: dict[tuple[str, str], str] = {}
            for prop in hypothesis_proposals.proposals:
                if prop.verdict != "drop":
                    for k in prop.matched_signal_keys:
                        h_id_map[k] = prop.hypothesis_id
            mark_hypothesis_signals_drafted(
                proposed_hypotheses_file,
                consumed_keys=consumed_keys,
                hypothesis_id_map=h_id_map,
            )
            pending_signals = [
                s for s in load_hypothesis_signals(proposed_hypotheses_file) if s.status == "pending"
            ]

    assessment_refresh: AssessmentRefreshReport | None = None
    promoted_refresh_paths: list[Path] = []
    if refresh_assessments:
        live_hypotheses = load_existing_hypotheses(hypotheses_dir)
        live_questions = load_existing_questions(questions_dir)
        live_experiments = load_existing_experiments(experiments_dir)
        live_evidence = load_existing_evidence(evidence_dir)
        if refresh_ids:
            flagged_ids = [
                rid.strip()
                for rid in refresh_ids
                if rid.strip() in live_hypotheses or rid.strip() in live_questions or rid.strip() in live_experiments
            ]
        else:
            flagged_ids = detect_flagged_assessments(
                repo_root=repo_root,
                hypotheses_dir=hypotheses_dir,
                questions_dir=questions_dir,
                evidence_dir=evidence_dir,
                base_ref=refresh_base_ref,
                cluster=cluster,
                stale_by_date=refresh_stale_only,
                experiments_dir=experiments_dir,
            )
        assessment_refresh = AssessmentRefreshReport(base_ref=refresh_base_ref, flagged_ids=flagged_ids)
        _log(f"[refresh] Found {len(flagged_ids)} flagged assessment(s) to review (base={refresh_base_ref}).")
        today_str = date.today().isoformat()
        for idx, rid in enumerate(flagged_ids, start=1):
            if rid in live_experiments:
                x = live_experiments[rid]
                check = investigate(x, x["_body"], live_questions, live_evidence)
                if check and not x.get("human_locked") and x["trust_tier"] == 1:
                    from .models import dump_markdown_frontmatter
                    updated = {k:v for k,v in x.items() if not k.startswith("_")}
                    updated["prior_work"] = check
                    proposals_dir.mkdir(parents=True, exist_ok=True)
                    (proposals_dir / f"refresh-{rid}.md").write_text(dump_markdown_frontmatter(updated, x["_body"]))
                continue
            is_h = rid in live_hypotheses
            rec_type = "hypothesis" if is_h else "question"
            rec_fm = live_hypotheses[rid] if is_h else live_questions[rid]
            locked = bool(rec_fm.get("human_locked") is True or rec_fm.get("trust_tier") in (2, 3))
            _log(
                f"[refresh {idx}/{len(flagged_ids)}] {rid} ({rec_type}"
                f"{', HUMAN-LOCKED advisory only' if locked else ''})..."
            )
            try:
                prop = editorial.assessments(rec_fm, live_hypotheses, live_evidence,
                                             generator_client, auditor_client, style_guide_file)
            except LLMProviderError as exc:
                print(
                    f"[warn] Assessment refresh failed for {rid}; skipping ({exc})",
                    file=sys.stderr,
                    flush=True,
                )
                continue

            single_report = AssessmentRefreshReport(
                base_ref=refresh_base_ref,
                flagged_ids=[rid],
                proposals=[prop],
            )
            run_assessment_refresh_guardrail(
                single_report,
                existing_hypotheses=live_hypotheses,
                existing_evidence=live_evidence,
                hypotheses_dir=hypotheses_dir,
                questions_dir=questions_dir,
                generator_model=generator_client.model_name,
                auditor_model=auditor_client.model_name,
                run_date=today_str,
            )
            stage_assessment_refreshes(single_report, proposals_dir=proposals_dir)
            if promote and not prop.is_locked and prop.verdict in ("keep", "no_change") and not prop.guardrail_errors:
                promoted_refresh_paths.extend(
                    promote_assessment_refreshes(
                        single_report,
                        hypotheses_dir=hypotheses_dir,
                        questions_dir=questions_dir,
                    )
                )
            status_msg = prop.verdict.upper()
            if prop.guardrail_errors:
                status_msg += f" (guardrail blocked: {'; '.join(prop.guardrail_errors)})"
            elif prop.promoted_path is not None:
                status_msg += " -> promoted"
            _log(f"    result: {status_msg}")
            assessment_refresh.proposals.append(prop)

    digest_path = write_weekly_digest(
        processed,
        digests_dir=digests_dir,
        usage=tracker,
        candidates_fetched=len(candidates),
        discovery=discovery,
        unmapped_hypotheses=unmapped_hypotheses,
        triage_rejections=triage_rejections,
        hypothesis_proposals=hypothesis_proposals,
        pending_hypothesis_signals=len(pending_signals),
        assessment_refresh=assessment_refresh,
        ambiguous_publications=ambiguous_publications,
    )

    if comparisons:
        with digest_path.open("a", encoding="utf-8") as fh:
            fh.write("\n## Experiment comparisons for human review\n\n" + "\n".join("- " + s for s in comparisons) + "\n")

    if open_pr:
        promoted_paths = [x.promoted_path for x in processed if x.promoted_path is not None]
        promoted_paths.extend(promoted_discovery_paths)
        promoted_paths.extend(promoted_refresh_paths)
        open_batch_pr(promoted_paths, digest_path)

    return processed, digest_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the local multi-LLM alignment research pipeline.")
    parser.add_argument(
        "--provider",
        choices=["hybrid", "cli", "api", "mock"],
        default="hybrid",
        help="LLM backend preset (hybrid = Gemini CLI + Anthropic API).",
    )
    parser.add_argument("--triage-provider", choices=["cli", "api", "mock"], default=None)
    parser.add_argument("--generator-provider", choices=["cli", "api", "mock"], default=None)
    parser.add_argument("--auditor-provider", choices=["cli", "api", "mock"], default=None)
    parser.add_argument("--auditor-model", type=str, default=None, help="Override adversarial auditor model name.")
    parser.add_argument("--mock", action="store_true", help="Shortcut for --provider mock (offline dry run).")
    parser.add_argument("--inbox-only", action="store_true", help="Only fetch URLs/arXiv IDs from staging/intake/inbox.txt.")
    parser.add_argument("--rss-only", action="store_true", help="Only fetch Alignment Forum & lab safety RSS feeds.")
    parser.add_argument("--snowball-only", action="store_true", help="Only run deterministic OpenAlex citation snowballing from existing content/evidence/.")
    parser.add_argument("--no-snowball", action="store_true", help="Disable deterministic citation snowballing during normal intake.")
    parser.add_argument("--discover-gaps", action="store_true", help="Run the Graph-Level Question & Gap Discovery pass after intake.")
    parser.add_argument("--discover-only", action="store_true", help="Skip paper intake and run ONLY the Question & Gap Discovery pass.")
    parser.add_argument("--framing-inbox", action="store_true", help="Extract Open Questions (Q-xxx) & Proposed Hypotheses from staging/intake/framing_inbox.txt (podcasts/agendas).")
    parser.add_argument("--propose-hypotheses", action="store_true", help="Synthesize & adversarially audit staged H-xxx.md drafts from accumulated signals (never auto-promoted).")
    parser.add_argument("--propose-hypotheses-only", action="store_true", help="Skip paper intake and run ONLY the hypothesis-proposal pass on staging/intake/proposed_hypotheses.jsonl.")
    parser.add_argument("--min-hypothesis-signals", type=int, default=1, help="Minimum pending signals required before synthesizing H-xxx drafts (default: 1).")
    parser.add_argument("--refresh-assessments", action="store_true", help="Refresh flagged Tier 1 H-xxx/Q-xxx assessments after evidence changes and emit advisory briefs for human-locked records.")
    parser.add_argument("--base-ref", type=str, default="HEAD", help="Git ref to diff evidence changes against for --refresh-assessments (default: HEAD).")
    parser.add_argument("--refresh-ids", type=str, default=None, help="Comma-separated H-xxx/Q-xxx IDs to refresh explicitly (overrides git diff detection).")
    parser.add_argument("--stale-only", action="store_true", help="Flag records whose last_checked is older than a linked evidence record's last_checked instead of using git diff.")
    parser.add_argument("--cluster", type=str, default=None, help="Limit triage/gap discovery to a single cluster (e.g., scalable-oversight).")
    parser.add_argument("--max-candidates", type=int, default=16, help="Max automated candidates to fetch/triage in this run (inbox.txt is never truncated).")
    parser.add_argument("--max-accepted", type=int, default=None, help="Optional cap on how many triage-passing candidates undergo full Generator+Auditor extraction in this run.")
    parser.add_argument("--arxiv-sort", choices=["submittedDate", "lastUpdatedDate", "relevance"], default="submittedDate", help="arXiv sort order (use lastUpdatedDate or relevance for seeding/backfill).")
    parser.add_argument("--promote", action="store_true", help="Write guardrailed Tier 1 proposals into content/.")
    parser.add_argument("--open-pr", action="store_true", help="Commit promoted files to agent/intake-YYYY-MM-DD and open a GitHub PR.")
    args = parser.parse_args()

    # Keep one-off publishing, custom source filters and mock fixtures compatible.
    # Ordinary intake and standalone editorial commands use the durable worker.
    defaults = parser.parse_args([])
    supplied = {k for k, v in vars(args).items() if v != getattr(defaults, k)}
    actions = {"discover_only": "discover-gaps", "propose_hypotheses_only": "propose-hypotheses"}
    if args.provider != "mock" and supplied <= {"provider", *actions} and len(supplied & actions.keys()) <= 1:
        from .maintenance import main as maintain
        period = next((v for k, v in actions.items() if k in supplied), "daily")
        maintain([period, "--provider", args.provider])
        return
    if args.provider != "mock" and args.refresh_assessments and args.refresh_ids and supplied <= {
        "provider", "refresh_assessments", "refresh_ids"
    }:
        from .maintenance import main as maintain
        maintain(["refresh", "--provider", args.provider, "--ids", *args.refresh_ids.split(",")])
        return

    mode = "mock" if args.mock else args.provider
    default_auditor_model = (
        "claude-sonnet-5-5-medium" if (args.auditor_provider or ("cli" if mode == "cli" else "api")) == "cli"
        else "claude-sonnet-4-20250514"
    )
    active_auto_sources = (
        1
        if (args.snowball_only or args.rss_only)
        else (5 if args.no_snowball else 6)
    )
    per_source_cap = max(1, math.ceil(args.max_candidates / active_auto_sources))
    arxiv_cap = max(per_source_cap, math.ceil(args.max_candidates * 0.4))
    static_lab_cap = max(2, min(per_source_cap, 6))
    config = PipelineConfig(
        provider_mode=mode,
        triage_provider=args.triage_provider,
        generator_provider=args.generator_provider,
        auditor_provider=args.auditor_provider,
        auditor_model=args.auditor_model or default_auditor_model,
        max_candidates_per_run=args.max_candidates,
        max_accepted_per_run=args.max_accepted,
        max_snowball_candidates=per_source_cap,
        max_arxiv_candidates=arxiv_cap,
        max_rss_candidates=max(per_source_cap, math.ceil(args.max_candidates * 0.25)),
        max_transformer_circuits_candidates=static_lab_cap,
        max_anthropic_alignment_candidates=static_lab_cap,
        max_goodfire_candidates=static_lab_cap,
        arxiv_sort_by=args.arxiv_sort,
        enable_snowball=not args.no_snowball,
    )
    items, digest_path = run_pipeline(
        config=config,
        inbox_only=args.inbox_only,
        rss_only=args.rss_only,
        snowball_only=args.snowball_only,
        discover_gaps=args.discover_gaps,
        discover_only=args.discover_only,
        framing_inbox=args.framing_inbox,
        propose_hypotheses=args.propose_hypotheses,
        propose_hypotheses_only=args.propose_hypotheses_only,
        min_hypothesis_signals=args.min_hypothesis_signals,
        refresh_assessments=args.refresh_assessments,
        refresh_base_ref=args.base_ref,
        refresh_ids=[x.strip() for x in args.refresh_ids.split(",") if x.strip()] if args.refresh_ids else None,
        refresh_stale_only=args.stale_only,
        cluster=args.cluster,
        promote=args.promote,
        open_pr=args.open_pr,
    )
    print(f"Processed {len(items)} candidate(s). Digest written to: {digest_path}")
    for item in items:
        print(f"  - {item.evidence_id}: {item.status} (agreement={item.audit.agreement}, conflicts={len(item.guardrail.locked_conflicts)})")


if __name__ == "__main__":
    main()
