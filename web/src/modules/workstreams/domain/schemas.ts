// The workstreams module's data (domain): zod schemas, the one source of each type. Framework-free:
// it imports zod and nothing else (eslint.base.js).
//
// The contract is the python half's models (modules/workstreams/domain/models.py and the snapshot
// models they build on, design sections 4 and 5) and the examples in contract/examples/, which
// schemas.test.ts parses with these schemas. Every object is strict, as the models forbid unknown
// fields: a shape that drifts fails here, loudly, instead of rendering half a page.
import { z } from 'zod';

/**
 * RFC 3339 in UTC to the second: `2026-01-01T12:00:00Z`. As strict as the contract's `Timestamp`:
 * no offset, and (precision 0) no fraction of a second.
 */
export const Timestamp = z.iso.datetime({ precision: 0 });

const count = z.int().nonnegative();
const text = z.string().min(1);

/** A repo: `owner/name`. */
export const RepoRef = z.string().regex(/^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/);
/** An issue or a PR: `owner/name#number`. */
export const ItemRef = z.string().regex(/^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+#[1-9][0-9]*$/);
/** Design D12: the only URLs the app renders as links. */
export const GithubUrl = z
  .string()
  .max(2048)
  .regex(/^https:\/\/github\.com\/\S*$/);

export const SnapshotError = z.strictObject({ target: z.string(), message: z.string() });

export const SourceFreshness = z.strictObject({
  collected_at: Timestamp,
  age_s: count,
  stale: z.boolean(),
  /** The source's stale limit in seconds: what `stale` was judged against (rule R1). */
  stale_after_s: z.int().positive(),
  complete: z.boolean(),
  errors: z.array(SnapshotError),
});
export type SourceFreshness = z.infer<typeof SourceFreshness>;

/** Beside the payload of every response; a source that has never reported is null. */
export const Freshness = z.strictObject({
  github: SourceFreshness.nullable(),
  sessions: SourceFreshness.nullable(),
  system: SourceFreshness.nullable(),
});
export type Freshness = z.infer<typeof Freshness>;

/**
 * The body of A2's 404, `NotFoundResponse`: what was asked for is not a workstream in the latest
 * GitHub snapshot, and `freshness` says how far that snapshot can be trusted.
 */
export const NotFound = z.strictObject({ freshness: Freshness, detail: z.string() });
export type NotFound = z.infer<typeof NotFound>;

export const SOURCES = ['github', 'sessions', 'system'] as const;
export type SourceName = (typeof SOURCES)[number];

// Attention items.

export const AttentionRule = z.enum([
  'stale-source',
  'partial-source',
  'pr-failing',
  'pr-ready',
  'session-waiting',
  'session-failed',
  'issue-ready',
  'issue-orphan',
]);
export type AttentionRule = z.infer<typeof AttentionRule>;

export const Severity = z.enum(['act', 'watch']);
export type Severity = z.infer<typeof Severity>;

export const AttentionItem = z.strictObject({
  rule: AttentionRule,
  severity: Severity,
  title: z.string(),
  /** An issue or PR ref, `session:<session_id>` or `source:<name>`. */
  ref: z
    .string()
    .regex(
      /^(?:[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+#[1-9][0-9]*|session:.+|source:(?:github|sessions|system))$/,
    ),
  url: GithubUrl.nullable(),
  workstream: ItemRef.nullable(),
});
export type AttentionItem = z.infer<typeof AttentionItem>;

// The overview, A1.

export const Card = z.strictObject({
  id: ItemRef,
  title: z.string(),
  url: GithubUrl,
  repo: RepoRef,
  /**
   * `total` and `completed` count the issues the snapshot holds below the epic; `missing` is how
   * many sub-issues GitHub counts in the tree that the snapshot does not hold (design G10).
   */
  progress: z.strictObject({ total: count, completed: count, missing: count }),
  open_pulls: count,
  failing_pulls: count,
  sessions: z.strictObject({ busy: count, idle: count, ended: count }),
  ready: count,
  blocked: count,
  last_activity_at: Timestamp,
  attention: z.strictObject({ act: count, watch: count }),
});
export type Card = z.infer<typeof Card>;

export const Counts = z.strictObject({
  workstreams: count,
  open_issues: count,
  open_pulls: count,
  live_sessions: count,
  attention_act: count,
  attention_watch: count,
});
export type Counts = z.infer<typeof Counts>;

/** What one repo has in no workstream; `repo` is null for live sessions with no repo (G8). */
export const Unattached = z.strictObject({
  repo: RepoRef.nullable(),
  open_issues: count,
  open_pulls: count,
  live_sessions: count,
});
export type Unattached = z.infer<typeof Unattached>;

/** A1, GET /api/workstreams/overview: the python half's `OverviewResponse`. */
export const Overview = z.strictObject({
  freshness: Freshness,
  counts: Counts,
  attention: z.array(AttentionItem),
  workstreams: z.array(Card),
  unattached: z.array(Unattached),
});
export type Overview = z.infer<typeof Overview>;

// One workstream, A2.

export const IssueState = z.enum(['open', 'closed']);

export const Blocker = z.strictObject({ ref: ItemRef, open: z.boolean() });
export type Blocker = z.infer<typeof Blocker>;

const issueFields = {
  ref: ItemRef,
  title: z.string(),
  state: IssueState,
  state_reason: z.enum(['completed', 'not_planned', 'duplicate', 'reopened']).nullable(),
  url: GithubUrl,
  labels: z.array(z.string()),
  milestone: z
    .strictObject({ repo: RepoRef, number: z.int().positive(), title: z.string() })
    .nullable(),
  blocked_by: z.array(Blocker),
  /** The PRs that close it (refs). */
  pulls: z.array(ItemRef),
  /** Ids of the sessions on the head branch of a PR that closes it. */
  sessions: z.array(text),
};
export type IssueNode = z.infer<z.ZodObject<typeof issueFields>> & { children: IssueNode[] };
/** An issue in a workstream's tree, with its sub-issues in issue-number order. */
export const IssueNode: z.ZodType<IssueNode> = z.strictObject({
  ...issueFields,
  get children() {
    return z.array(IssueNode);
  },
});

export const ChecksState = z.enum(['passing', 'failing', 'pending', 'none']);
export type ChecksState = z.infer<typeof ChecksState>;
export const ReviewDecision = z.enum(['approved', 'changes_requested', 'review_required']);
export type ReviewDecision = z.infer<typeof ReviewDecision>;

/** A PR (section 4.1), placed in its workstream. */
export const Pull = z.strictObject({
  ref: ItemRef,
  title: z.string(),
  state: z.enum(['open', 'merged', 'closed']),
  draft: z.boolean(),
  url: GithubUrl,
  head_ref: text,
  head_repo: RepoRef.nullable(),
  base_ref: text,
  author: text,
  closes: z.array(ItemRef),
  review_decision: ReviewDecision.nullable(),
  checks: z.strictObject({ state: ChecksState, failing: z.array(text) }),
  merge_state: z.enum([
    'clean',
    'blocked',
    'behind',
    'dirty',
    'unstable',
    'has_hooks',
    'draft',
    'unknown',
  ]),
  created_at: Timestamp,
  updated_at: Timestamp,
  merged_at: Timestamp.nullable(),
  workstream: ItemRef.nullable(),
  sessions: z.array(text),
});
export type Pull = z.infer<typeof Pull>;

export const SessionState = z.enum(['busy', 'idle', 'stopped', 'failed', 'dead']);
export type SessionState = z.infer<typeof SessionState>;

/** A share of the whole Mac, 0 to 100, whatever its number of cores. */
const percent = z.number().min(0).max(100);

const usageFields = { cpu_percent: percent, memory_bytes: count, processes: count };
export const SystemUsage = z.strictObject(usageFields);
export type SystemUsage = z.infer<typeof SystemUsage>;

const sessionFields = {
  session_id: text,
  name: text.nullable(),
  account: text,
  kind: z.enum(['background', 'interactive', 'transcript', 'record']),
  state: SessionState,
  backend: z.enum(['bg', 'tmux', 'ext']).nullable(),
  repo: RepoRef.nullable(),
  /** The working directory's name, never a path. */
  repo_dir: z
    .string()
    .regex(/^[^/\\]+$/)
    .refine((name) => name !== '.' && name !== '..'),
  branch: text.nullable(),
  worktree: z.boolean(),
  parent_session_id: text.nullable(),
  remote_control: z.enum(['ok', 'down', 'none']),
  /** Null when the approvals could not be read: unknown, never zero. */
  pending_approvals: count.nullable(),
  waiting: z.boolean(),
  started_at: Timestamp,
  last_agent_at: Timestamp.nullable(),
  last_user_at: Timestamp.nullable(),
  ended_at: Timestamp.nullable(),
  last_activity_at: Timestamp,
  workstream: ItemRef.nullable(),
  /** The evidence that attached it, strongest first (D6); null when it is in no workstream. */
  attach_reason: z.enum(['explicit', 'branch', 'branch-ref', 'name-ref', 'lineage']).nullable(),
  /** What a live session's processes use, at `measured_at`; null when not known (D21), never zero. */
  resources: z.strictObject({ ...usageFields, measured_at: Timestamp }).nullable(),
};
/** A session (section 4.2 without `attached_to`), placed in its workstream (D6). */
export const Session = z.strictObject(sessionFields);
export type Session = z.infer<typeof Session>;

export type SessionNode = Session & { children: SessionNode[] };
/** A session and the sessions it started, by `started_at`. */
export const SessionNode: z.ZodType<SessionNode> = z.strictObject({
  ...sessionFields,
  get children() {
    return z.array(SessionNode);
  },
});

/** A milestone (section 4.1) and the workstreams with an issue in it. */
export const Milestone = z.strictObject({
  repo: RepoRef,
  number: z.int().positive(),
  title: z.string(),
  state: IssueState,
  due_on: Timestamp.nullable(),
  open_issues: count,
  closed_issues: count,
  url: GithubUrl,
  workstreams: z.array(ItemRef),
});
export type Milestone = z.infer<typeof Milestone>;

/** A2, GET /api/workstreams/items/{owner}/{repo}/{number}: `WorkstreamResponse`. */
export const Workstream = z.strictObject({
  freshness: Freshness,
  workstream: Card,
  tree: IssueNode,
  pulls: z.array(Pull),
  sessions: z.array(Session),
  milestones: z.array(Milestone),
  attention: z.array(AttentionItem),
});
export type Workstream = z.infer<typeof Workstream>;

/** A3, GET /api/workstreams/sessions: `SessionsResponse`, a forest by lineage. */
export const Sessions = z.strictObject({
  freshness: Freshness,
  teams: z.array(SessionNode),
  /**
   * Sessions the tool lists in its state `unknown` (D16): each may be live, none is in `teams`.
   * Null when it is not known (no sessions snapshot, or one stored before the count existed):
   * never zero.
   */
  state_unknown: count.nullable(),
});
export type Sessions = z.infer<typeof Sessions>;

/** A4, GET /api/workstreams/milestones: `MilestonesResponse`. */
export const Milestones = z.strictObject({
  freshness: Freshness,
  milestones: z.array(Milestone),
});
export type Milestones = z.infer<typeof Milestones>;

/** A5, GET /api/workstreams/pulls: `PullsResponse`. */
export const Pulls = z.strictObject({ freshness: Freshness, pulls: z.array(Pull) });
export type Pulls = z.infer<typeof Pulls>;

const load = z.number().nonnegative();

/** The Mac as a whole, as the system source measured it (section 4.3). */
export const SystemMachine = z.strictObject({
  cpu_percent: percent,
  cpu_count: z.int().positive(),
  load_1m: load,
  load_5m: load,
  load_15m: load,
  memory_total_bytes: count,
  memory_used_bytes: count,
  memory_compressed_bytes: count,
  swap_total_bytes: count,
  swap_used_bytes: count,
  disk_total_bytes: count,
  disk_free_bytes: count,
});
export type SystemMachine = z.infer<typeof SystemMachine>;

/** A live session's share; name, account and workstream are null when the join has no such session. */
export const SystemSessionRow = z.strictObject({
  ...usageFields,
  session_id: text,
  name: text.nullable(),
  account: text.nullable(),
  workstream: ItemRef.nullable(),
});
export type SystemSessionRow = z.infer<typeof SystemSessionRow>;

export const SystemView = z.strictObject({
  machine: SystemMachine,
  /** The sessions' sum. */
  attributed: SystemUsage,
  /** Every process in no session's tree. */
  other: SystemUsage,
  /** What the Mac was busy with beyond both: processes that ended while it was measured. */
  untraced_cpu_percent: percent,
  /** The largest memory first. */
  sessions: z.array(SystemSessionRow),
});
export type SystemView = z.infer<typeof SystemView>;

/** A6, GET /api/workstreams/system: `SystemResponse`. */
export const System = z.strictObject({ freshness: Freshness, system: SystemView.nullable() });
export type System = z.infer<typeof System>;
