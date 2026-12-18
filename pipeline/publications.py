"""Find possible versions of record and report them for editorial review."""
from __future__ import annotations

import argparse
import fcntl
import json
import re
import tempfile
import time
import unicodedata
import urllib.error
import urllib.parse
import xml.etree.ElementTree as ET
from dataclasses import replace
from datetime import date
from pathlib import Path

from . import fetcher
from .backfill import from_record
from .config import EVIDENCE_DIR
from .discovery import openalex
from .library import LIBRARY, Library, digest, key
from .models import load_existing_evidence

ARXIV_NS = {"atom": fetcher.ATOM_NS["atom"], "arxiv": "http://arxiv.org/schemas/atom"}
PAPER_STATE = "publication-check:"
INTAKE_STATE = "publication-intake:"
PROCEEDINGS_HOSTS = {"aclanthology.org", "proceedings.mlr.press", "papers.nips.cc",
                     "proceedings.neurips.cc", "proceedings.iclr.cc"}
NON_ARTICLE_TYPES = {"preprint", "dataset", "dissertation", "editorial", "erratum",
                     "paratext", "peer-review", "retraction", "review", "supplementary-material"}
BLOG_HOSTS = {
    "alignmentforum.org",
    "www.alignmentforum.org",
    "lesswrong.com",
    "www.lesswrong.com",
    "transformer-circuits.pub",
    "alignment.anthropic.com",
    "www.anthropic.com",
    "anthropic.com",
    "www.goodfire.com",
    "goodfire.com",
    "openai.com",
    "www.openai.com",
    "deepmind.google",
    "redwoodresearch.org",
    "www.redwoodresearch.org",
    "apolloresearch.ai",
    "www.apolloresearch.ai",
    "metr.org",
    "www.metr.org",
    "blog.eleuther.ai",
    "distill.pub",
}
UNPUBLISHED_HOSTS = {"docs.google.com", "gist.github.com"}


def normalize(text):
    return "".join(c for c in unicodedata.normalize("NFKD", text.casefold()) if c.isalnum())


