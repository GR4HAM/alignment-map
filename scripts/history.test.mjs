import test from 'node:test';
import assert from 'node:assert/strict';
import { altered, problems, startEntry } from './history.mjs';

const weak = { direction: 'fails', amount: 'some' }, mixed = { direction: 'mixed', amount: 'some' }, good = { direction: 'holds', amount: 'a lot' };
const topic = () => ({ conditions: [{ id: 'a', name: 'A', plain: 'A holds.', rating: weak, known: 'Old words.', sources: [{ url: 'https://x.org/1' }] }] });
const started = () => [startEntry(topic().conditions[0], '2026-12-23')];
const entry = (e) => ({ date: '2027-01-01', condition: 'a', why: 'Because.', ...e });

test('rewording what we know needs no entry', () => {
  const t = topic();
  t.conditions[0].known = 'New words.';
  assert.deepEqual(problems(t, started()), []);
});
test('a changed rating needs an entry with a source behind it', () => {
  const t = topic();
  t.conditions[0].rating = mixed;
  assert.match(problems(t, started())[0], /rating is mixed/);
  const change = entry({ kind: 'new evidence', from: weak, to: mixed });
  assert.match(problems(t, [...started(), change])[0], /must name a source/);
  assert.deepEqual(problems(t, [...started(), { ...change, updated: ['https://x.org/1'] }]), []);
  assert.deepEqual(problems(t, [...started(), { ...change, kind: 'correction' }]), []);
});
test('a wrong "from", a missing reason and a jump back in time are rejected', () => {
  const t = topic();
  t.conditions[0].rating = good;
  const found = problems(t, [...started(), { ...entry({ kind: 'correction', from: mixed, to: good }), why: '', date: '2026-01-01' }]);
  assert.equal(found.length, 3);
});
test('added and removed sources need an entry', () => {
  const t = topic();
  t.conditions[0].sources = [{ url: 'https://x.org/2' }];
  assert.equal(problems(t, started()).length, 2);
  assert.deepEqual(problems(t, [...started(), entry({ kind: 'new evidence', added: ['https://x.org/2'], removed: ['https://x.org/1'] })]), []);
});
test('a new definition must say whether the meaning changed, and rewording cannot move the rating', () => {
  const t = topic();
  t.conditions[0].plain = 'A always holds.';
  assert.match(problems(t, started())[0], /"plain" changed/);
  assert.deepEqual(problems(t, [...started(), entry({ kind: 'same meaning', plain: 'A always holds.' })]), []);
  t.conditions[0].rating = good;
  assert.match(problems(t, [...started(), entry({ kind: 'same meaning', plain: 'A always holds.', from: weak, to: good })])[0], /cannot change the rating/);
});
test('a condition cannot appear or vanish silently', () => {
  assert.match(problems(topic(), [])[0], /no history yet/);
  assert.match(problems({ conditions: [] }, started())[0], /left the page/);
  assert.deepEqual(problems({ conditions: [] }, [...started(), entry({ kind: 'retired' })]), []);
});
test('published entries can only be added to', () => {
  const old = started();
  assert.equal(altered(old, [...started(), entry({ kind: 'retired' })]), false);
  assert.equal(altered(old, []), true);
  assert.equal(altered(old, [{ ...old[0], to: good }]), true);
});
test('growing evidence in the same direction is a change too', () => {
  const t = topic(), more = { direction: 'fails', amount: 'a lot' };
  t.conditions[0].rating = more;
  assert.match(problems(t, started())[0], /rating is fails, a lot, but its history ends at fails, some/);
  assert.deepEqual(problems(t, [...started(), entry({ kind: 'new evidence', from: weak, to: more, updated: ['https://x.org/1'] })]), []);
});
