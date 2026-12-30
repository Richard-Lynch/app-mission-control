import { describe, expect, test } from 'vitest';

import pullsExample from '../../../../../contract/examples/read-pulls.json';
import sessionsExample from '../../../../../contract/examples/read-sessions.json';
import workstreamExample from '../../../../../contract/examples/read-workstream.json';
import {
  ANSWER_BACKSTOP_S,
  POLL_MS,
  SESSION_FILTERS,
  answeredAt,
  countMatches,
  doubts,
  emptyText,
  filterTeams,
  flattenIssues,
  flattenTeams,
  formatDate,
  formatDuration,
  groupPulls,
  formatDisk,
  formatMemory,
  healthOf,
  isLive,
  isRefreshed,
  isSessionFilter,
  notAWorkstreamText,
  plural,
  progressText,
  pullGroup,
  refFromPath,
  refPath,
  secondsSince,
  shownHealth,
  sourceRefreshed,
  unhealthy,
} from './rules.ts';
import { exampleItem } from '../test/fakeWorkstreamsApi.ts';
import type { Pull, SourceFreshness } from './schemas.ts';
import { Pulls, SessionState, Sessions, Workstream } from './schemas.ts';

const current: SourceFreshness = {
  collected_at: '2026-01-01T12:00:00Z',
  age_s: 60,
  stale: false,
  stale_after_s: 900,
  complete: true,
  errors: [],
};
const partial = { ...current, complete: false };
const stale = { ...current, stale: true };

