// The same digest the audit tool records in ai_audit.content_hash, recomputed at build time.
// The tool lives in a separate repository, with tests that keep the two in step.
import { createHash } from 'node:crypto';

function canonical(value) {
  if (Array.isArray(value)) return '[' + value.map(canonical).join(', ') + ']';
  if (value !== null && typeof value === 'object') {
    return '{' + Object.keys(value).sort()
      .map(k => JSON.stringify(k) + ': ' + canonical(value[k])).join(', ') + '}';
  }
  return JSON.stringify(value);
}

function clean({ edge_tier, human_locked, verified_by, ...link }) {
  return link;
}

function supportingLinks(record, evidence) {
  if (record.id.startsWith('E-')) return record.links.map(clean);
  const targets = record.targets ?? {};
  const claims = new Set([record.id, ...(record.related_hypotheses ?? []),
    ...(targets.tests ?? []), ...(targets.distinguishes ?? [])]);
  const papers = new Set([...(targets.replicates ?? []), record.prior_work?.evidence_id,
    ...(record.reviewed_sources ?? []).map(source => source.evidence_id)]);
  const rows = [];
  for (const [id, e] of evidence) {
    for (const link of e.links) {
      if (!claims.has(link.target) && !papers.has(id)) continue;
      rows.push({ evidence_id: id, publication_status: e.publication_status,
        baseline_quality: e.baseline_quality, replication_status: e.replication_status,
        link: clean(link) });
    }
  }
  const key = row => [row.evidence_id, row.link.finding_id ?? '', row.link.target,
    row.link.section_anchor, row.link.relation].join('\0');
  return rows.sort((a, b) => key(a) < key(b) ? -1 : key(a) > key(b) ? 1 : 0);
}

export function auditHash(record, body, evidence) {
  const payload = {
    id: record.id, title: record.title.trim(), body: body.trim(),
    supporting_links: supportingLinks(record, evidence),
  };
  if (record.id.startsWith('H-')) payload.decision_summary = record.decision_summary.trim();
  else payload.summary = (record.summary ?? '').trim();
  if (record.id.startsWith('Q-')) payload.reviewed_sources = record.reviewed_sources ?? [];
  if (record.id.startsWith('X-')) payload.readiness = record.readiness ?? null;
  if (record.id.startsWith('E-')) {
    for (const field of ['evidence_type', 'publication_status', 'baseline_quality', 'replication_status']) {
      payload[field] = record[field] ?? null;
    }
  }
  for (const field of ['prior_work', 'targets', 'related_hypotheses', 'publication', 'source_url']) {
    if (record[field] != null) payload[field] = record[field];
  }
  if (record.coverage?.sha256) payload.source_sha256 = record.coverage.sha256;
  return createHash('sha256').update(canonical(payload)).digest('hex');
}
