// What the views derive from the read API's answers (domain, framework-free): how healthy a source
// is, how old something is, how sessions and pull requests are grouped. The API has already joined,
// counted and ordered everything (design section 5): nothing here re-derives those rules.
import type {
  AttentionItem,
  AttentionRule,
  Freshness,
  IssueNode,
  Pull,
  Session,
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

/** What a source is shown as: its health, or `unrefreshed` when the page's answer is too old. */
export type ShownHealth = Health | 'unrefreshed';

/**
 * A source's health as the page may show it. Once the answer no longer counts for the source
 * (`sourceRefreshed`), the last answer's "current" or "partial" is only what was true then. Stale
 * and never-reported stay as they are: both are already the worse news.
 */
export function shownHealth(source: SourceFreshness | null, refreshed: boolean): ShownHealth {
  const health = healthOf(source);
  return refreshed || health === 'stale' || health === 'never' ? health : 'unrefreshed';
}

/**
 * How old an answer may be, in seconds, and still count: two poll intervals (design W5). While
 * the tab is shown, a request goes out every interval and is settled within the adapter's bound,
 * which is below the interval, so the answer on screen is never this old unless the asking
 * stopped: the tab was hidden, or the device slept. Then the rows are from before, and they are
 * not called current until the next ask is answered: the one sent (or owed) at once when a hidden
 * tab is shown, or the poll's next tick after a sleep, of which the browser tells the page nothing.
 */
export const ANSWER_BACKSTOP_S = (2 * POLL_MS) / 1000;

/**
 * Whether what an answer said of `source` still counts, `elapsedS` seconds after it arrived. Not
 * once a refresh has failed, and not once the answer is older than `ANSWER_BACKSTOP_S`: the
 * source may well still be current, but the rows under its name are old. Otherwise the API says
 * each source's stale limit (`stale_after_s`), so the page works out when the snapshot it was told
 * about passes that limit: until then the source would be called current by the API itself; from
 * then, with no newer answer, the page cannot know whether a newer snapshot came, and says "not
 * refreshed". A source that was already stale, or has never reported, has no limit left to pass:
 * only a failed refresh and the backstop end it, and it is still shown as what it was
 * (`shownHealth`).
 */
export function sourceRefreshed(
  source: SourceFreshness | null,
  elapsedS: number,
  refreshFailed: boolean,
): boolean {
  if (refreshFailed || elapsedS > ANSWER_BACKSTOP_S) {
    return false;
  }
  return source === null || source.stale || source.age_s + elapsedS <= source.stale_after_s;
}

/**
 * Whether an answer that arrived `elapsedS` seconds ago still counts as a whole: no refresh has
 * failed since, it is no older than `ANSWER_BACKSTOP_S`, and no source it called current or
 * partial has passed its own stale limit.
 */
export function isRefreshed(
  freshness: Freshness,
  elapsedS: number,
  refreshFailed: boolean,
): boolean {
  return SOURCES.every((name) => sourceRefreshed(freshness[name], elapsedS, refreshFailed));
}

export const SOURCE_NAMES: Record<SourceName, string> = {
  github: 'GitHub',
  sessions: 'Sessions',
  system: 'System',
};

/**
 * Whether a source is one to speak of: the system source is optional (D21), so its never having
 * reported is how most runs are, and no news. Once it has reported it is a source like the others.
 */
export function isExpected(name: SourceName, source: SourceFreshness | null): boolean {
  return name !== 'system' || source !== null;
}

/** The sources among `sources` that are not current, each with its health. */
export function unhealthy(
  freshness: Freshness,
  sources: readonly SourceName[] = SOURCES,
): { source: SourceName; health: Exclude<Health, 'current'> }[] {
  return sources.flatMap((source) => {
    const health = healthOf(freshness[source]);
    return health === 'current' || !isExpected(source, freshness[source])
      ? []
      : [{ source, health }];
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
 * What A2's 404 means for `id`, given the `freshness` it carries. "Not a workstream" is read from
 * the GitHub snapshot: said outright only when that source is current. When it has never
 * reported, or is stale or partial, the app does not hold the workstream, and cannot know that it
 * is not one.
 */
export function notAWorkstreamText(id: string, freshness: Freshness): string {
  const found = doubts(freshness, ['github']);
  return found.length === 0
    ? `${id} is not a workstream: it may be closed, or have no sub-issues any more.`
    : `${id} is not among the workstreams the app holds. But ${found.join(' and ')}, so it may still be one: collect GitHub again to know.`;
}

/**
 * What a workstream's progress says in words. With a gap (`missing`: sub-issues GitHub counts and
 * the snapshot does not hold, design G10) the count is never left to read as the whole: 0 of 0
 * with a gap is "not known", not "nothing to do".
 */
export function progressText(done: number, total: number, noun: string, missing = 0): string {
  if (missing === 0) {
    return `${String(done)} of ${plural(total, noun)} done`;
  }
  const gap = `${plural(missing, `sub-${noun}`)} not in the snapshot`;
  return total === 0
    ? `Progress not known: ${gap}`
    : `${String(done)} of ${plural(total, noun)} done, and ${gap}`;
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
  const source = freshness.github ?? freshness.sessions ?? freshness.system;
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

function sized(bytes: number, step: number): string {
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  let value = bytes;
  let unit = 0;
  // 999.5 and up would round to 1000 of its unit.
  while (value >= 999.5 && unit < units.length - 1) {
    value /= step;
    unit += 1;
  }
  return `${value < 10 && unit > 0 ? value.toFixed(1) : value.toFixed(0)} ${units[unit] ?? ''}`;
}

/** Memory as macOS shows it: 1024 to the unit, so a Mac sold with 24 GB has `24 GB`. */
export function formatMemory(bytes: number): string {
  return sized(bytes, 1024);
}

/** Disk space as macOS shows it: 1000 to the unit. */
export function formatDisk(bytes: number): string {
  return sized(bytes, 1000);
}

/** A share of the whole Mac: `12.5%`. */
export function formatPercent(share: number): string {
  return `${share.toFixed(1)}%`;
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

/** The sessions of a filtered forest that pass the filters themselves, parents first. */
export function matching(shown: readonly ShownSession[]): SessionNode[] {
  return shown.flatMap(({ session, matches, children }) => [
    ...(matches ? [session] : []),
    ...matching(children),
  ]);
}

/**
 * Where sessions are known to work (D6): attached to a workstream by evidence; in a repo with
 * the workstream unknown, counted per repo in code point order; or in no repo at all.
 */
export interface Placements {
  attached: number;
  inRepo: { repo: string; sessions: number }[];
  nowhere: number;
}

export function placements(sessions: readonly Pick<Session, 'workstream' | 'repo'>[]): Placements {
  const perRepo = new Map<string, number>();
  let attached = 0;
  let nowhere = 0;
  for (const { workstream, repo } of sessions) {
    if (workstream !== null) {
      attached += 1;
    } else if (repo === null) {
      nowhere += 1;
    } else {
      perRepo.set(repo, (perRepo.get(repo) ?? 0) + 1);
    }
  }
  const inRepo = [...perRepo.entries()]
    .sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0))
    .map(([repo, count]) => ({ repo, sessions: count }));
  return { attached, inRepo, nowhere };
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

/** A rule in words: a group's heading, a row's reason, and the rule filter's options. */
export const RULE_TITLES: Record<AttentionRule, string> = {
  'stale-source': 'No fresh data',
  'partial-source': 'Partial data',
  'pr-failing': 'Checks failing',
  'pr-ready': 'Ready to merge',
  'session-waiting': 'Waiting on you',
  'session-failed': 'Session failed',
  'issue-ready': 'Ready to start',
  'issue-orphan': 'In no workstream',
};

/** The rules that have an item, in the design's order (R1 to R8), each keeping the API's order. */
export function groupByRule<T extends { rule: AttentionRule }>(
  items: readonly T[],
): { rule: AttentionRule; items: T[] }[] {
  return AttentionRules.options.flatMap((rule) => {
    const members = items.filter((item) => item.rule === rule);
    return members.length === 0 ? [] : [{ rule, items: members }];
  });
}
