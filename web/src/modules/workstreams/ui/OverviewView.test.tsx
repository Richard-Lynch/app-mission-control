import { act, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, test, vi } from 'vitest';

import { HttpError, NetworkError, ResponseShapeError } from '../../../common/errors.ts';
import type { Overview, SourceFreshness } from '../domain/schemas.ts';
import type { WorkstreamsApi } from '../ports/WorkstreamsApi.ts';
import {
  examples,
  failingWorkstreamsApi,
  fakeWorkstreamsApi,
  nth,
} from '../test/fakeWorkstreamsApi.ts';
import { OverviewView } from './OverviewView.tsx';

const current: SourceFreshness = {
  collected_at: '2026-01-01T12:00:00Z',
  age_s: 60,
  stale: false,
  complete: true,
  errors: [],
};
const healthy = { github: current, sessions: current };
const card = nth(examples.overview.workstreams, 0);

function answering(change: Partial<Overview>): WorkstreamsApi {
  return fakeWorkstreamsApi({
    overview: () => Promise.resolve({ ...examples.overview, ...change }),
  });
}

/** The view, once its first answer is on screen. */
async function loaded(api: WorkstreamsApi = fakeWorkstreamsApi()) {
  render(<OverviewView api={api} />);
  return within(await screen.findByRole('region', { name: 'Data freshness' }));
}

afterEach(() => {
  vi.useRealTimers();
});

