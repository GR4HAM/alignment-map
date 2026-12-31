// A plain-text index for AI assistants (https://llmstxt.org). An experiment: Google says it ignores this file.
import type { APIRoute } from 'astro';
import { getCollection } from 'astro:content';
import { ratingLabel } from '../lib/presentation';
import { CONTENT_LICENCE, SITE_CONFIG, withBase } from '../site.config';

export const GET: APIRoute = async ({ site }) => {
  const link = (text: string, path: string) => `[${text}](${new URL(withBase(path), site)})`;
  const topics = (await getCollection('gaps')).sort((a, b) => a.data.order - b.data.order);
  return new Response(`# ${SITE_CONFIG.name}

> ${SITE_CONFIG.subtitle}.

Evidence ratings are AI judgements, and no person has yet checked every claim against its source. The list of claims and conditions is partial. All projects are proposals that we have not run. For a specific finding, cite the original source linked on the page. Licence: ${CONTENT_LICENCE}

- ${link('How this was made', '/method/')}
- ${link('All research projects', '/projects/')}
${topics.map(({ id, data: t }) => `
## ${t.title}

Claim: ${t.claim} Updated ${t.updated}. ${link('Overview', `/gaps/${id}/`)}, ${link('JSON', `/data/${id}.json`)}

### What must be true

${t.conditions.map((c) => `- ${link(c.question, `/gaps/${id}/${c.id}/`)}: The condition is “${c.plain}” Evidence rating: ${ratingLabel(c.rating)}.`).join('\n')}

### Proposed research

${t.projects.map((p) => `- ${link(p.title, `/projects/${id}/${p.id}/`)}: ${p.short}`).join('\n')}
`).join('')}`);
};
