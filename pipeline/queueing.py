"""Bound the working set without deleting discovery metadata."""
import json
import re
from collections import Counter

from .discovery import ANCHORS, stub, profile
from .library import digest, key

READING = {key(stub(ref, "reading_list")) for ref in ANCHORS}
STOP = set("the and was are for with that does have from what will when how can than using model models language llm llms".split())


def tokens(text):
    return set(re.findall(r"[a-z0-9]{3,}", text.lower())) - STOP


def prioritize(lib, records, limit):
    profiles = {i: profile(r, lib) for i, r in records.items()
                if r.get("status") not in {"resolved", "completed", "abandoned"}}
    vocabulary = {i: [tokens(q) for q in p["searches"] + [p["title"]]] for i,p in profiles.items()}
    stamps = {i: digest(json.dumps(p, sort_keys=True, default=str)) for i,p in profiles.items()}
    known = {}
    for anchor in lib.db.execute("SELECT source, record FROM anchors"):
        if anchor["record"] in profiles:
            known.setdefault(anchor["source"], set()).add(anchor["record"])
    buckets = {}
    rows = lib.db.execute("""SELECT rowid,* FROM jobs WHERE status IN
                          ('pending','deferred','screened','retry') ORDER BY rowid""").fetchall()
    for row in rows:
        identity = row["source"]
        meta = json.loads(row["metadata"])
        words = tokens(" ".join([meta["title"], meta["abstract"], meta["source_url"]]))
        scores = Counter()
        for rid, queries in vocabulary.items():
            overlap = max((len(words & q) for q in queries), default=0)
            if overlap >= 2 or rid in known.get(identity, ()):
                scores[rid] = overlap + 3 * (rid in known.get(identity, ())) + 2 * rid.startswith(("X-", "Q-"))
        matched = [rid for rid, _ in scores.most_common(5)]
        signature = digest(json.dumps([(rid, stamps[rid]) for rid in matched]))
        if row["status"] == "screened" and (not matched or lib.get("screen:" + identity) == signature):
            continue
        category = row["priority"]
        if identity in READING or (meta["origin"] == "inbox" and category != 0):
            category = 1
        elif category > 1:
            if any(rid.startswith(("Q-", "X-")) for rid in matched):
                category = 2
            elif meta["origin"] in ("lab", "reference"):
                category = 3
            elif matched:
                category = 4
            else:
                category = 5
        if row["error"]:
            category = 6
        buckets.setdefault(category, []).append((row, matched, signature, sum(scores.values())))
    # Every cycle reserves room for recent discoveries and a small exploratory sample.
    for group in buckets.values():
        group.sort(key=lambda t: json.loads(t[0]["metadata"])["updated"] or t[0]["stamp"], reverse=True)
        group.sort(key=lambda t: (t[0]["attempts"], -t[3]) if t[0]["priority"] else
                   (t[0]["attempts"], 0 if t[0]["source"] in {"arxiv:2312.09390","arxiv:2605.27483"} else 1))
    order = [0, 1, 2, 6, 0, 2, 3, 4, 5]
    active = []
    while any(buckets.values()) and len(active) < limit:
        for category in order:
            if buckets.get(category) and len(active) < limit:
                active.append(buckets[category].pop(0))
    lib.db.execute("BEGIN")
    with lib.db:
        lib.db.execute("UPDATE jobs SET status='deferred' WHERE status IN ('pending','retry')")
        for rank, (row, matched, signature, _) in enumerate(active):
            identity = row["source"]
            lib.put("match:" + identity, dict(records=matched, signature=signature))
            lib.db.execute("UPDATE jobs SET status=?, rank=? WHERE source=?",
                           ("retry" if row["error"] else "pending", rank, identity))
    return profiles