describe('loaded with the example', () => {
  test('the freshness banner has a cell per source, each with its state and age', async () => {
    const banner = await loaded();
    const [github, sessions] = banner.getAllByRole('listitem');
    expect(github).toHaveTextContent('GitHub');
    expect(github).toHaveTextContent('Current');
    expect(github).toHaveTextContent('Collected 1 min ago');
    expect(sessions).toHaveTextContent('Sessions');
    expect(sessions).toHaveTextContent('Partial');
    expect(sessions).toHaveTextContent('Collected 30 s ago');
    expect(sessions).not.toHaveTextContent('Current');
    expect(banner.getByRole('list', { name: 'Sessions could not read' })).toHaveTextContent(
      'a2: crew approvals could not be read',
    );
  });

  test('the counts are one line', async () => {
    await loaded();
    expect(
      screen.getByText('1 workstream, 5 open issues, 2 open PRs, 3 live sessions'),
    ).toBeInTheDocument();
  });

  test('attention lists what needs the reader above what is worth a look', async () => {
    await loaded();
    const attention = within(screen.getByRole('region', { name: 'Attention' }));
    expect(attention.getAllByRole('heading', { level: 3 }).map((h) => h.textContent)).toEqual([
      'Needs you 3',
      'Worth a look 4',
    ]);
    const act = within(attention.getByRole('list', { name: 'Needs you' })).getAllByRole('listitem');
    expect(act.map((item) => item.textContent)).toEqual([
      'Gantry paint spec acme/launchpad#9Checks failing',
      'Guidance loop acme/rocket#5Ready to merge in acme/rocket#1',
      'guidance-leadWaiting on you in acme/rocket#1',
    ]);
    const watch = within(attention.getByRole('list', { name: 'Worth a look' }));
    expect(watch.getAllByRole('listitem').map((item) => item.textContent)).toEqual([
      'Fuel line checks acme/launchpad#8Ready to start in acme/rocket#1',
      'Repaint the gantry acme/launchpad#7In no workstream',
      'sessions collectorPartial data',
      'survey-fuel-linesSession failed in acme/rocket#1',
    ]);
  });

  test('act comes first even when the items arrive in another order', async () => {
    await loaded(answering({ attention: [...examples.overview.attention].reverse() }));
    const lists = within(screen.getByRole('region', { name: 'Attention' })).getAllByRole('list');
    expect(lists.map((list) => list.getAttribute('aria-label'))).toEqual([
      'Needs you',
      'Worth a look',
    ]);
    expect(within(nth(lists, 0)).getAllByRole('listitem')).toHaveLength(3);
  });

  test('an attention item links to GitHub, to the sessions view, or to nothing', async () => {
    await loaded();
    const attention = within(screen.getByRole('region', { name: 'Attention' }));
    expect(attention.getByRole('link', { name: 'Gantry paint spec' })).toHaveAttribute(
      'href',
      'https://github.com/acme/launchpad/pull/9',
    );
    expect(attention.getByRole('link', { name: 'Repaint the gantry' })).toHaveAttribute(
      'href',
      'https://github.com/acme/launchpad/issues/7',
    );
    expect(attention.getByRole('link', { name: 'guidance-lead' })).toHaveAttribute(
      'href',
      '#/sessions',
    );
    expect(attention.queryByRole('link', { name: /sessions collector/ })).toBeNull();
    expect(attention.getAllByRole('link', { name: 'acme/rocket#1' })[0]).toHaveAttribute(
      'href',
      '#/workstreams/acme/rocket/1',
    );
  });

  test('a workstream is a card: its page, its GitHub issue, progress, and chips', async () => {
    await loaded();
    const section = within(screen.getByRole('region', { name: 'Workstreams' }));
    const cards = section.getAllByRole('listitem').filter((item) => item.matches('.card'));
    expect(cards).toHaveLength(1);
    const first = within(nth(cards, 0));
    expect(first.getByRole('link', { name: 'Epic: first flight' })).toHaveAttribute(
      'href',
      '#/workstreams/acme/rocket/1',
    );
    expect(first.getByRole('link', { name: 'acme/rocket#1' })).toHaveAttribute(
      'href',
      'https://github.com/acme/rocket/issues/1',
    );
    const progress = first.getByRole('progressbar', { name: '1 of 4 issues done' });
    expect(progress).toHaveAttribute('value', '1');
    expect(progress).toHaveAttribute('max', '4');
    for (const chip of [
      '2 need you',
      '2 to look at',
      '1 open PR',
      'Sessions: 1 busy, 1 idle, 1 ended',
      '1 ready',
      '1 blocked',
    ]) {
      expect(first.getByText(chip)).toBeInTheDocument();
    }
    expect(nth(cards, 0)).toHaveTextContent('Last activity 3 min ago');
  });

  test('a card with failing PRs says so, and one with nothing to flag flags nothing', async () => {
    const quiet = {
      ...card,
      failing_pulls: 1,
      blocked: 0,
      progress: { total: 0, completed: 0 },
      attention: { act: 0, watch: 0 },
    };
    await loaded(answering({ workstreams: [quiet] }));
    const section = within(screen.getByRole('region', { name: 'Workstreams' }));
    expect(section.getByText('1 open PR, 1 failing')).toBeInTheDocument();
    expect(section.getByText('0 blocked')).toBeInTheDocument();
    expect(section.queryByText(/need you/)).toBeNull();
    expect(section.queryByText(/to look at/)).toBeNull();
    // No issues yet: the bar is empty, and still a valid one.
    expect(section.getByRole('progressbar', { name: '0 of 0 issues done' })).toHaveAttribute(
      'max',
      '1',
    );
  });

  test('what is in no workstream is counted per repo, and once for sessions with no repo', async () => {
    const none = { repo: null, open_issues: 0, open_pulls: 0, live_sessions: 2 };
    await loaded(answering({ unattached: [...examples.overview.unattached, none] }));
    const table = within(
      within(screen.getByRole('region', { name: 'In no workstream' })).getByRole('table'),
    );
    const rows = table.getAllByRole('row').map((row) => row.textContent);
    expect(rows).toEqual([
      'RepoOpen issuesOpen PRsLive sessions',
      'acme/launchpad111',
      'No repo002',
    ]);
    expect(table.getByRole('rowheader', { name: 'No repo' })).toBeInTheDocument();
  });

  test('there is nothing to press: the overview is read-only', async () => {
    await loaded();
    expect(screen.queryAllByRole('button')).toEqual([]);
    expect(document.querySelector('form, input, textarea')).toBeNull();
  });
});

