// The rows the views share: an attention item, a workstream's facts, a pull request, a session, a
// milestone. Each row's left rail and tags carry its state in shape and words, never colour alone.
import type { ReactNode } from 'react';

import type { PullGroup } from '../domain/rules.ts';
import { emptyText, formatDate, plural, pullGroup } from '../domain/rules.ts';
import type {
  AttentionItem,
  AttentionRule,
  Card,
  Freshness,
  Milestone,
  Pull,
  ReviewDecision,
  Session,
  Severity,
} from '../domain/schemas.ts';
import { SOURCES } from '../domain/schemas.ts';
import type { Look } from './looks.ts';
import { CHECKS, SESSION_STATES, checksText, sessionName } from './looks.ts';
import type { Shape, Tone } from './parts.tsx';
import { Ago, Mark, Out, Progress, Section, Tag } from './parts.tsx';
import { sessionsHref, workstreamHref } from './route.ts';

// Attention (U2).

const RULES: Record<AttentionRule, string> = {
  'stale-source': 'No fresh data',
  'partial-source': 'Partial data',
  'pr-failing': 'Checks failing',
  'pr-ready': 'Ready to merge',
  'session-waiting': 'Waiting on you',
  'session-failed': 'Session failed',
  'issue-ready': 'Ready to start',
  'issue-orphan': 'In no workstream',
};

const SEVERITIES: { severity: Severity; title: string; shape: Shape }[] = [
  { severity: 'act', title: 'Needs you', shape: 'alert' },
  { severity: 'watch', title: 'Worth a look', shape: 'ring' },
];

function AttentionSubject({ item }: { item: AttentionItem }) {
  if (item.url !== null) {
    return (
      <>
        <Out href={item.url}>{item.title}</Out> <span className="ref">{item.ref}</span>
      </>
    );
  }
  if (item.ref.startsWith('session:')) {
    return <a href={sessionsHref()}>{item.title}</a>;
  }
  if (item.ref.startsWith('source:')) {
    return <span>{item.title} collector</span>;
  }
  // An issue or a PR with no URL: named as what it is, with nothing to follow.
  return (
    <>
      <span>{item.title}</span> <span className="ref">{item.ref}</span>
    </>
  );
}

/**
 * The attention list: what needs the reader (`act`) always above what is only worth a look
 * (`watch`), whatever order the items arrive in.
 */
export function Attention({
  items,
  freshness,
  inWorkstream = false,
}: {
  items: readonly AttentionItem[];
  freshness: Freshness;
  /** On a workstream's own page, where naming the workstream again says nothing. */
  inWorkstream?: boolean;
}) {
  return (
    <Section title="Attention" count={items.length}>
      {items.length === 0 && (
        <p className="empty">{emptyText('Nothing needs you right now.', freshness, SOURCES)}</p>
      )}
      {SEVERITIES.map(({ severity, title, shape }) => {
        const of = items.filter((item) => item.severity === severity);
        return (
          of.length > 0 && (
            <div key={severity} className={`attention attention--${severity}`}>
              <h3>
                <Mark shape={shape} />
                {title} <span className="count">{of.length}</span>
              </h3>
              <ul className="rows" aria-label={title}>
                {of.map((item) => (
                  <li key={`${item.rule} ${item.ref}`} className={`row row--${severity}`}>
                    <p className="row-main">
                      <AttentionSubject item={item} />
                    </p>
                    <p className="row-meta">
                      <strong>{RULES[item.rule]}</strong>
                      {!inWorkstream && item.workstream !== null && (
                        <>
                          {' in '}
                          <a href={workstreamHref(item.workstream)}>{item.workstream}</a>
                        </>
                      )}
                    </p>
                  </li>
                ))}
              </ul>
            </div>
          )
        );
      })}
    </Section>
  );
}

// A workstream's facts: on its card (V1) and at the head of its page (V2).

