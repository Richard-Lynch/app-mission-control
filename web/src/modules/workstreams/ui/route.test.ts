import { expect, test } from 'vitest';

import { EVERYTHING } from '../domain/rules.ts';
import type { Route } from './route.ts';
import {
  MILESTONES_HREF,
  OVERVIEW_HREF,
  PULLS_HREF,
  bareHref,
  filterHref,
  foldHref,
  foldIn,
  keepShown,
  parseRoute,
  queryOf,
  scopeHref,
  sessionsHref,
  shownHref,
  shownIn,
  workstreamHref,
} from './route.ts';

test.each<[string, Route]>([
  ['', { view: 'overview', scope: EVERYTHING }],
  ['#', { view: 'overview', scope: EVERYTHING }],
  ['#/', { view: 'overview', scope: EVERYTHING }],
  ['#/?owner=acme', { view: 'overview', scope: { owners: ['acme'], repos: [] } }],
  [
    '#/?repo=globex/orbit&owner=acme&repo=acme/rocket&repo=acme%2Frocket',
    { view: 'overview', scope: { owners: ['acme'], repos: ['acme/rocket', 'globex/orbit'] } },
  ],
  // What is not shaped like an owner or a repo scopes nothing.
  ['#/?owner=acme/rocket&repo=acme&owner=&state=live', { view: 'overview', scope: EVERYTHING }],
  ['#/milestones', { view: 'milestones' }],
  ['#/pulls', { view: 'pulls' }],
  ['#/sessions', { view: 'sessions', state: 'all', account: null }],
  ['#/sessions?state=live', { view: 'sessions', state: 'live', account: null }],
  ['#/sessions?state=failed&account=a2', { view: 'sessions', state: 'failed', account: 'a2' }],
  ['#/sessions?state=sleeping', { view: 'sessions', state: 'all', account: null }],
  ['#/workstreams/acme/rocket/1', { view: 'workstream', id: 'acme/rocket#1' }],
  ['#/workstreams/acme/rocket', { view: 'unknown' }],
  ['#/workstreams/acme/rocket/one', { view: 'unknown' }],
  ['#/elsewhere', { view: 'unknown' }],
  ['#main', { view: 'unknown' }],
])('%j is %j', (hash, route) => {
  expect(parseRoute(hash)).toEqual(route);
});

test('every link the app writes is read back as the view it names', () => {
  expect(parseRoute(OVERVIEW_HREF)).toEqual({ view: 'overview', scope: EVERYTHING });
  expect(parseRoute(MILESTONES_HREF)).toEqual({ view: 'milestones' });
  expect(parseRoute(PULLS_HREF)).toEqual({ view: 'pulls' });
  expect(workstreamHref('acme/rocket#1')).toBe('#/workstreams/acme/rocket/1');
  expect(parseRoute(workstreamHref('acme/launchpad#8'))).toEqual({
    view: 'workstream',
    id: 'acme/launchpad#8',
  });
});

test('the session filters are in the URL, and the defaults leave it bare', () => {
  expect(sessionsHref()).toBe('#/sessions');
  expect(sessionsHref('all', null)).toBe('#/sessions');
  expect(sessionsHref('live')).toBe('#/sessions?state=live');
  expect(sessionsHref('all', 'a b')).toBe('#/sessions?account=a+b');
  expect(parseRoute(sessionsHref('idle', 'a b'))).toEqual({
    view: 'sessions',
    state: 'idle',
    account: 'a b',
  });
});

test('the attention scope is in the URL, and no scope leaves it bare', () => {
  expect(scopeHref('', EVERYTHING)).toBe('#/');
  expect(scopeHref('#/', EVERYTHING)).toBe('#/');
  const scope = { owners: ['acme'], repos: ['acme/rocket', 'globex/orbit'] };
  expect(scopeHref('#/', scope)).toBe('#/?owner=acme&repo=acme%2Frocket&repo=globex%2Forbit');
  expect(parseRoute(scopeHref('#/', scope))).toEqual({ view: 'overview', scope });
});

test("a view's own address keeps what the current one shows beside the list", () => {
  expect(keepShown('#/sessions?show=github-errors&open=x', sessionsHref('live'))).toBe(
    '#/sessions?state=live&show=github-errors',
  );
  expect(keepShown('#/sessions?state=busy', sessionsHref())).toBe('#/sessions');
  expect(keepShown('', sessionsHref('all', 'a1'))).toBe('#/sessions?account=a1');
});

// Filters and folds in the address (W12).

