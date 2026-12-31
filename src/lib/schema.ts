import { z } from 'zod';

export const hypothesisIdSchema = z.string().regex(/^H-\d{3}$/, 'Expected Hypothesis ID like H-001');
export const evidenceIdSchema = z.string().regex(/^E-\d{3}$/, 'Expected Evidence ID like E-001');
export const experimentIdSchema = z.string().regex(/^X-\d{3}$/, 'Expected Experiment ID like X-001');
export const questionIdSchema = z.string().regex(/^Q-\d{3}$/, 'Expected Open Question ID like Q-001');
export const isoDateSchema = z.string().regex(/^\d{4}-\d{2}-\d{2}$/, 'Expected YYYY-MM-DD date');

export const trustTierSchema = z.union([z.literal(0), z.literal(1), z.literal(2), z.literal(3)]);
export type TrustTier = z.infer<typeof trustTierSchema>;

export { TRUST_TIER_META } from './trust';

export const aiAuditSchema = z.object({
  generator: z.string(),
  auditor: z.string(),
  agreement: z.enum(['agreed', 'agreed_with_caveats', 'disagreed']),
  last_run: isoDateSchema,
  auditor_notes: z.string().optional(),
  scope: z.enum(['selected_excerpts', 'linked_findings']).optional(),
  // sha256 of the audited assessment and its supporting evidence; a mismatch means the audit is stale.
  content_hash: z.string().regex(/^[0-9a-f]{64}$/).optional(),
});

export const contributorSchema = z.object({
  id: z.string().min(2),
  display_name: z.string().min(1),
  role: z.enum(['founder', 'contributor', 'reviewer', 'maintainer']),
  can_lock: z.boolean(),
  affiliation: z.string().optional(),
  profile_url: z.string().url().optional(),
  coi_note: z.string().optional(),
});

export const contributorsFileSchema = z.object({
  contributors: z.array(contributorSchema),
});

export type Contributor = z.infer<typeof contributorSchema>;

export const glossaryTermSchema = z.object({
  term: z.string().min(2),
  category: z.enum(['research', 'site']),
  definition: z.string().min(5),
});

export const glossaryFileSchema = z.object({
  terms: z.array(glossaryTermSchema),
});

export type GlossaryTerm = z.infer<typeof glossaryTermSchema>;

export const hypothesisRelationTypeSchema = z.enum([
  'depends_on',
  'refines',
  'conflicts_with',
  'competes_for_decision',
]);
export type HypothesisRelationType = z.infer<typeof hypothesisRelationTypeSchema>;

export const evidenceRelationTypeSchema = z.enum([
  'supports',
  'challenges',
  'limits_scope',
  'inconclusive',
  'indirect',
]);
export type EvidenceRelationType = z.infer<typeof evidenceRelationTypeSchema>;

// How closely a study tests the linked claim. Direction (relation) and applicability are separate.
export const applicabilitySchema = z.enum(['direct', 'partial', 'proxy', 'background']);
export type Applicability = z.infer<typeof applicabilitySchema>;
const aliasesSchema = z.array(z.string().min(2)).max(8).default([]);
// Acknowledged outside help (a correction, a missed study). Credit follows the contributor's stated preference;
// contributing confers no verification authority.
const contributionsSchema = z
  .array(
    z.object({
      date: isoDateSchema,
      summary: z.string().min(5),
      credit: z.string().min(1).optional(),
      url: z.string().url().optional(),
    }),
  )
  .default([]);