export function CardFacts({ card, time }: { card: Card; time: number }) {
  const { sessions, attention } = card;
  return (
    <>
      <Progress done={card.progress.completed} total={card.progress.total} noun="issue" />
      <ul className="tags">
        {attention.act > 0 && (
          <li>
            <Tag tone="act" shape="alert">
              {attention.act} need you
            </Tag>
          </li>
        )}
        {attention.watch > 0 && (
          <li>
            <Tag tone="watch" shape="ring">
              {attention.watch} to look at
            </Tag>
          </li>
        )}
        <li>
          {card.failing_pulls > 0 ? (
            <Tag tone="act" shape="cross">
              {plural(card.open_pulls, 'open PR')}, {card.failing_pulls} failing
            </Tag>
          ) : (
            <Tag>{plural(card.open_pulls, 'open PR')}</Tag>
          )}
        </li>
        <li>
          <Tag>
            Sessions: {sessions.busy} busy, {sessions.idle} idle, {sessions.ended} ended
          </Tag>
        </li>
        <li>
          <Tag>{card.ready} ready</Tag>
        </li>
        <li>
          {card.blocked > 0 ? (
            <Tag tone="watch" shape="square">
              {card.blocked} blocked
            </Tag>
          ) : (
            <Tag>0 blocked</Tag>
          )}
        </li>
      </ul>
      <p className="row-meta">
        Last activity <Ago at={card.last_activity_at} time={time} />
      </p>
    </>
  );
}

// Pull requests (V2, V5).

const REVIEW: Record<ReviewDecision | 'none', Look> = {
  approved: { word: 'Approved', tone: 'ok', shape: 'check' },
  changes_requested: { word: 'Changes requested', tone: 'act', shape: 'cross' },
  review_required: { word: 'Review required', tone: 'watch', shape: 'ring' },
  none: { word: 'No review decision', tone: 'quiet', shape: 'dash' },
};

const MERGE: Record<Pull['merge_state'], string | null> = {
  clean: 'Can merge now',
  blocked: 'Merge blocked',
  behind: 'Behind its base',
  dirty: 'Has conflicts',
  unstable: 'Mergeable, checks not green',
  has_hooks: 'Mergeable, with hooks',
  draft: null, // the Draft tag says it
  unknown: null,
};

const GROUP_TONE: Record<PullGroup, Tone> = {
  failing: 'act',
  changes: 'act',
  ready: 'act',
  review: 'watch',
  pending: 'watch',
  draft: 'quiet',
  open: 'quiet',
  done: 'quiet',
};

function PullState({ pull }: { pull: Pull }) {
  if (pull.state !== 'open') {
    return (
      <li>
        {pull.state === 'merged' ? (
          <Tag tone="ok" shape="check">
            Merged
          </Tag>
        ) : (
          <Tag shape="dash">Closed, not merged</Tag>
        )}
      </li>
    );
  }
  const checks = CHECKS[pull.checks.state];
  const review = REVIEW[pull.review_decision ?? 'none'];
  const merge = MERGE[pull.merge_state];
  return (
    <>
      <li>
        <Tag tone={checks.tone} shape={checks.shape}>
          {checksText(pull.checks)}
        </Tag>
      </li>
      <li>
        <Tag tone={review.tone} shape={review.shape}>
          {review.word}
        </Tag>
      </li>
      {pull.draft && (
        <li>
          <Tag>Draft</Tag>
        </li>
      )}
      {merge !== null && (
        <li>
          <Tag>{merge}</Tag>
        </li>
      )}
    </>
  );
}

export function PullRow({
  pull,
  time,
  inWorkstream = false,
}: {
  pull: Pull;
  time: number;
  inWorkstream?: boolean;
}) {
  return (
    <li className={`row row--${GROUP_TONE[pullGroup(pull)]}`}>
      <p className="row-main">
        <Out href={pull.url}>{pull.title}</Out> <span className="ref">{pull.ref}</span>
      </p>
      <ul className="tags">
        <PullState pull={pull} />
      </ul>
      <p className="row-meta">
        {pull.head_ref} into {pull.base_ref}, by {pull.author}, updated{' '}
        <Ago at={pull.updated_at} time={time} />
      </p>
      <p className="row-meta">
        {pull.closes.length > 0 ? `Closes ${pull.closes.join(', ')}` : 'Closes no issue'}
        {!inWorkstream &&
          (pull.workstream === null ? (
            ', in no workstream'
          ) : (
            <>
              {', in '}
              <a href={workstreamHref(pull.workstream)}>{pull.workstream}</a>
            </>
          ))}
        {pull.sessions.length > 0 && (
          <>
            {', '}
            <a href={sessionsHref()}>{plural(pull.sessions.length, 'session')} on its branch</a>
          </>
        )}
      </p>
    </li>
  );
}

