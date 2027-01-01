import assessmentFirst from './src/lib/assessment-first.mjs';
import { isArchived } from './src/lib/archived.mjs';
import linkRecordIds from './src/lib/link-record-ids.mjs';
import { readFileSync, readdirSync } from 'node:fs';
import { defineConfig } from 'astro/config';
import react from '@astrojs/react';
import sitemap from '@astrojs/sitemap';

// Supports both root domain and GitHub Pages project subpath via env vars.
const site = process.env.SITE_URL || 'https://example.github.io';
const base = process.env.BASE_PATH || '/';

// Pages about a gap topic say in the sitemap when that topic was last updated. The front page, the project list and the
// topic overviews cannot be older than their last redesign: change this date when their layout or text changes a lot.
const REDESIGNED = '2027-01-02';
const updated = Object.fromEntries(readdirSync('content/gaps').filter((n) => n.endsWith('.json'))
  .map((n) => [n.slice(0, -5), JSON.parse(readFileSync('content/gaps/' + n, 'utf8')).updated]));

export default defineConfig({
  site,
  base,
  output: 'static',
  integrations: [react(), sitemap({
    filter: (url) => !isArchived(new URL(url).pathname, base),
    serialize(item) {
      const path = new URL(item.url).pathname.slice(base.replace(/\/$/, '').length);
      const topic = path.match(/^\/(?:gaps|projects)\/([a-z-]+)\//)?.[1];
      const overview = /^\/(projects\/|gaps\/[a-z-]+\/)?$/.test(path);
      const lastmod = overview ? [REDESIGNED, ...(topic ? [updated[topic]] : Object.values(updated))].sort().at(-1) : updated[topic];
      return lastmod ? { ...item, lastmod } : item;
    },
  })],
  markdown: {
    remarkPlugins: [assessmentFirst, [linkRecordIds, { base }]],
    shikiConfig: {
      theme: 'github-light',
    },
  },
});