def doi_from(value):
    value = urllib.parse.unquote((value or "").strip())
    value = re.sub(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", "", value, flags=re.I)
    if re.fullmatch(r"10\.\d{4,9}/[^\s]+", value) and not value.lower().startswith("10.48550/arxiv."):
        return value.lower()
    return None


def source_url(value):
    parsed = urllib.parse.urlsplit(value or "")
    host = parsed.hostname or ""
    if parsed.scheme not in {"https", "http"} or not host:
        return None
    if host == "arxiv.org" or host.endswith(".arxiv.org") or fetcher.extract_arxiv_id(value):
        return None
    if host in {"doi.org", "dx.doi.org"} and not doi_from(value):
        return None
    return parsed._replace(fragment="", scheme="https").geturl().rstrip("/")


def read_arxiv(ids):
    if not ids:
        return {}
    params = urllib.parse.urlencode({"id_list": ",".join(ids), "max_results": len(ids)})
    text = fetcher._http_get("https://export.arxiv.org/api/query?" + params)
    output = {}
    for entry in ET.fromstring(text).findall("atom:entry", ARXIV_NS):
        url = entry.findtext("atom:id", "", ARXIV_NS)
        aid = fetcher.extract_arxiv_id(url)
        if aid not in ids:
            continue
        version = re.search(r"v\d+$", url)
        output[aid] = dict(doi=doi_from(entry.findtext("arxiv:doi", namespaces=ARXIV_NS)),
                           journal_ref=entry.findtext("arxiv:journal_ref", "", ARXIV_NS),
                           version=version.group() if version else "",
                           title=" ".join(entry.findtext("atom:title", "", ARXIV_NS).split()))
    return output


def venue_candidates(work, source, arxiv):
    if work.get("is_retracted") or work.get("type") in NON_ARTICLE_TYPES:
        return
    work_doi = doi_from(work.get("doi"))
    input_doi = doi_from(source.source_url)
    explicit_dois = {arxiv.get("doi"), input_doi} - {None}
    titles = {normalize(source.title), normalize(arxiv.get("title", ""))} - {""}
    title_match = normalize(work.get("display_name") or work.get("title") or "") in titles
    wanted = [normalize(name) for name in source.authors if normalize(name) not in {"", "unknown", "etal"}]
    found = {normalize((author.get("author") or {}).get("display_name") or "")
             for author in work.get("authorships") or []} - {""}
    authors_match = bool(wanted and wanted[0] in found and (len(wanted) == 1 or len(set(wanted) & found) >= 2))
    linked = bool(source.arxiv_id and fetcher._extract_arxiv_id_from_openalex_work(work) == source.arxiv_id)
    locations = [work.get("primary_location") or {}, *(work.get("locations") or [])]
    for location in locations:
        venue = location.get("source") or {}
        landing = source_url(location.get("landing_page_url"))
        venue_name = venue.get("display_name")
        year = work.get("publication_year")
        if not venue_name or type(year) is not int or not 1950 <= year <= 2100:
            continue
        if venue.get("type") == "repository":
            continue
        proceedings = bool(landing and urllib.parse.urlsplit(landing).hostname in PROCEEDINGS_HOSTS)
        if not proceedings and venue.get("type") not in {"journal", "conference"}:
            continue
        if location.get("version") in {"submittedVersion", "acceptedVersion"} and not proceedings:
            continue
        official = landing or ("https://doi.org/" + work_doi if work_doi else None)
        if not official:
            continue
        direct = bool(landing and landing == source_url(source.source_url))
        if work_doi in explicit_dois:
            reason = "DOI matches the source or arXiv metadata"
        elif direct:
            reason = "Source URL matches the venue record"
        elif linked and title_match and authors_match:
            reason = "arXiv ID, title and authors match"
        elif title_match and authors_match:
            reason = "Title and authors match"
        elif title_match or linked:
            reason = "Partial identifier or title match"
        else:
            continue
        yield dict(venue=venue_name, year=year, url=official, doi=work_doi,
                   reason=reason, strong=reason != "Partial identifier or title match")


def search(source, arxiv):
    works = []
    dois = {arxiv.get("doi"), doi_from(source.source_url)} - {None}
    for doi in sorted(dois):
        try:
            works.append(openalex("/https://doi.org/" + urllib.parse.quote(doi, safe="/")))
        except urllib.error.HTTPError as error:
            if error.code != 404:
                raise
    for title in dict.fromkeys(filter(None, (source.title, arxiv.get("title")))):
        works.extend(openalex("", search=title, per_page=10)["results"])
    matches = {}
    for work in works:
        for match in venue_candidates(work, source, arxiv):
            identity = match["doi"] or match["url"]
            if identity not in matches or match["strong"] and not matches[identity]["strong"]:
                matches[identity] = match
    return list(matches.values())


def record_state(record):
    links = record.get("links", [])
    return dict(status=record.get("publication_status"), publication=record.get("publication"),
                recorded_version=record.get("coverage", {}).get("version", ""),
                locked=record.get("human_locked") or record.get("trust_tier") in {2, 3} or
                any(link.get("human_locked") or link.get("edge_tier") in {2, 3} for link in links),
                targets=sorted({link["target"] for link in links}))


def check(source, state, arxiv, errors, today):
    row = dict(state, title=source.title, source=source.source_url, checked=today.isoformat(),
               latest_version=arxiv.get("version"), journal_ref=arxiv.get("journal_ref"), candidates=[],
               errors=list(errors))
    if state.get("status") in {"blog_post", "unpublished"}:
        row["result"] = "Not in publication search"
    elif state.get("status") == "peer_reviewed" and state.get("publication"):
        row["result"] = "Curated publication"
    else:
        try:
            row["candidates"] = search(source, arxiv)
        except (OSError, ValueError, KeyError) as error:
            row["errors"].append(f"OpenAlex lookup failed ({error_label(error)})")
        candidates = row["candidates"]
        if row["errors"]:
            row["result"] = "Incomplete check"
        elif len(candidates) == 1 and candidates[0]["strong"]:
            row["result"] = "Publication match for review"
        elif candidates or row["journal_ref"] or arxiv.get("doi"):
            row["result"] = "Ambiguous publication lead"
        else:
            row["result"] = "No publication match found"
    return row


def error_label(error):
    # Avoid exposing a configured API key in error output.
    return f"HTTP {error.code}" if isinstance(error, urllib.error.HTTPError) else type(error).__name__


def arxiv_batch(ids):
    try:
        return read_arxiv(ids), []
    except (OSError, ValueError, ET.ParseError) as error:
        return {}, [f"arXiv lookup failed ({error_label(error)})"]


def signature(source, state):
    return digest(json.dumps([source.source_url, source.arxiv_id, source.title, source.authors,
                              source.year, state], sort_keys=True, default=str))


def write_report(lib, records):
    lines = ["# Publication review", "",
             "Check each proposed venue against the publisher or proceedings before editing evidence.",
             "Compare the published methods and results with the assessed source version.", ""]
    prefixes = (PAPER_STATE, INTAKE_STATE)
    for result in lib.db.execute(
        "SELECT name, value FROM state WHERE name LIKE ? OR name LIKE ? ORDER BY name",
        tuple(prefix + "%" for prefix in prefixes),
    ):
        name, row = result["name"], json.loads(result["value"])
        label = name.split(":", 1)[1]
        if name.startswith(PAPER_STATE) and label not in records:
            continue
        if name.startswith(INTAKE_STATE) and label in records.values():
            continue
        lines += [f"## {label} · {row['title']}", "",
                  f"- {row['result']} · {row['checked']} · [assessed source]({row['source']})"]
        if row.get("status"):
            lines.append(f"- Current publication status is `{row['status']}`.")
        if row.get("publication"):
            publication = row["publication"]
            lines.append(f"- Curated publication at [{publication['venue']}]({publication['url']})"
                         f" · {publication['year']} · verified {publication['checked']}.")
        if row.get("locked"):
            lines.append("- Human-locked evidence. Route any proposed edit to its reviewer.")
        if row.get("targets"):
            lines.append("- Review implications for " + ", ".join(row["targets"]) + ".")
        if row.get("latest_version") or row.get("recorded_version"):
            lines.append(f"- Assessed version {row.get('recorded_version') or 'unknown'}. "
                         f"Latest arXiv version {row.get('latest_version') or 'unknown'}.")
            latest = row.get("latest_version")
            recorded = row.get("recorded_version")
            if latest and recorded and latest != recorded:
                lines.append("- Compare the revisions and review any affected findings before changing coverage.")
        if row.get("journal_ref"):
            lines.append(f"- arXiv journal reference: {row['journal_ref']}")
        for publication in row["candidates"]:
            doi = f" · DOI `{publication['doi']}`" if publication["doi"] else ""
            lines.append(f"- [{publication['venue']}]({publication['url']}) · {publication['year']}{doi}"
                         f" · {publication['reason']}.")
        lines.extend("- " + error for error in row["errors"])
        lines.append("")
    path = lib.path / "publications.md"
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=lib.path, delete=False) as report:
        report.write("\n".join(lines))
    Path(report.name).replace(path)
    return path


