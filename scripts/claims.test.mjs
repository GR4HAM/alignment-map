import test from 'node:test';
import assert from 'node:assert/strict';
import { problems, sentences } from './claims.mjs';

const topic = () => ({
  conditions: [{ id: 'a', known: 'One study found it. Another did not.', gap: 'How often.', if_false: 'Harm.', sources: [{ url: 'https://x.org/1', found: 'It worked.' }] }],
  projects: [{ id: 'p', known: 'Known.', why: 'Why.', short: 's', test: 'Ask OpenAI for logs.', change: 'c', watch: 'w', who: 'w', full: { background: 'Back.', design: 'Plain design.' }, sources: [] }],
});
const checked = (t) => ({ claims: sentences(t).map((s) => ({ ...s, status: 'no claim' })) });

test('covers findings, source notes and any proposal naming an organisation', () => {
  assert.deepEqual(sentences(topic()).map((s) => s.text), ['One study found it.', 'Another did not.', 'How often.', 'It worked.', 'Known.', 'Why.', 'Ask OpenAI for logs.', 'Back.']);
});
test('an edited sentence needs a new check', () => {
  const t = topic(), ledger = checked(t);
  assert.equal(problems(t, ledger).missing.length, 0);
  t.conditions[0].sources[0].found = 'It worked well.';
  assert.deepEqual(problems(t, ledger).missing.map((s) => s.text), ['It worked well.']);
});
test('pointing a source note at another page needs a new check', () => {
  const t = topic(), ledger = checked(t);
  t.conditions[0].sources[0].url = 'https://x.org/2';
  assert.equal(problems(t, ledger).missing.length, 1);
});
test('flagged claims and support without a quote are rejected, the first backlog is counted', () => {
  const t = topic(), ledger = checked(t);
  ledger.claims[0].status = 'flagged'; ledger.claims[1].status = 'supported'; ledger.claims[2].status = 'unchecked';
  const p = problems(t, ledger);
  assert.deepEqual([p.missing.length, p.flagged.length, p.unchecked.length], [0, 2, 1]);
});
test('the reason for a changed rating needs a check, but a start entry has none', () => {
  const t = topic(), history = [{ condition: 'a', kind: 'start' }, { condition: 'a', kind: 'correction', why: 'We misread it.' }];
  assert.deepEqual(problems(t, checked(t), history).missing, [{ in: 'a', field: 'history', text: 'We misread it.' }]);
});
