// V3 sessions and teams, V4 milestones, V5 pull requests: each one list of the read API, shaped
// for its question (who is running on what, where each milestone is, which PRs need what).
import { useCallback } from 'react';

import {
  MILESTONE_FILTERS,
  PULL_FILTERS,
  chosenFrom,
  filterRows,
  isFiltered,
  noMatch,
  pullText,
  textFrom,
} from '../domain/filters.ts';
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
import { Choose, ClearLink, Filters, Matched } from './Filters.tsx';
import { FoldedRows } from './Fold.tsx';
import { Empty, Frame } from './Frame.tsx';
import { sessionName } from './looks.ts';
import { Section } from './parts.tsx';
import { bareHref, go, keepShown, queryOf, sessionsHref, useHash } from './route.ts';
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

/** Every state but "any", which is the filter off. */
const STATE_OPTIONS = SESSION_FILTERS.filter((filter) => filter !== 'all').map((filter) => ({
  value: filter,
  word: FILTER_WORDS[filter],
}));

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
                <Choose
                  label="State"
                  any={FILTER_WORDS.all}
                  value={state === 'all' ? null : state}
                  options={STATE_OPTIONS}
                  missing="no session has it"
                  onChoose={(value) => {
                    // What the banner shows beside the list stays as it was (W13).
                    go(keepShown(window.location.hash, sessionsHref(value ?? 'all', account)));
                  }}
                />
                <Choose
                  label="Account"
                  any="Any account"
                  value={account}
                  options={accounts.map((name) => ({ value: name, word: name }))}
                  missing="no session has it"
                  onChoose={(value) => {
                    go(keepShown(window.location.hash, sessionsHref(state, value)));
                  }}
                />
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

/**
 * V4: per repo, each milestone's progress and due date, under the filters the address holds
 * (W12): its repo, and open or closed.
 */
export function MilestonesView({ api }: { api: WorkstreamsApi }) {
  const polled = usePolled(useCallback(() => api.milestones(), [api]));
  const hash = useHash();
  const chosen = chosenFrom(MILESTONE_FILTERS, queryOf(hash));
  return (
    <>
      <h1>Milestones</h1>
      <Frame polled={polled} what="milestones">
        {({ freshness, milestones }, time) => {
          const shown = filterRows(MILESTONE_FILTERS, milestones, chosen);
          if (milestones.length === 0) {
            // With nothing at all, a filter from the address hides nothing: the view says only
            // that there is nothing, and offers the way to the address without the filter.
            return (
              <Empty nothing="No milestones." freshness={freshness} sources={['github']}>
                {isFiltered(chosen) && <a href={bareHref(hash)}>Clear the filters</a>}
              </Empty>
            );
          }
          return (
            <>
              <Filters
                filters={MILESTONE_FILTERS}
                rows={milestones}
                chosen={chosen}
                noun="milestone"
              />
              <Matched
                shown={shown.length}
                total={milestones.length}
                noun="milestone"
                filtered={isFiltered(chosen)}
              />
              {shown.length === 0 && (
                <Empty
                  nothing={noMatch(milestones.length, 'milestone')}
                  freshness={freshness}
                  sources={['github']}
                >
                  <ClearLink>Show every milestone</ClearLink>
                </Empty>
              )}
              {byRepo(shown).map(({ repo, milestones: ofRepo }) => (
                <Section key={repo} title={repo} count={ofRepo.length}>
                  <ul className="rows">
                    {ofRepo.map((milestone) => (
                      <MilestoneRow key={milestone.number} milestone={milestone} time={time} />
                    ))}
                  </ul>
                </Section>
              ))}
            </>
          );
        }}
      </Frame>
    </>
  );
}

/**
 * V5: every PR in the snapshot, grouped by what its checks and review say, under the filters the
 * address holds (W12). First the groups in one list, each with its count, so that the first
 * screen says what there is; then each group, a long one folded to its first rows and what is
 * merged or closed always (W11).
 */
export function PullsView({ api }: { api: WorkstreamsApi }) {
  const polled = usePolled(useCallback(() => api.pulls(), [api]));
  const hash = useHash();
  const params = queryOf(hash);
  const chosen = chosenFrom(PULL_FILTERS, params);
  const text = textFrom(params);
  const filtered = isFiltered(chosen, text);
  // Under other filters the groups are other lists: each starts by its own size again.
  const under = JSON.stringify([chosen, text]);
  return (
    <>
      <h1>Pull requests</h1>
      <Frame polled={polled} what="pull requests">
        {({ freshness, pulls }, time) => {
          const shown = filterRows(PULL_FILTERS, pulls, chosen, text, pullText);
          const groups = groupPulls(shown);
          if (pulls.length === 0) {
            // With nothing at all, a filter from the address hides nothing: the view says only
            // that there is nothing, and offers the way to the address without the filter.
            return (
              <Empty
                nothing="No pull requests: none is open, and none was merged or closed in the last 14 days."
                freshness={freshness}
                sources={['github']}
              >
                {filtered && <a href={bareHref(hash)}>Clear the filters</a>}
              </Empty>
            );
          }
          return (
            <>
              {/* Above the filters: with a banner that lists a partial collection's errors, the
                  filters alone would push it off a phone's first screen. */}
              {shown.length > 0 && (
                <ul className="summary" aria-label="Groups">
                  {groups.map(({ group, pulls: ofGroup }) => (
                    <li key={group}>
                      {PULL_GROUP_TITLES[group]} <span className="count">{ofGroup.length}</span>
                    </li>
                  ))}
                </ul>
              )}
              <Filters
                filters={PULL_FILTERS}
                rows={pulls}
                chosen={chosen}
                noun="pull request"
                search="Title or ref holds"
                text={text}
              />
              <Matched
                shown={shown.length}
                total={pulls.length}
                noun="pull request"
                filtered={filtered}
              />
              {shown.length === 0 && (
                <Empty
                  nothing={noMatch(pulls.length, 'pull request')}
                  freshness={freshness}
                  sources={['github']}
                >
                  <ClearLink>Show every pull request</ClearLink>
                </Empty>
              )}
              {groups.map(({ group, pulls: ofGroup }) => (
                <Section
                  key={`${group} ${under}`}
                  title={PULL_GROUP_TITLES[group]}
                  count={ofGroup.length}
                >
                  <FoldedRows
                    id={group}
                    title={PULL_GROUP_TITLES[group]}
                    items={ofGroup}
                    always={group === 'done'}
                  >
                    {(rows, panel) => (
                      <ul id={panel} className="rows">
                        {rows.map((pull) => (
                          <PullRow key={pull.ref} pull={pull} time={time} />
                        ))}
                      </ul>
                    )}
                  </FoldedRows>
                </Section>
              ))}
            </>
          );
        }}
      </Frame>
    </>
  );
}
