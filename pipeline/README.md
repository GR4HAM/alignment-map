# Literature maintenance

**Paused since December 2026.** This pipeline covers the hypothesis map, not the critical gaps in `content/gaps/`. Don't schedule it for now.

The scheduled workflow runs targeted discovery for every open question. Automated extraction and synthesis focus on scalable oversight and mechanistic interpretability. It writes to the ignored `staging/library/` directory. Only an explicit editorial action changes `content/`. The older one-off workflow is documented below.

## First run

Use Python 3.10+ with PyYAML, SQLite with FTS5 and JSON functions, and Poppler's `pdftotext`. Run from the repository root.

```bash
# Download published sources and the independent checklist. Reuse unchanged copies.
python3 -m pipeline.backfill
python3 -m pipeline.backfill --reading-list
python3 -m pipeline.verify_library
python3 -m pipeline.benchmark

# Discover metadata, including the backfill queue, without sending papers to models.
python3 -m pipeline.maintenance weekly --index-only --backfill

# Screen and extract from the queue, then prepare comparisons and a digest.
python3 -m pipeline.maintenance weekly --queue-only --provider cli
```

The two maintenance commands can be combined as `python3 -m pipeline.maintenance weekly --backfill`. Use `--offline` for a local search report without models or network requests. `--queue-only` skips discovery but still allows downloads and model calls. All maintenance modes use the same local queue and exclusive lock. Keep one working copy for recurring runs.

## What runs when

- **Daily** scans the inbox, feeds, lab indexes and recent arXiv updates. It screens and retrieves selected papers, extracts findings and retries failures. Broad searches start with seven days plus a two-day overlap. A long result set resumes from a saved page. Feed history depends on what the publisher exposes.
- **Weekly** includes daily work. It checks published arXiv versions, rotates [record-specific searches](searches.yaml), follows references and citations for 12 seeds, checks the closest prior studies, runs scheduled publication rechecks and syncs `search_coverage` onto non-locked question pages when logged search coverage changes. The weekly run can use audited evidence drafts immediately if the published base, archived source and draft are unchanged. Up to three new or changed designs get 3–5 additional search phrases per run. Short variants rotate through arXiv and OpenAlex. The local search combines section matches with a separate paper index that gives more weight to titles and abstracts. It reserves space for studies missing from the graph, then retrieves relevant sections, tables, abstracts and verified quotations from linked evidence.
- **Monthly** work runs on the first online weekly search each month or with `monthly`. It retries incomplete fetches, runs the retrieval benchmark and flags gaps against the [review checklist](discovery.py). Explicit editorial dismissals remain in force. Inspect the digest and run `python3 -m pipeline.verify_library` to check retrieval against known examples. Evaluate recall separately with independently chosen papers.

### Publication cadence

- **Intake:** Resolve `publication_status` deterministically via OpenAlex, arXiv and DOI metadata (`pipeline/publications.py`) before drafting an evidence record. A single confirmed venue sets `peer_reviewed` plus `publication` metadata; a completed lookup with no venue sets `preprint` (or `blog_post` / `unpublished` when the source clearly is one); a failed lookup sets `unknown`. Language models never decide peer-review status. Ambiguous matches stay non-peer-reviewed and are routed to the editorial digest.
- **Monthly:** Recheck unresolved (`unknown`) records and recent preprints (source year in the current or previous calendar year).
- **Quarterly:** Recheck older preprints.
- **On detected publication:** Compare the assessed version with the published version and re-run extraction and audit if they differ materially. See [PUBLICATIONS.md](PUBLICATIONS.md) for the standalone report command.

### Weekly editorial budget

Target **75 minutes per week** across five fixed allocations:

- **30 minutes:** New evidence and material corrections
- **20 minutes:** Changed assessments
- **10 minutes:** Flagged metadata and coverage issues
- **10 minutes:** Community contributions
- **5 minutes:** Pipeline health

