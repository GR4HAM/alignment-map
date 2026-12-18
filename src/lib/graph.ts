import { auditHash } from './audit-hash.mjs';
import { passedAudit } from './trust';
import fs from 'node:fs';
import path from 'node:path';
import yaml from 'js-yaml';
import { getCollection, type CollectionEntry } from 'astro:content';
import {
  contributorsFileSchema,
  glossaryFileSchema,
  type Contributor,
  type GlossaryTerm,
  type EvidenceData,
  type EvidenceLink,
  type EvidenceRelationType,
  type ExperimentData,
  type HypothesisData,
  type HypothesisRelationType,
  type QuestionData,
  type TrustTier,
} from './schema';

export interface GraphNodePayload {
  id: string;
  entityType: 'hypothesis' | 'evidence' | 'experiment' | 'question';
  title: string;
  shortLabel: string;
  cluster: string;
  status: string;
  trustTier: TrustTier;
  humanLocked: boolean;
  verifiedBy: string[];
  hasAudit: boolean;
  summary: string;
  url: string;
  counts?: {
    supports: number;
    challenges: number;
    limits_scope: number;
    inconclusive: number;
    indirect: number;
    experiments: number;
  };
  meta?: Record<string, string>;
}

export interface GraphEdgePayload {
  id: string;
  source: string;
  target: string;
  relation:
    HypothesisRelationType | EvidenceRelationType | 'tests' | 'distinguishes' | 'replicates' | 'asks_about';
  category: 'hypothesis' | 'evidence' | 'experiment' | 'question';
  edgeTier: TrustTier;
  humanLocked: boolean;
  label: string;
  implication?: string;
  sectionAnchor?: string;
  applicability?: EvidenceLink['applicability'];
}

export interface HypothesisEvidenceRow {
  evidenceId: string;
  citation: string;
  title: string;
  sourceUrl: string;
  checked: string;
  evidenceType: EvidenceData['evidence_type'];
  publicationStatus: EvidenceData['publication_status'];
  publication: EvidenceData['publication'];
  hasAudit: boolean;
  baselineQuality: EvidenceData['baseline_quality'];
  replicationStatus: EvidenceData['replication_status'];
  link: EvidenceLink;
}

export interface KnowledgeGraph {
  contributors: Map<string, Contributor>;
  glossary: GlossaryTerm[];
  hypotheses: CollectionEntry<'hypotheses'>[];
  evidence: CollectionEntry<'evidence'>[];
  experiments: CollectionEntry<'experiments'>[];
  questions: CollectionEntry<'questions'>[];
  nodes: GraphNodePayload[];
  edges: GraphEdgePayload[];
  evidenceByHypothesis: Map<string, HypothesisEvidenceRow[]>;
  experimentsByHypothesis: Map<string, CollectionEntry<'experiments'>[]>;
  questionsByHypothesis: Map<string, CollectionEntry<'questions'>[]>;
  clusters: string[];
}

export function loadContributors(): Map<string, Contributor> {
  const filePath = path.resolve(process.cwd(), 'content/contributors.yaml');
  const raw = fs.readFileSync(filePath, 'utf-8');
  const parsed = contributorsFileSchema.parse(yaml.load(raw));
  const map = new Map<string, Contributor>();
  for (const c of parsed.contributors) {
    if (map.has(c.id)) {
      throw new Error(`Duplicate contributor ID in content/contributors.yaml: ${c.id}`);
    }
    map.set(c.id, c);
  }
  return map;
}

export function loadGlossary(): GlossaryTerm[] {
  const filePath = path.resolve(process.cwd(), 'content/glossary.yaml');
  const raw = fs.readFileSync(filePath, 'utf-8');
  const parsed = glossaryFileSchema.parse(yaml.load(raw));
  return parsed.terms;
}

