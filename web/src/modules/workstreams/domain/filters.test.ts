import { describe, expect, test } from 'vitest';

import { exampleItem, examples } from '../test/fakeWorkstreamsApi.ts';
import {
  FOLD_FIRST,
  FOLD_OVER,
  MILESTONE_FILTERS,
  PULL_FILTERS,
  RULE_FILTER,
  TEXT_MAX,
  chosenFrom,
  filterRows,
  isFiltered,
  pullState,
  pullText,
  startsFolded,
  textFrom,
} from './filters.ts';
import type { Milestone, Pull } from './schemas.ts';

const ready = exampleItem(examples.pulls.pulls, 'acme/rocket#5');

/** Six invented pull requests: every state group, check state, review state, two repos, three authors. */
const pulls: Pull[] = [
  { ...ready, ref: 'acme/rocket#20', title: 'Guidance loop' },
  {
    ...ready,
    ref: 'acme/rocket#21',
    title: 'Telemetry downlink',
    author: 'grace-example',
    checks: { state: 'failing', failing: ['lint'] },
    review_decision: 'changes_requested',
  },
  {
    ...ready,
    ref: 'acme/launchpad#22',
    title: 'Gantry paint',
    draft: true,
    checks: { state: 'pending', failing: [] },
    review_decision: 'review_required',
  },
  {
    ...ready,
    ref: 'acme/launchpad#23',
    title: 'Pad lights',
    author: 'renovate[bot]',
    checks: { state: 'none', failing: [] },
    review_decision: null,
  },
  { ...ready, ref: 'acme/launchpad#24', title: 'Fuel line guidance', state: 'merged' },
  { ...ready, ref: 'acme/rocket#25', title: 'Old idea', state: 'closed', author: 'grace-example' },
];

