// Mirrors src/cortex/shared/access.py CONSENT_OPTIONS in order. Contract test
// reads the Python tuple and fails on any drift.
export const CONSENT_OPTIONS = [
  "approve",
  "approve for this session",
  "deny",
] as const;

export const CONSENT_LABELS = CONSENT_OPTIONS;

export type ConsentLabel = (typeof CONSENT_OPTIONS)[number];