function assertValidLockReviewers(
  recordLabel: string,
  humanLocked: boolean,
  verifiedBy: string[],
  contributors: Map<string, Contributor>,
  authorContributorIds: string[] = [],
): void {
  for (const reviewerId of verifiedBy) {
    const contributor = contributors.get(reviewerId);
    if (!contributor) {
      throw new Error(
        `[Governance Error] ${recordLabel} references unknown verified_by contributor "${reviewerId}" not found in content/contributors.yaml.`,
      );
    }
    if (humanLocked && !contributor.can_lock) {
      throw new Error(
        `[Governance Error] ${recordLabel} is human_locked by "${reviewerId}", who does not have can_lock: true in content/contributors.yaml.`,
      );
    }
  }

  // Author COI rule: paper authors cannot be the sole reviewers locking an edge for their own paper.
  if (humanLocked && authorContributorIds.length > 0 && verifiedBy.length > 0) {
    const nonAuthorReviewers = verifiedBy.filter((id) => !authorContributorIds.includes(id));
    if (nonAuthorReviewers.length === 0) {
      throw new Error(
        `[COI Error] ${recordLabel} is locked solely by paper author(s) (${verifiedBy.join(', ')}). An independent reviewer with can_lock: true is required.`,
      );
    }
  }
}

let cachedGraph: Promise<KnowledgeGraph> | null = null;

export function getKnowledgeGraph(): Promise<KnowledgeGraph> {
  if (import.meta.env.DEV) return buildAndValidateGraph();
  if (!cachedGraph) {
    cachedGraph = buildAndValidateGraph();
  }
  return cachedGraph;
}

