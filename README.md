# AI Alignment Map: research gaps, evidence and open problems

Alignment Map is an open research pilot. It takes claims people rely on about AI safety, lists what must be true for each one, shows how strong the public evidence is, and proposes research that could close the gaps. It covers a few claims so far, not all of AI safety.

**Live site:** <https://alignmentmap.org/>

AI did the research and writing, and no person has yet checked every claim against its source. [How this was made](https://alignmentmap.org/method/) explains the ratings, the checks and their limits. Corrections, missing studies and new projects are welcome: every gap and project page links to a short form, and the [contribution guide](./CONTRIBUTING.md) covers the rest.

Alignment Map is run by [Graham Spinks](https://github.com/GR4HAM).

## Quick start (local preview)

```bash
npm install
npm run dev       # http://localhost:4321
npm run review    # list claims, questions and experiments affected by local evidence changes
npm run build     # validate, build dist/ and check generated links
npm run preview   # preview the production static build
```

See [DESIGN.md](./DESIGN.md) for UI conventions, review flags and regression checks.

The tools that search the literature and draft records are kept in a separate private repository. This one holds the published records, the site and the checks every change must pass.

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
- `src/lib/schema.ts` — Zod schemas for all entity types and epistemic trust tiers (`0–3`)
- `src/lib/graph.ts` — Build-time relational graph builder and strict referential + governance validator (`human_locked`, `can_lock`, and author COI enforcement)
- `src/site.config.ts` — Site title and GitHub `owner/repo`
- `content/STYLE_GUIDE.md` — Shared writing rules for human contributors and the drafting and auditing models
- `content/search-terms.yaml` — Related terms per record, used by the site search
- `content/glossary.yaml` — Plain-English definitions for research and site terms

## The earlier research map

The site also holds an evidence-linked map of AI alignment hypotheses, open questions and experiments. It is paused while the project focuses on critical gaps. It stays online at <https://alignmentmap.org/questions/>, but most of its pages are left out of the sitemap and ask search engines not to list them (`src/lib/archived.mjs`).

[Q-001](./content/questions/Q-001.md) asks whether replying to a critique helps an AI judge more than getting a second independent review. The closest study, [E-002](./content/evidence/E-002.md), compares opening arguments with full debate. The formats used different amounts of compute. [X-001](./content/experiments/X-001.md) proposes giving a reply and a second independent critique the same budget and comparing judging accuracy.

Use the reviewed coverage on the question page to see how closely each study matches the question. On the evidence page, open the finding details for exact source anchors and use **Flag finding** to report a correction. See the [contribution guide](./CONTRIBUTING.md) for what to include and how to request credit.

## Deployment and self-hosting

Pushes to `main` automatically validate all records and deploy `dist/` to GitHub Pages via [.github/workflows/deploy.yml](./.github/workflows/deploy.yml). Pull requests run the same validation and report which claims, questions and experiments may need a fresh assessment after evidence changes.

The workflow sets `PUBLIC_GITHUB_REPOSITORY` to the current GitHub owner/repository for contribution links. Set this variable for local builds to preview those links; without it, readers can download a correction template. To self-host a fork, enable **GitHub Pages → Source: GitHub Actions** in repository settings.

## Search engines and visitor counts

The build writes `sitemap-index.xml`, `robots.txt`, `llms.txt` and one JSON file per topic at `/data/<topic>.json`, all from the content. `src/lib/structured-data.ts` describes gap and project pages to search engines. `scripts/check-site.mjs` fails the build if a page is wrongly in or out of the sitemap or lacks a canonical address, its own title or a description.

Visits are counted with Umami. The website ID and domain are in `src/site.config.ts`; a fork should replace both, and the maintainer named there.

## Licence

The code is released under the [MIT licence](./LICENSE). The records in `content/` are released under [CC BY 4.0](./content/LICENSE.md); quoted passages from cited sources remain with their authors.
