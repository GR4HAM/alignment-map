"""Rebuild the private library from published sources. No LLM calls or content writes."""
import argparse
import json
import time

from .config import EVIDENCE_DIR, HYPOTHESES_DIR, INTAKE_CACHE_DIR
from .guardrail import verify_verbatim_quotes
from .library import Library, TOPICS, key
from .models import CandidateSource, load_existing_evidence, load_existing_hypotheses


def from_record(ev):
    aid = ev.get("arxiv_id")
    return CandidateSource("arxiv:" + aid if aid else ev["source_url"], ev["title"], ev["authors"],
                           ev["year"], ev["source_url"], "", "", aid, "backfill",
                           published=str(ev["year"]))


def records(ids=None):
    """Evidence in the pipeline's topics. Named IDs are included whatever their topic."""
    hs = load_existing_hypotheses(HYPOTHESES_DIR)
    return {i: ev for i, ev in load_existing_evidence(EVIDENCE_DIR).items()
            if (ids and i in ids) or any(hs[l["target"]]["cluster"] in TOPICS for l in ev["links"])}


def check(doc, ev):
    errors = verify_verbatim_quotes(ev, doc.source.full_text)
    return {"source": key(doc.source), "sha": doc.sha, "version": doc.source.version,
            "coverage": doc.status, "characters": len(doc.source.full_text),
            "sections": len(doc.sections), "method": doc.method, "visual": doc.visual,
            "warnings": doc.warnings, "prior_quote_issues": errors}


def priority(item):
    i, ev = item
    if i in ("E-006", "E-002"):
        return (0, i != "E-006")
    cached = INTAKE_CACHE_DIR / f"arxiv_{ev.get('arxiv_id')}.json"
    return (1 if cached.exists() and len(json.loads(cached.read_text())["full_text"]) >= 60000 else 2, i)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reading-list", action="store_true", help="Index the independent review checklist instead.")
    parser.add_argument("--force", action="store_true", help="Check all sources for revisions.")
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--reparse", action="store_true", help="Parse the archived bytes again.")
    parser.add_argument("--rebuild-index", action="store_true")
    parser.add_argument("--ids", nargs="+", help="Check only these records, including ones outside the pipeline's topics.")
    args = parser.parse_args()
    lib = Library()
    if args.reparse:
        lib.reparse()
    if args.rebuild_index:
        lib.rebuild()
    report = {}
    sources = [(i, ev, from_record(ev)) for i, ev in sorted(records(args.ids).items(), key=priority)]
    if args.reading_list:
        from .discovery import ANCHORS, stub
        sources = [(ref, {"links": []}, stub(ref, "reading_list")) for ref in ANCHORS]
    for i, ev, source in sources:
        if args.ids and i not in args.ids:
            continue
        doc = lib.load(key(source))
        try:
            if not args.offline and (not doc or args.force):
                doc = lib.retrieve(source, force=args.force)
                time.sleep(3)
            if not doc:
                raise ValueError("Missing from library")
            report[i] = check(doc, ev)
            print(i, doc.status, len(doc.sections), len(doc.source.full_text), flush=True)
        except (OSError, ValueError) as exc:
            report[i] = {"error": str(exc)}
            print(i, exc, flush=True)
    out = lib.path / ("reading-list.json" if args.reading_list else "backfill.json")
    if args.ids and out.exists():
        report = {**json.loads(out.read_text()), **report}
    out.write_text(json.dumps(report, indent=2))
    print(len(report), "checked,", sum("error" in r for r in report.values()), "unavailable")


if __name__ == "__main__":
    main()
