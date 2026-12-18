"""Durable, staging-only maintenance. See pipeline/README.md for operations."""
from __future__ import annotations

import argparse
import fcntl
import json
import os
import re
import time
import subprocess
import xml.etree.ElementTree as ET
from datetime import date

from . import agents, editorial, fetcher, search_coverage
from .supervision import REVIEWERS, supervise
from .backfill import from_record, priority, records
from .config import (EVIDENCE_DIR, EXPERIMENTS_DIR, HYPOTHESES_DIR, QUESTIONS_DIR,
                     STYLE_GUIDE_FILE, PROPOSALS_DIR, PROPOSED_HYPOTHESES_FILE,
                     CONTRIBUTORS_FILE, PipelineConfig)
from .discovery import ANCHORS, discover, enqueue, stub, short_terms, expand_queries
from .extraction import extract
from .guardrail import (
    SUCCESSFUL_AUDIT_AGREEMENTS,
    HumanLockViolation,
    assert_no_locked_file_edit,
    audit_content_governance,
    audit_content_hash,
    audit_staleness_reason,
    run_assessment_refresh_guardrail,
    run_discovery_guardrail,
    run_evidence_guardrail,
)
from .library import Library, TOPICS, digest, key, timestamp
from .llm import LLMProviderError, UsageTracker, MODEL_PRICING_USD_PER_M, build_clients
from .models import (AssessmentRefreshReport, CandidateSource, DiscoveryReport, HypothesisSignal,
                     ProposedExperiment, append_hypothesis_signals, dump_markdown_frontmatter,
                     load_existing_evidence, load_existing_experiments,
                     load_existing_hypotheses, load_existing_questions, load_hypothesis_signals,
                     next_evidence_id, next_experiment_id, next_hypothesis_id, next_question_id,
                     parse_markdown_frontmatter, validate_experiment_frontmatter)
from .prior_work import candidates, compare, external_check
from .publications import recheck_publications, resolve_intake_publication
from .queueing import prioritize, READING


class Deferred(Exception):
    """A later run may resume from cached responses."""


class Meter:
    def __init__(self, lib, tracker, calls, euros, usd_to_eur):
        self.lib, self.tracker = lib, tracker
        self.left, self.limit, self.rate = calls, euros, usd_to_eur
        self.month = "cost:" + date.today().strftime("%Y-%m")
        self.spent = lib.get(self.month, 0.0)

    def wrap(self, client, role, paid):
        meter = self
        class Cached:
            model_name = client.model_name
            requests = 0

            def generate_json(self, system_prompt, user_prompt):
                self.requests += 1
                identity = "response:" + digest(json.dumps([role, type(client).__name__, self.model_name,
                                                             system_prompt, user_prompt]))
                saved = meter.lib.get(identity)
                if saved is not None:
                    return saved
                # Conservatively reserve one input token per UTF-8 byte and an output allowance.
                rates = MODEL_PRICING_USD_PER_M.get(self.model_name, (3.0, 15.0))
                reserve = (len((system_prompt + user_prompt).encode()) * rates[0] +
                           8192 * rates[1]) / 1_000_000 * meter.rate
                if meter.left <= 0 or (paid and meter.spent + reserve > meter.limit):
                    raise Deferred("Model budget exhausted")
                meter.left -= 1
                before = meter.tracker.estimated_cost_usd
                try:
                    result = client.generate_json(system_prompt, user_prompt)
                finally:
                    meter.spent += (meter.tracker.estimated_cost_usd - before) * meter.rate
                    meter.lib.put(meter.month, meter.spent)
                meter.lib.put(identity, result)
                return result
        return Cached()


def stage(lib, record_id, fm, body, original, text=None):
    """Keep proposals apart from manual batches. Never overwrite a source record."""
    if original:
        assert_no_locked_file_edit(original["_path"])
    if not re.fullmatch(r"[HEQX]-\d{3}", record_id) or fm.get("id") != record_id:
        raise ValueError("Invalid draft ID")
    folder = lib.path / "review"
    folder.mkdir(exist_ok=True)
    target = folder / (record_id + ".md")
    stamp = lib.get("draft:" + record_id, {})
    if target.exists() and digest(target.read_bytes()) != stamp.get("draft"):
        raise ValueError(f"{record_id} has manual edits in review. Move them aside before refreshing.")
    text = text or dump_markdown_frontmatter(fm, body)
    if not target.exists() or target.read_text() != text:
        temp = target.with_suffix(".tmp")
        temp.write_text(text)
        temp.replace(target)
    lib.put("draft:" + record_id, {"base": digest(original["_path"].read_bytes()) if original else None,
                                   "draft": digest(text)})
    return target


def overlay(lib, evidence, log):
    """Use only accepted Tier 1 drafts whose published base is unchanged."""
    combined = dict(evidence)
    for path in sorted((lib.path / "review").glob("E-*.md")):
        old = evidence.get(path.stem)
        base = digest(old["_path"].read_bytes()) if old else None
        stamp = lib.get("draft:" + path.stem, {})
        if stamp.get("base") != base or stamp.get("draft") != digest(path.read_bytes()):
            if base != stamp.get("draft"):
                log.append(f"{path.stem} draft out of date or manually changed. Review separately.")
            continue
        fm, body = parse_markdown_frontmatter(path.read_text())
        identity = key(from_record(fm))
        if fm.get("coverage", {}).get("sha256") != lib.get("current:" + identity):
            log.append(f"{path.stem} draft has stale source data. Review separately.")
            continue
        combined[path.stem] = {**fm, "_body": body, "_path":path}
    return combined


