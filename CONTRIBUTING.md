# Contribute to the Alignment Map

The map is an AI-assisted research pilot. You can help by checking a finding against its source, pointing to missed work, or clarifying what an experiment would establish.

You don't need to understand the repository, YAML or the maintenance pipeline, and helping once creates no ongoing obligation.

| Contribution | Typical time |
| --- | ---: |
| Flag an incorrect interpretation | 1–3 minutes |
| Suggest a missing paper | 1–3 minutes |
| Confirm or qualify a particular finding | 5–10 minutes |
| Review an entire hypothesis | 20–45 minutes |

## Critical gaps and projects

Each gap and project on the site links to a short GitHub form: suggest a correction or study, say you are working on a project, report that one is already done or flawed, or propose something new. Forms are public. AI compares each suggestion with its source and drafts a change, and a maintainer decides.

The content is in `content/gaps/`, one file per safety claim. Each project's `tags` say who could lead it, what access the full study needs, and the same for a smaller version if the project describes one. `npm run build` checks its structure and links. It also fails if a factual sentence was added or edited without being checked against its source (`content/claims/`). A maintainer runs that check, so you don't need to edit those files.

Rewording a gap is fine on its own. Changing its rating, sources, name or definition also needs a dated entry in `content/history/` that says why. A maintainer can add it.

## Report a finding or suggest a study

1. On a finding, select **Flag finding**. On a question, hypothesis, or experiment, select **Confirm or flag an error**. Local previews provide downloadable templates.
2. Give the record ID and, when available, the finding ID. Include the primary source link and exact section, table, or figure. For a missed study, name the question or hypothesis it bears on and describe the relevant result.
3. State the correction or scope limit, and explain how it changes the interpretation. Include a short quote or describe the relevant comparison when it helps locate the result.
4. Disclose authorship, collaboration, or other relevant interests. Say how you want to be credited in the map (name, handle, ORCID, or anonymous).

You can also use the [finding report](./.github/ISSUE_TEMPLATE/finding.md) or [missing study](./.github/ISSUE_TEMPLATE/missing-study.md) template directly. If you send a patch, refer to the report so reviewers can follow the source and attribution.

## Review and attribution

Maintainers check the cited passage and decide how to incorporate an accepted report. A correction can improve the map while a record remains at Tier 1. Approved human reviewers can verify and lock records. Paper authors can clarify their own work, and an independent reviewer is required to lock a finding about it. A correction to a locked record needs human review. Public credit follows the contributor's preference when recorded.

| Role | Contribution | Authority |
| --- | --- | --- |
| Contributor | Corrects a finding or suggests a paper | None |
| Paper author | Clarifies their own research | Cannot independently verify their own evidence |
| Reviewer | Checks a claim against primary sources | Can verify eligible records when vetted |
| Maintainer | Oversees a research area | Editorial responsibility |

Accepted contributions are acknowledged in the record's provenance section, for example:

```yaml
contributions:
  - date: '2026-12-18'
    credit: Jane Doe (ORCID 0000-0000-0000-0000)   # omit for anonymous
    summary: Clarified the experimental baseline and corrected the interpretation of Figure 4.
    url: https://github.com/OWNER/REPO/issues/12
```

## Edit records locally

Follow the [writing guide](./content/STYLE_GUIDE.md). Preserve finding IDs when correcting existing findings. For a new finding, separate the direction of the result from applicability to the target hypothesis and name the most important limit. Record a publication claim only with source metadata that establishes it.

Run `npm run review` to see which assessments may need a fresh check and `npm run build` to validate the site. See [DESIGN.md](./DESIGN.md) for checks to run when changing the interface.
