// V1, the overview: is this current (the banner, in Frame), what needs me (attention), what is in
// flight (a card per workstream), and what is in no workstream at all.
import { useCallback } from 'react';

import type { Scope } from '../domain/rules.ts';
import { EVERYTHING, plural } from '../domain/rules.ts';
import type { Card, Overview } from '../domain/schemas.ts';
import type { WorkstreamsApi } from '../ports/WorkstreamsApi.ts';
import { Attention } from './Attention.tsx';
import { Empty, Frame } from './Frame.tsx';
import { Out, Section } from './parts.tsx';
import { workstreamHref } from './route.ts';
import { CardFacts } from './rows.tsx';
import { usePolled } from './usePolled.ts';

function WorkstreamCard({ card, time }: { card: Card; time: number }) {
  return (
    <li className={`card row row--${card.attention.act > 0 ? 'act' : 'quiet'}`}>
      <h3>
        <a href={workstreamHref(card.id)}>{card.title}</a>
      </h3>
      <p className="row-meta">
        <Out href={card.url}>{card.id}</Out>
      </p>
      <CardFacts card={card} time={time} />
    </li>
  );
}

/** A repo's name with a break offered after its slash: a narrow cell breaks it there first. */
function RepoName({ repo }: { repo: string }) {
  const slash = repo.indexOf('/') + 1;
  return (
    <>
      {repo.slice(0, slash)}
      <wbr />
      {repo.slice(slash)}
    </>
  );
}

function Unattached({ rows }: { rows: Overview['unattached'] }) {
  return (
    <Section title="In no workstream">
      <table>
        <thead>
          <tr>
            <th scope="col">Repo</th>
            <th scope="col">Open issues</th>
            <th scope="col">Open PRs</th>
            <th scope="col">Live sessions</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.repo ?? ''}>
              <th scope="row">{row.repo === null ? 'No repo' : <RepoName repo={row.repo} />}</th>
              <td>{row.open_issues}</td>
              <td>{row.open_pulls}</td>
              <td>{row.live_sessions}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </Section>
  );
}

/** V1. The attention list's scope lives in the URL, so a scoped overview can be reloaded or bookmarked. */
export function OverviewView({
  api,
  scope = EVERYTHING,
}: {
  api: WorkstreamsApi;
  /** The owners and repos the attention list is scoped to. It scopes nothing else on the page. */
  scope?: Scope;
}) {
  const polled = usePolled(useCallback(() => api.overview(), [api]));
  return (
    <>
      <h1>Overview</h1>
      <Frame polled={polled} what="the overview">
        {({ freshness, counts, attention, workstreams, unattached }, time) => (
          <>
            <p className="tally">
              {plural(counts.workstreams, 'workstream')}, {plural(counts.open_issues, 'open issue')}
              , {plural(counts.open_pulls, 'open PR')},{' '}
              {plural(counts.live_sessions, 'live session')}
            </p>
            <div className="split">
              <Attention items={attention} freshness={freshness} scope={scope} />
              <div>
                <Section title="Workstreams" count={workstreams.length}>
                  {workstreams.length === 0 ? (
                    <Empty
                      nothing="No workstreams: no open issue has sub-issues."
                      freshness={freshness}
                      sources={['github']}
                    />
                  ) : (
                    <ul className="cards">
                      {workstreams.map((card) => (
                        <WorkstreamCard key={card.id} card={card} time={time} />
                      ))}
                    </ul>
                  )}
                </Section>
                {unattached.length > 0 && <Unattached rows={unattached} />}
              </div>
            </div>
          </>
        )}
      </Frame>
    </>
  );
}
