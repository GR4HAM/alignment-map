"""Summarize logged targeted searches for question and experiment review."""
from datetime import date
from pathlib import Path

from .config import QUESTIONS_DIR
from .discovery import short_terms
from .guardrail import HumanLockViolation, assert_no_locked_file_edit
from .library import digest as checksum
from .models import dump_markdown_frontmatter, parse_markdown_frontmatter

MAX_AGE_DAYS = 90


def search_checks(lib, record):
    checks = []
    for term in short_terms(record, lib):
        label = f"{record['id']} {term}"
        for provider, prefix in (("arXiv", ""), ("OpenAlex", "OpenAlex ")):
            state_key = prefix + label
            stamp = lib.get("success:" + state_key)
            checked = date.fromisoformat(stamp[:10]) if stamp else None
            failed = lib.get("error:" + state_key) is not None
            checks.append((provider, checked, failed))
    return checks


def summarize_checks(checks):
    successful = [checked for _, checked, _ in checks if checked]
    if not successful:
        return None
    sources = list(dict.fromkeys(provider for provider, checked, _ in checks if checked))
    pending = sum(not checked and not failed for _, checked, failed in checks)
    failed = sum(failed for _, _, failed in checks)
    notes = []
    if pending:
        notes.append(f"No attempt is logged for {pending} of the {len(checks)} planned provider queries.")
    if failed:
        notes.append(f"The latest attempt failed for {failed} of the {len(checks)} provider queries.")
    notes.append("This date marks the latest successful targeted search. These searches sample indexed "
                 "results. Coverage of other indexes and full-text review are outside this search log.")
    return {"checked": max(successful).isoformat(), "sources": sources, "limits": " ".join(notes)}


def summary(lib, record):
    """Return a search log summary only when a current query has a successful check."""
    return summarize_checks(search_checks(lib, record))


def digest(lib, records, log, *, today=None, dry_run=False):
    """Flag coverage gaps and reserve one reminder per calendar quarter."""
    today = today or date.today()
    for rid, record in sorted(records.items()):
        if not rid.startswith(("Q-", "X-")):
            continue
        checks = search_checks(lib, record)
        if not summarize_checks(checks):
            log.append(f"{rid} · No successful targeted literature search recorded.")
            continue
        incomplete = sum(not checked or failed for _, checked, failed in checks)
        overdue = sum(bool(checked and (today - checked).days > MAX_AGE_DAYS)
                      for _, checked, _ in checks)
        if incomplete:
            log.append(f"{rid} · Incomplete literature search coverage for {incomplete} of "
                       f"{len(checks)} planned provider queries.")
        if overdue:
            log.append(f"{rid} · Literature search overdue for {overdue} of {len(checks)} planned "
                       f"provider queries. Last success was over {MAX_AGE_DAYS} days ago for each.")
    quarter = f"{today.year}-Q{(today.month - 1) // 3 + 1}"
    if lib.get("search-coverage-benchmark-reminder") != quarter:
        log.append("Quarterly search benchmark · Check retrieval against an independently selected "
                   "set of studies and decisive passages. Include studies outside the evidence graph.")
        if not dry_run:
            lib.put("search-coverage-benchmark-reminder", quarter)


def _with_search_coverage(fm, cov):
    updated = {}
    inserted = False
    for field_name, value in fm.items():
        if field_name == "search_coverage":
            updated["search_coverage"] = cov
            inserted = True
        else:
            updated[field_name] = value
            if not inserted and "search_coverage" not in fm and (
                field_name == "prior_work" or (field_name == "summary" and "prior_work" not in fm)
            ):
                updated["search_coverage"] = cov
                inserted = True
    if not inserted:
        updated["search_coverage"] = cov
    return updated


def sync_question_search_coverage(
    lib,
    questions_dir: Path = QUESTIONS_DIR,
    *,
    stage,
    ids=None,
    dry_run: bool = False,
    log=None,
) -> list[str]:
    """Propose coverage updates through the existing maintenance review drafts."""
    selected = set(ids) if ids else None
    updated_ids: list[str] = []
    for path in sorted(questions_dir.glob("Q-*.md")):
        source = path.read_bytes()
        source_text = source.decode("utf-8").replace("\r\n", "\n")
        original_fm, original_body = parse_markdown_frontmatter(source_text)
        qid = original_fm["id"]
        if selected is not None and qid not in selected:
            continue
        try:
            assert_no_locked_file_edit(path)
        except HumanLockViolation:
            if selected is not None and log is not None:
                log.append(f"{qid} · Skipped search_coverage (human-locked source).")
            continue

        base = checksum(source)
        draft = lib.path / "review" / (qid + ".md")
        fm, body, text = original_fm, original_body, source_text
        if draft.exists():
            contents = draft.read_bytes()
            stamp = lib.get("draft:" + qid, {})
            if stamp.get("draft") != checksum(contents) or base not in (stamp.get("base"), stamp.get("draft")):
                if log is not None:
                    log.append(f"{qid} · Skipped search_coverage (draft out of date or manually changed).")
                continue
            try:
                assert_no_locked_file_edit(draft)
            except HumanLockViolation:
                if log is not None:
                    log.append(f"{qid} · Skipped search_coverage (human-locked draft).")
                continue
            text = contents.decode("utf-8").replace("\r\n", "\n")
            fm, body = parse_markdown_frontmatter(text)

        cov = summary(lib, fm)
        if cov is None or fm.get("search_coverage") == cov:
            continue
        if not dry_run:
            if source != path.read_bytes():
                if log is not None:
                    log.append(f"{qid} · Skipped search_coverage (source changed during staging).")
                continue
            new_fm = _with_search_coverage(fm, cov)
            header = dump_markdown_frontmatter(new_fm, "").partition("\n---\n")[0]
            new_text = header + "\n---\n" + text.partition("\n---\n")[2]
            original = {**original_fm, "_path": path, "_body": original_body}
            try:
                stage(lib, qid, new_fm, body, original, text=new_text)
            except (ValueError, HumanLockViolation) as exc:
                if log is not None:
                    log.append(f"{qid} · Skipped search_coverage · {exc}")
                continue
        updated_ids.append(qid)
        if log is not None:
            verb = "Would stage" if dry_run else "Staged"
            log.append(f"{qid} · {verb} search_coverage ({cov['checked']}, {', '.join(cov['sources'])}).")
    return updated_ids
