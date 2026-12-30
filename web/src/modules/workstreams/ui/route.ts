// Where the app is: each view has its own URL, in the hash (`#/sessions?state=live`). Hash routes
// need nothing from the server: the built app is one index.html, and a reload or a bookmark of any
// view asks the server only for `/`, whatever serves it and with no history-fallback rule.
import { useSyncExternalStore } from 'react';

import type { Scope, SessionFilter } from '../domain/rules.ts';
import { isSessionFilter, refFromPath, refPath, scopeOf } from '../domain/rules.ts';

export type Route =
  | { view: 'overview'; scope: Scope }
  | { view: 'workstream'; id: string }
  | { view: 'sessions'; state: SessionFilter; account: string | null }
  | { view: 'milestones' }
  | { view: 'pulls' }
  | { view: 'system' }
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
  if (path === '/system') {
    return { view: 'system' };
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
export const SYSTEM_HREF = '#/system';

/**
 * The overview at `hash` under another scope (`#/?owner=acme&repo=acme%2Frocket`; no scope and
 * nothing else leaves the URL bare). The rule filter and what is shown beside the list
 * stay; the groups the reader opened or shut do not (`filterHref` says why).
 */
export function scopeHref(hash: string, scope: Scope): string {
  const kept = [...queryOf(hash)].filter(
    ([name]) => !['owner', 'repo', 'open', 'shut'].includes(name),
  );
  const params = new URLSearchParams([
    ...scope.owners.map((owner) => ['owner', owner]),
    ...scope.repos.map((repo) => ['repo', repo]),
    ...kept,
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

// Filters and folds: state that lives in the address beside the view's path, so that a filtered
// view with its folds as the reader left them can be linked, reloaded and refreshed (W11 to W13).
// One mechanism for every view: a filter is a parameter of its own name, a fold is its id under
// `open` or `shut` (a group of rows) or `show` (what is not a list of rows: the scope's choices,
// a source's errors). A name or a value the view does not know is read by nothing.

/** The parameters of the address after its path; none when there is no `?`. */
export function queryOf(hash: string): URLSearchParams {
  const at = hash.indexOf('?');
  return new URLSearchParams(at === -1 ? '' : hash.slice(at + 1));
}

/** The same view with its parameters changed by `change`; with none left the address is bare. */
function withQuery(hash: string, change: (params: URLSearchParams) => void): string {
  const [path = ''] = hash.replace(/^#/, '').split('?');
  const params = queryOf(hash);
  change(params);
  const query = params.toString();
  return `#${path === '' ? '/' : path}${query === '' ? '' : `?${query}`}`;
}

function setAll(params: URLSearchParams, name: string, values: readonly string[]): void {
  params.delete(name);
  for (const value of values) {
    params.append(name, value);
  }
}

/** The groups of rows the reader opened or shut: under another filter they are other groups. */
const GROUP_FOLDS = ['open', 'shut'] as const;

/**
 * The address with the group of rows `id` open or shut. Each press is written down, whichever
 * way the group started: how it starts depends on its size, which the next answer may change.
 */
export function foldHref(hash: string, id: string, open: boolean): string {
  return withQuery(hash, (params) => {
    for (const name of GROUP_FOLDS) {
      const rest = params.getAll(name).filter((other) => other !== id);
      setAll(params, name, name === (open ? 'open' : 'shut') ? [...rest, id] : rest);
    }
  });
}

/** Whether the address says the group of rows `id` is open (true) or shut (false), or neither (null). */
export function foldIn(hash: string, id: string): boolean | null {
  const params = queryOf(hash);
  if (params.getAll('open').includes(id)) {
    return true;
  }
  return params.getAll('shut').includes(id) ? false : null;
}

/** The address with `id` shown or not: a fold that is no group of rows, and always starts shut. */
export function shownHref(hash: string, id: string, shown: boolean): string {
  return withQuery(hash, (params) => {
    const rest = params.getAll('show').filter((other) => other !== id);
    setAll(params, 'show', shown ? [...rest, id] : rest);
  });
}

export function shownIn(hash: string, id: string): boolean {
  return queryOf(hash).getAll('show').includes(id);
}

/**
 * The address with the filter `name` set to `value`, or taken off (null or empty). The groups
 * the reader opened or shut are forgotten: under another filter it is another list, and a group
 * left open over three rows is not left open over three hundred.
 */
export function filterHref(hash: string, name: string, value: string | null): string {
  return withQuery(hash, (params) => {
    if (value === null || value === '') {
      params.delete(name);
    } else {
      params.set(name, value);
    }
    for (const fold of GROUP_FOLDS) {
      params.delete(fold);
    }
  });
}

/**
 * `href`, an address written from a view's own filters, with what `hash` shows beside the list
 * (`show`) carried over: a filter change keeps the banner's errors as they were.
 */
export function keepShown(hash: string, href: string): string {
  return queryOf(hash)
    .getAll('show')
    .reduce((kept, id) => shownHref(kept, id, true), href);
}

/** The view of `hash` as it first opens: no filter, and every fold as it starts. */
export function bareHref(hash: string): string {
  return withQuery(hash, (params) => {
    for (const name of [...params.keys()]) {
      params.delete(name);
    }
  });
}

function subscribe(onChange: () => void): () => void {
  window.addEventListener('hashchange', onChange);
  window.addEventListener('popstate', onChange);
  return () => {
    window.removeEventListener('hashchange', onChange);
    window.removeEventListener('popstate', onChange);
  };
}

/** The current hash, live: a link, the back button and a reload all land here. */
export function useHash(): string {
  return useSyncExternalStore(subscribe, () => window.location.hash);
}

/**
 * Go to `href`, an address of this app, as following a link to it would: one step of the
 * browser's history, heard by `useHash` at once. What a filter or a fold does when it is used.
 * With `typing`, the step replaces the current one: a search box writes the address at every
 * key, and the back button should not have to undo them one by one.
 */
export function go(href: string, typing = false): void {
  if (typing) {
    window.history.replaceState(null, '', href);
  } else {
    window.history.pushState(null, '', href);
  }
  window.dispatchEvent(new HashChangeEvent('hashchange'));
}
