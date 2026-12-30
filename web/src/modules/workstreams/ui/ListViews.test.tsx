import { cleanup, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, describe, expect, test } from 'vitest';

import { NetworkError } from '../../../common/errors.ts';
import type { SessionFilter } from '../domain/rules.ts';
import type {
  Freshness,
  Milestone,
  Pull,
  SessionNode,
  SourceFreshness,
} from '../domain/schemas.ts';
import {
  exampleItem,
  examples,
  failingWorkstreamsApi,
  fakeWorkstreamsApi,
} from '../test/fakeWorkstreamsApi.ts';
import { MilestonesView, PullsView, SessionsView } from './ListViews.tsx';

const current: SourceFreshness = {
  collected_at: '2026-01-01T12:00:00Z',
  age_s: 60,
  stale: false,
  stale_after_s: 900,
  complete: true,
  errors: [],
};
const healthy = { github: current, sessions: current, system: null };
const down = new NetworkError('/api/workstreams', null);

async function banner() {
  await screen.findByRole('region', { name: 'Data freshness' });
}

function region(name: string) {
  return within(screen.getByRole('region', { name }));
}

afterEach(() => {
  window.location.hash = '';
});

describe('sessions and teams', () => {
  async function sessions(
    state: SessionFilter = 'all',
    account: string | null = null,
    teams: SessionNode[] = examples.sessions.teams,
    freshness = examples.sessions.freshness,
  ) {
    const api = fakeWorkstreamsApi({
      sessions: () => Promise.resolve({ ...examples.sessions, freshness, teams }),
    });
    render(<SessionsView api={api} state={state} account={account} />);
    await banner();
    // Null when the filters leave no session to list.
    const tree = screen.queryByRole('list', { name: 'Sessions by team' });
    return within(tree ?? document.body);
  }

  function names() {
    return [...document.querySelectorAll('.tree .row-main strong')].map((name) => name.textContent);
  }

  test('the lineage tree: a team is a session and the sessions it started', async () => {
    const tree = await sessions();
    expect(names()).toEqual([
      'survey-fuel-lines',
      'guidance-lead',
      'guidance-tests',
      'Unnamed 33333333',
    ]);
    const team = within(tree.getByRole('list', { name: 'Started by guidance-lead' }));
    expect(team.getAllByRole('listitem').filter((item) => item.querySelector('.row'))).toHaveLength(
      1,
    );
    expect(team.getByText('guidance-tests')).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent('Showing 4 of 4 sessions');
  });

  test('each session has its state, its age since last activity, and where it is', async () => {
    await sessions();
    const row = (name: string) => screen.getByText(name).closest('.row');
    const lead = row('guidance-lead');
    expect(lead).toHaveTextContent('Busy');
    expect(lead).toHaveTextContent('Last active 3 min ago, account a1, background');
    expect(lead).toHaveTextContent(
      'acme/rocket on feat/guidance-loop, in acme/rocket#1 by the pull request on its branch',
    );
    expect(lead).toHaveTextContent('1 approval pending');
    expect(lead).toHaveClass('row--act');
    expect(screen.getAllByRole('link', { name: 'acme/rocket#1' })[0]).toHaveAttribute(
      'href',
      '#/workstreams/acme/rocket/1',
    );

    const tests = row('guidance-tests');
    expect(tests).toHaveTextContent('Idle');
    expect(tests).toHaveTextContent('Last active 31 min ago');
    expect(tests).toHaveTextContent('Directory scratch, in acme/rocket#1 through its parent');
    expect(tests).not.toHaveTextContent('pending');

    const survey = row('survey-fuel-lines');
    expect(survey).toHaveTextContent('Failed');
    expect(survey).toHaveTextContent('Ended 5 h ago, account a2');
    expect(survey).toHaveTextContent('in acme/rocket#1 by an attach rule');
    // Approvals that could not be read are unknown, never zero.
    expect(survey).toHaveTextContent('Approvals unknown');

    const unnamed = row('Unnamed 33333333');
    // Weak evidence: it is in a repo, and no workstream is guessed for it.
    expect(unnamed).toHaveTextContent('acme/launchpad on main: in this repo, workstream unknown');
    expect(unnamed).toHaveTextContent('Remote control down');
  });

  test('each kind of evidence that attaches a session is said in its row', async () => {
    const lead = exampleItem(examples.sessions.teams, '11111111-1111-4111-8111-111111111111');
    const by = (attach_reason: SessionNode['attach_reason'], name: string): SessionNode => ({
      ...lead,
      session_id: name,
      name,
      attach_reason,
      children: [],
    });
    await sessions('all', null, [
      by('explicit', 'ruled'),
      by('branch', 'on-a-pull'),
      by('branch-ref', 'numbered-branch'),
      by('name-ref', 'numbered-name'),
      by('lineage', 'child'),
    ]);
    const said = (name: string) => screen.getByText(name).closest('.row');
    expect(said('ruled')).toHaveTextContent('in acme/rocket#1 by an attach rule');
    expect(said('on-a-pull')).toHaveTextContent(
      'in acme/rocket#1 by the pull request on its branch',
    );
    expect(said('numbered-branch')).toHaveTextContent(
      'in acme/rocket#1 by the number in its branch',
    );
    expect(said('numbered-name')).toHaveTextContent('in acme/rocket#1 by the number in its name');
    expect(said('child')).toHaveTextContent('in acme/rocket#1 through its parent');
  });

  test('sessions known only to be in a repo are a group of their own, per repo', async () => {
    const unnamed = exampleItem(examples.sessions.teams, '33333333-3333-4333-8333-333333333333');
    const loose = (session_id: string, repo: string | null): SessionNode => ({
      ...unnamed,
      session_id,
      repo,
      repo_dir: 'scratch',
      branch: repo === null ? null : 'main',
    });
    await sessions('all', null, [
      ...examples.sessions.teams,
      loose('a', 'acme/rocket'),
      loose('b', 'acme/launchpad'),
      loose('c', null),
      loose('d', null),
    ]);
    const placed = region('Where sessions work');
    expect(placed.getByText('3 of 8 sessions attached to a workstream by evidence.')).toBeVisible();
    expect(placed.getByText('In a repo, workstream unknown: 3 sessions.')).toBeVisible();
    const repos = within(placed.getByRole('list', { name: 'In a repo, workstream unknown' }));
    expect(repos.getAllByRole('listitem').map((row) => row.textContent)).toEqual([
      'acme/launchpad: 2',
      'acme/rocket: 1',
    ]);
    expect(placed.getByText('In no repo and no workstream: 2 sessions.')).toBeVisible();
    // A session in no repo says so in its row, and is attached to nothing.
    const nowhere = [...document.querySelectorAll('.tree .row')].at(-1);
    expect(nowhere).toHaveTextContent('Directory scratch, in no repo and no workstream');
  });

  test('the group counts the sessions the filters show, and is absent with none', async () => {
    await sessions('busy');
    const placed = region('Where sessions work');
    expect(placed.getByText('1 of 1 session attached to a workstream by evidence.')).toBeVisible();
    expect(placed.queryByRole('list')).toBeNull();
    cleanup();
    await sessions('all', null, []);
    expect(screen.queryByRole('region', { name: 'Where sessions work' })).toBeNull();
  });

  test('a session waiting on the reader says so', async () => {
    const unnamed = exampleItem(examples.sessions.teams, '33333333-3333-4333-8333-333333333333');
    const waiting = { ...unnamed, waiting: true, pending_approvals: 2 };
    await sessions('all', null, [waiting]);
    const row = screen.getByText('Unnamed 33333333').closest('.row');
    expect(row).toHaveTextContent('Waiting on you');
    expect(row).toHaveTextContent('2 approvals pending');
    expect(row).toHaveClass('row--act');
  });

  test.each<[SessionFilter, string | null, (string | null)[], string]>([
    ['live', null, ['guidance-lead', 'guidance-tests', 'Unnamed 33333333'], 'Showing 3 of 4'],
    ['busy', null, ['guidance-lead'], 'Showing 1 of 4'],
    ['ended', null, ['survey-fuel-lines'], 'Showing 1 of 4'],
    ['failed', null, ['survey-fuel-lines'], 'Showing 1 of 4'],
    ['all', 'a2', ['survey-fuel-lines', 'Unnamed 33333333'], 'Showing 2 of 4'],
    ['idle', 'a2', ['Unnamed 33333333'], 'Showing 1 of 4'],
  ])('filtered by state %s and account %s', async (state, account, shown, count) => {
    await sessions(state, account);
    expect(names()).toEqual(shown);
    expect(screen.getByRole('status')).toHaveTextContent(count);
    // "Any state" is the filter off, as for every filter: an empty value.
    expect(screen.getByRole('combobox', { name: 'State' })).toHaveValue(
      state === 'all' ? '' : state,
    );
    expect(screen.getByRole('combobox', { name: 'Account' })).toHaveValue(account ?? '');
  });

  test('a matching child keeps its parent, marked as outside the filters', async () => {
    await sessions('idle', 'a1');
    expect(names()).toEqual(['guidance-lead', 'guidance-tests']);
    const lead = screen.getByText('guidance-lead').closest('.row');
    expect(lead).toHaveTextContent('Outside the filters');
    expect(screen.getByText('guidance-tests').closest('.row')).not.toHaveTextContent('Outside');
    expect(screen.getByRole('status')).toHaveTextContent('Showing 1 of 4 sessions');
  });

  test('the filters offer every state and every account seen, and write the URL', async () => {
    const user = userEvent.setup();
    await sessions('live', 'a1');
    const state = screen.getByRole('combobox', { name: 'State' });
    const account = screen.getByRole('combobox', { name: 'Account' });
    expect(within(state).getAllByRole('option')).toHaveLength(6);
    expect(
      within(account)
        .getAllByRole('option')
        .map((option) => option.textContent),
    ).toEqual(['Any account', 'a1', 'a2']);

    await user.selectOptions(state, 'Failed or dead');
    expect(window.location.hash).toBe('#/sessions?state=failed&account=a1');
    await user.selectOptions(account, 'a2');
    expect(window.location.hash).toBe('#/sessions?state=live&account=a2');
    await user.selectOptions(account, 'Any account');
    expect(window.location.hash).toBe('#/sessions?state=live');
  });

  test('an account in the URL that no session has is shown as the filter in force', async () => {
    const api = fakeWorkstreamsApi();
    render(<SessionsView api={api} state="all" account="ghost" />);
    await banner();
    const account = screen.getByRole('combobox', { name: 'Account' });
    expect(account).toHaveValue('ghost');
    expect(account).toHaveDisplayValue('ghost (no session has it)');
    expect(
      within(account)
        .getAllByRole('option')
        .map((option) => option.textContent),
    ).toEqual(['Any account', 'a1', 'a2', 'ghost (no session has it)']);
    expect(screen.getByText(/No session matches these filters/)).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent('Showing 0 of 4 sessions');
  });

  test('no match is not the same as no sessions', async () => {
    const api = fakeWorkstreamsApi();
    const view = render(<SessionsView api={api} state="busy" account="a2" />);
    await banner();
    expect(screen.getByText(/No session matches these filters/)).toBeInTheDocument();
    expect(screen.getByRole('link', { name: 'Show every session' })).toHaveAttribute(
      'href',
      '#/sessions',
    );
    view.unmount();

    const none = fakeWorkstreamsApi({
      sessions: () => Promise.resolve({ freshness: healthy, teams: [], state_unknown: 0 }),
    });
    render(<SessionsView api={none} state="busy" account={null} />);
    await banner();
    expect(
      screen.getByText('No sessions: none is live, and none ended in the last 7 days.'),
    ).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent('Showing 0 of 0 sessions');
    expect(document.querySelector('.set-aside')).toBeNull();
  });

  async function setAside(stateUnknown: number | null, freshness: Freshness = healthy) {
    const api = fakeWorkstreamsApi({
      sessions: () =>
        Promise.resolve({ ...examples.sessions, freshness, state_unknown: stateUnknown }),
    });
    const view = render(<SessionsView api={api} state="all" account={null} />);
    await banner();
    return view;
  }

  test('sessions in a state the tool does not know are a count under the tally, not rows (D16)', async () => {
    await sessions();
    expect(examples.sessions.state_unknown).toBe(2);
    const line = screen.getByText(/^Not shown:/);
    expect(line).toHaveTextContent(
      'Not shown: 2 sessions that the sessions tool lists in a state it does not know. Each may be live.',
    );
    // Counted beside the list, in neither the tally nor the rows.
    expect(screen.getByRole('status')).toHaveTextContent('Showing 4 of 4 sessions');
    expect(names()).toHaveLength(4);
  });

  test('the count stays whatever the filters are, and one session is "it"', async () => {
    const api = fakeWorkstreamsApi({
      sessions: () => Promise.resolve({ ...examples.sessions, state_unknown: 1 }),
    });
    render(<SessionsView api={api} state="failed" account="a2" />);
    await banner();
    expect(screen.getByRole('status')).toHaveTextContent('Showing 1 of 4 sessions');
    expect(screen.getByText(/^Not shown:/)).toHaveTextContent(
      'Not shown: 1 session that the sessions tool lists in a state it does not know. It may be live.',
    );
  });

  test('no such session: nothing is said', async () => {
    await setAside(0);
    expect(document.querySelector('.set-aside')).toBeNull();
  });

  test('a count that is not known is said, not shown as none', async () => {
    const view = await setAside(null);
    expect(document.querySelector('.set-aside')).toHaveTextContent(
      'Not known: how many sessions the sessions tool lists in a state it does not know. The next sessions snapshot counts them.',
    );
    view.unmount();
    // With no sessions snapshot at all, the banner already says so.
    await setAside(null, { github: current, sessions: null, system: null });
    expect(document.querySelector('.set-aside')).toBeNull();
  });

  test('with a count that is not known and no sessions, the empty list does not say none is live', async () => {
    // A snapshot stored before the count existed: the line above says the count is not known.
    const api = fakeWorkstreamsApi({
      sessions: () => Promise.resolve({ freshness: healthy, teams: [], state_unknown: null }),
    });
    render(<SessionsView api={api} state="all" account={null} />);
    await banner();
    expect(document.querySelector('.set-aside')).toHaveTextContent(/^Not known:/);
    expect(
      screen.getByText(
        'No sessions to show: none is known to be live, and none ended in the last 7 days.',
      ),
    ).toBeInTheDocument();
    expect(screen.queryByText(/none is live/)).toBeNull();
  });

  test('with only such sessions, the empty list does not say none is live', async () => {
    const api = fakeWorkstreamsApi({
      sessions: () => Promise.resolve({ freshness: healthy, teams: [], state_unknown: 3 }),
    });
    render(<SessionsView api={api} state="all" account={null} />);
    await banner();
    expect(screen.getByText(/^Not shown: 3 sessions/)).toBeInTheDocument();
    expect(
      screen.getByText(
        'No sessions to show: none is known to be live, and none ended in the last 7 days.',
      ),
    ).toBeInTheDocument();
  });

  test('no match says only that when the sessions are current', async () => {
    await sessions('busy', 'a2', examples.sessions.teams, healthy);
    const said = screen.getByText('No session matches these filters.');
    expect(said).toHaveTextContent(/^No session matches these filters\. Show every session$/);
  });

  test('no match over sessions that are not current carries the doubt every empty sentence does', async () => {
    const stale = { ...current, stale: true };
    await sessions('busy', 'a2', examples.sessions.teams, {
      github: current,
      sessions: stale,
      system: null,
    });
    const said = screen.getByText(
      'No session matches these filters. But Sessions data is stale, so this may not be all.',
    );
    // The way out of the filters still follows the sentence.
    expect(within(said).getByRole('link', { name: 'Show every session' })).toHaveAttribute(
      'href',
      '#/sessions',
    );
    // GitHub says nothing of sessions: its state does not change the sentence.
    cleanup();
    await sessions('busy', 'a2', examples.sessions.teams, {
      github: stale,
      sessions: current,
      system: null,
    });
    expect(screen.getByText('No session matches these filters.')).toBeInTheDocument();
  });

  test('no sessions from a source that never reported is not called empty', async () => {
    const api = fakeWorkstreamsApi({
      sessions: () =>
        Promise.resolve({
          freshness: { github: current, sessions: null, system: null },
          teams: [],
          state_unknown: null,
        }),
    });
    render(<SessionsView api={api} state="all" account={null} />);
    await banner();
    expect(
      screen.getByText(
        'No sessions to show: none is known to be live, and none ended in the last 7 days. But Sessions has never reported, so this may not be all.',
      ),
    ).toBeInTheDocument();
  });

  test('loading, then a failure in words', async () => {
    render(<SessionsView api={failingWorkstreamsApi(down)} state="all" account={null} />);
    expect(screen.getByRole('status')).toHaveTextContent('Loading sessions…');
    expect(await screen.findByRole('alert')).toHaveTextContent('Could not load sessions');
    expect(screen.queryByRole('combobox')).toBeNull();
  });
});

