// V2, one workstream: the epic and how far along it is, its attention items, its issue tree (each
// issue with its state, blockers, and the PRs and sessions working on it), then its PRs, sessions
// and milestones.
import { memo, useCallback, useMemo } from 'react';

import { flattenIssues, notAWorkstreamText, plural } from '../domain/rules.ts';
import type { IssueNode, Pull, Session, Workstream } from '../domain/schemas.ts';
import type { WorkstreamsApi } from '../ports/WorkstreamsApi.ts';
import { Attention } from './Attention.tsx';
import { Empty, Frame } from './Frame.tsx';
import type { Look } from './looks.ts';
import { SESSION_STATES, checksText, sessionName } from './looks.ts';
import { Out, Section, Tag } from './parts.tsx';
import { OVERVIEW_HREF } from './route.ts';
import { CardFacts, MilestoneRow, PullRow, SessionRow } from './rows.tsx';
import { usePolled } from './usePolled.ts';

const CLOSED: Record<NonNullable<IssueNode['state_reason']>, Look> = {
  completed: { word: 'Done', tone: 'ok', shape: 'check' },
  reopened: { word: 'Done', tone: 'ok', shape: 'check' },
  not_planned: { word: 'Not planned', tone: 'quiet', shape: 'dash' },
  duplicate: { word: 'Duplicate', tone: 'quiet', shape: 'dash' },
};

/** What the tree looks up for each issue, worked out once per answer. */
interface Index {
  issues: Map<string, IssueNode>;
  pulls: Map<string, Pull>;
  sessions: Map<string, Session>;
  /** The refs the API's own `issue-ready` items name: it has already worked out G1. */
  ready: Set<string>;
}

function indexOf(data: Workstream): Index {
  return {
    issues: new Map(flattenIssues(data.tree).map((issue) => [issue.ref, issue])),
    pulls: new Map(data.pulls.map((pull) => [pull.ref, pull])),
    sessions: new Map(data.sessions.map((session) => [session.session_id, session])),
    ready: new Set(
      data.attention.filter((item) => item.rule === 'issue-ready').map((item) => item.ref),
    ),
  };
}

/** What the API said of an issue, in one word. */
function issueLook(node: IssueNode, index: Index): Look {
  if (node.state === 'closed') {
    return CLOSED[node.state_reason ?? 'completed'];
  }
  if (node.blocked_by.some((blocker) => blocker.open)) {
    return { word: 'Blocked', tone: 'watch', shape: 'square' };
  }
  if (index.ready.has(node.ref)) {
    return { word: 'Ready to start', tone: 'watch', shape: 'ring' };
  }
  return node.pulls.some((ref) => index.pulls.get(ref)?.state === 'open')
    ? { word: 'In review', tone: 'quiet', shape: 'half' }
    : { word: 'Open', tone: 'quiet', shape: 'ring' };
}

function IssueLinks({ node, index }: { node: IssueNode; index: Index }) {
  return (
    <ul className="links">
      {node.blocked_by.map(({ ref, open }) => {
        const blocker = index.issues.get(ref);
        return (
          <li key={`blocker ${ref}`}>
            Blocked by {blocker ? <Out href={blocker.url}>{ref}</Out> : ref}{' '}
            {open ? (
              <Tag tone="watch" shape="square">
                still open
              </Tag>
            ) : (
              <Tag tone="ok" shape="check">
                closed
              </Tag>
            )}
          </li>
        );
      })}
      {node.pulls.map((ref) => {
        const pull = index.pulls.get(ref);
        return (
          <li key={`pull ${ref}`}>
            PR{' '}
            {pull ? (
              <>
                <Out href={pull.url}>{ref}</Out> {pull.state},{' '}
                {checksText(pull.checks).toLowerCase()}
              </>
            ) : (
              ref
            )}
          </li>
        );
      })}
      {node.sessions.map((id) => {
        const session = index.sessions.get(id);
        return (
          <li key={`session ${id}`}>
            Session{' '}
            {session
              ? `${sessionName(session)}, ${SESSION_STATES[session.state].word.toLowerCase()}`
              : id.slice(0, 8)}
          </li>
        );
      })}
    </ul>
  );
}