async function buildAndValidateGraph(): Promise<KnowledgeGraph> {
  const contributors = loadContributors();
  const glossary = loadGlossary();
  const [hypotheses, evidence, experiments, questions] = await Promise.all([
    getCollection('hypotheses'),
    getCollection('evidence'),
    getCollection('experiments'),
    getCollection('questions'),
  ]);

  const hMap = new Map<string, HypothesisData>();
  const eMap = new Map<string, EvidenceData>();
  const xMap = new Map<string, ExperimentData>();
  const qMap = new Map<string, QuestionData>();

  for (const entry of hypotheses) {
    if (hMap.has(entry.data.id)) {
      throw new Error(`Duplicate hypothesis ID: ${entry.data.id}`);
    }
    assertValidLockReviewers(entry.data.id, entry.data.human_locked, entry.data.verified_by, contributors);
    hMap.set(entry.data.id, entry.data);
  }

  for (const entry of evidence) {
    if (eMap.has(entry.data.id)) {
      throw new Error(`Duplicate evidence ID: ${entry.data.id}`);
    }
    assertValidLockReviewers(
      entry.data.id,
      entry.data.human_locked,
      entry.data.verified_by,
      contributors,
      entry.data.author_contributor_ids,
    );
    eMap.set(entry.data.id, entry.data);
  }

  for (const entry of experiments) {
    if (xMap.has(entry.data.id)) {
      throw new Error(`Duplicate experiment ID: ${entry.data.id}`);
    }
    assertValidLockReviewers(entry.data.id, entry.data.human_locked, entry.data.verified_by, contributors);
    xMap.set(entry.data.id, entry.data);
  }

  for (const entry of questions) {
    if (qMap.has(entry.data.id)) {
      throw new Error(`Duplicate question ID: ${entry.data.id}`);
    }
    assertValidLockReviewers(entry.data.id, entry.data.human_locked, entry.data.verified_by, contributors);
    qMap.set(entry.data.id, entry.data);
  }

  // Only this build can establish currency. Never trust a flag in the Markdown.
  for (const entry of [...hypotheses, ...questions, ...experiments, ...evidence]) {
    const audit = entry.data.ai_audit;
    if (audit) {
      Object.assign(audit, {
        current: !!audit.content_hash && audit.content_hash === auditHash(entry.data, entry.body ?? '', eMap),
      });
    }
  }
  for (const {data} of questions) {
    const reviewed = new Set<string>();
    for (const {evidence_id: id} of data.reviewed_sources ?? []) {
      if (!eMap.has(id) || reviewed.has(id)) throw new Error(`${data.id} invalid or duplicate reviewed source ${id}`);
      reviewed.add(id);
    }
  }
  for (const {data} of [...questions, ...experiments]) {
    const id = data.prior_work?.evidence_id;
    if (id && !eMap.has(id)) throw new Error(`${data.id} cites missing prior work ${id}`);
  }
  for (const e of eMap.values()) {
    const ids = new Set<string>();
    const coverage = e.coverage;
    if (coverage?.status === 'human_checked' && !e.human_locked)
      throw new Error(`${e.id} requires a verified reviewer for human coverage`);
    if (coverage && ['section_checked', 'selected_sections'].includes(coverage.status)) {
      const sectionIds = [...coverage.checked, ...coverage.skipped];
      if (sectionIds.some(id => !/^S\d{4,}$/.test(id) || Number(id.slice(1)) < 1 ||
          Number(id.slice(1)) > coverage.sections) || sectionIds.length !== coverage.sections ||
          new Set(sectionIds).size !== coverage.sections)
        throw new Error(`${e.id} has invalid section IDs`);
    }
    if (coverage?.status === 'selected_sections') {
      if (!coverage.checked.length || !coverage.skipped.length || coverage.warnings.length)
        throw new Error(`${e.id} has invalid selective coverage`);
    }
    if (coverage?.status === 'section_checked' &&
        (new Set(coverage.checked).size !== coverage.sections || coverage.warnings.length))
      throw new Error(`${e.id} has incomplete section checks`);
    for (const link of e.links) {
      if (link.finding_id) {
        if (ids.has(link.finding_id) || !link.finding_id.startsWith(e.id + '-'))
          throw new Error(`${e.id} invalid or duplicate finding ${link.finding_id}`);
        ids.add(link.finding_id);
      }
      if (coverage && ['section_checked', 'selected_sections'].includes(coverage.status) &&
          (!link.finding_id || !link.section_id || !coverage.checked.includes(link.section_id) || !link.verbatim_quote))
        throw new Error(`${e.id} missing finding provenance`);
    }
  }

  const edges: GraphEdgePayload[] = [];
  const evidenceByHypothesis = new Map<string, HypothesisEvidenceRow[]>();
  const experimentsByHypothesis = new Map<string, CollectionEntry<'experiments'>[]>();
  const questionsByHypothesis = new Map<string, CollectionEntry<'questions'>[]>();

  for (const hId of hMap.keys()) {
    evidenceByHypothesis.set(hId, []);
    experimentsByHypothesis.set(hId, []);
    questionsByHypothesis.set(hId, []);
  }

  // 1. Hypothesis -> Hypothesis edges
  const relKeys: HypothesisRelationType[] = [
    'depends_on',
    'refines',
    'conflicts_with',
    'competes_for_decision',
  ];
  for (const entry of hypotheses) {
    const h = entry.data;
    for (const rel of relKeys) {
      for (const targetId of h.relations[rel]) {
        if (!hMap.has(targetId)) {
          throw new Error(`[Broken Edge] ${h.id} has ${rel} -> ${targetId}, but ${targetId} does not exist.`);
        }
        edges.push({
          id: `${h.id}--${rel}-->${targetId}`,
          source: h.id,
          target: targetId,
          relation: rel,
          category: 'hypothesis',
          edgeTier: h.trust_tier,
          humanLocked: h.human_locked,
          label: rel.replaceAll('_', ' '),
        });
      }
    }
  }

  // 2. Evidence -> Hypothesis edges
  for (const entry of evidence) {
    const e = entry.data;
    for (const [index, link] of e.links.entries()) {
      if (!hMap.has(link.target)) {
        throw new Error(
          `[Broken Edge] ${e.id} links to ${link.target}, but hypothesis ${link.target} does not exist.`,
        );
      }
      assertValidLockReviewers(
        `${e.id} -> ${link.target}`,
        link.human_locked,
        link.verified_by,
        contributors,
        e.author_contributor_ids,
      );
      edges.push({
        id: `${e.id}--${link.relation}-->${link.target}--${index}`,
        source: e.id,
        target: link.target,
        relation: link.relation,
        category: 'evidence',
        edgeTier: link.edge_tier,
        humanLocked: link.human_locked,
        label: link.relation.replaceAll('_', ' '),
        implication: link.implication,
        sectionAnchor: link.section_anchor,
        applicability: link.applicability,
      });
      evidenceByHypothesis.get(link.target)!.push({
        evidenceId: e.id,
        citation: e.citation,
        title: e.title,
        sourceUrl: e.source_url,
        checked: e.last_checked,
        evidenceType: e.evidence_type,
        publicationStatus: e.publication_status,
        publication: e.publication,
        hasAudit: passedAudit(e.ai_audit),
        baselineQuality: e.baseline_quality,
        replicationStatus: e.replication_status,
        link,
      });
    }
  }

  // 3. Open Question -> Hypothesis edges
  for (const entry of questions) {
    const q = entry.data;
    for (const hId of q.related_hypotheses) {
      if (!hMap.has(hId)) {
        throw new Error(`[Broken Edge] ${q.id} references ${hId}, which does not exist.`);
      }
      edges.push({
        id: `${q.id}--asks_about-->${hId}`,
        source: q.id,
        target: hId,
        relation: 'asks_about',
        category: 'question',
        edgeTier: q.trust_tier,
        humanLocked: q.human_locked,
        label: 'open question',
      });
      questionsByHypothesis.get(hId)!.push(entry);
    }
  }

  // 4. Experiment -> Hypothesis / Question / Evidence edges
  for (const entry of experiments) {
    const x = entry.data;
    const linkedHypotheses = new Set<string>();

    for (const targetId of x.targets.tests) {
      if (!hMap.has(targetId) && !qMap.has(targetId)) {
        throw new Error(`[Broken Edge] ${x.id} tests ${targetId}, which does not exist.`);
      }
      edges.push({
        id: `${x.id}--tests-->${targetId}`,
        source: x.id,
        target: targetId,
        relation: 'tests',
        category: 'experiment',
        edgeTier: x.trust_tier,
        humanLocked: x.human_locked,
        label: 'tests',
      });
      if (hMap.has(targetId)) linkedHypotheses.add(targetId);
      if (qMap.has(targetId)) {
        for (const qH of qMap.get(targetId)!.related_hypotheses) {
          linkedHypotheses.add(qH);
        }
      }
    }

    for (const hId of x.targets.distinguishes) {
      if (!hMap.has(hId)) {
        throw new Error(`[Broken Edge] ${x.id} distinguishes ${hId}, which does not exist.`);
      }
      edges.push({
        id: `${x.id}--distinguishes-->${hId}`,
        source: x.id,
        target: hId,
        relation: 'distinguishes',
        category: 'experiment',
        edgeTier: x.trust_tier,
        humanLocked: x.human_locked,
        label: 'distinguishes',
      });
      linkedHypotheses.add(hId);
    }

    for (const eId of x.targets.replicates) {
      if (!eMap.has(eId)) {
        throw new Error(`[Broken Edge] ${x.id} replicates ${eId}, which does not exist.`);
      }
      edges.push({
        id: `${x.id}--replicates-->${eId}`,
        source: x.id,
        target: eId,
        relation: 'replicates',
        category: 'experiment',
        edgeTier: x.trust_tier,
        humanLocked: x.human_locked,
        label: 'replicates',
      });
    }

    for (const hId of linkedHypotheses) {
      experimentsByHypothesis.get(hId)!.push(entry);
    }
  }

  for (const rows of evidenceByHypothesis.values()) {
    rows.sort((a, b) => a.evidenceId.localeCompare(b.evidenceId));
  }

  // Build unified node payloads
  const nodes: GraphNodePayload[] = [];
  const clusterSet = new Set<string>();

  for (const entry of hypotheses) {
    const h = entry.data;
    clusterSet.add(h.cluster);
    const evRows = evidenceByHypothesis.get(h.id) || [];
    const counts = {
      supports: evRows.filter((r) => r.link.relation === 'supports' && r.link.applicability === 'direct').length,
      challenges: evRows.filter((r) => r.link.relation === 'challenges' && r.link.applicability === 'direct').length,
      limits_scope: evRows.filter((r) => r.link.relation === 'limits_scope').length,
      inconclusive: evRows.filter((r) => r.link.relation === 'inconclusive').length,
      indirect: evRows.filter((r) => r.link.relation === 'indirect').length,
      experiments: (experimentsByHypothesis.get(h.id) || []).length,
    };
    nodes.push({
      id: h.id,
      entityType: 'hypothesis',
      title: h.title,
      shortLabel: h.short_label,
      cluster: h.cluster,
      status: h.status,
      trustTier: h.trust_tier,
      humanLocked: h.human_locked,
      verifiedBy: h.verified_by,
      hasAudit: passedAudit(h.ai_audit),
      summary: h.decision_summary,
      url: `hypotheses/${h.id}`,
      counts,
      meta: {
        lastChecked: h.last_checked,
      },
    });
  }

  for (const entry of evidence) {
    const e = entry.data;
    // Derive cluster from first linked hypothesis
    const firstTarget = hMap.get(e.links[0].target);
    nodes.push({
      id: e.id,
      entityType: 'evidence',
      title: e.title,
      shortLabel: e.citation,
      cluster: firstTarget?.cluster || 'general',
      status: e.evidence_type,
      trustTier: e.trust_tier,
      humanLocked: e.human_locked,
      verifiedBy: e.verified_by,
      hasAudit: passedAudit(e.ai_audit),
      summary: e.summary ?? e.links[0].reported_result,
      url: `evidence/${e.id}`,
      meta: {
        year: String(e.year),
        sourceUrl: e.source_url,
      },
    });
  }

  for (const entry of experiments) {
    const x = entry.data;
    clusterSet.add(x.cluster);
    nodes.push({
      id: x.id,
      entityType: 'experiment',
      title: x.title,
      shortLabel: x.short_label,
      cluster: x.cluster,
      status: x.status,
      trustTier: x.trust_tier,
      humanLocked: x.human_locked,
      verifiedBy: x.verified_by,
      hasAudit: passedAudit(x.ai_audit),
      summary: x.summary,
      url: `experiments/${x.id}`,
      meta: {
        compute: x.compute_estimate,
        time: x.time_estimate,
        modelAccess: x.model_access,
      },
    });
  }

  for (const entry of questions) {
    const q = entry.data;
    clusterSet.add(q.cluster);
    nodes.push({
      id: q.id,
      entityType: 'question',
      title: q.title,
      shortLabel: q.short_label,
      cluster: q.cluster,
      status: q.status,
      trustTier: q.trust_tier,
      humanLocked: q.human_locked,
      verifiedBy: q.verified_by,
      hasAudit: passedAudit(q.ai_audit),
      summary: q.summary,
      url: `questions/${q.id}`,
      meta: {
        lastChecked: q.last_checked,
      },
    });
  }

  return {
    contributors,
    glossary,
    hypotheses: hypotheses.sort((a, b) => a.data.id.localeCompare(b.data.id)),
    evidence: evidence.sort((a, b) => a.data.id.localeCompare(b.data.id)),
    experiments: experiments.sort((a, b) => a.data.id.localeCompare(b.data.id)),
    questions: questions.sort((a, b) => a.data.id.localeCompare(b.data.id)),
    nodes,
    edges,
    evidenceByHypothesis,
    experimentsByHypothesis,
    questionsByHypothesis,
    clusters: Array.from(clusterSet).sort(),
  };
}

// Resolve these relationships once per page, before sending anything to the browser.
export function questionContext(graph: KnowledgeGraph, question: QuestionData) {
  const hypotheses = question.related_hypotheses.map((id) => ({
    data: graph.hypotheses.find((h) => h.data.id === id)!.data,
    rows: graph.evidenceByHypothesis.get(id) ?? [],
  }));
  const rows = hypotheses.flatMap((h) => h.rows);
  const experiments = graph.experiments.filter((x) => x.data.targets.tests.includes(question.id));
  return { hypotheses, rows, experiments, evidenceCount: new Set(rows.map((r) => r.evidenceId)).size };
}

export function neighborhood(graph: KnowledgeGraph, focusId: string) {
  const edges = graph.edges.filter((e) => e.source === focusId || e.target === focusId);
  const ids = new Set([focusId, ...edges.flatMap((e) => [e.source, e.target])]);
  const nodes = graph.nodes.filter((n) => ids.has(n.id));
  return { nodes, edges };
}

export function newerEvidence(rows: HypothesisEvidenceRow[], checked: string) {
  return [...new Set(rows.filter((row) => row.checked > checked).map((row) => row.evidenceId))].sort();
}