def process(lib, row, models, hypotheses, evidence, rejected, log, profiles=None, mode="selective"):
    src = CandidateSource(**json.loads(row["metadata"]))
    identity = key(src)
    if identity in rejected or src.arxiv_id in rejected or src.source_url.rstrip("/") in rejected:
        return "dismissed"
    original = next((e for e in evidence.values() if key(from_record(e)) == identity), None)
    if original:
        try:
            assert_no_locked_file_edit(original["_path"])
        except HumanLockViolation:
            log.append(f"[{original['id']}]({src.source_url}) locked. Review source revision manually.")
            return "advisory"
    triage, generator, auditor = models
    doc = lib.load(identity)
    if not src.title and (not doc or doc.source.authors == ["Unknown"]):
        if src.arxiv_id:
            src = fetcher.fetch_arxiv_by_id(src.arxiv_id, fetch_full_html=False, origin=src.origin)
        else:
            src = fetcher.fetch_generic_url_candidate(src.source_url, origin=src.origin)
        if not src:
            raise ValueError("No source metadata")
    if not src.title and doc:
        src = doc.source
    match = lib.get("match:" + identity, {})
    context = json.dumps([(profiles or {})[i] for i in match.get("records", []) if i in (profiles or {})],
                         ensure_ascii=False, default=str)
    if not original and identity not in READING:
        decision = agents.run_triage(triage, src, hypotheses, max_hypotheses=len(hypotheses),
                                     research_context=context)
        if decision.proposed_new_hypothesis:
            append_hypothesis_signals(lib.path / "signals.jsonl", [HypothesisSignal(
                decision.proposed_new_hypothesis, src.source_id, src.title, src.source_url,
                src.origin, src.abstract[:400], date.today().isoformat())])
        if not decision.relevant or decision.score < 0.65:
            lib.put("screen:" + identity, match.get("signature"))
            lib.put("decision:" + identity, {"score": decision.score, "reason": decision.reason,
                                             "records": match.get("records", [])})
            return "screened"
    if doc and doc.source.version and src.version:
        if int(src.version[1:]) < int(doc.source.version[1:]):
            return "obsolete"
    doc = lib.retrieve(src, force=bool(doc and (doc.warnings or
                       (src.updated and src.updated > doc.source.updated and not src.version))))
    if doc.source.authors in ([], ["Unknown"]) and src.authors and src.authors != ["Unknown"]:
        doc.source.authors = src.authors
        doc.source.year = src.year
    if doc.warnings:
        log.append(f"[{identity}]({src.source_url}) incomplete. " + " ".join(doc.warnings))
        return "partial"
    previous = lib.get("processed:" + identity)
    if previous == doc.sha and (mode != "exhaustive" or lib.get("complete:" + identity) == doc.sha):
        return "unchanged"
    existing_id = lib.get("identity:" + identity)
    ev_id = original["id"] if original else existing_id
    if not ev_id or (not original and ev_id in evidence):
        ev_id = max(next_evidence_id(EVIDENCE_DIR, PROPOSALS_DIR),
                    next_evidence_id(EVIDENCE_DIR, lib.path / "review"))
    if original:
        pub_info = {"publication_status": original.get("publication_status", "unknown")}
        if original.get("publication"):
            pub_info["publication"] = dict(original["publication"])
    else:
        pub_info = resolve_intake_publication(doc.source, lib=lib, log=log)
        if pub_info.get("ambiguous"):
            log.append(
                f"{ev_id} · Ambiguous publication match · {pub_info['note']} · [Publication review](publications.md)"
            )
    before = sum(getattr(c, "requests", 0) for c in models)
    fm, body, leads, audit = extract(doc, generator, auditor, ev_id, hypotheses, STYLE_GUIDE_FILE,
                                    selector=triage if mode == "selective" else None, research=context,
                                    publication_info=pub_info)
    requests = sum(getattr(c, "requests", 0) for c in models) - before
    coverage = fm["coverage"]
    lib.put(f"extraction:{identity}:{doc.sha}:{mode}", {
        "calls": requests, "checked": coverage["checked"], "agreement": audit.agreement,
        "findings": [l["finding_id"] for l in fm["links"]]})
    log.append(f"{ev_id} · {mode} · {len(coverage['checked'])}/{coverage['sections']} sections · "
               f"{requests} model requests including cache hits · {audit.agreement}")
    guard = run_evidence_guardrail(fm, doc.source.full_text, hypotheses, EVIDENCE_DIR / (ev_id + ".md"),
                                   allow_staging_tier0=True, new_record=(original is None))
    for flag in guard.locked_conflicts:
        log.append(f"[{ev_id}]({src.source_url}) affects locked {flag.target_hypothesis_id}. {flag.implication}")
    if not guard.passed or audit.agreement == "disagreed" or fm.get("trust_tier") != 1:
        directory = lib.path / "held"
        directory.mkdir(exist_ok=True)
        path = directory / (digest(identity)[:16] + "-" + doc.sha[:12] + "-" + mode + ".json")
        path.write_text(json.dumps({"draft": fm, "body": body, "errors": guard.errors},
                                   default=str, indent=2, ensure_ascii=False))
        log.append(f"[{ev_id}]({src.source_url}) [held](held/{path.name}). " +
                   " ".join(guard.errors + audit.citation_issues))
        return "held"
    if original:
        for name in ("author_contributor_ids", "verified_by"):
            if name in original:
                fm[name] = original[name]
        old = {l["target"] for l in original["links"]}
        new = {l["target"] for l in fm["links"]}
        log.append(f"{ev_id} · Compare {len(original['links'])} previous findings with {len(fm['links'])} drafts. "
                   f"Added targets {sorted(new-old)}, removed {sorted(old-new)}.")
    stage(lib, ev_id, fm, body, original)
    for lead in leads:
        for aid in re.findall(r"\b\d{4}\.\d{4,5}\b", lead["citation_hint"]):
            if aid in doc.source.full_text:
                enqueue(lib, stub(aid, "reference"), 3)
    lib.put("identity:" + identity, ev_id)
    lib.put("processed:" + identity, doc.sha)
    if not fm["coverage"]["skipped"]:
        lib.put("complete:" + identity, doc.sha)
    log.append(f"[{ev_id}]({src.source_url}) {'revised' if original else 'new'} · {len(fm['links'])} findings.")
    return "staged"