def recheck_publications(lib, evidence, log, *, offline=False, force=False, today=None):
    """Scan all records on demand, or recheck recent papers monthly and older papers quarterly."""
    today = today or date.today()
    entries = []
    records = {}
    for label, record in sorted(evidence.items()):
        source = from_record(record)
        source.arxiv_id = source.arxiv_id or fetcher.extract_arxiv_id(source.source_url)
        records[label] = key(source)
        state = record_state(record)
        fingerprint = signature(source, state)
        cache_key = PAPER_STATE + label
        previous = lib.get(cache_key, {})
        interval = 30 if (source.year >= today.year - 1 or state.get("status") == "unknown") else 90
        if previous.get("signature") == fingerprint and not force:
            age = (today - date.fromisoformat(previous["checked"])).days
            if age < (7 if previous["errors"] else interval):
                continue
        entries.append((cache_key, source, state, fingerprint))
    if not offline:
        ids = sorted({source.arxiv_id for _, source, state, _ in entries if source.arxiv_id
                      and state["status"] not in {"blog_post", "unpublished"}
                      and not (state["status"] == "peer_reviewed" and state["publication"])})
        arxiv, errors = {}, {}
        for start in range(0, len(ids), 35):
            if start:
                time.sleep(3)
            batch = ids[start:start + 35]
            metadata, failures = arxiv_batch(batch)
            arxiv.update(metadata)
            for aid in batch:
                if aid not in metadata:
                    errors[aid] = failures or ["arXiv entry unavailable"]
        for cache_key, source, state, fingerprint in entries:
            row = check(source, state, arxiv.get(source.arxiv_id, {}),
                        errors.get(source.arxiv_id, []), today)
            lib.put(cache_key, dict(row, signature=fingerprint))
    if entries or force:
        path = write_report(lib, records)
        count = "Cached results" if offline else f"Checked {len(entries)} evidence records"
        log.append(f"{count} · [Publication review]({path.name})")


