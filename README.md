# Alignment Map: Critical gaps in AI safety

Alignment Map is an open research pilot. It takes claims people rely on about AI safety, lists what must be true for each one, shows how strong the public evidence is, and proposes research that could close the gaps. It covers a few claims so far, not all of AI safety.

The site also holds an evidence-linked map of AI alignment hypotheses, open questions and experiments.

**Live site:** <https://alignmentmap.org/>

The map uses AI-assisted literature review and independent auditing, with transparent source references and opportunities for human verification. Its coverage is incomplete, and its assessments are open to correction. Each record links to the source material and shows which checks are documented: whether the source was peer reviewed, who has checked the map's interpretation, and whether the assessment accounts for the current linked evidence.

## Follow one question

[Q-001](./content/questions/Q-001.md) asks whether replying to a critique helps an AI judge more than getting a second independent review. The closest study, [E-002](./content/evidence/E-002.md), compares opening arguments with full debate. The formats used different amounts of compute. [X-001](./content/experiments/X-001.md) proposes giving a reply and a second independent critique the same budget and comparing judging accuracy.

Use the reviewed coverage on the question page to see how closely each study matches the question. On the evidence page, open the finding details for exact source anchors and use **Flag finding** to report a correction. See the [contribution guide](./CONTRIBUTING.md) for what to include and how to request credit.

## Quick start (local preview)

```bash
npm install
npm run dev       # http://localhost:4321
npm run review    # list claims, questions and experiments affected by local evidence changes
npm run build     # validate, build dist/ and check generated links
npm run preview   # preview the production static build
```

See [DESIGN.md](./DESIGN.md) for UI conventions, review flags and regression checks.

The hypothesis map is paused while the project focuses on critical gaps. For its literature intake, see the [maintenance guide](./pipeline/README.md).
Run `python3 -m pipeline.maintenance weekly --offline` to check the local index without model calls.

## Repository structure

- `content/` — Published records (the Git-backed database):
  - `content/gaps/<topic>.json` — One safety claim per file: what must be true, the evidence, the critical gaps and proposed projects. These make up the front page. Each condition also has its own page and preview image at `/gaps/<topic>/<condition id>/`, so changing an id breaks links people have shared. Its `question` is the heading and search title of that page, and a yes must mean the condition holds. Each project has a page at `/projects/<topic>/<project id>/`.
  - `content/claims/<topic>.json` — What each factual sentence on a gap page was checked against: the source, its version, an exact quote and the date. The build fails if a sentence is added or edited without a new check.
  - `content/history/<topic>.json` — Dated reasons for every change to a condition's rating, sources, name or definition. Published entries are only added to, never edited. The build fails if a change has no entry. The format is explained in `scripts/history.mjs`.
  - `content/hypotheses/H-xxx.md`
  - `content/evidence/E-xxx.md`
  - `content/experiments/X-xxx.md`
  - `content/questions/Q-xxx.md`
  - `content/contributors.yaml` — Vetted reviewers (`can_lock: true`) and contributor attribution
- `staging/` — Agent-writable zone (excluded from static site builds)
- `src/lib/schema.ts` — Zod schemas for all entity types and epistemic trust tiers (`0–3`)
- `src/lib/graph.ts` — Build-time relational graph builder and strict referential + governance validator (`human_locked`, `can_lock`, and author COI enforcement)
- `src/site.config.ts` — Site title and GitHub `owner/repo`
- `content/STYLE_GUIDE.md` — Shared writing rules for human contributors and the literature pipeline's drafting and auditing models
- `content/glossary.yaml` — Plain-English definitions for research and site terms

## Deployment and self-hosting

Pushes to `main` automatically validate all records and deploy `dist/` to GitHub Pages via [.github/workflows/deploy.yml](./.github/workflows/deploy.yml). Pull requests run the same validation and report which claims, questions and experiments may need a fresh assessment after evidence changes.

The workflow sets `PUBLIC_GITHUB_REPOSITORY` to the current GitHub owner/repository for contribution links. Set this variable for local builds to preview those links; without it, readers can download a correction template. To self-host a fork, enable **GitHub Pages → Source: GitHub Actions** in repository settings.

## Search engines and visitor counts

The build writes `sitemap-index.xml`, `robots.txt`, `llms.txt` and one JSON file per topic at `/data/<topic>.json`, all from the content. `src/lib/structured-data.ts` describes gap and project pages to search engines. `scripts/check-site.mjs` fails the build if a page is missing from the sitemap or lacks a canonical address, its own title or a description.

Visits are counted with Umami. The website ID and domain are in `src/site.config.ts`; a fork should replace both.

## Licence

The code is released under the [MIT licence](./LICENSE). The records in `content/` are released under [CC BY 4.0](./content/LICENSE.md); quoted passages from cited sources remain with their authors.