def refresh(record, hypotheses, evidence, generator, auditor, experiments=None):
    proposal = editorial.assessments(record, hypotheses, evidence, generator, auditor, experiments=experiments)
    report = AssessmentRefreshReport("library", [record["id"]], [proposal])
    run_assessment_refresh_guardrail(report, existing_hypotheses=hypotheses, existing_evidence=evidence,
        hypotheses_dir=HYPOTHESES_DIR, questions_dir=QUESTIONS_DIR, generator_model=generator.model_name,
        auditor_model=auditor.model_name, run_date=date.today().isoformat())
    return proposal


def audited_source_coverage(lib, record, doc):
    """Tie an evidence re-audit to the exact archived bytes, including legacy records."""
    identity = key(from_record(record))
    if not doc or doc.method == "abstract" or not doc.sections or not doc.source.full_text.strip():
        raise ValueError("No archived article text. Backfill the source before review.")
    if doc.sha != lib.get("current:" + identity) or identity != key(doc.source):
        raise ValueError("Archived source no longer matches this record.")
    archived = lib.db.execute("SELECT raw FROM documents WHERE source=? AND sha=?",
                              (identity, doc.sha)).fetchone()
    if not archived or digest(archived[0]) != doc.sha:
        raise ValueError("Cannot verify the archived source checksum.")
    previous = record.get("coverage")
    if previous:
        if previous.get("sha256") != doc.sha:
            raise ValueError("Source version changed. Re-extract the paper before reviewing it.")
        return previous
    return dict(status=doc.status, sha256=doc.sha, source=doc.url,
                version=doc.source.version or "unversioned", retrieved=doc.fetched,
                method=doc.method, sections=len(doc.sections), checked=[], skipped=[],
                visual_review=doc.visual, warnings=list(doc.warnings))


