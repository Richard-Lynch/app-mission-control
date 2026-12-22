import { expect, test } from 'vitest';

import type { Route } from './route.ts';
import {
  MILESTONES_HREF,
  OVERVIEW_HREF,
  PULLS_HREF,
  parseRoute,
  sessionsHref,
  workstreamHref,
} from './route.ts';

test.each<[string, Route]>([
  ['', { view: 'overview' }],
  ['#', { view: 'overview' }],
  ['#/', { view: 'overview' }],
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
  expect(parseRoute(OVERVIEW_HREF)).toEqual({ view: 'overview' });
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
