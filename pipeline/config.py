"""Configuration and repository paths for the local alignment pipeline."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
CONTENT_DIR = REPO_ROOT / "content"
STAGING_DIR = REPO_ROOT / "staging"

HYPOTHESES_DIR = CONTENT_DIR / "hypotheses"
EVIDENCE_DIR = CONTENT_DIR / "evidence"
EXPERIMENTS_DIR = CONTENT_DIR / "experiments"
QUESTIONS_DIR = CONTENT_DIR / "questions"
CONTRIBUTORS_FILE = CONTENT_DIR / "contributors.yaml"
STYLE_GUIDE_FILE = CONTENT_DIR / "STYLE_GUIDE.md"
GLOSSARY_FILE = CONTENT_DIR / "glossary.yaml"

INTAKE_DIR = STAGING_DIR / "intake"
INTAKE_CACHE_DIR = INTAKE_DIR / "cache"
INBOX_FILE = INTAKE_DIR / "inbox.txt"
FRAMING_INBOX_FILE = INTAKE_DIR / "framing_inbox.txt"
PROPOSED_HYPOTHESES_FILE = INTAKE_DIR / "proposed_hypotheses.jsonl"
REJECTED_FILE = INTAKE_DIR / "rejected.yaml"
PROPOSALS_DIR = STAGING_DIR / "proposals"
DIGESTS_DIR = STAGING_DIR / "digests"


@dataclass(frozen=True)
class PipelineConfig:
    """Runtime settings for a single pipeline execution."""

    provider_mode: str = "hybrid"  # "hybrid" (agy Gemini CLI + anthropic API) | "cli" | "api" | "mock"
    triage_provider: str | None = None  # Optional per-stage override: "cli" | "api" | "mock"
    generator_provider: str | None = None
    auditor_provider: str | None = None
    triage_model: str = "gemini-4-carbon-low"
    generator_model: str = "gemini-4-neon-medium"
    auditor_model: str = "claude-sonnet-4-20250514"
    triage_threshold: float = 0.65
    max_hypotheses_in_prompt: int = 30
    max_candidates_per_run: int = 16
    max_accepted_per_run: int | None = None
    max_snowball_candidates: int = 6
    max_arxiv_candidates: int = 6
    max_rss_candidates: int = 6
    max_transformer_circuits_candidates: int = 4
    max_anthropic_alignment_candidates: int = 4
    max_goodfire_candidates: int = 4
    arxiv_sort_by: str = "submittedDate"  # "submittedDate" | "lastUpdatedDate" | "relevance"
    enable_snowball: bool = True
    enable_transformer_circuits: bool = True
    enable_anthropic_alignment: bool = True
    enable_goodfire: bool = True
    arxiv_queries: tuple[str, ...] = field(
        default_factory=lambda: (
            '(cat:cs.AI OR cat:cs.LG OR cat:cs.CL) AND ("scalable oversight" OR "AI debate" OR "weak-to-strong" OR "AI control" OR "process supervision" OR "prover-verifier" OR "chain-of-thought faithfulness")',
            '(cat:cs.AI OR cat:cs.LG OR cat:cs.CL) AND ("sparse autoencoder" OR "mechanistic interpretability" OR "superposition" OR "polysemanticity" OR "monosemantic" OR "neuron basis" OR "neuron circuits" OR "activation steering" OR "representation engineering" OR "deception probe" OR "sleeper agents" OR "machine unlearning")',
        )
    )
    rss_feeds: tuple[str, ...] = field(
        default_factory=lambda: (
            "https://www.alignmentforum.org/feed.xml?view=frontpage-rss",
            "https://www.lesswrong.com/feed.xml?view=frontpage-rss",
            "https://bair.berkeley.edu/blog/feed.xml",
            "https://metr.org/blog/rss.xml",
            "https://blog.redwoodresearch.org/feed",
            "https://apolloresearchai.substack.com/feed",
            "https://deepmind.google/blog/rss.xml",
        )
    )
    http_timeout_seconds: int = 25
    cli_timeout_seconds: int = 180

    def resolved_providers(self) -> tuple[str, str, str]:
        """Return (triage_provider, generator_provider, auditor_provider)."""
        if self.provider_mode == "hybrid":
            defaults = ("cli", "cli", "api")
        elif self.provider_mode in ("cli", "api", "mock"):
            defaults = (self.provider_mode, self.provider_mode, self.provider_mode)
        else:
            raise ValueError(f"Unsupported provider_mode: {self.provider_mode}")
        return (
            self.triage_provider or defaults[0],
            self.generator_provider or defaults[1],
            self.auditor_provider or defaults[2],
        )