describe('states', () => {
  test('loading is said, and is not data', () => {
    render(<OverviewView api={fakeWorkstreamsApi({ overview: () => new Promise(() => null) })} />);
    expect(screen.getByRole('status')).toHaveTextContent('Loading the overview…');
    expect(screen.queryByRole('region', { name: 'Data freshness' })).toBeNull();
    expect(screen.queryByRole('alert')).toBeNull();
  });

  test('empty and current: nothing needs you, and there are no workstreams', async () => {
    await loaded(answering({ freshness: healthy, attention: [], workstreams: [], unattached: [] }));
    expect(screen.getByText('Nothing needs you right now.')).toBeInTheDocument();
    expect(screen.getByText('No workstreams: no open issue has sub-issues.')).toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'In no workstream' })).toBeNull();
    expect(screen.queryByRole('table')).toBeNull();
  });

  test('empty but partial: the empty lists do not claim to be the truth', async () => {
    await loaded(answering({ attention: [], workstreams: [] }));
    expect(
      screen.getByText(
        'Nothing needs you right now. But Sessions data is partial, so this may not be all.',
      ),
    ).toBeInTheDocument();
    // Workstreams come from GitHub alone, which is current here.
    expect(screen.getByText('No workstreams: no open issue has sub-issues.')).toBeInTheDocument();
  });

  test('stale: the source says Stale and is never shown as current', async () => {
    const stale = { ...current, age_s: 3 * 3600, stale: true };
    const banner = await loaded(
      answering({ freshness: { github: stale, sessions: current }, workstreams: [] }),
    );
    const [github, sessions] = banner.getAllByRole('listitem');
    expect(github).toHaveClass('source--stale');
    expect(github).toHaveTextContent('Stale');
    expect(github).toHaveTextContent('Collected 3 h ago');
    expect(github).not.toHaveTextContent('Current');
    expect(github).not.toHaveTextContent('partial');
    expect(sessions).toHaveClass('source--current');
    expect(
      screen.getByText(
        'No workstreams: no open issue has sub-issues. But GitHub data is stale, so this may not be all.',
      ),
    ).toBeInTheDocument();
  });

  test('stale and partial at once says both', async () => {
    const both = { ...current, stale: true, complete: false };
    const banner = await loaded(answering({ freshness: { github: both, sessions: current } }));
    expect(nth(banner.getAllByRole('listitem'), 0)).toHaveTextContent(
      'Stale' + 'Collected 1 min ago, and partial',
    );
  });

  test('partial has its own look, different from current, stale and never', async () => {
    const stale = { ...current, stale: true };
    const looks = new Set<string>();
    for (const github of [current, { ...current, complete: false }, stale, null]) {
      const view = render(
        <OverviewView api={answering({ freshness: { github, sessions: null } })} />,
      );
      const banner = within(await view.findByRole('region', { name: 'Data freshness' }));
      looks.add(nth(banner.getAllByRole('listitem'), 0).className);
      view.unmount();
    }
    expect([...looks]).toEqual([
      'source source--current',
      'source source--partial',
      'source source--stale',
      'source source--never',
    ]);
  });

  test('never reported: said in the banner, and the app says to run the collector', async () => {
    const banner = await loaded(
      answering({
        freshness: { github: null, sessions: null },
        attention: [],
        workstreams: [],
        unattached: [],
      }),
    );
    for (const cell of banner.getAllByRole('listitem')) {
      expect(cell).toHaveClass('source--never');
      expect(cell).toHaveTextContent('Never reported');
      expect(cell).toHaveTextContent('No snapshot yet. Run the collector.');
      expect(cell).not.toHaveTextContent('Current');
    }
    expect(
      screen.getByText(
        'Nothing needs you right now. But GitHub has never reported and Sessions has never reported, so this may not be all.',
      ),
    ).toBeInTheDocument();
  });

  test.each<[Error, string]>([
    [
      new HttpError('/api/workstreams/overview', 503),
      'The app cannot read a stored snapshot (HTTP 503), so it shows nothing rather than something wrong. Run the collector again.',
    ],
    [new HttpError('/api/workstreams/overview', 404), 'Nothing is at this address (HTTP 404).'],
    [new HttpError('/api/workstreams/overview', 500), 'The server refused the request (HTTP 500).'],
    [new NetworkError('/api/workstreams/overview', null), 'The server could not be reached.'],
    [
      new ResponseShapeError('/api/workstreams/overview', 'x'),
      'The server answered with something unexpected.',
    ],
  ])('a failed request (%s) is an alert in words, with no data', async (error, words) => {
    render(<OverviewView api={failingWorkstreamsApi(error)} />);
    const alert = await screen.findByRole('alert');
    expect(alert).toHaveTextContent('Could not load the overview');
    expect(alert).toHaveTextContent(words);
    expect(alert).toHaveTextContent('Trying again every 30 s while this tab is open.');
    expect(screen.queryByRole('region', { name: 'Data freshness' })).toBeNull();
    expect(screen.queryByRole('status')).toBeNull();
  });
});