def audit_records(
    lib,
    *,
    hypotheses,
    questions,
    experiments,
    evidence,
    ids=None,
    cluster=None,
    missing_only=True,
    dry_run=False,
    models=None,
    log=None,
    hypotheses_dir=HYPOTHESES_DIR,
    questions_dir=QUESTIONS_DIR,
    evidence_dir=EVIDENCE_DIR,
):
    """List records lacking a current audit and, when not dry-run, submit current text through staged review."""
    all_records = {**evidence, **hypotheses, **questions, **experiments}
    selected_ids = set(ids) if ids else None
    targets = []
    today = date.today().isoformat()

    for rid, record in sorted(all_records.items()):
        if selected_ids is not None and rid not in selected_ids:
            continue
        if cluster is not None:
            if rid.startswith("E-"):
                linked_clusters = {
                    hypotheses.get(str(l.get("target", "")), {}).get("cluster")
                    for l in (record.get("links") or [])
                    if isinstance(l, dict)
                }
                if cluster not in linked_clusters:
                    continue
            elif record.get("cluster") != cluster:
                continue
        reason = audit_staleness_reason(record, record["_body"], evidence)
        if missing_only and reason is None:
            continue
        locked = bool(
            record.get("human_locked")
            or record.get("trust_tier", 0) >= 2
            or any(
                isinstance(l, dict) and (l.get("human_locked") or l.get("edge_tier", 0) >= 2)
                for l in (record.get("links") or [])
            )
        )
        if locked:
            if selected_ids is not None and log is not None:
                log.append(f"{rid} · Locked (advisory only) · {reason or 'current'}")
            continue

        label = reason or "audit requested"
        targets.append((rid, label))
        if dry_run or models is None:
            if log is not None:
                log.append(f"{rid} · {label} · dry-run")
            continue

        _, generator, auditor = models
        clean_fm = {k: v for k, v in record.items() if not k.startswith("_")}
        body = record["_body"]
        existing_audit = clean_fm.get("ai_audit") if isinstance(clean_fm.get("ai_audit"), dict) else {}
        existing_gen = existing_audit.get("generator")

        if rid.startswith(("H-", "Q-")):
            try:
                prop = editorial.audit_current_assessment(
                    record, hypotheses, evidence, generator, auditor, STYLE_GUIDE_FILE, experiments=experiments
                )
            except Deferred as exc:
                if log is not None:
                    log.append(str(exc))
                break
            report = AssessmentRefreshReport("audit", [rid], [prop])
            run_assessment_refresh_guardrail(
                report,
                existing_hypotheses=hypotheses,
                existing_evidence=evidence,
                hypotheses_dir=hypotheses_dir,
                questions_dir=questions_dir,
                generator_model=existing_gen or "Original generator unrecorded",
                auditor_model=auditor.model_name,
                run_date=today,
            )
            if prop.verdict == "keep" and not prop.guardrail_errors and prop.agreement in SUCCESSFUL_AUDIT_AGREEMENTS:
                stage(lib, rid, prop.updated_frontmatter, prop.updated_body, record)
                outcome = "passed (text preserved)" if prop.updated_body == body else "revised (proposed corrections staged)"
                if log is not None:
                    log.append(f"{rid} · Audit {outcome} · {prop.agreement} · staged in review/{rid}.md")
            else:
                folder = lib.path / "held"
                folder.mkdir(exist_ok=True)
                held_data = dump_markdown_frontmatter(prop.updated_frontmatter, prop.updated_body)
                held_path = folder / (rid + "-audit-" + digest(held_data)[:12] + ".md")
                held_path.write_text(held_data, encoding="utf-8")
                detail = "; ".join(prop.guardrail_errors) or prop.auditor_notes or prop.verdict
                if log is not None:
                    log.append(f"{rid} · Audit held ({held_path.name}) · {detail}")
        elif rid.startswith("X-"):
            x_prop = ProposedExperiment(
                experiment_id=rid,
                frontmatter=dict(clean_fm),
                body=body,
                gap_source="audit",
                rationale="Audit of current experiment text.",
            )
            disc = DiscoveryReport(cluster=clean_fm.get("cluster"), experiments=[x_prop])
            try:
                disc = agents.run_discovery_auditor(
                    auditor, disc, hypotheses, evidence, questions, experiments, STYLE_GUIDE_FILE
                )
                preserved = True
                if x_prop.verdict != "keep":
                    preserved = False
                    _, rev_x = agents.run_discovery_reviser(
                        generator, disc, hypotheses, evidence, questions, experiments, STYLE_GUIDE_FILE
                    )
                    if rev_x:
                        disc = agents.run_discovery_auditor(
                            auditor,
                            DiscoveryReport(clean_fm.get("cluster"), experiments=rev_x),
                            hypotheses,
                            evidence,
                            questions,
                            experiments,
                            STYLE_GUIDE_FILE,
                        )
                        x_prop = disc.experiments[0]
            except Deferred as exc:
                if log is not None:
                    log.append(str(exc))
                break
            updated_fm = dict(clean_fm if preserved else x_prop.frontmatter)
            updated_body = body if preserved else x_prop.body
            updated_fm["last_checked"] = today
            updated_fm["ai_audit"] = {
                "generator": existing_gen or "Original generator unrecorded",
                "auditor": auditor.model_name,
                "agreement": "agreed" if x_prop.verdict == "keep" else "disagreed",
                "last_run": today,
                "content_hash": audit_content_hash(updated_fm, updated_body, evidence),
            }
            if x_prop.auditor_notes:
                updated_fm["ai_audit"]["auditor_notes"] = x_prop.auditor_notes
            errs = validate_experiment_frontmatter(
                updated_fm, set(hypotheses), set(questions), set(evidence), allow_staging_tier0=False
            )
            if x_prop.verdict == "keep" and not errs:
                stage(lib, rid, updated_fm, updated_body, record)
                outcome = "passed (text preserved)" if preserved else "revised (proposed corrections staged)"
                if log is not None:
                    log.append(f"{rid} · Audit {outcome} · staged in review/{rid}.md")
            else:
                folder = lib.path / "held"
                folder.mkdir(exist_ok=True)
                held_data = dump_markdown_frontmatter(updated_fm, updated_body)
                held_path = folder / (rid + "-audit-" + digest(held_data)[:12] + ".md")
                held_path.write_text(held_data, encoding="utf-8")
                detail = "; ".join(errs) or x_prop.auditor_notes or x_prop.verdict
                if log is not None:
                    log.append(f"{rid} · Audit held ({held_path.name}) · {detail}")
        else:
            src = from_record(record)
            doc = lib.load(key(src))
            try:
                clean_fm["coverage"] = audited_source_coverage(lib, clean_fm, doc)
            except ValueError as exc:
                if log is not None:
                    log.append(f"{rid} · Audit held · {exc}")
                continue
            try:
                audit_res = agents.run_adversarial_auditor(auditor, doc.source, clean_fm, body, STYLE_GUIDE_FILE)
            except Deferred as exc:
                if log is not None:
                    log.append(str(exc))
                break
            updated_fm = dict(clean_fm)
            updated_fm["last_checked"] = today
            updated_fm["ai_audit"] = {
                "generator": existing_gen or "Original generator unrecorded",
                "auditor": auditor.model_name,
                "agreement": audit_res.agreement,
                "last_run": today,
                "content_hash": audit_content_hash(updated_fm, body),
            }
            if audit_res.auditor_notes:
                updated_fm["ai_audit"]["auditor_notes"] = audit_res.auditor_notes
            guard = run_evidence_guardrail(
                updated_fm, doc.source.full_text, hypotheses, evidence_dir / f"{rid}.md", allow_staging_tier0=False
            )
            if (audit_res.agreement in SUCCESSFUL_AUDIT_AGREEMENTS and guard.passed
                    and not audit_res.citation_issues and not audit_res.omission_issues
                    and not audit_res.framing_issues):
                stage(lib, rid, updated_fm, body, record)
                if log is not None:
                    log.append(f"{rid} · Audit passed (text preserved) · {audit_res.agreement} · staged in review/{rid}.md")
            else:
                folder = lib.path / "held"
                folder.mkdir(exist_ok=True)
                held_path = folder / (rid + "-audit-" + digest(body)[:12] + ".json")
                held_path.write_text(
                    json.dumps(
                        {
                            "draft": updated_fm,
                            "body": body,
                            "errors": guard.errors
                            + audit_res.citation_issues
                            + audit_res.framing_issues
                            + audit_res.omission_issues,
                            "auditor_notes": audit_res.auditor_notes,
                        },
                        default=str,
                        indent=2,
                        ensure_ascii=False,
                    ),
                    encoding="utf-8",
                )
                detail = "; ".join(guard.errors + audit_res.citation_issues) or audit_res.auditor_notes or audit_res.agreement
                if log is not None:
                    log.append(f"{rid} · Audit held ({held_path.name}) · {detail}")

    return targets