def classify_non_venue_status(source):
    """Classify a source when publication lookup completed with no confirmed peer-reviewed venue."""
    if source.arxiv_id or fetcher.extract_arxiv_id(source.source_url):
        return "preprint"
    parsed = urllib.parse.urlsplit(source.source_url or "")
    host = (parsed.hostname or "").lower()
    path = (parsed.path or "").lower()
    if source.origin == "unpublished" or host in UNPUBLISHED_HOSTS or not host:
        return "unpublished"
    if (
        host in BLOG_HOSTS
        or host.endswith((".substack.com", ".medium.com"))
        or "/blog/" in path
        or path.startswith("/blog")
        or source.origin in {"rss", "blog"}
    ):
        return "blog_post"
    return "preprint"


def resolve_from_check(source, row):
    """Convert a deterministic check() row into intake publication_status and metadata."""
    result = row.get("result", "")
    candidates = list(row.get("candidates") or [])
    errors = list(row.get("errors") or [])
    journal_ref = row.get("journal_ref") or ""
    if result == "Incomplete check" or errors:
        detail = "; ".join(errors) or "lookup failed"
        return {
            "publication_status": "unknown",
            "publication": None,
            "ambiguous": False,
            "result": result or "Incomplete check",
            "candidates": candidates,
            "journal_ref": journal_ref,
            "errors": errors,
            "note": f"Publication lookup failed ({detail}); status set to unknown.",
        }
    if result == "Publication match for review" and len(candidates) == 1 and candidates[0].get("strong"):
        cand = candidates[0]
        pub = {
            "venue": cand["venue"],
            "year": cand["year"],
            "url": cand["url"],
            "checked": row["checked"],
        }
        if cand.get("doi"):
            pub["doi"] = cand["doi"]
        return {
            "publication_status": "peer_reviewed",
            "publication": pub,
            "ambiguous": False,
            "result": result,
            "candidates": candidates,
            "journal_ref": journal_ref,
            "errors": [],
            "note": f"Confirmed venue: {cand['venue']} ({cand['year']}).",
        }
    non_venue_status = classify_non_venue_status(source)
    if result == "Ambiguous publication lead":
        parts = []
        if candidates:
            parts.append(", ".join(f"{c['venue']} ({c['year']})" for c in candidates[:3]))
        if journal_ref:
            parts.append(f"arXiv journal_ref: {journal_ref}")
        detail = "; ".join(parts) or "multiple or partial venue matches"
        return {
            "publication_status": non_venue_status,
            "publication": None,
            "ambiguous": True,
            "result": result,
            "candidates": candidates,
            "journal_ref": journal_ref,
            "errors": [],
            "note": f"Ambiguous publication match ({detail}); defaulted to {non_venue_status} pending manual review.",
        }
    return {
        "publication_status": non_venue_status,
        "publication": None,
        "ambiguous": False,
        "result": result or "No publication match found",
        "candidates": candidates,
        "journal_ref": journal_ref,
        "errors": [],
        "note": f"Lookup completed with no confirmed venue; classified as {non_venue_status}.",
    }