function refs(found: readonly Pull[]): string[] {
  return found.map((pull) => pull.ref.replace(/^.*#/, ''));
}

function under(query: string): string[] {
  const params = new URLSearchParams(query);
  return refs(
    filterRows(PULL_FILTERS, pulls, chosenFrom(PULL_FILTERS, params), textFrom(params), pullText),
  );
}

describe('pull requests, one filter at a time', () => {
  test.each([
    ['', ['20', '21', '22', '23', '24', '25']],
    ['repo=acme/rocket', ['20', '21', '25']],
    ['repo=acme%2Flaunchpad', ['22', '23', '24']],
    ['state=open', ['20', '21', '23']],
    ['state=draft', ['22']],
    ['state=merged', ['24']],
    ['state=closed', ['25']],
    ['author=ada-example', ['20', '22', '24']],
    ['author=grace-example', ['21', '25']],
    ['author=renovate%5Bbot%5D', ['23']],
    ['checks=passing', ['20', '24', '25']],
    ['checks=failing', ['21']],
    ['checks=pending', ['22']],
    ['checks=none', ['23']],
    ['review=approved', ['20', '24', '25']],
    ['review=changes_requested', ['21']],
    ['review=review_required', ['22']],
    ['review=none', ['23']],
    // Free text: over the title and the ref, whatever the case, every word somewhere.
    ['q=guidance', ['20', '24']],
    ['q=GUIDANCE+loop', ['20']],
    ['q=launchpad%2322', ['22']],
    ['q=acme/rocket', ['20', '21', '25']],
    ['q=+++', ['20', '21', '22', '23', '24', '25']],
    ['q=no+such+thing', []],
  ])('%j shows %j', (query, expected) => {
    expect(under(query)).toEqual(expected);
  });

  test('a draft is open on GitHub, and listed apart from what is open here', () => {
    expect(pulls.map(pullState)).toEqual(['open', 'open', 'draft', 'open', 'merged', 'closed']);
  });

  test('a filter by name offers what the rows have, by name; the others a fixed list', () => {
    const offered = Object.fromEntries(
      PULL_FILTERS.map((filter) => [
        filter.param,
        filter.options(pulls).map((option) => option.value),
      ]),
    );
    expect(offered).toEqual({
      repo: ['acme/launchpad', 'acme/rocket'],
      state: ['open', 'draft', 'merged', 'closed'],
      author: ['ada-example', 'grace-example', 'renovate[bot]'],
      checks: ['passing', 'failing', 'pending', 'none'],
      review: ['approved', 'changes_requested', 'review_required', 'none'],
    });
    // With no rows the fixed lists are the same, and there is no name to offer.
    expect(PULL_FILTERS.map((filter) => filter.options([]).length)).toEqual([0, 4, 0, 4, 4]);
  });
});

describe('filters combine: a row passes every one in force', () => {
  test.each([
    ['repo=acme/rocket&state=open', ['20', '21']],
    ['repo=acme/rocket&state=open&author=grace-example', ['21']],
    [
      'repo=acme/rocket&state=open&author=grace-example&checks=failing&review=changes_requested',
      ['21'],
    ],
    ['repo=acme/rocket&state=open&author=grace-example&checks=passing', []],
    ['state=merged&q=guidance', ['24']],
    ['checks=passing&review=approved&q=guidance', ['20', '24']],
    ['repo=acme/launchpad&q=guidance&state=open', []],
    ['author=ada-example&repo=acme/launchpad', ['22', '24']],
  ])('%j shows %j', (query, expected) => {
    expect(under(query)).toEqual(expected);
  });
});

describe('what the address holds that is no filter value is ignored, without an error', () => {
  test.each([
    'state=sleeping',
    'state=',
    'checks=green&review=maybe',
    'repo=acme',
    'repo=acme/rocket/extra',
    'repo=%20',
    'author=two+words',
    `author=${'a'.repeat(101)}`,
    'colour=red&page=2',
    'open=nothing&shut=&show=%00',
    '%%%=%',
    '=&&=&',
  ])('%j shows everything', (query) => {
    const params = new URLSearchParams(query);
    expect(chosenFrom(PULL_FILTERS, params)).toEqual({});
    expect(under(query)).toHaveLength(pulls.length);
  });

  test('of two values under one name the first is read', () => {
    expect(chosenFrom(PULL_FILTERS, new URLSearchParams('state=merged&state=open'))).toEqual({
      state: 'merged',
    });
  });

  test('a junk value beside a good one: the good one is in force', () => {
    expect(under('state=sleeping&checks=failing')).toEqual(['21']);
  });

  test('a name shaped like a repo that no row has is in force, and matches nothing', () => {
    const chosen = chosenFrom(PULL_FILTERS, new URLSearchParams('repo=globex/orbit'));
    expect(chosen).toEqual({ repo: 'globex/orbit' });
    expect(filterRows(PULL_FILTERS, pulls, chosen)).toEqual([]);
  });

  test(`free text is read up to ${String(TEXT_MAX)} characters`, () => {
    const long = new URLSearchParams({ q: 'x'.repeat(TEXT_MAX + 50) });
    expect(textFrom(long)).toHaveLength(TEXT_MAX);
    expect(textFrom(new URLSearchParams(''))).toBe('');
  });

  test('whether anything is in force', () => {
    expect(isFiltered({})).toBe(false);
    expect(isFiltered({}, '   ')).toBe(false);
    expect(isFiltered({}, 'pad')).toBe(true);
    expect(isFiltered({ state: 'open' })).toBe(true);
  });
});

describe('milestones', () => {
  const first = exampleItem(examples.milestones.milestones, 'acme/rocket/milestone/1');
  const milestones: Milestone[] = [
    first,
    { ...first, number: 2, state: 'closed' },
    { ...first, repo: 'acme/launchpad', number: 1 },
  ];
  const found = (query: string) =>
    filterRows(
      MILESTONE_FILTERS,
      milestones,
      chosenFrom(MILESTONE_FILTERS, new URLSearchParams(query)),
    ).map((milestone) => `${milestone.repo} ${String(milestone.number)}`);

  test.each([
    ['', ['acme/rocket 1', 'acme/rocket 2', 'acme/launchpad 1']],
    ['repo=acme/rocket', ['acme/rocket 1', 'acme/rocket 2']],
    ['state=open', ['acme/rocket 1', 'acme/launchpad 1']],
    ['state=closed', ['acme/rocket 2']],
    ['repo=acme/launchpad&state=closed', []],
    ['repo=acme/rocket&state=closed', ['acme/rocket 2']],
    ['state=merged&repo=rocket', ['acme/rocket 1', 'acme/rocket 2', 'acme/launchpad 1']],
  ])('%j shows %j', (query, expected) => {
    expect(found(query)).toEqual(expected);
  });
});

describe('the attention list, by rule', () => {
  const items = examples.overview.attention;

  test('it offers the rules the items have, in the order R1 to R8, in words', () => {
    expect(RULE_FILTER.options(items)).toEqual([
      { value: 'partial-source', word: 'Partial data' },
      { value: 'pr-failing', word: 'Checks failing' },
      { value: 'pr-ready', word: 'Ready to merge' },
      { value: 'session-waiting', word: 'Waiting on you' },
      { value: 'session-failed', word: 'Session failed' },
      { value: 'issue-ready', word: 'Ready to start' },
      { value: 'issue-orphan', word: 'In no workstream' },
    ]);
  });

  test('a rule shows its items; a rule no item has is in force; what is no rule is ignored', () => {
    const found = (query: string) =>
      filterRows([RULE_FILTER], items, chosenFrom([RULE_FILTER], new URLSearchParams(query))).map(
        (item) => item.ref,
      );
    expect(found('rule=pr-ready')).toEqual(['acme/rocket#5']);
    expect(found('rule=stale-source')).toEqual([]);
    expect(found('rule=everything')).toHaveLength(items.length);
    expect(found('rule=')).toHaveLength(items.length);
  });
});

describe('which groups start folded', () => {
  test(`one of more than ${String(FOLD_OVER)} rows`, () => {
    expect(startsFolded(0)).toBe(false);
    expect(startsFolded(FOLD_OVER)).toBe(false);
    expect(startsFolded(FOLD_OVER + 1)).toBe(true);
  });

  test(`one that always folds, as soon as it has more than the ${String(FOLD_FIRST)} rows it shows`, () => {
    expect(startsFolded(FOLD_FIRST, true)).toBe(false);
    expect(startsFolded(FOLD_FIRST + 1, true)).toBe(true);
  });
});
