import type { TrustTier } from './schema';

export const TRUST_TIER_META: Record<
  TrustTier,
  { label: string; shortLabel: string; description: string; cssKey: string }
> = {
  0: {
    label: 'Staging Draft',
    shortLabel: 'Tier 0 · Staging',
    description: 'Single-LLM draft. Never published to the live site.',
    cssKey: 'tier-0',
  },
  1: {
    label: 'AI Cross-Checked',
    shortLabel: 'Tier 1 · AI Cross-Checked',
    description:
      'A separate AI audit is documented for this map record.',
    cssKey: 'tier-1',
  },
  2: {
    label: 'Human Verified',
    shortLabel: 'Tier 2 · Human Verified',
    description:
      'Verified against primary sources by an approved human reviewer. Automated edits are blocked.',
    cssKey: 'tier-2',
  },
  3: {
    label: 'Disputed / Multi-Review',
    shortLabel: 'Tier 3 · Disputed',
    description:
      'Approved human reviewers recorded competing interpretations. Automated edits are blocked.',
    cssKey: 'tier-3',
  },
};

/** Currency is set by the build after checking the actual assessment and its sources. */
export const passedAudit = (audit?: { agreement: string; current?: boolean } | false | null) =>
  Boolean(audit && audit.current && ['agreed', 'agreed_with_caveats'].includes(audit.agreement));