def resolve_intake_publication(source, *, lib=None, log=None, offline=False, today=None):
    """Deterministically resolve publication status before drafting an evidence record.

    - Confirmed single strong venue -> peer_reviewed + publication metadata.
    - Completed lookup with no confirmed venue -> preprint (or blog_post / unpublished).
    - Failed or unavailable lookup -> unknown.
    - Ambiguous matches stay non-peer-reviewed and are flagged for the editorial digest.
    """
    today = today or date.today()
    arxiv_id = source.arxiv_id or fetcher.extract_arxiv_id(source.source_url)
    lookup_source = source if source.arxiv_id == arxiv_id else replace(source, arxiv_id=arxiv_id)
    identity = key(lookup_source)
    cache_key = INTAKE_STATE + identity
    fingerprint = signature(lookup_source, {})
    row = None
    if lib is not None:
        previous = lib.get(cache_key, {})
        if previous.get("signature") == fingerprint and (today - date.fromisoformat(previous["checked"])).days < (
            7 if previous.get("errors") else 30
        ):
            row = previous
    if row is None:
        if offline or not lookup_source.title:
            return {
                "publication_status": "unknown",
                "publication": None,
                "ambiguous": False,
                "result": "Incomplete check",
                "candidates": [],
                "journal_ref": "",
                "errors": ["Offline mode or missing title; publication lookup not run."],
                "note": "Publication lookup skipped (offline or missing title); status set to unknown.",
            }
        metadata, errors = arxiv_batch([lookup_source.arxiv_id]) if lookup_source.arxiv_id else ({}, [])
        if lookup_source.arxiv_id and lookup_source.arxiv_id not in metadata and not errors:
            errors = ["arXiv entry unavailable"]
        row = check(lookup_source, {}, metadata.get(lookup_source.arxiv_id, {}), errors, today)
        if lib is not None:
            lib.put(cache_key, dict(row, signature=fingerprint))
            records = {label: key(from_record(ev)) for label, ev in load_existing_evidence(EVIDENCE_DIR).items()}
            path = write_report(lib, records)
            if log is not None:
                log.append(f"{identity} · {row['result']} · [Publication review]({path.name})")
    return resolve_from_check(lookup_source, row)


def check_intake_publication(lib, source, log, *, offline=False):
    """Register a publication lead for new research intake without editing its evidence draft."""
    if offline or not source.title:
        return
    identity = key(source)
    cache_key = INTAKE_STATE + identity
    previous = lib.get(cache_key, {})
    today = date.today()
    fingerprint = signature(source, {})
    if previous.get("signature") == fingerprint and (today - date.fromisoformat(previous["checked"])).days < (
        7 if previous["errors"] else 30
    ):
        return
    metadata, errors = arxiv_batch([source.arxiv_id]) if source.arxiv_id else ({}, [])
    if source.arxiv_id and source.arxiv_id not in metadata and not errors:
        errors = ["arXiv entry unavailable"]
    row = check(source, {}, metadata.get(source.arxiv_id, {}), errors, today)
    lib.put(cache_key, dict(row, signature=fingerprint))
    records = {label: key(from_record(ev)) for label, ev in load_existing_evidence(EVIDENCE_DIR).items()}
    path = write_report(lib, records)
    log.append(f"{identity} · {row['result']} · [Publication review]({path.name})")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--offline", action="store_true", help="Render cached checks without network requests.")
    args = parser.parse_args()
    LIBRARY.mkdir(parents=True, exist_ok=True)
    with (LIBRARY / "maintenance.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            parser.exit(1, "The library is in use by another maintenance run.\n")
        lib = Library()
        try:
            log = []
            recheck_publications(lib, load_existing_evidence(EVIDENCE_DIR), log, offline=args.offline, force=True)
        finally:
            lib.db.close()
    print("\n".join(log))


if __name__ == "__main__":
    main()
