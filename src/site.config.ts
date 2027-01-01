export const SITE_CONFIG = {
  name: 'Alignment Map',
  title: 'AI Alignment Map: research gaps, evidence and open problems',
  subtitle: 'An AI-assisted guide to open problems in AI alignment and safety: what safety claims depend on, how strong the evidence is, and research that could close the gaps',
  // The Pages build supplies the repository. Local previews can use the same override.
  githubRepo: import.meta.env.PUBLIC_GITHUB_REPOSITORY || '',
  githubBranch: 'main',
  // Named on the method page. A fork should replace this.
  maintainer: { name: 'Graham Spinks', url: 'https://github.com/GR4HAM' },
  staleThresholdDays: 90,
  // Visitor counts. The script only records visits to the domain named here, so previews and forks are left out.
  umami: { id: '08dc15f2-90cb-4e6d-ab50-e5076d543301', domain: 'alignmentmap.org' },
} as const;

export function getRepoUrl(): string {
  return `https://github.com/${SITE_CONFIG.githubRepo}`;
}

export const CONTENT_LICENCE = 'https://creativecommons.org/licenses/by/4.0/';

export interface ReviewTarget {
  id: string;
  title: string;
  entityType: 'hypothesis' | 'evidence' | 'experiment' | 'question';
  finding?: { id: string; target: string; anchor: string; source?: string };
}

export function reviewTemplate({ id, title, entityType, finding }: ReviewTarget): string {
  return [
    '### Record',
    `- **ID:** ${id} (${entityType}) · ${title}`,
    ...(finding ? [`- **Finding:** ${finding.id} · target ${finding.target}`] : []),
    '',
    '### Primary source and exact anchor',
    `- **URL / arXiv / DOI:** ${finding?.source ?? ''}`,
    `- **Section / Table / Figure:** ${finding?.anchor ?? ''}`,
    '',
    '### Assessment or proposed change',
    '(Describe what should be updated or confirmed.)',
    '',
    '### Conflict of interest and attribution',
    '- Authorship, collaboration, or other relevant interests:',
    '- Preferred public credit (name, handle, ORCID, or anonymous):',
  ].join('\n');
}

export function getVerifyIssueUrl(params: ReviewTarget): string {
  const title = encodeURIComponent(`[Verify/Correct] ${params.finding?.id ?? params.id}: ${params.title}`);
  const body = encodeURIComponent(reviewTemplate(params));
  return `${getRepoUrl()}/issues/new?title=${title}&labels=verification,${params.entityType}&body=${body}`;
}

export type GapForm = 'gap-correction' | 'working-on-this' | 'project-problem' | 'propose-gap';

/** Opens a GitHub form that already names the gap or project. Field names match .github/ISSUE_TEMPLATE. */
export function getGapFormUrl(form: GapForm, title: string, item?: { id: string; name: string }): string {
  const query = new URLSearchParams({ template: `${form}.yml`, title });
  if (item) query.set('item', `${item.name} (${item.id})`);
  return `${getRepoUrl()}/issues/new?${query}`;
}

export function getEditPrUrl(relativePath: string): string {
  return `${getRepoUrl()}/edit/${SITE_CONFIG.githubBranch}/${relativePath}`;
}

export function getTalkUrl(id: string, title: string): string {
  const query = encodeURIComponent(`${id}`);
  return `${getRepoUrl()}/discussions?discussions_q=${query}&title=${encodeURIComponent(`${id}: ${title}`)}`;
}

export function withBase(path: string): string {
  const base = import.meta.env.BASE_URL || '/';
  const normalizedBase = base.endsWith('/') ? base : `${base}/`;
  const normalizedPath = path.startsWith('/') ? path.slice(1) : path;
  return `${normalizedBase}${normalizedPath}`;
}
