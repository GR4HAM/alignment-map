// Compare both sides of evidence edits so removed and redirected links also trigger review.
import { execFileSync } from 'node:child_process';
import { readFileSync, readdirSync, existsSync } from 'node:fs';
import yaml from 'js-yaml';
const git = (...args) => execFileSync('git', args, { encoding: 'utf8' }).trim();
const base = process.argv[2] || 'HEAD';
const before = new Set(git('ls-tree', '-r', '--name-only', base, '--', 'content/evidence').split('\n'));
const changed = git('diff', '--no-renames', '--name-only', base, '--', 'content/evidence');
const added = git('ls-files', '--others', '--exclude-standard', '--', 'content/evidence');
const affected = new Set();
const changedEvidence = new Set();
const metadata = (text) => yaml.load(text.split(/^---\s*$/m)[1]);
for (const path of new Set([...changed.split('\n'), ...added.split('\n')])) {
  const evidenceFile = path.match(/\/(E-\d+)\.md$/);
  if (!evidenceFile) continue;
  const old = before.has(path) ? git('show', base + ':' + path) : '';
  const current = existsSync(path) ? readFileSync(path, 'utf8').trim() : '';
  if (old === current) continue;
  changedEvidence.add(evidenceFile[1]);
  for (const record of [old, current].filter(Boolean)) {
    for (const link of metadata(record).links) affected.add(link.target);
  }
}
for (const file of readdirSync('content/questions').filter((f) => /^Q-\d+\.md$/.test(f))) {
  const question = metadata(readFileSync('content/questions/' + file, 'utf8'));
  if (
    question.related_hypotheses.some((h) => affected.has(h)) ||
    question.reviewed_sources?.some(({ evidence_id }) => changedEvidence.has(evidence_id)) ||
    changedEvidence.has(question.prior_work?.evidence_id)
  ) affected.add(question.id);
}
for (const file of readdirSync('content/experiments').filter((f) => /^X-\d+\.md$/.test(f))) {
  const experiment = metadata(readFileSync('content/experiments/' + file, 'utf8'));
  const { tests = [], distinguishes = [], replicates = [] } = experiment.targets;
  if (
    [...tests, ...distinguishes].some((id) => affected.has(id)) ||
    replicates.some((id) => changedEvidence.has(id)) ||
    changedEvidence.has(experiment.prior_work?.evidence_id)
  ) {
    affected.add(experiment.id);
  }
}
const message = affected.size
  ? 'Evidence changed. Check the assessments for ' + [...affected].sort().join(', ') + '.'
  : 'No evidence changes.';
console.log((process.env.GITHUB_ACTIONS ? '::notice::' : '') + message);
