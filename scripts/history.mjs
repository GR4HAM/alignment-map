// Why each evidence rating is what it is: content/history/<topic>.json is a dated list of changes for every condition.
// Sentences may be reworded freely. A changed rating, source list, name or definition needs an entry.
// Usage: node scripts/history.mjs          fail if a change has no entry, or a published entry was altered
//        node scripts/history.mjs --start  add a "start" entry for each condition that has no history yet
import { execFileSync } from 'node:child_process';
import { existsSync, mkdirSync, readFileSync, readdirSync, writeFileSync } from 'node:fs';
import { isDeepStrictEqual } from 'node:util';
import { pathToFileURL } from 'node:url';

// new evidence: a source was added, or one we cite was updated.   correction: we had it wrong.
// new meaning: the condition now says something else, so its line on a graph breaks here.
// same meaning: the name or definition was reworded only.         retired: the condition left the site.
const RATING_MAY_CHANGE = new Set(['new evidence', 'correction', 'new meaning']);
const KINDS = new Set(['start', 'same meaning', 'retired', ...RATING_MAY_CHANGE]);
const DIRECTIONS = new Set(['holds', 'mixed', 'fails']), AMOUNTS = new Set(['almost none', 'little', 'some', 'a lot']);
const isRating = (r) => AMOUNTS.has(r?.amount) && (r.amount === 'almost none' ? !('direction' in r) : DIRECTIONS.has(r.direction));
const say = (r) => [r?.direction, r?.amount].filter(Boolean).join(', ');
const FIELDS = new Set(['date', 'condition', 'kind', 'from', 'to', 'why', 'name', 'plain', 'sources', 'added', 'removed', 'updated']);
const isDate = (d) => /^\d{4}-\d\d-\d\d$/.test(d) && !Number.isNaN(Date.parse(d)) && new Date(d).toISOString().startsWith(d);
const urls = (c) => [...new Set(c.sources.map((s) => s.url))];

export const startEntry = (c, date) => ({ date, condition: c.id, kind: 'start', to: c.rating, name: c.name, plain: c.plain, sources: urls(c) });

// Replay the entries, then compare where they end with what the page says now.
export function problems(topic, history) {
  const out = [], state = new Map();
  let last = '';
  history.forEach((e, i) => {
    const bad = (m) => out.push(`entry ${i + 1} (${e.condition}, ${e.date}): ${m}`);
    for (const f of Object.keys(e)) if (!FIELDS.has(f)) bad(`unknown field "${f}"`);
    if (!KINDS.has(e.kind)) return bad(`unknown kind "${e.kind}"`);
    if (!isDate(e.date)) bad('the date must be YYYY-MM-DD');
    else if (e.date < last) bad('entries must be in date order, newest last');
    else last = e.date;
    const s = state.get(e.condition);
    if (e.kind === 'start') {
      if (s) return bad('this condition already has a start');
      if (!isRating(e.to) || !e.name || !e.plain || !Array.isArray(e.sources)) return bad('a start needs "to", "name", "plain" and "sources"');
      return void state.set(e.condition, { rating: e.to, name: e.name, plain: e.plain, sources: new Set(e.sources) });
    }
    if (!s) return bad('no start entry comes before this');
    if (s.retired) return bad('this condition was already retired');
    if (!e.why?.trim()) bad('say why');
    if (e.sources) bad('use "added", "removed" or "updated" for sources');
    if (e.kind === 'retired') return void (s.retired = true);
    if ('from' in e || 'to' in e) {
      if (!RATING_MAY_CHANGE.has(e.kind)) bad(`"${e.kind}" cannot change the rating`);
      if (!isRating(e.to) || isDeepStrictEqual(e.from, e.to)) bad('"from" and "to" must be two different ratings');
      if (!isDeepStrictEqual(e.from, s.rating)) bad(`"from" says ${say(e.from)}, but the rating was ${say(s.rating)}`);
      s.rating = e.to;
    }
    if (e.kind === 'new evidence' && !e.added?.length && !e.updated?.length) bad('new evidence must name a source in "added" or "updated"');
    if (e.kind.endsWith('meaning')) {
      if (!e.name && !e.plain) bad('give the new "name" or "plain"');
    } else if (e.name || e.plain) bad('use "same meaning" or "new meaning" when the name or definition changes');
    s.name = e.name ?? s.name;
    s.plain = e.plain ?? s.plain;
    for (const u of [...(e.removed ?? []), ...(e.updated ?? [])]) if (!s.sources.has(u)) bad(`not a source at that point: ${u}`);
    for (const u of e.added ?? []) if (s.sources.has(u)) bad(`already a source: ${u}`);
    e.removed?.forEach((u) => s.sources.delete(u));
    e.added?.forEach((u) => s.sources.add(u));
  });
  for (const c of topic.conditions) {
    const s = state.get(c.id), now = urls(c), bad = (m) => out.push(`${c.id}: ${m}`);
    if (!s) { bad('no history yet. For a new condition, run: npm run history -- --start'); continue; }
    if (s.retired) { bad('marked as retired but still on the page'); continue; }
    if (!isDeepStrictEqual(s.rating, c.rating)) bad(`rating is ${say(c.rating)}, but its history ends at ${say(s.rating)}`);
    for (const f of ['name', 'plain']) if (s[f] !== c[f]) bad(`"${f}" changed. Add a "same meaning" or "new meaning" entry`);
    for (const u of now) if (!s.sources.has(u)) bad(`source added without an entry: ${u}`);
    for (const u of s.sources) if (!now.includes(u)) bad(`source removed without an entry: ${u}`);
  }
  const live = new Set(topic.conditions.map((c) => c.id));
  for (const [id, s] of state) if (!s.retired && !live.has(id)) out.push(`${id}: left the page without a "retired" entry. Renaming an id loses its history`);
  return out;
}

