// V2, one workstream: the epic and how far along it is, its attention items, its issue tree (each
// issue with its state, blockers, and the PRs and sessions working on it), then its PRs, sessions
// and milestones.
import { useCallback } from 'react';

import { flattenIssues } from '../domain/rules.ts';
import type { IssueNode, Workstream } from '../domain/schemas.ts';
import type { WorkstreamsApi } from '../ports/WorkstreamsApi.ts';
import { Empty, Frame } from './Frame.tsx';
import type { Look } from './looks.ts';
import { SESSION_STATES, checksText, sessionName } from './looks.ts';
import { Out, Section, Tag } from './parts.tsx';
import { OVERVIEW_HREF } from './route.ts';
import { Attention, CardFacts, MilestoneRow, PullRow, SessionRow } from './rows.tsx';
import { usePolled } from './usePolled.ts';

const CLOSED: Record<NonNullable<IssueNode['state_reason']>, Look> = {
  completed: { word: 'Done', tone: 'ok', shape: 'check' },
  reopened: { word: 'Done', tone: 'ok', shape: 'check' },
  not_planned: { word: 'Not planned', tone: 'quiet', shape: 'dash' },
  duplicate: { word: 'Duplicate', tone: 'quiet', shape: 'dash' },
};

/** What the API said of an issue, in one word: it has already worked out what is ready (G1). */
function issueLook(node: IssueNode, data: Workstream): Look {
  if (node.state === 'closed') {
    return CLOSED[node.state_reason ?? 'completed'];
  }
  if (node.blocked_by.some((blocker) => blocker.open)) {
    return { word: 'Blocked', tone: 'watch', shape: 'square' };
  }
  if (data.attention.some((item) => item.rule === 'issue-ready' && item.ref === node.ref)) {
    return { word: 'Ready to start', tone: 'watch', shape: 'ring' };
  }
  const open = data.pulls.some((pull) => pull.state === 'open' && node.pulls.includes(pull.ref));
  return open
    ? { word: 'In review', tone: 'quiet', shape: 'half' }
    : { word: 'Open', tone: 'quiet', shape: 'ring' };
}

function IssueLinks({ node, data }: { node: IssueNode; data: Workstream }) {
  const issues = flattenIssues(data.tree);
  return (
    <ul className="links">
      {node.blocked_by.map(({ ref, open }) => {
        const blocker = issues.find((issue) => issue.ref === ref);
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
        const pull = data.pulls.find((candidate) => candidate.ref === ref);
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
        const session = data.sessions.find((candidate) => candidate.session_id === id);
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

function IssueItem({ node, data }: { node: IssueNode; data: Workstream }) {
  const look = issueLook(node, data);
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
        {linked && <IssueLinks node={node} data={data} />}
      </div>
      {node.children.length > 0 && (
        <ul>
          {node.children.map((child) => (
            <IssueItem key={child.ref} node={child} data={data} />
          ))}
        </ul>
      )}
    </li>
  );
}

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
        notFound={`${id} is not a workstream: it may be closed, or have no sub-issues any more.`}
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
            <Section title="Issues" count={data.workstream.progress.total}>
              <ul className="tree">
                <IssueItem node={data.tree} data={data} />
              </ul>
            </Section>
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