export const hypothesisSchema = z
  .object({
    id: hypothesisIdSchema,
    aliases: aliasesSchema,
    contributions: contributionsSchema,
    title: z.string().min(5),
    short_label: z.string().min(3).max(60),
    cluster: z.string().min(2),
    status: z.enum(['active', 'contested', 'needs_experiment', 'stub']),
    trust_tier: trustTierSchema,
    human_locked: z.boolean(),
    verified_by: z.array(z.string()).default([]),
    verified_date: isoDateSchema.optional(),
    ai_audit: aiAuditSchema.optional(),
    decision_summary: z.string().min(10),
    relations: z
      .object({
        depends_on: z.array(hypothesisIdSchema).default([]),
        refines: z.array(hypothesisIdSchema).default([]),
        conflicts_with: z.array(hypothesisIdSchema).default([]),
        competes_for_decision: z.array(hypothesisIdSchema).default([]),
      })
      .default({}),
    disputed_positions: z
      .array(
        z.object({
          reviewer: z.string(),
          position: z.string(),
          distinguishing_observation: z.string().optional(),
        }),
      )
      .default([]),
    last_checked: isoDateSchema,
    next_review_due: isoDateSchema.optional(),
  })
  .superRefine((data, ctx) => {
    if (data.trust_tier === 0) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        message: `${data.id}: Tier 0 (Staging Draft) records must not be placed in content/.`,
      });
    }
    if ((data.trust_tier === 2 || data.trust_tier === 3) && !data.human_locked) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        message: `${data.id}: Tier ${data.trust_tier} records must have human_locked: true.`,
      });
    }
    if (data.human_locked && data.verified_by.length === 0) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        message: `${data.id}: human_locked: true requires at least one verified_by contributor ID.`,
      });
    }
    if (data.trust_tier === 3 && data.disputed_positions.length < 2) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        message: `${data.id}: Tier 3 (Disputed) requires at least two disputed_positions.`,
      });
    }
  });

const sourceUrl = z.string().url().regex(/^https?:\/\//);
const priorWork = z.object({
  kind: z.enum(['direct', 'related', 'background', 'theory', 'scope_limit']),
  source: sourceUrl,
  evidence_id: evidenceIdSchema.optional(),
  title: z.string().min(1),
  anchor: z.string().min(1),
  overlap: z.string().min(1),
  remaining: z.string().min(1),
  recommendation: z.string().min(1),
  checked: isoDateSchema,
  limits: z.string().min(1),
  generator: z.string().optional(),
  auditor: z.string().optional(),
});

const coverage = z.object({
  status: z.enum(['abstract_only', 'partial', 'full_text', 'selected_sections', 'section_checked', 'human_checked']),
  source: sourceUrl,
  version: z.string(),
  retrieved: z.string(),
  method: z.string(),
  sha256: z.string().regex(/^[0-9a-f]{64}$/),
  sections: z.number().int().positive(),
  checked: z.array(z.string()),
  skipped: z.array(z.string()).default([]),
  visual_review: z.boolean(),
  warnings: z.array(z.string()),
});

export const evidenceLinkSchema = z
  .object({
    finding_id: z.string().regex(/^E-\d{3}-F[a-f0-9]+$/).optional(),
    section_id: z.string().optional(),
    design: z.record(z.string()).optional(),
    target: hypothesisIdSchema,
    relation: evidenceRelationTypeSchema,
    applicability: applicabilitySchema.optional(),
    scope_limit: z.string().min(5).optional(),
    section_anchor: z.string().min(2),
    verbatim_quote: z.string().optional(),
    reported_result: z.string().min(5),
    implication: z.string().min(5),
    edge_tier: trustTierSchema,
    human_locked: z.boolean(),
    verified_by: z.array(z.string()).default([]),
  })
  .superRefine((link, ctx) => {
    if (link.edge_tier === 0) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        message: `Evidence link to ${link.target} cannot have edge_tier: 0 in content/.`,
      });
    }
    if ((link.edge_tier === 2 || link.edge_tier === 3) && !link.human_locked) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        message: `Evidence link to ${link.target} at Tier ${link.edge_tier} must have human_locked: true.`,
      });
    }
    if (link.human_locked && link.verified_by.length === 0) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        message: `Locked evidence link to ${link.target} requires verified_by.`,
      });
    }
  });

