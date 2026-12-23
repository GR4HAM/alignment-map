// Every factual sentence on a gap page needs an entry in content/claims/<topic>.json showing what it was checked against.
// Usage: node scripts/claims.mjs          fail if a sentence was added or edited without a check
//        node scripts/claims.mjs --list   print the sentences in scope as JSON, for the checker
import { existsSync, readFileSync, readdirSync } from 'node:fs';
import { pathToFileURL } from 'node:url';

// Proposals (a project's test, design or decision) state no finding, so they are in scope only when they name an organisation.
const ALWAYS = new Set(['known', 'gap', 'why', 'full background']);
const ORG = /OpenAI|Anthropic|\bMETR\b|Google|DeepMind|Microsoft|NVIDIA|\bMeta\b|Security Institute|\bAISI\b|Apollo|Redwood|Claude|ChatGPT|\bGPT|Gemini|Codex|Mythos|Llama|Qwen|DeepSeek|\bxAI\b|Amazon|\bNIST\b/;
const split = (s) => s.replaceAll('\n\n', ' ').split(/(?<=[.!?])\s+(?=[A-Z“"])/).filter(Boolean);
const FIELDS = {
  conditions: ['known', 'gap', 'if_false'],
  projects: ['known', 'why', 'short', 'test', 'change', 'watch', 'who'],
};

// history: content/history/<topic>.json. The reasons for a changed rating are shown on the page, so they are checked too.
export function sentences(topic, history = []) {
  const out = [];
  for (const kind of ['conditions', 'projects']) for (const r of topic[kind]) {
    const add = (field, value, url) => split(value).forEach((text) => out.push({ in: r.id, field, ...(url && { url }), text }));
    for (const f of FIELDS[kind]) if (ALWAYS.has(f) || ORG.test(r[f])) add(f, r[f]);
    for (const [f, v] of Object.entries(r.full ?? {})) if (ALWAYS.has('full ' + f) || ORG.test(v)) add('full ' + f, v);
    for (const s of r.sources) add('source note', s.found, s.url);
    if (kind === 'conditions') for (const e of history) if (e.condition === r.id && e.why) add('history', e.why);
  }
  return out;
}
export const claimKey = (c) => [c.in, c.field, c.url ?? '', c.text].join('\0');

export function problems(topic, ledger, history = []) {
  const known = new Map(ledger.claims.map((c) => [claimKey(c), c]));
  const out = { missing: [], flagged: [], unchecked: [] };
  for (const s of sentences(topic, history)) {
    const c = known.get(claimKey(s));
    if (!c) out.missing.push(s);
    else if (c.status === 'flagged' || (c.status === 'supported' && !c.proof?.length)) out.flagged.push(s);
    else if (c.status === 'unchecked') out.unchecked.push(s);
  }
  return out;
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const read = (p) => JSON.parse(readFileSync(p, 'utf8'));
  const past = (n) => (existsSync('content/history/' + n) ? read('content/history/' + n) : []);
  const topics = readdirSync('content/gaps').filter((n) => n.endsWith('.json'));
  if (process.argv[2] === '--list') {
    console.log(JSON.stringify(Object.fromEntries(topics.map((n) => [n.slice(0, -5), sentences(read('content/gaps/' + n), past(n))]))));
  } else {
    let failed = false;
    for (const n of topics) {
      const path = 'content/claims/' + n;
      const topic = read('content/gaps/' + n);
      const p = problems(topic, existsSync(path) ? read(path) : { claims: [] }, past(n));
      for (const kind of ['missing', 'flagged']) for (const s of p[kind]) {
        failed = true;
        console.error(`${n} · ${s.in} · ${s.field} · ${kind === 'missing' ? 'changed or new, not checked' : 'check found a problem'}: ${s.text}`);
      }
      console.log(`${n}: ${sentences(topic, past(n)).length} factual sentences, ${p.unchecked.length} still waiting for their first check.`);
    }
    if (failed) {
      console.error('\nA maintainer needs to check these sentences against their sources before this can be published.');
      process.exit(1);
    }
  }
}
