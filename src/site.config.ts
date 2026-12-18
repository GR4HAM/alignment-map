export const SITE_CONFIG = {
  title: 'Alignment Hypothesis Map',
  subtitle: 'An AI-assisted research pilot mapping hypotheses, evidence, and experiments in AI alignment',
  // The Pages build supplies the repository. Local previews can use the same override.
  githubRepo: import.meta.env.PUBLIC_GITHUB_REPOSITORY || '',
  githubBranch: 'main',
  staleThresholdDays: 90,
} as const;

export function getRepoUrl(): string {
  return `https://github.com/${SITE_CONFIG.githubRepo}`;
}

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
