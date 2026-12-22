// What the views derive from the read API's answers (domain, framework-free): how healthy a source
// is, how old something is, how sessions and pull requests are grouped. The API has already joined,
// counted and ordered everything (design section 5): nothing here re-derives those rules.
import type {
  Freshness,
  IssueNode,
  Pull,
  SessionNode,
  SessionState,
  SourceFreshness,
  SourceName,
} from './schemas.ts';
import { SOURCES } from './schemas.ts';

/** `never` reported, `stale` (older than its limit), `partial` (not complete) or `current`. */
export type Health = 'never' | 'stale' | 'partial' | 'current';

/** Stale outranks partial: a source that is both is first of all out of date. */
export function healthOf(source: SourceFreshness | null): Health {
  if (source === null) {
    return 'never';
  }
  if (source.stale) {
    return 'stale';
  }
  return source.complete ? 'current' : 'partial';
}

/** How often the app asks the API again (design D11). */
export const POLL_MS = 30_000;

/**
 * How many polls may be missed before the data on screen is no longer called current. The API
 * does not say what its stale limit is (only whether a source was past it when it answered), so
 * the page cannot work out when a source it has stopped hearing about goes stale. It does not
 * guess: after this many intervals with no new answer, or as soon as a refresh has failed, a
 * source the last answer called current or partial is shown as not refreshed.
 */
export const MISSED_POLLS = 3;

/** What a source is shown as: its health, or `unrefreshed` when the page's answer is too old. */
export type ShownHealth = Health | 'unrefreshed';

/**
 * A source's health as the page may show it. `refreshed` is false once a refresh has failed or
 * `MISSED_POLLS` intervals have passed since the last answer: then the last answer's "current" or
 * "partial" is only what was true then. Stale and never-reported stay as they are: both are
 * already the worse news.
 */
export function shownHealth(source: SourceFreshness | null, refreshed: boolean): ShownHealth {
  const health = healthOf(source);
  return refreshed || health === 'stale' || health === 'never' ? health : 'unrefreshed';
}

/** Whether an answer that arrived `elapsedS` seconds ago, with or without a failed refresh since, still counts. */
export function isRefreshed(elapsedS: number, refreshFailed: boolean): boolean {
  return !refreshFailed && elapsedS * 1000 <= MISSED_POLLS * POLL_MS;
}

export const SOURCE_NAMES: Record<SourceName, string> = { github: 'GitHub', sessions: 'Sessions' };

/** The sources among `sources` that are not current, each with its health. */
export function unhealthy(
  freshness: Freshness,
  sources: readonly SourceName[] = SOURCES,
): { source: SourceName; health: Exclude<Health, 'current'> }[] {
  return sources.flatMap((source) => {
    const health = healthOf(freshness[source]);
    return health === 'current' ? [] : [{ source, health }];
  });
}

/** In words, what is wrong with each of `sources` that is not current; empty when they all are. */
export function doubts(freshness: Freshness, sources: readonly SourceName[]): string[] {
  return unhealthy(freshness, sources).map(({ source, health }) =>
    health === 'never'
      ? `${SOURCE_NAMES[source]} has never reported`
      : `${SOURCE_NAMES[source]} data is ${health}`,
  );
}

/**
 * What an empty list may claim. `nothing` is only the truth when every source the list is built
 * from is current: otherwise the sentence says which source could be hiding something (D3).
 */
export function emptyText(
  nothing: string,
  freshness: Freshness,
  sources: readonly SourceName[],
): string {
  const found = doubts(freshness, sources);
  return found.length === 0
    ? nothing
    : `${nothing} But ${found.join(' and ')}, so this may not be all.`;
}

/**
 * The app's clock when it answered, in ms: a source's `collected_at` plus its `age_s` (G9). Ages
 * are measured from it, not from this device's clock, which may be wrong. Null when no source has
 * ever reported.
 */
export function answeredAt(freshness: Freshness): number | null {
  const source = freshness.github ?? freshness.sessions;
  return source === null ? null : Date.parse(source.collected_at) + source.age_s * 1000;
}

/** Whole seconds from `timestamp` to `now` (ms), never below 0. */
export function secondsSince(timestamp: string, now: number): number {
  return Math.max(0, Math.floor((now - Date.parse(timestamp)) / 1000));
}

/** A duration in its largest unit: `45 s`, `12 min`, `3 h`, `2 d`. */
export function formatDuration(seconds: number): string {
  if (seconds < 60) {
    return `${String(seconds)} s`;
  }
  if (seconds < 3600) {
    return `${String(Math.floor(seconds / 60))} min`;
  }
  if (seconds < 86_400) {
    return `${String(Math.floor(seconds / 3600))} h`;
  }
  return `${String(Math.floor(seconds / 86_400))} d`;
}