export const evidenceSchema = z
  .object({
    id: evidenceIdSchema,
    aliases: aliasesSchema,
    contributions: contributionsSchema,
    summary: z.string().trim().min(10).optional(),
    coverage: coverage.optional(),
    title: z.string().min(5),
    citation: z.string().min(3),
    authors: z.array(z.string()).min(1),
    author_contributor_ids: z.array(z.string()).default([]),
    year: z.number().int().min(1950).max(2100),
    source_url: z.string().url(),
    arxiv_id: z.string().optional(),
    evidence_type: z.enum([
      'empirical_study',
      'replication',
      'theoretical_argument',
      'proof',
      'unpublished_observation',
    ]),
    publication_status: z.enum(['peer_reviewed', 'preprint', 'blog_post', 'unpublished', 'unknown']),
    publication: z
      .object({
        venue: z.string().min(2),
        year: z.number().int().min(1950).max(2100),
        url: sourceUrl,
        checked: isoDateSchema,
        doi: z.string().optional(),
      })
      .optional(),
    baseline_quality: z.enum([
      'matched_baseline',
      'basic_baseline',
      'no_baseline',
      'not_applicable',
      'unknown',
    ]),
    replication_status: z.enum(['independently_replicated', 'single_study', 'not_applicable']),
    trust_tier: trustTierSchema,
    human_locked: z.boolean(),
    verified_by: z.array(z.string()).default([]),
    ai_audit: aiAuditSchema.optional(),
    links: z.array(evidenceLinkSchema).min(1),
    last_checked: isoDateSchema,
  })
  .superRefine((data, ctx) => {
    if (data.publication_status === 'peer_reviewed' && !data.publication) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        path: ['publication'],
        message: `${data.id}: peer_reviewed requires publication metadata (venue, year, url, checked).`,
      });
    }
    // Existing human-locked records and findings cannot be backfilled automatically.
    if (!data.summary && !data.human_locked && !data.links.some(link => link.human_locked)) {
      ctx.addIssue({ code: z.ZodIssueCode.custom, path: ['summary'], message: 'Missing evidence introduction' });
    }
    if (data.trust_tier === 0) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        message: `${data.id}: Tier 0 records must not be placed in content/.`,
      });
    }
    if ((data.trust_tier === 2 || data.trust_tier === 3) && !data.human_locked) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        message: `${data.id}: Tier ${data.trust_tier} records must have human_locked: true.`,
      });
    }
    if (data.human_locked && data.verified_by.length === 0) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        message: `${data.id}: human_locked: true requires verified_by.`,
      });
    }
  });

export const experimentSchema = z
  .object({
    id: experimentIdSchema,
    aliases: aliasesSchema,
    contributions: contributionsSchema,
    prior_work: priorWork.optional(),
    // Design maturity; status records whether anyone has run it.
    readiness: z.enum(['idea', 'designed', 'ready_to_run', 'piloted']).optional(),
    title: z.string().min(5),
    short_label: z.string().min(3).max(60),
    cluster: z.string().min(2),
    status: z.enum(['suggested', 'planned', 'in_progress', 'completed', 'abandoned']),
    trust_tier: trustTierSchema,
    human_locked: z.boolean(),
    verified_by: z.array(z.string()).default([]),
    ai_audit: aiAuditSchema.optional(),
    targets: z.object({
      tests: z.array(z.union([hypothesisIdSchema, questionIdSchema])).default([]),
      distinguishes: z.array(hypothesisIdSchema).default([]),
      replicates: z.array(evidenceIdSchema).default([]),
    }),
    compute_estimate: z.enum(['low', 'medium', 'high', 'unknown']),
    compute_detail: z.string().optional(),
    time_estimate: z.enum(['days', '1-2 weeks', '1-2 months', '3+ months', 'unknown']),
    model_access: z.enum(['api_only', 'open_weights', 'frontier_internal', 'unknown']),
    experience_level: z.enum(['beginner_friendly', 'intermediate', 'advanced', 'unknown']),
    summary: z.string().min(10),
    last_checked: isoDateSchema,
  })
  .superRefine((data, ctx) => {
    if (data.trust_tier === 0) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        message: `${data.id}: Tier 0 records must not be placed in content/.`,
      });
    }
    if ((data.trust_tier === 2 || data.trust_tier === 3) && !data.human_locked) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        message: `${data.id}: Tier ${data.trust_tier} records must have human_locked: true.`,
      });
    }
    if (data.human_locked && data.verified_by.length === 0) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        message: `${data.id}: human_locked: true requires verified_by.`,
      });
    }
  });

