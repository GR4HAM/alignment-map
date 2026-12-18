"""Offline checks of actual archived results, separate from synthetic CI fixtures."""
from .library import Library
from .discovery import terms
from .models import load_existing_experiments, load_existing_hypotheses, load_existing_questions
from .config import HYPOTHESES_DIR, QUESTIONS_DIR, EXPERIMENTS_DIR


def verify(lib):
    records = {**load_existing_questions(QUESTIONS_DIR), **load_existing_hypotheses(HYPOTHESES_DIR),
               **load_existing_experiments(EXPERIMENTS_DIR)}
    checks = {}
    for rid, ref in [("X-002","2312.09390"), ("Q-002","2312.09390"), ("H-015","2503.09532"),
                     ("Q-014","2026.findings-acl.1759"), ("Q-014","2610.04329"),
                     ("H-008","2407.00215"), ("X-003","2407.00215")]:
        results = [r for query in terms(records[rid]) for r in lib.search(query, limit=4)]
        checks[f"{rid} finds {ref}"] = any(ref in r["source"] and
            (ref != "2312.09390" or "E.2" in r["heading"]) for r in results)
    burns = lib.load("arxiv:2312.09390")
    checks["Burns Appendix E.2 and figure captions"] = bool(burns and
        all(t in burns.source.full_text for t in ("E.2 Different weak error", "Figure 25", "Figure 26")))
    elasky = lib.load("arxiv:2605.27483")
    checks["Elasky Table 14 preserves both costs"] = bool(elasky and
        any(all(t in s.text for t in ("Opening-only debate", "43.4k", "89.9k", "Table 14"))
            for s in elasky.sections))
    return checks


if __name__ == "__main__":
    results = verify(Library())
    for name, passed in results.items():
        print("PASS" if passed else "CHECK", name)
    raise SystemExit(0 if all(results.values()) else 1)
