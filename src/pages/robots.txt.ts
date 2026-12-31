import type { APIRoute } from 'astro';
import { withBase } from '../site.config';

// OAI-SearchBot feeds ChatGPT search. The first rule already allows it; naming it records that this is intended.
export const GET: APIRoute = ({ site }) => new Response(`User-agent: *
Allow: /

User-agent: OAI-SearchBot
Allow: /

Sitemap: ${new URL(withBase('/sitemap-index.xml'), site)}
`);