// Sessions (V2, V3).

const ATTACHED: Record<NonNullable<Session['attach_reason']>, string> = {
  explicit: 'by an attach rule',
  branch: 'by its branch',
  lineage: 'through its parent',
};

function approvals(pending: number | null): ReactNode {
  if (pending === null) {
    // Unknown is not zero: the collector could not read them.
    return (
      <li>
        <Tag tone="watch" shape="half">
          Approvals unknown
        </Tag>
      </li>
    );
  }
  return (
    pending > 0 && (
      <li>
        <Tag tone="act" shape="alert">
          {plural(pending, 'approval')} pending
        </Tag>
      </li>
    )
  );
}

export function SessionRow({
  session,
  time,
  inWorkstream = false,
  outside = false,
}: {
  session: Session;
  time: number;
  inWorkstream?: boolean;
  /** Shown only as the parent of a session that passes the filters. */
  outside?: boolean;
}) {
  const state = SESSION_STATES[session.state];
  const needsReader = session.waiting || (session.pending_approvals ?? 0) > 0;
  const tone = needsReader ? 'act' : state.tone;
  return (
    <div className={`row row--${tone}${outside ? ' row--outside' : ''}`}>
      <p className="row-main">
        <Tag tone={state.tone} shape={state.shape}>
          {state.word}
        </Tag>{' '}
        <strong>{sessionName(session)}</strong>
      </p>
      <ul className="tags">
        {session.waiting && (
          <li>
            <Tag tone="act" shape="alert">
              Waiting on you
            </Tag>
          </li>
        )}
        {approvals(session.pending_approvals)}
        {session.remote_control === 'down' && (
          <li>
            <Tag tone="watch" shape="cross">
              Remote control down
            </Tag>
          </li>
        )}
        {outside && (
          <li>
            <Tag>Outside the filters</Tag>
          </li>
        )}
      </ul>
      <p className="row-meta">
        {session.ended_at === null ? (
          <>
            Last active <Ago at={session.last_activity_at} time={time} />
          </>
        ) : (
          <>
            Ended <Ago at={session.ended_at} time={time} />
          </>
        )}
        , account {session.account}, {session.kind}
      </p>
      <p className="row-meta">
        {session.repo ?? `Directory ${session.repo_dir}`}
        {session.branch !== null && ` on ${session.branch}`}
        {!inWorkstream &&
          (session.workstream === null || session.attach_reason === null ? (
            ', in no workstream'
          ) : (
            <>
              {', in '}
              <a href={workstreamHref(session.workstream)}>{session.workstream}</a>{' '}
              {ATTACHED[session.attach_reason]}
            </>
          ))}
      </p>
    </div>
  );
}

// Milestones (V2, V4).

export function MilestoneRow({ milestone, time }: { milestone: Milestone; time: number }) {
  const { due_on: due } = milestone;
  const open = milestone.state === 'open';
  const overdue = open && due !== null && Date.parse(due) < time;
  return (
    <li className={`row row--${overdue ? 'act' : 'quiet'}`}>
      <p className="row-main">
        <Out href={milestone.url}>{milestone.title}</Out>{' '}
        <span className="ref">
          {milestone.repo} milestone {milestone.number}
        </span>
      </p>
      <Progress
        done={milestone.closed_issues}
        total={milestone.open_issues + milestone.closed_issues}
        noun="issue"
      />
      <ul className="tags">
        <li>
          {open ? (
            <Tag shape="ring">Open</Tag>
          ) : (
            <Tag tone="ok" shape="check">
              Closed
            </Tag>
          )}
        </li>
        <li>
          {due === null ? (
            <Tag>No due date</Tag>
          ) : overdue ? (
            <Tag tone="act" shape="alert">
              Overdue since {formatDate(due)}
            </Tag>
          ) : (
            <Tag>Due {formatDate(due)}</Tag>
          )}
        </li>
      </ul>
      <p className="row-meta">
        {milestone.workstreams.length === 0
          ? 'In no workstream'
          : milestone.workstreams.map((id, index) => (
              <span key={id}>
                {index === 0 ? 'In ' : ', '}
                <a href={workstreamHref(id)}>{id}</a>
              </span>
            ))}
      </p>
    </li>
  );
}