function IssueItem({ node, index }: { node: IssueNode; index: Index }) {
  const look = issueLook(node, index);
  const linked = node.blocked_by.length + node.pulls.length + node.sessions.length > 0;
  return (
    <li>
      <div className={`row row--${look.tone} issue--${node.state}`}>
        <p className="row-main">
          <Tag tone={look.tone} shape={look.shape}>
            {look.word}
          </Tag>{' '}
          <Out href={node.url}>{node.title}</Out> <span className="ref">{node.ref}</span>
        </p>
        {(node.labels.length > 0 || node.milestone !== null) && (
          <p className="row-meta">
            {[
              ...node.labels,
              ...(node.milestone ? [`milestone ${node.milestone.title}`] : []),
            ].join(', ')}
          </p>
        )}
        {linked && <IssueLinks node={node} index={index} />}
      </div>
      {node.children.length > 0 && (
        <ul>
          {node.children.map((child) => (
            <IssueItem key={child.ref} node={child} index={index} />
          ))}
        </ul>
      )}
    </li>
  );
}

/**
 * The tree shows nothing that ages, so it is rendered once per answer, not at every tick of the
 * clock, and its lookups are built once per answer too.
 */
const IssueTree = memo(function IssueTree({ data }: { data: Workstream }) {
  const index = useMemo(() => indexOf(data), [data]);
  const { total, completed, missing } = data.workstream.progress;
  return (
    <Section title="Issues">
      {/* The count is the API's: every issue below the epic, which the tree lists first. */}
      <p className="tally">
        {plural(total, 'issue')} under the epic, {completed} done
        {/* G10: what GitHub counts in the tree and the snapshot does not hold is never left out. */}
        {missing > 0 &&
          `. GitHub counts ${plural(missing, 'more sub-issue')} that ${missing === 1 ? 'is' : 'are'} not in the snapshot, so this is not the whole tree.`}
      </p>
      <ul className="tree">
        <IssueItem node={data.tree} index={index} />
      </ul>
    </Section>
  );
});

export function WorkstreamView({ api, id }: { api: WorkstreamsApi; id: string }) {
  const polled = usePolled(useCallback(() => api.workstream(id), [api, id]));
  return (
    <>
      <p className="crumb">
        <a href={OVERVIEW_HREF}>Overview</a>
      </p>
      <h1>{polled.data?.workstream.title ?? `Workstream ${id}`}</h1>
      <Frame
        polled={polled}
        what={`workstream ${id}`}
        notAWorkstream={(freshness) => notAWorkstreamText(id, freshness)}
      >
        {(data, time) => (
          <>
            <section className="epic" aria-label="Epic">
              <p className="row-meta">
                <Out href={data.workstream.url}>{data.workstream.id}</Out>
              </p>
              <CardFacts card={data.workstream} time={time} />
            </section>
            <Attention items={data.attention} freshness={data.freshness} inWorkstream />
            <IssueTree data={data} />
            <Section title="Pull requests" count={data.pulls.length}>
              {data.pulls.length === 0 ? (
                <Empty
                  nothing="No pull request closes an issue of this workstream."
                  freshness={data.freshness}
                  sources={['github']}
                />
              ) : (
                <ul className="rows">
                  {data.pulls.map((pull) => (
                    <PullRow key={pull.ref} pull={pull} time={time} inWorkstream />
                  ))}
                </ul>
              )}
            </Section>
            <Section title="Sessions" count={data.sessions.length}>
              {data.sessions.length === 0 ? (
                <Empty
                  nothing="No session is attached to this workstream."
                  freshness={data.freshness}
                  sources={['sessions']}
                />
              ) : (
                <ul className="rows">
                  {data.sessions.map((session) => (
                    <li key={session.session_id}>
                      <SessionRow session={session} time={time} inWorkstream />
                    </li>
                  ))}
                </ul>
              )}
            </Section>
            {data.milestones.length > 0 && (
              <Section title="Milestones" count={data.milestones.length}>
                <ul className="rows">
                  {data.milestones.map((milestone) => (
                    <MilestoneRow
                      key={`${milestone.repo} ${String(milestone.number)}`}
                      milestone={milestone}
                      time={time}
                    />
                  ))}
                </ul>
              </Section>
            )}
          </>
        )}
      </Frame>
    </>
  );
}