describe('health', () => {
  test('never, stale, partial, current', () => {
    expect(healthOf(null)).toBe('never');
    expect(healthOf(stale)).toBe('stale');
    expect(healthOf(partial)).toBe('partial');
    expect(healthOf(current)).toBe('current');
  });

  test('stale outranks partial', () => {
    expect(healthOf({ ...stale, complete: false })).toBe('stale');
  });

  test("a source counts as refreshed until its snapshot passes the source's own stale limit", () => {
    expect(POLL_MS).toBe(30_000);
    // 880 s old when answered, against a limit of 900 s: 20 s later it is at the limit.
    const old = { ...current, age_s: 880 };
    expect(sourceRefreshed(old, 0, false)).toBe(true);
    expect(sourceRefreshed(old, 20, false)).toBe(true);
    expect(sourceRefreshed(old, 21, false)).toBe(false);
    // The limit is the source's, as the API says it: no number of the page's own.
    const slow = { ...old, stale_after_s: 1800 };
    expect(sourceRefreshed(slow, 21, false)).toBe(true);
    expect(sourceRefreshed({ ...slow, age_s: 1780 }, 20, false)).toBe(true);
    expect(sourceRefreshed({ ...slow, age_s: 1780 }, 21, false)).toBe(false);
    expect(sourceRefreshed({ ...partial, age_s: 880 }, 21, false)).toBe(false);
  });

  test('an answer older than two poll intervals counts for no source, however far from its limit', () => {
    expect(ANSWER_BACKSTOP_S).toBe((2 * POLL_MS) / 1000);
    // 60 s old against 900 s: the source's own limit is 14 minutes away.
    expect(sourceRefreshed(current, ANSWER_BACKSTOP_S, false)).toBe(true);
    expect(sourceRefreshed(current, ANSWER_BACKSTOP_S + 1, false)).toBe(false);
    expect(sourceRefreshed(partial, ANSWER_BACKSTOP_S + 1, false)).toBe(false);
    expect(
      isRefreshed({ github: current, sessions: current, system: null }, ANSWER_BACKSTOP_S, false),
    ).toBe(true);
    expect(
      isRefreshed(
        { github: current, sessions: current, system: null },
        ANSWER_BACKSTOP_S + 1,
        false,
      ),
    ).toBe(false);
    // What is shown for it is "not refreshed", never the "current" of a long time ago.
    expect(shownHealth(current, sourceRefreshed(current, 1200, false))).toBe('unrefreshed');
  });

  test('a failed refresh ends it at once, whatever the limit', () => {
    expect(sourceRefreshed(current, 0, true)).toBe(false);
    expect(sourceRefreshed(null, 0, true)).toBe(false);
    expect(isRefreshed({ github: current, sessions: current, system: null }, 0, true)).toBe(false);
  });

  test('a source that was stale already, or never reported, has no limit left to pass', () => {
    expect(sourceRefreshed(stale, ANSWER_BACKSTOP_S, false)).toBe(true);
    expect(sourceRefreshed(null, ANSWER_BACKSTOP_S, false)).toBe(true);
    expect(
      isRefreshed({ github: stale, sessions: null, system: null }, ANSWER_BACKSTOP_S, false),
    ).toBe(true);
    // An old answer is an old answer for them too: the rows under it are from before. They are
    // still shown as what they were, which is already the worse news.
    expect(isRefreshed({ github: stale, sessions: null, system: null }, 100_000, false)).toBe(
      false,
    );
    expect(shownHealth(stale, sourceRefreshed(stale, 100_000, false))).toBe('stale');
    expect(shownHealth(null, sourceRefreshed(null, 100_000, false))).toBe('never');
  });

  test('the answer as a whole is refreshed while every source is: the first limit passed ends it', () => {
    const freshness = {
      github: { ...current, age_s: 880, stale_after_s: 1800 },
      sessions: { ...current, age_s: 880 },
      system: null,
    };
    expect(isRefreshed(freshness, 0, false)).toBe(true);
    expect(isRefreshed(freshness, 20, false)).toBe(true);
    expect(isRefreshed(freshness, 21, false)).toBe(false);
    expect(isRefreshed({ ...freshness, sessions: null }, 21, false)).toBe(true);
    expect(isRefreshed({ ...freshness, sessions: null }, 61, false)).toBe(false);
  });

  test("a workstream's 404 is 'not a workstream' only over current GitHub data", () => {
    const id = 'acme/rocket#9';
    const gone =
      'acme/rocket#9 is not a workstream: it may be closed, or have no sub-issues any more.';
    const held = 'acme/rocket#9 is not among the workstreams the app holds. But';
    const after = 'so it may still be one: collect GitHub again to know.';
    expect(notAWorkstreamText(id, { github: current, sessions: current, system: null })).toBe(gone);
    // Sessions say nothing of what is a workstream: their state does not change the sentence.
    expect(notAWorkstreamText(id, { github: current, sessions: null, system: null })).toBe(gone);
    expect(notAWorkstreamText(id, { github: current, sessions: partial, system: null })).toBe(gone);
    expect(notAWorkstreamText(id, { github: null, sessions: current, system: null })).toBe(
      `${held} GitHub has never reported, ${after}`,
    );
    expect(notAWorkstreamText(id, { github: partial, sessions: current, system: null })).toBe(
      `${held} GitHub data is partial, ${after}`,
    );
    expect(notAWorkstreamText(id, { github: stale, sessions: current, system: null })).toBe(
      `${held} GitHub data is stale, ${after}`,
    );
  });

  test('progress in words: a gap is always said, and 0 of 0 with a gap is not known', () => {
    expect(progressText(1, 4, 'issue')).toBe('1 of 4 issues done');
    expect(progressText(0, 0, 'issue')).toBe('0 of 0 issues done');
    expect(progressText(0, 1, 'issue', 0)).toBe('0 of 1 issue done');
    expect(progressText(1, 4, 'issue', 2)).toBe(
      '1 of 4 issues done, and 2 sub-issues not in the snapshot',
    );
    expect(progressText(0, 0, 'issue', 5)).toBe(
      'Progress not known: 5 sub-issues not in the snapshot',
    );
    expect(progressText(0, 0, 'issue', 1)).toBe(
      'Progress not known: 1 sub-issue not in the snapshot',
    );
  });

  test('once the answer is not refreshed, current and partial are shown as not refreshed', () => {
    expect(shownHealth(current, true)).toBe('current');
    expect(shownHealth(partial, true)).toBe('partial');
    expect(shownHealth(current, false)).toBe('unrefreshed');
    expect(shownHealth(partial, false)).toBe('unrefreshed');
  });

  test('stale and never reported are already the worse news, refreshed or not', () => {
    for (const refreshed of [true, false]) {
      expect(shownHealth(stale, refreshed)).toBe('stale');
      expect(shownHealth(null, refreshed)).toBe('never');
    }
  });

  test('only the sources that are not current are unhealthy', () => {
    expect(unhealthy({ github: current, sessions: current, system: null })).toEqual([]);
    expect(unhealthy({ github: stale, sessions: null, system: null })).toEqual([
      { source: 'github', health: 'stale' },
      { source: 'sessions', health: 'never' },
    ]);
    expect(unhealthy({ github: current, sessions: partial, system: null }, ['github'])).toEqual([]);
  });

  test('doubts are said in words', () => {
    expect(
      doubts({ github: partial, sessions: null, system: null }, ['github', 'sessions']),
    ).toEqual(['GitHub data is partial', 'Sessions has never reported']);
  });

  test('an empty list is only called empty when its sources are current', () => {
    expect(emptyText('None.', { github: current, sessions: null, system: null }, ['github'])).toBe(
      'None.',
    );
    expect(
      emptyText('None.', { github: stale, sessions: null, system: null }, ['github', 'sessions']),
    ).toBe(
      'None. But GitHub data is stale and Sessions has never reported, so this may not be all.',
    );
  });
});