export const altered = (published, history) => published.some((e, i) => !isDeepStrictEqual(e, history[i]));

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const read = (p) => (existsSync(p) ? JSON.parse(readFileSync(p, 'utf8')) : []);
  const git = (...args) => { try { return execFileSync('git', args, { encoding: 'utf8', stdio: ['ignore', 'pipe', 'ignore'] }); } catch { return null; } };
  const base = (git('merge-base', 'HEAD', 'origin/main') ?? 'HEAD').trim(); // the last published version this work started from
  const files = (dir) => (existsSync(dir) ? readdirSync(dir).filter((n) => n.endsWith('.json')) : []);
  const published = (git('ls-tree', '--name-only', base, 'content/history/') ?? '').split('\n').filter((p) => p.endsWith('.json')).map((p) => p.split('/').pop());
  let failed = false;
  for (const n of new Set([...files('content/gaps'), ...files('content/history'), ...published])) {
    const path = 'content/history/' + n;
    const topic = existsSync('content/gaps/' + n) ? read('content/gaps/' + n) : { conditions: [] };
    const history = read(path);
    if (process.argv[2] === '--start') {
      const have = new Set(history.map((e) => e.condition)), date = new Date().toLocaleDateString('sv');
      const fresh = topic.conditions.filter((c) => !have.has(c.id)).map((c) => startEntry(c, date));
      if (fresh.length) {
        mkdirSync('content/history', { recursive: true });
        writeFileSync(path, JSON.stringify([...history, ...fresh], null, 1) + '\n');
      }
      console.log(`${n}: started ${fresh.length} conditions.`);
      continue;
    }
    const found = problems(topic, history);
    if (altered(JSON.parse(git('show', `${base}:${path}`) ?? '[]'), history)) found.push('a published entry was changed or removed. Add a new entry instead');
    for (const p of found) console.error(`${n} · ${p}`);
    failed ||= found.length > 0;
    console.log(`${n}: ${history.length} history entries for ${topic.conditions.length} conditions.`);
  }
  if (failed) {
    console.error('\nEvery changed rating, source list, name or definition needs an entry in content/history/ saying why.');
    process.exit(1);
  }
}
