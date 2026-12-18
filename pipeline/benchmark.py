"""Measure retrieval at the exact boundary where a model receives its evidence."""
import json
from pathlib import Path

import yaml

from .config import EVIDENCE_DIR, EXPERIMENTS_DIR, HYPOTHESES_DIR, QUESTIONS_DIR
from .guardrail import _normalize_whitespace, verify_verbatim_quotes
from .library import Library
from .models import (load_existing_evidence, load_existing_experiments,
                     load_existing_hypotheses, load_existing_questions)
from .prior_work import candidates

CASES = yaml.safe_load(Path(__file__).with_suffix(".yaml").read_text())


def evaluate(lib):
    questions = load_existing_questions(QUESTIONS_DIR)
    records = {**questions, **load_existing_experiments(EXPERIMENTS_DIR),
               **load_existing_hypotheses(HYPOTHESES_DIR)}
    evidence = load_existing_evidence(EVIDENCE_DIR)
    results = {}
    for group, cases in CASES.items():
        cache, rows = {}, []
        graph = evidence
        if group == "unlinked":
            graph = {i:e for i,e in evidence.items() if not any(row[1] in e["source_url"] for row in cases)}
        for rid, ref, *markers in cases:
            if rid not in cache:
                cache[rid] = candidates(lib, records[rid], questions, graph) if rid in records else []
            hits = [h for h in cache[rid] if ref in h["source"]]
            found = any(all(_normalize_whitespace(m) in _normalize_whitespace(h["excerpt"])
                            for m in markers) for h in hits)
            rows.append(dict(record=rid, source=ref, paper=bool(hits), result=found))
        results[group] = rows
    return results


def compare_extractions(lib):
    """Compare only runs on exactly the same archived bytes."""
    for row in lib.db.execute("SELECT name FROM state WHERE name LIKE 'extraction:%:selective'"):
        prefix = row[0].removesuffix("selective")
        selective, exhaustive = lib.get(row[0]), lib.get(prefix + "exhaustive")
        if exhaustive:
            missing = set(exhaustive["findings"]) - set(selective["findings"])
            yield (f"{prefix.split('extraction:')[1].rsplit(':', 2)[0]} · "
                   f"{selective['calls']} selective / {exhaustive['calls']} exhaustive requests · "
                   f"{len(missing)} findings to reconcile · {sorted(missing)}")


def numerical_failures():
    source = "The change was −0.25 percentage points."
    return [q for q in ["+0.25", "0.25", "−025", "−0.2", "−0.25%"]
            if not verify_verbatim_quotes({"links": [{"verbatim_quote":
                f"The change was {q} percentage points."}]}, source)]


def summarize(results):
    for group, rows in results.items():
        yield (f"{group} · {sum(r['paper'] for r in rows)}/{len(rows)} papers · "
               f"{sum(r['result'] for r in rows)}/{len(rows)} decisive passages")
        for r in rows:
            if not r["result"]:
                yield f"Missed {r['record']} · {r['source']}"


if __name__ == "__main__":
    lib = Library()
    results = evaluate(lib)
    failures = numerical_failures()
    print(*summarize(results), sep="\n")
    print("Accepted numerical misquotes", failures)
    for result in compare_extractions(lib):
        print(result)
    (lib.path / "benchmark.json").write_text(json.dumps(results, indent=2))
    rows = sum(results.values(), [])
    raise SystemExit(int(bool(failures) or sum(r["result"] for r in rows) < 0.95 * len(rows)))
