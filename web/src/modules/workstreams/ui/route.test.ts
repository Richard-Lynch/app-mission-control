import { expect, test } from 'vitest';

import { EVERYTHING } from '../domain/rules.ts';
import type { Route } from './route.ts';
import {
  MILESTONES_HREF,
  OVERVIEW_HREF,
  PULLS_HREF,
  overviewHref,
  parseRoute,
  sessionsHref,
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
  expect(overviewHref()).toBe('#/');
  expect(overviewHref(EVERYTHING)).toBe('#/');
  const scope = { owners: ['acme'], repos: ['acme/rocket', 'globex/orbit'] };
  expect(overviewHref(scope)).toBe('#/?owner=acme&repo=acme%2Frocket&repo=globex%2Forbit');
  expect(parseRoute(overviewHref(scope))).toEqual({ view: 'overview', scope });
});