def review(lib, record, questions, hypotheses, evidence, models, log, experiments=None):
    rid = record["id"]
    hits = candidates(lib, record, questions, evidence)
    lib.put("hits:" + rid, hits)
    if not models:
        if hits:
            log.append(f"{rid} · Search lead only · [{hits[0]['title']}]({hits[0]['source']}) · {hits[0]['anchor']}")
        return
    if record.get("human_locked") or record["trust_tier"] >= 2:
        log.append(f"{rid} · Locked. Advisory only. " + " ".join(
            f"[{h['title']}]({h['source']})" for h in hits[:3]))
        return
    _, generator, auditor = models
    searches = [lib.get("success:" + rid + " " + term) and not lib.get("error:" + rid + " " + term)
                for term in short_terms(record, lib)]
    limits = ("Local index and selected arXiv results, incomplete coverage." if all(searches)
              else "Local index. External searches pending or incomplete.")
    content_sig = audit_content_hash(record, record["_body"], evidence)
    fingerprint = digest(json.dumps([record, hits, limits, content_sig], default=str, sort_keys=True))
    if lib.get("reviewed:" + rid) == fingerprint:
        return
    fm = {k:v for k,v in record.items() if not k.startswith("_")}
    body = record["_body"]
    changed = False
    if not rid.startswith("X-"):
        prop = refresh(record, hypotheses, evidence, generator, auditor, experiments=experiments)
        log.append(f"{rid} · {prop.verdict} · {prop.change_summary} {prop.recommended_status_change or ''} "
                   f"{prop.recommended_status_reason} {' '.join(prop.guardrail_errors)}")
        if prop.is_locked or prop.guardrail_errors or prop.verdict not in ("keep", "no_change"):
            lib.put("reviewed:" + rid, fingerprint)
            return
        if prop.verdict == "keep":
            fm, body = prop.updated_frontmatter, prop.updated_body
            changed = True
    if not rid.startswith("H-"):
        result, msg = compare(record, hits, generator, auditor, limits)
        log.append(f"{rid} · {msg}" + (f" [Closest study]({result['source']}) · {result['remaining']}" if result else ""))
        if result:
            fm["prior_work"] = result
            changed = True
        elif fm.get("prior_work"):
            log.append(rid + " · Previous comparison requires human recheck.")
    if changed:
        stage(lib, rid, fm, body, record)
    lib.put("reviewed:" + rid, fingerprint)


def pending_jobs(lib, count):
    return lib.db.execute("""SELECT * FROM jobs WHERE status IN ('pending','retry')
                            ORDER BY rank, rowid LIMIT ?""", (count,)).fetchall()