describe('time', () => {
  test("the app's clock when it answered is collected_at plus age_s", () => {
    const noon = Date.parse('2026-01-01T12:01:00Z');
    expect(answeredAt({ github: current, sessions: null, system: null })).toBe(noon);
    expect(answeredAt({ github: null, sessions: { ...current, age_s: 0 }, system: null })).toBe(
      noon - 60_000,
    );
    expect(answeredAt({ github: null, sessions: null, system: null })).toBeNull();
  });

  test('seconds since a timestamp never go below zero', () => {
    const at = '2026-01-01T12:00:00Z';
    expect(secondsSince(at, Date.parse(at) + 90_500)).toBe(90);
    expect(secondsSince(at, Date.parse(at) - 5000)).toBe(0);
  });

  test.each([
    [0, '0 s'],
    [59, '59 s'],
    [60, '1 min'],
    [3599, '59 min'],
    [3600, '1 h'],
    [86_399, '23 h'],
    [86_400, '1 d'],
    [86_400 * 12, '12 d'],
  ])('%d seconds reads as %s', (seconds, text) => {
    expect(formatDuration(seconds)).toBe(text);
  });

  test('a date is the UTC day', () => {
    expect(formatDate('2026-02-01T00:00:00Z')).toBe('2026-02-01');
  });
});

test('plural', () => {
  expect(plural(1, 'issue')).toBe('1 issue');
  expect(plural(0, 'issue')).toBe('0 issues');
  expect(plural(2, 'branch', 'branches')).toBe('2 branches');
});

describe('sessions', () => {
  const { teams } = Sessions.parse(sessionsExample);

  test('live is busy or idle', () => {
    expect(SessionState.options.filter(isLive)).toEqual(['busy', 'idle']);
  });

  test('a filter is one of the known words', () => {
    expect(SESSION_FILTERS.every(isSessionFilter)).toBe(true);
    expect(isSessionFilter('sleeping')).toBe(false);
  });

  test('the forest flattens parents first', () => {
    expect(flattenTeams(teams).map((session) => session.name)).toEqual([
      'survey-fuel-lines',
      'guidance-lead',
      'guidance-tests',
      null,
    ]);
  });

  test.each([
    ['all', 4],
    ['live', 3],
    ['busy', 1],
    ['idle', 2],
    ['ended', 1],
    ['failed', 1],
  ] as const)('the %s filter matches %d', (filter, matches) => {
    expect(countMatches(filterTeams(teams, filter, null))).toBe(matches);
  });

  test('a dead session is among the failed', () => {
    const dead = teams.map((session) =>
      session.state === 'failed' ? { ...session, state: 'dead' as const } : session,
    );
    expect(countMatches(filterTeams(dead, 'failed', null))).toBe(1);
  });

  test('a matching child keeps its parent, marked as outside the filters', () => {
    const shown = filterTeams(teams, 'idle', 'a1');
    expect(shown).toHaveLength(1);
    expect(shown[0]).toMatchObject({ matches: false, session: { name: 'guidance-lead' } });
    expect(shown[0]?.children[0]).toMatchObject({
      matches: true,
      session: { name: 'guidance-tests' },
    });
    expect(countMatches(shown)).toBe(1);
  });

  test('the account filter', () => {
    expect(countMatches(filterTeams(teams, 'all', 'a2'))).toBe(2);
    expect(filterTeams(teams, 'all', 'nobody')).toEqual([]);
  });
});