/** `2026-02-01T00:00:00Z` as `2026-02-01`: a date in UTC, the same for every reader. */
export function formatDate(timestamp: string): string {
  return timestamp.slice(0, 10);
}

/** `1 issue`, `2 issues`. */
export function plural(n: number, one: string, many = `${one}s`): string {
  return `${String(n)} ${n === 1 ? one : many}`;
}

/** Live means busy or idle (design section 4.2). */
export function isLive(state: SessionState): boolean {
  return state === 'busy' || state === 'idle';
}

// Sessions: the lineage tree under the view's filters.

export const SESSION_FILTERS = ['all', 'live', 'busy', 'idle', 'ended', 'failed'] as const;
export type SessionFilter = (typeof SESSION_FILTERS)[number];

export function isSessionFilter(value: string): value is SessionFilter {
  return SESSION_FILTERS.some((filter) => filter === value);
}

function inState(state: SessionState, filter: SessionFilter): boolean {
  switch (filter) {
    case 'all':
      return true;
    case 'live':
      return isLive(state);
    case 'ended':
      return !isLive(state);
    case 'failed':
      return state === 'failed' || state === 'dead';
    case 'busy':
    case 'idle':
      return state === filter;
  }
}

/** A session in a filtered tree: `matches` is false for one kept only to show its descendants. */
export interface ShownSession {
  session: SessionNode;
  matches: boolean;
  children: ShownSession[];
}

/**
 * The forest with only the sessions that pass both filters, and their ancestors: lineage is the
 * point of the view, so a matching child is never shown without the team it belongs to.
 */
export function filterTeams(
  teams: readonly SessionNode[],
  state: SessionFilter,
  account: string | null,
): ShownSession[] {
  return teams.flatMap((session) => {
    const children = filterTeams(session.children, state, account);
    const matches =
      inState(session.state, state) && (account === null || session.account === account);
    return matches || children.length > 0 ? [{ session, matches, children }] : [];
  });
}

/** Every session of the forest, parents before children. */
export function flattenTeams(teams: readonly SessionNode[]): SessionNode[] {
  return teams.flatMap((session) => [session, ...flattenTeams(session.children)]);
}

/** How many sessions of a filtered forest pass the filters themselves. */
export function countMatches(shown: readonly ShownSession[]): number {
  return shown.reduce(
    (total, { matches, children }) => total + (matches ? 1 : 0) + countMatches(children),
    0,
  );
}

/** Every issue of a tree, the epic first. */
export function flattenIssues(node: IssueNode): IssueNode[] {
  return [node, ...node.children.flatMap(flattenIssues)];
}

// Pull requests, grouped by what their checks and review say (V5).

export const PULL_GROUPS = [
  'failing',
  'changes',
  'ready',
  'review',
  'pending',
  'draft',
  'open',
  'done',
] as const;
export type PullGroup = (typeof PULL_GROUPS)[number];

export const PULL_GROUP_TITLES: Record<PullGroup, string> = {
  failing: 'Checks failing',
  changes: 'Changes requested',
  ready: 'Ready to merge',
  review: 'Waiting on review',
  pending: 'Checks running',
  draft: 'Drafts',
  open: 'Open, not mergeable yet',
  done: 'Merged or closed in the last 14 days',
};

/**
 * The one group a PR is listed under; the first that fits, worst news first. A draft with failing
 * checks is under `failing`: red is red (G3). `ready` is GitHub's own word that it can merge now.
 */
export function pullGroup(pull: Pull): PullGroup {
  if (pull.state !== 'open') {
    return 'done';
  }
  if (pull.checks.state === 'failing') {
    return 'failing';
  }
  if (pull.review_decision === 'changes_requested') {
    return 'changes';
  }
  if (pull.draft) {
    return 'draft';
  }
  if (pull.merge_state === 'clean') {
    return 'ready';
  }
  if (pull.review_decision === 'review_required') {
    return 'review';
  }
  return pull.checks.state === 'pending' ? 'pending' : 'open';
}

/** The groups that have a PR, in `PULL_GROUPS` order, each keeping the API's order. */
export function groupPulls(pulls: readonly Pull[]): { group: PullGroup; pulls: Pull[] }[] {
  return PULL_GROUPS.flatMap((group) => {
    const members = pulls.filter((pull) => pullGroup(pull) === group);
    return members.length === 0 ? [] : [{ group, pulls: members }];
  });
}

/** A workstream's id (`acme/rocket#1`) as its path in a route and in the API: `acme/rocket/1`. */
export function refPath(ref: string): string {
  return ref.replace('#', '/');
}

/** The id a path names (`acme/rocket/1` is `acme/rocket#1`), or null when it is not one. */
export function refFromPath(path: string): string | null {
  return /^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+\/[1-9][0-9]*$/.test(path)
    ? path.replace(/\/([0-9]+)$/, '#$1')
    : null;
}
