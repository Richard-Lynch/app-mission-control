// Where the app is: each view has its own URL, in the hash (`#/sessions?state=live`). Hash routes
// need nothing from the server: the built app is one index.html, and a reload or a bookmark of any
// view asks the server only for `/`, whatever serves it and with no history-fallback rule.
import { useSyncExternalStore } from 'react';

import type { Scope, SessionFilter } from '../domain/rules.ts';
import { EVERYTHING, isSessionFilter, refFromPath, refPath, scopeOf } from '../domain/rules.ts';

export type Route =
  | { view: 'overview'; scope: Scope }
  | { view: 'workstream'; id: string }
  | { view: 'sessions'; state: SessionFilter; account: string | null }
  | { view: 'milestones' }
  | { view: 'pulls' }
  | { view: 'unknown' };

const WORKSTREAM = '/workstreams/';

export function parseRoute(hash: string): Route {
  const [path = '', query = ''] = hash.replace(/^#/, '').split('?');
  if (path === '' || path === '/') {
    const params = new URLSearchParams(query);
    return { view: 'overview', scope: scopeOf(params.getAll('owner'), params.getAll('repo')) };
  }
  if (path === '/milestones' || path === '/pulls') {
    return { view: path === '/pulls' ? 'pulls' : 'milestones' };
  }
  if (path === '/sessions') {
    const params = new URLSearchParams(query);
    const state = params.get('state') ?? 'all';
    return {
      view: 'sessions',
      state: isSessionFilter(state) ? state : 'all',
      account: params.get('account'),
    };
  }
  const id = path.startsWith(WORKSTREAM) ? refFromPath(path.slice(WORKSTREAM.length)) : null;
  return id === null ? { view: 'unknown' } : { view: 'workstream', id };
}

export const OVERVIEW_HREF = '#/';
export const MILESTONES_HREF = '#/milestones';
export const PULLS_HREF = '#/pulls';

/**
 * The overview with its attention scoped to owners or repos (`#/?owner=acme&repo=acme%2Frocket`);
 * no scope leaves the URL bare.
 */
export function overviewHref(scope: Scope = EVERYTHING): string {
  const params = new URLSearchParams([
    ...scope.owners.map((owner) => ['owner', owner]),
    ...scope.repos.map((repo) => ['repo', repo]),
  ]);
  const query = params.toString();
  return query === '' ? OVERVIEW_HREF : `${OVERVIEW_HREF}?${query}`;
}

export function workstreamHref(id: string): string {
  return `#${WORKSTREAM}${refPath(id)}`;
}

/** The sessions view under its filters; the defaults leave the URL bare. */
export function sessionsHref(state = 'all', account: string | null = null): string {
  const params = new URLSearchParams();
  if (state !== 'all') {
    params.set('state', state);
  }
  if (account !== null) {
    params.set('account', account);
  }
  const query = params.toString();
  return query === '' ? '#/sessions' : `#/sessions?${query}`;
}

function subscribe(onChange: () => void): () => void {
  window.addEventListener('hashchange', onChange);
  return () => {
    window.removeEventListener('hashchange', onChange);
  };
}

/** The current hash, live: a link, the back button and a reload all land here. */
export function useHash(): string {
  return useSyncExternalStore(subscribe, () => window.location.hash);
}
