import { describe, expect, test } from 'vitest';
import { z } from 'zod';

import overview from '../../../../../contract/examples/read-overview.json';
import sessions from '../../../../../contract/examples/read-sessions.json';
import workstream from '../../../../../contract/examples/read-workstream.json';
import {
  Milestones,
  NotFound,
  Overview,
  Pulls,
  System,
  Sessions,
  Timestamp,
  Unattached,
  Workstream,
} from './schemas.ts';
import { exampleItem } from '../test/fakeWorkstreamsApi.ts';

const EPIC = 'acme/rocket#1';

// Every read example that is committed, found by name: a new `read-*.json` with no schema here
// fails the first test below instead of going unparsed.
const committed = import.meta.glob<unknown>('../../../../../contract/examples/read-*.json', {
  eager: true,
  import: 'default',
});
const examples = Object.entries(committed).map(
  ([path, body]) => [path.replace(/^.*\//, ''), body] as const,
);

const schemas: Record<string, z.ZodType> = {
  'read-overview.json': Overview,
  'read-workstream.json': Workstream,
  'read-sessions.json': Sessions,
  'read-milestones.json': Milestones,
  'read-pulls.json': Pulls,
  'read-system.json': System,
};

describe('the committed examples', () => {
  test('there is one per endpoint, and a schema for each', () => {
    expect(examples.map(([name]) => name).sort()).toEqual(Object.keys(schemas).sort());
  });

  test.each(examples)('%s parses, and nothing is dropped', (name, body) => {
    expect(schemas[name]?.parse(body)).toEqual(body);
  });

  test.each(examples)('%s is refused with an unknown field', (name, body) => {
    const fields = z.record(z.string(), z.unknown()).parse(body);
    expect(schemas[name]?.safeParse({ ...fields, extra: 1 }).success).toBe(false);
  });
});

test('the overview example says what the design says it shows', () => {
  const parsed = Overview.parse(overview);
  expect(parsed.counts.workstreams).toBe(1);
  expect(parsed.freshness.sessions?.complete).toBe(false);
  expect(parsed.attention.map((item) => item.severity)).toEqual([
    ...Array<string>(3).fill('act'),
    ...Array<string>(4).fill('watch'),
  ]);
});

test('a source that never reported is null, not missing', () => {
  const never = { ...overview, freshness: { github: null, sessions: null, system: null } };
  expect(Overview.parse(never).freshness.github).toBeNull();
  expect(Overview.safeParse({ ...overview, freshness: {} }).success).toBe(false);
});

test("each source's freshness names its stale limit, and an answer without one is refused", () => {
  const { freshness } = Overview.parse(overview);
  expect(freshness.github?.stale_after_s).toBe(1800);
  expect(freshness.sessions?.stale_after_s).toBe(900);
  const without = Object.fromEntries(
    Object.entries(overview.freshness.github).filter(([key]) => key !== 'stale_after_s'),
  );
  const old = { ...overview, freshness: { ...overview.freshness, github: without } };
  expect(Overview.safeParse(old).success).toBe(false);
  const zero = { ...overview.freshness.github, stale_after_s: 0 };
  expect(
    Overview.safeParse({ ...overview, freshness: { ...overview.freshness, github: zero } }).success,
  ).toBe(false);
});

test("a card's progress carries its gap, and one without is refused", () => {
  const card = exampleItem(Overview.parse(overview).workstreams, EPIC);
  expect(card.progress).toEqual({ total: 4, completed: 1, missing: 0 });
  const raw = exampleItem(overview.workstreams, EPIC);
  const without = { ...raw, progress: { total: 4, completed: 1 } };
  expect(Overview.safeParse({ ...overview, workstreams: [without] }).success).toBe(false);
});

test("a workstream's 404 is its detail beside the freshness, and nothing else", () => {
  const body = { detail: 'acme/rocket#9 is not a workstream', freshness: overview.freshness };
  expect(NotFound.parse(body)).toEqual(body);
  expect(
    NotFound.parse({ ...body, freshness: { github: null, sessions: null, system: null } })
      .freshness,
  ).toEqual({ github: null, sessions: null, system: null });
  expect(NotFound.safeParse({ detail: 'Not Found' }).success).toBe(false);
  expect(NotFound.safeParse({ ...body, extra: 1 }).success).toBe(false);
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

test('a timestamp with a fraction of a second is refused wherever it sits', () => {
  const card = exampleItem(overview.workstreams, EPIC);
  const fractional = {
    ...overview,
    workstreams: [{ ...card, last_activity_at: '2026-01-01T11:58:00.000Z' }],
  };
  expect(Overview.safeParse(fractional).success).toBe(false);
});

test('unattached sessions with no repo are a row whose repo is null (G8)', () => {
  const row = { repo: null, open_issues: 0, open_pulls: 0, live_sessions: 2 };
  expect(Unattached.parse(row).repo).toBeNull();
  expect(Overview.parse({ ...overview, unattached: [row] }).unattached).toEqual([row]);
});

test('the sessions answer counts the sessions the tool cannot classify, or says it cannot (D16)', () => {
  expect(Sessions.parse(sessions).state_unknown).toBe(2);
  expect(Sessions.parse({ ...sessions, state_unknown: 0 }).state_unknown).toBe(0);
  // Null is "not known" (no snapshot, or one stored before the count): an answer, unlike no key.
  expect(Sessions.parse({ ...sessions, state_unknown: null }).state_unknown).toBeNull();
  const without = { freshness: sessions.freshness, teams: sessions.teams };
  for (const body of [
    without,
    { ...sessions, state_unknown: -1 },
    { ...sessions, state_unknown: 1.5 },
  ]) {
    expect(Sessions.safeParse(body).success).toBe(false);
  }
});

test('the trees are parsed all the way down', () => {
  const lead = exampleItem(sessions.teams, '11111111-1111-4111-8111-111111111111');
  const child = exampleItem(lead.children, '22222222-2222-4222-8222-222222222222');
  const deep = {
    ...sessions,
    teams: [{ ...lead, children: [{ ...child, state: 'sleeping' }] }],
  };
  expect(Sessions.safeParse(deep).success).toBe(false);

  const issue = exampleItem(workstream.tree.children, 'acme/rocket#2');
  const tree = { ...workstream.tree, children: [{ ...issue, children: [{ ref: 'nope' }] }] };
  expect(Workstream.safeParse({ ...workstream, tree }).success).toBe(false);
});

test('a url that is not on github.com is refused (D12)', () => {
  const card = exampleItem(overview.workstreams, EPIC);
  const elsewhere = { ...overview, workstreams: [{ ...card, url: 'https://example.com/x' }] };
  expect(Overview.safeParse(elsewhere).success).toBe(false);
});

test('a session directory is a name, never a path', () => {
  const session = exampleItem(workstream.sessions, '44444444-4444-4444-8444-444444444444');
  for (const repo_dir of ['a/b', '..', '.']) {
    const moved = { ...workstream, sessions: [{ ...session, repo_dir }] };
    expect(Workstream.safeParse(moved).success, repo_dir).toBe(false);
  }
});