test('issues flatten with the epic first', () => {
  const { tree } = Workstream.parse(workstreamExample);
  expect(flattenIssues(tree).map((issue) => issue.ref)).toEqual([
    'acme/rocket#1',
    'acme/rocket#2',
    'acme/rocket#3',
    'acme/rocket#4',
    'acme/launchpad#8',
  ]);
});

describe('pull request groups', () => {
  const { pulls } = Pulls.parse(pullsExample);
  const failing = exampleItem(pulls, 'acme/launchpad#9');
  const fork = exampleItem(pulls, 'acme/launchpad#10'); // merged, from a fork
  const ready = exampleItem(pulls, 'acme/rocket#5');
  const merged = exampleItem(pulls, 'acme/rocket#6');
  const open: Pull = {
    ...ready,
    review_decision: null,
    merge_state: 'blocked',
    checks: { state: 'passing', failing: [] },
  };

  test('the examples: one failing, one ready, two merged', () => {
    // These four by name, in the order the API gives them (by repo, then number): another PR
    // added to the example is not this test's.
    const four = [failing, fork, ready, merged];
    expect(four.map(pullGroup)).toEqual(['failing', 'done', 'ready', 'done']);
    expect(groupPulls(four)).toEqual([
      { group: 'failing', pulls: [failing] },
      { group: 'ready', pulls: [ready] },
      { group: 'done', pulls: [fork, merged] },
    ]);
  });

  test.each<[string, Partial<Pull>, string]>([
    [
      'a draft with failing checks',
      { draft: true, checks: { state: 'failing', failing: ['x'] } },
      'failing',
    ],
    ['changes requested', { review_decision: 'changes_requested' }, 'changes'],
    ['a draft', { draft: true, merge_state: 'draft' }, 'draft'],
    ['clean', { merge_state: 'clean' }, 'ready'],
    ['review required', { review_decision: 'review_required' }, 'review'],
    ['checks running', { checks: { state: 'pending', failing: [] } }, 'pending'],
    ['nothing more to say', {}, 'open'],
    ['closed without merging', { state: 'closed' }, 'done'],
  ])('%s', (_, change, group) => {
    expect(pullGroup({ ...open, ...change })).toBe(group);
  });

  test('no pulls, no groups', () => {
    expect(groupPulls([])).toEqual([]);
  });
});

test('a workstream id and its path', () => {
  expect(refPath('acme/rocket#1')).toBe('acme/rocket/1');
  expect(refFromPath('acme/rocket/1')).toBe('acme/rocket#1');
  expect(refFromPath('acme.co/rocket_2/120')).toBe('acme.co/rocket_2#120');
  for (const wrong of ['acme/rocket', 'acme/rocket/0', 'acme/rocket/x', 'a/b/c/1', '']) {
    expect(refFromPath(wrong), wrong).toBeNull();
  }
});

test('sizes are said as macOS says them: memory by 1024, disk by 1000', () => {
  expect([0, 512, 1024, 1.5 * 1024 ** 3, 24 * 1024 ** 3].map(formatMemory)).toEqual([
    '0 B',
    '512 B',
    '1.0 KB',
    '1.5 GB',
    '24 GB',
  ]);
  expect([999_499, 999_500_000, 994 * 10 ** 9, 10 ** 15].map(formatDisk)).toEqual([
    '999 KB',
    '1.0 GB',
    '994 GB',
    '1000 TB',
  ]);
});

test('a system source that never reported is no news; one that went stale is (D21)', () => {
  const stale = { ...current, stale: true };
  expect(unhealthy({ github: current, sessions: current, system: null })).toEqual([]);
  expect(unhealthy({ github: current, sessions: current, system: stale })).toEqual([
    { source: 'system', health: 'stale' },
  ]);
  expect(answeredAt({ github: null, sessions: null, system: current })).not.toBeNull();
});