describe('milestones', () => {
  async function milestones(
    list: Milestone[] = examples.milestones.milestones,
    freshness: Freshness = healthy,
  ) {
    const api = fakeWorkstreamsApi({
      milestones: () => Promise.resolve({ freshness, milestones: list }),
    });
    render(<MilestonesView api={api} />);
    await banner();
  }

  test('per repo, each with its progress, due date and GitHub link', async () => {
    await milestones();
    expect(
      screen.getAllByRole('heading', { level: 2 }).map((heading) => heading.textContent),
    ).toEqual(['acme/launchpad 1', 'acme/rocket 1']);

    const pad = region('acme/launchpad');
    expect(pad.getByRole('link', { name: 'Pad refit' })).toHaveAttribute(
      'href',
      'https://github.com/acme/launchpad/milestone/1',
    );
    expect(pad.getByRole('progressbar', { name: '0 of 1 issue done' })).toHaveAttribute(
      'value',
      '0',
    );
    expect(pad.getByText('No due date')).toBeInTheDocument();
    expect(pad.getByText('In no workstream')).toBeInTheDocument();

    const rocket = region('acme/rocket');
    expect(rocket.getByRole('link', { name: 'First flight' })).toHaveAttribute(
      'href',
      'https://github.com/acme/rocket/milestone/1',
    );
    expect(rocket.getByRole('progressbar', { name: '1 of 3 issues done' })).toHaveAttribute(
      'max',
      '3',
    );
    expect(rocket.getByText('Due 2026-02-01')).toBeInTheDocument();
    expect(rocket.getByText('Open')).toBeInTheDocument();
    expect(rocket.getByRole('link', { name: 'acme/rocket#1' })).toHaveAttribute(
      'href',
      '#/workstreams/acme/rocket/1',
    );
  });

  test('an open milestone past its due date is overdue; a closed one is not', async () => {
    const first = exampleItem(examples.milestones.milestones, 'acme/rocket/milestone/1');
    const late = {
      ...first,
      due_on: '2025-12-01T00:00:00Z',
      workstreams: ['acme/rocket#1', 'acme/rocket#9'],
    };
    const closed = { ...late, number: 2, title: 'Static fire', state: 'closed' as const };
    await milestones([late, closed]);
    const rows = region('acme/rocket')
      .getAllByRole('listitem')
      .filter((row) => row.matches('.row'));
    expect(rows[0]).toHaveTextContent('Overdue since 2025-12-01');
    expect(rows[0]).toHaveClass('row--act');
    expect(rows[0]).toHaveTextContent('In acme/rocket#1, acme/rocket#9');
    expect(rows[1]).toHaveTextContent('Closed');
    expect(rows[1]).toHaveTextContent('Due 2025-12-01');
    expect(rows[1]).not.toHaveTextContent('Overdue');
  });

  test('none: said, with the doubt when GitHub is not current', async () => {
    await milestones([]);
    expect(screen.getByText('No milestones.')).toBeInTheDocument();
  });

  test('none from a stale source', async () => {
    await milestones([], { github: { ...current, stale: true }, sessions: current, system: null });
    expect(
      screen.getByText('No milestones. But GitHub data is stale, so this may not be all.'),
    ).toBeInTheDocument();
  });

  test('loading, then a failure in words', async () => {
    render(<MilestonesView api={failingWorkstreamsApi(down)} />);
    expect(screen.getByRole('status')).toHaveTextContent('Loading milestones…');
    expect(await screen.findByRole('alert')).toHaveTextContent('Could not load milestones');
  });
});