export const questionSchema = z
  .object({
    id: questionIdSchema,
    aliases: aliasesSchema,
    contributions: contributionsSchema,
    summary: z.string().trim().min(10),
    prior_work: priorWork.optional(),
    search_coverage: z
      .object({
        checked: isoDateSchema,
        sources: z.array(z.string()).min(1),
        limits: z.string().min(5),
      })
      .optional(),
    reviewed_sources: z
      .array(
        z.object({
          evidence_id: evidenceIdSchema,
          applicability: applicabilitySchema,
          reason: z.string().min(5),
        }),
      )
      .default([]),
    ai_audit: aiAuditSchema.optional(),
    title: z.string().min(5),
    short_label: z.string().min(3).max(60),
    cluster: z.string().min(2),
    status: z.enum(['open', 'partially_resolved', 'resolved']),
    trust_tier: trustTierSchema,
    human_locked: z.boolean(),
    verified_by: z.array(z.string()).default([]),
    related_hypotheses: z.array(hypothesisIdSchema).min(1),
    last_checked: isoDateSchema,
  })
  .superRefine((data, ctx) => {
    if (data.trust_tier === 0) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        message: `${data.id}: Tier 0 records must not be placed in content/.`,
      });
    }
    if ((data.trust_tier === 2 || data.trust_tier === 3) && !data.human_locked) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        message: `${data.id}: Tier ${data.trust_tier} records must have human_locked: true.`,
      });
    }
    if (data.human_locked && data.verified_by.length === 0) {
      ctx.addIssue({
        code: z.ZodIssueCode.custom,
        message: `${data.id}: human_locked: true requires verified_by.`,
      });
    }
  });

export type HypothesisData = z.infer<typeof hypothesisSchema>;
export type EvidenceData = z.infer<typeof evidenceSchema>;
export type EvidenceLink = z.infer<typeof evidenceLinkSchema>;
export type ExperimentData = z.infer<typeof experimentSchema>;
export type QuestionData = z.infer<typeof questionSchema>;

// Critical gaps: one file per safety claim.
const gapSource = z.object({ title: z.string().min(1), url: sourceUrl, found: z.string() }).strict();
// Which way the evidence points, and how much of it there is. With almost no evidence there is no direction to give.
const gapRating = z.object({ direction: z.enum(['holds', 'mixed', 'fails']).optional(), amount: z.enum(['almost none', 'little', 'some', 'a lot']) }).strict()
  .refine((r) => (r.amount === 'almost none') === !r.direction, 'Give a direction, unless the amount is "almost none"');
export type GapRating = z.infer<typeof gapRating>;
// Who could run a project and what access it takes, for browsing. A smaller version is listed only if the project describes one.
const projectWho = z.array(z.enum(['independent', 'university', 'government', 'lab', 'company'])).min(1);
const projectAccess = z.array(z.enum(['public', 'paid', 'company', 'lab'])).min(1);
export const gapTopicSchema = z.object({
  order: z.number().int(),
  title: z.string(),
  who: z.string(),
  claim: z.string(),
  scope: z.string().optional(),
  updated: z.string().date(),
  conditions: z.array(z.object({
    id: z.string().regex(/^[a-z-]+$/),
    name: z.string(),
    plain: z.string(),
    // Heading of the condition's own page and its search title. A yes must mean the condition holds, because the short answer comes from the rating.
    question: z.string({ required_error: 'Add a yes-or-no "question" where yes means the condition holds' }).endsWith('?').max(80),
    if_false: z.string(),
    rating: gapRating,
    known: z.string(),
    gap: z.string(),
    sources: z.array(gapSource).min(2),
  }).strict()).min(1),
  // The first condition is the one a project is listed under.
  projects: z.array(z.object({
    id: z.string().regex(/^[a-z-]+$/),
    conditions: z.array(z.string()).min(1),
    title: z.string(),
    short: z.string(),
    why: z.string(),
    known: z.string(),
    test: z.string(),
    change: z.string(),
    watch: z.string(),
    who: z.string(),
    tags: z.object({ lead: projectWho, access: projectAccess, smaller: z.object({ who: projectWho, access: projectAccess }).strict().optional(), also_needs: z.string().optional() }).strict(),
    full: z.object({ question: z.string(), background: z.string(), design: z.string(), outcomes: z.string(), decision: z.string(), risk: z.string() }).strict(),
    sources: z.array(gapSource).min(1),
  }).strict()),
}).strict().superRefine((topic, ctx) => {
  const conditions = topic.conditions.map((c) => c.id);
  const ids = [...conditions, ...topic.projects.map((p) => p.id)];
  if (new Set(ids).size !== ids.length) ctx.addIssue({ code: 'custom', message: 'Condition and project ids must be unique' });
  for (const p of topic.projects) for (const c of p.conditions)
    if (!conditions.includes(c)) ctx.addIssue({ code: 'custom', message: `${p.id} names unknown condition ${c}` });
});
export type GapTopic = z.infer<typeof gapTopicSchema>;
export type GapProject = GapTopic['projects'][number];
