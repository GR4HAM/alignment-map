// Smoke-test generated HTML. No browser, dev server or remote requests needed.
import { readFileSync, readdirSync, existsSync } from 'node:fs';
import { join, sep } from 'node:path';
import assert from 'node:assert/strict';
import yaml from 'js-yaml';
import sharp from 'sharp';
import { isArchived } from '../src/lib/archived.mjs';
import { editedPages } from '../src/lib/last-changed.mjs';

const base = (process.env.BASE_PATH || '/').replace(/\/$/, '');
const paths = readdirSync('dist', { recursive: true }).filter((name) => name.endsWith('.html'));
const pages = new Map(
  paths.map((name) => [
    '/' +
      name
        .split(sep)
        .join('/')
        .replace(/index\.html$/, ''),
    readFileSync(join('dist', name), 'utf8'),
  ]),
);
const directory = pages.get('/directory/');
assert(directory, 'Missing directory');
const review = [];
for (const [path, html] of pages) {
  assert.match(html, /<h1[ >]/, 'Missing title on ' + path);
  for (const [, href] of html.matchAll(/\b(?:href|src)="(\/[^"]*)"/g)) {
    if (href.startsWith('//')) continue;
    assert(href.startsWith(base + '/'), path + ' link misses project base ' + href);
    const target = href.slice(base.length).split(/[?#]/)[0];
    assert(existsSync(join('dist', target)), 'Broken link on ' + path + ' to ' + href);
  }
  if (/^\/[a-z]+\/[QHEX]-\d+\/$/.test(path)) {
    assert(directory.includes('href="' + base + path + '"'), 'Missing static directory link for ' + path);
    if (html.includes('class="review-note"')) review.push(path.split('/')[2]);
  }
}
console.log('Checked internal links and directory coverage for ' + pages.size + ' pages.');
if (review.length) console.log('Newer evidence to review for ' + review.sort().join(', ') + '.');

// Compare published evidence with the graph and question summaries.
const records = (kind) => readdirSync('content/' + kind).filter(n => n.endsWith('.md')).map(n => {
  const source = readFileSync(join('content', kind, n), 'utf8');
  return yaml.load(source.match(/^---\s*\n([\s\S]*?)\n---/)[1]);
});
const evidence = records('evidence').filter(e => pages.has('/evidence/' + e.id + '/'));
const links = evidence.flatMap(e => (e.links || []).map(link => ({ ...link, evidenceId: e.id })));
const map = pages.get('/map/');
assert(map, 'Missing research map');
for (const h of records('hypotheses').filter(h => pages.has('/hypotheses/' + h.id + '/'))) {
  const escapedId = h.id.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const node = map.match(new RegExp('&quot;id&quot;:\\[0,&quot;' + escapedId + '&quot;\\][\\s\\S]*?&quot;counts&quot;:\\[0,\\{([\\s\\S]*?)\\}\\]'));
  assert(node, 'Missing graph counts for ' + h.id);
  for (const relation of ['supports', 'challenges']) {
    const expected = links.filter(l => l.target === h.id && l.relation === relation && l.applicability === 'direct').length;
    assert(node[1].includes('&quot;' + relation + '&quot;:[0,' + expected + ']'), h.id + ' incorrect direct ' + relation + ' count');
  }
}
for (const [path, html] of pages) {
  if (!/^\/questions\/Q-\d+\/$/.test(path)) continue;
  const sections = html.split('<article class="claim-section">').slice(1);
  for (const section of sections) {
    const id = section.match(/href="[^"]*\/hypotheses\/(H-\d+)/)?.[1];
    assert(id, 'Missing clickable hypothesis ID on ' + path);
    const summary = section.match(/<ul class="signal-list">([\s\S]*?)<\/ul>/)?.[1];
    const expected = links.filter(l => l.target === id);
    if (!expected.length) continue;
    assert(summary, 'Missing collapsed evidence for ' + id);
    const groups = [...summary.matchAll(/<li[^>]*>\s*<span class="badge badge-neutral">([^<]+) applicability<\/span>\s*<span class="badge badge-([^" ]+)">[^<]+<\/span>([\s\S]*?)<\/li>/g)];
    for (const link of expected) assert(groups.some(([, a, r]) => a === (link.applicability || 'unspecified') && r === link.relation), 'Missing applicability group for ' + id);
    for (const [, a, r, citations] of groups) for (const [, eid] of citations.matchAll(/\/evidence\/(E-\d+)/g)) assert(expected.some(l => l.evidenceId === eid && (l.applicability || 'unspecified') === a && l.relation === r), 'Mislabelled collapsed citation ' + eid + ' on ' + id);
  }
}
for (const q of records('questions').filter(q => pages.has('/questions/' + q.id + '/'))) {
  const html = pages.get('/questions/' + q.id + '/');
  assert(html.includes('id="reviewed-coverage"'), 'Missing reviewed coverage for ' + q.id);
  for (const source of q.reviewed_sources || []) assert(html.includes('/evidence/' + source.evidence_id + '/'), 'Missing reviewed source ' + source.evidence_id);
}
for (const e of evidence) {
  const html = pages.get('/evidence/' + e.id + '/');
  for (const link of e.links || []) if (link.finding_id) {
    assert(html.includes('id="' + link.finding_id + '"'), 'Missing finding anchor ' + link.finding_id);
    assert(html.includes('aria-label="Flag finding ' + link.finding_id) || html.includes('aria-label="Download review template for ' + link.finding_id), 'Missing finding flag ' + link.finding_id);
    assert(html.includes('/hypotheses/' + link.target), 'Missing clickable target ' + link.target);
  }
}

