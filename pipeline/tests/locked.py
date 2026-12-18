"""Copies of the published records with H-004 and E-002's edge to it locked, for lock tests.

The published content has no human-verified records or vetted reviewers yet, so the tests supply both."""
import shutil
from pathlib import Path

from pipeline.config import EVIDENCE_DIR, HYPOTHESES_DIR

REVIEWER = "test-reviewer"
CONTRIBUTORS = f"""contributors:
  - id: {REVIEWER}
    display_name: Test Reviewer
    role: reviewer
    can_lock: true
    affiliation: Test fixture
"""


def contributors_file(root: Path) -> Path:
    """Write a contributors file whose only member may lock records."""
    path = root / "contributors.yaml"
    path.write_text(CONTRIBUTORS, encoding="utf-8")
    return path


def _replace_once(path, old, new):
    text = path.read_text(encoding="utf-8")
    if text.count(old) != 1:
        raise AssertionError(f"Cannot lock {path.name}: expected one match for {old!r}")
    path.write_text(text.replace(old, new), encoding="utf-8")


def locked_content(root: Path) -> tuple[Path, Path, Path]:
    """Return hypothesis and evidence folders in which H-004 is Tier 2 and E-002's H-004 edge is locked,
    and a contributors file listing the reviewer who locked them."""
    h_dir, e_dir = root / "hypotheses", root / "evidence"
    shutil.copytree(HYPOTHESES_DIR, h_dir)
    shutil.copytree(EVIDENCE_DIR, e_dir)
    _replace_once(h_dir / "H-004.md", "trust_tier: 1\nhuman_locked: false\n",
                  f"trust_tier: 2\nhuman_locked: true\nverified_by:\n  - {REVIEWER}\n")
    evidence = e_dir / "E-002.md"
    text = evidence.read_text(encoding="utf-8")
    start = text.index("- target: H-004\n")
    end = text.index("  human_locked: false\n", start) + len("  human_locked: false\n")
    edge = text[start:end].replace("  edge_tier: 1\n", "  edge_tier: 2\n").replace(
        "  human_locked: false\n", f"  human_locked: true\n  verified_by:\n  - {REVIEWER}\n")
    evidence.write_text(text[:start] + edge + text[end:], encoding="utf-8")
    return h_dir, e_dir, contributors_file(root)
