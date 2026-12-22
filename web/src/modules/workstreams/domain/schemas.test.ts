import { expect, test } from 'vitest';

import overview from '../../../../../contract/examples/read-overview.json';
import { Overview, Timestamp } from './schemas.ts';

test('the committed overview example parses', () => {
  const parsed = Overview.parse(overview);
  expect(parsed.counts.workstreams).toBe(1);
  expect(parsed.freshness.sessions?.complete).toBe(false);
});

test('a source that never reported is null, not missing', () => {
  const never = { ...overview, freshness: { github: null, sessions: null } };
  expect(Overview.parse(never).freshness.github).toBeNull();
  expect(Overview.safeParse({ ...overview, freshness: {} }).success).toBe(false);
});

test('a timestamp is UTC to the second, as the contract has it', () => {
  expect(Timestamp.parse('2026-01-01T12:00:00Z')).toBe('2026-01-01T12:00:00Z');
  for (const wrong of [
    '2026-01-01T12:00:00.000Z',
    '2026-01-01T12:00:00.5Z',
    '2026-01-01T12:00Z',
    '2026-01-01T12:00:00+00:00',
    '2026-01-01T13:00:00+01:00',
    '2026-01-01T12:00:00',
    '2026-01-01 12:00:00Z',
    '2026-01-01',
    '2026-13-01T12:00:00Z',
  ]) {
    expect(Timestamp.safeParse(wrong).success, wrong).toBe(false);
  }
});

test('an unknown field is refused', () => {
  expect(Overview.safeParse({ ...overview, extra: 1 }).success).toBe(false);
});
