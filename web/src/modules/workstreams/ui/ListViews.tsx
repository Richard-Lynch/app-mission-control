// V3 sessions and teams, V4 milestones, V5 pull requests: each one list of the read API, shaped
// for its question (who is running on what, where each milestone is, which PRs need what).
import { useCallback } from 'react';

import type { SessionFilter, ShownSession } from '../domain/rules.ts';
import {
  PULL_GROUP_TITLES,
  SESSION_FILTERS,
  countMatches,
  filterTeams,
  flattenTeams,
  groupPulls,
  matching,
  placements,
  plural,
} from '../domain/rules.ts';
import type { Milestone, Session } from '../domain/schemas.ts';
import type { WorkstreamsApi } from '../ports/WorkstreamsApi.ts';
import { Empty, Frame } from './Frame.tsx';
import { sessionName } from './looks.ts';
import { Section } from './parts.tsx';
import { sessionsHref } from './route.ts';
import { MilestoneRow, PullRow, SessionRow } from './rows.tsx';
import { usePolled } from './usePolled.ts';

const FILTER_WORDS: Record<SessionFilter, string> = {
  all: 'Any state',
  live: 'Live (busy or idle)',
  busy: 'Busy',
  idle: 'Idle',
  ended: 'Ended',
  failed: 'Failed or dead',
};

function SessionItem({ shown, time }: { shown: ShownSession; time: number }) {
  return (
    <li>
      <SessionRow session={shown.session} time={time} outside={!shown.matches} />
      {shown.children.length > 0 && (
        <ul aria-label={`Started by ${sessionName(shown.session)}`}>
          {shown.children.map((child) => (
            <SessionItem key={child.session.session_id} shown={child} time={time} />
          ))}
        </ul>
      )}
    </li>
  );
}

/**
 * D16: the sessions the tool lists in a state it does not know are counted here, never shown as
 * rows. No filter applies to them: nothing but their number is known. A count that is not known
 * (a snapshot stored before it existed) is said, not shown as none.
 */
function SetAside({ count, reported }: { count: number | null; reported: boolean }) {
  if (count === null) {
    return reported ? (
      <p className="set-aside">
        Not known: how many sessions the sessions tool lists in a state it does not know. The next
        sessions snapshot counts them.
      </p>
    ) : null;
  }
  if (count === 0) {
    return null;
  }
  return (
    <p className="set-aside">
      Not shown: {plural(count, 'session')} that the sessions tool lists in a state it does not
      know. {count === 1 ? 'It' : 'Each'} may be live.
    </p>
  );
}

/**
 * D6: where the sessions that pass the filters are known to work. A session attaches to a
 * workstream by evidence only; one known only to be in a repo is counted against that repo, its
 * workstream unknown, and never attached by guess.
 */
function Placed({ sessions }: { sessions: readonly Session[] }) {
  const { attached, inRepo, nowhere } = placements(sessions);
  const unknown = inRepo.reduce((total, row) => total + row.sessions, 0);
  if (sessions.length === 0) {
    return null;
  }
  return (
    <section className="placed" aria-label="Where sessions work">
      <p>
        {attached} of {plural(sessions.length, 'session')} attached to a workstream by evidence.
      </p>
      {unknown > 0 && (
        <>
          <p>In a repo, workstream unknown: {plural(unknown, 'session')}.</p>
          <ul aria-label="In a repo, workstream unknown">
            {inRepo.map((row) => (
              <li key={row.repo}>
                {row.repo}: {row.sessions}
              </li>
            ))}
          </ul>
        </>
      )}
      {nowhere > 0 && <p>In no repo and no workstream: {plural(nowhere, 'session')}.</p>}
    </section>
  );
}

