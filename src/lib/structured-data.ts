// schema.org descriptions of a page, for search engines. State only what the page itself shows.
import { lastChanged } from './last-changed.mjs';
import { CONTENT_LICENCE, SITE_CONFIG, withBase } from '../site.config';

const absolute = (path: string) => new URL(path, import.meta.env.SITE).href;
const site = () => ({ '@type': 'WebSite', name: SITE_CONFIG.name, url: absolute(withBase('/')) });

export const websiteData = () => ({ ...site(), alternateName: 'AI Alignment Map', description: SITE_CONFIG.subtitle, inLanguage: 'en', license: CONTENT_LICENCE });

/** Name and path of each step. The last is the page itself, whose path already includes the base. */
export const breadcrumbData = (steps: [string, string][]) => ({
  '@type': 'BreadcrumbList',
  itemListElement: steps.map(([name, path], i) => ({
    '@type': 'ListItem', position: i + 1, name, item: absolute(i === steps.length - 1 ? path : withBase(path)),
  })),
});

interface Article { url: string; title: string; description: string; updated: string; card: string; about: string; sources: { title: string; url: string }[] }
export const articleData = ({ url, title, description, updated, card, about, sources }: Article) => ({
  '@type': 'Article',
  headline: title,
  description,
  url,
  mainEntityOfPage: url,
  image: absolute(withBase(`/cards/${card}.png`)),
  dateModified: lastChanged(new URL(url).pathname, import.meta.env.BASE_URL, [updated]),
  inLanguage: 'en',
  about,
  author: { '@type': 'Organization', name: SITE_CONFIG.name, url: absolute(withBase('/')) },
  isPartOf: site(),
  license: CONTENT_LICENCE,
  ...(sources.length > 0 && { citation: sources.map((s) => ({ '@type': 'CreativeWork', name: s.title, url: s.url })) }),
});
