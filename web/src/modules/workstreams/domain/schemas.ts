// The workstreams module's data (domain): zod schemas, the one source of each type. Framework-free:
// it imports zod and nothing else (eslint.base.js).
//
// The contract is the python half's models (modules/workstreams/domain/models.py, design section 5)
// and the examples in contract/examples/, which schemas.test.ts parses with these schemas. This is
// the scaffolding: freshness and the overview's counts are exact; the web stream adds the shapes of
// the lists below and of the other four endpoints here.
import { z } from 'zod';

/**
 * RFC 3339 in UTC to the second: `2026-01-01T12:00:00Z`. As strict as the contract's `Timestamp`:
 * no offset, and (precision 0) no fraction of a second.
 */
export const Timestamp = z.iso.datetime({ precision: 0 });

export const SnapshotError = z.strictObject({ target: z.string(), message: z.string() });

export const SourceFreshness = z.strictObject({
  collected_at: Timestamp,
  age_s: z.int().nonnegative(),
  stale: z.boolean(),
  complete: z.boolean(),
  errors: z.array(SnapshotError),
});
export type SourceFreshness = z.infer<typeof SourceFreshness>;

/** Beside the payload of every response; a source that has never reported is null. */
export const Freshness = z.strictObject({
  github: SourceFreshness.nullable(),
  sessions: SourceFreshness.nullable(),
});
export type Freshness = z.infer<typeof Freshness>;

export const Counts = z.strictObject({
  workstreams: z.int().nonnegative(),
  open_issues: z.int().nonnegative(),
  open_pulls: z.int().nonnegative(),
  live_sessions: z.int().nonnegative(),
  attention_act: z.int().nonnegative(),
  attention_watch: z.int().nonnegative(),
});
export type Counts = z.infer<typeof Counts>;

/** A1, GET /api/workstreams/overview: the python half's `OverviewResponse`. */
export const Overview = z.strictObject({
  freshness: Freshness,
  counts: Counts,
  attention: z.array(z.unknown()),
  workstreams: z.array(z.unknown()),
  unattached: z.array(z.unknown()),
});
export type Overview = z.infer<typeof Overview>;