describe('over time', () => {
  async function pass(ms: number) {
    await act(async () => {
      await vi.advanceTimersByTimeAsync(ms);
    });
  }

  test("the data's age counts up between polls", async () => {
    vi.useFakeTimers();
    render(<OverviewView api={fakeWorkstreamsApi()} />);
    await pass(0);
    const banner = within(screen.getByRole('region', { name: 'Data freshness' }));
    expect(screen.getByText('Checked 0 s ago, every 30 seconds')).toBeInTheDocument();

    await pass(20_000);
    expect(screen.getByText('Checked 20 s ago, every 30 seconds')).toBeInTheDocument();
    const [github, sessions] = banner.getAllByRole('listitem');
    expect(github).toHaveTextContent('Collected 1 min ago');
    expect(sessions).toHaveTextContent('Collected 50 s ago');
    expect(screen.getByText(/Last activity/)).toHaveTextContent('Last activity 3 min ago');
  });

  test('it polls every 30 seconds and shows the new answer', async () => {
    vi.useFakeTimers();
    const overview = vi
      .fn<WorkstreamsApi['overview']>()
      .mockResolvedValueOnce(examples.overview)
      .mockResolvedValue({ ...examples.overview, workstreams: [] });
    render(<OverviewView api={fakeWorkstreamsApi({ overview })} />);
    await pass(0);
    expect(screen.getByRole('link', { name: 'Epic: first flight' })).toBeInTheDocument();

    await pass(30_000);
    expect(overview).toHaveBeenCalledTimes(2);
    expect(screen.queryByRole('link', { name: 'Epic: first flight' })).toBeNull();
    expect(screen.getByText('Checked 0 s ago, every 30 seconds')).toBeInTheDocument();
  });

  test('when a refresh fails, the old data stays but is plainly not refreshing', async () => {
    vi.useFakeTimers();
    const overview = vi
      .fn<WorkstreamsApi['overview']>()
      .mockResolvedValueOnce(examples.overview)
      .mockRejectedValue(new NetworkError('/api/workstreams/overview', null));
    render(<OverviewView api={fakeWorkstreamsApi({ overview })} />);
    await pass(0);
    expect(screen.queryByRole('alert')).toBeNull();

    await pass(90_000);
    const alert = screen.getByRole('alert');
    expect(alert).toHaveTextContent('Not refreshing. The server could not be reached.');
    expect(alert).toHaveTextContent('Below is what was loaded 1 min ago.');
    // The last answer is still there, with its age still counting.
    expect(screen.getByRole('link', { name: 'Epic: first flight' })).toBeInTheDocument();
    const banner = within(screen.getByRole('region', { name: 'Data freshness' }));
    expect(nth(banner.getAllByRole('listitem'), 0)).toHaveTextContent('Collected 2 min ago');
  });
});
