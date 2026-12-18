# Writing & Editorial Style Guide

This guide defines the writing rules for **both human contributors and the literature pipeline's language models**, which draft records and audit them. The pipeline loads this file into its prompts, so every new record follows the same standards.

---

## 1. Core Principle: The Inverted Pyramid

Write for **two readers at once**: a curious general reader or researcher from another field at the top, and an alignment specialist deeper down.

Write a short, self-contained introduction. Use `decision_summary` for a hypothesis and `summary` for every other record. Aim for two or three short sentences. Write the title and short label in everyday language too. Keep published paper titles exactly as cited, even if technical.

1. Start with a concrete situation. Say who does what. If a judge is another AI, say so.
2. Name the main comparison or uncertainty and why someone cares. When useful, give a familiar example.
3. Say what the result would change, or what researchers found and where it may stop applying. Keep the scope, direction, confidence and key conditions intact.

A separate editor must be able to explain **what is being investigated, why it matters and what we learn** from the introduction alone. Request revision if any answer requires guessing or reading further. Apply the same standard to the opening paragraph and visible prior-work comparison. An unexplained term still needs rewriting even if the glossary defines it.

Keep identifiers, specialist terms, benchmarks, model names, statistical details, verbatim quotations and the full list of controls in the technical sections. Preserve enough detail there for researchers to assess the claim. Avoid converting a proposal into a result, a theory into an observation or a failure to detect a difference into proof of equality.

---

## 2. Rules by Record Type

### Hypotheses (`content/hypotheses/H-xxx.md`)
- **`title`**: A specific, testable claim (1 sentence, no vague slogans).
- **`short_label`**: Max 60 characters; readable at a glance inside a graph card.
- **`decision_summary`**: A short explanation answering *"What practical choice changes depending on whether this is true?"*
- **Body sections**:
  1. `## Decision affected` — Plain-English explanation of the real choice at stake.
  2. `## Scope and dependencies` — What assumptions are required and what this claim does *not* cover.
  3. `## Current assessment` — Balanced summary of what the linked evidence currently shows and where gaps remain. Never overclaim beyond the cited papers. Flag obvious evidence concentration (shared benchmark, dataset, judge, or model family) in one sentence. Write "no independent replication identified" rather than "not independently replicated" unless replication was actually searched for and absent.
  4. `## What would change the assessment` — End every hypothesis with bold-labelled paragraphs (**Would strengthen the claim:**, **Would weaken the claim:**, **Relevant experiment:**), without duplicating numerical thresholds kept in experiment records.

**Before** — “Does process supervision improve verifiability relative to outcome supervision?”

**After** — “An AI can get the right answer for the wrong reasons. Is it worth paying reviewers to check each step of its reasoning, or is grading the final answer enough?”

### Evidence (`content/evidence/E-xxx.md`)
- **`summary`** gives the main finding and its most important limitation across the reviewed sections. For theory, name the assumptions behind the prediction.
- Every link in `links:` must anchor to a **specific section, table, or figure** (`section_anchor`), and for new links record:
  - `relation`: `supports | challenges | inconclusive` (`indirect` and `limits_scope` are legacy values retained only for existing records)
  - `applicability`: `direct | partial | proxy | background`
  - `scope_limit`: required whenever `applicability` is not `direct`, stating in plain English how the study differs from the full claim (for example: AI rather than human judges, training-time rather than inference-time intervention, unequal budgets, verifiable rather than open-ended tasks, laboratory rather than deployment conditions, or statistical non-significance rather than demonstrated equivalence)
  - `design`: optional map of strings (`benchmark`, `judge_type`, `task_family`) included only when stated in the source
- Record **factual methodology tags** rather than subjective quality grades:
  - `publication_status`: `peer_reviewed | preprint | blog_post | unpublished | unknown` — resolved deterministically from OpenAlex, arXiv, or DOI metadata before drafting (never guessed by a language model); `peer_reviewed` requires `publication` metadata (`venue`, `year`, `url`, `checked`, optional `doi`)
  - `baseline_quality`: `matched_baseline` (e.g., equal compute/budget) | `basic_baseline` | `no_baseline` | `not_applicable` | `unknown`
  - `replication_status`: `independently_replicated | single_study | not_applicable`
- **`reported_result`**: Plain-English statement of what the study observed (distinguish a null result from proof of no effect).
- **`implication`**: 1–2 plain-English sentences explaining *why* this result supports, challenges, or narrows the target hypothesis.
- **`verbatim_quote`**: Exact substring copied from the primary source when available (checked word for word against the source by the pipeline's quote guardrail).
- **Body sections**: `## Study design` (models, tasks, baselines) and `## Observation & Limits` (confounds, generalization limits).

**Before** — “No significant gain from multi-turn rebuttals in the ablation.”

**After** — “An AI judged answers to coding and logic problems. Researchers saw no clear drop in its performance when they stopped the debate after the opening arguments. They didn’t compare the two approaches at the same cost.”

### Open Questions (`content/questions/Q-xxx.md`)
- **`title`**: A sharp, answerable question that sits directly at the crux between two or more hypotheses (or a major gap in one hypothesis).
- **`summary`** sets up the problem and explains how resolving it would guide a decision.
- **Body sections**: `## Why this question matters` (plain English) and `## What would resolve it` (concrete observable outcome).

**Before** — “Does anti-sycophancy steering induce rigidity?”

**After** — “An AI might abandon a correct answer when a user disagrees. Can we teach it to resist that pressure while still accepting corrections when it’s wrong?”

### Experiment Proposals (`content/experiments/X-xxx.md`)
- **`summary`**: Explain the main comparison and why the outcome matters. Leave the other controls for the design section.
- **`readiness`**: Keep design maturity (`idea | designed | ready_to_run | piloted`) separate from `status` (which records whether anyone has run the experiment).
- Always state a **baseline**, an **intervention**, a **decision rule** (what result favours which hypothesis), and a **smallest useful pilot** (low-cost sanity check).
- Include a small Markdown **outcome table** (`Observed outcome | Interpretation`) covering five cases:
  1. a clear positive result,
  2. equivalence within a prespecified margin,
  3. a reversed result,
  4. setting-dependent results, and
  5. intervals too wide to separate gain from parity.
- Use `unknown` for compute, time, or access estimates rather than guessing.

**Before** — “Compare a judge alone, one-round critique, multi-round debate and an equal-budget verification baseline.”

**After** — “Imagine asking a less capable AI to check a difficult maths solution. Would it judge the solution more accurately after reading two independent reviews from stronger AIs, or after reading one review and a reply challenging it? This experiment compares the two approaches at the same cost.”

### Second AI Reviewer Notes (`ai_audit.auditor_notes`)
- Write 1–2 plain-English sentences highlighting the single most important caveat, limitation, or missing baseline.
- **Bad (too jargony):** *"Supported on extractive reading comprehension and structured QA; generalization to open-ended, non-verifiable tasks remains unestablished."*
- **Good (plain English):** *"So far this has only been tested on reading-comprehension and short Q&A tasks where the answer can be quoted directly from a text; we do not yet know if it works on open-ended problems."*

---

## 3. Epistemic Neutrality & Tone

- Separate **what the paper found** from **how strongly it generalizes**.
- Do not use numeric confidence percentages (e.g., "75% likely") or popularity rankings.
- When credible reviewers disagree, represent both interpretations fairly in `disputed_positions` (`Tier 3`) alongside what observation would settle the disagreement.
