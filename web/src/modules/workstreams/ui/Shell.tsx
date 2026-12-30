// The app's frame: its name, the five views' navigation, and the view the URL names. Read-only by
// design (section 1): there is no control here that changes an issue, a PR or a session. The only
// buttons in the app show or hide part of a list (Fold.tsx), and the only other controls are the
// lists' filters (Filters.tsx): both write the address and nothing else.
import { useEffect, useRef } from 'react';

import type { WorkstreamsApi } from '../ports/WorkstreamsApi.ts';
import { MilestonesView, PullsView, SessionsView } from './ListViews.tsx';
import { OverviewView } from './OverviewView.tsx';
import type { Route } from './route.ts';
import {
  MILESTONES_HREF,
  OVERVIEW_HREF,
  PULLS_HREF,
  SYSTEM_HREF,
  parseRoute,
  sessionsHref,
  useHash,
} from './route.ts';
import './styles.css';
import { SystemView } from './SystemView.tsx';
import { WorkstreamView } from './WorkstreamView.tsx';

const APP = 'Mission control';

const NAV: { view: Route['view']; href: string; label: string }[] = [
  { view: 'overview', href: OVERVIEW_HREF, label: 'Overview' },
  { view: 'sessions', href: sessionsHref(), label: 'Sessions' },
  { view: 'milestones', href: MILESTONES_HREF, label: 'Milestones' },
  { view: 'pulls', href: PULLS_HREF, label: 'Pull requests' },
  { view: 'system', href: SYSTEM_HREF, label: 'System' },
];

const TITLES: Record<Route['view'], string> = {
  overview: 'Overview',
  workstream: 'Workstream',
  sessions: 'Sessions and teams',
  milestones: 'Milestones',
  pulls: 'Pull requests',
  system: 'System',
  unknown: 'Nothing here',
};

function View({ api, route }: { api: WorkstreamsApi; route: Route }) {
  switch (route.view) {
    case 'overview':
      return <OverviewView api={api} scope={route.scope} />;
    case 'workstream':
      return <WorkstreamView api={api} id={route.id} />;
    case 'sessions':
      return <SessionsView api={api} state={route.state} account={route.account} />;
    case 'milestones':
      return <MilestonesView api={api} />;
    case 'pulls':
      return <PullsView api={api} />;
    case 'system':
      return <SystemView api={api} />;
    case 'unknown':
      return (
        <>
          <h1>Nothing here</h1>
          <p className="empty">
            No view is at this address. <a href={OVERVIEW_HREF}>Go to the overview</a>
          </p>
        </>
      );
  }
}

export function Shell({ api }: { api: WorkstreamsApi }) {
  const route = parseRoute(useHash());
  // One per view (and per workstream): a new one is a new page, with its own state and title.
  const page = route.view === 'workstream' ? route.id : route.view;
  const main = useRef<HTMLElement>(null);
  const arrived = useRef(false);

  useEffect(() => {
    document.title = `${TITLES[route.view]} | ${APP}`;
    // After a navigation (not on first load), focus moves to the new view, as a page load would.
    if (arrived.current) {
      main.current?.focus();
    }
    arrived.current = true;
  }, [page, route.view]);

  return (
    <div className="app">
      <header className="top">
        <a className="brand" href={OVERVIEW_HREF}>
          {APP}
        </a>
        <nav aria-label="Views">
          <ul>
            {NAV.map(({ view, href, label }) => (
              <li key={view}>
                <a href={href} aria-current={route.view === view ? 'page' : undefined}>
                  {label}
                </a>
              </li>
            ))}
          </ul>
        </nav>
      </header>
      <main ref={main} tabIndex={-1}>
        <View key={page} api={api} route={route} />
      </main>
    </div>
  );
}