test('a filter is written to the address under its name, read back, and taken off', () => {
  const one = filterHref('#/pulls', 'repo', 'acme/rocket');
  expect(one).toBe('#/pulls?repo=acme%2Frocket');
  const two = filterHref(one, 'q', 'guidance loop & more');
  expect(two).toBe('#/pulls?repo=acme%2Frocket&q=guidance+loop+%26+more');
  // Round trip: what was written is what is read, whatever characters it holds.
  expect(Object.fromEntries(queryOf(two))).toEqual({
    repo: 'acme/rocket',
    q: 'guidance loop & more',
  });
  expect(parseRoute(two)).toEqual({ view: 'pulls' });
  // Set again it is replaced, not repeated; empty or null takes it off; none leaves it bare.
  expect(filterHref(two, 'repo', 'acme/launchpad')).toBe(
    '#/pulls?repo=acme%2Flaunchpad&q=guidance+loop+%26+more',
  );
  expect(filterHref(filterHref(two, 'q', ''), 'repo', null)).toBe('#/pulls');
});

test('a fold is written under open or shut, each press replacing the last', () => {
  const opened = foldHref('#/pulls?state=merged', 'done', true);
  expect(opened).toBe('#/pulls?state=merged&open=done');
  expect(foldIn(opened, 'done')).toBe(true);
  expect(foldIn(opened, 'ready')).toBeNull();
  const both = foldHref(opened, 'ready', true);
  expect(both).toBe('#/pulls?state=merged&open=done&open=ready');
  const shut = foldHref(both, 'done', false);
  expect(shut).toBe('#/pulls?state=merged&open=ready&shut=done');
  expect(foldIn(shut, 'done')).toBe(false);
  expect(foldIn(shut, 'ready')).toBe(true);
  // An address that says both (written by hand) reads as open, and the next press mends it.
  expect(foldIn('#/pulls?open=done&shut=done', 'done')).toBe(true);
  expect(foldHref('#/pulls?open=done&shut=done&open=done', 'done', false)).toBe(
    '#/pulls?shut=done',
  );
});

test('what is shown beside a list is written under show, and absent when it is not', () => {
  const shown = shownHref('#/', 'scope', true);
  expect(shown).toBe('#/?show=scope');
  expect(shownIn(shown, 'scope')).toBe(true);
  expect(shownIn(shown, 'github-errors')).toBe(false);
  expect(shownHref(shownHref(shown, 'github-errors', true), 'scope', false)).toBe(
    '#/?show=github-errors',
  );
  expect(shownHref(shown, 'scope', false)).toBe('#/');
  // The bare overview is written `#/`, whatever the address was.
  expect(shownHref('', 'scope', true)).toBe('#/?show=scope');
  expect(shownHref('#', 'scope', false)).toBe('#/');
});

test('changing a filter forgets the groups the reader opened or shut, and keeps what is shown', () => {
  const hash = '#/pulls?repo=acme%2Frocket&open=ready&shut=done&show=github-errors';
  expect(filterHref(hash, 'state', 'open')).toBe(
    '#/pulls?repo=acme%2Frocket&show=github-errors&state=open',
  );
  expect(bareHref(hash)).toBe('#/pulls');
  expect(bareHref('#/workstreams/acme/rocket/1?open=issue-ready')).toBe(
    '#/workstreams/acme/rocket/1',
  );
});

test('another scope keeps the rule and what is shown, and forgets the groups', () => {
  const hash = '#/?owner=acme&rule=pr-ready&open=pr-ready&show=scope';
  expect(scopeHref(hash, { owners: [], repos: ['globex/orbit'] })).toBe(
    '#/?repo=globex%2Forbit&rule=pr-ready&show=scope',
  );
  expect(scopeHref('#/?owner=acme&open=pr-ready', EVERYTHING)).toBe('#/');
  // And it is still the overview under that scope.
  expect(parseRoute(scopeHref(hash, { owners: ['acme'], repos: [] }))).toEqual({
    view: 'overview',
    scope: { owners: ['acme'], repos: [] },
  });
});

test.each(['#/pulls?%%%=%&&&=', '#/pulls?open', '#/pulls?=&=', '#/pulls?open=%00&shut=%ff'])(
  '%j is read without an error, and says nothing of any fold',
  (hash) => {
    expect(foldIn(hash, 'done')).toBeNull();
    expect(shownIn(hash, 'scope')).toBe(false);
    expect(parseRoute(hash)).toEqual({ view: 'pulls' });
  },
);