When editorial capacity is exhausted, slow publication and retain candidates in staging.

For citation pagination set `OPENALEX_API_KEY` where needed. See [OpenAlex pagination](https://developers.openalex.org/guides/page-through-results). Failed searches appear in reports. A candidate is a lead. An abstract alone cannot establish that an experiment has already been done. Even a successful search cannot establish novelty.

## Queue and review commands

The private archive retains every discovered candidate. The active queue defaults to 48 (`--active-limit`). It has slots for the backfill, reading list and inbox, question and experiment matches, retries, lab work, other hypotheses and exploration. Deferred metadata remains searchable by the scheduler. A machine dismissal is reconsidered when the source changes or a relevant research profile changes, including a revised design or query. The calendar alone never resets triage.

```bash
# Cadence and intake
python3 -m pipeline.maintenance daily
python3 -m pipeline.maintenance weekly
python3 -m pipeline.maintenance weekly --offline --review-minutes 25

# Explicit research actions
python3 -m pipeline.maintenance refresh --ids X-001 X-002 Q-014
python3 -m pipeline.maintenance discover-gaps --cluster scalable-oversight
python3 -m pipeline.maintenance propose-hypotheses --min-signals 2

# Audit provenance and search coverage sync
python3 -m pipeline.maintenance audit --missing --dry-run
python3 -m pipeline.maintenance audit --missing
python3 -m pipeline.maintenance audit --ids H-001 Q-001
python3 -m pipeline.maintenance search-coverage --dry-run
python3 -m pipeline.maintenance search-coverage
```

`refresh` uses current local evidence and the latest external leads. Run weekly discovery first to update the search. New experiment proposals require an external check. If the check is unavailable or suggests a direct replication, the experiment needs human review. Review time is additive per ISO week. The report shows only minutes that you record.

`audit --missing` lists non-locked records that lack a current successful `ai_audit` (`agreed` or `agreed_with_caveats` with a `content_hash` matching the current assessment text and supporting evidence links). Without `--dry-run`, it submits the current text to the auditor through the staged-review flow: records that pass keep their text intact with a fresh `ai_audit`, and records that fail get proposed corrections staged for review. A `no_change` refresh verdict may preserve an existing hash-matching audit, but can never create one; unaudited or stale records always go to the auditor. `search-coverage` stages concise `search_coverage` metadata from logged targeted searches when the summary changes. Review it with `python3 -m pipeline.apply_review Q-001` before using `--apply`. It preserves pending editorial changes and skips locked, stale or manually edited drafts. The weekly workflow uses the same staging path.

Evidence re-audits verify the archived bytes before submitting any text. A legacy record without coverage receives a source checksum with its reviewed draft. Missing text, an abstract alone or a changed source version requires backfill or re-extraction. An accepted historical review alone cannot restore the public badge. The static build recalculates the same digest as the pipeline from the current record and supporting links, including deletions. A search-log change alone does not invalidate the scientific assessment.

## Readability review

The [writing guide](../content/STYLE_GUIDE.md) applies to both drafting and review. A separate auditor call must explain what the introduction says, why it matters and what the reader learns. Missing answers or an unclear introduction block promotion even when the science passes. The editor sees the title, short label and lead without the technical body. For evidence it also checks accuracy against the combined findings, and keeps the published title intact.

Discovery allows one rewrite and a second review for questions and experiments. Hypotheses that need work stay in staging. Evidence gets a summary after the section checks, with one rewrite and recheck if needed. The scheduled worker counts these calls against the existing budget and caches the responses. Prior-work comparisons also use the guide during drafting and verification. When a paper correction changes a title or lead, the copy editor runs a separate readability check on the proposed introduction. An unresolved edit stays out of the draft and appears in the review report.

## Supervision with Astra or Opus

Run `python3 -m pipeline.maintenance supervise` to review the next unresolved source. The pipeline constructs the instructions and launches [Codex in non-interactive mode](https://developers.openai.com/codex/noninteractive/) with `codex exec --model gpt-6-astra`. Install the Codex CLI, sign in with ChatGPT and verify `codex login status` under the account that will run maintenance. There is no model fallback.

Add `--reviewer claude` to use Claude Opus 5.5 (`claude -p --model claude-opus-5-5`) through your Claude login instead, for example when Codex credits run out. The prompt, schema and checks are the same, and tools, plugins and project settings are disabled. Papers already reviewed by either model are skipped while their inputs are unchanged. Name a paper with `--papers` to get a second opinion from the other model.

```bash
# Preview the next five reviews without calling Codex
python3 -m pipeline.maintenance supervise --backfill --items 5 --offline

# Use Claude Opus 5.5 instead of Codex
python3 -m pipeline.maintenance supervise --backfill --items 5 --reviewer claude

# Review one specified archived evidence record
python3 -m pipeline.maintenance supervise --papers E-006

# Review up to five sources, skipping cached reviews
python3 -m pipeline.maintenance supervise --backfill --items 5

# Automatically send up to two exceptions to Astra after weekly intake
python3 -m pipeline.maintenance weekly --supervise 2
```

For the optional weekly systemd timer, set `HA_WEEKLY_SUPERVISE=2` in `~/.config/hypothesis-align.env` to enable two sessions per weekly run. The default is zero. Set it back to zero to disable the step. An explicit `--supervise N` takes precedence. The timer uses Codex unless you add `--reviewer claude` to the service command. The daily timer never uses that environment setting. Offline and index-only runs never launch a reviewer.

Standalone supervision defaults to one new session. It prioritizes held drafts, partial sources and locked advisories. With `--backfill` it then works through archived published sources and the reading list. Named `--papers` take precedence. Each session counts as one slot toward `--calls`. It can consume substantial Codex or Claude subscription quota. Internal reviewer tokens and costs are outside the Gemini and Anthropic API estimates.

The worker sends the extracted article sections, available draft and audit, published evidence and related research records through stdin. It runs in a temporary directory with read-only sandboxing, shell tools, apps, plugins and web search disabled. Inputs over 500,000 UTF-8 bytes require manual review. Text extraction does not establish that figures or missing supplements were checked.

Read the linked reports in `staging/library/supervision/`. Each report gives suggested corrections, source anchors, outstanding questions and any pipeline recommendation. The worker checks record IDs and matches quotations against their cited sections. Invalid structured reviews go into `supervision/rejected/` and remain retryable. Successful reports are cached by model, schema and input. The reviewer cannot clear an audit veto, change a research status, mark human verification, apply a draft or publish. Review these recommendations separately from the audited drafts in `review/`.

## Draft edits from reviews

`pipeline.revise` turns the findings in `supervision/` into small draft edits, one model call per record. Because the findings are already verified against the full paper, it defaults to lighter copy-editing models (`gpt-6-sol` for Codex, `claude-sonnet-5-5` for Claude; pass `--model` to override). It merges overlapping findings, ranks the edits and skips those that would not change what a reader concludes. It never writes to `content/`.

```bash
# List the records with open findings, then draft edits for them
python3 -m pipeline.revise --offline
python3 -m pipeline.revise --reviewer claude

# Read staging/library/revisions/report.md, then adjust a record without a model call
python3 -m pipeline.revise E-007 --drop 3 --take 5

# Show the diff, then accept it
python3 -m pipeline.apply_review E-007
python3 -m pipeline.apply_review E-007 --apply
```

The report lists your decisions first. Changes to an evidence relation or baseline label, a hypothesis's decision or scope, and additions to an experiment's design stay out of the draft until you `--take` them. Other edits are included unless you `--drop` them. An edit is refused if its old text is not in the record, or if it contains a number, quotation or record ID that is absent from the inputs. These checks do not establish that the wording is right, so read the edits. Human-locked records get advice only. Research status is never changed. Applying a draft marks its findings as handled, including any you dropped. Edits you left out stay in the report, and you can still `--take` them. If any of a record's optional edits are still undecided after you apply its draft, new findings for that record wait until you take or drop them.

Findings about a paper without a published record wait until that paper is extracted. Editing a record changes the input of its paper review, so `supervise --backfill` will review the paper again. Use `--papers` to choose new ones.

## Extraction and scientific checks

Selective extraction keeps results, experiments, ablations, limitations, cost accounting and other protected passages. For longer papers the triage model can add sections using headings, previews, methods and research designs. If mandatory sections already require all the batches, the worker uses exhaustive mode directly. A malformed selection falls back to exhaustive review. The auditor can request any section from the complete index. Larger requests are split into bounded batches, with any veto preserved. Evidence records distinguish selective checks from exhaustive checks and show skipped IDs.

An unverified quotation, unsupported scientific interpretation or auditor veto triggers at most one repair and independent re-audit per batch. A remaining issue holds the paper. Selective mode stops at that point. Exhaustive mode continues through the paper for diagnosis. Minor editorial issues appear in the audit notes. Missing sections or source warnings remain visible separately and prevent automatic staging for approval.

```bash
# Controlled comparison on a published source. Both passes may use the model allowance.
python3 -m pipeline.maintenance daily --queue-only --papers E-006 --extraction selective
python3 -m pipeline.maintenance daily --queue-only --papers E-006 --extraction exhaustive
python3 -m pipeline.benchmark
```

The [benchmark](benchmark.yaml) tests 31 source and result combinations at the comparison model input. It reports whether the expected source and all required text markers reach the same excerpt. It also checks numerical misquotes and compares finding IDs and request counts when both modes have processed the same source hash. Review differences manually, since different quotations can support the same finding. The 18 known and five reserve cases have been used during development. The eight `unlinked` cases temporarily hide their graph records, so those results must come from the local source index. The test returns a nonzero exit code for a numerical misquote or fewer than 95% of expected passages. The unlinked cases exposed misses and informed the ranking, so keep future evaluation papers independent. Retrieval alone does not establish that the comparison model interpreted the passages correctly.

## Costs and privacy

Maintenance defaults to authenticated `agy` and `claude` CLIs. The clients send source text and relevant project records to model providers. `--provider hybrid` uses the Anthropic API for auditing. `--provider api` uses Gemini and Anthropic API credentials. Verify the configured model names and prices before a paid run.

The defaults are `--items 8 --calls 48 --euros 20 --usd-to-eur 1`. Items limit intake candidates per run. Calls limit uncached model requests, with part of the allowance reserved for weekly synthesis. CLI retries can increase provider call counts. The monthly API estimate uses reported token usage and configured rates. Subscription fees, external calls and billing differences are outside the estimate. Set billing limits with the provider. Unfinished work resumes from saved responses. Check how fast the backlog is growing before choosing a cadence.

## Review and apply

1. Read the newest `staging/library/weekly-*.md`. Check the backlog, incomplete documents, citation gaps, conflicting results, model usage and status recommendations. Compare actual review time with the 75-minute weekly target.
2. Check `backfill.json` and `reading-list.json` for coverage and unmatched old quotes. Retrieved text can still omit images or supplements. Section checks cover extracted text. Human verification remains a separate decision. Inspect flagged figures in the primary source. Held extractions are in `held/` for manual review.
3. Inspect drafts in `review/`. For example, if both drafts exist, run the following commands after checking sources, quotations, links and any proposed removal of findings. Include new supporting evidence in the same selection as its dependent assessments.

```bash
python3 -m pipeline.apply_review E-006 X-002
# Only after inspecting the diff
python3 -m pipeline.apply_review E-006 X-002 --apply
npm run build
git diff -- content/
```

The apply command checks the selected drafts before local writes. Manually edited drafts need manual reconciliation. Changes to research status and human-locked records stay with reviewers. The build checks schemas, graph links and governance. Resolve failures before committing. No maintenance command publishes, pushes or opens a PR automatically.

The private SQLite file stores archived bytes, parsed versions, search checkpoints, drafts' checksums, usage and model responses. Keep it private and backed up. Rebuild the search index with `python3 -m pipeline.backfill --offline --rebuild-index`. Use `--offline --reparse` to rerun parsing, or `--force --ids E-006` to fetch an individual published source again. A filtered backfill writes a filtered report.

## Optional systemd user timers

Check the working directory and Python path in [the service](systemd/hypothesis-align@.service) first. The example uses the CLI subscriptions and reads optional environment variables from `~/.config/hypothesis-align.env`. Keep that file private. Enable the weekly timer alone for Sunday intake and review. The daily timer adds Monday through Saturday intake. Both run at 06:00 local time while the user manager is active and catch up after downtime.

```bash
mkdir -p ~/.config/systemd/user
cp pipeline/systemd/hypothesis-align* ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now hypothesis-align-weekly.timer
# Optional extra intake
systemctl --user enable --now hypothesis-align-daily.timer
systemctl --user list-timers 'hypothesis-align*'
journalctl --user -u hypothesis-align@weekly.service
```

Disable with `systemctl --user disable --now hypothesis-align-{daily,weekly}.timer`. Review the digest even after a successful service exit because individual providers may have failed.

## Compatibility commands

Use `pipeline.maintenance` for new jobs. Ordinary `pipeline.run` intake, standalone `--discover-only`, `--propose-hypotheses-only` and explicit `--refresh-assessments --refresh-ids` route to the maintenance worker. Specialized legacy commands remain available for mock fixtures, source filters, framing, Git-diff refresh, provider overrides and publishing. They retain their original proposal directories and do not share the maintenance budget. Do not schedule both.

### Requirements

- Python 3.10+ with `pyyaml` (zero other third-party dependencies).
- Either:
  - **Hybrid mode (`--provider hybrid`, default)**: local `agy` CLI (Gemini) for triage + generation, and **Anthropic API** (`ANTHROPIC_API_KEY`) for the adversarial auditor, **or**
  - **CLI mode (`--provider cli`)**: local `agy` and `claude` CLIs authenticated on your machine, **or**
  - **API mode (`--provider api`)**: `GEMINI_API_KEY` and `ANTHROPIC_API_KEY` set in your environment, **or**
  - **Offline dry-run (`--mock`)**: runs the full pipeline without any network or LLM calls.

### Commands

```bash
# 1. Run unit tests (verifies human_locked blocks, quote checks, COI rules, and end-to-end mock flow)
python3 -m unittest discover -s pipeline/tests -v

# 2. Offline end-to-end dry run (writes staged proposal + digest without touching content/)
python3 -m pipeline.run --mock

# 3. Process only URLs/arXiv IDs placed in staging/intake/inbox.txt (using local CLIs)
python3 -m pipeline.run --provider cli --inbox-only

# 4. One-off run for a GitHub remote only, with explicit promotion and publication
python3 -m pipeline.run --provider api --promote --open-pr
```

### Guardrails enforced before any write

1. **Hard `human_locked` block:** Raises `HumanLockViolation` if an agent ever tries to overwrite a Tier 2/3 file or any file containing a `human_locked: true` edge.
2. **Conflict routing:** If a new paper challenges or limits a human-locked Hypothesis, the locked Hypothesis is **never edited**; instead, the new paper is added as a separate `Tier 1 (AI Cross-Checked)` Evidence node and flagged in the weekly digest with the Hypothesis maintainer(s) to ping.
3. **Verbatim quote verification:** Every `verbatim_quote` must appear verbatim (case/whitespace-normalized) inside the fetched source text.
4. **Style guide injection:** Both Generator and Adversarial Auditor load `content/STYLE_GUIDE.md` directly so summaries and second-AI notes follow plain-English Inverted Pyramid rules.
