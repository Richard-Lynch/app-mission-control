import { expect, test } from 'vitest';

import overview from '../../../../../contract/examples/read-overview.json';
import { Overview } from './schemas.ts';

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

test('an unknown field is refused', () => {
  expect(Overview.safeParse({ ...overview, extra: 1 }).success).toBe(false);
});