describe('pull requests', () => {
  async function pulls(list: Pull[] = examples.pulls.pulls, freshness: Freshness = healthy) {
    const api = fakeWorkstreamsApi({ pulls: () => Promise.resolve({ freshness, pulls: list }) });
    render(<PullsView api={api} />);
    await banner();
  }

  const failing = exampleItem(examples.pulls.pulls, 'acme/launchpad#9');
  const ready = exampleItem(examples.pulls.pulls, 'acme/rocket#5');

  test('grouped by what the checks and the review say, worst first', async () => {
    await pulls();
    expect(
      screen.getAllByRole('heading', { level: 2 }).map((heading) => heading.textContent),
    ).toEqual(['Checks failing 1', 'Ready to merge 1', 'Merged or closed in the last 14 days 2']);

    const red = region('Checks failing');
    expect(red.getByRole('link', { name: 'Gantry paint spec' })).toHaveAttribute(
      'href',
      'https://github.com/acme/launchpad/pull/9',
    );
    expect(red.getByText('Checks failing: lint')).toBeInTheDocument();
    expect(red.getByText('Review required')).toBeInTheDocument();
    expect(red.getByText('Merge blocked')).toBeInTheDocument();
    const row = red.getByRole('link', { name: 'Gantry paint spec' }).closest('.row');
    expect(row).toHaveClass('row--act');
    expect(row).toHaveTextContent('docs/paint-spec into main, by grace-example, updated 20 h ago');
    expect(row).toHaveTextContent('Closes acme/launchpad#7, in no workstream');

    const green = region('Ready to merge');
    expect(green.getByText('Checks passing')).toBeInTheDocument();
    expect(green.getByText('Approved')).toBeInTheDocument();
    expect(green.getByText('Can merge now')).toBeInTheDocument();
    expect(green.getByRole('link', { name: 'acme/rocket#1' })).toHaveAttribute(
      'href',
      '#/workstreams/acme/rocket/1',
    );
    expect(green.getByRole('link', { name: '1 session on its branch' })).toHaveAttribute(
      'href',
      '#/sessions',
    );

    const done = region('Merged or closed in the last 14 days');
    expect(done.getByRole('link', { name: 'Guidance design notes' })).toHaveAttribute(
      'href',
      'https://github.com/acme/rocket/pull/6',
    );
    expect(done.getAllByText('Merged')).toHaveLength(2);
    expect(done.queryByText('Checks passing')).toBeNull();
    // G5: the fork's PR is from its own `main`, so the session on this repo's `main` is not on it.
    const fork = done.getByRole('link', { name: 'Pad-side notes for the guidance design' });
    expect(fork).toHaveAttribute('href', 'https://github.com/acme/launchpad/pull/10');
    expect(fork.closest('.row')).not.toHaveTextContent('on its branch');
  });

  test('the other groups, each with its words', async () => {
    const base = { ...ready, review_decision: null, merge_state: 'unknown' as const };
    await pulls([
      { ...base, ref: 'acme/rocket#10', review_decision: 'changes_requested' },
      { ...base, ref: 'acme/rocket#11', review_decision: 'review_required', merge_state: 'behind' },
      { ...base, ref: 'acme/rocket#12', checks: { state: 'pending', failing: [] } },
      { ...base, ref: 'acme/rocket#13', draft: true, merge_state: 'draft', closes: [] },
      { ...base, ref: 'acme/rocket#14', checks: { state: 'none', failing: [] } },
      { ...failing, ref: 'acme/rocket#15', state: 'closed' },
    ]);
    expect(
      screen.getAllByRole('heading', { level: 2 }).map((heading) => heading.textContent),
    ).toEqual([
      'Changes requested 1',
      'Waiting on review 1',
      'Checks running 1',
      'Drafts 1',
      'Open, not mergeable yet 1',
      'Merged or closed in the last 14 days 1',
    ]);
    expect(
      region('Changes requested').getByText('Changes requested', { selector: '.tag' }),
    ).toBeInTheDocument();
    expect(region('Waiting on review').getByText('Behind its base')).toBeInTheDocument();
    expect(
      region('Checks running').getByText('Checks running', { selector: '.tag' }),
    ).toBeInTheDocument();
    expect(region('Checks running').getByText('No review decision')).toBeInTheDocument();
    const drafts = region('Drafts');
    expect(drafts.getByText('Draft')).toBeInTheDocument();
    expect(drafts.getByText(/Closes no issue/)).toBeInTheDocument();
    expect(region('Open, not mergeable yet').getByText('No checks')).toBeInTheDocument();
    expect(
      region('Merged or closed in the last 14 days').getByText('Closed, not merged'),
    ).toBeInTheDocument();
  });

  test('none: said, with the doubt when GitHub has never reported', async () => {
    await pulls([], { github: null, sessions: current, system: null });
    expect(
      screen.getByText(
        'No pull requests: none is open, and none was merged or closed in the last 14 days. But GitHub has never reported, so this may not be all.',
      ),
    ).toBeInTheDocument();
  });

  test('loading, then a failure in words', async () => {
    render(<PullsView api={failingWorkstreamsApi(down)} />);
    expect(screen.getByRole('status')).toHaveTextContent('Loading pull requests…');
    expect(await screen.findByRole('alert')).toHaveTextContent('The server could not be reached.');
  });
});