/** V3. The filters live in the URL, so a filtered view can be reloaded or bookmarked. */
export function SessionsView({
  api,
  state,
  account,
}: {
  api: WorkstreamsApi;
  state: SessionFilter;
  account: string | null;
}) {
  const polled = usePolled(useCallback(() => api.sessions(), [api]));
  return (
    <>
      <h1>Sessions and teams</h1>
      <Frame polled={polled} what="sessions">
        {({ freshness, teams, state_unknown }, time) => {
          const all = flattenTeams(teams);
          const accounts = [...new Set(all.map((session) => session.account))].sort();
          const shown = filterTeams(teams, state, account);
          return (
            <>
              <div className="filters" role="group" aria-label="Filters">
                <label>
                  State
                  <select
                    value={state}
                    onChange={(event) => {
                      window.location.hash = sessionsHref(event.target.value, account);
                    }}
                  >
                    {SESSION_FILTERS.map((filter) => (
                      <option key={filter} value={filter}>
                        {FILTER_WORDS[filter]}
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  Account
                  <select
                    value={account ?? ''}
                    onChange={(event) => {
                      window.location.hash = sessionsHref(state, event.target.value || null);
                    }}
                  >
                    <option value="">Any account</option>
                    {accounts.map((name) => (
                      <option key={name} value={name}>
                        {name}
                      </option>
                    ))}
                    {/* An account from the URL that no session has: the filter is applied, so
                        the control says so instead of reading "Any account". */}
                    {account !== null && !accounts.includes(account) && (
                      <option value={account}>{account} (no session has it)</option>
                    )}
                  </select>
                </label>
              </div>
              <p className="tally" role="status">
                Showing {countMatches(shown)} of {plural(all.length, 'session')}
              </p>
              <SetAside count={state_unknown} reported={freshness.sessions !== null} />
              <Placed sessions={matching(shown)} />
              {all.length === 0 ? (
                <Empty
                  // "None is live" only when the snapshot counted none in a state the tool does
                  // not know: with such sessions, or a count that is not known, it cannot be said.
                  nothing={
                    state_unknown === 0
                      ? 'No sessions: none is live, and none ended in the last 7 days.'
                      : 'No sessions to show: none is known to be live, and none ended in the last 7 days.'
                  }
                  freshness={freshness}
                  sources={['sessions']}
                />
              ) : shown.length === 0 ? (
                <Empty
                  nothing="No session matches these filters."
                  freshness={freshness}
                  sources={['sessions']}
                >
                  <a href={sessionsHref()}>Show every session</a>
                </Empty>
              ) : (
                <ul className="tree" aria-label="Sessions by team">
                  {shown.map((root) => (
                    <SessionItem key={root.session.session_id} shown={root} time={time} />
                  ))}
                </ul>
              )}
            </>
          );
        }}
      </Frame>
    </>
  );
}

function byRepo(milestones: readonly Milestone[]): { repo: string; milestones: Milestone[] }[] {
  const repos = [...new Set(milestones.map((milestone) => milestone.repo))];
  return repos.map((repo) => ({
    repo,
    milestones: milestones.filter((milestone) => milestone.repo === repo),
  }));
}

/** V4: per repo, each milestone's progress and due date. */
export function MilestonesView({ api }: { api: WorkstreamsApi }) {
  const polled = usePolled(useCallback(() => api.milestones(), [api]));
  return (
    <>
      <h1>Milestones</h1>
      <Frame polled={polled} what="milestones">
        {({ freshness, milestones }, time) => (
          <>
            {milestones.length === 0 && (
              <Empty nothing="No milestones." freshness={freshness} sources={['github']} />
            )}
            {byRepo(milestones).map(({ repo, milestones: ofRepo }) => (
              <Section key={repo} title={repo} count={ofRepo.length}>
                <ul className="rows">
                  {ofRepo.map((milestone) => (
                    <MilestoneRow key={milestone.number} milestone={milestone} time={time} />
                  ))}
                </ul>
              </Section>
            ))}
          </>
        )}
      </Frame>
    </>
  );
}

/** V5: every PR in the snapshot, grouped by what its checks and review say. */
export function PullsView({ api }: { api: WorkstreamsApi }) {
  const polled = usePolled(useCallback(() => api.pulls(), [api]));
  return (
    <>
      <h1>Pull requests</h1>
      <Frame polled={polled} what="pull requests">
        {({ freshness, pulls }, time) => (
          <>
            {pulls.length === 0 && (
              <Empty
                nothing="No pull requests: none is open, and none was merged or closed in the last 14 days."
                freshness={freshness}
                sources={['github']}
              />
            )}
            {groupPulls(pulls).map(({ group, pulls: ofGroup }) => (
              <Section key={group} title={PULL_GROUP_TITLES[group]} count={ofGroup.length}>
                <ul className="rows">
                  {ofGroup.map((pull) => (
                    <PullRow key={pull.ref} pull={pull} time={time} />
                  ))}
                </ul>
              </Section>
            ))}
          </>
        )}
      </Frame>
    </>
  );
}