def propose_records(lib, args, models, hs, qs, xs, evidence, log):
    """Draft explicit research proposals using the same review path and model allowance."""
    triage, generator, auditor = models
    review_dir = lib.path / "review"

    def start(next_id, folder):
        return int(max(next_id(folder, root) for root in (review_dir, PROPOSALS_DIR)).split("-")[1])

    if args.period == "discover-gaps":
        snapshot = digest(json.dumps([hs, qs, xs, evidence, args.cluster], default=str, sort_keys=True))
        if lib.get("gap-snapshot:" + str(args.cluster)) == snapshot:
            log.append("Discovery inputs unchanged.")
            return
        report = agents.run_gap_discovery(generator, hs, evidence, qs, xs,
                    start(next_question_id, QUESTIONS_DIR), start(next_experiment_id, EXPERIMENTS_DIR),
                    cluster=args.cluster)
        report = editorial.audit_discovery(report, hs, evidence, qs, xs, generator, auditor)
        for x in report.experiments:
            if x.verdict != "keep":
                continue
            record = {**x.frontmatter, "_body": x.body}
            if args.queue_only:
                x.verdict = "revise"
                x.auditor_notes += " External comparison pending."
                continue
            expand_queries(lib, record, triage)
            external = external_check(lib, record)
            hits = candidates(lib, record, qs, evidence) + external
            check, msg = compare(record, hits, generator, auditor,
                                 "Local archive and targeted arXiv search. Coverage is incomplete.")
            log.append(f"{record['id']} · {msg}")
            if check:
                x.frontmatter["prior_work"] = check
            if not check or check["kind"] == "direct":
                x.verdict = "revise"
                x.auditor_notes += " Human prior-work review required."
        run_discovery_guardrail(report, hs, qs, evidence, QUESTIONS_DIR, EXPERIMENTS_DIR,
                               generator.model_name, auditor.model_name, date.today().isoformat())
        proposals = report.questions + report.experiments
    else:
        signals = load_hypothesis_signals(PROPOSED_HYPOTHESES_FILE)
        signals.extend(load_hypothesis_signals(lib.path / "signals.jsonl"))
        pending = {s.dedup_key(): s for s in signals if s.status == "pending" and
                   not lib.get("drafted:" + str(s.dedup_key()))}
        if len(pending) < args.min_signals:
            log.append(f"{len(pending)} pending hypothesis signals.")
            return
        report = editorial.propose(list(pending.values()), hs, start(next_hypothesis_id, HYPOTHESES_DIR),
                                   args.cluster, generator, auditor, HYPOTHESES_DIR)
        proposals = report.proposals
    for proposal in proposals:
        rid = proposal.frontmatter["id"]
        if not re.fullmatch(r"[HQX]-\d{3}", rid):
            raise ValueError("Invalid proposal ID")
        log.append(f"{rid} · {proposal.verdict} · {proposal.auditor_notes} " + " ".join(proposal.guardrail_errors))
        if proposal.verdict == "keep" and not proposal.guardrail_errors:
            stage(lib, rid, proposal.frontmatter, proposal.body, None)
            for k in getattr(proposal, "matched_signal_keys", []):
                lib.put("drafted:" + str(k), rid)
        elif proposal.verdict != "drop":
            folder = lib.path / "held"
            folder.mkdir(exist_ok=True)
            data = dump_markdown_frontmatter(proposal.frontmatter, proposal.body)
            (folder / (rid + "-" + digest(data)[:12] + ".md")).write_text(data)
    if args.period == "discover-gaps" and not args.queue_only:
        lib.put("gap-snapshot:" + str(args.cluster), snapshot)


