# Publication review

Run `python3 -m pipeline.publications` from the repository root to check all current evidence records. The command uses arXiv and OpenAlex metadata and writes `staging/library/publications.md`. It shares the maintenance library lock. Use `--offline` to rebuild the report from cached checks without contacting either service. Evidence records are read from `content/evidence/`.

Online maintenance resolves publication status deterministically at intake before an evidence record is drafted: a single confirmed venue sets `peer_reviewed` with `publication` metadata; a completed lookup with no venue sets `preprint` (or `blog_post` / `unpublished` when the source clearly is one); a failed lookup sets `unknown`. Language models never decide peer-review status, and ambiguous matches are routed to the editorial digest. Scheduled runs revisit unresolved (`unknown`) records and recent preprints about once a month, and older preprints about once a quarter. Recent evidence has a source year in the current or previous calendar year. Failed searches can retry after seven days. The report records incomplete lookups and includes arXiv journal references as leads. It uses the pipeline's existing OpenAlex configuration and makes zero model calls.

A venue match can come from a DOI linked from the source or arXiv, the source's venue URL, or matching title and authors in journal or proceedings metadata. A preprint record alone cannot verify a publication. Partial matches and competing venues need further checks. A search with no match leaves the current status in place. The report links to candidate pages so reviewers can verify identity, publication venue, and review status independently.

After verification, a reviewer can add the metadata to the evidence frontmatter:

```yaml
publication_status: peer_reviewed
publication:
  venue: Proceedings of the Example Conference
  year: 2026
  url: https://proceedings.example.org/2026/paper
  checked: "2026-12-18"
  doi: 10.1234/example
```

The DOI is optional. Record `checked` on the day the venue is verified. For a human-locked record, route the proposal to its reviewer. Retain the assessed source URL, arXiv ID and recorded coverage version. On detected publication, compare the assessed version with the published version and re-run extraction and audit if methods, quotations or reported results differ materially. The report identifies linked hypotheses for that review. Reviewers apply any changes to evidence, its links or assessments.

## Ongoing literature search coverage

Weekly discovery rotates targeted arXiv and OpenAlex searches across all questions and the in-scope experiments. Coverage comes from logged successes for the current search terms. The latest successful date summarises those logs. Failed and unrun provider queries remain visible as gaps. These checks cover targeted search metadata. Study-level review and applicability judgements use their own evidence records.

Weekly maintenance stages `search_coverage` updates for unlocked questions. To stage updates from cached logs on demand, run `python3 -m pipeline.maintenance search-coverage`. Add `--ids Q-008` to select a question or `--dry-run` to list planned updates. Maintenance can update an untouched draft based on the current record. It skips human-locked records and drafts with stale bases or manual edits. Inspect the proposal with `python3 -m pipeline.apply_review Q-008`. After reviewing the full diff, run `python3 -m pipeline.apply_review Q-008 --apply` to write the selected draft to the local working tree.

Maintenance flags missing searches, incomplete provider coverage and successful queries older than 90 days. Once per calendar quarter it reminds reviewers to benchmark retrieval against independently chosen studies and decisive passages, including studies outside the current graph.
