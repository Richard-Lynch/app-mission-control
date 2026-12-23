// What the views derive from the read API's answers (domain, framework-free): how healthy a source
// is, how old something is, how sessions and pull requests are grouped. The API has already joined,
// counted and ordered everything (design section 5): nothing here re-derives those rules.
import type {
  AttentionItem,
  AttentionRule,
  Freshness,
  IssueNode,
  Pull,
  SessionNode,
  SessionState,
  SourceFreshness,
  SourceName,
} from './schemas.ts';
import { AttentionRule as AttentionRules, SOURCES } from './schemas.ts';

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
 * from is current (D3) and the page's answer is still `refreshed`: otherwise the sentence says
 * what could be hiding something. An answer that is no longer refreshed is only what was true
 * then, so an empty list under a "Not refreshed" banner never says there is nothing outright.
 */
export function emptyText(
  nothing: string,
  freshness: Freshness,
  sources: readonly SourceName[],
  refreshed = true,
): string {
  const found = [
    ...(refreshed ? [] : ['this page is not refreshed']),
    ...doubts(freshness, sources),
  ];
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

// Attention (U2): scoped to chosen owners or repos, and grouped per rule.

/** The owners and repos attention is scoped to. Both empty is everything. */
export interface Scope {
  owners: readonly string[];
  repos: readonly string[];
}

export const EVERYTHING: Scope = { owners: [], repos: [] };

export function isScoped(scope: Scope): boolean {
  return scope.owners.length > 0 || scope.repos.length > 0;
}

const OWNER = /^[A-Za-z0-9_.-]+$/;
const REPO = /^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/;
const ITEM = /^([A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+)#[1-9][0-9]*$/;

function distinct(names: readonly string[], shape: RegExp): string[] {
  return [...new Set(names.filter((name) => shape.test(name)))].sort();
}

/** A scope of these names: only those shaped like an owner or a repo, each once, in order. */
export function scopeOf(owners: readonly string[], repos: readonly string[]): Scope {
  return { owners: distinct(owners, OWNER), repos: distinct(repos, REPO) };
}

/** `scope` with `name` added to its `kind`, or taken out when it is already there. */
export function toggleScope(scope: Scope, kind: keyof Scope, name: string): Scope {
  const names = scope[kind];
  const next = names.includes(name) ? names.filter((other) => other !== name) : [...names, name];
  return kind === 'owners' ? scopeOf(next, scope.repos) : scopeOf(scope.owners, next);
}

function repoOf(ref: string | null): string | null {
  return ref === null ? null : (ITEM.exec(ref)?.[1] ?? null);
}

function ownerOf(repo: string): string {
  return repo.slice(0, repo.indexOf('/'));
}

/**
 * The repo an attention item belongs to: its own for an issue or a PR, its workstream's for a
 * session in one. Null for a source and for a session in no workstream: an item names no repo of
 * its own there, and none is guessed.
 */
export function attentionRepo(item: Pick<AttentionItem, 'ref' | 'workstream'>): string | null {
  return repoOf(item.ref) ?? repoOf(item.workstream);
}

/**
 * Whether `item` is shown under `scope`: its repo is chosen, or its repo's owner is. An item that
 * names no repo is shown under every scope: a stale source or a waiting session that cannot be
 * placed is not something a scope may hide.
 */
export function inScope(item: Pick<AttentionItem, 'ref' | 'workstream'>, scope: Scope): boolean {
  if (!isScoped(scope)) {
    return true;
  }
  const repo = attentionRepo(item);
  return repo === null || scope.repos.includes(repo) || scope.owners.includes(ownerOf(repo));
}

/** Something attention can be scoped to, and how many items it has. */
export interface ScopeChoice {
  name: string;
  count: number;
  chosen: boolean;
}

function choices(counts: Map<string, number>, chosen: readonly string[]): ScopeChoice[] {
  return [...new Set([...counts.keys(), ...chosen])].sort().map((name) => ({
    name,
    count: counts.get(name) ?? 0,
    chosen: chosen.includes(name),
  }));
}

/**
 * The owners and repos the items name, each with its count, by name. Whatever `scope` names is
 * always among them, with a count of 0 when no item has it: what is applied can always be seen and
 * taken off.
 */
export function scopeChoices(
  items: readonly Pick<AttentionItem, 'ref' | 'workstream'>[],
  scope: Scope,
): { owners: ScopeChoice[]; repos: ScopeChoice[] } {
  const owners = new Map<string, number>();
  const repos = new Map<string, number>();
  for (const item of items) {
    const repo = attentionRepo(item);
    if (repo !== null) {
      repos.set(repo, (repos.get(repo) ?? 0) + 1);
      owners.set(ownerOf(repo), (owners.get(ownerOf(repo)) ?? 0) + 1);
    }
  }
  return { owners: choices(owners, scope.owners), repos: choices(repos, scope.repos) };
}

/** The rules that have an item, in the design's order (R1 to R8), each keeping the API's order. */
export function groupByRule<T extends { rule: AttentionRule }>(
  items: readonly T[],
): { rule: AttentionRule; items: T[] }[] {
  return AttentionRules.options.flatMap((rule) => {
    const members = items.filter((item) => item.rule === rule);
    return members.length === 0 ? [] : [{ rule, items: members }];
  });
}