// Critical gaps: every condition and project is reachable, and contribution links open a form that exists.
for (const file of readdirSync('content/gaps').filter((n) => n.endsWith('.json'))) {
  const topic = JSON.parse(readFileSync(join('content/gaps', file), 'utf8'));
  const path = '/gaps/' + file.replace(/\.json$/, '') + '/';
  const html = pages.get(path);
  assert(html, 'Missing gap topic ' + path);
  for (const { id } of [...topic.conditions, ...topic.projects]) assert(html.includes('id="' + id + '"'), 'Missing ' + id + ' on ' + path);
  for (const { id } of topic.conditions) assert(pages.get('/').includes('href="' + base + path + id + '/"'), 'Front page does not link to ' + id);
  for (const { id } of topic.conditions) {
    const own = path + id + '/';
    assert(pages.get(own)?.includes('/cards' + path.slice(5, -1) + '/' + id + '.png"'), 'Missing own page or card for ' + own);
    assert(html.includes('href="' + base + own + '"'), 'No link to ' + own);
  }
  for (const { id } of topic.projects) {
    const own = '/projects' + path.slice(5) + id + '/';
    assert(pages.get(own)?.includes('/cards' + own.slice(0, -1) + '.png"'), 'Missing own page or card for ' + own);
    for (const from of ['/projects/', path]) assert(pages.get(from)?.includes('href="' + base + own + '"'), from + ' does not link to ' + own);
  }
  for (const [, id] of html.matchAll(/href="#([^"]+)"/g)) assert(html.includes('id="' + id + '"'), 'Broken link to #' + id + ' on ' + path);
}
for (const [path, html] of pages) for (const [, form] of html.matchAll(/issues\/new\?template=([a-z-]+\.yml)/g))
  assert(existsSync(join('.github/ISSUE_TEMPLATE', form)), 'Missing form ' + form + ' linked on ' + path);

// Every page has a preview image that exists.
for (const [path, html] of pages) {
  const image = html.match(/property="og:image" content="([^"]+)"/)?.[1];
  assert(image && existsSync(join('dist', new URL(image).pathname.slice(base.length))), 'Missing preview image on ' + path);
}

// Search engines: every page is in the sitemap, names itself as canonical, and has its own title, a description and valid structured data.
const sitemap = readdirSync('dist').filter((n) => /^sitemap-\d+\.xml$/.test(n)).map((n) => readFileSync(join('dist', n), 'utf8')).join('');
for (const path of editedPages) assert(pages.has(path), 'src/lib/last-changed.mjs names a page that does not exist: ' + path);
const lastmods = new Map([...sitemap.matchAll(/<loc>([^<]+)<\/loc><lastmod>([^<T]+)/g)].map(([, url, date]) => [url, date]));
const listed = new Set([...sitemap.matchAll(/<loc>([^<]+)<\/loc>/g)].map(([, url]) => url));
const titles = new Map();
for (const [path, html] of pages) {
  const canonical = html.match(/<link rel="canonical" href="([^"]+)"/)?.[1];
  assert(canonical && new URL(canonical).pathname === base + path, 'Wrong canonical address on ' + path);
  const archived = isArchived(path);
  assert.equal(listed.has(canonical), !archived, 'Wrongly in or out of the sitemap: ' + path);
  assert.equal(/<meta name="robots" content="noindex/.test(html), archived, 'Wrong search setting on ' + path);
  assert.equal(html.match(/<h1[ >]/g).length, 1, 'More than one main heading on ' + path);
  assert.match(html, /<meta name="description" content="[^"]{20,}"/, 'Missing description on ' + path);
  const title = html.match(/<title>([^<]+)<\/title>/)?.[1];
  assert(title && !titles.has(title), 'Same title on ' + path + ' and ' + titles.get(title));
  titles.set(title, path);
  const data = [...html.matchAll(/<script type="application\/ld\+json">([\s\S]*?)<\/script>/g)].map(([, json]) => JSON.parse(json));
  if (/^\/(gaps|projects)\/./.test(path)) assert.deepEqual(data.map((d) => d['@type']), ['BreadcrumbList', 'Article'], 'Missing structured data on ' + path);
  const modified = data.find((d) => d['@type'] === 'Article')?.dateModified;
  if (modified) assert.equal(lastmods.get(canonical), modified, 'Sitemap and page disagree on the last change of ' + path);
}
assert.equal(listed.size, [...pages.keys()].filter((path) => !isArchived(path)).length, 'The sitemap lists pages that do not exist');
const origin = new URL([...listed][0]).origin;
assert(readFileSync('dist/robots.txt', 'utf8').includes('Sitemap: ' + origin + base + '/sitemap-index.xml'), 'robots.txt does not name the sitemap');
for (const [, url] of readFileSync('dist/llms.txt', 'utf8').matchAll(/\]\(([^)]+)\)/g))
  assert(existsSync(join('dist', new URL(url).pathname.slice(base.length))), 'Broken link in llms.txt to ' + url);

// Text that does not fit runs into the edge of a card, so the edges must be plain background.
await Promise.all(readdirSync('dist/cards', { recursive: true }).filter((n) => n.endsWith('.png')).map(async (name) => {
  const { data, info } = await sharp(join('dist/cards', name)).removeAlpha().raw().toBuffer({ resolveWithObject: true });
  assert(info.width === 1200 && info.height === 630, 'Wrong card size ' + name);
  const near = (x, y) => [0, 1, 2].every((k) => Math.abs(data[(y * info.width + x) * info.channels + k] - data[k]) < 12);
  for (let y = 0; y < 630; y++) for (let x = 0; x < 1200; x++)
    if (x >= 1160 || y >= 610) assert(near(x, y), 'Text does not fit on card ' + name);
}));