def maintain(lib, args):
    start = time.monotonic()
    config = PipelineConfig(provider_mode=args.provider,
                            auditor_model="claude-cli" if args.provider == "cli" else PipelineConfig.auditor_model)
    errors = audit_content_governance(HYPOTHESES_DIR, EVIDENCE_DIR, CONTRIBUTORS_FILE)
    if errors:
        raise ValueError("\n".join(errors))
    scheduled = args.period in ("daily", "weekly", "monthly")
    weekly = args.period in ("weekly", "monthly")
    month = date.today().isoformat()[:7]
    monthly = args.period == "monthly" or (weekly and lib.get("last_month") != month)
    hs = load_existing_hypotheses(HYPOTHESES_DIR)
    qs = load_existing_questions(QUESTIONS_DIR)
    xs = load_existing_experiments(EXPERIMENTS_DIR)
    scope = {k:v for k,v in {**xs, **qs, **hs}.items() if v["cluster"] in TOPICS}
    evidence = load_existing_evidence(EVIDENCE_DIR)
    published = records()
    if args.papers and not set(args.papers) <= set(published):
        raise ValueError("Unknown or out-of-scope evidence ID")
    log = []
    tracker = UsageTracker()
    meter = Meter(lib, tracker, args.calls, args.euros, args.usd_to_eur)
    models = None
    standalone = args.period == "supervise"
    dry_run = bool(getattr(args, "dry_run", False))
    missing_flag = bool(getattr(args, "missing", False))
    supervision_limit = min(args.calls, args.items if standalone else args.supervise)
    if not args.offline and not dry_run and args.period not in ("supervise", "search-coverage"):
        meter.left -= supervision_limit
        if (args.backfill or args.papers) and scheduled:
            for i, ev in sorted(published.items(), key=priority):
                if args.papers and i not in args.papers:
                    continue
                source = from_record(ev)
                enqueue(lib, source, 0)
                if args.extraction == "exhaustive" and lib.get("complete:" + key(source)) != lib.get("current:" + key(source)):
                    lib.db.execute("UPDATE jobs SET status='pending',priority=0 WHERE source=? AND status IN ('held','staged')",
                                   (key(source),))
        if not args.index_only:
            models = [meter.wrap(client, role, provider == "api") for role, client, provider in
                      zip(("triage","generate","audit"), build_clients(config, tracker), config.resolved_providers())]
        if weekly and models and not args.queue_only:
            expanded = 0
            for rid, record in scope.items():
                if rid.startswith("H-") or expanded >= 3 or meter.left < 4:
                    continue
                try:
                    expanded += expand_queries(lib, record, models[0])
                except (ValueError, LLMProviderError, OSError, Deferred, subprocess.TimeoutExpired) as exc:
                    log.append(f"{rid} · Query expansion deferred · {exc}")
                    break
        if scheduled and not args.queue_only:
            discovery_scope = {**scope, **qs} if weekly else scope
            discover(lib, config, discovery_scope, published, weekly, monthly)
            if monthly:
                lib.put("last_month", month)
        if scheduled:
            profiles = prioritize(lib, scope, args.active_limit)
        if scheduled and not args.index_only:
            rejected = fetcher.load_rejected_keys()
            # Leave room for synthesis during backfills and model-budget-limited runs.
            reserve = min(meter.left // 3, 12) if weekly else 0
            meter.left -= reserve
            jobs = pending_jobs(lib, args.items)
            if args.papers:
                jobs = []
                for i in args.papers[:args.items]:
                    identity = key(from_record(published[i]))
                    job = lib.db.execute("SELECT * FROM jobs WHERE source=?", (identity,)).fetchone()
                    if job["status"] in ("pending", "deferred", "retry", "partial", "held"):
                        jobs.append(job)
                    else:
                        log.append(f"{i} · Already {job['status']}.")
            for row in jobs:
                try:
                    targets = hs if row["priority"] == 0 else {k:v for k,v in hs.items() if k in scope}
                    status = process(lib, row, models, targets, evidence, rejected, log, profiles, args.extraction)
                except Deferred as e:
                    log.append(str(e))
                    break
                except (LLMProviderError, OSError, ValueError, KeyError, TypeError, ET.ParseError, subprocess.TimeoutExpired) as e:
                    log.append(f"{row['source']} · Retry · {str(e)[:280]}")
                    lib.db.execute("UPDATE jobs SET status='retry', attempts=attempts+1,error=?,stamp=? WHERE source=?",
                                   (str(e)[:500], timestamp(), row["source"]))
                    continue
                lib.db.execute("UPDATE jobs SET status=?,error='' WHERE source=?", (status, row["source"]))
            meter.left += reserve
    supervision_runs = 0
    if supervision_limit and not args.offline and not args.index_only and not dry_run:
        supervision_runs = supervise(lib, published, scope, qs, log, supervision_limit, args.papers,
                               backfill=args.backfill, reviewer=args.reviewer)
        meter.left += supervision_limit - supervision_runs
    elif args.period == "supervise":
        supervise(lib, published, scope, qs, log, args.items, args.papers, dry_run=True,
                  backfill=args.backfill, reviewer=args.reviewer)
    if args.period in ("discover-gaps", "propose-hypotheses"):
        if models:
            try:
                propose_records(lib, args, models, hs, qs, xs, overlay(lib, evidence, log), log)
            except (Deferred, LLMProviderError, OSError, ValueError, ET.ParseError, subprocess.TimeoutExpired) as exc:
                log.append(f"Proposal deferred · {exc}")
        else:
            log.append("Proposals require models. No drafts generated.")
    if args.period == "audit":
        missing_only = missing_flag or not args.ids
        audit_records(
            lib,
            hypotheses=hs,
            questions=qs,
            experiments=xs,
            evidence=evidence,
            ids=args.ids,
            cluster=args.cluster,
            missing_only=missing_only,
            dry_run=(dry_run or args.offline),
            models=models,
            log=log,
        )
    if args.period == "search-coverage":
        search_coverage.sync_question_search_coverage(
            lib, QUESTIONS_DIR, stage=stage, ids=args.ids, dry_run=(dry_run or args.offline), log=log
        )
        search_coverage.digest(lib, {**qs, **xs}, log, dry_run=(dry_run or args.offline))
    if weekly or args.period == "refresh":
        effective = overlay(lib, evidence, log)
        for rid, record in scope.items():
            if args.ids and rid not in args.ids or args.cluster and record["cluster"] != args.cluster:
                continue
            try:
                review(lib, record, qs, hs, effective, models, log, experiments=xs)
            except Deferred as e:
                log.append(str(e))
                break
            except (LLMProviderError, ValueError, TypeError, KeyError, OSError, subprocess.TimeoutExpired) as exc:
                log.append(f"{rid} · Review failed · {exc}")
    if weekly:
        recheck_publications(lib, evidence, log, offline=(args.offline or dry_run or args.queue_only))
        search_coverage.digest(lib, {**qs, **xs}, log, dry_run=(dry_run or args.offline))
        search_coverage.sync_question_search_coverage(
            lib, QUESTIONS_DIR, stage=stage, dry_run=(args.offline or dry_run), log=log
        )
    if monthly:
        from .benchmark import evaluate, summarize, numerical_failures
        log.extend(summarize(evaluate(lib)))
        log.append(f"Numerical misquotes accepted · {len(numerical_failures())}")
        from .verify_library import verify
        checks = verify(lib)
        log.append(f"Retrieval checks · {sum(checks.values())} / {len(checks)} passed.")
        log.extend("Check retrieval · " + label for label, passed in checks.items() if not passed)
        known = {key(from_record(e)) for e in published.values()}
        for ref, target in ANCHORS.items():
            src = stub(ref, "reading_list")
            if key(src) not in known:
                log.append(f"{target} · Reading list gap · [{ref}]({src.source_url})")
    for row in lib.db.execute("SELECT source,metadata FROM documents WHERE json_array_length(metadata,'$.warnings') > 0"):
        data = json.loads(row["metadata"])
        if data["warnings"] and lib.get("current:" + row["source"]) == data["sha"]:
            log.append(f"{row['source']} · " + " ".join(data["warnings"]))
    for row in lib.db.execute("SELECT name,value FROM state WHERE name LIKE 'error:%' AND value!='null'"):
        log.append("Unresolved source failure · " + row["name"][6:] + " · " + json.loads(row["value"]))
    for row in lib.db.execute("SELECT source, error FROM jobs WHERE error!=''"):
        log.append(f"Retry pending · {row['source']} · {row['error'][:280]}")
    week = "minutes:" + date.today().strftime("%G-W%V")
    minutes = lib.get(week, 0)
    if args.review_minutes:
        minutes += args.review_minutes
        lib.put(week, minutes)
    counts = dict(lib.db.execute("SELECT status,count(*) FROM jobs GROUP BY status"))
    stamp = timestamp().replace(":", "-")
    report = lib.path / f"{args.period}-{stamp}.md"
    report.write_text(f"# Research maintenance · {stamp}\n\n"
        f"Queue · {counts}\n\nModel calls · {tracker.calls} · {args.reviewer.title()} sessions attempted · {supervision_runs} · estimated API spend this month "
        f"€{meter.spent:.3f} / €{args.euros:.2f} · elapsed {time.monotonic()-start:.1f}s\n\n"
        f"Recorded review time · {minutes} / 75 minutes this week. Status recommendations require human approval.\n\n"
        + "\n".join("- " + item for item in log) + "\n")
    print(report, counts)
    if standalone or args.supervise:
        for entry in log:
            if any(text in entry for text in ("Astra review", "Opus review", "Codex review", "Claude review",
                                              "Would send", "Manual review required", "No archived paper")):
                print(entry)
    if args.period in ("audit", "search-coverage"):
        for entry in log:
            print(entry)
    if args.period == "supervise" and any(f"{args.reviewer.title()} review failed" in line for line in log):
        raise SystemExit(1)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "period",
        choices=[
            "daily",
            "weekly",
            "monthly",
            "discover-gaps",
            "propose-hypotheses",
            "refresh",
            "supervise",
            "audit",
            "search-coverage",
        ],
    )
    parser.add_argument("--ids", nargs="+", help="Limit review to specified record IDs")
    parser.add_argument("--missing", action="store_true", help="Select records lacking a current hash-verified audit")
    parser.add_argument("--dry-run", action="store_true", help="List planned actions without calling models or editing files")
    parser.add_argument("--cluster", choices=sorted(TOPICS))
    parser.add_argument("--min-signals", type=int, default=1)
    parser.add_argument("--provider", choices=["cli","api","hybrid"], default="cli")
    parser.add_argument("--offline", action="store_true", help="Local search report only. No network or models.")
    parser.add_argument("--queue-only", action="store_true", help="Process existing queue without fresh searches.")
    parser.add_argument("--index-only", action="store_true", help="Discover metadata without model calls.")
    parser.add_argument("--backfill", action="store_true", help="Queue published sources for section extraction.")
    parser.add_argument("--review-minutes", type=int, default=0, help="Add actual editorial time to this week")
    parser.add_argument("--papers", nargs="+", help="Limit intake to these published evidence IDs")
    parser.add_argument("--active-limit", type=int, default=48)
    parser.add_argument("--extraction", choices=["selective","exhaustive"], default="selective")
    parser.add_argument("--supervise", type=int, metavar="N",
                        help="Reserve up to N supervision sessions after intake.")
    parser.add_argument("--reviewer", choices=list(REVIEWERS), default="codex",
                        help="Supervision model: codex (gpt-6-astra) or claude (claude-opus-5-5)")
    parser.add_argument("--items", type=int, help="Candidate limit (8 for intake, 1 for supervise)")
    parser.add_argument("--calls", type=int, default=48)
    parser.add_argument("--euros", type=float, default=20)
    parser.add_argument("--usd-to-eur", type=float, default=1.0, help="Planning conversion for API usage estimates")
    args = parser.parse_args(argv)
    if args.supervise is None:
        raw = os.getenv("HA_WEEKLY_SUPERVISE", "0") if args.period == "weekly" else "0"
        if not raw.isdecimal():
            parser.error("HA_WEEKLY_SUPERVISE must be a nonnegative integer")
        args.supervise = int(raw)
    if args.items is None:
        args.items = 1 if args.period == "supervise" else 8
    if args.supervise < 0 or (args.supervise and args.period not in ("daily", "weekly", "monthly")):
        parser.error("--supervise N requires a scheduled period and a nonnegative limit")
    if args.papers and args.period not in ("daily", "weekly", "monthly", "supervise"):
        parser.error("--papers applies to intake and supervision")
    if args.min_signals < 1 or args.review_minutes < 0 or args.active_limit < 1 or args.items < 0 or args.calls < 0 or args.euros < 0 or args.usd_to_eur <= 0:
        parser.error("Use nonnegative budgets and a positive currency conversion")
    lib = Library()
    with (lib.path / "maintenance.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        maintain(lib, args)


if __name__ == "__main__":
    main()
