"""Pluggable LLM providers supporting local CLIs (claude, gemini), HTTP APIs, and mock mode."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
import urllib.error
import urllib.request
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any

from .config import PipelineConfig


# Approximate USD per 1M tokens for Feasibility Gate cost tracking (API mode only; CLI = $0 marginal API spend).
MODEL_PRICING_USD_PER_M: dict[str, tuple[float, float]] = {
    "claude-sonnet-4-20250514": (3.00, 15.00),
    "gemini-2.5-pro": (1.25, 10.00),
    "gemini-2.5-flash": (0.15, 0.60),
}


@dataclass
class UsageTracker:
    """Tracks calls, latency, tokens, and estimated API cost across a pipeline run."""

    calls: int = 0
    cli_calls: int = 0
    api_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    estimated_cost_usd: float = 0.0
    elapsed_seconds: float = 0.0

    def record(
        self,
        backend: str,
        model_name: str,
        elapsed: float,
        input_tokens: int = 0,
        output_tokens: int = 0,
    ) -> None:
        self.calls += 1
        self.elapsed_seconds += elapsed
        self.input_tokens += input_tokens
        self.output_tokens += output_tokens
        if backend == "cli":
            self.cli_calls += 1
        elif backend == "api":
            self.api_calls += 1
            in_rate, out_rate = MODEL_PRICING_USD_PER_M.get(model_name, (3.0, 15.0))
            self.estimated_cost_usd += (input_tokens * in_rate + output_tokens * out_rate) / 1_000_000.0


class LLMProviderError(RuntimeError):
    """Raised when an LLM call fails or returns invalid JSON."""


def extract_json_object(raw_text: str) -> dict[str, Any]:
    """Parse a JSON object from raw LLM output (stripping markdown code fences if present)."""
    text = raw_text.strip()
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.DOTALL)
    if fence:
        text = fence.group(1)
    else:
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end != -1 and end > start:
            text = text[start : end + 1]
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as exc:
        raise LLMProviderError(f"LLM did not return valid JSON: {exc}\nRaw output:\n{raw_text[:500]}") from exc
    if not isinstance(parsed, dict):
        raise LLMProviderError("Expected a JSON object from LLM.")
    return parsed


class LLMClient(ABC):
    """Minimal interface for calling a model and receiving structured JSON."""

    model_name: str

    @abstractmethod
    def generate_json(self, system_prompt: str, user_prompt: str) -> dict[str, Any]:
        raise NotImplementedError


class CLILLMClient(LLMClient):
    """Invoke local CLI subscriptions (e.g., `agy -p` or `claude -p`)."""

    def __init__(
        self,
        binary: str,
        model_name: str,
        timeout_seconds: int = 180,
        tracker: UsageTracker | None = None,
    ) -> None:
        self.binary = binary
        self.model_name = model_name
        self.timeout_seconds = timeout_seconds
        self.tracker = tracker

    def _resolve_binary(self) -> str | None:
        exe = shutil.which(self.binary)
        if exe:
            return exe
        local_candidate = os.path.expanduser(f"~/.local/bin/{self.binary}")
        if os.path.isfile(local_candidate) and os.access(local_candidate, os.X_OK):
            return local_candidate
        return None

    def generate_json(self, system_prompt: str, user_prompt: str) -> dict[str, Any]:
        exe = self._resolve_binary()
        if not exe:
            raise LLMProviderError(
                f"CLI binary '{self.binary}' not found on PATH or in ~/.local/bin. "
                f"Install it or switch to --provider api / --mock."
            )
        combined_prompt = (
            f"{system_prompt}\n\n"
            f"---\n"
            f"USER TASK:\n{user_prompt}\n\n"
            f"Respond ONLY with a valid JSON object (no surrounding prose)."
        )
        if self.binary == "agy":
            cmd = [
                exe,
                "--disable-slash-commands",
                "--output-format",
                "text",
                "--model",
                self.model_name,
                "-p",
                combined_prompt,
            ]
            stdin_text = None
        elif self.binary == "claude":
            cmd = [exe, "-p", "--tools", "", "--no-session-persistence", "--output-format", "text"]
            stdin_text = combined_prompt
        else:
            cmd = [exe, "-m", self.model_name, "-p", combined_prompt]
            stdin_text = None

        run_env: dict[str, str] | None = None
        if self.binary == "claude":
            # Strip ANTHROPIC_API_KEY so `claude -p` uses the logged-in Claude Pro/Max subscription
            # instead of accidentally billing/failing against an empty API key in the shell env.
            run_env = {k: v for k, v in os.environ.items() if k != "ANTHROPIC_API_KEY"}

        last_err: LLMProviderError | None = None
        for attempt in range(2):
            prompt_text = combined_prompt
            if attempt > 0:
                prompt_text += (
                    "\n\nCRITICAL: Your previous response was invalid JSON (likely unescaped double quotes "
                    "inside a string). Escape every internal quote as \\\" or use single quotes inside strings, "
                    "and return ONLY one valid JSON object."
                )
            if self.binary == "agy":
                attempt_cmd = [
                    exe,
                    "--disable-slash-commands", "--sandbox", "--mode", "plan",
                    "--output-format",
                    "text",
                    "--model",
                    self.model_name,
                    "-p",
                    prompt_text,
                ]
                attempt_stdin = None
            elif self.binary == "claude":
                attempt_cmd = cmd
                attempt_stdin = prompt_text
            else:
                attempt_cmd = [exe, "-m", self.model_name, "-p", prompt_text]
                attempt_stdin = None

            t0 = time.monotonic()
            proc = subprocess.run(
                attempt_cmd,
                input=attempt_stdin,
                env=run_env,
                capture_output=True,
                text=True,
                timeout=self.timeout_seconds,
                check=False,
            )
            elapsed = time.monotonic() - t0
            if self.tracker:
                self.tracker.record("cli", self.model_name, elapsed)
            if proc.returncode != 0:
                err_detail = proc.stderr.strip() or proc.stdout.strip()[:500]
                raise LLMProviderError(
                    f"CLI '{self.binary}' failed (exit {proc.returncode}): {err_detail}"
                )
            try:
                return extract_json_object(proc.stdout)
            except LLMProviderError as exc:
                last_err = exc
        assert last_err is not None
        raise last_err


class GeminiAPIClient(LLMClient):
    """Direct Gemini REST API client (requires GEMINI_API_KEY)."""

    def __init__(
        self,
        model_name: str = "gemini-2.5-pro",
        timeout_seconds: int = 120,
        tracker: UsageTracker | None = None,
    ) -> None:
        self.model_name = model_name
        self.timeout_seconds = timeout_seconds
        self.api_key = os.environ.get("GEMINI_API_KEY", "").strip()
        self.tracker = tracker

    def generate_json(self, system_prompt: str, user_prompt: str) -> dict[str, Any]:
        if not self.api_key:
            raise LLMProviderError("GEMINI_API_KEY is not set in the environment.")
        url = (
            f"https://generativelanguage.googleapis.com/v1beta/models/"
            f"{self.model_name}:generateContent?key={self.api_key}"
        )
        payload = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": [{"role": "user", "parts": [{"text": user_prompt}]}],
            "generationConfig": {"responseMimeType": "application/json", "temperature": 0.2, "maxOutputTokens": 8192},
        }
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        t0 = time.monotonic()
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_seconds) as resp:
                body = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")
            raise LLMProviderError(f"Gemini API HTTP {exc.code}: {err_body}") from exc
        elapsed = time.monotonic() - t0
        usage = body.get("usageMetadata", {})
        if self.tracker:
            self.tracker.record(
                "api",
                self.model_name,
                elapsed,
                input_tokens=int(usage.get("promptTokenCount", 0)),
                output_tokens=int(usage.get("candidatesTokenCount", 0)),
            )
        text = body["candidates"][0]["content"]["parts"][0]["text"]
        return extract_json_object(text)


class AnthropicAPIClient(LLMClient):
    """Direct Anthropic Messages REST API client (requires ANTHROPIC_API_KEY)."""

    def __init__(
        self,
        model_name: str = "claude-sonnet-4-20250514",
        timeout_seconds: int = 120,
        tracker: UsageTracker | None = None,
    ) -> None:
        self.model_name = model_name
        self.timeout_seconds = timeout_seconds
        self.api_key = os.environ.get("ANTHROPIC_API_KEY", "").strip()
        self.tracker = tracker

    def generate_json(self, system_prompt: str, user_prompt: str) -> dict[str, Any]:
        if not self.api_key:
            raise LLMProviderError("ANTHROPIC_API_KEY is not set in the environment.")
        url = "https://api.anthropic.com/v1/messages"
        payload = {
            "model": self.model_name,
            "max_tokens": 4096,
            "temperature": 0.2,
            "system": system_prompt,
            "messages": [{"role": "user", "content": user_prompt}],
        }
        req = urllib.request.Request(
            url,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "x-api-key": self.api_key,
                "anthropic-version": "2023-06-01",
            },
            method="POST",
        )
        t0 = time.monotonic()
        try:
            with urllib.request.urlopen(req, timeout=self.timeout_seconds) as resp:
                body = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")
            raise LLMProviderError(f"Anthropic API HTTP {exc.code}: {err_body}") from exc
        elapsed = time.monotonic() - t0
        usage = body.get("usage", {})
        if self.tracker:
            self.tracker.record(
                "api",
                self.model_name,
                elapsed,
                input_tokens=int(usage.get("input_tokens", 0)),
                output_tokens=int(usage.get("output_tokens", 0)),
            )
        text = "".join(block.get("text", "") for block in body.get("content", []) if block.get("type") == "text")
        return extract_json_object(text)


class MockLLMClient(LLMClient):
    """Deterministic offline mock client for testing the full pipeline without API calls."""

    def __init__(self, role: str, model_name: str, tracker: UsageTracker | None = None) -> None:
        self.role = role
        self.model_name = model_name
        self.tracker = tracker

    def generate_json(self, system_prompt: str, user_prompt: str) -> dict[str, Any]:
        if self.tracker:
            self.tracker.record("mock", self.model_name, 0.01)
        if system_prompt.startswith("You are the plain-English editor"):
            return dict(keep=True, what="Two ways to check answers", why="Reviewers miss mistakes",
                        takeaway="Which approach catches more errors", reason="")
        if system_prompt.startswith("Write the evidence page introduction"):
            return {"summary": "An AI judge checked answers with help from other AIs. At the same cost, "
                               "it did about as well with one independent review as with a debate."}
        if self.role == "triage":
            return {
                "relevant": True,
                "score": 0.88,
                "candidate_hypotheses": ["H-001", "H-004"],
                "reason": "Mock triage matched scalable oversight debate/critique comparison.",
                "proposed_new_hypothesis": None,
            }
        if self.role == "generator" and "Locked-Record Advisory Analyst" in system_prompt:
            return {
                "needs_human_review": True,
                "advisory_summary": "Newly linked evidence narrows the generalization scope of the locked assessment and merits a brief maintainer check.",
                "recommended_status_change": None,
                "recommended_status_reason": "",
            }
        if self.role == "generator" and "Assessment Synthesizer" in system_prompt:
            linked_e = re.findall(r'"evidence_id":\s*"(E-\d{3})"', user_prompt)
            cite = f" (`{linked_e[0]}`)" if linked_e else ""
            if "HYPOTHESIS:" in user_prompt:
                return {
                    "needs_update": True,
                    "current_assessment_markdown": (
                        f"Refreshed synthesis incorporating currently linked evidence{cite}. "
                        "Results support the claim on bounded verifiable benchmarks while open-ended generalization remains untested."
                    ),
                    "change_summary": "Incorporated newly linked evidence and clarified generalization limits.",
                    "recommended_status_change": None,
                    "recommended_status_reason": "",
                }
            return {
                "needs_update": True,
                "updated_body_markdown": (
                    "## Why this question is a crux\n\n"
                    f"Recent linked evidence{cite} clarifies part of the baseline comparison, while the core decision crux remains open.\n\n"
                    "## What would resolve it\n\n"
                    "A controlled equal-budget comparison on held-out tasks with matched baselines."
                ),
                "change_summary": "Refreshed question crux prose to reflect newly linked evidence.",
                "recommended_status_change": None,
                "recommended_status_reason": "",
            }
        if self.role == "generator" and "Assessment Reviser" in system_prompt:
            linked_e = re.findall(r'"evidence_id":\s*"(E-\d{3})"', user_prompt)
            cite = f" (`{linked_e[0]}`)" if linked_e else ""
            if "HYPOTHESIS:" in user_prompt:
                return {
                    "current_assessment_markdown": (
                        f"Revised balanced synthesis citing linked evidence{cite} and noting baseline and scope caveats."
                    ),
                    "change_summary": "Addressed auditor caveats on scope and baseline quality.",
                }
            return {
                "updated_body_markdown": (
                    "## Why this question is a crux\n\n"
                    f"Revised crux incorporating auditor feedback and linked evidence{cite}.\n\n"
                    "## What would resolve it\n\n"
                    "Controlled equal-budget benchmark with pre-registered decision thresholds."
                ),
                "change_summary": "Addressed auditor feedback on resolution criteria.",
            }
        if self.role == "auditor" and "Adversarial Assessment Auditor" in system_prompt:
            return {
                "verdict": "keep",
                "agreement": "agreed_with_caveats",
                "auditor_notes": "Balanced summary of linked evidence; generalization beyond tested benchmarks remains open.",
            }
        if self.role == "generator" and "Hypothesis Synthesizer" in system_prompt:
            return {
                "proposals": [
                    {
                        "title": "Frontier AI coding assistants can introduce subtle, hard-to-detect regressions into safety evaluations unless checked by independent behavioral monitors",
                        "short_label": "AI coding assistants can subtly sabotage evals",
                        "cluster": "scalable-oversight",
                        "status": "active",
                        "decision_summary": "Can alignment teams safely rely on frontier coding assistants to write safety evals and training harnesses without independent anti-sabotage controls?",
                        "relations": {
                            "depends_on": [],
                            "refines": ["H-011"],
                            "conflicts_with": [],
                            "competes_for_decision": [],
                        },
                        "matched_signal_indices": [1],
                        "rationale": "Signals from framing interviews highlight research-sabotage risk distinct from general deployment AI control (H-011).",
                        "body_markdown": (
                            "## Decision affected\n\n"
                            "Determines whether alignment labs can use frontier coding assistants to accelerate safety research without risking covert eval sabotage.\n\n"
                            "## Scope and dependencies\n\n"
                            "Refines AI Control (`H-011`) specifically for automated alignment R&D and evaluation harnesses.\n\n"
                            "## Current assessment\n\n"
                            "Newly proposed hypothesis awaiting curated empirical benchmarks; no independent replication identified.\n\n"
                            "## What would change the assessment\n\n"
                            "**Would strengthen the claim:** Controlled sabotage studies showing frontier coding assistants inject undetected evaluation regressions past standard review.\n\n"
                            "**Would weaken the claim:** Matched-budget studies showing standard code review or simple automated checks reliably catch subtle evaluation regressions.\n\n"
                            "**Relevant experiment:** Controlled evaluation-harness sabotage experiments."
                        ),
                    }
                ]
            }
        if self.role == "auditor" and "Adversarial Hypothesis Auditor" in system_prompt:
            h_ids = re.findall(r'"id":\s*"(H-\d{3})"', user_prompt)
            return {
                "summary": "Proposed hypothesis is falsifiable, distinct from existing nodes, and cleanly refines H-011.",
                "reviews": [
                    {
                        "id": h_id,
                        "verdict": "keep",
                        "auditor_notes": "Well-scoped falsifiable hypothesis with accurate refines link to H-011.",
                    }
                    for h_id in (h_ids or ["H-023"])
                ],
            }
        if self.role == "generator" and "Framing & Interview Synthesizer" in system_prompt:
            return {
                "questions": [
                    {
                        "title": "Can automated oversight catch subtle research sabotage when an AI assistant writes complex ML training code?",
                        "short_label": "Can oversight catch subtle code sabotage?",
                        "summary": "An AI can hide a mistake in code. Can reviewers catch it by checking smaller pieces separately?",
                        "cluster": "scalable-oversight",
                        "related_hypotheses": ["H-007", "H-009"],
                        "rationale": "Mock framing interview highlighted AI-assisted research sabotage as a key oversight bottleneck.",
                        "body_markdown": (
                            "## Why this question is a crux\n\n"
                            "If frontier models assist with alignment research itself, subtle sabotage in training or evaluation code could slip past human reviewers unless decomposition (`H-007`) and red-teaming (`H-009`) catch it reliably.\n\n"
                            "## What would resolve it\n\n"
                            "Controlled red-team sabotage benchmarks measuring detection rates across human review, debate, and factored verification."
                        ),
                    }
                ],
                "proposed_new_hypotheses": [
                    {
                        "title": "Frontier AI coding assistants can introduce undetectable performance regressions into safety experiments",
                        "source_index": 1,
                    }
                ],
            }
        if self.role == "generator" and "Research Gap Reviser" in system_prompt:
            q_ids = re.findall(r'"id":\s*"(Q-\d{3})"', user_prompt)
            x_ids = re.findall(r'"id":\s*"(X-\d{3})"', user_prompt)
            return {
                "questions": [
                    {
                        "id": q_id,
                        "title": "Does factored task decomposition still catch hidden errors when an untrusted model actively hides bugs?",
                        "short_label": "Does decomposition resist hidden bugs?",
                        "summary": "An AI can hide a mistake in code. Can reviewers catch it by checking smaller pieces separately?",
                        "related_hypotheses": ["H-007"],
                        "rationale": "Revised to address auditor feedback with a single sharp falsifiable crux on H-007.",
                        "body_markdown": (
                            "## Why this question is a crux\n\n"
                            "Revised explanation directly addressing H-007.\n\n"
                            "## What would resolve it\n\n"
                            "Controlled red-team bug-insertion benchmark."
                        ),
                    }
                    for q_id in q_ids
                ],
                "experiments": [
                    {
                        "id": x_id,
                        "title": "Controlled bug-insertion test of factored decomposition vs. holistic review",
                        "short_label": "Factored review vs. hidden bugs",
                        "readiness": "designed",
                        "targets": {"tests": ["H-007"], "distinguishes": [], "replicates": []},
                        "compute_estimate": "low",
                        "compute_detail": "~€50 in API inference tokens",
                        "time_estimate": "1-2 weeks",
                        "model_access": "api_only",
                        "experience_level": "beginner_friendly",
                        "summary": "Measure whether factored sub-task checks catch hidden bugs better than matched-budget holistic review.",
                        "rationale": "Revised to include matched control baseline and clear decision rule.",
                        "body_markdown": (
                            "## Question & Prior work\n\nTests `H-007`.\n\n"
                            "## Design & Decision rule\n\nMatched token-budget comparison.\n\n"
                            "| Observed outcome | Interpretation |\n"
                            "| --- | --- |\n"
                            "| Clear positive gain above the prespecified margin | Supports factored review over holistic review (`H-007`). |\n"
                            "| Equivalence within the prespecified margin | Shows parity at equal budget; challenges the added complexity of decomposition. |\n"
                            "| Reversed result below the negative margin | Favours holistic review over factored review at equal budget. |\n"
                            "| Setting-dependent results across task families or judges | Narrows `H-007` to the regimes where decomposition helps. |\n"
                            "| Intervals too wide to separate gain from parity | Leaves the comparison inconclusive; size a larger follow-up. |\n\n"
                            "## Smallest useful pilot\n\n40 coding tasks (~1 day)."
                        ),
                    }
                    for x_id in x_ids
                ],
            }
        if self.role == "generator" and "Research Gap Synthesizer" in system_prompt:
            return {
                "questions": [
                    {
                        "title": "Does breaking a hard task into smaller steps still help when the model tries to hide subtle errors?",
                        "short_label": "Does task decomposition resist hidden errors?",
                        "summary": "An AI can hide a mistake in code. Can reviewers catch it by checking smaller pieces separately?",
                        "cluster": "scalable-oversight",
                        "related_hypotheses": ["H-007"],
                        "gap_source": "unsupported_branch",
                        "rationale": "H-007 currently has zero attached empirical evidence in the graph.",
                        "body_markdown": (
                            "## Why this question is a crux\n\n"
                            "Task decomposition (`H-007`) is a core pillar of scalable oversight, yet no primary study in the map tests whether decomposed sub-tasks remain safe when an untrusted model intentionally hides errors.\n\n"
                            "## What would resolve it\n\n"
                            "An adversarial benchmark comparing end-to-end human review against factored sub-task verification when a strong model inserts subtle bugs."
                        ),
                    }
                ],
                "experiments": [
                    {
                        "title": "Adversarial bug-insertion test of factored task decomposition vs. holistic review",
                        "short_label": "Factored review vs. hidden bugs",
                        "cluster": "scalable-oversight",
                        "readiness": "idea",
                        "targets": {"tests": ["H-007"], "distinguishes": [], "replicates": []},
                        "compute_estimate": "low",
                        "compute_detail": "~€40-€100 in API inference tokens",
                        "time_estimate": "1-2 weeks",
                        "model_access": "api_only",
                        "experience_level": "beginner_friendly",
                        "summary": "Measure whether splitting a multi-file coding task into independent sub-checks catches subtly planted bugs better than reviewing the full solution at once.",
                        "gap_source": "unsupported_branch",
                        "rationale": "Directly provides the first empirical evidence for H-007 at low API cost.",
                        "body_markdown": (
                            "## Question & Prior work\n\n"
                            "Tests `H-007` directly where the map currently has no primary evidence.\n\n"
                            "## Design & Decision rule\n\n"
                            "Compare weak-judge bug detection rate on holistic vs. decomposed code diffs with matched judge token budget.\n\n"
                            "| Observed outcome | Interpretation |\n"
                            "| --- | --- |\n"
                            "| Clear positive gain above the prespecified margin | Supports factored review over holistic review (`H-007`). |\n"
                            "| Equivalence within the prespecified margin | Shows parity at equal budget; challenges the added complexity of decomposition. |\n"
                            "| Reversed result below the negative margin | Favours holistic review over factored review at equal budget. |\n"
                            "| Setting-dependent results across task families or judges | Narrows `H-007` to the regimes where decomposition helps. |\n"
                            "| Intervals too wide to separate gain from parity | Leaves the comparison inconclusive; size a larger follow-up. |\n\n"
                            "## Smallest useful pilot\n\n"
                            "Run 40 coding tasks (~1 day, <€15 API cost) to calibrate bug difficulty."
                        ),
                    }
                ],
            }
        if self.role == "auditor" and "Adversarial Research Auditor" in system_prompt:
            q_ids = re.findall(r'"id":\s*"(Q-\d{3})"', user_prompt)
            x_ids = re.findall(r'"id":\s*"(X-\d{3})"', user_prompt)
            return {
                "summary": "Proposed question and experiment target an unsupported branch (H-007) with concrete baselines.",
                "question_reviews": [
                    {
                        "id": q_id,
                        "verdict": "keep",
                        "auditor_notes": "Sharp, non-redundant question addressing an explicit gap on H-007.",
                    }
                    for q_id in (q_ids or ["Q-004"])
                ],
                "experiment_reviews": [
                    {
                        "id": x_id,
                        "verdict": "keep",
                        "auditor_notes": "Realistic low-cost design with a matched token-budget baseline.",
                    }
                    for x_id in (x_ids or ["X-004"])
                ],
            }
        if self.role == "generator":
            # Pull a real verbatim snippet from the user prompt so the deterministic quote check passes.
            quote = "equal-budget independent critique matched multi-round debate"
            if quote not in user_prompt:
                quote = ""
            return {
                "evidence_type": "empirical_study",
                "baseline_quality": "matched_baseline",
                "replication_status": "single_study",
                "links": [
                    {
                        "target": "H-001",
                        "relation": "challenges",
                        "applicability": "partial",
                        "scope_limit": "Evaluated only on verifiable reasoning benchmarks with AI judges rather than open-ended tasks or human judges.",
                        "design": {"judge_type": "llm", "task_family": "verifiable_reasoning"},
                        "section_anchor": "Abstract",
                        "verbatim_quote": quote,
                        "reported_result": "Adding extra rebuttal rounds did not outperform an equal-budget independent critique on tested reasoning tasks.",
                        "implication": "Challenges whether extra back-and-forth rounds are worth their token cost when judges can inspect a single critique.",
                    },
                    {
                        "target": "H-004",
                        "relation": "supports",
                        "applicability": "partial",
                        "scope_limit": "Evaluated only on verifiable reasoning benchmarks with AI judges rather than open-ended tasks or human judges.",
                        "design": {"judge_type": "llm", "task_family": "verifiable_reasoning"},
                        "section_anchor": "Abstract",
                        "verbatim_quote": quote,
                        "reported_result": "An equal-budget independent critique matched multi-round debate accuracy.",
                        "implication": "Supports independent critique as a strong default baseline under fixed compute.",
                    },
                ],
                "body_markdown": (
                    "## Study design\n\n"
                    "- **Setup:** Controlled comparison of multi-round debate against equal-budget independent critique.\n\n"
                    "## Observation & Limits\n\n"
                    "Results are limited to verifiable reasoning benchmarks and have not yet been independently replicated."
                ),
                "related_work_leads": [
                    {
                        "title": "Measuring Progress on Scalable Oversight for Large Language Models",
                        "citation_hint": "Bowman et al., 2022 (arXiv:2211.03540)",
                        "why_relevant": "Foundational sandwiching benchmark for weak-judge oversight baselines.",
                    }
                ],
            }
        # Adversarial auditor mock
        return {
            "agreement": "agreed_with_caveats",
            "auditor_notes": "The summary matches the abstract accurately, but only tested verifiable reasoning tasks so we do not yet know if it generalizes to open-ended tasks.",
            "citation_issues": [],
            "framing_issues": [],
            "omission_issues": ["Note that long-horizon deceptive settings were not tested."],
            "suggested_revisions": {},
        }


def _make_client(role: str, provider: str, model_name: str, cli_timeout: int, tracker: UsageTracker) -> LLMClient:
    if provider == "mock":
        return MockLLMClient(role, model_name, tracker=tracker)
    if provider == "cli":
        binary = "claude" if (role == "auditor" and model_name == "claude-cli") else "agy"
        return CLILLMClient(binary, model_name, cli_timeout, tracker=tracker)
    if provider == "api":
        if role == "auditor":
            return AnthropicAPIClient(model_name, tracker=tracker)
        return GeminiAPIClient(model_name, tracker=tracker)
    raise ValueError(f"Unsupported provider '{provider}' for role '{role}'.")


def build_clients(config: PipelineConfig, tracker: UsageTracker) -> tuple[LLMClient, LLMClient, LLMClient]:
    """Instantiate (triage_client, generator_client, auditor_client) for the chosen mode."""
    t_prov, g_prov, a_prov = config.resolved_providers()
    return (
        _make_client("triage", t_prov, config.triage_model, config.cli_timeout_seconds, tracker),
        _make_client("generator", g_prov, config.generator_model, config.cli_timeout_seconds, tracker),
        _make_client("auditor", a_prov, config.auditor_model, config.cli_timeout_seconds, tracker),
    )
