# Alignment Map

The site helps someone choose a research question, inspect what the sources establish and find a feasible next experiment. A compelling first screen should work for someone who has never seen a record ID.

## Reading and discovery

- Use short questions for discovery. Keep the precise, scoped question as the reading page title. Show map review, record dates and source publication separately. Reserve AI Cross-Checked for a documented, applicable audit.
- Show finding direction and applicability, the exact source anchor and a scope limit where one is known. Put question-specific coverage beside the closest prior work. Label counts inherited through hypotheses as related source counts. In the graph, support and challenge counts include direct findings only.
- The front page leads with critical gaps: a safety claim, what must be true, which way the evidence points and how much there is, then projects. Keep methodology on the method page.
- `/projects/` lists the same projects by who could run them and the access they need. Each project has its own page with the full text, each condition's page keeps a collapsed copy, and the topic page only lists the titles. Add a status filter only once some projects are more than proposals, and show “disputed” as a flag beside the status.
- The illustration on the open questions page is decorative. The linked diagrams and interactive map come from actual relationships in the graph. Use plain links for each step of the research journey.
- The full network is available in the map. Start with one question and its related hypotheses. A selected record opens a drawer with direct connections. Keep desktop and mobile layouts usable by keyboard and touch.

## Design conventions

- Edit shared typography, spacing, colour and elevation in `src/styles/tokens.css`. The serif stack is for titles and questions. Use the sans stack for controls and prose, and monospace for identifiers. All fonts are local system fallbacks.
- Use ink on light surfaces. Indigo indicates interactive elements and focus. Green and red represent support and challenge. Amber highlights caveats and competing decisions. Always provide text labels. Use neutral metadata and fine rules between results.
- `base.css` covers HTML defaults, `layout.css` handles responsive structure, `components.css` contains reusable elements, and `discovery.css` and `graph.css` cover diagrams and exploration. Use native controls and disclosures. Keep motion short and respect reduced motion.
- Use `src/components/research/` for shared record elements. Change trust labels in `src/lib/trust.ts` and shared display logic in `src/lib/presentation.ts`.
- New metadata lives behind existing disclosures (finding details, provenance, reviewed coverage) unless it materially changes the reader's immediate interpretation. Keep three things distinct: source publication status, map review status, and assessment freshness.
- Render reading pages, experiment proposals and the complete directory in Astro. The search and filters enhance the static pages locally. React is limited to the graph views. Look for an existing component or browser feature before adding a dependency.

## Editorial maintenance

Use [the style guide](./content/STYLE_GUIDE.md) and [contribution guide](./CONTRIBUTING.md). Questions link to claims with `related_hypotheses` and use `reviewed_sources` for explicitly assessed question coverage. Evidence links carry a stable finding ID, direction, applicability and review status. Experiments name the questions they test directly. Derive counts and links in `src/lib/graph.ts`. The Markdown transforms place Current assessment first and link known record IDs in prose.

Homepage and directory search use the same local index. It includes technical phrases from `content/search-terms.yaml`, optional record aliases and source identifiers. Keep search terms out of display copy when the lead reads better without them.

Run `npm run review` for the working tree or `npm run review -- <base-commit>` for a branch. It lists claims, questions and experiments affected by added, updated, moved or removed evidence, including same-day changes. It flags experiments that test affected questions or hypotheses, distinguish affected hypotheses, replicate changed evidence or cite that evidence as prior work. Pull requests run this comparison automatically. Each audit records `ai_audit.content_hash`, a digest of the assessment and its supporting evidence. The maintenance audit command treats a missing or mismatched digest as a stale audit: a `no_change` refresh can preserve a valid audit but never create one. For human-locked assessments the date notice can flag later checks of linked evidence. The date comparison only covers current links.

### Reassessment after evidence changes

Draft and audit the affected assessments, review the proposals, then apply accepted changes to the working tree. Changes to a research status and edits to locked records require a human reviewer. When new evidence affects a locked record, flag the issue and link its findings for the reviewer.

## Checks before publishing

1. Run `npm run build` for schema, governance, graph, internal link and static directory checks. For a project site, also test with `BASE_PATH=/hypothesis-align`.
2. Inspect desktop and narrow phone widths. Search by a technical term, an author, a source identifier and a record ID. Test topic, review and experiment filters. Navigate between questions, evidence and experiments with scripting disabled.
3. Switch between a question and the full map, toggle layers, search across topics and open a connection. Confirm review status, publication metadata and finding feedback links against the underlying Markdown. Check the directory and record pages for overflow.
