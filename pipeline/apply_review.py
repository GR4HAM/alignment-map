"""Show a staged diff or apply explicitly reviewed IDs to the local working tree."""
import argparse
import difflib
import fcntl
import json
import re

from .config import EVIDENCE_DIR, EXPERIMENTS_DIR, HYPOTHESES_DIR, QUESTIONS_DIR
from .guardrail import assert_no_locked_file_edit
from .library import Library, digest
from .models import parse_markdown_frontmatter

DIRECTORIES = {"E": EVIDENCE_DIR, "X": EXPERIMENTS_DIR, "H": HYPOTHESES_DIR, "Q": QUESTIONS_DIR}


def checked_draft(lib, rid):
    if not re.fullmatch(r"[EHQX]-\d{3}", rid):
        raise ValueError(f"Invalid record ID {rid}")
    draft = lib.path / "review" / (rid + ".md")
    target = DIRECTORIES[rid[0]] / draft.name
    stamp = lib.get("draft:" + rid)
    if not stamp or not draft.is_file() or digest(draft.read_bytes()) != stamp["draft"]:
        raise ValueError(f"{rid} has no unchanged, audited draft")
    assert_no_locked_file_edit(target)
    assert_no_locked_file_edit(draft)
    old = target.read_bytes() if target.exists() else None
    if stamp["base"] != (digest(old) if old is not None else None):
        raise ValueError(f"{rid} has changed since review. Refresh or reconcile manually.")
    text = draft.read_text()
    fm, _ = parse_markdown_frontmatter(text)
    if fm["id"] != rid or fm["trust_tier"] != 1:
        raise ValueError(f"Only Tier 1 drafts with matching IDs can be applied ({rid})")
    if rid.startswith("E-"):
        identity = "arxiv:" + fm["arxiv_id"] if fm.get("arxiv_id") else fm["source_url"].rstrip("/")
        source_hash = (fm.get("coverage") or {}).get("sha256")
        if not isinstance(source_hash, str) or not re.fullmatch(r"[a-f0-9]{64}", source_hash):
            raise ValueError(f"{rid} has no verified source checksum. Backfill and re-audit the record.")
        if source_hash != lib.get("current:" + identity):
            raise ValueError(f"{rid} source has changed since extraction")
    elif old and parse_markdown_frontmatter(old.decode())[0]["status"] != fm["status"]:
        raise ValueError(f"{rid} would change research status")
    return target, (old or b"").decode(), text


def selected(edit):
    """Decisions are opt-in, other valid edits opt-out. An applied edit is finished."""
    return not edit.get("applied") and not edit["problem"] and edit.get("choice", not edit["decision"])


def mark_handled(lib, rid, text):
    """Keep these findings out of later drafts, but leave the edits that were not applied available."""
    path = lib.path / "revisions" / (rid + ".json")
    revision = json.loads(path.read_text()) if path.is_file() else {}
    if revision.get("draft") and revision["draft"] == lib.get("draft:" + rid)["draft"]:
        lib.put("handled:" + rid, sorted({*lib.get("handled:" + rid, []), *revision["findings"]}))
        for edit in revision["edits"]:
            if selected(edit):
                edit["applied"] = True
        del revision["draft"]
        revision.update(base=digest(text), note="Applied.")
        path.write_text(json.dumps(revision, indent=2, ensure_ascii=False))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("ids", nargs="+")
    parser.add_argument("--apply", action="store_true", help="Write selected records locally after review.")
    args = parser.parse_args()
    lib = Library()
    with (lib.path / "maintenance.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        try:
            batch = [checked_draft(lib, rid) for rid in dict.fromkeys(args.ids)]
        except (OSError, ValueError, RuntimeError) as exc:
            parser.error(str(exc))
        for target, old, text in batch:
            if args.apply:
                temp = target.with_suffix(".review.tmp")
                with temp.open("x") as handle:
                    handle.write(text)
                temp.replace(target)
                mark_handled(lib, target.stem, text)
                print("Updated", target)
            else:
                print("".join(difflib.unified_diff(old.splitlines(True), text.splitlines(True),
                                                   str(target), "review/" + target.name)))


if __name__ == "__main__":
    main()
