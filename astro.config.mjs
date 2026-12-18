import assessmentFirst from './src/lib/assessment-first.mjs';
import linkRecordIds from './src/lib/link-record-ids.mjs';
import { defineConfig } from 'astro/config';
import react from '@astrojs/react';

// Supports both root domain and GitHub Pages project subpath via env vars.
const site = process.env.SITE_URL || 'https://example.github.io';
const base = process.env.BASE_PATH || '/';

export default defineConfig({
  site,
  base,
  output: 'static',
  integrations: [react()],
  markdown: {
    remarkPlugins: [assessmentFirst, [linkRecordIds, { base }]],
    shikiConfig: {
      theme: 'github-light',
    },
  },
});
