import type { GraphEdgePayload } from './graph';
import type { GapProject, GapRating, TrustTier } from './schema';
import { TRUST_TIER_META } from './trust';

export function topic(cluster: string) {
  if (cluster === 'evals-redteaming') return 'Evaluations & red teaming';
  return cluster.replaceAll('-', ' ').replace(/^./, (c) => c.toUpperCase());
}

export function reviewKey(tier: TrustTier, hasAudit: boolean) {
  return tier === 1 && !hasAudit ? 'unrecorded' : String(tier);
}

export function reviewMeta(tier: TrustTier, hasAudit: boolean) {
  return reviewKey(tier, hasAudit) === 'unrecorded'
    ? {
        label: 'Review pending',
        shortLabel: 'Tier 1 · Review pending',
        description: 'A current independent AI check is missing, out of date or unresolved.',
        cssKey: 'neutral',
      }
    : TRUST_TIER_META[tier];
}

export function trustLabel(tier: TrustTier, hasAudit: boolean, compact = true) {
  const meta = reviewMeta(tier, hasAudit);
  return compact ? meta.label : meta.shortLabel;
}

export const edgeColors: Record<GraphEdgePayload['relation'], string> = {
  supports: 'var(--supports)',
  challenges: 'var(--challenges)',
  inconclusive: 'var(--ink-muted)',
  // Legacy relations, retained until the applicability migration is complete.
  limits_scope: 'var(--limits)',
  indirect: 'var(--ink-muted)',
  refines: 'var(--ink-muted)',
  depends_on: 'var(--ink-muted)',
  conflicts_with: 'var(--challenges)',
  competes_for_decision: 'var(--limits)',
  tests: 'var(--accent)',
  distinguishes: 'var(--accent)',
  replicates: 'var(--accent)',
  asks_about: 'var(--accent)',
};

export function edgeLabel(edge: GraphEdgePayload) {
  return edge.applicability ? `${edge.label} · ${edge.applicability}` : edge.label;
}

export const ratingLabel = ({ direction, amount }: GapRating) =>
  direction ? `${direction[0].toUpperCase()}${direction.slice(1)}, ${amount === 'little' ? 'a little' : amount} evidence`.replace('a lot evidence', 'a lot of evidence') : 'No direct evidence';
// What a set of ratings adds up to, for the front page and topic pages.
export function ratingSummary(ratings: GapRating[]) {
  const count = (d: GapRating['direction']) => ratings.filter((r) => r.direction === d).length;
  const [holds, mixed, fails] = [count('holds'), count('mixed'), count('fails')];
  const none = ratings.length - holds - mixed - fails;
  return [
    holds ? `The evidence mostly supports ${holds} of them.` : 'The evidence does not yet show that any of them holds.',
    fails && `It mostly points against ${fails}.`,
    mixed && `It is mixed for ${mixed}.`,
    none && `We found no direct evidence for ${none}.`,
  ].filter(Boolean).join(' ');
}
// The rating in words, as an answer to the condition's question. Wording follows the definitions on the method page.
export function shortAnswer({ direction, amount }: GapRating) {
  if (!direction) return 'Unknown. We found no direct test or documented case.';
  const answer = amount === 'little'
    ? { holds: 'Early evidence points to yes', mixed: 'Not clear yet', fails: 'Early evidence points to no' }
    : { holds: 'Mostly yes', mixed: 'It depends', fails: 'Mostly no' };
  const reason = { holds: 'Direct evidence mostly shows this is true.', mixed: 'Direct evidence disagrees, or the answer depends on the setting.', fails: 'Direct evidence mostly shows this is not true.' };
  const much = { 'almost none': '', little: 'There is only a little of it.', some: 'There is some of it, but mostly artificial, from one group or from few companies.', 'a lot': 'There is a lot of it, including from real use.' };
  return `${answer[direction]}. ${reason[direction]} ${much[amount]}`;
}
// Shared cards and previews are read without the sources, so leave out sentences that name a company.
export const gapForSharing = (gap: string) =>
  gap.split(/(?<=[.?!]) (?=[A-Z])/).filter((s) => !/\b(Anthropic|OpenAI|Google|DeepMind|Meta|Microsoft|xAI|METR|Apollo)\b/.test(s)).join(' ') || gap;
export const countLabel = (n: number, singular: string, plural = singular + 's') =>
  n + ' ' + (n === 1 ? singular : plural);

const normalizeSearch = (text: string) =>
  text.toLowerCase()
    .normalize('NFKD').replace(/\p{M}/gu, '')
    .replace(/(?:https?:\/\/(?:dx\.)?doi\.org\/|\b(?:arxiv|doi):\s*)/g, '')
    .replace(/(\b\d{4}\.\d{4,5})v\d+\b/g, '$1')
    .replace(/[‐‑‒–—-]/g, ' ')
    .trim();

export const matches = (text: string, query: string) => {
  const searchable = normalizeSearch(text);
  return normalizeSearch(query).split(/\s+/).every((word) => searchable.includes(word));
};

export const projectWho = { independent: 'Independent researchers', university: 'University', government: 'Government institute', lab: 'AI lab', company: 'Company' };
export const projectAccess = { public: 'Public models or data', paid: 'Paid model access', company: 'Company records or systems', lab: 'Unreleased or saved lab models' };
export const tagList = (keys: string[], names: Record<string, string>) =>
  keys.map((k, i) => (i ? names[k][0].toLowerCase() + names[k].slice(1) : names[k])).join(', ').replaceAll('aI lab', 'AI lab');
export const projectSections = (p: GapProject) => ({
  short: [['Why it matters', p.why], ['What we know', p.known], ['How to test it', p.test], ['What could change', p.change], ['How it could mislead', p.watch], ['Who could run it', p.who]],
  full: [['Question', p.full.question], ['Background', p.full.background], ['Design', p.full.design], ['What each result would mean', p.full.outcomes], ['Decision', p.full.decision], ['Main risk', p.full.risk]],
});
export const longDate = (d: string) => new Date(d + 'T00:00:00Z').toLocaleDateString('en-GB', { day: 'numeric', month: 'long', year: 'numeric', timeZone: 'UTC' });

const accessLevels = ['public', 'paid', 'company', 'lab'];
// Can these people, with at most this access, do the full study or only the smaller version? Empty means no limit.
// Who and access must fit the same version: a university may lead a study only a company has the records for.
export function projectFit(tags: GapProject['tags'], who: string, access: string) {
  const fits = (people: string[], needs: string[]) =>
    (!who || people.includes(who)) && (!access || needs.every((n) => accessLevels.indexOf(n) <= accessLevels.indexOf(access)));
  if (fits(tags.lead, tags.access)) return 'full';
  return tags.smaller && fits(tags.smaller.who, tags.smaller.access) ? 'smaller' : null;
}
